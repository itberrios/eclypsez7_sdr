#!/usr/bin/env python3
"""
Fractional Rate CIC-Compensation FIR Designer (.coe Generator)
Target: Vivado FIR Compiler (e.g. L = 5, M = 6, 4 Paths, 18-bit Coeffs)
Preceded by: N-Stage CIC Decimator (e.g. R = 4)
"""

from pathlib import Path
import numpy as np
from scipy import signal
import matplotlib.pyplot as plt


def calc_cic_mag(freqs_hz: np.ndarray, fs_cic_out: float, r_cic: int, n_stages: int, diff_delay: int) -> np.ndarray:
    """Exact magnitude response of an N-stage CIC decimator with rate R and differential delay D."""
    f_norm = freqs_hz / fs_cic_out  # Normalized to CIC output sample rate
    out = np.ones_like(f_norm, dtype=np.float64)
    nz = np.abs(f_norm) > 1e-12
    num = np.sin(np.pi * f_norm[nz] * diff_delay)
    den = (r_cic * diff_delay) * np.sin(np.pi * f_norm[nz] / r_cic)
    # Guard against exact zeros at integer multiples of R
    safe_den = np.where(np.abs(den) < 1e-15, 1e-15, den)
    out[nz] = np.abs(num / safe_den) ** n_stages
    return out


def design_cic_comp_fractional_fir(
    fs_in_hz: float,
    r_cic: int,
    n_stages: int,
    diff_delay: int,
    l_fir: int,
    m_fir: int,
    num_taps: int,
    coef_bits: int,
    passband_ratio: float,
    kaiser_atten_db: float,
    norm_mode: str = "dc",
):
    """
    Designs a polyphase L/M rational resampling FIR filter that simultaneously:
    1. Compensates for the N-stage CIC sin(x)/x passband droop across the usable passband
    2. Rejects L interpolation images and M decimation aliases
    """
    if norm_mode not in ("dc", "peak"):
        raise ValueError(f"norm_mode must be 'dc' or 'peak', got '{norm_mode}'")

    fs_cic_out = fs_in_hz / float(r_cic)            # e.g., 122.88M / 4 = 30.72 MSPS
    fs_virt = fs_cic_out * float(l_fir)             # e.g., 30.72M * 5  = 153.60 MSPS
    fs_out = fs_virt / float(m_fir)                 # e.g., 153.60M / 6 = 25.60 MSPS
    f_nyq_in = 0.5 * fs_cic_out                     # 15.36 MHz
    f_nyq_out = 0.5 * fs_out                        # 12.80 MHz

    f_pass = passband_ratio * f_nyq_out             # e.g., 0.8 * 12.8M = 10.24 MHz
    f_stop = 2.0 * f_nyq_out - f_pass               # Alias-free stopband edge (15.36 MHz)

    # Dense frequency grid on [0, fs_virt / 2] for firwin2
    n_grid = 16384
    freqs = np.linspace(0.0, 0.5 * fs_virt, n_grid)
    desired_mag = np.zeros_like(freqs)

    # Inverse-CIC pre-emphasis across [0, f_pass]
    pb_mask = freqs <= f_pass
    cic_pb = calc_cic_mag(freqs[pb_mask], fs_cic_out, r_cic, n_stages, diff_delay)
    desired_mag[pb_mask] = 1.0 / cic_pb

    # Smooth raised-cosine roll-off across [f_pass, f_stop]
    trans_mask = (freqs > f_pass) & (freqs < f_stop)
    f_tr = freqs[trans_mask]
    edge_gain = float(desired_mag[pb_mask][-1])
    desired_mag[trans_mask] = edge_gain * 0.5 * (
        1.0 + np.cos(np.pi * (f_tr - f_pass) / (f_stop - f_pass))
    )

    # Synthesize linear-phase FIR using firwin2 with Kaiser window
    beta = signal.kaiser_beta(kaiser_atten_db)
    h_float = signal.firwin2(
        num_taps,
        freqs,
        desired_mag,
        nfreqs=n_grid * 2 + 1,
        window=("kaiser", beta),
        fs=fs_virt,
    )

    # Quantize to signed fixed-point integer grid
    max_int = (1 << (coef_bits - 1)) - 1
    peak_val = np.max(np.abs(h_float))
    h_int = np.clip(np.round((h_float / peak_val) * max_int), -(max_int + 1), max_int).astype(np.int64)

    # Normalize float & quantized coefficients according to NORM_MODE
    if norm_mode == "dc":
        h_float_norm = h_float / np.sum(h_float)
        h_quant_norm = h_int / float(np.sum(h_int))
    else:  # "peak"
        h_float_norm = h_float / np.max(np.abs(h_float))
        h_quant_norm = h_int / float(np.max(np.abs(h_int)))

    meta = {
        "fs_in_hz": fs_in_hz,
        "fs_hz": fs_cic_out,        # Input rate to the FIR stage
        "fs_virt": fs_virt,
        "fs_out": fs_out,
        "f_nyq_in": f_nyq_in,
        "f_nyq_out": f_nyq_out,
        "f_pass": f_pass,
        "f_stop": f_stop,
        "r_cic": r_cic,
        "n_stages": n_stages,
        "diff_delay": diff_delay,
        "l_fir": l_fir,
        "m_fir": m_fir,
        "passband_ratio": passband_ratio,
        "num_taps": num_taps,
        "coef_bits": coef_bits,
        "norm_mode": norm_mode,
    }
    return h_float_norm, h_quant_norm, h_int, meta


