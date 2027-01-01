/* Host tests of the Stop & Start press: when it is due, against which states it never is, its guard. */
#include "stopstart.h"

#include <stdio.h>
#include <string.h>

#include "slcan.h"

static int failures;
static int checks;

#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        checks++;                                                                                                      \
        if (!(cond)) {                                                                                                 \
            failures++;                                                                                                \
            fprintf(stderr, "%s:%d: failed: %s\n", __FILE__, __LINE__, #cond);                                         \
        }                                                                                                              \
    } while (0)

enum { OFF = 3, ACCESSORY = 4, IGNITION = 5, STARTING = 6, RUNNING = 7, AUTO_RESTART = 8, AUTO_STOP = 9, UNKNOWN = 15 };

/* The car: the content of the four frames, sent every 100 ms, and the time. */
typedef struct {
    ss_t ss;
    uint64_t now;
    uint8_t vehicle;
    bool off, available, pressed;
    bool no_switch; /* the body computer gives no position of the button */
    bool mute_state, mute_available, mute_button; /* a frame that stops coming */
    uint32_t state_after; /* the engine computer's frames, this long after the body computer's */
    uint32_t presses; /* of the board */
    uint64_t press_ms, running_ms;
    tc_frame_t press;
} car_t;

static car_t car(bool enabled)
{
    car_t c = {.now = 1000, .vehicle = OFF, .available = true, .state_after = 55};
    ss_init(&c.ss, enabled);
    return c;
}

static void send(car_t *c, uint32_t id, uint8_t dlc, const uint8_t *data)
{
    tc_frame_t f = {.id = id, .dlc = dlc};
    memcpy(f.data, data, dlc);
    ss_frame(&c->ss, &f, c->now);
}

/* `ms` of driving, step by step as the recorder's loop: the press is asked for every millisecond. */
static void drive(car_t *c, uint64_t ms)
{
    for (uint64_t end = c->now + ms; c->now < end; c->now++) {
        if (c->now % 100 == 0) {
            send(c, 0x350, 8, (uint8_t[8]){(uint8_t)(0xC0 | c->vehicle), 0x53});
            if (!c->mute_button) {
                send(c, SS_BUTTON_ID, 5, (uint8_t[5]){0x83, 0x8C, 0x48, c->no_switch ? 0x00 : c->pressed ? 0x10 : 0x20, 0xA0});
            }
            send(c, 0x186, 7, (uint8_t[7]){0x20, 0x00});
        }
        if (c->now % 100 == c->state_after) {
            if (!c->mute_state) {
                send(c, 0x41A, 4, (uint8_t[4]){c->off ? 0x84 : 0x00});
            }
            if (!c->mute_available) {
                send(c, 0x41D, 3, (uint8_t[3]){c->available ? 0x51 : 0x52});
            }
        }
        tc_frame_t press;
        if (ss_press_due(&c->ss, c->now, &press)) {
            c->presses++;
            c->press = press;
            c->press_ms = c->now;
        }
    }
}

/* The ignition, then the engine, running for `ms`. */
static void start(car_t *c, uint64_t ms)
{
    static const uint8_t STEPS[] = {ACCESSORY, IGNITION, STARTING};
    for (size_t i = 0; i < sizeof(STEPS); i++) {
        c->vehicle = STEPS[i];
        drive(c, 500);
    }
    c->vehicle = RUNNING;
    c->running_ms = c->now;
    drive(c, ms);
}

static void test_one_press_per_ignition(void)
{
    car_t c = car(true);
    start(&c, SS_SETTLE_MS - 200);
    CHECK(c.presses == 0);
    drive(&c, 60000);
    CHECK(c.presses == 1); /* once, even if the function stays on */
    CHECK(c.press_ms >= c.running_ms + SS_SETTLE_MS && c.press_ms < c.running_ms + SS_SETTLE_MS + 200);
    CHECK(c.press_ms % 100 == SS_AFTER_BUTTON_MS);
    static const uint8_t PRESS[5] = {0x83, 0x8C, 0x48, 0x10, 0xA0};
    CHECK(c.press.id == SS_BUTTON_ID && c.press.dlc == 5 && memcmp(c.press.data, PRESS, 5) == 0);

    c.vehicle = OFF; /* ignition off, then a new start: the car turned the function back on */
    drive(&c, 1000);
    start(&c, 60000);
    CHECK(c.presses == 2);

    car_t disabled = car(false);
    start(&disabled, 60000);
    CHECK(disabled.presses == 0);
}

