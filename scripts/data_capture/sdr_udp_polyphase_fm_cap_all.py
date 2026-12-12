import queue
import socket
import struct
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

# --- Header Offsets (Matching udp_perf_client.h / udp_perf_client.c) ---
PACKET_ID_SZ = 4
SYNC_WORD_SZ = 4
TIMESTAMP_SZ = 8
HEADER_SZ = PACKET_ID_SZ + SYNC_WORD_SZ + TIMESTAMP_SZ  # 16 bytes
TS_RECORD_SZ = 12                                       # <iQ (int32 pkt_id + uint64 timestamp)

SYNC_WORD = 0xDEADBEEF

# --- Payload Specs (128-Bin Dual-Channel 16-bit Audio) ---
# Each 32-bit AXI4-Stream beat = {Ch2[15:0], Ch1[15:0]} (4 bytes, little-endian: [Ch1, Ch2])
# Each 512-byte Frame = 128 bins x 4 bytes/beat
# Each UDP Packet = 16-byte header + 2 frames (1024 bytes) = 1040 bytes
BYTES_PER_SAMPLE = 2                                    # int16 per channel
NUM_CHANNELS = 2                                        # Ch1, Ch2
NUM_BINS = 128                                          # 128 PFB channels (200 kHz spacing)
BYTES_PER_BEAT = BYTES_PER_SAMPLE * NUM_CHANNELS        # 4 bytes/beat
BYTES_PER_FRAME = BYTES_PER_BEAT * NUM_BINS             # 512 bytes/frame

NUM_FRAMES_PER_PKT = 2                                  # 2 multi-bin frames per UDP packet
PAYLOAD_SZ = NUM_FRAMES_PER_PKT * BYTES_PER_FRAME       # 1024 bytes
EXPECTED_PACKET_LEN = HEADER_SZ + PAYLOAD_SZ            # 1040 bytes

# --- Audio, Scaling & Output Format Configuration ---
UDP_PORT = 5001
AUDIO_SAMPLE_RATE = 48000                               # 200 kSPS * (6 / 25) = 48 kSPS/bin
PAYLOAD_BIG_ENDIAN = False                              # False for zero-copy SG DMA
OUTPUT_AS_FLOAT32 = True                                # True -> float32 (GRC 'float'); False -> raw int16 (GRC 'short')

# Frequency-to-Bin Mapping (122.88 MSPS Nyquist Zone 2, NCO = 24.98 MHz -> Bin 0 = 97.9 MHz)
CENTER_RF_MHZ = 97.9
BIN_SPACING_MHZ = 0.2
INVERT_SPECTRUM = True                                  # True for Nyquist Zone 2 + DDS Negative_Sine=true

# FM Demodulator Scaling (CORDIC Scaled_Radians @ 200 kSPS bin rate)
# Set PHASE_FRAC_BITS = 13 for raw CORDIC fix16_13, or 15 if left-shifted by 2 in fm_phase_differentiator
PHASE_FRAC_BITS = 13
FRAC_SCALE = float(1 << PHASE_FRAC_BITS)
FS_DEMOD = 200000.0                                     # 25.6 MSPS / 128
MAX_DEV_HZ = 75000.0                                    # Standard broadcast FM max deviation
MAX_PHASE_STEP_SCALED = 2.0 * MAX_DEV_HZ / FS_DEMOD     # 0.75 scaled radians (where +/-1.0 = +/-pi)
TOTAL_SCALE = FRAC_SCALE * MAX_PHASE_STEP_SCALED

# Batching for High-Rate Disk Writes (24,000 pkts/s -> 10 flushes/s)
BATCH_PKTS = 2400
WRITE_QUEUE_MAXSIZE = 64                                # ~150 MB max RAM cushion against disk stalls
FILE_BUF_BYTES = 4 * 1024 * 1024                        # 4 MB sequential write buffer per channel

_endian = ">" if PAYLOAD_BIG_ENDIAN else "<"
PAYLOAD_DTYPE = np.dtype(f"{_endian}i2")

# --- Output File Configuration (1 Interleaved 128-Bin File per Channel) ---
SAVE_FOLDER = "data_records"
this_dir = Path(__file__).parent.resolve()
run_ts = datetime.now().strftime("%Y%m%d_%H%M%S")

SAVE_PATH = this_dir / SAVE_FOLDER
SAVE_PATH.mkdir(parents=True, exist_ok=True)

