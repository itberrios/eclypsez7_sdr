/*
 * Copyright (C) 2017 - 2019 Xilinx, Inc.
 * All rights reserved.
 * SPDX-License-Identifier: MIT
 */

#include "udp_perf_client.h"

#include "xil_exception.h"
#include "xil_cache.h"
#include "xpseudo_asm.h"
#include "xscugic.h"
#include "xaxidma.h"
#include "xaxidma_bdring.h"
#include "FreeRTOS.h"
#include "task.h"
#include "semphr.h"

extern struct netif server_netif;
static XScuGic xInterruptController;

static struct perf_stats client;
static char send_buf[UDP_SEND_BUFSIZE] __attribute__((aligned(32)));
static struct sockaddr_in addr;
static int sock[NUM_OF_PARALLEL_CLIENTS];

#define FINISH                  1
#define REPORT_INTERVAL_TIME    (INTERIM_REPORT_INTERVAL * 1000)
#define END_TIME                (UDP_TIME_INTERVAL * 1000)

/* Convert relative Fabric SPI ID to Absolute GIC Vector ID (+32) */
#define AXI_DMA_GIC_VECTOR_ID   (XPAR_FABRIC_AXI_DMA_0_INTR + 32U)

/*
 * Unified Scatter-Gather (SG) DMA Ring Configuration
 * ----------------------------------------------------------------------------
 * PKT_ALLOC_BYTES = 1088 B (exact multiple of 32-byte Cortex-A9 cache line):
 *   - Words [4..7]   (bytes   16..31,  Cache Line 0)     : 16-byte UDP header
 *   - Words [8..263] (bytes   32..1055, Cache Lines 1..32): 1,024-byte DMA payload
 *   - Words [264..271] (bytes 1056..1087, Cache Line 33) : alignment pad
 *
 * NUM_BDS = 16384 (~18.88 MB total in DDR3) supports Option 1 snapshots up to
 * 16,383 frames (~81.9 ms continuous full-band) without changing DMA setup.
 */
#define PKT_ALLOC_BYTES         1536U // 1088U
#define NUM_BDS                 16384U
#define BD_ALIGNMENT            XAXIDMA_BD_MINIMUM_ALIGNMENT
#define DMA_COALESCE_COUNT      128U // 16U
#define DMA_COALESCE_TIMER      128U // 16U
#define OPT1_DRAIN_BATCH        64

#if (ACTIVE_CAPTURE_MODE == CAP_MODE_OPT1_SNAPSHOT) && (OPT1_SNAPSHOT_FRAMES >= NUM_BDS)
    #error "OPT1_SNAPSHOT_FRAMES must be strictly less than NUM_BDS to prevent SG ring wrap!"
#endif

/* Peripherals & RTOS Handles */
static XAxiDma dma;
static XAxiDma_BdRing *RxRingPtr = NULL;
static SemaphoreHandle_t xDmaDoneSemaphore = NULL;
static volatile u32 dma_error_flag = 0;

/* BD Ring Space and Aligned Data Buffers in DDR3 memory */
static u8 bd_space[XAxiDma_BdRingMemCalc(BD_ALIGNMENT, NUM_BDS)] __attribute__((aligned(64)));
static u32_t rx_buffer_pool[NUM_BDS][PKT_ALLOC_BYTES / sizeof(u32_t)] __attribute__((aligned(32)));

/* Session state for transfer_data() */
static int capture_armed = 0;
static u32 opt1_pkts_sent = 0;
static u32 opt1_pkts_target = 0;

/* ========================================================================= */
/* SDR Control Register Driver Functions (sdr_ctrl_regs @ 0x40000000)        */
/* ========================================================================= */

uint32_t calculate_dds_pinc(double target_rf_freq_hz)
{
    double nyquist_zone_width = SAMPLING_FREQ_HZ / 2.0;
    int zone = (int)(target_rf_freq_hz / nyquist_zone_width) + 1;

    double f_alias;
    if (zone % 2 == 0) {
        f_alias = (zone * nyquist_zone_width) - target_rf_freq_hz;
    } else {
        f_alias = target_rf_freq_hz - ((zone - 1) * nyquist_zone_width);
    }

    double pinc_double = (f_alias / SAMPLING_FREQ_HZ) * pow(2.0, ACCUMULATOR_BITS);
    uint32_t pinc = (uint32_t)round(pinc_double);

    u32 rf_mhz_int    = (u32)(target_rf_freq_hz / 1e6);
    u32 rf_mhz_frac   = (u32)(fmod(target_rf_freq_hz, 1e6) / 1e4);
    u32 alias_mhz_int = (u32)(f_alias / 1e6);
    u32 alias_mhz_frc = (u32)(fmod(f_alias, 1e6) / 1e4);

    xil_printf("[DDS Setup] Target RF: %u.%02u MHz | Zone: %d | Alias: %u.%02u MHz | PINC: 0x%08X\r\n",
               rf_mhz_int, rf_mhz_frac, zone, alias_mhz_int, alias_mhz_frc, pinc);

    return pinc;
}

