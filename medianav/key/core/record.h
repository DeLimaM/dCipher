/*
 * Records of the values file (format in ../../src/values.h), written by the board: the encoder, and the demo drive
 * that tools/values_file.py also writes (the tests compare the two byte for byte).
 */
#ifndef RECORD_H
#define RECORD_H

#include <stdint.h>

#define RECORD_SIZE 1024
#define RECORD_VALUE_CHARS 11
#define RECORD_DEMO_VALUES 24

typedef struct {
    const char *key;
    char value[RECORD_VALUE_CHARS + 1];
} record_value;

/*
 * Writes one record of RECORD_SIZE bytes: header, one line per value in the given order, END line with the sum,
 * newlines up to the size. Returns 0, or -1 when seq is 0, a value is empty or the lines do not fit (`out` is then
 * left undefined).
 */
int record_encode(uint32_t seq, const record_value *values, unsigned count, uint8_t *out);

/* The demo drive at a step (`rate` steps a second): 60 s that repeat, speed up to 90 km/h and back. */
void record_demo(uint32_t step, uint32_t rate, record_value values[RECORD_DEMO_VALUES]);

#endif
