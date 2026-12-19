#!/usr/bin/env python3
"""Extract one FM station from IQ-Mixer capture, plot MPX (0-75 kHz), export WAV for RDS."""
import sys
import numpy as np
import matplotlib.pyplot as plt
from scipy.signal import decimate
from scipy.io.wavfile import write as wav_write

# --- Config ---
IQ_PATH    = "/home/iberrios/Documents/learning/fpga/eclypsez7_sdr/eclypsez7_sdr/data/sdr_ch2_iq_20261213_115109.bin"      # e.g., rds_test.iq16
FS_IN      = 6.4e6           # 7.68e6 (1:1 FIR) or 6.40e6 (5/6 rational FIR)
F_CENTER   = 95.50e6          # Vitis DDS target RF (Hz)
F_STATION  = 94.70e6          # Target FM station RF (Hz)
ZONE2_INV  = True             # Nyquist Zone 2 is spectrally inverted
WAV_OUT    = "mpx_256k.wav"

# 1. Load int16 IQ and undo Zone 2 spectral inversion
raw = np.fromfile(IQ_PATH, dtype="<i2").reshape(-1, 2)
iq = (raw[:, 0].astype(np.float32) + 1j * raw[:, 1].astype(np.float32)) / 32768.0
if ZONE2_INV:
    iq = np.conj(iq)

# 2. Mix target station to 0 Hz and decimate cleanly to 256 kSPS
df_hz = F_STATION - F_CENTER
t = np.arange(len(iq), dtype=np.float64) / FS_IN
bb = iq * np.exp(-1j * 2.0 * np.pi * df_hz * t).astype(np.complex64)

if abs(FS_IN - 7.68e6) < 1e3:
    bb = decimate(bb, 6, ftype="fir", zero_phase=False)
    bb = decimate(bb, 5, ftype="fir", zero_phase=False)
elif abs(FS_IN - 6.40e6) < 1e3:
    bb = decimate(bb, 5, ftype="fir", zero_phase=False)
    bb = decimate(bb, 5, ftype="fir", zero_phase=False)
else:
    raise ValueError("Set FS_IN to 7.68e6 or 6.40e6")
fs_mpx = 256_000

# 3. Quadrature FM discriminator -> baseband MPX signal
mpx = np.angle(bb[1:] * np.conj(bb[:-1])).astype(np.float32)
mpx -= np.mean(mpx)

# 4. Save 16-bit WAV at 256 kHz (readable directly by redsea -f)
peak = float(np.max(np.abs(mpx))) + 1e-12
wav_write(WAV_OUT, fs_mpx, np.int16(np.clip(mpx / peak * 0.85, -1.0, 1.0) * 32767))
print(f"[DONE] Wrote {WAV_OUT} ({len(mpx)/fs_mpx:.2f} s @ {fs_mpx} Hz)")

# 5. Plot MPX Power Spectral Density (0 - 75 kHz)
n_fft = 16384
blocks = mpx[: (len(mpx) // n_fft) * n_fft].reshape(-1, n_fft)
win = np.hanning(n_fft).astype(np.float32)
psd = 10.0 * np.log10(np.mean(np.abs(np.fft.rfft(blocks * win, axis=1)) ** 2, axis=0) + 1e-18)
freqs_khz = np.fft.rfftfreq(n_fft, d=1.0 / fs_mpx) / 1e3

# Measure 19 kHz pilot & 57 kHz RDS SNR vs nearby 65-72 kHz noise floor
floor_db = float(np.median(psd[(freqs_khz >= 65.0) & (freqs_khz <= 72.0)]))
p19_db = float(np.max(psd[(freqs_khz >= 18.8) & (freqs_khz <= 19.2)]))
p57_db = float(np.max(psd[(freqs_khz >= 55.0) & (freqs_khz <= 59.0)]))
print(f"[MPX] 19 kHz Pilot SNR: {p19_db - floor_db:+.1f} dB | 57 kHz RDS Hump SNR: {p57_db - floor_db:+.1f} dB")

plt.figure(figsize=(11, 4.5))
plt.plot(freqs_khz, psd - floor_db, lw=0.9)
plt.axvline(19.0, color="tab:green", ls="--", lw=0.9, label="19 kHz Stereo Pilot")
plt.axvline(38.0, color="tab:orange", ls=":", lw=0.9, label="38 kHz L-R Center")
plt.axvspan(54.6, 59.4, color="tab:red", alpha=0.15, label="57 kHz RDS BPSK (±2.4 kHz)")
plt.xlim(0, 75)
plt.ylim(-5, max(35, p19_db - floor_db + 5))
plt.xlabel("Baseband MPX Frequency (kHz)")
plt.ylabel("SNR Above 65-72 kHz Floor (dB)")
plt.title(f"FM Baseband MPX Spectrum — {F_STATION/1e6:.1f} MHz")
plt.grid(True, alpha=0.35)
plt.legend(loc="upper right")
plt.tight_layout()
plt.show()