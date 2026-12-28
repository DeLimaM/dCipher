/*
 * The native USB of the WiCAN and what is plugged into it, scripted over world time.
 *
 * Key mode: TinyUSB's device stack (tusb.h) under the MediaNav key, unchanged (components/key/key_usb.c). The callbacks
 * run in tud_task_ext alone, in the key's TinyUSB task, as TinyUSB runs them. One host at a time is on the cable:
 * - the head unit (sim_head_unit, once for each time it is on): powered on, it enumerates the key, finds values.txt through the FAT as a host does,
 *   then reads it every HEAD_UNIT_READ_MS and appends its log (sim_head_unit_log) a line at a time; powered off, it cuts its port: the bus goes idle and the key sees a suspend;
 * - the laptop (sim_laptop): plugged in, it enumerates the key, then sends the bridge's vendor request (setup stage,
 *   then the status stage's acknowledgement when the key accepts it); unplugged, the key sees the host leave.
 * tud_disconnect takes the key off the bus until the board boots again.
 *
 * Bridge mode: the USB-Serial-JTAG (driver/usb_serial_jtag.h, hal/usb_serial_jtag_ll.h) with the laptop on the other
 * end while it is plugged in: lines sent at their world time (sim_laptop_send) enter the receive FIFO, and what the
 * board writes goes to a file.
 *
 * dash.exe: a small stand-in, the key's disk only serves its bytes.
 */
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "driver/usb_serial_jtag.h"
#include "esp_private/usb_phy.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "hal/usb_serial_jtag_ll.h"
#include "sim_hw.h"
#include "sim_kernel.h"
#include "tripusb.h"
#include "tusb.h"

#define HEAD_UNIT_READ_MS 50u
#define SECTOR 512u
#define RECORD_BYTES 1024u
#define MAX_LINES 16
#define MAX_HEAD 8
#define NEVER UINT64_MAX
/* The log written by the program on the head unit: a line at a time, in clusters of its own far from the key's files. */
#define LOG_EVERY_MS 100u
#define LOG_FIRST_CLUSTER 40000u
#define LOG_MAX_BYTES (64u * 1024)

__asm__(".section .rodata\n"
        ".global _binary_dash_exe_start\n"
        "_binary_dash_exe_start:\n"
        ".ascii \"MZ dash.exe stand-in for the simulated key\"\n"
        ".fill 4054, 1, 0x90\n"
        ".global _binary_dash_exe_end\n"
        "_binary_dash_exe_end:\n"
        ".previous\n");

typedef struct {
    uint64_t at_us;
    char text[SIM_LAPTOP_LINE_MAX + 2]; /* the line and its \r */
    size_t len, sent;
} line_t;

static struct {
    /* the script */
    struct {
        uint64_t on_us, off_us;
    } head[MAX_HEAD]; /* when the head unit is powered, in time order */
    size_t nhead;
    FILE *reads;
    uint64_t laptop_in_us, laptop_out_us;
    uint16_t bridge_value;
    line_t lines[MAX_LINES];
    size_t nlines;
    FILE *serial_out;
    /* the device's state */
    bool started, connected, mounted, suspended;
    bool head_unit_found; /* values.txt located since the head unit enumerated the key */
    uint32_t values_lba;
    uint64_t next_read_us;
    uint32_t fat_lba, data_lba, root_lba; /* first sector of the FAT, of the data and of the root folder */
    char log[LOG_MAX_BYTES];
    uint32_t log_size, log_written;
    uint64_t next_line_us;
    bool laptop_asked;
    bool serial_installed;
    sim_usb_stats_t stats;
} g = {.laptop_in_us = NEVER, .laptop_out_us = NEVER, .bridge_value = TU_BRIDGE_VALUE};

sim_usb_stats_t sim_usb_stats(void)
{
    return g.stats;
}

