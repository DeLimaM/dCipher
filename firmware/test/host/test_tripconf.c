/* Host tests of the settings served by the NAS: text format, bounds, merge with the provisioned settings. */
#include "tripconf.h"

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

/* "Home 2" / "password1"; "iPhone de M" / "hotspot-pass"; http://100.1.2.3:30131 / tskey-abc */
#define HOME2 "wifi 486f6d652032 70617373776f726431\n"
#define HOTSPOT "hotspot 6950686f6e652064652d4d 686f7473706f742d70617373\n"
#define TAILNET "tailnet 687474703a2f2f3130302e312e322e333a3330313331 74736b65792d616263\n"
#define ETAG "etag 0123456789ABCdef\n"
/* a4:cb:8f:00:cf:4c, a secret holding zero bytes */
#define SECRET "00112233445566778899aabbccddeeff000102030405060708090a0b0c0d0e0f"
#define MEDIANAV "medianav a4cB8f00cf4c " SECRET "\n"

static bool parse(const char *text, tcfg_t *out)
{
    return tcfg_parse(text, strlen(text), out);
}

static void test_parse(void)
{
    tcfg_t c;
    static const char FULL[] = "dcipher-config 1\n" ETAG HOME2 HOTSPOT TAILNET "poll 1\nfuture x y\nend 1\n";
    CHECK(parse(FULL, &c));
    CHECK(strcmp(c.etag, "0123456789ABCdef") == 0 && c.net_count == 1);
    CHECK(strcmp(c.net[0].ssid, "Home 2") == 0 && strcmp(c.net[0].pass, "password1") == 0);
    CHECK(c.has_hotspot && strcmp(c.hotspot.ssid, "iPhone de-M") == 0 && strcmp(c.hotspot.pass, "hotspot-pass") == 0);
    CHECK(strcmp(c.ts_url, "http://100.1.2.3:30131") == 0 && strcmp(c.ts_key, "tskey-abc") == 0);
    CHECK(c.poll == TCFG_POLL_ON);
    CHECK(!c.has_medianav);
    CHECK(parse("dcipher-config 1\n" ETAG MEDIANAV "end 0\n", &c) && c.has_medianav);
    CHECK(c.medianav_mac[0] == 0xA4 && c.medianav_mac[1] == 0xCB && c.medianav_mac[3] == 0 && c.medianav_mac[5] == 0x4C);
    CHECK(c.medianav_secret[0] == 0 && c.medianav_secret[15] == 0xFF && c.medianav_secret[31] == 0x0F);

    /* Minimal: no network, no hotspot, polling left to the provisioning. CRLF and blank lines accepted. */
    CHECK(parse("\r\ndcipher-config 1\r\n\r\n" ETAG "end 0\r\n", &c));
    CHECK(c.net_count == 0 && !c.has_hotspot && c.poll == TCFG_POLL_UNSET);
    CHECK(parse("dcipher-config 1\n" ETAG "poll 0\nend 0", &c) && c.poll == TCFG_POLL_OFF);

    /* Four networks at most. */
    CHECK(parse("dcipher-config 1\n" ETAG HOME2 HOME2 HOME2 HOME2 "end 4\n", &c) && c.net_count == 4);
    CHECK(!parse("dcipher-config 1\n" ETAG HOME2 HOME2 HOME2 HOME2 HOME2 "end 5\n", &c));
}

