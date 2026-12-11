/*
 * The board's boots. One process of the simulation is one boot: esp_restart ends it, the test starts the program
 * again, and what a real board keeps across that restart comes back from a state folder:
 *
 * - RTC memory (RTC_NOINIT_ATTR, one section of the program): saved by esp_restart, loaded at the next boot. A power
 *   cut loses it: the next boot finds noise there, as a power-on does;
 * - the world's time (sim_kernel_init_at): the bus, the networks and the NAS's clock go on while the board restarts;
 * - the NVS (sim_idf.c, written at each commit), the microSD and the internal flash (files of their own);
 * - otadata and the two application slots: the bootloader's choice at boot (ESP-IDF v6.0.3 bootloader_utility.c,
 *   rollback enabled: PENDING_VERIFY becomes ABORTED, NEW becomes PENDING_VERIFY) and esp_ota_ops.c's operations.
 *
 * Every boot runs the same program; the version it reports (esp_app_get_description) is the one written in the
 * image of the slot the bootloader chose. An image is an ESP32 application image as the NAS reads it (magic 0xE9,
 * esp_app_desc_t at byte 32). The signature check of esp_ota_end is replaced by a marker the test appends
 * (SIM_SIGNATURE): an image without it is refused as one signed with another key would be.
 *
 * Light sleep (esp_light_sleep_start) lets the world's time pass with every task stopped: until the timer, or until the next frame on the bus
 * if the transceiver's wake-up is armed (board_can_wake_arm). The battery is at 12.6 V unless the run scripts its
 * voltage (sim_battery_at). When no frame is left to wake the board and the voltage will not change any more, the run
 * ends: sim_boot_wait_end returns in the driver. With an end time (sim_boot_end_at), the board sleeps on until then,
 * its own timer free to wake it (the scheduled wake-up), and the run ends at its first nap past that time.
 *
 * A power cut is scripted (sim_power_cut): the first write to the microSD or the flash at or after its time writes
 * half its bytes, and the boot ends there.
 */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "esp_debug_helpers.h"
#include "esp_private/panic_internal.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "sim_hw.h"
#include "sim_idf.h"
#include "sim_kernel.h"

#define SLOTS 2u
#define SLOT_SIZE 0x200000u /* ota_0, ota_1 of partitions.csv */
#define APP_DESC_OFFSET 32u
#define APP_DESC_MAGIC 0xABCD5432u
#define IMAGE_MAGIC 0xE9u
#define SEQ_EMPTY UINT32_MAX
#define PARKED_MV 12600u /* battery of a parked car */

extern uint8_t __start_rtc_noinit[], __stop_rtc_noinit[];

typedef struct {
    uint32_t seq;   /* ota_seq; SEQ_EMPTY: erased */
    uint32_t state; /* esp_ota_img_states_t */
} otadata_t;

static const esp_partition_t SLOT_PART[SLOTS] = {
    {.type = ESP_PARTITION_TYPE_APP, .subtype = ESP_PARTITION_SUBTYPE_APP_OTA_MIN, .address = 0x10000,
     .size = SLOT_SIZE, .label = "ota_0"},
    {.type = ESP_PARTITION_TYPE_APP, .subtype = ESP_PARTITION_SUBTYPE_APP_OTA_MIN + 1, .address = 0x210000,
     .size = SLOT_SIZE, .label = "ota_1"},
};

static char g_dir[4096];
static uint32_t g_boot;           /* boots before this one */
static uint64_t g_boot_us;        /* world time of this boot */
static bool g_warm;               /* RTC memory came back: software restart */
static otadata_t g_otadata[2];
static unsigned g_running;        /* slot booted */
static esp_app_desc_t g_desc;     /* of the running image */
static sim_report_fn g_report;
static QueueHandle_t g_end; /* one item once the run is over */

static struct {
    uint8_t *buf;
    size_t len;
    unsigned slot;
    bool open;
} g_ota;

static uint64_t g_cut_ms = UINT64_MAX, g_cut_off_ms;
static uint64_t g_timer_us;
static uint32_t g_causes;
static sim_boot_stats_t g_stats;

