import numpy as np
from gnuradio import gr


class blk(gr.sync_block):
    """Manually select 1 raw bin (0..127) from a vlen=128 float32 vector stream."""

    def __init__(self, bin_idx=0, gain=1.0):
        gr.sync_block.__init__(
            self,
            name="Manual Bin Selector",
            in_sig=[(np.float32, 128)],
            out_sig=[np.float32],
        )
        self.bin_idx = bin_idx
        self.gain = gain

    def work(self, input_items, output_items):
        idx = max(0, min(127, int(self.bin_idx)))
        output_items[0][:] = input_items[0][:, idx] * float(self.gain)
        return len(output_items[0])