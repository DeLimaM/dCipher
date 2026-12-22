/*
 * The tabs drawn without a window, for Wine: a made-up drive goes through each tab's memory and picture, and each
 * picture is drawn by zones over the previous one, then copied to a screen as the dashboard does without the GPU, and
 * whole on a black screen. The two must agree to the pixel. The last picture of each scene is also drawn from the mesh
 * made for the GPU, and must only differ along edges. Each is written next to the program as SCENE.bmp and
 * SCENE-gpu.bmp; the log has one line per scene and a last line with the differences counted. The bitmaps have 16
 * bits a pixel, as the unit's screen.
 */
#include "app.h"
#include "debug_draw.h"
#include "drive_draw.h"
#include "glyphs.h"
#include "log.h"
#include "paint.h"
#include "raster.h"
#include "stats_draw.h"
#include "tabbar.h"

#define TICK 50 /* ms */
#define ODD_PIXELS 60 /* a scene may have this many where a thin shape falls between the pixels of the bitmap */

typedef struct {
    HDC dc;
    unsigned short *bits;
} Bitmap;

static Bitmap bitmap_new(void)
{
    BITMAPINFO565 info = {0};
    info.biSize = 40;
    info.biWidth = SCREEN_W;
    info.biHeight = -SCREEN_H;
    info.biPlanes = 1;
    info.biBitCount = 16;
    info.biCompression = BI_BITFIELDS;
    info.masks[0] = 0xF800;
    info.masks[1] = 0x07E0;
    info.masks[2] = 0x001F;
    Bitmap c = {CreateCompatibleDC(NULL), NULL};
    void *bits = NULL;
    HBITMAP bitmap = CreateDIBSection(c.dc, &info, DIB_RGB_COLORS, &bits, NULL, 0);
    SelectObject(c.dc, bitmap);
    c.bits = bits;
    return c;
}

/* The drive: a pedal and a brake that change with the scene, everything else following them. */
typedef struct {
    LPCWSTR name;
    int seconds, pedal, brake; /* pedal -100 (engine braking) to 100, brake in hundredths of g */
    int coolant, volts, state;
} Scene;

static const Scene scenes[] = {
    {L"no-file", 0, 0, 0, 0, 0, S_NO_FILE},        {L"cold", 6, 0, 0, 3100, 1450, S_LIVE},
    {L"normal", 100, 0, 0, 8000, 1450, S_LIVE},    {L"pull", 1, 100, 0, 8100, 1450, S_LIVE},
    {L"brake", 5, -100, 25, 8200, 1440, S_LIVE},   {L"cruise", 20, 38, 0, 8200, 1440, S_LIVE},
    {L"warm", 3, 60, 0, 9700, 1440, S_LIVE},       {L"battery", 3, 40, 0, 8800, 1560, S_LIVE},
    {L"alert", 3, 42, 0, 10800, 1170, S_LIVE},     {L"stale", 1, 42, 0, 8200, 1440, S_STALE},
    {L"no-data", 1, 42, 0, 8200, 1440, S_LOST},    {L"back", 3, 42, 0, 8200, 1440, S_LIVE},
    {L"missing", 2, 42, 0, 8200, 1440, S_LIVE},
};

static unsigned seed = 7;
static int noise(int amplitude)
{
    seed = seed * 1103515245u + 12345u;
    return (int)(seed >> 16 & 0x7FFF) % (2 * amplitude + 1) - amplitude;
}

static struct {
    int speed, torque, boost, lat, lon; /* hundredths */
    int coolant;
} car;

static Reading some(int value)
{
    Reading r = {1, value};
    return r;
}

