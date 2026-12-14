/* Host tests of the wake-up log (records kept in RTC memory until the NAS stores them). */
#include "tripwake.h"

#include <stdio.h>
#include <string.h>

#include "tripsleep.h"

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

static char out[8192];

static void open_boot(tw_log_t *l, uint32_t boot, const char *reset)
{
    tw_record_t r = {.boot = boot};
    snprintf(r.reset, sizeof(r.reset), "%s", reset);
    tw_open(l, &r);
}

/* Number of records in a tw_json output. */
static int records(const char *json)
{
    int n = 0;
    for (const char *p = json; (p = strstr(p, "\"seq\":")) != NULL; p++) {
        n++;
    }
    return n;
}

static void test_cold_boot_starts_a_log(void)
{
    tw_log_t l;
    memset(&l, 0xA5, sizeof(l)); /* RTC memory after a power cut: anything */
    CHECK(tw_current(&l) == NULL);
    CHECK(tw_json(&l, out, sizeof(out)) == 0 && out[0] == '\0');
    tw_ack(&l, 5); /* ignored */
    tw_record_t r = {.boot = 42, .woke = 3, .naps = 10794, .enter_mv = 12500, .wake_mv = 12400, .min_mv = 12300,
                     .held = 1};
    memset(r.reset, 'x', sizeof(r.reset)); /* not terminated: cut */
    tw_open(&l, &r);
    tw_record_t *c = tw_current(&l);
    CHECK(c != NULL && c->seq == 1 && c->boot == 42 && l.dropped == 0 && l.acked == 0);
    CHECK(strlen(c->reset) == TW_NAME_SIZE - 1);
    c->slept = TS_WHY_DONE;
    c->awake_ms = 12300;
    c->captures = 2;
    tw_note_net(c, TW_NET_OK);
    size_t n = tw_json(&l, out, sizeof(out));
    CHECK(n == strlen(out));
    CHECK(strcmp(out, ",\"wakes\":[{\"seq\":1,\"boot\":42,\"reset\":\"xxxxxxxxxxxxxxx\",\"woke\":\"scheduled\","
                      "\"naps\":10794,\"enter_mv\":12500,\"wake_mv\":12400,\"min_mv\":12300,\"held\":true,"
                      "\"awake_ms\":12300,\"captures\":2,\"net\":\"ok\",\"passes\":1,\"slept\":\"scheduled_done\"}],"
                      "\"wakes_dropped\":0") == 0);
}

static void test_names_out_of_range(void)
{
    tw_log_t l = {0};
    tw_record_t r = {.boot = 1, .woke = 9, .net = TW_NET_COUNT, .slept = TS_WHY_COUNT};
    tw_open(&l, &r);
    tw_json(&l, out, sizeof(out));
    CHECK(strstr(out, "\"woke\":\"?\"") != NULL && strstr(out, "\"net\":\"?\"") != NULL &&
          strstr(out, "\"slept\":\"?\"") != NULL && strstr(out, "\"held\":false") != NULL);
    tw_record_t *c = tw_current(&l);
    static const char *const nets[] = {"none", "not_configured", "no_network", "scan_failed", "wifi_failed",
                                       "tunnel_failed", "nas_failed", "upload_failed", "ok"};
    static const char *const slept[] = {"awake", "bus_silent", "scheduled_done", "battery_guard", "forced"};
    for (int i = 0; i < TW_NET_COUNT; i++) {
        c->net = (uint8_t)i;
        c->slept = (uint8_t)(i % TS_WHY_COUNT);
        c->woke = (uint8_t)(i % 4);
        tw_json(&l, out, sizeof(out));
        char want[64];
        snprintf(want, sizeof(want), "\"net\":\"%s\"", nets[i]);
        CHECK(strstr(out, want) != NULL);
        snprintf(want, sizeof(want), "\"slept\":\"%s\"", slept[i % TS_WHY_COUNT]);
        CHECK(strstr(out, want) != NULL);
    }
    c->woke = 0;
    tw_json(&l, out, sizeof(out));
    CHECK(strstr(out, "\"woke\":\"none\"") != NULL);
    c->woke = 1;
    tw_json(&l, out, sizeof(out));
    CHECK(strstr(out, "\"woke\":\"voltage\"") != NULL);
    c->woke = 2;
    tw_json(&l, out, sizeof(out));
    CHECK(strstr(out, "\"woke\":\"bus\"") != NULL);
}

static void test_passes_saturate(void)
{
    tw_record_t r = {0};
    for (int i = 0; i < 300; i++) {
        tw_note_net(&r, TW_NET_NO_NETWORK);
    }
    CHECK(r.passes == 255 && r.net == TW_NET_NO_NETWORK);
}

