/*
 * Pages of the dashboard (dash.c), the part that needs no window: values read as whole hundredths, the rules that
 * give a value its tone and its word, the battery's alerts held over time, the memory of the G-G diagram (trail of
 * the last points, furthest point reached in eight directions, peaks) and of the trip since the program started
 * (peaks, time at idle, warm-up, coolant over the last minutes). Built for the host too, to be tested.
 */
#ifndef DRIVE_H
#define DRIVE_H

#include "wince.h"

/* Tone of a value: what its bar and, with a word, its frame show. */
enum { TONE_NORMAL, TONE_LOW, TONE_WATCH, TONE_ALERT };

typedef struct {
    int tone;
    LPCWSTR word; /* NULL: none */
} Verdict;

/* A value text of the values file ("14.6", "-0.12", "41") as hundredths; 0 when the text is empty or not a
 * number. Digits past the second decimal are dropped. */
int drive_number(const char *text, int *hundredths);

/* Coolant in hundredths of °C: COLD under 60, WARM from 95, HOT from 105. */
Verdict drive_coolant(int coolant);

/* Power in hundredths of hp: ENGINE BRAKE under 0. */
Verdict drive_power(int power);

/* Torque in hundredths of Nm: low tone under 0, no word. */
int drive_torque_tone(int torque);

/* Speed in hundredths of km/h under which the consumption shows in L/h, with IDLE. */
#define DRIVE_IDLE_SPEED 300

/* Consumption: IDLE when idling (flow in L/h), FUEL CUT at 0 L/100 km while moving; never an alert. */
Verdict drive_fuel(int idle, int value);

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

/* G-G diagram: lateral (positive to the left) and longitudinal (positive when speeding up) in hundredths of g. */
#define DRIVE_TRAIL 5
#define DRIVE_SECTORS 8

typedef struct {
    short lat[DRIVE_TRAIL], lon[DRIVE_TRAIL]; /* oldest first */
    unsigned count;
    short reach[DRIVE_SECTORS]; /* furthest distance reached, in hundredths of g */
    short peak_lat;             /* lateral furthest from 0, with its sign */
    short peak_braking, peak_accel; /* furthest longitudinal, braking (as a positive number) and speeding up */
} GgMemory;

/* Direction of a point, from 0 (speeding up, up on the screen) clockwise in eighths of a turn: 2 is a turn to the
 * right (the point drawn right), 4 braking, 6 a turn to the left. */
unsigned drive_sector(int lat, int lon);

/* Distance from the centre, in hundredths of g. */
int drive_distance(int lat, int lon);

/* Adds a point: into the trail (the oldest dropped), the reach of its direction and the peaks. */
void drive_gg_add(GgMemory *gg, int lat, int lon);

/* Trip since the program started, fed every tick with the values shown when they are live. */
#define DRIVE_HISTORY 61        /* coolant samples: 10 min */
#define DRIVE_HISTORY_MS 10000u /* between two samples */
#define DRIVE_WARM 6000         /* coolant, hundredths of °C, that ends the warm-up */
#define DRIVE_TICK_MAX_MS 2000u /* a longer gap between two ticks is not counted */

enum { WARM_UNKNOWN, WARM_GOING, WARM_DONE, WARM_AT_START };

typedef struct {
    int have_power, power, have_boost, boost, have_coolant, coolant, have_speed, speed, have_flow, flow;
} TripSample;

typedef struct {
    int have_peak_power, peak_power, have_peak_boost, peak_boost;
    DWORD idle_ms, running_ms, last_tick;
    int ticked;
    int warm;
    DWORD warm_start, warm_ms;
    short coolant[DRIVE_HISTORY]; /* oldest first, hundredths of °C */
    unsigned samples;
    DWORD last_sample;
} TripMemory;

/* The engine runs when fuel flows or the car moves; it idles when it runs under DRIVE_IDLE_SPEED. Time counts only
 * between two live ticks. */
void drive_trip_feed(TripMemory *trip, const TripSample *sample, int live, DWORD now);

/* Warm-up time so far, or its length once done, in ms; 0 when unknown or warm at start. */
DWORD drive_warm_ms(const TripMemory *trip, DWORD now);

/* Horizontal pixel of a value on a scale from lo to hi drawn from x over w pixels, the value held to the scale. */
int drive_scale(int value, int lo, int hi, int x, int w);

/* Sine and cosine of the sector directions, in thousandths. */
extern const short drive_sine[DRIVE_SECTORS], drive_cosine[DRIVE_SECTORS];

#endif
