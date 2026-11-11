# Synchro, carte en USB, réception sur le NAS

**Depuis `auto-6` et le code du 09/11 au soir (non déployé) : le NAS seul découpe les trajets**, `board sync` lui envoie les captures brutes et `board pull` n'est qu'une copie de sécurité. Voir `../firmware/direct-hotspot.md`, prioritaire sur ce qui suit.

Schémas des échanges : [`protocoles.md`](protocoles.md), sections 12 à 15. Code : `sync/` (synchro, carte par USB), `viewer/boardstatus.py`, `server/ingest.py`, `core/tripstore.py`.

## Carte branchée en USB (`dcipher board`, 08/11)

Carte branchée au laptop, canal CAN fermé (aucun enregistrement en cours). Port trouvé seul (`--port` sinon). `board.py` parle aux commandes de service `X` du firmware (`../firmware/autonome.md`).

| Commande | Effet |
|---|---|
| `dcipher board status` | Firmware, trajets en attente, compteurs du journal |
| `dcipher board list` | Trajets non envoyés |
| `dcipher board pull` | Importe et décode sur le laptop, **n'efface rien** |
| `dcipher board sync` | Importe, envoie au NAS, puis libère la carte **une fois l'empreinte confirmée par le NAS** (`/api/trip-status`) ; la carte la recalcule avant d'effacer |

Pas de `board push` (prévu au plan) : un trajet importé part avec `dcipher push` ou le timer, et `board sync` le libère ensuite. NAS injoignable : code 3, rien n'est effacé. Fichier illisible : mis de côté dans `rejected/`, gardé sur la carte.
Le NAS retient l'empreinte d'un `.bin` reçu du laptop : si la carte l'envoie aussi par Wi-Fi, pas de doublon. Trajet entièrement hors Wi-Fi : daté par le compteur de minutes du véhicule (ci-dessous).

