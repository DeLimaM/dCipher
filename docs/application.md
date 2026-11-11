# dCipher : commandes, tableau de bord, vidéo

Vue d'ensemble des modules, installation, tests : `README.md` à la racine. Schémas : [`architecture.md`](architecture.md), [`protocoles.md`](protocoles.md). Transport ISO-TP : module noyau `can-isotp`
(socket Python native, pas de bibliothèque).

## Enregistrement

```
poller ──(IsoTpClient.request : liste blanche)──► socket ISO-TP noyau ──► bus
                                                                          │
recorder ◄── socket CAN brute (python-can) ◄──────────────────────────────┘
   ├─ couche brute  : <session>.log  (format candump -l, rejouable par canplayer)
   └─ ISO-TP passif → décodeur → <session>.sqlite
```

Le décodage se fait **en écoutant le bus**, pas à partir des réponses du
poller : le même chemin (`core/frames.py`) sert en direct, en écoute seule, pour `redecode` et pour les trajets de la carte.

| Fichier | Rôle |
|---|---|
| `core/whitelist.py` | Services autorisés 0x01, 0x03, 0x09, 0x19, 0x22 ; ID 0x7DF, 0x7E0–0x7E7 |
| `core/definitions.py` + `definitions.yaml` | Signaux, formules, périodes, versionnés |
| `core/formula.py` | Évaluation sûre des formules (AST, pas d'`eval`) |
| `core/decoder.py` | Réponses → échantillons (+ dérivés : suralimentation, L/100 km) et événements (VIN, PIDs supportés, défauts, refus) |
| `core/isotp_passive.py` | Réassemblage ISO-TP depuis les trames brutes |
| `core/frames.py` | Trame → couche brute et couche décodée, sans accès au bus |
| `core/storage.py` | Fichier candump + SQLite (tables `session`, `signal`, `sample`, `event`, WAL) |
| `core/identification.py` | Noms ISO 14229 F180–F19F, rendu texte/hexa, fiche du J1 |
| `core/tripfile.py`, `core/tripstore.py` | Format des trajets de la carte, dossier des trajets |
| `logger/transport.py` | `IsoTpClient.request` = seul chemin d'émission ; gère NRC 0x78 |
| `logger/poller.py` | Identification (VIN, masques de PIDs) puis boucle ; ≥ `min_interval` entre requêtes ; comptage des manques |
| `logger/recorder.py` | Branche `core/frames.py` sur python-can |
| `logger/dids.py` | Inventaire des DID annoncés (lecture seule), comparaison à une base sans extraction |
| `logger/sim.py` | Calculateur simulé ; refuse toute interface autre que vcan |
| `viewer/` | Tableau de bord : direct, rejeu, statistiques d'un trajet ou de tous, comparaison. Lecture seule, uPlot embarqué |

## Commandes

```sh
L=~/Nextcloud/cld/voiture-ecu/dcipher/.venv/bin/dcipher
$L sim --iface vcan0                       # terminal 1 : calculateur simulé
$L record --iface vcan0 --duration 60         # terminal 2 : session
$L record --iface can0 --listen-only      # J2 : n'émet rien
$L identify --iface can0 --transmit-on-real-bus # J1 : fiche d'identification seule
$L record --iface can0 --transmit-on-real-bus   # J1/J3 : lancé par moi, jamais par Claude
$L redecode <session>.log                  # nouvelle couche décodée depuis la brute
$L dash                                     # tableau de bord : http://127.0.0.1:8765/
$L dids --iface can0 --transmit-on-real-bus # inventaire : masques de DID et 4 identifiants
$L dids-compare <x>.dids.json <base>.zip    # compare aux fichiers de même logiciel
```

- Identification (début de `record`, ou `identify` seule) : mode 09 (VIN,
  CALID, nom), masques de PIDs, puis UDS 0x22 F180–F19F (32 requêtes,
  ≥ `min_interval` entre chacune). Balayage arrêté si NRC 0x11 (service non
  supporté) ou 3 silences d'affilée. `--no-uds` pour s'en passer.
- Sessions dans `~/.local/share/voiture-ecu/sessions/` (hors Nextcloud),
  `--out` pour changer.
- `record` refuse d'émettre sur une interface non-vcan sans
  `--transmit-on-real-bus` (type lu par `ip -d -j link`).
- Rejeu d'une capture : `dcipher record --listen-only` d'un côté,
  `canplayer -I <session>.log vcan0=can0` (ou `vcan0=vcan0`) de l'autre.

## Tests

Au 10/11/2026 : 675 tests OK, 1 sauté (vcan0 absent), couverture 99,0 % (branches comprises), ruff propre. `test_vcan_integration.py` (simulateur +
logger + redecode sur le vrai noyau, vcan0 + can-isotp) est sauté si vcan0 est absent. `tests/tooling/` couvre le banc avec des bouchons et un pont simulé.

Rejeu vérifié le 03/11/2026 : session de 5 s face au simulateur (161 trames),
rejouée par `canplayer` vers vcan0 sous `record --listen-only` → mêmes 104
échantillons sur 16 signaux (comptes, min, max, moyennes), même VIN, mêmes
événements.

## Limites connues

- Requêtes mono-PID (le décodeur sait déjà lire les réponses multi-PID).
- Trames diffusées : toutes enregistrées en brut ; seules celles de la section
  `broadcast` de `definitions.yaml` sont décodées (mode éco, pédale réelle, compteur de carburant, ordinateur de bord).
- Pas de reprise après déconnexion du pont (critère de fin de phase 1).

## Tableau de bord (`dcipher dash`)

Serveur local sans dépendance ajoutée (bibliothèque standard) et interface sans réseau. uPlot 1.6.31 est
embarqué dans `viewer/web/` (MIT, `uPlot.LICENSE`). Bases ouvertes en `mode=ro`, écoute sur `127.0.0.1`, hôtes
étrangers refusés : aucun chemin vers le bus. Le direct suit la base écrite par `record` (Server-Sent Events).

- **Interface et commandes en anglais** (choix du 07/11). Onglets : Dashboard (tuiles, états, fenêtre glissante), Charts
  synchronisées (glisser = portion), Stats (indicateurs, temps par bande, carte régime/couple, tableau), All trips (tous les trajets cumulés),
  Compare, Diagnostics.
- **Une grandeur = une mesure** (`MEASURES` dans `viewer/measures.py`) : une unité, une couleur par type, et des sources essayées dans
  l'ordre (ex. pression d'admission : `2401`, sinon PID `0B`). Pressions en bar ; admission et consigne **relatives** à l'atmosphère, 0 au ralenti. Les
  signaux bruts, doublons et témoins (`DIAGNOSTIC_ONLY`) ne se voient que dans Diagnostics. Ajouter un signal impose de le
  placer dans l'un des deux (vérifié par `test_dash.py`). `status:` dans `definitions.yaml` affiche un badge.
