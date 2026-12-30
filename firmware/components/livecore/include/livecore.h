/*
 * Live decoding, in plain C (also built on the host): bus frames → signal values → the values shown by the MediaNav
 * dashboard, and the packet that carries them.
 *
 * No decoding rule is held here: everything comes from a table drawn from definitions.yaml
 * (src/dcipher/domain/boardtables/live_table.py), so that a new formula never needs a flash. The meaning is the NAS decoder's (src/dcipher/domain/signals/decoder.py), kept value for value:
 *   - single-frame answers from 0x7E8-0x7EF, services 0x41 and 0x62, several identifiers per answer;
 *   - broadcast frames: a value is kept only when it changes, and not before `min_period` since the last change;
 *   - derived signals recomputed, in table order, when one of their triggers was just decoded and all their inputs
 *     have a value;
 *   - formulas evaluated with Python's types: integers stay integers until a division or a float constant, `//` and
 *     `%` round towards minus infinity, bit operations refuse a float;
 *   - one counter flow at most (entries.py, `Flow`): a counter's steps over a sliding window made into a rate,
 *     and that rate over the mean speed of the same span; with no change for `gap` seconds the rate drops to 0 on the
 *     next frame. A quantity per distance with no value (too slow, no speed) is NaN: its source then gives way.
 * Multi-frame answers are not reassembled: none of the polled signals needs one.
 * A shown value follows the NAS catalogue (domain/analysis/measure_catalog.py): each source keeps its last raw value that passes its
 * filter (`valid`: the only raw values kept, `skip`: raw values dropped, as if not received); the first source that
 * has one gives the value, times its factor, plus its offset, then capped.
 *
 * Table text, one directive per line, identifiers in hexadecimal, other numbers in decimal:
 *   dcipher-decode 1
 *   etag <16 hex>
 *   version <word>
 *   signals <n>                                   number of sig, bc and der lines, which follow, numbered from 0
 *   sig <name> <service 01|22> <ident> <bytes> <rpn>
 *   bc <name> <can id> <bytes> <min period s> <rpn>
 *   der <name> <triggers> <index>... <rpn>
 *   rate <name> <counter index> <modulo> <max step> <window s> <min span s> <emit every s> <gap s> <restart s>
 *   per <name> <rate index> <speed index> <factor> <scale> <min speed>
 *   out <key> <digits> <cap|-> <sources> (<index> <factor> <offset> <nvalid> <raw>... <nskip> <raw>...)...
 *   end <number of out lines>
 * <rpn>: the formula in postfix form, tokens separated by spaces: A-H (data bytes), #<index> (a signal's value),
 * numbers (an integer without '.', 'e' or 'n'; a float otherwise), operators + - * / // % & | ^ << >>, neg, abs,
 * min<n>, max<n>. Unknown directives are ignored (added by a newer NAS).
 *
 * Packet (ESP-NOW v2, at most LIVE_PACKET_MAX bytes), text:
 *   DCL1 <seq>
 *   <key> <value>      one line per value shown, values the board has not seen yet are left out
 *   ...                lines added by the sender (link_fps)
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define LIVE_MAX_SIGNALS 160u
#define LIVE_MAX_TOKENS 2048u
#define LIVE_MAX_CONSTS 384u
#define LIVE_MAX_OUTPUTS 24u
#define LIVE_MAX_SOURCES 4u
#define LIVE_MAX_TRIGGERS 4u
#define LIVE_MAX_FILTER 8u /* raw values of a source's `valid` or `skip` list */
#define LIVE_MAX_STACK 16u
#define LIVE_NAME_SIZE 24u
#define LIVE_KEY_SIZE 20u
#define LIVE_ETAG_SIZE 17u
#define LIVE_VERSION_SIZE 24u
#define LIVE_VALUE_CHARS 11u /* VALUE_CHARS of the dashboard's values file */
#define LIVE_PACKET_MAX 1470u /* ESP_NOW_MAX_DATA_LEN_V2 */
#define LIVE_FLOW_RING 64u  /* counter steps and speed samples a flow keeps (FLOW_RING of entries.py) */
#define LIVE_NO_SIGNAL 0xFFFFu

typedef enum { LIVE_SIG, LIVE_BC, LIVE_DER, LIVE_RATE, LIVE_PER } live_kind_t;

typedef struct {
    uint8_t op;
    uint8_t arity; /* min<n>, max<n> */
    uint16_t arg;  /* byte, signal or constant index */
} live_token_t;

