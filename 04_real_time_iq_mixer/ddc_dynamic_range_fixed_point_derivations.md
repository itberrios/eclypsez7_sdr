# DDC Dynamic Range & Fixed-Point Derivations

This document provides the complete mathematical derivations for the Zmod SDR (`AD9648-125`) DDC pipeline's analog dynamic range, digital dynamic range, fixed-point scaling offsets ($-6.02\text{ dB}$ and $-14.82\text{ dB}$), bandwidth-adjusted units ($\text{dBFS}$ vs. $\text{dBFS/Hz}$), and the rationale for using a sign-extended 24-bit FIR output over a 32-bit FIR output.

## 1. Derivation of the $-6.02\text{ dB}$ Real-to-Complex Mixing Offset

A full-scale real CW sinusoid sampled by the AD9648-125 with peak amplitude $A$ is mathematically the sum of two equal-amplitude complex exponentials at $+\omega_0$ and $-\omega_0$:

$$
x[n] = A\cos(\omega_0 n) = \frac{A}{2}e^{j\omega_0 n} + \frac{A}{2}e^{-j\omega_0 n}
$$

### Step 1: Complex Mixing (`cmpy:6.0`)

Multiplying $x[n]$ by the complex NCO $e^{-j\omega_0 n} = \cos(\omega_0 n) - j\sin(\omega_0 n)$ shifts both spectral components down by $\omega_0$:

$$
y_{\text{mix}}[n] = x[n]e^{-j\omega_0 n} = \underbrace{\frac{A}{2}}_{\text{baseband (0 Hz)}} + \underbrace{\frac{A}{2}e^{-j2\omega_0 n}}_{\text{image at }-2\omega_0}
$$

In real hardware $I/Q$ form:

$$
I[n] = \frac{A}{2} + \frac{A}{2}\cos(2\omega_0 n), \qquad Q[n] = -\frac{A}{2}\sin(2\omega_0 n)
$$

* **Before the CIC:** When $\cos(2\omega_0 n) = +1$, $I[n]$ peaks instantaneously at $A/2 + A/2 = A$ ($0.00\text{ dBFS}$).
* **After the CIC:** The CIC low-pass filter removes the $-2\omega_0$ image, leaving only the baseband complex phasor of amplitude $A/2$:

$$
y_{\text{CIC}}[n] = \frac{A}{2}e^{j\Delta\omega n}
$$

### Step 2: Amplitude and Reference Power Accounting

Comparing the surviving baseband amplitude ($A/2$) to the bus full-scale amplitude ($A$):

$$
G_{\text{mix}} = 20\log_{10}\!\left(\frac{A/2}{A}\right) = 20\log_{10}(0.5) = -6.0206\text{ dB}
$$

**Why this does not cost** $6\text{ dB}$ **of SNR:**

* The real input tone power is $P_{\text{in}} = A^2/2$. After stripping the $-2\omega_0$ image, the complex baseband signal power is $P_{\text{bb}} = (A/2)^2 = A^2/4$ (a $-3.01\text{ dB}$ power drop).
* The remaining $-3.01\text{ dB}$ is reference accounting: complex full scale ($P_{\text{FS,c}} = A^2$) is $2\times$ ($+3.01\text{ dB}$) the power of real full scale ($P_{\text{FS,real}} = A^2/2$).
* Because real broadband thermal noise is also conjugate-symmetric, the CIC removes the negative-frequency half of the noise along with the $-2\omega_0$ signal image. Signal power and noise power both drop by $2\times$, so $\Delta\text{SNR} = 0.00\text{ dB}$.

## 2. Derivation of the $-14.82\text{ dB}$ FIR Scaling Offset (`frac_fir_5_6`)

`frac_fir_5_6` is a 395-tap, $L = 5 / M = 6$ fractional resampling FIR filter configured with `Quantization = Maximize_Dynamic_Range` and 18-bit signed coefficients (`Fix18_18`). Its DC attenuation on the 24-bit output bus comes from three sequential fixed-point scaling steps inside Vivado's `fir_compiler:7.2`:

### Step 1: Prototype Coefficient Normalization (`Maximize_Dynamic_Range`)

The floating-point `.coe` prototype is designed for unity DC gain across the polyphase structure. To maximize 18-bit coefficient precision, Vivado scales all taps up by a constant factor $K_{\text{scale}}$ so that the largest single tap fills the 18-bit signed range $[-1, +1)$:

