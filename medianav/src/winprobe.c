/*
 * Window probe: what a program sees of the other programs' windows, and how a window of its own lives among them.
 *
 * The other programs are only observed: their windows are enumerated and the screen is read. They are never sent a
 * message, and SetForegroundWindow, ShowWindow, SetWindowPos and DestroyWindow are called on the probe's own
 * windows only. Their titles are not read: a window is told apart by its class, rectangle, styles and process.
 *
 *   winprobe.log            every step before it runs; a snapshot of the windows, in Z order, whenever they or the
 *                           foreground window change; taps and messages received; timings
 *   winprobe\shot-NNN.bmp   the screen, captured when the windows or the picture change
 *
 * Two windows:
 *   banner   60 pixels high, always on top, never activated; zones FULL, MOVE and CLOSE; every tap is logged
 *   panel    full screen and foreground, opened by FULL, closed by a tap or after 60 s
 *
 * It ends on CLOSE, when the key it runs from is pulled out (seen within 5 s), or by itself after 30 minutes.
 *
 * A stage that reaches into the system in a new way (screen pixels, screen capture) leaves a marker
 * file next to the executable while it runs for the first time. A marker found at start means an earlier run
 * stopped inside that stage: the stage is skipped.
 */
#include "app.h"
#include "log.h"

#define TIMER_ID 1
#define TICK_MS 250
#ifndef RUN_TICKS /* shortened by the tests: make DEFINES=-DRUN_TICKS=... */
#define RUN_TICKS 7200 /* the probe closes by itself after 30 min */
#endif
#ifndef PANEL_TICKS
#define PANEL_TICKS 240 /* the panel closes by itself after 60 s */
#endif
#define HEARTBEAT_TICKS 20 /* one "alive" line every 5 s */
#define REDRAW_TICKS 4
#define SETTLE_TICKS 2     /* a capture waits for the screen to stay unchanged this long */
#define PENDING_TICKS 12   /* ... but not longer than this */
#define MESSAGE_LIMIT 400
#define PIXELS_SLOW_MS 100
#define CAPTURE_SLOW_MS 3000
#define CHUNK 65536

#define BANNER_HEIGHT 60
#define ZONE_WIDTH 130
#define GRID_COLUMNS 6
#define GRID_ROWS 4

#define MAX_TOPS 48
#define MAX_WINS 256
#define CHILD_SHOWN 8
#define CHILD_LIMIT 64
#define NAME_CHARS 40

#define STAGE_PIXELS L"winprobe-pixels.stage"
#define STAGE_CAPTURE L"winprobe-capture.stage"

typedef struct {
    HWND handle;
    DWORD process, style, extended;
    RECT rect;
    BYTE visible, depth;
    WORD children;
    WCHAR class_name[NAME_CHARS];
} Win;

static HINSTANCE module;
static HWND banner, panel;
static HFONT label_font, text_font, big_font;
static int width, height;
static BOOL at_bottom;
static WCHAR line[400];

static HWND tops[MAX_TOPS];
static Win wins[MAX_WINS];
static unsigned top_count, win_count;
static BOOL key_seen; /* the program's file answered at start: its absence later means the key is gone */
static HWND foreground;
static DWORD last_signature;

static unsigned ticks, panel_ticks, snapshots, last_snapshot, messages;
static DWORD slowest_tick;

static BOOL pixels_on = TRUE, pixels_seen;
static DWORD last_pixels;

static BOOL captures_on = TRUE, pending = TRUE;
static unsigned pending_since, last_change, last_shot, shots, shot_index;
static HDC memory_dc;
static HBITMAP dib;
static void *dib_bits;

static DWORD id(HWND handle)
{
    return (DWORD)(UINT_PTR)handle;
}

static void say(void)
{
    log_wide(line);
}

