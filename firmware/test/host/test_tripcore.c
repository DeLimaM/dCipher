/* Host tests of the standalone recorder: encoding, captures, poll list, polling, network, LED. */
#include "poll_table.h"
#include "slcan.h"
#include "tripcore.h"
#include "tripnet.h"
#include "tripsleep.h"
#include "tripstate.h"
#include "tripusb.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failures;
static int checks;

#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        checks++;                                                                                                      \
        if (!(cond)) {                                                                                                 \
            failures++;                                                                                                \
            fprintf(stderr, "%s:%d: failed: %s\n", __FILE__, __LINE__, #cond);                                         \
        }                                                                                                              \
    } while (0)

static void test_encoding(void)
{
    uint8_t out[64];
    CHECK(tc_encode_header(out, TC_MODE_POLL, 0x01020304u, 7, 0x1122334455ull, "fw-very-long-name-cut") == 40);
    CHECK(memcmp(out, "ETRP", 4) == 0 && out[4] == 1 && out[5] == 1 && out[8] == 4 && out[12] == 7);
    CHECK(out[16] == 0x55 && out[20] == 0x11 && memcmp(out + 24, "fw-very-long-nam", 16) == 0);
    tc_frame_t f = {.id = 0x186, .dlc = 2, .data = {0x32, 0x00}};
    CHECK(tc_encode_frame(out, 300, &f) == 6); /* 300 ms: two varint bytes */
    CHECK(out[0] == 0xAC && out[1] == 0x02 && out[2] == 0x86 && out[3] == 0x11 && out[4] == 0x32);
    f.dlc = 12; /* truncated to 8 */
    CHECK(tc_encode_frame(out, 0, &f) == 11);
    uint8_t payload[40] = {9};
    CHECK(tc_encode_event(out, 1, TC_EV_BUS_OFF, payload, 1) == 5 && out[1] == 0x02 && out[2] == 0x80 && out[4] == 9);
    CHECK(tc_encode_event(out, 1, TC_EV_RX_OVERRUN, payload, 40) == 4 + 32);
}

static tc_frame_t rpm_frame(unsigned rpm)
{
    unsigned raw = rpm * 8;
    return (tc_frame_t){.id = 0x186, .dlc = 8, .data = {(uint8_t)(raw >> 8), (uint8_t)raw}};
}

static void test_captures(void)
{
    tc_capture_t t;
    tc_capture_init(&t);
    tc_frame_t idle = rpm_frame(0), run = rpm_frame(800), noise = {.id = 0x354, .dlc = 2}, short186 = {.id = 0x186};
    CHECK(tc_capture_tick(&t, 1000) == TC_CAPTURE_NONE && !t.capturing);
    /* The capture starts at the first frame, whatever it is: the engine plays no part. */
    CHECK(tc_capture_frame(&t, &noise, 1000) == TC_CAPTURE_STARTED && t.capturing && !t.running);
    CHECK(tc_capture_frame(&t, &short186, 1500) == TC_CAPTURE_NONE && !t.running);
    CHECK(!tc_capture_take_engine_restart(&t));
    CHECK(tc_capture_frame(&t, &idle, 2000) == TC_CAPTURE_NONE && !tc_capture_take_engine_restart(&t));
    tc_frame_t below = rpm_frame(299), at = rpm_frame(300);
    CHECK(tc_capture_frame(&t, &below, 2500) == TC_CAPTURE_NONE && !t.running); /* factory threshold: 300 rpm */
    CHECK(tc_capture_frame(&t, &at, 2600) == TC_CAPTURE_NONE && t.running);
    CHECK(tc_capture_take_engine_restart(&t) && !tc_capture_take_engine_restart(&t));
    CHECK(tc_capture_frame(&t, &run, 3000) == TC_CAPTURE_NONE && t.running && !tc_capture_take_engine_restart(&t));
    /* Engine off for a long time: the capture continues, it is up to the NAS to see a finished trip. */
    for (uint64_t ms = 3000; ms < 603000; ms += 1000) {
        tc_capture_frame(&t, &idle, ms);
        CHECK(tc_capture_tick(&t, ms) == TC_CAPTURE_NONE);
    }
    CHECK(t.capturing && !t.running);
    /* Restarted after a long stop: polling starts again. Start/stop: nothing. */
    tc_capture_frame(&t, &run, 603000);
    CHECK(tc_capture_take_engine_restart(&t));
    tc_capture_frame(&t, &idle, 604000);
    tc_capture_frame(&t, &run, 660000);
    CHECK(!tc_capture_take_engine_restart(&t));
    /* Silent bus: the capture closes. */
    CHECK(tc_capture_tick(&t, 669999) == TC_CAPTURE_NONE);
    CHECK(tc_capture_tick(&t, 670000) == TC_CAPTURE_ENDED && !t.capturing && !t.running);
    CHECK(tc_capture_tick(&t, 680000) == TC_CAPTURE_NONE);
    CHECK(tc_capture_frame(&t, &noise, 700000) == TC_CAPTURE_STARTED);
}

static void test_engine_gate(void)
{
    tc_capture_t t;
    tc_capture_init(&t);
    /* Condition supplied by the NAS: one byte at position 6 of 0x123, at least 10. */
    tc_engine_t e = {.can_id = 0x123, .first_byte = 6, .bytes = 1, .min_raw = 10};
    tc_capture_set_engine(&t, &e);
    tc_frame_t rpm = rpm_frame(800), low = {.id = 0x123, .dlc = 7, .data = {[6] = 9}};
    tc_frame_t high = {.id = 0x123, .dlc = 7, .data = {[6] = 10}}, cut = {.id = 0x123, .dlc = 6, .data = {[5] = 99}};
    tc_capture_frame(&t, &rpm, 0);
    CHECK(!t.running); /* 0x186 no longer counts */
    tc_capture_frame(&t, &low, 10);
    CHECK(!t.running);
    tc_capture_frame(&t, &cut, 20); /* frame too short for byte 6: ignored */
    CHECK(!t.running);
    tc_capture_frame(&t, &high, 30);
    CHECK(t.running && tc_capture_take_engine_restart(&t));
    /* Four bytes, big-endian. */
    e = (tc_engine_t){.can_id = 0x200, .first_byte = 4, .bytes = 4, .min_raw = 0x01020304u};
    tc_capture_set_engine(&t, &e);
    tc_frame_t under = {.id = 0x200, .dlc = 8, .data = {[4] = 1, 2, 3, 3}};
    tc_frame_t over = {.id = 0x200, .dlc = 8, .data = {[4] = 1, 2, 3, 4}};
    tc_capture_frame(&t, &under, 40);
    CHECK(!t.running);
    tc_capture_frame(&t, &over, 50);
    CHECK(t.running);
}
static void test_time_anchor(void)
{
    uint8_t out[TC_RECORD_MAX];
    /* Same reading as tripformat.py: 8 little-endian bytes after delay, event word and length. */
    CHECK(tc_encode_time_anchor(out, 1, 0x0102030405060708ull) == 12);
    CHECK(out[0] == 1 && out[1] == 5 && out[2] == 0x80 && out[3] == 8);
    CHECK(out[4] == 0x08 && out[11] == 0x01);
}

static void test_pick_network(void)
{
    const char *known[] = {"maison", "", "secours"};
    tn_ap_t aps[] = {{"voisin", -30}, {"secours", -70}, {"maison", -60}, {"maison", -50}, {"", -20}};
    CHECK(tn_pick_network(known, 3, aps, 5, NULL) == 0); /* best signal among the known networks */
    CHECK(tn_pick_network(known, 3, aps, 2, NULL) == 2);
    CHECK(tn_pick_network(known, 3, aps, 1, NULL) == -1);
    CHECK(tn_pick_network(known, 3, aps, 0, NULL) == -1);
    tn_ap_t reverse[] = {{"secours", -40}, {"maison", -80}};
    CHECK(tn_pick_network(known, 3, reverse, 2, NULL) == 2);
    const char *none[] = {""};
    tn_ap_t hidden[] = {{"", -20}};
    CHECK(tn_pick_network(none, 1, hidden, 1, NULL) == -1); /* hidden network: never mistaken for an empty slot */

    /* The phone hotspot is one more network of the list: the best signal wins, whichever it is. */
    const char *links[] = {"maison", "iPhone"};
    tn_ap_t home[] = {{"maison", -70}, {"iPhone", -40}};
    CHECK(tn_pick_network(links, 2, home, 2, NULL) == 1);
    home[0].rssi = -30;
    CHECK(tn_pick_network(links, 2, home, 2, NULL) == 0);
    /* A network set aside after a failed session is skipped, the others stay usable. */
    bool aside[] = {true, false};
    CHECK(tn_pick_network(links, 2, home, 2, aside) == 1);
    aside[1] = true;
    CHECK(tn_pick_network(links, 2, home, 2, aside) == -1);
    aside[0] = false;
    CHECK(tn_pick_network(links, 2, home, 2, aside) == 0);
}

static void test_probe_next(void)
{
    const char *links[] = {"maison", "", "iPhone", "bureau"};
    tn_ap_t none[] = {{"voisin", -30}};
    size_t cursor = 0;
    /* Nothing seen: each named network is probed in turn, the empty slot skipped. */
    CHECK(tn_probe_next(links, 4, none, 1, NULL, &cursor) == 0);
    CHECK(tn_probe_next(links, 4, none, 1, NULL, &cursor) == 2);
    CHECK(tn_probe_next(links, 4, none, 1, NULL, &cursor) == 3);
    CHECK(tn_probe_next(links, 4, none, 1, NULL, &cursor) == 0);
    /* A network seen by the plain scan is not probed again, nor one set aside. */
    tn_ap_t some[] = {{"bureau", -60}};
    bool aside[] = {true, false, false, false};
    cursor = 0;
    CHECK(tn_probe_next(links, 4, some, 1, aside, &cursor) == 2);
    CHECK(tn_probe_next(links, 4, some, 1, aside, &cursor) == 2);
    aside[2] = true;
    CHECK(tn_probe_next(links, 4, some, 1, aside, &cursor) == -1);
    CHECK(tn_probe_next(links, 0, some, 1, NULL, &cursor) == -1); /* empty list */
}

