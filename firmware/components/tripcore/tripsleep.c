/* WiCAN Pro sleep: see tripsleep.h (hardware side after wican-fw v4.52p sleep_mode.c, © 2022 Meatpi Electronics,
 * GPL-3.0). */
#include "tripsleep.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

void ts_init(ts_t *s)
{
    memset(s, 0, sizeof(*s));
    s->state = TS_NORMAL;
}

void ts_force_sleep(ts_t *s)
{
    s->forced = true;
}

void ts_hold(ts_t *s, bool hold)
{
    s->hold = hold;
}

static ts_action_t enter_sleep(ts_t *s, uint32_t battery_mv, bool guard)
{
    s->state = TS_SLEEPING;
    s->guard = guard;
    s->armed = battery_mv < TS_WAKE_MV;
    return TS_ENTER_SLEEP;
}

ts_action_t ts_step(ts_t *s, uint32_t battery_mv, bool bus, bool host, uint64_t now_ms)
{
    bool forced = s->forced;
    s->forced = false;
    switch (s->state) {
    case TS_NORMAL:
    case TS_QUIET:
        if (forced) {
            return enter_sleep(s, battery_mv, false);
        }
        if (battery_mv >= TS_GUARD_MV) {
            s->low = false;
        } else if (!s->low) {
            s->low = true;
            s->low_since_ms = now_ms;
        } else if (now_ms - s->low_since_ms >= TS_SLEEP_DELAY_MS) {
            return enter_sleep(s, battery_mv, true); /* host or not: the battery first */
        }
        if (host) {
            s->state = TS_NORMAL; /* a host on the USB: the bus delay starts over when it leaves */
            return TS_NONE;
        }
        if (bus) {
            s->state = TS_NORMAL;
            return TS_NONE;
        }
        if (s->state == TS_NORMAL) {
            s->state = TS_QUIET;
            s->since_ms = now_ms;
            return TS_NONE;
        }
        uint64_t quiet_ms = now_ms - s->since_ms;
        if (quiet_ms >= TS_SLEEP_DELAY_MS && !(s->hold && quiet_ms < (uint64_t)TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS)) {
            return enter_sleep(s, battery_mv, false);
        }
        return TS_NONE;
    case TS_SLEEPING:
        if (battery_mv < TS_WAKE_MV) {
            s->armed = true;
        } else if (s->armed) {
            s->state = TS_WAKE_PENDING;
            s->since_ms = now_ms;
        }
        return TS_NONE;
    case TS_WAKE_PENDING:
        if (battery_mv < TS_WAKE_MV) {
            s->state = TS_SLEEPING; /* dropped again: back to sleep */
            return TS_NONE;
        }
        if (now_ms - s->since_ms >= TS_WAKE_CONFIRM_MS) {
            return TS_WAKE;
        }
        return TS_NONE;
    default:
        return TS_NONE;
    }
}

bool ts_bus_wake(const ts_t *s, uint32_t idle_bus_wakes)
{
    return !s->guard && idle_bus_wakes < TS_IDLE_BUS_WAKES_MAX;
}

size_t ts_report_json(char *out, size_t size, const ts_report_t *r)
{
    int n = snprintf(out, size,
                     ",\"sleep\":{\"reason\":%u,\"bus_armed\":%s,\"rxd_low\":%s,\"guard\":%s,\"forced\":%s,"
                     "\"naps\":%" PRIu32 ",\"enter_mv\":%" PRIu32 ",\"wake_mv\":%" PRIu32 ",\"idle\":%" PRIu32 "}",
                     (unsigned)r->reason, r->bus_armed ? "true" : "false", r->rxd_low ? "true" : "false",
                     r->guard ? "true" : "false", r->forced ? "true" : "false", r->naps, r->enter_mv, r->wake_mv,
                     r->idle);
    return n < 0 || (size_t)n >= size ? 0 : (size_t)n;
}

ts_chip_action_t ts_chip_step(ts_chip_t *c, bool asleep)
{
    if (c->given_up) {
        return TS_CHIP_KEEP;
    }
    if (asleep) {
        c->retries = 0;
        return TS_CHIP_KEEP;
    }
    if (c->retries < TS_CHIP_RETRIES) {
        c->retries++;
        return TS_CHIP_RETRY;
    }
    c->given_up = true;
    return TS_CHIP_GIVE_UP;
}

uint32_t ts_battery_mv(uint32_t sum_adc_mv, uint32_t samples)
{
    if (samples == 0) {
        return 0;
    }
    /* (average × 11 / 1000 + 0.1) V rounded to a tenth, in integers: (Σ × 11 + 100 n + 50 n) / (100 n) × 100 mV */
    uint64_t n = samples;
    uint64_t tenths = ((uint64_t)sum_adc_mv * 11u + 150u * n) / (100u * n);
    return (uint32_t)(tenths * 100u);
}
