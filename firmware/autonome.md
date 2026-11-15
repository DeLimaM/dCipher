# Firmware : enregistrement autonome, envoi au NAS, service USB

La carte seule sur la prise OBD n'est qu'un **tampon vers le NAS** : elle garde ce que le bus diffuse (filtré) dans
sa flash et l'envoie au NAS, dans l'ordre, dès qu'un lien existe. Découper ces captures en trajets est l'affaire du NAS
(`src/dcipher/core/tripcut.py`, `../docs/synchro.md`), jamais de la carte. Code : `main/auto_mode.c`, décisions en C
pur dans `components/tripcore/`.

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

## Captures

- Une *capture* va de la première trame du bus jusqu'à 10 s de bus muet (`TC_SILENT_AFTER_MS`) ou à la coupure du
  courant. Aucune notion de trajet ni de moteur dans ce découpage.
- Gardé : requêtes et réponses 7E0/7E8, et les trames diffusées de `definitions.yaml` à leur `min_period`
  (`components/tripcore/include/poll_table.h`, généré par `tools/gen_tables.py`).
- Journal : partition `trips` de 14,6 Mo (`partitions.csv`), secteurs de 4 Ko avec CRC, circulaire, sans système de
  fichiers. Coupure de courant : moins d'un secteur perdu. Journal plein : la plus ancienne capture non envoyée est
  écrasée, comptée dans l'état (`overwritten`).
- Réception CAN en IRAM (`CONFIG_TWAI_ISR_CACHE_SAFE`) : elle continue pendant les écritures en flash.
- Lecture du journal pour l'envoi : **secteur par secteur** (`tc_ring_read_sector`), le verrou ne couvre qu'un secteur ;
  balayage des en-têtes sans verrou (`pending_count`). L'enregistrement n'attend jamais le réseau.
- Priorité de l'enregistreur : 8, au-dessus des tâches de MicroLink (7 au plus), dont la cryptographie le figerait.

## Interrogation (`POLL`)

- **Écoute seule par défaut** : TWAI sans broche TX. `POLL=1` (NVS) : TWAI en mode normal dès le démarrage, donc
  **la carte acquitte les trames du bus même moteur coupé**, mais n'émet de requêtes que moteur tournant (régime
  diffusé `186` ≥ 300 tr/min), contrôleur en erreur active.
- Table de `definitions.yaml`, une requête à la fois, 50 ms au moins, chaque trame passée par `slcan_tx_allowed`.
- Un PID muet 5 fois de suite est retiré (`TC_POLL_MAX_MISSES`), un DID hors plage après 3 refus ; événement
  `signal_dropped`. Arrêt au bus-off, à un état d'erreur ou au refus du service (NRC 0x11) jusqu'au prochain démarrage
  du moteur ; après un arrêt de plus de 2 min, l'interrogation repart de zéro.
- Les requêtes 7E0 émises par la carte n'apparaissent pas dans les captures (pas d'auto-réception hors auto-test).

## Envoi

- Réseaux : un **partage de connexion** (`HOTSPOT_SSID`, joint par Tailscale avec MicroLink, `main/tailnet.c`) et
  jusqu'à 4 Wi-Fi connus, le plus fort rejoint. **Un réseau connu passe toujours avant le partage**, qui ne sert
  qu'à défaut. Les deux envoient la même chose : tout ce qui attend, captures filtrées comme archive microSD, quel que
  soit leur âge.
- Recherche s'il y a une raison de se connecter (capture en cours ou à envoyer, état à donner, heure à obtenir) :
  toutes les 30 s, et aussitôt à la fermeture d'une capture. Partage réglé et capture en cours : toutes les 5 s pendant
  les 3 premières minutes de la capture (un partage n'est visible que brièvement), puis toutes les 15 s. Connectée au
  partage, la carte cherche un réseau connu toutes les 30 s et le rejoint dès qu'il apparaît, capture en cours ou non
  (arrivée à la maison).
- Les captures fermées partent dans l'ordre (`PUT /api/trip`, empreinte SHA-256 ; effacées seulement si le NAS renvoie
  la même), puis celle en cours, une fois par seconde (`POST /api/trip/live`), sur le partage comme sur le Wi-Fi
  connu. L'archive microSD part entre deux envois du direct, qui garde la priorité. Les captures fermées passent avant
  le direct parce que le NAS découpe les trajets dans l'ordre d'arrivée (`../docs/synchro.md`). Format et reprise :
  `../docs/protocoles.md`.
