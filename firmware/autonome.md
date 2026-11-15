# Firmware : enregistrement autonome, envoi au NAS, service USB

La carte seule sur la prise OBD n'est qu'un **tampon vers le NAS** : elle garde **tout le bus**, sans filtre, dans son
archive et l'envoie au NAS, du plus ancien secteur au plus récent, dès qu'un lien existe. Trajets, signaux et direct
sont tirés de cette archive par le NAS (`src/dcipher/core/archive.py`, `../docs/synchro.md`), jamais par la carte :
changer cette logique ne demande pas de flasher. Code : `main/auto_mode.c`, décisions en C pur dans
`components/tripcore/`.

## Pont ou enregistreur

Au démarrage (`app_main`) : **ordinateur détecté sur l'USB** en 1,5 s (trames SOF) → pont slcan ; **sinon** (bornier
12 V, chargeur USB, prise OBD du WiCAN) → enregistreur. Les deux n'utilisent jamais le CAN ensemble.

Un ordinateur branché pendant l'enregistrement, présent 1 s sans interruption (`tn_host_switch_due`), ferme la capture
(secteur en RAM écrit), ferme le CAN et redémarre la carte, qui choisit alors le pont. Pas en `BENCH=1` (ce serait une
boucle). Marque en mémoire RTC : si le pont ne retrouve pas l'ordinateur après ce redémarrage, la carte repart en
autonome et ne bascule de nouveau qu'après un débranchement d'au moins 5 s (`TN_HOST_REARM_MS`) suivi d'un nouveau
branchement : jamais de redémarrages en boucle. Un chargeur USB n'envoie pas de SOF : aucun effet. En veille, l'USB
ne réveille pas la carte (`veille.md`).

Le pont ne repasse pas en enregistreur quand l'ordinateur part : la carte reste en pont jusqu'au prochain démarrage
(coupure de courant, ou veille puis réveil sur le WiCAN).

## Captures et archive

- Une *capture* va de la première trame du bus jusqu'à 10 s de bus muet (`TC_SILENT_AFTER_MS`) ou à la coupure du
  courant. Aucune notion de trajet dans ce découpage.
- Gardé : **toutes** les trames 11 bits reçues, au format des trajets (`src/dcipher/core/tripfile.py`), plus les
  événements (débordement de réception, bus-off, signal abandonné, repère d'heure, perte faute de tampon).
- Archive (`main/archive.c`, `components/tripcore/tcarchive.c`) : anneau de secteurs de 4 Ko avec CRC, sans système de
  fichiers. **microSD** quand le WiCAN en a une (`microsd.md`) ; sinon, ou après 3 écritures ratées sur la carte,
  **mémoire interne** : partition `trips` de 14,6 Mo (`partitions.csv`), ~20 min de bus entier. Coupure de courant :
  au plus le secteur en cours perdu. Archive pleine de secteurs non envoyés : les plus anciens sont écrasés, comptés
  (`overwritten`).
- Réception CAN en IRAM (`CONFIG_TWAI_ISR_CACHE_SAFE`) : elle continue pendant les écritures. Sur la mémoire interne,
  un effacement fige les caches ; la file de réception (256 trames) absorbe ~150 ms de bus, au-delà les trames perdues
  sont comptées (`rx_dropped`).
- L'enregistreur n'attend jamais le stockage ni le réseau : tampons pris à un réservoir en PSRAM, écrits par la tâche
  `archive` (`microsd.md`).
- Priorité de l'enregistreur : 8, au-dessus des tâches de MicroLink (7 au plus), dont la cryptographie le figerait.

## Interrogation (`POLL`)

- **Écoute seule par défaut** : TWAI sans broche TX. `POLL=1` (NVS) : TWAI en mode normal dès le démarrage, donc
  **la carte acquitte les trames du bus même moteur coupé**, mais n'émet de requêtes que moteur tournant (par défaut
  régime diffusé `186` ≥ 300 tr/min), contrôleur en erreur active.
