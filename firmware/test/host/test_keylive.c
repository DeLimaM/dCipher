/* Host tests of the MediaNav key's live values (medianav/waveshare/core/keylive.c): packets from the WiCAN decoded
 * into records of the values file, and the self-test of the C library's number formatting. */
#include "keylive.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "format_cases.h"
#include "live_table.h"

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

#define COUNT(a) (sizeof(a) / sizeof((a)[0]))

static live_table_t table;
static live_state_t state;

/* One packet of the WiCAN's boot `boot` holding `n` frames, parsed as the key receives it. */
static bl_header_t packet(bl_packet_t *p, uint32_t boot, uint32_t first, uint32_t t_ms, const bl_frame_t *f,
                          unsigned n)
{
    bl_packet_begin(p, boot, 1, first, t_ms);
    for (unsigned i = 0; i < n; i++)
        bl_packet_add(p, &f[i], t_ms + i);
    bl_header_t h;
    CHECK(bl_parse(p->buf, p->len, &h));
    return h;
}

/* The record's text up to its END line. */
static const char *text(const uint8_t *record)
{
    static char t[RECORD_SIZE + 1];
    memcpy(t, record, RECORD_SIZE);
    t[RECORD_SIZE] = 0;
    char *end = strstr(t, "END ");
    if (end)
        *end = 0;
    return t;
}

static void test_records(void)
{
    keylive_t k;
    uint8_t out[RECORD_SIZE];
    keylive_init(&k, &table, &state, 5000);
    /* the first record: the link's values alone */
    CHECK(keylive_record(&k, 5000, 0, out) == 1);
    CHECK(strcmp(text(out), "DCV1 1\nlink_fps 0\nlink_drops 0\n") == 0);
    CHECK(keylive_record(&k, 5100, 0, out) == 0); /* nothing came */

    bl_packet_t p;
    bl_frame_t intake = {.id = 0x7E8, .dlc = 8, .data = {0x03, 0x41, 0x0F, 0x50, 0x55, 0x55, 0x55, 0x55}};
    bl_header_t h = packet(&p, 77, 0, 1000, &intake, 1);
    keylive_packet(&k, &h, 5150);
    CHECK(k.frames == 1 && k.any_frame && k.frame_at_ms == 5150);
    CHECK(keylive_record(&k, 5200, 3, out) == 2);
    CHECK(strcmp(text(out), "DCV1 2\nintake_temp 40\nlink_fps 0\nlink_age_ms 50\nlink_drops 3\n") == 0);
    const char *end = strstr((const char *)out, "END 2 ");
    CHECK(end != NULL && out[RECORD_SIZE - 1] == '\n');

    /* a probe changes nothing; frames per second over the last second */
    bl_header_t probe = packet(&p, 77, 1, 1100, NULL, 0);
    keylive_packet(&k, &probe, 5300);
    CHECK(k.frame_at_ms == 5150 && keylive_record(&k, 6000, 3, out) == 0 && k.fps == 1);
    bl_frame_t many[4] = {intake, intake, intake, intake};
    h = packet(&p, 77, 1, 1200, many, 4);
    keylive_packet(&k, &h, 6100);
    CHECK(keylive_record(&k, 6500, 3, out) == 3 && k.fps == 1); /* the window is not over */
    CHECK(keylive_record(&k, 7000, 3, out) == 0 && k.fps == 4);

    /* a new boot of the WiCAN: its values and clock start over */
    bl_frame_t other = {.id = 0x7E8, .dlc = 8, .data = {0x03, 0x41, 0x0B, 0x05}};
    h = packet(&p, 78, 0, 20, &other, 1);
    keylive_packet(&k, &h, 7100);
    CHECK(k.resets == 1 && k.boot == 78);
    CHECK(keylive_record(&k, 7200, 3, out) == 4);
    CHECK(strstr(text(out), "intake_temp") == NULL);

    /* the number goes on from 1 after the last one, never 0 */
    k.seq = UINT32_MAX;
    keylive_packet(&k, &h, 7300);
    CHECK(keylive_record(&k, 7400, 0, out) == 1);
}

static uint64_t fake_us;

static uint64_t fake_clock(void)
{
    fake_us += 1500;
    return fake_us;
}

static uint64_t slow_clock(void)
{
    fake_us += 1ull << 40;
    return fake_us;
}

static void test_selftest(void)
{
    keylive_selftest_result r;
    keylive_selftest(&table, &state, 5000, fake_clock, KEYLIVE_FORMAT_CASES, COUNT(KEYLIVE_FORMAT_CASES),
                     KEYLIVE_PARSE_CASES, COUNT(KEYLIVE_PARSE_CASES), &r);
    /* this C library formats and reads as Python does: the cases are right */
    CHECK(r.frames == 5000 && r.decode_us == 1500);
    CHECK(r.formats == COUNT(KEYLIVE_FORMAT_CASES) && r.formats_bad == 0);
    CHECK(r.numbers == COUNT(KEYLIVE_PARSE_CASES) && r.numbers_bad == 0);
    CHECK(r.formats > 1000 && r.numbers > 200);
    /* the state is left empty */
    keylive_selftest(&table, &state, 20000, fake_clock, NULL, 0, NULL, 0, &r);
    for (unsigned i = 0; i < table.noutputs; i++) {
        char v[LIVE_VALUE_CHARS + 1];
        CHECK(!live_format(&state, i, v));
    }

    keylive_format_case wrong_format = {KEYLIVE_FORMAT_CASES[0].bits, KEYLIVE_FORMAT_CASES[0].digits, "nope"};
    keylive_parse_case wrong_number = {"0.1", 0};
    keylive_selftest(&table, &state, 1, slow_clock, &wrong_format, 1, &wrong_number, 1, &r);
    CHECK(r.formats_bad == 1 && r.numbers_bad == 1 && r.decode_us == UINT32_MAX);

    static live_table_t empty;
    empty = table;
    empty.nsignals = 0; /* a table without signals: nothing to time */
    keylive_selftest(&empty, &state, 100, fake_clock, NULL, 0, NULL, 0, &r);
    CHECK(r.frames == 0);
}

int main(void)
{
    const char *t = LIVE_TABLE_DEFAULT;
    if (!live_table_parse(t, strlen(t), &table, NULL)) {
        fprintf(stderr, "the fallback table is refused\n");
        return 1;
    }
    test_records();
    test_selftest();
    printf("test_keylive: %d checks, %d failures\n", checks, failures);
    return failures != 0;
}
