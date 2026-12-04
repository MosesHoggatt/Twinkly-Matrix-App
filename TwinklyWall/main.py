import os
import sys
import argparse
import signal
import time
import traceback

# Set pygame to use dummy driver if headless
def _is_raspberry_pi():
    """Detect if running on Raspberry Pi."""
    try:
        with open('/proc/device-tree/model', 'r') as f:
            return 'raspberry pi' in f.read().lower()
    except Exception:
        return False

ON_PI = _is_raspberry_pi()
HEADLESS = ON_PI or ('DISPLAY' not in os.environ)

if HEADLESS:
    # Use 'dummy' driver but ensure image loading still works
    # The dummy driver doesn't initialize a display but pygame.image still works
    os.environ['SDL_VIDEODRIVER'] = 'dummy'
    os.environ['SDL_AUDIODRIVER'] = 'dummy'
os.environ['PYGAME_HIDE_SUPPORT_PROMPT'] = '1'

# Import pygame after setting env vars
import pygame
# Initialize pygame to ensure image module is available even in headless mode
if HEADLESS:
    # Initialize display and set a video mode for the dummy driver
    # This is required for convert_alpha() to work when loading images
    pygame.display.init()
    pygame.display.set_mode((1, 1))  # Minimal dummy surface

# FPS/performance debug flag (off by default, enable via env or CLI)
FPS_DEBUG = os.environ.get('TWINKLYWALL_FPS_DEBUG', '').lower() in ('1', 'true', 'yes')

# Import after setting environment variables
from dotmatrix import DotMatrix
from games.tetris.session import TetrisSession
from play_region import fit_rect, region_for_game
from video_player import VideoPlayer
from logger import log
from event_poller import EventPoller
import players

print(f"Platform: {'Raspberry Pi' if ON_PI else 'Desktop'}")
print(f"Mode: {'Headless' if HEADLESS else 'Windowed'}")
print(f"FPP Output: {ON_PI}\n")


def _resolve_fpp_memory_file():
    env_file = os.environ.get('FPP_MEMORY_FILE')
    if env_file:
        return env_file
    model_name = os.environ.get('FPP_MODEL_NAME', 'Light Wall')
    return f"/dev/shm/FPP-Model-Data-{model_name.replace(' ', '_')}"


def _hold_game_overlay(matrix, label):
    """Hold overlay state 3 so fppd streams this game at full rate.

    acquire_overlay() leaves idle-off. Games keep the overlay until they
    finish; _start_idle() publishes idle-off after the game stops.
    """
    if getattr(matrix, "fpp", None):
        matrix.fpp.acquire_overlay()
        log(f"FPP overlay acquired for {label}", module="GameMonitor")


def _prepare_wall_for_game(matrix):
    """Stop video and hold the overlay before a wall game thread starts.

    Does not start idle-off. Starting idle here races the overlay acquire
    and can drop the wall back to state 0 as the game begins.
    """
    try:
        from api_server import stop_current_playback, _stop_idle, _playback_lock
        with _playback_lock:
            stop_current_playback()
            _stop_idle()
    except Exception as e:
        log(f"Error stopping playback before game: {e}", level="ERROR", module="GameMonitor")
    _hold_game_overlay(matrix, "wall game")


def _present_game(matrix, canvas, game_name):
    """Draw the game into its play region. The rest of the wall stays black.

    A full-wall region keeps the existing scale path. Any smaller region
    letterboxes the game field inside it so a fixed aspect is not clipped.
    """
    try:
        region = region_for_game(game_name)
    except Exception as exc:
        log(f"Play region unavailable, using the full wall: {exc}", level="WARNING", module="Game")
        matrix.render_frame(canvas)
        return
    wall_w = matrix.width
    wall_h = matrix.height
    full = region.x == 0 and region.y == 0 and region.w == wall_w and region.h == wall_h
    same = canvas.get_width() == wall_w and canvas.get_height() == wall_h
    # A full-wall canvas that already matches the wall is copied through.
    # A shorter strip (side-by-side Tetris wells) is letterboxed so 2px cells
    # are not stretched, and pixels outside the region stay black.
    if full and same:
        matrix.render_frame(canvas)
        return
    wall = pygame.Surface((wall_w, wall_h))
    wall.fill((0, 0, 0))
    dx, dy, dw, dh = fit_rect(region, canvas.get_width(), canvas.get_height())
    if dw > 0 and dh > 0:
        scaled = pygame.transform.scale(canvas, (dw, dh))
        wall.blit(scaled, (dx, dy))
    matrix.render_frame(wall)


