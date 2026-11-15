#include "archive.h"

#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

#include "board.h"
#include "esp_attr.h"
#include "esp_heap_caps.h"
#include "esp_partition.h"
#include "esp_random.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

#if BOARD_HAS_SD
#include "driver/gpio.h"
#include "driver/sdmmc_host.h"
#include "sdmmc_cmd.h"
#endif

/* 1 Mo en PSRAM, ~80 s de bus entier : de quoi attendre un stockage lent, ou le montage au démarrage. */
#define POOL_SECTORS 256u
#define WRITER_PRIORITY 7 /* sous l'enregistreur (8), qui ne l'attend jamais */
#define MAX_WRITE_FAILS 3u
#define MAX_SKIPS 16u /* secteurs illisibles sautés d'un coup, pour ne pas tenir le verrou */
#define FLASH_SUBTYPE 0x40

typedef enum { ST_IDLE, ST_STARTING, ST_READY, ST_FAILED } state_t;
/* microSD : pas encore essayée, montée, aucune carte ne répond, archive illisible ou carte en panne, pas de lecteur */
typedef enum { SD_IDLE, SD_READY, SD_ABSENT, SD_FAILED, SD_NONE } sd_state_t;
typedef enum { STORE_NONE, STORE_SD, STORE_FLASH } store_t;

static const char *const STATE_NAMES[] = {"idle", "starting", "ready", "failed"};
static const char *const SD_NAMES[] = {"idle", "ready", "absent", "failed", "none"};
static const char *const STORE_NAMES[] = {"none", "sd", "flash"};

typedef struct {
    uint8_t *buf;
    uint32_t len;
    uint32_t session;
    uint8_t flags;
} item_t;

static ta_t s_ta;
/* Tout passe par ce tampon interne : le DMA du lecteur n'atteint pas la PSRAM. */
DMA_ATTR static uint8_t s_io[TA_SECTOR_SIZE];
static SemaphoreHandle_t s_lock; /* s_ta et le stockage monté */
static SemaphoreHandle_t s_open; /* montages, un à la fois */
static QueueHandle_t s_free, s_write;
static atomic_int s_state = ST_IDLE;
static atomic_int s_sd = BOARD_HAS_SD ? SD_IDLE : SD_NONE;
static atomic_int s_store = STORE_NONE;
static atomic_uint s_epoch;
static atomic_bool s_park, s_parked;
static ta_flash_t s_flash;
static struct {
    uint32_t written, write_failed, discarded, no_buffer;
} s_stats;

static void locks_init(void)
{
    if (s_lock == NULL) {
        s_lock = xSemaphoreCreateMutex();
        s_open = xSemaphoreCreateMutex();
    }
}

static bool mount_on(const ta_dev_t *dev, store_t store)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bool ok = ta_mount(&s_ta, dev, s_io, esp_random());
    xSemaphoreGive(s_lock);
    atomic_store(&s_store, ok ? store : STORE_NONE);
    return ok;
}

/* ------------------------------------------------------------------------------------------ flash interne ---- */

static bool part_read(void *ctx, uint32_t off, void *buf, size_t len)
{
    return esp_partition_read(ctx, off, buf, len) == ESP_OK;
}

static bool part_write(void *ctx, uint32_t off, const void *buf, size_t len)
{
    return esp_partition_write(ctx, off, buf, len) == ESP_OK;
}

static bool part_erase(void *ctx, uint32_t off)
{
    return esp_partition_erase_range(ctx, off, TA_SECTOR_SIZE) == ESP_OK;
}

static bool flash_mount(void)
{
    const esp_partition_t *part = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, FLASH_SUBTYPE, "trips");
    if (part == NULL) {
        return false;
    }
    s_flash = (ta_flash_t){
        .ctx = (void *)part,
        .size = part->size - part->size % TA_SECTOR_SIZE,
        .read = part_read,
        .write = part_write,
        .erase = part_erase,
    };
    ta_dev_t dev;
    ta_flash_dev(&dev, &s_flash);
    return mount_on(&dev, STORE_FLASH);
}

/* -------------------------------------------------------------------------------------------- microSD ---- */

#if BOARD_HAS_SD

static sdmmc_card_t s_card;
static int s_detect = -1;
static uint64_t s_card_blocks;

static bool dev_read(void *ctx, uint32_t lba, void *buf, uint32_t count)
{
    return sdmmc_read_sectors(ctx, buf, lba, count) == ESP_OK;
}

static bool dev_write(void *ctx, uint32_t lba, const void *buf, uint32_t count)
{
    return sdmmc_write_sectors(ctx, buf, lba, count) == ESP_OK;
}

