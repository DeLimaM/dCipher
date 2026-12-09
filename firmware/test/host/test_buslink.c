/* Host tests of the raw bus link: packet format, the recorder's sender and the key's receiver. */
#include "buslink.h"

#include <stdio.h>
#include <string.h>

static int failures;
static int checks;

#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        checks++;                                                                                                      \
        if (!(cond)) {                                                                                                 \
            failures++;                                                                                                \
            fprintf(stderr, "%s:%d: failed: %s\n", __FILE__, __LINE__, #cond);                                         \
        }                                                                                                              \
    } while (0)

static bl_frame_t frame(uint16_t id, uint8_t dlc, uint8_t fill)
{
    bl_frame_t f = {.id = id, .dlc = dlc};
    for (uint8_t i = 0; i < dlc && i < sizeof(f.data); i++) {
        f.data[i] = (uint8_t)(fill + i);
    }
    return f;
}

static void test_round_trip(void)
{
    bl_packet_t p;
    bl_packet_begin(&p, 7, 1000, 50);
    CHECK(p.len == BL_HEADER_SIZE && p.count == 0 && p.base_ms == 50);
    bl_frame_t a = frame(0x186, 8, 0x10), b = frame(0x7FF, 0, 0), c = frame(0x5D7, 3, 0xF0);
    CHECK(bl_packet_add(&p, &a, 60)); /* the first frame gives the packet its time */
    CHECK(p.base_ms == 60);
    CHECK(bl_packet_add(&p, &b, 61));
    CHECK(bl_packet_add(&p, &c, 60 + 65535));
    CHECK(p.count == 3 && p.len == BL_HEADER_SIZE + 12 + 4 + 7);
    bl_frame_t late = frame(0x100, 1, 0);
    CHECK(!bl_packet_add(&p, &late, 60 + 65536)); /* offset out of range */
    bl_frame_t wide = frame(0x800, 1, 0), longer = frame(0x100, 9, 0);
    CHECK(!bl_packet_add(&p, &wide, 70) && !bl_packet_add(&p, &longer, 70));
    CHECK(p.count == 3);

    bl_header_t h;
    CHECK(bl_parse(p.buf, p.len, &h));
    CHECK(h.seq == 7 && h.first == 1000 && h.base_ms == 60 && h.count == 3);
    bl_iter_t it;
    bl_iter_init(&it, &h);
    bl_frame_t f;
    uint32_t t;
    CHECK(bl_iter_next(&it, &f, &t) && t == 60 && f.id == 0x186 && f.dlc == 8 && memcmp(f.data, a.data, 8) == 0);
    CHECK(bl_iter_next(&it, &f, &t) && t == 61 && f.id == 0x7FF && f.dlc == 0);
    CHECK(bl_iter_next(&it, &f, &t) && t == 60 + 65535 && f.id == 0x5D7 && f.dlc == 3 && f.data[2] == 0xF2 &&
          f.data[3] == 0);
    CHECK(!bl_iter_next(&it, &f, &t));
}

static void test_full_and_due(void)
{
    bl_packet_t p;
    bl_packet_begin(&p, 0, 0, 0);
    CHECK(!bl_packet_due(&p, 1000)); /* empty: never due */
    bl_frame_t f = frame(0x186, 8, 0);
    unsigned n = 0;
    while (bl_packet_add(&p, &f, 5)) {
        n++;
    }
    CHECK(n == (BL_PACKET_MAX - BL_HEADER_SIZE) / BL_FRAME_MAX);
    CHECK(!bl_packet_due(&p, 5 + BL_FLUSH_MS - 1) && bl_packet_due(&p, 5 + BL_FLUSH_MS));

    /* Empty frames: the count field is the limit. */
    bl_packet_begin(&p, 0, 0, 0);
    bl_frame_t e = frame(0x100, 0, 0);
    n = 0;
    while (bl_packet_add(&p, &e, 0)) {
        n++;
    }
    CHECK(n == BL_MAX_FRAMES);
    bl_header_t h;
    CHECK(bl_parse(p.buf, p.len, &h) && h.count == BL_MAX_FRAMES);
}

static void test_malformed(void)
{
    bl_packet_t p;
    bl_packet_begin(&p, 2, 3, 4);
    bl_frame_t f = frame(0x186, 2, 0);
    bl_packet_add(&p, &f, 4);
    bl_header_t h;
    uint8_t buf[BL_PACKET_MAX + 1];
    memcpy(buf, p.buf, p.len);
    CHECK(bl_parse(buf, p.len, &h));
    CHECK(!bl_parse(buf, BL_HEADER_SIZE - 1, &h));    /* short header */
    CHECK(!bl_parse(buf, p.len - 1, &h));             /* data cut */
    CHECK(!bl_parse(buf, BL_HEADER_SIZE + 3, &h));    /* frame header cut */
    CHECK(!bl_parse(buf, p.len + 1, &h));             /* trailing byte */
    CHECK(!bl_parse(buf, BL_PACKET_MAX + 1, &h));     /* too long */
    buf[0] = 'X';
    CHECK(!bl_parse(buf, p.len, &h)); /* magic */
    buf[0] = 'D';
    buf[BL_HEADER_SIZE + 2] = 0x29; /* dlc 9 */
    CHECK(!bl_parse(buf, p.len, &h));
    buf[BL_HEADER_SIZE + 2] = 0x02;
    buf[BL_HEADER_SIZE + 3] = 0x80; /* identifier over 11 bits */
    CHECK(!bl_parse(buf, p.len, &h));
}

