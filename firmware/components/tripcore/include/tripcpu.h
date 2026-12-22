/*
 * CPU load report sent to the NAS with the status, in plain C (also built on the host).
 *
 * Once a second the firmware reads, for each core, the time spent by its FreeRTOS idle task and the time elapsed
 * (cpu_load.c). This module turns the differences into a load per core and keeps them since boot, apart by phase:
 * - `capture`: recording with no connection to a network (the MediaNav dashboard runs in this phase);
 * - `link`: network activity (Wi-Fi scan, then connection), with or without a capture;
 * the rest (asleep, waiting) is not kept. For each phase: seconds counted; for each core, mean load, busiest second and
 * seconds above half and above 80 % (a lone peak apart from a lasting load); the CAN frames received per second (mean
 * and busiest second), to compare a test with the bus of a real trip.
 * Nothing is reset when a status goes out: every status of a boot repeats the figures, a lost one loses nothing.
 * Time spent in interrupts while the idle task was running counts as idle: the load is a floor.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define TCPU_CORES 2

typedef enum {
    TCPU_OTHER,
    TCPU_CAPTURE,
    TCPU_LINK,
} tcpu_phase_t;

typedef struct {
    uint32_t seconds;                /* samples counted */
    uint64_t span_us[TCPU_CORES];    /* time covered */
    uint64_t busy_us[TCPU_CORES];    /* time not spent in the idle task */
    uint16_t peak_permille[TCPU_CORES];
    uint32_t over_500[TCPU_CORES];   /* seconds above 500 per mille */
    uint32_t over_800[TCPU_CORES];   /* seconds above 800 per mille */
    uint64_t frames;                 /* CAN frames received */
    uint32_t peak_frames_per_s;
} tcpu_phase_stats_t;

typedef struct {
    bool primed; /* a first reading is kept */
    uint64_t t_us[TCPU_CORES];
    uint64_t idle_us[TCPU_CORES];
    uint32_t frames;
    tcpu_phase_stats_t capture, link;
} tcpu_t;

/* One reading of a core: time now and total time of its idle task, both in microseconds, same clock. */
typedef struct {
    uint64_t t_us;
    uint64_t idle_us;
} tcpu_reading_t;

void tcpu_init(tcpu_t *c);
/* Adds the interval since the previous reading to `phase`. `frames`: frames received since boot (wraps). The first
 * call only keeps the reading. A core whose clock did not move is left out of this interval. */
void tcpu_sample(tcpu_t *c, tcpu_phase_t phase, const tcpu_reading_t r[TCPU_CORES], uint32_t frames);
/* Load of a core between two of its readings, rounded percent. False, `percent` untouched, if its clock did not move. */
bool tcpu_percent(const tcpu_reading_t *before, const tcpu_reading_t *now, uint8_t *percent);
/* `,"cpu":{…}` for the status; a phase with no second counted is left out. 0 if `size` is not enough. */
size_t tcpu_json(char *out, size_t size, const tcpu_t *c);
