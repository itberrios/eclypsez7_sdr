#ifndef SPECTRUM_CAPTURE_CTRL_H
#define SPECTRUM_CAPTURE_CTRL_H

#include <stdint.h>
#include "xil_io.h"

/* Register Offsets */
#define SPEC_CAP_REG_CTRL         0x00U
#define SPEC_CAP_REG_BIN_MASK_0   0x04U  /* Bins   0 ..  31 */
#define SPEC_CAP_REG_BIN_MASK_1   0x08U  /* Bins  32 ..  63 */
#define SPEC_CAP_REG_BIN_MASK_2   0x0CU  /* Bins  64 ..  95 */
#define SPEC_CAP_REG_BIN_MASK_3   0x10U  /* Bins  96 .. 127 */
#define SPEC_CAP_REG_PKT_FRAMES   0x14U  /* [23:0] P: frames per TLAST */
#define SPEC_CAP_REG_BURST_FRAMES 0x18U  /* [23:0] K: frames per burst (0 = continuous) */
#define SPEC_CAP_REG_SKIP_FRAMES  0x1CU  /* [23:0] M: frames skipped between bursts */
#define SPEC_CAP_REG_STATUS       0x20U  /* [0]=busy, [1]=done, [2]=drop, [31:8]=frames */
#define SPEC_CAP_REG_ID           0x24U  /* Expected: 0x53504301 ("SPC\x01") */

#define SPEC_CAP_EXPECTED_ID      0x53504301U

/* REG_CTRL Bit Definitions */
#define SPEC_CAP_CTRL_ENABLE      (1U << 0)
#define SPEC_CAP_CTRL_ONE_SHOT    (1U << 1)
#define SPEC_CAP_CTRL_CH_SHIFT    2U
#define SPEC_CAP_CTRL_CLEAR_DROP  (1U << 4)

/* Channel Modes */
#define SPEC_CAP_CH_DUAL          0U  /* 64b beat = {Ch2_IQ, Ch1_IQ} */
#define SPEC_CAP_CH_1_ONLY        1U  /* 64b beat = {Bin_Hi_Ch1, Bin_Lo_Ch1} */
#define SPEC_CAP_CH_2_ONLY        2U  /* 64b beat = {Bin_Hi_Ch2, Bin_Lo_Ch2} */

/* REG_STATUS Bit Definitions */
#define SPEC_CAP_STAT_BUSY        (1U << 0)
#define SPEC_CAP_STAT_DONE        (1U << 1)
#define SPEC_CAP_STAT_DROP        (1U << 2)

/* Basic Helpers */
static inline uint32_t spec_cap_read_id(UINTPTR base) {
    return Xil_In32(base + SPEC_CAP_REG_ID);
}

static inline uint32_t spec_cap_status(UINTPTR base) {
    return Xil_In32(base + SPEC_CAP_REG_STATUS);
}

static inline int spec_cap_is_busy(UINTPTR base) {
    return (spec_cap_status(base) & SPEC_CAP_STAT_BUSY) != 0U;
}

static inline int spec_cap_is_done(UINTPTR base) {
    return (spec_cap_status(base) & SPEC_CAP_STAT_DONE) != 0U;
}

static inline int spec_cap_has_drop(UINTPTR base) {
    return (spec_cap_status(base) & SPEC_CAP_STAT_DROP) != 0U;
}

static inline uint32_t spec_cap_frames_captured(UINTPTR base) {
    return (spec_cap_status(base) >> 8) & 0x00FFFFFFU;
}

/* Clean stop: finishes active TLAST packet, waits until controller returns to IDLE */
static inline void spec_cap_stop(UINTPTR base) {
    uint32_t ctrl = Xil_In32(base + SPEC_CAP_REG_CTRL);
    Xil_Out32(base + SPEC_CAP_REG_CTRL, ctrl & ~SPEC_CAP_CTRL_ENABLE);
    while (spec_cap_is_busy(base)) {
        /* wait for active packet TLAST and output FIFO drain */
    }
}

/* Build a 128-bit bin mask for 'count' contiguous bins starting at 'start_bin' (wraps mod 128).
 * Example: start_bin = 96, count = 64 -> enables bins 96..127 and 0..31 (centered on DC). */
static inline void spec_cap_make_mask_range(uint32_t mask[4], uint8_t start_bin, uint8_t count) {
    mask[0] = mask[1] = mask[2] = mask[3] = 0U;
    if (count > 128U) count = 128U;
    for (uint8_t i = 0; i < count; i++) {
        uint8_t b = (uint8_t)((start_bin + i) & 0x7FU);
        mask[b >> 5] |= (1U << (b & 0x1FU));
    }
}

