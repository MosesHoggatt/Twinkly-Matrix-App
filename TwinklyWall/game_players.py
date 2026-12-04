"""Game-specific player management with limits, timeouts, and lifecycle tracking."""

from __future__ import annotations

import time
from typing import Dict, List, Optional

from players import Player, register_player, set_input_handler, get_registry, InputPayload
from logger import log


# Per-game configuration. Tetris gives each phone its own well; the join
# limit is max_tetris_boards(region), never above TETRIS_BOARD_CAP.
# Pong slots: 0 red-top, 1 red-bottom, 2 blue-top, 3 blue-bottom. A leave
# does not renumber the phones that stayed. Life is one shared board.
# "left"/"right" on Pong still mean red/blue. Invaders is one cannon.
# Snake is one shared board with a phone cap of 16.
GAME_LIMITS = {
    "tetris": 6,
    "pong": 4,
    "life": 4,
    "invaders": 1,
    "snake": 16,
}

# Pong teams. Index is the stable slot.
PONG_TEAMS = ("red", "red", "blue", "blue")
PONG_LANES = ("top", "bottom", "top", "bottom")


class GameBusy(Exception):
    """Another wall game already has players. Join must not replace it."""

    def __init__(self, game: str):
        self.game = game
        label = game[:1].upper() + game[1:] if game else "A game"
        super().__init__(f"{label} is already being played")

# Extra fields a wall game may publish onto player.game_state for the phone.
_PUBLIC_STATE_KEYS = (
    "grid",
    "running",
    "speed",
    "generation",
    "cols",
    "rows",
    "score_left",
    "score_right",
    "player_index",
    "opponent",
    "side",
    "your_score",
    "their_score",
    "score_red",
    "score_blue",
    "team",
    "paddle",
    "board_index",
    "board_count",
    "hi_score",
    "lives",
    "wave",
    "length",
    "alive",
    "color",
    "mode",
    "snake_status",
    "respawn_in",
    "input_port",
)

# Idle if no heartbeat for 15s. The client pings every 3s, and the idle sweep
# runs about every 5s, so this window is longer than the heartbeat interval and
# a live 3s ping cannot race the sweep.
PLAYER_TIMEOUT_SEC = 15


