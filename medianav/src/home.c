/*
 * Home screen check. Colours come from the unit's screen captures. The screen has 16 bits per pixel: GetPixel may
 * widen 5 or 6 bits to 8 by shifting or by repeating the high bits, which differ by 7 at most, hence the tolerance.
 */
#include "home.h"

#define TOLERANCE 12

const HomePoint home_points[HOME_POINTS] = {
    {310, 238, RGB(90, 28, 0)}, /* Media label band */
    {528, 238, RGB(90, 0, 66)}, /* Phone */
    {90, 386, RGB(0, 85, 90)},  /* Map */
    {310, 386, RGB(0, 80, 90)}, /* Nav */
    {528, 386, RGB(0, 32, 90)}, /* Settings */
    {290, 180, RGB(0, 0, 0)},   /* between Radio and Media */
    {510, 320, RGB(0, 0, 0)},   /* between Nav and Settings */
    {400, 105, RGB(0, 0, 0)},   /* above the tiles */
    {400, 410, RGB(0, 0, 0)},   /* below the tiles */
};

static int near(COLORREF read, COLORREF expected)
{
    for (unsigned shift = 0; shift < 24; shift += 8) {
        int a = (int)(read >> shift & 0xFF), b = (int)(expected >> shift & 0xFF);
        if (a - b > TOLERANCE || b - a > TOLERANCE)
            return 0;
    }
    return 1;
}

int home_shown(PixelReader read, void *context, COLORREF *seen)
{
    int shown = 1;
    for (unsigned i = 0; i < HOME_POINTS; i++) {
        COLORREF colour = read(context, home_points[i].x, home_points[i].y);
        if (seen)
            seen[i] = colour;
        if (colour == CLR_INVALID || !near(colour, home_points[i].colour))
            shown = 0;
    }
    return shown;
}
