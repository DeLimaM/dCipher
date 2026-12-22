#include "drive_draw.h"
#include "paint.h"

/* Centre of the arcs and of the field, radii of the arcs' track, and how far their zone and the field's reach: the
 * target marks stick out of the track, and the two zones stay one pixel apart. */
#define CX 400
#define CY 208
#define INNER 162
#define OUTER 192
#define ZONE_INNER 153
#define ZONE_OUTER 201
#define FIELD 151

const RECT drive_zones[ZONE_COUNT] = {
    [Z_POWER] = {0, 0, 198, 77},
    [Z_POWER_TRACE] = {0, 77, 198, 146},
    [Z_LOAD] = {0, 146, 198, 254},
    [Z_TORQUE] = {0, 298, 198, 398},
    [Z_TORQUE_ARC] = {198, 6, 400, 401},
    [Z_FIELD] = {248, 56, 553, 361},
    [Z_BOOST_ARC] = {400, 6, 602, 401},
    [Z_DPF] = {326, 401, 474, TAB_BAR_TOP},
    [Z_CLOCK] = {690, 0, 800, 50},
    [Z_FUEL] = {602, 54, 800, 128},
    [Z_FUEL_TRACE] = {602, 128, 800, 176},
    [Z_HEALTH] = {602, 184, 800, 280},
    [Z_BOOST] = {602, 298, 800, 398},
};

/* A figure with its name above and its unit beside it. */
static void figure(HDC dc, LPCWSTR name, COLORREF hue, const NumberView *number, int font, LPCWSTR unit, int x,
                   int name_y, int baseline, int unit_x, int live)
{
    text_at(dc, name, FONT_19, hue, x, name_y, ALIGN_LEFT);
    text_at(dc, number->text, font, live ? C_WHITE : C_GREYED, x, baseline, ALIGN_LEFT);
    text_at(dc, unit, FONT_18, C_LIGHT, unit_x, baseline, ALIGN_RIGHT);
}

static void power_trace(HDC dc, const DriveView *v, int live)
{
    for (int i = 0; i < POWER_TRACE; i++) {
        int h = v->power_trace[i], x = 14 + i * 196 / 100;
        if (h == NOTHING)
            continue;
        if (h >= 0) /* 34 pixels: 80 hp, lit in full */
            fill(dc, x, 122 - h, x + 2, 123, live ? glow(C_POWER, h * 1000 / 34) : C_FROZEN);
        else
            fill(dc, x, 122, x + 2, 122 - h, live ? C_LOW : C_FROZEN);
    }
    fill(dc, 14, 122, 190, 123, C_FAINT);
}

static void load(HDC dc, const DriveView *v, int live)
{
    figure(dc, L"Load", C_LOAD, &v->load.number, FONT_36, L"%", 14, 166, 206, 190, live);
    for (int i = 0; i < 10; i++) {
        int x = 14 + i * 178 / 10, top = 250 - (80 + i * 26) / 10;
        if (live && i < v->load.lit) {
            fill(dc, x, top, x + 15, 250, glow(C_LOAD, 150 + i * 1000 / 9));
        } else {
            fill(dc, x, top, x + 15, 250, C_TRACK);
            frame(dc, x, top, x + 15, 250, 1, C_AXIS);
        }
    }
}

/* Torque at the foot of its arc, with its target next to the white mark that stands for it on the arc. */
static void torque(HDC dc, const DriveView *v, int live)
{
    text_at(dc, L"Torque", FONT_19, C_POWER, 14, 318, ALIGN_LEFT);
    text_at(dc, v->torque.number.text, FONT_42, live ? C_WHITE : C_GREYED, 14, 362, ALIGN_LEFT);
    text_at(dc, L"Nm", FONT_18, C_LIGHT, 14, 390, ALIGN_LEFT);
    if (live && v->torque.have_target) {
        fill(dc, 64, 374, 69, 392, C_WHITE);
        text_at(dc, v->torque.target.text, FONT_18, C_LIGHT, 76, 390, ALIGN_LEFT);
    }
}

static void boost(HDC dc, const DriveView *v, int live)
{
    text_at(dc, L"Boost", FONT_19, C_BOOST, 788, 318, ALIGN_RIGHT);
    text_at(dc, v->boost.number.text, FONT_42, live ? C_WHITE : C_GREYED, 788, 362, ALIGN_RIGHT);
    text_at(dc, L"bar", FONT_18, C_LIGHT, 788, 390, ALIGN_RIGHT);
    if (live && v->boost.have_target) {
        fill(dc, 684, 374, 689, 392, C_WHITE);
        text_at(dc, v->boost.target.text, FONT_18, C_LIGHT, 696, 390, ALIGN_LEFT);
    }
}

/* Part of an arc between two steps: on the left (side < 0) steps climb clockwise from 250 degrees, on the right
 * counterclockwise from -70. */
