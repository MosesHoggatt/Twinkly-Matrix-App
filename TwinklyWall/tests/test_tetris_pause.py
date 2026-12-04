"""Pause freezes the live well. Dummy video only; no mmap, Flask, or network.

PAUSE toggles. A second PAUSE resumes from the same piece and leftover
drop timer. It is ignored after game over. is_playing stays true while paused.
"""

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

from games.tetris.constants import GRID_WIDTH, LINE_FADE_TIME_SECONDS, MODERN_MAX_DOWN_TIME_SECONDS
from games.tetris.enums import Gamemode, TetrominoType
from games.tetris.tetris import Tetris
import games.tetris.tetris as tetris_module


class _Player:
    def __init__(self, player_id="p1"):
        self.player_id = player_id
        self.game_state = {}


def cells_until_ground(game):
    x, y = game.live_tetromino.grid_position
    distance = 0
    while game._check_move_validity((x, y - distance - 1)):
        distance += 1
    return distance


def grid_copy(game):
    return [row[:] for row in game.dead_grid]


class TetrisPauseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        pygame.display.set_mode((1, 1))

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def make_game(self, mode=Gamemode.MODERN):
        canvas = pygame.Surface((80, 50), pygame.SRCALPHA)
        return Tetris(canvas, True, 0, mode)

    def command_sender(self, game):
        player = _Player("pause")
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

    def test_paused_tick_does_not_drop(self):
        paused = self.make_game(Gamemode.MODERN)
        free = self.make_game(Gamemode.MODERN)
        self.assertGreater(cells_until_ground(paused), 1)
        self.assertGreater(cells_until_ground(free), 1)
        self.assertAlmostEqual(float(paused.drop_interval), 1.0, places=5)

        paused.toggle_pause()
        paused_start = paused.live_tetromino.grid_position
        paused_grid = grid_copy(paused)
        elapsed = float(paused.drop_time_elapsed)
        free_start_y = free.live_tetromino.grid_position[1]

        paused.tick(1.0, 20)
        free.tick(1.0, 20)

        self.assertEqual(paused.live_tetromino.grid_position, paused_start)
        self.assertEqual(paused.dead_grid, paused_grid)
        self.assertAlmostEqual(float(paused.drop_time_elapsed), elapsed)
        self.assertTrue(paused.is_playing)
        self.assertTrue(paused.paused)
        self.assertEqual(paused.phase, "paused")
        self.assertEqual(free_start_y - free.live_tetromino.grid_position[1], 1)
        self.assertFalse(free.paused)
        self.assertEqual(free.phase, "playing")

    def test_movement_hold_hard_and_soft_drop_are_ignored_while_paused(self):
        modern = self.make_game(Gamemode.MODERN)
        send = self.command_sender(modern)
        send("PAUSE")
        self.assertTrue(modern.paused)
        start = modern.live_tetromino.grid_position
        piece_type = modern.live_tetromino.type
        next_piece = modern.randomizer.next_piece
        score = modern.score
        well = grid_copy(modern)
        self.assertIsNone(modern.held_piece)
        self.assertGreater(start[0], 0)
        self.assertGreater(cells_until_ground(modern), 1)

        send("MOVE_LEFT")
        send("STORE_PIECE")
        send("HARD_DROP")
        send("MOVE_DOWN")

        self.assertEqual(modern.live_tetromino.grid_position, start)
        self.assertEqual(modern.live_tetromino.type, piece_type)
        self.assertIsNone(modern.held_piece)
        self.assertEqual(modern.randomizer.next_piece, next_piece)
        self.assertEqual(modern.score, score)
        self.assertEqual(modern.dead_grid, well)
        self.assertTrue(modern.is_playing)

        classic = self.make_game(Gamemode.CLASSIC)
        classic_send = self.command_sender(classic)
        classic_start = classic.live_tetromino.grid_position
        classic_interval = float(classic.drop_interval)
        classic_send("PAUSE")
        classic_send("MOVE_DOWN")
        classic.tick(1.0, 20)

        self.assertFalse(classic.is_soft_dropping)
        self.assertAlmostEqual(float(classic.drop_interval), classic_interval)
        self.assertEqual(classic.live_tetromino.grid_position, classic_start)
        self.assertEqual(classic.soft_drop_streak, 0)
        self.assertTrue(classic.is_playing)

    def test_second_pause_resumes_gravity_from_leftover_timer(self):
        game = self.make_game(Gamemode.MODERN)
        send = self.command_sender(game)
        self.assertGreater(cells_until_ground(game), 2)
        interval = float(game.drop_interval)
        game.drop_time_elapsed = interval * 0.4
        start_y = game.live_tetromino.grid_position[1]
        piece = game.live_tetromino

        send("PAUSE")
        game.tick(interval, 20)

        self.assertTrue(game.paused)
        self.assertIs(game.live_tetromino, piece)
        self.assertEqual(game.live_tetromino.grid_position[1], start_y)
        self.assertAlmostEqual(float(game.drop_time_elapsed), interval * 0.4)

        send("PAUSE")

        self.assertFalse(game.paused)
        self.assertEqual(game.phase, "playing")
        self.assertTrue(game.is_playing)
        self.assertAlmostEqual(float(game.drop_time_elapsed), interval * 0.4)

        game.tick(interval * 0.6 + 0.001, 20)

        self.assertIs(game.live_tetromino, piece)
        self.assertEqual(game.live_tetromino.grid_position[1], start_y - 1)
        self.assertTrue(game.is_playing)
        self.assertEqual(game.phase, "playing")

    def test_snapshot_phase_is_paused_then_playing_and_score_stays(self):
        game = self.make_game(Gamemode.MODERN)
        send = self.command_sender(game)
        game.score = 40
        start = game.live_tetromino.grid_position
        player = _Player("phone")
        original_scores = tetris_module.set_player_score_data
        original_players = tetris_module.get_active_players_for_game

        def write_score(player_id, score, level=1, lines=0):
            self.assertEqual(player_id, player.player_id)
            player.game_state["score"] = score
            player.game_state["level"] = level
            player.game_state["lines"] = lines

        tetris_module.set_player_score_data = write_score
        tetris_module.get_active_players_for_game = lambda *args, **kwargs: [player]
        try:
            send("PAUSE")
            state = game.snapshot_state()
            self.assertEqual(state["phase"], "paused")
            self.assertIn("score", state)
            self.assertEqual(state["score"], 40)
            self.assertEqual(player.game_state["phase"], "paused")
            self.assertEqual(player.game_state["score"], 40)

            player.game_state["phase"] = "playing"
            game.tick(1.0, 20)

            self.assertEqual(game.live_tetromino.grid_position, start)
            self.assertEqual(game.snapshot_state()["phase"], "paused")
            self.assertEqual(game.snapshot_state()["score"], 40)
            self.assertEqual(player.game_state["phase"], "paused")
            self.assertEqual(player.game_state["score"], 40)
            self.assertTrue(game.is_playing)

            send("PAUSE")
            resumed = game.snapshot_state()
            self.assertEqual(resumed["phase"], "playing")
            self.assertEqual(resumed["score"], 40)
            self.assertEqual(player.game_state["phase"], "playing")
            self.assertEqual(player.game_state["score"], 40)
        finally:
            tetris_module.set_player_score_data = original_scores
            tetris_module.get_active_players_for_game = original_players

    def test_restart_is_refused_while_paused(self):
        game = self.make_game(Gamemode.CLASSIC)
        piece = game.live_tetromino
        game.score = 15
        game.dead_grid[0][0] = TetrominoType.O_PIECE.value
        game.toggle_pause()

        self.assertTrue(game.is_playing)
        self.assertFalse(game.restart())

        self.assertTrue(game.is_playing)
        self.assertTrue(game.paused)
        self.assertEqual(game.phase, "paused")
        self.assertIs(game.live_tetromino, piece)
        self.assertEqual(game.score, 15)
        self.assertEqual(game.dead_grid[0][0], TetrominoType.O_PIECE.value)
        self.assertEqual(game.snapshot_state()["phase"], "paused")
        self.assertEqual(game.snapshot_state()["score"], 15)

    def test_pause_after_game_over_does_nothing(self):
        game = self.make_game(Gamemode.CLASSIC)
        send = self.command_sender(game)
        game._game_over()
        self.assertFalse(game.is_playing)
        self.assertFalse(game.paused)
        self.assertEqual(game.snapshot_state()["phase"], "gameover")

        send("PAUSE")
        game.tick(1.0, 20)

        self.assertFalse(game.paused)
        self.assertFalse(game.is_playing)
        self.assertEqual(game.phase, "gameover")
        self.assertEqual(game.snapshot_state()["phase"], "gameover")

    def test_pause_freezes_lock_timer_and_line_fade(self):
        classic = self.make_game(Gamemode.CLASSIC)
        classic.cannot_move_down = True
        piece = classic.live_tetromino
        classic_grid = grid_copy(classic)
        classic.toggle_pause()
        classic.tick(1.0, 20)
        self.assertIs(classic.live_tetromino, piece)
        self.assertEqual(classic.dead_grid, classic_grid)
        self.assertTrue(classic.cannot_move_down)
        self.assertTrue(classic.is_playing)

        modern = self.make_game(Gamemode.MODERN)
        modern.cannot_move_down = True
        modern.down_time_elapsed = MODERN_MAX_DOWN_TIME_SECONDS - 0.01
        modern_piece = modern.live_tetromino
        modern.toggle_pause()
        modern.tick(1.0, 20)
        self.assertIs(modern.live_tetromino, modern_piece)
        self.assertAlmostEqual(float(modern.down_time_elapsed), MODERN_MAX_DOWN_TIME_SECONDS - 0.01)
        self.assertTrue(modern.is_playing)

        fading = self.make_game(Gamemode.CLASSIC)
        fading.dead_grid[0] = [TetrominoType.O_PIECE.value for _ in range(GRID_WIDTH)]
        fading.fading_lines = [(0, 255, 0.2)]
        fading._line_clear_active = True
        fading._rows_pending_removal = [0]
        fading.live_tetromino = None
        fading.toggle_pause()
        fading.tick(LINE_FADE_TIME_SECONDS, 60)
        self.assertEqual(fading.fading_lines, [(0, 255, 0.2)])
        self.assertTrue(fading._line_clear_active)
        self.assertEqual(fading.dead_grid[0][0], TetrominoType.O_PIECE.value)
        self.assertIsNone(fading.live_tetromino)
        self.assertTrue(fading.is_playing)
        self.assertEqual(fading.phase, "paused")


if __name__ == "__main__":
    unittest.main()
