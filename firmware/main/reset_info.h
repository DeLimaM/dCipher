/* Reason for the current boot, and the crash that caused it, for the status sent to the NAS (reset_info.c). */
#pragma once

#include <stddef.h>

/* At the very start of app_main: reads back and clears the crash kept in RTC memory. */
void reset_info_start(void);
/* JSON fields `,"reset":…[,"crash":{…}]` (tn_reset_json); 0 if `size` is not enough. */
size_t reset_info_json(char *out, size_t size);
