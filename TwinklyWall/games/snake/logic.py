"""Headless Snake match. Classic is a 4-direction grid. Modern is any-angle.

Movement, food, and collisions are in game cells. Each cell is a 2x2 block of
wall pixels, and the snake is drawn as a 1-wall-pixel line through those cells.
Leaving the play area wraps to the opposite edge, one cell at a time. Self and
other snakes still kill, including across that seam.
"""

from __future__ import annotations

import math
import random
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .constants import (
    BACKGROUND,
    BORDER_COLOR,
    BORDER_WIDTH,
    DOT_SPACING,
    EAT_RADIUS,
    FOOD_COLOR,
    FOOD_COLOR_DIM,
    FOOD_EDGE_INSET,
    PIXELS_PER_CELL,
    MAX_SUBSTEP_SECONDS,
    MAX_SUBSTEPS,
    NEW_POINT_PULSE_SECONDS,
    PLAYER_COLORS,
    PLAYER_GAP,
    RESPAWN_DELAY_SECONDS,
    SCORE_BAND_HEIGHT,
    START_LENGTH,
    brighten,
    classic_step_interval,
    food_target_count,
    speed_multiplier,
)
from .enums import DeathReason, Direction, GameMode
from .geometry import dist, trim_polyline

Cell = Tuple[int, int]
Point = Tuple[float, float]


class SnakeEntity:
    def __init__(self, player_id: str, color: tuple, mode: GameMode):
        self.player_id = player_id
        self.color = color
        self.mode = mode
        self.alive = False
        self.score = 0
        self.death_reason: Optional[str] = None
        self.respawn_at = 0.0
        self.last_seq = -1
        self.cells: List[Cell] = []
        self.direction = Direction.RIGHT
        self.buffered: Optional[Direction] = None
        self.accum = 0.0
        self.points: List[Point] = []
        self.heading = 0.0
        self.target_length = float(START_LENGTH)
        self.pending_direction: Optional[Direction] = None
        self.pending_heading: Optional[float] = None
        self.last_score_time: Optional[float] = None

    @property
    def length(self) -> int:
        if self.mode == GameMode.CLASSIC:
            return len(self.cells) if self.alive else int(self.target_length)
        return int(round(self.target_length))

    def buffer_turn(self, direction: Direction) -> None:
        """One buffered cardinal turn. Latest call wins. 180 into the neck is ignored."""
        if self.mode != GameMode.CLASSIC:
            self.pending_direction = direction
            return
        if not self.alive:
            self.pending_direction = direction
            return
        if len(self.cells) > 1 and direction == self.direction.opposite():
            return
        self.buffered = direction

    def set_heading(self, heading: float) -> None:
        if not self.alive:
            self.pending_heading = heading
            return
        if self.mode == GameMode.MODERN:
            self.heading = heading
        else:
            from .constants import snap_heading
            self.buffer_turn(snap_heading(heading))

    def note_score(self, now: float) -> None:
        self.score += 1
        self.last_score_time = now