/* ------------------------------------------------------------------------------------------ files ---- */

static const char *state_path(const char *name)
{
    static char path[4200];
    snprintf(path, sizeof(path), "%s/%s", g_dir, name);
    return path;
}

/* Whole file into `buf`; its length, or -1 if absent. */
static ssize_t load(const char *name, void *buf, size_t size)
{
    int fd = open(state_path(name), O_RDONLY);
    if (fd < 0) {
        if (errno != ENOENT) {
            sim_fail("cannot read %s", state_path(name));
        }
        return -1;
    }
    ssize_t n = read(fd, buf, size);
    close(fd);
    if (n < 0) {
        sim_fail("cannot read %s", state_path(name));
    }
    return n;
}

static void save(const char *name, const void *buf, size_t len)
{
    int fd = open(state_path(name), O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0 || write(fd, buf, len) != (ssize_t)len || close(fd) != 0) {
        sim_fail("cannot write %s", state_path(name));
    }
}

/* The RTC section is copied byte by byte: under ASan its globals may sit between redzones that a library copy would
 * report. */
__attribute__((no_sanitize_address)) static void rtc_copy(uint8_t *dst, const uint8_t *src, size_t n)
{
    for (size_t i = 0; i < n; i++) {
        dst[i] = src[i];
    }
}

static size_t rtc_size(void)
{
    return (size_t)(__stop_rtc_noinit - __start_rtc_noinit);
}

/* ------------------------------------------------------------------------------------------ images ---- */

static const char *slot_name(unsigned slot)
{
    return slot == 0 ? "ota_0.bin" : "ota_1.bin";
}

/* The application descriptor of an image; false if it is not an application image. */
static bool image_desc(const uint8_t *img, size_t len, esp_app_desc_t *desc)
{
    if (len < APP_DESC_OFFSET + sizeof(*desc) || img[0] != IMAGE_MAGIC) {
        return false;
    }
    memcpy(desc, img + APP_DESC_OFFSET, sizeof(*desc));
    desc->version[sizeof(desc->version) - 1] = '\0';
    return desc->magic_word == APP_DESC_MAGIC;
}

static bool image_signed(const uint8_t *img, size_t len)
{
    size_t n = strlen(SIM_SIGNATURE);
    return len >= n && memcmp(img + len - n, SIM_SIGNATURE, n) == 0;
}

static bool slot_desc(unsigned slot, esp_app_desc_t *desc)
{
    static uint8_t img[APP_DESC_OFFSET + sizeof(esp_app_desc_t)];
    ssize_t n = load(slot_name(slot), img, sizeof(img));
    return n > 0 && image_desc(img, (size_t)n, desc);
}

/* The image flashed over USB before the first boot: version `version`, signed. */
static void flash_first_image(const char *version)
{
    uint8_t img[APP_DESC_OFFSET + sizeof(esp_app_desc_t) + sizeof(SIM_SIGNATURE)] = {IMAGE_MAGIC};
    esp_app_desc_t desc = {.magic_word = APP_DESC_MAGIC, .project_name = "slcan_bridge"};
    snprintf(desc.version, sizeof(desc.version), "%s", version);
    memcpy(img + APP_DESC_OFFSET, &desc, sizeof(desc));
    memcpy(img + APP_DESC_OFFSET + sizeof(desc), SIM_SIGNATURE, strlen(SIM_SIGNATURE));
    save(slot_name(0), img, APP_DESC_OFFSET + sizeof(desc) + strlen(SIM_SIGNATURE));
}

/* ----------------------------------------------------------------------------------------- otadata ---- */

static bool entry_valid(const otadata_t *e)
{
    return e->seq != SEQ_EMPTY && e->state != ESP_OTA_IMG_INVALID && e->state != ESP_OTA_IMG_ABORTED;
}

/* bootloader_common_get_active_otadata: the valid entry with the highest sequence, -1 if none. */
static int active_otadata(void)
{
    int best = -1;
    for (int i = 0; i < 2; i++) {
        if (entry_valid(&g_otadata[i]) && (best < 0 || g_otadata[i].seq > g_otadata[best].seq)) {
            best = i;
        }
    }
    return best;
}

