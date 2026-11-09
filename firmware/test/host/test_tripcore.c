/* Tests hôte de l'enregistreur autonome : journal flash, encodage, filtre, trajets, interrogation. */
#include "poll_table.h"
#include "slcan.h"
#include "tripcore.h"
#include "tripnet.h"
#include "tripusb.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failures;
static int checks;

#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        checks++;                                                                                                      \
        if (!(cond)) {                                                                                                 \
            failures++;                                                                                                \
            fprintf(stderr, "%s:%d: échec : %s\n", __FILE__, __LINE__, #cond);                                         \
        }                                                                                                              \
    } while (0)

/* ---- flash NOR simulée : l'écriture ne fait passer que des 1 à 0, comme la vraie ---- */
typedef struct {
    uint8_t *mem;
    uint32_t size;
    int erases;
    bool fail_write;
    long cut_after; /* coupure d'alimentation : les écritures suivantes n'ont pas lieu (-1 : jamais) */
} nor_t;

static bool nor_read(void *ctx, uint32_t off, void *buf, size_t len)
{
    nor_t *n = ctx;
    if (off + len > n->size) {
        return false;
    }
    memcpy(buf, n->mem + off, len);
    return true;
}

static bool nor_write(void *ctx, uint32_t off, const void *buf, size_t len)
{
    nor_t *n = ctx;
    if (n->fail_write || off + len > n->size) {
        return false;
    }
    if (n->cut_after == 0) {
        return true; /* plus de courant : rien n'arrive en flash, le firmware ne le sait pas */
    }
    if (n->cut_after > 0) {
        n->cut_after--;
    }
    const uint8_t *p = buf;
    for (size_t i = 0; i < len; i++) {
        n->mem[off + i] &= p[i];
    }
    return true;
}

static bool nor_erase(void *ctx, uint32_t off)
{
    nor_t *n = ctx;
    if (off % TC_SECTOR_SIZE || off >= n->size) {
        return false;
    }
    n->erases++;
    if (n->cut_after == 0) {
        return true;
    }
    memset(n->mem + off, 0xFF, TC_SECTOR_SIZE);
    return true;
}

static tc_flash_t nor_new(nor_t *n, uint32_t sectors)
{
    memset(n, 0, sizeof(*n));
    n->size = sectors * TC_SECTOR_SIZE;
    n->mem = malloc(n->size);
    memset(n->mem, 0xFF, n->size);
    n->cut_after = -1;
    return (tc_flash_t){.ctx = n, .size = n->size, .read = nor_read, .write = nor_write, .erase = nor_erase};
}

static uint8_t pattern(uint32_t i, uint32_t salt)
{
    return (uint8_t)(i * 31u + salt * 7u + (i >> 8));
}

static void write_trip(tc_ring_t *r, uint32_t bytes, uint32_t salt)
{
    static uint8_t chunk[777];
    tc_ring_begin(r);
    for (uint32_t done = 0; done < bytes;) {
        uint32_t n = bytes - done < sizeof(chunk) ? bytes - done : (uint32_t)sizeof(chunk);
        for (uint32_t i = 0; i < n; i++) {
            chunk[i] = pattern(done + i, salt);
        }
        tc_ring_append(r, chunk, n);
        done += n;
    }
    tc_ring_end(r);
}

static bool trip_matches(const tc_ring_t *r, const tc_pending_t *p, uint32_t salt)
{
    static uint8_t buf[TC_SECTOR_PAYLOAD];
    uint32_t done = 0;
    for (uint32_t k = 0; k < p->sectors; k++) {
        uint32_t n = 0;
        if (!tc_ring_read_sector(r, p, k, buf, &n)) {
            return false;
        }
        for (uint32_t i = 0; i < n; i++) {
            if (buf[i] != pattern(done + i, salt)) {
                return false;
            }
        }
        done += n;
    }
    return true;
}

