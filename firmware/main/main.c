/*
 * USB ↔ CAN slcan bridge for the Waveshare ESP32-S3-RS485-CAN and the WiCAN Pro (board.h).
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
 * Safety:
 * - at boot and in listen-only mode, the TWAI does not drive its TX pin: it
 *   is forced high (recessive) as a plain GPIO;
 * - transceiver in standby when the CAN is closed, if it has a standby pin;
 * - no automatic recovery after bus-off: the host must close then reopen;
 * - the read-only guard slcan_tx_allowed filters every transmission.
 */
#include <string.h>

#include "driver/gpio.h"
#include "driver/usb_serial_jtag.h"
#include "esp_twai.h"
#include "esp_twai_onchip.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "auto_mode.h"
#include "board.h"
#include "board_service.h"
#include "reset_info.h"
#include "sleep_mode.h"
#include "status_led.h"
#include "can_node.h"
#include "esp_attr.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "hal/usb_serial_jtag_ll.h"
#include "slcan.h"
#include "tripnet.h"

/* 500 kbit/s bit set by hand: 80 MHz (APB) / 8 = 20 quanta of 100 ns, sample point after 1 + 16 quanta (85 %).
 * The driver's computation (esp_twai.c) gives the same bit but a SJW of 1 quantum (phase_seg2 / 2), too short to
 * follow the Sandero's bus: the TWAI loses sync and drops frames. SJW of 3 here (README.md, "Bit timing"). */
#define CAN_SAMPLE_POINT_PERMILL 850 /* base config required by the driver, replaced by CAN_TIMING afterwards */
static const twai_timing_advanced_config_t CAN_TIMING = {.brp = 8, .prop_seg = 0, .tseg_1 = 16, .tseg_2 = 3, .sjw = 3};
_Static_assert(SLCAN_BITRATE == 80000000u / (8u * (1u + 16u + 3u)), "CAN_TIMING suppose 500 kbit/s sur l'APB à 80 MHz");
/* On the S3 (twai_hal_v1.c, v6.0.3), any value ≠ -1 means single shot: a lost
 * arbitration drops the frame. Attempts are therefore counted here
 * (SLCAN_TX_MAX_ATTEMPTS): -1 would repeat forever. */
#define CAN_TX_SINGLE_SHOT 0

#define TX_POOL_SIZE 8
#define TX_SLOT_WAIT_MS 20 /* maximum wait for a free slot */
#define RX_QUEUE_LEN 256
#define USB_RX_BUF 1024
#define USB_TX_BUF 4096
#define USB_WRITE_TIMEOUT pdMS_TO_TICKS(20)
#define USB_SERVICE_TIMEOUT pdMS_TO_TICKS(1000)
#define USB_SERVICE_CHUNK 1024u
#define RX_BATCH_BYTES 512

#define USB_DETECT_MS 1500 /* delay to see a computer's USB start-of-frame packets */

static twai_node_handle_t s_node;
static QueueHandle_t s_rx_queue;
static SemaphoreHandle_t s_usb_lock;
static slcan_t s_slcan;
static TaskHandle_t s_bus_task, s_host_task;

/* The driver's TX queue keeps a pointer to the frame (no copy):
 * each frame lives in a pool slot until on_tx_done. */
static twai_frame_t s_tx_frames[TX_POOL_SIZE];
static uint8_t s_tx_data[TX_POOL_SIZE][8];
static uint32_t s_tx_busy;
static uint8_t s_tx_attempts[TX_POOL_SIZE];
static volatile uint32_t s_tx_retry; /* failures reported by on_tx_done, handled by host_task */
static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;

static volatile twai_error_state_t s_state = TWAI_ERROR_ACTIVE;
static volatile uint8_t s_latched_flags;
static volatile uint32_t s_rx_dropped; /* RX queue full: frame lost */

static IRAM_ATTR void latch_flag(uint8_t flag)
{
    portENTER_CRITICAL_SAFE(&s_lock);
    s_latched_flags |= flag;
    portEXIT_CRITICAL_SAFE(&s_lock);
}

/* ---------------------------------------------------------------- USB ---- */