static void test_net_decisions(void)
{
    tn_t n;
    tn_init(&n);
    tn_inputs_t idle = {.configured = true, .time_known = true};
    CHECK(!tn_wants_connection(&idle) && !tn_scan_due(&n, &idle, 0));
    tn_inputs_t unsent = idle, status = idle, clock = idle, trip = idle, off = {.unsent = 2};
    unsent.unsent = 1;
    status.status_due = true;
    clock.time_known = false;
    trip.capturing = true;
    CHECK(tn_wants_connection(&unsent) && tn_wants_connection(&status) && tn_wants_connection(&clock));
    CHECK(!tn_wants_connection(&trip) && !tn_scan_due(&n, &trip, 0)); /* a capture alone is no reason to connect */
    CHECK(!tn_wants_connection(&off) && !tn_scan_due(&n, &off, 0));
    CHECK(tn_scan_due(&n, &unsent, 0));
    tn_scan_done(&n, 1000);
    CHECK(!tn_scan_due(&n, &unsent, 30999) && tn_scan_due(&n, &unsent, 31000));
    tn_scan_request(&n);
    CHECK(tn_scan_due(&n, &unsent, 1001));

    /* No network during a capture, whatever the reasons to connect and with or without the MediaNav key. */
    CHECK(tn_net_allowed(&idle) && tn_net_allowed(&unsent));
    tn_inputs_t busy = unsent;
    busy.capturing = true;
    busy.status_due = true;
    busy.time_known = false;
    CHECK(tn_wants_connection(&busy) && !tn_net_allowed(&busy));
    CHECK(!tn_scan_due(&n, &busy, 1001) && !tn_scan_due(&n, &busy, 1000000));
    busy.capturing = false; /* the capture closed: the requested scan goes ahead */
    CHECK(tn_net_allowed(&busy) && tn_scan_due(&n, &busy, 1001));

    /* The head unit uses the MediaNav key: no network either, even a scan requested at the end of a capture. */
    tn_inputs_t key = unsent;
    key.key_in_use = true;
    CHECK(tn_wants_connection(&key) && !tn_net_allowed(&key));
    CHECK(!tn_scan_due(&n, &key, 1001) && !tn_scan_due(&n, &key, 1000000));
    key.key_in_use = false; /* the head unit went off with the ignition: back to the usual scans */
    CHECK(tn_scan_due(&n, &key, 1001));

    /* Boot status: due until one reached the NAS, whatever its answer; a session cut by a capture keeps it due. */
    CHECK(tn_status_still_due(true, false) && !tn_status_still_due(true, true));
    CHECK(!tn_status_still_due(false, false) && !tn_status_still_due(false, true));

    /* Restart asked by the NAS: held during a capture and when going to sleep, done once neither holds. */
    CHECK(tn_restart_now(true, false, false));
    CHECK(!tn_restart_now(true, false, true) && !tn_restart_now(true, true, false) && !tn_restart_now(true, true, true));
    CHECK(!tn_restart_now(false, false, false) && !tn_restart_now(false, false, true));
}
static void test_parse_time(void)
{
    uint64_t v = 0;
    CHECK(tn_parse_now_ms("{\"ok\": true, \"now_ms\": 1794154104150}", &v) && v == 1794154104150ull);
    CHECK(tn_parse_now_ms("{\"now_ms\":1794154104150}", &v));
    CHECK(!tn_parse_now_ms("{\"ok\": true}", &v));
    CHECK(tn_parse_deflate("{\"now_ms\": 1794154104150, \"archive_deflate\": true}"));
    CHECK(tn_parse_deflate("{\"archive_deflate\":true}"));
    CHECK(!tn_parse_deflate("{\"archive_deflate\": false}"));
    CHECK(!tn_parse_deflate("{\"ok\": true, \"now_ms\": 1794154104150}")); /* a NAS that predates it */
    CHECK(!tn_parse_now_ms("{\"now_ms\": \"x\"}", &v));
    CHECK(!tn_parse_now_ms("{\"now_ms\": 12}", &v)); /* before 2020 */
    CHECK(!tn_parse_now_ms("{\"now_ms\": 99999999999999999999999}", &v)); /* exceeds 64 bits */
}

/* One reading of the sleep decision awake or asleep (tst_step), the hold as last set in s.sleep.hold. */
static ts_action_t step(tst_t *s, uint32_t mv, bool bus, bool host, uint64_t now_ms)
{
    tst_inputs_t in = {.battery_mv = mv, .bus = bus, .host = host, .hold = s->sleep.hold};
    return tst_step(s, &in, now_ms);
}

static void test_sleep_hold(void)
{
    CHECK(!tst_hold_session(false, 0)); /* nothing left: sleep as usual */
    CHECK(tst_hold_session(false, 1));  /* sectors left: held, whatever the network */
    CHECK(tst_hold_session(false, 4293));
    CHECK(tst_hold_session(true, 0)); /* image waiting: held too, phone hotspot included */
    CHECK(tst_hold_session(true, 1));
}

static void test_hold_between(void)
{
    CHECK(!tst_hold_between(0, true));  /* nothing left: sleep as usual */
    CHECK(tst_hold_between(1, true));   /* sectors left, a known network found during this stop */
    CHECK(!tst_hold_between(1, false)); /* none found: sleep as usual */
    CHECK(!tst_hold_between(0, false));
}

/* One stop simulated second by second, with the sleep and network decisions of the board (sleep_mode.c,
 * auto_net.c): bus silent from 0, 249 sectors left, one known network. Sessions follow `sessions` (the last one
 * repeats). `no_hold_between`: the hold released at the end of every session and never set between two. */
typedef struct {
    uint32_t seconds; /* length of the session */
    bool ok;          /* everything sent; otherwise failed, the network set aside */
} sim_session_t;

typedef struct {
    const sim_session_t *sessions;
    size_t count;
    uint64_t visible_until_ms; /* the network is visible before that */
    bool hotspot;              /* a scan only finds it when not set aside (probed by name) */
    bool no_hold_between;
    uint32_t scan_ms; /* length of a scan: the scans drift away from the retries */
} sim_stop_t;

typedef struct {
    uint64_t sleep_ms; /* UINT64_MAX: still awake after 20 min */
    uint32_t sessions;
    uint32_t unsent;
} sim_result_t;

static const sim_session_t *sim_next(const sim_stop_t *sim, uint32_t done)
{
    return &sim->sessions[done < sim->count ? done : sim->count - 1];
}

static sim_result_t sim_stop(const sim_stop_t *sim)
{
    tst_t s;
    tst_init(&s, false);
    tn_t n;
    tn_init(&n);
    uint64_t retry_at = 0, session_end = 0, busy_until = 0;
    bool reached = false, hold = false, in_session = false, joining = false;
    sim_result_t r = {.sleep_ms = UINT64_MAX, .unsent = 249};
    for (uint64_t t = 0; t <= 1200000; t += 1000) {
        if (in_session && t >= session_end) {
            in_session = false;
            if (sim_next(sim, r.sessions)->ok) {
                r.unsent = 0;
            } else {
                retry_at = t + TN_RETRY_MS;
            }
            r.sessions++;
            if (sim->no_hold_between) {
                hold = false;
            }
        }
        /* A scan blocks the network task (the hold stays as it was), then a session may start. */
        if (!in_session && t >= busy_until) {
            if (!joining && !sim->no_hold_between) {
                hold = tst_hold_between(r.unsent, reached);
            }
            tn_inputs_t in = {.unsent = r.unsent, .configured = true, .time_known = true};
            if (!joining && t >= 10000 && tn_scan_due(&n, &in, t)) { /* the capture closes 10 s after the silence */
                bool aside = t < retry_at, visible = t < sim->visible_until_ms;
                reached = reached || (visible && !(sim->hotspot && aside));
                busy_until = t + sim->scan_ms;
                tn_scan_done(&n, busy_until);
                joining = visible && !aside;
            }
            if (joining && t >= busy_until) { /* held from the start of the session, before association and tunnel */
                joining = false;
                in_session = true;
                session_end = t + 1000u * sim_next(sim, r.sessions)->seconds;
            }
        }
        if (in_session) {
            hold = tst_hold_session(false, r.unsent);
        }
        if (t % TS_READ_PERIOD_MS == 0) {
            s.sleep.hold = hold;
            if (step(&s, 12600, false, false, t) == TS_ENTER_SLEEP) {
                r.sleep_ms = t;
                return r;
            }
        }
    }
    return r;
}

static void test_stop_scenarios(void)
{
    /* First session from 10 s, cut after the usual delay (five failed requests), sectors left. */
    static const sim_session_t late_failure[] = {{320, false}, {20, true}};
    sim_stop_t sim = {late_failure, 2, UINT64_MAX, false, true, 0};
    sim_result_t r = sim_stop(&sim);
    CHECK(r.sleep_ms == 330000 && r.sessions == 1 && r.unsent == 249); /* no hold between: asleep at once */
    sim.no_hold_between = false;
    r = sim_stop(&sim);
    CHECK(r.sessions == 2 && r.unsent == 0); /* second attempt once the network is back from aside (450 s) */
    CHECK(r.sleep_ms > 470000 && r.sleep_ms <= 470000 + TS_READ_PERIOD_MS);
    sim.hotspot = true; /* unseen while set aside: held, then probed at its retry */
    r = sim_stop(&sim);
    CHECK(r.sessions == 2 && r.unsent == 0 && r.sleep_ms > 470000 && r.sleep_ms <= 470000 + TS_READ_PERIOD_MS);
    for (uint32_t ms = 500; ms <= 9000; ms += 500) { /* retries due during a scan, or between two */
        sim.scan_ms = ms;
        r = sim_stop(&sim);
        CHECK(r.sessions == 2 && r.unsent == 0 && r.sleep_ms < TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS);
    }
    sim.scan_ms = 0;
    sim.hotspot = false;
    sim.visible_until_ms = 330000; /* the network gone after the failure: held to the limit */
    r = sim_stop(&sim);
    CHECK(r.sessions == 1 && r.unsent == 249 && r.sleep_ms == TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS);

    /* Away from any known network: asleep after the usual delay. */
    sim.visible_until_ms = 0;
    r = sim_stop(&sim);
    CHECK(r.sessions == 0 && r.unsent == 249 && r.sleep_ms == TS_SLEEP_DELAY_MS);

    /* NAS down for good: an attempt every 2 min, asleep at the limit, 15 min after the silence. */
    static const sim_session_t nas_down[] = {{105, false}};
    sim_stop_t down = {nas_down, 1, UINT64_MAX, false, false, 0};
    r = sim_stop(&down);
    CHECK(r.sessions == 4 && r.unsent == 249 && r.sleep_ms == TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS);

    /* Everything sent at the first session: asleep after the usual delay, nothing held. */
    static const sim_session_t at_once[] = {{60, true}};
    sim_stop_t once = {at_once, 1, UINT64_MAX, false, false, 0};
    r = sim_stop(&once);
    CHECK(r.sessions == 1 && r.unsent == 0 && r.sleep_ms == TS_SLEEP_DELAY_MS);
}