*Vérifié le 08/11 sur la carte* : 2 trajets enregistrés sans Wi-Fi, dont un coupé ; `status`, `list`, `pull` (rien d'effacé, second import sans doublon), `sync` (6 fichiers envoyés, 2 trajets libérés, 0 en attente) ; `XI` refusé canal ouvert. Débit sur un gros trajet *non mesuré*.

## Synchro avec le NAS (`dcipher sync`, `push`, `pull`, 08/11)

`sync.py` : chaque côté reçoit ce qui lui manque, par `ingest` (`GET /api/sessions`, `PUT` et `GET /api/session-file/<nom>`).
Rien à lancer à la main : `banc/enregistrer.sh` synchronise à la fin, le timer `dcipher-sync.timer` (`deploy/laptop/`, copié dans
`~/.config/systemd/user/`) passe toutes les 15 min. Code 3 = NAS injoignable, normal hors réseau. Réglages dans `board.env` : `SYNC_URL`
(IP Tailscale du NAS, repli sur `INGEST_URL`) et `INGEST_TOKEN`.

- Liste fermée de fichiers (`.log`, `.sqlite`, `.redecode.sqlite`, `.bin`, `.dids.json`) : jamais de `-wal`, `-shm`, ni de temporaire.
- Session en cours (pas de fin notée, écrite il y a moins de 10 min) : ignorée. Coupée net : journal WAL vidé, puis envoyée.
- Fichiers comparés par nom et taille ; taille différente = **conflit signalé, rien n'est touché**. Seuls les `.redecode.sqlite`
  changent : le plus récent gagne, à la seconde près. Aucune suppression propagée. Empreinte SHA-256 vérifiée à chaque transfert.
- Le jeton de la carte donne désormais aussi accès en lecture aux trajets : même réseau requis (LAN ou tailnet).
- Alias `dcipher` du `~/.zshrc` : sans argument, enregistre (`banc/enregistrer.sh`) ; avec arguments, équivaut à la commande `dcipher`.

*Vérifié le 08/11* : essai à blanc sans différence avec le NAS ; 29 fichiers rapatriés dans un dossier vide en 3,3 s, tous identiques à ceux
du laptop (`cmp`) ; fichier témoin envoyé puis retiré ; 401 sans jeton ; service systemd réussi. Chemin par `enregistrer.sh` couvert par les
tests seulement (bouchons), *pas encore roulé*.

## État de la carte sur le tableau de bord (08/11)

Bouton « Board » dans l'en-tête, sur le NAS seulement (`--board-status`, `/api/board` ; absent sans cette option) ; un clic ouvre le détail.
`boardstatus.py` décide de tout, `board.js` affiche (actualisé toutes les 10 s). Par priorité : envoi en cours (blanc pulsé), alerte (ambre : erreurs flash,
trajets écrasés, bus-off, trames perdues), trajets en attente, tout envoyé. `last_error` n'alerte pas seul : la carte garde sa dernière erreur même après un envoi réussi.
**Attendu du firmware (lot 4)** dans `POST /api/device` pendant un envoi : `state: "uploading"`, `upload_done`, `upload_total`. Sans message pendant 2 min, l'envoi n'est plus affiché en cours.

*Vérifié le 08/11 dans Firefox piloté* (bureau et 500 px de large) : 5 états, détail, actualisation, bouton absent sans l'option, balises de `last_error` non interprétées.

## Réception des trajets de la carte (`dcipher ingest`, 07/11)

`server/ingest.py` : `PUT /api/trip?sha256=…&boot=…&uptime_ms=…` avec un jeton, corps au format `tripfile.py` (écrit par
`firmware/components/tripcore`). Garde le fichier reçu (`.bin`), puis produit `.log` (candump) et `.sqlite` (même
décodage que `redecode`), journal SQLite en `DELETE` pour la lecture seule. Renvoi du même fichier : reconnu par son
empreinte, pas de doublon. Fichier illisible : gardé dans `rejected/`, accusé quand même (la carte libère sa flash).
`POST /api/device` : état de la carte dans `status/device.json`. Déploiement : `deploy/nas/README.md`.
**Heure** (08/11) : `GET /api/health` donne `now_ms`. Un événement `TC_EV_TIME_ANCHOR` (5, uint64 ms depuis 1970) dans le trajet fixe l'heure réelle, même si la carte a redémarré ; il prime sur la date déduite
de `boot`/`uptime_ms` et n'apparaît pas dans les événements de la session. Repère avant 2020 ou plus d'1 h dans le futur : ignoré. *Écrit par le firmware depuis `auto-2`.*
**Datation** (`trip_start`, 08/11), de la source la plus sûre à la moins sûre : repère Wi-Fi ; heure du NAS si la carte n'a pas redémarré ; **compteur de minutes `350`** (événement `time_vehicle_clock`) ; heure de réception, marquée approchée, seulement si le compteur manque ou donne une date invraisemblable (plus de 2 ans, ou futur).
Heure = décalage + minutes × 60. Décalage de départ mesuré le 08/11 sur les captures du laptop (`CLOCK_SEED_OFFSET_S`), puis recalé à chaque trajet bien daté (`status/clock.json`) : le compteur a gagné 17 s entre le 07/11 et le 08/11 (*un seul jour de recul*). Un vieux trajet renvoyé ne recule pas le calage ; un écart de plus d'un jour (compteur remis à zéro) le force. `dcipher board sync` reprend le calage du NAS (`/api/health`).
*Vérifié le 08/11 sur la carte* (compteur simulé) : trajet sans Wi-Fi daté à la seconde près du calcul, sans `time_approx`, décodé avec `odometer` et `vehicle_minutes` ; trajet avec Wi-Fi : `clock.json` recalé. Tuile Odometer lue dans Firefox. Trames réelles : décodage testé sur une capture, **pas encore enregistrées par la carte sur la voiture**.

En écoute seule, les PIDs manquent : `rpm_can`, `speed_can`, `torque_can`, `coolant_can`, `ambient_can` (trames
diffusées, `min_period` pour ne pas tout garder à 100 Hz) servent de source de repli dans `MEASURES`.
Tableau de bord sur une autre adresse : `--allowed-host` limite les noms acceptés ; sur un dossier non inscriptible,
les bases sont ouvertes en `immutable=1` (vérifié sur une session WAL du 07/11).
