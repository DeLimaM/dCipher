# Virtual MediaNav

A QEMU machine, `medianav`, that boots the unit's own Windows CE kernel and programs. The dashboard is tested in it
before going to the car.

```mermaid
flowchart TB
    subgraph QEMU["qemu-system-mipsel -M medianav"]
        direction LR
        CPU["«component»<br/>CPU, memory,<br/>interrupts, clocks"]
        IO["«component»<br/>eMMC, USB,<br/>audio, touch"]
        LCD["«component»<br/>screen<br/>800 x 480"]
        GPU["«component»<br/>Mali-200 GPU"]
        MICOM["«component»<br/>MICOM"]
    end
    NK["«artifact»<br/>kernel of the unit"] --> CPU
    EMMC["«artifact»<br/>image of its files"] --> IO
    KEY["«artifact»<br/>USB key"] --> IO
    LCD --> VNC["VNC, screenshots"]
```

The kernel and the files of the unit are not in this repository.

| Page | Subject |
|---|---|
| [`running.md`](running.md) | Building it, starting it, looking at it |
| [`virt-manager.md`](virt-manager.md) | Starting it from virt-manager |
| [`soc.md`](soc.md) | Parts of the Au1300 that are modelled |
| [`storage.md`](storage.md), [`usb.md`](usb.md) | eMMC, USB key |
| [`micom.md`](micom.md) | The unit's microcontroller |
| [`gpu.md`](gpu.md), [`gpu-dump.md`](gpu-dump.md) | The GPU; looking at one of its jobs |
| [`gltest.md`](gltest.md) | Test scenes for the GPU |
| [`tests.md`](tests.md) | What the tests check |

| File | Role |
|---|---|
| `medianav.c` | The machine, built inside QEMU (GPL-2.0-or-later) |
| `mali_gp.c`, `mali_plbu.c`, `mali_pp.c`, `mali_fs.c` | The GPU, one stage each |
| `micom.py`, `make_emmc.py`, `mali_dump.py` | Tables and captures of the MICOM; eMMC images; GPU jobs |
| `libvirt_domain.py`, `build.sh`, `build_lima_disasm.sh` | virt-manager; builds |
| `qemu-*.patch` | Changes made to QEMU itself |
