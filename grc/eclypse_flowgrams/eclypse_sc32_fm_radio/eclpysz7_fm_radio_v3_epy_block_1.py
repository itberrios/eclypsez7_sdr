import time
import numpy as np
from gnuradio import gr

# IEC 62106 offset words (CRC-10 poly x^10+x^8+x^7+x^5+x^4+x^3+1 -> 0x1B9)
OFFSETS = {0x0FC: 0, 0x198: 1, 0x168: 2, 0x350: 2, 0x1B4: 3}
EXPECTED_NEXT = {0: (1,), 1: (2,), 2: (3,), 3: (0,)}


def calc_offset(reg26: int) -> int:
    data = (reg26 >> 10) & 0xFFFF
    rx_chk = reg26 & 0x3FF
    crc = 0
    for i in range(15, -1, -1):
        fb = ((data >> i) & 1) ^ ((crc >> 9) & 1)
        crc = (crc << 1) & 0x3FF
        if fb:
            crc ^= 0x1B9
    return crc ^ rx_chk


def pi_to_callsign(pi: int) -> str:
    if 0xAF10 <= pi <= 0xAF99:
        pi = (pi & 0x00FF) << 8
    elif 0xA100 <= pi <= 0xA9FF:
        pi = ((pi & 0x0F00) << 4) | (pi & 0x00FF)

    if 0x1000 <= pi <= 0x54A7:
        v, prefix = pi - 0x1000, "K"
    elif 0x54A8 <= pi <= 0x994F:
        v, prefix = pi - 0x54A8, "W"
    else:
        return ""
    c1, rem = divmod(v, 676)
    c2, c3 = divmod(rem, 26)
    return f"{prefix}{chr(65 + c1)}{chr(65 + c2)}{chr(65 + c3)}"


