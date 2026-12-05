#include "key_bus.h"

#include <stdatomic.h>
#include <string.h>

#include "buslink.h"
#include "esp_attr.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "format_cases.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "keylive.h"
#include "live_table.h"

#define QUEUE_PACKETS 8
#define TICK_MS 20
#define BUS_CORE 1
#define BUS_PRIORITY 4
#define BUS_STACK 8192 /* the decoding's formulas, and printf on doubles */
#define SELFTEST_FRAMES 5000

static const char *TAG = "link";

typedef struct {
    uint16_t len;
    uint8_t channel;
    uint32_t at_ms;
    uint8_t data[BL_PACKET_MAX];
} packet;

static QueueHandle_t queue;
static atomic_uint saves, queue_full, oversize;

static key_bus_transport hooks;

/* Bus task only. */
static bl_rx_t rx;

static probe_link shared;
static portMUX_TYPE shared_lock = portMUX_INITIALIZER_UNLOCKED;

/* The decoding, in PSRAM: table and state from key_bus_values_start, then the bus task's alone. */
static live_table_t *table;
static live_state_t *state;
static keylive_t live;
static probe_values values; /* under shared_lock */

/* The last record written, for the TinyUSB task. */
static uint8_t *record;
static uint32_t record_seq;
static SemaphoreHandle_t record_lock;

static uint32_t now_ms(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000);
}

void key_bus_deliver(const uint8_t *data, size_t len, uint8_t channel)
{
    EXT_RAM_BSS_ATTR static packet p; /* the transport's single caller; PSRAM as below */
    if (queue == NULL || len == 0)
        return;
    if (len > BL_PACKET_MAX) {
        atomic_fetch_add(&oversize, 1);
        return;
    }
    p.len = (uint16_t)len;
    p.channel = channel;
    p.at_ms = now_ms();
    memcpy(p.data, data, len);
    if (xQueueSend(queue, &p, 0) != pdTRUE)
        atomic_fetch_add(&queue_full, 1);
}

static uint64_t clock_us(void)
{
    return (uint64_t)esp_timer_get_time();
}

/* The next record, if the bus brought something since the last (bus task, or key_bus_values_start before it). */
static void write_record(uint32_t now)
{
    EXT_RAM_BSS_ATTR static uint8_t out[RECORD_SIZE];
    uint32_t seq = keylive_record(&live, now, rx.lost_packets, out);
    if (seq == 0)
        return;
    xSemaphoreTake(record_lock, portMAX_DELAY);
    memcpy(record, out, RECORD_SIZE);
    record_seq = seq;
    xSemaphoreGive(record_lock);
}

/* Times the decoding and checks this C library's number formatting, on a state of its own. */
static void self_test(void)
{
    live_state_t *scratch = heap_caps_malloc(sizeof *scratch, MALLOC_CAP_SPIRAM);
    if (scratch == NULL)
        return;
    keylive_selftest_result r;
    keylive_selftest(table, scratch, SELFTEST_FRAMES, clock_us, KEYLIVE_FORMAT_CASES,
                     sizeof KEYLIVE_FORMAT_CASES / sizeof KEYLIVE_FORMAT_CASES[0], KEYLIVE_PARSE_CASES,
                     sizeof KEYLIVE_PARSE_CASES / sizeof KEYLIVE_PARSE_CASES[0], &r);
    heap_caps_free(scratch);
    ESP_LOGI(TAG, "self-test: %u frames in %u us, formatting %u/%u wrong, reading %u/%u wrong", (unsigned)r.frames,
             (unsigned)r.decode_us, (unsigned)r.formats_bad, (unsigned)r.formats, (unsigned)r.numbers_bad,
             (unsigned)r.numbers);
    taskENTER_CRITICAL(&shared_lock);
    values.test_frames = r.frames;
    values.test_us = r.decode_us;
    values.formats = r.formats;
    values.formats_bad = r.formats_bad;
    values.numbers = r.numbers;
    values.numbers_bad = r.numbers_bad;
    taskEXIT_CRITICAL(&shared_lock);
}

static void publish(void)
{
    probe_link l = {
        .packets = rx.packets,
        .probes = rx.probes,
        .frames = rx.frames,
        .lost_packets = rx.lost_packets,
        .lost_frames = rx.lost_frames,
        .lost_frames_saving = rx.lost_frames_saving,
        .restarts = rx.restarts,
        .stale = rx.stale,
        .bad = rx.bad + atomic_load(&oversize),
        .queue_full = atomic_load(&queue_full),
        .gap_max_ms = rx.gap_max_ms,
        .last_packet_ms = rx.last_ms,
    };
    if (hooks.counters)
        hooks.counters(&l);
    uint32_t stack_free = (uint32_t)uxTaskGetStackHighWaterMark(NULL);
    taskENTER_CRITICAL(&shared_lock);
    shared = l;
    values.frames = live.frames;
    values.records = live.records;
    values.resets = live.resets;
    values.formula_errors = state->formula_errors;
    values.stack_free = stack_free;
    taskEXIT_CRITICAL(&shared_lock);
}