def _return_wall_to_idle():
    """Publish idle-off after a wall game stops.

    The monitor also calls this after it closes the game matrix. Idle-off
    zeros the mmap, turns Always Transmit off, and sets overlay state 0 so
    fppd can set Twinkly mode off.
    """
    try:
        from api_server import _start_idle
        _start_idle()
        log("Idle dark resumed (mode off)", module="Idle")
    except Exception as e:
        log(f"Failed to resume idle-off: {e}", level="WARNING", module="Idle")


def run_tetris(matrix, stop_event=None, level=1):
    # One well per phone. Later joins add a board; they do not rebuild this session.
    session = TetrisSession(HEADLESS, level)
    session.sync()

    # Game timing constants
    GAME_TICK_RATE = 20
    RENDER_FPS = 20
    game_tick_interval = 1.0 / GAME_TICK_RATE
    render_interval = 1.0 / RENDER_FPS

    # Timing state
    current_time = time.time()
    last_game_tick = current_time
    last_render = current_time
    last_tick_time = current_time
    last_frame_time = current_time
    current_fps = RENDER_FPS
    
    # FPS tracking (always enabled for Tetris)
    frame_count = 0
    fps_check_interval = 100
    last_fps_time = current_time
    
    # Input state
    input_triggered_render = False
    key_press_time = {}
    key_repeating = {}
    key_last_repeat = {}
    AUTO_REPEAT_DELAY = 0.125
    AUTO_REPEAT_INTERVAL = 0.05

    # Pre-compute key list for auto-repeat
    REPEATABLE_KEYS = (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_UP)

    # Hold overlay state 3 for the whole game, including the pause screen.
    # The API monitor acquires once before this thread starts.
    _hold_game_overlay(matrix, "Tetris")

    try:
        log("▶️ Tetris game loop started", module="Tetris")
        while True:
            current_time = time.time()
            # Keyboard drives the left-most well. Phones each have their own.
            tetris = session.primary()
            
            # Check stop signal
            if stop_event and stop_event.is_set():
                log("⏹️  Stop signal received, exiting Tetris loop", module="Tetris")
                break

            # ALWAYS process events first - highest priority to prevent drops
            if not HEADLESS:
                input_triggered_render = False

                # Poll events directly on the main thread - SDL requires this
                events = pygame.event.get()
                
                # Process all pending events in one batch
                for event in events:
                    if event.type == pygame.QUIT:
                        log("Quit event received", module="Tetris")
                        break
                    elif tetris is None:
                        continue
                    elif event.type == pygame.KEYDOWN:
                        input_triggered_render = True
                        key = event.key
                        
                        # Execute command immediately
                        try:
                            if key == pygame.K_LEFT:
                                tetris.move_piece_left()
                                key_press_time[key] = current_time
                                key_repeating[key] = False
                            elif key == pygame.K_RIGHT:
                                tetris.move_piece_right()
                                key_press_time[key] = current_time
                                key_repeating[key] = False
                            elif key == pygame.K_UP:
                                tetris.rotate_clockwise()
                                key_press_time[key] = current_time
                                key_repeating[key] = False
                            elif key == pygame.K_DOWN:
                                tetris.drop_piece(is_pressed=True)
                            elif key == pygame.K_SPACE:
                                tetris.hard_drop_piece()
                        except Exception as e:
                            log(f"Error handling key: {e}", level='ERROR', module="Tetris")
                            
                    elif event.type == pygame.KEYUP:
                        input_triggered_render = True
                        key = event.key
                        
                        # Handle drop piece release
                        try:
                            if key == pygame.K_DOWN:
                                tetris.drop_piece(is_pressed=False)
                        except Exception as e:
                            log(f"Error handling key release: {e}", level='ERROR', module="Tetris")
                        
                        # Clear tracking
                        key_press_time.pop(key, None)
                        key_repeating.pop(key, None)
                        key_last_repeat.pop(key, None)
                
                # Auto-repeat for held keys (only if no events were processed)
                if key_press_time:
                    keys_pressed = pygame.key.get_pressed()
                    for key in REPEATABLE_KEYS:
                        if key not in key_press_time or not keys_pressed[key]:
                            continue
                            
                        hold_duration = current_time - key_press_time[key]
                        
                        # Start repeating after delay
                        if not key_repeating.get(key) and hold_duration >= AUTO_REPEAT_DELAY:
                            key_repeating[key] = True
                            key_last_repeat[key] = current_time
                        
                        # Fire repeat commands
                        if key_repeating.get(key):
                            if current_time - key_last_repeat[key] >= AUTO_REPEAT_INTERVAL:
                                input_triggered_render = True
                                try:
                                    if key == pygame.K_LEFT:
                                        tetris.move_piece_left()
                                    elif key == pygame.K_RIGHT:
                                        tetris.move_piece_right()
                                    elif key == pygame.K_UP:
                                        tetris.rotate_clockwise()
                                    key_last_repeat[key] = current_time
                                except Exception as e:
                                    log(f"Error in auto-repeat: {e}", level='ERROR', module="Tetris")

            # Each phone's commands go to that phone's well only.
            try:
                if session.pump():
                    input_triggered_render = True
            except Exception as e:
                log(f"Error handling queued Tetris input: {e}\n{traceback.format_exc()}", level='ERROR', module="Tetris")

            # Game logic tick (only if enough time has passed)
            tick_needed = current_time - last_game_tick >= game_tick_interval
            if tick_needed:
                delta_time = current_time - last_tick_time
                try:
                    session.tick(delta_time, current_fps)
                    last_game_tick = current_time
                    last_tick_time = current_time
                except Exception as e:
                    log(f"Error in tetris.tick(): {e}\n{traceback.format_exc()}", level='ERROR', module="Tetris")
                    break

            render_needed = (input_triggered_render
                             or players.input_received
                             or current_time - last_render >= render_interval)
            if render_needed:
                try:
                    _present_game(matrix, session.surface(), "tetris")
                    frame_count += 1

                    render_delta = current_time - last_frame_time
                    if render_delta > 0:
                        current_fps = 1.0 / render_delta

                    last_frame_time = current_time
                    last_render = current_time
                    players.input_received = False

                    if frame_count % fps_check_interval == 0:
                        elapsed = current_time - last_fps_time
                        actual_fps = fps_check_interval / elapsed if elapsed > 0 else 0
                        log(f"Tetris FPS: {actual_fps:.1f} | Frame: {frame_count}", module="Tetris")
                        last_fps_time = current_time

                except Exception as e:
                    log(f"Error in matrix.render_frame(): {e}\n{traceback.format_exc()}", level='ERROR', module="Tetris")
                    break

            # Yield CPU briefly to avoid busy-waiting and starving other threads
            time.sleep(0.001)

    except KeyboardInterrupt:
        print("\nShutting down...")
    except Exception as e:
        log(f"Unexpected error in Tetris loop: {e}\n{traceback.format_exc()}", level='ERROR', module="Tetris")
    finally:
        log(f"🛑 Tetris shutting down | Total frames: {frame_count}", module="Tetris")
        # Leave the matrix open. The API monitor closes it after this thread
        # joins, then resumes idle-off. Standalone mode has no monitor, so
        # idle-off still resumes here.
        _return_wall_to_idle()
        log("✅ Tetris fully stopped", module="Tetris")


