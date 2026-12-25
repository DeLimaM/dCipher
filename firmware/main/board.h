/* The MeatPi WiCAN Pro (schematic v1.51, page 3/3, and wican-fw v4.52p hw_config.h): TWAI TX/RX = GPIO2/1, TJA1044
 * transceiver put in standby by STB (GPIO38), OBD chip on the same bus held in reset (GPIO41), USB-C routed by a
 * PI3USB102E (GPIO11), RGB LED behind an AW2023 on I2C.
 *
 * The rest of the firmware only knows the hardware through this header, grouped by domain below; the pins are private
 * to its implementation (board_pins.h, board*.c).
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "slcan.h"
#include "tcarchive.h"
#include "tripcore.h"
#include "tripcpu.h"
#include "tripnet.h"

/* Very first call in app_main: TX recessive, transceiver in standby, OBD chip in reset, no 5 V on the USB-C, USB-C to
 * the ESP32 (after the rescue window of a cold boot) with D+ and D- held low: no device seen yet. */
void board_early_init(void);
/* The native USB to the slcan bridge (USB-Serial-JTAG): the computer sees it. */
void board_usb_bridge(void);
/* After the MediaNav key took the native USB (OTG controller), never before: the USB-Serial-JTAG's hold on the pulls
 * released. */
void board_usb_key(void);
/* TWAI TX GPIO taken back as a plain GPIO driven high (recessive): boot, listen-only, after closing. */
void board_can_tx_recessive(void);
/* Transceiver active (true) or in standby, with no effect on the line (false). */
void board_transceiver(bool active);
/* Asleep, transceiver in standby: the TWAI RX pin taken back as a GPIO, which wakes the light sleep when the
 * transceiver flags bus activity (RXD low). Returns whether RXD is high, i.e. no activity flagged yet; armed only
 * then, and only if `enable`. */
bool board_can_wake_arm(bool enable);
void board_led_init(void);
/* Levels from 0 to 255. */
void board_led_rgb(uint8_t r, uint8_t g, uint8_t b);

/* Sleep, after wican-fw v4.52p. */
/* Battery voltage rounded to a tenth (ts_battery_mv), false if the measurement fails. */
bool board_battery_mv(uint32_t *mv);
/* OBD chip put to sleep as in wican-fw: reset pulse, STSLEEP0 on UART1, POWER DOWN at 0, pins held. Returns the time
 * it took to fall asleep after STSLEEP0, in ms; -1 if it does not fall asleep (no "OK", state pin stayed at 0): it is
 * then put back in reset. */
int board_obd_chip_sleep(void);
/* OBD chip asleep: state pin at 1 (0: running, or held in reset). */
bool board_obd_chip_asleep(void);
/* Answer to STSLEEP0 from the last board_obd_chip_sleep, made printable. */
void board_obd_chip_last(char *rsp, size_t size);
/* OBD chip put back in reset (NRST at 0): fallback when it does not fall asleep. */
void board_obd_chip_reset(void);
/* XO, diagnostics, nothing on the CAN bus: state pin when leaving reset, banner, answers to ATI, VTVERS and STSLCS
 * (chip sleep settings) at 2 Mbit/s, then the sleep sequence with the board awake (falling asleep, state 5 s later,
 * ATI with no answer expected, second sleep request) and back to reset. About ten seconds. */
size_t board_obd_chip_probe(char *out, size_t size);

/* ------------------------------------------------------------------------------------ settings memory (NVS) ---- */
/* Values kept across boots, by namespace and key. Every write is committed before returning. */

/* Once at boot, before any other settings call: the memory erased if its format changed. */
void board_settings_init(void);
/* Whether namespace `ns` holds anything (never written: false). */
bool board_settings_exist(const char *ns);
/* String `key`; empty string if absent or longer than `size`. */
void board_settings_get_str(const char *ns, const char *key, char *out, size_t size);
bool board_settings_get_u8(const char *ns, const char *key, uint8_t *value);
bool board_settings_get_u16(const char *ns, const char *key, uint16_t *value);
bool board_settings_set_u16(const char *ns, const char *key, uint16_t value);
/* `*len`: room in `out` on the way in, length read on the way out. */
bool board_settings_get_blob(const char *ns, const char *key, void *out, size_t *len);
bool board_settings_set_blob(const char *ns, const char *key, const void *data, size_t len);

/* ------------------------------------------------------------------------------------------- clock and system ---- */

/* Time since boot. */
uint64_t board_now_ms(void);
uint32_t board_random(void);
/* PROJECT_VER of firmware/CMakeLists.txt, read from the running image. */
const char *board_firmware_version(void);
/* Restarts the board now: never returns. */
void board_restart(void);
/* Reason for this boot, in the order of ESP-IDF's esp_reset_reason_t (tn_reset_name). */
int board_reset_reason(void);
/* The crash that caused this boot (cause and call stack, kept by the wrapped panic handler in RTC memory): true and
 * *crash filled the first time after it, false otherwise. */
bool board_crash_take(tn_crash_t *crash);
/* One light sleep of `ms`, CPU halted; *bus: ended early by the bus activity board_can_wake_arm watches. */
void board_nap(uint32_t ms, bool *bus);

