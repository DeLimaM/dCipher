/*
 * The Waveshare ESP32-S3-RS485-CAN board as the MediaNav's USB key: a mass storage device on the native USB
 * (GPIO19/20) whose sectors come from the key disk (../core/keydisk.c). The program on the key is dash.exe, embedded
 * at build time; the record is the demo drive (../core/record.c), ten steps a second from power on. The CAN
 * transceiver is not used.
 *
 * Writes from the unit go to an overlay in PSRAM (4096 sectors). The key is shown write protected when there is no
 * overlay (no PSRAM, or KEY_READ_ONLY=1 at build time): a failed write stops dash.exe for good, so the unit must
 * never get one while the overlay has room to spare.
 */
#include <string.h>

#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_private/usb_phy.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "keydisk.h"
#include "record.h"
#include "tusb.h"

#ifndef KEY_READ_ONLY
#define KEY_READ_ONLY 0
#endif

#define RATE 10
#define PSRAM_SLOTS 4096

static const char *TAG = "medianav-key";

extern const uint8_t dash_start[] asm("_binary_dash_exe_start");
extern const uint8_t dash_end[] asm("_binary_dash_exe_end");

static keydisk disk;
static bool writable;

static void demo_record(void *context, uint8_t *out)
{
    (void)context;
    uint32_t step = (uint32_t)(esp_timer_get_time() / (1000000 / RATE));
    record_value values[RECORD_DEMO_VALUES];
    record_demo(step, RATE, values);
    record_encode(step + 1, values, RECORD_DEMO_VALUES, out);
}

/* The overlay in PSRAM, or none (0 slots). */
static uint32_t allocate_overlay(uint8_t **data, uint32_t **lba)
{
    if (KEY_READ_ONLY)
        return 0;
    *data = heap_caps_malloc(PSRAM_SLOTS * KEYDISK_SECTOR, MALLOC_CAP_SPIRAM);
    *lba = heap_caps_malloc(PSRAM_SLOTS * sizeof **lba, MALLOC_CAP_SPIRAM);
    if (*data && *lba)
        return PSRAM_SLOTS;
    heap_caps_free(*data);
    heap_caps_free(*lba);
    *data = NULL;
    *lba = NULL;
    return 0;
}

/* Mass storage callbacks, called from the TinyUSB task. */

/* Sense data of the last failed read or write. TinyUSB answers a failed READ(10)/WRITE(10) with "medium not
 * present" whatever the callback set; the host asks for the sense right after the failure, and
 * tud_msc_request_sense_cb puts this one back. */
static uint8_t failure[3];

static int32_t fail(uint8_t key, uint8_t code, uint8_t qualifier)
{
    failure[0] = key;
    failure[1] = code;
    failure[2] = qualifier;
    return -1;
}

int32_t tud_msc_request_sense_cb(uint8_t lun, void *buffer, uint16_t bufsize)
{
    (void)lun, (void)bufsize;
    if (failure[0]) {
        scsi_sense_fixed_resp_t *sense = buffer;
        sense->sense_key = failure[0] & 0x0F;
        sense->add_sense_code = failure[1];
        sense->add_sense_qualifier = failure[2];
        failure[0] = 0;
    }
    return sizeof(scsi_sense_fixed_resp_t);
}

void tud_msc_inquiry_cb(uint8_t lun, uint8_t vendor_id[8], uint8_t product_id[16], uint8_t product_rev[4])
{
    (void)lun;
    memcpy(vendor_id, "dCipher ", 8);
    memcpy(product_id, "MediaNav key    ", 16);
    memcpy(product_rev, "1.0 ", 4);
}

bool tud_msc_test_unit_ready_cb(uint8_t lun)
{
    (void)lun;
    return true;
}

void tud_msc_capacity_cb(uint8_t lun, uint32_t *block_count, uint16_t *block_size)
{
    (void)lun;
    *block_count = KEYDISK_SECTORS;
    *block_size = KEYDISK_SECTOR;
}

bool tud_msc_start_stop_cb(uint8_t lun, uint8_t power_condition, bool start, bool load_eject)
{
    (void)lun, (void)power_condition, (void)start, (void)load_eject;
    return true;
}

