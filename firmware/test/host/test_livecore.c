/* Host tests of the live decoding core: table text and its bounds, frames, formulas, shown values, packet. The
 * meaning against the NAS decoder is tested from Python (tests/domain/test_livetable.py, through livecore_replay.c). */
#include "livecore.h"
#include "live_table.h"

#include <math.h>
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

static live_table_t table;
static live_state_t state;

#define HEAD "dcipher-decode 1\netag 0123456789abcdef\nversion t1\n"

/* 0 speed (354), 1 coolant (5DA), 2 baro (PID 33), 3 boost (DID 2401), 4 rel (derived), 5 ratio (derived) */
static const char TABLE[] = HEAD "signals 6\n"
                                 "bc speed 354 2 0.035 A 256 * B + 0.01 *\n"
                                 "bc coolant 5DA 1 0.0 A 40 -\n"
                                 "sig baro 01 33 1 A\n"
                                 "sig boost 22 2401 2 A 256 * B +\n"
                                 "der rel 2 2 3 #3 1000 / #2 100 / -\n"
                                 "future directive\n"
                                 "der ratio 1 3 #3 #0 1 max2 /\n"
                                 "out speed 0 - 1 0 1.0 0 0 0\n"
                                 "out rel 2 - 2 4 1.0 0 0 0 3 0.001 0 0 0\n"
                                 "out cool 1 - 1 1 -1.0 0 0 0\n"
                                 "end 3\n";

static bool parse(const char *text)
{
    return live_table_parse(text, strlen(text), &table, NULL);
}

static unsigned frame(double ts, uint32_t id, const char *hex)
{
    uint8_t data[8];
    uint8_t n = 0;
    while (n < 8 && hex[2 * n] != '\0') {
        unsigned b;
        sscanf(hex + 2 * n, "%2x", &b);
        data[n++] = (uint8_t)b;
    }
    return live_frame(&state, ts, id, data, n);
}

static bool shown(unsigned out, const char *want)
{
    char text[LIVE_VALUE_CHARS + 1];
    bool ok = live_format(&state, out, text);
    return want == NULL ? !ok : ok && strcmp(text, want) == 0;
}

static void test_parse(void)
{
    unsigned bad = 99;
    CHECK(live_table_parse(TABLE, strlen(TABLE), &table, &bad) && bad == 0);
    CHECK(strcmp(table.etag, "0123456789abcdef") == 0 && strcmp(table.version, "t1") == 0);
    CHECK(table.nsignals == 6 && table.noutputs == 3 && table.nbc == 2);
    CHECK(table.bc_id[0] == 0x354 && table.bc_id[1] == 0x5DA);
    CHECK(table.sig[3].service == 0x22 && table.sig[3].ident == 0x2401 && table.sig[3].nbytes == 2);
    CHECK(table.sig[4].ntrig == 2 && table.sig[4].trig[1] == 3);
    CHECK(table.out[1].nsources == 2 && table.out[1].src[1].factor == 0.001);
    /* broadcast index: sorted by identifier, table order kept within one */
    CHECK(parse(HEAD "signals 3\nbc b 200 1 0 A\nbc a 100 1 0 A\nbc c 200 1 0 A\nout a 0 - 1 1 1 0 0 0\nend 1\n"));
    CHECK(table.bc_id[0] == 0x100 && table.bc_sig[1] == 0 && table.bc_sig[2] == 2);
}

/* The fallback table generated from definitions.yaml and the catalogue (gen_tables.py): taken by the board. */
static void test_fallback_table(void)
{
    unsigned bad = 99;
    CHECK(live_table_parse(LIVE_TABLE_DEFAULT, strlen(LIVE_TABLE_DEFAULT), &table, &bad) && bad == 0);
    CHECK(table.noutputs == 16 && strcmp(table.out[8].key, "coolant_can") == 0 && table.out[8].src[0].nskip == 1);
    CHECK(strcmp(table.out[2].key, "boost_sp_rel_bar") == 0); /* a 16-character key */
}

