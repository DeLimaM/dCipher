/* Settings of the standalone recorder: the NVS bootstrap (tools/provision.py), completed by the last NAS settings. */
#include <stdio.h>
#include <string.h>

#include "auto_mode.h"
#include "board.h"
#include "nas_config.h"

#define NAMESPACE "voiture"

static void read_str(const char *key, char *out, size_t size)
{
    board_settings_get_str(NAMESPACE, key, out, size);
}

/* Last settings received from the NAS, on top of the bootstrap: extra networks, hotspot and Tailscale, transmissions
 * off. */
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
    cfg->poll = tcfg_transmission_allowed(cfg->poll, nas.poll);
    cfg->stopstart = tcfg_transmission_allowed(cfg->poll, nas.stopstart);
    snprintf(cfg->config_etag, sizeof(cfg->config_etag), "%s", nas.etag);
}

void auto_config_load(auto_config_t *cfg)
{
    memset(cfg, 0, sizeof(*cfg));
    board_settings_init();
    if (!board_settings_exist(NAMESPACE)) {
        return; /* not set yet: records, does not upload, does not transmit */
    }
    for (size_t i = 0; i < TN_MAX_NETWORKS; i++) {
        char ssid_key[8] = "ssid", pass_key[8] = "pass"; /* the first network keeps the original keys */
        if (i > 0) {
            snprintf(ssid_key, sizeof(ssid_key), "ssid%u", (unsigned)i);
            snprintf(pass_key, sizeof(pass_key), "pass%u", (unsigned)i);
        }
        auto_network_t *net = &cfg->net[cfg->net_count];
        read_str(ssid_key, net->ssid, sizeof(net->ssid));
        read_str(pass_key, net->pass, sizeof(net->pass));
        if (net->ssid[0] != '\0') {
            cfg->net_count++;
        }
    }
    read_str("token", cfg->token, sizeof(cfg->token));
    read_str("hs_ssid", cfg->hotspot.ssid, sizeof(cfg->hotspot.ssid));
    read_str("hs_pass", cfg->hotspot.pass, sizeof(cfg->hotspot.pass));
    read_str("ts_key", cfg->ts_key, sizeof(cfg->ts_key));
    read_str("ts_url", cfg->ts_url, sizeof(cfg->ts_url));
    uint8_t v = 0;
    cfg->poll = board_settings_get_u8(NAMESPACE, "poll", &v) && v == 1;
    cfg->stopstart = cfg->poll;
    apply_nas_config(cfg);
}
