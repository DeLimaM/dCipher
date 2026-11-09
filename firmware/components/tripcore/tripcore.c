#include "tripcore.h"

#include <string.h>

/* ------------------------------------------------------------------ CRC ---- */

static uint32_t crc32(const uint8_t *p, size_t n, uint32_t crc)
{
    crc = ~crc;
    while (n--) {
        crc ^= *p++;
        for (int k = 0; k < 8; k++) {
            crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
        }
    }
    return ~crc;
}

uint32_t tc_crc32(const uint8_t *p, size_t n)
{
    return crc32(p, n, 0);
}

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

static uint16_t get16(const uint8_t *p)
{
    return (uint16_t)(p[0] | (p[1] << 8));
}

static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* ------------------------------------------------------- journal flash ---- */

/*
 * En-tête de secteur, 32 octets : signature, numéro (croissant), trajet, longueur utile, drapeaux (bit 0 :
 * premier secteur du trajet), CRC des 16 premiers octets et des données, puis le mot « envoyé » : 0xFFFFFFFF
 * à l'écriture, mis à 0 sans effacement une fois le trajet reçu par le NAS (hors CRC).
 */
#define SECTOR_MAGIC 0x50525445u /* « ETRP » */
#define FLAG_FIRST 0x01u
#define OFF_UPLOADED 20u

typedef struct {
    bool valid;
    uint32_t seq;
    uint32_t session;
    uint16_t len;
    uint8_t flags;
    bool uploaded;
} sector_t;

static uint32_t sector_offset(uint32_t index)
{
    return index * TC_SECTOR_SIZE;
}

static bool read_sector(const tc_ring_t *r, uint32_t index, sector_t *s, uint8_t *payload)
{
    uint8_t h[TC_SECTOR_HEADER];
    memset(s, 0, sizeof(*s));
    if (!r->flash.read(r->flash.ctx, sector_offset(index), h, sizeof(h)) || get32(h) != SECTOR_MAGIC) {
        return false;
    }
    s->seq = get32(h + 4);
    s->session = get32(h + 8);
    s->len = get16(h + 12);
    s->flags = h[14];
    s->uploaded = get32(h + OFF_UPLOADED) == 0;
    if (s->len > TC_SECTOR_PAYLOAD || s->session == 0) {
        return false;
    }
    if (payload != NULL) {
        /* Contrôle complet : seulement quand on lit les données (montage et recherche se fient à l'en-tête). */
        if (!r->flash.read(r->flash.ctx, sector_offset(index) + TC_SECTOR_HEADER, payload, s->len)) {
            return false;
        }
        uint32_t crc = crc32(payload, s->len, crc32(h, 16, 0));
        if (crc != get32(h + 16)) {
            return false;
        }
    }
    s->valid = true;
    return true;
}

bool tc_ring_mount(tc_ring_t *r, const tc_flash_t *flash)
{
    memset(r, 0, sizeof(*r));
    r->flash = *flash;
    r->sectors = flash->size / TC_SECTOR_SIZE;
    if (r->sectors < 2) {
        return false;
    }
    uint32_t best_seq = 0, best_index = 0, max_session = 0;
    bool any = false;
    for (uint32_t i = 0; i < r->sectors; i++) {
        sector_t s;
        if (!read_sector(r, i, &s, NULL)) {
            continue;
        }
        if (!any || s.seq > best_seq) {
            best_seq = s.seq;
            best_index = i;
        }
        if (s.session > max_session) {
            max_session = s.session;
        }
        any = true;
    }
    r->head = any ? (best_index + 1) % r->sectors : 0;
    r->next_seq = any ? best_seq + 1 : 1;
    r->next_session = max_session + 1;
    return true;
}

