# CIC 24-Bit vs. 16-Bit Output Analysis

This document explains why truncating the 5-stage CIC decimator (`N = 5`, `D = 1`, `B_in = 18`) to **24 bits** loses zero real-world SNR in the Zmod SDR (`AD9648-125`) pipeline, and why 24-bit output is significantly better than 16-bit output.

## 1. Why Nothing Is Lost at 24 Bits

Inside the CIC decimator, the internal accumulator grows to $B_{\max}(R) = 18 + \lceil 5\log_2 R \rceil$ bits ($63\text{ bits}$ at $R = 512$, $73\text{ bits}$ at $R = 2048$). In `Truncation` mode, Vivado outputs the top **24 MSBs** and discards the lower $B_{\max}(R) - 24$ LSBs ($39\text{ bits}$ at $R = 512$).

Even though 39 LSBs are discarded, **zero usable signal information is lost**:

* **24-bit quantization floor:** $-146.26\text{ dBFS}$ ($\text{SQNR} = 6.0206 \times 24 + 1.7609$).
* **AD9648-125 thermal noise floor ($R = 512$, $160\text{ kHz}$ flat passband):** $-106.36\text{ dBFS}$ ($\approx 40.3\text{ RMS counts}$).
* **Safety margin:** The real analog noise floor sits **$39.9\text{ dB}$ above** the 24-bit truncation floor (and still $+33.9\text{ dB}$ above at $R = 2048$). Everything inside the 39 dropped LSBs is sub-noise-floor arithmetic dust far quieter than the ADC's own thermal noise.

## 2. How 24-Bit Output Beats 16-Bit Output

| Metric ($R = 512$, $160\text{ kHz}$ Flat BW) | 16-Bit CIC Output | 24-Bit CIC Output | Why 24-Bit Wins |
| :--- | :---: | :---: | :--- |
| **Bus SQNR Ceiling** | $98.09\text{ dB}$ | **$146.26\text{ dB}$** | $+48.17\text{ dB}$ of extra digital headroom |
| **AD9648 Thermal Noise Floor** | $-106.36\text{ dBFS}$ ($0.16\text{ counts}$) | **$-106.36\text{ dBFS}$ ($40.3\text{ counts}$)** | Preserves analog noise instead of burying it below $1\text{ LSB}$ |
| **Noise vs. Bus Floor** | **$-8.3\text{ dB}$ (quantization-limited!)** | **$+39.9\text{ dB}$ (analog-limited)** | Prevents irreversible SNR loss at the CIC output |
| **Truncation DC Bias ($-0.5\text{ LSB}$)** | $-93.3\text{ dBFS}$ (complex) | **$-141.5\text{ dBFS}$ (complex)** | Buries the $0\text{ Hz}$ DC spike $35\text{ dB}$ below thermal noise |
| **Non-Power-of-2 Rate Slack** (up to $-6\text{ dB}$) | Loses another bit of real SNR | **Zero SNR impact** | Still $>33\text{ dB}$ above truncation floor |
| **Headroom for `frac_fir_5_6`** ($-14.8\text{ dB}$ $L_1$ loss) | Pushes noise further into rounding | **Leaves $7.3\text{ counts}$ at FIR out** | Feeds clean data into `axis_iq_shift_sat` |

### Key Takeaways

1. **Avoids Quantization Limiting:** At $R = 512$, decimation pushes the AD9648's effective noise-limited resolution to $\approx 16.1\text{ bits}$ ($100.3\text{ dB}$ CW SNR, $-106.4\text{ dBFS}$ complex noise). A 16-bit CIC output ($98.1\text{ dB}$ SQNR) is physically too narrow to hold that noise floor—truncation noise swamps the analog noise and permanently throws away sensitivity.
2. **Eliminates the Visible DC Spike:** `Truncation` mode introduces a $-0.5\text{ LSB}$ DC offset on both `I` and `Q`. At 16 bits, that bias sits at $-93.3\text{ dBFS}$ and shows up as a noticeable spike at $0\text{ Hz}$ in narrowband FFTs. At 24 bits, it drops to $-141.5\text{ dBFS}$—completely invisible beneath the ADC thermal floor.
3. **Absorbs Downstream Losses Safely:** Between non-power-of-2 CIC rates (up to $-6\text{ dB}$), the $-8.25\text{ dB}$ CIC passband droop, and `frac_fir_5_6`'s $-14.8\text{ dB}$ $L_1$-norm scaling, the signal needs extra digital headroom downstream. Outputting 24 bits from the CIC ensures `frac_fir_5_6` receives clean, full-resolution samples so `axis_iq_shift_sat` can cleanly select the final 16-bit window.