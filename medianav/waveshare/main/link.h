/*
 * The raw bus from the WiCAN over ESP-NOW (firmware/components/buslink): the key listens for the WiCAN alone, paired
 * and encrypted with the secret key.sh builds in, looks for its channel, and counts what it receives and loses. The
 * frames are not decoded yet.
 *
 * ESP-NOW's receive callback (Wi-Fi task, core 1) only copies each packet into a queue; a task of its own, on core 1
 * too, reads it and keeps the counters. The TinyUSB task (core 0) takes a copy of them for the probe.
 */
#ifndef LINK_H
#define LINK_H

#include "probe.h"

/* Once, after NVS is ready. Without memory or Wi-Fi, the key goes on without the link and says so in its log. */
void link_start(void);

/* The counters as they stand (TinyUSB task). */
void link_snapshot(probe_link *out);

/* The board just saved to flash (TinyUSB task): a loss across it is counted apart. */
void link_saved(void);

#endif
