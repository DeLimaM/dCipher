/*
 * Dashboard: dCipher's decoded values on five full-screen pages (Drive, Engine, Trip, Dynamics, Link), read from
 * the values file next to the executable (format in values.h).
 *
 * Every TICK_MS the record is read again, unbuffered, so that the USB storage stack goes back to the key instead
 * of answering from a cache. A record is shown when its sequence changes; a record that does not parse is skipped
 * and the previous one stays. The header tells how fresh the values are: LIVE with the records per second, STALE
 * after STALE_MS without a new record (values greyed), NO DATA after LOST_MS, NO FILE or BAD FILE when nothing
 * readable came yet. The tab bar at the bottom changes page; its last tab closes the program, as does the loss of
 * the program's own file (the key pulled out). Drawing goes through an off-screen bitmap, then one BitBlt.
 *
 * No state rests on colour alone: each one has its word, and the selected tab its bar and bold label.
 */
#include "app.h"
#include "log.h"
#include "values.h"

#define TICK_MS 100
#define STALE_MS 2000
#define LOST_MS 5000
#define TIMER_ID 1
#define HEADER_H 56
#define TABS_H 80
#define GAP 4
#define TAB_COUNT 6 /* five pages and Exit */
#define BAD_READS_FOR_STATE 10
#define LOGGED_FAILURES 20
#define LOG_EVERY 50 /* records between two "seq" lines of the log */

/* Values the program computes for the Link page, after the file's. */
enum { C_RATE = VALUE_COUNT, C_LAST, C_BAD };

typedef struct {
    unsigned char height; /* pixels; 0 ends the page */
    unsigned char font;   /* index in fonts[] of the value text */
    unsigned char ids[3];
} Row;

typedef struct {
    LPCWSTR name;
    Row rows[3];
} Page;

enum { F_TITLE, F_TAB, F_TAB_SELECTED, F_LABEL, F_SMALL, F_HUGE, F_BIG, F_MEDIUM, FONT_COUNT };
static const struct {
    short height;
    short weight;
} font_specs[FONT_COUNT] = {{-30, FW_BOLD}, {-24, FW_NORMAL}, {-24, FW_BOLD}, {-22, FW_NORMAL},
                            {-18, FW_NORMAL}, {-96, FW_BOLD}, {-64, FW_BOLD}, {-44, FW_BOLD}};

static const Page pages[] = {
    {L"Drive",
     {{220, F_HUGE, {V_FUEL_L100, V_BOOST_REL_BAR, V_COOLANT}}, {124, F_MEDIUM, {V_TRIP_KM, V_TRIP_L100, V_SPEED}}}},
    {L"Engine", {{172, F_BIG, {V_COOLANT, V_INTAKE_TEMP, V_BATTERY}}, {172, F_BIG, {V_SOOT, V_REGEN_OK, V_DPF_WARNING}}}},
    {L"Trip",
     {{172, F_BIG, {V_TRIP_KM, V_TRIP_FUEL, V_TRIP_L100}},
      {172, F_BIG, {V_TRIP_AVG_SPEED, V_FUEL_LEVEL, V_OIL_DRAIN}}}},
    {L"Dynamics",
     {{172, F_BIG, {V_LAT_G, V_LONG_G, V_YAW_RATE}}, {172, F_BIG, {V_BRAKE_PRESSURE, V_STEERING, V_SPEED}}}},
    {L"Link", {{172, F_BIG, {C_RATE, C_LAST, C_BAD}}, {172, F_BIG, {V_LINK_FPS, V_LINK_AGE, V_LINK_DROPS}}}},
};
_Static_assert(sizeof pages / sizeof pages[0] == TAB_COUNT - 1, "one tab per page, then Exit");
static const LPCWSTR tab_names[TAB_COUNT] = {L"Drive", L"Engine", L"Trip", L"Dynamics", L"Link", L"Exit"};

