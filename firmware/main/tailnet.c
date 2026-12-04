#include "tailnet.h"

#ifdef DCIPHER_TAILNET

#include <stdio.h>
#include <string.h>

#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "microlink.h"
#include "nvs.h"
#include "tripnet.h"

#define TUNNEL_TIMEOUT_MS 15000u
#define POLL_MS 200u
#define RESTART_PAUSE_MS 1000u /* stopped tasks delete themselves: the idle task frees their stacks meanwhile */
#define RELAY_NAMESPACE "tailnet"
#define RELAY_KEY "derp"

static microlink_t *s_ml;
static const char *s_error = "Tailscale: not started";
static char s_detail[64];
static uint16_t s_relay;

/* Relay kept in NVS by an earlier start, TN_RELAY_DEFAULT if none. */
static uint16_t relay_load(void)
{
    nvs_handle_t h;
    uint16_t region = 0;
    if (nvs_open(RELAY_NAMESPACE, NVS_READONLY, &h) == ESP_OK) {
        nvs_get_u16(h, RELAY_KEY, &region);
        nvs_close(h);
    }
    return region != 0 ? region : TN_RELAY_DEFAULT;
}

static void relay_save(uint16_t region)
{
    nvs_handle_t h;
    if (nvs_open(RELAY_NAMESPACE, NVS_READWRITE, &h) == ESP_OK) {
        if (nvs_set_u16(h, RELAY_KEY, region) == ESP_OK) {
            nvs_commit(h);
        }
        nvs_close(h);
    }
}

/* http://100.99.89.56:30131 → address and port, in host order. */
static bool parse_url(const char *url, uint32_t *ip, uint16_t *port)
{
    char host[16];
    unsigned p;
    if (sscanf(url, "http://%15[0-9.]:%u", host, &p) != 2 || p == 0 || p > 65535u) {
        return false;
    }
    *ip = microlink_parse_ip(host);
    *port = (uint16_t)p;
    return *ip != 0;
}

bool tailnet_available(void)
{
    return true;
}

/* The NAS as MicroLink knows it: false if it has not (yet) received this peer from the Tailscale server. */
static bool find_nas(uint32_t ip, microlink_peer_info_t *info)
{
    int count = microlink_get_peer_count(s_ml);
    for (int i = 0; i < count; i++) {
        if (microlink_get_peer_info(s_ml, i, info) == ESP_OK && info->vpn_ip == ip) {
            return true;
        }
    }
    return false;
}

static void describe_failure(uint32_t ip)
{
    microlink_peer_info_t info;
    bool known = find_nas(ip, &info);
    const char *nas = !known ? "absent" : !info.online ? "offline" : info.direct_path ? "direct" : "relayed";
    snprintf(s_detail, sizeof(s_detail), "Tailscale: no tunnel (%d peers, NAS %s, relay %u/%u)",
             microlink_get_peer_count(s_ml), nas, (unsigned)s_relay, known ? (unsigned)info.derp_region : 0u);
    s_error = s_detail;
}

bool tailnet_wake(const char *url)
{
    uint32_t ip;
    uint16_t port;
    if (s_ml == NULL || !microlink_is_connected(s_ml) || !parse_url(url, &ip, &port)) {
        return false;
    }
    microlink_tcp_socket_t *sock = microlink_tcp_connect(s_ml, ip, port, TUNNEL_TIMEOUT_MS);
    if (sock == NULL) {
        return false;
    }
    microlink_tcp_close(sock);
    return true;
}

/* One start on s_relay. *nas_relay: the NAS's relay as MicroLink knows it at the end, 0 if unknown (read again after
 * the tunnel attempt: the peer list loaded from NVS at start can be one session old). */
static bool start_once(const char *auth_key, const char *url, uint32_t ip, uint32_t timeout_ms, uint16_t *nas_relay)
{
    *nas_relay = 0;
    ml_derp_region = s_relay;
    microlink_config_t cfg;
    memset(&cfg, 0, sizeof(cfg));
    cfg.auth_key = auth_key;
    cfg.device_name = "dcipher-board";
    cfg.enable_derp = true;
    cfg.enable_stun = true;
    cfg.enable_disco = true;
    cfg.max_peers = 4;
    cfg.priority_peer_ip = ip;
    s_ml = microlink_init(&cfg);
    if (s_ml == NULL || microlink_start(s_ml) != ESP_OK) {
        s_error = "Tailscale: cannot start";
        return false;
    }
    int64_t deadline = esp_timer_get_time() + (int64_t)timeout_ms * 1000;
    while (!microlink_is_connected(s_ml)) {
        if (microlink_get_state(s_ml) == ML_STATE_AUTH_FAILED) {
            s_error = "Tailscale: key refused or machine to approve";
            return false;
        }
        if (esp_timer_get_time() >= deadline) {
            s_error = "Tailscale: registration too long";
            return false;
        }
        vTaskDelay(pdMS_TO_TICKS(POLL_MS));
    }
    microlink_peer_info_t info;
    while (!find_nas(ip, &info) && esp_timer_get_time() < deadline) {
        vTaskDelay(pdMS_TO_TICKS(POLL_MS)); /* the peer list arrives after registration */
    }
    bool ok = tailnet_wake(url);
    if (!ok) {
        describe_failure(ip);
    }
    if (find_nas(ip, &info)) {
        *nas_relay = info.derp_region;
    }
    return ok;
}

bool tailnet_start(const char *auth_key, const char *url, uint32_t timeout_ms)
{
    uint32_t ip;
    uint16_t port;
    if (s_ml != NULL || !parse_url(url, &ip, &port)) {
        s_error = "Tailscale: invalid NAS address";
        return false;
    }
    s_relay = relay_load();
    uint16_t nas_relay;
    bool ok = start_once(auth_key, url, ip, timeout_ms, &nas_relay);
    uint16_t follow = tn_relay_follow(s_relay, nas_relay);
    if (follow == 0) {
        return ok;
    }
    relay_save(follow); /* the NAS's relay from now on, also when the tunnel held by chance (relay opened by the NAS) */
    if (ok) {
        return true;
    }
    tailnet_stop();
    vTaskDelay(pdMS_TO_TICKS(RESTART_PAUSE_MS));
    s_relay = follow;
    return start_once(auth_key, url, ip, timeout_ms, &nas_relay);
}

uint16_t tailnet_relay(void)
{
    return s_relay;
}

const char *tailnet_error(void)
{
    return s_error;
}

void tailnet_stop(void)
{
    if (s_ml != NULL) {
        microlink_stop(s_ml);
        microlink_destroy(s_ml); /* NULL or task still alive: handled by MicroLink */
        s_ml = NULL;
    }
}

#else

bool tailnet_available(void)
{
    return false;
}

bool tailnet_start(const char *auth_key, const char *url, uint32_t timeout_ms)
{
    (void)auth_key;
    (void)url;
    (void)timeout_ms;
    return false;
}

bool tailnet_wake(const char *url)
{
    (void)url;
    return false;
}

const char *tailnet_error(void)
{
    return "firmware without Tailscale";
}

uint16_t tailnet_relay(void)
{
    return 0;
}

void tailnet_stop(void)
{
}

#endif
