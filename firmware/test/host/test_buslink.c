/* Host tests of the raw bus link: packet format, the WiCAN's sender, the key's receiver and channel search. */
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
    bl_packet_begin(&p, 0xA1B2C3D4u, 7, 1000, 50);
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
    CHECK(h.boot == 0xA1B2C3D4u && h.seq == 7 && h.first == 1000 && h.base_ms == 60 && h.count == 3);
    CHECK(h.channel == 0); /* set when sent */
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
    bl_packet_begin(&p, 1, 0, 0, 0);
    CHECK(!bl_packet_due(&p, 1000)); /* empty: never due */
    bl_frame_t f = frame(0x186, 8, 0);
    unsigned n = 0;
    while (bl_packet_add(&p, &f, 5)) {
        n++;
    }
    CHECK(n == (BL_PACKET_MAX - BL_HEADER_SIZE) / BL_FRAME_MAX);
    CHECK(!bl_packet_due(&p, 5 + BL_FLUSH_MS - 1) && bl_packet_due(&p, 5 + BL_FLUSH_MS));

    /* Empty frames: the count field is the limit. */
    bl_packet_begin(&p, 1, 0, 0, 0);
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
    bl_packet_begin(&p, 1, 2, 3, 4);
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
    bl_tx_init(&tx, 0xB007, 0);
    CHECK(!bl_tx_present(&tx, 0));

    /* Key absent: a probe every BL_PROBE_MS, frames are not streamed. */
    bl_frame_t f = frame(0x186, 8, 0);
    bl_tx_frame(&tx, &f, 0);
    size_t n = bl_tx_take(&tx, 0, 6, out);
    CHECK(n == BL_HEADER_SIZE && bl_parse(out, n, &h) && h.count == 0 && h.first == 0 && h.boot == 0xB007);
    CHECK(h.seq == 0 && h.channel == 6);
    bl_tx_result(&tx, false, 1);
    CHECK(tx.failed == 1 && !bl_tx_present(&tx, 1));
    CHECK(bl_tx_take(&tx, BL_PROBE_MS - 1, 6, out) == 0);
    bl_tx_tick(&tx, BL_FLUSH_MS); /* the frame's packet is handed over... */
    CHECK(tx.has_ready);
    n = bl_tx_take(&tx, BL_PROBE_MS, 6, out); /* ...and discarded: nobody listens */
    CHECK(n == BL_HEADER_SIZE && !tx.has_ready && tx.dropped == 0);
    bl_tx_result(&tx, true, BL_PROBE_MS); /* the key heard the probe */
    CHECK(tx.sent == 1 && bl_tx_present(&tx, BL_PROBE_MS));

    /* Key present: every packet, numbered, frames counted from boot. A silent bus still gets a probe every
     * BL_PROBE_MS, so that the key keeps its channel and stays present. */
    CHECK(bl_tx_take(&tx, BL_PROBE_MS + 1, 6, out) == 0); /* nothing waiting, a packet just left */
    n = bl_tx_take(&tx, 2 * BL_PROBE_MS, 11, out);
    CHECK(n == BL_HEADER_SIZE && bl_parse(out, n, &h) && h.count == 0 && h.channel == 11 && h.seq == 2);
    bl_tx_result(&tx, true, 2 * BL_PROBE_MS);
    uint32_t t = 1000;
    bl_tx_frame(&tx, &f, t);
    bl_tx_tick(&tx, t + BL_FLUSH_MS - 1);
    CHECK(!tx.has_ready);
    bl_tx_tick(&tx, t + BL_FLUSH_MS);
    n = bl_tx_take(&tx, t + BL_FLUSH_MS, 6, out);
    CHECK(n > BL_HEADER_SIZE && bl_parse(out, n, &h) && h.count == 1 && h.first == 1 && h.base_ms == t);
    CHECK(h.seq == 3); /* after the three probes: numbered in the order sent */
    uint32_t seq = h.seq;
    bl_tx_result(&tx, true, t + BL_FLUSH_MS);

    /* A full packet is handed over at once; a second one while the first still waits replaces it, frames counted. */
    t = 2000;
    unsigned per_packet = (BL_PACKET_MAX - BL_HEADER_SIZE) / BL_FRAME_MAX;
    for (unsigned i = 0; i < per_packet + 1; i++) {
        bl_tx_frame(&tx, &f, t);
    }
    CHECK(tx.has_ready && tx.dropped == 0);
    for (unsigned i = 0; i < per_packet; i++) {
        bl_tx_frame(&tx, &f, t);
    }
    CHECK(tx.dropped == per_packet);
    n = bl_tx_take(&tx, t, 6, out);
    CHECK(bl_parse(out, n, &h) && h.seq == seq + 1 && h.first == 2 + per_packet && h.count == per_packet);
    bl_tx_result(&tx, true, t);

    /* Frames that are not standard frames are left out of the stream and of the count. */
    uint32_t frames = tx.frames;
    bl_frame_t bad = frame(0x800, 8, 0);
    bl_tx_frame(&tx, &bad, t);
    bad = frame(0x100, 9, 0);
    bl_tx_frame(&tx, &bad, t);
    CHECK(tx.frames == frames);

    /* The key goes silent: present for BL_PRESENT_MS after its last acknowledgement, then probes again. */
    CHECK(bl_tx_present(&tx, t + BL_PRESENT_MS - 1) && !bl_tx_present(&tx, t + BL_PRESENT_MS));
    bl_tx_tick(&tx, t + BL_PRESENT_MS);
    bl_tx_frame(&tx, &f, t + BL_PRESENT_MS);
    for (unsigned i = 0; i < per_packet; i++) {
        bl_tx_frame(&tx, &f, t + BL_PRESENT_MS); /* replaces a waiting packet: not a loss, nobody listens */
    }
    CHECK(tx.dropped == per_packet);
    n = bl_tx_take(&tx, t + BL_PRESENT_MS, 6, out);
    CHECK(n == BL_HEADER_SIZE);
}

