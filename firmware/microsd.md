# microSD du WiCAN Pro : archive du bus entier (`auto-18`)

Décision, volumes et choix de la carte : `../../bus-complet.md` (notes hors dépôt). Ici : ce que fait le firmware, la
réception sur le NAS, la procédure de mise en service, l'état des essais.

## État (12/11/2026)

- **Écrit le 12/11, fusionné dans `main` (`a1fcdff`, pas poussé), rien d'essayé sur le WiCAN.** Vérifié sur le laptop seulement (*le 12/11*) :
  tests hôte C (`tcarchive.c` et `tripnet.c` : 100 % des lignes), suite Python (718 tests, 99 %), firmwares WiCAN et
  Waveshare compilés sans avertissement (image WiCAN 1,1 Mo, 44 % de la partition libre ; RAM interne 46 %).
- **NAS mis à jour le 12/11** (`../deploy/nas/README.md`, *vérifié* : route en place, rien encore reçu). Un NAS qui
  refuserait : la carte garde tout, réessaie toutes les 10 min, et le reste (trajets filtrés, direct) ne change pas.
- *Non vérifiés* : lecteur et brochage (repris de `hw_config.h` de wican-fw v4.52p : CLK 21, CMD 47, D0 à D3 = 14,
  13, 12, 48, détection 40, 4 bits, 40 MHz, sans tirage interne), sens de la broche de détection (valeur brute
  affichée, jamais utilisée), emplacement du lecteur (boîtier à ouvrir ?), débit réel d'écriture, débit d'envoi par
  le Wi-Fi de la maison, consommation en veille avec une carte.

## Mise en service

1. **Capacité réelle** (contrefaçons fréquentes). Le laptop n'a pas de lecteur de cartes (*vu le 12/11* : ni
   `mmcblk`, ni lecteur USB ; `f3` 8.0 installé). Avec un lecteur USB : `lsblk`, puis
   `sudo f3probe --destructive --time-ops /dev/sdX`. Sans lecteur : le WiCAN le fait (étape 4).
2. Carte insérée **avant** de brancher le WiCAN : elle n'est cherchée qu'au démarrage.
3. Flash, WiCAN sur l'OBD contact coupé, USB-C au laptop (journal interne et NVS conservés) :
   `cd firmware && BOARD=wican ./idf.sh -p /dev/ttyACM0 flash`.
4. `dcipher board sd` : `SD card: ready, 29.x GB, archive xxxxxxxx (new)`. Puis
   `dcipher board sd-check --erase` : `SD card OK: 80 blocks written and read back…` (carte de 32 Go). `FAILED` : carte à rendre.
   `absent` : carte non vue (mal insérée, ou brochage faux).
5. Premier essai : laptop débranché, contact mis 1 à 2 min, contact coupé, puis laptop rebranché (bascule en pont) :
   `dcipher board sd` doit montrer des secteurs écrits (~185 par minute de bus entier) en attente du NAS.
6. À portée du Wi-Fi de la maison : `archive/<carte>/` se remplit sur le NAS, le
   tableau de bord montre `SD card`, `Bus archive to send`, `Archive uploads`, `Archive records lost` (attendu : 0).

Retour arrière : flasher `main` (`auto-17`) ; il ignore la carte, qui peut rester en place.

## Sur la carte (`components/tripcore/tcarchive.c`)

- Pas de système de fichiers : un anneau de secteurs de 4 Ko à partir du bloc 2048 (1 Mio), écrits à la suite. Une
  coupure n'abîme que le secteur en cours (CRC). Le FAT d'origine est écrasé.
- En-tête de secteur (32 octets) : `DCAR`, identifiant de l'archive (tiré au formatage), numéro croissant, numéro de
  la capture (celui du journal interne : même capture que le trajet filtré), longueur, drapeaux (premier secteur),
  CRC32, puis `0xFF`. Un secteur d'un ancien formatage ou d'un tour précédent n'est jamais pris pour un neuf.
