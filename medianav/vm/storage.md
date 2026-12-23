# eMMC of the virtual unit

A raw image, four FAT volumes, seen as `\Storage Card` to `\Storage Card4`. `make_emmc.py` builds it from a folder.

```mermaid
sequenceDiagram
    participant K as Kernel
    participant L as Launcher
    participant P as UpgradeManager
    participant M as MicomManager
    participant A as AppMain
    K->>K: reads the card, mounts the volumes
    K->>L: \Storage Card is there
    L->>P: starts it, from System
    P->>M: starts it, on the unit's own files
    M->>A: starts it, once the MICOM answers
    Note over A: home screen
```

The launcher starts `\Storage Card\System\UpgradeManager.exe`. To run one of our programs instead, give it that place in the
folder.

## Speed of the card

The driver fills two buffers of 16 KiB in turn, one interrupt each. If both end at once, it refills the wrong one and the
write never ends. The model therefore ends one transfer at a time, at 20 MB/s of guest time. Two interrupts merged into
one are logged under `-d guest_errors`.
