#include "stats_draw.h"
#include "paint.h"

#define TRACE_X 12
#define TRACE_Y 56
#define SHAPE_X 690
#define SHAPE_Y 90
#define BAND_X 160
#define TANK_X 386
#define ROW_Y 180
#define ROW_H 29
#define ROW(i) {0, ROW_Y + (i) * ROW_H, 800, ROW_Y + ((i) + 1) * ROW_H}

const RECT stats_zones[STATS_ZONES] = {
    {0, 0, 684, 46},   {684, 0, 800, 46}, {0, 46, 580, 152}, {580, 46, 800, 152}, {0, 152, 800, 180},
    ROW(0), ROW(1), ROW(2), ROW(3), ROW(4), ROW(5), ROW(6), ROW(7),
};

static const COLORREF hues[MEASURE_COUNT] = {C_POWER, C_POWER,   C_LOAD,    C_BOOST,  C_FUEL,
                                             C_COOLANT, C_BATTERY, C_BATTERY};

static void header(HDC dc, const StatsView *v)
{
    text_at(dc, v->header.duration, FONT_22, C_WHITE, 12, 34, ALIGN_LEFT);
    text_at(dc, v->header.distance, FONT_22, C_WHITE, 170, 34, ALIGN_LEFT);
    if (v->header.state != S_LIVE) {
        text_at(dc, drive_state_words[v->header.state], FONT_22, C_WHITE, 340, 34, ALIGN_LEFT);
        return;
    }
    text_at(dc, L"Tank", FONT_16, C_LIGHT, 340, 34, ALIGN_LEFT);
    fill(dc, TANK_X, 19, TANK_X + TANK_W, 35, C_TRACK);
    fill(dc, TANK_X, 19, TANK_X + v->header.tank_width, 35, C_FUEL);
    text_at(dc, v->header.tank.text, FONT_22, C_WHITE, 640, 34, ALIGN_RIGHT);
    text_at(dc, L"L", FONT_16, C_LIGHT, 646, 34, ALIGN_LEFT);
}

static void trace(HDC dc, const StatsView *v)
{
    int k = v->trace.measure, zero = TRACE_Y + TRACE_H - v->trace.zero;
    for (int x = 0, next; x < TRACE_COLUMNS; x = next) {
        int up = v->trace.up[x], down = v->trace.down[x];
        for (next = x + 1; next < TRACE_COLUMNS && v->trace.up[next] == up && v->trace.down[next] == down;)
            next++;
        int left = TRACE_X + 2 * x, right = TRACE_X + 2 * next;
        if (up)
            fill(dc, left, zero - up, right, zero, glow(hues[k], (v->trace.zero + up) * 1000 / TRACE_H));
        if (down)
            fill(dc, left, zero, right, zero + down, C_LOW);
    }
    fill(dc, TRACE_X, zero, TRACE_X + 2 * TRACE_COLUMNS, zero + 1, C_FAINT);
    int length = 0;
    while (stats_names[k][length])
        length++;
    fill(dc, TRACE_X, TRACE_Y - 6, TRACE_X + 8 + 10 * length, TRACE_Y + 16, C_BLACK);
    text_at(dc, stats_names[k], FONT_17, C_LIGHT, TRACE_X + 2, TRACE_Y + 10, ALIGN_LEFT);
}

/* The shape around the centre, `inset` pixels inside its outline. */
static void outline(HDC dc, const StatsView *v, int inset, COLORREF colour)
{
    POINT points[SECTORS];
    for (int s = 0; s < SECTORS; s++) {
        int radius = v->shape.radius[s] > inset ? v->shape.radius[s] - inset : 0;
        points[s].x = SHAPE_X + radius * cosine(30 * s + 15) / 16384;
        points[s].y = SHAPE_Y - radius * sine(30 * s + 15) / 16384;
    }
    polygon(dc, points, SECTORS, colour);
}

static void shape(HDC dc, const StatsView *v)
{
    outline(dc, v, 0, RGB(151, 163, 178));
    outline(dc, v, 2, RGB(58, 69, 82));
    fill(dc, SHAPE_X - 44, SHAPE_Y, SHAPE_X + 44, SHAPE_Y + 1, C_FAINT);
    fill(dc, SHAPE_X, SHAPE_Y - 20, SHAPE_X + 1, SHAPE_Y + 34, C_FAINT);
    text_at(dc, v->shape.left.text, FONT_17, C_WHITE, SHAPE_X - 50, SHAPE_Y + 6, ALIGN_RIGHT);
    text_at(dc, v->shape.right.text, FONT_17, C_WHITE, SHAPE_X + 50, SHAPE_Y + 6, ALIGN_LEFT);
    text_at(dc, v->shape.ahead.text, FONT_17, C_WHITE, SHAPE_X, SHAPE_Y - 24, ALIGN_CENTRE);
    text_at(dc, v->shape.behind.text, FONT_17, C_WHITE, SHAPE_X, SHAPE_Y + 54, ALIGN_CENTRE);
    text_at(dc, L"g", FONT_17, C_LIGHT, SHAPE_X + 26, SHAPE_Y + 54, ALIGN_LEFT);
}