class blk(gr.sync_block):
    """1187.5 bps RDS block sync, CRC checker, callsign, AF, and double-buffered text decoder."""

    def __init__(self, output_file="rds_info.txt"):
        gr.sync_block.__init__(
            self,
            name="RDS Python Decoder",
            in_sig=[np.uint8],
            out_sig=None,
        )
        self.output_file = output_file

        # Sync & quality stats
        self.reg = 0
        self.bit_idx = 0
        self.synced = False
        self.bits_in_blk = 0
        self.expected_blk = 0
        self.bad_blks = 0
        self.last_hit = (-999, -1, 0)
        self.win_ok = 0
        self.win_err = 0

        # Decoded station state
        self.group = [None, None, None, None]
        self.pi = None
        self.pending_pi = None
        self.ps = [" "] * 8
        self.ps_buf = [" "] * 8
        self.ps_mask = 0
        self.rt = [" "] * 64
        self.rt_ab = None
        self.af_mhz = set()
        self.last_printed = ""
        print("[RDS] Decoder initialized (waiting for block sync...)", flush=True)

    def _reset_station_fields(self):
        self.ps = [" "] * 8
        self.ps_buf = [" "] * 8
        self.ps_mask = 0
        self.rt = [" "] * 64
        self.rt_ab = None
        self.af_mhz = set()

    def _emit(self):
        pi_str = f"0x{self.pi:04X}" if self.pi is not None else "----"
        call = pi_to_callsign(self.pi) if self.pi is not None else ""
        call_str = f" ({call})" if call else ""
        af_str = ""
        if self.af_mhz:
            af_list = ", ".join(f"{f:.1f}" for f in sorted(self.af_mhz))
            af_str = f" | AF=[{af_list} MHz]"
        ps_str = "".join(self.ps).rstrip()
        rt_str = "".join(self.rt).split("\r")[0].rstrip()

        line = f"[RDS] PI={pi_str}{call_str}{af_str} | PS='{ps_str}' | RT='{rt_str}'"
        if line != self.last_printed:
            print(line, flush=True)
            self.last_printed = line
            if self.output_file:
                try:
                    with open(self.output_file, "w") as f:
                        f.write(f"Updated: {time.strftime('%Y-%m-%d %H:%M:%S')}\n{line}\n")
                except OSError:
                    pass

    def _handle_block(self, blk_num: int, data: int):
        if blk_num == 0:
            self.group = [data, None, None, None]
            if self.pi is None:
                self.pi = data
                self.pending_pi = None
            elif data != self.pi:
                if data == self.pending_pi:
                    self.pi = data
                    self.pending_pi = None
                    self._reset_station_fields()
                else:
                    self.pending_pi = data
            else:
                self.pending_pi = None
            return

        self.group[blk_num] = data
        if blk_num != 3 or self.group[1] is None:
            return

        b, c, d = self.group[1], self.group[2], self.group[3]
        gtype = (b >> 12) & 0xF
        ver = (b >> 11) & 1  # 0=A, 1=B

        # Group 0A / 0B: Double-buffered Program Service (PS) + Alternative Frequencies
        if gtype == 0:
            if ver == 0 and c is not None:
                b1, b2 = (c >> 8) & 0xFF, c & 0xFF
                if b1 != 250:
                    for code in (b1, b2):
                        if 1 <= code <= 204:
                            self.af_mhz.add(round(87.5 + code * 0.1, 1))

            seg_idx = b & 0x3
            seg = seg_idx * 2
            b_hi, b_lo = (d >> 8) & 0xFF, d & 0xFF
            c0 = chr(b_hi) if 32 <= b_hi < 127 else " "
            c1 = chr(b_lo) if 32 <= b_lo < 127 else " "

            # Reset buffer only if a repeated segment changed (new Dynamic PS word)
            if (self.ps_mask & (1 << seg_idx)) and (
                self.ps_buf[seg] != c0 or self.ps_buf[seg + 1] != c1
            ):
                self.ps_buf = [" "] * 8
                self.ps_mask = 0

            self.ps_buf[seg] = c0
            self.ps_buf[seg + 1] = c1
            self.ps_mask |= (1 << seg_idx)

            if self.ps_mask == 0x0F:
                self.ps = list(self.ps_buf)
                self.ps_mask = 0
                self._emit()

        # Group 2A (64-char) / 2B (32-char): RadioText
        elif gtype == 2:
            if ver == 0 and c is None:
                return
            ab = (b >> 4) & 1
            if self.rt_ab is not None and ab != self.rt_ab:
                self.rt = [" "] * 64
            self.rt_ab = ab
            addr = b & 0xF
            if ver == 0:
                chars = ((c >> 8) & 0xFF, c & 0xFF, (d >> 8) & 0xFF, d & 0xFF)
                base = addr * 4
            else:
                chars = ((d >> 8) & 0xFF, d & 0xFF)
                base = addr * 2
            for k, ch in enumerate(chars):
                if ch == 0x0D or (32 <= ch < 127):
                    if base + k < 64:
                        self.rt[base + k] = chr(ch)
            self._emit()

    def work(self, input_items, output_items):
        for b in input_items[0]:
            self.reg = ((self.reg << 1) | int(b & 1)) & 0x3FFFFFF
            self.bit_idx += 1

            if not self.synced:
                if (self.bit_idx % 6000) == 0:
                    print(f"[RDS] Searching for sync... ({self.bit_idx} bits rx)", flush=True)
                blk_num = OFFSETS.get(calc_offset(self.reg), -1)
                if blk_num >= 0:
                    prev_idx, prev_blk, prev_data = self.last_hit
                    data = (self.reg >> 10) & 0xFFFF
                    if self.bit_idx - prev_idx == 26 and blk_num in EXPECTED_NEXT.get(prev_blk, ()):
                        self.synced = True
                        self.bits_in_blk = 0
                        self.bad_blks = 0
                        self.group = [None, None, None, None]
                        self.expected_blk = (blk_num + 1) % 4
                        print("[RDS] Block sync locked", flush=True)
                        self._handle_block(prev_blk, prev_data)
                        self._handle_block(blk_num, data)
                    else:
                        self.last_hit = (self.bit_idx, blk_num, data)
            else:
                self.bits_in_blk += 1
                if self.bits_in_blk == 26:
                    self.bits_in_blk = 0
                    if self.expected_blk == 0:
                        self.group = [None, None, None, None]

                    blk_num = OFFSETS.get(calc_offset(self.reg), -1)
                    if blk_num == self.expected_blk:
                        self.bad_blks = 0
                        self.win_ok += 1
                        self._handle_block(blk_num, (self.reg >> 10) & 0xFFFF)
                    else:
                        self.group[self.expected_blk] = None
                        self.bad_blks += 1
                        self.win_err += 1
                        if self.bad_blks >= 8:
                            self.synced = False
                            self.group = [None, None, None, None]
                            self.ps_buf = [" "] * 8
                            self.ps_mask = 0
                            self.last_hit = (-999, -1, 0)
                            print("[RDS] Sync lost, re-acquiring...", flush=True)
                    self.expected_blk = (self.expected_blk + 1) % 4

                    tot = self.win_ok + self.win_err
                    if tot >= 180:
                        pct = 100.0 * self.win_ok / tot
                        print(f"[RDS STAT] Valid blocks: {self.win_ok}/{tot} ({pct:.1f}%)", flush=True)
                        self.win_ok = 0
                        self.win_err = 0
        return len(input_items[0])