def _run_realtime_game(matrix, stop_event, game, label, game_name):
    """20 fps loop for Pong, Life, and Invaders. Overlay stays held the whole time."""
    canvas = pygame.Surface((matrix.width, matrix.height), pygame.SRCALPHA)
    _hold_game_overlay(matrix, label)
    interval = 1.0 / 20.0
    last = time.time()
    try:
        log(f"{label} loop started", module=label)
        while True:
            now = time.time()
            if stop_event is not None and stop_event.is_set():
                log(f"Stop signal received, exiting {label}", module=label)
                break
            if not HEADLESS:
                for event in pygame.event.get():
                    if event.type == pygame.QUIT:
                        return
            dt = now - last
            last = now
            if dt < 0:
                dt = 0.0
            elif dt > 0.1:
                dt = 0.1
            try:
                game.pump()
                game.tick(dt)
                game.draw(canvas)
                _present_game(matrix, canvas, game_name)
            except Exception as e:
                log(f"Error in {label}: {e}\n{traceback.format_exc()}", level="ERROR", module=label)
                break
            remain = interval - (time.time() - now)
            time.sleep(remain if remain > 0 else 0.001)
    finally:
        log(f"{label} stopped", module=label)
        _return_wall_to_idle()


def run_pong(matrix, stop_event=None):
    from games.pong.pong import PongGame

    game = PongGame(matrix.width, matrix.height)
    _run_realtime_game(matrix, stop_event, game, "Pong", "pong")


