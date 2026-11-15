/*
 * Core of the standalone recorder, in plain C (also built on the host, like slcan):
 * - encoding of a whole-bus capture, unfiltered;
 * - start and end of captures (bus talking or silent); engine running, for polling only;
 * - read-only polling (OBD 01, UDS 22), one request at a time, from the list supplied by the NAS.
 *
 * Capture format: read by src/dcipher/core/tripfile.py. Poll list: written by src/dcipher/core/pollplan.py. Each pair
 * must change together.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* ------------------------------------------------------------ frames ---- */

typedef struct {
    uint32_t id; /* 11 bits only: 29-bit frames are not kept */
    uint8_t dlc;
    uint8_t data[8];
} tc_frame_t;

/* ------------------------------------------------------ encoding ---- */

#define TC_HEADER_SIZE 40u
#define TC_MODE_LISTEN 0u
#define TC_MODE_POLL 1u
#define TC_EVENT_FLAG 0x8000u

/* TC_EV_TIME_ANCHOR: real time at this point of the capture, uint64 in ms since 1970, little-endian (tripfile.py).
 * TC_EV_ARCHIVE_GAP: at the head of a capture chunk that follows another one cut for lack of a buffer (tcarchive.h);
 * uint32, records lost in between. The board does not write 4 (tripfile.py still reads it). */
enum {
    TC_EV_RX_OVERRUN = 1,
    TC_EV_BUS_OFF = 2,
    TC_EV_SIGNAL_DROPPED = 3,
    TC_EV_TIME_ANCHOR = 5,
    TC_EV_ARCHIVE_GAP = 6,
};

size_t tc_encode_header(uint8_t *out, uint8_t mode, uint32_t boot_id, uint32_t session, uint64_t start_uptime_ms,
                        const char *firmware);
size_t tc_encode_frame(uint8_t *out, uint32_t delay_ms, const tc_frame_t *f);
size_t tc_encode_event(uint8_t *out, uint32_t delay_ms, uint16_t type, const uint8_t *payload, uint8_t len);
size_t tc_encode_time_anchor(uint8_t *out, uint32_t delay_ms, uint64_t unix_ms);
#define TC_RECORD_MAX (5u + 2u + 1u + 32u)

/* ------------------------------------------------------- captures ---- */

#define TC_SILENT_AFTER_MS 10000u /* silent bus: end of the capture, not of a trip (the NAS splits trips) */
#define TC_POLL_RESET_AFTER_MS 120000u /* engine restarted after such a long stop: polling starts over */

/* Engine running: big-endian integer of `bytes` bytes read from `first_byte` in frame `can_id`, at least `min_raw`.
 * Factory value: speed broadcast in 0x186 (bytes 0-1 = rpm × 8) of at least 300 rpm. */
typedef struct {
    uint16_t can_id;
    uint8_t first_byte;
    uint8_t bytes; /* 1 to 4 */
    uint32_t min_raw;
} tc_engine_t;

#define TC_ENGINE_DEFAULT ((tc_engine_t){.can_id = 0x186u, .first_byte = 0, .bytes = 2, .min_raw = 2400u})

typedef enum { TC_CAPTURE_NONE, TC_CAPTURE_STARTED, TC_CAPTURE_ENDED } tc_capture_event_t;

typedef struct {
    tc_engine_t engine;
    bool capturing;
    bool running; /* engine running: only used to decide whether polling is allowed */
    bool engine_seen;
    bool engine_restarted;
    uint64_t last_frame_ms;
    uint64_t last_engine_ms;
} tc_capture_t;

void tc_capture_init(tc_capture_t *t);
void tc_capture_set_engine(tc_capture_t *t, const tc_engine_t *engine);
tc_capture_event_t tc_capture_frame(tc_capture_t *t, const tc_frame_t *f, uint64_t now_ms);
tc_capture_event_t tc_capture_tick(tc_capture_t *t, uint64_t now_ms);
/* True once at each engine start after a long stop. */
bool tc_capture_take_engine_restart(tc_capture_t *t);

/* ------------------------------------------------------------ poll list ---- */

typedef struct {
    uint8_t service; /* 0x01 or 0x22 */
    uint16_t ident;
    uint16_t period_ms;
} tc_poll_entry_t;

#define TC_POLL_MAX 48u
#define TC_POLL_MIN_INTERVAL_MS 50u /* the board's floor, whatever the list says */
#define TC_POLL_MAX_MISSES 5u
#define TC_POLL_MAX_OUT_OF_RANGE 3u
#define TC_POLL_PLAN_MAX_TEXT 4096u
#define TC_POLL_ETAG_SIZE 17u
#define TC_POLL_VERSION_SIZE 24u

typedef struct {
    char etag[TC_POLL_ETAG_SIZE];
    char version[TC_POLL_VERSION_SIZE];
    uint16_t tx_id, rx_id;
    bool padded;
    uint8_t padding;
    uint16_t min_interval_ms, timeout_ms;
    tc_engine_t engine;
    size_t count;
    tc_poll_entry_t entries[TC_POLL_MAX];
} tc_poll_plan_t;

/*
 * Poll list in the NAS text format (GET /api/poll?format=text), one directive per line:
 *   dcipher-poll 1
 *   etag <16 hex>             version <text>
 *   ecu <tx hex> <rx hex> <padding hex or ->
 *   timing <interval ms> <response timeout ms>
 *   engine <id hex> <first byte> <bytes> <threshold>
 *   req <service hex> <identifier hex> <period ms>   (as many as there are requests)
 *   end <number of requests>
 * False if a line is missing, overflows or leaves read-only: 0x01 (PID) or 0x22 (DID) requests only, sent to 0x7DF
 * or 0x7E0-0x7E7, answers from 0x7E8-0x7EF, at least 50 ms apart. *out is only filled if everything passes.
 */
bool tc_poll_plan_parse(const char *text, size_t len, tc_poll_plan_t *out);

/* ------------------------------------------------------ polling ---- */

typedef struct {
    tc_poll_plan_t plan;
    uint64_t due[TC_POLL_MAX];
    uint8_t misses[TC_POLL_MAX];
    uint8_t out_of_range[TC_POLL_MAX];
    bool dropped[TC_POLL_MAX];
    bool stopped; /* service refused as a whole (NRC 0x11): nothing more until the next trip */
    int outstanding;
    uint64_t sent_ms;
    uint64_t last_request_ms;
    bool any_request;
    uint32_t requests, answers, timeouts, refused;
} tc_poll_t;

/* The list is copied: the original can be replaced right away. Counters reset. */
void tc_poll_init(tc_poll_t *p, const tc_poll_plan_t *plan);
void tc_poll_reset(tc_poll_t *p, uint64_t now_ms);
/* Request to transmit now, if there is one; *dropped_index receives a dropped signal (-1 otherwise). */
bool tc_poll_next(tc_poll_t *p, uint64_t now_ms, tc_frame_t *out, int *dropped_index);
void tc_poll_response(tc_poll_t *p, const tc_frame_t *f, uint64_t now_ms, int *dropped_index);
