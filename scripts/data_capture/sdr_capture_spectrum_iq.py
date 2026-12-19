#!/usr/bin/env python3
"""
High-speed UDP receiver for Eclypse Z7 128-bin PFB/XFFT complex I/Q stream.
Supports Options 1, 2, 3A (Dual-64), and 3B (Single-128) via the unified
1,040-byte UDP datagram format (16 B header + 1,024 B raw int16 payload).

Be sure to:
    sudo sysctl -w net.core.rmem_max=67108864 net.core.rmem_default=16777216 net.core.netdev_max_backlog=16384

examples: 
    python3 sdr_capture_spectrum_iq.py --mode opt3b --ch 1 --rf-mhz 97.9 --invert-spectrum

"""

import argparse
import json
import socket
import struct
import time
from datetime import datetime
from pathlib import Path

HDR_STRUCT = struct.Struct(">iIQ")  # packet_id (int32), sync (uint32), timestamp (uint64)
SYNC_WORD = 0xDEADBEEF
HDR_BYTES = 16
# PAYLOAD_BYTES = 1024
# UDP_PKT_BYTES = HDR_BYTES + PAYLOAD_BYTES
CHUNK_PKTS = 8192  # Flush to disk in 8 MB batches (~82 ms @ 832 Mbps)
MAX_ZERO_FILL_PKTS = 512  # Cap gap padding to avoid runaway disk writes on bad IDs


def get_mode_layout(mode: str, start_bin: int):
    if mode == "opt3b":
        # 120 passband bins (0..59 and 68..127), P=3 -> 1,440 B payload
        bins = sorted((68 + i) % 128 for i in range(120))
        return bins, 3, 1, 1440
    if mode == "opt3a":
        # bins = sorted((start_bin + i) % 128 for i in range(64))
        # return bins, 2, 2, 1024

        # 60 passband bins
        bins = sorted((start_bin + i) % 128 for i in range(60))
        return bins, 3, 2, 1440

    return list(range(128)), 1, 2, 1024


def compute_enabled_bins(mode: str, start_bin: int) -> list[int]:
    if mode == "opt3a":
        # Hardware filters incoming natural-order bins 0..127 -> emitted in ascending order
        return sorted((start_bin + i) % 128 for i in range(64))
    return list(range(128))


