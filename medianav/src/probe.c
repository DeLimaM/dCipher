/*
 * Probe: what the unit offers a program, written next to the executable.
 *
 *   probe.log      steps, system, folders, read and drawing timings (each line flushed on its own, log.c)
 *   registry.txt   the live registry (probe_registry.c)
 *
 * Read timings use probe.dat next to the executable: 512-byte sectors, each starting with its index as a 32-bit
 * little-endian word, so that every read is also checked. The probe reads files and the registry and creates
 * files only in its own folder. The window shows the step in progress, then "done" once every file is closed.
 */
#include "app.h"
#include "log.h"
#include "out.h"
#include "probe_registry.h"

#define TIMER_ID 1
#define CLOSE_AFTER_MS 120000
#define CHUNK 65536
#define SECTOR 512
#define DATA_LIMIT (4u << 20)
#define SMALL_READS 100
#define FRAMES 30
#define ROWS 12
#define LIST_LIMIT 200
#define REGISTRY_LIMIT (8u << 20)

static HWND window;
static HFONT big_font, status_font;
static int width, height;
static WCHAR status_text[96] = L"starting";
static WCHAR line[320]; /* a name or pattern of MAX_PATH characters plus the words around it */
static Out registry_out;

static void paint_status(HDC dc)
{
    RECT all = {0, 0, width, height};
    HBRUSH background = CreateSolidBrush(RGB(16, 24, 32));
    FillRect(dc, &all, background);
    DeleteObject(background);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, RGB(255, 176, 0));
    HGDIOBJ previous = SelectObject(dc, big_font);
    RECT top = all;
    top.bottom = height / 2;
    DrawTextW(dc, L"dCipher probe", -1, &top, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    SelectObject(dc, status_font);
    SetTextColor(dc, RGB(230, 230, 230));
    RECT bottom = all;
    bottom.top = height / 2;
    DrawTextW(dc, status_text, -1, &bottom, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    SelectObject(dc, previous);
}

/* Shows the step on screen and logs it before the step runs, so that a hang points at its step. */
static void status(LPCWSTR text)
{
    unsigned n = 0;
    while (text[n] && n < sizeof status_text / sizeof status_text[0] - 1) {
        status_text[n] = text[n];
        n++;
    }
    status_text[n] = 0;
    log_wide(status_text);
    HDC dc = GetDC(window);
    if (dc) {
        paint_status(dc);
        ReleaseDC(window, dc);
    }
}

static void step_system(void)
{
    OSVERSIONINFOW version = {0};
    version.dwOSVersionInfoSize = sizeof version;
    if (GetVersionExW(&version))
        wsprintfW(line, L"os %u.%u build %u platform %u", version.dwMajorVersion, version.dwMinorVersion,
                  version.dwBuildNumber, version.dwPlatformId);
    else
        wsprintfW(line, L"GetVersionExW error %u", GetLastError());
    log_wide(line);
    MEMORYSTATUS memory = {0};
    memory.dwLength = sizeof memory;
    GlobalMemoryStatus(&memory);
    wsprintfW(line, L"memory load %u, physical %u of %u KB free, virtual %u of %u KB free", memory.dwMemoryLoad,
              (DWORD)(memory.dwAvailPhys / 1024), (DWORD)(memory.dwTotalPhys / 1024),
              (DWORD)(memory.dwAvailVirtual / 1024), (DWORD)(memory.dwTotalVirtual / 1024));
    log_wide(line);
    HDC screen = GetDC(NULL);
    wsprintfW(line, L"screen %dx%d, %d bits per pixel", GetDeviceCaps(screen, HORZRES), GetDeviceCaps(screen, VERTRES),
              GetDeviceCaps(screen, BITSPIXEL));
    ReleaseDC(NULL, screen);
    log_wide(line);
}

static void step_list(LPCWSTR pattern)
{
    static WIN32_FIND_DATAW found;
    HANDLE search = FindFirstFileW(pattern, &found);
    if (search == INVALID_HANDLE_VALUE) {
        wsprintfW(line, L"list %s: error %u", pattern, GetLastError());
        log_wide(line);
        return;
    }
    unsigned count = 0;
    do {
        wsprintfW(line, L"  %s attributes %x size %u", found.cFileName, found.dwFileAttributes, found.nFileSizeLow);
        log_wide(line);
        count++;
    } while (count < LIST_LIMIT && FindNextFileW(search, &found));
    FindClose(search);
    wsprintfW(line, L"list %s: %u entries", pattern, count);
    log_wide(line);
}

static void step_registry(void)
{
    if (!out_open(&registry_out, L"registry.txt", REGISTRY_LIMIT)) {
        wsprintfW(line, L"registry.txt: error %u", GetLastError());
        log_wide(line);
        return;
    }
    RegistryStats stats;
    DWORD start = GetTickCount();
    registry_dump(&registry_out, &stats);
    out_close(&registry_out);
    wsprintfW(line, L"registry: %u keys, %u values, %u errors, %u bytes, %u ms, truncated %u, write failed %u",
              stats.keys, stats.values, stats.errors, registry_out.written, GetTickCount() - start,
              registry_out.truncated, registry_out.failed);
    log_wide(line);
}

static LPCWSTR mode_name(DWORD flags)
{
    return flags & FILE_FLAG_NO_BUFFERING ? L"unbuffered" : L"buffered";
}

static HANDLE open_data(LPCWSTR path, DWORD flags)
{
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, flags, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        wsprintfW(line, L"open %s: error %u", mode_name(flags), GetLastError());
        log_wide(line);
    }
    return file;
}