static void test_parse_refused(void)
{
    static const char *const BAD[] = {
        "",                                                     /* nothing */
        "dcipher-decode 2\n",                                   /* format */
        "nope\n",                                               /* header */
        "dcipher-decode\n",                                     /* no format number */
        "dcipher-decode 1\netagx 0\n",                          /* etag */
        "dcipher-decode 1\netag 0123456789abcdef0\n",           /* etag too long */
        HEAD "\n",                                              /* empty line */
        "dcipher-decode 1\netag 0\nversion\n",                  /* version */
        HEAD "signals 0\n",                                     /* no signal */
        HEAD "signals 161\n",                                   /* over LIVE_MAX_SIGNALS */
        HEAD "signals x\n",                                     /* not a number */
        HEAD "signals -1\n",                                    /* signed */
        HEAD "signals 12345678901234567\n",                     /* too long */
        HEAD "nsignals 1\n",                                    /* count */
        HEAD "signals 1\nsig a 01 0C 1 A\n",                    /* no end */
        HEAD "signals 1\nsig a 01 0C 1 A\nsig b 01 0D 1 A\n",   /* more than announced */
        HEAD "signals 1\nsig aaaaaaaaaaaaaaaaaaaaaaaa 01 0C 1 A\n", /* name too long */
        HEAD "signals 1\nsig\n",                                /* no name */
        HEAD "signals 1\nsig a 03 0C 1 A\n",                    /* service */
        HEAD "signals 1\nsig a 1FF 0C 1 A\n",                   /* service over a byte */
        HEAD "signals 1\nsig a 01 100 1 A\n",                   /* PID over a byte */
        HEAD "signals 1\nsig a 01 0C 0 A\n",                    /* no byte */
        HEAD "signals 1\nsig a 01 0C 9 A\n",                    /* over 8 bytes */
        HEAD "signals 1\nsig a 01 0C 1 B\n",                    /* byte beyond */
        HEAD "signals 1\nsig a 01 0C 1 #0\n",                   /* signal in a polled formula */
        HEAD "signals 1\nsig a 01 0C 1\n",                      /* empty formula */
        HEAD "signals 1\nsig a 01 0C 1 A A\n",                  /* two values left */
        HEAD "signals 1\nsig a 01 0C 1 +\n",                    /* operator without operands */
        HEAD "signals 1\nsig a 01 0C 1 A neg A max3\n",         /* min/max without enough */
        HEAD "signals 1\nsig a 01 0C 1 A foo\n",                /* unknown token */
        HEAD "signals 1\nsig a 01 0C 1 A 1e999 +\n",            /* infinite constant */
        HEAD "signals 1\nsig a 01 0C 1 A 9007199254740992 +\n", /* integer beyond 2^53 */
        HEAD "signals 1\nsig a 01 0C 1 A 123456789012345678901234567890123 +\n", /* constant too long */
        HEAD "signals 1\nsig a 01 0C 1 A 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1 + + + + + + + + + + + + + + + +\n", /* stack */
        HEAD "signals 1\nbc a 1000 1 0 A\n",                    /* CAN identifier */
        HEAD "signals 1\nbc a 100 0 0 A\n",                     /* no byte */
        HEAD "signals 1\nbc a 100 1 -1 A\n",                    /* negative period */
        HEAD "signals 1\nbc a 100 1 x A\n",                     /* period */
        HEAD "signals 1\nbc a 100 1\n",                         /* no period */
        HEAD "signals 1\nbc a 1Z0 1 0 A\n",                     /* hex */
        HEAD "signals 1\nder a 0 #0\n",                         /* no trigger */
        HEAD "signals 1\nder a 5 0 0 0 0 0 #0\n",               /* too many triggers */
        HEAD "signals 1\nder a 1 1 #0\n",                       /* trigger out of the table */
        HEAD "signals 1\nder a 1 0 #1\n",                       /* reference out of the table */
        HEAD "signals 1\nder a 1 0 A\n",                        /* byte in a derived formula */
        HEAD "signals 1\nder a 1 0 #x\n",                       /* reference */
        HEAD "signals 1\nout a 0 - 1 0 1 0 0 0\n",              /* output before the signals */
        HEAD "signals 1\nsig a 01 0C 1 A\nout aaaaaaaaaaaaaaaa 0 - 1 0 1 0 0 0\n", /* key too long */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 7 - 1 0 1 0 0 0\n", /* digits */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0\n",           /* no cap */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 x 1 0 1 0 0 0\n", /* cap */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 inf 1 0 1 0 0 0\n", /* infinite cap */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 - 0\n",       /* no source */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 - 5 0 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1 0 0 0\n", /* sources */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 - 1 1 1 0 0 0\n", /* source out of the table */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 - 1 0 x 0 0 0\n", /* factor */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 - 1 0 1 x 0 0\n", /* offset */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 - 1 0 1 0\n", /* no valid list */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 - 1 0 1 0 9 1 2 3 4 5 6 7 8 9 0\n", /* valid over 8 */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 - 1 0 1 0 2 1 0\n", /* valid shorter than its count */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 - 1 0 1 0 0\n", /* no skip list */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 - 1 0 1 0 0 1 x\n", /* skipped value */
        HEAD "signals 1\nsig a 01 0C 1 A\nout a 0 - 1 0 1 0 0 0\nend 2\n", /* output count */
        HEAD "signals 1\nend 0\n",                              /* end before the signals */
        HEAD "signals 2\nbc c 100 1 0 A\nrate r 0 256 64 2 0.5 1 2\n", /* rate without restart */
        HEAD "signals 2\nbc c 100 1 0 A\nrate r 0 0 0 2 0.5 1 2 0.1\n", /* modulo */
        HEAD "signals 2\nbc c 100 1 0 A\nrate r 0 256 256 2 0.5 1 2 0.1\n", /* max step */
        HEAD "signals 2\nbc c 100 1 0 A\nrate r 0 256 -1 2 0.5 1 2 0.1\n", /* negative max step */
        HEAD "signals 2\nbc c 100 1 0 A\nrate r 0 256 64 0 0.5 1 2 0.1\n", /* window */
        HEAD "signals 2\nbc c 100 1 0 A\nrate r 0 256 64 2 0.5 1 0 0.1\n", /* gap */
        HEAD "signals 2\nbc c 100 1 0 A\nrate r 2 256 64 2 0.5 1 2 0.1\n", /* counter out of the table */
        HEAD "signals 1\nrate\n",                                /* no name */
        HEAD "signals 3\nbc c 100 1 0 A\nrate r 0 256 64 2 0.5 1 2 0.1\nrate s 0 256 64 2 0.5 1 2 0.1\n", /* two */
        HEAD "signals 2\nbc c 100 1 0 A\nper p 0 0 1 1 5\n",       /* per without rate */
        HEAD "signals 3\nbc c 100 1 0 A\nrate r 0 256 64 2 0.5 1 2 0.1\nper p 1 0 1 1\n", /* no min speed */
        HEAD "signals 4\nbc c 100 1 0 A\nrate r 0 256 64 2 0.5 1 2 0.1\nper p 1 0 1 1 5\nper q 1 0 1 1 5\n", /* two */
        HEAD "signals 2\nsig c 01 0C 1 A\nrate r 0 256 64 2 0.5 1 2 0.1\nout r 0 - 1 1 1 0 0 0\nend 1\n", /* polled */
        HEAD "signals 3\nbc c 100 1 0 A\nrate r 0 256 64 2 0.5 1 2 0.1\nper p 1 1 1 1 5\nout r 0 - 1 1 1 0 0 0\nend 1\n", /* speed */
    };
    for (size_t i = 0; i < sizeof BAD / sizeof BAD[0]; i++) {
        unsigned bad = 99;
        bool ok = live_table_parse(BAD[i], strlen(BAD[i]), &table, &bad);
        CHECK(!ok);
        if (ok) {
            fprintf(stderr, "  accepted: %s\n", BAD[i]);
        }
        CHECK(bad != 99);
    }
    unsigned bad = 0;
    static const char SERVICE[] = HEAD "signals 1\nsig a 03 0C 1 A\n";
    CHECK(!live_table_parse(SERVICE, strlen(SERVICE), &table, &bad) && bad == 5);
    CHECK(!live_table_parse(HEAD, strlen(HEAD), &table, &bad) && bad == 0); /* ends before the count */
}

