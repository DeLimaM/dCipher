# Architecture

Comment la stack est assemblée : machines, réseau, modules, processus, stockage. Le détail des échanges (trames, octets, requêtes) est dans [`protocoles.md`](protocoles.md).

Les schémas sont en Mermaid, affiché directement par GitHub.

**Sommaire** : [1. Machines](#1-machines-et-liaisons) · [2. Chemins des trajets](#2-les-trois-chemins-dun-trajet) · [3. NAS](#3-déploiement-sur-le-nas) · [4. Réseau](#4-réseau-et-accès) · [5. Modules](#5-modules-python) · [6. Commande](#6-la-commande-dcipher) · [7. Enregistrement](#7-enregistrement-sur-le-laptop) · [8. Décodage](#8-du-bus-aux-mesures) · [9. Stockage](#9-stockage) · [10. Serveur du tableau de bord](#10-serveur-du-tableau-de-bord) · [11. Interface](#11-interface-web) · [12. Vidéo](#12-export-vidéo) · [13. Firmware](#13-firmware) · [14. Lecture seule](#14-lecture-seule--les-barrières)

## 1. Machines et liaisons

```mermaid
flowchart TB
    subgraph CAR["Voiture : Sandero 1.5 dCi"]
        direction LR
        ECU["Calculateur moteur Bosch<br/>requêtes 7E0, réponses 7E8"] --- BUS(("Bus CAN<br/>500 kbit/s"))
        OTHERS["Autres calculateurs<br/>trames diffusées"] --- BUS
        BUS --- OBD["Prise OBD<br/>6 CAN-H, 14 CAN-L<br/>16 +12 V, 4 masse"]
    end

    subgraph ADAPTER["Adaptateur"]
        direction LR
        WS["Waveshare ESP32-S3<br/>pont slcan ou enregistreur autonome<br/>journal flash 14,6 Mo"]
        WICAN["WiCAN Pro<br/>à venir, remplace la Waveshare"]
    end

    subgraph LAPTOP["Laptop t14sg4"]
        CAN0["can0 : slcand + SocketCAN"]
        REC["dcipher record"]
        LOCAL[("sessions locales")]
        DASHL["dcipher dash<br/>127.0.0.1:8765"]
        USBC["dcipher board"]
        TIMER["dcipher sync<br/>timer 15 min"]
        CAN0 --> REC --> LOCAL --> DASHL
        LOCAL <--> TIMER
        USBC --> LOCAL
    end

    subgraph NAS["NAS TrueNAS"]
        INGEST["dcipher ingest<br/>:30131"]
        DATA[("data/sessions")]
        DASHN["dcipher dash<br/>:30130"]
        INGEST --> DATA --> DASHN
    end

    HETZNER[("Hetzner Storage Box<br/>sauvegarde chiffrée")]
    BROWSER["Navigateur"]

    OBD <-->|"câble OBD"| WS
    OBD -.-> WICAN
    WS <-->|"USB : slcan"| CAN0
    WS -->|"USB : commandes X"| USBC
    WICAN -.->|"TCP : slcan"| CAN0
    WS -->|"Wi-Fi : HTTP PUT"| INGEST
    TIMER <-->|"HTTP + jeton"| INGEST
    DATA -->|"chaque nuit"| HETZNER
    DASHN --> BROWSER
    DASHL --> BROWSER
```

## 2. Les trois chemins d'un trajet

Un trajet peut arriver au NAS par trois chemins. Tous passent par le même code de décodage (`core/frames.py`) et produisent les mêmes fichiers.

```mermaid
flowchart TB
    BUS(("Bus CAN"))

    subgraph A["A. Laptop en voiture"]
        A1["Pont slcan USB"] --> A2["dcipher record<br/>interroge et écoute"]
        A2 --> A3[".log + .sqlite<br/>bus entier"]
        A3 --> A4["dcipher sync<br/>à la fin et toutes les 15 min"]
    end

    subgraph B["B. Carte seule, Wi-Fi"]
        B1["Enregistreur autonome<br/>trames filtrées"] --> B2["Journal flash"]
        B2 --> B3["PUT /api/trip<br/>dès qu'un Wi-Fi connu est visible"]
    end

    subgraph C["C. Carte seule, USB"]
        C1["Journal flash"] --> C2["dcipher board sync<br/>commandes X"]
        C2 --> C3["Décodé sur le laptop"]
        C3 --> C4["dcipher push"]
    end

    BUS --> A1
    BUS --> B1
    BUS --> C1

    STORE[("NAS : data/sessions<br/>.bin, .log, .sqlite")]
    A4 -->|"PUT /api/session-file"| STORE
    B3 -->|"décodé par ingest"| STORE
    C4 -->|"PUT /api/session-file"| STORE
    STORE --> VIEW["Tableau de bord"]
```

| | A. Laptop | B. Carte, Wi-Fi | C. Carte, USB |
|---|---|---|---|
| Trames gardées | toutes (~205 Mo/h) | diagnostic + diffusées filtrées (~2 Mo/h) | comme B |
| Interroge le calculateur | oui | non par défaut (`POLL=1` pour oui) | comme B |
| Décodage | en direct, sur le laptop | sur le NAS, à la réception | sur le laptop, à l'import |
| Effacement de la carte | sans objet | NAS a renvoyé l'empreinte | NAS confirme l'empreinte, la carte la recalcule |

## 3. Déploiement sur le NAS

Application TrueNAS `dcipher`, deux conteneurs en réseau hôte. Le code est lu dans le dataset : le mettre à jour ne demande pas de reconstruire l'image.

```mermaid
flowchart TB
    subgraph IMAGE["Image dcipher:2026-11-08.1"]
        BASE["Python 3.12, ffmpeg, pilotes VAAPI, cairo"]
    end

    subgraph DASH["Conteneur dash : utilisateur 568, racine en lecture seule"]
        D1["python -m dcipher.cli dash<br/>0.0.0.0:30130"]
        D2["Rendu vidéo<br/>processus à part, nice 10"]
        D3["ffmpeg h264_vaapi"]
        D1 --> D2 --> D3
    end

    subgraph INGEST["Conteneur ingest : utilisateur 568, racine en lecture seule"]
        I1["python -m dcipher.cli ingest<br/>0.0.0.0:30131, jeton obligatoire"]
    end

    subgraph DATASET["Dataset apps/dCipher sur SSD"]
        SRC[("src/<br/>copie du dépôt")]
        SESSIONS[("data/sessions/")]
        STATUS[("data/status/")]
        OTHER[("data/rejected/, data/index/")]
        TOKEN[("config/ingest-token")]
        CACHE[("cache/video/<br/>8 Go, 30 jours")]
    end

    GPU["/dev/dri/renderD128<br/>iGPU"]
    HETZNER[("Hetzner<br/>tâche cloudsync 3, 00:00<br/>chiffrée, data/ seulement")]

    IMAGE -.-> DASH
    IMAGE -.-> INGEST
    SRC -->|"lecture seule"| D1
    SRC -->|"lecture seule"| I1
    SESSIONS -->|"lecture seule"| D1
    STATUS -->|"lecture seule"| D1
    D2 <-->|"lecture, écriture"| CACHE
    D3 --> GPU
    I1 -->|"écriture"| SESSIONS
    I1 -->|"écriture"| STATUS
    I1 -->|"écriture"| OTHER
    TOKEN -->|"lecture seule"| I1
    SESSIONS --> HETZNER
    STATUS --> HETZNER
    OTHER --> HETZNER
```

Seul `ingest` écrit dans `data/`. Procédure : [`deploy/nas/README.md`](../deploy/nas/README.md).

## 4. Réseau et accès

```mermaid
flowchart LR
    subgraph CLIENTS["Clients"]
        BOARD["Carte ESP32<br/>Wi-Fi maison"]
        LAPTOP["Laptop<br/>dcipher sync"]
        USER["Navigateur"]
    end

    subgraph ACCESS["Accès au NAS"]
        LAN["LAN<br/>192.168.1.161"]
        TS["Tailscale<br/>100.99.89.56, filtré par ACL"]
    end

    subgraph SERVICES["Services"]
        direction TB
        CHECKH{"Hôte dans<br/>--allowed-host ?"}
        CHECKT{"Jeton Bearer<br/>valable ?"}
        DASH["dash :30130<br/>sans authentification"]
        INGEST["ingest :30131"]
        R403["403"]
        R401["401"]
        CHECKH -->|oui| DASH
        CHECKH -->|non| R403
        CHECKT -->|oui| INGEST
        CHECKT -->|non| R401
    end

    BOARD --> LAN
    LAPTOP --> TS
    USER --> LAN
    USER --> TS
    LAN --> CHECKH
    TS --> CHECKH
    LAN --> CHECKT
    TS --> CHECKT
```

`GET /api/health` est la seule route d'`ingest` sans jeton : la carte y lit l'heure. Le tableau de bord n'a pas d'authentification : seuls le réseau local et les ACL Tailscale limitent l'accès, et le filtre de nom bloque le rebinding DNS.

## 5. Modules Python

Une flèche signifie « importe ». Toute autre dépendance fait échouer `tests/test_architecture.py`.

```mermaid
flowchart TB
    CLI["cli.py<br/>assemble tout"]
    LOGGER["<b>logger</b> : seul à atteindre le bus<br/>commands, poller, recorder,<br/>transport, dids, sim"]
    SERVER["<b>server</b> : NAS<br/>commands, ingest,<br/>videojobs, videorender"]
    SYNC["<b>sync</b> : laptop<br/>commands, sync, board"]
    VIEWER["<b>viewer</b> : laptop et NAS<br/>webserver, sessions, analysis, measures,<br/>boardstatus, videoapi, web/"]
    CORE["<b>core</b> : socle sans bus<br/>whitelist, definitions, formula, decoder, identification,<br/>isotp_passive, frames, storage, tripfile, tripstore, cli_support"]
    DEFS[("definitions.yaml")]
    FW["firmware/<br/>tables générées"]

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
    DEFS -->|"gen_tables.py"| FW
```

| Bibliothèque externe | Réservée à |
|---|---|
| `python-can` | `logger` |
| `cairocffi` | `server` |
| `pyserial` | `sync` |
| socket `AF_CAN` | `logger` |

Dans `core`, l'ordre d'empilement :

```mermaid
flowchart LR
    W["whitelist"] --> D["definitions"]
    F["formula"] --> D
    I["identification"] --> DE["decoder"]
    D --> DE
    F --> DE
    DE --> ST["storage"]
    D --> ST
    IS["isotp_passive"] --> FR["frames"]
    DE --> FR
    ST --> FR
    D --> FR
    TF["tripfile"] --> TS["tripstore"]
    FR --> TS
    ST --> TS
    DE --> TS
```

## 6. La commande `dcipher`

Chaque module déclare ses sous-commandes. Sans `python-can`, comme sur l'image du NAS une fois reconstruite, celles du bus disparaissent et le reste fonctionne.

```mermaid
flowchart LR
    ROOT["dcipher<br/>cli.py"]
    ROOT --> DASH["dash"]
    ROOT --> RED["redecode"]
    ROOT --> LC["logger/commands"]
    ROOT --> SC["server/commands"]
    ROOT --> YC["sync/commands"]
    LC --> R["record"]
    LC --> ID["identify"]
    LC --> SIM["sim"]
    LC --> DI["dids"]
    LC --> DC["dids-compare"]
    SC --> IN["ingest"]
    YC --> SY["sync, push, pull"]
    YC --> BO["board status, list, pull, sync"]
```

## 7. Enregistrement sur le laptop

`banc/enregistrer.sh` (alias `dcipher` sans argument) enchaîne le montage du pont, le tableau de bord, l'enregistrement et la synchro.

```mermaid
sequenceDiagram
    actor U as Conducteur
    participant S as enregistrer.sh
    participant P as pont.sh
    participant D as dcipher dash
    participant R as dcipher record
    participant N as NAS

    U->>S: dcipher
    S->>S: cherche la carte (VID Espressif 303a)
    S->>U: moteur tournant, Entrée pour démarrer
    S->>P: sudo pont.sh up --normal
    P->>P: slcan, can-isotp, slcand, can0 up
    S->>D: lance sur 127.0.0.1:8765 si absent
    S->>U: ouvre le navigateur
    S->>R: record --iface can0 --transmit-on-real-bus --no-uds
    Note over R,D: pendant le trajet, dash lit la base en direct
    U->>S: Ctrl-C une fois garé
    R-->>S: fin, résumé
    S->>D: arrêt
    S->>P: sudo pont.sh down
    S->>N: dcipher sync
```

Dans `record`, trois fils d'exécution se partagent le travail :

```mermaid
flowchart TB
    subgraph THREADS["Processus dcipher record"]
        direction TB
        POLLER["Fil principal : Poller<br/>une requête toutes les 50 ms au plus"]
        NOTIFIER["Fil python-can Notifier<br/>reçoit chaque trame"]
        COMMIT["Fil de validation<br/>toutes les secondes"]
    end

    LIST["core.whitelist<br/>check_request"]
    ISO["Socket ISO-TP noyau"]
    RAWS["Socket CAN brute"]
    BUS(("can0"))
    LOG[(".log")]
    DB[(".sqlite en WAL")]

    POLLER --> LIST --> ISO --> BUS
    BUS --> RAWS --> NOTIFIER
    NOTIFIER -->|"chaque trame"| LOG
    NOTIFIER -->|"échantillons"| DB
    COMMIT -->|"flush"| LOG
    COMMIT -->|"commit"| DB
```

Le poller ne décode rien. Les réponses sont décodées par l'écouteur : le même chemin sert en direct, en écoute seule et au recalcul.

## 8. Du bus aux mesures

```mermaid
flowchart TB
    FRAME["Trame CAN<br/>id, données"] --> RAW["Couche brute<br/>format candump"]
    FRAME --> KIND{"id ?"}

    KIND -->|"7E8 à 7EF"| ISO["PassiveIsoTp<br/>réassemble le message"]
    KIND -->|"listée dans broadcast"| BC["decode_broadcast<br/>cadence min_period<br/>à chaque changement"]
    KIND -->|"autre"| SKIP["brute seulement"]

    ISO --> SVC{"service"}
    SVC -->|"41"| M01["Mode 01 : PID"]
    SVC -->|"62"| U22["UDS 22 : DID"]
    SVC -->|"49"| M09["Mode 09 : VIN, CALID"]
    SVC -->|"43"| M03["Mode 03 : défauts"]
    SVC -->|"7F"| NEG["Refus : événement"]

    M01 --> FORMULA["Formule de definitions.yaml<br/>évaluée sur l'AST, sans eval"]
    U22 --> FORMULA
    BC --> FORMULA
    FORMULA --> SAMPLE["Échantillon<br/>ts, signal, valeur"]
    SAMPLE --> DERIVED["Dérivés<br/>suralimentation, L/100, puissance"]
    DERIVED --> DB[("table sample")]
    SAMPLE --> DB
    M09 --> EVT[("table event, VIN")]
    M03 --> EVT
    NEG --> EVT
```

Au moment de l'affichage, une **mesure** (`viewer/measures.py`) choisit la première source présente dans le trajet :

```mermaid
flowchart LR
    M["Mesure rpm"] --> Q1{"rpm<br/>PID 0C"}
    Q1 -->|"présent"| V1["utilisé"]
    Q1 -->|"absent"| Q2{"rpm_can<br/>trame 186"}
    Q2 -->|"présent"| V2["utilisé : cas de l'écoute seule"]
    Q2 -->|"absent"| V3["tuile absente"]
```

## 9. Stockage

```mermaid
erDiagram
    SESSION {
        int id PK "toujours 1"
        text started_utc
        text ended_utc "vide tant que le trajet tourne"
        text iface
        text mode
        text vin
        text defs_version
        text defs_sha256
        text raw_file
        text tool_version
    }
    SIGNAL {
        text name PK
        text label
        text unit
        text source
    }
    SAMPLE {
        real ts
        text signal "nom du signal"
        real value
    }
    EVENT {
        real ts
        text kind
        text detail
    }
    SIGNAL ||--o{ SAMPLE : "mesuré par"
```

Une base par session, écrite en WAL. L'index `sample_signal_ts (signal, ts)` sert à la lecture par signal.

```
~/.local/share/voiture-ecu/sessions/     laptop
/mnt/apps/dCipher/data/sessions/         NAS
├── 20261108T132228Z.log                 brut, format candump, rejouable par canplayer
├── 20261108T132228Z.sqlite              couche décodée à l'enregistrement
├── 20261108T132228Z.redecode.sqlite     recalcul avec des définitions plus récentes, préféré à l'affichage
├── 20261108T132228Z.bin                 trajet reçu de la carte, tel quel
└── 20261107T160217Z.dids.json           inventaire des identifiants

/mnt/apps/dCipher/
├── src/                 le code exécuté
├── config/ingest-token  partagé avec la carte, 32 caractères au moins
├── cache/video/         régénérable, hors sauvegarde
└── data/                seul ce qui est irremplaçable : sauvegardé
    ├── sessions/
    ├── rejected/        fichiers reçus illisibles, gardés
    ├── index/           une empreinte SHA-256 par fichier reçu
    └── status/          device.json, clock.json
```

## 10. Serveur du tableau de bord

Parcours d'une requête dans `viewer/webserver.py` :

```mermaid
flowchart TB
    REQ["Requête GET"] --> HOST{"Hôte autorisé ?"}
    HOST -->|non| F403["403"]
    HOST -->|oui| ROUTE{"Route"}

    ROUTE -->|"fichier de l'interface"| STAT["stat du fichier<br/>clé : nom, date, taille"]
    ROUTE -->|"/api/session/id/live"| SSE["Flux SSE<br/>relit la base toutes les 0,5 s"]
    ROUTE -->|"/api/video/clé/file"| RANGE["Fichier MP4<br/>plages Range"]
    ROUTE -->|"/api/sessions, /api/board"| DYN["JSON recalculé<br/>gzip niveau 1"]
    ROUTE -->|"data, stats, events, compare, overall"| LIVE{"Trajet<br/>en direct ?"}

    LIVE -->|oui| DYN
    LIVE -->|non| KEY["Clé : action, fichier, version, portion"]
    KEY --> CACHE{"Dans ResponseCache ?<br/>128 Mo au plus"}
    STAT --> CACHE
    CACHE -->|oui| PAYLOAD["Payload<br/>corps, gzip, empreinte"]
    CACHE -->|non| COMPUTE["Calcule, compresse en gzip 6,<br/>range dans le cache"]
    COMPUTE --> PAYLOAD
    DYN --> PAYLOAD

    PAYLOAD --> MATCH{"If-None-Match<br/>identique ?"}
    MATCH -->|oui| R304["304 sans corps"]
    MATCH -->|non| R200["200, gzip si accepté"]
```

La version d'un trajet (`stamp` : date et taille du fichier) entre dans la clé. Un `redecode --overwrite` n'est donc jamais servi depuis l'ancienne réponse. Les 4 derniers trajets gardent aussi leurs mesures en mémoire pour les statistiques d'une portion.

Composition des fichiers :

```mermaid
flowchart LR
    WS["webserver.py"] --> SE["sessions.py<br/>SessionStore"]
    WS --> BS["boardstatus.py"]
    WS --> VA["videoapi.py<br/>interface VideoBackend"]
    WS --> AN["analysis.py"]
    SE --> AN
    SE --> ME["measures.py"]
    AN --> ME
    SE --> SQ[("SQLite<br/>ouvert en mode=ro")]
    VJ["server/videojobs.py"] -.->|"implémente"| VA
```

## 11. Interface web

Scripts classiques, sans étape de construction, chargés dans cet ordre et partageant un même état `S` :

```mermaid
flowchart LR
    U["uPlot"] --> B["base.js<br/>état, formats, mesures"]
    B --> C["charts.js, cockpit.js,<br/>stats.js, compare.js,<br/>diagnostics.js"]
    C --> V["view.js, trips.js<br/>rendu, direct, trajets"]
    V --> A["app.js<br/>démarrage"]
    A --> X["video.js, board.js"]
```

Boucle d'animation, à chaque image de l'écran :

```mermaid
flowchart TB
    TICK["tick, à chaque image"] --> ADV{"Lecture<br/>ou direct ?"}
    ADV -->|"lecture"| T1["Avance S.t selon la vitesse"]
    ADV -->|"direct suivi"| T2["S.t = fin des données"]
    ADV -->|"pause, rien de neuf"| WAIT["Rien à faire"]
    T1 --> FRAME["paintFrame"]
    T2 --> FRAME

    FRAME --> TILE{"200 ms<br/>écoulées ?"}
    TILE -->|oui| PT["Tuiles, barre de transport"]
    TILE -->|non| CH
    PT --> CH{"Dashboard : courbes<br/>décalées d'un pixel<br/>et intervalle écoulé ?"}
    CH -->|oui| RC["refreshCharts"]
    CH -->|non| PO["placeOverlays seul"]
    RC --> PO
    PO --> HEAD["Barre de lecture<br/>par transform, sans mise en page"]

    RC -.->|"durée de l'image suivante × 6<br/>entre 33 et 250 ms"| CH
```

Toutes les 3 s, la liste des trajets est relue si l'onglet est visible. Après l'ouverture d'un trajet terminé, le précédent et le suivant sont préchargés au repos.

## 12. Export vidéo

```mermaid
sequenceDiagram
    participant B as Navigateur
    participant W as webserver
    participant J as VideoService
    participant R as videorender
    participant F as ffmpeg h264_vaapi

    B->>W: POST /api/video
    W->>J: request : validation
    J->>J: clé = trajet, définitions, options, RENDER_VERSION
    alt Déjà dans le cache
        J-->>B: state ready, cached
    else À produire
        J-->>B: state queued, clé
        J->>R: processus à part, nice 10
        R->>R: charge le trajet, prépare le plan
        loop Chaque image
            R->>R: dessine avec cairo
            R->>F: image brute BGRX
            R-->>J: numéro d'image, toutes les 4 images
            B->>W: GET /api/video/clé, toutes les 0,7 s
            W-->>B: rendering, progress
        end
        F-->>J: .part terminé, renommé .mp4
        B->>W: GET /api/video/clé
        W-->>B: ready, taille
    end
    B->>W: GET /api/video/clé/file
    W-->>B: MP4, plages Range
```

```mermaid
stateDiagram-v2
    [*] --> queued: POST valide
    [*] --> ready: déjà en cache
    queued --> rendering: processus lancé
    queued --> cancelled: DELETE
    queued --> failed: lancement impossible
    rendering --> ready: code 0 et fichier présent
    rendering --> failed: ffmpeg ou rendu en erreur
    rendering --> cancelled: DELETE, groupe de processus tué
    ready --> [*]: 30 jours ou 8 Go dépassés
```

Une vidéo rendue à la fois, 8 au plus entre la file et le rendu.

## 13. Firmware

### Choix du mode au démarrage

```mermaid
flowchart TB
    BOOT["app_main"] --> NVS["Lit les réglages NVS"]
    NVS --> BENCH{"BENCH=1 ?"}
    BENCH -->|oui| AUTO
    BENCH -->|non| USB{"Trames SOF USB<br/>sous 1,5 s ?"}
    USB -->|"oui : un ordinateur"| BRIDGE["Pont slcan"]
    USB -->|"non : bornier, chargeur"| AUTO["Enregistreur autonome"]
```

### Mode pont

```mermaid
flowchart TB
    TWAI["Contrôleur TWAI<br/>GPIO15 TX, GPIO16 RX"] -->|"interruption"| Q["File de réception<br/>256 trames"]
    Q --> BT["bus_task<br/>cœur 1, priorité 6"]
    BT -->|"texte slcan, par blocs"| USB["USB-Serial-JTAG"]
    USB -->|"lecture directe de la FIFO"| HT["host_task<br/>cœur 0, priorité 5"]
    HT --> PARSE["slcan_handle_line"]
    PARSE --> GUARD{"slcan_tx_allowed"}
    GUARD -->|"accepté"| POOL["Pool d'émission<br/>8 trames, 16 essais au plus"]
    GUARD -->|"refusé"| BELL["BELL, rien sur le bus"]
    POOL --> TWAI
    PARSE -->|"lignes X, canal fermé"| SVC["tripusb : service USB"]
    SVC --> RING[("Journal flash")]
```

### Mode autonome

```mermaid
flowchart TB
    subgraph LOGGER["logger_task : cœur 1, priorité 6"]
        Q["File TWAI"] --> TRIP["tc_trip_frame<br/>début, fin de trajet"]
        TRIP --> FILTER["tc_filter_keep<br/>diagnostic, diffusées listées"]
        FILTER --> ENC["Encodage du trajet"]
        POLL["tc_poll_next<br/>si POLL=1, 50 ms au moins"]
        HK["housekeeping<br/>débordements, fin de trajet"]
    end

    subgraph NET["net_task : cœur 0, priorité 4"]
        SCAN["Recherche Wi-Fi<br/>toutes les 30 s"] --> PICK["Réseau connu le plus fort"]
        PICK --> SESSION["Heure, trajets, état"]
    end

    LED["led_task<br/>priorité 2"]
    LOCK{{"Verrou du journal<br/>un secteur à la fois"}}
    RING[("Partition trips<br/>14,6 Mo, secteurs de 4 Ko")]
    NAS["NAS : ingest"]
    TWAIT["TWAI"]

    TWAIT --> Q
    POLL -->|"slcan_tx_allowed"| TWAIT
    ENC --> LOCK --> RING
    SESSION --> LOCK
    SESSION <-->|"HTTP"| NAS
    SESSION --> LED
```

### Vie d'un trajet sur la carte

```mermaid
stateDiagram-v2
    [*] --> Attente
    Attente --> EnTrajet: régime 186 au moins 300 tr/min
    EnTrajet --> Fermeture: moteur coupé 2 min
    EnTrajet --> Fermeture: moteur coupé 5 s, Wi-Fi connu vu sous 45 s
    EnTrajet --> Fermeture: bus muet 10 s
    Fermeture --> Attente
    Fermeture --> EnAttenteEnvoi: secteurs écrits

    state EnAttenteEnvoi {
        [*] --> Journal
        Journal --> Envoi: Wi-Fi connu visible
        Envoi --> Journal: échec, nouvel essai
    }

    EnAttenteEnvoi --> Envoye: empreinte confirmée
    EnAttenteEnvoi --> Ecrase: journal plein, plus ancien non envoyé
    Envoye --> [*]: secteurs réutilisés
    Ecrase --> [*]: compté dans l'état
```

Motifs de la LED verte (GPIO17) en mode autonome :

```mermaid
stateDiagram-v2
    [*] --> Eteinte
    Eteinte --> Lente: trajets en attente, recherche
    Lente --> Rapide: envoi
    Rapide --> Fixe5s: fini
    Rapide --> Impulsions3: échec
    Fixe5s --> Eteinte: plus rien en attente
    Fixe5s --> Lente: trajets encore en attente
    Impulsions3 --> Lente
```

### État de la carte sur le tableau de bord

`viewer/boardstatus.py` décide à partir du dernier `POST /api/device`, par priorité :

```mermaid
flowchart TB
    S["device.json"] --> NEVER{"Reçu au moins une fois ?"}
    NEVER -->|non| N["never : aucun contact"]
    NEVER -->|oui| UP{"state uploading<br/>depuis moins de 2 min ?"}
    UP -->|oui| U["uploading : blanc pulsé"]
    UP -->|non| AL{"Erreurs flash, trajets écrasés,<br/>bus-off, trames perdues ?"}
    AL -->|oui| A["alert : ambre"]
    AL -->|non| PE{"Trajets en attente ?"}
    PE -->|oui| W["waiting"]
    PE -->|non| O["ok : tout envoyé"]
```

## 14. Lecture seule : les barrières

La règle du projet est tenue par plusieurs couches indépendantes, de la commande jusqu'au matériel.

```mermaid
flowchart TB
    REQ["Requête demandée"] --> B0{"Module logger ?<br/>tests/test_architecture.py"}
    B0 -->|non| X0["Aucun chemin vers le bus"]
    B0 -->|oui| B1{"Interface réelle ?<br/>--transmit-on-real-bus requis"}
    B1 -->|"refus"| X1["Arrêt avant toute émission"]
    B1 -->|"vcan ou option donnée"| B2{"core.whitelist<br/>services 01, 03, 09, 19, 22"}
    B2 -->|"refus"| X2["ForbiddenRequest, rien n'est émis"]
    B2 -->|"accepté"| B3["IsoTpClient.request<br/>seul chemin d'émission"]
    B3 --> B4{"slcan_tx_allowed<br/>même liste dans le firmware"}
    B4 -->|"refus"| X4["BELL, rien sur le bus"]
    B4 -->|"accepté"| B5{"Canal ouvert en émission ?<br/>Écoute seule : aucune broche TX"}
    B5 -->|"écoute seule"| X5["Émission matériellement impossible"]
    B5 -->|"oui"| BUS(("Bus CAN"))
```

Le WiCAN d'origine ne filtre rien : avec lui, `core.whitelist` reste la seule barrière côté émission.
