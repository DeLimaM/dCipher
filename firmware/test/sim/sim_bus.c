/*
 * The TWAI controller and the car's bus: a replay of frames, each delivered at its time through the reception
 * callback board_can.c registers, as the driver's interrupt does. Times are the world's (sim_kernel.h): a boot after
 * the first starts with the first frame after its own time. Checks what the rules require of the controller:
 * 500 kbit/s exactly, no TX pin and no transmission in listen-only mode. Nobody on the bus answers: a transmission
 * aborts the run, unless a log of transmissions was asked for (sim_bus_tx_log), where each one is kept, or an engine
 * computer sits on the bus (sim_bus_ecu): it answers each request to 0x7E0 from 0x7E8, a few milliseconds later, but
 * one PID it does not support, and nothing at all over a window. The driver can also refuse transmissions over a window
 * (sim_bus_tx_refuse), as when no transmission slot frees up; the bus can lose them (sim_bus_tx_lose), the arbitration
 * won by the car's frames each time; and the controller can see errors enough to change state (sim_bus_errors).
 *
 * With sim_bus_stop_start, the engine computer also holds the Stop & Start state: on at each ignition, toggled by each
 * press it reads. Like the car's, it reads the last 0x4AC received, the car's or the board's, once per cycle, a few
 * milliseconds before its own 0x41A, and answers in the next one: a press overwritten before that moment is never seen.
 * The replayed 0x41A and 0x41D then carry the state, whatever the replay says.
 */
#include <stdio.h>
#include <string.h>

#include "sim_hw.h"
#include "sim_idf.h"
#include "sim_kernel.h"

#define RECORD_SIZE 18u
#define APB_HZ 80000000u
#define BITRATE 500000u

struct twai_node_base {
    bool created, enabled, listen_only;
    uint32_t ts_hz;
    twai_event_callbacks_t cbs;
    void *user;
};

static struct twai_node_base g_node;
static sim_frame_t *g_frames;
static size_t g_count, g_pos;
static const sim_frame_t *g_pending; /* frame being received, for twai_node_receive_from_isr */
static sim_bus_stats_t g_stats;
static FILE *g_tx_log; /* transmissions accepted and kept here; none allowed without it or an engine computer */
#define ECU_REQUEST_ID 0x7E0u
#define ECU_ANSWER_ID 0x7E8u
#define ECU_ANSWER_MS 5u
static struct {
    bool on;
    uint8_t unsupported_pid;
    uint64_t mute_from_us, mute_to_us;
    bool pending;
    uint64_t at_us;
    sim_frame_t answer;
} g_ecu;
static uint64_t g_refuse_from_us, g_refuse_to_us;
static uint64_t g_lose_from_us, g_lose_to_us;
static struct {
    uint64_t at_us;
    twai_error_state_t state;
} g_errors[2]; /* changes of the controller's state, in time order */
static size_t g_nerrors, g_errors_pos;
#define SS_READ_MS 5u /* before 0x41A */
static struct {
    bool on, deaf;
    bool off, shown;        /* the state, and what the last 0x41A said of it */
    bool held, held_before; /* the button in the last 0x4AC received, and in the one before */
    uint32_t held_ms;       /* when the last one came */
    bool pressed;           /* the button at the last reading */
} g_ss;
#define MAX_RUNS 64
static struct {
    size_t first, last;
} g_runs[MAX_RUNS]; /* replay indices delivered during this boot, as runs of consecutive frames */
static size_t g_nruns;

static void note_delivered(size_t i)
{
    if (g_nruns > 0 && g_runs[g_nruns - 1].last + 1 == i) {
        g_runs[g_nruns - 1].last = i;
    } else if (g_nruns < MAX_RUNS) {
        g_runs[g_nruns].first = g_runs[g_nruns].last = i;
        g_nruns++;
    } else {
        sim_fail("more than %d runs of delivered frames", MAX_RUNS);
    }
}

static uint64_t replay_next_us(void)
{
    return g_pos < g_count ? (uint64_t)g_frames[g_pos].t_ms * 1000u : UINT64_MAX;
}

static uint64_t ecu_next_us(void)
{
    return g_ecu.pending ? g_ecu.at_us : UINT64_MAX;
}

static uint64_t bus_next_us(void *ctx)
{
    (void)ctx;
    return replay_next_us() < ecu_next_us() ? replay_next_us() : ecu_next_us();
}

/* A 0x4AC on the bus, the car's or the board's. */
static void ss_button(const uint8_t *data, uint32_t t_ms)
{
    g_ss.held_before = g_ss.held;
    g_ss.held = (data[3] & 0x30) == 0x10;
    g_ss.held_ms = t_ms;
}