void set_nco_frequency(u32 reg_offset, double target_freq_hz)
{
    uint32_t pinc = calculate_dds_pinc(target_freq_hz);
    Xil_Out32(SDR_CTRL_BASEADDR + reg_offset, pinc);

    u32 ch_num  = (reg_offset == SDR_REG_DDS1_PINC) ? 1U : 2U;
    u32 mhz_int = (u32)(target_freq_hz / 1e6);
    u32 mhz_frc = (u32)(fmod(target_freq_hz, 1e6) / 1e4);

    xil_printf("[CH%u NCO] Reg 0x%02X <= PINC 0x%08X (%u.%02u MHz)\r\n",
               ch_num, reg_offset, pinc, mhz_int, mhz_frc);
}

void set_cic_decimation(u16 decimation_rate)
{
    if (decimation_rate < 4U) {
        decimation_rate = 4U;
    } else if (decimation_rate > 2048U) {
        decimation_rate = 2048U;
    }

    Xil_Out32(SDR_CTRL_BASEADDR + SDR_REG_CIC_RATE, (u32)decimation_rate);

    u32 fs_out_khz = (u32)((122880.0 / (double)decimation_rate) * (5.0 / 6.0));
    xil_printf("[CIC Config] R_CIC = %u | Post-FIR Sample Rate = %u kSPS/ch\r\n",
               decimation_rate, fs_out_khz);
}

void sdr_stream_enable(u8_t enable)
{
    u32 reg_val = ((u32)NUM_FRAMES_PER_PKT & SDR_PKT_CTRL_LEN_MASK);
    if (enable) {
        reg_val |= SDR_PKT_CTRL_ENABLE_MASK;
    }
    Xil_Out32(SDR_CTRL_BASEADDR + SDR_REG_PKT_CTRL, reg_val);
}

/* ========================================================================= */
/* Scatter-Gather AXI DMA & Interrupt Setup (Identical Across All Modes)     */
/* ========================================================================= */

static int RxSetup(XAxiDma *AxiDmaInstPtr)
{
    int status;
    XAxiDma_Config *config;
    XAxiDma_Bd BdTemplate;
    XAxiDma_Bd *BdPtr = NULL;
    XAxiDma_Bd *BdCurPtr = NULL;

    config = XAxiDma_LookupConfig(DMA_BASEADDR);
    if (!config) {
        xil_printf("[SG DMA] LookupConfig failed for BaseAddr: 0x%08X\r\n", DMA_BASEADDR);
        return XST_FAILURE;
    }

    status = XAxiDma_CfgInitialize(AxiDmaInstPtr, config);
    if (status != XST_SUCCESS) {
        return XST_FAILURE;
    }

    if (!XAxiDma_HasSg(AxiDmaInstPtr)) {
        xil_printf("[SG DMA] Error: DMA is not configured for Scatter-Gather mode!\r\n");
        return XST_FAILURE;
    }

    RxRingPtr = XAxiDma_GetRxRing(AxiDmaInstPtr);
    XAxiDma_BdRingIntDisable(RxRingPtr, XAXIDMA_IRQ_ALL_MASK);
    XAxiDma_BdRingSetCoalesce(RxRingPtr, DMA_COALESCE_COUNT, DMA_COALESCE_TIMER);

    status = XAxiDma_BdRingCreate(RxRingPtr,
                                  (UINTPTR)bd_space,
                                  (UINTPTR)bd_space,
                                  BD_ALIGNMENT,
                                  NUM_BDS);
    if (status != XST_SUCCESS) {
        xil_printf("[SG DMA] BdRingCreate failed: %d\r\n", status);
        return XST_FAILURE;
    }

    XAxiDma_BdClear(&BdTemplate);
    status = XAxiDma_BdRingClone(RxRingPtr, &BdTemplate);
    if (status != XST_SUCCESS) {
        return XST_FAILURE;
    }

    status = XAxiDma_BdRingAlloc(RxRingPtr, NUM_BDS, &BdPtr);
    if (status != XST_SUCCESS) {
        return XST_FAILURE;
    }

    BdCurPtr = BdPtr;
    for (u32 i = 0; i < NUM_BDS; i++) {
        UINTPTR payload_dma_addr = (UINTPTR)&rx_buffer_pool[i][8];

        status = XAxiDma_BdSetBufAddr(BdCurPtr, payload_dma_addr);
        if (status != XST_SUCCESS) return XST_FAILURE;

        status = XAxiDma_BdSetLength(BdCurPtr, DMA_PKT_LEN, RxRingPtr->MaxTransferLen);
        if (status != XST_SUCCESS) return XST_FAILURE;

        XAxiDma_BdSetCtrl(BdCurPtr, 0);
        XAxiDma_BdSetId(BdCurPtr, i);

        BdCurPtr = (XAxiDma_Bd *)XAxiDma_BdRingNext(RxRingPtr, BdCurPtr);
    }

    /* Single bulk flush over entire pool (much faster than NUM_BDS individual calls) */
    Xil_DCacheFlushRange((UINTPTR)rx_buffer_pool, sizeof(rx_buffer_pool));

    status = XAxiDma_BdRingToHw(RxRingPtr, NUM_BDS, BdPtr);
    if (status != XST_SUCCESS) {
        return XST_FAILURE;
    }

    XAxiDma_BdRingIntEnable(RxRingPtr, XAXIDMA_IRQ_IOC_MASK | XAXIDMA_IRQ_ERROR_MASK);

    status = XAxiDma_BdRingStart(RxRingPtr);
    if (status != XST_SUCCESS) {
        xil_printf("[SG DMA] BdRingStart failed!\r\n");
        return XST_FAILURE;
    }

    dma_error_flag = 0;
    xil_printf("[SG DMA] %u-BD Zero-Copy Ring started (%u B/BD, %u MB pool)\r\n",
               NUM_BDS, DMA_PKT_LEN, (u32)(sizeof(rx_buffer_pool) / (1024U * 1024U)));
    return XST_SUCCESS;
}

