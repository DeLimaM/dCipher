#include "medianav_key.h"

#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

#include "auto_mode_internal.h"
#include "buslink.h"
#include "key_bus.h"
#include "key_usb.h"
#include "board.h"
#include "tripusb.h"

static bl_tx_t *s_tx;  /* in PSRAM, as the packet: kept out of the scarce internal RAM; recorder task only */
static uint8_t *s_out;
static bool s_key; /* set once at boot */
static atomic_bool s_running;
static atomic_bool s_bridge;

static bool vendor(uint8_t type, uint8_t request, uint16_t value, uint16_t index, uint16_t length)
{
    return tu_bridge_request(type, request, value, index, length);
}

static void vendor_done(void)
{
    atomic_store(&s_bridge, true);
}

bool medianav_key_start(void)
{
    s_tx = board_psram_calloc(1, sizeof(*s_tx));
    s_out = board_psram_alloc(BL_PACKET_MAX);
    if (s_tx == NULL || s_out == NULL) {
        am_note_error("no memory for the MediaNav key");
        return false;
    }
    const key_usb_config config = {
        .vendor = vendor, .vendor_done = vendor_done, .firmware = board_firmware_version()};
    if (!key_usb_start(&config)) {
        am_note_error("MediaNav key unavailable");
        return false; /* the USB-Serial-JTAG's pulls stay held low: nothing appears on the USB */
    }
    board_usb_key();
    s_key = true;
    if (!key_bus_open()) {
        am_note_error("no values for the MediaNav key");
        return true; /* the key is there, its values stay empty: dash.exe shows the link lost */
    }
    key_bus_run();
    bl_tx_init(s_tx, (uint32_t)am_now_ms());
    atomic_store(&s_running, true);
    return true;
}

/* The packet handed over, if any, straight to the key's queue. */
static void deliver(void)
{
    size_t n = bl_tx_take(s_tx, s_out);
    if (n > 0) {
        key_bus_deliver(s_out, n);
    }
}

void medianav_key_frame(const tc_frame_t *f, uint64_t now_ms)
{
    if (!atomic_load(&s_running)) {
        return;
    }
    bl_frame_t b = {.id = (uint16_t)f->id, .dlc = f->dlc};
    memcpy(b.data, f->data, sizeof(b.data));
    bl_tx_frame(s_tx, &b, (uint32_t)now_ms);
    deliver();
}

void medianav_key_tick(uint64_t now_ms)
{
    if (!atomic_load(&s_running)) {
        return;
    }
    bl_tx_tick(s_tx, (uint32_t)now_ms);
    deliver();
}

_Static_assert(KEY_NOTE_MAX <= TC_EVENT_MAX, "a note of the key fits an event of the trip");

bool medianav_key_event(uint16_t *type, uint8_t *payload, uint8_t *len)
{
    key_note note;
    if (!s_key || !key_usb_note(&note)) {
        return false;
    }
    *type = note.kind == KEY_NOTE_LOG ? TC_EV_SCREEN_LOG : TC_EV_SCREEN;
    *len = note.len;
    memcpy(payload, note.data, note.len);
    return true;
}

void medianav_key_cpu(const tcpu_reading_t r[TCPU_CORES])
{
    static tcpu_reading_t last[TCPU_CORES]; /* esp_timer task only */
    static bool primed;
    for (unsigned i = 0; i < TCPU_CORES; i++) {
        uint8_t percent;
        if (primed && tcpu_percent(&last[i], &r[i], &percent)) {
            key_bus_cpu(i, percent);
        }
        last[i] = r[i];
    }
    primed = true;
}

bool medianav_key_in_use(void)
{
    bool mounted, suspended;
    key_usb_state(&mounted, &suspended);
    return tu_key_in_use(mounted, suspended);
}

bool medianav_key_bridge_requested(void)
{
    return atomic_load(&s_bridge);
}

void medianav_key_park(void)
{
    key_usb_detach();
}

size_t medianav_key_status_json(char *out, size_t size)
{
    out[0] = '\0';
    if (!s_key) {
        return 0;
    }
    static probe_stats st; /* network task only */
    key_usb_stats(&st);
    probe_link link;
    key_bus_snapshot(&link);
    probe_values values;
    key_bus_values(&values);
    int n = snprintf(out, size,
                     ",\"key\":{\"mounts\":%" PRIu32 ",\"suspends\":%" PRIu32 ",\"reads\":%" PRIu32
                     ",\"late\":%" PRIu32 ",\"interval_max_ms\":%" PRIu32 ",\"saves\":%" PRIu32
                     ",\"save_max_ms\":%" PRIu32 ",\"packets\":%" PRIu32 ",\"lost_packets\":%" PRIu32
                     ",\"queue_full\":%" PRIu32 ",\"frames\":%" PRIu32 ",\"records\":%" PRIu32
                     ",\"formula_errors\":%" PRIu32 ",\"selftest_bad\":%" PRIu32 ",\"stack_free\":%" PRIu32
                     ",\"psram_free\":%u,\"psram_min\":%u}",
                     st.mounts, st.suspends, st.reads, st.late,
                     st.interval_max_ms, st.saves, st.save_max_ms, link.packets, link.lost_packets, link.queue_full,
                     values.frames, values.records, values.formula_errors, values.formats_bad + values.numbers_bad,
                     values.stack_free, (unsigned)board_ram_psram().free,
                     (unsigned)board_ram_psram().min);
    if (n <= 0 || (size_t)n >= size) {
        out[0] = '\0';
        return 0;
    }
    return (size_t)n;
}
