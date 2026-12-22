#include "trig.h"

/* Sine of each whole degree from 0 to 90, in 1/16384. */
static const short sines[91] = {
    0, 286, 572, 857, 1143, 1428, 1713, 1997, 2280, 2563, 2845, 3126, 3406,
    3686, 3964, 4240, 4516, 4790, 5063, 5334, 5604, 5872, 6138, 6402, 6664, 6924,
    7182, 7438, 7692, 7943, 8192, 8438, 8682, 8923, 9162, 9397, 9630, 9860, 10087,
    10311, 10531, 10749, 10963, 11174, 11381, 11585, 11786, 11982, 12176, 12365, 12551, 12733,
    12911, 13085, 13255, 13421, 13583, 13741, 13894, 14044, 14189, 14330, 14466, 14598, 14726,
    14849, 14968, 15082, 15191, 15296, 15396, 15491, 15582, 15668, 15749, 15826, 15897, 15964,
    16026, 16083, 16135, 16182, 16225, 16262, 16294, 16322, 16344, 16362, 16374, 16382, 16384,
};

int sine(int half_degrees)
{
    int angle = half_degrees % 720;
    if (angle < 0)
        angle += 720;
    int sign = 1;
    if (angle >= 360) {
        angle -= 360;
        sign = -1;
    }
    if (angle > 180)
        angle = 360 - angle;
    int degree = angle / 2;
    return sign * (angle % 2 ? (sines[degree] + sines[degree + 1]) / 2 : sines[degree]);
}

int cosine(int half_degrees)
{
    return sine(half_degrees + 180);
}

int integer_root(unsigned value)
{
    unsigned root = 0, bit = 1u << 30;
    while (bit > value)
        bit >>= 2;
    while (bit) {
        if (value >= root + bit) {
            value -= root + bit;
            root = (root >> 1) + bit;
        } else {
            root >>= 1;
        }
        bit >>= 2;
    }
    return (int)root;
}
