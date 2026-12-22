# MediaNav programs

Programs for the car's head unit (Renault/Dacia MediaNav Evolution, firmware 5.2.8: Windows CE on a MIPS
Au1300). The unit launches `\MD\ULC2_recovery.exe` from the root of a USB key a few seconds after the key is
plugged in; that is how these programs get started.

Each program is plain C against a small Win32 subset (`include/wince.h`) and builds twice from the same source:

| Build | Target | Toolchain | Use |
|---|---|---|---|
| `mips/NAME.exe` | Windows CE, MIPS32, little endian | `clang-20` objects, `tools/pelink.py` | the unit |
| `desktop/NAME.exe` | Windows x86-64 | `clang-20`, `lld-link-20`, import libraries from `desktop/*.def` | Wine on the laptop |

```sh
make                 # both builds into ~/.cache/voiture-ecu/medianav-build (BUILD=... to change)
make run-hello       # MIPS build run in QEMU with emulated imports (run-selftest, run-probe, run-winprobe...)
make key             # MIPS programs and probe.dat in BUILD/key, to copy to the root of the USB key
make key HOOK=winprobe   # same, with winprobe.exe as ULC2_recovery.exe instead of dump.exe
make key HOOK=dash       # the dashboard as ULC2_recovery.exe (every key also gets a demo values.txt)
wine ~/.cache/voiture-ecu/medianav-build/desktop/hello.exe
```

The MIPS build defines `UNDER_CE`, which selects the CE layout of `WIN32_FIND_DATAW`, the zero access mask CE
expects from `RegOpenKeyExW` and `GetProcAddressW` (the desktop has the narrow `GetProcAddress`). clang 20 takes a
MIPS COFF symbol that starts with `L` for an assembler-local label and refuses it undefined, so `wince.h` calls
`LoadLibraryW` through its import slot `__imp_LoadLibraryW`. The desktop entry point defines `_fltused`, which the
compiler references from any object that uses floating point.

MIPS objects are compiled with `-fno-jump-tables`: clang 20 writes MIPS jump tables as gp-relative words,
which COFF cannot encode, and aborts on a dense `switch` from `-O1`.

Requirements: `clang-20`, `lld-20` (for `lld-link-20` and `llvm-dlltool-20`), `qemu-system-mipsel` for
`run-*`, Wine for the desktop build.

## Files

| File | Role |
|---|---|
| `include/wince.h` | Types, constants and prototypes used by the programs, with the Windows layouts |
| `src/app.h` | `app_main(instance)`: what a program provides |
| `src/entry_ce.c` | CE entry point: receives the `WinMain` arguments in `a0`-`a3`, ends with `ExitThread` |
| `src/entry_desktop.c` | Desktop entry point: `GetModuleHandleW`, ends with `ExitProcess` |
| `src/log.c` | Line log `NAME.log` next to the executable (fallback path when the module path is unknown), or under a name given by the program; each line is flushed and the file closed; blocks of lines written in one go |
| `src/out.c` | Buffered text file next to the executable (UTF-8), for long outputs; size limit |
| `src/hello.c` | Full-screen window with a text; closes on a tap or after 60 s; logs each step |
| `src/micomtest.c` | Virtual unit only (writes a MICOM item; `make key` leaves it out): exchanges frames with the MICOM on `COM2:` and logs the answers in hex |
| `src/disktest.c` | Virtual unit only (`make key` leaves it out): writes 200 KiB next to itself in one call, flushes, reads it back and compares, then writes a second file; logs each step |
| `src/gltest.c` | Virtual unit only (`make key` leaves it out): OpenGL ES 2.0 test scenes through the unit's GPU libraries (below) |
| `src/probe.c`, `src/probe_registry.c` | Probe: system, folders, live registry, read and drawing timings (below) |
| `src/dump.c` | Dump: inventory and copy of the unit's files to the USB key, live registry (below) |
| `src/winprobe.c` | Window probe: the other programs' windows, the foreground, screen captures, a banner kept on top (below) |
| `src/dash.c` | Dashboard: dCipher's values on three tabs with a bar, from the values file next to it, opened from a tile over the home screen's Radio tile (below) |
| `src/drive.h`, `src/drive.c` | The tabs' rules: values as hundredths, tones and words, the battery's held alerts |
| `src/drive_view.h`, `src/drive_view.c` | Drive tab without drawing: its histories, its picture zone by zone, and which zones differ between two pictures |
| `src/drive_draw.h`, `src/drive_draw.c` | Draws the zones of a picture |
| `src/stats_view.h`, `src/stats_view.c` | Stats tab without drawing: its counters, its picture zone by zone |
| `src/stats_draw.h`, `src/stats_draw.c` | Draws the zones of that picture |
| `src/debug_view.h`, `src/debug_view.c` | Debug tab without drawing: its counters, its picture zone by zone |
| `src/debug_draw.h`, `src/debug_draw.c` | Draws the zones of that picture |
| `src/tabbar.h`, `src/tabbar.c` | The bar at the bottom: buttons and taps |
| `src/paint.h`, `src/paint.c` | Fonts, colours and shapes shared by the tabs |
| `src/gpu.h`, `src/gpu.c` | The dashboard's window drawn by the GPU, one mesh a frame (below) |
| `src/gl.h`, `src/gl.c` | OpenGL ES 2.0 on the unit: its libraries loaded at run time, a context, the screen plane; shared by `gpu.c` and `gltest.c` |
| `src/mesh.h`, `src/mesh.c` | Shapes as triangles with smooth edges, integers only (no window nor GPU) |
| `src/glyphs.h`, `src/glyphs.c` | Letters drawn once by GDI into one texture, and texts laid out from it |
| `src/trig.h`, `src/trig.c` | Sine and cosine table |
| `src/raster.h`, `src/raster.c` | For `drawtest`: draws a mesh without a GPU |
| `src/drawtest.c` | For Wine: compares the drawings of the tabs by zones, whole and from the mesh |
| `src/home.h`, `src/home.c` | The unit's home screen: the Radio tile's place, and the check that tells the home screen from a few screen pixels |
| `src/values.h`, `src/values.c` | Values file: format, the one list of keys (`VALUE_LIST`), the record reader |
| `src/selftest.c`, `src/selftest_data.c` | No window: computes values that depend on every relocation kind and logs them, the expected lines being fixed by the source |
| `tools/pelink.py` | COFF MIPS objects to PE executable |
| `tools/coredll-528.txt` | Names exported by the unit's `COREDLL.dll` (5.2.8 ROM) |
| `tools/cerun.py` | Runs a MIPS build in QEMU, imports answered in Python |
| `tools/values_file.py` | Values file records: writes one, or rewrites a demo record in place at a given rate, in a file or a key image |
| `desktop/*.def` | Exports used from `kernel32`, `user32`, `gdi32`, `advapi32`, `ntdll` for the desktop import libraries |
| `vm/medianav.c` | QEMU machine `medianav` that boots the unit's kernel (GPL-2.0-or-later, built inside QEMU) |
| `vm/mali_gp.c`, `vm/mali_gp.h` | Mali-200 GP vertex shader: VS command list, shader interpreter, varyings written (no QEMU dependency) |
| `vm/mali_pp.c`, `vm/mali_pp.h` | Mali-200 PP job run on its registers: render list, polygon lists rasterised and blended tile by tile (no QEMU dependency) |
| `vm/mali_fs.c`, `vm/mali_fs.h` | Mali-200 PP fragment shader: instruction decoder and interpreter, fragment uniforms, texture fetch (no QEMU dependency) |
| `vm/mali_memory.h` | The GPU's view of memory that both job models use |
| `vm/build.sh` | Patches a QEMU 8.2 source tree, adds the machine to it and builds `qemu-system-mipsel` |
| `vm/qemu-mips-delay-slot-exit.patch` | QEMU fix that `vm/build.sh` applies: an interrupt enabled in a delay slot is taken at once (below) |
| `vm/qemu-usb-storage-log-control.patch` | QEMU change that `vm/build.sh` applies: `usb-storage` logs the control requests it stalls (below) |
| `vm/make_emmc.py` | Raw eMMC image for the machine: MBR, four FAT32 volumes filled from a folder |
| `vm/micom.py` | MICOM frames: encoding, decoding of a UART1 capture, tables for the machine's responder |
| `vm/mali_dump.py` | Mali-200 job snapshots: command lists, render states, shaders as MBS1 files for Lima's disassembler |
| `vm/build_lima_disasm.sh` | Builds `lima_disasm` from a Mesa source tree, without the NIR compiler |
| `vm/libvirt_domain.py` | Libvirt session domain `medianav`, to start the machine and watch its LCD in virt-manager |
| `key/` | The unit's USB key, served by the WiCAN itself (ESP-IDF component and plain C cores): a FAT32 disk built sector by sector with dash.exe and a values record decoded from the raw bus; the same core served over NBD to the virtual unit ([key/README.md](key/README.md)) |

