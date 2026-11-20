/* Host tests of the slcan core: gcc, without ESP-IDF. Run "make" here. */
#include "slcan.h"
#include "whitelist_corpus.h"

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

/* ---- simulated HAL ---- */
typedef struct {
    char out[512];
    size_t out_len;
    int opens;
    slcan_mode_t last_mode;
    uint32_t last_bitrate;
    bool open_ok;
    int closes;
    int transmits;
    bool transmit_ok;
    slcan_frame_t last_tx;
    uint8_t flags;
    int services;
    size_t service_len;
} fake_t;

static bool f_open(void *ctx, slcan_mode_t mode, uint32_t bitrate)
{
    fake_t *f = ctx;
    f->opens++;
    f->last_mode = mode;
    f->last_bitrate = bitrate;
    return f->open_ok;
}
static void f_close(void *ctx) { ((fake_t *)ctx)->closes++; }
static bool f_transmit(void *ctx, const slcan_frame_t *fr)
{
    fake_t *f = ctx;
    f->transmits++;
    f->last_tx = *fr;
    return f->transmit_ok;
}
static uint8_t f_flags(void *ctx) { return ((fake_t *)ctx)->flags; }
static void f_write(void *ctx, const char *buf, size_t len)
{
    fake_t *f = ctx;
    memcpy(f->out + f->out_len, buf, len);
    f->out_len += len;
    f->out[f->out_len] = '\0';
}

static fake_t fake;
static slcan_t s;

static void f_service(void *ctx, const char *line, size_t len)
{
    (void)line;
    fake_t *f = ctx;
    f->services++;
    f->service_len = len;
}

static void setup(void)
{
    memset(&fake, 0, sizeof(fake));
    fake.open_ok = true;
    fake.transmit_ok = true;
    slcan_hal_t hal = {f_open, f_close, f_transmit, f_flags, f_write, f_service, &fake};
    slcan_init(&s, &hal);
}

/* Sends a string and returns the answer accumulated since the call. */
static const char *send(const char *txt)
{
    fake.out_len = 0;
    fake.out[0] = '\0';
    slcan_feed(&s, (const uint8_t *)txt, strlen(txt));
    return fake.out;
}

static slcan_frame_t frame(uint32_t id, uint8_t dlc, const uint8_t *data)
{
    slcan_frame_t f = {.id = id, .dlc = dlc};
    memcpy(f.data, data, dlc);
    return f;
}

/* ---- Tests ---- */
static void test_bitrate(void)
{
    setup();
    CHECK(strcmp(send("S6\r"), "\r") == 0);
    CHECK(strcmp(send("S5\r"), "\a") == 0);
    CHECK(strcmp(send("S8\r"), "\a") == 0);
    CHECK(strcmp(send("S\r"), "\a") == 0);
    CHECK(strcmp(send("S66\r"), "\a") == 0);
    send("O\r");
    CHECK(strcmp(send("S6\r"), "\a") == 0); /* not while the bus is open */
}

static void test_open_modes(void)
{
    setup();
    CHECK(strcmp(send("O\r"), "\r") == 0);
    CHECK(fake.last_mode == SLCAN_MODE_NORMAL);
    CHECK(fake.last_bitrate == 500000u);
    CHECK(strcmp(send("O\r"), "\a") == 0); /* already open */
    CHECK(strcmp(send("C\r"), "\r") == 0);
    CHECK(fake.closes == 1);
    CHECK(strcmp(send("C\r"), "\r") == 0); /* idempotent */
    CHECK(fake.closes == 1);

    CHECK(strcmp(send("L\r"), "\r") == 0);
    CHECK(fake.last_mode == SLCAN_MODE_LISTEN_ONLY);
    send("C\r");
    CHECK(strcmp(send("Y\r"), "\r") == 0);
    CHECK(fake.last_mode == SLCAN_MODE_SELF_TEST);
    send("C\r");
    CHECK(strcmp(send("Ox\r"), "\a") == 0);

    fake.open_ok = false;
    CHECK(strcmp(send("O\r"), "\a") == 0);
    CHECK(s.mode == SLCAN_MODE_CLOSED);
}

