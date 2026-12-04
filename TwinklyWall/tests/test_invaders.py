"""Space Invaders rules. No Flask, mmap, or pygame."""

import json
import os
import tempfile
import unittest

from game_players import (
    describe_public_game_state,
    join_game,
    leave_game,
)
from games.invaders.invaders import (
    BOMBS,
    CANNON_Y,
    EXTRA_LIFE_AT,
    GREEN,
    HEIGHT,
    RED,
    SHOT_SPEED,
    STEP_X,
    STEP_Y,
    UFO_SCORES,
    WHITE,
    WIDTH,
    InvadersGame,
    Shot,
)


class InvadersTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "invaders_hiscore.json")

    def tearDown(self):
        leave_game("pilot")
        self.tmp.cleanup()

    def game(self):
        return InvadersGame(hiscore_path=self.path)

    def _keep(self, game, count):
        for inv in game.invaders:
            inv.alive = True
        for inv in game.invaders[count:]:
            inv.alive = False

    def test_formation_marches_and_steps_down_at_the_living_edge(self):
        game = self.game()
        self.assertEqual(len(game.invaders), 55)
        self.assertEqual(len({BOMBS[i][0] for i in range(3)}), 3)
        top = game.invaders[0]
        x, y = game.pos(top)
        self.assertEqual(game.color_at(x + 1, y), WHITE)
        bunker = next(iter(game.bunkers[0].pixels))
        self.assertEqual(game.color_at(*bunker), GREEN)
        self.assertEqual(game.color_at(0, HEIGHT - 1), GREEN)

        start_x = game.origin_x
        game.march()
        self.assertEqual(game.origin_x, start_x + STEP_X)
        self.assertEqual(game.direction, 1)
        self.assertEqual(game.frame, 1)
        game.march()
        self.assertEqual(game.frame, 0)

        _left, right = game.living_bounds()
        game.origin_x += (WIDTH - STEP_X) - right
        parked_x = game.origin_x
        parked_y = game.origin_y
        game.march()
        self.assertEqual(game.direction, -1)
        self.assertEqual(game.origin_y, parked_y + STEP_Y)
        self.assertEqual(game.origin_x, parked_x)

        game.direction = 1
        game.origin_y = parked_y
        for inv in game.invaders:
            if inv.col == 10:
                inv.alive = False
        _left, right = game.living_bounds()
        self.assertLess(right + STEP_X, WIDTH)
        game.march()
        self.assertEqual(game.direction, 1)
        self.assertEqual(game.origin_y, parked_y)
        self.assertEqual(game.origin_x, parked_x + STEP_X)

        game.direction = -1
        left, _right = game.living_bounds()
        game.origin_x -= left
        y_before = game.origin_y
        game.march()
        self.assertEqual(game.direction, 1)
        self.assertEqual(game.origin_y, y_before + STEP_Y)
        game.tick(0.02)
        game.tick(0)

    def test_speed_increases_as_invaders_die(self):
        game = self.game()
        intervals = []
        for count in (55, 40, 20, 5, 1):
            self._keep(game, count)
            self.assertEqual(game.alive_count(), count)
            intervals.append(game.march_interval())
        for earlier, later in zip(intervals, intervals[1:]):
            self.assertLess(later, earlier)

    def test_only_one_player_shot(self):
        game = self.game()
        self.assertTrue(game.fire())
        shot = game.player_shot
        self.assertIsNotNone(shot)
        self.assertFalse(game.fire())
        self.assertIs(game.player_shot, shot)

    def test_invader_scores_and_shot_slot_frees(self):
        game = self.game()
        points = {inv.row: inv.points for inv in game.invaders}
        self.assertEqual(points, {0: 30, 1: 20, 2: 20, 3: 10, 4: 10})
        top = game.invaders[0]
        x, y = game.pos(top)
        game.player_shot = Shot(x + 2, y + 1, -SHOT_SPEED)
        self.assertTrue(game.resolve_player_shot())
        self.assertFalse(top.alive)
        self.assertEqual(game.score, 30)
        self.assertIsNone(game.player_shot)
        self.assertTrue(game.fire())

    def test_bunker_erodes_and_shot_is_spent(self):
        game = self.game()
        bunker = game.bunkers[0]
        pixel = sorted(bunker.pixels)[len(bunker.pixels) // 2]
        before = len(bunker.pixels)
        others = sum(len(item.pixels) for item in game.bunkers[1:])
        game.player_shot = Shot(pixel[0], pixel[1], -SHOT_SPEED)
        self.assertTrue(game.resolve_player_shot())
        self.assertNotIn(pixel, bunker.pixels)
        self.assertLess(len(bunker.pixels), before)
        self.assertEqual(sum(len(item.pixels) for item in game.bunkers[1:]), others)
        self.assertIsNone(game.player_shot)
        self.assertTrue(game.fire())

    def test_ufo_awards_classic_bonus(self):
        game = self.game()
        game.spawn_ufo(x=40, direction=1)
        self.assertEqual(game.color_at(42, 0), RED)
        game.shots_fired = 8
        self.assertEqual(game.ufo_points(), UFO_SCORES[8])
        self.assertEqual(game.ufo_points(), 300)
        game.player_shot = Shot(42, 0, -SHOT_SPEED)
        self.assertTrue(game.resolve_player_shot())
        self.assertEqual(game.score, 300)
        self.assertIsNone(game.ufo)
        self.assertIsNone(game.player_shot)
        self.assertEqual(game.lives, 3)

    def test_game_over_on_lives_or_cannon_row(self):
        earned = self.game()
        earned.add_score(EXTRA_LIFE_AT - 1)
        self.assertEqual(earned.lives, 3)
        earned.add_score(1)
        self.assertEqual(earned.lives, 4)
        earned.add_score(EXTRA_LIFE_AT)
        self.assertEqual(earned.lives, 4)

        game = self.game()
        self.assertFalse(game.restart())
        self.assertTrue(game.hit_player())
        self.assertEqual(game.lives, 2)
        self.assertEqual(game.phase, "playing")
        self.assertFalse(game.fire())
        game.lives = 1
        game.respawn_timer = 0
        self.assertTrue(game.hit_player())
        self.assertEqual(game.lives, 0)
        self.assertEqual(game.phase, "gameover")
        self.assertFalse(game.fire())
        self.assertTrue(game.restart())
        self.assertEqual(game.phase, "playing")
        self.assertEqual(game.lives, 3)
        self.assertEqual(game.score, 0)
        self.assertFalse(game.restart())

        landed = self.game()
        self.assertLess(landed.lowest_bottom(), CANNON_Y)
        self.assertFalse(landed.check_invasion())
        landed.origin_y += CANNON_Y - landed.lowest_bottom()
        self.assertGreaterEqual(landed.lowest_bottom(), CANNON_Y)
        bottom_row = max(inv.row for inv in landed.invaders if inv.alive)
        for inv in landed.invaders:
            if inv.row == bottom_row:
                inv.alive = False
        self.assertLess(landed.lowest_bottom(), CANNON_Y)
        self.assertFalse(landed.check_invasion())
        self.assertEqual(landed.phase, "playing")
        landed.origin_y += CANNON_Y - landed.lowest_bottom()
        self.assertTrue(landed.check_invasion())
        self.assertEqual(landed.phase, "gameover")

    def test_wave_clear_starts_lower_and_faster(self):
        game = self.game()
        fresh = self.game()
        slow = fresh.march_interval()
        origin = game.origin_y
        bunkers = sum(len(item.pixels) for item in game.bunkers)
        for inv in game.invaders:
            inv.alive = False
        self.assertTrue(game.note_cleared())
        self.assertEqual(game.wave, 2)
        self.assertGreater(game.origin_y, origin)
        self.assertEqual(game.alive_count(), 55)
        self.assertLess(game.march_interval(), slow)
        self.assertEqual(sum(len(item.pixels) for item in game.bunkers), bunkers)
        self.assertFalse(game.note_cleared())

    def test_hiscore_persists(self):
        game = self.game()
        self.assertEqual(game.hi_score, 0)
        game.add_score(400)
        self.assertEqual(game.hi_score, 400)
        with open(self.path, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["hi_score"], 400)
        again = InvadersGame(hiscore_path=self.path)
        self.assertEqual(again.hi_score, 400)
        again.add_score(100)
        self.assertEqual(again.score, 100)
        self.assertEqual(again.hi_score, 400)
        again.lives = 1
        again.respawn_timer = 0
        again.hit_player()
        self.assertTrue(again.restart())
        self.assertEqual(again.score, 0)
        self.assertEqual(again.hi_score, 400)
        loaded = InvadersGame(hiscore_path=self.path)
        self.assertEqual(loaded.hi_score, 400)

    def test_phone_state_includes_score_lives_wave_and_restart(self):
        game = self.game()
        self.assertTrue(join_game("pilot", game="invaders"))
        game.add_score(40)
        game.pump()
        status, body = describe_public_game_state("pilot", "invaders")
        self.assertEqual(status, 200)
        self.assertEqual(body["phase"], "playing")
        self.assertEqual(body["score"], 40)
        self.assertEqual(body["hi_score"], 40)
        self.assertEqual(body["lives"], 3)
        self.assertEqual(body["wave"], 1)
        game.phase = "gameover"
        game.pump()
        _status, body = describe_public_game_state("pilot", "invaders")
        self.assertEqual(body["phase"], "gameover")
        self.assertFalse(game.handle_command({"cmd": "LEFT"}))
        self.assertTrue(game.handle_command({"cmd": "RESTART"}))
        self.assertEqual(game.phase, "playing")
        self.assertEqual(game.score, 0)
        self.assertEqual(game.hi_score, 40)
