/* The Xtensa exception frame (xtensa_context.h), the fields reset_info.c's panic wrapper reads. */
#pragma once

typedef struct {
    long exit;
    long pc;
    long ps;
    long a0;
    long a1;
} XtExcFrame;
