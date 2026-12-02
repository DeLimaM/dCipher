#include "probe.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

static const uint32_t bucket_limits[PROBE_BUCKETS - 1] = {150, 250, 500, 1000};

void probe_start(probe_stats *p, uint32_t session)
{
    memset(p, 0, sizeof *p);
    p->version = PROBE_VERSION;
    p->session = session;
}

static void touch(probe_stats *p, uint32_t now_ms)
{
    if (now_ms > p->uptime_ms)
        p->uptime_ms = now_ms;
}

void probe_read(probe_stats *p, uint32_t now_ms, uint32_t seq)
{
    touch(p, now_ms);
    if (p->reads++ == 0) {
        p->first_read_ms = p->last_read_ms = now_ms;
        p->seq_first = p->seq_last = seq;
        p->saved_since_read = 0;
        return;
    }
    uint32_t interval = now_ms - p->last_read_ms;
    unsigned bucket = 0;
    while (bucket < PROBE_BUCKETS - 1 && interval > bucket_limits[bucket])
        bucket++;
    p->buckets[bucket]++;
    if (interval > p->interval_max_ms) {
        p->interval_max_ms = interval;
        p->interval_max_at_ms = now_ms;
    }
    if (interval <= PROBE_LIMIT_MS) {
        p->run_ms += interval;
    } else if (p->saved_since_read) {
        p->late_saving++;
        p->run_ms += interval;
    } else {
        p->late++;
        p->run_ms = 0;
    }
    if (p->run_ms > p->run_max_ms)
        p->run_max_ms = p->run_ms;
    if (seq == p->seq_last)
        p->repeated++;
    else if (seq > p->seq_last + 1)
        p->skipped += seq - p->seq_last - 1;
    p->last_read_ms = now_ms;
    p->seq_last = seq;
    p->saved_since_read = 0;
}

void probe_usb(probe_stats *p, int event, uint32_t now_ms)
{
    touch(p, now_ms);
    switch (event) {
    case PROBE_MOUNT:
        if (p->mounts++ == 0)
            p->first_mount_ms = now_ms;
        break;
    case PROBE_UNMOUNT:
        p->unmounts++;
        break;
    case PROBE_SUSPEND:
        p->suspends++;
        p->last_suspend_ms = now_ms;
        break;
    case PROBE_RESUME:
        p->resumes++;
        p->last_resume_ms = now_ms;
        break;
    default:
        break;
    }
}

void probe_saved(probe_stats *p, uint32_t start_ms, uint32_t end_ms)
{
    touch(p, end_ms);
    p->saves++;
    if (end_ms - start_ms > p->save_max_ms)
        p->save_max_ms = end_ms - start_ms;
    p->saved_since_read = 1;
}

static int starts_with(const uint8_t *text, uint32_t length, const char *prefix)
{
    uint32_t n = (uint32_t)strlen(prefix);
    return length >= n && memcmp(text, prefix, n) == 0;
}

/* One line of the log, without its line end: "<tick> <text>". */
static void log_line(probe_stats *p, const uint8_t *line, uint32_t length)
{
    p->log_lines++;
    uint32_t at = 0;
    while (at < length && line[at] != ' ')
        at++;
    if (at < length)
        at++;
    const uint8_t *text = line + at;
    uint32_t n = length - at;
    if (starts_with(text, n, "seq ")) {
        p->log_seq_lines++;
        uint32_t seq = 0;
        for (uint32_t i = 4; i < n && text[i] >= '0' && text[i] <= '9'; i++)
            seq = seq * 10 + (uint32_t)(text[i] - '0');
        p->log_last_seq = seq;
    } else if (starts_with(text, n, "read:")) {
        p->log_read_failures++;
    } else if (starts_with(text, n, "state ")) {
        p->log_states++;
    } else if (n == 5 && starts_with(text, n, "start")) {
        p->log_starts++;
    }
}

