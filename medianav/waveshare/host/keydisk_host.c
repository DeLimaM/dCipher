/*
 * The key disk on the laptop, from the same core as the board (../core):
 *
 *   keydisk_host image EXE OUT [STEP]        the whole disk into a file, record of the demo at STEP
 *   keydisk_host records FROM COUNT          COUNT demo records from step FROM (seq = step + 1) on stdout
 *   keydisk_host script EXE SLOTS            commands on stdin (below), answers on stdout
 *   keydisk_host serve EXE SOCKET [options]  NBD server on a Unix socket, for QEMU's usb-storage
 *       --rate N          demo steps a second, from the first connection (default 10)
 *       --slots N         overlay sectors (default 4096)
 *       --read-only       export flagged read only: the key is write protected
 *       --file NAME=PATH  after each write, the root file NAME as the host left it, copied to PATH
 *                         (report.txt: the probe's report, the dashboard's log read again before)
 *
 * Script commands, one per line: `r LBA` (sector in hex), `w LBA BYTE` (sector filled with BYTE, then the outcome),
 * `W LBA HEX` (sector of 512 bytes given in hex, then the outcome), `f NAME` (size, then the contents in hex),
 * `s STEP` (demo step of the next records, then ok), `e SEQ COUNT LENGTH` (outcome of record_encode for COUNT
 * values of LENGTH characters), `c` (counters). The probe (../core/probe.c), whose report is report.txt:
 * `pr MS SEQ` (a read of the record), `pu EVENT MS` (a USB event), `ps START END` (a save), `pl` (the dashboard's
 * log taken from the overlay), `pn` (the session stored, a new one started, as at power on), `pv N` (the session's
 * format version set to N, as from another firmware), `pm` (1 when P3 is met), `pk CHANNEL LOCKED PACKETS PROBES
 * FRAMES LOST_PACKETS LOST_FRAMES LOST_SAVING RESTARTS STALE BAD QUEUE_FULL GAP_MAX LAST SEARCHES SWEEPS
 * CHANNEL_ERRORS` (the
 * link's counters, key MAC 02:00:00:00:00:01), `pd SOURCE FRAMES RECORDS RESETS FORMULA_ERRORS TEST_FRAMES TEST_US
 * FORMATS FORMATS_BAD NUMBERS NUMBERS_BAD STACK_FREE` (the values' counters); each answers ok but pm.
 *
 * The server speaks the fixed newstyle handshake with NBD_OPT_GO or NBD_OPT_EXPORT_NAME and simple replies only;
 * it serves one connection, then prints its counters and leaves.
 */
#include <arpa/inet.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#include "keydisk.h"
#include "probe.h"
#include "record.h"

#define STORED 8

/* The probe's sessions, as the board keeps them: the current one and the stored ones, most recent first. */
typedef struct {
    probe_stats current;
    probe_stats stored[STORED];
    unsigned count;
} sessions;

static void report(void *context, uint8_t *out)
{
    sessions *s = context;
    probe_report(&s->current, s->stored, s->count, out, KEYDISK_REPORT);
}

static void new_session(sessions *s)
{
    memmove(s->stored + 1, s->stored, (STORED - 1) * sizeof *s->stored);
    s->stored[0] = s->current;
    if (s->count < STORED)
        s->count++;
    probe_start(&s->current, s->current.session + 1);
}

typedef struct {
    uint32_t step;
    uint32_t rate;
    int clock; /* steps follow the clock from `start` */
    struct timespec start;
    probe_stats *probe; /* given each read, with the clock */
} producer;

static void demo_record(void *context, uint8_t *out)
{
    producer *p = context;
    if (p->clock) {
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        double seconds = (double)(now.tv_sec - p->start.tv_sec) + (double)(now.tv_nsec - p->start.tv_nsec) / 1e9;
        p->step = (uint32_t)(seconds * p->rate);
        if (p->probe)
            probe_read(p->probe, (uint32_t)(seconds * 1000), p->step + 1);
    }
    record_value values[RECORD_DEMO_VALUES];
    record_demo(p->step, p->rate, values);
    record_encode(p->step + 1, values, RECORD_DEMO_VALUES, out);
}