static void test_receiver(void)
{
    bl_rx_t rx;
    bl_rx_init(&rx);
    bl_header_t h;
    bl_packet_t p;
    bl_frame_t f = frame(0x186, 8, 0);

    uint8_t junk[3] = {1, 2, 3};
    CHECK(!bl_rx_packet(&rx, junk, sizeof(junk), 0, false, &h) && rx.bad == 1);

    /* First packet: synchronises, no loss. */
    bl_packet_begin(&p, 9, 100, 5000, 0);
    bl_packet_add(&p, &f, 0);
    bl_packet_add(&p, &f, 1);
    CHECK(bl_rx_packet(&rx, p.buf, p.len, 10, false, &h) && h.count == 2);
    CHECK(rx.packets == 1 && rx.frames == 2 && rx.lost_frames == 0 && rx.lost_packets == 0 && rx.restarts == 0);

    /* Next one in order. */
    bl_packet_begin(&p, 9, 101, 5002, 0);
    bl_packet_add(&p, &f, 100);
    CHECK(bl_rx_packet(&rx, p.buf, p.len, 90, false, &h));
    CHECK(rx.lost_frames == 0 && rx.gap_max_ms == 80);

    /* Two packets missing, 7 frames: lost. */
    bl_packet_begin(&p, 9, 104, 5010, 0);
    CHECK(bl_rx_packet(&rx, p.buf, p.len, 400, false, &h));
    CHECK(rx.lost_packets == 2 && rx.lost_frames == 7 && rx.probes == 1 && rx.gap_max_ms == 310);

    /* A loss across a save to flash is counted apart. */
    bl_packet_begin(&p, 9, 106, 5013, 0);
    CHECK(bl_rx_packet(&rx, p.buf, p.len, 450, true, &h));
    CHECK(rx.lost_packets == 3 && rx.lost_frames == 7 && rx.lost_frames_saving == 3);

    /* Older than the last one: ignored. */
    bl_packet_begin(&p, 9, 105, 5012, 0);
    CHECK(!bl_rx_packet(&rx, p.buf, p.len, 460, false, &h) && rx.stale == 1 && rx.packets == 4);

    /* The WiCAN restarted: a new boot id, not a loss. */
    bl_packet_begin(&p, 10, 0, 0, 0);
    CHECK(bl_rx_packet(&rx, p.buf, p.len, 500, false, &h));
    CHECK(rx.restarts == 1 && rx.lost_frames == 7 && rx.lost_packets == 3);

    /* Channel lost: the next packet resynchronises without counting the gap. */
    bl_rx_unsync(&rx);
    bl_packet_begin(&p, 10, 50, 900, 0);
    CHECK(bl_rx_packet(&rx, p.buf, p.len, 9000, false, &h));
    CHECK(rx.lost_frames == 7 && rx.lost_packets == 3 && rx.restarts == 1 && rx.gap_max_ms == 310);
}

