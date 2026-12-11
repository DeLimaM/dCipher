/*
 * Modules of firmware/main replaced whole in this simulation, by their interface: the board's own hardware (board.c),
 * the MediaNav key (medianav_key.c) and the CPU load (cpu_load.c). Each keeps the contract the recorder, the network
 * task and sleep rely on and nothing else; the parts of the board status they own stay empty.
 */
#include <stdatomic.h>
#include <stdio.h>

#include "auto_mode_internal.h"
#include "board.h"
#include "cpu_load.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "medianav_key.h"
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

/* RXD of the transceiver is high when sleep arms the wake-up: no frame is ever under way at that instant here. */
bool board_can_wake_arm(bool enable)
{
    g_stats.can_wake_armed = enable;
    return true;
}

bool board_battery_mv(uint32_t *mv)
{
    *mv = sim_battery_mv();
    return true;
}

/* The OBD chip answers "OK" to STSLEEP0 and sleeps from then on. */
int board_obd_chip_sleep(void)
{
    g_stats.chip_sleeps++;
    return 20;
}

bool board_obd_chip_asleep(void)
{
    return g_stats.chip_sleeps > 0;
}

void board_obd_chip_last(char *rsp, size_t size)
{
    snprintf(rsp, size, "OK");
}

void board_obd_chip_reset(void)
{
    sim_fail("OBD chip put in reset: it always sleeps here");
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

bool medianav_key_in_use(void)
{
    return false;
}

size_t medianav_key_status_json(char *out, size_t size)
{
    (void)size;
    out[0] = '\0';
    return 0;
}

bool medianav_key_bridge_requested(void)
{
    return false;
}

void medianav_key_park(void)
{
}

/* ---------------------------------------------------------------------------------------- cpu_load.c ---- */

void cpu_load_set_link(bool in_link)
{
    (void)in_link;
}

size_t cpu_load_status_json(char *out, size_t size)
{
    (void)size;
    out[0] = '\0';
    return 0;
}
