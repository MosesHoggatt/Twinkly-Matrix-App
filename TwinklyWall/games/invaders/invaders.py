"""Space Invaders on a 90x50 wall.

One phone drives the cannon. The monitor presents this canvas through the
same play-region path as Pong and Life. Score and the hi-score file survive
a wave; RESTART is only accepted after game over.
"""

from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path

from game_players import get_active_players_for_game, index_for_player
from players import next_input, set_input_handler

GAME_NAME = "invaders"

WIDTH = 90
HEIGHT = 50
COLS = 11
ROWS = 5
SPRITE_W = 5
SPRITE_H = 4
PITCH_X = 7
PITCH_Y = 6
STEP_X = 2
STEP_Y = 2
BASE_Y = 6
WAVE_DROP = 2
MAX_WAVE_DROP = 8

CANNON_W = 5
CANNON_H = 3
CANNON_Y = 46
CANNON_SPEED = 48.0
SHOT_SPEED = 64.0
HOLD_SEC = 0.25

BUNKER_TOP = 37
BUNKER_MARGIN = 7
BUNKER_GAP = 12
UFO_W = 8
UFO_SPEED = 22.0
MAX_BOMBS = 3
EXTRA_LIFE_AT = 1500
START_LIVES = 3

WHITE = (255, 255, 255)
GREEN = (0, 255, 0)
RED = (255, 0, 0)

# Arcade saucer table, indexed by shots fired. 300 sits at index 8.
UFO_SCORES = (100, 50, 50, 100, 150, 100, 100, 50, 300, 100, 100, 100, 50, 150, 100)
POINTS = (30, 20, 10)

# Two march frames. Row 0 squid, rows 1-2 crab, rows 3-4 octopus.
SPRITES = (
    (
        (".#.#.", "#####", ".###.", ".#.#."),
        (".#.#.", "#####", ".###.", "#...#"),
    ),
    (
        ("#...#", ".###.", "#####", ".#.#."),
        ("#...#", ".###.", "#####", "#...#"),
    ),
    (
        (".###.", "#####", "#.#.#", ".#.#."),
        (".###.", "#####", "#.#.#", "#...#"),
    ),
)

CANNON_SPRITE = ("..#..", ".###.", "#####")
UFO_SPRITE = ("..####..", ".######.", "##.##.##")
BUNKER_ROWS = (
    ".########.",
    "##########",
    "##########",
    "###....###",
    "##......##",
)

# Plunger, squiggle, and column. Two frames each. Same hit box, different pixels.
BOMBS = (
    (("#.", "#.", "#.", "##"), ("#.", "#.", "#.", "##")),
    (("#.", ".#", "#.", ".#"), (".#", "#.", ".#", "#.")),
    (("##", "##", ".#", "##"), ("##", ".#", "##", "##")),
)


def default_hiscore_path():
    env = os.environ.get("INVADERS_HISCORE_FILE")
    if env:
        return env
    media = os.environ.get("TWINKLYWALL_MEDIA")
    if media:
        return os.path.join(media, "invaders_hiscore.json")
    return "/home/fpp/TwinklyWall_Project/media/invaders_hiscore.json"


def load_hiscore(path) -> int:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        value = int(data.get("hi_score", 0))
    except (OSError, ValueError, TypeError, json.JSONDecodeError, AttributeError):
        return 0
    if value < 0:
        return 0
    return value


def _kind_for_row(row: int) -> int:
    if row <= 0:
        return 0
    if row < 3:
        return 1
    return 2


class Invader:
    def __init__(self, col, row):
        self.col = int(col)
        self.row = int(row)
        self.kind = _kind_for_row(self.row)
        self.alive = True

    @property
    def points(self) -> int:
        return POINTS[self.kind]


class Shot:
    def __init__(self, x, y, vy, kind=0):
        self.x = float(x)
        self.y = float(y)
        self.vy = float(vy)
        self.kind = int(kind)


class Ufo:
    def __init__(self, x, y, direction):
        self.x = float(x)
        self.y = int(y)
        self.direction = 1 if int(direction) >= 0 else -1


