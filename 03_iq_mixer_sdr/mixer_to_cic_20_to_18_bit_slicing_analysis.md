# Mixer-to-CIC 20-to-18 Bit Slicing Analysis

This document explains why the FPGA DDC pipeline safely configures Vivado's Complex Multiplier (`cmpy:6.0`) to **`OutputWidth = 20`** while the downstream CIC Compiler (`cic_compiler`) reads only the lower **18 bits (`[17:0]`)**, recovering $+12.04\text{ dB}$ of digital dynamic range and downstream fixed-point headroom at zero hardware cost.

## 1. Pipeline Interface Overview

In this Zmod SDR (`AD9648-125`) architecture:

1. **ADC Input (`S_AXIS_A`, `APortWidth = 16`):**

   * The 14-bit signed ADC sample is MSB-aligned in bits `[15:2]` with `[1:0] = 2'b00`.

   * **Zero-padded 14-bit range:** `16'b1000_0000_0000_0000` ($-32{,}768$) to `16'b0111_1111_1111_1100` ($+32{,}764$), in steps of $4$.

   * **Unpadded 16-bit worst-case range:** Even if the lower 2 LSBs are *not* zero-padded (e.g., if a 16-bit ADC or upstream digital block drives `S_AXIS_A`), the full 16-bit signed range is $A_r \in [-32{,}768,\; +32{,}767]$ (`16'b0111_1111_1111_1111` = $+32{,}767$). Note that the negative bound ($-32{,}768$) is identical in both cases and remains the true worst-case magnitude.

   * Imaginary component: tied to zero by `ch_1_2_splitter` ($A_i = 0$).

2. **NCO Input (`S_AXIS_B`, `BPortWidth = 18`):**

   * Vivado's `dds_compiler` (`Taylor_Series_Corrected`, symmetric range) outputs signed $\cos$ and $-\sin$ values.

   * $B_r, B_i \in [-131{,}071,\; +131{,}071]$ (strictly symmetric; $-2^{17} = -131{,}072$ is never emitted).

3. **Mixer (`cmpy:6.0`, `OutputWidth = 20`, `Random_Rounding`):**

   * Computes $P_I = A_r B_r - A_i B_i$ and $P_Q = A_r B_i + A_i B_r$.

   * Sign-extends each 20-bit lane to 24 bits on the 48-bit AXI4-Stream bus (`[23:0]` and `[47:24]`).

4. **CIC Decimator (`cic_compiler`, `Input_Data_Width = 18`):**

   * Reads the lower 18 bits (`[17:0]`) of each 24-bit lane after `ch1/2_iq_splitter`.

## 2. Why Two Upper Bits Are Permanently Redundant

For a general complex multiply with `APortWidth = 16` and `BPortWidth = 18`, `cmpy:6.0` sizes its full-precision internal accumulator to:

$$
W_{\text{full}} = 16 + 18 + 1 = 35\text{ signed bits } (\texttt{[34:0]})
$$

Setting `OutputWidth = 20` selects the top 20 bits **`[34:15]`** (effectively dividing by $2^{15} = 32{,}768$ with `Random_Rounding` applied to `[14:0]`). Two full bits at the top of `[34:15]` are mathematically unreachable in this pipeline:

1. **Bit `[19]` (from `[34]`) — Complex-Sum Guard Bit:**

   * `cmpy:6.0` adds 1 bit to hold the sum of two products ($A_r B_r \pm A_i B_i$).

   * Because $A_i = 0$, the cross terms vanish ($P_I = A_r B_r$, $P_Q = A_r B_i$). The result is a single $16 \times 18$ signed product, which never exceeds 34 signed bits (`[33:0]`).

2. **Bit `[18]` (from `[33]`) — Signed-Multiply Corner-Case Bit:**

   * The product of a 16-bit signed integer and an 18-bit signed integer fits in **33 signed bits** (`[32:0]`, range $[-2^{32},\; +2^{32}-1]$) for every possible input pair *except* $(-2^{15}) \times (-2^{17}) = +2^{32}$.

   * Because the 18-bit NCO never outputs $-2^{17}$ ($-131{,}072$), the product is strictly bounded within $[-4{,}294{,}934{,}528,\; +4{,}294{,}934{,}528]$, which always fits in **33 signed bits** (`[32:0]`).