/* Colours: background, tiles, texts; amber values, grey once stale; red boxes for alerts, always with words. */
#define C_BACKGROUND RGB(12, 16, 22)
#define C_TILE RGB(28, 36, 46)
#define C_TAB RGB(20, 26, 34)
#define C_TAB_SELECTED RGB(52, 64, 80)
#define C_TEXT RGB(230, 230, 230)
#define C_DIM RGB(150, 156, 164)
#define C_VALUE RGB(255, 176, 0)
#define C_ALERT RGB(200, 30, 30)

enum { S_NO_FILE, S_BAD_FILE, S_LIVE, S_STALE, S_LOST };
static const char *const state_names[] = {"no file", "bad file", "live", "stale", "no data"};

static HFONT fonts[FONT_COUNT];
static HDC memory_dc;
static HBITMAP memory_bitmap;
static HGDIOBJ memory_previous;
static int width, height;
static unsigned page;

static WCHAR values_path[260], module_path[260];
static HANDLE values_file = INVALID_HANDLE_VALUE;
static char *record;
static Values values;
static int have_values;
static DWORD last_change, last_second;
static unsigned records, records_this_second, rate, bad_reads, bad_in_row, failures_logged;
static int state = S_NO_FILE;
static int dirty; /* the screen needs drawing again */
static DWORD shown_age_s = 0xFFFFFFFF;

static void fill(HDC dc, int left, int top, int right, int bottom, COLORREF colour)
{
    RECT rect = {left, top, right, bottom};
    HBRUSH brush = CreateSolidBrush(colour);
    FillRect(dc, &rect, brush);
    DeleteObject(brush);
}

static void text(HDC dc, LPCWSTR string, int font, COLORREF colour, int left, int top, int right, int bottom,
                 UINT format)
{
    RECT rect = {left, top, right, bottom};
    SelectObject(dc, fonts[font]);
    SetTextColor(dc, colour);
    DrawTextW(dc, string, -1, &rect, format | DT_SINGLELINE);
}

/* Value of a tile as text: from the file, or computed for the Link page; "--" when absent. */
static void tile_value(unsigned id, LPWSTR out, DWORD now)
{
    if (id == C_RATE) {
        wsprintfW(out, L"%u", rate);
    } else if (id == C_LAST) {
        if (have_values)
            wsprintfW(out, L"%u", (unsigned)(now - last_change));
        else
            wsprintfW(out, L"--");
    } else if (id == C_BAD) {
        wsprintfW(out, L"%u", bad_reads);
    } else if (have_values && values.text[id][0]) {
        unsigned n = 0;
        for (; values.text[id][n]; n++)
            out[n] = (WCHAR)values.text[id][n];
        out[n] = 0;
    } else {
        wsprintfW(out, L"--");
    }
}

static void tile(HDC dc, unsigned id, int font, int left, int top, int right, int bottom, DWORD now)
{
    static const LPCWSTR computed_labels[] = {L"Records", L"Last record", L"Bad reads"};
    static const LPCWSTR computed_units[] = {L"/s", L"ms ago", L""};
    LPCWSTR label = id < VALUE_COUNT ? value_labels[id] : computed_labels[id - VALUE_COUNT];
    LPCWSTR unit = id < VALUE_COUNT ? value_units[id] : computed_units[id - VALUE_COUNT];
    fill(dc, left, top, right, bottom, C_TILE);
    text(dc, label, F_LABEL, C_DIM, left + 10, top + 6, right - 10, top + 34, DT_LEFT | DT_TOP);
    if (id < VALUE_COUNT && value_status[id] != STATUS_OK) {
        LPCWSTR status = value_status[id] == STATUS_UNSEEN ? L"[unseen]" : L"[unverified]";
        text(dc, status, F_SMALL, C_DIM, left + 10, bottom - 28, right - 10, bottom - 6, DT_LEFT | DT_BOTTOM);
    }
    WCHAR value[VALUE_CHARS + 8];
    tile_value(id, value, now);
    int fresh = id >= VALUE_COUNT || state == S_LIVE;
    text(dc, value, font, fresh ? C_VALUE : C_DIM, left + 6, top + 30, right - 6, bottom - 26, DT_CENTER | DT_VCENTER);
    text(dc, unit, F_LABEL, C_DIM, left + 10, bottom - 32, right - 10, bottom - 6, DT_RIGHT | DT_BOTTOM);
}