class SnakeMatch:
    def __init__(self, width: int, height: int, target_food: Optional[int] = None, rng: Optional[random.Random] = None):
        self.width = int(width)
        self.height = int(height)
        self.target_food = food_target_count(self.width, self.height) if target_food is None else int(target_food)
        self.rng = rng or random.Random()
        self.snakes: Dict[str, SnakeEntity] = {}
        self.food: set = set()
        self.time = 0.0
        self._session_colors: Dict[str, tuple] = {}
        self._palette = list(PLAYER_COLORS)
        self.rng.shuffle(self._palette)
        self.step_interval = classic_step_interval(self.width, self.height)
        self.events: List[tuple] = []

    def sync_players(self, player_ids: Sequence[str], modes: Optional[dict] = None) -> None:
        modes = modes or {}
        wanted = []
        seen = set()
        for pid in player_ids:
            if pid not in seen:
                wanted.append(pid)
                seen.add(pid)
        for pid in list(self.snakes):
            if pid not in seen:
                self.remove_player(pid)
        for pid in wanted:
            if pid not in self.snakes:
                self.add_player(pid, modes.get(pid, GameMode.CLASSIC))

    def add_player(self, player_id: str, mode=GameMode.CLASSIC, cells=None, direction=None, points=None, heading=None) -> SnakeEntity:
        mode = GameMode.from_value(mode)
        color = self._color_for(player_id)
        snake = self.snakes.get(player_id)
        if snake is None:
            snake = SnakeEntity(player_id, color, mode)
            self.snakes[player_id] = snake
        snake.color = color
        snake.mode = mode
        snake.death_reason = None
        if cells is not None:
            snake.mode = GameMode.CLASSIC
            snake.cells = list(cells)
            snake.direction = direction or Direction.RIGHT
            snake.alive = True
            snake.target_length = float(len(snake.cells))
            snake.buffered = None
            snake.points = [(c + 0.5, r + 0.5) for c, r in snake.cells]
            snake.heading = snake.direction.heading()
        elif points is not None:
            snake.mode = GameMode.MODERN
            snake.points = [tuple(p) for p in points]
            snake.heading = 0.0 if heading is None else float(heading)
            snake.alive = True
            snake.target_length = float(START_LENGTH if len(points) < 2 else max(START_LENGTH, _arc(points) + 1.0))
            snake.cells = []
        else:
            self._spawn(snake)
        self._apply_pending(snake)
        self._maintain_food()
        return snake

    def remove_player(self, player_id: str) -> None:
        self.snakes.pop(player_id, None)
        self._maintain_food()

    def color_of(self, player_id: str):
        return self._session_colors.get(player_id)

    def apply_record(self, player_id: str, seq: int, mode=None, direction=None, heading=None) -> bool:
        """Latest-wins. A seq that is not newer than the last applied seq is ignored.

        Mode is chosen when the player joins. Later packets do not switch it.
        """
        snake = self.snakes.get(player_id)
        if snake is None:
            return False
        if seq <= snake.last_seq:
            return False
        snake.last_seq = seq
        if snake.mode == GameMode.MODERN and heading is not None:
            snake.set_heading(float(heading))
        elif direction is not None:
            snake.buffer_turn(direction)
        elif heading is not None:
            snake.set_heading(float(heading))
        return True

    def tick(self, dt: float) -> None:
        if dt < 0.0:
            return
        self.time += dt
        self._respawn_due()
        remaining = dt
        steps = 0
        while remaining > 1e-5 and steps < MAX_SUBSTEPS:
            step = min(remaining, MAX_SUBSTEP_SECONDS)
            self._integrate(step)
            remaining -= step
            steps += 1
        self._maintain_food()

    def step_classic(self) -> None:
        """Move every living classic snake one cell. Modern snakes stay put."""
        movers = [s for s in self.snakes.values() if s.alive and s.mode == GameMode.CLASSIC]
        proposals = {}
        for snake in movers:
            nxt = self._propose_classic(snake)
            if nxt is not None:
                proposals[snake.player_id] = nxt
        self._resolve(proposals, modern_ids=set())
        self._maintain_food()

    def step_modern(self, distance: float) -> None:
        """Advance every living modern snake `distance` cells along its heading."""
        proposals = {}
        for snake in list(self.snakes.values()):
            if not snake.alive or snake.mode != GameMode.MODERN:
                continue
            old = snake.points[0]
            new = (old[0] + math.cos(snake.heading) * distance, old[1] + math.sin(snake.heading) * distance)
            proposals[snake.player_id] = (old, new)
        self._resolve(proposals, modern_ids=set(proposals))
        self._maintain_food()

    def occupied_cells(self) -> set:
        cells = set()
        for snake in self.snakes.values():
            if not snake.alive:
                continue
            cells.update(self._solid_cells(snake))
        return cells

    def snapshot(self, player_id: str) -> dict:
        snake = self.snakes.get(player_id)
        if snake is None:
            return {
                "score": 0,
                "length": 0,
                "alive": False,
                "color": list(self._session_colors[player_id]) if player_id in self._session_colors else None,
                "mode": "classic",
                "status": "gone",
                "respawn_in": 0.0,
            }
        respawn_in = 0.0
        if not snake.alive:
            respawn_in = max(0.0, snake.respawn_at - self.time)
        return {
            "score": snake.score,
            "length": snake.length if snake.alive else int(snake.target_length),
            "alive": snake.alive,
            "color": list(snake.color),
            "mode": "modern" if snake.mode == GameMode.MODERN else "classic",
            "status": "alive" if snake.alive else "respawning",
            "respawn_in": respawn_in,
            "death_reason": snake.death_reason,
        }

    def score_players(self) -> List[dict]:
        """One entry per snake, in join order. Score is food eaten."""
        rows = []
        for snake in self.snakes.values():
            rows.append({
                "id": snake.player_id,
                "color": tuple(snake.color[:3]),
                "score": int(snake.score),
                "last_score_time": snake.last_score_time,
            })
        return rows

    def render_grid(self) -> List[List[tuple]]:
        """Play-area wall pixels. Snakes are 1px lines; food is a 2x2 sparkle."""
        px_w = self.width * PIXELS_PER_CELL
        px_h = self.height * PIXELS_PER_CELL
        grid = [[BACKGROUND for _ in range(px_w)] for _ in range(px_h)]
        corner_dim = int(self.time * 4) % 2 == 0
        for cell in self.food:
            self._paint_food(grid, cell, corner_dim)
        for snake in self.snakes.values():
            if not snake.alive:
                continue
            cells = self._solid_cells(snake)
            for x, y, head in thin_snake_pixels(cells, self.width, self.height):
                self._paint(grid, x, y, brighten(snake.color) if head else snake.color)
        return grid

    def render_region(self, band: int = SCORE_BAND_HEIGHT, border: int = BORDER_WIDTH) -> List[List[tuple]]:
        """Score band, then the border, then the play grid. Snakes cannot cover the border."""
        play = self.render_grid()
        return compose_region_frame(play, self.score_players(), self.time, band=band, border=border)

    def _paint(self, grid, x: int, y: int, color) -> None:
        if not grid or not grid[0]:
            return
        if 0 <= y < len(grid) and 0 <= x < len(grid[0]):
            grid[y][x] = tuple(color[:3])

    def _paint_food(self, grid, cell: Cell, corner_dim: bool) -> None:
        """2x2 white block. The corner pixel pulses dim so the pellet reads at this scale."""
        ox = cell[0] * PIXELS_PER_CELL
        oy = cell[1] * PIXELS_PER_CELL
        for dy in range(PIXELS_PER_CELL):
            for dx in range(PIXELS_PER_CELL):
                color = FOOD_COLOR
                if corner_dim and dx == PIXELS_PER_CELL - 1 and dy == PIXELS_PER_CELL - 1:
                    color = FOOD_COLOR_DIM
                self._paint(grid, ox + dx, oy + dy, color)

    def _color_for(self, player_id: str) -> tuple:
        existing = self._session_colors.get(player_id)
        if existing is not None:
            return existing
        used = set(self._session_colors.values())
        for color in self._palette:
            if color not in used:
                self._session_colors[player_id] = color
                return color
        color = PLAYER_COLORS[len(self._session_colors) % len(PLAYER_COLORS)]
        self._session_colors[player_id] = color
        return color

    def _spawn(self, snake: SnakeEntity) -> bool:
        for _ in range(80):
            if snake.mode == GameMode.MODERN:
                if self._try_spawn_modern(snake):
                    return True
            elif self._try_spawn_classic(snake):
                return True
        snake.alive = False
        snake.cells = []
        snake.points = []
        snake.respawn_at = self.time
        return False

    def _try_spawn_classic(self, snake: SnakeEntity) -> bool:
        direction = snake.pending_direction or self.rng.choice(list(Direction))
        occupied = self.occupied_cells() | set(self.food)
        x = self.rng.randrange(self.width)
        y = self.rng.randrange(self.height)
        cells = []
        for i in range(START_LENGTH):
            cx = x - direction.dx * i
            cy = y - direction.dy * i
            if not self._in_bounds(cx, cy) or (cx, cy) in occupied:
                return False
            cells.append((cx, cy))
        snake.cells = cells
        snake.direction = direction
        snake.points = [(c + 0.5, r + 0.5) for c, r in cells]
        snake.heading = direction.heading()
        snake.target_length = float(START_LENGTH)
        snake.alive = True
        snake.buffered = None
        snake.accum = 0.0
        snake.death_reason = None
        snake.pending_direction = None
        return True

    def _try_spawn_modern(self, snake: SnakeEntity) -> bool:
        heading = snake.pending_heading if snake.pending_heading is not None else self.rng.random() * math.tau
        dx = math.cos(heading)
        dy = math.sin(heading)
        occupied = self.occupied_cells() | set(self.food)
        hx = self.rng.uniform(1.5, max(1.51, self.width - 1.5))
        hy = self.rng.uniform(1.5, max(1.51, self.height - 1.5))
        points = []
        for i in range(START_LENGTH):
            px = hx - dx * i
            py = hy - dy * i
            if px < 0.0 or py < 0.0 or px >= self.width or py >= self.height:
                return False
            cell = (math.floor(px), math.floor(py))
            if cell in occupied:
                return False
            points.append((px, py))
        snake.points = points
        snake.heading = heading
        snake.cells = []
        snake.target_length = float(START_LENGTH)
        snake.alive = True
        snake.accum = 0.0
        snake.death_reason = None
        snake.pending_heading = None
        return True

    def _apply_pending(self, snake: SnakeEntity) -> None:
        if snake.pending_direction is not None and snake.mode == GameMode.CLASSIC and snake.alive:
            if len(snake.cells) <= 1 or snake.pending_direction != snake.direction.opposite():
                snake.direction = snake.pending_direction
                snake.heading = snake.direction.heading()
            snake.pending_direction = None
        if snake.pending_heading is not None and snake.mode == GameMode.MODERN and snake.alive:
            snake.heading = snake.pending_heading
            snake.pending_heading = None

    def _respawn_due(self) -> None:
        for snake in list(self.snakes.values()):
            if snake.alive:
                continue
            if self.time + 1e-9 >= snake.respawn_at:
                self._spawn(snake)

    def _integrate(self, dt: float) -> None:
        """Each classic snake has its own accumulator. Modern distance scales the same way."""
        proposals = {}
        modern_ids = set()
        for snake in list(self.snakes.values()):
            if not snake.alive:
                continue
            scale = speed_multiplier(snake.length)
            if snake.mode == GameMode.CLASSIC:
                snake.accum += dt * scale
                if snake.accum + 1e-9 >= self.step_interval:
                    snake.accum -= self.step_interval
                    if snake.accum > self.step_interval:
                        snake.accum = self.step_interval
                    nxt = self._propose_classic(snake)
                    if nxt is not None:
                        proposals[snake.player_id] = nxt
            else:
                distance = (1.0 / self.step_interval) * scale * dt if self.step_interval else 0.0
                old = snake.points[0]
                new = (
                    old[0] + math.cos(snake.heading) * distance,
                    old[1] + math.sin(snake.heading) * distance,
                )
                proposals[snake.player_id] = (old, new)
                modern_ids.add(snake.player_id)
        if proposals:
            self._resolve(proposals, modern_ids)

    def _propose_classic(self, snake: SnakeEntity):
        if snake.buffered is not None and not self._is_reverse(snake, snake.buffered):
            snake.direction = snake.buffered
        snake.buffered = None
        hx, hy = snake.cells[0]
        nx = (hx + snake.direction.dx) % self.width
        ny = (hy + snake.direction.dy) % self.height
        old = (hx + 0.5, hy + 0.5)
        new = (nx + 0.5, ny + 0.5)
        return (old, new, (nx, ny))

    def _is_reverse(self, snake: SnakeEntity, direction: Direction) -> bool:
        return len(snake.cells) > 1 and direction == snake.direction.opposite()

    def _resolve(self, proposals: dict, modern_ids: set) -> None:
        dead: Dict[str, str] = {}
        classic_next: Dict[str, Cell] = {}
        travels: Dict[str, List[Cell]] = {}

        for pid, proposal in proposals.items():
            if pid in modern_ids:
                travels[pid] = _travel_cells(proposal[0], proposal[1], self.width, self.height)
            else:
                cell = proposal[2]
                classic_next[pid] = cell
                travels[pid] = [cell]

        for pid in list(classic_next):
            snake = self.snakes[pid]
            nh = classic_next[pid]
            own = snake.cells if self._classic_reaches_food(nh) else snake.cells[:-1]
            if nh in own:
                dead[pid] = DeathReason.SELF.value

        by_cell: Dict[Cell, List[str]] = {}
        for pid, cell in classic_next.items():
            if pid in dead:
                continue
            by_cell.setdefault(cell, []).append(pid)
        for ids in by_cell.values():
            if len(ids) > 1:
                for pid in ids:
                    dead[pid] = DeathReason.HEAD.value
        alive_classic = [pid for pid in classic_next if pid not in dead]
        for i, a in enumerate(alive_classic):
            for b in alive_classic[i + 1:]:
                if classic_next[a] == self.snakes[b].cells[0] and classic_next[b] == self.snakes[a].cells[0]:
                    dead[a] = DeathReason.HEAD.value
                    dead[b] = DeathReason.HEAD.value

        changed = True
        while changed:
            changed = False
            blocking: Dict[Cell, str] = {}
            for other in self.snakes.values():
                if not other.alive or other.mode != GameMode.CLASSIC:
                    continue
                if other.player_id in dead or other.player_id not in classic_next:
                    for cell in other.cells:
                        blocking.setdefault(cell, other.player_id)
                    continue
                nh = classic_next[other.player_id]
                body = other.cells if self._classic_reaches_food(nh) else other.cells[:-1]
                for cell in body:
                    blocking.setdefault(cell, other.player_id)
            for pid in list(classic_next):
                if pid in dead:
                    continue
                owner = blocking.get(classic_next[pid])
                if owner is not None and owner != pid:
                    dead[pid] = DeathReason.BODY.value
                    changed = True

        for pid in list(modern_ids):
            if pid in dead or pid not in travels:
                continue
            entered = travels[pid][1:] if len(travels[pid]) > 1 else []
            block = self._self_cells(self.snakes[pid])
            if any(cell in block for cell in entered):
                dead[pid] = DeathReason.SELF.value

        for pid in list(proposals):
            if pid in dead:
                continue
            if pid in modern_ids:
                entered = travels[pid][1:] if len(travels[pid]) > 1 else []
            else:
                entered = list(travels.get(pid, []))
            if not entered:
                continue
            for other in self.snakes.values():
                if not other.alive or other.player_id == pid:
                    continue
                occupied = self._collision_cells(other, proposals, dead)
                if any(cell in occupied for cell in entered):
                    dead[pid] = DeathReason.BODY.value
                    break

        # Heads that pass through the same cell this step, including across a wrap.
        movers = [pid for pid in proposals if pid not in dead]
        for i, a in enumerate(movers):
            cells_a = set(travels.get(a, []))
            if not cells_a:
                continue
            for b in movers[i + 1:]:
                if cells_a & set(travels.get(b, [])):
                    dead[a] = DeathReason.HEAD.value
                    dead[b] = DeathReason.HEAD.value

        eaten = set()
        for pid, proposal in proposals.items():
            if pid in dead:
                continue
            snake = self.snakes[pid]
            if pid in modern_ids:
                new = proposal[1]
                snake.points.insert(0, new)
                grew = self._eat_modern(snake, new, eaten, travels.get(pid, []))
                if grew:
                    snake.target_length += 1.0
                    snake.note_score(self.time)
                arc = max(0.0, snake.target_length - 1.0)
                snake.points = trim_polyline(snake.points, arc)
            else:
                nh = proposal[2]
                hit = self._food_hit((nh[0] + 0.5, nh[1] + 0.5), eaten)
                if hit is not None:
                    snake.cells = [nh] + snake.cells
                    snake.target_length = float(len(snake.cells))
                    snake.note_score(self.time)
                    eaten.add(hit)
                else:
                    snake.cells = [nh] + snake.cells[:-1]
                snake.points = [(c + 0.5, r + 0.5) for c, r in snake.cells]
                snake.heading = snake.direction.heading()

        for cell in eaten:
            self.food.discard(cell)

        for pid, reason in dead.items():
            self._kill(pid, reason)

    def _solid_cells(self, snake: SnakeEntity) -> List[Cell]:
        if snake.mode == GameMode.CLASSIC:
            return [(x % self.width, y % self.height) for x, y in snake.cells]
        return _raster_wrapped(snake.points, self.width, self.height)

    def _self_cells(self, snake: SnakeEntity) -> set:
        """Drawn cells except the head and the single neck pixel behind it."""
        cells = self._solid_cells(snake)
        if len(cells) <= 2:
            return set()
        return set(cells[2:])

    def _collision_cells(self, other: SnakeEntity, proposals: dict, dead: dict) -> set:
        if other.player_id in dead:
            return set(self._solid_cells(other))
        if other.mode == GameMode.CLASSIC:
            if other.player_id not in proposals:
                return set(other.cells)
            proposal = proposals[other.player_id]
            nh = proposal[2]
            cells = other.cells if self._classic_reaches_food(nh) else other.cells[:-1]
            return set(cells)
        cells = self._solid_cells(other)
        if other.player_id in proposals and not self._will_eat(other, proposals[other.player_id]):
            if len(cells) > 1:
                cells = cells[:-1]
        return set(cells)

    def _classic_reaches_food(self, cell: Cell) -> bool:
        return self._food_hit((cell[0] + 0.5, cell[1] + 0.5)) is not None

    def _will_eat(self, snake: SnakeEntity, proposal) -> bool:
        if snake.mode == GameMode.CLASSIC and len(proposal) == 3:
            return self._classic_reaches_food(proposal[2])
        return self._food_hit(proposal[1]) is not None

    def _food_hit(self, point: Point, eaten: Optional[set] = None) -> Optional[Cell]:
        """Closest food whose centre is within EAT_RADIUS of the head, across the seam."""
        if self.width <= 0 or self.height <= 0:
            return None
        hx = point[0] % self.width
        hy = point[1] % self.height
        best = None
        best_d = None
        skip = eaten or set()
        for cell in self.food:
            if cell in skip:
                continue
            distance = torus_distance(hx, hy, cell[0] + 0.5, cell[1] + 0.5, self.width, self.height)
            if distance <= EAT_RADIUS + 1e-9 and (best_d is None or distance < best_d):
                best = cell
                best_d = distance
        return best

    def _eat_modern(self, snake: SnakeEntity, head: Point, eaten: set, travel: Sequence[Cell]) -> bool:
        del snake, travel
        hit = self._food_hit(head, eaten)
        if hit is None:
            return False
        eaten.add(hit)
        return True

    def _kill(self, player_id: str, reason: str) -> None:
        snake = self.snakes.get(player_id)
        if snake is None or not snake.alive and snake.death_reason == reason:
            return
        if not snake.alive:
            return
        snake.alive = False
        snake.death_reason = reason
        snake.cells = []
        snake.points = []
        snake.buffered = None
        snake.accum = 0.0
        snake.respawn_at = self.time + RESPAWN_DELAY_SECONDS
        self.events.append((player_id, reason))

    def _in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def _food_ok(self, x: int, y: int) -> bool:
        if not self._in_bounds(x, y):
            return False
        inset = FOOD_EDGE_INSET
        if self.width <= inset * 2 or self.height <= inset * 2:
            return True
        return inset <= x < self.width - inset and inset <= y < self.height - inset

    def _maintain_food(self) -> None:
        if self.target_food <= 0:
            return
        occupied = self.occupied_cells()
        self.food = {cell for cell in self.food if self._food_ok(cell[0], cell[1]) and cell not in occupied}
        guard = 0
        inset = FOOD_EDGE_INSET
        if self.width <= inset * 2 or self.height <= inset * 2:
            x0, x1, y0, y1 = 0, self.width, 0, self.height
        else:
            x0, x1 = inset, self.width - inset
            y0, y1 = inset, self.height - inset
        span = max(1, (x1 - x0) * (y1 - y0))
        while len(self.food) < self.target_food and guard < span + 5:
            guard += 1
            cell = (self.rng.randrange(x0, x1), self.rng.randrange(y0, y1))
            if cell in occupied or cell in self.food:
                if guard > 30 and len(occupied) + len(self.food) >= span:
                    break
                continue
            self.food.add(cell)
            if len(occupied) + len(self.food) >= span:
                break


