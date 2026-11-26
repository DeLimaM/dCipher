/* Desktop Windows entry point (x86-64, run under Wine): no arguments, the process ends with ExitProcess. */
#include "app.h"

HINSTANCE WINAPI GetModuleHandleW(LPCWSTR);
void WINAPI ExitProcess(UINT);

void WinMainCRTStartup(void)
{
    ExitProcess((UINT)app_main(GetModuleHandleW(NULL)));
}