static void RxSgIntrHandler(void *Callback)
{
    XAxiDma_BdRing *ring_ptr = (XAxiDma_BdRing *)Callback;
    BaseType_t xHigherPriorityTaskWoken = pdFALSE;

    u32 IrqStatus = XAxiDma_BdRingGetIrq(ring_ptr);
    XAxiDma_BdRingAckIrq(ring_ptr, IrqStatus);

    if (!(IrqStatus & XAXIDMA_IRQ_ALL_MASK)) {
        return;
    }

    if (IrqStatus & XAXIDMA_IRQ_ERROR_MASK) {
        dma_error_flag = 1;
    }

    xSemaphoreGiveFromISR(xDmaDoneSemaphore, &xHigherPriorityTaskWoken);
    portYIELD_FROM_ISR(xHigherPriorityTaskWoken);
}

int SetupFreeRTOSDmaInterrupts(void)
{
    int Status;

    if (xDmaDoneSemaphore == NULL) {
        xDmaDoneSemaphore = xSemaphoreCreateBinary();
        if (xDmaDoneSemaphore == NULL) {
            return XST_FAILURE;
        }
    }

    XScuGic_Config *IntcConfig = XScuGic_LookupConfig(XPAR_SCUGIC_SINGLE_DEVICE_ID);
    if (IntcConfig == NULL) {
        return XST_FAILURE;
    }

    xInterruptController.Config = IntcConfig;
    xInterruptController.IsReady = XIL_COMPONENT_IS_READY;

    XScuGic_SetPriorityTriggerType(&xInterruptController, AXI_DMA_GIC_VECTOR_ID, 0xA0, 0x1);

    Status = XScuGic_Connect(&xInterruptController,
                             AXI_DMA_GIC_VECTOR_ID,
                             (Xil_InterruptHandler)RxSgIntrHandler,
                             (void *)RxRingPtr);
    if (Status != XST_SUCCESS) {
        return Status;
    }

    XScuGic_Enable(&xInterruptController, AXI_DMA_GIC_VECTOR_ID);

    xil_printf("[INTR SUCCESS] SG DMA Vector %u attached cleanly!\r\n", AXI_DMA_GIC_VECTOR_ID);
    return XST_SUCCESS;
}

/* ========================================================================= */
/* Telemetry Reporting & UDP Socket Transmission                             */
/* ========================================================================= */

void print_app_header(void)
{
    xil_printf("UDP client connecting to %s on port %d\r\n",
               UDP_SERVER_IP_ADDRESS, UDP_CONN_PORT);
    xil_printf("On Host: Run $iperf -s -i %d -u\r\n\r\n",
               INTERIM_REPORT_INTERVAL);
}

static void print_udp_conn_stats(void)
{
    xil_printf("[%3d] local %s port %d connected with ",
               client.client_id, inet_ntoa(server_netif.ip_addr),
               UDP_CONN_PORT);
    xil_printf("%s port %d\r\n", UDP_SERVER_IP_ADDRESS, UDP_CONN_PORT);
    xil_printf("[ ID] Interval\t\tTransfer   Bandwidth\n\r");
}

static void stats_buffer(char *outString, double data, enum measure_t type)
{
    int conv = KCONV_UNIT;
    const char *format;
    double unit = (type == SPEED) ? 1000.0 : 1024.0;

    while (data >= unit && conv <= KCONV_GIGA) {
        data /= unit;
        conv++;
    }

    if (data < 9.995) {
        format = "%4.2f %c";
    } else if (data < 99.95) {
        format = "%4.1f %c";
    } else {
        format = "%4.0f %c";
    }
    sprintf(outString, format, data, kLabel[conv]);
}

