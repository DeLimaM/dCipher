#include "tripcore.h"

#include <stdlib.h>
#include <string.h>

static void put16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put32(uint8_t *p, uint32_t v)
{
    for (int i = 0; i < 4; i++) {
        p[i] = (uint8_t)(v >> (8 * i));
    }
}

/* ---------------------------------------------------------- encoding ---- */

size_t tc_encode_header(uint8_t *out, uint8_t mode, uint32_t boot_id, uint32_t session, uint64_t start_uptime_ms,
                        const char *firmware)
{
    memset(out, 0, TC_HEADER_SIZE);
    memcpy(out, "ETRP", 4);
    out[4] = 1; /* version */
    out[5] = mode;
    put32(out + 8, boot_id);
    put32(out + 12, session);
    put32(out + 16, (uint32_t)start_uptime_ms);
    put32(out + 20, (uint32_t)(start_uptime_ms >> 32));
    size_t n = strlen(firmware);
    memcpy(out + 24, firmware, n < 16 ? n : 16);
    return TC_HEADER_SIZE;
}

static size_t varint(uint8_t *out, uint32_t v)
{
    size_t n = 0;
    do {
        uint8_t b = v & 0x7F;
        v >>= 7;
        out[n++] = (uint8_t)(b | (v ? 0x80 : 0));
    } while (v);
    return n;
}

size_t tc_encode_frame(uint8_t *out, uint32_t delay_ms, const tc_frame_t *f)
{
    uint8_t dlc = f->dlc > 8 ? 8 : f->dlc;
    size_t n = varint(out, delay_ms);
    put16(out + n, (uint16_t)((dlc << 11) | (f->id & 0x7FFu)));
    memcpy(out + n + 2, f->data, dlc);
    return n + 2 + dlc;
}

size_t tc_encode_time_anchor(uint8_t *out, uint32_t delay_ms, uint64_t unix_ms)
{
    uint8_t payload[8];
    for (int i = 0; i < 8; i++) {
        payload[i] = (uint8_t)(unix_ms >> (8 * i));
    }
    return tc_encode_event(out, delay_ms, TC_EV_TIME_ANCHOR, payload, sizeof(payload));
}

size_t tc_encode_event(uint8_t *out, uint32_t delay_ms, uint16_t type, const uint8_t *payload, uint8_t len)
{
    if (len > TC_EVENT_MAX) {
        len = TC_EVENT_MAX;
    }
    size_t n = varint(out, delay_ms);
    put16(out + n, (uint16_t)(TC_EVENT_FLAG | (type & 0x7FFFu)));
    out[n + 2] = len;
    if (len > 0) { /* an event without a payload has none to point to */
        memcpy(out + n + 3, payload, len);
    }
    return n + 3 + len;
}

/* ----------------------------------------------------------- captures ---- */

void tc_capture_init(tc_capture_t *t)
{
    memset(t, 0, sizeof(*t));
    t->engine = TC_ENGINE_DEFAULT;
}

void tc_capture_set_engine(tc_capture_t *t, const tc_engine_t *engine)
{
    t->engine = *engine;
}

/* True if the frame is the engine one; *raw receives the value read. */
static bool engine_value(const tc_engine_t *e, const tc_frame_t *f, uint32_t *raw)
{
    if (f->id != e->can_id || f->dlc < e->first_byte + e->bytes) {
        return false;
    }
    uint32_t v = 0;
    for (uint8_t k = 0; k < e->bytes; k++) {
        v = v << 8 | f->data[e->first_byte + k];
    }
    *raw = v;
    return true;
}

tc_capture_event_t tc_capture_frame(tc_capture_t *t, const tc_frame_t *f, uint64_t now_ms)
{
    tc_capture_event_t event = t->capturing ? TC_CAPTURE_NONE : TC_CAPTURE_STARTED;
    t->capturing = true;
    t->last_frame_ms = now_ms;
    uint32_t raw;
    if (engine_value(&t->engine, f, &raw)) {
        bool was_running = t->running;
        t->running = raw >= t->engine.min_raw;
        if (t->running) {
            if (!was_running && (!t->engine_seen || now_ms - t->last_engine_ms >= TC_POLL_RESET_AFTER_MS)) {
                t->engine_restarted = true;
            }
            t->engine_seen = true;
            t->last_engine_ms = now_ms;
        }
    }
    return event;
}

