"""Restart-after-top-out tests. Dummy video only; no mmap, Flask, or network."""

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

from games.tetris.constants import (
    CLASSIC_START_LEVEL_INDEX,
    GRID_HEIGHT,
    GRID_WIDTH,
    MODERN_MAX_DOWN_TIME_SECONDS,
    MODERN_START_LEVEL_INDEX,
)
from games.tetris.enums import Gamemode, RandomStyle, TetrominoType
from games.tetris.tetris import Tetris, phase_label
from games.tetris.tetromino import Tetromino
import games.tetris.tetris as tetris_module


class _Player:
    def __init__(self, player_id="p1"):
        self.player_id = player_id
        self.game_state = {}


def spawn_cells(piece_type):
    size = piece_type.size
    origin = ((GRID_WIDTH - size) // 2, GRID_HEIGHT - size)
    probe = Tetromino(piece_type, grid_position=origin)
    cells = []
    for local_y, grid_y in enumerate(range(origin[1], origin[1] + size)):
        for local_x, grid_x in enumerate(range(origin[0], origin[0] + size)):
            if probe.shape_instance[-local_y + size - 1][local_x]:
                cells.append((grid_x, grid_y))
    return cells


def drop_until_grounded(game):
    for _ in range(GRID_HEIGHT + 4):
        if not game._move_tetromino((0, -1)):
            return
    raise AssertionError("piece never reached the floor")


def force_top_out(game):
    """Lock the live piece into a blocked spawn, the same top-out the well uses."""
    drop_until_grounded(game)
    game.randomizer.next_piece = TetrominoType.I_PIECE
    for x, y in spawn_cells(TetrominoType.I_PIECE):
        game.dead_grid[y][x] = TetrominoType.I_PIECE.value
    game.cannot_move_down = True
    game.drop_time_elapsed = 0
    if game.gamemode == Gamemode.MODERN:
        game.down_time_elapsed = 0
        game.tick(MODERN_MAX_DOWN_TIME_SECONDS, 60)
    else:
        game.tick(0.001, 60)


def well_has_blocks(game):
    return any(cell for row in game.dead_grid for cell in row)


class TetrisRestartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        pygame.display.set_mode((1, 1))

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def make_game(self, mode=Gamemode.CLASSIC):
        canvas = pygame.Surface((80, 50), pygame.SRCALPHA)
        return Tetris(canvas, True, 0, mode)

    def test_phase_label(self):
        self.assertEqual(phase_label(True), "playing")
        self.assertEqual(phase_label(False), "gameover")

    def test_restart_while_playing_is_refused(self):
        game = self.make_game()
        piece = game.live_tetromino
        bag = game.randomizer
        game.dead_grid[0][0] = TetrominoType.O_PIECE.value
        game.score = 15

        self.assertFalse(game.restart())

        self.assertTrue(game.is_playing)
        self.assertEqual(game.phase, "playing")
        self.assertIs(game.live_tetromino, piece)
        self.assertIs(game.randomizer, bag)
        self.assertEqual(game.score, 15)
        self.assertEqual(game.dead_grid[0][0], TetrominoType.O_PIECE.value)
        self.assertEqual(game.gamemode, Gamemode.CLASSIC)

    def test_restart_after_classic_top_out(self):
        self._assert_restart_after_top_out(
            Gamemode.CLASSIC,
            RandomStyle.SIMPLE,
            CLASSIC_START_LEVEL_INDEX,
        )

    def test_restart_after_modern_top_out(self):
        self._assert_restart_after_top_out(
            Gamemode.MODERN,
            RandomStyle.BAG,
            MODERN_START_LEVEL_INDEX,
        )

    def _assert_restart_after_top_out(self, mode, style, start_level):
        game = self.make_game(mode)
        mode_before = game.gamemode
        force_top_out(game)
        self.assertFalse(game.is_playing)
        self.assertEqual(game.phase, "gameover")
        self.assertTrue(well_has_blocks(game))

        old_piece = game.live_tetromino
        old_bag = game.randomizer
        game.score = 2500
        game.level_index = start_level + 7
        game.total_lines_cleared = 22
        game.points = 9
        game.fading_lines.append((1, 1.0, 0.0))

        self.assertTrue(game.restart())

        self.assertTrue(game.is_playing)
        self.assertEqual(game.score, 0)
        self.assertEqual(game.points, 0)
        self.assertEqual(game.total_lines_cleared, 0)
        self.assertEqual(game.level_index, start_level)
        self.assertIs(game.gamemode, mode_before)
        self.assertEqual(game.gamemode, mode)
        self.assertIsNotNone(game.live_tetromino)
        self.assertIsNot(game.live_tetromino, old_piece)
        self.assertIsNot(game.randomizer, old_bag)
        self.assertEqual(game.randomizer.random_style, style)
        self.assertIsNotNone(game.randomizer.next_piece)
        self.assertFalse(well_has_blocks(game))
        self.assertEqual(game.fading_lines, [])
        self.assertEqual(game.phase, "playing")

        state = game.snapshot_state()
        self.assertEqual(state["phase"], "playing")
        self.assertEqual(state["score"], 0)
        self.assertEqual(state["level"], start_level)
        self.assertEqual(state["lines"], 0)
        self.assertEqual(state["gamemode"], mode.value)

        before = game.live_tetromino.grid_position
        game.move_piece_left()
        self.assertEqual(game.live_tetromino.grid_position, (before[0] - 1, before[1]))
        self.assertFalse(game.restart())
        self.assertEqual(game.score, 0)
        self.assertTrue(game.is_playing)

    def test_published_phase_follows_top_out_and_restart(self):
        game = self.make_game(Gamemode.MODERN)
        player = _Player()
        original_scores = tetris_module.set_player_score_data
        original_players = tetris_module.get_active_players_for_game
        original_bind = tetris_module.set_input_handler
        captured = {}

        def write_score(player_id, score, level=1, lines=0):
            self.assertEqual(player_id, player.player_id)
            player.game_state["score"] = score
            player.game_state["level"] = level
            player.game_state["lines"] = lines

        tetris_module.set_player_score_data = write_score
        tetris_module.get_active_players_for_game = lambda *args, **kwargs: [player]
        tetris_module.set_input_handler = lambda pid, handler: captured.setdefault(pid, handler)
        try:
            game.begin_play()
            game._update_scoreboard()
            self.assertEqual(player.game_state["phase"], "playing")
            self.assertEqual(player.game_state["gamemode"], Gamemode.MODERN.value)

            captured[player.player_id](player, {"cmd": "RESTART"})
            self.assertTrue(game.is_playing)
            self.assertEqual(player.game_state["phase"], "playing")

            force_top_out(game)
            self.assertEqual(player.game_state["phase"], "gameover")
            self.assertEqual(player.game_state["gamemode"], Gamemode.MODERN.value)
            self.assertFalse(game.is_playing)

            game.score = 80
            captured[player.player_id](player, {"cmd": "RESTART"})
            self.assertTrue(game.is_playing)
            self.assertEqual(game.score, 0)
            self.assertIsNotNone(game.live_tetromino)
            self.assertEqual(game.gamemode, Gamemode.MODERN)
            self.assertEqual(player.game_state["phase"], "playing")
            self.assertEqual(player.game_state["score"], 0)
            self.assertEqual(player.game_state["lines"], 0)
            self.assertEqual(player.game_state["level"], MODERN_START_LEVEL_INDEX)
            self.assertEqual(player.game_state["gamemode"], Gamemode.MODERN.value)
            self.assertEqual(game.snapshot_state()["phase"], player.game_state["phase"])
        finally:
            tetris_module.set_player_score_data = original_scores
            tetris_module.get_active_players_for_game = original_players
            tetris_module.set_input_handler = original_bind


if __name__ == "__main__":
    unittest.main()