static void udp_conn_report(u64_t diff, enum report_type report_type)
{
    u64_t total_len;
    double duration, bandwidth = 0;
    char data[16], perf[16], time[64];

    if (report_type == INTER_REPORT) {
        total_len = client.i_report.total_bytes;
    } else {
        client.i_report.last_report_time = 0;
        total_len = client.total_bytes;
    }

    duration = diff / 1000.0;
    if (duration) {
        bandwidth = (total_len / duration) * 8.0;
    }

    stats_buffer(data, total_len, BYTES);
    stats_buffer(perf, bandwidth, SPEED);

    sprintf(time, "%4.1f-%4.1f sec",
            (double)client.i_report.last_report_time,
            (double)(client.i_report.last_report_time + duration));
    xil_printf("[%3d] %s  %sBytes  %sbits/sec\n\r",
               client.client_id, time, data, perf);

    if (report_type == INTER_REPORT) {
        client.i_report.last_report_time += duration;
    } else {
        xil_printf("[%3d] sent %llu datagrams\n\r",
                   client.client_id, client.cnt_datagrams);
    }
}

static void reset_stats(void)
{
    client.client_id++;
    print_udp_conn_stats();

    client.start_time = sys_now();
    client.total_bytes = 0;
    client.cnt_datagrams = 0;

    client.i_report.start_time = 0;
    client.i_report.total_bytes = 0;
    client.i_report.last_report_time = 0;
}

static int udp_packet_send_buf(u32_t *pkt_buf, u8_t finished)
{
    static int packet_id = 0;
    int count;
    socklen_t len = sizeof(addr);

    if (finished == FINISH) {
        packet_id = -1;
    }
    pkt_buf[0] = htonl((u32_t)packet_id);
    packet_id++;

    for (u32 i = 0; i < NUM_OF_PARALLEL_CLIENTS; i++) {
        u32 retries = MAX_SEND_RETRY;
        while (retries) {
#if LWIP_UDP_OPT_BLOCK_TX_TILL_COMPLETE
            count = lwip_sendto_blocking(sock[i], (char *)pkt_buf, UDP_SEND_BUFSIZE, 0,
                                         (struct sockaddr *)&addr, len);
#else
            count = lwip_sendto(sock[i], (char *)pkt_buf, UDP_SEND_BUFSIZE, 0,
                                (struct sockaddr *)&addr, len);
#endif
            if (count <= 0) {
                retries--;
                usleep(ERROR_SLEEP);
            } else {
                client.total_bytes += count;
                client.cnt_datagrams++;
                client.i_report.total_bytes += count;
                break;
            }
        }

        if (!retries) {
            u64_t now = sys_now();
            u64_t diff_ms = now - client.start_time;
            xil_printf("Too many udp_send() retries, Terminating application\n\r");
            udp_conn_report(diff_ms, UDP_DONE_CLIENT);
            xil_printf("UDP test failed\n\r");
            return -1;
        }
    }
    return 0;
}

/* ========================================================================= */
/* Unified Capture Mode Arming & Shared BD Drain/Recycle Helpers             */
/* ========================================================================= */

/**
 * @brief Drains up to max_bds completed BDs from the SG ring, transmits them
 *        over UDP (if send_udp == 1), and recycles them immediately back to HW.
 *
 * @return >= 0: number of BDs processed; -1: UDP transmit failure.
 */
static int drain_and_recycle_bds(int max_bds, u8_t send_udp)
{
    XAxiDma_Bd *bd_first_ptr = NULL;
    int processed_bds = XAxiDma_BdRingFromHw(RxRingPtr, max_bds, &bd_first_ptr);
    if (processed_bds <= 0) {
        return 0;
    }

    XTime t_batch;
    XTime_GetTime(&t_batch);
    u32_t ts_hi = htonl((u32_t)(t_batch >> 32));
    u32_t ts_lo = htonl((u32_t)(t_batch & 0xFFFFFFFFU));
    u32_t sync  = htonl(SYNC_WORD);

    XAxiDma_Bd *bd_cur = bd_first_ptr;
    int tx_err = 0;

    for (int b = 0; b < processed_bds; b++) {
        u32 buf_idx = (u32)XAxiDma_BdGetId(bd_cur);
        u32_t *active_buf = rx_buffer_pool[buf_idx];

        /* Clear BD status while bd_cur is already in register */
        XAxiDma_BdWrite(bd_cur, XAXIDMA_BD_STS_OFFSET, 0);

        if (send_udp && !tx_err) {
#if !ENABLE_TURBO
            Xil_DCacheInvalidateRange((UINTPTR)&active_buf[8], DMA_PKT_LEN);
#endif
            u32_t *udp_pkt_ptr = &active_buf[4];
            udp_pkt_ptr[1] = sync;
            udp_pkt_ptr[2] = ts_hi;
            udp_pkt_ptr[3] = ts_lo;

            if (udp_packet_send_buf(udp_pkt_ptr, !FINISH) < 0) {
                tx_err = 1;
            }
        }

        bd_cur = (XAxiDma_Bd *)XAxiDma_BdRingNext(RxRingPtr, bd_cur);
    }

    /* Recycle every descriptor back to hardware so the SG ring stays permanently armed */
    int status = XAxiDma_BdRingFree(RxRingPtr, processed_bds, bd_first_ptr);
    if (status == XST_SUCCESS) {
        XAxiDma_Bd *bd_realloc_ptr = NULL;
        status = XAxiDma_BdRingAlloc(RxRingPtr, processed_bds, &bd_realloc_ptr);
        if (status == XST_SUCCESS) {
            XAxiDma_BdRingToHw(RxRingPtr, processed_bds, bd_realloc_ptr);
        }
    }

    return tx_err ? -1 : processed_bds;
}


