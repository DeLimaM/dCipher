/*
 * Dashboard: dCipher's decoded values on five full-screen pages (Drive, Engine, Trip, Dynamics, Link), read from
 * the values file next to the executable (format in values.h).
 *
 * Drive, the main page, keeps to what the instrument cluster does not show: power, torque and boost on the left,
 * coolant, consumption and battery on the right, each with a bar on its scale, and the G-G diagram in the middle
 * (rules and memory in drive.h). Consumption shows in L/h with IDLE when the car stands still. A value past a
 * threshold frames its tile in the colour of its word; the colours avoid green, yellow and cyan. Engine has the
 * coolant over the last 10 min and the boost against its target; Trip the peaks, time at idle and warm-up since
 * the program started; Dynamics the G-G diagram, yaw, brake, steering and peaks.
 *
 * Every TICK_MS the record is read again, unbuffered, so that the USB storage stack goes back to the key instead
 * of answering from a cache. A record is shown when its sequence changes; a record that does not parse is skipped
 * and the previous one stays. The header tells how fresh the values are: LIVE with the records per second, STALE
 * after STALE_MS without a new record (values greyed), NO DATA after LOST_MS, NO FILE or BAD FILE when nothing
 * readable came yet; the clock of the unit is on the right. The tab bar at the bottom changes page; its last tab,
 * Close, hides the dashboard. Drawing goes through an off-screen bitmap, then one BitBlt; the time a paint of the
 * Drive page takes, the costliest, is shown on the Link page.
 *
 * The program stays running from the key's launch until the key is pulled out (its own file gone), the dashboard
 * hidden at first. A tile of its own, topmost and never activated, covers the Radio tile of the unit's home screen
 * and opens the dashboard. Every WATCH_MS a few screen pixels tell whether the home screen shows (home.h): if so,
 * the dashboard is not in front, closed or covered by a screen of the unit, so it is hidden and the tile shown,
 * raised again above the popups that came since; on any other screen the tile hides. A tap on the tile checks the
 * screen again first, so that a tap landing on the next screen before the tile hid does not open the dashboard.
 * Nothing is sent to the unit's programs.
 *
 * No state rests on colour alone: each one has its word, and the selected tab its bar and bold label.
 */
#include "app.h"
#include "drive.h"
#include "home.h"
#include "log.h"
#include "values.h"

#define TICK_MS 100
#define WATCH_MS 250
#define STALE_MS 2000
#define LOST_MS 5000
#define TIMER_ID 1
#define HEADER_H 56
#define TABS_H 80
#define GAP 4
#define TAB_COUNT 6 /* five pages and Close */
#define BAD_READS_FOR_STATE 10
#define LOGGED_FAILURES 20
#define LOG_EVERY 50 /* records between two "seq" lines of the log */

/* Values the program computes for the Link page, after the file's. */
enum { C_RATE = VALUE_COUNT, C_LAST, C_BAD, C_DRAW, C_DRAW_MAX, C_DRAW_AVERAGE };

enum { P_DRIVE, P_ENGINE, P_TRIP, P_DYNAMICS, P_LINK, PAGE_COUNT };
_Static_assert(PAGE_COUNT == TAB_COUNT - 1, "one tab per page, then Close");

enum {
    F_TAB,
    F_TAB_BAR,
    F_STATE,
    F_CLOCK,
    F_GAUGE_LABEL,
    F_GAUGE_VALUE,
    F_GAUGE_UNIT,
    F_WORD,
    F_GG,
    F_GG_STATE,
    F_TILE_VALUE,
    F_TILE_UNIT,
    F_READING,
    FONT_COUNT
};
static const struct {
    short height;
    short weight;
} font_specs[FONT_COUNT] = {{-24, FW_NORMAL}, {-22, FW_BOLD}, {-20, FW_BOLD}, {-34, FW_BOLD}, {-19, FW_BOLD},
                            {-50, FW_BOLD},   {-20, FW_BOLD}, {-14, FW_BOLD}, {-16, FW_BOLD}, {-40, FW_BOLD},
                            {-42, FW_BOLD},   {-18, FW_BOLD}, {-26, FW_BOLD}};
static const LPCWSTR tab_names[TAB_COUNT] = {L"Drive", L"Engine", L"Trip", L"Dynamics", L"Link", L"Close"};

/* Colours for a poor screen: black background, white values, light bold labels; blue for the low end of a scale
 * (cold, engine braking), orange to watch, red for an alert, each with its word. */
#define C_BACKGROUND RGB(0, 0, 0)
#define C_WHITE RGB(255, 255, 255)
#define C_LIGHT RGB(200, 206, 214)
#define C_GREYED RGB(138, 146, 156)
#define C_FAINT RGB(107, 118, 133)
#define C_TRAIL RGB(160, 168, 178)
#define C_TRACK RGB(26, 31, 38)
#define C_TRACK_EDGE RGB(125, 136, 150)
#define C_BORDER RGB(86, 97, 111)
#define C_NEUTRAL RGB(240, 242, 245)
#define C_LOW RGB(91, 140, 255)
#define C_WATCH RGB(255, 149, 0)
#define C_RED RGB(255, 31, 61)
#define C_TEXT RGB(230, 230, 230)
#define C_VALUE RGB(255, 176, 0)
/* The tile takes the frame and band colours of the Radio tile it covers, so that the home screen keeps its look. */
#define C_RADIO_FRAME RGB(255, 194, 0)
#define C_RADIO_BAND RGB(90, 68, 0)
#define C_BLACK RGB(0, 0, 0)

