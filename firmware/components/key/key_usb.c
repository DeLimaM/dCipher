/*
 * The MediaNav's USB key on the native USB of an ESP32-S3: a mass storage device whose sectors come from the key disk
 * (core/keydisk.c). The program on the key is dash.exe, embedded at build time; the record holds the values decoded
 * from the bus (key_bus.h).
 *
 * Writes from the unit go to an overlay in PSRAM (4096 sectors). The key is shown write protected when there is no
 * overlay (no memory for it): a failed write stops dash.exe for good, so the unit must never get one while the
 * overlay has room to spare.
 *
 * The probe (core/probe.c) follows the unit's reads and the dashboard's log over this power on, shown in report.txt on
 * the key; nothing is kept in NVS, which holds the board's settings.
 * Everything that touches the disk or the probe runs in the TinyUSB task: the callbacks, the log read and the saves.
 */
#include <string.h>

#include "esp_attr.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_private/usb_phy.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "keydisk.h"
#include "key_bus.h"
#include "key_usb.h"
#include "probe.h"
#include "record.h"
#include "tusb.h"

#define PSRAM_SLOTS 4096
/* A save (the dashboard's log read into the probe) stalls the key for its length: once a minute when something changed,
 * every ten minutes otherwise. */
#define SAVE_CHANGED_MS 60000u
#define SAVE_IDLE_MS 600000u
#define LOG_MAX (512u * 1024)
#define DASH_LOG "ULC2_recovery.log"
/* The journal: what the recorder writes into the trip. The log leaves room for the USB events, which cannot wait. */
#define NOTES 128u
#define NOTES_FOR_USB 16u
#define LOG_PASS 256u         /* bytes of the log taken at once, between two transfers */
#define LOG_SETTLED_MS 20u    /* the unit writes a line, then its folder entry: read once it is done */
#define READS_STOPPED_MS 2000u

static const char *TAG = "medianav-key";

extern const uint8_t dash_start[] asm("_binary_dash_exe_start");
extern const uint8_t dash_end[] asm("_binary_dash_exe_end");

/* The largest statics in PSRAM when the board's build allows it (CONFIG_SPIRAM_ALLOW_BSS_SEG_EXTERNAL_MEMORY): only
 * tasks touch them, never with the flash cache off. */
EXT_RAM_BSS_ATTR static keydisk disk;
static bool writable;
static bool started;
static key_usb_config hooks;

EXT_RAM_BSS_ATTR static probe_stats current;
static uint8_t *log_buffer;

static uint32_t now_ms(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000);
}

/* The last record decoded from the bus; without decoding, a record with no value (dash.exe shows the link lost). */
static void bus_record(void *context, uint8_t *out)
{
    (void)context;
    uint32_t seq = key_bus_record(out);
    if (seq == 0) {
        seq = 1;
        record_encode(seq, NULL, 0, out);
    }
    probe_read(&current, now_ms(), seq);
}

/* The link's and the values' counters into the probe. */
static void take_counters(void)
{
    probe_link link;
    key_bus_snapshot(&link);
    probe_set_link(&current, &link);
    probe_values values;
    key_bus_values(&values);
    probe_set_values(&current, &values);
}

static void report(void *context, uint8_t *out)
{
    (void)context;
    current.uptime_ms = now_ms();
    take_counters();
    probe_report(&current, out, KEYDISK_REPORT);
}

static void save(void)
{
    if (log_buffer) {
        uint32_t size = 0;
        if (keydisk_file(&disk, DASH_LOG, log_buffer, LOG_MAX, &size) == KEYDISK_OK)
            probe_log(&current, log_buffer, size < LOG_MAX ? size : LOG_MAX);
    }
    uint32_t start = now_ms();
    current.uptime_ms = start;
    take_counters();
    probe_saved(&current, start, now_ms());
}

static bool save_wanted;

static QueueHandle_t notes; /* in PSRAM; NULL: no journal */
static keydisk_tail log_tail;
static uint32_t last_write_ms;

static void note(uint8_t kind, const uint8_t *data, uint8_t len)
{
    key_note n = {.kind = kind, .len = len};
    memcpy(n.data, data, len);
    if (notes)
        xQueueSend(notes, &n, 0);
}

static void note_unit(uint8_t what)
{
    note(KEY_NOTE_UNIT, &what, 1);
}

/* The dashboard's new log lines, as far as the queue has room: what does not fit is read later, nothing is skipped. */
static void follow_log(void)
{
    static uint32_t seen_writes;
    if (!notes || disk.writes == seen_writes || now_ms() - last_write_ms < LOG_SETTLED_MS)
        return;
    if (NOTES - uxQueueMessagesWaiting(notes) < NOTES_FOR_USB + LOG_PASS / KEY_NOTE_MAX)
        return;
    uint8_t text[LOG_PASS];
    uint32_t n = keydisk_follow(&disk, DASH_LOG, &log_tail, text, sizeof text);
    if (!n)
        seen_writes = disk.writes;
    for (uint32_t at = 0; at < n; at += KEY_NOTE_MAX)
        note(KEY_NOTE_LOG, text + at, (uint8_t)(n - at < KEY_NOTE_MAX ? n - at : KEY_NOTE_MAX));
}

