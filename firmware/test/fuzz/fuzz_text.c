/* Texts the board receives from the NAS and the network, damaged in every way: no reader may leave its memory. */
#include <stdlib.h>
#include <string.h>

#include "tripconf.h"
#include "tripcore.h"
#include "tripnet.h"
#include "tripota.h"
#include "tripwake.h"

static const char SHA[] = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

static void settings(const char *text, size_t len)
{
    static tcfg_t config;
    const tcfg_network_t *order[TN_MAX_LINKS];
    if (tcfg_parse(text, len, &config)) {
        tcfg_link_list(config.net, config.net_count, config.has_hotspot ? &config.hotspot : NULL, order);
    }
}

static void manifest(const char *text, size_t len)
{
    tota_manifest_t offered;
    if (tota_parse(text, len, &offered)) {
        tota_decide(&offered, "a", "", 1u << 20);
    }
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size)
{
    static tc_poll_plan_t plan;
    char json[256];
    uint64_t now;
    uint32_t seq;
    if (size == 0) {
        return 0;
    }
    uint8_t reader = data[0] % 7;
    size_t len = size - 1;
    char *text = malloc(len + 1); /* its exact size: one byte read too far is seen */
    memcpy(text, data + 1, len);
    text[len] = 0;
    switch (reader) {
    case 0: tc_poll_plan_parse(text, len, &plan); break;
    case 1: settings(text, len); break;
    case 2: manifest(text, len); break;
    case 3: tn_parse_now_ms(text, &now); break;
    case 4: tn_parse_deflate(text); break;
    case 5: tw_parse_ack(text, &seq); tn_parse_archive_ack(200, text, SHA, 77); break;
    default: tn_ssid_json(json, 1 + (uint8_t)text[0], text);
    }
    free(text);
    return 0;
}
