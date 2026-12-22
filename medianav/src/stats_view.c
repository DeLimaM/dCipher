#include "stats_view.h"
#include "trig.h"

const LPCWSTR stats_names[MEASURE_COUNT] = {L"Power",      L"Torque",  L"Load",    L"Boost", L"Fuel, moving",
                                            L"Coolant", L"Battery", L"Charge"};

/* Scale of the band and the trace, and decimals. */
static const struct {
    int low, high, digits;
} scales[MEASURE_COUNT] = {
    {-2500, 11000, 0}, {-6000, 25000, 0}, {0, 10000, 0},    {-20, 160, 2},  {0, 2500, 1},
    {0, 12000, 0},     {1100, 1600, 1}, {0, 10000, 0},
};

int stats_next(int measure)
{
    return (measure + 1) % MEASURE_COUNT;
}

static int clamp(int value, int low, int high)
{
    return value < low ? low : value > high ? high : value;
}

/* 64 by 32 bits, the compiler's own division being in a library the program does without. The quotient must fit 32
 * bits and the divisor 31. */
static unsigned divide(unsigned long long dividend, unsigned divisor)
{
    unsigned rest = 0, quotient = 0;
    for (int i = 0; i < 64; i++) {
        rest = rest << 1 | (unsigned)(dividend >> 63);
        dividend <<= 1;
        quotient <<= 1;
        if (rest >= divisor) {
            rest -= divisor;
            quotient |= 1;
        }
    }
    return quotient;
}

/* ---- Counting ---- */

static void count(MeasureMemory *m, int measure, int value, DWORD step)
{
    int low = scales[measure].low, high = scales[measure].high;
    value = clamp(value, -STATS_OFFSET, STATS_OFFSET);
    m->bins[clamp((clamp(value, low, high) - low) * STATS_BINS / (high - low), 0, STATS_BINS - 1)] += step;
    if (!m->ms || value < m->min)
        m->min = value;
    if (!m->ms || value > m->max)
        m->max = value;
    m->ms += step;
    m->sum += (unsigned long long)(unsigned)(value + STATS_OFFSET) * step;
}

/* Widens a column's extremes with those of another. */
static void widen(short *low, short *high, int other_low, int other_high)
{
    if (other_low == NOTHING)
        return;
    if (*low == NOTHING || other_low < *low)
        *low = (short)other_low;
    if (*high == NOTHING || other_high > *high)
        *high = (short)other_high;
}

/* Ends the column being filled; a full trace is folded in two, each column then lasting twice as long. */
static void end_column(StatsMemory *m)
{
    int full = ++m->columns == TRACE_COLUMNS;
    for (unsigned k = 0; k < MEASURE_COUNT; k++) {
        short *low = m->low[k], *high = m->high[k];
        for (unsigned i = 0; full && i < TRACE_COLUMNS / 2; i++) {
            short l = low[2 * i], h = high[2 * i];
            widen(&l, &h, low[2 * i + 1], high[2 * i + 1]);
            low[i] = l;
            high[i] = h;
        }
        unsigned next = full ? TRACE_COLUMNS / 2 : m->columns;
        low[next] = high[next] = NOTHING;
    }
    if (full) {
        m->columns = TRACE_COLUMNS / 2;
        m->span_ms *= 2;
    }
    m->column_ms = 0;
}

/* Sector of 15 degrees of a direction, from the right (0) counterclockwise. */
static int sector(int x, int y)
{
    static const short tangents[] = {268, 577, 1000, 1732, 3732}; /* of 15 to 75 degrees, in thousandths */
    int quarter = 0;
    while (x <= 0 || y < 0) { /* turned back by a quarter until it lies in the first one */
        int turned = y;
        y = -x;
        x = turned;
        quarter++;
    }
    int i = 0;
    while (i < 5 && y * 1000 >= x * tangents[i])
        i++;
    return quarter * 6 + i;
}

static void accelerations(StatsMemory *m, int lat, int lon, DWORD step)
{
    lat = clamp(lat, -999, 999);
    lon = clamp(lon, -999, 999);
    if (!m->have_g) {
        m->have_g = 1;
        m->lat_min = m->lat_max = lat;
        m->lon_min = m->lon_max = lon;
    }
    m->lat_min = lat < m->lat_min ? lat : m->lat_min;
    m->lat_max = lat > m->lat_max ? lat : m->lat_max;
    m->lon_min = lon < m->lon_min ? lon : m->lon_min;
    m->lon_max = lon > m->lon_max ? lon : m->lon_max;
    int distance = drive_distance(lat, lon);
    if (distance >= STILL) /* lateral is positive to the left */
        m->directions[sector(-lat, lon)][clamp(distance / 2, 0, DISTANCES - 1)] += step;
}

