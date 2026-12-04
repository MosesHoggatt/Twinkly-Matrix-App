"""Drop scoring and the published scoreboard. Dummy video only; no mmap, Flask, or network."""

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

from games.tetris.constants import CLASSIC_START_LEVEL_INDEX
from games.tetris.enums import Gamemode
from games.tetris.tetris import Tetris
import games.tetris.tetris as tetris_module


class _Player:
    def __init__(self, player_id):
        self.player_id = player_id
        self.game_state = {}


def cells_until_ground(game):
    """How many cells the live piece can fall, without moving it."""
    x, y = game.live_tetromino.grid_position
    distance = 0
    while game._check_move_validity((x, y - distance - 1)):
        distance += 1
    return distance


class TetrisScoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        pygame.display.set_mode((1, 1))

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def make_game(self, mode):
        canvas = pygame.Surface((80, 50), pygame.SRCALPHA)
        return Tetris(canvas, True, 0, mode)

    def test_modern_gravity_scores_nothing(self):
        game = self.make_game(Gamemode.MODERN)
        self.assertEqual(game.score, 0)
        start_y = game.live_tetromino.grid_position[1]
        interval = game.drop_interval

        for _ in range(4):
            game.tick(interval, 60)
        for _ in range(3):
            self.assertTrue(game._drop_tetromino(is_soft_drop=False))

        self.assertEqual(game.score, 0)
        self.assertLess(game.live_tetromino.grid_position[1], start_y)
        self.assertTrue(game.is_playing)

    def test_modern_soft_drop_one_cell_scores_one(self):
        game = self.make_game(Gamemode.MODERN)
        origin = game.live_tetromino.grid_position

        game.drop_piece(True)

        self.assertEqual(game.score, 1)
        self.assertEqual(
            game.live_tetromino.grid_position,
            (origin[0], origin[1] - 1),
        )
        game.drop_piece(False)
        self.assertEqual(game.score, 1)

    def test_modern_hard_drop_scores_two_per_cell_once(self):
        game = self.make_game(Gamemode.MODERN)
        distance = cells_until_ground(game)
        self.assertGreater(distance, 1)

        game.hard_drop_piece()

        self.assertEqual(game.score, 2 * distance)
        self.assertTrue(game.is_playing)
        self.assertTrue(any(cell for row in game.dead_grid for cell in row))

    def test_classic_hard_drop_scores_nothing(self):
        game = self.make_game(Gamemode.CLASSIC)
        position = game.live_tetromino.grid_position
        shape = [row[:] for row in game.live_tetromino.shape_instance]
        game.score = 12

        game.hard_drop_piece()

        self.assertEqual(game.score, 12)
        self.assertEqual(game.live_tetromino.grid_position, position)
        self.assertEqual(game.live_tetromino.shape_instance, shape)
        self.assertTrue(game.is_playing)
        self.assertFalse(any(cell for row in game.dead_grid for cell in row))

    def test_classic_initial_scoreboard_level_is_zero(self):
        first = _Player("p1")
        joined_later = _Player("p2")
        roster = [first]
        calls = []
        original_scores = tetris_module.set_player_score_data
        original_players = tetris_module.get_active_players_for_game

        def active_players(*args, **kwargs):
            return list(roster)

        def write_score(player_id, score, level=1, lines=0):
            calls.append((player_id, score, level, lines))
            for player in roster:
                if player.player_id == player_id:
                    player.game_state["score"] = score
                    player.game_state["level"] = level
                    player.game_state["lines"] = lines

        tetris_module.get_active_players_for_game = active_players
        tetris_module.set_player_score_data = write_score
        try:
            game = self.make_game(Gamemode.CLASSIC)

            self.assertEqual(CLASSIC_START_LEVEL_INDEX, 0)
            self.assertEqual(game.level_index, 0)
            self.assertEqual(game.score, 0)
            self.assertEqual(first.game_state["score"], 0)
            self.assertEqual(first.game_state["level"], 0)
            self.assertEqual(first.game_state["lines"], 0)
            self.assertEqual(first.game_state["phase"], "playing")
            self.assertEqual(first.game_state["gamemode"], Gamemode.CLASSIC.value)
            self.assertTrue(calls)
            self.assertTrue(all(level == 0 for _pid, _score, level, _lines in calls))

            roster.append(joined_later)
            game._update_scoreboard()

            self.assertEqual(joined_later.game_state["score"], 0)
            self.assertEqual(joined_later.game_state["level"], 0)
            self.assertEqual(joined_later.game_state["lines"], 0)
            self.assertEqual(joined_later.game_state["phase"], "playing")
            self.assertEqual(joined_later.game_state["gamemode"], Gamemode.CLASSIC.value)
            self.assertEqual(first.game_state["level"], 0)
        finally:
            tetris_module.set_player_score_data = original_scores
            tetris_module.get_active_players_for_game = original_players


if __name__ == "__main__":
    unittest.main()
