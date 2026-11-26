/*
 * Host test of medianav/src/out.c, built with AddressSanitizer; the Win32 calls it makes are stubbed here.
 *   1. WriteFile fails from its second call on, as on a USB key that is full or pulled out during a long dump:
 *      the rest is dropped, nothing is written past the buffer.
 *   2. Writes succeed and the size limit is reached: the file stops at the limit, marked truncated.
 */
#include "log.h"
#include "out.h"

int printf(const char *, ...);

static unsigned write_calls, fail_from;
static DWORD bytes_accepted;

DWORD WINAPI GetModuleFileNameW(HINSTANCE module, LPWSTR path, DWORD size)
{
    (void)module;
    (void)path;
    (void)size;
    return 0;
}

HANDLE WINAPI CreateFileW(LPCWSTR path, DWORD access, DWORD share, void *security, DWORD disposition, DWORD flags,
                          HANDLE template_file)
{
    (void)path;
    (void)access;
    (void)share;
    (void)security;
    (void)disposition;
    (void)flags;
    (void)template_file;
    return (HANDLE)1;
}

BOOL WINAPI WriteFile(HANDLE file, const void *data, DWORD size, DWORD *done, void *overlapped)
{
    (void)file;
    (void)data;
    (void)overlapped;
    if (++write_calls >= fail_from) {
        *done = 0;
        return FALSE;
    }
    bytes_accepted += size;
    *done = size;
    return TRUE;
}

DWORD WINAPI SetFilePointer(HANDLE file, LONG distance, LONG *high, DWORD method)
{
    (void)file;
    (void)distance;
    (void)high;
    (void)method;
    return 0;
}

BOOL WINAPI FlushFileBuffers(HANDLE file)
{
    (void)file;
    return TRUE;
}

BOOL WINAPI CloseHandle(HANDLE file)
{
    (void)file;
    return TRUE;
}

DWORD WINAPI GetTickCount(void)
{
    return 0;
}

static Out out;

static void fill(DWORD limit, unsigned first_failing_write)
{
    write_calls = 0;
    bytes_accepted = 0;
    fail_from = first_failing_write;
    out_open(&out, L"big.txt", limit);
    char line[100];
    for (unsigned i = 0; i < sizeof line; i++)
        line[i] = 'x';
    for (unsigned i = 0; i < 5000; i++)
        out_bytes(&out, line, sizeof line);
    out_text(&out, "end");
    out_close(&out);
    printf("failed %d truncated %d written %u accepted %u writes %u\n", out.failed, out.truncated, out.written,
           bytes_accepted, write_calls);
}

int main(void)
{
    log_init(L"\\MD\\out.log");
    fill(1u << 20, 2);
    if (!out.failed || out.truncated || out.written != sizeof out.buffer || write_calls != 2)
        return 2;
    fill(20000, 1000);
    if (out.failed || !out.truncated || out.written != 20000 || bytes_accepted != 20000)
        return 3;
    return 0;
}