static void save_otadata(void)
{
    save("otadata", g_otadata, sizeof(g_otadata));
}

/* The bootloader: which slot runs, otadata updated as it does with rollback enabled. */
static unsigned bootloader(void)
{
    if (load("otadata", g_otadata, sizeof(g_otadata)) != (ssize_t)sizeof(g_otadata)) {
        g_otadata[0] = g_otadata[1] = (otadata_t){.seq = SEQ_EMPTY, .state = ESP_OTA_IMG_UNDEFINED};
    }
    for (int i = 0; i < 2; i++) {
        if (g_otadata[i].seq != SEQ_EMPTY && g_otadata[i].state == ESP_OTA_IMG_PENDING_VERIFY) {
            g_otadata[i].state = ESP_OTA_IMG_ABORTED; /* booted once and never confirmed */
            g_stats.rollbacks++;
        }
    }
    unsigned slot = 0; /* no factory partition: otadata erased, ota_0 */
    int active = active_otadata();
    if (active >= 0) {
        slot = (g_otadata[active].seq - 1u) % SLOTS;
        if (g_otadata[active].state == ESP_OTA_IMG_NEW) {
            g_otadata[active].state = ESP_OTA_IMG_PENDING_VERIFY;
        }
    }
    save_otadata();
    return slot;
}

/* ------------------------------------------------------------------------------------------- boot ---- */

void sim_boot_begin(const char *dir, const char *version)
{
    if (dir == NULL) {
        sim_fail("no state folder: the board cannot boot again");
    }
    snprintf(g_dir, sizeof(g_dir), "%s", dir);
    if (mkdir(g_dir, 0755) != 0 && errno != EEXIST) {
        sim_fail("cannot create %s", g_dir);
    }
    if (load("boots", &g_boot, sizeof(g_boot)) != (ssize_t)sizeof(g_boot)) {
        g_boot = 0;
    }
    if (load("world_us", &g_boot_us, sizeof(g_boot_us)) != (ssize_t)sizeof(g_boot_us)) {
        g_boot_us = 0;
    }
    uint32_t next = g_boot + 1;
    save("boots", &next, sizeof(next));
    sim_random_seed(0x2545f491u ^ (g_boot * 0x9e3779b9u)); /* each boot draws differently, the same every run */

    /* RTC memory: back from the restart, or noise after a power-on. */
    size_t n = rtc_size();
    uint8_t *rtc = malloc(n > 0 ? n : 1);
    ssize_t got = load("rtc", rtc, n);
    g_warm = got == (ssize_t)n;
    if (!g_warm) {
        for (size_t i = 0; i < n; i++) {
            rtc[i] = (uint8_t)sim_random_next();
        }
    }
    rtc_copy(__start_rtc_noinit, rtc, n);
    free(rtc);
    if (unlink(state_path("rtc")) != 0 && errno != ENOENT) {
        sim_fail("cannot remove %s", state_path("rtc"));
    }

    if (load(slot_name(0), &(uint8_t){0}, 1) < 0) {
        flash_first_image(version);
    }
    g_running = bootloader();
    if (!slot_desc(g_running, &g_desc)) {
        sim_fail("bootloader: no application image in %s", SLOT_PART[g_running].label);
    }
    sim_nvs_file(state_path("nvs"));
}

uint64_t sim_boot_world_us(void)
{
    return g_boot_us;
}

uint32_t sim_boot_number(void)
{
    return g_boot;
}

void sim_boot_on_exit(sim_report_fn report)
{
    g_report = report;
}

sim_boot_stats_t sim_boot_stats(void)
{
    g_stats.running_slot = g_running;
    g_stats.otadata_state = active_otadata() >= 0 ? g_otadata[active_otadata()].state : ESP_OTA_IMG_UNDEFINED;
    g_stats.warm = g_warm;
    return g_stats;
}

/* The world goes on from `world_us` at the next boot. */
static void hand_over(uint64_t world_us)
{
    save("world_us", &world_us, sizeof(world_us));
}

