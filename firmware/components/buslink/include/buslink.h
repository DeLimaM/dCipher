/*
 * The raw bus from the WiCAN's recorder to the MediaNav key it serves, in plain C (also built on the host): the packet
 * format, the sender's state (recorder) and the receiver's (key).
 *
 * The sender packs every frame the board receives, unfiltered and undecoded, and hands each packet over once it is full
 * or BL_FLUSH_MS after its first frame: the key never waits longer for a frame. The recorder takes every packet as
 * soon as it is ready and the key queues it; a packet the key could not queue shows as a gap in the numbers.
 *
 * Packet, little endian, at most BL_PACKET_MAX bytes:
 *   "DCB2"                 magic
 *   seq       u32          number among the packets since the board's boot: a gap is a lost packet
 *   first     u32          number of the first frame, counted since that boot over every frame the board received: a
 *                          gap is a loss
 *   base_ms   u32          the board's uptime at the first frame
 *   count     u8           frames that follow
 *   then per frame:
 *   offset_ms u16          since base_ms
 *   id_dlc    u16          standard identifier (11 bits) << 4 | data length (0 to 8)
 *   data      dlc bytes
 *
 * Times are milliseconds given by the caller, compared modulo 2^32. No allocation, no I/O, no lock: callers that share
 * a state between tasks hold their own lock around each call.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define BL_PACKET_MAX 1470u /* about 120 frames of 8 bytes */
#define BL_HEADER_SIZE 17u
#define BL_FRAME_MAX 12u
#define BL_MAX_FRAMES 255u
#define BL_FLUSH_MS 100u

typedef struct {
    uint16_t id; /* 11 bits */
    uint8_t dlc; /* 0 to 8 */
    uint8_t data[8];
} bl_frame_t;

/* ----------------------------------------------------------------------------------------------- packet ---- */

typedef struct {
    uint8_t buf[BL_PACKET_MAX];
    uint16_t len;
    uint8_t count;
    uint32_t base_ms;
} bl_packet_t;

void bl_packet_begin(bl_packet_t *p, uint32_t seq, uint32_t first, uint32_t now_ms);
/* False, packet unchanged, if the frame does not fit (room, count, or more than 65 535 ms after the first frame) or
 * is not a standard frame of 0 to 8 bytes. */
bool bl_packet_add(bl_packet_t *p, const bl_frame_t *f, uint32_t t_ms);
/* Frames waiting for BL_FLUSH_MS or more. */
bool bl_packet_due(const bl_packet_t *p, uint32_t now_ms);

typedef struct {
    uint32_t seq, first, base_ms;
    uint8_t count;
    const uint8_t *frames; /* count frames, already checked */
} bl_header_t;

/* False if `len` bytes are not exactly one well-formed packet. */
bool bl_parse(const uint8_t *buf, size_t len, bl_header_t *h);

typedef struct {
    const uint8_t *p;
    uint32_t base_ms;
    uint8_t left;
} bl_iter_t;

void bl_iter_init(bl_iter_t *it, const bl_header_t *h);
/* The next frame and the WiCAN's uptime when it arrived; false after the last one. */
bool bl_iter_next(bl_iter_t *it, bl_frame_t *f, uint32_t *t_ms);

/* ---------------------------------------------------------------------------------- sender (recorder) ---- */

typedef struct {
    uint32_t seq;    /* number of the next packet handed over */
    uint32_t frames; /* frames received since boot: number of the next one */
    bl_packet_t fill;
    bl_packet_t ready; /* full or due, waiting to be taken */
    bool has_ready;
} bl_tx_t;

void bl_tx_init(bl_tx_t *tx, uint32_t now_ms);
/* A frame received from the bus. */
void bl_tx_frame(bl_tx_t *tx, const bl_frame_t *f, uint32_t now_ms);
/* Regularly, between frames: hands over a packet that waited BL_FLUSH_MS. */
void bl_tx_tick(bl_tx_t *tx, uint32_t now_ms);
/* The packet handed over, copied into `out`; 0: none. A packet not taken before the next one is handed over is lost. */
size_t bl_tx_take(bl_tx_t *tx, uint8_t out[BL_PACKET_MAX]);

/* --------------------------------------------------------------------------------------- receiver (key) ---- */

typedef struct {
    bool any;
    uint32_t next_seq, next_frame;
    uint32_t last_ms;
    uint32_t packets, frames;
    uint32_t lost_packets, lost_frames;
    uint32_t bad; /* malformed packets */
} bl_rx_t;

void bl_rx_init(bl_rx_t *rx);
/* A packet from the recorder, received at `now_ms`. False if it is malformed, and then ignored. */
bool bl_rx_packet(bl_rx_t *rx, const uint8_t *buf, size_t len, uint32_t now_ms, bl_header_t *h);
