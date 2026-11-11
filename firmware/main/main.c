/*
 * Pont slcan USB ↔ CAN pour Waveshare ESP32-S3-RS485-CAN et WiCAN Pro (board.h).
 *
 * - USB : périphérique USB-Serial-JTAG natif du S3 (/dev/ttyACM* côté Linux),
 *   utilisé en exclusivité par slcan (console renvoyée sur l'UART0).
 * - CAN : contrôleur TWAI, broches et transceiver selon la carte (board.h).
 *
 * Au démarrage, deux usages exclusifs (README, « Enregistrement autonome ») :
 * - carte branchée à un ordinateur (USB actif) : pont slcan, comme avant ;
 * - sinon (bornier 12 V, chargeur USB) : enregistreur autonome, auto_mode.c.
 *
 * Sécurité :
 * - au démarrage et en écoute seule, le TWAI ne pilote pas sa broche TX : elle
 *   est forcée au niveau haut (récessif) en GPIO simple ;
 * - transceiver en veille quand le CAN est fermé, s'il a une broche de veille ;
 * - pas de reprise automatique après bus-off : l'hôte doit fermer puis rouvrir ;
 * - la garde « lecture seule » de slcan_tx_allowed filtre toute émission.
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
#include "sleep_mode.h"
#include "status_led.h"
#include "can_node.h"
#include "esp_attr.h"
#include "esp_timer.h"
#include "hal/usb_serial_jtag_ll.h"
#include "slcan.h"

/* Bit à 500 kbit/s posé à la main : 80 MHz (APB) / 8 = 20 quanta de 100 ns, échantillon après 1 + 16 quanta (85 %).
 * Le calcul du pilote (esp_twai.c) donne le même bit mais un SJW de 1 quantum (phase_seg2 / 2) : sur la Sandero, le
 * WiCAN décrochait alors des centaines de fois par seconde et perdait 4 à 5 % des trames, en écoute seule. Avec un SJW
 * de 3 : aucune erreur, aucune perte (mesuré le 11/11, SJW 1 / 3 / 1 sur le même bus). Le 87,5 % demandé avant
 * n'était pas tenu (85 % réels). */
#define CAN_SAMPLE_POINT_PERMILL 850 /* config. de base exigée par le pilote, remplacée par CAN_TIMING ensuite */
static const twai_timing_advanced_config_t CAN_TIMING = {.brp = 8, .prop_seg = 0, .tseg_1 = 16, .tseg_2 = 3, .sjw = 3};
_Static_assert(SLCAN_BITRATE == 80000000u / (8u * (1u + 16u + 3u)), "CAN_TIMING suppose 500 kbit/s sur l'APB à 80 MHz");
/* Sur le S3 (twai_hal_v1.c, v6.0.3), toute valeur ≠ -1 veut dire tir unique : une
 * perte d'arbitrage abandonne la trame. Les tentatives sont donc comptées ici
 * (SLCAN_TX_MAX_ATTEMPTS) : -1 répéterait à l'infini. */
#define CAN_TX_SINGLE_SHOT 0

#define TX_POOL_SIZE 8
#define TX_SLOT_WAIT_MS 20 /* attente max d'un emplacement libre */
#define RX_QUEUE_LEN 256
#define USB_RX_BUF 1024
#define USB_TX_BUF 4096
#define USB_WRITE_TIMEOUT pdMS_TO_TICKS(20)
#define USB_SERVICE_TIMEOUT pdMS_TO_TICKS(1000)
#define USB_SERVICE_CHUNK 1024u
#define RX_BATCH_BYTES 512

#define USB_DETECT_MS 1500 /* délai pour voir les trames de début de trame USB d'un ordinateur */

static twai_node_handle_t s_node;
static QueueHandle_t s_rx_queue;
static SemaphoreHandle_t s_usb_lock;
static slcan_t s_slcan;
static TaskHandle_t s_bus_task, s_host_task;

/* La file d'émission du pilote garde un pointeur vers la trame (pas de copie) :
 * chaque trame vit dans un emplacement du pool jusqu'à on_tx_done. */
static twai_frame_t s_tx_frames[TX_POOL_SIZE];
static uint8_t s_tx_data[TX_POOL_SIZE][8];
static uint32_t s_tx_busy;
static uint8_t s_tx_attempts[TX_POOL_SIZE];
static volatile uint32_t s_tx_retry; /* échecs signalés par on_tx_done, repris par host_task */
static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;

static volatile twai_error_state_t s_state = TWAI_ERROR_ACTIVE;
static volatile uint8_t s_latched_flags;
static volatile uint32_t s_rx_dropped; /* file de réception pleine : trame perdue */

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
        latch_flag(SLCAN_FLAG_DATA_OVERRUN); /* hôte absent ou trop lent */
    }
}