/* Starts a stage: FALSE when the marker of an earlier run is there, else the marker is written. */
static BOOL stage_begin(LPCWSTR marker)
{
    WCHAR path[260];
    log_beside(marker, path, 260);
    if (GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES) {
        wsprintfW(line, L"%s found: an earlier run stopped in this stage, skipped", marker);
        say();
        return FALSE;
    }
    HANDLE file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file != INVALID_HANDLE_VALUE) {
        FlushFileBuffers(file);
        CloseHandle(file);
    }
    return TRUE;
}

static void stage_end(LPCWSTR marker)
{
    WCHAR path[260];
    log_beside(marker, path, 260);
    DeleteFileW(path);
}

static BOOL CALLBACK collect(HWND handle, LPARAM unused)
{
    (void)unused;
    if (top_count < MAX_TOPS)
        tops[top_count++] = handle;
    return TRUE;
}

/* Ticks between two snapshots, and between two captures: wider as they pile up, so that a screen that keeps
 * changing neither fills the key nor uses up the whole run in its first minutes. */
static unsigned snapshot_gap(void)
{
    return snapshots < 100 ? 2 : snapshots < 300 ? 4 : 20;
}

static unsigned capture_gap(void)
{
    return shots < 40 ? 8 : shots < 100 ? 20 : 60;
}

static Win *describe(HWND handle, BYTE depth)
{
    Win *win = &wins[win_count++];
    win->handle = handle;
    win->depth = depth;
    win->children = 0;
    win->process = 0;
    GetWindowThreadProcessId(handle, &win->process);
    win->style = (DWORD)GetWindowLongW(handle, GWL_STYLE);
    win->extended = (DWORD)GetWindowLongW(handle, GWL_EXSTYLE);
    win->rect.left = win->rect.top = win->rect.right = win->rect.bottom = 0;
    GetWindowRect(handle, &win->rect);
    win->visible = IsWindowVisible(handle) != 0;
    win->class_name[0] = 0;
    GetClassNameW(handle, win->class_name, NAME_CHARS);
    return win;
}

/* Top-level windows in Z order, each followed by its first children, and the foreground window. */
static void enumerate(void)
{
    top_count = 0;
    win_count = 0;
    EnumWindows(collect, 0);
    for (unsigned i = 0; i < top_count; i++) {
        Win *top = describe(tops[i], 0);
        unsigned children = 0;
        for (HWND child = GetWindow(tops[i], GW_CHILD); child && children < CHILD_LIMIT;
             child = GetWindow(child, GW_HWNDNEXT)) {
            /* A child is listed only while room is left for the top-level windows that follow. */
            if (children < CHILD_SHOWN && win_count + top_count - i <= MAX_WINS)
                describe(child, 1);
            children++;
        }
        top->children = (WORD)children;
    }
    foreground = GetForegroundWindow();
}

static DWORD mix(DWORD hash, DWORD value)
{
    for (unsigned i = 0; i < 4; i++) {
        hash = (hash ^ (value & 0xff)) * 16777619u;
        value >>= 8;
    }
    return hash;
}

static DWORD signature(void)
{
    DWORD hash = mix(2166136261u, id(foreground));
    for (unsigned i = 0; i < win_count; i++) {
        const Win *win = &wins[i];
        hash = mix(hash, id(win->handle));
        hash = mix(hash, (DWORD)win->visible | (DWORD)win->depth << 8 | (DWORD)win->children << 16);
        hash = mix(hash, (DWORD)win->rect.left ^ (DWORD)win->rect.top << 16);
        hash = mix(hash, (DWORD)win->rect.right ^ (DWORD)win->rect.bottom << 16);
        for (unsigned c = 0; c < NAME_CHARS && win->class_name[c]; c++)
            hash = mix(hash, win->class_name[c]);
    }
    return hash;
}

