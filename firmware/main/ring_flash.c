#include "ring_flash.h"

#include <stdio.h>

#include "esp_partition.h"
#include "psa/crypto.h"

static bool part_read(void *ctx, uint32_t off, void *buf, size_t len)
{
    return esp_partition_read(ctx, off, buf, len) == ESP_OK;
}

static bool part_write(void *ctx, uint32_t off, const void *buf, size_t len)
{
    return esp_partition_write(ctx, off, buf, len) == ESP_OK;
}

static bool part_erase(void *ctx, uint32_t off)
{
    return esp_partition_erase_range(ctx, off, TC_SECTOR_SIZE) == ESP_OK;
}

bool ring_flash_mount(tc_ring_t *ring)
{
    const esp_partition_t *part = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, 0x40, "trips");
    if (part == NULL) {
        return false;
    }
    tc_flash_t fl = {
        .ctx = (void *)part,
        .size = part->size - part->size % TC_SECTOR_SIZE,
        .read = part_read,
        .write = part_write,
        .erase = part_erase,
    };
    return tc_ring_mount(ring, &fl);
}

bool ring_flash_sha256(const tc_ring_t *ring, const tc_pending_t *p, SemaphoreHandle_t lock, char hex[65])
{
    static uint8_t sector[TC_SECTOR_PAYLOAD]; /* une seule tâche à la fois : réseau, ou service USB */
    psa_hash_operation_t op = PSA_HASH_OPERATION_INIT;
    if (psa_hash_setup(&op, PSA_ALG_SHA_256) != PSA_SUCCESS) {
        return false;
    }
    for (uint32_t k = 0; k < p->sectors; k++) {
        uint32_t len = 0;
        if (lock != NULL) {
            xSemaphoreTake(lock, portMAX_DELAY);
        }
        bool ok = tc_ring_read_sector(ring, p, k, sector, &len);
        if (lock != NULL) {
            xSemaphoreGive(lock);
        }
        if (!ok || psa_hash_update(&op, sector, len) != PSA_SUCCESS) {
            psa_hash_abort(&op);
            return false;
        }
    }
    uint8_t digest[32];
    size_t len;
    if (psa_hash_finish(&op, digest, sizeof(digest), &len) != PSA_SUCCESS) {
        return false;
    }
    for (int i = 0; i < 32; i++) {
        snprintf(hex + 2 * i, 3, "%02x", digest[i]);
    }
    return true;
}