/* Bounds of the table: as many outputs, tokens and constants as the board keeps, and not one more. */
static void test_parse_limits(void)
{
    static char text[65536];
    size_t n = (size_t)snprintf(text, sizeof text, HEAD "signals 1\nsig a 01 0C 1 A\n");
    for (unsigned i = 0; i < LIVE_MAX_OUTPUTS + 1u; i++) {
        n += (size_t)snprintf(text + n, sizeof text - n, "out k%u 0 - 1 0 1 0 0 0\n", i);
    }
    CHECK(!live_table_parse(text, n, &table, NULL));
    /* one signal per constant: 384 constants, then one more */
    n = (size_t)snprintf(text, sizeof text, HEAD "signals 160\n");
    for (unsigned i = 0; i < 160; i++) {
        n += (size_t)snprintf(text + n, sizeof text - n, "bc s%u 100 1 0 A 1 + 2 + 3 +\n", i);
    }
    CHECK(!live_table_parse(text, n, &table, NULL)); /* 480 constants */
    n = (size_t)snprintf(text, sizeof text, HEAD "signals 160\n");
    for (unsigned i = 0; i < 160; i++) {
        n += (size_t)snprintf(text + n, sizeof text - n, "bc s%u 100 1 0 A A + A + A + A + A + A + A + A + A + A + "
                                                          "A + A +\n", i);
    }
    CHECK(!live_table_parse(text, n, &table, NULL)); /* 160 x 25 tokens */
}