## Probe (`probe.exe`)

Started from the USB key, it shows the step in progress on a full-screen window and writes next to itself:

| File | Content |
|---|---|
| `probe.log` | each step logged before it runs; OS version, memory, screen depth; the entries of `\` and of its own folder; one line per timing |
| `registry.txt` | every key and value under `HKEY_LOCAL_MACHINE` and `HKEY_CURRENT_USER`, `.reg` style, UTF-8, 8 MB at most, 32 levels deep |

Read timings use `probe.dat` (made by `make key`): 2 MiB of 512-byte sectors, each starting with its index as a
32-bit little-endian word, so every read is checked. Each mode, buffered then `FILE_FLAG_NO_BUFFERING`, reads the
whole file twice in 64 KB chunks, then sector 0 a hundred times. Drawing: 30 frames of 12 texts, straight to the
window, then through a back buffer copied with `BitBlt`. The last screen says the files are closed; a tap
closes the window (or 120 s).

The probe only reads: registry keys are opened, enumerated and closed; files are opened for reading, except its
own outputs, created in its folder. `GetTickCount` has millisecond resolution, so short timings read 0.

## Dump (`dump.exe`)

`make key` also copies it as `ULC2_recovery.exe` (unless `HOOK` names another program), the program the unit's
launcher starts by itself about 5 s after the key arrives as `\MD`. It runs on a full-screen window that shows the step, then the megabytes and
files copied, and writes next to itself:

| File | Content |
|---|---|
| `<name>.log` | appended at every launch: steps, OS version, memory, files and megabytes per top-level entry, free space of each volume and of the key, every error with its path, totals |
| `dump/registry.txt` | the live registry, as in the probe |
| `dump/inventory.txt` | one line per file or folder outside its own folder: attributes (hex), size (`high:low` from 4 GiB), path; UTF-8 |
| `dump/files/...` | the copies, same tree as on the unit |

Order: system, registry, inventory, free space, then the copy: the files of the root first, then the top-level
folders, smallest first. A copy whose size already matches the inventory is kept, so a run cut by the ignition
resumes; a cut copy is shorter and is done again. A tap stops the copy between two 64 KB blocks, with every file
closed; a failed write (key full) stops it as well. A file of 4 GiB or more, a path longer than 259 characters or
a folder more than 24 levels deep is logged and skipped, never cut. A second launch while it runs (named mutex)
leaves at once.

Outside its own folder it only opens existing files for reading, shared for reading and writing because the
unit's programs may hold them, and only enumerates folders and registry keys. The copy is file by file: it is not
an image of the storage. The desktop build dumps the folder `source` next to it, since `\` is the laptop's disk
under Wine.

## Window probe (`winprobe.exe`)

It tells what a program started from the key sees of the unit's interface, and how a window of its own lives
next to it. Put on the key with `make key HOOK=winprobe`, it writes next to itself:

| File | Content |
|---|---|
| `winprobe.log` | appended at every launch: each step before it runs, the window snapshots, taps and messages received, timings, one `alive` line every 5 s |
| `winprobe/shot-NNN.bmp` | the screen, 16-bit RGB565 BMP (768 KB at 800 x 480), numbered after those already there |

Every 250 ms it reads the foreground window and enumerates the top-level windows in Z order (48 at most), with
the first 8 children of each (256 windows in all): handle, process, class (39 characters), rectangle, styles,
visibility. It never reads a window title. A snapshot is logged when any of this changes. It also reads 24
screen pixels clear of its banner; when the windows or these pixels change, it waits for two quiet ticks (3 s at most) and captures the
screen with `BitBlt`. The log line of a capture names the snapshot it follows and the foreground window, which is
what ties a window to a screen. Snapshots and captures are spaced wider as they pile up (2 ticks, then 4, then 20;
8 ticks, then 20, then 60), so a screen that keeps changing fills neither the log nor the key.

Its windows:

- the banner: 800 x 60, `WS_EX_TOPMOST | WS_EX_NOACTIVATE`, created hidden and shown with `SW_SHOWNA`, so it
  never asks for the foreground. It shows the class of the foreground window, the counters and the time left.
  Zones: `FULL` opens the panel, `MOVE` puts the banner at the bottom or back at the top, `CLOSE` ends the
  program. Every tap is logged with its position;
- the panel: a full-screen `WS_POPUP | WS_VISIBLE` window that calls `SetForegroundWindow` on itself. A tap, or
  60 s, destroys it; the banner is then shown again without activation and the foreground window is logged.

It logs the activation, focus and key messages its windows receive, `WM_COPYDATA` and registered messages
(`0xC000` and above), 400 at most.

Limits it sets itself: it ends after 30 min, or within 5 s of the key being pulled out (its own file no longer
answers); a second launch while it runs (named mutex) leaves at once. The
two stages that reach into the system in a new way (screen pixels, screen capture) each leave a marker file `winprobe-*.stage` while they run for the first time; a marker found at start
means an earlier run stopped there, and that stage is skipped until the file is deleted. A stage that fails, or
is too slow (pixels over 100 ms, a capture over 3 s), is switched off and the rest goes on.

It only observes the other programs: it imports no function that sends a message or an input, and calls
`ShowWindow`, `SetWindowPos`, `SetForegroundWindow` and `DestroyWindow` on its own windows only. The foreground
is given back by destroying the panel, never by naming another window. Its files stay in its folder.

## Dashboard (`dash.exe`)

Three full-screen tabs, Drive, Stats and Debug, chosen by a bar at the bottom (`src/tabbar.c`: a home button, which
hides the dashboard, then a framed button per tab, the open one in reverse), on a black background. Every state has
its word; colour only repeats it.

Drive, the main tab, leaves out what the instrument cluster shows (speed, engine speed):

| Place | Content | Rule |
|---|---|---|
| Left | Power (`power_kw`, in hp as the NAS shows it) and its last 88 half seconds | blue under 0 (engine braking) |
| Left | Load (`load_can`) | ten steps |
| Left arc | Torque (`torque_can`), -60 to 250 Nm | target (`requested_torque`) as a white mark, the gap to it dark; blue under 0 |
| Right arc | Boost (`boost_rel_bar`) | target (`boost_sp_rel_bar`) as on the torque arc |
| Centre | Accelerations: lateral, positive to the left, drawn to the left; longitudinal, positive speeding up, drawn up | the present point and a short trail; rings at 0.25 and 0.5 g |
| Right | Fuel: `fuel_l100`, or `fuel_inj_lh` in L/h up to 10 km/h | bars over and under the average since the program started, drawn once 100 m are done |
| Right | Coolant (`coolant_can`) | under 60 °C blue `COLD`; from 95 orange `WARM`; from 105 red `HOT` |
| Right | Battery (`battery`, `battery_soc`) | under 12.0 V for 1 min red `LOW`; under 12.5 V for 3 min, engine running (fuel flowing or car moving), orange `LOW`; over 15.3 V orange `HIGH` |
| Bottom | `DPF CLOGGED` in a red band | only when `dpf_warning` is 1 |

After 2 s without a new record the values are greyed, the histories stop, the targets go and the centre says `STALE`;
`NO DATA` after 5 s, `NO FILE` or `BAD FILE` before any readable record. Values are read as whole hundredths
(`drive_number`), with no floating point.

`src/drive_view.c` reduces the values to a picture: per zone, the texts, steps and pixels it shows. When it changes, the
GPU draws the whole tab again (next section). Without the GPU, only the zones that changed are drawn by GDI
(`src/drive_draw.c`) and copied to the screen; zones share no pixel and each one erases itself, so that the result is
that of a whole drawing. `drawtest.exe`, for Wine only, compares the two to the pixel over a made-up drive, checks that
the drawing from the mesh differs from them along edges only, and writes the last picture of each scene (`SCENE.bmp`,
`SCENE-gpu.bmp`).

Stats has what each measure did since the program started (about the unit's power on), dashboard shown or not:

| Place | Content |
|---|---|
| Header | time since the start, distance (speed over time), the fuel left in the tank, or the state word when the values are not live, the clock |
| Top left | the whole trip for one measure: lowest and highest value of 280 columns; a tap shows the next measure |
| Top right | accelerations: in each of 24 directions, the distance that 95 % of the time was spent within, and the four extremes |
| Rows | power, torque, load, boost, consumption over 10 km/h, coolant, battery, charge: a band brighter where the measure spent more time, a white line at the median, a diamond at the average, then the figures |

`src/stats_view.c` counts milliseconds in fixed memory: 240 counters a measure, from which come the band and the median;
a trace whose columns last 1 s at first and are folded in two each time it is full. The average over 10 km/h is the
fuel over the distance, not the mean of the readings. Time counts only between two live ticks less than 2 s apart. The
picture is brought up to date once a second, by zones as Drive.

Debug has what tells how fresh the values are and why:

| Place | Content |
|---|---|
| Header | versions of the firmware and of the decoding table, the state word when the values are not live, the clock |
| Way of a value | CAN frames, records written, reads and draws a second (draws: mean of the last 10 s on the Drive tab), from the car to the screen; the stop that gives nothing is framed in red, with a cross after it |
| Value age | average and worst age of a value when the Drive tab shows it, split between the box, the wait for the read and the draw, against a goal of 100 ms |
| Drive draw | the last 120 partial draws of the Drive tab, over 100 ms in orange; the last, the average, the worst; how many were slow, and how many of these were held by the unit (the dashboard itself worked for less than half of the time); the longest read; the longest time a tab took to open |
| Bottom | load of the box's two cores over 90 s, age of the last frame, lowest free RAM, uptime, bad reads |

Ages and draws are counted on the Drive tab and stay as they were while another tab is open. The clocks of the box and of
the unit are not set to each other: the worst age is an upper bound, the average counts half the time between two reads
(`src/debug_view.h`). `link_cpu0`, `link_cpu1`,
`link_ram_kb`, `link_uptime_min`, `link_firmware` and `link_table` show "--" or nothing when the record leaves them out.

Every 25 ms while the dashboard shows (half the time between two records), every 100 ms while it is hidden, it reads `values.txt`, next to the executable, with `FILE_FLAG_NO_BUFFERING`, so that CE goes back to
the key; a record is shown when its sequence changes, and a record that does not parse is counted and skipped, the
previous one staying on screen; reading goes on while the dashboard is hidden. It draws into an off-screen
bitmap, then copies it to the window. On the Drive tab only what moved is drawn again: around the accelerations, over
a copy of the empty field kept in a second bitmap, around the ends of the arcs, and the numbers without their
names and units (`drive_update`). While it shows, its
thread goes just before those of ordinary priority.

The program runs from the key's launch until its own file no longer answers (the key pulled out). The dashboard
starts hidden: at power on the unit's home screen comes up after the launch and would cover it anyway. A second
window, topmost and never activated, is a tile drawn in the frame and band colours of the home screen's Radio
tile, over it (79, 117 to 283, 248), with a gauge icon and the label Dashboard. Every 250 ms nine screen pixels outside that tile (`src/home.c`: the label bands of the five other tiles, and black
between them, within 12 per channel) tell whether the home screen shows:

| Home screen | Then |
|---|---|
| shows | the dashboard is not in front: it is hidden if it was open (a screen of the unit came over it, then went back home); the tile is shown and raised again with `SetWindowPos(HWND_TOPMOST)`, above popups that came since |
| does not show | the tile is hidden; an open dashboard reads its own pixels, so it stays |

A tap on the tile checks the screen again before it opens the dashboard (shown, then `SetForegroundWindow`): a tap
that lands on the next screen before the tile hid opens nothing. Nothing is sent to the unit's programs. If the
tile cannot be created, the dashboard opens at once, as a plain full-screen program; a build with
`DEFINES=-DDASH_OPEN_AT_ONCE` creates no tile, for a preview of the pages under Wine, which has no home screen.

Its log (`NAME.log`) has the start, the state changes, the tabs, the first read failures, one `seq` line every 50
records, each change of the home screen check with the nine colours read (`home:` or `not home:`, COLORREF in
hex), the tile shown and hidden, and the dashboard opened and closed.

Values file (`src/values.h`): one record of 1024 bytes, rewritten in place so that its sectors never move:

```
DCV1 <seq>
<key> <value>          one line per value; keys from VALUE_LIST, unknown keys skipped
END <seq> <sum>        sum of the bytes before "END", modulo 65536, 4 lowercase hex digits
                       then newlines up to 1024 bytes
