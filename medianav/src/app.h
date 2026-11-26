/* Interface between a program and its platform entry point (entry_ce.c or entry_desktop.c). */
#ifndef APP_H
#define APP_H

#include "wince.h"

/* Runs the program; the return value is the process exit code. */
int app_main(HINSTANCE instance);

#endif