static void test_ring_basics(void)
{
    nor_t n;
    tc_flash_t fl = nor_new(&n, 16);
    tc_ring_t r;
    tc_pending_t p;
    CHECK(tc_ring_mount(&r, &fl));
    CHECK(!tc_ring_next_pending(&r, &p));
    CHECK(!tc_ring_append(&r, "x", 1) && !tc_ring_end(&r)); /* pas de trajet ouvert */
    write_trip(&r, 10000, 1);
    CHECK(tc_ring_next_pending(&r, &p));
    CHECK(p.bytes == 10000 && p.sectors == 3 && p.first == 0 && p.session == 1);
    CHECK(trip_matches(&r, &p, 1));
    static uint8_t tail[TC_SECTOR_PAYLOAD];
    uint32_t got = 0;
    CHECK(tc_ring_read_sector(&r, &p, 2, tail, &got) && got == 10000 - 2 * TC_SECTOR_PAYLOAD);
    CHECK(tail[got - 1] == pattern(9999, 1));
    CHECK(!tc_ring_read_sector(&r, &p, 3, tail, &got)); /* au-delà de la fin */
    write_trip(&r, 100, 2);
    CHECK(tc_ring_pending_count(&r) == 2);
    CHECK(tc_ring_mark_uploaded(&r, &p));
    CHECK(tc_ring_next_pending(&r, &p) && p.session == 2 && p.bytes == 100 && trip_matches(&r, &p, 2));
    /* remontage : position, numéros et état « envoyé » retrouvés */
    tc_ring_t again;
    CHECK(tc_ring_mount(&again, &fl));
    CHECK(again.head == 4 && again.next_session == 3 && tc_ring_pending_count(&again) == 1);
    write_trip(&again, 50, 3);
    CHECK(tc_ring_next_pending(&again, &p) && p.session == 2);
    /* trajet vide : un secteur, zéro octet, rien à envoyer de faux */
    tc_ring_begin(&again);
    CHECK(tc_ring_end(&again));
    free(n.mem);
}

static void test_ring_open_trip_not_pending_and_power_cut(void)
{
    nor_t n;
    tc_flash_t fl = nor_new(&n, 16);
    tc_ring_t r;
    tc_pending_t p;
    tc_ring_mount(&r, &fl);
    tc_ring_begin(&r);
    uint8_t data[TC_SECTOR_PAYLOAD + 100];
    memset(data, 0xAB, sizeof(data));
    tc_ring_append(&r, data, sizeof(data));
    CHECK(!tc_ring_next_pending(&r, &p)); /* trajet en cours : jamais envoyé */
    /* coupure : le reste en RAM est perdu, le secteur plein reste et devient envoyable */
    tc_ring_t after;
    tc_ring_mount(&after, &fl);
    CHECK(tc_ring_next_pending(&after, &p) && p.bytes == TC_SECTOR_PAYLOAD);
    /* coupure entre données et en-tête : le secteur est ignoré */
    tc_ring_begin(&after);
    tc_ring_append(&after, data, 10);
    n.cut_after = 1; /* les données passent, pas l'en-tête */
    tc_ring_end(&after);
    n.cut_after = -1;
    tc_ring_t third;
    tc_ring_mount(&third, &fl);
    CHECK(tc_ring_pending_count(&third) == 1);
    free(n.mem);
}

