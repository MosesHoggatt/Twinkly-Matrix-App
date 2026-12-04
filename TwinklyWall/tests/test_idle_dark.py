"""Idle-dark and setup-sync regressions.

These checks do not import api_server (that pulls in the Pi app). They parse
the sources and exercise FPPOutput.set_dark with a stand-in mapping module.
"""

import ast
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
API = ROOT / "api_server.py"
FPP = ROOT / "dotmatrix" / "fpp_output.py"
SETUP = REPO / "setup_fpp.sh"
UNIT = REPO / "twinklywall.service"
UNIT_APP = ROOT / "twinklywall.service"
HELPER = ROOT / "ensure_fpp_ready.sh"


def _function(path: Path, name: str) -> ast.AST:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{name} not found in {path}")


def _call_names(fn: ast.AST) -> list:
    names = []
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Attribute):
            names.append(node.func.attr)
        elif isinstance(node.func, ast.Name):
            names.append(node.func.id)
    return names


def _load_fpp_output():
    pkg = types.ModuleType("dotmatrix")
    pkg.__path__ = [str(ROOT / "dotmatrix")]
    pkg.__package__ = "dotmatrix"
    mapping = types.ModuleType("dotmatrix.light_wall_mapping")
    mapping.load_light_wall_mapping = lambda: {}
    sys.modules["dotmatrix"] = pkg
    sys.modules["dotmatrix.light_wall_mapping"] = mapping
    spec = importlib.util.spec_from_file_location(
        "dotmatrix.fpp_output",
        FPP,
    )
    module = importlib.util.module_from_spec(spec)
    module.__package__ = "dotmatrix"
    sys.modules["dotmatrix.fpp_output"] = module
    spec.loader.exec_module(module)
    return module


class IdleDarkSourceTests(unittest.TestCase):
    def test_start_idle_is_idle_off_not_a_hold(self):
        fn = _function(API, "_start_idle")
        calls = _call_names(fn)
        text = ast.get_source_segment(API.read_text(encoding="utf-8"), fn)
        self.assertIn("start_idle", calls)
        self.assertNotIn("set_dark", calls)
        self.assertNotIn("release_overlay", calls)
        self.assertIn("initialize_matrix", calls)
        self.assertNotIn("urllib", text)
        self.assertNotIn("twinkly_controller", text)
        self.assertNotIn("1 Hz", text)
        self.assertNotIn("urlopen", text)

    def test_cleanup_ends_idle_off_without_a_permanent_at_hold(self):
        fn = _function(API, "cleanup")
        calls = _call_names(fn)
        text = ast.get_source_segment(API.read_text(encoding="utf-8"), fn)
        self.assertIn("set_dark", calls)
        self.assertNotIn("start_idle", calls)
        self.assertNotIn("release_overlay", calls)
        self.assertNotIn("1 Hz", text)
        self.assertNotIn("urlopen", text)

    def test_init_does_not_force_overlay_off(self):
        src = _function(FPP, "_initialize_memory_map")
        text = ast.get_source_segment(FPP.read_text(encoding="utf-8"), src)
        self.assertNotIn("_enable_overlay_state", text)


class SetupSyncSourceTests(unittest.TestCase):
    def test_reset_is_after_backup_and_skipped_when_dirty(self):
        text = SETUP.read_text(encoding="utf-8")
        import re
        self.assertEqual(len(re.findall(r"(?m)^\s*git clean\b", text)), 0)
        self.assertIn("Sync was skipped because of local deployed changes", text)
        self.assertIn('git status --porcelain --untracked-files=no', text)
        self.assertIn("/home/fpp/media/bak_", text)
        backup_at = text.index('cp -a "$TREE_SRC" "$BACKUP_DIR"')
        reset_at = text.index("\n            git reset --hard origin/master\n")
        self.assertLess(backup_at, reset_at)
        self.assertEqual(len(re.findall(r"(?m)^\s*git reset --hard\b", text)), 1)
        self.assertIn("git fetch origin master", text)

    def test_service_waits_for_fppd_without_restarting_it(self):
        self.assertEqual(UNIT.read_text(encoding="utf-8"), UNIT_APP.read_text(encoding="utf-8"))
        for path in (UNIT, UNIT_APP):
            text = path.read_text(encoding="utf-8")
            self.assertIn("After=network.target fppd.service", text)
            self.assertIn("Wants=fppd.service", text)
            self.assertIn("User=fpp", text)
            self.assertIn("KillSignal=SIGINT", text)
            self.assertIn("Restart=always", text)
            self.assertIn("ensure_fpp_ready.sh", text)
            self.assertNotIn("reboot", text.lower())
        helper = HELPER.read_text(encoding="utf-8")
        self.assertIn("systemctl is-active --quiet fppd", helper)
        self.assertIn("chmod 666", helper)
        self.assertIn("/dev/shm/FPP-Model-Data-Light_Wall", helper)
        self.assertIn("/dev/shm/FPP-PixelOverlay-Light_Wall", helper)
        self.assertNotIn("alwaysTransmit", helper)
        self.assertNotIn('{"value":"1"}', helper)
        self.assertNotIn("systemctl restart", helper)
        self.assertNotIn("rm ", helper)
        self.assertNotRegex(helper, r"(?m)^\s*(sudo\s+)?reboot\b")

    def test_setup_does_not_force_always_transmit_on(self):
        text = SETUP.read_text(encoding="utf-8")
        self.assertNotIn('{"value":"1"}', text)
        self.assertNotIn('alwaysTransmit = "1"', text)
        self.assertNotIn("setSetting alwaysTransmit", text)
        self.assertNotIn("Always Transmit is OFF", text)
        self.assertNotIn("alwaysTransmit: enabled", text)
        self.assertIn("alwaysTransmit is intentionally left unchanged", text)
        self.assertNotIn("1 Hz", text)
        self.assertNotIn("idle keepalive owns the rate", text)
        self.assertIn("/home/fpp/media/bak_", text)
        self.assertIn("Sync was skipped because of local deployed changes", text)