static void step(const Scene *scene, int tick, DriveInput *in)
{
    static const signed char pedals[] = {55, 34, -60, 70, 36, 90, 30, -100, 45, 38};
    int normal = scene->seconds > 50, pedal = normal ? pedals[tick / 200 % 10] : scene->pedal;
    int brake = normal && tick / 200 % 10 == 7 ? 20 : scene->brake;
    int target = pedal > 0 ? 1800 + pedal * 215 : car.speed > 1200 && pedal < 0 ? -4200 : 1200;
    int boost = pedal > 0 ? pedal * pedal * 70 / 10000 + pedal * 55 / 100 : 0;
    car.torque += (target - car.torque) / 9 + noise(80);
    car.boost += (boost * 100 - car.boost) / 22;
    int lon = car.torque * 27 / 25000 - car.speed * 5 / 13000 - (car.speed ? brake : 0);
    car.speed += lon * 35 * TICK / 1000;
    car.speed = car.speed < 0 ? 0 : car.speed > 13000 ? 13000 : car.speed;
    car.lon += (lon * 100 - car.lon) / 4;
    car.lat += (sine(tick * 3) / 600 * car.speed / 90 - car.lat) / 5;
    int rpm = car.speed < 800 ? 850 : 1450 + car.speed * 31 / 100 % 900;
    int power = car.torque * (rpm / 10) / 702;
    int flow = pedal < 0 && car.speed > 1200 ? 0 : power * 19 / 100 + 50 + noise(5);
    flow = flow < 0 ? 0 : flow;
    in->power = some(power);
    in->torque = some(car.torque);
    in->torque_target = some(target);
    in->load = some(pedal > 0 ? 1800 + pedal * 82 : pedal < 0 ? 0 : 1700);
    in->boost = some(car.boost / 100 + noise(1));
    in->boost_target = some(boost);
    in->speed = some(car.speed);
    in->fuel_lh = some(flow);
    in->fuel_l100 = some(car.speed > 500 ? flow * 100 / (car.speed / 100) : 0);
    in->coolant = some(scene->coolant);
    in->battery = some(scene->volts + noise(4));
    in->charge = some(8400);
    in->lat = some(car.lat / 100);
    in->lon = some(car.lon / 100);
    in->dpf = some(scene->coolant > 10500 ? 100 : 0);
}

static void save(LPCWSTR name, const unsigned short *bits)
{
    WCHAR file[32], path[260];
    wsprintfW(file, L"%s.bmp", name);
    log_beside(file, path, 260);
    HANDLE out = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (out == INVALID_HANDLE_VALUE)
        return;
    unsigned short head[7] = {0x4D42};
    static DWORD info[13] = {40, SCREEN_W, (DWORD)-SCREEN_H, 1 | 16 << 16, BI_BITFIELDS, SCREEN_W * SCREEN_H * 2,
                             0,  0,        0,                0,            0xF800,       0x07E0,
                             0x001F};
    head[1] = (unsigned short)(66 + SCREEN_W * SCREEN_H * 2);
    head[2] = (unsigned short)((66 + SCREEN_W * SCREEN_H * 2) >> 16);
    head[5] = 66;
    DWORD done;
    WriteFile(out, head, 14, &done, NULL);
    WriteFile(out, info, 52, &done, NULL);
    WriteFile(out, bits, SCREEN_W * SCREEN_H * 2, &done, NULL);
    CloseHandle(out);
}

/* Pixels that differ between the two canvases, above the tab bar. */
static unsigned differing(const Bitmap *a, const Bitmap *b)
{
    unsigned different = 0;
    GetPixel(a->dc, 0, 0); /* ends the drawing still queued before the bits are read */
    GetPixel(b->dc, 0, 0);
    for (unsigned i = 0; i < SCREEN_W * TAB_BAR_TOP; i++)
        different += a->bits[i] != b->bits[i];
    return different;
}

/* The zones drawn, copied as the dashboard copies them to its window. */
static void copy_zones(const Bitmap *to, const Bitmap *from, unsigned zones)
{
    for (int zone = 0; zone < ZONE_COUNT; zone++) {
        const RECT *r = &drive_zones[zone];
        if (zones & 1u << zone)
            BitBlt(to->dc, r->left, r->top, r->right - r->left, r->bottom - r->top, from->dc, r->left, r->top, SRCCOPY);
    }
}

/* ---- The mesh ---- */

static Mesh mesh;
static COLORREF smooth[SCREEN_W * SCREEN_H];
static WORD smooth565[SCREEN_W * SCREEN_H];
#define TOLERANCE 24 /* of 255: rounding to 5-6-5, then blending */