typedef struct {
    char name[LIVE_NAME_SIZE];
    uint8_t kind;   /* live_kind_t */
    uint8_t nbytes; /* sig, bc */
    uint8_t service;
    uint8_t ntrig;
    uint16_t ident;  /* sig: PID or DID; bc: CAN identifier */
    uint16_t first;  /* first token */
    uint16_t ntokens;
    uint16_t trig[LIVE_MAX_TRIGGERS];
    double min_period;
} live_signal_t;

typedef struct {
    uint16_t signal;
    uint8_t nvalid; /* 0: every raw value is kept */
    uint8_t nskip;
    double factor;
    double offset;
    double valid[LIVE_MAX_FILTER];
    double skip[LIVE_MAX_FILTER];
} live_source_t;

typedef struct {
    char key[LIVE_KEY_SIZE];
    uint8_t digits;
    uint8_t nsources;
    bool has_cap;
    double cap; /* ceiling applied after factor and offset */
    live_source_t src[LIVE_MAX_SOURCES];
} live_output_t;

/* The parsed table; the state of the decoding lives beside it (live_state_t). */
typedef struct {
    char etag[LIVE_ETAG_SIZE];
    char version[LIVE_VERSION_SIZE];
    uint16_t nsignals;
    uint16_t ntokens;
    uint16_t nconsts;
    uint16_t noutputs;
    live_signal_t sig[LIVE_MAX_SIGNALS];
    live_token_t tok[LIVE_MAX_TOKENS];
    double konst[LIVE_MAX_CONSTS];
    bool konst_int[LIVE_MAX_CONSTS];
    live_output_t out[LIVE_MAX_OUTPUTS];
    bool watched[LIVE_MAX_SIGNALS]; /* a source of some output */
    /* the counter flow: its rate and per signals (LIVE_NO_SIGNAL: none), inputs and constants */
    struct {
        uint16_t rate, per, counter, speed;
        double modulo, max_step, window, min_span, emit_every, gap, restart;
        double factor, scale, min_speed;
    } flow;
    /* broadcast signals by CAN identifier: sorted (identifier, signal) pairs, table order kept within an identifier */
    uint16_t nbc;
    uint16_t bc_id[LIVE_MAX_SIGNALS];
    uint16_t bc_sig[LIVE_MAX_SIGNALS];
} live_table_t;

typedef struct {
    const live_table_t *table;
    double value[LIVE_MAX_SIGNALS];
    double changed_at[LIVE_MAX_SIGNALS]; /* bc: time of the last kept change */
    bool has[LIVE_MAX_SIGNALS];
    /* per output source: last raw value that passed its filter */
    double kept[LIVE_MAX_OUTPUTS][LIVE_MAX_SOURCES];
    bool has_kept[LIVE_MAX_OUTPUTS][LIVE_MAX_SOURCES];
    /* the counter flow: last counter value, start of its span, counter steps and speed samples (oldest first) */
    struct {
        bool started, emitted, in_gap;
        double prev_ts, prev_value, since, last_emit;
        double step_ts[LIVE_FLOW_RING], step[LIVE_FLOW_RING];
        double speed_ts[LIVE_FLOW_RING], speed[LIVE_FLOW_RING];
        uint8_t step_first, nsteps, speed_first, nspeeds;
    } flow;
    /* signals decoded by the last live_frame call, in the NAS decoder's sample order */
    uint16_t nupdated;
    uint16_t updated[2u * LIVE_MAX_SIGNALS];
    uint32_t formula_errors;
} live_state_t;

/* False if the text is not a valid table (first bad line in *bad_line when not NULL, 0 for a missing end); *out is
 * only meaningful when it passes. */
bool live_table_parse(const char *text, size_t len, live_table_t *out, unsigned *bad_line);

/* Forgets every value, for a new table or a new trip. */
void live_reset(live_state_t *s, const live_table_t *t);

/* One frame from the bus at time `ts` (seconds). Returns the number of signals decoded (also in s->updated). */
unsigned live_frame(live_state_t *s, double ts, uint32_t id, const uint8_t *data, uint8_t dlc);

/* A shown value, formatted: first source that has kept a value, times its factor, plus its offset, capped, `digits`
 * decimals, "-0" written "0"; a source whose result is not finite gives way to the next.
 * False when no source has a value or the text would not fit in LIVE_VALUE_CHARS. */
bool live_format(const live_state_t *s, unsigned output, char text[LIVE_VALUE_CHARS + 1]);

/* The packet for `seq`: header, the values shown, then `extra` (complete lines, may be NULL). Returns its length,
 * 0 if it does not fit in `cap` or LIVE_PACKET_MAX. */
size_t live_packet(const live_state_t *s, uint32_t seq, const char *extra, char *buf, size_t cap);
