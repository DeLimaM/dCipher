/* Draws the Drive tab (drive_view.h) above the tab bar. */
#ifndef DRIVE_DRAW_H
#define DRIVE_DRAW_H

#include "drive_view.h"
#include "paint.h"

/* Rectangle that holds every pixel of a zone. */
extern const RECT drive_zones[ZONE_COUNT];

/* Draws the zones whose bit is set, each over whatever it showed before. Zones never drawn need a black screen. */
void drive_draw(const Canvas *canvas, const DriveView *view, unsigned zones);

#endif
