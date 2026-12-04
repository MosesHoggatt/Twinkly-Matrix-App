"""GET /api/game/state after leave is not a live phase."""

import ast
import unittest
from pathlib import Path

from game_players import (
    GameBusy,
    describe_public_game_state,
    get_game_for_player,
    join_game,
    leave_game,
    player_count_for_game,
)
from players import get_registry

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "api_server.py"


class GameStateLeaveTests(unittest.TestCase):
    def tearDown(self):
        for player_id in list(get_registry()._players):
            leave_game(player_id)

    def test_joined_player_with_empty_scoreboard_is_playing(self):
        self.assertTrue(join_game("state-live", game="tetris"))
        status, body = describe_public_game_state("state-live", "tetris")
        self.assertEqual(status, 200)
        self.assertEqual(body["phase"], "playing")
        self.assertEqual(body["score"], 0)

    def test_paused_and_gameover_pass_through(self):
        self.assertTrue(join_game("state-phase", game="tetris"))
        get_registry()._players["state-phase"].game_state["phase"] = "paused"
        status, body = describe_public_game_state("state-phase", "tetris")
        self.assertEqual(status, 200)
        self.assertEqual(body["phase"], "paused")

        get_registry()._players["state-phase"].game_state["phase"] = "gameover"
        status, body = describe_public_game_state("state-phase", "tetris")
        self.assertEqual(status, 200)
        self.assertEqual(body["phase"], "gameover")

    def test_leave_is_not_a_live_phase(self):
        self.assertTrue(join_game("state-left", game="tetris", gamemode_selection=1))
        leave_game("state-left")
        self.assertIsNone(get_game_for_player("state-left"))
        status, body = describe_public_game_state("state-left", "tetris")
        self.assertEqual(status, 409)
        self.assertEqual(body["phase"], "left")
        self.assertNotIn(body["phase"], ("playing", "paused", "gameover"))
        self.assertIn("error", body)

    def test_unknown_player_is_not_playing(self):
        status, body = describe_public_game_state("never-joined", "pong")
        self.assertEqual(status, 409)
        self.assertEqual(body["phase"], "left")

    def test_joining_another_game_does_not_drop_the_current_one(self):
        self.assertTrue(join_game("mover", game="tetris"))
        with self.assertRaises(GameBusy) as caught:
            join_game("mover", game="pong")
        self.assertIn("Tetris", str(caught.exception))
        self.assertEqual(player_count_for_game("tetris"), 1)
        self.assertEqual(get_game_for_player("mover"), "tetris")
        self.assertEqual(player_count_for_game("pong"), 0)

    def test_route_uses_the_absent_player_helper(self):
        tree = ast.parse(API.read_text(encoding="utf-8"))
        fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "game_state")
        text = ast.get_source_segment(API.read_text(encoding="utf-8"), fn)
        names = []
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                names.append(node.func.id)
        self.assertIn("describe_public_game_state", names)
        self.assertNotIn("player_data = {}", text)
