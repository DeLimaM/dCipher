#include "tabbar.h"

const LPCWSTR tabbar_names[BUTTON_COUNT] = {L"Home", L"Drive", L"Stats", L"Debug"};
static const short sides[BUTTON_COUNT][2] = {{2, 106}, {110, 338}, {341, 569}, {571, 799}};

static void house(const Canvas *c)
{
    static const POINT roof[] = {{54, 430}, {74, 448}, {34, 448}};
    polygon(c, 54, 442, roof, 3, C_LIGHT);
    fill(c, 41, 448, 50, 463, C_LIGHT);
    fill(c, 50, 448, 58, 453, C_LIGHT);
    fill(c, 58, 448, 67, 463, C_LIGHT);
}

void tabbar_draw(const Canvas *c, int open)
{
    static const RECT bar = {0, TAB_BAR_TOP, SCREEN_W, SCREEN_H};
    erase(c, &bar);
    for (int i = 0; i < BUTTON_COUNT; i++) {
        int left = sides[i][0], right = sides[i][1];
        if (i == open)
            fill(c, left, 420, right, 478, C_NEUTRAL);
        else
            frame(c, left, 420, right, 478, 2, C_BORDER);
        if (i == B_HOME)
            house(c);
        else
            text_at(c, tabbar_names[i], FONT_24, i == open ? C_BLACK : C_LIGHT, (left + right) / 2, 457,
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
