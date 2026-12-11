/* The USB-Serial-JTAG's registers the bridge touches directly (main.c, host_task): its receive FIFO. */
#pragma once

#include <stdint.h>

#define USB_SERIAL_JTAG_INTR_SERIAL_OUT_RECV_PKT (1u << 2)

uint32_t usb_serial_jtag_ll_read_rxfifo(uint8_t *buf, uint32_t rd_len);
void usb_serial_jtag_ll_disable_intr_mask(uint32_t mask);
