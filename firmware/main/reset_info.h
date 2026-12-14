/* Reason for the current boot, and the crash that caused it, for the status sent to the NAS (reset_info.c). */
#pragma once

#include <stddef.h>

/* At the very start of app_main: reads back and clears the crash and the settings mark kept in RTC memory. */
void reset_info_start(void);
/* Just before board_restart(): the restart applies the NAS settings with this etag. */
void reset_info_mark_settings(const char *etag);
/* Just before board_restart(): the computer left the slcan bridge. */
void reset_info_mark_host_left(void);
/* Just before board_restart(): the next boot runs the image received over the air. */
void reset_info_mark_update(void);
/* Etag the previous boot restarted for (reset_info_mark_settings), empty otherwise. */
const char *reset_info_settings_etag(void);
/* JSON fields `,"reset":…[,"crash":{…}]` (tn_reset_json); 0 if `size` is not enough. */
size_t reset_info_json(char *out, size_t size);
/* Name of the reason for the current boot, as in the status (`reset`). */
const char *reset_info_name(void);