static void header(HDC dc, DWORD now)
{
    fill(dc, 0, 0, width, HEADER_H, C_BACKGROUND);
    text(dc, pages[page].name, F_TITLE, C_TEXT, 16, 0, 300, HEADER_H, DT_LEFT | DT_VCENTER);
    if (have_values && values.text[V_DPF_WARNING][0] == '1' && !values.text[V_DPF_WARNING][1]) {
        fill(dc, 300, 6, 520, HEADER_H - 6, C_ALERT);
        text(dc, L"DPF CLOGGED", F_TITLE, C_TEXT, 300, 6, 520, HEADER_H - 6, DT_CENTER | DT_VCENTER);
    }
    WCHAR status[40];
    unsigned age_s = have_values ? (unsigned)((now - last_change) / 1000) : 0;
    COLORREF colour = C_TEXT;
    switch (state) {
    case S_LIVE:
        wsprintfW(status, L"LIVE %u/s", rate);
        break;
    case S_STALE:
        wsprintfW(status, L"STALE %us", age_s);
        colour = C_VALUE;
        break;
    case S_LOST:
        wsprintfW(status, L"NO DATA %us", age_s);
        break;
    case S_BAD_FILE:
        wsprintfW(status, L"BAD FILE");
        break;
    default:
        wsprintfW(status, L"NO FILE");
        break;
    }
    if (state == S_LOST || state == S_BAD_FILE || state == S_NO_FILE)
        fill(dc, 540, 6, width - 8, HEADER_H - 6, C_ALERT);
    text(dc, status, F_TITLE, colour, 540, 6, width - 16, HEADER_H - 6, DT_RIGHT | DT_VCENTER);
}

static void tabs(HDC dc)
{
    int top = height - TABS_H;
    for (unsigned i = 0; i < TAB_COUNT; i++) {
        int left = (int)(i * (unsigned)width / TAB_COUNT), right = (int)((i + 1) * (unsigned)width / TAB_COUNT);
        int selected = i == page;
        fill(dc, left, top, right, height, C_BACKGROUND);
        fill(dc, left + GAP / 2, top + GAP, right - GAP / 2, height, selected ? C_TAB_SELECTED : C_TAB);
        if (selected)
            fill(dc, left + GAP / 2, top + GAP, right - GAP / 2, top + GAP + 6, C_VALUE);
        text(dc, tab_names[i], selected ? F_TAB_SELECTED : F_TAB, selected ? C_TEXT : C_DIM, left, top + GAP, right,
             height, DT_CENTER | DT_VCENTER);
    }
}

