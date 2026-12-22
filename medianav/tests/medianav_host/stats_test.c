/* Host test of src/stats_view.c: counters, median, averages, trace, directions, and the picture's changes. */
#include "stats_view.h"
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

static StatsMemory m;
static StatsView v, w;
static DWORD t;

static void run(const DriveInput *in, int ticks, DWORD step)
{
    for (int i = 0; i < ticks; i++)
        stats_memory_feed(&m, in, 1, t += step);
}

static void restart(DWORD now)
{
    memset(&m, 0, sizeof m);
    t = now;
}

static void test_empty(void)
{
    restart(0);
    stats_view(&v, &m, M_POWER, S_NO_FILE, 0, 9, 5);
    CHECK(is(v.header.duration, "0 min") && is(v.header.distance, "0.0 km") && v.header.state == S_NO_FILE);
    CHECK(!v.rows[M_POWER].have && is(v.rows[M_POWER].median_text.text, "--") && is(v.shape.left.text, "--"));
    CHECK(v.trace.zero == 15 && !v.trace.up[0] && stats_view_changes(&v, &v) == 0);
}

static void test_rows(void)
{
    restart(0xFFFFFF00u); /* the tick count wraps */
    DriveInput in = {.power = some(-1000), .torque = some(99999), .battery = some(1450), .charge = some(8400)};
    run(&in, 1, 100); /* the first tick has no length */
    CHECK(!m.measures[M_POWER].ms);
    run(&in, 10, 100);
    in.power = some(4000);
    run(&in, 30, 100);
    CHECK(m.measures[M_POWER].ms == 4000);
    stats_view(&v, &m, M_POWER, S_LIVE, t, 9, 5);
    CHECK(is(v.rows[M_POWER].min_text.text, "-10") && is(v.rows[M_POWER].max_text.text, "40"));
    CHECK(is(v.rows[M_POWER].average_text.text, "28")); /* 27.5: weighted by time */
    CHECK(is(v.rows[M_POWER].median_text.text, "40"));
    CHECK(v.rows[M_POWER].cells[(2500 - 1000) * 48 / 13500] < 0 && v.rows[M_POWER].cells[(2500 + 4000) * 48 / 13500] == LEVELS);
    CHECK(is(v.rows[M_TORQUE].max_text.text, "1000") && v.rows[M_TORQUE].average == BAND_W); /* held to the scale */
    CHECK(is(v.rows[M_BATTERY].median_text.text, "14.5") && is(v.rows[M_CHARGE].median_text.text, "84"));
    CHECK(!v.rows[M_LOAD].have);
    in.power = some(0); /* the cell zero lies in is not under zero */
    run(&in, 1, 100);
    stats_view(&v, &m, M_POWER, S_LIVE, t, 9, 5);
    CHECK(v.rows[M_POWER].cells[2500 * 48 / 13500] > 0);
    /* stale: nothing counted, nor the gap that follows; nor a gap between two live ticks */
    stats_memory_feed(&m, &in, 0, t += 100);
    stats_memory_feed(&m, &in, 1, t += 60000);
    stats_memory_feed(&m, &in, 1, t += DRIVE_TICK_MAX_MS + 1);
    stats_memory_feed(&m, &in, 1, t);
    CHECK(m.measures[M_POWER].ms == 4100);
}

static void test_median_of_an_even_spread(void)
{
    restart(0);
    DriveInput in = {0};
    for (int i = 0; i <= 10000; i += 10) {
        in.load = some(i);
        run(&in, 1, 100);
    }
    stats_view(&v, &m, M_LOAD, S_LIVE, t, 9, 5);
    CHECK(is(v.rows[M_LOAD].median_text.text, "50") && is(v.rows[M_LOAD].average_text.text, "50"));
    CHECK(v.rows[M_LOAD].median >= 114 && v.rows[M_LOAD].median <= 116);
}

static void test_fuel(void)
{
    restart(0);
    /* 6 min at 100 km/h and 5 L/h, then 6 min at 20 km/h and 4 L/h: 0.9 L over 12 km. */
    DriveInput in = {.speed = some(10000), .fuel_lh = some(500), .fuel_l100 = some(500)};
    run(&in, 3601, 100);
    in = (DriveInput){.speed = some(2000), .fuel_lh = some(400), .fuel_l100 = some(2000)};
    run(&in, 3600, 100);
    in = (DriveInput){.speed = some(0), .fuel_lh = some(80), .fuel_l100 = some(0)};
    run(&in, 100, 100);
    stats_view(&v, &m, M_MOVING, S_LIVE, t, 9, 5);
    CHECK(is(v.rows[M_MOVING].average_text.text, "7.5") && is(v.rows[M_MOVING].min_text.text, "5.0"));
    CHECK(is(v.header.distance, "12.0 km") && is(v.header.duration, "12 min"));
}

static void test_tank(void)
{
    restart(0);
    stats_view(&v, &m, M_POWER, S_LIVE, 0, 9, 5);
    CHECK(is(v.header.tank.text, "--") && !v.header.tank_width);
    DriveInput in = {.tank = some(5200)};
    run(&in, 2, 100);
    stats_view(&v, &m, M_POWER, S_LIVE, t, 9, 5);
    CHECK(is(v.header.tank.text, "52") && v.header.tank_width == TANK_W);
    in.tank = some(2600);
    run(&in, 1, 100);
    in.tank.have = 0; /* the last level stays */
    run(&in, 1, 100);
    stats_view(&w, &m, M_POWER, S_LIVE, t, 9, 5);
    CHECK(is(w.header.tank.text, "26") && w.header.tank_width == TANK_W / 2);
    CHECK(stats_view_changes(&v, &w) == 1u << SZ_HEADER);
}