/* Wherever the engine computer's cycle falls: a press before it reads the button and not overwritten since, or none. */
static void test_the_engine_computer_reads_it(void)
{
    uint32_t pressed = 0;
    for (uint32_t after = 0; after < 100; after++) {
        car_t c = car(true);
        c.state_after = after;
        start(&c, 60000);
        CHECK(c.presses <= 1);
        if (c.presses == 1) {
            pressed++;
            uint32_t at = (uint32_t)(c.press_ms % 100);
            CHECK(at >= SS_AFTER_BUTTON_MS && at + 5 < after); /* read 5 ms before its frame at the earliest */
        }
        CHECK((c.presses == 1) == (after >= SS_AFTER_BUTTON_MS + SS_BEFORE_STATE_MS && after <= 100 - SS_ORDER_MS));
    }
    CHECK(pressed == 86);

    car_t c = car(true); /* no room, then the two clocks have drifted apart */
    c.state_after = 5;
    start(&c, 60000);
    CHECK(c.presses == 0);
    c.state_after = 12;
    drive(&c, 1000);
    CHECK(c.presses == 1);
}

static void test_never_against_the_driver(void)
{
    car_t c = car(true);
    start(&c, 5000);
    c.pressed = true; /* before the board */
    drive(&c, 200);
    c.pressed = false;
    c.off = true;
    drive(&c, 60000);
    CHECK(c.presses == 0);
    c.pressed = true; /* back on, by the driver */
    drive(&c, 200);
    c.pressed = c.off = false;
    drive(&c, 60000);
    CHECK(c.presses == 0);
    c.vehicle = AUTO_STOP; /* the same cycle: automatic stop and restart */
    drive(&c, 20000);
    c.vehicle = AUTO_RESTART;
    drive(&c, 500);
    c.vehicle = RUNNING;
    drive(&c, 60000);
    CHECK(c.presses == 0);
    c.vehicle = IGNITION; /* stalled, started again without turning the ignition off */
    drive(&c, 2000);
    c.vehicle = STARTING;
    drive(&c, 500);
    c.vehicle = RUNNING;
    drive(&c, 60000);
    CHECK(c.presses == 0);

    car_t already = car(true); /* off already, by a press the board did not see */
    already.off = true;
    start(&already, 60000);
    CHECK(already.presses == 0);

    car_t held = car(true); /* the button held down when the press falls due */
    start(&held, SS_SETTLE_MS - 150);
    held.pressed = true;
    drive(&held, 60000);
    CHECK(held.presses == 0);
}

static void test_board_woken_up_on_the_way(void)
{
    car_t road = car(true); /* the engine already running: what the driver chose is unknown */
    road.vehicle = RUNNING;
    drive(&road, 60000);
    CHECK(road.presses == 0);
    road.vehicle = UNKNOWN; /* the body computer gives no value: not an ignition off */
    drive(&road, 1000);
    road.vehicle = RUNNING;
    drive(&road, 60000);
    CHECK(road.presses == 0);

    car_t late = car(true); /* the ignition already on, the engine not yet */
    late.vehicle = IGNITION;
    drive(&late, 1000);
    late.vehicle = RUNNING;
    drive(&late, 60000);
    CHECK(late.presses == 1);
}