static uint8_t *read_file(const char *path, uint32_t *size)
{
    FILE *f = fopen(path, "rb");
    if (!f)
        return NULL;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    uint8_t *data = malloc(n > 0 ? (size_t)n : 1);
    if (!data || fread(data, 1, (size_t)n, f) != (size_t)n) {
        fclose(f);
        free(data);
        return NULL;
    }
    fclose(f);
    *size = (uint32_t)n;
    return data;
}

static int open_disk(keydisk *disk, const char *exe_path, uint32_t slots, producer *p)
{
    uint32_t size = 0;
    uint8_t *exe = read_file(exe_path, &size);
    if (!exe) {
        fprintf(stderr, "%s: %s\n", exe_path, strerror(errno));
        return -1;
    }
    uint8_t *overlay = calloc(slots ? slots : 1, KEYDISK_SECTOR);
    uint32_t *lba = calloc(slots ? slots : 1, sizeof *lba);
    if (keydisk_init(disk, exe, size, demo_record, p, overlay, lba, slots) != KEYDISK_OK) {
        fprintf(stderr, "%s: too big for the key\n", exe_path);
        return -1;
    }
    return 0;
}

static void close_disk(keydisk *disk)
{
    free((void *)disk->exe);
    free(disk->overlay);
    free(disk->overlay_lba);
}

static void print_hex(const uint8_t *data, uint32_t size)
{
    for (uint32_t i = 0; i < size; i++)
        printf("%02x", data[i]);
    printf("\n");
}

static void counters(const keydisk *disk, FILE *to)
{
    fprintf(to, "reads %u writes %u record_reads %u dropped_writes %u failed_writes %u overlay %u/%u\n",
            disk->reads, disk->writes, disk->record_reads, disk->dropped_writes, disk->failed_writes, disk->used,
            disk->slots);
}

static int image(int argc, char **argv)
{
    if (argc < 4)
        return 2;
    producer p = {argc > 4 ? (uint32_t)strtoul(argv[4], NULL, 0) : 0, 10, 0, {0, 0}, NULL};
    keydisk disk;
    if (open_disk(&disk, argv[2], 0, &p))
        return 1;
    static sessions probe;
    probe_start(&probe.current, 1);
    keydisk_set_report(&disk, report, &probe);
    FILE *out = fopen(argv[3], "wb");
    if (!out) {
        close_disk(&disk);
        return 1;
    }
    uint8_t s[KEYDISK_SECTOR];
    for (uint32_t lba = 0; lba < KEYDISK_SECTORS; lba++) {
        keydisk_read(&disk, lba, s);
        fwrite(s, 1, sizeof s, out);
    }
    close_disk(&disk);
    return fclose(out) ? 1 : 0;
}

static int records(int argc, char **argv)
{
    if (argc < 4)
        return 2;
    uint32_t from = (uint32_t)strtoul(argv[2], NULL, 0), count = (uint32_t)strtoul(argv[3], NULL, 0);
    uint8_t out[RECORD_SIZE];
    for (uint32_t step = from; step < from + count; step++) {
        record_value values[RECORD_DEMO_VALUES];
        record_demo(step, 10, values);
        if (record_encode(step + 1, values, RECORD_DEMO_VALUES, out))
            return 1;
        fwrite(out, 1, sizeof out, stdout);
    }
    return 0;
}

