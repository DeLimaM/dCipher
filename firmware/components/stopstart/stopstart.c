#include "stopstart.h"

#include <string.h>

/* Table of the car's CAN frames (Renault T4, env. A09). */
#define VEHICLE_ID 0x350u /* byte 0, low half: VehicleStateExtented */
#define STATE_ID 0x41Au   /* byte 0, bit 2: StopStartSwitchMMI, the lamp of the button */
#define AVAILABLE_ID 0x41Du /* byte 0, bits 1-0: AutoStartAuthorization */
#define SWITCH_BYTE 3u    /* of 0x4AC, bits 5-4: StopStartSwitch */
#define SWITCH_MASK 0x30u
#define SWITCH_PRESSED 0x10u
#define SWITCH_RELEASED 0x20u
#define AUTHORIZED 1u

/* VehicleStateExtented, in the order of a start; 8 and 9 are the automatic restart and stop. */
enum { STATE_ACCESSORY = 4, STATE_STARTING = 6, STATE_RUNNING = 7, STATE_UNAVAILABLE = 15, STATE_UNKNOWN = 0xFF };

void ss_init(ss_t *s, bool enabled)
{
    memset(s, 0, sizeof(*s));
    s->enabled = enabled;
    s->vehicle_state = STATE_UNKNOWN;
}

static void vehicle_frame(ss_t *s, uint8_t state, uint64_t now_ms)
{
    if (state == STATE_UNAVAILABLE || state == s->vehicle_state) {
        return;
    }
    /* A stalled engine goes back to "ignition" only: the same cycle, the driver's choice still holds. */
    bool first = s->vehicle_state == STATE_UNKNOWN;
    if (state <= STATE_ACCESSORY || (first && state <= STATE_STARTING)) {
        s->armed = true;
    }
    if (state == STATE_RUNNING) {
        s->running_since_ms = now_ms;
    }
    s->vehicle_state = state;
}

static uint8_t switch_of(const tc_frame_t *f)
{
    return f->data[SWITCH_BYTE] & SWITCH_MASK;
}

void ss_frame(ss_t *s, const tc_frame_t *f, uint64_t now_ms)
{
    if (f->dlc == 0) {
        return;
    }
    if (f->id == VEHICLE_ID) {
        vehicle_frame(s, f->data[0] & 0x0Fu, now_ms);
    } else if (f->id == STATE_ID) {
        s->off = (f->data[0] & 0x04u) != 0;
        s->off_known = true;
        s->off_ms = now_ms;
    } else if (f->id == AVAILABLE_ID) {
        s->available = (f->data[0] & 0x03u) == AUTHORIZED;
        s->available_known = true;
        s->available_ms = now_ms;
    } else if (f->id == SS_BUTTON_ID && f->dlc == SS_BUTTON_DLC) {
        s->button = *f;
        s->button_ms = now_ms;
        if (switch_of(f) == SWITCH_PRESSED) {
            s->armed = false; /* the driver decides, until the ignition goes off */
        }
    }
}

static bool function_is_on(const ss_t *s, uint64_t now_ms)
{
    return s->off_known && !s->off && now_ms - s->off_ms <= SS_FRESH_MS && s->available_known && s->available &&
           now_ms - s->available_ms <= SS_FRESH_MS;
}

/* The engine computer reads the button between now and the car's next 0x4AC. */
static bool will_be_read(const ss_t *s, uint64_t now_ms)
{
    return s->button_ms >= s->off_ms + SS_ORDER_MS && now_ms >= s->button_ms + SS_AFTER_BUTTON_MS &&
           now_ms + SS_BEFORE_STATE_MS <= s->off_ms + SS_CYCLE_MS;
}

static void press_of(const tc_frame_t *received, tc_frame_t *out)
{
    *out = *received;
    out->data[SWITCH_BYTE] = (uint8_t)((received->data[SWITCH_BYTE] & ~SWITCH_MASK) | SWITCH_PRESSED);
}

bool ss_press_due(ss_t *s, uint64_t now_ms, tc_frame_t *out)
{
    if (!s->enabled || !s->armed || s->vehicle_state != STATE_RUNNING ||
        now_ms - s->running_since_ms < SS_SETTLE_MS || !function_is_on(s, now_ms)) {
        return false;
    }
    if (s->button.dlc != SS_BUTTON_DLC || switch_of(&s->button) != SWITCH_RELEASED || !will_be_read(s, now_ms)) {
        return false;
    }
    press_of(&s->button, out);
    s->armed = false;
    return true;
}

ss_note_t ss_sent(ss_t *s, bool sent, uint64_t now_ms)
{
    s->waiting = sent;
    s->pressed_ms = now_ms;
    return sent ? SS_NOTE_PRESSED : SS_NOTE_UNSENT;
}

ss_note_t ss_answer(ss_t *s, uint64_t now_ms)
{
    if (!s->waiting) {
        return SS_NOTE_NONE;
    }
    if (s->off) {
        s->waiting = false;
        return SS_NOTE_OFF;
    }
    if (now_ms - s->pressed_ms >= SS_ANSWER_MS) {
        s->waiting = false;
        return SS_NOTE_NO_EFFECT;
    }
    return SS_NOTE_NONE;
}

bool ss_press_allowed(const tc_frame_t *f, const tc_frame_t *received)
{
    if (received->id != SS_BUTTON_ID || received->dlc != SS_BUTTON_DLC || switch_of(received) != SWITCH_RELEASED) {
        return false;
    }
    tc_frame_t press;
    press_of(received, &press);
    return f->id == press.id && f->dlc == press.dlc && memcmp(f->data, press.data, SS_BUTTON_DLC) == 0;
}
