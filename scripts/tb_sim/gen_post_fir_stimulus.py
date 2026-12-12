#!/usr/bin/env python3
"""
Generate 25.6 MSPS post-fir_downsampler 64-bit I/Q stimulus (post_fir_stim.hex)
for Vivado XSim verification of the 128-channel PFB -> XFFT -> CORDIC ->
Phase Diff -> Combiner -> Audio FIR -> Packetizer pipeline.

Word packing (matches fir_downsampler M_AXIS_DATA):
  [15:0]  = Ch1_I (int16)
  [31:16] = Ch1_Q (int16)
  [47:32] = Ch2_I (int16)
  [63:48] = Ch2_Q (int16)

Example Usage:
    python3 gen_post_fir_stimulus.py --ms 1.5 --out /path/to/out/dir/post_fir_stim.hex
"""

import argparse
from pathlib import Path
import numpy as np

FS_POST_FIR = 25.6e6
NUM_BINS = 128
BIN_BW = FS_POST_FIR / NUM_BINS  # 200 kHz


def bin_to_baseband_hz(bin_idx: int) -> float:
    """Convert natural-order FFT bin (0..127) to signed baseband frequency (Hz)."""
    signed = bin_idx if bin_idx < (NUM_BINS // 2) else bin_idx - NUM_BINS
    return signed * BIN_BW


def make_fm_signal(t: np.ndarray, f_center_hz: float, f_mod_hz: float, f_dev_hz: float, amp_dbfs: float) -> np.ndarray:
    amp = 10.0 ** (amp_dbfs / 20.0)
    if f_mod_hz == 0.0 or f_dev_hz == 0.0:
        phase = 2.0 * np.pi * f_center_hz * t
    else:
        beta = f_dev_hz / f_mod_hz
        phase = 2.0 * np.pi * f_center_hz * t - beta * np.cos(2.0 * np.pi * f_mod_hz * t)
    return amp * np.exp(1j * phase)


def to_u16(x_float: np.ndarray) -> np.ndarray:
    q = np.clip(np.round(x_float * 32767.0), -32768, 32767).astype(np.int16)
    return q.view(np.uint16).astype(np.uint64)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ms", type=float, default=2.5, help="Stimulus duration in ms (default: 2.5 ms = 64,000 samples)")
    parser.add_argument("--out", type=Path, default=Path("post_fir_stim.hex"), help="Output hex file path")
    args = parser.parse_args()

    n_samples = int(round(FS_POST_FIR * args.ms * 1e-3))
    # Round to exact multiple of 128 samples
    n_samples = (n_samples // NUM_BINS) * NUM_BINS
    t = np.arange(n_samples, dtype=np.float64) / FS_POST_FIR

    rng = np.random.default_rng(42)
    noise_amp = 10.0 ** (-55.0 / 20.0) / np.sqrt(2.0)

    # --- Channel 1 Composite Baseband ---
    ch1 = (
        make_fm_signal(t, bin_to_baseband_hz(0) + 15e3, 0.0, 0.0, -12.0)       # Bin 0: +15 kHz CW offset
        + make_fm_signal(t, bin_to_baseband_hz(10), 1000.0, 75e3, -12.0)       # Bin 10: 1.0 kHz FM, +/-75 kHz
        + make_fm_signal(t, bin_to_baseband_hz(81), 2500.0, 40e3, -18.0)       # Bin 81: 2.5 kHz FM, +/-40 kHz
        + noise_amp * (rng.standard_normal(n_samples) + 1j * rng.standard_normal(n_samples))
    )

    # --- Channel 2 Composite Baseband ---
    ch2 = (
        make_fm_signal(t, bin_to_baseband_hz(10), 3300.0, 50e3, -12.0)         # Bin 10: 3.3 kHz FM (differs from Ch1)
        + make_fm_signal(t, bin_to_baseband_hz(40), 1500.0, 60e3, -15.0)       # Bin 40: 1.5 kHz FM
        + noise_amp * (rng.standard_normal(n_samples) + 1j * rng.standard_normal(n_samples))
    )

    peak = max(np.max(np.abs(ch1.real)), np.max(np.abs(ch1.imag)), np.max(np.abs(ch2.real)), np.max(np.abs(ch2.imag)))
    print(f"[INFO] Samples: {n_samples} ({n_samples / FS_POST_FIR * 1e3:.3f} ms) | Peak amplitude: {peak:.4f} FS")
    if peak >= 0.99:
        print("[WARN] Composite waveform clipped! Lower carrier dBFS values.")

    ch1_i = to_u16(ch1.real)
    ch1_q = to_u16(ch1.imag)
    ch2_i = to_u16(ch2.real)
    ch2_q = to_u16(ch2.imag)

    packed = (ch2_q << 48) | (ch2_i << 32) | (ch1_q << 16) | ch1_i

    with open(args.out, "w", encoding="ascii") as f:
        for word in packed:
            f.write(f"{int(word):016x}\n")

    print(f"[INFO] Wrote {len(packed)} 64-bit words to {args.out.resolve()}")


if __name__ == "__main__":
    main()