/*
 * Deterministic FreeRTOS for the host: each task is a thread, but a single one runs at a time, the one the scheduler
 * hands the baton to (it holds g_mx while it runs). Strict priorities, round robin between equal ones, preemption as
 * soon as a task wakes one of higher priority. Code takes no virtual time to run: the clock only moves when every
 * task is blocked, straight to the earliest deadline or interrupt.
 *
 * What FreeRTOS would let pass silently and the board would only show as a freeze aborts here (sim_fail): every task
 * blocked with nothing left to wake them, a mutex taken twice by its owner, a task function that returns.
 */
#include "sim_kernel.h"

#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "freertos/FreeRTOS.h"

#define MAX_TASKS 16
#define MAX_IRQS 4
#define NO_DEADLINE UINT64_MAX

typedef enum { T_READY, T_BLOCKED, T_SUSPENDED } task_state_t;
typedef enum { W_NONE, W_DELAY, W_RECV, W_SEND, W_TAKE, W_BITS } wait_t;

struct sim_task {
    pthread_t thread;
    pthread_cond_t cv;
    char name[16];
    UBaseType_t prio;
    uint32_t stack;
    task_state_t state;
    uint64_t order; /* when it became ready, or blocked: first come, first served between equal priorities */
    uint64_t wake_us;
    wait_t wait;
    void *on; /* queue, mutex or event group waited on */
    EventBits_t bits; /* W_BITS: bits waited for (all of them or any), then the group's value when the wait was met */
    bool all, clear, met;
    TaskFunction_t fn;
    void *arg;
};

struct sim_event_group {
    EventBits_t bits;
};

struct sim_queue {
    uint8_t *buf;
    size_t item_size, length, head, count;
    bool mutex;
    struct sim_task *owner;
};

static pthread_mutex_t g_mx = PTHREAD_MUTEX_INITIALIZER;
static struct sim_task *g_tasks[MAX_TASKS];
static size_t g_ntasks;
static struct sim_task *g_cur;
static uint64_t g_now_us, g_boot_us, g_order, g_switches;
static sim_irq_t g_irqs[MAX_IRQS];
static size_t g_nirqs;
static bool g_in_irq; /* interrupts running: no task switch until they are done */
static struct {
    char name[16];
    uint64_t from_us, to_us;
} g_stall;

void sim_fail(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    fprintf(stderr, "sim: t=%.3f s, task %s: ", (double)g_now_us / 1e6, g_cur != NULL ? g_cur->name : "-");
    vfprintf(stderr, fmt, ap);
    fputc('\n', stderr);
    va_end(ap);
    abort();
}

uint64_t sim_now_us(void)
{
    return g_now_us;
}

uint64_t sim_uptime_us(void)
{
    return g_now_us - g_boot_us;
}

uint64_t sim_switches(void)
{
    return g_switches;
}

void sim_kernel_add_irq(const sim_irq_t *irq)
{
    if (g_nirqs == MAX_IRQS) {
        sim_fail("too many interrupt sources");
    }
    g_irqs[g_nirqs++] = *irq;
}

/* ------------------------------------------------------------------------------------------- scheduling ---- */

static void make_ready(struct sim_task *t)
{
    t->state = T_READY;
    t->order = ++g_order;
    t->wait = W_NONE;
    t->on = NULL;
    t->wake_us = NO_DEADLINE;
}

void sim_task_stall(const char *name, uint64_t from_us, uint64_t to_us)
{
    snprintf(g_stall.name, sizeof(g_stall.name), "%s", name);
    g_stall.from_us = from_us;
    g_stall.to_us = to_us;
}

static bool stalled(const struct sim_task *t)
{
    return g_now_us >= g_stall.from_us && g_now_us < g_stall.to_us && strcmp(t->name, g_stall.name) == 0;
}

static struct sim_task *best_ready(void)
{
    struct sim_task *best = NULL;
    for (size_t i = 0; i < g_ntasks; i++) {
        struct sim_task *t = g_tasks[i];
        if (t->state == T_READY && !stalled(t) && (best == NULL || t->prio > best->prio ||
                                    (t->prio == best->prio && t->order < best->order))) {
            best = t;
        }
    }
    return best;
}

