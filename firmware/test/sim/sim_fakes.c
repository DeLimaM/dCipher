/*
 * Modules of firmware/main replaced whole in this simulation, by their interface: the board's own hardware (board.c),
 * the MediaNav key (medianav_key.c), the reset cause (reset_info.c), the firmware update (ota.c), sleep (sleep_mode.c)
 * and the CPU load (cpu_load.c). Each keeps the contract the recorder and the network task rely on and nothing else;
 * the parts of the board status they own stay empty.
 */
#include <stdatomic.h>

#include "auto_mode_internal.h"
#include "board.h"
#include "cpu_load.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "medianav_key.h"
#include "ota.h"
#include "reset_info.h"
#include "sim_hw.h"
#include "sim_kernel.h"
#include "sleep_mode.h"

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

const char *reset_info_settings_etag(void)
{
    return "";
}

size_t reset_info_json(char *out, size_t size)
{
    (void)size;
    out[0] = '\0';
    return 0;
}

/* --------------------------------------------------------------------------------------------- ota.c ---- */

/* The NAS of these runs publishes no image: nothing to install. */
void ota_confirm(void)
{
    g_stats.ota_confirms++;
}

bool ota_peek(ota_client_fn client_for)
{
    (void)client_for;
    return false;
}

bool ota_check(ota_client_fn client_for, ota_continue_fn go_on)
{
    (void)client_for;
    (void)go_on;
    return false;
}

size_t ota_status_json(char *out, size_t size)
{
    (void)size;
    out[0] = '\0';
    return 0;
}

/* -------------------------------------------------------------------------------------- sleep_mode.c ---- */

/* The hold only: the test driver decides when the board sleeps, from it (sim_trip.c). */
void sleep_mode_hold(bool hold)
{
    g_stats.sleep_hold = hold;
}

size_t sleep_mode_status_json(char *out, size_t size)
{
    (void)size;
    out[0] = '\0';
    return 0;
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