- Un panneau = une unité, un type, 4 courbes au plus, distinguées par le tracé. Thème sombre unique ; palette `--t-*` de
  `style.css`, passée au contrôle daltonisme et contraste : la couleur ne désigne que le type, rouge et ambre restent aux alertes.
  Type `acceleration` (violet, 11/11) : g latéraux et longitudinaux ; pression de freinage en unités brutes, type `other`
  (`../../dynamique.md`).
- **Trajets** : panneau latéral (`/` ou clic), groupés par jour avec recherche, filtre Trips/All (trajet : 0,2 km au
  moins), flèches ‹ › et clavier ; sert aussi à choisir B dans Comparer. Essayé avec 2 000 sessions : liste 50 ms (1,4 s au
  premier appel), ouverture 41 ms, frappe 2 à 24 ms.
- **Taille** (08/11) : toute l'interface suit la fenêtre, via `html { font-size }` dans `style.css` (1rem = 10 px jusqu'à
  1650 px de large, 15,5 px en 2560×1440) et `uiScale()` pour uPlot. Le tableau de bord remplit la hauteur (`fitCockpit`).
  *Vérifié dans Chrome headless de 390 à 2560 px de large, pas dans Firefox.*
- **Puissance** (`power_kw`, 08/11) : couple × régime / 9549, depuis la trame 0x186, donc aussi en écoute seule ; un dérivé
  peut désormais lire une trame diffusée. Affichée en chevaux métriques (`hp`, 66 kW = 90, `KW_TO_METRIC_HP`). Maximum 57,9 kW,
  soit 79 hp, sur les trajets du 07/11 : **estimation du calculateur**, pas une mesure au banc. Anciens trajets : `redecode --overwrite`.
