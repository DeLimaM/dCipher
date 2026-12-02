/* Settings of the standalone recorder: the NVS bootstrap (tools/provision.py), completed by the last NAS settings. */
#include <stdio.h>
#include <string.h>

#include "auto_mode.h"
#include "nas_config.h"
#include "nvs.h"
#include "nvs_flash.h"

static void read_str(nvs_handle_t h, const char *key, char *out, size_t size)
{
    size_t len = size;
    if (nvs_get_str(h, key, out, &len) != ESP_OK) {
        out[0] = '\0';
    }
}

/* Last settings received from the NAS, on top of the bootstrap: extra networks, hotspot and Tailscale, polling off,
 * the MediaNav key. */
static void apply_nas_config(auto_config_t *cfg)
{
    static tcfg_t nas;
    if (!nas_config_load(&nas)) {
        return;
    }
    cfg->net_count = tcfg_merge_networks(cfg->net, cfg->net_count, nas.net, nas.net_count);
    if (nas.has_hotspot) {
        cfg->hotspot = nas.hotspot;
        snprintf(cfg->ts_url, sizeof(cfg->ts_url), "%s", nas.ts_url);
        snprintf(cfg->ts_key, sizeof(cfg->ts_key), "%s", nas.ts_key);
    }
    cfg->poll = tcfg_poll_allowed(cfg->poll, nas.poll);
    cfg->has_medianav = nas.has_medianav;
    memcpy(cfg->medianav_mac, nas.medianav_mac, sizeof(cfg->medianav_mac));
    memcpy(cfg->medianav_secret, nas.medianav_secret, sizeof(cfg->medianav_secret));
    snprintf(cfg->config_etag, sizeof(cfg->config_etag), "%s", nas.etag);
}

void auto_config_load(auto_config_t *cfg)
{
    memset(cfg, 0, sizeof(*cfg));
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }
    nvs_handle_t h;
    if (nvs_open("voiture", NVS_READONLY, &h) != ESP_OK) {
        return; /* not set yet: records, does not upload, does not transmit */
    }
    for (size_t i = 0; i < TN_MAX_NETWORKS; i++) {
        char ssid_key[8] = "ssid", pass_key[8] = "pass"; /* the first network keeps the original keys */
        if (i > 0) {
            snprintf(ssid_key, sizeof(ssid_key), "ssid%u", (unsigned)i);
            snprintf(pass_key, sizeof(pass_key), "pass%u", (unsigned)i);
        }
        auto_network_t *net = &cfg->net[cfg->net_count];
        read_str(h, ssid_key, net->ssid, sizeof(net->ssid));
        read_str(h, pass_key, net->pass, sizeof(net->pass));
        if (net->ssid[0] != '\0') {
            cfg->net_count++;
        }
    }
    read_str(h, "url", cfg->url, sizeof(cfg->url));
    read_str(h, "token", cfg->token, sizeof(cfg->token));
    read_str(h, "hs_ssid", cfg->hotspot.ssid, sizeof(cfg->hotspot.ssid));
    read_str(h, "hs_pass", cfg->hotspot.pass, sizeof(cfg->hotspot.pass));
    read_str(h, "ts_key", cfg->ts_key, sizeof(cfg->ts_key));
    read_str(h, "ts_url", cfg->ts_url, sizeof(cfg->ts_url));
    uint8_t v = 0;
    cfg->poll = nvs_get_u8(h, "poll", &v) == ESP_OK && v == 1;
    v = 0;
    cfg->bench = nvs_get_u8(h, "bench", &v) == ESP_OK && v == 1;
    nvs_close(h);
    apply_nas_config(cfg);
}
