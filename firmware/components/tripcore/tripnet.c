#include "tripnet.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#define LED_SENDING_HALF_MS 100u
#define LED_IDLE_PERIOD_MS 2000u
#define LED_IDLE_ON_MS 100u
#define LED_LEVEL 200u /* out of 255: wican-fw level */

int tn_pick_network(const char *const *known, size_t known_count, const tn_ap_t *aps, size_t ap_count,
                    const bool *aside)
{
    int best = -1, best_rssi = 0;
    for (size_t k = 0; k < known_count; k++) {
        if (known[k][0] == '\0' || (aside != NULL && aside[k])) {
            continue;
        }
        for (size_t a = 0; a < ap_count; a++) {
            if (strcmp(known[k], aps[a].ssid) == 0 && (best < 0 || aps[a].rssi > best_rssi)) {
                best = (int)k;
                best_rssi = aps[a].rssi;
            }
        }
    }
    return best;
}

int tn_probe_next(const char *const *known, size_t known_count, const tn_ap_t *aps, size_t ap_count,
                  const bool *aside, size_t *cursor)
{
    for (size_t i = 0; i < known_count; i++) {
        size_t k = (*cursor + i) % known_count;
        if (known[k][0] != '\0' && (aside == NULL || !aside[k]) && !tn_ap_visible(known[k], aps, ap_count)) {
            *cursor = (k + 1) % known_count;
            return (int)k;
        }
    }
    return -1;
}

void tn_init(tn_t *n)
{
    memset(n, 0, sizeof(*n));
}

bool tn_wants_connection(const tn_inputs_t *in)
{
    return in->configured && (in->capturing || in->unsent > 0 || in->status_due || !in->time_known);
}

bool tn_scan_due(const tn_t *n, const tn_inputs_t *in, uint64_t now_ms)
{
    if (!tn_wants_connection(in) || in->key_present) {
        return false;
    }
    return !n->scanned || now_ms - n->last_scan_ms >= tn_scan_interval(in);
}

uint32_t tn_scan_interval(const tn_inputs_t *in)
{
    if (in->capturing) {
        return in->capture_elapsed_ms < TN_FAST_WINDOW_MS ? TN_SCAN_FAST_MS : TN_SCAN_TRIP_MS;
    }
    return TN_SCAN_INTERVAL_MS;
}

bool tn_hold_sleep(bool image_waiting, uint32_t unsent)
{
    return unsent > 0 || image_waiting;
}

void tn_scan_done(tn_t *n, uint64_t now_ms)
{
    n->scanned = true;
    n->last_scan_ms = now_ms;
}

void tn_scan_request(tn_t *n)
{
    n->scanned = false;
}

bool tn_ap_visible(const char *ssid, const tn_ap_t *aps, size_t ap_count)
{
    for (size_t a = 0; ssid[0] != '\0' && a < ap_count; a++) {
        if (strcmp(ssid, aps[a].ssid) == 0) {
            return true;
        }
    }
    return false;
}

/* The number following "key": in a JSON answer from the NAS. */
static bool parse_number(const char *json, const char *key, uint64_t *out)
{
    const char *p = strstr(json, key);
    if (p == NULL) {
        return false;
    }
    p += strlen(key);
    while (*p == ' ') {
        p++;
    }
    uint64_t value = 0;
    const char *start = p;
    for (; *p >= '0' && *p <= '9'; p++) {
        uint64_t digit = (uint64_t)(*p - '0');
        if (value > (UINT64_MAX - digit) / 10u) {
            return false;
        }
        value = value * 10u + digit;
    }
    if (p == start) {
        return false;
    }
    *out = value;
    return true;
}

const char *tn_reset_name(int reason, tn_wake_t wake, tn_mark_t mark)
{
    static const char *const NAMES[] = {"unknown",  "poweron",   "ext",      "sw",   "panic", "int_wdt",
                                        "task_wdt", "wdt",       "deepsleep", "brownout", "sdio",  "usb",
                                        "jtag",     "efuse",     "pwr_glitch", "cpu_lockup"};
    if (reason == 3 && mark == TN_MARK_SETTINGS) {
        return "settings";
    }
    if (reason == 3 && mark == TN_MARK_HOST_LEFT) {
        return "host_left";
    }
    if (reason == 3 && mark == TN_MARK_UPDATE) {
        return "update";
    }
    if (reason == 3 && wake == TN_WAKE_VOLTAGE) {
        return "sleep";
    }
    if (reason == 3 && wake == TN_WAKE_BUS) {
        return "sleep_bus";
    }
    return reason >= 0 && (size_t)reason < sizeof(NAMES) / sizeof(NAMES[0]) ? NAMES[reason] : "unknown";
}

size_t tn_reset_json(char *out, size_t size, const char *reset, const tn_crash_t *crash)
{
    int n = snprintf(out, size, ",\"reset\":\"%s\"", reset);
    if (n < 0 || (size_t)n >= size) {
        return 0;
    }
    size_t used = (size_t)n;
    if (crash == NULL) {
        return used;
    }
    char reason[TN_CRASH_REASON_SIZE];
    size_t i = 0;
    for (; i < sizeof(reason) - 1 && crash->reason[i] != '\0'; i++) {
        char c = crash->reason[i];
        reason[i] = c == '"' ? '\'' : c == '\\' ? '/' : (unsigned char)c < 0x20 ? ' ' : c;
    }
    reason[i] = '\0';
    n = snprintf(out + used, size - used, ",\"crash\":{\"reason\":\"%s\",\"backtrace\":[", reason);
    if (n < 0 || (size_t)n >= size - used) {
        return 0;
    }
    used += (size_t)n;
    uint8_t depth = crash->depth < TN_CRASH_DEPTH ? crash->depth : TN_CRASH_DEPTH;
    for (uint8_t k = 0; k < depth; k++) {
        n = snprintf(out + used, size - used, "%s\"0x%08" PRIx32 "\"", k ? "," : "", crash->pcs[k]);
        if (n < 0 || (size_t)n >= size - used) {
            return 0;
        }
        used += (size_t)n;
    }
    if (size - used < 3) {
        return 0;
    }
    memcpy(out + used, "]}", 3);
    return used + 2;
}

