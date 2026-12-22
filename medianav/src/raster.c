#include "raster.h"

typedef long long Wide;

/* Twice the area of (a, b, p), positive when p is on the right of a to b on a screen whose y goes down. */
static Wide side(const Vertex *a, const Vertex *b, int x, int y)
{
    return (Wide)(b->x - a->x) * (y - a->y) - (Wide)(b->y - a->y) * (x - a->x);
}

/* A pixel on an edge shared by two triangles belongs to one of them: the one whose top or left edge it is. */
static int owned(Wide value, const Vertex *a, const Vertex *b)
{
    return value > 0 || (!value && (a->y == b->y ? b->x > a->x : b->y < a->y));
}

static int least(int a, int b, int c)
{
    a = a < b ? a : b;
    return a < c ? a : c;
}

static int most(int a, int b, int c)
{
    return -least(-a, -b, -c);
}

static COLORREF blend(COLORREF under, const int colour[3], int alpha)
{
    COLORREF out = 0;
    for (int i = 0; i < 3; i++) {
        int below = (int)(under >> 8 * i & 0xFF);
        out |= (COLORREF)((colour[i] * alpha + below * (255 - alpha) + 127) / 255) << 8 * i;
    }
    return out;
}

static void triangle(COLORREF *picture, int width, int height, const Vertex *a, const Vertex *b, const Vertex *c,
                     const BYTE *texels, int size)
{
    Wide area = side(a, b, c->x, c->y);
    if (area < 0) {
        const Vertex *swap = b;
        b = c;
        c = swap;
        area = -area;
    }
    if (!area)
        return;
    int left = least(a->x, b->x, c->x) / MESH_PIXEL - 1, right = most(a->x, b->x, c->x) / MESH_PIXEL + 1;
    int top = least(a->y, b->y, c->y) / MESH_PIXEL - 1, bottom = most(a->y, b->y, c->y) / MESH_PIXEL + 1;
    left = left < 0 ? 0 : left;
    top = top < 0 ? 0 : top;
    for (int py = top; py < height && py <= bottom; py++) {
        for (int px = left; px < width && px <= right; px++) {
            int x = px * MESH_PIXEL + MESH_PIXEL / 2, y = py * MESH_PIXEL + MESH_PIXEL / 2;
            Wide wa = side(b, c, x, y), wb = side(c, a, x, y), wc = side(a, b, x, y);
            if (!owned(wa, b, c) || !owned(wb, c, a) || !owned(wc, a, b))
                continue;
            int u = (int)((wa * a->u + wb * b->u + wc * c->u) / area);
            int v = (int)((wa * a->v + wb * b->v + wc * c->v) / area);
            const BYTE *texel = texels + (v * size + u) * 4;
            int channels[4];
            for (int i = 0; i < 4; i++)
                channels[i] = (int)((wa * a->rgba[i] + wb * b->rgba[i] + wc * c->rgba[i]) / area) * texel[i] / 255;
            COLORREF *out = &picture[py * width + px];
            *out = blend(*out, channels, channels[3]);
        }
    }
}

void raster_mesh(COLORREF *picture, int width, int height, const Mesh *mesh, const BYTE *texels, int size)
{
    for (int i = 0; i < width * height; i++)
        picture[i] = RGB(0, 0, 0);
    for (unsigned i = 0; i + 2 < mesh->index_count; i += 3) {
        const WORD *index = &mesh->indices[i];
        triangle(picture, width, height, &mesh->vertices[index[0]], &mesh->vertices[index[1]],
                 &mesh->vertices[index[2]], texels, size);
    }
}