def run_life(matrix, stop_event=None):
    from games.life.life import LifeGame

    # Editing holds the overlay too, so taps show on the wall before Start.
    game = LifeGame()
    _run_realtime_game(matrix, stop_event, game, "Life", "life")


def run_invaders(matrix, stop_event=None):
    from games.invaders.invaders import InvadersGame

    game = InvadersGame(wall_width=matrix.width, wall_height=matrix.height)
    _run_realtime_game(matrix, stop_event, game, "Invaders", "invaders")


def run_snake(matrix, stop_event=None):
    """Snake loop. Ticks at 60 Hz, paints the wall at 30 Hz.

    Steering arrives on UDP 5010. The playfield is the snake rectangle from
    play_region (override, or the shared region). Overlay stays held the
    whole time. The monitor closes the matrix after this thread stops, then
    resumes idle-off.
    """
    from games.snake.constants import snake_screen_layout
    from games.snake.snake import Snake
    from games.snake.udp_input import SnakeInputHub

    scale = max(1, int(getattr(matrix, "supersample", 1) or 1))
    canvas = pygame.Surface((matrix.width * scale, matrix.height * scale), pygame.SRCALPHA)
    layout, ax, ay = snake_screen_layout(matrix.width, matrix.height)
    hub = SnakeInputHub()
    hub.start()
    game = Snake(
        canvas,
        HEADLESS,
        input_hub=hub,
        width=layout.play_w,
        height=layout.play_h,
        origin=(ax + layout.play_x, ay + layout.play_y),
        pixel_scale=scale,
        score_band=layout.band,
        border=layout.border,
    )
    game.begin_play()

    tick_interval = 1.0 / 60.0
    render_interval = 1.0 / 30.0
    now = time.time()
    last_tick = now
    last_render = now
    last_tick_stamp = now
    frame_count = 0
    _hold_game_overlay(matrix, "Snake")

    try:
        log("Snake game loop started", module="Snake")
        while True:
            now = time.time()
            if stop_event is not None and stop_event.is_set():
                log("Stop signal received, exiting Snake", module="Snake")
                break
            if not HEADLESS:
                for event in pygame.event.get():
                    if event.type == pygame.QUIT:
                        return
                    if event.type == pygame.KEYDOWN:
                        from games.snake.enums import Direction
                        mapped = {
                            pygame.K_UP: Direction.UP,
                            pygame.K_DOWN: Direction.DOWN,
                            pygame.K_LEFT: Direction.LEFT,
                            pygame.K_RIGHT: Direction.RIGHT,
                        }.get(event.key)
                        if mapped is not None:
                            target = next(iter(game.match.snakes), None)
                            if target:
                                game.queue_direction(target, mapped)
            if now - last_tick >= tick_interval:
                delta = now - last_tick_stamp
                if delta < 0:
                    delta = 0.0
                elif delta > 0.1:
                    delta = 0.1
                try:
                    game.tick(delta, 30.0)
                except Exception as exc:
                    log(f"Error in snake.tick(): {exc}\n{traceback.format_exc()}", level="ERROR", module="Snake")
                    break
                last_tick = now
                last_tick_stamp = now
            if now - last_render >= render_interval:
                try:
                    matrix.render_frame(canvas)
                    frame_count += 1
                    last_render = now
                except Exception as exc:
                    log(f"Error in matrix.render_frame(): {exc}\n{traceback.format_exc()}", level="ERROR", module="Snake")
                    break
            time.sleep(0.001)
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        hub.stop()
        log(f"Snake stopped | frames: {frame_count}", module="Snake")
        _return_wall_to_idle()


