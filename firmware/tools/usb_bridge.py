#!/usr/bin/env python3
"""Gets the WiCAN's slcan bridge on the laptop's USB, and prints its serial port.

Every boot of dCipher's firmware serves the MediaNav key on the native USB (`firmware/standalone.md`); the bridge on
the USB-Serial-JTAG (reading the bus, flashing, provisioning) only comes after a vendor request on the key's control
endpoint. This script sends that request through usbfs, then waits for the bridge's port and prints it. A bridge
already there is printed at once.

No root needed: a request with the vendor type passes usbfs while the mass storage driver holds the key's interface
(`check_ctrlrecip` in the kernel's `drivers/usb/core/devio.c`); only the device node's permissions count, given by a
udev rule such as
    SUBSYSTEM=="usb", ATTR{idVendor}=="303a", ATTR{idProduct}=="4002", MODE="0660", GROUP="plugdev"

Usage: firmware/tools/usb_bridge.py [--timeout SECONDS]
Exit codes: 0 port printed, 1 failure (message on stderr), 2 no board on the USB.
"""

from __future__ import annotations

import argparse
import ctypes
import errno
import fcntl
import math
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

VID = 0x303A  # Espressif
KEY_PID = 0x4002  # the MediaNav key (medianav/key/usb_descriptors.c)
BRIDGE_PID = 0x1001  # the ESP32-S3's USB-Serial-JTAG
# The bridge request (firmware/components/tripcore/include/tripusb.h).
REQUEST_TYPE = 0x40
REQUEST_BRIDGE = 0x42
BRIDGE_VALUE = 0xDC1F
REQUEST_TIMEOUT_MS = 1000
POLL_S = 0.2
DEFAULT_TIMEOUT_S = 20.0  # the board closes its capture, then restarts and starts the bridge
FIND_GRACE_S = 3.0  # a board restarting (after esptool, or leaving the bridge) shows nothing for about a second
SETUP_GRACE_S = 2.0  # a bridge already there: only udev's setup of its node to wait for
SYS_USB = Path("/sys/bus/usb/devices")
SYS_TTY = Path("/sys/class/tty")
DEV_USB = Path("/dev/bus/usb")
DEV = Path("/dev")
# The board drops off the bus right after acknowledging: the request may end on a disconnection. A timeout is not
# one: the request was never acknowledged.
GONE = frozenset({errno.ENODEV, errno.ESHUTDOWN, errno.EPROTO})


class usbdevfs_ctrltransfer(ctypes.Structure):  # the kernel's name, linux/usbdevice_fs.h
    """`struct usbdevfs_ctrltransfer`."""

    _fields_ = (
        ("bRequestType", ctypes.c_uint8),
        ("bRequest", ctypes.c_uint8),
        ("wValue", ctypes.c_uint16),
        ("wIndex", ctypes.c_uint16),
        ("wLength", ctypes.c_uint16),
        ("timeout", ctypes.c_uint32),
        ("data", ctypes.c_void_p),
    )


# _IOWR('U', 0, struct usbdevfs_ctrltransfer)
USBDEVFS_CONTROL = (3 << 30) | (ctypes.sizeof(usbdevfs_ctrltransfer) << 16) | (ord("U") << 8) | 0


class BridgeError(Exception):
    """The bridge could not be had; the message says why."""


def _hex_attr(path: Path) -> int | None:
    try:
        return int(path.read_text().strip(), 16)
    except (OSError, ValueError):
        return None


def find_key(sys_usb: Path = SYS_USB, dev_usb: Path = DEV_USB) -> list[Path]:
    """Device nodes of the USB devices showing the key's identity (the WiCAN, or a Waveshare)."""
    nodes = []
    for device in sorted(sys_usb.glob("*")):
        if _hex_attr(device / "idVendor") != VID or _hex_attr(device / "idProduct") != KEY_PID:
            continue
        try:
            bus = int((device / "busnum").read_text())
            number = int((device / "devnum").read_text())
        except (OSError, ValueError):
            continue
        nodes.append(dev_usb / f"{bus:03d}" / f"{number:03d}")
    return nodes


