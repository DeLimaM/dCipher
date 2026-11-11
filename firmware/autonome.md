# Firmware : enregistrement autonome, envoi Wi-Fi, service USB

Partie de `README.md`, séparée le 08/11 pour la taille. **À partir d'`auto-6` (non compilé), la carte ne découpe plus de trajets et envoie au fil de l'eau : `direct-hotspot.md` remplace ici tout ce qui décrit le début et la fin d'un trajet et l'envoi.** Ci-dessous : jusqu'à `auto-5`.

## Commandes de service USB (`components/tripcore/tripusb.c`, 08/11)

Mode pont, canal CAN **fermé** (sinon BELL) ; aucun chemin vers le bus. Lignes commençant par `X`, seules autorisées à dépasser 32 caractères : `XI` état, `XL` trajets en attente, `XR <trajet> <k>` secteur en hexa avec CRC32, `XA <trajet> <sha256>` accusé.
La carte recalcule l'empreinte avant de marquer le trajet envoyé. Journal monté à la première commande (`board_service.c`, `ring_flash.c`). Côté laptop : `dcipher board` (`../docs/synchro.md`).

## Enregistrement autonome (écrit le 07/11/2026)

*Vérifié le 08/11 sur la carte, en `BENCH=1` seulement (CAN jamais ouvert)* : trajet simulé de 90 s fermé, Wi-Fi 2,4 GHz joint, envoyé 2 s après
le DHCP, 13,7 Ko reçus et décodés par le NAS (1 292 échantillons), heure exacte, état `device.json` reçu, 0 erreur, RSSI -41 dBm posé sur la table.
Branché à un ordinateur, `BENCH=1` force bien l'enregistreur. Retour à `BENCH=0` : pont slcan confirmé (`V` → `V0100`).
*Vérifié le 09/11 sur la voiture, firmware `auto-4`, `POLL=0`* : 5 trajets réels enregistrés (mode `listen`) et reçus par le NAS, `rx_dropped` 0, `bus_off` 0, RSSI -80 dBm au dernier envoi. Aucune trame 7E0/7E8 dans ces trajets : boost, charge, débit d'air, température d'admission, etc. n'y figurent pas (PIDs et DID sur requête uniquement).
*Vérifié le 09/11 sur la voiture, `auto-4`, `POLL=1`* (trajet `20261109T163930Z`, 3 min 14) : 3 030 requêtes, 3 020 réponses, 10 timeouts, 0 refus, `bus_off` 0, `rx_dropped` 0. Boost, charge, MAF, rail, quantité injectée présents avec des valeurs plausibles. Retirés : 0x5E et 0x2F (5 silences chacun, soit les 10 timeouts). 0x5C répond (mêmes valeurs que l'eau).

### Passage en `POLL=1` (fait le 09/11)

`board.env` est à `POLL=1`, image `board-nvs.bin` (*relue le 09/11 : `poll` = 1, `bench` = 0, mêmes clés*). Pour la réécrire, carte **débranchée de l'OBD**, en USB sur le laptop :
```sh
PATH=$HOME/.espressif/python_env/idf6.0_py3.12_env/bin:$PATH python firmware/tools/provision.py --flash   # depuis la racine du dépôt
```
`python` doit être celui de l'environnement ESP-IDF (`esptool` y est). L'écriture ne touche que la partition NVS (0x9000) : journal des trajets conservé. Jusqu'à `auto-5`, le firmware n'écrit jamais en NVS ; à partir d'`auto-6`, MicroLink y garde son identité Tailscale, effacée par cette commande (`direct-hotspot.md`).
Retour à l'écoute seule : même commande après `POLL=0` dans `board.env`, ou `write-flash 0x9000 ~/.config/voiture-ecu/board-nvs.poll0.bin` (image précédente).
Contrôle après un trajet court, dans `status/device.json` sur le NAS : `mode` = `poll`, `poll.answers` très supérieur à `poll.timeouts`, `bus_off` 0. Des `timeouts` et `refused` au début de chaque trajet sont normaux : PIDs absents (0x5E, 0x2F, *vus le 09/11*) retirés après 5 silences, DID hors plage après 3 refus.
Différences avec l'écoute : TWAI en mode normal dès le démarrage, donc **la carte acquitte les trames du bus même moteur coupé**, mais n'émet de requêtes que moteur tournant.
Les requêtes 7E0 n'apparaîtront pas dans les trajets (pas d'auto-réception hors auto-test, *lu dans `main.c`*) : sans conséquence, le trajet du 08/11 redécodé sans ses 7E0 et filtré comme sur la carte donne les mêmes nombres d'échantillons (*vérifié le 09/11*).