static void log_snapshot(void)
{
    snapshots++;
    last_snapshot = ticks;
    wsprintfW(line, L"snapshot %u: %u top-level windows, %u listed, foreground 0x%08x", snapshots, top_count, win_count,
              id(foreground));
    log_hold(line);
    for (unsigned i = 0; i < win_count; i++) {
        const Win *win = &wins[i];
        LPCWSTR own = win->handle == banner ? L" banner" : panel && win->handle == panel ? L" panel" : L"";
        wsprintfW(line, L"%s0x%08x process 0x%08x \"%s\" at %d,%d size %dx%d style %08x extended %08x%s%s%s",
                  win->depth ? L"    child " : L"  ", id(win->handle), win->process, win->class_name,
                  win->rect.left, win->rect.top, win->rect.right - win->rect.left, win->rect.bottom - win->rect.top,
                  win->style, win->extended, win->visible ? L" visible" : L"",
                  win->handle == foreground ? L" foreground" : L"", own);
        log_hold(line);
        if (win->children) {
            wsprintfW(line, L"    %u children", (unsigned)win->children);
            log_hold(line);
        }
    }
    log_release();
}

/* Enumerates; logs a snapshot when the windows changed. Returns whether they changed. */
static BOOL observe(void)
{
    enumerate();
    DWORD now = signature();
    if (now == last_signature)
        return FALSE;
    if (ticks - last_snapshot < snapshot_gap())
        return FALSE; /* seen again at the next tick */
    last_signature = now;
    log_snapshot();
    return TRUE;
}

/* First enumeration, before any window of the probe exists. */
static void first_look(void)
{
    log_line("find: AppMain, NAVI");
    wsprintfW(line, L"FindWindowW AppMain 0x%08x, NAVI 0x%08x", id(FindWindowW(L"AppMain", NULL)),
              id(FindWindowW(L"NAVI", L"NAVI")));
    say();
    log_line("enumerate: handles, classes, rectangles");
    enumerate();
    last_signature = signature();
    log_snapshot();
}

/* Reads a grid of screen pixels clear of the banner. Returns whether the picture changed since the last call. */
static BOOL sample_pixels(void)
{
    BOOL first = !pixels_seen;
    if (first) {
        if (!stage_begin(STAGE_PIXELS)) {
            pixels_on = FALSE;
            return FALSE;
        }
        log_line("pixels: GetPixel on the screen");
    }
    DWORD start = GetTickCount(), hash = 2166136261u, sample = CLR_INVALID;
    unsigned valid = 0;
    HDC screen = GetDC(NULL);
    for (int row = 0; row < GRID_ROWS; row++)
        for (int column = 0; column < GRID_COLUMNS; column++) {
            int x = width * (2 * column + 1) / (2 * GRID_COLUMNS);
            int y = BANNER_HEIGHT + 30 + row * (height - 2 * BANNER_HEIGHT - 60) / (GRID_ROWS - 1);
            sample = GetPixel(screen, x, y);
            if (sample != CLR_INVALID)
                valid++;
            hash = mix(hash, sample);
        }
    ReleaseDC(NULL, screen);
    if (first) {
        DWORD elapsed = GetTickCount() - start;
        stage_end(STAGE_PIXELS);
        pixels_seen = TRUE;
        last_pixels = hash;
        wsprintfW(line, L"pixels: %u points, %u read, in %u ms, last 0x%08x", GRID_ROWS * GRID_COLUMNS, valid, elapsed,
                  sample);
        say();
        if (!valid || elapsed > PIXELS_SLOW_MS) {
            pixels_on = FALSE;
            log_line(valid ? "pixels: too slow, off" : "pixels: none read, off");
        }
        return FALSE;
    }
    if (hash == last_pixels)
        return FALSE;
    last_pixels = hash;
    return TRUE;
}

static LPCWSTR class_of(HWND handle)
{
    for (unsigned i = 0; i < win_count; i++)
        if (wins[i].handle == handle)
            return wins[i].class_name;
    return L"";
}

static void captures_off(LPCWSTR why)
{
    captures_on = FALSE;
    wsprintfW(line, L"capture: %s, error %u, off", why, GetLastError());
    say();
    stage_end(STAGE_CAPTURE);
}

static BOOL write_all(HANDLE file, const void *data, DWORD size)
{
    const BYTE *bytes = data;
    while (size) {
        DWORD want = size < CHUNK ? size : CHUNK, done = 0;
        if (!WriteFile(file, bytes, want, &done, NULL) || done != want)
            return FALSE;
        bytes += want;
        size -= want;
    }
    return TRUE;
}

