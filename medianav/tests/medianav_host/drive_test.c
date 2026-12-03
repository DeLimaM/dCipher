/* Host test of src/drive.c: numbers, tones and words, the battery's held alerts, the G-G memory, the scale. */
#include "drive.h"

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
    CHECK(drive_power(-1).tone == TONE_LOW && word_is(drive_power(-1), "ENGINE BRAKE"));
    CHECK(drive_power(0).tone == TONE_NORMAL && word_is(drive_power(0), NULL));
    CHECK(drive_torque_tone(-1) == TONE_LOW && drive_torque_tone(0) == TONE_NORMAL);
    CHECK(word_is(drive_fuel(1, 80), "IDLE") && drive_fuel(1, 80).tone == TONE_NORMAL);
    CHECK(word_is(drive_fuel(0, 0), "FUEL CUT") && drive_fuel(0, 0).tone == TONE_NORMAL);
    CHECK(word_is(drive_fuel(0, 640), NULL));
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

static void test_gg(void)
{
    /* lateral positive to the left: drawn left, sector 6 */
    CHECK(drive_sector(0, 0) == 0 && drive_sector(0, 30) == 0 && drive_sector(0, -30) == 4);
    CHECK(drive_sector(-30, 0) == 2 && drive_sector(30, 0) == 6);
    CHECK(drive_sector(-30, 30) == 1 && drive_sector(-30, -30) == 3 && drive_sector(30, -30) == 5);
    CHECK(drive_sector(30, 30) == 7);
    CHECK(drive_sector(-41, 100) == 0 && drive_sector(-42, 100) == 1); /* 22.5° from the axis */
    CHECK(drive_sector(-100, 41) == 2 && drive_sector(-100, 42) == 1);
    CHECK(drive_distance(30, 40) == 50 && drive_distance(-30, -40) == 50 && drive_distance(0, 0) == 0);
    CHECK(drive_distance(85, 85) == 120 && drive_distance(32767, 32767) == 46339);

    GgMemory gg = {0};
    for (int i = 1; i <= 7; i++)
        drive_gg_add(&gg, -i, i * 2);
    CHECK(gg.count == DRIVE_TRAIL && gg.lat[0] == -3 && gg.lat[DRIVE_TRAIL - 1] == -7 && gg.lon[0] == 6);
    CHECK(gg.reach[1] == 15 && gg.reach[0] == 0); /* (7, 14) right and up: 15.6, 26.6° from straight up */
    drive_gg_add(&gg, 0, -64);
    drive_gg_add(&gg, 0, -20);
    CHECK(gg.reach[4] == 64);
    drive_gg_add(&gg, 70, 0);
    CHECK(gg.reach[6] == 70 && gg.lat[DRIVE_TRAIL - 1] == 70);
    for (unsigned i = 0; i < DRIVE_SECTORS; i++)
        CHECK(drive_sine[i] * drive_sine[i] + drive_cosine[i] * drive_cosine[i] >= 999000);
}

static void test_scale(void)
{
    CHECK(drive_scale(-2000, -2000, 8000, 10, 200) == 10);
    CHECK(drive_scale(8000, -2000, 8000, 10, 200) == 210);
    CHECK(drive_scale(0, -2000, 8000, 10, 200) == 50);
    CHECK(drive_scale(-9000, -2000, 8000, 10, 200) == 10 && drive_scale(99999, -2000, 8000, 10, 200) == 210);
}

int main(void)
{
    test_number();
    test_rules();
    test_battery();
    test_gg();
    test_scale();
    printf("drive_test: %u checks, %u failures\n", checks, failures);
    return failures != 0;
}
