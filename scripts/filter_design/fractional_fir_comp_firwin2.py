#!/usr/bin/env python3
"""
Fractional Rate CIC-Compensation FIR Designer (.coe Generator, firwin2 + Kaiser)
Target: Vivado FIR Compiler (L = 5, M = 6, 18-bit Signed Integer Coeffs)
Preceded by: Programmable N-Stage CIC Decimator (e.g., R = 16..2048, N = 5, D = 1)
"""

from pathlib import Path
import numpy as np
from scipy import signal
import matplotlib.pyplot as plt


def calc_minimax_r_cic(r_min: int, r_max: int) -> int:
    """
    Minimax-optimal CIC design rate across a programmable range [r_min, r_max].
    Splits worst-case finite-R passband droop mismatch evenly between r_min and r_max.
    """
    if r_min == r_max:
        return r_min
    return int(round(np.sqrt(2.0 / (1.0 / (r_min ** 2) + 1.0 / (r_max ** 2)))))


def calc_cic_mag(
    freqs_hz: np.ndarray,
    fs_cic_out: float,
    r_cic: int,
    n_stages: int,
    diff_delay: int,
) -> np.ndarray:
    """Exact magnitude response of an N-stage CIC decimator with rate R and differential delay D."""
    f_norm = freqs_hz / fs_cic_out
    out = np.ones_like(f_norm, dtype=np.float64)
    nz = np.abs(f_norm) > 1e-12
    num = np.sin(np.pi * f_norm[nz] * diff_delay)
    den = (r_cic * diff_delay) * np.sin(np.pi * f_norm[nz] / r_cic)
    safe_den = np.where(np.abs(den) < 1e-15, 1e-15, den)
    out[nz] = np.abs(num / safe_den) ** n_stages
    return out


def design_cic_comp_firwin2(
    fs_in_hz: float,
    r_min: int,
    r_max: int,
    n_stages: int,
    diff_delay: int,
    l_fir: int,
    m_fir: int,
    num_taps: int,
    coef_bits: int,
    passband_ratio: float,
    kaiser_atten_db: float = 90.0,
    n_grid: int = 16384,
):
    """
    Designs a Type I symmetric L/M polyphase rational resampling FIR filter via
    frequency sampling (firwin2) + Kaiser window that:
      1. Flattens N-stage CIC droop across [0, passband_ratio * f_nyq_out]
      2. Rolls off smoothly via a raised cosine across [f_pass, f_stop]
      3. Rejects L interpolation images and M decimation aliases above f_stop
      4. Scales taps so each polyphase branch sums to an exact power of 2
    """
    if num_taps % 2 != 1 or num_taps % l_fir != 0:
        raise ValueError(
            f"NUM_TAPS ({num_taps}) must be an odd multiple of L_FIR ({l_fir}) "
            f"for symmetric, zero-pad-free polyphase branches (e.g., 245, 295, 395)."
        )

    r_opt = calc_minimax_r_cic(r_min, r_max)

    fs_cic_out = fs_in_hz / float(r_opt)
    fs_virt = fs_cic_out * float(l_fir)
    fs_out = fs_virt / float(m_fir)
    f_nyq_out = 0.5 * fs_out

    f_pass = passband_ratio * f_nyq_out
    f_stop = 2.0 * f_nyq_out - f_pass  # Alias-free stopband edge (= 0.5 * fs_cic_out at 80% of 5/6)

    # Dense frequency grid on [0, fs_virt / 2] for firwin2
    freqs = np.linspace(0.0, 0.5 * fs_virt, n_grid)
    desired_mag = np.zeros_like(freqs)

    # Inverse-CIC pre-emphasis across [0, f_pass]
    pb_mask = freqs <= f_pass
    cic_pb = calc_cic_mag(freqs[pb_mask], fs_cic_out, r_opt, n_stages, diff_delay)
    desired_mag[pb_mask] = 1.0 / cic_pb

    # Smooth raised-cosine roll-off across [f_pass, f_stop]
    trans_mask = (freqs > f_pass) & (freqs < f_stop)
    f_tr = freqs[trans_mask]
    edge_gain = float(desired_mag[pb_mask][-1])
    desired_mag[trans_mask] = edge_gain * 0.5 * (
        1.0 + np.cos(np.pi * (f_tr - f_pass) / (f_stop - f_pass))
    )

    beta = signal.kaiser_beta(kaiser_atten_db)
    h_float = signal.firwin2(
        num_taps,
        freqs,
        desired_mag,
        nfreqs=n_grid * 2 + 1,
        window=("kaiser", beta),
        fs=fs_virt,
    )
    # Enforce exact floating-point symmetry before integer quantization
    h_float = 0.5 * (h_float + h_float[::-1])

    # Scale so each of the L polyphase branches sums to the largest fitting power of 2
    max_int = (1 << (coef_bits - 1)) - 1
    branch_shift = coef_bits - 2  # e.g., 16 -> branch sum = 65536 for 18-bit signed coeffs
    while branch_shift > 0:
        target_branch_sum = float(1 << branch_shift)
        scale = (l_fir * target_branch_sum) / np.sum(h_float)
        if np.max(np.abs(h_float * scale)) <= max_int:
            break
        branch_shift -= 1

    h_int = np.round(h_float * scale).astype(np.int64)
    branch_sums = [int(np.sum(h_int[p::l_fir])) for p in range(l_fir)]

    # Unity-DC normalized float/quantized taps (divide by branch sum = sum(h) / L)
    h_float_norm = h_float / (np.sum(h_float) / float(l_fir))
    h_quant_norm = h_int / (float(np.sum(h_int)) / float(l_fir))

    meta = {
        "method": "firwin2",
        "fs_in_hz": fs_in_hz,
        "r_min": r_min,
        "r_max": r_max,
        "r_opt": r_opt,
        "n_stages": n_stages,
        "diff_delay": diff_delay,
        "l_fir": l_fir,
        "m_fir": m_fir,
        "num_taps": num_taps,
        "taps_per_branch": num_taps // l_fir,
        "coef_bits": coef_bits,
        "passband_ratio": passband_ratio,
        "kaiser_atten_db": kaiser_atten_db,
        "branch_shift": branch_shift,
        "target_branch_sum": 1 << branch_shift,
        "branch_sums": branch_sums,
        "peak_int": int(np.max(np.abs(h_int))),
        "max_int": max_int,
    }
    return h_float_norm, h_quant_norm, h_int, meta