/* Mark of the average. */
static void diamond(HDC dc, int x, int y, int radius, COLORREF colour)
{
    POINT points[] = {{x, y - radius}, {x + radius, y}, {x, y + radius}, {x - radius, y}};
    polygon(dc, points, 4, colour);
}

static void titles(HDC dc)
{
    text_at(dc, L"min", FONT_16, C_LIGHT, 462, 172, ALIGN_RIGHT);
    text_at(dc, L"avg", FONT_16, C_LIGHT, 562, 172, ALIGN_RIGHT);
    text_at(dc, L"median", FONT_16, C_LIGHT, 674, 172, ALIGN_RIGHT);
    text_at(dc, L"max", FONT_16, C_LIGHT, 788, 172, ALIGN_RIGHT);
    diamond(dc, 521, 166, 5, C_WHITE);
    fill(dc, 600, 159, 604, 174, C_WHITE);
}

static void row(HDC dc, const StatsView *v, int k)
{
    int y = ROW_Y + k * ROW_H;
    text_at(dc, stats_names[k], FONT_17, hues[k], 12, y + 20, ALIGN_LEFT);
    fill(dc, BAND_X, y + 4, BAND_X + BAND_W, y + 24, C_TRACK);
    for (int i = 0; i < STATS_CELLS; i++) {
        int level = v->rows[k].cells[i], below = level < 0;
        if (!level)
            continue;
        COLORREF full = below ? C_LOW : mix(hues[k], C_WHITE, 250);
        fill(dc, BAND_X + i * BAND_W / STATS_CELLS, y + 4, BAND_X + (i + 1) * BAND_W / STATS_CELLS, y + 24,
             mix(RGB(40, 48, 58), full, 250 + (below ? -level : level) * 750 / LEVELS));
    }
    if (v->rows[k].have) {
        int middle = BAND_X + v->rows[k].median, mean = BAND_X + v->rows[k].average;
        fill(dc, middle - 3, y + 1, middle + 3, y + 27, C_BLACK);
        fill(dc, middle - 2, y + 1, middle + 2, y + 27, C_WHITE);
        diamond(dc, mean, y + 14, 8, C_BLACK);
        diamond(dc, mean, y + 14, 6, C_WHITE);
    }
    text_at(dc, v->rows[k].min_text.text, FONT_19, C_WHITE, 462, y + 21, ALIGN_RIGHT);
    text_at(dc, v->rows[k].average_text.text, FONT_19, C_WHITE, 562, y + 21, ALIGN_RIGHT);
    text_at(dc, v->rows[k].median_text.text, FONT_19, C_WHITE, 674, y + 21, ALIGN_RIGHT);
    text_at(dc, v->rows[k].max_text.text, FONT_19, C_WHITE, 788, y + 21, ALIGN_RIGHT);
}

void stats_draw(HDC dc, const StatsView *v, unsigned zones)
{
    SetBkMode(dc, TRANSPARENT);
    for (int zone = 0; zone < STATS_ZONES; zone++) {
        if (!(zones & 1u << zone))
            continue;
        const RECT *r = &stats_zones[zone];
        IntersectClipRect(dc, r->left, r->top, r->right, r->bottom);
        fill(dc, r->left, r->top, r->right, r->bottom, C_BLACK);
        if (zone == SZ_HEADER)
            header(dc, v);
        else if (zone == SZ_CLOCK)
            clock_text(dc, v->clock.hour, v->clock.minute);
        else if (zone == SZ_TRACE)
            trace(dc, v);
        else if (zone == SZ_SHAPE)
            shape(dc, v);
        else if (zone == SZ_TITLES)
            titles(dc);
        else
            row(dc, v, zone - SZ_ROWS);
        SelectClipRgn(dc, NULL);
    }
}

int stats_trace_hit(int x, int y)
{
    const RECT *r = &stats_zones[SZ_TRACE];
    return x >= r->left && x < r->right && y >= r->top && y < r->bottom;
}
