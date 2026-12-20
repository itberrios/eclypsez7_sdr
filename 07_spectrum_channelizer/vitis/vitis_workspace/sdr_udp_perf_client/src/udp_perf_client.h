/*
 * Copyright (C) 2017 - 2019 Xilinx, Inc.
 * Copyright (C) 2022 - 2024 Advanced Micro Devices, Inc.
 * All rights reserved.
 * SPDX-License-Identifier: MIT
 */

#ifndef __UDP_PERF_CLIENT_H_
#define __UDP_PERF_CLIENT_H_

#ifdef __cplusplus
extern "C" {
#endif

#include "lwipopts.h"
#include "lwip/ip_addr.h"
#include "lwip/err.h"
#include "lwip/udp.h"
#include "lwip/inet.h"
#include "lwip/sockets.h"
#include "lwip/sys.h"
#include "errno.h"
#include <sleep.h>
#include <stdint.h>
#include <math.h>
#include "xil_printf.h"
#include "xil_io.h"
#include "xlwipconfig.h"
#include "xiltimer.h"
#include "xaxidma.h"
#include "xparameters.h"
#include "spectrum_capture_ctrl.h"

/* Used as indices into kLabel[] */
enum {
    KCONV_UNIT,
    KCONV_KILO,
    KCONV_MEGA,
    KCONV_GIGA,
};

static const char kLabel[] = { ' ', 'K', 'M', 'G' };

enum measure_t {
    BYTES,
    SPEED
};

enum report_type {
    INTER_REPORT,
    UDP_DONE_CLIENT,
    UDP_ABORTED_REMOTE
};

struct interim_report {
    u64_t start_time;
    u64_t last_report_time;
    u32_t total_bytes;
};

struct perf_stats {
    u8_t client_id;
    u64_t start_time;
    u64_t total_bytes;
    u64_t cnt_datagrams;
    struct interim_report i_report;
};

/* Seconds between periodic bandwidth reports */
#define INTERIM_REPORT_INTERVAL     5

/* Client port to connect */
#define UDP_CONN_PORT               5001

/* Time in seconds for Options 2 & 3 (0 = infinite; ignored by Option 1 snapshot) */
#define UDP_TIME_INTERVAL           40

/* Server to connect with */
#define UDP_SERVER_IP_ADDRESS       "192.168.1.100"

/* ========================================================================= */
/* Hardware Base Addresses                                                   */
/* ========================================================================= */
#define DMA_BASEADDR                XPAR_XAXIDMA_0_BASEADDR

#if defined(XPAR_SDR_CONTROLLER_BASEADDR)
    #define SDR_CTRL_BASEADDR       XPAR_SDR_CONTROLLER_BASEADDR
#elif defined(XPAR_SDR_CTRL_REGS_0_BASEADDR)
    #define SDR_CTRL_BASEADDR       XPAR_SDR_CTRL_REGS_0_BASEADDR
#else
    #define SDR_CTRL_BASEADDR       0x40000000U
#endif

#if defined(XPAR_AXIS_SPECTRUM_CAP_CTRL_BASEADDR)
    #define SPEC_CAP_BASEADDR       XPAR_AXIS_SPECTRUM_CAP_CTRL_BASEADDR
#elif defined(XPAR_AXIS_SPECTRUM_CAP_CTRL_0_BASEADDR)
    #define SPEC_CAP_BASEADDR       XPAR_AXIS_SPECTRUM_CAP_CTRL_0_BASEADDR
#else
    #define SPEC_CAP_BASEADDR       0x40001000U
#endif

/* Register Offsets inside sdr_ctrl_regs (AXI4-Lite Slave @ 0x40000000) */
#define SDR_REG_DDS1_PINC           0x00U  /* [31:0]  Ch1 NCO Phase Increment        */
#define SDR_REG_DDS2_PINC           0x04U  /* [31:0]  Ch2 NCO Phase Increment        */
#define SDR_REG_CIC_RATE            0x08U  /* [15:0]  CIC Decimation Rate (4..2048)  */
#define SDR_REG_PKT_CTRL            0x0CU  /* [16]    sw_enable, [15:0] pkt_len      */

#define SDR_PKT_CTRL_ENABLE_MASK    (1U << 16)
#define SDR_PKT_CTRL_LEN_MASK       0x0000FFFFU

/* ========================================================================= */
/* Spectrum Capture Mode Selection (Options 1, 2, and 3)                     */
/* ========================================================================= */
typedef enum {
    CAP_MODE_OPT1_SNAPSHOT  = 1, /* One-shot DDR3 snapshot: Dual-Ch, 128 bins (P=1)      */
    CAP_MODE_OPT2_PERIODIC  = 2, /* Periodic K-on / M-off: Dual-Ch, 128 bins (P=1)       */
    CAP_MODE_OPT3_DUAL64    = 3, /* Continuous: Dual-Ch, 64 bins (P=2, 832 Mbps UDP)     */
    CAP_MODE_OPT3_SINGLE128 = 4  /* Continuous: Single-Ch, 128 bins (P=2, 832 Mbps UDP)  */
} capture_mode_t;

/* Select active runtime mode here (no Vivado/DMA changes needed) */
#define ACTIVE_CAPTURE_MODE         CAP_MODE_OPT3_SINGLE128 // CAP_MODE_OPT3_DUAL64

/* Option 1: Deep DDR3 Snapshot (must be <= NUM_BDS - 1; 200 frames = 1.0 ms) */
#define OPT1_SNAPSHOT_FRAMES        16000U  /* 80.0 ms continuous @ 204.8 MB/s = 16.38 MB */

/* Option 2: Periodic K-Frame Burst / M-Frame Skip (40% duty cycle -> ~666 Mbps UDP) */
#define OPT2_BURST_FRAMES           2048U   /* 10.24 ms active  */
#define OPT2_SKIP_FRAMES            3072U   /* 15.36 ms skipped */

/* Option 3A: Continuous 64-Bin Dual-Channel (start_bin=96 -> bins 96..127 & 0..31) */
#define OPT3_DUAL64_START_BIN       96U

/* Option 3B: Continuous 128-Bin Single-Channel (SPEC_CAP_CH_1_ONLY or SPEC_CAP_CH_2_ONLY) */
#define OPT3_SINGLE_CHANNEL         SPEC_CAP_CH_1_ONLY

/* ========================================================================= */
/* NCO / DDS & CIC Decimation Default Configuration                          */
/* ========================================================================= */
#define SAMPLING_FREQ_HZ            122880000.0
#define ACCUMULATOR_BITS            32
#define NCO_CH1_FREQ                24980000.0
#define NCO_CH2_FREQ                24980000.0
#define SDR_DEFAULT_CIC_RATE        4U // DON'T CHANGE THIS!!!

/* ========================================================================= */
/* Packet Header & Universal 1,024-Byte DMA Framing (64-bit AXI4-Stream)     */
/* ========================================================================= */
#define PACKET_ID_SZ                4U
#define SYNC_WORD_SZ                4U
#define TIMESTAMP_SZ                8U

#define PACKET_ID_OFFSET            0U
#define SYNC_WORD_OFFSET            (PACKET_ID_OFFSET + PACKET_ID_SZ)   /* 4  */
#define TIMESTAMP_OFFSET            (SYNC_WORD_OFFSET + SYNC_WORD_SZ)   /* 8  */
#define DATA_OFFSET                 (TIMESTAMP_OFFSET + TIMESTAMP_SZ)   /* 16 */

// /*
//  * Universal 1,024-byte DMA Packet across all 3 capture modes:
//  *   - Options 1 & 2 (Dual-Ch, 128 bins, P=1): 128 beats * 8 B = 1,024 B
//  *   - Option 3A     (Dual-Ch,  64 bins, P=2): 128 beats * 8 B = 1,024 B
//  *   - Option 3B     (1-Ch,    128 bins, P=2): 128 beats * 8 B = 1,024 B
//  */
// #define DATAWIDTH                   64U
// #define BYTES_PER_BEAT              (DATAWIDTH / 8U)                    /* 8 bytes/beat    */
// #define NUM_DATABEATS               128U                                /* 128 beats/pkt   */
// #define DMA_PKT_LEN                 (NUM_DATABEATS * BYTES_PER_BEAT)    /* 1,024 bytes     */
// #define NUM_FRAMES_PER_PKT          2U                                  /* Legacy sdr_ctrl */

// /* Total UDP datagram = 16-byte header + 1,024-byte complex I/Q payload = 1,040 bytes */
// #define UDP_SEND_BUFSIZE            (DATA_OFFSET + DMA_PKT_LEN)

#define DATAWIDTH                   64U
#define BYTES_PER_BEAT              (DATAWIDTH / 8U)                    /* 8 bytes/beat */


/* 60 bins centered on DC: 98..127 and 0..29 (12.0 MHz) */
#define OPT3A_START_BIN             98U    
#define OPT3A_NUM_BINS              60U
#define OPT3A_PKT_FRAMES            3U

/* 120 passband bins (skips Nyquist skirt bins 60..67), P=3 -> 180 beats = 1,440 B */
#define OPT3B_START_BIN         68U
#define OPT3B_NUM_BINS          120U
#define OPT3B_PKT_FRAMES        3U

#if (ACTIVE_CAPTURE_MODE == CAP_MODE_OPT3_SINGLE128) || (ACTIVE_CAPTURE_MODE == CAP_MODE_OPT3_DUAL64)
    #define NUM_DATABEATS           180U   /* 1,440 B payload -> 1,456 B UDP */
#else
    #define NUM_DATABEATS           128U   /* Options 1 & 2: 1,024 B payload */
#endif

#define DMA_PKT_LEN                 (NUM_DATABEATS * BYTES_PER_BEAT)
#define NUM_FRAMES_PER_PKT          2U
#define UDP_SEND_BUFSIZE            (DATA_OFFSET + DMA_PKT_LEN)


#define SYNC_WORD                   0xDEADBEEFU
#define SWAP_PAYLOAD_ENDIANNESS     0
#define MAX_SEND_RETRY              200U
#define NUM_OF_PARALLEL_CLIENTS     1U
#define ERROR_SLEEP                 2U

/* Keep 0 for guaranteed L1/L2 cache coherency across all modes */
#define ENABLE_TURBO                1

/* Function Prototypes for SDR Hardware Control */
uint32_t calculate_dds_pinc(double target_rf_freq_hz);
void set_nco_frequency(u32 reg_offset, double target_freq_hz);
void set_cic_decimation(u16 decimation_rate);
void sdr_stream_enable(u8_t enable);

#ifdef __cplusplus
}
#endif

#endif /* __UDP_PERF_CLIENT_H_ */