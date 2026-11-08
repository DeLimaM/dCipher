#include "tripnet.h"

#include <string.h>

#define LED_SEARCH_HALF_MS 500u
#define LED_UPLOAD_HALF_MS 100u
#define LED_DONE_MS 5000u
#define LED_FAILED_HALF_MS 200u
#define LED_FAILED_PULSES 3u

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
    return in->configured && (in->pending > 0 || in->status_due || !in->time_known);
}

bool tn_scan_due(const tn_t *n, const tn_inputs_t *in, uint64_t now_ms)
{
    if (!in->configured || !(in->in_trip || tn_wants_connection(in))) {
        return false;
    }
    return !n->scanned || now_ms - n->last_scan_ms >= TN_SCAN_INTERVAL_MS;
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

bool tn_parse_now_ms(const char *json, uint64_t *out)
{
    static const char key[] = "\"now_ms\":";
    const char *p = strstr(json, key);
    if (p == NULL) {
        return false;
    }
    p += sizeof(key) - 1;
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
    if (p == start || value < TN_MIN_TIME_MS) {
        return false;
    }
    *out = value;
    return true;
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