def write_int_coe(filepath: Path, h_int: np.ndarray, meta: dict):
    """Write exact signed integer coefficients for Vivado FIR Compiler (Integer_Coefficients)."""
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(
            f"; Vivado {meta['l_fir']}/{meta['m_fir']} Fractional CIC-Comp FIR "
            f"(firwin2 Kaiser {meta['kaiser_atten_db']:.0f} dB, Integer Coeffs)\n"
            f"; CIC: N={meta['n_stages']}, D={meta['diff_delay']}, "
            f"R_range=[{meta['r_min']}..{meta['r_max']}], R_opt={meta['r_opt']}\n"
            f"; FIR: {meta['num_taps']} taps ({meta['taps_per_branch']}/branch), "
            f"{meta['coef_bits']}-bit signed, unity DC right-shift = {meta['branch_shift']} bits\n"
        )
        f.write("radix=10;\n")
        f.write("coefdata=\n")
        strs = [str(int(c)) for c in h_int]
        lines = [", ".join(strs[i : i + 8]) for i in range(0, len(strs), 8)]
        f.write(",\n".join(lines) + ";\n")
    print(f"[INFO] Wrote {filepath.resolve()}")


def write_float_coe(filepath: Path, h_float_dc: np.ndarray, meta: dict):
    """
    Write DC-normalized float64 coefficients (sum = 1.0 -> 0.00 dB DC in Vivado)
    for Vivado FIR Compiler: Quantize_Only + Best Precision Fractional Bits (18-bit Signed).
    """
    # Normalize prototype filter sum to exact 1.0 (0.00 dB at DC in Vivado Freq Response)
    taps_dc = h_float_dc / np.sum(h_float_dc)

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(
            f"; Vivado {meta['l_fir']}/{meta['m_fir']} Fractional CIC-Comp FIR "
            f"(firwin2 Kaiser {meta['kaiser_atten_db']:.0f} dB, Normalized Float Coeffs)\n"
            f"; CIC: N={meta['n_stages']}, D={meta['diff_delay']}, "
            f"R_range=[{meta['r_min']}..{meta['r_max']}], R_opt={meta['r_opt']}\n"
            f"; FIR: {meta['num_taps']} taps ({meta['taps_per_branch']}/branch), "
            f"Vivado setting: Quantize_Only + Best Precision, Signed {meta['coef_bits']}-bit\n"
        )
        f.write("radix=10;\n")
        f.write("coefdata=\n")
        strs = [f"{c:0.18f}" for c in taps_dc]
        lines = [", ".join(strs[i : i + 4]) for i in range(0, len(strs), 4)]
        f.write(",\n".join(lines) + ";\n")
    print(
        f"[INFO] Wrote {filepath.resolve()} "
        f"({len(taps_dc)} taps, sum={np.sum(taps_dc):.12f}, peak={np.max(np.abs(taps_dc)):.6f})"
    )


