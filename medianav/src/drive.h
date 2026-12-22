/*
 * Rules of the dashboard, the part that needs no window: values read as whole hundredths, the rules that give a
 * value its tone and its word, and the battery's alerts held over time. Built for the host too, to be tested.
 */
#ifndef DRIVE_H
#define DRIVE_H

#include "wince.h"

/* Tone of a value: what the colour of its box shows. */
enum { TONE_NORMAL, TONE_LOW, TONE_WATCH, TONE_ALERT };

typedef struct {
    int tone;
    LPCWSTR word; /* NULL: none */
} Verdict;

/* A value text of the values file ("14.6", "-0.12", "41") as hundredths; 0 when the text is empty or not a
 * number. Digits past the second decimal are dropped. */
int drive_number(const char *text, int *hundredths);

/* A value in hundredths written with `digits` decimals (0 to 2), rounded, "--" when absent. Never "-0". */
void drive_text(WCHAR *out, int have, int value, int digits);

/* Coolant in hundredths of °C: COLD under 60, WARM from 95, HOT from 105. */
Verdict drive_coolant(int coolant);

/* Battery: LOW (alert) under 12.0 V held 1 min; LOW (watch) under 12.5 V held 3 min with the engine running;
 * HIGH (watch) over 15.3 V. A voltage that comes back above a threshold restarts its wait. */
#define DRIVE_BATTERY_LOW 1250
#define DRIVE_BATTERY_VERY_LOW 1200
#define DRIVE_BATTERY_HIGH 1530
#define DRIVE_LOW_MS 180000u
#define DRIVE_VERY_LOW_MS 60000u

typedef struct {
    int low, very_low; /* waiting under the threshold */
    DWORD low_since, very_low_since;
} BatteryWatch;

/* Feeds the voltage in hundredths of V (have = 0: no value, both waits restart), and gives the verdict now. */
Verdict drive_battery(BatteryWatch *watch, int have, int volts, int running, DWORD now);

/* Distance from the centre of an acceleration, in hundredths of g. */
int drive_distance(int lat, int lon);

/* "31 min", then "2 h 05" from 100 minutes; at most 11 characters. */
void drive_duration(LPWSTR out, unsigned minutes);

/* Integer square root. */
int drive_root(unsigned value);

#define DRIVE_TICK_MAX_MS 2000u /* a longer gap between two ticks is not counted */

#endif
