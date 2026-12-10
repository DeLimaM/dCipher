/* Live decoding on the board: table, frames, formulas, shown values (livecore.h). */
#include "livecore.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum {
    OP_BYTE,
    OP_SIGNAL,
    OP_CONST,
    OP_ADD,
    OP_SUB,
    OP_MUL,
    OP_DIV,
    OP_FLOORDIV,
    OP_MOD,
    OP_AND,
    OP_OR,
    OP_XOR,
    OP_SHL,
    OP_SHR,
    OP_NEG,
    OP_ABS,
    OP_MIN,
    OP_MAX,
};

static const struct {
    const char *text;
    uint8_t op;
} BINARY_OPS[] = {
    {"+", OP_ADD},  {"-", OP_SUB},  {"*", OP_MUL},  {"/", OP_DIV},   {"//", OP_FLOORDIV}, {"%", OP_MOD},
    {"&", OP_AND},  {"|", OP_OR},   {"^", OP_XOR},  {"<<", OP_SHL},  {">>", OP_SHR},
};

#define MAX_INT_EXACT 9007199254740992.0 /* 2^53: integers kept exact in a double */
#define SF_RESPONSE_FIRST 0x7E8u
#define SF_RESPONSE_LAST 0x7EFu
#define OBD_POSITIVE 0x41u
#define UDS_READ_POSITIVE 0x62u

/* ---------------------------------------------------------------------------------------------------------------- */
/* Parsing                                                                                                            */

typedef struct {
    const char *p;
    const char *end;
} cursor_t;

/* Next space-separated word of the line; false at the end of the line. */
static bool word(cursor_t *c, const char **w, size_t *n)
{
    while (c->p < c->end && *c->p == ' ') {
        c->p++;
    }
    if (c->p == c->end) {
        return false;
    }
    *w = c->p;
    while (c->p < c->end && *c->p != ' ') {
        c->p++;
    }
    *n = (size_t)(c->p - *w);
    return true;
}

static bool is(const char *w, size_t n, const char *lit)
{
    return strlen(lit) == n && memcmp(w, lit, n) == 0;
}

static bool copy_word(cursor_t *c, char *dst, size_t size)
{
    const char *w;
    size_t n;
    if (!word(c, &w, &n) || n >= size) {
        return false;
    }
    memcpy(dst, w, n);
    dst[n] = '\0';
    return true;
}

/* Unsigned number in `base`, at most `max`. */
static bool number(cursor_t *c, int base, unsigned long max, unsigned long *out)
{
    const char *w;
    size_t n;
    char buf[16];
    if (!word(c, &w, &n) || n >= sizeof buf) {
        return false;
    }
    memcpy(buf, w, n);
    buf[n] = '\0';
    char *rest;
    unsigned long v = strtoul(buf, &rest, base);
    if (*rest != '\0' || buf[0] == '-' || buf[0] == '+' || v > max) {
        return false;
    }
    *out = v;
    return true;
}

/* A double written by Python's repr (or an integer); `is_int` when it has no '.', 'e' or 'n' (inf, nan). */
static bool real(const char *w, size_t n, double *out, bool *is_int)
{
    char buf[32];
    if (n == 0 || n >= sizeof buf) {
        return false;
    }
    memcpy(buf, w, n);
    buf[n] = '\0';
    char *rest;
    *out = strtod(buf, &rest);
    if (*rest != '\0' || !isfinite(*out)) {
        return false;
    }
    *is_int = strpbrk(buf, ".eEnN") == NULL;
    return !*is_int || fabs(*out) < MAX_INT_EXACT;
}

static bool real_word(cursor_t *c, double *out)
{
    const char *w;
    size_t n;
    bool is_int;
    return word(c, &w, &n) && real(w, n, out, &is_int);
}