def print_summary(h_quant_norm: np.ndarray, h_int: np.ndarray, meta: dict):
    """Print Vivado FIR Compiler settings and quantitative filter metrics across R_min..R_max."""
    n_fft = 65536
    f_norm_cic, H_fir = signal.freqz(h_quant_norm, worN=n_fft, fs=float(meta["l_fir"]))
    H_fir_norm = H_fir / np.abs(H_fir[0])

    f_nyq_out_norm = 0.5 * meta["l_fir"] / meta["m_fir"]
    f_pass_norm = meta["passband_ratio"] * f_nyq_out_norm
    f_stop_norm = 2.0 * f_nyq_out_norm - f_pass_norm

    pb_mask = f_norm_cic <= f_pass_norm
    sb_mask = f_norm_cic >= f_stop_norm
    stopband_atten_db = -20.0 * np.log10(np.maximum(np.max(np.abs(H_fir_norm[sb_mask])), 1e-12))

    print("\n" + "=" * 72)
    print(
        f"CIC-COMP FIR SUMMARY [firwin2 Kaiser {meta['kaiser_atten_db']:.0f} dB] "
        f"({meta['l_fir']}/{meta['m_fir']} rate, {meta['num_taps']} taps, {meta['coef_bits']}-bit)"
    )
    print("=" * 72)
    print(f"  Minimax R_opt        : {meta['r_opt']}  (covers R = {meta['r_min']} .. {meta['r_max']})")
    print(f"  Taps / Polyphase Arm : {meta['taps_per_branch']}  (exact Type I symmetry: {np.array_equal(h_int, h_int[::-1])})")
    print(f"  Peak Coeff Magnitude : {meta['peak_int']} / {meta['max_int']} ({100.0 * meta['peak_int'] / meta['max_int']:.1f}% FS)")
    print(f"  Branch Sums (L={meta['l_fir']})    : {meta['branch_sums']}  (target = 2^{meta['branch_shift']} = {meta['target_branch_sum']})")
    print(f"  FIR Stopband Atten   : {stopband_atten_db:.2f} dB  (f >= {f_stop_norm / f_nyq_out_norm:.2f} * f_nyq_out)")

    test_rates = sorted(set([meta["r_min"], meta["r_opt"], meta["r_max"]]))
    print("\n  Passband Ripple Across Programmable CIC Rates:")
    for r in test_rates:
        H_cic = calc_cic_mag(f_norm_cic[pb_mask], 1.0, r, meta["n_stages"], meta["diff_delay"])
        pb_db = 20.0 * np.log10(np.maximum(np.abs(H_fir_norm[pb_mask]) * H_cic, 1e-12))
        print(
            f"    R = {r:4d} -> min: {np.min(pb_db):+.4f} dB, "
            f"max: {np.max(pb_db):+.4f} dB, peak |err|: {np.max(np.abs(pb_db)):.4f} dB"
        )

    print("\n  Vivado FIR Compiler Settings:")
    print(f"    Filter Type        : Decimation / Interpolation -> Fractional ({meta['l_fir']} / {meta['m_fir']})")
    print(f"    Quantization       : Integer_Coefficients")
    print(f"    Coefficient Type   : Signed, Width = {meta['coef_bits']} bits")
    print(f"    Unity DC Scaling   : Right-shift by {meta['branch_shift']} bits (or let FIR Compiler Output Rounding match)")
    print("=" * 72 + "\n")


