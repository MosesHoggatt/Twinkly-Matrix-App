"""Snake tuning. Grid size comes from the shared wall frame buffer."""

from __future__ import annotations

import math

from frame_buffer import _HEIGHT as WALL_HEIGHT
from frame_buffer import _WIDTH as WALL_WIDTH

GAME_NAME = "snake"

# Full-wall playfield: one LED == one cell. Do not hardcode 90x50 here.
GRID_WIDTH = int(WALL_WIDTH)
GRID_HEIGHT = int(WALL_HEIGHT)

# gamemode_selection values passed through the existing join API (same field Tetris uses).
GAMEMODE_CLASSIC = 0
GAMEMODE_MODERN = 1

START_LENGTH = 3
RESPAWN_DELAY_SECONDS = 2.5

# Long axis should take about this long to cross at the base speed (10–15s window).
CROSS_AXIS_SECONDS = 12.5
SPEEDUP_PER_SEGMENT = 0.008
MAX_SPEED_MULTIPLIER = 1.25

# Food count scales with area. 90*50/600 = 7.5 -> 8 pellets.
FOOD_CELLS_PER_PELLET = 600
FOOD_MIN = 4
FOOD_MAX = 12

# Modern path collision (cells). Neck is ignored so a snake does not die on its own head.
BODY_RADIUS = 0.45
HEAD_ON_DISTANCE = 0.55
NECK_CLEARANCE = 1.25
EAT_RADIUS = 0.75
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


def resolve_snake_play_region(wall_width: int, wall_height: int):
    """Playfield in wall pixels: (x, y, width, height).

    Same source as the other wall games: play_region.region_for_game("snake").
    That is the snake override when one is stored, otherwise the shared
    rectangle. The match size and the blit origin both read this tuple.
    A helper failure, or a rect that does not fit this wall, uses the full wall.
    """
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
