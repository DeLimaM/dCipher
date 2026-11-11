/* Analyse des trames reçues de l'hôte : ARP, IPv4 (UDP, TCP, ICMP), IPv6, requêtes DHCP. Rien n'est renvoyé d'ici. */
#include "trames.h"

#include <string.h>

static void add_ip(session_t *s, const uint8_t *p)
{
    uint32_t ip;
    memcpy(&ip, p, 4);
    if (ip == 0) {
        return; /* 0.0.0.0 : client DHCP sans adresse */
    }
    for (int i = 0; i < s->n_src; i++) {
        if (s->src_ip[i] == ip) {
            return;
        }
    }
    if (s->n_src < TRAMES_MAX_IPS) {
        s->src_ip[s->n_src++] = ip;
    }
}

static void add_port(uint16_t *ports, uint8_t *n, uint16_t port)
{
    for (int i = 0; i < *n; i++) {
        if (ports[i] == port) {
            return;
        }
    }
    if (*n < TRAMES_MAX_PORTS) {
        ports[(*n)++] = port;
    }
}

static uint16_t be16(const uint8_t *p)
{
    return (uint16_t)(p[0] << 8 | p[1]);
}

void trames_copy_text(char *dst, uint32_t cap, const uint8_t *src, uint32_t len)
{
    uint32_t n = len < cap - 1 ? len : cap - 1;
    for (uint32_t i = 0; i < n; i++) {
        dst[i] = (src[i] >= 0x20 && src[i] < 0x7f) ? (char)src[i] : '?';
    }
    dst[n] = 0;
}

/* Requête d'un client DHCP : type (option 53), nom (12), fournisseur (60), paramètres demandés (55). */
static void note_dhcp(session_t *s, const uint8_t *b, uint32_t n, uint32_t now_ms)
{
    static const uint8_t cookie[4] = {99, 130, 83, 99};
    if (n < 240 || b[0] != 1 || memcmp(b + 236, cookie, 4) != 0) {
        return;
    }
    if (!s->t_dhcp) {
        s->t_dhcp = now_ms;
    }
    int type = 0;
    for (uint32_t i = 240; i < n;) {
        uint8_t code = b[i++];
        if (code == 0) {
            continue;
        }
        if (code == 255 || i >= n) {
            break;
        }
        uint8_t len = b[i++];
        if (i + len > n) {
            break; /* option tronquée : on s'arrête là */
        }
        const uint8_t *v = b + i;
        if (code == 53 && len >= 1) {
            type = v[0];
        } else if (code == 12) {
            trames_copy_text(s->hostname, sizeof(s->hostname), v, len);
        } else if (code == 60) {
            trames_copy_text(s->vendor, sizeof(s->vendor), v, len);
        } else if (code == 55) {
            s->n_params = (uint8_t)(len < sizeof(s->params) ? len : sizeof(s->params));
            memcpy(s->params, v, s->n_params);
        }
        i += len;
    }
    if (type == 1) {
        s->dhcp_discover++;
    } else if (type == 3) {
        s->dhcp_request++;
    } else {
        s->dhcp_other++;
    }
}

static void note_ipv4(session_t *s, const uint8_t *ip, uint32_t len, uint32_t now_ms)
{
    s->ipv4++;
    uint32_t ihl = (uint32_t)(ip[0] & 0x0F) * 4;
    add_ip(s, ip + 12);
    if (ihl < 20 || ihl > len) {
        s->other_ip++;
        return;
    }
    const uint8_t *l4 = ip + ihl;
    uint32_t l4len = len - ihl;
    if (ip[9] == 1) {
        s->icmp++;
    } else if (ip[9] == 6 && l4len >= 4) {
        s->tcp++;
        add_port(s->tcp_port, &s->n_tcp, be16(l4 + 2));
    } else if (ip[9] == 17 && l4len >= 8) {
        s->udp++;
        uint16_t dport = be16(l4 + 2);
        add_port(s->udp_port, &s->n_udp, dport);
        if (dport == 67) {
            note_dhcp(s, l4 + 8, l4len - 8, now_ms);
        }
    } else {
        s->other_ip++;
    }
}

void trames_note(session_t *s, const uint8_t *f, uint16_t len, uint32_t now_ms)
{
    s->rx_frames++;
    s->rx_bytes += len;
    if (!s->t_rx) {
        s->t_rx = now_ms;
    }
    if (len < 14) {
        s->other_eth++;
        return;
    }
    static const uint8_t zero[6];
    if (memcmp(s->host_mac, zero, 6) == 0) {
        memcpy(s->host_mac, f + 6, 6);
    }
    uint16_t type = be16(f + 12);
    if (type == 0x0806) {
        s->arp++;
        if (len >= 42) {
            add_ip(s, f + 28); /* adresse de l'émetteur de l'ARP */
        }
    } else if (type == 0x86DD) {
        s->ipv6++;
    } else if (type == 0x0800 && len >= 34) {
        note_ipv4(s, f + 14, (uint32_t)len - 14, now_ms);
    } else {
        s->other_eth++;
    }
}

const char *trames_verdict(const session_t *s)
{
    if (s->ping_recv) {
        return "the host answers in IP over USB: the network link works";
    }
    if (s->lease_ip) {
        return "the host took an address but did not answer the ping";
    }
    if (s->dhcp_discover || s->dhcp_request) {
        return "the host asked for an address but did not take it";
    }
    if (s->rx_frames) {
        return "the host sends frames but never asked for an address (see source IPs)";
    }
    if (s->n_netinit) {
        return "the host set up the NCM interface but sent nothing";
    }
    if (s->n_attach) {
        return "the host configured the USB device but did not use the network interface";
    }
    return "no USB host configured the device";
}
