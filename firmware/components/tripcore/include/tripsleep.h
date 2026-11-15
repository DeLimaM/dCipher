/*
 * WiCAN Pro sleep, in plain C (also built on the host). State machine of light_sleep_task, sleep_mode.c from
 * wican-fw v4.52p (© 2022 Meatpi Electronics, GPL-3.0 or later), with its factory settings: below 13.1 V for 5 min,
 * the board goes to sleep; above 13.2 V for 1 s, it restarts. Deliberate difference: a computer plugged into USB
 * prevents sleep (laptop session, ignition on and engine off). No periodic wake-up (disabled at the factory).
 * Description: firmware/sleep.md.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#define TS_SLEEP_MV 13100u        /* factory sleep_volt */
#define TS_WAKE_DELTA_MV 100u     /* wake-up at sleep_volt + 0.1 V: wakeup_volt (13.5) is not read in 4.52p */
#define TS_SLEEP_DELAY_MS 300000u /* factory sleep_time: 5 min */
#define TS_WAKE_CONFIRM_MS 1000u  /* voltage stable before restarting */
#define TS_READ_PERIOD_MS 3000u   /* voltage read, awake */
#define TS_NAP_MS 2000u           /* length of a light sleep, asleep */
#define TS_CHIP_RETRIES 6u        /* OBD chip found awake: new sleep requests before giving up */

typedef enum { TS_NORMAL, TS_LOW_VOLTAGE, TS_SLEEPING, TS_WAKE_PENDING } ts_state_t;
typedef enum { TS_NONE, TS_ENTER_SLEEP, TS_WAKE } ts_action_t;

typedef enum { TS_CHIP_KEEP, TS_CHIP_RETRY, TS_CHIP_GIVE_UP } ts_chip_action_t;

typedef struct {
    ts_state_t state;
    uint64_t since_ms;
    bool forced;
} ts_t;

/* Monitoring of the OBD chip during sleep; zero at the start. */
typedef struct {
    uint8_t retries;
    bool given_up;
} ts_chip_t;

void ts_init(ts_t *s);
/* One voltage reading (ts_battery_mv). host: computer plugged in, sleep waits for it to leave. TS_ENTER_SLEEP is
 * returned only once, on the transition; TS_WAKE as long as the voltage holds (the caller restarts). */
ts_action_t ts_step(ts_t *s, uint32_t battery_mv, bool host, uint64_t now_ms);
/* Forces sleep (XS command, tests): returns TS_ENTER_SLEEP on the next ts_step, unless the voltage is already above
 * the wake-up threshold, which would restart right away. */
void ts_force_sleep(ts_t *s);
/* Battery voltage from calibrated reads of GPIO4 (620 k / 62 k divider + follower): average × 11, + 0.1 V, rounded
 * to a tenth, like read_ss_adc_voltage. 0 if no reading. */
uint32_t ts_battery_mv(uint32_t sum_adc_mv, uint32_t samples);
/* OBD chip read again on each light sleep wake-up, as in wican-fw. Asleep: nothing to do, the count starts over.
 * Awake: TS_CHIP_RETRY (put it back to sleep), TS_CHIP_RETRIES times in a row at most, then TS_CHIP_GIVE_UP, returned
 * only once (the caller puts it in reset; wican-fw restarts). After giving up: nothing more. */
ts_chip_action_t ts_chip_step(ts_chip_t *c, bool asleep);
