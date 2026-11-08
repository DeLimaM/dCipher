# dCipher

Lecture, enregistrement et visualisation des données moteur d'une Dacia Sandero 1.5 dCi par la prise OBD.
**Lecture seule** : services autorisés codés en liste blanche, `src/dcipher/core/whitelist.py` et `firmware/components/slcan/slcan.c`.

## Modules

| Module | Rôle | Peut dépendre de |
|---|---|---|
| `src/dcipher/core` | signaux, décodage, stockage, format et dossier des trajets | rien |
| `src/dcipher/logger` | interrogation et enregistrement sur le bus, simulateur. **Seul module qui atteint le bus** | `core` |
| `src/dcipher/viewer` | tableau de bord : API (`webserver`, `sessions`, `analysis`, `measures`) et interface (`web/`), identiques sur laptop et NAS | `core` |
| `src/dcipher/server` | NAS seulement : réception des trajets (`ingest`), rendu vidéo (`videojobs`, `videorender`) | `core`, `viewer` |
| `src/dcipher/sync` | laptop : synchro avec le NAS, lecture de la carte par USB | `core` |
| `src/dcipher/cli.py` | la commande `dcipher` : assemble les modules | tous |
| `firmware/` | ESP32-S3 (ESP-IDF) : pont slcan et enregistrement autonome | `definitions.yaml` |
| `banc/` | scripts système : `vcan0`, `can0`, enregistrement | `logger` |
| `deploy/` | NAS (Docker, TrueNAS), laptop (systemd) | |

`definitions.yaml` est la source de vérité des signaux : lue par le Python, elle génère aussi les tables du firmware (`firmware/tools/gen_tables.py`).
Les frontières sont vérifiées par `tests/test_architecture.py` : un import interdit fait échouer les tests.

## Installation

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev,banc,video,logger]'
```

Extras : `logger` (python-can, pour parler au bus), `video` (cairo), `banc` (pyserial), `dev` (tests). Sans `logger`, les commandes du bus sont absentes.

## Tests et qualité

```sh
.venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
.venv/bin/python -m pytest          # couverture minimale : 90 %
make -C firmware/test/host          # cœur du firmware, sans ESP-IDF
```

Le JavaScript n'a pas de tests automatiques : à vérifier dans un navigateur.

## Documentation

- `docs/application.md` : commandes, tableau de bord, vidéo
- `docs/synchro.md` : synchro NAS, carte en USB, réception
- `docs/performance.md` : mesures, cache, choix écartés
- `firmware/README.md`, `firmware/autonome.md` : firmware
- `deploy/nas/README.md` : déploiement sur le NAS