/* Whether each channel is within what the bitmap has around the pixel, the way an edge gone smooth is. */
static int expected(const Bitmap *whole, int x, int y)
{
    for (int channel = 0; channel < 3; channel++) {
        static const int shifts[] = {11, 5, 0}, masks[] = {31, 63, 31};
        int low = 255, high = 0, value = (int)(smooth[y * SCREEN_W + x] >> 8 * channel & 0xFF);
        for (int ny = y - 1; ny <= y + 1; ny++) {
            for (int nx = x - 1; nx <= x + 1; nx++) {
                if (nx < 0 || ny < 0 || nx >= SCREEN_W || ny >= SCREEN_H)
                    continue;
                int near = (whole->bits[ny * SCREEN_W + nx] >> shifts[channel] & masks[channel]) * 255 / masks[channel];
                low = near < low ? near : low;
                high = near > high ? near : high;
            }
        }
        if (value < low - TOLERANCE || value > high + TOLERANCE)
            return 0;
    }
    return 1;
}

/* Draws the picture as the GPU does, saves it, and compares it with the bitmap that has it whole. */
static unsigned smooth_scene(LPCWSTR scene, const Bitmap *whole)
{
    unsigned odd = 0, first = 0;
    raster_mesh(smooth, SCREEN_W, SCREEN_H, &mesh, glyphs_texels(), ATLAS_SIZE);
    GetPixel(whole->dc, 0, 0);
    for (int y = 0; y < SCREEN_H; y++) {
        for (int x = 0; x < SCREEN_W; x++) {
            COLORREF c = smooth[y * SCREEN_W + x];
            smooth565[y * SCREEN_W + x] = (WORD)((c & 0xF8) << 8 | (c >> 5 & 0x7E0) | (c >> 19 & 0x1F));
            if (!expected(whole, x, y) && !odd++)
                first = (unsigned)(y * SCREEN_W + x);
        }
    }
    WCHAR line[128];
    wsprintfW(line, L"%s-gpu", scene);
    save(line, smooth565);
    wsprintfW(line, L"%s: mesh of %u vertices, %u triangles, %u dropped, %u pixels off, first at %u,%u", scene,
              mesh.vertex_count, mesh.index_count / 3, mesh.dropped, odd, first % SCREEN_W, first / SCREEN_W);
    log_wide(line);
    return mesh.dropped || odd > ODD_PIXELS;
}

/* The Stats tab over half an hour of driving: a picture every 20 s, then one per measure of its trace. */
static unsigned stats_scene(const Bitmap *zoned, const Bitmap *whole)
{
    const Canvas on_zoned = {zoned->dc, NULL}, on_whole = {whole->dc, NULL}, on_mesh = {NULL, &mesh};
    static StatsMemory memory;
    static StatsView shown, next;
    static DriveInput in;
    Scene drive = {L"stats", 1860, 0, 0, 3100, 1450, S_LIVE};
    unsigned pictures = 0, zones_drawn = 0, wrong = 0;
    int measure = M_POWER, ticks = drive.seconds * 1000 / TICK, last = ticks + (MEASURE_COUNT - 1) * 400;
    fill_dc(zoned->dc, 0, 0, SCREEN_W, SCREEN_H, C_BLACK);
    for (int tick = 0; tick <= last; tick++) {
        if (tick <= ticks) {
            drive.coolant = 3100 + tick < 8000 ? 3100 + tick : 8000;
            step(&drive, tick, &in);
            in.charge.value = 8400 + tick / 50;
            in.tank.have = 1;
            in.tank.value = 3400 - tick / 12000 * 100;
            stats_memory_feed(&memory, &in, 1, 5000 + (DWORD)tick * TICK);
        }
        if (tick % 400)
            continue;
        if (tick > ticks)
            measure = stats_next(measure);
        stats_view(&next, &memory, measure, S_LIVE, 5000 + (DWORD)(tick < ticks ? tick : ticks) * TICK, 14, 32);
        unsigned zones = pictures ? stats_view_changes(&shown, &next) : STATS_ZONES_ALL;
        stats_draw(&on_zoned, &next, zones);
        shown = next;
        fill_dc(whole->dc, 0, 0, SCREEN_W, SCREEN_H, C_BLACK);
        stats_draw(&on_whole, &next, STATS_ZONES_ALL);
        wrong += differing(zoned, whole) != 0;
        pictures++;
        for (; zones; zones &= zones - 1)
            zones_drawn++;
        if (tick >= ticks) {
            WCHAR name[32];
            wsprintfW(name, L"stats-%d", measure);
            tabbar_draw(&on_whole, B_STATS);
            GetPixel(whole->dc, 0, 0);
            save(name, whole->bits);
            mesh_clear(&mesh, SCREEN_W, SCREEN_H);
            stats_draw(&on_mesh, &next, STATS_ZONES_ALL);
            tabbar_draw(&on_mesh, B_STATS);
            wrong += smooth_scene(name, whole);
        }
    }
    WCHAR line[96];
    wsprintfW(line, L"stats: %u pictures, %u zones drawn, %u wrong", pictures, zones_drawn, wrong);
    log_wide(line);
    return wrong;
}

