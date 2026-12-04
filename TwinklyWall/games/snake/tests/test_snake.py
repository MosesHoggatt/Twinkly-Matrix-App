"""Headless Snake rules. Run from TwinklyWall: python3 -m unittest games.snake.tests.test_snake"""

from __future__ import annotations

import json
import random
import unittest

from games.snake.constants import (
    BORDER_COLOR,
    BORDER_WIDTH,
    CROSS_AXIS_SECONDS,
    EAT_RADIUS,
    GRID_HEIGHT,
    GRID_WIDTH,
    MIN_CELL_AXIS,
    PIXELS_PER_CELL,
    PLAYER_COLORS,
    SCORE_BAND_HEIGHT,
    SNAKE_UDP_PORT,
    cells_per_second,
    classic_step_interval,
    food_target_count,
    max_dots_per_row,
    play_layout,
    speed_multiplier,
)
from games.snake.enums import Direction, GameMode
from games.snake.geometry import segment_distance
from games.snake.logic import SnakeMatch, layout_score_dots, thin_snake_pixels, torus_distance
from games.snake.udp_input import parse_packet


def _classic(cells, direction=Direction.RIGHT, food=0, w=24, h=16, seed=1):
    match = SnakeMatch(w, h, target_food=food, rng=random.Random(seed))
    match.add_player("a", GameMode.CLASSIC, cells=cells, direction=direction)
    return match


