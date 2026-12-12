#!/usr/bin/env python3
"""
Vivado FIR Compiler (.coe) Generator for Generic Fractional (L/M) Resampling
Target: Eclypse Z7 + Zmod SDR
"""

from pathlib import Path
import numpy as np
from scipy import signal
import matplotlib.pyplot as plt


def _freq_scale(fs_hz: float):
    """Select clean frequency/rate units based on input sample rate."""
    if fs_hz >= 1e6:
        return 1e6, "MHz", "MSPS"
    if fs_hz >= 1e3:
        return 1e3, "kHz", "kSPS"
    return 1.0, "Hz", "SPS"


def design_fractional_fir(
    fs_hz: float,
    interp_factor: int,
    decim_factor: int,
    taps_per_phase: int,
    coef_bits: int,
    passband_ratio: float,
    stopband_atten_db: float,
):
    """
    Designs a Type-I linear-phase polyphase prototype FIR for rational rate
    conversion (fs_out = fs_in * L / M) using a Kaiser-windowed sinc design.
    """
    if interp_factor < 1 or decim_factor < 1:
        raise ValueError("interp_factor and decim_factor must be >= 1")
    
    g = np.gcd(interp_factor, decim_factor)
    if g > 1:
        print(
            f"[WARN] L={interp_factor} and M={decim_factor} share gcd={g}. "
            f"Consider reducing to L={interp_factor // g}, M={decim_factor // g}."
        )

    # Scale prototype length with the larger rate factor; force odd for Type-I symmetry
    rate_scale = max(interp_factor, decim_factor)
    num_taps = rate_scale * taps_per_phase
    if num_taps % 2 == 0:
        num_taps -= 1

    fs_virt = fs_hz * interp_factor
    fs_out = fs_virt / decim_factor
    f_nyq_in = fs_hz / 2.0
    f_nyq_out = fs_out / 2.0
    f_nyq_virt = fs_virt / 2.0

    # Limiting Nyquist (handles both net decimation L < M and net interpolation L > M)
    f_nyq_lim = min(f_nyq_in, f_nyq_out)
    f_pass = f_nyq_lim * passband_ratio
    f_stop = f_nyq_lim
    f_cutoff = (f_pass + f_stop) / 2.0

    beta = signal.kaiser_beta(stopband_atten_db)

    h_float = signal.firwin(
        num_taps,
        cutoff=f_cutoff,
        window=("kaiser", beta),
        fs=fs_virt,
        scale=True,
    )

    # Signed fixed-point quantization
    max_int = (1 << (coef_bits - 1)) - 1
    peak_val = np.max(np.abs(h_float))
    scale_factor = max_int / peak_val

    h_quant_int = np.round(h_float * scale_factor).astype(np.int64)
    h_quant_int = np.clip(h_quant_int, -(1 << (coef_bits - 1)), max_int)

    dc_gain_int = np.sum(h_quant_int)
    h_quant_norm = h_quant_int / float(dc_gain_int)

    meta = {
        "fs_hz": fs_hz,
        "fs_virt": fs_virt,
        "fs_out": fs_out,
        "interp_factor": interp_factor,
        "decim_factor": decim_factor,
        "num_taps": num_taps,
        "taps_per_phase": taps_per_phase,
        "taps_per_interp_branch": np.ceil(num_taps / interp_factor),
        "coef_bits": coef_bits,
        "f_pass": f_pass,
        "f_stop": f_stop,
        "f_cutoff": f_cutoff,
        "f_nyq_in": f_nyq_in,
        "f_nyq_out": f_nyq_out,
        "f_nyq_virt": f_nyq_virt,
        "f_nyq_lim": f_nyq_lim,
        "dc_gain_int": dc_gain_int,
    }
    return h_float, h_quant_int, h_quant_norm, meta