void sim_head_unit(uint64_t on_ms, uint64_t off_ms, const char *reads_path)
{
    if (g.laptop_in_us != NEVER) {
        sim_fail("head unit and laptop on the same cable");
    }
    if (g.nhead == MAX_HEAD || (g.nhead && on_ms * 1000u <= g.head[g.nhead - 1].off_us)) {
        sim_fail("head unit powered too often, or before it went off");
    }
    g.head[g.nhead].on_us = on_ms * 1000u;
    g.head[g.nhead++].off_us = off_ms == UINT64_MAX ? NEVER : off_ms * 1000u;
    if (reads_path != NULL && g.reads == NULL) {
        g.reads = fopen(reads_path, "ab");
        if (g.reads == NULL) {
            sim_fail("cannot open %s", reads_path);
        }
    }
}

void sim_head_unit_log(const char *path)
{
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        sim_fail("cannot open %s", path);
    }
    g.log_size = (uint32_t)fread(g.log, 1, sizeof(g.log), f);
    fclose(f);
}

void sim_laptop(uint64_t in_ms, uint64_t out_ms, uint16_t bridge_value, const char *serial_path)
{
    if (g.nhead) {
        sim_fail("head unit and laptop on the same cable");
    }
    g.laptop_in_us = in_ms * 1000u;
    g.laptop_out_us = out_ms == UINT64_MAX ? NEVER : out_ms * 1000u;
    g.bridge_value = bridge_value;
    if (serial_path != NULL) {
        g.serial_out = fopen(serial_path, "ab");
        if (g.serial_out == NULL) {
            sim_fail("cannot open %s", serial_path);
        }
    }
}

void sim_laptop_send(uint64_t at_ms, const char *line)
{
    if (g.nlines == MAX_LINES || strlen(line) > SIM_LAPTOP_LINE_MAX) {
        sim_fail("laptop line refused: %s", line);
    }
    line_t *l = &g.lines[g.nlines++];
    l->at_us = at_ms * 1000u;
    l->len = (size_t)snprintf(l->text, sizeof(l->text), "%s\r", line);
}

static bool between(uint64_t from_us, uint64_t to_us)
{
    uint64_t now = sim_now_us();
    return from_us <= now && now < to_us;
}

static bool head_unit_on(void)
{
    for (size_t i = 0; i < g.nhead; i++) {
        if (between(g.head[i].on_us, g.head[i].off_us)) {
            return true;
        }
    }
    return false;
}

static bool laptop_in(void)
{
    return between(g.laptop_in_us, g.laptop_out_us);
}

/* ---------------------------------------------------------------------------------------------- USB PHY ---- */

esp_err_t usb_new_phy(const usb_phy_config_t *config, usb_phy_handle_t *handle_ret)
{
    if (config->controller != USB_PHY_CTRL_OTG || config->otg_mode != USB_OTG_MODE_DEVICE) {
        sim_fail("USB PHY asked for another use than the key's");
    }
    static int phy;
    *handle_ret = (usb_phy_handle_t)(void *)&phy;
    return ESP_OK;
}

/* ------------------------------------------------------------------------------------- TinyUSB device ---- */

static uint32_t get16(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8;
}

static uint32_t get32(const uint8_t *p)
{
    return get16(p) | get16(p + 2) << 16;
}

static void read_sectors(uint32_t lba, uint8_t *buf, uint32_t size)
{
    if (tud_msc_read10_cb(0, lba, 0, buf, size) != (int32_t)size) {
        sim_fail("the key refused a read of LBA %" PRIu32, lba);
    }
    g.stats.sectors_read += size / SECTOR;
}

/* What a host does after enumerating a mass storage device, then values.txt found as a FAT32 driver finds it: the
 * partition from the MBR, the root directory's first cluster, its short entry. The file's two sectors are contiguous
 * on the key's disk (keydisk.c). */
