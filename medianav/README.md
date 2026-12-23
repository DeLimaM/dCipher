# MediaNav programs

The dCipher dashboard on the car's head unit (MediaNav Evolution 5.2.8: Windows CE 6 on a MIPS Au1300), and the tools to
build and test it on the laptop.

```mermaid
flowchart LR
    subgraph BOARD["«device» WiCAN"]
        KEY["«component»<br/>key/<br/>USB key, live values"]
    end
    subgraph UNIT["«device» MediaNav"]
        LAUNCH["«component»<br/>launcher of the unit"]
        DASH["«component»<br/><b>dash.exe</b>"]
        GPU["«component»<br/>libEGL, libGLESv2"]
        LAUNCH -->|"starts"| DASH
        DASH -. «use» .-> GPU
    end
    KEY -->|"USB: ULC2_recovery.exe"| LAUNCH
    KEY -->|"USB: values.txt"| DASH
    DASH -->|"log"| KEY
```

The unit starts `\MD\ULC2_recovery.exe` from the root of a USB key, a few seconds after the key arrives. The board plays
that key.

| Question | Page |
|---|---|
| What does the dashboard show? | [`docs/dashboard.md`](docs/dashboard.md), tabs [Drive](docs/drive.md), [Stats](docs/stats.md), [Debug](docs/debug.md) |
| When does it show, over what? | [`docs/tile.md`](docs/tile.md) |
| How is it drawn? | [`docs/drawing.md`](docs/drawing.md), [`docs/gpu-plane.md`](docs/gpu-plane.md) |
| How do the values arrive? | [`docs/values-file.md`](docs/values-file.md), [`key/README.md`](key/README.md) |
| How is it built? | [`docs/build.md`](docs/build.md), [`docs/linker.md`](docs/linker.md) |
| How is it tested without the car? | [`docs/tests.md`](docs/tests.md), [`docs/cerun.md`](docs/cerun.md), [`vm/README.md`](vm/README.md) |
| Looking inside the unit | [`docs/probes.md`](docs/probes.md) |
| Which file does what? | [`docs/code-map.md`](docs/code-map.md) |

These programs never send anything to the unit's own programs, and write only next to themselves.