enum { S_NO_FILE, S_BAD_FILE, S_LIVE, S_STALE, S_LOST };
static const char *const state_names[] = {"no file", "bad file", "live", "stale", "no data"};

static HFONT fonts[FONT_COUNT];
static HDC memory_dc;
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
static unsigned records, records_this_second, rate, bad_reads, bad_in_row, failures_logged;
static int state = S_NO_FILE;
static int dirty; /* the screen needs drawing again */
static DWORD shown_age_s = 0xFFFFFFFF;
static unsigned shown_minute = 0xFFFF;
static DWORD draw_last, draw_max, draw_total, draws; /* milliseconds a paint of the Drive page took */
static GgMemory gg;
static TripMemory trip;
static BatteryWatch battery_watch;
static Verdict battery_verdict;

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
    } else if (id == C_DRAW || id == C_DRAW_MAX || id == C_DRAW_AVERAGE) {
        if (!draws)
            wsprintfW(out, L"--");
        else
            wsprintfW(out, L"%u",
                      (unsigned)(id == C_DRAW ? draw_last : id == C_DRAW_MAX ? draw_max : draw_total / draws));
    } else if (have_values && values.text[id][0]) {
        unsigned n = 0;
        for (; values.text[id][n]; n++)
            out[n] = (WCHAR)values.text[id][n];
        out[n] = 0;
    } else {
        wsprintfW(out, L"--");
    }
}

static unsigned wide_length(LPCWSTR string)
{
    unsigned n = 0;
    while (string[n])
        n++;
    return n;
}