/* Counts the sectors of `buffer` whose first word is not their index in the file. */
static unsigned wrong_sectors(const DWORD *buffer, DWORD bytes, DWORD first_sector)
{
    unsigned wrong = 0;
    for (DWORD i = 0; i < bytes / SECTOR; i++)
        if (buffer[i * (SECTOR / 4)] != first_sector + i)
            wrong++;
    return wrong;
}

static void read_whole(LPCWSTR path, DWORD flags, unsigned pass, DWORD *buffer)
{
    HANDLE file = open_data(path, flags);
    if (file == INVALID_HANDLE_VALUE)
        return;
    DWORD size = GetFileSize(file, NULL);
    if (size > DATA_LIMIT)
        size = DATA_LIMIT;
    size -= size % SECTOR;
    DWORD done = 0, wrong = 0, start = GetTickCount();
    while (done < size) {
        DWORD want = size - done < CHUNK ? size - done : CHUNK, got = 0;
        if (!ReadFile(file, buffer, want, &got, NULL) || got == 0) {
            wsprintfW(line, L"read %s pass %u: error %u at %u", mode_name(flags), pass, GetLastError(), done);
            log_wide(line);
            break;
        }
        wrong += wrong_sectors(buffer, got, done / SECTOR);
        done += got;
    }
    DWORD elapsed = GetTickCount() - start;
    CloseHandle(file);
    wsprintfW(line, L"read %s pass %u: %u bytes in %u ms, %u sectors wrong", mode_name(flags), pass, done, elapsed,
              wrong);
    log_wide(line);
}

static void read_first_sector(LPCWSTR path, DWORD flags, DWORD *buffer)
{
    HANDLE file = open_data(path, flags);
    if (file == INVALID_HANDLE_VALUE)
        return;
    unsigned count = 0, wrong = 0;
    DWORD start = GetTickCount();
    for (; count < SMALL_READS; count++) {
        DWORD got = 0;
        SetFilePointer(file, 0, NULL, FILE_BEGIN);
        if (!ReadFile(file, buffer, SECTOR, &got, NULL) || got != SECTOR) {
            wsprintfW(line, L"sector %s: error %u after %u reads", mode_name(flags), GetLastError(), count);
            log_wide(line);
            break;
        }
        wrong += wrong_sectors(buffer, SECTOR, 0);
    }
    DWORD elapsed = GetTickCount() - start;
    CloseHandle(file);
    wsprintfW(line, L"sector %s: %u reads of sector 0 in %u ms, %u wrong", mode_name(flags), count, elapsed, wrong);
    log_wide(line);
}

static void step_reads(void)
{
    WCHAR path[260];
    log_beside(L"probe.dat", path, 260);
    HANDLE check = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (check == INVALID_HANDLE_VALUE) {
        wsprintfW(line, L"probe.dat: error %u, read timings skipped", GetLastError());
        log_wide(line);
        return;
    }
    CloseHandle(check);
    /* Page-aligned, as unbuffered reads may require sector-aligned buffers. */
    DWORD *buffer = VirtualAlloc(NULL, CHUNK, MEM_COMMIT, PAGE_READWRITE);
    if (!buffer) {
        wsprintfW(line, L"VirtualAlloc error %u", GetLastError());
        log_wide(line);
        return;
    }
    static const DWORD modes[] = {FILE_ATTRIBUTE_NORMAL, FILE_FLAG_NO_BUFFERING};
    for (unsigned m = 0; m < 2; m++) {
        read_whole(path, modes[m], 1, buffer);
        read_whole(path, modes[m], 2, buffer);
        read_first_sector(path, modes[m], buffer);
    }
    VirtualFree(buffer, 0, MEM_RELEASE);
}

