/*
 * slcan (Lawicel) protocol: hardware-independent core.
 *
 * No ESP-IDF dependency: this module also builds on the laptop
 * (firmware/test/host). The hardware layer (TWAI, USB) is injected through
 * slcan_hal_t.
 *
 * Deliberate departures from Lawicel:
 *  - only S6 (500 kbit/s) is accepted: the car bus runs at exactly
 *    500 kbit/s, any other speed would be a dangerous mistake;
 *  - non-standard "Y" command: opens the TWAI in self-test (transmit without
 *    ACK + receive its own frames), for the bench without a car;
 *  - read-only guard: only the whitelisted diagnostic requests can be
 *    transmitted (see slcan_tx_allowed).
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define SLCAN_BITRATE 500000u
/* "T" + 8 id + 1 dlc + 16 data + 4 timestamp = 30, + margin */
#define SLCAN_MAX_LINE 32
#define SLCAN_FRAME_MAX_TEXT (SLCAN_MAX_LINE + 1)
/* "X" service commands (main/board_service.c): the only ones that exceed SLCAN_MAX_LINE. */
#define SLCAN_SERVICE_MAX_LINE 96

#define SLCAN_VERSION_REPLY "V0100\r"
#define SLCAN_SERIAL_REPLY "NVECU\r"

/* Bits of the answer to "F" (Lawicel) */
#define SLCAN_FLAG_ERR_WARNING 0x04u
#define SLCAN_FLAG_DATA_OVERRUN 0x08u
#define SLCAN_FLAG_ERR_PASSIVE 0x20u
#define SLCAN_FLAG_ARB_LOST 0x40u
#define SLCAN_FLAG_BUS_ERROR 0x80u

typedef struct {
    uint32_t id;
    bool ext;
    bool rtr;
    uint8_t dlc;
    uint8_t data[8];
} slcan_frame_t;

typedef enum {
    SLCAN_MODE_CLOSED = 0,
    SLCAN_MODE_NORMAL,
    SLCAN_MODE_LISTEN_ONLY,
    SLCAN_MODE_SELF_TEST,
} slcan_mode_t;

typedef struct {
    /* Opens the CAN controller in the requested mode. */
    bool (*open)(void *ctx, slcan_mode_t mode, uint32_t bitrate);
    void (*close)(void *ctx);
    /* Queues a frame for transmission. False if refused or queue full. */
    bool (*transmit)(void *ctx, const slcan_frame_t *frame);
    /* "F" flags; reading clears the latched flags. */
    uint8_t (*status_flags)(void *ctx);
    /* Writes an answer to the host. */
    void (*write)(void *ctx, const char *buf, size_t len);
    /* "X" service command, channel closed only; NULL: refused. No bus access. */
    void (*service)(void *ctx, const char *line, size_t len);
    void *ctx;
} slcan_hal_t;

typedef struct {
    slcan_hal_t hal;
    slcan_mode_t mode;
    bool timestamps;
    char line[SLCAN_SERVICE_MAX_LINE];
    size_t line_len;
    bool line_overflow;
} slcan_t;

void slcan_init(slcan_t *s, const slcan_hal_t *hal);

/* Handles bytes received from the host (split into lines on CR). */
void slcan_feed(slcan_t *s, const uint8_t *in, size_t len);

/* Handles a complete line, without the final CR. */
void slcan_handle_line(slcan_t *s, const char *line, size_t len);

/*
 * Formats a frame received from the bus as slcan text terminated by CR.
 * Returns the length written, 0 if out_size is too small.
 */
size_t slcan_format_frame(const slcan_frame_t *f, bool with_ts, uint16_t ts_ms, char *out, size_t out_size);

/*
 * Read-only guard (defence in depth, on top of the Python client's
 * whitelist). Only allows:
 *  - 11-bit identifiers 0x7DF (functional) and 0x7E0–0x7E7 (physical);
 *  - ISO-TP single frame whose service is 0x01, 0x03, 0x09, 0x19 or 0x22,
 *    with the request lengths of the Python whitelist (slcan_whitelist.h,
 *    generated from src/dcipher/core/whitelist.py);
 *  - ISO-TP flow control frame (needed for long answers: VIN).
 * Everything else (extended frames, RTR, other IDs, other services, first
 * frame / consecutive frame) is refused.
 */
bool slcan_tx_allowed(const slcan_frame_t *f);

/*
 * Retransmission bound: the hardware fires once, the firmware retries.
 * A frame without acknowledgement therefore stops by itself, never an
 * endless repetition on the bus. `attempts`: attempts already made.
 */
#define SLCAN_TX_MAX_ATTEMPTS 16u
bool slcan_tx_retry_allowed(uint8_t attempts);

#ifdef __cplusplus
}
#endif
