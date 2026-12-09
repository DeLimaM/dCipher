#include "buslink.h"

#include <string.h>

static const uint8_t MAGIC[4] = {'D', 'C', 'B', '2'};

_Static_assert(BL_HEADER_SIZE + BL_MAX_FRAMES * BL_FRAME_MAX > BL_PACKET_MAX, "the count field never limits a packet");

static void put32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static uint16_t get16(const uint8_t *p)
{
    return (uint16_t)(p[0] | p[1] << 8);
}

/* ----------------------------------------------------------------------------------------------- packet ---- */

void bl_packet_begin(bl_packet_t *p, uint32_t seq, uint32_t first, uint32_t now_ms)
{
    memcpy(p->buf, MAGIC, sizeof(MAGIC));
    put32(p->buf + 4, seq);
    put32(p->buf + 8, first);
    put32(p->buf + 12, now_ms);
    p->buf[16] = 0;
    p->len = BL_HEADER_SIZE;
    p->count = 0;
    p->base_ms = now_ms;
}

bool bl_packet_add(bl_packet_t *p, const bl_frame_t *f, uint32_t t_ms)
{
    if (f->id > 0x7FFu || f->dlc > 8u || p->count == BL_MAX_FRAMES || p->len + 4u + f->dlc > BL_PACKET_MAX) {
        return false;
    }
    if (p->count == 0) {
        p->base_ms = t_ms; /* the packet's time is its first frame's */
        put32(p->buf + 12, t_ms);
    }
    uint32_t offset = t_ms - p->base_ms;
    if (offset > 0xFFFFu) {
        return false;
    }
    uint8_t *q = p->buf + p->len;
    uint16_t id_dlc = (uint16_t)(f->id << 4 | f->dlc);
    q[0] = (uint8_t)offset;
    q[1] = (uint8_t)(offset >> 8);
    q[2] = (uint8_t)id_dlc;
    q[3] = (uint8_t)(id_dlc >> 8);
    memcpy(q + 4, f->data, f->dlc);
    p->len = (uint16_t)(p->len + 4u + f->dlc);
    p->count++;
    p->buf[16] = p->count;
    return true;
}

bool bl_packet_due(const bl_packet_t *p, uint32_t now_ms)
{
    return p->count > 0 && now_ms - p->base_ms >= BL_FLUSH_MS;
}

bool bl_parse(const uint8_t *buf, size_t len, bl_header_t *h)
{
    if (len < BL_HEADER_SIZE || len > BL_PACKET_MAX || memcmp(buf, MAGIC, sizeof(MAGIC)) != 0) {
        return false;
    }
    size_t at = BL_HEADER_SIZE;
    for (unsigned n = 0; n < buf[16]; n++) {
        if (len - at < 4u) {
            return false;
        }
        uint16_t id_dlc = get16(buf + at + 2);
        uint8_t dlc = (uint8_t)(id_dlc & 0x0Fu);
        if (id_dlc >> 4 > 0x7FFu || dlc > 8u || len - at - 4u < dlc) {
            return false;
        }
        at += 4u + dlc;
    }
    if (at != len) {
        return false;
    }
    h->seq = get32(buf + 4);
    h->first = get32(buf + 8);
    h->base_ms = get32(buf + 12);
    h->count = buf[16];
    h->frames = buf + BL_HEADER_SIZE;
    return true;
}

void bl_iter_init(bl_iter_t *it, const bl_header_t *h)
{
    it->p = h->frames;
    it->base_ms = h->base_ms;
    it->left = h->count;
}

bool bl_iter_next(bl_iter_t *it, bl_frame_t *f, uint32_t *t_ms)
{
    if (it->left == 0) {
        return false;
    }
    uint16_t id_dlc = get16(it->p + 2);
    *t_ms = it->base_ms + get16(it->p);
    f->id = (uint16_t)(id_dlc >> 4);
    f->dlc = (uint8_t)(id_dlc & 0x0Fu);
    memset(f->data, 0, sizeof(f->data));
    memcpy(f->data, it->p + 4, f->dlc);
    it->p += 4u + f->dlc;
    it->left--;
    return true;
}

/* ---------------------------------------------------------------------------------- sender (recorder) ---- */

static void tx_begin(bl_tx_t *tx, uint32_t now_ms)
{
    bl_packet_begin(&tx->fill, 0, tx->frames, now_ms); /* numbered when handed over */
}

/* The packet being filled is complete: it replaces the one waiting, which was not taken in time. */
static void tx_hand_over(bl_tx_t *tx, uint32_t now_ms)
{
    tx->ready = tx->fill;
    put32(tx->ready.buf + 4, tx->seq++);
    tx->has_ready = true;
    tx_begin(tx, now_ms);
}

void bl_tx_init(bl_tx_t *tx, uint32_t now_ms)
{
    memset(tx, 0, sizeof(*tx));
    tx_begin(tx, now_ms);
}

void bl_tx_frame(bl_tx_t *tx, const bl_frame_t *f, uint32_t now_ms)
{
    if (f->id > 0x7FFu || f->dlc > 8u) {
        return; /* not part of the stream: never counted */
    }
    if (!bl_packet_add(&tx->fill, f, now_ms)) {
        tx_hand_over(tx, now_ms);
        bl_packet_add(&tx->fill, f, now_ms); /* always fits an empty packet */
    }
    tx->frames++;
}

void bl_tx_tick(bl_tx_t *tx, uint32_t now_ms)
{
    if (bl_packet_due(&tx->fill, now_ms)) {
        tx_hand_over(tx, now_ms);
    }
}

size_t bl_tx_take(bl_tx_t *tx, uint8_t out[BL_PACKET_MAX])
{
    if (!tx->has_ready) {
        return 0;
    }
    tx->has_ready = false;
    memcpy(out, tx->ready.buf, tx->ready.len);
    return tx->ready.len;
}

/* --------------------------------------------------------------------------------------- receiver (key) ---- */

void bl_rx_init(bl_rx_t *rx)
{
    memset(rx, 0, sizeof(*rx));
}

bool bl_rx_packet(bl_rx_t *rx, const uint8_t *buf, size_t len, uint32_t now_ms, bl_header_t *h)
{
    if (!bl_parse(buf, len, h)) {
        rx->bad++;
        return false;
    }
    if (rx->any) {
        rx->lost_packets += h->seq - rx->next_seq;
        rx->lost_frames += h->first - rx->next_frame;
    }
    rx->any = true;
    rx->next_seq = h->seq + 1u;
    rx->next_frame = h->first + h->count;
    rx->last_ms = now_ms;
    rx->packets++;
    rx->frames += h->count;
    return true;
}
