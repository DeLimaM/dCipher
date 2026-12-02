#include "link.h"

#include <stdatomic.h>
#include <string.h>

#include "buslink.h"
#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_now.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "link_config.h"

#define QUEUE_PACKETS 8
#define TICK_MS 20
#define LINK_CORE 1
#define LINK_PRIORITY 4

static const char *TAG = "link";

static const uint8_t wican_mac[ESP_NOW_ETH_ALEN] = LINK_WICAN_MAC;
static const uint8_t secret[2 * ESP_NOW_KEY_LEN] = LINK_SECRET; /* primary master key, then the WiCAN's LMK */

typedef struct {
    uint16_t len;
    uint8_t channel;
    uint32_t at_ms;
    uint8_t data[BL_PACKET_MAX];
} packet;

static QueueHandle_t queue;
static atomic_uint saves, queue_full, oversize;
static uint32_t channel_errors; /* link task only */
static uint8_t own_mac[ESP_NOW_ETH_ALEN];

/* Link task only. */
static bl_rx_t rx;
static bl_scan_t scan;

static probe_link shared;
static portMUX_TYPE shared_lock = portMUX_INITIALIZER_UNLOCKED;

static uint32_t now_ms(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000);
}

/* Wi-Fi task: copy and leave. Packets from anyone but the WiCAN are ignored. */
static void on_receive(const esp_now_recv_info_t *info, const uint8_t *data, int len)
{
    static packet p; /* the Wi-Fi task is the only caller */
    if (memcmp(info->src_addr, wican_mac, sizeof(wican_mac)) != 0 || len <= 0)
        return;
    if (len > (int)BL_PACKET_MAX) {
        atomic_fetch_add(&oversize, 1);
        return;
    }
    p.len = (uint16_t)len;
    p.channel = info->rx_ctrl->channel;
    p.at_ms = now_ms();
    memcpy(p.data, data, (size_t)len);
    if (xQueueSend(queue, &p, 0) != pdTRUE)
        atomic_fetch_add(&queue_full, 1);
}

static void publish(void)
{
    probe_link l = {
        .channel = scan.channel,
        .locked = scan.locked,
        .packets = rx.packets,
        .probes = rx.probes,
        .frames = rx.frames,
        .lost_packets = rx.lost_packets,
        .lost_frames = rx.lost_frames,
        .lost_frames_saving = rx.lost_frames_saving,
        .restarts = rx.restarts,
        .stale = rx.stale,
        .bad = rx.bad + atomic_load(&oversize),
        .queue_full = atomic_load(&queue_full),
        .channel_errors = channel_errors,
        .gap_max_ms = rx.gap_max_ms,
        .last_packet_ms = rx.last_ms,
        .searches = scan.searches,
        .sweeps = scan.sweeps,
    };
    memcpy(l.mac, own_mac, sizeof(l.mac));
    taskENTER_CRITICAL(&shared_lock);
    shared = l;
    taskEXIT_CRITICAL(&shared_lock);
}

static void link_task(void *argument)
{
    (void)argument;
    static packet p;
    uint8_t channel = 0;
    unsigned seen_saves = 0;
    for (;;) {
        bool lost;
        uint8_t want = bl_scan_tick(&scan, now_ms(), &lost);
        if (lost)
            bl_rx_unsync(&rx);
        if (want != channel) {
            if (esp_wifi_set_channel(want, WIFI_SECOND_CHAN_NONE) == ESP_OK)
                channel = want;
            else
                channel_errors++;
        }
        /* A packet locks the WiCAN's channel, which it carries: it may have been heard on a neighbouring one. The next
         * turn puts the radio on it. */
        if (xQueueReceive(queue, &p, pdMS_TO_TICKS(TICK_MS)) == pdTRUE) {
            unsigned s = atomic_load(&saves);
            bl_header_t h;
            if (bl_rx_packet(&rx, p.data, p.len, p.at_ms, s != seen_saves, &h)) {
                bool sent_on = h.channel >= BL_CHANNEL_FIRST && h.channel <= BL_CHANNEL_LAST;
                bl_scan_heard(&scan, sent_on ? h.channel : p.channel, p.at_ms);
            }
            seen_saves = s;
        }
        publish();
    }
}

static bool wifi_start(void)
{
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    esp_err_t err = esp_netif_init();
    if (err == ESP_OK)
        err = esp_event_loop_create_default();
    if (err == ESP_OK)
        err = esp_wifi_init(&init);
    if (err == ESP_OK)
        err = esp_wifi_set_storage(WIFI_STORAGE_RAM);
    if (err == ESP_OK)
        err = esp_wifi_set_mode(WIFI_MODE_STA);
    /* France: channels 1 to 13, whatever the default (world safe, 1 to 11). */
    wifi_country_t country = {.cc = "FR", .schan = 1, .nchan = 13, .policy = WIFI_COUNTRY_POLICY_MANUAL};
    if (err == ESP_OK)
        err = esp_wifi_set_country(&country);
    if (err == ESP_OK)
        err = esp_wifi_start();
    if (err == ESP_OK)
        err = esp_wifi_set_ps(WIFI_PS_NONE); /* always listening: power comes from the unit's USB */
    if (err == ESP_OK)
        err = esp_wifi_get_mac(WIFI_IF_STA, own_mac);
    if (err != ESP_OK)
        ESP_LOGE(TAG, "Wi-Fi: %s", esp_err_to_name(err));
    return err == ESP_OK;
}

static bool espnow_start(void)
{
    esp_now_peer_info_t peer = {.ifidx = WIFI_IF_STA, .channel = 0, .encrypt = true};
    memcpy(peer.peer_addr, wican_mac, sizeof(wican_mac));
    memcpy(peer.lmk, secret + ESP_NOW_KEY_LEN, ESP_NOW_KEY_LEN);
    esp_err_t err = esp_now_init();
    if (err == ESP_OK)
        err = esp_now_set_pmk(secret);
    if (err == ESP_OK)
        err = esp_now_add_peer(&peer);
    if (err == ESP_OK)
        err = esp_now_register_recv_cb(on_receive);
    if (err != ESP_OK)
        ESP_LOGE(TAG, "ESP-NOW: %s", esp_err_to_name(err));
    return err == ESP_OK;
}

void link_start(void)
{
    queue = xQueueCreateWithCaps(QUEUE_PACKETS, sizeof(packet), MALLOC_CAP_SPIRAM);
    if (queue == NULL) {
        ESP_LOGE(TAG, "no memory for the queue: no link");
        return;
    }
    bl_rx_init(&rx);
    bl_scan_init(&scan, now_ms());
    if (!wifi_start() || !espnow_start())
        return;
    publish();
    if (xTaskCreatePinnedToCore(link_task, "link", 4096, NULL, LINK_PRIORITY, NULL, LINK_CORE) != pdPASS)
        ESP_LOGE(TAG, "no memory for the task: no link");
    ESP_LOGI(TAG, "listening for %02x:%02x:%02x:%02x:%02x:%02x as %02x:%02x:%02x:%02x:%02x:%02x", wican_mac[0],
             wican_mac[1], wican_mac[2], wican_mac[3], wican_mac[4], wican_mac[5], own_mac[0], own_mac[1], own_mac[2],
             own_mac[3], own_mac[4], own_mac[5]);
}

void link_snapshot(probe_link *out)
{
    taskENTER_CRITICAL(&shared_lock);
    *out = shared;
    taskEXIT_CRITICAL(&shared_lock);
}

void link_saved(void)
{
    atomic_fetch_add(&saves, 1);
}
