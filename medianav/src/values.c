/* Values file reader: see values.h for the format. No C library: the programs link without one. */
#include "values.h"

#define VALUE_KEY(id, key, label, unit, status) key,
#define VALUE_LABEL(id, key, label, unit, status) label,
#define VALUE_UNIT(id, key, label, unit, status) unit,
#define VALUE_STATUS(id, key, label, unit, status) status,
const char *const value_keys[VALUE_COUNT] = {VALUE_LIST(VALUE_KEY)};
const LPCWSTR value_labels[VALUE_COUNT] = {VALUE_LIST(VALUE_LABEL)};
const LPCWSTR value_units[VALUE_COUNT] = {VALUE_LIST(VALUE_UNIT)};
const unsigned char value_status[VALUE_COUNT] = {VALUE_LIST(VALUE_STATUS)};

/* Reads a decimal number of 1 to 10 digits that fits 32 bits, ended by `end`; advances *at past `end`. */
static int number(const char *record, unsigned size, unsigned *at, char end, unsigned long *out)
{
    unsigned long value = 0;
    unsigned digits = 0;
    while (*at < size && record[*at] >= '0' && record[*at] <= '9') {
        unsigned digit = (unsigned)(record[*at] - '0');
        if (digits == 10 || value > (0xFFFFFFFFul - digit) / 10)
            return 0;
        value = value * 10 + digit;
        digits++;
        (*at)++;
    }
    if (!digits || *at >= size || record[*at] != end)
        return 0;
    (*at)++;
    *out = value;
    return 1;
}

/* Whether the `length` bytes at `text` spell the NUL-terminated `word`. */
static int same(const char *text, unsigned length, const char *word)
{
    unsigned i = 0;
    while (i < length && word[i] && text[i] == word[i])
        i++;
    return i == length && !word[i];
}

static int hex_digit(char c)
{
    if (c >= '0' && c <= '9')
        return c - '0';
    if (c >= 'a' && c <= 'f')
        return c - 'a' + 10;
    return -1;
}

int values_parse(const char *record, unsigned size, Values *out)
{
    if (size < VALUES_SIZE)
        return VALUES_SHORT;
    size = VALUES_SIZE;
    unsigned at = 0;
    unsigned long seq;
    if (!same(record, 5, "DCV1 ") || (at = 5, !number(record, size, &at, '\n', &seq)) || !seq)
        return VALUES_BAD_HEADER;
    /* Lines are checked before anything is copied, so that a bad record leaves `out` untouched. */
    unsigned first = at;
    while (at < size && !(size - at >= 4 && same(record + at, 4, "END "))) {
        unsigned key = at;
        while (at < size && record[at] > ' ' && record[at] <= '~')
            at++;
        unsigned key_length = at - key;
        /* The end of the data or an empty line before END: the record was cut while being written. */
        if (at >= size || !key_length)
            return VALUES_TORN;
        if (record[at] != ' ')
            return VALUES_BAD_LINE;
        unsigned value = ++at;
        while (at < size && record[at] > ' ' && record[at] <= '~')
            at++;
        if (at >= size)
            return VALUES_TORN;
        if (record[at] != '\n' || at == value || at - value > VALUE_CHARS)
            return VALUES_BAD_LINE;
        at++;
    }
    if (at >= size)
        return VALUES_TORN;
    unsigned end = at;
    unsigned sum = 0;
    for (unsigned i = 0; i < end; i++)
        sum = (sum + (unsigned char)record[i]) & 0xFFFF;
    at += 4;
    unsigned long end_seq;
    if (!number(record, size, &at, ' ', &end_seq) || end_seq != seq)
        return VALUES_TORN;
    unsigned written = 0;
    for (unsigned i = 0; i < 4; i++) {
        int digit = at < size ? hex_digit(record[at++]) : -1;
        if (digit < 0)
            return VALUES_TORN;
        written = written << 4 | (unsigned)digit;
    }
    if (at >= size || record[at] != '\n')
        return VALUES_TORN;
    if (written != sum)
        return VALUES_BAD_SUM;

    out->seq = seq;
    for (unsigned id = 0; id < VALUE_COUNT; id++)
        out->text[id][0] = 0;
    for (at = first; at < end;) {
        unsigned key = at;
        while (record[at] != ' ')
            at++;
        unsigned key_length = at - key;
        unsigned value = ++at;
        while (record[at] != '\n')
            at++;
        for (unsigned id = 0; id < VALUE_COUNT; id++) {
            if (same(record + key, key_length, value_keys[id])) {
                unsigned n = 0;
                for (; n < at - value; n++)
                    out->text[id][n] = record[value + n];
                out->text[id][n] = 0;
                break;
            }
        }
        at++;
    }
    return VALUES_OK;
}

const char *values_outcome(int outcome)
{
    static const char *const names[] = {"ok", "short", "bad header", "bad line", "torn", "bad sum"};
    return outcome >= 0 && outcome <= VALUES_BAD_SUM ? names[outcome] : "?";
}
