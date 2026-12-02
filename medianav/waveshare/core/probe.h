/*
 * Probe: what the board sees of the unit while it serves the key, kept per power-on session so that a drive can be
 * judged at home without anyone watching the screen.
 *
 * - Reads of the record (one per read of values.txt's first sector): intervals between them, records skipped.
 * - USB events: mount, unmount, suspend, resume.
 * - The dashboard's log (ULC2_recovery.log), as the unit left it in the overlay: its "seq" and "read:" lines.
 * - The board's own saves to flash, which stall the key: an interval that spans one is counted apart.
 * - The raw bus received from the WiCAN over ESP-NOW (firmware/components/buslink): a snapshot of the receiver's
 *   counters, given by the board.
 * - The values served (keylive.h): decoded from that bus or the demo drive, and the self-test of the decoding run at
 *   power on (its speed, and the C library's number formatting checked against Python's).
 *
 * The P3 criterion of the drive: PROBE_RUN_MS of reads with no interval over PROBE_LIMIT_MS, and no "read:" line
 * in the dashboard's log.
 *
 * Times are milliseconds since power on, given by the caller. No allocation, no I/O: the same source builds for the
 * board and for the laptop's tests.
 */
#ifndef PROBE_H
#define PROBE_H

#include <stdint.h>

#define PROBE_VERSION 3
#define PROBE_LIMIT_MS 500u
#define PROBE_RUN_MS 600000u
#define PROBE_TAIL 160
/* Intervals between reads: up to 150, 250, 500, 1000 ms, and longer. */
#define PROBE_BUCKETS 5

/* The link with the WiCAN, as the board's receiver counts it (buslink.h: bl_rx_t, bl_scan_t). */
typedef struct {
    uint8_t mac[6]; /* the key's station MAC: the WiCAN sends to it */
    uint8_t channel;
    uint8_t locked;
    uint32_t packets, probes, frames;
    uint32_t lost_packets, lost_frames, lost_frames_saving;
    uint32_t restarts, stale, bad, queue_full;
    uint32_t channel_errors; /* the radio refused a channel */
    uint32_t gap_max_ms, last_packet_ms;
    uint32_t searches, sweeps;
} probe_link;

/* Where values.txt comes from. */
enum { PROBE_VALUES_NONE, PROBE_VALUES_DEMO, PROBE_VALUES_BUS };

/* The values served, and the self-test of the decoding (keylive.h: keylive_t, keylive_selftest_result). */
typedef struct {
    uint32_t source; /* PROBE_VALUES_* */
    uint32_t frames, records, resets, formula_errors;
    uint32_t test_frames, test_us;
    uint32_t formats, formats_bad, numbers, numbers_bad;
    uint32_t stack_free; /* bytes the link task never used */
} probe_values;

typedef struct {
    uint32_t version;
    uint32_t session;
    uint32_t uptime_ms; /* at the last update */
    /* Reads of the record. */
    uint32_t reads;
    uint32_t first_read_ms, last_read_ms;
    uint32_t seq_first, seq_last;
    uint32_t skipped;  /* records replaced before any read */
    uint32_t repeated; /* reads of the record read just before */
    uint32_t buckets[PROBE_BUCKETS];
    uint32_t interval_max_ms, interval_max_at_ms;
    uint32_t late;        /* intervals over PROBE_LIMIT_MS */
    uint32_t late_saving; /* intervals over PROBE_LIMIT_MS during which the board saved: not counted in `late` */
    uint32_t run_ms, run_max_ms; /* reading with no late interval: current run and longest */
    uint32_t saved_since_read;
    /* USB. */
    uint32_t mounts, unmounts, suspends, resumes;
    uint32_t first_mount_ms, last_suspend_ms, last_resume_ms;
    /* Saves to flash. */
    uint32_t saves, save_max_ms;
    /* The dashboard's log. */
    uint32_t log_bytes, log_lines, log_seq_lines, log_read_failures, log_states, log_starts, log_last_seq;
    uint32_t log_tail_len;
    char log_tail[PROBE_TAIL];
    probe_link link;
    probe_values values;
} probe_stats;

enum { PROBE_MOUNT, PROBE_UNMOUNT, PROBE_SUSPEND, PROBE_RESUME };

void probe_start(probe_stats *p, uint32_t session);

/* One read of the record numbered `seq` (one more each 1/rate second). */
void probe_read(probe_stats *p, uint32_t now_ms, uint32_t seq);

void probe_usb(probe_stats *p, int event, uint32_t now_ms);

/* A save to flash from `start_ms` to `end_ms`. */
void probe_saved(probe_stats *p, uint32_t start_ms, uint32_t end_ms);

/* The whole log file as it stands (`size` bytes); counts start again from it. */
void probe_log(probe_stats *p, const uint8_t *log, uint32_t size);

/* The link's counters as they stand. */
void probe_set_link(probe_stats *p, const probe_link *link);

/* The values' counters as they stand. */
void probe_set_values(probe_stats *p, const probe_values *values);

/* 1 when the session meets the P3 criterion. */
int probe_met(const probe_stats *p);

/*
 * The report file: the current session, then the `count` stored ones (most recent first), in plain text, padded
 * with spaces to `size` bytes and ended by a line feed. What does not fit is cut. A stored session of another
 * version is shown as such.
 */
void probe_report(const probe_stats *current, const probe_stats *stored, unsigned count, uint8_t *out, uint32_t size);

#endif
