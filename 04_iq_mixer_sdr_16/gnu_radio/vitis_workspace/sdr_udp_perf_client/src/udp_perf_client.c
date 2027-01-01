/*
 * Copyright (C) 2017 - 2019 Xilinx, Inc.
 * All rights reserved.
 * SPDX-License-Identifier: MIT
 */

#include "udp_perf_client.h"
#include "sdr_ctrl.h"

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
static int sock[NUM_OF_PARALLEL_CLIENTS];

#define FINISH                  1
#define REPORT_INTERVAL_TIME    (INTERIM_REPORT_INTERVAL * 1000)
#define END_TIME                (UDP_TIME_INTERVAL * 1000)

/* Convert relative Fabric SPI ID to Absolute GIC Vector ID (+32) */
#define AXI_DMA_GIC_VECTOR_ID   (XPAR_FABRIC_AXI_DMA_0_INTR + 32U)

/*
 * Scatter-Gather (SG) DMA Ring & Buffer Pool Configuration
 * ----------------------------------------------------------------------------
 * Why NUM_BDS is set to 512 (512 * 1,536 bytes = 768 KB total ring buffer):
 *
 * 1. Prevents Buffer Overflows During UART Prints & Network Bursts:
 *    At 828 Mbps (~72,000 packets/sec), 512 buffers provide ~7.1 ms of
 *    hardware storage in DDR3 RAM. This gives the FPGA plenty of room to keep
 *    writing incoming ADC samples without dropping data while the CPU is busy
 *    printing 5-second UART bandwidth reports (~4.8 ms) or handling lwIP bursts.
 *
 * 2. Enables "TURBO Mode" (Zero-Overhead Cache Refresh):
 *    The FPGA writes new ADC data directly into DDR3 RAM (via S_AXI_HP0),
 *    bypassing the CPU's internal caches (32 KB L1 and 512 KB L2). Normally,
 *    software must manually invalidate (clear) the cache before reading each
 *    packet so the CPU doesn't read old, cached data—but doing that 72,000
 *    times a second slows the CPU down by ~40 Mbps.
 *
 *    By sizing the buffer ring to 768 KB—which is larger than the entire
 *    512 KB L2 cache—simply cycling through all 512 buffers (plus normal
 *    lwIP and FreeRTOS memory activity) naturally pushes old packets out of
 *    the cache before the ring wraps around. When slot 0 is reused 512 packets
 *    later, the old cached copy is already gone, forcing the CPU to fetch the
 *    brand-new ADC samples straight from DDR3 RAM with zero software overhead!
 */
#define PKT_ALLOC_BYTES         1536U   // Buffer slot size (multiple of 32-byte Cortex-A9 cache line)
#define NUM_BDS                 512U    // 512 Buffer Descriptors (BDs) * 1536 B = 768 KB total ring
#define BD_ALIGNMENT            XAXIDMA_BD_MINIMUM_ALIGNMENT // 64-byte hardware alignment
#define DMA_COALESCE_COUNT      16U     // Fire 1 interrupt every 16 packets (~222 us)
#define DMA_COALESCE_TIMER      16U     // Fallback timeout if packet stream slows down

/* Peripherals & RTOS Handles */
static XAxiDma dma;
static XAxiDma_BdRing *RxRingPtr = NULL;
static SemaphoreHandle_t xDmaDoneSemaphore = NULL;
static volatile u32 dma_error_flag = 0;

/* BD Ring Space and Aligned Data Buffers in DDR3 memory */
static u8 bd_space[XAxiDma_BdRingMemCalc(BD_ALIGNMENT, NUM_BDS)] __attribute__((aligned(64)));
static u32_t rx_buffer_pool[NUM_BDS][PKT_ALLOC_BYTES / sizeof(u32_t)] __attribute__((aligned(32)));

/* ========================================================================= */
/* SDR Control Register Driver Functions (sdr_ctrl_regs)                     */
/* ========================================================================= */

/**
 * @brief Calculates the 32-bit Phase Increment (PINC) for the Xilinx DDS Compiler.
 *
 * Maps any target RF frequency (including undersampled signals in higher Nyquist
 * zones) into the 1st Nyquist zone (0 to Fs/2 = 61.44 MHz), accounting for
 * spectral inversion in even-numbered Nyquist zones. Then computes the 32-bit
 * unsigned phase step using:
 *     PINC = round((f_alias / Fs) * 2^32)
 *
 * @param  target_rf_freq_hz  Desired RF center frequency in Hz (e.g., 95500000.0).
 * @return uint32_t           32-bit PINC value formatted for S_AXIS_CONFIG.
 */