class SetDarkTests(unittest.TestCase):
    def setUp(self):
        self.mod = _load_fpp_output()
        self.calls = []

        def fake_urlopen(req, timeout=5):
            self.calls.append((req.full_url, req.get_method(), req.data))

            class Resp:
                def read(self):
                    return b'{"Status":"OK"}'

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            return Resp()

        self.mod.urllib.request.urlopen = fake_urlopen
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _stop(self, fpp):
        try:
            fpp.close()
        except Exception:
            pass
        for name in ("_keepalive_thread", "_idle_thread"):
            thread = getattr(fpp, name, None)
            if thread is not None and thread.is_alive():
                thread.join(timeout=3)

    def _overlay_bodies(self, calls):
        bodies = []
        for url, _method, body in calls:
            if body and b'"State"' in body and "overlays/model" in url:
                bodies.append(body)
        return bodies

    def test_set_dark_zeros_mmap_and_puts_state_0_when_control_shm_missing(self):
        path = os.path.join(self.tmp.name, "FPP-Model-Data-Light_Wall")
        size = 2 * 2 * 3
        with open(path, "wb") as handle:
            handle.write(b"\xff" * size)
        fpp = self.mod.FPPOutput(width=2, height=2, mapping_file=path, gamma=None)
        self.addCleanup(lambda: self._stop(fpp))
        self.calls.clear()  # init must not PUT overlay state
        fpp.set_dark()
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), b"\x00" * size)
        states = self._overlay_bodies(self.calls)
        self.assertTrue(states)
        self.assertIn(b'"State": 0', states[-1])
        self.assertFalse(any(b'"State": 3' in body for body in states))
        at = [body for url, _method, body in self.calls if "alwaysTransmit" in url]
        self.assertEqual(at, [b"0"])
        keepalive = fpp._keepalive_thread
        self.assertTrue(keepalive is None or not keepalive.is_alive())
        self.assertFalse(any("xled" in url for url, _m, _b in self.calls))
        self._stop(fpp)

    def test_set_dark_file_fallback_does_not_extend_shm(self):
        path = os.path.join(self.tmp.name, "FPP-Model-Data-Light_Wall")
        size = 2 * 2 * 3
        with open(path, "wb") as handle:
            handle.write(b"\xff" * size)
        fpp = self.mod.FPPOutput(width=2, height=2, mapping_file=path, gamma=None)
        self.addCleanup(lambda: self._stop(fpp))
        short = os.path.join(self.tmp.name, "short-model")
        with open(short, "wb") as handle:
            handle.write(b"\xff" * 4)
        original_map = fpp.memory_map
        fpp.memory_map = None
        self.addCleanup(original_map.close)
        fpp._mapping_file = short
        fpp.set_dark()
        with open(short, "rb") as handle:
            data = handle.read()
        self.assertEqual(data, b"\x00" * 4)
        self._stop(fpp)

    def test_fpp_output_idle_path_has_no_xled_login(self):
        text = FPP.read_text(encoding="utf-8")
        self.assertNotIn("/xled/v1/login", text)
        self.assertNotIn("xled", text)
        self.assertNotIn("def _idle_loop", text)
        self.assertNotIn("def _start_idle_pulse", text)
        idle = ast.get_source_segment(text, _function(FPP, "start_idle"))
        publish = ast.get_source_segment(text, _function(FPP, "_publish_idle_off"))
        self.assertNotIn("set_dark", idle)
        self.assertNotIn("_start_idle_pulse", idle)
        self.assertNotIn("_start_overlay_keepalive", idle)
        self.assertIn("_publish_idle_off", idle)
        self.assertIn("_set_always_transmit(False)", publish)
        self.assertNotIn("_set_always_transmit(True)", publish)
        self.assertIn("_zero_mmap", publish)
        self.assertIn("_enable_overlay_state(state=0", publish)
        self.assertNotIn("_start_overlay_keepalive", publish)
        self.assertNotIn("_start_idle_pulse", publish)
        acquire = ast.get_source_segment(text, _function(FPP, "acquire_overlay"))
        self.assertIn("_start_overlay_keepalive", acquire)
        self.assertIn("_join_idle", acquire)
        self.assertIn("_enable_overlay_state(state=3)", acquire)
        self.assertNotIn("_set_always_transmit(True)", acquire)
        self.assertNotIn("xled", acquire)
        hold = ast.get_source_segment(text, _function(FPP, "set_dark"))
        self.assertIn("_publish_idle_off", hold)
        self.assertNotIn("_set_always_transmit(True)", hold)
        self.assertNotIn("_start_overlay_keepalive", hold)
        self.assertNotIn("_start_idle_pulse", hold)

    def test_start_idle_sets_at_off_overlay_0_and_does_not_pulse(self):
        path = os.path.join(self.tmp.name, "FPP-Model-Data-Light_Wall")
        size = 2 * 2 * 3
        with open(path, "wb") as handle:
            handle.write(b"\xff" * size)
        fpp = self.mod.FPPOutput(width=2, height=2, mapping_file=path, gamma=None)
        self.addCleanup(lambda: self._stop(fpp))
        self.calls.clear()
        fpp.start_idle()
        states = self._overlay_bodies(self.calls)
        self.assertTrue(states)
        self.assertIn(b'"State": 0', states[-1])
        self.assertFalse(any(b'"State": 3' in body for body in states))
        at = [body for url, _method, body in self.calls if "alwaysTransmit" in url]
        self.assertEqual(at, [b"0"])
        self.assertTrue(fpp._idle_thread is None or not fpp._idle_thread.is_alive())
        keepalive = fpp._keepalive_thread
        self.assertTrue(keepalive is None or not keepalive.is_alive())
        self.assertFalse(any("xled" in url for url, _m, _b in self.calls))
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), b"\x00" * size)
        mark = len(self.calls)
        time.sleep(1.2)
        self.assertEqual(len(self.calls), mark)
        self._stop(fpp)

    def test_leaving_content_holds_black_then_idle_off(self):
        path = os.path.join(self.tmp.name, "FPP-Model-Data-Light_Wall")
        size = 2 * 2 * 3
        with open(path, "wb") as handle:
            handle.write(b"\xff" * size)
        fpp = self.mod.FPPOutput(width=2, height=2, mapping_file=path, gamma=None)
        self.addCleanup(lambda: self._stop(fpp))
        self.calls.clear()
        fpp.acquire_overlay()
        with open(path, "r+b") as handle:
            handle.write(b"\xff" * size)
            handle.flush()
        self.calls.clear()
        fpp.start_idle()
        states = self._overlay_bodies(self.calls)
        self.assertGreaterEqual(len(states), 2)
        self.assertIn(b'"State": 3', states[0])
        self.assertIn(b'"State": 0', states[-1])
        at = [body for url, _method, body in self.calls if "alwaysTransmit" in url]
        self.assertEqual(at, [b"0"])
        self.assertTrue(fpp._idle_thread is None or not fpp._idle_thread.is_alive())
        keepalive = fpp._keepalive_thread
        self.assertTrue(keepalive is None or not keepalive.is_alive())
        self.assertFalse(any("xled" in url for url, _m, _b in self.calls))
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), b"\x00" * size)
        mark = len(self.calls)
        time.sleep(1.2)
        self.assertEqual(len(self.calls), mark)
        self._stop(fpp)

    def test_acquire_overlay_holds_state_3_and_does_not_login(self):
        path = os.path.join(self.tmp.name, "FPP-Model-Data-Light_Wall")
        size = 2 * 2 * 3
        with open(path, "wb") as handle:
            handle.write(b"\xff" * size)
        fpp = self.mod.FPPOutput(width=2, height=2, mapping_file=path, gamma=None)
        self.addCleanup(lambda: self._stop(fpp))
        self.calls.clear()
        fpp.start_idle()
        fpp.acquire_overlay()
        mark = len(self.calls)
        self.assertTrue(fpp._keepalive_thread.is_alive())
        self.assertTrue(fpp._idle_thread is None or not fpp._idle_thread.is_alive())
        time.sleep(1.2)
        for url, _method, body in self.calls[mark:]:
            if body and b'"State"' in body:
                self.assertNotIn(b'"State": 0', body)
        states = self._overlay_bodies(self.calls)
        self.assertTrue(states)
        self.assertIn(b'"State": 3', states[-1])
        for url, _method, body in self.calls:
            self.assertNotIn("xled", url)
            if "alwaysTransmit" in url:
                self.assertEqual(body, b"0")
        self._stop(fpp)

    def test_other_fpp_output_acquire_stops_idle_and_holds_state_3(self):
        """Tetris opens its own FPPOutput; that acquire must end idle-off."""
        size = 2 * 2 * 3
        idle_path = os.path.join(self.tmp.name, "FPP-Model-Data-Light_Wall")
        game_path = os.path.join(self.tmp.name, "FPP-Model-Data-Game")
        for path in (idle_path, game_path):
            with open(path, "wb") as handle:
                handle.write(b"\xff" * size)
        idle = self.mod.FPPOutput(width=2, height=2, mapping_file=idle_path, gamma=None)
        game = self.mod.FPPOutput(width=2, height=2, mapping_file=game_path, gamma=None)
        self.addCleanup(lambda: self._stop(idle))
        self.addCleanup(lambda: self._stop(game))
        self.calls.clear()
        idle.start_idle()
        game.acquire_overlay()
        mark = len(self.calls)
        self.assertTrue(game._keepalive_thread.is_alive())
        self.assertTrue(idle._idle_thread is None or not idle._idle_thread.is_alive())
        time.sleep(1.2)
        for _url, _method, body in self.calls[mark:]:
            if body and b'"State"' in body:
                self.assertNotIn(b'"State": 0', body)
        self.assertFalse(any("xled" in url for url, _m, _b in self.calls))
        self._stop(game)
        self._stop(idle)

    def test_set_dark_black_then_idle_off_without_permanent_at_hold(self):
        path = os.path.join(self.tmp.name, "FPP-Model-Data-Light_Wall")
        size = 2 * 2 * 3
        with open(path, "wb") as handle:
            handle.write(b"\xff" * size)
        fpp = self.mod.FPPOutput(width=2, height=2, mapping_file=path, gamma=None)
        self.addCleanup(lambda: self._stop(fpp))
        self.calls.clear()
        fpp.acquire_overlay()
        with open(path, "r+b") as handle:
            handle.write(b"\xff" * size)
            handle.flush()
        self.calls.clear()
        fpp.set_dark()
        mark = len(self.calls)
        states = self._overlay_bodies(self.calls)
        self.assertGreaterEqual(len(states), 2)
        self.assertIn(b'"State": 3', states[0])
        self.assertIn(b'"State": 0', states[-1])
        at = [body for url, _method, body in self.calls if "alwaysTransmit" in url]
        self.assertEqual(at, [b"0"])
        keepalive = fpp._keepalive_thread
        self.assertTrue(keepalive is None or not keepalive.is_alive())
        self.assertTrue(fpp._idle_thread is None or not fpp._idle_thread.is_alive())
        time.sleep(1.2)
        self.assertEqual(len(self.calls), mark)
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), b"\x00" * size)
        self.assertFalse(any("xled" in url for url, _m, _b in self.calls))
        self._stop(fpp)