/* The dashboard reads the record without a pause: when it no longer does, it has stopped, whatever it wrote. */
static void watch_reads(void)
{
    static uint32_t seen, last_ms;
    static bool reading;
    if (current.reads != seen) {
        seen = current.reads;
        last_ms = now_ms();
        if (!reading)
            note_unit(KEY_UNIT_READS);
        reading = true;
    } else if (reading && now_ms() - last_ms >= READS_STOPPED_MS) {
        note_unit(KEY_UNIT_SILENT);
        reading = false;
    }
}

bool key_usb_note(key_note *out)
{
    return notes && xQueueReceive(notes, out, 0) == pdTRUE;
}

/* USB events, from the TinyUSB task. A suspend may be the unit going off: saved at once. */
void tud_mount_cb(void)
{
    probe_usb(&current, PROBE_MOUNT, now_ms());
    note_unit(KEY_UNIT_MOUNT);
}

void tud_umount_cb(void)
{
    probe_usb(&current, PROBE_UNMOUNT, now_ms());
    note_unit(KEY_UNIT_UNMOUNT);
    save_wanted = true;
}

void tud_suspend_cb(bool remote_wakeup_en)
{
    (void)remote_wakeup_en;
    probe_usb(&current, PROBE_SUSPEND, now_ms());
    note_unit(KEY_UNIT_SUSPEND);
    save_wanted = true;
}

void tud_resume_cb(void)
{
    probe_usb(&current, PROBE_RESUME, now_ms());
    note_unit(KEY_UNIT_RESUME);
}

/* The overlay in PSRAM, or none (0 slots). */
static uint32_t allocate_overlay(uint8_t **data, uint32_t **lba)
{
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
    last_write_ms = now_ms();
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

/* Vendor requests, from the TinyUSB task: the board's hooks decide. */
bool tud_vendor_control_xfer_cb(uint8_t rhport, uint8_t stage, tusb_control_request_t const *request)
{
    if (hooks.vendor == NULL || !hooks.vendor(request->bmRequestType, request->bRequest, request->wValue,
                                              request->wIndex, request->wLength))
        return false;
    if (stage == CONTROL_STAGE_SETUP)
        return tud_control_status(rhport, request);
    if (stage == CONTROL_STAGE_ACK && hooks.vendor_done)
        hooks.vendor_done();
    return true;
}

static void usb_task(void *argument)
{
    (void)argument;
    tusb_rhport_init_t init = {.role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_FULL};
    if (!tusb_rhport_init(0, &init)) {
        ESP_LOGE(TAG, "TinyUSB init failed");
        vTaskDelete(NULL);
    }
    uint32_t last_save = now_ms(), saved_reads = 0, saved_events = 0, saved_writes = 0;
    for (;;) {
        tud_task_ext(1000, false);
        follow_log();
        watch_reads();
        uint32_t now = now_ms();
        uint32_t events = current.mounts + current.unmounts + current.suspends + current.resumes;
        bool changed = current.reads != saved_reads || events != saved_events || disk.writes != saved_writes;
        if (save_wanted || now - last_save >= (changed ? SAVE_CHANGED_MS : SAVE_IDLE_MS)) {
            save();
            save_wanted = false;
            last_save = now_ms();
            saved_reads = current.reads;
            saved_events = events;
            saved_writes = disk.writes;
        }
    }
}

bool key_usb_start(const key_usb_config *with)
{
    if (with)
        hooks = *with;
    probe_start(&current);
    uint8_t *overlay = NULL;
    uint32_t *overlay_lba = NULL;
    uint32_t slots = allocate_overlay(&overlay, &overlay_lba);
    int outcome = keydisk_init(&disk, dash_start, (uint32_t)(dash_end - dash_start),
                               bus_record, NULL, overlay, overlay_lba, slots);
    if (outcome != KEYDISK_OK) {
        ESP_LOGE(TAG, "key disk: %d", outcome);
        return false;
    }
    writable = slots > 0;
    keydisk_set_report(&disk, report, NULL);
    if (writable)
        log_buffer = heap_caps_malloc(LOG_MAX, MALLOC_CAP_SPIRAM);
    ESP_LOGI(TAG, "dash.exe %u bytes, record at LBA %u, overlay %u sectors%s", (unsigned)disk.exe_size,
             (unsigned)keydisk_record_lba(&disk), (unsigned)slots, writable ? "" : ", write protected");
    notes = xQueueCreateWithCaps(NOTES, sizeof(key_note), MALLOC_CAP_SPIRAM);
    usb_phy_handle_t phy = NULL;
    usb_phy_config_t phy_config = {
        .controller = USB_PHY_CTRL_OTG,
        .target = USB_PHY_TARGET_INT,
        .otg_mode = USB_OTG_MODE_DEVICE,
        .otg_speed = USB_PHY_SPEED_FULL,
    };
    if (usb_new_phy(&phy_config, &phy) != ESP_OK) {
        ESP_LOGE(TAG, "USB PHY failed");
        return false;
    }
    key_bus_values_start(hooks.firmware);
    if (xTaskCreatePinnedToCore(usb_task, "usb", 8192, NULL, 5, NULL, 0) != pdPASS) {
        ESP_LOGE(TAG, "no memory for the USB task");
        return false;
    }
    started = true;
    return true;
}

void key_usb_state(bool *mounted, bool *suspended)
{
    *mounted = started && tud_mounted();
    *suspended = started && tud_suspended();
}

void key_usb_detach(void)
{
    if (started)
        tud_disconnect();
}

void key_usb_stats(probe_stats *out)
{
    *out = current;
}
