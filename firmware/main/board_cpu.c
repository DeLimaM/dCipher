/*
 * CPU load readings (board.h): once a second, the run time of each core's idle task and the time elapsed.
 *
 * FreeRTOS adds to a task's run time only when it is switched out: an idle task running for a long stretch would read
 * as a busy core. The reading of each core therefore happens on that core, from a task that has just taken the CPU
 * from its idle task: the esp_timer task for its own core, the IPC task for the other one (esp_ipc_call_blocking).
 */
#include "board.h"
#include "esp_ipc.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define CPU_PERIOD_US 1000000

static board_cpu_reading_fn s_on_reading;

/* Runs on the core it reads: its idle task has just been switched out, its run time is up to date. */
static void read_core(void *arg)
{
    tcpu_reading_t *r = arg;
    r->idle_us = (uint64_t)ulTaskGetIdleRunTimeCounterForCore((BaseType_t)xPortGetCoreID());
    r->t_us = (uint64_t)esp_timer_get_time();
}

static void tick(void *arg)
{
    (void)arg;
    tcpu_reading_t r[TCPU_CORES];
    BaseType_t self = xPortGetCoreID();
    for (BaseType_t core = 0; core < TCPU_CORES; core++) {
        if (core == self) {
            read_core(&r[core]);
        } else if (esp_ipc_call_blocking((uint32_t)core, read_core, &r[core]) != ESP_OK) {
            return; /* reading skipped: the next one covers both seconds */
        }
    }
    s_on_reading(r);
}

void board_cpu_start(board_cpu_reading_fn on_reading)
{
    s_on_reading = on_reading;
    /* Readings missed during a light sleep are not caught up: the next one covers the whole stretch. */
    const esp_timer_create_args_t args = {.callback = tick, .name = "cpu_load", .skip_unhandled_events = true};
    esp_timer_handle_t timer;
    if (esp_timer_create(&args, &timer) == ESP_OK) {
        esp_timer_start_periodic(timer, CPU_PERIOD_US);
    }
}
