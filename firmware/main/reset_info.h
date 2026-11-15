/* Raison du démarrage en cours, et plantage qui l'a causé, pour l'état envoyé au NAS (reset_info.c). */
#pragma once

#include <stddef.h>

/* Au tout début d'app_main : relit et efface le plantage gardé en mémoire RTC. */
void reset_info_start(void);
/* Champs JSON « ,"reset":…[,"crash":{…}] » (tn_reset_json) ; 0 si `size` ne suffit pas. */
size_t reset_info_json(char *out, size_t size);
