"""A phone joins the game already on the wall, or gets a 409-style refusal."""

import ast
import unittest
from pathlib import Path

from game_players import (
    GameBusy,
    get_game_for_player,
    join_game,
    leave_game,
    player_count_for_game,
)
from players import get_registry

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "api_server.py"


def _clear():
    for player_id in list(get_registry()._players):
        leave_game(player_id)


class JoinPolicyTests(unittest.TestCase):
    def tearDown(self):
        _clear()

    def test_joining_the_running_game_adds_a_player(self):
        self.assertTrue(join_game("a", game="pong", side="red"))
        self.assertTrue(join_game("b", game="pong", side="blue"))
        self.assertEqual(player_count_for_game("pong"), 2)
        self.assertEqual(get_game_for_player("a"), "pong")
        self.assertEqual(player_count_for_game("tetris"), 0)

    def test_a_different_game_is_refused_without_dropping_the_roster(self):
        self.assertTrue(join_game("host", game="pong", side="red"))
        with self.assertRaises(GameBusy) as caught:
            join_game("newcomer", game="tetris")
        self.assertIn("Pong", str(caught.exception))
        self.assertEqual(player_count_for_game("pong"), 1)
        self.assertEqual(player_count_for_game("tetris"), 0)
        self.assertEqual(get_game_for_player("host"), "pong")
        self.assertIsNone(get_game_for_player("newcomer"))
        with self.assertRaises(GameBusy):
            join_game("host", game="life")
        self.assertEqual(get_game_for_player("host"), "pong")
        self.assertEqual(player_count_for_game("life"), 0)

    def test_idle_wall_starts_a_game_and_rejoin_after_leave_works(self):
        self.assertTrue(join_game("solo", game="life"))
        leave_game("solo")
        self.assertIsNone(get_game_for_player("solo"))
        self.assertEqual(player_count_for_game("life"), 0)
        self.assertTrue(join_game("solo", game="tetris"))
        self.assertEqual(get_game_for_player("solo"), "tetris")
        self.assertTrue(join_game("solo", game="tetris"))
        self.assertEqual(player_count_for_game("tetris"), 1)

    def test_invaders_is_one_phone_and_blocked_while_another_game_is_up(self):
        from game_players import GAME_LIMITS, player_limit

        self.assertEqual(GAME_LIMITS["invaders"], 1)
        self.assertEqual(player_limit("invaders"), 1)
        self.assertTrue(join_game("solo", game="invaders"))
        self.assertFalse(join_game("second", game="invaders"))
        self.assertEqual(player_count_for_game("invaders"), 1)
        with self.assertRaises(GameBusy) as caught:
            join_game("other", game="pong")
        self.assertIn("Invaders", str(caught.exception))
        self.assertEqual(get_game_for_player("solo"), "invaders")
        self.assertEqual(player_count_for_game("pong"), 0)
        leave_game("solo")
        self.assertEqual(player_count_for_game("invaders"), 0)
        self.assertTrue(join_game("host", game="life"))
        with self.assertRaises(GameBusy):
            join_game("phone", game="invaders")
        self.assertEqual(player_count_for_game("life"), 1)
        self.assertEqual(player_count_for_game("invaders"), 0)

    def test_join_route_returns_409_for_a_busy_wall(self):
        text = API.read_text(encoding="utf-8")
        tree = ast.parse(text)
        fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "game_join")
        segment = ast.get_source_segment(text, fn)
        self.assertIn("GameBusy", segment)
        self.assertIn("409", segment)
        self.assertNotIn("/xled/v1/login", segment)
