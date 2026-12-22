/*
 * Dashboard: dCipher's decoded values on three full-screen tabs (Drive, Stats, Debug), read from the values file next
 * to the executable (format in values.h).
 *
 * Drive, the main tab, keeps to what the instrument cluster does not show (drive_view.h). Stats has what each measure
 * did since the program started (stats_view.h), and a tap on its trace shows the next measure there; Debug has the
 * way of the values from the car, their age, the draw times and the board's load (debug_view.h).
 *
 * Every OPEN_TICK_MS (HIDDEN_TICK_MS while the dashboard is hidden) the record is read again, unbuffered, so that the USB storage stack goes back to the key instead
 * of answering from a cache. A record is shown when its sequence changes; a record that does not parse is skipped
 * and the previous one stays. Values are STALE after STALE_MS without a new record (greyed), NO DATA after LOST_MS,
 * NO FILE or BAD FILE when nothing readable came yet.
 *
 * Drawing goes to an off-screen bitmap, copied to the window. A tab is drawn whole when it opens; after that only the
 * zones whose picture changed are drawn and copied, once a second for Stats and Debug. The bar at the
 * bottom has the home button, which hides the dashboard, then the tabs.
 *
 * The program stays running from the key's launch until the key is pulled out (its own file gone), the dashboard
 * hidden at first. A tile of its own, topmost and never activated, covers the Radio tile of the unit's home screen
 * and opens the dashboard. Every WATCH_MS a few screen pixels tell whether the home screen shows (home.h): if so,
 * the dashboard is not in front, closed or covered by a screen of the unit, so it is hidden and the tile shown,
 * raised again above the popups that came since; on any other screen the tile hides. A tap on the tile checks the
 * screen again first, so that a tap landing on the next screen before the tile hid does not open the dashboard.
 * Nothing is sent to the unit's programs.
 *
 * No state rests on colour alone: each one has its word, and the selected tab is in reverse.
 */
#include "app.h"
#include "debug_draw.h"
#include "drive_draw.h"
#include "home.h"
#include "log.h"
#include "paint.h"
#include "stats_draw.h"
#include "tabbar.h"
#include "values.h"

#define OPEN_TICK_MS 25 /* half the time between two records: each one is seen, whatever the two clocks do */
#define HIDDEN_TICK_MS 100
#define WATCH_MS 250
#define STALE_MS 2000
#define LOST_MS 5000
#define TIMER_ID 1
#define BAD_READS_FOR_STATE 10
#define LOGGED_FAILURES 20
#define LOG_EVERY 100 /* records between two "seq" lines of the log */

enum { P_DRIVE, P_STATS, P_DEBUG, PAGE_COUNT };

#define C_TEXT RGB(230, 230, 230)
#define C_VALUE RGB(255, 176, 0)
/* The tile takes the frame and band colours of the Radio tile it covers, so that the home screen keeps its look. */
#define C_RADIO_FRAME RGB(255, 194, 0)
#define C_RADIO_BAND RGB(90, 68, 0)

static const char *const state_names[] = {"no file", "bad file", "live", "stale", "no data"};

static HDC memory_dc, backdrop_dc;
static HBITMAP backdrop_bitmap;
static HGDIOBJ backdrop_previous;
static HBITMAP memory_bitmap;
static HGDIOBJ memory_previous;
static int width, height;
static unsigned page;
static HWND panel, tile_window; /* the dashboard, and the tile that opens it */
static int panel_open, tile_shown;
static int home_was = -1; /* last result of the home screen check, -1 before the first */
static DWORD last_watch;

static WCHAR values_path[260], module_path[260];
static HANDLE values_file = INVALID_HANDLE_VALUE;
static char *record;
static Values values;
static int have_values;
static DWORD last_change, last_second;
static DWORD last_read; /* when the values file was last read */
static unsigned records, bad_in_row, failures_logged;
static int state = S_NO_FILE;
static int dirty; /* the screen needs drawing again */
static DebugMemory debug_memory;
static DebugView debug_shown;
static DriveMemory drive_memory;
static DriveView drive_shown; /* the picture in the off-screen bitmap */
static StatsMemory stats_memory;
static StatsView stats_shown;
static int stats_measure; /* the one the trace of the Stats tab shows */
static int picture_valid; /* the off-screen bitmap holds the open tab's picture */
static BatteryWatch battery_watch;
static Verdict battery_verdict;