void esp_restart(void)
{
    if (g_dir[0] == '\0') {
        sim_fail("esp_restart before the boot was set up");
    }
    if (g_report != NULL) {
        g_report("restart");
    }
    size_t n = rtc_size();
    uint8_t *rtc = malloc(n > 0 ? n : 1);
    rtc_copy(rtc, __start_rtc_noinit, n);
    save("rtc", rtc, n);
    free(rtc);
    hand_over(sim_now_us());
    fflush(stdout);
    exit(SIM_EXIT_RESTART); /* exit, not _exit: the coverage data of this boot is written */
}

esp_reset_reason_t esp_reset_reason(void)
{
    return g_warm ? ESP_RST_SW : ESP_RST_POWERON;
}

const esp_app_desc_t *esp_app_get_description(void)
{
    return &g_desc;
}

/* ------------------------------------------------------------------------------------- power cut ---- */

void sim_power_cut(uint64_t world_ms, uint64_t off_ms)
{
    g_cut_ms = world_ms;
    g_cut_off_ms = off_ms;
}

bool sim_power_cut_due(void)
{
    return sim_now_us() / 1000u >= g_cut_ms;
}

void sim_power_cut_now(void)
{
    if (g_report != NULL) {
        g_report("power_cut");
    }
    hand_over(sim_now_us() + g_cut_off_ms * 1000u); /* RTC memory not saved: lost */
    fflush(stdout);
    exit(SIM_EXIT_POWER_CUT);
}

/* --------------------------------------------------------------------------------- battery, sleep ---- */

#define MAX_BATTERY_STEPS 8
#define BATTERY_SETTLE_US 10000000u /* several naps (TS_NAP_MS) and a wake-up's confirmation (TS_WAKE_CONFIRM_MS) */

static struct {
    uint64_t from_us;
    uint32_t mv;
} g_battery[MAX_BATTERY_STEPS];
static size_t g_nbattery;
static uint64_t g_end_at_us; /* sim_boot_end_at; 0: when nothing is left to wake the board */

void sim_boot_end_at(uint64_t world_ms)
{
    g_end_at_us = world_ms * 1000u;
}

void sim_battery_at(uint64_t world_ms, uint32_t mv)
{
    if (g_nbattery == MAX_BATTERY_STEPS || (g_nbattery > 0 && world_ms * 1000u < g_battery[g_nbattery - 1].from_us)) {
        sim_fail("battery steps: at most %d, in time order", MAX_BATTERY_STEPS);
    }
    g_battery[g_nbattery].from_us = world_ms * 1000u;
    g_battery[g_nbattery++].mv = mv;
}

uint32_t sim_battery_mv(void)
{
    uint32_t mv = PARKED_MV;
    for (size_t i = 0; i < g_nbattery && g_battery[i].from_us <= sim_now_us(); i++) {
        mv = g_battery[i].mv;
    }
    return mv;
}

/* A change of the battery voltage still to come, or so recent that the board's naps have not all seen it yet. */
static bool battery_changes_later(void)
{
    return g_nbattery > 0 && g_battery[g_nbattery - 1].from_us + BATTERY_SETTLE_US > sim_now_us();
}

/* Created on first use: the kernel starts after sim_boot_begin, which gives it the world's time. */
static QueueHandle_t end_signal(void)
{
    if (g_end == NULL) {
        g_end = xQueueCreate(1, sizeof(uint8_t));
    }
    return g_end;
}

esp_err_t esp_sleep_enable_timer_wakeup(uint64_t time_in_us)
{
    g_timer_us = time_in_us;
    return ESP_OK;
}

esp_err_t esp_light_sleep_start(void)
{
    if (g_stats.naps++ == 0) {
        g_stats.asleep_us = sim_uptime_us();
    }
    bool armed = sim_fakes_stats().can_wake_armed;
    uint64_t frame_us = armed ? sim_bus_next_us() : UINT64_MAX;
    bool idle = frame_us == UINT64_MAX && !battery_changes_later();
    if (idle && sim_now_us() >= g_end_at_us) {
        xQueueSend(end_signal(), &(uint8_t){1}, 0); /* nothing will ever wake the board: the run is over */
        vTaskSuspend(NULL);
    }
    uint64_t now = sim_now_us(), until = now + g_timer_us;
    bool bus = frame_us < until;
    uint64_t wake = bus ? (frame_us > now ? frame_us : now) : until;
    sim_kernel_sleep(now + (wake - now + 999u) / 1000u * 1000u); /* rounded up to the tick */
    g_causes = bus ? BIT(ESP_SLEEP_WAKEUP_GPIO) : BIT(ESP_SLEEP_WAKEUP_TIMER);
    return ESP_OK;
}

