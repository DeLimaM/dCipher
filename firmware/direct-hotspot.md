# La carte, tampon vers le NAS : direct par partage de connexion, sinon Wi-Fi connu

Décidé par moi le 09/11/2026 au soir : hybride partage iPhone / Wi-Fi connu, puis **le NAS seul découpe les trajets**, la carte ne sert que de tampon. **Code NAS déployé le 09/11** (*vérifié à 20:57 : app `RUNNING`, `/api/trip/live` 401 sans jeton et 400 sur paramètre faux, `data/captures/` créé en `apps`, 17 sessions lues, 52 fichiers en synchro*). **Firmware `auto-11` flashé le 09/11.** Validé en `BENCH=1` sur le Wi-Fi puis par le hotspot (ci-dessous). **Vrai bus : essai réussi le 11/11 avec le WiCAN par le partage iPhone, `direct-essais.md`.**

## Qui fait quoi

- **Carte** : une *capture* va de la première trame du bus jusqu'à 10 s de bus muet ou à la coupure du courant. Aucune notion de trajet ni de moteur dans ce découpage. Le test « moteur tournant » ne sert qu'à décider si l'on peut interroger (règle de sécurité).
- **Envoi** : dès qu'un lien existe, les captures fermées partent dans l'ordre (`PUT /api/trip`), puis celle en cours, une fois par seconde (`POST /api/trip/live`), sur le partage comme sur le Wi-Fi connu. Le partage passe avant les réseaux connus.
- **NAS** (`core/tripcut.py`, `core/captures.py`) : garde chaque capture brute dans `data/captures/`, sans jamais l'effacer, et en tire les trajets en temps absolu.

## Règle de découpage (`tripcut.py`, seul endroit)

Début : premier régime ≥ 300 tr/min. Fin : moteur coupé ≥ 2 min (`CUT_AFTER_S`), vu dans les trames ou par manque de données. Le trajet finit 5 s après le dernier régime (`TAIL_S`). Plus rien reçu depuis 150 s (`SETTLE_SECONDS`) : le NAS le referme seul ; si la même capture reprend moins de 2 min
après le dernier régime (heure des données), il le rouvre et le recolle sous le même identifiant (depuis le 11/11,
`direct-essais.md`).
Une coupure de courant n'est donc plus une fin de trajet. Capture sans date sûre (`approximate`) : jamais recollée. Trames avant le premier régime : gardées dans la capture, absentes du trajet.
*Sur les 6 trajets réels du 09/11 repassés dedans* : 09:03 (134 s) et 09:06 (651 s), séparés de 22 s, deviennent **un seul trajet de 807 s** ; les autres restent seuls, 15 s de fin retirées sur l'un d'eux. Les trajets déjà sur le NAS ne sont pas recalculés.

## Ce qui est vérifié (*le 09/11*)

- **Hotspot + Tailscale, `auto-11`, `BENCH=1`, Wi-Fi de la maison aussi à portée** (capture `3692266088-24`) : le hotspot est choisi, connexion vue sur le NAS depuis `100.80.171.127`, relais Paris puis liaison directe par le réseau mobile, `last_error` vide. 1 433 trames, écart maximal 147 ms, aucun gel de 300 ms ou plus. CAN jamais ouvert : `rx_dropped` non significatif.
- **Carte réelle, `auto-6`, `BENCH=1`, Wi-Fi de la maison** (capture `1487951382-15`, trajet `20261109T200431Z`) : direct visible sur le NAS 9 s après le redémarrage, environ 170 o/s en continu pendant 90 s. 1 442 trames gardées, 1 442 dans le trajet, 0 perte, `write_errors` 0, RSSI -39 dBm. Capture fermée et confirmée à 21:06:13, 12 s après la dernière donnée. Trajet refermé seul par le NAS à 21:08:50, 157 s après, avec daté `same_boot`. CAN jamais ouvert : `rx_dropped` non significatif.
- Limite vue : entre la fin du direct et la fermeture (~2 min 30), le tableau de bord n'affiche plus `live` (écriture de plus de 20 s) et la session paraît interrompue. Sans effet sur les données.
- Tests : Python et 944 + 113 vérifications C, ruff propre.
- **Rejeu du trajet réel `20261109T163930Z`** par HTTP contre `ingest` et `dash` en local : direct visible, `live` vrai, rien dans la synchro tant que le trajet est ouvert, envoi complet sans doublon, **fermeture seule après 162 s**, 9 214 échantillons, capture brute gardée.
- Lecture du direct depuis un **vrai montage `ro`** (`unshare`, bind `ro`) : 101 lectures distinctes sur 101 lignes, 0 erreur. D'où le journal classique (pas de WAL) pour la base d'un trajet ouvert.
- MicroLink lu (*code 3.2.0, pas exécuté*) : les sockets ordinaires échouent en `EHOSTUNREACH` tant que le tunnel n'est pas monté, d'où `tailnet_wake`. Appels ESP-IDF vérifiés dans les en-têtes.

## Non vérifié

