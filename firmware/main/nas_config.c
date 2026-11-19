#include "nas_config.h"

#include "nvs.h"

#define CONFIG_KEY "config"

static char s_text[TCFG_MAX_TEXT];

bool nas_config_load(tcfg_t *out)
{
    nvs_handle_t h;
    bool ok = false;
    if (nvs_open("voiture", NVS_READONLY, &h) == ESP_OK) {
        size_t len = sizeof(s_text);
        ok = nvs_get_blob(h, CONFIG_KEY, s_text, &len) == ESP_OK && tcfg_parse(s_text, len, out);
        nvs_close(h);
    }
    return ok;
}

bool nas_config_save(const char *text, size_t len)
{
    nvs_handle_t h;
    if (len > TCFG_MAX_TEXT || nvs_open("voiture", NVS_READWRITE, &h) != ESP_OK) {
        return false;
    }
    bool ok = nvs_set_blob(h, CONFIG_KEY, text, len) == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}
