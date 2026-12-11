/*
 * The part of ESP-IDF v6.0.3 the simulated firmware calls, with the same names, types and fields as the real headers;
 * implemented by sim_idf.c (memory, clock, randomness, microSD, internal flash, NVS) and sim_bus.c (TWAI). Each
 * header the firmware includes (esp_timer.h, driver/sdmmc_host.h…) only includes this one.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>

#include "freertos/FreeRTOS.h"

/* ----------------------------------------------------------------------------------------- common ---- */

typedef int esp_err_t;
#define ESP_OK 0
#define ESP_FAIL (-1)
#define ESP_ERR_NO_MEM 0x101
#define ESP_ERR_INVALID_ARG 0x102
#define ESP_ERR_INVALID_STATE 0x103
#define ESP_ERR_NOT_FOUND 0x105
#define ESP_ERR_TIMEOUT 0x107
#define ESP_ERR_NVS_NOT_FOUND 0x1102

#define IRAM_ATTR
#define DMA_ATTR
#define RTC_NOINIT_ATTR
#define EXT_RAM_BSS_ATTR

/* ------------------------------------------------------------------------------- memory, system ---- */

#define MALLOC_CAP_8BIT (1u << 2)
#define MALLOC_CAP_DMA (1u << 3)
#define MALLOC_CAP_SPIRAM (1u << 10)
#define MALLOC_CAP_INTERNAL (1u << 11)
void *heap_caps_malloc(size_t size, uint32_t caps);
void *heap_caps_calloc(size_t n, size_t size, uint32_t caps);
size_t heap_caps_get_free_size(uint32_t caps);
size_t heap_caps_get_minimum_free_size(uint32_t caps);

uint32_t esp_random(void);
_Noreturn void esp_restart(void);
int64_t esp_timer_get_time(void);
esp_err_t esp_wifi_stop(void);

typedef int32_t psa_status_t;
psa_status_t psa_crypto_init(void);

typedef struct {
    uint32_t magic_word;
    uint32_t secure_version;
    uint32_t reserv1[2];
    char version[32];
    char project_name[32];
    char time[16];
    char date[16];
    char idf_ver[32];
    uint8_t app_elf_sha256[32];
} esp_app_desc_t;
const esp_app_desc_t *esp_app_get_description(void);

/* ------------------------------------------------------------------------------------------- GPIO ---- */

typedef int gpio_num_t;
#define GPIO_NUM_NC (-1)
#define GPIO_NUM_1 1
#define GPIO_NUM_2 2
#define GPIO_NUM_11 11
#define GPIO_NUM_12 12
#define GPIO_NUM_13 13
#define GPIO_NUM_14 14
#define GPIO_NUM_21 21
#define GPIO_NUM_38 38
#define GPIO_NUM_40 40
#define GPIO_NUM_41 41
#define GPIO_NUM_47 47
#define GPIO_NUM_48 48
typedef enum { GPIO_MODE_DISABLE = 0, GPIO_MODE_INPUT = 1, GPIO_MODE_OUTPUT = 2 } gpio_mode_t;
typedef enum { GPIO_PULLUP_ONLY, GPIO_PULLDOWN_ONLY, GPIO_PULLUP_PULLDOWN, GPIO_FLOATING } gpio_pull_mode_t;
esp_err_t gpio_reset_pin(gpio_num_t gpio);
esp_err_t gpio_set_direction(gpio_num_t gpio, gpio_mode_t mode);
esp_err_t gpio_set_pull_mode(gpio_num_t gpio, gpio_pull_mode_t pull);
int gpio_get_level(gpio_num_t gpio);

/* ---------------------------------------------------------------------------------------- microSD ---- */

#define SDMMC_FREQ_DEFAULT 20000
#define SDMMC_FREQ_HIGHSPEED 40000
#define SDMMC_HOST_SLOT_1 1
typedef struct {
    int slot;
    int max_freq_khz;
} sdmmc_host_t;
#define SDMMC_HOST_DEFAULT() ((sdmmc_host_t){.slot = SDMMC_HOST_SLOT_1, .max_freq_khz = SDMMC_FREQ_DEFAULT})
typedef struct {
    gpio_num_t clk, cmd, d0, d1, d2, d3, d4, d5, d6, d7, cd, wp;
    uint8_t width;
    uint32_t flags;
} sdmmc_slot_config_t;
#define SDMMC_SLOT_CONFIG_DEFAULT() ((sdmmc_slot_config_t){.cd = GPIO_NUM_NC, .wp = GPIO_NUM_NC, .width = 0})
typedef struct {
    int capacity;    /* total number of sectors */
    int sector_size; /* sector size in bytes */
} sdmmc_csd_t;
typedef struct {
    sdmmc_csd_t csd;
} sdmmc_card_t;
esp_err_t sdmmc_host_init(void);
esp_err_t sdmmc_host_init_slot(int slot, const sdmmc_slot_config_t *slot_config);
esp_err_t sdmmc_host_deinit(void);
esp_err_t sdmmc_card_init(const sdmmc_host_t *host, sdmmc_card_t *out_card);
esp_err_t sdmmc_read_sectors(sdmmc_card_t *card, void *dst, size_t start_sector, size_t sector_count);
esp_err_t sdmmc_write_sectors(sdmmc_card_t *card, const void *src, size_t start_sector, size_t sector_count);

/* --------------------------------------------------------------------------------- internal flash ---- */

