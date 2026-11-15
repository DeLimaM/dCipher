# Synchro, carte en USB, réception sur le NAS

Schémas des échanges : [`protocoles.md`](protocoles.md), sections 12 à 15. Code : `sync/` (synchro, carte par USB),
`viewer/boardstatus.py`, `server/ingest.py`, `core/captures.py`, `core/tripcut.py`, `core/tripstore.py`.

## Réception des captures de la carte (`dcipher ingest`)

La carte n'envoie que des *captures* brutes (`../firmware/autonome.md`) ; **le NAS seul en tire les trajets**.

- `server/ingest.py` : `PUT /api/trip?sha256=…&boot=…&uptime_ms=…` (capture fermée) et
  `POST /api/trip/live?boot&session&offset&uptime_ms` (capture en cours, 64 Kio au plus par morceau), avec un jeton.
  Corps au format `tripfile.py` (écrit par `firmware/components/tripcore`). La taille du fichier reçu est l'offset
  confirmé ; 409 dit où reprendre. `PUT /api/trip` n'ajoute que la fin manquante, après contrôle que le début est
  identique. Renvoi du même fichier : reconnu par son empreinte, pas de doublon. Fichier illisible : gardé dans
  `rejected/`, accusé quand même (la carte libère sa flash).
- Chaque capture est gardée brute dans `data/captures/`, jamais effacée (`core/captures.py`). Après un redémarrage du
  service, l'état se recalcule depuis la dernière capture (`latest`, `prior` dans son `.json`) ; `captures/trips/` évite
  de republier un trajet.
- Base d'un trajet ouvert en journal classique (pas de WAL) : le tableau de bord la lit en direct depuis un montage en
  lecture seule.
- `POST /api/device` : état de la carte dans `status/device.json`. `GET /api/health` donne `now_ms`.
- `PUT /api/archive` : archive du bus entier de la microSD (`../firmware/microsd.md`).
- **Source des trajets** : `dcipher ingest --trips-from captures` (défaut) ou `archive`. Avec `archive`, chaque morceau
  reçu de l'archive est découpé et décodé au fil de l'eau (`core/captures.py`, état dans `data/bus/<carte>/`, captures
  lues dans `data/archive/<carte>/`) : direct, trajets et tableau de bord viennent du bus entier, sans filtre. Les
  captures filtrées sont alors gardées et accusées sans donner de trajet ; avec `captures`, c'est l'archive qui est
  seulement gardée. Datation d'une capture de l'archive : sur son premier morceau reçu (repère d'heure, même démarrage
  de la carte si `boot` et `uptime_ms` sont fournis, compteur de minutes du véhicule, heure de réception).
- Les captures se relisent par blocs (`TripReader`) et un trajet fermé s'écrit au fil de l'eau (`TripWriter`) : la
  mémoire du service ne dépend pas de la longueur d'un trajet.
- Déploiement : `../deploy/nas/README.md`.

## Découpage en trajets (`core/tripcut.py`, seul endroit)

- Début : premier régime ≥ 300 tr/min. Fin : moteur coupé ≥ 2 min (`CUT_AFTER_S`), vu dans les trames ou par manque de
  données. Le trajet finit 5 s après le dernier régime (`TAIL_S`). Une coupure de courant n'est donc pas une fin de
  trajet. Trames avant le premier régime : gardées dans la capture, absentes du trajet.
- Plus rien reçu depuis 150 s (`SETTLE_SECONDS`) : le NAS referme le trajet seul (`settle`, cas de la carte qui perd le
  courant). Si la même capture reprend moins de 2 min après le dernier régime (heure des données), il le rouvre sous le
  même identifiant, le réécrit depuis ses captures et le republie entier (`_continue_settled`), y compris après un
  redémarrage du service. Capture sans date sûre (`approximate`) : jamais recollée.
- Entre la fin du direct et la fermeture, le tableau de bord n'affiche plus `live` (plus de 20 s sans écriture,
  `LIVE_STALE_SECONDS`) : la session paraît interrompue, sans effet sur les données.
- Les trajets déjà publiés ne sont pas recalculés quand la règle change.

## Datation (`core/tripstore.py`)

Un événement `TC_EV_TIME_ANCHOR` (5, uint64 ms depuis 1970) dans la capture fixe l'heure réelle, même si la carte a
redémarré ; il n'apparaît pas dans les événements de la session. Repère avant 2020 ou plus d'1 h dans le futur : ignoré.

De la source la plus sûre à la moins sûre (`trip_start`) : repère d'heure ; heure du NAS si la carte n'a pas redémarré
(`same_boot`) ; **compteur de minutes `350`** du véhicule (événement `time_vehicle_clock`) ; heure de réception,
marquée approchée, seulement si le compteur manque ou donne une date invraisemblable (plus de 2 ans, ou futur).

