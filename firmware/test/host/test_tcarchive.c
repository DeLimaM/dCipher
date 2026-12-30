/* Host tests of the archive: sector ring, checkpoints, power cuts, internal flash, recorder stream. */
#include "tcarchive.h"

#include <stdio.h>
#include <stdlib.h>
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

/* ---- simulated card: 512-byte blocks, writes counted, power cut possible in the middle of a write ---- */
typedef struct {
    uint8_t *mem;
    uint64_t blocks;
    long cut_after_blocks; /* power cut: no block written beyond this (-1: never) */
    bool fail_write;
    bool fail_read;
    uint32_t writes;
    uint64_t wrap;    /* fake card: real size, addresses beyond it wrap modulo (0: real card) */
    uint64_t discard; /* fake card: beyond it, writes lost and reads as zero (0: real card) */
} card_t;

static uint8_t *block_at(card_t *c, uint64_t lba)
{
    return c->mem + (size_t)(c->wrap ? lba % c->wrap : lba) * TA_BLOCK;
}

static bool card_read(void *ctx, uint32_t lba, void *buf, uint32_t count)
{
    card_t *c = ctx;
    if (c->fail_read || lba + (uint64_t)count > c->blocks) {
        return false;
    }
    for (uint32_t i = 0; i < count; i++) {
        uint8_t *dst = (uint8_t *)buf + (size_t)i * TA_BLOCK;
        if (c->discard && lba + i >= c->discard) {
            memset(dst, 0, TA_BLOCK);
        } else {
            memcpy(dst, block_at(c, lba + i), TA_BLOCK);
        }
    }
    return true;
}

static bool card_write(void *ctx, uint32_t lba, const void *buf, uint32_t count)
{
    card_t *c = ctx;
    if (c->fail_write || lba + (uint64_t)count > c->blocks) {
        return false;
    }
    c->writes++;
    for (uint32_t i = 0; i < count; i++) {
        if (c->cut_after_blocks == 0) {
            return false;
        }
        if (c->cut_after_blocks > 0) {
            c->cut_after_blocks--;
        }
        if (!c->discard || lba + i < c->discard) {
            memcpy(block_at(c, lba + i), (const uint8_t *)buf + (size_t)i * TA_BLOCK, TA_BLOCK);
        }
    }
    return true;
}

static card_t card_new(uint32_t sectors)
{
    card_t c = {.blocks = TA_DATA_LBA + (uint64_t)sectors * TA_SECTOR_BLOCKS, .cut_after_blocks = -1};
    c.mem = calloc((size_t)c.blocks, TA_BLOCK);
    return c;
}

static ta_dev_t dev_of(card_t *c)
{
    return (ta_dev_t){.ctx = c, .blocks = c->blocks, .read = card_read, .write = card_write};
}

static uint8_t io[TA_SECTOR_SIZE];

static void fill(uint8_t *p, uint32_t len, uint32_t seed)
{
    for (uint32_t i = 0; i < len; i++) {
        p[i] = (uint8_t)(seed * 31u + i);
    }
}

static bool write_n(ta_t *a, uint32_t n, uint32_t session)
{
    uint8_t payload[TA_SECTOR_PAYLOAD];
    bool ok = true;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t seq = a->next_seq;
        fill(payload, 100 + seq % 50, seq);
        ok = ta_write(a, session, i == 0 ? TA_FLAG_FIRST : 0, payload, 100 + seq % 50) && ok;
    }
    return ok;
}

/* Sector `seq` read back: header and content as written by write_n. */
static bool sector_is(ta_t *a, uint32_t seq, uint32_t session)
{
    uint8_t want[TA_SECTOR_PAYLOAD];
    uint32_t len = 100 + seq % 50;
    fill(want, len, seq);
    const uint8_t *h = a->io;
    return ta_read(a, seq) && (h[16] | h[17] << 8) == (int)len &&
           (uint32_t)(h[12] | h[13] << 8 | h[14] << 16 | (uint32_t)h[15] << 24) == session &&
           memcmp(h + TA_SECTOR_HEADER, want, len) == 0;
}

