#include "drive_view.h"

const LPCWSTR drive_state_words[] = {L"NO FILE", L"BAD FILE", L"", L"STALE", L"NO DATA"};

static void push(short *samples, unsigned *count, unsigned room, int value)
{
    if (*count == room) {
        for (unsigned i = 1; i < room; i++)
            samples[i - 1] = samples[i];
        (*count)--;
    }
    samples[(*count)++] = (short)(value < -32767 ? -32767 : value > 32767 ? 32767 : value);
}

static int clamp(int value, int low, int high)
{
    return value < low ? low : value > high ? high : value;
}

/* The bar that ends: fuel over distance, when the car moved for a third of it. */
static int bar_value(const DriveMemory *m)
{
    if (m->bar_ms < FUEL_TRACE_MS / 3 || m->bar_speed < 10000)
        return NOTHING;
    unsigned value = m->bar_flow / (m->bar_speed / 10000);
    return value > 32767 ? 32767 : (int)value;
}

void drive_memory_feed(DriveMemory *m, const DriveInput *in, int live, DWORD now)
{
    if (!live) {
        m->started = 0;
        return;
    }
    if (!m->started) {
        m->started = 1;
        m->last_tick = m->last_power = m->last_fuel = now;
        m->bar_flow = m->bar_speed = m->bar_ms = 0;
        return;
    }
    DWORD step = now - m->last_tick;
    m->last_tick = now;
    if (step <= DRIVE_TICK_MAX_MS && in->fuel_lh.have && in->speed.have && in->speed.value >= 0) {
        /* Held to 100 L/h and 250 km/h, so that no sum overflows. */
        unsigned flow = (unsigned)clamp(in->fuel_lh.value, 0, 10000) * step;
        unsigned speed = (unsigned)clamp(in->speed.value, 0, 25000) * step;
        if (in->speed.value > FUEL_MOVING) {
            m->bar_flow += flow;
            m->bar_speed += speed;
            m->bar_ms += step;
        }
        m->rest_flow += flow;
        m->rest_speed += speed;
        m->trip_flow += m->rest_flow / 1000;
        m->trip_speed += m->rest_speed / 1000;
        m->rest_flow %= 1000;
        m->rest_speed %= 1000;
    }
    if (now - m->last_power >= POWER_TRACE_MS) {
        m->last_power = now;
        push(m->power, &m->powers, POWER_TRACE, in->power.have ? in->power.value / 100 : NOTHING + 1);
        if (!in->power.have)
            m->power[m->powers - 1] = NOTHING;
    }
    if (now - m->last_fuel >= FUEL_TRACE_MS) {
        m->last_fuel = now;
        int value = bar_value(m);
        push(m->fuel, &m->fuels, FUEL_TRACE, value);
        if (value == NOTHING)
            m->fuel[m->fuels - 1] = NOTHING;
        m->bar_flow = m->bar_speed = m->bar_ms = 0;
    }
}

void drive_memory_point(DriveMemory *m, int lat, int lon)
{
    unsigned count = m->points;
    push(m->lat, &count, TRAIL, lat);
    push(m->lon, &m->points, TRAIL, lon);
}

int drive_memory_average(const DriveMemory *m, int *average)
{
    if (m->trip_speed < 36000) /* 0.1 km, in hundredths of km/h x s */
        return 0;
    /* flow / speed x 10000, in an order that keeps 32 bits for days of driving */
    *average = (int)(m->trip_flow * 100 / (m->trip_speed / 100));
    return 1;
}

static void number(NumberView *view, Reading r, int digits)
{
    drive_text(view->text, r.have, clamp(r.value, -9999999, 9999999), digits);
}

/* Step of a value on an arc from `low` (negative) to `high`. */
static int arc_step(int value, int low, int high)
{
    if (value < 0)
        return ARC_ZERO - clamp(value, low, 0) * ARC_ZERO / low;
    return ARC_ZERO + clamp(value, 0, high) * (ARC_STEPS - ARC_ZERO) / high;
}

static void arc(ArcView *view, Reading r, Reading target, int low, int high)
{
    view->have = (short)r.have;
    view->have_target = (short)target.have;
    if (r.have) {
        view->step = (short)arc_step(r.value, low, high);
        view->below = r.value < 0;
    }
    if (target.have)
        view->target = (short)arc_step(target.value, low, high);
}

static int nearest(int value, int divisor)
{
    return (value + (value < 0 ? -divisor : divisor) / 2) / divisor;
}

