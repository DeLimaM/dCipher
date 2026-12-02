/* WiCAN Pro sleep (sleep_mode.c): rule in tripsleep.h, after wican-fw v4.52p. */
#pragma once

#include <stdbool.h>
#include <stddef.h>

/* Before sleep, the current mode tidies up (recorder: capture written to the archive, CAN closed, Wi-Fi off;
 * bridge: tasks stopped, CAN closed). Called once, from the sleep task. */
typedef void (*sleep_prepare_t)(void);

/* Voltage monitoring and sleep. */
void sleep_mode_start(sleep_prepare_t prepare);
/* XS: sleep requested right away, computer plugged in or not (tests). No effect with the engine running. */
void sleep_mode_force(void);
/* Session with the NAS still busy (archive sectors to send, image to install: tn_hold_sleep), over a link that holds:
 * sleep delayed while true, within the limit of ts_hold (tripsleep.h). Set by the network task. */
void sleep_mode_hold(bool hold);
/* XV: "XV <mV> <state>" then the report of the previous sleep, kept in RTC memory across the restart. */
size_t sleep_mode_report(char *out, size_t size);
/* This boot is a wake-up from sleep (voltage back up): true both before and after sleep_mode_start. */
bool sleep_mode_woke(void);
