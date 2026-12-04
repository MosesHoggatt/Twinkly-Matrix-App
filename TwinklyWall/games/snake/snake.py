"""Wall-facing Snake driver. Logic lives in logic.py and runs with no display."""

from __future__ import annotations

import traceback

from game_players import get_active_players_for_game, get_player_gamemode
from logger import log
from players import next_input, set_input_handler

from .constants import (
    BORDER_WIDTH,
    GAME_NAME,
    GAMEMODE_MODERN,
    GRID_HEIGHT,
    GRID_WIDTH,
    LOCAL_PLAYER_ID,
    PIXELS_PER_CELL,
    SCORE_BAND_HEIGHT,
    SNAKE_UDP_PORT,
    cell_dimensions,
)
from .enums import Direction, GameMode
from .logic import SnakeMatch
from .udp_input import InputRecord, SnakeInputHub

_DIR_BY_CMD = {
    "MOVE_UP": Direction.UP,
    "UP": Direction.UP,
    "MOVE_DOWN": Direction.DOWN,
    "DOWN": Direction.DOWN,
    "MOVE_LEFT": Direction.LEFT,
    "LEFT": Direction.LEFT,
    "MOVE_RIGHT": Direction.RIGHT,
    "RIGHT": Direction.RIGHT,
}


class Snake:
    def __init__(
        self,
        canvas,
        headless: bool,
        input_hub: SnakeInputHub | None = None,
        width: int | None = None,
        height: int | None = None,
        origin: tuple | None = None,
        pixel_scale: int = 1,
        score_band: int | None = None,
        border: int | None = None,
    ):
        self.screen = canvas
        self.headless = headless
        self.hub = input_hub
        # width/height are the play rect in wall pixels. The match runs in cells.
        play_w = int(width or GRID_WIDTH)
        play_h = int(height or GRID_HEIGHT)
        play_w -= play_w % PIXELS_PER_CELL
        play_h -= play_h % PIXELS_PER_CELL
        self.play_w = max(PIXELS_PER_CELL, play_w)
        self.play_h = max(PIXELS_PER_CELL, play_h)
        self.width, self.height = cell_dimensions(self.play_w, self.play_h)
        self.score_band = SCORE_BAND_HEIGHT if score_band is None else max(0, int(score_band))
        self.border = BORDER_WIDTH if border is None else max(0, int(border))
        # LED origin of the playfield from resolve_snake_play_region
        # (snake override or the shared play region). (0, 0) is the full wall.
        ox, oy = (0, 0) if origin is None else origin
        self.origin_x = int(ox)
        self.origin_y = int(oy)
        self._pixel_scale = max(1, int(pixel_scale))
        self.match = SnakeMatch(self.width, self.height)
        self.frame = self.match.render_grid()
        self._cell = self._pixel_scale

    def begin_play(self) -> None:
        self.sync_and_bind()
        if not self.match.snakes:
            self.match.add_player(LOCAL_PLAYER_ID, GameMode.CLASSIC)
        log(
            f"Snake begin cells={self.width}x{self.height} "
            f"play={self.play_w}x{self.play_h}px food={self.match.target_food} "
            f"step={self.match.step_interval:.3f}s players={len(self.match.snakes)}",
            module="Snake",
        )

    def sync_and_bind(self) -> None:
        active = get_active_players_for_game(GAME_NAME)
        modes = {}
        for player in active:
            selection = get_player_gamemode(player.player_id)
            modes[player.player_id] = GameMode.MODERN if selection == GAMEMODE_MODERN else GameMode.CLASSIC
        ids = [player.player_id for player in active]
        # Keep a local keyboard snake only when nobody has joined over the network.
        if not ids and LOCAL_PLAYER_ID in self.match.snakes:
            ids = [LOCAL_PLAYER_ID]
            modes[LOCAL_PLAYER_ID] = self.match.snakes[LOCAL_PLAYER_ID].mode
        self.match.sync_players(ids, modes)
        for player in active:
            if player.on_input is None:
                set_input_handler(player.player_id, self._make_handler(player.player_id))

    def tick(self, delta_time: float, fps: float = 0.0) -> None:
        self.sync_and_bind()
        self._drain_http_inputs()
        self._apply_udp()
        self.match.tick(delta_time)
        self._publish_state()
        self._log_events()
        self.frame = self.match.render_grid()
        self._draw()

    def queue_direction(self, player_id: str, direction: Direction) -> None:
        snake = self.match.snakes.get(player_id)
        if snake is None and player_id == LOCAL_PLAYER_ID:
            self.match.add_player(player_id, GameMode.CLASSIC)
            snake = self.match.snakes.get(player_id)
        if snake is not None:
            snake.buffer_turn(direction)

    def _apply_udp(self) -> None:
        if self.hub is None:
            return
        for record in self.hub.snapshot().values():
            self.match.apply_record(
                record.player_id,
                record.seq,
                mode=record.mode,
                direction=record.direction,
                heading=record.heading,
            )

    def apply_record(self, record: InputRecord) -> bool:
        return self.match.apply_record(
            record.player_id, record.seq, mode=record.mode, direction=record.direction, heading=record.heading
        )

    def _drain_http_inputs(self) -> None:
        """Compatibility with the Tetris player queue. UDP applied afterwards wins."""
        for player in get_active_players_for_game(GAME_NAME):
            while True:
                payload = next_input(player.player_id)
                if payload is None:
                    break
                handler = player.on_input
                if handler:
                    try:
                        handler(player, payload)
                    except Exception as exc:
                        log(f"Snake input error for {player.player_id}: {exc}", level="ERROR", module="Snake")

    def _make_handler(self, player_id: str):
        def handle(_player, payload):
            cmd = str(payload.get("cmd", "")).upper()
            direction = _DIR_BY_CMD.get(cmd)
            snake = self.match.snakes.get(player_id)
            if snake is None:
                return
            # Once a UDP seq has been applied, ignore the slower HTTP path.
            if snake.last_seq >= 0:
                return
            if direction is not None:
                snake.buffer_turn(direction)
            if "h" in payload or "heading" in payload:
                try:
                    snake.set_heading(float(payload.get("h", payload.get("heading"))))
                except (TypeError, ValueError):
                    pass
        return handle

    def _publish_state(self) -> None:
        for player in get_active_players_for_game(GAME_NAME):
            snap = self.match.snapshot(player.player_id)
            state = player.game_state
            state["score"] = snap["score"]
            state["level"] = 1
            state["lines"] = snap["score"]
            state["phase"] = "playing"
            state["length"] = snap["length"]
            state["alive"] = snap["alive"]
            state["color"] = snap["color"]
            state["mode"] = snap["mode"]
            state["status"] = snap["status"]
            state["snake_status"] = snap["status"]
            state["respawn_in"] = snap["respawn_in"]
            state["input_port"] = SNAKE_UDP_PORT
            state["cell_cols"] = self.match.width
            state["cell_rows"] = self.match.height
            state["play_pixels_w"] = self.match.width * PIXELS_PER_CELL
            state["play_pixels_h"] = self.match.height * PIXELS_PER_CELL
            state["pixels_per_cell"] = PIXELS_PER_CELL

    def _log_events(self) -> None:
        for player_id, reason in self.match.events:
            log(f"Snake death {player_id}: {reason}", module="Snake")
        self.match.events.clear()

    def _draw(self) -> None:
        if self.screen is None:
            return
        try:
            import pygame
        except ImportError:
            return
        try:
            cell = self._cell
            scene = self.match.render_region(band=self.score_band, border=self.border)
            ox = (self.origin_x - self.border) * cell
            oy = (self.origin_y - self.border - self.score_band) * cell
            self.screen.fill((0, 0, 0, 255))
            for y, row in enumerate(scene):
                for x, color in enumerate(row):
                    if color[0] == 0 and color[1] == 0 and color[2] == 0:
                        continue
                    pygame.draw.rect(
                        self.screen,
                        (*color, 255),
                        (ox + x * cell, oy + y * cell, cell, cell),
                    )
        except Exception:
            log(f"Snake draw failed\n{traceback.format_exc()}", level="ERROR", module="Snake")
