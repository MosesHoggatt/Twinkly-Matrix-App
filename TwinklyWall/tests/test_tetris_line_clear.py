"""Line clear and fade tests. Dummy video only; no mmap, Flask, or network."""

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

from games.tetris.constants import GRID_HEIGHT, GRID_WIDTH, LINE_FADE_TIME_SECONDS
from games.tetris.enums import Gamemode, TetrominoType
from games.tetris.tetris import Tetris
from games.tetris.tetromino import Tetromino
import games.tetris.tetris as tetris_module


class _Player:
    def __init__(self, player_id):
        self.player_id = player_id
        self.game_state = {}


def filled_cells(game):
    cells = []
    for y, row in enumerate(game.dead_grid):
        for x, value in enumerate(row):
            if value:
                cells.append((x, y, value))
    return cells


class TetrisLineClearTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        pygame.display.set_mode((1, 1))

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def make_game(self):
        canvas = pygame.Surface((80, 50), pygame.SRCALPHA)
        return Tetris(canvas, True, 0, Gamemode.CLASSIC)

    def test_tetris_drops_the_stack_once_and_adds_four_lines(self):
        player = _Player("phone")
        published = []
        original_scores = tetris_module.set_player_score_data
        original_players = tetris_module.get_active_players_for_game

        def write_score(player_id, score, level=1, lines=0):
            published.append((player_id, score, level, lines))
            player.game_state["lines"] = lines

        tetris_module.set_player_score_data = write_score
        tetris_module.get_active_players_for_game = lambda *args, **kwargs: [player]
        try:
            game = self.make_game()
            for y in range(4):
                for x in range(GRID_WIDTH):
                    game.dead_grid[y][x] = TetrominoType.T_PIECE.value
            game.dead_grid[5][1] = TetrominoType.O_PIECE.value
            game.dead_grid[8][2] = TetrominoType.J_PIECE.value
            # Filled cells sit inside the four full rows, so the lock adds no extra blocks.
            game.live_tetromino = Tetromino(TetrominoType.I_PIECE, grid_position=(3, -1))
            upcoming = game.randomizer.next_piece
            published.clear()

            game._lock_piece()

            self.assertIsNone(game.live_tetromino)
            self.assertEqual(game.randomizer.next_piece, upcoming)
            self.assertEqual(game.total_lines_cleared, 0)
            self.assertEqual(sorted(y for y, _alpha, _time in game.fading_lines), [0, 1, 2, 3])
            self.assertTrue(all(0 not in game.dead_grid[y] for y in range(4)))
            self.assertEqual(game.dead_grid[5][1], TetrominoType.O_PIECE.value)
            self.assertEqual(game.dead_grid[8][2], TetrominoType.J_PIECE.value)
            self.assertEqual(published, [])

            half = LINE_FADE_TIME_SECONDS / 2
            game.tick(half, 60)

            self.assertTrue(game.is_playing)
            self.assertIsNone(game.live_tetromino)
            self.assertEqual(game.randomizer.next_piece, upcoming)
            self.assertEqual(sorted(y for y, _alpha, _time in game.fading_lines), [0, 1, 2, 3])
            self.assertEqual(game.dead_grid[5][1], TetrominoType.O_PIECE.value)
            self.assertEqual(game.dead_grid[8][2], TetrominoType.J_PIECE.value)
            self.assertEqual(game.snapshot_state()["lines"], 0)

            game.tick(half, 60)

            self.assertTrue(game.is_playing)
            self.assertIsNotNone(game.live_tetromino)
            self.assertEqual(game.live_tetromino.type, upcoming)
            self.assertEqual(game.fading_lines, [])
            self.assertEqual(game.total_lines_cleared, 4)
            self.assertEqual(game.snapshot_state()["lines"], 4)
            self.assertEqual(published[-1][3], 4)
            self.assertEqual(player.game_state["lines"], 4)
            self.assertEqual(
                filled_cells(game),
                [
                    (1, 1, TetrominoType.O_PIECE.value),
                    (2, 4, TetrominoType.J_PIECE.value),
                ],
            )
        finally:
            tetris_module.set_player_score_data = original_scores
            tetris_module.get_active_players_for_game = original_players

    def test_finished_fade_does_not_drop_the_next_fade(self):
        game = self.make_game()
        original = game.live_tetromino
        upcoming = game.randomizer.next_piece
        game.dead_grid[0][0] = TetrominoType.O_PIECE.value
        game.dead_grid[10][1] = TetrominoType.J_PIECE.value
        game._line_clear_active = True
        game._rows_pending_removal = [1, 4, 6]
        game.fading_lines = [
            (1, 255, LINE_FADE_TIME_SECONDS),
            (4, 255, 0.0),
            (6, 255, LINE_FADE_TIME_SECONDS),
        ]

        game._animate_line_clears(0.05)

        self.assertEqual([y for y, _alpha, _time in game.fading_lines], [4])
        self.assertAlmostEqual(game.fading_lines[0][2], 0.05)
        self.assertIs(game.live_tetromino, original)
        self.assertEqual(game.randomizer.next_piece, upcoming)
        self.assertEqual(game.dead_grid[0][0], TetrominoType.O_PIECE.value)
        self.assertEqual(game.dead_grid[10][1], TetrominoType.J_PIECE.value)
        self.assertEqual(game.total_lines_cleared, 0)

        game._animate_line_clears(LINE_FADE_TIME_SECONDS)

        self.assertEqual(game.fading_lines, [])
        self.assertEqual(game.total_lines_cleared, 3)
        self.assertEqual(game.dead_grid[0][0], TetrominoType.O_PIECE.value)
        self.assertEqual(game.dead_grid[7][1], TetrominoType.J_PIECE.value)
        self.assertEqual(game.live_tetromino.type, upcoming)
        self.assertIsNot(game.live_tetromino, original)

    def test_full_top_line_that_clears_does_not_end_the_game(self):
        game = self.make_game()
        ceiling = int(game.game_over_grid_ceiling)
        for x in range(GRID_WIDTH):
            game.dead_grid[ceiling][x] = TetrominoType.L_PIECE.value
        game.live_tetromino = Tetromino(TetrominoType.I_PIECE, grid_position=(3, -1))

        game._lock_piece()

        self.assertTrue(game.is_playing)
        self.assertIsNone(game.live_tetromino)
        self.assertEqual([y for y, _alpha, _time in game.fading_lines], [ceiling])

        game.tick(LINE_FADE_TIME_SECONDS, 60)

        self.assertTrue(game.is_playing)
        self.assertIsNotNone(game.live_tetromino)
        self.assertEqual(game.total_lines_cleared, 1)
        self.assertTrue(all(cell == 0 for cell in game.dead_grid[ceiling]))

    def test_incomplete_ceiling_still_ends_the_game(self):
        game = self.make_game()
        ceiling = int(game.game_over_grid_ceiling)
        for x in range(GRID_WIDTH - 1):
            game.dead_grid[ceiling][x] = TetrominoType.O_PIECE.value
        game.live_tetromino = Tetromino(TetrominoType.I_PIECE, grid_position=(3, -1))

        game._lock_piece()

        self.assertFalse(game.is_playing)
        self.assertEqual(game.fading_lines, [])
        self.assertEqual(game.total_lines_cleared, 0)
        self.assertEqual(game.dead_grid[0][3], TetrominoType.I_PIECE.value)


if __name__ == "__main__":
    unittest.main()