/* Header: freshness on the left (a coloured box when not live), the DPF alert, the unit's clock on the right. */
static void header(HDC dc, DWORD now)
{
    fill(dc, 0, 0, width, HEADER_H, C_BACKGROUND);
    WCHAR status[40];
    unsigned age_s = have_values ? (unsigned)((now - last_change) / 1000) : 0;
    COLORREF box = C_RED;
    switch (state) {
    case S_LIVE:
        wsprintfW(status, L"LIVE");
        box = C_BACKGROUND;
        break;
    case S_STALE:
        wsprintfW(status, L"STALE %us", age_s);
        box = C_WATCH;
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
    int right = 8 + 34 + 13 * (int)wide_length(status);
    if (box != C_BACKGROUND)
        fill(dc, 8, 12, right, HEADER_H - 12, box);
    text(dc, status, F_STATE, box == C_BACKGROUND ? C_LIGHT : C_BLACK, 8, 12, right, HEADER_H - 12,
         DT_CENTER | DT_VCENTER);
    if (have_values && values.text[V_DPF_WARNING][0] == '1' && !values.text[V_DPF_WARNING][1]) {
        fill(dc, 290, 12, 510, HEADER_H - 12, C_RED);
        text(dc, L"DPF CLOGGED", F_STATE, C_BLACK, 290, 12, 510, HEADER_H - 12, DT_CENTER | DT_VCENTER);
    }
    SYSTEMTIME time;
    GetLocalTime(&time);
    WCHAR clock[8];
    wsprintfW(clock, L"%02u:%02u", (unsigned)time.wHour, (unsigned)time.wMinute);
    text(dc, clock, F_CLOCK, C_WHITE, width - 220, 0, width - 10, HEADER_H, DT_RIGHT | DT_VCENTER);
}

/* Tab bar: framed buttons, the open page's in reverse. */
static void tabs(HDC dc)
{
    int top = height - TABS_H;
    fill(dc, 0, top, width, height, C_BACKGROUND);
    for (unsigned i = 0; i < TAB_COUNT; i++) {
        int left = (int)(i * (unsigned)width / TAB_COUNT), right = (int)((i + 1) * (unsigned)width / TAB_COUNT);
        int selected = i == page;
        if (selected) {
            fill(dc, left + 2, top + GAP, right - 2, height - 2, C_NEUTRAL);
        } else {
            fill(dc, left + 2, top + GAP, right - 2, height - 2, C_BORDER);
            fill(dc, left + 4, top + GAP + 2, right - 4, height - 4, C_BACKGROUND);
        }
        text(dc, tab_names[i], F_TAB_BAR, selected ? C_BLACK : C_LIGHT, left, top + GAP, right, height - 2,
             DT_CENTER | DT_VCENTER);
    }
}

/* ---- Pages ---- */

#define SIDE_W 220
#define BAR_H 12

typedef struct {
    int low, high; /* hundredths */
    COLORREF colour;
} Zone;

static const Zone coolant_zones[] = {
    {0, 6000, C_LOW}, {6000, 9500, C_FAINT}, {9500, 10500, C_WATCH}, {10500, 12000, C_RED}};
static const Zone battery_zones[] = {
    {1100, 1200, C_RED}, {1200, 1250, C_WATCH}, {1250, 1530, C_FAINT}, {1530, 1600, C_WATCH}};

/* A value of the Drive page with its bar: scale and zones in hundredths, the tone of the fill, the frame and word. */
typedef struct {
    unsigned id;
    LPCWSTR label, unit;
    int have, value, low, high, tone;
    Verdict verdict;
    int zero;           /* a mark at 0, the fill drawn from it */
    int have_mark, mark; /* the boost target */
    const Zone *zones;
    unsigned zone_count;
} Gauge;

static COLORREF tone_colour(int tone)
{
    return tone == TONE_LOW ? C_LOW : tone == TONE_WATCH ? C_WATCH : tone == TONE_ALERT ? C_RED : C_NEUTRAL;
}

static int number_of(unsigned id, int *out)
{
    return have_values && drive_number(values.text[id], out);
}

static void bar(HDC dc, int x, int y, int w, const Gauge *g, int fresh)
{
    if (!fresh) {
        fill(dc, x, y, x + w, y + BAR_H, C_TRACK);
        return;
    }
    fill(dc, x, y, x + w, y + BAR_H, C_TRACK_EDGE);
    fill(dc, x + 1, y + 1, x + w - 1, y + BAR_H - 1, C_TRACK);
    for (unsigned i = 0; i < g->zone_count; i++)
        fill(dc, drive_scale(g->zones[i].low, g->low, g->high, x, w), y + BAR_H + 2,
             drive_scale(g->zones[i].high, g->low, g->high, x, w), y + BAR_H + 6, g->zones[i].colour);
    int zero = drive_scale(0, g->low, g->high, x, w);
    if (g->have) {
        int from = g->zero ? zero : x, to = drive_scale(g->value, g->low, g->high, x, w);
        if (from > to) {
            int swap = from;
            from = to;
            to = swap;
        }
        if (to - from < 2)
            to = from + 2;
        fill(dc, from, y + 2, to, y + BAR_H - 2, tone_colour(g->tone));
    }
    if (g->zero)
        fill(dc, zero - 1, y - 3, zero + 1, y + BAR_H + 3, C_LIGHT);
    if (g->have_mark) {
        int mark = drive_scale(g->mark, g->low, g->high, x, w);
        fill(dc, mark - 2, y - 4, mark + 2, y + BAR_H + 4, C_WHITE);
    }
}

static void frame(HDC dc, int left, int top, int right, int bottom, int thickness, COLORREF colour)
{
    fill(dc, left, top, right, top + thickness, colour);
    fill(dc, left, bottom - thickness, right, bottom, colour);
    fill(dc, left, top, left + thickness, bottom, colour);
    fill(dc, right - thickness, top, right, bottom, colour);
}

/* No frame around a tile: space alone separates them. A word frames the tile in its colour, unless its tone is
 * normal (IDLE, FUEL CUT: the word alone). */
static void gauge_tile(HDC dc, const Gauge *g, int x, int y, int w, int h, int fresh, DWORD now)
{
    if (fresh && g->have && g->verdict.word) {
        COLORREF colour = tone_colour(g->verdict.tone);
        if (g->verdict.tone != TONE_NORMAL)
            frame(dc, x + 2, y + 2, x + w - 2, y + h - 2, 4, colour);
        int word_w = 12 + 10 * (int)wide_length(g->verdict.word);
        fill(dc, x + w - word_w - 8, y + 10, x + w - 8, y + 34, colour);
        text(dc, g->verdict.word, F_WORD, C_BLACK, x + w - word_w - 8, y + 10, x + w - 8, y + 34,
             DT_CENTER | DT_VCENTER);
    }
    text(dc, g->label, F_GAUGE_LABEL, C_LIGHT, x + 12, y + 8, x + w - 12, y + 36, DT_LEFT | DT_VCENTER);
    WCHAR value[VALUE_CHARS + 8];
    tile_value(g->id, value, now);
    text(dc, value, F_GAUGE_VALUE, fresh ? C_WHITE : C_GREYED, x + 10, y + 30, x + w - 60, y + 92,
         DT_LEFT | DT_BOTTOM);
    text(dc, g->unit, F_GAUGE_UNIT, C_LIGHT, x + 12, y + 56, x + w - 12, y + 86, DT_RIGHT | DT_BOTTOM);
    bar(dc, x + 12, y + 90, w - 24, g, fresh);
}

/* Pixel of an acceleration on the diagram, held to its square; lateral positive to the left. */
static POINT gg_point(int cx, int cy, int radius, int lat, int lon)
{
    if (lat > 85)
        lat = 85;
    if (lat < -85)
        lat = -85;
    if (lon > 85)
        lon = 85;
    if (lon < -85)
        lon = -85;
    POINT point = {cx - lat * radius / 80, cy - lon * radius / 80};
    return point;
}

static void dot(HDC dc, POINT at, int radius)
{
    Ellipse(dc, at.x - radius, at.y - radius, at.x + radius + 1, at.y + radius + 1);
}

/* G-G diagram: rings at 0.25, 0.5 and 0.75 g, the furthest point reached in each direction, the last points, the
 * present one, and its two readings on top. */
static void gg_panel(HDC dc, int x, int y, int size, int fresh)
{
    if (!fresh) {
        text(dc, state == S_STALE ? L"STALE" : L"NO DATA", F_GG_STATE, state == S_STALE ? C_WATCH : C_RED, x, y,
             x + size, y + size, DT_CENTER | DT_VCENTER);
        return;
    }
    int cx = x + size / 2, cy = y + size / 2, radius = size / 2 - 22;
    HPEN ring = CreatePen(PS_SOLID, 2, C_FAINT);
    HGDIOBJ old_pen = SelectObject(dc, ring), old_brush = SelectObject(dc, GetStockObject(NULL_BRUSH));
    for (int g = 25; g <= 75; g += 25) {
        int r = g * radius / 80;
        Ellipse(dc, cx - r, cy - r, cx + r + 1, cy + r + 1);
    }
    fill(dc, cx - radius, cy - 1, cx + radius, cy + 1, C_FAINT);
    fill(dc, cx - 1, cy - radius, cx + 1, cy + radius, C_FAINT);
    int half = 50 * radius / 80;
    text(dc, L"0.5", F_GG, C_LIGHT, cx + half + 3, cy - 24, cx + half + 60, cy - 2, DT_LEFT | DT_BOTTOM);
    text(dc, L"ACCEL", F_GG, C_LIGHT, x, y + 2, x + size, y + 22, DT_CENTER | DT_TOP);
    text(dc, L"BRAKE", F_GG, C_LIGHT, x, y + size - 22, x + size, y + size - 2, DT_CENTER | DT_BOTTOM);
    text(dc, L"L", F_GG, C_LIGHT, x + 6, cy - 12, x + 40, cy + 12, DT_LEFT | DT_VCENTER);
    text(dc, L"R", F_GG, C_LIGHT, x + size - 40, cy - 12, x + size - 6, cy + 12, DT_RIGHT | DT_VCENTER);
    int reached = 0;
    POINT corners[DRIVE_SECTORS];
    for (unsigned i = 0; i < DRIVE_SECTORS; i++) {
        int r = (gg.reach[i] > 85 ? 85 : gg.reach[i]) * radius / 80;
        reached |= r > 0;
        corners[i].x = cx + drive_sine[i] * r / 1000;
        corners[i].y = cy - drive_cosine[i] * r / 1000;
    }
    HPEN reach_pen = CreatePen(PS_SOLID, 2, C_LIGHT);
    SelectObject(dc, reach_pen);
    if (reached)
        Polygon(dc, corners, DRIVE_SECTORS);
    HPEN trail_pen = CreatePen(PS_SOLID, 1, C_TRAIL);
    HBRUSH trail_brush = CreateSolidBrush(C_TRAIL);
    SelectObject(dc, trail_pen);
    SelectObject(dc, trail_brush);
    for (unsigned i = 0; i + 1 < gg.count; i++)
        dot(dc, gg_point(cx, cy, radius, gg.lat[i], gg.lon[i]), 2 + 3 * (int)i / (int)gg.count);
    int lat, lon, have_lat = number_of(V_LAT_G, &lat), have_lon = number_of(V_LONG_G, &lon);
    HPEN point_pen = CreatePen(PS_SOLID, 3, C_BLACK);
    HBRUSH point_brush = CreateSolidBrush(C_WHITE);
    if (have_lat && have_lon) {
        SelectObject(dc, point_pen);
        SelectObject(dc, point_brush);
        dot(dc, gg_point(cx, cy, radius, lat, lon), 11);
    }
    SelectObject(dc, old_pen);
    SelectObject(dc, old_brush);
    DeleteObject(ring);
    DeleteObject(reach_pen);
    DeleteObject(trail_pen);
    DeleteObject(trail_brush);
    DeleteObject(point_pen);
    DeleteObject(point_brush);
    WCHAR reading[24];
    if (have_lat) {
        int magnitude = lat < 0 ? -lat : lat;
        wsprintfW(reading, L"%d.%02d g%s", magnitude / 100, magnitude % 100, lat > 0 ? L" L" : lat < 0 ? L" R" : L"");
        text(dc, reading, F_GG, C_WHITE, x + 8, y + 2, cx - 40, y + 22, DT_LEFT | DT_TOP);
    }
    if (have_lon) {
        int magnitude = lon < 0 ? -lon : lon;
        wsprintfW(reading, L"%c%d.%02d g", lon < 0 ? '-' : '+', magnitude / 100, magnitude % 100);
        text(dc, reading, F_GG, C_WHITE, cx + 40, y + 2, x + size - 8, y + 22, DT_RIGHT | DT_TOP);
    }
}

static void drive_page(HDC dc, DWORD now)
{
    int fresh = state == S_LIVE, top = HEADER_H + GAP, size = height - TABS_H - HEADER_H - 2 * GAP;
    int h = (size - 2 * GAP) / 3, speed, idle = number_of(V_SPEED, &speed) && speed < DRIVE_IDLE_SPEED;
    Gauge left[3] = {
        {V_POWER, L"Power", L"hp", 0, 0, -2500, 11000, TONE_NORMAL, {TONE_NORMAL, NULL}, 1, 0, 0, NULL, 0},
        {V_TORQUE, L"Torque", L"Nm", 0, 0, -6000, 25000, TONE_NORMAL, {TONE_NORMAL, NULL}, 1, 0, 0, NULL, 0},
        {V_BOOST_REL_BAR, L"Boost", L"bar", 0, 0, -20, 160, TONE_NORMAL, {TONE_NORMAL, NULL}, 1, 0, 0, NULL, 0},
    };
    Gauge right[3] = {
        {V_COOLANT, L"Coolant", L"°C", 0, 0, 0, 12000, TONE_NORMAL, {TONE_NORMAL, NULL}, 0, 0, 0, coolant_zones, 4},
        {idle ? V_FUEL_LH : V_FUEL_L100, L"Fuel", idle ? L"L/h" : L"L/100", 0, 0, 0, idle ? 200 : 2500, TONE_NORMAL,
         {TONE_NORMAL, NULL}, 0, 0, 0, NULL, 0},
        {V_BATTERY, L"Battery", L"V", 0, 0, 1100, 1600, TONE_NORMAL, {TONE_NORMAL, NULL}, 0, 0, 0, battery_zones, 4},
    };
    Gauge *power = &left[0], *torque = &left[1], *boost = &left[2];
    Gauge *coolant = &right[0], *fuel = &right[1], *battery = &right[2];
    if ((power->have = number_of(V_POWER, &power->value)) != 0) {
        power->verdict = drive_power(power->value);
        power->tone = power->verdict.tone;
    }
    if ((torque->have = number_of(V_TORQUE, &torque->value)) != 0)
        torque->tone = drive_torque_tone(torque->value);
    boost->have = number_of(V_BOOST_REL_BAR, &boost->value);
    boost->have_mark = number_of(V_BOOST_SP, &boost->mark);
    if ((coolant->have = number_of(V_COOLANT, &coolant->value)) != 0) {
        coolant->verdict = drive_coolant(coolant->value);
        coolant->tone = coolant->verdict.tone;
    }
    if ((fuel->have = number_of(fuel->id, &fuel->value)) != 0)
        fuel->verdict = drive_fuel(idle, fuel->value);
    if ((battery->have = number_of(V_BATTERY, &battery->value)) != 0) {
        battery->verdict = battery_verdict;
        battery->tone = battery_verdict.tone;
    }
    for (int i = 0; i < 3; i++) {
        int y = top + i * (h + GAP);
        gauge_tile(dc, &left[i], GAP, y, SIDE_W, h, fresh, now);
        gauge_tile(dc, &right[i], width - GAP - SIDE_W, y, SIDE_W, h, fresh, now);
    }
    gg_panel(dc, GAP + SIDE_W + GAP, top, size, fresh);
}

/* Box of the i-th tile of a grid of cols x rows tiles between x0 and x1, over the whole height of the pages. */
static RECT grid_box(int cols, int rows, int x0, int x1, int i)
{
    int w = (x1 - x0 - (cols - 1) * GAP) / cols, h = (height - TABS_H - HEADER_H - (rows + 1) * GAP) / rows;
    int x = x0 + (i % cols) * (w + GAP), y = HEADER_H + GAP + (i / cols) * (h + GAP);
    RECT box = {x, y, x + w, y + h};
    return box;
}

static LPCWSTR status_tag(unsigned id)
{
    if (id >= VALUE_COUNT || value_status[id] == STATUS_OK)
        return NULL;
    return value_status[id] == STATUS_UNSEEN ? L"never seen on bus" : L"unverified";
}

/* A tile of a grid page: label, a line under it (the signal's status, or a detail), value, unit, and a bar when
 * a gauge is given; a word frames the tile in its colour. */
static void cell(HDC dc, RECT box, LPCWSTR label, LPCWSTR line, LPCWSTR value, LPCWSTR unit, int fresh,
                 const Gauge *gauge)
{
    int x = box.left, y = box.top, w = box.right - box.left, h = box.bottom - box.top;
    if (gauge && fresh && gauge->have && gauge->verdict.word && gauge->verdict.tone != TONE_NORMAL)
        frame(dc, x + 2, y + 2, x + w - 2, y + h - 2, 4, tone_colour(gauge->verdict.tone));
    text(dc, label, F_GAUGE_LABEL, C_LIGHT, x + 12, y + 8, x + w - 12, y + 36, DT_LEFT | DT_VCENTER);
    if (line)
        text(dc, line, F_GG, C_LIGHT, x + 12, y + 34, x + w - 12, y + 54, DT_LEFT | DT_VCENTER);
    int base = y + h - (gauge && gauge->low != gauge->high ? 30 : 22);
    int font = wide_length(value) > 6 ? F_READING : F_TILE_VALUE; /* a word, as CLOGGED, fits in the smaller font */
    text(dc, value, font, fresh ? C_WHITE : C_GREYED, x + 10, base - 50, x + w - (unit[0] ? 60 : 12), base + 9,
         DT_LEFT | DT_BOTTOM);
    text(dc, unit, F_TILE_UNIT, C_LIGHT, x + 12, base - 24, x + w - 12, base + 4, DT_RIGHT | DT_BOTTOM);
    if (gauge && gauge->low != gauge->high)
        bar(dc, x + 12, y + h - 22, w - 24, gauge, fresh);
}

/* A value of the file in a tile, with its label, unit and status. */
static void value_cell(HDC dc, RECT box, unsigned id, int fresh, DWORD now, const Gauge *gauge)
{
    WCHAR value[VALUE_CHARS + 8];
    tile_value(id, value, now);
    cell(dc, box, value_labels[id], status_tag(id), value, value_units[id], fresh, gauge);
}

/* A value read as hundredths, written back with `digits` decimals (0 to 2) and a sign when `sign`. */
static void hundredths_text(LPWSTR out, int have, int value, int digits, int sign)
{
    if (!have) {
        wsprintfW(out, L"--");
        return;
    }
    int magnitude = value < 0 ? -value : value;
    LPCWSTR prefix = value < 0 ? L"-" : sign && value > 0 ? L"+" : L"";
    if (digits == 0)
        wsprintfW(out, L"%s%d", prefix, (magnitude + 50) / 100);
    else if (digits == 1)
        wsprintfW(out, L"%s%d.%d", prefix, magnitude / 100, magnitude % 100 / 10);
    else
        wsprintfW(out, L"%s%d.%02d", prefix, magnitude / 100, magnitude % 100);
}

static Gauge plain_gauge(unsigned id, int low, int high, int zero)
{
    Gauge g = {id, NULL, NULL, 0, 0, low, high, TONE_NORMAL, {TONE_NORMAL, NULL}, zero, 0, 0, NULL, 0};
    g.have = number_of(id, &g.value);
    return g;
}

/* Coolant over the last 10 min, 20 to 130 °C, with the COLD and WARM thresholds. */
static void coolant_graph(HDC dc, RECT box, int fresh)
{
    int x = box.left, y = box.top, w = box.right - box.left, h = box.bottom - box.top;
    text(dc, L"Coolant, last 10 min", F_GAUGE_LABEL, C_LIGHT, x + 12, y + 8, x + w - 12, y + 36, DT_LEFT | DT_VCENTER);
    WCHAR now_text[VALUE_CHARS + 8];
    tile_value(V_COOLANT, now_text, 0);
    if (have_values && values.text[V_COOLANT][0])
        wsprintfW(now_text + wide_length(now_text), L" °C");
    text(dc, now_text, F_READING, fresh ? C_WHITE : C_GREYED, x + w - 160, y + 4, x + w - 12, y + 40,
         DT_RIGHT | DT_VCENTER);
    int gx = x + 12, gy = y + 44, gw = w - 24, gh = h - 66;
    fill(dc, gx, gy, gx + gw, gy + gh, C_TRACK);
#define GRAPH_Y(t) (gy + gh - ((t) < 2000 ? 0 : (t) > 13000 ? 11000 : (t) - 2000) * gh / 11000)
    fill(dc, gx, GRAPH_Y(DRIVE_WARM) - 1, gx + gw, GRAPH_Y(DRIVE_WARM) + 1, C_LOW);
    fill(dc, gx, GRAPH_Y(9500) - 1, gx + gw, GRAPH_Y(9500) + 1, C_WATCH);
    text(dc, L"COLD < 60", F_GG, C_LOW, gx + 4, GRAPH_Y(DRIVE_WARM) + 2, gx + 200, GRAPH_Y(DRIVE_WARM) + 22,
         DT_LEFT | DT_TOP);
    if (trip.samples >= 2) {
        POINT points[DRIVE_HISTORY];
        for (unsigned i = 0; i < trip.samples; i++) {
            points[i].x = gx + gw - (int)(trip.samples - 1 - i) * gw / (DRIVE_HISTORY - 1);
            points[i].y = GRAPH_Y(trip.coolant[i]);
        }
        HPEN pen = CreatePen(PS_SOLID, 3, C_NEUTRAL);
        HGDIOBJ old_pen = SelectObject(dc, pen);
        Polyline(dc, points, (int)trip.samples);
        SelectObject(dc, old_pen);
        DeleteObject(pen);
    }
#undef GRAPH_Y
    text(dc, L"-10 min", F_GG, C_LIGHT, gx, gy + gh + 2, gx + 120, gy + gh + 22, DT_LEFT | DT_TOP);
    text(dc, L"now", F_GG, C_LIGHT, gx + gw - 120, gy + gh + 2, gx + gw, gy + gh + 22, DT_RIGHT | DT_TOP);
}

static void engine_page(HDC dc, DWORD now)
{
    int fresh = state == S_LIVE, half = (height - TABS_H - HEADER_H - 3 * GAP) / 2;
    RECT graph = {GAP, HEADER_H + GAP, 400 - GAP, HEADER_H + GAP + half};
    coolant_graph(dc, graph, fresh);
    RECT boost_box = {GAP, graph.bottom + GAP, 400 - GAP, graph.bottom + GAP + half};
    Gauge boost = plain_gauge(V_BOOST_REL_BAR, -20, 160, 1);
    boost.have_mark = number_of(V_BOOST_SP, &boost.mark);
    WCHAR difference[16], actual[16], target[16], line[48];
    hundredths_text(difference, boost.have && boost.have_mark, boost.value - boost.mark, 2, 1);
    hundredths_text(actual, boost.have, boost.value, 2, 0);
    hundredths_text(target, boost.have_mark, boost.mark, 2, 0);
    wsprintfW(line, L"actual %s   target %s", actual, target);
    cell(dc, boost_box, L"Boost vs target", line, difference, L"bar", fresh, &boost);
    value_cell(dc, grid_box(2, 3, 400, width - GAP, 0), V_INTAKE_TEMP, fresh, now, NULL);
    value_cell(dc, grid_box(2, 3, 400, width - GAP, 1), V_RAIL, fresh, now, NULL);
    value_cell(dc, grid_box(2, 3, 400, width - GAP, 2), V_SOOT, fresh, now, NULL);
    value_cell(dc, grid_box(2, 3, 400, width - GAP, 3), V_REGEN_OK, fresh, now, NULL);
    value_cell(dc, grid_box(2, 3, 400, width - GAP, 4), V_OIL_DRAIN, fresh, now, NULL);
    int warning, have = number_of(V_DPF_WARNING, &warning);
    Gauge dpf = {V_DPF_WARNING, NULL, NULL, have, 0, 0, 0, TONE_NORMAL, {TONE_NORMAL, NULL}, 0, 0, 0, NULL, 0};
    if (have && warning == 100)
        dpf.verdict = (Verdict){TONE_ALERT, L"CLOGGED"};
    cell(dc, grid_box(2, 3, 400, width - GAP, 5), value_labels[V_DPF_WARNING], status_tag(V_DPF_WARNING),
         !have ? L"--" : warning == 100 ? L"CLOGGED" : L"OK", L"", fresh, &dpf);
}

static void trip_page(HDC dc, DWORD now)
{
    int fresh = state == S_LIVE;
    value_cell(dc, grid_box(3, 3, GAP, width - GAP, 0), V_TRIP_KM, fresh, now, NULL);
    value_cell(dc, grid_box(3, 3, GAP, width - GAP, 1), V_TRIP_L100, fresh, now, NULL);
    value_cell(dc, grid_box(3, 3, GAP, width - GAP, 2), V_TRIP_FUEL, fresh, now, NULL);
    value_cell(dc, grid_box(3, 3, GAP, width - GAP, 3), V_TRIP_AVG_SPEED, fresh, now, NULL);
    WCHAR value[24], unit[24];
    hundredths_text(value, trip.have_peak_power, trip.peak_power, 0, 0);
    cell(dc, grid_box(3, 3, GAP, width - GAP, 4), L"Peak power", NULL, value, L"hp", 1, NULL);
    hundredths_text(value, trip.have_peak_boost, trip.peak_boost, 2, 0);
    cell(dc, grid_box(3, 3, GAP, width - GAP, 5), L"Peak boost", NULL, value, L"bar", 1, NULL);
    wsprintfW(value, L"%u min", (unsigned)(trip.idle_ms / 60000));
    unit[0] = 0;
    if (trip.running_ms >= 60000)
        wsprintfW(unit, L"%u %%", (unsigned)(trip.idle_ms * 100 / trip.running_ms));
    cell(dc, grid_box(3, 3, GAP, width - GAP, 6), L"Idle time", NULL, value, unit, 1, NULL);
    DWORD warm = drive_warm_ms(&trip, now);
    if (trip.warm == WARM_GOING || trip.warm == WARM_DONE)
        wsprintfW(value, L"%u min", (unsigned)(warm / 60000));
    else
        wsprintfW(value, L"--");
    LPCWSTR warm_unit = trip.warm == WARM_DONE ? L"to 60 °C" : trip.warm == WARM_GOING ? L"so far"
                        : trip.warm == WARM_AT_START                                  ? L"warm at start"
                                                                                      : L"";
    cell(dc, grid_box(3, 3, GAP, width - GAP, 7), L"Warm-up", NULL, value, warm_unit, 1, NULL);
    value_cell(dc, grid_box(3, 3, GAP, width - GAP, 8), V_FUEL_LEVEL, fresh, now, NULL);
}

static void dynamics_page(HDC dc, DWORD now)
{
    int fresh = state == S_LIVE, size = height - TABS_H - HEADER_H - 2 * GAP, x0 = size + 2 * GAP;
    gg_panel(dc, GAP, HEADER_H + GAP, size, fresh);
    Gauge yaw = plain_gauge(V_YAW_RATE, -5000, 5000, 1), brake = plain_gauge(V_BRAKE_PRESSURE, 0, 25500, 0);
    Gauge steering = plain_gauge(V_STEERING, -54000, 54000, 1);
    value_cell(dc, grid_box(2, 3, x0, width - GAP, 0), V_YAW_RATE, fresh, now, &yaw);
    value_cell(dc, grid_box(2, 3, x0, width - GAP, 1), V_BRAKE_PRESSURE, fresh, now, &brake);
    value_cell(dc, grid_box(2, 3, x0, width - GAP, 2), V_STEERING, fresh, now, &steering);
    WCHAR value[16];
    int seen = gg.count > 0;
    hundredths_text(value, seen, gg.peak_lat < 0 ? -gg.peak_lat : gg.peak_lat, 2, 0);
    cell(dc, grid_box(2, 3, x0, width - GAP, 3), L"Peak lateral", NULL, value,
         gg.peak_lat > 0 ? L"g L" : gg.peak_lat < 0 ? L"g R" : L"g", 1, NULL);
    hundredths_text(value, seen, gg.peak_braking, 2, 0);
    cell(dc, grid_box(2, 3, x0, width - GAP, 4), L"Peak braking", NULL, value, L"g", 1, NULL);
    hundredths_text(value, seen, gg.peak_accel, 2, 0);
    cell(dc, grid_box(2, 3, x0, width - GAP, 5), L"Peak accel", NULL, value, L"g", 1, NULL);
}

static void link_page(HDC dc, DWORD now)
{
    static const LPCWSTR labels[] = {L"Records", L"Last record", L"Bad reads", L"Drive draw", L"Drive longest",
                                     L"Drive average"};
    static const LPCWSTR units[] = {L"/s", L"ms ago", L"", L"ms", L"ms", L"ms"};
    static const unsigned short ids[9] = {C_RATE,     C_LAST,     C_BAD,        V_LINK_FPS,    V_LINK_AGE,
                                          V_LINK_DROPS, C_DRAW, C_DRAW_MAX, C_DRAW_AVERAGE};
    for (unsigned i = 0; i < 9; i++) {
        RECT box = grid_box(3, 3, GAP, width - GAP, (int)i);
        if (ids[i] < VALUE_COUNT) {
            value_cell(dc, box, ids[i], state == S_LIVE, now, NULL);
        } else {
            WCHAR value[16];
            tile_value(ids[i], value, now);
            cell(dc, box, labels[ids[i] - VALUE_COUNT], NULL, value, units[ids[i] - VALUE_COUNT], 1, NULL);
        }
    }
}

static void draw(HDC dc, DWORD now)
{
    SetBkMode(dc, TRANSPARENT);
    fill(dc, 0, HEADER_H, width, height - TABS_H, C_BACKGROUND);
    header(dc, now);
    switch (page) {
    case P_DRIVE:
        drive_page(dc, now);
        break;
    case P_ENGINE:
        engine_page(dc, now);
        break;
    case P_TRIP:
        trip_page(dc, now);
        break;
    case P_DYNAMICS:
        dynamics_page(dc, now);
        break;
    default:
        link_page(dc, now);
        break;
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
    if (page != P_DRIVE)
        return;
    draw_last = GetTickCount() - now;
    if (draw_last > draw_max)
        draw_max = draw_last;
    draw_total += draw_last;
    draws++;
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
    int lat, lon;
    if (number_of(V_LAT_G, &lat) && number_of(V_LONG_G, &lon))
        drive_gg_add(&gg, lat, lon);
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

static void close_panel(const char *why)
{
    ShowWindow(panel, SW_HIDE);
    panel_open = 0;
    log_line(why);
}

static void open_panel(void)
{
    show_tile(0);
    ShowWindow(panel, SW_SHOW);
    SetForegroundWindow(panel);
    panel_open = 1;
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
    text(dc, L"Dashboard", F_TAB, C_TEXT, 1, band, w - 1, h - 1, DT_CENTER | DT_VCENTER);
    EndPaint(window, &ps);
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
        SYSTEMTIME time;
        GetLocalTime(&time);
        if (time.wMinute != shown_minute) {
            shown_minute = time.wMinute;
            dirty = 1;
        }
        if (!key_present()) {
            log_line("own file gone: key pulled out");
            DestroyWindow(window);
            return;
        }
    }
    freshness(now);
    watch_battery(now);
    TripSample sample = {0};
    sample.have_power = number_of(V_POWER, &sample.power);
    sample.have_boost = number_of(V_BOOST_REL_BAR, &sample.boost);
    sample.have_coolant = number_of(V_COOLANT, &sample.coolant);
    sample.have_speed = number_of(V_SPEED, &sample.speed);
    sample.have_flow = number_of(V_FUEL_LH, &sample.flow);
    drive_trip_feed(&trip, &sample, state == S_LIVE, now);
    if (now - last_watch >= WATCH_MS) {
        last_watch = now;
        watch();
    }
    if ((changed || dirty) && panel_open) {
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
        close_panel("closed");
        return;
    }
    page = index;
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
    if (screen)
        ReleaseDC(window, screen);
    log_line(memory_dc ? "window created, off-screen drawing" : "window created, direct drawing");
    last_second = GetTickCount();
    read_values(last_second);
    freshness(last_second);
    if (tile_window) {
        last_watch = last_second;
        watch();
    } else {
        log_line("tile not created: dashboard opened at once");
        open_panel();
    }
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
