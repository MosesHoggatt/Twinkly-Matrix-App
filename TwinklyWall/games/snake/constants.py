"""Snake tuning. Grid size comes from the shared wall frame buffer."""

from __future__ import annotations

import math
from typing import NamedTuple, Tuple

from frame_buffer import _HEIGHT as WALL_HEIGHT
from frame_buffer import _WIDTH as WALL_WIDTH

GAME_NAME = "snake"

# Full wall size. The match itself is the inset play rectangle from play_layout.
# Do not hardcode 90x50 here.
GRID_WIDTH = int(WALL_WIDTH)
GRID_HEIGHT = int(WALL_HEIGHT)

# gamemode_selection values passed through the existing join API (same field Tetris uses).
GAMEMODE_CLASSIC = 0
GAMEMODE_MODERN = 1

START_LENGTH = 3
RESPAWN_DELAY_SECONDS = 2.5

# Long axis should take about this long to cross at the base speed (10–15s window).
# The long axis is measured in game cells, not wall pixels. On the 90x50 layout
# that is 44 cells, so the base rate is 44/12.5 = 3.52 cells/s (7.04 wall px/s).
CROSS_AXIS_SECONDS = 12.5

# Per-snake speed. interval = base_interval / multiplier.
# multiplier = min(MAX, 1 + SPEEDUP_PER_SEGMENT * (length - START_LENGTH)).
# +4% per segment past the start length, capped at 2x so a ~90-wide field
# still takes about 6s to cross at the cap.
# length 3 -> 1.00x, 10 -> 1.28x, 20 -> 1.68x, 40 -> 2.00x.
SPEEDUP_PER_SEGMENT = 0.04
MAX_SPEED_MULTIPLIER = 2.0

# Food count scales with game-cell area, not wall pixels.
# 44*21/600 = 1.54, which the minimum below lifts to 4 pellets.
FOOD_CELLS_PER_PELLET = 600
FOOD_MIN = 4
FOOD_MAX = 12
# Food stays off the outer ring of play cells (one cell in from the border).
FOOD_EDGE_INSET = 1

# Each game cell is a 2x2 block of wall pixels. Logic runs on the cell grid.
# The snake itself is drawn as a 1-wall-pixel line through those cells.
PIXELS_PER_CELL = 2
# Both axes stay at least this many cells when the region can hold them
# (MIN_CELL_AXIS * PIXELS_PER_CELL, plus whatever band and border still fit).
MIN_CELL_AXIS = 4

# Top score band, then a 1px border, then the cells snakes can occupy.
# On a 90x50 wall that is band rows 0-5, border, play origin (1, 7), 88x42
# wall pixels, which is 44 x 21 game cells.
SCORE_BAND_HEIGHT = 6
BORDER_WIDTH = 1
BORDER_COLOR = (40, 40, 60)
DOT_SPACING = 2
PLAYER_GAP = 4
NEW_POINT_PULSE_SECONDS = 0.6

# Modern path collision, in game cells. A radius of 0.45 cells is 0.9 wall pixels,
# so parallel snakes one cell apart (a 1px dark gap) still miss each other.
# Neck is ignored so a snake does not die on its own head.
BODY_RADIUS = 0.45
HEAD_ON_DISTANCE = 0.55
NECK_CLEARANCE = 1.25
# Previous pickup radius was 0.75 cells, and only Modern used it.
# Classic matched the food cell exactly. Both modes now use this scaled radius.
EAT_RADIUS_SCALE = 1.3
EAT_RADIUS = 0.75 * EAT_RADIUS_SCALE
MAX_SUBSTEP_SECONDS = 0.05
MAX_SUBSTEPS = 40

# Latest-wins input. Dedicated UDP port so we do not share DDP (4048/4049) or Flask (5000).
SNAKE_UDP_PORT = 5010
SNAKE_UDP_MAX_BYTES = 512

BACKGROUND = (0, 0, 0)
FOOD_COLOR = (255, 255, 255)
FOOD_COLOR_DIM = (190, 190, 190)
HEAD_BRIGHTEN = 0.55

# 16 bright, well-separated LED colors. Reused only after the palette is exhausted.
PLAYER_COLORS = (
    (255, 40, 40),
    (255, 140, 0),
    (255, 220, 0),
    (170, 255, 0),
    (40, 230, 50),
    (0, 230, 150),
    (0, 220, 230),
    (0, 150, 255),
    (50, 70, 255),
    (140, 40, 255),
    (210, 30, 255),
    (255, 40, 190),
    (255, 70, 120),
    (255, 170, 190),
    (255, 190, 80),
    (140, 255, 190),
)

LOCAL_PLAYER_ID = "local"


class PlayLayout(NamedTuple):
    play_x: int
    play_y: int
    play_w: int
    play_h: int
    band: int
    border: int
    region_w: int
    region_h: int


