/*
 * ESP-IDF on the host, except the TWAI (sim_bus.c): memory, clock, randomness, a microSD and the internal flash kept
 * in files (they outlive the process, as the board's storage outlives a restart), and an NVS in memory.
 */
#include "sim_hw.h"

#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include "sim_idf.h"
#include "sim_kernel.h"

static sim_storage_t g_sd = {.fd = -1};
static sim_storage_t g_flash = {.fd = -1};
static uint32_t g_random = 0x2545f491u;
static uint32_t g_wifi_stops;

/* ------------------------------------------------------------------------------------- memory, system ---- */

void *heap_caps_malloc(size_t size, uint32_t caps)
{
    (void)caps;
    return malloc(size);
}

void *heap_caps_calloc(size_t n, size_t size, uint32_t caps)
{
    (void)caps;
    return calloc(n, size);
}

size_t heap_caps_get_free_size(uint32_t caps)
{
    (void)caps;
    return 4u * 1024u * 1024u;
}

size_t heap_caps_get_minimum_free_size(uint32_t caps)
{
    (void)caps;
    return 4u * 1024u * 1024u;
}

/* xorshift32: the same draws on every run. */
uint32_t esp_random(void)
{
    g_random ^= g_random << 13;
    g_random ^= g_random >> 17;
    g_random ^= g_random << 5;
    return g_random;
}

void esp_restart(void)
{
    sim_fail("esp_restart: the firmware restarted, which this run does not expect");
}

int64_t esp_timer_get_time(void)
{
    return (int64_t)sim_now_us();
}

esp_err_t esp_wifi_stop(void)
{
    g_wifi_stops++;
    return ESP_OK;
}

uint32_t sim_wifi_stops(void)
{
    return g_wifi_stops;
}

psa_status_t psa_crypto_init(void)
{
    return 0;
}

const esp_app_desc_t *esp_app_get_description(void)
{
    static const esp_app_desc_t desc = {.version = "sim", .project_name = "slcan_bridge"};
    return &desc;
}

/* ------------------------------------------------------------------------------------------- GPIO ---- */

esp_err_t gpio_reset_pin(gpio_num_t gpio)
{
    (void)gpio;
    return ESP_OK;
}

esp_err_t gpio_set_direction(gpio_num_t gpio, gpio_mode_t mode)
{
    (void)gpio;
    (void)mode;
    return ESP_OK;
}

esp_err_t gpio_set_pull_mode(gpio_num_t gpio, gpio_pull_mode_t pull)
{
    (void)gpio;
    (void)pull;
    return ESP_OK;
}

/* Card detect switch: closed (0) when a card is in. */
int gpio_get_level(gpio_num_t gpio)
{
    (void)gpio;
    return g_sd.fd >= 0 ? 0 : 1;
}

/* ------------------------------------------------------------------------------------- file storage ---- */

static void storage_open(sim_storage_t *s, const char *path, uint64_t bytes, uint8_t blank)
{
    s->fd = open(path, O_RDWR | O_CREAT, 0644);
    if (s->fd < 0) {
        sim_fail("cannot open %s", path);
    }
    off_t size = lseek(s->fd, 0, SEEK_END);
    if (size < 0 || (uint64_t)size != bytes) {
        /* A new medium: blank everywhere (a card reads 0 where nothing was written, an erased flash 0xFF). */
        if (ftruncate(s->fd, 0) != 0 || ftruncate(s->fd, (off_t)bytes) != 0) {
            sim_fail("cannot size %s", path);
        }
        if (blank != 0) {
            static uint8_t ff[65536];
            memset(ff, blank, sizeof(ff));
            for (uint64_t off = 0; off < bytes; off += sizeof(ff)) {
                size_t n = bytes - off < sizeof(ff) ? (size_t)(bytes - off) : sizeof(ff);
                if (pwrite(s->fd, ff, n, (off_t)off) != (ssize_t)n) {
                    sim_fail("cannot blank %s", path);
                }
            }
        }
    }
    s->bytes = bytes;
}

static bool storage_io(sim_storage_t *s, bool write, uint64_t off, void *buf, size_t len)
{
    if (s->fd < 0 || off + len > s->bytes || (write ? s->fail_write : s->fail_read)) {
        return false;
    }
    ssize_t n = write ? pwrite(s->fd, buf, len, (off_t)off) : pread(s->fd, buf, len, (off_t)off);
    if (n != (ssize_t)len) {
        sim_fail("file storage: short %s", write ? "write" : "read");
    }
    (*(write ? &s->writes : &s->reads))++;
    return true;
}

sim_storage_t *sim_sd_insert(const char *path, uint32_t mb)
{
    storage_open(&g_sd, path, (uint64_t)mb * 1024u * 1024u, 0);
    return &g_sd;
}

sim_storage_t *sim_flash_attach(const char *path)
{
    storage_open(&g_flash, path, SIM_FLASH_TRIPS_SIZE, 0xff);
    return &g_flash;
}

/* ---------------------------------------------------------------------------------------- microSD ---- */

esp_err_t sdmmc_host_init(void)
{
    return ESP_OK;
}

esp_err_t sdmmc_host_init_slot(int slot, const sdmmc_slot_config_t *slot_config)
{
    if (slot != SDMMC_HOST_SLOT_1 || slot_config->width != 4) {
        sim_fail("microSD slot %d, %u bits: not the WiCAN's", slot, slot_config->width);
    }
    return ESP_OK;
}

