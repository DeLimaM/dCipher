/* The simulated kernel alone: priorities, preemption, timeouts, virtual time, mutexes, interrupts, event groups. */
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "sim_kernel.h"

static char g_log[512];

static void note(const char *what)
{
    char line[64];
    snprintf(line, sizeof(line), "%s@%llu ", what, (unsigned long long)(sim_uptime_us() / 1000u));
    strncat(g_log, line, sizeof(g_log) - strlen(g_log) - 1);
}

static QueueHandle_t g_q;
static SemaphoreHandle_t g_m;

/* High priority consumer: wakes on each item, before the producer goes on. */
static void consumer(void *arg)
{
    (void)arg;
    int v;
    for (;;) {
        if (xQueueReceive(g_q, &v, pdMS_TO_TICKS(30)) == pdTRUE) {
            note(v == 1 ? "got1" : "got2");
        } else {
            note("timeout");
            vTaskSuspend(NULL);
        }
    }
}

static void producer(void *arg)
{
    (void)arg;
    int one = 1, two = 2;
    note("produce");
    xQueueSend(g_q, &one, 0); /* the consumer runs right away: preemption */
    note("after1");
    vTaskDelay(pdMS_TO_TICKS(10));
    xQueueSend(g_q, &two, 0);
    note("after2");
    vTaskSuspend(NULL);
}

/* Two tasks of the same priority around a mutex held across a delay. */
static void holder(void *arg)
{
    (void)arg;
    xSemaphoreTake(g_m, portMAX_DELAY);
    note("held");
    vTaskDelay(pdMS_TO_TICKS(5));
    xSemaphoreGive(g_m);
    note("released");
    vTaskSuspend(NULL);
}

static void waiter(void *arg)
{
    (void)arg;
    assert(xSemaphoreTake(g_m, pdMS_TO_TICKS(1)) == pdFALSE); /* still held after 1 ms */
    note("busy");
    xSemaphoreTake(g_m, portMAX_DELAY);
    note("taken");
    xSemaphoreGive(g_m);
    vTaskSuspend(NULL);
}

/* Event groups: one task waits for any of two bits and clears them, another for both, with a timeout. */
static EventGroupHandle_t g_ev;

static void any_waiter(void *arg)
{
    (void)arg;
    EventBits_t got = xEventGroupWaitBits(g_ev, BIT0 | BIT1, pdTRUE, pdFALSE, portMAX_DELAY);
    note(got == BIT1 ? "any1" : "any?");
    vTaskSuspend(NULL);
}

static void all_waiter(void *arg)
{
    (void)arg;
    EventBits_t got = xEventGroupWaitBits(g_ev, BIT0 | BIT1, pdFALSE, pdTRUE, pdMS_TO_TICKS(4));
    note(got == 0 ? "all-timeout" : "all?");
    vTaskSuspend(NULL);
}

/* Interrupt at 100 ms: pushes into a queue from the "ISR". */
static QueueHandle_t g_irq_q;
/* The kernel boots BOOT_US into the world's time: interrupts are due in world time, the log and ticks count from
 * the boot. */
/* Three ticks 10 ms apart, then the task ends itself. */
static void ticker(void *arg)
{
    for (int i = 0; i < 3; i++) {
        note(arg);
        vTaskDelay(pdMS_TO_TICKS(10));
    }
    vTaskDelete(NULL);
}

/* Waits 10 ms, ticks once, then ends; suspended by main before its delay runs out, it never ticks. */
static void napper(void *arg)
{
    (void)arg;
    vTaskDelay(pdMS_TO_TICKS(10));
    note("napper");
    vTaskSuspend(NULL);
}

#define BOOT_US 7000000u
static uint64_t g_irq_at = BOOT_US + 100000;

static uint64_t irq_next(void *ctx)
{
    (void)ctx;
    return g_irq_at;
}

static void irq_fire(void *ctx, uint64_t now)
{
    (void)ctx;
    if (now >= g_irq_at) {
        int v = 7;
        BaseType_t woken;
        assert(xQueueSendFromISR(g_irq_q, &v, &woken) == pdTRUE);
        g_irq_at = UINT64_MAX;
    }
}

