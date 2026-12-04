"""Play-region settings for the 90x50 wall.

The Pi is authoritative. Games read this file and draw into the rectangle;
pixels outside it stay dark. A per-game map can override the global region.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

WALL_W = 90
WALL_H = 50
MIN_W = 20
MIN_H = 16

_lock = threading.Lock()
_path_override = None
_cache = {"path": None, "mtime": None, "data": None}


class PlayRegionError(ValueError):
    """The rectangle is empty, too small, or does not fit on the wall."""


class PlayRegion:
    def __init__(self, x, y, w, h):
        self.x = int(x)
        self.y = int(y)
        self.w = int(w)
        self.h = int(h)

    def as_dict(self):
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}

    def contains(self, x, y) -> bool:
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h


def settings_path() -> Path:
    if _path_override:
        return Path(_path_override)
    env = os.environ.get("PLAY_REGION_FILE")
    if env:
        return Path(env)
    media = os.environ.get("TWINKLYWALL_MEDIA")
    if media:
        return Path(media) / "play_region.json"
    return Path("/home/fpp/TwinklyWall_Project/media/play_region.json")


def set_settings_path(path) -> None:
    """Point load/save at a file. None restores the Pi media path."""
    global _path_override
    with _lock:
        _path_override = None if path is None else str(path)
        _cache["path"] = None
        _cache["mtime"] = None
        _cache["data"] = None


def _default_doc():
    return {"x": 0, "y": 0, "w": WALL_W, "h": WALL_H, "games": {}}


def _copy_doc(doc):
    games = {
        name: dict(value)
        for name, value in doc.get("games", {}).items()
        if isinstance(value, dict)
    }
    return {
        "x": int(doc["x"]),
        "y": int(doc["y"]),
        "w": int(doc["w"]),
        "h": int(doc["h"]),
        "games": games,
    }


def _as_int(value, name):
    if isinstance(value, bool) or value is None:
        raise PlayRegionError(f"{name} must be an integer")
    if isinstance(value, float) and not value.is_integer():
        raise PlayRegionError(f"{name} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise PlayRegionError(f"{name} must be an integer")


def validate_region(payload, wall_w=WALL_W, wall_h=WALL_H) -> PlayRegion:
    """Reject empty, tiny, or out-of-wall rectangles."""
    if isinstance(payload, PlayRegion):
        payload = payload.as_dict()
    if not isinstance(payload, dict):
        raise PlayRegionError("Play region must be an object")
    x = _as_int(payload.get("x", 0), "x")
    y = _as_int(payload.get("y", 0), "y")
    w = _as_int(payload.get("w", payload.get("width", 0)), "w")
    h = _as_int(payload.get("h", payload.get("height", 0)), "h")
    if w <= 0 or h <= 0:
        raise PlayRegionError("Play region is empty")
    if w < MIN_W or h < MIN_H:
        raise PlayRegionError(f"Play region is too small (minimum {MIN_W}x{MIN_H})")
    if x < 0 or y < 0 or x + w > wall_w or y + h > wall_h:
        raise PlayRegionError(f"Play region does not fit inside the {wall_w}x{wall_h} wall")
    return PlayRegion(x, y, w, h)


def presets():
    """Named rectangles that all fit and stay above the minimum size."""
    centered_w, centered_h = 60, 34
    half_w = WALL_W // 2
    half_h = WALL_H // 2
    return {
        "full": {"x": 0, "y": 0, "w": WALL_W, "h": WALL_H},
        "centered": {
            "x": (WALL_W - centered_w) // 2,
            "y": (WALL_H - centered_h) // 2,
            "w": centered_w,
            "h": centered_h,
        },
        "left": {"x": 0, "y": 0, "w": half_w, "h": WALL_H},
        "right": {"x": half_w, "y": 0, "w": half_w, "h": WALL_H},
        "top": {"x": 0, "y": 0, "w": WALL_W, "h": half_h},
        "bottom": {"x": 0, "y": half_h, "w": WALL_W, "h": half_h},
    }


def _sanitize_doc(raw):
    doc = _default_doc()
    if not isinstance(raw, dict):
        return doc
    try:
        region = validate_region(
            {
                "x": raw.get("x", 0),
                "y": raw.get("y", 0),
                "w": raw.get("w", WALL_W),
                "h": raw.get("h", WALL_H),
            }
        )
        doc.update(region.as_dict())
    except PlayRegionError:
        pass
    games = raw.get("games")
    if isinstance(games, dict):
        for name, value in games.items():
            if not isinstance(value, dict):
                continue
            try:
                key = str(name).strip().lower()
                if not key:
                    continue
                doc["games"][key] = validate_region(value).as_dict()
            except PlayRegionError:
                continue
    return doc


def load_settings():
    path = settings_path()
    with _lock:
        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            return _default_doc()
        if (
            _cache["path"] == str(path)
            and _cache["mtime"] == mtime
            and _cache["data"] is not None
        ):
            return _copy_doc(_cache["data"])
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            return _default_doc()
        doc = _sanitize_doc(raw)
        _cache["path"] = str(path)
        _cache["mtime"] = mtime
        _cache["data"] = doc
        return _copy_doc(doc)


def save_settings(doc):
    path = settings_path()
    clean = _sanitize_doc(doc)
    payload = json.dumps(clean, indent=2) + "\n"
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
        _cache["path"] = str(path)
        _cache["mtime"] = path.stat().st_mtime_ns
        _cache["data"] = clean
    return _copy_doc(clean)


def _merge_rect(base, payload):
    merged = {"x": 0, "y": 0, "w": WALL_W, "h": WALL_H}
    if isinstance(base, dict):
        for key in ("x", "y", "w", "h"):
            if key in base:
                merged[key] = base[key]
    if isinstance(payload, dict):
        for key in ("x", "y", "w", "h"):
            if key in payload:
                merged[key] = payload[key]
        if "width" in payload and "w" not in payload:
            merged["w"] = payload["width"]
        if "height" in payload and "h" not in payload:
            merged["h"] = payload["height"]
    return merged


def apply_update(payload):
    """Save a global region, one game override, or a games map."""
    if not isinstance(payload, dict):
        raise PlayRegionError("Expected a JSON object")
    doc = load_settings()
    game = payload.get("game")
    has_rect = any(key in payload for key in ("x", "y", "w", "h", "width", "height"))
    if game is not None and str(game).strip() != "":
        name = str(game).strip().lower()
        if payload.get("clear"):
            doc["games"].pop(name, None)
        else:
            base = doc["games"].get(name) or {
                "x": doc["x"],
                "y": doc["y"],
                "w": doc["w"],
                "h": doc["h"],
            }
            doc["games"][name] = validate_region(_merge_rect(base, payload)).as_dict()
    elif isinstance(payload.get("games"), dict) and not has_rect:
        for name, value in payload["games"].items():
            key = str(name).strip().lower()
            if not key:
                continue
            if value is None:
                doc["games"].pop(key, None)
            else:
                doc["games"][key] = validate_region(value).as_dict()
    elif has_rect or "games" not in payload:
        if has_rect:
            base = {"x": doc["x"], "y": doc["y"], "w": doc["w"], "h": doc["h"]}
            region = validate_region(_merge_rect(base, payload))
            doc["x"] = region.x
            doc["y"] = region.y
            doc["w"] = region.w
            doc["h"] = region.h
        if isinstance(payload.get("games"), dict):
            for name, value in payload["games"].items():
                key = str(name).strip().lower()
                if not key:
                    continue
                if value is None:
                    doc["games"].pop(key, None)
                else:
                    doc["games"][key] = validate_region(value).as_dict()
    save_settings(doc)
    return public_settings()


def region_for_game(game=None) -> PlayRegion:
    """Global region, or that game's override when one is stored."""
    doc = load_settings()
    name = str(game).strip().lower() if game else ""
    if name:
        override = doc.get("games", {}).get(name)
        if isinstance(override, dict):
            try:
                return validate_region(override)
            except PlayRegionError:
                pass
    return validate_region({"x": doc["x"], "y": doc["y"], "w": doc["w"], "h": doc["h"]})