Consequently, bits **`[34:33]`** of the 35-bit product—and therefore bits **`[19:18]`** of the 20-bit mixer output—are always exact copies of the active sign bit (`[32]` / `[17]`). Every valid 20-bit mixer output starts with **3 identical leading sign bits** (`[19:17] = 3'b000` or `3'b111`): **2** redundant sign-extension bits above **1** active sign bit.

## 3. Worst-Case Bit-Level Computations

### Case A: Maximum Positive Output (Absolute Worst Case)

* **Inputs:** $A_r = -32{,}768 = -2^{15}$, $B = -131{,}071 = -(2^{17} - 1)$

* **35-Bit Full-Precision Product (`[34:0]`):**
  

  $$
  P = (-32{,}768) \times (-131{,}071) = +4{,}294{,}934{,}528 = 2^{32} - 2^{15}
  $$

  ```
  Bit index : 34 33 | 32 | 31 ........................ 15 | 14 ............. 0
  35-bit P  :  0  0 |  0 |  1 1111 1111 1111 1111         | 000 0000 0000 0000
              ^^^^^   ^^   ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^   ^^^^^^^^^^^^^^^^^^
            2 unused  Sign       17 magnitude bits           15 dropped LSBs
            sign-ext  bit                                      (all zeros)
  
  ```

* **`Random_Rounding` Check:**

  * `Random_Rounding` adds a 15-bit unsigned LFSR value $r \in [0,\; 32{,}767]$ to the dropped bits `[14:0]` before truncation.

  * Because `[14:0] = 0`, the sum is $0 + r \le 32{,}767 < 2^{15}$. **No carry into bit `[15]` can occur**, so $+131{,}071$ can never round up to $+131{,}072$.

* **20-Bit Mixer Output (`[34:15]`):**

  ```
  Bit index : 19 18 | 17 | 16 ............. 0
  20-bit    :  0  0 |  0 |  1 1111 1111 1111 1111   = +131,071
  
  ```

* **18-Bit CIC Input (`[17:0]`):**

  ```
  Bit index :         17 | 16 ............. 0
  18-bit    :          0 |  1 1111 1111 1111 1111   = +131,071 (exact match)
  
  ```

### Case B: Maximum Negative Output (Absolute Worst Case)

* **Inputs:** $A_r = -32{,}768 = -2^{15}$, $B = +131{,}071 = +(2^{17} - 1)$

* **35-Bit Full-Precision Product (`[34:0]`):**
  

  $$
  P = (-32{,}768) \times (+131{,}071) = -4{,}294{,}934{,}528 = -(2^{32} - 2^{15})
  $$

  ```
  Bit index : 34 33 | 32 | 31 ........................ 15 | 14 ............. 0
  35-bit P  :  1  1 |  1 |  0 0000 0000 0000 0001         | 000 0000 0000 0000
              ^^^^^   ^^   ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^   ^^^^^^^^^^^^^^^^^^
            2 unused  Sign       17 lower bits               15 dropped LSBs
            sign-ext  bit                                      (all zeros)
  
  ```

* **`Random_Rounding` Check:**

  * Again, `[14:0] = 0`, so adding $r \in [0,\; 32{,}767]$ produces **zero carry** into bit `[15]`.

* **20-Bit Mixer Output (`[34:15]`):**

  ```
  Bit index : 19 18 | 17 | 16 ............. 0
  20-bit    :  1  1 |  1 |  0 0000 0000 0000 0001   = -131,071
  
  ```

* **18-Bit CIC Input (`[17:0]`):**

  ```
  Bit index :         17 | 16 ............. 0
  18-bit    :          1 |  0 0000 0000 0000 0001   = -131,071 (exact match)
  
  ```

### Case C: Largest Positive ADC Sample (Unpadded 16-Bit vs. Zero-Padded 14-Bit)

To confirm `Random_Rounding` cannot cause overflow when `[14:0]` is non-zero—even if the two LSBs are **not** zero-padded:

