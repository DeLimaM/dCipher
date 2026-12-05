/*
 * The MediaNav's USB key (key_usb.c): the disk, the probe and TinyUSB on the native USB of the ESP32-S3.
 */
#ifndef KEY_USB_H
#define KEY_USB_H

#include <stdbool.h>

/* Once, NVS initialised: the probe's sessions, the disk, the decoding's first record (key_bus_values_start), the native
 * USB given to the OTG controller and the TinyUSB task. False when the disk or the USB cannot start: no key. */
bool key_usb_start(void);

#endif