- Point de reprise (blocs 0 et 1, alternés, le plus récent valide l'emporte) : tête, prochain numéro, premier numéro
  pas encore confirmé par le NAS, secteurs écrasés. Écrit tous les 256 secteurs (1 Mo, ~80 s de bus), à chaque accusé
  du NAS et avant la veille. Au démarrage, seuls les secteurs écrits depuis sont relus : balayer 32 Go prendrait une
  heure.
- Carte pleine de secteurs non envoyés : les plus anciens sont écrasés et comptés (`overwritten`). 32 Go ≈ 700 h de bus.
- Contenu : chaque capture au format des trajets (`src/dcipher/core/tripfile.py`), **sans filtre** : toutes les
  trames 11 bits, les événements, un repère d'heure par morceau.

## Dans le firmware (`main/archive_sd.c`, `main/auto_mode.c`)

- L'enregistreur n'attend jamais la carte : il remplit des tampons pris à un réservoir de 256 (1 Mo en PSRAM, ~80 s
  de bus entier) et les rend à la tâche `sd` (cœur 1, priorité 7, sous l'enregistreur). Plus de tampon libre : la
  capture est coupée entre deux enregistrements, puis reprend en un morceau neuf (en-tête, puis événement
  `archive_gap` = 6, nombre d'enregistrements perdus, compté dans `archive_lost`).
- 3 écritures ratées de suite : archive abandonnée jusqu'au prochain démarrage (`state: failed`).
- Envoi par la tâche réseau, **réseaux connus seulement, jamais le partage de connexion** (données mobiles) : après
  les trajets filtrés ; contact mis, en alternance avec le direct. Morceaux de 64 secteurs (256 Ko), relus et
  contrôlés sur la carte, empreinte SHA-256. Le NAS refuse ou ne répond pas comme attendu : rien n'est marqué, nouvel
  essai dans 10 min. Un secteur illisible en tête est sauté (`skipped`) : le NAS voit un trou.
- Veille et bascule en pont : capture fermée, tampons écrits, point de reprise posé, puis arrêt de la tâche `sd`.
- Le pont (laptop branché) n'archive rien : le laptop enregistre lui-même le bus entier.

## Commandes USB (pont, canal fermé)

| Commande | Réponse |
|---|---|
| `XD` | `XD ready détection Mo carte secteurs prochain premier_non_envoyé écrasés relus neuve` ; `XD absent`, `XD failed`, `XD none` (Waveshare) |
| `XT erase` | Contrôle de capacité **destructif** : 80 blocs (carte de 32 Go) marqués de leur adresse (positions qui se recouvrent sur une fausse carte de 2^k blocs, balayage régulier, dernier bloc), relus ; points de reprise effacés, archive neuve. `XT ok 80 0 Mo` ou `XT bad 80 n Mo` |

Côté laptop : `dcipher board sd`, `dcipher board sd-check --erase` (`src/dcipher/sync/board.py`).

## Sur le NAS (`src/dcipher/core/archive.py`, `PUT /api/archive`)

- Chaque morceau est contrôlé en entier (CRC, identifiant, numéros consécutifs) avant d'écrire quoi que ce soit.
- Chaque capture devient `archive/<carte>/<numéro du premier secteur>.bin`, lisible par `parse_trip`. Un trou ferme
  la capture en cours ; la suite sans début est écartée (`orphans` dans `state.json`). Renvoi d'un morceau déjà reçu :
  ignoré (`duplicate`). Coupure entre données et état : réparée au morceau suivant.
- **À faire** : rattacher une archive à son trajet (même `boot` et `session` dans l'en-tête), la convertir en `.log`
  pour `redecode`. L'archive part aussi dans la sauvegarde Hetzner quotidienne (~16 Go/an à 1 h de conduite par jour) :
  à garder ou à exclure, à trancher.
