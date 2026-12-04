"""Up to four phones, red versus blue, with AI on every empty paddle.

Slots stay put: 0 red-top, 1 red-bottom, 2 blue-top, 3 blue-bottom.
Each side is split into a top and bottom lane. A paddle stays in its lane.
Either teammate's paddle sends the ball back. A miss on a side scores for
the other team. Finger position is 0..1 along that paddle's own lane.
"""

from __future__ import annotations

import math
import random

from game_players import get_active_players_for_game, index_for_player
from players import next_input, set_input_handler

GAME_NAME = "pong"
SLOT_COUNT = 4

RED = (230, 48, 58)
BLUE = (48, 110, 240)
RED_DIM = (80, 16, 22)
BLUE_DIM = (16, 22, 80)

_DIGITS = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "010", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
}


def team_of(slot) -> str:
    return "red" if int(slot) < 2 else "blue"


def lane_of(slot) -> str:
    return "top" if int(slot) % 2 == 0 else "bottom"


class PongGame:
    def __init__(self, width=90, height=50):
        self.width = int(width)
        self.height = int(height)
        self.paddle_w = 2
        self.lane_h = self.height / 2.0
        self.paddle_h = max(8, int(self.lane_h * 0.5))
        self.ball_size = 2
        self.left_x = 2
        self.right_x = self.width - 2 - self.paddle_w
        self.paddle_y = [self.lane_center(slot) for slot in range(SLOT_COUNT)]
        self.paddle_target = list(self.paddle_y)
        self.slot_human = [False, False, False, False]
        self.score_red = 0
        self.score_blue = 0
        self.human_players = 0
        self.player_paddle_rate = 16.0
        self.ai_max_speed = 18.0
        self._ai_wait = [0.0, 0.0, 0.0, 0.0]
        self._ai_aim = list(self.paddle_y)
        self._ai_error = [0.0, 0.0, 0.0, 0.0]
        self._roster_ids = ()
        self.ball_x = 0.0
        self.ball_y = 0.0
        self.ball_vx = 28.0
        self.ball_vy = 8.0
        self._serve(random.choice((-1, 1)))

    def lane_origin(self, slot) -> float:
        return 0.0 if int(slot) % 2 == 0 else self.lane_h

    def travel(self, slot):
        """Top and bottom y the paddle may sit at, inside its half."""
        origin = self.lane_origin(slot)
        limit = origin + self.lane_h - self.paddle_h
        if limit < origin:
            limit = origin
        return origin, limit

    def lane_center(self, slot) -> float:
        top, bottom = self.travel(slot)
        return (top + bottom) / 2.0

    @property
    def score_left(self) -> int:
        return self.score_red

    @score_left.setter
    def score_left(self, value) -> None:
        self.score_red = int(value)

    @property
    def score_right(self) -> int:
        return self.score_blue

    @score_right.setter
    def score_right(self, value) -> None:
        self.score_blue = int(value)

    @property
    def left_y(self) -> float:
        return self.paddle_y[0]

    @left_y.setter
    def left_y(self, value) -> None:
        self.paddle_y[0] = float(value)

    @property
    def right_y(self) -> float:
        return self.paddle_y[2]

    @right_y.setter
    def right_y(self, value) -> None:
        self.paddle_y[2] = float(value)

    @property
    def left_target(self) -> float:
        return self.paddle_target[0]

    @left_target.setter
    def left_target(self, value) -> None:
        self.paddle_target[0] = float(value)

    @property
    def right_target(self) -> float:
        return self.paddle_target[2]

    @right_target.setter
    def right_target(self, value) -> None:
        self.paddle_target[2] = float(value)

    @property
    def left_human(self) -> bool:
        return bool(self.slot_human[0] or self.slot_human[1])

    @property
    def right_human(self) -> bool:
        return bool(self.slot_human[2] or self.slot_human[3])

    def set_paddle(self, player_index, position) -> None:
        """Map a finger (0 top of the lane, 1 bottom) onto one paddle."""
        try:
            slot = int(player_index)
        except (TypeError, ValueError):
            return
        if slot < 0 or slot >= SLOT_COUNT:
            return
        try:
            pos = float(position)
        except (TypeError, ValueError):
            return
        if pos < 0.0:
            pos = 0.0
        elif pos > 1.0:
            pos = 1.0
        top, bottom = self.travel(slot)
        self.paddle_target[slot] = top + pos * (bottom - top)

    def tick(self, dt, human_players=None, left_human=None, right_human=None, slot_human=None) -> None:
        """Advance physics.

        human_players keeps the older call shape: 1 is red-top versus AI,
        2 adds blue-top. left_human / right_human cover both lanes of a side.
        slot_human is the four flags directly. Omitted flags leave the
        current humans in place, so a pump() handover survives the next tick.
        """
        self._apply_humans(human_players, left_human, right_human, slot_human)
        if dt <= 0:
            return
        if dt > 0.05:
            steps = int(dt / 0.01)
            if steps < 1:
                steps = 1
            step = dt / steps
            for _ in range(steps):
                self._tick_once(step)
            return
        self._tick_once(dt)

    def _apply_humans(self, human_players, left_human, right_human, slot_human) -> None:
        if slot_human is not None:
            self.slot_human = [bool(slot_human[index]) for index in range(SLOT_COUNT)]
        elif left_human is not None or right_human is not None:
            if left_human is not None:
                self.slot_human[0] = bool(left_human)
                self.slot_human[1] = bool(left_human)
            if right_human is not None:
                self.slot_human[2] = bool(right_human)
                self.slot_human[3] = bool(right_human)
        elif human_players is not None:
            count = int(human_players)
            self.slot_human = [
                count >= 1,
                count >= 3,
                count >= 2,
                count >= 4,
            ]
        self.human_players = sum(1 for human in self.slot_human if human)

    def pump(self) -> None:
        """Drain phone commands and publish the team score.

        Each phone keeps the slot it joined. A later arrival does not move
        the phone that stayed, and a player_index in the command is ignored.
        An empty slot is AI until a phone takes it, then human on that tick.
        """
        roster = get_active_players_for_game(GAME_NAME)
        bound = []
        for player in roster:
            slot = index_for_player(player, None)
            if slot is None or slot < 0 or slot >= SLOT_COUNT:
                continue
            bound.append((slot, player))
        ids = tuple((slot, player.player_id) for slot, player in bound)
        if ids != self._roster_ids:
            for slot, player in bound:
                set_input_handler(player.player_id, self._make_handler(slot))
            self._roster_ids = ids
        new_human = [False] * SLOT_COUNT
        for slot, _player in bound:
            new_human[slot] = True
        for slot in range(SLOT_COUNT):
            if new_human[slot] and not self.slot_human[slot]:
                self.paddle_target[slot] = self.paddle_y[slot]
        self.slot_human = new_human
        self.human_players = sum(1 for human in new_human if human)
        for _slot, player in bound:
            while True:
                payload = next_input(player.player_id)
                if payload is None:
                    break
                handler = player.on_input
                if handler:
                    handler(player, payload)
        self.publish(roster)

    def publish(self, roster=None) -> None:
        if roster is None:
            roster = get_active_players_for_game(GAME_NAME)
        slots = [index_for_player(player, index) for index, player in enumerate(roster)]
        teams = set()
        for slot in slots:
            if slot is None:
                continue
            teams.add(team_of(slot))
        opponent = "human" if "red" in teams and "blue" in teams else "ai"
        snapshot = {
            "phase": "playing",
            "score": self.score_red,
            "level": 1,
            "lines": self.score_blue,
            "score_left": self.score_red,
            "score_right": self.score_blue,
            "score_red": self.score_red,
            "score_blue": self.score_blue,
            "opponent": opponent,
        }
        for index, player in enumerate(roster):
            state = getattr(player, "game_state", None)
            if not isinstance(state, dict):
                continue
            slot = slots[index]
            if slot is None:
                slot = 0
            slot = int(slot)
            team = team_of(slot)
            state.update(snapshot)
            state["player_index"] = slot
            state["side"] = team
            state["team"] = team
            state["paddle"] = lane_of(slot)
            if team == "red":
                state["your_score"] = self.score_red
                state["their_score"] = self.score_blue
            else:
                state["your_score"] = self.score_blue
                state["their_score"] = self.score_red

    def handle_command(self, player_index, payload) -> None:
        # The slot bound at join is the paddle. A leftover player_index in
        # the body must not move someone else's paddle.
        cmd = str(payload.get("cmd", "")).strip().upper()
        if cmd == "PADDLE":
            self.set_paddle(player_index, payload.get("position", payload.get("y")))

    def draw(self, surface) -> None:
        import pygame

        surface.fill((0, 0, 0))
        width, height = surface.get_size()
        scale_x = width / float(self.width) if self.width else 1.0
        scale_y = height / float(self.height) if self.height else 1.0
        gutter = max(1, int(scale_x))
        pygame.draw.rect(surface, RED_DIM, pygame.Rect(0, 0, gutter, height))
        pygame.draw.rect(surface, BLUE_DIM, pygame.Rect(width - gutter, 0, gutter, height))
        colors = (RED, RED, BLUE, BLUE)
        xs = (self.left_x, self.left_x, self.right_x, self.right_x)
        for slot in range(SLOT_COUNT):
            pygame.draw.rect(
                surface,
                colors[slot],
                pygame.Rect(
                    int(xs[slot] * scale_x),
                    int(self.paddle_y[slot] * scale_y),
                    max(1, int(self.paddle_w * scale_x)),
                    max(1, int(self.paddle_h * scale_y)),
                ),
            )
        mid = int(self.lane_h * scale_y)
        pygame.draw.rect(surface, (36, 36, 36), pygame.Rect(0, mid, width, 1))
        pygame.draw.rect(
            surface,
            (255, 255, 255),
            pygame.Rect(
                int(self.ball_x * scale_x),
                int(self.ball_y * scale_y),
                max(1, int(self.ball_size * scale_x)),
                max(1, int(self.ball_size * scale_y)),
            ),
        )
        dash_x = width // 2
        dash_y = 0
        while dash_y < height:
            pygame.draw.rect(surface, (50, 50, 50), pygame.Rect(dash_x, dash_y, 1, 3))
            dash_y += 6
        self._draw_score(surface, self.score_red, 28, 2, RED)
        self._draw_score(surface, self.score_blue, 56, 2, BLUE)

    def _draw_score(self, surface, score, origin_x, origin_y, color=(180, 180, 180)) -> None:
        import pygame

        text = str(int(score))
        if len(text) > 2:
            text = text[-2:]
        cursor = origin_x
        for char in text:
            rows = _DIGITS.get(char)
            if rows is None:
                continue
            for row_index, row in enumerate(rows):
                for col_index, bit in enumerate(row):
                    if bit == "1":
                        pygame.draw.rect(
                            surface,
                            color,
                            pygame.Rect(cursor + col_index, origin_y + row_index, 1, 1),
                        )
            cursor += 4

    def _make_handler(self, index):
        def handle(_player, payload, player_index=index):
            self.handle_command(player_index, payload)

        return handle

    def _tick_once(self, dt) -> None:
        for slot in range(SLOT_COUNT):
            if self.slot_human[slot]:
                self.paddle_y[slot] = _ease(
                    self.paddle_y[slot],
                    self.paddle_target[slot],
                    dt,
                    self.player_paddle_rate,
                )
            else:
                self._move_ai(slot, dt)
            top, bottom = self.travel(slot)
            if self.paddle_y[slot] < top:
                self.paddle_y[slot] = top
            elif self.paddle_y[slot] > bottom:
                self.paddle_y[slot] = bottom

        self.ball_x += self.ball_vx * dt
        self.ball_y += self.ball_vy * dt

        if self.ball_y <= 0:
            self.ball_y = 0
            self.ball_vy = abs(self.ball_vy) or 8.0
        elif self.ball_y + self.ball_size >= self.height:
            self.ball_y = self.height - self.ball_size
            self.ball_vy = -abs(self.ball_vy) or -8.0

        self._try_paddle_hits()

        if self.ball_x + self.ball_size < 0:
            self.score_blue += 1
            self._serve(1)
        elif self.ball_x > self.width:
            self.score_red += 1
            self._serve(-1)

    def _try_paddle_hits(self) -> None:
        if self.ball_vx < 0:
            for slot in (0, 1):
                if self._overlaps(self.left_x, self.paddle_y[slot]):
                    self.ball_x = self.left_x + self.paddle_w
                    self._bounce(self.paddle_y[slot], going_right=True)
                    return
        elif self.ball_vx > 0:
            for slot in (2, 3):
                if self._overlaps(self.right_x, self.paddle_y[slot]):
                    self.ball_x = self.right_x - self.ball_size
                    self._bounce(self.paddle_y[slot], going_right=False)
                    return

    def _overlaps(self, paddle_x, paddle_y) -> bool:
        return (
            self.ball_x < paddle_x + self.paddle_w
            and self.ball_x + self.ball_size > paddle_x
            and self.ball_y < paddle_y + self.paddle_h
            and self.ball_y + self.ball_size > paddle_y
        )

    def _bounce(self, paddle_y, going_right) -> None:
        center = paddle_y + (self.paddle_h / 2.0)
        ball_center = self.ball_y + (self.ball_size / 2.0)
        rel = (ball_center - center) / (self.paddle_h / 2.0)
        if rel < -1.0:
            rel = -1.0
        elif rel > 1.0:
            rel = 1.0
        self.ball_vy = rel * 32.0
        if abs(self.ball_vy) < 4.0:
            self.ball_vy = 4.0 if rel >= 0 else -4.0
        speed = abs(self.ball_vx) * 1.04
        if speed < 26.0:
            speed = 26.0
        elif speed > 55.0:
            speed = 55.0
        self.ball_vx = speed if going_right else -speed

    def _move_ai(self, slot, dt) -> None:
        """Track the ball late and slowly, and only inside this lane.

        The paddle cannot cross its lane in one reaction, so a shot into
        the corner still gets past it.
        """
        self._ai_wait[slot] -= dt
        top, bottom = self.travel(slot)
        center = (top + bottom) / 2.0
        if self._ai_wait[slot] <= 0.0:
            self._ai_wait[slot] = 0.30
            toward_red = slot < 2 and self.ball_vx < 0 and self.ball_x < self.width * 0.55
            toward_blue = slot >= 2 and self.ball_vx > 0 and self.ball_x > self.width * 0.45
            if (toward_red or toward_blue) and self._ball_in_lane(slot):
                aim = self.ball_y - (self.paddle_h - self.ball_size) / 2.0
                aim += self._ai_error[slot]
                self._ai_error[slot] = random.uniform(-4.0, 4.0)
            else:
                aim = center
            if aim < top:
                aim = top
            elif aim > bottom:
                aim = bottom
            self._ai_aim[slot] = aim

        delta = self._ai_aim[slot] - self.paddle_y[slot]
        step = self.ai_max_speed * dt
        if abs(delta) <= step:
            self.paddle_y[slot] = self._ai_aim[slot]
        elif delta > 0:
            self.paddle_y[slot] += step
        else:
            self.paddle_y[slot] -= step

    def _ball_in_lane(self, slot) -> bool:
        center = self.ball_y + (self.ball_size / 2.0)
        origin = self.lane_origin(slot)
        if slot % 2 == 0:
            return origin <= center < origin + self.lane_h
        return center >= origin

    def _serve(self, direction) -> None:
        self.ball_x = (self.width - self.ball_size) / 2.0
        self.ball_y = (self.height - self.ball_size) / 2.0
        self.ball_vx = 28.0 if direction >= 0 else -28.0
        sign = random.choice((-1.0, 1.0))
        self.ball_vy = sign * random.uniform(6.0, 14.0)


def _ease(current, target, dt, rate) -> float:
    if dt <= 0:
        return current
    blend = 1.0 - math.exp(-rate * dt)
    return current + (target - current) * blend
