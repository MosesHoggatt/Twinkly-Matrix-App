"""Directions, modes, and death reasons for Snake."""

from __future__ import annotations

import math
from enum import Enum


class Direction(Enum):
    UP = (0, -1)
    DOWN = (0, 1)
    LEFT = (-1, 0)
    RIGHT = (1, 0)

    @property
    def dx(self) -> int:
        return self.value[0]

    @property
    def dy(self) -> int:
        return self.value[1]

    def opposite(self) -> "Direction":
        return _OPPOSITE[self]

    def heading(self) -> float:
        """Radians, y increases downward. 0 is +x (right)."""
        return _HEADING[self]


_OPPOSITE = {
    Direction.UP: Direction.DOWN,
    Direction.DOWN: Direction.UP,
    Direction.LEFT: Direction.RIGHT,
    Direction.RIGHT: Direction.LEFT,
}

_HEADING = {
    Direction.RIGHT: 0.0,
    Direction.DOWN: math.pi / 2.0,
    Direction.LEFT: math.pi,
    Direction.UP: -math.pi / 2.0,
}


class GameMode(Enum):
    CLASSIC = 0
    MODERN = 1

    @staticmethod
    def from_value(value) -> "GameMode":
        if isinstance(value, GameMode):
            return value
        if isinstance(value, str):
            key = value.strip().lower()
            if key in ("modern", "1"):
                return GameMode.MODERN
            return GameMode.CLASSIC
        try:
            return GameMode(int(value))
        except (TypeError, ValueError):
            return GameMode.CLASSIC


class DeathReason(Enum):
    WALL = "wall"
    SELF = "self"
    BODY = "body"
    HEAD = "head"