static void test_frames(void)
{
    CHECK(parse(TABLE));
    live_reset(&state, &table);
    CHECK(shown(0, NULL) && shown(1, NULL));
    /* broadcast: kept on change, not before min_period since the last change */
    CHECK(frame(1.0, 0x354, "1F40") == 1 && state.value[0] == 80.0 && shown(0, "80"));
    CHECK(frame(1.01, 0x354, "2328") == 0 && state.value[0] == 80.0);
    CHECK(frame(1.04, 0x354, "2328") == 1 && state.value[0] == 90.0);
    CHECK(frame(1.5, 0x354, "2328") == 0 && state.changed_at[0] == 1.04); /* same value: no sample */
    CHECK(frame(1.6, 0x354, "23") == 0);                                   /* short frame */
    CHECK(frame(1.6, 0x355, "2328") == 0 && frame(1.6, 0x100, "00") == 0); /* other identifiers */
    CHECK(frame(1.6, 0x5DA, "5A") == 1 && shown(2, "-50.0"));
    CHECK(frame(1.7, 0x5DA, "28") == 1 && shown(2, "0.0")); /* -0.0 written 0.0 */
    /* answers: single frames from 0x7E8-0x7EF, derived signals when their triggers come */
    CHECK(frame(2.0, 0x7E8, "03413364") == 1 && state.value[2] == 100.0);
    CHECK(shown(1, NULL));
    CHECK(frame(2.1, 0x7EF, "0562240104B0") == 3);
    CHECK(state.updated[0] == 3 && state.updated[1] == 4 && state.updated[2] == 5);
    CHECK(fabs(state.value[4] - 0.2) < 1e-12 && shown(1, "0.20"));
    CHECK(fabs(state.value[5] - 1200.0 / 90.0) < 1e-12);
    CHECK(frame(2.2, 0x7F0, "0562240104B0") == 0); /* not an answer identifier */
    CHECK(frame(2.2, 0x7E8, "1062240104B0") == 0); /* first frame of a long answer */
    CHECK(frame(2.2, 0x7E8, "0062240104B0") == 0); /* empty */
    CHECK(frame(2.2, 0x7E8, "076224") == 0);       /* longer than the frame */
    CHECK(frame(2.2, 0x7E8, "") == 0);
    CHECK(frame(2.2, 0x7E8, "037F2231") == 0);     /* refused */
    CHECK(frame(2.2, 0x7E8, "0441000102") == 0);   /* short PID mask */
    CHECK(frame(2.2, 0x7E8, "0741000102030433") == 0); /* mask, then a PID without its byte */
    static const uint8_t NINE[9] = {0x03, 0x41, 0x33, 0x6E, 0, 0, 0, 0, 0};
    CHECK(live_frame(&state, 2.2, 0x7E8, NINE, 9) == 2 && state.value[2] == 110.0); /* dlc cut to 8; rel follows */
    CHECK(frame(2.2, 0x7E8, "0441334405") == 2);     /* unknown PID after a known one */
    CHECK(frame(2.2, 0x7E8, "0462240105") == 0);     /* truncated DID */
    CHECK(frame(2.2, 0x7E8, "0562999901") == 0);     /* unknown DID */
    live_reset(&state, &table);
    CHECK(frame(3.0, 0x7E8, "0562240104B0") == 1 && !state.has[4] && !state.has[5]); /* waiting for baro, speed */
    CHECK(shown(1, "1.20"));                                                /* second source, factor */
}

