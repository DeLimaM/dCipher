/* Veille du WiCAN Pro : voir tripsleep.h (d'après sleep_mode.c de wican-fw v4.52p, © 2022 Meatpi Electronics, GPL-3.0). */
#include "tripsleep.h"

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

ts_action_t ts_step(ts_t *s, uint32_t battery_mv, bool host, uint64_t now_ms)
{
    const uint32_t wake_mv = TS_SLEEP_MV + TS_WAKE_DELTA_MV;
    bool forced = s->forced;
    s->forced = false;
    switch (s->state) {
    case TS_NORMAL:
    case TS_LOW_VOLTAGE:
        if (forced && battery_mv < wake_mv) {
            s->state = TS_SLEEPING;
            return TS_ENTER_SLEEP;
        }
        if (host || battery_mv >= (s->state == TS_NORMAL ? TS_SLEEP_MV : wake_mv)) {
            s->state = TS_NORMAL; /* tension remontée, ou ordinateur branché : le délai repartira de zéro */
            return TS_NONE;
        }
        if (s->state == TS_NORMAL) {
            s->state = TS_LOW_VOLTAGE;
            s->since_ms = now_ms;
            return TS_NONE;
        }
        if (now_ms - s->since_ms >= TS_SLEEP_DELAY_MS) {
            s->state = TS_SLEEPING;
            return TS_ENTER_SLEEP;
        }
        return TS_NONE;
    case TS_SLEEPING:
        if (battery_mv >= wake_mv) {
            s->state = TS_WAKE_PENDING;
            s->since_ms = now_ms;
        }
        return TS_NONE;
    case TS_WAKE_PENDING:
        if (battery_mv < wake_mv) {
            s->state = TS_SLEEPING; /* retombée : on se rendort */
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
    /* (moyenne × 11 / 1000 + 0,1) V arrondi au dixième, en entiers : (Σ × 11 + 100 n + 50 n) / (100 n) × 100 mV */
    uint64_t n = samples;
    uint64_t tenths = ((uint64_t)sum_adc_mv * 11u + 150u * n) / (100u * n);
    return (uint32_t)(tenths * 100u);
}