* **Unpadded 16-bit worst case (`A_r = 16'b0111_1111_1111_1111 = +32,767`):**

  * **35-Bit Product (`[34:0]`):**
    

    $$
    P = 32{,}767 \times 131{,}071 = 4{,}294{,}803{,}457 = (131{,}067 \times 32{,}768) + 1
    $$

  * **20-Bit Output (`[34:15]`):** Even if `Random_Rounding` carries $+1$, the output is $+131{,}068$, which is still safely below the $+131{,}071$ ceiling (`[19:17] = 3'b000`).

  * **18-Bit CIC Input (`[17:0]`):** $+131{,}067$ or $+131{,}068$ (exact match).

* **Zero-padded 14-bit actual ADC max (`A_r = 16'b0111_1111_1111_1100 = +32,764`):**

  * **35-Bit Product (`[34:0]`):**
    

    $$
    P = 32{,}764 \times 131{,}071 = 4{,}294{,}410{,}244 = (131{,}055 \times 32{,}768) + 4
    $$

  * **20-Bit Output / 18-Bit CIC Input:** $+131{,}055$ or $+131{,}056$ (exact match).

### Summary Table

| Extreme Case | 35-Bit Product (`[34:0]`) | `[14:0]` | 20-Bit Output (`[34:15]`, Rounded) | `[19:17]` | 18-Bit CIC (`[17:0]`) | 
| ----- | ----- | ----- | ----- | ----- | ----- | 
| **Max Positive** (`-32768 × -131071`) | `+4,294,934,528` | `0` | **`+131,071`** | `000` | **`+131,071`** | 
| **Max Negative** (`-32768 × +131071`) | `-4,294,934,528` | `0` | **`-131,071`** | `111` | **`-131,071`** | 
| **Max Pos (Unpadded 16b)** (`+32767 × +131071`) | `+4,294,803,457` | `1` | **`+131,067` or `+131,068`** | `000` | **`+131,067` / `+131,068`** | 
| **Max Pos (Zero-Padded 14b)** (`+32764 × +131071`) | `+4,294,410,244` | `4` | **`+131,055` or `+131,056`** | `000` | **`+131,055` / `+131,056`** | 
| *Unreachable* (`-32768 × -131072`) | `+4,294,967,296` | `0` | `+131,072` | `001` | `-131,072` *(wraps!)* | 

## 4. Dynamic Range & Resource Impact

* **Digital Bus SQNR Recovery (`+12.04 dB`):**

  * At `OutputWidth = 18`, the 2 redundant sign bits occupy `[17:16]`, leaving only **16 active bits** (`98.09 dB` SQNR) for the CIC.

  * At `OutputWidth = 20`, dropping `[19:18]` feeds all **18 active bits** (`110.13 dB` SQNR) into the CIC:
    

    $$
    \Delta\text{SQNR} = 2 \times 6.0206\text{ dB} = +12.04\text{ dB}
    $$

* **Downstream Headroom:** Because the CIC auto-scales to its 18-bit input MSB in `Truncation` mode, this $+12.04\text{ dB}$ recovery shifts both the 24-bit CIC output and the 24-bit `frac_fir_5_6` output up by $4\times$, keeping the AD9648 thermal noise floor safely above 24-bit rounding noise even at high decimation rates ($R = 2048$).

* **Hardware Cost:** **0 extra DSP48E1 slices and 0 extra LUTs** (compared to widening the CIC inputs to 24 bits, which costs 16 extra DSP48E1 slices across 4 CICs for zero SNR benefit).

## 5. Design Assumptions & Safety Caveats

This 20-to-18 bit slicing is **only** valid while both of the following conditions hold:

1. **Real-Only Mixer Input (**$A_i = 0$**):** If `S_AXIS_A` ever carries a complex I/Q signal ($A_i \ne 0$), $\vert{}A_r B_r - A_i B_i\vert{}$ can reach $2\times$ full scale, activating bit `[18]` and causing severe wrap-around in the 18-bit CIC.

2. **Symmetric NCO Output (**$B \ne -2^{17}$**):** If `dds_compiler` is replaced by a custom NCO capable of outputting $-131{,}072$, the single corner case $(-32{,}768) \times (-131{,}072)$ would output $+131{,}072$ (`20'b0010_0000_0000_0000_0000`), which wraps to $-131{,}072$ when truncated to 18 bits.