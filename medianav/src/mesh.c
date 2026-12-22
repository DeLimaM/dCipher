#include "mesh.h"
#include "trig.h"

#define HALF (MESH_PIXEL / 2)
#define UNIT 256 /* length of a unit normal */

int mesh_create(Mesh *mesh)
{
    mesh->vertices = VirtualAlloc(NULL, MESH_VERTICES * sizeof *mesh->vertices, MEM_COMMIT, PAGE_READWRITE);
    mesh->indices = VirtualAlloc(NULL, MESH_INDICES * sizeof *mesh->indices, MEM_COMMIT, PAGE_READWRITE);
    return mesh->vertices && mesh->indices;
}

void mesh_clear(Mesh *mesh, int width, int height)
{
    mesh->vertex_count = mesh->index_count = mesh->dropped = 0;
    mesh->clip = (RECT){0, 0, width, height};
}

/* Room for a shape, whole or not at all; the number of its first vertex, or -1. */
static int reserve(Mesh *mesh, int vertices, int indices)
{
    if (mesh->vertex_count + (unsigned)vertices > MESH_VERTICES ||
        mesh->index_count + (unsigned)indices > MESH_INDICES) {
        mesh->dropped++;
        return -1;
    }
    return (int)mesh->vertex_count;
}

static void vertex(Mesh *mesh, int x, int y, int u, int v, COLORREF colour, int alpha)
{
    Vertex *out = &mesh->vertices[mesh->vertex_count++];
    out->x = (short)x;
    out->y = (short)y;
    out->u = (short)u;
    out->v = (short)v;
    out->rgba[0] = (BYTE)colour;
    out->rgba[1] = (BYTE)(colour >> 8);
    out->rgba[2] = (BYTE)(colour >> 16);
    out->rgba[3] = (BYTE)alpha;
}

static void plain(Mesh *mesh, int x, int y, COLORREF colour, int alpha)
{
    vertex(mesh, x, y, MESH_WHITE, MESH_WHITE, colour, alpha);
}

static void triangle(Mesh *mesh, int a, int b, int c)
{
    WORD *out = &mesh->indices[mesh->index_count];
    out[0] = (WORD)a;
    out[1] = (WORD)b;
    out[2] = (WORD)c;
    mesh->index_count += 3;
}

/* Two triangles over the corners a, b, d, c, in the order met around the quad. */
static void quad(Mesh *mesh, int a, int b, int c, int d)
{
    triangle(mesh, a, b, c);
    triangle(mesh, c, b, d);
}

/* Cuts a rectangle to the clip; 0 when nothing is left. */
static int cut(const Mesh *mesh, RECT *r)
{
    const RECT *clip = &mesh->clip;
    r->left = r->left > clip->left ? r->left : clip->left;
    r->top = r->top > clip->top ? r->top : clip->top;
    r->right = r->right < clip->right ? r->right : clip->right;
    r->bottom = r->bottom < clip->bottom ? r->bottom : clip->bottom;
    return r->left < r->right && r->top < r->bottom;
}

/* u and v at the origin of the screen, and `per` texel per pixel: 0 for a plain colour. */
static void rectangle(Mesh *mesh, const RECT *r, int u, int v, int per, COLORREF colour)
{
    int first = reserve(mesh, 4, 6);
    if (first < 0)
        return;
    for (int corner = 0; corner < 4; corner++) {
        int x = corner & 1 ? r->right : r->left, y = corner & 2 ? r->bottom : r->top;
        vertex(mesh, x * MESH_PIXEL, y * MESH_PIXEL, u + x * per, v + y * per, colour, 255);
    }
    quad(mesh, first, first + 1, first + 2, first + 3);
}

void mesh_rectangle(Mesh *mesh, int left, int top, int right, int bottom, COLORREF colour)
{
    RECT r = {left, top, right, bottom};
    if (cut(mesh, &r))
        rectangle(mesh, &r, MESH_WHITE, MESH_WHITE, 0, colour);
}

void mesh_picture(Mesh *mesh, int x, int y, int width, int height, int u, int v, COLORREF colour)
{
    RECT r = {x, y, x + width, y + height};
    if (cut(mesh, &r))
        rectangle(mesh, &r, u - x, v - y, 1, colour);
}

/* Direction square to the way from a to b, on its left on the screen (y down), of length UNIT. */
static POINT normal(const POINT *a, const POINT *b)
{
    int dx = b->x - a->x, dy = b->y - a->y;
    int length = integer_root((unsigned)(dx * dx) + (unsigned)(dy * dy));
    POINT n = {0, 0};
    if (length) {
        n.x = dy * UNIT / length;
        n.y = -dx * UNIT / length;
    }
    return n;
}

