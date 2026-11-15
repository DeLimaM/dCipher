/* Status LED: a task shows what the board is doing, in both modes. Colours and patterns: tn_led_rgb
 * (tripnet.h), in plain C also built on the host. Here, only the current state and writing to the LED (board.h). */
#pragma once

#include <stdbool.h>

#include "tripnet.h"

/* To call once, once the mode is chosen: bridge = slcan bridge, otherwise standalone recorder. */
void status_led_start(bool bridge);
/* Recorder: capture in progress. */
void status_led_capturing(bool capturing);
/* Recorder: archive unavailable (neither microSD nor internal flash), nothing is recorded. */
void status_led_fault(bool fault);
/* Recorder: where the data stands (network task). */
void status_led_net(tn_led_t state);
/* Before sleep: LED off, task stopped. Returns when done, 1 s at most. */
void status_led_park(void);