uint32_t calculate_dds_pinc(double target_rf_freq_hz)
{
    /* 1. Fold target frequency into the 1st Nyquist zone (0 to 61.44 MHz) */
    double nyquist_zone_width = SAMPLING_FREQ_HZ / 2.0;
    int zone = (int)(target_rf_freq_hz / nyquist_zone_width) + 1;

    double f_alias;
    if (zone % 2 == 0) {
        /* Even Nyquist zones (e.g., Zone 2: 61.44 - 122.88 MHz) fold inverted */
        f_alias = (zone * nyquist_zone_width) - target_rf_freq_hz;
    } else {
        /* Odd Nyquist zones fold non-inverted */
        f_alias = target_rf_freq_hz - ((zone - 1) * nyquist_zone_width);
    }

    /* 2. Compute 32-bit integer Phase Increment (PINC) */
    double pinc_double = (f_alias / SAMPLING_FREQ_HZ) * pow(2.0, ACCUMULATOR_BITS);
    uint32_t pinc = (uint32_t)round(pinc_double);

    /* Integer formatting for xil_printf (avoids float printf stack overhead) */
    u32 rf_mhz_int    = (u32)(target_rf_freq_hz / 1e6);
    u32 rf_mhz_frac   = (u32)(fmod(target_rf_freq_hz, 1e6) / 1e4);
    u32 alias_mhz_int = (u32)(f_alias / 1e6);
    u32 alias_mhz_frc = (u32)(fmod(f_alias, 1e6) / 1e4);

    xil_printf("[DDS Setup] Target RF: %u.%02u MHz | Zone: %d | Alias: %u.%02u MHz | PINC: 0x%08X\r\n",
               rf_mhz_int, rf_mhz_frac, zone, alias_mhz_int, alias_mhz_frc, pinc);

    return pinc;
}

/**
 * @brief Programs the NCO frequency for Channel 1 or Channel 2 via sdr_ctrl_regs.
 *
 * Writes the computed 32-bit PINC value to SDR_REG_DDS1_PINC (Offset 0x00) or
 * SDR_REG_DDS2_PINC (Offset 0x04). Inside sdr_ctrl_regs.v, this AXI4-Lite write
 * latches the PINC data and asserts m_axis_ddsX_tvalid for 1 clock cycle to
 * update the corresponding DDS Compiler IP over S_AXIS_CONFIG.
 *
 * @param  reg_offset      Register offset (SDR_REG_DDS1_PINC or SDR_REG_DDS2_PINC).
 * @param  target_freq_hz  Target RF tuning frequency in Hz.
 */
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

/**
 * @brief Configures the shared CIC decimation factor across all 4 CIC filters.
 *
 * Clamps the requested decimation ratio to the valid hardware range [4, 2048]
 * and writes it to SDR_REG_CIC_RATE (Offset 0x08). In hardware, sdr_ctrl_regs
 * drives a 16-bit S_AXIS_CONFIG transaction into the 4-way AXI4-Stream
 * Broadcaster, updating ch1_i_cic, ch1_q_cic, ch2_i_cic, and ch2_q_cic in
 * lockstep.
 *
 * @param  decimation_rate  Integer CIC decimation factor R_CIC (4 to 2048).
 */
void set_cic_decimation(u16 decimation_rate)
{
    if (decimation_rate < 4U) {
        decimation_rate = 4U;
    } else if (decimation_rate > 2048U) {
        decimation_rate = 2048U;
    }

    Xil_Out32(SDR_CTRL_BASEADDR + SDR_REG_CIC_RATE, (u32)decimation_rate);

    /* Output sample rate = (122.88 MSPS / R_CIC) * (5 / 6) */
    u32 fs_out_khz = (u32)((122880.0 / (double)decimation_rate) * (5.0 / 6.0));
    xil_printf("[CIC Config] R_CIC = %u | Post-FIR Sample Rate = %u kSPS/ch\r\n",
               decimation_rate, fs_out_khz);
}

