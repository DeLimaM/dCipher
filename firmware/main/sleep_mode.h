/* WiCAN Pro sleep (sleep_mode.c): rule in tripstate.h and tripsleep.h, after wican-fw v4.52p. */
#pragma once

#include <stdbool.h>
#include <stddef.h>

#include "tripnet.h"
#include "tripwake.h"

/* Before sleep, the current mode tidies up (recorder: capture written to the archive, CAN closed, Wi-Fi off;
 * bridge: tasks stopped, CAN closed). Called once, from the sleep task. */
typedef void (*sleep_prepare_t)(void);

/* Whether a host uses the USB now (tst_step's `host`): the head unit on the key, the computer on the bridge. */
typedef bool (*sleep_host_t)(void);

/* Bus activity and voltage monitoring, and sleep. */
void sleep_mode_start(sleep_prepare_t prepare, sleep_host_t host);
/* XS: sleep requested right away, host on the USB or not (tests). With the bus talking, it wakes the board at
 * once. */
void sleep_mode_force(void);
/* Work left for the NAS (archive sectors to send, image to install: tst_hold_session during a session,
 * tst_hold_between between two): sleep delayed while true, within the limit of the hold (TS_HOLD_MAX_MS). Set by the
 * network task. */
void sleep_mode_hold(bool hold);
/* True: the network task finished a pass (a scan with no network, or a session) with no restart waiting, and a
 * scheduled wake-up may sleep again (tst_step). False: a new pass starts, the wake-up waits for its end. */
void sleep_mode_net_done(bool done);
/* XV: "XV <mV> <state>" then the report of the previous sleep, kept in RTC memory across the restart. */
size_t sleep_mode_report(char *out, size_t size);
/* The sleep this boot comes out of, in a wake-up record (reason, naps, voltages, scheduled wake-up held back);
 * nothing set if there is none. Same answer before and after sleep_mode_start. */
void sleep_mode_fill_wake(tw_record_t *r);
/* What ended the sleep this boot comes out of (TN_WAKE_NONE: not a wake-up); same answer before and after
 * sleep_mode_start. */
tn_wake_t sleep_mode_wake(void);
/* `,"sleep":{…}`: report of the sleep this boot comes out of, for the status sent to the NAS (ts_report_json); empty
 * string and 0 if there is none (power cut, first boot). */
size_t sleep_mode_status_json(char *out, size_t size);