static void draw_frame(HDC dc, HBRUSH background, unsigned frame)
{
    RECT all = {0, 0, width, height};
    FillRect(dc, &all, background);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, RGB(230, 230, 230));
    HGDIOBJ previous = SelectObject(dc, big_font);
    WCHAR text[32];
    for (unsigned row = 0; row < ROWS; row++) {
        int length = wsprintfW(text, L"%u: %u", row, frame * 37 + row);
        ExtTextOutW(dc, 20 + (int)(row % 2) * (width / 2), 10 + (int)(row / 2) * (height / 6), 0, NULL, text,
                    (UINT)length, NULL);
    }
    SelectObject(dc, previous);
}

static void step_drawing(void)
{
    HDC dc = GetDC(window);
    if (!dc) {
        wsprintfW(line, L"GetDC error %u", GetLastError());
        log_wide(line);
        return;
    }
    HBRUSH background = CreateSolidBrush(RGB(16, 24, 32));
    DWORD start = GetTickCount();
    for (unsigned frame = 0; frame < FRAMES; frame++)
        draw_frame(dc, background, frame);
    wsprintfW(line, L"draw direct: %u frames of %u texts in %u ms", FRAMES, ROWS, GetTickCount() - start);
    log_wide(line);
    HDC memory = CreateCompatibleDC(dc);
    HBITMAP bitmap = memory ? CreateCompatibleBitmap(dc, width, height) : NULL;
    if (!bitmap) {
        wsprintfW(line, L"back buffer error %u", GetLastError());
        log_wide(line);
    } else {
        HGDIOBJ previous = SelectObject(memory, bitmap);
        start = GetTickCount();
        for (unsigned frame = 0; frame < FRAMES; frame++) {
            draw_frame(memory, background, frame);
            BitBlt(dc, 0, 0, width, height, memory, 0, 0, SRCCOPY);
        }
        wsprintfW(line, L"draw back buffer: %u frames of %u texts in %u ms", FRAMES, ROWS, GetTickCount() - start);
        log_wide(line);
        SelectObject(memory, previous);
        DeleteObject(bitmap);
    }
    if (memory)
        DeleteDC(memory);
    DeleteObject(background);
    ReleaseDC(window, dc);
}

static LRESULT CALLBACK window_proc(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam)
{
    switch (message) {
    case WM_PAINT: {
        PAINTSTRUCT ps;
        HDC dc = BeginPaint(hwnd, &ps);
        paint_status(dc);
        EndPaint(hwnd, &ps);
        return 0;
    }
    case WM_ERASEBKGND:
        return 1;
    case WM_LBUTTONDOWN:
        log_line("tap");
        DestroyWindow(hwnd);
        return 0;
    case WM_TIMER:
        log_line("timeout");
        DestroyWindow(hwnd);
        return 0;
    case WM_DESTROY:
        KillTimer(hwnd, TIMER_ID);
        PostQuitMessage(0);
        return 0;
    default:
        return DefWindowProcW(hwnd, message, wparam, lparam);
    }
}

int app_main(HINSTANCE instance)
{
    log_init(L"\\MD\\probe.log");
    log_line("probe start");
    LOGFONTW font = {0};
    font.lfHeight = -56;
    font.lfWeight = FW_BOLD;
    big_font = CreateFontIndirectW(&font);
    font.lfHeight = -26;
    status_font = CreateFontIndirectW(&font);
    WNDCLASSW cls = {0};
    cls.lpfnWndProc = window_proc;
    cls.hInstance = instance;
    cls.lpszClassName = L"dCipherProbe";
    if (!RegisterClassW(&cls)) {
        log_line("RegisterClassW failed");
        return 1;
    }
    width = GetSystemMetrics(SM_CXSCREEN);
    height = GetSystemMetrics(SM_CYSCREEN);
    window = CreateWindowExW(0, cls.lpszClassName, L"dCipher probe", WS_POPUP | WS_VISIBLE, 0, 0, width, height, NULL,
                             NULL, instance, NULL);
    if (!window) {
        log_line("CreateWindowExW failed");
        return 2;
    }
    SetForegroundWindow(window);
    status(L"1/5 system");
    step_system();
    status(L"2/5 folders");
    WCHAR pattern[260];
    step_list(L"\\*");
    log_beside(L"*", pattern, 260);
    step_list(pattern);
    status(L"3/5 registry");
    step_registry();
    status(L"4/5 reads");
    step_reads();
    status(L"5/5 drawing");
    step_drawing();
    status(L"Done, files closed. Tap to close.");
    SetTimer(window, TIMER_ID, CLOSE_AFTER_MS, NULL);
    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    DeleteObject(big_font);
    DeleteObject(status_font);
    log_line("exit");
    return 0;
}