/**
 * @brief Enables or disables the SDR acquisition stream and hardware packetizer.
 *
 * Controls SDR_REG_PKT_CTRL (Offset 0x0C) in sdr_ctrl_regs:
 *   - Bits [15:0]: cfg_packet_len (always preserved as NUM_FRAMES_PER_PKT = 89).
 *   - Bit  [16]  : sw_enable (hardware-ANDed with dma_s2mm_rstn in Verilog to
 *                  drive pkt_enable to both ZmodSDRController_0 and
 *                  axis_interleaved_adc_packetizer).
 *
 * @param  enable  1U to enable acquisition and packet framing; 0U to disable.
 */
void sdr_stream_enable(u8_t enable)
{
    u32 reg_val = ((u32)NUM_FRAMES_PER_PKT & SDR_PKT_CTRL_LEN_MASK);
    if (enable) {
        reg_val |= SDR_PKT_CTRL_ENABLE_MASK;
    }
    Xil_Out32(SDR_CTRL_BASEADDR + SDR_REG_PKT_CTRL, reg_val);
}


/**
 * @brief Programs the post-FIR digital barrel shifter (digital gain) for Ch1 or Ch2.
 *
 * Clamps @p shift to [0, IQ_SHIFT_MAX] (0..12) and writes it to iq_shift_ctrl_regs
 * (Offset 0x00 for Ch1, 0x04 for Ch2), directly driving cfg_shift on the
 * corresponding axis_iq_shift_sat RTL block.
 *
 * Why shifting is required (24-bit FIR output -> 16-bit signed I/Q):
 *   frac_fir_5_6 outputs 24-bit signed I/Q samples (bits [23:0]) with ~144 dB of
 *   internal dynamic range. Weak RF signals often occupy only the lower bits
 *   (e.g., peaks near 60 counts at shift=4). Taking a fixed top-16 slice [23:8]
 *   discards the lower 8 bits and buries weak signals in 16-bit quantization noise.
 *
 * Hardware arithmetic in axis_iq_shift_sat.v:
 *   1. Sign-extend 24-bit input and left-shift by cfg_shift (+6.02 dB / bit).
 *   2. Arithmetic right-shift by 8 with convergent rounding (round-half-to-even)
 *      on dropped fractional bits.
 *   3. Symmetrically saturate to [-32768, +32767]. Any bit above the selected
 *      16-bit window that differs from the sign bit triggers a 1-cycle clip_detect
 *      strobe (latched in REG_CLIP_STATUS, counted in REG_CLIP_COUNT, and
 *      pulse-stretched to led0_r / led1_r for 100 ms).
 *
 * 16-bit extraction window across the 24-bit signed FIR word [23:0]:
 *
 *   Bit index:   23    20 19    16 15    12 11     8 7      4 3      0
 *                +--------+--------+--------+--------+--------+--------+
 *   24-bit FIR:  | SSSS   |  XXXX  |  XXXX  |  XXXX  |  XXXX  |  XXXX  |
 *                +--------+--------+--------+--------+--------+--------+
 *
 *   shift =  0  (+ 0.0 dB): [========== 16-bit out [23:8] ==========][round 8b]
 *                           (Full headroom; weakest 8 bits rounded off)
 *
 *   shift =  4  (+24.1 dB): [clip 4b][========= 16-bit out [19:4] =========][rnd 4b]
 *                           (Balanced default; 4 MSB clip guard bits)
 *
 *   shift =  8  (+48.2 dB): [==== clip 8b ====][======== 16-bit out [15:0] ========]
 *                           (Lossless bottom-16 extraction; zero rounding error)
 *
 *   shift = 12  (+72.2 dB): [======= clip 12b =======][=== [11:0] ===|0000]
 *                           (Maximum gain for weak signals; 4 LSBs zero-filled)
 *
 * @param  ch_num  Target SDR channel: 1U for Channel 1, 2U for Channel 2.
 * @param  shift   Left-shift amount in bits (0..12, 6.02 dB per step; clamped to 12).
 */
void set_iq_shift(u32 ch_num, u32 shift)
{
    if (shift > IQ_SHIFT_MAX) {
        shift = IQ_SHIFT_MAX;
    }
    u32 offset = (ch_num == 1U) ? IQ_REG_SHIFT_CH1 : IQ_REG_SHIFT_CH2;
    Xil_Out32(IQ_SHIFT_CTRL_BASEADDR + offset, shift);
    xil_printf("[IQ SHIFT] CH%u cfg_shift <= %u (+%u dB nominal)\r\n",
               (unsigned int)ch_num, (unsigned int)shift, (unsigned int)(shift * 6U));
}