void mesh_polygon(Mesh *mesh, const POINT *centre, const POINT *points, int count, COLORREF colour)
{
    int area = 0;
    if (count < 3 || count > MESH_POINTS)
        return;
    for (int i = 0; i < count; i++) {
        const POINT *a = &points[i], *b = &points[(i + 1) % count];
        area += (a->x - points[0].x) * (b->y - points[0].y) - (b->x - points[0].x) * (a->y - points[0].y);
    }
    if (!area)
        return;
    int first = reserve(mesh, 1 + 2 * count, 9 * count);
    if (first < 0)
        return;
    plain(mesh, centre->x, centre->y, colour, 255);
    for (int i = 0; i < count; i++) {
        const POINT *p = &points[i];
        POINT before = normal(&points[(i + count - 1) % count], p), after = normal(p, &points[(i + 1) % count]);
        /* The two edges moved by half a pixel meet along the sum of their normals, farther away the sharper the
         * corner: held to twice the distance. */
        int spread = UNIT + (before.x * after.x + before.y * after.y) / UNIT;
        spread = spread < UNIT / 2 ? UNIT / 2 : spread;
        int out_x = (before.x + after.x) * HALF / spread, out_y = (before.y + after.y) * HALF / spread;
        if (area < 0) {
            out_x = -out_x;
            out_y = -out_y;
        }
        plain(mesh, p->x - out_x, p->y - out_y, colour, 255);
        plain(mesh, p->x + out_x, p->y + out_y, colour, 0);
    }
    for (int i = 0; i < count; i++) {
        int here = first + 1 + 2 * i, next = first + 1 + 2 * ((i + 1) % count);
        triangle(mesh, first, here, next);
        quad(mesh, here, here + 1, next, next + 1);
    }
}

/* radius * part / TRIG_ONE, rounded. */
static int along(int radius, int part)
{
    int product = radius * part;
    return (product + (product < 0 ? -TRIG_ONE / 2 : TRIG_ONE / 2)) / TRIG_ONE;
}

void mesh_disc(Mesh *mesh, int x, int y, int radius, COLORREF colour)
{
    int step = radius < 5 * MESH_PIXEL ? 45 : radius < 10 * MESH_PIXEL ? 30 : 20, count = 720 / step;
    int first = reserve(mesh, 1 + 2 * count, 9 * count);
    if (first < 0)
        return;
    plain(mesh, x, y, colour, 255);
    for (int i = 0; i < count; i++) {
        int c = cosine(i * step), s = sine(i * step);
        plain(mesh, x + along(radius - HALF, c), y - along(radius - HALF, s), colour, 255);
        plain(mesh, x + along(radius + HALF, c), y - along(radius + HALF, s), colour, 0);
    }
    for (int i = 0; i < count; i++) {
        int here = first + 1 + 2 * i, next = first + 1 + 2 * ((i + 1) % count);
        triangle(mesh, first, here, next);
        quad(mesh, here, here + 1, next, next + 1);
    }
}

/* Four vertices across a ring at an angle, `aside` further along the ring: outside, inside, inside, outside. */
static void across(Mesh *mesh, int x, int y, int inner, int outer, int angle, int aside, COLORREF colour, int alpha)
{
    const int radii[4] = {inner - HALF, inner + HALF, outer - HALF, outer + HALF};
    int c = cosine(angle), s = sine(angle);
    for (int i = 0; i < 4; i++)
        plain(mesh, x + along(radii[i], c) - along(aside, s), y - along(radii[i], s) - along(aside, c), colour,
              i == 1 || i == 2 ? alpha : 0);
}

/* `columns` groups of four vertices from `first`, joined into three strips; closed: the last one to the first. */
static void strips(Mesh *mesh, int first, int columns, int closed)
{
    for (int i = 0; i < columns - !closed; i++) {
        int here = first + 4 * i, next = first + 4 * ((i + 1) % columns);
        for (int k = 0; k < 3; k++)
            quad(mesh, here + k, here + k + 1, next + k, next + k + 1);
    }
}

/* Angles between two vertices of an arc: 2.5 degrees keep the chord within a tenth of a pixel of the largest. */
#define ARC_STEP 5

void mesh_band(Mesh *mesh, int x, int y, int inner, int outer, int from, int to, COLORREF colour)
{
    if (from > to) {
        int swap = from;
        from = to;
        to = swap;
    }
    if (from == to)
        return;
    int parts = (to - from + ARC_STEP - 1) / ARC_STEP, columns = parts + 3;
    int first = reserve(mesh, 4 * columns, 18 * (columns - 1));
    if (first < 0)
        return;
    across(mesh, x, y, inner, outer, from, -HALF, colour, 0);
    across(mesh, x, y, inner, outer, from, HALF, colour, 255);
    for (int i = 1; i < parts; i++)
        across(mesh, x, y, inner, outer, from + i * ARC_STEP, 0, colour, 255);
    across(mesh, x, y, inner, outer, to, -HALF, colour, 255);
    across(mesh, x, y, inner, outer, to, HALF, colour, 0);
    strips(mesh, first, columns, 0);
}

void mesh_ring(Mesh *mesh, int x, int y, int inner, int outer, COLORREF colour)
{
    int columns = 720 / (2 * ARC_STEP);
    int first = reserve(mesh, 4 * columns, 18 * columns);
    if (first < 0)
        return;
    for (int i = 0; i < columns; i++)
        across(mesh, x, y, inner, outer, i * 2 * ARC_STEP, 0, colour, 255);
    strips(mesh, first, columns, 1);
}