static void band(HDC dc, int side, int inner, int outer, int from, int to, COLORREF colour)
{
    POINT points[BAND_POINTS];
    int count = side < 0 ? band_points(points, CX, CY, inner, outer, 500 - from, 500 - to)
                         : band_points(points, CX, CY, inner, outer, -140 + from, -140 + to);
    polygon(dc, points, count, colour);
}

static void arc(HDC dc, int side, const ArcView *a, COLORREF hue, int live)
{
    band(dc, side, ZONE_INNER, ZONE_OUTER, -6, ARC_STEPS + 6, C_BLACK);
    band(dc, side, INNER - 2, OUTER + 2, -1, ARC_STEPS + 1, C_FAINT);
    band(dc, side, INNER, OUTER, 0, ARC_STEPS, C_TRACK);
    if (live && a->have) {
        int from = a->step > ARC_ZERO ? a->step : ARC_ZERO;
        if (a->have_target && a->target > from + 2)
            band(dc, side, INNER, OUTER, from, a->target, mix(C_BLACK, hue, 380));
        int effort = (a->step - ARC_ZERO) * 1100 / (ARC_STEPS - ARC_ZERO);
        if (a->step != ARC_ZERO)
            band(dc, side, INNER, OUTER, ARC_ZERO, a->step, a->below ? C_LOW : glow(hue, effort));
    }
    band(dc, side, INNER - 8, OUTER + 2, ARC_ZERO - 2, ARC_ZERO + 2, C_LIGHT);
    if (live && a->have_target)
        band(dc, side, INNER - 6, OUTER + 7, a->target - 4, a->target + 4, C_WHITE);
}

static void field(HDC dc, const DriveView *v)
{
    disc(dc, CX, CY, FIELD, C_BLACK);
    HPEN ring = CreatePen(PS_SOLID, 2, C_FAINT);
    HGDIOBJ old_pen = SelectObject(dc, ring), old_brush = SelectObject(dc, GetStockObject(NULL_BRUSH));
    Ellipse(dc, CX - 44, CY - 44, CX + 45, CY + 45); /* 0.25 g */
    Ellipse(dc, CX - 88, CY - 88, CX + 89, CY + 89); /* 0.5 g */
    SelectObject(dc, old_pen);
    SelectObject(dc, old_brush);
    DeleteObject(ring);
    fill(dc, CX - 140, CY, CX + 140, CY + 1, C_AXIS);
    fill(dc, CX, CY - 140, CX + 1, CY + 140, C_AXIS);
    text_at(dc, L"0.5", FONT_16, C_LIGHT, CX + 66, CY + 82, ALIGN_LEFT);
    if (v->state != S_LIVE) {
        fill(dc, CX - 105, CY - 30, CX + 105, CY + 30, C_BLACK);
        text_at(dc, drive_state_words[v->state], FONT_34, C_WHITE, CX, CY + 12, ALIGN_CENTRE);
        return;
    }
    fill(dc, CX - 6, CY - 1, CX + 6, CY + 1, C_LIGHT);
    fill(dc, CX - 1, CY - 6, CX + 1, CY + 6, C_LIGHT);
    int last = v->field.points - 1;
    for (int i = 0; i < last; i++) {
        int age = i * 1000 / last;
        disc(dc, CX + v->field.x[i], CY - v->field.y[i], 2 + age * 5 / 1000,
             mix(RGB(48, 55, 64), RGB(184, 192, 202), age));
    }
    if (last >= 0) {
        disc(dc, CX + v->field.x[last], CY - v->field.y[last], 13, C_BLACK);
        disc(dc, CX + v->field.x[last], CY - v->field.y[last], 11, C_WHITE);
    }
}

static void fuel_trace(HDC dc, const DriveView *v, int live)
{
    if (!v->fuel_trace.average)
        return;
    for (int i = 0; i < FUEL_TRACE; i++) {
        int h = v->fuel_trace.bars[i], x = 604 + i * 615 / 100;
        if (h == NOTHING)
            fill(dc, x + 1, 150, x + 4, 154, C_FAINT);
        else if (h > 0)
            fill(dc, x, 152 - h, x + 5, 152, live ? glow(C_FUEL, 450 + h * 25) : C_FROZEN);
        else
            fill(dc, x, 152, x + 5, 152 + (h ? -h : 1), live ? C_LIGHT : C_FROZEN);
    }
    fill(dc, 604, 152, 788, 153, C_WHITE); /* the trip's average */
}

/* Coolant or battery past a threshold: a box in the colour of its word, over its whole share of the zone. */
static void alert(HDC dc, int x, int w, int tone, LPCWSTR word, LPCWSTR value, LPCWSTR unit)
{
    int wide = w > 100;
    fill(dc, x, 186, x + w, 278, tone == TONE_ALERT ? C_RED : C_WATCH);
    text_at(dc, word, FONT_18, C_BLACK, x + 8, 207, ALIGN_LEFT);
    text_at(dc, value, wide ? FONT_48 : FONT_32, C_BLACK, x + 8, wide ? 262 : 256, ALIGN_LEFT);
    text_at(dc, unit, wide ? FONT_20 : FONT_16, C_BLACK, x + w - 7, wide ? 262 : 207, ALIGN_RIGHT);
}

