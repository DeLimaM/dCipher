#include "poll_plan.h"

#include <string.h>

#include "board.h"
#include "poll_table.h"

#define NAMESPACE "voiture"
#define PLAN_KEY "plan"

static char s_text[TC_POLL_PLAN_MAX_TEXT];

static void load_default(tc_poll_plan_t *out)
{
    static const char DEFAULT_TEXT[] = TC_POLL_PLAN_DEFAULT;
    /* Checked by the host tests (test_generated_tables): always readable. */
    tc_poll_plan_parse(DEFAULT_TEXT, strlen(DEFAULT_TEXT), out);
}

bool poll_plan_load(tc_poll_plan_t *out)
{
    size_t len = sizeof(s_text);
    bool ok = board_settings_get_blob(NAMESPACE, PLAN_KEY, s_text, &len) && tc_poll_plan_parse(s_text, len, out);
    if (!ok) {
        load_default(out);
    }
    return ok;
}

bool poll_plan_save(const char *text, size_t len)
{
    return len <= TC_POLL_PLAN_MAX_TEXT && board_settings_set_blob(NAMESPACE, PLAN_KEY, text, len);
}
