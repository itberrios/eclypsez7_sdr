import numpy as np
from gnuradio import gr


class blk(gr.decim_block):
    """
    Stage-2 Fine FFT Spectrometer for 120-bin Option 3B (120 coarse x 64 fine = 7,680 bins).
    Input : Complex vector (vlen=120, 200 kSPS/bin, RF-sorted)
    Output: Float vector (vlen=7680, dBFS, x_step = 0.2/64 MHz = 3.125 kHz)
    """

    def __init__(self, invert_spectrum=True, alpha=0.15):
        gr.decim_block.__init__(
            self,
            name="PFB Fine-FFT Stitcher (120)",
            in_sig=[(np.complex64, 120)],
            out_sig=[(np.float32, 7680)],
            decim=64,
        )
        self.invert_spectrum = bool(invert_spectrum)
        self.alpha = float(alpha)
        win1d = np.hanning(64).astype(np.float32)
        self.win = win1d[None, :, None]
        self.norm = np.float32(1.0 / (np.sum(win1d) ** 2))
        self.avg_pwr = np.zeros((64, 120), dtype=np.float32)
        self.initialized = False

    def work(self, input_items, output_items):
        n_out = len(output_items[0])
        x = input_items[0][: n_out * 64].reshape(n_out, 64, 120)
        x = x - np.mean(x, axis=1, keepdims=True)

        if self.invert_spectrum:
            x = np.conj(x)

        X = np.fft.fftshift(np.fft.fft(x * self.win, axis=1), axes=1)
        pwr = (X.real * X.real + X.imag * X.imag) * self.norm  # (n_out, fine=64, coarse=120)

        a = np.float32(self.alpha)
        for i in range(n_out):
            if not self.initialized:
                self.avg_pwr[:] = pwr[i]
                self.initialized = True
            else:
                self.avg_pwr = (1.0 - a) * self.avg_pwr + a * pwr[i]

            # Transpose (fine=64, coarse=120) -> (coarse=120, fine=64) -> flatten to 7680 bins
            stitched = self.avg_pwr.T.ravel()
            output_items[0][i, :] = 10.0 * np.log10(stitched + 1e-12)

        return n_out