def _monitor_wall_games():
    """Start the one wall game that has players, and idle when they leave.

    Tetris, Pong, Life, Invaders, and Snake share the wall. A join for a
    different game is rejected while one has players, so this loop never
    starts a second game and never stops the one that is running to make
    room. Joining holds the overlay. Leaving closes that game's matrix, then
    resumes idle-off.
    Closing happens before the idle resume so the closed output is not the
    one idle-off publishes.
    """
    import threading
    import time
    from game_players import get_active_players_for_game

    runners = {
        "tetris": run_tetris,
        "pong": run_pong,
        "life": run_life,
        "invaders": run_invaders,
        "snake": run_snake,
    }
    running_name = None
    game_thread = None
    stop_event = None
    matrix = None

    while True:
        try:
            counts = {name: len(get_active_players_for_game(name)) for name in runners}

            if running_name is not None and counts.get(running_name, 0) == 0:
                log(f"All players left {running_name}, stopping game", module="GameMonitor")
                try:
                    if stop_event is not None:
                        stop_event.set()
                    if game_thread is not None and game_thread.is_alive():
                        game_thread.join(timeout=1)
                        if game_thread.is_alive():
                            log(
                                f"{running_name} still running after 1s, waiting again",
                                level="WARNING",
                                module="GameMonitor",
                            )
                            game_thread.join(timeout=1)
                except Exception as e:
                    log(f"Error while stopping {running_name}: {e}", level="ERROR", module="GameMonitor")
                try:
                    if matrix:
                        log("Calling matrix.shutdown()...", module="GameMonitor")
                        matrix.shutdown()
                except Exception as e:
                    log(f"Error shutting down matrix: {e}", level="ERROR", module="GameMonitor")
                game_thread = None
                stop_event = None
                matrix = None
                running_name = None
                _return_wall_to_idle()

            if running_name is None:
                for name, runner in runners.items():
                    if counts[name] <= 0:
                        continue
                    log(f"{counts[name]} player(s) joined {name}, starting game", module="GameMonitor")
                    matrix = build_matrix(show_preview=False)
                    _prepare_wall_for_game(matrix)
                    stop_event = threading.Event()
                    game_thread = threading.Thread(
                        target=runner,
                        args=(matrix, stop_event),
                        daemon=True,
                    )
                    game_thread.start()
                    running_name = name
                    break

            time.sleep(0.5)
        except Exception as e:
            log(f"Error in game monitor: {e}", level="ERROR", module="GameMonitor")
            time.sleep(1)


def run_video(matrix, render_path, loop, speed, start, end, brightness, playback_fps):
    player = VideoPlayer(matrix)

    # If playback_fps is specified, compute speed relative to the render fps
    if playback_fps is not None:
        clip_meta = player.load(render_path)
        render_fps = clip_meta["fps"]
        speed = float(playback_fps) / float(render_fps)
        print(f"Playback fps override: render {render_fps:.2f} -> playback {playback_fps:.2f} (speed={speed:.3f})")

    try:
        frames = player.play(
            render_path,
            loop=loop,
            speed=speed,
            start_frame=start,
            end_frame=end,
            brightness=brightness,
            playback_fps=playback_fps,
        )
        print(f"Playback complete: {frames} frames")
    except KeyboardInterrupt:
        print("\nPlayback interrupted")
    finally:
        matrix.shutdown()