class Bunker:
    def __init__(self, pixels):
        self.pixels = set(pixels)


def build_bunkers():
    bunkers = []
    width = len(BUNKER_ROWS[0])
    for index in range(4):
        left = BUNKER_MARGIN + index * (width + BUNKER_GAP)
        pixels = set()
        for dy, row in enumerate(BUNKER_ROWS):
            for dx, ch in enumerate(row):
                if ch == "#":
                    pixels.add((left + dx, BUNKER_TOP + dy))
        bunkers.append(Bunker(pixels))
    return bunkers


class InvadersGame:
    def __init__(self, hiscore_path=None, rng=None):
        self.hiscore_path = str(hiscore_path or default_hiscore_path())
        self.rng = rng or random.Random()
        self.hi_score = load_hiscore(self.hiscore_path)
        self._roster_ids = ()
        self._new_game()

    def _new_game(self) -> None:
        self.score = 0
        self.lives = START_LIVES
        self.wave = 1
        self.phase = "playing"
        self.extra_awarded = False
        self.shots_fired = 0
        self.frame = 0
        self.direction = 1
        self.move = 0
        self._move_until = 0.0
        self.cannon_x = (WIDTH - CANNON_W) / 2.0
        self.player_shot = None
        self.bombs = []
        self.ufo = None
        self._ufo_dir = 1
        self._ufo_timer = 9.0
        self._bomb_timer = 1.4
        self._bomb_kind = 0
        self._march_timer = 0.0
        self.respawn_timer = 0.0
        self.time = 0.0
        self.bunkers = build_bunkers()
        self._spawn_formation()

    def _formation_origin(self):
        width = (COLS - 1) * PITCH_X + SPRITE_W
        x = (WIDTH - width) // 2
        drop = min(MAX_WAVE_DROP, (self.wave - 1) * WAVE_DROP)
        return x, BASE_Y + drop

    def _spawn_formation(self) -> None:
        self.invaders = [Invader(col, row) for row in range(ROWS) for col in range(COLS)]
        self.origin_x, self.origin_y = self._formation_origin()
        self.direction = 1
        self.frame = 0

    def alive_count(self) -> int:
        return sum(1 for inv in self.invaders if inv.alive)

    def pos(self, inv):
        return self.origin_x + inv.col * PITCH_X, self.origin_y + inv.row * PITCH_Y

    def living_bounds(self):
        left = None
        right = None
        for inv in self.invaders:
            if not inv.alive:
                continue
            x, _y = self.pos(inv)
            edge = x + SPRITE_W - 1
            if left is None or x < left:
                left = x
            if right is None or edge > right:
                right = edge
        return left, right

    def lowest_bottom(self):
        bottom = None
        for inv in self.invaders:
            if not inv.alive:
                continue
            _x, y = self.pos(inv)
            edge = y + SPRITE_H - 1
            if bottom is None or edge > bottom:
                bottom = edge
        return bottom

    def march_interval(self) -> float:
        """Shorter as the rack thins, and shorter again on later waves."""
        alive = self.alive_count()
        if alive < 1:
            alive = 1
        interval = 0.04 + 0.56 * ((alive - 1) / 54.0)
        interval *= 0.86 ** (max(int(self.wave), 1) - 1)
        if interval < 0.035:
            return 0.035
        return interval

    def bomb_interval(self) -> float:
        alive = self.alive_count()
        if alive < 1:
            alive = 1
        interval = 0.35 + 0.85 * (alive / 55.0) - 0.04 * (self.wave - 1)
        if interval < 0.28:
            return 0.28
        return interval

    def ufo_points(self) -> int:
        return UFO_SCORES[int(self.shots_fired) % len(UFO_SCORES)]

    def add_score(self, points) -> None:
        try:
            points = int(points)
        except (TypeError, ValueError):
            return
        if points <= 0:
            return
        self.score += points
        if not self.extra_awarded and self.score >= EXTRA_LIFE_AT:
            self.lives += 1
            self.extra_awarded = True
        if self.score > self.hi_score:
            self.hi_score = int(self.score)
            self._write_hiscore()

    def _write_hiscore(self) -> None:
        try:
            path = Path(self.hiscore_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({"hi_score": int(self.hi_score)}),
                encoding="utf-8",
            )
        except OSError:
            pass

    def march(self) -> None:
        """One formation step. The living edge steps down and reverses."""
        left, right = self.living_bounds()
        if left is None:
            return
        if self.direction > 0 and right + STEP_X >= WIDTH:
            self.origin_y += STEP_Y
            self.direction = -1
        elif self.direction < 0 and left - STEP_X < 0:
            self.origin_y += STEP_Y
            self.direction = 1
        else:
            self.origin_x += self.direction * STEP_X
        self.frame ^= 1
        self._eat_bunkers()
        self.check_invasion()

    def _eat_bunkers(self) -> None:
        rects = []
        for inv in self.invaders:
            if not inv.alive:
                continue
            x, y = self.pos(inv)
            rects.append((x, y, x + SPRITE_W, y + SPRITE_H))
        if not rects:
            return
        for bunker in self.bunkers:
            bunker.pixels = {
                (x, y)
                for x, y in bunker.pixels
                if not any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in rects)
            }

    def check_invasion(self) -> bool:
        if self.phase != "playing":
            return False
        bottom = self.lowest_bottom()
        if bottom is None or bottom < CANNON_Y:
            return False
        self.phase = "gameover"
        self.move = 0
        self.player_shot = None
        self.bombs.clear()
        return True

    def fire(self) -> bool:
        if self.phase != "playing" or self.respawn_timer > 0:
            return False
        if self.player_shot is not None:
            return False
        self.player_shot = Shot(
            int(self.cannon_x) + CANNON_W // 2,
            CANNON_Y - 1,
            -SHOT_SPEED,
        )
        self.shots_fired += 1
        return True

    def hit_player(self) -> bool:
        if self.phase != "playing" or self.respawn_timer > 0:
            return False
        self.lives -= 1
        self.player_shot = None
        self.bombs.clear()
        self.move = 0
        self.cannon_x = (WIDTH - CANNON_W) / 2.0
        if self.lives <= 0:
            self.lives = 0
            self.phase = "gameover"
            self.respawn_timer = 0.0
            return True
        self.respawn_timer = 0.9
        return True

    def restart(self) -> bool:
        if self.phase != "gameover":
            return False
        kept = self.hi_score
        self._new_game()
        if kept > self.hi_score:
            self.hi_score = kept
        return True

    def note_cleared(self) -> bool:
        if self.phase != "playing" or self.alive_count() != 0:
            return False
        self.wave += 1
        self.player_shot = None
        self.bombs.clear()
        self.ufo = None
        self._march_timer = 0.0
        self._spawn_formation()
        return True

    def spawn_ufo(self, x=None, direction=None):
        if direction is None:
            direction = self._ufo_dir
        direction = 1 if int(direction) >= 0 else -1
        if x is None:
            x = -UFO_W if direction > 0 else WIDTH
        self.ufo = Ufo(x, 0, direction)
        self._ufo_dir = -direction
        return self.ufo

    def drop_bomb(self) -> bool:
        if len(self.bombs) >= MAX_BOMBS or self.phase != "playing":
            return False
        columns = {}
        for inv in self.invaders:
            if not inv.alive:
                continue
            current = columns.get(inv.col)
            if current is None or inv.row > current.row:
                columns[inv.col] = inv
        if not columns:
            return False
        inv = self.rng.choice(list(columns.values()))
        x, y = self.pos(inv)
        kind = self._bomb_kind % 3
        self._bomb_kind += 1
        speed = min(36.0, 15.0 + 2.0 * (self.wave - 1))
        self.bombs.append(Shot(x + SPRITE_W // 2, y + SPRITE_H, speed, kind))
        return True

    def erode_at(self, ix, iy, dy) -> int:
        """Chip a bunker. dy -1 chews upward (cannon), +1 chews downward (bomb)."""
        ix = int(ix)
        iy = int(iy)
        dy = -1 if dy < 0 else 1
        for bunker in self.bunkers:
            if (ix, iy) not in bunker.pixels:
                continue
            before = len(bunker.pixels)
            for ox in (-1, 0, 1):
                bunker.pixels.discard((ix + ox, iy))
                bunker.pixels.discard((ix + ox, iy + dy))
            return before - len(bunker.pixels)
        return 0

    def resolve_player_shot(self) -> bool:
        shot = self.player_shot
        if shot is None:
            return False
        ix = int(shot.x)
        iy = int(shot.y)
        if iy < 0 or iy >= HEIGHT:
            self.player_shot = None
            return True
        if self._ufo_hit(ix, iy):
            return True
        if self._invader_hit(ix, iy):
            return True
        if self._shot_hits_bomb(ix, iy):
            return True
        if self.erode_at(ix, iy, -1):
            self.player_shot = None
            return True
        return False

    def _sprite_lit(self, inv, dx, dy) -> bool:
        sprite = SPRITES[inv.kind][self.frame & 1]
        if dy < 0 or dy >= len(sprite) or dx < 0 or dx >= len(sprite[0]):
            return False
        return sprite[dy][dx] == "#"

    def _invader_hit(self, ix, iy) -> bool:
        for inv in self.invaders:
            if not inv.alive:
                continue
            x, y = self.pos(inv)
            dx = ix - x
            dy = iy - y
            if not self._sprite_lit(inv, dx, dy):
                continue
            inv.alive = False
            self.add_score(inv.points)
            self.player_shot = None
            return True
        return False

    def _ufo_hit(self, ix, iy) -> bool:
        ufo = self.ufo
        if ufo is None:
            return False
        dx = ix - int(ufo.x)
        dy = iy - int(ufo.y)
        if dy < 0 or dy >= len(UFO_SPRITE) or dx < 0 or dx >= len(UFO_SPRITE[0]):
            return False
        if UFO_SPRITE[dy][dx] != "#":
            return False
        self.add_score(self.ufo_points())
        self.ufo = None
        self.player_shot = None
        return True

    def bomb_cells(self, bomb):
        mask = BOMBS[bomb.kind % 3][int(self.time * 8) % 2]
        ix = int(bomb.x)
        iy = int(bomb.y)
        cells = []
        for dy, row in enumerate(mask):
            for dx, ch in enumerate(row):
                if ch == "#":
                    cells.append((ix + dx, iy + dy))
        return cells

    def _shot_hits_bomb(self, ix, iy) -> bool:
        for bomb in self.bombs:
            if (ix, iy) in self.bomb_cells(bomb):
                self.bombs.remove(bomb)
                self.player_shot = None
                return True
        return False

    def _hits_cannon(self, ix, iy) -> bool:
        if self.respawn_timer > 0 or self.phase != "playing":
            return False
        left = int(self.cannon_x)
        return left <= ix < left + CANNON_W and CANNON_Y <= iy < CANNON_Y + CANNON_H

    def tick(self, dt) -> None:
        if self.phase != "playing":
            return
        try:
            dt = float(dt)
        except (TypeError, ValueError):
            return
        if dt <= 0:
            return
        if dt > 0.1:
            dt = 0.1
        self.time += dt
        self.check_invasion()
        if self.phase != "playing":
            return
        if self.alive_count() == 0:
            self.note_cleared()
            return
        if self.respawn_timer > 0:
            self.respawn_timer -= dt
            if self.respawn_timer < 0:
                self.respawn_timer = 0.0
            return
        self._move_cannon(dt)
        self._tick_march(dt)
        if self.phase != "playing" or self.alive_count() == 0:
            if self.alive_count() == 0 and self.phase == "playing":
                self.note_cleared()
            return
        self._tick_player_shot(dt)
        if self.phase != "playing":
            return
        if self.alive_count() == 0:
            self.note_cleared()
            return
        self._tick_bombs(dt)
        if self.phase != "playing":
            return
        self._tick_ufo(dt)

    def _move_cannon(self, dt) -> None:
        if self._move_until and time.monotonic() >= self._move_until:
            self.move = 0
            self._move_until = 0.0
        if not self.move:
            return
        self.cannon_x += self.move * CANNON_SPEED * dt
        limit = float(WIDTH - CANNON_W)
        if self.cannon_x < 0:
            self.cannon_x = 0.0
        elif self.cannon_x > limit:
            self.cannon_x = limit

    def _tick_march(self, dt) -> None:
        self._march_timer += dt
        interval = self.march_interval()
        if self._march_timer < interval:
            return
        self._march_timer -= interval
        if self._march_timer > interval:
            self._march_timer = 0.0
        self.march()

    def _tick_player_shot(self, dt) -> None:
        shot = self.player_shot
        if shot is None:
            return
        distance = shot.vy * dt
        steps = int(abs(distance))
        if steps < 1:
            steps = 1
        elif steps > 8:
            steps = 8
        step = distance / steps
        for _ in range(steps):
            if self.player_shot is None:
                return
            shot.y += step
            if self.resolve_player_shot():
                return

    def _tick_bombs(self, dt) -> None:
        self._bomb_timer -= dt
        if self._bomb_timer <= 0:
            self._bomb_timer = self.bomb_interval()
            if self.respawn_timer <= 0:
                self.drop_bomb()
        surviving = []
        for bomb in self.bombs:
            gone = self._move_bomb(bomb, dt)
            if self.respawn_timer > 0 or self.phase != "playing":
                return
            if not gone:
                surviving.append(bomb)
        self.bombs = surviving

    def _move_bomb(self, bomb, dt) -> bool:
        distance = bomb.vy * dt
        steps = int(abs(distance))
        if steps < 1:
            steps = 1
        elif steps > 6:
            steps = 6
        step = distance / steps
        for _ in range(steps):
            bomb.y += step
            cells = self.bomb_cells(bomb)
            if not cells:
                continue
            if self._bomb_touches_shot(cells):
                return True
            if self._bomb_hits_bunker(cells):
                return True
            if self._bomb_hits_player(cells):
                return True
            if max(y for _x, y in cells) >= HEIGHT - 1:
                return True
        return False

    def _bomb_touches_shot(self, cells) -> bool:
        shot = self.player_shot
        if shot is None:
            return False
        if (int(shot.x), int(shot.y)) in cells:
            self.player_shot = None
            return True
        return False

    def _bomb_hits_bunker(self, cells) -> bool:
        for ix, iy in sorted(cells, key=lambda item: -item[1]):
            if self.erode_at(ix, iy, 1):
                return True
        return False

    def _bomb_hits_player(self, cells) -> bool:
        for ix, iy in cells:
            if self._hits_cannon(ix, iy):
                self.hit_player()
                return True
        return False

    def _tick_ufo(self, dt) -> None:
        if self.ufo is None:
            self._ufo_timer -= dt
            if self._ufo_timer <= 0:
                self.spawn_ufo()
                self._ufo_timer = 11.0
            return
        self.ufo.x += self.ufo.direction * UFO_SPEED * dt
        if self.ufo.direction > 0 and self.ufo.x > WIDTH:
            self.ufo = None
        elif self.ufo.direction < 0 and self.ufo.x < -UFO_W:
            self.ufo = None

    def _hold(self, direction) -> None:
        self.move = -1 if direction < 0 else 1
        self._move_until = time.monotonic() + HOLD_SEC

    def handle_command(self, payload) -> bool:
        if not isinstance(payload, dict):
            return False
        cmd = str(payload.get("cmd", "")).strip().upper().replace("-", "_")
        if cmd == "RESTART":
            return self.restart()
        if self.phase != "playing" or self.respawn_timer > 0:
            return False
        if cmd in ("LEFT", "MOVE_LEFT"):
            self._hold(-1)
            return True
        if cmd in ("RIGHT", "MOVE_RIGHT"):
            self._hold(1)
            return True
        if cmd in ("STOP", "RELEASE", "MOVE_STOP"):
            self.move = 0
            self._move_until = 0.0
            return True
        if cmd in ("FIRE", "SHOOT", "BUTTON"):
            return self.fire()
        return False

    def pump(self) -> None:
        roster = get_active_players_for_game(GAME_NAME)
        ids = tuple(player.player_id for player in roster)
        if ids != self._roster_ids:
            for player in roster:
                set_input_handler(player.player_id, self._make_handler())
            self._roster_ids = ids
        for player in roster:
            while True:
                payload = next_input(player.player_id)
                if payload is None:
                    break
                handler = player.on_input
                if handler:
                    handler(player, payload)
        self.publish(roster)

    def publish(self, roster=None) -> None:
        if roster is None:
            roster = get_active_players_for_game(GAME_NAME)
        snap = self.snapshot()
        for index, player in enumerate(roster):
            state = getattr(player, "game_state", None)
            if not isinstance(state, dict):
                continue
            state.update(snap)
            state["player_index"] = index_for_player(player, index)

    def snapshot(self) -> dict:
        phase = "gameover" if self.phase == "gameover" else "playing"
        return {
            "phase": phase,
            "score": int(self.score),
            "hi_score": int(self.hi_score),
            "lives": int(self.lives),
            "wave": int(self.wave),
            "level": int(self.wave),
            "lines": 0,
        }

    def _make_handler(self):
        def handle(_player, payload):
            self.handle_command(payload)

        return handle

    def pixels(self):
        """Lit wall pixels. Invaders white, bunkers and cannon green, UFO red."""
        out = []
        for x in range(WIDTH):
            out.append((x, HEIGHT - 1, GREEN))
        for bunker in self.bunkers:
            for x, y in bunker.pixels:
                out.append((x, y, GREEN))
        for inv in self.invaders:
            if not inv.alive:
                continue
            x, y = self.pos(inv)
            sprite = SPRITES[inv.kind][self.frame & 1]
            for dy, row in enumerate(sprite):
                for dx, ch in enumerate(row):
                    if ch == "#":
                        out.append((x + dx, y + dy, WHITE))
        if self.ufo is not None:
            ux = int(self.ufo.x)
            uy = int(self.ufo.y)
            for dy, row in enumerate(UFO_SPRITE):
                for dx, ch in enumerate(row):
                    if ch == "#":
                        out.append((ux + dx, uy + dy, RED))
        for bomb in self.bombs:
            for x, y in self.bomb_cells(bomb):
                out.append((x, y, WHITE))
        shot = self.player_shot
        if shot is not None:
            sx = int(shot.x)
            sy = int(shot.y)
            for dy in range(3):
                out.append((sx, sy + dy, WHITE))
        show_cannon = self.respawn_timer <= 0 or int(self.time * 8) % 2 == 0
        if show_cannon and self.phase == "playing":
            left = int(self.cannon_x)
            for dy, row in enumerate(CANNON_SPRITE):
                for dx, ch in enumerate(row):
                    if ch == "#":
                        out.append((left + dx, CANNON_Y + dy, GREEN))
        for i in range(max(0, self.lives - 1)):
            px = 2 + i * 6
            out.append((px, 43, GREEN))
            out.append((px + 1, 43, GREEN))
            out.append((px + 2, 43, GREEN))
            out.append((px + 1, 42, GREEN))
        return out

    def color_at(self, x, y):
        found = None
        for px, py, color in self.pixels():
            if px == x and py == y:
                found = color
        return found

    def draw(self, surface) -> None:
        import pygame

        surface.fill((0, 0, 0))
        width, height = surface.get_size()
        if width == WIDTH and height == HEIGHT:
            for x, y, color in self.pixels():
                if 0 <= x < WIDTH and 0 <= y < HEIGHT:
                    surface.set_at((x, y), color)
            return
        sx = width / float(WIDTH)
        sy = height / float(HEIGHT)
        for x, y, color in self.pixels():
            if x < 0 or y < 0 or x >= WIDTH or y >= HEIGHT:
                continue
            pygame.draw.rect(
                surface,
                color,
                pygame.Rect(int(x * sx), int(y * sy), max(1, int(sx)), max(1, int(sy))),
            )