/* The engine computer's cycle, at its 0x41A: what it says was decided at the previous one. */
static void ss_cycle(uint32_t t_ms)
{
    g_ss.shown = g_ss.off;
    bool pressed = g_ss.held_ms + SS_READ_MS <= t_ms ? g_ss.held : g_ss.held_before;
    if (pressed && !g_ss.pressed) {
        g_ss.off = !g_ss.off;
    }
    g_ss.pressed = pressed;
}

/* The frame as the car sends it: the engine computer's state written into its own frames. */
static sim_frame_t ss_live(const sim_frame_t *f)
{
    sim_frame_t out = *f;
    if (g_ss.on) {
        if (f->id == 0x350 && (f->data[0] & 0x0F) <= 4) {
            g_ss.off = false; /* ignition off */
        } else if (f->id == 0x4AC) {
            ss_button(f->data, f->t_ms);
        } else if (f->id == 0x41A) {
            ss_cycle(f->t_ms);
            out.data[0] = (uint8_t)((f->data[0] & ~0x04) | (g_ss.shown ? 0x04 : 0));
        } else if (f->id == 0x41D) {
            out.data[0] = (uint8_t)((f->data[0] & ~0x03) | (g_ss.shown ? 2 : 1));
        }
    }
    return out;
}

void sim_bus_stop_start(bool deaf)
{
    g_ss.on = true;
    g_ss.deaf = deaf;
}

/* True if the controller was open to receive it. */
static bool deliver(const sim_frame_t *f)
{
    if (!g_node.enabled || g_node.cbs.on_rx_done == NULL) {
        return false;
    }
    twai_rx_done_event_data_t edata = {0};
    g_pending = f;
    g_node.cbs.on_rx_done(&g_node, &edata, g_node.user);
    g_pending = NULL;
    return true;
}

/* Replayed frames and the engine computer's answer, in time order. */
static void bus_fire(void *ctx, uint64_t now_us)
{
    (void)ctx;
    while (bus_next_us(NULL) <= now_us) {
        if (ecu_next_us() < replay_next_us()) {
            g_ecu.pending = false;
            if (deliver(&g_ecu.answer)) {
                g_stats.answered++;
            }
        } else {
            sim_frame_t f = ss_live(&g_frames[g_pos++]);
            if (deliver(&f)) {
                g_stats.delivered++;
                note_delivered(g_pos - 1);
            } else {
                g_stats.missed++;
            }
        }
    }
}

/* The engine computer's answer to a request of the read-only services, as a single frame padded like the car's. */
static void ecu_request(const twai_frame_t *frame)
{
    uint64_t now_us = sim_now_us();
    const uint8_t *d = frame->buffer;
    if (frame->header.id != ECU_REQUEST_ID || frame->buffer_len < 3 ||
        (now_us >= g_ecu.mute_from_us && now_us < g_ecu.mute_to_us)) {
        return;
    }
    sim_frame_t a = {.t_ms = (uint32_t)(now_us / 1000u) + ECU_ANSWER_MS, .id = ECU_ANSWER_ID, .dlc = 8};
    memset(a.data, 0x55, sizeof(a.data));
    uint8_t value = (uint8_t)(now_us / 100000u); /* changes over the trip */
    if (d[1] == 0x01 && d[2] != g_ecu.unsupported_pid) {
        memcpy(a.data, (uint8_t[]){0x04, 0x41, d[2], value, value}, 5);
    } else if (d[1] == 0x22 && frame->buffer_len >= 4) {
        memcpy(a.data, (uint8_t[]){0x05, 0x62, d[2], d[3], value, value}, 6);
    } else {
        return;
    }
    g_ecu.answer = a;
    g_ecu.at_us = (uint64_t)a.t_ms * 1000u;
    g_ecu.pending = true;
}

void sim_bus_ecu(uint64_t mute_from_ms, uint64_t mute_to_ms, uint8_t unsupported_pid)
{
    g_ecu.on = true;
    g_ecu.unsupported_pid = unsupported_pid;
    g_ecu.mute_from_us = mute_from_ms * 1000u;
    g_ecu.mute_to_us = mute_to_ms * 1000u;
}

void sim_bus_tx_refuse(uint64_t from_ms, uint64_t to_ms)
{
    g_refuse_from_us = from_ms * 1000u;
    g_refuse_to_us = to_ms * 1000u;
}

void sim_bus_tx_lose(uint64_t from_ms, uint64_t to_ms)
{
    g_lose_from_us = from_ms * 1000u;
    g_lose_to_us = to_ms * 1000u;
}

static uint64_t errors_next_us(void *ctx)
{
    (void)ctx;
    return g_errors_pos < g_nerrors ? g_errors[g_errors_pos].at_us : UINT64_MAX;
}