static void usb_write(const char *buf, size_t len)
{
    xSemaphoreTake(s_usb_lock, portMAX_DELAY);
    int written = usb_serial_jtag_write_bytes(buf, len, USB_WRITE_TIMEOUT);
    xSemaphoreGive(s_usb_lock);
    if (written < (int)len) {
        latch_flag(SLCAN_FLAG_DATA_OVERRUN); /* host missing or too slow */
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

/* ------------------------------------------------------- ISR callbacks ---- */

static IRAM_ATTR bool on_rx_done(twai_node_handle_t node, const twai_rx_done_event_data_t *edata, void *user_ctx)
{
    (void)edata;
    (void)user_ctx;
    uint8_t buf[8];
    twai_frame_t rx = {.buffer = buf, .buffer_len = sizeof(buf)};
    if (twai_node_receive_from_isr(node, &rx) != ESP_OK) {
        return false;
    }
    rx_item_t item = {0};
    item.frame.id = rx.header.id;
    item.frame.ext = rx.header.ide;
    item.frame.rtr = rx.header.rtr;
    item.frame.dlc = rx.header.dlc > 8 ? 8 : (uint8_t)rx.header.dlc;
    if (!item.frame.rtr) {
        memcpy(item.frame.data, buf, item.frame.dlc);
    }
    item.ts_ms = (uint16_t)(rx.header.timestamp % 60000u); /* time base: 1 kHz */
    BaseType_t woken = pdFALSE;
    if (xQueueSendFromISR(s_rx_queue, &item, &woken) != pdTRUE) {
        s_rx_dropped++;
        latch_flag(SLCAN_FLAG_DATA_OVERRUN);
    }
    return woken == pdTRUE;
}

static IRAM_ATTR bool on_tx_done(twai_node_handle_t node, const twai_tx_done_event_data_t *edata, void *user_ctx)
{
    (void)node;
    (void)user_ctx;
    ptrdiff_t idx = edata->done_tx_frame - s_tx_frames;
    portENTER_CRITICAL_ISR(&s_lock);
    if (idx >= 0 && idx < TX_POOL_SIZE) {
        if (edata->is_tx_success) {
            s_tx_busy &= ~(1u << idx);
        } else {
            s_tx_retry |= (1u << idx); /* the slot stays taken until the retry */
        }
    }
    portEXIT_CRITICAL_ISR(&s_lock);
    return false;
}

static IRAM_ATTR bool on_state_change(twai_node_handle_t node, const twai_state_change_event_data_t *edata, void *user_ctx)
{
    (void)node;
    (void)user_ctx;
    s_state = edata->new_sta;
    return false;
}

static IRAM_ATTR bool on_error(twai_node_handle_t node, const twai_error_event_data_t *edata, void *user_ctx)
{
    (void)node;
    (void)user_ctx;
    portENTER_CRITICAL_ISR(&s_lock);
    if (edata->err_flags.arb_lost) {
        s_latched_flags |= SLCAN_FLAG_ARB_LOST;
    }
    if (edata->err_flags.bit_err || edata->err_flags.form_err || edata->err_flags.stuff_err ||
        edata->err_flags.ack_err) {
        s_latched_flags |= SLCAN_FLAG_BUS_ERROR;
    }
    portEXIT_CRITICAL_ISR(&s_lock);
    return false;
}

/* ------------------------------------------------------- HAL slcan ---- */

static bool hal_open(void *ctx, slcan_mode_t mode, uint32_t bitrate)
{
    (void)ctx;
    bool listen = (mode == SLCAN_MODE_LISTEN_ONLY);
    bool self_test = (mode == SLCAN_MODE_SELF_TEST);
    twai_onchip_node_config_t cfg = {
        .io_cfg =
            {
                /* listen-only: the TWAI does not even get the TX pin */
                .tx = listen ? GPIO_NUM_NC : BOARD_CAN_TX,
                .rx = BOARD_CAN_RX,
                .quanta_clk_out = GPIO_NUM_NC,
                .bus_off_indicator = GPIO_NUM_NC,
            },
        .bit_timing = {.bitrate = bitrate, .sp_permill = CAN_SAMPLE_POINT_PERMILL},
        .timestamp_resolution_hz = 1000,
        .fail_retry_cnt = CAN_TX_SINGLE_SHOT,
        .tx_queue_depth = listen ? 0 : TX_POOL_SIZE,
        .flags =
            {
                .enable_listen_only = listen,
                .enable_self_test = self_test,
                .enable_loopback = self_test,
            },
    };
    if (twai_new_node_onchip(&cfg, &s_node) != ESP_OK) {
        s_node = NULL;
        board_can_tx_recessive();
        return false;
    }
    if (twai_node_reconfig_timing(s_node, &CAN_TIMING, NULL) != ESP_OK) {
        twai_node_delete(s_node);
        s_node = NULL;
        board_can_tx_recessive();
        return false;
    }
    twai_event_callbacks_t cbs = {
        .on_rx_done = on_rx_done,
        .on_tx_done = on_tx_done,
        .on_state_change = on_state_change,
        .on_error = on_error,
    };
    s_tx_busy = 0;
    s_tx_retry = 0;
    s_latched_flags = 0;
    s_state = TWAI_ERROR_ACTIVE;
    xQueueReset(s_rx_queue);
    if (twai_node_register_event_callbacks(s_node, &cbs, NULL) != ESP_OK || twai_node_enable(s_node) != ESP_OK) {
        twai_node_delete(s_node);
        s_node = NULL;
        board_can_tx_recessive();
        return false;
    }
    /* In listen-only mode, the TX pin stays the plain GPIO driven high at boot
     * or at the last close: nothing to do. */
    board_transceiver(true);
    return true;
}

static void hal_close(void *ctx)
{
    (void)ctx;
    board_transceiver(false); /* bus released before the TWAI lets go of its TX pin */
    if (s_node != NULL) {
        twai_node_disable(s_node);
        twai_node_delete(s_node);
        s_node = NULL;
    }
    s_tx_busy = 0;
    s_tx_retry = 0;
    board_can_tx_recessive();
}

static int claim_slot(void)
{
    int slot = -1;
    portENTER_CRITICAL(&s_lock);
    for (int i = 0; i < TX_POOL_SIZE; i++) {
        if (!(s_tx_busy & (1u << i))) {
            s_tx_busy |= (1u << i);
            slot = i;
            break;
        }
    }
    portEXIT_CRITICAL(&s_lock);
    return slot;
}

static bool hal_transmit(void *ctx, const slcan_frame_t *f)
{
    (void)ctx;
    /* Pool full: wait instead of refusing. The kernel slcan driver
     * ignores BELL, a refusal would be a frame silently lost; while
     * waiting, the USB FIFO is not read and the host is throttled (NAK). */
    int slot = -1;
    for (int waited = 0; waited <= TX_SLOT_WAIT_MS; waited++) {
        if (s_node == NULL || s_state == TWAI_ERROR_BUS_OFF) {
            return false;
        }
        slot = claim_slot();
        if (slot >= 0) {
            break;
        }
        vTaskDelay(1);
    }
    if (slot < 0) {
        return false; /* bus stuck: more than 20 ms without a release */
    }
    twai_frame_t *tx = &s_tx_frames[slot];
    memset(tx, 0, sizeof(*tx));
    memcpy(s_tx_data[slot], f->data, sizeof(f->data));
    tx->header.id = f->id;
    tx->header.ide = f->ext;
    tx->header.rtr = f->rtr;
    tx->header.dlc = f->dlc;
    tx->buffer = s_tx_data[slot];
    tx->buffer_len = f->rtr ? 0 : f->dlc;
    s_tx_attempts[slot] = 1;
    if (twai_node_transmit(s_node, tx, 0) != ESP_OK) {
        portENTER_CRITICAL(&s_lock);
        s_tx_busy &= ~(1u << slot);
        portEXIT_CRITICAL(&s_lock);
        return false;
    }
    return true;
}

/*
 * Retransmits failed frames (lost arbitration most often: our 0x7xx are
 * the lowest priority on the bus). Called by host_task only, like open
 * and close: s_node cannot disappear during the retry. The bus is only
 * reported in error if the frame is lost for good.
 */
static void tx_retry_pending(void)
{
    portENTER_CRITICAL(&s_lock);
    uint32_t pending = s_tx_retry;
    s_tx_retry = 0;
    portEXIT_CRITICAL(&s_lock);
    for (int i = 0; pending != 0 && i < TX_POOL_SIZE; i++) {
        uint32_t bit = 1u << i;
        if (!(pending & bit)) {
            continue;
        }
        pending &= ~bit;
        if (s_node != NULL && s_state != TWAI_ERROR_BUS_OFF && slcan_tx_retry_allowed(s_tx_attempts[i])) {
            s_tx_attempts[i]++;
            if (twai_node_transmit(s_node, &s_tx_frames[i], 0) == ESP_OK) {
                continue;
            }
        }
        portENTER_CRITICAL(&s_lock);
        s_tx_busy &= ~bit;
        s_latched_flags |= SLCAN_FLAG_BUS_ERROR;
        portEXIT_CRITICAL(&s_lock);
    }
}

static uint8_t hal_status_flags(void *ctx)
{
    (void)ctx;
    portENTER_CRITICAL(&s_lock);
    uint8_t flags = s_latched_flags;
    s_latched_flags = 0;
    portEXIT_CRITICAL(&s_lock);
    switch (s_state) {
    case TWAI_ERROR_WARNING:
        flags |= SLCAN_FLAG_ERR_WARNING;
        break;
    case TWAI_ERROR_PASSIVE:
        flags |= SLCAN_FLAG_ERR_WARNING | SLCAN_FLAG_ERR_PASSIVE;
        break;
    case TWAI_ERROR_BUS_OFF:
        flags |= SLCAN_FLAG_ERR_WARNING | SLCAN_FLAG_ERR_PASSIVE | SLCAN_FLAG_BUS_ERROR;
        break;
    default:
        break;
    }
    return flags;
}

static void hal_write(void *ctx, const char *buf, size_t len)
{
    (void)ctx;
    usb_write(buf, len);
}

/* ------------------------------------------- Access for auto_mode.c ---- */

bool can_open(slcan_mode_t mode)
{
    return hal_open(NULL, mode, SLCAN_BITRATE);
}

void can_close(void)
{
    hal_close(NULL);
}

bool can_transmit(const slcan_frame_t *f)
{
    return slcan_tx_allowed(f) && hal_transmit(NULL, f);
}

void can_retry_pending(void)
{
    tx_retry_pending();
}

QueueHandle_t can_rx_queue(void)
{
    return s_rx_queue;
}

bool can_error_active(void)
{
    return s_node != NULL && s_state == TWAI_ERROR_ACTIVE;
}

bool can_bus_off(void)
{
    return s_state == TWAI_ERROR_BUS_OFF;
}

uint32_t can_rx_dropped(void)
{
    return s_rx_dropped;
}

/* Before sleep in bridge mode (computer gone, or XS): no more commands handled, CAN closed. The board
 * restarts on wake-up. */
static void bridge_park(void)
{
    vTaskSuspend(s_host_task);
    vTaskSuspend(s_bus_task);
    hal_close(NULL);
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
            hal_close(NULL);
            reset_info_mark_host_left();
            esp_restart();
        }
        tx_retry_pending();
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
        if (xQueueReceive(s_rx_queue, &item, portMAX_DELAY) != pdTRUE) {
            continue;
        }
        size_t used = 0;
        do {
            used += slcan_format_frame(&item.frame, s_slcan.timestamps, item.ts_ms, out + used, sizeof(out) - used);
        } while (sizeof(out) - used >= SLCAN_FRAME_MAX_TEXT && xQueueReceive(s_rx_queue, &item, 0) == pdTRUE);
        usb_write(out, used);
    }
}

void app_main(void)
{
    reset_info_start();
    board_early_init();

    s_rx_queue = xQueueCreate(RX_QUEUE_LEN, sizeof(rx_item_t));
    s_usb_lock = xSemaphoreCreateMutex();
    usb_serial_jtag_driver_config_t usb_cfg = {.tx_buffer_size = USB_TX_BUF, .rx_buffer_size = USB_RX_BUF};
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb_cfg));
    /* Reception taken over by host_task (see above). No transmission has
     * happened yet: the driver interrupt does not touch int_ena at the same
     * time; the critical section protects against the same core on principle. */
    portENTER_CRITICAL(&s_lock);
    usb_serial_jtag_ll_disable_intr_mask(USB_SERIAL_JTAG_INTR_SERIAL_OUT_RECV_PKT);
    portEXIT_CRITICAL(&s_lock);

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
