/*
 * The Stats tab, the part that needs no window: what each measure did since the program started, counted in fixed
 * memory, and the picture to draw, zone by zone as in drive_view.h. stats_draw.c draws it. Values in hundredths.
 */
#ifndef STATS_VIEW_H
#define STATS_VIEW_H

#include "drive_view.h"

/* Measures, in the order of the rows. */
enum {
    M_POWER, M_TORQUE, M_LOAD, M_BOOST, M_MOVING, M_COOLANT, M_BATTERY, M_CHARGE,
    MEASURE_COUNT
};
extern const LPCWSTR stats_names[MEASURE_COUNT];
/* The measure whose trace a tap brings after this one. */
int stats_next(int measure);

#define STATS_CELLS 48                      /* cells of a row's band */
#define STATS_BINS (STATS_CELLS * 5)        /* counters behind them, finer for the median */
#define TRACE_COLUMNS 280
#define TRACE_MS 1000u                      /* length of a column at first; it doubles each time the trace is full */
#define SECTORS 24                          /* directions of the accelerations, from the right, counterclockwise */
#define DISTANCES 40                        /* counters of a direction, 0.02 g each */
#define STILL 3                             /* hundredths of g under which a direction means nothing */

typedef struct {
    unsigned bins[STATS_BINS]; /* ms spent at each value; the ends of the scale take what is beyond */
    unsigned ms;
    unsigned long long sum; /* (value + STATS_OFFSET) x ms */
    int min, max;
} MeasureMemory;
#define STATS_OFFSET 1000000

typedef struct {
    int started, ticked;
    DWORD start, last_tick;
    MeasureMemory measures[MEASURE_COUNT];
    Reading tank;                                 /* last level read */
    unsigned long long distance;                  /* speed x ms */
    unsigned long long moving_flow, moving_speed; /* over FUEL_MOVING only: value x ms */
    /* Trace of the whole trip: lowest and highest value of each column, NOTHING without one. */
    short low[MEASURE_COUNT][TRACE_COLUMNS + 1], high[MEASURE_COUNT][TRACE_COLUMNS + 1]; /* the last one is filling */
    unsigned columns, column_ms, span_ms;
    unsigned directions[SECTORS][DISTANCES]; /* ms */
    int have_g, lat_min, lat_max, lon_min, lon_max;
} StatsMemory;

/* Feeds the counters, every tick, dashboard shown or not; time counts only between two live ticks. */
void stats_memory_feed(StatsMemory *memory, const DriveInput *in, int live, DWORD now);

/* Zones: rectangles that share no pixel. */
enum {
    SZ_HEADER, SZ_CLOCK, SZ_TRACE, SZ_SHAPE, SZ_TITLES, SZ_ROWS,
    STATS_ZONES = SZ_ROWS + MEASURE_COUNT
};
#define STATS_ZONES_ALL ((1u << STATS_ZONES) - 1)

#define TRACE_H 84   /* pixels of the trace's scale */
#define TANK_W 208   /* pixels of the tank's gauge */
#define TANK_FULL 5200 /* highest level the car displays, hundredths of L */
#define BAND_W 230   /* pixels of a row's band */
#define LEVELS 32    /* shades of a cell */

/* Every member is made of 16-bit words, as in DriveView. */
typedef struct {
    struct {
        WCHAR duration[12], distance[12];
        NumberView tank; /* its present level */
        short tank_width; /* pixels of its gauge */
        short state;
    } header;
    struct {
        short hour, minute;
    } clock;
    struct {
        short measure, zero;                          /* zero: pixels under the line the bars start from */
        short up[TRACE_COLUMNS], down[TRACE_COLUMNS]; /* pixels */
    } trace;
    struct {
        short radius[SECTORS]; /* pixels: 95 % of the time in that direction was spent within */
        NumberView left, right, ahead, behind;
    } shape;
    struct {
        short have, average, median; /* pixels in the band */
        short cells[STATS_CELLS];    /* time spent: 0 none, 1 to LEVELS, negative for the values under zero */
        NumberView min_text, average_text, median_text, max_text;
    } rows[MEASURE_COUNT];
} StatsView;

void stats_view(StatsView *view, const StatsMemory *memory, int measure, int state, DWORD now, int hour, int minute);

/* Zones that differ between two pictures, one bit each. */
unsigned stats_view_changes(const StatsView *a, const StatsView *b);

#endif
