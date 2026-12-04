/* Internal RAM report: see tripheap.h. */
#include "tripheap.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

void th_init(th_t *h)
{
    memset(h, 0, sizeof(*h));
}

void th_link_start(th_t *h, uint32_t boot_min)
{
    h->in_link = true;
    h->boot_min_before = boot_min;
}

void th_link_end(th_t *h, uint32_t link_min)
{
    if (!h->in_link) {
        return;
    }
    h->in_link = false;
    h->has_last = true;
    h->last_link_min = link_min;
}

size_t th_json(char *out, size_t size, const th_t *h, const th_sample_t *s)
{
    uint32_t boot_min = s->reported_min;
    char link[32] = "", last[40] = "", refused[112] = "";
    if (h->in_link) {
        boot_min = h->boot_min_before < s->reported_min ? h->boot_min_before : s->reported_min;
        snprintf(link, sizeof(link), ",\"link_min\":%" PRIu32, s->reported_min);
    }
    if (h->has_last) {
        snprintf(last, sizeof(last), ",\"last_link_min\":%" PRIu32, h->last_link_min);
    }
    if (s->refused > 0 && s->refused_in != NULL) {
        snprintf(refused, sizeof(refused), ",\"refused_size\":%" PRIu32 ",\"refused_caps\":%" PRIu32
                 ",\"refused_in\":\"%.40s\"", s->refused_size, s->refused_caps, s->refused_in);
    }
    int n = snprintf(out, size,
                     ",\"heap\":{\"internal_free\":%" PRIu32 ",\"internal_min\":%" PRIu32 ",\"largest\":%" PRIu32
                     "%s%s,\"refused\":%" PRIu32 "%s}",
                     s->free, boot_min, s->largest, link, last, s->refused, refused);
    if (n < 0 || (size_t)n >= size) {
        if (size > 0) {
            out[0] = '\0';
        }
        return 0;
    }
    return (size_t)n;
}