def layout_score_dots(players, width: int, height: int, spacing: int = DOT_SPACING, gap: int = PLAYER_GAP, now: float = 0.0):
    """Place one dot per point in the score band.

    Dots flow left to right, wrap inside the band, and leave `gap` LEDs between
    players. Spacing drops from the requested pitch to 1 if needed. If the
    points still do not fit, the oldest points are dropped until they do.
    Returns (x, y, rgb) with every dot inside the band and no shared cells.
    """
    width = int(width)
    height = int(height)
    if width <= 0 or height <= 0:
        return []
    active = []
    scores = []
    for player in players:
        score = int(player.get("score", 0) or 0)
        if score <= 0:
            continue
        active.append(player)
        scores.append(score)
    if not active:
        return []
    total = sum(scores)

    def place(drop: int, pitch: int):
        budgets = _score_budgets(scores, drop)
        return _place_dots(active, budgets, width, height, pitch, gap, now)

    for pitch in (max(1, int(spacing)), 1):
        dots = place(0, pitch)
        if dots is not None:
            return dots
        if pitch == 1:
            break
    best = []
    lo, hi = 0, total
    while lo <= hi:
        mid = (lo + hi) // 2
        dots = place(mid, 1)
        if dots is not None:
            best = dots
            hi = mid - 1
        else:
            lo = mid + 1
    return best