static void test_scan_decisions(void)
{
    tn_t n;
    tn_init(&n);
    tn_inputs_t parked = {.configured = true, .time_known = true};
    tn_scan_done(&n, 1000);
    /* Sectors behind, car parked: a scan is due; stopped with nothing to send: nothing is woken up. */
    tn_inputs_t unsent = parked;
    unsent.unsent = 1;
    CHECK(tn_wants_connection(&unsent) && tn_scan_due(&n, &unsent, 1000000));
    CHECK(!tn_wants_connection(&parked) && !tn_scan_due(&n, &parked, 1000000));
    /* A network set aside after a failure comes back before sleep: a second attempt in the same stop. */
    CHECK(TN_RETRY_MS < TS_SLEEP_DELAY_MS);

    tn_ap_t aps[] = {{"voisin", -30}, {"iPhone", -50}};
    CHECK(tn_ap_visible("iPhone", aps, 2) && !tn_ap_visible("autre", aps, 2));
    CHECK(!tn_ap_visible("", aps, 2)); /* no name: never seen, even next to a hidden network */
    tn_ap_t hidden[] = {{"", -20}};
    CHECK(!tn_ap_visible("", hidden, 1));
}

static void test_relay_follow(void)
{
    CHECK(tn_relay_follow(TN_RELAY_DEFAULT, 8) == 8);                /* NAS moved to London: follow it */
    CHECK(tn_relay_follow(8, 8) == 0);                               /* same relay: nothing to change */
    CHECK(tn_relay_follow(TN_RELAY_DEFAULT, 0) == 0);                /* NAS region unknown: keep ours */
    CHECK(tn_relay_follow(8, TN_RELAY_DEFAULT) == TN_RELAY_DEFAULT); /* and back */
}

static void test_ssid_json(void)
{
    char out[TN_SSID_JSON_SIZE];
    CHECK(tn_ssid_json(out, sizeof(out), "Livebox-1234") == 14 && strcmp(out, "\"Livebox-1234\"") == 0);
    /* iPhone hotspot: curly apostrophe (UTF-8) kept as is */
    CHECK(tn_ssid_json(out, sizeof(out), "Martin\xE2\x80\x99s iPhone") > 0 && strcmp(out, "\"Martin\xE2\x80\x99s iPhone\"") == 0);
    CHECK(tn_ssid_json(out, sizeof(out), "\xC3\xA9t\xC3\xA9 \xF0\x9F\x9A\x97") > 0 &&
          strcmp(out, "\"\xC3\xA9t\xC3\xA9 \xF0\x9F\x9A\x97\"") == 0);
    CHECK(tn_ssid_json(out, sizeof(out), "a\"b\\c\td") > 0 && strcmp(out, "\"a\\\"b\\\\c\\u0009d\"") == 0);
    /* not UTF-8: lone continuation byte, truncated sequence, invalid lead byte */
    CHECK(tn_ssid_json(out, sizeof(out), "\x80x\xC3(\xFF") > 0 && strcmp(out, "\"\\u0080x\\u00c3(\\u00ff\"") == 0);
    CHECK(tn_ssid_json(out, sizeof(out), "\xE2\x80") > 0 && strcmp(out, "\"\\u00e2\\u0080\"") == 0);
    CHECK(tn_ssid_json(out, sizeof(out), "") == 2 && strcmp(out, "\"\"") == 0);
    /* longest name, every byte escaped: fits TN_SSID_JSON_SIZE */
    char worst[TN_SSID_SIZE];
    memset(worst, 0x01, sizeof(worst) - 1);
    worst[sizeof(worst) - 1] = '\0';
    CHECK(tn_ssid_json(out, sizeof(out), worst) == sizeof(out) - 1);
    /* too small: nothing written */
    char small[6] = "x";
    CHECK(tn_ssid_json(small, sizeof(small), "abcd") == 0 && small[0] == '\0');
    CHECK(tn_ssid_json(small, sizeof(small), "abc") == 5 && strcmp(small, "\"abc\"") == 0);
    CHECK(tn_ssid_json(small, 1, "") == 0 && small[0] == '\0');
    CHECK(tn_ssid_json(small, 0, "a") == 0);
}

static void test_reset_reason(void)
{
    CHECK(strcmp(tn_reset_name(1, TN_WAKE_NONE, TN_MARK_NONE), "poweron") == 0);
    CHECK(strcmp(tn_reset_name(3, TN_WAKE_NONE, TN_MARK_NONE), "sw") == 0);
    CHECK(strcmp(tn_reset_name(3, TN_WAKE_VOLTAGE, TN_MARK_NONE), "sleep") == 0); /* wake-up from sleep: esp_restart() */
    CHECK(strcmp(tn_reset_name(3, TN_WAKE_BUS, TN_MARK_NONE), "sleep_bus") == 0); /* woken by the CAN bus */
    CHECK(strcmp(tn_reset_name(3, TN_WAKE_SCHEDULED, TN_MARK_NONE), "sleep_scheduled") == 0); /* 6 h asleep */
    CHECK(strcmp(tn_reset_name(4, TN_WAKE_BUS, TN_MARK_NONE), "panic") == 0);
    CHECK(strcmp(tn_reset_name(3, TN_WAKE_BUS, TN_MARK_UPDATE), "update") == 0);
    CHECK(strcmp(tn_reset_name(4, TN_WAKE_VOLTAGE, TN_MARK_NONE), "panic") == 0); /* the wake-up only counts for a software restart */
    CHECK(strcmp(tn_reset_name(3, TN_WAKE_NONE, TN_MARK_SETTINGS), "settings") == 0); /* restart that applies the NAS settings */
    CHECK(strcmp(tn_reset_name(3, TN_WAKE_VOLTAGE, TN_MARK_SETTINGS), "settings") == 0);  /* awake again since the wake-up */
    CHECK(strcmp(tn_reset_name(4, TN_WAKE_NONE, TN_MARK_SETTINGS), "panic") == 0);    /* stale mark: a crash stays a crash */
    CHECK(strcmp(tn_reset_name(3, TN_WAKE_NONE, TN_MARK_HOST_LEFT), "host_left") == 0); /* computer gone from the bridge */
    CHECK(strcmp(tn_reset_name(3, TN_WAKE_VOLTAGE, TN_MARK_HOST_LEFT), "host_left") == 0);
    CHECK(strcmp(tn_reset_name(15, TN_WAKE_NONE, TN_MARK_HOST_LEFT), "cpu_lockup") == 0); /* stale mark */
    CHECK(strcmp(tn_reset_name(3, TN_WAKE_NONE, TN_MARK_UPDATE), "update") == 0); /* image received over the air */
    CHECK(strcmp(tn_reset_name(9, TN_WAKE_NONE, TN_MARK_UPDATE), "brownout") == 0);
    CHECK(strcmp(tn_reset_name(9, TN_WAKE_NONE, TN_MARK_NONE), "brownout") == 0);
    CHECK(strcmp(tn_reset_name(15, TN_WAKE_NONE, TN_MARK_NONE), "cpu_lockup") == 0);
    CHECK(strcmp(tn_reset_name(16, TN_WAKE_NONE, TN_MARK_NONE), "unknown") == 0 && strcmp(tn_reset_name(-1, TN_WAKE_NONE, TN_MARK_NONE), "unknown") == 0);

    char out[256];
    CHECK(tn_reset_json(out, sizeof(out), "sleep", NULL) == strlen(",\"reset\":\"sleep\""));
    CHECK(strcmp(out, ",\"reset\":\"sleep\"") == 0);
    tn_crash_t crash = {.reason = "assert \"x\"\\\n", .pcs = {0x42012345u, 0x40380001u}, .depth = 2};
    size_t n = tn_reset_json(out, sizeof(out), "panic", &crash);
    static const char WANT[] =
        ",\"reset\":\"panic\",\"crash\":{\"reason\":\"assert 'x'/ \",\"backtrace\":[\"0x42012345\",\"0x40380001\"]}";
    CHECK(n == strlen(WANT) && strcmp(out, WANT) == 0);
    tn_crash_t empty = {.depth = 200}; /* depth read from RTC memory: clamped */
    for (size_t k = 0; k < TN_CRASH_DEPTH; k++) {
        empty.pcs[k] = (uint32_t)k;
    }
    n = tn_reset_json(out, sizeof(out), "panic", &empty);
    CHECK(n > 0 && strstr(out, "\"0x00000007\"]}") != NULL && strstr(out, "\"reason\":\"\"") != NULL);
    for (size_t size = 0; size < n; size++) { /* every possible cut: never truncated JSON */
        CHECK(tn_reset_json(out, size, "panic", &empty) == 0);
    }
    CHECK(tn_reset_json(out, n + 1, "panic", &empty) == n);
}

static void test_archive_ack(void)
{
    static const char SHA[] = "ab12";
    CHECK(tn_parse_archive_ack(200, "{\"sha256\": \"ab12\", \"next\": 65}", SHA, 65));
    CHECK(tn_parse_archive_ack(200, "{\"sha256\": \"ab12\", \"next\": 80}", SHA, 65)); /* the NAS already had more */
    CHECK(!tn_parse_archive_ack(200, "{\"sha256\": \"ab12\", \"next\": 64}", SHA, 65)); /* one sector is missing */
    CHECK(!tn_parse_archive_ack(200, "{\"sha256\": \"ffff\", \"next\": 65}", SHA, 65));
    CHECK(!tn_parse_archive_ack(404, "{\"sha256\": \"ab12\", \"next\": 65}", SHA, 65));
    CHECK(!tn_parse_archive_ack(200, "{\"sha256\": \"ab12\"}", SHA, 65));
    CHECK(!tn_parse_archive_ack(200, "{\"sha256\": \"ab12\", \"next\": 4294967296}", SHA, 65));
    CHECK(!tn_parse_archive_ack(200, "{\"next\": 65}", "", 65)); /* empty hash: found everywhere, refused */
}

static void test_sleep_voltage(void)
{
    /* wican-fw read_ss_adc_voltage: average × 11 / 1000 + 0.1 V, rounded to a tenth */
    CHECK(ts_battery_mv(0, 0) == 0);
    CHECK(ts_battery_mv(8 * 1182, 8) == 13100); /* 13.002 + 0.1 = 13.102 V → 13.1 */
    CHECK(ts_battery_mv(1176, 1) == 13000);     /* 12.936 + 0.1 = 13.036 → 13.0 */
    CHECK(ts_battery_mv(1186, 1) == 13100);     /* 13.046 + 0.1 = 13.146 → 13.1 */
    CHECK(ts_battery_mv(1187, 1) == 13200);     /* 13.057 + 0.1 = 13.157 → 13.2: rounded to nearest */
    CHECK(ts_battery_mv(1182 + 1183, 2) == 13100); /* non-integer average: 1182.5 × 11 = 13.0075 → 13.1 */
    CHECK(ts_battery_mv(UINT32_MAX, 1) > 0);       /* no overflow */
}