- **Liste fournie par le NAS** (`GET /api/poll?format=text`, tirée de `definitions.yaml`), lue à chaque connexion
  (`If-None-Match` : rien ne transite si elle n'a pas changé), contrôlée par `tc_poll_plan_parse` (lecture seule,
  bornes), gardée en NVS (`main/poll_plan.c`) et prise entre deux requêtes. Sans liste gardée : celle compilée dans le
  firmware (`TC_POLL_PLAN_DEFAULT`, `tools/gen_tables.py`). La liste porte aussi la condition « moteur tournant ».
  L'état envoyé au NAS dit d'où vient la liste en service (`plan.source`) : `nas` dès que le NAS l'a servie ou
  confirmée (304), `firmware` sinon.
- Une requête à la fois, 50 ms au moins, chaque trame passée par `slcan_tx_allowed`.
- Un PID muet 5 fois de suite est retiré (`TC_POLL_MAX_MISSES`), un DID hors plage après 3 refus ; événement
  `signal_dropped`. Arrêt au bus-off, à un état d'erreur ou au refus du service (NRC 0x11) jusqu'au prochain démarrage
  du moteur ; après un arrêt de plus de 2 min, l'interrogation repart de zéro.
- Les requêtes 7E0 émises par la carte n'apparaissent pas dans les captures (pas d'auto-réception hors auto-test) ;
  les réponses 7E8, si.

## Envoi

- Réseaux : un **partage de connexion** (`HOTSPOT_SSID`, joint par Tailscale avec MicroLink, `main/tailnet.c`) et
  jusqu'à 4 Wi-Fi connus, le plus fort rejoint. **Un réseau connu passe toujours avant le partage**, qui ne sert
  qu'à défaut. Les deux envoient la même chose : tout ce qui attend dans l'archive, quel que soit son âge.
- Recherche s'il y a une raison de se connecter (capture en cours ou à envoyer, état à donner, heure à obtenir) :
  toutes les 30 s, et aussitôt à la fermeture d'une capture. Partage réglé et capture en cours : toutes les 5 s pendant
  les 3 premières minutes de la capture (un partage n'est visible que brièvement), puis toutes les 15 s. Connectée au
  partage, la carte cherche un réseau connu toutes les 30 s et le rejoint dès qu'il apparaît, capture en cours ou non
  (arrivée à la maison).
- À chaque connexion : heure (`GET /api/health`), liste d'interrogation, puis l'archive **du plus ancien secteur au
  plus récent** (`PUT /api/archive`, morceaux de 64 secteurs, 16 par le partage, empreinte SHA-256 ; marqués envoyés
  seulement quand le NAS renvoie la même). Une fois à jour pendant une capture, les secteurs partent au fil de l'eau,
  une fois par seconde : c'est le direct, rien de plus. Le NAS refuse un morceau : nouvel essai dans 10 min. Format :
  `../docs/protocoles.md`.
- `POST /api/device` : état de la carte, toutes les 30 s pendant une connexion qui dure (`state: uploading`,
  `upload_done`, `upload_total` en secteurs pendant un rattrapage ; `live` une fois à jour pendant une capture) : seul
  retour d'état, pas de console. `reset` donne la raison du démarrage en cours (nom d'`esp_reset_reason`, `sleep` pour
  le réveil de veille) ; après un plantage, `crash` en donne la cause et la pile d'appels (`main/reset_info.c` :
  gestionnaire de panique enveloppé, mémoire RTC). Adresses à traduire avec l'ELF du même build :
  `xtensa-esp32s3-elf-addr2line -pfiaC -e slcan_bridge.elf <adresses>`.
- MicroLink : les sockets ordinaires échouent en `EHOSTUNREACH` tant que le tunnel n'est pas monté, d'où `tailnet_wake`.
  MicroLink n'ouvre qu'un relais DERP, codé en dur : `tools/fetch_tailnet.py` impose celui du NAS. Son identité est
  gardée en NVS (espaces `microlink`, `ml_peers`). Le même script corrige `wireguard_lwip` : par le relais DERP, la
  tâche de MicroLink qui traite les paquets reçus remettait `netif->state` à NULL pendant que le fil tcpip envoyait
  (lwIP sans verrou du cœur), d'où un plantage `LoadProhibited` pendant les envois. Le lien n'est plus signalé qu'à un
  vrai changement, et l'envoi refuse le paquet si l'état est NULL (TCP le réémet). Après un changement de ces
  correctifs : relancer `python3 tools/fetch_tailnet.py`, puis rebâtir.