Heure = décalage + minutes × 60. Décalage de départ `CLOCK_SEED_OFFSET_S`, recalé à chaque trajet bien daté
(`calibrate`, `status/clock.json`) : le compteur dérive. Un vieux trajet renvoyé ne recule pas le calage ; un écart de
plus d'un jour (compteur remis à zéro) le force. `dcipher board sync` reprend le calage du NAS (`/api/health`). Le
compteur est précis à la minute : deux captures hors réseau ne se recollent qu'à cette précision.

## Carte branchée en USB (`dcipher board`)

Carte branchée au laptop, canal CAN fermé (aucun enregistrement en cours). Port trouvé seul (`--port` sinon).
`board.py` parle aux commandes de service `X` du firmware (`../firmware/autonome.md`).

| Commande | Effet |
|---|---|
| `dcipher board status` | Firmware, captures en attente, compteurs du journal |
| `dcipher board list` | Captures non envoyées |
| `dcipher board pull` | Copie de sécurité dans `board-captures/`, sans décodage, **n'efface rien** |
| `dcipher board sync` | Envoie les captures brutes au NAS, puis libère la carte **une fois l'empreinte confirmée par le NAS** (`/api/trip-status`) ; la carte la recalcule avant d'effacer |
| `dcipher board sd`, `sd-check --erase` | microSD du WiCAN Pro (`../firmware/microsd.md`) |

NAS injoignable ou capture non confirmée : code 3 ou erreur, rien n'est effacé. Une capture déjà reçue par le Wi-Fi
(accusé perdu) est libérée sans second envoi.

## Synchro avec le NAS (`dcipher sync`, `push`, `pull`)

`sync.py` : chaque côté reçoit ce qui lui manque, par `ingest` (`GET /api/sessions`, `PUT` et `GET /api/session-file/<nom>`).
Rien à lancer à la main : `banc/enregistrer.sh` synchronise à la fin, le timer `dcipher-sync.timer` (`deploy/laptop/`,
copié dans `~/.config/systemd/user/`) passe toutes les 15 min. Code 3 = NAS injoignable, normal hors réseau. Réglages
dans `board.env` : `SYNC_URL` (adresse du NAS sur le tailnet, repli sur `INGEST_URL`) et `INGEST_TOKEN`.

- Liste fermée de fichiers (`.log`, `.sqlite`, `.redecode.sqlite`, `.bin`, `.dids.json`) : jamais de `-wal`, `-shm`, ni de temporaire.
- Session en cours (pas de fin notée, écrite il y a moins de 10 min) : ignorée. Coupée net : journal WAL vidé, puis envoyée.
- Fichiers comparés par nom et taille ; taille différente = **conflit signalé, rien n'est touché** (par exemple un
  trajet recollé par le NAS après avoir été rapatrié). Seuls les `.redecode.sqlite` changent : le plus récent gagne, à
  la seconde près. Aucune suppression propagée. Empreinte SHA-256 vérifiée à chaque transfert.
- Le jeton de la carte donne aussi accès en lecture aux trajets : même réseau requis (LAN ou tailnet).
- Alias `dcipher` du `~/.zshrc` : sans argument, enregistre (`banc/enregistrer.sh`) ; avec arguments, équivaut à la commande `dcipher`.

## État de la carte sur le tableau de bord

Bouton « Board » dans l'en-tête, sur le NAS seulement (`--board-status`, `/api/board` ; absent sans cette option) ; un
clic ouvre le détail. `boardstatus.py` décide de tout, `board.js` affiche (actualisé toutes les 10 s). Par priorité :
envoi en cours (blanc pulsé), alerte (ambre : erreurs flash, captures écrasées, bus-off, trames perdues), captures en
attente, tout envoyé. `last_error` n'alerte pas seul : la carte garde sa dernière erreur même après un envoi réussi.
Pendant un envoi, la carte envoie `state: "uploading"`, `upload_done`, `upload_total` ; pendant le direct,
`state: "live"`. Sans message pendant 2 min, l'envoi n'est plus affiché en cours.

## Repli en écoute seule, accès

En écoute seule, les PIDs manquent : `rpm_can`, `speed_can`, `torque_can`, `coolant_can`, `ambient_can` (trames
diffusées, `min_period` pour ne pas tout garder à 100 Hz) servent de source de repli dans `MEASURES`.
Tableau de bord sur une autre adresse : `--allowed-host` limite les noms acceptés ; sur un dossier non inscriptible,
les bases sont ouvertes en `immutable=1`.
