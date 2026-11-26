#include "log.h"

#define LINE_CHARS 380 /* longest text of a held line; a line with its tick and line end stays under LINE_ROOM */
#define LINE_ROOM 400

static WCHAR log_path[260];
static char block[8192];
static unsigned block_used;
static DWORD block_tick;

void log_init(LPCWSTR fallback)
{
    DWORD len = GetModuleFileNameW(NULL, log_path, 250);
    if (len == 0 || len >= 250) {
        unsigned i = 0;
        while (fallback[i] && i < 259) {
            log_path[i] = fallback[i];
            i++;
        }
        log_path[i] = 0;
        return;
    }
    unsigned dot = len;
    while (dot && log_path[dot] != L'.' && log_path[dot] != L'\\')
        dot--;
    if (log_path[dot] != L'.')
        dot = len;
    log_path[dot] = L'.';
    log_path[dot + 1] = L'l';
    log_path[dot + 2] = L'o';
    log_path[dot + 3] = L'g';
    log_path[dot + 4] = 0;
}

void log_name(LPCWSTR name)
{
    WCHAR path[260];
    log_beside(name, path, 260);
    unsigned i = 0;
    do
        log_path[i] = path[i];
    while (path[i++]);
}

static void append(const char *data, unsigned count)
{
    HANDLE file = CreateFileW(log_path, GENERIC_WRITE, FILE_SHARE_READ, NULL, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE)
        return;
    DWORD written;
    SetFilePointer(file, 0, NULL, FILE_END);
    WriteFile(file, data, count, &written, NULL);
    FlushFileBuffers(file);
    CloseHandle(file);
}

/* Writes the decimal digits of `tick` and a space at `out`, returns their count (11 at most). */
static unsigned put_tick(char *out, DWORD tick)
{
    char digits[10];
    unsigned d = 0, n = 0;
    do {
        digits[d++] = (char)('0' + tick % 10);
        tick /= 10;
    } while (tick && d < sizeof digits);
    while (d)
        out[n++] = digits[--d];
    out[n++] = ' ';
    return n;
}

void log_line(const char *text)
{
    char line[200];
    unsigned n = put_tick(line, GetTickCount());
    while (*text && n < sizeof line - 2)
        line[n++] = *text++;
    line[n++] = '\r';
    line[n++] = '\n';
    append(line, n);
}

void log_wide(LPCWSTR text)
{
    char narrow[190];
    unsigned n = 0;
    while (text[n] && n < sizeof narrow - 1) {
        narrow[n] = text[n] < 0x80 ? (char)text[n] : '?';
        n++;
    }
    narrow[n] = 0;
    log_line(narrow);
}

void log_hold(LPCWSTR text)
{
    if (block_used > sizeof block - LINE_ROOM)
        log_release();
    if (!block_used)
        block_tick = GetTickCount();
    block_used += put_tick(block + block_used, block_tick);
    for (unsigned i = 0; text[i] && i < LINE_CHARS; i++)
        block[block_used++] = text[i] < 0x80 ? (char)text[i] : '?';
    block[block_used++] = '\r';
    block[block_used++] = '\n';
}

void log_release(void)
{
    if (block_used)
        append(block, block_used);
    block_used = 0;
}

void log_beside(LPCWSTR name, LPWSTR out, unsigned size)
{
    unsigned dir = 0;
    for (unsigned i = 0; log_path[i]; i++)
        if (log_path[i] == L'\\')
            dir = i + 1;
    unsigned n = 0;
    while (n < dir && n < size - 1) {
        out[n] = log_path[n];
        n++;
    }
    while (*name && n < size - 1)
        out[n++] = *name++;
    out[n] = 0;
}
