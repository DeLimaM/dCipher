/* Host test of src/mesh.c, drawn by src/raster.c: areas covered, smooth edges, clip, and shapes without room. */
#include "mesh.h"
#include "raster.h"
#include "trig.h"

int printf(const char *, ...);
void *malloc(__SIZE_TYPE__);

static unsigned checks, failures;

#define CHECK(condition)                                                                                           \
    do {                                                                                                           \
        checks++;                                                                                                  \
        if (!(condition)) {                                                                                        \
            failures++;                                                                                            \
            printf("%s:%d: failed: %s\n", __FILE__, __LINE__, #condition);                                        \
        }                                                                                                          \
    } while (0)

#define SIDE 200
#define WHITE RGB(255, 255, 255)
#define AT(pixels) ((pixels) * MESH_PIXEL)

static int allocations = 2;
void *WINAPI VirtualAlloc(void *address, SIZE_T size, DWORD kind, DWORD access)
{
    (void)address, (void)kind, (void)access;
    return allocations-- > 0 ? malloc(size) : NULL;
}

static Mesh mesh;
static COLORREF picture[SIDE * SIDE];
static BYTE texels[16 * 16 * 4];

static void clear(void)
{
    mesh_clear(&mesh, SIDE, SIDE);
}

/* Draws the mesh; the area covered, in 255ths of a pixel, from the red channel. */
static int covered(void)
{
    int sum = 0;
    raster_mesh(picture, SIDE, SIDE, &mesh, texels, 16);
    for (int i = 0; i < SIDE * SIDE; i++)
        sum += (int)(picture[i] & 0xFF);
    return sum;
}

static int near(int value, int wanted, int margin)
{
    if (value >= wanted - margin && value <= wanted + margin)
        return 1;
    printf("  %d, not %d within %d\n", value, wanted, margin);
    return 0;
}

static int pixel(int x, int y)
{
    return (int)(picture[y * SIDE + x] & 0xFF);
}

static void test_rectangles(void)
{
    clear();
    mesh_rectangle(&mesh, 10, 20, 40, 25, WHITE);
    CHECK(covered() == 30 * 5 * 255);
    CHECK(pixel(10, 20) == 255 && pixel(39, 24) == 255 && !pixel(40, 24) && !pixel(9, 20) && !pixel(10, 25));
    clear();
    mesh.clip = (RECT){15, 0, 30, 22};
    mesh_rectangle(&mesh, 10, 20, 40, 25, RGB(255, 0, 7));
    CHECK(covered() == 15 * 2 * 255 && picture[20 * SIDE + 15] == RGB(255, 0, 7));
    mesh_rectangle(&mesh, 31, 20, 40, 25, WHITE);
    mesh_rectangle(&mesh, 20, 5, 20, 9, WHITE);
    CHECK(mesh.vertex_count == 4 && mesh.index_count == 6);
}

/* A picture keeps its texels in place, cut or not. */
static void test_pictures(void)
{
    clear();
    mesh_picture(&mesh, 50, 60, 4, 3, 8, 9, WHITE);
    covered();
    for (int y = 0; y < 3; y++)
        for (int x = 0; x < 4; x++)
            CHECK(pixel(50 + x, 60 + y) == texels[((9 + y) * 16 + 8 + x) * 4 + 3]);
    CHECK(!pixel(54, 60) && !pixel(50, 63));
    clear();
    mesh.clip = (RECT){52, 61, 60, 70};
    mesh_picture(&mesh, 50, 60, 4, 3, 8, 9, WHITE);
    covered();
    CHECK(pixel(52, 61) == texels[(10 * 16 + 10) * 4 + 3] && pixel(53, 62) == texels[(11 * 16 + 11) * 4 + 3]);
    CHECK(!pixel(51, 61) && !pixel(52, 60));
}

static void test_discs(void)
{
    static const int radii[] = {3, 7, 13, 60};
    for (unsigned i = 0; i < sizeof radii / sizeof radii[0]; i++) {
        int r = radii[i], area = r * r * 80111 / 100; /* 255 pi */
        clear();
        mesh_disc(&mesh, AT(100), AT(100), AT(r), WHITE);
        CHECK(near(covered(), area, area / 25));
        CHECK(pixel(100, 100) == 255 && !pixel(100 + r + 1, 100));
        /* somewhere on the outline, neither black nor white */
        int grey = 0;
        for (int x = 100; x < 101 + r; x++)
            grey += pixel(x, 100 - r / 2) > 0 && pixel(x, 100 - r / 2) < 255;
        CHECK(grey);
    }
}

static void test_rings(void)
{
    int area = (60 * 60 - 40 * 40) * 80111 / 100;
    clear();
    mesh_ring(&mesh, AT(100), AT(100), AT(40), AT(60), WHITE);
    CHECK(near(covered(), area, area / 50));
    CHECK(!pixel(100, 100) && pixel(150, 100) == 255 && pixel(100, 50) == 255 && !pixel(162, 100));
    clear();
    mesh_band(&mesh, AT(100), AT(100), AT(40), AT(60), 0, 180, WHITE); /* from the right to the top */
    CHECK(near(covered(), area / 4, area / 80));
    CHECK(pixel(135, 64) == 255 && !pixel(64, 64) && !pixel(135, 135) && !pixel(150, 102));
    int forward = covered();
    clear();
    mesh_band(&mesh, AT(100), AT(100), AT(40), AT(60), 180, 0, WHITE);
    CHECK(covered() == forward);
    clear();
    mesh_band(&mesh, AT(100), AT(100), AT(40), AT(60), 30, 30, WHITE);
    CHECK(!mesh.vertex_count);
}

static void test_polygons(void)
{
    const POINT square[] = {{AT(50), AT(50)}, {AT(90), AT(50)}, {AT(90), AT(90)}, {AT(50), AT(90)}};
    const POINT back[] = {square[3], square[2], square[1], square[0]};
    const POINT flat[] = {{AT(50), AT(50)}, {AT(60), AT(50)}, {AT(70), AT(50)}};
    const POINT centre = {AT(70), AT(70)};
    clear();
    mesh_polygon(&mesh, &centre, square, 4, WHITE);
    CHECK(near(covered(), 40 * 40 * 255, 40 * 255 / 2));
    CHECK(pixel(70, 70) == 255 && pixel(51, 51) == 255 && !pixel(48, 70) && !pixel(91, 70));
    int there = covered();
    clear();
    mesh_polygon(&mesh, &centre, back, 4, WHITE); /* points in the other order: the edge fades outwards too */
    CHECK(near(covered(), there, 200));
    clear();
    mesh_polygon(&mesh, &centre, square, 2, WHITE);
    mesh_polygon(&mesh, &centre, square, MESH_POINTS + 1, WHITE);
    mesh_polygon(&mesh, &centre, flat, 3, WHITE);
    CHECK(!mesh.vertex_count && !mesh.dropped);
}

static void test_room(void)
{
    clear();
    for (int i = 0; i < MESH_VERTICES / 4 + 3; i++)
        mesh_rectangle(&mesh, 0, 0, 1, 1, WHITE);
    CHECK(mesh.vertex_count == MESH_VERTICES && mesh.dropped == 3 && mesh.index_count <= MESH_INDICES);
    mesh_disc(&mesh, 0, 0, AT(3), WHITE);
    mesh_ring(&mesh, 0, 0, AT(3), AT(5), WHITE);
    mesh_band(&mesh, 0, 0, AT(3), AT(5), 0, 9, WHITE);
    const POINT points[] = {{0, 0}, {AT(9), 0}, {0, AT(9)}}, centre = {AT(3), AT(3)};
    mesh_polygon(&mesh, &centre, points, 3, WHITE);
    CHECK(mesh.vertex_count == MESH_VERTICES && mesh.dropped == 7);
    clear();
    CHECK(!mesh.vertex_count && !mesh.index_count && !mesh.dropped);
}

static void test_trigonometry(void)
{
    CHECK(sine(0) == 0 && sine(180) == TRIG_ONE && sine(60) == TRIG_ONE / 2 && sine(-180) == -TRIG_ONE);
    CHECK(cosine(0) == TRIG_ONE && cosine(360) == -TRIG_ONE && cosine(720 + 120) == TRIG_ONE / 2);
    CHECK(integer_root(0) == 0 && integer_root(99) == 9 && integer_root(100) == 10);
    CHECK(integer_root(0xFFFFFFFFu) == 65535);
}

int main(void)
{
    CHECK(mesh_create(&mesh));
    Mesh none;
    CHECK(!mesh_create(&none));
    for (int i = 0; i < 16 * 16; i++) {
        int plain = i / 16 < MESH_WHITE_SIZE && i % 16 < MESH_WHITE_SIZE;
        texels[4 * i] = texels[4 * i + 1] = texels[4 * i + 2] = 255;
        texels[4 * i + 3] = (BYTE)(plain ? 255 : i % 251);
    }
    test_rectangles();
    test_pictures();
    test_discs();
    test_rings();
    test_polygons();
    test_room();
    test_trigonometry();
    printf("%u checks, %u failures\n", checks, failures);
    return failures != 0;
}
