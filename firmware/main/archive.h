/*
 * Archive du bus entier (format : tcarchive.h), seul stockage de l'enregistreur : la microSD du WiCAN Pro, ou à défaut
 * (pas de lecteur, pas de carte, carte en panne) la partition « trips » de la flash interne, 14,6 Mo.
 *
 * Trois côtés, chacun dans sa tâche :
 * - l'enregistreur remplit des tampons pris au réservoir (ta_stream_t), sans jamais attendre le stockage ;
 * - la tâche « archive » monte le stockage puis écrit les tampons rendus ;
 * - la tâche réseau lit les secteurs pas encore envoyés et marque ceux que le NAS a confirmés.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "tcarchive.h"

#define ARCHIVE_CHUNK_SECTORS 64u /* un envoi : 256 Ko */

/* Enregistreur autonome : réservoir de tampons et tâche d'écriture. Le stockage est monté par cette tâche. */
void archive_start(void);
/* Rappels du flux branchés sur le réservoir. Faux si le réservoir n'a pas pu être créé ou si rien ne peut stocker. */
bool archive_stream_init(ta_stream_t *s);
/* Faux quand plus aucun tampon ne peut servir : ni microSD, ni flash interne. */
bool archive_accepting(void);
/* Change à chaque bascule de stockage (microSD en panne, flash interne prise à sa place) : la capture ouverte doit
 * repartir d'un morceau neuf, le stockage suivant n'a pas son début. */
uint32_t archive_epoch(void);
/* Tampons en attente écrits, point de reprise posé, tâche d'écriture arrêtée (avant la veille). */
void archive_park(uint32_t timeout_ms);

uint32_t archive_unsent(void);
/*
 * Jusqu'à `max` secteurs bruts (TA_SECTOR_SIZE chacun, en-têtes compris) à partir du premier non confirmé, copiés dans
 * `out` ; *card_id reçoit l'archive lue, *first le numéro du premier. Un secteur illisible en tête est sauté. Rend le
 * nombre de secteurs.
 */
uint32_t archive_read_chunk(uint8_t *out, uint32_t max, uint32_t *card_id, uint32_t *first);
/* Sans effet (faux) si le stockage a changé depuis la lecture : `card_id` n'est plus celui monté. */
bool archive_mark_sent(uint32_t card_id, uint32_t upto);
/* Champ « archive » de l'état envoyé au NAS, virgule en tête. */
size_t archive_status_json(char *out, size_t size);

/* Service USB (pont) : stockage monté à la demande. XI : version, liste d'interrogation, archive. */
size_t archive_info(char *out, size_t size, const char *firmware, const char *plan_version);
/* XD : la microSD seule, puis une ligne d'état. */
size_t archive_report(char *out, size_t size);
/* XT erase : contrôle de capacité de la microSD (ta_probe), destructif, puis archive neuve. Une ligne. */
size_t archive_probe(char *out, size_t size);