int main(void)
{
    sim_kernel_init_at(BOOT_US);
    g_q = xQueueCreate(1, sizeof(int));
    g_m = xSemaphoreCreateMutex();
    g_irq_q = xQueueCreate(2, sizeof(int));
    sim_kernel_add_irq(&(sim_irq_t){.next_us = irq_next, .fire = irq_fire});

    xTaskCreatePinnedToCore(consumer, "consumer", 0, NULL, 5, NULL, 0);
    xTaskCreatePinnedToCore(producer, "producer", 0, NULL, 3, NULL, 0);
    vTaskDelay(pdMS_TO_TICKS(50));
    assert(strcmp(g_log, "produce@0 got1@0 after1@0 got2@10 after2@10 timeout@40 ") == 0 || !puts(g_log));

    g_log[0] = '\0';
    xTaskCreatePinnedToCore(holder, "holder", 0, NULL, 4, NULL, 0);
    xTaskCreatePinnedToCore(waiter, "waiter", 0, NULL, 4, NULL, 0);
    vTaskDelay(pdMS_TO_TICKS(20));
    assert(strcmp(g_log, "held@50 busy@51 released@55 taken@55 ") == 0 || !puts(g_log));

    g_log[0] = '\0';
    g_ev = xEventGroupCreate();
    xTaskCreatePinnedToCore(all_waiter, "all", 0, NULL, 3, NULL, 0);
    xTaskCreate(any_waiter, "any", 0, NULL, 3, NULL);
    vTaskDelay(pdMS_TO_TICKS(2));
    /* The setter is preempted by the higher priority waiter it wakes, which clears the bit it waited for. */
    assert(xEventGroupSetBits(g_ev, BIT1) == 0);
    note("set");
    vTaskDelay(pdMS_TO_TICKS(5));
    assert(strcmp(g_log, "any1@72 set@72 all-timeout@74 ") == 0 || !puts(g_log));
    xEventGroupSetBits(g_ev, BIT0 | BIT1);
    assert(xEventGroupClearBits(g_ev, BIT0) == (BIT0 | BIT1));
    assert(xEventGroupGetBits(g_ev) == BIT1);
    assert(xEventGroupWaitBits(g_ev, BIT0, pdFALSE, pdFALSE, 0) == BIT1); /* not set, no wait */

    int v = 0;
    assert(xQueueReceive(g_irq_q, &v, 0) == pdFALSE);
    assert(xQueueReceive(g_irq_q, &v, portMAX_DELAY) == pdTRUE && v == 7);
    assert(sim_now_us() == BOOT_US + 100000 && sim_uptime_us() == 100000);
    assert(xTaskGetTickCount() == 100);
    assert(uxQueueMessagesWaiting(g_irq_q) == 0);

    /* A full queue with a timeout: the send fails after the wait, without anybody reading. */
    int x = 1;
    assert(xQueueSend(g_q, &x, 0) == pdTRUE || !puts("first send"));
    assert(xQueueSend(g_q, &x, pdMS_TO_TICKS(3)) == pdFALSE);
    assert(sim_uptime_us() == 103000);
    xQueueReset(g_q);
    assert(uxQueueMessagesWaiting(g_q) == 0);
    vTaskDelay(0); /* nothing else ready: carries on */

    /* A task denied the CPU over a window keeps its place and runs once the window is over. */
    g_log[0] = '\0';
    sim_task_stall("ticker", BOOT_US + 110000, BOOT_US + 135000);
    xTaskCreatePinnedToCore(ticker, "ticker", 0, "tick", 2, NULL, 0);
    vTaskDelay(pdMS_TO_TICKS(50));
    assert(strcmp(g_log, "tick@103 tick@135 tick@145 ") == 0 || !puts(g_log));

    /* Light sleep: nothing runs meanwhile; a delay that ran out during it ends right after. */
    g_log[0] = '\0';
    xTaskCreatePinnedToCore(ticker, "sleepy", 0, "sleepy", 3, NULL, 0);
    sim_kernel_sleep(sim_now_us() + 25000);
    note("main");
    vTaskDelay(pdMS_TO_TICKS(30));
    assert(strcmp(g_log, "sleepy@153 sleepy@178 main@178 sleepy@188 ") == 0 || !puts(g_log));

    /* A task suspended by another while it waits never runs again. */
    g_log[0] = '\0';
    TaskHandle_t napping;
    xTaskCreatePinnedToCore(napper, "napper", 0, NULL, 2, &napping, 0);
    vTaskSuspend(napping);
    vTaskDelay(pdMS_TO_TICKS(20));
    assert(g_log[0] == '\0' || !puts(g_log));
    assert(uxTaskGetStackHighWaterMark(NULL) == 0 && uxTaskGetStackHighWaterMark(napping) == 0);
    printf("kernel: ok, %llu switches\n", (unsigned long long)sim_switches());
    return 0;
}