static void test_formulas(void)
{
    static const char T[] = HEAD "signals 11\n"
                                 "sig q 01 0C 2 A B /\n"
                                 "sig r 01 0D 2 A B // A B % +\n"
                                 "sig s 01 0E 2 A 128 - B 3 - %\n"
                                 "sig t 01 0F 2 A B >> A B << | A B & ^\n"
                                 "sig u 01 10 1 A 0 * neg A 100 - abs + A 50 2.5 min3 +\n"
                                 "sig v 01 11 1 A 0.5 * 1 &\n"
                                 "sig w 01 12 1 A 1e300 * 1e300 *\n"
                                 "sig x 01 13 2 A 0.5 * B 7 - %\n"
                                 "sig y 01 14 1 A 0.0 * neg 0 max2\n"
                                 "sig z 01 15 2 A 7 / B 7 / //\n"
                                 "bc inv 101 1 0.0 1 A /\n"
                                 "out w 0 - 1 6 1 0 0 0\n"
                                 "out x 1 - 1 7 1 0 0 0\n"
                                 "out big 0 - 1 2 1e20 0 0 0\n"
                                 "out huge 0 - 1 3 1e100 0 0 0\n"
                                 "end 4\n";
    CHECK(parse(T));
    live_reset(&state, &table);
    CHECK(frame(0, 0x7E8, "04410C0700") == 0 && state.formula_errors == 1); /* 7 / 0 */
    CHECK(frame(0, 0x7E8, "04410C0702") == 1 && state.value[0] == 3.5);
    CHECK(frame(0, 0x7E8, "04410DF9FD") == 1 && state.value[1] == 249.0); /* 249 // 253 + 249 % 253 */
    CHECK(frame(0, 0x7E8, "04410E0105") == 1 && state.value[2] == 1.0);   /* -127 % 2 */
    CHECK(frame(0, 0x7E8, "04410E0007") == 1 && state.value[2] == 0.0 && !signbit(state.value[2]));
    CHECK(frame(0, 0x7E8, "04410E0000") == 1 && state.value[2] == -2.0);  /* -128 % -3 */
    CHECK(frame(0, 0x7E8, "04410F0302") == 1 && state.value[3] == (double)((3 >> 2 | 3 << 2) ^ (3 & 2)));
    CHECK(frame(0, 0x7E8, "04410FFF40") == 0); /* shift by 64 */
    CHECK(frame(0, 0x7E8, "03411000") == 1 && state.value[4] == 100.0 + 0.0 && !signbit(state.value[4]));
    CHECK(frame(0, 0x7E8, "03411064") == 1 && state.value[4] == 0.0 + 0.0 + 2.5);
    CHECK(frame(0, 0x7E8, "03411103") == 0); /* 1.5 & 1: a float in a bit operation */
    CHECK(frame(0, 0x7E8, "03411201") == 1 && isinf(state.value[6]) && shown(0, NULL));
    CHECK(frame(0, 0x7E8, "0441130000") == 1 && state.value[7] == 0.0 && signbit(state.value[7]));
    CHECK(shown(1, "0.0"));
    CHECK(frame(0, 0x7E8, "03411400") == 1 && signbit(state.value[8])); /* max(-0.0, 0) keeps the first */
    CHECK(frame(0, 0x7E8, "0441151D01") == 1 && state.value[9] == 29.0); /* (29 / 7) // (1 / 7): 28.99..., 29 */
    CHECK(frame(0, 0x101, "00") == 0 && frame(0, 0x101, "02") == 1 && state.value[10] == 0.5); /* 1 / 0 */
    CHECK(shown(2, NULL) && shown(3, NULL)); /* -2e20: longer than a value; 1.4e101: longer than any buffer */
    /* integer results stay exact, or are refused */
    CHECK(parse(HEAD "signals 1\nsig a 01 0C 1 A 4503599627370496 * A *\nout a 0 - 1 0 1 0 0 0\nend 1\n"));
    live_reset(&state, &table);
    CHECK(frame(0, 0x7E8, "03410C02") == 0 && frame(0, 0x7E8, "03410C01") == 1);
    CHECK(parse(HEAD "signals 1\nsig a 01 0C 1 A 1 - 1 2 3 4 5 6 7 8 9 min9 // 2 neg *\nout a 0 - 1 0 1 0 0 0\nend 1\n"));
    live_reset(&state, &table);
    CHECK(frame(0, 0x7E8, "03410C00") == 1 && state.value[0] == 2.0); /* -1 // 1 * -2 */
    /* a shift whose result would leave 64 bits (2^40 << 30) is refused, not wrapped around */
    CHECK(parse(HEAD "signals 1\nsig a 01 0C 1 A 1099511627776 * A 30 * <<\nout a 0 - 1 0 1 0 0 0\nend 1\n"));
    live_reset(&state, &table);
    CHECK(frame(0, 0x7E8, "03410C01") == 0 && frame(0, 0x7E8, "03410C00") == 1 && state.value[0] == 0.0);
    /* any count, as Python: 0 << 200 is 0, x >> 64 keeps the sign only, 1 << 53 is no longer exact */
    CHECK(parse(HEAD "signals 1\nsig a 01 0C 2 A 128 - B >> 0 B << +\nout a 0 - 1 0 1 0 0 0\nend 1\n"));
    live_reset(&state, &table);
    CHECK(frame(0, 0x7E8, "04410C00C8") == 1 && state.value[0] == -1.0);
    CHECK(frame(0, 0x7E8, "04410CFF40") == 1 && state.value[0] == 0.0);
    CHECK(frame(0, 0x7E8, "04410C803E") == 1 && state.value[0] == 0.0);
    CHECK(frame(0, 0x7E8, "04410C8104") == 1 && state.value[0] == 0.0);
    CHECK(parse(HEAD "signals 1\nsig a 01 0C 1 1 A <<\nout a 0 - 1 0 1 0 0 0\nend 1\n"));
    live_reset(&state, &table);
    CHECK(frame(0, 0x7E8, "03410C35") == 0 && frame(0, 0x7E8, "03410CFF") == 0);
    CHECK(frame(0, 0x7E8, "03410C34") == 1 && state.value[0] == 4503599627370496.0);
}

