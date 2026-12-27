/*
 * The MediaNav's USB key served by the WiCAN itself (components/key), on the native USB, and the slcan bridge asked for
 * on it (tripusb.h).
 *
 * The recorder task hands it every frame it receives, unfiltered (medianav_key_frame, medianav_key_tick), in packets
 * of the buslink format put straight into the key's queue: it never waits for the key, a packet the queue cannot take
 * is lost for the key alone, counted.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "tripcore.h"
#include "tripcpu.h"

/* Once at boot, key mode, NVS initialised: the key, its decoding and its USB (the USB-Serial-JTAG's pulls released
 * once the OTG controller holds the PHY: board_usb_key). False without the key (no memory, no USB): the recorder runs
 * without it. */
bool medianav_key_start(void);
/* Recorder task. Ignored without the key. */
void medianav_key_frame(const tc_frame_t *f, uint64_t now_ms);
void medianav_key_tick(uint64_t now_ms);
/* The next thing the head unit did with the key, as an event of the capture: its type, its content (TC_EVENT_MAX bytes)
 * and its length. False when there is none. Recorder task, never waits. */
bool medianav_key_event(uint16_t *type, uint8_t *payload, uint8_t *len);
/* A reading of both cores, once a second (esp_timer task): their load, shown by the dashboard. */
void medianav_key_cpu(const tcpu_reading_t r[TCPU_CORES]);
/* A host uses the key (tu_key_in_use): no network, no sleep. */
bool medianav_key_in_use(void);
/* The laptop asked for the bridge, and its request was acknowledged: the recorder closes the capture and restarts. */
bool medianav_key_bridge_requested(void);
/* Before a light sleep: the key leaves the bus. */
void medianav_key_park(void);
/* `,"key":{…}` for the board status (sent only while no host uses the key): this boot's USB events, the reads of the
 * record, the decoding's counters and the PSRAM left (the key takes about 2.6 MB of it); empty without the key.
 * Returns the length. */
size_t medianav_key_status_json(char *out, size_t size);
