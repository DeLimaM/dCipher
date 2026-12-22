/*
 * The Drive tab, the part that needs no window: its histories, and the picture to draw reduced to texts, pixels and
 * steps, zone by zone. Two pictures that compare equal in a zone draw the same pixels there, so only the zones that
 * differ from the picture on screen are drawn again. drive_draw.c draws them. Values in hundredths, as in drive.h.
 */
#ifndef DRIVE_VIEW_H
#define DRIVE_VIEW_H

#include "drive.h"

/* State of the values file, which the whole tab depends on. */
enum { S_NO_FILE, S_BAD_FILE, S_LIVE, S_STALE, S_LOST };
extern const LPCWSTR drive_state_words[]; /* what the screen says of them; nothing when live */

/* Zones: no two of them share a pixel. The arcs and the field between them are not rectangles, the others are. */
enum {
    Z_POWER, Z_POWER_TRACE, Z_LOAD, Z_TORQUE, Z_TORQUE_ARC, Z_FIELD, Z_BOOST_ARC, Z_DPF, Z_CLOCK, Z_FUEL,
    Z_FUEL_TRACE, Z_HEALTH, Z_BOOST,
    ZONE_COUNT
};
#define ZONES_ALL ((1u << ZONE_COUNT) - 1)

#define POWER_TRACE 90      /* samples of power: 45 s */
#define POWER_TRACE_MS 500u
#define FUEL_TRACE 30       /* bars of consumption: 90 s */
#define FUEL_TRACE_MS 3000u
#define FUEL_MOVING 1000    /* speed over which consumption is in L/100 km, not in L/h */
#define TRAIL 12            /* accelerations drawn, the present one included */
#define NOTHING (-32768)    /* a sample without a value */

/* An arc: ARC_STEPS steps of half a degree, zero at ARC_ZERO, the negative side below it. */
#define ARC_STEPS 290
#define ARC_ZERO 52

typedef struct {
    int have, value;
} Reading;

typedef struct {
    Reading power, torque, torque_target, load, boost, boost_target, fuel_l100, fuel_lh, coolant, battery, charge;
    Reading speed, lat, lon, dpf, tank;
} DriveInput;

typedef struct {
    short power[POWER_TRACE]; /* oldest first, whole hp, or NOTHING */
    short fuel[FUEL_TRACE];   /* oldest first, hundredths of L/100 km, or NOTHING */
    unsigned powers, fuels;
    int started; /* the three times below are set */
    DWORD last_tick, last_power, last_fuel;
    unsigned bar_flow, bar_speed, bar_ms;  /* sums of the present bar, over 10 km/h only: value x ms */
    unsigned rest_flow, rest_speed;        /* sums of the trip below one unit of the next two */
    unsigned trip_flow, trip_speed;        /* sums of the trip: value x s */
    short lat[TRAIL], lon[TRAIL];          /* oldest first */
    unsigned points;
} DriveMemory;

/* Feeds the histories, every tick; nothing is kept while the values are not live, so that a frozen history stays. */
void drive_memory_feed(DriveMemory *memory, const DriveInput *in, int live, DWORD now);
/* Adds an acceleration to the trail, at every record. */
void drive_memory_point(DriveMemory *memory, int lat, int lon);
/* Consumption since the program started, in hundredths of L/100 km; 0 before the first 100 m. */
int drive_memory_average(const DriveMemory *memory, int *average);

/* Every member is made of 16-bit words, so that the structures have no padding and compare as bytes. */
typedef struct {
    WCHAR text[10];
} NumberView;
typedef struct {
    short have, step, below; /* below: the value is negative */
    short have_target, target;
} ArcView;
typedef struct {
    short state;
    NumberView power;
    short power_trace[POWER_TRACE]; /* pixels up, or down when negative; NOTHING */
    struct {
        NumberView number;
        short lit; /* steps of the staircase lit, 0 to 10 */
    } load;
    struct {
        NumberView number, target;
        short have_target;
    } torque, boost;
    ArcView torque_arc, boost_arc;
    struct {
        short points, x[TRAIL], y[TRAIL]; /* pixels from the centre, y upwards, the present one last */
    } field;
    short dpf;
    struct {
        short hour, minute;
    } clock;
    struct {
        NumberView number;
        short moving;
    } fuel;
    struct {
        short average, bars[FUEL_TRACE]; /* average: there is one to compare with; bars in pixels, or NOTHING */
    } fuel_trace;
    struct {
        NumberView coolant, battery, charge;
        short coolant_tone, battery_tone, battery_high;
        short coolant_level, charge_level; /* pixels */
    } health;
} DriveView;

void drive_view(DriveView *view, const DriveInput *in, const DriveMemory *memory, int state, Verdict battery,
                int hour, int minute);

/* Whether two parts of a picture, made of 16-bit words, differ. */
int view_differ(const void *a, const void *b, unsigned size);

/* Zones that differ between two pictures, one bit each; all of them when the state differs. */
unsigned drive_view_changes(const DriveView *a, const DriveView *b);

#endif
