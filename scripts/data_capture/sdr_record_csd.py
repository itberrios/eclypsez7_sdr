#!/usr/bin/env python3
"""
Live Dual-Channel Cross-Spectral Density (CSD) UDP Recorder for Eclypse Z7 / Zmod SDR.

Streams Option 3A UDP packets at line rate (~776 Mbps) using a two-thread
RX/DSP pipeline, reduces raw IQ into per-slice Hermitian cross-spectral matrices
(S11, S22, S12), and writes crash-safe binary .csd records + .json sidecar.

Example:
    python3 sdr_record_csd.py --fine-fft 16 --duration 90
    python3 sdr_record_csd.py --fine-fft 64 --slice-ms 19.2 --marker-source udp
"""

import argparse
import json
import math
import queue
import select
import signal
import socket
import struct
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np


# =============================================================================
# BINARY RECORD LAYOUT (Shared with dual_channel_analysis.py)
# =============================================================================
def make_csd_record_dtype(n_freq: int) -> np.dtype:
    """Fixed-size little-endian binary record for one cross-spectral time slice."""
    return np.dtype(
        [
            ("slice_idx", "<u4"),
            ("t_mono_s", "<f8"),
            ("t_epoch_s", "<f8"),
            ("valid_blocks", "<u4"),
            ("dropped_pkts", "<u4"),
            ("ch1_peak_i16", "<i2"),
            ("ch2_peak_i16", "<i2"),
            ("lag_corr", "<f4", (3,)),     # normalized |corr| at lags [-1, 0, +1]
            ("S11", "<f4", (n_freq,)),     # Ch1 auto-spectrum (linear power)
            ("S22", "<f4", (n_freq,)),     # Ch2 auto-spectrum (linear power)
            ("S12", "<c8", (n_freq,)),     # Cross-spectrum <X1 * X2*>
        ],
        align=False,
    )


# =============================================================================
# EVENT / ROTATION MARKER HOOK (Extensible for IMU / Encoder / UDP / Stdin)
# =============================================================================
class MarkerHook:
    """
    Thread-safe event marker collector.

    Supported sources:
      - "none"  : Disabled (default; zero overhead during manual rotation)
      - "udp"   : Listens on a separate UDP port for external triggers (e.g.
                  rotary encoder, STM32/ESP32, phone button, or IMU script)
      - "stdin" : Press Enter in terminal to stamp a marker
    Programmatic hook:
      Call hook.add_marker("0deg", meta={...}) from any external Python wrapper.
    """

    def __init__(self, source: str, slice_counter_fn, udp_port: int = 5002):
        self.source = source
        self._slice_counter_fn = slice_counter_fn
        self.udp_port = int(udp_port)
        self._lock = threading.Lock()
        self._markers = []
        self._stop = threading.Event()
        self._thread = None

    def add_marker(self, label: str = "mark", meta: dict = None) -> dict:
        entry = {
            "slice_idx": int(self._slice_counter_fn()),
            "t_mono_s": float(time.monotonic()),
            "t_epoch_s": float(time.time()),
            "label": str(label),
        }
        if meta:
            entry["meta"] = meta
        with self._lock:
            self._markers.append(entry)
        return entry

    def get_markers(self) -> list:
        with self._lock:
            return list(self._markers)

    def start(self):
        if self.source == "none":
            return
        if self.source == "udp":
            self._thread = threading.Thread(target=self._udp_loop, name="MarkerUDP", daemon=True)
            self._thread.start()
        elif self.source == "stdin":
            self._thread = threading.Thread(target=self._stdin_loop, name="MarkerStdin", daemon=True)
            self._thread.start()
        else:
            raise ValueError(f"Unsupported marker source: {self.source}")

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    def _udp_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", self.udp_port))
        sock.settimeout(0.2)
        try:
            while not self._stop.is_set():
                try:
                    data, _ = sock.recvfrom(1024)
                except socket.timeout:
                    continue
                label = data.decode("utf-8", errors="replace").strip() or "udp_mark"
                m = self.add_marker(label)
                print(f"\n[MARKER] slice={m['slice_idx']} label='{m['label']}'", flush=True)
        finally:
            sock.close()

    def _stdin_loop(self):
        while not self._stop.is_set():
            try:
                ready, _, _ = select.select([sys.stdin], [], [], 0.2)
            except (ValueError, OSError):
                break
            if ready:
                line = sys.stdin.readline()
                if not line:
                    break
                label = line.strip() or "turn"
                m = self.add_marker(label)
                print(f"[MARKER] slice={m['slice_idx']} label='{m['label']}'", flush=True)


