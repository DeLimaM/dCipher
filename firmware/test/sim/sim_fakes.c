/*
 * Modules of firmware/main replaced whole in this simulation, by their interface: the board's own hardware (board.c)
 * and the CPU load readings (board_cpu.c). Each keeps the contract the recorder, the network task, the key, the bridge and sleep
 * rely on and nothing else; the parts of the board status they own stay empty.
 */
#include <stdatomic.h>
#include <stdio.h>

#include "auto_mode_internal.h"
#include "board.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sim_hw.h"
#include "sim_kernel.h"

#define SIM_CPU0_PERCENT 40u
#define SIM_CPU1_PERCENT 60u

static sim_fakes_stats_t g_stats;

sim_fakes_stats_t sim_fakes_stats(void)
{
    return g_stats;
}

/* ------------------------------------------------------------------------------------------- board.c ---- */

void board_early_init(void)
{
}

/* The native USB's switch and pulls (sim_usb.c holds both uses of the USB). */
void board_usb_bridge(void)
{
    g_stats.usb_bridge = true;
}

void board_usb_key(void)
{
    g_stats.usb_key = true;
}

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

size_t board_obd_chip_probe(char *out, size_t size)
{
    return (size_t)snprintf(out, size, "XO sim\r");
}

/* ---------------------------------------------------------------------------------------- board_cpu.c ---- */

/* The cores' idle run time has no counterpart here: made-up readings, once a second, of a constant load per core. */
static void cpu_task(void *argument)
{
    board_cpu_reading_fn on_reading = (board_cpu_reading_fn)argument;
    for (;;) {
        uint64_t t = sim_now_us();
        const tcpu_reading_t r[TCPU_CORES] = {{t, t * (100u - SIM_CPU0_PERCENT) / 100u},
                                              {t, t * (100u - SIM_CPU1_PERCENT) / 100u}};
        on_reading(r);
        vTaskDelay(pdMS_TO_TICKS(1000));
    }
}

void board_cpu_start(board_cpu_reading_fn on_reading)
{
    if (xTaskCreatePinnedToCore(cpu_task, "cpu_load", 4096, (void *)on_reading, 22, NULL, 0) != pdPASS) {
        sim_fail("no task for the CPU readings");
    }
}