static void test_ring_wraps_and_counts_losses(void)
{
    nor_t n;
    tc_flash_t fl = nor_new(&n, 4);
    tc_ring_t r;
    tc_pending_t p;
    tc_ring_mount(&r, &fl);
    write_trip(&r, TC_SECTOR_PAYLOAD * 2, 1); /* secteurs 0-1 */
    write_trip(&r, TC_SECTOR_PAYLOAD * 2, 2); /* secteurs 2-3 */
    CHECK(r.overwritten == 0);
    write_trip(&r, 100, 3); /* écrase le premier secteur du trajet 1 */
    CHECK(r.overwritten == 1);
    CHECK(tc_ring_next_pending(&r, &p) && p.session == 2 && trip_matches(&r, &p, 2)); /* 1 n'est plus entier */
    tc_ring_mark_uploaded(&r, &p);
    write_trip(&r, TC_SECTOR_PAYLOAD * 2, 4); /* écrase le reste de 1 (sans début) puis 2 (envoyé) */
    CHECK(r.overwritten == 2);
    tc_ring_t again;
    tc_ring_mount(&again, &fl);
    CHECK(again.next_seq == r.next_seq && again.head == r.head);
    /* un secteur abîmé : lecture refusée, jamais de données fausses envoyées */
    CHECK(tc_ring_next_pending(&again, &p) && p.session == 3);
    n.mem[p.first * TC_SECTOR_SIZE + TC_SECTOR_HEADER + 3] ^= 0x01;
    static uint8_t b[TC_SECTOR_PAYLOAD];
    uint32_t got = 0;
    CHECK(!tc_ring_read_sector(&again, &p, 0, b, &got));
    /* trajet réécrit entre la recherche et l'envoi */
    tc_pending_t stale = p;
    stale.session = 99;
    CHECK(!tc_ring_mark_uploaded(&again, &stale) && !tc_ring_read_sector(&again, &stale, 0, b, &got));
    n.fail_write = true;
    tc_ring_begin(&again);
    CHECK(!tc_ring_end(&again) && again.write_errors == 1);
    free(n.mem);
    nor_t tiny;
    tc_flash_t one = nor_new(&tiny, 1);
    CHECK(!tc_ring_mount(&r, &one));
    free(tiny.mem);
}

static void test_encoding(void)
{
    uint8_t out[64];
    CHECK(tc_encode_header(out, TC_MODE_POLL, 0x01020304u, 7, 0x1122334455ull, "fw-very-long-name-cut") == 40);
    CHECK(memcmp(out, "ETRP", 4) == 0 && out[4] == 1 && out[5] == 1 && out[8] == 4 && out[12] == 7);
    CHECK(out[16] == 0x55 && out[20] == 0x11 && memcmp(out + 24, "fw-very-long-nam", 16) == 0);
    tc_frame_t f = {.id = 0x186, .dlc = 2, .data = {0x32, 0x00}};
    CHECK(tc_encode_frame(out, 300, &f) == 6); /* 300 ms : deux octets de varint */
    CHECK(out[0] == 0xAC && out[1] == 0x02 && out[2] == 0x86 && out[3] == 0x11 && out[4] == 0x32);
    f.dlc = 12; /* tronqué à 8 */
    CHECK(tc_encode_frame(out, 0, &f) == 11);
    uint8_t payload[40] = {9};
    CHECK(tc_encode_event(out, 1, TC_EV_BUS_OFF, payload, 1) == 5 && out[1] == 0x02 && out[2] == 0x80 && out[4] == 9);
    CHECK(tc_encode_event(out, 1, TC_EV_RX_OVERRUN, payload, 40) == 4 + 32);
}

static void test_filter(void)
{
    static const tc_keep_t keep[] = {{0x186, 100}, {0x66A, 0}};
    tc_filter_t f;
    tc_filter_init(&f, keep, 2);
    tc_frame_t rq = {.id = 0x7E0, .dlc = 8}, rs = {.id = 0x7E8, .dlc = 8}, other = {.id = 0x123, .dlc = 1};
    CHECK(tc_filter_keep(&f, &rq, 0) && tc_filter_keep(&f, &rq, 0) && tc_filter_keep(&f, &rs, 0));
    CHECK(!tc_filter_keep(&f, &other, 0));
    tc_frame_t rpm = {.id = 0x186, .dlc = 2, .data = {1, 2}};
    CHECK(tc_filter_keep(&f, &rpm, 1000));
    CHECK(!tc_filter_keep(&f, &rpm, 1500)); /* inchangée */
    rpm.data[1] = 3;
    CHECK(!tc_filter_keep(&f, &rpm, 1050)); /* changée mais trop tôt */
    CHECK(tc_filter_keep(&f, &rpm, 1100));
    tc_frame_t fuel = {.id = 0x66A, .dlc = 4, .data = {0, 0, 0, 1}};
    CHECK(tc_filter_keep(&f, &fuel, 0) && !tc_filter_keep(&f, &fuel, 1));
    fuel.data[3] = 2;
    CHECK(tc_filter_keep(&f, &fuel, 1)); /* compteur : chaque changement */
    tc_filter_reset(&f);
    CHECK(tc_filter_keep(&f, &fuel, 2));
    tc_filter_init(&f, keep, 99); /* borné */
    CHECK(f.count == TC_FILTER_MAX);
}

