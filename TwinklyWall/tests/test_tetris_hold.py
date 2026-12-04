"""Modern hold (STORE_PIECE). Dummy video only; no mmap, Flask, or network."""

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
    BORDER_THICKNESS,
    GRID_HEIGHT,
    GRID_PIXEL_SIZE,
    GRID_WIDTH,
    MODERN_MAX_DOWN_TIME_SECONDS,
    TETROMINO_COLORS,
)
from games.tetris.enums import Gamemode, TetrominoType
from games.tetris.tetris import Tetris
from games.tetris.tetromino import Tetromino
import games.tetris.tetris as tetris_module


class _Player:
    def __init__(self, player_id="hold"):
        self.player_id = player_id
        self.game_state = {}


def spawn_position(piece_type):
    size = piece_type.size
    return ((GRID_WIDTH - size) // 2, GRID_HEIGHT - size)


def drop_until_grounded(game):
    for _ in range(GRID_HEIGHT + 4):
        if not game._move_tetromino((0, -1)):
            return
    raise AssertionError("piece never reached the floor")


def force_top_out(game):
    """Lock the live piece into a blocked spawn, the same top-out the well uses."""
    drop_until_grounded(game)
    game.randomizer.next_piece = TetrominoType.I_PIECE
    size = TetrominoType.I_PIECE.size
    origin = ((GRID_WIDTH - size) // 2, GRID_HEIGHT - size)
    probe = Tetromino(TetrominoType.I_PIECE, grid_position=origin)
    for local_y, grid_y in enumerate(range(origin[1], origin[1] + size)):
        for local_x, grid_x in enumerate(range(origin[0], origin[0] + size)):
            if probe.shape_instance[-local_y + size - 1][local_x]:
                game.dead_grid[grid_y][grid_x] = TetrominoType.I_PIECE.value
    game.cannot_move_down = True
    game.drop_time_elapsed = 0
    if game.gamemode == Gamemode.MODERN:
        game.down_time_elapsed = 0
        game.tick(MODERN_MAX_DOWN_TIME_SECONDS, 60)
    else:
        game.tick(0.001, 60)


def gutter_has_color(game, color):
    border_x = int(game.game_x_offset * GRID_PIXEL_SIZE) - BORDER_THICKNESS
    width, height = game.screen.get_size()
    for y in range(height):
        for x in range(max(border_x, 0)):
            pixel = game.screen.get_at((x, y))
            if (pixel.r, pixel.g, pixel.b) == color:
                return True
    return False


class TetrisHoldTests(unittest.TestCase):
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
        player = _Player()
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

    def count_pulls(self, game):
        pulls = []
        original = game.randomizer.pull_piece

        def counting_pull():
            pulls.append(1)
            return original()

        game.randomizer.pull_piece = counting_pull
        return pulls

    def test_modern_first_store_parks_live_piece(self):
        game = self.make_game(Gamemode.MODERN)
        send = self.command_sender(game)
        live_type = game.live_tetromino.type
        next_type = game.randomizer.next_piece
        self.assertNotEqual(live_type, next_type)
        pulls = self.count_pulls(game)

        send("STORE_PIECE")

        self.assertEqual(pulls, [1])
        self.assertEqual(game.held_piece, live_type)
        self.assertEqual(game.live_tetromino.type, next_type)
        self.assertEqual(game.live_tetromino.grid_position, spawn_position(next_type))
        self.assertNotEqual(game.randomizer.next_piece, next_type)
        self.assertFalse(game.hold_swap_used)

        game.tick(0, 60)
        self.assertTrue(gutter_has_color(game, TETROMINO_COLORS[live_type.value]))

    def test_modern_second_store_swaps(self):
        game = self.make_game(Gamemode.MODERN)
        send = self.command_sender(game)
        send("STORE_PIECE")
        held_type = game.held_piece
        live_type = game.live_tetromino.type
        next_type = game.randomizer.next_piece
        bag = list(game.randomizer.contents)

        game.move_piece_right()
        self.assertNotEqual(game.live_tetromino.grid_position, spawn_position(live_type))
        pulls = self.count_pulls(game)

        send("STORE_PIECE")

        self.assertEqual(pulls, [])
        self.assertEqual(game.held_piece, live_type)
        self.assertEqual(game.live_tetromino.type, held_type)
        self.assertEqual(game.live_tetromino.grid_position, spawn_position(held_type))
        fresh = Tetromino(held_type)
        self.assertEqual(game.live_tetromino.shape_instance, fresh.shape_instance)
        self.assertEqual(game.randomizer.next_piece, next_type)
        self.assertEqual(game.randomizer.contents, bag)
        self.assertTrue(game.hold_swap_used)

    def test_modern_third_store_before_lock_does_nothing(self):
        game = self.make_game(Gamemode.MODERN)
        send = self.command_sender(game)
        send("STORE_PIECE")
        send("STORE_PIECE")
        game.move_piece_left()

        piece = game.live_tetromino
        position = piece.grid_position
        shape = [row[:] for row in piece.shape_instance]
        held = game.held_piece
        next_type = game.randomizer.next_piece
        bag = list(game.randomizer.contents)
        pulls = self.count_pulls(game)

        send("STORE_PIECE")

        self.assertEqual(pulls, [])
        self.assertIs(game.live_tetromino, piece)
        self.assertEqual(game.live_tetromino.grid_position, position)
        self.assertEqual(game.live_tetromino.shape_instance, shape)
        self.assertEqual(game.held_piece, held)
        self.assertEqual(game.randomizer.next_piece, next_type)
        self.assertEqual(game.randomizer.contents, bag)

    def test_hold_works_again_after_lock(self):
        game = self.make_game(Gamemode.MODERN)
        send = self.command_sender(game)
        send("STORE_PIECE")
        send("STORE_PIECE")
        ignored = game.live_tetromino
        send("STORE_PIECE")
        self.assertIs(game.live_tetromino, ignored)

        drop_until_grounded(game)
        held_before_lock = game.held_piece
        next_before_lock = game.randomizer.next_piece
        pulls = self.count_pulls(game)
        game._lock_piece()

        self.assertEqual(pulls, [1])
        self.assertTrue(game.is_playing)
        self.assertFalse(game.hold_swap_used)
        self.assertEqual(game.held_piece, held_before_lock)
        self.assertEqual(game.live_tetromino.type, next_before_lock)

        pulls.clear()
        send("STORE_PIECE")

        self.assertEqual(pulls, [])
        self.assertEqual(game.live_tetromino.type, held_before_lock)
        self.assertEqual(game.held_piece, next_before_lock)
        self.assertEqual(game.live_tetromino.grid_position, spawn_position(held_before_lock))
        self.assertTrue(game.hold_swap_used)

        parked = game.live_tetromino
        send("STORE_PIECE")
        self.assertIs(game.live_tetromino, parked)

    def test_classic_store_piece_is_ignored(self):
        game = self.make_game(Gamemode.CLASSIC)
        send = self.command_sender(game)
        game.move_piece_left()
        piece = game.live_tetromino
        position = piece.grid_position
        shape = [row[:] for row in piece.shape_instance]
        next_type = game.randomizer.next_piece
        pulls = self.count_pulls(game)

        send("STORE_PIECE")
        send("STORE_PIECE")
        send("STORE_PIECE")

        self.assertEqual(pulls, [])
        self.assertIs(game.live_tetromino, piece)
        self.assertEqual(game.live_tetromino.grid_position, position)
        self.assertEqual(game.live_tetromino.shape_instance, shape)
        self.assertEqual(game.randomizer.next_piece, next_type)
        self.assertIsNone(game.held_piece)
        self.assertFalse(game.hold_swap_used)

    def test_restart_clears_hold(self):
        game = self.make_game(Gamemode.MODERN)
        send = self.command_sender(game)
        send("STORE_PIECE")
        send("STORE_PIECE")
        self.assertIsNotNone(game.held_piece)
        self.assertTrue(game.hold_swap_used)

        force_top_out(game)
        self.assertFalse(game.is_playing)
        self.assertIsNotNone(game.held_piece)

        self.assertTrue(game.restart())
        self.assertIsNone(game.held_piece)
        self.assertFalse(game.hold_swap_used)
        self.assertTrue(game.is_playing)

        live_type = game.live_tetromino.type
        next_type = game.randomizer.next_piece
        pulls = self.count_pulls(game)
        send("STORE_PIECE")

        self.assertEqual(pulls, [1])
        self.assertEqual(game.held_piece, live_type)
        self.assertEqual(game.live_tetromino.type, next_type)
        self.assertFalse(game.hold_swap_used)


if __name__ == "__main__":
    unittest.main()