static void test_sleep_states(void)
{
    tst_t s;
    tst_init(&s, false);
    const uint64_t t0 = 1000000;
    /* Engine running, alternator held off by the engine computer: the bus keeps the board awake. */
    CHECK(step(&s, 12000, true, false, t0) == TS_NONE && s.sleep.state == TS_NORMAL);
    CHECK(step(&s, 12000, true, false, t0 + 10 * TS_SLEEP_DELAY_MS) == TS_NONE && s.sleep.state == TS_NORMAL);
    /* Bus silent: asleep TS_SLEEP_DELAY_MS later, whatever the voltage. */
    CHECK(step(&s, 14400, false, false, t0 + 3000) == TS_NONE && s.sleep.state == TS_QUIET);
    CHECK(step(&s, 12600, false, false, t0 + 3000 + TS_SLEEP_DELAY_MS - 1) == TS_NONE);
    CHECK(step(&s, 12600, false, false, t0 + 3000 + TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP && s.sleep.state == TS_SLEEPING);
    CHECK(!s.sleep.guard && s.sleep.armed);
    CHECK(step(&s, 12600, false, false, t0 + 400000) == TS_NONE && s.sleep.state == TS_SLEEPING); /* only once */
    /* Voltage fallback while asleep. */
    CHECK(step(&s, 13200, false, false, t0 + 402000) == TS_NONE && s.sleep.state == TS_WAKE_PENDING);
    CHECK(step(&s, 12900, false, false, t0 + 404000) == TS_NONE && s.sleep.state == TS_SLEEPING); /* dropped again */
    CHECK(step(&s, 14300, false, false, t0 + 406000) == TS_NONE && s.sleep.state == TS_WAKE_PENDING);
    CHECK(step(&s, 14300, false, false, t0 + 406000 + TS_WAKE_CONFIRM_MS - 1) == TS_NONE);
    CHECK(step(&s, 14300, false, false, t0 + 406000 + TS_WAKE_CONFIRM_MS) == TS_WAKE);
    CHECK(step(&s, 14300, false, true, t0 + 410000) == TS_WAKE); /* asleep, the computer changes nothing */

    tst_init(&s, false); /* asleep above the wake-up level (charger on the battery): no voltage wake-up until it drops */
    CHECK(step(&s, 13800, false, false, 0) == TS_NONE && s.sleep.state == TS_QUIET);
    CHECK(step(&s, 13800, false, false, TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP && !s.sleep.armed);
    CHECK(step(&s, 13800, false, false, TS_SLEEP_DELAY_MS + 2000) == TS_NONE && s.sleep.state == TS_SLEEPING);
    CHECK(step(&s, 13800, false, false, TS_SLEEP_DELAY_MS + 60000) == TS_NONE && s.sleep.state == TS_SLEEPING);
    CHECK(step(&s, 12700, false, false, TS_SLEEP_DELAY_MS + 62000) == TS_NONE && s.sleep.armed);
    CHECK(step(&s, 14300, false, false, TS_SLEEP_DELAY_MS + 64000) == TS_NONE && s.sleep.state == TS_WAKE_PENDING);

    tst_init(&s, false); /* the bus talks again: the delay starts over */
    CHECK(step(&s, 12600, false, false, 0) == TS_NONE && s.sleep.state == TS_QUIET);
    CHECK(step(&s, 12600, true, false, 200000) == TS_NONE && s.sleep.state == TS_NORMAL);
    CHECK(step(&s, 12600, false, false, 250000) == TS_NONE && s.sleep.state == TS_QUIET);
    CHECK(step(&s, 12600, false, false, 250000 + TS_SLEEP_DELAY_MS - 1) == TS_NONE);
    CHECK(step(&s, 12600, false, false, 250000 + TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP);

    tst_init(&s, false); /* a host on the USB: no sleep for the silent bus, and the delay starts over when it leaves */
    CHECK(step(&s, 12600, false, true, 0) == TS_NONE && s.sleep.state == TS_NORMAL);
    CHECK(step(&s, 12600, false, true, 10 * TS_SLEEP_DELAY_MS) == TS_NONE && s.sleep.state == TS_NORMAL);
    CHECK(step(&s, 12600, false, false, 11 * TS_SLEEP_DELAY_MS) == TS_NONE && s.sleep.state == TS_QUIET);
    CHECK(step(&s, 12600, false, true, 11 * TS_SLEEP_DELAY_MS + 1000) == TS_NONE && s.sleep.state == TS_NORMAL);
    /* The battery guard holds even with a host (the head unit left on with the ignition off). */
    CHECK(step(&s, 11000, false, true, 20 * TS_SLEEP_DELAY_MS) == TS_NONE && s.sleep.low);
    CHECK(step(&s, 11000, false, true, 21 * TS_SLEEP_DELAY_MS - 1) == TS_NONE);
    CHECK(step(&s, 11000, false, true, 21 * TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP && s.sleep.guard);

    tst_init(&s, false); /* battery guard: below TS_GUARD_MV for TS_SLEEP_DELAY_MS, asleep with the bus talking */
    CHECK(step(&s, 11400, true, false, 0) == TS_NONE && s.sleep.low && s.sleep.state == TS_NORMAL);
    CHECK(step(&s, 11700, true, false, 3000) == TS_NONE && !s.sleep.low); /* back above: starts over */
    CHECK(step(&s, 11400, true, false, 6000) == TS_NONE && s.sleep.low);
    CHECK(step(&s, 11400, true, false, 6000 + TS_SLEEP_DELAY_MS - 1) == TS_NONE);
    CHECK(step(&s, 11400, true, false, 6000 + TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP && s.sleep.guard && s.sleep.armed);
    tst_init(&s, false); /* the guard ignores the hold */
    s.sleep.hold = true;
    CHECK(step(&s, 11000, false, false, 0) == TS_NONE);
    CHECK(step(&s, 11000, false, false, TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP && s.sleep.guard);

    tst_init(&s, false); /* XS: sleep right away, computer plugged in, bus talking or engine running */
    tst_force_sleep(&s);
    CHECK(step(&s, 12600, false, true, 0) == TS_ENTER_SLEEP && s.sleep.state == TS_SLEEPING && !s.sleep.forced);
    CHECK(s.sleep.why == TS_WHY_FORCED);
    tst_init(&s, false);
    tst_force_sleep(&s);
    CHECK(step(&s, 14400, true, false, 0) == TS_ENTER_SLEEP && !s.sleep.armed && !s.sleep.guard);
    s.sleep.state = (ts_state_t)99;
    CHECK(step(&s, 12600, false, false, 0) == TS_NONE);

    tst_init(&s, false); /* NAS session still busy: sleep delayed, TS_HOLD_MAX_MS at most after the usual delay */
    CHECK(!s.sleep.hold);
    CHECK(step(&s, 12600, false, false, 0) == TS_NONE && s.sleep.state == TS_QUIET);
    s.sleep.hold = true;
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS) == TS_NONE && s.sleep.state == TS_QUIET);
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS - 1) == TS_NONE);
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS) == TS_ENTER_SLEEP);
    tst_init(&s, false); /* hold released: sleep at the next reading once the usual delay is over */
    CHECK(step(&s, 12600, false, false, 0) == TS_NONE);
    s.sleep.hold = true;
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS + 60000) == TS_NONE);
    s.sleep.hold = false;
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS + 63000) == TS_ENTER_SLEEP);
    tst_init(&s, false); /* released before the usual delay: no effect */
    CHECK(step(&s, 12600, false, false, 0) == TS_NONE);
    s.sleep.hold = true;
    s.sleep.hold = false;
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP);
    tst_init(&s, false); /* the limit counts from the start of the silence: a hold set late does not extend it */
    CHECK(step(&s, 12600, false, false, 0) == TS_NONE);
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS - 1) == TS_NONE);
    s.sleep.hold = true;
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS - 1) == TS_NONE);
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS) == TS_ENTER_SLEEP);
    tst_init(&s, false); /* bus talking again during the hold: the delay starts over */
    s.sleep.hold = true;
    CHECK(step(&s, 12600, false, false, 0) == TS_NONE);
    CHECK(step(&s, 12600, true, false, TS_SLEEP_DELAY_MS + 1000) == TS_NONE && s.sleep.state == TS_NORMAL);
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS + 2000) == TS_NONE && s.sleep.state == TS_QUIET);
    CHECK(step(&s, 12600, false, false, 2 * TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS + 1999) == TS_NONE);
    CHECK(step(&s, 12600, false, false, 2 * TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS + 2000) == TS_ENTER_SLEEP);
    tst_init(&s, false); /* XS: the hold does not apply */
    s.sleep.hold = true;
    tst_force_sleep(&s);
    CHECK(step(&s, 12600, false, false, 0) == TS_ENTER_SLEEP);
}

static void test_sleep_bus_wake(void)
{
    tst_t s;
    tst_init(&s, false);
    CHECK(step(&s, 12600, false, false, 0) == TS_NONE);
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP);
    CHECK(ts_bus_wake(&s.sleep, 0));
    CHECK(ts_bus_wake(&s.sleep, TS_IDLE_BUS_WAKES_MAX - 1));
    CHECK(!ts_bus_wake(&s.sleep, TS_IDLE_BUS_WAKES_MAX)); /* woken for nothing too often: voltage only */
    tst_init(&s, false); /* battery guard: the bus may still be talking, voltage only */
    CHECK(step(&s, 11000, true, false, 0) == TS_NONE);
    CHECK(step(&s, 11000, true, false, TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP);
    CHECK(!ts_bus_wake(&s.sleep, 0));
}

static void test_sleep_report(void)
{
    char out[192];
    ts_report_t r = {.reason = 2, .bus_armed = true, .naps = 1234, .enter_mv = 12600, .wake_mv = 12500, .idle = 1};
    const char *want = ",\"sleep\":{\"reason\":2,\"bus_armed\":true,\"rxd_low\":false,\"guard\":false,"
                       "\"forced\":false,\"naps\":1234,\"enter_mv\":12600,\"wake_mv\":12500,\"idle\":1}";
    CHECK(ts_report_json(out, sizeof(out), &r) == strlen(want) && strcmp(out, want) == 0);
    ts_report_t all = {.reason = 1, .rxd_low = true, .guard = true, .forced = true, .naps = UINT32_MAX,
                       .enter_mv = UINT32_MAX, .wake_mv = UINT32_MAX, .idle = UINT32_MAX};
    CHECK(ts_report_json(out, sizeof(out), &all) > 0 && strstr(out, "\"guard\":true") != NULL); /* fits the buffer */
    CHECK(ts_report_json(out, 20, &r) == 0);
}

