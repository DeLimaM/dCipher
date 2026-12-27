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

/* What the unit does with the key, for the board's recorder. KEY_NOTE_LOG: a piece of the dashboard's log, as written,
 * cut anywhere. KEY_NOTE_UNIT: one byte below. */
enum { KEY_NOTE_LOG, KEY_NOTE_UNIT };
enum {
    KEY_UNIT_MOUNT = 1,
    KEY_UNIT_UNMOUNT,
    KEY_UNIT_SUSPEND,
    KEY_UNIT_RESUME,
    KEY_UNIT_READS,  /* the dashboard started to read the record */
    KEY_UNIT_SILENT, /* it stopped reading it */
};
#define KEY_NOTE_MAX 32u
typedef struct {
    uint8_t kind, len;
    uint8_t data[KEY_NOTE_MAX];
} key_note;

/* The next note, false when there is none. One task, never waits. Notes wait there until taken: the log then waits on
 * the disk, and USB events past the queue's end are lost. */
bool key_usb_note(key_note *out);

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
