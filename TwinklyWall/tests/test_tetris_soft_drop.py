"""Soft drop vs hard drop. Dummy video only; no mmap, Flask, or network."""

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

from games.tetris.constants import CLASSIC_SOFT_DROP_SPEED_DIVISOR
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


class TetrisSoftDropTests(unittest.TestCase):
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

    def command_sender(self, game):
        """Bind the real input handler and return a one-command sender."""
        player = _Player("soft-drop")
        found = []
        original_set = tetris_module.set_input_handler
        original_players = tetris_module.get_active_players_for_game

        def capture(player_id, handler):
            found.append(handler)

        tetris_module.set_input_handler = capture
        tetris_module.get_active_players_for_game = lambda *args, **kwargs: [player]
        try:
            game.begin_play()
        finally:
            tetris_module.set_input_handler = original_set
            tetris_module.get_active_players_for_game = original_players
        self.assertEqual(len(found), 1)

        def send(cmd):
            found[0](player, {"cmd": cmd})

        return send

    def test_move_down_softens_gravity_until_release(self):
        game = self.make_game(Gamemode.CLASSIC)
        send = self.command_sender(game)
        normal = float(game.drop_interval)
        start_y = game.live_tetromino.grid_position[1]

        send("MOVE_DOWN")

        self.assertTrue(game.is_soft_dropping)
        soft = float(game.drop_interval)
        self.assertAlmostEqual(soft, normal / CLASSIC_SOFT_DROP_SPEED_DIVISOR)

        game.drop_time_elapsed = 0
        game.tick(soft, 60)
        self.assertEqual(game.live_tetromino.grid_position[1], start_y - 1)
        # Holding across the tick keeps the flag. The next repeat does too.
        self.assertTrue(game.is_soft_dropping)
        send("MOVE_DOWN")
        self.assertTrue(game.is_soft_dropping)
        self.assertAlmostEqual(float(game.drop_interval), soft)

        send("MOVE_DOWN_RELEASE")

        self.assertFalse(game.is_soft_dropping)
        self.assertAlmostEqual(float(game.drop_interval), normal)
        held_y = game.live_tetromino.grid_position[1]
        game.drop_time_elapsed = 0
        game.tick(soft, 60)
        self.assertEqual(game.live_tetromino.grid_position[1], held_y)

    def test_soft_drop_flag_survives_same_drain_until_tick(self):
        game = self.make_game(Gamemode.CLASSIC)
        send = self.command_sender(game)
        normal = float(game.drop_interval)
        start_y = game.live_tetromino.grid_position[1]

        # One queue drain applies every command before the game ticks.
        send("MOVE_DOWN")
        send("MOVE_DOWN_RELEASE")

        self.assertTrue(game.is_soft_dropping)
        soft = float(game.drop_interval)
        self.assertAlmostEqual(soft, normal / CLASSIC_SOFT_DROP_SPEED_DIVISOR)

        game.drop_time_elapsed = 0
        game.tick(soft, 60)

        self.assertEqual(game.live_tetromino.grid_position[1], start_y - 1)
        self.assertFalse(game.is_soft_dropping)
        self.assertAlmostEqual(float(game.drop_interval), normal)

    def test_held_soft_drop_scores_when_piece_locks(self):
        game = self.make_game(Gamemode.CLASSIC)
        send = self.command_sender(game)
        send("MOVE_DOWN")
        dropped = 0

        for _ in range(40):
            if game.cannot_move_down:
                break
            y = game.live_tetromino.grid_position[1]
            game.drop_time_elapsed = game.drop_interval
            game.tick(0, 60)
            if game.live_tetromino.grid_position[1] < y:
                dropped += 1
            self.assertTrue(game.is_soft_dropping)

        self.assertGreater(dropped, 1)
        self.assertTrue(game.cannot_move_down)
        self.assertEqual(game.score, 0)
        self.assertEqual(game.soft_drop_streak, dropped)

        game.tick(0, 60)

        self.assertEqual(game.score, dropped)
        self.assertTrue(game.is_playing)
        self.assertTrue(game.is_soft_dropping)

    def test_modern_hard_drop_once_ignores_soft_drop_flag(self):
        game = self.make_game(Gamemode.MODERN)
        send = self.command_sender(game)
        distance = cells_until_ground(game)
        self.assertGreater(distance, 1)
        # A soft-drop hold must not add the 1-point steps on top of the 2 per cell.
        game.is_soft_dropping = True
        game.soft_drop_streak = distance

        send("HARD_DROP")

        self.assertEqual(game.score, 2 * distance)
        self.assertNotEqual(game.score, 3 * distance)
        self.assertTrue(game.is_playing)
        filled = sum(cell != 0 for row in game.dead_grid for cell in row)
        self.assertEqual(filled, 4)


if __name__ == "__main__":
    unittest.main()
