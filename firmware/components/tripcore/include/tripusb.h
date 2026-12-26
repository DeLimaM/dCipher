/*
 * The WiCAN's native USB, in plain C (also built on the host): one PHY behind the USB-C connector, two uses chosen at
 * boot and never mixed.
 * - Key (every boot by default): the MediaNav's USB key (components/key) on the OTG controller, the recorder running.
 * - slcan bridge: on the USB-Serial-JTAG, for the laptop (reading the bus, flashing). The laptop asks for it with a
 *   vendor request on the key's control endpoint (tu_bridge_request); once the request is acknowledged, the board
 *   closes the capture, marks its RTC memory and restarts. The mark counts for that one boot (tu_boot_mode). The
 *   bridge gives the board back to the key when the computer leaves (tn_host_gone_due, tripnet.h).
 * The head unit only sends standard and mass storage requests: no request of its own can restart the board.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

/* RTC word written before the restart into the bridge: RTC memory survives a software reset, not a power cut, whose
 * arbitrary content must not pick the bridge. */
#define TU_BRIDGE_MARK 0x42524447u /* "BRDG" */

/* The vendor request: host to device, vendor type, the device as recipient, no data stage. */
#define TU_REQUEST_TYPE 0x40u
#define TU_REQUEST_BRIDGE 0x42u /* 'B' */
#define TU_BRIDGE_VALUE 0xDC1Fu /* wValue: nothing sent by mistake matches it */

typedef enum { TU_KEY, TU_BRIDGE } tu_mode_t;

/* The use of this boot, from the RTC word as found (the caller clears it right after). */
tu_mode_t tu_boot_mode(uint32_t mark);

/* A vendor request (setup packet fields) that asks for the bridge; any other is refused (stalled). */
bool tu_bridge_request(uint8_t request_type, uint8_t request, uint16_t value, uint16_t index, uint16_t length);

/* The key is in use by a host: configured and not suspended. The head unit turned off cuts its port's power: the bus
 * goes idle and the key sees a suspend, the WiCAN having no VBUS sensing. A charger never configures it. */
bool tu_key_in_use(bool mounted, bool suspended);
