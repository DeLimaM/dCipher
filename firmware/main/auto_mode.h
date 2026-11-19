#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "board.h"
#include "tripconf.h"
#include "tripnet.h"

/* No spaces (XI line of the USB service). The suffix identifies the board in trip headers. */
#define FW_VERSION "auto-26" BOARD_FW_SUFFIX

typedef tcfg_network_t auto_network_t;

/* Settings read from NVS ("voiture" namespace): the bootstrap written by tools/provision.py, completed by the last
 * settings received from the NAS (nas_config.h, tripconf.h). url, token and the provisioned networks only come from
 * the provisioning; poll is the provisioned value, which the NAS can only turn off. */
typedef struct {
    auto_network_t net[TN_MAX_NETWORKS]; /* known networks, the strongest visible one is joined */
    size_t net_count;
    char url[96];   /* e.g. http://192.168.1.161:30131 */
    char token[80];
    auto_network_t hotspot; /* phone hotspot: comes before net[], through Tailscale */
    char ts_key[128];       /* Tailscale auth key */
    char ts_url[96];        /* the NAS on the tailnet, e.g. http://100.99.89.56:30131 */
    bool poll;      /* false (default): listen-only, nothing is transmitted on the bus */
    bool bench;     /* simulated trip, CAN never opened: to exercise flash, Wi-Fi and upload on the bench */
    char config_etag[TCFG_ETAG_SIZE]; /* NAS settings applied at this boot, empty if none */
} auto_config_t;

void auto_config_load(auto_config_t *cfg);
/* watch_host: a computer plugged in along the way (tn_host_switch_due) closes the capture and restarts the board,
 * which then picks the slcan bridge. host_armed: false if this boot already follows a switch the bridge missed. */
void auto_mode_start(const auto_config_t *cfg, bool watch_host, bool host_armed);
/* Before sleep (sleep_mode.c): capture closed and written, CAN closed, LED off, Wi-Fi off, tasks stopped. */
void auto_mode_park(void);
/* Once at boot: true if the board just restarted for a computer. The mark is cleared. */
bool auto_host_restart_marked(void);