void drive_view(DriveView *v, const DriveInput *in, const DriveMemory *m, int state, Verdict battery, int hour,
                int minute)
{
    *v = (DriveView){0};
    v->state = (short)state;
    number(&v->power, in->power, 0);
    for (unsigned i = 0; i < POWER_TRACE; i++)
        v->power_trace[i] = NOTHING;
    for (unsigned i = 0; i < m->powers; i++) { /* 42 pixels for 100 hp; engine braking, smaller, is stretched */
        int power = m->power[i];
        if (power != NOTHING)
            power = power < 0 ? clamp(nearest(power * 67, 100), -20, 0) : clamp(nearest(power * 42, 100), 0, 45);
        v->power_trace[POWER_TRACE - m->powers + i] = (short)power;
    }
    number(&v->load.number, in->load, 0);
    for (int i = 0; i < 10; i++)
        v->load.lit += in->load.have && in->load.value > i * 1000 + 200;
    number(&v->torque.number, in->torque, 0);
    v->torque.have_target = (short)in->torque_target.have;
    number(&v->torque.target, in->torque_target, 0);
    number(&v->boost.number, in->boost, 2);
    v->boost.have_target = (short)in->boost_target.have;
    number(&v->boost.target, in->boost_target, 2);
    arc(&v->torque_arc, in->torque, in->torque_target, -6000, 25000);
    arc(&v->boost_arc, in->boost, in->boost_target, -20, 160);
    if (in->lat.have && in->lon.have) {
        v->field.points = (short)m->points;
        for (unsigned i = 0; i < m->points; i++) { /* 0.8 g at 140 pixels, held to a circle of 78 hundredths */
            int lat = m->lat[i], lon = m->lon[i], distance = drive_distance(lat, lon);
            if (distance > 78) {
                lat = lat * 78 / distance;
                lon = lon * 78 / distance;
            }
            v->field.x[i] = (short)(-lat * 7 / 4);
            v->field.y[i] = (short)(lon * 7 / 4);
        }
    }
    v->dpf = state == S_LIVE && in->dpf.have && in->dpf.value == 100;
    v->clock.hour = (short)hour;
    v->clock.minute = (short)minute;
    v->fuel.moving = in->speed.have && in->speed.value > FUEL_MOVING;
    number(&v->fuel.number, v->fuel.moving ? in->fuel_l100 : in->fuel_lh, 1);
    int average = 0;
    v->fuel_trace.average = (short)drive_memory_average(m, &average);
    for (unsigned i = 0; i < FUEL_TRACE; i++)
        v->fuel_trace.bars[i] = NOTHING;
    for (unsigned i = 0; i < m->fuels && v->fuel_trace.average; i++)
        if (m->fuel[i] != NOTHING) /* 2.4 pixels for 1 L/100 km */
            v->fuel_trace.bars[FUEL_TRACE - m->fuels + i] =
                (short)clamp(nearest((m->fuel[i] - average) * 24, 1000), -18, 20);
    number(&v->health.coolant, in->coolant, 0);
    number(&v->health.battery, in->battery, 1);
    number(&v->health.charge, in->charge, 0);
    if (in->coolant.have) {
        v->health.coolant_tone = (short)drive_coolant(in->coolant.value).tone;
        v->health.coolant_level = (short)(clamp(in->coolant.value, 0, 12000) * 54 / 12000);
    }
    v->health.battery_tone = (short)battery.tone;
    v->health.battery_high = battery.tone != TONE_NORMAL && in->battery.have && in->battery.value > DRIVE_BATTERY_HIGH;
    if (in->charge.have)
        v->health.charge_level = (short)(clamp(in->charge.value, 0, 10000) * 64 / 10000);
}

int view_differ(const void *a, const void *b, unsigned size)
{
    const short *p = a, *q = b;
    for (unsigned i = 0; i < size / sizeof(short); i++)
        if (p[i] != q[i])
            return 1;
    return 0;
}

unsigned drive_view_changes(const DriveView *a, const DriveView *b)
{
    if (a->state != b->state)
        return ZONES_ALL;
    unsigned zones = 0;
#define COMPARE(zone, member)                                                                                      \
    if (view_differ(&a->member, &b->member, sizeof a->member))                                                          \
    zones |= 1u << (zone)
    COMPARE(Z_POWER, power);
    COMPARE(Z_POWER_TRACE, power_trace);
    COMPARE(Z_LOAD, load);
    COMPARE(Z_TORQUE, torque);
    COMPARE(Z_TORQUE_ARC, torque_arc);
    COMPARE(Z_FIELD, field);
    COMPARE(Z_BOOST_ARC, boost_arc);
    COMPARE(Z_DPF, dpf);
    COMPARE(Z_CLOCK, clock);
    COMPARE(Z_FUEL, fuel);
    COMPARE(Z_FUEL_TRACE, fuel_trace);
    COMPARE(Z_HEALTH, health);
    COMPARE(Z_BOOST, boost);
#undef COMPARE
    return zones;
}
