/* The simulated board's hardware, as the test drivers set it up and read it back. */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* "trips" partition of partitions.csv. */
#define SIM_FLASH_TRIPS_SIZE 0xBE0000u

/* A storage medium kept in a file: microSD or internal flash. The fail flags make every access fail from then on. */
typedef struct {
    int fd;
    uint64_t bytes;
    bool fail_read, fail_write;
    uint32_t reads, writes;
} sim_storage_t;

/* The microSD put in: a file of `mb` megabytes, created blank if its size differs. Without this call, no card. */
sim_storage_t *sim_sd_insert(const char *path, uint32_t mb);
/* The "trips" partition of the internal flash, created erased if its size differs. Without this call, no partition. */
sim_storage_t *sim_flash_attach(const char *path);
uint32_t sim_wifi_stops(void);

/* ------------------------------------------------------------------------------------------- CAN bus ---- */

/* One frame of the replayed bus: as the transceiver delivers it, at `t_ms` of the board's uptime. */
typedef struct {
    uint32_t t_ms;
    uint32_t id;
    bool ext, rtr;
    uint8_t dlc;
    uint8_t data[8];
} sim_frame_t;

typedef struct {
    size_t frames;    /* in the replay */
    size_t delivered; /* handed to the TWAI driver's reception callback */
    size_t missed;    /* on the bus while the controller was closed */
    size_t transmitted;
} sim_bus_stats_t;

/* Replay file: records of 18 bytes, little-endian: t_ms u32, id u32, flags u8 (1: extended, 2: remote), dlc u8, data
 * 8 bytes. Times never go back. Registers the bus as an interrupt source of the kernel. */
void sim_bus_load(const char *path);
bool sim_bus_done(void);
sim_bus_stats_t sim_bus_stats(void);
/* Time of the last frame of the replay, in ms (0 if empty). */
uint32_t sim_bus_last_ms(void);

/* --------------------------------------------------------------------- modules replaced (sim_fakes.c) ---- */

typedef struct {
    uint32_t key_frames; /* frames handed to the MediaNav key */
    bool transceiver;    /* active at the end of the run */
    uint32_t led_writes;
} sim_fakes_stats_t;

sim_fakes_stats_t sim_fakes_stats(void);