static void bus_task(void *argument)
{
    (void)argument;
    /* In PSRAM when the build allows it (CONFIG_SPIRAM_ALLOW_BSS_SEG_EXTERNAL_MEMORY): tasks only touch it. */
    EXT_RAM_BSS_ATTR static packet p;
    unsigned seen_saves = 0;
    self_test();
    uint32_t next_record = now_ms();
    for (;;) {
        if (hooks.turn && hooks.turn(now_ms()))
            bl_rx_unsync(&rx);
        if (xQueueReceive(queue, &p, pdMS_TO_TICKS(TICK_MS)) == pdTRUE) {
            unsigned s = atomic_load(&saves);
            bl_header_t h;
            if (bl_rx_packet(&rx, p.data, p.len, p.at_ms, s != seen_saves, &h)) {
                bool sent_on = h.channel >= BL_CHANNEL_FIRST && h.channel <= BL_CHANNEL_LAST;
                if (hooks.heard)
                    hooks.heard(sent_on ? h.channel : p.channel, p.at_ms);
                keylive_packet(&live, &h, p.at_ms);
            }
            seen_saves = s;
        }
        uint32_t now = now_ms();
        if ((int32_t)(now - next_record) >= 0) {
            write_record(now);
            next_record += KEYLIVE_PERIOD_MS;
            if ((int32_t)(now - next_record) >= 0)
                next_record = now + KEYLIVE_PERIOD_MS; /* late: no burst to catch up */
        }
        publish();
    }
}

bool key_bus_values_start(void)
{
    table = heap_caps_malloc(sizeof *table, MALLOC_CAP_SPIRAM);
    state = heap_caps_malloc(sizeof *state, MALLOC_CAP_SPIRAM);
    record = heap_caps_malloc(RECORD_SIZE, MALLOC_CAP_SPIRAM);
    record_lock = xSemaphoreCreateMutex();
    unsigned bad = 0;
    if (table == NULL || state == NULL || record == NULL || record_lock == NULL) {
        ESP_LOGE(TAG, "no memory for the decoding: no values");
        return false;
    }
    if (!live_table_parse(LIVE_TABLE_DEFAULT, sizeof LIVE_TABLE_DEFAULT - 1, table, &bad)) {
        ESP_LOGE(TAG, "decoding table refused at line %u: no values", bad);
        return false;
    }
    keylive_init(&live, table, state, now_ms());
    write_record(now_ms());
    values.source = PROBE_VALUES_BUS;
    ESP_LOGI(TAG, "decoding table %s, %u signals, %u values", table->etag, table->nsignals, table->noutputs);
    return true;
}

bool key_bus_open(void)
{
    if (record_seq == 0) {
        ESP_LOGE(TAG, "no link");
        return false;
    }
    QueueHandle_t q = xQueueCreateWithCaps(QUEUE_PACKETS, sizeof(packet), MALLOC_CAP_SPIRAM);
    if (q == NULL) {
        ESP_LOGE(TAG, "no link");
        return false;
    }
    bl_rx_init(&rx);
    queue = q;
    return true;
}

void key_bus_run(const key_bus_transport *transport, bool psram_stack)
{
    if (queue == NULL)
        return;
    if (transport)
        hooks = *transport;
    publish();
    BaseType_t made = psram_stack ? xTaskCreatePinnedToCoreWithCaps(bus_task, "link", BUS_STACK, NULL, BUS_PRIORITY, NULL,
                                                                     BUS_CORE, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
                                  : xTaskCreatePinnedToCore(bus_task, "link", BUS_STACK, NULL, BUS_PRIORITY, NULL, BUS_CORE);
    if (made != pdPASS)
        ESP_LOGE(TAG, "no memory for the task: no link");
}

void key_bus_snapshot(probe_link *out)
{
    taskENTER_CRITICAL(&shared_lock);
    *out = shared;
    taskEXIT_CRITICAL(&shared_lock);
}

uint32_t key_bus_record(uint8_t out[RECORD_SIZE])
{
    if (record_lock == NULL)
        return 0;
    xSemaphoreTake(record_lock, portMAX_DELAY);
    uint32_t seq = record_seq;
    if (seq != 0)
        memcpy(out, record, RECORD_SIZE);
    xSemaphoreGive(record_lock);
    return seq;
}

void key_bus_values(probe_values *out)
{
    taskENTER_CRITICAL(&shared_lock);
    *out = values;
    taskEXIT_CRITICAL(&shared_lock);
}

void key_bus_saved(void)
{
    atomic_fetch_add(&saves, 1);
}