/* ---- Pages ---- */

static int number_of(unsigned id, int *out)
{
    return have_values && drive_number(values.text[id], out);
}

/* Text of a value as a reading in hundredths. */
static Reading reading(unsigned id)
{
    Reading r = {0, 0};
    r.have = number_of(id, &r.value);
    return r;
}

static void drive_input(DriveInput *in)
{
    in->power = reading(V_POWER);
    in->torque = reading(V_TORQUE);
    in->torque_target = reading(V_TORQUE_SP);
    in->load = reading(V_LOAD);
    in->boost = reading(V_BOOST_REL_BAR);
    in->boost_target = reading(V_BOOST_SP);
    in->fuel_l100 = reading(V_FUEL_L100);
    in->fuel_lh = reading(V_FUEL_LH);
    in->coolant = reading(V_COOLANT);
    in->battery = reading(V_BATTERY);
    in->charge = reading(V_CHARGE);
    in->speed = reading(V_SPEED);
    in->lat = reading(V_LAT_G);
    in->lon = reading(V_LONG_G);
    in->dpf = reading(V_DPF_WARNING);
    in->tank = reading(V_FUEL_LEVEL);
}

static void drive_picture(DriveView *view)
{
    DriveInput in;
    SYSTEMTIME time;
    drive_input(&in);
    GetLocalTime(&time);
    drive_view(view, &in, &drive_memory, state, battery_verdict, time.wHour, time.wMinute);
}

static void debug_input(DebugInput *in)
{
    in->frames = reading(V_LINK_FPS);
    in->frame_age = reading(V_LINK_AGE);
    in->cores[0] = reading(V_LINK_CPU0);
    in->cores[1] = reading(V_LINK_CPU1);
    in->ram = reading(V_LINK_RAM);
    in->uptime = reading(V_LINK_UPTIME);
    in->firmware = have_values ? values.text[V_LINK_FIRMWARE] : NULL;
    in->table = have_values ? values.text[V_LINK_TABLE] : NULL;
}

static void debug_picture(DebugView *view)
{
    DebugInput in;
    SYSTEMTIME time;
    debug_input(&in);
    GetLocalTime(&time);
    debug_view(view, &debug_memory, &in, state, time.wHour, time.wMinute);
}

static void stats_picture(StatsView *view, DWORD now)
{
    SYSTEMTIME time;
    GetLocalTime(&time);
    stats_view(view, &stats_memory, stats_measure, state, now, time.wHour, time.wMinute);
}

static void draw(HDC dc, DWORD now)
{
    SetBkMode(dc, TRANSPARENT);
    fill(dc, 0, 0, width, TAB_BAR_TOP, C_BLACK);
    if (page == P_DRIVE) {
        drive_picture(&drive_shown);
        drive_draw(dc, &drive_shown, ZONES_ALL);
    } else if (page == P_STATS) {
        stats_picture(&stats_shown, now);
        stats_draw(dc, &stats_shown, STATS_ZONES_ALL);
    } else {
        debug_picture(&debug_shown);
        debug_draw(dc, &debug_shown, DEBUG_ZONES_ALL);
    }
    picture_valid = dc == memory_dc;
    tabbar_draw(dc, (int)page + B_DRIVE);
}

/* Copies zones of the off-screen bitmap to the window. */
static void show_zones(const RECT *rects, unsigned zones)
{
    HDC dc = GetDC(panel);
    if (!dc)
        return;
    for (; zones; zones &= zones - 1, rects++) {
        while (!(zones & 1u)) {
            zones >>= 1;
            rects++;
        }
        BitBlt(dc, rects->left, rects->top, rects->right - rects->left, rects->bottom - rects->top, memory_dc,
               rects->left, rects->top, SRCCOPY);
    }
    ReleaseDC(panel, dc);
}