```

A record is taken only whole: same sequence in both lines, right sum, every line `key value` with a value of 1 to
11 printable characters. Values are text, formatted by the producer; Drive reads them as
hundredths, the other tabs show them as they come.

```sh
python3 -I tools/values_file.py write BUILD/key/values.txt                  # the demo's first record
python3 -I tools/values_file.py feed run/values.txt --rate 10 --seconds 60  # next to desktop/dash.exe under Wine
python3 -I tools/values_file.py feed key.img --offset $(python3 -I tools/values_file.py find key.img)
```

The last line rewrites the record inside a key image while the virtual unit has it plugged in.
`tests/test_medianav_dash.py` checks the key list against `definitions.yaml`, the C reader (built for the host
with AddressSanitizer) against the Python writer, the home screen check (built for the host) against made-up
screens and, when they are on the laptop, the window probe's captures of the unit (`MEDIANAV_UNIT_SHOTS`), the pages'
rules and memories (`tests/medianav_host/drive_test.c`, `stats_test.c` and `debug_test.c`, built for the host), the mesh
(`mesh_test.c`, likewise), and the
program in `cerun.py` with the file and the screen changing between messages; `tests/test_medianav_vm.py` runs it
from a key in the virtual unit with the unit's own screens: tile over the home screen, dashboard opened and each
tab shown while the host rewrites the record, closed, tile hidden on the settings; once with GDI, once with the GPU, where
the navigation's map then the dashboard are opened again. `cerun.py` runs it with emulated GL libraries and screen plane
for the failures and the sharing of the plane. With `MEDIANAV_FRAMES` set to a folder, its screen dumps are kept there
(`*-gdi-N.ppm`, `*-gpu-N.ppm`); `MEDIANAV_FEED_VALUES`, a JSON object of values, replaces
those of the demo in the records it writes, to look at a given state.

### Drawing with the GPU

The drawing functions of the tabs are the same for GDI and the GPU: `src/paint.c` sends each shape and text to one or to
the other. For the GPU they become one mesh, drawn in a single call over black. Along the outline of a shape runs a strip
one pixel wide that goes from opaque to transparent: this smooths the edges without multisampling. Texts are quads of a
512 x 512 texture, where GDI writes each letter of a font the first time it is used.

EGL draws on overlay plane 2 of the LCD controller, which the display driver shows where the windows have the key colour.
The dashboard's window is painted in that colour, so that windows over it stay visible. The navigation (`nngnavi.exe`)
uses the same plane, and the two programs share it:

- `libEGL.dll` reads the plane's registers when it makes a window surface. When they are clear it takes the plane;
  otherwise it draws in ordinary memory and copies, which does not reach the plane. The dashboard therefore saves the
  registers and clears them (`LCD_OVERLAY_DESTROY`) just before it makes its surface; EGL sets the same ones again.
- The navigation, which the unit starts by itself, has to be the first to take the plane, or it would be the one to copy.
  As long as the registers are clear, the dashboard draws with GDI and looks again every second while it shows. One
  minute after its own start, it takes the plane anyway: the navigation did not start. Started after that, the
  navigation would have no map on the screen. (Switched off in the unit's settings, it leaves a home screen of four
  tiles, where the dashboard's tile does not show.)
- `eglDestroySurface` clears the registers, and so does the navigation as it ends: the dashboard sets the saved ones
  again when it stops the GPU, and before the first frame of an opening.
- The navigation hides the plane as it leaves the screen: the dashboard shows it before its first frame. It never hides
  it, as the navigation only shows it with its own first frame; when it closes, it draws a black frame.

The dashboard goes on with GDI, and logs why, when a library or an export is missing, when a step or a frame fails, when
a picture does not fit in the mesh, and when 40 frames take more than 100 ms each on average.

## GL test scenes (`gltest.exe`)

For the virtual unit with `mali=on`, as `System\UpgradeManager.exe` on a small eMMC image. It loads the unit's
`libEGL.dll` and `libGLESv2.dll` (ROM modules) with `LoadLibraryW` and looks up every entry point with
`GetProcAddressW`; the unit's GL functions take their `float` arguments in integer registers, as the soft-float
build passes them. It takes the first config with exactly 5, 6 and 5 colour bits, no alpha and a depth buffer (`eglChooseConfig` sorts
the configs with more colour bits first, and an 8-8-8-8 config would give a 24-bit overlay that the PP's 16-bit
frames do not fill), then enables LCD overlay plane 2, which EGL renders into, through the display driver's
`LCD_OVERLAY_ENABLE` escape (`ExtEscape` code `0x229C44`, input the plane number), as nothing else does when the
program runs alone; it does not share the plane with the navigation. On a full-screen window surface (OpenGL ES 2.0 context) it renders seven scenes, one
`eglSwapBuffers` each:

| Scene | Clear colour (r, g, b) | Drawn |
|---|---|---|
| 1 | 0.8, 0.4, 0.2 | nothing |
| 2 | 0.1, 0.2, 0.6 | triangle `(-0.5, -0.5)`, `(0.5, -0.5)`, `(0, 0.5)` in clip space, colour `(0.2, 0.9, 0.4)` from a uniform |
| 3 | 0.4, 0.6, 0.8 | full-screen quad (triangle strip), texture coordinates 0 to 1, 2 x 2 RGBA texture (red, green; blue, white), nearest |
| 4 | 0.6, 0.2, 0.4 | depth cleared too, test `LEQUAL`: left half at z -0.5 `(1, 0.25, 0)` and full screen at 0.5 `(0, 0.75, 0)`, both writing their depth; then, without depth writes, full screen at 0 `(1, 1, 1)` and at 0.2 `(0.125, 0.5, 1)`, both passing on the right only |
| 5 | 0.2, 0.8, 0.6 | depth cleared too (scene 4 wrote it), then scene 3's quad with linear filtering |
| 6 | 0.8, 0.6, 0.4 | one triangle strip of 200 slices 4 pixels wide, from y -1 to 0.5, colour `(0.375, 0.625, 0.875)`: some 34 triangles per block of tiles, so that the polygon lists continue in the heap |
| 7 | 0.4, 0.2, 0.6 | face culling, 2 x 2 RGB 565 texture (red, green; blue, magenta), nearest, through a fragment shader that keeps its colour and sets alpha to 1 (`vec4(texture.rgb, 1.0)`, the shape of `nngnavi.exe`'s map background): culling back faces, a quad of counter-clockwise triangles in the top left quadrant and one of clockwise triangles in the top right; culling front faces, the same in the bottom half; culling both, two full-screen quads, one of each. The texture shows in the top left and bottom right quadrants only |

Positions are in clip space with no matrix, and the clear colours differ, so a GPU job snapshot tells its scene by
its PP clear colour. Scene 4 leaves the near quad's colour on the left and the last quad's on the right, which passes
only because the quad before it did not write its depth. Scene 5 clears the depth buffer too: without that, after
scene 4, libMali adds a draw of its own to the frame (PLBU mode 15, a vertex shader with a pass operation, which the
GP model does not run) and the frame's PP job keeps scene 4's clear colour. The program does no float arithmetic (no runtime library for it). With a file
`gltest.readback` next to it, each frame is read back with `glReadPixels` before its swap and written as
`scene-N.rgba` (RGBA, bottom line first), with the centre pixel in the log. With a file `gltest.hold` next to it,
the program logs `scene N held` after each swap and waits for a tap (`WM_LBUTTONDOWN`) before the next scene, so
that each frame can be looked at on the screen. The log gives each step, the EGL and GL
strings, the shader and program logs and every error; the main thread has a 1 MB stack, for the unit's online
shader compiler, which runs on the caller's thread.

## Linker (`tools/pelink.py`)

No released `lld-link` links MIPS PE images, so the MIPS build uses this linker. It reads the COFF objects of
`clang-20 --target=mipsel-windows-msvc` and writes an image shaped like a program the unit runs (Total
Commander CE):

- base `0x10000`, relocations stripped (no `.reloc`: the CE loader maps each process at its preferred base);
- machine R4000 (`0x166`), subsystem Windows CE GUI 2.0, OS version 4.0, 64 KB stack (`--stack BYTES`, whole pages,
  for a program that needs more: `STACK_<program>` in the Makefile);
- sections `.text`, `.rdata`, `.data` (`.bss` at its end); 4 KB section and 512-byte file alignment;
- imports by name from `COREDLL.dll`, address table at the start of `.data`. A call to an import goes through a
  thunk `lui $8; lw $8; jr $8; nop`; `__imp_NAME` addresses the table slot.

Relocations: `REFWORD`, `REFWORDNB`, `JMPADDR` (target within the same 256 MB region), `REFHI` with its `PAIR`
(the high half is rounded up when the low half is negative), `REFLO`. COMDAT sections are kept once, associative
ones follow their parent. Debug, `.llvm_addrsig` and empty `.drectve` sections are dropped.

The link fails on: an import missing from `coredll-528.txt`, an unsupported section or relocation, a duplicate
definition, a common symbol (`-fno-common`), linker directives, a missing entry point.

## QEMU harness (`tools/cerun.py`)

`qemu-system-mipsel -M malta`, without network, executes the program while the processor stays in its reset
state (kuseg unmapped), so the image sits at `0x10000` without page tables. Each import is a breakpoint: Python
reads the arguments (registers `a0`-`a3`, then the stack from `sp + 16`), performs the call and resumes at the
return address. `DispatchMessageW`, `DestroyWindow` and `EnumWindows` call back into the program.

Libraries other than COREDLL are described by the caller (`Conditions.libraries`: file name, then for each export
the value it returns or a Python function of the emulated system and its argument words): `LoadLibraryW` finds
them by name, `GetProcAddressW` gives each export a breakpoint, `FreeLibrary` forgets the handle, and every call is
kept with its first ten argument words in `Report.library_calls`.

What a run checks: PE headers and import tables, relocations, calling convention (stack arguments, varargs of
`wsprintfW`), callbacks, the sequence of calls, the texts drawn and the files written. What it does not: the
unit's drivers, timing, touch, real drawing. Calling an import it does not emulate stops the run.

The emulated system: files given with `--file` (or `inputs` in Python) and those the program writes, folders
derived from their paths, a small registry (`default_registry()`), CE structure sizes (`OSVERSIONINFOW`,
`MEMORYSTATUS`, `WIN32_FIND_DATAW`), unbuffered reads restricted to whole sectors, `GetTickCount` advancing 16 ms
per call. It stops the run when a registry key is opened with a non-zero access mask, when a file or folder is
created, or a file opened for writing, outside the program's folder, or when a handle is read or written against
its access. `Conditions` (Python only) adds what the unit may do: messages waiting for `PeekMessageW`, a mutex
already taken, files held by another program or of 4 GiB and more, a folder that fills up.

Windows: the script (the messages given to `run`) is queued once, when the first window is created; its timer
messages go to the window that called `SetTimer`, the others to the program's last created visible window (none:
the message is dropped). `Conditions.scenes` lists the windows of the other programs (`Foreign`: class, title,
rectangle, process, styles, children), the foreground window, the screen's colour and the colour of given points,
one `Scene` after the other as `EnumWindows` is called; `Conditions.scene_changes` puts a scene in place from a
given message of the script instead.
The program's windows come first in the Z order, topmost ones ahead. A visible window created without
`WS_EX_NOACTIVATE` takes the foreground; hidden or destroyed, it gives it back to the scene. `GetPixel` returns
magenta (`OWN_COLOUR`) on the program's visible windows, except those that are not topmost under a scene marked
`over` (a screen of the unit opened above them), and the scene's colour of the point elsewhere; `BitBlt` into a DIB
section fills it with the scene's colour. The run stops when the program
shows, moves, destroys, gives the foreground to or sets a timer on a window that is not its own. Further
conditions: `SetForegroundWindow` refused, no pixel read, `CreateDIBSection` or `BitBlt` failing, the program's
own file gone after a number of `GetFileAttributesW` calls (the key pulled out), `CreateWindowExW` failing past a
number of windows. With `Conditions.waits`, a program left waiting for a message once the script is delivered ends
the run (`Report.waiting`) instead of failing it: a program that stays running. `InvalidateRect` queues one `WM_PAINT`
ahead of the script. `Conditions.changes` replaces or removes input files before a given message of the script,
and `Conditions.tick_step` sets how far `GetTickCount` moves per call (16 ms by default).

```sh
python3 -I tools/cerun.py BUILD/mips/hello.exe [--tap X,Y | --timer] [--module-path '\MD\hello.exe'] \
    [--file BUILD/probe.dat='\MD\probe.dat']
