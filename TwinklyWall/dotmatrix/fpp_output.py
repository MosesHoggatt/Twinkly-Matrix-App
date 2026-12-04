"""FPP (Falcon Player Protocol) output handling with numpy-optimized path."""

import json
import mmap
import os
import threading
import time
import urllib.request

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False

from .light_wall_mapping import load_light_wall_mapping

# fppd overlay state and Always Transmit are global. Tetris opens a second
# FPPOutput, so idle-off and the content keepalive share one mode.
_mode_lock = threading.Lock()
_output_mode = "off"  # off | idle | content
_idle_stop = threading.Event()
_idle_thread = None
_content_stop = threading.Event()
_content_thread = None

# One fppd output cycle (~25 ms). Used only to let a zeroed mmap be sampled
# before overlay state 0 and Always Transmit off, so the wind-down is black.
BLACK_FRAME_HOLD_S = 0.05


class FPPOutput:
    """Handles FPP memory-mapped output with optional numpy fast path."""

    def __init__(self, width, height, mapping_file="/dev/shm/FPP-Model-Data-Light_Wall", color_order="RGB", gamma=None, channel_gains=(1.0, 1.0, 1.0)):
        self.width = width
        self.height = height
        self.buffer_size = width * height * 3
        self.buffer = bytearray(self.buffer_size)
        self._mapping_file = mapping_file
        self.memory_map = None
        self.file_handle = None
        self.routing_table = {}
        self._fast_dest = None  # numpy-optimized destination indices
        self._fast_src = None   # numpy-optimized source indices (flattened)
        self._buffer_view = None  # numpy view over self.buffer for vectorized writes
        # Output color correction and channel order
        self.color_order = (color_order or "RGB").upper()
        self.gamma = float(gamma) if (gamma is not None) else None
        self.channel_gains = channel_gains if channel_gains else (1.0, 1.0, 1.0)
        # Precompute channel order indices
        self._channel_idx = self._make_channel_indices(self.color_order)

        # Derive the overlay model name from the mmap file path
        # e.g. "/dev/shm/FPP-Model-Data-Light_Wall" → "Light_Wall"
        basename = os.path.basename(mapping_file)
        prefix = "FPP-Model-Data-"
        self._overlay_model_name = basename[len(prefix):] if basename.startswith(prefix) else "Light_Wall"
        self._keepalive_stop = _content_stop
        self._keepalive_thread = None
        self._idle_stop = _idle_stop
        self._idle_thread = None

        # Load mapping and initialize
        self.mapping = load_light_wall_mapping()
        self._initialize_memory_map(mapping_file)
        self._build_routing_table()

    def _make_channel_indices(self, order):
        lookup = {
            'RGB': (0, 1, 2),
            'RBG': (0, 2, 1),
            'GRB': (1, 0, 2),
            'GBR': (1, 2, 0),
            'BRG': (2, 0, 1),
            'BGR': (2, 1, 0),
        }
        return lookup.get(order, (0, 1, 2))

    def _apply_correction_numpy(self, arr_uint8):
        # arr_uint8: N x 3 uint8
        if self.gamma is None and self.channel_gains == (1.0, 1.0, 1.0) and self._channel_idx == (0, 1, 2):
            return arr_uint8
        arr = arr_uint8.astype(np.float32, copy=False)
        if self.channel_gains != (1.0, 1.0, 1.0):
            gains = np.array(self.channel_gains, dtype=np.float32)
            arr = arr * gains
        if self.gamma is not None and abs(self.gamma - 1.0) > 1e-3:
            arr = np.power(np.clip(arr, 0, 255) / 255.0, self.gamma) * 255.0
        arr = np.clip(arr, 0, 255)
        arr = arr.astype(np.uint8)
        i0, i1, i2 = self._channel_idx
        if (i0, i1, i2) != (0, 1, 2):
            arr = arr[:, [i0, i1, i2]]
        return arr

    def _apply_correction_tuple(self, r, g, b):
        # Lightweight path for non-numpy writers
        if self._channel_idx != (0,1,2):
            order = [r, g, b]
            r, g, b = order[self._channel_idx[0]], order[self._channel_idx[1]], order[self._channel_idx[2]]
        if self.channel_gains != (1.0, 1.0, 1.0) or (self.gamma is not None and abs(self.gamma - 1.0) > 1e-3):
            rf = r * self.channel_gains[0]
            gf = g * self.channel_gains[1]
            bf = b * self.channel_gains[2]
            if self.gamma is not None and abs(self.gamma - 1.0) > 1e-3:
                rf = (max(0.0, min(255.0, rf)) / 255.0) ** self.gamma * 255.0
                gf = (max(0.0, min(255.0, gf)) / 255.0) ** self.gamma * 255.0
                bf = (max(0.0, min(255.0, bf)) / 255.0) ** self.gamma * 255.0
            r, g, b = int(max(0, min(255, round(rf)))), int(max(0, min(255, round(gf)))), int(max(0, min(255, round(bf))))
        return r, g, b

    def _initialize_memory_map(self, fpp_file):
        """Initialize memory-mapped file for FPP output.
        
        IMPORTANT: The SHM file must be created by fppd (via shm_open).
        If we create it first with wrong ownership/permissions, fppd's
        shm_open gets 'Permission denied' and it falls back to a private
        buffer — sending zero pixel data to controllers (lights dark).
        """
        try:
            print(f"[FPP_INIT] ========================================", flush=True)
            print(f"[FPP_INIT] Initializing memory map for: {fpp_file}", flush=True)
            print(f"[FPP_INIT] Buffer size: {self.buffer_size} bytes ({self.width}x{self.height}x3)", flush=True)
            
            if not os.path.exists(fpp_file):
                print(f"[FPP_INIT] ❌ SHM file does not exist: {fpp_file}", flush=True)
                print(f"[FPP_INIT] fppd must create this file — do NOT create it from Python", flush=True)
                print(f"[FPP_INIT] Fix: sudo systemctl restart fppd", flush=True)
                # Wait briefly in case fppd is still starting up
                import time
                for _retry in range(10):
                    time.sleep(1)
                    if os.path.exists(fpp_file):
                        print(f"[FPP_INIT] ✅ SHM file appeared after {_retry + 1}s", flush=True)
                        break
                else:
                    print(f"[FPP_INIT] ❌ SHM file never appeared — fppd not running?", flush=True)
                    self._cleanup()
                    return
            
            file_size = os.path.getsize(fpp_file)
            if file_size != self.buffer_size:
                print(f"[FPP_INIT] ⚠️  SHM file size mismatch: {file_size} != {self.buffer_size}", flush=True)
                print(f"[FPP_INIT] Proceeding with existing file (fppd owns it)", flush=True)
            else:
                print(f"[FPP_INIT] mmap file exists with correct size", flush=True)

            self.file_handle = open(fpp_file, 'r+b')
            self.memory_map = mmap.mmap(self.file_handle.fileno(), self.buffer_size)
            print(f"[FPP_INIT] Memory map created successfully", flush=True)
            print(f"[FPP_INIT] ========================================", flush=True)
            # Do not force overlay state here. Idle is overlay 0 and Always
            # Transmit off (start_idle). Content holds state 3 (acquire_overlay).
        except PermissionError:
            print(f"FPP Error: Permission denied accessing {fpp_file}")
            print(f"Fix: sudo chmod 666 {fpp_file}")
            self._cleanup()
        except Exception as e:
            print(f"FPP Error: {e}")
            self._cleanup()

    def _enable_overlay_state(self, model_name=None, state=3, attempts=3, timeout=5):
        """Enable the Pixel Overlay Model to always transmit (state 3).

        Uses two complementary approaches:
          1. Write directly to FPP's SHM control block (/dev/shm/FPP-PixelOverlay-<name>)
             which fppd reads in real time — most reliable path.
          2. HTTP PUT to FPP's API as a secondary trigger.
        """
        if model_name is None:
            model_name = getattr(self, '_overlay_model_name', 'Light_Wall')

        # ── Path 1: direct SHM control-block write (fast path) ────────────────
        # FPP stores the overlay state as a 4-byte little-endian int32
        # (isActive) at offset 0 of /dev/shm/FPP-PixelOverlay-<SafeName>.
        # When this succeeds we return immediately — no HTTP needed.
        import struct
        control_file = f"/dev/shm/FPP-PixelOverlay-{model_name}"
        if os.path.exists(control_file):
            try:
                with open(control_file, 'r+b') as cf:
                    cf.seek(0)
                    cf.write(struct.pack('<i', state))
                    cf.flush()
                print(f"[FPP_OVERLAY] Wrote isActive={state} directly to {control_file}", flush=True)
                return True  # SHM write succeeded — skip slow HTTP round-trip
            except Exception as e:
                print(f"[FPP_OVERLAY] Control block direct write failed: {e}", flush=True)
        else:
            # List what FPP SHM files do exist the first time (one-shot diagnostic)
            if not getattr(self, '_shm_listed', False):
                self._shm_listed = True
                try:
                    import glob
                    shm_files = glob.glob('/dev/shm/FPP-*')
                    print(f"[FPP_OVERLAY] {control_file} not found. Available FPP SHM files: {shm_files}", flush=True)
                except Exception:
                    pass

        # ── Path 2: HTTP PUT to FPP API (fallback when SHM write failed) ────────
        url_set = f"http://localhost/api/overlays/model/{model_name}/state"
        max_attempts = attempts if attempts and attempts > 0 else 1
        for attempt in range(1, max_attempts + 1):
            try:
                data = json.dumps({"State": state}).encode('utf-8')
                req = urllib.request.Request(url_set, data=data, method='PUT')
                req.add_header('Content-Type', 'application/json')
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    put_body = json.loads(resp.read().decode('utf-8'))
                if put_body.get('Status') == 'OK':
                    print(f"[FPP_OVERLAY] HTTP PUT accepted: overlay '{model_name}' state {state}", flush=True)
                    return True
                else:
                    print(f"[FPP_OVERLAY] attempt {attempt}/{max_attempts}: PUT returned: {put_body}", flush=True)
            except Exception as e:
                print(f"[FPP_OVERLAY] attempt {attempt}/{max_attempts}: PUT failed: {e}", flush=True)
            if attempt < max_attempts:
                import time as _t; _t.sleep(1)

        print(f"[FPP_OVERLAY] WARNING: both SHM write and HTTP PUT failed for overlay state {state}", flush=True)
        return False

    def _set_always_transmit(self, enabled: bool) -> bool:
        """PUT FPP alwaysTransmit. Does not talk to Twinkly."""
        value = "1" if enabled else "0"
        url = "http://127.0.0.1/api/settings/alwaysTransmit"
        try:
            # FPP stores the raw body as the setting; {"value":"1"} is NOT int 1.
            data = value.encode("utf-8")
            req = urllib.request.Request(url, data=data, method="PUT")
            req.add_header("Content-Type", "application/json")
            with urllib.request.urlopen(req, timeout=2) as resp:
                resp.read()
            print(f"[FPP_OVERLAY] alwaysTransmit={value}", flush=True)
            return True
        except Exception as e:
            print(f"[FPP_OVERLAY] alwaysTransmit={value} failed: {e}", flush=True)
            return False

    def _zero_mmap(self) -> bool:
        """Zero existing model-data bytes. Do not create or extend SHM."""
        if self.memory_map:
            try:
                self.memory_map.seek(0)
                self.memory_map.write(b"\x00" * self.buffer_size)
                self.memory_map.flush()
                return True
            except Exception as e:
                print(f"[FPP_OVERLAY] mmap zero failed: {e}", flush=True)
                return False
        path = getattr(self, "_mapping_file", None)
        if path and os.path.exists(path):
            try:
                with open(path, "r+b") as mf:
                    n = min(os.path.getsize(path), self.buffer_size)
                    if n:
                        mf.seek(0)
                        mf.write(b"\x00" * n)
                        mf.flush()
                        return True
            except Exception as e:
                print(f"[FPP_OVERLAY] file zero failed: {e}", flush=True)
        return False

    def _join_idle(self):
        """Stop a leftover idle thread. Does not change overlay state by itself."""
        global _idle_thread
        _idle_stop.set()
        thread = _idle_thread
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=3)
        if _idle_thread is thread and (thread is None or not thread.is_alive()):
            _idle_thread = None
        self._idle_thread = _idle_thread

    def _stop_content_keepalive(self):
        """Stop the continuous state-3 re-PUT thread."""
        global _content_thread
        _content_stop.set()
        thread = _content_thread
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=2)
        if _content_thread is thread and (thread is None or not thread.is_alive()):
            _content_thread = None
        self._keepalive_thread = _content_thread

    def _idle_mode(self) -> bool:
        with _mode_lock:
            return _output_mode == "idle"

    def _publish_idle_off(self, hold_black: bool) -> bool:
        """Zero the mmap, then Always Transmit off and overlay state 0.

        No pulser and no state-3 keepalive. Does not turn Always Transmit on
        and does not call Twinkly. When *hold_black* is true (leaving content),
        overlay state 3 is re-asserted for one output cycle so the last frames
        fppd sends are black, then state 0 lets the output thread exit and
        StoppingOutput set mode off. A cold start does not enable the overlay,
        so an already-stopped thread is not logged back in.
        """
        self._join_idle()
        self._stop_content_keepalive()
        zeroed = self._zero_mmap()
        if not self._idle_mode():
            return zeroed
        if hold_black:
            self._enable_overlay_state(state=3, attempts=1, timeout=2)
            if not self._idle_mode():
                return zeroed
        time.sleep(BLACK_FRAME_HOLD_S)
        if not self._idle_mode():
            return zeroed
        self._set_always_transmit(False)
        if not self._idle_mode():
            return zeroed
        self._enable_overlay_state(state=0, attempts=1, timeout=2)
        return zeroed

    def start_idle(self):
        """Idle-off: black mmap, Always Transmit raw 0, overlay state 0.

        Does not start a pulser. fppd's output thread can exit and
        StoppingOutput sets Twinkly mode off, so idle UDP drops to about
        zero. Leaving content holds one black frame first so the wind-down
        is not the last picture.
        """
        global _output_mode
        with _mode_lock:
            previous = _output_mode
            _output_mode = "idle"
        zeroed = self._publish_idle_off(hold_black=previous in ("content", "hold"))
        if zeroed:
            print("[FPP_OVERLAY] idle-off: mmap zero, alwaysTransmit=0, overlay state 0", flush=True)
        else:
            print("[FPP_OVERLAY] idle-off: alwaysTransmit=0, overlay state 0; mmap was not writable", flush=True)

    def acquire_overlay(self):
        """Hold overlay state 3 so fppd starts output and sets Twinkly mode rt.

        Stops idle-off. Always Transmit is left off; an active overlay is
        enough for forceOutput(). Does not log in to the controllers.
        """
        global _output_mode
        with _mode_lock:
            _output_mode = "content"
        self._join_idle()
        self._enable_overlay_state(state=3)
        self._start_overlay_keepalive(interval=2)
        print("[FPP_OVERLAY] Overlay acquired — full-rate state 3", flush=True)

    def set_dark(self):
        """Short restart-gap black, then the same idle-off as start_idle().

        Zeros the mmap and, if content was active, holds overlay state 3 for
        one output cycle so the last frames are black. Then Always Transmit
        off and overlay state 0, so fppd can set mode off and the wall stays
        dark with no traffic until the next process. Does not leave Always
        Transmit on and does not start a pulser or a state-3 keepalive.
        """
        global _output_mode
        with _mode_lock:
            previous = _output_mode
            _output_mode = "idle"
        zeroed = self._publish_idle_off(hold_black=previous in ("content", "hold"))
        if zeroed:
            print("[FPP_OVERLAY] set_dark: mmap zeroed, idle-off (AT off, overlay 0)", flush=True)
        else:
            print("[FPP_OVERLAY] set_dark: idle-off; mmap was not writable", flush=True)

    def release_overlay(self):
        """Same idle-off as start_idle: black mmap, AT off, overlay state 0."""
        global _output_mode
        with _mode_lock:
            previous = _output_mode
            _output_mode = "idle"
        self._publish_idle_off(hold_black=previous in ("content", "hold"))
        print("[FPP_OVERLAY] Overlay released — idle-off", flush=True)

    def _start_overlay_keepalive(self, interval: int = 2):
        """Re-assert overlay state 3 every *interval* seconds while content is active.

        fppd resets overlay isActive to 0 on some internal transitions.
        Idle does not use this: a continuous state-3 hold keeps the output
        thread running. The loop exits unless mode is content.
        """
        global _content_stop, _content_thread
        self._stop_content_keepalive()
        _content_stop = threading.Event()
        self._keepalive_stop = _content_stop
        period = float(interval)

        def _loop(stop_event, owner):
            while not stop_event.wait(period):
                with _mode_lock:
                    if _output_mode != "content":
                        return
                try:
                    owner._enable_overlay_state(state=3)
                except Exception:
                    pass

        thread = threading.Thread(
            target=_loop,
            args=(_content_stop, self),
            daemon=True,
            name="fpp-overlay-keepalive",
        )
        _content_thread = thread
        self._keepalive_thread = thread
        thread.start()

    def _build_routing_table(self):
        """Pre-compute routing from visual grid to FPP buffer positions.
        
        Maps visual canvas (50×90) to physical LED wall (99×90 with staggering).
        
        Stagger pattern (hexagonal):
        - Even columns (0,2,4...): physical_row = visual_row * 2
        - Odd columns (1,3,5...): physical_row = visual_row * 2 + 1
        
        This creates the staggered visual layout where odd columns are offset by 0.5 units.
        With 50 visual rows, this produces rows 0-98 (99 total) in the physical layout.
        The last visual row (49) for odd columns (row 99) wraps to row 97 to fit within bounds.
        """
        if not self.mapping:
            return

        dest_indices = []
        src_indices = []
        for visual_row in range(self.height):
            for visual_col in range(self.width):
                # Determine physical row based on column stagger
                if visual_col % 2 == 0:
                    # Even column (0, 2, 4...): maps to even physical rows
                    physical_row = visual_row * 2
                else:
                    # Odd column (1, 3, 5...): maps to odd physical rows (staggered)
                    physical_row = visual_row * 2 + 1
                
                # Clamp to valid range: last visual row for odd cols (row 99) → row 97
                if physical_row > 98:
                    physical_row = 97  # Last odd row
                
                physical_col = visual_col
                
                if (physical_row, physical_col) in self.mapping:
                    pixel_idx = self.mapping[(physical_row, physical_col)]
                    if 0 <= pixel_idx < 4500:
                        dest_indices.append(pixel_idx)
                        src_indices.append(visual_row * self.width + visual_col)
                        self.routing_table[(visual_row, visual_col)] = [pixel_idx * 3]

        if HAS_NUMPY and dest_indices:
            self._fast_dest = np.array(dest_indices, dtype=np.int32)
            self._fast_src = np.array(src_indices, dtype=np.int32)
            self._buffer_view = np.frombuffer(self.buffer, dtype=np.uint8).reshape(-1, 3)
            try:
                print(f"FPPOutput mapping entries: {len(self._fast_dest)}", flush=True)
                print(f"[FPP_ROUTING] dest_pixel range: {self._fast_dest.min()}–{self._fast_dest.max()}", flush=True)
                print(f"[FPP_ROUTING] src_pixel range:  {self._fast_src.min()}–{self._fast_src.max()}", flush=True)
                print(f"[FPP_ROUTING] gamma={self.gamma}, color_order={self.color_order}, channel_gains={self.channel_gains}", flush=True)
                # Show first few src→dest mappings so we can verify orientation
                for _i in range(min(4, len(self._fast_src))):
                    print(f"[FPP_ROUTING]   [{_i}] src={self._fast_src[_i]} (r{self._fast_src[_i]//self.width}c{self._fast_src[_i]%self.width}) → dest={self._fast_dest[_i]}", flush=True)
            except Exception:
                pass
        elif HAS_NUMPY:
            # Fallback to linear mapping when CSV mapping yields no entries
            total = self.width * self.height
            self._fast_dest = np.arange(total, dtype=np.int32)
            self._fast_src = np.arange(total, dtype=np.int32)
            self._buffer_view = np.frombuffer(self.buffer, dtype=np.uint8).reshape(-1, 3)
            try:
                print("[FPP_ROUTING] mapping empty — using linear fallback", flush=True)
                print(f"[FPP_ROUTING] gamma={self.gamma}, color_order={self.color_order}", flush=True)
            except Exception:
                pass

    def write(self, dot_colors):
        """Write color data to FPP buffer and flush to memory map."""
        if not self.memory_map:
            import sys
            print(f"[FPP_WRITE] ERROR: No memory map, cannot write to FPP buffer", flush=True, file=sys.stderr)
            return 0.0

        start = time.perf_counter()

        if HAS_NUMPY and isinstance(dot_colors, np.ndarray) and self._fast_dest is not None:
            colors_flat = dot_colors.reshape(-1, 3)
            selected = colors_flat[self._fast_src]
            corrected = self._apply_correction_numpy(selected)
            self._buffer_view[self._fast_dest] = corrected
        elif HAS_NUMPY and isinstance(dot_colors, np.ndarray):
            for (row, col), byte_indices in self.routing_table.items():
                pixel = dot_colors[row, col]
                r, g, b = int(pixel[0]), int(pixel[1]), int(pixel[2])
                r, g, b = self._apply_correction_tuple(r, g, b)
                for byte_idx in byte_indices:
                    self.buffer[byte_idx] = r
                    self.buffer[byte_idx + 1] = g
                    self.buffer[byte_idx + 2] = b
        else:
            for (row, col), byte_indices in self.routing_table.items():
                r, g, b = dot_colors[row][col]
                r, g, b = self._apply_correction_tuple(r, g, b)
                for byte_idx in byte_indices:
                    self.buffer[byte_idx] = r
                    self.buffer[byte_idx + 1] = g
                    self.buffer[byte_idx + 2] = b

        self.memory_map.seek(0)
        self.memory_map.write(self.buffer)
        # mmap.flush() is omitted: /dev/shm is coherent shared memory on Linux;
        # writes are immediately visible to other processes without msync.

        total_elapsed = time.perf_counter() - start

        # Pixel-level diagnostics: first 30 writes + every 100 thereafter
        if not hasattr(self, '_write_count'):
            self._write_count = 0
        self._write_count += 1
        _do_log = self._write_count <= 30 or self._write_count % 100 == 0
        if _do_log:
            sample = bytes(self.buffer[:12])
            if HAS_NUMPY:
                buf_arr = np.frombuffer(self.buffer, dtype=np.uint8)
                max_val = int(buf_arr.max())
                mean_val = float(buf_arr.mean())
                nonzero = int(np.count_nonzero(buf_arr))
                print(f"[FPP_WRITE] Frame #{self._write_count}: bytes0-11={sample.hex()} "
                      f"max={max_val} mean={mean_val:.1f} nonzero={nonzero}/{len(buf_arr)}", flush=True)
                # On the first frame, also read mmap back to verify data made it through
                if self._write_count == 1:
                    try:
                        self.memory_map.seek(0)
                        readback = bytes(self.memory_map.read(12))
                        match = readback == sample
                        print(f"[FPP_WRITE] mmap readback (frame 1): {readback.hex()} {'✅ matches' if match else '❌ MISMATCH!'}", flush=True)
                    except Exception as _rb_err:
                        print(f"[FPP_WRITE] mmap readback failed: {_rb_err}", flush=True)
            else:
                print(f"[FPP_WRITE] Frame #{self._write_count}: bytes0-11={sample.hex()}", flush=True)

        return total_elapsed * 1000

    def write_solid(self, r, g, b):
        """Write a solid color directly to the FPP buffer (bypasses mapping)."""
        if not self.memory_map:
            return 0.0
        start = time.perf_counter()
        rr, gg, bb = self._apply_correction_tuple(int(r), int(g), int(b))
        for i in range(0, self.buffer_size, 3):
            self.buffer[i] = rr
            self.buffer[i + 1] = gg
            self.buffer[i + 2] = bb
        self.memory_map.seek(0)
        self.memory_map.write(self.buffer)
        return (time.perf_counter() - start) * 1000

    def close(self):
        """Clean up resources."""
        self._cleanup()

    def _cleanup(self):
        # Stop threads only. cleanup()/set_dark() already published idle-off
        # (mmap black, Always Transmit off, overlay state 0).
        try:
            self._join_idle()
        except Exception:
            pass
        try:
            self._stop_content_keepalive()
        except Exception:
            pass
        if self.memory_map:
            self.memory_map.close()
            self.memory_map = None
        if self.file_handle:
            self.file_handle.close()
            self.file_handle = None
