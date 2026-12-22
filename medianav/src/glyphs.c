#include "glyphs.h"
#include "paint.h"

/* Letters above 255 show as question marks: the tabs only use Latin-1. */
#define CODES 256
/* The bitmap a letter is drawn on, and where its pen starts: the largest font fits with room around. */
#define CELL_W 96
#define CELL_H 96
#define PEN_X 16
#define PEN_Y 64
#define SHELVES 64
/* A letter goes on a shelf at most this much taller than itself. */
#define SHELF_SLACK 3

typedef struct {
    BYTE known, stored; /* measured; and placed in the texture, which a space is not */
    short u, v, width, height;
    short left, top; /* of its picture, from the pen */
    short advance;
} Glyph;

typedef struct {
    short top, height, used;
} Shelf;

static Glyph glyphs[FONT_COUNT][CODES];
static Shelf shelves[SHELVES];
static int shelf_count, shelves_bottom;
static BYTE *atlas;
static int changed_top, changed_bottom;
static HDC cell_dc;
static HBITMAP cell_bitmap;
static HGDIOBJ cell_previous;
static WORD *cell;

int glyphs_create(void)
{
    BITMAPINFO565 info = {0};
    info.biSize = 40;
    info.biWidth = CELL_W;
    info.biHeight = -CELL_H;
    info.biPlanes = 1;
    info.biBitCount = 16;
    info.biCompression = BI_BITFIELDS;
    info.masks[0] = 0xF800;
    info.masks[1] = 0x07E0;
    info.masks[2] = 0x001F;
    void *bits = NULL;
    atlas = VirtualAlloc(NULL, ATLAS_SIZE * ATLAS_SIZE * 4, MEM_COMMIT, PAGE_READWRITE);
    cell_dc = CreateCompatibleDC(NULL);
    cell_bitmap = cell_dc ? CreateDIBSection(cell_dc, &info, DIB_RGB_COLORS, &bits, NULL, 0) : NULL;
    if (!atlas || !cell_bitmap) {
        glyphs_delete();
        return 0;
    }
    cell = bits;
    cell_previous = SelectObject(cell_dc, cell_bitmap);
    SetBkMode(cell_dc, TRANSPARENT);
    SetTextColor(cell_dc, C_WHITE);
    SetTextAlign(cell_dc, TA_LEFT | TA_BASELINE);
    for (unsigned i = 0; i < ATLAS_SIZE * ATLAS_SIZE; i++)
        ((DWORD *)atlas)[i] = 0x00FFFFFF;
    for (int y = 0; y < MESH_WHITE_SIZE; y++)
        for (int x = 0; x < MESH_WHITE_SIZE; x++)
            atlas[(y * ATLAS_SIZE + x) * 4 + 3] = 255;
    shelves[0] = (Shelf){0, MESH_WHITE_SIZE, MESH_WHITE_SIZE};
    shelf_count = 1;
    shelves_bottom = MESH_WHITE_SIZE + 1;
    changed_top = 0;
    changed_bottom = ATLAS_SIZE;
    for (int font = 0; font < FONT_COUNT; font++)
        for (int code = 0; code < CODES; code++)
            glyphs[font][code].known = 0;
    return 1;
}

void glyphs_delete(void)
{
    if (cell_previous)
        SelectObject(cell_dc, cell_previous);
    if (cell_bitmap)
        DeleteObject(cell_bitmap);
    if (cell_dc)
        DeleteDC(cell_dc);
    if (atlas)
        VirtualFree(atlas, 0, MEM_RELEASE);
    cell_previous = cell_bitmap = cell_dc = NULL;
    atlas = NULL;
    cell = NULL;
}

