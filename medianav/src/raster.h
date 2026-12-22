/* Draws a mesh without a GPU, for drawtest.exe: pixels whose centre is inside a triangle, the texture's nearest texel,
 * blended over the picture, as gpu.c asks from OpenGL. */
#ifndef RASTER_H
#define RASTER_H

#include "mesh.h"

/* `picture`: width x height colours, `texels`: `size` x `size` texels of 4 bytes. */
void raster_mesh(COLORREF *picture, int width, int height, const Mesh *mesh, const BYTE *texels, int size);

#endif
