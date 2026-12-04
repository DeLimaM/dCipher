/*
 * Board settings served by the NAS (GET /api/config?format=text), in plain C (also built on the host).
 *
 * The NAS supplies what may change without flashing: extra known Wi-Fi networks, the phone hotspot, Tailscale,
 * whether polling is wanted, and the MediaNav key (its station MAC; the secret holds ESP-NOW's primary master key, then
 * the key's local master key). The bootstrap written by tools/provision.py (first network, NAS address, token) stays in
 * NVS and is never replaced: a mistake on the NAS cannot cut the board off from it. Text format, one directive per
 * line, strings in hexadecimal (an SSID or a password may hold spaces or any byte):
 *   dcipher-config 1
 *   etag <16 hex>
 *   wifi <ssid hex> <password hex>      (as many as there are extra networks)
 *   hotspot <ssid hex> <password hex>   (with tailnet, or neither)
 *   tailnet <NAS url on the tailnet hex> <auth key hex>
 *   poll <0 or 1>
 *   medianav <MAC hex, 6 bytes> <secret hex, 32 bytes>   the MediaNav key the raw bus goes to over ESP-NOW
 *   end <number of wifi lines>
 * Unknown directives are ignored (added by a newer NAS). The settings are kept in NVS and take effect at the next boot,
 * which the board starts right away (tcfg_restart_check). The NAS keeps the hotspot apart; the board puts it in its
 * list of networks (tcfg_link_list).
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "tripnet.h"

#define TCFG_MAX_TEXT 2048u
#define TCFG_ETAG_SIZE 17u
#define TCFG_PASS_SIZE 65u
#define TCFG_URL_SIZE 96u
#define TCFG_KEY_SIZE 128u
#define TCFG_MAC_SIZE 6u
#define TCFG_SECRET_SIZE 32u

typedef struct {
    char ssid[TN_SSID_SIZE];
    char pass[TCFG_PASS_SIZE];
} tcfg_network_t;

typedef enum { TCFG_POLL_UNSET, TCFG_POLL_OFF, TCFG_POLL_ON } tcfg_poll_t;

typedef struct {
    char etag[TCFG_ETAG_SIZE];
    tcfg_network_t net[TN_MAX_NETWORKS];
    size_t net_count;
    bool has_hotspot; /* hotspot and tailnet go together */
    tcfg_network_t hotspot;
    char ts_url[TCFG_URL_SIZE];
    char ts_key[TCFG_KEY_SIZE];
    tcfg_poll_t poll;
    bool has_medianav;
    uint8_t medianav_mac[TCFG_MAC_SIZE];
    uint8_t medianav_secret[TCFG_SECRET_SIZE];
} tcfg_t;

/* False if a line is missing, malformed or out of bounds; *out is only filled if everything passes. */
bool tcfg_parse(const char *text, size_t len, tcfg_t *out);

/* Adds the NAS networks after the provisioned ones, up to TN_MAX_NETWORKS. A provisioned SSID is never replaced: the
 * NAS entry with the same name is skipped. Returns the new count. */
size_t tcfg_merge_networks(tcfg_network_t *dst, size_t count, const tcfg_network_t *add, size_t add_count);

/* Networks the board joins (TN_MAX_LINKS at most): the known ones with a name, then the hotspot, unless it is NULL,
 * unnamed or already listed under the same name. Points into `net` and `hotspot`. Returns the count. */
size_t tcfg_link_list(const tcfg_network_t *net, size_t count, const tcfg_network_t *hotspot,
                      const tcfg_network_t **out);

/* Polling in effect: the provisioned value is a ceiling, the NAS can only turn it off. */
bool tcfg_poll_allowed(bool provisioned, tcfg_poll_t nas);

typedef enum {
    TCFG_RESTART_NONE,  /* nothing waiting */
    TCFG_RESTART_NOW,   /* restart to apply the settings kept in NVS */
    TCFG_RESTART_STUCK, /* the previous boot already restarted for these settings and they are still not applied */
} tcfg_restart_t;

/* After reading the NAS settings, on each connection. `applied`: etag in use since this boot (empty: provisioning
 * only); `stored`: etag kept in NVS; `retried`: etag the previous boot restarted for (empty if it did not). Never twice
 * in a row for the same etag, so that settings that cannot be read back from NVS do not restart the board on every
 * connection. */
tcfg_restart_t tcfg_restart_check(const char *applied, const char *stored, const char *retried);
