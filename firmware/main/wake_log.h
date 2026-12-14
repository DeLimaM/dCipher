/* Log of the board's wake-ups, kept in RTC memory until the NAS stores it (tripwake.h). */
#pragma once

#include <stddef.h>
#include <stdint.h>

#include "tripsleep.h"
#include "tripwake.h"

/* A recorder boot starts: its record, with the reason for the boot and the sleep it comes out of. Not called in the
 * bridge: that boot leaves no record, and the others below do nothing. */
void wake_log_open(uint32_t boot, const char *reset);
/* Network task: a pass ended with `net`. */
void wake_log_net(tw_net_t net);
/* Network task: captures so far and uptime, on each status. */
void wake_log_awake(uint32_t captures, uint64_t uptime_ms);
/* Sleep task: the board goes to sleep now, for `why`. */
void wake_log_slept(ts_why_t why, uint64_t uptime_ms);
/* For the status: tw_json. */
size_t wake_log_json(char *out, size_t size);
/* The NAS answered a status with `reply`: its `wakes_ack`, if any, releases the records it stored. */
void wake_log_ack(const char *reply);
