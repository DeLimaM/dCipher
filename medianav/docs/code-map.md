# MediaNav: code map

```mermaid
flowchart LR
    SRC["src/"] -->|"built by"| TOOLS["tools/"]
    SRC -->|"embedded in"| KEY["key/"]
    SRC -->|"run in"| VM["vm/"]
    TESTS["tests/"] --> SRC
    TESTS --> TOOLS
    TESTS --> KEY
    TESTS --> VM
```

## `src/`: the dashboard

| File | Role |
|---|---|
| `dash.c` | Program: windows, reads, tabs, choice of the GPU |
| `values.c`, `home.c` | [Values file](values-file.md); [home screen check](tile.md) |
| `drive.c` | Values in hundredths, words, battery alerts |
| `drive_view.c`, `stats_view.c`, `debug_view.c` | Histories and picture of a tab, no drawing |
| `drive_draw.c`, `stats_draw.c`, `debug_draw.c`, `tabbar.c` | Drawing of a tab, of the bar |
| `paint.c`, `mesh.c`, `glyphs.c`, `trig.c` | Shapes and texts, for GDI and the GPU |
| `gpu.c`, `gl.c` | [Frames drawn by the GPU](drawing.md), GL libraries and plane |
| `drawtest.c`, `raster.c` | Comparison of the drawings, under Wine |

## `src/`: the other programs

| File | Role |
|---|---|
| `probe.c`, `probe_registry.c`, `dump.c`, `winprobe.c` | [Probes](probes.md) |
| `hello.c`, `selftest.c`, `selftest_data.c` | A window; every kind of relocation |
| `micomtest.c`, `disktest.c`, `gltest.c` | Tests of the [virtual unit](../vm/tests.md) only |
| `entry_ce.c`, `entry_desktop.c`, `log.c`, `out.c` | Entry points, log, text output |

## Elsewhere

| Path | Role |
|---|---|
| `include/wince.h`, `desktop/*.def` | Windows functions the programs use |
| `tools/pelink.py`, `tools/coredll-528.txt` | [Linker](linker.md), names the unit exports |
| `tools/cerun.py`, `tools/values_file.py` | [Runs a program alone](cerun.md); writes [records](values-file.md) |
| `key/` | [USB key played by the board](../key/README.md) |
| `vm/` | [Virtual unit](../vm/README.md) |
