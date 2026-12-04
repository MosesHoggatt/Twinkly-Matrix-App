"""Headless Snake match. Classic is a 4-direction grid. Modern is continuous.

Wall contact kills the snake (classic rule, both modes). See PORTING.md.
"""

from __future__ import annotations

import math
import random
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .constants import (
    BACKGROUND,
    BODY_RADIUS,
    EAT_RADIUS,
    FOOD_COLOR,
    FOOD_COLOR_DIM,
    HEAD_ON_DISTANCE,
    MAX_SUBSTEP_SECONDS,
    MAX_SUBSTEPS,
    NECK_CLEARANCE,
    PLAYER_COLORS,
    RESPAWN_DELAY_SECONDS,
    START_LENGTH,
    brighten,
    classic_step_interval,
    food_target_count,
    speed_multiplier,
)
from .enums import DeathReason, Direction, GameMode
from .geometry import dist, path_hits, trim_polyline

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
        """Latest-wins. A seq that is not newer than the last applied seq is ignored."""
        snake = self.snakes.get(player_id)
        if snake is None:
            return False
        if seq <= snake.last_seq:
            return False
        snake.last_seq = seq
        if mode is not None and not snake.alive:
            snake.mode = GameMode.from_value(mode)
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
            if snake.mode == GameMode.CLASSIC:
                cells.update(snake.cells)
            else:
                cells.update(_raster_points(snake.points))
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

    def render_grid(self) -> List[List[tuple]]:
        grid = [[BACKGROUND for _ in range(self.width)] for _ in range(self.height)]
        pulse = FOOD_COLOR if int(self.time * 4) % 2 == 0 else FOOD_COLOR_DIM
        for cell in self.food:
            self._paint(grid, cell[0], cell[1], pulse)
        for snake in self.snakes.values():
            if not snake.alive:
                continue
            if snake.mode == GameMode.CLASSIC:
                for index, (x, y) in enumerate(snake.cells):
                    color = brighten(snake.color) if index == 0 else snake.color
                    self._paint(grid, x, y, color)
            else:
                for x, y in _raster_points(snake.points[1:]):
                    self._paint(grid, x, y, snake.color)
                if snake.points:
                    self._splat(grid, snake.points[0][0], snake.points[0][1], brighten(snake.color))
        return grid

    def _paint(self, grid, x: int, y: int, color) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            grid[y][x] = tuple(color[:3])

    def _splat(self, grid, x: float, y: float, color) -> None:
        x0 = math.floor(x)
        y0 = math.floor(y)
        fx = x - x0
        fy = y - y0
        weights = (
            (x0, y0, (1.0 - fx) * (1.0 - fy)),
            (x0 + 1, y0, fx * (1.0 - fy)),
            (x0, y0 + 1, (1.0 - fx) * fy),
            (x0 + 1, y0 + 1, fx * fy),
        )
        for cx, cy, weight in weights:
            if weight < 0.2:
                continue
            if 0 <= cx < self.width and 0 <= cy < self.height:
                grid[cy][cx] = tuple(color[:3])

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
        hx = self.rng.uniform(1.5, self.width - 1.5)
        hy = self.rng.uniform(1.5, self.height - 1.5)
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
                distance = (self.step_interval and (1.0 / self.step_interval)) * scale * dt
                # cells_per_second * dt * scale. step_interval is 1/cells_per_second.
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
        nx = hx + snake.direction.dx
        ny = hy + snake.direction.dy
        old = (hx + 0.5, hy + 0.5)
        new = (nx + 0.5, ny + 0.5)
        return (old, new, (nx, ny))

    def _is_reverse(self, snake: SnakeEntity, direction: Direction) -> bool:
        return len(snake.cells) > 1 and direction == snake.direction.opposite()

    def _resolve(self, proposals: dict, modern_ids: set) -> None:
        dead: Dict[str, str] = {}
        classic_next: Dict[str, Cell] = {}

        for pid, proposal in list(proposals.items()):
            snake = self.snakes[pid]
            if pid in modern_ids:
                new = proposal[1]
                if self._out_of_board(new[0], new[1]):
                    dead[pid] = DeathReason.WALL.value
            else:
                cell = proposal[2]
                classic_next[pid] = cell
                if not self._in_bounds(cell[0], cell[1]):
                    dead[pid] = DeathReason.WALL.value

        for pid in list(classic_next):
            if pid in dead:
                continue
            snake = self.snakes[pid]
            nh = classic_next[pid]
            grow = nh in self.food
            own = snake.cells if grow else snake.cells[:-1]
            if nh in own:
                dead[pid] = DeathReason.SELF.value

        # Classic head-on: same destination cell, or swapping into each other's heads.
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

        # Classic body (integer). Tail of a snake that is actually moving and not eating is free.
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
                grow = nh in self.food
                body = other.cells if grow else other.cells[:-1]
                for cell in body:
                    blocking.setdefault(cell, other.player_id)
            for pid in list(classic_next):
                if pid in dead:
                    continue
                owner = blocking.get(classic_next[pid])
                if owner is not None and owner != pid:
                    dead[pid] = DeathReason.BODY.value
                    changed = True

        # Path checks for modern movers, and classic movers against modern bodies.
        survivors = [pid for pid in proposals if pid not in dead]
        for i, a in enumerate(survivors):
            if a not in modern_ids and self.snakes[a].mode != GameMode.MODERN:
                # still allow classic travel to be head-on with modern below
                pass
            travel_a = (proposals[a][0], proposals[a][1])
            for b in survivors[i + 1:]:
                travel_b = (proposals[b][0], proposals[b][1])
                if dist(travel_a[0], travel_a[1]) < 1e-6 and dist(travel_b[0], travel_b[1]) < 1e-6:
                    continue
                if _segment_close(travel_a, travel_b, HEAD_ON_DISTANCE):
                    # Both heads are travelling into each other.
                    if a in modern_ids or b in modern_ids or a in classic_next or b in classic_next:
                        dead[a] = DeathReason.HEAD.value
                        dead[b] = DeathReason.HEAD.value

        changed = True
        while changed:
            changed = False
            for pid in list(proposals):
                if pid in dead:
                    continue
                snake = self.snakes[pid]
                travel = (proposals[pid][0], proposals[pid][1])
                if pid in modern_ids:
                    own = snake.points
                    if path_hits(travel, own, BODY_RADIUS, skip_arc=NECK_CLEARANCE, tail_exempt=0.0):
                        dead[pid] = DeathReason.SELF.value
                        changed = True
                        continue
                for other in self.snakes.values():
                    if not other.alive or other.player_id == pid:
                        continue
                    poly = self._body_points(other)
                    exempt = 0.0
                    if other.player_id not in dead and other.player_id in proposals and not self._will_eat(other, proposals[other.player_id]):
                        exempt = 0.9
                    # A classic-vs-classic pair was already resolved on the grid.
                    if snake.mode == GameMode.CLASSIC and other.mode == GameMode.CLASSIC:
                        continue
                    if other.player_id in dead:
                        exempt = 0.0
                    if path_hits(travel, poly, BODY_RADIUS, skip_arc=0.0, tail_exempt=exempt):
                        # Head-on already marked both. If the other head is the thing we
                        # touched and they are also dead as HEAD, skip.
                        if dead.get(pid) == DeathReason.HEAD.value:
                            continue
                        dead[pid] = DeathReason.BODY.value
                        changed = True
                        break

        eaten = set()
        for pid, proposal in proposals.items():
            if pid in dead:
                continue
            snake = self.snakes[pid]
            if pid in modern_ids:
                new = proposal[1]
                snake.points.insert(0, new)
                grew = self._eat_modern(snake, new, eaten)
                if grew:
                    snake.target_length += 1.0
                    snake.score += 1
                arc = max(0.0, snake.target_length - 1.0)
                snake.points = trim_polyline(snake.points, arc)
            else:
                nh = proposal[2]
                if nh in self.food:
                    snake.cells = [nh] + snake.cells
                    snake.score += 1
                    snake.target_length = float(len(snake.cells))
                    eaten.add(nh)
                else:
                    snake.cells = [nh] + snake.cells[:-1]
                snake.points = [(c + 0.5, r + 0.5) for c, r in snake.cells]
                snake.heading = snake.direction.heading()

        for cell in eaten:
            self.food.discard(cell)

        for pid, reason in dead.items():
            self._kill(pid, reason)

    def _will_eat(self, snake: SnakeEntity, proposal) -> bool:
        if snake.mode == GameMode.CLASSIC and len(proposal) == 3:
            return proposal[2] in self.food
        return self._near_food(proposal[1])

    def _near_food(self, point: Point) -> bool:
        for cell in self.food:
            center = (cell[0] + 0.5, cell[1] + 0.5)
            if dist(point, center) <= EAT_RADIUS:
                return True
        return False

    def _eat_modern(self, snake: SnakeEntity, head: Point, eaten: set) -> bool:
        hit = None
        for cell in self.food:
            center = (cell[0] + 0.5, cell[1] + 0.5)
            if dist(head, center) <= EAT_RADIUS:
                hit = cell
                break
        if hit is None:
            return False
        eaten.add(hit)
        return True

    def _body_points(self, snake: SnakeEntity):
        if snake.mode == GameMode.MODERN:
            return snake.points
        return [(c + 0.5, r + 0.5) for c, r in snake.cells]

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

    def _out_of_board(self, x: float, y: float) -> bool:
        return x < 0.0 or y < 0.0 or x >= self.width or y >= self.height

    def _maintain_food(self) -> None:
        if self.target_food <= 0:
            return
        occupied = self.occupied_cells()
        self.food = {cell for cell in self.food if self._in_bounds(*cell) and cell not in occupied}
        guard = 0
        while len(self.food) < self.target_food and guard < self.width * self.height:
            guard += 1
            cell = (self.rng.randrange(self.width), self.rng.randrange(self.height))
            if cell in occupied or cell in self.food:
                if guard > 30 and len(occupied) + len(self.food) >= self.width * self.height:
                    break
                continue
            self.food.add(cell)
            if len(occupied) + len(self.food) >= self.width * self.height:
                break


def _arc(points) -> float:
    total = 0.0
    for i in range(1, len(points)):
        total += dist(points[i - 1], points[i])
    return total


def _raster_points(points: Iterable[Point]) -> List[Cell]:
    cells = []
    seen = set()
    pts = list(points)
    if not pts:
        return cells
    samples = [pts[0]]
    for i in range(1, len(pts)):
        length = dist(pts[i - 1], pts[i])
        steps = max(1, int(math.ceil(length / 0.45)))
        for s in range(1, steps + 1):
            t = s / steps
            samples.append((
                pts[i - 1][0] + (pts[i][0] - pts[i - 1][0]) * t,
                pts[i - 1][1] + (pts[i][1] - pts[i - 1][1]) * t,
            ))
    for x, y in samples:
        cell = (math.floor(x), math.floor(y))
        if cell not in seen:
            seen.add(cell)
            cells.append(cell)
    return cells


def _segment_close(a, b, radius: float) -> bool:
    from .geometry import segment_distance
    return segment_distance(a[0], a[1], b[0], b[1]) <= radius
