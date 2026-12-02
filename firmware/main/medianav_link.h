/*
 * The raw bus to the MediaNav key over ESP-NOW (buslink.h): every frame the recorder receives, unfiltered, in packets
 * sent to the key alone, encrypted. Only with the NAS settings' `medianav` line (tripconf.h); without it, nothing is
 * sent and the key is never present.
 *
 * The recorder task feeds the frames (medianav_link_frame, medianav_link_tick) and never waits for the radio: a packet
 * the radio has not taken yet is replaced by the next one, its frames counted as dropped. A task of its own sends, one
 * packet at a time, each awaited through ESP-NOW's send callback.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "tripcore.h"

/* After esp_wifi_start, from the network task. */
void medianav_link_start(void);
/* Recorder task. Ignored until medianav_link_start has run, or without a key in the settings. */
void medianav_link_frame(const tc_frame_t *f, uint64_t now_ms);
void medianav_link_tick(uint64_t now_ms);
/* The key acknowledged a packet less than BL_PRESENT_MS ago: the network task does not scan. */
bool medianav_link_present(void);
/* `,"medianav":{"present","sent","failed","dropped"}` for the board status (buslink.h's counters), empty while the
 * link is not running. Returns the length. */
size_t medianav_link_status_json(char *out, size_t size);