esp_err_t sdmmc_host_deinit(void)
{
    return ESP_OK;
}

esp_err_t sdmmc_card_init(const sdmmc_host_t *host, sdmmc_card_t *out_card)
{
    (void)host;
    if (g_sd.fd < 0) {
        return ESP_ERR_TIMEOUT; /* no card answers */
    }
    out_card->csd.capacity = (int)(g_sd.bytes / 512u);
    out_card->csd.sector_size = 512;
    return ESP_OK;
}

esp_err_t sdmmc_read_sectors(sdmmc_card_t *card, void *dst, size_t start_sector, size_t sector_count)
{
    (void)card;
    return storage_io(&g_sd, false, (uint64_t)start_sector * 512u, dst, sector_count * 512u) ? ESP_OK : ESP_FAIL;
}

esp_err_t sdmmc_write_sectors(sdmmc_card_t *card, const void *src, size_t start_sector, size_t sector_count)
{
    (void)card;
    return storage_io(&g_sd, true, (uint64_t)start_sector * 512u, (void *)src, sector_count * 512u) ? ESP_OK
                                                                                                     : ESP_FAIL;
}

/* --------------------------------------------------------------------------------- internal flash ---- */

static const esp_partition_t TRIPS = {
    .type = ESP_PARTITION_TYPE_DATA, .subtype = 0x40, .address = 0x420000, .size = SIM_FLASH_TRIPS_SIZE,
    .label = "trips"};

const esp_partition_t *esp_partition_find_first(esp_partition_type_t type, esp_partition_subtype_t subtype,
                                                const char *label)
{
    bool match = type == TRIPS.type && subtype == TRIPS.subtype && (label == NULL || strcmp(label, "trips") == 0);
    return match && g_flash.fd >= 0 ? &TRIPS : NULL;
}

esp_err_t esp_partition_read(const esp_partition_t *partition, size_t src_offset, void *dst, size_t size)
{
    (void)partition;
    return storage_io(&g_flash, false, src_offset, dst, size) ? ESP_OK : ESP_FAIL;
}

/* NOR flash: a write only clears bits, as on the chip. */
esp_err_t esp_partition_write(const esp_partition_t *partition, size_t dst_offset, const void *src, size_t size)
{
    (void)partition;
    uint8_t *cur = malloc(size);
    if (cur == NULL || !storage_io(&g_flash, false, dst_offset, cur, size)) {
        free(cur);
        return ESP_FAIL;
    }
    for (size_t i = 0; i < size; i++) {
        cur[i] &= ((const uint8_t *)src)[i];
    }
    bool ok = storage_io(&g_flash, true, dst_offset, cur, size);
    free(cur);
    return ok ? ESP_OK : ESP_FAIL;
}

esp_err_t esp_partition_erase_range(const esp_partition_t *partition, size_t offset, size_t size)
{
    (void)partition;
    if (offset % 4096u != 0 || size % 4096u != 0) {
        return ESP_ERR_INVALID_ARG;
    }
    uint8_t *ff = malloc(size);
    if (ff == NULL) {
        return ESP_ERR_NO_MEM;
    }
    memset(ff, 0xff, size);
    bool ok = storage_io(&g_flash, true, offset, ff, size);
    free(ff);
    return ok ? ESP_OK : ESP_FAIL;
}

/* -------------------------------------------------------------------------------------------- NVS ---- */

/* Empty, as on a board provisioned without a poll list from the NAS: values set during the run are kept in memory. */
#define NVS_MAX 8
static struct {
    char key[16];
    uint8_t value[4096];
    size_t len;
} g_nvs[NVS_MAX];

esp_err_t nvs_open(const char *name, nvs_open_mode_t mode, nvs_handle_t *out)
{
    (void)name;
    (void)mode;
    *out = 1;
    return ESP_OK;
}

esp_err_t nvs_get_blob(nvs_handle_t h, const char *key, void *out, size_t *len)
{
    (void)h;
    for (size_t i = 0; i < NVS_MAX; i++) {
        if (g_nvs[i].len > 0 && strcmp(g_nvs[i].key, key) == 0) {
            if (*len < g_nvs[i].len) {
                return ESP_ERR_INVALID_ARG;
            }
            memcpy(out, g_nvs[i].value, g_nvs[i].len);
            *len = g_nvs[i].len;
            return ESP_OK;
        }
    }
    return ESP_ERR_NVS_NOT_FOUND;
}

esp_err_t nvs_set_blob(nvs_handle_t h, const char *key, const void *value, size_t len)
{
    (void)h;
    if (len == 0 || len > sizeof(g_nvs[0].value) || strlen(key) >= sizeof(g_nvs[0].key)) {
        return ESP_ERR_INVALID_ARG;
    }
    for (size_t i = 0; i < NVS_MAX; i++) {
        if (g_nvs[i].len == 0 || strcmp(g_nvs[i].key, key) == 0) {
            snprintf(g_nvs[i].key, sizeof(g_nvs[i].key), "%s", key);
            memcpy(g_nvs[i].value, value, len);
            g_nvs[i].len = len;
            return ESP_OK;
        }
    }
    return ESP_ERR_NO_MEM;
}

esp_err_t nvs_commit(nvs_handle_t h)
{
    (void)h;
    return ESP_OK;
}

void nvs_close(nvs_handle_t h)
{
    (void)h;
}