$$
K_{\text{scale}} \approx 1.8154 \quad \left(20\log_{10}(1.8154) = +5.18\text{ dB}\right)
$$

### Step 2: Polyphase Branch Division ($L = 5$)

In an $L = 5$ polyphase interpolator, each output sample is computed by only **1** of the 5 polyphase sub-filters ($p \in \{0, 1, 2, 3, 4\}$). Therefore, the DC sum of a single polyphase branch is $1/L = 1/5$ of the total prototype sum:

$$
G_{\text{branch}} = \frac{K_{\text{scale}}}{L} = \frac{1.8154}{5} = 0.36308 \quad \left(20\log_{10}(0.36308) = -8.80\text{ dB}\right)
$$

### Step 3: Worst-Case $L_1$-Norm Guard Bit Allocation

To guarantee zero internal overflow for *any* mathematically possible input sequence (including alternating $+1/-1$ patterns aligned to the signs of the taps), Vivado anchors the MSB of the 24-bit output to the smallest power of 2 greater than or equal to the maximum polyphase branch $L_1$ norm:

$$
L_{1,\max} = \max_{p \in \{0..4\}} \sum_{k} \left\vert{}c_{p,k}\right\vert{}
$$

Because `frac_fir_5_6` applies an $+8.25\text{ dB}$ inverse-$\text{sinc}^5$ boost at the passband edge, its negative sidelobes push $L_{1,\max}$ slightly above $1.0$. Vivado therefore allocates 1 extra integer guard bit, anchoring output full scale to $2^{\lceil\log_2(L_{1,\max})\rceil} = 2.0$ ($-6.02\text{ dB}$):

$$
G_{\text{FIR}} = 20\log_{10}\!\left(\frac{G_{\text{branch}}}{2.0}\right) = 20\log_{10}\!\left(\frac{0.36308}{2.0}\right) = 20\log_{10}(0.18154) = -14.82\text{ dB}
$$

### Combined Unshifted CW Level on the 24-Bit FIR Output

For a steady-state $0\text{ dBFS}$ real ADC CW tone ($f_{\text{LO}} \ne 0$, power-of-2 CIC rate $R$):

$$
A_{\text{CW,FIR}} = -6.02\text{ dB} + (-14.82\text{ dB}) = -20.84\text{ dBFS}
$$

In 24-bit signed counts ($A_{\text{FS}} = 2^{23} = 8{,}388{,}608$):

$$
\text{Counts}_{\text{CW}} = 8{,}388{,}608 \times 10^{-20.84/20} \approx \pm 761{,}476\text{ counts}
$$

## 3. Analog vs. Digital Dynamic Range Derivations

### A. Output Sample Rate and Flat Passband

With $f_{\text{adc}} = 122.88\text{ MHz}$, CIC decimation $R$, and FIR rate change $5/6$:

$$
f_{\text{out}} = \frac{122.88\text{ MHz}}{R} \cdot \frac{5}{6}, \qquad BW_{\text{flat}} = 0.8 \cdot f_{\text{out}}
$$

### B. Physical AD9648-125 Analog Dynamic Range ($\text{DR}_{\text{analog}}$)

The AD9648-125 has a wideband SNR of $\text{SNR}_{\text{ADC}} = 74.5\text{ dB}$ across its real Nyquist bandwidth ($f_{\text{adc}}/2 = 61.44\text{ MHz}$). Filtering that white noise down to a complex passband $BW$ yields processing gain $\text{PG}$:

$$
\text{PG} = 10\log_{10}\!\left(\frac{f_{\text{adc}}/2}{BW}\right) = 10\log_{10}\!\left(\frac{61.44\text{ MHz}}{BW}\right)
$$

$$
\text{DR}_{\text{analog}}(BW) = \text{SNR}_{\text{ADC}} + \text{PG}
$$

**Baseline Cases for Perspective:**

* **Raw ADC (No Downsampling, $BW = f_{\text{adc}}/2 = 61.44\text{ MHz}$):**
  $$\text{PG} = 10\log_{10}\!\left(\frac{61.44\text{ MHz}}{61.44\text{ MHz}}\right) = 0.00\text{ dB} \implies \text{DR}_{\text{analog}} = 74.50\text{ dB}$$
