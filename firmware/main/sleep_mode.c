/*
 * Veille du WiCAN Pro. Portage de light_sleep_task (main/sleep_mode.c) et d'elm327_sleep (main/elm327.c) de wican-fw
 * v4.52p, © 2022 Meatpi Electronics (Ali Slim), GNU GPL v3 ou ultérieure. La règle est dans tripsleep.c.
 *
 * Éveillé : tension lue toutes les 3 s. Sous 13,1 V pendant 5 min, sans ordinateur sur l'USB : le mode en cours range
 * ses affaires, transceiver en veille, LED éteinte, puce OBD endormie (STSLEEP0), puis light sleep de 2 s en boucle,
 * tension relue à chaque réveil. Au-dessus de 13,2 V pendant 1 s : redémarrage, qui refait tout depuis le début.
 *
 * Puce OBD : sa broche d'état vaut 1 quand elle dort (board.c). Relue à chaque réveil d'un light sleep, comme wican-fw :
 * trouvée éveillée (son VCHG WAKE est actif : une variation de tension peut la réveiller), elle est rendormie, six
 * fois de suite au plus.
 *
 * Écart à wican-fw : après ces six essais, la puce est mise en reset et la carte continue de dormir, au lieu d'un
 * redémarrage (et de 5 min éveillé). Ici, c'est la tension qui réveille la carte, pas la puce.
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

#define REPORT_MAGIC 0x534C5032u /* « SLP2 » */
#define REASON_NONE 0u
#define REASON_VOLTAGE 1u /* tension remontée */

/* Bilan de la dernière veille, relu par XV après le redémarrage : la mémoire RTC survit au reset logiciel, pas à une
 * coupure (contenu quelconque au démarrage à froid, d'où la valeur magique). */
typedef struct {
    uint32_t magic;
    uint32_t enter_mv;
    uint32_t wake_mv;
    uint32_t naps;
    uint8_t obd; /* au dernier contrôle. 1 : endormie ; 0 : éveillée ou sans « OK » ; 2 : abandon, tenue en reset */
    uint8_t forced;
    uint8_t reason;
    int16_t asleep_ms; /* premier endormissement : délai après STSLEEP0, ms ; -1 : pas endormie */
    uint32_t resleeps; /* endormissements refaits pendant la veille */
    uint32_t woke_nap; /* première sieste où elle a été trouvée éveillée (0 : jamais) */
    char rsp[20];      /* réponse au premier STSLEEP0 */
} sleep_report_t;

static RTC_NOINIT_ATTR sleep_report_t s_report;
static sleep_report_t s_previous;
static atomic_uint s_last_mv;
static atomic_uint s_state;
static atomic_bool s_force;
static bool s_started;

#if BOARD_HAS_SLEEP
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
    board_transceiver(false); /* STB à 1 */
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
            continue; /* tension remontée : le redémarrage suit, la puce attend */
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

#endif

void sleep_mode_start(sleep_prepare_t prepare)
{
    if (s_report.magic == REPORT_MAGIC) {
        s_previous = s_report;
    }
    s_report.magic = 0;
#if BOARD_HAS_SLEEP
    s_prepare = prepare;
    s_started = xTaskCreate(sleep_task, "sleep", 4096, NULL, 5, NULL) == pdPASS;
#else
    (void)prepare;
#endif
}

bool sleep_mode_woke(void)
{
    /* Avant sleep_mode_start, le bilan est encore dans s_report ; après, dans s_previous (s_report remis à zéro). */
    const sleep_report_t *r = s_previous.magic == REPORT_MAGIC ? &s_previous : &s_report;
    return r->magic == REPORT_MAGIC && r->reason == REASON_VOLTAGE;
}

void sleep_mode_force(void)
{
    atomic_store(&s_force, true);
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