tc_capture_event_t tc_capture_tick(tc_capture_t *t, uint64_t now_ms)
{
    if (!t->capturing || now_ms - t->last_frame_ms < TC_SILENT_AFTER_MS) {
        return TC_CAPTURE_NONE;
    }
    t->capturing = false;
    t->running = false;
    return TC_CAPTURE_ENDED;
}

bool tc_capture_take_engine_restart(tc_capture_t *t)
{
    bool restarted = t->engine_restarted;
    t->engine_restarted = false;
    return restarted;
}

/* ---------------------------------------------------------- poll list ---- */

#define PLAN_MAX_WORDS 6
#define PLAN_WORD_MAX 24

typedef struct {
    char word[PLAN_MAX_WORDS][PLAN_WORD_MAX];
    int count;
} plan_line_t;

/* Words of a line, separated by spaces. False if a word or their number overflows. */
static bool split_line(const char *p, size_t len, plan_line_t *l)
{
    l->count = 0;
    size_t i = 0;
    while (i < len) {
        while (i < len && (p[i] == ' ' || p[i] == '\r' || p[i] == '\t')) {
            i++;
        }
        size_t start = i;
        while (i < len && p[i] != ' ' && p[i] != '\r' && p[i] != '\t') {
            i++;
        }
        size_t n = i - start;
        if (n == 0) {
            break;
        }
        if (l->count == PLAN_MAX_WORDS || n >= PLAN_WORD_MAX) {
            return false;
        }
        memcpy(l->word[l->count], p + start, n);
        l->word[l->count][n] = '\0';
        l->count++;
    }
    return true;
}