static bool flush_sector(tc_ring_t *r)
{
    if (r->used == 0 && !r->first_pending) {
        return true;
    }
    sector_t old;
    if (read_sector(r, r->head, &old, NULL) && !old.uploaded && old.session != r->session) {
        r->overwritten++; /* journal plein de trajets non envoyés : le plus ancien perd ce secteur */
    }
    uint8_t h[TC_SECTOR_HEADER];
    memset(h, 0xFF, sizeof(h));
    put32(h, SECTOR_MAGIC);
    put32(h + 4, r->next_seq);
    put32(h + 8, r->session);
    put16(h + 12, (uint16_t)r->used);
    h[14] = r->first_pending ? FLAG_FIRST : 0;
    h[15] = 0;
    put32(h + 16, crc32(r->buf, r->used, crc32(h, 16, 0)));
    uint32_t off = sector_offset(r->head);
    bool ok = r->flash.erase(r->flash.ctx, off) &&
              r->flash.write(r->flash.ctx, off + TC_SECTOR_HEADER, r->buf, r->used) &&
              r->flash.write(r->flash.ctx, off, h, sizeof(h)); /* l'en-tête en dernier : secteur valide ou ignoré */
    if (!ok) {
        r->write_errors++;
    }
    r->head = (r->head + 1) % r->sectors;
    r->next_seq++;
    r->first_pending = false;
    r->used = 0;
    r->live_flushed++;
    return ok;
}

void tc_ring_begin(tc_ring_t *r)
{
    r->session = r->next_session++;
    r->first_pending = true;
    r->used = 0;
    r->live_first = r->head;
    r->live_flushed = 0;
}

bool tc_ring_append(tc_ring_t *r, const void *data, size_t len)
{
    if (r->session == 0) {
        return false;
    }
    const uint8_t *p = data;
    bool ok = true;
    while (len > 0) {
        size_t room = TC_SECTOR_PAYLOAD - r->used;
        size_t n = len < room ? len : room;
        memcpy(r->buf + r->used, p, n);
        r->used += (uint32_t)n;
        p += n;
        len -= n;
        if (r->used == TC_SECTOR_PAYLOAD) {
            ok = flush_sector(r) && ok;
        }
    }
    return ok;
}

bool tc_ring_end(tc_ring_t *r)
{
    if (r->session == 0) {
        return false;
    }
    bool ok = flush_sector(r);
    r->session = 0;
    return ok;
}

/* Secteurs consécutifs du même trajet, numéros qui se suivent : le trajet est entier. */
static void measure(const tc_ring_t *r, uint32_t first, const sector_t *s0, tc_pending_t *out)
{
    out->session = s0->session;
    out->first = first;
    out->sectors = 1;
    out->bytes = s0->len;
    uint32_t seq = s0->seq;
    for (uint32_t k = 1; k < r->sectors; k++) {
        uint32_t i = (first + k) % r->sectors;
        sector_t s;
        if (!read_sector(r, i, &s, NULL) || s.session != s0->session || s.seq != seq + 1) {
            break;
        }
        seq = s.seq;
        out->sectors++;
        out->bytes += s.len;
    }
}

bool tc_ring_next_pending(const tc_ring_t *r, tc_pending_t *out)
{
    return tc_ring_next_pending_after(r, 0, out);
}

bool tc_ring_next_pending_after(const tc_ring_t *r, uint32_t after, tc_pending_t *out)
{
    bool found = false;
    uint32_t best_seq = 0;
    for (uint32_t i = 0; i < r->sectors; i++) {
        sector_t s;
        if (!read_sector(r, i, &s, NULL) || !(s.flags & FLAG_FIRST) || s.uploaded || s.session == r->session ||
            s.session <= after) {
            continue;
        }
        if (!found || s.seq < best_seq) {
            best_seq = s.seq;
            measure(r, i, &s, out);
            found = true;
        }
    }
    return found;
}

uint32_t tc_ring_pending_count(const tc_ring_t *r)
{
    uint32_t n = 0;
    for (uint32_t i = 0; i < r->sectors; i++) {
        sector_t s;
        if (read_sector(r, i, &s, NULL) && (s.flags & FLAG_FIRST) && !s.uploaded && s.session != r->session) {
            n++;
        }
    }
    return n;
}

