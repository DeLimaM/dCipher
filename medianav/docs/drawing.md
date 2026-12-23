# Drawing the dashboard

Values become a **picture** (texts, steps, pixels), zone by zone, without drawing. Two ways then put it on screen.

```mermaid
flowchart TB
    PIC["Picture: *_view.c"] --> DRAW["Drawing functions: *_draw.c"]
    DRAW --> PAINT["paint.c"]
    PAINT -->|"GPU"| MESH["mesh.c, glyphs.c<br/>triangles, letters"]
    PAINT -->|"GDI"| ZONES["Only the zones<br/>that changed"]
    MESH --> GPU["gpu.c: whole tab,<br/>one call a frame"]
    ZONES --> COPY["Bitmap, copied<br/>to the window"]
```

| | GPU | GDI |
|---|---|---|
| Used | As soon as [the plane](gpu-plane.md) can be taken | Before that, and after any failure |
| Draws | The whole tab, when the picture changes | The changed zones |
| Smooth edges | A strip one pixel wide, opaque to transparent | None |
| Letters | A texture, filled by GDI at the first use of each | GDI |

Zones share no pixel and each erases itself: drawing some of them gives the same result as drawing all.

## Back to GDI

The dashboard goes on with GDI, and logs why, when:

- a library or a function is missing;
- a step or a frame fails, or the picture does not fit in the mesh;
- 40 frames take over 100 ms each on average.

## Comparing the two

`drawtest.exe`, under Wine, plays a made-up drive: zones and whole drawings must match to the pixel, the mesh may differ
along edges only. It leaves `SCENE.bmp` and `SCENE-gpu.bmp` to look at.