def plot_cic_comp_multirate(h_quant_norm: np.ndarray, meta: dict):
    """Window 1: Wideband cascade + passband flatness overlay across R_min, R_opt, and R_max."""
    to_db = lambda x: 20.0 * np.log10(np.maximum(np.abs(x), 1e-12))

    n_fft = 65536
    f_cic, H_fir = signal.freqz(h_quant_norm, worN=n_fft, fs=float(meta["l_fir"]))
    H_fir_norm = H_fir / np.abs(H_fir[0])

    f_nyq_out_norm = 0.5 * meta["l_fir"] / meta["m_fir"]
    f_norm_nyq = f_cic / f_nyq_out_norm

    H_cic_opt = calc_cic_mag(f_cic, 1.0, meta["r_opt"], meta["n_stages"], meta["diff_delay"])
    H_tot_opt_db = to_db(np.abs(H_fir_norm) * H_cic_opt)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 8), constrained_layout=True)
    fig.canvas.manager.set_window_title("Window 1: firwin2 CIC + Comp FIR (Multi-Rate Flatness)")

    ax1.plot(
        f_norm_nyq, to_db(H_cic_opt), "--", color="#ff7f0e",
        label=f"Raw CIC (R_opt={meta['r_opt']}, N={meta['n_stages']}, D={meta['diff_delay']})", alpha=0.8,
    )
    ax1.plot(
        f_norm_nyq, to_db(H_fir_norm), ":", color="#1f77b4",
        label=f"{meta['l_fir']}/{meta['m_fir']} firwin2 Comp FIR Alone ({meta['num_taps']} Taps)", alpha=0.85,
    )
    ax1.plot(f_norm_nyq, H_tot_opt_db, color="#2ca02c", linewidth=2.0, label="Combined Cascade (CIC + Comp FIR)")
    ax1.axvline(
        meta["passband_ratio"], color="black", linestyle="--", alpha=0.6,
        label=f"Flat Passband Edge ({meta['passband_ratio']*100:.0f}% Nyquist)",
    )
    ax1.axvline(1.0, color="#d62728", linestyle="-.", alpha=0.8, label="Output Nyquist (100%)")
    ax1.set_title(
        f"1. Wideband Response: {meta['n_stages']}-Stage CIC + "
        f"{meta['l_fir']}/{meta['m_fir']} firwin2 Comp FIR (Kaiser {meta['kaiser_atten_db']:.0f} dB)"
    )
    ax1.set_xlabel("Normalized Frequency (Multiple of Output Nyquist f_s,out / 2)")
    ax1.set_ylabel("Magnitude (dB)")
    ax1.set_xlim(0, min(3.0, f_norm_nyq[-1]))
    ax1.set_ylim(-135, 15)
    ax1.grid(True, which="both", alpha=0.4)
    ax1.legend(loc="upper right")

    test_rates = sorted(set([meta["r_min"], meta["r_opt"], meta["r_max"]]))
    colors = ["#1f77b4", "#2ca02c", "#d62728"]
    pb_zoom_mask = f_norm_nyq <= meta["passband_ratio"] * 1.05
    max_err = 0.0

    for idx, r in enumerate(test_rates):
        H_cic_r = calc_cic_mag(f_cic[pb_zoom_mask], 1.0, r, meta["n_stages"], meta["diff_delay"])
        pb_db = to_db(np.abs(H_fir_norm[pb_zoom_mask]) * H_cic_r)
        in_pb = f_norm_nyq[pb_zoom_mask] <= meta["passband_ratio"]
        peak_err = np.max(np.abs(pb_db[in_pb]))
        max_err = max(max_err, peak_err)
        ax2.plot(
            f_norm_nyq[pb_zoom_mask],
            pb_db,
            linewidth=1.8,
            color=colors[idx % len(colors)],
            label=f"R = {r} (peak |err| = {peak_err:.4f} dB)",
        )

    ax2.axvline(
        meta["passband_ratio"], color="black", linestyle="--", alpha=0.6,
        label=f"Passband Edge ({meta['passband_ratio']*100:.0f}% Nyquist)",
    )
    ax2.set_title("2. Passband Flatness Across Programmable CIC Rates (Single Coefficient Set)")
    ax2.set_xlabel("Normalized Frequency (Fraction of Output Nyquist)")
    ax2.set_ylabel("Passband Ripple (dB)")
    ax2.set_xlim(0, meta["passband_ratio"] * 1.05)
    ylim = max(0.05, max_err * 2.5)
    ax2.set_ylim(-ylim, ylim)
    ax2.grid(True, which="both", alpha=0.4)
    ax2.legend(loc="lower left")


