#include "archive_sd.h"

#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

#include "board.h"

#if BOARD_HAS_SD

#include "driver/gpio.h"
#include "driver/sdmmc_host.h"
#include "esp_attr.h"
#include "esp_heap_caps.h"
#include "esp_random.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "sdmmc_cmd.h"

/* 1 Mo en PSRAM, ~80 s de bus entier : de quoi attendre une carte lente, ou le montage au démarrage. */
#define POOL_SECTORS 256u
#define SD_PRIORITY 7 /* sous l'enregistreur (8), qui ne l'attend jamais */
#define MAX_WRITE_FAILS 3u
#define MAX_SKIPS 16u /* secteurs illisibles sautés d'un coup, pour ne pas tenir le verrou */

typedef enum { ST_IDLE, ST_STARTING, ST_READY, ST_ABSENT, ST_FAILED } state_t;

typedef struct {
    uint8_t *buf;
    uint32_t len;
    uint32_t session;
    uint8_t flags;
} item_t;

static const char *const STATE_NAMES[] = {"idle", "starting", "ready", "absent", "failed"};

static sdmmc_card_t s_card;
static ta_t s_ta;
/* Tout passe par ce tampon interne : le DMA du lecteur n'atteint pas la PSRAM. */
DMA_ATTR static uint8_t s_io[TA_SECTOR_SIZE];
static SemaphoreHandle_t s_lock;
static QueueHandle_t s_free, s_write;
static atomic_int s_state = ST_IDLE;
static atomic_bool s_park, s_parked;
static int s_detect = -1;
static uint64_t s_card_blocks;
static struct {
    uint32_t written, write_failed, discarded, no_buffer;
} s_stats;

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

/* Carte montée une fois par démarrage, par la première tâche qui en a besoin. */
static ta_dev_t card_dev(void)
{
    return (ta_dev_t){.ctx = &s_card, .blocks = s_card_blocks, .read = dev_read, .write = dev_write};
}

static bool mount(void)
{
    ta_dev_t dev = card_dev();
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bool ok = ta_mount(&s_ta, &dev, s_io, esp_random());
    xSemaphoreGive(s_lock);
    atomic_store(&s_state, ok ? ST_READY : ST_FAILED);
    return ok;
}

static bool archive_open(void)
{
    int expected = ST_IDLE;
    if (!atomic_compare_exchange_strong(&s_state, &expected, ST_STARTING)) {
        while (atomic_load(&s_state) == ST_STARTING) {
            vTaskDelay(pdMS_TO_TICKS(20));
        }
        return atomic_load(&s_state) == ST_READY;
    }
    if (!card_init()) {
        atomic_store(&s_state, ST_ABSENT);
        return false;
    }
    return mount();
}

static void lock_init(void)
{
    if (s_lock == NULL) {
        s_lock = xSemaphoreCreateMutex();
    }
}

/* ------------------------------------------------------------------------------------------- écriture ---- */

static void sd_task(void *arg)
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
                    atomic_store(&s_state, ST_FAILED); /* carte retirée ou morte : on n'insiste pas */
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
    lock_init();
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
    xTaskCreatePinnedToCore(sd_task, "sd", 4096, NULL, SD_PRIORITY, NULL, 1);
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
    int st = atomic_load(&s_state);
    return s_write != NULL && (st == ST_STARTING || st == ST_READY || st == ST_IDLE);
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

uint32_t archive_card_id(void)
{
    return s_ta.card_id;
}

