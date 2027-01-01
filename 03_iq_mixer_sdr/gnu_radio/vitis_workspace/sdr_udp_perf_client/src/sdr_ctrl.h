#ifndef SDR_CTRL_H
#define SDR_CTRL_H

#include <stdint.h>
#include "lwipopts.h"
#include "lwip/sockets.h"
#include "lwip/inet.h"
#include "lwip/sys.h"
#include "FreeRTOS.h"
#include "semphr.h"

#define SDR_CTRL_UDP_PORT  5002

#define CMD_SET_FREQ       1U
#define CMD_SET_CIC_DECIM  2U
#define CMD_START_STREAM   3U
#define CMD_STOP_STREAM    4U

typedef struct {
    volatile int        stream_enabled;
    volatile int        reset_pkt_id;
    volatile uint32_t   rf_freq_hz;
    volatile uint32_t   cic_decim;
    struct sockaddr_in  dest_addr;
    SemaphoreHandle_t   lock;
} sdr_ctrl_state_t;

extern sdr_ctrl_state_t g_sdr_ctrl;

void sdr_ctrl_init(void);
void start_sdr_ctrl_task(void);

void sdr_hw_set_rf_freq_hz(uint32_t freq_hz);
void sdr_hw_set_cic_decim(uint32_t decim_r);

#endif /* SDR_CTRL_H */