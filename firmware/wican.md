# Firmware dCipher sur le WiCAN Pro

Construire, flasher, reprendre la main, et ce qui distingue le WiCAN Pro de la Waveshare.

## Construire, flasher

```sh
BOARD=wican ./idf.sh build                  # build dans ~/.cache/voiture-ecu/firmware-build-wican/
BOARD=wican ./idf.sh -p /dev/ttyACM0 flash  # WiCAN sur 12 V (prise OBD), USB-C au laptop
```

Le WiCAN ne s'alimente **pas** par l'USB-C : 12 V sur la broche 16 obligatoire. `/dev/ttyACM0` est l'USB natif de
l'ESP32 (`303a:1001`, comme la Waveshare) : `slcand`, `dcipher board` et le reste ne changent pas. Le réglage par
`tools/provision.py --flash` se fait de même sur la prise OBD, contact coupé ; il n'écrit que la NVS (0x9000, même table
de partitions) : le journal reste et part à la première connexion.

## Aiguillage USB (`main/board.c`)

L'USB-C passe par un PI3USB102E : SEL (GPIO11) = 0 → CH342F (deux ports, Serial-A = UART0 avec reset auto par
DTR/RTS), 1 → USB natif. Au démarrage :

1. **démarrage à froid** (mise sous tension, EN) : 3 s avec l'USB-C laissé au CH342F, **fenêtre de secours** ;
2. D+/D− tirés à la masse, SEL = 1 maintenu par `gpio_hold`, 250 ms, puis D+ tiré au 3V3 (forçage laissé actif) :
   l'hôte voit le CH342F partir et l'USB natif arriver.

Après un reset logiciel ou par esptool, `gpio_hold` garde SEL à 1 : esptool reste sur le même port et flashe par l'USB
natif.

Raisons de ces étapes : sans D+/D− tirés à la masse pendant la bascule, l'USB natif garde D+ haut ; l'hôte ne voit
aucune déconnexion et continue de parler au CH342F, qui ne répond plus (`EPROTO`). Lever le forçage à la fin laisserait
D+ sans tirage : l'USB natif n'apparaîtrait plus. La fenêtre de secours garde un accès au flash quand le firmware ne
répond plus.

## Reprendre la main

- **Firmware qui répond** : flash normal ci-dessus.
- **USB natif absent** : `tools/wican_secours.py`. WiCAN débranché de l'OBD, USB-C au laptop, lancer le script, brancher
  l'OBD. Il saisit Serial-A avant ModemManager (TIOCEXCL), tient l'ESP32 en reset par RTS, le met en mode
  téléchargement et flashe le build WiCAN pendant la fenêtre de 3 s.
- **Dernier recours** : GPIO0 à la masse à la mise sous tension, sur le connecteur 6 broches interne (EN, TX0, RX0,
  GPIO0, GND, 3V3) : boîtier à ouvrir.
- **Retour à l'usine** : `esptool -p <port> write-flash 0 ~/.local/share/voiture-ecu/wican-usine/flash-16M.bin`.

## Comportements à connaître

- **Puce OBD** : tenue en reset par défaut (`CONFIG_DCIPHER_WICAN_OBD_CHIP_RESET`), elle ne peut rien acquitter ; la
  réception CAN est la même, puce en reset ou en marche. Veille : `veille.md`.
- **Statut `F` en écoute seule** : `0x24` est normal, la HAL met le REC à 128 en écoute seule (erratum
  `TWAI_LL_HAS_LOM_DOM_ISSUE` du S3, `twai_hal_v1.c`) ; `0x80` signale des erreurs de bus (timing du bit :
  `README.md`). Les erreurs de CRC ne lèvent aucun bit de `F`. Dans `on_error`, le registre de capture n'est pas fiable
  (déjà la capture suivante en rafale) : se fier aux drapeaux du pilote.
- **WiCAN en veille (LED éteinte)** : brancher le laptop ne le réveille pas, pas de `/dev/ttyACM0` (le noyau voit un
  appareil qui ne répond pas : `device descriptor read/64, error -71`). Le débrancher puis le rebrancher sur l'OBD,
  laptop déjà branché : démarrage à froid, pont, pas de veille tant que le laptop est là.
- ModemManager sonde chaque nouveau `ttyACM` pendant plusieurs secondes : `EBUSY` passager.
