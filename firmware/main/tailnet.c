#include "tailnet.h"

#ifdef DCIPHER_TAILNET

#include <stdio.h>
#include <string.h>

#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "microlink.h"

#define TUNNEL_TIMEOUT_MS 15000u
#define POLL_MS 200u

static microlink_t *s_ml;
static const char *s_error = "Tailscale : pas démarré";
static char s_detail[64];

/* http://100.99.89.56:30131 → adresse et port, en ordre hôte. */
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

/* Le NAS tel que MicroLink le connaît : faux s'il n'a pas (encore) reçu ce pair du serveur Tailscale. */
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
    const char *nas = !find_nas(ip, &info) ? "absent" : !info.online ? "hors ligne" : info.direct_path ? "direct" : "relais";
    snprintf(s_detail, sizeof(s_detail), "Tailscale : pas de tunnel (%d pairs, NAS %s)", microlink_get_peer_count(s_ml), nas);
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

bool tailnet_start(const char *auth_key, const char *url, uint32_t timeout_ms)
{
    uint32_t ip;
    uint16_t port;
    if (s_ml != NULL || !parse_url(url, &ip, &port)) {
        s_error = "Tailscale : adresse du NAS invalide";
        return false;
    }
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
        s_error = "Tailscale : démarrage impossible";
        return false;
    }
    int64_t deadline = esp_timer_get_time() + (int64_t)timeout_ms * 1000;
    while (!microlink_is_connected(s_ml)) {
        if (microlink_get_state(s_ml) == ML_STATE_AUTH_FAILED) {
            s_error = "Tailscale : clé refusée ou machine à approuver";
            return false;
        }
        if (esp_timer_get_time() >= deadline) {
            s_error = "Tailscale : inscription trop longue";
            return false;
        }
        vTaskDelay(pdMS_TO_TICKS(POLL_MS));
    }
    microlink_peer_info_t info;
    while (!find_nas(ip, &info) && esp_timer_get_time() < deadline) {
        vTaskDelay(pdMS_TO_TICKS(POLL_MS)); /* la liste des pairs arrive après l'inscription */
    }
    if (!tailnet_wake(url)) {
        describe_failure(ip);
        return false;
    }
    return true;
}

const char *tailnet_error(void)
{
    return s_error;
}

void tailnet_stop(void)
{
    if (s_ml != NULL) {
        microlink_stop(s_ml);
        microlink_destroy(s_ml); /* NULL ou tâche encore vivante : gérés par MicroLink */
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
    return "firmware sans Tailscale";
}

void tailnet_stop(void)
{
}

#endif