/* The rest of the line as a formula, checked so that evaluation can neither underflow nor overflow its stack. */
static bool formula(cursor_t *c, live_table_t *t, live_signal_t *s, unsigned nsignals)
{
    const char *w;
    size_t n;
    int depth = 0;
    s->first = t->ntokens;
    while (word(c, &w, &n)) {
        if (t->ntokens == LIVE_MAX_TOKENS) {
            return false;
        }
        live_token_t *k = &t->tok[t->ntokens];
        *k = (live_token_t){0};
        int pops = 0;
        if (n == 1 && w[0] >= 'A' && w[0] <= 'H') {
            if (s->kind == LIVE_DER || (unsigned)(w[0] - 'A') >= s->nbytes) {
                return false;
            }
            k->op = OP_BYTE;
            k->arg = (uint16_t)(w[0] - 'A');
        } else if (n > 1 && w[0] == '#') {
            cursor_t sub = {w + 1, w + n};
            unsigned long idx;
            if (s->kind != LIVE_DER || !number(&sub, 10, nsignals - 1u, &idx)) {
                return false;
            }
            k->op = OP_SIGNAL;
            k->arg = (uint16_t)idx;
        } else if (is(w, n, "neg") || is(w, n, "abs")) {
            k->op = w[0] == 'n' ? OP_NEG : OP_ABS;
            pops = 1;
        } else if (n == 4 && (memcmp(w, "min", 3) == 0 || memcmp(w, "max", 3) == 0) && w[3] >= '1' && w[3] <= '9') {
            k->op = w[1] == 'i' ? OP_MIN : OP_MAX;
            k->arity = (uint8_t)(w[3] - '0');
            pops = k->arity;
        } else {
            size_t i;
            for (i = 0; i < sizeof BINARY_OPS / sizeof BINARY_OPS[0]; i++) {
                if (is(w, n, BINARY_OPS[i].text)) {
                    break;
                }
            }
            if (i < sizeof BINARY_OPS / sizeof BINARY_OPS[0]) {
                k->op = BINARY_OPS[i].op;
                pops = 2;
            } else {
                double v;
                bool is_int;
                if (t->nconsts == LIVE_MAX_CONSTS || !real(w, n, &v, &is_int)) {
                    return false;
                }
                k->op = OP_CONST;
                k->arg = t->nconsts;
                t->konst[t->nconsts] = v;
                t->konst_int[t->nconsts] = is_int;
                t->nconsts++;
            }
        }
        if (depth < pops) {
            return false;
        }
        depth = depth - pops + 1;
        if (depth > (int)LIVE_MAX_STACK) {
            return false;
        }
        t->ntokens++;
    }
    s->ntokens = (uint16_t)(t->ntokens - s->first);
    return depth == 1;
}

static bool parse_signal(cursor_t *c, const char *dir, size_t dn, live_table_t *t, unsigned nsignals)
{
    live_signal_t *s = &t->sig[t->nsignals];
    *s = (live_signal_t){0};
    unsigned long v;
    if (!copy_word(c, s->name, sizeof s->name)) {
        return false;
    }
    if (is(dir, dn, "sig")) {
        s->kind = LIVE_SIG;
        if (!number(c, 16, 0xFF, &v) || (v != 0x01 && v != 0x22)) {
            return false;
        }
        s->service = (uint8_t)v;
        if (!number(c, 16, s->service == 0x01 ? 0xFF : 0xFFFF, &v)) {
            return false;
        }
        s->ident = (uint16_t)v;
        if (!number(c, 10, 8, &v) || v == 0) {
            return false;
        }
        s->nbytes = (uint8_t)v;
    } else if (is(dir, dn, "bc")) {
        s->kind = LIVE_BC;
        if (!number(c, 16, 0x7FF, &v)) {
            return false;
        }
        s->ident = (uint16_t)v;
        if (!number(c, 10, 8, &v) || v == 0) {
            return false;
        }
        s->nbytes = (uint8_t)v;
        if (!real_word(c, &s->min_period) || s->min_period < 0) {
            return false;
        }
    } else {
        s->kind = LIVE_DER;
        if (!number(c, 10, LIVE_MAX_TRIGGERS, &v) || v == 0) {
            return false;
        }
        s->ntrig = (uint8_t)v;
        for (unsigned i = 0; i < s->ntrig; i++) {
            if (!number(c, 10, nsignals - 1u, &v)) {
                return false;
            }
            s->trig[i] = (uint16_t)v;
        }
    }
    return formula(c, t, s, nsignals);
}

