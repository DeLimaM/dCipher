/*
 * Reason for the current boot (esp_reset_reason), and cause of the crash that triggered it.
 *
 * ESP-IDF writes the cause of a panic only to the console, lost in the car. The panic handler is therefore wrapped
 * (linker option `--wrap=esp_panic_handler`, CMakeLists.txt): the cause and the call stack addresses go to RTC
 * memory, which survives a software restart, then the original handler carries on.
 * Addresses to decode with the ELF of the same build (idf.sh build folder):
 * `xtensa-esp32s3-elf-addr2line -pfiaC -e slcan_bridge.elf <pc>…`
 *
 * A restart that applies the NAS settings (auto_mode.c) leaves its etag in RTC memory as well: the boot after it is
 * named "settings", and the board does not restart a second time for the same settings. The bridge left by the
 * computer (main.c) leaves a mark too: the boot after it is named "host_left", and so does the restart on an image
 * received over the air ("update").
 */
#include "reset_info.h"

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "esp_attr.h"
#include "esp_private/panic_internal.h"
#include "esp_system.h"
#include "sdkconfig.h"
#include "sleep_mode.h"
#include "tripconf.h"
#include "tripnet.h"
#if CONFIG_IDF_TARGET_ARCH_XTENSA
#include "esp_cpu_utils.h"
#include "esp_debug_helpers.h"
#include "xtensa_context.h"
#endif

#define CRASH_MAGIC 0x43525348u    /* "CRSH"; arbitrary content on a cold boot */
#define SETTINGS_MAGIC 0x53455453u /* "SETS" */
#define HOST_LEFT_MAGIC 0x4C454654u /* "LEFT" */
#define UPDATE_MAGIC 0x55504454u    /* "UPDT" */

_Static_assert(ESP_RST_SW == 3 && ESP_RST_PANIC == 4 && ESP_RST_BROWNOUT == 9 && ESP_RST_CPU_LOCKUP == 15,
               "tn_reset_name follows the order of esp_reset_reason_t");

typedef struct {
    uint32_t magic;
    tn_crash_t crash;
} crash_record_t;

typedef struct {
    uint32_t magic;
    char etag[TCFG_ETAG_SIZE];
} settings_record_t;

static RTC_NOINIT_ATTR crash_record_t s_record;
static RTC_NOINIT_ATTR settings_record_t s_settings_record;
static RTC_NOINIT_ATTR uint32_t s_host_left;
static char s_settings_etag[TCFG_ETAG_SIZE];
static tn_crash_t s_crash;
static bool s_has_crash;
static const char *s_reset = "unknown";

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
#if CONFIG_IDF_TARGET_ARCH_XTENSA
    if (info->frame != NULL) {
        const XtExcFrame *xt = info->frame;
        esp_backtrace_frame_t f = {.pc = xt->pc, .sp = xt->a1, .next_pc = xt->a0, .exc_frame = xt};
        r->crash.pcs[r->crash.depth++] = esp_cpu_process_stack_pc(f.pc);
        while (r->crash.depth < TN_CRASH_DEPTH && f.next_pc != 0 && esp_backtrace_get_next_frame(&f)) {
            r->crash.pcs[r->crash.depth++] = esp_cpu_process_stack_pc(f.pc);
        }
    }
#endif
    r->magic = CRASH_MAGIC;
    __real_esp_panic_handler(info);
}

void reset_info_start(void)
{
    bool for_settings = s_settings_record.magic == SETTINGS_MAGIC;
    if (for_settings) {
        memcpy(s_settings_etag, s_settings_record.etag, sizeof(s_settings_etag));
        s_settings_etag[TCFG_ETAG_SIZE - 1] = '\0';
    }
    s_settings_record.magic = 0;
    tn_mark_t mark = for_settings                  ? TN_MARK_SETTINGS
                     : s_host_left == HOST_LEFT_MAGIC ? TN_MARK_HOST_LEFT
                     : s_host_left == UPDATE_MAGIC    ? TN_MARK_UPDATE
                                                      : TN_MARK_NONE;
    s_host_left = 0;
    s_reset = tn_reset_name((int)esp_reset_reason(), sleep_mode_wake(), mark);
    s_has_crash = s_record.magic == CRASH_MAGIC;
    if (s_has_crash) {
        s_crash = s_record.crash;
        s_crash.reason[TN_CRASH_REASON_SIZE - 1] = '\0';
    }
    s_record.magic = 0;
}

void reset_info_mark_settings(const char *etag)
{
    snprintf(s_settings_record.etag, sizeof(s_settings_record.etag), "%s", etag);
    s_settings_record.magic = SETTINGS_MAGIC;
}

void reset_info_mark_host_left(void)
{
    s_host_left = HOST_LEFT_MAGIC;
}

void reset_info_mark_update(void)
{
    s_host_left = UPDATE_MAGIC; /* same RTC word: a restart has one reason */
}

const char *reset_info_settings_etag(void)
{
    return s_settings_etag;
}

size_t reset_info_json(char *out, size_t size)
{
    return tn_reset_json(out, size, s_reset, s_has_crash ? &s_crash : NULL);
}