def compose_region_frame(play_grid, players, now: float = 0.0, band: int = SCORE_BAND_HEIGHT, border: int = BORDER_WIDTH):
    """Full rectangle: score band, border ring, play cells inside the border."""
    play_h = len(play_grid)
    play_w = len(play_grid[0]) if play_h else 0
    band = max(0, int(band))
    border = max(0, int(border))
    width = play_w + 2 * border
    height = play_h + band + 2 * border
    frame = [[BACKGROUND for _ in range(width)] for _ in range(height)]
    if border > 0 and width > 0 and height > band:
        y0 = band
        y1 = height - 1
        for x in range(width):
            for t in range(border):
                if 0 <= y0 + t < height:
                    frame[y0 + t][x] = BORDER_COLOR
                if 0 <= y1 - t < height:
                    frame[y1 - t][x] = BORDER_COLOR
        for y in range(band, height):
            for t in range(border):
                frame[y][t] = BORDER_COLOR
                frame[y][width - 1 - t] = BORDER_COLOR
    ox = border
    oy = band + border
    for y, row in enumerate(play_grid):
        for x, color in enumerate(row):
            if 0 <= oy + y < height and 0 <= ox + x < width:
                frame[oy + y][ox + x] = tuple(color[:3])
    for x, y, color in layout_score_dots(players, width, band, now=now):
        if 0 <= x < width and 0 <= y < band:
            frame[y][x] = tuple(color[:3])
    return frame