/* Processor time of this thread, in units of 100 ns: a draw that takes much longer than it was held up by the unit's programs. */
static DWORD own_time(void)
{
    FILETIME created, ended, kernel, user;
    if (!GetThreadTimes(GetCurrentThread(), &created, &ended, &kernel, &user))
        return 0;
    return kernel.dwLowDateTime + user.dwLowDateTime; /* wraps after 7 min: differences stay right */
}

/* Brings the open tab on screen up to date, zone by zone, without waiting for a WM_PAINT. `fresh`: a new record was
 * read, `wait` ms after the read before. */
static void update_drive(int fresh, DWORD wait)
{
    static const RECT whole = {0, 0, SCREEN_W, TAB_BAR_TOP};
    static DriveView next;
    static RECT boxes[ZONE_COUNT];
    DWORD started = GetTickCount(), worked = own_time();
    drive_picture(&next);
    unsigned zones = drive_view_changes(&drive_shown, &next);
    if (!zones)
        return;
    drive_update(memory_dc, backdrop_dc, &drive_shown, &next, zones, boxes);
    drive_shown = next;
    if (zones == ZONES_ALL)
        show_zones(&whole, 1);
    else
        show_zones(boxes, zones);
    debug_memory_draw(&debug_memory, GetTickCount() - started, (own_time() - worked) / 10000, fresh, reading(V_LINK_AGE), wait);
}

static void update_stats(DWORD now)
{
    static StatsView next;
    stats_picture(&next, now);
    unsigned zones = stats_view_changes(&stats_shown, &next);
    if (!zones)
        return;
    stats_draw(memory_dc, &next, zones);
    stats_shown = next;
    show_zones(stats_zones, zones);
}

static void update_debug(void)
{
    static DebugView next;
    debug_picture(&next);
    unsigned zones = debug_view_changes(&debug_shown, &next);
    if (!zones)
        return;
    debug_draw(memory_dc, &next, zones);
    debug_shown = next;
    show_zones(debug_zones, zones);
}

static void paint(HWND window)
{
    PAINTSTRUCT ps;
    HDC dc = BeginPaint(window, &ps);
    DWORD now = GetTickCount();
    if (memory_dc) {
        draw(memory_dc, now);
        BitBlt(dc, 0, 0, width, height, memory_dc, 0, 0, SRCCOPY);
    } else {
        draw(dc, now);
    }
    EndPaint(window, &ps);
    debug_memory_load(&debug_memory, GetTickCount() - now);
}

static void set_state(int next)
{
    if (next == state)
        return;
    char line[48];
    const char *from = state_names[state], *to = state_names[next];
    unsigned n = 0;
    for (const char *p = "state "; *p;)
        line[n++] = *p++;
    while (*from)
        line[n++] = *from++;
    for (const char *p = " -> "; *p;)
        line[n++] = *p++;
    while (*to)
        line[n++] = *to++;
    line[n] = 0;
    log_line(line);
    state = next;
    dirty = 1;
}

/* One read of the record; returns 1 when the shown values changed. */
static int read_values(DWORD now)
{
    if (values_file == INVALID_HANDLE_VALUE) {
        values_file = CreateFileW(values_path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING,
                                  FILE_FLAG_NO_BUFFERING, NULL);
        if (values_file == INVALID_HANDLE_VALUE) {
            if (!have_values)
                set_state(S_NO_FILE);
            return 0;
        }
    }
    DWORD got = 0;
    int outcome;
    if (SetFilePointer(values_file, 0, NULL, FILE_BEGIN) != 0 ||
        !ReadFile(values_file, record, VALUES_SIZE, &got, NULL)) {
        CloseHandle(values_file);
        values_file = INVALID_HANDLE_VALUE;
        outcome = VALUES_SHORT;
    } else {
        outcome = values_parse(record, got, &values);
    }
    debug_memory_read_time(&debug_memory, GetTickCount() - now);
    if (outcome != VALUES_OK) {
        debug_memory_read(&debug_memory, 0, 0);
        if (failures_logged < LOGGED_FAILURES) {
            WCHAR line[64];
            failures_logged++;
            wsprintfW(line, L"read: %u bytes, ", got);
            unsigned n = 0;
            while (line[n])
                n++;
            for (const char *p = values_outcome(outcome); *p && n < 63; p++)
                line[n++] = (WCHAR)*p;
            line[n] = 0;
            log_wide(line);
        }
        if (++bad_in_row >= BAD_READS_FOR_STATE && !have_values)
            set_state(S_BAD_FILE);
        return 0;
    }
    bad_in_row = 0;
    debug_memory_read(&debug_memory, 1, values.seq);
    static unsigned long shown_seq;
    if (have_values && values.seq == shown_seq)
        return 0;
    shown_seq = values.seq;
    if (!have_values || records % LOG_EVERY == 0) {
        WCHAR line[40];
        wsprintfW(line, L"seq %u", (unsigned)values.seq);
        log_wide(line);
    }
    have_values = 1;
    last_change = now;
    int lat, lon;
    if (number_of(V_LAT_G, &lat) && number_of(V_LONG_G, &lon))
        drive_memory_point(&drive_memory, lat, lon);
    records++;
    return 1;
}