static void test_refused(void)
{
    tcfg_t c = {.net_count = 7};
    static const char *const BAD[] = {
        "",
        "dcipher-config 2\n" ETAG "end 0\n",                       /* unknown format version */
        "dcipher-poll 1\n" ETAG "end 0\n",                         /* another document */
        "dcipher-config 1\n" ETAG,                                 /* truncated: no end */
        "dcipher-config 1\nend 0\n",                               /* no etag */
        "dcipher-config 1\netag 0123\nend 0\n",                    /* short etag */
        "dcipher-config 1\netag 0123456789abcdeg\nend 0\n",        /* not hexadecimal */
        "dcipher-config 1\netag\nend 0\n",                         /* etag without value */
        "dcipher-config 1\n" ETAG HOME2 "end 0\n",                 /* count differs */
        "dcipher-config 1\n" ETAG "end\n",                         /* end without count */
        "dcipher-config 1\n" ETAG "end x\n",                       /* count not a digit */
        "dcipher-config 1\n" ETAG "end 10\n",                      /* count not a single digit */
        "dcipher-config 1\n" ETAG HOTSPOT "end 0\n",               /* hotspot without tailnet */
        "dcipher-config 1\n" ETAG TAILNET "end 0\n",               /* tailnet without hotspot */
        "dcipher-config 1\n" ETAG "poll 2\nend 0\n",               /* poll: 0 or 1 */
        "dcipher-config 1\n" ETAG "poll\nend 0\n",                 /* poll without value */
        "dcipher-config 1\n" ETAG "wifi 41 70617373776f726431\nend 1\n",       /* fine: see below */
        "dcipher-config 1\n" ETAG "wifi 41 70617373\nend 1\n",                 /* password under 8 bytes */
        "dcipher-config 1\n" ETAG "wifi 4 70617373776f726431\nend 1\n",        /* odd length */
        "dcipher-config 1\n" ETAG "wifi 4z 70617373776f726431\nend 1\n",       /* not hexadecimal */
        "dcipher-config 1\n" ETAG "wifi 0041 70617373776f726431\nend 1\n",     /* zero byte */
        "dcipher-config 1\n" ETAG "wifi 41\nend 1\n",                          /* password missing */
        "dcipher-config 1\n" ETAG "wifi 41 42 43 44\nend 1\n",                 /* too many words */
        "dcipher-config 1\n" ETAG HOTSPOT "tailnet 66747000 74736b\nend 0\n",  /* zero byte in the url */
        "dcipher-config 1\n" ETAG HOTSPOT "tailnet 68747470733a2f2f782e7a 74736b\nend 0\n", /* https: not served */
        "dcipher-config 1\n" ETAG HOTSPOT "tailnet 687474703a2f2f782e7a\nend 0\n",         /* key missing */
        "dcipher-config 1\n" ETAG "medianav a4cb8f00cf4c\nend 0\n",                        /* secret missing */
        "dcipher-config 1\n" ETAG "medianav a4cb8f00cf " SECRET "\nend 0\n",              /* MAC of 5 bytes */
        "dcipher-config 1\n" ETAG "medianav a4cb8f00cf4g " SECRET "\nend 0\n",            /* MAC not hexadecimal */
        "dcipher-config 1\n" ETAG "medianav a4cb8f00cf4c " SECRET "0\nend 0\n",           /* secret too long */
        "dcipher-config 1\n" ETAG "medianav a4cb8f00cf4c x" SECRET "\nend 0\n",           /* odd length */
    };
    for (size_t i = 0; i < sizeof(BAD) / sizeof(BAD[0]); i++) {
        bool ok = parse(BAD[i], &c);
        if (i == 16) {
            CHECK(ok && strcmp(c.net[0].ssid, "A") == 0); /* control: the bad lines around it differ by one thing */
        } else {
            CHECK(!ok);
            if (ok) {
                fprintf(stderr, "  wrongly accepted: case %zu\n", i);
            }
        }
    }

    /* Overflows: SSID of 33 bytes, a word longer than the longest allowed, a text over TCFG_MAX_TEXT. */
    char text[TCFG_MAX_TEXT + 64];
    char ssid33[67] = {0};
    for (int i = 0; i < 66; i++) {
        ssid33[i] = (i % 2) ? '1' : '4';
    }
    snprintf(text, sizeof(text), "dcipher-config 1\n" ETAG "wifi %s 70617373776f726431\nend 1\n", ssid33);
    CHECK(!parse(text, &c));
    char word[300];
    memset(word, 'a', sizeof(word) - 1);
    word[sizeof(word) - 1] = '\0';
    snprintf(text, sizeof(text), "dcipher-config 1\n" ETAG "x %s\nend 0\n", word);
    CHECK(!parse(text, &c));
    static const char SHORT[] = "dcipher-config 1\n" ETAG "end 0\n";
    memset(text, '\n', sizeof(text));
    memcpy(text, SHORT, strlen(SHORT));
    CHECK(tcfg_parse(text, sizeof(text), &c) == false);
    CHECK(tcfg_parse(text, TCFG_MAX_TEXT, &c));

    /* A refused text leaves *out as it was. */
    tcfg_t kept = {.net_count = 3};
    CHECK(!parse("dcipher-config 1\n" ETAG "poll 9\nend 0\n", &kept) && kept.net_count == 3);
}

/* Text produced by src/dcipher/core/boardconfig.py (board_config), pinned on the NAS side by
 * test_meme_texte_que_le_test_de_la_carte: the NAS and the board read the same format. */
static void test_nas_text(void)
{
    static const char NAS[] = "dcipher-config 1\n"
                              "etag 4857ea1a65bf018b\n"
                              "wifi 486f6d65 70617373776f726431\n"
                              "wifi 426f7820646520436166c3a9 7061737320776f72642032\n"
                              "hotspot 6950686f6e65206465204d 686f7473706f742d70617373\n"
                              "tailnet 687474703a2f2f3130302e39392e38392e35363a3330313331 74736b65792d617574682d616263\n"
                              "poll 1\n"
                              "end 2\n";
    tcfg_t c;
    CHECK(parse(NAS, &c));
    CHECK(c.net_count == 2 && strcmp(c.net[1].ssid, "Box de Caf\xc3\xa9") == 0 && strcmp(c.net[1].pass, "pass word 2") == 0);
    CHECK(c.has_hotspot && strcmp(c.hotspot.ssid, "iPhone de M") == 0);
    CHECK(strcmp(c.ts_url, "http://100.99.89.56:30131") == 0 && strcmp(c.ts_key, "tskey-auth-abc") == 0);
    CHECK(c.poll == TCFG_POLL_ON && strcmp(c.etag, "4857ea1a65bf018b") == 0);
}