void probe_log(probe_stats *p, const uint8_t *log, uint32_t size)
{
    p->log_bytes = size;
    p->log_lines = p->log_seq_lines = p->log_read_failures = p->log_states = p->log_starts = p->log_last_seq = 0;
    uint32_t begin = 0;
    for (uint32_t i = 0; i <= size; i++) {
        if (i < size && log[i] != '\n')
            continue;
        uint32_t end = i;
        if (end > begin && log[end - 1] == '\r')
            end--;
        if (end > begin)
            log_line(p, log + begin, end - begin);
        begin = i + 1;
    }
    /* The tail, printable only: carriage returns dropped, anything else outside ASCII text shown as '?'. */
    uint32_t from = size, kept = 0;
    while (from > 0 && kept < PROBE_TAIL - 1) {
        from--;
        if (log[from] != '\r')
            kept++;
    }
    uint32_t n = 0;
    for (uint32_t i = from; i < size && n < PROBE_TAIL - 1; i++) {
        uint8_t c = log[i];
        if (c == '\r')
            continue;
        p->log_tail[n++] = (char)(c == '\n' || (c >= 0x20 && c < 0x7F) ? c : '?');
    }
    p->log_tail[n] = 0;
    p->log_tail_len = n;
}

void probe_set_link(probe_stats *p, const probe_link *link)
{
    p->link = *link;
}

void probe_set_values(probe_stats *p, const probe_values *values)
{
    p->values = *values;
}

int probe_met(const probe_stats *p)
{
    return p->run_max_ms >= PROBE_RUN_MS && p->log_read_failures == 0;
}

typedef struct {
    char *out;
    uint32_t size, used;
} writer;

static void put(writer *w, const char *format, ...)
{
    if (w->used >= w->size)
        return;
    va_list args;
    va_start(args, format);
    int n = vsnprintf(w->out + w->used, w->size - w->used, format, args);
    va_end(args);
    if (n < 0)
        return;
    w->used += (uint32_t)n < w->size - w->used ? (uint32_t)n : w->size - w->used;
}

/* Milliseconds as seconds with one decimal. */
#define SEC(ms) (unsigned)((ms) / 1000), (unsigned)((ms) % 1000 / 100)

static void link_lines(writer *w, const probe_link *l)
{
    put(w, "link: key %02x:%02x:%02x:%02x:%02x:%02x, channel %u%s, searches %u, sweeps %u, channel errors %u\n",
        l->mac[0], l->mac[1], l->mac[2], l->mac[3], l->mac[4], l->mac[5], (unsigned)l->channel,
        l->locked ? " locked" : " searching", (unsigned)l->searches, (unsigned)l->sweeps, (unsigned)l->channel_errors);
    if (l->packets == 0) {
        put(w, "link: nothing received (bad %u)\n", (unsigned)l->bad);
        return;
    }
    put(w, "link: %u packets (%u probes), %u frames, last at %u.%u s, longest gap %u ms; lost %u packets, %u frames "
           "(plus %u during a save); WiCAN restarts %u, stale %u, bad %u, queue full %u\n",
        (unsigned)l->packets, (unsigned)l->probes, (unsigned)l->frames, SEC(l->last_packet_ms),
        (unsigned)l->gap_max_ms, (unsigned)l->lost_packets, (unsigned)l->lost_frames,
        (unsigned)l->lost_frames_saving, (unsigned)l->restarts, (unsigned)l->stale, (unsigned)l->bad,
        (unsigned)l->queue_full);
}

static void values_lines(writer *w, const probe_values *v)
{
    if (v->source == PROBE_VALUES_DEMO)
        put(w, "values: the demo drive (built with KEY_DEMO=1)\n");
    else if (v->source == PROBE_VALUES_BUS)
        put(w, "values: decoded from the bus, %u frames, %u records written, WiCAN restarts %u, formula errors %u\n",
            (unsigned)v->frames, (unsigned)v->records, (unsigned)v->resets, (unsigned)v->formula_errors);
    else
        put(w, "values: none (no decoding table, or no memory for it)\n");
    if (v->test_frames == 0 && v->formats == 0) {
        put(w, "self-test: not run\n");
        return;
    }
    put(w, "self-test: %u frames decoded in %u ms (%u us a frame); number formatting %u cases, %u wrong; number "
           "reading %u cases, %u wrong; link task stack never used %u bytes\n",
        (unsigned)v->test_frames, (unsigned)(v->test_us / 1000),
        (unsigned)(v->test_frames ? v->test_us / v->test_frames : 0), (unsigned)v->formats, (unsigned)v->formats_bad,
        (unsigned)v->numbers, (unsigned)v->numbers_bad, (unsigned)v->stack_free);
}