def build_matrix(show_preview=True, fps=20):
    fpp_memory_file = _resolve_fpp_memory_file()

    use_fpp_output = ON_PI
    use_ddp_output = not ON_PI and sys.platform.startswith('win')
    ddp_host = os.environ.get('FPP_IP', '192.168.1.68')
    ddp_port = int(os.environ.get('DDP_PORT', '4048'))

    if ON_PI:
        print(f"FPP memory file: {fpp_memory_file}")
    elif use_ddp_output:
        print(f"DDP output: {ddp_host}:{ddp_port}")

    show_windows = not ON_PI and show_preview
    log(f"Building DotMatrix: {fps} FPS, headless={HEADLESS}, "
        f"fpp={use_fpp_output}, ddp={use_ddp_output}", module="Matrix")

    return DotMatrix(
        headless=HEADLESS,
        fpp_output=use_fpp_output,
        ddp_output=use_ddp_output,
        ddp_host=ddp_host if use_ddp_output else None,
        ddp_port=ddp_port if use_ddp_output else 4048,
        show_source_preview=show_windows,
        enable_performance_monitor=FPS_DEBUG,
        disable_blending=True,
        supersample=1,
        max_fps=fps,
        fpp_gamma=1.0,  # No software gamma — Twinkly controllers handle their own
        fpp_color_order="RGB",
        fpp_memory_buffer_file=fpp_memory_file,
    )


