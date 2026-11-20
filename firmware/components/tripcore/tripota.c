#include "tripota.h"

#include <string.h>

#define OTA_FORMAT "dcipher-firmware 1"

/* Next line of `text` from *pos, without its end of line. False at the end of the text. */
static bool next_line(const char *text, size_t len, size_t *pos, const char **line, size_t *n)
{
    if (*pos >= len) {
        return false;
    }
    const char *start = text + *pos;
    const char *nl = memchr(start, '\n', len - *pos);
    size_t total = nl != NULL ? (size_t)(nl - start) + 1 : len - *pos;
    *pos += total;
    *line = start;
    *n = nl != NULL ? total - 1 : total;
    if (*n > 0 && start[*n - 1] == '\r') {
        (*n)--;
    }
    return true;
}

/* `line` is "<key> <value>": the value, or NULL. */
static const char *value_of(const char *line, size_t n, const char *key, size_t *value_len)
{
    size_t k = strlen(key);
    if (n <= k + 1 || memcmp(line, key, k) != 0 || line[k] != ' ') {
        return NULL;
    }
    *value_len = n - k - 1;
    return line + k + 1;
}

static int nibble(char c)
{
    if (c >= '0' && c <= '9') {
        return c - '0';
    }
    if (c >= 'a' && c <= 'f') {
        return c - 'a' + 10;
    }
    return -1;
}

static bool parse_version(const char *v, size_t n, char *out)
{
    if (n == 0 || n >= TOTA_VERSION_SIZE) {
        return false;
    }
    for (size_t i = 0; i < n; i++) {
        if (v[i] <= ' ' || v[i] > '~') {
            return false;
        }
    }
    memcpy(out, v, n);
    out[n] = '\0';
    return true;
}

static bool parse_size(const char *v, size_t n, uint32_t *out)
{
    if (n == 0 || n > 9) {
        return false;
    }
    uint32_t size = 0;
    for (size_t i = 0; i < n; i++) {
        if (v[i] < '0' || v[i] > '9') {
            return false;
        }
        size = size * 10u + (uint32_t)(v[i] - '0');
    }
    *out = size;
    return size > 0;
}

static bool parse_sha(const char *v, size_t n, uint8_t *out)
{
    if (n != 64) {
        return false;
    }
    for (size_t i = 0; i < 32; i++) {
        int hi = nibble(v[2 * i]), lo = nibble(v[2 * i + 1]);
        if (hi < 0 || lo < 0) {
            return false;
        }
        out[i] = (uint8_t)(hi << 4 | lo);
    }
    return true;
}

bool tota_parse(const char *text, size_t len, tota_manifest_t *out)
{
    if (len > TOTA_MAX_TEXT) {
        return false;
    }
    tota_manifest_t m;
    memset(&m, 0, sizeof(m));
    bool has_version = false, has_size = false, has_sha = false, ended = false;
    size_t pos = 0, n, vn;
    const char *line, *v;
    if (!next_line(text, len, &pos, &line, &n) || n != strlen(OTA_FORMAT) || memcmp(line, OTA_FORMAT, n) != 0) {
        return false;
    }
    while (!ended && next_line(text, len, &pos, &line, &n)) {
        if ((v = value_of(line, n, "version", &vn)) != NULL) {
            has_version = parse_version(v, vn, m.version);
            if (!has_version) {
                return false;
            }
        } else if ((v = value_of(line, n, "size", &vn)) != NULL) {
            has_size = parse_size(v, vn, &m.size);
            if (!has_size) {
                return false;
            }
        } else if ((v = value_of(line, n, "sha256", &vn)) != NULL) {
            has_sha = parse_sha(v, vn, m.sha256);
            if (!has_sha) {
                return false;
            }
        } else if (n == 3 && memcmp(line, "end", 3) == 0) {
            ended = true;
        }
    }
    if (!(ended && has_version && has_size && has_sha)) {
        return false;
    }
    *out = m;
    return true;
}

tota_decision_t tota_decide(const tota_manifest_t *m, const char *running, const char *rejected, uint32_t slot_size)
{
    if (strcmp(m->version, running) == 0) {
        return TOTA_NONE;
    }
    if (strcmp(m->version, rejected) == 0) {
        return TOTA_REJECTED;
    }
    if (m->size > slot_size) {
        return TOTA_TOO_BIG;
    }
    return TOTA_INSTALL;
}

const char *tota_decision_name(tota_decision_t d)
{
    static const char *const NAMES[] = {"current", "rejected", "too big", "install"};
    return (unsigned)d < sizeof(NAMES) / sizeof(NAMES[0]) ? NAMES[d] : "?";
}
