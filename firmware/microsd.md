# microSD du WiCAN Pro : archive du bus entier

La carte archive **toutes** les trames 11 bits du bus, puis les envoie au NAS par le lien du moment (réseau connu ou
partage de connexion). Sur le WiCAN Pro, l'archive va sur la microSD ; sans carte (ou carte en panne), dans la
mémoire interne, ~20 min de bus seulement (`autonome.md`). La Waveshare n'a pas de lecteur (`XD none`) : toujours la
mémoire interne.

## Mise en service

1. **Capacité réelle** (contrefaçons fréquentes). Avec un lecteur USB : `lsblk`, puis
   `sudo f3probe --destructive --time-ops /dev/sdX`. Sans lecteur : le WiCAN le fait (étape 4).
2. Carte insérée **avant** de brancher le WiCAN : elle n'est cherchée qu'au démarrage. La fente est sur la face avant,
   sans ouvrir le boîtier.
3. Flash, WiCAN sur l'OBD contact coupé, USB-C au laptop (NVS conservée) :
   `cd firmware && BOARD=wican ./idf.sh -p /dev/ttyACM0 flash`.
4. `dcipher board status` : `archive on SD card`. `dcipher board sd` : `SD card: ready, 29.x GB, archive xxxxxxxx
   (new)`. Puis `dcipher board sd-check --erase` : `SD card OK: 80 blocks written and read back…`. `FAILED` : carte à
   rendre. `absent` : carte non vue (mal insérée).
5. Premier essai : laptop débranché, **WiCAN débranché puis rebranché sur l'OBD** (sinon il reste en pont, qui n'archive
   rien), contact mis 1 à 2 min, contact coupé, puis laptop rebranché **sans attendre la veille** (en veille, l'USB ne
   le réveille pas) : `dcipher board status` doit montrer des secteurs (~185 par minute de bus entier) en attente du
   NAS.
6. À portée d'un réseau connu : `archive/<carte>/` se remplit sur le NAS, le tableau de bord montre `Archive`
   (`SD card, 29.x GB`), `Waiting for the NAS`, `Uploads since start`, `Records lost` (attendu : 0).

## Sur la carte (`components/tripcore/tcarchive.c`)

- Pas de système de fichiers : un anneau de secteurs de 4 Ko à partir du bloc 2048 (1 Mio), écrits à la suite. Une
  coupure n'abîme que le secteur en cours (CRC). Le FAT d'origine est écrasé.
- En-tête de secteur (32 octets) : `DCAR`, identifiant de l'archive (tiré au formatage), numéro croissant, numéro de
  la capture depuis le démarrage, longueur, drapeaux (premier secteur),
  CRC32, puis `0xFF`. Un secteur d'un ancien formatage ou d'un tour précédent n'est jamais pris pour un neuf.
- Point de reprise (blocs 0 et 1, alternés, le plus récent valide l'emporte) : tête, prochain numéro, premier numéro
  pas encore confirmé par le NAS, secteurs écrasés. Écrit tous les 256 secteurs écrits (1 Mo, ~80 s de bus), tous les
  256 secteurs confirmés par le NAS, avant la veille, et avant de réutiliser un secteur dont l'envoi n'est pas encore
  noté. Un accusé perdu à la coupure fait renvoyer des secteurs que le NAS reconnaît. Au démarrage, seuls les secteurs
  écrits depuis sont relus : balayer 32 Go prendrait une heure.
- Carte pleine de secteurs non envoyés : les plus anciens sont écrasés et comptés (`overwritten`). 32 Go ≈ 700 h de bus.
- Contenu : chaque capture au format des trajets (`src/dcipher/core/tripfile.py`), **sans filtre** : toutes les
  trames 11 bits, les événements, un repère d'heure par morceau.
- Même anneau dans la mémoire interne (`ta_flash_dev`) : points de reprise dans les deux premiers secteurs de la
  partition, données ensuite, chaque secteur effacé avant d'être écrit.
- Brochage (`hw_config.h` de wican-fw v4.52p) : CLK 21, CMD 47, D0 à D3 = 14, 13, 12, 48, détection 40 (lue pour
  `XD`, pas utilisée pour décider), 4 bits, 40 MHz.

## Dans le firmware (`main/archive.c`, `main/auto_mode.c`)

- L'enregistreur n'attend jamais la carte : il remplit des tampons pris à un réservoir de 256 (1 Mo en PSRAM, ~80 s
  de bus entier) et les rend à la tâche `archive` (cœur 1, priorité 7, sous l'enregistreur). Plus de tampon libre : la
  capture est coupée entre deux enregistrements, puis reprend en un morceau neuf (en-tête, puis événement
  `archive_gap` = 6, nombre d'enregistrements perdus, compté dans `archive_lost`).
- 3 écritures ratées de suite sur la microSD : l'archive passe à la mémoire interne jusqu'au prochain démarrage
  (`store: flash`, `sd: failed`), la capture reprend en un morceau neuf. Mémoire interne en panne aussi :
  `state: failed`, plus rien n'est gardé (LED de défaut, `led.md`).
- Envoi par la tâche réseau, sur le lien du moment : un réseau connu, ou à défaut le **partage de connexion** (données
  mobiles, ~45 Mo par heure de conduite), du plus ancien secteur au plus récent. Morceaux de 64 secteurs (256 Ko), 16
  (64 Ko) par le partage, relus et contrôlés sur la carte, empreinte SHA-256. Le NAS refuse ou ne répond pas comme
  attendu : rien n'est marqué, nouvel essai dans 10 min. Un secteur illisible en tête est sauté (`skipped`) : le NAS
  voit un trou.
- Veille et bascule en pont : capture fermée, tampons écrits, point de reprise posé, puis arrêt de la tâche `archive`
  (l'hôte SDMMC reste initialisé, la carte reste alimentée).
- Le pont (laptop branché) n'archive rien : le laptop enregistre lui-même le bus entier.

## Commandes USB (pont, canal fermé)

| Commande | Réponse |
|---|---|
| `XD` | `XD ready détection Mo carte secteurs prochain premier_non_envoyé écrasés relus neuve` ; `XD absent`, `XD failed`, `XD none` (Waveshare) |
| `XT erase` | Contrôle de capacité **destructif** : 80 blocs (carte de 32 Go) marqués de leur adresse (positions qui se recouvrent sur une fausse carte de 2^k blocs, balayage régulier, dernier bloc), relus ; points de reprise effacés, archive neuve. `XT ok 80 0 Mo` ou `XT bad 80 n Mo` |

`XI` donne le stockage en service (`sd`, `flash`). Côté laptop : `dcipher board status`, `dcipher board sd`,
`dcipher board sd-check --erase` (`src/dcipher/sync/board.py`).

## Sur le NAS (`src/dcipher/core/archive.py`, `PUT /api/archive`)

- Chaque morceau est contrôlé en entier (CRC, identifiant, numéros consécutifs) avant d'écrire quoi que ce soit.
- Chaque capture devient `archive/<carte>/<numéro du premier secteur>.bin`, lisible par `parse_trip`. Un trou ferme
  la capture en cours ; la suite sans début est écartée (`orphans` dans `state.json`). Renvoi d'un morceau déjà reçu :
  ignoré (`duplicate`). Coupure entre données et état : réparée au morceau suivant.
- Avec `dcipher ingest --trips-from archive` (réglage du NAS, `deploy/nas/compose.yaml`), les trajets, le direct et
  le tableau de bord sont tirés de l'archive (`../docs/synchro.md`).
