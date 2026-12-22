/* Host test of src/debug_view.c: rates, the cut of the way, ages, draws, core loads, and the picture's changes. */
#include "debug_view.h"
#include <stdio.h>
#include <string.h>

static int failures, checks;
#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        checks++;                                                                                                      \
        if (!(cond)) {                                                                                                 \
            failures++;                                                                                                \
            printf("%s:%d: %s\n", __FILE__, __LINE__, #cond);                                                          \
        }                                                                                                              \
    } while (0)

static int is(const WCHAR *text, const char *expected)
{
    while (*text && *text == (WCHAR)*expected)
        text++, expected++;
    return !*text && !*expected;
}

static Reading some(int value)
{
    Reading r = {1, value};
    return r;
}

static DebugMemory m;
static DebugView v, w;

static void view(DebugView *out, const DebugInput *in, int state)
{
    debug_view(out, &m, in, state, 9, 5);
}

static void test_empty(void)
{
    memset(&m, 0, sizeof m);
    DebugInput in = {0};
    view(&v, &in, S_NO_FILE);
    CHECK(v.route.stopped == -1 && is(v.route.rates[STOP_CAR].text, "--") && is(v.route.rates[STOP_KEY].text, "--"));
    CHECK(!v.age.have && is(v.age.mean.text, "--") && is(v.draws.last.text, "--") && v.draws.bars[0] == NOTHING);
    CHECK(is(v.figures.slow.text, "0") && is(v.figures.read_worst.text, "--") && is(v.board.uptime, "--"));
    CHECK(v.header.firmware[0] == 0 && v.cores[0].bars[CORE_BARS - 1] == NOTHING);
    CHECK(debug_view_changes(&v, &v) == 0);
    debug_memory_second(&m, &in, 0, 0, 0); /* no time went by */
    CHECK(!m.have_rates);
}

static void test_rates_and_cut(void)
{
    memset(&m, 0, sizeof m);
    DebugInput in = {.frames = some(133800), .firmware = "auto-49", .table = "a-very-long-version"};
    for (unsigned long seq = 100; seq < 120; seq += 2) { /* every other record is read */
        debug_memory_read(&m, 1, seq);
        debug_memory_read(&m, 1, seq);
    }
    debug_memory_read(&m, 0, 0);
    debug_memory_second(&m, &in, 1, 0, 1000);
    view(&v, &in, S_LIVE);
    CHECK(is(v.route.rates[STOP_CAR].text, "1338") && is(v.route.rates[STOP_BOX].text, "19"));
    CHECK(is(v.route.rates[STOP_KEY].text, "20") && is(v.route.rates[STOP_SCREEN].text, "--"));
    CHECK(v.route.stopped == -1 && is(v.board.bad_reads.text, "1"));
    CHECK(is(v.header.firmware, "auto-49") && is(v.header.table, "a-very-long"));
    debug_memory_read(&m, 1, 3); /* the board restarted: its numbers too */
    debug_memory_second(&m, &in, 1, 0, 500);
    view(&v, &in, S_LIVE);
    CHECK(is(v.route.rates[STOP_BOX].text, "2"));
    in.frames = some(0);
    view(&v, &in, S_LIVE);
    CHECK(v.route.stopped == STOP_CAR);
    debug_memory_read(&m, 1, 3); /* read, but nothing new */
    debug_memory_second(&m, &in, 0, 0, 1000);
    view(&v, &in, S_STALE);
    CHECK(v.route.stopped == STOP_BOX && is(v.route.rates[STOP_CAR].text, "--"));
    debug_memory_second(&m, &in, 0, 0, 1000);
    view(&v, &in, S_LOST);
    CHECK(v.route.stopped == STOP_KEY);
}

