/* Journal des trajets posé sur la partition « trips » : partagé par l'enregistreur et les commandes de service USB. */
#pragma once

#include <stdbool.h>

#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "tripcore.h"

bool ring_flash_mount(tc_ring_t *ring);
/* `lock` : verrou du journal s'il est partagé entre tâches, tenu un secteur à la fois ; NULL sinon. */
bool ring_flash_sha256(const tc_ring_t *ring, const tc_pending_t *p, SemaphoreHandle_t lock, char hex[65]);
