#!/usr/bin/env python3
"""Convert Eclypse Z7 Option 3B/3A .iq16 captures into GNU Radio complex64 .bin files."""

import argparse
import json
from pathlib import Path
import numpy as np


def build_bin_map(num_bins: int, start_bin: int, rf_mhz: float, bin_bw_mhz: float, invert: bool):
    enabled_bins = np.asarray(sorted((start_bin + i) % 128 for i in range(num_bins)), dtype=np.int32)
    signed = np.where(enabled_bins < 64, enabled_bins, enabled_bins - 128)
    rf_bins = rf_mhz + (-signed if invert else signed) * bin_bw_mhz
    return enabled_bins, rf_bins


def main():
    p = argparse.ArgumentParser(formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("json_path", type=Path, help="Path to capture .json sidecar")
    p.add_argument("out_bin", type=Path, help="Output GNU Radio .bin (complex64) path")
    p.add_argument("--mode", choices=["all-bins", "single-bin"], default="all-bins",
                   help="all-bins: full 120-bin frame stream; single-bin: one 200 kSPS station")
    p.add_argument("--target-rf", type=float, default=94.7, help="Station RF MHz (single-bin mode)")
    p.add_argument("--ch", type=int, default=1, choices=[1, 2], help="Channel (for dual-ch captures)")
    p.add_argument("--start-bin", type=int, default=None, help="Override start_bin (use 68 for opt3b)")
    p.add_argument("--rf-mhz", type=float, default=None, help="Override center RF MHz (use 97.9)")
    p.add_argument("--sort-rf", action="store_true", help="Sort all-bins output ascending in RF MHz")
    p.add_argument("--no-dc-remove", action="store_true", help="Keep raw xfft DC bias")
    p.add_argument("--gain", type=float, default=1.0, help="Linear gain multiplier (all-bins mode)")
    p.add_argument("--chunk-frames", type=int, default=50_000, help="Frames per chunk (50k = 0.25 s)")
    args = p.parse_args()

    meta = json.loads(args.json_path.read_text())
    iq_path = args.json_path.with_suffix(".iq16")
    n_bins = int(meta["num_bins"])
    n_ch = int(meta.get("num_channels", 1))
    invert = bool(meta.get("invert_spectrum", True))
    bin_bw_mhz = float(meta.get("bin_bw_mhz", 0.2))

    # Override missing/wrong JSON metadata safely
    start_bin = args.start_bin if args.start_bin is not None else int(meta.get("start_bin", 68 if n_bins == 120 else 98))
    rf_mhz = args.rf_mhz if args.rf_mhz is not None else float(meta.get("rf_mhz") or 97.9)

    enabled_bins, rf_bins = build_bin_map(n_bins, start_bin, rf_mhz, bin_bw_mhz, invert)
    sort_idx = np.argsort(rf_bins)

    i16_per_frame = n_bins * n_ch * 2
    total_frames = iq_path.stat().st_size // (i16_per_frame * 2)
    off = 2 if (n_ch == 2 and args.ch == 2) else 0
    scale = np.float32(args.gain / 32768.0)

    print(f"[INFO] {iq_path.name}: {total_frames:,} frames ({total_frames / 200e3:.2f} s) | "
          f"n_bins={n_bins}, n_ch={n_ch}, start_bin={start_bin}, rf_mhz={rf_mhz}, invert={invert}")

    if args.mode == "all-bins":
        with open(iq_path, "rb") as fin, open(args.out_bin, "wb") as fout:
            done = 0
            while done < total_frames:
                nf = min(args.chunk_frames, total_frames - done)
                raw = np.fromfile(fin, dtype="<i2", count=nf * i16_per_frame).reshape(nf, n_bins, n_ch * 2)

                iq = np.empty((nf, n_bins), dtype=np.complex64)
                iq.real = raw[:, :, off] * scale
                iq.imag = (-raw[:, :, off + 1] if invert else raw[:, :, off + 1]) * scale

                if not args.no_dc_remove:
                    iq -= np.mean(iq, axis=0, keepdims=True, dtype=np.complex64)
                if args.sort_rf:
                    iq = np.ascontiguousarray(iq[:, sort_idx])

                fout.write(iq.tobytes())
                done += nf

        order_lbl = "RF-sorted (86.1..109.9 MHz)" if args.sort_rf else "wire order (bins 0..59, 68..127)"
        print(f"[DONE] Wrote {total_frames * n_bins:,} complex64 samples "
              f"({total_frames / 200e3:.2f} s @ {n_bins} bins/frame, {order_lbl}) -> {args.out_bin}")
    else:
        col = int(np.argmin(np.abs(rf_bins - args.target_rf)))
        print(f"[INFO] Extracting RF={rf_bins[col]:.2f} MHz (raw_bin={enabled_bins[col]}, wire col={col})")
        out_chunks = []
        with open(iq_path, "rb") as fin:
            done = 0
            while done < total_frames:
                nf = min(args.chunk_frames, total_frames - done)
                raw = np.fromfile(fin, dtype="<i2", count=nf * i16_per_frame).reshape(nf, n_bins, n_ch * 2)
                c = np.empty(nf, dtype=np.complex64)
                c.real = raw[:, col, off] * np.float32(1.0 / 32768.0)
                c.imag = (-raw[:, col, off + 1] if invert else raw[:, col, off + 1]) * np.float32(1.0 / 32768.0)
                out_chunks.append(c)
                done += nf

        iq = np.concatenate(out_chunks)
        if not args.no_dc_remove:
            iq -= np.mean(iq, dtype=np.complex64)
        peak = float(np.max(np.abs(iq)))
        if peak > 0:
            iq *= np.float32(0.5 / peak)
        iq.tofile(args.out_bin)
        print(f"[DONE] Wrote {len(iq):,} complex64 samples ({len(iq) / 200e3:.2f} s @ 200 kSPS) -> {args.out_bin}")


if __name__ == "__main__":
    main()