/* The NAS stores what it receives: the current record is sent again, complete, by the next boot. */
static void test_ack_keeps_the_current_record(void)
{
    tw_log_t l = {0};
    open_boot(&l, 100, "sleep_scheduled");
    tw_ack(&l, 1); /* the NAS stored the current one: still sent */
    CHECK(l.acked == 0 && records((tw_json(&l, out, sizeof(out)), out)) == 1);
    open_boot(&l, 101, "sleep_bus");
    open_boot(&l, 102, "sleep_bus");
    CHECK(records((tw_json(&l, out, sizeof(out)), out)) == 3);
    tw_ack(&l, 99); /* more than it was sent: capped below the current one */
    CHECK(l.acked == 2);
    tw_json(&l, out, sizeof(out));
    CHECK(records(out) == 1 && strstr(out, "\"boot\":102") != NULL);
    tw_ack(&l, 1); /* an older acknowledgement: no change */
    CHECK(l.acked == 2);
}

/* Boots far from any network: the ring keeps the last TW_RING, the others are counted. */
static void test_ring_overflow(void)
{
    tw_log_t l = {0};
    for (uint32_t i = 0; i < TW_RING + 3u; i++) {
        open_boot(&l, 1000 + i, "sleep_bus");
    }
    CHECK(l.dropped == 3);
    size_t n = tw_json(&l, out, sizeof(out));
    CHECK(n > 0 && records(out) == (int)TW_RING);
    CHECK(strstr(out, "\"boot\":1003,") != NULL && strstr(out, "\"boot\":1002,") == NULL);
    CHECK(strstr(out, "\"wakes_dropped\":3") != NULL);
    /* Acknowledged ones are overwritten without being counted. */
    tw_ack(&l, l.next - 2u);
    open_boot(&l, 2000, "sleep_bus");
    CHECK(l.dropped == 3);
}

/* As many records as fit; the rest goes with the next status. */
static void test_room(void)
{
    tw_log_t l = {0};
    open_boot(&l, 1, "sleep_bus");
    open_boot(&l, 2, "sleep_bus");
    open_boot(&l, 3, "sleep_bus");
    size_t whole = tw_json(&l, out, sizeof(out));
    CHECK(records(out) == 3);
    char small[600];
    size_t n = tw_json(&l, small, whole - 10u);
    CHECK(n > 0 && n == strlen(small) && records(small) == 2 && strstr(small, "\"wakes_dropped\":0") != NULL);
    n = tw_json(&l, small, 40); /* not even one record */
    CHECK(n == 0 && small[0] == '\0');
    n = tw_json(&l, small, 10); /* not even the frame */
    CHECK(n == 0 && small[0] == '\0');
    /* Exactly the room of the first record: the comma of a second one does not fit. */
    size_t one = tw_json(&l, small, 0) == 0 ? 0 : 1; /* size 0: nothing written */
    CHECK(one == 0);
    char first_only[600];
    tw_log_t single = l;
    single.next = 2; /* only record 1 */
    size_t first_len = tw_json(&single, first_only, sizeof(first_only));
    CHECK(records(first_only) == 1);
    n = tw_json(&l, small, first_len + 1u); /* room for one record, then no room for a comma */
    CHECK(n == first_len && records(small) == 1);
    n = tw_json(&l, small, first_len + 2u); /* a comma fits, the next record does not */
    CHECK(n == first_len && records(small) == 1);
}

/* RTC memory written by another image: records whose number does not match their slot are skipped. */
static void test_slot_mismatch(void)
{
    tw_log_t l = {0};
    open_boot(&l, 1, "sleep_bus");
    open_boot(&l, 2, "sleep_bus");
    l.ring[1 % TW_RING].seq = 77;
    tw_json(&l, out, sizeof(out));
    CHECK(records(out) == 1 && strstr(out, "\"boot\":2") != NULL);
    l.ring[2 % TW_RING].seq = 78;
    CHECK(tw_json(&l, out, sizeof(out)) == 0);
    CHECK(tw_current(&l) == NULL);
    tw_log_t fresh = l;
    fresh.next = 1; /* valid, but nothing opened */
    fresh.acked = 0;
    CHECK(tw_current(&fresh) == NULL);
    tw_ack(&fresh, 3);
    CHECK(fresh.acked == 0);
}

static void test_parse_ack(void)
{
    uint32_t seq = 0;
    CHECK(!tw_parse_ack("{\"ok\": true}", &seq));
    CHECK(!tw_parse_ack("{\"wakes_ack\":null}", &seq));
    CHECK(!tw_parse_ack("{\"wakes_ack\":99999999999}", &seq));
    CHECK(tw_parse_ack("{\"ok\": true, \"wakes_ack\":12}", &seq) && seq == 12);
    CHECK(tw_parse_ack("{\"ok\": true, \"wakes_ack\": 13}", &seq) && seq == 13);
}

int main(void)
{
    test_cold_boot_starts_a_log();
    test_names_out_of_range();
    test_passes_saturate();
    test_ack_keeps_the_current_record();
    test_ring_overflow();
    test_room();
    test_slot_mismatch();
    test_parse_ack();
    printf("tripwake: %d checks, %d failures\n", checks, failures);
    return failures == 0 ? 0 : 1;
}
