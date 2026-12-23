# Recorder

What the board does by default: keep the whole bus, send it to the NAS. It knows nothing of trips or signals: the
[NAS](../docs/reception.md) derives them, so changing them does not require flashing.

```mermaid
flowchart TB
    TWAI["«device»<br/>TWAI controller"] --> LOG["«task» logger<br/>core 1, priority 8"]
    LOG -->|"4 KB buffers"| ARC["«task» archive<br/>core 1, priority 7"]
    LOG -->|"packets"| KEY["«component»<br/>MediaNav key"]
    ARC --> SD[("microSD, or<br/>internal memory")]
    SD --> NET["«task» net<br/>core 0, priority 4"]
    NET -->|"archive, status"| NAS["«device»<br/>NAS"]
    NAS -->|"polling list"| LOG
```

The recorder comes first: it waits for neither the storage, the network nor the key.

## A capture

```mermaid
stateDiagram-v2
    state "Bus silent" as Silent
    state "Capture" as Capture
    [*] --> Silent
    Silent --> Capture: first frame
    Capture --> Silent: 10 s without a frame
    Capture --> [*]: power cut
```

| Kept | Detail |
|---|---|
| Every 11-bit frame | [Trip format](../docs/protocols/trip-format.md), unfiltered |
| Buffers lost | The capture goes on in a new chunk, headed by the number of records lost |
| Events | Losses, bus-off, polling, time received from the NAS |

A power cut loses the sector being filled, at most. What the board loses is counted: `rx_dropped` (receive queue full),
`archive_lost` (no free buffer), `overwritten` (archive full).

## Bridge or recorder

The native USB has one use per boot (`tripusb.h`), chosen in `app_main`.

```mermaid
stateDiagram-v2
    state "Recorder and MediaNav key" as Recorder
    state "slcan bridge" as Bridge
    [*] --> Recorder: every boot
    Recorder --> Bridge: request of the laptop, restart
    Bridge --> Recorder: laptop gone for 3 s, restart
```

- The request is a USB vendor request on the key (`tools/usb_bridge.py`). The board closes the capture, leaves a mark in
  RTC memory and restarts.
- The mark counts for one boot: a laptop that never comes does not hold the board in the bridge.
- A laptop asleep, or its port suspended, counts as gone. The next boot is then named `host_left`.

## Time

The board has no clock. It asks the NAS at every connection and writes the time in its captures; without it, the NAS
[dates the trip](../docs/nas/dating.md) from the car.

## See also

[Archive](microsd.md) · [Polling](polling.md) · [Upload](upload.md) · [Settings](settings.md) · [LED](led.md) ·
[Sleep](sleep.md)
