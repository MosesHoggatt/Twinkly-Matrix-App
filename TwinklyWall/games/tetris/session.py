"""One Tetris well per phone, drawn side by side.

Joining adds a well. Leaving removes that well and closes the gap. The wells
that stay keep their piece, stack, score, and pause state.
"""

from __future__ import annotations

import pygame

from game_players import get_active_players_for_game, get_player_gamemode, get_player_index
from logger import log
from players import next_input

from .layout import NATIVE_BOARD_H, board_stride, strip_size
from .tetris import GAME_NAME, Tetris


class TetrisSession:
    def __init__(self, headless, level=1):
        self.headless = headless
        self.level = level
        self.boards = {}
        self.order = []
        self._players = {}
        self.strip = None

    def primary(self):
        """Left-most well. Local keyboard play drives this one."""
        if not self.order:
            return None
        return self.boards.get(self.order[0])

    def _region_width(self) -> int:
        try:
            from play_region import region_for_game

            return int(region_for_game("tetris").w)
        except Exception:
            return 90

    def sync(self) -> None:
        """Match wells to the current roster without resetting survivors."""
        roster = get_active_players_for_game(GAME_NAME)
        live = {player.player_id: player for player in roster}
        for player_id in list(self.boards):
            if player_id not in live:
                del self.boards[player_id]
        region_w = self._region_width()
        for player_id, player in live.items():
            if player_id in self.boards:
                continue
            mode = get_player_gamemode(player_id)
            surface = pygame.Surface((board_stride(1, region_w), NATIVE_BOARD_H), pygame.SRCALPHA)
            board = Tetris(surface, self.headless, self.level, mode, owner_id=player_id)
            board.begin_play()
            self.boards[player_id] = board
            log(f"Opened Tetris board for {player_id}", module="Tetris")
        self.order = sorted(
            self.boards,
            key=lambda player_id: (
                get_player_index(player_id) is None,
                get_player_index(player_id) if get_player_index(player_id) is not None else 0,
            ),
        )
        self._players = live
        count = len(self.order)
        for index, player_id in enumerate(self.order):
            board = self.boards[player_id]
            board.board_index = index
            board.board_count = count
            player = live.get(player_id)
            if player is not None and player.on_input is None:
                board.begin_play()
            board._update_scoreboard()
        self._ensure_surfaces(region_w)

    def _ensure_surfaces(self, region_w) -> None:
        count = len(self.order)
        if count == 0:
            return
        stride = board_stride(count, region_w)
        for player_id in self.order:
            board = self.boards[player_id]
            if board.screen.get_size() != (stride, NATIVE_BOARD_H):
                board._bind_canvas(pygame.Surface((stride, NATIVE_BOARD_H), pygame.SRCALPHA))

    def pump(self) -> bool:
        """Bind new phones and drain each phone into its own well."""
        self.sync()
        handled = False
        for player_id in list(self.order):
            player = self._players.get(player_id)
            if player is None:
                continue
            while True:
                payload = next_input(player_id)
                if payload is None:
                    break
                handler = player.on_input
                if not handler:
                    continue
                try:
                    handler(player, payload)
                    handled = True
                except Exception as exc:
                    log(f"Tetris input failed for {player_id}: {exc}", level="ERROR", module="Tetris")
        return handled

    def tick(self, delta_time, fps) -> None:
        self.sync()
        for player_id in self.order:
            self.boards[player_id].tick(delta_time, fps)
        self.compose()

    def compose(self):
        """Blit the wells into one row. The presenter letterboxes that row."""
        region_w = self._region_width()
        width, height = strip_size(len(self.order), region_w)
        if self.strip is None or self.strip.get_size() != (width, height):
            self.strip = pygame.Surface((width, height), pygame.SRCALPHA)
        self.strip.fill((0, 0, 0))
        stride = board_stride(len(self.order), region_w) if self.order else 0
        for index, player_id in enumerate(self.order):
            self.strip.blit(self.boards[player_id].screen, (index * stride, 0))
        return self.strip

    def surface(self):
        if self.strip is None:
            return self.compose()
        return self.strip