/* A `rate` or `per` line: the table's one counter flow. Its inputs are checked once every signal is known. */
static bool parse_flow(cursor_t *c, const char *dir, size_t dn, live_table_t *t, unsigned nsignals)
{
    live_signal_t *s = &t->sig[t->nsignals];
    *s = (live_signal_t){.first = t->ntokens};
    unsigned long a;
    unsigned long b;
    if (!copy_word(c, s->name, sizeof s->name) || !number(c, 10, nsignals - 1u, &a)) {
        return false;
    }
    if (is(dir, dn, "rate")) {
        s->kind = LIVE_RATE;
        t->flow.counter = (uint16_t)a;
        double *const fields[] = {&t->flow.modulo,   &t->flow.max_step, &t->flow.window, &t->flow.min_span,
                                  &t->flow.emit_every, &t->flow.gap,      &t->flow.restart};
        for (unsigned i = 0; i < sizeof fields / sizeof fields[0]; i++) {
            if (!real_word(c, fields[i])) {
                return false;
            }
        }
        bool ok = t->flow.rate == LIVE_NO_SIGNAL && t->flow.modulo > 0 && t->flow.max_step >= 0 &&
                  t->flow.max_step < t->flow.modulo && t->flow.window > 0 && t->flow.gap > 0;
        t->flow.rate = t->nsignals;
        return ok;
    }
    s->kind = LIVE_PER;
    if (!number(c, 10, nsignals - 1u, &b) || !real_word(c, &t->flow.factor) || !real_word(c, &t->flow.scale) ||
        !real_word(c, &t->flow.min_speed) || t->flow.per != LIVE_NO_SIGNAL || a != t->flow.rate) {
        return false;
    }
    t->flow.speed = (uint16_t)b;
    t->flow.per = t->nsignals;
    return true;
}

/* The flow's inputs are broadcast signals; a `per` needs its `rate`. */
static bool flow_ok(const live_table_t *t)
{
    if (t->flow.rate == LIVE_NO_SIGNAL) {
        return t->flow.per == LIVE_NO_SIGNAL;
    }
    return t->sig[t->flow.counter].kind == LIVE_BC &&
           (t->flow.per == LIVE_NO_SIGNAL || t->sig[t->flow.speed].kind == LIVE_BC);
}

/* A count, then that many raw values: a source's `valid` or `skip` list. */
static bool raw_list(cursor_t *c, uint8_t *count, double values[LIVE_MAX_FILTER])
{
    unsigned long v;
    if (!number(c, 10, LIVE_MAX_FILTER, &v)) {
        return false;
    }
    *count = (uint8_t)v;
    for (unsigned i = 0; i < *count; i++) {
        if (!real_word(c, &values[i])) {
            return false;
        }
    }
    return true;
}

static bool parse_output(cursor_t *c, live_table_t *t)
{
    if (t->noutputs == LIVE_MAX_OUTPUTS) {
        return false;
    }
    live_output_t *o = &t->out[t->noutputs];
    *o = (live_output_t){0};
    unsigned long v;
    const char *w;
    size_t n;
    if (!copy_word(c, o->key, sizeof o->key) || !number(c, 10, 6, &v) || !word(c, &w, &n)) {
        return false;
    }
    o->digits = (uint8_t)v;
    if (!is(w, n, "-")) {
        bool is_int;
        if (!real(w, n, &o->cap, &is_int)) {
            return false;
        }
        o->has_cap = true;
    }
    if (!number(c, 10, LIVE_MAX_SOURCES, &v) || v == 0) {
        return false;
    }
    o->nsources = (uint8_t)v;
    for (unsigned i = 0; i < o->nsources; i++) {
        live_source_t *src = &o->src[i];
        if (!number(c, 10, t->nsignals - 1u, &v) || !real_word(c, &src->factor) || !real_word(c, &src->offset) ||
            !raw_list(c, &src->nvalid, src->valid) || !raw_list(c, &src->nskip, src->skip)) {
            return false;
        }
        src->signal = (uint16_t)v;
        t->watched[v] = true;
    }
    t->noutputs++;
    return true;
}

/* Broadcast signals sorted by CAN identifier, table order kept within one (insertion sort: stable). */
static void index_broadcast(live_table_t *t)
{
    t->nbc = 0;
    for (uint16_t i = 0; i < t->nsignals; i++) {
        if (t->sig[i].kind != LIVE_BC) {
            continue;
        }
        unsigned j = t->nbc++;
        while (j > 0 && t->bc_id[j - 1] > t->sig[i].ident) {
            t->bc_id[j] = t->bc_id[j - 1];
            t->bc_sig[j] = t->bc_sig[j - 1];
            j--;
        }
        t->bc_id[j] = t->sig[i].ident;
        t->bc_sig[j] = i;
    }
}