def write_vivado_coe(filepath: Path, coeffs_int: np.ndarray, meta: dict):
    scale, f_unit, r_unit = _freq_scale(meta["fs_hz"])
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("; ===========================================================================\n")
        f.write("; Vivado FIR Compiler Fractional Resampling Coefficient File (.coe)\n")
        f.write(f"; Input Sample Rate   : {meta['fs_hz'] / scale:.3f} {r_unit}\n")
        f.write(f"; Resampling Ratio    : L = {meta['interp_factor']}, M = {meta['decim_factor']}\n")
        f.write(f"; Virtual Filter Rate : {meta['fs_virt'] / scale:.3f} {r_unit}\n")
        f.write(f"; Output Sample Rate  : {meta['fs_out'] / scale:.3f} {r_unit}\n")
        f.write(f"; Passband Edge       : {meta['f_pass'] / scale:.3f} {f_unit}\n")
        f.write(f"; Stopband Edge       : {meta['f_stop'] / scale:.3f} {f_unit}\n")
        f.write(
            f"; Total Taps          : {meta['num_taps']} "
            f"({meta['taps_per_interp_branch']} taps/interp branch)\n"
        )
        f.write(f"; Coefficient Width   : {meta['coef_bits']}-bit Quantized Float (DC Sum = 1.0)\n")
        f.write("; ===========================================================================\n")
        f.write("radix=10;\n")
        f.write("coefdata=\n")

        dc_sum = float(np.sum(coeffs_int))
        coeff_strs = [f"{(float(c) / dc_sum):0.16f}" for c in coeffs_int]
        lines = [", ".join(coeff_strs[i : i + 8]) for i in range(0, len(coeff_strs), 8)]
        f.write(",\n".join(lines) + ";\n")

    print(f"[INFO] Saved Vivado .coe file to: {filepath.resolve()}")
    print(
        f"[INFO] {meta['fs_hz']/scale:.2f} {r_unit} * ({meta['interp_factor']}/{meta['decim_factor']}) "
        f"-> {meta['fs_out']/scale:.2f} {r_unit} | {meta['num_taps']} taps "
        f"| Passband: {meta['f_pass']/scale:.2f} {f_unit}"
    )


def plot_filter_response(h_float: np.ndarray, h_quant_norm: np.ndarray, meta: dict):
    scale, f_unit, r_unit = _freq_scale(meta["fs_hz"])
    n_fft = 65536
    freqs_hz, H_float = signal.freqz(h_float, worN=n_fft, fs=meta["fs_virt"])
    _, H_quant = signal.freqz(h_quant_norm, worN=n_fft, fs=meta["fs_virt"])

    mag_float_db = 20.0 * np.log10(np.maximum(np.abs(H_float), 1e-12))
    mag_quant_db = 20.0 * np.log10(np.maximum(np.abs(H_quant), 1e-12))
    freqs_scaled = freqs_hz / scale

    f_pass_s = meta["f_pass"] / scale
    f_stop_s = meta["f_stop"] / scale
    f_nyq_out_s = meta["f_nyq_out"] / scale
    f_nyq_lim = meta["f_nyq_lim"]

    # Worst-case folded aliasing/imaging into [0, f_nyq_lim] across full virtual Nyquist [0, fs_virt/2]
    base_mask = freqs_hz <= f_nyq_lim
    f_base_hz = freqs_hz[base_mask]
    folded_alias_db = np.full_like(f_base_hz, -150.0)

    fs_out = meta["fs_out"]
    f_nyq_virt = meta["f_nyq_virt"]
    max_k = int(np.ceil(f_nyq_virt / fs_out)) + 1

    for k in range(1, max_k + 1):
        for f_alias in (k * fs_out - f_base_hz, k * fs_out + f_base_hz):
            valid = (f_alias >= meta["f_nyq_out"]) & (f_alias <= f_nyq_virt)
            if np.any(valid):
                aliased_mag = np.interp(f_alias[valid], freqs_hz, mag_quant_db)
                folded_alias_db[valid] = np.maximum(folded_alias_db[valid], aliased_mag)

    # If net interpolation (L > M), also check unattenuated interpolation images in [f_nyq_in, f_nyq_out]
    if meta["interp_factor"] > meta["decim_factor"]:
        max_j = int(np.ceil(meta["f_nyq_out"] / meta["fs_hz"])) + 1
        for j in range(1, max_j + 1):
            for f_img in (j * meta["fs_hz"] - f_base_hz, j * meta["fs_hz"] + f_base_hz):
                valid = (f_img >= meta["f_nyq_in"]) & (f_img <= meta["f_nyq_out"])
                if np.any(valid):
                    img_mag = np.interp(f_img[valid], freqs_hz, mag_quant_db)
                    folded_alias_db[valid] = np.maximum(folded_alias_db[valid], img_mag)

    inband_alias_mask = f_base_hz <= meta["f_pass"]
    worst_inband_alias = float(np.max(folded_alias_db[inband_alias_mask]))
    print(f"[INFO] Worst-case in-band folded alias/image (0..{f_pass_s:.2f} {f_unit}): {worst_inband_alias:.2f} dB")

    fig, axes = plt.subplots(2, 1, figsize=(11, 10), constrained_layout=True)
    fig.suptitle(
        f"Fractional Polyphase FIR Resampler (L = {meta['interp_factor']}, M = {meta['decim_factor']}, "
        f"{meta['num_taps']} Taps, {meta['coef_bits']}-bit)\n"
        f"{meta['fs_hz']/scale:.2f} {r_unit} -> {fs_out/scale:.2f} {r_unit} "
        f"(Passband = {f_pass_s:.2f} {f_unit}, Output Nyquist = {f_nyq_out_s:.2f} {f_unit})",
        fontsize=12.5,
        fontweight="bold",
    )

    ax1 = axes[0]
    ax1.plot(freqs_scaled, mag_float_db, label="Float64", linewidth=1.4, color="#1f77b4")
    ax1.plot(
        freqs_scaled,
        mag_quant_db,
        label=f"Quantized ({meta['coef_bits']}-bit)",
        linestyle="--",
        linewidth=1.4,
        color="#ff7f0e",
    )
    ax1.plot(
        f_base_hz / scale,
        folded_alias_db,
        label=f"Worst-Case Folded Alias (In-Band: {worst_inband_alias:.1f} dB)",
        color="crimson",
        linestyle="-.",
        linewidth=1.4,
    )
    ax1.axvspan(f_pass_s, f_stop_s, color="orange", alpha=0.15, label="Transition Band")
    ax1.axvline(f_pass_s, color="green", linestyle="--", linewidth=1.2, label=f"Passband Edge ({f_pass_s:.2f} {f_unit})")
    ax1.axvline(f_stop_s, color="red", linestyle="--", linewidth=1.2, label=f"Stopband Edge ({f_stop_s:.2f} {f_unit})")
    ax1.axvline(f_nyq_out_s, color="black", linestyle=":", label=f"Output Nyquist ({f_nyq_out_s:.2f} {f_unit})")
    ax1.set_xlim(0, max(meta["f_nyq_in"], meta["f_nyq_out"]) / scale)
    ax1.set_ylim(-130, 5)
    ax1.set_xlabel(f"Frequency ({f_unit})")
    ax1.set_ylabel("Magnitude (dB)")
    ax1.grid(True, which="both", alpha=0.4)
    ax1.legend(loc="upper right", fontsize=8.5, ncol=2)

    ax2 = axes[1]
    pass_mask = freqs_hz <= meta["f_pass"]
    ax2.plot(freqs_scaled[pass_mask], mag_float_db[pass_mask], label="Float64", linewidth=1.5, color="#1f77b4")
    ax2.plot(
        freqs_scaled[pass_mask],
        mag_quant_db[pass_mask],
        label=f"Quantized ({meta['coef_bits']}-bit)",
        linestyle="--",
        color="#ff7f0e",
    )
    max_ripple = float(np.max(np.abs(mag_quant_db[pass_mask])))
    ax2.set_title(f"In-Band Passband Ripple (Peak Deviation: +/- {max_ripple:.4f} dB)")
    ax2.set_xlim(0, f_pass_s)
    ax2.set_ylim(-max(0.05, max_ripple * 2.0), max(0.05, max_ripple * 2.0))
    ax2.set_xlabel(f"Frequency ({f_unit})")
    ax2.set_ylabel("Magnitude (dB)")
    ax2.grid(True, which="both", alpha=0.4)
    ax2.legend(loc="upper right")

    plt.show()