python3 -I tools/cerun.py BUILD/mips/winprobe.exe --scenes --messages 'timer*6,tap:10:30,timer*2,tap:700:30'
```

`--messages` lists the script (`timer`, `timer*N`, `tap:X:Y`); `--scenes` adds two screens of another program.

Tests run with `make check-medianav` from the repository root (ruff, then `medianav/tests/`), not with `make check`.
`tests/test_medianav.py` (hand-made objects for each linker path; full build and QEMU runs when
the tools are installed).

## Virtual unit (`vm/`)

`qemu-system-mipsel -M medianav` models the parts of the Au1300 board that the unit's Windows CE 6 kernel (firmware 5.2.8)
touches: CPU (24Kf with the Au1300 PRId and 32 TLB entries), 256 MiB of RAM and the 128 MiB of memory pools above it
(`0x30000000`), UARTs (16550 interrupts, receive FIFO fed by the `-serial` backend), system block (clock registers, 32 kHz RTC and TOY counters, match registers),
GPINT interrupt controller, the LCD controller as a graphic console, the SD0 controller with an eMMC card, the
DDMA channels that move the card's data, PSC3 as SMBus master with the touch panel controller on it, PSC0 and PSC2 as
I2S ports, and the USB host controllers. Every other SoC access reads as zero and is logged with the guest PC under
`-d unimp`, so the kernel shows what to model next.

While the screen is on, the LCD controller latches its start-of-sync status bit (SS) at the start of each 60 Hz
frame's vertical blank and its start-of-active bit (SA) 1 ms later, at its end: the display driver waits for the
vertical blank by polling both, as `Au12::InVBlank` does in the BSP, before it shows a new EGL frame.

A DDMA descriptor completes after a delay proportional to its size (`DDMA_NS_PER_BYTE`, 20 MB/s of guest time), one
at a time: the unit's SD driver ping-pongs between two 16 KiB DMA buffers and refills the one whose interrupt it
handles; when it finds both finished at once it refills the wrong one, and a write longer than both never ends. A
descriptor that finishes while its channel's interrupt is still pending (the two interrupts merge) is logged under
`-d guest_errors`.

`vm/build.sh` applies `vm/qemu-mips-delay-slot-exit.patch` to QEMU's `target/mips/tcg/translate.c`. The kernel's
idle loop re-enables interrupts with a write to CP0 Status in the delay slot of a jump, and its `OEMIdle` returns
at once; QEMU 8.2 chains the jump to its target without the exit to the main loop that the write asks for, so an
interrupt raised during the loop waits for the next timer event. That delay, about one descriptor's time, was
enough for the SD driver to find both of its buffers finished. With the patch, a pending interrupt is taken as soon
as the write enables it.

The kernel is the unit's `NK.BIN` unfolded to a flat image for `0x80100000` (not in this repository). With it the
kernel loads its drivers, GWES loads the display driver, which sets up an 800 x 480 RGB565 window, and the unit's
launcher starts; the debug output goes to UART2 (third `-serial`). Without an eMMC image the screen stays black.

The eMMC is a raw image given as the drive whose id is `emmc`. The SD bus driver identifies the card (MMC, sector
addressing, capacity from the image size), switches it to 8 bits, and the storage driver mounts its four FAT volumes
as `\Storage Card` to `\Storage Card4`. When `\Storage Card` arrives, the launcher starts
`\Storage Card\System\UpgradeManager.exe`; on the unit's own volumes, that program then starts `MicomManager.exe`,
which sends its commands to the MICOM on `COM2:` (UART1, second `-serial`). `vm/make_emmc.py` builds the image from a folder holding
`Storage Card`, `Storage Card2`... (a copy of the unit's files, or one program of ours as `System\UpgradeManager.exe`).

Audio: PSC0 and PSC2 answer as I2S ports (ready once enabled, DMA ready once DMA is on), so the audio driver
initialises its registers and `waveOutGetNumDevs` returns its devices. DDMA descriptors to the I2S transmit FIFOs
complete at the 44.1 kHz stereo 16-bit rate and their data is dropped; receive descriptors bring zeros.

USB key: the host stack (`USBware.dll`, Jungo) starts only when the audio driver reports a device and when it finds
both its controllers, EHCI at `0x14020000` and OHCI at `0x14020800`; both are QEMU's (`platform-ehci-usb` and
`sysbus-ohci`), their interrupts merged into the USB block's status register (`0x140210c4`) and GPINT 90. Their
buses are `ehci.0` and `ohci.0`. A FAT key image with `ULC2_recovery.exe` at its root:

    -drive if=none,id=key,format=raw,file=key.img -device usb-storage,bus=ehci.0,drive=key

or, plugged in while the unit runs, `drive_add 0 if=none,id=key,format=raw,file=key.img` then
`device_add usb-storage,bus=ehci.0,drive=key` on the monitor. The launcher starts the program as it does on the unit.
`device_del` on the key's device pulls it out: the dashboard sees its own file gone and quits, and the next
`drive_add` and `device_add` start it again. With `vm/qemu-usb-storage-log-control.patch`, `usb-storage` logs under
`-d unimp` each control request it stalls, any request other than the standard ones and the two mass storage class
requests, vendor requests included.
The device stack (`USBware2.dll`, Synopsys OTG controller at `0x14022000`) is not modelled and fails at start; the
host stack does not depend on it.

Touch panel: the left button of an absolute pointer (VNC client, QMP `input-send-event` with `abs` axes) is the
pen. The controller answers at SMBus address `0x48` as `TouchI2C.dll` reads it (12-bit samples) and
pulls GPINT 35 and 67 low while the pen is down; 67 is the driver's interrupt (falling edge), then it samples every
2 ms on an RTC match timer. Samples are the inverse of the calibration the driver writes to the registry at each
start, so a click lands on the pixel under the pointer. A press lasts at least 100 ms of guest time, so that a click
made between two monitor or QMP commands is not lost under `-icount ... sleep=off`. Other drivers on the bus (the
rear camera's TW99x0 video decoder) get no answer and carry on.

MICOM: the unit's microcontroller talks to `MicomManager.exe` over UART1 at 300 000 baud. With
`-M medianav,micom=on`, the machine answers in its place, on the virtual clock, so that the answers stay within
`MicomManager.exe`'s timeouts under `-icount ... sleep=off`; what the guest sends still goes to the second `-serial`
backend. Frames: `0xAA`, `(manager << 4) | group`, command, payload length, payload, XOR of the previous
bytes; `0xA6` alone acknowledges. The responder:

| From the guest | Answer |
|---|---|
| group 5 (read): command = length, payload = 32-bit item number | group `0xD` frame with the item's bytes, zero-padded or cut to the length (136 bytes at most, MicomManager's buffer) |
| group 6 (write): command = length, payload = item number, bytes | stores the bytes, `0xA6` |
| any other frame | `0xA6`; command 0 of manager 1 group 1 (the boot poll) also gets the boot frame: manager 1, group 2, command 0, the 16-bit boot flags little-endian |
| frame with a wrong XOR | nothing (logged under `-d guest_errors`) |

Items come from the text file given with `micom-table=FILE` (format in `vm/micom.py`); an item missing from it reads
as zeros and is logged once under `-d unimp`. Without a table, every item reads as zeros and the boot flags are 0:
`MicomManager.exe` then reads the configuration and starts `AppMain.exe`, which draws its home screen. The boot
flags decide what follows (bit names as `MicomManager.exe` prints them):

| Boot flags | `MicomManager.exe` |
|---|---|
| bit 2 (code) set | no anti-theft timer: the unit stays unlocked |
| bit 0 (factory) set, bit 2 clear | locks the unit at once: AppMain shows its radio code screen |
| neither | arms the anti-theft timer (60 s with `\Storage Card2\Antitheft.cfg` at 0); when it fires, the lock message it sends to AppMain with `SendMessage` never returns, and its window thread stays blocked (no more heartbeat) |

With `boot 0004`, the unit stays unlocked and `MicomManager.exe` keeps running. A table made from the unit's own values
holds personal data (VIN, radio code) and stays outside the repository. `python3 -I vm/micom.py decode CAPTURE`
lists the frames of a UART1 capture.

GPU: with `-M medianav,mali=on`, the machine adds the registers of the Mali-200 and its graphics memory, where
`HKLM\Drivers\BuiltIn\MALI\Resources` puts them: PP at `0x10500000` (IRQ 78), GP at `0x10502000` (IRQ 77), MMU at
`0x10503000` (IRQ 76), 128 MiB at `0x38000000`. The cores report the product ids that `MaliDrv.dll` requires
(`0x0a07` and `0xc807`, revision r0p4), stop their bus and reset at once, keep their registers (the driver checks a
reset by writing and reading back GP `+0x34` and PP `+0x1044`), and raise their interrupt line while
`RAWSTAT & MASK` is non-zero. The MMU keeps its page directory address and the paging, stall and page fault state
bits. A job start is logged under `-d unimp` (`medianav: mali gp start ...`, `mali pp start ...`). At the end of a
GP job that started its vertex shader, the VS command list is walked (`vm/mali_gp.c`): each draw's vertices are read
from its attribute streams (32-bit float or 16.16 fixed point, missing components (0, 0, 0, 1)), run through the
vertex shader with the draw's uniforms, and the shader's varyings written to the streams that follow the inputs in
the attributes table, entry 16 for varying 0 (floats; `gl_Position` as four floats). The shader interpreter runs the
operations that the unit's shaders use (acc add, mul, rcp with its complex1 and complex2 steps, moves, clamp,
register and varying stores) and refuses any other, the draw then being left out; the command `0x70000000` that follows
each draw in `nngnavi.exe`'s lists is skipped. An unknown command, unmapped memory, an unsupported stream type or
instruction is logged (`medianav: mali gp vs list: ...`, `... vertex shader: ...`). Then the PLBU list is walked
(`vm/mali_plbu.c`): the frame's tiles (16 x 16 pixels) are grouped in blocks as its block step says, the block table
command (`0x20000000`, the unit's own) gives the address of each block's polygon list, and every block starts empty.
Each triangle of a draw (triangles or a triangle strip, from `draw_arrays` at vertex 0 or `draw_elements` with
16-bit indices) is added to the list of every block that its bounding box touches, clipped to the
viewport, unless face culling leaves it out: `primitive_setup` bit 17 (`glCullFace(GL_BACK)` with the unit's libMali)
drops the triangles of positive signed area in window coordinates (y down, so clockwise in OpenGL ES), bit 18
(`GL_FRONT`) those of negative area, and either bit those of zero area. What the hardware writes in these lists is not documented, so the lists are in the model's own format
(`vm/mali_plbu.h`: draw state, triangle, link, end, 8 bytes each), held in each block's 128 bytes; a full block
continues in a chunk of 128 bytes taken in order from the heap that the commands `0x10000103` and `0x10000104` bound
(`PLBU_ALLOC_START` and `_END`), through a link in its last slot. Once the heap has no room left, a triangle that does
not fit is left out of that block, with one line per draw. Another draw, an unknown command or unmapped memory is
logged (`medianav: mali gp plbu list: ...`). The commands `0xa00001xx` and `0xd0000000` that end the unit's lists are
skipped.
A PP job walks its render list (`vm/mali_pp.c`): each tile starts in the frame's clear colour, then the polygon
lists it calls are run in order, following their links; its depth buffer (24 bits per pixel) starts at the frame's clear depth. A draw state command names the render state, kept in a cache of 32 per job, and
the positions; each triangle covers the pixels whose centre is inside it (an edge owns a centre on it when it goes down,
or left when flat), with one sample per pixel even when the render state asks for multisampling. With the depth test
`LEQUAL` (render state word 3, near and far clipping off), a covered pixel whose depth (the positions' window z,
interpolated, clamped to 0 to 1) is greater than the buffer's is left out; with `ALWAYS` none is; the depth is
written after blending when the word asks for it. For each pixel left in, the single varying is interpolated and the
fragment shader runs (`vm/mali_fs.c`): varying loads, 2D texture
loads (BGR 565 or RGBA 8888 in 16 x 16 blocks, texel order as Mesa's `pan_tiling.c`, nearest or linear without
mipmaps, clamp to edge), vec4 uniform loads (16-bit floats), vec4
multiply and accumulator move with swizzles, absolute value and negation, the scalar accumulator's move of one
component into one register component, and the first vec4 of constants (`const0`, 16-bit floats) as a source. Its colour register is blended into the
tile with ADD and the factors ZERO, ONE, SRC_ALPHA or ONE_MINUS_SRC_ALPHA. The tile is then written, each channel
rounded to 8 bits and cut to 5-6-5 without dithering, into each colour write-back unit in B5G6R5 linear format,
through the Mali MMU. Anything else in a render state (other depth functions, clipping or offset, stencil test, alpha test, other blend equations or
factors, more varyings) or a shader (other units or operations) leaves that draw out with one line naming it
(`medianav: mali pp render state 0x...: ..., draw left out`); an unknown render list or polygon list command,
unmapped memory or another kind of write-back unit is logged too (`medianav: mali pp render list: ...`,
`... polygon list: ...`, `... write-back N: ...`).
The core reads as busy for a fixed guest time (1 ms for the GP, 4 ms for the PP), then goes idle and
raises its end-of-job interrupt: GP `STATUS` without the VS and PLBU active bits, `RAWSTAT` with the end-of-list
bits of the units the command started; PP `END_OF_FRAME`. `MaliDrv.dll` takes the job as done and the client goes
on to its next job (the PP jobs of `nngnavi.exe` target the EGL draw
buffers in the LCD pool, which LCD window 2 reads). Without the option the driver reads 0 as the GP version and stops (`Mali device driver init
failed`), and EGL clients such as `nngnavi.exe` get no display.

With `mali-dump=DIR` as well, each job start writes `DIR/job-NNNN-gp.bin` or `-pp.bin` (64 at most): the core's
registers and every page the Mali MMU maps present, read through its page directory and tables (format in
`vm/mali_dump.py`). `python3 -I vm/mali_dump.py summary JOB` follows the VS and PLBU command lists of a GP job and
lists their commands, render states (with their fragment uniforms and texture descriptors: texel format, layout,
texel address) and shaders, and gives a PP job's frame registers and write-back targets
(format, pitch, physical address through the MMU); `tiles JOB` lists, for each tile of a PP job's render list, the
triangles that its block's polygon list holds, across its links (positions address and vertex numbers); `extract JOB OUTDIR` writes the shaders as MBS1 files, which
`lima_disasm` from Mesa's Lima driver disassembles: `vm/build_lima_disasm.sh [MESA_SRC [BUILD]]` builds it from a
Mesa release tarball, by default into `~/.cache/voiture-ecu/lima-disasm/`.

Run it with `-icount`: the boot is then the same on every run, with or without `-d unimp`, and reaches the launcher
in about 15 s. Without it, how far the boot gets depends on host timing.

```sh
vm/build.sh                       # QEMU source and build in ~/.cache/voiture-ecu/qemu-{src,build}
python3 -I vm/make_emmc.py FOLDER emmc.img   # sizes of the unit's volumes by default (--sizes, MiB)
qemu-system-mipsel -M medianav -kernel nk.flat -icount shift=1,align=off,sleep=off -display none -nic none \
    -monitor stdio -serial null -serial null -serial file:uart2.txt -d unimp -D unimp.log \
    -drive if=none,id=emmc,format=raw,file=emmc.img,snapshot=on
