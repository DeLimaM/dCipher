#include "medianav_link.h"

#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

#include "auto_mode_internal.h"
#include "buslink.h"
#include "esp_heap_caps.h"
#include "esp_now.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

/* Below the recorder (8), above the network task (4). */
#define SENDER_PRIORITY 7
#define SENDER_IDLE_MS 5u
/* No send callback within this delay: counted as not acknowledged. */
#define SEND_TIMEOUT_MS 200u

static bl_tx_t *s_tx; /* in PSRAM: two packet buffers, kept out of the scarce internal RAM */
static SemaphoreHandle_t s_lock;
static SemaphoreHandle_t s_done;
static atomic_bool s_running;
static atomic_bool s_acked;

static uint32_t now32(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000);
}

/* Wi-Fi task: keep it short. */
static void on_sent(const esp_now_send_info_t *info, esp_now_send_status_t status)
{
    (void)info;
    atomic_store(&s_acked, status == ESP_NOW_SEND_SUCCESS);
    xSemaphoreGive(s_done);
}

static uint8_t *s_out; /* sender task only */

static void sender_task(void *arg)
{
    (void)arg;
    uint8_t *out = s_out;
    for (;;) {
        if (atomic_load(&am_park)) {
            vTaskSuspend(NULL); /* sleep: Wi-Fi stops next */
        }
        uint8_t channel = 0;
        wifi_second_chan_t second;
        esp_wifi_get_channel(&channel, &second);
        xSemaphoreTake(s_lock, portMAX_DELAY);
        size_t n = bl_tx_take(s_tx, now32(), channel, out);
        xSemaphoreGive(s_lock);
        if (n == 0) {
            vTaskDelay(pdMS_TO_TICKS(SENDER_IDLE_MS));
            continue;
        }
        xSemaphoreTake(s_done, 0); /* a late callback of the packet before */
        bool acked = esp_now_send(am_cfg.medianav_mac, out, n) == ESP_OK &&
                     xSemaphoreTake(s_done, pdMS_TO_TICKS(SEND_TIMEOUT_MS)) == pdTRUE && atomic_load(&s_acked);
        uint32_t t = now32();
        xSemaphoreTake(s_lock, portMAX_DELAY);
        bl_tx_result(s_tx, acked, t);
        xSemaphoreGive(s_lock);
    }
}

void medianav_link_start(void)
{
    if (!am_cfg.has_medianav) {
        return;
    }
    s_tx = heap_caps_calloc(1, sizeof(*s_tx), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    s_out = heap_caps_malloc(BL_PACKET_MAX, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    s_lock = xSemaphoreCreateMutex();
    s_done = xSemaphoreCreateBinary();
    if (s_tx == NULL || s_out == NULL || s_lock == NULL || s_done == NULL) {
        am_note_error("no memory for the MediaNav link");
        return;
    }
    bl_tx_init(s_tx, am_boot_id, now32());
    esp_now_peer_info_t peer = {.ifidx = WIFI_IF_STA, .channel = 0, .encrypt = true}; /* channel 0: the current one */
    memcpy(peer.peer_addr, am_cfg.medianav_mac, sizeof(peer.peer_addr));
    memcpy(peer.lmk, am_cfg.medianav_secret + ESP_NOW_KEY_LEN, ESP_NOW_KEY_LEN);
    if (esp_now_init() != ESP_OK || esp_now_set_pmk(am_cfg.medianav_secret) != ESP_OK ||
        esp_now_register_send_cb(on_sent) != ESP_OK || esp_now_add_peer(&peer) != ESP_OK) {
        am_note_error("ESP-NOW unavailable");
        return;
    }
    atomic_store(&s_running, true);
    /* Stack in PSRAM too: the task never touches the flash. */
    if (xTaskCreatePinnedToCoreWithCaps(sender_task, "medianav", 3072, NULL, SENDER_PRIORITY, NULL, 0,
                                        MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) != pdPASS) {
        atomic_store(&s_running, false);
        am_note_error("no memory for the MediaNav link");
    }
}

void medianav_link_frame(const tc_frame_t *f, uint64_t now_ms)
{
    if (!atomic_load(&s_running)) {
        return;
    }
    bl_frame_t b = {.id = (uint16_t)f->id, .dlc = f->dlc};
    memcpy(b.data, f->data, sizeof(b.data));
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bl_tx_frame(s_tx, &b, (uint32_t)now_ms);
    xSemaphoreGive(s_lock);
}

void medianav_link_tick(uint64_t now_ms)
{
    if (!atomic_load(&s_running)) {
        return;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bl_tx_tick(s_tx, (uint32_t)now_ms);
    xSemaphoreGive(s_lock);
}

bool medianav_link_present(void)
{
    if (!atomic_load(&s_running)) {
        return false;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bool present = bl_tx_present(s_tx, now32());
    xSemaphoreGive(s_lock);
    return present;
}

size_t medianav_link_status_json(char *out, size_t size)
{
    out[0] = '\0';
    if (!atomic_load(&s_running)) {
        return 0;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    uint32_t sent = s_tx->sent, failed = s_tx->failed, dropped = s_tx->dropped;
    bool present = bl_tx_present(s_tx, now32());
    xSemaphoreGive(s_lock);
    int n = snprintf(out, size,
                     ",\"medianav\":{\"present\":%s,\"sent\":%" PRIu32 ",\"failed\":%" PRIu32
                     ",\"dropped\":%" PRIu32 "}",
                     present ? "true" : "false", sent, failed, dropped);
    if (n <= 0 || (size_t)n >= size) {
        out[0] = '\0';
        return 0;
    }
    return (size_t)n;
}
