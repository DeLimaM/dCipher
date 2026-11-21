/*
 * WiCAN Pro sleep. Port of light_sleep_task (main/sleep_mode.c) and elm327_sleep (main/elm327.c) from wican-fw
 * v4.52p, © 2022 Meatpi Electronics (Ali Slim), GNU GPL v3 or later. The rule is in tripsleep.c.
 *
 * Awake: voltage read every 3 s. Below 13.1 V for 5 min, with no computer on USB: the current mode tidies up,
 * transceiver in standby, LED off, OBD chip asleep (STSLEEP0), then 2 s light sleeps in a loop, voltage read again on
 * each wake-up. Above 13.2 V for 1 s: restart, which redoes everything from the start.
 *
 * OBD chip: its state pin is 1 when it sleeps (board.c). Read again on each light sleep wake-up, as in wican-fw:
 * found awake (its VCHG WAKE is active: a voltage change can wake it), it is put back to sleep, six times in a row at
 * most.
 *
 * Difference from wican-fw: after those six attempts, the chip is put in reset and the board keeps sleeping, instead
 * of restarting (and staying awake 5 min). Here, the voltage wakes the board, not the chip.
 */
#include "sleep_mode.h"

#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>

#include "board.h"
#include "driver/usb_serial_jtag.h"
#include "esp_attr.h"
#include "esp_sleep.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "tripsleep.h"

#define REPORT_MAGIC 0x534C5032u /* "SLP2" */
#define REASON_NONE 0u
#define REASON_VOLTAGE 1u /* voltage back up */

/* Report of the last sleep, read by XV after the restart: RTC memory survives a software reset, not a power cut
 * (arbitrary content on a cold boot, hence the magic value). */
typedef struct {
    uint32_t magic;
    uint32_t enter_mv;
    uint32_t wake_mv;
    uint32_t naps;
    uint8_t obd; /* at the last check. 1: asleep; 0: awake or no "OK"; 2: given up, held in reset */
    uint8_t forced;
    uint8_t reason;
    int16_t asleep_ms; /* first sleep: delay after STSLEEP0, ms; -1: not asleep */
    uint32_t resleeps; /* sleep requests repeated during sleep */
    uint32_t woke_nap; /* first nap in which it was found awake (0: never) */
    char rsp[20];      /* answer to the first STSLEEP0 */
} sleep_report_t;

static RTC_NOINIT_ATTR sleep_report_t s_report;
static sleep_report_t s_previous;
static atomic_uint s_last_mv;
static atomic_uint s_state;
static atomic_bool s_force;
static atomic_bool s_hold;
static bool s_started;

static sleep_prepare_t s_prepare;

static uint64_t now_ms(void)
{
    return (uint64_t)(esp_timer_get_time() / 1000);
}

static void restart(uint8_t reason)
{
    s_report.reason = reason;
    esp_restart();
}

static void sleep_task(void *arg)
{
    (void)arg;
    ts_t ts;
    ts_init(&ts);
    uint32_t mv = 0;
    bool forced = false;
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(TS_READ_PERIOD_MS));
        if (atomic_exchange(&s_force, false)) {
            ts_force_sleep(&ts);
            forced = true;
        }
        if (!board_battery_mv(&mv)) {
            continue;
        }
        atomic_store(&s_last_mv, mv);
        ts_hold(&ts, atomic_load(&s_hold));
        ts_action_t action = ts_step(&ts, mv, usb_serial_jtag_is_connected(), now_ms());
        atomic_store(&s_state, (unsigned)ts.state);
        if (action == TS_ENTER_SLEEP) {
            break;
        }
        forced = false;
    }

    s_report = (sleep_report_t){.magic = REPORT_MAGIC, .enter_mv = mv, .forced = forced};
    if (s_prepare != NULL) {
        s_prepare();
    }
    board_transceiver(false); /* STB at 1 */
    board_led_rgb(0, 0, 0);
    ts_chip_t chip = {0};
    s_report.asleep_ms = (int16_t)board_obd_chip_sleep();
    board_obd_chip_last(s_report.rsp, sizeof(s_report.rsp));
    s_report.obd = board_obd_chip_asleep();
    for (;;) {
        esp_sleep_enable_timer_wakeup((uint64_t)TS_NAP_MS * 1000u);
        esp_light_sleep_start();
        s_report.naps++;
        if (board_battery_mv(&mv)) {
            atomic_store(&s_last_mv, mv);
            s_report.wake_mv = mv;
            if (ts_step(&ts, mv, false, now_ms()) == TS_WAKE) {
                restart(REASON_VOLTAGE);
            }
            atomic_store(&s_state, (unsigned)ts.state);
        }
        if (ts.state != TS_SLEEPING) {
            continue; /* voltage back up: the restart follows, the chip waits */
        }
        switch (ts_chip_step(&chip, board_obd_chip_asleep())) {
        case TS_CHIP_RETRY:
            if (s_report.woke_nap == 0) {
                s_report.woke_nap = s_report.naps;
            }
            s_report.resleeps++;
            board_obd_chip_sleep();
            break;
        case TS_CHIP_GIVE_UP:
            board_obd_chip_reset();
            break;
        default:
            break;
        }
        s_report.obd = chip.given_up ? 2 : board_obd_chip_asleep();
    }
}


void sleep_mode_start(sleep_prepare_t prepare)
{
    if (s_report.magic == REPORT_MAGIC) {
        s_previous = s_report;
    }
    s_report.magic = 0;
    s_prepare = prepare;
    s_started = xTaskCreate(sleep_task, "sleep", 4096, NULL, 5, NULL) == pdPASS;
}

bool sleep_mode_woke(void)
{
    /* Before sleep_mode_start, the report is still in s_report; after, in s_previous (s_report reset). */
    const sleep_report_t *r = s_previous.magic == REPORT_MAGIC ? &s_previous : &s_report;
    return r->magic == REPORT_MAGIC && r->reason == REASON_VOLTAGE;
}

void sleep_mode_force(void)
{
    atomic_store(&s_force, true);
}

void sleep_mode_hold(bool hold)
{
    atomic_store(&s_hold, hold);
}

size_t sleep_mode_report(char *out, size_t size)
{
    static const char *const STATES[] = {"normal", "low-voltage", "sleeping", "wake-pending"};
    unsigned state = atomic_load(&s_state);
    int n = snprintf(out, size, "XV %u %s", atomic_load(&s_last_mv),
                     !s_started ? "off" : state < 4 ? STATES[state] : "?");
    if (n < 0 || (size_t)n >= size) {
        return 0;
    }
    int m;
    if (s_previous.magic == REPORT_MAGIC) {
        const sleep_report_t *r = &s_previous;
        m = snprintf(out + n, size - (size_t)n,
                     " last enter %" PRIu32 " wake %" PRIu32 " naps %" PRIu32 " forced %u reason %u obd %u asleep-ms %d%.20s"
                     " resleeps %" PRIu32 " woke-nap %" PRIu32 "\r",
                     r->enter_mv, r->wake_mv, r->naps, r->forced, r->reason, r->obd, r->asleep_ms, r->rsp, r->resleeps,
                     r->woke_nap);
    } else {
        m = snprintf(out + n, size - (size_t)n, " last none\r");
    }
    if (m < 0 || (size_t)m >= size - (size_t)n) {
        return 0;
    }
    return (size_t)(n + m);
}
