/* Tests hôte de l'enregistreur autonome : encodage, captures, liste d'interrogation, interrogation, réseau, LED. */
#include "poll_table.h"
#include "slcan.h"
#include "tripcore.h"
#include "tripnet.h"
#include "tripsleep.h"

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

static tc_frame_t rpm_frame(unsigned rpm)
{
    unsigned raw = rpm * 8;
    return (tc_frame_t){.id = 0x186, .dlc = 8, .data = {(uint8_t)(raw >> 8), (uint8_t)raw}};
}

static void test_captures(void)
{
    tc_capture_t t;
    tc_capture_init(&t);
    tc_frame_t idle = rpm_frame(0), run = rpm_frame(800), noise = {.id = 0x354, .dlc = 2}, short186 = {.id = 0x186};
    CHECK(tc_capture_tick(&t, 1000) == TC_CAPTURE_NONE && !t.capturing);
    /* La capture démarre à la première trame, quelle qu'elle soit : le moteur n'y est pour rien. */
    CHECK(tc_capture_frame(&t, &noise, 1000) == TC_CAPTURE_STARTED && t.capturing && !t.running);
    CHECK(tc_capture_frame(&t, &short186, 1500) == TC_CAPTURE_NONE && !t.running);
    CHECK(!tc_capture_take_engine_restart(&t));
    CHECK(tc_capture_frame(&t, &idle, 2000) == TC_CAPTURE_NONE && !tc_capture_take_engine_restart(&t));
    tc_frame_t below = rpm_frame(299), at = rpm_frame(300);
    CHECK(tc_capture_frame(&t, &below, 2500) == TC_CAPTURE_NONE && !t.running); /* seuil d'usine : 300 tr/min */
    CHECK(tc_capture_frame(&t, &at, 2600) == TC_CAPTURE_NONE && t.running);
    CHECK(tc_capture_take_engine_restart(&t) && !tc_capture_take_engine_restart(&t));
    CHECK(tc_capture_frame(&t, &run, 3000) == TC_CAPTURE_NONE && t.running && !tc_capture_take_engine_restart(&t));
    /* Moteur coupé longtemps : la capture continue, c'est au NAS de voir un trajet fini. */
    for (uint64_t ms = 3000; ms < 603000; ms += 1000) {
        tc_capture_frame(&t, &idle, ms);
        CHECK(tc_capture_tick(&t, ms) == TC_CAPTURE_NONE);
    }
    CHECK(t.capturing && !t.running);
    /* Relancé après un long arrêt : l'interrogation repart. Start/stop : rien. */
    tc_capture_frame(&t, &run, 603000);
    CHECK(tc_capture_take_engine_restart(&t));
    tc_capture_frame(&t, &idle, 604000);
    tc_capture_frame(&t, &run, 660000);
    CHECK(!tc_capture_take_engine_restart(&t));
    /* Bus muet : la capture se ferme. */
    CHECK(tc_capture_tick(&t, 669999) == TC_CAPTURE_NONE);
    CHECK(tc_capture_tick(&t, 670000) == TC_CAPTURE_ENDED && !t.capturing && !t.running);
    CHECK(tc_capture_tick(&t, 680000) == TC_CAPTURE_NONE);
    CHECK(tc_capture_frame(&t, &noise, 700000) == TC_CAPTURE_STARTED);
}

