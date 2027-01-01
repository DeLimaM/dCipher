# Where to change what

```mermaid
flowchart LR
    DEF["«artifact»<br/><b>definitions.yaml</b>"] --> NAS["NAS: decoding,<br/>polling list"]
    DEF -->|"gen_tables.py"| FW["Firmware:<br/>built-in tables"]
    WL["«artifact»<br/><b>whitelist.py</b>"] --> NAS
    WL -->|"gen_tables.py"| FW
    CAT["«artifact»<br/><b>measure_catalog.py</b>"] --> WEB["Dashboard"]
```

After a change in the first two, run `firmware/tools/gen_tables.py`: a test fails otherwise.

| To change | Where | Then |
|---|---|---|
| A signal | `definitions.yaml` | The board gets the polling list by itself; the MediaNav key needs a new firmware |
| An allowed service | `whitelist.py` (`domain/signals/`) | New firmware. [Read-only](architecture/read-only.md) comes first |
| A measurement of the dashboard | `MEASURES`, `measure_catalog.py` (`domain/analysis/`) | Its type needs a colour: `style.css`, `TYPES` in `plot.js` |
| Figures of Stats, All trips | `domain/analysis/` | Their JSON: `web/dashboard/presenters.py` |
| A page of the dashboard | `definePages`, `app.js` | Button in `index.html`; a new module goes in `SCRIPTS` (`routes.py`) and, ahead of its use, in `index.html` |
| How a value is held, scaled, averaged | `values.js` and `domain/analysis/` (`series.py`, `statistics.py`) | An example in `tests/shared/measures.json`, which holds both |
| A drawing | `plot.js` (curves), `gauges.js` (bars, ball) | |
| A route | `web/dashboard/` or `web/reception.py`, then `composition/` | Routes of the board: `test_board_contract.py` |
| Cutting, dating | `domain/cutting.py`, `domain/dating.py` | [Cutting](nas/cutting.md), [dating](nas/dating.md) |
| Networks, hotspot, polling off | `config/board.env` on the NAS | Nothing to flash: [settings](nas/board-settings.md) |
| The board | [`firmware/code-map.md`](../firmware/code-map.md) | Raise `PROJECT_VER`, then [publish or flash](../firmware/build.md) |
| A value given to the head unit | `KEYS`, `live_table.py` (`domain/boardtables/`) | `gen_tables.py`, a new firmware, then the copy in dTour: [contract](../contract/README.md) |
| The dashboard on the MediaNav | dTour, another repository | Built there, then a new firmware embeds it |
| The NAS | `deploy/nas/` | [`make deploy`](../deploy/nas/README.md) |