class GamePlayerManager:
    """Tracks active players per game, enforces limits, and detects disconnects."""

    def __init__(self):
        self._active_by_game: Dict[str, List[str]] = {}  # game -> [player_id, ...]
        self._slots: Dict[str, Dict[int, str]] = {}  # game -> {slot: player_id}
        self._last_heartbeat: Dict[str, float] = {}  # player_id -> timestamp
        self._player_metadata: Dict[str, dict] = {}  # player_id -> {game, joined_at, ...}
        self._snake_locked_mode: Optional[int] = None

    def can_join(self, game: str) -> bool:
        """Check if a new player can join this game (respects limits)."""
        limit = player_limit(game)
        if limit is None:
            return True  # No limit
        current_count = len(self._active_by_game.get(game, []))
        return current_count < limit

    def other_running(self, game: str) -> Optional[str]:
        """A different wall game that already has players, if any."""
        for name, ids in self._active_by_game.items():
            if name != game and ids:
                return name
        return None

    def join(
        self,
        player_id: str,
        phone_id: Optional[str] = None,
        game: str = "tetris",
        gamemode_selection: int = 0,
        side=None,
        preferred_index=None,
    ) -> bool:
        """
        Register a new player for a game if the limit allows.

        Joining the game that is already running adds a slot or a Tetris
        well. Joining a different game while one has players raises GameBusy
        and does not change the roster. Pong slots stay with the phone that
        claimed them. A full requested team gets the other team, and the
        metadata note says so.
        Returns True if successful, False if the game is full.
        """
        already_here = player_id in self._active_by_game.get(game, [])
        snake_sets_lock = False
        if game == "snake":
            roster = self._active_by_game.get("snake", [])
            if roster:
                locked = self.snake_locked_mode()
                if locked is None:
                    first = roster[0]
                    locked = _coerce_snake_mode(
                        self._player_metadata.get(first, {}).get("gamemode_selection", 0)
                    )
                    self._snake_locked_mode = locked
                gamemode_selection = locked
            else:
                gamemode_selection = _coerce_snake_mode(gamemode_selection)
                snake_sets_lock = True
        if already_here:
            register_player(player_id, phone_id=phone_id, game=game)
            self._last_heartbeat[player_id] = time.time()
            meta = self._player_metadata.setdefault(player_id, {})
            meta["game"] = game
            meta["phone_id"] = phone_id
            meta["gamemode_selection"] = gamemode_selection
            return True

        # Parse before changing membership so a bad side is a 400, not a roster edit.
        preferred = _preferred_request(game, side, preferred_index)
        busy = self.other_running(game)
        if busy:
            log(
                f"Rejected join to {game} from {player_id}: {busy} is already being played",
                level="WARNING",
                module="GamePlayers",
            )
            raise GameBusy(busy)

        if not self.can_join(game):
            log(f"Game {game} is full, rejecting join from {player_id}", level='WARNING', module="GamePlayers")
            return False

        chosen, note = self._assign_slot(game, player_id, preferred)
        if chosen is None:
            log(f"Game {game} is full, rejecting join from {player_id}", level='WARNING', module="GamePlayers")
            return False

        register_player(player_id, phone_id=phone_id, game=game)

        if game not in self._active_by_game:
            self._active_by_game[game] = []
        if player_id not in self._active_by_game[game]:
            self._active_by_game[game].append(player_id)

        self._last_heartbeat[player_id] = time.time()
        self._player_metadata[player_id] = {
            "game": game,
            "joined_at": time.time(),
            "phone_id": phone_id,
            "gamemode_selection": gamemode_selection,
            "player_index": chosen,
            "side": _side_for(game, chosen),
            "team": _side_for(game, chosen) if game == "pong" else None,
            "paddle": _paddle_for(game, chosen),
            "assignment_note": note,
        }

        if game == "snake" and (snake_sets_lock or self._snake_locked_mode is None):
            self._snake_locked_mode = _coerce_snake_mode(gamemode_selection)
        log(
            f"Player {phone_id} ({player_id}) joined {game} as slot {chosen}. "
            f"Total in game: {len(self._active_by_game[game])}",
            module="GamePlayers",
        )
        return True

    def _assign_slot(self, game: str, player_id: str, preferred):
        """Claim a stable slot. A taken Pong team falls through to the other team."""
        limit = player_limit(game)
        if limit is None:
            limit = 16
        slots = self._slots.setdefault(game, {})
        occupied = {slot: pid for slot, pid in slots.items() if pid != player_id}

        def free_slots(candidates=None):
            pool = range(limit) if candidates is None else candidates
            return [slot for slot in pool if slot not in occupied and 0 <= slot < limit]

        note = None
        if game == "pong" and preferred and preferred[0] == "team":
            team = preferred[1]
            primary = [0, 1] if team == "red" else [2, 3]
            other = [2, 3] if team == "red" else [0, 1]
            free = free_slots(primary)
            if free:
                chosen = free[0]
            else:
                free = free_slots(other)
                if not free:
                    return None, None
                chosen = free[0]
                note = f"{_team_name(team)} is full; assigned {_slot_label(game, chosen)}"
        elif preferred and preferred[0] == "slot":
            want = preferred[1]
            if want not in occupied and 0 <= want < limit:
                chosen = want
            elif game == "pong":
                primary = [0, 1] if want < 2 else [2, 3]
                other = [2, 3] if want < 2 else [0, 1]
                free = free_slots(primary) or free_slots(other)
                if not free:
                    return None, None
                chosen = free[0]
                note = (
                    f"{_slot_label(game, want)} is taken; "
                    f"assigned {_slot_label(game, chosen)}"
                )
            else:
                free = free_slots()
                if not free:
                    return None, None
                chosen = free[0]
                note = (
                    f"{_slot_label(game, want)} is taken; "
                    f"assigned {_slot_label(game, chosen)}"
                )
        else:
            free = free_slots()
            if not free:
                return None, None
            chosen = free[0]
        for slot, pid in list(slots.items()):
            if pid == player_id and slot != chosen:
                del slots[slot]
        slots[chosen] = player_id
        return chosen, note

    def _clear_slot(self, game: str, player_id: str) -> None:
        slots = self._slots.get(game)
        if not slots:
            return
        for slot, pid in list(slots.items()):
            if pid == player_id:
                del slots[slot]

    def leave(self, player_id: str) -> None:
        """Remove a player from all games (called on disconnect/timeout/backout)."""
        registry = get_registry()
        registry.unregister(player_id)

        for game, game_list in list(self._active_by_game.items()):
            if player_id in game_list:
                game_list.remove(player_id)
            self._clear_slot(game, player_id)

        self._last_heartbeat.pop(player_id, None)
        self._player_metadata.pop(player_id, None)
        if not self._active_by_game.get("snake"):
            self._snake_locked_mode = None

    def heartbeat(self, player_id: str) -> None:
        """Update the last-seen timestamp for a player (called on any input/ping)."""
        self._last_heartbeat[player_id] = time.time()

    def get_idle_players(self, timeout_sec: float = PLAYER_TIMEOUT_SEC) -> List[str]:
        """Return player IDs that have not sent a heartbeat in timeout_sec."""
        now = time.time()
        idle = []
        for player_id, last_ts in self._last_heartbeat.items():
            if (now - last_ts) > timeout_sec:
                idle.append(player_id)
        return idle

    def cleanup_idle(self, timeout_sec: float = PLAYER_TIMEOUT_SEC) -> None:
        """Remove all idle players."""
        for player_id in self.get_idle_players(timeout_sec):
            game = self._player_metadata.get(player_id, {}).get("game", "unknown")
            phone_id = self._player_metadata.get(player_id, {}).get("phone_id", player_id)
            log(f"⏱️  TIMEOUT - Removing idle player: {phone_id} from {game} (no heartbeat for {timeout_sec}s)", module="GamePlayers")
            self.leave(player_id)

    def get_active_players_for_game(self, game: str) -> List[Player]:
        """Return list of Player objects currently in this game."""
        player_ids = self._active_by_game.get(game, [])
        registry = get_registry()
        return [registry._players[pid] for pid in player_ids if pid in registry._players]

    def get_game_for_player(self, player_id: str) -> Optional[str]:
        """Return the game a player is currently in, or None."""
        return self._player_metadata.get(player_id, {}).get("game")

    def is_game_full(self, game: str) -> bool:
        """Check if a game has reached its player limit."""
        return not self.can_join(game)

    def player_count_for_game(self, game: str) -> int:
        """Get current player count for a game."""
        return len(self._active_by_game.get(game, []))

    def snake_locked_mode(self) -> Optional[int]:
        """Classic (0) or Modern (1) once Snake has a player. None when the roster is empty."""
        roster = self._active_by_game.get("snake", [])
        if not roster:
            self._snake_locked_mode = None
            return None
        if self._snake_locked_mode is None:
            first = roster[0]
            self._snake_locked_mode = _coerce_snake_mode(
                self._player_metadata.get(first, {}).get("gamemode_selection", 0)
            )
        return 1 if self._snake_locked_mode == 1 else 0