* **Minimum DDC Rate, Full Output Band ($R = 4$, $BW = 1.0 \cdot f_{\text{out}} = 25.60\text{ MHz}$):**
  Even at the lowest supported CIC rate ($R = 4$) evaluated across the entire complex output rate ($1.0 \cdot f_{\text{out}}$), the combined CIC ($4\times$) and fractional FIR ($6/5\times$) decimation reduces the noise bandwidth by $2.4\times$:
  $$\text{PG} = 10\log_{10}\!\left(\frac{61.44\text{ MHz}}{25.60\text{ MHz}}\right) = 10\log_{10}(2.4) = +3.80\text{ dB} \implies \text{DR}_{\text{analog}} = 78.30\text{ dB}$$

### C. Available Digital Dynamic Range Below a $0\text{ dBFS}$ CW ($\text{DR}_{\text{digital}}$)

1. **Full 24-bit complex container (**$\text{SQNR}_{24}$**):**
   For a 24-bit signed complex bus ($I$ and $Q$ each with step $q = 1$, peak $A_{\text{FS}} = 2^{23}$):

   * Full-scale complex CW power: $P_{\text{FS}} = A_{\text{FS}}^2 = 2^{46}$.
   * Complex rounding noise power ($I$ + $Q$ independent, uniform $[-0.5, +0.5]$): $P_q = \frac{1}{12} + \frac{1}{12} = \frac{1}{6}$.

   $$
   \text{SQNR}_{24} = 10\log_{10}\!\left(\frac{2^{46}}{1/6}\right) = 6.0206(24) + 1.7609 = 146.26\text{ dB}
   $$

2. **Subtract the** $20.84\text{ dB}$ **unshifted CW headroom:**

   $$
   \text{DR}_{\text{dig, full } f_{\text{out}}} = 146.26 - 20.84 = 125.41\text{ dB}
   $$

3. **Adjust white quantization noise to the evaluation bandwidth** $BW$**:**
   Because the FIR's 24-bit rounding noise is white across $f_{\text{out}}$, only the fraction $BW / f_{\text{out}}$ falls inside $BW$:

   $$
   \text{DR}_{\text{digital}}(BW) = 125.41 + 10\log_{10}\!\left(\frac{f_{\text{out}}}{BW}\right)
   $$

   * For full output bandwidth ($BW = 1.0\,f_{\text{out}}$): $10\log_{10}(1) = 0.00\text{ dB} \implies \mathbf{125.41\text{ dB}}$.
   * For all flat-passband hardware modes ($BW = 0.8\,f_{\text{out}}$): $10\log_{10}(1/0.8) = +0.97\text{ dB} \implies \mathbf{126.38\text{ dB}}$.

### D. Summary Table & Spare Digital Margin

$$
\text{Spare Margin} = \text{DR}_{\text{digital}}(BW) - \text{DR}_{\text{analog}}(BW)
$$

| Mode | $f_{\text{out}}$ | $BW$ | Processing Gain ($\text{PG}$) | $\text{DR}_{\text{analog}}$ | In-Band Quant. Gain | $\text{DR}_{\text{digital}}$ | Spare Margin |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Raw ADC** *(no DDC)* | $122.88\text{ MSPS}$ *(real)* | $61.44\text{ MHz}$ | $0.00\text{ dB}$ | $74.50\text{ dB}$ | — | — | — |
| **`R = 4`** *($1.0\,f_{\text{out}}$)* | $25.6\text{ MSPS}$ | $25.60\text{ MHz}$ | $+3.80\text{ dB}$ | $78.30\text{ dB}$ | $0.00\text{ dB}$ | $125.41\text{ dB}$ | $+47.11\text{ dB}$ |
| **`R = 4`** *($0.8\,f_{\text{out}}$)* | $25.6\text{ MSPS}$ | $20.48\text{ MHz}$ | $+4.77\text{ dB}$ | $79.27\text{ dB}$ | $+0.97\text{ dB}$ | $126.38\text{ dB}$ | $+47.11\text{ dB}$ |
| **`R = 16`** *($0.8\,f_{\text{out}}$)* | $6.4\text{ MSPS}$ | $5.12\text{ MHz}$ | $+10.79\text{ dB}$ | $85.29\text{ dB}$ | $+0.97\text{ dB}$ | $126.38\text{ dB}$ | $+41.09\text{ dB}$ |
| **`R = 512`** *($0.8\,f_{\text{out}}$)* | $200\text{ kSPS}$ | $160\text{ kHz}$ | $+25.84\text{ dB}$ | $100.34\text{ dB}$ | $+0.97\text{ dB}$ | $126.38\text{ dB}$ | $+26.04\text{ dB}$ |
| **`R = 2048`** *($0.8\,f_{\text{out}}$)* | $50\text{ kSPS}$ | $40\text{ kHz}$ | $+31.86\text{ dB}$ | $106.36\text{ dB}$ | $+0.97\text{ dB}$ | $126.38\text{ dB}$ | $+20.02\text{ dB}$ |