/* The Debug tab, a picture a second: nothing yet, two minutes of drive with a few slow draws, then the board silent,
 * then the file unreadable. */
static unsigned debug_scene(const Bitmap *zoned, const Bitmap *whole)
{
    const Canvas on_zoned = {zoned->dc, NULL}, on_whole = {whole->dc, NULL}, on_mesh = {NULL, &mesh};
    static DebugMemory memory;
    static DebugView shown, next;
    DebugInput in = {.ram = some(8800), .firmware = "auto-49", .table = "20261216.1"};
    unsigned pictures = 0, zones_drawn = 0, wrong = 0;
    unsigned long seq = 0;
    fill_dc(zoned->dc, 0, 0, SCREEN_W, SCREEN_H, C_BLACK);
    for (int second = 0; second < 130; second++) {
        int state = second < 1 ? S_NO_FILE : second < 124 ? S_LIVE : second < 127 ? S_STALE : S_LOST;
        in.frames = some(133800 + noise(20) * 100);
        in.uptime = some(second / 4 * 100);
        in.cores[0] = some((38 + noise(14)) * 100);
        in.cores[1] = some((70 + noise(22)) * 100);
        for (int k = 0; second && k < 20; k++) {
            in.frame_age = some((12 + noise(10)) * 100);
            debug_memory_read(&memory, second < 127, second < 124 ? ++seq : seq);
            if (second < 124 && k % 5)
                debug_memory_draw(&memory, second % 17 == 4 && k == 9 ? 160 : (unsigned)(38 + noise(16)),
                                  second % 2 ? 70 : 90, 1, in.frame_age, 50);
            debug_memory_read_time(&memory, (unsigned)(6 + noise(4)));
        }
        if (second)
            debug_memory_second(&memory, &in, state == S_LIVE, second < 124, 1000);
        if (second == 1)
            debug_memory_load(&memory, 63);
        debug_view(&next, &memory, &in, state, 14, 32);
        unsigned zones = pictures ? debug_view_changes(&shown, &next) : DEBUG_ZONES_ALL;
        debug_draw(&on_zoned, &next, zones);
        shown = next;
        fill_dc(whole->dc, 0, 0, SCREEN_W, SCREEN_H, C_BLACK);
        debug_draw(&on_whole, &next, DEBUG_ZONES_ALL);
        wrong += differing(zoned, whole) != 0;
        pictures++;
        for (; zones; zones &= zones - 1)
            zones_drawn++;
        LPCWSTR name = second == 0 ? L"debug-none" : second == 123 ? L"debug" : second == 126 ? L"debug-lost" : NULL;
        if (name || second == 129) {
            name = name ? name : L"debug-unreadable";
            tabbar_draw(&on_whole, B_DEBUG);
            GetPixel(whole->dc, 0, 0);
            save(name, whole->bits);
            mesh_clear(&mesh, SCREEN_W, SCREEN_H);
            debug_draw(&on_mesh, &next, DEBUG_ZONES_ALL);
            tabbar_draw(&on_mesh, B_DEBUG);
            wrong += smooth_scene(name, whole);
        }
    }
    WCHAR line[96];
    wsprintfW(line, L"debug: %u pictures, %u zones drawn, %u wrong", pictures, zones_drawn, wrong);
    log_wide(line);
    return wrong;
}

