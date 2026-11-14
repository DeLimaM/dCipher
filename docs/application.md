# dCipher : commandes, enregistrement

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
| `core/identification.py` | Noms ISO 14229 F180–F19F, rendu texte/hexa, fiche d'identification |
| `core/tripfile.py`, `core/tripstore.py` | Format des trajets de la carte, dossier des trajets |
| `logger/transport.py` | `IsoTpClient.request` = seul chemin d'émission ; gère NRC 0x78 |
| `logger/poller.py` | Identification (VIN, masques de PIDs) puis boucle ; ≥ `min_interval` entre requêtes ; comptage des manques |
| `logger/recorder.py` | Branche `core/frames.py` sur python-can |
| `logger/dids.py` | Inventaire des DID annoncés (lecture seule), comparaison à une base sans extraction |
| `logger/sim.py` | Calculateur simulé ; refuse toute interface autre que vcan |
| `viewer/` | Tableau de bord : direct, rejeu, statistiques d'un trajet ou de tous. Lecture seule, sans bibliothèque |

## Commandes

```sh
L=.venv/bin/dcipher
$L sim --iface vcan0                            # terminal 1 : calculateur simulé
$L record --iface vcan0 --duration 60           # terminal 2 : session
$L record --iface can0 --listen-only            # n'émet rien
$L identify --iface can0 --transmit-on-real-bus # fiche d'identification seule
$L record --iface can0 --transmit-on-real-bus   # interrogation sur le vrai bus : lancée à la main
$L redecode <session>.log                       # nouvelle couche décodée depuis la brute
$L dash                                         # tableau de bord : http://127.0.0.1:8765/
$L dids --iface can0 --transmit-on-real-bus     # inventaire : masques de DID et 4 identifiants
$L dids-compare <x>.dids.json <base>.zip        # compare aux fichiers de même logiciel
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

`test_vcan_integration.py` (simulateur + logger + redecode sur le vrai noyau, vcan0 + can-isotp) est sauté si vcan0 est
absent. `tests/tooling/` couvre le banc avec des bouchons et un pont simulé.

## Limites connues

- Requêtes mono-PID (le décodeur sait déjà lire les réponses multi-PID).
- Trames diffusées : toutes enregistrées en brut ; seules celles de la section
  `broadcast` de `definitions.yaml` sont décodées (mode éco, pédale réelle, compteur de carburant, ordinateur de bord).
- Pas de reprise après déconnexion du pont.

## Tableau de bord (`dcipher dash`)

Direct, rejeu, pages, thèmes, mesures : [`tableau-de-bord.md`](tableau-de-bord.md).

## Synchro, carte en USB, réception sur le NAS

Voir [`synchro.md`](synchro.md) : `dcipher sync`, `push`, `pull`, `dcipher board`, bouton « Board », `dcipher ingest`.