def play_layout(width: int, height: int) -> PlayLayout:
    """Score band on top, 1px border, then an even play rect of 2x2 game cells.

    On a 90x50 wall this is still band 6, border 1, play origin (1, 7), 88x42
    wall pixels (44x21 cells). An odd remainder is trimmed off the right and
    the bottom so every cell is a whole 2x2 block. If that trim would leave
    fewer than MIN_CELL_AXIS cells on an axis, the band shrinks, then the
    border, until the grid is playable or the region itself is smaller than that.
    """
    width = max(0, int(width))
    height = max(0, int(height))
    if width < 1 or height < 1:
        return PlayLayout(0, 0, max(width, 1), max(height, 1), 0, 0, max(width, 1), max(height, 1))

    def candidate(band: int, border: int):
        inner_w = width - 2 * border
        inner_h = height - band - 2 * border
        play_w = inner_w - (inner_w % PIXELS_PER_CELL)
        play_h = inner_h - (inner_h % PIXELS_PER_CELL)
        if play_w < PIXELS_PER_CELL or play_h < PIXELS_PER_CELL:
            return None
        return (band, border, play_w, play_h)

    chosen = None
    for band in range(min(SCORE_BAND_HEIGHT, height), -1, -1):
        found = False
        for border in range(min(BORDER_WIDTH, max(0, width // 2)), -1, -1):
            item = candidate(band, border)
            if item is None:
                continue
            cols = item[2] // PIXELS_PER_CELL
            rows = item[3] // PIXELS_PER_CELL
            if cols >= MIN_CELL_AXIS and rows >= MIN_CELL_AXIS:
                chosen = item
                found = True
                break
        if found:
            break

    if chosen is None:
        best_rank = None
        for band in range(0, min(SCORE_BAND_HEIGHT, height) + 1):
            for border in range(0, min(BORDER_WIDTH, max(0, width // 2)) + 1):
                item = candidate(band, border)
                if item is None:
                    continue
                cells = (item[2] // PIXELS_PER_CELL) * (item[3] // PIXELS_PER_CELL)
                rank = (cells, item[0], item[1])
                if best_rank is None or rank > best_rank:
                    best_rank = rank
                    chosen = item

    if chosen is None:
        return PlayLayout(0, 0, max(width, 1), max(height, 1), 0, 0, max(width, 1), max(height, 1))

    band, border, play_w, play_h = chosen
    return PlayLayout(border, band + border, play_w, play_h, band, border, width, height)


def cell_dimensions(play_w: int, play_h: int) -> Tuple[int, int]:
    """Game-cell axes covered by an even play rect. At least 1x1."""
    cols = max(1, int(play_w) // PIXELS_PER_CELL)
    rows = max(1, int(play_h) // PIXELS_PER_CELL)
    return cols, rows


def snake_grid_info(wall_width: int, wall_height: int) -> dict:
    """Cell grid and the wall-pixel play rect for the snake region on this wall."""
    layout, origin_x, origin_y = snake_screen_layout(wall_width, wall_height)
    cols, rows = cell_dimensions(layout.play_w, layout.play_h)
    return {
        "cell_cols": cols,
        "cell_rows": rows,
        "play_pixels_w": layout.play_w,
        "play_pixels_h": layout.play_h,
        "pixels_per_cell": PIXELS_PER_CELL,
        "play_origin_x": origin_x + layout.play_x,
        "play_origin_y": origin_y + layout.play_y,
        "band": layout.band,
        "border": layout.border,
    }


def max_dots_per_row(width: int, spacing: int = DOT_SPACING) -> int:
    """How many 1px score dots fit on one band row at the given pitch."""
    if width <= 0 or spacing <= 0:
        return 0
    return 1 + (width - 1) // spacing


def _allocated_region(wall_width: int, wall_height: int) -> Tuple[int, int, int, int]:
    """Snake override, else the shared play rectangle, else the full wall."""
    width = int(wall_width)
    height = int(wall_height)
    try:
        from play_region import region_for_game

        region = region_for_game("snake")
        x, y, w, h = int(region.x), int(region.y), int(region.w), int(region.h)
        if w > 0 and h > 0 and x >= 0 and y >= 0 and x + w <= width and y + h <= height:
            return x, y, w, h
    except Exception:
        pass
    return 0, 0, width, height


def snake_screen_layout(wall_width: int, wall_height: int):
    """Allocated rectangle plus the band/border/play layout inside it."""
    x, y, w, h = _allocated_region(wall_width, wall_height)
    return play_layout(w, h), x, y


def resolve_snake_play_region(wall_width: int, wall_height: int):
    """Inner playfield in wall pixels: (x, y, width, height).

    The score band and the border sit outside this rectangle. Match size and
    the blit origin of the cells snakes occupy both use this tuple.
    """
    layout, x, y = snake_screen_layout(wall_width, wall_height)
    return x + layout.play_x, y + layout.play_y, layout.play_w, layout.play_h


def food_target_count(width: int, height: int) -> int:
    raw = int(round((width * height) / float(FOOD_CELLS_PER_PELLET)))
    return max(FOOD_MIN, min(FOOD_MAX, raw))


def cells_per_second(width: int, height: int) -> float:
    long_axis = max(1, max(width, height))
    return long_axis / CROSS_AXIS_SECONDS


def classic_step_interval(width: int, height: int) -> float:
    return 1.0 / cells_per_second(width, height)


def speed_multiplier(length: float) -> float:
    extra = max(0.0, float(length) - START_LENGTH)
    return min(MAX_SPEED_MULTIPLIER, 1.0 + extra * SPEEDUP_PER_SEGMENT)


def brighten(color: tuple) -> tuple:
    return tuple(min(255, int(c + (255 - c) * HEAD_BRIGHTEN)) for c in color[:3])


def snap_heading(heading: float) -> "object":
    """Nearest cardinal direction for a continuous heading (y-down)."""
    from .enums import Direction

    best = Direction.RIGHT
    best_delta = 999.0
    for direction in Direction:
        delta = abs(math.atan2(math.sin(heading - direction.heading()), math.cos(heading - direction.heading())))
        if delta < best_delta:
            best = direction
            best_delta = delta
    return best
