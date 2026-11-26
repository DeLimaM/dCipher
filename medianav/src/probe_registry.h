/* Read-only dump of the live registry (HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER) as text. */
#ifndef PROBE_REGISTRY_H
#define PROBE_REGISTRY_H

#include "out.h"

typedef struct {
    unsigned keys;
    unsigned values;
    unsigned errors; /* keys that could not be opened or enumerated, values skipped */
} RegistryStats;

/* Writes every key and value under both roots, in the style of a .reg file (UTF-8). Only RegOpenKeyExW,
 * RegEnumKeyExW, RegEnumValueW and RegCloseKey are called: nothing is created or changed. */
void registry_dump(Out *out, RegistryStats *stats);

#endif
