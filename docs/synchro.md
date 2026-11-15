# Synchro, carte en USB, réception sur le NAS

Schémas des échanges : [`protocoles.md`](protocoles.md), sections 11 à 15. Code : `sync/` (synchro, carte par USB),
`viewer/boardstatus.py`, `server/ingest.py`, `core/archive.py`, `core/captures.py`, `core/tripcut.py`,
`core/tripstore.py`.

## Réception de l'archive de la carte (`dcipher ingest`)

La carte n'envoie que le bus entier, en secteurs bruts de son archive (`../firmware/autonome.md`) ; **le NAS seul en
tire les trajets, les signaux et le direct**.

- `server/ingest.py` : `PUT /api/archive?card&first&count&sha256&boot&uptime_ms`, avec un jeton. Chaque morceau est
  contrôlé en entier (CRC, identifiant, numéros consécutifs) avant d'être écrit (`core/archive.py`) ; chaque capture
  devient `data/archive/<carte>/<premier secteur>.bin`, au format `tripfile.py`. Renvoi d'un morceau déjà reçu :
  reconnu, pas de doublon. Formats : `protocoles.md`, sections 10, 11 et 13.
- Avec `dcipher ingest --trips-from archive` (réglage du NAS), chaque morceau reçu est découpé et décodé au fil de
  l'eau (`core/captures.py`, état dans `data/bus/<carte>/`) : direct, trajets et tableau de bord viennent du bus
  entier. Datation d'une capture : sur son premier morceau reçu (repère d'heure, même démarrage de la carte grâce à
  `boot` et `uptime_ms`, compteur de minutes du véhicule, heure de réception), redatée sur son repère d'heure dans le trajet publié.
- `GET /api/poll?format=text` : liste d'interrogation de la carte, tirée de `definitions.yaml` (`core/pollplan.py`).
- `POST /api/device` : état de la carte dans `status/device.json`. `GET /api/health` donne `now_ms`.
- `PUT /api/trip` et `POST /api/trip/live` reçoivent des captures filtrées, gardées dans `data/captures/` ; avec
  `--trips-from captures` (défaut de la commande), les trajets en sont tirés et l'archive est seulement gardée. La
  carte ne s'en sert pas.
- Base d'un trajet ouvert en journal classique (pas de WAL) : le tableau de bord la lit en direct depuis un montage en
  lecture seule.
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
plus d'un jour (compteur remis à zéro) le force. Le compteur est précis à la minute : deux captures hors réseau ne se recollent qu'à cette précision.

Carte redémarrée en route : sa capture arrive souvent après un autre redémarrage, donc datée par le seul compteur, et
chevaucherait sa voisine (le découpage couperait le trajet). Si la capture précédente de l'archive vient d'un autre
démarrage de la carte et que le compteur s'accorde à 90 s près, la capture est datée à la suite de la précédente :
dernier enregistrement + 4 s (`CaptureStore._chained`, source `chained`). Cette source ne recale pas le compteur.

L'heure du NAS est prise au début de la requête, comme `uptime_ms` sur la carte : la lecture du corps, parfois
longue par le partage de connexion, ne retarde pas la datation `same_boot`.

Le premier morceau d'une capture n'a souvent pas encore son repère d'heure (écrit quand la carte reçoit l'heure du
NAS). Le découpage garde la datation du premier morceau ; le trajet publié (`CaptureStore._write_trip`) redate chaque
capture sur son repère s'il est à 90 s au plus de cette datation (`REDATE_MAX_S`), et une capture `chained` sans
repère suit le décalage de la précédente. Une capture qui chevaucherait alors la précédente est repoussée juste après.
Métadonnées et manifestes de `data/bus/` gardent l'heure du découpage : un rejeu retombe sur les mêmes trajets et le
même identifiant de session, seul le fichier publié (début, source, heures des trames) change.

## Carte branchée en USB (`dcipher board`)

Carte branchée au laptop, canal CAN fermé (aucun enregistrement en cours). Port trouvé seul (`--port` sinon).
`board.py` parle aux commandes de service `X` du firmware (`../firmware/autonome.md`). Les captures ne passent pas par
l'USB : elles partent au NAS par le réseau.

| Commande | Effet |
|---|---|
| `dcipher board status` | Firmware, version de la liste d'interrogation, stockage de l'archive (microSD ou mémoire interne), secteurs en attente du NAS, écrasés, erreurs d'écriture ; code 1 si rien n'est gardé |
| `dcipher board sd`, `sd-check --erase` | microSD du WiCAN Pro (`../firmware/microsd.md`) |

