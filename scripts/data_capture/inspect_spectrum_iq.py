#!/usr/bin/env python3
"""
Load any capture_spectrum_iq.py (.json + .iq16), plot averaged spectrum &
waterfall in true RF order, and export GNU Radio complex64 (.bin) files
(both full-vector vlen=N_bins and single-bin scalar vlen=1).

examples:

python3 inspect_spectrum_iq 
"""

import argparse
import json
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt

EXPORT_CHUNK_FRAMES = 65536  # ~64 MB peak RAM per chunk even on multi-GB captures


def bins_to_rf_mhz(bins: list[int], center_rf_mhz: float, invert: bool) -> np.ndarray:
    signed = np.array([b if b < 64 else b - 128 for b in bins], dtype=np.float64)
    offset = (-signed if invert else signed) * 0.2
    return center_rf_mhz + offset


def open_capture(meta_path: Path):
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    bin_path = meta_path.parent / meta["data_file"]
    n_bins = meta["num_bins"]
    n_ch = meta["num_channels"]
    i16_per_frame = n_bins * n_ch * 2
    raw = np.memmap(bin_path, dtype="<i2", mode="r")
    total_frames = len(raw) // i16_per_frame
    return meta, raw, total_frames, n_bins, n_ch, i16_per_frame


def load_iq(meta_path: Path, max_frames: int = 20000):
    meta, raw, total_frames, n_bins, n_ch, i16_per_frame = open_capture(meta_path)
    n_frames = min(total_frames, max_frames) if max_frames > 0 else total_frames
    arr = raw[: n_frames * i16_per_frame].reshape(n_frames, n_bins, n_ch * 2)

    raw_peak = int(np.max(np.abs(arr)))
    raw_rms = float(np.sqrt(np.mean(arr.astype(np.float64) ** 2)))
    print(f"[RAW INT16] peak={raw_peak} counts ({20*np.log10(max(raw_peak,1)/32768.0):.1f} dBFS) | rms={raw_rms:.2f} counts")

    if n_ch == 2:
        ch1 = (arr[:, :, 0].astype(np.float32) + 1j * arr[:, :, 1].astype(np.float32)) / 32768.0
        ch2 = (arr[:, :, 2].astype(np.float32) + 1j * arr[:, :, 3].astype(np.float32)) / 32768.0
        return meta, ch1, ch2
    else:
        iq = (arr[:, :, 0].astype(np.float32) + 1j * arr[:, :, 1].astype(np.float32)) / 32768.0
        if meta["active_channel"] == 1:
            return meta, iq, None
        return meta, None, iq


def export_grc_bin(
    meta_path: Path,
    max_frames: int,
    gain: float,
    rf_order: bool,
    export_rf_mhz: float | None,
    ch_select: int | None,
):
    meta, raw, total_frames, n_bins, n_ch, i16_per_frame = open_capture(meta_path)
    n_frames = min(total_frames, max_frames) if max_frames > 0 else total_frames
    scale = np.float32(gain / 32768.0)

    rf_mhz = bins_to_rf_mhz(meta["enabled_bins"], meta["center_rf_mhz"], meta["invert_spectrum"])
    order = np.argsort(rf_mhz) if rf_order else np.arange(n_bins)
    rf_ordered = rf_mhz[order]

    stem = meta_path.with_suffix("")
    order_tag = "rf" if rf_order else "raw"

    # Decide which channels to export
    if n_ch == 2:
        channels = [1, 2] if ch_select is None else [ch_select]
    else:
        channels = [int(meta["active_channel"])]

    # Single-bin scalar export mode (--export-rf) vs full-vector mode
    single_col = None
    if export_rf_mhz is not None:
        single_col = int(np.argmin(np.abs(rf_mhz - export_rf_mhz)))
        matched_rf = rf_mhz[single_col]
        matched_raw_bin = meta["enabled_bins"][single_col]
        rf_tag = f"{matched_rf:.1f}".replace(".", "p")
        print(f"[EXPORT] Matched {export_rf_mhz:.2f} MHz -> {matched_rf:.2f} MHz (raw FFT bin {matched_raw_bin})")

    out_files = {}
    out_paths = {}
    for ch in channels:
        if single_col is not None:
            path = Path(f"{stem}_ch{ch}_{rf_tag}MHz_200k_cf32.bin")
        else:
            path = Path(f"{stem}_ch{ch}_v{n_bins}_{order_tag}_200k_cf32.bin")
        out_paths[ch] = path
        out_files[ch] = open(path, "wb")

    try:
        for start in range(0, n_frames, EXPORT_CHUNK_FRAMES):
            end = min(start + EXPORT_CHUNK_FRAMES, n_frames)
            chunk = raw[start * i16_per_frame : end * i16_per_frame].reshape(end - start, n_bins, n_ch * 2)

            for ch in channels:
                iq_off = 0 if (n_ch == 1 or ch == 1) else 2
                if single_col is not None:
                    i_part = chunk[:, single_col, iq_off].astype(np.float32) * scale
                    q_part = chunk[:, single_col, iq_off + 1].astype(np.float32) * scale
                else:
                    i_part = chunk[:, order, iq_off].astype(np.float32) * scale
                    q_part = chunk[:, order, iq_off + 1].astype(np.float32) * scale

                iq_c64 = np.empty(i_part.shape, dtype=np.complex64)
                iq_c64.real = i_part
                iq_c64.imag = q_part
                out_files[ch].write(iq_c64.tobytes())
    finally:
        for f in out_files.values():
            f.close()

    dur_sec = n_frames / 200e3
    for ch, path in out_paths.items():
        if single_col is not None:
            print(
                f"[EXPORT] Wrote {path} ({n_frames:,} samples = {dur_sec:.3f} s, gain={gain:g})\n"
                f"         GRC File Source: Output Type=Complex, Vec Length=1, Sample Rate=200e3"
            )
        else:
            print(
                f"[EXPORT] Wrote {path} ({n_frames:,} vectors = {dur_sec:.3f} s, gain={gain:g})\n"
                f"         GRC File Source: Output Type=Complex, Vec Length={n_bins}, Sample Rate=200e3\n"
                f"         GRC Vector Sink: x_start={rf_ordered[0]:.2f}, x_step=0.2 (order={order_tag})"
            )


