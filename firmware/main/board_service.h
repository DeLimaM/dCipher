/* USB service commands in bridge mode ("X…", CAN channel closed): board, sleep and archive status. */
#pragma once

#include <stddef.h>

typedef void (*board_service_write_t)(void *ctx, const char *buf, size_t len);

void board_service_init(board_service_write_t write);
void board_service_line(void *ctx, const char *line, size_t len);