- **Grille** (08/11) : tableau de bord en 6 courbes, 3 colonnes sur 2 rangées (2 colonnes sous 1100 px, 1 sur téléphone) ; tuiles
  sur 2 rangées. Rangées en flex : une rangée incomplète s'étire, jamais de case vide. La vidéo garde les 4 premières courbes.
- **Barre de lecture** (08/11) : l'échelle du tableau de bord n'est pas recalculée à chaque image (`docs/performance.md`). `placeOverlays` borne donc
  la position à la fin de l'échelle, sinon la barre est masquée à presque chaque image (*simulé à 240 Hz : 1200 images masquées
  sur 1200 avant, 0 après*). Le navigateur cale un trait de 1 px sur un pixel entier : à ×1, sauts visibles toutes les 0,4 s.
  `placeHead` rend la position exacte par les bords d'un trait de 2 px sur trois colonnes, gamma compensé. Le centre reste plein : réparti sur deux colonnes, un trait de 1 px gardait
  sa lumière totale mais voyait sa crête varier du simple au double, ce qui le faisait pulser en bougeant (`docs/performance.md`). Un flou sous le pixel avait d'abord été soupçonné : réfuté par les pixels.
  `keepWidth` redimensionne à l'image suivante, sinon le navigateur signale une boucle ResizeObserver (*3 erreurs avant, 0 après*).
  Pour tester dans un vrai Firefox : `firefox --headless --marionette`, le JavaScript n'ayant pas de tests automatiques.
- Rejeu de ×0,25 à ×32, boucle sur une portion, espace et flèches au clavier, lien partageable (`#s=…&tab=…&t=…`).
- Moyennes pondérées par le temps. Trames `can:` tenues jusqu'au changement suivant, les autres 30 s au plus.
- **Export vidéo : sur le NAS uniquement** (décision du 08/11 ; activé par `--video-cache`, bouton absent sinon : le
  tableau de bord du laptop ne sert qu'au direct et au rejeu). MP4 H.264 en 1080p ou 720p, 30 images/s, trajet ou portion, de
  ×1 à ×32, 1,5 Go au plus. `server/videorender.py` dessine avec cairo (5,4 ms par image 1080p, *mesuré sur le laptop le 08/11*) et
  envoie les images à ffmpeg `h264_vaapi` ; `server/videojobs.py` valide la demande, en traite une à la fois dans un processus à part
  (`nice 10`) et garde le résultat. **Cache** : 8 Go, 30 jours après génération, plus anciennes d'abord ; clé = trajet (taille,
  date), définitions, options, `RENDER_VERSION` (**à incrémenter si le dessin change**). Jamais d'encodage `h264_vaapi` à
  lancer sur le laptop : bug VCN (`machines/t14sg4/hang-vcn.md`). Les tests remplacent ffmpeg par un script.
  Le dessin double celui de `viewer/web/charts.js` et `cockpit.js` pour les couleurs (lues dans `style.css`), pas pour la mise en page. 8 tuiles (pas de batterie, 08/11) ; le chiffre
  est réduit si la valeur la plus large de la vidéo ne tient pas à côté de l'unité, une fois pour toute la vidéo (`tile_value_sizes`).
- **All trips** (10/11) : tous les trajets terminés cumulés, le direct et les essais à l'arrêt à part ; un clic sur un min ou un
  max ouvre le trajet à cet instant. Contenu, calcul, cache, vérifications : [`tous-les-trajets.md`](tous-les-trajets.md).
- **Performances** : mesures, cache, choix écartés dans `docs/performance.md`.
- Manques et refus viennent de la session d'origine : ils n'existent pas dans un `.redecode.sqlite`.
- `redecode --overwrite` remplace un `.redecode.sqlite` (jamais la session d'origine).
- Refonte vérifiée le 07/11 dans Chrome piloté (toutes les vues, lecture ×8, portion, téléphone, direct simulé, export
  vidéo) et Firefox (Bord, sélecteur, Comparer) : scénarios non conservés, le JavaScript n'a pas de tests automatiques. Version
  précédente utilisée en direct sur un aller-retour le 07/11 ; **la refonte n'a pas encore roulé**.

## Synchro, carte en USB, réception sur le NAS

Voir `docs/synchro.md` : `dcipher sync`, `push`, `pull`, `dcipher board`, bouton « Board », `dcipher ingest`.