bool tc_ring_read_sector(const tc_ring_t *r, const tc_pending_t *p, uint32_t k, void *buf, uint32_t *len)
{
    if (k >= p->sectors) {
        return false;
    }
    sector_t s;
    /* Données abîmées ou secteur réécrit entre-temps : le NAS ne recevra pas ce trajet. */
    if (!read_sector(r, (p->first + k) % r->sectors, &s, buf) || s.session != p->session) {
        return false;
    }
    *len = s.len;
    return true;
}

int32_t tc_ring_live_read(const tc_ring_t *r, uint32_t session, uint32_t offset, void *buf)
{
    if (r->session == 0 || r->session != session) {
        return -1;
    }
    uint32_t k = offset / TC_SECTOR_PAYLOAD, in = offset % TC_SECTOR_PAYLOAD;
    if (k < r->live_flushed) { /* tout secteur écrit avant la fin du trajet est plein */
        sector_t s;
        if (!read_sector(r, (r->live_first + k) % r->sectors, &s, buf) || s.session != session) {
            return -1;
        }
        memmove(buf, (const uint8_t *)buf + in, s.len - in);
        return (int32_t)(s.len - in);
    }
    if (k > r->live_flushed || in > r->used) {
        return -1;
    }
    memcpy(buf, r->buf + in, r->used - in);
    return (int32_t)(r->used - in);
}

bool tc_ring_mark_uploaded(tc_ring_t *r, const tc_pending_t *p)
{
    sector_t s;
    if (!read_sector(r, p->first, &s, NULL) || s.session != p->session) {
        return false;
    }
    uint8_t zero[4] = {0};
    return r->flash.write(r->flash.ctx, sector_offset(p->first) + OFF_UPLOADED, zero, sizeof(zero));
}

/* ---------------------------------------------------------- encodage ---- */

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
    if (len > 32) {
        len = 32;
    }
    size_t n = varint(out, delay_ms);
    put16(out + n, (uint16_t)(TC_EVENT_FLAG | (type & 0x7FFFu)));
    out[n + 2] = len;
    memcpy(out + n + 3, payload, len);
    return n + 3 + len;
}

/* ------------------------------------------------------------ filtre ---- */

void tc_filter_init(tc_filter_t *f, const tc_keep_t *keep, size_t count)
{
    f->keep = keep;
    f->count = count < TC_FILTER_MAX ? count : TC_FILTER_MAX;
    tc_filter_reset(f);
}

void tc_filter_reset(tc_filter_t *f)
{
    memset(f->last, 0, sizeof(f->last));
    memset(f->last_ms, 0, sizeof(f->last_ms));
    memset(f->seen, 0, sizeof(f->seen));
}

bool tc_filter_keep(tc_filter_t *f, const tc_frame_t *frame, uint64_t now_ms)
{
    if (frame->id == TC_REQUEST_ID || frame->id == TC_RESPONSE_ID || frame->id == 0x7DF) {
        return true;
    }
    for (size_t i = 0; i < f->count; i++) {
        if (f->keep[i].id != frame->id) {
            continue;
        }
        uint8_t now[9] = {frame->dlc};
        memcpy(now + 1, frame->data, frame->dlc > 8 ? 8 : frame->dlc);
        if (f->seen[i] && (memcmp(now, f->last[i], sizeof(now)) == 0 ||
                           now_ms - f->last_ms[i] < f->keep[i].min_period_ms)) {
            return false;
        }
        memcpy(f->last[i], now, sizeof(now));
        f->last_ms[i] = now_ms;
        f->seen[i] = true;
        return true;
    }
    return false;
}

/* ----------------------------------------------------------- trajets ---- */

void tc_capture_init(tc_capture_t *t)
{
    memset(t, 0, sizeof(*t));
}

