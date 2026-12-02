/*
 * Key disk: the USB key that the Waveshare board shows to the MediaNav, built sector by sector on each read.
 *
 * The disk has the layout of `make key` (an MBR, one FAT32 volume of 33 MiB from sector 2048, one sector per
 * cluster) and two files in its root folder: ULC2_recovery.exe, the program the unit's launcher starts, and
 * values.txt, one record of the values file (../../src/values.h) taken from the producer when its first sector is
 * read, then report.txt, KEYDISK_REPORT bytes of text from a second producer (the board's probe), taken when its
 * first sector is read. The FAT and the folder never move, so the unit's FAT driver can keep them cached while the
 * record changes.
 *
 * Sectors the host writes are kept in an overlay (memory given by the caller) and read back from it, so the file
 * system stays consistent for the unit's driver while it runs: its log, any file it creates. Writes to the record's
 * and the report's sectors are dropped. When the overlay is full, a write to a sector it does not hold fails.
 *
 * No allocation, no I/O: the same source builds for the board (ESP-IDF) and for the laptop (tests, NBD server).
 */
#ifndef KEYDISK_H
#define KEYDISK_H

#include <stdint.h>

#define KEYDISK_SECTOR 512
#define KEYDISK_RECORD 1024
#define KEYDISK_PART_START 2048u
#define KEYDISK_PART_SECTORS 67584u
#define KEYDISK_SECTORS (KEYDISK_PART_START + KEYDISK_PART_SECTORS)
#define KEYDISK_RESERVED 32u
#define KEYDISK_REPORT_SECTORS 16u
#define KEYDISK_REPORT (KEYDISK_REPORT_SECTORS * KEYDISK_SECTOR)
/* Largest program the volume takes: the clusters left once the folder and the record have theirs. */
#define KEYDISK_EXE_MAX (16u * 1024 * 1024)

/* Fills `record` (KEYDISK_RECORD bytes) with the producer's current record. */
typedef void (*keydisk_record_fn)(void *context, uint8_t *record);
/* Fills `report` (KEYDISK_REPORT bytes) with the report's current text. */
typedef void (*keydisk_report_fn)(void *context, uint8_t *report);

typedef struct {
    const uint8_t *exe;
    uint32_t exe_size;
    keydisk_record_fn record;
    void *context;
    /* Overlay: `slots` sectors of data, and the LBA held by each (the first `used` are taken). */
    uint8_t *overlay;
    uint32_t *overlay_lba;
    uint32_t slots;
    uint32_t used;
    /* Layout, set by keydisk_init. */
    uint32_t fat_sectors;
    uint32_t data_start;
    uint32_t exe_cluster;
    uint32_t exe_clusters;
    uint32_t values_cluster;
    uint32_t report_cluster;
    /* The report's producer (none: spaces), and the report served, frozen like the record. */
    keydisk_report_fn report;
    void *report_context;
    uint8_t report_frozen[KEYDISK_REPORT];
    int has_report;
    /* The record served: frozen when its first sector is read, so that a read cut in pieces stays whole. */
    uint8_t frozen[KEYDISK_RECORD];
    int has_frozen;
    /* Counters, for the board's log and the tests. */
    uint32_t reads, writes, record_reads, dropped_writes, failed_writes;
} keydisk;

enum { KEYDISK_OK = 0, KEYDISK_RANGE = -1, KEYDISK_FULL = -2, KEYDISK_TOO_BIG = -3, KEYDISK_NOT_FOUND = -4 };

/* Sets the layout for this program; KEYDISK_TOO_BIG when it does not fit. The overlay starts empty, no report. */
int keydisk_init(keydisk *disk, const uint8_t *exe, uint32_t exe_size, keydisk_record_fn record, void *context,
                 uint8_t *overlay, uint32_t *overlay_lba, uint32_t slots);

/* The report's producer, after keydisk_init. */
void keydisk_set_report(keydisk *disk, keydisk_report_fn report, void *context);

/* One sector, `buffer` of KEYDISK_SECTOR bytes; KEYDISK_RANGE past the end of the disk. */
int keydisk_read(keydisk *disk, uint32_t lba, uint8_t *buffer);
int keydisk_write(keydisk *disk, uint32_t lba, const uint8_t *buffer);

/* First LBA of the record and of the report, for the tests and the board's log. */
uint32_t keydisk_record_lba(const keydisk *disk);
uint32_t keydisk_report_lba(const keydisk *disk);

/*
 * Contents of a file of the root folder as the host left it (overlay first), by its long name or its short name,
 * compared without case (ASCII). Copies at most `max` bytes into `out` and sets `size` to the file's size.
 * KEYDISK_NOT_FOUND when no entry has that name.
 */
int keydisk_file(keydisk *disk, const char *name, uint8_t *out, uint32_t max, uint32_t *size);

#endif
