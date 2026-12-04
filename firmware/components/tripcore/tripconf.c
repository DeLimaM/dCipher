#include "tripconf.h"

#include <string.h>

#define CFG_MAX_WORDS 3
/* The longest word: the Tailscale key, TCFG_KEY_SIZE - 1 bytes in hexadecimal. */
#define CFG_WORD_MAX (2u * (TCFG_KEY_SIZE - 1u) + 1u)

typedef struct {
    char word[CFG_MAX_WORDS][CFG_WORD_MAX];
    int count;
} cfg_line_t;

/* Words of a line, separated by spaces. False if a word or their number overflows. */
static bool split(const char *p, size_t len, cfg_line_t *l)
{
    l->count = 0;
    size_t i = 0;
    while (i < len) {
        while (i < len && (p[i] == ' ' || p[i] == '\r' || p[i] == '\t')) {
            i++;
        }
        size_t start = i;
        while (i < len && p[i] != ' ' && p[i] != '\r' && p[i] != '\t') {
            i++;
        }
        size_t n = i - start;
        if (n == 0) {
            break;
        }
        if (l->count == CFG_MAX_WORDS || n >= CFG_WORD_MAX) {
            return false;
        }
        memcpy(l->word[l->count], p + start, n);
        l->word[l->count][n] = '\0';
        l->count++;
    }
    return true;
}

static int nibble(char c)
{
    if (c >= '0' && c <= '9') {
        return c - '0';
    }
    if (c >= 'a' && c <= 'f') {
        return c - 'a' + 10;
    }
    if (c >= 'A' && c <= 'F') {
        return c - 'A' + 10;
    }
    return -1;
}

/* Hexadecimal word to a string of `min` to `max` bytes, without a zero byte. */
static bool unhex(const char *w, char *out, size_t min, size_t max)
{
    size_t n = strlen(w);
    if (n % 2 != 0 || n / 2 < min || n / 2 > max) {
        return false;
    }
    for (size_t i = 0; i < n / 2; i++) {
        int hi = nibble(w[2 * i]), lo = nibble(w[2 * i + 1]);
        if (hi < 0 || lo < 0 || (hi | lo) == 0) {
            return false;
        }
        out[i] = (char)(hi << 4 | lo);
    }
    out[n / 2] = '\0';
    return true;
}

/* Hexadecimal word to exactly `size` bytes, zeros allowed. */
static bool unhex_bytes(const char *w, uint8_t *out, size_t size)
{
    if (strlen(w) != 2u * size) {
        return false;
    }
    for (size_t i = 0; i < size; i++) {
        int hi = nibble(w[2 * i]), lo = nibble(w[2 * i + 1]);
        if (hi < 0 || lo < 0) {
            return false;
        }
        out[i] = (uint8_t)(hi << 4 | lo);
    }
    return true;
}

/* SSID 1 to 32 bytes; WPA passphrase 8 to 63 characters, or a 64-digit key. */
static bool network(const cfg_line_t *l, tcfg_network_t *net)
{
    return l->count == 3 && unhex(l->word[1], net->ssid, 1, TN_SSID_SIZE - 1) &&
           unhex(l->word[2], net->pass, 8, TCFG_PASS_SIZE - 1);
}

static bool tailnet(const cfg_line_t *l, tcfg_t *c)
{
    return l->count == 3 && unhex(l->word[1], c->ts_url, 8, TCFG_URL_SIZE - 1) &&
           strncmp(c->ts_url, "http://", 7) == 0 && unhex(l->word[2], c->ts_key, 1, TCFG_KEY_SIZE - 1);
}

static bool etag(const cfg_line_t *l, tcfg_t *c)
{
    if (l->count != 2 || strlen(l->word[1]) != TCFG_ETAG_SIZE - 1) {
        return false;
    }
    size_t n = TCFG_ETAG_SIZE - 1;
    for (size_t i = 0; i < n; i++) {
        if (nibble(l->word[1][i]) < 0) {
            return false;
        }
    }
    memcpy(c->etag, l->word[1], n + 1);
    return true;
}

enum { SEEN_ETAG = 1, SEEN_HOTSPOT = 2, SEEN_TAILNET = 4 };

