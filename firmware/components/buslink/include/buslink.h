/*
 * The raw bus over ESP-NOW, from the WiCAN to the MediaNav key, in plain C (also built on the host): the packet format,
 * the sender's state (WiCAN) and the receiver's (key), the key's channel search.
 *
 * The WiCAN sends every frame it receives, unfiltered and undecoded, to the key alone (unicast, encrypted with the
 * peer's local master key). The radio acknowledges each packet at the MAC level: an acknowledgement proves the key is
 * listening on this channel, not that it decrypted the packet. While the key acknowledges (bl_tx_present), the WiCAN
 * streams every packet, with a probe when nothing else left for BL_PROBE_MS (a silent bus), and does not look for a
 * Wi-Fi network; otherwise it only sends a probe every BL_PROBE_MS, which leaves the radio to the upload to the NAS.
 *
 * Packet, little endian, at most BL_PACKET_MAX bytes:
 *   "DCB1"                 magic
 *   boot      u32          the WiCAN's boot id: a new value is a restart, not a loss
 *   seq       u32          number among the packets sent since that boot, probes included: a gap is a radio loss
 *   first     u32          number of the first frame, counted since that boot over every frame the WiCAN received:
 *                          a gap is a loss, on the radio or in the WiCAN (packet not sent in time); in a probe, the
 *                          number of the next frame the key will get
 *   base_ms   u32          the WiCAN's uptime at the first frame (at the packet's start when it has none)
 *   count     u8           frames that follow; 0: a probe
 *   channel   u8           the WiCAN's channel when sending: a packet may also be heard on a neighbouring channel
 *   then per frame:
 *   offset_ms u16          since base_ms
 *   id_dlc    u16          standard identifier (11 bits) << 4 | data length (0 to 8)
 *   data      dlc bytes
 * A packet is sent when full, or BL_FLUSH_MS after its first frame: the key never waits longer for a frame.
 *
 * Times are milliseconds given by the caller, compared modulo 2^32. No allocation, no I/O, no lock: callers that share
 * a state between tasks hold their own lock around each call.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define BL_PACKET_MAX 1470u /* ESP_NOW_MAX_DATA_LEN_V2 */
#define BL_HEADER_SIZE 22u
#define BL_FRAME_MAX 12u
#define BL_MAX_FRAMES 255u
#define BL_FLUSH_MS 100u
/* Sender: the key is present while it acknowledged a packet less than BL_PRESENT_MS ago. */
#define BL_PRESENT_MS 5000u
#define BL_PROBE_MS 250u
/* Receiver: each channel is listened to longer than the probe period, so that a sweep cannot miss the WiCAN. */
#define BL_DWELL_MS 400u
#define BL_SILENCE_MS 1000u /* locked on a channel: search again after this long without a packet */
#define BL_CHANNEL_FIRST 1u
#define BL_CHANNEL_LAST 13u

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

void bl_packet_begin(bl_packet_t *p, uint32_t boot, uint32_t seq, uint32_t first, uint32_t now_ms);
/* False, packet unchanged, if the frame does not fit (room, count, or more than 65 535 ms after the first frame) or
 * is not a standard frame of 0 to 8 bytes. */
bool bl_packet_add(bl_packet_t *p, const bl_frame_t *f, uint32_t t_ms);
/* Frames waiting for BL_FLUSH_MS or more. */
bool bl_packet_due(const bl_packet_t *p, uint32_t now_ms);

