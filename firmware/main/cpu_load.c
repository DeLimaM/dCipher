/*
 * CPU load of the recorder (tripcpu.h): once a second, the run time of each core's idle task and the time elapsed.
 *
 * FreeRTOS adds to a task's run time only when it is switched out: an idle task running for a long stretch would read
 * as a busy core. The reading of each core therefore happens on that core, from a task that has just taken the CPU
 * from its idle task: the esp_timer task for its own core, the IPC task for the other one (esp_ipc_call_blocking).
 */
#include "cpu_load.h"

#include <stdatomic.h>

#include "auto_mode_internal.h"
#include "esp_attr.h"
#include "esp_ipc.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "tripcpu.h"

#define CPU_LOAD_PERIOD_US 1000000

static tcpu_t s_cpu; /* under s_lock: written by the esp_timer task, read by the network task */
static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;
static atomic_bool s_link;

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
    bool link = atomic_load(&s_link);
    tcpu_phase_t phase = link ? TCPU_LINK : am_capturing ? TCPU_CAPTURE : TCPU_OTHER;
    uint32_t frames = am_stats.frames;
    portENTER_CRITICAL(&s_lock);
    tcpu_sample(&s_cpu, phase, r, frames);
    portEXIT_CRITICAL(&s_lock);
}

void cpu_load_start(void)
{
    tcpu_init(&s_cpu);
    /* Readings missed during a light sleep are not caught up: the next one covers the whole stretch. */
    const esp_timer_create_args_t args = {.callback = tick, .name = "cpu_load", .skip_unhandled_events = true};
    esp_timer_handle_t timer;
    if (esp_timer_create(&args, &timer) == ESP_OK) {
        esp_timer_start_periodic(timer, CPU_LOAD_PERIOD_US);
    }
}

void cpu_load_set_link(bool in_link)
{
    atomic_store(&s_link, in_link);
}

size_t cpu_load_status_json(char *out, size_t size)
{
    static EXT_RAM_BSS_ATTR tcpu_t copy; /* network task only */
    portENTER_CRITICAL(&s_lock);
    copy = s_cpu;
    portEXIT_CRITICAL(&s_lock);
    return tcpu_json(out, size, &copy);
}
