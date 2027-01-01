"""
Basic RDS Text Display
"""

import numpy as np
from gnuradio import gr
import time

class blk(gr.sync_block):
    """
    Basic RDS Text Display - Simplified for reliability
    """
    def __init__(self, output_file="rds_info.txt"):
        gr.sync_block.__init__(
            self,
            name='RDS Text Display',
            in_sig=[np.float32],
            out_sig=None
        )

        self.output_file = output_file
        self.last_display = time.time()
        self.update_interval = 10  # Seconds between outputs

        # RDS decoding state
        self.bit_buffer = []
        self.sync_found = False
        self.block_counter = 0
        self.bit_counter = 0

        # RDS text buffers
        self.ps_name = [' '] * 8      # Station name (8 chars)
        self.rt_text = [' '] * 64     # Radio text (song info)

        # Initialize file
        with open(self.output_file, 'w') as f:
            f.write(f"RDS Information - Started at {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write("--------------------------------------------------\n")

        print(f"Basic RDS Decoder initialized. Information will update every {self.update_interval} seconds")

    def work(self, input_items, output_items):
        """Process input bits and decode RDS data"""
        in0 = input_items[0]

        # Process each bit
        for bit in in0:
            # Clean up the input
            clean_bit = 1 if bit > 0.5 else 0

            # Add to buffer
            self.bit_buffer.append(clean_bit)
            if len(self.bit_buffer) > 104:
                self.bit_buffer = self.bit_buffer[-104:]

            # Look for sync pattern (simplified)
            if len(self.bit_buffer) >= 16:
                # Check for sync pattern
                sync_pattern = [0, 1, 1, 0, 1, 0, 0, 1, 0, 0, 0, 1, 0, 1, 0, 1]
                if all(a == b for a, b in zip(self.bit_buffer[-16:], sync_pattern)):
                    # Process a full 104-bit RDS group if possible
                    if len(self.bit_buffer) >= 104:
                        self.process_rds_group(self.bit_buffer[-104:])

        # Periodic display regardless of new data
        current_time = time.time()
        if current_time - self.last_display >= self.update_interval:
            self.last_display = current_time
            self.display_current_text()

        return len(input_items[0])

    def process_rds_group(self, bits):
        """Very basic RDS group processing - just extract possible text"""
        # Simply scan the bits for ASCII characters
        for i in range(0, len(bits)-8, 8):
            char_bits = bits[i:i+8]
            char_value = sum(bit << (7-j) for j, bit in enumerate(char_bits))

            # If it's a printable ASCII character, add it to our buffers
            if 32 <= char_value <= 126:
                # Alternate between PS and RT
                if i % 2 == 0 and i//8 < 8:
                    self.ps_name[i//8] = chr(char_value)
                elif i//8 < 64:
                    self.rt_text[i//8] = chr(char_value)

    def display_current_text(self):
        """Output the current RDS text to file and console"""
        # Convert to strings
        ps_str = ''.join(self.ps_name).strip()
        rt_str = ''.join(self.rt_text).strip()

        # Create output
        output = ""
        if ps_str:
            output += f"Station: {ps_str}\n"
        if rt_str:
            output += f"Text: {rt_str}"

        if not output:
            output = "No RDS data decoded yet"

        # Write to file
        try:
            with open(self.output_file, 'w') as f:
                f.write(f"RDS Information - Updated at {time.strftime('%H:%M:%S')}\n")
                f.write("--------------------------------------------------\n")
                f.write(output + "\n")
        except Exception as e:
            print(f"Error writing to file: {e}")

        # Print to console
        print(f"RDS: {output}")