def plot_system_aliasing(
    h_float_norm: np.ndarray,
    h_quant_norm: np.ndarray,
    meta: dict,
    plot_r_cic: int,
):
    """Window 2: Physical frequency cascade, true CIC first-lobe alias floor, and FIR resampling alias."""
    to_db = lambda x: 20.0 * np.log10(np.maximum(np.abs(x), 1e-12))

    fs_cic_out = meta["fs_in_hz"] / float(plot_r_cic)
    fs_virt = fs_cic_out * float(meta["l_fir"])
    fs_out = fs_virt / float(meta["m_fir"])
    f_nyq_out = 0.5 * fs_out
    f_pass = meta["passband_ratio"] * f_nyq_out
    f_stop = 2.0 * f_nyq_out - f_pass

    if fs_out < 1.0e6:
        unit_scale, unit_label = 1e3, "kHz"
    else:
        unit_scale, unit_label = 1e6, "MHz"

    n_fft = 65536
    freqs_hz, H_flt = signal.freqz(h_float_norm, worN=n_fft, fs=fs_virt)
    _, H_qnt = signal.freqz(h_quant_norm, worN=n_fft, fs=fs_virt)
    H_flt_norm = H_flt / np.abs(H_flt[0])
    H_qnt_norm = H_qnt / np.abs(H_qnt[0])

    H_cic = calc_cic_mag(freqs_hz, fs_cic_out, plot_r_cic, meta["n_stages"], meta["diff_delay"])
    mag_flt_db = to_db(np.abs(H_flt_norm) * H_cic)
    mag_qnt_db = to_db(np.abs(H_qnt_norm) * H_cic)
    mag_fir_db = to_db(H_qnt_norm)

    base_mask = freqs_hz <= f_nyq_out
    f_base_hz = freqs_hz[base_mask]

    # 1. FIR-stage worst-case folded aliasing (from M-fold decimation of [f_nyq_out, fs_virt/2])
    fir_folded_db = np.full_like(f_base_hz, -160.0)
    for k in range(1, meta["m_fir"] + 1):
        for f_alias in (k * fs_out - f_base_hz, k * fs_out + f_base_hz):
            valid = (f_alias >= f_nyq_out) & (f_alias <= 0.5 * fs_virt)
            if np.any(valid):
                fir_folded_db[valid] = np.maximum(
                    fir_folded_db[valid],
                    np.interp(f_alias[valid], freqs_hz, mag_fir_db),
                )

    # 2. True CIC first-lobe alias floor (folds onto f_base BEFORE the FIR sees it)
    H_cic_fold = calc_cic_mag(fs_cic_out - f_base_hz, fs_cic_out, plot_r_cic, meta["n_stages"], meta["diff_delay"])
    cic_first_lobe_db = to_db(H_cic_fold * np.abs(H_qnt_norm[base_mask]))

    f_plot = freqs_hz / unit_scale
    f_base_plot = f_base_hz / unit_scale
    f_pass_p = f_pass / unit_scale
    f_stop_p = f_stop / unit_scale
    f_nyq_p = f_nyq_out / unit_scale

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 9), constrained_layout=True)
    fig.canvas.manager.set_window_title(f"Window 2: firwin2 Aliasing & Quantization at R={plot_r_cic}")
    fig.suptitle(
        f"firwin2 Evaluated at R={plot_r_cic}: {meta['fs_in_hz']/1e6:.2f} MSPS -> "
        f"{fs_cic_out/unit_scale:.2f} {unit_label} -> {fs_out/unit_scale:.2f} {unit_label}\n"
        f"({meta['num_taps']} Taps, {meta['coef_bits']}-bit Signed Int, Passband = {f_pass_p:.2f} {unit_label})",
        fontsize=12,
        fontweight="bold",
    )

    ax1.plot(f_plot, mag_fir_db, label=f"FIR Alone ({meta['coef_bits']}-bit)", linewidth=1.2, alpha=0.6, color="#1f77b4")
    ax1.plot(f_plot, mag_qnt_db, label="CIC + FIR Cascade", linewidth=1.8, color="#2ca02c")
    ax1.plot(f_base_plot, fir_folded_db, label="Worst-Case FIR Resampling Alias",
             color="crimson", linestyle="-.", linewidth=1.4)
    ax1.plot(f_base_plot, cic_first_lobe_db, label="True CIC 1st-Lobe Alias Floor (Pre-FIR)",
             color="#9467bd", linestyle=":", linewidth=1.8)
    ax1.axvspan(f_pass_p, f_stop_p, color="orange", alpha=0.15, label="Raised-Cosine Transition")
    ax1.axvline(f_pass_p, color="green", linestyle="--", linewidth=1.2, label=f"Passband ({f_pass_p:.2f} {unit_label})")
    ax1.axvline(f_stop_p, color="red", linestyle="--", linewidth=1.2, label=f"Stopband ({f_stop_p:.2f} {unit_label})")
    ax1.axvline(f_nyq_p, color="black", linestyle=":", label=f"Output Nyquist ({f_nyq_p:.2f} {unit_label})")
    ax1.set_xlim(0, (0.5 * fs_virt) / unit_scale)
    ax1.set_ylim(-135, 12)
    ax1.set_xlabel(f"Frequency ({unit_label})")
    ax1.set_ylabel("Magnitude (dB)")
    ax1.grid(True, which="both", alpha=0.4)
    ax1.legend(loc="upper right", fontsize=8.5, ncol=2)

    pb_mask = freqs_hz <= f_pass
    max_ripple = np.max(np.abs(mag_qnt_db[pb_mask]))
    ax2.plot(f_plot[pb_mask], mag_flt_db[pb_mask], label="Float64 Cascade", linewidth=1.6, color="#1f77b4")
    ax2.plot(f_plot[pb_mask], mag_qnt_db[pb_mask], label=f"Quantized ({meta['coef_bits']}-bit Int) Cascade",
             linestyle="--", linewidth=1.6, color="#ff7f0e")
    ax2.axvline(f_pass_p, color="green", linestyle="--", linewidth=1.2, label=f"Passband Edge ({f_pass_p:.2f} {unit_label})")
    ax2.set_title(
        f"Float64 vs. {meta['coef_bits']}-Bit Integer Quantization Ripple at R={plot_r_cic} "
        f"(Peak: +/- {max_ripple:.4f} dB)"
    )
    ax2.set_xlim(0, f_pass_p * 1.05)
    ylim = max(0.02, max_ripple * 2.5)
    ax2.set_ylim(-ylim, ylim)
    ax2.set_xlabel(f"Frequency ({unit_label})")
    ax2.set_ylabel("Magnitude (dB)")
    ax2.grid(True, which="both", alpha=0.4)
    ax2.legend(loc="upper right")


