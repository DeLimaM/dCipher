/*
 * WiCAN Pro sleep, in plain C (also built on the host). Hardware side and OBD chip handling ported from
 * light_sleep_task, sleep_mode.c of wican-fw v4.52p (© 2022 Meatpi Electronics, GPL-3.0 or later).
 *
 * The CAN bus decides, not the battery voltage: the engine computer drives the alternator and can hold the battery at
 * about 12 V for minutes with the engine running, so a voltage threshold says nothing about a trip.
 * - Awake: the board's state machine decides when to sleep (tst_step, tripstate.h), with the delays below; it enters
 *   sleep through ts_enter_sleep.
 * - Asleep (ts_asleep_step): the transceiver in standby signals bus activity on RXD (the caller wakes on it,
 *   ts_bus_wake); the voltage is the fallback, above TS_WAKE_MV for TS_WAKE_CONFIRM_MS, once it has been seen below it
 *   during this sleep (a charger on the battery would otherwise restart the board at every nap). After
 *   TS_SCHEDULED_MS asleep, the board wakes on its own to look for an update and send what is left, unless the battery
 *   is below TS_SCHEDULED_MIN_MV or the battery guard put it to sleep.
 * Description: firmware/sleep.md.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define TS_WAKE_MV 13200u         /* fallback wake-up: wican-fw sleep_volt (13.1 V) + 0.1 V */
#define TS_GUARD_MV 11500u        /* below the 11.7 V the engine computer can hold with the engine running */
#define TS_SLEEP_DELAY_MS 300000u /* wican-fw sleep_time: 5 min */
#define TS_WAKE_CONFIRM_MS 1000u  /* voltage stable before restarting */
/* Hold (tst_inputs_t.hold): sleep delayed by this much at most, 15 min of silent bus in all. The archive left to send goes at
 * 30 to 100 KB/s, and an image waits for the end of the capture, then installs in under 20 s. */
#define TS_HOLD_MAX_MS 600000u
#define TS_READ_PERIOD_MS 3000u   /* voltage and bus activity read, awake */
#define TS_NAP_MS 2000u           /* length of a light sleep, asleep */
#define TS_CHIP_RETRIES 6u        /* OBD chip found awake: new sleep requests before giving up */
/* Scheduled wake-up: every 6 h asleep, above 12.2 V (a battery about half charged, at rest). */
#define TS_SCHEDULED_MS (6u * 3600u * 1000u)
#define TS_SCHEDULED_MIN_MV 12200u
/* Bus wake-ups in a row with no frame received afterwards: beyond, RXD is not trusted and only the voltage wakes the
 * board, until a frame is received again. */
#define TS_IDLE_BUS_WAKES_MAX 2u

typedef enum { TS_NORMAL, TS_QUIET, TS_SLEEPING, TS_WAKE_PENDING } ts_state_t;
typedef enum { TS_NONE, TS_ENTER_SLEEP, TS_WAKE, TS_WAKE_SCHEDULED } ts_action_t;

/* Why the board went to sleep (tripwake.h); TS_WHY_AWAKE before it does. */
typedef enum { TS_WHY_AWAKE, TS_WHY_SILENCE, TS_WHY_DONE, TS_WHY_GUARD, TS_WHY_FORCED, TS_WHY_COUNT } ts_why_t;

typedef enum { TS_CHIP_KEEP, TS_CHIP_RETRY, TS_CHIP_GIVE_UP } ts_chip_action_t;

typedef struct {
    ts_state_t state;
    uint64_t since_ms;     /* TS_QUIET: bus silent since; TS_WAKE_PENDING: voltage up since */
    uint64_t asleep_ms;    /* TS_SLEEPING, TS_WAKE_PENDING: asleep since */
    uint64_t low_since_ms; /* below TS_GUARD_MV since, when `low` */
    bool low;
    bool forced;
    bool hold;
    bool guard;   /* this sleep comes from the battery guard */
    bool armed;   /* voltage wake-up allowed: seen below TS_WAKE_MV during this sleep */
    bool held;    /* this sleep: the scheduled wake-up was due, held back by a battery below TS_SCHEDULED_MIN_MV */
    ts_why_t why; /* why this sleep started */
} ts_t;

/* Monitoring of the OBD chip during sleep; zero at the start. */
typedef struct {
    uint8_t retries;
    bool given_up;
} ts_chip_t;

void ts_init(ts_t *s);
/* Sleep starts now (TS_SLEEPING), for `why` (TS_WHY_GUARD: the battery guard decided it); the voltage wake-up is armed
 * if the battery is already below TS_WAKE_MV. */
void ts_enter_sleep(ts_t *s, uint32_t battery_mv, ts_why_t why, uint64_t now_ms);
/* One reading asleep, on each nap: TS_WAKE as long as the voltage holds after its confirmation, TS_WAKE_SCHEDULED once
 * TS_SCHEDULED_MS have passed asleep with the battery at TS_SCHEDULED_MIN_MV or above, not after the battery guard
 * (the caller restarts); TS_NONE otherwise, and in an awake state. */
ts_action_t ts_asleep_step(ts_t *s, uint32_t battery_mv, uint64_t now_ms);
/* Wake on bus activity during the sleep just entered: not after the battery guard (the bus may still be talking),
 * nor after TS_IDLE_BUS_WAKES_MAX bus wake-ups in a row without a frame (RXD stuck low). An RXD already low in standby
 * is activity: the first nap ends at once. */
bool ts_bus_wake(const ts_t *s, uint32_t idle_bus_wakes);

/* Report of the previous sleep, sent to the NAS with the status (sleep_mode.c). */
typedef struct {
    uint8_t reason;    /* 1: voltage back up, 2: bus activity, 3: scheduled, 0: none (forced restart, power cut) */
    bool bus_armed;    /* wake-up on bus activity armed */
    bool rxd_low;      /* RXD already low once the transceiver was in standby */
    bool guard;        /* sleep from the battery guard */
    bool forced;       /* XS */
    uint32_t naps;     /* 2 s naps before the wake-up */
    uint32_t enter_mv; /* voltage when falling asleep */
    uint32_t wake_mv;  /* last voltage read asleep */
    uint32_t idle;     /* bus wake-ups in a row without a frame, this boot included */
} ts_report_t;

/* `,"sleep":{…}` with the fields of ts_report_t. 0 if `size` is not enough. */
size_t ts_report_json(char *out, size_t size, const ts_report_t *r);
/* Battery voltage from calibrated reads of GPIO4 (620 k / 62 k divider + follower): average × 11, + 0.1 V, rounded
 * to a tenth, like read_ss_adc_voltage. 0 if no reading. */
uint32_t ts_battery_mv(uint32_t sum_adc_mv, uint32_t samples);
/* OBD chip read again on each light sleep wake-up, as in wican-fw. Asleep: nothing to do, the count starts over.
 * Awake: TS_CHIP_RETRY (put it back to sleep), TS_CHIP_RETRIES times in a row at most, then TS_CHIP_GIVE_UP, returned
 * only once (the caller puts it in reset; wican-fw restarts). After giving up: nothing more. */
ts_chip_action_t ts_chip_step(ts_chip_t *c, bool asleep);
