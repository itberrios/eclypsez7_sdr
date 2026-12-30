# FIR Bit Width, Shifting, and 24-Bit vs. 16-Bit Analysis

This document details how the `frac_fir_5_6` polyphase resampling filter (`L = 5`, `M = 6`, 395 taps) impacts fixed-point bit widths in the Zmod SDR (`AD9648-125`) DDC pipeline, compares 16-bit, 24-bit, and 32-bit FIR outputs, and outlines worst-case saturation limits and `cfg_shift` use cases for `axis_iq_shift_sat`.

---

## 1. How `frac_fir_5_6` Impacts Bit Width and Signal Level

Inside `fir_compiler:7.2`, every 24-bit signed CIC sample is multiplied by an 18-bit signed filter tap and accumulated. To guarantee zero hardware wrap-around on any mathematically possible input sequence, Vivado sizes the full-precision accumulator using the **worst-case polyphase branch $L_1$ norm**:

$$W_{\text{full}} = W_{\text{in}} + \left\lceil \log_2\!\left(\max_{p \in \{0..4\}} \sum_{k} \left|c_{p,k}\right|\right) \right\rceil$$

When `Output_Width = 24` with `Convergent_Rounding_to_Even` is selected, Vivado outputs the **top 24 MSBs** of $W_{\text{full}}$. Three compounding factors shift the active signal and analog noise floor downward toward the LSBs of that 24-bit word:

1. **Coefficient Scaling (`Maximize_Dynamic_Range`):** Vivado boosts the unity-sum `.coe` prototype by $+5.18\text{ dB}$ ($\times 1.8154$) so the largest tap fills the 18-bit signed coefficient range (`Fix18_18`).
2. **Polyphase Branch Division ($L = 5$):** Because each output sample uses only 1 of the 5 polyphase branches, each branch has a DC gain of $1.8154 / 5 = 0.3631$ ($-8.80\text{ dB}$).
3. **$L_1$-Norm Guard Bit Ceiling:** Because `frac_fir_5_6` boosts the passband edge by $+8.25\text{ dB}$ to compensate for the 5-stage CIC droop, its negative sidelobes push the worst-case branch $L_1$ norm above $1.0$. Vivado reserves an extra integer guard bit (anchoring full scale to $2.0$, or $-6.02\text{ dB}$), yielding a total FIR DC attenuation of:

$$G_{\text{FIR}} = 20\log_{10}\!\left(\frac{0.3631}{2.0}\right) = -14.82\text{ dB} \quad (\approx 2.46\text{ unused MSBs})$$

Combined with the $-6.02\text{ dB}$ baseband envelope split inherent to real-to-complex mixing (after the CIC removes the $-2\omega_0$ image), a $0\text{ dBFS}$ CW tone at the ADC lands at **$-20.84\text{ dBFS}$** ($\approx \pm 761{,}476$ counts) on the 24-bit FIR output, and the AD9648 thermal noise floor at $R = 512$ ($160\text{ kHz}$ flat passband) lands at **$-121.18\text{ dBFS}$** ($\approx 7.32\text{ RMS counts}$).

---

## 2. 24-Bit vs. Direct 16-Bit FIR Output (and Why >24 Bits Adds Nothing)

### Why 24-Bit Output Beats Direct 16-Bit Rounding
If `frac_fir_5_6` rounds directly to **16 bits** (`[23:8]`), its quantization floor sits at $-98.09\text{ dBFS}$ ($-99.1\text{ dBFS}$ across the 80% flat passband, or $0.41$ complex RMS counts). Because the $-20.84\text{ dB}$ combined mixing + FIR offset pushes the AD9648's decimated thermal noise *below* that 16-bit floor at every decimation rate, direct 16-bit FIR rounding permanently destroys analog sensitivity:

| Mode (Flat Passband) | AD9648 Thermal Noise at FIR Out | Direct 16-Bit FIR (`[23:8]`) | 24-Bit FIR (`Output_Width = 24`) |
| :--- | :---: | :---: | :---: |
| **$R = 16$** ($5.12\text{ MHz}$) | $-106.1\text{ dBFS}$ | $0.16$ counts (**$-7.9\text{ dB}$ SNR loss**) | $41.4$ counts (**$0.0003\text{ dB}$ loss**) |
| **$R = 256$** ($320\text{ kHz}$) | $-118.2\text{ dBFS}$ | $0.04$ counts (**$-19.2\text{ dB}$ SNR loss**) | $10.4$ counts (**$0.005\text{ dB}$ loss**) |
| **$R = 512$** ($160\text{ kHz}$) | **$-121.2\text{ dBFS}$** | $0.03$ counts (**$-22.2\text{ dB}$ SNR loss**) | **$7.3$ counts** (**$0.011\text{ dB}$ loss**) |
| **$R = 2048$** ($40\text{ kHz}$) | $-127.2\text{ dBFS}$ | $0.01$ counts (**$-28.2\text{ dB}$ SNR loss**) | $3.7$ counts (**$0.043\text{ dB}$ loss**) |