static void dump_dma_and_cap_debug(void)
{
    u32 dmacr    = Xil_In32(DMA_BASEADDR + 0x30U);
    u32 dmasr    = Xil_In32(DMA_BASEADDR + 0x34U);
    u32 curdesc  = Xil_In32(DMA_BASEADDR + 0x38U);
    u32 taildesc = Xil_In32(DMA_BASEADDR + 0x40U);

    /* Inspect BD[0] directly in DDR3 */
    Xil_DCacheInvalidateRange((UINTPTR)bd_space, 64U);
    u32 bd0_sts  = Xil_In32((UINTPTR)bd_space + XAXIDMA_BD_STS_OFFSET);
    u32 bd0_ctrl = Xil_In32((UINTPTR)bd_space + XAXIDMA_BD_CTRL_LEN_OFFSET);

    u32 cap_ctrl = Xil_In32(SPEC_CAP_BASEADDR + SPEC_CAP_REG_CTRL);
    u32 cap_m0   = Xil_In32(SPEC_CAP_BASEADDR + SPEC_CAP_REG_BIN_MASK_0);
    u32 cap_m3   = Xil_In32(SPEC_CAP_BASEADDR + SPEC_CAP_REG_BIN_MASK_3);
    u32 cap_pkt  = Xil_In32(SPEC_CAP_BASEADDR + SPEC_CAP_REG_PKT_FRAMES);
    u32 cap_sts  = Xil_In32(SPEC_CAP_BASEADDR + SPEC_CAP_REG_STATUS);

    u32 bd_idx = (curdesc >= (u32)(UINTPTR)bd_space)
                 ? ((curdesc - (u32)(UINTPTR)bd_space) / BD_ALIGNMENT) : 0xFFFFFFFFU;

    xil_printf("[DBG DMA] DMACR=0x%08X DMASR=0x%08X | CUR=0x%08X (idx=%u) TAIL=0x%08X\r\n",
               dmacr, dmasr, curdesc, bd_idx, taildesc);
    xil_printf("[DBG BD0] CTRL=0x%08X STS=0x%08X (CMPLT=%u SOF=%u EOF=%u LEN=%u B)\r\n",
               bd0_ctrl, bd0_sts,
               (bd0_sts >> 31) & 1U, (bd0_sts >> 27) & 1U, (bd0_sts >> 26) & 1U,
               bd0_sts & 0x03FFFFFFU);
    xil_printf("[DBG CAP] CTRL=0x%08X M0=0x%08X M3=0x%08X PKT=%u STS=0x%08X (frames=%u)\r\n",
               cap_ctrl, cap_m0, cap_m3, cap_pkt, cap_sts, (cap_sts >> 8) & 0x00FFFFFFU);
}


/**
 * @brief Arms axis_spectrum_capture_axi for Options 1, 2, 3A, or 3B without
 *        reconfiguring or resetting the AXI DMA SG ring.
 */