def main():
    parser = argparse.ArgumentParser(description="Run LED Wall apps")
    parser.add_argument("--mode", choices=["tetris", "snake", "video", "api"], default="api", help="App mode to run")
    parser.add_argument("--render", type=str, default=None, help="Path or name of rendered .npz (for video mode)")
    parser.add_argument("--no-loop", action="store_true", help="Disable looping (video mode)")
    parser.add_argument("--speed", type=float, default=1.0, help="Playback speed multiplier (video mode)")
    parser.add_argument("--playback-fps", type=float, default=20.0, help="Playback FPS target; adjusts speed relative to render")
    parser.add_argument("--start", type=int, default=0, help="Start frame (video mode)")
    parser.add_argument("--end", type=int, default=None, help="End frame (exclusive, video mode)")
    parser.add_argument("--brightness", type=float, default=None, help="Optional brightness scalar (0-1 or 0-255) for video mode")
    parser.add_argument("--fpp-ip", type=str, default=None, help="FPP IP address for DDP network output (Windows/Mac mode)")
    parser.add_argument("--ddp-port", type=int, default=4048, help="DDP port (default: 4048)")
    parser.add_argument("--level", type=int, default=1, help="Starting level for Tetris")
    parser.add_argument("--fps-debug", action="store_true", help="Enable FPS/performance debug logging")
    args = parser.parse_args()
    
    # Apply CLI overrides
    global FPS_DEBUG
    if args.fps_debug:
        FPS_DEBUG = True
    if args.fpp_ip:
        os.environ['FPP_IP'] = args.fpp_ip
    if args.ddp_port:
        os.environ['DDP_PORT'] = str(args.ddp_port)

    # Graceful shutdown for systemd
    def _graceful_exit(signum, _frame):
        try:
            print(f"Received signal {signum}, shutting down...")
            try:
                from api_server import cleanup
                cleanup()
            except Exception:
                pass
        finally:
            sys.exit(0)

    signal.signal(signal.SIGTERM, _graceful_exit)
    signal.signal(signal.SIGINT, _graceful_exit)

    if args.mode == "api":
        # Run the API server. The game monitor starts Tetris, Pong, Life, Invaders, or Snake.
        print("Starting API server mode...")
        from api_server import app, start_cleanup_thread, _start_idle
        import threading

        start_cleanup_thread()

        monitor_thread = threading.Thread(target=_monitor_wall_games, daemon=True)
        monitor_thread.start()

        # Start the DDP bridge inside this process so screen-mirroring
        # traffic is handled by the same service (visible via
        # journalctl -u twinklywall).
        model_name = os.environ.get('FPP_MODEL_NAME', 'Light Wall')
        if ON_PI:
            from ddp_bridge import start_bridge_thread
            try:
                bridge = start_bridge_thread(
                    port=4049, width=90, height=50,
                    model_name=model_name, max_fps=20,
                )
                log("DDP bridge started (port 4049)", module="Main")

                # After the bridge initialises FPPOutput, write a bright frame, wait
                # one fppd output cycle (~50 ms), and verify the mmap still has
                # our data. Idle-off does not pin the overlay on.
                import threading as _th
                def _mmap_selftest():
                    import time as _t, os as _os
                    _t.sleep(2)   # let fppd settle after service restart
                    try:
                        fpp_path = f"/dev/shm/FPP-Model-Data-{model_name.replace(' ', '_')}"
                        size = 90 * 50 * 3
                        # Write solid bright magenta test pattern
                        pattern = b'\xff\x00\xff' * (size // 3)
                        with open(fpp_path, 'r+b') as f:
                            f.seek(0); f.write(pattern[:size]); f.flush()
                        _t.sleep(0.1)  # one fppd output cycle
                        # Read back — if still non-zero fppd isn't clearing it
                        with open(fpp_path, 'rb') as f:
                            sample = f.read(12)
                        if any(b != 0 for b in sample):
                            log(f"[MMAP_TEST] ✅ mmap holds data after 100 ms — FPP overlay reading it", module="Main")
                        else:
                            log("[MMAP_TEST] ⚠️  mmap was zeroed by fppd during the probe",
                                level='WARNING', module="Main")
                        # Restore to black
                        with open(fpp_path, 'r+b') as f:
                            f.seek(0); f.write(b'\x00' * size); f.flush()
                    except Exception as e:
                        log(f"[MMAP_TEST] self-test error: {e}", level='WARNING', module="Main")
                _th.Thread(target=_mmap_selftest, daemon=True, name='mmap-selftest').start()

            except OSError as e:
                log(f"Failed to start DDP bridge: {e}. Check if old ddp_bridge.service is still running.",
                    level='ERROR', module="Main")
                log("Try: sudo systemctl stop ddp_bridge && sudo systemctl disable ddp_bridge",
                    level='ERROR', module="Main")

        # DO NOT call twinkly_controller.set_all_rt() or ensure_rt_mode() here.
        # fppd's Twinkly.cpp channel output (subtype=8 in co-universes.json)
        # manages auth tokens, rt mode, and keepalive natively.  Any external
        # HTTP login to /xled/v1/login INVALIDATES fppd's current token, causing
        # controllers to reject frame data until fppd re-authenticates (~120s).

        # Idle-off: Always Transmit off, overlay state 0, mmap black, so fppd
        # can set Twinkly mode off. acquire_overlay() holds state 3 while a
        # game or a video is running, and _start_idle() returns to idle-off
        # when it stops. Do not call /xled/v1/login.
        _start_idle()

        # Run Flask server (blocks)
        app.run(host='0.0.0.0', port=5000, debug=False, threaded=True)
    else:
        matrix = build_matrix()

        if args.mode == "tetris":
            run_tetris(matrix, level=args.level)
        elif args.mode == "snake":
            run_snake(matrix)
        else:
            # Default to Shireworks render if none specified
            render_path = args.render or "dotmatrix/rendered_videos/Shireworks - Trim_90x50_20fps.npz"
            loop = not args.no_loop  # Loop by default for video mode
            run_video(matrix, render_path, loop, args.speed, args.start, args.end, args.brightness, args.playback_fps)


if __name__ == "__main__":
    main()