/* Copies the screen into a 16-bit image and writes it as a BMP file. */
static void capture(void)
{
    BOOL first = shots == 0;
    if (first) {
        if (!stage_begin(STAGE_CAPTURE)) {
            captures_on = FALSE;
            return;
        }
        log_line("capture: screen to bitmap");
    }
    BITMAPINFO565 info = {0};
    DWORD image = (((DWORD)width * 2 + 3) & ~3u) * (DWORD)height;
    info.biSize = 40;
    info.biWidth = width;
    info.biHeight = height; /* positive: rows from the bottom, as in the file */
    info.biPlanes = 1;
    info.biBitCount = 16;
    info.biCompression = BI_BITFIELDS;
    info.biSizeImage = image;
    info.masks[0] = 0xF800;
    info.masks[1] = 0x07E0;
    info.masks[2] = 0x001F;
    HDC screen = GetDC(NULL);
    if (!dib) {
        memory_dc = CreateCompatibleDC(screen);
        dib = CreateDIBSection(screen, &info, DIB_RGB_COLORS, &dib_bits, NULL, 0);
        if (!memory_dc || !dib || !dib_bits) {
            ReleaseDC(NULL, screen);
            captures_off(L"no bitmap");
            return;
        }
        SelectObject(memory_dc, dib);
    }
    DWORD start = GetTickCount();
    BOOL copied = BitBlt(memory_dc, 0, 0, width, height, screen, 0, 0, SRCCOPY);
    DWORD blit = GetTickCount() - start;
    ReleaseDC(NULL, screen);
    if (!copied) {
        captures_off(L"BitBlt failed");
        return;
    }
    WCHAR name[40], path[260];
    wsprintfW(name, L"winprobe\\shot-%03u.bmp", shot_index);
    log_beside(name, path, 260);
    HANDLE file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        captures_off(L"file not created");
        return;
    }
    DWORD total = 14 + sizeof info + image, offset = 14 + sizeof info;
    BYTE header[14] = {'B', 'M', (BYTE)total, (BYTE)(total >> 8), (BYTE)(total >> 16), (BYTE)(total >> 24), 0, 0, 0, 0,
                       (BYTE)offset, (BYTE)(offset >> 8), (BYTE)(offset >> 16), (BYTE)(offset >> 24)};
    start = GetTickCount();
    BOOL written = write_all(file, header, sizeof header) && write_all(file, &info, sizeof info) &&
                   write_all(file, dib_bits, image);
    FlushFileBuffers(file);
    CloseHandle(file);
    DWORD write = GetTickCount() - start;
    if (!written) {
        captures_off(L"write failed");
        DeleteFileW(path); /* a cut image would pass for a capture */
        return;
    }
    shots++;
    last_shot = ticks;
    wsprintfW(line, L"shot %s: blit %u ms, write %u ms, after snapshot %u, foreground 0x%08x \"%s\"", name, blit, write,
              snapshots, id(foreground), class_of(foreground));
    say();
    shot_index++;
    if (first) {
        stage_end(STAGE_CAPTURE);
        if (blit + write > CAPTURE_SLOW_MS) {
            captures_on = FALSE;
            log_line("capture: too slow, off");
        }
    }
}

static void fill(HDC dc, int left, int top, int right, int bottom, COLORREF color)
{
    RECT rect = {left, top, right, bottom};
    HBRUSH brush = CreateSolidBrush(color);
    FillRect(dc, &rect, brush);
    DeleteObject(brush);
}

