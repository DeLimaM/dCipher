/*
 * The Debug tab, the part that needs no window: the way of a value from the car to the screen, its age, the time the
 * draws take, the board's load. Counters, then the picture to draw, zone by zone as in drive_view.h; debug_draw.c
 * draws it. Times in milliseconds.
 *
 * The draws counted, and the ages, are those of the Drive tab: they stay as they were while another tab is open.
 *
 * The board's clock and the unit's are not set to each other: an age is made of the age of the last packet's first
 * frame when the board wrote the record, the wait for the read, and the draw. The record may have been written at any
 * time since the read before: the worst age counts all of that time, the average half of it.
 */
#ifndef DEBUG_VIEW_H
#define DEBUG_VIEW_H

#include "drive_view.h"

#define DRAW_BARS 120
#define CORES 2
#define CORE_BARS 90 /* one a second */
#define RATE_SECONDS 10 /* of the draw rate, a mean */
#define SLOW_MS 100  /* a longer draw is slow; held if the dashboard itself worked for less than half of it */
#define AGE_GOAL_MS 100
#define AGE_SCALE_MS 200
#define AGE_WATCH_MS 120

typedef struct {
    unsigned reads, records, draws; /* since the last second */
    unsigned long seq;
    unsigned bad_reads;
    int have_rates, drive_was_open;
    unsigned read_rate, record_rate;
    unsigned short draw_rates[RATE_SECONDS]; /* ring: of the last whole seconds on the Drive tab */
    unsigned drive_seconds;
    unsigned ages, box_sum, wait_sum, draw_age_sum, age_worst;
    unsigned draw_count, draw_sum, draw_last, draw_worst, slow, held;
    unsigned read_worst;
    int reads_timed;
    unsigned short last_draws[DRAW_BARS]; /* ring: draw n is at n % DRAW_BARS */
    unsigned loads, load_last, load_worst;
    unsigned seconds;                            /* of core loads kept */
    unsigned short cores[CORES][CORE_BARS]; /* ring, in % */
} DebugMemory;

/* What the board says of itself; the versions are the record's text. */
typedef struct {
    Reading frames, frame_age, cores[CORES], ram, uptime; /* hundredths */
    const char *firmware, *table;
} DebugInput;

/* A read of the values file; `seq` is the record's number, whether new or not. */
void debug_memory_read(DebugMemory *memory, int good, unsigned long seq);
/* Time a read took, good or not. */
void debug_memory_read_time(DebugMemory *memory, unsigned ms);
/* A partial draw of the Drive tab, `own` ms of it on the processor. `fresh`: it showed a new record, `wait` ms after
 * the read before. */
void debug_memory_draw(DebugMemory *memory, unsigned ms, unsigned own, int fresh, Reading frame_age, unsigned wait);
/* A whole drawing: a tab opened. */
void debug_memory_load(DebugMemory *memory, unsigned ms);
/* About once a second, `elapsed` ms after the last time. */
void debug_memory_second(DebugMemory *memory, const DebugInput *in, int live, int drive_open, unsigned elapsed);

/* Zones: rectangles that share no pixel. */
enum { DZ_HEADER, DZ_CLOCK, DZ_ROUTE, DZ_AGE, DZ_DRAWS, DZ_FIGURES, DZ_CORES, DZ_BOARD = DZ_CORES + CORES, DEBUG_ZONES };
#define DEBUG_ZONES_ALL ((1u << DEBUG_ZONES) - 1)

enum { STOP_CAR, STOP_BOX, STOP_KEY, STOP_SCREEN, STOPS };

/* Every member is made of 16-bit words, as in DriveView. */
typedef struct {
    struct {
        WCHAR firmware[12], table[12];
        short state;
    } header;
    struct {
        short hour, minute;
    } clock;
    struct {
        NumberView rates[STOPS];
        short stopped; /* the first stop, seen from the screen, that gives nothing; the way is cut after it. -1: none */
    } route;
    struct {
        NumberView mean, worst;
        short have, watch, box, wait, draw; /* ms */
    } age;
    struct {
        NumberView last, average;
        short bars[DRAW_BARS]; /* ms, the last one on the right; NOTHING */
    } draws;
    struct {
        NumberView slow, held, worst, read_worst, load_worst;
    } figures;
    struct {
        NumberView now;
        short live, bars[CORE_BARS]; /* %, or NOTHING */
    } cores[CORES];
    struct {
        NumberView frame, ram, bad_reads;
        WCHAR uptime[12];
    } board;
} DebugView;

void debug_view(DebugView *view, const DebugMemory *memory, const DebugInput *in, int state, int hour, int minute);

/* Zones that differ between two pictures, one bit each. */
unsigned debug_view_changes(const DebugView *a, const DebugView *b);

#endif