static void test_format_and_mount(void)
{
    card_t c = card_new(1000);
    ta_dev_t d = dev_of(&c);
    ta_t a;
    CHECK(ta_mount(&a, &d, io, 0xA1B2C3D4u));
    CHECK(a.formatted && a.card_id == 0xA1B2C3D4u && a.sectors == 1000 && a.next_seq == 1 && a.sent_seq == 1);
    CHECK(a.generation == 2 && ta_unsent(&a) == 0);
    CHECK(write_n(&a, 10, 7));
    CHECK(ta_unsent(&a) == 10 && a.head == 10);

    ta_t b; /* restart: nothing formatted, the 10 sectors found after the checkpoint */
    CHECK(ta_mount(&b, &d, io, 0x11111111u));
    CHECK(!b.formatted && b.card_id == 0xA1B2C3D4u && b.next_seq == 11 && b.head == 10 && b.rolled == 10);
    CHECK(b.sent_seq == 1 && sector_is(&b, 1, 7) && sector_is(&b, 10, 7));
    CHECK(!ta_read(&b, 11) && !ta_read(&b, 0)); /* not written yet; number never given */

    ta_t z; /* zero identifier drawn at formatting: replaced, 0 marks a missing archive */
    card_t c2 = card_new(10);
    ta_dev_t d2 = dev_of(&c2);
    CHECK(ta_mount(&z, &d2, io, 0) && z.card_id == 1);
    free(c2.mem);
    free(c.mem);
}

static void test_refuses(void)
{
    card_t tiny = card_new(1);
    ta_dev_t d = dev_of(&tiny);
    ta_t a;
    CHECK(!ta_mount(&a, &d, io, 5)); /* fewer than two sectors */
    free(tiny.mem);

    card_t c = card_new(20);
    c.fail_read = true;
    d = dev_of(&c);
    CHECK(!ta_mount(&a, &d, io, 5) && c.writes == 0); /* unreadable card: never formatted */
    c.fail_read = false;
    c.fail_write = true;
    CHECK(!ta_mount(&a, &d, io, 5)); /* formatting impossible */
    free(c.mem);
}

static void test_checkpoint_period(void)
{
    card_t c = card_new(2000);
    ta_dev_t d = dev_of(&c);
    ta_t a;
    CHECK(ta_mount(&a, &d, io, 9));
    uint32_t gen = a.generation;
    CHECK(write_n(&a, TA_CHECKPOINT_EVERY + 44, 1));
    CHECK(a.generation == gen + 1 && a.since_checkpoint == 44);
    ta_t b;
    CHECK(ta_mount(&b, &d, io, 9));
    CHECK(b.rolled == 44 && b.next_seq == TA_CHECKPOINT_EVERY + 45 && b.generation == gen + 2);
    ta_t again; /* mounting set a checkpoint: nothing left to reread */
    CHECK(ta_mount(&again, &d, io, 9) && again.rolled == 0 && again.next_seq == b.next_seq);
    CHECK(ta_checkpoint(&again) && again.since_checkpoint == 0);
    free(c.mem);
}

static void test_power_cut(void)
{
    card_t c = card_new(100);
    ta_dev_t d = dev_of(&c);
    ta_t a;
    CHECK(ta_mount(&a, &d, io, 3));
    CHECK(write_n(&a, 5, 2));
    uint8_t full[TA_SECTOR_PAYLOAD];
    fill(full, sizeof(full), 6);
    c.cut_after_blocks = 3; /* the 6th sector, full, only has 3 blocks out of 8: new header, old data at the end */
    CHECK(!ta_write(&a, 2, 0, full, sizeof(full)));
    c.cut_after_blocks = -1;
    ta_t b;
    CHECK(ta_mount(&b, &d, io, 3));
    CHECK(b.next_seq == 6 && b.head == 5 && b.rolled == 5); /* the interrupted sector is ignored, then rewritten */
    CHECK(sector_is(&b, 5, 2) && !ta_read(&b, 6));
    CHECK(write_n(&b, 1, 4) && sector_is(&b, 6, 4));
    uint8_t too_long[TA_SECTOR_PAYLOAD + 10] = {0};
    CHECK(ta_write(&b, 4, 0, too_long, sizeof(too_long)) && ta_read(&b, 7)); /* clamped to one sector */
    CHECK((b.io[16] | b.io[17] << 8) == (int)TA_SECTOR_PAYLOAD);
    free(c.mem);
}