void stats_memory_feed(StatsMemory *m, const DriveInput *in, int live, DWORD now)
{
    if (!m->started) {
        m->started = 1;
        m->start = now;
        m->span_ms = TRACE_MS;
        for (unsigned k = 0; k < MEASURE_COUNT; k++)
            m->low[k][0] = m->high[k][0] = NOTHING;
    }
    DWORD step = now - m->last_tick;
    int counts = live && m->ticked && step <= DRIVE_TICK_MAX_MS;
    m->ticked = live;
    m->last_tick = now;
    if (!counts || !step)
        return;
    int moving = in->speed.have && in->speed.value > FUEL_MOVING;
    Reading values[MEASURE_COUNT] = {in->power,    in->torque, in->load,    in->boost, in->fuel_l100,
                                     in->coolant, in->battery, in->charge};
    values[M_MOVING].have = values[M_MOVING].have && moving;
    if (in->tank.have)
        m->tank = in->tank;
    for (int k = 0; k < MEASURE_COUNT; k++) {
        if (!values[k].have)
            continue;
        count(&m->measures[k], k, values[k].value, step);
        int kept = clamp(values[k].value, -32767, 32767);
        widen(&m->low[k][m->columns], &m->high[k][m->columns], kept, kept);
    }
    if (in->speed.have) {
        unsigned speed = (unsigned)clamp(in->speed.value, 0, 25000);
        m->distance += (unsigned long long)speed * step;
        if (moving && in->fuel_lh.have) {
            m->moving_speed += (unsigned long long)speed * step;
            m->moving_flow += (unsigned long long)(unsigned)clamp(in->fuel_lh.value, 0, 10000) * step;
        }
    }
    if (in->lat.have && in->lon.have)
        accelerations(m, in->lat.value, in->lon.value, step);
    m->column_ms += step;
    if (m->column_ms >= m->span_ms)
        end_column(m);
}

/* ---- Picture ---- */

/* Mean over time; the consumption of the drive is its fuel over its distance, not the mean of the readings. */
static int average(const StatsMemory *m, int k)
{
    const MeasureMemory *one = &m->measures[k];
    if (k != M_MOVING || !m->moving_speed)
        return (int)divide(one->sum, one->ms) - STATS_OFFSET;
    unsigned long long flow = m->moving_flow * 10000, speed = m->moving_speed;
    while (speed >> 31) {
        speed >>= 1;
        flow >>= 1;
    }
    return (int)divide(flow, (unsigned)speed);
}

/* Value that half of the time was spent under, placed inside its counter as if time were even there. */
static int median(const MeasureMemory *m, int k)
{
    unsigned half = m->ms / 2, before = 0, i = 0;
    while (i < STATS_BINS - 1 && before + m->bins[i] <= half)
        before += m->bins[i++];
    int part = m->bins[i] ? (int)divide((unsigned long long)(half - before) * 100, m->bins[i]) : 0;
    int width = scales[k].high - scales[k].low;
    return clamp(scales[k].low + ((int)i * 100 + part) * width / (STATS_BINS * 100), m->min, m->max);
}

static void number(NumberView *view, int have, int value, int digits)
{
    drive_text(view->text, have, value, digits);
}

static int in_band(int value, int k)
{
    int low = scales[k].low, high = scales[k].high;
    return (clamp(value, low, high) - low) * BAND_W / (high - low);
}

static void row(StatsView *v, const StatsMemory *memory, int k)
{
    const MeasureMemory *m = &memory->measures[k];
    int have = m->ms != 0, digits = scales[k].digits;
    int mean = have ? average(memory, k) : 0, middle = have ? median(m, k) : 0;
    v->rows[k].have = (short)have;
    number(&v->rows[k].min_text, have, m->min, digits);
    number(&v->rows[k].average_text, have, mean, digits);
    number(&v->rows[k].median_text, have, middle, digits);
    number(&v->rows[k].max_text, have, m->max, digits);
    if (!have)
        return;
    v->rows[k].average = (short)in_band(mean, k);
    v->rows[k].median = (short)in_band(middle, k);
    unsigned cells[STATS_CELLS] = {0}, most = 1;
    for (unsigned i = 0; i < STATS_BINS; i++)
        cells[i / (STATS_BINS / STATS_CELLS)] += m->bins[i];
    for (unsigned i = 0; i < STATS_CELLS; i++)
        most = cells[i] > most ? cells[i] : most;
    for (int i = 0; i < STATS_CELLS; i++) {
        if (!cells[i])
            continue;
        /* The square root keeps the rarely visited cells in sight. */
        int share = integer_root(divide((unsigned long long)cells[i] * 1000000, most));
        int level = 1 + share * (LEVELS - 1) / 1000;
        int below = scales[k].low * STATS_CELLS + (i + 1) * (scales[k].high - scales[k].low) <= 0; /* the whole cell */
        v->rows[k].cells[i] = (short)(below ? -level : level);
    }
}