def _score_budgets(scores: Sequence[int], drop: int) -> List[int]:
    counts = [int(v) for v in scores]
    for _ in range(max(0, int(drop))):
        index = max(range(len(counts)), key=lambda i: counts[i])
        if counts[index] <= 0:
            break
        counts[index] -= 1
    return counts


def _pulse_amount(player: dict, now: float) -> float:
    last = player.get("last_score_time")
    if last is None:
        return 0.0
    age = float(now) - float(last)
    if age < 0.0 or age > NEW_POINT_PULSE_SECONDS:
        return 0.0
    if NEW_POINT_PULSE_SECONDS <= 0.0:
        return 0.0
    return 1.0 - age / NEW_POINT_PULSE_SECONDS


def _dot_color(base, index: int, count: int, pulse: float) -> tuple:
    """Older points are dimmer. The newest point brightens while pulse is live."""
    if count <= 1:
        age_from_newest = 0
        span = 1
    else:
        age_from_newest = (count - 1) - index
        span = count - 1
    dim = 1.0 - 0.62 * (age_from_newest / span)
    rgb = [max(0, min(255, int(channel * dim))) for channel in tuple(base)[:3]]
    if age_from_newest == 0 and pulse > 0.0:
        rgb = [max(0, min(255, int(channel + (255 - channel) * 0.65 * pulse))) for channel in rgb]
    return (rgb[0], rgb[1], rgb[2])


