/*
 * The native USB as a serial port for the slcan bridge (USB-Serial-JTAG, /dev/ttyACM* on Linux), board.h.
 *
 * Lossless reception. The ESP-IDF driver empties the USB FIFO in its interrupt and drops the packet if its buffer is
 * full (return value of xRingbufferSendFromISR ignored, usb_serial_jtag.c v6.0.3): a burst from the host loses
 * commands, and two line fragments can get glued together (README.md). Here the RX interrupt is disabled and the FIFO
 * is only read at the caller's pace (board_usb_serial_read_fifo): FIFO full → the hardware answers NAK and the host
 * waits (USB flow control).
 */
#include "board.h"
#include "driver/usb_serial_jtag.h"
#include "esp_err.h"
#include "freertos/FreeRTOS.h"
#include "hal/usb_serial_jtag_ll.h"

#define USB_RX_BUF 1024
#define USB_TX_BUF 4096

static portMUX_TYPE s_usb_mux = portMUX_INITIALIZER_UNLOCKED;

void board_usb_serial_start(void)
{
    usb_serial_jtag_driver_config_t usb_cfg = {.tx_buffer_size = USB_TX_BUF, .rx_buffer_size = USB_RX_BUF};
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb_cfg));
    /* No transmission has happened yet: the driver interrupt does not touch int_ena at the same time; the critical
     * section protects against the same core on principle. */
    portENTER_CRITICAL(&s_usb_mux);
    usb_serial_jtag_ll_disable_intr_mask(USB_SERIAL_JTAG_INTR_SERIAL_OUT_RECV_PKT);
    portEXIT_CRITICAL(&s_usb_mux);
}

int board_usb_serial_read_buffered(void *buf, size_t size)
{
    return usb_serial_jtag_read_bytes(buf, (uint32_t)size, 0);
}

size_t board_usb_serial_read_fifo(void *buf, size_t size)
{
    return usb_serial_jtag_ll_read_rxfifo(buf, (uint32_t)size);
}

int board_usb_serial_write(const void *buf, size_t len, uint32_t timeout_ms)
{
    return usb_serial_jtag_write_bytes(buf, len, pdMS_TO_TICKS(timeout_ms));
}

bool board_usb_serial_connected(void)
{
    return usb_serial_jtag_is_connected();
}
