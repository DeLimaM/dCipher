#include "debug_draw.h"
#include "paint.h"

#define SCALE_X 164 /* left of the age bar and of the draws */
#define AGE_X(ms) (SCALE_X + (ms) * 31 / 10)
#define DRAWS_Y 306 /* bottom of the draws' bars */
#define DRAW_H(ms) ((ms) * 42 / 100)
#define CORE_Y 326
#define CORE_H 80
#define CORE_W (2 + 3 * CORE_BARS)
#define LOAD_H(load) ((load) * 52 / 100) /* the full load stays under the figure */

const RECT debug_zones[DEBUG_ZONES] = {
    {0, 0, 600, 46},      {600, 0, 800, 46},    {0, 46, 800, 126},    {0, 126, 800, 224},  {0, 224, 608, 318},
    {608, 224, 800, 318}, {0, 318, 292, 414}, {292, 318, 580, 414}, {580, 318, 800, 414},
};

static void header(HDC dc, const DebugView *v)
{
    text_at(dc, v->header.firmware, FONT_18, C_WHITE, 12, 34, ALIGN_LEFT);
    if (v->header.table[0]) {
        text_at(dc, L"table", FONT_16, C_LIGHT, 130, 34, ALIGN_LEFT);
        text_at(dc, v->header.table, FONT_16, C_LIGHT, 178, 34, ALIGN_LEFT);
    }
    text_at(dc, drive_state_words[v->header.state], FONT_22, C_WHITE, 330, 34, ALIGN_LEFT);
}

/* The way between two stops: an arrow, or a cross where it is cut. */
static void way(HDC dc, int x, int cut)
{
    if (!cut) {
        POINT head[] = {{x + 38, 79}, {x + 50, 87}, {x + 38, 95}};
        fill(dc, x + 6, 86, x + 40, 89, C_LIGHT);
        polygon(dc, head, 3, C_LIGHT);
        return;
    }
    POINT down[] = {{x + 19, 81}, {x + 22, 78}, {x + 37, 93}, {x + 34, 96}};
    POINT up[] = {{x + 34, 78}, {x + 37, 81}, {x + 22, 96}, {x + 19, 93}};
    fill(dc, x + 4, 86, x + 16, 89, C_BORDER);
    fill(dc, x + 40, 86, x + 52, 89, C_BORDER);
    polygon(dc, down, 4, C_RED);
    polygon(dc, up, 4, C_RED);
}

static void route(HDC dc, const DebugView *v)
{
    static const LPCWSTR names[STOPS] = {L"Car", L"Box", L"Key", L"Screen"};
    static const LPCWSTR units[STOPS] = {L"frames", L"records", L"reads", L"draws"};
    for (int i = 0; i < STOPS; i++) {
        int x = 12 + i * 208, off = i == v->route.stopped;
        fill(dc, x, 54, x + 152, 120, off ? C_BLACK : C_TRACK);
        frame(dc, x, 54, x + 152, 120, off ? 4 : 2, off ? C_RED : C_BORDER);
        text_at(dc, names[i], FONT_17, C_LIGHT, x + 10, 75, ALIGN_LEFT);
        text_at(dc, units[i], FONT_16, C_LIGHT, x + 142, 75, ALIGN_RIGHT);
        text_at(dc, v->route.rates[i].text, FONT_28, off ? C_RED : C_WHITE, x + 10, 109, ALIGN_LEFT);
        text_at(dc, L"/s", FONT_18, C_LIGHT, x + 142, 109, ALIGN_RIGHT);
        if (i < STOPS - 1)
            way(dc, x + 152, off);
    }
}

static void age(HDC dc, const DebugView *v)
{
    static const LPCWSTR names[] = {L"box", L"waiting", L"drawing"};
    static const short widths[] = {40, 72, 76}; /* a part's name shows when it fits */
    static const COLORREF shades[] = {RGB(151, 163, 178), RGB(184, 192, 202), C_NEUTRAL};
    const short parts[] = {v->age.box, v->age.wait, v->age.draw};
    text_at(dc, L"Value age", FONT_17, C_LIGHT, 12, 152, ALIGN_LEFT);
    text_at(dc, v->age.mean.text, FONT_34, v->age.watch ? C_WATCH : C_WHITE, 78, 190, ALIGN_RIGHT);
    text_at(dc, L"ms", FONT_18, C_LIGHT, 84, 190, ALIGN_LEFT);
    text_at(dc, L"worst", FONT_16, C_LIGHT, 12, 214, ALIGN_LEFT);
    text_at(dc, v->age.worst.text, FONT_16, C_LIGHT, 62, 214, ALIGN_LEFT);
    fill(dc, SCALE_X, 152, AGE_X(AGE_SCALE_MS), 188, C_TRACK);
    for (int i = 0, from = 0; v->age.have && i < 3; i++) {
        int to = from + parts[i] < AGE_SCALE_MS ? from + parts[i] : AGE_SCALE_MS;
        int left = AGE_X(from), right = AGE_X(to);
        if (right - left > 2)
            fill(dc, left, 152, right - 2, 188, shades[i]);
        if (right - left >= widths[i])
            text_at(dc, names[i], FONT_16, C_BLACK, (left + right) / 2 - 1, 176, ALIGN_CENTRE);
        from = to;
    }
    fill(dc, AGE_X(AGE_GOAL_MS) - 3, 142, AGE_X(AGE_GOAL_MS) + 3, 198, C_BLACK);
    fill(dc, AGE_X(AGE_GOAL_MS) - 1, 142, AGE_X(AGE_GOAL_MS) + 2, 198, C_WHITE);
    text_at(dc, L"0", FONT_16, C_LIGHT, SCALE_X, 214, ALIGN_LEFT);
    text_at(dc, L"goal 100", FONT_16, C_WHITE, AGE_X(AGE_GOAL_MS), 214, ALIGN_CENTRE);
    text_at(dc, L"200 ms", FONT_16, C_LIGHT, AGE_X(AGE_SCALE_MS), 214, ALIGN_RIGHT);
}