static void errors_fire(void *ctx, uint64_t now_us)
{
    while (errors_next_us(ctx) <= now_us) {
        twai_error_state_t state = g_errors[g_errors_pos++].state;
        if (!g_node.enabled) {
            continue; /* a controller that is closed sees nothing */
        }
        if (state != TWAI_ERROR_ACTIVE && g_node.cbs.on_error != NULL) {
            twai_error_event_data_t error = {.err_flags.bit_err = 1};
            g_node.cbs.on_error(&g_node, &error, g_node.user);
        }
        if (g_node.cbs.on_state_change != NULL) {
            twai_state_change_event_data_t change = {.new_sta = state};
            g_node.cbs.on_state_change(&g_node, &change, g_node.user);
        }
    }
}

void sim_bus_errors(uint64_t from_ms, uint64_t to_ms)
{
    bool ends = to_ms > 0;
    g_errors[0].at_us = from_ms * 1000u;
    g_errors[0].state = ends ? TWAI_ERROR_PASSIVE : TWAI_ERROR_BUS_OFF;
    g_errors[1].at_us = to_ms * 1000u;
    g_errors[1].state = TWAI_ERROR_ACTIVE;
    g_nerrors = ends ? 2 : 1;
    sim_kernel_add_irq(&(sim_irq_t){.next_us = errors_next_us, .fire = errors_fire});
}

void sim_bus_load(const char *path)
{
    FILE *fp = fopen(path, "rb");
    if (fp == NULL) {
        sim_fail("replay %s not found", path);
    }
    uint8_t rec[RECORD_SIZE];
    size_t cap = 0;
    uint32_t last = 0;
    while (fread(rec, 1, RECORD_SIZE, fp) == RECORD_SIZE) {
        if (g_count == cap) {
            cap = cap ? cap * 2 : 4096;
            g_frames = realloc(g_frames, cap * sizeof(*g_frames));
            if (g_frames == NULL) {
                sim_fail("replay too big");
            }
        }
        sim_frame_t *f = &g_frames[g_count++];
        f->t_ms = (uint32_t)rec[0] | (uint32_t)rec[1] << 8 | (uint32_t)rec[2] << 16 | (uint32_t)rec[3] << 24;
        f->id = (uint32_t)rec[4] | (uint32_t)rec[5] << 8 | (uint32_t)rec[6] << 16 | (uint32_t)rec[7] << 24;
        f->ext = rec[8] & 1u;
        f->rtr = rec[8] & 2u;
        f->dlc = rec[9];
        memcpy(f->data, rec + 10, 8);
        if (f->t_ms < last || f->dlc > 8) {
            sim_fail("replay record %zu: time goes back or dlc %u", g_count, f->dlc);
        }
        last = f->t_ms;
    }
    fclose(fp);
    g_stats.frames = g_count;
    while (g_pos < g_count && sim_now_us() > 0 && (uint64_t)g_frames[g_pos].t_ms * 1000u <= sim_now_us()) {
        g_pos++; /* on the bus before this boot, or the one that woke the board: earlier boots saw them, or nobody */
    }
    sim_kernel_add_irq(&(sim_irq_t){.next_us = bus_next_us, .fire = bus_fire});
}

bool sim_bus_done(void)
{
    return g_pos == g_count && !g_ecu.pending;
}

sim_bus_stats_t sim_bus_stats(void)
{
    return g_stats;
}

uint32_t sim_bus_last_ms(void)
{
    return g_count > 0 ? g_frames[g_count - 1].t_ms : 0;
}

uint64_t sim_bus_next_us(void)
{
    return bus_next_us(NULL);
}

void sim_bus_delivered(char *out, size_t size)
{
    size_t used = 0;
    out[0] = '\0';
    for (size_t i = 0; i < g_nruns && used < size; i++) {
        int n = snprintf(out + used, size - used, "%s%zu-%zu", i > 0 ? "," : "", g_runs[i].first, g_runs[i].last);
        if (n < 0 || (size_t)n >= size - used) {
            sim_fail("delivered runs do not fit");
        }
        used += (size_t)n;
    }
}

/* ------------------------------------------------------------------------------------------- driver ---- */

esp_err_t twai_new_node_onchip(const twai_onchip_node_config_t *cfg, twai_node_handle_t *node_ret)
{
    if (g_node.created) {
        sim_fail("second TWAI node");
    }
    if (cfg->bit_timing.bitrate != BITRATE) {
        sim_fail("bus opened at %u bit/s", (unsigned)cfg->bit_timing.bitrate);
    }
    if (cfg->flags.enable_listen_only && cfg->io_cfg.tx != GPIO_NUM_NC) {
        sim_fail("listen-only with a TX pin");
    }
    memset(&g_node, 0, sizeof(g_node));
    g_node.created = true;
    g_node.listen_only = cfg->flags.enable_listen_only;
    g_node.ts_hz = cfg->timestamp_resolution_hz;
    *node_ret = &g_node;
    return ESP_OK;
}