if __name__ == "__main__":
    # =========================================================================
    # CONFIGURATION PARAMETERS
    # =========================================================================
    FS_IN_HZ        = 122.88e6  # Zmod SDR ADC clock (122.88 MSPS)
    R_CIC_MIN       = 16        # Lowest programmable CIC decimation rate
    R_CIC_MAX       = 1024      # Highest programmable CIC decimation rate
    PLOT_R_CIC      = 256       # Operating rate to display in Window 2 (256 -> 400 kSPS)
    N_STAGES        = 5         # CIC stages (N)
    DIFF_DELAY      = 1         # CIC differential delay (M/D = 1)
    L_FIR           = 5         # Rational FIR interpolation factor (L)
    M_FIR           = 6         # Rational FIR decimation factor (M)
    NUM_TAPS        = 395       # Odd multiple of L_FIR (try 245, 295, or 395 to compare)
    COEF_BITS       = 18        # 18-bit signed integers (native DSP48E1 B-port)
    PASSBAND_RATIO  = 0.80      # Flat passband fraction of output Nyquist
    KAISER_ATTEN_DB = 90.0      # Target Kaiser window stopband attenuation in dB
    COE_TYPE        = 'float'   # coefficeint type 'float' -normalized float, 'int' unnormalized int
    OUTPUT_FILE     = Path(
        f"L{L_FIR}_M{M_FIR}_N{N_STAGES}_R{R_CIC_MIN}-{R_CIC_MAX}_{NUM_TAPS}taps_{COEF_BITS}b_{COE_TYPE}.coe"
    )
    # =========================================================================

    # design FIR compensation filter
    h_flt, h_qnt, h_int, meta = design_cic_comp_firwin2(
        fs_in_hz=FS_IN_HZ,
        r_min=R_CIC_MIN,
        r_max=R_CIC_MAX,
        n_stages=N_STAGES,
        diff_delay=DIFF_DELAY,
        l_fir=L_FIR,
        m_fir=M_FIR,
        num_taps=NUM_TAPS,
        coef_bits=COEF_BITS,
        passband_ratio=PASSBAND_RATIO,
        kaiser_atten_db=KAISER_ATTEN_DB,
    )

    # write coefficeints to .coe file
    if COE_TYPE.lower() == "float":
        write_float_coe(OUTPUT_FILE, h_flt, meta)
    else:
        write_int_coe(OUTPUT_FILE, h_int, meta)

    # summarize and plot
    print_summary(h_qnt, h_int, meta)
    plot_cic_comp_multirate(h_qnt, meta)
    plot_system_aliasing(h_flt, h_qnt, meta, plot_r_cic=PLOT_R_CIC)
    plt.show()