fmt_tag = "f32" if OUTPUT_AS_FLOAT32 else "s16"
OUTPUT_FILE_CH1 = SAVE_PATH / f"sdr_ch1_audio_{AUDIO_SAMPLE_RATE // 1000}k_{fmt_tag}_{run_ts}.bin"
OUTPUT_FILE_CH2 = SAVE_PATH / f"sdr_ch2_audio_{AUDIO_SAMPLE_RATE // 1000}k_{fmt_tag}_{run_ts}.bin"
OUTPUT_FILE_TS  = SAVE_PATH / f"sdr_audio_timestamps_{run_ts}.bin"


def bin_to_rf_mhz(bin_idx: int) -> float:
    """Map FFT bin index (0..127) to RF center frequency in MHz."""
    signed_bin = bin_idx if bin_idx < (NUM_BINS // 2) else bin_idx - NUM_BINS
    offset_mhz = -signed_bin * BIN_SPACING_MHZ if INVERT_SPECTRUM else signed_bin * BIN_SPACING_MHZ
    return CENTER_RF_MHZ + offset_mhz


class VectorizedFMNormalizer:
    """Independent per-bin DC removal and FM deviation scaling across all 128 bins."""

    def __init__(self, num_bins=NUM_BINS, total_scale=TOTAL_SCALE, dc_alpha=0.999, volume=0.8):
        self.inv_scale = volume / total_scale
        self.dc_alpha = dc_alpha
        self.dc_est = np.zeros(num_bins, dtype=np.float64)
        self.initialized = False

    def process(self, pcm_int16: np.ndarray) -> np.ndarray:
        """Process shape (num_samples, num_bins) -> C-contiguous float32 in [-1.0, +1.0]."""
        x = pcm_int16.astype(np.float64)
        batch_mean = np.mean(x, axis=0)
        if not self.initialized:
            self.dc_est[:] = batch_mean
            self.initialized = True
        else:
            alpha_batch = self.dc_alpha ** x.shape[0]
            self.dc_est = alpha_batch * self.dc_est + (1.0 - alpha_batch) * batch_mean
        x -= self.dc_est
        return np.ascontiguousarray(np.clip(x * self.inv_scale, -1.0, 1.0), dtype=np.float32)


def disk_writer_worker(write_q: queue.Queue, writer_stats: dict):
    """Background consumer that writes 1 consecutive 128-bin stream file per channel."""
    norm_ch1 = VectorizedFMNormalizer(volume=0.8)
    norm_ch2 = VectorizedFMNormalizer(volume=0.8)

    # Per-bin running statistics on raw int16 values for quick FM-quieting diagnostics
    ch1_sum = np.zeros(NUM_BINS, dtype=np.float64)
    ch1_sum2 = np.zeros(NUM_BINS, dtype=np.float64)
    ch2_sum = np.zeros(NUM_BINS, dtype=np.float64)
    ch2_sum2 = np.zeros(NUM_BINS, dtype=np.float64)
    ch1_min, ch1_max = 32767, -32768
    ch2_min, ch2_max = 32767, -32768
    total_frames = 0

    with open(OUTPUT_FILE_CH1, "wb", buffering=FILE_BUF_BYTES) as f_ch1, \
         open(OUTPUT_FILE_CH2, "wb", buffering=FILE_BUF_BYTES) as f_ch2, \
         open(OUTPUT_FILE_TS, "wb", buffering=64 * 1024) as f_ts:

        while True:
            item = write_q.get()
            if item is None:
                write_q.task_done()
                break

            raw_payload_buf, raw_ts_buf, n_pkts = item
            n_frames = n_pkts * NUM_FRAMES_PER_PKT

            # Shape: (n_frames, 128 bins, 2 channels) -> Ch1 = [..., 0], Ch2 = [..., 1]
            # Row-major layout preserves consecutive [bin0..bin127] vectors for GNU Radio vlen=128
            frames = np.frombuffer(
                raw_payload_buf, dtype=PAYLOAD_DTYPE, count=n_frames * NUM_BINS * NUM_CHANNELS
            ).reshape(n_frames, NUM_BINS, NUM_CHANNELS)

            ch1_raw = frames[:, :, 0]
            ch2_raw = frames[:, :, 1]

            # Update raw int16 diagnostics
            ch1_min = min(ch1_min, int(ch1_raw.min()))
            ch1_max = max(ch1_max, int(ch1_raw.max()))
            ch2_min = min(ch2_min, int(ch2_raw.min()))
            ch2_max = max(ch2_max, int(ch2_raw.max()))

            ch1_f64 = ch1_raw.astype(np.float64)
            ch2_f64 = ch2_raw.astype(np.float64)
            ch1_sum += ch1_f64.sum(axis=0)
            ch1_sum2 += np.einsum("ij,ij->j", ch1_f64, ch1_f64)
            ch2_sum += ch2_f64.sum(axis=0)
            ch2_sum2 += np.einsum("ij,ij->j", ch2_f64, ch2_f64)
            total_frames += n_frames

            if OUTPUT_AS_FLOAT32:
                ch1_out = norm_ch1.process(ch1_raw)
                ch2_out = norm_ch2.process(ch2_raw)
            else:
                ch1_out = np.ascontiguousarray(ch1_raw, dtype=np.int16)
                ch2_out = np.ascontiguousarray(ch2_raw, dtype=np.int16)

            # Write consecutive 128-bin vectors directly to each channel file
            f_ch1.write(memoryview(ch1_out).cast("B"))
            f_ch2.write(memoryview(ch2_out).cast("B"))
            f_ts.write(memoryview(raw_ts_buf)[: n_pkts * TS_RECORD_SZ])

            writer_stats["written_pkts"] += n_pkts
            write_q.task_done()

    if total_frames > 0:
        ch1_var = np.maximum(0.0, (ch1_sum2 / total_frames) - (ch1_sum / total_frames) ** 2)
        ch2_var = np.maximum(0.0, (ch2_sum2 / total_frames) - (ch2_sum / total_frames) ** 2)
        writer_stats["ch1_std"] = np.sqrt(ch1_var)
        writer_stats["ch2_std"] = np.sqrt(ch2_var)
        writer_stats["ch1_range"] = (ch1_min, ch1_max)
        writer_stats["ch2_range"] = (ch2_min, ch2_max)


def run_receiver():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 64 * 1024 * 1024)
    sock.bind(("0.0.0.0", UDP_PORT))
    sock.settimeout(5.0)

    print(f"[INFO] Listening for 128-bin dual-channel SDR audio on UDP port {UDP_PORT}...")
    print(f"[INFO] Expected Packet: {EXPECTED_PACKET_LEN} B | Output: {fmt_tag} (vlen={NUM_BINS}) @ {AUDIO_SAMPLE_RATE} Hz/bin")
    print(f"[INFO] Saving Ch1 to: {OUTPUT_FILE_CH1}")
    print(f"[INFO] Saving Ch2 to: {OUTPUT_FILE_CH2}")
    print(f"[INFO] Saving TS  to: {OUTPUT_FILE_TS}")

    write_q: queue.Queue = queue.Queue(maxsize=WRITE_QUEUE_MAXSIZE)
    writer_stats = {"written_pkts": 0}
    writer_thread = threading.Thread(
        target=disk_writer_worker, args=(write_q, writer_stats), daemon=False
    )
    writer_thread.start()

    chunk_payload = bytearray(BATCH_PKTS * PAYLOAD_SZ)
    chunk_ts = bytearray(BATCH_PKTS * TS_RECORD_SZ)
    chunk_idx = 0

    prev_packet_id = None
    total_packets = 0
    total_dropped_packets = 0
    queue_dropped_batches = 0
    invalid_sync_cnt = 0
    skipped_events = []

    start_time = None
    last_report_time = None

    try:
        while True:
            try:
                data, _ = sock.recvfrom(2048)
            except socket.timeout:
                if total_packets > 0:
                    print("\n[INFO] Socket timeout (no packets for 5s). Finishing capture.")
                    break
                continue

            if len(data) < EXPECTED_PACKET_LEN:
                continue

            now = time.monotonic()
            if start_time is None:
                start_time = now
                last_report_time = now
                print("[INFO] First 128-bin packet received! Capturing...")

            # 1. Unpack Header: signed int32 packet_id, uint32 sync_word, uint64 timestamp
            packet_id, sync_word, hw_timestamp = struct.unpack(">iIQ", data[:HEADER_SZ])

            # Check for C client's FINISH marker (packet_id == -1)
            if packet_id == -1:
                print("\n[INFO] Received end-of-stream marker (packet_id = -1) from board.")
                break

            # 2. Validate Sync Word
            if sync_word != SYNC_WORD:
                invalid_sync_cnt += 1
                continue

            # 3. Track sequence numbers for dropped packets
            if prev_packet_id is not None:
                gap = packet_id - prev_packet_id
                if gap != 1:
                    dropped = gap - 1 if gap > 1 else 0
                    total_dropped_packets += dropped
                    skipped_events.append((prev_packet_id, packet_id, dropped))
            prev_packet_id = packet_id
            total_packets += 1

            # 4. Append payload & timestamp into current batch buffer
            p_off = chunk_idx * PAYLOAD_SZ
            chunk_payload[p_off : p_off + PAYLOAD_SZ] = data[HEADER_SZ:EXPECTED_PACKET_LEN]
            struct.pack_into("<iQ", chunk_ts, chunk_idx * TS_RECORD_SZ, packet_id, hw_timestamp)
            chunk_idx += 1

            # 5. Hand full batch to background writer thread without blocking UDP socket
            if chunk_idx == BATCH_PKTS:
                try:
                    write_q.put_nowait((chunk_payload, chunk_ts, chunk_idx))
                    chunk_payload = bytearray(BATCH_PKTS * PAYLOAD_SZ)
                    chunk_ts = bytearray(BATCH_PKTS * TS_RECORD_SZ)
                except queue.Full:
                    queue_dropped_batches += 1
                chunk_idx = 0

            # 6. Periodic status report once per second
            if (now - last_report_time) >= 1.0:
                elapsed = now - start_time
                mb_received = (total_packets * PAYLOAD_SZ) / (1024 * 1024)
                mbps = (total_packets * EXPECTED_PACKET_LEN * 8) / (elapsed * 1e6)
                print(
                    f"\r[STATUS] Pkts: {total_packets:8d} | "
                    f"Data: {mb_received:7.2f} MB | "
                    f"Rate: {mbps:6.2f} Mbps | "
                    f"UDP Drop: {total_dropped_packets:5d} | "
                    f"Q Depth: {write_q.qsize():2d}",
                    end="",
                    flush=True,
                )
                last_report_time = now

    except KeyboardInterrupt:
        print("\n[INFO] Capture stopped by user. Flushing remaining buffers to disk...")
    finally:
        sock.close()
        if chunk_idx > 0:
            write_q.put((chunk_payload, chunk_ts, chunk_idx))
        write_q.put(None)
        writer_thread.join()

    # --- Final Capture Summary & FM-Quieting Bin Scan ---
    total_samples_per_bin = writer_stats["written_pkts"] * NUM_FRAMES_PER_PKT
    print("\n" + "=" * 72)
    print("128-CHANNEL FM AUDIO CAPTURE SUMMARY (1 VECTOR FILE / CHANNEL)")
    print("=" * 72)
    print(f"Total Packets Received     : {total_packets}")
    print(f"Total Packets Written      : {writer_stats['written_pkts']}")
    print(f"Frames / Channel (vlen=128): {total_samples_per_bin} ({total_samples_per_bin / AUDIO_SAMPLE_RATE:.2f} s @ {AUDIO_SAMPLE_RATE} Hz)")
    print(f"UDP Dropped Packets        : {total_dropped_packets} ({len(skipped_events)} gap events)")
    print(f"Writer Queue Drops         : {queue_dropped_batches} batches")
    print(f"Invalid Sync Words         : {invalid_sync_cnt}")
    if skipped_events:
        print(f"First 10 Gap Events        : {skipped_events[:10]}")

    if "ch1_std" in writer_stats:
        for name, rng_key, std_key in (
            ("Ch1", "ch1_range", "ch1_std"),
            ("Ch2", "ch2_range", "ch2_std"),
        ):
            rmin, rmax = writer_stats[rng_key]
            stds = writer_stats[std_key]
            median_std = float(np.median(stds))
            quiet_bins = np.argsort(stds)[:5]
            quiet_str = ", ".join(
                f"bin {b} ({bin_to_rf_mhz(int(b)):.1f} MHz, std={stds[b]:.1f})"
                for b in quiet_bins
            )
            print(f"{name} Raw int16 Range       : [{rmin}, {rmax}] | Median Bin Std: {median_std:.1f}")
            print(f"{name} 5 Quietest Bins       : {quiet_str}")
    print("=" * 72)


if __name__ == "__main__":
    run_receiver()