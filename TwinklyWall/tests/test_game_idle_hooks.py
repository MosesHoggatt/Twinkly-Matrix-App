"""Wall-game idle handoff. Parses source; does not import the server."""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "main.py"


def _function(path: Path, name: str) -> ast.AST:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{name} not found in {path}")


def _call_names(fn: ast.AST) -> list:
    names = []
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute):
            names.append(func.attr)
        elif isinstance(func, ast.Name):
            names.append(func.id)
    return names


class IdleHookSourceTests(unittest.TestCase):
    def test_prepare_acquires_overlay_and_does_not_start_idle(self):
        prepare = _call_names(_function(MAIN, "_prepare_wall_for_game"))
        hold = _call_names(_function(MAIN, "_hold_game_overlay"))
        self.assertIn("_hold_game_overlay", prepare)
        self.assertIn("stop_current_playback", prepare)
        self.assertNotIn("_start_idle", prepare)
        self.assertNotIn("release_overlay", prepare)
        self.assertIn("acquire_overlay", hold)
        self.assertNotIn("release_overlay", hold)
        self.assertNotIn("_start_idle", hold)

    def test_return_resumes_idle_without_releasing_overlay(self):
        calls = _call_names(_function(MAIN, "_return_wall_to_idle"))
        self.assertIn("_start_idle", calls)
        self.assertNotIn("release_overlay", calls)
        self.assertNotIn("shutdown", calls)

    def test_game_runners_do_not_release_or_close_fpp(self):
        for name in ("run_tetris", "run_pong", "run_life", "run_invaders", "_run_realtime_game"):
            calls = _call_names(_function(MAIN, name))
            self.assertNotIn("release_overlay", calls, name)
            self.assertNotIn("shutdown", calls, name)
        self.assertIn("_return_wall_to_idle", _call_names(_function(MAIN, "run_tetris")))
        self.assertIn("_hold_game_overlay", _call_names(_function(MAIN, "run_tetris")))
        self.assertIn("_return_wall_to_idle", _call_names(_function(MAIN, "_run_realtime_game")))
        self.assertIn("_hold_game_overlay", _call_names(_function(MAIN, "_run_realtime_game")))
        invaders = _call_names(_function(MAIN, "run_invaders"))
        self.assertIn("_run_realtime_game", invaders)
        text = MAIN.read_text(encoding="utf-8")
        self.assertIn('"invaders": run_invaders', text)

    def test_monitor_closes_the_matrix_before_resuming_idle(self):
        fn = _function(MAIN, "_monitor_wall_games")
        calls = _call_names(fn)
        self.assertIn("_prepare_wall_for_game", calls)
        self.assertIn("_return_wall_to_idle", calls)
        self.assertIn("shutdown", calls)
        self.assertNotIn("release_overlay", calls)
        self.assertNotIn("_start_idle", calls)
        text = ast.get_source_segment(MAIN.read_text(encoding="utf-8"), fn)
        self.assertLess(text.index("matrix.shutdown()"), text.index("_return_wall_to_idle()"))
        self.assertLess(text.index("_prepare_wall_for_game(matrix)"), text.index("game_thread.start()"))

    def test_idle_comments_describe_idle_off(self):
        text = MAIN.read_text(encoding="utf-8")
        self.assertNotIn("1 Hz", text)
        self.assertNotIn("fppd stops sending", text)
        self.assertNotIn("lingering keepalive", text)
        self.assertNotIn("release_overlay", text)
        self.assertIn("idle-off", text)