# import time
# import numpy as np
# from gnuradio import gr

# # IEC 62106 offset words (CRC-10 poly x^10+x^8+x^7+x^5+x^4+x^3+1 -> 0x1B9)
# OFFSETS = {0x0FC: 0, 0x198: 1, 0x168: 2, 0x350: 2, 0x1B4: 3}
# EXPECTED_NEXT = {0: (1,), 1: (2,), 2: (3,), 3: (0,)}


# def calc_offset(reg26: int) -> int:
#     data = (reg26 >> 10) & 0xFFFF
#     rx_chk = reg26 & 0x3FF
#     crc = 0
#     for i in range(15, -1, -1):
#         fb = ((data >> i) & 1) ^ ((crc >> 9) & 1)
#         crc = (crc << 1) & 0x3FF
#         if fb:
#             crc ^= 0x1B9
#     return crc ^ rx_chk


# def pi_to_callsign(pi: int) -> str:
#     if 0xAF10 <= pi <= 0xAF99:
#         pi = (pi & 0x00FF) << 8
#     elif 0xA100 <= pi <= 0xA9FF:
#         pi = ((pi & 0x0F00) << 4) | (pi & 0x00FF)

#     if 0x1000 <= pi <= 0x54A7:
#         v, prefix = pi - 0x1000, "K"
#     elif 0x54A8 <= pi <= 0x994F:
#         v, prefix = pi - 0x54A8, "W"
#     else:
#         return ""
#     c1, rem = divmod(v, 676)
#     c2, c3 = divmod(rem, 26)
#     return f"{prefix}{chr(65 + c1)}{chr(65 + c2)}{chr(65 + c3)}"


# class blk(gr.sync_block):
#     """1187.5 bps RDS block sync, CRC checker, callsign, AF, and text decoder."""

#     def __init__(self, output_file="rds_info.txt"):
#         gr.sync_block.__init__(
#             self,
#             name="RDS Python Decoder",
#             in_sig=[np.uint8],
#             out_sig=None,
#         )
#         self.output_file = output_file

#         # Sync & quality stats
#         self.reg = 0
#         self.bit_idx = 0
#         self.synced = False
#         self.bits_in_blk = 0
#         self.expected_blk = 0
#         self.bad_blks = 0
#         self.last_hit = (-999, -1, 0)
#         self.win_ok = 0
#         self.win_err = 0

#         # Decoded station state
#         self.group = [None, None, None, None]
#         self.pi = None
#         self.pending_pi = None
#         self.ps = [" "] * 8
#         self.ps_mask = 0
#         self.rt = [" "] * 64
#         self.rt_ab = None
#         self.af_mhz = set()
#         self.last_printed = ""

#     def _reset_station_fields(self):
#         self.ps = [" "] * 8
#         self.ps_mask = 0
#         self.rt = [" "] * 64
#         self.rt_ab = None
#         self.af_mhz = set()

