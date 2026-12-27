# Packages of the NAS

```mermaid
%% uml layers
flowchart TB
    composition["«package»<br/><b>composition</b>"]
    subgraph web["«package» web"]
        direction TB
        web_dashboard["«package»<br/><b>dashboard</b>"]
        web_http["«package»<br/><b>http</b>"]
        web_reception["«package»<br/><b>reception</b>"]
    end
    subgraph infrastructure["«package» infrastructure"]
        direction TB
        infrastructure_archive["«package»<br/><b>archive</b>"]
        infrastructure_background["«package»<br/><b>background</b>"]
        infrastructure_board["«package»<br/><b>board</b>"]
        infrastructure_captures["«package»<br/><b>captures</b>"]
        infrastructure_definitions["«package»<br/><b>definitions</b>"]
        infrastructure_files["«package»<br/><b>files</b>"]
        infrastructure_sessions["«package»<br/><b>sessions</b>"]
        infrastructure_tripcache["«package»<br/><b>tripcache</b>"]
        infrastructure_tripformat["«package»<br/><b>tripformat</b>"]
        infrastructure_archive ~~~ infrastructure_captures
        infrastructure_background ~~~ infrastructure_definitions
        infrastructure_board ~~~ infrastructure_files
        infrastructure_captures ~~~ infrastructure_sessions
        infrastructure_definitions ~~~ infrastructure_tripcache
        infrastructure_files ~~~ infrastructure_tripformat
    end
    subgraph application["«package» application"]
        direction TB
        application_answers["«package»<br/><b>answers</b>"]
        application_board["«package»<br/><b>board</b>"]
        application_reception["«package»<br/><b>reception</b>"]
    end
    subgraph domain["«package» domain"]
        direction TB
        domain_analysis["«package»<br/><b>analysis</b>"]
        domain_board["«package»<br/><b>board</b>"]
        domain_boardtables["«package»<br/><b>boardtables</b>"]
        domain_cutting["«package»<br/><b>cutting</b>"]
        domain_dating["«package»<br/><b>dating</b>"]
        domain_recording["«package»<br/><b>recording</b>"]
        domain_screen_journal["«package»<br/><b>screen_journal</b>"]
        domain_signals["«package»<br/><b>signals</b>"]
        domain_trips["«package»<br/><b>trips</b>"]
        domain_analysis ~~~ domain_cutting
        domain_board ~~~ domain_dating
        domain_boardtables ~~~ domain_recording
        domain_cutting ~~~ domain_screen_journal
        domain_dating ~~~ domain_signals
        domain_recording ~~~ domain_trips
    end
    composition -. «import» .-> web
    composition -. «import» .-> infrastructure
    composition -. «import» .-> application
    composition -. «import» .-> domain
    web -. «import» .-> application
    web -. «import» .-> domain
    infrastructure -. «import» .-> application
    infrastructure -. «import» .-> domain
    application -. «import» .-> domain
```

| Layer | Role | Contents |
|---|---|---|
| `composition` | Builds the objects, wires them, reads the command line | [contents](classes/composition.md) |
| `web` | Reads the request, calls `application`, writes the answer | [http](classes/web-http.md) · [reception](classes/web-reception.md) · [dashboard](classes/web-dashboard.md) |
| `infrastructure` | Files, SQLite, threads | [archive](classes/infrastructure-archive.md) · [captures](classes/infrastructure-captures.md) · [tripformat](classes/infrastructure-tripformat.md) · [sessions](classes/infrastructure-sessions.md) · [tripcache](classes/infrastructure-tripcache.md) · [board](classes/infrastructure-board.md) · [definitions](classes/infrastructure-definitions.md) · [files](classes/infrastructure-files.md) · [background](classes/infrastructure-background.md) |
| `application` | What the NAS does, and the interfaces it needs from the outside | [reception](classes/application-reception.md) · [answers](classes/application-answers.md) · [board](classes/application-board.md) |
| `domain` | Rules, without file nor network | [recording, cutting, trips](classes/domain-trips.md) · [dating](classes/domain-dating.md) · [signals](classes/domain-signals.md) · [analysis](classes/domain-analysis.md) · [board](classes/domain-board.md) · [boardtables](classes/domain-boardtables.md) · [screen_journal](classes/domain-screen-journal.md) |

A package is a folder of a layer, or a module directly in it.

| Rule | |
|---|---|
| Module | One subject; 400 lines at most, the measure catalogue aside |
| Function | By default: rules, conversions, requests |
| `dataclass`, `NamedTuple` | Data |
| Other class | Only when it keeps a state: open file, thread, cache, trip being cut |
| `Protocol` | What `application` needs from the outside; `composition` chooses who provides it |

`tests/test_architecture.py` refuses any import against the direction of the arrows, and a file, database or network in
`domain` and `application`.

Each page starts with the packages imported, if any. Below, the imports inside each layer.

## `web`

```mermaid
%% uml inside LR: web
flowchart LR
    subgraph web["«package» web"]
        web_dashboard["«package»<br/><b>dashboard</b>"]
        web_http["«package»<br/><b>http</b>"]
        web_reception["«package»<br/><b>reception</b>"]
    end
    web_dashboard -. «import» .-> web_http
    web_reception -. «import» .-> web_http
```

## `infrastructure`

```mermaid
%% uml inside LR: infrastructure
flowchart LR
    subgraph infrastructure["«package» infrastructure"]
        infrastructure_archive["«package»<br/><b>archive</b>"]
        infrastructure_background["«package»<br/><b>background</b>"]
        infrastructure_board["«package»<br/><b>board</b>"]
        infrastructure_captures["«package»<br/><b>captures</b>"]
        infrastructure_definitions["«package»<br/><b>definitions</b>"]
        infrastructure_files["«package»<br/><b>files</b>"]
        infrastructure_sessions["«package»<br/><b>sessions</b>"]
        infrastructure_tripcache["«package»<br/><b>tripcache</b>"]
        infrastructure_tripformat["«package»<br/><b>tripformat</b>"]
    end
    infrastructure_archive -. «import» .-> infrastructure_files
    infrastructure_board -. «import» .-> infrastructure_files
    infrastructure_captures -. «import» .-> infrastructure_sessions
    infrastructure_captures -. «import» .-> infrastructure_tripformat
    infrastructure_sessions -. «import» .-> infrastructure_tripcache
    infrastructure_sessions -. «import» .-> infrastructure_tripformat
```

## `application`

```mermaid
%% uml inside LR: application
flowchart LR
    subgraph application["«package» application"]
        application_answers["«package»<br/><b>answers</b>"]
        application_board["«package»<br/><b>board</b>"]
        application_reception["«package»<br/><b>reception</b>"]
    end
```

## `domain`

```mermaid
%% uml inside LR: domain
flowchart LR
    subgraph domain["«package» domain"]
        domain_analysis["«package»<br/><b>analysis</b>"]
        domain_board["«package»<br/><b>board</b>"]
        domain_boardtables["«package»<br/><b>boardtables</b>"]
        domain_cutting["«package»<br/><b>cutting</b>"]
        domain_dating["«package»<br/><b>dating</b>"]
        domain_recording["«package»<br/><b>recording</b>"]
        domain_screen_journal["«package»<br/><b>screen_journal</b>"]
        domain_signals["«package»<br/><b>signals</b>"]
        domain_trips["«package»<br/><b>trips</b>"]
    end
    domain_analysis -. «import» .-> domain_trips
    domain_boardtables -. «import» .-> domain_analysis
    domain_boardtables -. «import» .-> domain_signals
    domain_dating -. «import» .-> domain_recording
    domain_screen_journal -. «import» .-> domain_recording
```