static void test_torn_checkpoint(void)
{
    card_t c = card_new(100);
    ta_dev_t d = dev_of(&c);
    ta_t a;
    CHECK(ta_mount(&a, &d, io, 3));
    CHECK(write_n(&a, 8, 1) && ta_mark_sent(&a, 4));
    uint32_t newest = a.generation & 1u;
    c.mem[newest * TA_BLOCK + 20] ^= 0xFF; /* the latest copy damaged: the other, older one is used */
    ta_t b;
    CHECK(ta_mount(&b, &d, io, 3));
    CHECK(!b.formatted && b.generation == a.generation && b.next_seq == 9 && b.sent_seq == 1);
    free(c.mem);
}

static void test_wrap_and_overwrite(void)
{
    card_t c = card_new(10);
    ta_dev_t d = dev_of(&c);
    ta_t a;
    CHECK(ta_mount(&a, &d, io, 77));
    CHECK(write_n(&a, 15, 1));
    CHECK(a.overwritten == 5 && a.sent_seq == 6 && ta_unsent(&a) == 10 && a.head == 5);
    CHECK(!ta_read(&a, 5) && sector_is(&a, 6, 1) && sector_is(&a, 15, 1));
    CHECK(ta_mark_sent(&a, 12) && ta_unsent(&a) == 4);
    CHECK(write_n(&a, 3, 2) && a.overwritten == 5); /* room freed by the upload: nothing overwritten */
    ta_t b;
    CHECK(ta_mount(&b, &d, io, 77));
    CHECK(b.next_seq == 19 && b.sent_seq == 12 && b.overwritten == 5 && sector_is(&b, 18, 2));

    /* Sectors overwritten after the last checkpoint: counted at mount. Checkpoint every 5 sectors on this card of 10:
     * the last one after the 10th, then the 11th and 12th overwrite the two oldest. */
    card_t e = card_new(10);
    ta_dev_t de = dev_of(&e);
    ta_t f;
    CHECK(ta_mount(&f, &de, io, 5));
    CHECK(write_n(&f, 12, 1) && f.overwritten == 2 && f.sent_seq == 3);
    ta_t g;
    CHECK(ta_mount(&g, &de, io, 5));
    CHECK(g.rolled == 2 && g.next_seq == 13 && g.sent_seq == 3 && g.overwritten == 2);
    free(e.mem);
    free(c.mem);
}

static void test_sent_and_skip(void)
{
    card_t c = card_new(50);
    ta_dev_t d = dev_of(&c);
    ta_t a;
    CHECK(ta_mount(&a, &d, io, 3));
    CHECK(write_n(&a, 6, 1));
    CHECK(ta_mark_sent(&a, 100) && a.sent_seq == 7 && ta_unsent(&a) == 0); /* clamped to what is written */
    uint32_t gen = a.generation;
    CHECK(ta_mark_sent(&a, 3) && a.sent_seq == 7 && a.generation == gen); /* backwards: nothing */
    CHECK(write_n(&a, 3, 2));
    c.mem[(size_t)(TA_DATA_LBA + 6 * TA_SECTOR_BLOCKS) * TA_BLOCK + TA_SECTOR_HEADER] ^= 1; /* data of no. 7 */
    CHECK(!ta_read(&a, 7) && !ta_skip(&a, 8)); /* only the first unsent one is skipped */
    CHECK(ta_skip(&a, 7) && a.sent_seq == 8 && a.skipped == 1 && sector_is(&a, 8, 2));
    CHECK(ta_mark_sent(&a, 10) && !ta_skip(&a, 10)); /* nothing written to skip */
    free(c.mem);
}