#     def _emit(self):
#         pi_str = f"0x{self.pi:04X}" if self.pi is not None else "----"
#         call = pi_to_callsign(self.pi) if self.pi is not None else ""
#         call_str = f" ({call})" if call else ""
#         af_str = ""
#         if self.af_mhz:
#             af_list = ", ".join(f"{f:.1f}" for f in sorted(self.af_mhz))
#             af_str = f" | AF=[{af_list} MHz]"
#         ps_str = "".join(self.ps).rstrip()
#         rt_str = "".join(self.rt).split("\r")[0].rstrip()

#         line = f"[RDS] PI={pi_str}{call_str}{af_str} | PS='{ps_str}' | RT='{rt_str}'"
#         if line != self.last_printed:
#             print(line, flush=True)
#             self.last_printed = line
#             if self.output_file:
#                 try:
#                     with open(self.output_file, "w") as f:
#                         f.write(f"Updated: {time.strftime('%Y-%m-%d %H:%M:%S')}\n{line}\n")
#                 except OSError:
#                     pass

#     def _handle_block(self, blk_num: int, data: int):
#         if blk_num == 0:
#             self.group = [data, None, None, None]
#             if self.pi is None:
#                 self.pi = data
#                 self.pending_pi = None
#             elif data != self.pi:
#                 if data == self.pending_pi:
#                     self.pi = data
#                     self.pending_pi = None
#                     self._reset_station_fields()
#                 else:
#                     self.pending_pi = data
#             else:
#                 self.pending_pi = None
#             return

#         self.group[blk_num] = data
#         if blk_num != 3 or self.group[1] is None:
#             return

#         b, c, d = self.group[1], self.group[2], self.group[3]
#         gtype = (b >> 12) & 0xF
#         ver = (b >> 11) & 1  # 0=A, 1=B

#         # Group 0A / 0B: Station Name (PS) + Group 0A Alternative Frequencies
#         if gtype == 0:
#             if ver == 0 and c is not None:
#                 b1, b2 = (c >> 8) & 0xFF, c & 0xFF
#                 if b1 != 250:
#                     for code in (b1, b2):
#                         if 1 <= code <= 204:
#                             self.af_mhz.add(round(87.5 + code * 0.1, 1))

#             seg_idx = b & 0x3
#             if seg_idx == 0:
#                 self.ps_buf = [" "] * 8
#                 self.ps_mask = 0
#             seg = seg_idx * 2
#             for k, ch in enumerate(((d >> 8) & 0xFF, d & 0xFF)):
#                 if 32 <= ch < 127:
#                     self.ps_buf[seg + k] = chr(ch)
#             self.ps_mask |= (1 << seg_idx)
#             if self.ps_mask == 0x0F:
#                 self.ps = list(self.ps_buf)
#                 self.ps_mask = 0
#                 self._emit()

#             # seg = (b & 0x3) * 2
#             # for k, ch in enumerate(((d >> 8) & 0xFF, d & 0xFF)):
#             #     if 32 <= ch < 127:
#             #         self.ps[seg + k] = chr(ch)
#             # self._emit()

#         # Group 2A (64-char) / 2B (32-char): RadioText
#         elif gtype == 2:
#             if ver == 0 and c is None:
#                 return  # Never write partial/stale Group 2A segments
#             ab = (b >> 4) & 1
#             if self.rt_ab is not None and ab != self.rt_ab:
#                 self.rt = [" "] * 64
#             self.rt_ab = ab
#             addr = b & 0xF
#             if ver == 0:
#                 chars = ((c >> 8) & 0xFF, c & 0xFF, (d >> 8) & 0xFF, d & 0xFF)
#                 base = addr * 4
#             else:
#                 chars = ((d >> 8) & 0xFF, d & 0xFF)
#                 base = addr * 2
#             for k, ch in enumerate(chars):
#                 if ch == 0x0D or (32 <= ch < 127):
#                     if base + k < 64:
#                         self.rt[base + k] = chr(ch)
#             self._emit()

#     def work(self, input_items, output_items):
#         for b in input_items[0]:
#             self.reg = ((self.reg << 1) | int(b & 1)) & 0x3FFFFFF
#             self.bit_idx += 1

