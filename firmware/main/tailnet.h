/* Accès au tailnet pour le direct : seule partie du firmware qui connaît MicroLink. */
#pragma once

#include <stdbool.h>
#include <stdint.h>

/* Faux si le firmware a été construit sans les composants Tailscale. */
bool tailnet_available(void);
/* À appeler Wi-Fi connecté. Attend l'inscription, puis le tunnel vers le NAS (`url` : http://<ip>:<port>). */
bool tailnet_start(const char *auth_key, const char *url, uint32_t timeout_ms);
/* Relance le tunnel vers le NAS : une socket ordinaire ne le fait pas, elle échoue tant qu'il n'est pas monté. */
bool tailnet_wake(const char *url);
/* Pourquoi tailnet_start a échoué : le seul retour d'état de la carte est `last_error`, sur le NAS. */
const char *tailnet_error(void);
void tailnet_stop(void);
