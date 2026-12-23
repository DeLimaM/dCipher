# Tile over the home screen

The dashboard opens from a tile laid over the home screen's Radio tile. The unit does not know it is there.

```mermaid
stateDiagram-v2
    state "Tile hidden" as Off
    state "Tile shown" as On
    state "Dashboard open" as Open
    [*] --> Off
    Off --> On: home screen seen
    On --> Off: other screen
    On --> Open: tap, home screen checked again
    Open --> Off: home button
    Open --> On: home screen seen over it
```

## Seeing the home screen

Every 250 ms, nine pixels are read outside the tile (`src/home.c`): the label bands of the five other tiles, and the
black between them, within 12 per channel. No message goes to the unit's programs.

| Choice | Why |
|---|---|
| Tile topmost, never activated | It takes nothing from the program in front |
| Raised again at each check | Above the popups that came since |
| Screen checked again at the tap | A tap meant for the next screen opens nothing |
| Dashboard hidden at the start | The home screen comes up after it, and would cover it |

If the tile cannot be created, the dashboard opens at once. With the navigation switched off in the unit's settings, the
home screen has four tiles: the tile does not show.