def main():
    p = argparse.ArgumentParser(description="Capture Eclypse Z7 complex I/Q spectrum UDP stream.")
    p.add_argument(
        "--mode",
        required=True,
        choices=["opt1", "opt2", "opt3a", "opt3b"],
        help="Match ACTIVE_CAPTURE_MODE in udp_perf_client.h",
    )
    p.add_argument("--bind-ip", default="0.0.0.0", help="Local interface IP (default: 0.0.0.0)")
    p.add_argument("--port", type=int, default=5001, help="UDP port (default: 5001)")
    p.add_argument("--out-dir", type=Path, default=Path("captures"), help="Output directory")
    p.add_argument("--prefix", default="", help="Optional filename prefix")
    p.add_argument("--start-bin", type=int, default=96, help="Option 3A OPT3_DUAL64_START_BIN (default: 96)")
    p.add_argument("--ch", type=int, choices=[1, 2], default=1, help="Option 3B active channel (1 or 2)")
    p.add_argument("--k-frames", type=int, default=2048, help="Option 2 burst K frames (metadata)")
    p.add_argument("--m-skip", type=int, default=3072, help="Option 2 skip M frames (metadata)")
    p.add_argument("--rf-mhz", type=float, default=97.9, help="Center RF frequency in MHz (metadata)")
    p.add_argument("--invert-spectrum", action="store_true", help="Set if operating in an even Nyquist zone")
    p.add_argument("--max-pkts", type=int, default=0, help="Stop after N packets (0 = wait for FINISH or Ctrl+C)")
    p.add_argument("--no-zero-fill", action="store_true", help="Do not zero-fill dropped packets")
    args = p.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    stem = f"{args.prefix}_{args.mode}_{stamp}" if args.prefix else f"spectrum_{args.mode}_{stamp}"
    bin_path = args.out_dir / f"{stem}.iq16"
    meta_path = args.out_dir / f"{stem}.json"

    # enabled_bins = compute_enabled_bins(args.mode, args.start_bin)

    # get UDP message size and byte alignement based on data capture mode
    enabled_bins, frames_per_pkt, num_channels, payload_bytes = get_mode_layout(args.mode, args.start_bin)
    udp_pkt_bytes = HDR_BYTES + payload_bytes
                                                                                
    frames_per_pkt = 1 if args.mode in ("opt1", "opt2") else 2
    num_channels = 1 if args.mode == "opt3b" else 2

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 32 * 1024 * 1024)
    actual_rcvbuf = sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
    sock.bind((args.bind_ip, args.port))
    sock.settimeout(1.0)

    print(f"[INFO] Listening on {args.bind_ip}:{args.port} | mode={args.mode} | SO_RCVBUF={actual_rcvbuf // 1024} KB")
    if actual_rcvbuf < 8 * 1024 * 1024:
        print("[WARN] SO_RCVBUF < 8 MB. Run: sudo sysctl -w net.core.rmem_max=67108864")
    print(f"[INFO] Output file: {bin_path}")
    print("[INFO] Waiting for first UDP packet (press Ctrl+C to stop)...")

    # Pre-allocated buffers to eliminate per-packet allocations
    pkt_buf = bytearray(2048)
    pkt_mv = memoryview(pkt_buf)
    chunk_buf = bytearray(CHUNK_PKTS * payload_bytes)
    chunk_mv = memoryview(chunk_buf)
    zero_payload = bytes(payload_bytes)

    chunk_pos = 0
    rx_pkts = 0
    written_pkts = 0
    dropped_pkts = 0
    bad_sync_pkts = 0
    out_of_order_pkts = 0
    expected_id = None
    first_ts = None
    last_ts = None
    t_start = None
    t_last_print = None
    stop_reason = "finish_marker"

    recv_into = sock.recv_into
    unpack_hdr = HDR_STRUCT.unpack_from

    with open(bin_path, "wb", buffering=0) as fout:
        try:
            while True:
                try:
                    nbytes = recv_into(pkt_buf, 2048)
                except socket.timeout:
                    continue

                if nbytes < HDR_BYTES:
                    continue

                pkt_id, sync, hw_ts = unpack_hdr(pkt_mv, 0)

                # Check FINISH marker FIRST (udp_perf_client sends send_buf with sync=0)
                if pkt_id == -1:
                    stop_reason = "finish_marker"
                    break

                if nbytes != udp_pkt_bytes or sync != SYNC_WORD:
                    bad_sync_pkts += 1
                    continue

                now = time.monotonic()
                if t_start is None:
                    t_start = now
                    t_last_print = now
                    first_ts = hw_ts
                    expected_id = pkt_id

                # Sequence tracking & optional zero-fill to preserve frame alignment
                if pkt_id > expected_id:
                    gap = pkt_id - expected_id
                    dropped_pkts += gap
                    if not args.no_zero_fill:
                        fill_n = min(gap, MAX_ZERO_FILL_PKTS)
                        for _ in range(fill_n):
                            chunk_mv[chunk_pos : chunk_pos + payload_bytes] = zero_payload
                            chunk_pos += payload_bytes
                            written_pkts += 1
                            if chunk_pos == len(chunk_buf):
                                fout.write(chunk_mv)
                                chunk_pos = 0
                    expected_id = pkt_id + 1
                elif pkt_id < expected_id:
                    out_of_order_pkts += 1
                    continue
                else:
                    expected_id += 1

                # Copy 1,024-byte raw int16 payload into 8 MB chunk buffer
                chunk_mv[chunk_pos : chunk_pos + payload_bytes] = pkt_mv[HDR_BYTES:udp_pkt_bytes]
                chunk_pos += payload_bytes
                rx_pkts += 1
                written_pkts += 1
                last_ts = hw_ts

                if chunk_pos == len(chunk_buf):
                    fout.write(chunk_mv)
                    chunk_pos = 0

                if (now - t_last_print) >= 2.0:
                    elapsed = now - t_start
                    mbps = (rx_pkts * udp_pkt_bytes * 8.0) / (elapsed * 1e6)
                    print(
                        f"  [{elapsed:5.1f}s] rx={rx_pkts:,} pkts | {mbps:6.1f} Mbps | "
                        f"drops={dropped_pkts} | bad_sync={bad_sync_pkts}"
                    )
                    t_last_print = now

                if args.max_pkts > 0 and rx_pkts >= args.max_pkts:
                    stop_reason = "max_pkts"
                    break

        except KeyboardInterrupt:
            stop_reason = "keyboard_interrupt"
        finally:
            if chunk_pos > 0:
                fout.write(chunk_mv[:chunk_pos])
            sock.close()

    elapsed = (time.monotonic() - t_start) if t_start is not None else 0.0
    avg_mbps = (rx_pkts * udp_pkt_bytes * 8.0) / (elapsed * 1e6) if elapsed > 0 else 0.0
    total_frames = written_pkts * frames_per_pkt

    meta = {
        "data_file": bin_path.name,
        "dtype": "<i2",
        "mode": args.mode,
        "num_channels": num_channels,
        "active_channel": args.ch if args.mode == "opt3b" else "dual_ch1_ch2",
        "num_bins": len(enabled_bins),
        "enabled_bins": enabled_bins,
        "start_bin": args.start_bin if args.mode == "opt3a" else 0,
        "frames_per_packet": frames_per_pkt,
        "payload_bytes_per_packet": payload_bytes,
        "bin_sample_rate_hz": 200000.0,
        "bin_bw_hz": 200000.0,
        "center_rf_mhz": args.rf_mhz,
        "invert_spectrum": args.invert_spectrum,
        "burst_k_frames": args.k_frames if args.mode == "opt2" else 0,
        "burst_m_skip": args.m_skip if args.mode == "opt2" else 0,
        "rx_packets": rx_pkts,
        "written_packets": written_pkts,
        "total_frames": total_frames,
        "dropped_packets": dropped_pkts,
        "out_of_order_packets": out_of_order_pkts,
        "bad_sync_packets": bad_sync_pkts,
        "zero_filled": not args.no_zero_fill,
        "elapsed_sec": round(elapsed, 4),
        "avg_udp_mbps": round(avg_mbps, 2),
        "first_hw_timestamp": first_ts,
        "last_hw_timestamp": last_ts,
        "stop_reason": stop_reason,
    }
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print("=" * 68)
    print(f" Capture Done ({stop_reason}) | Mode: {args.mode}")
    print(f" Packets RX : {rx_pkts:,} ({total_frames:,} frames, {total_frames / 200e3 * 1e3:.2f} ms)")
    print(f" Throughput : {avg_mbps:.2f} Mbps over {elapsed:.2f} s")
    print(f" Drops      : {dropped_pkts} | Out-of-order: {out_of_order_pkts} | Bad sync: {bad_sync_pkts}")
    print(f" Saved      : {bin_path} ({bin_path.stat().st_size / 1e6:.2f} MB) + {meta_path.name}")
    print("=" * 68)


if __name__ == "__main__":
    main()