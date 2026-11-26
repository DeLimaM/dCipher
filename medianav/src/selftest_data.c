/* Data for selftest.c, in a separate object so that its references cross object files. */
#include "wince.h"

int big[20000];

const WCHAR *const greetings[] = {L"hello", L"world"};

void fill_big(void)
{
    for (int i = 0; i < 20000; i++)
        big[i] = 3 * i + 1;
}
