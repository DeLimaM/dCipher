/* Draws the Drive tab (drive_view.h) above the tab bar. */
#ifndef DRIVE_DRAW_H
#define DRIVE_DRAW_H

#include "drive_view.h"

/* Rectangle that holds every pixel of a zone. */
extern const RECT drive_zones[ZONE_COUNT];

/* Draws the zones whose bit is set, each over whatever it showed before. Zones never drawn need a black screen. */
void drive_draw(HDC dc, const DriveView *view, unsigned zones);

/* The field without accelerations, drawn once on a bitmap of BACKDROP pixels a side, for drive_update. */
#define BACKDROP 306
void drive_backdrop(HDC dc);

/* Same pixels as drive_draw(dc, next, zones) where `shown` was drawn, for less: the field and the arcs are drawn again
 * only around what moved, the figures without their names and units. `boxes` receives, for each of these zones, the rectangle that holds the pixels changed.
 * Without a backdrop (NULL) the field is drawn whole. */
void drive_update(HDC dc, HDC backdrop, const DriveView *shown, const DriveView *next, unsigned zones,
                  RECT boxes[ZONE_COUNT]);

#endif
