/*
 * Archive du bus entier sur la microSD du WiCAN Pro, en C pur (compilé aussi sur l'hôte).
 *
 * La carte est un anneau de secteurs de 4 Ko écrits à la suite, sans système de fichiers : une coupure de courant ne
 * peut abîmer que le secteur en cours d'écriture. Chaque secteur porte l'identifiant de l'archive (tiré au formatage),
 * un numéro croissant et le numéro de la capture : les secteurs d'un ancien formatage ou d'un tour précédent ne sont
 * jamais pris pour des neufs.
 *
 * Balayer 32 Go au démarrage prendrait une heure : deux copies d'un point de reprise (blocs 0 et 1) disent où l'on en
 * était, et le montage relit seulement les secteurs écrits depuis. Le NAS reçoit les secteurs dans l'ordre ; seul
 * compte le numéro du premier secteur pas encore confirmé (`sent_seq`). Il n'est écrit dans le point de reprise que
 * de loin en loin : après une coupure, quelques secteurs déjà reçus repartent, et le NAS les reconnaît.
 *
 * Sans microSD, le même anneau vit dans la flash interne (ta_flash_dev).
 *
 * Contenu d'une capture : le format des trajets (tripcore.h, src/dcipher/core/tripfile.py), sans filtre. Côté NAS :
 * src/dcipher/core/archive.py. Les deux doivent changer ensemble.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define TA_BLOCK 512u
#define TA_SECTOR_SIZE 4096u
#define TA_SECTOR_BLOCKS (TA_SECTOR_SIZE / TA_BLOCK)
#define TA_SECTOR_HEADER 32u
#define TA_SECTOR_PAYLOAD (TA_SECTOR_SIZE - TA_SECTOR_HEADER)
/* Données à partir de 1 Mio : alignées sur les unités d'effacement des cartes, loin des points de reprise. */
#define TA_DATA_LBA 2048u
#define TA_CHECKPOINT_EVERY 256u /* 1 Mo, ~80 s de bus entier : le montage relit au plus autant de secteurs */
#define TA_FLAG_FIRST 0x01u      /* premier secteur d'une capture (ou d'un morceau de capture après une perte) */

typedef struct {
    void *ctx;
    uint64_t blocks; /* blocs de 512 octets */
    bool (*read)(void *ctx, uint32_t lba, void *buf, uint32_t count);
    bool (*write)(void *ctx, uint32_t lba, const void *buf, uint32_t count);
} ta_dev_t;

typedef struct {
    ta_dev_t dev;
    uint8_t *io; /* TA_SECTOR_SIZE octets, utilisables par le DMA de la carte : toute lecture et écriture y passe */
    uint32_t card_id;
    uint32_t sectors;
    uint32_t head;       /* prochain secteur à écrire */
    uint32_t next_seq;   /* numéro du prochain secteur */
    uint32_t sent_seq;   /* tout secteur de numéro inférieur est au NAS (ou perdu) */
    uint32_t sent_saved; /* sent_seq du dernier point de reprise écrit */
    uint32_t generation; /* point de reprise : la copie la plus récente l'emporte */
    uint32_t since_checkpoint;
    uint32_t overwritten;  /* secteurs écrasés avant d'avoir été envoyés, depuis le formatage */
    uint32_t write_errors; /* depuis le montage */
    uint32_t skipped;      /* secteurs illisibles sautés à l'envoi, depuis le montage */
    uint32_t rolled;       /* secteurs retrouvés après le point de reprise, au montage */
    bool formatted;        /* le montage a créé une archive neuve */
} ta_t;

/* Point de reprise relu (ou archive neuve créée, d'identifiant `new_card_id`), puis secteurs écrits depuis retrouvés.
 * Faux si la carte est trop petite ou illisible. */
bool ta_mount(ta_t *a, const ta_dev_t *dev, uint8_t *io, uint32_t new_card_id);
/* Un secteur de plus, au numéro next_seq. Faux si l'écriture a échoué : le numéro est quand même consommé, et le point
 * de reprise suivant passe par-dessus. */
