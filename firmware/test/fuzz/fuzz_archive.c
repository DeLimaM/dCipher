/* The archive on a card that flips bits, in any order of writes, reads and restarts: it stays within the card. */
#include <stdlib.h>
#include <string.h>

#include "tcarchive.h"

enum { SECTORS = 8, STATE_BLOCKS = 4 };

static uint8_t card[TA_DATA_LBA * TA_BLOCK + SECTORS * TA_SECTOR_SIZE];
static const uint8_t *input;
static size_t left;

static uint8_t next(void)
{
    if (left == 0) {
        return 0;
    }
    left--;
    return *input++;
}

static uint8_t *blocks(uint32_t lba, uint32_t count)
{
    if (((uint64_t)lba + count) * TA_BLOCK > sizeof card) {
        abort();
    }
    return card + (size_t)lba * TA_BLOCK;
}

static bool read_card(void *ctx, uint32_t lba, void *buf, uint32_t count)
{
    (void)ctx;
    memcpy(buf, blocks(lba, count), (size_t)count * TA_BLOCK);
    return true;
}

static bool write_card(void *ctx, uint32_t lba, const void *buf, uint32_t count)
{
    (void)ctx;
    memcpy(blocks(lba, count), buf, (size_t)count * TA_BLOCK);
    return true;
}

static void flip_bits(void)
{
    size_t at = (size_t)(next() << 8 | next()) * 7;
    if (next() & 1) {
        at = TA_DATA_LBA * TA_BLOCK + at * 97 % (SECTORS * TA_SECTOR_SIZE);
    } else {
        at %= STATE_BLOCKS * TA_BLOCK;
    }
    card[at] ^= next();
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size)
{
    static uint8_t io[TA_SECTOR_SIZE], payload[TA_SECTOR_PAYLOAD];
    static ta_t archive;
    const ta_dev_t device = {.blocks = sizeof card / TA_BLOCK, .read = read_card, .write = write_card};
    input = data;
    left = size;
    memset(card, 0, STATE_BLOCKS * TA_BLOCK); /* what lies before the sectors is never used beyond that */
    memset(card + TA_DATA_LBA * TA_BLOCK, 0, SECTORS * TA_SECTOR_SIZE);
    if (!ta_mount(&archive, &device, io, 0x1234u)) {
        return 0;
    }
    while (left) {
        uint8_t action = next();
        switch (action % 7) {
        case 0:
        case 1:
            ta_write(&archive, 1 + next() % 3, action & 1, payload, 1 + next() * 16u % TA_SECTOR_PAYLOAD);
            break;
        case 2: ta_checkpoint(&archive); break;
        case 3: ta_mark_sent(&archive, archive.sent_seq + next() - 8u); break;
        case 4:
            for (uint32_t seq = archive.sent_seq, i = 0; i < SECTORS && seq + i < archive.next_seq; i++) {
                ta_read(&archive, seq + i);
            }
            break;
        case 5: flip_bits(); break;
        default:
            if (!ta_mount(&archive, &device, io, 0x5678u)) {
                return 0;
            }
        }
        if (ta_unsent(&archive) > archive.sectors) {
            abort();
        }
    }
    return 0;
}
