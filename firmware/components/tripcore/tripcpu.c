/* CPU load report: see tripcpu.h. */
#include "tripcpu.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

void tcpu_init(tcpu_t *c)
{
    memset(c, 0, sizeof(*c));
}

static uint16_t permille(uint64_t part, uint64_t whole)
{
    return (uint16_t)(whole == 0 ? 0 : (part * 1000u + whole / 2u) / whole);
}

void tcpu_sample(tcpu_t *c, tcpu_phase_t phase, const tcpu_reading_t r[TCPU_CORES], uint32_t frames)
{
    tcpu_phase_stats_t *p = phase == TCPU_CAPTURE ? &c->capture : phase == TCPU_LINK ? &c->link : NULL;
    if (c->primed && p != NULL) {
        uint64_t span0 = 0;
        for (int i = 0; i < TCPU_CORES; i++) {
            uint64_t span = r[i].t_us > c->t_us[i] ? r[i].t_us - c->t_us[i] : 0;
            if (span == 0) {
                continue;
            }
            uint64_t idle = r[i].idle_us > c->idle_us[i] ? r[i].idle_us - c->idle_us[i] : 0;
            uint64_t busy = idle < span ? span - idle : 0;
            p->span_us[i] += span;
            p->busy_us[i] += busy;
            uint16_t pm = permille(busy, span);
            if (pm > p->peak_permille[i]) {
                p->peak_permille[i] = pm;
            }
            p->over_500[i] += pm > 500;
            p->over_800[i] += pm > 800;
            if (i == 0) {
                span0 = span;
            }
        }
        if (span0 > 0) {
            uint32_t got = frames - c->frames; /* the counter wraps */
            p->seconds++;
            p->frames += got;
            uint32_t rate = (uint32_t)(((uint64_t)got * 1000000u + span0 / 2u) / span0);
            if (rate > p->peak_frames_per_s) {
                p->peak_frames_per_s = rate;
            }
        }
    }
    for (int i = 0; i < TCPU_CORES; i++) {
        c->t_us[i] = r[i].t_us;
        c->idle_us[i] = r[i].idle_us;
    }
    c->frames = frames;
    c->primed = true;
}

bool tcpu_percent(const tcpu_reading_t *before, const tcpu_reading_t *now, uint8_t *percent)
{
    if (now->t_us <= before->t_us) {
        return false;
    }
    uint64_t span = now->t_us - before->t_us;
    uint64_t idle = now->idle_us > before->idle_us ? now->idle_us - before->idle_us : 0;
    uint64_t busy = idle < span ? span - idle : 0;
    *percent = (uint8_t)((busy * 100u + span / 2u) / span);
    return true;
}

/* `"name":{…}` of one phase into `out` (256 bytes are enough), with a leading comma unless `first`; empty if nothing
 * was counted. True if something was written. */
static bool phase_json(char out[256], const char *name, const tcpu_phase_stats_t *p, bool first)
{
    out[0] = '\0';
    if (p->seconds == 0) {
        return false;
    }
    uint64_t span = p->span_us[0];
    uint32_t rate = span == 0 ? 0 : (uint32_t)((p->frames * 1000000u + span / 2u) / span);
    snprintf(out, 256,
             "%s\"%s\":{\"seconds\":%" PRIu32 ",\"load_permille\":[%u,%u],\"peak_permille\":[%u,%u]"
             ",\"over_500\":[%" PRIu32 ",%" PRIu32 "],\"over_800\":[%" PRIu32 ",%" PRIu32 "]"
             ",\"frames_per_s\":%" PRIu32 ",\"peak_frames_per_s\":%" PRIu32 "}",
             first ? "" : ",", name, p->seconds, (unsigned)permille(p->busy_us[0], p->span_us[0]),
             (unsigned)permille(p->busy_us[1], p->span_us[1]), (unsigned)p->peak_permille[0],
             (unsigned)p->peak_permille[1], p->over_500[0], p->over_500[1], p->over_800[0], p->over_800[1], rate,
             p->peak_frames_per_s);
    return true;
}

size_t tcpu_json(char *out, size_t size, const tcpu_t *c)
{
    char capture[256], link[256];
    bool any = phase_json(capture, "capture", &c->capture, true);
    phase_json(link, "link", &c->link, !any);
    int n = snprintf(out, size, ",\"cpu\":{%s%s}", capture, link);
    if (n < 0 || (size_t)n >= size) {
        if (size > 0) {
            out[0] = '\0';
        }
        return 0;
    }
    return (size_t)n;
}
