# Firmware dCipher sur le WiCAN Pro

Matériel, firmware d'usine et sauvegarde : `../../wican-pro.md` (notes hors dépôt). Ici : construire, flasher,
reprendre la main, et ce qui a été vérifié sur l'appareil.

## Construire, flasher

```sh
BOARD=wican ./idf.sh build                  # build dans ~/.cache/voiture-ecu/firmware-build-wican/
BOARD=wican ./idf.sh -p /dev/ttyACM0 flash  # WiCAN sur 12 V (prise OBD), USB-C au laptop
```

Le WiCAN ne s'alimente **pas** par l'USB-C : 12 V sur la broche 16 obligatoire. `/dev/ttyACM0` est l'USB natif de
l'ESP32 (`303a:1001`, comme la Waveshare) : `slcand`, `dcipher board` et le reste ne changent pas.

## Aiguillage USB (`main/board.c`)

L'USB-C passe par un PI3USB102E : SEL (GPIO11) = 0 → CH342F (deux ports, Serial-A = UART0 avec reset auto par
DTR/RTS), 1 → USB natif. Au démarrage :

1. **démarrage à froid** (mise sous tension, EN) : 3 s avec l'USB-C laissé au CH342F, **fenêtre de secours** ;
2. D+/D− tirés à la masse, SEL = 1 maintenu par `gpio_hold`, 250 ms, puis D+ tiré au 3V3 (forçage laissé actif) :
   l'hôte voit le CH342F partir et l'USB natif arriver.

Après un reset logiciel ou par esptool, `gpio_hold` garde SEL à 1 : esptool reste sur le même port. Flash par l'USB
natif réussi ainsi (*vérifié le 10/11*).

Raisons de ces étapes (*vues le 10/11*) : sans D+/D− tirés à la masse pendant la bascule, l'USB natif garde D+ haut ;
l'hôte ne voit aucune déconnexion et continue de parler au CH342F, qui ne répond plus (`EPROTO`). Lever seulement le
forçage à la fin laissait D+ sans tirage : l'USB natif n'apparaissait plus. Fenêtre de secours ajoutée le 10/11
après un firmware devenu injoignable.

## Reprendre la main

- **Firmware qui répond** : flash normal ci-dessus.
- **USB natif absent** : `tools/wican_secours.py`. WiCAN débranché de l'OBD, USB-C au laptop, lancer le script, brancher
  l'OBD. Il saisit Serial-A avant ModemManager (TIOCEXCL), tient l'ESP32 en reset par RTS, le met en mode
  téléchargement et flashe le build WiCAN. Avec la fenêtre de 3 s, la course est facile ; sans elle (firmwares du
  10/11 avant 17:20), elle a été gagnée du premier coup.
- **Dernier recours** : GPIO0 à la masse à la mise sous tension, sur le connecteur 6 broches interne (EN, TX0, RX0,
  GPIO0, GND, 3V3) : boîtier à ouvrir.
- **Retour à l'usine** : `esptool -p <port> write-flash 0 ~/.local/share/voiture-ecu/wican-usine/flash-16M.bin`.

## Vérifié le 11/11/2026 (voiture, contact coupé, branche `host-switch`)

- **Démarrage à froid avec le laptop déjà branché** : CH342F 3 s (09:13:52 → :55), puis USB natif, **pont slcan**.
- **Laptop branché après l'OBD** : `auto-12` restait en autonome, sourd à l'USB (écriture bloquée côté laptop). Corrigé
  en `auto-13` (`autonome.md`) : USB natif à 09:22:14.33, redémarrage à :16.06, pont à :16.55, `V` et `XI auto-13-wican`
  répondent, journal intact. Contact mis (09:24) : capture ouverte fermée et écrite avant le redémarrage (session 2,
  136 octets). *Non éprouvé* : garde contre les boucles.
