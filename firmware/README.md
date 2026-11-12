# Firmware — pont slcan USB ↔ CAN et enregistreur autonome (ESP32-S3)

Deux cartes, choisies à la compilation (`main/board.h`) : Waveshare ESP32-S3-RS485-CAN (défaut) et WiCAN Pro
(`BOARD=wican ./idf.sh …`, dossier de build `~/.cache/voiture-ecu/firmware-build-wican/` ; matériel dans
`../../wican-pro.md`). Ce qui suit décrit la Waveshare sauf mention contraire.

Carte Waveshare ESP32-S3-RS485-CAN. ESP-IDF **v6.0.3**, nouveau pilote TWAI
(`esp_twai_onchip.h`), USB-Serial-JTAG natif. Côté Linux : `/dev/ttyACM0`,
puis `slcand` → `can0`.

Schémas des tâches et du protocole : [`../docs/architecture.md`](../docs/architecture.md#13-firmware), [`../docs/protocoles.md`](../docs/protocoles.md#8-slcan).

## Brochage (vérifié le 03/11/2026)

| Signal | GPIO | Source |
|---|---|---|
| TWAI TX → transceiver | 15 | démo Waveshare `WS_GPIO.h` (`TXD2`) **et** schéma (table GPIO, colonne CAN) |
| TWAI RX ← transceiver | 16 | idem (`RXD2`) |
| USB D− / D+ | 19 / 20 | schéma (`USB_N`/`USB_P`, aucun pont CH340/CP210x) |

Transceiver **TJA1051T/3** derrière isolation numérique + alimentation isolée,
TVS SM24CANB, 120 Ω sur cavalier (à laisser **ouvert**).

## Fichiers

| Fichier | Rôle |
|---|---|
| `components/slcan/` | Protocole slcan + garde lecture seule, C pur sans ESP-IDF |
| `components/tripcore/` | Journal, trajets (`tripcore`), décisions réseau et LED (`tripnet`), service USB (`tripusb`), C pur |
| `main/main.c` | TWAI, USB, tâches FreeRTOS |
| `main/board.{h,c}` | Broches, veille du transceiver, LED, puce OBD et tension batterie selon la carte |
| `main/status_led.c`, `tn_led_rgb` dans `tripnet.c` | LED d'état, couleurs et motifs : `led.md` |
| `main/sleep_mode.c`, `components/tripcore/tripsleep.c` | Veille du WiCAN Pro, d'après wican-fw (GPL-3.0) : `veille.md` |
| `main/archive_sd.c`, `components/tripcore/tcarchive.c` | Archive du bus entier sur la microSD du WiCAN Pro : `microsd.md` |
| `sdkconfig.wican` | Ajout pour le WiCAN Pro (`CONFIG_DCIPHER_BOARD_WICAN_PRO`) |
| `sdkconfig.defaults` | Seule config versionnée (console sur UART0, USB réservé à slcan) |
| `idf.sh` | Enveloppe d'`idf.py` : build et sdkconfig dans `~/.cache/voiture-ecu/` |
| `test/host/` | Tests hôte du cœur slcan (`make`), gcc + gcov + ASan/UBSan |
| `test/banc_autotest.py` | Validation sur la vraie carte, sans voiture |
| `essais/medianav-ncm/` | Sonde à part (phase 4) : la Waveshare en carte réseau USB face au MediaNav, son `README.md` |

## Protocole

Lawicel standard (`S6 O L C t T r R V N F Z M m`), avec ces écarts :

- **seul `S6` (500 kbit/s)** est accepté, les autres vitesses → BELL ;
- **`Y`** (non standard) : ouverture en auto-test TWAI (émission sans ACK +
  relecture de ses propres trames) — pour le banc uniquement ;
- `C` est idempotent (le noyau l'envoie à l'ouverture) ;
- émission acceptée → `z\r` / `Z\r`, refusée → BELL (`\a`) ;
- **`X…`** (non standard) : commandes de service, canal fermé seulement (`autonome.md`, `microsd.md` pour `XD` et
  `XT erase`).

## Sécurité codée dans le firmware

- **Garde lecture seule** (`slcan_tx_allowed`) : n'émet que des trames 11 bits
  vers 0x7DF / 0x7E0–0x7E7, trame unique ISO-TP de service 0x01, 0x03, 0x09,
  0x19 ou 0x22, ou contrôle de flux. Tout le reste → BELL, rien sur le bus.
  Ajouter un service (ex. 0x10, 0x3E si un DID l'exige au J4) = décision
  consciente : modifier `ALLOWED_SERVICES` ici **et** dans `whitelist.py`.
- **Écoute seule** : le TWAI est créé sans broche TX (`tx = GPIO_NUM_NC`) ;
  GPIO15 reste un GPIO simple au niveau haut (récessif). Idem au démarrage et
  après chaque fermeture. Niveau posé avant d'activer la sortie (`output`,
  `main/board.c`) : jusqu'au 10/11, TX passait en sortie puis à 1, avec une
  impulsion dominante possible entre les deux.
- Pas de reprise automatique après bus-off ; **16 tentatives d'émission au plus**,
  comptées par le firmware (`SLCAN_TX_MAX_ATTEMPTS`, `tx_retry_pending`).
- Non vérifié : état de la ligne TX pendant les ~100 ms de démarrage avant
  `app_main` (dépend des tirages de la carte et de l'isolateur).

## Construire, tester, flasher

```sh
cd ~/Nextcloud/cld/voiture-ecu/firmware
make -C test/host                       # tests hôte (sans ESP-IDF)
make -C essais/medianav-ncm/test         # tests hôte de la sonde NCM
./idf.sh set-target esp32s3             # une fois
./idf.sh build
./idf.sh -p /dev/ttyACM0 flash          # carte branchée en USB-C, SANS bus CAN
../.venv/bin/python test/banc_autotest.py --sans-voiture /dev/ttyACM0
```

Autotest : cavalier 120R **fermé**, à rouvrir avant la voiture (*vérifié le 07/11* :
17/20 et indicateurs 0xE4 cavalier ouvert, tout passe cavalier fermé). Explication
probable, *non vérifiée* : sans terminaison, la ligne revient trop lentement au niveau récessif.

Si le flash échoue (port absent) : maintenir BOOT, appuyer RESET, relâcher BOOT.
Le ROM du S3 écrit quelques lignes sur l'USB au reset : ouvrir `slcand` après.

## Réception USB sans perte (corrigé le 03/11/2026)

Le pilote USB-Serial-JTAG d'ESP-IDF v6.0.3 vide la FIFO dans son
interruption et **jette le paquet** si son tampon est plein
(`usb_serial_jtag.c` l. 149-150, retour ignoré) : mesuré, 33 commandes sur 200
perdues dans une rafale d'un bloc, et deux moitiés de lignes pouvaient se
recoller. Correctif : interruption de réception coupée, `host_task` lit la
FIFO elle-même (`usb_serial_jtag_ll_read_rxfifo`) au rythme du traitement →
FIFO pleine = NAK USB, l'hôte attend. Émission : pilote ESP-IDF inchangé.
Pool d'émission plein : attente jusqu'à 20 ms au lieu d'un BELL (le noyau
slcan ignore les BELL, un refus serait une perte silencieuse).

## Émission sur bus chargé (corrigé le 07/11/2026)

`fail_retry_cnt` valait 3, « 3 tentatives » d'après mon commentaire : **faux**. Sur
le S3, `twai_hal_v1.c` (v6.0.3) fait `.ss = retry_cnt != -1` : toute valeur ≠ -1
est un **tir unique**, et -1 répète à l'infini. Une perte d'arbitrage abandonnait
donc la trame, et nos 0x7xx sont les moins prioritaires. Vu sur la voiture : 7DF
perdue (indicateurs 0xC0), réponse VIN coupée après la première trame.
Correctif : tir unique matériel, reprise par `host_task`, bornée.
Le bit 0x80 (F) signale une erreur de bus ou une trame perdue après 16 tentatives ;
0x40 seul (arbitrage perdu puis repris) est normal.

## Timing du bit (corrigé le 11/11/2026, `auto-14`)

Le pilote calculait 20 quanta de 100 ns, échantillon à 85 % (pas les 87,5 % demandés) et **SJW = 1 quantum**
(`esp_twai.c` : `phase_seg2 >> 1`). Sur la Sandero, le WiCAN décrochait alors des centaines de fois par seconde (erreur,
rafale d'erreurs de forme, 5 à 9 ms sourd) et perdait 4 à 5 % des trames, en écoute seule. `main.c` impose maintenant
le même bit avec **SJW = 3** (`CAN_TIMING`, `twai_node_reconfig_timing`) : 0 erreur, 0 perte (mesures dans `wican.md`).
**Waveshare** : même code, donc mêmes réglages depuis 03/11 ; ses `0x80` vus en voiture viennent probablement de là
(*non vérifié*, bornier à réparer). En mode normal (`POLL=1`, `O`), un nœud *error active* qui décroche envoie des
trames d'erreur actives sur le bus de la voiture : *possible* pendant J1 et les trajets `POLL=1`, non revérifiable.
`F24` en écoute seule est normal : la HAL met le REC à 128 (erratum `TWAI_LL_HAS_LOM_DOM_ISSUE` du S3).

## État (vérifié le 03/11/2026 sur la carte, avant ce correctif)

- Compilé sans avertissement (binaire 196 Ko), flashé ; puce ESP32-S3
  rév. 0.2, PSRAM 8 Mo, MAC a4:cb:8f:d7:cf:4c.
- `banc_autotest.py` : **15/15**, dont la relecture en auto-test (valide
  GPIO15/16 + transceiver sur le matériel), les refus de la garde, et une
  rafale de 200 commandes d'un bloc : 200 acceptées, 200 relues, 0 refus.
- Tests hôte : 102 vérifications, 100 % des lignes, 86 % des branches.
- Pas encore testé : `slcand`/`can0` (sudo), bus réel, émission sans ACK
  (bus vide en mode normal), comportement en bus-off.

## Enregistrement autonome, envoi Wi-Fi, service USB

Voir `autonome.md`.