static void text(HDC dc, int left, int top, int right, int bottom, LPCWSTR string)
{
    RECT rect = {left, top, right, bottom};
    DrawTextW(dc, string, -1, &rect, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
}

static void paint_banner(HDC dc)
{
    fill(dc, 0, 0, width, BANNER_HEIGHT, RGB(16, 24, 32));
    fill(dc, 2, 2, ZONE_WIDTH - 2, BANNER_HEIGHT - 2, RGB(56, 72, 96));
    fill(dc, ZONE_WIDTH + 2, 2, 2 * ZONE_WIDTH - 2, BANNER_HEIGHT - 2, RGB(56, 72, 96));
    fill(dc, width - ZONE_WIDTH + 2, 2, width - 2, BANNER_HEIGHT - 2, RGB(56, 72, 96));
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, RGB(255, 176, 0));
    HGDIOBJ previous = SelectObject(dc, label_font);
    text(dc, 0, 0, ZONE_WIDTH, BANNER_HEIGHT, L"FULL");
    text(dc, ZONE_WIDTH, 0, 2 * ZONE_WIDTH, BANNER_HEIGHT, L"MOVE");
    text(dc, width - ZONE_WIDTH, 0, width, BANNER_HEIGHT, L"CLOSE");
    SelectObject(dc, text_font);
    SetTextColor(dc, RGB(230, 230, 230));
    WCHAR status[96];
    wsprintfW(status, L"front: %s", class_of(foreground));
    text(dc, 2 * ZONE_WIDTH, 0, width - ZONE_WIDTH, BANNER_HEIGHT / 2, status);
    unsigned left = (RUN_TICKS - ticks) * TICK_MS / 1000;
    wsprintfW(status, L"%u win  %u snap  %u shot  %u:%02u left", top_count, snapshots, shots, left / 60, left % 60);
    text(dc, 2 * ZONE_WIDTH, BANNER_HEIGHT / 2, width - ZONE_WIDTH, BANNER_HEIGHT, status);
    SelectObject(dc, previous);
}

static void paint_panel(HDC dc)
{
    fill(dc, 0, 0, width, height, RGB(16, 24, 32));
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, RGB(255, 176, 0));
    HGDIOBJ previous = SelectObject(dc, big_font);
    text(dc, 0, 0, width, height / 2, L"dCipher window probe");
    SelectObject(dc, label_font);
    SetTextColor(dc, RGB(230, 230, 230));
    WCHAR status[96];
    wsprintfW(status, L"Full screen. Tap to go back (%u s)", (PANEL_TICKS - panel_ticks) * TICK_MS / 1000);
    text(dc, 0, height / 2, width, height, status);
    SelectObject(dc, previous);
}

static void redraw(void)
{
    HWND target = panel ? panel : banner;
    HDC dc = GetDC(target);
    if (!dc)
        return;
    if (panel)
        paint_panel(dc);
    else
        paint_banner(dc);
    ReleaseDC(target, dc);
}

static void open_panel(void)
{
    log_line("panel: hiding the banner");
    ShowWindow(banner, SW_HIDE);
    log_line("panel: creating, full screen");
    panel_ticks = 0;
    panel = CreateWindowExW(0, L"dCipherWinProbePanel", L"dCipher window probe panel", WS_POPUP | WS_VISIBLE, 0, 0,
                            width, height, NULL, NULL, module, NULL);
    if (!panel) {
        wsprintfW(line, L"panel: CreateWindowExW error %u", GetLastError());
        say();
        ShowWindow(banner, SW_SHOWNA);
        return;
    }
    BOOL taken = SetForegroundWindow(panel);
    wsprintfW(line, L"panel 0x%08x: SetForegroundWindow %d, foreground 0x%08x", id(panel), taken,
              id(GetForegroundWindow()));
    say();
}

/* The foreground is given back by destroying the panel: no window of another program is named. */
static void close_panel(void)
{
    DestroyWindow(panel);
    log_line("panel: closed, showing the banner");
    ShowWindow(banner, SW_SHOWNA);
    wsprintfW(line, L"foreground after the panel: 0x%08x", id(GetForegroundWindow()));
    say();
}

/* Whether the program's own file answers: it does not once the key is pulled out. */
static BOOL key_there(void)
{
    WCHAR path[260];
    DWORD length = GetModuleFileNameW(NULL, path, 260);
    return length && length < 260 && GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES;
}

