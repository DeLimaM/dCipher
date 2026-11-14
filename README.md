# dCipher

Lecture, enregistrement et visualisation des données moteur d'une Dacia Sandero 1.5 dCi par la prise OBD.
**Lecture seule** : services autorisés codés en liste blanche, `src/dcipher/core/whitelist.py` et `firmware/components/slcan/slcan.c`.

## Vue d'ensemble

```mermaid
flowchart TB
    subgraph CAR["Voiture"]
        BUS(("Bus CAN<br/>500 kbit/s"))
    end
    subgraph BOARD["Carte ESP32-S3"]
        direction LR
        BRIDGE["Pont slcan"]
        AUTO["Enregistreur autonome<br/>journal flash"]
    end
    subgraph LAPTOP["Laptop"]
        REC["dcipher record"]
        LDASH["Tableau de bord local"]
        SYNC["dcipher sync, board"]
    end
    subgraph NAS["NAS"]
        INGEST["ingest<br/>réception des trajets"]
        STORE[("Trajets")]
        DASH["Tableau de bord"]
    end
    BACKUP[("Hetzner")]

    BUS <-->|"OBD-II, UDS"| BRIDGE
    BUS -->|"écoute seule"| AUTO
    BRIDGE <-->|"USB : slcan"| REC
    REC --> LDASH
    REC --> SYNC
    AUTO -->|"USB : commandes X"| SYNC
    AUTO -->|"Wi-Fi : HTTP"| INGEST
    SYNC <-->|"HTTP"| INGEST
    INGEST --> STORE --> DASH
    STORE -->|"chaque nuit"| BACKUP
```

Trois chemins amènent un trajet au NAS, tous décodés par le même code :

```mermaid
sequenceDiagram
    participant B as Bus CAN
    participant C as Carte
    participant L as Laptop
    participant N as NAS

    rect rgba(127, 127, 127, 0.12)
    Note over B,N: A. Laptop en voiture, bus entier
    B->>C: trames
    C->>L: slcan sur USB
    L->>L: décodage en direct, .log + .sqlite
    L->>N: dcipher sync, à la fin et toutes les 15 min
    end

    rect rgba(127, 127, 127, 0.12)
    Note over B,N: B. Carte seule, envoi Wi-Fi
    B->>C: trames filtrées vers le journal flash
    C->>N: PUT /api/trip dès qu'un Wi-Fi connu est visible
    N->>N: décodage, .bin + .log + .sqlite
    N-->>C: empreinte confirmée, la carte libère le trajet
    end

    rect rgba(127, 127, 127, 0.12)
    Note over B,N: C. Carte seule, lecture USB
    B->>C: trames filtrées vers le journal flash
    C->>L: dcipher board sync
    L->>L: décodage
    L->>N: envoi, puis libération de la carte
    end
```

Détails : [`docs/architecture.md`](docs/architecture.md) pour l'assemblage, [`docs/protocoles.md`](docs/protocoles.md) pour les échanges.

## Modules

| Module | Rôle | Peut dépendre de |
|---|---|---|
| `src/dcipher/core` | signaux, décodage, stockage, format et dossier des trajets | rien |
| `src/dcipher/logger` | interrogation et enregistrement sur le bus, simulateur. **Seul module qui atteint le bus** | `core` |
| `src/dcipher/viewer` | tableau de bord : API (`webserver`, `sessions`, `analysis`, `measures`) et interface (`web/`), identiques sur laptop et NAS | `core` |
| `src/dcipher/server` | NAS seulement : réception des trajets (`ingest`) | `core`, `viewer` |
| `src/dcipher/sync` | laptop : synchro avec le NAS, lecture de la carte par USB | `core` |
| `src/dcipher/cli.py` | la commande `dcipher` : assemble les modules | tous |
| `firmware/` | ESP32-S3 (ESP-IDF) : pont slcan et enregistrement autonome | `definitions.yaml` |
| `banc/` | scripts système : `vcan0`, `can0`, enregistrement | `logger` |
| `deploy/` | NAS (Docker, TrueNAS), laptop (systemd) | |

