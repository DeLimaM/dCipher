# Drive tab

Leaves out speed and engine speed: the cluster has them.

```mermaid
flowchart LR
    REC["values.txt"] -->|"25 ms"| IN["Values<br/>drive.c"]
    IN --> MEM["Histories<br/>drive_view.c"]
    MEM --> VIEW["Picture: texts,<br/>steps, pixels"]
    VIEW -->|"changed"| DRAW["Drawing<br/>drive_draw.c"]
```

| Place | Shows | Rule |
|---|---|---|
| Left | Power (`power_kw`, in hp), last 45 s | Blue under 0: engine braking |
| Left | Load (`load_can`) | Ten steps |
| Left arc | Torque (`torque_can`), -60 to 250 Nm | White mark: target, gap dark |
| Right arc | Boost (`boost_rel_bar`) | Same |
| Centre | Accelerations and a short trail | Left, up: positive; rings at 0.25 and 0.5 g |
| Right | Consumption: L/100 km, L/h up to 10 km/h | Bars above and below the average since the start |
| Right | Coolant, battery | Below |
| Bottom | `DPF CLOGGED`, red band | `dpf_warning` is 1 |

| Alert | Word | When |
|---|---|---|
| Coolant | `COLD` (blue) | Under 60 °C |
| | `WARM` (orange), `HOT` (red) | From 95 °C, from 105 °C |
| Battery | `LOW` (orange) | Under 12.5 V for 3 min, engine running |
| | `LOW` (red) | Under 12.0 V for 1 min |
| | `HIGH` (orange) | Over 15.3 V |

Values are whole hundredths, without floating point.
