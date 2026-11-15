/*
 * Cœur de l'enregistreur autonome, en C pur (compilé aussi sur l'hôte, comme slcan) :
 * - encodage d'une capture du bus entier, sans filtre ;
 * - début et fin des captures (bus qui parle ou muet) ; moteur tournant, pour l'interrogation seulement ;
 * - interrogation en lecture seule (OBD 01, UDS 22), une requête à la fois, d'après la liste fournie par le NAS.
 *
 * Format d'une capture : lu par src/dcipher/core/tripfile.py. Liste d'interrogation : écrite par
 * src/dcipher/core/pollplan.py. Chaque paire doit changer ensemble.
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

/* ------------------------------------------------------ encodage ---- */

#define TC_HEADER_SIZE 40u
#define TC_MODE_LISTEN 0u
#define TC_MODE_POLL 1u
#define TC_EVENT_FLAG 0x8000u

/* TC_EV_TIME_ANCHOR : heure réelle à cet instant de la capture, uint64 en ms depuis 1970, little-endian (tripfile.py).
 * TC_EV_ARCHIVE_GAP : en tête d'un morceau de capture qui en suit un autre coupé faute de tampon (tcarchive.h) ;
 * uint32, enregistrements perdus entre les deux. La carte n'écrit pas 4 (tripfile.py le lit encore). */
enum {
    TC_EV_RX_OVERRUN = 1,
    TC_EV_BUS_OFF = 2,
    TC_EV_SIGNAL_DROPPED = 3,
    TC_EV_TIME_ANCHOR = 5,
    TC_EV_ARCHIVE_GAP = 6,
};

size_t tc_encode_header(uint8_t *out, uint8_t mode, uint32_t boot_id, uint32_t session, uint64_t start_uptime_ms,
                        const char *firmware);
size_t tc_encode_frame(uint8_t *out, uint32_t delay_ms, const tc_frame_t *f);
size_t tc_encode_event(uint8_t *out, uint32_t delay_ms, uint16_t type, const uint8_t *payload, uint8_t len);
size_t tc_encode_time_anchor(uint8_t *out, uint32_t delay_ms, uint64_t unix_ms);
#define TC_RECORD_MAX (5u + 2u + 1u + 32u)

/* ------------------------------------------------------- captures ---- */

#define TC_SILENT_AFTER_MS 10000u /* bus muet : fin de la capture, pas d'un trajet (c'est le NAS qui les découpe) */
#define TC_POLL_RESET_AFTER_MS 120000u /* moteur relancé après un si long arrêt : l'interrogation repart de zéro */

/* Moteur tournant : entier gros-boutiste de `bytes` octets lu à partir de `first_byte` dans la trame `can_id`, au moins
 * `min_raw`. Valeur d'usine : régime diffusé en 0x186 (octets 0-1 = tr/min × 8) d'au moins 300 tr/min. */
typedef struct {
    uint16_t can_id;
    uint8_t first_byte;
    uint8_t bytes; /* 1 à 4 */
    uint32_t min_raw;
} tc_engine_t;

#define TC_ENGINE_DEFAULT ((tc_engine_t){.can_id = 0x186u, .first_byte = 0, .bytes = 2, .min_raw = 2400u})

typedef enum { TC_CAPTURE_NONE, TC_CAPTURE_STARTED, TC_CAPTURE_ENDED } tc_capture_event_t;

typedef struct {
    tc_engine_t engine;
    bool capturing;
    bool running; /* moteur tournant : ne sert qu'à décider si l'on peut interroger */
    bool engine_seen;
    bool engine_restarted;
    uint64_t last_frame_ms;
    uint64_t last_engine_ms;
} tc_capture_t;

void tc_capture_init(tc_capture_t *t);
void tc_capture_set_engine(tc_capture_t *t, const tc_engine_t *engine);
tc_capture_event_t tc_capture_frame(tc_capture_t *t, const tc_frame_t *f, uint64_t now_ms);
tc_capture_event_t tc_capture_tick(tc_capture_t *t, uint64_t now_ms);
/* Vrai une fois à chaque démarrage du moteur après un long arrêt. */
bool tc_capture_take_engine_restart(tc_capture_t *t);

/* ------------------------------------------------ liste d'interrogation ---- */

typedef struct {
    uint8_t service; /* 0x01 ou 0x22 */
    uint16_t ident;
    uint16_t period_ms;
} tc_poll_entry_t;

#define TC_POLL_MAX 48u
#define TC_POLL_MIN_INTERVAL_MS 50u /* plancher de la carte, quoi que dise la liste */
#define TC_POLL_MAX_MISSES 5u
#define TC_POLL_MAX_OUT_OF_RANGE 3u
#define TC_POLL_PLAN_MAX_TEXT 4096u
#define TC_POLL_ETAG_SIZE 17u
#define TC_POLL_VERSION_SIZE 24u

typedef struct {
    char etag[TC_POLL_ETAG_SIZE];
    char version[TC_POLL_VERSION_SIZE];
    uint16_t tx_id, rx_id;
    bool padded;
    uint8_t padding;
    uint16_t min_interval_ms, timeout_ms;
    tc_engine_t engine;
    size_t count;
    tc_poll_entry_t entries[TC_POLL_MAX];
} tc_poll_plan_t;

/*
 * Liste d'interrogation au format texte du NAS (GET /api/poll?format=text), une directive par ligne :
 *   dcipher-poll 1
 *   etag <16 hexa>             version <texte>
 *   ecu <tx hexa> <rx hexa> <bourrage hexa ou ->
 *   timing <intervalle ms> <délai de réponse ms>
 *   engine <id hexa> <premier octet> <octets> <seuil>
 *   req <service hexa> <identifiant hexa> <période ms>   (autant que de requêtes)
 *   end <nombre de requêtes>
 * Faux si une ligne manque, déborde ou sort de la lecture seule : requêtes 0x01 (PID) ou 0x22 (DID) seules, émises
 * vers 0x7DF ou 0x7E0-0x7E7, réponses de 0x7E8-0x7EF, 50 ms au moins entre deux. *out n'est rempli que si tout passe.
 */
bool tc_poll_plan_parse(const char *text, size_t len, tc_poll_plan_t *out);

/* ------------------------------------------------ interrogation ---- */

typedef struct {
    tc_poll_plan_t plan;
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

/* La liste est copiée : celle d'origine peut être remplacée aussitôt. Compteurs remis à zéro. */
void tc_poll_init(tc_poll_t *p, const tc_poll_plan_t *plan);
void tc_poll_reset(tc_poll_t *p, uint64_t now_ms);
/* Requête à émettre maintenant, s'il y en a une ; *dropped_index reçoit un signal abandonné (-1 sinon). */
bool tc_poll_next(tc_poll_t *p, uint64_t now_ms, tc_frame_t *out, int *dropped_index);
void tc_poll_response(tc_poll_t *p, const tc_frame_t *f, uint64_t now_ms, int *dropped_index);
