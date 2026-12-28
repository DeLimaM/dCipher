/*
 * The TWAI controller of the ESP32-S3, shared by the slcan bridge (main.c) and the standalone recorder (auto_mode.c):
 * open and close, transmission pool, interrupts, error state.
 *
 * - at boot and in listen-only mode, the TWAI does not drive its TX pin: it is forced high (recessive) as a plain GPIO;
 * - transceiver in standby when the CAN is closed;
 * - no automatic recovery after bus-off: the host must close then reopen;
 * - every transmission goes through slcan_tx_allowed (read-only), but the press of the Stop & Start button, which has
 *   its own guard (ss_press_allowed).
 */

#include <string.h>

#include "board.h"
#include "board_pins.h"
#include "esp_attr.h"
#include "esp_twai.h"
#include "esp_twai_onchip.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "slcan.h"
#include "stopstart.h"

/* 500 kbit/s bit set by hand: 80 MHz (APB) / 8 = 20 quanta of 100 ns, sample point after 1 + 16 quanta (85 %).
 * The driver's computation (esp_twai.c) gives the same bit but a SJW of 1 quantum (phase_seg2 / 2), too short to
 * follow the Sandero's bus: the TWAI loses sync and drops frames. SJW of 3 here (README.md, "Bit timing"). */
#define CAN_SAMPLE_POINT_PERMILL 850 /* base config required by the driver, replaced by CAN_TIMING afterwards */
static const twai_timing_advanced_config_t CAN_TIMING = {.brp = 8, .prop_seg = 0, .tseg_1 = 16, .tseg_2 = 3, .sjw = 3};
_Static_assert(SLCAN_BITRATE == 80000000u / (8u * (1u + 16u + 3u)), "CAN_TIMING assumes 500 kbit/s on the 80 MHz APB");
/* On the S3 (twai_hal_v1.c, v6.0.3), any value ≠ -1 means single shot: a lost
 * arbitration drops the frame. Attempts are therefore counted here
 * (SLCAN_TX_MAX_ATTEMPTS): -1 would repeat forever. */
#define CAN_TX_SINGLE_SHOT 0
/* A frame goes again for that long, enough for every attempt. Whoever retries may stop for a while (errors on the bus,
 * engine stopped): what the frame said then is no longer true, a press of a button least of all. */
#define TX_RETRY_MS 100u

#define TX_POOL_SIZE 8
#define TX_SLOT_WAIT_MS 20 /* maximum wait for a free slot */
#define RX_QUEUE_LEN 256

static twai_node_handle_t s_node;
static QueueHandle_t s_rx_queue;

/* The driver's TX queue keeps a pointer to the frame (no copy):
 * each frame lives in a pool slot until on_tx_done. */
static twai_frame_t s_tx_frames[TX_POOL_SIZE];
static uint8_t s_tx_data[TX_POOL_SIZE][8];
static uint32_t s_tx_busy;
static uint8_t s_tx_attempts[TX_POOL_SIZE];
static uint64_t s_tx_since_ms[TX_POOL_SIZE]; /* first attempt */
static volatile uint32_t s_tx_retry; /* failures reported by on_tx_done, handled by host_task */
static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;

static volatile twai_error_state_t s_state = TWAI_ERROR_ACTIVE;
static volatile uint8_t s_latched_flags;
static volatile uint32_t s_rx_dropped; /* RX queue full: frame lost */
static volatile uint32_t s_rx_count;   /* frames received, kept or not: bus activity for the sleep */

IRAM_ATTR void board_can_latch_flag(uint8_t flag)
{
    portENTER_CRITICAL_SAFE(&s_lock);
    s_latched_flags |= flag;
    portEXIT_CRITICAL_SAFE(&s_lock);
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
    s_rx_count++;
    board_can_rx_t item = {0};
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
        board_can_latch_flag(SLCAN_FLAG_DATA_OVERRUN);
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

/* --------------------------------------------------------- controller ---- */

static bool node_open(slcan_mode_t mode, uint32_t bitrate)
{
    bool listen = (mode == SLCAN_MODE_LISTEN_ONLY);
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

static void node_close(void)
{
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

/* The only first transmission to the TWAI (retries resend a frame that went through here). Called by the two functions
 * that hold a guard, and by nothing else. */
static bool node_transmit(const slcan_frame_t *f)
{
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
    s_tx_since_ms[slot] = board_now_ms();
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
        if (s_node != NULL && s_state != TWAI_ERROR_BUS_OFF && slcan_tx_retry_allowed(s_tx_attempts[i]) &&
            board_now_ms() - s_tx_since_ms[i] < TX_RETRY_MS) {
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

static uint8_t node_status_flags(void)
{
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

/* ---------------------------------------------------------------- API ---- */

void board_can_init(void)
{
    s_rx_queue = xQueueCreate(RX_QUEUE_LEN, sizeof(board_can_rx_t));
}

bool board_can_open(slcan_mode_t mode)
{
    return node_open(mode, SLCAN_BITRATE);
}

void board_can_close(void)
{
    node_close();
}

bool board_can_transmit(const slcan_frame_t *f)
{
    return slcan_tx_allowed(f) && node_transmit(f);
}

bool board_can_press_stopstart(const tc_frame_t *f, const tc_frame_t *received)
{
    static bool pressed;
    static uint64_t pressed_ms;
    uint64_t now = board_now_ms();
    if (!ss_press_allowed(f, received) || (pressed && now - pressed_ms < SS_MIN_GAP_MS)) {
        return false;
    }
    pressed = true;
    pressed_ms = now;
    slcan_frame_t frame = {.id = f->id, .dlc = f->dlc};
    memcpy(frame.data, f->data, sizeof(frame.data));
    return node_transmit(&frame);
}

void board_can_retry_pending(void)
{
    tx_retry_pending();
}

uint8_t board_can_status_flags(void)
{
    return node_status_flags();
}

QueueHandle_t board_can_rx_queue(void)
{
    return s_rx_queue;
}

bool board_can_error_active(void)
{
    return s_node != NULL && s_state == TWAI_ERROR_ACTIVE;
}

bool board_can_bus_off(void)
{
    return s_state == TWAI_ERROR_BUS_OFF;
}

uint32_t board_can_rx_dropped(void)
{
    return s_rx_dropped;
}

uint32_t board_can_rx_count(void)
{
    return s_rx_count;
}
