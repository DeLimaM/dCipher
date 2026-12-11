#include "board_service.h"

#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "archive.h"
#include "auto_mode.h"
#include "board.h"
#include "poll_plan.h"
#include "sleep_mode.h"

static board_service_write_t s_write;

void board_service_init(board_service_write_t write)
{
    s_write = write;
}

void board_service_line(void *ctx, const char *line, size_t len)
{
    char out[900];
    size_t n = 0;
    if (len == 2 && line[0] == 'X') {
        switch (line[1]) {
        case 'I': { /* version, poll list, archive */
            static tc_poll_plan_t plan;
            poll_plan_load(&plan);
            n = archive_info(out, sizeof(out), FW_VERSION, plan.version);
            break;
        }
        case 'D': /* microSD */
            n = archive_report(out, sizeof(out));
            break;
        case 'O': /* OBD chip */
            n = board_obd_chip_probe(out, sizeof(out));
            break;
        case 'S': /* sleep right away (tests) */
            sleep_mode_force();
            n = (size_t)snprintf(out, sizeof(out), "XS ok\r");
            break;
        case 'V': /* sleep: state and voltage */
            n = sleep_mode_report(out, sizeof(out));
            break;
        default:
            break;
        }
    } else if (len == 8 && memcmp(line, "XT erase", 8) == 0) {
        /* microSD capacity check, erases the archive. Named in full: nobody types it by accident. */
        n = archive_probe(out, sizeof(out));
    }
    if (n == 0) {
        static const char UNKNOWN[] = "XE unknown\r";
        s_write(ctx, UNKNOWN, strlen(UNKNOWN));
        return;
    }
    s_write(ctx, out, n);
}