static void draws(HDC dc, const DebugView *v)
{
    text_at(dc, L"Drive draw", FONT_17, C_LIGHT, 12, 246, ALIGN_LEFT);
    text_at(dc, v->draws.last.text, FONT_34, C_WHITE, 78, 284, ALIGN_RIGHT);
    text_at(dc, L"ms", FONT_18, C_LIGHT, 84, 284, ALIGN_LEFT);
    text_at(dc, L"avg", FONT_16, C_LIGHT, 12, 308, ALIGN_LEFT);
    text_at(dc, v->draws.average.text, FONT_16, C_LIGHT, 48, 308, ALIGN_LEFT);
    for (int i = 0; i < DRAW_BARS; i++) {
        int ms = v->draws.bars[i], x = SCALE_X + i * 365 / 100;
        if (ms != NOTHING)
            fill(dc, x, DRAWS_Y - DRAW_H(ms < 180 ? ms : 180), x + 3, DRAWS_Y,
                 ms > SLOW_MS ? C_WATCH : RGB(151, 163, 178));
    }
    fill(dc, SCALE_X, DRAWS_Y - DRAW_H(SLOW_MS), SCALE_X + 438, DRAWS_Y - DRAW_H(SLOW_MS) + 1, C_WHITE);
    text_at(dc, L"100", FONT_16, C_LIGHT, SCALE_X - 6, DRAWS_Y - DRAW_H(SLOW_MS) + 6, ALIGN_RIGHT);
}

static void figures(HDC dc, const DebugView *v)
{
    static const LPCWSTR names[] = {L"slow draws", L"held by unit", L"worst draw", L"worst read", L"worst load"};
    const NumberView *numbers[] = {&v->figures.slow, &v->figures.held, &v->figures.worst, &v->figures.read_worst,
                                   &v->figures.load_worst};
    for (int i = 0; i < 5; i++) {
        text_at(dc, names[i], FONT_16, C_LIGHT, 728, 240 + i * 18, ALIGN_RIGHT);
        text_at(dc, numbers[i]->text, FONT_18, C_WHITE, 788, 240 + i * 18, ALIGN_RIGHT);
    }
}

static void core(HDC dc, const DebugView *v, int c)
{
    int left = 12 + c * 288, bottom = CORE_Y + CORE_H, live = v->cores[c].live;
    fill(dc, left, CORE_Y, left + CORE_W, bottom, C_TRACK);
    for (int i = 0; i < CORE_BARS; i++) {
        int load = v->cores[c].bars[i];
        if (load != NOTHING)
            fill(dc, left + 1 + i * 3, bottom - LOAD_H(load), left + 4 + i * 3, bottom,
                 !live ? C_FROZEN : load > 85 ? C_WATCH : RGB(110, 121, 136));
    }
    text_at(dc, c ? L"Core 1" : L"Core 0", FONT_16, C_WHITE, left + 8, 346, ALIGN_LEFT);
    text_at(dc, v->cores[c].now.text, FONT_22, C_WHITE, left + CORE_W - 30, 348, ALIGN_RIGHT);
    text_at(dc, L"%", FONT_16, C_WHITE, left + CORE_W - 8, 348, ALIGN_RIGHT);
}

static void board(HDC dc, const DebugView *v)
{
    static const LPCWSTR names[] = {L"Last frame", L"Lowest RAM", L"Box uptime", L"Bad reads"};
    static const LPCWSTR units[] = {L"ms", L"kB", L"", L""};
    const LPCWSTR values[] = {v->board.frame.text, v->board.ram.text, v->board.uptime, v->board.bad_reads.text};
    for (int i = 0; i < 4; i++) {
        text_at(dc, names[i], FONT_16, C_LIGHT, 592, 344 + i * 20, ALIGN_LEFT);
        text_at(dc, values[i], FONT_17, C_WHITE, 762, 344 + i * 20, ALIGN_RIGHT);
        text_at(dc, units[i], FONT_16, C_LIGHT, 767, 344 + i * 20, ALIGN_LEFT);
    }
}

void debug_draw(HDC dc, const DebugView *v, unsigned zones)
{
    SetBkMode(dc, TRANSPARENT);
    for (int zone = 0; zone < DEBUG_ZONES; zone++) {
        if (!(zones & 1u << zone))
            continue;
        const RECT *r = &debug_zones[zone];
        IntersectClipRect(dc, r->left, r->top, r->right, r->bottom);
        fill(dc, r->left, r->top, r->right, r->bottom, C_BLACK);
        if (zone == DZ_HEADER)
            header(dc, v);
        else if (zone == DZ_CLOCK)
            clock_text(dc, v->clock.hour, v->clock.minute);
        else if (zone == DZ_ROUTE)
            route(dc, v);
        else if (zone == DZ_AGE)
            age(dc, v);
        else if (zone == DZ_DRAWS)
            draws(dc, v);
        else if (zone == DZ_FIGURES)
            figures(dc, v);
        else if (zone == DZ_BOARD)
            board(dc, v);
        else
            core(dc, v, zone - DZ_CORES);
        SelectClipRgn(dc, NULL);
    }
}
