#include "paint.h"
#include "glyphs.h"

static const short font_heights[FONT_COUNT] = {14, 16, 17, 18, 19, 20, 22, 24, 28, 32, 34, 36, 42, 48};
static HFONT fonts[FONT_COUNT];

void paint_fonts_create(void)
{
    for (unsigned i = 0; i < FONT_COUNT; i++) {
        LOGFONTW font = {0};
        font.lfHeight = -font_heights[i];
        font.lfWeight = FW_BOLD;
        font.lfQuality = ANTIALIASED_QUALITY;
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

void fill_dc(HDC dc, int left, int top, int right, int bottom, COLORREF colour)
{
    RECT rect = {left, top, right, bottom};
    HBRUSH brush = CreateSolidBrush(colour);
    FillRect(dc, &rect, brush);
    DeleteObject(brush);
}

void label_dc(HDC dc, LPCWSTR string, int font, COLORREF colour, int left, int top, int right, int bottom)
{
    RECT rect = {left, top, right, bottom};
    HGDIOBJ previous = SelectObject(dc, fonts[font]);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, colour);
    DrawTextW(dc, string, -1, &rect, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    SelectObject(dc, previous);
}

void clip(const Canvas *canvas, const RECT *zone)
{
    if (canvas->mesh)
        canvas->mesh->clip = *zone;
    else
        IntersectClipRect(canvas->dc, zone->left, zone->top, zone->right, zone->bottom);
}

void unclip(const Canvas *canvas)
{
    if (canvas->mesh)
        canvas->mesh->clip = (RECT){0, 0, SCREEN_W, SCREEN_H};
    else
        SelectClipRgn(canvas->dc, NULL);
}

void erase(const Canvas *canvas, const RECT *zone)
{
    if (!canvas->mesh)
        fill_dc(canvas->dc, zone->left, zone->top, zone->right, zone->bottom, C_BLACK);
}

void fill(const Canvas *canvas, int left, int top, int right, int bottom, COLORREF colour)
{
    if (canvas->mesh)
        mesh_rectangle(canvas->mesh, left, top, right, bottom, colour);
    else
        fill_dc(canvas->dc, left, top, right, bottom, colour);
}

void frame(const Canvas *canvas, int left, int top, int right, int bottom, int thickness, COLORREF colour)
{
    fill(canvas, left, top, right, top + thickness, colour);
    fill(canvas, left, bottom - thickness, right, bottom, colour);
    fill(canvas, left, top + thickness, left + thickness, bottom - thickness, colour);
    fill(canvas, right - thickness, top + thickness, right, bottom - thickness, colour);
}

void text_at(const Canvas *canvas, LPCWSTR string, int font, COLORREF colour, int x, int baseline, int align)
{
    static const UINT aligns[] = {TA_LEFT, TA_RIGHT, TA_CENTER};
    if (canvas->mesh) {
        int width = align == ALIGN_LEFT ? 0 : glyphs_width(string, font);
        glyphs_text(canvas->mesh, string, font, colour, x - (align == ALIGN_CENTRE ? width / 2 : width), baseline);
        return;
    }
    HDC dc = canvas->dc;
    UINT length = 0;
    while (string[length])
        length++;
    HGDIOBJ previous = SelectObject(dc, fonts[font]);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, colour);
    UINT previous_align = SetTextAlign(dc, TA_BASELINE | aligns[align]);
    ExtTextOutW(dc, x, baseline, 0, NULL, string, length, NULL);
    SetTextAlign(dc, previous_align); /* DrawText wants the default alignment */
    SelectObject(dc, previous);
}

void clock_text(const Canvas *canvas, int hour, int minute)
{
    WCHAR clock[8];
    wsprintfW(clock, L"%02u:%02u", (unsigned)hour, (unsigned)minute);
    text_at(canvas, clock, FONT_34, C_WHITE, SCREEN_W - 12, 40, ALIGN_RIGHT);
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

/* Middle of a pixel, in the units of a mesh: shapes are given around pixels, as the lines through their centre. */
static int middle(int pixel)
{
    return pixel * MESH_PIXEL + MESH_PIXEL / 2;
}

void disc(const Canvas *canvas, int x, int y, int radius, COLORREF colour)
{
    if (canvas->mesh) {
        mesh_disc(canvas->mesh, middle(x), middle(y), middle(radius), colour);
        return;
    }
    HGDIOBJ previous[2];
    HBRUSH brush = shape_begin(canvas->dc, colour, previous);
    Ellipse(canvas->dc, x - radius, y - radius, x + radius + 2, y + radius + 2);
    shape_end(canvas->dc, brush, previous);
}

void circle(const Canvas *canvas, int x, int y, int radius, COLORREF colour)
{
    if (canvas->mesh) {
        mesh_ring(canvas->mesh, middle(x), middle(y), (radius - 1) * MESH_PIXEL, (radius + 1) * MESH_PIXEL, colour);
        return;
    }
    HDC dc = canvas->dc;
    HPEN pen = CreatePen(PS_SOLID, 2, colour);
    HGDIOBJ old_pen = SelectObject(dc, pen), old_brush = SelectObject(dc, GetStockObject(NULL_BRUSH));
    Ellipse(dc, x - radius, y - radius, x + radius + 1, y + radius + 1);
    SelectObject(dc, old_pen);
    SelectObject(dc, old_brush);
    DeleteObject(pen);
}

static void polygon_dc(HDC dc, const POINT *points, int count, COLORREF colour)
{
    HGDIOBJ previous[2];
    HBRUSH brush = shape_begin(dc, colour, previous);
    Polygon(dc, points, count);
    shape_end(dc, brush, previous);
}

void polygon(const Canvas *canvas, int x, int y, const POINT *points, int count, COLORREF colour)
{
    if (!canvas->mesh) {
        polygon_dc(canvas->dc, points, count, colour);
        return;
    }
    POINT fine[MESH_POINTS], centre = {middle(x), middle(y)};
    if (count > MESH_POINTS)
        return;
    for (int i = 0; i < count; i++)
        fine[i] = (POINT){middle(points[i].x), middle(points[i].y)};
    mesh_polygon(canvas->mesh, &centre, fine, count, colour);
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

/* radius * part / 16384, to the nearest pixel. */
static int along(int radius, int part)
{
    int product = radius * part;
    return (product + (product < 0 ? -8192 : 8192)) / 16384;
}

#define BAND_POINTS 72
static int band_points(POINT points[BAND_POINTS], int cx, int cy, int inner, int outer, int from, int to)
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

void band(const Canvas *canvas, int x, int y, int inner, int outer, int from, int to, COLORREF colour)
{
    if (canvas->mesh) {
        mesh_band(canvas->mesh, middle(x), middle(y), inner * MESH_PIXEL, outer * MESH_PIXEL, from, to, colour);
        return;
    }
    POINT points[BAND_POINTS];
    polygon_dc(canvas->dc, points, band_points(points, x, y, inner, outer, from, to), colour);
}