static void health(HDC dc, const DriveView *v, int live)
{
    int hot = live && v->health.coolant_tone >= TONE_WATCH, volts = live && v->health.battery_tone >= TONE_WATCH;
    LPCWSTR hot_word = v->health.coolant_tone == TONE_ALERT ? L"HOT" : L"WARM";
    LPCWSTR volts_word = v->health.battery_high ? L"HIGH" : L"LOW";
    if (hot)
        alert(dc, 602, volts ? 91 : 186, v->health.coolant_tone, hot_word, v->health.coolant.text, L"\u00B0C");
    if (volts)
        alert(dc, hot ? 697 : 602, hot ? 91 : 186, v->health.battery_tone, volts_word, v->health.battery.text, L"V");
    if (hot || volts)
        return;
    int cold = live && v->health.coolant_tone == TONE_LOW;
    COLORREF level = !live ? C_GREYED : cold ? C_LOW : C_LIGHT, ink = !live ? C_GREYED : C_WHITE;
    frame(dc, 606, 189, 618, 248, 2, C_FAINT); /* a thermometer */
    disc(dc, 612, 254, 9, C_FAINT);
    disc(dc, 612, 254, 7, level);
    fill(dc, 609, 246 - v->health.coolant_level, 615, 250, level);
    text_at(dc, v->health.coolant.text, FONT_28, cold ? C_LOW : ink, 630, 228, ALIGN_LEFT);
    text_at(dc, L"\u00B0C", FONT_16, C_LIGHT, 698, 228, ALIGN_RIGHT);
    text_at(dc, cold ? L"COLD" : L"Coolant", FONT_16, cold ? C_LOW : C_COOLANT, 630, 254, ALIGN_LEFT);
    frame(dc, 710, 191, 782, 215, 2, C_FAINT); /* a battery */
    fill(dc, 782, 198, 787, 208, C_FAINT);
    fill(dc, 714, 195, 714 + v->health.charge_level, 211, live ? C_LIGHT : C_GREYED);
    text_at(dc, v->health.battery.text, FONT_22, ink, 710, 240, ALIGN_LEFT);
    text_at(dc, L"V", FONT_16, C_LIGHT, 788, 240, ALIGN_RIGHT);
    text_at(dc, v->health.charge.text, FONT_16, C_BATTERY, 710, 262, ALIGN_LEFT);
    text_at(dc, L"%", FONT_16, C_BATTERY, 788, 262, ALIGN_RIGHT);
}

static void draw_zone(HDC dc, const DriveView *v, int zone)
{
    int live = v->state == S_LIVE;
    const RECT *r = &drive_zones[zone];
    int rectangle = zone != Z_TORQUE_ARC && zone != Z_BOOST_ARC && zone != Z_FIELD;
    if (rectangle) { /* clipped, so that no letter of the unit's font reaches the next zone */
        IntersectClipRect(dc, r->left, r->top, r->right, r->bottom);
        fill(dc, r->left, r->top, r->right, r->bottom, C_BLACK);
    }
    switch (zone) {
    case Z_POWER:
        figure(dc, L"Power", C_POWER, &v->power, FONT_42, L"hp", 14, 28, 72, 190, live);
        break;
    case Z_POWER_TRACE:
        power_trace(dc, v, live);
        break;
    case Z_LOAD:
        load(dc, v, live);
        break;
    case Z_TORQUE:
        torque(dc, v, live);
        break;
    case Z_TORQUE_ARC:
        arc(dc, -1, &v->torque_arc, C_POWER, live);
        break;
    case Z_FIELD:
        field(dc, v);
        break;
    case Z_BOOST_ARC:
        arc(dc, 1, &v->boost_arc, C_BOOST, live);
        break;
    case Z_DPF:
        if (v->dpf) {
            fill(dc, r->left, r->top, r->right, r->bottom, C_RED);
            text_at(dc, L"DPF CLOGGED", FONT_16, C_BLACK, CX, r->bottom - 2, ALIGN_CENTRE);
        }
        break;
    case Z_CLOCK:
        clock_text(dc, v->clock.hour, v->clock.minute);
        break;
    case Z_FUEL:
        figure(dc, L"Fuel", C_FUEL, &v->fuel.number, FONT_42, v->fuel.moving ? L"L/100" : L"L/h", 604, 76, 120, 788,
               live);
        break;
    case Z_FUEL_TRACE:
        fuel_trace(dc, v, live);
        break;
    case Z_HEALTH:
        health(dc, v, live);
        break;
    default:
        boost(dc, v, live);
        break;
    }
    if (rectangle)
        SelectClipRgn(dc, NULL);
}

void drive_draw(HDC dc, const DriveView *view, unsigned zones)
{
    SetBkMode(dc, TRANSPARENT);
    for (int zone = 0; zone < ZONE_COUNT; zone++)
        if (zones & 1u << zone)
            draw_zone(dc, view, zone);
}
