#include "tabbar.h"
#include "paint.h"

const LPCWSTR tabbar_names[BUTTON_COUNT] = {L"Home", L"Drive", L"Stats", L"Debug"};
static const short sides[BUTTON_COUNT][2] = {{2, 106}, {110, 338}, {341, 569}, {571, 799}};

void tabbar_draw(HDC dc, int open)
{
    static const POINT house[] = {{54, 430}, {74, 448}, {67, 448}, {67, 463}, {58, 463}, {58, 453},
                                  {50, 453}, {50, 463}, {41, 463}, {41, 448}, {34, 448}};
    fill(dc, 0, TAB_BAR_TOP, SCREEN_W, SCREEN_H, C_BLACK);
    SetBkMode(dc, TRANSPARENT);
    for (int i = 0; i < BUTTON_COUNT; i++) {
        int left = sides[i][0], right = sides[i][1];
        if (i == open)
            fill(dc, left, 420, right, 478, C_NEUTRAL);
        else
            frame(dc, left, 420, right, 478, 2, C_BORDER);
        if (i == B_HOME)
            polygon(dc, house, sizeof house / sizeof house[0], C_LIGHT);
        else
            text_at(dc, tabbar_names[i], FONT_24, i == open ? C_BLACK : C_LIGHT, (left + right) / 2, 457,
                    ALIGN_CENTRE);
    }
}

int tabbar_hit(int x, int y)
{
    if (y < TAB_BAR_TOP)
        return -1;
    int button = 0;
    while (button + 1 < BUTTON_COUNT && x >= (sides[button][1] + sides[button + 1][0]) / 2)
        button++;
    return button;
}
