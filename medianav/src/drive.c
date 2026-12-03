#include "drive.h"

const short drive_sine[DRIVE_SECTORS] = {0, 707, 1000, 707, 0, -707, -1000, -707};
const short drive_cosine[DRIVE_SECTORS] = {1000, 707, 0, -707, -1000, -707, 0, 707};

int drive_number(const char *text, int *hundredths)
{
    int negative = *text == '-', whole = 0, fraction = 0, digits = 0, decimals = -1;
    if (negative)
        text++;
    for (; *text; text++) {
        if (*text == '.' && decimals < 0) {
            decimals = 0;
        } else if (*text >= '0' && *text <= '9') {
            if (decimals < 0) {
                if (whole >= 2000000) /* the hundredths must fit an int */
                    return 0;
                whole = whole * 10 + (*text - '0');
            } else if (decimals < 2) {
                fraction = fraction * 10 + (*text - '0');
                decimals++;
            }
            digits++;
        } else {
            return 0;
        }
    }
    if (!digits)
        return 0;
    if (decimals == 1)
        fraction *= 10;
    int value = whole * 100 + (decimals > 0 ? fraction : 0);
    *hundredths = negative ? -value : value;
    return 1;
}

Verdict drive_coolant(int coolant)
{
    if (coolant < 6000)
        return (Verdict){TONE_LOW, L"COLD"};
    if (coolant >= 10500)
        return (Verdict){TONE_ALERT, L"HOT"};
    if (coolant >= 9500)
        return (Verdict){TONE_WATCH, L"WARM"};
    return (Verdict){TONE_NORMAL, NULL};
}

Verdict drive_power(int power)
{
    return power < 0 ? (Verdict){TONE_LOW, L"ENGINE BRAKE"} : (Verdict){TONE_NORMAL, NULL};
}

int drive_torque_tone(int torque)
{
    return torque < 0 ? TONE_LOW : TONE_NORMAL;
}

Verdict drive_fuel(int idle, int value)
{
    if (idle)
        return (Verdict){TONE_NORMAL, L"IDLE"};
    return (Verdict){TONE_NORMAL, value == 0 ? L"FUEL CUT" : NULL};
}

/* Whether a wait under a threshold has lasted `wait` ms; starts or restarts it. */
static int held(int under, int *waiting, DWORD *since, DWORD now, DWORD wait)
{
    if (!under) {
        *waiting = 0;
        return 0;
    }
    if (!*waiting) {
        *waiting = 1;
        *since = now;
    }
    return now - *since >= wait;
}

Verdict drive_battery(BatteryWatch *watch, int have, int volts, int running, DWORD now)
{
    int very_low = held(have && volts < DRIVE_BATTERY_VERY_LOW, &watch->very_low, &watch->very_low_since, now,
                        DRIVE_VERY_LOW_MS);
    int low = held(have && running && volts < DRIVE_BATTERY_LOW, &watch->low, &watch->low_since, now, DRIVE_LOW_MS);
    if (very_low)
        return (Verdict){TONE_ALERT, L"LOW"};
    if (low)
        return (Verdict){TONE_WATCH, L"LOW"};
    if (have && volts > DRIVE_BATTERY_HIGH)
        return (Verdict){TONE_WATCH, L"HIGH"};
    return (Verdict){TONE_NORMAL, NULL};
}

unsigned drive_sector(int lat, int lon)
{
    int x = -lat, y = lon; /* right and up on the screen */
    long ax = x < 0 ? -x : x, ay = y < 0 ? -y : y;
    /* tan(22.5°) = 0.4142: within 22.5° of an axis, the sector of that axis */
    if (ax * 10000 <= ay * 4142)
        return y >= 0 ? 0 : 4;
    if (ay * 10000 <= ax * 4142)
        return x >= 0 ? 2 : 6;
    if (x > 0)
        return y > 0 ? 1 : 3;
    return y < 0 ? 5 : 7;
}