static void test_sleep_chip(void)
{
    ts_chip_t c = {0};
    CHECK(ts_chip_step(&c, true) == TS_CHIP_KEEP && c.retries == 0); /* asleep: nothing to do */
    CHECK(ts_chip_step(&c, false) == TS_CHIP_RETRY && c.retries == 1); /* found awake: put it back to sleep */
    CHECK(ts_chip_step(&c, false) == TS_CHIP_RETRY && c.retries == 2);
    CHECK(ts_chip_step(&c, true) == TS_CHIP_KEEP && c.retries == 0); /* asleep again: the count starts over */
    for (unsigned i = 1; i <= TS_CHIP_RETRIES; i++) {
        CHECK(ts_chip_step(&c, false) == TS_CHIP_RETRY && c.retries == i);
    }
    CHECK(ts_chip_step(&c, false) == TS_CHIP_GIVE_UP && c.given_up); /* six attempts in a row with no effect: reset */
    CHECK(ts_chip_step(&c, false) == TS_CHIP_KEEP);                  /* returned only once */
    CHECK(ts_chip_step(&c, true) == TS_CHIP_KEEP && c.given_up);     /* in reset, the level of the pin means nothing */
}

static void test_usb(void)
{
    /* The use of the boot: the bridge only with the mark, never from what a power cut leaves in RTC memory. */
    CHECK(tu_boot_mode(TU_BRIDGE_MARK) == TU_BRIDGE);
    CHECK(tu_boot_mode(0) == TU_KEY && tu_boot_mode(0xFFFFFFFFu) == TU_KEY && tu_boot_mode(0x484F5354u) == TU_KEY);
    CHECK(tu_boot_mode(TU_BRIDGE_MARK ^ 1u) == TU_KEY);

    /* The bridge request, and the requests that only look like it. */
    static const struct {
        uint8_t type, request;
        uint16_t value, index, length;
        bool bridge;
    } requests[] = {
        {0x40, 0x42, 0xDC1F, 0, 0, true},
        {0xC0, 0x42, 0xDC1F, 0, 0, false}, /* device to host */
        {0x41, 0x42, 0xDC1F, 0, 0, false}, /* to an interface */
        {0x00, 0x42, 0xDC1F, 0, 0, false}, /* standard type */
        {0x21, 0xFF, 0x0000, 0, 0, false}, /* mass storage reset, which the head unit sends */
        {0x40, 0x43, 0xDC1F, 0, 0, false},
        {0x40, 0x42, 0xDC1E, 0, 0, false},
        {0x40, 0x42, 0xDC1F, 1, 0, false},
        {0x40, 0x42, 0xDC1F, 0, 1, false}, /* with a data stage */
    };
    for (size_t i = 0; i < sizeof requests / sizeof requests[0]; i++) {
        CHECK(tu_bridge_request(requests[i].type, requests[i].request, requests[i].value, requests[i].index,
                                requests[i].length) == requests[i].bridge);
    }

    /* The key in use: the head unit on and reading; off (suspended, configured or not), charger, nothing plugged. */
    CHECK(tu_key_in_use(true, false));
    CHECK(!tu_key_in_use(true, true));   /* head unit turned off: its port's power cut, the bus idle */
    CHECK(!tu_key_in_use(false, false)); /* charger, or nothing plugged in: never configured */
    CHECK(!tu_key_in_use(false, true));
}

static void test_host_gone(void)
{
    tn_gone_t g;
    tn_gone_init(&g);
    CHECK(!tn_host_gone_due(&g, true, 0) && !tn_host_gone_due(&g, true, 60000)); /* computer there */
    CHECK(!tn_host_gone_due(&g, false, 70000));                                   /* cable pulled */
    CHECK(!tn_host_gone_due(&g, false, 70000 + TN_HOST_GONE_MS - 1));
    CHECK(tn_host_gone_due(&g, false, 70000 + TN_HOST_GONE_MS)); /* absent without interruption */
    CHECK(tn_host_gone_due(&g, false, 90000));

    tn_gone_init(&g); /* a single SOF restarts the delay: a USB glitch keeps the bridge */
    CHECK(!tn_host_gone_due(&g, false, 0));
    CHECK(!tn_host_gone_due(&g, false, 2900));
    CHECK(!tn_host_gone_due(&g, true, 2950));
    CHECK(!tn_host_gone_due(&g, false, 3000));
    CHECK(!tn_host_gone_due(&g, false, 3000 + TN_HOST_GONE_MS - 1));
    CHECK(tn_host_gone_due(&g, false, 3000 + TN_HOST_GONE_MS));
}

static bool rgb_is(tn_rgb_t c, unsigned r, unsigned g, unsigned b)
{
    return c.r == r && c.g == g && c.b == b;
}

static tn_rgb_t led(const tst_view_t *v, uint32_t now_ms)
{
    return tst_led(tst_state(v), v->net, now_ms);
}

static void test_led_rgb(void)
{
    const unsigned L = 200;
    /* Bridge: solid blue, whatever the other states. */
    tst_view_t bridge = {.bridge = true, .fault = true, .net = TN_LED_SENDING};
    CHECK(rgb_is(led(&bridge, 0), 0, 0, L) && rgb_is(led(&bridge, 150), 0, 0, L));
    CHECK(rgb_is(led(&bridge, 1000), 0, 0, L));

    /* Everything is on the NAS: green, 100 ms flash every 2 s when idle, solid during a capture. */
    tst_view_t logger = {.net = TN_LED_SYNCED};
    CHECK(rgb_is(led(&logger, 0), 0, L, 0) && rgb_is(led(&logger, 99), 0, L, 0));
    CHECK(rgb_is(led(&logger, 100), 0, 0, 0) && rgb_is(led(&logger, 1999), 0, 0, 0));
    CHECK(rgb_is(led(&logger, 2050), 0, L, 0));
    logger.capturing = true;
    CHECK(rgb_is(led(&logger, 500), 0, L, 0) && rgb_is(led(&logger, 1999), 0, L, 0));

    /* Data is waiting: magenta, same rhythm. */
    logger.net = TN_LED_WAITING;
    CHECK(rgb_is(led(&logger, 500), L, 0, L));
    logger.capturing = false;
    CHECK(rgb_is(led(&logger, 50), L, 0, L) && rgb_is(led(&logger, 500), 0, 0, 0));

    /* Sending the backlog: magenta at 5 Hz, capture or not. */
    logger.net = TN_LED_SENDING;
    CHECK(rgb_is(led(&logger, 0), L, 0, L) && rgb_is(led(&logger, 99), L, 0, L));
    CHECK(rgb_is(led(&logger, 100), 0, 0, 0) && rgb_is(led(&logger, 200), L, 0, L));
    logger.capturing = true;
    CHECK(rgb_is(led(&logger, 100), 0, 0, 0));

    /* Archive unavailable: solid red, the network does not hide it. */
    tst_view_t fault = {.fault = true, .net = TN_LED_SENDING};
    CHECK(rgb_is(led(&fault, 100), L, 0, 0) && rgb_is(led(&fault, 1000), L, 0, 0));
}

/* Reference rule of the LED for the bridge, the archive failure, the capture and the three network states. */
static tn_rgb_t led_reference(bool bridge, bool capturing, bool fault, tn_led_t net, uint32_t now_ms)
{
    const tn_rgb_t off = {0, 0, 0}, red = {200, 0, 0}, green = {0, 200, 0}, blue = {0, 0, 200}, magenta = {200, 0, 200};
    if (bridge) {
        return blue;
    }
    tn_rgb_t color = fault ? red : net == TN_LED_SYNCED ? green : magenta;
    bool on;
    if (fault) {
        on = true;
    } else if (net == TN_LED_SENDING) {
        on = now_ms / 100u % 2u == 0;
    } else {
        on = capturing || now_ms % 2000u < 100u;
    }
    return on ? color : off;
}

static void test_led_reference(void)
{
    /* Without update, failed connection or scheduled wake-up, every combination shows the reference colours. */
    for (unsigned k = 0; k < 24; k++) {
        tst_view_t v = {.bridge = k & 1u, .capturing = (k >> 1) & 1u, .fault = (k >> 2) & 1u, .net = (tn_led_t)(k >> 3)};
        for (uint32_t t = 0; t < 4100; t += 25) {
            tn_rgb_t a = led(&v, t), b = led_reference(v.bridge, v.capturing, v.fault, v.net, t);
            CHECK(a.r == b.r && a.g == b.g && a.b == b.b);
        }
    }
}

static void test_machine_states(void)
{
    const unsigned L = 200;
    tst_view_t v = {.net = TN_LED_WAITING};
    CHECK(tst_state(&v) == TST_IDLE && strcmp(tst_name(TST_IDLE), "idle") == 0);
    v.scheduled = true;
    CHECK(tst_state(&v) == TST_SCHEDULED && strcmp(tst_name(tst_state(&v)), "scheduled") == 0);
    /* Scheduled wake-up: the idle flash, magenta or green. */
    CHECK(rgb_is(led(&v, 50), L, 0, L) && rgb_is(led(&v, 500), 0, 0, 0));
    v.send_failed = true; /* data waiting, last connection failed: a red flash every 2 s */
    CHECK(tst_state(&v) == TST_SEND_FAILED && strcmp(tst_name(TST_SEND_FAILED), "send_failed") == 0);
    CHECK(rgb_is(led(&v, 50), L, 0, 0) && rgb_is(led(&v, 500), 0, 0, 0) && rgb_is(led(&v, 2050), L, 0, 0));
    v.net = TN_LED_SYNCED; /* nothing waits any more: the failure no longer shows */
    CHECK(tst_state(&v) == TST_SCHEDULED && rgb_is(led(&v, 50), 0, L, 0));
    v.net = TN_LED_WAITING;
    v.capturing = true; /* a capture first */
    CHECK(tst_state(&v) == TST_CAPTURE && strcmp(tst_name(TST_CAPTURE), "capture") == 0);
    v.net = TN_LED_SENDING;
    CHECK(tst_state(&v) == TST_SENDING && strcmp(tst_name(TST_SENDING), "sending") == 0);
    v.capturing = false;
    v.updating = true; /* updating: white at 1 Hz, outside a capture */
    CHECK(tst_state(&v) == TST_UPDATING && strcmp(tst_name(TST_UPDATING), "updating") == 0);
    CHECK(rgb_is(led(&v, 0), L, L, L) && rgb_is(led(&v, 499), L, L, L) && rgb_is(led(&v, 500), 0, 0, 0));
    CHECK(rgb_is(led(&v, 1000), L, L, L));
    v.capturing = true; /* image installed just before the trip: the capture shows until the restart after it */
    v.net = TN_LED_WAITING;
    CHECK(tst_state(&v) == TST_CAPTURE && rgb_is(led(&v, 0), L, 0, L) && rgb_is(led(&v, 500), L, 0, L));
    v.fault = true;
    CHECK(tst_state(&v) == TST_FAULT && strcmp(tst_name(TST_FAULT), "fault") == 0);
    v.bridge = true;
    CHECK(tst_state(&v) == TST_BRIDGE && strcmp(tst_name(TST_BRIDGE), "bridge") == 0);
    v.asleep = true; /* asleep: off, whatever the rest */
    CHECK(tst_state(&v) == TST_SLEEP && strcmp(tst_name(TST_SLEEP), "sleep") == 0);
    CHECK(rgb_is(led(&v, 0), 0, 0, 0) && rgb_is(led(&v, 50), 0, 0, 0));
    CHECK(strcmp(tst_name(TST_COUNT), "unknown") == 0);
}

