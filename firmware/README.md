# Firmware — pont slcan USB ↔ CAN et enregistreur autonome (ESP32-S3)

Deux cartes, choisies à la compilation (`main/board.h`) : Waveshare ESP32-S3-RS485-CAN (défaut) et WiCAN Pro
(`BOARD=wican ./idf.sh …`, dossier de build `~/.cache/voiture-ecu/firmware-build-wican/`, voir `wican.md`). Ce qui
suit décrit la Waveshare sauf mention contraire.

ESP-IDF **v6.0.3**, nouveau pilote TWAI (`esp_twai_onchip.h`), USB-Serial-JTAG natif. Côté Linux : `/dev/ttyACM0`,
puis `slcand` → `can0`.

Schémas des tâches et du protocole : [`../docs/architecture.md`](../docs/architecture.md#12-firmware),
[`../docs/protocoles.md`](../docs/protocoles.md#8-slcan).

## Brochage (Waveshare)

| Signal | GPIO | Source |
|---|---|---|
| TWAI TX → transceiver | 15 | démo Waveshare `WS_GPIO.h` (`TXD2`) **et** schéma (table GPIO, colonne CAN) |
| TWAI RX ← transceiver | 16 | idem (`RXD2`) |
| USB D− / D+ | 19 / 20 | schéma (`USB_N`/`USB_P`, aucun pont CH340/CP210x) |

Transceiver **TJA1051T/3** derrière isolation numérique + alimentation isolée, TVS SM24CANB, 120 Ω sur cavalier (à
laisser **ouvert** sur la voiture, dont le bus est déjà terminé).

## Fichiers

| Fichier | Rôle |
|---|---|
| `components/slcan/` | Protocole slcan + garde lecture seule, C pur sans ESP-IDF |
| `components/tripcore/` | Captures et liste d'interrogation (`tripcore`), décisions réseau et LED (`tripnet`), veille (`tripsleep`), archive en anneau (`tcarchive`), C pur |
| `main/main.c` | TWAI, USB, tâches FreeRTOS |
| `main/board.{h,c}` | Broches, veille du transceiver, LED, puce OBD et tension batterie selon la carte |
| `main/auto_mode.c` | Enregistreur autonome : `autonome.md` |
| `main/status_led.c`, `tn_led_rgb` dans `tripnet.c` | LED d'état, couleurs et motifs : `led.md` |
| `main/sleep_mode.c`, `components/tripcore/tripsleep.c` | Veille du WiCAN Pro, d'après wican-fw (GPL-3.0) : `veille.md` |
| `main/archive.c`, `components/tripcore/tcarchive.c` | Archive du bus entier : microSD du WiCAN Pro, sinon mémoire interne (`microsd.md`) |
| `main/poll_plan.c` | Liste d'interrogation reçue du NAS, gardée en NVS (`autonome.md`) |
| `main/board_service.c` | Commandes de service USB `X…` (`autonome.md`) |
| `sdkconfig.wican` | Ajout pour le WiCAN Pro (`CONFIG_DCIPHER_BOARD_WICAN_PRO`) |
| `sdkconfig.defaults` | Seule config versionnée (console sur UART0, USB réservé à slcan) |
| `idf.sh` | Enveloppe d'`idf.py` : build et sdkconfig dans `~/.cache/voiture-ecu/` |
| `test/host/` | Tests hôte des composants C purs (`make`), gcc + gcov + ASan/UBSan |
| `test/banc_autotest.py` | Validation sur la vraie carte, sans voiture |
| `essais/medianav-ncm/` | Sonde à part : la Waveshare en carte réseau USB face au MediaNav, son `README.md` |

## Protocole

Lawicel standard (`S6 O L C t T r R V N F Z M m`), avec ces écarts :

- **seul `S6` (500 kbit/s)** est accepté, les autres vitesses → BELL ;
- **`Y`** (non standard) : ouverture en auto-test TWAI (émission sans ACK + relecture de ses propres trames) — pour le
  banc uniquement ;
- `C` est idempotent (le noyau l'envoie à l'ouverture) ;
- émission acceptée → `z\r` / `Z\r`, refusée → BELL (`\a`) ;
- **`X…`** (non standard) : commandes de service, canal fermé seulement (`autonome.md`, `veille.md`, `microsd.md`).

## Sécurité codée dans le firmware

- **Garde lecture seule** (`slcan_tx_allowed`) : n'émet que des trames 11 bits vers 0x7DF / 0x7E0–0x7E7, trame unique
  ISO-TP de service 0x01, 0x03, 0x09, 0x19 ou 0x22, ou contrôle de flux. Tout le reste → BELL, rien sur le bus.
  Ajouter un service (ex. 0x10, 0x3E si un DID l'exige) = décision consciente : modifier `ALLOWED_SERVICES` ici **et**
  dans `src/dcipher/core/whitelist.py`.
- **Écoute seule** : le TWAI est créé sans broche TX (`tx = GPIO_NUM_NC`) ; GPIO15 reste un GPIO simple au niveau haut
  (récessif), au démarrage comme après chaque fermeture. Le niveau est posé avant d'activer la sortie (`output`,
  `main/board.c`) : aucune impulsion dominante entre les deux.
- Pas de reprise automatique après bus-off ; **16 tentatives d'émission au plus**, comptées par le firmware
  (`SLCAN_TX_MAX_ATTEMPTS`, `tx_retry_pending`).
- Avant `app_main` (~100 ms de démarrage), le firmware ne pilote pas la ligne TX : son état dépend des tirages de la
  carte et de l'isolateur.

## Construire, tester, flasher

```sh
cd firmware
make -C test/host                       # tests hôte (sans ESP-IDF)
make -C essais/medianav-ncm/test         # tests hôte de la sonde NCM
./idf.sh set-target esp32s3             # une fois
./idf.sh build
./idf.sh -p /dev/ttyACM0 flash          # carte branchée en USB-C, SANS bus CAN
../.venv/bin/python test/banc_autotest.py --sans-voiture /dev/ttyACM0
```

Autotest : cavalier 120R **fermé** (sans bus, il faut 120 Ω entre H et L), à rouvrir avant la voiture.

Si le flash échoue (port absent) : maintenir BOOT, appuyer RESET, relâcher BOOT. Le ROM du S3 écrit quelques lignes sur
l'USB au reset : ouvrir `slcand` après.

## Réception USB sans perte

Le pilote USB-Serial-JTAG d'ESP-IDF v6.0.3 vide la FIFO dans son interruption et **jette le paquet** si son tampon est
plein (`usb_serial_jtag.c`, retour de `xRingbufferSendFromISR` ignoré) : une rafale de l'hôte perdrait des commandes, et
deux moitiés de lignes pourraient se recoller. L'interruption de réception est donc coupée : `host_task` lit la FIFO
elle-même (`usb_serial_jtag_ll_read_rxfifo`) au rythme du traitement → FIFO pleine = NAK USB, l'hôte attend. Émission :
pilote ESP-IDF inchangé. Pool d'émission plein : attente jusqu'à 20 ms au lieu d'un BELL (le noyau slcan ignore les
BELL, un refus serait une perte silencieuse).

## Émission sur bus chargé

Sur le S3, `twai_hal_v1.c` (v6.0.3) fait `.ss = retry_cnt != -1` : toute valeur de `fail_retry_cnt` autre que -1 donne
un **tir unique**, et -1 répète à l'infini. Une perte d'arbitrage abandonnerait la trame, et nos 0x7xx sont les moins
prioritaires du bus. Le firmware demande donc un tir unique au matériel et reprend lui-même l'émission depuis
`host_task`, 16 fois au plus. Le bit 0x80 de `F` signale une erreur de bus ou une trame perdue après 16 tentatives ;
0x40 seul (arbitrage perdu puis repris) est normal.

## Timing du bit

Le calcul du pilote donne 20 quanta de 100 ns, échantillon à 85 %, mais **SJW = 1 quantum** (`esp_twai.c` :
`phase_seg2 >> 1`) : trop court pour suivre le bus de la voiture, le contrôleur décroche (erreur, rafale d'erreurs de
forme, quelques ms sourd) et perd des trames, même en écoute seule. `main.c` impose le même bit avec **SJW = 3**
(`CAN_TIMING`, `twai_node_reconfig_timing`), sur les deux cartes. En mode normal (`POLL=1`, `O`), un nœud *error active*
qui décroche enverrait des trames d'erreur actives sur le bus : c'est l'autre raison de ce réglage.
`F24` en écoute seule est normal : la HAL met le REC à 128 (erratum `TWAI_LL_HAS_LOM_DOM_ISSUE` du S3).

## Enregistrement autonome, envoi au NAS, service USB

Voir `autonome.md`.