bool tud_msc_is_writable_cb(uint8_t lun)
{
    (void)lun;
    return writable;
}

int32_t tud_msc_read10_cb(uint8_t lun, uint32_t lba, uint32_t offset, void *buffer, uint32_t bufsize)
{
    (void)lun;
    failure[0] = 0;
    if (offset || bufsize % KEYDISK_SECTOR)
        return fail(SCSI_SENSE_ILLEGAL_REQUEST, 0x24, 0x00); /* invalid field in CDB */
    for (uint32_t done = 0; done < bufsize; done += KEYDISK_SECTOR)
        if (keydisk_read(&disk, lba + done / KEYDISK_SECTOR, (uint8_t *)buffer + done) != KEYDISK_OK)
            return fail(SCSI_SENSE_ILLEGAL_REQUEST, 0x21, 0x00); /* LBA out of range */
    return (int32_t)bufsize;
}

int32_t tud_msc_write10_cb(uint8_t lun, uint32_t lba, uint32_t offset, uint8_t *buffer, uint32_t bufsize)
{
    (void)lun;
    failure[0] = 0;
    if (!writable)
        return fail(SCSI_SENSE_DATA_PROTECT, 0x27, 0x00); /* write protected */
    if (offset || bufsize % KEYDISK_SECTOR)
        return fail(SCSI_SENSE_ILLEGAL_REQUEST, 0x24, 0x00);
    for (uint32_t done = 0; done < bufsize; done += KEYDISK_SECTOR) {
        int outcome = keydisk_write(&disk, lba + done / KEYDISK_SECTOR, buffer + done);
        if (outcome == KEYDISK_FULL)
            return fail(SCSI_SENSE_MEDIUM_ERROR, 0x03, 0x00); /* write fault */
        if (outcome != KEYDISK_OK)
            return fail(SCSI_SENSE_ILLEGAL_REQUEST, 0x21, 0x00);
    }
    return (int32_t)bufsize;
}

/* Commands outside TinyUSB's built-in list: SYNCHRONIZE CACHE has nothing to do, the rest is refused. */
int32_t tud_msc_scsi_cb(uint8_t lun, uint8_t const scsi_cmd[16], void *buffer, uint16_t bufsize)
{
    (void)buffer, (void)bufsize;
    if (scsi_cmd[0] == 0x35)
        return 0;
    tud_msc_set_sense(lun, SCSI_SENSE_ILLEGAL_REQUEST, 0x20, 0x00); /* invalid command */
    return -1;
}

static void usb_task(void *argument)
{
    (void)argument;
    tusb_rhport_init_t init = {.role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_FULL};
    if (!tusb_rhport_init(0, &init)) {
        ESP_LOGE(TAG, "TinyUSB init failed");
        vTaskDelete(NULL);
    }
    for (;;)
        tud_task();
}

void app_main(void)
{
    uint8_t *overlay = NULL;
    uint32_t *overlay_lba = NULL;
    uint32_t slots = allocate_overlay(&overlay, &overlay_lba);
    int outcome = keydisk_init(&disk, dash_start, (uint32_t)(dash_end - dash_start), demo_record, NULL, overlay,
                               overlay_lba, slots);
    if (outcome != KEYDISK_OK) {
        ESP_LOGE(TAG, "key disk: %d", outcome);
        return;
    }
    writable = slots > 0;
    ESP_LOGI(TAG, "dash.exe %u bytes, record at LBA %u, overlay %u sectors%s", (unsigned)disk.exe_size,
             (unsigned)keydisk_record_lba(&disk), (unsigned)slots, writable ? "" : ", write protected");
    usb_phy_handle_t phy = NULL;
    usb_phy_config_t phy_config = {
        .controller = USB_PHY_CTRL_OTG,
        .target = USB_PHY_TARGET_INT,
        .otg_mode = USB_OTG_MODE_DEVICE,
        .otg_speed = USB_PHY_SPEED_FULL,
    };
    if (usb_new_phy(&phy_config, &phy) != ESP_OK) {
        ESP_LOGE(TAG, "USB PHY failed");
        return;
    }
    xTaskCreatePinnedToCore(usb_task, "usb", 4096, NULL, 5, NULL, 0);
}
