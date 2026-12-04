"""Latest-wins UDP input for Snake.

The phone already speaks UDP (CommandSender JSON datagrams, DDP frames).
Flask on TCP/5000 is the join/state channel. Per-move HTTP would add a
round trip on every finger sample, so headings land here as one datagram
each. The wall keeps only the newest sequence number per player.
"""

from __future__ import annotations

import json
import socket
import threading
from typing import Dict, Optional

from logger import log

from .constants import SNAKE_UDP_MAX_BYTES, SNAKE_UDP_PORT
from .enums import Direction, GameMode


_DIR_BY_NAME = {
    "U": Direction.UP,
    "UP": Direction.UP,
    "MOVE_UP": Direction.UP,
    "D": Direction.DOWN,
    "DOWN": Direction.DOWN,
    "MOVE_DOWN": Direction.DOWN,
    "L": Direction.LEFT,
    "LEFT": Direction.LEFT,
    "MOVE_LEFT": Direction.LEFT,
    "R": Direction.RIGHT,
    "RIGHT": Direction.RIGHT,
    "MOVE_RIGHT": Direction.RIGHT,
}


class InputRecord:
    __slots__ = ("player_id", "seq", "mode", "direction", "heading")

    def __init__(self, player_id: str, seq: int, mode: GameMode, direction, heading):
        self.player_id = player_id
        self.seq = seq
        self.mode = mode
        self.direction = direction
        self.heading = heading


def parse_packet(data: bytes) -> Optional[InputRecord]:
    """Parse one datagram. Returns None if it is not a snake input."""
    if not data or len(data) > SNAKE_UDP_MAX_BYTES:
        return None
    try:
        text = data.decode("utf-8", errors="strict")
        payload = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    player_id = payload.get("id") or payload.get("player_id")
    if not player_id:
        return None
    try:
        seq = int(payload.get("seq", 0))
    except (TypeError, ValueError):
        return None
    mode = GameMode.from_value(payload.get("mode", payload.get("m", 0)))
    direction = None
    raw_dir = payload.get("dir") or payload.get("direction") or payload.get("cmd")
    if isinstance(raw_dir, str):
        direction = _DIR_BY_NAME.get(raw_dir.strip().upper())
    heading = payload.get("h", payload.get("heading"))
    if heading is not None:
        try:
            heading = float(heading)
        except (TypeError, ValueError):
            heading = None
    if direction is None and heading is None:
        return None
    return InputRecord(str(player_id), seq, mode, direction, heading)


class SnakeInputHub:
    """Socket plus a one-slot-per-player mailbox. Older seq values are dropped."""

    def __init__(self, port: int = SNAKE_UDP_PORT, host: str = "0.0.0.0"):
        self.port = port
        self.host = host
        self._latest: Dict[str, InputRecord] = {}
        self._lock = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def push(self, record: InputRecord) -> bool:
        """Store record if its seq is newer. Returns True when it wins."""
        with self._lock:
            current = self._latest.get(record.player_id)
            if current is not None and record.seq <= current.seq:
                return False
            self._latest[record.player_id] = record
            return True

    def snapshot(self) -> Dict[str, InputRecord]:
        with self._lock:
            return dict(self._latest)

    def clear_player(self, player_id: str) -> None:
        with self._lock:
            self._latest.pop(player_id, None)

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return True
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        except OSError:
            pass
        try:
            sock.bind((self.host, self.port))
        except OSError as exc:
            log(f"Snake UDP bind failed on {self.host}:{self.port}: {exc}", level="ERROR", module="Snake")
            sock.close()
            return False
        sock.settimeout(0.25)
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="snake-udp", daemon=True)
        self._thread.start()
        log(f"Snake UDP input listening on {self.host}:{self.port}", module="Snake")
        return True

    def stop(self) -> None:
        self._stop.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=1.0)
        self._thread = None

    def _loop(self) -> None:
        sock = self._sock
        while sock is not None and not self._stop.is_set():
            try:
                data, _addr = sock.recvfrom(SNAKE_UDP_MAX_BYTES)
            except socket.timeout:
                continue
            except OSError:
                break
            record = parse_packet(data)
            if record is not None:
                self.push(record)
        log("Snake UDP input stopped", module="Snake")