static tc_frame_t rpm_frame(unsigned rpm)
{
    unsigned raw = rpm * 8;
    return (tc_frame_t){.id = 0x186, .dlc = 8, .data = {(uint8_t)(raw >> 8), (uint8_t)raw}};
}

static void test_trips(void)
{
    tc_trip_t t;
    tc_trip_init(&t);
    tc_frame_t idle = rpm_frame(0), run = rpm_frame(800), noise = {.id = 0x354, .dlc = 2}, short186 = {.id = 0x186};
    CHECK(tc_trip_frame(&t, &idle, 1000) == TC_TRIP_NONE && tc_trip_tick(&t, 1000) == TC_TRIP_NONE);
    CHECK(tc_trip_frame(&t, &short186, 1000) == TC_TRIP_NONE);
    CHECK(tc_trip_frame(&t, &run, 2000) == TC_TRIP_STARTED && t.in_trip);
    CHECK(tc_trip_frame(&t, &run, 3000) == TC_TRIP_NONE);
    /* start/stop : moteur coupé 60 s au feu, le trajet continue */
    for (uint64_t ms = 3000; ms < 63000; ms += 1000) {
        tc_trip_frame(&t, &idle, ms);
        CHECK(tc_trip_tick(&t, ms) == TC_TRIP_NONE);
    }
    tc_trip_frame(&t, &run, 63000);
    tc_trip_frame(&t, &idle, 64000);
    tc_trip_frame(&t, &noise, 182000);
    CHECK(tc_trip_tick(&t, 182999) == TC_TRIP_NONE); /* 2 min après le dernier régime */
    CHECK(tc_trip_tick(&t, 183000) == TC_TRIP_ENDED && !t.in_trip);
    /* contact coupé : bus muet, fin au bout de 10 s */
    tc_trip_frame(&t, &run, 300000);
    CHECK(tc_trip_tick(&t, 309000) == TC_TRIP_NONE && tc_trip_tick(&t, 310000) == TC_TRIP_ENDED);
    /* à portée du Wi-Fi connu : fini après 5 s de moteur coupé, comptées depuis le dernier régime */
    tc_trip_set_wifi_near(&t, true);
    tc_trip_frame(&t, &run, 400000);
    tc_trip_frame(&t, &idle, 401000);
    tc_trip_frame(&t, &noise, 404999);
    CHECK(tc_trip_tick(&t, 404999) == TC_TRIP_NONE);
    tc_trip_frame(&t, &noise, 405000);
    CHECK(tc_trip_tick(&t, 405000) == TC_TRIP_ENDED);
    /* à portée, arrêt plus court que 5 s : le trajet continue */
    CHECK(tc_trip_frame(&t, &run, 410000) == TC_TRIP_STARTED);
    tc_trip_frame(&t, &idle, 411000);
    CHECK(tc_trip_tick(&t, 414999) == TC_TRIP_NONE);
    CHECK(tc_trip_frame(&t, &run, 414999) == TC_TRIP_NONE && t.in_trip);
    /* hors de portée : de nouveau 2 min */
    tc_trip_set_wifi_near(&t, false);
    tc_trip_frame(&t, &run, 500000);
    tc_trip_frame(&t, &idle, 501000);
    tc_trip_frame(&t, &noise, 520000);
    CHECK(tc_trip_tick(&t, 520000) == TC_TRIP_NONE);
}

