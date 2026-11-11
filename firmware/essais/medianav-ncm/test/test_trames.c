/* Tests hôte de l'analyse des trames de la sonde NCM (main/trames.c), sans ESP-IDF. */
#include "trames.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failures;

#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        if (!(cond)) {                                                                                                 \
            fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #cond);                                                 \
            failures++;                                                                                                \
        }                                                                                                              \
    } while (0)

static const uint8_t HOST_MAC[6] = {0x00, 0x1e, 0xb2, 0x11, 0x22, 0x33};

static uint32_t ip4(uint8_t a, uint8_t b, uint8_t c, uint8_t d)
{
    uint8_t raw[4] = {a, b, c, d};
    uint32_t ip;
    memcpy(&ip, raw, 4);
    return ip;
}

static size_t ether(uint8_t *f, uint16_t type)
{
    memset(f, 0xff, 6);
    memcpy(f + 6, HOST_MAC, 6);
    f[12] = (uint8_t)(type >> 8);
    f[13] = (uint8_t)type;
    return 14;
}

/* En-tête IPv4 de 20 octets, puis `l4len` octets de couche 4 déjà écrits par l'appelant. */
static size_t ipv4(uint8_t *f, uint8_t proto, uint32_t src, size_t l4len)
{
    size_t n = ether(f, 0x0800);
    uint8_t *ip = f + n;
    memset(ip, 0, 20);
    ip[0] = 0x45;
    ip[9] = proto;
    memcpy(ip + 12, &src, 4);
    return n + 20 + l4len;
}

static size_t udp(uint8_t *f, uint32_t src, uint16_t dport, const uint8_t *payload, size_t len)
{
    uint8_t *l4 = f + 14 + 20;
    memset(l4, 0, 8);
    l4[2] = (uint8_t)(dport >> 8);
    l4[3] = (uint8_t)dport;
    memcpy(l4 + 8, payload, len);
    return ipv4(f, 17, src, 8 + len);
}

/* Message BOOTP d'un client avec les options données (sans l'option de fin, ajoutée ici). */
static size_t dhcp(uint8_t *b, const uint8_t *options, size_t len)
{
    memset(b, 0, 240);
    b[0] = 1;
    static const uint8_t cookie[4] = {99, 130, 83, 99};
    memcpy(b + 236, cookie, 4);
    memcpy(b + 240, options, len);
    b[240 + len] = 255;
    return 241 + len;
}

static void test_arp_note_l_hote(void)
{
    session_t s = {0};
    uint8_t f[64] = {0};
    size_t n = ether(f, 0x0806);
    uint32_t sender = ip4(169, 254, 10, 20);
    memcpy(f + 28, &sender, 4);
    trames_note(&s, f, (uint16_t)(n + 28), 1234);
    CHECK(s.rx_frames == 1 && s.rx_bytes == n + 28 && s.t_rx == 1234);
    CHECK(s.arp == 1 && s.n_src == 1 && s.src_ip[0] == sender);
    CHECK(memcmp(s.host_mac, HOST_MAC, 6) == 0);
    trames_note(&s, f, (uint16_t)(n + 28), 9999);
    CHECK(s.t_rx == 1234 && s.n_src == 1); /* première occurrence gardée, adresse non doublée */
}

static void test_dhcp_discover_puis_request(void)
{
    session_t s = {0};
    uint8_t f[600], b[400];
    static const uint8_t discover[] = {53, 1, 1, 12, 9, 'W', 'i', 'n', 'd', 'o', 'w', 's', 'C', 'E',
                                       60, 8, 'M', 'S', 'F', 'T', ' ', '5', '.', '0', 55, 4, 1, 3, 6, 15, 0};
    size_t n = udp(f, 0, 67, b, dhcp(b, discover, sizeof(discover)));
    trames_note(&s, f, (uint16_t)n, 50);
    CHECK(s.ipv4 == 1 && s.udp == 1 && s.n_udp == 1 && s.udp_port[0] == 67);
    CHECK(s.n_src == 0); /* 0.0.0.0 n'est pas une adresse de l'hôte */
    CHECK(s.dhcp_discover == 1 && s.t_dhcp == 50);
    CHECK(strcmp(s.hostname, "WindowsCE") == 0 && strcmp(s.vendor, "MSFT 5.0") == 0);
    CHECK(s.n_params == 4 && s.params[0] == 1 && s.params[3] == 15);
    static const uint8_t request[] = {53, 1, 3};
    n = udp(f, 0, 67, b, dhcp(b, request, sizeof(request)));
    trames_note(&s, f, (uint16_t)n, 80);
    static const uint8_t inform[] = {53, 1, 8};
    n = udp(f, ip4(192, 168, 77, 2), 67, b, dhcp(b, inform, sizeof(inform)));
    trames_note(&s, f, (uint16_t)n, 90);
    CHECK(s.dhcp_request == 1 && s.dhcp_other == 1 && s.t_dhcp == 50);
    CHECK(s.n_src == 1 && s.src_ip[0] == ip4(192, 168, 77, 2));
}