static void test_transmit_paths(void)
{
    setup();
    /* closed: refused */
    CHECK(strcmp(send("t7E0802010C0000000000\r"), "\a") == 0);
    CHECK(fake.transmits == 0);

    /* listen-only: refused, even for an allowed request */
    send("L\r");
    CHECK(strcmp(send("t7E0802010C0000000000\r"), "\a") == 0);
    CHECK(fake.transmits == 0);
    send("C\r");

    /* normal: mode 01 request allowed */
    send("O\r");
    CHECK(strcmp(send("t7E0802010C0000000000\r"), "z\r") == 0);
    CHECK(fake.transmits == 1);
    CHECK(fake.last_tx.id == 0x7E0 && fake.last_tx.dlc == 8);
    CHECK(fake.last_tx.data[0] == 0x02 && fake.last_tx.data[1] == 0x01 && fake.last_tx.data[2] == 0x0C);

    /* lowercase accepted */
    CHECK(strcmp(send("t7df80201000000000000\r"), "z\r") == 0);

    /* forbidden service (mode 04: clear trouble codes) */
    CHECK(strcmp(send("t7DF80104000000000000\r"), "\a") == 0);
    /* UDS 0x2E (write) */
    CHECK(strcmp(send("t7E0842EF19000000000\r"), "\a") == 0);
    /* non-diagnostic ID */
    CHECK(strcmp(send("t1238020100\r"), "\a") == 0);
    /* extended frame always refused by the guard */
    CHECK(strcmp(send("T18DB33F1802010C0000000000\r"), "\a") == 0);
    /* RTR refused */
    CHECK(strcmp(send("r7E08\r"), "\a") == 0);

    /* HAL that refuses (queue full) */
    fake.transmit_ok = false;
    CHECK(strcmp(send("t7E0802010C0000000000\r"), "\a") == 0);
    fake.transmit_ok = true;

    /* self-test: transmission allowed */
    send("C\r");
    send("Y\r");
    CHECK(strcmp(send("t7DF80201000000000000\r"), "z\r") == 0);
}

static void test_frame_parsing_errors(void)
{
    setup();
    send("O\r");
    CHECK(strcmp(send("t7E\r"), "\a") == 0);                     /* too short */
    CHECK(strcmp(send("t7EG80201000000000000\r"), "\a") == 0);   /* non-hex id */
    CHECK(strcmp(send("t8000\r"), "\a") == 0);                   /* id > 0x7FF */
    CHECK(strcmp(send("t7E0902010C000000000000\r"), "\a") == 0); /* dlc > 8 */
    CHECK(strcmp(send("t7E0X\r"), "\a") == 0);                   /* non-hex dlc */
    CHECK(strcmp(send("t7E0802010C\r"), "\a") == 0);             /* short data */
    CHECK(strcmp(send("t7E080201ZZ0000000000\r"), "\a") == 0);   /* non-hex data */
    CHECK(strcmp(send("T200000000\r"), "\a") == 0);              /* extended id > 29 bits */
    CHECK(strcmp(send("T1\r"), "\a") == 0);                      /* extended too short */
    CHECK(fake.transmits == 0);
}

/* Every request of the generated corpus gets the verdict of the Python whitelist, with an exact or a padded DLC. */
static void test_python_parity(void)
{
    for (size_t i = 0; i < sizeof(WL_CORPUS) / sizeof(WL_CORPUS[0]); i++) {
        const wl_case_t *c = &WL_CORPUS[i];
        size_t copied = c->len < 7 ? c->len : 7;
        for (int padded = 0; padded < 2; padded++) {
            slcan_frame_t f = {.id = c->id, .dlc = padded ? 8 : (uint8_t)(copied + 1)};
            f.data[0] = c->len;
            memcpy(f.data + 1, c->payload, copied);
            if (slcan_tx_allowed(&f) != c->allowed) {
                failures++;
                fprintf(stderr, "parity: id 0x%03X service 0x%02X length %u padded %d: Python says %s\n", c->id,
                        c->payload[0], c->len, padded, c->allowed ? "allowed" : "refused");
            }
            checks++;
        }
    }
}

