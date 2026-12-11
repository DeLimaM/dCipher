/* Storage for the whole-bus archive (board.h): the microSD reader and the internal flash's "trips" partition, both
 * seen by the archive (tcarchive.h) as a device of 512-byte blocks. */
#include "board.h"
#include "board_pins.h"
#include "driver/sdmmc_host.h"
#include "esp_partition.h"
#include "sdmmc_cmd.h"

#define FLASH_SUBTYPE 0x40

static sdmmc_card_t s_card;
static uint64_t s_card_blocks;
static ta_flash_t s_flash;

/* ------------------------------------------------------------------------------------------------ microSD ---- */

static bool sd_read(void *ctx, uint32_t lba, void *buf, uint32_t count)
{
    return sdmmc_read_sectors(ctx, buf, lba, count) == ESP_OK;
}

static bool sd_write(void *ctx, uint32_t lba, const void *buf, uint32_t count)
{
    return sdmmc_write_sectors(ctx, buf, lba, count) == ESP_OK;
}

/* As in wican-fw: 4 bits, 40 MHz, no internal pull-up (the board has its own). */
bool board_sd_open(ta_dev_t *dev, int *detect)
{
    gpio_reset_pin(BOARD_SD_DETECT);
    gpio_set_direction(BOARD_SD_DETECT, GPIO_MODE_INPUT);
    gpio_set_pull_mode(BOARD_SD_DETECT, GPIO_PULLUP_ONLY);
    *detect = gpio_get_level(BOARD_SD_DETECT);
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
    slot.d4 = slot.d5 = slot.d6 = slot.d7 = GPIO_NUM_NC; /* the S3 default values are PSRAM pins */
    if (sdmmc_host_init() != ESP_OK) {
        return false;
    }
    if (sdmmc_host_init_slot(host.slot, &slot) != ESP_OK || sdmmc_card_init(&host, &s_card) != ESP_OK) {
        sdmmc_host_deinit();
        return false;
    }
    s_card_blocks = (uint64_t)s_card.csd.capacity * s_card.csd.sector_size / TA_BLOCK;
    *dev = (ta_dev_t){.ctx = &s_card, .blocks = s_card_blocks, .read = sd_read, .write = sd_write};
    return true;
}

uint32_t board_sd_mb(void)
{
    return (uint32_t)(s_card_blocks * TA_BLOCK / (1024u * 1024u));
}

/* ----------------------------------------------------------------------------------------- internal flash ---- */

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

bool board_flash_open(ta_dev_t *dev)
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
    ta_flash_dev(dev, &s_flash);
    return true;
}
