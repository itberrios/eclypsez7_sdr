#!/usr/bin/env python3
"""
Dual-Channel Parallel 64-bit sc16 Complex IQ UDP Receiver
Hardware stream (Little-Endian, SWAP_PAYLOAD_ENDIANNESS = 0):
  Each 64-bit AXI beat = 1 complete dual-channel frame (8 bytes):
    Bits [15:0]  -> Ch1_I (int16)
    Bits [31:16] -> Ch1_Q (int16)
    Bits [47:32] -> Ch2_I (int16)
    Bits [63:48] -> Ch2_Q (int16)
  178 beats/packet = 178 dual-channel frames = 1424 payload bytes (+ 16 B header = 1440 B)
"""

import socket
import struct
import time
from datetime import datetime
from pathlib import Path
import numpy as np

# --- Project & Output Format Configuration ---
PROJECT_FOLDER = "04_iq_mixer_sdr_16"  # Leave "" to save directly under SAVE_FOLDER
SAVE_FOLDER = "data"

# True  -> save normalized float32 (<f4, direct GNU Radio complex64)
# False -> save raw signed int16 (<i2, sc16, half disk size / lowest CPU load)
SAVE_AS_COMPLEX64 = True

# True  -> track per-channel int16 peak and full-scale rail hits (+32767 / -32768)
# Set False for minimum CPU load during maximum-rate (R=16) disk captures
TRACK_PEAKS_AND_CLIPS = True

# --- Network Configuration ---
UDP_BIND_IP = "0.0.0.0"
UDP_PORT = 5001
SOCK_TIMEOUT_SEC = 5.0
SOCK_RCVBUF_BYTES = 32 * 1024 * 1024  # Requires net.core.rmem_max >= 33554432

# --- Header Offsets (Matching C Macros) ---
PACKET_ID_SZ = 4
SYNC_WORD_SZ = 4
TIMESTAMP_SZ = 8
HEADER_SZ = PACKET_ID_SZ + SYNC_WORD_SZ + TIMESTAMP_SZ  # 16 bytes

SYNC_WORD = 0xDEADBEEF

# --- Payload Specs (Dual-Channel Parallel 64-bit sc16 Complex IQ) ---
NUM_CHANNELS = 2
BYTES_PER_CH_SAMPLE = 4                                 # 1 complex sample = 2 x int16
BYTES_PER_BEAT = 8                                      # 64-bit parallel beat = Ch1 + Ch2
BYTES_PER_FRAME = BYTES_PER_CH_SAMPLE * NUM_CHANNELS    # 8 bytes per dual-ch frame (1 beat/frame)

NUM_FRAMES_PER_PKT = 178                                # 178 complex samples/ch/pkt
NUM_DATABEATS = NUM_FRAMES_PER_PKT                      # 178 64-bit beats per UDP packet
PAYLOAD_SZ = NUM_DATABEATS * BYTES_PER_BEAT             # 1424 bytes
EXPECTED_PACKET_LEN = HEADER_SZ + PAYLOAD_SZ            # 1440 bytes

# Keep SWAP_PAYLOAD_ENDIANNESS = 0 in C (both Zynq ARM and x86 Linux are little-endian)
PAYLOAD_DTYPE = "<i2"
INT16_TO_FLOAT_SCALE = np.float32(1.0 / 32768.0)

# --- Output File Paths ---
this_dir = Path(__file__).parent.resolve()
grandparent_dir = this_dir.parent.parent
run_ts = datetime.now().strftime("%Y%m%d_%H%M%S")

SAVE_PATH = (
    grandparent_dir / SAVE_FOLDER / PROJECT_FOLDER
    if PROJECT_FOLDER
    else grandparent_dir / SAVE_FOLDER
)
SAVE_PATH.mkdir(parents=True, exist_ok=True)

FMT_TAG = "cf32" if SAVE_AS_COMPLEX64 else "sc16"
OUTPUT_FILE_CH1 = SAVE_PATH / f"sdr_ch1_{FMT_TAG}_{run_ts}.bin"
OUTPUT_FILE_CH2 = SAVE_PATH / f"sdr_ch2_{FMT_TAG}_{run_ts}.bin"
OUTPUT_FILE_TS  = SAVE_PATH / f"sdr_timestamps_{run_ts}.bin"


