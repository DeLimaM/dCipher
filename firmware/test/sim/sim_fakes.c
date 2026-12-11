/*
 * Modules of firmware/main replaced whole in this simulation, by their interface: the board's own hardware (board.c),
 * the MediaNav key (medianav_key.c), the network task (auto_net.c) and the reset cause (reset_info.c). Each keeps the
 * contract the recorder relies on and nothing else.
 */
#include <stdatomic.h>

#include "auto_mode_internal.h"
#include "board.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "medianav_key.h"
#include "reset_info.h"
#include "sim_hw.h"
#include "sim_kernel.h"

static sim_fakes_stats_t g_stats;

sim_fakes_stats_t sim_fakes_stats(void)
{
    return g_stats;
}

/* ------------------------------------------------------------------------------------------- board.c ---- */

void board_can_tx_recessive(void)
{
}

void board_transceiver(bool active)
{
    g_stats.transceiver = active;
}

void board_led_init(void)
{
}

void board_led_rgb(uint8_t r, uint8_t g, uint8_t b)
{
    (void)r;
    (void)g;
    (void)b;
    g_stats.led_writes++;
}

/* ------------------------------------------------------------------------------------ medianav_key.c ---- */

bool medianav_key_start(void)
{
    return false; /* no key: the recorder runs without it */
}

void medianav_key_frame(const tc_frame_t *f, uint64_t now_ms)
{
    (void)f;
    (void)now_ms;
    g_stats.key_frames++;
}

void medianav_key_tick(uint64_t now_ms)
{
    (void)now_ms;
}

bool medianav_key_bridge_requested(void)
{
    return false;
}

void medianav_key_park(void)
{
}

/* ---------------------------------------------------------------------------------------- auto_net.c ---- */

/* No network: the task only honours the sleep request, as the real one does at a safe point. */
static void net_task(void *arg)
{
    (void)arg;
    while (!atomic_load(&am_park)) {
        vTaskDelay(pdMS_TO_TICKS(100));
    }
    atomic_store(&am_net_parked, true);
    vTaskSuspend(NULL);
}

void auto_net_start(const tc_poll_plan_t *plan, bool plan_from_nas)
{
    (void)plan;
    (void)plan_from_nas;
    xTaskCreatePinnedToCore(net_task, "net", 8192, NULL, 5, NULL, 0);
}

/* -------------------------------------------------------------------------------------- reset_info.c ---- */

void reset_info_mark_settings(const char *etag)
{
    (void)etag;
    sim_fail("restart for NAS settings: no network in this simulation");
}

void reset_info_mark_update(void)
{
    sim_fail("restart for an update: no network in this simulation");
}
