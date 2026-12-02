/*
 * The raw bus from the WiCAN over ESP-NOW (firmware/components/buslink): the key listens for the WiCAN alone, paired
 * and encrypted with the secret key.sh builds in, looks for its channel, and counts what it receives and loses. The
 * frames are decoded with the decoding table built in (live_table.h) into records of the values file (keylive.h).
 *
 * ESP-NOW's receive callback (Wi-Fi task, core 1) only copies each packet into a queue; a task of its own, on core 1
 * too, reads it, decodes its frames, keeps the counters and writes a record every KEYLIVE_PERIOD_MS when frames came.
 * At its start it runs the decoding's self-test. The TinyUSB task (core 0) takes a copy of the last record when the
 * unit reads values.txt, and of the counters for the probe.
 */
#ifndef LINK_H
#define LINK_H

#include <stdbool.h>
#include <stdint.h>

#include "probe.h"
#include "record.h"

/* Once, before the USB: the decoding table and the first record, so that values.txt is readable from the start.
 * False without memory or with a refused table: no values, and no link. */
bool link_values_start(void);

/* Once, after NVS is ready and link_values_start. Without memory or Wi-Fi, the key goes on without the link and says so in its log. */
void link_start(void);

/* The last record written into `out` (RECORD_SIZE bytes) and its number; 0 when there is none (no memory or no
 * table: `out` untouched). The first one is written by link_start, before the radio starts. */
uint32_t link_record(uint8_t out[RECORD_SIZE]);

/* Where the values come from, the decoding's counters and the self-test's results. */
void link_values(probe_values *out);

/* The counters as they stand (TinyUSB task). */
void link_snapshot(probe_link *out);

/* The board just saved to flash (TinyUSB task): a loss across it is counted apart. */
void link_saved(void);

#endif