def run_receiver():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SOCK_RCVBUF_BYTES)
    sock.bind((UDP_BIND_IP, UDP_PORT))
    sock.settimeout(SOCK_TIMEOUT_SEC)

    fmt_desc = "Complex64 (<f4, normalized)" if SAVE_AS_COMPLEX64 else "sc16 (<i2, raw int16)"
    print(f"[INFO] Listening for Parallel 64-bit sc16 IQ data on UDP port {UDP_PORT}...")
    print(f"[INFO] Expected Packet Size: {EXPECTED_PACKET_LEN} B ({NUM_DATABEATS} x 64b beats, {NUM_FRAMES_PER_PKT} frames/ch)")
    print(f"[INFO] Output Format       : {fmt_desc}")
    print(f"[INFO] Saving Ch1 IQ to    : {OUTPUT_FILE_CH1}")
    print(f"[INFO] Saving Ch2 IQ to    : {OUTPUT_FILE_CH2}")
    print(f"[INFO] Saving Timestamps to: {OUTPUT_FILE_TS}")

    prev_packet_id = None
    total_packets = 0
    total_dropped_packets = 0
    out_of_order_packets = 0
    invalid_sync_cnt = 0
    short_pkt_cnt = 0
    skipped_events = []

    ch1_peak = 0
    ch2_peak = 0
    ch1_clip_pkts = 0
    ch2_clip_pkts = 0

    start_time = None
    last_report_time = None

    # Use 1 MB file write buffers to minimize disk I/O stalls during capture
    with open(OUTPUT_FILE_CH1, "wb", buffering=1024 * 1024) as f_ch1, \
         open(OUTPUT_FILE_CH2, "wb", buffering=1024 * 1024) as f_ch2, \
         open(OUTPUT_FILE_TS, "wb", buffering=64 * 1024) as f_ts:

        try:
            while True:
                try:
                    data, _ = sock.recvfrom(2048)
                except socket.timeout:
                    if total_packets > 0:
                        print(f"\n[INFO] Socket timeout (no packets for {SOCK_TIMEOUT_SEC:.0f}s). Finishing capture.")
                        break
                    continue

                if len(data) < HEADER_SZ:
                    short_pkt_cnt += 1
                    continue

                # 1. Unpack Header: signed int32 packet_id ('i'), uint32 sync_word ('I'), uint64 timestamp ('Q')
                packet_id, sync_word, hw_timestamp = struct.unpack(">iIQ", data[:HEADER_SZ])

                # Check for C client's FINISH packet (packet_id == -1) before payload-length check
                if packet_id == -1:
                    print("\n[INFO] Received end-of-stream marker (packet_id = -1) from board.")
                    break

                if len(data) < EXPECTED_PACKET_LEN:
                    short_pkt_cnt += 1
                    continue

                # 2. Validate Sync Word
                if sync_word != SYNC_WORD:
                    invalid_sync_cnt += 1
                    continue

                now = time.monotonic()
                if start_time is None:
                    start_time = now
                    last_report_time = now
                    print("[INFO] First packet received! Capturing stream...")

                # 3. Track sequence numbers for dropped and out-of-order packets
                if prev_packet_id is not None:
                    gap = packet_id - prev_packet_id
                    if gap > 1:
                        dropped = gap - 1
                        total_dropped_packets += dropped
                        skipped_events.append((prev_packet_id, packet_id, dropped))
                        prev_packet_id = packet_id
                    elif gap == 1:
                        prev_packet_id = packet_id
                    else:
                        out_of_order_packets += 1
                        skipped_events.append((prev_packet_id, packet_id, 0))
                else:
                    prev_packet_id = packet_id

                total_packets += 1

                # 4. Unpack 64-bit parallel beats into shape (178 frames, 2 channels, 2 IQ int16)
                #    Each 8-byte beat in little-endian memory is [Ch1_I, Ch1_Q, Ch2_I, Ch2_Q]
                raw_payload = memoryview(data)[HEADER_SZ:EXPECTED_PACKET_LEN]
                frames = np.frombuffer(raw_payload, dtype=PAYLOAD_DTYPE).reshape(
                    NUM_FRAMES_PER_PKT, NUM_CHANNELS, 2
                )
                ch1_raw = frames[:, 0, :]
                ch2_raw = frames[:, 1, :]

                if TRACK_PEAKS_AND_CLIPS:
                    c1_lo, c1_hi = int(ch1_raw.min()), int(ch1_raw.max())
                    c2_lo, c2_hi = int(ch2_raw.min()), int(ch2_raw.max())
                    ch1_peak = max(ch1_peak, -c1_lo, c1_hi)
                    ch2_peak = max(ch2_peak, -c2_lo, c2_hi)
                    if c1_hi == 32767 or c1_lo == -32768:
                        ch1_clip_pkts += 1
                    if c2_hi == 32767 or c2_lo == -32768:
                        ch2_clip_pkts += 1

                if SAVE_AS_COMPLEX64:
                    ch1_iq = np.ascontiguousarray(ch1_raw, dtype="<f4") * INT16_TO_FLOAT_SCALE
                    ch2_iq = np.ascontiguousarray(ch2_raw, dtype="<f4") * INT16_TO_FLOAT_SCALE
                else:
                    ch1_iq = np.ascontiguousarray(ch1_raw, dtype="<i2")
                    ch2_iq = np.ascontiguousarray(ch2_raw, dtype="<i2")

                # 5. Write raw interleaved [I0, Q0, I1, Q1, ...] bytes to disk
                f_ch1.write(ch1_iq)
                f_ch2.write(ch2_iq)
                f_ts.write(struct.pack("<iQ", packet_id, hw_timestamp))

                # 6. Periodic status report once per second (avoids blocking UDP loop)
                if (now - last_report_time) >= 1.0:
                    elapsed = max(now - start_time, 1e-9)
                    mb_received = (total_packets * PAYLOAD_SZ) / (1024 * 1024)
                    mbps = (total_packets * EXPECTED_PACKET_LEN * 8) / (elapsed * 1e6)
                    ch1_i0, ch1_q0 = ch1_iq[0, 0], ch1_iq[0, 1]
                    ch2_i0, ch2_q0 = ch2_iq[0, 0], ch2_iq[0, 1]

                    if SAVE_AS_COMPLEX64:
                        sample_str = (
                            f"Ch1[0]: {ch1_i0:+1.5f}{ch1_q0:+1.5f}j | "
                            f"Ch2[0]: {ch2_i0:+1.5f}{ch2_q0:+1.5f}j"
                        )
                    else:
                        sample_str = (
                            f"Ch1[0]: {ch1_i0:+6d}{ch1_q0:+6d}j | "
                            f"Ch2[0]: {ch2_i0:+6d}{ch2_q0:+6d}j"
                        )

                    clip_str = (
                        f" | Pk:({ch1_peak:5d},{ch2_peak:5d}) ClipPkts:({ch1_clip_pkts},{ch2_clip_pkts})"
                        if TRACK_PEAKS_AND_CLIPS
                        else ""
                    )

                    print(
                        f"\r[STATUS] Pkts: {total_packets:7d} | "
                        f"Data: {mb_received:6.2f} MB | "
                        f"Rate: {mbps:6.2f} Mbps | "
                        f"Dropped: {total_dropped_packets:4d} | "
                        f"{sample_str}{clip_str}",
                        end="",
                        flush=True,
                    )
                    last_report_time = now

        except KeyboardInterrupt:
            print("\n[INFO] Capture stopped by user.")
        finally:
            sock.close()

    # --- Final Capture Summary ---
    total_samples_per_ch = total_packets * NUM_FRAMES_PER_PKT
    print("\n" + "=" * 64)
    print("CAPTURE SUMMARY")
    print("=" * 64)
    print(f"Total Packets Captured       : {total_packets}")
    print(f"Complex IQ Samples / Channel : {total_samples_per_ch}")
    print(f"Total Dropped Packets        : {total_dropped_packets} ({len(skipped_events)} seq events)")
    print(f"Out-of-Order / Dup Packets   : {out_of_order_packets}")
    print(f"Invalid Sync Words           : {invalid_sync_cnt}")
    print(f"Short / Truncated Packets    : {short_pkt_cnt}")
    if TRACK_PEAKS_AND_CLIPS:
        print(f"Ch1 Peak | Clip Pkts         : {ch1_peak} / 32768 ({ch1_clip_pkts} pkts hit rail)")
        print(f"Ch2 Peak | Clip Pkts         : {ch2_peak} / 32768 ({ch2_clip_pkts} pkts hit rail)")
    if skipped_events:
        print(f"First 10 Seq Events (prev_id -> curr_id, missed): {skipped_events[:10]}")
    print("=" * 64)


if __name__ == "__main__":
    run_receiver()
    