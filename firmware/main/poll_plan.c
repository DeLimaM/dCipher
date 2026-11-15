#include "poll_plan.h"

#include <string.h>

#include "nvs.h"
#include "poll_table.h"

#define PLAN_KEY "plan"

static char s_text[TC_POLL_PLAN_MAX_TEXT];

static void load_default(tc_poll_plan_t *out)
{
    static const char DEFAULT_TEXT[] = TC_POLL_PLAN_DEFAULT;
    /* Contrôlée par les tests hôte (test_generated_tables) : toujours lisible. */
    tc_poll_plan_parse(DEFAULT_TEXT, strlen(DEFAULT_TEXT), out);
}

bool poll_plan_load(tc_poll_plan_t *out)
{
    nvs_handle_t h;
    bool ok = false;
    if (nvs_open("voiture", NVS_READONLY, &h) == ESP_OK) {
        size_t len = sizeof(s_text);
        ok = nvs_get_blob(h, PLAN_KEY, s_text, &len) == ESP_OK && tc_poll_plan_parse(s_text, len, out);
        nvs_close(h);
    }
    if (!ok) {
        load_default(out);
    }
    return ok;
}

bool poll_plan_save(const char *text, size_t len)
{
    nvs_handle_t h;
    if (len > TC_POLL_PLAN_MAX_TEXT) {
        return false;
    }
    if (nvs_open("voiture", NVS_READWRITE, &h) != ESP_OK) {
        return false;
    }
    bool ok = nvs_set_blob(h, PLAN_KEY, text, len) == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}
