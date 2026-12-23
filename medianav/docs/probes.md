# Looking inside the unit

Three programs that only read, started from a USB key. Their files stay on the key, next to them.

```mermaid
sequenceDiagram
    actor U as User
    participant K as USB key
    participant M as MediaNav
    U->>K: make key HOOK=dump or winprobe
    U->>M: plugs it in
    M->>K: starts ULC2_recovery.exe
    K-->>M: program on screen
    M->>K: log and results
    U->>M: tap: stops
```

| Program | Tells | Leaves |
|---|---|---|
| `probe.exe` | System, folders, registry, speed of reads and drawing | `probe.log`, `registry.txt` |
| `dump.exe` | Copies the files of the unit | `dump/files/`, `inventory.txt`, `registry.txt`, log |
| `winprobe.exe` | Windows of the other programs, screen captures, life of a window kept on top | `winprobe.log`, `winprobe/shot-NNN.bmp` |

## `dump.exe`

- A run cut by the ignition resumes: a copy of the right size is kept.
- Files of 4 GiB, paths over 259 characters or 24 levels are logged and skipped.
- It copies files: it is not an image of the storage.

## `winprobe.exe`

Every 250 ms it lists the windows and reads 24 pixels; a change gives a line in the log, then a capture once the screen
is quiet.

| Limit it sets itself | Value |
|---|---|
| Duration | 30 min, or 5 s after the key is pulled out |
| Screen that keeps changing | Captures spaced wider and wider |
| Stage that froze the unit | Skipped at the next start (`winprobe-*.stage`) |

It never reads a window title, and imports no function that sends a message or an input.
