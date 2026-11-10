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

Après un reset logiciel ou par esptool, `gpio_hold` garde SEL à 1 : esptool reste sur le même port.

## Reprendre la main

- **Firmware qui répond** : flash normal ci-dessus.
- **USB natif absent** : `tools/wican_secours.py`. WiCAN débranché de l'OBD, USB-C au laptop, lancer le script, brancher
  l'OBD. Il saisit Serial-A avant ModemManager (TIOCEXCL), tient l'ESP32 en reset par RTS, le met en mode
  téléchargement et flashe le build WiCAN. Avec la fenêtre de 3 s, la course est facile ; sans elle (firmwares du
  10/11 avant 17:20), elle a été gagnée du premier coup.
- **Dernier recours** : GPIO0 à la masse à la mise sous tension, sur le connecteur 6 broches interne (EN, TX0, RX0,
  GPIO0, GND, 3V3) : boîtier à ouvrir.
- **Retour à l'usine** : `esptool -p <port> write-flash 0 ~/.local/share/voiture-ecu/wican-usine/flash-16M.bin`.

## Vérifié le 10/11/2026 (voiture, prise OBD, branche `wican-pro`)

- `V`, `N`, `XI` répondent (`XI auto-12-wican …`).
- **Contact mis, écoute seule (`L`)** : environ 1 300 trames/s, **46 identifiants** dont `350` à 10 Hz et `66A`.
  Comptes par identifiant stables d'un essai à l'autre à 1-2 trames près : pas de perte mesurable.
- **Contact coupé depuis longtemps** : bus muet. Broche RX tenue à 1 même avec un tirage vers le bas, aucun front
  sur 1 s d'échantillonnage (diagnostic temporaire `XR`, retiré depuis). Le `350` « contact coupé compris » de
  `../../trames.md` vaut donc pour les minutes qui suivent la coupure, pas pour une voiture endormie.
- **Puce OBD en reset ou en marche** : réception identique (12 990 / 12 978 trames en 10 s). Défaut retenu : reset
  (`CONFIG_DCIPHER_WICAN_OBD_CHIP_RESET`), elle ne peut rien acquitter.
- Transceiver forcé actif dès le démarrage : aucune différence (essai temporaire, annulé).

## Pièges et questions ouvertes

- **Statut `F` en écoute seule** : 0x24 (*error passive*) même sur bus muet, et 0x80 chaque seconde contact mis. Sur
  le S3, la HAL (`twai_hal_v1.c`) rend le bit ES du contrôleur comme *error passive*, et les erreurs de CRC ne
  lèvent aucun des bits que nous traduisons. Cause des erreurs *non trouvée* : à comparer avec la Waveshare en écoute
  seule sur le même bus.
- **Pas de veille** dans notre firmware : sur la prise OBD (+ permanent), le boîtier reste alimenté. Le débrancher
  après chaque session tant que la veille n'est pas écrite (tension batterie sur GPIO4).
- LED (AW2023) et mode autonome (Wi-Fi, NAS) : compilés, **pas encore essayés** sur le WiCAN. NVS vide : à
  provisionner (`tools/provision.py`) avant tout envoi.
- ModemManager sonde chaque nouveau `ttyACM` pendant plusieurs secondes : `EBUSY` passager.
