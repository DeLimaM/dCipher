/*
 * Host test of medianav/src/home.c, built with AddressSanitizer: reads each 16-bit BMP named on the command line (the
 * layout winprobe.exe writes its screen captures in: 5-6-5 bit fields, rows from the bottom) and prints one line
 * per file, "home" or "other". Each 5 or 6 bit channel is widened to 8 bits by repeating its high bits.
 */
#include "home.h"

int printf(const char *, ...);
int open(const char *, int, ...);
long read(int, void *, unsigned long);
int close(int);

#define MAX_SIZE (54 + 12 + 800 * 480 * 2)

static unsigned char file[MAX_SIZE];

typedef struct {
    const unsigned char *bits;
    int width, height;
    unsigned stride;
} Image;

static unsigned u32(const unsigned char *p)
{
    return p[0] | p[1] << 8 | p[2] << 16 | (unsigned)p[3] << 24;
}

static COLORREF pixel(void *context, int x, int y)
{
    const Image *image = context;
    if (x < 0 || y < 0 || x >= image->width || y >= image->height)
        return CLR_INVALID;
    const unsigned char *p = image->bits + (unsigned)(image->height - 1 - y) * image->stride + (unsigned)x * 2;
    unsigned value = p[0] | p[1] << 8;
    unsigned red = value >> 11 & 31, green = value >> 5 & 63, blue = value & 31;
    return RGB(red << 3 | red >> 2, green << 2 | green >> 4, blue << 3 | blue >> 2);
}

int main(int argc, char **argv)
{
    for (int i = 1; i < argc; i++) {
        int fd = open(argv[i], 0);
        if (fd < 0)
            return 2;
        long size = read(fd, file, sizeof file);
        close(fd);
        if (size < 54 || file[0] != 'B' || file[1] != 'M' || file[28] != 16)
            return 3;
        Image image = {file + u32(file + 10), (int)u32(file + 18), (int)u32(file + 22), 0};
        image.stride = ((unsigned)image.width * 2 + 3) & ~3u;
        unsigned end = u32(file + 10) + image.stride * (unsigned)image.height;
        if (image.width <= 0 || image.height <= 0 || end > (unsigned)size)
            return 4;
        printf("%s\n", home_shown(pixel, &image, 0) ? "home" : "other");
    }
    return 0;
}