static bool digit_of(char c, int base)
{
    return (c >= '0' && c <= '9') || (base == 16 && ((c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')));
}

/* Unsigned integer: the whole word, digits only (no sign, no prefix), at most `max`. */
static bool number(const char *w, int base, uint32_t max, uint32_t *out)
{
    for (const char *c = w; *c != '\0'; c++) {
        if (!digit_of(*c, base)) {
            return false;
        }
    }
    if (w[0] == '\0' || strlen(w) > 10) {
        return false;
    }
    unsigned long long v = strtoull(w, NULL, base);
    if (v > max) {
        return false;
    }
    *out = (uint32_t)v;
    return true;
}

static bool hex_text(const char *w, size_t max_len)
{
    size_t n = strlen(w);
    for (size_t i = 0; i < n; i++) {
        if (!digit_of(w[i], 16)) {
            return false;
        }
    }
    return n > 0 && n <= max_len;
}

enum { SEEN_ETAG = 1, SEEN_VERSION = 2, SEEN_ECU = 4, SEEN_TIMING = 8, SEEN_ENGINE = 16, SEEN_ALL = 31 };

static bool plan_ecu(const plan_line_t *l, tc_poll_plan_t *p)
{
    uint32_t tx, rx, pad = 0;
    if (l->count != 4 || !number(l->word[1], 16, 0x7FF, &tx) || !number(l->word[2], 16, 0x7FF, &rx)) {
        return false;
    }
    bool padded = strcmp(l->word[3], "-") != 0;
    if ((padded && !number(l->word[3], 16, 0xFF, &pad)) || !(tx == 0x7DF || (tx >= 0x7E0 && tx <= 0x7E7)) ||
        rx < 0x7E8 || rx > 0x7EF) {
        return false;
    }
    p->tx_id = (uint16_t)tx;
    p->rx_id = (uint16_t)rx;
    p->padded = padded;
    p->padding = (uint8_t)pad;
    return true;
}

static bool plan_timing(const plan_line_t *l, tc_poll_plan_t *p)
{
    uint32_t interval, timeout;
    if (l->count != 3 || !number(l->word[1], 10, 0xFFFF, &interval) || !number(l->word[2], 10, 0xFFFF, &timeout) ||
        interval < TC_POLL_MIN_INTERVAL_MS || timeout == 0) {
        return false;
    }
    p->min_interval_ms = (uint16_t)interval;
    p->timeout_ms = (uint16_t)timeout;
    return true;
}

static bool plan_engine(const plan_line_t *l, tc_poll_plan_t *p)
{
    uint32_t id, first, bytes, min_raw;
    if (l->count != 5 || !number(l->word[1], 16, 0x7FF, &id) || !number(l->word[2], 10, 7, &first) ||
        !number(l->word[3], 10, 4, &bytes) || bytes == 0 || first + bytes > 8 ||
        !number(l->word[4], 10, bytes == 4 ? UINT32_MAX : (1u << (8u * bytes)) - 1u, &min_raw)) {
        return false;
    }
    p->engine = (tc_engine_t){.can_id = (uint16_t)id, .first_byte = (uint8_t)first, .bytes = (uint8_t)bytes,
                              .min_raw = min_raw};
    return true;
}

static bool plan_request(const plan_line_t *l, tc_poll_plan_t *p)
{
    uint32_t service, ident, period;
    if (l->count != 4 || p->count == TC_POLL_MAX || !number(l->word[1], 16, 0xFF, &service) ||
        !number(l->word[2], 16, 0xFFFF, &ident) || !number(l->word[3], 10, 0xFFFF, &period) ||
        !(service == 0x22 || (service == 0x01 && ident <= 0xFF))) {
        return false;
    }
    p->entries[p->count++] = (tc_poll_entry_t){.service = (uint8_t)service, .ident = (uint16_t)ident,
                                               .period_ms = (uint16_t)period};
    return true;
}

static bool plan_line(const plan_line_t *l, tc_poll_plan_t *p, unsigned *seen)
{
    const char *key = l->word[0];
    if (strcmp(key, "etag") == 0) {
        if (l->count != 2 || !hex_text(l->word[1], TC_POLL_ETAG_SIZE - 1)) {
            return false;
        }
        strcpy(p->etag, l->word[1]);
        *seen |= SEEN_ETAG;
    } else if (strcmp(key, "version") == 0) {
        if (l->count != 2) {
            return false;
        }
        strcpy(p->version, l->word[1]); /* word shorter than PLAN_WORD_MAX = TC_POLL_VERSION_SIZE bytes */
        *seen |= SEEN_VERSION;
    } else if (strcmp(key, "ecu") == 0) {
        if (!plan_ecu(l, p)) {
            return false;
        }
        *seen |= SEEN_ECU;
    } else if (strcmp(key, "timing") == 0) {
        if (!plan_timing(l, p)) {
            return false;
        }
        *seen |= SEEN_TIMING;
    } else if (strcmp(key, "engine") == 0) {
        if (!plan_engine(l, p)) {
            return false;
        }
        *seen |= SEEN_ENGINE;
    } else if (strcmp(key, "req") == 0) {
        return plan_request(l, p);
    }
    return true; /* unknown directive: added by a newer NAS, no effect here */
}

bool tc_poll_plan_parse(const char *text, size_t len, tc_poll_plan_t *out)
{
    static tc_poll_plan_t p;
    plan_line_t l;
    memset(&p, 0, sizeof(p));
    unsigned seen = 0;
    bool started = false;
    size_t pos = 0;
    while (pos < len) {
        const char *nl = memchr(text + pos, '\n', len - pos);
        size_t n = nl != NULL ? (size_t)(nl - (text + pos)) : len - pos;
        if (!split_line(text + pos, n, &l)) {
            return false;
        }
        pos += n + 1;
        if (l.count == 0) {
            continue;
        }
        if (!started) {
            if (l.count != 2 || strcmp(l.word[0], "dcipher-poll") != 0 || strcmp(l.word[1], "1") != 0) {
                return false;
            }
            started = true;
            continue;
        }
        if (strcmp(l.word[0], "end") == 0) {
            uint32_t count;
            if (l.count != 2 || !number(l.word[1], 10, TC_POLL_MAX, &count) || count != p.count || seen != SEEN_ALL) {
                return false;
            }
            for (size_t i = 0; i < p.count; i++) {
                if (p.entries[i].period_ms < p.min_interval_ms) {
                    return false;
                }
            }
            *out = p;
            return true;
        }
        if (!plan_line(&l, &p, &seen)) {
            return false;
        }
    }
    return false; /* no "end" line: truncated list */
}

/* ----------------------------------------------------------- polling ---- */

void tc_poll_set_plan(tc_poll_t *p, const tc_poll_plan_t *plan)
{
    p->plan = *plan;
    if (p->plan.count > TC_POLL_MAX) {
        p->plan.count = TC_POLL_MAX;
    }
    if (p->plan.min_interval_ms < TC_POLL_MIN_INTERVAL_MS) {
        p->plan.min_interval_ms = TC_POLL_MIN_INTERVAL_MS;
    }
    p->outstanding = -1;
}

void tc_poll_init(tc_poll_t *p, const tc_poll_plan_t *plan)
{
    memset(p, 0, sizeof(*p));
    tc_poll_set_plan(p, plan);
}

void tc_poll_reset(tc_poll_t *p, uint64_t now_ms)
{
    for (size_t i = 0; i < p->plan.count; i++) {
        p->due[i] = now_ms;
        p->misses[i] = 0;
        p->out_of_range[i] = 0;
        p->answered[i] = false;
        p->paused[i] = false;
        p->dropped[i] = false;
    }
    p->stopped = false;
    p->outstanding = -1;
    p->any_request = false;
    p->hold_until_ms = 0;
    p->unsent_run = 0; /* refusals of a trip are not reported by the next one */
}

static void set_note(tc_poll_note_t *note, tc_poll_note_kind_t kind, int index, uint32_t count)
{
    if (note != NULL) {
        *note = (tc_poll_note_t){.kind = kind, .index = index, .count = count};
    }
}

static void schedule(tc_poll_t *p, int i, uint64_t now_ms)
{
    uint32_t period = p->plan.entries[i].period_ms;
    if (p->paused[i]) {
        p->due[i] = now_ms + (period > TC_POLL_PAUSE_MS ? period : TC_POLL_PAUSE_MS);
        return;
    }
    uint64_t next = p->due[i] + period;
    p->due[i] = next > now_ms ? next : now_ms; /* no burst to catch up after a delay */
}

static void drop(tc_poll_t *p, int i, tc_poll_note_t *note)
{
    p->dropped[i] = true;
    set_note(note, TC_POLL_NOTE_DROPPED, i, 0);
}

/* The request sent got no answer in time. */
static void missed(tc_poll_t *p, int i, uint64_t now_ms, tc_poll_note_t *note)
{
    if (p->misses[i] < UINT16_MAX) {
        p->misses[i]++;
    }
    if (!p->paused[i] && p->misses[i] >= TC_POLL_MAX_MISSES) {
        if (!p->answered[i]) {
            drop(p, i, note); /* an unsupported PID stays silent */
            return;
        }
        p->paused[i] = true;
        p->pauses++;
        set_note(note, TC_POLL_NOTE_PAUSED, i, 0);
    }
    schedule(p, i, now_ms);
}

bool tc_poll_next(tc_poll_t *p, uint64_t now_ms, tc_frame_t *out, tc_poll_note_t *note)
{
    set_note(note, TC_POLL_NOTE_NONE, -1, 0);
    if (p->outstanding >= 0) {
        if (now_ms - p->sent_ms < p->plan.timeout_ms) {
            return false;
        }
        int i = p->outstanding;
        p->outstanding = -1;
        p->timeouts++;
        missed(p, i, now_ms, note);
    }
    if (p->stopped || now_ms < p->hold_until_ms ||
        (p->any_request && now_ms - p->last_request_ms < p->plan.min_interval_ms)) {
        return false;
    }
    int best = -1;
    for (size_t i = 0; i < p->plan.count; i++) {
        if (!p->dropped[i] && p->due[i] <= now_ms && (best < 0 || p->due[i] < p->due[best])) {
            best = (int)i;
        }
    }
    if (best < 0) {
        return false;
    }
    const tc_poll_entry_t *e = &p->plan.entries[best];
    memset(out, 0, sizeof(*out));
    out->id = p->plan.tx_id;
    if (e->service == 0x01) {
        out->data[0] = 2;
        out->data[1] = 0x01;
        out->data[2] = (uint8_t)e->ident;
    } else {
        out->data[0] = 3;
        out->data[1] = 0x22;
        out->data[2] = (uint8_t)(e->ident >> 8);
        out->data[3] = (uint8_t)e->ident;
    }
    uint8_t used = (uint8_t)(out->data[0] + 1);
    if (p->plan.padded) {
        memset(out->data + used, p->plan.padding, 8u - used); /* 8-byte frame, like the logger */
        out->dlc = 8;
    } else {
        out->dlc = used;
    }
    p->outstanding = best;
    p->sent_ms = now_ms;
    p->last_request_ms = now_ms;
    p->any_request = true;
    p->requests++;
    return true;
}

void tc_poll_sent(tc_poll_t *p, bool sent, uint64_t now_ms, tc_poll_note_t *note)
{
    set_note(note, TC_POLL_NOTE_NONE, -1, 0);
    int i = p->outstanding;
    if (i < 0) {
        return;
    }
    if (sent) {
        if (p->unsent_run > 0) {
            set_note(note, TC_POLL_NOTE_SENT_AGAIN, i, p->unsent_run);
            p->unsent_run = 0;
        }
        return;
    }
    /* The engine computer received nothing: no silence counted. */
    p->outstanding = -1;
    p->requests--;
    p->unsent++;
    if (p->unsent_run++ == 0) {
        set_note(note, TC_POLL_NOTE_UNSENT, i, 0);
    }
    p->hold_until_ms = now_ms + TC_POLL_UNSENT_HOLD_MS; /* the driver waits for a free slot: not at every request */
    schedule(p, i, now_ms);
}

void tc_poll_response(tc_poll_t *p, const tc_frame_t *f, uint64_t now_ms, tc_poll_note_t *note)
{
    set_note(note, TC_POLL_NOTE_NONE, -1, 0);
    int i = p->outstanding;
    if (f->id != p->plan.rx_id || i < 0 || f->dlc < 3 || (f->data[0] >> 4) != 0) {
        return; /* single frame only: no answer in the list needs more */
    }
    const tc_poll_entry_t *e = &p->plan.entries[i];
    const uint8_t *d = f->data;
    bool positive = e->service == 0x01 ? (d[1] == 0x41 && d[2] == (uint8_t)e->ident)
                                       : (f->dlc >= 4 && d[1] == 0x62 && ((uint16_t)(d[2] << 8 | d[3])) == e->ident);
    bool negative = d[1] == 0x7F && d[2] == e->service && f->dlc >= 4;
    if (!positive && !negative) {
        return;
    }
    p->outstanding = -1;
    if (positive) {
        p->answers++;
        p->answered[i] = true;
        if (p->paused[i]) {
            p->paused[i] = false;
            p->due[i] = now_ms; /* back to its period from this answer */
            set_note(note, TC_POLL_NOTE_RESUMED, i, p->misses[i]);
        }
        p->misses[i] = 0;
    } else {
        p->refused++;
        uint8_t nrc = d[3];
        if (nrc == 0x11) {
            p->stopped = true; /* service refused: seen when the ignition is turned off */
        } else if (nrc == 0x31 && ++p->out_of_range[i] >= TC_POLL_MAX_OUT_OF_RANGE) {
            drop(p, i, note);
        }
    }
    schedule(p, i, now_ms);
}

uint8_t tc_poll_note_event(const tc_poll_t *p, const tc_poll_note_t *note, uint16_t *type, uint8_t *payload)
{
    static const uint16_t TYPES[] = {
        [TC_POLL_NOTE_DROPPED] = TC_EV_SIGNAL_DROPPED, [TC_POLL_NOTE_PAUSED] = TC_EV_POLL_PAUSED,
        [TC_POLL_NOTE_RESUMED] = TC_EV_POLL_RESUMED,   [TC_POLL_NOTE_UNSENT] = TC_EV_POLL_UNSENT,
        [TC_POLL_NOTE_SENT_AGAIN] = TC_EV_POLL_SENT_AGAIN,
    };
    if (note->kind == TC_POLL_NOTE_NONE) {
        return 0;
    }
    const tc_poll_entry_t *e = &p->plan.entries[note->index];
    *type = TYPES[note->kind];
    payload[0] = e->service;
    payload[1] = (uint8_t)(e->ident >> 8);
    payload[2] = (uint8_t)e->ident;
    if (note->kind != TC_POLL_NOTE_RESUMED && note->kind != TC_POLL_NOTE_SENT_AGAIN) {
        return 3;
    }
    uint16_t count = note->count > UINT16_MAX ? UINT16_MAX : (uint16_t)note->count;
    payload[3] = (uint8_t)count;
    payload[4] = (uint8_t)(count >> 8);
    return TC_POLL_NOTE_EVENT_MAX;
}