static void test_scan(void)
{
    bl_scan_t s;
    bool lost;
    bl_scan_init(&s, 0);
    CHECK(bl_scan_tick(&s, BL_DWELL_MS - 1, &lost) == BL_CHANNEL_FIRST && !lost);
    CHECK(bl_scan_tick(&s, BL_DWELL_MS, &lost) == 2 && s.sweeps == 1);
    /* A full sweep comes back to the first channel. */
    uint32_t t = BL_DWELL_MS;
    for (unsigned c = 3; c <= BL_CHANNEL_LAST; c++) {
        t += BL_DWELL_MS;
        CHECK(bl_scan_tick(&s, t, &lost) == c);
    }
    t += BL_DWELL_MS;
    CHECK(bl_scan_tick(&s, t, &lost) == BL_CHANNEL_FIRST);

    /* A packet heard on channel 13, just before the search moved on: the channel it came in on is locked. */
    bl_scan_heard(&s, BL_CHANNEL_LAST, t + 10);
    CHECK(s.locked && s.channel == BL_CHANNEL_LAST);
    /* A packet locks the channel until a silence of BL_SILENCE_MS. */
    bl_scan_heard(&s, BL_CHANNEL_FIRST, t + 10);
    CHECK(bl_scan_tick(&s, t + 10 + BL_SILENCE_MS - 1, &lost) == BL_CHANNEL_FIRST && !lost);
    CHECK(bl_scan_tick(&s, t + 10 + BL_SILENCE_MS - 1 + BL_DWELL_MS, &lost) == BL_CHANNEL_FIRST && lost);
    CHECK(s.searches == 1 && !s.locked);
    /* The search starts with a full dwell on the channel that went silent. */
    uint32_t from = t + 10 + BL_SILENCE_MS - 1 + BL_DWELL_MS;
    CHECK(bl_scan_tick(&s, from + BL_DWELL_MS - 1, &lost) == BL_CHANNEL_FIRST && !lost);
    CHECK(bl_scan_tick(&s, from + BL_DWELL_MS, &lost) == 2);
}

/* The sender feeding the receiver: probes until the key answers, then ~1 300 frames/s for 10 s, one packet in flight
 * every 5 ms at most. Nothing lost, nothing out of order, every frame received once. */
static void test_end_to_end(void)
{
    static bl_tx_t tx;
    static bl_rx_t rx;
    static uint8_t out[BL_PACKET_MAX];
    bl_header_t h;
    bl_tx_init(&tx, 42, 0);
    bl_rx_init(&rx);
    bl_frame_t f = frame(0x186, 8, 0);
    uint32_t received = 0, offered = 0;
    for (uint32_t t = 0; t < 10000; t++) {
        if (t % 3 != 2 && (t < 4000 || t >= 7000)) { /* 3 s of silent bus */
            f.dlc = (uint8_t)(t % 9);
            bl_tx_frame(&tx, &f, t);
            offered++;
        }
        bl_tx_tick(&tx, t);
        if (t % 5 == 0) {
            size_t n = bl_tx_take(&tx, t, 6, out);
            if (n > 0) {
                bool listening = t >= 600; /* the key finds the channel after a while */
                if (listening) {
                    CHECK(bl_rx_packet(&rx, out, n, t, false, &h));
                    received += h.count;
                }
                bl_tx_result(&tx, listening, t);
            }
        }
    }
    CHECK(rx.stale == 0 && rx.lost_packets == 0 && rx.lost_frames == 0 && tx.dropped == 0 && rx.bad == 0);
    CHECK(received > 0 && rx.next_frame == tx.frames - tx.fill.count - (tx.has_ready ? tx.ready.count : 0u));
    CHECK(offered == tx.frames && rx.gap_max_ms <= BL_PROBE_MS + 5u && rx.gap_max_ms < BL_SILENCE_MS);
    CHECK(bl_tx_present(&tx, 9999) && rx.probes > 10);
}

int main(void)
{
    test_round_trip();
    test_full_and_due();
    test_malformed();
    test_sender();
    test_receiver();
    test_scan();
    test_end_to_end();
    printf("test_buslink: %d checks, %d failures\n", checks, failures);
    return failures != 0;
}