static void trace(StatsView *v, const StatsMemory *m, int k)
{
    int low = scales[k].low, high = scales[k].high, base = low > 0 ? low : 0;
    v->trace.measure = (short)k;
    v->trace.zero = (short)((base - low) * TRACE_H / (high - low));
    for (unsigned x = 0; x < TRACE_COLUMNS && m->columns; x++) { /* the trip so far takes the whole width */
        unsigned i = x * m->columns / TRACE_COLUMNS;
        if (m->low[k][i] == NOTHING)
            continue;
        v->trace.up[x] = (short)((clamp(m->high[k][i], base, high) - base) * TRACE_H / (high - low));
        v->trace.down[x] = (short)((base - clamp(m->low[k][i], low, base)) * TRACE_H / (high - low));
    }
}

static void shape(StatsView *v, const StatsMemory *m)
{
    int reach[SECTORS];
    for (unsigned s = 0; s < SECTORS; s++) {
        unsigned total = 0, before = 0, i = 0;
        for (unsigned d = 0; d < DISTANCES; d++)
            total += m->directions[s][d];
        unsigned most = total - total / 20;
        while (i < DISTANCES && before < most)
            before += m->directions[s][i++];
        reach[s] = total < 1500 ? 0 : (int)i * 2; /* hundredths of g; a direction seldom taken is left out */
    }
    for (unsigned s = 0; s < SECTORS; s++) { /* smoothed over the neighbours; 52 pixels for 1 g */
        int sum = reach[(s + SECTORS - 1) % SECTORS] + 2 * reach[s] + reach[(s + 1) % SECTORS];
        v->shape.radius[s] = (short)(sum * 52 / 400);
    }
    number(&v->shape.left, m->have_g, m->lat_max > 0 ? m->lat_max : 0, 2);
    number(&v->shape.right, m->have_g, m->lat_min < 0 ? -m->lat_min : 0, 2);
    number(&v->shape.ahead, m->have_g, m->lon_max > 0 ? m->lon_max : 0, 2);
    number(&v->shape.behind, m->have_g, m->lon_min < 0 ? -m->lon_min : 0, 2);
}

void stats_view(StatsView *v, const StatsMemory *m, int measure, int state, DWORD now, int hour, int minute)
{
    *v = (StatsView){0};
    unsigned minutes = m->started ? (unsigned)(now - m->start) / 60000 : 0;
    drive_duration(v->header.duration, minutes);
    WCHAR *out = v->header.distance;
    drive_text(out, 1, (int)divide(m->distance, 3600000), 1);
    while (*out)
        out++;
    for (LPCWSTR unit = L" km"; (*out++ = *unit++);)
        ;
    number(&v->header.tank, m->tank.have, m->tank.value, 0);
    if (m->tank.have)
        v->header.tank_width = (short)(clamp(m->tank.value, 0, TANK_FULL) * TANK_W / TANK_FULL);
    v->header.state = (short)state;
    v->clock.hour = (short)hour;
    v->clock.minute = (short)minute;
    trace(v, m, measure);
    shape(v, m);
    for (int k = 0; k < MEASURE_COUNT; k++)
        row(v, m, k);
}

unsigned stats_view_changes(const StatsView *a, const StatsView *b)
{
    unsigned zones = 0;
    if (view_differ(&a->header, &b->header, sizeof a->header))
        zones |= 1u << SZ_HEADER;
    if (view_differ(&a->clock, &b->clock, sizeof a->clock))
        zones |= 1u << SZ_CLOCK;
    if (view_differ(&a->trace, &b->trace, sizeof a->trace))
        zones |= 1u << SZ_TRACE;
    if (view_differ(&a->shape, &b->shape, sizeof a->shape))
        zones |= 1u << SZ_SHAPE;
    for (unsigned k = 0; k < MEASURE_COUNT; k++)
        if (view_differ(&a->rows[k], &b->rows[k], sizeof a->rows[k]))
            zones |= 1u << (SZ_ROWS + k);
    return zones;
}