def _place_dots(players, budgets, width, height, spacing, gap, now):
    dots = []
    seen = set()
    x = 0
    y = 0
    placed_player = False
    for player, count in zip(players, budgets):
        count = int(count)
        if count <= 0:
            continue
        if placed_player:
            last = x - spacing
            nxt = last + 1 + gap
            if nxt >= width:
                y += 1
                x = 0
            else:
                x = nxt
            if y >= height:
                return None
        pulse = _pulse_amount(player, now)
        color = tuple(player.get("color", (255, 255, 255)))[:3]
        for i in range(count):
            if x >= width:
                x = 0
                y += 1
            if y >= height or x < 0 or x >= width:
                return None
            if (x, y) in seen:
                return None
            seen.add((x, y))
            dots.append((x, y, _dot_color(color, i, count, pulse)))
            x += spacing
        placed_player = True
    return dots


def _arc(points) -> float:
    total = 0.0
    for i in range(1, len(points)):
        total += dist(points[i - 1], points[i])
    return total


def _bresenham(x0: int, y0: int, x1: int, y1: int) -> List[Cell]:
    cells = []
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    x, y = x0, y0
    while True:
        cells.append((x, y))
        if x == x1 and y == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x += sx
        if e2 < dx:
            err += dx
            y += sy
    return cells