static int arm_capture_mode(capture_mode_t mode)
{
    /* Discard any stale semaphore token before arming */
    xSemaphoreTake(xDmaDoneSemaphore, 0);

    switch (mode) {
        case CAP_MODE_OPT1_SNAPSHOT: {
            opt1_pkts_sent   = 0;
            opt1_pkts_target = OPT1_SNAPSHOT_FRAMES;

            xil_printf("[CAP OPT1] Starting %u-frame (%u ms) Dual-Ch 128-bin DDR3 snapshot...\r\n",
                       opt1_pkts_target, opt1_pkts_target / 200U);

            /* Silence IOC IRQs during the 204.8 MB/s burst; keep ERROR IRQ active */
            XAxiDma_BdRingIntDisable(RxRingPtr, XAXIDMA_IRQ_IOC_MASK);

            spec_cap_start_option1_snapshot(SPEC_CAP_BASEADDR, opt1_pkts_target, 1U);

            // u32 timeout_ms = 5000U;
            // while (!spec_cap_is_done(SPEC_CAP_BASEADDR)) {
            //     if (dma_error_flag) {
            //         xil_printf("[CAP OPT1] DMA error during snapshot!\r\n");
            //         spec_cap_stop(SPEC_CAP_BASEADDR);
            //         return XST_FAILURE;
            //     }
            //     if (timeout_ms == 0U) {
            //         xil_printf("[CAP OPT1] Timeout! status=0x%08X frames=%u\r\n",
            //                    (u32)spec_cap_status(SPEC_CAP_BASEADDR),
            //                    (u32)spec_cap_frames_captured(SPEC_CAP_BASEADDR));
            //         spec_cap_stop(SPEC_CAP_BASEADDR);
            //         return XST_FAILURE;
            //     }
            //     vTaskDelay(pdMS_TO_TICKS(1));
            //     timeout_ms--;
            // }

            u64_t t0_ms = sys_now();
            while (!spec_cap_is_done(SPEC_CAP_BASEADDR)) {
                if (dma_error_flag) {
                    xil_printf("[CAP OPT1] DMA error during snapshot!\r\n");
                    dump_dma_and_cap_debug();
                    spec_cap_stop(SPEC_CAP_BASEADDR);
                    return XST_FAILURE;
                }
                if ((sys_now() - t0_ms) >= 5000U) {
                    xil_printf("[CAP OPT1] Timeout! status=0x%08X frames=%u\r\n",
                            (u32)spec_cap_status(SPEC_CAP_BASEADDR),
                            (u32)spec_cap_frames_captured(SPEC_CAP_BASEADDR));
                    dump_dma_and_cap_debug();
                    spec_cap_stop(SPEC_CAP_BASEADDR);
                    return XST_FAILURE;
                }
                vTaskDelay(1);
            }
            dump_dma_and_cap_debug();



            u32 captured = spec_cap_frames_captured(SPEC_CAP_BASEADDR);
            int dropped  = spec_cap_has_drop(SPEC_CAP_BASEADDR);

            /* Return PL controller from S_DONE -> S_IDLE while DDR3 holds all K BDs */
            spec_cap_stop(SPEC_CAP_BASEADDR);

            xil_printf("[CAP OPT1] Captured %u frames to DDR3 (drop=%d). Draining over UDP...\r\n",
                       captured, dropped);

            /* Reset UDP timer so reported rate reflects Ethernet drain speed */
            client.start_time = sys_now();
            client.i_report.start_time = client.start_time;
            break;
        }

        case CAP_MODE_OPT2_PERIODIC:
            xil_printf("[CAP OPT2] Periodic Dual-Ch 128-bin: K=%u active, M=%u skip (1024 B/pkt)\r\n",
                       OPT2_BURST_FRAMES, OPT2_SKIP_FRAMES);
            XAxiDma_BdRingIntEnable(RxRingPtr, XAXIDMA_IRQ_IOC_MASK | XAXIDMA_IRQ_ERROR_MASK);
            spec_cap_start_option2_periodic(SPEC_CAP_BASEADDR,
                                            OPT2_BURST_FRAMES,
                                            OPT2_SKIP_FRAMES,
                                            1U);
            break;

        case CAP_MODE_OPT3_DUAL64:
            // xil_printf("[CAP OPT3A] Continuous Dual-Ch 64-bin (start_bin=%u, P=2 -> 1024 B/pkt)\r\n",
            //            OPT3_DUAL64_START_BIN);
            // XAxiDma_BdRingIntEnable(RxRingPtr, XAXIDMA_IRQ_IOC_MASK | XAXIDMA_IRQ_ERROR_MASK);
            // spec_cap_start_option3_dual64(SPEC_CAP_BASEADDR, OPT3_DUAL64_START_BIN, 2U);
            // break;

            xil_printf("[CAP OPT3A] Continuous Dual-Ch %u-bin (start=%u, P=%u -> %u B/pkt)\r\n",
                    OPT3A_NUM_BINS, OPT3A_START_BIN, OPT3A_PKT_FRAMES, DMA_PKT_LEN);
            XAxiDma_BdRingIntEnable(RxRingPtr, XAXIDMA_IRQ_IOC_MASK | XAXIDMA_IRQ_ERROR_MASK);
            spec_cap_start_option3_dual_window(SPEC_CAP_BASEADDR,
                                                OPT3A_START_BIN,
                                                OPT3A_NUM_BINS,
                                                OPT3A_PKT_FRAMES);

            break;

        // case CAP_MODE_OPT3_SINGLE128: 
        //     xil_printf("[CAP OPT3B] Continuous Single-Ch%u 128-bin (P=2 -> 1024 B/pkt)\r\n",
        //     OPT3_SINGLE_CHANNEL);
        //     XAxiDma_BdRingIntEnable(RxRingPtr, XAXIDMA_IRQ_IOC_MASK | XAXIDMA_IRQ_ERROR_MASK);
        //     spec_cap_start_option3_single128(SPEC_CAP_BASEADDR, OPT3_SINGLE_CHANNEL, 2U);
        //     // spec_cap_arm(base, 0U, ch_mode, all_bins, pkt_frames, 0U, 0U);
        //     break;
            
        case CAP_MODE_OPT3_SINGLE128:
            xil_printf("[CAP OPT3B] Continuous Single-Ch%u %u-bin (start=%u, P=%u -> %u B/pkt)\r\n",
                       OPT3_SINGLE_CHANNEL, OPT3B_NUM_BINS, OPT3B_START_BIN,
                       OPT3B_PKT_FRAMES, DMA_PKT_LEN);
            XAxiDma_BdRingIntEnable(RxRingPtr, XAXIDMA_IRQ_IOC_MASK | XAXIDMA_IRQ_ERROR_MASK);
            spec_cap_start_option3_single120(SPEC_CAP_BASEADDR,
                                             OPT3_SINGLE_CHANNEL,
                                             OPT3B_PKT_FRAMES);
            break;


        default:
            xil_printf("[CAP ERROR] Unknown capture mode: %d\r\n", (int)mode);
            return XST_FAILURE;
    }

    return XST_SUCCESS;
}