int app_main(HINSTANCE instance)
{
    static DriveMemory memory;
    static DriveView shown, next;
    static DriveInput in;
    (void)instance;
    log_init(L"\\drawtest.log");
    paint_fonts_create();
    Bitmap zoned = bitmap_new(), whole = bitmap_new(), screen = bitmap_new();
    if (!zoned.bits || !whole.bits || !screen.bits || !mesh_create(&mesh) || !glyphs_create())
        return 1;
    const Canvas on_zoned = {zoned.dc, NULL}, on_whole = {whole.dc, NULL}, on_mesh = {NULL, &mesh};
    unsigned differences = 0, pictures = 0;
    DWORD now = 1000;
    int first = 1;
    for (unsigned s = 0; s < sizeof scenes / sizeof scenes[0]; s++) {
        const Scene *scene = &scenes[s];
        int ticks = scene->seconds * 1000 / TICK;
        unsigned zones_drawn = 0, wrong = 0;
        for (int tick = 0; tick <= ticks; tick++, now += TICK) {
            int live = scene->state == S_LIVE;
            if (live) {
                step(scene, tick, &in);
                if (s == sizeof scenes / sizeof scenes[0] - 1)
                    in = (DriveInput){.fuel_lh = in.fuel_lh, .speed = in.speed};
                else
                    drive_memory_point(&memory, in.lat.value, in.lon.value);
            }
            drive_memory_feed(&memory, &in, live, now);
            Verdict battery = {in.battery.value > DRIVE_BATTERY_HIGH ? TONE_WATCH
                               : in.battery.have && in.battery.value < DRIVE_BATTERY_VERY_LOW ? TONE_ALERT
                                                                                              : TONE_NORMAL,
                               NULL};
            drive_view(&next, &in, &memory, scene->state, battery, 14, 32 + (int)(now / 60000));
            unsigned zones = first ? ZONES_ALL : drive_view_changes(&shown, &next);
            first = 0;
            drive_draw(&on_zoned, &next, zones);
            copy_zones(&screen, &zoned, zones);
            shown = next;
            for (; zones; zones &= zones - 1)
                zones_drawn++;
            fill_dc(whole.dc, 0, 0, SCREEN_W, SCREEN_H, C_BLACK);
            drive_draw(&on_whole, &next, ZONES_ALL);
            GetPixel(screen.dc, 0, 0); /* ends the drawing still queued before the bits are read */
            GetPixel(whole.dc, 0, 0);
            unsigned different = 0;
            for (unsigned i = 0; i < SCREEN_W * TAB_BAR_TOP; i++) {
                if (screen.bits[i] == whole.bits[i])
                    continue;
                if (!different++ && differences + wrong < 20) {
                    WCHAR place[64];
                    wsprintfW(place, L"%s, picture %d: first difference at %u,%u", scene->name, tick, i % SCREEN_W,
                              i / SCREEN_W);
                    log_wide(place);
                }
            }
            wrong += different != 0;
            pictures++;
        }
        tabbar_draw(&on_whole, B_DRIVE);
        GetPixel(whole.dc, 0, 0);
        save(scene->name, whole.bits);
        mesh_clear(&mesh, SCREEN_W, SCREEN_H);
        drive_draw(&on_mesh, &next, ZONES_ALL);
        tabbar_draw(&on_mesh, B_DRIVE);
        differences += smooth_scene(scene->name, &whole);
        WCHAR line[96];
        wsprintfW(line, L"%s: %d pictures, %u zones drawn, %u wrong", scene->name, ticks + 1, zones_drawn, wrong);
        log_wide(line);
        differences += wrong;
    }
    differences += stats_scene(&zoned, &whole);
    differences += debug_scene(&zoned, &whole);
    WCHAR line[64];
    wsprintfW(line, L"%u pictures, %u differ", pictures, differences);
    log_wide(line);
    glyphs_delete();
    paint_fonts_delete();
    return differences != 0;
}
