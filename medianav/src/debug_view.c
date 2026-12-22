#include "debug_view.h"

void debug_memory_read(DebugMemory *m, int good, unsigned long seq)
{
    if (!good) {
        m->bad_reads++;
        return;
    }
    m->reads++;
    if (seq != m->seq) /* records written between two reads count too; a lower number is a board that restarted */
        m->records += m->seq && seq > m->seq ? (unsigned)(seq - m->seq) : 1;
    m->seq = seq;
}

void debug_memory_read_time(DebugMemory *m, unsigned ms)
{
    m->reads_timed = 1;
    if (ms > m->read_worst)
        m->read_worst = ms;
}

void debug_memory_draw(DebugMemory *m, unsigned ms, unsigned own, int fresh, Reading frame_age, unsigned wait)
{
    m->draws++;
    m->last_draws[m->draw_count++ % DRAW_BARS] = (unsigned short)(ms < 9999 ? ms : 9999);
    m->draw_sum += ms;
    m->draw_last = ms;
    if (ms > m->draw_worst)
        m->draw_worst = ms;
    m->slow += ms > SLOW_MS;
    m->held += ms > SLOW_MS && own * 2 < ms;
    if (!fresh || !frame_age.have)
        return;
    unsigned box = (unsigned)frame_age.value / 100, age = box + wait + ms;
    m->ages++;
    m->box_sum += box;
    m->wait_sum += wait;
    m->draw_age_sum += ms;
    if (age > m->age_worst)
        m->age_worst = age;
}

void debug_memory_load(DebugMemory *m, unsigned ms)
{
    m->loads++;
    m->load_last = ms;
    if (ms > m->load_worst)
        m->load_worst = ms;
}

static unsigned per_second(unsigned count, unsigned elapsed)
{
    return (count * 1000 + elapsed / 2) / elapsed;
}

void debug_memory_second(DebugMemory *m, const DebugInput *in, int live, int drive_open, unsigned elapsed)
{
    if (!elapsed)
        return;
    m->have_rates = 1;
    m->read_rate = per_second(m->reads, elapsed);
    m->record_rate = per_second(m->records, elapsed);
    if (drive_open && m->drive_was_open) /* open for the whole second */
        m->draw_rates[m->drive_seconds++ % RATE_SECONDS] = (unsigned short)per_second(m->draws, elapsed);
    m->drive_was_open = drive_open;
    m->reads = m->records = m->draws = 0;
    if (!live || !in->cores[0].have || !in->cores[1].have)
        return;
    for (unsigned c = 0; c < CORES; c++) {
        int load = in->cores[c].value / 100;
        m->cores[c][m->seconds % CORE_BARS] = (unsigned short)(load < 0 ? 0 : load > 100 ? 100 : load);
    }
    m->seconds++;
}

/* ---- Picture ---- */

static void number(NumberView *view, int have, unsigned value)
{
    drive_text(view->text, have, (int)value * 100, 0);
}

static void rounded(NumberView *view, Reading r)
{
    drive_text(view->text, r.have, r.value, 0);
}

static void copy(WCHAR out[12], const char *text)
{
    unsigned n = 0;
    for (; text && text[n] && n < 11; n++)
        out[n] = (WCHAR)text[n];
    out[n] = 0;
}

/* The last values of a ring, the newest at the end. */
static void bars(short *out, unsigned size, const unsigned short *ring, unsigned count)
{
    for (unsigned i = 0; i < size; i++)
        out[i] = count + i < size ? NOTHING : (short)ring[(count + i - size) % size];
}

static unsigned draw_rate(const DebugMemory *m)
{
    unsigned count = m->drive_seconds < RATE_SECONDS ? m->drive_seconds : RATE_SECONDS, sum = 0;
    for (unsigned i = 0; i < count; i++)
        sum += m->draw_rates[i];
    return count ? (sum + count / 2) / count : 0;
}

