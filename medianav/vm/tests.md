# Tests of the virtual unit

`tests/test_medianav_vm.py`, in `make check-medianav`. Skipped when QEMU, the kernel or a program is missing.

```mermaid
sequenceDiagram
    participant T as Test
    participant V as Virtual unit
    participant H as Record on the key
    T->>V: boots, home screen
    T->>V: key plugged in, dash.exe
    loop while it runs
        T->>H: next record
    end
    T->>V: taps: tile, tabs, home
    V-->>T: screenshots
    T->>V: key pulled out
    V-->>T: log of the dashboard
```

| Subject | Checked |
|---|---|
| Boot | Launcher started, screen size, touch, audio, USB |
| Dashboard | Opened from its tile with GDI, then with the GPU beside the navigation; opened before the navigation; key pulled out and back; [board's key](../key/laptop.md) |
| GPU | First frame of the navigation to the bit; [scenes](gltest.md) equal to the expected pictures |
| eMMC, MICOM | Large file written and read back; answers, home screen reached |

## Where it looks

By default under `~/.cache/voiture-ecu/`; each can be changed:

| Variable | Names |
|---|---|
| `MEDIANAV_QEMU`, `MEDIANAV_KERNEL` | Emulator, kernel |
| `MEDIANAV_UNIT_EMMC` | Image with the unit's own files: home screen, navigation |
| `MEDIANAV_DASH`, `MEDIANAV_HELLO`, `MEDIANAV_GLTEST`, `MEDIANAV_DISKTEST`, `MEDIANAV_MICOMTEST` | Programs |
| `MEDIANAV_LIMA_DISASM` | [Shader disassembler](gpu-dump.md) |

The GPU stages also have their own tests on the laptop (`tests/medianav_host/mali_*_test.c`), and `gltest.exe` runs in
[cerun](../docs/cerun.md) with libraries that fail.