static void test_stale_and_geometry(void)
{
    card_t c = card_new(40);
    ta_dev_t d = dev_of(&c);
    ta_t a;
    CHECK(ta_mount(&a, &d, io, 0xAAAAAAAAu));
    CHECK(write_n(&a, 5, 1));
    memset(c.mem, 0, 2 * TA_BLOCK); /* checkpoints lost: formatting, old sectors no longer count */
    ta_t b;
    CHECK(ta_mount(&b, &d, io, 0xBBBBBBBBu));
    CHECK(b.formatted && b.card_id == 0xBBBBBBBBu && b.rolled == 0 && b.next_seq == 1 && !ta_read(&b, 1));
    ta_t b2; /* on the next mount, the previous archive's sectors are in the right place, but not from it */
    CHECK(ta_mount(&b2, &d, io, 0) && !b2.formatted && b2.rolled == 0 && b2.next_seq == 1);

    ta_t big; /* same card seen bigger: the checkpoint no longer matches it */
    card_t bigger = c;
    bigger.blocks += 10 * TA_SECTOR_BLOCKS;
    bigger.mem = calloc((size_t)bigger.blocks, TA_BLOCK);
    memcpy(bigger.mem, c.mem, (size_t)c.blocks * TA_BLOCK);
    ta_dev_t db = dev_of(&bigger);
    CHECK(ta_mount(&big, &db, io, 0xCCCCCCCCu) && big.formatted && big.sectors == 50);
    free(bigger.mem);
    free(c.mem);
}

/* New partition table: the archive partition now starts further into the flash, on what was the middle of the old
 * archive (sectors with a valid signature and CRC, but no checkpoint of this partition). Whatever the shift, the
 * mount formats a new archive and never takes an old sector as its own. */
static void test_partition_moved(void)
{
    card_t old = card_new(60);
    ta_dev_t dold = dev_of(&old);
    ta_t a;
    CHECK(ta_mount(&a, &dold, io, 0x01d0u));
    CHECK(write_n(&a, 50, 1));
    const uint64_t shifts[] = {TA_DATA_LBA + 3u * TA_SECTOR_BLOCKS, TA_DATA_LBA + 3u * TA_SECTOR_BLOCKS + 1u, 1u};
    for (size_t i = 0; i < sizeof(shifts) / sizeof(shifts[0]); i++) {
        card_t moved = card_new(40);
        uint64_t blocks = old.blocks - shifts[i] < moved.blocks ? old.blocks - shifts[i] : moved.blocks;
        memcpy(moved.mem, old.mem + shifts[i] * TA_BLOCK, (size_t)blocks * TA_BLOCK);
        ta_dev_t d = dev_of(&moved);
        ta_t b;
        CHECK(ta_mount(&b, &d, io, 0x2e3u));
        CHECK(b.formatted && b.card_id == 0x2e3u && b.next_seq == 1 && b.rolled == 0 && ta_unsent(&b) == 0);
        ta_t again;
        CHECK(ta_mount(&again, &d, io, 0) && !again.formatted && again.next_seq == 1 && ta_unsent(&again) == 0);
        CHECK(write_n(&again, 3, 2) && ta_unsent(&again) == 3 && sector_is(&again, 1, 2));
        free(moved.mem);
    }
    free(old.mem);
}

static void test_write_failure(void)
{
    card_t c = card_new(400);
    ta_dev_t d = dev_of(&c);
    ta_t a;
    CHECK(ta_mount(&a, &d, io, 3));
    CHECK(write_n(&a, 4, 1));
    uint32_t gen = a.generation;
    c.fail_write = true;
    CHECK(!write_n(&a, 1, 1) && a.write_errors == 1 && a.next_seq == 6);
    c.fail_write = false;
    CHECK(write_n(&a, 2, 1) && a.generation == gen + 1); /* checkpoint set over the missing sector */
    ta_t b;
    CHECK(ta_mount(&b, &d, io, 3));
    CHECK(b.next_seq == 8 && b.rolled == 1 && !ta_read(&b, 5) && sector_is(&b, 7, 1));
    free(c.mem);
}

