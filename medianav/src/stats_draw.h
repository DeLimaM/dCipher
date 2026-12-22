/* Draws the Stats tab (stats_view.h) above the tab bar. */
#ifndef STATS_DRAW_H
#define STATS_DRAW_H

#include "stats_view.h"
#include "paint.h"

/* Rectangle of each zone. */
extern const RECT stats_zones[STATS_ZONES];

/* Draws the zones whose bit is set, each over whatever it showed before. */
void stats_draw(const Canvas *canvas, const StatsView *view, unsigned zones);

/* Whether a tap there changes the measure of the trace. */
int stats_trace_hit(int x, int y);

#endif
