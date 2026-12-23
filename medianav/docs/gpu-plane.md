# Sharing the screen plane with the navigation

The GPU draws on overlay plane 2 of the LCD controller. The navigation (`nngnavi.exe`) uses the same one.

```mermaid
sequenceDiagram
    participant N as Navigation
    participant P as Plane 2
    participant D as dash.exe
    Note over D: draws with GDI, looks every second
    N->>P: sets it up
    D->>P: saves its registers, clears them
    D->>P: EGL sets them again, for the dashboard
    D->>P: shows it, draws
    Note over D: dashboard closed
    D->>P: black frame
    N->>P: shows it, draws its map
```

`libEGL` takes the plane only when its registers are clear; otherwise it draws in ordinary memory, and nothing shows.

| Rule of the dashboard | Why |
|---|---|
| Lets the navigation take the plane first | Otherwise the navigation would have no map |
| Takes it anyway 1 min after its start | The navigation did not start |
| Puts the saved registers back when it stops the GPU, and before each opening | `eglDestroySurface` and the navigation clear them as they end |
| Shows the plane before its first frame | The navigation hides it when it leaves the screen |
| Never hides it, ends on a black frame | The navigation only shows it with its own first frame |

The window is painted in the key colour of the plane: windows of the unit above it stay visible.

Code: `src/gl.c` (libraries, context, plane), `src/gpu.c` (frames).
