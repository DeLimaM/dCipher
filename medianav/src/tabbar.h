/* The bar at the bottom of the dashboard: a home button, then a tab per page. */
#ifndef TABBAR_H
#define TABBAR_H

#include "wince.h"

enum { B_HOME, B_DRIVE, B_STATS, B_DEBUG, BUTTON_COUNT };

extern const LPCWSTR tabbar_names[BUTTON_COUNT];

/* Framed buttons, the open tab's in reverse. */
void tabbar_draw(HDC dc, int open);

/* Button under a tap, whose sides reach half way to the next ones; -1 above the bar. */
int tabbar_hit(int x, int y);

#endif
