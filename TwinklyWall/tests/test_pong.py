"""Pong rules. No pygame, mmap, or Flask."""

import ast
import time
import unittest
from pathlib import Path

from game_players import (
    cleanup_idle_players,
    describe_public_game_state,
    get_active_players_for_game,
    get_assignment_note,
    get_game_for_player,
    get_game_manager,
    get_player_index,
    get_player_side,
    join_game,
    leave_game,
)
from games.pong.pong import PongGame
from players import get_registry, handle_input

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "api_server.py"


class PongTests(unittest.TestCase):
    def test_finger_maps_onto_paddle_travel(self):
        game = PongGame()
        game.set_paddle(0, 0)
        self.assertEqual(game.left_target, game.travel(0)[0])
        game.set_paddle(0, 1)
        self.assertEqual(game.left_target, game.travel(0)[1])
        self.assertLess(game.left_target, game.lane_h)
        game.set_paddle(2, 0.5)
        top, bottom = game.travel(2)
        self.assertAlmostEqual(game.right_target, (top + bottom) / 2.0)
        game.set_paddle(1, 0)
        self.assertEqual(game.paddle_target[1], game.travel(1)[0])
        self.assertGreaterEqual(game.paddle_target[1], game.lane_h)
        game.set_paddle(0, 4)
        self.assertEqual(game.left_target, game.travel(0)[1])
        game.set_paddle(0, "nope")
        self.assertEqual(game.left_target, game.travel(0)[1])

    def test_paddle_eases_toward_the_finger(self):
        game = PongGame()
        start = game.left_y
        game.set_paddle(0, 1)
        game.tick(1 / 30, human_players=1)
        self.assertGreater(game.left_y, start)
        self.assertLess(game.left_y, game.left_target)

    def test_ai_cannot_cross_the_wall_in_one_reaction(self):
        game = PongGame()
        # Blue-bottom starts at the top of its lane. The ball is in that lane.
        game.paddle_y[3] = game.lane_origin(3)
        game.ball_x = game.width * 0.8
        game.ball_y = game.height - game.ball_size
        game.ball_vx = 30
        game.ball_vy = 0
        game._ai_wait[3] = 0
        game._ai_error[3] = 0
        game.tick(0.05, human_players=1)
        self.assertGreater(game.paddle_y[3], game.lane_origin(3))
        self.assertLess(game.paddle_y[3], game.lane_origin(3) + game.ai_max_speed * 0.05 + 0.2)
        self.assertLess(game.paddle_y[3], game.lane_origin(3) + game.paddle_h)

    def test_second_phone_replaces_the_ai(self):
        game = PongGame()
        game.paddle_y[2] = game.travel(2)[0]
        game.ball_y = 0
        game.ball_vx = 30
        game.set_paddle(2, 1)
        for _ in range(50):
            game.tick(0.05, human_players=2)
        self.assertAlmostEqual(game.paddle_y[2], game.paddle_target[2], delta=1.0)

    def test_ball_bounces_off_the_ceiling(self):
        game = PongGame()
        game.ball_x = game.width / 2
        game.ball_y = 0
        game.ball_vx = 10
        game.ball_vy = -40
        game.tick(0.05, human_players=1)
        self.assertGreaterEqual(game.ball_y, 0)
        self.assertGreater(game.ball_vy, 0)

    def test_ball_bounces_off_the_left_paddle(self):
        game = PongGame()
        top, _bottom = game.travel(0)
        game.paddle_y[0] = top
        game.paddle_target[0] = top
        game.ball_x = game.left_x + game.paddle_w
        game.ball_y = top + 1
        game.ball_vx = -80
        game.ball_vy = 0
        game.tick(0.02, slot_human=[True, True, True, True])
        self.assertGreater(game.ball_vx, 0)
        self.assertEqual(game.score_left, 0)
        self.assertEqual(game.score_right, 0)

    def test_both_lanes_on_a_side_reflect_the_ball(self):
        game = PongGame()
        humans = [True, True, True, True]
        for slot, x_at in ((1, game.left_x), (3, game.right_x)):
            top, _bottom = game.travel(slot)
            game.paddle_y[slot] = top
            game.paddle_target[slot] = top
            if slot < 2:
                game.ball_x = x_at + game.paddle_w
                game.ball_vx = -80
            else:
                game.ball_x = x_at - game.ball_size
                game.ball_vx = 80
            game.ball_y = top + 1
            game.ball_vy = 0
            game.score_red = 0
            game.score_blue = 0
            game.tick(0.02, slot_human=humans)
            if slot < 2:
                self.assertGreater(game.ball_vx, 0)
            else:
                self.assertLess(game.ball_vx, 0)
            self.assertEqual(game.score_red, 0)
            self.assertEqual(game.score_blue, 0)

    def test_missing_the_right_side_scores_for_the_left(self):
        game = PongGame()
        game.score_left = 0
        game.ball_x = game.width + 2
        game.ball_y = 10
        game.ball_vx = 40
        game.ball_vy = 0
        game.tick(0.02, human_players=2)
        self.assertEqual(game.score_left, 1)
        self.assertGreater(game.ball_x, 0)
        self.assertLess(game.ball_x, game.width)

    def test_publish_marks_ai_or_human(self):
        game = PongGame()
        game.score_left = 3
        game.score_right = 1

        class Player:
            def __init__(self):
                self.game_state = {}

        one = Player()
        game.publish([one])
        self.assertEqual(one.game_state["opponent"], "ai")
        self.assertEqual(one.game_state["score_left"], 3)
        self.assertEqual(one.game_state["score_red"], 3)
        self.assertEqual(one.game_state["score_blue"], 1)
        self.assertEqual(one.game_state["player_index"], 0)
        self.assertEqual(one.game_state["side"], "red")
        self.assertEqual(one.game_state["team"], "red")
        self.assertEqual(one.game_state["paddle"], "top")
        self.assertEqual(one.game_state["phase"], "playing")
        self.assertEqual(one.game_state["your_score"], 3)
        self.assertEqual(one.game_state["their_score"], 1)