#             if not self.synced:
#                 blk_num = OFFSETS.get(calc_offset(self.reg), -1)
#                 if blk_num >= 0:
#                     prev_idx, prev_blk, prev_data = self.last_hit
#                     data = (self.reg >> 10) & 0xFFFF
#                     if self.bit_idx - prev_idx == 26 and blk_num in EXPECTED_NEXT.get(prev_blk, ()):
#                         self.synced = True
#                         self.bits_in_blk = 0
#                         self.bad_blks = 0
#                         self.group = [None, None, None, None]
#                         self.expected_blk = (blk_num + 1) % 4
#                         print("[RDS] Block sync locked", flush=True)
#                         self._handle_block(prev_blk, prev_data)
#                         self._handle_block(blk_num, data)
#                     else:
#                         self.last_hit = (self.bit_idx, blk_num, data)
#             else:
#                 self.bits_in_blk += 1
#                 if self.bits_in_blk == 26:
#                     self.bits_in_blk = 0
#                     if self.expected_blk == 0:
#                         self.group = [None, None, None, None]

#                     blk_num = OFFSETS.get(calc_offset(self.reg), -1)
#                     if blk_num == self.expected_blk:
#                         self.bad_blks = 0
#                         self.win_ok += 1
#                         self._handle_block(blk_num, (self.reg >> 10) & 0xFFFF)
#                     else:
#                         self.group[self.expected_blk] = None
#                         self.bad_blks += 1
#                         self.win_err += 1
#                         if self.bad_blks >= 8:
#                             self.synced = False
#                             self.group = [None, None, None, None]
#                             self.last_hit = (-999, -1, 0)
#                             print("[RDS] Sync lost, re-acquiring...", flush=True)
#                     self.expected_blk = (self.expected_blk + 1) % 4

#                     tot = self.win_ok + self.win_err
#                     if tot >= 180:
#                         pct = 100.0 * self.win_ok / tot
#                         print(f"[RDS STAT] Valid blocks: {self.win_ok}/{tot} ({pct:.1f}%)", flush=True)
#                         self.win_ok = 0
#                         self.win_err = 0
#         return len(input_items[0])



















# import time
# import numpy as np
# from gnuradio import gr

# # IEC 62106 offset words (CRC-10 poly x^10+x^8+x^7+x^5+x^4+x^3+1 -> 0x1B9)
# OFFSETS = {0x0FC: 0, 0x198: 1, 0x168: 2, 0x350: 2, 0x1B4: 3}
# EXPECTED_NEXT = {0: (1,), 1: (2,), 2: (3,), 3: (0,)}


# def calc_offset(reg26: int) -> int:
#     data = (reg26 >> 10) & 0xFFFF
#     rx_chk = reg26 & 0x3FF
#     crc = 0
#     for i in range(15, -1, -1):
#         fb = ((data >> i) & 1) ^ ((crc >> 9) & 1)
#         crc = (crc << 1) & 0x3FF
#         if fb:
#             crc ^= 0x1B9
#     return crc ^ rx_chk


# def pi_to_callsign(pi: int) -> str:
#     # Reverse NRSC-4-B zero-nibble exceptions before standard K/W decode
#     if 0xAF10 <= pi <= 0xAF99:
#         pi = (pi & 0x00FF) << 8
#     elif 0xA100 <= pi <= 0xA9FF:
#         pi = ((pi & 0x0F00) << 4) | (pi & 0x00FF)

#     if 0x1000 <= pi <= 0x54A7:
#         v, prefix = pi - 0x1000, "K"
#     elif 0x54A8 <= pi <= 0x994F:
#         v, prefix = pi - 0x54A8, "W"
#     else:
#         return ""
#     c1, rem = divmod(v, 676)
#     c2, c3 = divmod(rem, 26)
#     return f"{prefix}{chr(65 + c1)}{chr(65 + c2)}{chr(65 + c3)}"


# class blk(gr.sync_block):
#     """First-principles 1187.5 bps RDS block sync, CRC checker, callsign, AF, and text decoder."""

