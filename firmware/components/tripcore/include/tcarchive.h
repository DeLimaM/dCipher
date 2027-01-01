/*
 * Whole-bus archive on the WiCAN Pro's microSD, in plain C (also built on the host).
 *
 * The card is a ring of 4 KB sectors written one after another, without a file system: a power cut can only damage
 * the sector being written. Each sector carries the archive identifier (drawn at formatting), an increasing number
 * and the capture number: sectors from an old format or a previous lap are never taken for new ones.
 *
 * Scanning 32 GB at boot would take an hour: two copies of a checkpoint (blocks 0 and 1) say where things stood, and
 * mounting only rereads the sectors written since. The NAS receives the sectors in order; only the number of the first
 * sector not confirmed yet counts (`sent_seq`). It is written to the checkpoint only now and then: after a power cut,
 * a few sectors already received are sent again, and the NAS recognises them.
 *
 * Without a microSD, the same ring lives in the internal flash (ta_flash_dev).
 *
 * Content of a capture: the trip format (tripcore.h, src/dcipher/infrastructure/tripformat.py), unfiltered. NAS side:
 * src/dcipher/infrastructure/archive.py. Both must change together.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define TA_BLOCK 512u
#define TA_SECTOR_SIZE 4096u
#define TA_SECTOR_BLOCKS (TA_SECTOR_SIZE / TA_BLOCK)
#define TA_SECTOR_HEADER 32u
#define TA_SECTOR_PAYLOAD (TA_SECTOR_SIZE - TA_SECTOR_HEADER)
/* Data from 1 MiB: aligned on the cards' erase units, away from the checkpoints. */
#define TA_DATA_LBA 2048u
#define TA_CHECKPOINT_EVERY 256u /* 1 MB, ~80 s of whole bus: mounting rereads at most that many sectors */
#define TA_FLAG_FIRST 0x01u      /* first sector of a capture (or of a capture chunk after a loss) */

typedef struct {
    void *ctx;
    uint64_t blocks; /* 512-byte blocks */
    bool (*read)(void *ctx, uint32_t lba, void *buf, uint32_t count);
    bool (*write)(void *ctx, uint32_t lba, const void *buf, uint32_t count);
} ta_dev_t;

typedef struct {
    ta_dev_t dev;
    uint8_t *io; /* TA_SECTOR_SIZE bytes, usable by the card's DMA: every read and write goes through it */
    uint32_t card_id;
    uint32_t sectors;
    uint32_t head;       /* next sector to write */
    uint32_t next_seq;   /* number of the next sector */
    uint32_t sent_seq;   /* every sector with a lower number is on the NAS (or lost) */
    uint32_t sent_saved; /* sent_seq of the last checkpoint written */
    uint32_t generation; /* checkpoint: the most recent copy wins */
    uint32_t since_checkpoint;
    uint32_t overwritten;  /* sectors overwritten before being sent, since formatting */
    uint32_t write_errors; /* since mounting */
    uint32_t skipped;      /* unreadable sectors skipped when sending, since mounting */
    uint32_t rolled;       /* sectors found after the checkpoint, at mount */
    bool formatted;        /* mounting created a new archive */
} ta_t;

/* Checkpoint read back (or new archive created, with identifier `new_card_id`), then sectors written since found
 * again. False if the card is too small or unreadable. */
bool ta_mount(ta_t *a, const ta_dev_t *dev, uint8_t *io, uint32_t new_card_id);
/* One more sector, numbered next_seq. False if the write failed: the number is consumed anyway, and the next
 * checkpoint skips over it. */
bool ta_write(ta_t *a, uint32_t session, uint8_t flags, const void *payload, uint32_t len);
bool ta_checkpoint(ta_t *a);
/* Sectors written and not yet confirmed by the NAS. */
uint32_t ta_unsent(const ta_t *a);
/* Sector `seq` read into a->io, header included, checked (identifier, number, CRC). False if it is no longer or not yet
 * on the card, or if it is damaged. */
bool ta_read(ta_t *a, uint32_t seq);
/* The NAS has everything up to `upto` excluded. Checkpoint written only if TA_CHECKPOINT_EVERY sectors have been
 * confirmed since the last one. A value outside what is written is clamped. */
bool ta_mark_sent(ta_t *a, uint32_t upto);
/* Sector unreadable when sending: counted, then skipped (the NAS sees a gap in the numbers). */
bool ta_skip(ta_t *a, uint32_t seq);

/*
 * Destructive capacity check, for a new card: blocks stamped with their address are written at positions that would
 * overlap on a fake card (it writes modulo its real size, usually a power of two), at regular intervals and at the
 * last block, then all read back. Returns the number of blocks read back wrong (0: card as advertised), -1 if a write
 * fails. The checkpoints are erased: the next mount creates a new archive.
 */
#define TA_PROBE_MAX 128u
int32_t ta_probe(const ta_dev_t *dev, uint8_t *io, uint32_t nonce, uint32_t *positions);

/* ------------------------------------------------------------------------------------------ internal flash ---- */

typedef struct {
    void *ctx;
    uint32_t size; /* bytes */
    bool (*read)(void *ctx, uint32_t offset, void *buf, size_t len);
    bool (*write)(void *ctx, uint32_t offset, const void *buf, size_t len); /* NOR: only turns 1 → 0 */
    bool (*erase)(void *ctx, uint32_t offset);                              /* TA_SECTOR_SIZE bytes, set back to 1 */
} ta_flash_t;

/*
 * Block device on top of a NOR flash: each checkpoint copy has its own flash sector (the first two), the archive
 * sectors follow. A write first erases the flash sector it fills: only those of ta_checkpoint (one block, 0 or 1) and
 * of ta_write (a whole aligned sector) are accepted. `flash` must stay valid as long as `dev`.
 */
void ta_flash_dev(ta_dev_t *dev, ta_flash_t *flash);

/* ------------------------------------------------------------------------------------------- streaming writes ---- */

/*
 * Recorder side: records fill sector buffers taken from a pool (in memory) and handed back full to the task that
 * writes to the card. The recorder never waits for the card: without a free buffer, the record is lost and the capture
 * marked broken. A record is never cut by a loss: each chunk stays readable to the end.
 */
typedef struct {
    void *ctx;
    uint8_t *(*take)(void *ctx); /* free buffer of TA_SECTOR_PAYLOAD bytes, NULL if none */
    void (*submit)(void *ctx, uint8_t *buf, uint32_t len, uint32_t session, uint8_t flags);
    void (*release)(void *ctx, uint8_t *buf); /* buffer taken and handed back empty */
    uint8_t *buf;
    uint32_t used;
    uint32_t session; /* 0: no open capture */
    uint8_t flags;    /* for the next sector handed back */
    bool broken;
    uint32_t dropped; /* records lost since the start of the current chunk */
} ta_stream_t;

void ta_stream_begin(ta_stream_t *s, uint32_t session);
/* False if the record is lost (no capture, or no free buffer left). */
bool ta_stream_append(ta_stream_t *s, const void *data, size_t len);
void ta_stream_end(ta_stream_t *s);
