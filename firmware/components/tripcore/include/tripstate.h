/*
 * The board's state machine, in plain C (also built on the host): one name for what the board is doing now, from
 * which follow the LED, the `phase` field of the status sent to the NAS, and the decision to sleep.
 *
 * - tst_state: the state, from what the board's parts report (tst_view_t), in the order of tst_state_t: the first that
 *   applies. Read as often as the LED needs it.
 * - tst_led: the LED of a state.
 * - tst_step: the decision to sleep, every reading of the battery and the bus (sleep_mode.c). Awake: asleep once the
 *   bus has been silent for TS_SLEEP_DELAY_MS. A host using the USB prevents that sleep (laptop session on the bridge,
 *   head unit reading the key); work left for the NAS (tst_hold_session, tst_hold_between) delays it, up to
 *   TS_HOLD_MAX_MS. Battery guard: below TS_GUARD_MV for TS_SLEEP_DELAY_MS, asleep even with the bus talking or a host
 *   on the USB. A scheduled wake-up (TS_SCHEDULED_MS asleep, tripsleep.h) goes back to sleep as soon as its network
 *   pass is over with nothing held, without waiting for the bus delay; bus activity during it makes it an ordinary
 *   wake-up. Asleep, the rule is tripsleep's (ts_asleep_step).
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "tripnet.h"
#include "tripsleep.h"

typedef enum {
    TST_SLEEP,       /* asleep: LED off */
    TST_BRIDGE,      /* slcan bridge, a computer on the USB */
    TST_FAULT,       /* archive unavailable: nothing is recorded */
    TST_UPDATING,    /* downloading or installing a firmware image */
    TST_SENDING,     /* connected, sending the archive */
    TST_CAPTURE,     /* capture in progress: the bus talks */
    TST_SEND_FAILED, /* data waits and the last connection to the NAS failed */
    TST_SCHEDULED,   /* awake on the scheduled wake-up, bus silent */
    TST_IDLE,   /* awake, no capture */
    TST_COUNT
} tst_state_t;

/* What the board's parts report. */
typedef struct {
    bool asleep;      /* sleep task: entering sleep */
    bool bridge;      /* boot into the slcan bridge */
    bool fault;       /* recorder: archive unavailable */
    bool updating;    /* network task: an image is being downloaded or installed */
    bool capturing;   /* recorder: capture in progress */
    tn_led_t net;     /* network task: where the data stands */
    bool send_failed; /* network task: the last connection failed (network, tunnel or NAS), data still waiting */
    bool scheduled;   /* this boot is a scheduled wake-up and the bus has not talked since */
} tst_view_t;

/* Inputs of the sleep decision, read every TS_READ_PERIOD_MS. */
typedef struct {
    uint32_t battery_mv;
    bool bus;      /* a frame was received since the previous reading */
    bool host;     /* a host uses the USB */
    bool hold;     /* work left for the NAS (tst_hold_session, tst_hold_between) */
    bool net_done; /* the network task finished a pass (scan, and the connection if one was found) and is idle */
} tst_inputs_t;

typedef struct {
    ts_t sleep;
    bool scheduled; /* scheduled wake-up, bus silent since boot */
} tst_t;

tst_state_t tst_state(const tst_view_t *v);
/* Name of the state in the status (`phase`), e.g. "capture". */
const char *tst_name(tst_state_t s);
/* Colour of the LED for a state; `net` gives the colour of the capture and the idle flash, now_ms paces the rhythm.
 *   blue solid        slcan bridge
 *   red solid         archive unavailable
 *   white, 1 Hz       updating the firmware, outside a capture
 *   green / magenta   everything on the NAS / data waiting: solid while capturing, a flash every 2 s while awake
 *                     without capture (no capture, scheduled wake-up)
 *   magenta, 5 Hz     sending the archive
 *   red flash / 2 s   data waiting, the last connection to the NAS failed
 *   off               asleep */
tn_rgb_t tst_led(tst_state_t s, tn_led_t net, uint32_t now_ms);

/* `scheduled`: this boot is a scheduled wake-up (TN_WAKE_SCHEDULED). */
void tst_init(tst_t *m, bool scheduled);
/* Whether the boot still counts as a scheduled wake-up (cleared by the first bus activity). */
bool tst_scheduled(const tst_t *m);
/* XS: sleep at the next tst_step, host on the USB or not, bus talking or not (with the bus talking, the bus wakes the
 * board right away); the hold does not apply. */
void tst_force_sleep(tst_t *m);
/* The sleep decision. Awake: TS_ENTER_SLEEP once, on the transition (then the caller sleeps). Asleep: what
 * ts_asleep_step returns. */
ts_action_t tst_step(tst_t *m, const tst_inputs_t *in, uint64_t now_ms);
/* Sleep held back while a session with the NAS lasts: archive sectors left to send, or a firmware image waiting to be
 * installed. */
bool tst_hold_session(bool image_waiting, uint32_t unsent);
/* Sleep held back between two sessions: archive sectors left to send, and a known network found by a scan since the
 * last capture closed, or since boot without a capture (`reached`), so that the next attempt (TN_RETRY_MS after a
 * failure) comes before sleep. A network set aside is not probed, and a phone hotspot may only answer a probe: once
 * found, a network counts until the limit of the hold (TS_HOLD_MAX_MS) rather than until a scan misses it. No known
 * network found: the board sleeps as usual. */
bool tst_hold_between(uint32_t unsent, bool reached);
