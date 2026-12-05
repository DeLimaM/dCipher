/*
 * Network decisions of the standalone recorder, in plain C (also built on the host): which Wi-Fi to join, when to
 * scan, what to show on the LED, reading the time given by the NAS.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define TN_MAX_NETWORKS 4u /* known networks from the settings */
/* Networks the board joins, in one list: the known networks, then the phone hotspot (tcfg_link_list). Apart from its
 * name, the hotspot is a network like the others. */
#define TN_MAX_LINKS (TN_MAX_NETWORKS + 1u)
#define TN_SSID_SIZE 33u
#define TN_SCAN_INTERVAL_MS 30000u
/* A session over a network failed (Wi-Fi, tunnel or NAS): that network alone is set aside for this long, so that
 * another one can take over instead of the same one being joined again at every scan. Shorter than the delay before
 * sleep once the bus is silent (TS_SLEEP_DELAY_MS, tripsleep.h), so that a second attempt fits in the same stop. */
#define TN_RETRY_MS 120000u
#define TN_MIN_TIME_MS 1577836800000ull /* 2020: below that, the time received makes no sense */

typedef struct {
    char ssid[TN_SSID_SIZE];
    int rssi;
} tn_ap_t;

/* Index of the network with the best signal, -1 if none is visible. `aside[k]`: network k is set aside (TN_RETRY_MS);
 * NULL if none is. */
int tn_pick_network(const char *const *known, size_t known_count, const tn_ap_t *aps, size_t ap_count,
                    const bool *aside);
/* A phone may only answer a probe request that names it: the network to probe by name after a scan that found none,
 * -1 if every network was seen, is set aside or has no name. One per scan, in turn (`cursor`, starting at 0). */
int tn_probe_next(const char *const *known, size_t known_count, const tn_ap_t *aps, size_t ap_count,
                  const bool *aside, size_t *cursor);

typedef struct {
    uint32_t unsent; /* archive sectors not yet confirmed by the NAS (also 0 if it refused them recently) */
    bool capturing;
    bool time_known;
    bool status_due;
    bool configured;
    bool key_present; /* the MediaNav key acknowledges the raw bus (buslink.h): the radio is its own */
} tn_inputs_t;

typedef struct {
    bool scanned;
    uint64_t last_scan_ms;
} tn_t;

void tn_init(tn_t *n);
/* Is there a reason to connect: sectors to send, status to report, time to get? A capture is not one. */
bool tn_wants_connection(const tn_inputs_t *in);
/* Is the network allowed at all? Never during a capture: the upload drains the internal RAM and must not overlap
 * the MediaNav dashboard; never while the MediaNav key is present either (a scan leaves the radio's channel for
 * seconds). A link open when a capture starts is closed once the step in progress ends (association, tunnel setup,
 * one request). */
bool tn_net_allowed(const tn_inputs_t *in);
/* A reason to connect, the network allowed, and TN_SCAN_INTERVAL_MS since the last scan (or a scan requested). */
bool tn_scan_due(const tn_t *n, const tn_inputs_t *in, uint64_t now_ms);
/* Whether the boot status is still to be sent after a session: until one has reached the NAS, whatever its answer
 * (a NAS that refuses it would otherwise be joined again every scan). A session cut by a capture may have sent none. */
bool tn_status_still_due(bool due, bool status_posted);
/* Restart asked by the NAS (new settings or a new image): never during a capture, which it would cut; not when the
 * board is going to sleep either, the wake-up restarts it anyway. */
bool tn_restart_now(bool requested, bool parking, bool capturing);
void tn_scan_done(tn_t *n, uint64_t now_ms);
/* Sleep held back while a session with the NAS lasts (ts_hold, tripsleep.h): archive sectors left to send, or a
 * firmware image waiting to be installed. */
bool tn_hold_sleep(bool image_waiting, uint32_t unsent);
/* A capture just closed: scan right away, the ignition can be turned off any moment. */
void tn_scan_request(tn_t *n);

bool tn_ap_visible(const char *ssid, const tn_ap_t *aps, size_t ap_count);

bool tn_parse_now_ms(const char *json, uint64_t *out);

/* Tailscale relay (DERP region) of the board. MicroLink holds a single relay and sends everything through it: it must
 * be the NAS's, which the NAS picks and may change. 18 (Paris) until the NAS's is known. */
#define TN_RELAY_DEFAULT 18u
/* After a tunnel attempt on region `used`: the region to keep from now on, the NAS's (`nas`, 0 if unknown) when it
 * differs; 0 if there is nothing to change. */
uint16_t tn_relay_follow(uint16_t used, uint16_t nas);

#define TN_CRASH_REASON_SIZE 96u
#define TN_CRASH_DEPTH 8u
/* Crash kept across the restart (reset_info.c): cause given by ESP-IDF, call stack addresses. */
typedef struct {
    char reason[TN_CRASH_REASON_SIZE];
    uint32_t pcs[TN_CRASH_DEPTH];
    uint8_t depth;
} tn_crash_t;

/* Why the previous boot restarted on purpose, kept in RTC memory (reset_info.c). */
typedef enum {
    TN_MARK_NONE,
    TN_MARK_SETTINGS,  /* restart that applies the NAS settings */
    TN_MARK_HOST_LEFT, /* bridge left by the computer (tn_host_gone_due) */
    TN_MARK_UPDATE,    /* restart on a firmware image received over the air (ota.c) */
} tn_mark_t;

