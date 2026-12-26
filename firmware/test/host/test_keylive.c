/* Host tests of the MediaNav key's live values (components/key/core/keylive.c): packets from the WiCAN decoded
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

/* One packet holding `n` frames, parsed as the key receives it. */
static bl_header_t packet(bl_packet_t *p, uint32_t first, uint32_t t_ms, const bl_frame_t *f, unsigned n)
{
    bl_packet_begin(p, 1, first, t_ms);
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
    keylive_board board = {.firmware = "auto-7"};
    snprintf(table.version, sizeof table.version, "2026-12-16.1");
    keylive_init(&k, &table, &state, 5000);
    /* the first record: the board's values alone, those it has */
    CHECK(keylive_record(&k, 5000, &board, out) == 1);
    CHECK(strcmp(text(out), "DCV1 1\nlink_fps 0\nlink_uptime_min 0\nlink_firmware auto-7\nlink_table 20261216.1\n") == 0);
    CHECK(keylive_record(&k, 5050, &board, out) == 0); /* nothing came */

    bl_packet_t p;
    bl_frame_t coolant = {.id = 0x5DA, .dlc = 8, .data = {0x32, 0x77, 0x00, 0x00, 0x7D, 0x34, 0x0C, 0x00}};
    bl_header_t h = packet(&p, 0, 5120, &coolant, 1);
    keylive_packet(&k, &h);
    CHECK(k.frames == 1 && k.any_frame && k.frame_at_ms == 5120);
    board = (keylive_board){.cpu_known = {true, true}, .cpu_percent = {41, 100}, .ram_min = 90 * 1024 + 1023,
                            .firmware = "8301bb4-dirty"}; /* too long: cut at its dash */
    CHECK(keylive_record(&k, 5170, &board, out) == 2);
    CHECK(strcmp(text(out), "DCV1 2\ncoolant_can 10\nlink_fps 0\nlink_age_ms 50\nlink_cpu0 41\nlink_cpu1 100\n"
                            "link_ram_kb 90\nlink_uptime_min 0\nlink_firmware 8301bb4\nlink_table 20261216.1\n") == 0);
    const char *end = strstr((const char *)out, "END 2 ");
    CHECK(end != NULL && out[RECORD_SIZE - 1] == '\n');

    /* frames per second over the last second; a core not read yet, no version: no value */
    CHECK(keylive_record(&k, 6000, &board, out) == 0 && k.fps == 1);
    bl_frame_t many[4] = {coolant, coolant, coolant, coolant};
    h = packet(&p, 1, 6100, many, 4);
    keylive_packet(&k, &h);
    CHECK(keylive_record(&k, 6500, &board, out) == 3 && k.fps == 1); /* the window is not over */
    CHECK(keylive_record(&k, 7000, &board, out) == 0 && k.fps == 4);
    board = (keylive_board){.cpu_known = {false, true}, .cpu_percent = {0, 7}};
    table.version[0] = 0;
    keylive_packet(&k, &h);
    CHECK(keylive_record(&k, 3 * 60000 + 59999, &board, out) == 4);
    CHECK(strstr(text(out), "\nlink_cpu1 7\nlink_uptime_min 3\n") != NULL && strstr(text(out), "link_cpu0") == NULL);
    CHECK(strstr(text(out), "link_firmware") == NULL && strstr(text(out), "link_table") == NULL);
    board.firmware = "abcdefghijklmn"; /* no dash to cut at */
    keylive_packet(&k, &h);
    CHECK(keylive_record(&k, 239000, &board, out) == 5);
    CHECK(strstr(text(out), "\nlink_firmware abcdefghijk\n") != NULL);
    board.firmware = "";
    keylive_packet(&k, &h);
    CHECK(keylive_record(&k, 240000, &board, out) == 6 && strstr(text(out), "link_firmware") == NULL);

    /* the number goes on from 1 after the last one, never 0 */
    k.seq = UINT32_MAX;
    keylive_packet(&k, &h);
    CHECK(keylive_record(&k, 240050, &board, out) == 1);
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