bool tn_parse_now_ms(const char *json, uint64_t *out)
{
    uint64_t value;
    if (!parse_number(json, "\"now_ms\":", &value) || value < TN_MIN_TIME_MS) {
        return false;
    }
    *out = value;
    return true;
}

uint16_t tn_relay_follow(uint16_t used, uint16_t nas)
{
    return nas != 0 && nas != used ? nas : 0;
}

bool tn_parse_archive_ack(int http_status, const char *json, const char *sha256, uint32_t upto)
{
    uint64_t next;
    return http_status == 200 && sha256[0] != '\0' && strstr(json, sha256) != NULL &&
           parse_number(json, "\"next\":", &next) && next >= upto && next <= UINT32_MAX;
}

tn_rgb_t tn_led_rgb(const tn_status_t *s, uint32_t now_ms, bool rgb)
{
    static const tn_rgb_t off = {0, 0, 0}, red = {LED_LEVEL, 0, 0}, green = {0, LED_LEVEL, 0}, blue = {0, 0, LED_LEVEL},
                          magenta = {LED_LEVEL, 0, LED_LEVEL}, white = {LED_LEVEL, LED_LEVEL, LED_LEVEL};
    if (s->bridge) {
        return rgb ? blue : off;
    }
    tn_rgb_t color = s->fault ? red : s->net == TN_LED_SYNCED ? green : magenta;
    bool on;
    if (s->fault) {
        on = true;
    } else if (s->net == TN_LED_SENDING) {
        on = now_ms / LED_SENDING_HALF_MS % 2u == 0;
    } else {
        on = s->capturing || now_ms % LED_IDLE_PERIOD_MS < LED_IDLE_ON_MS;
    }
    if (!on) {
        return off;
    }
    return rgb ? color : white;
}

void tn_host_init(tn_host_t *h, bool enabled, bool armed)
{
    memset(h, 0, sizeof(*h));
    h->enabled = enabled;
    h->armed = armed;
}

bool tn_host_switch_due(tn_host_t *h, bool connected, uint64_t now_ms)
{
    if (!h->enabled) {
        return false;
    }
    if (!connected) {
        h->present = false; /* a single absence and the delay starts over */
        if (!h->armed) {
            if (!h->absent) {
                h->absent = true;
                h->since_ms = now_ms;
            }
            h->armed = now_ms - h->since_ms >= TN_HOST_REARM_MS;
        }
        return false;
    }
    h->absent = false;
    if (!h->armed) {
        return false;
    }
    if (!h->present) {
        h->present = true;
        h->since_ms = now_ms;
    }
    return now_ms - h->since_ms >= TN_HOST_CONFIRM_MS;
}

void tn_gone_init(tn_gone_t *g)
{
    memset(g, 0, sizeof(*g));
}

bool tn_host_gone_due(tn_gone_t *g, bool connected, uint64_t now_ms)
{
    if (connected) {
        g->absent = false; /* a single SOF and the delay starts over */
        return false;
    }
    if (!g->absent) {
        g->absent = true;
        g->since_ms = now_ms;
    }
    return now_ms - g->since_ms >= TN_HOST_GONE_MS;
}

/* Length of the valid UTF-8 sequence starting at `s` (lead byte >= 0x80), 0 if it is not one. */
static size_t utf8_length(const unsigned char *s)
{
    size_t n = s[0] >= 0xC2 && s[0] <= 0xDF ? 2u : s[0] >= 0xE0 && s[0] <= 0xEF ? 3u : s[0] >= 0xF0 && s[0] <= 0xF4 ? 4u : 0u;
    for (size_t i = 1; i < n; i++) {
        if ((s[i] & 0xC0) != 0x80) {
            return 0;
        }
    }
    return n;
}

size_t tn_ssid_json(char *out, size_t size, const char *ssid)
{
    const unsigned char *s = (const unsigned char *)ssid;
    size_t len = 0;
    bool fits = size > 0;
    if (fits) {
        out[len++] = '"';
    }
    while (fits && *s != '\0') {
        char piece[8];
        size_t n;
        if (*s == '"' || *s == '\\') {
            piece[0] = '\\';
            piece[1] = (char)*s;
            n = 2;
            s++;
        } else if (*s < 0x20 || (*s >= 0x80 && utf8_length(s) == 0)) {
            n = (size_t)snprintf(piece, sizeof(piece), "\\u%04x", (unsigned)*s);
            s++;
        } else {
            n = *s < 0x80 ? 1u : utf8_length(s);
            memcpy(piece, s, n);
            s += n;
        }
        fits = len + n + 2 <= size; /* room left for the closing quote and the terminator */
        if (fits) {
            memcpy(out + len, piece, n);
            len += n;
        }
    }
    if (!fits || len + 2 > size) {
        if (size > 0) {
            out[0] = '\0';
        }
        return 0;
    }
    out[len++] = '"';
    out[len] = '\0';
    return len;
}