/* Low-level atomic arm: writes all config registers first, then enables capture */
static inline void spec_cap_arm(
    UINTPTR        base,
    uint8_t        one_shot,
    uint8_t        ch_mode,
    const uint32_t bin_mask[4],
    uint32_t       pkt_frames,
    uint32_t       burst_frames,
    uint32_t       skip_frames
) {
    /* Ensure stopped before reprogramming */
    spec_cap_stop(base);

    Xil_Out32(base + SPEC_CAP_REG_BIN_MASK_0,   bin_mask[0]);
    Xil_Out32(base + SPEC_CAP_REG_BIN_MASK_1,   bin_mask[1]);
    Xil_Out32(base + SPEC_CAP_REG_BIN_MASK_2,   bin_mask[2]);
    Xil_Out32(base + SPEC_CAP_REG_BIN_MASK_3,   bin_mask[3]);
    Xil_Out32(base + SPEC_CAP_REG_PKT_FRAMES,   pkt_frames   & 0x00FFFFFFU);
    Xil_Out32(base + SPEC_CAP_REG_BURST_FRAMES, burst_frames & 0x00FFFFFFU);
    Xil_Out32(base + SPEC_CAP_REG_SKIP_FRAMES,  skip_frames  & 0x00FFFFFFU);

    uint32_t ctrl = SPEC_CAP_CTRL_ENABLE
                  | SPEC_CAP_CTRL_CLEAR_DROP
                  | (one_shot ? SPEC_CAP_CTRL_ONE_SHOT : 0U)
                  | (((uint32_t)(ch_mode & 0x3U)) << SPEC_CAP_CTRL_CH_SHIFT);
    Xil_Out32(base + SPEC_CAP_REG_CTRL, ctrl);
}

/* -------------------------------------------------------------------------
 * High-Level Mode Presets (Arm axi_dma_0 BEFORE calling these!)
 * ------------------------------------------------------------------------- */

/* Option 1: Deep DDR3 One-Shot Snapshot (Dual-Ch, all 128 bins, 1,024 B/frame)
 * Example: num_frames = 200000 (1.0 s = 204.8 MB), pkt_frames = 4096 (4 MB/BD) */
static inline void spec_cap_start_option1_snapshot(
    UINTPTR base, uint32_t num_frames, uint32_t pkt_frames
) {
    const uint32_t all_bins[4] = {0xFFFFFFFFU, 0xFFFFFFFFU, 0xFFFFFFFFU, 0xFFFFFFFFU};
    spec_cap_arm(base, 1U, SPEC_CAP_CH_DUAL, all_bins, pkt_frames, num_frames, 0U);
}

/* Option 3A: Continuous 64-Bin Dual-Channel (512 B/frame; P=2 -> 1,024 B/pkt @ 832 Mbps)
 * Example: start_bin = 96 -> centered 12.8 MHz span (bins 96..127 and 0..31) */
// static inline void spec_cap_start_option3_dual64(
//     UINTPTR base, uint8_t start_bin, uint32_t pkt_frames
// ) {
//     uint32_t mask[4];
//     spec_cap_make_mask_range(mask, start_bin, 64U);
//     spec_cap_arm(base, 0U, SPEC_CAP_CH_DUAL, mask, pkt_frames, 0U, 0U);
// }


static inline void spec_cap_start_option3_dual_window(uintptr_t base,
                                                      uint32_t start_bin,
                                                      uint32_t num_bins,
                                                      uint32_t pkt_frames)
{
    uint32_t bin_mask[4];
    spec_cap_make_mask_range(bin_mask, start_bin, num_bins);
    spec_cap_arm(base, 0U, 0U, bin_mask, pkt_frames, 0U, 0U); /* ch_mode 0 = dual channel */
}


/* Option 3B: Continuous 128-Bin Single-Channel (512 B/frame; P=2 -> 1,024 B/pkt @ 832 Mbps)
 * ch_mode: SPEC_CAP_CH_1_ONLY or SPEC_CAP_CH_2_ONLY */
static inline void spec_cap_start_option3_single120(
    UINTPTR base, uint8_t ch_mode, uint32_t pkt_frames
) {
    // const uint32_t all_bins[4] = {0xFFFFFFFFU, 0xFFFFFFFFU, 0xFFFFFFFFU, 0xFFFFFFFFU};
    // spec_cap_arm(base, 0U, ch_mode, all_bins, pkt_frames, 0U, 0U);

    // new
    const uint32_t bin_mask[4] = {
                0xFFFFFFFFU, /* bins   0..31 (all enabled)       */
                0x0FFFFFFFU, /* bins  32..59 (skip 60..63)       */
                0xFFFFFFF0U, /* bins  68..95 (skip 64..67)       */
                0xFFFFFFFFU  /* bins  96..127 (all enabled)      */
            };
    spec_cap_arm(base, 0U, ch_mode, bin_mask, pkt_frames, 0U, 0U);
                        
}

/* Option 2: Periodic K-Frame Bursts / M-Frame Skips (Dual-Ch, all 128 bins)
 * Example: k_frames = 2048 (10.24 ms), m_skip = 3072 (15.36 ms), pkt_frames = 1 */
static inline void spec_cap_start_option2_periodic(
    UINTPTR base, uint32_t k_frames, uint32_t m_skip, uint32_t pkt_frames
) {
    const uint32_t all_bins[4] = {0xFFFFFFFFU, 0xFFFFFFFFU, 0xFFFFFFFFU, 0xFFFFFFFFU};
    spec_cap_arm(base, 0U, SPEC_CAP_CH_DUAL, all_bins, pkt_frames, k_frames, m_skip);
}

#endif /* SPECTRUM_CAPTURE_CTRL_H */