bool ta_write(ta_t *a, uint32_t session, uint8_t flags, const void *payload, uint32_t len);
bool ta_checkpoint(ta_t *a);
/* Secteurs écrits pas encore confirmés par le NAS. */
uint32_t ta_unsent(const ta_t *a);
/* Secteur `seq` lu dans a->io, en-tête compris, contrôlé (identifiant, numéro, CRC). Faux s'il n'est plus ou pas encore
 * sur la carte, ou s'il est abîmé. */
bool ta_read(ta_t *a, uint32_t seq);
/* Le NAS a tout jusqu'à `upto` exclu. Point de reprise écrit seulement si TA_CHECKPOINT_EVERY secteurs ont été
 * confirmés depuis le dernier. Une valeur hors de ce qui est écrit est bornée. */
bool ta_mark_sent(ta_t *a, uint32_t upto);
/* Secteur illisible à l'envoi : compté, puis sauté (le NAS voit un trou dans les numéros). */
bool ta_skip(ta_t *a, uint32_t seq);

/*
 * Contrôle de capacité, destructif, pour une carte neuve : des blocs marqués de leur adresse sont écrits à des positions
 * qui se recouvriraient sur une fausse carte (elle écrit modulo sa vraie taille, en général une puissance de deux), à
 * intervalles réguliers et au dernier bloc, puis tous relus. Rend le nombre de blocs relus faux (0 : carte conforme),
 * -1 si une écriture échoue. Les points de reprise sont effacés : le montage suivant crée une archive neuve.
 */
#define TA_PROBE_MAX 128u
int32_t ta_probe(const ta_dev_t *dev, uint8_t *io, uint32_t nonce, uint32_t *positions);

/* ------------------------------------------------------------------------------------------ flash interne ---- */

typedef struct {
    void *ctx;
    uint32_t size; /* octets */
    bool (*read)(void *ctx, uint32_t offset, void *buf, size_t len);
    bool (*write)(void *ctx, uint32_t offset, const void *buf, size_t len); /* NOR : ne fait passer que 1 → 0 */
    bool (*erase)(void *ctx, uint32_t offset);                              /* TA_SECTOR_SIZE octets, remis à 1 */
} ta_flash_t;

/*
 * Périphérique en blocs au-dessus d'une flash NOR : chaque copie du point de reprise a son propre secteur de flash (les
 * deux premiers), les secteurs de l'archive suivent. Une écriture efface d'abord le secteur de flash qu'elle remplit :
 * seules sont acceptées celles de ta_checkpoint (un bloc, 0 ou 1) et de ta_write (un secteur entier, aligné).
 * `flash` doit vivre aussi longtemps que `dev`.
 */
void ta_flash_dev(ta_dev_t *dev, ta_flash_t *flash);

/* ------------------------------------------------------------------------------------------- écriture au fil ---- */

/*
 * Côté enregistreur : les enregistrements remplissent des tampons de secteur pris à un réservoir (en mémoire) et
 * rendus pleins à la tâche qui écrit sur la carte. L'enregistreur n'attend jamais la carte : sans tampon libre,
 * l'enregistrement est perdu et la capture marquée cassée. Un enregistrement n'est jamais coupé par une perte : chaque
 * morceau reste lisible jusqu'au bout.
 */
typedef struct {
    void *ctx;
    uint8_t *(*take)(void *ctx); /* tampon libre de TA_SECTOR_PAYLOAD octets, NULL si aucun */
    void (*submit)(void *ctx, uint8_t *buf, uint32_t len, uint32_t session, uint8_t flags);
    void (*release)(void *ctx, uint8_t *buf); /* tampon pris et rendu vide */
    uint8_t *buf;
    uint32_t used;
    uint32_t session; /* 0 : pas de capture ouverte */
    uint8_t flags;    /* pour le prochain secteur rendu */
    bool broken;
    uint32_t dropped; /* enregistrements perdus depuis le début du morceau en cours */
} ta_stream_t;

void ta_stream_begin(ta_stream_t *s, uint32_t session);
/* Faux si l'enregistrement est perdu (pas de capture, ou plus de tampon libre). */
bool ta_stream_append(ta_stream_t *s, const void *data, size_t len);
void ta_stream_end(ta_stream_t *s);