/* Commandes de service : des Mo à envoyer, l'hôte lit au fil de l'eau. On attend, sans perte ; hôte parti : on abandonne. */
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

/* ------------------------------------------------------- Callbacks ISR ---- */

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
    item.ts_ms = (uint16_t)(rx.header.timestamp % 60000u); /* base de temps : 1 kHz */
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
            s_tx_retry |= (1u << idx); /* l'emplacement reste occupé jusqu'à la reprise */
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
                /* écoute seule : le TWAI ne reçoit même pas la broche TX */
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
    /* En écoute seule, la broche TX reste le GPIO simple au niveau haut posé au
     * démarrage ou à la dernière fermeture : rien à faire. */
    board_transceiver(true);
    status_led_can_open(true);
    return true;
}

static void hal_close(void *ctx)
{
    (void)ctx;
    status_led_can_open(false);
    board_transceiver(false); /* bus relâché avant que le TWAI ne lâche sa broche TX */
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
    /* Pool plein : on patiente au lieu de refuser. Le pilote noyau slcan
     * ignore les BELL, un refus serait une trame perdue en silence ; pendant
     * l'attente, la FIFO USB n'est plus lue et l'hôte est freiné (NAK). */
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
        return false; /* bus bloqué : plus de 20 ms sans libération */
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
 * Réémet les trames en échec (arbitrage perdu le plus souvent : nos 0x7xx sont
 * les moins prioritaires du bus). Appelée par host_task seule, comme l'ouverture
 * et la fermeture : s_node ne peut pas disparaître pendant la reprise. Le bus
 * n'est signalé en erreur que si la trame est définitivement perdue.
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

/* ------------------------------------------- Accès pour auto_mode.c ---- */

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

/* Avant la veille en mode pont (ordinateur parti, ou XS) : plus aucune commande traitée, CAN fermé. La carte
 * redémarre au réveil. */
static void bridge_park(void)
{
    vTaskSuspend(s_host_task);
    vTaskSuspend(s_bus_task);
    hal_close(NULL);
    status_led_park();
}

/* ---------------------------------------------------------- Tâches ---- */

/*
 * Réception sans perte. Le pilote ESP-IDF vide la FIFO USB dans son
 * interruption et jette le paquet si son tampon est plein (retour de
 * xRingbufferSendFromISR ignoré, usb_serial_jtag.c v6.0.3) : une rafale de
 * l'hôte perdait des commandes, et deux fragments de lignes pouvaient se
 * recoller (mesuré le 03/11/2026 : 33 commandes sur 200 perdues).
 * Ici l'interruption de réception est coupée et la FIFO n'est lue qu'au
 * rythme du traitement : FIFO pleine → le matériel répond NAK et l'hôte
 * patiente (contrôle de flux USB). Latence ajoutée : 1 ms au plus.
 */
static void host_task(void *arg)
{
    (void)arg;
    uint8_t buf[64];
    int n;
    /* Octets éventuellement captés par le pilote avant la coupure. */
    while ((n = usb_serial_jtag_read_bytes(buf, sizeof(buf), 0)) > 0) {
        slcan_feed(&s_slcan, buf, (size_t)n);
    }
    for (;;) {
        tx_retry_pending();
        uint32_t got = usb_serial_jtag_ll_read_rxfifo(buf, sizeof(buf));
        if (got == 0) {
            vTaskDelay(1);
            continue;
        }
        slcan_feed(&s_slcan, buf, got);
    }
}

/* Regroupe les trames reçues en blocs pour limiter le nombre d'écritures USB. */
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
    board_early_init();

    s_rx_queue = xQueueCreate(RX_QUEUE_LEN, sizeof(rx_item_t));
    s_usb_lock = xSemaphoreCreateMutex();
    usb_serial_jtag_driver_config_t usb_cfg = {.tx_buffer_size = USB_TX_BUF, .rx_buffer_size = USB_RX_BUF};
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb_cfg));
    /* Réception reprise par host_task (voir plus haut). Aucune émission n'a
     * encore eu lieu : l'interruption du pilote ne touche pas int_ena en même
     * temps ; la section critique protège du même cœur par principe. */
    portENTER_CRITICAL(&s_lock);
    usb_serial_jtag_ll_disable_intr_mask(USB_SERIAL_JTAG_INTR_SERIAL_OUT_RECV_PKT);
    portEXIT_CRITICAL(&s_lock);

    /* Configuration lue avant tout : le mode banc force l'enregistreur même branché à un ordinateur. */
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
        /* Ordinateur branché plus tard : bascule en pont par redémarrage, sauf au banc (il force l'enregistreur, ce
         * serait une boucle) et si ce démarrage-ci vient déjà d'une bascule ratée. */
        auto_mode_start(&cfg, !cfg.bench && !host_retried);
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
