/* Journal d'une session de la sonde NCM et analyse des trames reçues de l'hôte. C pur : testé sur le PC (test/). */
#pragma once

#include <stdint.h>

#define TRAMES_RECORD_VERSION 1
#define TRAMES_MAX_IPS 4
#define TRAMES_MAX_PORTS 8
#define TRAMES_N_PROBE 6

enum { PORT_UNTRIED = 0, PORT_OPEN, PORT_REFUSED, PORT_SILENT };

/* Une mise sous tension. Instants en ms depuis le démarrage, 0 = jamais ; adresses IP dans l'ordre du réseau.
 * Gardée telle quelle en NVS : changer la structure impose d'incrémenter TRAMES_RECORD_VERSION. */
typedef struct {
    uint32_t version;
    uint32_t boot;
    uint32_t last_ms;
    uint32_t t_attach, t_netinit, t_rx, t_dhcp, t_lease, t_ping;
    uint16_t n_attach, n_detach, n_suspend, n_resume, n_netinit;
    uint32_t rx_frames, rx_bytes, rx_nomem, tx_fail;
    uint32_t arp, ipv4, ipv6, other_eth;
    uint32_t udp, tcp, icmp, other_ip;
    uint32_t dhcp_discover, dhcp_request, dhcp_other;
    uint8_t host_mac[6];
    uint8_t n_src, n_udp, n_tcp, n_params;
    uint32_t src_ip[TRAMES_MAX_IPS];
    uint16_t udp_port[TRAMES_MAX_PORTS];
    uint16_t tcp_port[TRAMES_MAX_PORTS];
    uint32_t lease_ip;
    char hostname[24];
    char vendor[32];
    uint8_t params[20];
    uint16_t ping_sent, ping_recv, ping_rtt_ms;
    uint8_t port_state[TRAMES_N_PROBE];
} session_t;

/* Compte une trame Ethernet venue de l'hôte ; `now_ms` (non nul) date les premières occurrences. */
void trames_note(session_t *s, const uint8_t *frame, uint16_t len, uint32_t now_ms);

/* Copie un texte reçu en ne gardant que l'ASCII imprimable, tronqué à `cap - 1` caractères. */
void trames_copy_text(char *dst, uint32_t cap, const uint8_t *src, uint32_t len);

/* Ce que la session établit, en une phrase (anglais : texte affiché). */
const char *trames_verdict(const session_t *s);