static void recover_dma_and_rearm(void)
{
    spec_cap_stop(SPEC_CAP_BASEADDR);
    XAxiDma_Reset(&dma);
    while (!XAxiDma_ResetIsDone(&dma));
    RxSetup(&dma);
    arm_capture_mode(ACTIVE_CAPTURE_MODE);
}


/* ========================================================================= */
/* Main Transfer Loop (Unified Across Options 1, 2, and 3)                   */
/* ========================================================================= */

int transfer_data(void)
{
    /* 1. Arm PL spectrum capture controller once at session start */
    if (!capture_armed) {
        if (arm_capture_mode(ACTIVE_CAPTURE_MODE) != XST_SUCCESS) {
            return FINISH;
        }
        capture_armed = 1;
    }

    /* 2. Periodic bandwidth reporting (all modes) */
    if (REPORT_INTERVAL_TIME) {
        u64_t now = sys_now();
        if (client.i_report.start_time) {
            u64_t diff_ms = now - client.i_report.start_time;
            if (diff_ms >= REPORT_INTERVAL_TIME) {
                udp_conn_report(diff_ms, INTER_REPORT);
                client.i_report.start_time = 0;
                client.i_report.total_bytes = 0;
            }
        } else {
            client.i_report.start_time = now;
        }
    }

    /* --------------------------------------------------------------------- */
    /* OPTION 1 PATH: Drain K captured BDs from DDR3 SG ring & recycle       */
    /* --------------------------------------------------------------------- */
    if (ACTIVE_CAPTURE_MODE == CAP_MODE_OPT1_SNAPSHOT) {
        int remaining = (int)(opt1_pkts_target - opt1_pkts_sent);
        int batch_req = (remaining < OPT1_DRAIN_BATCH) ? remaining : OPT1_DRAIN_BATCH;

        int n = drain_and_recycle_bds(batch_req, 1U);
        if (n < 0) {
            return FINISH;
        } else if (n == 0) {
            /* Brief wait if final beats are still flushing out of axis_data_fifo_0 */
            usleep(10);
            return 0;
        }

        opt1_pkts_sent += (u32)n;

        if (opt1_pkts_sent >= opt1_pkts_target) {
            u64_t diff_ms = sys_now() - client.start_time;

            /* Re-enable IOC IRQs so the SG ring is ready for any subsequent live run */
            XAxiDma_BdRingAckIrq(RxRingPtr, XAXIDMA_IRQ_ALL_MASK);
            XAxiDma_BdRingIntEnable(RxRingPtr, XAXIDMA_IRQ_IOC_MASK | XAXIDMA_IRQ_ERROR_MASK);

            udp_packet_send_buf((u32_t *)send_buf, FINISH);
            udp_conn_report(diff_ms, UDP_DONE_CLIENT);
            xil_printf("[CAP OPT1] Snapshot drain complete (%u packets).\r\n", opt1_pkts_sent);
            capture_armed = 0;
            return FINISH;
        }
        return 0;
    }

    /* --------------------------------------------------------------------- */
    /* OPTIONS 2 & 3 PATH: Live Interrupt-Driven SG Streaming                */
    /* --------------------------------------------------------------------- */
    if (END_TIME) {
        u64_t diff_ms = sys_now() - client.start_time;
        if (diff_ms >= END_TIME) {
            /* Clean packet-boundary PL stop, then flush any remaining in-flight BDs */
            spec_cap_stop(SPEC_CAP_BASEADDR);
            // vTaskDelay(pdMS_TO_TICKS(1)); // why is this bad?
            vTaskDelay(1);
            while (drain_and_recycle_bds(OPT1_DRAIN_BATCH, 0U) > 0) {
                /* recycle trailing BDs silently so ring stays aligned */
            }

            udp_packet_send_buf((u32_t *)send_buf, FINISH);
            udp_conn_report(diff_ms, UDP_DONE_CLIENT);
            xil_printf("UDP test passed Successfully (PL drop_sticky=%d)\r\n",
                       spec_cap_has_drop(SPEC_CAP_BASEADDR));
            capture_armed = 0;
            return FINISH;
        }
    }

    if (xSemaphoreTake(xDmaDoneSemaphore, pdMS_TO_TICKS(1000)) == pdTRUE) {
        if (dma_error_flag) {
            xil_printf("[SG DMA ERROR] Hardware error interrupt detected! Recovering...\r\n");
            dump_dma_and_cap_debug();
            recover_dma_and_rearm();
            return 0;
        }

        if (drain_and_recycle_bds(XAXIDMA_ALL_BDS, 1U) < 0) {
            spec_cap_stop(SPEC_CAP_BASEADDR);
            capture_armed = 0;
            return FINISH;
        }
    } else {
        xil_printf("[DMA TIMEOUT] PL status=0x%08X | Re-initializing SG DMA...\r\n",
                   (u32)spec_cap_status(SPEC_CAP_BASEADDR));
        dump_dma_and_cap_debug();
        recover_dma_and_rearm();
    }

    return 0;
}