/* --------------------------------------------------------------------------------------------------- memory ---- */

typedef struct {
    uint32_t free, min, largest; /* bytes free now, lowest since boot (or since board_ram_watch), largest block */
} board_ram_t;
/* Called on every allocation refused, from any task, possibly with the flash cache off: IRAM only. */
typedef void (*board_ram_refused_t)(size_t size, uint32_t caps, const char *function_name);

/* PSRAM, for buffers that no DMA and no flash-cache-off code touches. NULL if none left. */
void *board_psram_alloc(size_t size);
void *board_psram_calloc(size_t n, size_t size);
/* `len` bytes of `in` compressed into a zlib stream (RFC 1950) in `out`: its size, 0 if it would not fit in `cap` or
 * the compressor got no memory. Uses the ROM's compressor, its state in PSRAM: one task at a time. */
size_t board_deflate(const void *in, size_t len, void *out, size_t cap);
/* Internal RAM, where Wi-Fi, lwIP and mbedTLS live. */
board_ram_t board_ram_internal(void);
/* PSRAM (`largest` not read: 0). */
board_ram_t board_ram_psram(void);
void board_ram_on_refused(board_ram_refused_t callback);
/* While on, the internal RAM's `min` is the lowest since the call that turned it on. */
void board_ram_watch(bool on);

/* ------------------------------------------------------------------------------------------------ CPU load ---- */

typedef void (*board_cpu_reading_fn)(const tcpu_reading_t r[TCPU_CORES]);
/* Calls `on_reading` once a second (esp_timer task) with a reading of both cores; a reading that fails, or missed in
 * a light sleep, is skipped. */
void board_cpu_start(board_cpu_reading_fn on_reading);

/* --------------------------------------------------------------------------------------------------- CAN bus ---- */
/* The TWAI controller (board_can.c), shared by the slcan bridge (main.c) and the standalone recorder (auto_mode.c).
 * Only one of them uses it, chosen at boot: never both at once. */

typedef struct {
    slcan_frame_t frame;
    uint16_t ts_ms;
} board_can_rx_t;

/* Once at boot, before anything else: the reception queue. */
void board_can_init(void);
bool board_can_open(slcan_mode_t mode);
void board_can_close(void);
/* Goes through slcan_tx_allowed (read-only), whoever the caller is. */
bool board_can_transmit(const slcan_frame_t *f);
/* The one exception: the press of the Stop & Start button made from the frame `received` (ss_press_allowed), at most
 * once per SS_MIN_GAP_MS. The bridge never calls it. */
bool board_can_press_stopstart(const tc_frame_t *f, const tc_frame_t *received);
void board_can_retry_pending(void);
QueueHandle_t board_can_rx_queue(void);
bool board_can_error_active(void);
bool board_can_bus_off(void);
uint32_t board_can_rx_dropped(void);
/* Frames received since boot (wraps around): compared between two readings, it tells whether the bus talks. */
uint32_t board_can_rx_count(void);
/* slcan F flags: latched since the last call (then cleared), plus the current error state. */
uint8_t board_can_status_flags(void);
/* Latches an slcan flag for the next board_can_status_flags (callable from an interrupt). */
void board_can_latch_flag(uint8_t flag);

/* ------------------------------------------------------------------------------------------- archive storage ---- */
/* The two places the whole-bus archive can live (archive.c), as devices of tcarchive.h. */

/* The microSD reader, once per boot: *detect, the card-detect pin's level; false if no card answers (*dev untouched). */
bool board_sd_open(ta_dev_t *dev, int *detect);
/* Size of the card board_sd_open found, in MiB (0 before). */
uint32_t board_sd_mb(void);
/* The internal flash's "trips" partition; false if the partition table has none. */
bool board_flash_open(ta_dev_t *dev);

/* --------------------------------------------------------------------------------------------------- network ---- */
/* Wi-Fi station (board_net.c), the tunnel to the NAS through the tailnet (board_tunnel.c, the only part of the
 * firmware that knows MicroLink), and HTTP requests to the NAS over it (board_net.c). */

void board_wifi_start(void);
void board_wifi_stop(void);
/* Visible networks into aps[0..max), with their signal; -1 if the scan failed. */
int board_wifi_scan(tn_ap_t *aps, size_t max);
/* Scan for `ssid` alone (an iPhone may only answer a probe request that names it): whether it answered. */
bool board_wifi_probe(const char *ssid);
/* Joins the network and waits for an address, `timeout_ms` at most. */
bool board_wifi_connect(const char *ssid, const char *pass, uint32_t timeout_ms);
/* The network joined by the last board_wifi_connect dropped since. */
bool board_wifi_lost(void);
void board_wifi_disconnect(void);
/* Signal of the network joined, dBm; 0 if none. */
int board_wifi_rssi(void);

/* To call with Wi-Fi connected. Waits for registration, then the tunnel to the NAS (`url`: http://<ip>:<port>), each
 * within `timeout_ms`. The board joins the relay kept in NVS; the NAS on another one, the board keeps the NAS's and,
 * if the tunnel failed, starts again once on it (tn_relay_follow). */
