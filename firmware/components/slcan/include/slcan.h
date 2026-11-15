/*
 * Protocole slcan (Lawicel) — cœur indépendant du matériel.
 *
 * Aucune dépendance ESP-IDF : ce module se compile aussi sur le laptop
 * (firmware/test/host). La couche matérielle (TWAI, USB) est injectée par
 * slcan_hal_t.
 *
 * Écarts volontaires par rapport à Lawicel :
 *  - seul S6 (500 kbit/s) est accepté : le bus de la voiture est à 500 kbit/s
 *    exactement, toute autre vitesse serait une erreur dangereuse ;
 *  - commande non standard « Y » : ouverture en auto-test TWAI (émission sans
 *    ACK + réception de ses propres trames), pour le banc sans voiture ;
 *  - garde « lecture seule » : seules les requêtes de diagnostic de la liste
 *    blanche peuvent être émises (voir slcan_tx_allowed).
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define SLCAN_BITRATE 500000u
/* "T" + 8 id + 1 dlc + 16 données + 4 horodatage = 30, + marge */
#define SLCAN_MAX_LINE 32
#define SLCAN_FRAME_MAX_TEXT (SLCAN_MAX_LINE + 1)
/* Commandes de service « X » (main/board_service.c) : seules à dépasser SLCAN_MAX_LINE. */
#define SLCAN_SERVICE_MAX_LINE 96

#define SLCAN_VERSION_REPLY "V0100\r"
#define SLCAN_SERIAL_REPLY "NVECU\r"

/* Bits de la réponse à « F » (Lawicel) */
#define SLCAN_FLAG_ERR_WARNING 0x04u
#define SLCAN_FLAG_DATA_OVERRUN 0x08u
#define SLCAN_FLAG_ERR_PASSIVE 0x20u
#define SLCAN_FLAG_ARB_LOST 0x40u
#define SLCAN_FLAG_BUS_ERROR 0x80u

typedef struct {
    uint32_t id;
    bool ext;
    bool rtr;
    uint8_t dlc;
    uint8_t data[8];
} slcan_frame_t;

typedef enum {
    SLCAN_MODE_CLOSED = 0,
    SLCAN_MODE_NORMAL,
    SLCAN_MODE_LISTEN_ONLY,
    SLCAN_MODE_SELF_TEST,
} slcan_mode_t;

typedef struct {
    /* Ouvre le contrôleur CAN dans le mode demandé. */
    bool (*open)(void *ctx, slcan_mode_t mode, uint32_t bitrate);
    void (*close)(void *ctx);
    /* Met une trame en file d'émission. Faux si refusée ou file pleine. */
    bool (*transmit)(void *ctx, const slcan_frame_t *frame);
    /* Indicateurs « F » ; la lecture efface les indicateurs mémorisés. */
    uint8_t (*status_flags)(void *ctx);
    /* Écrit une réponse vers l'hôte. */
    void (*write)(void *ctx, const char *buf, size_t len);
    /* Commande de service « X », canal fermé seulement ; NULL : refusée. Sans accès au bus. */
    void (*service)(void *ctx, const char *line, size_t len);
    void *ctx;
} slcan_hal_t;

typedef struct {
    slcan_hal_t hal;
    slcan_mode_t mode;
    bool timestamps;
    char line[SLCAN_SERVICE_MAX_LINE];
    size_t line_len;
    bool line_overflow;
} slcan_t;

void slcan_init(slcan_t *s, const slcan_hal_t *hal);

/* Traite des octets reçus de l'hôte (découpage en lignes sur CR). */
void slcan_feed(slcan_t *s, const uint8_t *in, size_t len);

/* Traite une ligne complète, sans le CR final. */
void slcan_handle_line(slcan_t *s, const char *line, size_t len);

/*
 * Formate une trame reçue du bus en texte slcan terminé par CR.
 * Renvoie la longueur écrite, 0 si out_size est insuffisant.
 */
size_t slcan_format_frame(const slcan_frame_t *f, bool with_ts, uint16_t ts_ms, char *out, size_t out_size);

/*
 * Garde « lecture seule » (défense en profondeur, en plus de la liste blanche
 * du client Python). Autorise uniquement :
 *  - identifiants 11 bits 0x7DF (fonctionnel) et 0x7E0–0x7E7 (physique) ;
 *  - trame unique ISO-TP dont le service est 0x01, 0x03, 0x09, 0x19 ou 0x22 ;
 *  - trame de contrôle de flux ISO-TP (nécessaire aux réponses longues : VIN).
 * Tout le reste (trames étendues, RTR, autres ID, autres services, première
 * trame / trame consécutive) est refusé.
 */
bool slcan_tx_allowed(const slcan_frame_t *f);

/*
 * Borne de réémission : le matériel tire une seule fois, le firmware reprend.
 * Une trame sans acquittement s'arrête donc d'elle-même, jamais de répétition
 * infinie sur le bus. `attempts` : tentatives déjà faites.
 */
#define SLCAN_TX_MAX_ATTEMPTS 16u
bool slcan_tx_retry_allowed(uint8_t attempts);

#ifdef __cplusplus
}
#endif