#     def __init__(self, output_file="rds_info.txt"):
#         gr.sync_block.__init__(
#             self,
#             name="RDS Python Decoder",
#             in_sig=[np.uint8],
#             out_sig=None,
#         )
#         self.output_file = "rds_info.txt" # output_file

#         # Sync state
#         self.reg = 0
#         self.bit_idx = 0
#         self.synced = False
#         self.bits_in_blk = 0
#         self.expected_blk = 0
#         self.bad_blks = 0
#         self.last_hit = (-999, -1, 0)  # (bit_idx, blk_num, data)

#         # Decoded station state
#         self.group = [None, None, None, None]
#         self.pi = None
#         self.pending_pi = None
#         self.ps = [" "] * 8
#         self.rt = [" "] * 64
#         self.rt_ab = None
#         self.af_mhz = set()
#         self.last_printed = ""

#     def _reset_station_fields(self):
#         self.ps = [" "] * 8
#         self.rt = [" "] * 64
#         self.rt_ab = None
#         self.af_mhz = set()

#     def _emit(self):
#         pi_str = f"0x{self.pi:04X}" if self.pi is not None else "----"
#         call = pi_to_callsign(self.pi) if self.pi is not None else ""
#         call_str = f" ({call})" if call else ""
#         af_str = ""
#         if self.af_mhz:
#             af_list = ", ".join(f"{f:.1f}" for f in sorted(self.af_mhz))
#             af_str = f" | AF=[{af_list} MHz]"
#         ps_str = "".join(self.ps).rstrip()
#         rt_str = "".join(self.rt).split("\r")[0].rstrip()

#         line = f"[RDS] PI={pi_str}{call_str}{af_str} | PS='{ps_str}' | RT='{rt_str}'"
#         if line != self.last_printed:
#             print(line, flush=True)
#             self.last_printed = line
#             if self.output_file:
#                 try:
#                     with open(self.output_file, "w") as f:
#                         f.write(f"Updated: {time.strftime('%Y-%m-%d %H:%M:%S')}\n{line}\n")
#                 except OSError:
#                     pass

#     def _handle_block(self, blk_num: int, data: int):
#         if blk_num == 0:
#             self.group = [data, None, None, None]
#             if self.pi is None:
#                 self.pi = data
#                 self.pending_pi = None
#             elif data != self.pi:
#                 # Require two matching Block A hits before resetting on station retune
#                 if data == self.pending_pi:
#                     self.pi = data
#                     self.pending_pi = None
#                     self._reset_station_fields()
#                 else:
#                     self.pending_pi = data
#             else:
#                 self.pending_pi = None
#             return

#         self.group[blk_num] = data
#         if blk_num != 3 or self.group[1] is None:
#             return

#         b, c, d = self.group[1], self.group[2], self.group[3]
#         gtype = (b >> 12) & 0xF
#         ver = (b >> 11) & 1  # 0=A, 1=B

#         # Group 0A / 0B: 8-char Program Service (Station Name) + Group 0A Alternative Frequencies
#         if gtype == 0:
#             if ver == 0 and c is not None:
#                 b1, b2 = (c >> 8) & 0xFF, c & 0xFF
#                 if b1 != 250:  # 250 (0xFA) flags that b2 is an LF/MF code, not FM
#                     for code in (b1, b2):
#                         if 1 <= code <= 204:
#                             self.af_mhz.add(round(87.5 + code * 0.1, 1))
#             seg = (b & 0x3) * 2
#             for k, ch in enumerate(((d >> 8) & 0xFF, d & 0xFF)):
#                 if 32 <= ch < 127:
#                     self.ps[seg + k] = chr(ch)
#             self._emit()

#         # Group 2A (64-char) / 2B (32-char): RadioText
#         elif gtype == 2:
#             ab = (b >> 4) & 1
#             if self.rt_ab is not None and ab != self.rt_ab:
#                 self.rt = [" "] * 64
#             self.rt_ab = ab
#             addr = b & 0xF
#             if ver == 0 and c is not None:
#                 chars = ((c >> 8) & 0xFF, c & 0xFF, (d >> 8) & 0xFF, d & 0xFF)
#                 base = addr * 4
#             elif ver == 1:
#                 chars = ((d >> 8) & 0xFF, d & 0xFF)
#                 base = addr * 2
#             else:
#                 return
#             for k, ch in enumerate(chars):
#                 if ch == 0x0D or (32 <= ch < 127):
#                     if base + k < 64:
#                         self.rt[base + k] = chr(ch)
#             self._emit()

