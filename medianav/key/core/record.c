#include "record.h"

#include <string.h>

typedef struct {
    char *at;
    char *end;
    int full;
} text;

static void put_char(text *t, char c)
{
    if (t->at < t->end)
        *t->at++ = c;
    else
        t->full = 1;
}

static void put_text(text *t, const char *s)
{
    while (*s)
        put_char(t, *s++);
}

static void put_uint(text *t, uint64_t v, unsigned min_digits)
{
    char digits[20];
    unsigned n = 0;
    do {
        digits[n++] = (char)('0' + v % 10);
        v /= 10;
    } while (v);
    while (n < min_digits)
        digits[n++] = '0';
    while (n)
        put_char(t, digits[--n]);
}

static void put_hex4(text *t, unsigned v)
{
    for (int shift = 12; shift >= 0; shift -= 4)
        put_char(t, "0123456789abcdef"[(v >> shift) & 0xF]);
}

int record_encode(uint32_t seq, const record_value *values, unsigned count, uint8_t *out)
{
    if (seq == 0)
        return -1;
    text t = {(char *)out, (char *)out + RECORD_SIZE, 0};
    put_text(&t, "DCV1 ");
    put_uint(&t, seq, 1);
    put_char(&t, '\n');
    for (unsigned i = 0; i < count; i++) {
        if (!values[i].value[0])
            return -1;
        put_text(&t, values[i].key);
        put_char(&t, ' ');
        put_text(&t, values[i].value);
        put_char(&t, '\n');
    }
    unsigned sum = 0;
    for (const uint8_t *p = out; p < (const uint8_t *)t.at; p++)
        sum += *p;
    put_text(&t, "END ");
    put_uint(&t, seq, 1);
    put_char(&t, ' ');
    put_hex4(&t, sum & 0xFFFF);
    put_char(&t, '\n');
    if (t.full)
        return -1;
    memset(t.at, '\n', (size_t)(t.end - t.at));
    return 0;
}

/* One value: an integer, or `whole.fraction` with the fraction on `digits` digits; "-" in front when negative. */
static void set_value(record_value *v, const char *key, int negative, uint64_t whole, int digits, uint64_t fraction)
{
    text t = {v->value, v->value + RECORD_VALUE_CHARS, 0};
    v->key = key;
    if (negative)
        put_char(&t, '-');
    put_uint(&t, whole, 1);
    if (digits) {
        put_char(&t, '.');
        put_uint(&t, fraction, (unsigned)digits);
    }
    *t.at = 0;
}

void record_demo(uint32_t step, uint32_t rate, record_value values[RECORD_DEMO_VALUES])
{
    uint64_t t = (uint64_t)step * 1000 / rate; /* ms */
    uint64_t phase = t % 60000;
    uint64_t speed = phase < 20000 ? phase * 90 / 20000 : phase < 40000 ? 90 : (60000 - phase) * 90 / 20000;
    uint64_t boost = phase < 20000 ? speed * 10 / 9 : 15;              /* hundredths of a bar */
    uint64_t fuel = phase >= 40000 ? 0 : phase < 20000 ? 95 - speed / 2 : 48; /* tenths of L/100km */
    uint64_t flow = phase >= 40000 ? 0 : speed == 0 ? 8 : fuel * speed / 100; /* tenths of L/h */
    uint64_t coolant = 40 + t / 2000;
    record_value *v = values;
    set_value(v++, "fuel_l100", 0, fuel / 10, 1, fuel % 10);
    set_value(v++, "boost_rel_bar", 0, boost / 100, 2, boost % 100);
    set_value(v++, "boost_sp_rel_bar", 0, (boost + 5) / 100, 2, (boost + 5) % 100);
    set_value(v++, "power_kw", 0, phase >= 40000 ? 0 : speed * 2 / 3, 0, 0);
    set_value(v++, "torque_can", phase >= 40000, phase >= 40000 ? 30 : 60 + speed * 2, 0, 0);
    set_value(v++, "requested_torque", phase >= 40000, phase >= 40000 ? 30 : 66 + speed * 2, 0, 0);
    set_value(v++, "load_can", 0, phase >= 40000 ? 0 : 20 + speed / 2, 0, 0);
    set_value(v++, "fuel_inj_lh", 0, flow / 10, 1, flow % 10);
    set_value(v++, "coolant_can", 0, coolant < 88 ? coolant : 88, 0, 0);
    set_value(v++, "speed_can", 0, speed, 0, 0);
    set_value(v++, "battery", 0, 14, 1, 1 + step % 2);
    set_value(v++, "battery_soc", 0, 84, 0, 0);
    set_value(v++, "dpf_warning", 0, 0, 0, 0);
    set_value(v++, "fuel_level_l", 0, 31, 0, 0);
    set_value(v++, "lat_g", 0, 0, 2, 2);
    set_value(v++, "long_g", phase >= 40000, 0, 2, phase < 40000 && phase >= 20000 ? 0 : 11);
    set_value(v++, "link_fps", 0, 1480 + step % 7, 0, 0);
    set_value(v++, "link_age_ms", 0, 20 + step % 30, 0, 0);
    set_value(v++, "link_cpu0", 0, 35 + step % 9, 0, 0);
    set_value(v++, "link_cpu1", 0, 60 + step % 13, 0, 0);
    set_value(v++, "link_ram_kb", 0, 88, 0, 0);
    set_value(v++, "link_uptime_min", 0, t / 60000, 0, 0);
    *v++ = (record_value){"link_firmware", "demo"};
    *v++ = (record_value){"link_table", "demo"};
}