static void test_merge(void)
{
    tcfg_network_t dst[TN_MAX_NETWORKS] = {{"Home", "password1"}};
    const tcfg_network_t add[] = {
        {"Home", "otherpass"}, /* provisioned name: never replaced */
        {"Work", "password2"},
        {"Work", "password3"}, /* repeated on the NAS: the first one wins */
        {"Mum", "password4"},
        {"Club", "password5"},
        {"Extra", "password6"}, /* no room left */
    };
    size_t n = tcfg_merge_networks(dst, 1, add, sizeof(add) / sizeof(add[0]));
    CHECK(n == TN_MAX_NETWORKS);
    CHECK(strcmp(dst[0].pass, "password1") == 0 && strcmp(dst[1].ssid, "Work") == 0 &&
          strcmp(dst[1].pass, "password2") == 0 && strcmp(dst[2].ssid, "Mum") == 0 && strcmp(dst[3].ssid, "Club") == 0);
    CHECK(tcfg_merge_networks(dst, n, add, 1) == n);
    CHECK(tcfg_merge_networks(dst, 0, add, 0) == 0);
}

static void test_poll_ceiling(void)
{
    CHECK(tcfg_poll_allowed(true, TCFG_POLL_UNSET));
    CHECK(tcfg_poll_allowed(true, TCFG_POLL_ON));
    CHECK(!tcfg_poll_allowed(true, TCFG_POLL_OFF));
    CHECK(!tcfg_poll_allowed(false, TCFG_POLL_ON)); /* the NAS never turns transmission on by itself */
    CHECK(!tcfg_poll_allowed(false, TCFG_POLL_UNSET));
    CHECK(!tcfg_poll_allowed(false, TCFG_POLL_OFF));
}

static void test_restart(void)
{
    CHECK(tcfg_restart_check("", "", "") == TCFG_RESTART_NONE);             /* nothing received */
    CHECK(tcfg_restart_check("aaaa", "aaaa", "") == TCFG_RESTART_NONE);     /* already in use */
    CHECK(tcfg_restart_check("aaaa", "aaaa", "aaaa") == TCFG_RESTART_NONE); /* applied after the restart */
    CHECK(tcfg_restart_check("", "bbbb", "") == TCFG_RESTART_NOW);          /* first settings */
    CHECK(tcfg_restart_check("aaaa", "bbbb", "") == TCFG_RESTART_NOW);
    CHECK(tcfg_restart_check("aaaa", "bbbb", "aaaa") == TCFG_RESTART_NOW);  /* changed again since the restart */
    CHECK(tcfg_restart_check("aaaa", "bbbb", "bbbb") == TCFG_RESTART_STUCK); /* never a restart loop */
    CHECK(tcfg_restart_check("", "bbbb", "bbbb") == TCFG_RESTART_STUCK);
}

static void test_link_list(void)
{
    tcfg_network_t net[TN_MAX_NETWORKS] = {{"maison", "p1"}, {"", ""}, {"bureau", "p2"}};
    tcfg_network_t hotspot = {"iPhone", "p3"};
    const tcfg_network_t *out[TN_MAX_LINKS];
    /* The known networks with a name, then the hotspot, last. */
    CHECK(tcfg_link_list(net, 3, &hotspot, out) == 3);
    CHECK(out[0] == &net[0] && out[1] == &net[2] && out[2] == &hotspot);
    /* No tunnel (NULL) or no hotspot configured: the known networks only. */
    CHECK(tcfg_link_list(net, 3, NULL, out) == 2);
    tcfg_network_t unnamed = {"", "x"};
    CHECK(tcfg_link_list(net, 3, &unnamed, out) == 2);
    /* Same name as a known network: listed once, with the known one's password. */
    tcfg_network_t twin = {"bureau", "other"};
    CHECK(tcfg_link_list(net, 3, &twin, out) == 2 && out[1] == &net[2]);
    /* Four known networks: the hotspot still has its place. */
    tcfg_network_t full[TN_MAX_NETWORKS] = {{"a", ""}, {"b", ""}, {"c", ""}, {"d", ""}};
    CHECK(tcfg_link_list(full, TN_MAX_NETWORKS, &hotspot, out) == TN_MAX_LINKS);
    CHECK(out[TN_MAX_LINKS - 1] == &hotspot);
    CHECK(tcfg_link_list(full, 0, &hotspot, out) == 1 && out[0] == &hotspot);
}

int main(void)
{
    test_parse();
    test_refused();
    test_nas_text();
    test_merge();
    test_poll_ceiling();
    test_restart();
    test_link_list();
    printf("%d checks, %d failure(s)\n", checks, failures);
    return failures ? 1 : 0;
}
