/*
 * State shared by the two tasks of the standalone recorder (auto_mode.c: recorder, auto_net.c: network). Private to
 * auto_mode*.c and auto_net.c. Defined in auto_mode.c.
 */
#pragma once

#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#include "auto_mode.h"
#include "tripcore.h"

extern auto_config_t am_cfg;
/* Sleep (auto_mode_park): each task stops by itself at a safe point, outside the archive lock. */
extern atomic_bool am_park, am_net_parked;
/* New NAS settings to apply: raised by the network task, the recorder restarts the board (restart_for_settings). */
extern atomic_bool am_settings_restart;
extern atomic_bool am_update_restart; /* an image received over the air waits for the restart */
extern char am_settings_restart_etag[TCFG_ETAG_SIZE]; /* written before am_settings_restart is raised */
extern uint32_t am_boot_id;
extern volatile bool am_capturing;
extern atomic_bool am_capture_closed;
extern atomic_bool am_time_known;
extern uint64_t am_time_offset_ms; /* written only once, before am_time_known */
extern atomic_uint am_capture_started_ms;

/* Counters sent to the NAS with the board status (no console on this setup). */
typedef struct {
    uint32_t frames, captures, rx_dropped, bus_off;
    uint32_t archive_lost, archive_ok, archive_fail; /* records lost for lack of a buffer, archive uploads */
    char last_error[64];
} am_stats_t;
extern am_stats_t am_stats;

/* Poll list: the boot one (NVS or compiled in), then those sent by the NAS. The network task drops one into
 * am_plan_next and raises am_plan_new; the recorder takes it between two requests and clears the flag. */
extern tc_poll_t am_poll; /* recorder; the network task only reads its counters for the status */
extern tc_poll_plan_t am_plan_next;
extern atomic_bool am_plan_new;

uint64_t am_now_ms(void);
void am_note_error(const char *msg);

/* Network task (auto_net.c): `plan` is the boot list, `plan_from_nas` whether the NAS sent or confirmed it. */
void auto_net_start(const tc_poll_plan_t *plan, bool plan_from_nas);
