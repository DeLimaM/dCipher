/*
 * ESP-IDF on the host, except the TWAI (sim_bus.c), the network (sim_net.c), boots, OTA and sleep (sim_boot.c):
 * memory, clock, randomness, a microSD and the internal flash kept in files (they outlive the process, as the board's
 * storage outlives a restart), and an NVS kept in a file as well.
 */
#include "sim_hw.h"

#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include "esp_log.h"
#include "sim_idf.h"
#include "sim_kernel.h"

static sim_storage_t g_sd = {.fd = -1};
static sim_storage_t g_flash = {.fd = -1};
static uint32_t g_random = 0x2545f491u;

/* ------------------------------------------------------------------------------------- memory, system ---- */

void sim_log(char level, const char *tag, const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    fprintf(stderr, "%c (%.3f s) %s: ", level, (double)sim_now_us() / 1e6, tag);
    vfprintf(stderr, fmt, ap);
    fputc('\n', stderr);
    va_end(ap);
}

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

void heap_caps_free(void *ptr)
{
    free(ptr);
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

size_t heap_caps_get_largest_free_block(uint32_t caps)
{
    (void)caps;
    return 4u * 1024u * 1024u;
}

/* The host's allocator never refuses: the callback is never called. */
esp_err_t heap_caps_register_failed_alloc_callback(esp_alloc_failed_hook_t callback)
{
    (void)callback;
    return ESP_OK;
}

esp_err_t heap_caps_monitor_local_minimum_free_size_start(void)
{
    return ESP_OK;
}

esp_err_t heap_caps_monitor_local_minimum_free_size_stop(void)
{
    return ESP_OK;
}

void sim_random_seed(uint32_t seed)
{
    g_random = seed != 0 ? seed : 1u;
}

/* xorshift32: the same draws on every run. */
uint32_t sim_random_next(void)
{
    g_random ^= g_random << 13;
    g_random ^= g_random >> 17;
    g_random ^= g_random << 5;
    return g_random;
}

uint32_t esp_random(void)
{
    return sim_random_next();
}

int64_t esp_timer_get_time(void)
{
    return (int64_t)sim_uptime_us();
}

psa_status_t psa_crypto_init(void)
{
    return 0;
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
    s->fail_from_us = UINT64_MAX;
}

static bool storage_io(sim_storage_t *s, bool write, uint64_t off, void *buf, size_t len)
{
    if (s->fd < 0 || off + len > s->bytes || (write ? s->fail_write : s->fail_read) || sim_now_us() >= s->fail_from_us) {
        return false;
    }
    if (write && sim_power_cut_due()) {
        /* Power gone in the middle of the write: half of it reached the medium. */
        if (pwrite(s->fd, buf, len / 2, (off_t)off) != (ssize_t)(len / 2)) {
            sim_fail("file storage: short write");
        }
        sim_power_cut_now();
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

void sim_sd_fail_at(uint64_t world_ms)
{
    g_sd.fail_from_us = world_ms * 1000u;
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
    if (type == ESP_PARTITION_TYPE_APP && label == NULL) {
        return sim_boot_app_partition(subtype);
    }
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

/* In memory, kept in a file (sim_nvs_file) written at each change, as ESP-IDF writes an entry to flash when it is
 * set: empty at the first boot, a test driver provisions it as tools/provision.py does. Namespaces and typed entries
 * as in ESP-IDF: a read-only open of a namespace that holds nothing fails, a key read with another type is not
 * found. */
#define NVS_MAX 32
#define NVS_NAMESPACES 8
typedef enum { NVS_BLOB = 1, NVS_STR, NVS_U8, NVS_U16 } nvs_type_t;
static char g_namespaces[NVS_NAMESPACES][16];
static size_t g_nnamespaces;
static struct {
    nvs_handle_t ns;
    char key[16];
    nvs_type_t type;
    uint8_t value[4096];
    size_t len;
} g_nvs[NVS_MAX];

esp_err_t nvs_flash_init(void)
{
    return ESP_OK;
}

static void nvs_save(void);

esp_err_t nvs_flash_erase(void)
{
    memset(g_nvs, 0, sizeof(g_nvs));
    nvs_save();
    return ESP_OK;
}

static bool namespace_used(nvs_handle_t ns)
{
    for (size_t i = 0; i < NVS_MAX; i++) {
        if (g_nvs[i].type != 0 && g_nvs[i].ns == ns) {
            return true;
        }
    }
    return false;
}

esp_err_t nvs_open(const char *name, nvs_open_mode_t mode, nvs_handle_t *out)
{
    if (strlen(name) >= sizeof(g_namespaces[0])) {
        return ESP_ERR_INVALID_ARG;
    }
    size_t i = 0;
    while (i < g_nnamespaces && strcmp(g_namespaces[i], name) != 0) {
        i++;
    }
    if (i == g_nnamespaces) {
        if (mode == NVS_READONLY) {
            return ESP_ERR_NVS_NOT_FOUND;
        }
        if (g_nnamespaces == NVS_NAMESPACES) {
            return ESP_ERR_NO_MEM;
        }
        snprintf(g_namespaces[g_nnamespaces++], sizeof(g_namespaces[0]), "%s", name);
    }
    *out = (nvs_handle_t)(i + 1);
    if (mode == NVS_READONLY && !namespace_used(*out)) {
        return ESP_ERR_NVS_NOT_FOUND;
    }
    return ESP_OK;
}

static int nvs_find(nvs_handle_t h, const char *key, nvs_type_t type)
{
    for (int i = 0; i < NVS_MAX; i++) {
        if (g_nvs[i].type == type && g_nvs[i].ns == h && strcmp(g_nvs[i].key, key) == 0) {
            return i;
        }
    }
    return -1;
}

static esp_err_t nvs_get(nvs_handle_t h, const char *key, nvs_type_t type, void *out, size_t *len)
{
    int i = nvs_find(h, key, type);
    if (i < 0) {
        return ESP_ERR_NVS_NOT_FOUND;
    }
    if (out == NULL) {
        *len = g_nvs[i].len;
        return ESP_OK;
    }
    if (*len < g_nvs[i].len) {
        return ESP_ERR_NVS_INVALID_LENGTH;
    }
    memcpy(out, g_nvs[i].value, g_nvs[i].len);
    *len = g_nvs[i].len;
    return ESP_OK;
}

static esp_err_t nvs_set(nvs_handle_t h, const char *key, nvs_type_t type, const void *value, size_t len)
{
    if (len == 0 || len > sizeof(g_nvs[0].value) || strlen(key) >= sizeof(g_nvs[0].key)) {
        return ESP_ERR_INVALID_ARG;
    }
    for (nvs_type_t t = NVS_BLOB; t <= NVS_U16; t++) {
        int old = nvs_find(h, key, t);
        if (old >= 0) {
            g_nvs[old].type = 0; /* a key holds one value, of the last type written */
        }
    }
    for (size_t i = 0; i < NVS_MAX; i++) {
        if (g_nvs[i].type == 0) {
            g_nvs[i].ns = h;
            snprintf(g_nvs[i].key, sizeof(g_nvs[i].key), "%s", key);
            g_nvs[i].type = type;
            memcpy(g_nvs[i].value, value, len);
            g_nvs[i].len = len;
            nvs_save();
            return ESP_OK;
        }
    }
    return ESP_ERR_NO_MEM;
}

esp_err_t nvs_get_blob(nvs_handle_t h, const char *key, void *out, size_t *len)
{
    return nvs_get(h, key, NVS_BLOB, out, len);
}

esp_err_t nvs_set_blob(nvs_handle_t h, const char *key, const void *value, size_t len)
{
    return nvs_set(h, key, NVS_BLOB, value, len);
}

esp_err_t nvs_get_str(nvs_handle_t h, const char *key, char *out, size_t *len)
{
    return nvs_get(h, key, NVS_STR, out, len);
}

esp_err_t nvs_set_str(nvs_handle_t h, const char *key, const char *value)
{
    return nvs_set(h, key, NVS_STR, value, strlen(value) + 1);
}

esp_err_t nvs_get_u8(nvs_handle_t h, const char *key, uint8_t *out)
{
    size_t len = sizeof(*out);
    return nvs_get(h, key, NVS_U8, out, &len);
}

esp_err_t nvs_set_u8(nvs_handle_t h, const char *key, uint8_t value)
{
    return nvs_set(h, key, NVS_U8, &value, sizeof(value));
}

esp_err_t nvs_get_u16(nvs_handle_t h, const char *key, uint16_t *out)
{
    size_t len = sizeof(*out);
    return nvs_get(h, key, NVS_U16, out, &len);
}

esp_err_t nvs_set_u16(nvs_handle_t h, const char *key, uint16_t value)
{
    return nvs_set(h, key, NVS_U16, &value, sizeof(value));
}

static char g_nvs_path[4200];

void sim_nvs_file(const char *path)
{
    snprintf(g_nvs_path, sizeof(g_nvs_path), "%s", path);
    FILE *fp = fopen(path, "rb");
    if (fp == NULL) {
        return; /* first boot: erased */
    }
    if (fread(&g_nnamespaces, sizeof(g_nnamespaces), 1, fp) != 1 ||
        fread(g_namespaces, sizeof(g_namespaces), 1, fp) != 1 || fread(g_nvs, sizeof(g_nvs), 1, fp) != 1) {
        sim_fail("NVS file %s unreadable", path);
    }
    fclose(fp);
}

static void nvs_save(void)
{
    if (g_nvs_path[0] == '\0') {
        return;
    }
    FILE *fp = fopen(g_nvs_path, "wb");
    if (fp == NULL || fwrite(&g_nnamespaces, sizeof(g_nnamespaces), 1, fp) != 1 ||
        fwrite(g_namespaces, sizeof(g_namespaces), 1, fp) != 1 || fwrite(g_nvs, sizeof(g_nvs), 1, fp) != 1 ||
        fclose(fp) != 0) {
        sim_fail("cannot write the NVS file %s", g_nvs_path);
    }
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