static int script(int argc, char **argv)
{
    if (argc < 4)
        return 2;
    producer p = {0, 10, 0, {0, 0}, NULL};
    keydisk disk;
    if (open_disk(&disk, argv[2], (uint32_t)strtoul(argv[3], NULL, 0), &p))
        return 1;
    static sessions probe;
    probe_start(&probe.current, 1);
    keydisk_set_report(&disk, report, &probe);
    static uint8_t file[KEYDISK_EXE_MAX];
    char line[2 * KEYDISK_SECTOR + 64], name[200], hex[2 * KEYDISK_SECTOR + 1];
    uint8_t s[KEYDISK_SECTOR];
    unsigned long lba, value, length;
    while (fgets(line, sizeof line, stdin)) {
        if (sscanf(line, "r %lu", &lba) == 1) {
            if (keydisk_read(&disk, (uint32_t)lba, s) == KEYDISK_OK)
                print_hex(s, sizeof s);
            else
                printf("range\n");
        } else if (sscanf(line, "w %lu %lu", &lba, &value) == 2) {
            memset(s, (int)value, sizeof s);
            printf("%d\n", keydisk_write(&disk, (uint32_t)lba, s));
        } else if (sscanf(line, "W %lu %1024s", &lba, hex) == 2 && strlen(hex) == 2 * KEYDISK_SECTOR) {
            for (unsigned i = 0; i < KEYDISK_SECTOR; i++) {
                unsigned byte = 0;
                sscanf(hex + 2 * i, "%2x", &byte);
                s[i] = (uint8_t)byte;
            }
            printf("%d\n", keydisk_write(&disk, (uint32_t)lba, s));
        } else if (sscanf(line, "f %199[^\n]", name) == 1) {
            uint32_t size = 0;
            int outcome = keydisk_file(&disk, name, file, sizeof file, &size);
            if (outcome != KEYDISK_OK) {
                printf("%d\n", outcome);
            } else {
                printf("%u ", size);
                print_hex(file, size < sizeof file ? size : sizeof file);
            }
        } else if (sscanf(line, "s %lu", &value) == 1) {
            p.step = (uint32_t)value;
            printf("ok\n");
        } else if (sscanf(line, "e %lu %lu %lu", &lba, &value, &length) == 3 && value <= 200 &&
                   length <= RECORD_VALUE_CHARS) {
            static record_value values[200];
            for (unsigned i = 0; i < value; i++) {
                values[i].key = "k";
                memset(values[i].value, 'x', length);
                values[i].value[length] = 0;
            }
            uint8_t record[RECORD_SIZE];
            printf("%d\n", record_encode((uint32_t)lba, values, (unsigned)value, record));
        } else if (sscanf(line, "pr %lu %lu", &lba, &value) == 2) {
            probe_read(&probe.current, (uint32_t)lba, (uint32_t)value);
            printf("ok\n");
        } else if (sscanf(line, "pu %lu %lu", &value, &lba) == 2) {
            probe_usb(&probe.current, (int)value, (uint32_t)lba);
            printf("ok\n");
        } else if (sscanf(line, "ps %lu %lu", &lba, &value) == 2) {
            probe_saved(&probe.current, (uint32_t)lba, (uint32_t)value);
            printf("ok\n");
        } else if (strncmp(line, "pl", 2) == 0) {
            uint32_t size = 0;
            if (keydisk_file(&disk, "ULC2_recovery.log", file, sizeof file, &size) != KEYDISK_OK)
                size = 0;
            probe_log(&probe.current, file, size < sizeof file ? size : sizeof file);
            printf("ok\n");
        } else if (strncmp(line, "pn", 2) == 0) {
            new_session(&probe);
            printf("ok\n");
        } else if (sscanf(line, "pv %lu", &value) == 1) {
            probe.current.version = (uint32_t)value;
            printf("ok\n");
        } else if (strncmp(line, "pk", 2) == 0) {
            unsigned long v[17];
            int got = sscanf(line + 2, "%lu %lu %lu %lu %lu %lu %lu %lu %lu %lu %lu %lu %lu %lu %lu %lu %lu", &v[0],
                             &v[1], &v[2], &v[3], &v[4], &v[5], &v[6], &v[7], &v[8], &v[9], &v[10], &v[11], &v[12],
                             &v[13], &v[14], &v[15], &v[16]);
            if (got != 17) {
                printf("bad command\n");
                fflush(stdout);
                continue;
            }
            probe_link l = {.mac = {2, 0, 0, 0, 0, 1}, .channel = (uint8_t)v[0], .locked = (uint8_t)v[1]};
            uint32_t *fields[] = {&l.packets,    &l.probes,         &l.frames,     &l.lost_packets,
                                  &l.lost_frames, &l.lost_frames_saving, &l.restarts, &l.stale,
                                  &l.bad,        &l.queue_full,     &l.gap_max_ms, &l.last_packet_ms,
                                  &l.searches,   &l.sweeps,         &l.channel_errors};
            for (unsigned i = 0; i < 15; i++)
                *fields[i] = (uint32_t)v[i + 2];
            probe_set_link(&probe.current, &l);
            printf("ok\n");
        } else if (strncmp(line, "pd", 2) == 0) {
            probe_values pv;
            uint32_t *fields[] = {&pv.source,      &pv.frames,  &pv.records,     &pv.resets,
                                  &pv.formula_errors, &pv.test_frames, &pv.test_us, &pv.formats,
                                  &pv.formats_bad, &pv.numbers, &pv.numbers_bad, &pv.stack_free};
            unsigned long v[12];
            int got = sscanf(line + 2, "%lu %lu %lu %lu %lu %lu %lu %lu %lu %lu %lu %lu", &v[0], &v[1], &v[2], &v[3],
                             &v[4], &v[5], &v[6], &v[7], &v[8], &v[9], &v[10], &v[11]);
            if (got != 12) {
                printf("bad command\n");
                fflush(stdout);
                continue;
            }
            for (unsigned i = 0; i < 12; i++)
                *fields[i] = (uint32_t)v[i];
            probe_set_values(&probe.current, &pv);
            printf("ok\n");
        } else if (strncmp(line, "pm", 2) == 0) {
            printf("%d\n", probe_met(&probe.current));
        } else if (line[0] == 'c') {
            counters(&disk, stdout);
        } else {
            printf("bad command\n");
        }
        fflush(stdout);
    }
    close_disk(&disk);
    return 0;
}

