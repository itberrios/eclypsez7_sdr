#!/usr/bin/env python3

"""
    Place this in ~/.grc_gnuradio and add to your path:
        export PYTHONPATH="$HOME/.grc_gnuradio:$PYTHONPATH"

    Place "eclypse_z7_udp_source.block.yml" in ~/.grc_gnuradio
    Then click "Reload Blocks" in GNU Radio Companion.
"""

import queue
import socket
import struct
import threading
import time
import numpy as np
from gnuradio import gr

# --- Packet Protocol (Matching FreeRTOS udp_perf_client.h) ---
HEADER_FMT = ">iIQ"
HEADER_SZ = 16
SYNC_WORD = 0xDEADBEEF
NUM_FRAMES_PER_PKT = 89
NUM_CHANNELS = 2
BYTES_PER_SAMPLE = 8                                # 2 x int32 (I, Q)
PAYLOAD_SZ = NUM_FRAMES_PER_PKT * NUM_CHANNELS * BYTES_PER_SAMPLE  # 1424 bytes
EXPECTED_PACKET_LEN = HEADER_SZ + PAYLOAD_SZ        # 1440 bytes

# --- Normalization Presets for Sign-Extended 24-bit sc32 ---
#   fir24    : 1 / 2^23      (lossless exponent-only scaling to float32)
#   adc0dbfs : 1 / 761475.9  (compensates -20.84 dB mixer + FIR L1 gain -> 0 dBFS CW = +/-1.0)
#   q31      : 1 / 2^31      (for left-aligned << 8 Q1.31 or full 32-bit FIR output)
#   raw      : 1.0           (unscaled raw signed FIR counts as float32)
SCALE_PRESETS = {
    "fir24": np.float32(1.0 / 8388608.0),
    "adc0dbfs": np.float32(1.0 / 761475.9),
    "q31": np.float32(1.0 / 2147483648.0),
    "raw": np.float32(1.0),
}

# --- Optional Host -> Board UDP Control Protocol ---
CMD_SET_FREQ = 1
CMD_SET_CIC_DECIM = 2
CMD_START_STREAM = 3
CMD_STOP_STREAM = 4
VALID_CIC_RATES = {16, 32, 64, 128, 256, 512, 1024, 2048}