/* Comme wican-fw : 4 bits, 40 MHz, sans tirage interne (la carte a les siens). */
static bool card_init(void)
{
    gpio_reset_pin(BOARD_SD_DETECT);
    gpio_set_direction(BOARD_SD_DETECT, GPIO_MODE_INPUT);
    gpio_set_pull_mode(BOARD_SD_DETECT, GPIO_PULLUP_ONLY);
    s_detect = gpio_get_level(BOARD_SD_DETECT);
    sdmmc_host_t host = SDMMC_HOST_DEFAULT();
    host.max_freq_khz = SDMMC_FREQ_HIGHSPEED;
    sdmmc_slot_config_t slot = SDMMC_SLOT_CONFIG_DEFAULT();
    slot.width = 4;
    slot.clk = BOARD_SD_CLK;
    slot.cmd = BOARD_SD_CMD;
    slot.d0 = BOARD_SD_D0;
    slot.d1 = BOARD_SD_D1;
    slot.d2 = BOARD_SD_D2;
    slot.d3 = BOARD_SD_D3;
    slot.d4 = slot.d5 = slot.d6 = slot.d7 = GPIO_NUM_NC; /* les valeurs par défaut du S3 sont des broches de la PSRAM */
    if (sdmmc_host_init() != ESP_OK) {
        return false;
    }
    if (sdmmc_host_init_slot(host.slot, &slot) != ESP_OK || sdmmc_card_init(&host, &s_card) != ESP_OK) {
        sdmmc_host_deinit();
        return false;
    }
    s_card_blocks = (uint64_t)s_card.csd.capacity * s_card.csd.sector_size / TA_BLOCK;
    return true;
}

static ta_dev_t card_dev(void)
{
    return (ta_dev_t){.ctx = &s_card, .blocks = s_card_blocks, .read = dev_read, .write = dev_write};
}

static uint32_t card_mb(void)
{
    return (uint32_t)(s_card_blocks * TA_BLOCK / (1024u * 1024u));
}

/* Carte essayée une fois par démarrage. Appelé sous s_open. */
static bool sd_open(void)
{
    if (atomic_load(&s_sd) == SD_IDLE) {
        if (!card_init()) {
            atomic_store(&s_sd, SD_ABSENT);
        } else {
            ta_dev_t dev = card_dev();
            atomic_store(&s_sd, mount_on(&dev, STORE_SD) ? SD_READY : SD_FAILED);
        }
    }
    return atomic_load(&s_sd) == SD_READY && atomic_load(&s_store) == STORE_SD;
}

#else

static int s_detect = -1;

static uint32_t card_mb(void)
{
    return 0;
}

static bool sd_open(void)
{
    return false;
}

#endif

/* La microSD de préférence, la flash interne à défaut. Une fois par démarrage. */
static bool archive_open(void)
{
    locks_init();
    xSemaphoreTake(s_open, portMAX_DELAY);
    if (atomic_load(&s_state) == ST_IDLE) {
        atomic_store(&s_state, ST_STARTING);
        bool ok = sd_open() || flash_mount();
        atomic_store(&s_state, ok ? ST_READY : ST_FAILED);
    }
    xSemaphoreGive(s_open);
    return atomic_load(&s_state) == ST_READY;
}

/* La microSD lâche en route : la flash interne prend la suite. Elle-même en panne : plus rien ne s'enregistre. */
static void switch_store(void)
{
    bool ok = false;
    if (atomic_load(&s_store) == STORE_SD) {
        atomic_store(&s_sd, SD_FAILED);
        ok = flash_mount();
    }
    atomic_fetch_add(&s_epoch, 1);
    atomic_store(&s_state, ok ? ST_READY : ST_FAILED);
}

/* ------------------------------------------------------------------------------------------- écriture ---- */

static void writer_task(void *arg)
{
    (void)arg;
    archive_open();
    uint32_t fails = 0;
    for (;;) {
        item_t it;
        if (xQueueReceive(s_write, &it, pdMS_TO_TICKS(200)) == pdTRUE) {
            if (atomic_load(&s_state) == ST_READY) {
                xSemaphoreTake(s_lock, portMAX_DELAY);
                bool ok = ta_write(&s_ta, it.session, it.flags, it.buf, it.len);
                xSemaphoreGive(s_lock);
                ok ? s_stats.written++ : s_stats.write_failed++;
                fails = ok ? 0 : fails + 1;
                if (fails >= MAX_WRITE_FAILS) {
                    fails = 0;
                    switch_store();
                }
            } else {
                s_stats.discarded++;
            }
            xQueueSend(s_free, &it.buf, 0);
            continue;
        }
        if (atomic_load(&s_park)) {
            if (atomic_load(&s_state) == ST_READY) {
                xSemaphoreTake(s_lock, portMAX_DELAY);
                ta_checkpoint(&s_ta);
                xSemaphoreGive(s_lock);
            }
            atomic_store(&s_parked, true);
            vTaskSuspend(NULL);
        }
    }
}

