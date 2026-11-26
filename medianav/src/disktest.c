/*
 * Large file round trip on the volume the program runs from, for the eMMC model of the virtual unit (medianav/vm)
 * and its test. One WriteFile of SIZE bytes then a flush make the storage driver send multiple-block writes larger
 * than its two DMA buffers (2 x 16 KiB); the file is then read back and compared, and a second, small file is
 * written to show that the volume still answers. Log lines, in order:
 *   start, written <bytes>, flushed, read ok (or mismatch at <offset>, short read <bytes>), second ok, exit
 * Virtual unit only: the Makefile keeps it off the USB key.
 */
#include "app.h"
#include "log.h"

#define SIZE (200 * 1024)

static BYTE pattern(unsigned i)
{
    return (BYTE)(i * 7 + (i >> 9));
}

static void log_number(const char *text, unsigned value)
{
    WCHAR line[64];
    WCHAR wide[32];
    unsigned at = 0;
    while (text[at] && at < 31) {
        wide[at] = (WCHAR)text[at];
        at++;
    }
    wide[at] = 0;
    wsprintfW(line, L"%s %u", wide, value);
    log_wide(line);
}

static int write_file(LPCWSTR path, const BYTE *data, DWORD size)
{
    HANDLE file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        return 0;
    }
    DWORD written = 0;
    BOOL ok = WriteFile(file, data, size, &written, NULL) && written == size;
    if (ok && size == SIZE) {
        log_number("written", written);
    }
    ok = ok && FlushFileBuffers(file);
    CloseHandle(file);
    return ok;
}

int app_main(HINSTANCE instance)
{
    (void)instance;
    log_init(L"\\Storage Card\\disktest.log");
    log_line("start");
    BYTE *data = VirtualAlloc(NULL, SIZE, MEM_COMMIT, PAGE_READWRITE);
    BYTE *back = VirtualAlloc(NULL, SIZE, MEM_COMMIT, PAGE_READWRITE);
    if (!data || !back) {
        log_line("no memory");
        return 1;
    }
    for (unsigned i = 0; i < SIZE; i++) {
        data[i] = pattern(i);
    }
    WCHAR path[260];
    log_beside(L"disktest.dat", path, 260);
    if (!write_file(path, data, SIZE)) {
        log_line("write failed");
        return 1;
    }
    log_line("flushed");

    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    DWORD got = 0;
    if (file == INVALID_HANDLE_VALUE || !ReadFile(file, back, SIZE, &got, NULL)) {
        log_line("read failed");
        return 1;
    }
    CloseHandle(file);
    if (got != SIZE) {
        log_number("short read", got);
        return 1;
    }
    for (unsigned i = 0; i < SIZE; i++) {
        if (back[i] != data[i]) {
            log_number("mismatch at", i);
            return 1;
        }
    }
    log_line("read ok");

    log_beside(L"disktest2.dat", path, 260);
    if (!write_file(path, data, 512)) {
        log_line("second write failed");
        return 1;
    }
    log_line("second ok");
    log_line("exit");
    return 0;
}
