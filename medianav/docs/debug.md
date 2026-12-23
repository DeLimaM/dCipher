# Debug tab

How old a value is when it reaches the screen, and where the time goes. Goal: 100 ms.

```mermaid
sequenceDiagram
    participant C as Car
    participant B as Board
    participant D as dash.exe
    participant S as Screen
    C->>B: frame
    Note over B: box: decoded, written every 50 ms
    B->>D: record
    Note over D: wait: read every 25 ms
    D->>S: picture
    Note over D,S: draw
```

| Place | Shows |
|---|---|
| Header | Firmware, decoding table, state word, clock |
| Way of a value | Frames, records, reads, draws a second; the stop that gives nothing is framed in red, with a cross |
| Value age | Average and worst, split between box, wait and draw |
| Drive draw | The last 120 draws, over 100 ms in orange; last, average, worst; longest read, slowest tab to open |
| Bottom | Load of the board's two cores over 90 s, last frame, free memory, uptime, bad reads |

- **Held**: a slow draw during which the dashboard worked less than half of the time. The unit was busy elsewhere.
- Ages and draws are counted on the Drive tab, and stay as they were on the others.
- The clocks of the board and of the unit are not set to each other: the worst age is an upper bound.

Code: `src/debug_view.c`, drawn by `src/debug_draw.c`. The board's figures are the `link_*` values of the
[record](values-file.md).