## Synchro avec le NAS (`dcipher sync`, `push`, `pull`)

`sync.py` : chaque côté reçoit ce qui lui manque, par `ingest` (`GET /api/sessions`, `PUT`, `GET` et `HEAD /api/session-file/<nom>`).
Rien à lancer à la main : `banc/enregistrer.sh` synchronise à la fin, le timer `dcipher-sync.timer` (`deploy/laptop/`,
copié dans `~/.config/systemd/user/`) passe toutes les 15 min. Code 3 = NAS injoignable, normal hors réseau. Réglages
dans `board.env` : `SYNC_URL` (adresse du NAS sur le tailnet, repli sur `INGEST_URL`) et `INGEST_TOKEN`.

- Liste fermée de fichiers (`.log`, `.sqlite`, `.redecode.sqlite`, `.bin`, `.dids.json`) : jamais de `-wal`, `-shm`, ni de temporaire.
- Session en cours (pas de fin notée, écrite il y a moins de 10 min) : ignorée. Coupée net : journal WAL vidé, puis envoyée.
- Fichiers comparés par nom et taille ; taille différente = **conflit signalé, rien n'est touché**. Les
  `.redecode.sqlite` changent : le plus récent gagne, à la seconde près. Aucune suppression propagée. Empreinte SHA-256
  vérifiée à chaque transfert.
- Trajet complété par le NAS après avoir été rapatrié (fermé faute de données reçues pendant 150 s, puis rouvert quand
  la carte reprend l'envoi) : `.bin` ou `.log` plus long sur le NAS, aucun plus long sur le laptop, rien d'autre de
  différent. Le NAS vérifie (`HEAD /api/session-file/<nom>`) que son `.bin` et son `.log` commencent par ceux du
  laptop ; si oui, le laptop reprend `.bin`, `.log` et `.sqlite` du NAS, tous ou aucun (téléchargés puis renommés
  ensemble). Sinon : conflit, rien n'est téléchargé. Un trajet redaté entre deux publications ne se prolonge pas
  octet pour octet et reste en conflit.
- Le jeton de la carte donne aussi accès en lecture aux trajets : même réseau requis (LAN ou tailnet).
- Alias `dcipher` du `~/.zshrc` : sans argument, enregistre (`banc/enregistrer.sh`) ; avec arguments, équivaut à la commande `dcipher`.

## État de la carte sur le tableau de bord

Bouton « Board » dans l'en-tête, sur le NAS seulement (`--board-status`, `/api/board` ; absent sans cette option) ; un
clic ouvre le détail. `boardstatus.py` décide de tout, `board.js` affiche (actualisé toutes les 10 s). Par priorité :
rattrapage en cours, direct, alerte (archive en panne, erreurs d'écriture, secteurs écrasés avant envoi,
enregistrements perdus, bus-off, trames perdues), secteurs en attente, tout envoyé. `last_error` n'alerte pas seul : la
carte garde sa dernière erreur même après un envoi réussi. Pendant un rattrapage, la carte envoie
`state: "uploading"`, `upload_done`, `upload_total` (en secteurs, affichés en Mo) ; à jour pendant une capture,
`state: "live"`. Sans message pendant 2 min, l'envoi n'est plus affiché en cours. Le détail montre aussi le stockage
de l'archive et l'origine de la liste d'interrogation (NAS ou firmware), et la raison du dernier redémarrage
(`reset`, alerte pour une panne : plantage, chute de tension, chien de garde), avec la cause et la pile d'appels d'un
plantage. Chaque nouveau `boot` ajoute une ligne à `status/boots.jsonl` (`received`, `boot`, `uptime_ms`, `reset`,
`crash`, `firmware`) : la raison d'un redémarrage en route reste lisible après le réveil suivant.

## Repli en écoute seule, accès

En écoute seule, les PIDs manquent : `rpm_can`, `speed_can`, `torque_can`, `coolant_can`, `ambient_can` (trames
diffusées, un échantillon au plus par `min_period` au décodage) servent de source de repli dans `MEASURES`.
Tableau de bord sur une autre adresse : `--allowed-host` limite les noms acceptés ; sur un dossier non inscriptible,
les bases sont ouvertes en `immutable=1`.