static void find_values(void)
{
    uint8_t vendor[8], product[16], rev[4];
    tud_msc_inquiry_cb(0, vendor, product, rev);
    uint32_t blocks;
    uint16_t block_size;
    tud_msc_capacity_cb(0, &blocks, &block_size);
    if (block_size != SECTOR || !tud_msc_test_unit_ready_cb(0)) {
        sim_fail("the key is not a ready disk of 512-byte sectors");
    }
    static uint8_t s[SECTOR];
    read_sectors(0, s, SECTOR);
    uint32_t part = get32(s + 0x1C6);
    read_sectors(part, s, SECTOR);
    uint32_t reserved = get16(s + 14), fats = s[16], fat_size = get32(s + 36), root = get32(s + 44);
    uint32_t per_cluster = s[13];
    if (get16(s + 11) != SECTOR || get16(s + 22) != 0 || per_cluster == 0) {
        sim_fail("the key's partition is not FAT32 with 512-byte sectors");
    }
    uint32_t data = part + reserved + fats * fat_size;
    if (per_cluster != 1) {
        sim_fail("the key's clusters are not of one sector");
    }
    g.fat_lba = part + reserved;
    g.data_lba = data;
    g.root_lba = data + root - 2u;
    for (uint32_t i = 0; i < per_cluster; i++) {
        read_sectors(data + (root - 2u) * per_cluster + i, s, SECTOR);
        for (uint32_t e = 0; e < SECTOR; e += 32) {
            if (memcmp(s + e, "VALUES  TXT", 11) == 0) {
                uint32_t cluster = get16(s + e + 26) | get16(s + e + 20) << 16;
                g.values_lba = data + (cluster - 2u) * per_cluster;
                g.head_unit_found = true;
                return;
            }
        }
    }
    sim_fail("values.txt not found in the key's root directory");
}

/* A read of values.txt by dash.exe, kept with its world time: u64 ms, then the 1024 bytes. */
static void read_values(void)
{
    static uint8_t record[RECORD_BYTES];
    read_sectors(g.values_lba, record, RECORD_BYTES);
    g.stats.head_unit_reads++;
    if (g.reads != NULL) {
        uint64_t ms = sim_now_us() / 1000u;
        if (fwrite(&ms, sizeof(ms), 1, g.reads) != 1 || fwrite(record, RECORD_BYTES, 1, g.reads) != 1 ||
            fflush(g.reads) != 0) {
            sim_fail("cannot write the head unit's reads");
        }
    }
}

static void write_sector(uint32_t lba, uint8_t *s)
{
    if (tud_msc_write10_cb(0, lba, 0, s, SECTOR) != (int32_t)SECTOR) {
        sim_fail("the key refused a write of LBA %" PRIu32, lba);
    }
}

static void put32(uint8_t *p, uint32_t v)
{
    for (int i = 0; i < 4; i++) {
        p[i] = (uint8_t)(v >> (8 * i));
    }
}

/* The log's folder entry: its long name in two parts, then the short one. */
static void write_log_entry(void)
{
    static const char long_name[] = "ULC2_recovery.log", short_name[] = "ULC2_R~2LOG";
    static const uint8_t offsets[13] = {1, 3, 5, 7, 9, 14, 16, 18, 20, 22, 24, 28, 30};
    static uint8_t s[SECTOR];
    read_sectors(g.root_lba, s, SECTOR);
    uint32_t at = 0;
    while (at + 96 <= SECTOR && s[at] != 0 && memcmp(s + at + 64, short_name, 11) != 0) {
        at += 32;
    }
    if (at + 96 > SECTOR) {
        sim_fail("no room for the log in the key's root directory");
    }
    uint8_t sum = 0;
    for (int i = 0; i < 11; i++) {
        sum = (uint8_t)((sum >> 1 | sum << 7) + short_name[i]);
    }
    memset(s + at, 0, 96);
    for (uint32_t part = 0; part < 2; part++) {
        uint8_t *e = s + at + 32 * part;
        uint32_t from = part == 0 ? 13 : 0;
        e[0] = part == 0 ? 0x42 : 0x01;
        e[11] = 0x0F;
        e[13] = sum;
        for (uint32_t i = 0; i < 13; i++) {
            bool past = from + i >= sizeof(long_name);
            e[offsets[i]] = past ? 0xFF : (uint8_t)long_name[from + i];
            e[offsets[i] + 1] = past ? 0xFF : 0;
        }
    }
    uint8_t *e = s + at + 64;
    memcpy(e, short_name, 11);
    e[11] = 0x20;
    e[20] = LOG_FIRST_CLUSTER >> 16;
    e[26] = LOG_FIRST_CLUSTER & 0xFF;
    e[27] = LOG_FIRST_CLUSTER >> 8 & 0xFF;
    put32(e + 28, g.log_written);
    write_sector(g.root_lba, s);
}

