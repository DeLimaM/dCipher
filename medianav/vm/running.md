# Running the virtual unit

```mermaid
sequenceDiagram
    actor U as User
    participant B as build.sh
    participant E as make_emmc.py
    participant Q as Virtual unit
    U->>B: once: QEMU 8.2.2 source tree
    B->>B: machine added, patches, build
    U->>E: folder of files
    E-->>U: emmc.img
    U->>Q: kernel, emmc.img
    Q-->>U: launcher in about 15 s, then the home screen
```

```sh
vm/build.sh                                  # source and build in ~/.cache/voiture-ecu/qemu-{src,build}
python3 -I vm/make_emmc.py FOLDER emmc.img   # volumes of the unit's sizes, or --sizes
qemu-system-mipsel -M medianav,micom=on,mali=on -kernel nk.flat \
    -icount shift=1,align=off,sleep=off -display none -nic none \
    -monitor stdio -serial null -serial null -serial file:uart2.txt \
    -drive if=none,id=emmc,format=raw,file=emmc.img,snapshot=on
```

| Option | Effect |
|---|---|
| `-kernel nk.flat` | The unit's `NK.BIN`, unfolded for `0x80100000` |
| `-icount ...` | Needed: every boot is the same. Without it, the boot depends on the laptop's load |
| `snapshot=on` | The image stays as it was |
| `micom=on`, `micom-table=FILE` | [MICOM](micom.md): needed for the home screen |
| `mali=on`, `mali-dump=DIR` | [GPU](gpu.md) |
| `-d unimp -D unimp.log` | Every access to a part not modelled, with the guest's address |

## Looking and touching

| Way | How |
|---|---|
| Live | `-display vnc=127.0.0.1:1`, then a VNC viewer on port 5901: a click is a touch |
| Screenshot | `screendump screen.png -f png` on the monitor |
| Files written | Without `snapshot=on`: `mtype -i emmc.img@@1048576 ::/PATH` |

The arrow seen over VNC is drawn by the viewer; the unit has no pointer.