class GitDirtyGuardTests(unittest.TestCase):
    def test_tracked_dirty_blocks_reset_untracked_does_not(self):
        git = shutil.which("git")
        if not git:
            self.skipTest("git not installed")
        repo = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(repo, ignore_errors=True))
        env = os.environ.copy()
        env["GIT_AUTHOR_NAME"] = "test"
        env["GIT_AUTHOR_EMAIL"] = "test@example.com"
        env["GIT_COMMITTER_NAME"] = "test"
        env["GIT_COMMITTER_EMAIL"] = "test@example.com"

        def run(*args):
            subprocess.run([git, *args], cwd=repo, env=env, check=True, capture_output=True)

        run("init")
        tracked = Path(repo) / "api_server.py"
        tracked.write_text("v1\n", encoding="utf-8")
        run("add", "api_server.py")
        run("commit", "-m", "base")

        def dirty():
            out = subprocess.run(
                [git, "status", "--porcelain", "--untracked-files=no"],
                cwd=repo,
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            return out.stdout.strip()

        self.assertEqual(dirty(), "")
        (Path(repo) / "youtube_clip.py").write_text("untracked\n", encoding="utf-8")
        self.assertEqual(dirty(), "")
        tracked.write_text("v2\n", encoding="utf-8")
        self.assertNotEqual(dirty(), "")


if __name__ == "__main__":
    unittest.main()