```mermaid
flowchart TB
    CLI["cli.py"]
    LOGGER["logger<br/>seul à atteindre le bus"]
    SERVER["server<br/>NAS"]
    SYNC["sync<br/>laptop"]
    VIEWER["viewer<br/>laptop et NAS"]
    CORE["core<br/>socle sans bus"]
    DEFS[("definitions.yaml")]
    FW["firmware"]

    CLI --> LOGGER
    CLI --> SERVER
    CLI --> SYNC
    CLI --> VIEWER
    LOGGER --> CORE
    SERVER --> VIEWER
    SERVER --> CORE
    SYNC --> CORE
    VIEWER --> CORE
    DEFS --> CORE
    DEFS -->|"tables générées"| FW
```

`definitions.yaml` est la source de vérité des signaux : lue par le Python, elle génère aussi les tables du firmware (`firmware/tools/gen_tables.py`).
Les frontières sont vérifiées par `tests/test_architecture.py` : un import interdit fait échouer les tests.

## Protocoles

```mermaid
flowchart TB
    subgraph BUS["Sur le bus"]
        SIG["Signaux : formules de definitions.yaml"]
        OBD["OBD-II : modes 01, 03, 09"]
        UDS["UDS : services 19, 22"]
        ISO["ISO-TP"]
        CAN["CAN 500 kbit/s, 11 bits"]
        BC["Trames diffusées"]
        SIG --> OBD --> ISO --> CAN
        SIG --> UDS --> ISO
        SIG --> BC --> CAN
    end
    subgraph LINKS["Entre les machines"]
        SL["slcan : texte sur USB ou TCP"]
        XS["Commandes X : service USB"]
        ING["HTTP + jeton : trajets, synchro"]
        API["HTTP, gzip, ETag, SSE : tableau de bord"]
    end
    subgraph FILES["Fichiers"]
        BIN[".bin : trajet binaire"]
        LOG[".log : format candump"]
        SQL[".sqlite : mesures, en WAL"]
    end
    CAN -.-> SL
    SL -.-> LOG
    XS -.-> BIN
    ING -.-> BIN
    LOG -.-> SQL
    SQL -.-> API
```

Formats exacts, séquences et machines à états : [`docs/protocoles.md`](docs/protocoles.md).

## Installation

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev,banc,logger]'
```

Extras : `logger` (python-can, pour parler au bus), `banc` (pyserial), `dev` (tests). Sans `logger`, les commandes du bus sont absentes.

## Tests et qualité

```sh
.venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
.venv/bin/python -m pytest          # couverture minimale : 90 %
make -C firmware/test/host          # cœur du firmware, sans ESP-IDF
```

Le JavaScript n'a pas de tests automatiques : à vérifier dans un navigateur (`docs/tableau-de-bord.md`, « Vérifier »).

## Documentation

- `docs/architecture.md` : schémas de la stack : machines, NAS, réseau, modules, firmware
- `docs/protocoles.md` : schémas des protocoles : CAN, ISO-TP, OBD, UDS, slcan, formats, API
- `docs/application.md` : commandes, enregistrement, limites
- `docs/tableau-de-bord.md` : tableau de bord (direct, rejeu, pages, thèmes, mesures)
- `docs/tous-les-trajets.md` : All trips, cumul de tous les trajets
- `docs/synchro.md` : synchro NAS, carte en USB, réception
- `docs/performance.md` : cache, rendu, comment mesurer
- `firmware/README.md` : pont slcan, sécurité, construire et flasher
- `firmware/autonome.md` : enregistreur autonome, envoi au NAS, service USB
- `firmware/wican.md`, `firmware/veille.md`, `firmware/led.md`, `firmware/microsd.md` : WiCAN Pro, veille, LED, archive microSD
- `deploy/nas/README.md` : déploiement sur le NAS
