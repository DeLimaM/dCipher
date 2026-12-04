#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "board.h"
#include "esp_app_desc.h"
#include "tripconf.h"
#include "tripnet.h"

/* PROJECT_VER of firmware/CMakeLists.txt, read from the running image. */
#define FW_VERSION (esp_app_get_description()->version)

typedef tcfg_network_t auto_network_t;

/* Settings read from NVS ("voiture" namespace): the bootstrap written by tools/provision.py, completed by the last
 * settings received from the NAS (nas_config.h, tripconf.h). url, token and the provisioned networks only come from
 * the provisioning; poll is the provisioned value, which the NAS can only turn off. */
typedef struct {
    auto_network_t net[TN_MAX_NETWORKS]; /* known networks, the strongest visible one is joined */
    size_t net_count;
    char url[96];   /* e.g. http://192.168.1.161:30131 */
    char token[80];
    auto_network_t hotspot; /* phone hotspot: joined like net[] (tcfg_link_list), through Tailscale only */
    char ts_key[128];       /* Tailscale auth key */
    char ts_url[96];        /* the NAS on the tailnet, e.g. http://100.99.89.56:30131 */
    bool poll;      /* false (default): listen-only, nothing is transmitted on the bus */
    bool bench;     /* simulated trip, CAN never opened: to exercise flash, Wi-Fi and upload on the bench */
    char config_etag[TCFG_ETAG_SIZE]; /* NAS settings applied at this boot, empty if none */
    bool has_medianav;                /* the MediaNav key the raw bus goes to (medianav_link.h), NAS settings only */
    uint8_t medianav_mac[TCFG_MAC_SIZE];
    uint8_t medianav_secret[TCFG_SECRET_SIZE]; /* ESP-NOW primary master key, then the key's local master key */
} auto_config_t;

void auto_config_load(auto_config_t *cfg);
/* watch_host: a computer plugged in along the way (tn_host_switch_due) closes the capture and restarts the board,
 * which then picks the slcan bridge. host_armed: false if this boot already follows a switch the bridge missed. */
void auto_mode_start(const auto_config_t *cfg, bool watch_host, bool host_armed);
/* Before sleep (sleep_mode.c): capture closed and written, CAN closed, LED off, Wi-Fi off, tasks stopped. */
void auto_mode_park(void);
/* Once at boot: true if the board just restarted for a computer. The mark is cleared. */
bool auto_host_restart_marked(void);