/* ---- recorder stream: simulated buffer pool ---- */
#define POOL 3

typedef struct {
    uint8_t bufs[POOL][TA_SECTOR_PAYLOAD];
    bool used[POOL];
    uint8_t out[16 * TA_SECTOR_PAYLOAD];
    size_t out_len;
    uint32_t submitted, released, firsts;
    uint32_t last_session;
    bool hold; /* buffers handed back kept (slow card) */
} pool_t;

static uint8_t *pool_take(void *ctx)
{
    pool_t *p = ctx;
    for (int i = 0; i < POOL; i++) {
        if (!p->used[i]) {
            p->used[i] = true;
            return p->bufs[i];
        }
    }
    return NULL;
}

static void pool_give(pool_t *p, uint8_t *buf)
{
    for (int i = 0; i < POOL; i++) {
        if (p->bufs[i] == buf) {
            p->used[i] = false;
        }
    }
}

static void pool_submit(void *ctx, uint8_t *buf, uint32_t len, uint32_t session, uint8_t flags)
{
    pool_t *p = ctx;
    memcpy(p->out + p->out_len, buf, len);
    p->out_len += len;
    p->submitted++;
    p->firsts += (flags & TA_FLAG_FIRST) ? 1u : 0u;
    p->last_session = session;
    if (!p->hold) {
        pool_give(p, buf);
    }
}

static void pool_release(void *ctx, uint8_t *buf)
{
    pool_t *p = ctx;
    p->released++;
    pool_give(p, buf);
}

static void stream_init(ta_stream_t *s, pool_t *p)
{
    memset(p, 0, sizeof(*p));
    memset(s, 0, sizeof(*s));
    *s = (ta_stream_t){.ctx = p, .take = pool_take, .submit = pool_submit, .release = pool_release};
}

static void test_stream(void)
{
    static pool_t p;
    ta_stream_t s;
    stream_init(&s, &p);
    uint8_t rec[40];
    CHECK(!ta_stream_append(&s, rec, 10) && s.dropped == 1); /* no open capture */
    ta_stream_begin(&s, 42);
    uint8_t expect[3 * TA_SECTOR_PAYLOAD];
    size_t n = 0;
    for (uint32_t i = 0; n + 37 <= 2 * TA_SECTOR_PAYLOAD + 500; i++) { /* records straddling two sectors */
        fill(rec, 37, i);
        CHECK(ta_stream_append(&s, rec, 37));
        memcpy(expect + n, rec, 37);
        n += 37;
    }
    CHECK(p.submitted == 2 && p.firsts == 1 && p.last_session == 42);
    ta_stream_end(&s);
    CHECK(p.submitted == 3 && p.out_len == n && memcmp(p.out, expect, n) == 0 && s.session == 0);

    /* Sector filled exactly: handed back right away; the end has nothing left to hand back. */
    stream_init(&s, &p);
    ta_stream_begin(&s, 1);
    uint8_t big[TA_SECTOR_PAYLOAD] = {0};
    for (uint32_t off = 0; off < TA_SECTOR_PAYLOAD; off += 32) {
        CHECK(ta_stream_append(&s, big + off, 32));
    }
    CHECK(p.submitted == 1 && s.buf == NULL);
    ta_stream_end(&s);
    CHECK(p.submitted == 1 && p.released == 0);

    /* Buffer taken but empty at the end: returned to the pool, not written. */
    stream_init(&s, &p);
    ta_stream_begin(&s, 1);
    CHECK(ta_stream_append(&s, rec, 0));
    ta_stream_end(&s);
    CHECK(p.submitted == 0 && p.released == 1 && !p.used[0]);
}