#     def work(self, input_items, output_items):
#         for b in input_items[0]:
#             self.reg = ((self.reg << 1) | int(b & 1)) & 0x3FFFFFF
#             self.bit_idx += 1

#             if not self.synced:
#                 blk_num = OFFSETS.get(calc_offset(self.reg), -1)
#                 if blk_num >= 0:
#                     prev_idx, prev_blk, prev_data = self.last_hit
#                     data = (self.reg >> 10) & 0xFFFF
#                     if self.bit_idx - prev_idx == 26 and blk_num in EXPECTED_NEXT.get(prev_blk, ()):
#                         self.synced = True
#                         self.bits_in_blk = 0
#                         self.bad_blks = 0
#                         self.expected_blk = (blk_num + 1) % 4
#                         print("[RDS] Block sync locked", flush=True)
#                         self._handle_block(prev_blk, prev_data)
#                         self._handle_block(blk_num, data)
#                     else:
#                         self.last_hit = (self.bit_idx, blk_num, data)
#             else:
#                 self.bits_in_blk += 1
#                 if self.bits_in_blk == 26:
#                     self.bits_in_blk = 0
#                     blk_num = OFFSETS.get(calc_offset(self.reg), -1)
#                     if blk_num == self.expected_blk:
#                         self.bad_blks = 0
#                         self._handle_block(blk_num, (self.reg >> 10) & 0xFFFF)
#                     else:
#                         self.bad_blks += 1
#                         if self.bad_blks >= 8:
#                             self.synced = False
#                             self.last_hit = (-999, -1, 0)
#                             print("[RDS] Sync lost, re-acquiring...", flush=True)
#                     self.expected_blk = (self.expected_blk + 1) % 4
#         return len(input_items[0])














# import numpy as np
# from gnuradio import gr

# # IEC 62106 offset words (CRC-10 poly x^10+x^8+x^7+x^5+x^4+x^3+1 -> 0x1B9)
# OFFSETS = {0x0FC: 0, 0x198: 1, 0x168: 2, 0x350: 2, 0x1B4: 3}
# EXPECTED_NEXT = {0: (1,), 1: (2,), 2: (3,), 3: (0,)}


# def calc_offset(reg26: int) -> int:
#     data = (reg26 >> 10) & 0xFFFF
#     rx_chk = reg26 & 0x3FF
#     crc = 0
#     for i in range(15, -1, -1):
#         fb = ((data >> i) & 1) ^ ((crc >> 9) & 1)
#         crc = (crc << 1) & 0x3FF
#         if fb:
#             crc ^= 0x1B9
#     return crc ^ rx_chk


# def pi_to_callsign(pi: int) -> str:
#     if 0x1000 <= pi <= 0x54A7:
#         v, prefix = pi - 0x1000, "K"
#     elif 0x54A8 <= pi <= 0x994F:
#         v, prefix = pi - 0x54A8, "W"
#     else:
#         return ""
#     c1, rem = divmod(v, 676)
#     c2, c3 = divmod(rem, 26)
#     return f"{prefix}{chr(65 + c1)}{chr(65 + c2)}{chr(65 + c3)}"


# class blk(gr.sync_block):
#     """First-principles 1187.5 bps RDS block sync, CRC checker, and PS/RT decoder."""

#     def __init__(self):
#         gr.sync_block.__init__(
#             self,
#             name="RDS Python Decoder",
#             in_sig=[np.uint8],
#             out_sig=None,
#         )
#         self.reg = 0
#         self.bit_idx = 0
#         self.synced = False
#         self.bits_in_blk = 0
#         self.expected_blk = 0
#         self.bad_blks = 0
#         self.last_hit = (-999, -1, 0)  # (bit_idx, blk_num, data)