def _travel_cells(old: Point, new: Point, width: int, height: int) -> List[Cell]:
    if width <= 0 or height <= 0:
        return []
    x0 = math.floor(old[0])
    y0 = math.floor(old[1])
    x1 = math.floor(new[0])
    y1 = math.floor(new[1])
    return [(_wrap_int(x, width), _wrap_int(y, height)) for x, y in _bresenham(x0, y0, x1, y1)]


def _raster_wrapped(points: Iterable[Point], width: int, height: int) -> List[Cell]:
    """1px Bresenham of the polyline. Each cell is wrapped into the play area."""
    pts = list(points)
    if not pts or width <= 0 or height <= 0:
        return []
    cells: List[Cell] = []
    seen = set()

    def add(x: int, y: int) -> None:
        cell = (_wrap_int(x, width), _wrap_int(y, height))
        if cell not in seen:
            seen.add(cell)
            cells.append(cell)

    add(math.floor(pts[0][0]), math.floor(pts[0][1]))
    for i in range(1, len(pts)):
        x0 = math.floor(pts[i - 1][0])
        y0 = math.floor(pts[i - 1][1])
        x1 = math.floor(pts[i][0])
        y1 = math.floor(pts[i][1])
        for x, y in _bresenham(x0, y0, x1, y1):
            add(x, y)
    return cells


