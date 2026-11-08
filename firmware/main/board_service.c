#include "board_service.h"

#include <stdbool.h>
#include <string.h>

#include "auto_mode.h"
#include "poll_table.h"
#include "psa/crypto.h"
#include "ring_flash.h"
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
