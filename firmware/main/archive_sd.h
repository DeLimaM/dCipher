/*
 * Archive du bus entier sur la microSD du WiCAN Pro (format : tcarchive.h). Sur une carte sans lecteur, tout est vide :
 * rien n'est archivé, rien n'est envoyé.
 *
 * Trois côtés, chacun dans sa tâche :
 * - l'enregistreur remplit des tampons pris au réservoir (ta_stream_t), sans jamais attendre la carte ;
 * - la tâche « sd » monte la carte puis écrit les tampons rendus ;
 * - la tâche réseau lit les secteurs pas encore envoyés et marque ceux que le NAS a confirmés.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "tcarchive.h"

#define ARCHIVE_CHUNK_SECTORS 64u /* un envoi : 256 Ko */

/* Enregistreur autonome : réservoir de tampons et tâche d'écriture. La carte est montée par cette tâche. */
void archive_start(void);
/* Rappels du flux branchés sur le réservoir. Faux sans lecteur ou si le réservoir n'a pas pu être créé. */
bool archive_stream_init(ta_stream_t *s);
/* Faux tant qu'aucun tampon ne peut plus servir : pas de carte, carte en panne. */
bool archive_accepting(void);
/* Tampons en attente écrits, point de reprise posé, tâche d'écriture arrêtée (avant la veille). */
void archive_park(uint32_t timeout_ms);

uint32_t archive_unsent(void);
uint32_t archive_card_id(void);
/*
 * Jusqu'à `max` secteurs bruts (TA_SECTOR_SIZE chacun, en-têtes compris) à partir du premier non confirmé, copiés dans
 * `out` ; *first reçoit le numéro du premier. Un secteur illisible en tête est sauté. Rend le nombre de secteurs.
 */
uint32_t archive_read_chunk(uint8_t *out, uint32_t max, uint32_t *first);
bool archive_mark_sent(uint32_t upto);
/* Champ « archive » de l'état envoyé au NAS, virgule en tête ; vide sans lecteur. */
size_t archive_status_json(char *out, size_t size);
/* Service USB (XD, pont) : carte montée à la demande, puis une ligne d'état. */
size_t archive_report(char *out, size_t size);
/* Service USB (XT erase, pont) : contrôle de capacité (ta_probe), destructif, puis archive neuve. Une ligne. */
size_t archive_probe(char *out, size_t size);