(qemu) screendump screen.png -f png   # the LCD as the controller shows it
```

`snapshot=on` keeps the image unchanged; without it, what the guest writes lands in the image and can be read back
with mtools (`mtype -i emmc.img@@1048576 ::/PATH` for the first volume).

Live view: `-display vnc=127.0.0.1:1` instead of `-display none`, then a VNC viewer on `127.0.0.1:5901`; clicks
in the viewer are touches. The machine gives VNC clients a pointer (an arrow, hot spot at its tip) that the client
draws over the picture: the guest has no cursor and never sees it, and it is not in a `screendump`.

virt-manager: `python3 -I vm/libvirt_domain.py [--image emmc.img]` defines the domain `medianav` in the user's
libvirt session (`qemu:///session`, to add as a connection in virt-manager), with the same options as above,
`micom=on` and a table with `boot 0004` (`micom-table.txt`, written next to the UART files), `mali=on`, the LCD
over VNC and UART1 and UART2 written to `virt-uart1.bin` and `virt-uart2.txt` in `~/.cache/voiture-ecu/medianav-vm/`.
On Ubuntu, the AppArmor profile of `libvirtd` only lets it run emulators from `/usr/bin`; the QEMU build needs a line
in `/etc/apparmor.d/local/usr.sbin.libvirtd`, then a reload of the profile:

