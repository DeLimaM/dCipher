#include "slcan.h"
#include "slcan_whitelist.h"

#include <stdio.h>
#include <string.h>

static const char OK_REPLY[] = "\r";
static const char ERR_REPLY[] = "\a";

static void reply(slcan_t *s, const char *txt)
{
    s->hal.write(s->hal.ctx, txt, strlen(txt));
}

static int hex_val(char c)
{
    if (c >= '0' && c <= '9') {
        return c - '0';
    }
    if (c >= 'A' && c <= 'F') {
        return c - 'A' + 10;
    }
    if (c >= 'a' && c <= 'f') {
        return c - 'a' + 10;
    }
    return -1;
}

/* Reads n hexadecimal digits; false if a character is not hexadecimal. */
static bool parse_hex(const char *p, size_t n, uint32_t *out)
{
    uint32_t v = 0;
    for (size_t i = 0; i < n; i++) {
        int d = hex_val(p[i]);
        if (d < 0) {
            return false;
        }
        v = (v << 4) | (uint32_t)d;
    }
    *out = v;
    return true;
}

/* Parses t/T/r/R. False if the line is malformed. */
static bool parse_frame(const char *line, size_t len, slcan_frame_t *f)
{
    memset(f, 0, sizeof(*f));
    char kind = line[0];
    f->ext = (kind == 'T' || kind == 'R');
    f->rtr = (kind == 'r' || kind == 'R');
    size_t id_len = f->ext ? 8 : 3;
    if (len < 1 + id_len + 1) {
        return false;
    }
    uint32_t id;
    if (!parse_hex(line + 1, id_len, &id)) {
        return false;
    }
    if (id > (f->ext ? 0x1FFFFFFFu : 0x7FFu)) {
        return false;
    }
    uint32_t dlc;
    if (!parse_hex(line + 1 + id_len, 1, &dlc) || dlc > 8) {
        return false;
    }
    size_t data_len = f->rtr ? 0 : 2 * dlc;
    if (len != 1 + id_len + 1 + data_len) {
        return false;
    }
    const char *p = line + 1 + id_len + 1;
    for (uint32_t i = 0; i < (f->rtr ? 0 : dlc); i++) {
        uint32_t byte;
        if (!parse_hex(p + 2 * i, 2, &byte)) {
            return false;
        }
        f->data[i] = (uint8_t)byte;
    }
    f->id = id;
    f->dlc = (uint8_t)dlc;
    return true;
}

bool slcan_tx_allowed(const slcan_frame_t *f)
{
    if (f->ext || f->rtr || f->dlc < 1) {
        return false;
    }
    if (!(f->id == SLCAN_WL_FUNCTIONAL_ID || (f->id >= SLCAN_WL_PHYSICAL_FIRST && f->id <= SLCAN_WL_PHYSICAL_LAST))) {
        return false;
    }
    uint8_t pci_type = f->data[0] >> 4;
    if (pci_type == 0x3) {
        return true; /* flow control */
    }
    if (pci_type != 0x0) {
        return false; /* first frame / consecutive frame: never transmitted */
    }
    uint8_t sf_len = f->data[0] & 0x0F;
    if (sf_len < 1 || sf_len > SLCAN_WL_MAX_REQUEST_LEN || sf_len + 1u > f->dlc) {
        return false;
    }
    for (size_t i = 0; i < sizeof(SLCAN_WL_RULES) / sizeof(SLCAN_WL_RULES[0]); i++) {
        const slcan_wl_rule_t *rule = &SLCAN_WL_RULES[i];
        if (f->data[1] == rule->service) {
            return sf_len >= rule->min_len && sf_len <= rule->max_len && !(rule->odd_only && sf_len % 2 == 0);
        }
    }
    return false;
}

bool slcan_tx_retry_allowed(uint8_t attempts)
{
    return attempts < SLCAN_TX_MAX_ATTEMPTS;
}

static void handle_open(slcan_t *s, slcan_mode_t mode, size_t len)
{
    if (len != 1 || s->mode != SLCAN_MODE_CLOSED) {
        reply(s, ERR_REPLY);
        return;
    }
    if (!s->hal.open(s->hal.ctx, mode, SLCAN_BITRATE)) {
        reply(s, ERR_REPLY);
        return;
    }
    s->mode = mode;
    reply(s, OK_REPLY);
}

static void handle_transmit(slcan_t *s, const char *line, size_t len)
{
    slcan_frame_t f;
    if (!parse_frame(line, len, &f)) {
        reply(s, ERR_REPLY);
        return;
    }
    if (s->mode != SLCAN_MODE_NORMAL && s->mode != SLCAN_MODE_SELF_TEST) {
        reply(s, ERR_REPLY); /* closed or listen-only: no transmission */
        return;
    }
    if (!slcan_tx_allowed(&f) || !s->hal.transmit(s->hal.ctx, &f)) {
        reply(s, ERR_REPLY);
        return;
    }
    reply(s, f.ext ? "Z\r" : "z\r");
}

