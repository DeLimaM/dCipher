"""Libvirt domain for the MediaNav machine, so that virt-manager can start it and show its LCD.

    python3 -I medianav/vm/libvirt_domain.py [--image IMG] [--name NAME] [--print]

The domain lives in the user's libvirt session (qemu:///session): QEMU then runs as the user and reads the
kernel, the eMMC image and the emulator from ~/.cache. Without --print, the domain is defined (or redefined) with
virsh, keeping the UUID of a domain of the same name. Libvirt has no element for -icount, for a drive the
machine looks up by id nor for the machine's own options, so these and the UARTs go through <qemu:commandline>; QEMU
merges that second -machine with the one libvirt writes. The MICOM responder is on, so that MicomManager.exe gets its
answers and starts AppMain; its table (written next to the UART files when the domain is defined) sets the code
flag of the boot frame, without which MicomManager arms its anti-theft timer and locks the unit after a minute.
The Mali-200 GPU is on, so that nngnavi.exe gets past eglInitialize and the navigation renders.
The eMMC is always opened with snapshot=on: the guest never writes to the image. UART1 (the MICOM link) and UART2
(the debug trace) are written to files in the work folder.
"""

import argparse
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

CONNECT = "qemu:///session"
QEMU_NS = "http://libvirt.org/schemas/domain/qemu/1.0"
CACHE = Path.home() / ".cache" / "voiture-ecu"
EMULATOR = CACHE / "qemu-build" / "qemu-system-mipsel"
WORK = CACHE / "medianav-vm"
KERNEL = WORK / "nk528.flat"
IMAGE = WORK / "emmc-528.img"
RAM_MIB = 256
ICOUNT = "shift=1,align=off,sleep=off"
TABLE = "micom-table.txt"
# Boot flags as MicomManager.exe prints them: bit 0 factory, bit 2 code, bit 4 power state.
TABLE_TEXT = "# Code flag set: MicomManager.exe arms no anti-theft timer, AppMain shows its home screen.\nboot 0004\n"


def qemu_args(image, work):
    """Arguments libvirt cannot express: deterministic clock, MICOM responder and its table, GPU, eMMC drive, the
    three UARTs in order."""
    return [
        "-icount",
        ICOUNT,
        "-machine",
        f"micom=on,micom-table={work / TABLE},mali=on",
        "-drive",
        f"if=none,id=emmc,format=raw,file={image},snapshot=on",
        "-serial",
        "null",
        "-serial",
        f"file:{work / 'virt-uart1.bin'}",
        "-serial",
        f"file:{work / 'virt-uart2.txt'}",
    ]


def domain_xml(name, image, emulator=EMULATOR, kernel=KERNEL, work=WORK, uuid=None):
    """Domain definition: TCG, the medianav machine, the flat kernel, a VNC view of the LCD, no other device."""
    ET.register_namespace("qemu", QEMU_NS)
    domain = ET.Element("domain", type="qemu")
    ET.SubElement(domain, "name").text = name
    if uuid:
        ET.SubElement(domain, "uuid").text = uuid
    ET.SubElement(domain, "title").text = "MediaNav 5.2.8 (Au1300, Windows CE 6)"
    ET.SubElement(domain, "memory", unit="MiB").text = str(RAM_MIB)
    ET.SubElement(domain, "vcpu").text = "1"
    os_el = ET.SubElement(domain, "os")
    ET.SubElement(os_el, "type", arch="mipsel", machine="medianav").text = "hvm"
    ET.SubElement(os_el, "kernel").text = str(kernel)
    for event, action in (("on_poweroff", "destroy"), ("on_reboot", "destroy"), ("on_crash", "destroy")):
        ET.SubElement(domain, event).text = action
    devices = ET.SubElement(domain, "devices")
    ET.SubElement(devices, "emulator").text = str(emulator)
    graphics = ET.SubElement(devices, "graphics", type="vnc", autoport="yes")
    ET.SubElement(graphics, "listen", type="address", address="127.0.0.1")
    video = ET.SubElement(devices, "video")
    ET.SubElement(video, "model", type="none")
    # Without this, libvirt adds a default USB controller, which needs a PCI bus the machine does not have.
    ET.SubElement(devices, "controller", type="usb", model="none")
    ET.SubElement(devices, "memballoon", model="none")
    commandline = ET.SubElement(domain, f"{{{QEMU_NS}}}commandline")
    for arg in qemu_args(image, work):
        ET.SubElement(commandline, f"{{{QEMU_NS}}}arg", value=arg)
    ET.indent(domain)
    return ET.tostring(domain, encoding="unicode") + "\n"


def missing(paths):
    """Paths among those given that do not exist."""
    return [str(path) for path in paths if not Path(path).exists()]


def existing_uuid(name, run=subprocess.run):
    """UUID of the session domain of that name, None when there is none."""
    result = run(["virsh", "-c", CONNECT, "domuuid", name], capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def define(xml, run=subprocess.run):
    """Define the domain in the session; with the UUID of an existing domain, virsh replaces it."""
    return run(["virsh", "-c", CONNECT, "define", "/dev/stdin"], input=xml, text=True, check=True)


def main(argv=None, run=subprocess.run):
    """Print or define the domain; 1 when the emulator, the kernel or the image is missing."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--image", type=Path, default=IMAGE, help="raw eMMC image (default: %(default)s)")
    parser.add_argument("--name", default="medianav", help="domain name (default: %(default)s)")
    parser.add_argument("--print", action="store_true", help="print the XML instead of defining the domain")
    args = parser.parse_args(argv)
    image = args.image.resolve()
    if args.print:
        sys.stdout.write(domain_xml(args.name, image, work=WORK))
        return 0
    absent = missing([EMULATOR, KERNEL, image])
    if absent:
        print("missing: " + ", ".join(absent), file=sys.stderr)
        return 1
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / TABLE).write_text(TABLE_TEXT)
    define(domain_xml(args.name, image, work=WORK, uuid=existing_uuid(args.name, run=run)), run=run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
