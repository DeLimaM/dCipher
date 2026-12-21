/*
 * Clock, randomness, restart, reason for the boot, memory and light sleep of the ESP32-S3 (board.h).
 *
 * ESP-IDF writes the cause of a panic only to the console, lost in the car. The panic handler is therefore wrapped
 * (linker option `--wrap=esp_panic_handler`, CMakeLists.txt): the cause and the call stack addresses go to RTC
 * memory, which survives a software restart, then the original handler carries on.
 * Addresses to decode with the ELF of the same build (idf.sh build folder):
 * `xtensa-esp32s3-elf-addr2line -pfiaC -e slcan_bridge.elf <pc>…`
 */
#include <stdint.h>

#include "board.h"
#include "esp_app_desc.h"
#include "esp_attr.h"
#include "esp_cpu_utils.h"
#include "esp_debug_helpers.h"
#include "esp_heap_caps.h"
#include "esp_private/panic_internal.h"
#include "esp_random.h"
#include "esp_sleep.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "miniz.h"
#include "xtensa_context.h"

#define CRASH_MAGIC 0x43525348u /* "CRSH"; arbitrary content on a cold boot */

_Static_assert(ESP_RST_SW == 3 && ESP_RST_PANIC == 4 && ESP_RST_BROWNOUT == 9 && ESP_RST_CPU_LOCKUP == 15,
               "tn_reset_name follows the order of esp_reset_reason_t");

typedef struct {
    uint32_t magic;
    tn_crash_t crash;
} crash_record_t;

static RTC_NOINIT_ATTR crash_record_t s_record;

/* ------------------------------------------------------------------------------------- clock and system ---- */

uint64_t board_now_ms(void)
{
    return (uint64_t)(esp_timer_get_time() / 1000);
}

uint32_t board_random(void)
{
    return esp_random();
}

const char *board_firmware_version(void)
{
    return esp_app_get_description()->version;
}

void board_restart(void)
{
    esp_restart();
}

int board_reset_reason(void)
{
    return (int)esp_reset_reason();
}

void board_nap(uint32_t ms, bool *bus)
{
    esp_sleep_enable_timer_wakeup((uint64_t)ms * 1000u);
    esp_light_sleep_start();
    *bus = (esp_sleep_get_wakeup_causes() & BIT(ESP_SLEEP_WAKEUP_GPIO)) != 0;
}

/* ---------------------------------------------------------------------------------------------- crash ---- */

void __real_esp_panic_handler(panic_info_t *info);

/* Every panic goes through here before the restart: exception, abort, assert, stack overflow, watchdogs. Copy by
 * hand: in a panic, no library and no lock. */
void IRAM_ATTR __wrap_esp_panic_handler(panic_info_t *info)
{
    crash_record_t *r = &s_record;
    const char *reason = g_panic_abort ? g_panic_abort_details : info->reason;
    size_t i = 0;
    for (; reason != NULL && reason[i] != '\0' && i < TN_CRASH_REASON_SIZE - 1; i++) {
        r->crash.reason[i] = reason[i];
    }
    r->crash.reason[i] = '\0';
    r->crash.depth = 0;
    if (info->frame != NULL) {
        const XtExcFrame *xt = info->frame;
        esp_backtrace_frame_t f = {.pc = xt->pc, .sp = xt->a1, .next_pc = xt->a0, .exc_frame = xt};
        r->crash.pcs[r->crash.depth++] = esp_cpu_process_stack_pc(f.pc);
        while (r->crash.depth < TN_CRASH_DEPTH && f.next_pc != 0 && esp_backtrace_get_next_frame(&f)) {
            r->crash.pcs[r->crash.depth++] = esp_cpu_process_stack_pc(f.pc);
        }
    }
    r->magic = CRASH_MAGIC;
    __real_esp_panic_handler(info);
}

bool board_crash_take(tn_crash_t *crash)
{
    bool has = s_record.magic == CRASH_MAGIC;
    if (has) {
        *crash = s_record.crash;
        crash->reason[TN_CRASH_REASON_SIZE - 1] = '\0';
    }
    s_record.magic = 0;
    return has;
}

/* --------------------------------------------------------------------------------------------- memory ---- */

void *board_psram_alloc(size_t size)
{
    return heap_caps_malloc(size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
}

void *board_psram_calloc(size_t n, size_t size)
{
    return heap_caps_calloc(n, size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
}

/* miniz's level 2: greedy parsing, 6 probes per match. CAN sectors shrink about threefold at the lowest levels; the
 * higher ones gain little for much more time. */
#define DEFLATE_FLAGS (6 | TDEFL_GREEDY_PARSING_FLAG | TDEFL_WRITE_ZLIB_HEADER)
/* Compressed a slice at a time, with a tick of pause in between: the idle task of the core gets the CPU, and the task
 * watchdog stays fed however slow a whole chunk is. */
#define DEFLATE_SLICE (32u * 1024u)

size_t board_deflate(const void *in, size_t len, void *out, size_t cap)
{
    static tdefl_compressor *s_deflate; /* about 150 KB: allocated once, on first use */
    if (s_deflate == NULL) {
        s_deflate = board_psram_calloc(1, sizeof(*s_deflate));
    }
    if (s_deflate == NULL || tdefl_init(s_deflate, NULL, NULL, DEFLATE_FLAGS) != TDEFL_STATUS_OKAY) {
        return 0;
    }
    size_t read = 0, written = 0;
    for (;;) {
        size_t in_len = len - read < DEFLATE_SLICE ? len - read : DEFLATE_SLICE, out_len = cap - written;
        tdefl_flush flush = read + in_len == len ? TDEFL_FINISH : TDEFL_NO_FLUSH;
        tdefl_status st = tdefl_compress(s_deflate, (const uint8_t *)in + read, &in_len, (uint8_t *)out + written,
                                         &out_len, flush);
        read += in_len;
        written += out_len;
        if (st == TDEFL_STATUS_DONE) {
            return read == len ? written : 0;
        }
        if (st != TDEFL_STATUS_OKAY || (in_len == 0 && out_len == 0)) {
            return 0; /* an error, or `out` full */
        }
        vTaskDelay(1);
    }
}

board_ram_t board_ram_internal(void)
{
    return (board_ram_t){
        .free = (uint32_t)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
        .min = (uint32_t)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
        .largest = (uint32_t)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL),
    };
}

board_ram_t board_ram_psram(void)
{
    return (board_ram_t){
        .free = (uint32_t)heap_caps_get_free_size(MALLOC_CAP_SPIRAM),
        .min = (uint32_t)heap_caps_get_minimum_free_size(MALLOC_CAP_SPIRAM),
        .largest = 0,
    };
}

void board_ram_on_refused(board_ram_refused_t callback)
{
    heap_caps_register_failed_alloc_callback(callback);
}

void board_ram_watch(bool on)
{
    if (on) {
        heap_caps_monitor_local_minimum_free_size_start();
    } else {
        heap_caps_monitor_local_minimum_free_size_stop();
    }
}