/* Virtual time moves on to `to_us`: the interrupts due run, then the tasks whose delay ran out are ready. */
static void jump(uint64_t to_us)
{
    if (to_us > g_now_us) {
        g_now_us = to_us;
    }
    g_in_irq = true;
    for (size_t i = 0; i < g_nirqs; i++) {
        g_irqs[i].fire(g_irqs[i].ctx, g_now_us);
    }
    g_in_irq = false;
    for (size_t i = 0; i < g_ntasks; i++) {
        if (g_tasks[i]->state == T_BLOCKED && g_tasks[i]->wake_us <= g_now_us) {
            make_ready(g_tasks[i]);
        }
    }
}

/* Nothing ready: virtual time jumps to the next deadline or interrupt, which then run. */
static void advance(void)
{
    uint64_t next = NO_DEADLINE;
    for (size_t i = 0; i < g_ntasks; i++) {
        if (g_tasks[i]->state == T_BLOCKED && g_tasks[i]->wake_us < next) {
            next = g_tasks[i]->wake_us;
        }
    }
    for (size_t i = 0; i < g_nirqs; i++) {
        uint64_t due = g_irqs[i].next_us(g_irqs[i].ctx);
        if (due < next) {
            next = due;
        }
    }
    for (size_t i = 0; i < g_ntasks; i++) {
        if (g_tasks[i]->state == T_READY && stalled(g_tasks[i]) && g_stall.to_us < next) {
            next = g_stall.to_us; /* the stalled task runs again then */
        }
    }
    if (next == NO_DEADLINE) {
        sim_fail("every task blocked for good (deadlock)");
    }
    jump(next);
}

/* The current task has set its own state: the baton goes to the best ready task, possibly itself. */
static void schedule(void)
{
    struct sim_task *self = g_cur;
    struct sim_task *next;
    while ((next = best_ready()) == NULL) {
        advance();
    }
    if (next == self) {
        return;
    }
    g_switches++;
    g_cur = next;
    pthread_cond_signal(&next->cv);
    while (g_cur != self) {
        pthread_cond_wait(&self->cv, &g_mx);
    }
}

static void preempt_if_needed(void)
{
    if (g_in_irq) {
        return; /* the scheduler runs once the interrupts are done */
    }
    struct sim_task *best = best_ready();
    if (best != NULL && best != g_cur && best->prio > g_cur->prio) {
        make_ready(g_cur);
        schedule();
    }
}

static void block(wait_t wait, void *on, uint64_t deadline)
{
    g_cur->state = T_BLOCKED;
    g_cur->order = ++g_order;
    g_cur->wait = wait;
    g_cur->on = on;
    g_cur->wake_us = deadline;
    schedule();
}

/* The task waiting on `q` for `wait` that FreeRTOS would wake first: highest priority, then first arrived. */
static bool wake_one(void *q, wait_t wait)
{
    struct sim_task *best = NULL;
    for (size_t i = 0; i < g_ntasks; i++) {
        struct sim_task *t = g_tasks[i];
        if (t->state == T_BLOCKED && t->on == q && t->wait == wait &&
            (best == NULL || t->prio > best->prio || (t->prio == best->prio && t->order < best->order))) {
            best = t;
        }
    }
    if (best != NULL) {
        make_ready(best);
    }
    return best != NULL;
}

static uint64_t deadline_of(TickType_t ticks)
{
    return ticks == portMAX_DELAY ? NO_DEADLINE : g_now_us + (uint64_t)ticks * 1000u;
}

/* ------------------------------------------------------------------------------------------------ tasks ---- */

static struct sim_task *task_new(const char *name, UBaseType_t prio)
{
    if (g_ntasks == MAX_TASKS) {
        sim_fail("too many tasks");
    }
    struct sim_task *t = calloc(1, sizeof(*t));
    if (t == NULL) {
        sim_fail("out of memory");
    }
    pthread_cond_init(&t->cv, NULL);
    snprintf(t->name, sizeof(t->name), "%s", name);
    t->prio = prio;
    make_ready(t);
    g_tasks[g_ntasks++] = t;
    return t;
}

void sim_kernel_init(void)
{
    sim_kernel_init_at(0);
}

