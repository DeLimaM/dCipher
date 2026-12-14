/*
 * WiCAN Pro sleep. Hardware side ported from light_sleep_task (main/sleep_mode.c) and elm327_sleep (main/elm327.c) of
 * wican-fw v4.52p, © 2022 Meatpi Electronics (Ali Slim), GNU GPL v3 or later. The rule is the board's state machine
 * (tst_step, tripstate.c), asleep that of tripsleep.c.
 *
 * Awake: voltage and bus activity (frames received) read every 3 s. Bus silent for 5 min, with no host on the USB:
 * the current mode tidies up, transceiver in standby, LED off, OBD chip asleep (STSLEEP0), then 2 s light sleeps in a
 * loop. Bus activity flagged by the transceiver (RXD low) wakes the light sleep at once: restart. Fallback, voltage
 * read again on each nap: above 13.2 V for 1 s, restart. After 6 h asleep, restart on schedule (above 12.2 V): the
 * network task looks for an update and sends what is left, then the board sleeps again as soon as it is done. A
 * restart redoes everything from the start.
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
#include "esp_attr.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "machine.h"
#include "tripsleep.h"
#include "tripstate.h"
#include "wake_log.h"

#define REPORT_MAGIC 0x534C5034u /* "SLP4" */
#define IDLE_MAGIC 0x49444C45u   /* "IDLE" */
#define REASON_NONE 0u
#define REASON_VOLTAGE 1u /* voltage back up */
#define REASON_BUS 2u     /* bus activity flagged by the transceiver */
#define REASON_SCHEDULED 3u /* TS_SCHEDULED_MS asleep */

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
    uint8_t bus;       /* wake-up on bus activity armed (not after the battery guard, nor after woken for nothing) */
    uint8_t rxd_low;   /* RXD already low once in standby: the first nap ends at once */
    uint8_t guard;     /* sleep from the battery guard */
    uint8_t held;      /* the scheduled wake-up was due, held back by the battery (ts_t.held) */
    uint32_t min_mv;   /* lowest voltage read asleep */
    char rsp[20];      /* answer to the first STSLEEP0 */
} sleep_report_t;

/* Bus wake-ups in a row with no frame received afterwards (ts_bus_wake). */
typedef struct {
    uint32_t magic;
    uint32_t count;
} idle_wakes_t;

static RTC_NOINIT_ATTR sleep_report_t s_report;
static RTC_NOINIT_ATTR idle_wakes_t s_idle;
static sleep_report_t s_previous;
static atomic_uint s_last_mv;
static atomic_uint s_state;
static atomic_bool s_force;
static atomic_bool s_hold;
static atomic_bool s_net_done;
static bool s_started;

static sleep_prepare_t s_prepare;
static sleep_host_t s_host;

static uint64_t now_ms(void)
{
    return board_now_ms();
}

static void restart(uint8_t reason)
{
    s_report.reason = reason;
    board_restart();
}