static void test_time_anchor(void)
{
    uint8_t out[TC_RECORD_MAX];
    /* Même lecture que tripfile.py : 8 octets little-endian après délai, mot d'événement et longueur. */
    CHECK(tc_encode_time_anchor(out, 1, 0x0102030405060708ull) == 12);
    CHECK(out[0] == 1 && out[1] == 5 && out[2] == 0x80 && out[3] == 8);
    CHECK(out[4] == 0x08 && out[11] == 0x01);
}

static void test_pick_network(void)
{
    const char *known[] = {"maison", "", "secours"};
    tn_ap_t aps[] = {{"voisin", -30}, {"secours", -70}, {"maison", -60}, {"maison", -50}, {"", -20}};
    CHECK(tn_pick_network(known, 3, aps, 5) == 0); /* meilleur signal parmi les réseaux connus */
    CHECK(tn_pick_network(known, 3, aps, 2) == 2);
    CHECK(tn_pick_network(known, 3, aps, 1) == -1);
    CHECK(tn_pick_network(known, 3, aps, 0) == -1);
    tn_ap_t reverse[] = {{"secours", -40}, {"maison", -80}};
    CHECK(tn_pick_network(known, 3, reverse, 2) == 2);
    const char *none[] = {""};
    tn_ap_t hidden[] = {{"", -20}};
    CHECK(tn_pick_network(none, 1, hidden, 1) == -1); /* réseau masqué : jamais confondu avec un emplacement vide */
}

static void test_net_decisions(void)
{
    tn_t n;
    tn_init(&n);
    tn_inputs_t idle = {.configured = true, .time_known = true};
    CHECK(!tn_wants_connection(&idle) && !tn_scan_due(&n, &idle, 0));
    tn_inputs_t pending = idle, status = idle, clock = idle, trip = idle, off = {.pending = 2};
    pending.pending = 1;
    status.status_due = true;
    clock.time_known = false;
    trip.in_trip = true;
    CHECK(tn_wants_connection(&pending) && tn_wants_connection(&status) && tn_wants_connection(&clock));
    CHECK(!tn_wants_connection(&trip) && tn_scan_due(&n, &trip, 0)); /* cherche sans se connecter */
    CHECK(!tn_wants_connection(&off) && !tn_scan_due(&n, &off, 0));
    CHECK(tn_scan_due(&n, &pending, 0));
    tn_scan_done(&n, 1000);
    CHECK(!tn_scan_due(&n, &pending, 30999) && tn_scan_due(&n, &pending, 31000));
    tn_scan_request(&n);
    CHECK(tn_scan_due(&n, &pending, 1001));
}

static void test_parse_time(void)
{
    uint64_t v = 0;
    CHECK(tn_parse_now_ms("{\"ok\": true, \"now_ms\": 1794154104150}", &v) && v == 1794154104150ull);
    CHECK(tn_parse_now_ms("{\"now_ms\":1794154104150}", &v));
    CHECK(!tn_parse_now_ms("{\"ok\": true}", &v));
    CHECK(!tn_parse_now_ms("{\"now_ms\": \"x\"}", &v));
    CHECK(!tn_parse_now_ms("{\"now_ms\": 12}", &v)); /* avant 2020 */
    CHECK(!tn_parse_now_ms("{\"now_ms\": 99999999999999999999999}", &v)); /* dépasse 64 bits */
}

/* ---- commandes de service USB ---- */
static char usb_out[20000];
static size_t usb_len;
static bool usb_hash_ok = true;

static void usb_write(void *ctx, const char *buf, size_t len)
{
    (void)ctx;
    memcpy(usb_out + usb_len, buf, len);
    usb_len += len;
    usb_out[usb_len] = '\0';
}