def write_float_coe(filepath: Path, taps_norm: np.ndarray, meta: dict):
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(
            f"; Vivado {meta['l_fir']}/{meta['m_fir']} Fractional Rate CIC-Compensation FIR "
            f"(R={meta['r_cic']}, N={meta['n_stages']}, D={meta['diff_delay']}, "
            f"{meta['num_taps']} Taps, {meta['coef_bits']}-bit, norm={meta['norm_mode']})\n"
        )
        f.write("radix=10;\n")
        f.write("coefdata=\n")
        strs = [f"{c:0.24f}" for c in taps_norm]
        lines = [", ".join(strs[i : i + 4]) for i in range(0, len(strs), 4)]
        f.write(",\n".join(lines) + ";\n")
    print(f"[INFO] Wrote {filepath.resolve()} ({len(taps_norm)} taps, sum={np.sum(taps_norm):.6f})")


def plot_cic_comp_response(h_quant_norm: np.ndarray, meta: dict):
    """Window 1: Normalized CIC droop, FIR pre-emphasis, and combined cascade."""
    to_db = lambda x: 20.0 * np.log10(np.maximum(np.abs(x), 1e-12))

    n_fft = 65536
    f_virt, H_fir = signal.freqz(h_quant_norm, worN=n_fft, fs=meta["fs_virt"])
    # Normalize FIR DC gain to 0 dB for plotting if peak-normalized
    H_fir_norm = H_fir / np.abs(H_fir[0])

    f_norm_nyq = f_virt / meta["f_nyq_out"]
    H_cic = calc_cic_mag(f_virt, meta["fs_hz"], meta["r_cic"], meta["n_stages"], meta["diff_delay"])
    H_tot_db = to_db(np.abs(H_fir_norm) * H_cic)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 8), constrained_layout=True)
    fig.canvas.manager.set_window_title("Window 1: CIC + Fractional Comp FIR Cascade")

    ax1.plot(f_norm_nyq, to_db(H_cic), "--", color="#ff7f0e",
             label=f"Raw CIC (R={meta['r_cic']}, N={meta['n_stages']}, D={meta['diff_delay']})", alpha=0.8)
    ax1.plot(f_norm_nyq, to_db(H_fir_norm), ":", color="#1f77b4",
             label=f"{meta['l_fir']}/{meta['m_fir']} Comp FIR Alone ({meta['num_taps']} Taps)", alpha=0.85)
    ax1.plot(f_norm_nyq, H_tot_db, color="#2ca02c", linewidth=2.0, label="Combined Cascade (CIC + Comp FIR)")
    ax1.axvline(meta["passband_ratio"], color="black", linestyle="--", alpha=0.6,
                label=f"Flat Passband Edge ({meta['passband_ratio']*100:.0f}% Nyquist)")
    ax1.axvline(1.0, color="#d62728", linestyle="-.", alpha=0.8, label="Output Nyquist Folding Edge (100%)")
    ax1.set_title(f"1. Wideband Response: {meta['n_stages']}-Stage CIC + {meta['l_fir']}/{meta['m_fir']} Compensation FIR")
    ax1.set_xlabel("Normalized Frequency (Multiple of Output Nyquist f_s,out / 2)")
    ax1.set_ylabel("Magnitude (dB)")
    ax1.set_xlim(0, 3.0)
    ax1.set_ylim(-135, 15)
    ax1.grid(True, which="both", alpha=0.4)
    ax1.legend(loc="upper right")

    ax2.plot(f_norm_nyq, to_db(H_cic), "--", color="#ff7f0e", label="Uncompensated CIC Droop")
    ax2.plot(f_norm_nyq, H_tot_db, color="#2ca02c", linewidth=2.0,
             label=f"Compensated Passband (R={meta['r_cic']} -> {meta['fs_out']/1e6:.2f} MSPS)")
    ax2.axvline(meta["passband_ratio"], color="black", linestyle="--", alpha=0.6,
                label=f"Usable Passband Edge ({meta['passband_ratio']*100:.0f}% Nyquist)")
    ax2.set_title("2. Passband Flatness Zoom")
    ax2.set_xlabel("Normalized Frequency (Fraction of Output Nyquist)")
    ax2.set_ylabel("Passband Ripple (dB)")
    ax2.set_xlim(0, 1.0)
    ax2.set_ylim(-6.0, 1.0)
    ax2.grid(True, which="both", alpha=0.4)
    ax2.legend(loc="lower left")


