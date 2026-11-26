/*
 * Toolchain self-test: the code and data shapes the MIPS linker must relocate, each result written to the log.
 * The same lines are expected from the MIPS build (QEMU, the unit) and from the desktop build (Wine).
 *
 * Covered: arrays in another object with offsets beyond 0x8000, tables of pointers to strings and functions
 * (32-bit word relocations), a dense switch (jump table), initialised and zeroed writable data, a structure copy,
 * varargs with arguments on the stack.
 */
#include "app.h"
#include "log.h"

extern int big[20000];
extern const WCHAR *const greetings[];
void fill_big(void);

/* Read at run time, so that the compiler keeps the tables and the jump table instead of folding the results. */
static volatile int opaque_x = 100;
static volatile int opaque_count = 3;
static int counter = 5;
static int scratch[16384];

static int twice(int v)
{
    return 2 * v;
}

static int square(int v)
{
    return v * v;
}

static int negate(int v)
{
    return -v;
}

static int (*const ops[])(int) = {twice, square, negate};
static const char *const words[] = {"alpha", "beta", "gamma"};

typedef struct {
    int values[16];
} Block;

__attribute__((noinline)) static int dispatch(int which, int x)
{
    switch (which) {
    case 0:
        return x + 1;
    case 1:
        return x * 3;
    case 2:
        return x - 7;
    case 3:
        return x ^ 0x55;
    case 4:
        return x << 2;
    case 5:
        return x / 3;
    case 6:
        return x % 7;
    case 7:
        return ~x;
    default:
        return -1;
    }
}

__attribute__((noinline)) static int block_sum(Block block)
{
    int sum = 0;
    for (int i = 0; i < 16; i++)
        sum += block.values[i];
    return sum;
}

static void log_format(LPCWSTR format, int a, int b, int c, int d)
{
    WCHAR text[96];
    wsprintfW(text, format, a, b, c, d);
    log_wide(text);
}

int app_main(HINSTANCE instance)
{
    (void)instance;
    log_init(L"\\MD\\selftest.log");
    log_line("selftest start");

    fill_big();
    log_format(L"big %d %d %d", big[3], big[15000], big[19999], 0);

    WCHAR text[96];
    wsprintfW(text, L"greetings %s %s", greetings[0], greetings[1]);
    log_wide(text);

    int applied[3];
    for (int i = 0; i < opaque_count; i++)
        applied[i] = ops[i](7);
    log_format(L"ops %d %d %d", applied[0], applied[1], applied[2], 0);

    char line[64];
    unsigned n = 0;
    for (int w = 0; w < opaque_count; w++) {
        for (const char *p = words[w]; *p; p++)
            line[n++] = *p;
        line[n++] = w < 2 ? ' ' : 0;
    }
    log_line(line);

    int results[9];
    for (int i = 0; i < 9; i++)
        results[i] = dispatch(i, opaque_x);
    log_format(L"switch %d %d %d %d", results[0], results[1], results[2], results[3]);
    log_format(L"switch %d %d %d %d", results[4], results[5], results[6], results[7]);
    log_format(L"switch default %d", results[8], 0, 0, 0);

    counter += 3;
    scratch[3] = 4;
    scratch[16000] = 77;
    log_format(L"data %d %d", counter, scratch[3] + scratch[16000] + scratch[100], 0, 0);

    Block block;
    for (int i = 0; i < 16; i++)
        block.values[i] = i + 1;
    log_format(L"block %d", block_sum(block), 0, 0, 0);

    wsprintfW(text, L"varargs %d %d %d %d %d %d %u %x", 1, -2, 3, -4, 5, -6, 7u, 0xbeefu);
    log_wide(text);

    log_line("selftest done");
    return 0;
}
