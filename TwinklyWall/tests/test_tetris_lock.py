"""Lock and top-out tests for Tetris. Dummy video only; no mmap and no network."""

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

from games.tetris.constants import GRID_HEIGHT, GRID_WIDTH
from games.tetris.enums import Gamemode, TetrominoType
from games.tetris.tetris import Tetris
from games.tetris.tetromino import Tetromino


def occupied_cells(game):
    piece = game.live_tetromino
    origin_x, origin_y = piece.grid_position
    size = piece.type.size
    cells = []
    for local_y, grid_y in enumerate(range(origin_y, origin_y + size)):
        for local_x, grid_x in enumerate(range(origin_x, origin_x + size)):
            if piece.shape_instance[-local_y + size - 1][local_x]:
                cells.append((grid_x, grid_y))
    return cells


def drop_until_grounded(game):
    for _ in range(GRID_HEIGHT + 4):
        if not game._move_tetromino((0, -1)):
            return
    raise AssertionError("piece never reached the floor")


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


class TetrisLockTests(unittest.TestCase):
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

    def test_lock_on_floor_writes_current_cells(self):
        game = self.make_game()
        drop_until_grounded(game)
        cells = occupied_cells(game)
        piece_value = game.live_tetromino.type.value
        self.assertTrue(cells)
        self.assertEqual(min(y for _x, y in cells), 0)
        origin_x = game.live_tetromino.grid_position[0]
        self.assertFalse(game._check_move_validity((origin_x, game.live_tetromino.grid_position[1] - 1)))

        stepped = []
        original_move = game._move_tetromino

        def track_move(offset):
            stepped.append(tuple(offset))
            return original_move(offset)

        game._move_tetromino = track_move
        game._lock_piece()

        self.assertNotIn((0, -1), stepped)
        filled = [
            (x, y)
            for y, row in enumerate(game.dead_grid)
            for x, value in enumerate(row)
            if value
        ]
        self.assertEqual(sorted(filled), sorted(cells))
        for x, y in cells:
            self.assertEqual(game.dead_grid[y][x], piece_value)

    def test_rotate_on_ground_does_not_lock_in_midair(self):
        game = self.make_game()
        game.live_tetromino = Tetromino(TetrominoType.T_PIECE, grid_position=(3, 10))
        drop_until_grounded(game)
        grounded_y = game.live_tetromino.grid_position[1]
        self.assertFalse(game._check_move_validity((3, grounded_y - 1)))

        game.cannot_move_down = True
        game.drop_time_elapsed = 0
        game.rotate_clockwise()

        kicked = game.live_tetromino.grid_position
        self.assertGreater(kicked[1], grounded_y)
        self.assertTrue(game._check_move_validity((kicked[0], kicked[1] - 1)))
        self.assertFalse(game.cannot_move_down)

        airborne = occupied_cells(game)
        self.assertTrue(all(y > 0 for _x, y in airborne))
        game.tick(0.001, 60)

        self.assertTrue(game.is_playing)
        self.assertEqual(game.live_tetromino.type, TetrominoType.T_PIECE)
        self.assertEqual(game.live_tetromino.grid_position, kicked)
        for x, y in airborne:
            self.assertEqual(game.dead_grid[y][x], 0)
        self.assertTrue(all(value == 0 for row in game.dead_grid for value in row))

    def test_spawn_into_overlap_sets_game_over_and_stops_input(self):
        game = self.make_game()
        drop_until_grounded(game)
        game.randomizer.next_piece = TetrominoType.I_PIECE
        for x, y in spawn_cells(TetrominoType.I_PIECE):
            self.assertLess(y, game.game_over_grid_ceiling)
            game.dead_grid[y][x] = TetrominoType.I_PIECE.value

        floor_cells = occupied_cells(game)
        piece_value = game.live_tetromino.type.value
        game.cannot_move_down = True
        game.drop_time_elapsed = 0
        game.tick(0.001, 60)

        self.assertFalse(game.is_playing)
        for x, y in floor_cells:
            self.assertEqual(game.dead_grid[y][x], piece_value)

        ceiling = self.make_game()
        drop_until_grounded(ceiling)
        top_row = GRID_HEIGHT - 1
        for x in range(GRID_WIDTH - 1):
            ceiling.dead_grid[top_row][x] = TetrominoType.O_PIECE.value
        ceiling.cannot_move_down = True
        ceiling.drop_time_elapsed = 0
        ceiling.tick(0.001, 60)
        self.assertFalse(ceiling.is_playing)

        self._assert_input_does_not_mutate(game)

    def _assert_input_does_not_mutate(self, game):
        game.dead_grid = [[0 for _x in range(GRID_WIDTH)] for _y in range(GRID_HEIGHT)]
        game.live_tetromino = Tetromino(TetrominoType.I_PIECE, grid_position=(4, 8))
        position = game.live_tetromino.grid_position
        shape = [row[:] for row in game.live_tetromino.shape_instance]
        self.assertTrue(game._check_move_validity((position[0] - 1, position[1])))

        game.move_piece_left()
        game.move_piece_right()
        game.rotate_clockwise()
        game.rotate_counterclockwise()
        game.drop_piece(True)
        game.drop_piece(False)
        game.hard_drop_piece()

        self.assertFalse(game.is_playing)
        self.assertFalse(game.is_soft_dropping)
        self.assertEqual(game.live_tetromino.grid_position, position)
        self.assertEqual(game.live_tetromino.shape_instance, shape)
        self.assertTrue(all(value == 0 for row in game.dead_grid for value in row))


if __name__ == "__main__":
    unittest.main()
