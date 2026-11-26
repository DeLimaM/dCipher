/* Buffered text file next to the executable, for outputs too long to reopen and flush line by line (log.h). */
#ifndef OUT_H
#define OUT_H

#include "wince.h"

typedef struct {
    HANDLE file;
    DWORD written; /* bytes written to the file so far */
    DWORD limit;   /* writing stops past this size; `truncated` is then set */
    BOOL truncated;
    BOOL failed;   /* a WriteFile failed: that buffer and everything after it are dropped */
    unsigned used;
    char buffer[8192];
} Out;

/* Creates (or empties) `name` in the executable's folder. Returns FALSE when the file cannot be created. */
BOOL out_open(Out *out, LPCWSTR name, DWORD limit);

/* Appends bytes, ASCII text, or UTF-16 text encoded as UTF-8. */
void out_bytes(Out *out, const char *data, unsigned count);
void out_text(Out *out, const char *text);
void out_wide(Out *out, LPCWSTR text, unsigned count);

/* Appends a number in decimal, or in hexadecimal on exactly `digits` digits. */
void out_uint(Out *out, DWORD value);
void out_hex(Out *out, DWORD value, unsigned digits);

/* Writes what is buffered, flushes and closes the file. */
void out_close(Out *out);

#endif
