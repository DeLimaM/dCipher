#include "board_service.h"

#include <stdbool.h>
#include <string.h>

#include "archive_sd.h"
#include "auto_mode.h"
#include "board.h"
#include "poll_table.h"
#include "psa/crypto.h"
#include "ring_flash.h"
#include "sleep_mode.h"
#include "tripusb.h"

static tc_ring_t s_ring;
static tu_t s_service;
static board_service_write_t s_write;
static bool s_mounted;

static bool service_sha256(void *ctx, const tc_ring_t *ring, const tc_pending_t *p, char hex[TU_SHA256_HEX])
{
    (void)ctx;
    return ring_flash_sha256(ring, p, NULL, hex);
}

void board_service_init(board_service_write_t write)
{
    s_write = write;
}

void board_service_line(void *ctx, const char *line, size_t len)
{
    /* Veille (sleep_mode.c), sans le journal : XV état et tension, XS veille tout de suite (essais). XD : microSD. */
    if (len == 2 && line[0] == 'X' && (line[1] == 'V' || line[1] == 'S' || line[1] == 'O' || line[1] == 'D')) {
        char out[900];
        if (line[1] == 'D') {
            size_t n = archive_report(out, sizeof(out));
            s_write(ctx, out, n);
        } else if (line[1] == 'O') {
            size_t n = board_obd_chip_probe(out, sizeof(out));
            s_write(ctx, out, n);
        } else if (line[1] == 'S') {
            sleep_mode_force();
            static const char OK[] = "XS ok\r";
            s_write(ctx, OK, strlen(OK));
        } else {
            size_t n = sleep_mode_report(out, sizeof(out));
            s_write(ctx, out, n);
        }
        return;
    }
    /* XT erase : contrôle de capacité de la microSD, efface l'archive. Nommé en entier : on ne le tape pas par hasard. */
    if (len == 8 && memcmp(line, "XT erase", 8) == 0) {
        char out[96];
        s_write(ctx, out, archive_probe(out, sizeof(out)));
        return;
    }
    if (!s_mounted) {
        s_mounted = ring_flash_mount(&s_ring) && psa_crypto_init() == PSA_SUCCESS;
        if (!s_mounted) {
            static const char ERROR[] = "XE no-journal\r";
            s_write(ctx, ERROR, strlen(ERROR));
            return;
        }
        s_service = (tu_t){
            .ring = &s_ring,
            .write = s_write,
            .sha256 = service_sha256,
            .ctx = ctx,
            .firmware = FW_VERSION,
            .defs = TC_DEFS_VERSION,
        };
    }
    tu_handle_line(&s_service, line, len);
}