- `POST /api/device` : état de la carte (`state: uploading`, `upload_done`, `upload_total` pendant un envoi ; `live`
  pendant le direct), toutes les 30 s pendant le direct : seul retour d'état, pas de console.
- MicroLink : les sockets ordinaires échouent en `EHOSTUNREACH` tant que le tunnel n'est pas monté, d'où `tailnet_wake`.
  MicroLink n'ouvre qu'un relais DERP, codé en dur : `tools/fetch_tailnet.py` impose celui du NAS. Son identité est
  gardée en NVS (espaces `microlink`, `ml_peers`).

## Heure

Pas d'horloge réglée (le PCF85063 de la Waveshare n'est pas utilisé). À chaque démarrage, `GET /api/health` donne
l'heure et un repère `TC_EV_TIME_ANCHOR` est écrit dans la capture en cours : l'heure reste exacte après une coupure.
Capture entièrement hors réseau : datée par le NAS d'après le compteur de minutes du véhicule (trame `350`, gardée
toutes les 30 s), voir `../docs/synchro.md`.

## Commandes de service USB (`components/tripcore/tripusb.c`)

Mode pont, canal CAN **fermé** (sinon BELL) ; aucun chemin vers le bus. Lignes commençant par `X`, seules autorisées à
dépasser 32 caractères : `XI` état, `XL` captures en attente, `XR <capture> <k>` secteur en hexa avec CRC32,
`XA <capture> <sha256>` accusé. La carte recalcule l'empreinte avant de marquer la capture envoyée. Journal monté à la
première commande (`board_service.c`, `ring_flash.c`). Veille : `XV`, `XS`, `XO` (`veille.md`) ; microSD : `XD`,
`XT erase` (`microsd.md`). Côté laptop : `dcipher board` (`../docs/synchro.md`).

## LED

Waveshare, LED verte « RS485 » (GPIO17, 0 = allumée ; GPIO21 maintenu à 0) : lente = recherche avec captures en
attente, rapide = envoi, éclat par seconde = direct, fixe 5 s = fini, 3 impulsions = échec, éteinte sinon. Enregistreur
seulement, jamais en mode pont. WiCAN Pro, LED RGB : `led.md`.

## Réglage (`tools/provision.py`)

Depuis `~/.config/voiture-ecu/board.env` : Wi-Fi (`WIFI_SSID`, réseaux en plus `WIFI_SSID_1` à `_3`), NAS
(`INGEST_URL`, `INGEST_TOKEN`), partage (`HOTSPOT_SSID`, `HOTSPOT_PASS`, `TS_AUTHKEY`, `TS_URL`), `POLL`, `BENCH`.
`--flash` écrit l'image dans la partition NVS (0x9000) seulement : journal conservé, identité MicroLink effacée (la
carte se réinscrit, d'où une clé Tailscale réutilisable et pré-approuvée). Sans réglage, la carte enregistre mais
n'envoie rien et n'interroge pas.

```sh
PATH=$HOME/.espressif/python_env/idf6.0_py3.12_env/bin:$PATH python firmware/tools/provision.py --flash   # depuis la racine du dépôt
```

`python` doit être celui de l'environnement ESP-IDF (`esptool` y est). Carte **débranchée de l'OBD** pour la Waveshare ;
le WiCAN, qui ne s'alimente pas par l'USB-C, se règle sur la prise OBD, contact coupé.

Composants du partage de connexion : `.venv/bin/python firmware/tools/fetch_tailnet.py` (versions figées, empreintes
vérifiées, dans `~/.cache/voiture-ecu/third_party/`). Sans eux, le firmware se construit, envoi par Wi-Fi connu
uniquement. Après un changement de `sdkconfig.defaults` : `rm ~/.cache/voiture-ecu/firmware-build/sdkconfig`, sinon il
est ignoré. Le flash n'écrit que 0x0, 0x8000 et 0x10000 : ni NVS, ni journal.

**Essai sans voiture** : `BENCH=1`, carte sur un chargeur USB, 90 s de bus simulé, envoyées au NAS. Son compteur `350`
simulé recale l'horloge du NAS (`status/clock.json`) : à remettre ensuite.

Câblage de la Waveshare en autonome : bornier 7–36 V sur la broche 16 (+12 V) et la 4 (masse), **USB débranché**.
Alimentation (schéma Waveshare) : XL1509, B0505LS isolé, TJA1051 et isolateur π163E31 sont toujours alimentés, sans
commande GPIO ; le deep sleep de l'ESP32 ne les coupe pas.
