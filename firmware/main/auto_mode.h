#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "board.h"
#include "tripconf.h"
#include "tripnet.h"

/* PROJECT_VER of firmware/CMakeLists.txt, read from the running image. */
#define FW_VERSION (board_firmware_version())

typedef tcfg_network_t auto_network_t;

/* Settings read from NVS ("voiture" namespace): the bootstrap written by tools/provision.py, completed by the last
 * settings received from the NAS (nas_config.h, tripconf.h). The token and the provisioned networks only come from
 * the provisioning; poll is the provisioned value, which the NAS can only turn off. */
typedef struct {
    auto_network_t net[TN_MAX_NETWORKS]; /* known networks, the strongest visible one is joined */
    size_t net_count;
    char token[80];
    auto_network_t hotspot; /* phone hotspot: joined like net[] (tcfg_link_list) */
    char ts_key[128];       /* Tailscale auth key */
    char ts_url[96];        /* the NAS on the tailnet, e.g. http://100.99.89.56:30131 */
    bool poll;      /* false (default): listen-only, nothing is transmitted on the bus */
    bool stopstart; /* Stop & Start turned off once per ignition cycle (stopstart.h); never without poll */
    char config_etag[TCFG_ETAG_SIZE]; /* NAS settings applied at this boot, empty if none */
} auto_config_t;

void auto_config_load(auto_config_t *cfg);
/* The recorder and the MediaNav key (medianav_key.h). The laptop's request for the bridge (tripusb.h) closes the
 * capture and restarts the board into the slcan bridge. */
void auto_mode_start(const auto_config_t *cfg);
/* Before sleep (sleep_mode.c): capture closed and written, CAN closed, LED off, Wi-Fi off, tasks stopped. */
void auto_mode_park(void);
/* Once at boot, before any USB driver: the RTC word the restart for the bridge leaves (tu_boot_mode), then cleared. */
uint32_t auto_bridge_mark_take(void);