int drive_distance(int lat, int lon)
{
    unsigned long square = (unsigned long)((long)lat * lat + (long)lon * lon), root = 0, bit = 1ul << 30;
    while (bit > square)
        bit >>= 2;
    while (bit) {
        if (square >= root + bit) {
            square -= root + bit;
            root = (root >> 1) + bit;
        } else {
            root >>= 1;
        }
        bit >>= 2;
    }
    return (int)root;
}

void drive_gg_add(GgMemory *gg, int lat, int lon)
{
    if (gg->count == DRIVE_TRAIL) {
        for (unsigned i = 1; i < DRIVE_TRAIL; i++) {
            gg->lat[i - 1] = gg->lat[i];
            gg->lon[i - 1] = gg->lon[i];
        }
        gg->count--;
    }
    gg->lat[gg->count] = (short)lat;
    gg->lon[gg->count] = (short)lon;
    gg->count++;
    unsigned sector = drive_sector(lat, lon);
    int distance = drive_distance(lat, lon);
    if (distance > 32767)
        distance = 32767;
    if (distance > gg->reach[sector])
        gg->reach[sector] = (short)distance;
    if ((lat < 0 ? -lat : lat) > (gg->peak_lat < 0 ? -gg->peak_lat : gg->peak_lat))
        gg->peak_lat = (short)lat;
    if (-lon > gg->peak_braking)
        gg->peak_braking = (short)-lon;
    if (lon > gg->peak_accel)
        gg->peak_accel = (short)lon;
}

void drive_trip_feed(TripMemory *trip, const TripSample *sample, int live, DWORD now)
{
    if (!live) {
        trip->ticked = 0;
        return;
    }
    if (sample->have_power && (!trip->have_peak_power || sample->power > trip->peak_power)) {
        trip->have_peak_power = 1;
        trip->peak_power = sample->power;
    }
    if (sample->have_boost && (!trip->have_peak_boost || sample->boost > trip->peak_boost)) {
        trip->have_peak_boost = 1;
        trip->peak_boost = sample->boost;
    }
    int running = (sample->have_flow && sample->flow > 0) || (sample->have_speed && sample->speed > 0);
    DWORD step = now - trip->last_tick;
    if (trip->ticked && step <= DRIVE_TICK_MAX_MS && running) {
        trip->running_ms += step;
        if (sample->have_speed && sample->speed < DRIVE_IDLE_SPEED)
            trip->idle_ms += step;
    }
    trip->ticked = 1;
    trip->last_tick = now;
    if (!sample->have_coolant)
        return;
    if (trip->warm == WARM_UNKNOWN) {
        trip->warm = sample->coolant < DRIVE_WARM ? WARM_GOING : WARM_AT_START;
        trip->warm_start = now;
    } else if (trip->warm == WARM_GOING && sample->coolant >= DRIVE_WARM) {
        trip->warm = WARM_DONE;
        trip->warm_ms = now - trip->warm_start;
    }
    if (trip->samples && now - trip->last_sample < DRIVE_HISTORY_MS)
        return;
    if (trip->samples == DRIVE_HISTORY) {
        for (unsigned i = 1; i < DRIVE_HISTORY; i++)
            trip->coolant[i - 1] = trip->coolant[i];
        trip->samples--;
    }
    trip->coolant[trip->samples++] = (short)(sample->coolant > 32767 ? 32767 : sample->coolant);
    trip->last_sample = now;
}

DWORD drive_warm_ms(const TripMemory *trip, DWORD now)
{
    return trip->warm == WARM_GOING ? now - trip->warm_start : trip->warm == WARM_DONE ? trip->warm_ms : 0;
}

int drive_scale(int value, int lo, int hi, int x, int w)
{
    if (value < lo)
        value = lo;
    if (value > hi)
        value = hi;
    return x + (int)((long)(value - lo) * w / (hi - lo));
}
