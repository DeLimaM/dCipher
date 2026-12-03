/*
 * The unit's home screen (5.2.8, 800 x 480): where its Radio tile is, and how to tell the home screen from the
 * pixels of the screen. The six tiles are drawn by AppMain in a window whose class name changes from one start to
 * the next, and the foreground window does not tell which screen shows, so the picture is what is checked.
 */
#ifndef HOME_H
#define HOME_H

#include "wince.h"

/* The Radio tile, border included (right and bottom exclusive), and the top of its label band. */
#define RADIO_LEFT 79
#define RADIO_TOP 117
#define RADIO_RIGHT 283
#define RADIO_BOTTOM 248
#define RADIO_BAND 194

#define HOME_POINTS 9

typedef struct {
    short x, y;
    COLORREF colour;
} HomePoint;

/* Points checked, all outside the Radio tile: the label bands of the five other tiles, then black between them. */
extern const HomePoint home_points[HOME_POINTS];

/* Reads the colour of the screen at (x, y); CLR_INVALID when it cannot. */
typedef COLORREF (*PixelReader)(void *context, int x, int y);

/* Whether the home screen shows: every point within the tolerance of its colour. Every point is read, and the
 * colours stored in seen (HOME_POINTS entries) when it is not NULL. */
int home_shown(PixelReader read, void *context, COLORREF *seen);

#endif