def public_settings(game=None):
    doc = load_settings()
    name = str(game).strip().lower() if game else ""
    effective = region_for_game(name or None)
    body = {
        "x": doc["x"],
        "y": doc["y"],
        "w": doc["w"],
        "h": doc["h"],
        "wall": {"w": WALL_W, "h": WALL_H},
        "min": {"w": MIN_W, "h": MIN_H},
        "presets": presets(),
        "games": doc.get("games", {}),
        "effective": effective.as_dict(),
    }
    if name:
        body["game"] = name
        body["override"] = name in doc.get("games", {})
    return body


def fit_rect(region, content_w, content_h):
    """Letterbox content inside the region. Returns x, y, w, h."""
    if not isinstance(region, PlayRegion):
        region = validate_region(region)
    content_w = int(content_w)
    content_h = int(content_h)
    if content_w <= 0 or content_h <= 0 or region.w <= 0 or region.h <= 0:
        return (region.x, region.y, 0, 0)
    if content_w * region.h >= region.w * content_h:
        dw = region.w
        dh = max(1, (region.w * content_h) // content_w)
        if dh > region.h:
            dh = region.h
    else:
        dh = region.h
        dw = max(1, (region.h * content_w) // content_h)
        if dw > region.w:
            dw = region.w
    dx = region.x + (region.w - dw) // 2
    dy = region.y + (region.h - dh) // 2
    return (dx, dy, dw, dh)


def composite_frame(game_frame, region, wall_w=WALL_W, wall_h=WALL_H):
    """Scale a game frame into the region. Every other pixel stays (0, 0, 0).

    Aspect is preserved. Bars inside the region and the rest of the wall
    stay dark, so a fixed-aspect game is letterboxed rather than clipped.
    """
    if not isinstance(region, PlayRegion):
        region = validate_region(region, wall_w=wall_w, wall_h=wall_h)
    wall = [[(0, 0, 0) for _ in range(wall_w)] for _ in range(wall_h)]
    rows = list(game_frame or [])
    content_h = len(rows)
    content_w = len(rows[0]) if content_h else 0
    dx, dy, dw, dh = fit_rect(region, content_w, content_h)
    if dw <= 0 or dh <= 0 or content_w <= 0 or content_h <= 0:
        return wall
    for y in range(dh):
        sy = (y * content_h) // dh
        if sy >= content_h:
            sy = content_h - 1
        src_row = rows[sy]
        wy = dy + y
        if wy < 0 or wy >= wall_h:
            continue
        for x in range(dw):
            sx = (x * content_w) // dw
            if sx >= content_w:
                sx = content_w - 1
            wx = dx + x
            if wx < 0 or wx >= wall_w:
                continue
            pixel = src_row[sx]
            if isinstance(pixel, int):
                wall[wy][wx] = (pixel, pixel, pixel)
            else:
                wall[wy][wx] = (int(pixel[0]), int(pixel[1]), int(pixel[2]))
    return wall


def preview_frame(region, wall_w=WALL_W, wall_h=WALL_H):
    """Dim fill and a bright outline. Pixels outside the region stay zero."""
    if not isinstance(region, PlayRegion):
        region = validate_region(region, wall_w=wall_w, wall_h=wall_h)
    frame = [[(0, 0, 0) for _ in range(wall_w)] for _ in range(wall_h)]
    dim = (18, 28, 36)
    edge = (80, 180, 255)
    for y in range(region.y, region.y + region.h):
        if y < 0 or y >= wall_h:
            continue
        for x in range(region.x, region.x + region.w):
            if x < 0 or x >= wall_w:
                continue
            border = (
                x == region.x
                or y == region.y
                or x == region.x + region.w - 1
                or y == region.y + region.h - 1
            )
            frame[y][x] = edge if border else dim
    return frame


def preview_is_allowed(playback_active, player_counts) -> bool:
    """Preview is refused while a video or any wall game is running."""
    if playback_active:
        return False
    if not player_counts:
        return True
    return not any(int(count or 0) > 0 for count in player_counts.values())
