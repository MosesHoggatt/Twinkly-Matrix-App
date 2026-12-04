"""Conway Life on a 45x25 board. Each cell is 2x2 wall pixels (90x50).

Editing and the simulation share one overlay: joined phones see taps on the
wall immediately, and Start runs the rules on that same grid.
"""

from __future__ import annotations

import random

from game_players import get_active_players_for_game, index_for_player
from players import next_input, set_input_handler

GAME_NAME = "life"
COLS = 45
ROWS = 25
MIN_SPEED = 1.0
MAX_SPEED = 12.0


def next_generation(grid):
    """One B3/S23 step. Cells outside the board stay dead."""
    rows = len(grid)
    cols = len(grid[0]) if rows else 0
    nxt = [[0 for _ in range(cols)] for _ in range(rows)]
    for y in range(rows):
        for x in range(cols):
            neighbors = 0
            for dy in (-1, 0, 1):
                yy = y + dy
                if yy < 0 or yy >= rows:
                    continue
                for dx in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    xx = x + dx
                    if 0 <= xx < cols and grid[yy][xx]:
                        neighbors += 1
            if grid[y][x]:
                nxt[y][x] = 1 if neighbors in (2, 3) else 0
            else:
                nxt[y][x] = 1 if neighbors == 3 else 0
    return nxt


class LifeGame:
    def __init__(self, cols=COLS, rows=ROWS):
        self.cols = int(cols)
        self.rows = int(rows)
        self.grid = [[0 for _ in range(self.cols)] for _ in range(self.rows)]
        self.running = False
        self.speed = 6.0
        self.generation = 0
        self._accum = 0.0
        self._roster_ids = ()

    def toggle(self, x, y) -> bool:
        """Flip one cell. Ignored while the simulation is running."""
        if self.running:
            return False
        try:
            x = int(x)
            y = int(y)
        except (TypeError, ValueError):
            return False
        if not (0 <= x < self.cols and 0 <= y < self.rows):
            return False
        self.grid[y][x] = 0 if self.grid[y][x] else 1
        return True

    def set_running(self, running) -> None:
        self.running = bool(running)
        if not self.running:
            self._accum = 0.0

    def step(self) -> None:
        self.grid = next_generation(self.grid)
        self.generation += 1

    def clear(self) -> None:
        self.grid = [[0 for _ in range(self.cols)] for _ in range(self.rows)]
        self.running = False
        self.generation = 0
        self._accum = 0.0

    def random_fill(self, density=0.28, rng=None) -> None:
        source = rng if rng is not None else random
        self.grid = [
            [1 if source.random() < density else 0 for _ in range(self.cols)]
            for _ in range(self.rows)
        ]
        self.generation = 0
        self._accum = 0.0

    def set_speed(self, speed) -> None:
        try:
            value = float(speed)
        except (TypeError, ValueError):
            return
        if value < MIN_SPEED:
            value = MIN_SPEED
        elif value > MAX_SPEED:
            value = MAX_SPEED
        self.speed = value

    def tick(self, dt) -> None:
        if not self.running or dt <= 0 or self.speed <= 0:
            return
        self._accum += dt
        interval = 1.0 / self.speed
        steps = 0
        while self._accum >= interval and steps < 4:
            self.step()
            self._accum -= interval
            steps += 1
        if self._accum > interval:
            self._accum = 0.0

    def pump(self) -> None:
        roster = get_active_players_for_game(GAME_NAME)
        ids = tuple(player.player_id for player in roster)
        if ids != self._roster_ids:
            for index, player in enumerate(roster):
                set_input_handler(player.player_id, self._make_handler(index))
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
        snapshot = self.snapshot()
        for index, player in enumerate(roster):
            state = getattr(player, "game_state", None)
            if not isinstance(state, dict):
                continue
            state.update(snapshot)
            state["player_index"] = index_for_player(player, index)

    def snapshot(self) -> dict:
        return {
            "phase": "playing" if self.running else "paused",
            "running": self.running,
            "speed": self.speed,
            "generation": self.generation,
            "cols": self.cols,
            "rows": self.rows,
            "score": 0,
            "level": 1,
            "lines": self.generation,
            "grid": [
                "".join("1" if cell else "0" for cell in row)
                for row in self.grid
            ],
        }

    def handle_command(self, _player_index, payload) -> None:
        cmd = str(payload.get("cmd", "")).strip().upper()
        if cmd == "TOGGLE":
            self.toggle(payload.get("x", -1), payload.get("y", -1))
        elif cmd == "START":
            self.set_running(True)
        elif cmd == "PAUSE":
            self.set_running(False)
        elif cmd == "STEP":
            self.step()
        elif cmd == "CLEAR":
            self.clear()
        elif cmd == "RANDOM":
            self.random_fill()
        elif cmd == "SPEED":
            self.set_speed(payload.get("speed", payload.get("value")))

    def draw(self, surface) -> None:
        import pygame

        surface.fill((0, 0, 0))
        width, height = surface.get_size()
        if self.cols <= 0 or self.rows <= 0:
            return
        cell_w = width / float(self.cols)
        cell_h = height / float(self.rows)
        color = (0, 210, 255)
        for y, row in enumerate(self.grid):
            for x, cell in enumerate(row):
                if not cell:
                    continue
                pygame.draw.rect(
                    surface,
                    color,
                    pygame.Rect(
                        int(x * cell_w),
                        int(y * cell_h),
                        max(1, int(cell_w)),
                        max(1, int(cell_h)),
                    ),
                )

    def _make_handler(self, index):
        def handle(_player, payload, player_index=index):
            self.handle_command(player_index, payload)

        return handle
