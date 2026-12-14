/* Log of the board's wake-ups: see tripwake.h. */
#include "tripwake.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "tripsleep.h"

#define TW_MAGIC 0x57414B31u /* "WAK1" */

static const char *const WOKE[] = {"none", "voltage", "bus", "scheduled"};
static const char *const NET[TW_NET_COUNT] = {
    [TW_NET_NONE] = "none",
    [TW_NET_NOT_CONFIGURED] = "not_configured",
    [TW_NET_NO_NETWORK] = "no_network",
    [TW_NET_SCAN_FAILED] = "scan_failed",
    [TW_NET_WIFI_FAILED] = "wifi_failed",
    [TW_NET_TUNNEL_FAILED] = "tunnel_failed",
    [TW_NET_NAS_FAILED] = "nas_failed",
    [TW_NET_UPLOAD_FAILED] = "upload_failed",
    [TW_NET_OK] = "ok",
};
static const char *const SLEPT[TS_WHY_COUNT] = {
    [TS_WHY_AWAKE] = "awake",
    [TS_WHY_SILENCE] = "bus_silent",
    [TS_WHY_DONE] = "scheduled_done",
    [TS_WHY_GUARD] = "battery_guard",
    [TS_WHY_FORCED] = "forced",
};

/* Name from a table, "?" for a value RTC memory may hold after an image with other tables. */
static const char *name(const char *const *names, size_t count, uint8_t value)
{
    return value < count ? names[value] : "?";
}

static bool valid(const tw_log_t *l)
{
    return l->magic == TW_MAGIC && l->next >= 1u && l->acked < l->next;
}

void tw_open(tw_log_t *l, const tw_record_t *r)
{
    if (!valid(l)) {
        memset(l, 0, sizeof(*l));
        l->magic = TW_MAGIC;
        l->next = 1;
    }
    tw_record_t *slot = &l->ring[l->next % TW_RING];
    if (slot->seq > l->acked) {
        l->dropped++; /* never reached the NAS */
    }
    *slot = *r;
    slot->seq = l->next++;
    slot->reset[TW_NAME_SIZE - 1] = '\0';
}

tw_record_t *tw_current(tw_log_t *l)
{
    if (!valid(l) || l->next == 1u) {
        return NULL;
    }
    tw_record_t *r = &l->ring[(l->next - 1u) % TW_RING];
    return r->seq == l->next - 1u ? r : NULL;
}

void tw_note_net(tw_record_t *r, tw_net_t net)
{
    r->net = (uint8_t)net;
    if (r->passes < UINT8_MAX) {
        r->passes++;
    }
}

/* Length of the reset name, at most TW_NAME_SIZE - 1: RTC memory may hold one without a terminator. */
static int reset_length(const tw_record_t *r)
{
    const char *end = memchr(r->reset, '\0', TW_NAME_SIZE - 1u);
    return end != NULL ? (int)(end - r->reset) : (int)TW_NAME_SIZE - 1;
}

static int record_json(char *out, size_t size, const tw_record_t *r)
{
    return snprintf(out, size,
                    "{\"seq\":%" PRIu32 ",\"boot\":%" PRIu32 ",\"reset\":\"%.*s\",\"woke\":\"%s\",\"naps\":%" PRIu32
                    ",\"enter_mv\":%u,\"wake_mv\":%u,\"min_mv\":%u,\"held\":%s,\"awake_ms\":%" PRIu32
                    ",\"captures\":%u,\"net\":\"%s\",\"passes\":%u,\"slept\":\"%s\"}",
                    r->seq, r->boot, reset_length(r), r->reset,
                    name(WOKE, sizeof(WOKE) / sizeof(WOKE[0]), r->woke), r->naps, (unsigned)r->enter_mv,
                    (unsigned)r->wake_mv, (unsigned)r->min_mv, r->held ? "true" : "false", r->awake_ms,
                    (unsigned)r->captures, name(NET, TW_NET_COUNT, r->net), (unsigned)r->passes,
                    name(SLEPT, TS_WHY_COUNT, r->slept));
}

size_t tw_json(const tw_log_t *l, char *out, size_t size)
{
    if (size > 0) {
        out[0] = '\0';
    }
    if (!valid(l)) {
        return 0;
    }
    char tail[40];
    int tail_len = snprintf(tail, sizeof(tail), "],\"wakes_dropped\":%" PRIu32, l->dropped);
    const char *head = ",\"wakes\":[";
    size_t used = strlen(head), records = 0;
    if (size <= used + (size_t)tail_len) {
        return 0;
    }
    memcpy(out, head, used);
    uint32_t first = l->acked + 1u;
    if (l->next - first > TW_RING) {
        first = l->next - TW_RING; /* older ones were overwritten */
    }
    for (uint32_t seq = first; seq < l->next; seq++) {
        const tw_record_t *r = &l->ring[seq % TW_RING];
        if (r->seq != seq) {
            continue;
        }
        size_t room = size - used - (size_t)tail_len; /* the tail, then the terminator */
        size_t comma = records > 0 ? 1u : 0u;
        if (room <= comma) {
            break;
        }
        if (comma) {
            out[used] = ',';
        }
        int n = record_json(out + used + comma, room - comma, r);
        if (n < 0 || (size_t)n >= room - comma) {
            break; /* does not fit: the next status carries it */
        }
        used += comma + (size_t)n;
        records++;
    }
    if (records == 0) {
        out[0] = '\0';
        return 0;
    }
    memcpy(out + used, tail, (size_t)tail_len + 1u);
    return used + (size_t)tail_len;
}

void tw_ack(tw_log_t *l, uint32_t seq)
{
    if (!valid(l) || l->next == 1u) {
        return;
    }
    uint32_t current = l->next - 1u; /* sent again, complete, by the next boot */
    if (seq >= current) {
        seq = current - 1u;
    }
    if (seq > l->acked) {
        l->acked = seq;
    }
}

bool tw_parse_ack(const char *reply, uint32_t *seq)
{
    static const char KEY[] = "\"wakes_ack\":";
    const char *p = strstr(reply, KEY);
    if (p == NULL) {
        return false;
    }
    p += sizeof(KEY) - 1u;
    while (*p == ' ') {
        p++; /* Python's json.dumps puts one */
    }
    if (*p < '0' || *p > '9') {
        return false;
    }
    unsigned long long v = strtoull(p, NULL, 10);
    if (v > UINT32_MAX) {
        return false;
    }
    *seq = (uint32_t)v;
    return true;
}
