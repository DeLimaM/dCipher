# Déploiement sur le NAS : réception des trajets et tableau de bord

**Statut au 08/11 : déployé, app `dcipher` `RUNNING`, image `2026-11-08.1`, sauvegarde Hetzner en place.** Code mis à jour le 10/11
(onglet All trips, sans sudo : `rsync`, `chown`, `app.redeploy`), *vérifié le 10/11* : `dash` et `ingest` `running`, `/api/health` 200.
Mis à jour le 11/11 au soir (`623f851`, définitions `2026-11-11.1` : accélérations, freinage, PID 0x5C réfuté), même procédure ;
*vérifié le 11/11* : fichiers identiques au dépôt (SHA-256), `dash` et `ingest` `running`, `/api/health` 200, nouveaux panneaux servis.
Puis `cab08be` à 19:13 (recollage d'un trajet après une pause du direct), *vérifié* de même. Le 12/11 vers 16:30,
`a1fcdff` (réception de l'archive microSD, `PUT /api/archive`), même procédure ; *vérifié le 12/11* : fichiers identiques
au dépôt (SHA-256), `dash` et `ingest` `running`, `/api/health` 200, `/api/archive` 401 sans jeton et 422 avec jeton
et empreinte fausse (rien d'écrit), tableau de bord 200. Dernier code déployé le 08/11 au soir (cache, gzip, vidéo à 8 tuiles) : *vérifié par une vidéo 1080p relue au `ffprobe`*. Export vidéo
vérifié le 08/11 sur l'iGPU (trajet de 8 min 45 en ×8, 1080p : 1 970 images en 34 s, 41 Mo, H.264 High relu au `ffprobe`, cache
resservi). Vérifié le 08/11 :
`dash` sur 0.0.0.0:30130 (200 par 100.99.89.56 et 192.168.1.161, 403 par les noms `ts.net` et `nas`), `ingest` que sur
192.168.1.161:30131 (`/api/health` 200, 401 sans jeton ou avec un mauvais), 10 trajets du laptop lus par le tableau de
bord. Envoi par la carte vérifié le 08/11 en mode `BENCH` (`firmware/autonome.md`). *Non testé* : redémarrage du NAS (`dash` ne dépend plus de Tailscale pour démarrer ; un conteneur en échec a fait passer l'app en
`STOPPED` le 08/11, à contrôler après un redémarrage).
`~/.config/voiture-ecu/board.env` : URL et jeton, Wi-Fi à compléter. Validé par moi le 07/11 : dataset dédié sur
`apps`, synchro Hetzner, pas d'authentification pour l'instant (l'accès est limité par nginx et les ACL Tailscale). Image construite sur le NAS le 08/11 ; paquet vérifié par une installation neuve, chaîne carte → réception → tableau de bord vérifiée
sur le trajet du 07/11 (`journal.md`).

Schéma des conteneurs et des montages : [`docs/architecture.md`](../../docs/architecture.md#3-déploiement-sur-le-nas).

## Où sont les données

Dataset **`apps/dCipher`** (SSD, lz4), choisi plutôt que `library` : petits fichiers SQLite lus souvent, et
`library` est un stripe de 3 disques sans sauvegarde. Volume par heure de conduite : carte (capture filtrée, 0,57 Ko/s) ~2 Mo pour le `.bin`,
~20 Mo avec `.log` et base (*estimation : aucun `.bin` réel encore reçu*) ; bus entier, comme les trajets du laptop,
**~227 Mo** (`.log` 209, base 8,5, recalcul 9,1), soit ~75 Mo sur disque en lz4 3,0× (*mesuré le 08/11 sur 18 min, 2 trajets*).
Renommer le dataset exige `force: true` dans `pool.dataset.rename` : vérifier d'abord partages, tâches et apps.

```
/mnt/apps/dCipher/
├── src/               copie du dépôt : le code exécuté (pas de .venv ni de .git)
├── config/
│   └── ingest-token   jeton partagé avec la carte (32 caractères au moins)
├── cache/video/       vidéos générées : 8 Go et 30 jours au plus, régénérables, hors sauvegarde
└── data/              seul ce qui est irremplaçable : à sauvegarder
    ├── sessions/      <id>.bin (reçu de la carte), <id>.log, <id>.sqlite ; aussi les trajets du laptop
    ├── rejected/      fichiers reçus illisibles, gardés
    ├── captures/      captures brutes de la carte, jamais effacées, dont on tire les trajets (`firmware/direct-hotspot.md`)
    ├── archive/       bus entier de la microSD du WiCAN, créé au premier envoi (`firmware/microsd.md`)
    ├── index/         une empreinte SHA-256 par fichier reçu (renvois sans doublon)
    └── status/        device.json : dernier état envoyé par la carte
```

Droits (règle de `machines/nas/acl.md`) : propriétaire `apps` (568) 770, entrée nommée `truenas_admin` rwx, héritées.
Le tableau de bord monte `data/sessions` et `data/status` **en lecture seule** ; seul `ingest` écrit dans `data/`, `dash` n'écrit que dans
`cache/video`. L'export vidéo n'existe que sur le NAS (`--video-cache`) : le tableau de bord du laptop reste direct et rejeu.
GPU : `/dev/dri/renderD128`, groupe `render` de l'hôte (gid 107, *vérifié le 08/11*) dans `compose.yaml` : à revérifier si TrueNAS change.

## Réseau

| Service | Écoute | Qui y accède |
|---|---|---|
| `dash` (tableau de bord) | `0.0.0.0:30130` ; `--allowed-host` n'accepte que les deux IP | `http://100.99.89.56:30130/` (Tailscale, filtré par les ACL) et `http://192.168.1.161:30130/` (LAN, sans filtre ni authentification) |
| `ingest` (réception et synchro) | `0.0.0.0:30131` (depuis le 08/11), jeton | la carte, depuis le Wi-Fi de la maison ; le laptop par `http://100.99.89.56:30131` (`dcipher sync`) |

Ports libres le 07/11 (`ss -ltn`). Réseau hôte, comme radarr/sonarr. « Servir sur Tailscale » = **depuis le NAS, sur
son adresse Tailscale** (pas de nœud ni de fonction tailnet dédiés : décision du 07/11, rappelée le 08/11). Accès par
l'IP Tailscale **et** l'IP locale du NAS (choix du 08/11) : aucun nom tailnet (`*.ts.net`) dans `--allowed-host` ni dans les notes. Pas d'authentification :
nginx (reverse proxy) et les ACL Tailscale limitent l'accès. Derrière nginx, le nom de domaine doit être dans
`--allowed-host`, sinon le tableau de bord refuse la requête (403) : `dcipher.mdelima.fr` y est déjà, entrée nginx à ajouter par moi.

## Étapes (dans l'ordre)

1. Dataset et droits, **sans sudo**, dans cet ordre (*fait le 08/11*) : `pool.dataset.create` (`acltype` POSIX,
   `aclmode` DISCARD) ; `midclt call -j filesystem.setacl` avec `uid`/`gid` 568 et l'ACL d'`apps/immich`
   (`filesystem.getacl`), **avant** le `mkdir` car la racine neuve appartient à root ; `mkdir` de `src`, `config`,
   `data/sessions`. Option des jobs : `-j`, pas `-job`.
2. Jeton dans `config/ingest-token`, copié dans `~/.config/voiture-ecu/board.env` (laptop, droits 600), puis
   `midclt call -j filesystem.chown` récursif en 568 : sans lui, le fichier appartient à `truenas_admin` et les
   conteneurs (568) ne peuvent pas le lire. **À refaire après chaque `rsync`** vers le dataset.
3. Sources (sans sudo), puis image (**sudo, à lancer par moi**). Code 23 de `rsync` sur la date du dossier racine : sans
   conséquence, l'utilisateur n'en est pas propriétaire. Les sources sont en 660 et `COPY` garde ces droits : le
   `chmod -R a+rX /app` du Dockerfile est indispensable (sans lui, *vu le 08/11* : `Permission denied` sur
   `/app/definitions.yaml`, conteneurs arrêtés aussitôt, app `STOPPED`).
   ```sh
   rsync -a --delete --chmod=D770,F660 --no-owner --no-group --exclude .git --exclude .venv --exclude '__pycache__' --exclude '*.egg-info' ./ nas:/mnt/apps/dCipher/src/   # depuis la racine du dépôt
   ssh -t nas sudo docker build -f /mnt/apps/dCipher/src/deploy/nas/Dockerfile -t dcipher:2026-11-08.1 /mnt/apps/dCipher/src
   ```
4. Application : `midclt call app.create` avec `custom_app: true`, `app_name: dcipher` (TrueNAS et Docker refusent les majuscules) et le contenu de
   `compose.yaml` (`custom_compose_config_string`). `pull_policy: never` : l'image est locale.
5. Trajets du laptop : **`dcipher sync` depuis le 08/11** (`docs/synchro.md`), propriétaire et droits corrects sans `chown`. Reste, à la main, sans les `-wal`/`-shm` (le tableau de bord ouvre en `immutable` sur le montage en lecture seule et
   ignorerait un WAL : vérifier qu'ils sont vides avant) :
   `rsync -a --chmod=D770,F660 --no-owner --no-group --exclude '*-wal' --exclude '*-shm' ~/.local/share/voiture-ecu/sessions/ nas:/mnt/apps/dCipher/data/sessions/`, puis le `chown` de l'étape 2.
6. Contrôles : `curl http://192.168.1.161:30131/api/health` depuis le LAN, le tableau de bord depuis le tailnet.
7. Sauvegarde (*fait le 08/11*) : tâche cloudsync 3 `dCipher > Hetzner`, `data/` vers `dcipher`, chiffrée, quotidienne à 00:00
   (`machines/nas/sauvegarde-hetzner.md`). Le jeton (`config/`) n'est pas sauvegardé : il se régénère, à reporter sur la carte.

**Mise à jour du code, sans sudo** (depuis le 08/11) : le code et `definitions.yaml` sont lus dans `/mnt/apps/dCipher/src`, monté
en lecture seule (`PYTHONPATH=/src/src`). Il suffit du `rsync` de l'étape 3, du `chown` de l'étape 2, puis de `app.redeploy`.
Les conteneurs lancent `python -m dcipher.cli` : l'image `2026-11-08.1` a été construite avant la refonte et son script `dcipher` pointe vers l'ancien paquet. Une reconstruction le corrigera et retirera python-can, inutile ici.

**Nouvelle image, sudo** : seulement si le Dockerfile ou les dépendances changent (`pyproject.toml`, ffmpeg, pilotes). Étape 3, puis
changer le tag dans `compose.yaml` et `app.update`. Le tag reste `2026-11-08.1` tant que l'image ne change pas, même si les définitions évoluent.
