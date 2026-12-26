# Architecture

The car's bus, recorded whole by a small board, becomes trips on the NAS and live values on the head unit.

```mermaid
flowchart TB
    subgraph CAR["Car"]
        ECU["«device»<br/>engine computer<br/>and the others"]
        BOARD["«device» <b>WiCAN Pro</b><br/>dCipher firmware"]
        UNIT["«device» <b>MediaNav</b><br/>dTour's dashboard"]
    end
    subgraph HOME["Home"]
        NAS["«device» <b>NAS</b><br/>ingest, dash"]
        LAPTOP["«device» <b>Laptop</b><br/>development only"]
    end
    BROWSER["«device»<br/>browser"]
    HETZNER[("«device» Hetzner<br/>encrypted backup")]

    ECU ---|"CAN, 500 kbit/s"| BOARD
    BOARD -->|"USB key: values.txt"| UNIT
    BOARD -->|"Wi-Fi or hotspot,<br/>Tailscale, HTTP"| NAS
    NAS -->|"HTTP"| BROWSER
    NAS -->|"nightly"| HETZNER
    LAPTOP <-.->|"USB: slcan"| BOARD
```

| Question | Page |
|---|---|
| Which way does a trip go? | [`architecture/trip-paths.md`](architecture/trip-paths.md) |
| What runs on the NAS, who reaches it? | [`architecture/nas.md`](architecture/nas.md) |
| Where are the files, what is in a trip? | [`architecture/storage.md`](architecture/storage.md) |
| How does the web page work? | [`architecture/web-ui.md`](architecture/web-ui.md) |
| What prevents writing to the car? | [`architecture/read-only.md`](architecture/read-only.md) |
| Recording with the laptop | [`recording.md`](recording.md), [`commands.md`](commands.md) |
| Code of the NAS, in layers | [`nas/packages.md`](nas/packages.md) |
| Firmware of the board | [`firmware/README.md`](../firmware/README.md) |
| Values for the head unit | [`contract/README.md`](../contract/README.md) |
| What travels between them | [`protocols.md`](protocols.md) |
