#include "nas_config.h"

#include "board.h"

#define NAMESPACE "voiture"
#define CONFIG_KEY "config"

static char s_text[TCFG_MAX_TEXT];

bool nas_config_load(tcfg_t *out)
{
    size_t len = sizeof(s_text);
    return board_settings_get_blob(NAMESPACE, CONFIG_KEY, s_text, &len) && tcfg_parse(s_text, len, out);
}

bool nas_config_save(const char *text, size_t len)
{
    return len <= TCFG_MAX_TEXT && board_settings_set_blob(NAMESPACE, CONFIG_KEY, text, len);
}
