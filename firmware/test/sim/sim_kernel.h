/* Control of the simulated kernel (sim_kernel.c), for the test drivers and the fake hardware. */
#pragma once

#include <stdbool.h>
#include <stdint.h>

/* Interrupt source: the fake hardware tells the kernel when its next interrupt is due (UINT64_MAX: none) and runs the
 * interrupts due at the current virtual time. Interrupts run between two tasks, never inside one. */
typedef struct {
    uint64_t (*next_us)(void *ctx);
    void (*fire)(void *ctx, uint64_t now_us);
    void *ctx;
} sim_irq_t;

/* Once, first thing in main(): the calling thread becomes the task "main" with priority 1, like app_main. */
void sim_kernel_init(void);
/* The same, for a boot that happens `boot_us` into the world's time: virtual time (sim_now_us) is the world's, which
 * goes on across the board's restarts; the board's own clocks (esp_timer_get_time, ticks) count from its boot. */
void sim_kernel_init_at(uint64_t boot_us);
void sim_kernel_add_irq(const sim_irq_t *irq);
/* World time, in µs: what the bus replay, the networks around the board and the NAS's clock follow. */
uint64_t sim_now_us(void);
/* Time since this boot, in µs. */
uint64_t sim_uptime_us(void);
/* Number of times the scheduler switched tasks: shows the run is the same from one run to the next. */
uint64_t sim_switches(void);
/* Aborts with a message: an assumption of the simulation does not hold. */
_Noreturn void sim_fail(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