static void test_only_from_the_state_of_the_car(void)
{
    car_t c = car(true);
    c.available = false; /* the engine computer refuses the function */
    start(&c, 60000);
    CHECK(c.presses == 0);
    c.available = true;
    drive(&c, 1000);
    CHECK(c.presses == 1);

    /* One of the three frames never came, then stopped coming. */
    for (int missing = 0; missing < 3; missing++) {
        car_t never = car(true), lost = car(true);
        car_t *both[] = {&never, &lost};
        for (int i = 0; i < 2; i++) {
            if (i == 1) {
                start(&lost, 5000);
            }
            both[i]->mute_state = missing == 0;
            both[i]->mute_available = missing == 1;
            both[i]->mute_button = missing == 2;
        }
        start(&never, 60000);
        drive(&lost, 60000);
        CHECK(never.presses == 0 && lost.presses == 0);
    }

    car_t broken = car(true);
    broken.no_switch = true;
    start(&broken, 60000);
    CHECK(broken.presses == 0);

    car_t odd = car(true); /* frames of another shape are not the car's */
    odd.mute_button = true;
    send(&odd, SS_BUTTON_ID, 4, (uint8_t[4]){0x83, 0x8C, 0x48, 0x20});
    send(&odd, 0x350, 0, (uint8_t[1]){0});
    CHECK(odd.ss.button.dlc == 0 && !odd.ss.armed);
}

static void test_answer(void)
{
    car_t c = car(true);
    start(&c, 1000);
    CHECK(ss_answer(&c.ss, c.now) == SS_NOTE_NONE); /* nothing asked */
    CHECK(ss_sent(&c.ss, true, c.now) == SS_NOTE_PRESSED && ss_answer(&c.ss, c.now) == SS_NOTE_NONE);
    c.off = true;
    drive(&c, 200);
    CHECK(ss_answer(&c.ss, c.now) == SS_NOTE_OFF && ss_answer(&c.ss, c.now) == SS_NOTE_NONE);

    car_t deaf = car(true);
    start(&deaf, 1000);
    ss_sent(&deaf.ss, true, deaf.now);
    drive(&deaf, SS_ANSWER_MS - 1);
    CHECK(ss_answer(&deaf.ss, deaf.now) == SS_NOTE_NONE);
    drive(&deaf, 1);
    CHECK(ss_answer(&deaf.ss, deaf.now) == SS_NOTE_NO_EFFECT && ss_answer(&deaf.ss, deaf.now) == SS_NOTE_NONE);

    CHECK(ss_sent(&deaf.ss, false, deaf.now) == SS_NOTE_UNSENT && ss_answer(&deaf.ss, deaf.now) == SS_NOTE_NONE);
}

/* Around the one frame allowed, every change of one bit, of the length or of the identifier is refused. */
static void test_guard(void)
{
    const tc_frame_t received = {.id = SS_BUTTON_ID, .dlc = 5, .data = {0x83, 0x8C, 0x48, 0x20, 0xA0}};
    const tc_frame_t press = {.id = SS_BUTTON_ID, .dlc = 5, .data = {0x83, 0x8C, 0x48, 0x10, 0xA0}};
    CHECK(ss_press_allowed(&press, &received));
    CHECK(!ss_press_allowed(&received, &received));
    for (int bit = 0; bit < 40; bit++) {
        tc_frame_t f = press;
        f.data[bit / 8] ^= (uint8_t)(1 << bit % 8);
        CHECK(!ss_press_allowed(&f, &received));
    }
    for (uint32_t id = 0; id < 0x800; id++) {
        tc_frame_t f = press, r = received;
        f.id = r.id = id;
        CHECK(ss_press_allowed(&f, &r) == (id == SS_BUTTON_ID));
        CHECK(ss_press_allowed(&f, &received) == (id == SS_BUTTON_ID));
    }
    tc_frame_t longer = press, other = received;
    longer.dlc = 6;
    CHECK(!ss_press_allowed(&longer, &received));
    other.dlc = 6;
    CHECK(!ss_press_allowed(&longer, &other));
    CHECK(!ss_press_allowed(&press, &press)); /* made from a press of the driver's */

    /* The read-only guard, the only one that the bridge uses, still refuses it. */
    slcan_frame_t bridge = {.id = SS_BUTTON_ID, .dlc = 5, .data = {0x83, 0x8C, 0x48, 0x10, 0xA0}};
    CHECK(!slcan_tx_allowed(&bridge));
}

int main(void)
{
    test_one_press_per_ignition();
    test_the_engine_computer_reads_it();
    test_never_against_the_driver();
    test_board_woken_up_on_the_way();
    test_only_from_the_state_of_the_car();
    test_answer();
    test_guard();
    printf("stopstart: %d checks, %d failures\n", checks, failures);
    return failures != 0;
}