/* NBD */

#define NBD_MAGIC 0x4e42444d41474943ull
#define NBD_IHAVEOPT 0x49484156454f5054ull
#define NBD_REPLY_MAGIC 0x3e889045565a9ull
#define NBD_REQUEST_MAGIC 0x25609513u
#define NBD_SIMPLE_REPLY_MAGIC 0x67446698u
#define NBD_FLAG_FIXED_NEWSTYLE 1
#define NBD_FLAG_NO_ZEROES 2
#define NBD_OPT_EXPORT_NAME 1
#define NBD_OPT_ABORT 2
#define NBD_OPT_INFO 6
#define NBD_OPT_GO 7
#define NBD_REP_ACK 1
#define NBD_REP_INFO 3
#define NBD_REP_ERR_UNSUP 0x80000001u
#define NBD_INFO_EXPORT 0
#define NBD_FLAG_HAS_FLAGS 1
#define NBD_FLAG_READ_ONLY 2
#define NBD_FLAG_SEND_FLUSH 4
#define NBD_CMD_READ 0
#define NBD_CMD_WRITE 1
#define NBD_CMD_DISC 2
#define NBD_CMD_FLUSH 3
#define NBD_EIO 5
#define NBD_EPERM 1
#define NBD_EINVAL 22
#define NBD_ENOSPC 28

static int io_all(int fd, void *data, size_t size, int writing)
{
    uint8_t *p = data;
    while (size) {
        ssize_t n = writing ? write(fd, p, size) : read(fd, p, size);
        if (n <= 0) {
            if (n < 0 && errno == EINTR)
                continue;
            return -1;
        }
        p += n;
        size -= (size_t)n;
    }
    return 0;
}

static int get_all(int fd, void *data, size_t size)
{
    return io_all(fd, data, size, 0);
}

static int put_all(int fd, const void *data, size_t size)
{
    return io_all(fd, (void *)data, size, 1);
}

static void be16(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v >> 8), p[1] = (uint8_t)v;
}

static void be32(uint8_t *p, uint32_t v)
{
    be16(p, v >> 16), be16(p + 2, v);
}

static void be64(uint8_t *p, uint64_t v)
{
    be32(p, (uint32_t)(v >> 32)), be32(p + 4, (uint32_t)v);
}