esp_err_t twai_node_reconfig_timing(twai_node_handle_t node, const twai_timing_advanced_config_t *bit_timing,
                                    const twai_timing_advanced_config_t *data_timing)
{
    (void)node;
    (void)data_timing;
    uint32_t quanta = 1u + bit_timing->prop_seg + bit_timing->tseg_1 + bit_timing->tseg_2;
    if (bit_timing->brp == 0 || APB_HZ / (bit_timing->brp * quanta) != BITRATE) {
        sim_fail("bit timing does not give 500 kbit/s");
    }
    return ESP_OK;
}

esp_err_t twai_node_register_event_callbacks(twai_node_handle_t node, const twai_event_callbacks_t *cbs,
                                             void *user_data)
{
    node->cbs = *cbs;
    node->user = user_data;
    return ESP_OK;
}

esp_err_t twai_node_enable(twai_node_handle_t node)
{
    node->enabled = true;
    return ESP_OK;
}

esp_err_t twai_node_disable(twai_node_handle_t node)
{
    node->enabled = false;
    return ESP_OK;
}

esp_err_t twai_node_delete(twai_node_handle_t node)
{
    memset(node, 0, sizeof(*node));
    return ESP_OK;
}

esp_err_t twai_node_transmit(twai_node_handle_t node, const twai_frame_t *frame, int timeout_ms)
{
    (void)timeout_ms;
    if (node->listen_only) {
        sim_fail("transmission in listen-only mode");
    }
    if (g_tx_log == NULL && !g_ecu.on) {
        sim_fail("transmission: the simulated bus does not answer requests");
    }
    if (sim_now_us() >= g_refuse_from_us && sim_now_us() < g_refuse_to_us) {
        g_stats.refused++;
        return ESP_ERR_TIMEOUT; /* no transmission slot */
    }
    if (g_nerrors == 1 && g_errors_pos == 1) {
        sim_fail("transmission with the controller off the bus");
    }
    if (sim_now_us() >= g_lose_from_us && sim_now_us() < g_lose_to_us) {
        g_stats.lost++;
        twai_error_event_data_t error = {.err_flags.arb_lost = 1};
        node->cbs.on_error(node, &error, node->user);
        twai_tx_done_event_data_t done = {.is_tx_success = false, .done_tx_frame = frame};
        node->cbs.on_tx_done(node, &done, node->user);
        return ESP_OK;
    }
    g_stats.transmitted++;
    if (g_tx_log != NULL) {
        char data[17] = "";
        for (size_t i = 0; i < frame->buffer_len && i < 8; i++) {
            snprintf(data + 2 * i, 3, "%02X", frame->buffer[i]);
        }
        fprintf(g_tx_log, "%llu %03X %s\n", (unsigned long long)(sim_now_us() / 1000u), (unsigned)frame->header.id,
                data);
        fflush(g_tx_log);
    }
    if (g_ecu.on) {
        ecu_request(frame);
    }
    if (g_ss.on && !g_ss.deaf && frame->header.id == 0x4AC) {
        ss_button(frame->buffer, (uint32_t)(sim_now_us() / 1000u));
    }
    if (node->cbs.on_tx_done != NULL) {
        twai_tx_done_event_data_t done = {.is_tx_success = true, .done_tx_frame = frame};
        node->cbs.on_tx_done(node, &done, node->user); /* sent at once */
    }
    return ESP_OK;
}

void sim_bus_tx_log(const char *path)
{
    g_tx_log = fopen(path, "a");
    if (g_tx_log == NULL) {
        sim_fail("cannot open %s", path);
    }
}

esp_err_t twai_node_receive_from_isr(twai_node_handle_t node, twai_frame_t *rx)
{
    if (g_pending == NULL) {
        return ESP_ERR_INVALID_STATE;
    }
    rx->header.id = g_pending->id;
    rx->header.ide = g_pending->ext;
    rx->header.rtr = g_pending->rtr;
    rx->header.dlc = g_pending->dlc;
    rx->header.timestamp = (uint64_t)g_pending->t_ms * node->ts_hz / 1000u;
    size_t n = g_pending->rtr ? 0 : g_pending->dlc;
    memcpy(rx->buffer, g_pending->data, n < rx->buffer_len ? n : rx->buffer_len);
    return ESP_OK;
}
