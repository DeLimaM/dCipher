/* Access to the tailnet for the live view: the only part of the firmware that knows MicroLink. */
#pragma once

#include <stdbool.h>
#include <stdint.h>

/* False if the firmware was built without the Tailscale components. */
bool tailnet_available(void);
/* To call with Wi-Fi connected. Waits for registration, then the tunnel to the NAS (`url`: http://<ip>:<port>), each
 * within `timeout_ms`. The board joins the relay kept in NVS; the NAS on another one, the board keeps the NAS's and,
 * if the tunnel failed, starts again once on it (tn_relay_follow). */
bool tailnet_start(const char *auth_key, const char *url, uint32_t timeout_ms);
/* Relay (DERP region) of the last start, 0 before the first one or without Tailscale. */
uint16_t tailnet_relay(void);
/* Restarts the tunnel to the NAS: a plain socket does not, it fails as long as the tunnel is not up. */
bool tailnet_wake(const char *url);
/* Why tailnet_start failed: the board's only status feedback is `last_error`, on the NAS. */
const char *tailnet_error(void);
void tailnet_stop(void);