def plot_filter_response(h_float: np.ndarray, h_quant_norm: np.ndarray, meta: dict):
    """Window 2: MHz/MSPS Combined Response, Folded Aliasing, and In-Band Ripple."""
    n_fft = 65536
    freqs_hz, H_float = signal.freqz(h_float, worN=n_fft, fs=meta["fs_virt"])
    _, H_quant = signal.freqz(h_quant_norm, worN=n_fft, fs=meta["fs_virt"])

    # Normalize DC gain to 0 dB and multiply by CIC response for true system cascade
    H_cic = calc_cic_mag(freqs_hz, meta["fs_hz"], meta["r_cic"], meta["n_stages"], meta["diff_delay"])
    H_tot_float = (H_float / np.abs(H_float[0])) * H_cic
    H_tot_quant = (H_quant / np.abs(H_quant[0])) * H_cic

    mag_float_db = 20.0 * np.log10(np.maximum(np.abs(H_tot_float), 1e-12))
    mag_quant_db = 20.0 * np.log10(np.maximum(np.abs(H_tot_quant), 1e-12))
    freqs_mhz = freqs_hz / 1e6

    f_pass_mhz = meta["f_pass"] / 1e6
    f_nyq_out_mhz = meta["f_nyq_out"] / 1e6
    f_stop_mhz = meta["f_stop"] / 1e6
    fs_out = meta["fs_out"]

    # Compute worst-case folded aliasing into [0, f_nyq_out] across input Nyquist [0, fs_in/2]
    base_mask = freqs_hz <= meta["f_nyq_out"]
    f_base_hz = freqs_hz[base_mask]
    folded_alias_db = np.full_like(f_base_hz, -150.0)
    max_k = int(np.ceil((meta["fs_in_hz"] / 2.0) / fs_out)) + 1

    for k in range(1, max_k + 1):
        for f_alias in (k * fs_out - f_base_hz, k * fs_out + f_base_hz):
            valid = (f_alias >= meta["f_nyq_out"]) & (f_alias <= meta["fs_virt"] / 2.0)
            if np.any(valid):
                aliased_mag = np.interp(f_alias[valid], freqs_hz, mag_quant_db)
                folded_alias_db[valid] = np.maximum(folded_alias_db[valid], aliased_mag)

    fig, axes = plt.subplots(2, 1, figsize=(11, 10), constrained_layout=True)
    fig.canvas.manager.set_window_title("Window 2: Combined Aliasing & Passband Ripple (MHz)")
    fig.suptitle(
        f"CIC (R={meta['r_cic']}, N={meta['n_stages']}) + {meta['l_fir']}/{meta['m_fir']} Comp FIR "
        f"({meta['num_taps']} Taps, {meta['coef_bits']}-bit)\n"
        f"{meta['fs_in_hz']/1e6:.2f} MSPS -> {meta['fs_hz']/1e6:.2f} MSPS -> {fs_out/1e6:.2f} MSPS "
        f"(Passband = {f_pass_mhz:.2f} MHz, Nyquist = {f_nyq_out_mhz:.2f} MHz)",
        fontsize=12.5,
        fontweight="bold",
    )

    ax1 = axes[0]
    ax1.plot(freqs_mhz, mag_float_db, label="Float64 Cascade", linewidth=1.4, color="#1f77b4")
    ax1.plot(freqs_mhz, mag_quant_db, label=f"Quantized ({meta['coef_bits']}-bit) Cascade",
             linestyle="--", linewidth=1.4, color="#ff7f0e")
    ax1.plot(f_base_hz / 1e6, folded_alias_db, label="Worst-Case Folded Alias",
             color="crimson", linestyle="-.", linewidth=1.4)
    ax1.axvspan(f_pass_mhz, f_stop_mhz, color="orange", alpha=0.15, label="Transition Band")
    ax1.axvline(f_pass_mhz, color="green", linestyle="--", linewidth=1.2, label=f"Passband Edge ({f_pass_mhz:.2f} MHz)")
    ax1.axvline(f_stop_mhz, color="red", linestyle="--", linewidth=1.2, label=f"Stopband Edge ({f_stop_mhz:.2f} MHz)")
    ax1.axvline(f_nyq_out_mhz, color="black", linestyle=":", label=f"Output Nyquist ({f_nyq_out_mhz:.2f} MHz)")
    ax1.set_xlim(0, meta["fs_in_hz"] / 2e6)
    ax1.set_ylim(-130, 5)
    ax1.set_xlabel("Frequency (MHz)")
    ax1.set_ylabel("Magnitude (dB)")
    ax1.grid(True, which="both", alpha=0.4)
    ax1.legend(loc="upper right", fontsize=8.5, ncol=2)

    ax2 = axes[1]
    pass_mask = freqs_mhz <= f_pass_mhz
    ax2.plot(freqs_mhz[pass_mask], mag_float_db[pass_mask], label="Float64 Cascade", linewidth=1.5, color="#1f77b4")
    ax2.plot(freqs_mhz[pass_mask], mag_quant_db[pass_mask], label=f"Quantized ({meta['coef_bits']}-bit) Cascade",
             linestyle="--", color="#ff7f0e")
    ax2.axvline(f_pass_mhz, color="green", linestyle="--", linewidth=1.2, label=f"Passband Edge ({f_pass_mhz:.2f} MHz)")
    max_ripple = np.max(np.abs(mag_quant_db[pass_mask]))
    ax2.set_title(f"In-Band Passband Ripple (Peak Deviation: +/- {max_ripple:.4f} dB)")
    ax2.set_xlim(0, f_pass_mhz * 1.05)
    ax2.set_ylim(-max(0.05, max_ripple * 2.0), max(0.05, max_ripple * 2.0))
    ax2.set_xlabel("Frequency (MHz)")
    ax2.set_ylabel("Magnitude (dB)")
    ax2.grid(True, which="both", alpha=0.4)
    ax2.legend(loc="upper right")