uint32_t archive_read_chunk(uint8_t *out, uint32_t max, uint32_t *first)
{
    if (atomic_load(&s_state) != ST_READY) {
        return 0;
    }
    uint32_t n = 0, skips = 0;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    *first = s_ta.sent_seq;
    xSemaphoreGive(s_lock);
    while (n < max) {
        xSemaphoreTake(s_lock, portMAX_DELAY); /* un secteur à la fois : l'écriture passe entre deux */
        uint32_t seq = *first + n;
        bool more = seq < s_ta.next_seq;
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

bool archive_mark_sent(uint32_t upto)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bool ok = ta_mark_sent(&s_ta, upto);
    xSemaphoreGive(s_lock);
    return ok;
}

size_t archive_status_json(char *out, size_t size)
{
    int st = atomic_load(&s_state);
    xSemaphoreTake(s_lock, portMAX_DELAY);
    int n = snprintf(out, size,
                     ",\"archive\":{\"state\":\"%s\",\"detect\":%d,\"card_mb\":%" PRIu64 ",\"card_id\":\"%08" PRIx32
                     "\",\"sectors\":%" PRIu32 ",\"next_seq\":%" PRIu32 ",\"unsent\":%" PRIu32
                     ",\"overwritten\":%" PRIu32 ",\"write_errors\":%" PRIu32 ",\"skipped\":%" PRIu32
                     ",\"rolled\":%" PRIu32 ",\"formatted\":%s,\"written\":%" PRIu32 ",\"discarded\":%" PRIu32
                     ",\"no_buffer\":%" PRIu32 "}",
                     STATE_NAMES[st], s_detect, s_card_blocks * TA_BLOCK / (1024u * 1024u), s_ta.card_id,
                     s_ta.sectors, s_ta.next_seq, st == ST_READY ? ta_unsent(&s_ta) : 0, s_ta.overwritten,
                     s_ta.write_errors, s_ta.skipped, s_ta.rolled, s_ta.formatted ? "true" : "false",
                     s_stats.written, s_stats.discarded, s_stats.no_buffer);
    xSemaphoreGive(s_lock);
    return n < 0 ? 0 : (size_t)n < size ? (size_t)n : size - 1;
}

size_t archive_report(char *out, size_t size)
{
    lock_init();
    archive_open();
    int st = atomic_load(&s_state);
    int n;
    if (st != ST_READY) {
        n = snprintf(out, size, "XD %s %d\r", STATE_NAMES[st], s_detect);
    } else {
        xSemaphoreTake(s_lock, portMAX_DELAY);
        n = snprintf(out, size,
                     "XD ready %d %" PRIu64 " %08" PRIx32 " %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32
                     " %d\r",
                     s_detect, s_card_blocks * TA_BLOCK / (1024u * 1024u), s_ta.card_id, s_ta.sectors, s_ta.next_seq,
                     s_ta.sent_seq, s_ta.overwritten, s_ta.rolled, s_ta.formatted ? 1 : 0);
        xSemaphoreGive(s_lock);
    }
    return n < 0 ? 0 : (size_t)n < size ? (size_t)n : size - 1;
}

size_t archive_probe(char *out, size_t size)
{
    lock_init();
    archive_open(); /* une archive illisible (FAILED) se contrôle aussi : la carte, elle, répond */
    int st = atomic_load(&s_state);
    if (st != ST_READY && st != ST_FAILED) {
        int n = snprintf(out, size, "XT %s\r", STATE_NAMES[st]);
        return n < 0 ? 0 : (size_t)n < size ? (size_t)n : size - 1;
    }
    uint32_t positions = 0;
    ta_dev_t dev = card_dev();
    xSemaphoreTake(s_lock, portMAX_DELAY);
    int32_t bad = ta_probe(&dev, s_io, esp_random(), &positions);
    xSemaphoreGive(s_lock);
    mount(); /* points de reprise effacés : archive neuve */
    int n = snprintf(out, size, "XT %s %" PRIu32 " %" PRId32 " %" PRIu64 "\r", bad == 0 ? "ok" : "bad", positions, bad,
                     s_card_blocks * TA_BLOCK / (1024u * 1024u));
    return n < 0 ? 0 : (size_t)n < size ? (size_t)n : size - 1;
}

#else /* carte sans lecteur microSD */

void archive_start(void)
{
}

bool archive_stream_init(ta_stream_t *s)
{
    memset(s, 0, sizeof(*s));
    return false;
}

bool archive_accepting(void)
{
    return false;
}

void archive_park(uint32_t timeout_ms)
{
    (void)timeout_ms;
}

uint32_t archive_unsent(void)
{
    return 0;
}

uint32_t archive_card_id(void)
{
    return 0;
}

uint32_t archive_read_chunk(uint8_t *out, uint32_t max, uint32_t *first)
{
    (void)out;
    (void)max;
    *first = 0;
    return 0;
}

bool archive_mark_sent(uint32_t upto)
{
    (void)upto;
    return false;
}

size_t archive_status_json(char *out, size_t size)
{
    if (size > 0) {
        out[0] = '\0';
    }
    return 0;
}

size_t archive_report(char *out, size_t size)
{
    int n = snprintf(out, size, "XD none\r");
    return n < 0 ? 0 : (size_t)n;
}

size_t archive_probe(char *out, size_t size)
{
    int n = snprintf(out, size, "XT none\r");
    return n < 0 ? 0 : (size_t)n;
}

#endif
