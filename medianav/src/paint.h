/*
 * Drawing shared by the dashboard's tabs: fonts, colours, plain shapes, colour mixing and arcs, with integer
 * arithmetic only. A canvas takes the shapes either to GDI, or to a mesh for the GPU, whose edges are smooth.
 */
#ifndef PAINT_H
#define PAINT_H

#include "mesh.h"
#include "trig.h"

#define SCREEN_W 800
#define SCREEN_H 480
#define TAB_BAR_TOP 418 /* the tabs draw above it */

/* Bold fonts, named after their height in pixels. */
enum {
    FONT_14, FONT_16, FONT_17, FONT_18, FONT_19, FONT_20, FONT_22, FONT_24, FONT_28, FONT_32, FONT_34, FONT_36,
    FONT_42, FONT_48,
    FONT_COUNT
};

#define C_BLACK RGB(0, 0, 0)
#define C_WHITE RGB(255, 255, 255)
#define C_LIGHT RGB(200, 206, 214)  /* labels, units */
#define C_GREYED RGB(138, 146, 156) /* values that stopped changing */
#define C_FAINT RGB(107, 118, 133)  /* outlines */
#define C_AXIS RGB(74, 84, 96)
#define C_FROZEN RGB(58, 64, 72) /* histories that stopped changing */
#define C_TRACK RGB(26, 31, 38)
#define C_BORDER RGB(86, 97, 111)
#define C_NEUTRAL RGB(240, 242, 245)
#define C_LOW RGB(91, 140, 255)
#define C_WATCH RGB(255, 149, 0)
#define C_RED RGB(255, 31, 61)

/* Hues of the measures, those of the NAS dashboard. */
#define C_POWER RGB(47, 170, 60)
#define C_LOAD RGB(213, 81, 129)
#define C_BOOST RGB(25, 158, 138)
#define C_FUEL RGB(217, 89, 38)
#define C_COOLANT RGB(230, 103, 103)
#define C_BATTERY RGB(143, 161, 182)

void paint_fonts_create(void);
void paint_fonts_delete(void);
HFONT paint_font(int font);

typedef struct {
    HDC dc;     /* with GDI, NULL otherwise */
    Mesh *mesh; /* for the GPU, NULL otherwise; the picture starts black and is drawn whole */
} Canvas;

/* A rectangle of a window or bitmap. */
void fill_dc(HDC dc, int left, int top, int right, int bottom, COLORREF colour);
/* Text in the middle of a rectangle of a window. */
void label_dc(HDC dc, LPCWSTR string, int font, COLORREF colour, int left, int top, int right, int bottom);

/* Rectangles and texts stay inside the zone from clip to unclip. */
void clip(const Canvas *canvas, const RECT *zone);
void unclip(const Canvas *canvas);
/* Black over what the canvas showed there before; nothing to do for the GPU. */
void erase(const Canvas *canvas, const RECT *zone);

void fill(const Canvas *canvas, int left, int top, int right, int bottom, COLORREF colour);
/* Outline of `thickness` pixels inside the rectangle. */
void frame(const Canvas *canvas, int left, int top, int right, int bottom, int thickness, COLORREF colour);
/* Text on a baseline, from x, up to x, or around x. */
enum { ALIGN_LEFT, ALIGN_RIGHT, ALIGN_CENTRE };
void text_at(const Canvas *canvas, LPCWSTR string, int font, COLORREF colour, int x, int baseline, int align);
/* The unit's time, in the top right corner of every tab. */
void clock_text(const Canvas *canvas, int hour, int minute);
void disc(const Canvas *canvas, int x, int y, int radius, COLORREF colour);
/* Circle, two pixels thick. */
void circle(const Canvas *canvas, int x, int y, int radius, COLORREF colour);
/* A polygon that the point (x, y) sees whole, MESH_POINTS points at most. */
void polygon(const Canvas *canvas, int x, int y, const POINT *points, int count, COLORREF colour);
/* Ring sector between two angles in half degrees, counted from the right, counterclockwise. */
void band(const Canvas *canvas, int x, int y, int inner, int outer, int from, int to, COLORREF colour);

/* Colour between two others, at `share` thousandths of the way (held to 0..1000). */
COLORREF mix(COLORREF from, COLORREF to, int share);
/* A hue lit by effort, in thousandths: dark at 0, the hue at 600, towards white above. */
COLORREF glow(COLORREF hue, int effort);

#endif