# Module-level singleton
_game_manager = GamePlayerManager()


def get_game_manager() -> GamePlayerManager:
    """Return the shared GamePlayerManager."""
    return _game_manager


def join_game(
    player_id: str,
    phone_id: Optional[str] = None,
    game: str = "tetris",
    gamemode_selection: int = 0,
    side=None,
    preferred_index=None,
) -> bool:
    """Attempt to join a player into a game. Returns True if successful."""
    return _game_manager.join(
        player_id,
        phone_id=phone_id,
        game=game,
        gamemode_selection=gamemode_selection,
        side=side,
        preferred_index=preferred_index,
    )


def leave_game(player_id: str) -> None:
    """Remove a player from their game (on disconnect/timeout/backout)."""
    log(f"leave_game() called for {player_id}", module="GamePlayers")
    _game_manager.leave(player_id)


def heartbeat(player_id: str) -> None:
    """Update last-seen timestamp for a player (call on any input from them)."""
    _game_manager.heartbeat(player_id)


def get_active_players_for_game(game: str) -> List[Player]:
    """Get list of Player objects currently in a game (use by index: [0], [1], etc.)."""
    return _game_manager.get_active_players_for_game(game)


def get_game_for_player(player_id: str) -> Optional[str]:
    """Get the game a player is in, or None if not in any game."""
    return _game_manager.get_game_for_player(player_id)


