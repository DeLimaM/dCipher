/*
 * The raw bus received by the key and decoded (firmware/components/buslink, livecore): packets of the buslink format,
 * handed over by a transport (key_bus_deliver), are checked by the receiver (lost and stale packets, a new boot of the
 * sender) and their frames decoded with the decoding table built in (live_table.h) into records of the values file
 * (keylive.h).
 *
 * key_bus_deliver only copies each packet into a queue and never waits: a full queue drops the packet, counted. A task
 * of its own (core 1) reads the queue, decodes the frames, keeps the counters and writes a record every
 * KEYLIVE_PERIOD_MS when frames came. At its start it runs the decoding's self-test. The TinyUSB task takes a copy of
 * the last record when the unit reads values.txt, and of the counters for the probe.
 *
 * The transport's hooks run in that task: a radio follows its channel there (turn, heard) and adds its own counters
 * to the probe's (counters). A transport in the same chip needs none.
 */
#ifndef KEY_BUS_H
#define KEY_BUS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "probe.h"
#include "record.h"

typedef struct {
    /* Each turn of the task, before it waits for a packet. True: the transport lost the sender, the receiver starts
     * again from the next packet. */
    bool (*turn)(uint32_t now_ms);
    /* A packet accepted, sent on `channel` (its header's when valid, else the one it was heard on). */
    void (*heard)(uint8_t channel, uint32_t at_ms);
    /* The transport's own fields of the counters: channel, search, MAC, refused channel changes. */
    void (*counters)(probe_link *out);
} key_bus_transport;

/* Once, before the USB: the decoding table and the first record, so that values.txt is readable from the start.
 * False without memory or with a refused table: no values, and no bus. */
bool key_bus_values_start(void);

/* Once, after key_bus_values_start: the queue, so that key_bus_deliver may be called. False without memory or without
 * values: packets are then ignored. */
bool key_bus_open(void);

/* Once, after key_bus_open: the task, with the transport's hooks (copied; NULL members, or NULL: none). psram_stack:
 * its stack in PSRAM, which the task allows since it never writes to flash. */
void key_bus_run(const key_bus_transport *transport, bool psram_stack);

/* A packet of the raw bus, as sent; `channel`: where it was heard (0 for a transport without channels). Always from
 * the same task or callback (one static buffer); never waits. */
void key_bus_deliver(const uint8_t *data, size_t len, uint8_t channel);

/* The last record written into `out` (RECORD_SIZE bytes) and its number; 0 when there is none (no memory or no
 * table: `out` untouched). The first one is written by key_bus_values_start. */
uint32_t key_bus_record(uint8_t out[RECORD_SIZE]);

/* Where the values come from, the decoding's counters and the self-test's results. */
void key_bus_values(probe_values *out);

/* The counters as they stand (TinyUSB task). */
void key_bus_snapshot(probe_link *out);

/* The board just saved to flash (TinyUSB task): a loss across it is counted apart. */
void key_bus_saved(void);

#endif