# =============================================================================
# CORE TWO-THREAD LIVE RECORDER
# =============================================================================
class CrossSpectralRecorder:
    def __init__(self, cfg: argparse.Namespace):
        self.cfg = cfg

        # Geometry & frequency axis
        self.n_fft_coarse = 128
        self.num_bins = int(cfg.num_bins)
        self.start_bin = int(cfg.start_bin)
        self.pkt_frames = int(cfg.pkt_frames)
        self.header_bytes = int(cfg.header_bytes)
        self.fine_fft = int(cfg.fine_fft)
        self.fs_bin_hz = float(cfg.fs_bin_hz)
        self.bin_bw_mhz = float(cfg.bin_bw_mhz)
        self.rf_mhz = float(cfg.rf_mhz)
        self.invert_spectrum = bool(cfg.invert_spectrum)
        self.remove_dc = not bool(cfg.no_dc_remove)

        if self.fine_fft < 1:
            raise ValueError("--fine-fft must be >= 1")

        # 8 bytes/bin in dual-channel mode: [Ch1_I, Ch1_Q, Ch2_I, Ch2_Q] int16
        self.bytes_per_frame = self.num_bins * 8
        self.payload_bytes = self.bytes_per_frame * self.pkt_frames
        self.udp_pkt_bytes = self.header_bytes + self.payload_bytes

        # Align frames_per_slice to integer multiples of both pkt_frames and fine_fft
        step_frames = math.lcm(self.pkt_frames, self.fine_fft)
        target_frames = max(step_frames, int(round((cfg.slice_ms / 1e3) * self.fs_bin_hz)))
        self.frames_per_slice = max(step_frames, int(round(target_frames / step_frames)) * step_frames)
        self.pkts_per_slice = self.frames_per_slice // self.pkt_frames
        self.blocks_per_slice = self.frames_per_slice // self.fine_fft
        self.actual_slice_ms = (self.frames_per_slice / self.fs_bin_hz) * 1e3

        # Wire-order enabled bins -> RF-sorted index mapping
        self.enabled_bins = np.asarray(
            sorted((self.start_bin + i) % self.n_fft_coarse for i in range(self.num_bins)),
            dtype=np.int32,
        )
        signed_bins = np.where(
            self.enabled_bins < (self.n_fft_coarse // 2),
            self.enabled_bins,
            self.enabled_bins - self.n_fft_coarse,
        )
        rf_unsorted = self.rf_mhz + (-signed_bins if self.invert_spectrum else signed_bins) * self.bin_bw_mhz
        self.sort_idx = np.argsort(rf_unsorted)
        self.rf_coarse_mhz = rf_unsorted[self.sort_idx]
        self.raw_bins_sorted = self.enabled_bins[self.sort_idx]

        # Fine FFT window & stitched frequency count
        self.n_freq = self.num_bins * self.fine_fft
        if self.fine_fft == 1:
            self.win = None
            self.pwr_norm = 1.0
            self.rbw_khz = self.bin_bw_mhz * 1e3
        else:
            win1d = np.hanning(self.fine_fft).astype(np.float32)
            self.win = win1d[None, :, None]
            self.pwr_norm = float(1.0 / (np.sum(win1d) ** 2))
            self.rbw_khz = (self.bin_bw_mhz / float(self.fine_fft)) * 1e3

        self.rec_dtype = make_csd_record_dtype(self.n_freq)
        self.pkt_id_fmt = ">I" if cfg.pkt_id_endian == "big" else "<I"

        # Output paths
        out_dir = Path(cfg.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        stem = f"{cfg.prefix}_{ts}"
        self.csd_path = out_dir / f"{stem}.csd"
        self.json_path = out_dir / f"{stem}.json"

        # Runtime state
        self.stop_event = threading.Event()
        self.work_q = queue.Queue(maxsize=int(cfg.queue_depth))
        self.slices_written = 0
        self.total_pkts_rx = 0
        self.total_pkts_dropped = 0
        self.bad_size_pkts = 0
        self.queue_drops = 0
        self.last_ch1_peak = 0
        self.last_ch2_peak = 0
        self.last_best_lag = 0
        self.start_mono = None
        self.start_epoch = None

        self.marker_hook = MarkerHook(
            source=cfg.marker_source,
            slice_counter_fn=lambda: self.slices_written,
            udp_port=cfg.marker_udp_port,
        )

    def add_marker(self, label: str = "mark", meta: dict = None) -> dict:
        """Programmatic hook to inject an event/rotation marker at the current slice."""
        return self.marker_hook.add_marker(label, meta=meta)

    def _compute_lag_corr_3(self, ch1: np.ndarray, ch2: np.ndarray) -> np.ndarray:
        """Compute normalized |corr| at lags [-1, 0, +1] on the strongest coarse bin."""
        pwr = np.mean(ch1.real ** 2 + ch1.imag ** 2 + ch2.real ** 2 + ch2.imag ** 2, axis=0)
        b = int(np.argmax(pwr))
        x1 = ch1[:, b]
        x2 = ch2[:, b]
        denom = float(np.sqrt(np.sum(np.abs(x1) ** 2) * np.sum(np.abs(x2) ** 2))) + 1e-20
        out = np.zeros(3, dtype=np.float32)
        out[0] = float(np.abs(np.vdot(x2[1:], x1[:-1])) / denom)   # lag -1
        out[1] = float(np.abs(np.vdot(x2, x1)) / denom)           # lag  0
        out[2] = float(np.abs(np.vdot(x2[:-1], x1[1:])) / denom)  # lag +1
        return out

    def _rx_loop(self, sock: socket.socket):
        """High-rate UDP receiver thread: copies payloads into fixed slice buffers."""
        udp_pkt_bytes = self.udp_pkt_bytes
        payload_bytes = self.payload_bytes
        header_bytes = self.header_bytes
        pkts_per_slice = self.pkts_per_slice
        unpack_id = struct.Struct(self.pkt_id_fmt).unpack_from

        pkt_buf = bytearray(udp_pkt_bytes)
        payload_mv = memoryview(pkt_buf)[header_bytes:]

        slice_buf = bytearray(pkts_per_slice * payload_bytes)
        slice_mv = memoryview(slice_buf)
        pkt_ids = np.empty(pkts_per_slice, dtype=np.uint32)
        pkt_idx = 0
        slice_idx = 0
        pos = 0

        t_deadline = None
        if self.cfg.duration > 0:
            t_deadline = time.monotonic() + float(self.cfg.duration)

        while not self.stop_event.is_set():
            if t_deadline is not None and time.monotonic() >= t_deadline:
                self.stop_event.set()
                break
            try:
                nbytes = sock.recv_into(pkt_buf)
            except socket.timeout:
                continue
            except OSError:
                break

            if nbytes != udp_pkt_bytes:
                self.bad_size_pkts += 1
                continue

            if self.start_mono is None:
                self.start_mono = time.monotonic()
                self.start_epoch = time.time()
                if self.cfg.duration > 0:
                    t_deadline = self.start_mono + float(self.cfg.duration)

            pkt_ids[pkt_idx] = unpack_id(pkt_buf, 0)[0]
            slice_mv[pos : pos + payload_bytes] = payload_mv
            pos += payload_bytes
            pkt_idx += 1
            self.total_pkts_rx += 1

            if pkt_idx == pkts_per_slice:
                t_mono = time.monotonic()
                t_epoch = time.time()
                try:
                    self.work_q.put_nowait((slice_idx, t_mono, t_epoch, slice_buf, pkt_ids))
                except queue.Full:
                    self.queue_drops += 1

                slice_idx += 1
                slice_buf = bytearray(pkts_per_slice * payload_bytes)
                slice_mv = memoryview(slice_buf)
                pkt_ids = np.empty(pkts_per_slice, dtype=np.uint32)
                pkt_idx = 0
                pos = 0

        # Signal worker to finish draining
        self.work_q.put(None)

    def _dsp_writer_loop(self, csd_file):
        """Worker thread: computes fine FFT + (S11, S22, S12) and streams to disk."""
        prev_last_id = None
        rec = np.zeros(1, dtype=self.rec_dtype)
        flush_interval = max(1, int(round(1000.0 / self.actual_slice_ms)))  # ~1 s

        while True:
            item = self.work_q.get()
            if item is None:
                break

            slice_idx, t_mono, t_epoch, slice_buf, pkt_ids = item

            # 1. Packet sequence drop tracking & block validity masking
            dropped = 0
            pkt_bad = np.zeros(self.pkts_per_slice, dtype=bool)

            if prev_last_id is not None:
                gap0 = (int(pkt_ids[0]) - int(prev_last_id)) & 0xFFFFFFFF
                if 1 < gap0 < 100_000:
                    dropped += gap0 - 1

            diffs = (pkt_ids[1:].astype(np.int64) - pkt_ids[:-1].astype(np.int64)) & 0xFFFFFFFF
            bad_jumps = np.where(diffs != 1)[0]
            for j in bad_jumps:
                d = int(diffs[j])
                if 1 < d < 100_000:
                    dropped += d - 1
                # Exclude packets straddling the discontinuity from coherent FFT blocks
                pkt_bad[j] = True
                pkt_bad[j + 1] = True

            prev_last_id = int(pkt_ids[-1])
            self.total_pkts_dropped += dropped

            frame_valid = np.repeat(~pkt_bad, self.pkt_frames)
            blk_valid = np.all(frame_valid.reshape(self.blocks_per_slice, self.fine_fft), axis=1)
            n_valid_blk = int(np.sum(blk_valid))

            # 2. Unpack int16 -> RF-sorted complex64
            raw = np.frombuffer(slice_buf, dtype="<i2").reshape(self.frames_per_slice, self.num_bins, 4)
            ch1_peak = int(np.max(np.abs(raw[:, :, 0:2])))
            ch2_peak = int(np.max(np.abs(raw[:, :, 2:4])))

            ch1 = (raw[:, :, 0].astype(np.float32) + 1j * raw[:, :, 1].astype(np.float32)) * np.float32(1.0 / 32768.0)
            ch2 = (raw[:, :, 2].astype(np.float32) + 1j * raw[:, :, 3].astype(np.float32)) * np.float32(1.0 / 32768.0)

            ch1 = ch1[:, self.sort_idx]
            ch2 = ch2[:, self.sort_idx]
            if self.invert_spectrum:
                np.conj(ch1, out=ch1)
                np.conj(ch2, out=ch2)

            if self.remove_dc and np.any(frame_valid):
                ch1 -= np.mean(ch1[frame_valid], axis=0, keepdims=True)
                ch2 -= np.mean(ch2[frame_valid], axis=0, keepdims=True)

            # 3. 3-lag hardware sync check on strongest coarse bin
            if np.any(frame_valid):
                lag_corr = self._compute_lag_corr_3(ch1[frame_valid], ch2[frame_valid])
                self.last_best_lag = int(np.argmax(lag_corr)) - 1
            else:
                lag_corr = np.zeros(3, dtype=np.float32)

            # 4. Fine FFT & Hermitian cross-spectral matrix (S11, S22, S12)
            if n_valid_blk > 0:
                x1_blk = ch1.reshape(self.blocks_per_slice, self.fine_fft, self.num_bins)[blk_valid]
                x2_blk = ch2.reshape(self.blocks_per_slice, self.fine_fft, self.num_bins)[blk_valid]

                if self.fine_fft == 1:
                    X1 = x1_blk[:, 0, :][:, None, :]
                    X2 = x2_blk[:, 0, :][:, None, :]
                else:
                    X1 = np.fft.fftshift(np.fft.fft(x1_blk * self.win, axis=1), axes=1).astype(np.complex64)
                    X2 = np.fft.fftshift(np.fft.fft(x2_blk * self.win, axis=1), axes=1).astype(np.complex64)

                # Transpose (n_valid_blk, fine, coarse) -> (n_valid_blk, n_freq) in ascending RF order
                X1_st = X1.transpose(0, 2, 1).reshape(n_valid_blk, self.n_freq)
                X2_st = X2.transpose(0, 2, 1).reshape(n_valid_blk, self.n_freq)

                S11 = (np.mean(X1_st.real ** 2 + X1_st.imag ** 2, axis=0) * self.pwr_norm).astype(np.float32)
                S22 = (np.mean(X2_st.real ** 2 + X2_st.imag ** 2, axis=0) * self.pwr_norm).astype(np.float32)
                S12 = (np.mean(X1_st * np.conj(X2_st), axis=0) * self.pwr_norm).astype(np.complex64)
            else:
                S11 = np.zeros(self.n_freq, dtype=np.float32)
                S22 = np.zeros(self.n_freq, dtype=np.float32)
                S12 = np.zeros(self.n_freq, dtype=np.complex64)

            # 5. Write fixed-size binary record
            rec["slice_idx"][0] = slice_idx
            rec["t_mono_s"][0] = t_mono
            rec["t_epoch_s"][0] = t_epoch
            rec["valid_blocks"][0] = n_valid_blk
            rec["dropped_pkts"][0] = dropped
            rec["ch1_peak_i16"][0] = ch1_peak
            rec["ch2_peak_i16"][0] = ch2_peak
            rec["lag_corr"][0] = lag_corr
            rec["S11"][0] = S11
            rec["S22"][0] = S22
            rec["S12"][0] = S12
            csd_file.write(rec.tobytes())

            self.slices_written += 1
            self.last_ch1_peak = ch1_peak
            self.last_ch2_peak = ch2_peak

            if (self.slices_written % flush_interval) == 0:
                csd_file.flush()

        csd_file.flush()

    def _write_sidecar(self):
        elapsed = (time.monotonic() - self.start_mono) if self.start_mono is not None else 0.0
        meta = {
            "format": "csd_v1",
            "mode": "opt3a",
            "num_channels": 2,
            "num_bins": self.num_bins,
            "start_bin": self.start_bin,
            "enabled_bins": self.enabled_bins.tolist(),
            "raw_bins_sorted": self.raw_bins_sorted.tolist(),
            "rf_sorted": True,
            "rf_mhz": self.rf_mhz,
            "bin_bw_mhz": self.bin_bw_mhz,
            "fs_bin_hz": self.fs_bin_hz,
            "invert_spectrum": self.invert_spectrum,
            "fine_fft_size": self.fine_fft,
            "n_freq": self.n_freq,
            "rbw_khz": self.rbw_khz,
            "remove_dc": self.remove_dc,
            "pkt_frames": self.pkt_frames,
            "pkts_per_slice": self.pkts_per_slice,
            "frames_per_slice": self.frames_per_slice,
            "blocks_per_slice": self.blocks_per_slice,
            "slice_duration_ms": self.actual_slice_ms,
            "udp_pkt_bytes": self.udp_pkt_bytes,
            "record_bytes": int(self.rec_dtype.itemsize),
            "csd_file": self.csd_path.name,
            "slices_written": int(self.slices_written),
            "total_pkts_rx": int(self.total_pkts_rx),
            "total_pkts_dropped": int(self.total_pkts_dropped),
            "bad_size_pkts": int(self.bad_size_pkts),
            "queue_drops": int(self.queue_drops),
            "duration_s": float(elapsed),
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "markers": self.marker_hook.get_markers(),
        }
        with open(self.json_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)

    def run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        req_rcvbuf = int(self.cfg.rcvbuf_mb) * 1024 * 1024
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, req_rcvbuf)
        actual_rcvbuf = sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
        sock.bind((self.cfg.bind_ip, int(self.cfg.port)))
        sock.settimeout(0.25)

        disk_kbps = (self.rec_dtype.itemsize / (self.actual_slice_ms * 1e-3)) / 1024.0
        print("=" * 84)
        print(f"[CSD REC] Output     : {self.csd_path}")
        print(
            f"[CSD REC] UDP Listen : {self.cfg.bind_ip}:{self.cfg.port} | "
            f"Expect {self.udp_pkt_bytes} B ({self.num_bins} bins, P={self.pkt_frames}) | "
            f"SO_RCVBUF={actual_rcvbuf / (1024**2):.1f} MB"
        )
        print(
            f"[CSD REC] DSP Config : fine_fft={self.fine_fft} (n_freq={self.n_freq}, "
            f"RBW={self.rbw_khz:.2f} kHz) | slice={self.actual_slice_ms:.2f} ms "
            f"({self.pkts_per_slice} pkts, {self.blocks_per_slice} blks) | ~{disk_kbps:.0f} KB/s"
        )
        print(
            f"[CSD REC] Duration   : {'until Ctrl+C' if self.cfg.duration <= 0 else f'{self.cfg.duration:.1f} s'} | "
            f"Marker hook: {self.cfg.marker_source}"
            + (f" (UDP:{self.cfg.marker_udp_port})" if self.cfg.marker_source == "udp" else "")
        )
        print("=" * 84)
        print("[CSD REC] Waiting for UDP stream... (Ctrl+C to stop cleanly)")

        prev_sigint = signal.getsignal(signal.SIGINT)
        def _handle_sigint(_sig, _frame):
            print("\n[CSD REC] Stopping cleanly...", flush=True)
            self.stop_event.set()
        signal.signal(signal.SIGINT, _handle_sigint)

        self.marker_hook.start()
        with open(self.csd_path, "wb") as csd_file:
            rx_thread = threading.Thread(target=self._rx_loop, args=(sock,), name="UDP_RX")
            dsp_thread = threading.Thread(target=self._dsp_writer_loop, args=(csd_file,), name="DSP_Writer")
            rx_thread.start()
            dsp_thread.start()

            last_report = time.monotonic()
            last_pkts = 0
            try:
                while rx_thread.is_alive():
                    time.sleep(0.2)
                    now = time.monotonic()
                    if self.start_mono is not None and (now - last_report) >= 1.0:
                        dt = now - last_report
                        dp = self.total_pkts_rx - last_pkts
                        mbps = (dp * self.udp_pkt_bytes * 8.0) / (dt * 1e6)
                        elapsed = now - self.start_mono
                        mb_disk = (self.slices_written * self.rec_dtype.itemsize) / (1024 ** 2)
                        print(
                            f"  t={elapsed:6.1f}s | {mbps:6.1f} Mbps | slices={self.slices_written:5d} "
                            f"({mb_disk:6.1f} MB) | drops={self.total_pkts_dropped} qdrop={self.queue_drops} | "
                            f"pk=({self.last_ch1_peak:4d},{self.last_ch2_peak:4d}) lag={self.last_best_lag:+d}",
                            flush=True,
                        )
                        last_report = now
                        last_pkts = self.total_pkts_rx
            finally:
                self.stop_event.set()
                rx_thread.join(timeout=2.0)
                dsp_thread.join(timeout=5.0)
                self.marker_hook.stop()
                sock.close()
                signal.signal(signal.SIGINT, prev_sigint)

        self._write_sidecar()
        mb_final = self.csd_path.stat().st_size / (1024 ** 2) if self.csd_path.exists() else 0.0
        print("=" * 84)
        print(
            f"[DONE] Saved {self.slices_written} slices ({mb_final:.2f} MB) -> {self.json_path}\n"
            f"       Total pkts={self.total_pkts_rx:,} | dropped={self.total_pkts_dropped:,} | "
            f"bad_size={self.bad_size_pkts:,} | markers={len(self.marker_hook.get_markers())}"
        )
        print("=" * 84)


def parse_args():
    p = argparse.ArgumentParser(
        description="Live dual-channel cross-spectral UDP recorder for Eclypse Z7 Option 3A.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    # Network & framing
    p.add_argument("--bind-ip", default="0.0.0.0", help="Local interface IP to bind")
    p.add_argument("--port", type=int, default=5001, help="UDP listen port")
    p.add_argument("--rcvbuf-mb", type=int, default=64, help="Requested SO_RCVBUF size (MB)")
    p.add_argument("--header-bytes", type=int, default=16, help="UDP header length before IQ payload")
    p.add_argument("--pkt-id-endian", choices=["big", "little"], default="big", help="Byte order of pkt_id at offset 0")

    # FPGA Option 3A parameters
    p.add_argument("--num-bins", type=int, default=60, help="Enabled coarse dual-channel PFB bins")
    p.add_argument("--start-bin", type=int, default=98, help="Starting raw FPGA FFT bin")
    p.add_argument("--pkt-frames", type=int, default=3, help="Frames packed per UDP packet (P)")
    p.add_argument("--rf-mhz", type=float, default=97.9, help="RF frequency at baseband DC (bin 0)")
    p.add_argument("--bin-bw-mhz", type=float, default=0.2, help="Coarse PFB bin bandwidth (MHz)")
    p.add_argument("--fs-bin-hz", type=float, default=200e3, help="Sample rate per coarse bin (Hz)")
    p.add_argument("--invert-spectrum", action="store_true", default=True, help="Nyquist Zone 2 spectral inversion")
    p.add_argument("--no-invert-spectrum", dest="invert_spectrum", action="store_false", help="Disable spectral inversion")

    # Cross-spectral reduction parameters
    p.add_argument("--fine-fft", type=int, default=16, help="Stage-2 fine FFT size (1=200kHz, 16=12.5kHz, 64=3.125kHz)")
    p.add_argument("--slice-ms", type=float, default=19.2, help="Target integration duration per saved slice (ms)")
    p.add_argument("--no-dc-remove", action="store_true", help="Disable per-slice coarse-bin DC subtraction")
    p.add_argument("--queue-depth", type=int, default=64, help="Max queued slices between RX and DSP threads")

    # Output & duration
    p.add_argument("--duration", type=float, default=0.0, help="Recording duration in seconds (0 = until Ctrl+C)")
    p.add_argument("--out-dir", default="captures", help="Output directory for .csd and .json files")
    p.add_argument("--prefix", default="csd_opt3a", help="Filename prefix")

    # Extensible rotation/event marker hook
    p.add_argument("--marker-source", choices=["none", "udp", "stdin"], default="none", help="Event marker hook source")
    p.add_argument("--marker-udp-port", type=int, default=5002, help="UDP port when --marker-source udp")
    return p.parse_args()


if __name__ == "__main__":
    recorder = CrossSpectralRecorder(parse_args())
    recorder.run()