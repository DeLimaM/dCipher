#include "drive.h"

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

void drive_text(WCHAR *out, int have, int value, int digits)
{
    if (!have) {
        out[0] = out[1] = '-';
        out[2] = 0;
        return;
    }
    static const int units[] = {100, 10, 1};
    int unit = units[digits], magnitude = ((value < 0 ? -value : value) + unit / 2) / unit;
    WCHAR reversed[16];
    unsigned n = 0;
    int left = magnitude;
    do {
        if (digits && n == (unsigned)digits)
            reversed[n++] = '.';
        reversed[n++] = (WCHAR)('0' + left % 10);
        left /= 10;
    } while (left || (digits && n < (unsigned)digits + 2));
    if (value < 0 && magnitude)
        *out++ = '-';
    while (n)
        *out++ = reversed[--n];
    *out = 0;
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

static LPWSTR put(LPWSTR out, LPCWSTR string)
{
    while (*string)
        *out++ = *string++;
    *out = 0;
    return out;
}

static LPWSTR put_number(LPWSTR out, unsigned value)
{
    drive_text(out, 1, (int)value * 100, 0);
    while (*out)
        out++;
    return out;
}

void drive_duration(LPWSTR out, unsigned minutes)
{
    if (minutes < 100) {
        put(put_number(out, minutes), L" min");
        return;
    }
    out = put(put_number(out, minutes / 60), minutes % 60 < 10 ? L" h 0" : L" h ");
    put_number(out, minutes % 60);
}

int drive_root(unsigned value)
{
    unsigned root = 0, bit = 1u << 30;
    while (bit > value)
        bit >>= 2;
    while (bit) {
        if (value >= root + bit) {
            value -= root + bit;
            root = (root >> 1) + bit;
        } else {
            root >>= 1;
        }
        bit >>= 2;
    }
    return (int)root;
}

int drive_distance(int lat, int lon)
{
    return drive_root((unsigned)(lat * lat) + (unsigned)(lon * lon));
}