/* ========================================================================= */
/* Application Entry Point                                                   */
/* ========================================================================= */

void start_application(void)
{
    err_t err;

    xil_printf("Application init (sdr_ctrl @ 0x%08X, spec_cap @ 0x%08X)\r\n",
               SDR_CTRL_BASEADDR, SPEC_CAP_BASEADDR);

    /* 1. Verify AXI4-Lite connectivity to axis_spectrum_cap_ctrl before touching DMA */
    uint32_t cap_id = spec_cap_read_id(SPEC_CAP_BASEADDR);
    xil_printf("[SPEC CAP] Core ID = 0x%08X (expected 0x%08X)\r\n",
              (u32)cap_id, (u32)SPEC_CAP_EXPECTED_ID);
    if (cap_id != SPEC_CAP_EXPECTED_ID) {
        xil_printf("[SPEC CAP] ERROR: Core ID mismatch! Check SmartConnect CDC / address map.\r\n");
        return;
    }

    /* 2. Ensure both controllers are stopped during configuration */
    spec_cap_stop(SPEC_CAP_BASEADDR);
    sdr_stream_enable(0U);

    /* 3. Program NCO tuning frequencies and CIC decimation rate */
    set_nco_frequency(SDR_REG_DDS1_PINC, NCO_CH1_FREQ);
    set_nco_frequency(SDR_REG_DDS2_PINC, NCO_CH2_FREQ);
    set_cic_decimation(SDR_DEFAULT_CIC_RATE);

    /* 4. Initialize AXI DMA S2MM Scatter-Gather Ring & Interrupts (once for all modes) */
    if (RxSetup(&dma) != XST_SUCCESS) {
        xil_printf("AXI DMA Failed to initialize\r\n");
        return;
    }

    if (SetupFreeRTOSDmaInterrupts() != XST_SUCCESS) {
        xil_printf("DMA Interrupts Failed to configure\r\n");
        return;
    }

    /*
     * 5. Start the Zmod SDR front end and wait 2 ms so CIC/FIR/PFB/XFFT flush
     *    startup zeros. axis_spectrum_cap_ctrl stays in S_IDLE (s_axis_tready=1),
     *    so zero data enters DMA until arm_capture_mode() latches on bin 0.
     */
    sdr_stream_enable(1U);
    // vTaskDelay(pdMS_TO_TICKS(2));
    usleep(2000);

    xil_printf("SDR Controller, Spectrum Capture Ctrl, SG DMA, and IRQs ready!\r\n");

    memset(&addr, 0, sizeof(struct sockaddr_in));
    addr.sin_family = AF_INET;
    addr.sin_port = htons(UDP_CONN_PORT);
    addr.sin_addr.s_addr = inet_addr(UDP_SERVER_IP_ADDRESS);

    for (u32 i = 0; i < NUM_OF_PARALLEL_CLIENTS; i++) {
        if ((sock[i] = socket(AF_INET, SOCK_DGRAM, 0)) < 0) {
            xil_printf("UDP client: Error creating Socket\r\n");
            return;
        }

        err = connect(sock[i], (struct sockaddr *)&addr, sizeof(addr));
        if (err != ERR_OK) {
            xil_printf("UDP client: Error on connect: %d\r\n", err);
            close(sock[i]);
            return;
        }
    }

    usleep(10);
    reset_stats();
    capture_armed = 0;

    while (!transfer_data());
}