#         self.group = [None, None, None, None]
#         self.pi = None
#         self.ps = [" "] * 8
#         self.rt = [" "] * 64
#         self.rt_ab = None
#         self.last_printed = ""

#     def _emit(self):
#         pi_str = f"0x{self.pi:04X}" if self.pi is not None else "----"
#         call = pi_to_callsign(self.pi) if self.pi is not None else ""
#         call_str = f" ({call})" if call else ""
#         ps_str = "".join(self.ps).rstrip()
#         rt_str = "".join(self.rt).split("\r")[0].rstrip()
#         line = f"[RDS] PI={pi_str}{call_str} | PS='{ps_str}' | RT='{rt_str}'"
#         if line != self.last_printed:
#             print(line, flush=True)
#             self.last_printed = line

#     def _handle_block(self, blk_num: int, data: int):
#         if blk_num == 0:
#             self.group = [data, None, None, None]
#             self.pi = data
#             return

#         self.group[blk_num] = data
#         if blk_num != 3 or self.group[1] is None:
#             return

#         b, c, d = self.group[1], self.group[2], self.group[3]
#         gtype = (b >> 12) & 0xF
#         ver = (b >> 11) & 1  # 0=A, 1=B

#         # Group 0A / 0B: 8-char Program Service (Station Name)
#         if gtype == 0:
#             seg = (b & 0x3) * 2
#             for k, ch in enumerate(((d >> 8) & 0xFF, d & 0xFF)):
#                 if 32 <= ch < 127:
#                     self.ps[seg + k] = chr(ch)
#             self._emit()

#         # Group 2A (64-char) / 2B (32-char): RadioText
#         elif gtype == 2:
#             ab = (b >> 4) & 1
#             if self.rt_ab is not None and ab != self.rt_ab:
#                 self.rt = [" "] * 64
#             self.rt_ab = ab
#             addr = b & 0xF
#             if ver == 0 and c is not None:
#                 chars = ((c >> 8) & 0xFF, c & 0xFF, (d >> 8) & 0xFF, d & 0xFF)
#                 base = addr * 4
#             elif ver == 1:
#                 chars = ((d >> 8) & 0xFF, d & 0xFF)
#                 base = addr * 2
#             else:
#                 return
#             for k, ch in enumerate(chars):
#                 if ch == 0x0D or (32 <= ch < 127):
#                     if base + k < 64:
#                         self.rt[base + k] = chr(ch)
#             self._emit()

#     def work(self, input_items, output_items):
#         for b in input_items[0]:
#             self.reg = ((self.reg << 1) | int(b & 1)) & 0x3FFFFFF
#             self.bit_idx += 1

#             if not self.synced:
#                 blk_num = OFFSETS.get(calc_offset(self.reg), -1)
#                 if blk_num >= 0:
#                     prev_idx, prev_blk, prev_data = self.last_hit
#                     data = (self.reg >> 10) & 0xFFFF
#                     if self.bit_idx - prev_idx == 26 and blk_num in EXPECTED_NEXT.get(prev_blk, ()):
#                         self.synced = True
#                         self.bits_in_blk = 0
#                         self.bad_blks = 0
#                         self.expected_blk = (blk_num + 1) % 4
#                         print("[RDS] Block sync locked", flush=True)
#                         self._handle_block(prev_blk, prev_data)
#                         self._handle_block(blk_num, data)
#                     else:
#                         self.last_hit = (self.bit_idx, blk_num, data)
#             else:
#                 self.bits_in_blk += 1
#                 if self.bits_in_blk == 26:
#                     self.bits_in_blk = 0
#                     blk_num = OFFSETS.get(calc_offset(self.reg), -1)
#                     if blk_num == self.expected_blk:
#                         self.bad_blks = 0
#                         self._handle_block(blk_num, (self.reg >> 10) & 0xFFFF)
#                     else:
#                         self.bad_blks += 1
#                         if self.bad_blks >= 8:
#                             self.synced = False
#                             self.last_hit = (-999, -1, 0)
#                             print("[RDS] Sync lost, re-acquiring...", flush=True)
#                     self.expected_blk = (self.expected_blk + 1) % 4
#         return len(input_items[0])