static void test_dhcp_mal_forme_ignore_ou_tronque(void)
{
    session_t s = {0};
    uint8_t f[600], b[400];
    static const uint8_t opts[] = {53, 1, 1};
    size_t len = dhcp(b, opts, sizeof(opts));
    b[236] = 0; /* mauvais cookie : pas du DHCP */
    trames_note(&s, f, (uint16_t)udp(f, 0, 67, b, len), 10);
    CHECK(s.t_dhcp == 0 && s.dhcp_discover == 0 && s.dhcp_other == 0);
    trames_note(&s, f, (uint16_t)udp(f, 0, 67, b, 100), 10); /* trop court pour BOOTP */
    CHECK(s.t_dhcp == 0);
    static const uint8_t cut[] = {53, 1, 1, 12, 200, 'x'}; /* longueur annoncée au-delà de la trame */
    len = dhcp(b, cut, sizeof(cut)) - 1;                   /* sans l'option de fin */
    trames_note(&s, f, (uint16_t)udp(f, 0, 67, b, len), 20);
    CHECK(s.dhcp_discover == 1 && s.hostname[0] == 0);
    static const uint8_t end_early[] = {0, 0, 53};      /* bourrage puis option sans longueur */
    len = dhcp(b, end_early, sizeof(end_early)) - 1;
    trames_note(&s, f, (uint16_t)udp(f, 0, 67, b, len), 30);
    CHECK(s.dhcp_other == 1);
    static const uint8_t no_type[] = {53, 0, 12, 2, 0x01, 'A'}; /* type vide, nom non imprimable */
    trames_note(&s, f, (uint16_t)udp(f, 0, 67, b, dhcp(b, no_type, sizeof(no_type))), 40);
    CHECK(s.dhcp_other == 2 && strcmp(s.hostname, "?A") == 0);
    static const uint8_t unterminated[] = {53, 1, 3}; /* options jusqu'au bout de la trame, sans fin */
    trames_note(&s, f, (uint16_t)udp(f, 0, 67, b, dhcp(b, unterminated, sizeof(unterminated)) - 1), 50);
    CHECK(s.dhcp_request == 1);
    len = dhcp(b, opts, sizeof(opts));
    b[0] = 2; /* réponse d'un serveur, pas une requête de l'hôte */
    trames_note(&s, f, (uint16_t)udp(f, 0, 67, b, len), 60);
    CHECK(s.dhcp_discover == 1 && s.dhcp_request == 1 && s.dhcp_other == 2);
}

static void test_dhcp_parametres_plafonnes(void)
{
    session_t s = {0};
    uint8_t f[600], b[400], opts[2 + 30];
    opts[0] = 55;
    opts[1] = 30;
    for (uint8_t i = 0; i < 30; i++) {
        opts[2 + i] = (uint8_t)(i + 1);
    }
    trames_note(&s, f, (uint16_t)udp(f, 0, 67, b, dhcp(b, opts, sizeof(opts))), 1);
    CHECK(s.n_params == sizeof(s.params) && s.params[19] == 20);
    trames_note(&s, f, (uint16_t)ipv4(f, 17, ip4(10, 0, 0, 9), 4), 1); /* UDP tronqué : pas de port */
    CHECK(s.udp == 1 && s.other_ip == 1);
}