void archive_start(void)
{
    locks_init();
    uint8_t *pool = heap_caps_malloc((size_t)POOL_SECTORS * TA_SECTOR_PAYLOAD, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    s_free = xQueueCreate(POOL_SECTORS, sizeof(uint8_t *));
    s_write = xQueueCreate(POOL_SECTORS, sizeof(item_t));
    if (pool == NULL || s_free == NULL || s_write == NULL) {
        atomic_store(&s_state, ST_FAILED);
        return;
    }
    for (uint32_t i = 0; i < POOL_SECTORS; i++) {
        uint8_t *buf = pool + (size_t)i * TA_SECTOR_PAYLOAD;
        xQueueSend(s_free, &buf, 0);
    }
    xTaskCreatePinnedToCore(writer_task, "archive", 4096, NULL, WRITER_PRIORITY, NULL, 1);
}

void archive_park(uint32_t timeout_ms)
{
    if (s_write == NULL) {
        return;
    }
    atomic_store(&s_park, true);
    for (uint32_t waited = 0; !atomic_load(&s_parked) && waited < timeout_ms; waited += 20) {
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}

/* --------------------------------------------------------------------------------- côté enregistreur ---- */

static uint8_t *pool_take(void *ctx)
{
    (void)ctx;
    uint8_t *buf = NULL;
    if (!archive_accepting() || xQueueReceive(s_free, &buf, 0) != pdTRUE) {
        s_stats.no_buffer++;
        return NULL;
    }
    return buf;
}

static void pool_submit(void *ctx, uint8_t *buf, uint32_t len, uint32_t session, uint8_t flags)
{
    (void)ctx;
    item_t it = {.buf = buf, .len = len, .session = session, .flags = flags};
    xQueueSend(s_write, &it, 0); /* file aussi longue que le réservoir : jamais pleine */
}

static void pool_release(void *ctx, uint8_t *buf)
{
    (void)ctx;
    xQueueSend(s_free, &buf, 0);
}

bool archive_stream_init(ta_stream_t *s)
{
    memset(s, 0, sizeof(*s));
    if (s_write == NULL || atomic_load(&s_state) == ST_FAILED) {
        return false;
    }
    s->take = pool_take;
    s->submit = pool_submit;
    s->release = pool_release;
    return true;
}

bool archive_accepting(void)
{
    return s_write != NULL && atomic_load(&s_state) != ST_FAILED;
}

uint32_t archive_epoch(void)
{
    return atomic_load(&s_epoch);
}

/* ---------------------------------------------------------------------------------------- côté réseau ---- */

uint32_t archive_unsent(void)
{
    if (atomic_load(&s_state) != ST_READY) {
        return 0;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    uint32_t n = ta_unsent(&s_ta);
    xSemaphoreGive(s_lock);
    return n;
}

uint32_t archive_read_chunk(uint8_t *out, uint32_t max, uint32_t *card_id, uint32_t *first)
{
    if (atomic_load(&s_state) != ST_READY) {
        return 0;
    }
    uint32_t n = 0, skips = 0;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    *card_id = s_ta.card_id;
    *first = s_ta.sent_seq;
    xSemaphoreGive(s_lock);
    while (n < max) {
        xSemaphoreTake(s_lock, portMAX_DELAY); /* un secteur à la fois : l'écriture passe entre deux */
        uint32_t seq = *first + n;
        bool same = s_ta.card_id == *card_id; /* stockage changé en cours de lecture : on s'arrête là */
        bool more = same && seq < s_ta.next_seq;
        bool ok = more && ta_read(&s_ta, seq);
        if (ok) {
            memcpy(out + (size_t)n * TA_SECTOR_SIZE, s_io, TA_SECTOR_SIZE);
        } else if (more && n == 0 && skips < MAX_SKIPS && ta_skip(&s_ta, seq)) {
            skips++;
            *first = s_ta.sent_seq;
            xSemaphoreGive(s_lock);
            continue;
        }
        xSemaphoreGive(s_lock);
        if (!ok) {
            break;
        }
        n++;
    }
    return n;
}

bool archive_mark_sent(uint32_t card_id, uint32_t upto)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bool ok = s_ta.card_id == card_id && ta_mark_sent(&s_ta, upto);
    xSemaphoreGive(s_lock);
    return ok;
}

static size_t clip(int n, size_t size)
{
    return n < 0 ? 0 : (size_t)n < size ? (size_t)n : size - 1;
}

static uint32_t store_mb(void)
{
    return (uint32_t)((uint64_t)s_ta.sectors * TA_SECTOR_SIZE / (1024u * 1024u));
}

size_t archive_status_json(char *out, size_t size)
{
    int st = atomic_load(&s_state);
    xSemaphoreTake(s_lock, portMAX_DELAY);
    int n = snprintf(out, size,
                     ",\"archive\":{\"state\":\"%s\",\"store\":\"%s\",\"sd\":\"%s\",\"detect\":%d,\"card_mb\":%" PRIu32
                     ",\"size_mb\":%" PRIu32 ",\"card_id\":\"%08" PRIx32 "\",\"sectors\":%" PRIu32
                     ",\"next_seq\":%" PRIu32 ",\"unsent\":%" PRIu32 ",\"overwritten\":%" PRIu32
                     ",\"write_errors\":%" PRIu32 ",\"skipped\":%" PRIu32 ",\"rolled\":%" PRIu32
                     ",\"formatted\":%s,\"written\":%" PRIu32 ",\"discarded\":%" PRIu32 ",\"no_buffer\":%" PRIu32
                     ",\"epoch\":%" PRIu32 "}",
                     STATE_NAMES[st], STORE_NAMES[atomic_load(&s_store)], SD_NAMES[atomic_load(&s_sd)], s_detect,
                     card_mb(), store_mb(), s_ta.card_id, s_ta.sectors, s_ta.next_seq,
                     st == ST_READY ? ta_unsent(&s_ta) : 0, s_ta.overwritten, s_ta.write_errors, s_ta.skipped,
                     s_ta.rolled, s_ta.formatted ? "true" : "false", s_stats.written, s_stats.discarded,
                     s_stats.no_buffer, (uint32_t)atomic_load(&s_epoch));
    xSemaphoreGive(s_lock);
    return clip(n, size);
}

/* ------------------------------------------------------------------------------------------ service USB ---- */

size_t archive_info(char *out, size_t size, const char *firmware, const char *plan_version)
{
    int n;
    if (!archive_open()) {
        n = snprintf(out, size, "XI %s %s none 0 0 0 0\r", firmware, plan_version);
    } else {
        xSemaphoreTake(s_lock, portMAX_DELAY);
        n = snprintf(out, size, "XI %s %s %s %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 "\r", firmware,
                     plan_version, STORE_NAMES[atomic_load(&s_store)], ta_unsent(&s_ta), s_ta.sectors,
                     s_ta.overwritten, s_ta.write_errors);
        xSemaphoreGive(s_lock);
    }
    return clip(n, size);
}

#if BOARD_HAS_SD

size_t archive_report(char *out, size_t size)
{
    locks_init();
    xSemaphoreTake(s_open, portMAX_DELAY);
    sd_open();
    xSemaphoreGive(s_open);
    int sd = atomic_load(&s_sd);
    int n;
    if (sd != SD_READY || atomic_load(&s_store) != STORE_SD) {
        n = snprintf(out, size, "XD %s %d\r", SD_NAMES[sd == SD_READY ? SD_FAILED : sd], s_detect);
    } else {
        xSemaphoreTake(s_lock, portMAX_DELAY);
        n = snprintf(out, size,
                     "XD ready %d %" PRIu32 " %08" PRIx32 " %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32
                     " %d\r",
                     s_detect, card_mb(), s_ta.card_id, s_ta.sectors, s_ta.next_seq, s_ta.sent_seq, s_ta.overwritten,
                     s_ta.rolled, s_ta.formatted ? 1 : 0);
        xSemaphoreGive(s_lock);
    }
    return clip(n, size);
}

size_t archive_probe(char *out, size_t size)
{
    locks_init();
    xSemaphoreTake(s_open, portMAX_DELAY);
    sd_open(); /* une archive illisible (failed) se contrôle aussi : la carte, elle, répond */
    int sd = atomic_load(&s_sd);
    if (sd != SD_READY && sd != SD_FAILED) {
        xSemaphoreGive(s_open);
        return clip(snprintf(out, size, "XT %s\r", SD_NAMES[sd]), size);
    }
    uint32_t positions = 0;
    ta_dev_t dev = card_dev();
    xSemaphoreTake(s_lock, portMAX_DELAY);
    int32_t bad = ta_probe(&dev, s_io, esp_random(), &positions);
    xSemaphoreGive(s_lock);
    bool ok = mount_on(&dev, STORE_SD); /* points de reprise effacés : archive neuve */
    atomic_store(&s_sd, ok ? SD_READY : SD_FAILED);
    atomic_store(&s_state, ok ? ST_READY : ST_IDLE); /* sinon la flash interne sera montée à la demande suivante */
    xSemaphoreGive(s_open);
    return clip(snprintf(out, size, "XT %s %" PRIu32 " %" PRId32 " %" PRIu32 "\r", bad == 0 ? "ok" : "bad", positions,
                         bad, card_mb()),
                size);
}

#else

size_t archive_report(char *out, size_t size)
{
    return clip(snprintf(out, size, "XD none\r"), size);
}

size_t archive_probe(char *out, size_t size)
{
    return clip(snprintf(out, size, "XT none\r"), size);
}

#endif