Tenue sur un long trajet, passage d'une cellule à l'autre, partage de l'iPhone écran verrouillé. **Forums, non confirmé par Apple** : le partage n'est parfois visible qu'écran « Partage de connexion » ouvert, téléphone déverrouillé ; une apostrophe dans le nom du réseau gêne l'ESP32. Recollage de deux captures hors réseau : dépend du compteur de minutes `350`, précis à la minute (*non mesuré*).

## À faire (par moi : le mode auto de Claude bloque le code téléchargé et le déploiement)

1. ~~NAS~~ : fait le 09/11. Le lancer **sans `sudo`** (`rsync` passerait par root, refusé par le NAS) ; le code 23 sur les dates de dossiers est normal, sans le `chown` les conteneurs ne lisent pas les nouveaux fichiers.
2. **Composants** (*pour le partage seulement*) : `.venv/bin/python firmware/tools/fetch_tailnet.py` (versions figées, empreintes vérifiées, dans `~/.cache/voiture-ecu/third_party/`). Sans eux, le firmware se construit, envoi par Wi-Fi connu uniquement.
3. ~~Build et flash~~ : faits le 09/11. Après un changement de `sdkconfig.defaults` : `rm ~/.cache/voiture-ecu/firmware-build/sdkconfig`, sinon il est ignoré. Le flash n'écrit que 0x0, 0x8000 et 0x10000 : ni NVS, ni journal.
4. **Tailscale** : clé réutilisable avec un tag, expiration de la machine coupée, ACL limitée à ce tag vers le port 30131 du NAS (tailnet partagé).
5. **`~/.config/voiture-ecu/board.env`** : `HOTSPOT_SSID`, `HOTSPOT_PASS`, `TS_AUTHKEY`, `TS_URL=http://100.99.89.56:30131`, puis `provision.py --flash`.
6. **iPhone** : « Maximiser la compatibilité » (2,4 GHz), nom sans apostrophe.

Sans la voiture : `BENCH=1`, carte sur un chargeur (90 s de bus simulé, partent en direct par le Wi-Fi). Puis un trajet réel : contrôler `rx_dropped` et `bus_off` dans `device.json`.

## Pièges trouvés le 09/11 (*mesurés*)

- **Relais** : MicroLink n'ouvre qu'un relais DERP (9, Dallas, codé en dur) et y envoie tout ; le NAS est sur Paris, d'où `PeerGone` et aucun tunnel. `fetch_tailnet.py` impose 18 (Paris). Si le NAS change de relais (`tailscale status --json`, champ `Relay`), le tunnel retombera : `last_error` dira `pas de tunnel (… NAS relais)`.
- **Gels de l'enregistreur** : deux tâches de MicroLink partagent le cœur 1 et l'ont figé jusqu'à 1,6 s (22 écarts de 300 ms ou plus, `auto-9`). Priorité de l'enregistreur passée à 8, au-dessus d'elles (7 au plus). Les déplacer sur le cœur 0 a fait échouer l'inscription deux fois sur deux (`inscription trop longue`) : écarté. L'ACL a été enregistrée pendant ces essais, sa part dans les gels n'est pas isolable.
- **Priorité du hotspot** : sur un Wi-Fi connu, la carte revérifie le hotspot (5 s puis 15 s) et le rejoint dès qu'il apparaît.
- **Approbation** : le tailnet exige d'approuver les machines. `provision.py --flash` efface l'identité de la carte : il faut une clé **pré-approuvée**, sinon elle attend une approbation. La clé actuelle n'a **pas de tag** (`Tags` vide) : l'ACL par tag ne s'applique pas à cette machine, et elle voit les 19 pairs.
- Console de diagnostic : build séparé avec `CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y` et journaux INFO, lus sur `/dev/ttyACM0` en `BENCH=1`.

- **`BENCH=1` fausse le calage horaire** : son compteur `350` simulé recale `status/clock.json` (+28 h le 09/11). Les captures et trajets de ces essais ont été supprimés le 09/11 (NAS et laptop) et `clock.json` remis à sa valeur d'avant (`offset_s` 1465097370.833, `minutes` 5485750). À refaire après tout nouvel essai `BENCH=1`.

## Points de conception

- Build : ESP-IDF lit `main/CMakeLists.txt` une première fois dans un `cmake -P` à part pour les `REQUIRES`, sans le cache ni les variables du projet : la présence du composant s'y teste sur le fichier. MicroLink exige `CONFIG_MBEDTLS_CHACHAPOLY_C` et `CONFIG_MBEDTLS_CHACHA20_C`.
- `POST /api/trip/live?boot&session&offset&uptime_ms`, 64 Kio au plus. La taille du fichier reçu est l'offset confirmé ; 409 dit où reprendre. `PUT /api/trip` n'ajoute que la fin manquante, après contrôle que le début est identique.
- Après un redémarrage du service, l'état se recalcule depuis la dernière capture (`latest`, `prior` dans son `.json`) ; `captures/trips/` évite de republier un trajet.
- USB : `dcipher board sync` envoie les captures brutes au NAS ; `board pull` n'est plus qu'une copie de sécurité (`board-captures/`), sans décodage sur le laptop.
- **NVS** : MicroLink y écrit son identité (espaces `microlink`, `ml_peers`). `provision.py --flash` efface la partition : la carte se réinscrit, d'où une clé réutilisable.
