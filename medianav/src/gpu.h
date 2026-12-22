/* The dashboard's window drawn by the GPU: one mesh (mesh.h) a frame, over the whole screen, with the letters of
 * glyphs.h as its texture. */
#ifndef GPU_H
#define GPU_H

#include "mesh.h"

/* Whether the unit's navigation has the GPU's plane of the screen: before it does, starting the GPU here would leave the
 * navigation without the plane. */
int gpu_shared(void);
/* Prepares the GPU for a window; 0 when a step fails, which the log tells. */
int gpu_start(HWND window);
void gpu_stop(void);
/* Shows the plane before the first frame of a window that comes to the front: the navigation hides it as it leaves the
 * screen, and clears it as it ends. */
void gpu_show(void);
COLORREF gpu_key_colour(void);
/* Draws the mesh over black and shows it; 0 on an error. */
int gpu_draw(const Mesh *mesh);

#endif