static uint32_t rd32(const uint8_t *p)
{
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static uint32_t rd16(const uint8_t *p)
{
    return (uint32_t)p[0] << 8 | p[1];
}

static uint64_t rd64(const uint8_t *p)
{
    return (uint64_t)rd32(p) << 32 | rd32(p + 4);
}

static int option_reply(int fd, uint32_t option, uint32_t type, const uint8_t *data, uint32_t length)
{
    uint8_t head[20];
    be64(head, NBD_REPLY_MAGIC);
    be32(head + 8, option);
    be32(head + 12, type);
    be32(head + 16, length);
    return put_all(fd, head, sizeof head) || (length && put_all(fd, data, length)) ? -1 : 0;
}

/* Handshake up to the transmission phase; 0 once there, -1 when the client leaves or breaks the protocol. */
static int handshake(int fd, uint16_t flags)
{
    uint8_t head[18];
    be64(head, NBD_MAGIC);
    be64(head + 8, NBD_IHAVEOPT);
    be16(head + 16, NBD_FLAG_FIXED_NEWSTYLE | NBD_FLAG_NO_ZEROES);
    uint8_t client[4];
    if (put_all(fd, head, sizeof head) || get_all(fd, client, sizeof client))
        return -1;
    int no_zeroes = (client[3] & NBD_FLAG_NO_ZEROES) != 0;
    for (;;) {
        uint8_t option[16];
        if (get_all(fd, option, sizeof option) || rd64(option) != NBD_IHAVEOPT)
            return -1;
        uint32_t code = rd32(option + 8), length = rd32(option + 12);
        if (length > 4096)
            return -1;
        uint8_t data[4096];
        if (length && get_all(fd, data, length))
            return -1;
        uint8_t info[12];
        be16(info, NBD_INFO_EXPORT);
        be64(info + 2, (uint64_t)KEYDISK_SECTORS * KEYDISK_SECTOR);
        be16(info + 10, flags);
        if (code == NBD_OPT_EXPORT_NAME) {
            uint8_t zeroes[124] = {0};
            return put_all(fd, info + 2, 10) || (!no_zeroes && put_all(fd, zeroes, sizeof zeroes)) ? -1 : 0;
        }
        if (code == NBD_OPT_GO || code == NBD_OPT_INFO) {
            if (option_reply(fd, code, NBD_REP_INFO, info, sizeof info) || option_reply(fd, code, NBD_REP_ACK, 0, 0))
                return -1;
            if (code == NBD_OPT_GO)
                return 0;
            continue;
        }
        if (code == NBD_OPT_ABORT) {
            option_reply(fd, code, NBD_REP_ACK, 0, 0);
            return -1;
        }
        if (option_reply(fd, code, NBD_REP_ERR_UNSUP, 0, 0))
            return -1;
    }
}

typedef struct {
    const char *name;
    const char *path;
} file_copy;

static void copy_files(keydisk *disk, const file_copy *copies, int count)
{
    static uint8_t data[KEYDISK_EXE_MAX];
    for (int i = 0; i < count; i++) {
        uint32_t size = 0;
        if (keydisk_file(disk, copies[i].name, data, sizeof data, &size) != KEYDISK_OK)
            continue;
        char temporary[4096];
        snprintf(temporary, sizeof temporary, "%s.part", copies[i].path);
        FILE *out = fopen(temporary, "wb");
        if (!out)
            continue;
        fwrite(data, 1, size < sizeof data ? size : sizeof data, out);
        if (fclose(out) == 0)
            rename(temporary, copies[i].path);
    }
}

static void read_log(keydisk *disk, probe_stats *probe)
{
    static uint8_t data[KEYDISK_EXE_MAX];
    uint32_t size = 0;
    if (keydisk_file(disk, "ULC2_recovery.log", data, sizeof data, &size) == KEYDISK_OK)
        probe_log(probe, data, size < sizeof data ? size : sizeof data);
}

static int transmission(int fd, keydisk *disk, int read_only, const file_copy *copies, int count, probe_stats *probe)
{
    static uint8_t buffer[32 * 1024 * 1024];
    for (;;) {
        uint8_t request[28];
        if (get_all(fd, request, sizeof request))
            return -1;
        uint32_t magic = rd32(request), type = rd16(request + 6), length = rd32(request + 24);
        uint64_t offset = rd64(request + 16);
        if (magic != NBD_REQUEST_MAGIC)
            return -1;
        if (type == NBD_CMD_DISC)
            return 0;
        uint32_t error = 0;
        int aligned = offset % KEYDISK_SECTOR == 0 && length % KEYDISK_SECTOR == 0 && length <= sizeof buffer &&
                      offset + length <= (uint64_t)KEYDISK_SECTORS * KEYDISK_SECTOR;
        if (type == NBD_CMD_WRITE) {
            if (length > sizeof buffer || get_all(fd, buffer, length))
                return -1;
            if (read_only)
                error = NBD_EPERM;
            else if (!aligned)
                error = NBD_EINVAL;
            for (uint32_t done = 0; !error && done < length; done += KEYDISK_SECTOR) {
                uint32_t lba = (uint32_t)(offset / KEYDISK_SECTOR) + done / KEYDISK_SECTOR;
                if (keydisk_write(disk, lba, buffer + done) != KEYDISK_OK)
                    error = NBD_ENOSPC;
                else
                    printf("write %u\n", lba);
            }
            fflush(stdout);
            if (!error) {
                read_log(disk, probe);
                copy_files(disk, copies, count);
            }
        } else if (type == NBD_CMD_READ) {
            if (!aligned)
                error = NBD_EINVAL;
            for (uint32_t done = 0; !error && done < length; done += KEYDISK_SECTOR)
                keydisk_read(disk, (uint32_t)(offset / KEYDISK_SECTOR) + done / KEYDISK_SECTOR, buffer + done);
        } else if (type != NBD_CMD_FLUSH) {
            error = NBD_EINVAL;
        }
        uint8_t reply[16];
        be32(reply, NBD_SIMPLE_REPLY_MAGIC);
        be32(reply + 4, error);
        memcpy(reply + 8, request + 8, 8);
        if (put_all(fd, reply, sizeof reply) || (type == NBD_CMD_READ && !error && put_all(fd, buffer, length)))
            return -1;
    }
}

static int serve(int argc, char **argv)
{
    if (argc < 4)
        return 2;
    static sessions probe;
    probe_start(&probe.current, 1);
    producer p = {0, 10, 1, {0, 0}, &probe.current};
    uint32_t slots = 4096;
    int read_only = 0, count = 0;
    file_copy copies[8];
    for (int i = 4; i < argc; i++) {
        if (!strcmp(argv[i], "--rate") && i + 1 < argc)
            p.rate = (uint32_t)strtoul(argv[++i], NULL, 0);
        else if (!strcmp(argv[i], "--slots") && i + 1 < argc)
            slots = (uint32_t)strtoul(argv[++i], NULL, 0);
        else if (!strcmp(argv[i], "--read-only"))
            read_only = 1;
        else if (!strcmp(argv[i], "--file") && i + 1 < argc && count < 8 && strchr(argv[i + 1], '=')) {
            char *spec = argv[++i];
            char *equal = strchr(spec, '=');
            *equal = 0;
            copies[count++] = (file_copy){spec, equal + 1};
        } else
            return 2;
    }
    if (!p.rate)
        return 2;
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    if (strlen(argv[3]) >= sizeof address.sun_path) {
        fprintf(stderr, "%s: socket path longer than %zu bytes\n", argv[3], sizeof address.sun_path - 1);
        return 2;
    }
    strcpy(address.sun_path, argv[3]);
    keydisk disk;
    if (open_disk(&disk, argv[2], slots, &p))
        return 1;
    keydisk_set_report(&disk, report, &probe);
    int outcome = -1, fd = -1;
    int listener = socket(AF_UNIX, SOCK_STREAM, 0);
    unlink(argv[3]);
    if (listener < 0 || bind(listener, (struct sockaddr *)&address, sizeof address) || listen(listener, 1)) {
        perror(argv[3]);
        goto done;
    }
    printf("listening %s\n", argv[3]);
    fflush(stdout);
    do
        fd = accept(listener, NULL, NULL);
    while (fd < 0 && errno == EINTR);
    if (fd < 0)
        goto done;
    clock_gettime(CLOCK_MONOTONIC, &p.start);
    uint16_t flags = NBD_FLAG_HAS_FLAGS | NBD_FLAG_SEND_FLUSH | (read_only ? NBD_FLAG_READ_ONLY : 0);
    outcome = handshake(fd, flags) == 0 ? transmission(fd, &disk, read_only, copies, count, &probe.current) : -1;
    close(fd);
    unlink(argv[3]);
done:
    if (listener >= 0)
        close(listener);
    counters(&disk, stdout);
    close_disk(&disk);
    return outcome ? 1 : 0;
}

int main(int argc, char **argv)
{
    if (argc >= 2 && !strcmp(argv[1], "image"))
        return image(argc, argv);
    if (argc >= 2 && !strcmp(argv[1], "records"))
        return records(argc, argv);
    if (argc >= 2 && !strcmp(argv[1], "script"))
        return script(argc, argv);
    if (argc >= 2 && !strcmp(argv[1], "serve"))
        return serve(argc, argv);
    fprintf(stderr, "usage: keydisk_host image|records|script|serve ...\n");
    return 2;
}
