# Building the MediaNav programs

One C source, two programs: one for the unit, one to look at under Wine.

```mermaid
flowchart LR
    SRC["«artifact»<br/>C source<br/>in src/"] --> CLANG["clang-20"]
    CLANG -->|"MIPS objects"| PELINK["tools/pelink.py"] --> MIPS["«artifact»<br/>mips/NAME.exe<br/>Windows CE"]
    CLANG -->|"x86-64 objects"| LLD["lld-link-20"] --> DESK["«artifact»<br/>desktop/NAME.exe<br/>Wine"]
    MIPS --> KEY["make key<br/>BUILD/key"]
```

```sh
cd medianav
make                     # both, into ~/.cache/voiture-ecu/medianav-build (BUILD=...)
make run-hello           # MIPS program in QEMU, system emulated; same for the others
make key HOOK=dash       # files of a USB key, the dashboard started by the unit
wine ~/.cache/voiture-ecu/medianav-build/desktop/hello.exe
```

| Needed | For |
|---|---|
| `clang-20`, `lld-20` | Everything (`lld-link-20`, `llvm-dlltool-20`) |
| `qemu-system-mipsel` | `make run-*` ([cerun](cerun.md)) |
| Wine | The desktop build |

- `HOOK` names the program copied as `ULC2_recovery.exe`; `dump` by default. `micomtest`, `disktest` and `gltest` never go
  on a key: they are for the [virtual unit](../vm/README.md).
- `DEFINES=-DDASH_OPEN_AT_ONCE`: the dashboard without its tile, to preview it under Wine.

## Compiler traps

| Trap | Answer |
|---|---|
| clang 20 aborts on MIPS jump tables | `-fno-jump-tables` |
| A MIPS symbol starting with `L` is taken for a local label | `LoadLibraryW` called through `__imp_LoadLibraryW` |
| Windows CE differs from the desktop | `UNDER_CE`, in `include/wince.h` |
| The unit's GL library compiles shaders on the caller's stack | 1 MB stack for `dash` and `gltest` |