/* Filters, offset, cap: a dropped raw value counts as not received; the first source that kept one is shown. */
static void test_shown_values(void)
{
    /* 0 coolant (5DA), 1 lamp (4F8), 2 speed (354) */
    static const char T[] = HEAD "signals 3\n"
                                 "bc coolant 5DA 1 0 A 40 -\n"
                                 "bc lamp 4F8 1 0 A 3 &\n"
                                 "bc speed 354 1 0 A\n"
                                 "out cool 0 - 1 0 1.0 0.0 0 2 215 -40\n"
                                 "out lamp 0 - 2 1 100 -100 2 1 2 1 2 2 0.5 0 0 0\n"
                                 "out fast 1 40 1 2 0.5 7.25 0 0\n"
                                 "out neg 0 -50.5 1 1 1 0 0 0\n"
                                 "out tiny 1 - 1 2 -0.01 0 0 0\n"
                                 "end 5\n";
    CHECK(parse(T));
    CHECK(table.out[1].src[0].nvalid == 2 && table.out[1].src[0].nskip == 1 && table.out[1].src[0].offset == -100);
    CHECK(table.out[2].has_cap && table.out[2].cap == 40.0 && !table.out[0].has_cap);
    CHECK(table.watched[0] && table.watched[1] && table.watched[2]);
    live_reset(&state, &table);
    CHECK(frame(1.0, 0x5DA, "FF") == 1 && shown(0, NULL)); /* 215 alone: nothing shown */
    CHECK(frame(1.1, 0x5DA, "82") == 1 && shown(0, "90"));
    CHECK(frame(1.2, 0x5DA, "FF") == 1 && shown(0, "90")); /* 215 dropped: 90 stays */
    CHECK(frame(1.3, 0x5DA, "00") == 1 && shown(0, "90")); /* -40 dropped too */
    CHECK(frame(1.4, 0x5DA, "28") == 1 && shown(0, "0"));
    /* lamp: only 1 is kept (2 is valid but skipped); while it has none, speed * 0.5 */
    CHECK(frame(1.0, 0x354, "15") == 1 && shown(1, "10") && shown(2, "17.8")); /* 21 * 0.5 + 7.25 = 17.75 */
    CHECK(frame(1.0, 0x4F8, "02") == 1 && shown(1, "10") && shown(3, "-50")); /* min(2, -50.5), to the even */
    CHECK(frame(1.1, 0x4F8, "01") == 1 && shown(1, "0") && shown(3, "-50")); /* 1 * 100 - 100; min(1, -50.5) */
    CHECK(frame(1.2, 0x4F8, "03") == 1 && shown(1, "0"));
    CHECK(frame(1.2, 0x354, "FF") == 1 && shown(2, "40.0")); /* 134.75 capped at 40 */
    CHECK(frame(1.3, 0x354, "04") == 1 && shown(4, "0.0"));  /* -0.04: "-0.0" written "0.0" */
    /* a signal no output reads is decoded, and kept by no source */
    CHECK(parse(HEAD "signals 2\nbc a 100 1 0 A\nbc b 100 1 0 A 1 +\nout b 0 - 1 1 1 0 0 0\nend 1\n"));
    CHECK(!table.watched[0] && table.watched[1]);
    live_reset(&state, &table);
    CHECK(frame(0, 0x100, "07") == 2 && shown(0, "8"));
}