def main():
    p = argparse.ArgumentParser(description="Inspect and export Eclypse Z7 I/Q captures to GNU Radio .bin files.")
    p.add_argument("meta_json", type=Path, help="Path to capture .json sidecar")
    p.add_argument("--max-frames", type=int, default=None, help="Max frames to process (default: 20000 for plot, all for export)")
    p.add_argument("--ch", type=int, choices=[1, 2], default=None, help="Channel to plot or export (default: 1 for plot, all for export)")
    p.add_argument("--export-grc", action="store_true", help="Export GNU Radio complex64 (.bin) files")
    p.add_argument("--export-rf", type=float, default=None, help="Export a single 200 kSPS bin closest to this RF MHz (vlen=1 .bin)")
    p.add_argument("--gain", type=float, default=1.0, help="Digital gain multiplier during .bin export (e.g., 2000 for -80 dBFS captures)")
    p.add_argument("--raw-bin-order", action="store_true", help="Keep raw ascending FFT bin order instead of RF-sorted order")
    p.add_argument("--fine-fft", type=int, default=64, help="Stage-2 FFT size per 200 kHz bin (1=coarse, 64=3.1kHz, 256=781Hz)")
    args = p.parse_args()

    if args.export_grc or args.export_rf is not None:
        export_grc_bin(
            meta_path=args.meta_json,
            max_frames=0 if args.max_frames is None else args.max_frames,
            gain=args.gain,
            rf_order=not args.raw_bin_order,
            export_rf_mhz=args.export_rf,
            ch_select=args.ch,
        )
        return

    plot_frames = 20000 if args.max_frames is None else args.max_frames
    plot_ch = 1 if args.ch is None else args.ch
    meta, ch1, ch2 = load_iq(args.meta_json, max_frames=plot_frames)
    iq = ch1 if (plot_ch == 1 and ch1 is not None) else (ch2 if ch2 is not None else ch1)
    ch_label = "Ch1" if iq is ch1 else "Ch2"

    print(
        f"[INFO] Mode={meta['mode']} | {ch_label} shape={iq.shape} "
        f"({iq.shape[0] / 200e3 * 1e3:.2f} ms @ 200 kSPS/bin) | drops={meta['dropped_packets']}"
    )

    rf_mhz = bins_to_rf_mhz(meta["enabled_bins"], meta["center_rf_mhz"], meta["invert_spectrum"])
    order = np.argsort(rf_mhz)
    rf_sorted = rf_mhz[order]
    iq_sorted = iq[:, order]

    n_fine = max(1, int(args.fine_fft))
    if n_fine == 1:
        rf_axis = rf_sorted
        pwr_lin = np.abs(iq_sorted) ** 2
        block_dt_ms = 1.0 / 200.0
    else:
        n_blocks = iq_sorted.shape[0] // n_fine
        blocks = iq_sorted[: n_blocks * n_fine].reshape(n_blocks, n_fine, iq_sorted.shape[1])
        if meta["invert_spectrum"]:
            blocks = np.conj(blocks)
        win = np.hanning(n_fine)[None, :, None].astype(np.float32)
        X = np.fft.fftshift(np.fft.fft(blocks * win, axis=1), axes=1)
        pwr_3d = (X.real * X.real + X.imag * X.imag) / (np.sum(win) ** 2)
        # (n_blocks, n_fine, n_bins) -> (n_blocks, n_bins * n_fine)
        pwr_lin = pwr_3d.transpose(0, 2, 1).reshape(n_blocks, -1)
        fine_offsets = np.fft.fftshift(np.fft.fftfreq(n_fine, d=1.0 / 0.2))
        rf_axis = (rf_sorted[:, None] + fine_offsets[None, :]).ravel()
        block_dt_ms = n_fine / 200.0

    avg_psd_db = 10.0 * np.log10(np.mean(pwr_lin, axis=0) + 1e-12)
    rbw_khz = 200.0 / n_fine

    n_rows = min(200, pwr_lin.shape[0])
    step = max(1, pwr_lin.shape[0] // n_rows)
    wf_blocks = (pwr_lin.shape[0] // step) * step
    wf_db = 10.0 * np.log10(
        np.mean(pwr_lin[:wf_blocks].reshape(-1, step, pwr_lin.shape[1]), axis=1) + 1e-12
    )
    t_max_ms = wf_blocks * block_dt_ms

    # Use half-bin edges so every waterfall pixel column centers directly under its spectrum point
    df = float(rf_axis[1] - rf_axis[0]) if len(rf_axis) > 1 else 0.2
    x_min = rf_axis[0] - 0.5 * df
    x_max = rf_axis[-1] + 0.5 * df

    fig = plt.figure(figsize=(13, 8), constrained_layout=True)
    gs = fig.add_gridspec(2, 2, width_ratios=[45, 1], height_ratios=[1, 1.2])

    ax1 = fig.add_subplot(gs[0, 0])
    ax2 = fig.add_subplot(gs[1, 0], sharex=ax1)
    cax = fig.add_subplot(gs[1, 1])  # Dedicated colorbar column (leaves top-right blank)

    ax1.plot(rf_axis, avg_psd_db, lw=0.8)
    ax1.set_title(
        f"{meta['mode'].upper()} {ch_label} High-Res PFB+FFT Spectrum "
        f"({len(rf_axis):,} bins, RBW={rbw_khz:.2f} kHz)"
    )
    ax1.set_ylabel("Power (dBFS)")
    ax1.set_xlim(x_min, x_max)
    ax1.tick_params(labelbottom=False)
    ax1.grid(True, alpha=0.35)

    im = ax2.imshow(
        wf_db,
        aspect="auto",
        origin="lower",
        extent=[x_min, x_max, 0.0, t_max_ms],
        cmap="viridis",
        interpolation="nearest",
    )
    ax2.set_xlabel("RF Frequency (MHz)")
    ax2.set_ylabel("Time (ms)")
    ax2.set_xlim(x_min, x_max)

    fig.colorbar(im, cax=cax, label="Power (dBFS)")
    plt.show()

    

    # fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(13, 8), sharex=True)
    # ax1.plot(rf_axis, avg_psd_db, lw=0.8)
    # ax1.set_title(
    #     f"{meta['mode'].upper()} {ch_label} High-Res PFB+FFT Spectrum "
    #     f"({len(rf_axis):,} bins, RBW={rbw_khz:.2f} kHz)"
    # )
    # ax1.set_ylabel("Power (dBFS)")
    # ax1.grid(True, alpha=0.35)

    # im = ax2.imshow(
    #     wf_db,
    #     aspect="auto",
    #     origin="lower",
    #     extent=[rf_axis[0], rf_axis[-1], 0.0, t_max_ms],
    #     cmap="viridis",
    # )
    # ax2.set_xlabel("RF Frequency (MHz)")
    # ax2.set_ylabel("Time (ms)")
    # fig.colorbar(im, ax=ax2, label="Power (dBFS)")
    # plt.tight_layout()
    # plt.show()


    # pwr_lin = np.abs(iq_sorted) ** 2
    # avg_psd_db = 10.0 * np.log10(np.mean(pwr_lin, axis=0) + 1e-12)

    # n_rows = min(200, iq_sorted.shape[0])
    # step = max(1, iq_sorted.shape[0] // n_rows)
    # wf_frames = (iq_sorted.shape[0] // step) * step
    # wf_db = 10.0 * np.log10(
    #     np.mean(pwr_lin[:wf_frames].reshape(-1, step, iq_sorted.shape[1]), axis=1) + 1e-12
    # )
    # t_max_ms = wf_frames / 200e3 * 1e3

    # fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 8), sharex=True)
    # ax1.plot(rf_sorted, avg_psd_db, lw=1.2)
    # ax1.set_title(f"{meta['mode'].upper()} {ch_label} Averaged Spectrum ({iq.shape[0]:,} frames, {meta['num_bins']} bins)")
    # ax1.set_ylabel("Power (dBFS)")
    # ax1.grid(True, alpha=0.35)

    # im = ax2.imshow(
    #     wf_db,
    #     aspect="auto",
    #     origin="lower",
    #     extent=[rf_sorted[0], rf_sorted[-1], 0.0, t_max_ms],
    #     cmap="viridis",
    # )
    # ax2.set_xlabel("RF Frequency (MHz)")
    # ax2.set_ylabel("Time (ms)")
    # fig.colorbar(im, ax=ax2, label="Power (dBFS)")
    # plt.tight_layout()
    # plt.show()


if __name__ == "__main__":
    main()