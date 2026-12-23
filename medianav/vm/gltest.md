# GL test scenes (`gltest.exe`)

Seven known pictures drawn through the unit's own GL libraries, to check the [GPU model](gpu.md). For the virtual unit
only, as `System\UpgradeManager.exe` on a small eMMC image.

```mermaid
stateDiagram-v2
    state "Libraries, context, plane 2" as Init
    state "Scene N" as Scene
    state "Waits for a tap" as Hold
    [*] --> Init
    Init --> Scene: scene 1
    Scene --> Hold: file gltest.hold
    Hold --> Scene: tap, next scene
    Scene --> [*]: scene 7 done
```

| Scene | Checks |
|---|---|
| 1 | Clear colour |
| 2 | A triangle, its colour from a uniform |
| 3 | A texture, nearest |
| 4 | Depth test, with and without writing the depth |
| 5 | The same texture, linear |
| 6 | 200 slices: more triangles than a block's list holds |
| 7 | Face culling, 565 texture, shader that forces the alpha |

Each scene has its own clear colour, which names it in a [GPU job](gpu-dump.md).

| File next to it | Effect |
|---|---|
| `gltest.readback` | Each frame written as `scene-N.rgba`, bottom line first |
| `gltest.hold` | A tap between two scenes |

## Traps of the unit's library

- Configurations with more colour bits come first: ask for exactly 5, 6, 5 and no alpha.
- After a scene with depth, clear the depth too, or the library adds a draw of its own.
- Its functions take `float` arguments in integer registers.