/* State from the age of the last new record. */
static void freshness(DWORD now)
{
    if (!have_values)
        return;
    DWORD age = now - last_change;
    set_state(age >= LOST_MS ? S_LOST : age >= STALE_MS ? S_STALE : S_LIVE);
}

/* The battery's alerts wait while the voltage stays under a threshold, dashboard shown or not; the engine runs
 * when fuel flows or the car moves. */
static void watch_battery(DWORD now)
{
    int volts, flow, speed, have = state == S_LIVE && number_of(V_BATTERY, &volts);
    int running = (number_of(V_FUEL_LH, &flow) && flow > 0) || (number_of(V_SPEED, &speed) && speed > 0);
    Verdict next = drive_battery(&battery_watch, have, have ? volts : 0, running, now);
    if (next.tone != battery_verdict.tone || next.word != battery_verdict.word)
        dirty = 1;
    battery_verdict = next;
}

static int key_present(void)
{
    return GetFileAttributesW(module_path) != INVALID_FILE_ATTRIBUTES;
}

static COLORREF screen_pixel(void *context, int x, int y)
{
    return GetPixel((HDC)context, x, y);
}

/* Checks the screen; logs the colours read each time the answer changes. */
static int home_now(void)
{
    HDC screen = GetDC(NULL);
    if (!screen)
        return 0;
    COLORREF seen[HOME_POINTS];
    int home = home_shown(screen_pixel, screen, seen);
    ReleaseDC(NULL, screen);
    if (home != home_was) {
        WCHAR line[16 + HOME_POINTS * 9]; /* "not home:", then up to 9 characters a point */
        wsprintfW(line, L"%s:", home ? L"home" : L"not home");
        unsigned n = 0;
        while (line[n])
            n++;
        for (unsigned i = 0; i < HOME_POINTS; i++)
            n += (unsigned)wsprintfW(line + n, L" %06x", (unsigned)seen[i]);
        log_wide(line);
        home_was = home;
    }
    return home;
}

static void show_tile(int show)
{
    if (show == tile_shown || !tile_window)
        return;
    ShowWindow(tile_window, show ? SW_SHOWNA : SW_HIDE);
    tile_shown = show;
    log_line(show ? "tile shown" : "tile hidden");
}

/* The timer at the pace of the dashboard, shown or hidden: set again, it takes the new period. While shown, the
 * dashboard goes just before the programs of ordinary priority, so that they do not hold up a draw. */
static void set_pace(void)
{
    SetThreadPriority(GetCurrentThread(), panel_open ? THREAD_PRIORITY_ABOVE_NORMAL : THREAD_PRIORITY_NORMAL);
    SetTimer(panel, TIMER_ID, panel_open ? OPEN_TICK_MS : HIDDEN_TICK_MS, NULL);
}

static void close_panel(const char *why)
{
    ShowWindow(panel, SW_HIDE);
    panel_open = 0;
    set_pace();
    log_line(why);
}

