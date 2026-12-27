#include "keydisk.h"

#include <string.h>

#define FAT_START (KEYDISK_PART_START + KEYDISK_RESERVED)
#define ENTRIES_PER_FAT_SECTOR (KEYDISK_SECTOR / 4)
#define EOC 0x0FFFFFFFu
#define ROOT_CLUSTER 2u
#define FSINFO_SECTOR 1u
#define BACKUP_BOOT_SECTOR 6u
#define VOLUME_ID 0xDC1F3E28u
#define DISK_SIGNATURE 0xDC1F3E28u
/* 2026-01-01 00:00:00 in FAT date and time fields. */
#define FAT_DATE (((2026 - 1980) << 9) | (1 << 5) | 1)
#define FAT_TIME 0

static const char exe_long[] = "ULC2_recovery.exe";
static const char exe_short[11] = {'U', 'L', 'C', '2', '_', 'R', '~', '1', 'E', 'X', 'E'};
static const char values_short[11] = {'V', 'A', 'L', 'U', 'E', 'S', ' ', ' ', 'T', 'X', 'T'};
static const char report_short[11] = {'R', 'E', 'P', 'O', 'R', 'T', ' ', ' ', 'T', 'X', 'T'};
static const char label[11] = {'D', 'C', 'I', 'P', 'H', 'E', 'R', ' ', ' ', ' ', ' '};

