# Sonde NCM pour le MediaNav (phase 4)

La Waveshare se présente comme une **carte réseau USB (CDC-NCM)** et note ce que l'hôte en fait. Question posée :
le MediaNav Evolution (pile USB Jungo, pilote `jcdc_ncm` vu dans le paquet 9.1.3) accepte-t-il une carte réseau USB,
demande-t-il une adresse, répond-il en IP ? Contexte : `voiture-ecu/medianav/` (hors du dépôt).

- **Rien n'est modifié sur le MediaNav** : la sonde sert une adresse en DHCP (`192.168.77.0/24`, sans passerelle ni
  DNS), répond à l'ARP, puis, une fois l'adresse donnée, envoie 4 pings et tente une connexion TCP sur 21, 23, 80, 990,
  5678 et 5679 (FTP, Telnet, HTTP, ActiveSync).
- **Aucun bus de la voiture** : le TWAI n'est pas démarré (TX tenu récessif), le RS485 reste coupé.
- Chaque mise sous tension = une session, gardée en NVS (espace `sonde`, 8 dernières). L'espace `voiture` du firmware
  dCipher et le journal des trajets ne sont pas touchés : même table de partitions, `app-flash` seulement.

## Construire

TinyUSB vient du registre Espressif, versions figées, rangé hors de Nextcloud dans `~/.cache/voiture-ecu/components/`
(`esp_tinyusb` 2.4.0, `tinyusb` 0.21.0~2 ; liens dans `VERSIONS.txt` du même dossier). Le dossier `tinyusb` doit porter
ce nom exact : `esp_tinyusb` le cherche ainsi quand le gestionnaire de composants est coupé.

```sh
./ncm.sh build                       # build dans ~/.cache/voiture-ecu/firmware-build-ncm
make -C test                         # tests hôte de main/trames.c (gcc, sanitizers, gcov)
```

## Flasher, revenir au firmware dCipher

```sh
./ncm.sh -p /dev/ttyACM0 app-flash                 # Waveshare sur l'USB du laptop
cd ../.. && ./idf.sh -p /dev/ttyACM0 app-flash     # retour au firmware dCipher (auto-12)
```

Sous la sonde, l'USB natif sert à TinyUSB : le port `/dev/ttyACM0` disparaît. Pour reflasher : **maintenir BOOT, appuyer
RESET, relâcher BOOT** (mode téléchargement de la ROM), puis la commande.

## Essai au banc (PC Linux), avant la voiture

1. Brancher la Waveshare : une interface réseau apparaît (souvent `enx02dc1f000001`) et NetworkManager prend une adresse en
   `192.168.77.x` (sinon : `nmcli device connect enx02dc1f000001`).
2. `curl http://192.168.77.1/` : la session courante doit montrer le PC (DHCP, bail, ping, ports).
3. `curl http://192.168.77.1/clear` vide les sessions gardées avant de partir.

## Essai dans la voiture

1. Contact mis, MediaNav allumé. Brancher la Waveshare sur la **prise USB du MediaNav** (câble USB-A vers USB-C).
2. Regarder la LED verte pendant 2 minutes, et noter ce que l'écran affiche (message « périphérique non pris en charge » ?).
3. Débrancher, puis lire au PC (essai au banc, étapes 1 et 2) : la session « MediaNav » est la précédente.

| LED verte | Étape atteinte |
|---|---|
| éteinte | aucun hôte n'a configuré la carte |
| lente (1 Hz) | configurée par l'hôte, rien reçu |
| rapide (5 Hz) | l'hôte envoie des trames, pas d'adresse |
| fixe | adresse attribuée |
| fixe, coupure brève toutes les 2 s | l'hôte répond au ping : **liaison IP par USB établie** |

La ligne `Verdict` du compte rendu dit la même chose en une phrase. Le compteur `NCM init` reste toujours à 0 : le
pilote NCM de TinyUSB 0.21 n'appelle pas `tud_network_init_cb()` (*vérifié le 11/11 dans les sources*). Le verdict n'en
dépend pas en pratique, les étapes USB, trames, DHCP et ping sont comptées à part.

## État

- **11/11 : flashée sur la Waveshare** (`app-flash`, hash vérifié), essai au banc conforme sur le laptop (*vérifié le
  11/11*) : USB configurée à 0,4 s, DHCP et bail `192.168.77.2` à 0,7 s, ping 4/4, verdict « liaison IP établie ».
  Sessions vidées avant la voiture. Essai MediaNav : à faire. Les adresses sources, ports UDP et options DHCP
(nom, fournisseur, paramètres) renseignent sur la pile réseau de l'hôte, même sans bail.