def _clear_players():
    for player_id in list(get_registry()._players):
        leave_game(player_id)


class PongSideTests(unittest.TestCase):
    def tearDown(self):
        _clear_players()

    def test_first_phone_is_red_top_and_blue_request_is_blue(self):
        self.assertTrue(join_game("a", game="pong"))
        self.assertTrue(join_game("b", game="pong", side="blue"))
        self.assertEqual(get_player_index("a"), 0)
        self.assertEqual(get_player_side("a"), "red")
        self.assertEqual(get_player_index("b"), 2)
        self.assertEqual(get_player_side("b"), "blue")
        self.assertIsNone(get_assignment_note("b"))

    def test_preferred_team_fills_that_side_then_switches(self):
        self.assertTrue(join_game("a", game="pong", side="right"))
        self.assertEqual(get_player_index("a"), 2)
        self.assertEqual(get_player_side("a"), "blue")
        self.assertTrue(join_game("b", game="pong", preferred_index=2))
        self.assertEqual(get_player_index("b"), 3)
        self.assertEqual(get_player_side("b"), "blue")
        note = get_assignment_note("b")
        self.assertIsNotNone(note)
        self.assertIn("taken", note.lower())
        self.assertIn("blue", note.lower())
        self.assertTrue(join_game("c", game="pong", side="blue"))
        self.assertEqual(get_player_side("c"), "red")
        switched = get_assignment_note("c")
        self.assertIsNotNone(switched)
        self.assertIn("full", switched.lower())
        self.assertIn("red", switched.lower())

    def test_unknown_side_is_an_error_and_does_not_join(self):
        with self.assertRaises(ValueError):
            join_game("z", game="pong", side="middle")
        self.assertIsNone(get_game_for_player("z"))

    def test_leave_rejoin_and_timeout_keep_the_other_paddle(self):
        self.assertTrue(join_game("left", game="pong"))
        self.assertTrue(join_game("right", game="pong", side="blue"))
        leave_game("left")
        self.assertEqual(get_player_index("right"), 2)
        self.assertEqual(get_player_side("right"), "blue")
        self.assertTrue(join_game("new", game="pong"))
        self.assertEqual(get_player_index("new"), 0)
        self.assertEqual(get_player_side("new"), "red")
        self.assertNotEqual(get_player_index("new"), get_player_index("right"))

        leave_game("new")
        get_game_manager()._last_heartbeat["right"] = time.time() - 60
        cleanup_idle_players()
        status, body = describe_public_game_state("right", "pong")
        self.assertEqual(status, 409)
        self.assertEqual(body["phase"], "left")
        self.assertTrue(join_game("right", game="pong", side="right"))
        self.assertEqual(get_player_index("right"), 2)
        self.assertEqual(get_player_side("right"), "blue")

    def test_state_after_leave_stays_left(self):
        self.assertTrue(join_game("solo", game="pong"))
        status, body = describe_public_game_state("solo", "pong")
        self.assertEqual(status, 200)
        self.assertEqual(body["phase"], "playing")
        self.assertEqual(body["side"], "red")
        self.assertEqual(body["team"], "red")
        self.assertEqual(body["paddle"], "top")
        self.assertEqual(body["player_index"], 0)
        leave_game("solo")
        status, body = describe_public_game_state("solo", "pong")
        self.assertEqual(status, 409)
        self.assertEqual(body["phase"], "left")
        self.assertNotIn(body["phase"], ("playing", "paused", "gameover"))

    def test_full_game_does_not_steal_a_slot(self):
        self.assertTrue(join_game("a", game="pong", side="red"))
        self.assertTrue(join_game("b", game="pong", side="red"))
        self.assertTrue(join_game("c", game="pong", side="blue"))
        self.assertTrue(join_game("d", game="pong", side="blue"))
        self.assertEqual(get_player_index("a"), 0)
        self.assertEqual(get_player_index("b"), 1)
        self.assertEqual(get_player_index("c"), 2)
        self.assertEqual(get_player_index("d"), 3)
        self.assertFalse(join_game("e", game="pong", side="left"))
        self.assertIsNone(get_game_for_player("e"))
        self.assertEqual(get_player_index("a"), 0)
        self.assertEqual(get_player_index("d"), 3)

    def test_scores_publish_to_both_phones_from_their_slots(self):
        self.assertTrue(join_game("left", game="pong"))
        self.assertTrue(join_game("right", game="pong", side="blue"))
        game = PongGame()
        game.score_left = 4
        game.score_right = 7
        roster = get_active_players_for_game("pong")
        game.publish(roster)
        by_side = {player.game_state["team"]: player for player in roster}
        self.assertEqual(by_side["red"].game_state["score_left"], 4)
        self.assertEqual(by_side["red"].game_state["score_red"], 4)
        self.assertEqual(by_side["blue"].game_state["score_blue"], 7)
        self.assertEqual(by_side["blue"].game_state["score_right"], 7)
        self.assertEqual(by_side["red"].game_state["your_score"], 4)
        self.assertEqual(by_side["red"].game_state["their_score"], 7)
        self.assertEqual(by_side["blue"].game_state["your_score"], 7)
        self.assertEqual(by_side["blue"].game_state["their_score"], 4)
        self.assertEqual(by_side["red"].game_state["opponent"], "human")
        self.assertEqual(by_side["blue"].game_state["player_index"], 2)
        self.assertEqual(by_side["blue"].game_state["paddle"], "top")
        status, body = describe_public_game_state("right", "pong")
        self.assertEqual(status, 200)
        self.assertEqual(body["side"], "blue")
        self.assertEqual(body["team"], "blue")
        self.assertEqual(body["score_left"], 4)
        self.assertEqual(body["score_red"], 4)
        self.assertEqual(body["your_score"], 7)

    def test_leftover_index_does_not_steal_the_other_paddle(self):
        self.assertTrue(join_game("left", game="pong"))
        self.assertTrue(join_game("right", game="pong", side="blue"))
        game = PongGame()
        game.pump()
        leave_game("left")
        game.pump()
        self.assertFalse(game.left_human)
        self.assertTrue(game.slot_human[2])
        self.assertFalse(game.slot_human[3])
        handle_input("right", {"cmd": "PADDLE", "position": 0.0, "player_index": 0})
        game.pump()
        self.assertEqual(game.paddle_target[2], game.travel(2)[0])
        self.assertAlmostEqual(game.paddle_target[0], game.lane_center(0))

    def test_ai_covers_an_empty_slot_and_hands_it_over(self):
        self.assertTrue(join_game("left", game="pong"))
        game = PongGame()
        game.score_red = 5
        game.score_blue = 2
        game.pump()
        self.assertTrue(game.slot_human[0])
        self.assertFalse(game.slot_human[1])
        self.assertFalse(game.slot_human[2])
        self.assertFalse(game.slot_human[3])
        game.paddle_y[3] = game.lane_origin(3)
        game.ball_x = game.width * 0.8
        game.ball_y = game.height - game.ball_size
        game.ball_vx = 30
        game.ball_vy = 0
        game._ai_wait[3] = 0
        game._ai_error[3] = 0
        game.tick(0.05)
        self.assertGreater(game.paddle_y[3], game.lane_origin(3))
        self.assertEqual(game.score_red, 5)
        self.assertEqual(game.score_blue, 2)

        self.assertTrue(join_game("right", game="pong", side="blue"))
        handle_input("right", {"cmd": "PADDLE", "position": 1})
        game.pump()
        self.assertTrue(game.slot_human[2])
        self.assertFalse(game.slot_human[3])
        self.assertEqual(game.score_red, 5)
        self.assertEqual(game.score_blue, 2)
        game.ball_vx = 0
        game.ball_vy = 0
        game.ball_x = game.width / 2
        game.ball_y = game.height / 2
        for _ in range(40):
            game.tick(0.05)
        self.assertAlmostEqual(game.paddle_y[2], game.paddle_target[2], delta=1.5)
        self.assertEqual(game.score_red, 5)
        self.assertEqual(game.score_blue, 2)

        leave_game("right")
        game.pump()
        self.assertFalse(game.slot_human[2])
        self.assertTrue(game.slot_human[0])
        self.assertEqual(game.score_red, 5)
        game.paddle_y[1] = game.lane_origin(1)
        game.ball_x = 8
        game.ball_y = game.travel(1)[1]
        game.ball_vx = -30
        game.ball_vy = 0
        game._ai_wait[1] = 0
        game._ai_error[1] = 0
        start = game.paddle_y[1]
        game.tick(0.05)
        self.assertGreater(game.paddle_y[1], start)
        self.assertEqual(game.score_red, 5)
        self.assertEqual(game.score_blue, 2)

        handle_input("left", {"cmd": "PADDLE", "position": 0})
        self.assertTrue(join_game("back", game="pong", side="red"))
        self.assertEqual(get_player_index("back"), 1)
        handle_input("back", {"cmd": "PADDLE", "position": 1, "player_index": 0})
        game.pump()
        self.assertTrue(game.slot_human[1])
        self.assertEqual(get_player_index("left"), 0)
        game.ball_vx = 0
        game.ball_vy = 0
        for _ in range(40):
            game.tick(0.05)
        self.assertAlmostEqual(game.paddle_y[1], game.paddle_target[1], delta=1.5)
        self.assertEqual(game.score_red, 5)

    def test_join_route_uses_the_stored_slot(self):
        text = API.read_text(encoding="utf-8")
        tree = ast.parse(text)
        fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "game_join")
        segment = ast.get_source_segment(text, fn)
        self.assertNotIn("len(players) - 1", segment)
        self.assertIn("get_player_index", segment)
        self.assertNotIn("/xled/v1/login", segment)
