/*
 * The key's live values: the raw bus handed over by the recorder (buslink.h) decoded by the live core (livecore.h, the
 * NAS decoder's meaning), then written as records of the values file (record.h) that dash.exe reads.
 *
 * - Frames come in the packets the receiver accepted, timed by the board's clock: the decoding uses those times, as
 *   the NAS does with the archive's.
 * - A record is prepared every KEYLIVE_PERIOD_MS. A new one, with the next number, only when frames arrived since the
 *   last: on a silent bus the record stays the same and dash.exe turns stale by itself, after its STALE_MS. The very
 *   first record is always written, with the link's values alone.
 * - Values: each output of the table that has one, in table order, then the board's: link_fps (frames received in the
 *   last second), link_age_ms (since the first frame of the last packet, the oldest a value just decoded can be),
 *   link_cpu0 and link_cpu1 (load of each core, percent, once read), link_ram_kb (least internal RAM left since the
 *   boot), link_uptime_min, link_firmware and link_table (version of the decoding table, without its dashes).
 *
 * The self-test runs the core on made-up frames to time it, and checks that this C library formats ("%.*f") and
 * reads (strtod) numbers as the laptop does, on cases computed there (format_cases.h).
 *
 * Times are milliseconds given by the caller. No allocation, no I/O: built for the board and for the laptop's tests.
 */
#ifndef KEYLIVE_H
#define KEYLIVE_H

#include <stdbool.h>
#include <stdint.h>

#include "buslink.h"
#include "livecore.h"
#include "record.h"

#define KEYLIVE_PERIOD_MS 50u
#define KEYLIVE_CORES 2u
#define KEYLIVE_BOARD_VALUES 8u
#define KEYLIVE_MAX_VALUES (LIVE_MAX_OUTPUTS + KEYLIVE_BOARD_VALUES)

/* What the board says of itself. */
typedef struct {
    bool cpu_known[KEYLIVE_CORES];
    uint8_t cpu_percent[KEYLIVE_CORES];
    uint32_t ram_min; /* bytes; 0: not read yet */
    const char *firmware; /* NULL or empty: no value */
} keylive_board;

typedef struct {
    const live_table_t *table;
    live_state_t *state; /* the caller's: large, kept in PSRAM on the board */
    uint32_t frames;  /* decoded since start */
    uint32_t records; /* records written */
    uint32_t seq;
    bool any_frame;
    uint32_t frame_at_ms; /* first frame of the last packet, board's uptime */
    uint32_t frames_recorded; /* `frames` when the last record was written */
    uint32_t window_ms, window_frames, fps;
} keylive_t;

void keylive_init(keylive_t *k, const live_table_t *table, live_state_t *state, uint32_t now_ms);

/* The frames of a packet the receiver accepted (bl_rx_packet). */
void keylive_packet(keylive_t *k, const bl_header_t *h);

/* Every KEYLIVE_PERIOD_MS: writes the next record into `out` (RECORD_SIZE bytes) and returns its number, or 0 when
 * nothing came since the last one (`out` untouched). `now_ms`: the board's uptime. */
uint32_t keylive_record(keylive_t *k, uint32_t now_ms, const keylive_board *board, uint8_t out[RECORD_SIZE]);

typedef struct {
    uint64_t bits; /* the double */
    uint8_t digits;
    const char *text; /* "%.*f" on the laptop */
} keylive_format_case;

typedef struct {
    const char *text;
    uint64_t bits; /* what the laptop reads */
} keylive_parse_case;

typedef struct {
    uint32_t frames;
    uint32_t decode_us;
    uint32_t formats, formats_bad;
    uint32_t numbers, numbers_bad;
} keylive_selftest_result;

/* `frames` made-up frames for the table's broadcast identifiers and answers, decoded into `scratch` (reset before
 * and after), timed with `clock_us`; then each case formatted and read. */
void keylive_selftest(const live_table_t *table, live_state_t *scratch, uint32_t frames, uint64_t (*clock_us)(void),
                      const keylive_format_case *formats, unsigned nformats, const keylive_parse_case *numbers,
                      unsigned nnumbers, keylive_selftest_result *out);

#endif
