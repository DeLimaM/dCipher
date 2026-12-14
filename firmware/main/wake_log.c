/* Log of the board's wake-ups: see wake_log.h and tripwake.h. */
#include "wake_log.h"

#include <stdbool.h>
#include <stdio.h>

#include "esp_attr.h"
#include "sleep_mode.h"

/* RTC memory survives the restart that ends each sleep, not a power cut (tw_open starts over on a cold boot). */
static RTC_NOINIT_ATTR tw_log_t s_log;
static tw_record_t *s_current; /* NULL until wake_log_open: the bridge does not touch the log */

void wake_log_open(uint32_t boot, const char *reset)
{
    tw_record_t r = {.boot = boot};
    snprintf(r.reset, sizeof(r.reset), "%s", reset);
    sleep_mode_fill_wake(&r);
    tw_open(&s_log, &r);
    s_current = tw_current(&s_log);
}

void wake_log_net(tw_net_t net)
{
    if (s_current != NULL) {
        tw_note_net(s_current, net);
    }
}

static uint32_t clamp_ms(uint64_t ms)
{
    return ms > UINT32_MAX ? UINT32_MAX : (uint32_t)ms;
}

void wake_log_awake(uint32_t captures, uint64_t uptime_ms)
{
    if (s_current != NULL) {
        s_current->captures = captures > UINT16_MAX ? UINT16_MAX : (uint16_t)captures;
        s_current->awake_ms = clamp_ms(uptime_ms);
    }
}

void wake_log_slept(ts_why_t why, uint64_t uptime_ms)
{
    if (s_current != NULL) {
        s_current->slept = (uint8_t)why;
        s_current->awake_ms = clamp_ms(uptime_ms);
    }
}

size_t wake_log_json(char *out, size_t size)
{
    return tw_json(&s_log, out, size);
}

void wake_log_ack(const char *reply)
{
    uint32_t seq;
    if (s_current != NULL && tw_parse_ack(reply, &seq)) {
        tw_ack(&s_log, seq);
    }
}
