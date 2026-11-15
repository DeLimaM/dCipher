/*
 * Raison du démarrage en cours (esp_reset_reason), et cause du plantage qui l'a provoqué.
 *
 * ESP-IDF n'écrit la cause d'une panique que sur la console, perdue en voiture. Le gestionnaire de panique est donc
 * enveloppé (option de l'éditeur de liens `--wrap=esp_panic_handler`, CMakeLists.txt) : la cause et les adresses de
 * la pile d'appels vont en mémoire RTC, qui survit au redémarrage logiciel, puis le gestionnaire d'origine continue.
 * Adresses à traduire avec l'ELF du même build : `xtensa-esp32s3-elf-addr2line -pfiaC -e slcan_bridge.elf <pc>…` (dossier de build d'idf.sh).
 */
#include "reset_info.h"

#include <stdbool.h>
#include <stdint.h>

#include "esp_attr.h"
#include "esp_private/panic_internal.h"
#include "esp_system.h"
#include "sdkconfig.h"
#include "sleep_mode.h"
#include "tripnet.h"
#if CONFIG_IDF_TARGET_ARCH_XTENSA
#include "esp_cpu_utils.h"
#include "esp_debug_helpers.h"
#include "xtensa_context.h"
#endif

#define CRASH_MAGIC 0x43525348u /* « CRSH » ; contenu quelconque au démarrage à froid */

_Static_assert(ESP_RST_SW == 3 && ESP_RST_PANIC == 4 && ESP_RST_BROWNOUT == 9 && ESP_RST_CPU_LOCKUP == 15,
               "tn_reset_name suit l'ordre de esp_reset_reason_t");

typedef struct {
    uint32_t magic;
    tn_crash_t crash;
} crash_record_t;

static RTC_NOINIT_ATTR crash_record_t s_record;
static tn_crash_t s_crash;
static bool s_has_crash;
static const char *s_reset = "unknown";

void __real_esp_panic_handler(panic_info_t *info);

/* Toute panique passe ici avant le redémarrage : exception, abort, assert, pile débordée, chiens de garde. Copie à la
 * main : en panique, ni bibliothèque ni verrou. */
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
    s_reset = tn_reset_name((int)esp_reset_reason(), sleep_mode_woke());
    s_has_crash = s_record.magic == CRASH_MAGIC;
    if (s_has_crash) {
        s_crash = s_record.crash;
        s_crash.reason[TN_CRASH_REASON_SIZE - 1] = '\0';
    }
    s_record.magic = 0;
}

size_t reset_info_json(char *out, size_t size)
{
    return tn_reset_json(out, size, s_reset, s_has_crash ? &s_crash : NULL);
}