bool board_tunnel_start(const char *auth_key, const char *url, uint32_t timeout_ms);
/* Relay (DERP region) of the last start, 0 before the first one. */
uint16_t board_tunnel_relay(void);
/* Restarts the tunnel to the NAS: a plain socket does not, it fails as long as the tunnel is not up. */
bool board_tunnel_wake(const char *url);
/* Why board_tunnel_start failed: the board's only status feedback is `last_error`, on the NAS. */
const char *board_tunnel_error(void);
void board_tunnel_stop(void);

/* A request to the NAS, made by board_http_new, then sent by one of the calls that end it (board_http_get_text,
 * _get_ok, _put, _post), or read as a stream (board_http_stream ... board_http_end). */
typedef struct board_http board_http_t;
typedef enum { BOARD_HTTP_GET, BOARD_HTTP_PUT, BOARD_HTTP_POST } board_http_method_t;
/* Failures of a request with no HTTP status. */
enum { BOARD_HTTP_NOT_REACHED = -1, BOARD_HTTP_BODY_CUT = -2, BOARD_HTTP_NO_ANSWER = -3 };

/* `url` with the board's `token` (Authorization: Bearer), 15 s timeout; NULL if it cannot be made. */
board_http_t *board_http_new(const char *url, board_http_method_t method, const char *token);
void board_http_set_timeout(board_http_t *h, uint32_t ms);
void board_http_set_header(board_http_t *h, const char *name, const char *value);
/* GET of a short text: HTTP status (BOARD_HTTP_NOT_REACHED if none). *len: the body's length if it fit in `out` and
 * arrived whole (status 200 only), -1 otherwise. Ends the request. */
int board_http_get_text(board_http_t *h, char *out, size_t size, int *len);
/* GET: whether the answer is 200; `out` (NUL-terminated, `size` - 1 bytes at most) holds the start of its body, empty
 * if none. Ends the request. */
bool board_http_get_ok(board_http_t *h, char *out, size_t size);
/* PUT of `body` in one write: the HTTP status and the start of the answer in `reply` (NUL-terminated by the caller),
 * or the step that failed (BOARD_HTTP_NOT_REACHED, _BODY_CUT, _NO_ANSWER). Ends the request. */
int board_http_put(board_http_t *h, const void *body, size_t len, char *reply, size_t size);
/* POST of `body`: the HTTP status, BOARD_HTTP_NOT_REACHED if the request did not complete; the start of the answer
 * in `reply` (`size` bytes at most, terminator included). Ends the request. */
int board_http_post(board_http_t *h, const char *content_type, const char *body, size_t len, char *reply, size_t size);
/* GET to read as it comes: the body's length from the headers, -1 if the NAS was not reached. Then board_http_status,
 * board_http_read (bytes read, <= 0: no more), and board_http_end in every case. */
int64_t board_http_stream(board_http_t *h);
int board_http_status(board_http_t *h);
int board_http_read(board_http_t *h, void *buf, size_t size);
void board_http_end(board_http_t *h);

/* ------------------------------------------------------------------------------------------ firmware update ---- */
/* The two application slots (board_ota.c): an image is written into the one not running, checked (signature
 * included: only an image signed with the running one's key), then booted; the bootloader rolls back an image that
 * restarts before board_ota_confirm. */

/* The running image booted after an update and is not confirmed yet. */
bool board_ota_pending(void);
/* Version of the image the bootloader rolled back, if a slot holds one: true and `version` filled. */
bool board_ota_rejected(char *version, size_t size);
/* The running image is kept from now on. */
bool board_ota_confirm(void);
/* The slot the next image goes to, and its size; false if there is none. Before board_ota_begin. */
bool board_ota_slot(size_t *size);
/* Erases the slot (seconds) for an image of `image_size` bytes, then board_ota_write as it arrives, and board_ota_end
 * (or board_ota_abort). */
bool board_ota_begin(size_t image_size);
bool board_ota_write(const void *buf, size_t len);
void board_ota_abort(void);
/* Whether the whole image is valid and signed with the running image's key. */
bool board_ota_end(void);
/* The next boot runs the slot just written. */
bool board_ota_boot_next(void);

/* ------------------------------------------------------------------------------------------ USB serial port ---- */
/* The native USB as the slcan bridge's serial port (board_usb.c), after board_usb_bridge. */

/* Driver installed, its reception interrupt off: the bridge reads the FIFO itself (board_usb_serial_read_fifo), and
 * the host is held back (NAK) while it does not. */
void board_usb_serial_start(void);
/* Bytes the driver received before its interrupt was turned off; 0 once none is left. */
int board_usb_serial_read_buffered(void *buf, size_t size);
/* Bytes waiting in the hardware FIFO, read now; 0 if none. */
size_t board_usb_serial_read_fifo(void *buf, size_t size);
/* Bytes queued, within `timeout_ms`. */
int board_usb_serial_write(const void *buf, size_t len, uint32_t timeout_ms);
/* A host reads the port (start-of-frame packets seen lately). */
bool board_usb_serial_connected(void);