static bool usb_sha(void *ctx, const tc_ring_t *ring, const tc_pending_t *p, char hex[TU_SHA256_HEX])
{
    (void)ctx;
    (void)ring;
    if (!usb_hash_ok) {
        return false;
    }
    snprintf(hex, TU_SHA256_HEX, "%064u", (unsigned)p->session);
    return true;
}

static const char *usb_send(tu_t *u, const char *line)
{
    usb_len = 0;
    usb_out[0] = '\0';
    tu_handle_line(u, line, strlen(line));
    return usb_out;
}

static void test_usb_service(void)
{
    nor_t n;
    tc_flash_t fl = nor_new(&n, 16);
    tc_ring_t r;
    tc_ring_mount(&r, &fl);
    tu_t u = {.ring = &r, .write = usb_write, .sha256 = usb_sha, .firmware = "fw", .defs = "d1"};
    CHECK(strcmp(usb_send(&u, "XI"), "XI fw d1 0 16 0 0\r") == 0);
    CHECK(strcmp(usb_send(&u, "XL"), "XLE 0\r") == 0);
    write_trip(&r, 5000, 1);
    write_trip(&r, 100, 2);
    tc_ring_begin(&r); /* trajet en cours : jamais listé */
    tc_ring_append(&r, "abc", 3);
    CHECK(strcmp(usb_send(&u, "XI"), "XI fw d1 2 16 0 0\r") == 0);
    CHECK(strcmp(usb_send(&u, "XL"), "XL 1 2 5000\rXL 2 1 100\rXLE 2\r") == 0);
    /* lecture d'un secteur : longueur, CRC, données en hexa */
    char expected[32];
    static uint8_t data[TC_SECTOR_PAYLOAD];
    uint32_t len = 0;
    tc_pending_t p;
    CHECK(tc_ring_next_pending(&r, &p) && tc_ring_read_sector(&r, &p, 1, data, &len));
    snprintf(expected, sizeof(expected), "XR 1 %u %08X ", (unsigned)len, (unsigned)tc_crc32(data, len));
    usb_send(&u, "XR 1 1");
    CHECK(strncmp(usb_out, expected, strlen(expected)) == 0);
    CHECK(usb_len == strlen(expected) + 2u * len + 1u && usb_out[usb_len - 1] == '\r');
    char hex[3];
    snprintf(hex, sizeof(hex), "%02X", data[0]);
    CHECK(strncmp(usb_out + strlen(expected), hex, 2) == 0);
    /* le trajet est gardé en cache : même résultat sans balayer, et un autre trajet le remplace */
    CHECK(strncmp(usb_send(&u, "XR 1 0"), "XR 0 4064 ", 10) == 0);
    CHECK(strncmp(usb_send(&u, "XR 2 0"), "XR 0 100 ", 9) == 0);
    /* erreurs */
    CHECK(strcmp(usb_send(&u, "XR 9 0"), "XE unknown-trip\r") == 0);
    CHECK(strcmp(usb_send(&u, "XR 0 0"), "XE unknown-trip\r") == 0);
    CHECK(strcmp(usb_send(&u, "XR 1 7"), "XE unreadable\r") == 0);
    CHECK(strcmp(usb_send(&u, "XQ"), "XE bad-command\r") == 0);
    CHECK(strcmp(usb_send(&u, "XR 1"), "XE bad-command\r") == 0);
    CHECK(strcmp(usb_send(&u, "XR 1 0 trop"), "XE bad-command\r") == 0);
    CHECK(strcmp(usb_send(&u, "XA 1 abc"), "XE bad-command\r") == 0);
    char lng[140];
    memset(lng, 'X', sizeof(lng) - 1);
    lng[sizeof(lng) - 1] = '\0';
    CHECK(strcmp(usb_send(&u, lng), "XE too-long\r") == 0);
    /* accusé : refusé si l'empreinte diffère, le trajet reste en attente */
    char ack[80];
    snprintf(ack, sizeof(ack), "XA 1 %064u", 7u);
    CHECK(strcmp(usb_send(&u, ack), "XE bad-hash\r") == 0 && tc_ring_pending_count(&r) == 2);
    usb_hash_ok = false;
    snprintf(ack, sizeof(ack), "XA 1 %064u", 1u);
    CHECK(strcmp(usb_send(&u, ack), "XE unreadable\r") == 0);
    usb_hash_ok = true;
    n.fail_write = true;
    CHECK(strcmp(usb_send(&u, ack), "XE flash\r") == 0);
    n.fail_write = false;
    CHECK(strcmp(usb_send(&u, ack), "XA ok\r") == 0 && tc_ring_pending_count(&r) == 1);
    CHECK(strcmp(usb_send(&u, "XL"), "XL 2 1 100\rXLE 1\r") == 0);
    CHECK(strcmp(usb_send(&u, ack), "XE unknown-trip\r") == 0);
    snprintf(ack, sizeof(ack), "XA 9 %064u", 9u);
    CHECK(strcmp(usb_send(&u, ack), "XE unknown-trip\r") == 0);
    free(n.mem);
}

