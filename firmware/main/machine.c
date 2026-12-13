#include "machine.h"

#include <stdatomic.h>
#include <stdint.h>

#include "board.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define LED_TICK_MS 25
#define PARK_TIMEOUT_MS 1000

static atomic_bool s_bridge, s_capturing, s_fault, s_send_failed, s_updating, s_scheduled, s_asleep;
static atomic_bool s_started, s_park, s_parked;
static atomic_uint s_net;

tst_state_t machine_state(void)
{
    tst_view_t v = {
        .asleep = atomic_load(&s_asleep),
        .bridge = atomic_load(&s_bridge),
        .fault = atomic_load(&s_fault),
        .updating = atomic_load(&s_updating),
        .capturing = atomic_load(&s_capturing),
        .net = (tn_led_t)atomic_load(&s_net),
        .send_failed = atomic_load(&s_send_failed),
        .scheduled = atomic_load(&s_scheduled),
    };
    return tst_state(&v);
}

static void led_task(void *arg)
{
    (void)arg;
    for (;;) {
        if (atomic_load(&s_park)) {
            board_led_rgb(0, 0, 0);
            atomic_store(&s_parked, true);
            vTaskSuspend(NULL);
        }
        tn_rgb_t c = tst_led(machine_state(), (tn_led_t)atomic_load(&s_net), (uint32_t)board_now_ms());
        board_led_rgb(c.r, c.g, c.b);
        vTaskDelay(pdMS_TO_TICKS(LED_TICK_MS));
    }
}

void machine_start(bool bridge)
{
    atomic_store(&s_bridge, bridge);
    board_led_init();
    atomic_store(&s_started, xTaskCreatePinnedToCore(led_task, "led", 2048, NULL, 2, NULL, 0) == pdPASS);
}

void machine_capturing(bool capturing)
{
    atomic_store(&s_capturing, capturing);
}

void machine_fault(bool fault)
{
    atomic_store(&s_fault, fault);
}

void machine_net(tn_led_t state)
{
    atomic_store(&s_net, (unsigned)state);
}

void machine_send_failed(bool failed)
{
    atomic_store(&s_send_failed, failed);
}

void machine_updating(bool updating)
{
    atomic_store(&s_updating, updating);
}

void machine_scheduled(bool scheduled)
{
    atomic_store(&s_scheduled, scheduled);
}

void machine_asleep(void)
{
    atomic_store(&s_asleep, true);
}

void machine_park(void)
{
    if (!atomic_load(&s_started)) {
        return;
    }
    atomic_store(&s_park, true);
    for (int waited = 0; !atomic_load(&s_parked) && waited < PARK_TIMEOUT_MS; waited += 10) {
        vTaskDelay(pdMS_TO_TICKS(10));
    }
}
