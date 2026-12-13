/*
 * The part of MicroLink (the board's Tailscale client) that board_tunnel.c calls, with the real names, types and fields;
 * implemented by sim_net.c over the simulated Wi-Fi.
 */
#pragma once

#include "sim_idf.h"

typedef struct microlink_s microlink_t;

typedef struct {
    const char *auth_key;
    const char *device_name;
    bool enable_derp;
    bool enable_stun;
    bool enable_disco;
    uint8_t max_peers;
    int8_t wifi_tx_power_dbm;
    uint32_t priority_peer_ip;
    uint32_t disco_heartbeat_ms;
    uint32_t stun_interval_ms;
    uint32_t ctrl_watchdog_ms;
} microlink_config_t;

typedef struct {
    uint32_t vpn_ip;
    char hostname[64];
    uint8_t public_key[32];
    bool online;
    bool direct_path;
    uint16_t derp_region;
} microlink_peer_info_t;

extern uint16_t ml_derp_region;

typedef enum {
    ML_STATE_IDLE = 0,
    ML_STATE_WIFI_WAIT,
    ML_STATE_CONNECTING,
    ML_STATE_REGISTERING,
    ML_STATE_CONNECTED,
    ML_STATE_RECONNECTING,
    ML_STATE_ERROR,
    ML_STATE_AUTH_FAILED,
} microlink_state_t;

typedef struct microlink_tcp_socket microlink_tcp_socket_t;

microlink_t *microlink_init(const microlink_config_t *config);
esp_err_t microlink_start(microlink_t *ml);
esp_err_t microlink_stop(microlink_t *ml);
void microlink_destroy(microlink_t *ml);
microlink_state_t microlink_get_state(const microlink_t *ml);
bool microlink_is_connected(const microlink_t *ml);
int microlink_get_peer_count(const microlink_t *ml);
esp_err_t microlink_get_peer_info(const microlink_t *ml, int index, microlink_peer_info_t *info);
uint32_t microlink_parse_ip(const char *ip_str);
microlink_tcp_socket_t *microlink_tcp_connect(microlink_t *ml, uint32_t dest_ip, uint16_t dest_port,
                                              uint32_t timeout_ms);
void microlink_tcp_close(microlink_tcp_socket_t *sock);