At $R = 512$, keeping **24 bits** places the AD9648 thermal noise floor $+25.1\text{ dB}$ ($\approx 18\times$) above the FIR's 24-bit rounding floor ($0.41$ counts), preserving $100\%$ of the receiver's analog sensitivity while leaving $+100.3\text{ dB}$ of headroom up to a full-scale CW tone.

### Why Outputting More Than 24 Bits (e.g., 32 Bits) Gets Us Nothing
Widening `frac_fir_5_6` from **24 bits** to **32 bits** lowers the FIR rounding floor from $-146.3\text{ dBFS}$ to $-194.4\text{ dBFS}$, but provides **zero measurable benefit** on the AD9648-125:

* At $R = 512$, 24-bit rounding degrades total SNR by only **$0.011\text{ dB}$** ($0.043\text{ dB}$ at $R = 2048$).
* Even if you narrowband-filter down to $2.4\text{ kHz}$ SSB in software later, the FIR's white rounding noise shrinks by the exact same bandwidth ratio as the thermal noise, so the loss stays frozen at $\le 0.043\text{ dB}$.
* Bits `[7:0]` of a 32-bit FIR output contain pure sub-thermal arithmetic dust while widening the internal FIR bus from 96 bits to 128 bits.
* **Best practice for `sc32` streaming:** Keep `frac_fir_5_6` at **`Output_Width = 24`** and simply sign-extend $24 \rightarrow 32$ bits (`{{8{lane[23]}}, lane}`) at the DMA/interleaver boundary.

---

## 3. Worst-Case Saturation Scenarios at `cfg_shift = 8` (16-Bit Mode)

At `cfg_shift = 8`, `axis_iq_shift_sat` passes the lower 16 bits (`[15:0]`) straight through ($1:1$ count copy, $+48.16\text{ dB}$ relative to `[23:8]`) and clamps symmetrically at $\pm 32{,}767$.

For a single steady-state in-band CW tone ($f_{\text{LO}} \ne 0$, power-of-2 $R$), the net steady-state gain from the ADC to `sc16` is:

$$G_{\text{net}} = \underbrace{-6.02\text{ dB}}_{\text{mix split}} + \underbrace{0.00\text{ dB}}_{\text{CIC } 2^k} \underbrace{- 14.82\text{ dB}}_{\text{FIR } L_1} + \underbrace{48.16\text{ dB}}_{\text{shift}=8} = +27.32\text{ dB}$$

### ADC Input Amplitude Range That Saturates `cfg_shift = 8`
With $0\text{ dBFS}$ on the Zmod SDR equal to $\pm 0.5\text{ V}$ peak ($+4.0\text{ dBm}$ into $50\,\Omega$), any single steady-state in-band tone in the upper $27.3\text{ dB}$ of the ADC range saturates `[15:0]`:

* **dBFS:** $-27.3\text{ dBFS}$ to $0.0\text{ dBFS}$
* **RF Power at Zmod SMA ($50\,\Omega$):** $-23.3\text{ dBm}$ to $+4.0\text{ dBm}$
* **Peak Voltage at Zmod SMA:** $\pm 21.5\text{ mV}$ to $\pm 500\text{ mV}$
* **Raw 14-Bit ADC Codes:** $\pm 353$ to $\pm 8{,}191\text{ LSBs}$ ($\pm 1{,}410$ to $\pm 32{,}764$ in `[15:2]`)

### Five Worst-Case Saturation Examples

