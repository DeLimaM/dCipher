/* Host tests of the internal RAM report (boot and connection minimums, refused allocations). */
#include "tripheap.h"

#include <stdio.h>
#include <string.h>

static int failures;
static int checks;

#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        checks++;                                                                                                      \
        if (!(cond)) {                                                                                                 \
            failures++;                                                                                                \
            fprintf(stderr, "%s:%d: failed: %s\n", __FILE__, __LINE__, #cond);                                         \
        }                                                                                                              \
    } while (0)

static char out[256];

static const char *report(const th_t *h, const th_sample_t *s)
{
    return th_json(out, sizeof(out), h, s) > 0 ? out : "";
}

static void test_outside_link(void)
{
    th_t h;
    th_init(&h);
    th_sample_t s = {.free = 90000, .reported_min = 47000, .largest = 30000};
    /* No window: ESP-IDF gives the boot minimum, no connection figure yet. */
    CHECK(strcmp(report(&h, &s),
                 ",\"heap\":{\"internal_free\":90000,\"internal_min\":47000,\"largest\":30000,\"refused\":0}") == 0);
    th_link_end(&h, 1234); /* no connection open: ignored */
    CHECK(!h.has_last && strstr(report(&h, &s), "last_link_min") == NULL);
}

static void test_link_windows(void)
{
    th_t h;
    th_init(&h);
    th_link_start(&h, 47000);
    /* Window still above the boot minimum: the boot figure stays. */
    th_sample_t s = {.free = 80000, .reported_min = 52000, .largest = 20000};
    CHECK(strstr(report(&h, &s), "\"internal_min\":47000,\"largest\":20000,\"link_min\":52000,\"refused\":0}") != NULL);
    /* Window below it: the window's lowest point is also the boot one. */
    s.reported_min = 1380;
    CHECK(strstr(report(&h, &s), "\"internal_min\":1380,\"largest\":20000,\"link_min\":1380,\"refused\":0}") != NULL);
    th_link_end(&h, 1200);
    CHECK(!h.in_link);
    /* Between connections: ESP-IDF has folded the window back, the last connection is reported whole. */
    s.reported_min = 1200;
    CHECK(strstr(report(&h, &s), "\"internal_min\":1200,\"largest\":20000,\"last_link_min\":1200,\"refused\":0}") != NULL);
    /* Next connection: its own minimum, the previous one kept. */
    th_link_start(&h, 1200);
    s.reported_min = 30000;
    CHECK(strstr(report(&h, &s), "\"internal_min\":1200,\"largest\":20000,\"link_min\":30000,\"last_link_min\":1200,") !=
          NULL);
}

static void test_refused(void)
{
    th_t h;
    th_init(&h);
    th_sample_t s = {.free = 1000, .reported_min = 400, .largest = 300, .refused = 3, .refused_size = 1600,
                     .refused_caps = 0x80C, .refused_in = "heap_caps_malloc"};
    CHECK(strstr(report(&h, &s),
                 "\"refused\":3,\"refused_size\":1600,\"refused_caps\":2060,\"refused_in\":\"heap_caps_malloc\"}") !=
          NULL);
    /* Count without the details (read between the two stores of the callback): the count alone. */
    s.refused_in = NULL;
    CHECK(strstr(report(&h, &s), "\"refused\":3}") != NULL);
}

static void test_too_small(void)
{
    th_t h;
    th_init(&h);
    th_sample_t s = {.free = 1, .reported_min = 1, .largest = 1};
    char small[16] = "x";
    CHECK(th_json(small, sizeof(small), &h, &s) == 0 && small[0] == '\0');
    CHECK(th_json(small, 0, &h, &s) == 0);
}

int main(void)
{
    test_outside_link();
    test_link_windows();
    test_refused();
    test_too_small();
    printf("%d checks, %d failure(s)\n", checks, failures);
    return failures != 0;
}
