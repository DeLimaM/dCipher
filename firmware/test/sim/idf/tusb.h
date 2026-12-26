/*
 * TinyUSB's device stack as the MediaNav key uses it (components/key/key_usb.c), with TinyUSB's names, types and fields;
 * implemented by sim_usb.c, where the host on the other end of the cable is scripted. The key defines the callbacks
 * declared here; the stack calls them from tud_task_ext alone, in the task that runs it.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

typedef enum { TUSB_ROLE_INVALID, TUSB_ROLE_DEVICE, TUSB_ROLE_HOST } tusb_role_t;
typedef enum { TUSB_SPEED_FULL, TUSB_SPEED_LOW, TUSB_SPEED_HIGH } tusb_speed_t;

typedef struct {
    tusb_role_t role;
    tusb_speed_t speed;
} tusb_rhport_init_t;

typedef struct __attribute__((packed)) {
    uint8_t bmRequestType;
    uint8_t bRequest;
    uint16_t wValue;
    uint16_t wIndex;
    uint16_t wLength;
} tusb_control_request_t;

enum { CONTROL_STAGE_IDLE, CONTROL_STAGE_SETUP, CONTROL_STAGE_DATA, CONTROL_STAGE_ACK };

typedef enum {
    SCSI_SENSE_NONE = 0x00,
    SCSI_SENSE_RECOVERED_ERROR = 0x01,
    SCSI_SENSE_NOT_READY = 0x02,
    SCSI_SENSE_MEDIUM_ERROR = 0x03,
    SCSI_SENSE_HARDWARE_ERROR = 0x04,
    SCSI_SENSE_ILLEGAL_REQUEST = 0x05,
    SCSI_SENSE_UNIT_ATTENTION = 0x06,
    SCSI_SENSE_DATA_PROTECT = 0x07,
} scsi_sense_key_type_t;

typedef struct __attribute__((packed)) {
    uint8_t response_code : 7;
    uint8_t valid : 1;
    uint8_t reserved;
    uint8_t sense_key : 4;
    uint8_t : 1;
    uint8_t ili : 1;
    uint8_t end_of_medium : 1;
    uint8_t filemark : 1;
    uint32_t information;
    uint8_t add_sense_len;
    uint32_t command_specific_info;
    uint8_t add_sense_code;
    uint8_t add_sense_qualifier;
    uint8_t field_replaceable_unit_code;
    uint8_t sense_key_specific[3];
} scsi_sense_fixed_resp_t;

bool tusb_rhport_init(uint8_t rhport, const tusb_rhport_init_t *rh_init);
void tud_task_ext(uint32_t timeout_ms, bool in_isr);
bool tud_mounted(void);
bool tud_suspended(void);
bool tud_disconnect(void);
bool tud_control_status(uint8_t rhport, const tusb_control_request_t *request);
bool tud_msc_set_sense(uint8_t lun, uint8_t sense_key, uint8_t add_sense_code, uint8_t add_sense_qualifier);

/* Callbacks, defined by the key. */
void tud_mount_cb(void);
void tud_umount_cb(void);
void tud_suspend_cb(bool remote_wakeup_en);
void tud_resume_cb(void);
int32_t tud_msc_request_sense_cb(uint8_t lun, void *buffer, uint16_t bufsize);
void tud_msc_inquiry_cb(uint8_t lun, uint8_t vendor_id[8], uint8_t product_id[16], uint8_t product_rev[4]);
bool tud_msc_test_unit_ready_cb(uint8_t lun);
void tud_msc_capacity_cb(uint8_t lun, uint32_t *block_count, uint16_t *block_size);
bool tud_msc_start_stop_cb(uint8_t lun, uint8_t power_condition, bool start, bool load_eject);
bool tud_msc_is_writable_cb(uint8_t lun);
int32_t tud_msc_read10_cb(uint8_t lun, uint32_t lba, uint32_t offset, void *buffer, uint32_t bufsize);
int32_t tud_msc_write10_cb(uint8_t lun, uint32_t lba, uint32_t offset, uint8_t *buffer, uint32_t bufsize);
int32_t tud_msc_scsi_cb(uint8_t lun, uint8_t const scsi_cmd[16], void *buffer, uint16_t bufsize);
bool tud_vendor_control_xfer_cb(uint8_t rhport, uint8_t stage, tusb_control_request_t const *request);