```sh
echo "$HOME/.cache/voiture-ecu/qemu-build/qemu-system-mipsel PUx," | sudo tee -a /etc/apparmor.d/local/usr.sbin.libvirtd
sudo apparmor_parser -r /etc/apparmor.d/usr.sbin.libvirtd
```

virt-manager checks the machine type against the host capabilities, which libvirt builds from the first
`qemu-system-mipsel` on the daemon's `PATH` (`/usr/bin`, without the `medianav` machine): opening the VM fails with
`Host does not support domain type qemu with machine 'medianav'`. A link earlier on the `PATH` of the session daemon
makes libvirt list the build instead (it keeps the upstream machines); reconnect virt-manager afterwards:

```sh
ln -s "$HOME/.cache/voiture-ecu/qemu-build/qemu-system-mipsel" ~/.local/bin/qemu-system-mipsel
```

Tests: `tests/test_medianav_vm.py` boots the kernel until the launcher starts and checks the LCD dump size and
that the SMBus and the touch driver start, that a VNC client gets the pointer in both cursor encodings, then boots with a small eMMC image that carries `hello.exe` as
`System\UpgradeManager.exe` and checks its log and its window on the LCD; with `micom=on`, `micomtest.exe` in the same place sends reads, writes, the boot poll and a
spoiled frame over `COM2:` and logs the answers; with the image of the unit's own files (`MEDIANAV_UNIT_EMMC`),
`MicomManager.exe` reaches `AppMain` with no command timing out and, with `boot 0004`, AppMain's home screen
reaches the LCD (colours of the six tiles) once `AppMain` has started `Blue.exe`, and taps sent through QMP close
the "Nav / System Error" box and open the system settings from the home screen; `disktest.exe` as
`System\UpgradeManager.exe` writes a large file through the eMMC model and reads it back, and the test compares it
with the image; with `mali=on,mali-dump`, the unit's files reach nngnavi's third frame: GP and PP jobs alternate,
the driver reports no error, and each PP job writes RGB565 lines of 800 pixels into one of the three EGL draw
buffers, a different one each frame; the first frame, read from the next job's snapshot, is the loading screen:
the background texture bit for bit outside the progress bar, the bar texture with its border inside it, and the PP
model logs nothing it left out; the snapshot of the first GP job holds both
command lists, a vertex shader of the size `shader_info` gives and a fragment shader that ends on its stop bit,
and Lima's disassembler (`MEDIANAV_LIMA_DISASM`, test skipped without it) reads both shaders; in the next PP job's
snapshot, the vertex shader's outputs of the three draws are the window positions of their vertices through the
matrix in their uniforms (the first draw at the screen corners) and their texture coordinates, and the PP job's
render list reaches, through each tile's block, the triangles under that tile (every tile those of the full-screen
draw, no tile one whose bounding box misses its block); `gltest.exe` as
`System\UpgradeManager.exe` with `mali=on,mali-dump` compiles and links its programs and gives one GP job and one PP
job per scene (the library may start a scene's GP job before the PP job of the scene before): PP jobs clear to each scene's colour and to depth 1.0 and draw into three RGB565 draw
buffers of the LCD pool in turn, the GP
jobs hold the triangle corners, the triangle's colour in the fragment uniforms, the quad's corners and texture
coordinates and the texture's texels, scene 4's render states the depth words `0x37` (`LEQUAL`, depth written)
and `0x36` (not written), scene 5's texture descriptor linear filtering and no draw before its quad, scene 6's
402 vertices as the compiler laid them out, in one draw, scene 7's three draws the `primitive_setup` words `0x22000`,
`0x42000` and `0x62000`, a BGR 565 texture in blocks and one fragment shader, with negative areas for its
counter-clockwise triangles in the vertex shader's output, the vertex
shaders write the window positions of the corners (with scene 4's z as a window depth from 0 to 1) and the quad's
texture coordinates, the tiles reach no triangle in scene 1, the triangle under them in scene 2 and the two
triangles of the strip in scene 3, and in scene 6 more triangles per tile than a block holds, and in scene 7 only the
four triangles that culling keeps, Lima reads the three fragment shaders (scene 7's alpha from `^const0.y` through
the scalar accumulator), and with `gltest.readback` the jobs and their targets stay the same and the seven frames are written as the unit's `glReadPixels` returns them, bottom line
first, each equal to the scene computed from its own constants (clear colour, then the triangle over the pixel
centres inside it, the texture's four quarters, scene 4's halves through the depth test, the texture filtered
linearly, scene 6's strip below its clear colour, or scene 7's texture in two quadrants); with `gltest.hold`, the screen shows each scene over the whole
panel and the draw buffer holds it in 5-6-5. The tests that write to the eMMC check that no DDMA
interrupt merged into another. They are skipped unless `MEDIANAV_QEMU` and `MEDIANAV_KERNEL` (or their default locations under
`~/.cache/voiture-ecu/`) exist; the eMMC boot also needs the MIPS build of `hello.exe` (`MEDIANAV_HELLO`) and mtools, the MICOM test that of
`micomtest.exe` (`MEDIANAV_MICOMTEST`), the disk test that of `disktest.exe` (`MEDIANAV_DISKTEST`), the GL scenes that of `gltest.exe`
(`MEDIANAV_GLTEST`). `tests/test_medianav_emmc.py` covers the image builder,
`tests/test_medianav_micom.py` the frames and tables of `vm/micom.py`, `tests/test_medianav_mali.py` the snapshots
of `vm/mali_dump.py`, `tests/test_medianav_libvirt.py` the domain, `tests/test_medianav_gltest.py` `gltest.exe` under
`tools/cerun.py` with emulated GL libraries (missing library or export, each EGL step from `eglInitialize` to
`eglMakeCurrent`, no 5-6-5 config with a depth buffer, overlay refused, shader compile and program link, GL error after a scene, failed
swap, hold mode and its message queue ending), and `tests/test_medianav_mali.py` also builds
`tests/medianav_host/mali_pp_test.c` with AddressSanitizer against `vm/mali_pp.c` and `vm/mali_fs.c` (tiles written
where the render list puts them, unknown command, unmapped list or target, write-back units left out, a quad blended
at half alpha over the clear colour with each pixel of a shared edge, slanted or flat, drawn once in either winding,
a flat and a textured quad (vec2 or vec4 coordinates, with or without the multisample bits), depth tests `LEQUAL` and `ALWAYS` with and without writes, against the clear depth and its low 24 bits, depths beyond the near and far planes, each refused render state word, polygon list errors, unmapped vertices, degenerate triangles, more
render states than the job's cache holds, polygon lists continued through links, a chunk without end, an unmapped
link, chunks linked in a loop), `tests/medianav_host/mali_fs_test.c` against `vm/mali_fs.c` (16-bit
floats, texel order and clamping, 5-6-5 texels, linear filtering between texel centres, at the edges and for NaN, shaders written field by field, every refused field and table) and
`tests/medianav_host/mali_gp_test.c` against `vm/mali_gp.c` (each operation and source of the shader interpreter on
instructions written field by field, refused instructions, a VS list of two draws, its state and stream errors) and
`tests/medianav_host/mali_plbu_test.c` against `vm/mali_plbu.c` (triangles, strip and indexed draws binned into
their blocks, viewport clipping, triangles outside or not finite, a full block continued in the heap, a second
draw into a nearly full block, a heap of one chunk, with no room, ending before its start, absent, off 8 bytes or
unmapped, each refused draw and list error).