uint32_t esp_sleep_get_wakeup_causes(void)
{
    return g_causes;
}

void sim_boot_wait_end(void)
{
    uint8_t over;
    xQueueReceive(end_signal(), &over, portMAX_DELAY);
}

/* ------------------------------------------------------------------------------------------- OTA ---- */

static int slot_of(const esp_partition_t *p)
{
    for (unsigned i = 0; i < SLOTS; i++) {
        if (p == &SLOT_PART[i]) {
            return (int)i;
        }
    }
    return -1;
}

const esp_partition_t *sim_boot_app_partition(esp_partition_subtype_t subtype)
{
    unsigned i = (unsigned)(subtype - ESP_PARTITION_SUBTYPE_APP_OTA_MIN);
    return i < SLOTS ? &SLOT_PART[i] : NULL;
}

const esp_partition_t *esp_ota_get_running_partition(void)
{
    return &SLOT_PART[g_running];
}

const esp_partition_t *esp_ota_get_next_update_partition(const esp_partition_t *start_from)
{
    if (start_from != NULL) {
        sim_fail("esp_ota_get_next_update_partition: only from the running partition");
    }
    return &SLOT_PART[(g_running + 1u) % SLOTS];
}

uint8_t esp_ota_get_app_partition_count(void)
{
    return SLOTS;
}