typedef int esp_partition_type_t;
typedef int esp_partition_subtype_t;
#define ESP_PARTITION_TYPE_DATA 1
typedef struct {
    esp_partition_type_t type;
    esp_partition_subtype_t subtype;
    uint32_t address;
    uint32_t size;
    char label[17];
} esp_partition_t;
const esp_partition_t *esp_partition_find_first(esp_partition_type_t type, esp_partition_subtype_t subtype,
                                                const char *label);
esp_err_t esp_partition_read(const esp_partition_t *partition, size_t src_offset, void *dst, size_t size);
esp_err_t esp_partition_write(const esp_partition_t *partition, size_t dst_offset, const void *src, size_t size);
esp_err_t esp_partition_erase_range(const esp_partition_t *partition, size_t offset, size_t size);

/* -------------------------------------------------------------------------------------------- NVS ---- */

typedef uint32_t nvs_handle_t;
typedef enum { NVS_READONLY, NVS_READWRITE } nvs_open_mode_t;
esp_err_t nvs_open(const char *name, nvs_open_mode_t mode, nvs_handle_t *out);
esp_err_t nvs_get_blob(nvs_handle_t h, const char *key, void *out, size_t *len);
esp_err_t nvs_set_blob(nvs_handle_t h, const char *key, const void *value, size_t len);
esp_err_t nvs_commit(nvs_handle_t h);
void nvs_close(nvs_handle_t h);

/* ------------------------------------------------------------------------------------------- TWAI ---- */

typedef enum { TWAI_ERROR_ACTIVE, TWAI_ERROR_WARNING, TWAI_ERROR_PASSIVE, TWAI_ERROR_BUS_OFF } twai_error_state_t;
typedef union {
    struct {
        uint32_t arb_lost : 1;
        uint32_t bit_err : 1;
        uint32_t form_err : 1;
        uint32_t stuff_err : 1;
        uint32_t ack_err : 1;
    };
    uint32_t val;
} twai_error_flags_t;
typedef struct {
    uint32_t id;
    uint16_t dlc;
    struct {
        uint32_t ide : 1;
        uint32_t rtr : 1;
        uint32_t fdf : 1;
        uint32_t brs : 1;
        uint32_t esi : 1;
    };
    union {
        uint64_t timestamp;
        uint64_t trigger_time;
    };
} twai_frame_header_t;
typedef struct {
    uint32_t brp;
    uint8_t prop_seg;
    uint8_t tseg_1;
    uint8_t tseg_2;
    uint8_t sjw;
    uint8_t ssp_offset;
} twai_timing_advanced_config_t;
typedef struct {
    uint32_t bitrate;
    uint16_t sp_permill;
    uint16_t ssp_permill;
} twai_timing_basic_config_t;
typedef struct twai_node_base *twai_node_handle_t;
typedef struct {
    twai_frame_header_t header;
    uint8_t *buffer;
    size_t buffer_len;
    uint8_t tx_queue_priority;
} twai_frame_t;
typedef struct {
    bool is_tx_success;
    const twai_frame_t *done_tx_frame;
} twai_tx_done_event_data_t;
typedef struct {
    int unused;
} twai_rx_done_event_data_t;
typedef struct {
    twai_error_state_t old_sta;
    twai_error_state_t new_sta;
} twai_state_change_event_data_t;
typedef struct {
    twai_error_flags_t err_flags;
} twai_error_event_data_t;
typedef struct {
    bool (*on_tx_done)(twai_node_handle_t handle, const twai_tx_done_event_data_t *edata, void *user_ctx);
    bool (*on_rx_done)(twai_node_handle_t handle, const twai_rx_done_event_data_t *edata, void *user_ctx);
    bool (*on_state_change)(twai_node_handle_t handle, const twai_state_change_event_data_t *edata, void *user_ctx);
    bool (*on_error)(twai_node_handle_t handle, const twai_error_event_data_t *edata, void *user_ctx);
} twai_event_callbacks_t;
typedef int twai_clock_source_t;
typedef struct {
    struct {
        gpio_num_t tx;
        gpio_num_t rx;
        gpio_num_t quanta_clk_out;
        gpio_num_t bus_off_indicator;
    } io_cfg;
    twai_clock_source_t clk_src;
    twai_timing_basic_config_t bit_timing;
    twai_timing_basic_config_t data_timing;
    uint32_t timestamp_resolution_hz;
    int8_t fail_retry_cnt;
    uint32_t tx_queue_depth;
    int intr_priority;
    struct {
        uint32_t enable_self_test : 1;
        uint32_t enable_loopback : 1;
        uint32_t enable_listen_only : 1;
        uint32_t no_receive_rtr : 1;
        uint32_t sleep_allow_pd : 1;
        uint32_t enable_scheduled_tx : 1;
    } flags;
} twai_onchip_node_config_t;
esp_err_t twai_new_node_onchip(const twai_onchip_node_config_t *node_config, twai_node_handle_t *node_ret);
esp_err_t twai_node_enable(twai_node_handle_t node);
esp_err_t twai_node_disable(twai_node_handle_t node);
esp_err_t twai_node_delete(twai_node_handle_t node);
esp_err_t twai_node_register_event_callbacks(twai_node_handle_t node, const twai_event_callbacks_t *cbs,
                                             void *user_data);
esp_err_t twai_node_reconfig_timing(twai_node_handle_t node, const twai_timing_advanced_config_t *bit_timing,
                                    const twai_timing_advanced_config_t *data_timing);
esp_err_t twai_node_transmit(twai_node_handle_t node, const twai_frame_t *frame, int timeout_ms);
esp_err_t twai_node_receive_from_isr(twai_node_handle_t node, twai_frame_t *rx_frame);