def is_game_full(game: str) -> bool:
    """Check if a game is at max capacity."""
    return _game_manager.is_game_full(game)


def cleanup_idle_players() -> None:
    """Remove players that haven't sent a heartbeat (call periodically, e.g., every 5 sec)."""
    _game_manager.cleanup_idle()


def player_count_for_game(game: str) -> int:
    """Get current player count for a game."""
    return _game_manager.player_count_for_game(game)


def get_player_data(player_id: str) -> Optional[dict]:
    """
    Get game state data for a player (score, level, lines, etc.).
    Returns the game_state dict stored on the player, or None if player not found.
    """
    registry = get_registry()
    player = registry._players.get(player_id)
    if player:
        return player.game_state
    return None


def set_player_score_data(player_id: str, score: int, level: int = 1, lines: int = 0) -> None:
    """
    Update a player's game score data.
    This should be called from the game (e.g., Tetris) whenever score changes.
    """
    registry = get_registry()
    player = registry._players.get(player_id)
    if player:
        player.game_state['score'] = score
        player.game_state['level'] = level
        player.game_state['lines'] = lines


def get_player_gamemode(player_id: str) -> int:
    """Get the gamemode_selection for a player."""
    return _game_manager._player_metadata.get(player_id, {}).get("gamemode_selection", 0)


def _coerce_snake_mode(value) -> int:
    try:
        return 1 if int(value) == 1 else 0
    except (TypeError, ValueError):
        return 0


def snake_mode_status(player_id: Optional[str] = None) -> dict:
    """Join/status fields for Snake. Other games do not use this.

    mode_locked is false and locked_mode is null when nobody is in Snake.
    The first player of that fresh roster picks the mode; later joins keep it.
    """
    locked = _game_manager.snake_locked_mode()
    assigned = locked
    if player_id and locked is not None:
        assigned = _coerce_snake_mode(get_player_gamemode(player_id))
    return {
        "mode_locked": locked is not None,
        "locked_mode": locked,
        "gamemode_selection": 0 if assigned is None else assigned,
    }


def get_player_index(player_id: str) -> Optional[int]:
    """Stable slot for this phone. None when they are not in a game."""
    if not player_id:
        return None
    value = _game_manager._player_metadata.get(player_id, {}).get("player_index")
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def get_player_side(player_id: str) -> Optional[str]:
    """Pong team ("red" or "blue"). Older left/right values still pass through."""
    side = _game_manager._player_metadata.get(player_id, {}).get("side")
    if side in ("left", "right", "red", "blue"):
        return side
    return None


def get_player_paddle(player_id: str) -> Optional[str]:
    """Pong lane ("top" or "bottom"), or None."""
    paddle = _game_manager._player_metadata.get(player_id, {}).get("paddle")
    if paddle in ("top", "bottom"):
        return paddle
    return None


def player_limit(game: str) -> Optional[int]:
    """Roster cap for a game. Tetris follows the active play region."""
    if game == "tetris":
        from play_region import region_for_game
        from games.tetris.layout import TETRIS_BOARD_CAP, max_tetris_boards

        try:
            fitted = max_tetris_boards(region_for_game("tetris"))
        except Exception:
            fitted = TETRIS_BOARD_CAP
        hard = GAME_LIMITS.get("tetris", TETRIS_BOARD_CAP)
        return min(int(hard), int(fitted))
    return GAME_LIMITS.get(game)


def running_game() -> Optional[str]:
    """The wall game that currently has players, if one does."""
    for name in ("tetris", "pong", "life", "invaders", "snake"):
        if _game_manager.player_count_for_game(name) > 0:
            return name
    return None


def get_assignment_note(player_id: str) -> Optional[str]:
    """Set when a requested side was taken and the free side was used."""
    note = _game_manager._player_metadata.get(player_id, {}).get("assignment_note")
    if isinstance(note, str) and note.strip():
        return note
    return None


def index_for_player(player, fallback=0):
    """Slot stored at join time. Falls back only when this phone has no slot.

    A missing fallback (None) stays None so a caller can skip the phone
    instead of guessing from the roster order.
    """
    player_id = getattr(player, "player_id", None)
    stored = get_player_index(player_id) if player_id else None
    if stored is not None:
        return stored
    return fallback


