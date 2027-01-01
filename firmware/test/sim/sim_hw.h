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
    uint64_t fail_from_us; /* every access fails from this world time on */
    uint32_t reads, writes;
} sim_storage_t;

/* The microSD put in: a file of `mb` megabytes, created blank if its size differs. Without this call, no card. */
sim_storage_t *sim_sd_insert(const char *path, uint32_t mb);
/* The microSD put in fails for good at `world_ms` of world time: every read and write from then on. */
void sim_sd_fail_at(uint64_t world_ms);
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

/* Battery voltage: a parked car's, 12.6 V, unless steps are scripted: `mv` from `world_ms` of world time on, steps in
 * time order. */
/* The run ends at the first nap at or after this world time, rather than as soon as nothing but the board's own timer
 * can wake it. */
void sim_boot_end_at(uint64_t world_ms);
void sim_battery_at(uint64_t world_ms, uint32_t mv);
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
    size_t refused;  /* transmissions the driver refused (sim_bus_tx_refuse) */
    size_t lost;     /* attempts lost on the bus (sim_bus_tx_lose) */
    size_t answered; /* answers of the engine computer handed to the controller (sim_bus_ecu) */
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
/* Transmissions accepted (sent at once) and written to `path`, one line each: world ms, identifier in hex, data in
 * hex. Without this call or an engine computer, a transmission aborts the run. */
void sim_bus_tx_log(const char *path);
/* An engine computer on the bus: it answers each OBD 01 or UDS 22 request sent to 0x7E0 from 0x7E8, 5 ms later, in one
 * frame, but OBD 01 `unsupported_pid`; over [mute_from_ms, mute_to_ms) of world time it answers nothing. */
void sim_bus_ecu(uint64_t mute_from_ms, uint64_t mute_to_ms, uint8_t unsupported_pid);
/* The engine computer turns Stop & Start on at each ignition and off or on at each press of 0x4AC, and reports it in the
 * replayed 0x41A and 0x41D. It reads the button once per 0x41A, a few milliseconds before. `deaf`: the board's own
 * presses do nothing. */
void sim_bus_stop_start(bool deaf);
/* The driver refuses every transmission over [from_ms, to_ms) of world time. */
void sim_bus_tx_refuse(uint64_t from_ms, uint64_t to_ms);
/* Every attempt over [from_ms, to_ms) loses the arbitration: the driver takes the frame, then reports a failure. */
void sim_bus_tx_lose(uint64_t from_ms, uint64_t to_ms);
/* Errors on the bus: the controller is error passive over [from_ms, to_ms), or off the bus for good from from_ms on
 * (to_ms 0): a transmission then aborts the run. It goes on receiving. */
void sim_bus_errors(uint64_t from_ms, uint64_t to_ms);
/* Replay indices of the frames handed to the controller during this boot, as runs "first-last,first-last". */
void sim_bus_delivered(char *out, size_t size);

/* --------------------------------------------------------------------------- network (sim_net.c) ---- */

/* A Wi-Fi network around the board, visible from `from_ms` to `to_ms` of world time (UINT64_MAX: until the end).
 * Joining it needs its password. A link on it drops when it stops being visible. */
void sim_wifi_add(const char *ssid, const char *pass, int8_t rssi, uint64_t from_ms, uint64_t to_ms);
/* The NAS refuses connections (service down) from `from_ms` to `to_ms` of world time. Several windows
 * allowed. */
void sim_nas_down(uint64_t from_ms, uint64_t to_ms);
/* A Wi-Fi scan started from `from_ms` to `to_ms` of world time fails (the driver's error). Several windows allowed. */
void sim_scan_fail(uint64_t from_ms, uint64_t to_ms);
/* The `nth` archive upload (from 1) loses its link after `bytes` of its body. */
void sim_http_cut(uint32_t nth, uint32_t bytes);
/* The NAS predates compressed archive chunks: its health reply does not offer them. */
void sim_http_no_deflate(void);
/* Every compressed archive chunk reaches the NAS damaged: refused. */
void sim_http_spoil_deflate(void);
/* The NAS's clock follows the board's: before each request the world time (ms, u64 little-endian) is written to `path`,
 * which the test's NAS reads as its time. */
void sim_nas_clock(const char *path);
/* Link throughput, bytes per second of virtual time (each HTTP body takes its size / rate). */
void sim_link_rate(uint32_t bytes_per_s);

typedef struct {
    uint32_t scans, scan_failures, joins, join_failures, drops, tunnels;
    uint32_t requests, refused, cut; /* HTTP requests opened, refused (no link or NAS down), cut on purpose */
    uint32_t health, archive, poll, config, device, other; /* requests per route */
    uint32_t archive_bytes;                                 /* body bytes of the archive uploads that completed */
    uint32_t archive_sectors;                               /* sectors those uploads carried */
    uint64_t first_scan_ms, first_request_ms;               /* world time of the first of each; 0 if none */
} sim_net_stats_t;

sim_net_stats_t sim_net_stats(void);

/* ------------------------------------------------------------------------------- USB (sim_usb.c) ---- */

/* One host on the board's USB cable for the whole run: the head unit or the laptop. */

/* The head unit, powered on from `on_ms` to `off_ms` of world time (UINT64_MAX: until the end), its cable in from
 * `on_ms`. Each read of values.txt goes to `reads_path` if not NULL: u64 world ms, then the 1024 bytes read. */
void sim_head_unit(uint64_t on_ms, uint64_t off_ms, const char *reads_path);
/* The log its program writes on the key, from the file at `path`: a line every tenth of a second once powered on. */
void sim_head_unit_log(const char *path);
/* The laptop, plugged in from `in_ms` to `out_ms` of world time. On the key, it asks for the bridge with
 * `bridge_value` as wValue once enumerated; on the bridge, what the board writes goes to `serial_path` if not NULL. */
void sim_laptop(uint64_t in_ms, uint64_t out_ms, uint16_t bridge_value, const char *serial_path);
#define SIM_LAPTOP_LINE_MAX 64
/* A line the laptop sends on the bridge at `at_ms` of world time (\r added), once it is plugged in. */
void sim_laptop_send(uint64_t at_ms, const char *line);

typedef struct {
    uint32_t mounts, disconnects;
    uint32_t head_unit_reads, sectors_read;
    uint32_t vendor_acked, vendor_stalled; /* bridge requests accepted (status stage acknowledged) or stalled */
    uint32_t serial_in, serial_out;        /* bytes over the bridge's USB-Serial-JTAG */
} sim_usb_stats_t;

sim_usb_stats_t sim_usb_stats(void);

/* --------------------------------------------------------------------- modules replaced (sim_fakes.c) ---- */

typedef struct {
    bool transceiver;    /* active at the end of the run */
    bool usb_key, usb_bridge; /* the native USB given to the key, or to the bridge */
    uint32_t led_writes;
    bool can_wake_armed;   /* wake-up on bus activity armed for the light sleep (board_can_wake_arm) */
    uint32_t chip_sleeps;  /* OBD chip put to sleep */
} sim_fakes_stats_t;

sim_fakes_stats_t sim_fakes_stats(void);
