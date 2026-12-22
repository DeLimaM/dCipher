/* Draws the Debug tab (debug_view.h) above the tab bar. */
#ifndef DEBUG_DRAW_H
#define DEBUG_DRAW_H

#include "debug_view.h"
#include "paint.h"

/* Rectangle of each zone. */
extern const RECT debug_zones[DEBUG_ZONES];

/* Draws the zones whose bit is set, each over whatever it showed before. */
void debug_draw(const Canvas *canvas, const DebugView *view, unsigned zones);

#endif
