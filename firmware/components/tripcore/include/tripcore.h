/*
 * Core of the standalone recorder, in plain C (also built on the host, like slcan):
 * - encoding of a whole-bus capture, unfiltered;
 * - start and end of captures (bus talking or silent); engine running, for polling only;
 * - read-only polling (OBD 01, UDS 22), one request at a time, from the list supplied by the NAS.
 *
 * Capture format: read by src/dcipher/infrastructure/tripformat.py. Poll list: written by src/dcipher/domain/boardtables/poll_plan.py. Each pair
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

/* TC_EV_TIME_ANCHOR: real time at this point of the capture, uint64 in ms since 1970, little-endian (tripformat.py).
 * TC_EV_ARCHIVE_GAP: at the head of a capture chunk that follows another one cut for lack of a buffer (tcarchive.h);
 * uint32, records lost in between. The board does not write 4 (tripformat.py still reads it).
 * Polling events (tc_poll_note_event): service, then identifier on two bytes, most significant first;
 * TC_EV_POLL_RESUMED and TC_EV_POLL_SENT_AGAIN add a uint16, little-endian: requests left without an answer while the
 * request was silent, requests the CAN driver refused in a row.
 * TC_EV_STOP_START: the board pressed the Stop & Start button, or what became of it; one byte (ss_note_t, stopstart.h).
 * TC_EV_SCREEN_LOG: a piece of the log of the program on the head unit, cut anywhere. TC_EV_SCREEN: what the head unit
 * does with the key, one byte (KEY_UNIT_*, key_usb.h). */
enum {
    TC_EV_RX_OVERRUN = 1,
    TC_EV_BUS_OFF = 2,
    TC_EV_SIGNAL_DROPPED = 3,
    TC_EV_TIME_ANCHOR = 5,
    TC_EV_ARCHIVE_GAP = 6,
    TC_EV_POLL_PAUSED = 7,
    TC_EV_POLL_RESUMED = 8,
    TC_EV_POLL_UNSENT = 9,
    TC_EV_POLL_SENT_AGAIN = 10,
    TC_EV_STOP_START = 11,
    TC_EV_SCREEN_LOG = 12,
    TC_EV_SCREEN = 13,
};

size_t tc_encode_header(uint8_t *out, uint8_t mode, uint32_t boot_id, uint32_t session, uint64_t start_uptime_ms,
                        const char *firmware);
size_t tc_encode_frame(uint8_t *out, uint32_t delay_ms, const tc_frame_t *f);
size_t tc_encode_event(uint8_t *out, uint32_t delay_ms, uint16_t type, const uint8_t *payload, uint8_t len);
size_t tc_encode_time_anchor(uint8_t *out, uint32_t delay_ms, uint64_t unix_ms);
#define TC_EVENT_MAX 32u /* bytes of an event's content */
#define TC_RECORD_MAX (5u + 2u + 1u + TC_EVENT_MAX)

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
#define TC_POLL_PAUSE_MS 10000u /* a paused request is asked again this often, or at its own period if longer */
#define TC_POLL_UNSENT_HOLD_MS 500u /* nothing is asked for this long after the CAN driver refused a request */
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

/*
 * A request left without an answer TC_POLL_MAX_MISSES times in a row:
 * - it never answered since the last tc_poll_reset: removed until the next one (a PID the engine computer does not
 *   support stays silent);
 * - it had answered: paused. It is asked again every TC_POLL_PAUSE_MS, and goes back to its period at its next answer.
 * A request the CAN driver refused did not reach the engine computer: it is not a silence, and it is scheduled again
 * as after an answer.
 */
typedef struct {
    tc_poll_plan_t plan;
    uint64_t due[TC_POLL_MAX];
    uint16_t misses[TC_POLL_MAX]; /* requests in a row without an answer */
    uint8_t out_of_range[TC_POLL_MAX];
    bool answered[TC_POLL_MAX]; /* since the last tc_poll_reset */
    bool paused[TC_POLL_MAX];
    bool dropped[TC_POLL_MAX];
    bool stopped; /* service refused as a whole (NRC 0x11): nothing more until the next trip */
    int outstanding;
    uint64_t sent_ms;
    uint64_t last_request_ms;
    uint64_t hold_until_ms;
    bool any_request;
    uint32_t unsent_run; /* requests refused by the CAN driver since the last one it took */
    uint32_t requests, answers, timeouts, refused; /* requests: those the CAN driver took */
    uint32_t unsent, pauses;
} tc_poll_t;

/* What a call changed for one request of the list, to be written into the capture (tc_poll_note_event). */
typedef enum {
    TC_POLL_NOTE_NONE = 0,
    TC_POLL_NOTE_DROPPED,
    TC_POLL_NOTE_PAUSED,
    TC_POLL_NOTE_RESUMED,    /* count: requests left without an answer while it was silent */
    TC_POLL_NOTE_UNSENT,     /* first request the CAN driver refused */
    TC_POLL_NOTE_SENT_AGAIN, /* count: requests refused before this one went */
} tc_poll_note_kind_t;

typedef struct {
    tc_poll_note_kind_t kind;
    int index; /* in the list */
    uint32_t count;
} tc_poll_note_t;

#define TC_POLL_NOTE_EVENT_MAX 5u

/* The list is copied: the original can be replaced right away. Counters reset. */
void tc_poll_init(tc_poll_t *p, const tc_poll_plan_t *plan);
/* Another list: the counters go on, the state of each request starts over (tc_poll_reset must follow). */
void tc_poll_set_plan(tc_poll_t *p, const tc_poll_plan_t *plan);
void tc_poll_reset(tc_poll_t *p, uint64_t now_ms);
/* Request to transmit now, if there is one; the caller says what became of it with tc_poll_sent. `note` can be NULL. */
bool tc_poll_next(tc_poll_t *p, uint64_t now_ms, tc_frame_t *out, tc_poll_note_t *note);
/* After tc_poll_next returned a request: whether the CAN driver took it. */
void tc_poll_sent(tc_poll_t *p, bool sent, uint64_t now_ms, tc_poll_note_t *note);
void tc_poll_response(tc_poll_t *p, const tc_frame_t *f, uint64_t now_ms, tc_poll_note_t *note);
/* Event of a note: its type in *type, its content in `payload` (TC_POLL_NOTE_EVENT_MAX bytes); length of the content,
 * 0 when there is nothing to write. */
uint8_t tc_poll_note_event(const tc_poll_t *p, const tc_poll_note_t *note, uint16_t *type, uint8_t *payload);
