/* The board's state machine: see tripstate.h. */
#include "tripstate.h"

#include <string.h>

#define LED_LEVEL 200u /* out of 255: wican-fw level */
#define LED_FAST_HALF_MS 100u
#define LED_UPDATE_HALF_MS 500u
#define LED_FLASH_PERIOD_MS 2000u
#define LED_FLASH_ON_MS 100u

static const char *const NAMES[TST_COUNT] = {
    [TST_SLEEP] = "sleep",           [TST_BRIDGE] = "bridge",   [TST_FAULT] = "fault",
    [TST_UPDATING] = "updating",     [TST_CAPTURE] = "capture", [TST_SENDING] = "sending",
    [TST_SEND_FAILED] = "send_failed", [TST_SCHEDULED] = "scheduled", [TST_IDLE] = "idle",
};

tst_state_t tst_state(const tst_view_t *v)
{
    if (v->asleep) {
        return TST_SLEEP;
    }
    if (v->bridge) {
        return TST_BRIDGE;
    }
    if (v->fault) {
        return TST_FAULT;
    }
    if (v->updating && !v->capturing) {
        return TST_UPDATING; /* an installed image waits for the end of a capture to restart: the capture shows */
    }
    if (v->net == TN_LED_SENDING) {
        return TST_SENDING; /* also while a capture starts: the upload ends its current request first */
    }
    if (v->capturing) {
        return TST_CAPTURE;
    }
    if (v->send_failed && v->net == TN_LED_WAITING) {
        return TST_SEND_FAILED;
    }
    return v->scheduled ? TST_SCHEDULED : TST_IDLE;
}

const char *tst_name(tst_state_t s)
{
    return s < TST_COUNT ? NAMES[s] : "unknown";
}

tn_rgb_t tst_led(tst_state_t s, tn_led_t net, uint32_t now_ms)
{
    static const tn_rgb_t off = {0, 0, 0}, red = {LED_LEVEL, 0, 0}, green = {0, LED_LEVEL, 0},
                          blue = {0, 0, LED_LEVEL}, magenta = {LED_LEVEL, 0, LED_LEVEL},
                          white = {LED_LEVEL, LED_LEVEL, LED_LEVEL};
    tn_rgb_t data = net == TN_LED_SYNCED ? green : magenta;
    bool flash = now_ms % LED_FLASH_PERIOD_MS < LED_FLASH_ON_MS;
    switch (s) {
    case TST_BRIDGE:
        return blue;
    case TST_FAULT:
        return red;
    case TST_UPDATING:
        return now_ms / LED_UPDATE_HALF_MS % 2u == 0 ? white : off;
    case TST_CAPTURE:
        return data;
    case TST_SENDING:
        return now_ms / LED_FAST_HALF_MS % 2u == 0 ? magenta : off;
    case TST_SEND_FAILED:
        return flash ? red : off;
    case TST_SCHEDULED:
    case TST_IDLE:
        return flash ? data : off;
    default:
        return off;
    }
}

void tst_init(tst_t *m, bool scheduled)
{
    memset(m, 0, sizeof(*m));
    ts_init(&m->sleep);
    m->scheduled = scheduled;
}

bool tst_scheduled(const tst_t *m)
{
    return m->scheduled;
}

void tst_force_sleep(tst_t *m)
{
    m->sleep.forced = true;
}

bool tst_hold_session(bool image_waiting, uint32_t unsent)
{
    return unsent > 0 || image_waiting;
}

bool tst_hold_between(uint32_t unsent, bool reached)
{
    return unsent > 0 && reached;
}

static ts_action_t enter_sleep(tst_t *m, uint32_t battery_mv, ts_why_t why, uint64_t now_ms)
{
    ts_enter_sleep(&m->sleep, battery_mv, why, now_ms);
    return TS_ENTER_SLEEP;
}

/* Awake: the bus-silence rule, the battery guard, a host on the USB, XS, the hold and its limit. */
static ts_action_t awake_step(tst_t *m, const tst_inputs_t *in, uint64_t now_ms)
{
    ts_t *s = &m->sleep;
    bool forced = s->forced;
    s->forced = false;
    if (in->bus) {
        m->scheduled = false; /* the car woke up meanwhile: an ordinary wake-up from now on */
    }
    if (forced) {
        return enter_sleep(m, in->battery_mv, TS_WHY_FORCED, now_ms);
    }
    if (in->battery_mv >= TS_GUARD_MV) {
        s->low = false;
    } else if (!s->low) {
        s->low = true;
        s->low_since_ms = now_ms;
    } else if (now_ms - s->low_since_ms >= TS_SLEEP_DELAY_MS) {
        return enter_sleep(m, in->battery_mv, TS_WHY_GUARD, now_ms); /* host or not: the battery first */
    }
    if (in->host) {
        s->state = TS_NORMAL; /* a host on the USB: the bus delay starts over when it leaves */
        return TS_NONE;
    }
    if (in->bus) {
        s->state = TS_NORMAL;
        return TS_NONE;
    }
    if (m->scheduled && in->net_done && !in->hold) {
        return enter_sleep(m, in->battery_mv, TS_WHY_DONE, now_ms); /* nothing left to do on this wake-up */
    }
    if (s->state == TS_NORMAL) {
        s->state = TS_QUIET;
        s->since_ms = now_ms;
        return TS_NONE;
    }
    uint64_t quiet_ms = now_ms - s->since_ms;
    if (quiet_ms >= TS_SLEEP_DELAY_MS && !(in->hold && quiet_ms < (uint64_t)TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS)) {
        return enter_sleep(m, in->battery_mv, TS_WHY_SILENCE, now_ms);
    }
    return TS_NONE;
}

ts_action_t tst_step(tst_t *m, const tst_inputs_t *in, uint64_t now_ms)
{
    m->sleep.hold = in->hold;
    switch (m->sleep.state) {
    case TS_NORMAL:
    case TS_QUIET:
        return awake_step(m, in, now_ms);
    case TS_SLEEPING:
    case TS_WAKE_PENDING:
        return ts_asleep_step(&m->sleep, in->battery_mv, now_ms);
    default:
        return TS_NONE;
    }
}