static bool directive(const cfg_line_t *l, tcfg_t *c, unsigned *seen)
{
    const char *key = l->word[0];
    if (strcmp(key, "etag") == 0) {
        *seen |= SEEN_ETAG;
        return etag(l, c);
    }
    if (strcmp(key, "wifi") == 0) {
        return c->net_count < TN_MAX_NETWORKS && network(l, &c->net[c->net_count++]);
    }
    if (strcmp(key, "hotspot") == 0) {
        *seen |= SEEN_HOTSPOT;
        return network(l, &c->hotspot);
    }
    if (strcmp(key, "tailnet") == 0) {
        *seen |= SEEN_TAILNET;
        return tailnet(l, c);
    }
    if (strcmp(key, "medianav") == 0) {
        c->has_medianav = l->count == 3 && unhex_bytes(l->word[1], c->medianav_mac, TCFG_MAC_SIZE) &&
                          unhex_bytes(l->word[2], c->medianav_secret, TCFG_SECRET_SIZE);
        return c->has_medianav;
    }
    if (strcmp(key, "poll") == 0) {
        if (l->count != 2 || (strcmp(l->word[1], "0") != 0 && strcmp(l->word[1], "1") != 0)) {
            return false;
        }
        c->poll = l->word[1][0] == '1' ? TCFG_POLL_ON : TCFG_POLL_OFF;
    }
    return true; /* unknown directive: added by a newer NAS, no effect here */
}

static bool finish(const cfg_line_t *l, const tcfg_t *c, unsigned seen)
{
    bool both = (seen & (SEEN_HOTSPOT | SEEN_TAILNET)) == (SEEN_HOTSPOT | SEEN_TAILNET);
    bool neither = (seen & (SEEN_HOTSPOT | SEEN_TAILNET)) == 0;
    return l->count == 2 && strlen(l->word[1]) == 1 && l->word[1][0] >= '0' && (size_t)(l->word[1][0] - '0') == c->net_count &&
           (seen & SEEN_ETAG) && (both || neither);
}

bool tcfg_parse(const char *text, size_t len, tcfg_t *out)
{
    static tcfg_t c;
    static cfg_line_t l;
    if (len > TCFG_MAX_TEXT) {
        return false;
    }
    memset(&c, 0, sizeof(c));
    unsigned seen = 0;
    bool started = false;
    size_t pos = 0;
    while (pos < len) {
        const char *nl = memchr(text + pos, '\n', len - pos);
        size_t n = nl != NULL ? (size_t)(nl - (text + pos)) : len - pos;
        if (!split(text + pos, n, &l)) {
            return false;
        }
        pos += n + 1;
        if (l.count == 0) {
            continue;
        }
        if (!started) {
            if (l.count != 2 || strcmp(l.word[0], "dcipher-config") != 0 || strcmp(l.word[1], "1") != 0) {
                return false;
            }
            started = true;
        } else if (strcmp(l.word[0], "end") == 0) {
            if (!finish(&l, &c, seen)) {
                return false;
            }
            c.has_hotspot = (seen & SEEN_HOTSPOT) != 0;
            *out = c;
            return true;
        } else if (!directive(&l, &c, &seen)) {
            return false;
        }
    }
    return false; /* no "end" line: truncated */
}

size_t tcfg_merge_networks(tcfg_network_t *dst, size_t count, const tcfg_network_t *add, size_t add_count)
{
    for (size_t i = 0; i < add_count && count < TN_MAX_NETWORKS; i++) {
        bool known = false;
        for (size_t j = 0; j < count && !known; j++) {
            known = strcmp(dst[j].ssid, add[i].ssid) == 0;
        }
        if (!known) {
            dst[count++] = add[i];
        }
    }
    return count;
}

size_t tcfg_link_list(const tcfg_network_t *net, size_t count, const tcfg_network_t *hotspot,
                      const tcfg_network_t **out)
{
    size_t n = 0;
    for (size_t i = 0; i < count && n < TN_MAX_NETWORKS; i++) {
        if (net[i].ssid[0] != '\0') {
            out[n++] = &net[i];
        }
    }
    bool listed = hotspot == NULL || hotspot->ssid[0] == '\0';
    for (size_t i = 0; i < n && !listed; i++) {
        listed = strcmp(out[i]->ssid, hotspot->ssid) == 0;
    }
    if (!listed) {
        out[n++] = hotspot;
    }
    return n;
}

bool tcfg_poll_allowed(bool provisioned, tcfg_poll_t nas)
{
    return provisioned && nas != TCFG_POLL_OFF;
}

tcfg_restart_t tcfg_restart_check(const char *applied, const char *stored, const char *retried)
{
    if (stored[0] == '\0' || strcmp(stored, applied) == 0) {
        return TCFG_RESTART_NONE;
    }
    if (strcmp(stored, retried) == 0) {
        return TCFG_RESTART_STUCK;
    }
    return TCFG_RESTART_NOW;
}