static void test_engine_gate(void)
{
    tc_capture_t t;
    tc_capture_init(&t);
    /* Condition fournie par le NAS : un octet à la position 6 de 0x123, au moins 10. */
    tc_engine_t e = {.can_id = 0x123, .first_byte = 6, .bytes = 1, .min_raw = 10};
    tc_capture_set_engine(&t, &e);
    tc_frame_t rpm = rpm_frame(800), low = {.id = 0x123, .dlc = 7, .data = {[6] = 9}};
    tc_frame_t high = {.id = 0x123, .dlc = 7, .data = {[6] = 10}}, cut = {.id = 0x123, .dlc = 6, .data = {[5] = 99}};
    tc_capture_frame(&t, &rpm, 0);
    CHECK(!t.running); /* 0x186 ne compte plus */
    tc_capture_frame(&t, &low, 10);
    CHECK(!t.running);
    tc_capture_frame(&t, &cut, 20); /* trame trop courte pour l'octet 6 : ignorée */
    CHECK(!t.running);
    tc_capture_frame(&t, &high, 30);
    CHECK(t.running && tc_capture_take_engine_restart(&t));
    /* Quatre octets, gros-boutiste. */
    e = (tc_engine_t){.can_id = 0x200, .first_byte = 4, .bytes = 4, .min_raw = 0x01020304u};
    tc_capture_set_engine(&t, &e);
    tc_frame_t under = {.id = 0x200, .dlc = 8, .data = {[4] = 1, 2, 3, 3}};
    tc_frame_t over = {.id = 0x200, .dlc = 8, .data = {[4] = 1, 2, 3, 4}};
    tc_capture_frame(&t, &under, 40);
    CHECK(!t.running);
    tc_capture_frame(&t, &over, 50);
    CHECK(t.running);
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
    tn_inputs_t unsent = idle, status = idle, clock = idle, trip = idle, off = {.unsent = 2};
    unsent.unsent = 1;
    status.status_due = true;
    clock.time_known = false;
    trip.capturing = true;
    CHECK(tn_wants_connection(&unsent) && tn_wants_connection(&status) && tn_wants_connection(&clock));
    CHECK(tn_wants_connection(&trip) && tn_scan_due(&n, &trip, 0)); /* une capture en cours : tout lien est bon à prendre */
    CHECK(!tn_wants_connection(&off) && !tn_scan_due(&n, &off, 0));
    CHECK(tn_scan_due(&n, &unsent, 0));
    tn_scan_done(&n, 1000);
    CHECK(!tn_scan_due(&n, &unsent, 30999) && tn_scan_due(&n, &unsent, 31000));
    tn_scan_request(&n);
    CHECK(tn_scan_due(&n, &unsent, 1001));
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

static void test_hotspot_decisions(void)
{
    tn_t n;
    tn_init(&n);
    tn_inputs_t trip = {.configured = true, .time_known = true, .capturing = true, .hotspot_ready = true};
    CHECK(tn_scan_interval(&trip) == TN_SCAN_FAST_MS);
    trip.capture_elapsed_ms = TN_FAST_WINDOW_MS;
    CHECK(tn_scan_interval(&trip) == TN_SCAN_TRIP_MS);
    tn_inputs_t no_hotspot = {.configured = true, .time_known = true, .capturing = true};
    CHECK(tn_scan_interval(&no_hotspot) == TN_SCAN_INTERVAL_MS);
    tn_inputs_t parked = {.configured = true, .time_known = true, .hotspot_ready = true};
    CHECK(tn_scan_interval(&parked) == TN_SCAN_INTERVAL_MS);
    trip.capture_elapsed_ms = 0;
    tn_scan_done(&n, 1000);
    CHECK(!tn_scan_due(&n, &trip, 5999) && tn_scan_due(&n, &trip, 6000));

    /* Sur le partage : un réseau connu le remplacerait, on le cherche à intervalle régulier. */
    CHECK(!tn_known_recheck_due(1000, 1000 + TN_SCAN_INTERVAL_MS - 1));
    CHECK(tn_known_recheck_due(1000, 1000 + TN_SCAN_INTERVAL_MS));

    tn_ap_t aps[] = {{"voisin", -30}, {"iPhone", -50}};
    CHECK(tn_ap_visible("iPhone", aps, 2) && !tn_ap_visible("autre", aps, 2));
    CHECK(!tn_ap_visible("", aps, 2)); /* pas de partage réglé : jamais vu, même face à un réseau masqué */
    tn_ap_t hidden[] = {{"", -20}};
    CHECK(!tn_ap_visible("", hidden, 1));

    /* Capture en cours : un réseau connu d'abord, le partage à défaut. */
    CHECK(tn_choose_link(&trip, true, 0) == TN_LINK_KNOWN);
    CHECK(tn_choose_link(&trip, true, -1) == TN_LINK_HOTSPOT);
    CHECK(tn_choose_link(&trip, false, 0) == TN_LINK_KNOWN);
    CHECK(tn_choose_link(&trip, false, -1) == TN_LINK_NONE);
    /* Secteurs en retard, voiture garée : même règle, Wi-Fi ou partage ont le même effet. */
    tn_inputs_t unsent = parked;
    unsent.unsent = 1;
    CHECK(tn_wants_connection(&unsent) && tn_scan_due(&n, &unsent, 1000000));
    CHECK(tn_choose_link(&unsent, true, 0) == TN_LINK_KNOWN);
    CHECK(tn_choose_link(&unsent, true, -1) == TN_LINK_HOTSPOT);
    CHECK(tn_choose_link(&unsent, false, 2) == TN_LINK_KNOWN);
    CHECK(tn_choose_link(&unsent, false, -1) == TN_LINK_NONE);
    tn_inputs_t status = parked; /* état à donner ou heure à obtenir : même règle */
    status.status_due = true;
    CHECK(tn_choose_link(&status, true, 1) == TN_LINK_KNOWN);
    CHECK(tn_choose_link(&status, true, -1) == TN_LINK_HOTSPOT);
    /* À l'arrêt sans rien à envoyer : on ne réveille rien. */
    CHECK(tn_choose_link(&parked, true, 0) == TN_LINK_NONE);
    /* Partage vu, mais Tailscale absent du firmware ou non réglé. */
    tn_inputs_t unready = unsent;
    unready.hotspot_ready = false;
    CHECK(tn_choose_link(&unready, true, 1) == TN_LINK_KNOWN);
    CHECK(tn_choose_link(&unready, true, -1) == TN_LINK_NONE);
}
static void test_reset_reason(void)
{
    CHECK(strcmp(tn_reset_name(1, false), "poweron") == 0);
    CHECK(strcmp(tn_reset_name(3, false), "sw") == 0);
    CHECK(strcmp(tn_reset_name(3, true), "sleep") == 0); /* réveil de veille : esp_restart() */
    CHECK(strcmp(tn_reset_name(4, true), "panic") == 0); /* le réveil ne compte que pour un redémarrage logiciel */
    CHECK(strcmp(tn_reset_name(9, false), "brownout") == 0);
    CHECK(strcmp(tn_reset_name(15, false), "cpu_lockup") == 0);
    CHECK(strcmp(tn_reset_name(16, false), "unknown") == 0 && strcmp(tn_reset_name(-1, false), "unknown") == 0);

    char out[256];
    CHECK(tn_reset_json(out, sizeof(out), "sleep", NULL) == strlen(",\"reset\":\"sleep\""));
    CHECK(strcmp(out, ",\"reset\":\"sleep\"") == 0);
    tn_crash_t crash = {.reason = "assert \"x\"\\\n", .pcs = {0x42012345u, 0x40380001u}, .depth = 2};
    size_t n = tn_reset_json(out, sizeof(out), "panic", &crash);
    static const char WANT[] =
        ",\"reset\":\"panic\",\"crash\":{\"reason\":\"assert 'x'/ \",\"backtrace\":[\"0x42012345\",\"0x40380001\"]}";
    CHECK(n == strlen(WANT) && strcmp(out, WANT) == 0);
    tn_crash_t empty = {.depth = 200}; /* profondeur lue en mémoire RTC : bornée */
    for (size_t k = 0; k < TN_CRASH_DEPTH; k++) {
        empty.pcs[k] = (uint32_t)k;
    }
    n = tn_reset_json(out, sizeof(out), "panic", &empty);
    CHECK(n > 0 && strstr(out, "\"0x00000007\"]}") != NULL && strstr(out, "\"reason\":\"\"") != NULL);
    for (size_t size = 0; size < n; size++) { /* chaque coupure possible : jamais de JSON tronqué */
        CHECK(tn_reset_json(out, size, "panic", &empty) == 0);
    }
    CHECK(tn_reset_json(out, n + 1, "panic", &empty) == n);
}

static void test_archive_ack(void)
{
    static const char SHA[] = "ab12";
    CHECK(tn_parse_archive_ack(200, "{\"sha256\": \"ab12\", \"next\": 65}", SHA, 65));
    CHECK(tn_parse_archive_ack(200, "{\"sha256\": \"ab12\", \"next\": 80}", SHA, 65)); /* le NAS en avait déjà plus */
    CHECK(!tn_parse_archive_ack(200, "{\"sha256\": \"ab12\", \"next\": 64}", SHA, 65)); /* il manque un secteur */
    CHECK(!tn_parse_archive_ack(200, "{\"sha256\": \"ffff\", \"next\": 65}", SHA, 65));
    CHECK(!tn_parse_archive_ack(404, "{\"sha256\": \"ab12\", \"next\": 65}", SHA, 65));
    CHECK(!tn_parse_archive_ack(200, "{\"sha256\": \"ab12\"}", SHA, 65));
    CHECK(!tn_parse_archive_ack(200, "{\"sha256\": \"ab12\", \"next\": 4294967296}", SHA, 65));
    CHECK(!tn_parse_archive_ack(200, "{\"next\": 65}", "", 65)); /* empreinte vide : trouvée partout, refusée */
}

static void test_sleep_voltage(void)
{
    /* read_ss_adc_voltage de wican-fw : moyenne × 11 / 1000 + 0,1 V, arrondie au dixième */
    CHECK(ts_battery_mv(0, 0) == 0);
    CHECK(ts_battery_mv(8 * 1182, 8) == 13100); /* 13,002 + 0,1 = 13,102 V → 13,1 */
    CHECK(ts_battery_mv(1176, 1) == 13000);     /* 12,936 + 0,1 = 13,036 → 13,0 */
    CHECK(ts_battery_mv(1186, 1) == 13100);     /* 13,046 + 0,1 = 13,146 → 13,1 */
    CHECK(ts_battery_mv(1187, 1) == 13200);     /* 13,057 + 0,1 = 13,157 → 13,2 : arrondi au plus proche */
    CHECK(ts_battery_mv(1182 + 1183, 2) == 13100); /* moyenne non entière : 1182,5 × 11 = 13,0075 → 13,1 */
    CHECK(ts_battery_mv(UINT32_MAX, 1) > 0);       /* pas de débordement */
}

static void test_sleep_states(void)
{
    ts_t s;
    ts_init(&s);
    const uint64_t t0 = 1000000;
    CHECK(ts_step(&s, 14400, false, t0) == TS_NONE && s.state == TS_NORMAL); /* moteur tournant */
    CHECK(ts_step(&s, 12600, false, t0 + 3000) == TS_NONE && s.state == TS_LOW_VOLTAGE);
    CHECK(ts_step(&s, 13100, false, t0 + 6000) == TS_NONE && s.state == TS_LOW_VOLTAGE); /* entre 13,1 et 13,2 */
    CHECK(ts_step(&s, 12600, false, t0 + 3000 + TS_SLEEP_DELAY_MS - 1) == TS_NONE);
    CHECK(ts_step(&s, 12600, false, t0 + 3000 + TS_SLEEP_DELAY_MS) == TS_ENTER_SLEEP && s.state == TS_SLEEPING);
    CHECK(ts_step(&s, 12600, false, t0 + 400000) == TS_NONE && s.state == TS_SLEEPING); /* une seule fois */
    CHECK(ts_step(&s, 13200, false, t0 + 402000) == TS_NONE && s.state == TS_WAKE_PENDING); /* démarrage */
    CHECK(ts_step(&s, 12900, false, t0 + 404000) == TS_NONE && s.state == TS_SLEEPING);     /* retombée */
    CHECK(ts_step(&s, 14300, false, t0 + 406000) == TS_NONE && s.state == TS_WAKE_PENDING);
    CHECK(ts_step(&s, 14300, false, t0 + 406000 + TS_WAKE_CONFIRM_MS - 1) == TS_NONE);
    CHECK(ts_step(&s, 14300, false, t0 + 406000 + TS_WAKE_CONFIRM_MS) == TS_WAKE);
    CHECK(ts_step(&s, 14300, true, t0 + 410000) == TS_WAKE); /* endormi, l'ordinateur ne change rien */

    ts_init(&s); /* tension remontée au-dessus du réveil : le délai repart de zéro */
    CHECK(ts_step(&s, 12600, false, 0) == TS_NONE && s.state == TS_LOW_VOLTAGE);
    CHECK(ts_step(&s, 13200, false, 200000) == TS_NONE && s.state == TS_NORMAL);
    CHECK(ts_step(&s, 12600, false, 250000) == TS_NONE && s.state == TS_LOW_VOLTAGE);
    CHECK(ts_step(&s, 12600, false, 250000 + TS_SLEEP_DELAY_MS - 1) == TS_NONE);

    ts_init(&s); /* ordinateur branché : jamais de veille, et le délai repart à son départ */
    CHECK(ts_step(&s, 12600, true, 0) == TS_NONE && s.state == TS_NORMAL);
    CHECK(ts_step(&s, 12600, true, 10 * TS_SLEEP_DELAY_MS) == TS_NONE && s.state == TS_NORMAL);
    CHECK(ts_step(&s, 12600, false, 11 * TS_SLEEP_DELAY_MS) == TS_NONE && s.state == TS_LOW_VOLTAGE);
    CHECK(ts_step(&s, 12600, true, 11 * TS_SLEEP_DELAY_MS + 1000) == TS_NONE && s.state == TS_NORMAL);

    ts_init(&s); /* XS : veille tout de suite, ordinateur branché ou non */
    ts_force_sleep(&s);
    CHECK(ts_step(&s, 12600, true, 0) == TS_ENTER_SLEEP && s.state == TS_SLEEPING);
    ts_init(&s);
    CHECK(ts_step(&s, 12600, false, 0) == TS_NONE && s.state == TS_LOW_VOLTAGE);
    ts_force_sleep(&s);
    CHECK(ts_step(&s, 12600, false, 1000) == TS_ENTER_SLEEP);
    ts_init(&s); /* moteur tournant : XS sans effet, la carte redémarrerait aussitôt */
    ts_force_sleep(&s);
    CHECK(ts_step(&s, 14400, false, 0) == TS_NONE && s.state == TS_NORMAL && !s.forced);
    CHECK(ts_step(&s, 12600, false, 3000) == TS_NONE && s.state == TS_LOW_VOLTAGE); /* demande consommée */
    s.state = (ts_state_t)99;
    CHECK(ts_step(&s, 12600, false, 0) == TS_NONE);
}

static void test_sleep_chip(void)
{
    ts_chip_t c = {0};
    CHECK(ts_chip_step(&c, true) == TS_CHIP_KEEP && c.retries == 0); /* endormie : rien à faire */
    CHECK(ts_chip_step(&c, false) == TS_CHIP_RETRY && c.retries == 1); /* trouvée éveillée : on la rendort */
    CHECK(ts_chip_step(&c, false) == TS_CHIP_RETRY && c.retries == 2);
    CHECK(ts_chip_step(&c, true) == TS_CHIP_KEEP && c.retries == 0); /* rendormie : le compte repart de zéro */
    for (unsigned i = 1; i <= TS_CHIP_RETRIES; i++) {
        CHECK(ts_chip_step(&c, false) == TS_CHIP_RETRY && c.retries == i);
    }
    CHECK(ts_chip_step(&c, false) == TS_CHIP_GIVE_UP && c.given_up); /* six essais de suite sans effet : en reset */
    CHECK(ts_chip_step(&c, false) == TS_CHIP_KEEP);                  /* rendu une seule fois */
    CHECK(ts_chip_step(&c, true) == TS_CHIP_KEEP && c.given_up);     /* en reset, la broche ne dit plus rien */
}

static void test_host_switch(void)
{
    tn_host_t h;
    tn_host_init(&h, true, true);
    CHECK(!tn_host_switch_due(&h, false, 0) && !tn_host_switch_due(&h, false, 5000)); /* chargeur, rien de branché */
    CHECK(!tn_host_switch_due(&h, true, 10000));                                       /* ordinateur qui arrive */
    CHECK(!tn_host_switch_due(&h, true, 10999));
    CHECK(tn_host_switch_due(&h, true, 11000)); /* présent sans interruption pendant TN_HOST_CONFIRM_MS */
    CHECK(tn_host_switch_due(&h, true, 11005));

    tn_host_init(&h, true, true); /* une absence relance le délai : pas de bascule sur des SOF isolés */
    CHECK(!tn_host_switch_due(&h, true, 0));
    CHECK(!tn_host_switch_due(&h, true, 900));
    CHECK(!tn_host_switch_due(&h, false, 905));
    CHECK(!tn_host_switch_due(&h, true, 910));
    CHECK(!tn_host_switch_due(&h, true, 1909));
    CHECK(tn_host_switch_due(&h, true, 1910));

    tn_host_init(&h, false, true); /* banc : jamais de bascule */
    CHECK(!tn_host_switch_due(&h, true, 0) && !tn_host_switch_due(&h, true, 60000));
    CHECK(!tn_host_switch_due(&h, false, 70000) && !tn_host_switch_due(&h, true, 80000));
    CHECK(!h.present);

    /* Bascule ratée au démarrage précédent : l'ordinateur resté branché ne compte pas (pas de boucle de
     * redémarrages) ; débranché TN_HOST_REARM_MS, un nouveau branchement bascule. */
    tn_host_init(&h, true, false);
    CHECK(!tn_host_switch_due(&h, true, 0) && !tn_host_switch_due(&h, true, 60000));
    CHECK(!tn_host_switch_due(&h, false, 61000));                  /* absence trop courte */
    CHECK(!tn_host_switch_due(&h, false, 61000 + TN_HOST_REARM_MS - 1));
    CHECK(!tn_host_switch_due(&h, true, 67000) && !h.armed);       /* délai reparti de zéro */
    CHECK(!tn_host_switch_due(&h, true, 90000));
    CHECK(!tn_host_switch_due(&h, false, 100000));
    CHECK(!tn_host_switch_due(&h, false, 100000 + TN_HOST_REARM_MS) && h.armed);
    CHECK(!tn_host_switch_due(&h, false, 200000));                 /* déjà réarmé : rien ne change */
    CHECK(!tn_host_switch_due(&h, true, 300000));
    CHECK(tn_host_switch_due(&h, true, 300000 + TN_HOST_CONFIRM_MS));
}

static void test_led(void)
{
    CHECK(tn_led_on(TN_LED_LIVE, 0) && tn_led_on(TN_LED_LIVE, 99) && !tn_led_on(TN_LED_LIVE, 100));
    CHECK(tn_led_on(TN_LED_LIVE, 1000) && tn_led_finished(TN_LED_LIVE, 0));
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

static bool rgb_is(tn_rgb_t c, unsigned r, unsigned g, unsigned b)
{
    return c.r == r && c.g == g && c.b == b;
}

static void test_led_rgb(void)
{
    const unsigned L = 200;
    /* Pont : bleu, éclat de 100 ms toutes les 2 s canal fermé, fixe canal ouvert ; le reste ne compte pas. */
    tn_status_t bridge = {.bridge = true, .capturing = true, .net = TN_LED_UPLOAD};
    CHECK(rgb_is(tn_led_rgb(&bridge, 0, true), 0, 0, L) && rgb_is(tn_led_rgb(&bridge, 99, true), 0, 0, L));
    CHECK(rgb_is(tn_led_rgb(&bridge, 100, true), 0, 0, 0) && rgb_is(tn_led_rgb(&bridge, 1999, true), 0, 0, 0));
    CHECK(rgb_is(tn_led_rgb(&bridge, 2000, true), 0, 0, L));
    bridge.can_open = true;
    CHECK(rgb_is(tn_led_rgb(&bridge, 100, true), 0, 0, L) && rgb_is(tn_led_rgb(&bridge, 1999, true), 0, 0, L));
    CHECK(rgb_is(tn_led_rgb(&bridge, 0, false), 0, 0, 0)); /* LED d'une seule couleur : jamais en mode pont */

    /* Enregistreur : vert, éclat au repos, fixe pendant un trajet ; le canal ouvert ne suffit pas. */
    tn_status_t logger = {.can_open = true};
    CHECK(rgb_is(tn_led_rgb(&logger, 50, true), 0, L, 0) && rgb_is(tn_led_rgb(&logger, 500, true), 0, 0, 0));
    logger.capturing = true;
    CHECK(rgb_is(tn_led_rgb(&logger, 500, true), 0, L, 0));
    CHECK(rgb_is(tn_led_rgb(&logger, 50, false), 0, 0, 0)); /* une seule couleur : rien sans motif réseau */

    /* Réseau, par-dessus : jaune qui clignote sur fond noir, cyan en direct, blanc à la fin, rouge à l'échec. */
    logger.net = TN_LED_SEARCH;
    CHECK(rgb_is(tn_led_rgb(&logger, 0, true), L, L, 0));
    logger.net_elapsed_ms = 500;
    CHECK(rgb_is(tn_led_rgb(&logger, 0, true), 0, 0, 0) && rgb_is(tn_led_rgb(&logger, 0, false), 0, 0, 0));
    logger.net = TN_LED_UPLOAD;
    logger.net_elapsed_ms = 0;
    CHECK(rgb_is(tn_led_rgb(&logger, 700, true), L, L, 0) && rgb_is(tn_led_rgb(&logger, 700, false), L, L, L));
    logger.net_elapsed_ms = 100;
    CHECK(rgb_is(tn_led_rgb(&logger, 700, true), 0, 0, 0));
    logger.net = TN_LED_LIVE;
    logger.net_elapsed_ms = 500; /* hors de l'éclat de tn_led_on : fixe quand même */
    CHECK(rgb_is(tn_led_rgb(&logger, 700, true), 0, L, L));
    logger.capturing = false; /* trajet fini avant que le réseau s'en aperçoive : retour au repos */
    CHECK(rgb_is(tn_led_rgb(&logger, 50, true), 0, L, 0) && rgb_is(tn_led_rgb(&logger, 700, true), 0, 0, 0));
    logger.net = TN_LED_DONE;
    logger.net_elapsed_ms = 4999;
    CHECK(rgb_is(tn_led_rgb(&logger, 700, true), L, L, L));
    logger.net_elapsed_ms = 5000; /* fini : l'état de fond revient sans attendre la tâche réseau */
    CHECK(rgb_is(tn_led_rgb(&logger, 50, true), 0, L, 0) && rgb_is(tn_led_rgb(&logger, 700, true), 0, 0, 0));
    logger.net = TN_LED_FAILED;
    logger.net_elapsed_ms = 0;
    CHECK(rgb_is(tn_led_rgb(&logger, 700, true), L, 0, 0));
    logger.net_elapsed_ms = 200;
    CHECK(rgb_is(tn_led_rgb(&logger, 50, true), 0, 0, 0)); /* entre deux impulsions : noir, pas le vert de fond */
    logger.net_elapsed_ms = 1200;
    CHECK(rgb_is(tn_led_rgb(&logger, 50, true), 0, L, 0));
    logger.net = TN_LED_OFF;
    CHECK(rgb_is(tn_led_rgb(&logger, 50, true), 0, L, 0) && rgb_is(tn_led_rgb(&logger, 50, false), 0, 0, 0));

    /* Archive indisponible : rouge à la place du vert, et le réseau ne le masque pas. */
    tn_status_t fault = {.fault = true, .net = TN_LED_UPLOAD};
    CHECK(rgb_is(tn_led_rgb(&fault, 50, true), L, 0, 0) && rgb_is(tn_led_rgb(&fault, 500, true), 0, 0, 0));
    fault.capturing = true;
    CHECK(rgb_is(tn_led_rgb(&fault, 500, true), L, 0, 0));
}

/* ---- liste d'interrogation au format texte ---- */
static const char PLAN[] = "dcipher-poll 1\n"
                           "etag 0123456789abcdef\n"
                           "version t1\n"
                           "ecu 7E0 7E8 55\n"
                           "timing 50 200\n"
                           "engine 186 0 2 2400\n"
                           "req 01 0C 500\n"
                           "req 22 2806 1000\n"
                           "req 01 5E 500\n"
                           "end 3\n";

/* PLAN où `from` est remplacé par `to`, puis lu. */
static bool parse_with(const char *from, const char *to, tc_poll_plan_t *out)
{
    static char buf[TC_POLL_PLAN_MAX_TEXT];
    const char *at = strstr(PLAN, from);
    if (at == NULL) {
        fprintf(stderr, "motif absent : %s\n", from);
        return true; /* fait échouer le CHECK(!...) appelant */
    }
    size_t head = (size_t)(at - PLAN);
    snprintf(buf, sizeof(buf), "%.*s%s%s", (int)head, PLAN, to, at + strlen(from));
    return tc_poll_plan_parse(buf, strlen(buf), out);
}

static void test_plan_parse(void)
{
    tc_poll_plan_t p;
    memset(&p, 0xAA, sizeof(p));
    CHECK(tc_poll_plan_parse(PLAN, strlen(PLAN), &p));
    CHECK(strcmp(p.etag, "0123456789abcdef") == 0 && strcmp(p.version, "t1") == 0);
    CHECK(p.tx_id == 0x7E0 && p.rx_id == 0x7E8 && p.padded && p.padding == 0x55);
    CHECK(p.min_interval_ms == 50 && p.timeout_ms == 200);
    CHECK(p.engine.can_id == 0x186 && p.engine.first_byte == 0 && p.engine.bytes == 2 && p.engine.min_raw == 2400);
    CHECK(p.count == 3 && p.entries[1].service == 0x22 && p.entries[1].ident == 0x2806 &&
          p.entries[1].period_ms == 1000 && p.entries[2].ident == 0x5E);

    /* Tolérés : fins de ligne Windows, lignes vides, directives inconnues, dernière ligne sans saut, rien après end. */
    static const char LOOSE[] = "\n\r\ndcipher-poll 1\r\netag ABCDEF\r\nversion 2026-11-11.1\r\nfutur 1 2 3\r\n"
                                "  ecu 7DF 7EF -  \r\n\r\ntiming\t100 1000\r\nengine 186 6 2 65535\r\nend 0";
    CHECK(tc_poll_plan_parse(LOOSE, strlen(LOOSE), &p));
    CHECK(strcmp(p.etag, "ABCDEF") == 0 && strcmp(p.version, "2026-11-11.1") == 0);
    CHECK(p.tx_id == 0x7DF && p.rx_id == 0x7EF && !p.padded && p.min_interval_ms == 100 && p.count == 0);
    CHECK(p.engine.first_byte == 6 && p.engine.min_raw == 65535);
    CHECK(tc_poll_plan_parse(PLAN, strlen(PLAN) - 6, &p) == false); /* tronquée avant end */
    CHECK(parse_with("end 3\n", "end 3\ngarbage\n", &p));           /* tout ce qui suit end est ignoré */
    CHECK(parse_with("engine 186 0 2 2400", "engine 200 4 4 4294967295", &p) && p.engine.min_raw == UINT32_MAX);
    CHECK(parse_with("ecu 7E0 7E8 55", "ecu 7E7 7E8 00", &p) && p.padded && p.padding == 0);

    /* Refus : *out reste tel quel. */
    tc_poll_plan_t keep = p;
    static const char *const bad[][2] = {
        {"dcipher-poll 1", "dcipher-poll 2"},
        {"dcipher-poll 1", "dcipher 1"},
        {"dcipher-poll 1", "dcipher-poll 1 x"},
        {"end 3", "end 2"},
        {"end 3", "end 3 4"},
        {"end 3", "end x"},
        {"end 3", "end 49"},
        {"etag 0123456789abcdef\n", ""},
        {"version t1\n", ""},
        {"ecu 7E0 7E8 55\n", ""},
        {"timing 50 200\n", ""},
        {"engine 186 0 2 2400\n", ""},
        {"etag 0123456789abcdef", "etag 0123456789abcdef0"},
        {"etag 0123456789abcdef", "etag xyz"},
        {"etag 0123456789abcdef", "etag a b"},
        {"version t1", "version"},
        {"version t1", "version a b"},
        {"version t1", "version 012345678901234567890123"}, /* 24 caractères : mot trop long */
        {"ecu 7E0 7E8 55", "ecu 7E8 7E8 55"},                /* émission vers une adresse de réponse */
        {"ecu 7E0 7E8 55", "ecu 7DE 7E8 55"},
        {"ecu 7E0 7E8 55", "ecu 7E0 7E0 55"},
        {"ecu 7E0 7E8 55", "ecu 7E0 7F0 55"},
        {"ecu 7E0 7E8 55", "ecu 800 7E8 55"},
        {"ecu 7E0 7E8 55", "ecu 7E0 7E8 100"},
        {"ecu 7E0 7E8 55", "ecu 7E0 7E8"},
        {"ecu 7E0 7E8 55", "ecu 0x7E0 7E8 55"},
        {"ecu 7E0 7E8 55", "ecu -7E0 7E8 55"},
        {"timing 50 200", "timing 49 200"},
        {"timing 50 200", "timing 50 0"},
        {"timing 50 200", "timing 50 65536"},
        {"timing 50 200", "timing 5a 200"},
        {"timing 50 200", "timing 50"},
        {"timing 50 200", "timing 50 99999999999"},
        {"engine 186 0 2 2400", "engine 186 0 0 1"},
        {"engine 186 0 2 2400", "engine 186 0 5 1"},
        {"engine 186 0 2 2400", "engine 186 8 1 1"},
        {"engine 186 0 2 2400", "engine 186 6 3 1"},
        {"engine 186 0 2 2400", "engine 186 0 2 65536"},
        {"engine 186 0 2 2400", "engine 186 0 1 256"},
        {"engine 186 0 2 2400", "engine 800 0 2 1"},
        {"engine 186 0 2 2400", "engine 186 0 2"},
        {"req 01 0C 500", "req 2E 2806 500"}, /* écriture : jamais */
        {"req 01 0C 500", "req 31 0100 500"},
        {"req 01 0C 500", "req 04 00 500"},
        {"req 01 0C 500", "req 01 100 500"}, /* PID sur deux octets */
        {"req 01 0C 500", "req 01 0C 49"},   /* plus court que l'intervalle */
        {"req 01 0C 500", "req 01 0C 65536"},
        {"req 01 0C 500", "req 22 10000 500"},
        {"req 01 0C 500", "req 01 0C"},
        {"req 01 0C 500", "req 1FF 0C 500"},
        {"req 01 0C 500", "req 01 0C 500 aaaaaaaaaaaaaaaaaaaaaaaa"}, /* mot de 24 caractères */
        {"req 01 0C 500", "req 01 0C 500 1 2 3"},                    /* sept mots */
    };
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
        bool ok = parse_with(bad[i][0], bad[i][1], &p);
        if (ok) {
            fprintf(stderr, "accepté à tort : %s\n", bad[i][1]);
        }
        CHECK(!ok);
    }
    CHECK(memcmp(&p, &keep, sizeof(p)) == 0);
    CHECK(!tc_poll_plan_parse("", 0, &p));

    /* Au-delà de 48 requêtes : refusée. */
    static char big[TC_POLL_PLAN_MAX_TEXT * 2];
    size_t n = (size_t)snprintf(big, sizeof(big), "dcipher-poll 1\netag 1\nversion v\necu 7E0 7E8 -\ntiming 50 200\n"
                                                  "engine 186 0 2 2400\n");
    for (unsigned i = 0; i < TC_POLL_MAX; i++) {
        n += (size_t)snprintf(big + n, sizeof(big) - n, "req 22 %04X 1000\n", i);
    }
    snprintf(big + n, sizeof(big) - n, "end %u\n", TC_POLL_MAX);
    CHECK(tc_poll_plan_parse(big, strlen(big), &p) && p.count == TC_POLL_MAX);
    snprintf(big + n, sizeof(big) - n, "req 22 FFFF 1000\nend %u\n", TC_POLL_MAX + 1);
    CHECK(!tc_poll_plan_parse(big, strlen(big), &p));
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
    tc_poll_plan_t plan;
    CHECK(tc_poll_plan_parse(PLAN, strlen(PLAN), &plan));
    tc_poll_t p;
    tc_frame_t out;
    int dropped;
    tc_poll_init(&p, &plan);
    plan.count = 0; /* la liste est copiée : l'originale peut changer */
    tc_poll_reset(&p, 0);
    CHECK(tc_poll_next(&p, 0, &out, &dropped) && dropped == -1);
    CHECK(out.id == 0x7E0 && out.dlc == 8 && out.data[0] == 2 && out.data[1] == 0x01 && out.data[2] == 0x0C &&
          out.data[3] == 0x55 && out.data[7] == 0x55 && allowed(&out));
    CHECK(!tc_poll_next(&p, 10, &out, NULL)); /* une seule requête à la fois */
    tc_frame_t ok = reply("04410C1A2B555555");
    answer(&p, "03410D2A55555555", 20, &dropped); /* pas celle attendue : ignorée */
    CHECK(p.outstanding == 0);
    tc_frame_t other_ecu = ok;
    other_ecu.id = 0x7E9;
    tc_poll_response(&p, &other_ecu, 20, NULL); /* un autre calculateur : ignoré */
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
}

static void test_poll_plan_settings(void)
{
    /* Sans bourrage, vers 0x7DF, réponses de 0x7E9, 100 ms entre deux requêtes, 30 ms pour répondre. */
    tc_poll_plan_t plan;
    CHECK(parse_with("ecu 7E0 7E8 55\ntiming 50 200", "ecu 7DF 7E9 -\ntiming 100 30", &plan));
    tc_poll_t p;
    tc_frame_t out;
    tc_poll_init(&p, &plan);
    tc_poll_reset(&p, 0);
    CHECK(tc_poll_next(&p, 0, &out, NULL) && out.id == 0x7DF && out.dlc == 3 && out.data[3] == 0 && allowed(&out));
    tc_frame_t from_e8 = reply("04410C1A2B");
    tc_poll_response(&p, &from_e8, 5, NULL);
    CHECK(p.outstanding == 0); /* 0x7E8 n'est plus le calculateur interrogé */
    tc_frame_t from_e9 = reply("04410C1A2B");
    from_e9.id = 0x7E9;
    from_e9.dlc = 5;
    tc_poll_response(&p, &from_e9, 5, NULL);
    CHECK(p.answers == 1);
    CHECK(!tc_poll_next(&p, 99, &out, NULL) && tc_poll_next(&p, 100, &out, NULL) && out.dlc == 4);
    tc_frame_t short_reply = reply("0362");
    short_reply.id = 0x7E9;
    short_reply.dlc = 2;
    tc_poll_response(&p, &short_reply, 110, NULL); /* trop courte : ignorée */
    CHECK(p.outstanding == 1 && !tc_poll_next(&p, 129, &out, NULL) && p.timeouts == 0);
    tc_poll_next(&p, 130, &out, NULL); /* 30 ms sans réponse : compté */
    CHECK(p.timeouts == 1);

    /* Liste bricolée hors du lecteur : bornée quand même. */
    plan.count = 999;
    plan.min_interval_ms = 0;
    tc_poll_init(&p, &plan);
    CHECK(p.plan.count == TC_POLL_MAX && p.plan.min_interval_ms == TC_POLL_MIN_INTERVAL_MS);
}

static void test_generated_tables(void)
{
    tc_poll_plan_t plan;
    static const char text[] = TC_POLL_PLAN_DEFAULT;
    CHECK(sizeof(text) <= TC_POLL_PLAN_MAX_TEXT && tc_poll_plan_parse(text, strlen(text), &plan));
    CHECK(plan.count > 0 && plan.engine.can_id == 0x186);
    tc_poll_t p;
    tc_frame_t out;
    tc_poll_init(&p, &plan);
    tc_poll_reset(&p, 0);
    uint64_t now = 0;
    for (size_t i = 0; i < p.plan.count; i++, now += 250) {
        CHECK(tc_poll_next(&p, now, &out, NULL) && allowed(&out)); /* chaque requête passe la garde du pont */
    }
}

int main(void)
{
    test_encoding();
    test_captures();
    test_engine_gate();
    test_time_anchor();
    test_plan_parse();
    test_poll();
    test_poll_plan_settings();
    test_generated_tables();
    test_pick_network();
    test_net_decisions();
    test_parse_time();
    test_hotspot_decisions();
    test_reset_reason();
    test_archive_ack();
    test_led();
    test_led_rgb();
    test_host_switch();
    test_sleep_voltage();
    test_sleep_states();
    test_sleep_chip();
    printf("%d vérifications, %d échec(s)\n", checks, failures);
    return failures ? 1 : 0;
}
