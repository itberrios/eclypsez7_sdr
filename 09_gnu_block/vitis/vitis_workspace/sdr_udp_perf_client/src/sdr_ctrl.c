#include "sdr_ctrl.h"
#include "task.h"
#include "xil_printf.h"
#include <string.h>

sdr_ctrl_state_t g_sdr_ctrl;

static int is_valid_cic_decim(uint32_t r)
{
    return (r == 16U || r == 32U || r == 64U || r == 128U ||
            r == 256U || r == 512U || r == 1024U);
}

void sdr_ctrl_init(void)
{
    memset(&g_sdr_ctrl, 0, sizeof(g_sdr_ctrl));
    g_sdr_ctrl.stream_enabled = 0;
    g_sdr_ctrl.reset_pkt_id   = 0;
    g_sdr_ctrl.rf_freq_hz     = 95900000U;
    g_sdr_ctrl.cic_decim      = 16U;
    g_sdr_ctrl.lock           = xSemaphoreCreateMutex();
}

static void sdr_ctrl_task(void *pvParameters)
{
    (void)pvParameters;

    int sock = lwip_socket(AF_INET, SOCK_DGRAM, 0);
    if (sock < 0) {
        xil_printf("[CTRL] Failed to create UDP control socket\r\n");
        vTaskDelete(NULL);
        return;
    }

    struct sockaddr_in local_addr;
    memset(&local_addr, 0, sizeof(local_addr));
    local_addr.sin_family      = AF_INET;
    local_addr.sin_port        = htons(SDR_CTRL_UDP_PORT);
    local_addr.sin_addr.s_addr = INADDR_ANY;

    if (lwip_bind(sock, (struct sockaddr *)&local_addr, sizeof(local_addr)) < 0) {
        xil_printf("[CTRL] Bind failed on UDP port %d\r\n", SDR_CTRL_UDP_PORT);
        lwip_close(sock);
        vTaskDelete(NULL);
        return;
    }

    xil_printf("[CTRL] Ready and listening for GRC commands on UDP :%d\r\n", SDR_CTRL_UDP_PORT);

    uint32_t rx_words[2];
    struct sockaddr_in src_addr;
    socklen_t src_len;

    for (;;) {
        src_len = sizeof(src_addr);
        int n = lwip_recvfrom(sock, rx_words, sizeof(rx_words), 0,
                              (struct sockaddr *)&src_addr, &src_len);
        if (n < 8) {
            continue;
        }

        uint32_t cmd = rx_words[0];
        uint32_t val = rx_words[1];

        switch (cmd) {
        case CMD_SET_FREQ:
            xSemaphoreTake(g_sdr_ctrl.lock, portMAX_DELAY);
            g_sdr_ctrl.rf_freq_hz = val;
            sdr_hw_set_rf_freq_hz(val);
            xSemaphoreGive(g_sdr_ctrl.lock);
            xil_printf("[CTRL] Tuned RF -> %lu Hz\r\n", (unsigned long)val);
            break;

        case CMD_SET_CIC_DECIM:
            if (!is_valid_cic_decim(val)) {
                xil_printf("[CTRL] Ignored invalid CIC decimation: %lu\r\n", (unsigned long)val);
                break;
            }
            xSemaphoreTake(g_sdr_ctrl.lock, portMAX_DELAY);
            g_sdr_ctrl.cic_decim = val;
            sdr_hw_set_cic_decim(val);
            xSemaphoreGive(g_sdr_ctrl.lock);
            xil_printf("[CTRL] CIC Decimation -> %lu\r\n", (unsigned long)val);
            break;

        case CMD_START_STREAM:
            xSemaphoreTake(g_sdr_ctrl.lock, portMAX_DELAY);
            memset(&g_sdr_ctrl.dest_addr, 0, sizeof(g_sdr_ctrl.dest_addr));
            g_sdr_ctrl.dest_addr.sin_family = AF_INET;
            g_sdr_ctrl.dest_addr.sin_addr   = src_addr.sin_addr;
            g_sdr_ctrl.dest_addr.sin_port   = htons((uint16_t)(val & 0xFFFFU));
            g_sdr_ctrl.reset_pkt_id         = 1;
            g_sdr_ctrl.stream_enabled       = 1;
            xSemaphoreGive(g_sdr_ctrl.lock);
            xil_printf("[CTRL] Stream START -> %s:%u\r\n",
                       inet_ntoa(src_addr.sin_addr), (unsigned)(val & 0xFFFFU));
            break;

        case CMD_STOP_STREAM:
            xSemaphoreTake(g_sdr_ctrl.lock, portMAX_DELAY);
            g_sdr_ctrl.stream_enabled = 0;
            xSemaphoreGive(g_sdr_ctrl.lock);
            xil_printf("[CTRL] Stream STOP\r\n");
            break;

        default:
            xil_printf("[CTRL] Unknown cmd=%lu val=%lu\r\n",
                       (unsigned long)cmd, (unsigned long)val);
            break;
        }
    }
}

void start_sdr_ctrl_task(void)
{
    sdr_ctrl_init();
    /* Slightly higher priority than TX task so STOP/TUNE commands never starve at 6.4 MSPS */
    sys_thread_new("sdr_ctrl", sdr_ctrl_task, NULL, 2048, DEFAULT_THREAD_PRIO + 1);
}