static void test_packet(void)
{
    CHECK(parse(TABLE));
    live_reset(&state, &table);
    char buf[LIVE_PACKET_MAX + 10];
    size_t n = live_packet(&state, 7, NULL, buf, sizeof buf);
    CHECK(n == 7 && strcmp(buf, "DCL1 7\n") == 0);
    frame(1.0, 0x354, "1F40");
    frame(1.0, 0x5DA, "5A");
    n = live_packet(&state, 8, "link_fps 1234\n", buf, sizeof buf);
    CHECK(strcmp(buf, "DCL1 8\nspeed 80\ncool -50.0\nlink_fps 1234\n") == 0 && n == strlen(buf));
    CHECK(live_packet(&state, 8, NULL, buf, 6) == 0);                        /* header */
    CHECK(live_packet(&state, 8, NULL, buf, 12) == 0);                       /* a value */
    CHECK(live_packet(&state, 8, "link_fps 1234\n", buf, 35) == 0);          /* extra lines */
    static char extra[LIVE_PACKET_MAX];
    memset(extra, 'x', sizeof extra - 1);
    extra[sizeof extra - 1] = '\0';
    CHECK(live_packet(&state, 8, extra, buf, sizeof buf) == 0); /* LIVE_PACKET_MAX, whatever the buffer */
}

/* 0 speed (354), 1 counter (66A), 2 rate, 3 per: the dashboard's counter flow with plain bytes. */
static const char FLOW_TABLE[] = HEAD "signals 4\n"
                                      "bc speed 354 1 0 A\n"
                                      "bc count 66A 1 0 A\n"
                                      "rate r 1 256 64 2.0 0.5 1.0 2.0 0.1\n"
                                      "per p 2 0 0.288 100 5\n"
                                      "out lh 1 - 1 2 0.288 0 0 0\n"
                                      "out l100 1 - 1 3 1 0 0 0\n"
                                      "end 2\n";

