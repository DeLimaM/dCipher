/*
 * Network decisions of the standalone recorder, in plain C (also built on the host): which Wi-Fi to join, when to
 * scan, what to show on the LED, reading the time given by the NAS.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define TN_MAX_NETWORKS 4u
#define TN_SSID_SIZE 33u
#define TN_SCAN_INTERVAL_MS 30000u
#define TN_SCAN_FAST_MS 5000u    /* capture starting: the phone hotspot is only visible briefly */
#define TN_SCAN_TRIP_MS 15000u   /* afterwards, for a hotspot started on the way */
#define TN_FAST_WINDOW_MS 180000u
#define TN_LIVE_PERIOD_MS 1000u
/* A session over a known network failed (Wi-Fi, tunnel or NAS): known networks are set aside for this long, so that
 * the phone hotspot can take over instead of the same network being joined again at every scan. */
#define TN_KNOWN_RETRY_MS 600000u
#define TN_MIN_TIME_MS 1577836800000ull /* 2020: below that, the time received makes no sense */

typedef struct {
    char ssid[TN_SSID_SIZE];
    int rssi;
} tn_ap_t;

/* Index of the known network with the best signal, -1 if none is visible. */
int tn_pick_network(const char *const *known, size_t known_count, const tn_ap_t *aps, size_t ap_count);

typedef struct {
    uint32_t unsent; /* archive sectors not yet confirmed by the NAS (also 0 if it refused them recently) */
    bool capturing;
    bool time_known;
    bool status_due;
    bool configured;
    bool hotspot_ready;          /* phone hotspot and Tailscale configured */
    bool known_set_aside;        /* a session over a known network failed less than TN_KNOWN_RETRY_MS ago */
    uint32_t capture_elapsed_ms; /* since the start of the open capture */
    bool key_present;            /* the MediaNav key acknowledges the raw bus (buslink.h): the radio is its own */
} tn_inputs_t;

typedef struct {
    bool scanned;
    uint64_t last_scan_ms;
} tn_t;

void tn_init(tn_t *n);
/* Is there a reason to connect: capture in progress, sectors to send, status to report, time to get? */
bool tn_wants_connection(const tn_inputs_t *in);
/* Never while the MediaNav key is present: a scan leaves the channel for seconds and the dashboard goes stale. Once
 * the key is off (ignition off), the usual delays apply. */
bool tn_scan_due(const tn_t *n, const tn_inputs_t *in, uint64_t now_ms);
/* Delay between two scans: short at the start of a capture if the phone hotspot is configured. */
uint32_t tn_scan_interval(const tn_inputs_t *in);
/* Connected to the phone hotspot: is it time to look for a known network to replace it? Never while known networks
 * are set aside, nor while the MediaNav key is present. */
bool tn_known_recheck_due(uint64_t last_scan_ms, uint64_t now_ms, bool known_set_aside, bool key_present);
void tn_scan_done(tn_t *n, uint64_t now_ms);
/* Sleep held back while a session with the NAS lasts (ts_hold, tripsleep.h): archive sectors left to send, over any
 * link, the phone hotspot included; a firmware image waiting to be installed, over a known Wi-Fi only (the hotspot is
 * metered and the image is not downloaded there). */
bool tn_hold_sleep(bool via_hotspot, bool image_waiting, uint32_t unsent);
/* A capture just closed: scan right away, the ignition can be turned off any moment. */
void tn_scan_request(tn_t *n);

bool tn_ap_visible(const char *ssid, const tn_ap_t *aps, size_t ap_count);

typedef enum { TN_LINK_NONE, TN_LINK_KNOWN, TN_LINK_HOTSPOT } tn_link_t;
/* A known network comes before the phone hotspot, unless known networks are set aside after a failed session. Both
 * send the same thing, through the same tunnel: the whole-bus archive, from the oldest sector to the newest. */
tn_link_t tn_choose_link(const tn_inputs_t *in, bool hotspot_seen, int best_known);

bool tn_parse_now_ms(const char *json, uint64_t *out);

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
    TN_LED_SYNCED,  /* nothing waiting (or streaming during a capture); also without network settings */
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
    bool enabled;
    bool armed;
    bool present;
    bool absent;
    uint64_t since_ms;
} tn_host_t;

/* enabled: false in bench mode (it forces the recorder even when plugged in). armed: false after a restart for a
 * computer the bridge did not find (TN_HOST_REARM_MS). */
void tn_host_init(tn_host_t *h, bool enabled, bool armed);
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
