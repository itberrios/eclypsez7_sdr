#!/usr/bin/env python3
"""
Advanced Dual-Channel Signed Complex 16-bit (sc16) UDP IQ Source for Eclypse Z7.

Naming Note ("_sc16"):
    The "_sc16" suffix denotes that the Eclypse Z7 FPGA outputs I/Q samples in
    Signed Complex 16-bit format (two signed int16 values [I, Q] = 4 bytes per
    complex sample, packed as 64-bit parallel dual-channel beats:
    [Ch1_I, Ch1_Q, Ch2_I, Ch2_Q] = 8 bytes/frame, 178 frames/packet = 1424 B).

Advanced User Notes:
    - Dynamic Range Tuning: Adjust shift_ch1 / shift_ch2 (0..12, +6.02 dB/step)
      to place the active 16-bit window across the 24-bit post-FIR output.
      Monitor console [Eclypse sc16 CLIP] reports or onboard LD0/LD1 red LEDs
      and back off shift by 1 if clipping occurs.
    - Power-of-2 CIC Rates & 1 Gbps Ethernet Limit:
      Valid CIC decimation rates are strictly constrained to powers of 2:
      {4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048}.
      R_CIC = 8 (12.80 MSPS/ch, ~828 Mbps UDP / ~866 Mbps wire) is the maximum
      sustainable dual-channel data rate over 1 Gbps Ethernet. R_CIC = 4
      (25.60 MSPS/ch, ~1657 Mbps UDP) exceeds 1 Gbps and will drop packets.

Installation:
    1. Place "eclypse_z7_udp_sc16.py" and "eclypse_z7_udp_source_sc16.block.yml"
       in ~/.grc_gnuradio
    2. Ensure ~/.grc_gnuradio is on PYTHONPATH:
           export PYTHONPATH="$HOME/.grc_gnuradio:$PYTHONPATH"
    3. Click "Reload Blocks" in GNU Radio Companion.
"""

import queue
import socket
import struct
import threading
import time
import numpy as np
from gnuradio import gr

# --- Packet Protocol (Matching FreeRTOS udp_perf_client.h for Parallel 64-bit sc16) ---
HEADER_FMT = ">iIQ"
HEADER_SZ = 16
SYNC_WORD = 0xDEADBEEF
NUM_FRAMES_PER_PKT = 178                            # 178 parallel 64-bit beats/pkt
NUM_CHANNELS = 2
BYTES_PER_SAMPLE = 4                                # 2 x int16 (I, Q) = sc16
PAYLOAD_SZ = NUM_FRAMES_PER_PKT * NUM_CHANNELS * BYTES_PER_SAMPLE  # 1424 bytes
EXPECTED_PACKET_LEN = HEADER_SZ + PAYLOAD_SZ        # 1440 bytes

# --- Normalization Modes for Signed Complex 16-bit (sc16) ---
#   q15        : 1 / 2^15            (full-scale int16 -> [-1.0, +1.0); best for clip/headroom view)
#   fir24_comp : 1 / 2^(15 + shift)  (compensates per-channel cfg_shift -> calibrated 24-bit FIR FS)
#   raw        : 1.0                 (unscaled raw signed int16 counts as float32)
VALID_SCALE_MODES = ("q15", "fir24_comp", "raw")
INV_Q15 = np.float32(1.0 / 32768.0)

# --- Host <-> Board UDP Control Protocol (Matching sdr_ctrl.h / sdr_ctrl.c) ---
CMD_SET_FREQ = 1
CMD_SET_CIC_DECIM = 2
CMD_START_STREAM = 3
CMD_STOP_STREAM = 4
CMD_SET_SHIFT_CH1 = 5
CMD_SET_SHIFT_CH2 = 6
CMD_GET_STATUS = 7                                  # val: 1=read & clear clips, 0=peek