void sim_kernel_init_at(uint64_t boot_us)
{
    g_now_us = g_boot_us = boot_us;
    pthread_mutex_lock(&g_mx);
    g_cur = task_new("main", 1);
}

static void *task_thread(void *arg)
{
    struct sim_task *self = arg;
    pthread_mutex_lock(&g_mx);
    while (g_cur != self) {
        pthread_cond_wait(&self->cv, &g_mx);
    }
    self->fn(self->arg);
    sim_fail("the task function returned");
}

BaseType_t xTaskCreatePinnedToCore(TaskFunction_t fn, const char *name, uint32_t stack, void *arg, UBaseType_t prio,
                                   TaskHandle_t *handle, BaseType_t core)
{
    (void)stack;
    (void)core;
    struct sim_task *t = task_new(name, prio);
    t->stack = stack;
    t->fn = fn;
    t->arg = arg;
    if (pthread_create(&t->thread, NULL, task_thread, t) != 0) {
        sim_fail("thread for task %s not created", name);
    }
    if (handle != NULL) {
        *handle = t;
    }
    preempt_if_needed();
    return pdPASS;
}

void vTaskDelay(TickType_t ticks)
{
    if (ticks == 0) {
        make_ready(g_cur); /* behind the other ready tasks of the same priority */
        schedule();
        return;
    }
    block(W_DELAY, NULL, deadline_of(ticks));
}

void vTaskSuspend(TaskHandle_t task)
{
    if (task != NULL && task != g_cur) {
        task->state = T_SUSPENDED; /* never resumed: no vTaskResume here */
        return;
    }
    g_cur->state = T_SUSPENDED;
    schedule();
    sim_fail("a suspended task resumed");
}

void vTaskDelete(TaskHandle_t task)
{
    if (task != NULL && task != g_cur) {
        sim_fail("vTaskDelete of another task: not simulated");
    }
    g_cur->state = T_SUSPENDED; /* never runs again; its thread stays parked */
    schedule();
    sim_fail("a deleted task ran again");
}

UBaseType_t uxTaskGetStackHighWaterMark(TaskHandle_t task)
{
    return (task != NULL ? task : g_cur)->stack;
}

void sim_kernel_sleep(uint64_t until_us)
{
    jump(until_us);
    preempt_if_needed();
}

TickType_t xTaskGetTickCount(void)
{
    return (TickType_t)((g_now_us - g_boot_us) / 1000u);
}

/* ----------------------------------------------------------------------------------------------- queues ---- */

QueueHandle_t xQueueCreate(UBaseType_t length, UBaseType_t item_size)
{
    struct sim_queue *q = calloc(1, sizeof(*q));
    if (q == NULL) {
        return NULL;
    }
    q->buf = calloc(length, item_size);
    if (q->buf == NULL) {
        free(q);
        return NULL;
    }
    q->length = length;
    q->item_size = item_size;
    return q;
}

static bool push(QueueHandle_t q, const void *item)
{
    if (q->count == q->length) {
        return false;
    }
    memcpy(q->buf + ((q->head + q->count) % q->length) * q->item_size, item, q->item_size);
    q->count++;
    wake_one(q, W_RECV);
    return true;
}

BaseType_t xQueueSend(QueueHandle_t q, const void *item, TickType_t wait)
{
    uint64_t deadline = deadline_of(wait);
    for (;;) {
        if (push(q, item)) {
            preempt_if_needed();
            return pdTRUE;
        }
        if (wait == 0 || g_now_us >= deadline) {
            return pdFALSE;
        }
        block(W_SEND, q, deadline);
    }
}

BaseType_t xQueueSendFromISR(QueueHandle_t q, const void *item, BaseType_t *woken)
{
    bool ok = push(q, item);
    if (woken != NULL) {
        *woken = pdFALSE; /* the scheduler runs after every interrupt anyway */
    }
    return ok ? pdTRUE : pdFALSE;
}

