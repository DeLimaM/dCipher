# Protocoles

Ce qui circule à chaque niveau, de la paire torsadée de la voiture à l'API du tableau de bord. L'assemblage de la stack est dans [`architecture.md`](architecture.md).

Les octets sont en hexadécimal. Les valeurs des exemples sont illustratives, sauf mention contraire.

**Sommaire** : [1. Empilement](#1-empilement) · [2. CAN](#2-can) · [3. ISO-TP](#3-iso-tp) · [4. OBD-II](#4-obd-ii) · [5. UDS](#5-uds) · [6. Trames diffusées](#6-trames-diffusées) · [7. Écoute passive](#7-écoute-passive) · [8. slcan](#8-slcan) · [9. Format candump](#9-format-candump) · [10. Trajet binaire](#10-format-binaire-dun-trajet) · [11. Archive](#11-archive-du-bus-entier) · [12. Service USB](#12-service-usb) · [13. Réception](#13-réception-http) · [14. Datation](#14-datation-dun-trajet) · [15. Synchro](#15-synchro-laptop--nas) · [16. API](#16-api-du-tableau-de-bord)

## 1. Empilement

```mermaid
flowchart TB
    subgraph APP["Application"]
        A1["Signaux : formules de definitions.yaml"]
    end
    subgraph DIAG["Diagnostic"]
        D1["OBD-II SAE J1979<br/>modes 01, 03, 09"]
        D2["UDS ISO 14229<br/>services 19, 22"]
    end
    subgraph TRANSP["Transport"]
        T1["ISO-TP ISO 15765-2<br/>segmentation"]
    end
    subgraph LINK["Liaison"]
        L1["CAN 2.0 ISO 11898<br/>11 bits, 500 kbit/s"]
    end
    subgraph PHY["Physique"]
        P1["Paire CAN-H, CAN-L<br/>broches OBD 6 et 14"]
    end
    A1 --> D1
    A1 --> D2
    D1 --> T1
    D2 --> T1
    T1 --> L1
    L1 --> P1
    A2["Trames diffusées<br/>sans diagnostic ni ISO-TP"] --> L1
```

Le chemin complet d'une requête émise depuis le laptop traverse le noyau et le pont :

```mermaid
flowchart LR
    A["IsoTpClient.request<br/>02 01 0C"] -->|"socket CAN_ISOTP"| B["Noyau : can-isotp<br/>bourrage 55"]
    B -->|"trame CAN"| C["SocketCAN can0"]
    C -->|"discipline slcan"| D["slcand<br/>/dev/ttyACM0"]
    D -->|"t7E0802010C5555555555"| E["USB-Serial-JTAG"]
    E --> F["slcan_tx_allowed"]
    F --> G["TWAI ESP32-S3"]
    G --> H["TJA1051<br/>isolé"]
    H --> I(("Bus CAN"))
```

## 2. CAN

Trame standard, 11 bits d'identifiant, 8 octets de données au plus. Plus l'identifiant est bas, plus la trame est prioritaire : les requêtes de diagnostic (0x7E0) sont parmi les dernières servies, d'où les reprises d'émission du firmware.

```
SOF | Identifiant | RTR | IDE r0 | DLC  | Données    | CRC | ACK | EOF
 1  |  11 bits    |  1  |   2    | 4    | 0 à 8 oct. | 16  |  2  |  7
```

| Identifiant | Émetteur | Rôle |
|---|---|---|
| 7DF | testeur | requête OBD à tous les calculateurs |
| 7E0 à 7E7 | testeur | requête à un calculateur. 7E0 : moteur |
| 7E8 à 7EF | calculateur | réponse. 7E8 : moteur |
| 186, 354, 350, 66A… | calculateurs | trames diffusées, voir [section 6](#6-trames-diffusées) |

## 3. ISO-TP

Un message de diagnostic peut dépasser 7 octets : ISO-TP le découpe. Le premier quartet de chaque trame donne son type.

```
Trame unique   | 0L | D1 D2 D3 D4 D5 D6 D7 |           L = longueur (1 à 7)
Première trame | 1L LL | D1 D2 D3 D4 D5 D6 |           LLL = longueur totale (12 bits)
Consécutive    | 2N | D D D D D D D |                   N = numéro de séquence (1, 2… F, 0…)
Contrôle       | 30 | BS | ST |                         BS = taille de bloc, ST = délai entre trames
```

Exemple : réponse de 20 octets au VIN (mode 09, InfoType 02, numéro masqué).

```mermaid
sequenceDiagram
    participant T as Testeur 7E0
    participant E as Calculateur 7E8
    T->>E: 02 09 02 55 55 55 55 55 (trame unique)
    E->>T: 10 14 49 02 01 V V V (première trame, 20 octets)
    T->>E: 30 00 00 55 55 55 55 55 (contrôle de flux)
    Note over T,E: BS 0 : tout envoyer sans attendre un autre contrôle
    E->>T: 21 V V V V V V V (consécutive 1)
    E->>T: 22 V V V V V V V (consécutive 2)
```

Le segmenteur est le module noyau `can-isotp`. Le contrôle de flux est donc émis par le noyau, et c'est le seul type de trame non unique que la garde du firmware laisse passer. Les premières trames et trames consécutives ne sont jamais émises : aucune requête n'en a besoin.

Les requêtes tiennent dans une trame unique, bourrée à 8 octets avec `55` (`definitions.yaml`, `padding`).

## 4. OBD-II

| Mode | Requête | Réponse positive | Usage |
|---|---|---|---|
| 01 | `01 PID` (1 à 6 PID) | `41 PID données` | valeurs courantes |
| 03 | `03` | `43 …` | défauts mémorisés |
| 09 | `09 InfoType` | `49 InfoType …` | 02 VIN, 04 CALID, 0A nom du calculateur |

La réponse positive vaut le service + 0x40.

```mermaid
sequenceDiagram
    participant P as Poller
    participant E as Calculateur

    Note over P,E: Identification, une fois
    P->>E: 09 02 (VIN)
    E-->>P: 49 02 01 VIN
    P->>E: 09 04 (CALID)
    E-->>P: 49 04 …
    P->>E: 09 0A (nom)
    E-->>P: 49 0A …
    loop Masques chaînés 00, 20, 40…
        P->>E: 01 base
        E-->>P: 41 base masque sur 4 octets
    end

    Note over P,E: Boucle, 50 ms au moins entre deux requêtes
    loop Pour le signal dont l'échéance est la plus proche
        P->>E: 01 0C (régime)
        alt Réponse sous 200 ms
            E-->>P: 41 0C 1A F8
            Note over P: answers + 1
        else Silence
            Note over P: événement miss
        end
    end
```

Lecture d'une réponse, signal `rpm`, formule `(A*256+B)/4` :

```
Sur le bus  : 7E8  04 41 0C 1A F8 AA AA AA
ISO-TP      :      04 → trame unique de 4 octets
OBD         :         41 0C → réponse au PID 0C
Données     :               A=1A  B=F8
Valeur      :      (26 × 256 + 248) / 4 = 1726 tr/min
```

Masque des PID pris en charge : 4 octets, un bit par PID à partir de `base + 1`, bit fort en premier. Le dernier bit annonce le masque suivant. Réponse lue sur la voiture : `06 41 00 88 3B A0 17 AA`.

## 5. UDS

| Service | Requête | Réponse positive |
|---|---|---|
| `22` ReadDataByIdentifier | `22 DID_h DID_l` | `62 DID_h DID_l données` |
| `19` ReadDTCInformation | `19 sous-fonction …` | `59 …` |
| Refus | | `7F service NRC` |

```mermaid
sequenceDiagram
    participant C as IsoTpClient
    participant E as Calculateur

    C->>E: 22 28 06 (quantité injectée)
    alt Réponse directe
        E-->>C: 62 28 06 A B
    else Occupé
        E-->>C: 7F 22 78 (réponse en attente)
        Note over C: délai porté à 5 s (P2*)
        E-->>C: 62 28 06 A B
    else Refus
        E-->>C: 7F 22 31 (hors plage)
        Note over C: événement refused, signal retiré après 3 refus
    else Service absent
        E-->>C: 7F 22 11
        Note over C: inventaire arrêté
    end
```

| NRC | Sens | Réaction |
|---|---|---|
| 11 | service non pris en charge | arrêt du balayage UDS. Firmware : plus d'interrogation jusqu'au prochain trajet |
| 31 | identifiant hors plage | signal abandonné au 3ᵉ refus |
| 78 | réponse en attente | on patiente jusqu'à 5 s |

La liste blanche décide avant que la moindre trame parte :

```mermaid
flowchart TB
    R["Requête"] --> E{"Vide ou plus<br/>de 7 octets ?"}
    E -->|oui| NO["ForbiddenRequest"]
    E -->|non| S{"Service dans<br/>01, 03, 09, 19, 22 ?"}
    S -->|non| NO
    S -->|"01"| A{"1 à 6 PID ?"}
    S -->|"03"| B{"Sans paramètre ?"}
    S -->|"09"| C{"Un seul InfoType ?"}
    S -->|"22"| D{"Identifiants<br/>sur 2 octets ?"}
    S -->|"19"| F{"Sous-fonction<br/>présente ?"}
    A -->|oui| OK["Émise"]
    B -->|oui| OK
    C -->|oui| OK
    D -->|oui| OK
    F -->|oui| OK
    A -->|non| NO
    B -->|non| NO
    C -->|non| NO
    D -->|non| NO
    F -->|non| NO
```

Refusés explicitement, entre autres : `04` effacement des défauts OBD, `10`, `11`, `14`, `27`, `2E`, `2F`, `31`, `34`, `3E`.

## 6. Trames diffusées

Sans requête : les calculateurs les émettent en continu, donc elles restent lisibles en écoute seule.

| Id | Signal | Formule | Cadence gardée |
|---|---|---|---|
| 186 | `rpm_can` | `(A*256+B)/8` | `min_period` |
| 186 | `torque_can` | `(C*16+(D>>4)-800)*0.5` | `min_period` |
| 186 | `pedal_pct` | `F*0.4` | 0,1 s |
| 354 | `speed_can` | `(A*256+B)*0.01` | `min_period` |
| 5DA | `coolant_can` | `A-40` | changement |
| 3B7 | `ambient_can` | `A-40` | changement |
| 5DE | `eco_mode` | `H & 3` (1 éco, 2 normal) | changement |
| 66A | `fuel_counter` | `D`, modulo 256 | changement |
| 646 | `trip_l100`, `trip_km`, `trip_fuel_l` | voir `definitions.yaml` | changement |
| 5D7 | `odometer` | 28 bits, 0,01 km | changement |
| 350 | `vehicle_minutes` | `(B<<16)\|(C<<8)\|D` | 30 s sur la carte |

Source de vérité : section `broadcast` de `definitions.yaml`. La carte garde tout le bus ; le NAS décode ces trames,
un échantillon au plus par `min_period`.

## 7. Écoute passive

L'enregistreur ne se sert pas des réponses reçues par le poller : il écoute le bus et réassemble lui-même ISO-TP avec `PassiveIsoTp`. C'est ce qui permet d'interpréter une capture sans avoir émis, et de recalculer plus tard.

```mermaid
stateDiagram-v2
    [*] --> Libre
    Libre --> Libre: 0L trame unique, message complet
    Libre --> EnCours: 1L première trame, mémorise la longueur
    EnCours --> EnCours: 2N, numéro attendu
    EnCours --> Libre: longueur atteinte, message complet
    EnCours --> Libre: 2N, mauvais numéro, compté en erreur
    EnCours --> EnCours: 1L, nouveau message, remplace
    Libre --> Libre: 3x contrôle de flux, ignoré
```

## 8. slcan

Protocole texte Lawicel, chaque commande finit par `\r`, sur l'USB de la carte ou le TCP du WiCAN. Principales commandes :

| Commande | Effet | Réponse |
|---|---|---|
| `S6` | 500 kbit/s, **seule vitesse acceptée** | `\r` |
| `O` | ouvre en émission et réception | `\r` |
| `L` | ouvre en écoute seule | `\r` |
| `Y` | auto-test, banc seulement (non standard) | `\r` |
| `C` | ferme, idempotent | `\r` |
| `tIIILDD…` | émet une trame 11 bits | `z\r`, ou BELL si refusée |
| `TIIIIIIIILDD…` | émet une trame 29 bits : toujours refusée par la garde | BELL |
| `V` | version | `V0100\r` |
| `N` | numéro de série | `NVECU\r` |
| `F` | indicateurs d'état | `Fxx\r` |
| `Z0`, `Z1` | horodatage | `\r` |
| `X…` | service, canal fermé seulement ([section 12](#12-service-usb)) | |

Trame reçue, sans horodatage : `t7E8804410C1AF8AAAAAA\r` signifie id `7E8`, longueur `8`, puis 8 octets.

```mermaid
sequenceDiagram
    participant L as pont.sh + slcand
    participant F as Firmware
    participant B as Bus CAN

    L->>F: S6
    F-->>L: accepté
    alt Écoute seule, par défaut
        L->>F: L
        F->>B: TWAI ouvert sans broche TX
    else --normal
        L->>F: O
        F->>B: TWAI ouvert en émission
    end
    B->>F: trames
    F-->>L: t186…, t7E8…, par blocs
    L->>F: t7E0802010C5555555555
    alt Accepté par slcan_tx_allowed
        F->>B: trame, 16 tentatives au plus
        F-->>L: z
    else Refusé
        F-->>L: BELL
    end
    L->>F: C
    F-->>L: fermé, GPIO15 au niveau récessif
```

Garde d'émission du firmware (`slcan_tx_allowed`) :

```mermaid
flowchart TB
    F["Trame à émettre"] --> A{"29 bits, RTR<br/>ou DLC 0 ?"}
    A -->|oui| NO["BELL"]
    A -->|non| B{"Id 7DF<br/>ou 7E0 à 7E7 ?"}
    B -->|non| NO
    B -->|oui| C{"Quartet PCI"}
    C -->|"3 : contrôle de flux"| OK["Émise"]
    C -->|"1, 2 ou autre"| NO
    C -->|"0 : trame unique"| D{"Longueur 1 à 7,<br/>tient dans le DLC ?"}
    D -->|non| NO
    D -->|oui| E{"Service dans<br/>01, 03, 09, 19, 22 ?"}
    E -->|non| NO
    E -->|oui| OK
```

## 9. Format candump

Fichier `.log` : une trame par ligne, relu par `canplayer`.

```
(1762608148.123456) can0 7E8#04410C1AF8AAAAAA
 └ époque, s          │   │   └ données
                      │   └ identifiant : 3 chiffres, 8 en 29 bits
                      └ interface
```

## 10. Format binaire d'un trajet

Format d'une capture de la carte : écrit par `firmware/components/tripcore`, lu par `core/tripfile.py`. **Les deux
doivent changer ensemble.** Petit-boutiste.

En-tête, 40 octets :

```
Décalage  Taille  Champ
 0         4      signature « ETRP »
 4         1      version, actuellement 1
 5         1      mode : 0 écoute, 1 interrogation
 6         2      réservé
 8         4      boot_id
12         4      numéro de la capture depuis le démarrage
16         8      uptime au début, en ms
24        16      version du firmware, ASCII complété par des 0
```

Puis des enregistrements. Le délai est celui écoulé depuis l'enregistrement précédent :

```
Trame       | délai varint | mot u16 : dlc << 11 | id (bit 15 = 0) | données, dlc octets
Événement   | délai varint | mot u16 : 0x8000 | type               | longueur u8 | contenu
```

Le varint fait 7 bits par octet, bit fort à 1 s'il reste des octets.

| Type | Événement | Contenu |
|---|---|---|
| 1 | `rx_overrun` | trames perdues |
| 2 | `bus_off` | |
| 3 | `signal_dropped` | service, identifiant |
| 4 | `ring_overwrite` | secteurs écrasés (lu, plus écrit par la carte) |
| 5 | `time_anchor` | u64, ms depuis 1970 |
| 6 | `archive_gap` | u32, enregistrements perdus faute de tampon, en tête d'un morceau de capture |

Une coupure de courant peut couper le dernier enregistrement. Ce qui précède reste lisible et la capture est marquée
tronquée.

## 11. Archive du bus entier

Code : `firmware/components/tripcore/tcarchive.c` (carte), `core/archive.py` (NAS). Anneau de secteurs de 4 096 octets
écrits à la suite, sans système de fichiers : microSD du WiCAN à partir du bloc 2048, sinon partition `trips` de la
mémoire interne (14,6 Mo) à partir de son troisième secteur. Chaque capture y est rangée au format de la section 10,
coupée en secteurs.

En-tête de secteur, 32 octets :

```
Décalage  Taille  Champ
 0         4      signature « DCAR »
 4         4      identifiant de l'archive, tiré au formatage
 8         4      numéro du secteur, croissant pour toujours
12         4      numéro de la capture
16         2      longueur utile, 4 064 au plus
18         1      drapeaux, bit 0 : premier secteur d'une capture ou d'un morceau de capture
19         1      0
20         4      CRC32 des 20 premiers octets puis des données
24         8      FF
32      4064      données, complétées par des 0
```

Point de reprise, deux copies alternées (blocs 0 et 1 de la microSD, deux premiers secteurs de la partition interne),
la plus récente valide l'emporte : signature « DCSB », version 1, identifiant, nombre de secteurs, génération, tête,
prochain numéro, premier numéro non confirmé par le NAS, secteurs écrasés, CRC32. Au montage, seuls les secteurs écrits
après le dernier point de reprise sont relus.

```mermaid
stateDiagram-v2
    [*] --> Ecrit: secteur plein, ou capture fermée
    Ecrit --> Envoye: NAS confirme (PUT /api/archive, next au-delà)
    Ecrit --> Ecrase: anneau plein, plus ancien non envoyé, compté
    Envoye --> Ecrit: tête revenue ici
    Ecrase --> Ecrit
```

## 12. Service USB

Mode pont, canal CAN **fermé** : sinon BELL. Ces commandes n'ont aucun chemin vers le bus, et aucune capture ne passe
par l'USB.

| Commande | Réponse |
|---|---|
| `XI` | `XI firmware liste stockage en_attente secteurs écrasés erreurs` ; stockage `sd`, `flash` ou `none` (rien n'est gardé) ; `liste` : version de la liste d'interrogation |
| `XD` | microSD du WiCAN (`firmware/microsd.md`) : `XD ready détection Mo carte secteurs prochain premier_non_envoyé écrasés relus neuve`, ou `XD absent détection`, `XD failed détection`, `XD none` (pas de lecteur) |
| `XT erase` | contrôle de capacité de la microSD, **efface l'archive** : `XT ok positions 0 Mo`, `XT bad positions faux Mo` (-1 : écriture refusée) |
| `XV`, `XS`, `XO` | veille du WiCAN (`firmware/veille.md`) |
| autre | `XE unknown` ; erreur : `XE raison` |

Côté laptop : `dcipher board status`, `sd`, `sd-check --erase` (`sync/board.py`).

## 13. Réception HTTP

Service `ingest`, port 30131. HTTP simple, jeton `Authorization: Bearer …`.

| Méthode, route | Jeton | Corps ou paramètres | Réponse |
|---|---|---|---|
| `GET /api/health` | non | | `ok`, `now_ms`, `clock_offset_s` |
| `PUT /api/trip` | oui | `sha256`, `boot`, `uptime_ms`, capture filtrée, 32 Mio au plus (la carte ne s'en sert pas) | `sha256`, `session`, `decoded`, `duplicate`, `approximate_time` |
| `PUT /api/archive` | oui | archive du bus entier : `card`, `first`, `count`, `sha256`, `boot` et `uptime_ms` (facultatifs, pour dater), `count` secteurs bruts de 4 Kio, 1 Mio au plus | `sha256`, `next` (prochain secteur attendu), `stored`, `duplicate`, `gaps` ; 422 : secteur refusé |
| `POST /api/trip/live` | oui | capture filtrée en cours (la carte ne s'en sert pas) : `boot`, `session`, `offset`, `uptime_ms`, morceau binaire, 64 Kio au plus | `offset`, `session` (trajet ouvert) ; 409 : `offset` où reprendre ; 422 : capture refusée |
| `POST /api/device` | oui | état JSON, 8 Kio au plus (`reset`, `crash` : raison du démarrage, plantage) ; nouveau `boot` : ligne ajoutée à `status/boots.jsonl` | `ok` |
| `GET /api/sessions` | oui | | `files` : nom, taille, date |
| `GET /api/trip-status` | oui | `sha256` | `known`, `session` |
| `GET /api/poll` | oui | `format` : `json` (défaut) ou `text` (lu par la carte) ; `If-None-Match` (facultatif) : `etag` de la liste détenue | liste d'interrogation, en-tête `ETag` ; 304 : inchangée ; 400 : format inconnu ; 503 : liste refusée par le NAS |
| `PUT /api/session-file/nom` | oui | `sha256`, `mtime_ns`, 8 Gio au plus | `sha256`, `outcome` |
| `GET /api/session-file/nom` | oui | | fichier, `X-Content-SHA256`, `X-Mtime-Ns` |
| `HEAD /api/session-file/nom` | oui | `prefix_size`, `prefix_sha256` : début de la copie du laptop | 200 : le fichier commence par ces octets ; 409 : non ; jamais de corps |

Codes d'erreur : 400 paramètre, 401 jeton, 404 inconnu, 409 fichier différent déjà présent, 411 longueur absente, 413 trop gros, 422 empreinte fausse.

**Liste d'interrogation** (`GET /api/poll`, `core/pollplan.py`) : les requêtes de lecture de la carte, tirées de
`definitions.yaml`, pour en changer sans flasher. Chaque requête repasse par la liste blanche ; la carte garde la
sienne, figée dans le firmware, et contrôle de nouveau chaque ligne reçue. Le NAS refuse de servir (503) une liste que
la carte ne pourrait pas tenir : plus de 48 requêtes, intervalle sous 50 ms, période au-delà de 65 535 ms, service
autre que 0x01 ou 0x22, réponses hors 0x7E8-0x7EF, condition moteur absente, version qui n'est pas un mot de 23
caractères au plus, forme texte au-delà de 4 096 octets.

```json
{
  "version": "2026-11-11.1", "defs_sha256": "…", "etag": "d6a0c2ccf70a2934",
  "ecu": {"tx_id": 2016, "rx_id": 2024, "padding": 85},
  "min_interval_ms": 50, "timeout_ms": 200,
  "engine": {"can_id": 390, "first_byte": 0, "bytes": 2, "min_raw": 2400},
  "requests": [{"name": "rpm", "service": 1, "ident": 12, "period_ms": 500}, …]
}
```

`engine` : la carte n'interroge que moteur tournant, soit l'entier gros-boutiste de `bytes` octets lu à partir de
`first_byte` dans la trame `can_id` au moins égal à `min_raw`. `etag` ne dépend que du contenu servi : un commentaire
changé dans `definitions.yaml` ne fait pas recharger la carte.

Forme texte (`?format=text`), lue par `tc_poll_plan_parse` (`firmware/components/tripcore/include/tripcore.h`) et
gardée en NVS par la carte ; identifiants en hexadécimal sans préfixe, durées et seuils en décimal :

```
dcipher-poll 1
etag d6a0c2ccf70a2934
version 2026-11-11.1
ecu 7E0 7E8 55
timing 50 200
engine 186 0 2 2400
req 01 0C 500
req 22 2401 1000
end 2
```

Une connexion de la carte (`link_session`, `firmware/main/auto_mode.c`), au Wi-Fi connu comme au partage de
connexion (alors par Tailscale) :

```mermaid
sequenceDiagram
    participant C as Carte
    participant N as ingest

    C->>C: réseau connu le plus fort, sinon partage de connexion
    C->>N: GET /api/health
    N-->>C: now_ms
    C->>C: repère d'heure dans la capture en cours
    C->>N: GET /api/poll?format=text (If-None-Match)
    alt Liste changée
        N-->>C: 200, liste texte
        C->>C: contrôle, garde en NVS, prise entre deux requêtes
    else Inchangée
        N-->>C: 304
    end
    loop Tant que le lien tient et qu'il reste des secteurs ou une capture en cours
        C->>N: POST /api/device toutes les 30 s (state uploading ou live, upload_done, upload_total)
        C->>C: lit jusqu'à 64 secteurs (16 par le partage), du plus ancien non confirmé, SHA-256
        C->>N: PUT /api/archive?card&first&count&sha256&boot&uptime_ms
        N->>N: contrôle chaque secteur (CRC, identifiant, numéros consécutifs), puis écrit
        alt Accepté ou déjà reçu
            N-->>C: 200, même sha256, next
            C->>C: marque envoyé jusqu'à first + count
        else Refusé
            N-->>C: 422
            Note over C: rien de marqué, nouvel essai dans 10 min
        end
    end
    C->>N: POST /api/device (état final)
```

La carte ne marque envoyé que si la réponse contient son empreinte et un `next` au moins égal au dernier secteur
envoyé. Un accusé perdu provoque au pire un renvoi, que le NAS reconnaît (`duplicate`).

## 14. Datation d'un trajet

La carte n'a pas d'horloge réglée. `trip_start` choisit la source la plus sûre :

```mermaid
flowchart TB
    S["Trajet reçu"] --> A{"Repère time_anchor<br/>valable : après 2020,<br/>moins d'1 h dans le futur ?"}
    A -->|oui| R1["Heure exacte<br/>source anchor"]
    A -->|non| B{"Même boot_id<br/>que la réception ?"}
    B -->|oui| R2["now - uptime écoulé<br/>source same_boot"]
    B -->|non| C{"Compteur de minutes 350<br/>présent et date plausible :<br/>moins de 2 ans, pas future ?"}
    C -->|oui| D{"Capture précédente de l'archive<br/>d'un autre démarrage, compteur<br/>d'accord à 90 s près ?"}
    D -->|oui| R5["fin de la précédente + 4 s<br/>source chained"]
    D -->|non| R3["décalage + minutes × 60<br/>source vehicle_clock"]
    C -->|non| R4["réception - durée<br/>source reception, marquée approchée"]
    R1 --> CAL["Recale le décalage du compteur<br/>status/clock.json"]
    R2 --> CAL
```

Archive du bus entier : chaque capture est datée sur son premier morceau reçu, avec l'heure du NAS au début de la
requête. Le trajet publié redate ensuite chaque capture sur son repère `time_anchor` arrivé plus loin (à 90 s au plus),
et une capture `chained` sans repère suit le décalage de la précédente (`synchro.md`, « Datation »).

## 15. Synchro laptop ↔ NAS

`dcipher sync`, à la fin d'un enregistrement et toutes les 15 min par le timer systemd.

```mermaid
sequenceDiagram
    participant L as Laptop
    participant N as ingest

    L->>L: verrou exclusif, sinon « déjà en cours »
    L->>L: inventaire : sessions terminées seulement
    L->>N: GET /api/sessions
    N-->>L: nom, taille, date
    L->>L: plan : à envoyer, à recevoir, conflits
    loop Fichiers à envoyer, la base en dernier
        L->>L: SHA-256
        L->>N: PUT /api/session-file/nom?sha256=…&mtime_ns=…
        N->>N: écrit, vérifie l'empreinte
        N-->>L: outcome
    end
    loop Fichiers à recevoir
        L->>N: GET /api/session-file/nom
        N-->>L: fichier, X-Content-SHA256, X-Mtime-Ns
        L->>L: vérifie, garde la date, renomme
    end
    loop Trajets complétés par le NAS
        L->>N: HEAD /api/session-file/nom?prefix_size=…&prefix_sha256=… (.bin, .log)
        N-->>L: 200 prolonge, 409 non
        L->>N: GET .bin, .log, .sqlite si tout prolonge
        L->>L: vérifie, renomme les trois ensemble
    end
```

La base est transférée en dernier, parce que c'est elle qui fait apparaître le trajet dans le tableau de bord.

```mermaid
flowchart TB
    F["Fichier connu d'un côté au moins"] --> NAME{"Nom dans la liste fermée ?<br/>.log .sqlite .redecode.sqlite<br/>.bin .dids.json"}
    NAME -->|non| IGN["Ignoré : jamais -wal, -shm"]
    NAME -->|oui| BUSY{"Session en cours :<br/>sans fin, écrite depuis moins de 10 min ?"}
    BUSY -->|oui| WAIT["Attend le passage suivant"]
    BUSY -->|non| WHERE{"Présent où ?"}
    WHERE -->|"laptop seulement"| PUSH["Envoyé"]
    WHERE -->|"NAS seulement"| PULL["Reçu"]
    WHERE -->|"des deux côtés"| SIZE{"Même taille ?"}
    SIZE -->|oui| SAME["Rien à faire"]
    SIZE -->|non| RED{".redecode.sqlite ?"}
    RED -->|oui| NEW["Le plus récent gagne"]
    RED -->|non| GROW{"Trajet de la carte (.bin) plus long<br/>sur le NAS, rien de plus long ici ?"}
    GROW -->|non| CONF["Conflit signalé, rien n'est touché"]
    GROW -->|oui| PREF{"Le NAS confirme :<br/>.bin et .log prolongent<br/>ceux du laptop ?"}
    PREF -->|oui| TAKE[".bin, .log, .sqlite du NAS<br/>repris ensemble"]
    PREF -->|non| CONF
```

Aucune suppression n'est propagée. Code de sortie 3 : NAS injoignable, normal hors réseau.

## 16. API du tableau de bord

Service `dash`, port 30130 (NAS) ou 8765 (laptop).

| Méthode, route | Réponse |
|---|---|
| `GET /` et fichiers de l'interface | page, scripts, styles |
| `GET /api/sessions` | trajets, catalogue des signaux et des mesures |
| `GET /api/session/id/data` | mesures réduites à 20 000 points par signal |
| `GET /api/session/id/stats?from=&to=` | indicateurs, histogrammes, plages des mesures et instants des extrêmes, carte moteur |
| `GET /api/session/id/events` | événements, cadences obtenues |
| `GET /api/session/id/counts` | manques, refus, trames d'erreur (liaison en direct) |
| `GET /api/session/id/live?after=` | flux SSE |
| `GET /api/overall` | tous les trajets terminés cumulés : totaux, bandes, carte moteur, plages et centiles, extrêmes et leur trajet, une ligne par trajet |
| `GET /api/board` | état de la carte, NAS seulement |
| `POST`, `DELETE` (toute route) | 405 : serveur en lecture seule |

Revalidation d'un fichier ou d'un trajet terminé :

```mermaid
sequenceDiagram
    participant B as Navigateur
    participant S as dash
    B->>S: GET /api/session/id/data, Accept-Encoding gzip
    S-->>B: 200, ETag "abc-gz", Content-Encoding gzip
    Note over B: Cache-Control no-cache : gardé, toujours revérifié
    B->>S: même requête, If-None-Match "abc-gz"
    S-->>B: 304 sans corps
```

Direct (Server-Sent Events) :

```mermaid
sequenceDiagram
    participant B as Navigateur
    participant S as dash
    participant D as Base SQLite en WAL
    participant R as dcipher record

    B->>S: GET /api/session/id/data
    S-->>B: mesures, last_rowid
    B->>S: GET /api/session/id/live?after=last_rowid
    loop Toutes les 0,5 s
        R->>D: nouvelles lignes, commit chaque seconde
        S->>D: rowid supérieur au dernier, 5 000 au plus
        alt Lignes nouvelles
            S-->>B: data : rowid, samples
        else Rien depuis 5 s
            S-->>B: commentaire de maintien
        end
    end
    R->>D: ended_utc
    S-->>B: event ended
    B->>B: ferme le flux, relit la liste des trajets
```
