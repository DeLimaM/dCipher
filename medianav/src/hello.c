/*
 * First program for the MediaNav: a full-screen window with a text, closed by a tap anywhere or after 60 s.
 *
 * Every step is appended to the log next to the executable (log.c).
 */
#include "app.h"
#include "log.h"

#define CLOSE_AFTER_MS 60000
#define TIMER_ID 1

static unsigned paints;
static HFONT big_font;

static void paint(HWND window)
{
    PAINTSTRUCT ps;
    HDC dc = BeginPaint(window, &ps);
    RECT all = {0, 0, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN)};
    HBRUSH background = CreateSolidBrush(RGB(16, 24, 32));
    FillRect(dc, &all, background);
    DeleteObject(background);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, RGB(255, 176, 0));
    HGDIOBJ previous = SelectObject(dc, big_font);
    RECT top = all;
    top.bottom = all.bottom / 2;
    DrawTextW(dc, L"dCipher", -1, &top, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    SelectObject(dc, previous);
    SetTextColor(dc, RGB(230, 230, 230));
    WCHAR info[96];
    wsprintfW(info, L"%dx%d, paint %u, tap to close", all.right, all.bottom, ++paints);
    RECT bottom = all;
    bottom.top = all.bottom / 2;
    DrawTextW(dc, info, -1, &bottom, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    EndPaint(window, &ps);
    log_wide(info);
}

static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam)
{
    switch (message) {
    case WM_PAINT:
        paint(window);
        return 0;
    case WM_ERASEBKGND:
        return 1;
    case WM_LBUTTONDOWN:
        log_line("tap");
        DestroyWindow(window);
        return 0;
    case WM_TIMER:
        log_line("timeout");
        DestroyWindow(window);
        return 0;
    case WM_DESTROY:
        KillTimer(window, TIMER_ID);
        PostQuitMessage(0);
        return 0;
    default:
        return DefWindowProcW(window, message, wparam, lparam);
    }
}

int app_main(HINSTANCE instance)
{
    log_init(L"\\MD\\hello.log");
    log_line("start");
    LOGFONTW font = {0};
    font.lfHeight = -96;
    font.lfWeight = FW_BOLD;
    big_font = CreateFontIndirectW(&font);
    WNDCLASSW cls = {0};
    cls.lpfnWndProc = window_proc;
    cls.hInstance = instance;
    cls.lpszClassName = L"dCipherHello";
    if (!RegisterClassW(&cls)) {
        log_line("RegisterClassW failed");
        return 1;
    }
    int width = GetSystemMetrics(SM_CXSCREEN);
    int height = GetSystemMetrics(SM_CYSCREEN);
    HWND window = CreateWindowExW(0, cls.lpszClassName, L"dCipher", WS_POPUP | WS_VISIBLE, 0, 0, width, height, NULL,
                                  NULL, instance, NULL);
    if (!window) {
        log_line("CreateWindowExW failed");
        return 2;
    }
    log_line("window created");
    SetForegroundWindow(window);
    SetTimer(window, TIMER_ID, CLOSE_AFTER_MS, NULL);
    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    DeleteObject(big_font);
    log_line("exit");
    return 0;
}