static void draw(HDC dc, DWORD now)
{
    SetBkMode(dc, TRANSPARENT);
    fill(dc, 0, HEADER_H, width, height - TABS_H, C_BACKGROUND);
    header(dc, now);
    int top = HEADER_H;
    for (unsigned r = 0; r < 3 && pages[page].rows[r].height; r++) {
        const Row *row = &pages[page].rows[r];
        for (unsigned c = 0; c < 3; c++) {
            int left = (int)(c * (unsigned)width / 3), right = (int)((c + 1) * (unsigned)width / 3);
            tile(dc, row->ids[c], row->font, left + GAP, top + GAP, right - GAP, top + row->height - GAP, now);
        }
        top += row->height;
    }
    tabs(dc);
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
    if (outcome != VALUES_OK) {
        bad_reads++;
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
    records++;
    records_this_second++;
    return 1;
}

/* State from the age of the last new record; the header's count of seconds is redrawn as it changes. */
static void freshness(DWORD now)
{
    if (!have_values)
        return;
    DWORD age = now - last_change;
    set_state(age >= LOST_MS ? S_LOST : age >= STALE_MS ? S_STALE : S_LIVE);
    if (state != S_LIVE && age / 1000 != shown_age_s) {
        shown_age_s = age / 1000;
        dirty = 1;
    }
}

static int key_present(void)
{
    return GetFileAttributesW(module_path) != INVALID_FILE_ATTRIBUTES;
}

static void tick(HWND window)
{
    DWORD now = GetTickCount();
    int changed = read_values(now);
    if (now - last_second >= 1000) {
        rate = records_this_second;
        records_this_second = 0;
        last_second = now;
        changed = 1;
        if (!key_present()) {
            log_line("own file gone: key pulled out");
            DestroyWindow(window);
            return;
        }
    }
    freshness(now);
    if (changed || dirty) {
        dirty = 0;
        InvalidateRect(window, NULL, FALSE);
    }
}

static void tap(HWND window, int x, int y)
{
    if (y < height - TABS_H)
        return;
    unsigned index = (unsigned)x * TAB_COUNT / (unsigned)width;
    if (index >= TAB_COUNT)
        index = TAB_COUNT - 1;
    log_wide(tab_names[index]);
    if (index == TAB_COUNT - 1) {
        DestroyWindow(window);
        return;
    }
    page = index;
    InvalidateRect(window, NULL, FALSE);
}

static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam)
{
    switch (message) {
    case WM_PAINT:
        paint(window);
        return 0;
    case WM_ERASEBKGND:
        return 1;
    case WM_TIMER:
        tick(window);
        return 0;
    case WM_LBUTTONDOWN:
        tap(window, (short)LOWORD(lparam), (short)HIWORD(lparam));
        return 0;
    case WM_DESTROY:
        KillTimer(window, TIMER_ID);
        PostQuitMessage(0);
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
    for (unsigned i = 0; i < FONT_COUNT; i++) {
        LOGFONTW font = {0};
        font.lfHeight = font_specs[i].height;
        font.lfWeight = font_specs[i].weight;
        fonts[i] = CreateFontIndirectW(&font);
    }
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
    HWND window = CreateWindowExW(0, cls.lpszClassName, L"dCipher", WS_POPUP | WS_VISIBLE, 0, 0, width, height, NULL,
                                  NULL, instance, NULL);
    if (!window) {
        log_line("CreateWindowExW failed");
        return 3;
    }
    HDC screen = GetDC(window);
    memory_dc = screen ? CreateCompatibleDC(screen) : NULL;
    memory_bitmap = memory_dc ? CreateCompatibleBitmap(screen, width, height) : NULL;
    if (memory_bitmap) {
        memory_previous = SelectObject(memory_dc, memory_bitmap);
    } else if (memory_dc) {
        DeleteDC(memory_dc);
        memory_dc = NULL;
    }
    if (screen)
        ReleaseDC(window, screen);
    log_line(memory_dc ? "window created, off-screen drawing" : "window created, direct drawing");
    SetForegroundWindow(window);
    last_second = GetTickCount();
    read_values(last_second);
    freshness(last_second);
    SetTimer(window, TIMER_ID, TICK_MS, NULL);
    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    if (values_file != INVALID_HANDLE_VALUE)
        CloseHandle(values_file);
    if (memory_dc) {
        SelectObject(memory_dc, memory_previous);
        DeleteObject(memory_bitmap);
        DeleteDC(memory_dc);
    }
    for (unsigned i = 0; i < FONT_COUNT; i++)
        DeleteObject(fonts[i]);
    VirtualFree(record, 0, MEM_RELEASE);
    log_line("exit");
    return 0;
}