## Heure

Pas d'horloge réglée (le PCF85063 de la Waveshare n'est pas utilisé). À chaque démarrage, `GET /api/health` donne
l'heure et un repère `TC_EV_TIME_ANCHOR` est écrit dans chaque morceau de capture : l'heure reste exacte après une
coupure. Capture entièrement hors réseau : datée par le NAS d'après le compteur de minutes du véhicule (trame `350`),
voir `../docs/synchro.md`.

## Commandes de service USB (`main/board_service.c`)

Mode pont, canal CAN **fermé** (sinon BELL) ; aucun chemin vers le bus. Lignes commençant par `X`, seules autorisées à
dépasser 32 caractères : `XI` état (firmware, liste d'interrogation, stockage, secteurs en attente), `XV`, `XS`, `XO`
veille (`veille.md`), `XD` et `XT erase` microSD (`microsd.md`). Les captures ne passent jamais par l'USB : elles
partent au NAS par le réseau. Côté laptop : `dcipher board` (`../docs/synchro.md`).

## LED

Waveshare, LED verte « RS485 » (GPIO17, 0 = allumée ; GPIO21 maintenu à 0) : fixe = capture (ou archive
indisponible), éclat toutes les 2 s = éveillée, 5 Hz = envoi du retard. Enregistreur seulement, éteinte en mode pont.
WiCAN Pro, LED RGB (la couleur dit en plus où en sont les données) : `led.md`.

## Réglage (`tools/provision.py`)

Depuis `~/.config/voiture-ecu/board.env` : Wi-Fi (`WIFI_SSID`, réseaux en plus `WIFI_SSID_1` à `_3`), NAS
(`INGEST_URL`, `INGEST_TOKEN`), partage (`HOTSPOT_SSID`, `HOTSPOT_PASS`, `TS_AUTHKEY`, `TS_URL`), `POLL`, `BENCH`.
`--flash` écrit l'image dans la partition NVS (0x9000) seulement : archive conservée, liste d'interrogation du NAS
effacée (reprise à la connexion suivante), identité MicroLink effacée (la carte se réinscrit, d'où une clé Tailscale
réutilisable et pré-approuvée). Sans réglage, la carte enregistre mais n'envoie rien et n'interroge pas.

```sh
PATH=$HOME/.espressif/python_env/idf6.0_py3.12_env/bin:$PATH python firmware/tools/provision.py --flash   # depuis la racine du dépôt
```

`python` doit être celui de l'environnement ESP-IDF (`esptool` y est). Carte **débranchée de l'OBD** pour la Waveshare ;
le WiCAN, qui ne s'alimente pas par l'USB-C, se règle sur la prise OBD, contact coupé.

Composants du partage de connexion : `.venv/bin/python firmware/tools/fetch_tailnet.py` (versions figées, empreintes
vérifiées, dans `~/.cache/voiture-ecu/third_party/`). Sans eux, le firmware se construit, envoi par Wi-Fi connu
uniquement. Après un changement de `sdkconfig.defaults` : `rm ~/.cache/voiture-ecu/firmware-build/sdkconfig`, sinon il
est ignoré. Le flash n'écrit que 0x0, 0x8000 et 0x10000 : ni NVS, ni archive.

**Essai sans voiture** : `BENCH=1`, carte sur un chargeur USB, 90 s de bus simulé, archivées puis envoyées au NAS. Son compteur `350`
simulé recale l'horloge du NAS (`status/clock.json`) : à remettre ensuite.

Câblage de la Waveshare en autonome : bornier 7–36 V sur la broche 16 (+12 V) et la 4 (masse), **USB débranché**.
Alimentation (schéma Waveshare) : XL1509, B0505LS isolé, TJA1051 et isolateur π163E31 sont toujours alimentés, sans
commande GPIO ; le deep sleep de l'ESP32 ne les coupe pas.