static void session(writer *w, const probe_stats *p, int current)
{
    if (p->version != PROBE_VERSION) {
        put(w, "\n-- stored session of another format (version %u) --\n", (unsigned)p->version);
        return;
    }
    put(w, "\n-- session %u%s --\n", (unsigned)p->session, current ? " (this power on)" : "");
    put(w, "P3 %s: longest run %u.%u s (needs %u s), dashboard read failures %u\n",
        probe_met(p) ? "MET" : "not met", SEC(p->run_max_ms), (unsigned)(PROBE_RUN_MS / 1000),
        (unsigned)p->log_read_failures);
    put(w, "powered %u.%u s%s; saves %u, longest %u ms\n", SEC(p->uptime_ms), current ? " so far" : " (last save)",
        (unsigned)p->saves, (unsigned)p->save_max_ms);
    put(w, "usb: mounts %u (first at %u.%u s), unmounts %u, suspends %u (last at %u.%u s), resumes %u (last at %u.%u "
           "s)\n",
        (unsigned)p->mounts, SEC(p->first_mount_ms), (unsigned)p->unmounts, (unsigned)p->suspends,
        SEC(p->last_suspend_ms), (unsigned)p->resumes, SEC(p->last_resume_ms));
    if (p->reads == 0) {
        put(w, "record: never read\n");
    } else {
        put(w, "record: %u reads from %u.%u s to %u.%u s, seq %u to %u, skipped %u, read twice %u\n",
            (unsigned)p->reads, SEC(p->first_read_ms), SEC(p->last_read_ms), (unsigned)p->seq_first,
            (unsigned)p->seq_last, (unsigned)p->skipped, (unsigned)p->repeated);
        put(w, "intervals: <=150 ms %u, <=250 %u, <=500 %u, <=1000 %u, longer %u\n", (unsigned)p->buckets[0],
            (unsigned)p->buckets[1], (unsigned)p->buckets[2], (unsigned)p->buckets[3], (unsigned)p->buckets[4]);
        put(w, "longest interval %u ms at %u.%u s; over %u ms: %u (plus %u during a save)\n",
            (unsigned)p->interval_max_ms, SEC(p->interval_max_at_ms), (unsigned)PROBE_LIMIT_MS, (unsigned)p->late,
            (unsigned)p->late_saving);
        put(w, "current run %u.%u s\n", SEC(p->run_ms));
    }
    link_lines(w, &p->link);
    values_lines(w, &p->values);
    if (p->log_bytes == 0) {
        put(w, "dashboard log: none\n");
        return;
    }
    put(w, "dashboard log: %u bytes, %u lines, starts %u, seq lines %u (last seq %u), state changes %u, read failures "
           "%u\n",
        (unsigned)p->log_bytes, (unsigned)p->log_lines, (unsigned)p->log_starts, (unsigned)p->log_seq_lines,
        (unsigned)p->log_last_seq, (unsigned)p->log_states, (unsigned)p->log_read_failures);
    put(w, "log tail:\n%s%s", p->log_tail, p->log_tail_len && p->log_tail[p->log_tail_len - 1] != '\n' ? "\n" : "");
}

void probe_report(const probe_stats *current, const probe_stats *stored, unsigned count, uint8_t *out, uint32_t size)
{
    if (size == 0)
        return;
    writer w = {(char *)out, size, 0};
    put(&w, "dCipher MediaNav key: what the board saw (times since its power on)\n");
    put(&w, "P3: %u s of reads with no interval over %u ms, no read failure in the dashboard's log\n",
        (unsigned)(PROBE_RUN_MS / 1000), (unsigned)PROBE_LIMIT_MS);
    session(&w, current, 1);
    for (unsigned i = 0; i < count; i++)
        session(&w, &stored[i], 0);
    if (w.used > size - 1)
        w.used = size - 1;
    memset(out + w.used, ' ', size - 1 - w.used);
    out[size - 1] = '\n';
}