static void test_sender(void)
{
    static bl_tx_t tx;
    static uint8_t out[BL_PACKET_MAX];
    bl_header_t h;
    bl_tx_init(&tx, 0);
    CHECK(bl_tx_take(&tx, out) == 0); /* nothing handed over yet */

    /* A packet is handed over BL_FLUSH_MS after its first frame, numbered, frames counted from boot. */
    bl_frame_t f = frame(0x186, 8, 0);
    bl_tx_frame(&tx, &f, 1000);
    bl_tx_tick(&tx, 1000 + BL_FLUSH_MS - 1);
    CHECK(bl_tx_take(&tx, out) == 0);
    bl_tx_tick(&tx, 1000 + BL_FLUSH_MS);
    size_t n = bl_tx_take(&tx, out);
    CHECK(n > BL_HEADER_SIZE && bl_parse(out, n, &h) && h.seq == 0 && h.count == 1 && h.first == 0 && h.base_ms == 1000);
    CHECK(bl_tx_take(&tx, out) == 0); /* taken once */
    bl_tx_tick(&tx, 5000);
    CHECK(bl_tx_take(&tx, out) == 0); /* a silent bus sends nothing */

    /* A full packet is handed over at once; a second one before the first is taken replaces it: its number is
     * skipped, so the receiver counts the loss. */
    uint32_t t = 6000;
    unsigned per_packet = (BL_PACKET_MAX - BL_HEADER_SIZE) / BL_FRAME_MAX;
    for (unsigned i = 0; i < per_packet + 1; i++) {
        bl_tx_frame(&tx, &f, t);
    }
    CHECK(tx.has_ready);
    for (unsigned i = 0; i < per_packet; i++) {
        bl_tx_frame(&tx, &f, t);
    }
    n = bl_tx_take(&tx, out);
    CHECK(bl_parse(out, n, &h) && h.seq == 2 && h.first == 1 + per_packet && h.count == per_packet);

    /* Frames that are not standard frames are left out of the stream and of the count. */
    uint32_t frames = tx.frames;
    bl_frame_t bad = frame(0x800, 8, 0);
    bl_tx_frame(&tx, &bad, t);
    bad = frame(0x100, 9, 0);
    bl_tx_frame(&tx, &bad, t);
    CHECK(tx.frames == frames);
}

static void test_receiver(void)
{
    bl_rx_t rx;
    bl_rx_init(&rx);
    bl_header_t h;
    bl_packet_t p;
    bl_frame_t f = frame(0x186, 8, 0);

    uint8_t junk[3] = {1, 2, 3};
    CHECK(!bl_rx_packet(&rx, junk, sizeof(junk), 0, &h) && rx.bad == 1);

    /* First packet: no loss before it. */
    bl_packet_begin(&p, 100, 5000, 0);
    bl_packet_add(&p, &f, 0);
    bl_packet_add(&p, &f, 1);
    CHECK(bl_rx_packet(&rx, p.buf, p.len, 10, &h) && h.count == 2);
    CHECK(rx.packets == 1 && rx.frames == 2 && rx.lost_frames == 0 && rx.lost_packets == 0 && rx.last_ms == 10);

    /* Next one in order. */
    bl_packet_begin(&p, 101, 5002, 0);
    bl_packet_add(&p, &f, 100);
    CHECK(bl_rx_packet(&rx, p.buf, p.len, 90, &h));
    CHECK(rx.lost_frames == 0 && rx.lost_packets == 0);

    /* Two packets missing, 7 frames: lost. */
    bl_packet_begin(&p, 104, 5010, 0);
    bl_packet_add(&p, &f, 400);
    CHECK(bl_rx_packet(&rx, p.buf, p.len, 400, &h));
    CHECK(rx.lost_packets == 2 && rx.lost_frames == 7 && rx.packets == 3 && rx.frames == 4 && rx.last_ms == 400);
}

/* The sender feeding the receiver as the board does, the packet taken after every frame and tick: ~670 frames/s for
 * 10 s, with 3 s of silent bus. Nothing lost, every frame received once, in order. */
static void test_end_to_end(void)
{
    static bl_tx_t tx;
    static bl_rx_t rx;
    static uint8_t out[BL_PACKET_MAX];
    bl_header_t h;
    bl_tx_init(&tx, 0);
    bl_rx_init(&rx);
    bl_frame_t f = frame(0x186, 8, 0);
    uint32_t received = 0, offered = 0;
    for (uint32_t t = 0; t < 10000; t++) {
        if (t % 3 != 2 && (t < 4000 || t >= 7000)) {
            f.dlc = (uint8_t)(t % 9);
            bl_tx_frame(&tx, &f, t);
            offered++;
        }
        bl_tx_tick(&tx, t);
        size_t n = bl_tx_take(&tx, out);
        if (n > 0) {
            CHECK(bl_rx_packet(&rx, out, n, t, &h));
            received += h.count;
        }
    }
    CHECK(rx.lost_packets == 0 && rx.lost_frames == 0 && rx.bad == 0 && rx.packets == tx.seq);
    CHECK(received > 0 && received == rx.frames && rx.next_frame == tx.frames - tx.fill.count);
    CHECK(offered == tx.frames);
}

int main(void)
{
    test_round_trip();
    test_full_and_due();
    test_malformed();
    test_sender();
    test_receiver();
    test_end_to_end();
    printf("test_buslink: %d checks, %d failures\n", checks, failures);
    return failures != 0;
}