static void open_panel(void)
{
    show_tile(0);
    ShowWindow(panel, SW_SHOW);
    SetForegroundWindow(panel);
    panel_open = 1;
    set_pace();
    dirty = 0;
    InvalidateRect(panel, NULL, FALSE);
    log_line("open");
}

static void watch(void)
{
    if (!home_now()) {
        show_tile(0);
        return;
    }
    if (panel_open)
        close_panel("covered by the home screen: closed");
    show_tile(1);
    if (tile_window)
        SetWindowPos(tile_window, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
}

static void tile_tapped(void)
{
    if (!home_now()) {
        log_line("tile: tap off the home screen, ignored");
        show_tile(0);
        return;
    }
    open_panel();
}

static void paint_tile(HWND window)
{
    PAINTSTRUCT ps;
    HDC dc = BeginPaint(window, &ps);
    int w = RADIO_RIGHT - RADIO_LEFT, h = RADIO_BOTTOM - RADIO_TOP, band = RADIO_BAND - RADIO_TOP;
    fill(dc, 0, 0, w, h, C_RADIO_FRAME);
    fill(dc, 1, 1, w - 1, band, C_BLACK);
    fill(dc, 1, band, w - 1, h - 1, C_RADIO_BAND);
    for (int i = 0; i < 4; i++) /* bars of rising height: a gauge icon */
        fill(dc, w / 2 - 34 + i * 18, band - 18 - 12 * i, w / 2 - 22 + i * 18, band - 14, C_VALUE);
    SetBkMode(dc, TRANSPARENT);
    text(dc, L"Dashboard", FONT_24, C_TEXT, 1, band, w - 1, h - 1, DT_CENTER | DT_VCENTER);
    EndPaint(window, &ps);
}

static void tick(HWND window)
{
    DWORD now = GetTickCount();
    int fresh = read_values(now), second = now - last_second >= 1000;
    DWORD previous_read = last_read;
    last_read = now;
    if (second) {
        DebugInput board;
        debug_input(&board);
        debug_memory_second(&debug_memory, &board, state == S_LIVE, panel_open && page == P_DRIVE, now - last_second);
        last_second = now;
        if (!key_present()) {
            log_line("own file gone: key pulled out");
            DestroyWindow(window);
            return;
        }
    }
    freshness(now);
    watch_battery(now);
    DriveInput in;
    drive_input(&in);
    drive_memory_feed(&drive_memory, &in, state == S_LIVE, now);
    stats_memory_feed(&stats_memory, &in, state == S_LIVE, now);
    if (now - last_watch >= WATCH_MS) {
        last_watch = now;
        watch();
    }
    if (!panel_open || !(dirty || second || (fresh && page == P_DRIVE)))
        return;
    dirty = 0;
    if (!picture_valid)
        InvalidateRect(window, NULL, FALSE);
    else if (page == P_DRIVE)
        update_drive(fresh, GetTickCount() - previous_read);
    else if (page == P_STATS)
        update_stats(now);
    else
        update_debug();
}

static void tap(HWND window, int x, int y)
{
    int button = tabbar_hit(x, y);
    if (button < 0) {
        if (page != P_STATS || !stats_trace_hit(x, y))
            return;
        stats_measure = stats_next(stats_measure);
        log_wide(stats_names[stats_measure]);
        if (picture_valid)
            update_stats(GetTickCount());
        else
            InvalidateRect(window, NULL, FALSE);
        return;
    }
    log_wide(tabbar_names[button]);
    if (button == B_HOME) {
        close_panel("closed");
        return;
    }
    page = (unsigned)(button - B_DRIVE);
    picture_valid = 0;
    InvalidateRect(window, NULL, FALSE);
}

static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam)
{
    switch (message) {
    case WM_PAINT:
        if (window == tile_window)
            paint_tile(window);
        else
            paint(window);
        return 0;
    case WM_ERASEBKGND:
        return 1;
    case WM_TIMER:
        tick(window);
        return 0;
    case WM_LBUTTONDOWN:
        if (window == tile_window)
            tile_tapped();
        else
            tap(window, (short)LOWORD(lparam), (short)HIWORD(lparam));
        return 0;
    case WM_DESTROY:
        if (window == panel) {
            HWND own_tile = tile_window;
            tile_window = NULL;
            if (own_tile)
                DestroyWindow(own_tile);
            KillTimer(window, TIMER_ID);
            PostQuitMessage(0);
        }
        return 0;
    default:
        (void)wparam;
        return DefWindowProcW(window, message, wparam, lparam);
    }
}

