"""Space Invaders on the wall.

One phone drives the cannon. The monitor presents this canvas through the
same play-region path as Pong and Life. The rack, bunkers, and cannon are
sized from that rectangle: a 90x50 wall is wide and sparse, and the old
11x5 arcade rack filled it edge to edge. Score and the hi-score file
survive a wave; RESTART is only accepted after game over.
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

# Nominal wall. A stored play region can be smaller; the rack is computed
# from the rectangle actually in use, not from these two numbers.
WIDTH = 90
HEIGHT = 50

# 5x4 sprites with two dark LEDs between them stay readable on this pitch.
# A one-LED gap is the fallback when three sprites would not fit otherwise.
SPRITE_W = 5
SPRITE_H = 4
GAP_X = 2
GAP_Y = 2
PITCH_X = SPRITE_W + GAP_X
PITCH_Y = SPRITE_H + GAP_Y

# The old 11x5 rack at pitch 7 was 75 columns wide on a 90-wide wall, so it
# reached the edge and stepped down almost immediately. Aim for about
# 55-60% of the play width (6-8 columns on 90, never under 3x2) so the
# formation can march before it drops.
FORMATION_WIDTH_MAX = 0.60
MIN_COLS = 3
MAX_COLS = 8
MIN_ROWS = 2
MAX_ROWS = 4
MIN_SIDE_MARGIN = 4
UFO_CLEAR = 4

STEP_X = 2
STEP_Y = 2
# One row lower per wave, and only a few rows in total. The old drop of
# 2 (capped at 8) planted the rack on the bunkers by the later waves.
WAVE_DROP = 1
MAX_WAVE_DROP = 4

# Full wave-1 rack waits just under a second between steps. The arcade
# curve was ~0.6s full and 35ms with one alien left, which overwhelmed
# a casual player. Thinning still speeds the march, and each later wave
# is a little faster, but the floor stays readable.
MARCH_INTERVAL_FULL = 0.92
MARCH_INTERVAL_THIN = 0.36
MARCH_INTERVAL_FLOOR = 0.18
MARCH_WAVE_SCALE = 0.92

CANNON_W = 5
CANNON_H = 3
# Cannon sits on the row above the ground line of a 50-tall wall.
CANNON_Y = HEIGHT - 1 - CANNON_H
CANNON_SPEED = 48.0
SHOT_SPEED = 64.0
HOLD_SEC = 0.25

# Four bunkers across 90 columns. Shorter rectangles drop the count, and
# a rack that leaves no gap above the cannon gets none.
BUNKER_W = 10
BUNKER_H = 5
BUNKER_COUNT_MAX = 4
BUNKER_COLUMNS_PER = 22
BUNKER_CLEAR = 3
UFO_W = 8
UFO_SPEED = 14.0
UFO_INTERVAL = 12.0
# Wave 1 keeps at most two bombs in the air (the old cap was 3 from the
# opening second). Later waves add one at a time.
BOMB_CAP_WAVE1 = 2
BOMB_CAP_MAX = 4
BOMB_SPEED_WAVE1 = 9.0
BOMB_SPEED_PER_WAVE = 1.25
BOMB_SPEED_MAX = 20.0
BOMB_INTERVAL_FULL = 1.8
BOMB_INTERVAL_THIN = 0.70
BOMB_INTERVAL_WAVE_CUT = 0.06
BOMB_INTERVAL_FLOOR = 0.45
BOMB_FIRST_DELAY = 2.2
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


def resolve_invaders_field(wall_width=None, wall_height=None):
    """Play rectangle in wall pixels: x, y, width, height, wall width, wall height.

    Same source as the other wall games. A missing file or a rectangle that
    does not fit this wall uses the full wall.
    """
    wall_w = int(wall_width or WIDTH)
    wall_h = int(wall_height or HEIGHT)
    try:
        from play_region import region_for_game

        region = region_for_game(GAME_NAME)
        x, y, w, h = int(region.x), int(region.y), int(region.w), int(region.h)
        if w > 0 and h > 0 and x >= 0 and y >= 0 and x + w <= wall_w and y + h <= wall_h:
            return x, y, w, h, wall_w, wall_h
    except Exception:
        pass
    return 0, 0, wall_w, wall_h, wall_w, wall_h


def _choose_cols(width):
    """Largest column count whose rack is at most 60% of the width."""
    for pitch_x in (PITCH_X, SPRITE_W + 1):
        chosen = None
        for cols in range(MIN_COLS, MAX_COLS + 1):
            form_w = (cols - 1) * pitch_x + SPRITE_W
            side = (width - form_w) // 2
            if form_w > width - 2 or side < 1:
                break
            fraction = form_w / float(width)
            if fraction <= FORMATION_WIDTH_MAX and side >= MIN_SIDE_MARGIN:
                chosen = cols
        if chosen is not None:
            return chosen, pitch_x
    return MIN_COLS, SPRITE_W + 1


def _bunker_top_for(form_bottom, cannon_y):
    """Bunker row under the starting rack and above the cannon, or None."""
    latest = cannon_y - BUNKER_CLEAR - BUNKER_H
    earliest = form_bottom + 2
    if latest < earliest or latest < 0:
        return None
    return latest


def _choose_rows(height):
    """Tallest readable rack that still clears the cannon."""
    cannon_y = max(0, height - 1 - CANNON_H)
    options = []
    for pitch_y in (PITCH_Y, SPRITE_H + 1):
        for base_y in (UFO_CLEAR, 1, 0):
            for rows in range(MAX_ROWS, MIN_ROWS - 1, -1):
                form_h = (rows - 1) * pitch_y + SPRITE_H
                bottom = base_y + form_h - 1
                if bottom >= cannon_y:
                    continue
                room = _bunker_top_for(bottom, cannon_y) is not None
                options.append((room, rows, pitch_y, base_y))
    if not options:
        return MIN_ROWS, SPRITE_H, 0
    options.sort(reverse=True)
    _room, rows, pitch_y, base_y = options[0]
    return rows, pitch_y, base_y


def _bunker_count_for(width):
    if width < BUNKER_W + 4:
        return 0
    return max(1, min(BUNKER_COUNT_MAX, width // BUNKER_COLUMNS_PER))


def layout_for(width, height):
    """Columns, rows, pitches, and bunker placement for one play rectangle."""
    width = max(1, int(width))
    height = max(1, int(height))
    cols, pitch_x = _choose_cols(width)
    rows, pitch_y, base_y = _choose_rows(height)
    cannon_y = max(0, height - 1 - CANNON_H)
    form_h = (rows - 1) * pitch_y + SPRITE_H
    form_bottom = base_y + form_h - 1
    if form_bottom >= cannon_y:
        base_y = max(0, cannon_y - form_h)
        form_bottom = base_y + form_h - 1
    bunker_top = _bunker_top_for(form_bottom, cannon_y)
    bunkers = _bunker_count_for(width) if bunker_top is not None else 0
    return {
        "cols": cols,
        "rows": rows,
        "pitch_x": pitch_x,
        "pitch_y": pitch_y,
        "base_y": base_y,
        "cannon_y": cannon_y,
        "bunker_top": bunker_top,
        "bunker_count": bunkers,
        "form_w": (cols - 1) * pitch_x + SPRITE_W,
        "form_bottom": form_bottom,
    }


class InvadersGame:
    def __init__(
        self,
        hiscore_path=None,
        rng=None,
        play_width=None,
        play_height=None,
        origin=None,
        wall_width=None,
        wall_height=None,
    ):
        self.hiscore_path = str(hiscore_path or default_hiscore_path())
        self.rng = rng or random.Random()
        self.hi_score = load_hiscore(self.hiscore_path)
        self._roster_ids = ()
        if play_width is None and play_height is None:
            fx, fy, pw, ph, ww, wh = resolve_invaders_field(wall_width, wall_height)
        else:
            pw = int(WIDTH if play_width is None else play_width)
            ph = int(HEIGHT if play_height is None else play_height)
            if origin is None:
                fx, fy = 0, 0
            else:
                fx, fy = int(origin[0]), int(origin[1])
            ww = int(wall_width) if wall_width is not None else max(WIDTH, fx + pw)
            wh = int(wall_height) if wall_height is not None else max(HEIGHT, fy + ph)
        self.field_x = fx
        self.field_y = fy
        self.play_w = pw
        self.play_h = ph
        self.wall_w = ww
        self.wall_h = wh
        spec = layout_for(pw, ph)
        self.cols = spec["cols"]
        self.rows = spec["rows"]
        self.pitch_x = spec["pitch_x"]
        self.pitch_y = spec["pitch_y"]
        self.base_y = spec["base_y"]
        self.cannon_y = spec["cannon_y"]
        self.bunker_top = spec["bunker_top"]
        self.bunker_count = spec["bunker_count"]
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
        self.cannon_x = (self.play_w - CANNON_W) / 2.0
        self.player_shot = None
        self.bombs = []
        self.ufo = None
        self._ufo_dir = 1
        self._ufo_timer = 9.0
        self._bomb_timer = BOMB_FIRST_DELAY
        self._bomb_kind = 0
        self._march_timer = 0.0
        self.respawn_timer = 0.0
        self.time = 0.0
        self.bunkers = self._build_bunkers()
        self._spawn_formation()

    def _build_bunkers(self):
        count = self.bunker_count
        top = self.bunker_top
        if not count or top is None:
            return []
        span = count * BUNKER_W
        gap = max(2, (self.play_w - span) // (count + 1))
        used = span + gap * (count - 1)
        if used > self.play_w:
            gap = 2
            used = span + gap * (count - 1)
        margin = max(0, (self.play_w - used) // 2)
        bunkers = []
        for index in range(count):
            left = margin + index * (BUNKER_W + gap)
            pixels = set()
            for dy, row in enumerate(BUNKER_ROWS):
                for dx, ch in enumerate(row):
                    if ch == "#":
                        pixels.add((left + dx, top + dy))
            bunkers.append(Bunker(pixels))
        return bunkers

    def _formation_origin(self):
        form_w = (self.cols - 1) * self.pitch_x + SPRITE_W
        x = max(0, (self.play_w - form_w) // 2)
        drop = min(MAX_WAVE_DROP, (self.wave - 1) * WAVE_DROP)
        form_h = (self.rows - 1) * self.pitch_y + SPRITE_H
        y = self.base_y + drop
        limit = self.cannon_y - form_h
        if y > limit:
            y = max(0, limit)
        return x, y

    def _spawn_formation(self) -> None:
        self.invaders = [
            Invader(col, row) for row in range(self.rows) for col in range(self.cols)
        ]
        self.origin_x, self.origin_y = self._formation_origin()
        self.direction = 1
        self.frame = 0

    def alive_count(self) -> int:
        return sum(1 for inv in self.invaders if inv.alive)

    def pos(self, inv):
        return self.origin_x + inv.col * self.pitch_x, self.origin_y + inv.row * self.pitch_y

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
        """Shorter as the rack thins, and a little shorter on later waves."""
        total = len(self.invaders)
        if total < 1:
            total = 1
        alive = self.alive_count()
        if alive < 1:
            alive = 1
        if alive > total:
            alive = total
        fullness = (alive - 1) / float(total - 1) if total > 1 else 0.0
        interval = MARCH_INTERVAL_THIN + (MARCH_INTERVAL_FULL - MARCH_INTERVAL_THIN) * fullness
        interval *= MARCH_WAVE_SCALE ** (max(int(self.wave), 1) - 1)
        if interval < MARCH_INTERVAL_FLOOR:
            return MARCH_INTERVAL_FLOOR
        return interval

    def bomb_cap(self) -> int:
        extra = max(0, int(self.wave) - 1)
        return min(BOMB_CAP_MAX, BOMB_CAP_WAVE1 + extra)

    def bomb_interval(self) -> float:
        total = len(self.invaders)
        if total < 1:
            total = 1
        alive = self.alive_count()
        if alive < 1:
            alive = 1
        fullness = min(1.0, alive / float(total))
        interval = BOMB_INTERVAL_THIN + (BOMB_INTERVAL_FULL - BOMB_INTERVAL_THIN) * fullness
        interval -= BOMB_INTERVAL_WAVE_CUT * max(0, int(self.wave) - 1)
        if interval < BOMB_INTERVAL_FLOOR:
            return BOMB_INTERVAL_FLOOR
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
        if self.direction > 0 and right + STEP_X >= self.play_w:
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
        if bottom is None or bottom < self.cannon_y:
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
            self.cannon_y - 1,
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
        self.cannon_x = (self.play_w - CANNON_W) / 2.0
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
        if self.base_y < len(UFO_SPRITE):
            self.ufo = None
            return None
        if direction is None:
            direction = self._ufo_dir
        direction = 1 if int(direction) >= 0 else -1
        if x is None:
            x = -UFO_W if direction > 0 else self.play_w
        self.ufo = Ufo(x, 0, direction)
        self._ufo_dir = -direction
        return self.ufo

    def drop_bomb(self) -> bool:
        if len(self.bombs) >= self.bomb_cap() or self.phase != "playing":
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
        speed = min(
            BOMB_SPEED_MAX,
            BOMB_SPEED_WAVE1 + BOMB_SPEED_PER_WAVE * max(0, int(self.wave) - 1),
        )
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
        if iy < 0 or iy >= self.play_h:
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
        return left <= ix < left + CANNON_W and self.cannon_y <= iy < self.cannon_y + CANNON_H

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
        limit = float(self.play_w - CANNON_W)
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
            if max(y for _x, y in cells) >= self.play_h - 1:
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
                self._ufo_timer = UFO_INTERVAL
            return
        self.ufo.x += self.ufo.direction * UFO_SPEED * dt
        if self.ufo.direction > 0 and self.ufo.x > self.play_w:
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
        for x in range(self.play_w):
            out.append((x, self.play_h - 1, GREEN))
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
                        out.append((left + dx, self.cannon_y + dy, GREEN))
        life_y = self.cannon_y - 3
        if life_y >= 1:
            for i in range(max(0, self.lives - 1)):
                px = 2 + i * 6
                if px + 2 >= self.play_w:
                    break
                out.append((px, life_y, GREEN))
                out.append((px + 1, life_y, GREEN))
                out.append((px + 2, life_y, GREEN))
                out.append((px + 1, life_y - 1, GREEN))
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
        ox, oy = self.field_x, self.field_y
        if width == self.wall_w and height == self.wall_h:
            for x, y, color in self.pixels():
                px = ox + x
                py = oy + y
                if 0 <= px < width and 0 <= py < height:
                    surface.set_at((px, py), color)
            return
        if width == self.play_w and height == self.play_h:
            for x, y, color in self.pixels():
                if 0 <= x < width and 0 <= y < height:
                    surface.set_at((x, y), color)
            return
        sx = width / float(self.play_w)
        sy = height / float(self.play_h)
        for x, y, color in self.pixels():
            if x < 0 or y < 0 or x >= self.play_w or y >= self.play_h:
                continue
            pygame.draw.rect(
                surface,
                color,
                pygame.Rect(int(x * sx), int(y * sy), max(1, int(sx)), max(1, int(sy))),
            )
