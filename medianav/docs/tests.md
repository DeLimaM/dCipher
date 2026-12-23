# Testing the MediaNav programs

`make check-medianav` from the repository root; not part of `make check`.

```mermaid
flowchart LR
    C["Plain C<br/>on the laptop"] --> E["Program alone<br/>cerun.py"] --> V["Program in the<br/>virtual unit"] --> R["Head unit<br/>in the car"]
```

Each step to the right is slower and closer to the car.

| Test file | Covers |
|---|---|
| `test_medianav.py` | [Linker](linker.md), builds, probes in [cerun](cerun.md) |
| `test_medianav_dash.py` | Dashboard: rules, records, home screen check, mesh, then the program in cerun |
| `test_medianav_keydisk.py`, `test_medianav_keylive.py` | [USB key](../key/README.md): disk; values, against the NAS decoder |
| `test_medianav_vm.py` | [Virtual unit](../vm/tests.md) |
| `test_medianav_mali.py`, `test_medianav_gltest.py` | [GPU model](../vm/gpu.md), its test scenes |
| `test_medianav_micom.py`, `test_medianav_emmc.py`, `test_medianav_libvirt.py` | Tools of the virtual unit |

The C parts, in `tests/medianav_host/`, are built with AddressSanitizer.

## Looking at the result

| Variable | Effect |
|---|---|
| `MEDIANAV_FRAMES=FOLDER` | Keeps the screens of the virtual unit (`*-gdi-N.ppm`, `*-gpu-N.ppm`) |
| `MEDIANAV_DRAWINGS=FOLDER` | Keeps the drawings compared under Wine |
| `MEDIANAV_FEED_VALUES='{"key": value}'` | Replaces values of the demo, to look at a given state |
| `MEDIANAV_UNIT_SHOTS=FOLDER` | Checks the home screen on real captures |
