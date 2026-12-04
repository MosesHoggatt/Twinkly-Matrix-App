"""Headless Snake rules. Run from TwinklyWall: python3 -m unittest games.snake.tests.test_snake"""

from __future__ import annotations

import json
import random
import unittest

from games.snake.constants import (
    CROSS_AXIS_SECONDS,
    GRID_HEIGHT,
    GRID_WIDTH,
    PLAYER_COLORS,
    RESPAWN_DELAY_SECONDS,
    SNAKE_UDP_PORT,
    classic_step_interval,
    food_target_count,
)
from games.snake.enums import Direction, GameMode
from games.snake.geometry import segment_distance
from games.snake.logic import SnakeMatch
from games.snake.udp_input import parse_packet


def _classic(cells, direction=Direction.RIGHT, food=0, w=24, h=16, seed=1):
    match = SnakeMatch(w, h, target_food=food, rng=random.Random(seed))
    match.add_player("a", GameMode.CLASSIC, cells=cells, direction=direction)
    return match


class SnakeRulesTest(unittest.TestCase):
    def test_grid_and_speed_come_from_wall_config(self):
        self.assertGreater(GRID_WIDTH, 0)
        self.assertGreater(GRID_HEIGHT, 0)
        count = food_target_count(GRID_WIDTH, GRID_HEIGHT)
        self.assertGreaterEqual(count, 6)
        self.assertLessEqual(count, 10)
        interval = classic_step_interval(GRID_WIDTH, GRID_HEIGHT)
        cross = max(GRID_WIDTH, GRID_HEIGHT) * interval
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
        self.assertFalse(match.snakes["a"].alive)
        self.assertEqual(match.snakes["a"].death_reason, "wall")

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

        match = _classic([(0, 2), (1, 2), (2, 2)], direction=Direction.LEFT, w=40, h=30)
        match.step_classic()
        snake = match.snakes["a"]
        self.assertEqual(snake.death_reason, "wall")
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
        self.assertEqual(match.snakes["edge"].death_reason, "wall")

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
        self.assertEqual(len(game.frame), 8)
        self.assertEqual(len(game.frame[0]), 12)


if __name__ == "__main__":
    unittest.main()
