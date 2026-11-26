/* Line log next to the executable (same name, .log). */
#ifndef LOG_H
#define LOG_H

#include "wince.h"

/* Sets the log path from the executable's path; `fallback` is used when the path cannot be read. */
void log_init(LPCWSTR fallback);

/* Gives the log the file name `name`, in the same folder. */
void log_name(LPCWSTR name);

/* Appends "<tick> <text>\r\n". The file is reopened, flushed and closed for every line, so that lines already
 * written survive a crash or a pulled USB key (the unit's USB storage profile enables write-back caching). */
void log_line(const char *text);

/* Same, from a UTF-16 string (characters above 0x7F become '?'). */
void log_wide(LPCWSTR text);

/* Adds a line to the pending block, for outputs of many lines: the block is written by log_release, or before
 * that when it is full, with one open, flush and close. Every line of a block carries the tick of its first. */
void log_hold(LPCWSTR text);

/* Writes the pending block. */
void log_release(void);

/* Path of the file `name` in the log's folder (the executable's folder), cut to `size` characters with its NUL. */
void log_beside(LPCWSTR name, LPWSTR out, unsigned size);

#endif