def _preferred_request(game: str, side, preferred_index):
    """A ('team', name) or ('slot', index) preference. None picks the first free slot.

    Pong accepts red/blue, and left/right as aliases of those teams.
    """
    limit = player_limit(game)
    if side is not None and str(side).strip() != "":
        label = str(side).strip().lower()
        if game == "pong":
            if label in ("red", "left", "l"):
                return ("team", "red")
            if label in ("blue", "right", "r"):
                return ("team", "blue")
            if label in ("0", "1", "2", "3"):
                slot = int(label)
                if limit is not None and slot >= limit:
                    raise ValueError(f"{game} has no slot {slot}")
                return ("slot", slot)
            raise ValueError(f'Unknown side "{side}". Use "red" or "blue".')
        mapping = {"left": 0, "l": 0, "0": 0, "right": 1, "r": 1, "1": 1}
        if label not in mapping:
            raise ValueError(f'Unknown side "{side}". Use "left" or "right".')
        slot = mapping[label]
        if limit is not None and slot >= limit:
            raise ValueError(f"{game} has no {label} side")
        return ("slot", slot)
    if preferred_index is None or preferred_index == "":
        return None
    if isinstance(preferred_index, bool):
        raise ValueError("player_index must be an integer")
    try:
        slot = int(preferred_index)
    except (TypeError, ValueError):
        raise ValueError("player_index must be an integer")
    if slot < 0 or (limit is not None and slot >= limit):
        raise ValueError(f"player_index {slot} is not a side in {game}")
    return ("slot", slot)


def _team_name(team: str) -> str:
    if team == "blue":
        return "Blue"
    return "Red"


def _slot_label(game: str, slot: int) -> str:
    if game == "pong" and 0 <= slot < len(PONG_TEAMS):
        return f"{_team_name(PONG_TEAMS[slot])} {PONG_LANES[slot]}"
    return f"Slot {slot}"


def _side_for(game: str, slot: int) -> Optional[str]:
    if game != "pong":
        return None
    if 0 <= slot < len(PONG_TEAMS):
        return PONG_TEAMS[slot]
    return None


def _paddle_for(game: str, slot: int) -> Optional[str]:
    if game != "pong":
        return None
    if 0 <= slot < len(PONG_LANES):
        return PONG_LANES[slot]
    return None


def phase_from_player_data(player_data) -> str:
    """playing while the session is live, paused while frozen, gameover after top-out.

    Anything else stays "playing" so a joined player with an empty scoreboard
    still looks live. This is only for someone who is still in a game.
    """
    if isinstance(player_data, dict):
        phase = player_data.get("phase")
        if phase == "gameover":
            return "gameover"
        if phase == "paused":
            return "paused"
    return "playing"


def describe_public_game_state(player_id: str, game: str):
    """Build the GET /api/game/state body.

    Returns (http_status, payload). After leave the player is gone, so this
    is 409 with phase "left" — not the playing default used for an empty
    scoreboard of someone who is still joined.
    """
    actual = get_game_for_player(player_id)
    data = get_player_data(player_id)
    if actual is None or data is None:
        return 409, {
            "error": "Not in a game",
            "player_id": player_id,
            "game": game,
            "phase": "left",
        }

    phase = phase_from_player_data(data)
    body = {
        "status": "ok",
        "player_id": player_id,
        "game": actual,
        "score": data.get("score", 0),
        "level": data.get("level", 1),
        "lines": data.get("lines", 0),
        "phase": phase,
    }
    if "gamemode" in data:
        body["gamemode"] = data.get("gamemode")
    for key in _PUBLIC_STATE_KEYS:
        if key in data:
            body[key] = data[key]
    stored_index = get_player_index(player_id)
    if stored_index is not None and "player_index" not in body:
        body["player_index"] = stored_index
    stored_side = get_player_side(player_id)
    if stored_side and "side" not in body:
        body["side"] = stored_side
    stored_paddle = get_player_paddle(player_id)
    if stored_paddle and "paddle" not in body:
        body["paddle"] = stored_paddle
    if stored_side in ("red", "blue") and "team" not in body:
        body["team"] = stored_side
    return 200, body
