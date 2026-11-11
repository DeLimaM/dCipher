#include "status_led.h"

#include <stdatomic.h>
#include <stdint.h>

#include "board.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define LED_TICK_MS 25
#define PARK_TIMEOUT_MS 1000

static atomic_bool s_bridge, s_can_open, s_capturing, s_fault, s_started, s_park, s_parked;
static atomic_uint s_net;
static atomic_uint s_net_start_ms;

static uint32_t now_ms(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000);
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
        uint32_t t = now_ms();
        tn_status_t status = {
            .bridge = atomic_load(&s_bridge),
            .can_open = atomic_load(&s_can_open),
            .capturing = atomic_load(&s_capturing),
            .fault = atomic_load(&s_fault),
            .net = (tn_led_t)atomic_load(&s_net),
            .net_elapsed_ms = t - atomic_load(&s_net_start_ms),
        };
        tn_rgb_t c = tn_led_rgb(&status, t, BOARD_LED_RGB);
        board_led_rgb(c.r, c.g, c.b);
        vTaskDelay(pdMS_TO_TICKS(LED_TICK_MS));
    }
}

void status_led_start(bool bridge)
{
    atomic_store(&s_bridge, bridge);
    board_led_init();
    atomic_store(&s_started, xTaskCreatePinnedToCore(led_task, "led", 2048, NULL, 2, NULL, 0) == pdPASS);
}

void status_led_can_open(bool open)
{
    atomic_store(&s_can_open, open);
}

void status_led_capturing(bool capturing)
{
    atomic_store(&s_capturing, capturing);
}

void status_led_fault(bool fault)
{
    atomic_store(&s_fault, fault);
}

void status_led_net(tn_led_t pattern)
{
    if (atomic_load(&s_net) != (unsigned)pattern) {
        atomic_store(&s_net_start_ms, now_ms());
        atomic_store(&s_net, (unsigned)pattern);
    }
}

void status_led_net_idle(bool searching)
{
    tn_led_t pattern = (tn_led_t)atomic_load(&s_net);
    if (tn_led_finished(pattern, now_ms() - atomic_load(&s_net_start_ms))) {
        status_led_net(searching ? TN_LED_SEARCH : TN_LED_OFF);
    }
}

void status_led_park(void)
{
    if (!atomic_load(&s_started)) {
        return;
    }
    atomic_store(&s_park, true);
    for (int waited = 0; !atomic_load(&s_parked) && waited < PARK_TIMEOUT_MS; waited += 10) {
        vTaskDelay(pdMS_TO_TICKS(10));
    }
}