if __name__ == "__main__":
    # =========================================================================
    # HARDCODED CONFIGURATION PARAMETERS
    # =========================================================================
    FS_IN_HZ        = 122.88e6  # ADC input sample rate in Hz
    R_CIC           = 4         # CIC decimation factor (122.88M / 4 = 30.72 MSPS)
    N_STAGES        = 5         # Number of CIC stages (N)
    DIFF_DELAY      = 1         # CIC differential delay (D = 1 or 2)
    L_FIR           = 5         # CIC-comp FIR interpolation factor (L)
    M_FIR           = 6         # CIC-comp FIR decimation factor (30.72M * 5 / 6 = 25.60 MSPS)
    NUM_TAPS        = 396       # Number of FIR taps (multiple of L*M = 30, e.g., 90, 120, 150)
    COEF_BITS       = 18        # Coefficient quantization bit width (18-bit for DSP48E1)
    PASSBAND_RATIO  = 0.8       # Flat passband fraction of final Nyquist (0.8 * 12.8 MHz = 10.24 MHz)
    KAISER_ATTEN_DB = 90.0      # Target Kaiser window stopband attenuation in dB
    NORM_MODE       = "dc"      # "dc" (sum = 1.0, 0 dB gain) or "peak" (max = 1.0)
    OUTPUT_FILE     = Path(f"cic_comp_R{R_CIC}_L{L_FIR}_M{M_FIR}_{NUM_TAPS}taps_{COEF_BITS}b.coe")
    # =========================================================================

    h_flt, h_qnt, _, meta = design_cic_comp_fractional_fir(
        fs_in_hz=FS_IN_HZ,
        r_cic=R_CIC,
        n_stages=N_STAGES,
        diff_delay=DIFF_DELAY,
        l_fir=L_FIR,
        m_fir=M_FIR,
        num_taps=NUM_TAPS,
        coef_bits=COEF_BITS,
        passband_ratio=PASSBAND_RATIO,
        kaiser_atten_db=KAISER_ATTEN_DB,
        norm_mode=NORM_MODE,
    )

    write_float_coe(OUTPUT_FILE, h_qnt, meta)
    plot_cic_comp_response(h_qnt, meta)
    plot_filter_response(h_flt, h_qnt, meta)
    plt.show()