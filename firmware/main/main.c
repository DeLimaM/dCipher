/*
 * USB ↔ CAN slcan bridge for the WiCAN Pro (board.h).
 *
 * - USB: native USB-Serial-JTAG peripheral of the S3 (/dev/ttyACM* on Linux),
 *   used exclusively by slcan (console sent to UART0).
 * - CAN: TWAI controller, pins and transceiver depending on the board (board.h).
 *
 * At boot, two exclusive uses (README, "Standalone recording"):
 * - board plugged into a computer (USB active): slcan bridge;
 * - otherwise (12 V terminal, USB charger): standalone recorder, auto_mode.c.
 * Each switches to the other by a restart: computer plugged in during recording (auto_mode.c), computer gone from
 * the bridge (host_task).
 *
 * Bridge side: USB reading and writing, the two bridge tasks, and the choice at boot. The CAN controller is in
 * can_node.c.
 */
#include <string.h>

#include "auto_mode.h"
#include "board.h"
#include "board_service.h"
#include "can_node.h"
#include "cpu_load.h"
#include "driver/usb_serial_jtag.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "hal/usb_serial_jtag_ll.h"
#include "ota.h"
#include "reset_info.h"
#include "sleep_mode.h"
#include "slcan.h"
#include "status_led.h"
#include "tripnet.h"

#define USB_RX_BUF 1024
#define USB_TX_BUF 4096
#define USB_WRITE_TIMEOUT pdMS_TO_TICKS(20)
#define USB_SERVICE_TIMEOUT pdMS_TO_TICKS(1000)
#define USB_SERVICE_CHUNK 1024u
#define RX_BATCH_BYTES 512

#define USB_DETECT_MS 1500 /* delay to see a computer's USB start-of-frame packets */

static SemaphoreHandle_t s_usb_lock;
static slcan_t s_slcan;
static TaskHandle_t s_bus_task, s_host_task;
static portMUX_TYPE s_usb_mux = portMUX_INITIALIZER_UNLOCKED;

/* ---------------------------------------------------------------- USB ---- */

static void usb_write(const char *buf, size_t len)
{
    xSemaphoreTake(s_usb_lock, portMAX_DELAY);
    int written = usb_serial_jtag_write_bytes(buf, len, USB_WRITE_TIMEOUT);
    xSemaphoreGive(s_usb_lock);
    if (written < (int)len) {
        can_latch_flag(SLCAN_FLAG_DATA_OVERRUN); /* host missing or too slow */
    }
}

/* Service commands: megabytes to send, the host reads as they come. Wait, without loss; host gone: give up. */
static void usb_write_service(void *ctx, const char *buf, size_t len)
{
    (void)ctx;
    while (len > 0) {
        size_t chunk = len > USB_SERVICE_CHUNK ? USB_SERVICE_CHUNK : len;
        xSemaphoreTake(s_usb_lock, portMAX_DELAY);
        int written = usb_serial_jtag_write_bytes(buf, chunk, USB_SERVICE_TIMEOUT);
        xSemaphoreGive(s_usb_lock);
        if (written <= 0) {
            return;
        }
        buf += written;
        len -= (size_t)written;
    }
}

/* ------------------------------------------------------- HAL slcan ---- */

/* slcan always asks for SLCAN_BITRATE (slcan.c, handle_open). */
static bool hal_open(void *ctx, slcan_mode_t mode, uint32_t bitrate)
{
    (void)ctx;
    (void)bitrate;
    return can_open(mode);
}

static void hal_close(void *ctx)
{
    (void)ctx;
    can_close();
}

static bool hal_transmit(void *ctx, const slcan_frame_t *f)
{
    (void)ctx;
    return can_transmit(f);
}

static uint8_t hal_status_flags(void *ctx)
{
    (void)ctx;
    return can_status_flags();
}

static void hal_write(void *ctx, const char *buf, size_t len)
{
    (void)ctx;
    usb_write(buf, len);
}

/* Before sleep in bridge mode (computer gone, or XS): no more commands handled, CAN closed. The board
 * restarts on wake-up. */
static void bridge_park(void)
{
    vTaskSuspend(s_host_task);
    vTaskSuspend(s_bus_task);
    can_close();
    status_led_park();
}

/* ---------------------------------------------------------- Tasks ---- */