static void test_stream_loss(void)
{
    static pool_t p;
    ta_stream_t s;
    stream_init(&s, &p);
    p.hold = true; /* the card returns nothing: POOL buffers, then nothing more */
    ta_stream_begin(&s, 9);
    uint8_t rec[40];
    fill(rec, 40, 1);
    uint32_t accepted = 0;
    while (ta_stream_append(&s, rec, 40)) {
        accepted++;
    }
    CHECK(s.broken && s.dropped == 1 && p.submitted == POOL);
    CHECK(p.out_len == (size_t)accepted * 40); /* no record cut: each chunk reads to the end */
    CHECK(!ta_stream_append(&s, rec, 40) && s.dropped == 2);
    pool_give(&p, p.bufs[0]);
    ta_stream_begin(&s, 9); /* new chunk, same capture */
    CHECK(!s.broken && s.dropped == 0 && ta_stream_append(&s, rec, 40));
    ta_stream_end(&s);
    CHECK(p.firsts == 2 && p.submitted == POOL + 1);

    /* No buffer left right at the start of a sector. */
    stream_init(&s, &p);
    p.hold = true;
    for (int i = 0; i < POOL; i++) {
        p.used[i] = true;
    }
    ta_stream_begin(&s, 3);
    CHECK(!ta_stream_append(&s, rec, 4) && s.broken && p.submitted == 0);
    ta_stream_end(&s);
    CHECK(!s.broken && s.session == 0);
}

/* Same sector as tests/reception/test_archive.py (test_meme_format_que_le_firmware): both sides read these bytes. */
static void test_reference_sector(void)
{
    card_t c = card_new(10);
    ta_dev_t d = dev_of(&c);
    ta_t a;
    CHECK(ta_mount(&a, &d, io, 0x01020304u));
    a.next_seq = 5;
    a.sent_seq = 5;
    CHECK(ta_write(&a, 9, TA_FLAG_FIRST, "dCipher", 7));
    const uint8_t *h = c.mem + (size_t)TA_DATA_LBA * TA_BLOCK;
    static const uint8_t want[24] = {0x44, 0x43, 0x41, 0x52, 0x04, 0x03, 0x02, 0x01, 5,    0,    0,    0,
                                     9,    0,    0,    0,    7,    0,    1,    0,    0x4b, 0x47, 0x6d, 0x56};
    CHECK(memcmp(h, want, sizeof(want)) == 0 && memcmp(h + TA_SECTOR_HEADER, "dCipher", 7) == 0);
    free(c.mem);
}

static void test_probe(void)
{
    uint32_t positions = 0;
    card_t good = card_new(300000); /* ~1.2 GB */
    ta_dev_t d = dev_of(&good);
    ta_t a;
    CHECK(ta_mount(&a, &d, io, 4) && write_n(&a, 3, 1));
    CHECK(ta_probe(&d, io, 0x1234u, &positions) == 0 && positions > 64 && positions <= TA_PROBE_MAX);
    CHECK(ta_mount(&a, &d, io, 5) && a.formatted && a.card_id == 5); /* new archive after the check */

    card_t wrap = card_new(300000);
    wrap.wrap = 1u << 18; /* 128 MB of real memory */
    ta_dev_t dw = dev_of(&wrap);
    CHECK(ta_probe(&dw, io, 0x1234u, &positions) > 0);

    card_t lost = card_new(300000);
    lost.discard = 600000; /* writes lost beyond ~300 MB */
    ta_dev_t dl = dev_of(&lost);
    CHECK(ta_probe(&dl, io, 0x99u, &positions) > 0);

    good.fail_write = true;
    CHECK(ta_probe(&d, io, 1, &positions) == -1);
    good.fail_write = false;
    good.cut_after_blocks = (long)positions; /* everything written, except erasing the checkpoints */
    CHECK(ta_probe(&d, io, 1, &positions) == -1);
    good.cut_after_blocks = -1;
    good.fail_read = true;
    CHECK(ta_probe(&d, io, 1, &positions) == (int32_t)positions); /* nothing reads back */

    card_t tiny = card_new(1);
    ta_dev_t dt = dev_of(&tiny);
    CHECK(ta_probe(&dt, io, 1, &positions) == -1);
    free(tiny.mem);
    free(lost.mem);
    free(wrap.mem);
    free(good.mem);
}