void slcan_handle_line(slcan_t *s, const char *line, size_t len)
{
    if (len > 0 && line[0] == 'X') {
        if (s->mode != SLCAN_MODE_CLOSED || s->hal.service == NULL) {
            reply(s, ERR_REPLY); /* never during a CAN session */
        } else {
            s->hal.service(s->hal.ctx, line, len);
        }
        return;
    }
    if (len == 0) {
        return; /* empty line: nothing to answer */
    }
    char buf[8];
    switch (line[0]) {
    case 'S':
        /* Only the 500 kbit/s speed (S6) exists for this bridge. */
        if (len == 2 && line[1] == '6' && s->mode == SLCAN_MODE_CLOSED) {
            reply(s, OK_REPLY);
        } else {
            reply(s, ERR_REPLY);
        }
        break;
    case 'O':
        handle_open(s, SLCAN_MODE_NORMAL, len);
        break;
    case 'L':
        handle_open(s, SLCAN_MODE_LISTEN_ONLY, len);
        break;
    case 'Y':
        handle_open(s, SLCAN_MODE_SELF_TEST, len);
        break;
    case 'C':
        /* Idempotent: the kernel driver sends "C" on open. */
        if (s->mode != SLCAN_MODE_CLOSED) {
            s->hal.close(s->hal.ctx);
            s->mode = SLCAN_MODE_CLOSED;
        }
        reply(s, OK_REPLY);
        break;
    case 't':
    case 'T':
    case 'r':
    case 'R':
        handle_transmit(s, line, len);
        break;
    case 'V':
        reply(s, SLCAN_VERSION_REPLY);
        break;
    case 'N':
        reply(s, SLCAN_SERIAL_REPLY);
        break;
    case 'F':
        if (s->mode == SLCAN_MODE_CLOSED) {
            reply(s, ERR_REPLY);
        } else {
            snprintf(buf, sizeof(buf), "F%02X\r", s->hal.status_flags(s->hal.ctx));
            reply(s, buf);
        }
        break;
    case 'Z':
        if (len == 2 && (line[1] == '0' || line[1] == '1')) {
            s->timestamps = (line[1] == '1');
            reply(s, OK_REPLY);
        } else {
            reply(s, ERR_REPLY);
        }
        break;
    case 'M':
    case 'm': {
        /* Acceptance filters: accepted but ignored (everything is received). */
        uint32_t ignored;
        if (len == 9 && parse_hex(line + 1, 8, &ignored)) {
            reply(s, OK_REPLY);
        } else {
            reply(s, ERR_REPLY);
        }
        break;
    }
    default:
        reply(s, ERR_REPLY);
        break;
    }
}

void slcan_init(slcan_t *s, const slcan_hal_t *hal)
{
    memset(s, 0, sizeof(*s));
    s->hal = *hal;
    s->mode = SLCAN_MODE_CLOSED;
}

void slcan_feed(slcan_t *s, const uint8_t *in, size_t len)
{
    for (size_t i = 0; i < len; i++) {
        char c = (char)in[i];
        if (c == '\n') {
            continue;
        }
        if (c == '\r') {
            if (s->line_overflow) {
                reply(s, ERR_REPLY);
            } else {
                slcan_handle_line(s, s->line, s->line_len);
            }
            s->line_len = 0;
            s->line_overflow = false;
            continue;
        }
        size_t limit = s->line_len > 0 && s->line[0] == 'X' ? SLCAN_SERVICE_MAX_LINE : SLCAN_MAX_LINE;
        if (s->line_len >= limit) {
            s->line_overflow = true;
            continue;
        }
        s->line[s->line_len++] = c;
    }
}

size_t slcan_format_frame(const slcan_frame_t *f, bool with_ts, uint16_t ts_ms, char *out, size_t out_size)
{
    static const char HEX[] = "0123456789ABCDEF";
    uint8_t dlc = f->dlc > 8 ? 8 : f->dlc;
    size_t data_len = f->rtr ? 0 : 2u * dlc;
    size_t need = 1 + (f->ext ? 8 : 3) + 1 + data_len + (with_ts ? 4 : 0) + 1;
    if (out_size < need) {
        return 0;
    }
    size_t n = 0;
    if (f->ext) {
        out[n++] = f->rtr ? 'R' : 'T';
        for (int shift = 28; shift >= 0; shift -= 4) {
            out[n++] = HEX[(f->id >> shift) & 0xF];
        }
    } else {
        out[n++] = f->rtr ? 'r' : 't';
        for (int shift = 8; shift >= 0; shift -= 4) {
            out[n++] = HEX[(f->id >> shift) & 0xF];
        }
    }
    out[n++] = HEX[dlc];
    for (size_t i = 0; i < (f->rtr ? 0u : dlc); i++) {
        out[n++] = HEX[f->data[i] >> 4];
        out[n++] = HEX[f->data[i] & 0xF];
    }
    if (with_ts) {
        uint16_t ts = ts_ms % 60000u;
        for (int shift = 12; shift >= 0; shift -= 4) {
            out[n++] = HEX[(ts >> shift) & 0xF];
        }
    }
    out[n++] = '\r';
    return n;
}