- **Erreurs de bus en écoute seule** : moteur tournant, 46 identifiants, `FA4` chaque seconde en `auto-13`. Diagnostic
  temporaire (type d'erreur par le pilote, trames avant et après) : erreur isolée, rafale de 8 à 22 erreurs de forme en
  moins de 0,6 ms, puis 5 à 9 ms sans trame alors que le bus en porte une toutes les 0,8 ms : le WiCAN décroche seul.
  Contact coupé, bus encore éveillé (25 identifiants), 10 s par essai, même bus : SJW 1 → 4 626 erreurs et ~24 `29A`
  perdues sur ~505 ; **SJW 3 → 0 erreur, 0 perte** ; SJW 1 à nouveau → 4 833 erreurs, ~29 perdues. `auto-14` (SJW 3) :
  15 s de `F24` sans `0x80`, 757 `29A` consécutives. **Moteur tournant** (09:38) : 20 s de `F24` sans `0x80`,
  26 662 trames (25 971 en `auto-13` dans les mêmes conditions), 46 identifiants, 1 008 `29A` consécutives, 0 perdue.
  Démarrage du moteur sans redémarrage du WiCAN (aucune déconnexion USB).
  Le registre de capture relu dans `on_error` n'est pas fiable (déjà la capture suivante en rafale) : se fier aux
  drapeaux du pilote.

## Vérifié le 10/11/2026 (voiture, prise OBD, branche `wican-pro`)

- `V`, `N`, `XI` répondent (`XI auto-12-wican …`).
- **Contact mis, écoute seule (`L`)** : environ 1 300 trames/s, **46 identifiants** dont `350` à 10 Hz et `66A`.
  Comptes par identifiant stables d'un essai à l'autre à 1-2 trames près : pas de perte mesurable.
- **Contact coupé depuis longtemps** : bus muet. Broche RX tenue à 1 même avec un tirage vers le bas, aucun front
  sur 1 s d'échantillonnage (diagnostic temporaire `XR`, retiré depuis). Le `350` « contact coupé compris » de
  `../../trames.md` vaut donc pour les minutes qui suivent la coupure, pas pour une voiture endormie.
- **Puce OBD en reset ou en marche** : réception identique (12 990 / 12 978 trames en 10 s, contact mis, mêmes indicateurs). Défaut retenu : reset
  (`CONFIG_DCIPHER_WICAN_OBD_CHIP_RESET`), elle ne peut rien acquitter.
- Transceiver forcé actif dès le démarrage : aucune différence (essai temporaire, annulé).

## Pièges et questions ouvertes

- **Statut `F` en écoute seule** (*résolu le 11/11*) : `0x24` est voulu, la HAL met le REC à 128 en écoute seule
  (erratum `TWAI_LL_HAS_LOM_DOM_ISSUE` du S3, `twai_hal_v1.c` l. 150-156) ; `0x80` venait du SJW à 1 quantum, corrigé
  en `auto-14` (`README.md`, « Timing du bit »). Les erreurs de CRC ne lèvent toujours aucun bit de `F`.
- **Veille** : écrite en `auto-15` d'après wican-fw, corrigée en `auto-16` (`veille.md` : la broche d'état de la puce
  OBD était lue à l'envers, la puce finissait en reset au lieu de dormir). Veille forcée (`XS`) et déclenchement naturel éprouvés de bout
  en bout le 11/11 ; consommation non mesurée (~1 mA attendu comme wican-fw, estimation). Laissé sur l'OBD la nuit du 11 au 12/11 :
  capture du matin ouverte 2 s après un démarrage neuf, donc réveil de veille (*vérifié le 12/11*) ; plus de
  débranchement systématique (décision du 12/11).
- LED d'état (`led.md`, `auto-17`, écrite le 11/11) et mode autonome (Wi-Fi, NAS) : **essayés le 11/11** : trajet sans laptop à midi, envoi à 14:12,
  direct à 14:30, deux trajets envoyés au retour l'après-midi (`direct-essais.md`). NVS vide jusqu'au premier trajet
  autonome (`led.md`) : provisionnement (`tools/provision.py`) indispensable avant tout envoi. **Provisionné le 11/11 à 14:09** depuis `board.env` (`POLL=1`, `BENCH=0`) ; *vérifié le 11/11* : `esptool verify-flash 0x9000 board-nvs.bin` conforme sur le WiCAN (MAC 44:bd:8d:72:9c:94). **Premier envoi réussi le 11/11 à 14:12** (*vérifié sur le NAS* : `uploads_ok 2`, `pending 0`, RSSI −80 dBm ; trajets `20261111T105558Z`, 50 s au ralenti, et `20261111T110630Z`, 5 min 30, 1,5 km, 48 km/h au plus). Couleurs pendant l'envoi : `led.md`.
  Sur le WiCAN, le provisionnement se fait **sur la prise OBD** (pas d'alimentation par l'USB-C), contact coupé, comme
  le flash : le « SANS bus CAN » de `provision.py` vise la Waveshare. Il n'écrit que la NVS (0x9000, même table de
  partitions) : le journal, donc le trajet du 11/11, reste et part à la première connexion. **WiCAN en veille (LED
  éteinte) : brancher le laptop ne le réveille pas**, pas de `/dev/ttyACM0`, le noyau voit un appareil qui ne répond pas
  (`device descriptor read/64, error -71`, puis `unable to enumerate`, *vu le 11/11 à 14:06*). Le débrancher puis le
  rebrancher sur l'OBD, laptop déjà branché : démarrage à froid, pont, pas de veille tant que le laptop est là (`veille.md`). `board.env` est en
  `POLL=1` (*lu le 11/11*) : interrogation depuis le WiCAN éprouvée sur trois trajets le 11/11 (`direct-essais.md`).
- ModemManager sonde chaque nouveau `ttyACM` pendant plusieurs secondes : `EBUSY` passager.
