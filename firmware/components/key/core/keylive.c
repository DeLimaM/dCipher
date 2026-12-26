#include "keylive.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FPS_WINDOW_MS 1000u

#define BOARD_KEYS                                                                                                     \
    "link_fps" "link_age_ms" "link_cpu0" "link_cpu1" "link_ram_kb" "link_uptime_min" "link_firmware" "link_table"

/* The longest record: its header, every output with the longest key and value, the board's values, END. */
_Static_assert(sizeof "DCV1 4294967295\n" - 1 + LIVE_MAX_OUTPUTS * ((LIVE_KEY_SIZE - 1) + 1 + LIVE_VALUE_CHARS + 1) +
                       sizeof BOARD_KEYS - 1 + KEYLIVE_BOARD_VALUES * (1 + RECORD_VALUE_CHARS + 1) +
                       sizeof "END 4294967295 ffff\n" - 1 <=
                   RECORD_SIZE,
               "a record always fits");

void keylive_init(keylive_t *k, const live_table_t *table, live_state_t *state, uint32_t now_ms)
{
    memset(k, 0, sizeof *k);
    k->table = table;
    k->state = state;
    k->window_ms = now_ms;
    live_reset(state, table);
}

void keylive_packet(keylive_t *k, const bl_header_t *h)
{
    bl_iter_t it;
    bl_iter_init(&it, h);
    bl_frame_t f;
    uint32_t t_ms;
    while (bl_iter_next(&it, &f, &t_ms)) {
        live_frame(k->state, t_ms / 1000.0, f.id, f.data, f.dlc);
        k->frames++;
        k->window_frames++;
    }
    k->any_frame = true; /* never empty: the sender hands over a packet once it holds a frame */
    k->frame_at_ms = h->base_ms;
}

static void number(record_value *v, const char *key, uint32_t n)
{
    v->key = key;
    snprintf(v->value, sizeof v->value, "%lu", (unsigned long)n);
}

/* The characters of `text` without those equal to `skip`; too long for a value, it stops at its last dash that fits.
 * No value when none is left. */
static unsigned word(record_value *v, const char *key, const char *text, char skip)
{
    unsigned n = 0, dash = 0;
    for (; *text && n < RECORD_VALUE_CHARS; text++) {
        if (*text == '-')
            dash = n;
        if (*text != skip)
            v->value[n++] = *text;
    }
    if (*text && dash > 0)
        n = dash;
    v->value[n] = 0;
    v->key = key;
    return n > 0;
}

uint32_t keylive_record(keylive_t *k, uint32_t now_ms, const keylive_board *board, uint8_t out[RECORD_SIZE])
{
    if (now_ms - k->window_ms >= FPS_WINDOW_MS) {
        k->fps = (uint32_t)((uint64_t)k->window_frames * 1000u / (now_ms - k->window_ms));
        k->window_ms = now_ms;
        k->window_frames = 0;
    }
    if (k->records > 0 && k->frames == k->frames_recorded)
        return 0;
    record_value values[KEYLIVE_MAX_VALUES];
    unsigned n = 0;
    for (unsigned i = 0; i < k->table->noutputs; i++) {
        if (live_format(k->state, i, values[n].value)) {
            values[n].key = k->table->out[i].key;
            n++;
        }
    }
    number(&values[n++], "link_fps", k->fps);
    if (k->any_frame)
        number(&values[n++], "link_age_ms", now_ms - k->frame_at_ms);
    static const char *const cpu_keys[KEYLIVE_CORES] = {"link_cpu0", "link_cpu1"};
    for (unsigned core = 0; core < KEYLIVE_CORES; core++) {
        if (board->cpu_known[core])
            number(&values[n++], cpu_keys[core], board->cpu_percent[core]);
    }
    if (board->ram_min > 0)
        number(&values[n++], "link_ram_kb", board->ram_min / 1024u);
    number(&values[n++], "link_uptime_min", now_ms / 60000u);
    if (board->firmware != NULL)
        n += word(&values[n], "link_firmware", board->firmware, ' ');
    n += word(&values[n], "link_table", k->table->version, '-');
    uint32_t seq = k->seq + 1u == 0 ? 1u : k->seq + 1u;
    record_encode(seq, values, n, out); /* never refused: seq is not 0, no value is empty, and it fits (above) */
    k->seq = seq;
    k->records++;
    k->frames_recorded = k->frames;
    return seq;
}

/* ------------------------------------------------------------------------------------------- self-test ---- */

static uint32_t next(uint32_t *x)
{
    *x ^= *x << 13;
    *x ^= *x >> 17;
    *x ^= *x << 5;
    return *x;
}

/* A frame that some signal of the table reads: a broadcast frame, or a single-frame answer to its PID or DID. */
static uint32_t made_up_frame(const live_table_t *t, uint32_t *x, uint8_t data[8])
{
    for (unsigned b = 0; b < 8; b++)
        data[b] = (uint8_t)(next(x) >> 8);
    const live_signal_t *sig = &t->sig[next(x) % t->nsignals];
    if (sig->kind == LIVE_BC)
        return sig->ident;
    if (sig->kind == LIVE_SIG && sig->service == 0x22) {
        data[0] = 6; /* 0x62 <DID> A B C */
        data[1] = 0x62;
        data[2] = (uint8_t)(sig->ident >> 8);
        data[3] = (uint8_t)sig->ident;
    } else {
        data[0] = 5; /* 0x41 <PID> A B C D; a computed signal's draw makes an answer to its first byte as PID */
        data[1] = 0x41;
        data[2] = (uint8_t)sig->ident;
    }
    return 0x7E8;
}

void keylive_selftest(const live_table_t *table, live_state_t *scratch, uint32_t frames, uint64_t (*clock_us)(void),
                      const keylive_format_case *formats, unsigned nformats, const keylive_parse_case *numbers,
                      unsigned nnumbers, keylive_selftest_result *out)
{
    memset(out, 0, sizeof *out);
    live_reset(scratch, table);
    uint32_t x = 0x2545F491u;
    uint64_t start = clock_us();
    for (uint32_t i = 0; i < frames && table->nsignals > 0; i++) {
        uint8_t data[8];
        uint32_t id = made_up_frame(table, &x, data);
        live_frame(scratch, i * 0.001, id, data, 8);
    }
    uint64_t spent = clock_us() - start;
    out->frames = table->nsignals > 0 ? frames : 0;
    out->decode_us = spent > UINT32_MAX ? UINT32_MAX : (uint32_t)spent;
    live_reset(scratch, table);

    for (unsigned i = 0; i < nformats; i++) {
        double v;
        memcpy(&v, &formats[i].bits, sizeof v);
        char text[48];
        snprintf(text, sizeof text, "%.*f", formats[i].digits, v);
        out->formats++;
        out->formats_bad += strcmp(text, formats[i].text) != 0;
    }
    for (unsigned i = 0; i < nnumbers; i++) {
        double v = strtod(numbers[i].text, NULL);
        uint64_t bits;
        memcpy(&bits, &v, sizeof bits);
        out->numbers++;
        out->numbers_bad += bits != numbers[i].bits;
    }
}
