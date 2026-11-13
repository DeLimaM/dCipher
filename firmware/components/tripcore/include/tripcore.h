/*
 * Cœur de l'enregistreur autonome, en C pur (compilé aussi sur l'hôte, comme slcan) :
 * - journal circulaire en flash, secteur par secteur, sans système de fichiers ;
 * - filtre des trames (lesquelles garder, à quelle cadence) et encodage d'un trajet ;
 * - début et fin des captures ; moteur tournant d'après le régime diffusé, pour l'interrogation seulement ;
 * - interrogation en lecture seule (OBD 01, UDS 22), une requête à la fois.
 *
 * Format d'un trajet : lu par src/dcipher/core/tripfile.py. Les deux doivent changer ensemble.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* ------------------------------------------------------------ trames ---- */

typedef struct {
    uint32_t id; /* 11 bits seulement : les trames 29 bits ne sont pas gardées */
    uint8_t dlc;
    uint8_t data[8];
} tc_frame_t;

/* ----------------------------------------------------- journal flash ---- */

#define TC_SECTOR_SIZE 4096u
#define TC_SECTOR_HEADER 32u
#define TC_SECTOR_PAYLOAD (TC_SECTOR_SIZE - TC_SECTOR_HEADER)

typedef struct {
    void *ctx;
    uint32_t size; /* multiple de TC_SECTOR_SIZE */
    bool (*read)(void *ctx, uint32_t offset, void *buf, size_t len);
    bool (*write)(void *ctx, uint32_t offset, const void *buf, size_t len); /* NOR : ne fait passer que 1 → 0 */
    bool (*erase)(void *ctx, uint32_t offset);                              /* un secteur, tout à 1 */
} tc_flash_t;

typedef struct {
    tc_flash_t flash;
    uint32_t sectors;
    uint32_t head;         /* prochain secteur à écrire */
    uint32_t next_seq;     /* numéro du prochain secteur, croissant pour toujours */
    uint32_t next_session; /* numéro du prochain trajet */
    uint32_t session;      /* trajet ouvert, 0 = aucun */
    bool first_pending;    /* le prochain secteur écrit est le premier du trajet */
    uint8_t buf[TC_SECTOR_PAYLOAD];
    uint32_t used;
    uint32_t live_first;   /* premier secteur du trajet ouvert */
    uint32_t live_flushed; /* secteurs du trajet ouvert déjà en flash, tous pleins */
    uint32_t overwritten; /* secteurs non envoyés écrasés faute de place */
    uint32_t write_errors;
} tc_ring_t;

typedef struct {
    uint32_t session;
    uint32_t first;   /* index du premier secteur */
    uint32_t sectors; /* secteurs consécutifs du trajet */
    uint32_t bytes;   /* longueur du trajet */
} tc_pending_t;

uint32_t tc_crc32(const uint8_t *p, size_t n);
bool tc_ring_mount(tc_ring_t *r, const tc_flash_t *flash);
void tc_ring_begin(tc_ring_t *r);
bool tc_ring_append(tc_ring_t *r, const void *data, size_t len);
bool tc_ring_end(tc_ring_t *r);
/* Plus ancien trajet complet pas encore envoyé (jamais celui qui s'écrit). */
bool tc_ring_next_pending(const tc_ring_t *r, tc_pending_t *out);
/* Idem parmi les trajets de numéro supérieur à `after`, pour les parcourir tous. */
bool tc_ring_next_pending_after(const tc_ring_t *r, uint32_t after, tc_pending_t *out);
/* Données du k-ième secteur du trajet, CRC contrôlé. buf : TC_SECTOR_PAYLOAD octets. Coût constant : à appeler pour k croissant. */
bool tc_ring_read_sector(const tc_ring_t *r, const tc_pending_t *p, uint32_t k, void *buf, uint32_t *len);
/*
 * Direct : octets du trajet ouvert à partir de `offset`, jusqu'à la fin du secteur (en flash, ou en mémoire pour le
 * dernier). buf : TC_SECTOR_PAYLOAD octets. Rend le nombre d'octets, 0 si rien de neuf, -1 si `session` n'est plus le
 * trajet ouvert, si `offset` dépasse ce qui est écrit, ou si le secteur est illisible.
 */
int32_t tc_ring_live_read(const tc_ring_t *r, uint32_t session, uint32_t offset, void *buf);
bool tc_ring_mark_uploaded(tc_ring_t *r, const tc_pending_t *p);
uint32_t tc_ring_pending_count(const tc_ring_t *r);

/* ------------------------------------------------------ encodage ---- */

#define TC_HEADER_SIZE 40u
#define TC_MODE_LISTEN 0u
#define TC_MODE_POLL 1u
#define TC_EVENT_FLAG 0x8000u

/* TC_EV_TIME_ANCHOR : heure réelle à cet instant du trajet, uint64 en ms depuis 1970, little-endian (tripfile.py).
 * TC_EV_ARCHIVE_GAP : archive du bus entier seulement, en tête d'un morceau de capture qui en suit un autre coupé faute
 * de tampon (tcarchive.h) ; uint32, enregistrements perdus entre les deux. */
