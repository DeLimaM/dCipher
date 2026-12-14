/*
 * Log of the board's wake-ups, in plain C (also built on the host).
 *
 * One record per boot, opened at boot and filled in until the board sleeps: why it booted, the sleep before it, how
 * long it stayed awake, whether it captured, how its last network pass ended, why it went to sleep. The log lives in
 * RTC memory (wake_log.c): it survives the restarts that end each sleep, and is lost only on a power cut. Each status
 * carries the records the NAS has not acknowledged, oldest first, as many as fit; the NAS answers with the highest
 * sequence number it stored (`wakes_ack`), and only then are they dropped. The record of the current boot is never
 * acknowledged: it is sent again, complete, by the next boot.
 *
 * A boot that ends far from any known network leaves no status at all: its record waits in the ring for the next
 * contact. TW_RING records at most; beyond, the oldest unacknowledged one is overwritten and counted.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define TW_RING 24u
#define TW_NAME_SIZE 16u /* longest reset name, "sleep_scheduled", and its terminator */

/* How the last network pass of a boot ended. */
typedef enum {
    TW_NET_NONE,           /* no pass yet */
    TW_NET_NOT_CONFIGURED, /* no network or no tunnel in the settings */
    TW_NET_NO_NETWORK,     /* the scan saw no known network */
    TW_NET_SCAN_FAILED,    /* the scan itself failed */
    TW_NET_WIFI_FAILED,    /* association with the network failed */
    TW_NET_TUNNEL_FAILED,  /* the Tailscale tunnel did not come up */
    TW_NET_NAS_FAILED,     /* tunnel up, the NAS did not answer */
    TW_NET_UPLOAD_FAILED,  /* the upload stopped after too many failures */
    TW_NET_OK,             /* session over, nothing failed */
    TW_NET_COUNT
} tw_net_t;

typedef struct {
    uint32_t seq;               /* from 1, increasing across boots; 0: empty slot */
    uint32_t boot;              /* boot id, as in the status */
    char reset[TW_NAME_SIZE];   /* reason for the boot, as in the status (`reset`) */
    uint32_t naps;              /* previous sleep: 2 s naps */
    uint16_t enter_mv;          /* previous sleep: voltage falling asleep */
    uint16_t wake_mv;           /* previous sleep: last voltage read */
    uint16_t min_mv;            /* previous sleep: lowest voltage read */
    uint8_t woke;               /* previous sleep: ts_report_t.reason */
    uint8_t held;               /* previous sleep: scheduled wake-up held back, battery below TS_SCHEDULED_MIN_MV */
    uint8_t net;                /* tw_net_t of the last pass */
    uint8_t passes;             /* network passes, up to 255 */
    uint8_t slept;              /* ts_why_t: why this boot went to sleep; TS_WHY_AWAKE until then */
    uint8_t reserved;
    uint16_t captures;          /* captures of this boot */
    uint16_t reserved2;
    uint32_t awake_ms;          /* uptime at the last update, at sleep entry once asleep */
} tw_record_t;

typedef struct {
    uint32_t magic;
    uint32_t next;    /* sequence number of the next record */
    uint32_t acked;   /* highest sequence number the NAS stored */
    uint32_t dropped; /* records overwritten before the NAS stored them */
    tw_record_t ring[TW_RING];
} tw_log_t;

/* A new boot: the log is started over if it does not hold a valid one (cold boot), then `r` becomes the current
 * record with the next sequence number. */
void tw_open(tw_log_t *l, const tw_record_t *r);
/* The record of the current boot; NULL before tw_open. */
tw_record_t *tw_current(tw_log_t *l);
/* A network pass ended with `net`. */
void tw_note_net(tw_record_t *r, tw_net_t net);
/* `,"wakes":[{…},…],"wakes_dropped":N`: records not acknowledged, oldest first, as many as fit in `size`; 0 (and an
 * empty string) if there is none or none fits. */
size_t tw_json(const tw_log_t *l, char *out, size_t size);
/* The NAS stored the records up to `seq`: they are not sent again, except the current one. */
void tw_ack(tw_log_t *l, uint32_t seq);
/* `"wakes_ack":N` in the NAS's answer to a status. False if absent (a NAS that does not keep the log). */
bool tw_parse_ack(const char *reply, uint32_t *seq);
