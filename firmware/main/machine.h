/* The board's state machine: what the board is doing now, as one name (tst_state, tripstate.h, in plain C also built on
 * the host), shown by the status LED and sent to the NAS as `phase`. Each part of the board reports its own facts here
 * (capture, archive, network, update, sleep); a task turns them into the state and writes its LED (board.h). The
 * decision to sleep is the same machine's (tst_step), run by the sleep task (sleep_mode.c). */
#pragma once

#include <stdbool.h>

#include "tripnet.h"
#include "tripstate.h"

/* To call once, once the mode is chosen: bridge = slcan bridge, otherwise standalone recorder. */
void machine_start(bool bridge);
/* Recorder: capture in progress. */
void machine_capturing(bool capturing);
/* Recorder: archive unavailable (neither microSD nor internal flash), nothing is recorded. */
void machine_fault(bool fault);
/* Network task: where the data stands. */
void machine_net(tn_led_t state);
/* Network task: the last connection to the NAS failed (network, tunnel or NAS); cleared by one that did not. */
void machine_send_failed(bool failed);
/* Firmware update: an image is being downloaded or installed. */
void machine_updating(bool updating);
/* Sleep task: this boot is a scheduled wake-up and the bus has not talked since (tst_scheduled). */
void machine_scheduled(bool scheduled);
/* Sleep task: entering sleep. */
void machine_asleep(void);
/* The state now. */
tst_state_t machine_state(void);
/* Before sleep: LED off, task stopped. Returns when done, 1 s at most. */
void machine_park(void);
