"""Center hard-drops on a 10x25 Modern well.

Fourteen unmoved hard drops topping out with zero line clears matches a
measured phone session (score 310 here; 311 there after one soft-drop point).
Pieces rest on the floor or on the stack. That is the well filling in the
middle, not a lock or spawn bug.
"""

import os
import random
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

from games.tetris.enums import Gamemode
from games.tetris.tetris import Tetris


def _filled(game):
    return sum(1 for row in game.dead_grid for cell in row if cell)


def _min_filled_row(game):
    rows = [y for y, row in enumerate(game.dead_grid) if any(row)]
    return min(rows) if rows else None


class TetrisHardDropStackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        pygame.display.set_mode((1, 1))

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def make_game(self):
        canvas = pygame.Surface((90, 50), pygame.SRCALPHA)
        return Tetris(canvas, True, 1, Gamemode.MODERN)

    def test_first_hard_drop_rests_on_the_floor(self):
        random.seed(0)
        game = self.make_game()
        game.hard_drop_piece()
        self.assertTrue(game.is_playing)
        self.assertEqual(_min_filled_row(game), 0)
        self.assertEqual(_filled(game), 4)
        self.assertGreater(game.score, 0)
        self.assertEqual(game.score % 2, 0)
        self.assertEqual(game.total_lines_cleared, 0)

    def test_eight_center_drops_are_still_in_play(self):
        for seed in range(8):
            random.seed(seed)
            game = self.make_game()
            for _ in range(8):
                self.assertTrue(game.is_playing, seed)
                game.hard_drop_piece()
            self.assertTrue(game.is_playing, seed)
            self.assertEqual(game.total_lines_cleared, 0, seed)
            self.assertEqual(_filled(game), 32, seed)
            self.assertEqual(_min_filled_row(game), 0, seed)

    def test_seed_zero_tops_out_on_the_fourteenth_drop(self):
        random.seed(0)
        game = self.make_game()
        drops = 0
        while game.is_playing and drops < 20:
            game.hard_drop_piece()
            drops += 1
        self.assertEqual(drops, 14)
        self.assertFalse(game.is_playing)
        self.assertEqual(game.total_lines_cleared, 0)
        self.assertEqual(game.score, 310)
        self.assertEqual(_filled(game), 4 * drops)
        self.assertEqual(_min_filled_row(game), 0)
