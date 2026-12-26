/*
 * The raw bus received by the key and decoded (firmware/components/buslink, livecore): packets of the buslink format,
 * handed over by the board's recorder (key_bus_deliver), are counted by the receiver (lost packets and frames) and
 * their frames decoded with the decoding table built in (live_table.h) into records of the values file
 * (keylive.h).
 *
 * key_bus_deliver only copies each packet into a queue and never waits: a full queue drops the packet, counted. A task
 * of its own (core 1) reads the queue, decodes the frames, keeps the counters and writes a record every
 * KEYLIVE_PERIOD_MS when frames came. At its start it runs the decoding's self-test. The TinyUSB task takes a copy of
 * the last record when the unit reads values.txt, and of the counters for the probe.
 */
#ifndef KEY_BUS_H
#define KEY_BUS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "probe.h"
#include "record.h"

/* Once, before the USB: the decoding table and the first record, so that values.txt is readable from the start.
 * `firmware`: the board's version, kept, not copied. False without memory or with a refused table: no values, and no
 * bus. */
bool key_bus_values_start(const char *firmware);

/* Once, after key_bus_values_start: the queue, so that key_bus_deliver may be called. False without memory or without
 * values: packets are then ignored. */
bool key_bus_open(void);

/* Once, after key_bus_open: the task, its stack in PSRAM (it never writes to flash). */
void key_bus_run(void);

/* A packet of the raw bus, as the recorder hands it over. Always from the same task (one static buffer); never
 * waits. */
void key_bus_deliver(const uint8_t *data, size_t len);

/* Load of a core in percent, about once a second; the internal RAM's low is read on the way. Any task. */
void key_bus_cpu(unsigned core, uint8_t percent);

/* The last record written into `out` (RECORD_SIZE bytes) and its number; 0 when there is none (no memory or no
 * table: `out` untouched). The first one is written by key_bus_values_start. */
uint32_t key_bus_record(uint8_t out[RECORD_SIZE]);

/* Where the values come from, the decoding's counters and the self-test's results. */
void key_bus_values(probe_values *out);

/* The counters as they stand (TinyUSB task). */
void key_bus_snapshot(probe_link *out);

#endif
