"""Gravity from elapsed time. Dummy video only; no mmap, Flask, or network."""

import os
import sys
import types
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

game_players = types.ModuleType("game_players")
game_players.set_player_score_data = lambda *args, **kwargs: None
game_players.get_active_players_for_game = lambda *args, **kwargs: []
players = types.ModuleType("players")
players.set_input_handler = lambda *args, **kwargs: None
sys.modules.setdefault("game_players", game_players)
sys.modules.setdefault("players", players)

import pygame

from games.tetris.constants import CLASSIC_NES_FPS, CLASSIC_START_LEVEL_INDEX, MODERN_START_LEVEL_INDEX
from games.tetris.enums import Gamemode
from games.tetris.tetris import Tetris


# The wall loop renders at 20 fps. Gravity may take several cells inside that tick.
RENDER_TICK_SECONDS = 0.05
CLASSIC_ONE_FRAME_LEVEL = 29


def cells_until_ground(game):
    """How many cells the live piece can fall, without moving it."""
    x, y = game.live_tetromino.grid_position
    distance = 0
    while game._check_move_validity((x, y - distance - 1)):
        distance += 1
    return distance


class TetrisSpeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        pygame.display.set_mode((1, 1))

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def make_game(self, mode, level):
        canvas = pygame.Surface((80, 50), pygame.SRCALPHA)
        return Tetris(canvas, True, level, mode)

    def test_constructor_placeholders_keep_mode_start_levels(self):
        # Tests pass 0. main.py's default is 1. Neither may move Classic off 0
        # or Modern off 1.
        for passed in (CLASSIC_START_LEVEL_INDEX, MODERN_START_LEVEL_INDEX):
            classic = self.make_game(Gamemode.CLASSIC, passed)
            modern = self.make_game(Gamemode.MODERN, passed)
            self.assertEqual(classic.level_index, CLASSIC_START_LEVEL_INDEX)
            self.assertEqual(modern.level_index, MODERN_START_LEVEL_INDEX)
            self.assertEqual(classic.snapshot_state()["level"], 0)
            self.assertEqual(modern.snapshot_state()["level"], 1)

    def test_explicit_start_level_is_applied_and_restored(self):
        classic = self.make_game(Gamemode.CLASSIC, CLASSIC_ONE_FRAME_LEVEL)
        modern = self.make_game(Gamemode.MODERN, 8)
        self.assertEqual(classic.level_index, CLASSIC_ONE_FRAME_LEVEL)
        self.assertEqual(modern.level_index, 8)
        self.assertAlmostEqual(float(classic.drop_interval), 1.0 / CLASSIC_NES_FPS)

        classic.is_playing = False
        classic.level_index = 2
        self.assertTrue(classic.restart())
        self.assertEqual(classic.level_index, CLASSIC_ONE_FRAME_LEVEL)
        self.assertEqual(classic.snapshot_state()["level"], CLASSIC_ONE_FRAME_LEVEL)

    def test_modern_level_one_falls_about_one_row_per_second(self):
        game = self.make_game(Gamemode.MODERN, MODERN_START_LEVEL_INDEX)
        self.assertEqual(game.level_index, 1)
        self.assertAlmostEqual(float(game.drop_interval), 1.0, places=5)
        start_y = game.live_tetromino.grid_position[1]
        piece_type = game.live_tetromino.type

        fallen_each_tick = []
        for _ in range(20):
            game.tick(RENDER_TICK_SECONDS, 20)
            fallen_each_tick.append(start_y - game.live_tetromino.grid_position[1])

        self.assertEqual(fallen_each_tick[-1], 1)
        self.assertTrue(all(fallen == 0 for fallen in fallen_each_tick[:-1]))
        self.assertEqual(game.score, 0)
        self.assertEqual(game.live_tetromino.type, piece_type)
        self.assertTrue(game.is_playing)

    def test_classic_one_frame_level_drops_multiple_cells_in_one_tick(self):
        game = self.make_game(Gamemode.CLASSIC, CLASSIC_ONE_FRAME_LEVEL)
        self.assertEqual(game.level_index, CLASSIC_ONE_FRAME_LEVEL)
        self.assertLess(float(game.drop_interval), RENDER_TICK_SECONDS)
        room = cells_until_ground(game)
        steps = int(RENDER_TICK_SECONDS // float(game.drop_interval))
        self.assertGreater(steps, 1)
        self.assertGreater(room, 1)
        start_y = game.live_tetromino.grid_position[1]

        game.tick(RENDER_TICK_SECONDS, 20)

        fallen = start_y - game.live_tetromino.grid_position[1]
        self.assertEqual(fallen, min(room, steps))
        self.assertGreater(fallen, 1)
        self.assertEqual(game.score, 0)
        self.assertEqual(game.soft_drop_streak, 0)
        self.assertTrue(game.is_playing)
        self.assertIsNotNone(game.live_tetromino)

    def test_small_interval_applies_every_full_interval_and_keeps_remainder(self):
        game = self.make_game(Gamemode.CLASSIC, 0)
        game.drop_interval = 0.02
        game.drop_time_elapsed = 0.0
        room = cells_until_ground(game)
        self.assertGreater(room, 5)
        start_y = game.live_tetromino.grid_position[1]

        game.tick(RENDER_TICK_SECONDS, 20)
        after_first = game.live_tetromino.grid_position[1]
        self.assertEqual(start_y - after_first, 2)

        game.tick(RENDER_TICK_SECONDS, 20)
        after_second = game.live_tetromino.grid_position[1]
        # 0.01s leftover plus another 0.05s is three more cells, not two.
        self.assertEqual(after_first - after_second, 3)
        self.assertEqual(game.score, 0)
        self.assertTrue(game.is_playing)

    def test_soft_drop_multi_cell_tick_scores_on_lock_only(self):
        game = self.make_game(Gamemode.CLASSIC, 0)
        game.is_soft_dropping = True
        game.drop_interval = 0.01
        game.drop_time_elapsed = 0.0
        start_y = game.live_tetromino.grid_position[1]

        game.tick(RENDER_TICK_SECONDS, 20)

        fallen = start_y - game.live_tetromino.grid_position[1]
        self.assertGreater(fallen, 1)
        self.assertEqual(game.score, 0)
        self.assertEqual(game.soft_drop_streak, fallen)
        self.assertTrue(game.is_soft_dropping)
        self.assertTrue(game.is_playing)


if __name__ == "__main__":
    unittest.main()