int app_main(HINSTANCE instance)
{
    log_init(L"\\MD\\dash.log");
    log_line("start");
    log_beside(L"values.txt", values_path, 260);
    log_wide(values_path);
    DWORD length = GetModuleFileNameW(NULL, module_path, 260);
    if (!length || length >= 260)
        module_path[0] = 0;
    record = VirtualAlloc(NULL, VALUES_SIZE, MEM_COMMIT, PAGE_READWRITE);
    if (!record) {
        log_line("VirtualAlloc failed");
        return 1;
    }
    paint_fonts_create();
    width = GetSystemMetrics(SM_CXSCREEN);
    height = GetSystemMetrics(SM_CYSCREEN);
    WNDCLASSW cls = {0};
    cls.lpfnWndProc = window_proc;
    cls.hInstance = instance;
    cls.lpszClassName = L"dCipherDash";
    if (!RegisterClassW(&cls)) {
        log_line("RegisterClassW failed");
        return 2;
    }
    HWND window = CreateWindowExW(0, cls.lpszClassName, L"dCipher", WS_POPUP, 0, 0, width, height, NULL, NULL,
                                  instance, NULL);
    if (!window) {
        log_line("CreateWindowExW failed");
        return 3;
    }
    panel = window;
#ifndef DASH_OPEN_AT_ONCE /* defined for a preview of the pages without the unit's home screen (Wine) */
    tile_window = CreateWindowExW(WS_EX_TOPMOST | WS_EX_NOACTIVATE, cls.lpszClassName, L"dCipher tile", WS_POPUP,
                                  RADIO_LEFT, RADIO_TOP, RADIO_RIGHT - RADIO_LEFT, RADIO_BOTTOM - RADIO_TOP, NULL, NULL,
                                  instance, NULL);
#endif
    HDC screen = GetDC(window);
    memory_dc = screen ? CreateCompatibleDC(screen) : NULL;
    memory_bitmap = memory_dc ? CreateCompatibleBitmap(screen, width, height) : NULL;
    if (memory_bitmap) {
        memory_previous = SelectObject(memory_dc, memory_bitmap);
    } else if (memory_dc) {
        DeleteDC(memory_dc);
        memory_dc = NULL;
    }
    backdrop_dc = memory_dc ? CreateCompatibleDC(screen) : NULL;
    backdrop_bitmap = backdrop_dc ? CreateCompatibleBitmap(screen, BACKDROP, BACKDROP) : NULL;
    if (backdrop_bitmap) {
        backdrop_previous = SelectObject(backdrop_dc, backdrop_bitmap);
        drive_backdrop(backdrop_dc);
    } else if (backdrop_dc) {
        DeleteDC(backdrop_dc);
        backdrop_dc = NULL;
    }
    if (screen)
        ReleaseDC(window, screen);
    log_line(memory_dc ? "window created, off-screen drawing" : "window created, direct drawing");
    last_second = last_read = GetTickCount();
    read_values(last_second);
    freshness(last_second);
    if (tile_window) {
        last_watch = last_second;
        watch();
    } else {
        log_line("tile not created: dashboard opened at once");
        open_panel();
    }
    set_pace();
    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    if (values_file != INVALID_HANDLE_VALUE)
        CloseHandle(values_file);
    if (backdrop_dc) {
        SelectObject(backdrop_dc, backdrop_previous);
        DeleteObject(backdrop_bitmap);
        DeleteDC(backdrop_dc);
    }
    if (memory_dc) {
        SelectObject(memory_dc, memory_previous);
        DeleteObject(memory_bitmap);
        DeleteDC(memory_dc);
    }
    paint_fonts_delete();
    VirtualFree(record, 0, MEM_RELEASE);
    log_line("exit");
    return 0;
}
