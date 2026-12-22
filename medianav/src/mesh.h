/*
 * Shapes and letters of one picture as triangles for the GPU, with smooth edges: along the outline of a shape runs a
 * strip one pixel wide, half inside and half outside, whose vertices go from opaque to transparent. The part without a
 * window nor a GPU: gpu.c draws the mesh, glyphs.c gives the letters their place in the texture. Integer arithmetic
 * only; places are in sixteenths of a pixel, from the top left corner of the screen.
 */
#ifndef MESH_H
#define MESH_H

#include "wince.h"

#define MESH_PIXEL 16
#define MESH_VERTICES 16384
#define MESH_INDICES 32768
/* Plain shapes take their colour from a block of opaque white at the origin of the texture: its centre, in texels. */
#define MESH_WHITE_SIZE 4
#define MESH_WHITE 2

typedef struct {
    short x, y; /* sixteenths of a pixel */
    short u, v; /* texels */
    BYTE rgba[4];
} Vertex;

typedef struct {
    Vertex *vertices;
    WORD *indices; /* three per triangle */
    unsigned vertex_count, index_count;
    unsigned dropped; /* shapes left out for want of room */
    RECT clip;        /* pixels; rectangles and letters are cut to it, not the other shapes */
} Mesh;

/* Room for MESH_VERTICES and MESH_INDICES; 0 without memory. */
int mesh_create(Mesh *mesh);
/* Empties the mesh for a new picture of that size, in pixels. */
void mesh_clear(Mesh *mesh, int width, int height);

/* Whole pixels, without smoothing. */
void mesh_rectangle(Mesh *mesh, int left, int top, int right, int bottom, COLORREF colour);
/* A picture of the texture, its top left texel at (u, v), one texel per pixel. */
void mesh_picture(Mesh *mesh, int x, int y, int width, int height, int u, int v, COLORREF colour);

/* A polygon that `centre` sees whole, points in either order, at most MESH_POINTS. */
#define MESH_POINTS 48
void mesh_polygon(Mesh *mesh, const POINT *centre, const POINT *points, int count, COLORREF colour);
void mesh_disc(Mesh *mesh, int x, int y, int radius, COLORREF colour);
/* Ring sector between two angles in half degrees, counted from the right, counterclockwise. */
void mesh_band(Mesh *mesh, int x, int y, int inner, int outer, int from, int to, COLORREF colour);
/* A whole ring. */
void mesh_ring(Mesh *mesh, int x, int y, int inner, int outer, COLORREF colour);

#endif