void iq_shift_read_clips(u32 *flags_out, u16 *ch1_cnt_out, u16 *ch2_cnt_out, u8_t clear)
{
    u32 flags = Xil_In32(IQ_SHIFT_CTRL_BASEADDR + IQ_REG_CLIP_STATUS) & 0x3U;
    u32 cnts  = Xil_In32(IQ_SHIFT_CTRL_BASEADDR + IQ_REG_CLIP_COUNT);

    if (clear) {
        Xil_Out32(IQ_SHIFT_CTRL_BASEADDR + IQ_REG_CLIP_STATUS, 0x3U);
        Xil_Out32(IQ_SHIFT_CTRL_BASEADDR + IQ_REG_CLIP_COUNT,  0xFFFFFFFFU);
    }

    if (flags_out)   *flags_out   = flags;
    if (ch1_cnt_out) *ch1_cnt_out = (u16)(cnts & 0xFFFFU);
    if (ch2_cnt_out) *ch2_cnt_out = (u16)((cnts >> 16) & 0xFFFFU);
}

void sdr_hw_set_shift_ch1(uint32_t shift) { set_iq_shift(1U, shift); }
void sdr_hw_set_shift_ch2(uint32_t shift) { set_iq_shift(2U, shift); }

void sdr_hw_get_clip_status(uint32_t *flags, uint16_t *ch1_cnt, uint16_t *ch2_cnt, int clear)
{
    iq_shift_read_clips((u32 *)flags, (u16 *)ch1_cnt, (u16 *)ch2_cnt, (u8_t)(clear != 0));
}


/* ========================================================================= */
/* SDR Control Functions                                                     */
/* ========================================================================= */
void sdr_hw_set_rf_freq_hz(uint32_t freq_hz)
{
    /* Tune both NCOs so whichever channel you pick in GRC (Ch1 or Ch2) tracks the slider */
    set_nco_frequency(SDR_REG_DDS1_PINC, (double)freq_hz);
    set_nco_frequency(SDR_REG_DDS2_PINC, (double)freq_hz);
}

void sdr_hw_set_cic_decim(uint32_t decim_r)
{
    set_cic_decimation((u16)decim_r);
}




/* ========================================================================= */
/* Scatter-Gather AXI DMA & Interrupt Setup                                  */
/* ========================================================================= */