static void route(DebugView *v, const DebugMemory *m, const DebugInput *in, int live)
{
    int frames = live && in->frames.have;
    drive_text(v->route.rates[STOP_CAR].text, frames, in->frames.value, 0);
    number(&v->route.rates[STOP_BOX], m->have_rates, m->record_rate);
    number(&v->route.rates[STOP_KEY], m->have_rates, m->read_rate);
    number(&v->route.rates[STOP_SCREEN], m->drive_seconds != 0, draw_rate(m));
    v->route.stopped = -1;
    if (m->have_rates)
        v->route.stopped = !m->read_rate ? STOP_KEY : !m->record_rate ? STOP_BOX : -1;
    if (v->route.stopped < 0 && frames && !in->frames.value)
        v->route.stopped = STOP_CAR;
}

static void age(DebugView *v, const DebugMemory *m)
{
    unsigned n = m->ages ? m->ages : 1;
    unsigned waits = m->wait_sum / 2; /* a record is written at any time between two reads: half of it on average */
    unsigned mean = (m->box_sum + waits + m->draw_age_sum) / n;
    v->age.have = m->ages != 0;
    v->age.watch = mean > AGE_WATCH_MS;
    v->age.box = (short)(m->box_sum / n);
    v->age.wait = (short)(waits / n);
    v->age.draw = (short)(m->draw_age_sum / n);
    number(&v->age.mean, v->age.have, mean);
    number(&v->age.worst, v->age.have, m->age_worst);
}

void debug_view(DebugView *v, const DebugMemory *m, const DebugInput *in, int state, int hour, int minute)
{
    int live = state == S_LIVE;
    *v = (DebugView){0};
    copy(v->header.firmware, in->firmware);
    copy(v->header.table, in->table);
    v->header.state = (short)state;
    v->clock.hour = (short)hour;
    v->clock.minute = (short)minute;
    route(v, m, in, live);
    age(v, m);
    number(&v->draws.last, m->draw_count != 0, m->draw_last);
    number(&v->draws.average, m->draw_count != 0, m->draw_count ? m->draw_sum / m->draw_count : 0);
    bars(v->draws.bars, DRAW_BARS, m->last_draws, m->draw_count);
    number(&v->figures.slow, 1, m->slow);
    number(&v->figures.worst, m->draw_count != 0, m->draw_worst);
    number(&v->figures.held, 1, m->held);
    number(&v->figures.read_worst, m->reads_timed, m->read_worst);
    number(&v->figures.load_worst, m->loads != 0, m->load_worst);
    for (unsigned c = 0; c < CORES; c++) {
        Reading now = in->cores[c];
        now.have = now.have && live;
        rounded(&v->cores[c].now, now);
        v->cores[c].live = (short)live;
        bars(v->cores[c].bars, CORE_BARS, m->cores[c], m->seconds);
    }
    Reading frame = in->frame_age;
    frame.have = frame.have && live;
    rounded(&v->board.frame, frame);
    rounded(&v->board.ram, in->ram);
    number(&v->board.bad_reads, 1, m->bad_reads);
    if (in->uptime.have)
        drive_duration(v->board.uptime, (unsigned)in->uptime.value / 100);
    else
        copy(v->board.uptime, "--");
}

unsigned debug_view_changes(const DebugView *a, const DebugView *b)
{
    unsigned zones = 0;
#define COMPARE(zone, member)                                                                                          \
    if (view_differ(&a->member, &b->member, sizeof a->member))                                                         \
        zones |= 1u << (zone);
    COMPARE(DZ_HEADER, header)
    COMPARE(DZ_CLOCK, clock)
    COMPARE(DZ_ROUTE, route)
    COMPARE(DZ_AGE, age)
    COMPARE(DZ_DRAWS, draws)
    COMPARE(DZ_FIGURES, figures)
    COMPARE(DZ_CORES, cores[0])
    COMPARE(DZ_CORES + 1, cores[1])
    COMPARE(DZ_BOARD, board)
#undef COMPARE
    return zones;
}