class SnakeRulesTest(unittest.TestCase):
    def test_grid_and_speed_come_from_wall_config(self):
        self.assertGreater(GRID_WIDTH, 0)
        self.assertGreater(GRID_HEIGHT, 0)
        layout = play_layout(GRID_WIDTH, GRID_HEIGHT)
        cols = layout.play_w // PIXELS_PER_CELL
        rows = layout.play_h // PIXELS_PER_CELL
        self.assertGreaterEqual(cols, MIN_CELL_AXIS)
        self.assertGreaterEqual(rows, MIN_CELL_AXIS)
        count = food_target_count(cols, rows)
        self.assertGreaterEqual(count, 4)
        self.assertLessEqual(count, 12)
        interval = classic_step_interval(cols, rows)
        cross = max(cols, rows) * interval
        self.assertGreaterEqual(cross, 10.0)
        self.assertLessEqual(cross, 15.0)
        self.assertAlmostEqual(cross, CROSS_AXIS_SECONDS, places=5)

    def test_growth_and_food_respawn_on_free_cell(self):
        match = _classic([(2, 5), (1, 5), (0, 5)], food=1, seed=2)
        match.food = {(3, 5)}
        match.step_classic()
        snake = match.snakes["a"]
        self.assertTrue(snake.alive)
        self.assertEqual(snake.cells[0], (3, 5))
        self.assertEqual(len(snake.cells), 4)
        self.assertEqual(snake.score, 1)
        self.assertEqual(len(match.food), 1)
        pellet = next(iter(match.food))
        self.assertNotIn(pellet, snake.cells)
        self.assertNotIn(pellet, match.occupied_cells())
        self.assertTrue(0 <= pellet[0] < match.width and 0 <= pellet[1] < match.height)

    def test_self_collision_wall_and_no_reverse(self):
        match = _classic(
            [(5, 2), (4, 2), (3, 2), (3, 3), (4, 3), (5, 3), (6, 3)],
            direction=Direction.RIGHT,
        )
        match.snakes["a"].buffer_turn(Direction.DOWN)
        match.step_classic()
        self.assertFalse(match.snakes["a"].alive)
        self.assertEqual(match.snakes["a"].death_reason, "self")

        match = _classic([(0, 4), (1, 4), (2, 4)], direction=Direction.LEFT)
        match.step_classic()
        self.assertTrue(match.snakes["a"].alive)
        self.assertIsNone(match.snakes["a"].death_reason)
        self.assertEqual(match.snakes["a"].cells[0], (match.width - 1, 4))
        self.assertEqual(match.snakes["a"].cells[1], (0, 4))

        match = _classic([(2, 0), (1, 0), (0, 0)], direction=Direction.RIGHT)
        match.snakes["a"].buffer_turn(Direction.LEFT)
        match.step_classic()
        self.assertEqual(match.snakes["a"].cells[0], (3, 0))
        self.assertEqual(match.snakes["a"].direction, Direction.RIGHT)

    def test_one_buffered_turn_latest_wins(self):
        match = _classic([(2, 5), (1, 5), (0, 5)], direction=Direction.RIGHT)
        snake = match.snakes["a"]
        snake.buffer_turn(Direction.UP)
        snake.buffer_turn(Direction.DOWN)
        self.assertEqual(snake.buffered, Direction.DOWN)
        match.step_classic()
        self.assertEqual(snake.cells[0], (2, 6))
        self.assertEqual(snake.direction, Direction.DOWN)
        self.assertIsNone(snake.buffered)

    def test_body_kills_runner_only_and_head_on_kills_both(self):
        match = SnakeMatch(24, 16, target_food=0, rng=random.Random(1))
        match.add_player("a", cells=[(1, 1), (0, 1)], direction=Direction.RIGHT)
        match.add_player("b", cells=[(2, 3), (2, 2), (2, 1), (2, 0)], direction=Direction.DOWN)
        match.step_classic()
        self.assertFalse(match.snakes["a"].alive)
        self.assertEqual(match.snakes["a"].death_reason, "body")
        self.assertTrue(match.snakes["b"].alive)

        match = SnakeMatch(24, 16, target_food=0, rng=random.Random(1))
        match.add_player("a", cells=[(2, 0), (1, 0), (0, 0)], direction=Direction.RIGHT)
        match.add_player("b", cells=[(4, 0), (5, 0), (6, 0)], direction=Direction.LEFT)
        match.step_classic()
        self.assertEqual(match.snakes["a"].death_reason, "head")
        self.assertEqual(match.snakes["b"].death_reason, "head")
        self.assertFalse(match.snakes["a"].alive)
        self.assertFalse(match.snakes["b"].alive)

        match = SnakeMatch(24, 16, target_food=0, rng=random.Random(1))
        match.add_player("a", cells=[(2, 0), (1, 0), (0, 0)], direction=Direction.RIGHT)
        match.add_player("b", cells=[(3, 0), (4, 0), (5, 0)], direction=Direction.LEFT)
        match.step_classic()
        self.assertEqual(match.snakes["a"].death_reason, "head")
        self.assertEqual(match.snakes["b"].death_reason, "head")

    def test_join_leave_respawn_colors_and_cap(self):
        match = SnakeMatch(40, 30, target_food=0, rng=random.Random(3))
        match.sync_players(["p1", "p2"], {"p1": GameMode.CLASSIC, "p2": GameMode.CLASSIC})
        self.assertEqual(set(match.snakes), {"p1", "p2"})
        match.sync_players(["p2", "p3", "p4"], {"p2": GameMode.CLASSIC, "p3": GameMode.MODERN, "p4": GameMode.CLASSIC})
        self.assertNotIn("p1", match.snakes)
        self.assertIn("p3", match.snakes)
        color = match.color_of("p2")
        match.sync_players(["p3"], {})
        self.assertNotIn("p2", match.snakes)
        match.sync_players(["p2"], {"p2": GameMode.CLASSIC})
        self.assertEqual(match.color_of("p2"), color)

        match = _classic(
            [(5, 2), (4, 2), (3, 2), (3, 3), (4, 3), (5, 3), (6, 3)],
            direction=Direction.RIGHT,
            w=40,
            h=30,
        )
        match.snakes["a"].buffer_turn(Direction.DOWN)
        match.step_classic()
        snake = match.snakes["a"]
        self.assertEqual(snake.death_reason, "self")
        match.time = snake.respawn_at
        match._respawn_due()
        self.assertTrue(snake.alive)
        self.assertGreaterEqual(len(snake.cells), 1)

        wide = SnakeMatch(60, 40, target_food=0, rng=random.Random(4))
        ids = [f"c{i}" for i in range(16)]
        for pid in ids:
            wide.add_player(pid, GameMode.CLASSIC)
        colors = [wide.color_of(pid) for pid in ids]
        self.assertEqual(len(set(colors)), 16)
        self.assertTrue(set(colors).issubset(set(PLAYER_COLORS)))
        wide.add_player("extra", GameMode.CLASSIC)
        self.assertIn(wide.color_of("extra"), PLAYER_COLORS)
        self.assertEqual(len(set(colors + [wide.color_of("extra")])), 16)

        from game_players import GAME_LIMITS, get_game_manager, join_game, leave_game

        self.assertEqual(GAME_LIMITS.get("snake"), 16)
        manager = get_game_manager()
        joined = []
        try:
            for i in range(16):
                pid = f"cap-{i}"
                self.assertTrue(join_game(pid, phone_id=pid, game="snake"))
                joined.append(pid)
            self.assertFalse(join_game("cap-overflow", phone_id="cap-overflow", game="snake"))
            self.assertEqual(manager.player_count_for_game("snake"), 16)
        finally:
            for pid in joined + ["cap-overflow"]:
                leave_game(pid)

    def test_modern_path_collision_food_and_latest_heading(self):
        self.assertEqual(segment_distance((0, 0), (2, 0), (1, -1), (1, 1)), 0.0)

        match = SnakeMatch(30, 20, target_food=0, rng=random.Random(1))
        match.add_player("runner", points=[(2.0, 4.0), (1.0, 4.0), (0.2, 4.0)], heading=0.0)
        match.add_player("body", points=[(5.0, 8.0), (5.0, 2.0)], heading=0.0)
        match.snakes["runner"].target_length = 3
        match.snakes["body"].target_length = 8
        match.step_modern(4.0)
        self.assertFalse(match.snakes["runner"].alive)
        self.assertEqual(match.snakes["runner"].death_reason, "body")
        self.assertTrue(match.snakes["body"].alive)

        match = SnakeMatch(30, 20, target_food=0, rng=random.Random(1))
        match.add_player("a", points=[(2.0, 4.0), (1.0, 4.0)], heading=0.0)
        match.add_player("b", points=[(6.0, 4.0), (7.0, 4.0)], heading=3.1415926535)
        match.step_modern(2.2)
        self.assertEqual(match.snakes["a"].death_reason, "head")
        self.assertEqual(match.snakes["b"].death_reason, "head")

        match = SnakeMatch(30, 20, target_food=0, rng=random.Random(1))
        match.add_player(
            "loop",
            points=[(5.0, 5.0), (5.0, 8.0), (2.0, 8.0), (2.0, 5.0), (4.2, 5.0)],
            heading=3.1415926535,
        )
        match.snakes["loop"].target_length = 12
        match.step_modern(2.0)
        self.assertFalse(match.snakes["loop"].alive)
        self.assertEqual(match.snakes["loop"].death_reason, "self")

        match = SnakeMatch(20, 12, target_food=0, rng=random.Random(1))
        match.add_player("edge", points=[(19.4, 6.0), (18.4, 6.0), (17.4, 6.0)], heading=0.0)
        match.step_modern(1.0)
        edge = match.snakes["edge"]
        self.assertTrue(edge.alive)
        self.assertIsNone(edge.death_reason)
        self.assertAlmostEqual(edge.points[0][0], 20.4, places=5)
        grid = match.render_grid()
        self.assertEqual(len(grid), 12 * PIXELS_PER_CELL)
        self.assertEqual(len(grid[0]), 20 * PIXELS_PER_CELL)
        # Cell row 6 is wall row 12. The wrap is two stubs, not a line across.
        self.assertNotEqual(grid[12][0], (0, 0, 0))
        self.assertNotEqual(grid[12][36], (0, 0, 0))
        self.assertEqual(grid[12][20], (0, 0, 0))

        match = SnakeMatch(20, 12, target_food=1, rng=random.Random(5))
        match.add_player("eater", points=[(2.0, 5.5), (1.0, 5.5), (0.2, 5.5)], heading=0.0)
        match.snakes["eater"].target_length = 3
        match.food = {(4, 5)}
        before = match.snakes["eater"].target_length
        match.step_modern(3.0)
        self.assertTrue(match.snakes["eater"].alive)
        self.assertGreater(match.snakes["eater"].target_length, before)
        self.assertNotIn((4, 5), match.food)
        self.assertEqual(len(match.food), 1)
        pellet = next(iter(match.food))
        self.assertNotIn(pellet, match.occupied_cells())

        match = SnakeMatch(20, 12, target_food=0, rng=random.Random(1))
        match.add_player("steer", points=[(4.0, 4.0), (3.0, 4.0), (2.0, 4.0)], heading=0.0)
        self.assertTrue(match.apply_record("steer", seq=1, heading=0.2))
        self.assertTrue(match.apply_record("steer", seq=2, heading=1.1))
        self.assertFalse(match.apply_record("steer", seq=1, heading=0.0))
        self.assertAlmostEqual(match.snakes["steer"].heading, 1.1)
        match.step_modern(0.4)
        head = match.snakes["steer"].points[0]
        self.assertAlmostEqual(head[0], 4.0 + 0.4 * __import__("math").cos(1.1), places=5)
        self.assertAlmostEqual(head[1], 4.0 + 0.4 * __import__("math").sin(1.1), places=5)
        self.assertNotAlmostEqual(head[0], round(head[0]), delta=0.05)

    def test_udp_packet_and_game_class_import(self):
        raw = json.dumps({"v": 1, "id": "p", "seq": 3, "mode": "modern", "h": 0.5}).encode()
        record = parse_packet(raw)
        self.assertIsNotNone(record)
        self.assertEqual(record.player_id, "p")
        self.assertEqual(record.seq, 3)
        self.assertEqual(record.mode, GameMode.MODERN)
        self.assertAlmostEqual(record.heading, 0.5)
        classic = parse_packet(json.dumps({"id": "p", "seq": 4, "mode": "classic", "dir": "L"}).encode())
        self.assertEqual(classic.direction, Direction.LEFT)
        self.assertIsNone(parse_packet(b"not-json"))
        self.assertEqual(SNAKE_UDP_PORT, 5010)

        from games.snake.snake import Snake
        game = Snake(None, True, width=12, height=8)
        game.match = SnakeMatch(12, 8, target_food=0, rng=random.Random(0))
        game.match.add_player("local", cells=[(2, 2), (1, 2), (0, 2)], direction=Direction.RIGHT)
        game.tick(0.01, 20)
        self.assertIsNotNone(game.frame)
        self.assertEqual(len(game.frame), 8 * PIXELS_PER_CELL)
        self.assertEqual(len(game.frame[0]), 12 * PIXELS_PER_CELL)


