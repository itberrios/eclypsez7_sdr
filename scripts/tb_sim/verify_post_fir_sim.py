#!/usr/bin/env python3
"""
Analyze sim_pkt_out.hex from tb_post_fir_channelizer.sv and export
GNU Radio-compatible interleaved vlen=128 int16 files.
"""

from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt

FS_AUDIO = 48000.0
NUM_BINS = 128

SIMFILE = "/home/iberrios/Documents/learning/fpga/eclypsez7_sdr/eclypsez7_sdr0/06_polyphase_channelizer_fm_radio/tb/sim_pkt_out.hex"


def dominant_freq_hz(x: np.ndarray, fs: float) -> tuple[float, float]:
    x0 = x.astype(np.float64) - np.mean(x)
    win = np.hanning(len(x0))
    spec = np.abs(np.fft.rfft(x0 * win))
    freqs = np.fft.rfftfreq(len(x0), d=1.0 / fs)
    idx = int(np.argmax(spec[1:]) + 1)
    return float(freqs[idx]), float(20 * np.log10(spec[idx] / (np.median(spec) + 1e-12) + 1e-12))


def main():
    hex_path = Path(SIMFILE)
    words = np.array([int(line.strip(), 16) for line in hex_path.read_text().splitlines() if line.strip()], dtype=np.uint32)

    n_frames = len(words) // NUM_BINS
    words = words[: n_frames * NUM_BINS].reshape(n_frames, NUM_BINS)

    ch1 = (words & 0xFFFF).astype(np.uint16).view(np.int16)
    ch2 = ((words >> 16) & 0xFFFF).astype(np.uint16).view(np.int16)

    # Save directly for GNU Radio (File Source -> Short, vlen=128)
    np.ascontiguousarray(ch1).tofile("sim_ch1_48k_s16.bin")
    np.ascontiguousarray(ch2).tofile("sim_ch2_48k_s16.bin")

    # Trim startup filter transient (~0.8 ms = ~38 frames)
    trim = min(40, n_frames // 3)
    c1 = ch1[trim:, :]
    c2 = ch2[trim:, :]
    print(f"[INFO] Loaded {n_frames} frames ({n_frames / FS_AUDIO * 1e3:.2f} ms @ 48 kHz/bin), analyzing {c1.shape[0]} steady-state frames")

    # 1. Check Bin 0 (+15 kHz CW -> expected constant DC offset, low AC std)
    bin0_mean = float(np.mean(c1[:, 0]))
    bin0_std = float(np.std(c1[:, 0]))
    # Expected Q15 value for +15 kHz at 200 kSPS: (2 * 15e3 / 200e3) * 32768 = +4915.2 (before audio_fir 1/6 factor -> ~819)
    print(f"[CHECK] Ch1 Bin 0 (+15 kHz CW)  -> mean={bin0_mean:+.1f}, std={bin0_std:.1f}  (constant non-zero mean = wrap/DC healthy)")

    # 2. Check FM tone bins
    for label, arr, b_idx, exp_hz in [
        ("Ch1 Bin 10 (1.0 kHz FM)", c1, 10, 1000.0),
        ("Ch1 Bin 81 (2.5 kHz FM)", c1, 81, 2500.0),
        ("Ch2 Bin 10 (3.3 kHz FM)", c2, 10, 3300.0),
        ("Ch2 Bin 40 (1.5 kHz FM)", c2, 40, 1500.0),
    ]:
        f_pk, snr_db = dominant_freq_hz(arr[:, b_idx], FS_AUDIO)
        print(f"[CHECK] {label:24s} -> peak={f_pk:7.1f} Hz (exp {exp_hz:6.1f} Hz), SNR~{snr_db:5.1f} dB, p2p={np.ptp(arr[:, b_idx])}")

    # 3. Scan all 128 bins for strongest mean/std anomalies (catches bin shifts!)
    stds_c1 = np.std(c1.astype(np.float64), axis=0)
    top5_c1 = np.argsort(stds_c1)[-5:][::-1]
    bot5_c1 = np.argsort(stds_c1)[:5]
    print(f"[SCAN]  Ch1 5 highest-std bins : {[(int(b), round(float(stds_c1[b]), 1)) for b in top5_c1]}")
    print(f"[SCAN]  Ch1 5 quietest bins    : {[(int(b), round(float(stds_c1[b]), 1)) for b in bot5_c1]}")

    # 4. Plot Bin 0 (CW DC), Bin 10 (1 kHz FM), Bin 81 (2.5 kHz FM), and Empty Bin 58 Spectrum
    fig, axes = plt.subplots(2, 2, figsize=(13, 8))
    t_ms = np.arange(c1.shape[0]) / FS_AUDIO * 1e3

    axes[0, 0].plot(t_ms, c1[:, 0])
    axes[0, 0].set_title(f"Ch1 Bin 0 (+15 kHz CW) — mean={bin0_mean:+.1f}")
    axes[0, 0].set_xlabel("Time (ms)")
    axes[0, 0].grid(True, alpha=0.4)

    axes[0, 1].plot(t_ms, c1[:, 10], label="Ch1 Bin 10 (1.0 kHz)")
    axes[0, 1].plot(t_ms, c2[:, 10], label="Ch2 Bin 10 (3.3 kHz)", alpha=0.75)
    axes[0, 1].set_title("Bin 10 Demodulated Audio (Ch1 vs Ch2 Isolation)")
    axes[0, 1].set_xlabel("Time (ms)")
    axes[0, 1].legend()
    axes[0, 1].grid(True, alpha=0.4)

    axes[1, 0].plot(t_ms, c1[:, 81])
    axes[1, 0].set_title("Ch1 Bin 81 (2.5 kHz FM)")
    axes[1, 0].set_xlabel("Time (ms)")
    axes[1, 0].grid(True, alpha=0.4)

    # Empty Bin 58 PSD — catches linear differentiator DC null immediately
    x58 = c1[:, 58].astype(np.float64)
    f58 = np.fft.rfftfreq(len(x58), d=1.0 / FS_AUDIO) / 1e3
    psd58 = 20 * np.log10(np.abs(np.fft.rfft(x58 * np.hanning(len(x58)))) + 1e-9)
    axes[1, 1].plot(f58, psd58)
    axes[1, 1].set_title("Ch1 Empty Bin 58 Spectrum (Should Be Flat at 0 Hz)")
    axes[1, 1].set_xlabel("Frequency (kHz)")
    axes[1, 1].set_ylabel("Magnitude (dB)")
    axes[1, 1].grid(True, alpha=0.4)

    plt.tight_layout()
    plt.show()


if __name__ == "__main__":
    main()