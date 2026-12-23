# The virtual unit in virt-manager

```sh
python3 -I vm/libvirt_domain.py --image emmc.img   # defines `medianav` in qemu:///session
```

```mermaid
flowchart LR
    PY["libvirt_domain.py"] -->|"defines"| DOM["«artifact»<br/>domain medianav"]
    VM["virt-manager<br/>qemu:///session"] --> DOM --> Q["qemu-system-mipsel<br/>micom=on, mali=on"]
    Q --> LOGS["virt-uart1.bin,<br/>virt-uart2.txt"]
```

The domain has the options of [`running.md`](running.md), the screen over VNC, and a MICOM table with `boot 0004`. Its
files are in `~/.cache/voiture-ecu/medianav-vm/`. `--print` shows the XML instead.

## Two obstacles, once each

| Message | Cause | Answer |
|---|---|---|
| Emulator refused | AppArmor only lets libvirt run emulators of `/usr/bin` | A line in its local profile |
| `Host does not support domain type qemu with machine 'medianav'` | libvirt looked at the system's QEMU | A link earlier on the `PATH` |

```sh
echo "$HOME/.cache/voiture-ecu/qemu-build/qemu-system-mipsel PUx," | sudo tee -a /etc/apparmor.d/local/usr.sbin.libvirtd
sudo apparmor_parser -r /etc/apparmor.d/usr.sbin.libvirtd
ln -s "$HOME/.cache/voiture-ecu/qemu-build/qemu-system-mipsel" ~/.local/bin/qemu-system-mipsel
```

Reconnect virt-manager afterwards.
