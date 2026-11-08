/* Accès au contrôleur CAN partagé par le pont slcan (main.c) et l'enregistreur autonome (auto_mode.c).
 * Un seul des deux s'en sert, choisi au démarrage : jamais les deux à la fois. */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "slcan.h"

typedef struct {
    slcan_frame_t frame;
    uint16_t ts_ms;
} rx_item_t;

bool can_open(slcan_mode_t mode);
void can_close(void);
/* Toute émission repasse par slcan_tx_allowed (lecture seule), quel que soit l'appelant. */
bool can_transmit(const slcan_frame_t *f);
void can_retry_pending(void);
QueueHandle_t can_rx_queue(void);
bool can_error_active(void);
bool can_bus_off(void);
uint32_t can_rx_dropped(void);
