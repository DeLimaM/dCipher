# Tests

```mermaid
flowchart LR
    subgraph CHECK["make check"]
        direction LR
        LINT["ruff, vulture,<br/>mypy, ESLint, tsc"] --> PY["Python<br/>98 % at least"] --> LIKE["Likeness:<br/>the steps<br/>of the car"] --> REF["Real trips<br/>if copied here"] --> FW["Firmware:<br/>plain C,<br/>damaged inputs"] --> JS["JavaScript<br/>in Node"]
    end
    CHECK --> DEPLOY["make deploy"]
```

| Command | Runs |
|---|---|
| `make check` | All of the above; required before a deployment |
| `make check-fast` | Lint and Python tests, no coverage, stops at the first failure |

The Python tests run side by side, a process per processor (`PARALLEL` in the Makefile; `make test PARALLEL=` runs them
one after the other). A test therefore keeps to its own folder and its own ports, and shares only the simulated firmware,
built once.

A simulated board proves nothing about a state that it never goes through. `make fidelity` reads what each simulated run
leaves in steps (how a wake-up began and ended, a phase after another, an event of a recording after another), and fails
when one of those that the board has made in the car, kept in `tests/firmware/car.json`, comes in none of the runs. A
step that cannot be played is there with its reason. `firmware/tools/fidelity.py learn` adds the steps of new
recordings.

| Tests | Prove |
|---|---|
| `tests/test_architecture.py` | Who may import what; only `logger` reaches the bus |
| `tests/test_doc_diagrams.py` | This documentation: diagrams, links, files it names |
| `tests/reception/test_board_contract.py` | The routes the flashed firmware uses do not move |
| `tests/reception/test_nas_use_cases.py` | Board and browser against both services: late or cut uploads, new card, full disk |
| `tests/reception/test_reference_trips.py` | The same with real trips, copied by `tools/fetch_reference.sh` |
| `firmware/test/fuzz/` | Millions of damaged inputs, drawn by clang, never make the readers of the board leave their memory |
| `tests/firmware/` | [Simulated firmware](../firmware/test/sim/README.md), up to the NAS; the [MediaNav key](../firmware/components/key/README.md) |
| `tests/test_contract.py` | The [contract](../contract/README.md) with the program of the head unit: its list, its examples, its limits |
| `tests/js/` | Functions of the dashboard page, over a minimal document (`page.mjs`) |
| `tests/shared/measures.json` | Examples of measures, read by the tests of the server and by those of the page: both give the same values |

| Tool | For |
|---|---|
| `tools/uml.py` | Draws the class and package diagrams again |
| `tools/screenshots.sh` | Every page of the dashboard, before and after a change |
| `tools/display_times.py`, `tools/bench.sh` | Display times in three browsers; decoding and answers |

Sequences between classes are written by hand and checked against the code; class diagrams are only written by
`tools/uml.py`, from the first line of their block (`%% uml classes ...`).
