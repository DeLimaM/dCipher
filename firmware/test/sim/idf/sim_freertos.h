/*
 * FreeRTOS as the firmware uses it, simulated on the host (sim_kernel.c): one task runs at a time, the highest
 * priority ready one, and virtual time only moves when every task is blocked. A run is therefore deterministic and a
 * trip of an hour replays in seconds.
 *
 * One tick is one millisecond (CONFIG_FREERTOS_HZ=1000 in sdkconfig.defaults).
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef int BaseType_t;
typedef unsigned int UBaseType_t;
typedef uint32_t TickType_t;
typedef struct sim_queue *QueueHandle_t;
typedef QueueHandle_t SemaphoreHandle_t;
typedef struct sim_task *TaskHandle_t;
typedef void (*TaskFunction_t)(void *);
typedef struct {
    int unused;
} portMUX_TYPE;

#define pdTRUE 1
#define pdFALSE 0
#define pdPASS 1
#define pdFAIL 0
#define portMAX_DELAY ((TickType_t)0xffffffffu)
#define pdMS_TO_TICKS(ms) ((TickType_t)(ms))
#define portTICK_PERIOD_MS 1u
#define portMUX_INITIALIZER_UNLOCKED {0}

/* A single task runs at a time: critical sections have nothing to exclude. */
#define portENTER_CRITICAL(mux) ((void)(mux))
#define portEXIT_CRITICAL(mux) ((void)(mux))
#define portENTER_CRITICAL_ISR(mux) ((void)(mux))
#define portEXIT_CRITICAL_ISR(mux) ((void)(mux))
#define portENTER_CRITICAL_SAFE(mux) ((void)(mux))
#define portEXIT_CRITICAL_SAFE(mux) ((void)(mux))
#define taskENTER_CRITICAL(mux) portENTER_CRITICAL(mux)
#define taskEXIT_CRITICAL(mux) portEXIT_CRITICAL(mux)

QueueHandle_t xQueueCreate(UBaseType_t length, UBaseType_t item_size);
BaseType_t xQueueSend(QueueHandle_t q, const void *item, TickType_t wait);
BaseType_t xQueueSendFromISR(QueueHandle_t q, const void *item, BaseType_t *woken);
BaseType_t xQueueReceive(QueueHandle_t q, void *item, TickType_t wait);
BaseType_t xQueueReset(QueueHandle_t q);
UBaseType_t uxQueueMessagesWaiting(QueueHandle_t q);
#define xQueueSendToBack xQueueSend
/* The memory a queue's storage comes from does not matter here. */
#define xQueueCreateWithCaps(length, item_size, caps) xQueueCreate(length, item_size)

SemaphoreHandle_t xSemaphoreCreateMutex(void);
BaseType_t xSemaphoreTake(SemaphoreHandle_t s, TickType_t wait);
BaseType_t xSemaphoreGive(SemaphoreHandle_t s);

/* Event groups: a task waits for some bits (any or all of them), whoever sets them wakes every waiter satisfied. */
typedef uint32_t EventBits_t;
typedef struct sim_event_group *EventGroupHandle_t;
EventGroupHandle_t xEventGroupCreate(void);
EventBits_t xEventGroupSetBits(EventGroupHandle_t g, EventBits_t bits);
EventBits_t xEventGroupClearBits(EventGroupHandle_t g, EventBits_t bits);
EventBits_t xEventGroupGetBits(EventGroupHandle_t g);
EventBits_t xEventGroupWaitBits(EventGroupHandle_t g, EventBits_t bits, BaseType_t clear_on_exit, BaseType_t wait_all,
                                TickType_t wait);
#ifndef BIT
#define BIT(n) (1u << (n))
#endif
#define BIT0 BIT(0)
#define BIT1 BIT(1)

BaseType_t xTaskCreatePinnedToCore(TaskFunction_t fn, const char *name, uint32_t stack, void *arg, UBaseType_t prio,
                                   TaskHandle_t *handle, BaseType_t core);
/* Any core: one core is simulated. */
#define xTaskCreate(fn, name, stack, arg, prio, handle) xTaskCreatePinnedToCore(fn, name, stack, arg, prio, handle, 0)
/* The stack's memory does not matter here. */
#define xTaskCreatePinnedToCoreWithCaps(fn, name, stack, arg, prio, handle, core, caps)                               \
    xTaskCreatePinnedToCore(fn, name, stack, arg, prio, handle, core)
void vTaskDelay(TickType_t ticks);
/* Stacks are the host's: the high-water mark is always the whole stack. */
UBaseType_t uxTaskGetStackHighWaterMark(TaskHandle_t task);
void vTaskSuspend(TaskHandle_t task);
/* Only a task ending itself (NULL). */
void vTaskDelete(TaskHandle_t task);
TickType_t xTaskGetTickCount(void);