/* The next line of the log appended as the unit's FAT driver does: the data, the FAT, then the folder entry. */
static void write_log_line(void)
{
    static uint8_t s[SECTOR];
    uint32_t from = g.log_written, to = from;
    while (to < g.log_size && g.log[to++] != '\n') {
    }
    /* From the cluster of the last byte written: full, it gets its link to the next one. */
    for (uint32_t c = (from > 0 ? from - 1u : 0) / SECTOR; c <= (to - 1) / SECTOR; c++) {
        uint32_t left = to - c * SECTOR, cluster = LOG_FIRST_CLUSTER + c;
        memset(s, 0, SECTOR);
        memcpy(s, g.log + c * SECTOR, left < SECTOR ? left : SECTOR);
        write_sector(g.data_lba + cluster - 2u, s);
        read_sectors(g.fat_lba + cluster / 128u, s, SECTOR);
        put32(s + 4u * (cluster % 128u), left <= SECTOR ? 0x0FFFFFFFu : cluster + 1u);
        write_sector(g.fat_lba + cluster / 128u, s);
    }
    g.log_written = to;
    write_log_entry();
}

/* The bridge's vendor request: the setup packet, then, when the key accepts it, the status stage acknowledged. */
static void ask_bridge(void)
{
    tusb_control_request_t request = {.bmRequestType = TU_REQUEST_TYPE, .bRequest = TU_REQUEST_BRIDGE,
                                      .wValue = g.bridge_value, .wIndex = 0, .wLength = 0};
    g.laptop_asked = true;
    if (!tud_vendor_control_xfer_cb(0, CONTROL_STAGE_SETUP, &request)) {
        g.stats.vendor_stalled++;
        return;
    }
    tud_vendor_control_xfer_cb(0, CONTROL_STAGE_ACK, &request);
    g.stats.vendor_acked++;
}

/* The host's side brought to the present: who is on the cable, enumeration, power, reads, requests. */
static void host_events(void)
{
    bool head = head_unit_on(), laptop = laptop_in();
    bool host_powered = head || laptop;
    bool host_plugged = laptop || (g.nhead && sim_now_us() >= g.head[0].on_us); /* off, the head unit's cable stays in */
    if (!g.connected) {
        return;
    }
    if (g.mounted && !host_plugged) {
        g.mounted = g.suspended = false;
        g.head_unit_found = false;
        tud_umount_cb();
    }
    if (g.suspended && head) { /* it starts again, and enumerates the key as at its first start */
        g.mounted = g.head_unit_found = false;
    }
    if (!g.mounted && host_powered) {
        g.mounted = true;
        g.suspended = false;
        g.stats.mounts++;
        tud_mount_cb();
        if (head) {
            find_values();
            g.next_read_us = sim_now_us();
        }
    }
    if (!g.mounted) {
        return;
    }
    if (!g.suspended && !host_powered) {
        g.suspended = true;
        tud_suspend_cb(false);
    } else if (g.suspended && host_powered) {
        g.suspended = false;
        tud_resume_cb();
        g.next_read_us = sim_now_us();
    }
    if (head && !g.suspended) {
        if (!g.head_unit_found) {
            find_values();
        }
        while (g.next_read_us <= sim_now_us()) {
            read_values();
            g.next_read_us += HEAD_UNIT_READ_MS * 1000u;
        }
        if (g.log_written < g.log_size && g.next_line_us <= sim_now_us()) {
            write_log_line();
            g.next_line_us = sim_now_us() + LOG_EVERY_MS * 1000u;
        }
    }
    if (laptop && !g.laptop_asked) {
        ask_bridge();
    }
}

/* World time of the host's next event, NEVER if none. */
static uint64_t next_host_event(void)
{
    uint64_t now = sim_now_us(), next = NEVER;
    uint64_t edges[2 * MAX_HEAD + 2] = {g.laptop_in_us, g.laptop_out_us};
    for (size_t i = 0; i < g.nhead; i++) {
        edges[2 * i + 2] = g.head[i].on_us;
        edges[2 * i + 3] = g.head[i].off_us;
    }
    for (size_t i = 0; i < 2 * g.nhead + 2; i++) {
        if (edges[i] > now && edges[i] < next) {
            next = edges[i];
        }
    }
    if (g.connected && g.mounted && !g.suspended && head_unit_on() && g.next_read_us < next) {
        next = g.next_read_us;
    }
    return next;
}

