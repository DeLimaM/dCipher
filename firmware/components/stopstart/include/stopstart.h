/*
 * Stop & Start off by default, in plain C (also built on the host): once per ignition cycle, the board presses the
 * dashboard button in the driver's place. The car turns the function back on at each ignition; its button still turns
 * it on or off.
 *
 * The button is a toggle that the body computer broadcasts in 0x4AC every 100 ms, without counter or checksum. A press
 * is one copy of the last 0x4AC received, its switch bits changed from "released" to "pressed".
 *
 * The engine computer reads the last 0x4AC received once per cycle of 100 ms, at most 5 ms before its own 0x41A, and
 * answers in the next one. The body computer's next 0x4AC says "released" again: a press that it overwrites before that
 * reading does nothing. The two computers have their own clocks, so that the reading falls anywhere between two 0x4AC,
 * and drifts. Hence the press goes out right after a 0x4AC, and only if the 0x41A expected comes late enough after it
 * and before the next 0x4AC; otherwise it waits until the drift makes room.
 *
 * Never against the driver:
 * - only if the engine computer says that the function is on (0x41A) and available (0x41D);
 * - only if the board saw the ignition come on: woken up on the road, it does not know what the driver chose;
 * - never after a press of the driver's, nor twice in one cycle, even without effect;
 * - an automatic stop and its restart are the same cycle.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "tripcore.h"

#define SS_BUTTON_ID 0x4ACu
#define SS_BUTTON_DLC 5u
#define SS_SETTLE_MS 12000u    /* engine running for this long: earliest press of a driver known to be taken */
#define SS_CYCLE_MS 100u       /* between two 0x41A */
#define SS_AFTER_BUTTON_MS 2u  /* the copy goes out this long after the frame it copies, at the earliest... */
#define SS_BEFORE_STATE_MS 10u /* ...and this long before the next 0x41A, at the latest: the reading, then the jitter */
#define SS_ORDER_MS 3u         /* from a 0x41A to the 0x4AC copied: closer, the next two may come the other way round */
#define SS_FRESH_MS 500u       /* the engine computer's state, broadcast every 100 ms */
#define SS_ANSWER_MS 1000u     /* the state changes 0.2 s after a driver's press */
#define SS_MIN_GAP_MS 10000u   /* between two presses, whatever asks for them (board_can.c) */

typedef struct {
    bool enabled;
    bool armed; /* the ignition came on under the board's eyes and nobody has pressed since */
    uint8_t vehicle_state; /* 0x350, 0xFF before the first */
    uint64_t running_since_ms;
    tc_frame_t button; /* last 0x4AC; dlc 0 before the first */
    uint64_t button_ms;
    bool off; /* 0x41A: the function is off */
    uint64_t off_ms;
    bool available; /* 0x41D */
    uint64_t available_ms;
    bool off_known, available_known;
    bool waiting; /* pressed, the engine computer has not answered yet */
    uint64_t pressed_ms;
} ss_t;

/* What became of the press, written into the capture (TC_EV_STOP_START, one byte). */
typedef enum {
    SS_NOTE_NONE = 0,
    SS_NOTE_PRESSED = 1,
    SS_NOTE_OFF = 2,       /* the engine computer turned the function off */
    SS_NOTE_NO_EFFECT = 3, /* it did not */
    SS_NOTE_UNSENT = 4,    /* the CAN driver refused the frame */
} ss_note_t;

void ss_init(ss_t *s, bool enabled);
/* Every frame received, the board's own excluded. */
void ss_frame(ss_t *s, const tc_frame_t *f, uint64_t now_ms);
/* True once per ignition cycle at most: the press to transmit now, in *out. ss_sent must follow. */
bool ss_press_due(ss_t *s, uint64_t now_ms, tc_frame_t *out);
ss_note_t ss_sent(ss_t *s, bool sent, uint64_t now_ms);
/* The answer to the press, once: SS_NOTE_OFF, SS_NOTE_NO_EFFECT, or SS_NOTE_NONE while there is nothing to say. */
ss_note_t ss_answer(ss_t *s, uint64_t now_ms);

/* The guard of this one transmission (board_can.c), next to the read-only one (slcan_tx_allowed): `f` must be the
 * press made from `received`, bit for bit. */
bool ss_press_allowed(const tc_frame_t *f, const tc_frame_t *received);
