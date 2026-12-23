# Updates over the air

The NAS offers an image, the board installs it when it has nothing better to do. Code: `main/ota.c`, `tripota.c`.

```mermaid
stateDiagram-v2
    state "Running, confirmed" as Confirmed
    state "Image offered" as Offered
    state "Installed, restart waits" as Installed
    state "Running, on trial" as Trial
    [*] --> Confirmed
    Confirmed --> Offered: other version on the NAS
    Offered --> Installed: archive sent, no capture, image valid
    Offered --> Confirmed: refused or failed
    Installed --> Trial: restart, no capture
    Trial --> Confirmed: NAS accepts the token
    Trial --> Confirmed: any restart, previous image back
```

| Case | What happens |
|---|---|
| Wrong size, SHA-256 or signature | Not installed, not tried again before the next boot |
| Download cut by a capture | Asked again at the next connection |
| Image rolled back | Never installed again |
| Crash while writing it | Version set aside until the power goes |
| Restart into the bridge while on trial | Rolled back: the bridge never talks to the NAS |

An image waiting holds [sleep](sleep.md#work-held-for-the-nas). NAS side and manifest:
[`docs/nas/firmware-update.md`](../docs/nas/firmware-update.md).

## Rollback test image

Same code, `-rbtest` added to the version, never confirms itself: proves that the rollback works.

```mermaid
sequenceDiagram
    participant L as Laptop
    participant N as NAS
    participant B as Board
    Note over B: normal image, confirmed
    L->>N: DCIPHER_ROLLBACK_TEST=1 ./publish.sh
    B->>N: installs it at the end of an upload
    B->>N: status, ota.pending true
    Note over B: next restart: normal image back
    B->>N: status, test version in ota.rejected
    L->>N: ./publish.sh, normal image again
```

Do not skip the last step: a board flashed over USB forgets the refused version and would install the test image again.
