# Linker (`tools/pelink.py`)

No released `lld-link` links MIPS Windows programs; this one does, and only what these programs need.

```mermaid
flowchart LR
    OBJ["«artifact»<br/>MIPS objects"] --> READ["Read sections,<br/>symbols"]
    READ --> LAY["Place .text,<br/>.rdata, .data"]
    LAY --> REL["Apply<br/>relocations"]
    NAMES["«artifact»<br/>coredll-528.txt"] --> IMP["Table of imports,<br/>thunks"]
    LAY --> IMP --> REL --> EXE["«artifact»<br/>NAME.exe"]
```

| Image | Value |
|---|---|
| Base | `0x10000`, no relocations left: Windows CE maps each program at its own base |
| Machine, system | R4000 (`0x166`), Windows CE GUI |
| Stack | 64 KB, `--stack` for more |
| Imports | `COREDLL.dll`, by name |

Relocations known: `REFWORD`, `REFWORDNB`, `JMPADDR`, `REFHI` with `PAIR`, `REFLO`.

The link fails on:

- an import the unit's `COREDLL.dll` does not export (`tools/coredll-528.txt`);
- an unknown section or relocation, a linker directive;
- a symbol missing, defined twice or common, a missing entry point.
