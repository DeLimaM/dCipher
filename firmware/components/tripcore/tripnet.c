#include "tripnet.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#define LED_SEARCH_HALF_MS 500u
#define LED_UPLOAD_HALF_MS 100u
#define LED_DONE_MS 5000u
#define LED_FAILED_HALF_MS 200u
#define LED_FAILED_PULSES 3u
#define LED_LIVE_PERIOD_MS 1000u
#define LED_LIVE_ON_MS 100u
#define LED_IDLE_PERIOD_MS 2000u
#define LED_IDLE_ON_MS 100u
#define LED_LEVEL 200u /* sur 255 : niveau de wican-fw */

int tn_pick_network(const char *const *known, size_t known_count, const tn_ap_t *aps, size_t ap_count)
{
    int best = -1, best_rssi = 0;
    for (size_t k = 0; k < known_count; k++) {
        if (known[k][0] == '\0') {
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
    if (!tn_wants_connection(in)) {
        return false;
    }
    return !n->scanned || now_ms - n->last_scan_ms >= tn_scan_interval(in);
}

uint32_t tn_scan_interval(const tn_inputs_t *in)
{
    if (in->hotspot_ready && in->capturing) {
        return in->capture_elapsed_ms < TN_FAST_WINDOW_MS ? TN_SCAN_FAST_MS : TN_SCAN_TRIP_MS;
    }
    return TN_SCAN_INTERVAL_MS;
}

bool tn_known_recheck_due(uint64_t last_scan_ms, uint64_t now_ms)
{
    return now_ms - last_scan_ms >= TN_SCAN_INTERVAL_MS;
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

tn_link_t tn_choose_link(const tn_inputs_t *in, bool hotspot_seen, int best_known)
{
    if (!tn_wants_connection(in)) {
        return TN_LINK_NONE;
    }
    if (best_known >= 0) {
        return TN_LINK_KNOWN;
    }
    return hotspot_seen && in->hotspot_ready ? TN_LINK_HOTSPOT : TN_LINK_NONE;
}

/* Le nombre qui suit "clé": dans une réponse JSON du NAS. */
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

const char *tn_reset_name(int reason, bool woke_from_sleep)
{
    static const char *const NAMES[] = {"unknown",  "poweron",   "ext",      "sw",   "panic", "int_wdt",
                                        "task_wdt", "wdt",       "deepsleep", "brownout", "sdio",  "usb",
                                        "jtag",     "efuse",     "pwr_glitch", "cpu_lockup"};
    if (reason == 3 && woke_from_sleep) {
        return "sleep";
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

bool tn_parse_archive_ack(int http_status, const char *json, const char *sha256, uint32_t upto)
{
    uint64_t next;
    return http_status == 200 && sha256[0] != '\0' && strstr(json, sha256) != NULL &&
           parse_number(json, "\"next\":", &next) && next >= upto && next <= UINT32_MAX;
}

bool tn_led_on(tn_led_t pattern, uint32_t elapsed_ms)
{
    switch (pattern) {
    case TN_LED_SEARCH:
        return elapsed_ms / LED_SEARCH_HALF_MS % 2u == 0;
    case TN_LED_UPLOAD:
        return elapsed_ms / LED_UPLOAD_HALF_MS % 2u == 0;
    case TN_LED_DONE:
        return elapsed_ms < LED_DONE_MS;
    case TN_LED_LIVE:
        return elapsed_ms % LED_LIVE_PERIOD_MS < LED_LIVE_ON_MS;
    case TN_LED_FAILED:
        return elapsed_ms < 2u * LED_FAILED_PULSES * LED_FAILED_HALF_MS && elapsed_ms / LED_FAILED_HALF_MS % 2u == 0;
    default:
        return false;
    }
}

bool tn_led_finished(tn_led_t pattern, uint32_t elapsed_ms)
{
    if (pattern == TN_LED_DONE) {
        return elapsed_ms >= LED_DONE_MS;
    }
    if (pattern == TN_LED_FAILED) {
        return elapsed_ms >= 2u * LED_FAILED_PULSES * LED_FAILED_HALF_MS;
    }
    return true;
}

tn_rgb_t tn_led_rgb(const tn_status_t *s, uint32_t now_ms, bool rgb)
{
    static const tn_rgb_t off = {0, 0, 0}, red = {LED_LEVEL, 0, 0}, green = {0, LED_LEVEL, 0}, blue = {0, 0, LED_LEVEL},
                          cyan = {0, LED_LEVEL, LED_LEVEL}, yellow = {LED_LEVEL, LED_LEVEL, 0},
                          white = {LED_LEVEL, LED_LEVEL, LED_LEVEL};
    bool net_on = !s->bridge && tn_led_on(s->net, s->net_elapsed_ms);
    if (!rgb) {
        return net_on ? white : off;
    }
    if (!s->bridge && !s->fault) { /* le réseau passe devant l'état de fond, sauf panne de l'archive */
        switch (s->net) {
        case TN_LED_SEARCH:
        case TN_LED_UPLOAD:
            return net_on ? yellow : off;
        case TN_LED_LIVE:
            if (s->capturing) {
                return cyan;
            }
            break;
        case TN_LED_DONE:
            if (net_on) {
                return white;
            }
            break;
        case TN_LED_FAILED:
            if (!tn_led_finished(s->net, s->net_elapsed_ms)) {
                return net_on ? red : off;
            }
            break;
        default:
            break;
        }
    }
    bool working = s->bridge ? s->can_open : s->capturing;
    if (!working && now_ms % LED_IDLE_PERIOD_MS >= LED_IDLE_ON_MS) {
        return off;
    }
    return s->fault ? red : s->bridge ? blue : green;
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
        h->present = false; /* une seule absence et le délai repart de zéro */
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
