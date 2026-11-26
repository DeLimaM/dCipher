/*
 * Dump: copies what the unit's file system holds to the USB key, for analysis on the laptop. It is meant to be
 * the key's \MD\ULC2_recovery.exe, which the unit's launcher starts by itself when the key is plugged in.
 *
 *   <name>.log            launches (the tick is the time since the unit started), steps, free space, errors
 *   dump\registry.txt     the live registry (probe_registry.c)
 *   dump\inventory.txt    every file and folder outside the program's folder: attributes, size, path (UTF-8)
 *   dump\files\...        the copies, same tree; a copy whose size already matches is kept, so a run cut by the
 *                         ignition resumes where it stopped
 *
 * Outside its own folder the program only opens existing files for reading (shared, as the unit's programs may
 * hold them) and enumerates folders and registry keys: it writes nothing to the unit. The top-level folders are
 * copied smallest first, after the files of the root, so that a cut run has already copied the most entries.
 * A tap stops the copy between two 64 KB blocks; the files written so far stay closed and valid.
 */
#include "app.h"
#include "log.h"
#include "out.h"
#include "probe_registry.h"

#define TIMER_ID 1
#define CLOSE_AFTER_MS 120000
#define REFRESH_MS 500
#define CHUNK 65536
#define PATH_CHARS 260
#define MAX_DEPTH 24
#define MAX_TOPS 64
#define INVENTORY_LIMIT (32u << 20)
#define REGISTRY_LIMIT (8u << 20)
#define PM_REMOVE 1
#define NO_ATTRIBUTES 0xFFFFFFFFu

typedef unsigned long long Bytes;

/* A top-level entry: tops[0] gathers the files of the root, the others are folders. */
typedef struct {
    WCHAR name[PATH_CHARS];
    Bytes bytes;
    unsigned files;
} Top;

static HWND window;
static HFONT big_font, status_font;
static int width, height;
static WCHAR status_text[96] = L"starting";
static WCHAR hint_text[64] = L"";
static WCHAR line[320];
static BOOL stop, finished, quit;

static WCHAR source_root[PATH_CHARS]; /* "" on the unit: paths start at "\" */
static WCHAR own_folder[PATH_CHARS];  /* the program's folder, without its final backslash: never listed */
static WCHAR src[PATH_CHARS], dst[PATH_CHARS];
static unsigned src_len, dst_len;
static WIN32_FIND_DATAW found; /* one for every level: each level copies what it needs before going deeper */

static Top tops[MAX_TOPS];
static unsigned top_count;
static Out inventory, registry_out;
static BYTE *buffer;

static Bytes total_bytes, done_bytes;
static unsigned total_files, done_files, copied, kept, failed;
static DWORD last_refresh;

