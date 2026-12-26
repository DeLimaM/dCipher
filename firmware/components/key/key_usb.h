/*
 * The MediaNav's USB key (key_usb.c): the disk, the probe and TinyUSB on the native USB of the ESP32-S3.
 */
#ifndef KEY_USB_H
#define KEY_USB_H

#include <stdbool.h>
#include <stdint.h>

#include "probe.h"

/* The board's settings of the key. Vendor requests on the control endpoint: TinyUSB task. */
typedef struct {
    /* A vendor request's setup packet: true accepts it (no data stage, its status stage follows), false stalls it. */
    bool (*vendor)(uint8_t request_type, uint8_t request, uint16_t value, uint16_t index, uint16_t length);
    /* The host acknowledged the status stage of an accepted request. */
    void (*vendor_done)(void);
    const char *firmware; /* version shown by the dashboard; the string stays the caller's, NULL: none shown */
} key_usb_config;

/* Once: the probe, the disk, the decoding's first record (key_bus_values_start), the native USB given to the OTG
 * controller and the TinyUSB task. config: copied; NULL (or NULL hooks): every vendor request stalled. False when the disk, the PHY or the TinyUSB task cannot start: no key on the USB. */
bool key_usb_start(const key_usb_config *config);

/* TinyUSB's state: configured by a host, and suspended (bus idle). False and false before key_usb_start. */
void key_usb_state(bool *mounted, bool *suspended);

/* The key leaves the bus (D+ pull-up off): the host sees it unplugged. Before a light sleep, which stops the USB
 * without telling the host. */
void key_usb_detach(void);

/* The probe's counters of this session as they stand, for another task (each field read once: a field may be a little
 * older than another). */
void key_usb_stats(probe_stats *out);

#endif