static void test_guard(void)
{
    const uint8_t sf_01[] = {0x02, 0x01, 0x0C};
    const uint8_t sf_03[] = {0x01, 0x03};
    const uint8_t sf_09[] = {0x02, 0x09, 0x02};
    const uint8_t sf_19[] = {0x03, 0x19, 0x02, 0xFF};
    const uint8_t sf_22[] = {0x03, 0x22, 0xF1, 0x90};
    const uint8_t fc[] = {0x30, 0x00, 0x00};
    slcan_frame_t f;

    f = frame(0x7E0, 3, sf_01);
    CHECK(slcan_tx_allowed(&f));
    f = frame(0x7DF, 2, sf_03);
    CHECK(slcan_tx_allowed(&f));
    f = frame(0x7E7, 3, sf_09);
    CHECK(slcan_tx_allowed(&f));
    f = frame(0x7E0, 4, sf_19);
    CHECK(slcan_tx_allowed(&f));
    f = frame(0x7E0, 4, sf_22);
    CHECK(slcan_tx_allowed(&f));
    f = frame(0x7E0, 3, fc);
    CHECK(slcan_tx_allowed(&f));

    /* forbidden services */
    const uint8_t forbidden[] = {0x04, 0x10, 0x11, 0x14, 0x27, 0x2E, 0x2F, 0x31, 0x34, 0x36, 0x37, 0x3E, 0x85};
    for (size_t i = 0; i < sizeof(forbidden); i++) {
        uint8_t d[] = {0x02, forbidden[i], 0x00};
        f = frame(0x7E0, 3, d);
        CHECK(!slcan_tx_allowed(&f));
    }
    /* first frame and consecutive frame */
    const uint8_t ff[] = {0x10, 0x0A, 0x22, 0xF1, 0x90, 0xF1, 0x91, 0xF1};
    const uint8_t cf[] = {0x21, 0x22, 0x00};
    f = frame(0x7E0, 8, ff);
    CHECK(!slcan_tx_allowed(&f));
    f = frame(0x7E0, 3, cf);
    CHECK(!slcan_tx_allowed(&f));
    /* inconsistent SF length */
    const uint8_t sf_zero[] = {0x00, 0x01};
    const uint8_t sf_long[] = {0x05, 0x01, 0x0C};
    const uint8_t sf_8[] = {0x08, 0x01, 0, 0, 0, 0, 0, 0};
    f = frame(0x7E0, 2, sf_zero);
    CHECK(!slcan_tx_allowed(&f));
    f = frame(0x7E0, 3, sf_long);
    CHECK(!slcan_tx_allowed(&f));
    f = frame(0x7E0, 8, sf_8);
    CHECK(!slcan_tx_allowed(&f));
    /* identifiers: bounds */
    f = frame(0x7E8, 3, sf_01); /* response ID: never transmitted */
    CHECK(!slcan_tx_allowed(&f));
    f = frame(0x7DE, 3, sf_01);
    CHECK(!slcan_tx_allowed(&f));
    /* zero dlc, extended, RTR */
    f = frame(0x7E0, 0, sf_01);
    CHECK(!slcan_tx_allowed(&f));
    f = frame(0x7E0, 3, sf_01);
    f.ext = true;
    CHECK(!slcan_tx_allowed(&f));
    f = frame(0x7E0, 3, sf_01);
    f.rtr = true;
    CHECK(!slcan_tx_allowed(&f));
}

static void test_misc_commands(void)
{
    setup();
    CHECK(strcmp(send("V\r"), "V0100\r") == 0);
    CHECK(strcmp(send("N\r"), "NVECU\r") == 0);
    CHECK(strcmp(send("F\r"), "\a") == 0); /* closed */
    send("O\r");
    fake.flags = SLCAN_FLAG_DATA_OVERRUN | SLCAN_FLAG_BUS_ERROR;
    CHECK(strcmp(send("F\r"), "F88\r") == 0);
    CHECK(strcmp(send("Z1\r"), "\r") == 0);
    CHECK(s.timestamps);
    CHECK(strcmp(send("Z0\r"), "\r") == 0);
    CHECK(!s.timestamps);
    CHECK(strcmp(send("Z2\r"), "\a") == 0);
    CHECK(strcmp(send("M00000000\r"), "\r") == 0);
    CHECK(strcmp(send("mFFFFFFFF\r"), "\r") == 0);
    CHECK(strcmp(send("M0000\r"), "\a") == 0);
    CHECK(strcmp(send("MGGGGGGGG\r"), "\a") == 0);
    CHECK(strcmp(send("s031C\r"), "\a") == 0); /* free timing refused */
    CHECK(strcmp(send("?\r"), "\a") == 0);
}