static void paint_status(HDC dc)
{
    RECT all = {0, 0, width, height};
    HBRUSH background = CreateSolidBrush(RGB(16, 24, 32));
    FillRect(dc, &all, background);
    DeleteObject(background);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, RGB(255, 176, 0));
    HGDIOBJ previous = SelectObject(dc, big_font);
    RECT part = all;
    part.bottom = height * 2 / 5;
    DrawTextW(dc, L"dCipher dump", -1, &part, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    SelectObject(dc, status_font);
    SetTextColor(dc, RGB(230, 230, 230));
    part.top = part.bottom;
    part.bottom = height * 3 / 5;
    DrawTextW(dc, status_text, -1, &part, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    part.top = part.bottom;
    part.bottom = height * 4 / 5;
    DrawTextW(dc, hint_text, -1, &part, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    SelectObject(dc, previous);
}

static void set_text(WCHAR *target, unsigned size, LPCWSTR text)
{
    unsigned n = 0;
    while (text[n] && n < size - 1) {
        target[n] = text[n];
        n++;
    }
    target[n] = 0;
}

static void repaint(void)
{
    HDC dc = GetDC(window);
    if (dc) {
        paint_status(dc);
        ReleaseDC(window, dc);
    }
}

/* Shows the step on screen and logs it before the step runs, so that a hang points at its step. */
static void status(LPCWSTR text, LPCWSTR hint)
{
    set_text(status_text, sizeof status_text / sizeof status_text[0], text);
    set_text(hint_text, sizeof hint_text / sizeof hint_text[0], hint);
    log_wide(status_text);
    repaint();
}

static DWORD megabytes(Bytes bytes)
{
    return (DWORD)(bytes >> 20);
}

/* ASCII case folding is enough: the names compared are the program's own folder and paths built from it. */
static BOOL same_path(LPCWSTR a, LPCWSTR b)
{
    for (;; a++, b++) {
        WCHAR x = *a >= L'a' && *a <= L'z' ? (WCHAR)(*a - 32) : *a;
        WCHAR y = *b >= L'a' && *b <= L'z' ? (WCHAR)(*b - 32) : *b;
        if (x != y)
            return FALSE;
        if (!x)
            return TRUE;
    }
}

/* Appends "\name" to a path; FALSE, path unchanged, when the result would not fit. */
static BOOL push(WCHAR *path, unsigned *len, LPCWSTR name)
{
    unsigned n = 0;
    while (name[n])
        n++;
    if (*len + 1 + n >= PATH_CHARS)
        return FALSE;
    path[(*len)++] = L'\\';
    for (unsigned i = 0; i < n; i++)
        path[(*len)++] = name[i];
    path[*len] = 0;
    return TRUE;
}

static void cut(WCHAR *path, unsigned *len, unsigned keep)
{
    *len = keep;
    path[keep] = 0;
}

static void log_path(LPCWSTR what, DWORD code, LPCWSTR path)
{
    wsprintfW(line, L"%s error %u: %s", what, code, path);
    log_wide(line);
}

static void step_system(void)
{
    OSVERSIONINFOW version = {0};
    version.dwOSVersionInfoSize = sizeof version;
    if (GetVersionExW(&version))
        wsprintfW(line, L"os %u.%u build %u", version.dwMajorVersion, version.dwMinorVersion, version.dwBuildNumber);
    else
        wsprintfW(line, L"GetVersionExW error %u", GetLastError());
    log_wide(line);
    MEMORYSTATUS memory = {0};
    memory.dwLength = sizeof memory;
    GlobalMemoryStatus(&memory);
    wsprintfW(line, L"memory load %u, physical %u of %u KB free", memory.dwMemoryLoad,
              (DWORD)(memory.dwAvailPhys / 1024), (DWORD)(memory.dwTotalPhys / 1024));
    log_wide(line);
}

static void step_registry(void)
{
    if (!out_open(&registry_out, L"dump\\registry.txt", REGISTRY_LIMIT)) {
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

/* Opens the listing of the folder in `src`; INVALID_HANDLE_VALUE (logged unless the folder is empty) on error. */
static HANDLE list_first(void)
{
    unsigned keep = src_len;
    HANDLE search = INVALID_HANDLE_VALUE;
    if (push(src, &src_len, L"*")) {
        search = FindFirstFileW(src, &found);
        cut(src, &src_len, keep);
        if (search == INVALID_HANDLE_VALUE && GetLastError() != ERROR_FILE_NOT_FOUND &&
            GetLastError() != ERROR_NO_MORE_FILES)
            log_path(L"list", GetLastError(), src);
    }
    return search;
}

static void inventory_entry(DWORD attributes, DWORD high, DWORD low)
{
    out_hex(&inventory, attributes, 8);
    out_text(&inventory, "\t");
    if (high) {
        out_uint(&inventory, high);
        out_text(&inventory, ":");
    }
    out_uint(&inventory, low);
    out_text(&inventory, "\t");
    out_wide(&inventory, src, PATH_CHARS);
    out_text(&inventory, "\r\n");
}

/* Lists the folder in `src` into the inventory, adding its files to `top`. */
static void inventory_folder(Top *top, unsigned depth)
{
    HANDLE search = list_first();
    if (search == INVALID_HANDLE_VALUE)
        return;
    unsigned keep = src_len;
    do {
        DWORD attributes = found.dwFileAttributes, high = found.nFileSizeHigh, low = found.nFileSizeLow;
        if (!push(src, &src_len, found.cFileName)) {
            log_path(L"path too long, skipped", 0, found.cFileName);
            failed++;
            continue;
        }
        if (same_path(src, own_folder)) {
            cut(src, &src_len, keep);
            continue;
        }
        inventory_entry(attributes, high, low);
        if (attributes & FILE_ATTRIBUTE_DIRECTORY) {
            Top *owner = top;
            if (depth == 0) {
                if (top_count == MAX_TOPS) {
                    log_path(L"too many top-level folders, skipped", 0, src);
                    cut(src, &src_len, keep);
                    continue;
                }
                owner = &tops[top_count++];
                set_text(owner->name, PATH_CHARS, found.cFileName);
            }
            if (depth + 1 < MAX_DEPTH)
                inventory_folder(owner, depth + 1);
            else
                log_path(L"depth limit, not listed", 0, src);
        } else {
            top->files++;
            if (!high)
                top->bytes += low;
        }
        cut(src, &src_len, keep);
    } while (FindNextFileW(search, &found));
    FindClose(search);
}

static void step_inventory(void)
{
    if (!out_open(&inventory, L"dump\\inventory.txt", INVENTORY_LIMIT)) {
        wsprintfW(line, L"inventory.txt: error %u", GetLastError());
        log_wide(line);
        return;
    }
    set_text(tops[0].name, PATH_CHARS, L"(root files)");
    top_count = 1;
    src_len = 0;
    set_text(src, PATH_CHARS, source_root);
    while (src[src_len])
        src_len++;
    inventory_folder(&tops[0], 0);
    out_close(&inventory);
    for (unsigned i = 0; i < top_count; i++) {
        total_files += tops[i].files;
        total_bytes += tops[i].bytes;
        wsprintfW(line, L"top %s: %u files, %u MB", tops[i].name, tops[i].files, megabytes(tops[i].bytes));
        log_wide(line);
    }
    wsprintfW(line, L"inventory: %u files, %u MB, %u bytes written, truncated %u, write failed %u", total_files,
              megabytes(total_bytes), inventory.written, inventory.truncated, inventory.failed);
    log_wide(line);
}

static void log_space(LPCWSTR path, LPCWSTR name)
{
    ULARGE_INTEGER free_bytes, total, total_free;
    if (!GetDiskFreeSpaceExW(path, &free_bytes, &total, &total_free)) {
        log_path(L"space", GetLastError(), path);
        return;
    }
    wsprintfW(line, L"space %s: %u MB free of %u MB", name,
              (free_bytes.HighPart << 12) | (free_bytes.LowPart >> 20), (total.HighPart << 12) | (total.LowPart >> 20));
    log_wide(line);
}

static void step_space(void)
{
    for (unsigned i = 1; i < top_count; i++) {
        unsigned keep = src_len;
        if (push(src, &src_len, tops[i].name))
            log_space(src, tops[i].name);
        cut(src, &src_len, keep);
    }
    log_space(own_folder, L"(key)");
}

/* Handles pending messages; TRUE once a tap asked to stop or the window is gone. */
static BOOL pump(void)
{
    MSG msg;
    while (!quit && PeekMessageW(&msg, NULL, 0, 0, PM_REMOVE)) {
        if (msg.message == WM_QUIT) {
            log_line("window closed, copy stopped");
            quit = stop = TRUE;
            break;
        }
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    return stop;
}

static void progress(BOOL force)
{
    DWORD now = GetTickCount();
    if (!force && now - last_refresh < REFRESH_MS)
        return;
    last_refresh = now;
    wsprintfW(status_text, L"%u of %u MB, file %u of %u", megabytes(done_bytes), megabytes(total_bytes), done_files,
              total_files);
    repaint();
}

/* Copies `src` to `dst` unless `dst` already has `size` bytes. */
static void copy_file(DWORD size)
{
    HANDLE existing = CreateFileW(dst, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (existing != INVALID_HANDLE_VALUE) {
        DWORD have = GetFileSize(existing, NULL);
        CloseHandle(existing);
        if (have == size) {
            kept++;
            done_files++;
            done_bytes += size;
            return;
        }
    }
    HANDLE in = CreateFileW(src, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING,
                            FILE_ATTRIBUTE_NORMAL, NULL);
    if (in == INVALID_HANDLE_VALUE) {
        log_path(L"open", GetLastError(), src);
        failed++;
        done_files++;
        done_bytes += size;
        return;
    }
    HANDLE out = CreateFileW(dst, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (out == INVALID_HANDLE_VALUE) {
        log_path(L"create", GetLastError(), dst);
        CloseHandle(in);
        failed++;
        done_files++;
        done_bytes += size;
        return;
    }
    DWORD done = 0;
    BOOL complete = FALSE, error = FALSE;
    while (!pump()) {
        DWORD got = 0, put = 0;
        if (!ReadFile(in, buffer, CHUNK, &got, NULL)) {
            wsprintfW(line, L"read error %u at %u: %s", GetLastError(), done, src);
            log_wide(line);
            error = TRUE;
            break;
        }
        if (!got) {
            complete = TRUE;
            break;
        }
        if (!WriteFile(out, buffer, got, &put, NULL) || put != got) {
            wsprintfW(line, L"write error %u at %u, copy stopped: %s", GetLastError(), done, dst);
            log_wide(line);
            error = TRUE;
            stop = TRUE;
            break;
        }
        done += got;
        done_bytes += got;
        progress(FALSE);
    }
    /* A kept copy is judged by its size alone: what was written must be on the key before the next file. */
    FlushFileBuffers(out);
    CloseHandle(out);
    CloseHandle(in);
    done_files++;
    if (!complete) {
        if (error)
            failed++;
        return;
    }
    copied++;
    if (done != size) {
        wsprintfW(line, L"size changed from %u to %u: %s", size, done, src);
        log_wide(line);
    }
    /* Keeps the overall count right when the file grew or shrank since the inventory. */
    done_bytes = done_bytes - done + size;
}

/* Creates `dst` as a folder; TRUE when it exists afterwards, whatever error code an existing folder gives. */
static BOOL make_folder(void)
{
    if (CreateDirectoryW(dst, NULL))
        return TRUE;
    DWORD error = GetLastError(), attributes = GetFileAttributesW(dst);
    if (attributes != NO_ATTRIBUTES && attributes & FILE_ATTRIBUTE_DIRECTORY)
        return TRUE;
    log_path(L"folder", error, dst);
    return FALSE;
}

/* Copies the entry named in `found` of the folder in `src`/`dst`, with its attributes and size. */
static void copy_folder(unsigned depth, BOOL files_only);

static void copy_entry(DWORD attributes, DWORD high, DWORD low, unsigned depth)
{
    if (attributes & FILE_ATTRIBUTE_DIRECTORY) {
        if (depth + 1 < MAX_DEPTH && make_folder())
            copy_folder(depth + 1, FALSE);
    } else if (high) {
        log_path(L"4 GiB or more, skipped", 0, src);
        failed++;
        done_files++;
    } else {
        copy_file(low);
    }
}

static void copy_folder(unsigned depth, BOOL files_only)
{
    HANDLE search = list_first();
    if (search == INVALID_HANDLE_VALUE)
        return;
    unsigned src_keep = src_len, dst_keep = dst_len;
    do {
        DWORD attributes = found.dwFileAttributes, high = found.nFileSizeHigh, low = found.nFileSizeLow;
        if (files_only && attributes & FILE_ATTRIBUTE_DIRECTORY)
            continue;
        if (!push(src, &src_len, found.cFileName))
            continue; /* logged by the inventory */
        if (!push(dst, &dst_len, found.cFileName)) {
            log_path(L"copy path too long, skipped", 0, src);
            failed++;
        } else if (!same_path(src, own_folder)) {
            copy_entry(attributes, high, low, depth);
        }
        cut(src, &src_len, src_keep);
        cut(dst, &dst_len, dst_keep);
    } while (!stop && FindNextFileW(search, &found));
    FindClose(search);
}

static void step_copy(void)
{
    buffer = VirtualAlloc(NULL, CHUNK, MEM_COMMIT, PAGE_READWRITE);
    if (!buffer) {
        wsprintfW(line, L"VirtualAlloc error %u", GetLastError());
        log_wide(line);
        return;
    }
    log_beside(L"dump\\files", dst, PATH_CHARS);
    dst_len = 0;
    while (dst[dst_len])
        dst_len++;
    if (!make_folder())
        return;
    /* Smallest folders first; the files of the root (tops[0]) before them. */
    for (unsigned i = 2; i < top_count; i++)
        for (unsigned j = i; j > 1 && tops[j].bytes < tops[j - 1].bytes; j--) {
            Top swap = tops[j];
            tops[j] = tops[j - 1];
            tops[j - 1] = swap;
        }
    unsigned src_keep = src_len, dst_keep = dst_len;
    copy_folder(0, TRUE);
    for (unsigned i = 1; i < top_count && !stop; i++) {
        wsprintfW(line, L"copy %s", tops[i].name);
        log_wide(line);
        if (push(src, &src_len, tops[i].name) && push(dst, &dst_len, tops[i].name) && make_folder())
            copy_folder(1, FALSE);
        cut(src, &src_len, src_keep);
        cut(dst, &dst_len, dst_keep);
    }
    VirtualFree(buffer, 0, MEM_RELEASE);
    wsprintfW(line, L"copy: %u copied, %u kept, %u failed, %u of %u MB%s", copied, kept, failed,
              megabytes(done_bytes), megabytes(total_bytes), stop ? L", stopped" : L"");
    log_wide(line);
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
        if (finished) {
            log_line("tap");
            DestroyWindow(hwnd);
        } else if (!stop) {
            log_line("tap: stop requested");
            stop = TRUE;
            set_text(hint_text, sizeof hint_text / sizeof hint_text[0], L"Stopping...");
            repaint();
        }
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

static void find_folders(void)
{
    log_beside(L"", own_folder, PATH_CHARS);
    unsigned n = 0;
    while (own_folder[n])
        n++;
    if (n && own_folder[n - 1] == L'\\')
        own_folder[n - 1] = 0;
#ifdef UNDER_CE
    source_root[0] = 0;
#else
    /* Under Wine "\" is the laptop's disk: the desktop build dumps the folder "source" next to it instead. */
    log_beside(L"source", source_root, PATH_CHARS);
#endif
}

int app_main(HINSTANCE instance)
{
    log_init(L"\\MD\\dump.log");
    log_line("dump start");
    /* The launcher starts the program on every arrival of the key: a second copy leaves at once. */
    SetLastError(0); /* the log was just opened: an existing log leaves ERROR_ALREADY_EXISTS behind */
    HANDLE mutex = CreateMutexW(NULL, FALSE, L"dCipherDump");
    if (mutex && GetLastError() == ERROR_ALREADY_EXISTS) {
        log_line("already running, exit");
        CloseHandle(mutex);
        return 0;
    }
    find_folders();
    LOGFONTW font = {0};
    font.lfHeight = -56;
    font.lfWeight = FW_BOLD;
    big_font = CreateFontIndirectW(&font);
    font.lfHeight = -26;
    status_font = CreateFontIndirectW(&font);
    WNDCLASSW cls = {0};
    cls.lpfnWndProc = window_proc;
    cls.hInstance = instance;
    cls.lpszClassName = L"dCipherDump";
    if (!RegisterClassW(&cls)) {
        log_line("RegisterClassW failed");
        return 1;
    }
    width = GetSystemMetrics(SM_CXSCREEN);
    height = GetSystemMetrics(SM_CYSCREEN);
    window = CreateWindowExW(0, cls.lpszClassName, L"dCipher dump", WS_POPUP | WS_VISIBLE, 0, 0, width, height, NULL,
                             NULL, instance, NULL);
    if (!window) {
        log_line("CreateWindowExW failed");
        return 2;
    }
    SetForegroundWindow(window);
    status(L"1/4 system", L"Keep the engine running");
    step_system();
    log_beside(L"dump", dst, PATH_CHARS);
    make_folder();
    status(L"2/4 registry", L"Keep the engine running");
    step_registry();
    status(L"3/4 inventory", L"Keep the engine running");
    step_inventory();
    step_space();
    status(L"4/4 copy", L"Tap to stop");
    step_copy();
    finished = TRUE;
    wsprintfW(line, L"%s: %u copied, %u kept, %u failed", stop ? L"Stopped" : L"Done", copied, kept, failed);
    status(line, L"Files closed. Tap to close.");
    if (!quit)
        SetTimer(window, TIMER_ID, CLOSE_AFTER_MS, NULL);
    MSG msg;
    while (!quit && GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    DeleteObject(big_font);
    DeleteObject(status_font);
    CloseHandle(mutex);
    log_line("exit");
    return 0;
}