/* What ended the previous sleep, if this boot is a wake-up (sleep_mode.c). */
typedef enum {
    TN_WAKE_NONE,
    TN_WAKE_VOLTAGE, /* battery voltage back up: the fallback */
    TN_WAKE_BUS,     /* activity on the CAN bus, flagged by the transceiver */
} tn_wake_t;

/* Short name of an esp_reset_reason() reason (index in esp_reset_reason_t); "sleep" for the wake-up from sleep on the
 * voltage, "sleep_bus" on bus activity, "settings" and "host_left" for the marked restarts, all going through
 * esp_restart(). */
const char *tn_reset_name(int reason, tn_wake_t wake, tn_mark_t mark);
/* JSON status fields about the current boot: `,"reset":"<name>"`, then `,"crash":{…}` if a crash caused it
 * (`crash` not null). Quotes and control characters in the cause are replaced. 0 if `size` is not enough. */
size_t tn_reset_json(char *out, size_t size, const char *reset, const tn_crash_t *crash);

typedef enum { TN_ACK_ERROR, TN_ACK_OK, TN_ACK_REFUSED } tn_ack_t;
/* Acknowledgement of an archive chunk (PUT /api/archive): status 200, the same hash, and the NAS has everything up to
 * `upto`. */
bool tn_parse_archive_ack(int http_status, const char *json, const char *sha256, uint32_t upto);

/* Where the recorder's data stands, as seen from the network task. */
typedef enum {
    TN_LED_SYNCED,  /* nothing waiting; also without network settings */
    TN_LED_WAITING, /* sectors are waiting for the NAS, no connection */
    TN_LED_SENDING, /* connected, sending the backlog */
} tn_led_t;

/* Status LED, at a glance. The colour says where the data stands, the rhythm what the board is doing.
 * Colour (RGB LED, WiCAN Pro):
 *   blue      slcan bridge (computer plugged in), always solid
 *   green     everything is on the NAS
 *   magenta   data is waiting for the NAS
 *   red       archive unavailable (neither microSD nor internal flash): nothing is recorded; always solid
 * Rhythm: solid = capture in progress; flash every 2 s = awake without capture; fast blink (5 Hz) = sending the
 * backlog. Off: sleep, or boot. On a single-colour LED (rgb = false): the rhythm only, never in bridge
 * mode. */
typedef struct {
    uint8_t r, g, b;
} tn_rgb_t;

typedef struct {
    bool bridge;    /* slcan bridge; otherwise standalone recorder */
    bool capturing; /* recorder: capture in progress */
    bool fault;     /* recorder: archive unavailable */
    tn_led_t net;   /* recorder: where the data stands */
} tn_status_t;

/* Colour to show now; now_ms paces the flash and the blinking. */
tn_rgb_t tn_led_rgb(const tn_status_t *s, uint32_t now_ms, bool rgb);

/* Computer plugged in during standalone recording (USB SOF packets): present without interruption for
 * TN_HOST_CONFIRM_MS, the board restarts to hand it the slcan bridge. The WiCAN, powered by the OBD port alone, almost
 * always boots before the computer is plugged in. A USB charger sends no SOF: no effect. */
#define TN_HOST_CONFIRM_MS 1000u
/* After a restart for a computer the bridge did not find: the computer must first be absent for as long (unplugged)
 * before a new plug-in counts, so as never to restart in a loop. */
#define TN_HOST_REARM_MS 5000u

typedef struct {
    bool armed;
    bool present;
    bool absent;
    uint64_t since_ms;
} tn_host_t;

/* armed: false after a restart for a computer the bridge did not find (TN_HOST_REARM_MS). */
void tn_host_init(tn_host_t *h, bool armed);
bool tn_host_switch_due(tn_host_t *h, bool connected, uint64_t now_ms);

/* slcan bridge: computer absent (no USB SOF) without interruption for TN_HOST_GONE_MS, the board closes CAN and
 * restarts; app_main then finds no computer and picks the recorder. Covers an unplugged cable, and also a host that
 * stops its SOFs (sleep, USB autosuspend): the recorder switches back to the bridge once they return
 * (tn_host_switch_due, armed after this restart). */
#define TN_HOST_GONE_MS 3000u

typedef struct {
    bool absent;
    uint64_t since_ms;
} tn_gone_t;

void tn_gone_init(tn_gone_t *g);
bool tn_host_gone_due(tn_gone_t *g, bool connected, uint64_t now_ms);

/* Network name as a JSON string, quotes included, for the status (`ssid`): `"` and `\\` escaped, control bytes and
 * bytes that are not valid UTF-8 written as \u00XX (the NAS refuses a body that is not UTF-8), valid UTF-8 kept as is.
 * TN_SSID_JSON_SIZE is enough for any name of TN_SSID_SIZE. 0 if `size` is not enough (`out` empty). */
#define TN_SSID_JSON_SIZE (2u + 6u * (TN_SSID_SIZE - 1u) + 1u)
size_t tn_ssid_json(char *out, size_t size, const char *ssid);