/**
 * @brief Initializes the AXI DMA S2MM channel in Scatter-Gather (SG) mode.
 *
 * Creates a [NUM_BDS]-descriptor BD ring in DDR3, attaches each descriptor to a
 * 32-byte cache-aligned receive buffer in rx_buffer_pool, sets each BD transfer
 * length to DMA_PKT_LEN (1424 bytes = 178 dual-channel frames = 178 beats),
 * invalidates the data cache over the buffer pool, and starts the S2MM ring.
 *
 * @param  AxiDmaInstPtr  Pointer to the XAxiDma driver instance.
 * @return int            XST_SUCCESS if successful, XST_FAILURE otherwise.
 */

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

    /* Get pointer to rx ring */
    RxRingPtr = XAxiDma_GetRxRing(AxiDmaInstPtr);

    /* Disable RX interrupts during ring setup */
    XAxiDma_BdRingIntDisable(RxRingPtr, XAXIDMA_IRQ_ALL_MASK);

    /* Coalesce N BDs per interrupt to slash GIC/FreeRTOS context-switch overhead */
    XAxiDma_BdRingSetCoalesce(RxRingPtr, DMA_COALESCE_COUNT, DMA_COALESCE_TIMER);

    /* Create BD Ring in DDR */
    status = XAxiDma_BdRingCreate(RxRingPtr,
                                  (UINTPTR)bd_space,
                                  (UINTPTR)bd_space,
                                  BD_ALIGNMENT,
                                  NUM_BDS);
    if (status != XST_SUCCESS) {
        xil_printf("[SG DMA] BdRingCreate failed: %d\r\n", status);
        return XST_FAILURE;
    }

    /* clone BdTemplate into the every BD in the ring so we start fresh with everything zerod out */
    XAxiDma_BdClear(&BdTemplate);
    status = XAxiDma_BdRingClone(RxRingPtr, &BdTemplate);
    if (status != XST_SUCCESS) {
        return XST_FAILURE;
    }

    /* Allocate all NUM_BDS descriptors, BdPtr points to the first BD */
    status = XAxiDma_BdRingAlloc(RxRingPtr, NUM_BDS, &BdPtr);
    if (status != XST_SUCCESS) {
        return XST_FAILURE;
    }

    BdCurPtr = BdPtr;
    for (u32 i = 0; i < NUM_BDS; i++) {
        /*
         * CACHE-LINE ALIGNED ZERO-COPY OFFSET:
         * Start AXI DMA S2MM at word [8] (+32 bytes = exact start of Cache Line 1).
         * Words [4..7] (bytes 16..31 in Cache Line 0) hold the 16-byte UDP header!
         */
        UINTPTR payload_dma_addr = (UINTPTR)&rx_buffer_pool[i][8];

        // set size of each buffer in DDR3 RAM
        status = XAxiDma_BdSetBufAddr(BdCurPtr, payload_dma_addr);
        if (status != XST_SUCCESS) return XST_FAILURE;

        status = XAxiDma_BdSetLength(BdCurPtr, DMA_PKT_LEN, RxRingPtr->MaxTransferLen);
        if (status != XST_SUCCESS) return XST_FAILURE;

        XAxiDma_BdSetCtrl(BdCurPtr, 0);
        XAxiDma_BdSetId(BdCurPtr, i);

        Xil_DCacheFlushRange((UINTPTR)rx_buffer_pool[i], PKT_ALLOC_BYTES);

        BdCurPtr = (XAxiDma_Bd *)XAxiDma_BdRingNext(RxRingPtr, BdCurPtr);
    }
    
    /* push the configured BDs to hardware, once thid fuction completes
     * the BDs will be controlled by hardware. And the h/w will be able to
     * write transfers directly to the configured memory addresses
     */
    status = XAxiDma_BdRingToHw(RxRingPtr, NUM_BDS, BdPtr);
    if (status != XST_SUCCESS) {
        return XST_FAILURE;
    }

    /* Set the interupts for the BDs */
    XAxiDma_BdRingIntEnable(RxRingPtr, XAXIDMA_IRQ_IOC_MASK | XAXIDMA_IRQ_ERROR_MASK);

    /* allows DMA transactions to commence, DMA won't enable until this completes */
    status = XAxiDma_BdRingStart(RxRingPtr);
    if (status != XST_SUCCESS) {
        xil_printf("[SG DMA] BdRingStart failed!\r\n");
        return XST_FAILURE;
    }

    dma_error_flag = 0;
    xil_printf("[SG DMA] %u-Buffer Zero-Copy SG Ring started!\r\n", NUM_BDS);
    return XST_SUCCESS;
}

/**
 * @brief FreeRTOS-safe Interrupt Service Routine for AXI DMA S2MM Scatter-Gather.
 *
 * Acknowledges hardware interrupts on the S2MM BD ring, records a 64-bit ARM
 * Global Timer timestamp for each completed packet, and wakes the blocked
 * transfer_data() task via xDmaDoneSemaphore.
 *
 * @param  Callback  Pointer to the S2MM XAxiDma_BdRing instance.
 */
