# GPU of the virtual unit

A software model of the Mali-200, driven by the unit's own libraries (`mali=on`). Without it, neither the navigation nor
the dashboard's GPU drawing works.

```mermaid
flowchart LR
    LIB["libGLESv2, libEGL<br/>MaliDrv.dll"] -->|"job"| GP["<b>mali_gp.c</b><br/>vertex shader"]
    GP --> PLBU["<b>mali_plbu.c</b><br/>triangles sorted<br/>by blocks of tiles"]
    PLBU --> PP["<b>mali_pp.c</b><br/>pixels, depth,<br/>blending"]
    FS["<b>mali_fs.c</b><br/>fragment shader,<br/>textures"] --> PP
    PP --> BUF[("draw buffer<br/>RGB565")] --> LCD["Screen, plane 2"]
```

## One frame

```mermaid
sequenceDiagram
    participant D as MaliDrv.dll
    participant G as GP
    participant P as PP
    D->>G: start, command lists
    Note over G: vertices, triangles in each block's list
    G-->>D: interrupt, after 1 ms of guest time
    D->>P: start, render list
    Note over P: each tile: clear, triangles, write
    P-->>D: interrupt, after 4 ms
```

| Modelled | Not modelled: that draw is left out, one line in the log |
|---|---|
| Triangles, strips, indices, face culling | Other primitives |
| Depth `LEQUAL`, `ALWAYS` | Other depth functions, stencil, alpha test |
| Blending by addition: zero, one, source alpha, its complement | Other factors |
| Textures 565 and 8888, nearest or linear | Mipmaps, other wrapping than clamping |
| The shader operations the unit's programs use | Any other |

- One sample per pixel, even when multisampling is asked for.
- The hardware's triangle lists are not documented: the model writes its own format (`mali_plbu.h`).
- The registers are where the unit's registry puts them, from `0x10500000`; 128 MiB of graphics memory.

Look for `medianav: mali` in the `-d unimp` log. One job in detail: [`gpu-dump.md`](gpu-dump.md).