static void test_draws_and_ages(void)
{
    memset(&m, 0, sizeof m);
    DebugInput in = {0};
    debug_memory_second(&m, &in, 0, 1, 1000); /* the Drive tab opened during that second */
    CHECK(!m.drive_seconds);
    debug_memory_draw(&m, 40, 40, 1, some(1000), 50);
    debug_memory_draw(&m, 100, 100, 1, some(3000), 90);
    debug_memory_draw(&m, 130, 130, 0, some(3000), 50);             /* no new record: no age */
    debug_memory_draw(&m, 30, 30, 1, (Reading){0, 0}, 50); /* age of the frame unknown */
    debug_memory_load(&m, 90);
    debug_memory_load(&m, 63);
    debug_memory_second(&m, &in, 0, 1, 1000);
    view(&v, &in, S_LIVE);
    CHECK(is(v.age.mean.text, "125") && is(v.age.worst.text, "220") && v.age.watch);
    CHECK(v.age.box == 20 && v.age.wait == 35 && v.age.draw == 70);
    CHECK(is(v.draws.last.text, "30") && is(v.draws.average.text, "75") && is(v.route.rates[STOP_SCREEN].text, "4"));
    CHECK(is(v.figures.slow.text, "1") && is(v.figures.worst.text, "130"));
    CHECK(is(v.figures.held.text, "0") && is(v.figures.load_worst.text, "90"));
    CHECK(v.draws.bars[DRAW_BARS - 1] == 30 && v.draws.bars[DRAW_BARS - 4] == 40);
    CHECK(v.draws.bars[DRAW_BARS - 5] == NOTHING);
    debug_memory_second(&m, &in, 0, 0, 1000); /* another tab: the rate stays */
    view(&v, &in, S_LIVE);
    CHECK(is(v.route.rates[STOP_SCREEN].text, "4"));
    for (unsigned i = 0; i < DRAW_BARS + 1; i++)
        debug_memory_draw(&m, i ? i : 70000, i ? i : 70000, 0, some(0), 0);
    view(&v, &in, S_LIVE);
    CHECK(v.draws.bars[0] == 1 && v.draws.bars[DRAW_BARS - 1] == DRAW_BARS);
}

static void test_what_holds_a_draw_up(void)
{
    memset(&m, 0, sizeof m);
    DebugInput in = {0};
    debug_memory_draw(&m, 101, 50, 0, some(0), 0); /* slow, by others */
    debug_memory_draw(&m, 101, 51, 0, some(0), 0); /* slow by itself */
    debug_memory_draw(&m, 100, 0, 0, some(0), 0);  /* not slow */
    debug_memory_read_time(&m, 9);
    debug_memory_read_time(&m, 4);
    view(&v, &in, S_LIVE);
    CHECK(is(v.figures.slow.text, "2") && is(v.figures.held.text, "1") && is(v.figures.read_worst.text, "9"));
}

/* The rate shown is the mean of the last ten whole seconds on the Drive tab. */
static void test_draw_rate(void)
{
    memset(&m, 0, sizeof m);
    DebugInput in = {0};
    debug_memory_second(&m, &in, 0, 1, 1000);
    for (int second = 0; second < 12; second++) {
        for (int i = 0; i < (second < 2 ? 1 : second % 2 ? 20 : 11); i++)
            debug_memory_draw(&m, 10, 10, 0, some(0), 0);
        debug_memory_second(&m, &in, 0, 1, 1000);
        view(&v, &in, S_LIVE);
        if (second == 1)
            CHECK(is(v.route.rates[STOP_SCREEN].text, "1"));
    }
    CHECK(is(v.route.rates[STOP_SCREEN].text, "16"));
}

static void test_board(void)
{
    memset(&m, 0, sizeof m);
    DebugInput in = {.frame_age = some(700), .cores = {some(4000), some(12000)}, .ram = some(8800), .uptime = some(12500)};
    debug_memory_second(&m, &in, 1, 0, 1000);
    debug_memory_second(&m, &in, 0, 0, 1000); /* not live: not kept */
    CHECK(m.seconds == 1);
    view(&v, &in, S_LIVE);
    CHECK(v.cores[0].bars[CORE_BARS - 1] == 40 && v.cores[1].bars[CORE_BARS - 1] == 100);
    CHECK(is(v.cores[0].now.text, "40") && v.cores[0].live && is(v.board.frame.text, "7"));
    CHECK(is(v.board.ram.text, "88") && is(v.board.uptime, "2 h 05"));
    view(&w, &in, S_STALE);
    CHECK(is(w.cores[0].now.text, "--") && !w.cores[0].live && is(w.board.frame.text, "--"));
    CHECK(debug_view_changes(&v, &w) == (1u << DZ_HEADER | 1u << DZ_CORES | 1u << (DZ_CORES + 1) | 1u << DZ_BOARD));
    debug_memory_draw(&m, 40, 40, 1, some(1000), 50);
    view(&w, &in, S_LIVE);
    CHECK(debug_view_changes(&v, &w) == (1u << DZ_AGE | 1u << DZ_DRAWS | 1u << DZ_FIGURES));
}

int main(void)
{
    test_empty();
    test_rates_and_cut();
    test_draws_and_ages();
    test_what_holds_a_draw_up();
    test_draw_rate();
    test_board();
    printf("%d checks, %d failures\n", checks, failures);
    return failures != 0;
}