enum {
    TC_EV_RX_OVERRUN = 1,
    TC_EV_BUS_OFF = 2,
    TC_EV_SIGNAL_DROPPED = 3,
    TC_EV_RING_OVERWRITE = 4,
    TC_EV_TIME_ANCHOR = 5,
    TC_EV_ARCHIVE_GAP = 6,
};

size_t tc_encode_header(uint8_t *out, uint8_t mode, uint32_t boot_id, uint32_t session, uint64_t start_uptime_ms,
                        const char *firmware);
size_t tc_encode_frame(uint8_t *out, uint32_t delay_ms, const tc_frame_t *f);
size_t tc_encode_event(uint8_t *out, uint32_t delay_ms, uint16_t type, const uint8_t *payload, uint8_t len);
size_t tc_encode_time_anchor(uint8_t *out, uint32_t delay_ms, uint64_t unix_ms);
#define TC_RECORD_MAX (5u + 2u + 1u + 32u)

/* ------------------------------------------------------- filtre ---- */

typedef struct {
    uint16_t id;
    uint16_t min_period_ms; /* 0 = à chaque changement */
} tc_keep_t;

#define TC_FILTER_MAX 16u

typedef struct {
    const tc_keep_t *keep;
    size_t count;
    uint8_t last[TC_FILTER_MAX][9]; /* dlc + données */
    uint64_t last_ms[TC_FILTER_MAX];
    bool seen[TC_FILTER_MAX];
} tc_filter_t;

void tc_filter_init(tc_filter_t *f, const tc_keep_t *keep, size_t count);
void tc_filter_reset(tc_filter_t *f);
/* Requêtes et réponses de diagnostic : toujours. Trames diffusées : si listées, changées et pas trop tôt. */
bool tc_filter_keep(tc_filter_t *f, const tc_frame_t *frame, uint64_t now_ms);

/* ------------------------------------------------------- trajets ---- */

#define TC_RPM_ID 0x186u
#define TC_RPM_RUNNING 300u
#define TC_SILENT_AFTER_MS 10000u /* bus muet : fin de la capture, pas d'un trajet (c'est le NAS qui les découpe) */
#define TC_POLL_RESET_AFTER_MS 120000u /* moteur relancé après un si long arrêt : l'interrogation repart de zéro */

typedef enum { TC_CAPTURE_NONE, TC_CAPTURE_STARTED, TC_CAPTURE_ENDED } tc_capture_event_t;

typedef struct {
    bool capturing;
    bool running; /* moteur tournant : ne sert qu'à décider si l'on peut interroger */
    bool engine_seen;
    bool engine_restarted;
    uint64_t last_frame_ms;
    uint64_t last_engine_ms;
} tc_capture_t;

void tc_capture_init(tc_capture_t *t);
tc_capture_event_t tc_capture_frame(tc_capture_t *t, const tc_frame_t *f, uint64_t now_ms);
tc_capture_event_t tc_capture_tick(tc_capture_t *t, uint64_t now_ms);
/* Vrai une fois à chaque démarrage du moteur après un long arrêt. */
bool tc_capture_take_engine_restart(tc_capture_t *t);

/* ------------------------------------------------ interrogation ---- */

typedef struct {
    uint8_t service; /* 0x01 ou 0x22 */
    uint16_t ident;
    uint16_t period_ms;
} tc_poll_entry_t;

#define TC_POLL_MAX 48u
#define TC_POLL_MIN_INTERVAL_MS 50u
#define TC_POLL_TIMEOUT_MS 200u
#define TC_POLL_MAX_MISSES 5u
#define TC_POLL_MAX_OUT_OF_RANGE 3u
#define TC_REQUEST_ID 0x7E0u
#define TC_RESPONSE_ID 0x7E8u

typedef struct {
    const tc_poll_entry_t *table;
    size_t count;
    uint64_t due[TC_POLL_MAX];
    uint8_t misses[TC_POLL_MAX];
    uint8_t out_of_range[TC_POLL_MAX];
    bool dropped[TC_POLL_MAX];
    bool stopped; /* service refusé en bloc (NRC 0x11) : plus rien jusqu'au prochain trajet */
    int outstanding;
    uint64_t sent_ms;
    uint64_t last_request_ms;
    bool any_request;
    uint32_t requests, answers, timeouts, refused;
} tc_poll_t;

void tc_poll_init(tc_poll_t *p, const tc_poll_entry_t *table, size_t count);
void tc_poll_reset(tc_poll_t *p, uint64_t now_ms);
/* Requête à émettre maintenant, s'il y en a une ; *dropped_index reçoit un signal abandonné (-1 sinon). */
bool tc_poll_next(tc_poll_t *p, uint64_t now_ms, tc_frame_t *out, int *dropped_index);
void tc_poll_response(tc_poll_t *p, const tc_frame_t *f, uint64_t now_ms, int *dropped_index);