static void finish(const char *reason)
{
    log_line(reason);
    if (panel)
        DestroyWindow(panel);
    DestroyWindow(banner);
}

static void tap(BOOL on_panel, int x, int y)
{
    if (on_panel) {
        wsprintfW(line, L"tap panel %d,%d", x, y);
        say();
        close_panel();
        return;
    }
    LPCWSTR zone = x < ZONE_WIDTH ? L"FULL" : x < 2 * ZONE_WIDTH ? L"MOVE" : x >= width - ZONE_WIDTH ? L"CLOSE" : L"none";
    wsprintfW(line, L"tap banner %d,%d zone %s", x, y, zone);
    say();
    if (x < ZONE_WIDTH) {
        open_panel();
    } else if (x < 2 * ZONE_WIDTH) {
        at_bottom = !at_bottom;
        SetWindowPos(banner, NULL, 0, at_bottom ? height - BANNER_HEIGHT : 0, 0, 0,
                     SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
        log_line(at_bottom ? "banner moved to the bottom" : "banner moved to the top");
    } else if (x >= width - ZONE_WIDTH) {
        finish("close tapped");
    }
}

static void on_tick(void)
{
    DWORD start = GetTickCount();
    ticks++;
    if (ticks >= RUN_TICKS) {
        finish("time limit");
        return;
    }
    if (panel && ++panel_ticks >= PANEL_TICKS) {
        log_line("panel: time limit");
        close_panel();
    }
    BOOL changed = observe();
    if (!panel) {
        if (pixels_on && sample_pixels())
            changed = TRUE;
        if (changed) {
            if (!pending)
                pending_since = ticks;
            pending = TRUE;
            last_change = ticks;
        }
        if (pending && captures_on && (!shots || ticks - last_shot >= capture_gap()) &&
            (ticks - last_change >= SETTLE_TICKS || ticks - pending_since >= PENDING_TICKS)) {
            pending = FALSE;
            capture();
        }
    }
    DWORD spent = GetTickCount() - start;
    if (spent > slowest_tick)
        slowest_tick = spent;
    if (ticks % HEARTBEAT_TICKS == 0) {
        if (key_seen && !key_there()) {
            finish("key gone");
            return;
        }
        wsprintfW(line, L"alive: tick %u, foreground 0x%08x, %u windows, %u snapshots, %u shots, slowest tick %u ms",
                  ticks, id(foreground), top_count, snapshots, shots, slowest_tick);
        say();
    }
    if (changed || ticks % REDRAW_TICKS == 0)
        redraw();
}

/* Activation, focus, keys, WM_COPYDATA and registered messages (broadcasts) received by the probe's windows. */
static void note_message(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam)
{
    BOOL wanted = message == WM_ACTIVATE || message == WM_SETFOCUS || message == WM_KILLFOCUS ||
                  message == WM_KEYDOWN || message == WM_KEYUP || message == WM_COPYDATA || message >= 0xC000;
    if (!wanted || messages >= MESSAGE_LIMIT)
        return;
    messages++;
    wsprintfW(line, L"message 0x%04x to 0x%08x, wparam 0x%08x, lparam 0x%08x", message, id(hwnd), (DWORD)wparam,
              (DWORD)lparam);
    say();
}

static LRESULT CALLBACK window_proc(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam)
{
    BOOL on_panel = panel && hwnd == panel;
    switch (message) {
    case WM_PAINT: {
        PAINTSTRUCT ps;
        HDC dc = BeginPaint(hwnd, &ps);
        if (on_panel)
            paint_panel(dc);
        else
            paint_banner(dc);
        EndPaint(hwnd, &ps);
        return 0;
    }
    case WM_ERASEBKGND:
        return 1;
    case WM_LBUTTONDOWN:
        tap(on_panel, (int)LOWORD(lparam), (int)HIWORD(lparam));
        return 0;
    case WM_TIMER:
        if (!on_panel)
            on_tick();
        return 0;
    case WM_DESTROY:
        if (on_panel) {
            panel = NULL;
        } else {
            KillTimer(hwnd, TIMER_ID);
            PostQuitMessage(0);
        }
        return 0;
    default:
        note_message(hwnd, message, wparam, lparam);
        return DefWindowProcW(hwnd, message, wparam, lparam);
    }
}

/* Captures are numbered after those already in the folder, so that a new run keeps the earlier ones. */
static void prepare_captures(void)
{
    WCHAR path[260], name[40];
    log_beside(L"winprobe", path, 260);
    CreateDirectoryW(path, NULL);
    for (shot_index = 1; shot_index < 1000; shot_index++) {
        wsprintfW(name, L"winprobe\\shot-%03u.bmp", shot_index);
        log_beside(name, path, 260);
        if (GetFileAttributesW(path) == INVALID_FILE_ATTRIBUTES)
            break;
    }
}

int app_main(HINSTANCE instance)
{
    log_init(L"\\MD\\winprobe.log");
    log_name(L"winprobe.log");
    log_line("winprobe start");
    /* The launcher starts the program on every arrival of the key: a second copy leaves at once. */
    SetLastError(0); /* the log was just opened: an existing log leaves ERROR_ALREADY_EXISTS behind */
    HANDLE mutex = CreateMutexW(NULL, FALSE, L"dCipherWinProbe");
    if (mutex && GetLastError() == ERROR_ALREADY_EXISTS) {
        log_line("already running, exit");
        CloseHandle(mutex);
        return 0;
    }
    module = instance;
    width = GetSystemMetrics(SM_CXSCREEN);
    height = GetSystemMetrics(SM_CYSCREEN);
    wsprintfW(line, L"screen %dx%d", width, height);
    say();
    key_seen = key_there();
    if (!key_seen)
        log_line("the program's file does not answer: the removal of the key will not be seen");
    first_look();
    prepare_captures();
    LOGFONTW font = {0};
    font.lfWeight = FW_BOLD;
    font.lfHeight = -56;
    big_font = CreateFontIndirectW(&font);
    font.lfHeight = -24;
    label_font = CreateFontIndirectW(&font);
    font.lfHeight = -18;
    text_font = CreateFontIndirectW(&font);
    WNDCLASSW cls = {0};
    cls.lpfnWndProc = window_proc;
    cls.hInstance = instance;
    cls.lpszClassName = L"dCipherWinProbePanel";
    WORD panel_class = RegisterClassW(&cls);
    cls.lpszClassName = L"dCipherWinProbe";
    if (!panel_class || !RegisterClassW(&cls)) {
        log_line("RegisterClassW failed");
        return 1;
    }
    log_line("banner: creating, topmost, not activated");
    /* Created hidden, then shown without activation: the window in the foreground keeps it. */
    banner = CreateWindowExW(WS_EX_TOPMOST | WS_EX_NOACTIVATE, cls.lpszClassName, L"dCipher window probe", WS_POPUP,
                             0, 0, width, BANNER_HEIGHT, NULL, NULL, instance, NULL);
    if (!banner) {
        wsprintfW(line, L"banner: CreateWindowExW error %u", GetLastError());
        say();
        return 2;
    }
    ShowWindow(banner, SW_SHOWNA);
    wsprintfW(line, L"banner 0x%08x: style %08x, extended %08x, foreground 0x%08x", id(banner),
              (DWORD)GetWindowLongW(banner, GWL_STYLE), (DWORD)GetWindowLongW(banner, GWL_EXSTYLE),
              id(GetForegroundWindow()));
    say();
    if (!SetTimer(banner, TIMER_ID, TICK_MS, NULL))
        log_line("SetTimer failed: no observation, CLOSE still works");
    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    if (memory_dc)
        DeleteDC(memory_dc);
    if (dib)
        DeleteObject(dib);
    DeleteObject(big_font);
    DeleteObject(label_font);
    DeleteObject(text_font);
    CloseHandle(mutex);
    wsprintfW(line, L"exit: %u ticks, %u snapshots, %u shots, %u messages", ticks, snapshots, shots, messages);
    say();
    return 0;
}