static void test_lazy_sent(void)
{
    /* Upload confirmed: checkpoint every TA_CHECKPOINT_EVERY sectors only (wear). After a power cut, the NAS receives
     * again the sectors confirmed since the last one: it recognises them. */
    card_t c = card_new(1000);
    ta_dev_t d = dev_of(&c);
    ta_t a;
    CHECK(ta_mount(&a, &d, io, 3));
    CHECK(write_n(&a, 600, 1));
    uint32_t gen = a.generation, saved = a.sent_saved;
    CHECK(saved == 1 && ta_mark_sent(&a, 100) && a.sent_seq == 100 && a.generation == gen);
    ta_t b;
    CHECK(ta_mount(&b, &d, io, 3));
    CHECK(b.sent_seq == 1 && b.next_seq == 601 && b.overwritten == 0);
    CHECK(ta_mark_sent(&a, 1 + TA_CHECKPOINT_EVERY - 1) && a.generation == gen);
    CHECK(ta_mark_sent(&a, 1 + TA_CHECKPOINT_EVERY) && a.generation == gen + 1 && a.sent_saved == a.sent_seq);
    CHECK(ta_mount(&b, &d, io, 3));
    CHECK(b.sent_seq == 1 + TA_CHECKPOINT_EVERY);
    c.fail_write = true; /* checkpoint impossible: the upload is confirmed in memory anyway, but reported */
    CHECK(!ta_mark_sent(&a, 1 + 2 * TA_CHECKPOINT_EVERY) && a.sent_seq == 1 + 2 * TA_CHECKPOINT_EVERY);
    free(c.mem);

    /* Small card: everything is sent but not recorded; the card wraps around. The checkpoint is written before
     * overwriting a sent sector, mounting counts nothing as lost. */
    card_t e = card_new(10);
    ta_dev_t de = dev_of(&e);
    ta_t f;
    CHECK(ta_mount(&f, &de, io, 9));
    CHECK(write_n(&f, 10, 1) && ta_mark_sent(&f, 11) && f.sent_saved == 1);
    gen = f.generation;
    CHECK(write_n(&f, 1, 2) && f.generation == gen + 1 && f.sent_saved == 11 && f.overwritten == 0);
    CHECK(write_n(&f, 3, 2));
    ta_t g;
    CHECK(ta_mount(&g, &de, io, 9));
    CHECK(g.overwritten == 0 && g.sent_seq == 11 && g.next_seq == 15 && sector_is(&g, 14, 2));
    free(e.mem);
}

/* ---- simulated NOR flash: writing only turns 1s into 0s, like the real one ---- */
typedef struct {
    uint8_t *mem;
    uint32_t size;
    int erases;
    bool fail_write;
    bool fail_erase;
} nor_t;

static bool nor_read(void *ctx, uint32_t off, void *buf, size_t len)
{
    nor_t *n = ctx;
    if (off + len > n->size) {
        return false;
    }
    memcpy(buf, n->mem + off, len);
    return true;
}

static bool nor_write(void *ctx, uint32_t off, const void *buf, size_t len)
{
    nor_t *n = ctx;
    if (n->fail_write || off + len > n->size) {
        return false;
    }
    const uint8_t *p = buf;
    for (size_t i = 0; i < len; i++) {
        n->mem[off + i] &= p[i];
    }
    return true;
}

static bool nor_erase(void *ctx, uint32_t off)
{
    nor_t *n = ctx;
    if (n->fail_erase || off % TA_SECTOR_SIZE || off >= n->size) {
        return false;
    }
    n->erases++;
    memset(n->mem + off, 0xFF, TA_SECTOR_SIZE);
    return true;
}