static void test_flow(void)
{
    CHECK(parse(FLOW_TABLE));
    CHECK(table.flow.rate == 2 && table.flow.per == 3 && table.flow.counter == 1 && table.flow.speed == 0);
    live_reset(&state, &table);
    CHECK(frame(0.0, 0x354, "32") == 1 && frame(0.0, 0x66A, "00") == 1); /* 50 km/h; the counter starts */
    CHECK(frame(0.1, 0x66A, "01") == 1 && shown(0, NULL));              /* 0.1 s: too short a span */
    CHECK(frame(0.5, 0x66A, "05") == 3 && state.value[2] == 10.0);      /* 5 counts in 0.5 s */
    CHECK(shown(0, "2.9") && shown(1, "5.8"));                           /* 10 * 0.288 L/h, at 50 km/h */
    CHECK(frame(0.6, 0x66A, "06") == 1);                                 /* given less than a second ago */
    CHECK(frame(1.5, 0x66A, "C8") == 3 && state.value[2] == 4.0);       /* a jump of 194: a reset, left out */
    CHECK(frame(3.4, 0x100, "00") == 0);
    CHECK(frame(3.6, 0x100, "00") == 2 && shown(0, "0.0") && shown(1, NULL)); /* still 2 s, no recent speed */
    CHECK(frame(3.7, 0x100, "00") == 0);                                 /* once per gap */
    CHECK(frame(3.8, 0x66A, "C9") == 1);                                 /* a new span, 0.1 s old */
    CHECK(frame(4.2, 0x66A, "CB") == 3 && state.value[2] == 3.0 / (4.2 - (3.8 - 0.1)) && shown(1, NULL)); /* 3 counts */
    char hex[3];
    for (unsigned i = 0; i < 70; i++) {                                  /* more speeds and steps than the rings */
        snprintf(hex, sizeof hex, "%02X", 100u + i);
        frame(5.0 + i * 0.001, 0x354, hex);
        snprintf(hex, sizeof hex, "%02X", 10u + i);
        frame(5.0 + i * 0.001, 0x66A, hex);
    }
    CHECK(state.flow.nsteps == LIVE_FLOW_RING && state.flow.nspeeds == LIVE_FLOW_RING);
    /* the 63 latest steps of 1 and this one of 2, over 1.6 s; the 64 latest speeds, 106 to 169 km/h */
    CHECK(frame(5.3, 0x66A, "51") == 3 && state.value[2] == 65.0 / 1.6);
    CHECK(state.value[3] == 65.0 / 1.6 * 0.288 * 100 / 137.5);
    CHECK(frame(8.0, 0x354, "00") == 3 && shown(0, "0.0") && shown(1, NULL)); /* still, and stopped */
    static const char *const SLOW[] = {"52", "53", "54", "55", "56"};      /* a count every 0.5 s */
    for (unsigned i = 0; i < 5; i++) {
        frame(8.5 + i * 0.5, 0x66A, SLOW[i]);
    }
    CHECK(state.flow.nsteps == 4); /* the step of 8.5 s left the window at 10.5 s */

    /* speeds in tenths: the mean is CPython's compensated sum (3.12), one unit in the last place from a plain one */
    CHECK(parse(HEAD "signals 4\nbc speed 354 1 0 A 0.1 *\nbc count 66A 1 0 A\nrate r 1 256 64 2.0 0.5 1.0 2.0 0.1\n"
                     "per p 2 0 0.288 100 5\nout l100 1 - 1 3 1 0 0 0\nend 1\n"));
    live_reset(&state, &table);
    frame(0.0, 0x66A, "00");
    for (unsigned a = 50; a < 80; a++) { /* 5.0 to 7.9 km/h */
        snprintf(hex, sizeof hex, "%02X", a);
        frame((a - 49) * 0.01, 0x354, hex);
    }
    CHECK(frame(0.5, 0x66A, "05") == 3 && state.value[3] == 0x1.653594d653595p+5);

    /* a rate alone, without a quantity per distance */
    CHECK(parse(HEAD "signals 2\nbc count 66A 1 0 A\nrate r 0 256 64 2 0.5 1 2 0.1\nout r 1 - 1 1 1 0 0 0\nend 1\n"));
    CHECK(table.flow.per == LIVE_NO_SIGNAL);
    live_reset(&state, &table);
    frame(0.0, 0x66A, "00");
    CHECK(frame(0.5, 0x66A, "02") == 2 && shown(0, "4.0"));
    CHECK(frame(3.0, 0x100, "00") == 1 && shown(0, "0.0"));

    /* no flow: nothing more than the frames give */
    CHECK(parse(TABLE));
    CHECK(table.flow.rate == LIVE_NO_SIGNAL && table.flow.per == LIVE_NO_SIGNAL);
}

int main(void)
{
    test_parse();
    test_fallback_table();
    test_parse_refused();
    test_parse_limits();
    test_frames();
    test_formulas();
    test_shown_values();
    test_packet();
    test_flow();
    printf("test_livecore: %d checks, %d failures\n", checks, failures);
    return failures != 0;
}
