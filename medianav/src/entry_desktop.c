/* Desktop Windows entry point (x86-64, run under Wine): no arguments, the process ends with ExitProcess. */
#include "app.h"

HINSTANCE WINAPI GetModuleHandleW(LPCWSTR);
void WINAPI ExitProcess(UINT);

/* Referenced by the MSVC-target compiler in every object that uses floating point; the C runtime, absent here,
 * normally defines it. */
int _fltused;

void WinMainCRTStartup(void)
{
    ExitProcess((UINT)app_main(GetModuleHandleW(NULL)));
}
