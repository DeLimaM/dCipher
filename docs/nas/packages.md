# Packages of the NAS

```mermaid
%% uml layers
flowchart TB
    composition["«package»<br/><b>composition</b>"]
    subgraph web["«package» web"]
        direction TB
        web_dashboard["«package»<br/><b>dashboard</b>"]
        web_dashboard_board["«package»<br/><b>dashboard.board</b>"]
        web_http["«package»<br/><b>http</b>"]
        web_reception["«package»<br/><b>reception</b>"]
        web_dashboard ~~~ web_http
        web_dashboard_board ~~~ web_reception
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
        application_board["«package»<br/><b>board</b>"]
        application_ports["«package»<br/><b>ports</b>"]
        application_reception["«package»<br/><b>reception</b>"]
        application_trips["«package»<br/><b>trips</b>"]
        application_board ~~~ application_reception
        application_ports ~~~ application_trips
    end
    subgraph domain["«package» domain"]
        direction TB
        domain_analysis["«package»<br/><b>analysis</b>"]
        domain_board["«package»<br/><b>board</b>"]
        domain_boardtables["«package»<br/><b>boardtables</b>"]
        domain_dating["«package»<br/><b>dating</b>"]
        domain_signals["«package»<br/><b>signals</b>"]
        domain_trip["«package»<br/><b>trip</b>"]
        domain_analysis ~~~ domain_dating
        domain_board ~~~ domain_signals
        domain_boardtables ~~~ domain_trip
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
| `composition` | Builds the objects, wires them | [classes](classes/composition.md) |
| `web` | Reads the request, calls an action, writes the answer | [http](classes/web-http.md) · [reception](classes/web-reception.md) · [dashboard](classes/web-dashboard.md) · [dashboard/board](classes/web-dashboard-board.md) |
| `infrastructure` | Files, SQLite, threads | [archive](classes/infrastructure-archive.md) · [captures](classes/infrastructure-captures.md) · [tripformat](classes/infrastructure-tripformat.md) · [sessions](classes/infrastructure-sessions.md) · [tripcache](classes/infrastructure-tripcache.md) · [board](classes/infrastructure-board.md) · [definitions](classes/infrastructure-definitions.md) · [files](classes/infrastructure-files.md) · [background](classes/infrastructure-background.md) |
| `application` | One class per action, and the interfaces it needs | [reception](classes/application-reception.md) · [trips](classes/application-trips.md) · [board](classes/application-board.md) · [ports](classes/application-ports.md) |
| `domain` | Rules, without file nor network | [trip](classes/domain-trip.md) · [dating](classes/domain-dating.md) · [signals](classes/domain-signals.md) · [analysis](classes/domain-analysis.md) · [board](classes/domain-board.md) · [boardtables](classes/domain-boardtables.md) |

| Word | Meaning |
|---|---|
| Action | Class of `application` that does one thing, through `execute` |
| Port | Interface of `application/ports`; a class of `infrastructure` or `web` realises it, `composition` chooses which |
| Controller, presenter | Classes of `web`: one reads the request and calls an action, the other turns the result into JSON |

One file per class, same name; exceptions: `whitelist.py`, `measure_catalog.py`, the command modules. `tests/test_architecture.py` refuses any other import between layers.

Each package page starts with the packages it imports. Below, the imports inside each layer.

## `web`

```mermaid
%% uml inside LR: web
flowchart LR
    subgraph web["«package» web"]
        web_dashboard["«package»<br/><b>dashboard</b>"]
        web_dashboard_board["«package»<br/><b>dashboard.board</b>"]
        web_http["«package»<br/><b>http</b>"]
        web_reception["«package»<br/><b>reception</b>"]
    end
    web_dashboard -. «import» .-> web_http
    web_dashboard_board -. «import» .-> web_http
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
        application_board["«package»<br/><b>board</b>"]
        application_ports["«package»<br/><b>ports</b>"]
        application_reception["«package»<br/><b>reception</b>"]
        application_trips["«package»<br/><b>trips</b>"]
    end
    application_board -. «import» .-> application_ports
    application_reception -. «import» .-> application_ports
    application_trips -. «import» .-> application_ports
```

## `domain`

```mermaid
%% uml inside LR: domain
flowchart LR
    subgraph domain["«package» domain"]
        domain_analysis["«package»<br/><b>analysis</b>"]
        domain_board["«package»<br/><b>board</b>"]
        domain_boardtables["«package»<br/><b>boardtables</b>"]
        domain_dating["«package»<br/><b>dating</b>"]
        domain_signals["«package»<br/><b>signals</b>"]
        domain_trip["«package»<br/><b>trip</b>"]
    end
    domain_analysis -. «import» .-> domain_trip
    domain_boardtables -. «import» .-> domain_analysis
    domain_boardtables -. «import» .-> domain_signals
    domain_dating -. «import» .-> domain_trip
```
