#include "tripusb.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#define MAX_COMMAND 96u
#define HEX_CHUNK_BYTES 256u

static void send(tu_t *u, const char *text)
{
    u->write(u->ctx, text, strlen(text));
}

static void fail(tu_t *u, const char *reason)
{
    char out[48];
    snprintf(out, sizeof(out), "XE %s\r", reason);
    send(u, out);
}

static void info(tu_t *u)
{
    char out[128];
    snprintf(out, sizeof(out), "XI %s %s %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 "\r", u->firmware, u->defs,
             tc_ring_pending_count(u->ring), u->ring->sectors, u->ring->overwritten, u->ring->write_errors);
    send(u, out);
}

static void list(tu_t *u)
{
    tc_pending_t p;
    uint32_t after = 0, count = 0;
    char out[64];
    while (tc_ring_next_pending_after(u->ring, after, &p)) {
        snprintf(out, sizeof(out), "XL %" PRIu32 " %" PRIu32 " %" PRIu32 "\r", p.session, p.sectors, p.bytes);
        send(u, out);
        after = p.session;
        count++;
    }
    snprintf(out, sizeof(out), "XLE %" PRIu32 "\r", count);
    send(u, out);
}

static bool find_trip(tu_t *u, uint32_t session, tc_pending_t *out)
{
    if (!u->have_cached || u->cached.session != session) {
        u->have_cached = session > 0 && tc_ring_next_pending_after(u->ring, session - 1, &u->cached) &&
                         u->cached.session == session;
    }
    if (u->have_cached) {
        *out = u->cached;
    }
    return u->have_cached;
}

static void read_sector_cmd(tu_t *u, uint32_t session, uint32_t k)
{
    static const char HEX[] = "0123456789ABCDEF";
    static uint8_t data[TC_SECTOR_PAYLOAD];
    tc_pending_t p;
    uint32_t len = 0;
    if (!find_trip(u, session, &p)) {
        fail(u, "unknown-trip");
        return;
    }
    if (!tc_ring_read_sector(u->ring, &p, k, data, &len)) {
        fail(u, "unreadable");
        return;
    }
    char head[48];
    snprintf(head, sizeof(head), "XR %" PRIu32 " %" PRIu32 " %08" PRIX32 " ", k, len, tc_crc32(data, len));
    send(u, head);
    char hex[2u * HEX_CHUNK_BYTES];
    for (uint32_t off = 0; off < len;) {
        uint32_t n = len - off < HEX_CHUNK_BYTES ? len - off : HEX_CHUNK_BYTES;
        for (uint32_t i = 0; i < n; i++) {
            hex[2u * i] = HEX[data[off + i] >> 4];
            hex[2u * i + 1u] = HEX[data[off + i] & 0xFu];
        }
        u->write(u->ctx, hex, 2u * n);
        off += n;
    }
    send(u, "\r");
}

static void ack(tu_t *u, uint32_t session, const char *given)
{
    tc_pending_t p;
    char actual[TU_SHA256_HEX];
    if (!find_trip(u, session, &p)) {
        fail(u, "unknown-trip");
    } else if (!u->sha256(u->ctx, u->ring, &p, actual)) {
        fail(u, "unreadable");
    } else if (strcmp(actual, given) != 0) {
        fail(u, "bad-hash");
    } else if (!tc_ring_mark_uploaded(u->ring, &p)) {
        fail(u, "flash");
    } else {
        u->have_cached = false;
        send(u, "XA ok\r");
    }
}

void tu_handle_line(tu_t *u, const char *line, size_t len)
{
    char cmd[MAX_COMMAND];
    if (len >= sizeof(cmd)) {
        fail(u, "too-long");
        return;
    }
    memcpy(cmd, line, len);
    cmd[len] = '\0';
    uint32_t session = 0, k = 0;
    char sha[TU_SHA256_HEX] = {0}, extra = 0;
    if (strcmp(cmd, "XI") == 0) {
        info(u);
    } else if (strcmp(cmd, "XL") == 0) {
        list(u);
    } else if (sscanf(cmd, "XR %" SCNu32 " %" SCNu32 " %c", &session, &k, &extra) == 2) {
        read_sector_cmd(u, session, k);
    } else if (sscanf(cmd, "XA %" SCNu32 " %64s %c", &session, sha, &extra) == 2 && strlen(sha) == 64) {
        ack(u, session, sha);
    } else {
        fail(u, "bad-command");
    }
}