static ta_flash_t nor_new(nor_t *n, uint32_t sectors)
{
    memset(n, 0, sizeof(*n));
    n->size = sectors * TA_SECTOR_SIZE;
    n->mem = malloc(n->size);
    memset(n->mem, 0xFF, n->size);
    return (ta_flash_t){.ctx = n, .size = n->size, .read = nor_read, .write = nor_write, .erase = nor_erase};
}

static void test_flash(void)
{
    nor_t n;
    ta_flash_t fl = nor_new(&n, 2 + 20);
    ta_dev_t d;
    ta_flash_dev(&d, &fl);
    CHECK(d.blocks == TA_DATA_LBA + 20u * TA_SECTOR_BLOCKS);
    ta_t a;
    CHECK(ta_mount(&a, &d, io, 0x5A));
    CHECK(a.formatted && a.sectors == 20 && n.erases == 2); /* both checkpoint copies */
    CHECK(n.mem[0] != 0xFF && n.mem[TA_SECTOR_SIZE] != 0xFF && n.mem[2 * TA_SECTOR_SIZE] == 0xFF);
    /* More than one lap: each rewritten sector is erased first, otherwise the NOR flash would mix old and new. */
    CHECK(write_n(&a, 45, 4) && a.overwritten == 25 && sector_is(&a, 45, 4) && sector_is(&a, 26, 4));
    CHECK(n.mem[2 * TA_SECTOR_SIZE] != 0xFF);
    ta_t b;
    CHECK(ta_mount(&b, &d, io, 0x77));
    CHECK(!b.formatted && b.card_id == 0x5A && b.next_seq == 46 && b.sent_seq == 26 && sector_is(&b, 30, 4));

    /* Only archive writes go through: a checkpoint block, or a whole aligned sector. */
    uint8_t buf[TA_SECTOR_SIZE] = {0};
    CHECK(!d.write(d.ctx, TA_DATA_LBA, buf, 1));
    CHECK(!d.write(d.ctx, TA_DATA_LBA + 1, buf, TA_SECTOR_BLOCKS));
    CHECK(!d.write(d.ctx, 0, buf, 2));
    CHECK(!d.write(d.ctx, 5, buf, 1)); /* between the checkpoints and the data: nothing */
    CHECK(!d.read(d.ctx, 5, buf, 1));
    CHECK(!d.read(d.ctx, TA_DATA_LBA + 20u * TA_SECTOR_BLOCKS - 1, buf, 2)); /* beyond the partition */
    CHECK(d.read(d.ctx, TA_DATA_LBA + 20u * TA_SECTOR_BLOCKS - 1, buf, 1));
    n.fail_erase = true;
    CHECK(!write_n(&b, 1, 5) && b.write_errors == 1);
    n.fail_erase = false;
    n.fail_write = true;
    CHECK(!write_n(&b, 1, 5) && b.write_errors == 2);
    free(n.mem);

    /* Partition too small for two data sectors: refused. */
    ta_flash_t tiny = nor_new(&n, 3);
    ta_flash_dev(&d, &tiny);
    CHECK(!ta_mount(&a, &d, io, 1));
    free(n.mem);
    tiny = nor_new(&n, 2);
    ta_flash_dev(&d, &tiny);
    CHECK(d.blocks == 0 && !ta_mount(&a, &d, io, 1));
    free(n.mem);
}

int main(void)
{
    test_probe();
    test_reference_sector();
    test_format_and_mount();
    test_refuses();
    test_checkpoint_period();
    test_power_cut();
    test_torn_checkpoint();
    test_wrap_and_overwrite();
    test_sent_and_skip();
    test_lazy_sent();
    test_flash();
    test_stale_and_geometry();
    test_partition_moved();
    test_write_failure();
    test_stream();
    test_stream_loss();
    printf("tcarchive: %d checks, %d failure(s)\n", checks, failures);
    return failures == 0 ? 0 : 1;
}
