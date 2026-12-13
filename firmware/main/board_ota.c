/*
 * The two application slots and the bootloader's rollback (board.h). An image is written into the slot not running;
 * esp_ota_end checks it, signature included (CONFIG_SECURE_SIGNED_ON_UPDATE_NO_SECURE_BOOT): only an image signed
 * with the key of the running one is accepted.
 */
#include <stdio.h>

#include "board.h"
#include "esp_app_desc.h"
#include "esp_ota_ops.h"
#include "esp_partition.h"

static const esp_partition_t *s_slot; /* slot the next image goes to: board_ota_slot */
static esp_ota_handle_t s_ota;        /* writing in progress, 0 if none */

bool board_ota_pending(void)
{
    esp_ota_img_states_t state;
    return esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) == ESP_OK &&
           state == ESP_OTA_IMG_PENDING_VERIFY;
}

/* Read from otadata only: esp_ota_get_last_invalid_partition would check the image's signature, an RSA computation
 * too deep for the main task's stack (CONFIG_ESP_MAIN_TASK_STACK_SIZE) this runs on at boot. */
bool board_ota_rejected(char *version, size_t size)
{
    const esp_partition_t *running = esp_ota_get_running_partition();
    for (uint8_t i = 0; i < esp_ota_get_app_partition_count(); i++) {
        esp_partition_subtype_t slot = (esp_partition_subtype_t)(ESP_PARTITION_SUBTYPE_APP_OTA_MIN + i);
        const esp_partition_t *p = esp_partition_find_first(ESP_PARTITION_TYPE_APP, slot, NULL);
        esp_ota_img_states_t state;
        esp_app_desc_t desc;
        if (p != NULL && p != running && esp_ota_get_state_partition(p, &state) == ESP_OK &&
            (state == ESP_OTA_IMG_ABORTED || state == ESP_OTA_IMG_INVALID)) {
            if (esp_ota_get_partition_description(p, &desc) != ESP_OK) {
                return false;
            }
            snprintf(version, size, "%s", desc.version);
            return true;
        }
    }
    return false;
}

bool board_ota_confirm(void)
{
    return esp_ota_mark_app_valid_cancel_rollback() == ESP_OK;
}

bool board_ota_slot(size_t *size)
{
    s_slot = esp_ota_get_next_update_partition(NULL);
    *size = s_slot != NULL ? s_slot->size : 0;
    return s_slot != NULL;
}

bool board_ota_begin(size_t image_size)
{
    s_ota = 0;
    return esp_ota_begin(s_slot, image_size, &s_ota) == ESP_OK;
}

bool board_ota_write(const void *buf, size_t len)
{
    return esp_ota_write(s_ota, buf, len) == ESP_OK;
}

void board_ota_abort(void)
{
    if (s_ota != 0) {
        esp_ota_abort(s_ota);
        s_ota = 0;
    }
}

bool board_ota_end(void)
{
    esp_ota_handle_t ota = s_ota;
    s_ota = 0;
    return esp_ota_end(ota) == ESP_OK;
}

bool board_ota_boot_next(void)
{
    return esp_ota_set_boot_partition(s_slot) == ESP_OK;
}
