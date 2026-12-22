/* Host tests of the CPU load report (load per core and phase, busiest second, frames per second). */
#include "tripcpu.h"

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

static char out[512];

static const char *report(const tcpu_t *c)
{
    return tcpu_json(out, sizeof(out), c) > 0 ? out : "";
}

/* Reading where both cores share the clock `t_us`. */
static void sample(tcpu_t *c, tcpu_phase_t phase, uint64_t t_us, uint64_t idle0, uint64_t idle1, uint32_t frames)
{
    tcpu_reading_t r[TCPU_CORES] = {{t_us, idle0}, {t_us, idle1}};
    tcpu_sample(c, phase, r, frames);
}

static void test_empty(void)
{
    tcpu_t c;
    tcpu_init(&c);
    CHECK(strcmp(report(&c), ",\"cpu\":{}") == 0);
    /* The first reading is only kept, whatever the phase. */
    sample(&c, TCPU_CAPTURE, 5000000, 4000000, 4900000, 100);
    CHECK(c.primed && strcmp(report(&c), ",\"cpu\":{}") == 0);
}

static void test_capture_load(void)
{
    tcpu_t c;
    tcpu_init(&c);
    sample(&c, TCPU_OTHER, 0, 0, 0, 0);
    /* Second 1: core 0 idle 900 ms (10 % busy), core 1 idle 700 ms (30 %), 1200 frames. */
    sample(&c, TCPU_CAPTURE, 1000000, 900000, 700000, 1200);
    /* Second 2: core 0 idle 500 ms (50 %), core 1 idle 900 ms (10 %), 1000 frames. */
    sample(&c, TCPU_CAPTURE, 2000000, 1400000, 1600000, 2200);
    CHECK(c.capture.seconds == 2 && c.link.seconds == 0);
    CHECK(strcmp(report(&c), ",\"cpu\":{\"capture\":{\"seconds\":2,\"load_permille\":[300,200],"
                             "\"peak_permille\":[500,300],\"over_500\":[0,0],\"over_800\":[0,0],"
                             "\"frames_per_s\":1100,\"peak_frames_per_s\":1200}}") == 0);
}

static void test_phases_apart(void)
{
    tcpu_t c;
    tcpu_init(&c);
    sample(&c, TCPU_OTHER, 0, 0, 0, 0);
    sample(&c, TCPU_LINK, 1000000, 200000, 1000000, 0);  /* core 0 80 % busy */
    sample(&c, TCPU_OTHER, 2000000, 200000, 1000000, 0); /* asleep or waiting: not kept */
    CHECK(c.link.seconds == 1 && c.capture.seconds == 0);
    CHECK(strcmp(report(&c), ",\"cpu\":{\"link\":{\"seconds\":1,\"load_permille\":[800,0],\"peak_permille\":[800,0],"
                             "\"over_500\":[1,0],\"over_800\":[0,0],\"frames_per_s\":0,\"peak_frames_per_s\":0}}") == 0);
    sample(&c, TCPU_LINK, 3000000, 200000, 1600000, 0); /* core 0 all busy: above both thresholds */
    CHECK(c.link.over_500[0] == 2 && c.link.over_800[0] == 1 && c.link.over_500[1] == 0);
    sample(&c, TCPU_CAPTURE, 4000000, 1200000, 2600000, 50);
    const char *s = report(&c);
    CHECK(strncmp(s, ",\"cpu\":{\"capture\":{\"seconds\":1,", 31) == 0);
    CHECK(strstr(s, "},\"link\":{\"seconds\":2,") != NULL);
}

static void test_edges(void)
{
    tcpu_t c;
    tcpu_init(&c);
    sample(&c, TCPU_OTHER, 1000, 1000, 1000, UINT32_MAX - 9);
    /* Idle above the time elapsed (rounding of the clock): never a negative load. Frame counter wrapping: 20. */
    sample(&c, TCPU_CAPTURE, 1001000, 1003000, 2000000, 10);
    CHECK(c.capture.busy_us[0] == 0 && c.capture.busy_us[1] == 0);
    CHECK(c.capture.frames == 20 && c.capture.peak_frames_per_s == 20);
    /* Core 0 clock not moved: the interval is not counted, core 1 still is. */
    tcpu_reading_t r[TCPU_CORES] = {{1001000, 1003000}, {1501000, 2400000}};
    tcpu_sample(&c, TCPU_CAPTURE, r, 30);
    CHECK(c.capture.seconds == 1 && c.capture.span_us[1] == 1500000 && c.capture.busy_us[1] == 100000);
    /* Idle counter going backwards (should not happen): counted as all busy. */
    tcpu_reading_t back[TCPU_CORES] = {{2001000, 0}, {2501000, 0}};
    tcpu_sample(&c, TCPU_CAPTURE, back, 30);
    CHECK(c.capture.peak_permille[0] == 1000 && c.capture.peak_permille[1] == 1000);
    /* Too small a buffer: nothing written. */
    char tiny[8] = "x";
    CHECK(tcpu_json(tiny, sizeof(tiny), &c) == 0 && tiny[0] == '\0');
    CHECK(tcpu_json(NULL, 0, &c) == 0);
}

static void test_percent(void)
{
    uint8_t percent = 77;
    tcpu_reading_t before = {1000000, 400000};
    CHECK(!tcpu_percent(&before, &before, &percent) && percent == 77); /* clock not moved */
    tcpu_reading_t now = {2000000, 1005000};
    CHECK(tcpu_percent(&before, &now, &percent) && percent == 40); /* 39.5 */
    now.idle_us = 1500000; /* idle above the time elapsed */
    CHECK(tcpu_percent(&before, &now, &percent) && percent == 0);
    now.idle_us = 0; /* idle going backwards: all busy */
    CHECK(tcpu_percent(&before, &now, &percent) && percent == 100);
}

int main(void)
{
    test_percent();
    test_empty();
    test_capture_load();
    test_phases_apart();
    test_edges();
    printf("tripcpu: %d checks, %d failures\n", checks, failures);
    return failures == 0 ? 0 : 1;
}
