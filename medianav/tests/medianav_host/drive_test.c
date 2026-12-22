/* Host test of src/drive.c and src/drive_view.c: numbers, tones and words, the battery's held alerts, the
 * histories of the Drive tab and its picture. */
#include "drive_view.h"

int printf(const char *, ...);

static unsigned checks, failures;

#define CHECK(condition)                                                                                           \
    do {                                                                                                           \
        checks++;                                                                                                  \
        if (!(condition)) {                                                                                        \
            failures++;                                                                                            \
            printf("%s:%d: failed: %s\n", __FILE__, __LINE__, #condition);                                        \
        }                                                                                                          \
    } while (0)

static int word_is(Verdict v, const char *word)
{
    if (!word)
        return v.word == NULL;
    if (!v.word)
        return 0;
    unsigned i = 0;
    for (; word[i]; i++)
        if (v.word[i] != (WCHAR)word[i])
            return 0;
    return v.word[i] == 0;
}

static void test_number(void)
{
    static const struct {
        const char *text;
        int ok, value;
    } cases[] = {
        {"14.6", 1, 1460}, {"-0.12", 1, -12}, {"41", 1, 4100},     {"-6", 1, -600},   {"0.0", 1, 0},
        {"0.925", 1, 92},  {"1.", 1, 100},    {".5", 1, 50},       {"", 0, 0},        {"-", 0, 0},
        {".", 0, 0},       {"1.2.3", 0, 0},   {"12a", 0, 0},       {"--1", 0, 0},     {"19999999.99", 1, 1999999999},
        {"20000000", 0, 0},
    };
    for (unsigned i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        int value = 12345, ok = drive_number(cases[i].text, &value);
        CHECK(ok == cases[i].ok);
        CHECK(value == (ok ? cases[i].value : 12345));
        if (ok != cases[i].ok || (ok && value != cases[i].value))
            printf("  case \"%s\": %d %d\n", cases[i].text, ok, value);
    }
}

static void test_rules(void)
{
    CHECK(drive_coolant(5999).tone == TONE_LOW && word_is(drive_coolant(5999), "COLD"));
    CHECK(drive_coolant(6000).tone == TONE_NORMAL && word_is(drive_coolant(6000), NULL));
    CHECK(drive_coolant(9499).tone == TONE_NORMAL);
    CHECK(drive_coolant(9500).tone == TONE_WATCH && word_is(drive_coolant(9500), "WARM"));
    CHECK(drive_coolant(10500).tone == TONE_ALERT && word_is(drive_coolant(10500), "HOT"));
}

static void test_battery(void)
{
    BatteryWatch watch = {0};
    DWORD t = 0xFFFF0000u; /* the tick count wraps during the wait */
    CHECK(drive_battery(&watch, 1, 1460, 1, t).tone == TONE_NORMAL);
    /* under 12.5 V running: the watch tone after 3 min, not before */
    CHECK(drive_battery(&watch, 1, 1240, 1, t).tone == TONE_NORMAL);
    CHECK(drive_battery(&watch, 1, 1240, 1, t + DRIVE_LOW_MS - 1).tone == TONE_NORMAL);
    Verdict v = drive_battery(&watch, 1, 1240, 1, t + DRIVE_LOW_MS);
    CHECK(v.tone == TONE_WATCH && word_is(v, "LOW"));
    /* back over 12.5 V: the wait starts again */
    CHECK(drive_battery(&watch, 1, 1300, 1, t + DRIVE_LOW_MS + 1).tone == TONE_NORMAL);
    CHECK(drive_battery(&watch, 1, 1240, 1, t + DRIVE_LOW_MS + 2).tone == TONE_NORMAL);
    /* engine stopped: no low watch */
    BatteryWatch stopped = {0};
    CHECK(drive_battery(&stopped, 1, 1230, 0, 0).tone == TONE_NORMAL);
    CHECK(drive_battery(&stopped, 1, 1230, 0, DRIVE_LOW_MS * 2).tone == TONE_NORMAL);
    /* under 12.0 V, running or not: the alert after 1 min */
    BatteryWatch very = {0};
    CHECK(drive_battery(&very, 1, 1190, 0, 1000).tone == TONE_NORMAL);
    v = drive_battery(&very, 1, 1190, 0, 1000 + DRIVE_VERY_LOW_MS);
    CHECK(v.tone == TONE_ALERT && word_is(v, "LOW"));
    /* a missing value restarts the waits */
    CHECK(drive_battery(&very, 0, 0, 0, 2000 + DRIVE_VERY_LOW_MS).tone == TONE_NORMAL);
    CHECK(drive_battery(&very, 1, 1190, 0, 3000 + DRIVE_VERY_LOW_MS).tone == TONE_NORMAL);
    /* over 15.3 V: at once */
    BatteryWatch high = {0};
    v = drive_battery(&high, 1, 1531, 1, 0);
    CHECK(v.tone == TONE_WATCH && word_is(v, "HIGH"));
    CHECK(drive_battery(&high, 1, 1530, 1, 1).tone == TONE_NORMAL);
}

static void test_text(void)
{
    static const struct {
        int have, value, digits;
        const char *text;
    } cases[] = {
        {0, 500, 1, "--"},      {1, 1460, 1, "14.6"}, {1, 92, 2, "0.92"},   {1, -1, 2, "-0.01"}, {1, 5, 2, "0.05"},
        {1, -40, 0, "0"},       {1, 0, 1, "0.0"},     {1, -4250, 0, "-43"}, {1, 95, 1, "1.0"},   {1, 25000, 0, "250"},
        {1, -9999999, 2, "-99999.99"},
    };
    for (unsigned i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        WCHAR out[10];
        drive_text(out, cases[i].have, cases[i].value, cases[i].digits);
        CHECK(word_is((Verdict){0, out}, cases[i].text));
    }
}

static Reading some(int value)
{
    Reading r = {1, value};
    return r;
}

static void test_histories(void)
{
    static DriveMemory m;
    DriveInput in = {.power = some(4100), .fuel_lh = some(500), .speed = some(5000)}; /* 10 L/100 km */
    int average = 0;
    DWORD t = 0xFFFFF000u; /* the tick count wraps */
    drive_memory_feed(&m, &in, 1, t);
    for (int i = 0; i < 30; i++)
        drive_memory_feed(&m, &in, 1, t += 100);
    CHECK(m.powers == 6 && m.power[0] == 41 && m.fuels == 1 && m.fuel[0] == 1000);
    CHECK(!drive_memory_average(&m, &average)); /* 42 m */
    for (int i = 0; i < 60; i++)
        drive_memory_feed(&m, &in, 1, t += 100);
    CHECK(drive_memory_average(&m, &average) && average == 1000);
    in.speed = some(900); /* under 10 km/h: no bar, the average still counts the fuel */
    in.power.have = 0;
    for (int i = 0; i < 30; i++)
        drive_memory_feed(&m, &in, 1, t += 100);
    CHECK(m.fuels == 4 && m.fuel[3] == NOTHING && m.power[m.powers - 1] == NOTHING);
    CHECK(drive_memory_average(&m, &average) && average > 1000);
    DriveMemory before = m;
    drive_memory_feed(&m, &in, 0, t += 60000); /* stale: nothing moves, and the gap is not counted */
    drive_memory_feed(&m, &in, 1, t += 60000);
    CHECK(m.powers == before.powers && m.fuels == before.fuels && m.trip_flow == before.trip_flow);
    drive_memory_feed(&m, &in, 1, t += DRIVE_TICK_MAX_MS + 1);
    CHECK(m.trip_flow == before.trip_flow);
    for (int i = 0; i < 1000; i++)
        drive_memory_feed(&m, &in, 1, t += 500);
    CHECK(m.powers == POWER_TRACE && m.fuels == FUEL_TRACE);
    /* A day at the highest flow kept, 100 L/h at 50 km/h, stays inside 32 bits. */
    static DriveMemory day;
    in.fuel_lh = some(999999);
    in.speed = some(5000);
    drive_memory_feed(&day, &in, 1, 0);
    for (DWORD i = 1; i <= 7200; i++)
        drive_memory_feed(&day, &in, 1, i * 500);
    CHECK(drive_memory_average(&day, &average) && average == 20000);
}

static void test_picture(void)
{
    static DriveMemory m;
    static DriveView a, b;
    Verdict calm = {TONE_NORMAL, NULL};
    DriveInput in = {.torque = some(-6000), .torque_target = some(25000), .boost = some(0), .load = some(5300)};
    drive_view(&a, &in, &m, S_LIVE, calm, 9, 5);
    CHECK(a.torque_arc.step == 0 && a.torque_arc.below && a.torque_arc.target == ARC_STEPS);
    CHECK(a.boost_arc.step == ARC_ZERO && !a.boost_arc.below && !a.boost_arc.have_target);
    CHECK(a.load.lit == 6 && a.power_trace[0] == NOTHING && !a.fuel_trace.average && !a.field.points);
    drive_view(&b, &in, &m, S_LIVE, calm, 9, 5);
    CHECK(drive_view_changes(&a, &b) == 0);
    in.torque = some(99999); /* held to the scale */
    drive_view(&b, &in, &m, S_LIVE, calm, 9, 6);
    CHECK(b.torque_arc.step == ARC_STEPS);
    CHECK(drive_view_changes(&a, &b) == (1u << Z_TORQUE | 1u << Z_TORQUE_ARC | 1u << Z_CLOCK));
    in.torque = some(-6000);
    in.lat = some(200);
    in.lon = some(0);
    drive_memory_point(&m, 200, 0);
    drive_view(&b, &in, &m, S_LIVE, calm, 9, 5);
    CHECK(b.field.points == 1 && b.field.x[0] == -136 && b.field.y[0] == 0); /* to the left, held to the rim */
    CHECK(drive_view_changes(&a, &b) == 1u << Z_FIELD);
    for (int i = 0; i < TRAIL + 3; i++)
        drive_memory_point(&m, 0, i);
    drive_view(&b, &in, &m, S_LIVE, calm, 9, 5);
    CHECK(b.field.points == TRAIL && b.field.y[TRAIL - 1] == (TRAIL + 2) * 7 / 4 && m.lon[0] == 3);
    in.lat.have = 0;
    in.dpf = some(100);
    in.battery = some(1560);
    in.coolant = some(10600);
    drive_view(&b, &in, &m, S_LIVE, (Verdict){TONE_WATCH, L"HIGH"}, 9, 5);
    CHECK(b.dpf && b.health.battery_high && b.health.coolant_tone == TONE_ALERT && b.health.coolant_level == 47);
    CHECK(drive_view_changes(&a, &b) == (1u << Z_DPF | 1u << Z_HEALTH));
    drive_view(&b, &in, &m, S_STALE, calm, 9, 5);
    CHECK(!b.dpf && drive_view_changes(&a, &b) == ZONES_ALL);
    /* Histories end at the right edge, in pixels, stretched below zero and held to their height. */
    static DriveMemory h = {.power = {100, -10, NOTHING, 900}, .powers = 4, .fuel = {1000, 500, 9000, NOTHING},
                            .fuels = 4, .trip_flow = 1000, .trip_speed = 10000 * 10};
    drive_view(&b, &in, &h, S_LIVE, calm, 9, 5);
    const short *p = &b.power_trace[POWER_TRACE - 4], *f = &b.fuel_trace.bars[FUEL_TRACE - 4];
    CHECK(p[0] == 42 && p[1] == -7 && p[2] == NOTHING && p[3] == 45 && p[-1] == NOTHING);
    CHECK(b.fuel_trace.average && f[0] == 20 && f[1] == 10 && f[2] == 20 && f[3] == NOTHING);
}

int main(void)
{
    test_number();
    test_rules();
    test_battery();
    test_text();
    test_histories();
    test_picture();
    printf("drive_test: %u checks, %u failures\n", checks, failures);
    return failures != 0;
}
