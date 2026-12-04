"""Game of Life rules. No pygame, mmap, or Flask."""

import random
import unittest

from games.life.life import COLS, ROWS, LifeGame, next_generation


class LifeTests(unittest.TestCase):
    def test_board_maps_onto_the_wall(self):
        game = LifeGame()
        self.assertEqual(game.cols, COLS)
        self.assertEqual(game.rows, ROWS)
        self.assertEqual(COLS * 2, 90)
        self.assertEqual(ROWS * 2, 50)
        self.assertFalse(game.running)

    def test_blinker_oscillates(self):
        grid = [[0 for _ in range(5)] for _ in range(5)]
        grid[2][1] = grid[2][2] = grid[2][3] = 1
        stepped = next_generation(grid)
        self.assertEqual(
            [stepped[y][2] for y in range(5)],
            [0, 1, 1, 1, 0],
        )
        self.assertEqual(sum(sum(row) for row in stepped), 3)
        self.assertEqual(next_generation(stepped), grid)

    def test_block_stays_still(self):
        grid = [[0 for _ in range(4)] for _ in range(4)]
        grid[1][1] = grid[1][2] = grid[2][1] = grid[2][2] = 1
        self.assertEqual(next_generation(grid), grid)

    def test_toggle_in_edit_mode_and_not_while_running(self):
        game = LifeGame(cols=4, rows=4)
        self.assertTrue(game.toggle(1, 2))
        self.assertEqual(game.grid[2][1], 1)
        self.assertTrue(game.toggle(1, 2))
        self.assertEqual(game.grid[2][1], 0)
        game.set_running(True)
        self.assertFalse(game.toggle(0, 0))
        self.assertEqual(game.grid[0][0], 0)
        self.assertFalse(game.toggle("x", "y"))

    def test_step_clear_random_and_speed(self):
        game = LifeGame(cols=6, rows=6)
        game.grid[2][1] = game.grid[2][2] = game.grid[2][3] = 1
        game.step()
        self.assertEqual(game.generation, 1)
        self.assertEqual(game.grid[1][2], 1)

        game.set_speed(99)
        self.assertEqual(game.speed, 12)
        game.set_speed(0)
        self.assertEqual(game.speed, 1)
        game.set_speed("fast")
        self.assertEqual(game.speed, 1)

        game.random_fill(density=0.5, rng=random.Random(2))
        filled = sum(sum(row) for row in game.grid)
        self.assertGreater(filled, 0)
        self.assertLess(filled, game.cols * game.rows)
        game.set_running(True)
        game.clear()
        self.assertFalse(game.running)
        self.assertEqual(game.generation, 0)
        self.assertEqual(sum(sum(row) for row in game.grid), 0)

    def test_simulation_advances_only_while_running(self):
        game = LifeGame(cols=5, rows=5)
        game.grid[2][1] = game.grid[2][2] = game.grid[2][3] = 1
        game.tick(1.0)
        self.assertEqual(game.generation, 0)
        game.set_running(True)
        game.speed = 10
        game.tick(0.1)
        self.assertEqual(game.generation, 1)
        self.assertEqual(game.grid[1][2], 1)

    def test_snapshot_round_trips_the_grid(self):
        game = LifeGame(cols=3, rows=2)
        game.toggle(0, 1)
        snap = game.snapshot()
        self.assertEqual(snap["phase"], "paused")
        self.assertEqual(snap["cols"], 3)
        self.assertEqual(snap["rows"], 2)
        self.assertEqual(snap["grid"], ["000", "100"])
        self.assertFalse(snap["running"])
        game.set_running(True)
        self.assertEqual(game.snapshot()["phase"], "playing")
        self.assertTrue(game.snapshot()["running"])