tc_capture_event_t tc_capture_frame(tc_capture_t *t, const tc_frame_t *f, uint64_t now_ms)
{
    tc_capture_event_t event = t->capturing ? TC_CAPTURE_NONE : TC_CAPTURE_STARTED;
    t->capturing = true;
    t->last_frame_ms = now_ms;
    if (f->id == TC_RPM_ID && f->dlc >= 2) {
        uint32_t rpm = ((uint32_t)f->data[0] << 8 | f->data[1]) / 8u;
        bool was_running = t->running;
        t->running = rpm >= TC_RPM_RUNNING;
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

/* ----------------------------------------------------- interrogation ---- */

void tc_poll_init(tc_poll_t *p, const tc_poll_entry_t *table, size_t count)
{
    memset(p, 0, sizeof(*p));
    p->table = table;
    p->count = count < TC_POLL_MAX ? count : TC_POLL_MAX;
    p->outstanding = -1;
}

void tc_poll_reset(tc_poll_t *p, uint64_t now_ms)
{
    for (size_t i = 0; i < p->count; i++) {
        p->due[i] = now_ms;
        p->misses[i] = 0;
        p->out_of_range[i] = 0;
        p->dropped[i] = false;
    }
    p->stopped = false;
    p->outstanding = -1;
    p->any_request = false;
}

static void schedule(tc_poll_t *p, int i, uint64_t now_ms)
{
    uint64_t next = p->due[i] + p->table[i].period_ms;
    p->due[i] = next > now_ms ? next : now_ms; /* pas de rattrapage en rafale après un retard */
}

static void drop(tc_poll_t *p, int i, int *dropped_index)
{
    p->dropped[i] = true;
    if (dropped_index != NULL) {
        *dropped_index = i;
    }
}

bool tc_poll_next(tc_poll_t *p, uint64_t now_ms, tc_frame_t *out, int *dropped_index)
{
    if (dropped_index != NULL) {
        *dropped_index = -1;
    }
    if (p->outstanding >= 0) {
        if (now_ms - p->sent_ms < TC_POLL_TIMEOUT_MS) {
            return false;
        }
        int i = p->outstanding; /* pas de réponse : un PID non pris en charge se tait aussi */
        p->outstanding = -1;
        p->timeouts++;
        if (++p->misses[i] >= TC_POLL_MAX_MISSES) {
            drop(p, i, dropped_index);
        }
        schedule(p, i, now_ms);
    }
    if (p->stopped || (p->any_request && now_ms - p->last_request_ms < TC_POLL_MIN_INTERVAL_MS)) {
        return false;
    }
    int best = -1;
    for (size_t i = 0; i < p->count; i++) {
        if (!p->dropped[i] && p->due[i] <= now_ms && (best < 0 || p->due[i] < p->due[best])) {
            best = (int)i;
        }
    }
    if (best < 0) {
        return false;
    }
    const tc_poll_entry_t *e = &p->table[best];
    memset(out, 0, sizeof(*out));
    out->id = TC_REQUEST_ID;
    out->dlc = 8;
    memset(out->data, 0x55, 8); /* bourrage, comme le logger */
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
    p->outstanding = best;
    p->sent_ms = now_ms;
    p->last_request_ms = now_ms;
    p->any_request = true;
    p->requests++;
    return true;
}

void tc_poll_response(tc_poll_t *p, const tc_frame_t *f, uint64_t now_ms, int *dropped_index)
{
    if (dropped_index != NULL) {
        *dropped_index = -1;
    }
    int i = p->outstanding;
    if (f->id != TC_RESPONSE_ID || i < 0 || f->dlc < 3 || (f->data[0] >> 4) != 0) {
        return; /* trame unique seulement : aucune réponse de la table n'en demande plus */
    }
    const tc_poll_entry_t *e = &p->table[i];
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
        p->misses[i] = 0;
    } else {
        p->refused++;
        uint8_t nrc = d[3];
        if (nrc == 0x11) {
            p->stopped = true; /* service refusé : vu à la coupure du contact */
        } else if (nrc == 0x31 && ++p->out_of_range[i] >= TC_POLL_MAX_OUT_OF_RANGE) {
            drop(p, i, dropped_index);
        }
    }
    schedule(p, i, now_ms);
}