if __name__ == "__main__":
    # =========================================================================
    # HARDCODED CONFIGURATION PARAMETERS (200 kSPS -> 48 kSPS Audio Resampler)
    # =========================================================================
    FS_HZ             = 200e3     # Per-channel input sample rate in Hz (25.6 MHz / 128 bins)
    INTERP_FACTOR     = 6         # Interpolation factor L
    DECIM_FACTOR      = 25        # Decimation factor M (200 kSPS * 6 / 25 = 48 kSPS)
    TAPS_PER_PHASE    = 24        # Taps per phase (Total taps = max(L, M) * TAPS_PER_PHASE, forced odd)
    COEF_BITS         = 18        # Coefficient quantization bit width (18-bit for DSP48E1)
    PASSBAND_RATIO    = 0.625     # Usable passband fraction of output Nyquist (0.625 * 24 kHz = 15 kHz)
    STOPBAND_ATTEN_DB = 90.0      # Target Kaiser window stopband attenuation in dB
    OUTPUT_FILE       = Path(f"fir_frac_{INTERP_FACTOR}_{DECIM_FACTOR}_{COEF_BITS}b.coe")
    # =========================================================================

    h_flt, h_q_int, h_q_norm, info = design_fractional_fir(
        fs_hz=FS_HZ,
        interp_factor=INTERP_FACTOR,
        decim_factor=DECIM_FACTOR,
        taps_per_phase=TAPS_PER_PHASE,
        coef_bits=COEF_BITS,
        passband_ratio=PASSBAND_RATIO,
        stopband_atten_db=STOPBAND_ATTEN_DB,
    )

    write_vivado_coe(OUTPUT_FILE, h_q_int, info)
    plot_filter_response(h_flt, h_q_norm, info)