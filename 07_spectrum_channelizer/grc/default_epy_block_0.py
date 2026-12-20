import numpy as np
from gnuradio import gr


class blk(gr.sync_block):
    """Slices 1 RF-ordered 200 kSPS complex bin (0..119) for high-res zoom & demod."""

    def __init__(self, bin_slot=59, invert_spectrum=True):
        gr.sync_block.__init__(
            self,
            name="Complex Bin Slicer (120)",
            in_sig=[(np.complex64, 120)],
            out_sig=[np.complex64],
        )
        self.bin_slot = int(bin_slot)
        self.invert_spectrum = bool(invert_spectrum)

    def work(self, input_items, output_items):
        idx = max(0, min(119, int(self.bin_slot)))
        sig = input_items[0][:, idx]
        output_items[0][:] = np.conj(sig) if self.invert_spectrum else sig
        return len(output_items[0])