BaseType_t xQueueReceive(QueueHandle_t q, void *item, TickType_t wait)
{
    uint64_t deadline = deadline_of(wait);
    for (;;) {
        if (q->count > 0) {
            memcpy(item, q->buf + q->head * q->item_size, q->item_size);
            q->head = (q->head + 1) % q->length;
            q->count--;
            if (wake_one(q, W_SEND)) {
                preempt_if_needed();
            }
            return pdTRUE;
        }
        if (wait == 0 || g_now_us >= deadline) {
            return pdFALSE;
        }
        block(W_RECV, q, deadline);
    }
}

BaseType_t xQueueReset(QueueHandle_t q)
{
    q->head = 0;
    q->count = 0;
    return pdPASS;
}

UBaseType_t uxQueueMessagesWaiting(QueueHandle_t q)
{
    return (UBaseType_t)q->count;
}

/* ---------------------------------------------------------------------------------------------- mutexes ---- */

SemaphoreHandle_t xSemaphoreCreateMutex(void)
{
    struct sim_queue *q = calloc(1, sizeof(*q));
    if (q != NULL) {
        q->mutex = true;
    }
    return q;
}

BaseType_t xSemaphoreTake(SemaphoreHandle_t s, TickType_t wait)
{
    if (!s->mutex) {
        sim_fail("xSemaphoreTake on something other than a mutex: not simulated");
    }
    uint64_t deadline = deadline_of(wait);
    for (;;) {
        if (s->owner == NULL) {
            s->owner = g_cur;
            return pdTRUE;
        }
        if (s->owner == g_cur) {
            sim_fail("mutex taken twice by its owner: the board would freeze");
        }
        if (wait == 0 || g_now_us >= deadline) {
            return pdFALSE;
        }
        block(W_TAKE, s, deadline);
    }
}

BaseType_t xSemaphoreGive(SemaphoreHandle_t s)
{
    if (s->owner != g_cur) {
        sim_fail("mutex given back by a task that does not hold it");
    }
    s->owner = NULL;
    if (wake_one(s, W_TAKE)) {
        preempt_if_needed();
    }
    return pdTRUE;
}

/* ----------------------------------------------------------------------------------------- event groups ---- */

EventGroupHandle_t xEventGroupCreate(void)
{
    return calloc(1, sizeof(struct sim_event_group));
}

static bool bits_met(EventBits_t have, EventBits_t want, bool all)
{
    return all ? (have & want) == want : (have & want) != 0;
}

/* As FreeRTOS: the bits each woken task waited for with clear_on_exit are cleared here, before anything else runs, and
 * each woken task returns the value the group had when its wait was met. */
EventBits_t xEventGroupSetBits(EventGroupHandle_t g, EventBits_t bits)
{
    g->bits |= bits;
    EventBits_t clear = 0;
    bool woke = false;
    for (size_t i = 0; i < g_ntasks; i++) {
        struct sim_task *t = g_tasks[i];
        if (t->state == T_BLOCKED && t->on == g && t->wait == W_BITS && bits_met(g->bits, t->bits, t->all)) {
            if (t->clear) {
                clear |= t->bits;
            }
            t->bits = g->bits;
            t->met = true;
            make_ready(t);
            woke = true;
        }
    }
    g->bits &= ~clear;
    EventBits_t now = g->bits;
    if (woke) {
        preempt_if_needed();
    }
    return now;
}

EventBits_t xEventGroupClearBits(EventGroupHandle_t g, EventBits_t bits)
{
    EventBits_t before = g->bits;
    g->bits &= ~bits;
    return before;
}

EventBits_t xEventGroupGetBits(EventGroupHandle_t g)
{
    return g->bits;
}

EventBits_t xEventGroupWaitBits(EventGroupHandle_t g, EventBits_t bits, BaseType_t clear_on_exit, BaseType_t wait_all,
                                TickType_t wait)
{
    EventBits_t have = g->bits;
    if (bits_met(have, bits, wait_all != pdFALSE)) {
        if (clear_on_exit != pdFALSE) {
            g->bits &= ~bits;
        }
        return have;
    }
    if (wait == 0) {
        return have;
    }
    g_cur->bits = bits;
    g_cur->all = wait_all != pdFALSE;
    g_cur->clear = clear_on_exit != pdFALSE;
    g_cur->met = false;
    block(W_BITS, g, deadline_of(wait));
    return g_cur->met ? g_cur->bits : g->bits; /* met: the value when it was; otherwise the timeout */
}