static void test_led(void)
{
    CHECK(!tn_led_on(TN_LED_OFF, 0) && tn_led_finished(TN_LED_OFF, 0));
    CHECK(tn_led_on(TN_LED_SEARCH, 0) && !tn_led_on(TN_LED_SEARCH, 500) && tn_led_on(TN_LED_SEARCH, 1000));
    CHECK(tn_led_on(TN_LED_UPLOAD, 99) && !tn_led_on(TN_LED_UPLOAD, 100) && tn_led_on(TN_LED_UPLOAD, 200));
    CHECK(tn_led_finished(TN_LED_SEARCH, 0) && tn_led_finished(TN_LED_UPLOAD, 0));
    CHECK(tn_led_on(TN_LED_DONE, 4999) && !tn_led_on(TN_LED_DONE, 5000));
    CHECK(!tn_led_finished(TN_LED_DONE, 4999) && tn_led_finished(TN_LED_DONE, 5000));
    int edges = 0;
    bool last = false;
    for (uint32_t ms = 0; ms < 5000; ms += 10) {
        bool on = tn_led_on(TN_LED_FAILED, ms);
        edges += on && !last;
        last = on;
    }
    CHECK(edges == 3); /* trois impulsions, puis éteinte */
    CHECK(!tn_led_finished(TN_LED_FAILED, 1199) && tn_led_finished(TN_LED_FAILED, 1200));
}

static bool allowed(const tc_frame_t *f)
{
    slcan_frame_t s = {.id = f->id, .dlc = f->dlc};
    memcpy(s.data, f->data, 8);
    return slcan_tx_allowed(&s);
}

static tc_frame_t reply(const char *hex)
{
    tc_frame_t f = {.id = 0x7E8, .dlc = 8};
    for (int i = 0; i < 8 && hex[2 * i]; i++) {
        unsigned v;
        sscanf(hex + 2 * i, "%2x", &v);
        f.data[i] = (uint8_t)v;
    }
    return f;
}

static void answer(tc_poll_t *p, const char *hex, uint64_t now, int *dropped)
{
    tc_frame_t f = reply(hex);
    tc_poll_response(p, &f, now, dropped);
}