typedef struct {
    uint32_t boot, seq, first, base_ms;
    uint8_t count;
    uint8_t channel;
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

/* ----------------------------------------------------------------------------------- sender (WiCAN) ---- */

typedef struct {
    uint32_t boot;
    uint32_t seq;    /* number of the next packet sent */
    uint32_t frames; /* frames received since boot: number of the next one */
    bl_packet_t fill;
    bl_packet_t ready; /* full or due, waiting for the radio */
    bool has_ready;
    bool heard;    /* the key acknowledged at least once */
    uint32_t heard_ms;
    bool took; /* bl_tx_take gave a packet at least once */
    uint32_t took_ms;
    /* Counters sent with the board status. */
    uint32_t sent;    /* packets acknowledged by the key, probes included */
    uint32_t failed;  /* packets the key did not acknowledge */
    uint32_t dropped; /* frames lost while the key was present: the radio was still busy with the packet before */
} bl_tx_t;

void bl_tx_init(bl_tx_t *tx, uint32_t boot, uint32_t now_ms);
/* A frame received from the bus. */
void bl_tx_frame(bl_tx_t *tx, const bl_frame_t *f, uint32_t now_ms);
/* Regularly, between frames: hands over a packet that waited BL_FLUSH_MS. */
void bl_tx_tick(bl_tx_t *tx, uint32_t now_ms);
/* What to send now, copied into `out` and stamped with the sender's `channel`: while the key is present, the waiting
 * packet, or a probe when nothing left for BL_PROBE_MS; otherwise a probe every BL_PROBE_MS (the waiting packet is then
 * discarded: nobody listens). 0: nothing to send. One packet in flight at a time: call bl_tx_result before the next
 * bl_tx_take. */
size_t bl_tx_take(bl_tx_t *tx, uint32_t now_ms, uint8_t channel, uint8_t out[BL_PACKET_MAX]);
/* Outcome of the packet bl_tx_take gave: acknowledged by the key or not. */
void bl_tx_result(bl_tx_t *tx, bool acked, uint32_t now_ms);
/* The key acknowledged a packet less than BL_PRESENT_MS ago: stream, and do not look for a Wi-Fi network. */
bool bl_tx_present(const bl_tx_t *tx, uint32_t now_ms);

/* --------------------------------------------------------------------------------------- receiver (key) ---- */

typedef struct {
    bool synced;
    uint32_t boot, next_seq, next_frame;
    bool any;
    uint32_t last_ms;
    uint32_t packets, probes, frames;
    uint32_t lost_packets, lost_frames;
    uint32_t lost_frames_saving; /* lost while the key was saving to flash: not counted in lost_frames */
    uint32_t restarts;           /* new boot id from the WiCAN */
    uint32_t stale;              /* packets older than one already received: ignored */
    uint32_t bad;                /* malformed packets */
    uint32_t gap_max_ms;         /* longest time between two packets while synced */
} bl_rx_t;

void bl_rx_init(bl_rx_t *rx);
/* A packet from the WiCAN, received at `now_ms` (the key's clock). `saved`: the key saved to flash since the packet
 * before. False if the packet is to be ignored (malformed, or older than one already received). */
bool bl_rx_packet(bl_rx_t *rx, const uint8_t *buf, size_t len, uint32_t now_ms, bool saved, bl_header_t *h);
/* The link was lost (channel search started again): the next packet resynchronises without counting a loss. */
void bl_rx_unsync(bl_rx_t *rx);

/* ---------------------------------------------------------------------------------- channel search (key) ---- */

typedef struct {
    uint8_t channel;
    bool locked;
    uint32_t since_ms;  /* on this channel since */
    uint32_t heard_ms;  /* last packet */
    uint32_t sweeps;    /* channel changes while searching */
    uint32_t searches;  /* searches started after losing a locked channel */
} bl_scan_t;

void bl_scan_init(bl_scan_t *s, uint32_t now_ms);
/* The channel to be on now. `lost` is set when a locked channel just went silent (the receiver must resynchronise). */
uint8_t bl_scan_tick(bl_scan_t *s, uint32_t now_ms, bool *lost);
/* A valid packet, sent on `channel` (the WiCAN's, given by the packet: it may be heard on a neighbouring one). */
void bl_scan_heard(bl_scan_t *s, uint8_t channel, uint32_t now_ms);