*Vérifié le 08/11, firmware `auto-2`, `BENCH=1`* : coupure simulée à 45 s (reset) : au redémarrage, trajet interrompu reçu 7 s après, **pendant l'enregistrement du suivant**, marqué tronqué, début exact à la seconde malgré le redémarrage
(pas de `time_approx`) ; état `uploading` vu sur le NAS ; envoi 7 s après la fermeture d'un trajet. Perte à la coupure : le dernier secteur non plein (~7 s de conduite à 0,57 Ko/s). **Non vérifiable en `BENCH`** : `rx_dropped` avec le Wi-Fi actif sur un bus réel.

Choix au démarrage (`app_main`) : **ordinateur détecté sur l'USB** en 1,5 s (trames SOF) → pont slcan comme avant ;
**sinon** (bornier 12 V, chargeur USB) → enregistreur `main/auto_mode.c`. Les deux n'utilisent jamais le CAN ensemble.
**Depuis `auto-13` (11/11)** : un ordinateur branché pendant l'enregistrement, présent 1 s sans interruption
(`tn_host_switch_due`), ferme la capture (secteur en RAM écrit), ferme le CAN et redémarre la carte, qui choisit alors le
pont. Pas en `BENCH=1` (ce serait une boucle). Marque en mémoire RTC : si le pont ne retrouve pas l'ordinateur après ce
redémarrage, la carte reste en autonome jusqu'à la prochaine coupure de courant. Avant, il restait sourd à l'USB jusqu'à
une coupure : sur le WiCAN, alimenté par l'OBD seul, c'était presque toujours le cas.

- Trajet : commence au premier régime ≥ 300 tr/min lu dans `186`, finit après 2 min moteur coupé (start/stop
  compris), **5 s si un Wi-Fi connu a été vu dans les 45 s** (20 s jusqu'à `auto-4`, changé le 09/11 à ma demande), ou 10 s de bus muet. Un arrêt de plus de 5 s à portée du Wi-Fi coupe donc le trajet en deux (accepté ; *le 09/11, aucun arrêt moteur de 3 s ou plus en cours de route sur 6 trajets, soit 1 h de conduite*). Mesuré en `auto-4` à la maison (2 trajets, RSSI -80 à -86 dBm) : 41 à 45 s entre l'arrêt du moteur et la réception, dont 22 à 27 s après la fermeture du trajet (recherche, connexion, envoi). Rien n'est écrit contact mis moteur arrêté.
- Gardé : requêtes et réponses 7E0/7E8, et les trames diffusées de `definitions.yaml` à leur `min_period`
  (`components/tripcore/include/poll_table.h`, généré par `tools/gen_tables.py`). Mesuré sur le trajet du 07/11 :
  28 819 trames sur 718 533, **0,57 Ko/s, soit ~7 h de conduite** dans le journal ; statistiques identiques à l'original.
- Journal : partition `trips` de 14,6 Mo (`partitions.csv`), secteurs de 4 Ko avec CRC, circulaire, sans système de
  fichiers (`components/tripcore`). Coupure de courant : moins d'un secteur perdu. Journal plein : le plus ancien trajet
  non envoyé est écrasé, compté dans l'état.
- **Écoute seule par défaut** (TWAI sans broche TX). `POLL=1` (NVS) : interroge la table de `definitions.yaml`
  moteur tournant seulement, une requête à la fois, 50 ms au moins, chaque trame passée par `slcan_tx_allowed` ;
  arrêt au bus-off, à un état d'erreur ou au refus du service (NRC 0x11).
- Envoi (`net_task`, décisions dans `components/tripcore/tripnet.c`) : **dès qu'un Wi-Fi connu est visible, moteur tournant compris**, jamais le trajet en cours.
  Recherche toutes les 30 s (trajet en cours ou travail à faire) et aussitôt à la fermeture d'un trajet ; jusqu'à 4 réseaux, le plus fort est rejoint. `PUT /api/trip` avec
  l'empreinte SHA-256 ; effacé seulement si le NAS renvoie la même empreinte. `POST /api/device` avant chaque envoi (`state: uploading`) et à la fin : seul retour d'état, pas de console.
- Lecture du journal pour l'envoi : **secteur par secteur** (`tc_ring_read_sector`), le verrou ne couvre qu'un secteur. L'ancienne `tc_ring_read` relisait tout depuis le début à chaque bloc de 2 Ko (quadratique) :
  invisible sur 14 Ko, mais elle aurait bloqué l'enregistrement sur un vrai trajet. Balayage des en-têtes sans verrou (`pending_count`).
- LED verte « RS485 » (GPIO17, 0 = allumée ; GPIO21 maintenu à 0 ; *schéma lu le 08/11*) : lente = recherche avec trajets en attente, rapide = envoi, fixe 5 s = fini, 3 impulsions = échec, éteinte sinon. Enregistreur seulement, jamais en mode pont. WiCAN Pro, LED RGB : `led.md`.
- Heure : pas d'horloge réglée (le PCF85063 de la carte n'est pas utilisé). À chaque démarrage, `GET /api/health` donne l'heure et un repère `TC_EV_TIME_ANCHOR` est écrit dans le trajet en cours :
  l'heure reste exacte après une coupure. Trajet entièrement hors Wi-Fi : daté par le compteur de minutes du véhicule (trame `350`, gardée toutes les 30 s), voir `../docs/synchro.md`.