/* A place for a picture, one texel away from the others: the shelf that fits it best, or a new one. */
static int place(Glyph *g)
{
    Shelf *best = NULL;
    for (int i = 0; i < shelf_count; i++) {
        Shelf *s = &shelves[i];
        if (s->height >= g->height && s->height <= g->height + SHELF_SLACK && s->used + 1 + g->width <= ATLAS_SIZE &&
            (!best || s->height < best->height))
            best = s;
    }
    if (!best) {
        if (shelf_count == SHELVES || shelves_bottom + g->height > ATLAS_SIZE)
            return 0;
        best = &shelves[shelf_count++];
        *best = (Shelf){(short)shelves_bottom, g->height, -1};
        shelves_bottom += g->height + 1;
    }
    g->u = (short)(best->used + 1);
    g->v = best->top;
    best->used = (short)(g->u + g->width);
    return 1;
}

static int coverage(int x, int y)
{
    return cell[y * CELL_W + x] >> 5 & 63; /* the green of white over black */
}

/* Rectangle of the cell that the letter drawn there covers; 0 for a blank. */
static int ink(RECT *box)
{
    *box = (RECT){CELL_W, CELL_H, 0, 0};
    for (int y = 0; y < CELL_H; y++) {
        for (int x = 0; x < CELL_W; x++) {
            if (!coverage(x, y))
                continue;
            box->left = x < box->left ? x : box->left;
            box->right = x >= box->right ? x + 1 : box->right;
            box->top = y < box->top ? y : box->top;
            box->bottom = y + 1;
        }
    }
    return box->right > 0;
}

static void store(const Glyph *g, const RECT *box)
{
    for (int y = 0; y < g->height; y++)
        for (int x = 0; x < g->width; x++)
            atlas[((g->v + y) * ATLAS_SIZE + g->u + x) * 4 + 3] =
                (BYTE)((coverage(box->left + x, box->top + y) * 255 + 31) / 63);
    changed_top = g->v < changed_top ? g->v : changed_top;
    changed_bottom = g->v + g->height > changed_bottom ? g->v + g->height : changed_bottom;
}

/* The letter, drawn on its first use. */
static const Glyph *glyph(int font, WCHAR code)
{
    code = code < CODES ? code : L'?';
    Glyph *g = &glyphs[font][code];
    if (g->known)
        return g;
    SIZE size = {0, 0};
    RECT box;
    HGDIOBJ previous = SelectObject(cell_dc, paint_font(font));
    GetTextExtentExPointW(cell_dc, &code, 1, 0, NULL, NULL, &size);
    fill_dc(cell_dc, 0, 0, CELL_W, CELL_H, C_BLACK);
    ExtTextOutW(cell_dc, PEN_X, PEN_Y, 0, NULL, &code, 1, NULL);
    GetPixel(cell_dc, 0, 0); /* ends the drawing still queued before the bits are read */
    SelectObject(cell_dc, previous);
    *g = (Glyph){.known = 1, .stored = 1, .advance = (short)size.cx};
    if (!ink(&box))
        return g;
    g->width = (short)(box.right - box.left);
    g->height = (short)(box.bottom - box.top);
    g->left = (short)(box.left - PEN_X);
    g->top = (short)(box.top - PEN_Y);
    g->stored = (BYTE)place(g);
    if (g->stored)
        store(g, &box);
    return g;
}

void glyphs_text(Mesh *mesh, LPCWSTR string, int font, COLORREF colour, int x, int baseline)
{
    for (; *string; string++) {
        const Glyph *g = glyph(font, *string);
        if (!g->stored)
            mesh->dropped++;
        else if (g->width)
            mesh_picture(mesh, x + g->left, baseline + g->top, g->width, g->height, g->u, g->v, colour);
        x += g->advance;
    }
}

int glyphs_width(LPCWSTR string, int font)
{
    int width = 0;
    for (; *string; string++)
        width += glyph(font, *string)->advance;
    return width;
}

const BYTE *glyphs_texels(void)
{
    return atlas;
}

int glyphs_changed(int *top, int *bottom)
{
    *top = changed_top;
    *bottom = changed_bottom;
    changed_top = ATLAS_SIZE;
    changed_bottom = 0;
    return *top < *bottom;
}
