/*
 * Whole-bus archive (format: tcarchive.h), the recorder's only storage: the WiCAN Pro's microSD or, failing that (no
 * reader, no card, failed card), the "trips" partition of the internal flash, 14.6 MB.
 *
 * Three sides, each in its own task:
 * - the recorder fills buffers taken from the pool (ta_stream_t), without ever waiting for the storage;
 * - the "archive" task mounts the storage then writes the buffers handed back;
 * - the network task reads the sectors not sent yet and marks those the NAS has confirmed.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "tcarchive.h"

/* One upload: 512 KiB, about 170 KB once compressed. Each upload costs a connection and a reply on top of its body,
 * several round trips of the link: few large ones go faster than many small ones. The HTTP timeout (auto_net.c) only
 * counts time without progress, so a slow link still gets the whole body through. The NAS takes 256 at most. */
#define ARCHIVE_CHUNK_SECTORS 128u

/* Standalone recorder: buffer pool and writer task. The storage is mounted by that task. */
void archive_start(void);
/* Stream callbacks wired to the pool. False if the pool could not be created or if nothing can store. */
bool archive_stream_init(ta_stream_t *s);
/* False when no buffer can be used any more: neither microSD nor internal flash. */
bool archive_accepting(void);
/* Changes on each storage switch (failed microSD, internal flash taken instead): the open capture must restart from a
 * new chunk, the next storage does not have its start. */
uint32_t archive_epoch(void);
/* Pending buffers written, checkpoint set, writer task stopped (before sleep). */
void archive_park(uint32_t timeout_ms);

uint32_t archive_unsent(void);
/*
 * Up to `max` raw sectors (TA_SECTOR_SIZE each, headers included) from the first unconfirmed one, copied into `out`;
 * *card_id receives the archive read, *first the number of the first one. An unreadable sector at the head is skipped.
 * Returns the number of sectors.
 */
uint32_t archive_read_chunk(uint8_t *out, uint32_t max, uint32_t *card_id, uint32_t *first);
/* No effect (false) if the storage changed since the read: `card_id` is no longer the mounted one. */
bool archive_mark_sent(uint32_t card_id, uint32_t upto);
/* "archive" field of the status sent to the NAS, with a leading comma. */
size_t archive_status_json(char *out, size_t size);

/* USB service (bridge): storage mounted on demand. XI: version, poll list, archive. */
size_t archive_info(char *out, size_t size, const char *firmware, const char *plan_version);
/* XD: the microSD only, then a status line. */
size_t archive_report(char *out, size_t size);
/* XT erase: microSD capacity check (ta_probe), destructive, then a new archive. One line. */
size_t archive_probe(char *out, size_t size);
