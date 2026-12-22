#include "paint.h"

static const short font_heights[FONT_COUNT] = {14, 16, 17, 18, 19, 20, 22, 24, 28, 32, 34, 36, 42, 48};
static HFONT fonts[FONT_COUNT];

/* Sine of each whole degree from 0 to 90, in 1/16384. */
static const short sines[91] = {
    0, 286, 572, 857, 1143, 1428, 1713, 1997, 2280, 2563, 2845, 3126, 3406,
    3686, 3964, 4240, 4516, 4790, 5063, 5334, 5604, 5872, 6138, 6402, 6664, 6924,
    7182, 7438, 7692, 7943, 8192, 8438, 8682, 8923, 9162, 9397, 9630, 9860, 10087,
    10311, 10531, 10749, 10963, 11174, 11381, 11585, 11786, 11982, 12176, 12365, 12551, 12733,
    12911, 13085, 13255, 13421, 13583, 13741, 13894, 14044, 14189, 14330, 14466, 14598, 14726,
    14849, 14968, 15082, 15191, 15296, 15396, 15491, 15582, 15668, 15749, 15826, 15897, 15964,
    16026, 16083, 16135, 16182, 16225, 16262, 16294, 16322, 16344, 16362, 16374, 16382, 16384,
};

void paint_fonts_create(void)
{
    for (unsigned i = 0; i < FONT_COUNT; i++) {
        LOGFONTW font = {0};
        font.lfHeight = -font_heights[i];
        font.lfWeight = FW_BOLD;
        fonts[i] = CreateFontIndirectW(&font);
    }
}

void paint_fonts_delete(void)
{
    for (unsigned i = 0; i < FONT_COUNT; i++)
        DeleteObject(fonts[i]);
}

HFONT paint_font(int font)
{
    return fonts[font];
}

void fill(HDC dc, int left, int top, int right, int bottom, COLORREF colour)
{
    RECT rect = {left, top, right, bottom};
    HBRUSH brush = CreateSolidBrush(colour);
    FillRect(dc, &rect, brush);
    DeleteObject(brush);
}

void frame(HDC dc, int left, int top, int right, int bottom, int thickness, COLORREF colour)
{
    fill(dc, left, top, right, top + thickness, colour);
    fill(dc, left, bottom - thickness, right, bottom, colour);
    fill(dc, left, top + thickness, left + thickness, bottom - thickness, colour);
    fill(dc, right - thickness, top + thickness, right, bottom - thickness, colour);
}

void text(HDC dc, LPCWSTR string, int font, COLORREF colour, int left, int top, int right, int bottom, UINT format)
{
    RECT rect = {left, top, right, bottom};
    HGDIOBJ previous = SelectObject(dc, fonts[font]);
    SetTextColor(dc, colour);
    DrawTextW(dc, string, -1, &rect, format | DT_SINGLELINE);
    SelectObject(dc, previous);
}

void text_at(HDC dc, LPCWSTR string, int font, COLORREF colour, int x, int baseline, int align)
{
    static const UINT aligns[] = {TA_LEFT, TA_RIGHT, TA_CENTER};
    UINT length = 0;
    while (string[length])
        length++;
    HGDIOBJ previous = SelectObject(dc, fonts[font]);
    SetTextColor(dc, colour);
    UINT previous_align = SetTextAlign(dc, TA_BASELINE | aligns[align]);
    ExtTextOutW(dc, x, baseline, 0, NULL, string, length, NULL);
    SetTextAlign(dc, previous_align); /* DrawText wants the default alignment */
    SelectObject(dc, previous);
}

void clock_text(HDC dc, int hour, int minute)
{
    WCHAR clock[8];
    wsprintfW(clock, L"%02u:%02u", (unsigned)hour, (unsigned)minute);
    text_at(dc, clock, FONT_34, C_WHITE, SCREEN_W - 12, 40, ALIGN_RIGHT);
}

/* A shape without outline: the null pen leaves the brush alone to draw it. */
static HBRUSH shape_begin(HDC dc, COLORREF colour, HGDIOBJ previous[2])
{
    HBRUSH brush = CreateSolidBrush(colour);
    previous[0] = SelectObject(dc, GetStockObject(NULL_PEN));
    previous[1] = SelectObject(dc, brush);
    return brush;
}

static void shape_end(HDC dc, HBRUSH brush, HGDIOBJ previous[2])
{
    SelectObject(dc, previous[0]);
    SelectObject(dc, previous[1]);
    DeleteObject(brush);
}

void disc(HDC dc, int x, int y, int radius, COLORREF colour)
{
    HGDIOBJ previous[2];
    HBRUSH brush = shape_begin(dc, colour, previous);
    Ellipse(dc, x - radius, y - radius, x + radius + 2, y + radius + 2);
    shape_end(dc, brush, previous);
}

void polygon(HDC dc, const POINT *points, int count, COLORREF colour)
{
    HGDIOBJ previous[2];
    HBRUSH brush = shape_begin(dc, colour, previous);
    Polygon(dc, points, count);
    shape_end(dc, brush, previous);
}

COLORREF mix(COLORREF from, COLORREF to, int share)
{
    share = share < 0 ? 0 : share > 1000 ? 1000 : share;
    COLORREF out = 0;
    for (int shift = 0; shift < 24; shift += 8) {
        int a = (int)(from >> shift & 0xFF), b = (int)(to >> shift & 0xFF);
        out |= (COLORREF)((a * (1000 - share) + b * share + 500) / 1000) << shift;
    }
    return out;
}

COLORREF glow(COLORREF hue, int effort)
{
    effort = effort < 0 ? 0 : effort > 1000 ? 1000 : effort;
    return effort < 600 ? mix(C_BLACK, hue, 500 + effort * 5 / 6) : mix(hue, C_WHITE, (effort - 600) * 9 / 10);
}

int sine(int half_degrees)
{
    int angle = half_degrees % 720;
    if (angle < 0)
        angle += 720;
    int sign = 1;
    if (angle >= 360) {
        angle -= 360;
        sign = -1;
    }
    if (angle > 180)
        angle = 360 - angle;
    int degree = angle / 2;
    return sign * (angle % 2 ? (sines[degree] + sines[degree + 1]) / 2 : sines[degree]);
}

int cosine(int half_degrees)
{
    return sine(half_degrees + 180);
}

/* radius * part / 16384, to the nearest pixel. */
static int along(int radius, int part)
{
    int product = radius * part;
    return (product + (product < 0 ? -8192 : 8192)) / 16384;
}

int band_points(POINT points[BAND_POINTS], int cx, int cy, int inner, int outer, int from, int to)
{
    if (from > to) {
        int swap = from;
        from = to;
        to = swap;
    }
    /* A vertex at each whole multiple of 5 degrees keeps the chord within a fifth of a pixel of the arc, and gives
     * two bands of one ring the same edge where they overlap. */
    int count = 0, angles[BAND_POINTS / 2];
    for (int angle = from; angle < to && count < BAND_POINTS / 2 - 1; count++) {
        angles[count] = angle;
        int next = angle + 10 - (angle % 10 + 10) % 10;
        angle = next < to ? next : to;
    }
    angles[count++] = to;
    for (int i = 0; i < count; i++) {
        int c = cosine(angles[i]), s = sine(angles[i]);
        points[i].x = cx + along(outer, c);
        points[i].y = cy - along(outer, s);
        points[2 * count - 1 - i].x = cx + along(inner, c);
        points[2 * count - 1 - i].y = cy - along(inner, s);
    }
    return 2 * count;
}