bool tusb_rhport_init(uint8_t rhport, const tusb_rhport_init_t *rh_init)
{
    if (rhport != 0 || rh_init->role != TUSB_ROLE_DEVICE) {
        sim_fail("TinyUSB started in another role than the key's");
    }
    g.started = g.connected = true;
    return true;
}

void tud_task_ext(uint32_t timeout_ms, bool in_isr)
{
    (void)in_isr;
    if (!g.started) {
        sim_fail("tud_task_ext before tusb_rhport_init");
    }
    host_events();
    uint64_t now = sim_now_us(), next = next_host_event();
    uint64_t limit = timeout_ms == UINT32_MAX ? NEVER : now + (uint64_t)timeout_ms * 1000u;
    uint64_t until = next < limit ? next : limit;
    if (until == NEVER) {
        sim_fail("TinyUSB waits for ever");
    }
    vTaskDelay((TickType_t)((until - now + 999u) / 1000u));
    host_events();
}

bool tud_mounted(void)
{
    return g.mounted;
}

bool tud_suspended(void)
{
    return g.suspended;
}

bool tud_disconnect(void)
{
    g.connected = g.mounted = g.suspended = false;
    g.head_unit_found = false;
    g.stats.disconnects++;
    return true;
}

bool tud_control_status(uint8_t rhport, const tusb_control_request_t *request)
{
    (void)rhport;
    (void)request;
    return true;
}

bool tud_msc_set_sense(uint8_t lun, uint8_t sense_key, uint8_t add_sense_code, uint8_t add_sense_qualifier)
{
    (void)lun;
    (void)sense_key;
    (void)add_sense_code;
    (void)add_sense_qualifier;
    return true;
}

/* -------------------------------------------------------------------------------------- USB-Serial-JTAG ---- */

static bool line_due(const line_t *l)
{
    return l->sent < l->len && l->at_us <= sim_now_us();
}

esp_err_t usb_serial_jtag_driver_install(usb_serial_jtag_driver_config_t *config)
{
    (void)config;
    g.serial_installed = true;
    return ESP_OK;
}

bool usb_serial_jtag_is_connected(void)
{
    return g.serial_installed && laptop_in();
}

/* The laptop's lines due now, as many bytes as fit; nothing while it is unplugged. */
static uint32_t receive(uint8_t *buf, uint32_t size)
{
    uint32_t n = 0;
    if (!usb_serial_jtag_is_connected()) {
        return 0;
    }
    for (size_t i = 0; i < g.nlines && n < size; i++) {
        line_t *l = &g.lines[i];
        if (!line_due(l)) {
            continue;
        }
        size_t take = l->len - l->sent < size - n ? l->len - l->sent : size - n;
        memcpy(buf + n, l->text + l->sent, take);
        l->sent += take;
        n += (uint32_t)take;
    }
    g.stats.serial_in += n;
    return n;
}

int usb_serial_jtag_read_bytes(void *buf, uint32_t length, TickType_t ticks_to_wait)
{
    if (ticks_to_wait != 0) {
        sim_fail("usb_serial_jtag_read_bytes with a wait: not simulated");
    }
    return (int)receive(buf, length);
}

uint32_t usb_serial_jtag_ll_read_rxfifo(uint8_t *buf, uint32_t rd_len)
{
    return receive(buf, rd_len);
}

void usb_serial_jtag_ll_disable_intr_mask(uint32_t mask)
{
    (void)mask;
}

/* The laptop reads everything while it is plugged in; unplugged, the bytes go nowhere and the write times out. */
int usb_serial_jtag_write_bytes(const void *src, size_t size, TickType_t ticks_to_wait)
{
    if (!usb_serial_jtag_is_connected()) {
        vTaskDelay(ticks_to_wait);
        return 0;
    }
    if (g.serial_out != NULL && (fwrite(src, 1, size, g.serial_out) != size || fflush(g.serial_out) != 0)) {
        sim_fail("cannot write the laptop's serial output");
    }
    g.stats.serial_out += (uint32_t)size;
    return (int)size;
}