class SnakeSpecTest(unittest.TestCase):
    def test_layout_for_90x50(self):
        layout = play_layout(90, 50)
        self.assertEqual(layout.band, SCORE_BAND_HEIGHT)
        self.assertEqual(layout.border, BORDER_WIDTH)
        self.assertEqual((layout.play_x, layout.play_y, layout.play_w, layout.play_h), (1, 7, 88, 42))
        self.assertEqual((layout.play_w // PIXELS_PER_CELL, layout.play_h // PIXELS_PER_CELL), (44, 21))
        self.assertEqual(max_dots_per_row(90, 2), 45)
        self.assertAlmostEqual(speed_multiplier(3), 1.0)
        self.assertAlmostEqual(speed_multiplier(10), 1.28)
        self.assertAlmostEqual(speed_multiplier(20), 1.68)
        self.assertAlmostEqual(speed_multiplier(40), 2.0)

    def test_food_stays_one_cell_inside_the_edge(self):
        seen = set()
        for n in range(60):
            match = SnakeMatch(30, 18, target_food=6, rng=random.Random(1000 + n))
            match.add_player("a", cells=[(8, 8), (7, 8), (6, 8)])
            self.assertGreaterEqual(len(match.food), 1)
            for x, y in match.food:
                self.assertGreaterEqual(x, 1)
                self.assertLess(x, match.width - 1)
                self.assertGreaterEqual(y, 1)
                self.assertLess(y, match.height - 1)
                self.assertNotIn((x, y), match.snakes["a"].cells)
                seen.add((x, y))
        self.assertGreater(len(seen), 20)

    def test_modern_body_is_a_one_pixel_line(self):
        match = SnakeMatch(20, 12, target_food=0, rng=random.Random(1))
        match.add_player("m", points=[(3.5, 3.5), (1.2, 3.5)], heading=0.0)
        grid = match.render_grid()
        lit = [(x, y) for y, row in enumerate(grid) for x, color in enumerate(row) if color != (0, 0, 0)]
        # Cells (1,3)-(3,3) become wall pixels y=6, x=2..6. One pixel tall.
        self.assertEqual(set(lit), {(x, 6) for x in range(2, 7)})

    def test_edge_warp_four_sides_and_seam_collisions(self):
        w, h = 12, 8
        left = _classic([(0, 3), (1, 3), (2, 3)], Direction.LEFT, w=w, h=h)
        left.step_classic()
        self.assertEqual(left.snakes["a"].cells, [(w - 1, 3), (0, 3), (1, 3)])
        self.assertTrue(left.snakes["a"].alive)

        right = _classic([(w - 1, 3), (w - 2, 3), (w - 3, 3)], Direction.RIGHT, w=w, h=h)
        right.step_classic()
        self.assertEqual(right.snakes["a"].cells[0], (0, 3))
        self.assertEqual(right.snakes["a"].cells[1], (w - 1, 3))
        self.assertTrue(right.snakes["a"].alive)

        up = _classic([(4, 0), (4, 1), (4, 2)], Direction.UP, w=w, h=h)
        up.step_classic()
        self.assertEqual(up.snakes["a"].cells[0], (4, h - 1))
        self.assertTrue(up.snakes["a"].alive)

        down = _classic([(4, h - 1), (4, h - 2), (4, h - 3)], Direction.DOWN, w=w, h=h)
        down.step_classic()
        self.assertEqual(down.snakes["a"].cells[0], (4, 0))
        self.assertEqual(down.snakes["a"].cells[1], (4, h - 1))
        self.assertTrue(down.snakes["a"].alive)

        seam = _classic(
            [(0, 5), (1, 5), (1, 6), (0, 6), (w - 1, 6), (w - 1, 5), (w - 2, 5)],
            Direction.LEFT,
            w=w,
            h=h,
        )
        seam.step_classic()
        self.assertFalse(seam.snakes["a"].alive)
        self.assertEqual(seam.snakes["a"].death_reason, "self")

        other = SnakeMatch(w, h, target_food=0, rng=random.Random(1))
        other.add_player("a", cells=[(0, 4), (1, 4), (2, 4)], direction=Direction.LEFT)
        other.add_player("b", cells=[(w - 1, 4), (w - 1, 5), (w - 1, 6)], direction=Direction.UP)
        other.step_classic()
        self.assertFalse(other.snakes["a"].alive)
        self.assertEqual(other.snakes["a"].death_reason, "body")
        self.assertTrue(other.snakes["b"].alive)

    def test_modern_wraps_and_still_collides_across_the_seam(self):
        match = SnakeMatch(20, 12, target_food=0, rng=random.Random(1))
        match.add_player(
            "loop",
            points=[(19.2, 8.0), (18.2, 8.0), (17.2, 8.0), (17.2, 9.0), (20.2, 9.0), (20.2, 8.0)],
            heading=0.0,
        )
        match.snakes["loop"].target_length = 30
        match.step_modern(1.2)
        self.assertFalse(match.snakes["loop"].alive)
        self.assertEqual(match.snakes["loop"].death_reason, "self")

        match = SnakeMatch(20, 12, target_food=0, rng=random.Random(1))
        match.add_player("a", points=[(19.2, 4.0), (18.2, 4.0), (17.2, 4.0)], heading=0.0)
        match.add_player("b", points=[(0.5, 4.0), (0.5, 5.0), (0.5, 6.0)], heading=0.0)
        match.step_modern(1.0)
        self.assertFalse(match.snakes["a"].alive)
        self.assertEqual(match.snakes["a"].death_reason, "body")
        self.assertTrue(match.snakes["b"].alive)

    def test_each_snake_keeps_its_own_speed(self):
        match = SnakeMatch(40, 16, target_food=0, rng=random.Random(0))
        match.add_player("short", cells=[(10, 4), (9, 4), (8, 4)], direction=Direction.RIGHT)
        match.add_player("long", cells=[(10 - i, 8) for i in range(20)], direction=Direction.RIGHT)
        self.assertAlmostEqual(speed_multiplier(match.snakes["short"].length), 1.0)
        self.assertAlmostEqual(speed_multiplier(match.snakes["long"].length), 1.68)
        match.tick(match.step_interval * 0.7)
        self.assertEqual(match.snakes["short"].cells[0], (10, 4))
        self.assertGreater(match.snakes["long"].cells[0][0], 10)

        modern = SnakeMatch(40, 16, target_food=0, rng=random.Random(0))
        modern.add_player("slow", points=[(5.0, 3.0), (4.0, 3.0), (3.0, 3.0)], heading=0.0)
        modern.add_player("fast", points=[(5.0, 8.0), (4.0, 8.0), (3.0, 8.0)], heading=0.0)
        modern.snakes["slow"].target_length = 3
        modern.snakes["fast"].target_length = 40
        modern.tick(0.5)
        self.assertGreater(modern.snakes["fast"].points[0][0], modern.snakes["slow"].points[0][0] + 0.5)

    def test_score_band_layout_wraps_and_caps(self):
        color = (255, 40, 40)
        other = (0, 150, 255)
        one = layout_score_dots(
            [{"color": color, "score": 50, "last_score_time": 0.0}],
            20,
            6,
            spacing=2,
            gap=4,
            now=0.0,
        )
        self.assertGreater(max(y for _x, y, _c in one), 0)
        self.assertEqual(len(one), 50)
        self.assertEqual(len({(x, y) for x, y, _c in one}), 50)
        for x, y, _c in one:
            self.assertGreaterEqual(x, 0)
            self.assertLess(x, 20)
            self.assertGreaterEqual(y, 0)
            self.assertLess(y, 6)
        fresh = one[-1][2]
        stale = layout_score_dots(
            [{"color": color, "score": 50, "last_score_time": 0.0}],
            20,
            6,
            spacing=2,
            gap=4,
            now=5.0,
        )[-1][2]
        self.assertGreater(sum(fresh), sum(stale))

        pair = layout_score_dots(
            [
                {"color": color, "score": 1, "last_score_time": None},
                {"color": other, "score": 1, "last_score_time": None},
            ],
            20,
            4,
            spacing=2,
            gap=4,
            now=0.0,
        )
        self.assertEqual(len(pair), 2)
        self.assertGreaterEqual(pair[1][0] - pair[0][0], 5)

        crowded = []
        for i in range(16):
            crowded.append({
                "color": PLAYER_COLORS[i],
                "score": 40,
                "last_score_time": None,
            })
        dots = layout_score_dots(crowded, 90, 6, spacing=2, gap=4, now=0.0)
        self.assertGreater(len(dots), 0)
        self.assertLessEqual(len(dots), 90 * 6)
        coords = [(x, y) for x, y, _c in dots]
        self.assertEqual(len(coords), len(set(coords)))
        for x, y, _c in dots:
            self.assertGreaterEqual(x, 0)
            self.assertLess(x, 90)
            self.assertGreaterEqual(y, 0)
            self.assertLess(y, 6)

    def test_border_is_outside_the_snakes_and_scores_stay_in_the_band(self):
        match = SnakeMatch(44, 21, target_food=0, rng=random.Random(0))
        match.add_player("a", cells=[(0, 0), (1, 0), (2, 0)], direction=Direction.RIGHT)
        match.snakes["a"].score = 4
        match.snakes["a"].last_score_time = 0.0
        match.time = 0.0
        scene = match.render_region()
        self.assertEqual(len(scene), 50)
        self.assertEqual(len(scene[0]), 90)
        for x in range(90):
            self.assertEqual(scene[SCORE_BAND_HEIGHT][x], BORDER_COLOR)
            self.assertEqual(scene[49][x], BORDER_COLOR)
        for y in range(SCORE_BAND_HEIGHT, 50):
            self.assertEqual(scene[y][0], BORDER_COLOR)
            self.assertEqual(scene[y][89], BORDER_COLOR)
        self.assertNotEqual(scene[SCORE_BAND_HEIGHT + 1][1], BORDER_COLOR)
        self.assertNotEqual(scene[SCORE_BAND_HEIGHT + 1][1], (0, 0, 0))
        self.assertTrue(any(scene[y][x] != (0, 0, 0) for y in range(SCORE_BAND_HEIGHT) for x in range(90)))

    def test_mode_lock_follows_the_first_player(self):
        from game_players import (
            get_game_manager,
            get_player_gamemode,
            join_game,
            leave_game,
            snake_mode_status,
        )

        ids = ["lock-a", "lock-b", "lock-c"]
        for pid in list(get_game_manager()._active_by_game.get("snake", [])):
            leave_game(pid)
        try:
            for pid in ids:
                leave_game(pid)
            self.assertFalse(snake_mode_status()["mode_locked"])
            self.assertIsNone(snake_mode_status()["locked_mode"])
            self.assertTrue(join_game("lock-a", phone_id="lock-a", game="snake", gamemode_selection=1))
            status = snake_mode_status("lock-a")
            self.assertTrue(status["mode_locked"])
            self.assertEqual(status["locked_mode"], 1)
            self.assertEqual(status["gamemode_selection"], 1)
            self.assertEqual(get_player_gamemode("lock-a"), 1)
            self.assertTrue(join_game("lock-b", phone_id="lock-b", game="snake", gamemode_selection=0))
            self.assertEqual(get_player_gamemode("lock-b"), 1)
            self.assertEqual(snake_mode_status("lock-b")["gamemode_selection"], 1)
            self.assertEqual(snake_mode_status("lock-b")["locked_mode"], 1)
        finally:
            for pid in ids:
                leave_game(pid)
        self.assertFalse(snake_mode_status()["mode_locked"])
        self.assertTrue(join_game("lock-c", phone_id="lock-c", game="snake", gamemode_selection=0))
        try:
            self.assertEqual(get_player_gamemode("lock-c"), 0)
            self.assertEqual(snake_mode_status()["locked_mode"], 0)
        finally:
            leave_game("lock-c")

    def test_even_cells_on_the_wall_and_on_a_small_odd_region(self):
        wall = play_layout(90, 50)
        self.assertEqual((wall.play_w, wall.play_h), (88, 42))
        self.assertEqual((wall.play_w // PIXELS_PER_CELL, wall.play_h // PIXELS_PER_CELL), (44, 21))
        odd = play_layout(21, 17)
        self.assertEqual(odd.play_w % PIXELS_PER_CELL, 0)
        self.assertEqual(odd.play_h % PIXELS_PER_CELL, 0)
        self.assertGreaterEqual(odd.play_w // PIXELS_PER_CELL, MIN_CELL_AXIS)
        self.assertGreaterEqual(odd.play_h // PIXELS_PER_CELL, MIN_CELL_AXIS)
        self.assertEqual((odd.play_x, odd.play_y, odd.play_w, odd.play_h), (1, 7, 18, 8))
        tiny = play_layout(7, 7)
        self.assertEqual((tiny.play_w, tiny.play_h), (6, 6))
        self.assertEqual(tiny.play_w % PIXELS_PER_CELL, 0)
        self.assertEqual((tiny.band, tiny.border), (1, 0))
        self.assertEqual(tiny.play_w // PIXELS_PER_CELL, 3)

    def test_thin_line_is_one_pixel_wide_and_seams_are_stubs(self):
        straight = thin_snake_pixels([(0, 0), (1, 0), (2, 0), (3, 0)], 10, 8)
        straight_xy = {(x, y) for x, y, _head in straight}
        self.assertEqual(straight_xy, {(x, 0) for x in range(7)})
        self.assertEqual({y for _x, y in straight_xy}, {0})
        self.assertEqual({(x, y) for x, y, head in straight if head}, {(0, 0)})

        turn = {(x, y) for x, y, _head in thin_snake_pixels([(0, 0), (1, 0), (1, 1)], 10, 8)}
        self.assertEqual(turn, {(0, 0), (1, 0), (2, 0), (2, 1), (2, 2)})

        parallel = {(x, y) for x, y, _head in thin_snake_pixels([(0, 1), (1, 1), (2, 1), (3, 1)], 10, 8)}
        self.assertTrue(straight_xy.isdisjoint(parallel))
        for x in range(7):
            self.assertNotIn((x, 1), straight_xy | parallel)

        cols = 10
        seam = {(x, y) for x, y, _head in thin_snake_pixels([(0, 2), (cols - 1, 2)], cols, 6)}
        self.assertIn((0, 4), seam)
        self.assertIn((19, 4), seam)
        for x in range(1, 18):
            self.assertNotIn((x, 4), seam)

    def test_speeds_are_in_cell_units(self):
        base = cells_per_second(44, 21)
        self.assertAlmostEqual(base, 44 / CROSS_AXIS_SECONDS, places=5)
        for length, multiplier in ((3, 1.0), (10, 1.28), (20, 1.68), (40, 2.0)):
            per_cell = base * speed_multiplier(length)
            self.assertAlmostEqual(speed_multiplier(length), multiplier, places=5)
            self.assertAlmostEqual(per_cell * PIXELS_PER_CELL, per_cell * 2, places=5)
            self.assertAlmostEqual(per_cell, base * multiplier, places=5)

    def test_pickup_radius_inside_outside_and_across_the_seam(self):
        self.assertAlmostEqual(EAT_RADIUS, 0.75 * 1.3, places=5)

        def modern_eats(head, food, width=20, height=12):
            match = SnakeMatch(width, height, target_food=0, rng=random.Random(1))
            match.add_player(
                "m",
                points=[head, (head[0] - 0.2, head[1]), (head[0] - 0.4, head[1])],
                heading=0.0,
            )
            match.snakes["m"].target_length = 3
            match.food = {food}
            match.step_modern(0.0)
            return food not in match.food and match.snakes["m"].target_length > 3

        self.assertTrue(modern_eats((5.5 + 0.97, 5.5), (5, 5)))
        self.assertFalse(modern_eats((5.5 + 0.99, 5.5), (5, 5)))
        self.assertAlmostEqual(torus_distance(19.53, 5.5, 0.5, 5.5, 20, 12), 0.97, places=2)
        self.assertTrue(modern_eats((19.53, 5.5), (0, 5)))
        self.assertFalse(modern_eats((19.51, 5.5), (0, 5)))

        classic = _classic([(4, 5), (3, 5), (2, 5)], food=0)
        classic.food = {(5, 5)}
        classic.step_classic()
        self.assertEqual(classic.snakes["a"].score, 1)
        self.assertNotIn((5, 5), classic.food)

        missed = _classic([(4, 5), (3, 5), (2, 5)], food=0)
        missed.food = {(5, 6)}
        missed.step_classic()
        self.assertEqual(missed.snakes["a"].score, 0)
        self.assertIn((5, 6), missed.food)

        seam = _classic([(0, 3), (1, 3), (2, 3)], Direction.LEFT, food=0, w=12, h=8)
        seam.food = {(11, 3)}
        seam.step_classic()
        self.assertEqual(seam.snakes["a"].score, 1)

        seam_miss = _classic([(0, 3), (1, 3), (2, 3)], Direction.LEFT, food=0, w=12, h=8)
        seam_miss.food = {(0, 3)}
        seam_miss.step_classic()
        self.assertEqual(seam_miss.snakes["a"].cells[0], (11, 3))
        self.assertEqual(seam_miss.snakes["a"].score, 0)
        self.assertIn((0, 3), seam_miss.food)

    def test_food_sparkle_is_2x2_and_off_the_edge_cells(self):
        match = SnakeMatch(12, 8, target_food=0, rng=random.Random(1))
        match.food = {(3, 3)}
        match.time = 0.0
        grid = match.render_grid()
        block = [(3 * 2 + dx, 3 * 2 + dy) for dy in range(2) for dx in range(2)]
        for x, y in block:
            self.assertNotEqual(grid[y][x], (0, 0, 0))
        self.assertNotEqual(grid[7][7], grid[6][6])
        outside = [(x, y) for y, row in enumerate(grid) for x, color in enumerate(row) if color != (0, 0, 0)]
        self.assertEqual(set(outside), set(block))


if __name__ == "__main__":
    unittest.main()
