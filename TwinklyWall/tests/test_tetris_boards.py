"""Side-by-side Tetris wells. Dummy video; no mmap or Flask."""

import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame

from game_players import (
    get_active_players_for_game,
    join_game,
    leave_game,
    player_count_for_game,
    player_limit,
)
from games.tetris.layout import (
    COMPACT_BOARD_W,
    TETRIS_BOARD_CAP,
    board_stride,
    max_tetris_boards,
    strip_size,
)
from games.tetris.session import TetrisSession
from play_region import PlayRegion, set_settings_path
from players import get_registry, handle_input


def _clear():
    for player_id in list(get_registry()._players):
        leave_game(player_id)


class TetrisLayoutTests(unittest.TestCase):
    def test_full_wall_fits_at_least_four_and_a_small_region_fits_fewer(self):
        full = PlayRegion(0, 0, 90, 50)
        small = PlayRegion(0, 0, 40, 20)
        self.assertGreaterEqual(max_tetris_boards(full), 4)
        self.assertLessEqual(max_tetris_boards(full), TETRIS_BOARD_CAP)
        self.assertLess(max_tetris_boards(small), max_tetris_boards(full))
        self.assertEqual(max_tetris_boards(small), 1)
        stride = board_stride(max_tetris_boards(full), full.w)
        self.assertEqual(stride, COMPACT_BOARD_W)
        width, height = strip_size(4, 90)
        self.assertLessEqual(width, 90)
        self.assertEqual(height, 50)
        self.assertGreater(board_stride(1, 90), COMPACT_BOARD_W)

    def test_player_limit_follows_the_region(self):
        self.assertEqual(player_limit("tetris"), max_tetris_boards(PlayRegion(0, 0, 90, 50)))
        self.assertGreaterEqual(player_limit("tetris"), 4)
        self.assertEqual(player_limit("pong"), 4)


class TetrisSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        pygame.display.set_mode((1, 1))

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def tearDown(self):
        _clear()
        set_settings_path(None)

    def _session(self):
        session = TetrisSession(True, 1)
        session.sync()
        return session

    def test_join_adds_a_board_up_to_the_max_without_resetting(self):
        limit = player_limit("tetris")
        self.assertGreaterEqual(limit, 4)
        ids = []
        for index in range(limit):
            player_id = f"board-{index}"
            ids.append(player_id)
            self.assertTrue(join_game(player_id, game="tetris"))
        session = self._session()
        self.assertEqual(len(session.boards), limit)
        first = session.boards[ids[0]]
        first.score = 40
        first.dead_grid[0][0] = 5
        piece = first.live_tetromino
        self.assertFalse(join_game("overflow", game="tetris"))
        self.assertEqual(player_count_for_game("tetris"), limit)
        session.sync()
        self.assertIs(session.boards[ids[0]], first)
        self.assertEqual(first.score, 40)
        self.assertEqual(first.dead_grid[0][0], 5)
        self.assertIs(first.live_tetromino, piece)
        self.assertNotIn("overflow", session.boards)

    def test_leave_reflows_without_resetting_the_others(self):
        self.assertTrue(join_game("a", game="tetris"))
        self.assertTrue(join_game("b", game="tetris"))
        self.assertTrue(join_game("c", game="tetris"))
        session = self._session()
        kept = session.boards["a"]
        other = session.boards["c"]
        kept.score = 17
        other.score = 9
        kept.dead_grid[2][3] = 4
        piece = kept.live_tetromino
        leave_game("b")
        session.sync()
        self.assertEqual(list(session.order), ["a", "c"])
        self.assertIs(session.boards["a"], kept)
        self.assertIs(session.boards["c"], other)
        self.assertEqual(kept.score, 17)
        self.assertEqual(other.score, 9)
        self.assertEqual(kept.dead_grid[2][3], 4)
        self.assertIs(kept.live_tetromino, piece)
        self.assertEqual(kept.board_index, 0)
        self.assertEqual(other.board_index, 1)
        self.assertEqual(kept.board_count, 2)
        state = get_active_players_for_game("tetris")
        by_id = {player.player_id: player.game_state for player in state}
        self.assertEqual(by_id["a"]["board_index"], 0)
        self.assertEqual(by_id["a"]["score"], 17)
        self.assertEqual(by_id["c"]["board_index"], 1)
        self.assertEqual(by_id["a"]["phase"], "playing")

    def test_input_and_restart_stay_on_the_owners_board(self):
        self.assertTrue(join_game("a", game="tetris"))
        self.assertTrue(join_game("b", game="tetris"))
        session = self._session()
        session.pump()
        before_a = session.boards["a"].live_tetromino.grid_position
        before_b = session.boards["b"].live_tetromino.grid_position[0]
        handle_input("b", {"cmd": "MOVE_LEFT"})
        session.pump()
        self.assertEqual(session.boards["a"].live_tetromino.grid_position, before_a)
        self.assertEqual(session.boards["b"].live_tetromino.grid_position[0], before_b - 1)
        session.boards["a"].score = 8
        session.boards["b"].is_playing = False
        self.assertTrue(session.boards["b"].restart())
        self.assertEqual(session.boards["a"].score, 8)
        self.assertFalse(session.boards["a"].restart())
        self.assertEqual(session.boards["a"].score, 8)

    def test_small_region_rejects_a_second_board(self):
        import tempfile
        from pathlib import Path

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        set_settings_path(Path(tmp.name) / "play_region.json")
        from play_region import apply_update

        apply_update({"x": 0, "y": 0, "w": 40, "h": 20})
        self.assertEqual(max_tetris_boards(PlayRegion(0, 0, 40, 20)), 1)
        self.assertEqual(player_limit("tetris"), 1)
        self.assertTrue(join_game("only", game="tetris"))
        self.assertFalse(join_game("extra", game="tetris"))
        self.assertEqual(player_count_for_game("tetris"), 1)