static void sleep_task(void *arg)
{
    (void)arg;
    tst_t m;
    tst_init(&m, sleep_mode_wake() == TN_WAKE_SCHEDULED);
    const ts_t *ts = &m.sleep;
    machine_scheduled(tst_scheduled(&m));
    uint32_t mv = 0;
    bool forced = false;
    uint32_t rx_seen = 0;
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(TS_READ_PERIOD_MS));
        if (atomic_exchange(&s_force, false)) {
            tst_force_sleep(&m);
            forced = true;
        }
        uint32_t rx = board_can_rx_count();
        bool bus = rx != rx_seen;
        rx_seen = rx;
        if (bus) {
            s_idle.count = 0; /* the bus did talk after this wake-up */
        }
        if (!board_battery_mv(&mv)) {
            continue;
        }
        atomic_store(&s_last_mv, mv);
        tst_inputs_t in = {
            .battery_mv = mv,
            .bus = bus,
            .host = s_host(),
            .hold = atomic_load(&s_hold),
            .net_done = atomic_load(&s_net_done),
        };
        ts_action_t action = tst_step(&m, &in, now_ms());
        machine_scheduled(tst_scheduled(&m));
        atomic_store(&s_state, (unsigned)ts->state);
        if (action == TS_ENTER_SLEEP) {
            wake_log_slept(ts->why, now_ms());
            machine_asleep();
            break;
        }
        forced = false;
    }

    s_report = (sleep_report_t){
        .magic = REPORT_MAGIC, .enter_mv = mv, .forced = forced, .guard = ts->guard, .min_mv = mv};
    if (s_prepare != NULL) {
        s_prepare();
    }
    board_transceiver(false); /* STB at 1 */
    board_led_rgb(0, 0, 0);
    ts_chip_t chip = {0};
    s_report.asleep_ms = (int16_t)board_obd_chip_sleep();
    board_obd_chip_last(s_report.rsp, sizeof(s_report.rsp));
    s_report.obd = board_obd_chip_asleep();
    bool armed = ts_bus_wake(ts, s_idle.count);
    s_report.rxd_low = !board_can_wake_arm(armed);
    s_report.bus = armed;
    for (;;) {
        bool bus;
        board_nap(TS_NAP_MS, &bus);
        s_report.naps++;
        if (bus) {
            restart(REASON_BUS);
        }
        if (board_battery_mv(&mv)) {
            atomic_store(&s_last_mv, mv);
            s_report.wake_mv = mv;
            if (mv < s_report.min_mv) {
                s_report.min_mv = mv;
            }
            ts_action_t woken = ts_asleep_step(&m.sleep, mv, now_ms());
            s_report.held = ts->held;
            switch (woken) {
            case TS_WAKE:
                restart(REASON_VOLTAGE);
                break;
            case TS_WAKE_SCHEDULED:
                restart(REASON_SCHEDULED);
                break;
            default:
                break;
            }
            atomic_store(&s_state, (unsigned)ts->state);
        }
        if (ts->state != TS_SLEEPING) {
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


void sleep_mode_start(sleep_prepare_t prepare, sleep_host_t host)
{
    if (s_report.magic == REPORT_MAGIC) {
        s_previous = s_report;
    }
    s_report.magic = 0;
    /* Woken by the bus: counted until a frame arrives (sleep_task); a scheduled wake-up keeps the count, any other
     * boot starts it over. */
    bool woke = s_previous.magic == REPORT_MAGIC && s_idle.magic == IDLE_MAGIC;
    bool bus_wake = woke && s_previous.reason == REASON_BUS, kept = woke && s_previous.reason == REASON_SCHEDULED;
    s_idle.count = bus_wake ? s_idle.count + 1 : kept ? s_idle.count : 0;
    s_idle.magic = IDLE_MAGIC;
    s_prepare = prepare;
    s_host = host;
    s_started = xTaskCreate(sleep_task, "sleep", 4096, NULL, 5, NULL) == pdPASS;
}

size_t sleep_mode_status_json(char *out, size_t size)
{
    if (s_previous.magic != REPORT_MAGIC) {
        out[0] = '\0';
        return 0;
    }
    const sleep_report_t *r = &s_previous;
    ts_report_t t = {.reason = r->reason,
                     .bus_armed = r->bus != 0,
                     .rxd_low = r->rxd_low != 0,
                     .guard = r->guard != 0,
                     .forced = r->forced != 0,
                     .naps = r->naps,
                     .enter_mv = r->enter_mv,
                     .wake_mv = r->wake_mv,
                     .idle = s_idle.count};
    size_t n = ts_report_json(out, size, &t);
    if (n == 0 && size > 0) {
        out[0] = '\0';
    }
    return n;
}

void sleep_mode_fill_wake(tw_record_t *r)
{
    /* Before sleep_mode_start, the report is still in s_report; after, in s_previous (s_report reset). */
    const sleep_report_t *p = s_previous.magic == REPORT_MAGIC ? &s_previous : &s_report;
    if (p->magic != REPORT_MAGIC) {
        return; /* power cut or first boot: no sleep before this boot */
    }
    r->woke = p->reason;
    r->naps = p->naps;
    r->enter_mv = (uint16_t)p->enter_mv;
    r->wake_mv = (uint16_t)p->wake_mv;
    r->min_mv = (uint16_t)p->min_mv;
    r->held = p->held;
}

tn_wake_t sleep_mode_wake(void)
{
    /* Before sleep_mode_start, the report is still in s_report; after, in s_previous (s_report reset). */
    const sleep_report_t *r = s_previous.magic == REPORT_MAGIC ? &s_previous : &s_report;
    if (r->magic != REPORT_MAGIC) {
        return TN_WAKE_NONE;
    }
    switch (r->reason) {
    case REASON_VOLTAGE:
        return TN_WAKE_VOLTAGE;
    case REASON_BUS:
        return TN_WAKE_BUS;
    case REASON_SCHEDULED:
        return TN_WAKE_SCHEDULED;
    default:
        return TN_WAKE_NONE;
    }
}

void sleep_mode_force(void)
{
    atomic_store(&s_force, true);
}

void sleep_mode_hold(bool hold)
{
    atomic_store(&s_hold, hold);
}

void sleep_mode_net_done(bool done)
{
    atomic_store(&s_net_done, done);
}

size_t sleep_mode_report(char *out, size_t size)
{
    static const char *const STATES[] = {"normal", "bus-quiet", "sleeping", "wake-pending"};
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
                     " resleeps %" PRIu32 " woke-nap %" PRIu32 " bus %u rxd-low %u guard %u idle %" PRIu32 "\r",
                     r->enter_mv, r->wake_mv, r->naps, r->forced, r->reason, r->obd, r->asleep_ms, r->rsp, r->resleeps,
                     r->woke_nap, r->bus, r->rxd_low, r->guard, s_idle.count);
    } else {
        m = snprintf(out + n, size - (size_t)n, " last none\r");
    }
    if (m < 0 || (size_t)m >= size - (size_t)n) {
        return 0;
    }
    return (size_t)(n + m);
}