/*
 * Lossless reception. The ESP-IDF driver empties the USB FIFO in its
 * interrupt and drops the packet if its buffer is full (return value of
 * xRingbufferSendFromISR ignored, usb_serial_jtag.c v6.0.3): a burst from
 * the host loses commands, and two line fragments can get glued
 * together (README.md).
 * Here the RX interrupt is disabled and the FIFO is only read at the
 * processing rate: FIFO full → the hardware answers NAK and the host
 * waits (USB flow control). Added latency: 1 ms at most.
 *
 * Computer gone (tn_host_gone_due): CAN closed, then restart into the recorder. Checked here, between two commands,
 * so that a service command (XT erase) is never cut by this restart.
 */
static void host_task(void *arg)
{
    (void)arg;
    uint8_t buf[64];
    int n;
    tn_gone_t gone;
    tn_gone_init(&gone);
    /* Bytes the driver may have captured before the interrupt was disabled. */
    while ((n = usb_serial_jtag_read_bytes(buf, sizeof(buf), 0)) > 0) {
        slcan_feed(&s_slcan, buf, (size_t)n);
    }
    for (;;) {
        if (tn_host_gone_due(&gone, usb_serial_jtag_is_connected(), (uint64_t)(esp_timer_get_time() / 1000))) {
            can_close();
            reset_info_mark_host_left();
            esp_restart();
        }
        can_retry_pending();
        uint32_t got = usb_serial_jtag_ll_read_rxfifo(buf, sizeof(buf));
        if (got == 0) {
            vTaskDelay(1);
            continue;
        }
        slcan_feed(&s_slcan, buf, got);
    }
}

/* Groups received frames into blocks to limit the number of USB writes. */
static void bus_task(void *arg)
{
    (void)arg;
    static char out[RX_BATCH_BYTES];
    rx_item_t item;
    for (;;) {
        if (xQueueReceive(can_rx_queue(), &item, portMAX_DELAY) != pdTRUE) {
            continue;
        }
        size_t used = 0;
        do {
            used += slcan_format_frame(&item.frame, s_slcan.timestamps, item.ts_ms, out + used, sizeof(out) - used);
        } while (sizeof(out) - used >= SLCAN_FRAME_MAX_TEXT && xQueueReceive(can_rx_queue(), &item, 0) == pdTRUE);
        usb_write(out, used);
    }
}

void app_main(void)
{
    reset_info_start();
    ota_start();
    board_early_init();

    can_init();
    s_usb_lock = xSemaphoreCreateMutex();
    usb_serial_jtag_driver_config_t usb_cfg = {.tx_buffer_size = USB_TX_BUF, .rx_buffer_size = USB_RX_BUF};
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb_cfg));
    /* Reception taken over by host_task (see above). No transmission has
     * happened yet: the driver interrupt does not touch int_ena at the same
     * time; the critical section protects against the same core on principle. */
    portENTER_CRITICAL(&s_usb_mux);
    usb_serial_jtag_ll_disable_intr_mask(USB_SERIAL_JTAG_INTR_SERIAL_OUT_RECV_PKT);
    portEXIT_CRITICAL(&s_usb_mux);

    /* Settings read first: bench mode forces the recorder even when plugged into a computer. */
    auto_config_t cfg;
    auto_config_load(&cfg);
    bool host_retried = auto_host_restart_marked();
    bool host = false;
    for (int waited = 0; waited < USB_DETECT_MS && !cfg.bench; waited += 50) {
        if (usb_serial_jtag_is_connected()) {
            host = true;
            break;
        }
        vTaskDelay(pdMS_TO_TICKS(50));
    }
    if (!host) {
        /* Computer plugged in later: switch to bridge by restarting, except on the bench (it forces the recorder, that
         * would be a loop). After a failed switch, it must be unplugged first (TN_HOST_REARM_MS). */
        cpu_load_start();
        auto_mode_start(&cfg, !cfg.bench, !host_retried);
        sleep_mode_start(auto_mode_park);
        return;
    }

    slcan_hal_t hal = {
        .open = hal_open,
        .close = hal_close,
        .transmit = hal_transmit,
        .status_flags = hal_status_flags,
        .write = hal_write,
        .service = board_service_line,
        .ctx = NULL,
    };
    slcan_init(&s_slcan, &hal);
    board_service_init(usb_write_service);
    status_led_start(true);

    xTaskCreatePinnedToCore(bus_task, "bus", 4096, NULL, 6, &s_bus_task, 1);
    xTaskCreatePinnedToCore(host_task, "host", 4096, NULL, 5, &s_host_task, 0);
    sleep_mode_start(bridge_park);
}