def _wrap_int(value: int, size: int) -> int:
    return value % size


def _shortest_axis_delta(raw: int, size: int) -> int:
    """Signed step from `raw` cell units, folded to the short way around the seam."""
    if size <= 1:
        return 0
    delta = int(raw)
    half = size / 2.0
    while delta > half:
        delta -= size
    while delta < -half:
        delta += size
    return delta


def _torus_delta(a: float, b: float, size: int) -> float:
    if size <= 0:
        return a - b
    delta = (a - b) % size
    if delta > size * 0.5:
        delta -= size
    return delta


def torus_distance(ax: float, ay: float, bx: float, by: float, width: int, height: int) -> float:
    """Euclidean distance on the wrapped cell grid."""
    return math.hypot(_torus_delta(ax, bx, width), _torus_delta(ay, by, height))


def thin_snake_pixels(cells: Sequence[Cell], cols: int, rows: int) -> List[Tuple[int, int, bool]]:
    """1-wall-pixel line through game cells.

    Cell (cx, cy) maps to wall pixel (2*cx, 2*cy). Consecutive cells also light
    the pixel between those anchors, so a straight run is a continuous 1px line
    and a parallel run one cell away leaves a 1px dark gap. A pair that wraps
    the seam is two stubs, one on each side, not a stroke across the playfield.
    The third value is True on the head anchor.
    """
    if cols <= 0 or rows <= 0 or not cells:
        return []
    px_w = cols * PIXELS_PER_CELL
    px_h = rows * PIXELS_PER_CELL
    marks: Dict[Cell, bool] = {}

    def add(x: int, y: int, head: bool) -> None:
        if not (0 <= x < px_w and 0 <= y < px_h):
            return
        previous = marks.get((x, y))
        if previous is None or head:
            marks[(x, y)] = head or bool(previous)

    def anchor(cell: Cell) -> Cell:
        return (int(cell[0]) % cols * PIXELS_PER_CELL, int(cell[1]) % rows * PIXELS_PER_CELL)

    wrapped = [(int(x) % cols, int(y) % rows) for x, y in cells]
    for index, cell in enumerate(wrapped):
        ax, ay = anchor(cell)
        add(ax, ay, index == 0)
    for index in range(len(wrapped) - 1):
        a = wrapped[index]
        b = wrapped[index + 1]
        raw_dx = b[0] - a[0]
        raw_dy = b[1] - a[1]
        dx = _shortest_axis_delta(raw_dx, cols)
        dy = _shortest_axis_delta(raw_dy, rows)
        if dx == 0 and dy == 0:
            continue
        ax, ay = anchor(a)
        bx, by = anchor(b)
        seam = dx != raw_dx or dy != raw_dy
        if seam:
            sx = 0 if dx == 0 else (1 if dx > 0 else -1)
            sy = 0 if dy == 0 else (1 if dy > 0 else -1)
            add(ax + sx, ay + sy, False)
            add(bx - sx, by - sy, False)
        else:
            for x, y in _bresenham(ax, ay, bx, by):
                add(x, y, False)
    hx, hy = anchor(wrapped[0])
    add(hx, hy, True)
    return [(x, y, head) for (x, y), head in marks.items()]