VALID_CIC_RATES = {4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048}
MIN_SUSTAINABLE_1G_CIC = 8                          # 12.80 MSPS/ch (~828 Mbps UDP / ~866 Mbps wire)
MAX_IQ_SHIFT = 12


class udp_source_sc16(gr.sync_block):
    """Advanced dual-channel parallel sc16 (Signed Complex 16-bit) UDP IQ source for Eclypse Z7."""

    def __init__(
        self,
        board_ip="192.168.1.10",
        ctrl_port=5002,
        data_port=5001,
        channel_mode="ch1",
        freq=95.9e6,
        cic_decim=16,
        shift_ch1=4,
        shift_ch2=4,
        scale_mode="q15",
        digital_gain=1.0,
        auto_conjugate=True,
        payload_big_endian=False,
        enable_ctrl=True,
        clip_poll_sec=1.0,
        adc_rate=122.88e6,
    ):
        if channel_mode not in ("ch1", "ch2", "both"):
            raise ValueError("channel_mode must be 'ch1', 'ch2', or 'both'")

        self.channel_mode = channel_mode
        self.num_outputs = 2 if channel_mode == "both" else 1

        gr.sync_block.__init__(
            self,
            name="eclypse_z7_udp_source_sc16",
            in_sig=None,
            out_sig=[np.complex64] * self.num_outputs,
        )

        self.board_ip = str(board_ip)
        self.ctrl_port = int(ctrl_port)
        self.data_port = int(data_port)
        self.digital_gain = np.float32(digital_gain)
        self.shift_ch1 = 4
        self.shift_ch2 = 4
        self.scale_mode = "q15"
        self.set_scale_mode(scale_mode)

        self.auto_conjugate = bool(auto_conjugate)
        self.payload_big_endian = bool(payload_big_endian)
        self.enable_ctrl = bool(enable_ctrl)
        self.clip_poll_sec = max(0.0, float(clip_poll_sec))
        self.adc_rate = float(adc_rate)
        self._conjugate = False

        # Latest hardware telemetry from CMD_GET_STATUS: (flags, hw_sh1, hw_sh2, ch1_cnt, ch2_cnt)
        self._hw_status = (0, self.shift_ch1, self.shift_ch2, 0, 0)

        # Control socket (Host -> Eclypse fire-and-forget commands)
        self._ctrl_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

        # Dedicated status socket (Host <-> Eclypse CMD_GET_STATUS clip polling)
        self._status_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._status_sock.settimeout(0.25)

        # Data socket (Eclypse -> Host), 32 MB OS buffer matching capture script
        self._data_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._data_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._data_sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 32 * 1024 * 1024)
        self._data_sock.settimeout(0.01)            # 10 ms timeout for low-rate batch flushing
        self._data_sock.bind(("0.0.0.0", self.data_port))

        self._q = queue.Queue(maxsize=256)
        self._leftover = np.empty((self.num_outputs, 0), dtype=np.complex64)
        self._running = True

        self._rx_thread = threading.Thread(target=self._rx_loop, daemon=True)
        self._rx_thread.start()

        self._poll_thread = None
        if self.enable_ctrl and self.clip_poll_sec > 0.0:
            self._poll_thread = threading.Thread(target=self._clip_poll_loop, daemon=True)
            self._poll_thread.start()

        # Push initial FPGA settings (if enable_ctrl=True) and compute zone conjugation
        self.set_cic_decim(cic_decim)
        self.set_shift_ch1(shift_ch1)
        self.set_shift_ch2(shift_ch2)
        self.set_freq(freq)

    def _send_cmd(self, cmd_id, value):
        if not self.enable_ctrl:
            return
        pkt = struct.pack("<II", int(cmd_id), int(value) & 0xFFFFFFFF)
        try:
            self._ctrl_sock.sendto(pkt, (self.board_ip, self.ctrl_port))
        except OSError as exc:
            print(f"[Eclypse sc16 CTRL] UDP send error: {exc}", flush=True)

    def set_freq(self, freq):
        freq_hz = max(0, int(round(float(freq))))
        nyquist = self.adc_rate / 2.0
        zone = int(freq_hz // nyquist) + 1
        self._conjugate = self.auto_conjugate and (zone % 2 == 0)
        self._send_cmd(CMD_SET_FREQ, freq_hz)

    def set_cic_decim(self, cic_decim):
        r = int(cic_decim)
        if r not in VALID_CIC_RATES:
            raise ValueError(
                f"Unsupported CIC decimation {r}; valid powers of 2: {sorted(VALID_CIC_RATES)}"
            )
        if r < MIN_SUSTAINABLE_1G_CIC:
            fs_msps = (self.adc_rate / r) * (5.0 / 6.0) / 1e6
            udp_mbps = fs_msps * (EXPECTED_PACKET_LEN / NUM_FRAMES_PER_PKT) * 8.0
            print(
                f"[Eclypse sc16 WARN] cic_decim={r} ({fs_msps:.2f} MSPS/ch, ~{udp_mbps:.0f} Mbps UDP) "
                f"exceeds 1 Gbps Ethernet limit (max sustainable dual-ch rate is cic_decim=8, "
                f"12.80 MSPS/ch, ~828 Mbps UDP). Expect packet drops.",
                flush=True,
            )
        self._send_cmd(CMD_SET_CIC_DECIM, r)

    def set_shift_ch1(self, shift):
        s = int(shift)
        if s < 0 or s > MAX_IQ_SHIFT:
            print(f"[Eclypse sc16 WARN] shift_ch1={s} clamped to 0..{MAX_IQ_SHIFT}", flush=True)
            s = max(0, min(MAX_IQ_SHIFT, s))
        self.shift_ch1 = s
        self._send_cmd(CMD_SET_SHIFT_CH1, s)

    def set_shift_ch2(self, shift):
        s = int(shift)
        if s < 0 or s > MAX_IQ_SHIFT:
            print(f"[Eclypse sc16 WARN] shift_ch2={s} clamped to 0..{MAX_IQ_SHIFT}", flush=True)
            s = max(0, min(MAX_IQ_SHIFT, s))
        self.shift_ch2 = s
        self._send_cmd(CMD_SET_SHIFT_CH2, s)

    def set_scale_mode(self, scale_mode):
        if scale_mode not in VALID_SCALE_MODES:
            raise ValueError(
                f"Unsupported scale_mode '{scale_mode}'; valid: {VALID_SCALE_MODES}"
            )
        self.scale_mode = scale_mode

    def set_digital_gain(self, digital_gain):
        self.digital_gain = np.float32(digital_gain)

    def _get_channel_scales(self):
        """Return (num_outputs, 1, 1, 1) float32 scale array for the active channels."""
        gain = self.digital_gain
        if self.scale_mode == "raw":
            scales = [gain] * self.num_outputs
        elif self.scale_mode == "q15":
            scales = [np.float32(INV_Q15 * gain)] * self.num_outputs
        else:
            # fir24_comp: undo 2^shift digital gain so spectrum stays referenced to 24-bit FIR FS
            if self.channel_mode == "ch1":
                shifts = [self.shift_ch1]
            elif self.channel_mode == "ch2":
                shifts = [self.shift_ch2]
            else:
                shifts = [self.shift_ch1, self.shift_ch2]
            scales = [np.float32(gain / float(1 << (15 + sh))) for sh in shifts]
        return np.array(scales, dtype=np.float32).reshape(self.num_outputs, 1, 1, 1)

    def start(self):
        self._send_cmd(CMD_START_STREAM, self.data_port)
        return True

    def _clip_poll_loop(self):
        """Periodically poll iq_shift_ctrl_regs via CMD_GET_STATUS (clear=1)."""
        req = struct.pack("<II", CMD_GET_STATUS, 1)
        while self._running:
            time.sleep(self.clip_poll_sec)
            if not self._running:
                break
            try:
                self._status_sock.sendto(req, (self.board_ip, self.ctrl_port))
                resp, _ = self._status_sock.recvfrom(64)
            except socket.timeout:
                continue
            except OSError:
                break

            if len(resp) < 12:
                continue

            w0, ch1_cnt, ch2_cnt = struct.unpack("<III", resp[:12])
            flags = w0 & 0x3
            hw_sh1 = (w0 >> 8) & 0xFF
            hw_sh2 = (w0 >> 16) & 0xFF
            self._hw_status = (flags, hw_sh1, hw_sh2, ch1_cnt, ch2_cnt)

            if flags or ch1_cnt or ch2_cnt:
                print(
                    f"[Eclypse sc16 CLIP] HW Clip! "
                    f"Ch1(sh={hw_sh1}): flag={(flags & 1)} cnt={ch1_cnt} | "
                    f"Ch2(sh={hw_sh2}): flag={((flags >> 1) & 1)} cnt={ch2_cnt} "
                    f"-> reduce cfg_shift to avoid saturation",
                    flush=True,
                )

    def _rx_loop(self):
        batch_pkts = 32
        # Stage raw int16 [I, Q] pairs per packet and convert to complex64 once per batch
        batch_buf = np.empty(
            (self.num_outputs, batch_pkts, NUM_FRAMES_PER_PKT, 2), dtype=np.int16
        )
        raw_dtype = ">i2" if self.payload_big_endian else "<i2"
        words_per_pkt = NUM_FRAMES_PER_PKT * NUM_CHANNELS * 2  # 712 int16 words
        batch_idx = 0
        last_flush = time.monotonic()

        prev_packet_id = None
        total_pkts = 0
        dropped_pkts = 0
        bad_sync = 0
        q_overflows = 0
        sw_clip_batches = [0] * self.num_outputs
        sw_peak = [0] * self.num_outputs
        last_report = last_flush

        def flush_batch(count):
            nonlocal q_overflows
            raw_slice = batch_buf[:, :count, :, :]

            # Lightweight software peak & rail-hit monitor (works even if enable_ctrl=False)
            for ch in range(self.num_outputs):
                lo = int(raw_slice[ch].min())
                hi = int(raw_slice[ch].max())
                pk = max(-lo, hi)
                if pk > sw_peak[ch]:
                    sw_peak[ch] = pk
                if hi == 32767 or lo == -32768:
                    sw_clip_batches[ch] += 1

            f32 = np.ascontiguousarray(raw_slice, dtype="<f4")
            scales = self._get_channel_scales()
            if not np.all(scales == 1.0):
                f32 *= scales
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
                print(
                    "[Eclypse sc16] End-of-stream marker (-1) received; waiting for next stream...",
                    flush=True,
                )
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

            # Zero-copy view of payload as (178 parallel frames, 2 channels, 2 IQ int16 components)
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
                flags, hw_sh1, hw_sh2, c1_hw, c2_hw = self._hw_status
                pk_str = "/".join(str(p) for p in sw_peak)
                print(
                    f"[Eclypse sc16] Pkts: {total_pkts} | Drop: {dropped_pkts} | "
                    f"BadSync: {bad_sync} | QDrop: {q_overflows} | "
                    f"Shift:({hw_sh1},{hw_sh2}) | Pk:{pk_str}/32768 | "
                    f"HWClip:({c1_hw},{c2_hw}) | SWClipBatches:{tuple(sw_clip_batches)}",
                    flush=True,
                )
                sw_peak = [0] * self.num_outputs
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
        for s in (self._data_sock, self._ctrl_sock, self._status_sock):
            try:
                s.close()
            except OSError:
                pass
        self._rx_thread.join(timeout=0.5)
        if self._poll_thread is not None:
            self._poll_thread.join(timeout=0.5)
        return True
    

    