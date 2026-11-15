/* Commandes de service USB en mode pont (« X… », canal CAN fermé) : état de la carte, de la veille, de l'archive. */
#pragma once

#include <stddef.h>

typedef void (*board_service_write_t)(void *ctx, const char *buf, size_t len);

void board_service_init(board_service_write_t write);
void board_service_line(void *ctx, const char *line, size_t len);