static void RxSgIntrHandler(void *Callback)
{
    XAxiDma_BdRing *ring_ptr = (XAxiDma_BdRing *)Callback;
    BaseType_t xHigherPriorityTaskWoken = pdFALSE;

	/* Read and acknowledge pending interrupts */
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


/**
 * @brief Registers the AXI DMA S2MM interrupt with the Zynq GIC under FreeRTOS.
 *
 * Creates the Binary semaphore used to signal completed BDs and attaches
 * RxSgIntrHandler to AXI_DMA_GIC_VECTOR_ID at priority 0xA0 (safe for
 * FreeRTOS FromISR API calls).
 *
 * @return int  XST_SUCCESS on success, XST_FAILURE otherwise.
 */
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

    /*
     * Priority: 0xA0 (must be numerically >= configMAX_API_CALL_INTERRUPT_PRIORITY)
     * Trigger:  0x1  (Active-High Level-Sensitive for AXI DMA s2mm_introut)
     */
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


/**
 * @brief Stamps the sequence ID and transmits a zero-copy 1440-byte IQ UDP datagram.
 *
 * Operates directly on an in-place receive slot (&rx_buffer_pool[buf_idx][4])
 * where bytes [4..15] already contain the big-endian sync word and 64-bit
 * timestamp and bytes [16..1439] hold the DMA-written sc16 IQ payload. Writes
 * the big-endian packet sequence number (g_packet_id, or -1 if finished == FINISH)
 * into pkt_buf[0] and sends the datagram via lwip_sendto() to the dynamically
 * learned host address.
 *
 * Retries up to MAX_SEND_RETRY times with ERROR_SLEEP us backoff if lwIP TX
 * buffers are temporarily full; on exhaustion, logs a drop warning and returns 0
 * so the real-time streaming loop continues uninterrupted.
 *
 * @param  pkt_buf    Pointer to the 1440-byte packet start (&rx_buffer_pool[i][4]).
 * @param  finished   FINISH (1) to send an end-of-stream marker (id = -1); 0 normally.
 * @param  dest_addr  Target host IPv4 address and UDP data port learned from sdr_ctrl.
 * @return int        Always returns 0 to keep transfer_data() running.
 */
 
static int32_t g_packet_id = 0;

static int udp_packet_send_buf(u32_t *pkt_buf, u8_t finished,
                               const struct sockaddr_in *dest_addr)
{
    int count;
    socklen_t len = sizeof(*dest_addr);

    if (finished == FINISH) {
        g_packet_id = -1;
    }
    pkt_buf[0] = htonl((u32_t)g_packet_id);
    g_packet_id++;

    for (u32 i = 0; i < NUM_OF_PARALLEL_CLIENTS; i++) {
        u32 retries = MAX_SEND_RETRY;
        while (retries) {
#if LWIP_UDP_OPT_BLOCK_TX_TILL_COMPLETE
            count = lwip_sendto_blocking(sock[i], (char *)pkt_buf, UDP_SEND_BUFSIZE, 0,
                                         (struct sockaddr *)dest_addr, len);
#else
            count = lwip_sendto(sock[i], (char *)pkt_buf, UDP_SEND_BUFSIZE, 0,
                                (struct sockaddr *)dest_addr, len);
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
            xil_printf("[UDP WARN] Send retry limit hit (pkt %d dropped)\r\n",
                       (int)(g_packet_id - 1));
            return 0;
        }
    }
    return 0;
}



/**
 * @brief Safely halts PL acquisition, resets the AXI DMA S2MM core, and re-arms the SG ring.
 *
 * Enforces a clean stop/recovery sequence so no partial AXI4-Stream beats remain
 * in flight across STOP, START/Re-START, or DMA error/timeout transitions:
 *   1. Deasserts sdr_stream_enable(0U) to halt Zmod acquisition and packetizer output.
 *   2. Performs a hardware soft reset of AXI DMA and polls until reset completes.
 *   3. Rebuilds and starts the 512-descriptor Scatter-Gather ring via RxSetup().
 *   4. Drains any stale pending tokens from xDmaDoneSemaphore and clears dma_error_flag.
 */
static void park_dma_cleanly(void)
{
    sdr_stream_enable(0U);
    XAxiDma_Reset(&dma);
    while (!XAxiDma_ResetIsDone(&dma));
    RxSetup(&dma);
    while (xSemaphoreTake(xDmaDoneSemaphore, 0) == pdTRUE) { }
    dma_error_flag = 0;
}


/**
 * @brief Real-time state machine for SG-DMA harvesting and UDP sc16 IQ streaming.
 *
 * Executes one iteration of the continuous SDR streaming loop:
 *   1. Idle / STOP Gate: While g_sdr_ctrl.stream_enabled is 0, parks the PL and
 *      DMA cleanly (if previously active) and yields for 20 ms.
 *   2. START / Re-START Handshake: Snapshots the host IP/port learned on UDP :5002
 *      under g_sdr_ctrl.lock, resets g_packet_id and bandwidth counters, and
 *      asserts sdr_stream_enable(1U).
 *   3. Interim Bandwidth Report: Prints throughput every INTERIM_REPORT_INTERVAL s.
 *   4. Zero-Copy Harvest & Transmit: Blocks on xDmaDoneSemaphore (1 s timeout),
 *      reclaims all completed S2MM Buffer Descriptors (1424 bytes = 178 parallel
 *      64-bit [Ch2_Q16, Ch2_I16, Ch1_Q16, Ch1_I16] frames per BD), optionally
 *      invalidates L1/L2 D-Cache starting at Cache Line 1 (&active_buf[8]) when
 *      ENABLE_TURBO == 0, stamps the 16-byte header in Cache Line 0 (&active_buf[4]),
 *      transmits via udp_packet_send_buf(), and recycles the BDs back to hardware.
 *   5. Fault Recovery: Automatically calls park_dma_cleanly() and re-enables PL
 *      streaming if dma_error_flag asserts or a 1-second DMA timeout occurs while active.
 *
 * @return int  Always returns 0 to maintain continuous FreeRTOS streaming.
 */
 int transfer_data(void)
{
    static int pl_enabled = 0;
    static struct sockaddr_in active_dest;

    /* 1. Idle / STOP gate: park PL & DMA until GNU Radio sends CMD_START_STREAM */
    if (!g_sdr_ctrl.stream_enabled) {
        if (pl_enabled) {
            park_dma_cleanly();
            pl_enabled = 0;
            xil_printf("[SDR] PL & DMA parked (idle)\r\n");
        }
        vTaskDelay(pdMS_TO_TICKS(20));
        return 0;
    }

    /* 2. START / Re-START handshake: snapshot PC IP/port and reset packet counter */
    if (!pl_enabled || g_sdr_ctrl.reset_pkt_id) {
        xSemaphoreTake(g_sdr_ctrl.lock, portMAX_DELAY);
        active_dest             = g_sdr_ctrl.dest_addr;
        g_sdr_ctrl.reset_pkt_id = 0;
        xSemaphoreGive(g_sdr_ctrl.lock);

        if (pl_enabled) {
            park_dma_cleanly();
        }

        g_packet_id                 = 0;
        client.start_time           = sys_now();
        client.i_report.start_time  = 0;
        client.i_report.total_bytes = 0;

        sdr_stream_enable(1U);
        pl_enabled = 1;
    }

    /* 3. Periodic bandwidth report while actively streaming */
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

    /* 4. Harvest completed SG-DMA BDs and transmit 1440-byte UDP packets */
    if (xSemaphoreTake(xDmaDoneSemaphore, pdMS_TO_TICKS(1000)) == pdTRUE) {

        if (dma_error_flag) {
            if (!g_sdr_ctrl.stream_enabled) {
                return 0;
            }
            xil_printf("[SG DMA ERROR] Hardware error interrupt detected! Re-initializing DMA...\r\n");
            park_dma_cleanly();
            sdr_stream_enable(1U);
            return 0;
        }

        XAxiDma_Bd *bd_first_ptr = NULL;
        int processed_bds = XAxiDma_BdRingFromHw(RxRingPtr, XAXIDMA_ALL_BDS, &bd_first_ptr);
        if (processed_bds <= 0) {
            return 0;
        }

        XTime t_batch;
        XTime_GetTime(&t_batch);
        u32_t ts_hi = htonl((u32_t)(t_batch >> 32));
        u32_t ts_lo = htonl((u32_t)(t_batch & 0xFFFFFFFFU));
        u32_t sync  = htonl(SYNC_WORD);

        XAxiDma_Bd *bd_cur = bd_first_ptr;

        for (int b = 0; b < processed_bds; b++) {
            u32 buf_idx = (u32)XAxiDma_BdGetId(bd_cur);
            u32_t *active_buf = rx_buffer_pool[buf_idx];

			/*
             * Invalidate starting at Cache Line 1 (&active_buf[8], 32-byte aligned).
             * When ENABLE_TURBO == 1 and NUM_BDS == 512 (768 KB > 512 KB L2),
             * both L1 and L2 self-evict naturally before ring wraparound!
             */
            #if !ENABLE_TURBO
                Xil_DCacheInvalidateRange((UINTPTR)&active_buf[8], DMA_PKT_LEN);
            #endif

            u32_t *udp_pkt_ptr = &active_buf[4];
            udp_pkt_ptr[1] = sync;
            udp_pkt_ptr[2] = ts_hi;
            udp_pkt_ptr[3] = ts_lo;

            XAxiDma_BdWrite(bd_cur, XAXIDMA_BD_STS_OFFSET, 0);

            udp_packet_send_buf(udp_pkt_ptr, !FINISH, &active_dest);

            bd_cur = (XAxiDma_Bd *)XAxiDma_BdRingNext(RxRingPtr, bd_cur);
        }

        int status = XAxiDma_BdRingFree(RxRingPtr, processed_bds, bd_first_ptr);
        if (status == XST_SUCCESS) {
            XAxiDma_Bd *bd_realloc_ptr = NULL;
            status = XAxiDma_BdRingAlloc(RxRingPtr, processed_bds, &bd_realloc_ptr);
            if (status == XST_SUCCESS) {
                XAxiDma_BdRingToHw(RxRingPtr, processed_bds, bd_realloc_ptr);
            }
        }

    } else {
        if (!g_sdr_ctrl.stream_enabled) {
            return 0;
        }
        xil_printf("[DMA TIMEOUT] Re-initializing SG DMA core...\r\n");
        park_dma_cleanly();
        sdr_stream_enable(1U);
    }

    return 0;
}


/**
 * @brief FreeRTOS network thread entry point for the dual-channel sc16 UDP SDR.
 *
 * Performs ordered hardware, DMA, and socket bring-up while keeping the PL
 * stream parked until an external client (GNU Radio or eclypse_ctl.py) commands
 * CMD_START_STREAM on UDP :5002:
 *   1. Holds SDR acquisition disabled while latching NUM_FRAMES_PER_PKT (178).
 *   2. Programs default Ch1/Ch2 NCO frequencies and shared CIC decimation rate.
 *   3. Configures default post-FIR digital shifts (Ch1/Ch2 = 4) and clears
 *      power-on sticky clip flags and counters in iq_shift_ctrl_regs.
 *   4. Initializes the 512-BD zero-copy AXI DMA S2MM SG ring and registers
 *      RxSgIntrHandler with the Zynq GIC under FreeRTOS.
 *   5. Opens an unconnected UDP TX socket so lwip_sendto() routes packets to
 *      whichever host IP/port sends CMD_START_STREAM.
 *   6. Spawns the higher-priority UDP :5002 control task (start_sdr_ctrl_task()).
 *   7. Enters the continuous transfer_data() streaming loop.
 */
void start_application(void)
{
    xil_printf("Application program init (sdr_ctrl_regs @ 0x%08X)\r\n", SDR_CTRL_BASEADDR);

    /* 1. Hold SDR stream disabled while setting packet frame count (178 frames) */
    sdr_stream_enable(0U);

    /* 2. Program NCO tuning frequencies and CIC decimation rate */
    set_nco_frequency(SDR_REG_DDS1_PINC, NCO_CH1_FREQ);
    set_nco_frequency(SDR_REG_DDS2_PINC, NCO_CH2_FREQ);
    set_cic_decimation(SDR_DEFAULT_CIC_RATE);

    /* 3. Set IQ Shifts to maximize Dynamic Range in 16 bit outputs */
    set_iq_shift(1U, IQ_SHIFT_DEFAULT_CH1);
    set_iq_shift(2U, IQ_SHIFT_DEFAULT_CH2);
    iq_shift_read_clips(NULL, NULL, NULL, 1U);

    /* 4. Initialize AXI DMA S2MM Scatter-Gather Ring & Interrupts */
    if (RxSetup(&dma) != XST_SUCCESS) {
        xil_printf("AXI DMA Failed to initialize\r\n");
        return;
    }

    if (SetupFreeRTOSDmaInterrupts() != XST_SUCCESS) {
        xil_printf("DMA Interrupts Failed to configure\r\n");
        return;
    }

    xil_printf("SDR Controller, SG DMA, and Interrupts successfully configured!\r\n");
    

    /* 5. Open unconnected UDP TX socket(s) so lwip_sendto() uses GRC's learned IP */
    for (u32 i = 0; i < NUM_OF_PARALLEL_CLIENTS; i++) {
        if ((sock[i] = socket(AF_INET, SOCK_DGRAM, 0)) < 0) {
            xil_printf("UDP client: Error creating Socket\r\n");
            return;
        }
    }
    
    usleep(10);
    reset_stats();

    /* 6. Launch UDP :5002 control listener for GNU Radio */
    start_sdr_ctrl_task();

    /* 7. Start Data transfers */
    while (!transfer_data());
}