def find_bridges(sys_tty: Path = SYS_TTY, dev: Path = DEV) -> list[str]:
    """Serial ports of the Espressif USB-Serial-JTAGs plugged in (the WiCAN's bridge, or another ESP32 board)."""
    ports = []
    for tty in sorted(sys_tty.glob("ttyACM*")):
        usb_device = tty / "device" / ".."
        if _hex_attr(usb_device / "idVendor") == VID and _hex_attr(usb_device / "idProduct") == BRIDGE_PID:
            ports.append(str(dev / tty.name))
    return ports


def usable(port: str) -> bool:
    """The port's device node exists with the user's access: udev may set it up after sysfs shows the tty."""
    return os.access(port, os.R_OK | os.W_OK)


def send_request(node: Path, ioctl: Callable[[int, int, object], object] = fcntl.ioctl) -> None:
    """Sends the bridge request to the device behind `node`. Raises BridgeError when the device refuses it."""
    transfer = usbdevfs_ctrltransfer(REQUEST_TYPE, REQUEST_BRIDGE, BRIDGE_VALUE, 0, 0, REQUEST_TIMEOUT_MS, None)
    try:
        fd = os.open(node, os.O_RDWR)
    except PermissionError as exc:
        raise BridgeError(f"{node}: no write access to the key's device node (udev rule: see --help)") from exc
    except OSError as exc:
        raise BridgeError(f"{node}: {exc.strerror}") from exc
    try:
        ioctl(fd, USBDEVFS_CONTROL, transfer)
    except OSError as exc:
        if exc.errno == errno.EPIPE:
            raise BridgeError(
                "the key refused the bridge request: a Waveshare, or a firmware without the bridge request"
            ) from exc
        if exc.errno not in GONE:
            raise BridgeError(f"bridge request: {exc.strerror}") from exc
    finally:
        os.close(fd)


def get_bridge(
    timeout_s: float = DEFAULT_TIMEOUT_S,
    *,
    finders: tuple[Callable[[], list[Path]], Callable[[], list[str]]] = (find_key, find_bridges),
    send: Callable[[Path], None] = send_request,
    ready: Callable[[str], bool] = usable,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """The bridge's port, asked of the key if needed. Raises BridgeError, or LookupError without a board.

    Refuses to guess: one board only, key or bridge, so that nothing is flashed to another ESP32 plugged in.
    """
    keys, bridges = finders
    found_by = clock() + FIND_GRACE_S
    while True:
        nodes, ports = keys(), bridges()
        if nodes or ports or clock() >= found_by:
            break
        sleep(POLL_S)
    if len(nodes) + len(ports) > 1:
        raise BridgeError(
            f"{len(nodes)} key(s) and {len(ports)} USB-Serial-JTAG port(s) plugged in: leave only the WiCAN"
        )
    if not nodes and not ports:
        raise LookupError("no WiCAN on the USB (neither the key 303a:4002 nor the bridge 303a:1001)")
    if nodes:
        send(nodes[0])
    deadline = clock() + (timeout_s if nodes else min(timeout_s, SETUP_GRACE_S))
    seen = ""
    while True:
        ports = bridges()
        if len(ports) > 1:
            raise BridgeError(f"{len(ports)} USB-Serial-JTAG ports appeared: leave only the WiCAN")
        if ports:
            seen = ports[0]
            if ready(seen):
                return seen
        if clock() >= deadline:
            break
        sleep(POLL_S)
    if seen:
        raise BridgeError(f"no read and write access to {seen} (the dialout group?)")
    raise BridgeError(f"the bridge did not appear within {timeout_s:g} s after the request")


def main(argv: list[str] | None = None) -> int:
    """Command line: prints the bridge's port on stdout."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="seconds to wait for the bridge")
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be a positive number of seconds")
    try:
        print(get_bridge(args.timeout))
    except LookupError as exc:
        print(f"usb_bridge: {exc.args[0]}", file=sys.stderr)
        return 2
    except BridgeError as exc:
        print(f"usb_bridge: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