/* One reading of a scheduled wake-up, hold and network pass given. */
static ts_action_t sched(tst_t *s, uint32_t mv, bool bus, bool host, bool hold, bool net_done, uint64_t now_ms)
{
    tst_inputs_t in = {.battery_mv = mv, .bus = bus, .host = host, .hold = hold, .net_done = net_done};
    return tst_step(s, &in, now_ms);
}

static void test_scheduled_wake(void)
{
    tst_t s;
    /* Asleep: after TS_SCHEDULED_MS, wake up on schedule, above TS_SCHEDULED_MIN_MV only. */
    tst_init(&s, false);
    CHECK(step(&s, 12600, false, false, 0) == TS_NONE);
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP && s.sleep.why == TS_WHY_SILENCE);
    const uint64_t slept = TS_SLEEP_DELAY_MS;
    CHECK(step(&s, 12600, false, false, slept + TS_SCHEDULED_MS - 1) == TS_NONE && !s.sleep.held);
    CHECK(step(&s, 12600, false, false, slept + TS_SCHEDULED_MS) == TS_WAKE_SCHEDULED && !s.sleep.held);
    CHECK(step(&s, TS_SCHEDULED_MIN_MV - 1, false, false, slept + TS_SCHEDULED_MS) == TS_NONE); /* battery too low */
    CHECK(s.sleep.held); /* reported by the next boot */
    CHECK(step(&s, TS_SCHEDULED_MIN_MV, false, false, slept + 2 * TS_SCHEDULED_MS) == TS_WAKE_SCHEDULED);
    /* Not after the battery guard. */
    tst_init(&s, false);
    CHECK(step(&s, 11000, true, false, 0) == TS_NONE);
    CHECK(step(&s, 11000, true, false, TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP && s.sleep.guard);
    CHECK(s.sleep.why == TS_WHY_GUARD && !s.sleep.held);
    CHECK(step(&s, 12600, false, false, TS_SLEEP_DELAY_MS + 2 * TS_SCHEDULED_MS) == TS_NONE && !s.sleep.held);

    ts_t awake; /* the asleep rule does nothing awake */
    ts_init(&awake);
    CHECK(ts_asleep_step(&awake, 14400, 2 * TS_SCHEDULED_MS) == TS_NONE && awake.state == TS_NORMAL);

    /* Awake on schedule: asleep again as soon as the network pass is over, nothing held. */
    tst_init(&s, true);
    CHECK(tst_scheduled(&s));
    CHECK(sched(&s, 12600, false, false, false, false, 0) == TS_NONE);
    CHECK(sched(&s, 12600, false, false, true, true, 30000) == TS_NONE); /* sectors left to send: held */
    CHECK(sched(&s, 12600, false, false, false, true, 33000) == TS_ENTER_SLEEP && !s.sleep.guard && s.sleep.why == TS_WHY_DONE);
    tst_init(&s, true); /* a host on the USB: it stays awake */
    CHECK(sched(&s, 12600, false, true, false, true, 3000) == TS_NONE && tst_scheduled(&s));
    tst_init(&s, true); /* the bus talks: an ordinary wake-up from then on, the usual delay */
    CHECK(sched(&s, 12600, true, false, false, false, 3000) == TS_NONE && !tst_scheduled(&s));
    CHECK(sched(&s, 12600, false, false, false, true, 6000) == TS_NONE);
    CHECK(sched(&s, 12600, false, false, false, true, 6000 + TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP);
    tst_init(&s, true); /* no network pass ever over: the usual delay still applies */
    CHECK(sched(&s, 12600, false, false, false, false, 0) == TS_NONE);
    CHECK(sched(&s, 12600, false, false, false, false, TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP);
    tst_init(&s, true); /* a low battery: the guard, as on any wake-up */
    CHECK(sched(&s, 11000, false, true, false, false, 0) == TS_NONE);
    CHECK(sched(&s, 11000, false, true, false, false, TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP && s.sleep.guard);
}

/* ---- poll list in text format ---- */
static const char PLAN[] = "dcipher-poll 1\n"
                           "etag 0123456789abcdef\n"
                           "version t1\n"
                           "ecu 7E0 7E8 55\n"
                           "timing 50 200\n"
                           "engine 186 0 2 2400\n"
                           "req 01 0C 500\n"
                           "req 22 2806 1000\n"
                           "req 01 5E 500\n"
                           "end 3\n";

/* PLAN with `from` replaced by `to`, then parsed. */
static bool parse_with(const char *from, const char *to, tc_poll_plan_t *out)
{
    static char buf[TC_POLL_PLAN_MAX_TEXT];
    const char *at = strstr(PLAN, from);
    if (at == NULL) {
        fprintf(stderr, "motif absent : %s\n", from);
        return true; /* makes the calling CHECK(!...) fail */
    }
    size_t head = (size_t)(at - PLAN);
    snprintf(buf, sizeof(buf), "%.*s%s%s", (int)head, PLAN, to, at + strlen(from));
    return tc_poll_plan_parse(buf, strlen(buf), out);
}

static void test_plan_parse(void)
{
    tc_poll_plan_t p;
    memset(&p, 0xAA, sizeof(p));
    CHECK(tc_poll_plan_parse(PLAN, strlen(PLAN), &p));
    CHECK(strcmp(p.etag, "0123456789abcdef") == 0 && strcmp(p.version, "t1") == 0);
    CHECK(p.tx_id == 0x7E0 && p.rx_id == 0x7E8 && p.padded && p.padding == 0x55);
    CHECK(p.min_interval_ms == 50 && p.timeout_ms == 200);
    CHECK(p.engine.can_id == 0x186 && p.engine.first_byte == 0 && p.engine.bytes == 2 && p.engine.min_raw == 2400);
    CHECK(p.count == 3 && p.entries[1].service == 0x22 && p.entries[1].ident == 0x2806 &&
          p.entries[1].period_ms == 1000 && p.entries[2].ident == 0x5E);

    /* Tolerated: Windows line endings, empty lines, unknown directives, no final newline, nothing after end. */
    static const char LOOSE[] = "\n\r\ndcipher-poll 1\r\netag ABCDEF\r\nversion 2026-11-11.1\r\nfutur 1 2 3\r\n"
                                "  ecu 7DF 7EF -  \r\n\r\ntiming\t100 1000\r\nengine 186 6 2 65535\r\nend 0";
    CHECK(tc_poll_plan_parse(LOOSE, strlen(LOOSE), &p));
    CHECK(strcmp(p.etag, "ABCDEF") == 0 && strcmp(p.version, "2026-11-11.1") == 0);
    CHECK(p.tx_id == 0x7DF && p.rx_id == 0x7EF && !p.padded && p.min_interval_ms == 100 && p.count == 0);
    CHECK(p.engine.first_byte == 6 && p.engine.min_raw == 65535);
    CHECK(tc_poll_plan_parse(PLAN, strlen(PLAN) - 6, &p) == false); /* truncated before end */
    CHECK(parse_with("end 3\n", "end 3\ngarbage\n", &p));           /* everything after end is ignored */
    CHECK(parse_with("engine 186 0 2 2400", "engine 200 4 4 4294967295", &p) && p.engine.min_raw == UINT32_MAX);
    CHECK(parse_with("ecu 7E0 7E8 55", "ecu 7E7 7E8 00", &p) && p.padded && p.padding == 0);

    /* Refusal: *out stays as it was. */
    tc_poll_plan_t keep = p;
    static const char *const bad[][2] = {
        {"dcipher-poll 1", "dcipher-poll 2"},
        {"dcipher-poll 1", "dcipher 1"},
        {"dcipher-poll 1", "dcipher-poll 1 x"},
        {"end 3", "end 2"},
        {"end 3", "end 3 4"},
        {"end 3", "end x"},
        {"end 3", "end 49"},
        {"etag 0123456789abcdef\n", ""},
        {"version t1\n", ""},
        {"ecu 7E0 7E8 55\n", ""},
        {"timing 50 200\n", ""},
        {"engine 186 0 2 2400\n", ""},
        {"etag 0123456789abcdef", "etag 0123456789abcdef0"},
        {"etag 0123456789abcdef", "etag xyz"},
        {"etag 0123456789abcdef", "etag a b"},
        {"version t1", "version"},
        {"version t1", "version a b"},
        {"version t1", "version 012345678901234567890123"}, /* 24 characters: word too long */
        {"ecu 7E0 7E8 55", "ecu 7E8 7E8 55"},                /* transmission to a response address */
        {"ecu 7E0 7E8 55", "ecu 7DE 7E8 55"},
        {"ecu 7E0 7E8 55", "ecu 7E0 7E0 55"},
        {"ecu 7E0 7E8 55", "ecu 7E0 7F0 55"},
        {"ecu 7E0 7E8 55", "ecu 800 7E8 55"},
        {"ecu 7E0 7E8 55", "ecu 7E0 7E8 100"},
        {"ecu 7E0 7E8 55", "ecu 7E0 7E8"},
        {"ecu 7E0 7E8 55", "ecu 0x7E0 7E8 55"},
        {"ecu 7E0 7E8 55", "ecu -7E0 7E8 55"},
        {"timing 50 200", "timing 49 200"},
        {"timing 50 200", "timing 50 0"},
        {"timing 50 200", "timing 50 65536"},
        {"timing 50 200", "timing 5a 200"},
        {"timing 50 200", "timing 50"},
        {"timing 50 200", "timing 50 99999999999"},
        {"engine 186 0 2 2400", "engine 186 0 0 1"},
        {"engine 186 0 2 2400", "engine 186 0 5 1"},
        {"engine 186 0 2 2400", "engine 186 8 1 1"},
        {"engine 186 0 2 2400", "engine 186 6 3 1"},
        {"engine 186 0 2 2400", "engine 186 0 2 65536"},
        {"engine 186 0 2 2400", "engine 186 0 1 256"},
        {"engine 186 0 2 2400", "engine 800 0 2 1"},
        {"engine 186 0 2 2400", "engine 186 0 2"},
        {"req 01 0C 500", "req 2E 2806 500"}, /* write: never */
        {"req 01 0C 500", "req 31 0100 500"},
        {"req 01 0C 500", "req 04 00 500"},
        {"req 01 0C 500", "req 01 100 500"}, /* two-byte PID */
        {"req 01 0C 500", "req 01 0C 49"},   /* shorter than the interval */
        {"req 01 0C 500", "req 01 0C 65536"},
        {"req 01 0C 500", "req 22 10000 500"},
        {"req 01 0C 500", "req 01 0C"},
        {"req 01 0C 500", "req 1FF 0C 500"},
        {"req 01 0C 500", "req 01 0C 500 aaaaaaaaaaaaaaaaaaaaaaaa"}, /* 24-character word */
        {"req 01 0C 500", "req 01 0C 500 1 2 3"},                    /* seven words */
    };
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
        bool ok = parse_with(bad[i][0], bad[i][1], &p);
        if (ok) {
            fprintf(stderr, "wrongly accepted: %s\n", bad[i][1]);
        }
        CHECK(!ok);
    }
    CHECK(memcmp(&p, &keep, sizeof(p)) == 0);
    CHECK(!tc_poll_plan_parse("", 0, &p));

    /* More than 48 requests: refused. */
    static char big[TC_POLL_PLAN_MAX_TEXT * 2];
    size_t n = (size_t)snprintf(big, sizeof(big), "dcipher-poll 1\netag 1\nversion v\necu 7E0 7E8 -\ntiming 50 200\n"
                                                  "engine 186 0 2 2400\n");
    for (unsigned i = 0; i < TC_POLL_MAX; i++) {
        n += (size_t)snprintf(big + n, sizeof(big) - n, "req 22 %04X 1000\n", i);
    }
    snprintf(big + n, sizeof(big) - n, "end %u\n", TC_POLL_MAX);
    CHECK(tc_poll_plan_parse(big, strlen(big), &p) && p.count == TC_POLL_MAX);
    snprintf(big + n, sizeof(big) - n, "req 22 FFFF 1000\nend %u\n", TC_POLL_MAX + 1);
    CHECK(!tc_poll_plan_parse(big, strlen(big), &p));
}

static bool allowed(const tc_frame_t *f)
{
    slcan_frame_t s = {.id = f->id, .dlc = f->dlc};
    memcpy(s.data, f->data, 8);
    return slcan_tx_allowed(&s);
}

static tc_frame_t reply(const char *hex)
{
    tc_frame_t f = {.id = 0x7E8, .dlc = 8};
    for (int i = 0; i < 8 && hex[2 * i]; i++) {
        unsigned v;
        sscanf(hex + 2 * i, "%2x", &v);
        f.data[i] = (uint8_t)v;
    }
    return f;
}

static void answer(tc_poll_t *p, const char *hex, uint64_t now, tc_poll_note_t *note)
{
    tc_frame_t f = reply(hex);
    tc_poll_response(p, &f, now, note);
}

static void test_poll(void)
{
    tc_poll_plan_t plan;
    CHECK(tc_poll_plan_parse(PLAN, strlen(PLAN), &plan));
    tc_poll_t p;
    tc_frame_t out;
    tc_poll_note_t dropped;
    tc_poll_init(&p, &plan);
    plan.count = 0; /* the list is copied: the original can change */
    tc_poll_reset(&p, 0);
    CHECK(tc_poll_next(&p, 0, &out, &dropped) && dropped.kind == TC_POLL_NOTE_NONE);
    CHECK(out.id == 0x7E0 && out.dlc == 8 && out.data[0] == 2 && out.data[1] == 0x01 && out.data[2] == 0x0C &&
          out.data[3] == 0x55 && out.data[7] == 0x55 && allowed(&out));
    CHECK(!tc_poll_next(&p, 10, &out, NULL)); /* one request at a time */
    tc_frame_t ok = reply("04410C1A2B555555");
    answer(&p, "03410D2A55555555", 20, &dropped); /* not the expected one: ignored */
    CHECK(p.outstanding == 0);
    tc_frame_t other_ecu = ok;
    other_ecu.id = 0x7E9;
    tc_poll_response(&p, &other_ecu, 20, NULL); /* another ECU: ignored */
    CHECK(p.outstanding == 0);
    tc_poll_response(&p, &ok, 20, &dropped);
    CHECK(p.answers == 1 && p.outstanding == -1);
    CHECK(!tc_poll_next(&p, 40, &out, NULL)); /* 50 ms between two requests */
    CHECK(tc_poll_next(&p, 50, &out, NULL) && out.data[0] == 3 && out.data[1] == 0x22 && out.data[2] == 0x28 &&
          out.data[3] == 0x06 && allowed(&out));
    answer(&p, "05622806012C5555", 60, NULL);
    CHECK(p.answers == 2);
    /* 0x5E never answers: dropped at the fifth silence */
    uint64_t now = 110;
    int gave_up = -1;
    for (int k = 0; k < 40 && gave_up < 0; k++) {
        bool sent = tc_poll_next(&p, now, &out, &dropped);
        if (!sent) {
            /* nothing to send: the previous silence was only counted */
        } else if (out.data[1] == 0x01 && out.data[2] == 0x0C) {
            tc_poll_response(&p, &ok, now + 5, NULL);
        } else if (out.data[1] == 0x22) {
            answer(&p, "05622806012C5555", now + 5, NULL);
        }
        if (dropped.kind == TC_POLL_NOTE_DROPPED) {
            gave_up = dropped.index;
        }
        now += 210;
    }
    CHECK(gave_up == 2 && p.dropped[2] && p.timeouts == 5 && p.pauses == 0);
    /* "out of range" refusal three times: dropped; service refusal: everything stops */
    tc_poll_reset(&p, now);
    for (int k = 0; k < 3; k++) {
        while (!tc_poll_next(&p, now, &out, NULL) || out.data[1] != 0x22) {
            if (p.outstanding >= 0) {
                tc_poll_response(&p, &ok, now, NULL);
            }
            now += 60;
        }
        answer(&p, "037F223155555555", now, &dropped);
        now += 1100;
    }
    CHECK(dropped.kind == TC_POLL_NOTE_DROPPED && dropped.index == 1 && p.dropped[1] && p.refused == 3);
    tc_poll_next(&p, now, &out, NULL);
    answer(&p, "037F011155555555", now, NULL);
    CHECK(p.stopped && !tc_poll_next(&p, now + 5000, &out, NULL));
    answer(&p, "1014490201555531", now, NULL); /* first frame of a long answer: ignored */
    tc_poll_reset(&p, now);
    CHECK(!p.stopped && !p.dropped[1] && tc_poll_next(&p, now, &out, NULL));
}

/* Asks until `ms`, one step per millisecond; `mute`: the engine computer answers nothing. Otherwise it answers every
 * request 5 ms later, except PID 0x5E. Notes are counted by kind in `seen`, requests by index in `asked`. */
typedef struct {
    uint64_t now;
    unsigned seen[TC_POLL_NOTE_SENT_AGAIN + 1];
    unsigned asked[3];
    tc_poll_note_t last;
} poll_run_t;

static void poll_note(poll_run_t *r, const tc_poll_note_t *note)
{
    r->seen[note->kind]++;
    if (note->kind != TC_POLL_NOTE_NONE) {
        r->last = *note;
    }
}

static void poll_until(tc_poll_t *p, poll_run_t *r, uint64_t ms, bool mute)
{
    tc_frame_t out;
    tc_poll_note_t note;
    for (; r->now < ms; r->now++) {
        if (p->outstanding >= 0 && !mute && r->now - p->sent_ms == 5 && p->outstanding != 2) {
            answer(p, p->outstanding == 0 ? "04410C1A2B555555" : "05622806012C5555", r->now, &note);
            poll_note(r, &note);
        }
        if (tc_poll_next(p, r->now, &out, &note)) {
            r->asked[p->outstanding]++;
            poll_note(r, &note);
            tc_poll_sent(p, true, r->now, &note);
        }
        poll_note(r, &note);
    }
}

static void test_poll_pause(void)
{
    /* Periods: 0x0C 500 ms, 0x2806 1 s, 0x5E 500 ms (never answers). Timeout 200 ms. */
    tc_poll_plan_t plan;
    CHECK(tc_poll_plan_parse(PLAN, strlen(PLAN), &plan));
    tc_poll_t p;
    poll_run_t r = {0};
    tc_poll_init(&p, &plan);
    tc_poll_reset(&p, 0);
    poll_until(&p, &r, 10000, false);
    CHECK(r.seen[TC_POLL_NOTE_DROPPED] == 1 && r.last.index == 2 && p.dropped[2]); /* never answered: removed */
    CHECK(p.answered[0] && p.answered[1] && !p.answered[2] && p.pauses == 0);

    /* The engine computer goes silent for 13 s: both requests that answered are paused, none is removed. */
    memset(r.asked, 0, sizeof(r.asked));
    poll_until(&p, &r, 23000, true);
    CHECK(r.seen[TC_POLL_NOTE_PAUSED] == 2 && r.seen[TC_POLL_NOTE_DROPPED] == 1 && p.pauses == 2);
    CHECK(p.paused[0] && p.paused[1] && !p.dropped[0] && !p.dropped[1]);
    CHECK(r.asked[0] == 6 && r.asked[1] <= 6 && r.asked[2] == 0); /* 5 silences, then one request per 10 s */

    /* It speaks again: each request goes back to its period at its first answer, within 10 s. */
    memset(r.asked, 0, sizeof(r.asked));
    poll_until(&p, &r, 33100, false);
    CHECK(r.seen[TC_POLL_NOTE_RESUMED] == 2 && !p.paused[0] && !p.paused[1] && p.misses[0] == 0);
    uint16_t type = 0;
    uint8_t payload[TC_POLL_NOTE_EVENT_MAX];
    CHECK(tc_poll_note_event(&p, &r.last, &type, payload) == 5 && type == TC_EV_POLL_RESUMED);
    CHECK(payload[0] == plan.entries[r.last.index].service && r.last.count >= 6 && payload[3] == r.last.count);
    unsigned before = r.asked[0];
    poll_until(&p, &r, 35100, false);
    CHECK(r.asked[0] - before == 4); /* its 500 ms period again */

    /* A paused request with a period above 10 s waits for its period. */
    CHECK(parse_with("req 22 2806 1000", "req 22 2806 30000", &plan));
    tc_poll_set_plan(&p, &plan);
    CHECK(p.pauses == 2 && p.answers > 0); /* another list: the counters go on */
    tc_poll_reset(&p, r.now);
    CHECK(!p.answered[0] && !p.paused[0]);
    poll_until(&p, &r, r.now + 1000, false);
    memset(r.asked, 0, sizeof(r.asked));
    uint64_t silent_from = r.now;
    poll_until(&p, &r, silent_from + 200000, true);
    CHECK(p.paused[1] && r.asked[1] >= 6 && r.asked[1] <= 7); /* 5 silences 30 s apart, then every 30 s still */
    CHECK(r.asked[0] >= 5 + 19 && r.asked[0] <= 5 + 20);

    /* Silent for a very long time: the count of silences saturates, the pause is noted once. */
    unsigned paused_notes = r.seen[TC_POLL_NOTE_PAUSED];
    p.misses[0] = UINT16_MAX - 1;
    poll_until(&p, &r, r.now + 30000, true);
    CHECK(p.misses[0] == UINT16_MAX && r.seen[TC_POLL_NOTE_PAUSED] == paused_notes);
    /* A refusal while paused leaves the request paused, at the long interval. */
    tc_frame_t out;
    while (!tc_poll_next(&p, r.now, &out, NULL) || p.outstanding != 0) {
        r.now++;
    }
    tc_poll_sent(&p, true, r.now, NULL);
    answer(&p, "037F012255555555", r.now + 5, NULL);
    CHECK(p.paused[0] && p.due[0] == r.now + 5 + TC_POLL_PAUSE_MS);
}

static void test_poll_unsent(void)
{
    tc_poll_plan_t plan;
    CHECK(tc_poll_plan_parse(PLAN, strlen(PLAN), &plan));
    tc_poll_t p;
    tc_frame_t out;
    tc_poll_note_t note;
    uint16_t type = 0;
    uint8_t payload[TC_POLL_NOTE_EVENT_MAX];
    tc_poll_init(&p, &plan);
    tc_poll_reset(&p, 0);
    tc_poll_sent(&p, false, 0, &note); /* nothing was asked: ignored */
    CHECK(note.kind == TC_POLL_NOTE_NONE && tc_poll_note_event(&p, &note, &type, payload) == 0 && p.unsent == 0);

    /* The CAN driver refuses every request for 3 s: no silence is counted, nothing is removed nor paused. */
    unsigned unsent_notes = 0;
    uint64_t now = 0;
    for (; now < 3000; now++) {
        if (tc_poll_next(&p, now, &out, &note)) {
            CHECK(note.kind == TC_POLL_NOTE_NONE);
            tc_poll_sent(&p, false, now, &note);
            CHECK(p.outstanding == -1 && !tc_poll_next(&p, now + TC_POLL_UNSENT_HOLD_MS - 1, &out, NULL));
            if (note.kind == TC_POLL_NOTE_UNSENT) {
                unsent_notes++;
                CHECK(tc_poll_note_event(&p, &note, &type, payload) == 3 && type == TC_EV_POLL_UNSENT &&
                      payload[0] == 0x01 && payload[1] == 0x00 && payload[2] == 0x0C);
            }
        }
    }
    CHECK(unsent_notes == 1 && p.unsent == 6 && p.requests == 0 && p.timeouts == 0); /* one try per 500 ms */
    CHECK(p.misses[0] == 0 && p.misses[1] == 0 && p.misses[2] == 0 && !p.dropped[2] && p.pauses == 0);

    /* The driver takes requests again: noted once, with the number refused. */
    CHECK(tc_poll_next(&p, now, &out, &note));
    tc_poll_sent(&p, true, now, &note);
    CHECK(note.kind == TC_POLL_NOTE_SENT_AGAIN && note.count == 6 && p.requests == 1 && p.outstanding >= 0);
    CHECK(tc_poll_note_event(&p, &note, &type, payload) == 5 && type == TC_EV_POLL_SENT_AGAIN && payload[3] == 6 &&
          payload[4] == 0);
    note.count = 0x12345;
    CHECK(tc_poll_note_event(&p, &note, &type, payload) == 5 && payload[3] == 0xFF && payload[4] == 0xFF);
    answer(&p, p.outstanding == 0 ? "04410C1A2B555555" : "05622806012C5555", now + 5, &note);
    CHECK(note.kind == TC_POLL_NOTE_NONE);
    now += 60;
    CHECK(tc_poll_next(&p, now, &out, &note));
    tc_poll_sent(&p, true, now, &note);
    CHECK(note.kind == TC_POLL_NOTE_NONE);

    /* Events of the other notes. */
    note = (tc_poll_note_t){.kind = TC_POLL_NOTE_DROPPED, .index = 1};
    CHECK(tc_poll_note_event(&p, &note, &type, payload) == 3 && type == TC_EV_SIGNAL_DROPPED && payload[0] == 0x22 &&
          payload[1] == 0x28 && payload[2] == 0x06);
    note.kind = TC_POLL_NOTE_PAUSED;
    CHECK(tc_poll_note_event(&p, &note, &type, payload) == 3 && type == TC_EV_POLL_PAUSED);

    /* A trip that ends while the driver refuses: the next trip starts its own count. */
    now += 60;
    tc_poll_reset(&p, now);
    CHECK(tc_poll_next(&p, now, &out, &note));
    tc_poll_sent(&p, false, now, &note);
    CHECK(note.kind == TC_POLL_NOTE_UNSENT && p.unsent_run == 1);
    tc_poll_reset(&p, now + 1000);
    CHECK(p.unsent_run == 0 && tc_poll_next(&p, now + 1000, &out, &note));
    tc_poll_sent(&p, false, now + 1000, &note);
    CHECK(note.kind == TC_POLL_NOTE_UNSENT); /* noted again: a new run of refusals */
    CHECK(tc_poll_next(&p, now + 1000 + TC_POLL_UNSENT_HOLD_MS, &out, &note));
    tc_poll_sent(&p, true, now + 1000 + TC_POLL_UNSENT_HOLD_MS, &note);
    CHECK(note.kind == TC_POLL_NOTE_SENT_AGAIN && note.count == 1);
}

static void test_poll_plan_settings(void)
{
    /* No padding, to 0x7DF, answers from 0x7E9, 100 ms between two requests, 30 ms to answer. */
    tc_poll_plan_t plan;
    CHECK(parse_with("ecu 7E0 7E8 55\ntiming 50 200", "ecu 7DF 7E9 -\ntiming 100 30", &plan));
    tc_poll_t p;
    tc_frame_t out;
    tc_poll_init(&p, &plan);
    tc_poll_reset(&p, 0);
    CHECK(tc_poll_next(&p, 0, &out, NULL) && out.id == 0x7DF && out.dlc == 3 && out.data[3] == 0 && allowed(&out));
    tc_frame_t from_e8 = reply("04410C1A2B");
    tc_poll_response(&p, &from_e8, 5, NULL);
    CHECK(p.outstanding == 0); /* 0x7E8 is no longer the polled ECU */
    tc_frame_t from_e9 = reply("04410C1A2B");
    from_e9.id = 0x7E9;
    from_e9.dlc = 5;
    tc_poll_response(&p, &from_e9, 5, NULL);
    CHECK(p.answers == 1);
    CHECK(!tc_poll_next(&p, 99, &out, NULL) && tc_poll_next(&p, 100, &out, NULL) && out.dlc == 4);
    tc_frame_t short_reply = reply("0362");
    short_reply.id = 0x7E9;
    short_reply.dlc = 2;
    tc_poll_response(&p, &short_reply, 110, NULL); /* too short: ignored */
    CHECK(p.outstanding == 1 && !tc_poll_next(&p, 129, &out, NULL) && p.timeouts == 0);
    tc_poll_next(&p, 130, &out, NULL); /* 30 ms without an answer: counted */
    CHECK(p.timeouts == 1);

    /* List crafted outside the parser: clamped anyway. */
    plan.count = 999;
    plan.min_interval_ms = 0;
    tc_poll_init(&p, &plan);
    CHECK(p.plan.count == TC_POLL_MAX && p.plan.min_interval_ms == TC_POLL_MIN_INTERVAL_MS);
}

static void test_generated_tables(void)
{
    tc_poll_plan_t plan;
    static const char text[] = TC_POLL_PLAN_DEFAULT;
    CHECK(sizeof(text) <= TC_POLL_PLAN_MAX_TEXT && tc_poll_plan_parse(text, strlen(text), &plan));
    CHECK(plan.count > 0 && plan.engine.can_id == 0x186);
    tc_poll_t p;
    tc_frame_t out;
    tc_poll_init(&p, &plan);
    tc_poll_reset(&p, 0);
    uint64_t now = 0;
    for (size_t i = 0; i < p.plan.count; i++, now += plan.timeout_ms + TC_POLL_MIN_INTERVAL_MS) { /* each one unanswered */
        CHECK(tc_poll_next(&p, now, &out, NULL) && allowed(&out)); /* every request goes through the bridge guard */
    }
}

int main(void)
{
    test_encoding();
    test_captures();
    test_engine_gate();
    test_time_anchor();
    test_plan_parse();
    test_poll();
    test_poll_pause();
    test_poll_unsent();
    test_poll_plan_settings();
    test_generated_tables();
    test_pick_network();
    test_probe_next();
    test_net_decisions();
    test_parse_time();
    test_scan_decisions();
    test_relay_follow();
    test_ssid_json();
    test_sleep_hold();
    test_hold_between();
    test_stop_scenarios();
    test_reset_reason();
    test_archive_ack();
    test_led_rgb();
    test_led_reference();
    test_machine_states();
    test_scheduled_wake();
    test_usb();
    test_host_gone();
    test_sleep_voltage();
    test_sleep_states();
    test_sleep_bus_wake();
    test_sleep_report();
    test_sleep_chip();
    printf("%d checks, %d failure(s)\n", checks, failures);
    return failures ? 1 : 0;
}