bool live_table_parse(const char *text, size_t len, live_table_t *out, unsigned *bad_line)
{
    memset(out, 0, sizeof *out);
    out->flow.rate = LIVE_NO_SIGNAL;
    out->flow.per = LIVE_NO_SIGNAL;
    const char *p = text;
    const char *end = text + len;
    unsigned line = 0;
    unsigned long nsignals = 0;
    enum { HEADER, ETAG, VERSION, COUNT, BODY } stage = HEADER;
    if (bad_line != NULL) {
        *bad_line = 0;
    }
    while (p < end) {
        const char *eol = memchr(p, '\n', (size_t)(end - p));
        cursor_t c = {p, eol != NULL ? eol : end};
        p = eol != NULL ? eol + 1 : end;
        line++;
        const char *dir;
        size_t dn;
        bool ok = word(&c, &dir, &dn);
        if (ok && stage == HEADER) {
            unsigned long v;
            ok = is(dir, dn, "dcipher-decode") && number(&c, 10, 1, &v) && v == 1;
            stage = ETAG;
        } else if (ok && stage == ETAG) {
            ok = is(dir, dn, "etag") && copy_word(&c, out->etag, sizeof out->etag);
            stage = VERSION;
        } else if (ok && stage == VERSION) {
            ok = is(dir, dn, "version") && copy_word(&c, out->version, sizeof out->version);
            stage = COUNT;
        } else if (ok && stage == COUNT) {
            ok = is(dir, dn, "signals") && number(&c, 10, LIVE_MAX_SIGNALS, &nsignals) && nsignals > 0;
            stage = BODY;
        } else if (ok && (is(dir, dn, "sig") || is(dir, dn, "bc") || is(dir, dn, "der"))) {
            ok = out->nsignals < nsignals && parse_signal(&c, dir, dn, out, (unsigned)nsignals);
            out->nsignals++;
        } else if (ok && (is(dir, dn, "rate") || is(dir, dn, "per"))) {
            ok = out->nsignals < nsignals && parse_flow(&c, dir, dn, out, (unsigned)nsignals);
            out->nsignals++;
        } else if (ok && is(dir, dn, "out")) {
            ok = out->nsignals == nsignals && parse_output(&c, out);
        } else if (ok && is(dir, dn, "end")) {
            unsigned long count;
            ok = out->nsignals == nsignals && number(&c, 10, LIVE_MAX_OUTPUTS, &count) && count == out->noutputs &&
                 flow_ok(out);
            if (ok) {
                index_broadcast(out);
                return true;
            }
        }
        /* any other directive (from a newer NAS) is skipped */
        if (!ok) {
            if (bad_line != NULL) {
                *bad_line = line;
            }
            return false;
        }
    }
    return false;
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* Formulas                                                                                                           */

/* A value with its Python type: int (exact below 2^53) or float. */
typedef struct {
    double v;
    bool is_int;
} num_t;

/* CPython's float_divmod: floor division and modulo of two floats, the modulo taking the divisor's sign. */
static void py_divmod(double a, double b, double *div, double *mod)
{
    double m = fmod(a, b);
    double d = (a - m) / b;
    if (m != 0.0) {
        if ((b < 0) != (m < 0)) {
            m += b;
            d -= 1.0;
        }
    } else {
        m = copysign(0.0, b);
    }
    double f;
    if (d != 0.0) {
        f = floor(d);
        if (d - f > 0.5) {
            f += 1.0;
        }
    } else {
        f = copysign(0.0, a / b);
    }
    *div = f;
    *mod = m;
}

static bool as_int(num_t x, int64_t *out)
{
    if (!x.is_int) {
        return false; /* Python refuses bit operations on floats */
    }
    *out = (int64_t)x.v;
    return true;
}

static bool binary(uint8_t op, num_t a, num_t b, num_t *r)
{
    bool ints = a.is_int && b.is_int;
    r->is_int = ints;
    if (op == OP_ADD) {
        r->v = a.v + b.v;
    } else if (op == OP_SUB) {
        r->v = a.v - b.v;
    } else if (op == OP_MUL) {
        r->v = a.v * b.v;
    } else if (op == OP_DIV || op == OP_FLOORDIV || op == OP_MOD) {
        if (b.v == 0.0) {
            return false; /* ZeroDivisionError */
        }
        if (op == OP_DIV) {
            r->is_int = false;
            r->v = a.v / b.v;
        } else {
            double d;
            double m;
            py_divmod(a.v, b.v, &d, &m);
            r->v = op == OP_FLOORDIV ? d : m;
        }
    } else {
        int64_t x;
        int64_t y;
        if (!as_int(a, &x) || !as_int(b, &y)) {
            return false;
        }
        int64_t z;
        if (op == OP_AND) {
            z = x & y;
        } else if (op == OP_OR) {
            z = x | y;
        } else if (op == OP_XOR) {
            z = x ^ y;
        } else {
            if (y < 0 || (op == OP_SHL && x != 0 && (y >= 53 || fabs(ldexp((double)x, (int)y)) >= MAX_INT_EXACT))) {
                return false; /* negative count: ValueError; a result beyond 2^53: no longer exact in a double */
            }
            if (op == OP_SHL) {
                z = x == 0 ? 0 : (int64_t)((uint64_t)x << y);
            } else {
                z = y >= 63 ? (x < 0 ? -1 : 0) : x >> y; /* Python shifts any count: everything out but the sign */
            }
        }
        r->v = (double)z;
    }
    if (r->is_int) {
        r->v += 0.0; /* an int has no negative zero: 0 * -5 is 0 */
    }
    return !r->is_int || fabs(r->v) < MAX_INT_EXACT;
}

static bool eval(const live_state_t *s, const live_signal_t *sig, const uint8_t *data, double *out)
{
    const live_table_t *t = s->table;
    num_t stack[LIVE_MAX_STACK];
    unsigned sp = 0;
    for (unsigned i = sig->first; i < (unsigned)sig->first + sig->ntokens; i++) {
        const live_token_t *k = &t->tok[i];
        if (k->op == OP_BYTE) {
            stack[sp++] = (num_t){data[k->arg], true};
        } else if (k->op == OP_SIGNAL) {
            if (!s->has[k->arg]) {
                return false; /* an input without a value yet */
            }
            stack[sp++] = (num_t){s->value[k->arg], false};
        } else if (k->op == OP_CONST) {
            stack[sp++] = (num_t){t->konst[k->arg], t->konst_int[k->arg]};
        } else if (k->op == OP_NEG) {
            stack[sp - 1].v = stack[sp - 1].is_int ? 0.0 - stack[sp - 1].v : -stack[sp - 1].v;
        } else if (k->op == OP_ABS) {
            stack[sp - 1].v = fabs(stack[sp - 1].v);
        } else if (k->op == OP_MIN || k->op == OP_MAX) {
            /* Python's min and max keep the first of equal values */
            unsigned base = sp - k->arity;
            num_t best = stack[base];
            for (unsigned j = base + 1; j < sp; j++) {
                if (k->op == OP_MIN ? stack[j].v < best.v : stack[j].v > best.v) {
                    best = stack[j];
                }
            }
            sp = base;
            stack[sp++] = best;
        } else {
            num_t r;
            if (!binary(k->op, stack[sp - 2], stack[sp - 1], &r)) {
                return false;
            }
            sp--;
            stack[sp - 1] = r;
        }
    }
    *out = stack[0].v;
    return true;
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* Frames                                                                                                             */

void live_reset(live_state_t *s, const live_table_t *t)
{
    memset(s, 0, sizeof *s);
    s->table = t;
}

/* A raw value the source keeps: within `valid` when it has one, never in `skip`. */
static bool passes(const live_source_t *src, double v)
{
    bool ok = src->nvalid == 0;
    for (unsigned i = 0; i < src->nvalid; i++) {
        ok = ok || v == src->valid[i];
    }
    for (unsigned i = 0; i < src->nskip; i++) {
        ok = ok && v != src->skip[i];
    }
    return ok;
}

/* A sample of signal i (its value just set): recorded, and kept by the output sources that read it and accept it. */
static void note(live_state_t *s, uint16_t i)
{
    s->updated[s->nupdated++] = i;
    const live_table_t *t = s->table;
    if (!t->watched[i]) {
        return;
    }
    for (unsigned o = 0; o < t->noutputs; o++) {
        for (unsigned j = 0; j < t->out[o].nsources; j++) {
            if (t->out[o].src[j].signal == i && passes(&t->out[o].src[j], s->value[i])) {
                s->kept[o][j] = s->value[i];
                s->has_kept[o][j] = true;
            }
        }
    }
}

/* Derived signals after the samples s->updated[from..]: recomputed when one of their triggers is among them. */
static void derive(live_state_t *s, unsigned from)
{
    const live_table_t *t = s->table;
    unsigned direct = s->nupdated;
    for (uint16_t i = 0; i < t->nsignals; i++) {
        const live_signal_t *d = &t->sig[i];
        if (d->kind != LIVE_DER) {
            continue;
        }
        bool fired = false;
        for (unsigned j = from; j < direct && !fired; j++) {
            for (unsigned k = 0; k < d->ntrig; k++) {
                fired = fired || s->updated[j] == d->trig[k];
            }
        }
        double v;
        if (fired && eval(s, d, NULL, &v)) {
            s->value[i] = v;
            s->has[i] = true;
            note(s, i);
        }
    }
}

/* The polled signal answering (service, ident), or -1. */
static int polled(const live_table_t *t, uint8_t service, unsigned ident)
{
    for (int i = 0; i < t->nsignals; i++) {
        if (t->sig[i].kind == LIVE_SIG && t->sig[i].service == service && t->sig[i].ident == ident) {
            return i;
        }
    }
    return -1;
}

/* One identifier of an answer: its value, or nothing when the formula fails. Returns the bytes used, 0 to stop. */
static unsigned apply(live_state_t *s, uint8_t service, unsigned ident, const uint8_t *data, unsigned avail)
{
    int i = polled(s->table, service, ident);
    if (i < 0 || avail < s->table->sig[i].nbytes) {
        return 0;
    }
    double v;
    if (eval(s, &s->table->sig[i], data, &v)) {
        s->value[i] = v;
        s->has[i] = true;
        note(s, (uint16_t)i);
    } else {
        s->formula_errors++;
    }
    return s->table->sig[i].nbytes;
}

static void answer(live_state_t *s, const uint8_t *p, unsigned len)
{
    unsigned from = s->nupdated;
    unsigned pos = 1;
    if (p[0] == OBD_POSITIVE) {
        while (pos < len) {
            uint8_t pid = p[pos];
            unsigned used;
            if (pid % 0x20 == 0) {
                used = 4; /* mask of supported PIDs; a shorter one ends the answer anyway */
            } else {
                used = apply(s, 0x01, pid, p + pos + 1, len - pos - 1);
            }
            if (used == 0) {
                break;
            }
            pos += 1 + used;
        }
    } else if (p[0] == UDS_READ_POSITIVE) {
        while (pos + 2 <= len) {
            unsigned did = (unsigned)p[pos] << 8 | p[pos + 1];
            unsigned used = apply(s, 0x22, did, p + pos + 2, len - pos - 2);
            if (used == 0) {
                break;
            }
            pos += 2 + used;
        }
    }
    if (s->nupdated > from) {
        derive(s, from);
    }
}

static void broadcast(live_state_t *s, double ts, uint32_t id, const uint8_t *data, uint8_t dlc)
{
    const live_table_t *t = s->table;
    unsigned lo = 0;
    unsigned hi = t->nbc;
    while (lo < hi) {
        unsigned mid = (lo + hi) / 2;
        if (t->bc_id[mid] < id) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    unsigned from = s->nupdated;
    for (unsigned j = lo; j < t->nbc && t->bc_id[j] == id; j++) {
        uint16_t i = t->bc_sig[j];
        const live_signal_t *b = &t->sig[i];
        if (dlc < b->nbytes || (s->has[i] && ts - s->changed_at[i] < b->min_period)) {
            continue;
        }
        double v;
        if (!eval(s, b, data, &v)) {
            s->formula_errors++;
            continue;
        }
        if (!s->has[i] || s->value[i] != v) {
            s->value[i] = v;
            s->has[i] = true;
            s->changed_at[i] = ts;
            note(s, i);
        }
    }
    if (s->nupdated > from) {
        derive(s, from);
    }
}

/* The flow's sample: a value of its rate or per signal, NaN for "no value". */
static void flow_set(live_state_t *s, uint16_t i, double v)
{
    s->value[i] = v;
    s->has[i] = true;
    note(s, i);
}

/* Rate * factor * scale over the mean of the speed samples of the last `span` seconds; NaN below min_speed. The sum
 * is CPython's sum() of floats (3.12 and later): Neumaier's compensated summation, the compensation added at the end
 * when it is finite and not zero. */
static double flow_per(const live_state_t *s, double rate, double ts, double span)
{
    const live_table_t *t = s->table;
    double sum = 0.0;
    double c = 0.0;
    unsigned n = 0;
    for (unsigned k = 0; k < s->flow.nspeeds; k++) {
        unsigned j = (s->flow.speed_first + k) % LIVE_FLOW_RING;
        if (s->flow.speed_ts[j] >= ts - span) {
            double x = s->flow.speed[j];
            double sx = sum + x;
            c += fabs(sum) >= fabs(x) ? (sum - sx) + x : (x - sx) + sum;
            sum = sx;
            n++;
        }
    }
    if (c != 0.0 && isfinite(c)) {
        sum += c;
    }
    double mean = n > 0 ? sum / n : NAN;
    return mean >= t->flow.min_speed ? rate * t->flow.factor * t->flow.scale / mean : NAN;
}

static void flow_speed(live_state_t *s, double ts, double v)
{
    if (s->flow.nspeeds == LIVE_FLOW_RING) {
        s->flow.speed_first = (uint8_t)((s->flow.speed_first + 1u) % LIVE_FLOW_RING);
        s->flow.nspeeds--;
    }
    unsigned j = (s->flow.speed_first + s->flow.nspeeds) % LIVE_FLOW_RING;
    s->flow.speed_ts[j] = ts;
    s->flow.speed[j] = v;
    s->flow.nspeeds++;
    while (ts - s->flow.speed_ts[s->flow.speed_first] > s->table->flow.window) {
        s->flow.speed_first = (uint8_t)((s->flow.speed_first + 1u) % LIVE_FLOW_RING);
        s->flow.nspeeds--;
    }
}

/* A new counter value: its step kept, the window slid, and the rate given when due. */
static void flow_count(live_state_t *s, double ts, double v)
{
    const live_table_t *t = s->table;
    if (!s->flow.started) {
        s->flow.started = true;
        s->flow.prev_ts = ts;
        s->flow.prev_value = v;
        s->flow.since = ts;
        return;
    }
    double last_ts = s->flow.prev_ts;
    double last_value = s->flow.prev_value;
    s->flow.prev_ts = ts;
    s->flow.prev_value = v;
    s->flow.in_gap = false;
    if (ts - last_ts > t->flow.gap) {
        s->flow.nsteps = 0;
        s->flow.since = ts - t->flow.restart;
    }
    double div;
    double step;
    py_divmod(v - last_value, t->flow.modulo, &div, &step);
    if (step <= t->flow.max_step) {
        if (s->flow.nsteps == LIVE_FLOW_RING) {
            s->flow.step_first = (uint8_t)((s->flow.step_first + 1u) % LIVE_FLOW_RING);
            s->flow.nsteps--;
        }
        unsigned j = (s->flow.step_first + s->flow.nsteps) % LIVE_FLOW_RING;
        s->flow.step_ts[j] = ts;
        s->flow.step[j] = step;
        s->flow.nsteps++;
    }
    while (s->flow.nsteps > 0 && ts - s->flow.step_ts[s->flow.step_first] >= t->flow.window) {
        s->flow.step_first = (uint8_t)((s->flow.step_first + 1u) % LIVE_FLOW_RING);
        s->flow.nsteps--;
    }
    double span = fmin(t->flow.window, ts - s->flow.since);
    if (span < t->flow.min_span || (s->flow.emitted && ts - s->flow.last_emit < t->flow.emit_every)) {
        return;
    }
    s->flow.emitted = true;
    s->flow.last_emit = ts;
    double sum = 0.0;
    for (unsigned k = 0; k < s->flow.nsteps; k++) {
        sum += s->flow.step[(s->flow.step_first + k) % LIVE_FLOW_RING];
    }
    double rate = sum / span;
    flow_set(s, t->flow.rate, rate);
    if (t->flow.per != LIVE_NO_SIGNAL) {
        flow_set(s, t->flow.per, flow_per(s, rate, ts, span));
    }
}

/* The flow after the samples of one frame, then the drop to 0 once the counter has been still for `gap` seconds. */
static void flow(live_state_t *s, double ts)
{
    const live_table_t *t = s->table;
    if (t->flow.rate == LIVE_NO_SIGNAL) {
        return;
    }
    unsigned n = s->nupdated;
    for (unsigned k = 0; k < n; k++) {
        uint16_t i = s->updated[k];
        if (t->flow.per != LIVE_NO_SIGNAL && i == t->flow.speed) {
            flow_speed(s, ts, s->value[i]);
        } else if (i == t->flow.counter) {
            flow_count(s, ts, s->value[i]);
        }
    }
    if (s->flow.started && !s->flow.in_gap && ts - s->flow.prev_ts > t->flow.gap) {
        s->flow.in_gap = true;
        flow_set(s, t->flow.rate, 0.0);
        if (t->flow.per != LIVE_NO_SIGNAL) {
            flow_set(s, t->flow.per, flow_per(s, 0.0, ts, t->flow.window));
        }
    }
}

unsigned live_frame(live_state_t *s, double ts, uint32_t id, const uint8_t *data, uint8_t dlc)
{
    s->nupdated = 0;
    if (dlc > 8) {
        dlc = 8;
    }
    if (id >= SF_RESPONSE_FIRST && id <= SF_RESPONSE_LAST && dlc > 0 && data[0] >> 4 == 0) {
        unsigned len = data[0] & 0x0Fu;
        if (len > 0 && len <= (unsigned)dlc - 1u) {
            answer(s, data + 1, len);
        }
    }
    broadcast(s, ts, id, data, dlc);
    flow(s, ts);
    return s->nupdated;
}

/* ---------------------------------------------------------------------------------------------------------------- */
/* Shown values                                                                                                       */

bool live_format(const live_state_t *s, unsigned output, char text[LIVE_VALUE_CHARS + 1])
{
    const live_output_t *o = &s->table->out[output];
    for (unsigned i = 0; i < o->nsources; i++) {
        if (!s->has_kept[output][i]) {
            continue;
        }
        double v = s->kept[output][i] * o->src[i].factor + o->src[i].offset;
        if (o->has_cap && o->cap < v) {
            v = o->cap; /* Python's min(value, cap): the value unless the cap is smaller */
        }
        if (!isfinite(v)) {
            continue;
        }
        char buf[64];
        int n = snprintf(buf, sizeof buf, "%.*f", (int)o->digits, v);
        if (n <= 0 || (size_t)n >= sizeof buf) {
            return false;
        }
        const char *start = buf;
        if (buf[0] == '-' && strspn(buf + 1, "0.") == (size_t)n - 1u) {
            start++; /* "-0.0" */
            n--;
        }
        if ((size_t)n > LIVE_VALUE_CHARS) {
            return false;
        }
        memcpy(text, start, (size_t)n + 1u);
        return true;
    }
    return false;
}

size_t live_packet(const live_state_t *s, uint32_t seq, const char *extra, char *buf, size_t cap)
{
    if (cap > LIVE_PACKET_MAX) {
        cap = LIVE_PACKET_MAX;
    }
    int n = snprintf(buf, cap, "DCL1 %lu\n", (unsigned long)seq);
    if (n < 0 || (size_t)n >= cap) {
        return 0;
    }
    size_t len = (size_t)n;
    for (unsigned i = 0; i < s->table->noutputs; i++) {
        char v[LIVE_VALUE_CHARS + 1];
        if (!live_format(s, i, v)) {
            continue;
        }
        n = snprintf(buf + len, cap - len, "%s %s\n", s->table->out[i].key, v);
        if (n < 0 || (size_t)n >= cap - len) {
            return 0;
        }
        len += (size_t)n;
    }
    if (extra != NULL) {
        size_t e = strlen(extra);
        if (e >= cap - len) {
            return 0;
        }
        memcpy(buf + len, extra, e + 1u);
        len += e;
    }
    return len;
}