static void put16(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put32(uint8_t *p, uint32_t v)
{
    put16(p, v);
    put16(p + 2, v >> 16);
}

static uint32_t get16(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8;
}

static uint32_t get32(const uint8_t *p)
{
    return get16(p) | get16(p + 2) << 16;
}

static uint32_t data_clusters(uint32_t fat_sectors)
{
    return KEYDISK_PART_SECTORS - KEYDISK_RESERVED - 2 * fat_sectors;
}

static uint32_t cluster_lba(const keydisk *disk, uint32_t cluster)
{
    return disk->data_start + cluster - ROOT_CLUSTER;
}

int keydisk_init(keydisk *disk, const uint8_t *exe, uint32_t exe_size, keydisk_record_fn record, void *context,
                 uint8_t *overlay, uint32_t *overlay_lba, uint32_t slots)
{
    memset(disk, 0, sizeof *disk);
    disk->exe = exe;
    disk->exe_size = exe_size;
    disk->record = record;
    disk->context = context;
    disk->overlay = overlay;
    disk->overlay_lba = overlay_lba;
    disk->slots = slots;
    /* Smallest FAT that maps every data cluster plus the two reserved entries. */
    uint32_t fat = 1;
    while (data_clusters(fat) + 2 > fat * ENTRIES_PER_FAT_SECTOR)
        fat++;
    disk->fat_sectors = fat;
    disk->data_start = FAT_START + 2 * fat;
    disk->exe_cluster = ROOT_CLUSTER + 1;
    disk->exe_clusters = (exe_size + KEYDISK_SECTOR - 1) / KEYDISK_SECTOR;
    disk->values_cluster = disk->exe_cluster + disk->exe_clusters;
    disk->report_cluster = disk->values_cluster + 2;
    if (exe_size == 0 || exe_size > KEYDISK_EXE_MAX ||
        disk->report_cluster + KEYDISK_REPORT_SECTORS > data_clusters(fat) + ROOT_CLUSTER)
        return KEYDISK_TOO_BIG;
    return KEYDISK_OK;
}

void keydisk_set_report(keydisk *disk, keydisk_report_fn report, void *context)
{
    disk->report = report;
    disk->report_context = context;
    disk->has_report = 0;
}

uint32_t keydisk_record_lba(const keydisk *disk)
{
    return cluster_lba(disk, disk->values_cluster);
}

uint32_t keydisk_report_lba(const keydisk *disk)
{
    return cluster_lba(disk, disk->report_cluster);
}

static void mbr(uint8_t *s)
{
    put32(s + 440, DISK_SIGNATURE);
    uint8_t *entry = s + 446;
    /* CHS fields at their LBA-only values: the unit's driver, like any LBA driver, reads the LBA fields. */
    entry[1] = 0xFE, entry[2] = 0xFF, entry[3] = 0xFF;
    entry[4] = 0x0C; /* FAT32, LBA */
    entry[5] = 0xFE, entry[6] = 0xFF, entry[7] = 0xFF;
    put32(entry + 8, KEYDISK_PART_START);
    put32(entry + 12, KEYDISK_PART_SECTORS);
    s[510] = 0x55, s[511] = 0xAA;
}

static void boot_sector(const keydisk *disk, uint8_t *s)
{
    s[0] = 0xEB, s[1] = 0x58, s[2] = 0x90;
    memcpy(s + 3, "MSWIN4.1", 8);
    put16(s + 11, KEYDISK_SECTOR);
    s[13] = 1; /* sectors per cluster */
    put16(s + 14, KEYDISK_RESERVED);
    s[16] = 2;    /* FATs */
    s[21] = 0xF8; /* fixed disk */
    put16(s + 24, 32);
    put16(s + 26, 64);
    put32(s + 28, KEYDISK_PART_START);
    put32(s + 32, KEYDISK_PART_SECTORS);
    put32(s + 36, disk->fat_sectors);
    put32(s + 44, ROOT_CLUSTER);
    put16(s + 48, FSINFO_SECTOR);
    put16(s + 50, BACKUP_BOOT_SECTOR);
    s[64] = 0x80;
    s[66] = 0x29;
    put32(s + 67, VOLUME_ID);
    memcpy(s + 71, label, 11);
    memcpy(s + 82, "FAT32   ", 8);
    s[510] = 0x55, s[511] = 0xAA;
}

static void fsinfo(const keydisk *disk, uint8_t *s)
{
    uint32_t used = 1 + disk->exe_clusters + 2 + KEYDISK_REPORT_SECTORS;
    put32(s, 0x41615252);
    put32(s + 484, 0x61417272);
    put32(s + 488, data_clusters(disk->fat_sectors) - used);
    put32(s + 492, disk->report_cluster + KEYDISK_REPORT_SECTORS);
    put32(s + 508, 0xAA550000);
}

static uint32_t fat_entry(const keydisk *disk, uint32_t cluster)
{
    if (cluster == 0)
        return 0x0FFFFFF8;
    if (cluster == 1 || cluster == ROOT_CLUSTER)
        return EOC;
    uint32_t exe_end = disk->exe_cluster + disk->exe_clusters;
    if (cluster >= disk->exe_cluster && cluster < exe_end)
        return cluster + 1 == exe_end ? EOC : cluster + 1;
    if (cluster == disk->values_cluster)
        return cluster + 1;
    if (cluster == disk->values_cluster + 1)
        return EOC;
    uint32_t report_end = disk->report_cluster + KEYDISK_REPORT_SECTORS;
    if (cluster >= disk->report_cluster && cluster < report_end)
        return cluster + 1 == report_end ? EOC : cluster + 1;
    return 0;
}

static void fat_sector(const keydisk *disk, uint32_t index, uint8_t *s)
{
    uint32_t first = index * ENTRIES_PER_FAT_SECTOR;
    for (uint32_t i = 0; i < ENTRIES_PER_FAT_SECTOR; i++)
        put32(s + 4 * i, fat_entry(disk, first + i));
}

static uint8_t short_checksum(const char name[11])
{
    uint8_t sum = 0;
    for (int i = 0; i < 11; i++)
        sum = (uint8_t)(((sum & 1) << 7) + (sum >> 1) + (uint8_t)name[i]);
    return sum;
}

static void short_entry(uint8_t *e, const char name[11], uint8_t attributes, uint8_t case_flags, uint32_t cluster,
                        uint32_t size)
{
    memcpy(e, name, 11);
    e[11] = attributes;
    e[12] = case_flags;
    put16(e + 14, FAT_TIME);
    put16(e + 16, FAT_DATE);
    put16(e + 18, FAT_DATE);
    put16(e + 20, cluster >> 16);
    put16(e + 22, FAT_TIME);
    put16(e + 24, FAT_DATE);
    put16(e + 26, cluster & 0xFFFF);
    put32(e + 28, size);
}

/* The 13 UCS-2 character positions of a long name entry. */
static const uint8_t lfn_offsets[13] = {1, 3, 5, 7, 9, 14, 16, 18, 20, 22, 24, 28, 30};

static void long_entry(uint8_t *e, const char *name, unsigned part, int last, uint8_t checksum)
{
    unsigned length = (unsigned)strlen(name);
    e[0] = (uint8_t)((part + 1) | (last ? 0x40 : 0));
    e[11] = 0x0F;
    e[13] = checksum;
    for (unsigned i = 0; i < 13; i++) {
        unsigned at = part * 13 + i;
        uint32_t c = at < length ? (uint8_t)name[at] : at == length ? 0 : 0xFFFF;
        put16(e + lfn_offsets[i], c);
    }
}

static void root_folder(const keydisk *disk, uint8_t *s)
{
    uint8_t checksum = short_checksum(exe_short);
    short_entry(s, label, 0x08, 0, 0, 0);
    long_entry(s + 32, exe_long, 1, 1, checksum);
    long_entry(s + 64, exe_long, 0, 0, checksum);
    short_entry(s + 96, exe_short, 0x20, 0, disk->exe_cluster, disk->exe_size);
    /* 0x18: base name and extension shown in lower case (values.txt) without a long name entry. */
    short_entry(s + 128, values_short, 0x20, 0x18, disk->values_cluster, KEYDISK_RECORD);
    short_entry(s + 160, report_short, 0x20, 0x18, disk->report_cluster, KEYDISK_REPORT);
}

static void base_sector(keydisk *disk, uint32_t lba, uint8_t *s)
{
    memset(s, 0, KEYDISK_SECTOR);
    if (lba == 0) {
        mbr(s);
        return;
    }
    if (lba < KEYDISK_PART_START)
        return;
    uint32_t in_part = lba - KEYDISK_PART_START;
    if (in_part == 0 || in_part == BACKUP_BOOT_SECTOR) {
        boot_sector(disk, s);
        return;
    }
    if (in_part == FSINFO_SECTOR || in_part == BACKUP_BOOT_SECTOR + FSINFO_SECTOR) {
        fsinfo(disk, s);
        return;
    }
    if (lba < FAT_START)
        return;
    if (lba < disk->data_start) {
        fat_sector(disk, (lba - FAT_START) % disk->fat_sectors, s);
        return;
    }
    uint32_t cluster = lba - disk->data_start + ROOT_CLUSTER;
    if (cluster == ROOT_CLUSTER) {
        root_folder(disk, s);
    } else if (cluster >= disk->exe_cluster && cluster < disk->values_cluster) {
        uint32_t offset = (cluster - disk->exe_cluster) * KEYDISK_SECTOR;
        uint32_t left = disk->exe_size - offset;
        memcpy(s, disk->exe + offset, left < KEYDISK_SECTOR ? left : KEYDISK_SECTOR);
    } else if (cluster == disk->values_cluster || cluster == disk->values_cluster + 1) {
        int second = cluster != disk->values_cluster;
        if (!second || !disk->has_frozen) {
            disk->record(disk->context, disk->frozen);
            disk->has_frozen = 1;
            disk->record_reads++;
        }
        memcpy(s, disk->frozen + (second ? KEYDISK_SECTOR : 0), KEYDISK_SECTOR);
    } else if (cluster >= disk->report_cluster && cluster < disk->report_cluster + KEYDISK_REPORT_SECTORS) {
        uint32_t index = cluster - disk->report_cluster;
        if (index == 0 || !disk->has_report) {
            if (disk->report)
                disk->report(disk->report_context, disk->report_frozen);
            else
                memset(disk->report_frozen, ' ', KEYDISK_REPORT);
            disk->has_report = 1;
        }
        memcpy(s, disk->report_frozen + index * KEYDISK_SECTOR, KEYDISK_SECTOR);
    }
}

/* Sectors made by the producers: the record and the report. */
static int is_record(const keydisk *disk, uint32_t lba)
{
    uint32_t first = keydisk_record_lba(disk), report = keydisk_report_lba(disk);
    return lba == first || lba == first + 1 || (lba >= report && lba < report + KEYDISK_REPORT_SECTORS);
}

static int find_slot(const keydisk *disk, uint32_t lba)
{
    for (uint32_t i = 0; i < disk->used; i++)
        if (disk->overlay_lba[i] == lba)
            return (int)i;
    return -1;
}

int keydisk_read(keydisk *disk, uint32_t lba, uint8_t *buffer)
{
    if (lba >= KEYDISK_SECTORS)
        return KEYDISK_RANGE;
    disk->reads++;
    int slot = is_record(disk, lba) ? -1 : find_slot(disk, lba);
    if (slot >= 0)
        memcpy(buffer, disk->overlay + (uint32_t)slot * KEYDISK_SECTOR, KEYDISK_SECTOR);
    else
        base_sector(disk, lba, buffer);
    return KEYDISK_OK;
}

int keydisk_write(keydisk *disk, uint32_t lba, const uint8_t *buffer)
{
    if (lba >= KEYDISK_SECTORS)
        return KEYDISK_RANGE;
    disk->writes++;
    if (is_record(disk, lba)) {
        disk->dropped_writes++;
        return KEYDISK_OK;
    }
    int slot = find_slot(disk, lba);
    if (slot < 0) {
        if (disk->used == disk->slots) {
            disk->failed_writes++;
            return KEYDISK_FULL;
        }
        slot = (int)disk->used++;
        disk->overlay_lba[slot] = lba;
    }
    memcpy(disk->overlay + (uint32_t)slot * KEYDISK_SECTOR, buffer, KEYDISK_SECTOR);
    return KEYDISK_OK;
}

/* Next cluster of a chain, from the first FAT as the host left it; 0 at the end or on a bad entry. */
static uint32_t next_cluster(keydisk *disk, uint32_t cluster)
{
    uint8_t s[KEYDISK_SECTOR];
    keydisk_read(disk, FAT_START + cluster / ENTRIES_PER_FAT_SECTOR, s);
    uint32_t next = get32(s + 4 * (cluster % ENTRIES_PER_FAT_SECTOR)) & 0x0FFFFFFF;
    return next >= ROOT_CLUSTER && next < data_clusters(disk->fat_sectors) + ROOT_CLUSTER ? next : 0;
}

static int lower(int c)
{
    return c >= 'A' && c <= 'Z' ? c + 32 : c;
}

static int same_name(const char *a, const char *b)
{
    while (*a && lower((unsigned char)*a) == lower((unsigned char)*b))
        a++, b++;
    return *a == 0 && *b == 0;
}

/* "BASE.EXT" of a short entry, without the padding spaces. */
static void short_name(const uint8_t *e, char out[13])
{
    unsigned n = 0;
    for (unsigned i = 0; i < 8 && e[i] != ' '; i++)
        out[n++] = (char)e[i];
    if (e[8] != ' ') {
        out[n++] = '.';
        for (unsigned i = 8; i < 11 && e[i] != ' '; i++)
            out[n++] = (char)e[i];
    }
    out[n] = 0;
}

#define LONG_PARTS 20

static int read_chain(keydisk *disk, uint32_t cluster, uint32_t size, uint8_t *out, uint32_t max)
{
    uint8_t s[KEYDISK_SECTOR];
    uint32_t want = size < max ? size : max;
    uint32_t done = 0;
    uint32_t limit = data_clusters(disk->fat_sectors);
    while (done < want && cluster && limit--) {
        keydisk_read(disk, cluster_lba(disk, cluster), s);
        uint32_t n = want - done < KEYDISK_SECTOR ? want - done : KEYDISK_SECTOR;
        memcpy(out + done, s, n);
        done += n;
        cluster = next_cluster(disk, cluster);
    }
    return KEYDISK_OK;
}

/* First cluster and size of a file of the root folder, by its long name or its short name. */
static int find_file(keydisk *disk, const char *name, uint32_t *first, uint32_t *size)
{
    uint8_t s[KEYDISK_SECTOR];
    char long_name[LONG_PARTS * 13 + 1];
    int long_parts = 0;
    uint8_t long_checksum = 0;
    uint32_t cluster = ROOT_CLUSTER;
    uint32_t limit = data_clusters(disk->fat_sectors);
    while (cluster && limit--) {
        keydisk_read(disk, cluster_lba(disk, cluster), s);
        for (unsigned at = 0; at < KEYDISK_SECTOR; at += 32) {
            const uint8_t *e = s + at;
            if (e[0] == 0)
                return KEYDISK_NOT_FOUND;
            if (e[0] == 0xE5) {
                long_parts = 0;
                continue;
            }
            if (e[11] == 0x0F) {
                unsigned part = e[0] & 0x1F;
                if (e[0] & 0x40) {
                    long_parts = part >= 1 && part <= LONG_PARTS ? (int)part : 0;
                    long_checksum = e[13];
                    long_name[long_parts * 13] = 0;
                }
                if (long_parts && part >= 1 && part <= (unsigned)long_parts && e[13] == long_checksum)
                    for (unsigned i = 0; i < 13; i++) {
                        uint32_t c = get16(e + lfn_offsets[i]);
                        char *to = long_name + (part - 1) * 13 + i;
                        if (c == 0) {
                            *to = 0;
                            break;
                        }
                        *to = c < 0x80 ? (char)c : '?';
                    }
                else
                    long_parts = 0;
                continue;
            }
            int has_long = long_parts && short_checksum((const char *)e) == long_checksum;
            long_parts = 0;
            if (e[11] & 0x18) /* volume label or folder */
                continue;
            char short_text[13];
            short_name(e, short_text);
            if (!same_name(name, short_text) && !(has_long && same_name(name, long_name)))
                continue;
            *size = get32(e + 28);
            *first = get16(e + 20) << 16 | get16(e + 26);
            return KEYDISK_OK;
        }
        cluster = next_cluster(disk, cluster);
    }
    return KEYDISK_NOT_FOUND;
}

int keydisk_file(keydisk *disk, const char *name, uint8_t *out, uint32_t max, uint32_t *size)
{
    uint32_t first;
    int outcome = find_file(disk, name, &first, size);
    return outcome == KEYDISK_OK ? read_chain(disk, first, *size, out, max) : outcome;
}

uint32_t keydisk_follow(keydisk *disk, const char *name, keydisk_tail *tail, uint8_t *out, uint32_t max)
{
    uint32_t first, size;
    if (find_file(disk, name, &first, &size) != KEYDISK_OK || !first)
        return 0;
    if (first != tail->first || size < tail->offset)
        *tail = (keydisk_tail){.first = first, .cluster = first};
    if (size == tail->offset)
        return 0;
    uint32_t at = tail->offset % KEYDISK_SECTOR;
    if (tail->offset && !at) { /* the cluster held is read to its end */
        uint32_t next = next_cluster(disk, tail->cluster);
        if (!next)
            return 0; /* the host has not linked it yet */
        tail->cluster = next;
    }
    uint32_t n = size - tail->offset;
    if (n > KEYDISK_SECTOR - at)
        n = KEYDISK_SECTOR - at;
    if (n > max)
        n = max;
    uint8_t s[KEYDISK_SECTOR];
    keydisk_read(disk, cluster_lba(disk, tail->cluster), s);
    memcpy(out, s + at, n);
    tail->offset += n;
    return n;
}