esp_err_t esp_ota_get_state_partition(const esp_partition_t *partition, esp_ota_img_states_t *ota_state)
{
    int slot = partition != NULL ? slot_of(partition) : -1;
    if (slot < 0 || ota_state == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    for (int i = 0; i < 2; i++) { /* the first entry that maps to the slot, as esp_ota_ops.c reads them */
        if (g_otadata[i].seq != SEQ_EMPTY && (g_otadata[i].seq - 1u) % SLOTS == (unsigned)slot) {
            *ota_state = (esp_ota_img_states_t)g_otadata[i].state;
            return ESP_OK;
        }
    }
    return ESP_ERR_NOT_FOUND;
}

esp_err_t esp_ota_get_partition_description(const esp_partition_t *partition, esp_app_desc_t *app_desc)
{
    int slot = partition != NULL ? slot_of(partition) : -1;
    if (slot < 0) {
        return ESP_ERR_INVALID_ARG;
    }
    return slot_desc((unsigned)slot, app_desc) ? ESP_OK : ESP_ERR_NOT_FOUND;
}

esp_err_t esp_ota_mark_app_valid_cancel_rollback(void)
{
    int active = active_otadata();
    if (active < 0) {
        return ESP_FAIL; /* running from erased otadata: nothing to confirm */
    }
    if (g_otadata[active].state != ESP_OTA_IMG_VALID) {
        g_otadata[active].state = ESP_OTA_IMG_VALID;
        save_otadata();
        g_stats.confirmed++;
    }
    return ESP_OK;
}

static bool running_pending(void)
{
    esp_ota_img_states_t state;
    return esp_ota_get_state_partition(&SLOT_PART[g_running], &state) == ESP_OK &&
           state == ESP_OTA_IMG_PENDING_VERIFY;
}

esp_err_t esp_ota_begin(const esp_partition_t *partition, size_t image_size, esp_ota_handle_t *out_handle)
{
    int slot = partition != NULL ? slot_of(partition) : -1;
    if (slot < 0 || (unsigned)slot == g_running || image_size > SLOT_SIZE || g_ota.open) {
        return ESP_ERR_INVALID_ARG;
    }
    if (running_pending()) {
        return ESP_ERR_OTA_ROLLBACK_INVALID_STATE;
    }
    if (unlink(state_path(slot_name((unsigned)slot))) != 0 && errno != ENOENT) { /* the slot erased */
        sim_fail("cannot erase %s", slot_name((unsigned)slot));
    }
    g_ota.buf = malloc(SLOT_SIZE);
    g_ota.len = 0;
    g_ota.slot = (unsigned)slot;
    g_ota.open = g_ota.buf != NULL;
    *out_handle = 1;
    return g_ota.open ? ESP_OK : ESP_ERR_NO_MEM;
}

esp_err_t esp_ota_write(esp_ota_handle_t handle, const void *data, size_t size)
{
    if (handle != 1 || !g_ota.open || g_ota.len + size > SLOT_SIZE) {
        return ESP_ERR_INVALID_ARG;
    }
    if (g_ota.len == 0 && size > 0 && ((const uint8_t *)data)[0] != IMAGE_MAGIC) {
        return ESP_ERR_OTA_VALIDATE_FAILED;
    }
    memcpy(g_ota.buf + g_ota.len, data, size);
    g_ota.len += size;
    return ESP_OK;
}

esp_err_t esp_ota_abort(esp_ota_handle_t handle)
{
    if (handle != 1 || !g_ota.open) {
        return ESP_ERR_INVALID_ARG;
    }
    free(g_ota.buf);
    g_ota.open = false;
    return ESP_OK;
}

esp_err_t esp_ota_end(esp_ota_handle_t handle)
{
    if (handle != 1 || !g_ota.open) {
        return ESP_ERR_INVALID_ARG;
    }
    esp_app_desc_t desc;
    bool ok = image_desc(g_ota.buf, g_ota.len, &desc) && image_signed(g_ota.buf, g_ota.len);
    if (ok) {
        save(slot_name(g_ota.slot), g_ota.buf, g_ota.len);
        g_stats.installed++;
    } else {
        g_stats.refused++;
    }
    free(g_ota.buf);
    g_ota.open = false;
    return ok ? ESP_OK : ESP_ERR_OTA_VALIDATE_FAILED;
}

/* esp_ota_ops.c compute_ota_seq_for_target_slot: the smallest sequence above `current` that boots `slot`. */
static uint32_t seq_for(uint32_t current, unsigned slot)
{
    uint32_t base = (slot + 1u) % SLOTS, i = 0;
    while (current > base + i * SLOTS) {
        i++;
    }
    return base + i * SLOTS;
}

esp_err_t esp_ota_set_boot_partition(const esp_partition_t *partition)
{
    int slot = partition != NULL ? slot_of(partition) : -1;
    esp_app_desc_t desc;
    if (slot < 0) {
        return ESP_ERR_INVALID_ARG;
    }
    if (!slot_desc((unsigned)slot, &desc)) {
        return ESP_ERR_OTA_VALIDATE_FAILED;
    }
    /* esp_rewrite_ota_data */
    int active = active_otadata(), next;
    uint32_t seq;
    if (active >= 0) {
        if ((g_otadata[active].seq - 1u) % SLOTS == (unsigned)slot) {
            next = active;
            seq = g_otadata[active].seq;
        } else {
            next = active ^ 1;
            seq = seq_for(g_otadata[active].seq, (unsigned)slot);
        }
    } else {
        next = 0;
        seq = (uint32_t)slot + 1u;
    }
    g_otadata[next] = (otadata_t){.seq = seq, .state = ESP_OTA_IMG_NEW};
    save_otadata();
    return ESP_OK;
}

/* ------------------------------------------------------------------------- panic (reset_info.c) ---- */

/* reset_info.c wraps the panic handler; no panic happens here. */
bool g_panic_abort;
char *g_panic_abort_details;

void __real_esp_panic_handler(panic_info_t *info)
{
    sim_fail("panic: %s", info->reason != NULL ? info->reason : "?");
}

bool esp_backtrace_get_next_frame(esp_backtrace_frame_t *frame)
{
    (void)frame;
    return false;
}

uint32_t esp_cpu_process_stack_pc(uint32_t pc)
{
    return pc;
}