static void test_poll(void)
{
    static const tc_poll_entry_t table[] = {{0x01, 0x0C, 500}, {0x22, 0x2806, 1000}, {0x01, 0x5E, 500}};
    tc_poll_t p;
    tc_frame_t out;
    int dropped;
    tc_poll_init(&p, table, 3);
    tc_poll_reset(&p, 0);
    CHECK(tc_poll_next(&p, 0, &out, &dropped) && dropped == -1);
    CHECK(out.id == 0x7E0 && out.dlc == 8 && out.data[0] == 2 && out.data[1] == 0x01 && out.data[2] == 0x0C &&
          out.data[3] == 0x55 && allowed(&out));
    CHECK(!tc_poll_next(&p, 10, &out, NULL)); /* une seule requête à la fois */
    tc_frame_t ok = reply("04410C1A2B555555");
    answer(&p, "03410D2A55555555", 20, &dropped); /* pas celle attendue : ignorée */
    CHECK(p.outstanding == 0);
    tc_poll_response(&p, &ok, 20, &dropped);
    CHECK(p.answers == 1 && p.outstanding == -1);
    CHECK(!tc_poll_next(&p, 40, &out, NULL)); /* 50 ms entre deux requêtes */
    CHECK(tc_poll_next(&p, 50, &out, NULL) && out.data[0] == 3 && out.data[1] == 0x22 && out.data[2] == 0x28 &&
          out.data[3] == 0x06 && allowed(&out));
    answer(&p, "05622806012C5555", 60, NULL);
    CHECK(p.answers == 2);
    /* 0x5E ne répond jamais : abandonné au cinquième silence */
    uint64_t now = 110;
    int gave_up = -1;
    for (int k = 0; k < 40 && gave_up < 0; k++) {
        bool sent = tc_poll_next(&p, now, &out, &dropped);
        if (!sent) {
            /* rien à envoyer : le silence précédent a seulement été compté */
        } else if (out.data[1] == 0x01 && out.data[2] == 0x0C) {
            tc_poll_response(&p, &ok, now + 5, NULL);
        } else if (out.data[1] == 0x22) {
            answer(&p, "05622806012C5555", now + 5, NULL);
        }
        if (dropped >= 0) {
            gave_up = dropped;
        }
        now += 210;
    }
    CHECK(gave_up == 2 && p.dropped[2] && p.timeouts == 5);
    /* refus « hors plage » trois fois : abandon ; refus du service : tout s'arrête */
    tc_poll_reset(&p, now);
    for (int k = 0; k < 3; k++) {
        while (!tc_poll_next(&p, now, &out, NULL) || out.data[1] != 0x22) {
            if (p.outstanding >= 0) {
                tc_poll_response(&p, &ok, now, NULL);
            }
            now += 60;
        }
        answer(&p, "037F223155555555", now, &dropped);
        now += 1100;
    }
    CHECK(dropped == 1 && p.dropped[1] && p.refused == 3);
    tc_poll_next(&p, now, &out, NULL);
    answer(&p, "037F011155555555", now, NULL);
    CHECK(p.stopped && !tc_poll_next(&p, now + 5000, &out, NULL));
    answer(&p, "1014490201555531", now, NULL); /* première trame d'une réponse longue : ignorée */
    tc_poll_reset(&p, now);
    CHECK(!p.stopped && !p.dropped[1] && tc_poll_next(&p, now, &out, NULL));
    tc_poll_init(&p, table, 999);
    CHECK(p.count == TC_POLL_MAX);
}

static void test_generated_tables(void)
{
    tc_poll_t p;
    tc_frame_t out;
    tc_poll_init(&p, TC_POLL_TABLE, sizeof(TC_POLL_TABLE) / sizeof(TC_POLL_TABLE[0]));
    tc_poll_reset(&p, 0);
    uint64_t now = 0;
    for (size_t i = 0; i < p.count; i++, now += 250) {
        CHECK(tc_poll_next(&p, now, &out, NULL) && allowed(&out)); /* chaque requête passe la garde du pont */
    }
    CHECK(sizeof(TC_KEEP_TABLE) / sizeof(TC_KEEP_TABLE[0]) <= TC_FILTER_MAX);
}

int main(void)
{
    test_ring_basics();
    test_ring_open_trip_not_pending_and_power_cut();
    test_ring_wraps_and_counts_losses();
    test_encoding();
    test_filter();
    test_trips();
    test_time_anchor();
    test_pick_network();
    test_net_decisions();
    test_parse_time();
    test_led();
    test_usb_service();
    test_poll();
    test_generated_tables();
    printf("%d vérifications, %d échec(s)\n", checks, failures);
    return failures ? 1 : 0;
}
