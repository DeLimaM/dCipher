/*
 * The letters of the dashboard as pictures in one texture, for the GPU: GDI draws each letter of a font once, with
 * smooth edges, and its place in the texture is kept. The texture is white everywhere, its alpha channel is the
 * share of each pixel that the letter covers. Its first texels are the opaque block plain shapes use (mesh.h).
 */
#ifndef GLYPHS_H
#define GLYPHS_H

#include "mesh.h"

#define ATLAS_SIZE 512

/* 0 without the memory or the bitmap it needs. */
int glyphs_create(void);
void glyphs_delete(void);

/* Text on a baseline, `x` where the pen starts. A letter without room left in the texture counts as dropped. */
void glyphs_text(Mesh *mesh, LPCWSTR string, int font, COLORREF colour, int x, int baseline);
/* How far the pen goes. */
int glyphs_width(LPCWSTR string, int font);

/* The texture, 4 bytes a texel, red first, and its lines written since the last call: [*top, *bottom); 0 when none. */
const BYTE *glyphs_texels(void);
int glyphs_changed(int *top, int *bottom);

#endif
