/*
 * Reason for the current boot, and the crash that caused it (board_crash_take).
 *
 * A restart that applies the NAS settings (auto_mode.c) leaves its etag in RTC memory: the boot after it is named
 * "settings", and the board does not restart a second time for the same settings. The bridge left by the computer
 * (main.c) leaves a mark too: the boot after it is named "host_left", and so does the restart on an image received
 * over the air ("update").
 */
#include "reset_info.h"

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "board.h"
#include "esp_attr.h"
#include "sleep_mode.h"
#include "tripconf.h"
#include "tripnet.h"

#define SETTINGS_MAGIC 0x53455453u /* "SETS" */
#define HOST_LEFT_MAGIC 0x4C454654u /* "LEFT" */
#define UPDATE_MAGIC 0x55504454u    /* "UPDT" */

typedef struct {
    uint32_t magic;
    char etag[TCFG_ETAG_SIZE];
} settings_record_t;

static RTC_NOINIT_ATTR settings_record_t s_settings_record;
static RTC_NOINIT_ATTR uint32_t s_host_left;
static char s_settings_etag[TCFG_ETAG_SIZE];
static tn_crash_t s_crash;
static bool s_has_crash;
static const char *s_reset = "unknown";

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
    s_reset = tn_reset_name(board_reset_reason(), sleep_mode_wake(), mark);
    s_has_crash = board_crash_take(&s_crash);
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

const char *reset_info_name(void)
{
    return s_reset;
}
