/* The CAN controller (can_node.c), shared by the slcan bridge (main.c) and the standalone recorder (auto_mode.c).
 * Only one of them uses it, chosen at boot: never both at once. */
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

/* Once at boot, before anything else: the reception queue. */
void can_init(void);
bool can_open(slcan_mode_t mode);
void can_close(void);
/* Every transmission goes through slcan_tx_allowed (read-only), whoever the caller is. */
bool can_transmit(const slcan_frame_t *f);
void can_retry_pending(void);
QueueHandle_t can_rx_queue(void);
bool can_error_active(void);
bool can_bus_off(void);
uint32_t can_rx_dropped(void);
/* Frames received since boot (wraps around): compared between two readings, it tells whether the bus talks. */
uint32_t can_rx_count(void);
/* slcan F flags: latched since the last call (then cleared), plus the current error state. */
uint8_t can_status_flags(void);
/* Latches an slcan flag for the next can_status_flags (callable from an interrupt). */
void can_latch_flag(uint8_t flag);
