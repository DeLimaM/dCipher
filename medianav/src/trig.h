/* Sine and cosine of an angle in half degrees, any sign, in 1/16384. */
#ifndef TRIG_H
#define TRIG_H

#define TRIG_ONE 16384
int sine(int half_degrees);
int cosine(int half_degrees);
/* Integer square root. */
int integer_root(unsigned value);

#endif
