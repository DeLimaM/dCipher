#include "link.h"

#include <string.h>

#include "buslink.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_now.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "key_bus.h"
#include "link_config.h"

static const char *TAG = "link";

static const uint8_t wican_mac[ESP_NOW_ETH_ALEN] = LINK_WICAN_MAC;
static const uint8_t secret[2 * ESP_NOW_KEY_LEN] = LINK_SECRET; /* primary master key, then the WiCAN's LMK */

static uint8_t own_mac[ESP_NOW_ETH_ALEN];

/* The key's bus task only (hooks). */
static bl_scan_t scan;
static uint8_t channel;
static uint32_t channel_errors;

static uint32_t now_ms(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000);
}

/* Wi-Fi task: copy and leave. Packets from anyone but the WiCAN are ignored. */
static void on_receive(const esp_now_recv_info_t *info, const uint8_t *data, int len)
{
    if (memcmp(info->src_addr, wican_mac, sizeof(wican_mac)) != 0 || len <= 0)
        return;
    key_bus_deliver(data, (size_t)len, info->rx_ctrl->channel);
}

/* Each turn of the bus task: the search moves the radio. A packet locks the WiCAN's channel, which it carries: it
 * may have been heard on a neighbouring one. The next turn puts the radio on it. */
static bool turn(uint32_t now)
{
    bool lost;
    uint8_t want = bl_scan_tick(&scan, now, &lost);
    if (want != channel) {
        if (esp_wifi_set_channel(want, WIFI_SECOND_CHAN_NONE) == ESP_OK)
            channel = want;
        else
            channel_errors++;
    }
    return lost;
}

static void heard(uint8_t on, uint32_t at_ms)
{
    bl_scan_heard(&scan, on, at_ms);
}

static void counters(probe_link *l)
{
    l->channel = scan.channel;
    l->locked = scan.locked;
    l->channel_errors = channel_errors;
    l->searches = scan.searches;
    l->sweeps = scan.sweeps;
    memcpy(l->mac, own_mac, sizeof(l->mac));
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
    if (!key_bus_open())
        return;
    bl_scan_init(&scan, now_ms());
    if (!wifi_start() || !espnow_start())
        return;
    static const key_bus_transport radio = {.turn = turn, .heard = heard, .counters = counters};
    key_bus_run(&radio, false);
    ESP_LOGI(TAG, "listening for %02x:%02x:%02x:%02x:%02x:%02x as %02x:%02x:%02x:%02x:%02x:%02x", wican_mac[0],
             wican_mac[1], wican_mac[2], wican_mac[3], wican_mac[4], wican_mac[5], own_mac[0], own_mac[1], own_mac[2],
             own_mac[3], own_mac[4], own_mac[5]);
}