class udp_source(gr.sync_block):
    """Dual-channel interleaved sc32 (sign-extended 24-bit) UDP IQ source for Eclypse Z7."""

    def __init__(
        self,
        board_ip="192.168.1.100",
        ctrl_port=5002,
        data_port=5001,
        channel_mode="ch1",
        freq=95.9e6,
        cic_decim=16,
        scale_mode="fir24",
        digital_gain=1.0,
        auto_conjugate=True,
        payload_big_endian=False,
        enable_ctrl=False,
        adc_rate=122.88e6,
    ):
        if channel_mode not in ("ch1", "ch2", "both"):
            raise ValueError("channel_mode must be 'ch1', 'ch2', or 'both'")

        self.channel_mode = channel_mode
        self.num_outputs = 2 if channel_mode == "both" else 1

        gr.sync_block.__init__(
            self,
            name="eclypse_z7_udp_source",
            in_sig=None,
            out_sig=[np.complex64] * self.num_outputs,
        )

        self.board_ip = str(board_ip)
        self.ctrl_port = int(ctrl_port)
        self.data_port = int(data_port)
        self.digital_gain = np.float32(digital_gain)
        self._base_scale = np.float32(1.0)
        self.set_scale_mode(scale_mode)

        self.auto_conjugate = bool(auto_conjugate)
        self.payload_big_endian = bool(payload_big_endian)
        self.enable_ctrl = bool(enable_ctrl)
        self.adc_rate = float(adc_rate)
        self._conjugate = False

        # Control socket (Host -> Eclypse)
        self._ctrl_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

        # Data socket (Eclypse -> Host), 32 MB OS buffer matching capture script
        self._data_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._data_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._data_sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 32 * 1024 * 1024)
        self._data_sock.settimeout(0.01)  # 10 ms timeout for low-rate batch flushing
        self._data_sock.bind(("0.0.0.0", self.data_port))

        self._q = queue.Queue(maxsize=256)
        self._leftover = np.empty((self.num_outputs, 0), dtype=np.complex64)
        self._running = True
        self._rx_thread = threading.Thread(target=self._rx_loop, daemon=True)
        self._rx_thread.start()

        # Initialize zone conjugation (and push FPGA config if enable_ctrl=True)
        self.set_cic_decim(cic_decim)
        self.set_freq(freq)

    def _send_cmd(self, cmd_id, value):
        if not self.enable_ctrl:
            return
        pkt = struct.pack("<II", int(cmd_id), int(value) & 0xFFFFFFFF)
        try:
            self._ctrl_sock.sendto(pkt, (self.board_ip, self.ctrl_port))
        except OSError as exc:
            print(f"[Eclypse CTRL] UDP send error: {exc}", flush=True)

    def set_freq(self, freq):
        freq_hz = max(0, int(round(float(freq))))
        nyquist = self.adc_rate / 2.0
        zone = int(freq_hz // nyquist) + 1
        self._conjugate = self.auto_conjugate and (zone % 2 == 0)
        self._send_cmd(CMD_SET_FREQ, freq_hz)

    def set_cic_decim(self, cic_decim):
        r = int(cic_decim)
        if r not in VALID_CIC_RATES:
            raise ValueError(f"Unsupported CIC decimation {r}; valid: {sorted(VALID_CIC_RATES)}")
        self._send_cmd(CMD_SET_CIC_DECIM, r)

    def set_scale_mode(self, scale_mode):
        if scale_mode not in SCALE_PRESETS:
            raise ValueError(f"Unsupported scale_mode '{scale_mode}'; valid: {sorted(SCALE_PRESETS)}")
        self.scale_mode = scale_mode
        self._base_scale = SCALE_PRESETS[scale_mode]

    def set_digital_gain(self, digital_gain):
        self.digital_gain = np.float32(digital_gain)

    def start(self):
        self._send_cmd(CMD_START_STREAM, self.data_port)
        return True

    def _rx_loop(self):
        batch_pkts = 32
        # Stage raw int32 [I, Q] pairs per packet and convert to complex64 once per batch
        batch_buf = np.empty((self.num_outputs, batch_pkts, NUM_FRAMES_PER_PKT, 2), dtype=np.int32)
        raw_dtype = ">i4" if self.payload_big_endian else "<i4"
        words_per_pkt = NUM_FRAMES_PER_PKT * NUM_CHANNELS * 2  # 356 int32 words
        batch_idx = 0
        last_flush = time.monotonic()

        prev_packet_id = None
        total_pkts = 0
        dropped_pkts = 0
        bad_sync = 0
        q_overflows = 0
        last_report = last_flush

        def flush_batch(count):
            nonlocal q_overflows
            f32 = np.ascontiguousarray(batch_buf[:, :count, :, :], dtype="<f4")
            scale = np.float32(self._base_scale * self.digital_gain)
            if scale != 1.0:
                f32 *= scale
            chunk = f32.view("<c8").reshape(self.num_outputs, -1)
            if self._conjugate:
                np.conj(chunk, out=chunk)
            try:
                self._q.put_nowait(chunk)
            except queue.Full:
                q_overflows += 1
                try:
                    self._q.get_nowait()
                    self._q.put_nowait(chunk)
                except queue.Empty:
                    pass

        while self._running:
            try:
                data, _ = self._data_sock.recvfrom(2048)
            except socket.timeout:
                if batch_idx > 0:
                    flush_batch(batch_idx)
                    batch_idx = 0
                    last_flush = time.monotonic()
                continue
            except OSError:
                break

            if len(data) < EXPECTED_PACKET_LEN:
                continue

            packet_id, sync_word, _hw_ts = struct.unpack_from(HEADER_FMT, data, 0)

            if packet_id == -1:
                if batch_idx > 0:
                    flush_batch(batch_idx)
                    batch_idx = 0
                prev_packet_id = None
                print("[Eclypse] End-of-stream marker (-1) received; waiting for next stream...", flush=True)
                continue

            if sync_word != SYNC_WORD:
                bad_sync += 1
                continue

            if prev_packet_id is not None:
                gap = packet_id - prev_packet_id
                if gap > 1:
                    dropped_pkts += gap - 1
            prev_packet_id = packet_id
            total_pkts += 1

            # Zero-copy view of payload as (89 frames, 2 channels, 2 IQ int32 components)
            frames = np.frombuffer(
                data, dtype=raw_dtype, count=words_per_pkt, offset=HEADER_SZ
            ).reshape(NUM_FRAMES_PER_PKT, NUM_CHANNELS, 2)

            if self.channel_mode == "ch1":
                batch_buf[0, batch_idx] = frames[:, 0, :]
            elif self.channel_mode == "ch2":
                batch_buf[0, batch_idx] = frames[:, 1, :]
            else:
                batch_buf[0, batch_idx] = frames[:, 0, :]
                batch_buf[1, batch_idx] = frames[:, 1, :]

            batch_idx += 1
            now = time.monotonic()

            if batch_idx >= batch_pkts or (now - last_flush) >= 0.01:
                flush_batch(batch_idx)
                batch_idx = 0
                last_flush = now

            if (now - last_report) >= 2.0:
                print(
                    f"[Eclypse] Pkts: {total_pkts} | Dropped: {dropped_pkts} | "
                    f"BadSync: {bad_sync} | Q_Drop: {q_overflows} | Mode: {self.channel_mode}",
                    flush=True,
                )
                last_report = now

    def work(self, input_items, output_items):
        n_out = len(output_items[0])
        written = 0

        if self._leftover.shape[1] > 0:
            take = min(n_out, self._leftover.shape[1])
            for ch in range(self.num_outputs):
                output_items[ch][:take] = self._leftover[ch, :take]
            self._leftover = self._leftover[:, take:]
            written += take

        while written < n_out and self._running:
            try:
                chunk = self._q.get(timeout=0.05) if written == 0 else self._q.get_nowait()
            except queue.Empty:
                break
            take = min(n_out - written, chunk.shape[1])
            for ch in range(self.num_outputs):
                output_items[ch][written : written + take] = chunk[ch, :take]
            written += take
            if take < chunk.shape[1]:
                self._leftover = chunk[:, take:]

        return written

    def stop(self):
        self._send_cmd(CMD_STOP_STREAM, 0)
        self._running = False
        try:
            self._data_sock.close()
        except OSError:
            pass
        try:
            self._ctrl_sock.close()
        except OSError:
            pass
        self._rx_thread.join(timeout=0.5)
        return True