## 4. Noise Units: $\text{dBFS}$ vs. $\text{dBFS/Hz}$

When evaluating receiver sensitivity across a finite passband $BW$, total integrated in-band noise is expressed in $\text{dBFS}$ (and dynamic range as a dimensionless ratio in $\text{dB}$), whereas noise normalized to a $1\text{ Hz}$ bandwidth is expressed in $\text{dBFS/Hz}$:

* **Noise Spectral Density (**$\text{NSD}$**, in** $\text{dBFS/Hz}$**):** Power per $1\text{ Hz}$ of bandwidth. For the AD9648-125:

  $$
  \text{NSD}_{\text{ADC}} = -\text{SNR}_{\text{ADC}} - 10\log_{10}\!\left(\frac{f_{\text{adc}}}{2}\right) = -74.50 - 77.88 = -152.38\text{ dBFS/Hz}
  $$

* **Integrated In-Band Noise Power (in** $\text{dBFS}$**):** Multiplying $\text{NSD}$ ($\text{power/Hz}$) by the passband width $BW$ ($\text{Hz}$) cancels the $\text{Hz}$ units:

  $$
  N_{\text{total}}(BW)\;[\text{dBFS}] = \text{NSD}\;[\text{dBFS/Hz}] + 10\log_{10}(BW\;[\text{Hz}])
  $$

  For $BW = 160\text{ kHz}$ ($+52.04\text{ dBHz}$):

  $$
  N_{\text{total}}(160\text{ kHz}) = -152.38\text{ dBFS/Hz} + 52.04\text{ dBHz} = -100.34\text{ dBFS}
  $$

  *(Relative to the* $-20.84\text{ dBFS}$ *CW on the 24-bit FIR bus, this corresponds to* $-121.18\text{ dBFS}$*.)*

## 5. 24-Bit Sign-Extended vs. 32-Bit FIR Output

For streaming 32-bit aligned (`sc32`) samples over DMA/UDP, `frac_fir_5_6` is kept at `Output_Width = 24` and sign-extended to 32 bits in a zero-LUT `axis_subset_converter` rather than widening the FIR output to 32 bits:

1. **Natural Analog Self-Dithering at 24 Bits:**
   Dithering is only required when the quantization step ($1\text{ LSB}$) is comparable to or larger than the signal's existing noise floor, which can otherwise produce correlated quantization spurs. On the 24-bit FIR output, the AD9648-125's Gaussian thermal noise is already $3.66\text{ RMS counts}$ at $R = 2048$ ($+20.0\text{ dB}$ above 24-bit rounding) and $7.32\text{ RMS counts}$ at $R = 512$ ($+26.0\text{ dB}$ above 24-bit rounding). Because $\sigma_{\text{noise}} \gg 1\text{ LSB}$, the 24-bit quantizer is already fully linearized and spur-free.
2. **Negligible SNR Difference:**
   Widening `frac_fir_5_6` from 24 to 32 bits recovers only $0.011\text{ dB}$ of total noise at $R = 512$ ($0.043\text{ dB}$ at $R = 2048$) while widening the internal FIR output bus from 96 bits to 128 bits.
3. **Implementation:**
   Sign-extending $24 \rightarrow 32$ bits (`{{8{lane[23]}}, lane}`) preserves the exact 24-bit FIR counts in standard `int32` host format with zero additional FPGA logic.

## 6. References

* Walt Kester, *"Taking the Mystery out of the Infamous Formula, 'SNR = 6.02N + 1.76 dB,' and Why You Should Care,"* Analog Devices Tutorial **MT-001**.
* Walt Kester (Ed.), *The Data Conversion Handbook*, Analog Devices / Newnes, 2005 (Chapter 2: *Fundamentals of Sampled Data Systems*).
* Richard G. Lyons, *Understanding Digital Signal Processing*, 3rd Ed., Prentice Hall, 2010 (Chapters 10 & 12: *CIC Filters, Quantization Noise, and Oversampling Processing Gain*).
* Fredric J. Harris, *Multirate Signal Processing for Communication Systems*, 2nd Ed., River Publishers, 2021.