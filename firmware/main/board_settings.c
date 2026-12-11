/* Settings memory: the NVS partition, read and written one key at a time (board.h). */
#include <string.h>

#include "board.h"
#include "nvs.h"
#include "nvs_flash.h"

void board_settings_init(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }
}

bool board_settings_exist(const char *ns)
{
    nvs_handle_t h;
    if (nvs_open(ns, NVS_READONLY, &h) != ESP_OK) {
        return false;
    }
    nvs_close(h);
    return true;
}

void board_settings_get_str(const char *ns, const char *key, char *out, size_t size)
{
    nvs_handle_t h;
    size_t len = size;
    bool ok = nvs_open(ns, NVS_READONLY, &h) == ESP_OK;
    if (ok) {
        ok = nvs_get_str(h, key, out, &len) == ESP_OK;
        nvs_close(h);
    }
    if (!ok) {
        out[0] = '\0';
    }
}

bool board_settings_get_u8(const char *ns, const char *key, uint8_t *value)
{
    nvs_handle_t h;
    if (nvs_open(ns, NVS_READONLY, &h) != ESP_OK) {
        return false;
    }
    bool ok = nvs_get_u8(h, key, value) == ESP_OK;
    nvs_close(h);
    return ok;
}

bool board_settings_get_u16(const char *ns, const char *key, uint16_t *value)
{
    nvs_handle_t h;
    if (nvs_open(ns, NVS_READONLY, &h) != ESP_OK) {
        return false;
    }
    bool ok = nvs_get_u16(h, key, value) == ESP_OK;
    nvs_close(h);
    return ok;
}

bool board_settings_set_u16(const char *ns, const char *key, uint16_t value)
{
    nvs_handle_t h;
    if (nvs_open(ns, NVS_READWRITE, &h) != ESP_OK) {
        return false;
    }
    bool ok = nvs_set_u16(h, key, value) == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}

bool board_settings_get_blob(const char *ns, const char *key, void *out, size_t *len)
{
    nvs_handle_t h;
    if (nvs_open(ns, NVS_READONLY, &h) != ESP_OK) {
        return false;
    }
    bool ok = nvs_get_blob(h, key, out, len) == ESP_OK;
    nvs_close(h);
    return ok;
}

bool board_settings_set_blob(const char *ns, const char *key, const void *data, size_t len)
{
    nvs_handle_t h;
    if (nvs_open(ns, NVS_READWRITE, &h) != ESP_OK) {
        return false;
    }
    bool ok = nvs_set_blob(h, key, data, len) == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}
