/*
 * Windows CE entry point. The loader passes the WinMain arguments in a0-a3 (as the entry point of Total Commander
 * CE shows); the primary thread then ends with ExitThread, which ends the process.
 */
#include "app.h"

void WINAPI ExitThread(DWORD);

void WinMainCRTStartup(HINSTANCE instance, HINSTANCE previous, LPWSTR command_line, int show)
{
    (void)previous;
    (void)command_line;
    (void)show;
    ExitThread((DWORD)app_main(instance));
}
