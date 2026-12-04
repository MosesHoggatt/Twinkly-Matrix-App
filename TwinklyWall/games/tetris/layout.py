"""How many Tetris wells fit in a play region, and how wide each one is.

Cells stay 2px. A full 90x50 wall fits 4 wells. A narrower region fits fewer.
Chrome (next/hold) is kept when the row still fits; otherwise the wells use a
compact footprint and the row is letterboxed instead of squeezed unreadable.
"""

from __future__ import annotations

from .constants import BORDER_THICKNESS, GRID_HEIGHT, GRID_PIXEL_SIZE, GRID_WIDTH

# Hard cap. A 90px wall at 2px cells lands on 4, which is the required floor.
TETRIS_BOARD_CAP = 6

# Well plus the two 1px side borders. No next/hold gutter.
COMPACT_BOARD_W = GRID_WIDTH * GRID_PIXEL_SIZE + 2 * BORDER_THICKNESS  # 22
# Room for the next box (largest piece is 4 cells) beside the well.
CHROME_W = TETROMINO_CHROME = 4 * GRID_PIXEL_SIZE + BORDER_THICKNESS  # 9
WIDE_BOARD_W = COMPACT_BOARD_W + CHROME_W  # 31
NATIVE_BOARD_H = GRID_HEIGHT * GRID_PIXEL_SIZE  # 50


def _size(region):
    if isinstance(region, dict):
        return int(region.get("w", 0)), int(region.get("h", 0))
    return int(region.w), int(region.h)


def max_tetris_boards(region) -> int:
    """Boards that fit side by side at 2px cells. At least 1, at most the cap.

    Width decides. A short region still returns this count; the presenter
    letterboxes the row instead of dropping the cell size below 2px when the
    row already fits. A full 90-wide wall returns 4.
    """
    width, _height = _size(region)
    if width <= 0:
        return 1
    count = width // COMPACT_BOARD_W
    if count < 1:
        count = 1
    if count > TETRIS_BOARD_CAP:
        count = TETRIS_BOARD_CAP
    return count


def board_stride(count, region_w) -> int:
    """Pixel width of one board for this roster.

    Wide enough for the next box when that row still fits in the region.
    Otherwise the compact well, so four boards stay inside a 90px wall.
    """
    count = int(count)
    if count < 1:
        count = 1
    region_w = int(region_w)
    if count * WIDE_BOARD_W <= region_w:
        return WIDE_BOARD_W
    return COMPACT_BOARD_W


def board_origins(count, region_w):
    """Left-to-right pixel origins of `count` boards in one strip."""
    stride = board_stride(count, region_w)
    return [(index * stride, 0, stride, NATIVE_BOARD_H) for index in range(max(0, int(count)))]


def strip_size(count, region_w):
    """Width and height of the side-by-side strip, in pixels."""
    count = max(0, int(count))
    if count == 0:
        return (1, 1)
    stride = board_stride(count, region_w)
    return (count * stride, NATIVE_BOARD_H)