static void test_protocoles_et_plafonds(void)
{
    session_t s = {0};
    uint8_t f[128] = {0};
    uint8_t *l4 = f + 34;
    for (int port = 1; port <= 10; port++) {
        l4[2] = 0;
        l4[3] = (uint8_t)port;
        trames_note(&s, f, (uint16_t)ipv4(f, 6, ip4(10, 0, 0, (uint8_t)port), 20), 1);
    }
    CHECK(s.tcp == 10 && s.n_tcp == TRAMES_MAX_PORTS && s.n_src == TRAMES_MAX_IPS);
    trames_note(&s, f, (uint16_t)ipv4(f, 1, ip4(10, 0, 0, 1), 8), 1);
    trames_note(&s, f, (uint16_t)ipv4(f, 2, ip4(10, 0, 0, 1), 8), 1); /* IGMP */
    trames_note(&s, f, (uint16_t)ipv4(f, 6, ip4(10, 0, 0, 1), 2), 1); /* TCP tronqué */
    CHECK(s.icmp == 1 && s.other_ip == 2 && s.tcp == 10);
    for (int port = 1; port <= 10; port++) {
        static const uint8_t none[1];
        trames_note(&s, f, (uint16_t)udp(f, ip4(10, 0, 0, 1), (uint16_t)(1000 + port), none, 0), 1);
    }
    CHECK(s.udp == 10 && s.n_udp == TRAMES_MAX_PORTS);
    size_t n = ether(f, 0x86DD);
    trames_note(&s, f, (uint16_t)(n + 40), 1);
    n = ether(f, 0x88CC); /* LLDP */
    trames_note(&s, f, (uint16_t)(n + 10), 1);
    trames_note(&s, f, 10, 1); /* plus court qu'un en-tête Ethernet */
    n = ether(f, 0x0806);
    trames_note(&s, f, (uint16_t)(n + 4), 1); /* ARP trop court pour l'adresse */
    n = ether(f, 0x0800);
    trames_note(&s, f, (uint16_t)(n + 10), 1); /* IPv4 trop court */
    CHECK(s.ipv6 == 1 && s.other_eth == 3 && s.arp == 1);
    f[14] = 0x4f; /* IHL de 60 octets, au-delà de la trame */
    trames_note(&s, f, 40, 1);
    f[14] = 0x41; /* IHL de 4 octets : invalide */
    trames_note(&s, f, 40, 1);
    CHECK(s.other_ip == 4);
}

static void test_texte_tronque_et_nettoye(void)
{
    char out[5];
    trames_copy_text(out, sizeof(out), (const uint8_t *)"abc\x7f" "defg", 8);
    CHECK(strcmp(out, "abc?") == 0);
    trames_copy_text(out, sizeof(out), (const uint8_t *)"", 0);
    CHECK(out[0] == 0);
}

static void test_verdict_suit_l_etape_atteinte(void)
{
    session_t s = {0};
    const char *steps[7];
    steps[0] = trames_verdict(&s);
    s.n_attach = 1;
    steps[1] = trames_verdict(&s);
    s.n_netinit = 1;
    steps[2] = trames_verdict(&s);
    s.rx_frames = 3;
    steps[3] = trames_verdict(&s);
    s.dhcp_request = 1;
    steps[4] = trames_verdict(&s);
    s.lease_ip = ip4(192, 168, 77, 2);
    steps[5] = trames_verdict(&s);
    s.ping_recv = 1;
    steps[6] = trames_verdict(&s);
    for (int i = 0; i < 7; i++) {
        CHECK(steps[i] != NULL && strlen(steps[i]) > 10);
        for (int j = 0; j < i; j++) {
            CHECK(strcmp(steps[i], steps[j]) != 0);
        }
    }
    CHECK(strstr(steps[0], "no USB host") != NULL && strstr(steps[6], "works") != NULL);
    session_t discover = {.dhcp_discover = 1};
    CHECK(strcmp(trames_verdict(&discover), steps[4]) == 0);
}

int main(void)
{
    test_arp_note_l_hote();
    test_dhcp_discover_puis_request();
    test_dhcp_mal_forme_ignore_ou_tronque();
    test_dhcp_parametres_plafonnes();
    test_protocoles_et_plafonds();
    test_texte_tronque_et_nettoye();
    test_verdict_suit_l_etape_atteinte();
    if (failures) {
        fprintf(stderr, "%d échec(s)\n", failures);
        return EXIT_FAILURE;
    }
    puts("test_trames : OK");
    return EXIT_SUCCESS;
}
