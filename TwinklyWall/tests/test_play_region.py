"""Play region validation and compositing. No Flask, pygame, or mmap."""

import ast
import tempfile
import unittest
from pathlib import Path

from games.tetris.layout import strip_size
from play_region import (
    MIN_H,
    MIN_W,
    WALL_H,
    WALL_W,
    PlayRegionError,
    apply_update,
    composite_frame,
    fit_rect,
    load_settings,
    preview_frame,
    preview_is_allowed,
    presets,
    public_settings,
    region_for_game,
    set_settings_path,
    validate_region,
)

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "api_server.py"


def _function(path: Path, name: str) -> ast.AST:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"{name} not found in {path}")


def _calls(fn: ast.AST) -> list:
    names = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                names.append(node.func.attr)
            elif isinstance(node.func, ast.Name):
                names.append(node.func.id)
    return names


class PlayRegionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        set_settings_path(Path(self.tmp.name) / "play_region.json")

    def tearDown(self):
        set_settings_path(None)

    def test_default_is_the_full_wall(self):
        region = region_for_game("pong")
        self.assertEqual(region.as_dict(), {"x": 0, "y": 0, "w": WALL_W, "h": WALL_H})
        self.assertEqual(region_for_game("tetris").as_dict(), region.as_dict())
        self.assertEqual(region_for_game("life").as_dict(), region.as_dict())
        self.assertEqual(public_settings()["x"], 0)
        self.assertEqual(public_settings()["w"], 90)
        self.assertEqual(public_settings()["h"], 50)

    def test_presets_fit_and_stay_playable(self):
        named = presets()
        for key in ("full", "centered", "left", "right", "top", "bottom"):
            region = validate_region(named[key])
            self.assertGreaterEqual(region.w, MIN_W)
            self.assertGreaterEqual(region.h, MIN_H)
            self.assertLessEqual(region.x + region.w, WALL_W)
            self.assertLessEqual(region.y + region.h, WALL_H)

    def test_validation_rejects_empty_tiny_and_out_of_wall(self):
        validate_region({"x": 70, "y": 34, "w": 20, "h": 16})
        with self.assertRaises(PlayRegionError) as empty:
            validate_region({"x": 0, "y": 0, "w": 0, "h": 20})
        self.assertIn("empty", str(empty.exception).lower())
        with self.assertRaises(PlayRegionError) as small:
            validate_region({"x": 0, "y": 0, "w": 19, "h": 16})
        self.assertIn("too small", str(small.exception).lower())
        with self.assertRaises(PlayRegionError) as short:
            validate_region({"x": 0, "y": 0, "w": 20, "h": 15})
        self.assertIn("too small", str(short.exception).lower())
        with self.assertRaises(PlayRegionError) as outside:
            validate_region({"x": 71, "y": 0, "w": 20, "h": 16})
        self.assertIn("fit", str(outside.exception).lower())
        with self.assertRaises(PlayRegionError):
            validate_region({"x": -1, "y": 0, "w": 20, "h": 16})
        with self.assertRaises(PlayRegionError):
            validate_region({"x": 0, "y": 40, "w": 90, "h": 16})
        with self.assertRaises(PlayRegionError):
            validate_region({"x": 0, "y": 0, "w": True, "h": 20})

    def test_per_game_override_does_not_change_the_others(self):
        apply_update({"x": 0, "y": 0, "w": 90, "h": 50})
        apply_update({"game": "pong", "x": 45, "y": 0, "w": 45, "h": 50})
        self.assertEqual(region_for_game("pong").as_dict(), {"x": 45, "y": 0, "w": 45, "h": 50})
        self.assertEqual(region_for_game("tetris").w, 90)
        self.assertEqual(region_for_game("life").h, 50)
        saved = public_settings("pong")
        self.assertTrue(saved["override"])
        self.assertEqual(saved["effective"]["x"], 45)
        apply_update({"games": {"life": {"x": 0, "y": 25, "w": 90, "h": 25}}})
        self.assertEqual(region_for_game("life").y, 25)
        self.assertEqual(region_for_game("pong").x, 45)
        apply_update({"game": "pong", "clear": True})
        self.assertEqual(region_for_game("pong").as_dict(), {"x": 0, "y": 0, "w": 90, "h": 50})
        self.assertEqual(region_for_game("life").h, 25)

    def test_region_is_reloaded_from_disk(self):
        apply_update({"x": 0, "y": 0, "w": 60, "h": 34})
        path = Path(self.tmp.name) / "play_region.json"
        set_settings_path(path)
        doc = load_settings()
        self.assertEqual(doc["w"], 60)
        self.assertEqual(doc["h"], 34)
        self.assertEqual(doc["games"], {})

    def test_corrupt_file_falls_back_to_the_full_wall(self):
        path = Path(self.tmp.name) / "play_region.json"
        path.write_text("{not json", encoding="utf-8")
        set_settings_path(path)
        self.assertEqual(region_for_game(None).as_dict(), {"x": 0, "y": 0, "w": 90, "h": 50})

    def test_rejected_update_keeps_the_saved_region(self):
        apply_update({"x": 0, "y": 0, "w": 90, "h": 50})
        with self.assertRaises(PlayRegionError):
            apply_update({"x": 20})
        self.assertEqual(load_settings()["x"], 0)
        self.assertEqual(load_settings()["w"], 90)

    def test_composite_leaves_pixels_outside_the_region_at_zero(self):
        game = [[(255, 0, 0) for _ in range(2)] for _ in range(2)]
        region = validate_region({"x": 0, "y": 0, "w": 20, "h": 16})
        wall = composite_frame(game, region)
        self.assertEqual(len(wall), WALL_H)
        self.assertEqual(len(wall[0]), WALL_W)
        self.assertEqual(wall[0][2], (255, 0, 0))
        self.assertEqual(wall[0][0], (0, 0, 0))
        for y in range(WALL_H):
            for x in range(WALL_W):
                if not region.contains(x, y):
                    self.assertEqual(wall[y][x], (0, 0, 0))

    def test_letterbox_inside_a_half_wall_stays_dark(self):
        game = [[(0, 40, 10) for _ in range(90)] for _ in range(50)]
        region = validate_region(presets()["left"])
        wall = composite_frame(game, region)
        for y in range(WALL_H):
            for x in range(45, WALL_W):
                self.assertEqual(wall[y][x], (0, 0, 0))
        self.assertEqual(wall[0][0], (0, 0, 0))
        self.assertEqual(wall[12][0], (0, 40, 10))

    def test_preview_outline_is_dark_outside_the_region(self):
        region = validate_region(presets()["bottom"])
        frame = preview_frame(region)
        self.assertNotEqual(frame[region.y][region.x], (0, 0, 0))
        self.assertEqual(frame[0][0], (0, 0, 0))
        for y in range(WALL_H):
            for x in range(WALL_W):
                if not region.contains(x, y):
                    self.assertEqual(frame[y][x], (0, 0, 0))

    def test_tetris_strip_and_pong_court_stay_inside_the_region(self):
        region = validate_region({"x": 10, "y": 4, "w": 40, "h": 30})
        width, height = strip_size(4, 90)
        self.assertGreaterEqual(width, 22 * 4)
        tetris = [[(180, 0, 40) for _ in range(width)] for _ in range(height)]
        wall = composite_frame(tetris, region)
        self.assertEqual(len(wall), WALL_H)
        self.assertEqual(len(wall[0]), WALL_W)
        for y in range(WALL_H):
            for x in range(WALL_W):
                if not region.contains(x, y):
                    self.assertEqual(wall[y][x], (0, 0, 0))
        pong = [[(0, 40, 180) for _ in range(WALL_W)] for _ in range(WALL_H)]
        pong_wall = composite_frame(pong, region)
        for y in range(WALL_H):
            for x in range(WALL_W):
                if not region.contains(x, y):
                    self.assertEqual(pong_wall[y][x], (0, 0, 0))
        dx, dy, dw, dh = fit_rect(region, WALL_W, WALL_H)
        self.assertGreater(dw, 0)
        self.assertGreater(dh, 0)
        self.assertNotEqual(pong_wall[dy + dh // 2][dx + dw // 2], (0, 0, 0))

    def test_preview_is_refused_while_a_game_or_video_is_active(self):
        self.assertTrue(preview_is_allowed(False, {"tetris": 0, "pong": 0, "life": 0}))
        self.assertFalse(preview_is_allowed(True, {"pong": 0}))
        self.assertFalse(preview_is_allowed(False, {"pong": 1}))
        self.assertFalse(preview_is_allowed(False, {"life": 2}))

    def test_preview_path_returns_to_idle_off_and_does_not_login(self):
        text = API.read_text(encoding="utf-8")
        show = ast.get_source_segment(text, _function(API, "_show_region_preview"))
        stop = ast.get_source_segment(text, _function(API, "_stop_region_preview"))
        region_src = (ROOT / "play_region.py").read_text(encoding="utf-8")
        for segment in (show, stop, region_src):
            self.assertNotIn("/xled/v1/login", segment)
            self.assertNotIn("/xled/v1/verify", segment)
            self.assertNotIn("/xled/v1/led/mode", segment)
            self.assertNotIn('{"value":"1"}', segment)
        self.assertIn("acquire_overlay", _calls(_function(API, "_show_region_preview")))
        self.assertNotIn("_start_idle", _calls(_function(API, "_show_region_preview")))
        self.assertIn("_start_idle", _calls(_function(API, "_stop_region_preview")))
        self.assertIn("preview_is_allowed", _calls(_function(API, "_stop_region_preview")))
        self.assertNotIn("acquire_overlay", _calls(_function(API, "_stop_region_preview")))