static void test_long_trip(void)
{
    restart(0);
    DriveInput in = {.speed = some(25000), .fuel_lh = some(10000), .fuel_l100 = some(4000), .torque = some(25000)};
    run(&in, 86401, 1000); /* a day */
    stats_view(&v, &m, M_TORQUE, S_LIVE, t, 9, 5);
    CHECK(is(v.rows[M_MOVING].average_text.text, "40.0") && is(v.rows[M_TORQUE].average_text.text, "250"));
    CHECK(is(v.header.distance, "6000.0 km") && is(v.header.duration, "24 h 00"));
    CHECK(m.columns >= TRACE_COLUMNS / 2 && m.columns < TRACE_COLUMNS && m.span_ms == 512000);
}

static void test_trace(void)
{
    restart(0);
    DriveInput in = {.power = some(11000)};
    run(&in, 11, 100);
    CHECK(m.columns == 1 && m.high[M_POWER][0] == 11000);
    in.power = some(-2500);
    run(&in, 10, 100);
    in.power.have = 0;
    run(&in, 10, 100);
    stats_view(&v, &m, M_POWER, S_LIVE, t, 9, 5);
    CHECK(v.trace.up[0] == 68 && !v.trace.down[0] && !v.trace.up[100] && v.trace.down[100] == 15);
    CHECK(!v.trace.up[279] && !v.trace.down[279]);
    /* Folded in two when full: the extremes stay, a column without value gives way to its neighbour. */
    in.power = some(3000);
    run(&in, 277 * 10, 100);
    CHECK(m.columns == TRACE_COLUMNS / 2 && m.span_ms == 2 * TRACE_MS);
    CHECK(m.high[M_POWER][0] == 11000 && m.low[M_POWER][0] == -2500 && m.low[M_POWER][1] == 3000);
    CHECK(m.low[M_LOAD][0] == NOTHING && m.low[M_POWER][m.columns] == NOTHING);
    stats_view(&v, &m, M_BATTERY, S_LIVE, t, 9, 5);
    CHECK(v.trace.zero == 0 && v.trace.measure == M_BATTERY);
}

static void test_shape(void)
{
    static const struct {
        int lat, lon, sector;
    } cases[] = {{-50, 1, 0},  {-50, 25, 1}, {-50, 40, 2}, {-40, 50, 3}, {-20, 50, 4}, {-1, 50, 5},
                 {1, 50, 6},   {50, 1, 11},  {50, -1, 12}, {1, -50, 17}, {-1, -50, 18}, {-50, -1, 23},
                 {-50, 0, 0},  {0, 50, 6},   {50, 0, 12},  {0, -50, 18}};
    for (unsigned i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        restart(0);
        DriveInput in = {.lat = some(cases[i].lat), .lon = some(cases[i].lon)};
        run(&in, 21, 100);
        unsigned spent = 0;
        for (unsigned d = 0; d < DISTANCES; d++)
            spent += m.directions[cases[i].sector][d];
        CHECK(spent == 2000);
    }
    restart(0);
    DriveInput in = {.lat = some(0), .lon = some(-40)};
    run(&in, 98, 100);
    in.lon = some(-78); /* a brief peak: an extreme, outside the 95 % */
    run(&in, 4, 100);
    in.lon = some(1); /* standing still: no direction */
    run(&in, 500, 100);
    stats_view(&v, &m, M_POWER, S_LIVE, t, 9, 5);
    CHECK(v.shape.radius[18] == 2 * 42 * 52 / 400 && v.shape.radius[17] == 42 * 52 / 400 && !v.shape.radius[6]);
    CHECK(is(v.shape.behind.text, "0.78") && is(v.shape.ahead.text, "0.01") && is(v.shape.left.text, "0.00"));
}

static void test_changes(void)
{
    restart(0);
    DriveInput in = {.coolant = some(8000), .speed = some(5000)};
    run(&in, 51, 100); /* five whole columns of the trace */
    stats_view(&v, &m, M_COOLANT, S_LIVE, t, 9, 5);
    stats_view(&w, &m, M_POWER, S_LIVE, t, 9, 5);
    CHECK(stats_view_changes(&v, &w) == 1u << SZ_TRACE);
    stats_view(&w, &m, M_COOLANT, S_STALE, t, 9, 6);
    CHECK(stats_view_changes(&v, &w) == (1u << SZ_HEADER | 1u << SZ_CLOCK));
    in.coolant = some(9000);
    in.lat = some(0);
    in.lon = some(30);
    run(&in, 5, 100);
    stats_view(&w, &m, M_COOLANT, S_LIVE, t, 9, 5);
    CHECK(stats_view_changes(&v, &w) == (1u << (SZ_ROWS + M_COOLANT) | 1u << SZ_SHAPE));
    int seen = 1, k = M_POWER;
    while ((k = stats_next(k)) != M_POWER)
        seen++;
    CHECK(seen == MEASURE_COUNT);
}

int main(void)
{
    test_empty();
    test_rows();
    test_median_of_an_even_spread();
    test_fuel();
    test_tank();
    test_long_trip();
    test_trace();
    test_shape();
    test_changes();
    printf("%d checks, %d failures\n", checks, failures);
    return failures != 0;
}