static void test_service_commands(void)
{
    setup();
    CHECK(strcmp(send("XI\r"), "") == 0 && fake.services == 1 && fake.service_len == 2);
    /* a hash fits in a service line, but not beyond the limit */
    char line[SLCAN_SERVICE_MAX_LINE + 8];
    memset(line, 'X', sizeof(line) - 1);
    line[SLCAN_SERVICE_MAX_LINE] = '\r';
    line[SLCAN_SERVICE_MAX_LINE + 1] = '\0';
    CHECK(strcmp(send(line), "") == 0 && fake.services == 2 && fake.service_len == SLCAN_SERVICE_MAX_LINE);
    line[SLCAN_SERVICE_MAX_LINE] = 'X';
    line[SLCAN_SERVICE_MAX_LINE + 1] = '\r';
    line[SLCAN_SERVICE_MAX_LINE + 2] = '\0';
    CHECK(strcmp(send(line), "\a") == 0 && fake.services == 2);
    /* never during a CAN session */
    send("S6\r");
    send("O\r");
    CHECK(strcmp(send("XI\r"), "\a") == 0 && fake.services == 2);
    send("C\r");
    CHECK(strcmp(send("XI\r"), "") == 0 && fake.services == 3);
    /* neither the other mode open, nor a board without service */
    send("S6\r");
    send("L\r");
    CHECK(strcmp(send("XL\r"), "\a") == 0);
    send("C\r");
    slcan_hal_t bare = {f_open, f_close, f_transmit, f_flags, f_write, NULL, &fake};
    slcan_init(&s, &bare);
    CHECK(strcmp(send("XI\r"), "\a") == 0);
}

static void test_line_splitting(void)
{
    setup();
    /* empty lines and LF ignored, several commands in one block */
    CHECK(strcmp(send("\r\n\rV\r\nN\r"), "V0100\rNVECU\r") == 0);
    /* command split over two blocks */
    send("V");
    CHECK(strcmp(send("\r"), "V0100\r") == 0);
    /* line too long: rejected, then parsing resumes normally */
    CHECK(strcmp(send("t7E0800000000000000000000000000000000000000\r"), "\a") == 0);
    CHECK(strcmp(send("V\r"), "V0100\r") == 0);
}

static void test_format(void)
{
    char out[SLCAN_FRAME_MAX_TEXT];
    const uint8_t d[] = {0x06, 0x41, 0x0C, 0x1A, 0xF8, 0xAA, 0xAA, 0xAA};
    slcan_frame_t f = frame(0x7E8, 8, d);
    size_t n = slcan_format_frame(&f, false, 0, out, sizeof(out));
    out[n] = '\0';
    CHECK(strcmp(out, "t7E8806410C1AF8AAAAAA\r") == 0);

    n = slcan_format_frame(&f, true, 61234, out, sizeof(out)); /* 61234 % 60000 = 1234 = 0x04D2 */
    out[n] = '\0';
    CHECK(strcmp(out, "t7E8806410C1AF8AAAAAA04D2\r") == 0);

    slcan_frame_t e = frame(0x18DAF110, 2, d);
    e.ext = true;
    n = slcan_format_frame(&e, false, 0, out, sizeof(out));
    out[n] = '\0';
    CHECK(strcmp(out, "T18DAF11020641\r") == 0);

    slcan_frame_t r = {.id = 0x123, .dlc = 4, .rtr = true};
    n = slcan_format_frame(&r, false, 0, out, sizeof(out));
    out[n] = '\0';
    CHECK(strcmp(out, "r1234\r") == 0);
    r.ext = true;
    n = slcan_format_frame(&r, false, 0, out, sizeof(out));
    out[n] = '\0';
    CHECK(strcmp(out, "R000001234\r") == 0);

    /* absurd dlc truncated to 8 */
    slcan_frame_t big = frame(0x100, 8, d);
    big.dlc = 12;
    n = slcan_format_frame(&big, false, 0, out, sizeof(out));
    CHECK(n == 1 + 3 + 1 + 16 + 1);

    /* buffer too small */
    CHECK(slcan_format_frame(&f, true, 0, out, 10) == 0);
}

static void test_tx_retry_bound(void)
{
    CHECK(slcan_tx_retry_allowed(1));
    CHECK(slcan_tx_retry_allowed(SLCAN_TX_MAX_ATTEMPTS - 1));
    CHECK(!slcan_tx_retry_allowed(SLCAN_TX_MAX_ATTEMPTS));
    CHECK(!slcan_tx_retry_allowed(255));
}

int main(void)
{
    test_bitrate();
    test_open_modes();
    test_transmit_paths();
    test_frame_parsing_errors();
    test_guard();
    test_python_parity();
    test_tx_retry_bound();
    test_misc_commands();
    test_line_splitting();
    test_service_commands();
    test_format();
    printf("%d checks, %d failure(s)\n", checks, failures);
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