- Réception CAN en IRAM (`CONFIG_TWAI_ISR_CACHE_SAFE`) : elle continue pendant les écritures en flash (vérifié
  à l'édition des liens : rappels en 0x4037…, `__umoddi3` en ROM).

Réglage : `tools/provision.py` (Wi-Fi, réseaux en plus `WIFI_SSID_1` à `_3`, NAS, jeton, `POLL`, `BENCH`) depuis `~/.config/voiture-ecu/board.env`.
**Essai sans voiture** : `BENCH=1`, carte sur un chargeur USB, trajet simulé de 90 s, puis envoi au NAS.
Câblage en autonome : bornier 7–36 V sur la broche 16 (+12 V) et la 4 (masse), **USB débranché**.
Tests hôte : `make -C test/host` (tripcore : 154 vérifications, 99 % des lignes).

### Installation (décisions du 07/11 et du 08/11, notes du projet, `plan-upload.md`)

- **Installation temporaire** jusqu'au WiCAN : ne pas sur-investir, la réception sur le NAS est ce qui resservira.
- **Alimentation par l'allume-cigare** (adaptateur USB 5 V, pas le bornier) : la carte démarre en autonome (pas de
  trames USB d'un ordinateur). *Prise permanente ou coupée avec le contact : à vérifier sur la Sandero* (adaptateur
  avec voyant, clé retirée, attendre 30 min).
- **LED** (*schéma Waveshare lu le 08/11 ; clignotement vu sur la carte le 08/11 pendant les essais `auto-2`, motif fixe de 5 s non observé isolément*) : le vert de la LED2 (« RS485 », bicolore) a son anode au
  3V3 et sa cathode sur TXD1 = **GPIO17** par 470 Ω : GPIO17 à 0 l'allume. Port RS485 inutilisé ; garder RS485_EN (GPIO21) à 0.
  Le bleu (RXD1) et la LED3 (TXD2/RXD2, CAN) sont sur des lignes du CAN ou des sorties de l'isolateur : pas pilotables librement.
- **Alimentation** (même schéma) : XL1509 (ON/OFF à la masse), B0505LS isolé, TJA1051 (S à SGND) et isolateur π163E31 sont
  **toujours alimentés**, sans commande GPIO : le deep sleep de l'ESP32 ne les coupe pas. Plancher estimé 10 à 20 mA sous 12 V, *à mesurer*.
- RTC PCF85063 : SCL = GPIO38, SDA = GPIO39, INT = GPIO40 (table du schéma) ; sans pile sur J7, l'heure se perd à la coupure.