| Saturation Scenario | ADC Input Threshold (at SMA) | Why It Saturates `[15:0]` |
| :--- | :---: | :--- |
| **1. Hot Lab CW / Close Transmitter** | $\ge -27.3\text{ dBFS}$ ($\ge -23.3\text{ dBm}$) | A $0\text{ dBFS}$ tone outputs $\pm 761{,}476$ counts from the FIR ($23.2\times$ / $+27.3\text{ dB}$ above clip); even $-20\text{ dBFS}$ hits $\pm 76\text{k}$ counts. |
| **2. Strong Local FM + $+20\text{ dB}$ LNA** | $\ge -43.3\text{ dBm}$ *(at antenna)* | A $-49.3\text{ dBm}$ station lands at $-33.3\text{ dBFS}$ after a $+20\text{ dB}$ LNA ($6\text{ dB}$ below clip). Any station $+6\text{ dB}$ hotter clips `cfg_shift = 8`. |
| **3. Two-Tone / Multi-Carrier / OFDM** | $\ge -33.3\text{ dBFS}$ each ($-29.4\text{ dBm}$) | Two equal in-band tones add coherently in voltage ($2\times$ peak, $-6.0\text{ dB}$ headroom). High-PAPR waveforms ($\sim 12\text{ dB}$ PAPR) clip peaks once RMS power hits $-39\text{ dBFS}$. |
| **4. Sharp Pulsed / Stepped RF Bursts** | $\ge -29.8\text{ dBFS}$ ($-25.8\text{ dBm}$) | The inverse-$\text{sinc}^5$ FIR exhibits $\sim +2.5\text{ dB}$ ($1.33\times$) Gibbs ringing overshoot on sharp edges, clipping transients below steady-state thresholds. |
| **5. Zero-IF / Baseband ($f_{\text{LO}} = 0\text{ Hz}$)** | $\ge -33.3\text{ dBFS}$ ($-29.4\text{ dBm}$) | At $0\text{ Hz}$ ($\cos = 1, \sin = 0$), there is no $-6.02\text{ dB}$ real-to-complex split; $100\%$ of the real amplitude lands in $I$. |

*(Note: Strong **out-of-band** blockers are attenuated by the CIC and FIR before reaching `axis_iq_shift_sat` and do not trigger `cfg_shift` saturation.)*

---

## 4. `cfg_shift` Use Cases in 16-Bit Mode

`axis_iq_shift_sat` slides a 16-bit window across the 24-bit FIR output in $6.02\text{ dB}$ steps (`cfg_shift = 0..12`):

| `cfg_shift` | 24-Bit Slice | Gain vs. `[23:8]` | In-Band CW Clip Point (ADC) | $R=512$ Thermal Floor (`sc16`) | Recommended Use Case |
| :---: | :---: | :---: | :---: | :---: | :--- |
| **`0`** | `[23:8]` | $0.0\text{ dB}$ | Never clips ($+20.8\text{ dB}$ margin) | $0.03$ counts (buried) | Legacy debug only (matches old 16-bit FIR). |
| **`3`** | `[20:5]` | $+18.1\text{ dB}$ | **$\approx +2.8\text{ dBFS}$** (never clips CW) | $0.23$ counts (quantization-limited) | **Hot bench / signal generator testing** ($-10$ to $0\text{ dBFS}$ lab tones). |
| **`5` – `6`** | `[18:3]` – `[17:2]` | $+30.1$ – $+36.1\text{ dB}$ | **$-9.3$ to $-15.3\text{ dBFS}$** | $0.9$ – $1.8$ counts | **External $+20\text{ dB}$ LNA** near strong local broadcast towers; multi-carrier/OFDM. |
| **`8`** | **`[15:0]`** | **$+48.2\text{ dB}$** ($1:1$ copy) | **$-27.3\text{ dBFS}$** ($-23.3\text{ dBm}$) | **$7.3$ counts** ($-73.0\text{ dBFS}$) | **Default off-air FM / bare antenna / weak signals.** Cleanly analog-limited with $73\text{ dB}$ headroom above noise. |
| **`10` – `12`** | Left-shifted (`[13:0]` + zeros) | $+60.2$ – $+72.2\text{ dB}$ | **$-39.4$ to $-51.4\text{ dBFS}$** | $29$ – $117$ counts | **Ultra-weak narrowband / $R = 2048$** when downstream software expects larger integer swings (adds zero new SNR beyond `cfg_shift = 8`). |

---

## 5. Streaming Architecture: `sc32` (24-Bit Aligned) vs. `sc16` + Shifter

Both formats pack cleanly into a `1424`-byte UDP payload with zero wasted padding bytes:

| Format | 1-Ch / 2-Ch Frames per `1424` B Packet | Throughput @ $R = 512$ ($200\text{ kSPS}$, 1 Ch / 2 Ch) | Throughput @ $R = 16$ ($6.4\text{ MSPS}$, 1 Ch / 2 Ch) | Best Fit |
| :--- | :---: | :---: | :---: | :--- |
| **`sc16` (`axis_iq_shift_sat`)** | `356` / `178` | $6.4$ / $12.8\text{ Mbps}$ | $204.8$ / $409.6\text{ Mbps}$ | High-bandwidth dual-channel captures ($R = 16$–$64$) or AGC/block-floating-point streaming. |
| **`sc32` (24-bit sign-ext)** | `178` / `89` | **$12.8$ / $25.6\text{ Mbps}$** | $409.6$ / $819.2\text{ Mbps}$ | Set-and-forget high-dynamic-range narrowband ($R = 256$–$2048$, FM, HF/SSB) with zero gain staging or clipping risk. |