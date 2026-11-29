/*
 * Host test of medianav/src/values.c, built with AddressSanitizer: parses each file named on the command line into
 * the same Values, in order, and prints one line per file: the outcome, the sequence held, then key=value for each
 * value present. A failed parse must leave the previous record's values in place.
 */
#include "values.h"

int printf(const char *, ...);
int open(const char *, int, ...);
long read(int, void *, unsigned long);
int close(int);

static char buffer[2 * VALUES_SIZE];

int main(int argc, char **argv)
{
    static Values values;
    for (int i = 1; i < argc; i++) {
        int fd = open(argv[i], 0);
        if (fd < 0)
            return 2;
        long size = read(fd, buffer, sizeof buffer);
        close(fd);
        if (size < 0)
            return 3;
        int outcome = values_parse(buffer, (unsigned)size, &values);
        printf("%s %lu", values_outcome(outcome), values.seq);
        for (unsigned id = 0; id < VALUE_COUNT; id++)
            if (values.text[id][0])
                printf(" %s=%s", value_keys[id], values.text[id]);
        printf("\n");
    }
    return 0;
}
