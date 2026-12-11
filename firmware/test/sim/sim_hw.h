/* The simulated board's hardware, as the test drivers set it up and read it back. */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "sim_idf.h"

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
/* The NVS kept in this file: read now, written at each commit. */
void sim_nvs_file(const char *path);
/* esp_random's draws start from `seed`. */
void sim_random_seed(uint32_t seed);
uint32_t sim_random_next(void);

/* ------------------------------------------------------------------------------- boots (sim_boot.c) ---- */

/* Exit status of a boot that ends in a restart (esp_restart) or a power cut: the test starts the program again. */
#define SIM_EXIT_RESTART 70
#define SIM_EXIT_POWER_CUT 71
/* Stands for the signature of an image signed with the board's key: esp_ota_end refuses an image not ending with it. */
#define SIM_SIGNATURE "dcipher-sim-signed"

/* Called once as the boot ends, before the process exits: "restart" or "power_cut". */
typedef void (*sim_report_fn)(const char *end);

/* First thing in main(), before the kernel: the state kept in `dir` loaded (world time, RTC memory, NVS, otadata,
 * slots), the bootloader's choice made. `version`: of the image in ota_0 if nothing was ever flashed. */
void sim_boot_begin(const char *dir, const char *version);
/* World time of this boot, for sim_kernel_init_at. */
uint64_t sim_boot_world_us(void);
/* Boots before this one. */
uint32_t sim_boot_number(void);
void sim_boot_on_exit(sim_report_fn report);
/* Until the board sleeps with nothing left to wake it. */
void sim_boot_wait_end(void);
/* The application slot `subtype` (ota_0, ota_1), or NULL. */
const esp_partition_t *sim_boot_app_partition(esp_partition_subtype_t subtype);

/* Power cut at the first storage write at or after `world_ms`; power back `off_ms` later. */
void sim_power_cut(uint64_t world_ms, uint64_t off_ms);
bool sim_power_cut_due(void);
_Noreturn void sim_power_cut_now(void);

/* Battery voltage: a parked car's, 12.6 V, all along. */
uint32_t sim_battery_mv(void);

typedef struct {
    uint32_t naps;            /* light sleeps */
    uint64_t asleep_us;       /* uptime of the first light sleep */
    uint32_t rollbacks;       /* PENDING_VERIFY images the bootloader aborted at this boot */
    uint32_t installed, refused; /* images accepted or refused by esp_ota_end */
    uint32_t confirmed;       /* images marked valid */
    unsigned running_slot;
    uint32_t otadata_state;   /* of the active otadata entry; ESP_OTA_IMG_UNDEFINED if none */
    bool warm;                /* RTC memory kept: software restart */
} sim_boot_stats_t;

sim_boot_stats_t sim_boot_stats(void);

/* ------------------------------------------------------------------------------------------- CAN bus ---- */

/* One frame of the replayed bus: as the transceiver delivers it, at `t_ms` of world time (sim_kernel.h: the board's
 * uptime as long as it has not restarted). */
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
/* World time of the next frame on the bus, µs; UINT64_MAX if none is left. */
uint64_t sim_bus_next_us(void);
/* Replay indices of the frames handed to the controller during this boot, as runs "first-last,first-last". */
void sim_bus_delivered(char *out, size_t size);

/* --------------------------------------------------------------------------- network (sim_net.c) ---- */

/* A Wi-Fi network around the board, visible from `from_ms` to `to_ms` of world time (UINT64_MAX: until the end).
 * Joining it needs its password. A link on it drops when it stops being visible. */
void sim_wifi_add(const char *ssid, const char *pass, int8_t rssi, uint64_t from_ms, uint64_t to_ms);
/* The NAS refuses connections (service down) from `from_ms` to `to_ms` of world time. Several windows
 * allowed. */
void sim_nas_down(uint64_t from_ms, uint64_t to_ms);
/* The `nth` archive upload (from 1) loses its link after `bytes` of its body. */
void sim_http_cut(uint32_t nth, uint32_t bytes);
/* The NAS's clock follows the board's: before each request the world time (ms, u64 little-endian) is written to `path`,
 * which the test's NAS reads as its time. */
void sim_nas_clock(const char *path);
/* Link throughput, bytes per second of virtual time (each HTTP body takes its size / rate). */
void sim_link_rate(uint32_t bytes_per_s);

typedef struct {
    uint32_t scans, joins, join_failures, drops, tunnels;
    uint32_t requests, refused, cut; /* HTTP requests opened, refused (no link or NAS down), cut on purpose */
    uint32_t health, archive, poll, config, device, other; /* requests per route */
    uint32_t archive_bytes;                                 /* body bytes of the archive uploads that completed */
} sim_net_stats_t;

sim_net_stats_t sim_net_stats(void);

/* --------------------------------------------------------------------- modules replaced (sim_fakes.c) ---- */

typedef struct {
    uint32_t key_frames; /* frames handed to the MediaNav key */
    bool transceiver;    /* active at the end of the run */
    uint32_t led_writes;
    bool can_wake_armed;   /* wake-up on bus activity armed for the light sleep (board_can_wake_arm) */
    uint32_t chip_sleeps;  /* OBD chip put to sleep */
} sim_fakes_stats_t;

sim_fakes_stats_t sim_fakes_stats(void);
