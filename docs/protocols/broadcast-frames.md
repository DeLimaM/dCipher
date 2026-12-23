# Broadcast frames

The computers send them all the time: nothing to ask, readable in listen-only.

```mermaid
flowchart LR
    F["Frame 186<br/>A B C D E F"] --> R["A, B: engine speed"]
    F --> T["C, D: torque"]
    F --> P["F: pedal"]
```

| Frame | Signal | Formula |
|---|---|---|
| `186` | `rpm_can` | `(A*256+B)/8` |
| `186` | `torque_can` | `(C*16+(D>>4)-800)*0.5` |
| `354` | `speed_can` | `(A*256+B)*0.01` |
| `5DA` | `coolant_can` | `A-40` |
| `66A` | `fuel_counter` | `D`, modulo 256 |
| `350` | `vehicle_minutes` | Minutes counted by the car, used for [dating](../nas/dating.md) |

These are examples. **The full list is the `broadcast` section of `definitions.yaml`**: steering, wheel speeds, battery,
gears, doors, lights, trip computer...

| Field | Effect |
|---|---|
| `min_period` | At most one sample per period; without it, one per change |
| `status: unseen` | Never seen filled by the car; lifted once a trip shows two valid values |
| `status: unverified` | Label or range in doubt |

Positions, scales and states come from Renault's list of frames for this electrical architecture (T4 env A), the
reference.
