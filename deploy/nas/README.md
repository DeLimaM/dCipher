# Déploiement sur le NAS : réception des trajets et tableau de bord

Custom App TrueNAS `dcipher` (`compose.yaml`) : deux conteneurs, `ingest` (réception de la carte et synchro du laptop)
et `dash` (tableau de bord, export vidéo). Schéma des conteneurs et des montages :
[`docs/architecture.md`](../../docs/architecture.md#3-déploiement-sur-le-nas).

## Où sont les données

Dataset **`apps/dCipher`** (SSD, lz4) : petits fichiers SQLite lus souvent. Volume par heure de conduite : carte
(capture filtrée, ~0,57 Ko/s) ~2 Mo pour le `.bin`, ~20 Mo avec `.log` et base ; bus entier, comme les trajets du
laptop, ~230 Mo (surtout le `.log`), environ trois fois moins sur disque en lz4. Renommer le dataset exige
`force: true` dans `pool.dataset.rename` : vérifier d'abord partages, tâches et apps.

```
/mnt/apps/dCipher/
├── src/               copie du dépôt : le code exécuté (pas de .venv ni de .git)
├── config/
│   └── ingest-token   jeton partagé avec la carte (32 caractères au moins)
├── cache/video/       vidéos générées : 8 Go et 30 jours au plus, régénérables, hors sauvegarde
└── data/              seul ce qui est irremplaçable : à sauvegarder
    ├── sessions/      <id>.bin (reçu de la carte), <id>.log, <id>.sqlite ; aussi les trajets du laptop
    ├── rejected/      fichiers reçus illisibles, gardés
    ├── captures/      captures brutes de la carte, jamais effacées, dont on tire les trajets (`docs/synchro.md`)
    ├── archive/       bus entier de la microSD du WiCAN, créé au premier envoi (`firmware/microsd.md`)
    ├── index/         une empreinte SHA-256 par fichier reçu (renvois sans doublon)
    └── status/        device.json (dernier état envoyé par la carte), clock.json (calage du compteur de minutes)
```

Droits : propriétaire `apps` (568) 770, entrée ACL nommée `truenas_admin` rwx, héritées. Le tableau de bord monte
`data/sessions` et `data/status` **en lecture seule** ; seul `ingest` écrit dans `data/`, `dash` n'écrit que dans
`cache/video`. L'export vidéo n'existe que sur le NAS (`--video-cache`) : le tableau de bord du laptop reste direct et
rejeu. GPU : `/dev/dri/renderD128`, groupe `render` de l'hôte (gid 107) dans `compose.yaml` : à revérifier si TrueNAS
change.

## Réseau

| Service | Écoute | Qui y accède |
|---|---|---|
| `dash` (tableau de bord) | `0.0.0.0:30130` ; `--allowed-host` n'accepte que les adresses et noms listés dans `compose.yaml` | par l'IP Tailscale du NAS (filtrée par les ACL) et par son IP locale (LAN, sans filtre ni authentification) |
| `ingest` (réception et synchro) | `0.0.0.0:30131`, jeton | la carte, depuis un Wi-Fi connu ou par le tailnet ; le laptop par l'IP Tailscale du NAS (`dcipher sync`) |

Réseau hôte, comme radarr/sonarr. Écoute sur toutes les interfaces : le démarrage ne dépend pas de Tailscale. Servi
**depuis le NAS, sur son adresse Tailscale** (pas de nœud ni de fonction tailnet dédiés). Aucun nom tailnet
(`*.ts.net`) dans `--allowed-host`. Pas d'authentification : nginx (reverse proxy) et les ACL Tailscale limitent
l'accès. Derrière nginx, le nom de domaine doit être dans `--allowed-host`, sinon le tableau de bord refuse la requête
(403).

## Installation (dans l'ordre)

1. Dataset et droits, **sans sudo**, dans cet ordre : `pool.dataset.create` (`acltype` POSIX, `aclmode` DISCARD) ;
   `midclt call -j filesystem.setacl` avec `uid`/`gid` 568 et l'ACL d'un dataset d'app existant (`filesystem.getacl`),
   **avant** le `mkdir` car la racine neuve appartient à root ; `mkdir` de `src`, `config`, `data/sessions`. Option des
   jobs : `-j`, pas `-job`.
2. Jeton dans `config/ingest-token`, copié dans `~/.config/voiture-ecu/board.env` (laptop, droits 600), puis
   `midclt call -j filesystem.chown` récursif en 568 : sans lui, le fichier appartient à `truenas_admin` et les
   conteneurs (568) ne peuvent pas le lire. **À refaire après chaque `rsync`** vers le dataset.
3. Sources (sans sudo), puis image (**sudo, à lancer à la main**). Code 23 de `rsync` sur la date du dossier racine :
   sans conséquence, l'utilisateur n'en est pas propriétaire. Les sources sont en 660 et `COPY` garde ces droits : le
   `chmod -R a+rX /app` du Dockerfile est indispensable (sans lui : `Permission denied` sur `/app/definitions.yaml`,
   conteneurs arrêtés aussitôt, app `STOPPED`).
   ```sh
   rsync -a --delete --chmod=D770,F660 --no-owner --no-group --exclude .git --exclude .venv --exclude '__pycache__' --exclude '*.egg-info' ./ nas:/mnt/apps/dCipher/src/   # depuis la racine du dépôt
   ssh -t nas sudo docker build -f /mnt/apps/dCipher/src/deploy/nas/Dockerfile -t dcipher:<tag> /mnt/apps/dCipher/src
   ```
4. Application : `midclt call app.create` avec `custom_app: true`, `app_name: dcipher` (TrueNAS et Docker refusent les
   majuscules) et le contenu de `compose.yaml` (`custom_compose_config_string`). `pull_policy: never` : l'image est
   locale.
5. Trajets du laptop : `dcipher sync` (`docs/synchro.md`), propriétaire et droits corrects sans `chown`. À la main,
   sans les `-wal`/`-shm` (le tableau de bord ouvre en `immutable` sur le montage en lecture seule et ignorerait un
   WAL : vérifier qu'ils sont vides avant) :
   `rsync -a --chmod=D770,F660 --no-owner --no-group --exclude '*-wal' --exclude '*-shm' ~/.local/share/voiture-ecu/sessions/ nas:/mnt/apps/dCipher/data/sessions/`,
   puis le `chown` de l'étape 2.
6. Contrôles : `curl http://<IP locale du NAS>:30131/api/health` depuis le LAN (200 ; 401 sans jeton sur les autres
   routes), le tableau de bord depuis le tailnet.
7. Sauvegarde : tâche cloudsync de `data/` vers le stockage distant, chiffrée, quotidienne. Le jeton (`config/`)
   n'est pas sauvegardé : il se régénère, à reporter sur la carte.

**Mise à jour du code, sans sudo** : le code et `definitions.yaml` sont lus dans `/mnt/apps/dCipher/src`, monté en
lecture seule (`PYTHONPATH=/src/src`) ; les conteneurs lancent `python -m dcipher.cli`, l'image n'apporte que Python,
ffmpeg et les pilotes. Il suffit du `rsync` de l'étape 3, du `chown` de l'étape 2, puis de `app.redeploy`.

**Nouvelle image, sudo** : seulement si le Dockerfile ou les dépendances changent (`pyproject.toml`, ffmpeg, pilotes).
Étape 3, puis changer le tag dans `compose.yaml` et `app.update`. Le tag ne change pas tant que l'image ne change pas,
même si le code ou les définitions évoluent.
