#!/usr/bin/env python3
"""Run a Windows CE MIPS executable in QEMU with its COREDLL imports served by Python, to check a build on the laptop.

Usage: cerun.py program.exe [--tap X,Y | --timer | --messages LIST] [--scenes]
                [--module-path \\MD\\program.exe] [--file LOCAL=CE_PATH ...]

QEMU (machine malta, no network) executes the program's own code; every import is a breakpoint answered here
through QEMU's gdb port, then execution resumes at the caller. The processor stays in its reset state, where
kuseg is unmapped, so the image sits at its preferred base without a page table. This exercises what the
MediaNav loader and the compiler must agree on: PE headers and import tables, relocations, calling convention
(stack arguments, varargs) and callbacks into the window procedure. It says nothing about the unit's drivers.

The emulated API is the subset the programs use; calling anything else stops the run with an error. The model
also enforces the programs' rules: registry keys are opened with a zero access mask (CE does not support one),
nothing is written to the registry, files and folders are created only under the program's folder, and outside it
files are only opened, existing, for reading. The windows of the other programs (Conditions.scenes) can be
enumerated and read; showing, moving, destroying one or giving it the foreground stops the run, and no call that
sends a message to a window is emulated.

Libraries other than COREDLL (Conditions.libraries) are described by the test: LoadLibraryW finds them by name,
GetProcAddressW gives each export a breakpoint of its own, and a call to it returns the value or the result of the
function given for that export.
"""

from __future__ import annotations

import argparse
import contextlib
import ntpath
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

STUB_BASE = 0x00200000  # one 8-byte trap per import
LIBRARY_STUB_BASE = 0x00240000  # one 8-byte trap per export looked up with GetProcAddressW
LIBRARY_STUBS = 256
CURRENT_THREAD = 65  # GetCurrentThread() of CE, a constant
LIBRARY_ARGUMENTS = 10  # argument words read for a library export: a0-a3, then six from the stack
CALLBACK_RETURN = 0x00280000  # return address given to guest callbacks
EXIT_RETURN = 0x00280010  # return address of the entry point
STRING_AREA = 0x00300000  # command line and other strings handed to the guest
STACK_TOP = 0x00800000
EXCEPTION_VECTORS = (0xBFC00200, 0xBFC00380, 0xBFC00400, 0x80000000, 0x80000180)
BREAK = struct.pack("<I", 0x0000000D)
REG_V0, REG_A0, REG_SP, REG_RA, REG_BADVADDR, REG_CAUSE, REG_PC = 2, 4, 29, 31, 35, 36, 37
SCREEN = (800, 480)

HEAP_BASE = 0x00900000  # VirtualAlloc blocks
WM_DESTROY, WM_PAINT, WM_QUIT, WM_TIMER, WM_LBUTTONDOWN = 0x0002, 0x000F, 0x0012, 0x0113, 0x0201
GENERIC_WRITE_HANDLE_BASE = 0x100
INVALID_HANDLE = 0xFFFFFFFF
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
CREATE_ALWAYS, OPEN_EXISTING, OPEN_ALWAYS = 2, 3, 4
FILE_ATTRIBUTE_DIRECTORY, FILE_ATTRIBUTE_NORMAL = 0x10, 0x80
FILE_FLAG_NO_BUFFERING = 0x20000000
SECTOR = 512
HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE = 0x80000001, 0x80000002
REG_SZ, REG_DWORD, REG_MULTI_SZ = 1, 4, 7
ERROR_FILE_NOT_FOUND, ERROR_NO_MORE_FILES, ERROR_INVALID_PARAMETER = 2, 18, 87
ERROR_MOD_NOT_FOUND, ERROR_PROC_NOT_FOUND = 126, 127
ERROR_SHARING_VIOLATION, ERROR_DISK_FULL, ERROR_ALREADY_EXISTS = 32, 112, 183
DISK_FREE, DISK_TOTAL = 3 << 30, 7 << 30  # GetDiskFreeSpaceExW: model values, above 4 GiB on purpose
ERROR_MORE_DATA, ERROR_NO_MORE_ITEMS = 234, 259
VERSION = (6, 0, 0, 3)  # CE 6.0 (WINCE600 in the kernel), VER_PLATFORM_WIN32_CE; build number: model value
DEVICE_CAPS = {8: 800, 10: 480, 12: 16}  # HORZRES, VERTRES, BITSPIXEL; the depth is a model value
WS_VISIBLE, WS_POPUP, WS_EX_TOPMOST, WS_EX_NOACTIVATE = 0x10000000, 0x80000000, 0x00000008, 0x08000000
SW_HIDE, SW_SHOWNA = 0, 8
SWP_NOSIZE, SWP_NOMOVE = 1, 2
GW_HWNDNEXT, GW_CHILD = 2, 5
GWL_STYLE, GWL_EXSTYLE = 0xFFFFFFF0, 0xFFFFFFEC  # -16 and -20 as argument words
ERROR_NOT_ENOUGH_MEMORY, ERROR_INVALID_WINDOW_HANDLE = 8, 1400
CLR_INVALID = 0xFFFFFFFF
OWN_COLOUR = 0x00FF00FF  # what GetPixel reads on the program's own visible windows: magenta
OWN_PROCESS = 0x05E00002  # process identifier of the program: model value
MEMORY_DC = 0xD2


@dataclass
class Key:
    """A registry key of the emulated registry: values (name, type, data) and subkeys, in enumeration order."""

    values: list[tuple[str, int, bytes]] = field(default_factory=list)
    keys: dict[str, Key] = field(default_factory=dict)


def sz(text: str) -> bytes:
    """REG_SZ data with its terminating NUL."""
    return (text + "\0").encode("utf-16-le")


def default_registry() -> dict[int, Key]:
    """A small registry shaped like the unit's (driver keys, a multi-string, a binary value)."""
    driver = [
        ("Key", REG_SZ, sz("Drivers\\USB\\ClientDrivers\\Mass_Storage_Class")),
        ("Name", REG_SZ, sz("DSK1:")),
        ("Hnd", REG_DWORD, struct.pack("<I", 0x1234)),
    ]
    active = Key(keys={"01": Key(values=driver)})
    profile = Key(
        values=[
            ("Name", REG_SZ, sz('USB "MD"')),
            ("EnableWriteBack", REG_DWORD, struct.pack("<I", 1)),
            ("Dlls", REG_MULTI_SZ, "fatfsd.dll\0fsdmgr.dll\0\0".encode("utf-16-le")),
            ("", 3, bytes(range(4))),
        ]
    )
    machine = Key(keys={"Drivers": Key(keys={"Active": active}), "System": Key(keys={"USBProfile": profile})})
    return {HKEY_LOCAL_MACHINE: machine, HKEY_CURRENT_USER: Key(values=[("Locale", REG_DWORD, b"\x0c\x04\0\0")])}


class RunError(Exception):
    """The guest did something the harness does not accept (fault, unknown import, endless run)."""


class Gdb:
    """Minimal gdb remote protocol client."""

    def __init__(self, path: Path) -> None:
        deadline = time.monotonic() + 10
        while True:
            try:
                self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self.sock.connect(str(path))
                break
            except (ConnectionRefusedError, FileNotFoundError):
                self.sock.close()
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.02)
        self.buffer = b""

    def _recv(self, timeout: float) -> bytes:
        self.sock.settimeout(timeout)
        while b"#" not in self.buffer or len(self.buffer) < self.buffer.index(b"#") + 3:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RunError("QEMU closed the gdb connection")
            self.buffer += chunk
        start = self.buffer.index(b"$")
        end = self.buffer.index(b"#", start)
        payload = self.buffer[start + 1 : end]
        self.buffer = self.buffer[end + 3 :]
        self.sock.sendall(b"+")
        return payload

    def command(self, text: str, timeout: float = 10) -> str:
        """Send a packet, return the reply payload."""
        data = text.encode()
        self.sock.sendall(b"$" + data + b"#" + b"%02x" % (sum(data) & 0xFF))
        return self._recv(timeout).decode()

    def reg(self, number: int) -> int:
        """Read a register (gdb MIPS numbering)."""
        return int.from_bytes(bytes.fromhex(self.command(f"p{number:x}")), "little")

    def set_reg(self, number: int, value: int) -> None:
        """Write a register."""
        self.command(f"P{number:x}={(value & 0xFFFFFFFF).to_bytes(4, 'little').hex()}")

    def read(self, address: int, size: int) -> bytes:
        """Read guest memory."""
        out = b""
        while len(out) < size:
            part = min(1024, size - len(out))
            out += bytes.fromhex(self.command(f"m{address + len(out):x},{part:x}"))
        return out

    def write(self, address: int, data: bytes) -> None:
        """Write guest memory."""
        for offset in range(0, len(data), 1024):
            part = data[offset : offset + 1024]
            if self.command(f"M{address + offset:x},{len(part):x}:{part.hex()}") != "OK":
                raise RunError(f"cannot write guest memory at 0x{address + offset:x}")


@dataclass
class LoadedImage:
    """Executable mapped from its PE headers."""

    base: int
    entry: int
    memory: bytes
    imports: dict[int, str]  # IAT slot address -> imported name


def load_pe(data: bytes) -> LoadedImage:
    """Map a PE the way the loader does: sections at their addresses, import names read from the lookup table."""
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe : pe + 4] != b"PE\0\0":
        raise RunError("not a PE file")
    machine, count = struct.unpack_from("<HH", data, pe + 4)
    if machine != 0x166:
        raise RunError(f"machine 0x{machine:x}, expected R4000")
    optional = pe + 24
    entry, base = struct.unpack_from("<I", data, optional + 16)[0], struct.unpack_from("<I", data, optional + 28)[0]
    image_size = struct.unpack_from("<I", data, optional + 56)[0]
    import_rva = struct.unpack_from("<I", data, optional + 96 + 8)[0]
    memory = bytearray(image_size)
    headers = optional + struct.unpack_from("<H", data, pe + 20)[0]
    for i in range(count):
        virtual_size, rva, raw_size, raw_ptr = struct.unpack_from("<IIII", data, headers + 40 * i + 8)
        size = min(virtual_size, raw_size)
        memory[rva : rva + size] = data[raw_ptr : raw_ptr + size]
    imports: dict[int, str] = {}
    descriptor = import_rva
    while import_rva:
        lookup, _, _, _, iat = struct.unpack_from("<5I", memory, descriptor)
        if not lookup and not iat:
            break
        slot = 0
        while entry_ := struct.unpack_from("<I", memory, lookup + 4 * slot)[0]:
            if entry_ & 0x80000000:
                raise RunError("import by ordinal is not emulated")
            end = memory.index(b"\0", entry_ + 2)
            imports[base + iat + 4 * slot] = memory[entry_ + 2 : end].decode()
            slot += 1
        descriptor += 20
    return LoadedImage(base, base + entry, bytes(memory), imports)


@dataclass
class Window:
    """A window created by the guest."""

    handle: int
    proc: int
    class_name: str
    title: str = ""
    style: int = 0
    extended: int = 0
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)  # left, top, right, bottom
    visible: bool = True
    process: int = OWN_PROCESS


@dataclass
class Foreign:
    """A window of another program."""

    handle: int
    class_name: str
    title: str = ""
    rect: tuple[int, int, int, int] = (0, 0, *SCREEN)
    process: int = 0x04A00002
    visible: bool = True
    style: int = WS_POPUP | WS_VISIBLE
    extended: int = 0
    children: list[Foreign] = field(default_factory=list)


@dataclass
class Scene:
    """What the other programs show: their top-level windows in Z order, the foreground one, the screen's colour."""

    windows: list[Foreign] = field(default_factory=list)
    foreground: int = 0
    colour: int = 0  # COLORREF read by GetPixel and copied by BitBlt
    pixels: dict[tuple[int, int], int] = field(default_factory=dict)  # COLORREF of given points, colour elsewhere
    over: bool = False  # its picture covers the program's windows that are not topmost (a screen opened above them)
    turns: int = 1  # number of EnumWindows calls the scene lasts; the last scene stays


@dataclass
class Report:
    """What the program did, for the tests and the console."""

    calls: list[str] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    files: dict[str, bytes] = field(default_factory=dict)  # files written by the program
    folders: list[str] = field(default_factory=list)  # folders created by the program
    deleted: list[str] = field(default_factory=list)  # files deleted by the program
    library_calls: list[tuple[str, list[int]]] = field(default_factory=list)  # export name, argument words
    escapes: list[tuple[int, bytes]] = field(default_factory=list)  # ExtEscape calls: escape code, input bytes
    timers: list[int] = field(default_factory=list)  # periods asked to SetTimer, in milliseconds
    priorities: list[int] = field(default_factory=list)  # asked to SetThreadPriority: CE's, 0 the highest, 3 normal
    exit_code: int | None = None
    waiting: bool = False  # the run ended with the program waiting for a message (Conditions.waits)


@dataclass
class Conditions:
    """Conditions of the emulated unit that the programs must cope with."""

    early: list[tuple[int, int, int]] = field(default_factory=list)  # messages returned by PeekMessageW, in order
    mutex_taken: bool = False  # CreateMutexW finds the mutex already created by another process
    huge: set[str] = field(default_factory=set)  # input files listed with a size of 4 GiB or more
    locked: set[str] = field(default_factory=set)  # input files that another program holds: opening fails
    write_limit: tuple[str, int] | None = None  # (folder, bytes): writes under it fail past that total, disk full
    scenes: list[Scene] = field(default_factory=list)  # windows of the other programs, one scene after the other
    foreground_refused: bool = False  # SetForegroundWindow fails
    no_pixels: bool = False  # GetPixel reads nothing from the screen
    no_dib: bool = False  # CreateDIBSection fails
    blit_fails: bool = False  # BitBlt fails
    key_pulled_after: int | None = None  # the program's own file answers that many times, then the key is gone
    # Input files replaced before the script message of that index (from 0) is delivered; None removes the file.
    changes: dict[int, dict[str, bytes | None]] = field(default_factory=dict)
    tick_step: int = 16  # milliseconds GetTickCount advances per call
    local_time: tuple[int, int, int, int, int, int] = (2026, 12, 3, 14, 32, 0)  # GetLocalTime: date and time
    waits: bool = False  # a program left waiting once the script is delivered ends the run instead of failing it
    # Scene in place from the script message of that index on (from 0), instead of the scenes that EnumWindows walks.
    scene_changes: dict[int, Scene] = field(default_factory=dict)
    window_limit: int | None = None  # CreateWindowExW fails once the program has created that many windows
    # What ExtEscape returns by escape code, 0 for the others: a number, or a function of the emulated system, the
    # address of the input data and the address of the output buffer.
    escapes: dict[int, int | Callable[[FakeCE, int, int], int]] = field(default_factory=dict)
    # Libraries that LoadLibraryW finds, by file name (any case), with their exports: what a call returns, or a
    # function of the emulated system and the call's argument words that returns it.
    libraries: dict[str, dict[str, int | Callable[[FakeCE, list[int]], int]]] = field(default_factory=dict)


class FakeCE:
    """The emulated part of COREDLL, plus the message queue of the program's windows.

    The script is queued once, when the first window is created. Its timer messages go to the window that set a
    timer, the others to the program's last created window that is visible (the one a tap would reach).
    """

    def __init__(
        self,
        gdb: Gdb,
        script: list[tuple[int, int, int]],
        module_path: str,
        inputs: dict[str, bytes] | None = None,
        registry: dict[int, Key] | None = None,
        conditions: Conditions | None = None,
    ) -> None:
        self.gdb = gdb
        self.conditions = conditions or Conditions()
        self.written = 0
        self.inputs = dict(inputs or {})
        self.registry: dict[int, Key] = default_registry() if registry is None else registry
        self.keys: dict[int, Key] = {}
        self.searches: dict[int, list[tuple[str, int, int]]] = {}
        self.modes: dict[int, tuple[int, int]] = {}  # file handle -> (access, flags)
        self.last_error = 0
        self.heap = HEAP_BASE
        self.script = list(script)
        self.module_path = module_path
        self.report = Report()
        self.module_checks = 0
        self.classes: dict[str, int] = {}
        self.windows: dict[int, Window] = {}
        self.queue: list[tuple[int | None, int, int, int]] = []
        self.scripted = False
        self.delivered = 0  # script messages delivered so far
        self.timer_window = 0
        self.front = 0  # window of the program that has the foreground, 0 when another program has it
        self.enumerations = 0
        self.created = 0  # windows created so far
        self.shown_scene: Scene | None = None  # set by Conditions.scene_changes
        self.dib = (0, 0)  # address and size of the bits of the DIB section
        self.quit = False
        self.handles: dict[int, str] = {}
        self.positions: dict[int, int] = {}
        self.next_handle = GENERIC_WRITE_HANDLE_BASE
        self.tick = 1000
        self.call_guest: Callable[[int, list[int]], int] = lambda address, args: 0
        self.add_stub: Callable[[str], int] = lambda name: 0
        self.loaded: dict[int, str] = {}  # library handle -> name as Conditions.libraries spells it

    # Memory helpers.
    def wide(self, address: int, limit: int = 1024) -> str:
        """Read a NUL-terminated UTF-16 string from guest memory."""
        if not address:
            return ""
        raw = b""
        while len(raw) < 2 * limit:
            chunk = self.gdb.read(address + len(raw), 64)
            raw += chunk
            for i in range(0, len(raw) - 1, 2):
                if raw[i : i + 2] == b"\0\0":
                    return raw[:i].decode("utf-16-le")
        raise RunError(f"unterminated string at 0x{address:x}")

    def u32(self, address: int) -> int:
        """Read a 32-bit word."""
        return struct.unpack("<I", self.gdb.read(address, 4))[0]

    def handle(self) -> int:
        """A fresh fake handle."""
        self.next_handle += 4
        return self.next_handle

    def put(self, data: bytes) -> int:
        """Copies bytes into guest memory taken from the heap; returns their address."""
        address = self.heap
        self.heap += (len(data) + 15) & ~15
        self.gdb.write(address, data)
        return address

    # API, one method per import: arguments are the guest's argument words.
    def RegisterClassW(self, args):
        cls = self.gdb.read(args[0], 40)
        proc, name = struct.unpack_from("<I", cls, 4)[0], self.wide(struct.unpack_from("<I", cls, 36)[0])
        self.classes[name] = proc
        return 0xC000 + len(self.classes)

    def CreateWindowExW(self, args):
        name = self.wide(args[1])
        limit = self.conditions.window_limit
        if name not in self.classes or (limit is not None and self.created >= limit):
            return 0
        self.created += 1
        left, top = (v - (1 << 32) if v & 0x80000000 else v for v in args[4:6])
        window = Window(
            self.handle(), self.classes[name], name, self.wide(args[2]), args[3], args[0],
            (left, top, left + args[6], top + args[7]), bool(args[3] & WS_VISIBLE),
        )  # fmt: skip
        self.windows[window.handle] = window
        if window.visible and not window.extended & WS_EX_NOACTIVATE:
            self.front = window.handle
        self.queue.insert(0, (window.handle, WM_PAINT, 0, 0))  # painted before the messages still waiting
        if not self.scripted:
            self.scripted = True
            for message, wparam, lparam in self.script:
                self.queue.append((None, message, wparam, lparam))
        return window.handle

    def own(self, handle: int, call: str) -> Window:
        """The program's window with this handle; acting on any other window is refused."""
        if handle not in self.windows:
            raise RunError(f"{call} on window 0x{handle:x}, which is not a window of the program")
        return self.windows[handle]

    def DestroyWindow(self, args):
        if self.find(args[0]) is None:
            return 0
        window = self.own(args[0], "DestroyWindow")
        del self.windows[window.handle]
        self.call_guest(window.proc, [window.handle, WM_DESTROY, 0, 0])
        return 1

    def _target(self, message: int) -> int:
        """Window that receives a message of the script, 0 if none can."""
        if message == WM_TIMER and self.timer_window in self.windows:
            return self.timer_window
        visible = [handle for handle, window in self.windows.items() if window.visible]
        return visible[-1] if visible else 0

    def GetMessageW(self, args):
        while not self.quit and self.queue:
            hwnd, message, wparam, lparam = self.queue.pop(0)
            if hwnd is None:
                self.shown_scene = self.conditions.scene_changes.get(self.delivered, self.shown_scene)
                for path, data in self.conditions.changes.get(self.delivered, {}).items():
                    if data is None:
                        self.inputs.pop(path, None)
                    else:
                        self.inputs[path] = data
                self.delivered += 1
                hwnd = self._target(message)
            if hwnd:
                self.gdb.write(args[0], struct.pack("<IIIIIii", hwnd, message, wparam, lparam, self.tick, 0, 0))
                return 0 if message == WM_QUIT else 1
        if not self.quit:
            if self.conditions.waits:
                self.report.waiting = True
                raise _Exited
            raise RunError("GetMessageW with an empty queue and no quit message: the program would wait")
        return 0

    # Windows: those of the program, and those of the other programs given by the scenes.
    def scene(self) -> Scene:
        """The scene in place: the last one Conditions.scene_changes set, or the one after the EnumWindows calls made so
        far."""
        if self.shown_scene is not None:
            return self.shown_scene
        turns = 0
        for scene in self.conditions.scenes:
            turns += scene.turns
            if self.enumerations <= turns:
                return scene
        return self.conditions.scenes[-1] if self.conditions.scenes else Scene()

    def tops(self) -> list[Window | Foreign]:
        """Top-level windows in Z order: the program's topmost ones, its other ones, then the other programs'."""
        own = list(reversed(self.windows.values()))
        ordered = sorted(own, key=lambda window: not window.extended & WS_EX_TOPMOST)
        return [*ordered, *self.scene().windows]

    def find(self, handle: int) -> Window | Foreign | None:
        """A top-level window or a child, by handle."""
        for window in self.tops():
            for candidate in (window, *(window.children if isinstance(window, Foreign) else ())):
                if candidate.handle == handle:
                    return candidate
        return None

    def SetTimer(self, args):
        self.timer_window = self.own(args[0], "SetTimer").handle
        self.report.timers.append(args[2])
        return 1

    def ShowWindow(self, args):
        window = self.own(args[0], "ShowWindow")
        was = window.visible
        window.visible = args[1] != SW_HIDE
        if not window.visible and self.front == window.handle:
            self.front = 0  # the foreground goes back to the other programs, and stays there
        if window.visible and args[1] != SW_SHOWNA and not window.extended & WS_EX_NOACTIVATE:
            self.front = window.handle
        return int(was)

    def SetForegroundWindow(self, args):
        window = self.own(args[0], "SetForegroundWindow")
        if self.conditions.foreground_refused:
            return 0
        self.front = window.handle
        return 1

    def SetWindowPos(self, args):
        window = self.own(args[0], "SetWindowPos")
        left, top, right, bottom = window.rect
        x, y = (v - (1 << 32) if v & 0x80000000 else v for v in args[2:4])
        if not args[6] & SWP_NOMOVE:
            left, top, right, bottom = x, y, x + right - left, y + bottom - top
        if not args[6] & SWP_NOSIZE:
            right, bottom = left + args[4], top + args[5]
        window.rect = (left, top, right, bottom)
        return 1

    def GetForegroundWindow(self, _args):
        return self.front if self.front in self.windows else self.scene().foreground

    def EnumWindows(self, args):
        self.enumerations += 1
        for window in self.tops():
            if not self.call_guest(args[0], [window.handle, args[1]]):
                break
        return 1

    def FindWindowW(self, args):
        class_name, title = self.wide(args[0]), self.wide(args[1])
        for window in self.tops():
            if (not args[0] or window.class_name == class_name) and (not args[1] or window.title == title):
                return window.handle
        return 0

    def GetWindow(self, args):
        window = self.find(args[0])
        if window is None:
            return self.fail(ERROR_INVALID_WINDOW_HANDLE)
        if args[1] == GW_CHILD:
            children = window.children if isinstance(window, Foreign) else []
            return children[0].handle if children else 0
        if args[1] != GW_HWNDNEXT:
            raise RunError(f"GetWindow command {args[1]} is not emulated")
        for siblings in (self.tops(), *(w.children for w in self.scene().windows)):
            if window in siblings:
                rest = siblings[siblings.index(window) + 1 :]
                return rest[0].handle if rest else 0
        raise AssertionError  # pragma: no cover - find() returned it from one of these lists

    def _text_out(self, handle: int, text: Callable[[Window | Foreign], str], buffer: int, room: int) -> int:
        window = self.find(handle)
        if window is None:
            return self.fail(ERROR_INVALID_WINDOW_HANDLE)
        cut = text(window)[: max(room - 1, 0)]
        if room:
            self.gdb.write(buffer, (cut + "\0").encode("utf-16-le"))
        return len(cut)

    def GetClassNameW(self, args):
        return self._text_out(args[0], lambda window: window.class_name, args[1], args[2])

    def GetWindowTextW(self, args):
        return self._text_out(args[0], lambda window: window.title, args[1], args[2])

    def GetWindowRect(self, args):
        window = self.find(args[0])
        if window is None:
            return self.fail(ERROR_INVALID_WINDOW_HANDLE)
        self.gdb.write(args[1], struct.pack("<4i", *window.rect))
        return 1

    def IsWindowVisible(self, args):
        window = self.find(args[0])
        return int(window is not None and window.visible)

    def GetWindowThreadProcessId(self, args):
        window = self.find(args[0])
        if window is None:
            return self.fail(ERROR_INVALID_WINDOW_HANDLE)
        if args[1]:
            self.gdb.write(args[1], struct.pack("<I", window.process))
        return window.process + 4  # thread identifier: model value

    def GetWindowLongW(self, args):
        window = self.find(args[0])
        if window is None:
            return self.fail(ERROR_INVALID_WINDOW_HANDLE)
        if args[1] not in (GWL_STYLE, GWL_EXSTYLE):
            raise RunError(f"GetWindowLongW index 0x{args[1]:x} is not emulated")
        style = window.style | WS_VISIBLE if window.visible else window.style & ~WS_VISIBLE
        return style if args[1] == GWL_STYLE else window.extended

    def WindowFromPoint(self, args):
        """The program's window that shows there, 0 for the screens of the other programs. The POINT comes by value."""
        x, y = args
        for window in self.tops():
            if not isinstance(window, Window):
                continue
            left, top, right, bottom = window.rect
            covered = self.scene().over and not window.extended & WS_EX_TOPMOST
            if window.visible and not covered and left <= x < right and top <= y < bottom:
                return window.handle
        return 0

    # Screen: one colour per scene, some points of their own; the program's visible windows read OWN_COLOUR.
    def GetPixel(self, args):
        x, y = args[1], args[2]
        if not (x < SCREEN[0] and y < SCREEN[1]) or self.conditions.no_pixels:
            return CLR_INVALID
        if self.WindowFromPoint([x, y]):
            return OWN_COLOUR
        return self.scene().pixels.get((x, y), self.scene().colour)

    def GetTextExtentExPointW(self, args):
        """Letters 10 pixels wide and 20 high."""
        self.gdb.write(args[6], struct.pack("<ii", 10 * args[2], 20))
        return 1

    def CreateDIBSection(self, args):
        if self.conditions.no_dib:
            return self.fail(ERROR_NOT_ENOUGH_MEMORY)
        size, width, height, _planes, depth = struct.unpack("<IiiHH", self.gdb.read(args[1], 16))
        if size != 40:
            raise RunError("CreateDIBSection: biSize is not the size of BITMAPINFOHEADER")
        bits = ((width * depth // 8 + 3) & ~3) * abs(height)
        self.dib = (self.VirtualAlloc([0, bits]), bits)
        self.gdb.write(args[3], struct.pack("<I", self.dib[0]))
        return 0xB2

    def BitBlt(self, args):
        if self.conditions.blit_fails:
            return self.fail(ERROR_INVALID_PARAMETER)
        if args[0] == MEMORY_DC and self.dib[0]:
            red, green, blue = (self.scene().colour >> shift & 0xFF for shift in (0, 8, 16))
            pixel = struct.pack("<H", (red >> 3) << 11 | (green >> 2) << 5 | blue >> 3)
            self.gdb.write(self.dib[0], pixel * (self.dib[1] // 2))
        return 1

    def DeleteFileW(self, args):
        path = self.wide(args[0])
        if not self._inside(path):
            raise RunError(f"file {path} deleted outside the program's folder")
        if self.content(path) is None:
            return self.fail(ERROR_FILE_NOT_FOUND)
        self.report.files.pop(path, None)
        self.inputs.pop(path, None)
        self.report.deleted.append(path)
        return 1

    def InvalidateRect(self, args):
        """Queues one WM_PAINT for the window, ahead of the script, unless one is already waiting."""
        window = self.own(args[0], "InvalidateRect")
        if (window.handle, WM_PAINT, 0, 0) not in self.queue:
            self.queue.insert(0, (window.handle, WM_PAINT, 0, 0))
        return 1

    def DispatchMessageW(self, args):
        hwnd, message, wparam, lparam = struct.unpack("<IIII", self.gdb.read(args[0], 16))
        window = self.windows.get(hwnd)
        return self.call_guest(window.proc, [hwnd, message, wparam, lparam]) if window else 0

    def PostQuitMessage(self, _args):
        self.quit = True
        return 0

    def BeginPaint(self, args):
        width, height = SCREEN
        self.gdb.write(args[1], struct.pack("<IIiiiiII", 0xDC, 1, 0, 0, width, height, 0, 0) + bytes(32))
        return 0xDC

    def DrawTextW(self, args):
        count = args[2] if args[2] < 0x80000000 else None
        text = self.wide(args[1])
        self.report.texts.append(text if count is None else text[:count])
        return 20

    def GetSystemMetrics(self, args):
        return SCREEN[args[0]] if args[0] in (0, 1) else 0

    def content(self, path: str) -> bytes | None:
        """A file's bytes: written by the program, else given as input."""
        return self.report.files.get(path, self.inputs.get(path))

    def fail(self, code: int, result: int = 0) -> int:
        """Set the last error and return the failure value."""
        self.last_error = code
        return result

    def _inside(self, path: str) -> bool:
        """Whether a path lies under the program's folder."""
        folder = ntpath.dirname(self.module_path) or "\\MD"
        return path.lower().startswith(folder.lower() + "\\")

    def CreateFileW(self, args):
        path, access, disposition, flags = self.wide(args[0]), args[1], args[4], args[5]
        if not self._inside(path) and (disposition != OPEN_EXISTING or access & GENERIC_WRITE):
            raise RunError(f"file {path} opened for writing or created outside the program's folder")
        if path in self.conditions.locked:
            return self.fail(ERROR_SHARING_VIOLATION, INVALID_HANDLE)
        existing = self.content(path)
        if disposition == OPEN_EXISTING:
            if existing is None:
                return self.fail(ERROR_FILE_NOT_FOUND, INVALID_HANDLE)
        else:
            # As Win32: success on an existing file still leaves ERROR_ALREADY_EXISTS, otherwise 0.
            self.last_error = 0 if existing is None else ERROR_ALREADY_EXISTS
            self.report.files[path] = existing if disposition == OPEN_ALWAYS and existing is not None else b""
        handle = self.handle()
        self.handles[handle] = path
        self.modes[handle] = (access, flags)
        self.positions[handle] = 0
        return handle

    def ReadFile(self, args):
        path = self.handles[args[0]]
        access, flags = self.modes[args[0]]
        if not access & GENERIC_READ:
            raise RunError(f"ReadFile on {path} opened without GENERIC_READ")
        position = self.positions[args[0]]
        if flags & FILE_FLAG_NO_BUFFERING and (position % SECTOR or args[2] % SECTOR):
            return self.fail(ERROR_INVALID_PARAMETER)
        data = (self.content(path) or b"")[position : position + args[2]]
        if data:
            self.gdb.write(args[1], data)
        self.positions[args[0]] = position + len(data)
        if args[3]:
            self.gdb.write(args[3], struct.pack("<I", len(data)))
        return 1

    def GetFileSize(self, args):
        if args[1]:
            self.gdb.write(args[1], bytes(4))
        return len(self.content(self.handles[args[0]]) or b"")

    def WriteFile(self, args):
        path = self.handles[args[0]]
        if not self.modes[args[0]][0] & GENERIC_WRITE:
            raise RunError(f"WriteFile on {path} opened without GENERIC_WRITE")
        data = self.gdb.read(args[1], args[2]) if args[2] else b""
        if self.conditions.write_limit and path.startswith(self.conditions.write_limit[0] + "\\"):
            if self.written + len(data) > self.conditions.write_limit[1]:
                return self.fail(ERROR_DISK_FULL)
            self.written += len(data)
        content = self.report.files[path]
        position = self.positions[args[0]]
        self.report.files[path] = content[:position] + data + content[position + len(data) :]
        self.positions[args[0]] = position + len(data)
        if args[3]:
            self.gdb.write(args[3], struct.pack("<I", len(data)))
        return 1

    def SetFilePointer(self, args):
        path = self.handles[args[0]]
        size = len(self.content(path) or b"")
        origin = {0: 0, 1: self.positions[args[0]], 2: size}[args[3]]
        offset = args[1] - (1 << 32) if args[1] & 0x80000000 else args[1]
        self.positions[args[0]] = origin + offset
        return self.positions[args[0]]

    def CloseHandle(self, args):
        self.modes.pop(args[0], None)
        return 1 if self.handles.pop(args[0], None) is not None else 0

    def GetLastError(self, _args):
        return self.last_error

    # Folders: derived from the paths of the input and written files.
    def _listing(self, folder: str) -> list[tuple[str, int, int]]:
        entries: dict[str, tuple[str, int, int]] = {}
        prefix = folder + "\\"
        for path in [*self.inputs, *self.report.files, *(f + "\\" for f in self.report.folders)]:
            if not path.startswith(prefix) or path == prefix:
                continue
            rest = path[len(prefix) :]
            name, separator, _ = rest.partition("\\")
            if separator:
                entries[name] = (name, FILE_ATTRIBUTE_DIRECTORY, 0)
            else:
                size = len(self.content(path) or b"") + ((1 << 32) if path in self.conditions.huge else 0)
                entries[name] = (name, FILE_ATTRIBUTE_NORMAL, size)
        return list(entries.values())

    def _found(self, address: int, entry: tuple[str, int, int]) -> None:
        name, attributes, size = entry
        # CE layout: attributes, three FILETIME, size high and low, dwOID, then the name.
        record = struct.pack("<I24xIII", attributes, size >> 32, size & 0xFFFFFFFF, 0)
        self.gdb.write(address, record + (name + "\0").encode("utf-16-le"))

    def CreateDirectoryW(self, args):
        path = self.wide(args[0])
        if not self._inside(path):
            raise RunError(f"folder {path} created outside the program's folder")
        prefix = path + "\\"
        taken = path in self.report.folders or self.content(path) is not None
        if taken or any(p.startswith(prefix) for p in [*self.inputs, *self.report.files]):
            return self.fail(ERROR_ALREADY_EXISTS)
        self.report.folders.append(path)
        return 1

    def GetDiskFreeSpaceExW(self, args):
        for address, value in zip(args[1:4], (DISK_FREE, DISK_TOTAL, DISK_FREE), strict=True):
            if address:
                self.gdb.write(address, struct.pack("<Q", value))
        return 1

    def CreateMutexW(self, _args):
        # A new mutex leaves the last error as it was: only an existing one sets it.
        if self.conditions.mutex_taken:
            self.last_error = ERROR_ALREADY_EXISTS
        return self.handle()

    def SetLastError(self, args):
        self.last_error = args[0]
        return 0

    def GetFileAttributesW(self, args):
        path = self.wide(args[0])
        if path == self.module_path:
            self.module_checks += 1
            limit = self.conditions.key_pulled_after
            if limit is None or self.module_checks <= limit:
                return FILE_ATTRIBUTE_NORMAL
            return self.fail(ERROR_FILE_NOT_FOUND, INVALID_HANDLE)
        if path in self.report.folders or any(p.startswith(path + "\\") for p in [*self.inputs, *self.report.files]):
            return FILE_ATTRIBUTE_DIRECTORY
        if self.content(path) is not None:
            return FILE_ATTRIBUTE_NORMAL
        return self.fail(ERROR_FILE_NOT_FOUND, INVALID_HANDLE)

    def PeekMessageW(self, args):
        if self.quit:
            message, wparam, lparam = WM_QUIT, 0, 0
        elif not self.conditions.early or not self.windows:
            return 0
        else:
            message, wparam, lparam = self.conditions.early.pop(0)
        hwnd = next(iter(self.windows), 0)
        self.gdb.write(args[0], struct.pack("<IIIIIii", hwnd, message, wparam, lparam, self.tick, 0, 0))
        return 1

    def FindFirstFileW(self, args):
        pattern = self.wide(args[0])
        if not pattern.endswith("\\*"):
            raise RunError(f"FindFirstFileW pattern {pattern}: only FOLDER\\* is emulated")
        entries = self._listing(pattern[:-2])
        if not entries:
            return self.fail(ERROR_FILE_NOT_FOUND, INVALID_HANDLE)
        self._found(args[1], entries[0])
        handle = self.handle()
        self.searches[handle] = entries[1:]
        return handle

    def FindNextFileW(self, args):
        entries = self.searches[args[0]]
        if not entries:
            return self.fail(ERROR_NO_MORE_FILES)
        self._found(args[1], entries.pop(0))
        return 1

    def FindClose(self, args):
        return 1 if self.searches.pop(args[0], None) is not None else 0

    # Registry: read only.
    def _key(self, handle: int) -> Key:
        key = self.registry.get(handle) or self.keys.get(handle)
        if key is None:
            raise RunError(f"registry handle 0x{handle:x} is not open")
        return key

    def RegOpenKeyExW(self, args):
        if args[3]:
            raise RunError(f"RegOpenKeyExW access mask 0x{args[3]:x}: CE wants 0")
        key = self._key(args[0])
        for part in filter(None, self.wide(args[1]).split("\\")):
            if part not in key.keys:
                return ERROR_FILE_NOT_FOUND
            key = key.keys[part]
        handle = self.handle()
        self.keys[handle] = key
        self.gdb.write(args[4], struct.pack("<I", handle))
        return 0

    def _name_out(self, name: str, buffer: int, count_address: int) -> int:
        """Write a name if it fits in the capacity read at count_address (characters with the NUL)."""
        if len(name) + 1 > self.u32(count_address):
            return ERROR_MORE_DATA
        self.gdb.write(buffer, (name + "\0").encode("utf-16-le"))
        self.gdb.write(count_address, struct.pack("<I", len(name)))
        return 0

    def RegEnumKeyExW(self, args):
        names = list(self._key(args[0]).keys)
        if args[1] >= len(names):
            return ERROR_NO_MORE_ITEMS
        return self._name_out(names[args[1]], args[2], args[3])

    def RegEnumValueW(self, args):
        values = self._key(args[0]).values
        if args[1] >= len(values):
            return ERROR_NO_MORE_ITEMS
        name, kind, data = values[args[1]]
        if len(data) > self.u32(args[7]):
            self.gdb.write(args[7], struct.pack("<I", len(data)))
            return ERROR_MORE_DATA
        if status := self._name_out(name, args[2], args[3]):
            return status
        self.gdb.write(args[5], struct.pack("<I", kind))
        if data:
            self.gdb.write(args[6], data)
        self.gdb.write(args[7], struct.pack("<I", len(data)))
        return 0

    def RegCloseKey(self, args):
        return 0 if self.keys.pop(args[0], None) is not None else ERROR_INVALID_PARAMETER

    # System.
    def GetVersionExW(self, args):
        if self.u32(args[0]) != 276:
            return self.fail(ERROR_INVALID_PARAMETER)
        self.gdb.write(args[0] + 4, struct.pack("<4I", *VERSION))
        return 1

    def GlobalMemoryStatus(self, args):
        if self.u32(args[0]) != 32:
            raise RunError("GlobalMemoryStatus: dwLength is not the size of MEMORYSTATUS")
        mib = 1024 * 1024
        self.gdb.write(args[0] + 4, struct.pack("<7I", 40, 30 * mib, 18 * mib, 0, 0, 32 * mib, 31 * mib))
        return 0

    def GetDeviceCaps(self, args):
        return DEVICE_CAPS.get(args[1], 0)

    def ExtEscape(self, args):
        code, size, data = args[1], args[2], args[3]
        self.report.escapes.append((code, self.gdb.read(data, size) if size and data else b""))
        answer = self.conditions.escapes.get(code, 0)
        return answer(self, data, args[5]) if callable(answer) else answer

    def LoadLibraryW(self, args):
        wanted = self.wide(args[0]).lower()
        name = next((n for n in self.conditions.libraries if n.lower() == wanted), None)
        if name is None:
            return self.fail(ERROR_MOD_NOT_FOUND)
        handle = self.handle()
        self.loaded[handle] = name
        return handle

    def _library(self, handle: int, call: str) -> str:
        if handle not in self.loaded:
            raise RunError(f"{call} on 0x{handle:x}, not a library the program loaded")
        return self.loaded[handle]

    def GetProcAddressW(self, args):
        library = self._library(args[0], "GetProcAddressW")
        name = self.wide(args[1])
        if name not in self.conditions.libraries[library]:
            return self.fail(ERROR_PROC_NOT_FOUND)
        return self.add_stub(f"{library}!{name}")

    def FreeLibrary(self, args):
        self._library(args[0], "FreeLibrary")
        del self.loaded[args[0]]
        return 1

    def library_call(self, qualified: str, args: list[int]) -> int:
        """A call to an export found by GetProcAddressW (`qualified` is library!export)."""
        library, _, name = qualified.partition("!")
        self.report.library_calls.append((name, args))
        answer = self.conditions.libraries[library][name]
        return answer(self, args) & 0xFFFFFFFF if callable(answer) else answer

    def VirtualAlloc(self, args):
        address = self.heap
        self.heap += (args[1] + 0xFFFF) & ~0xFFFF
        return address

    def ExtTextOutW(self, args):
        self.report.texts.append(self.gdb.read(args[5], 2 * args[6]).decode("utf-16-le") if args[6] else "")
        return 1

    def GetModuleFileNameW(self, args):
        if args[0]:
            raise RunError(f"GetModuleFileNameW for module 0x{args[0]:x}: only NULL (the program) is emulated")
        text = self.module_path[: max(args[2] - 1, 0)]
        self.gdb.write(args[1], text.encode("utf-16-le") + b"\0\0")
        return len(text)

    def GetLocalTime(self, args):
        year, month, day, hour, minute, second = self.conditions.local_time
        self.gdb.write(args[0], struct.pack("<8H", year, month, 0, day, hour, minute, second, 0))
        return 0

    def GetTickCount(self, _args):
        self.tick += self.conditions.tick_step
        return self.tick

    def GetThreadTimes(self, args):
        """The program works for half of the time that goes by, all of it in the kernel."""
        for address in (args[1], args[2], args[4]):
            self.gdb.write(address, bytes(8))
        self.gdb.write(args[3], struct.pack("<Q", self.tick * 5000))
        return 1

    def SetThreadPriority(self, args):
        if args[0] != CURRENT_THREAD:
            raise RunError(f"SetThreadPriority on 0x{args[0]:x}: only the current thread is emulated")
        self.report.priorities.append(args[1])
        return 1

    def wsprintfW(self, args):
        fmt = self.wide(args[1])
        stack = iter(args[2:])
        out, i = [], 0
        while i < len(fmt):
            char = fmt[i]
            if char != "%":
                out.append(char)
                i += 1
                continue
            i += 1
            digits = ""
            while fmt[i].isdigit():  # zero flag and width
                digits += fmt[i]
                i += 1
            spec = fmt[i]
            i += 1
            if spec == "%":
                out.append("%")
                continue
            value = next(stack)
            if spec == "d":
                text = str(value - (1 << 32) if value & 0x80000000 else value)
            elif spec == "u":
                text = str(value)
            elif spec in "xX":
                text = format(value, spec)
            elif spec == "s":
                text = self.wide(value)
            elif spec == "c":
                text = chr(value & 0xFFFF)
            else:
                raise RunError(f"wsprintfW format %{spec} is not emulated")
            out.append(text.rjust(int(digits or 0), "0" if digits.startswith("0") else " "))
        text = "".join(out)
        self.gdb.write(args[0], text.encode("utf-16-le") + b"\0\0")
        return len(text)

    def memset(self, args):
        if args[2]:
            self.gdb.write(args[0], bytes([args[1] & 0xFF]) * args[2])
        return args[0]

    def memcpy(self, args):
        if args[2]:
            self.gdb.write(args[0], self.gdb.read(args[1], args[2]))
        return args[0]

    def ExitThread(self, args):
        self.report.exit_code = args[0]
        return 0


# Calls whose result does not matter to the programs: (number of arguments, return value).
NEUTRAL = {
    "UpdateWindow": (1, 1),
    "TranslateMessage": (1, 0),
    "DefWindowProcW": (4, 0),
    "KillTimer": (2, 1),
    "EndPaint": (2, 1),
    "FillRect": (3, 1),
    "CreateSolidBrush": (1, 0xB0),
    "CreateFontIndirectW": (1, 0xF0),
    "SelectObject": (2, 0xF1),
    "DeleteObject": (1, 1),
    "SetTextColor": (2, 0),
    "SetBkMode": (2, 1),
    "SetTextAlign": (2, 0),
    "IntersectClipRect": (5, 2),
    "SelectClipRgn": (2, 1),
    "FlushFileBuffers": (1, 1),
    "GetDC": (1, 0xD1),
    "ReleaseDC": (2, 1),
    "VirtualFree": (3, 1),
    "CreateCompatibleDC": (1, 0xD2),
    "CreateCompatibleBitmap": (3, 0xB1),
    "DeleteDC": (1, 1),
    "CreatePen": (3, 0xB2),
    "GetStockObject": (1, 0xB3),
    "Ellipse": (5, 1),
    "Polygon": (3, 1),
    "Polyline": (3, 1),
    "MoveToEx": (4, 1),
    "LineTo": (3, 1),
}
# Number of argument words read for the emulated calls (wsprintfW: format plus up to 16 values).
ARGUMENTS = {
    "RegisterClassW": 1,
    "CreateWindowExW": 12,
    "DestroyWindow": 1,
    "InvalidateRect": 3,
    "GetMessageW": 4,
    "DispatchMessageW": 1,
    "PostQuitMessage": 1,
    "BeginPaint": 2,
    "DrawTextW": 5,
    "GetSystemMetrics": 1,
    "CreateFileW": 7,
    "WriteFile": 5,
    "SetFilePointer": 4,
    "CloseHandle": 1,
    "GetModuleFileNameW": 3,
    "GetTickCount": 0,
    "GetLocalTime": 1,
    "GetThreadTimes": 5,
    "SetThreadPriority": 2,
    "wsprintfW": 18,
    "memset": 3,
    "memcpy": 3,
    "ExitThread": 1,
    "ReadFile": 5,
    "GetFileSize": 2,
    "GetLastError": 0,
    "FindFirstFileW": 2,
    "FindNextFileW": 2,
    "FindClose": 1,
    "RegOpenKeyExW": 5,
    "RegEnumKeyExW": 8,
    "RegEnumValueW": 8,
    "RegCloseKey": 1,
    "GetVersionExW": 1,
    "GlobalMemoryStatus": 1,
    "GetDeviceCaps": 2,
    "ExtEscape": 6,
    "VirtualAlloc": 4,
    "ExtTextOutW": 8,
    "CreateDirectoryW": 2,
    "GetDiskFreeSpaceExW": 4,
    "CreateMutexW": 3,
    "PeekMessageW": 5,
    "SetLastError": 1,
    "GetFileAttributesW": 1,
    "SetTimer": 4,
    "ShowWindow": 2,
    "SetForegroundWindow": 1,
    "SetWindowPos": 7,
    "GetForegroundWindow": 0,
    "EnumWindows": 2,
    "FindWindowW": 2,
    "GetWindow": 2,
    "GetClassNameW": 3,
    "GetWindowTextW": 3,
    "GetWindowRect": 2,
    "IsWindowVisible": 1,
    "GetWindowThreadProcessId": 2,
    "GetWindowLongW": 2,
    "GetPixel": 3,
    "WindowFromPoint": 2,
    "GetTextExtentExPointW": 7,
    "CreateDIBSection": 6,
    "BitBlt": 9,
    "DeleteFileW": 1,
    "LoadLibraryW": 1,
    "GetProcAddressW": 2,
    "FreeLibrary": 1,
}


class Machine:
    """QEMU running one program."""

    def __init__(self, image: LoadedImage, fake_factory: Callable[[Gdb], FakeCE], budget: int = 60000) -> None:
        qemu = shutil.which("qemu-system-mipsel")
        if not qemu:
            raise RunError("qemu-system-mipsel is not installed")
        # A socket of its own, so that several runs at a time each reach their own QEMU.
        self.folder = tempfile.TemporaryDirectory(prefix="cerun-")
        path = Path(self.folder.name) / "gdb"
        self.process = subprocess.Popen(
            [qemu, "-M", "malta", "-cpu", "24Kf", "-m", "64", "-display", "none", "-monitor", "none",
             "-serial", "none", "-nic", "none", "-gdb", f"unix:{path},server=on,wait=off", "-S"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )  # fmt: skip
        self.gdb = Gdb(path)
        self.image = image
        self.fake = fake_factory(self.gdb)
        self.fake.call_guest = self.call
        self.fake.add_stub = self.add_stub
        self.budget = budget
        self.stubs: dict[int, str] = {}

    def close(self) -> None:
        """Stop QEMU."""
        with contextlib.suppress(OSError):
            self.gdb.sock.close()
        self.process.kill()
        self.process.wait()
        self.folder.cleanup()

    def _prepare(self) -> None:
        gdb, image = self.gdb, self.image
        gdb.command("?")
        memory = bytearray(image.memory)
        for index, (slot, name) in enumerate(sorted(image.imports.items())):
            stub = STUB_BASE + 8 * index
            self.stubs[stub] = name
            struct.pack_into("<I", memory, slot - image.base, stub)
        gdb.write(image.base, bytes(memory))
        gdb.write(STUB_BASE, BREAK * 2 * max(len(self.stubs), 1))
        gdb.write(LIBRARY_STUB_BASE, BREAK * 2 * LIBRARY_STUBS)
        gdb.write(CALLBACK_RETURN, BREAK * 8)
        gdb.write(STRING_AREA, b"\0\0")
        for address in [*self.stubs, CALLBACK_RETURN, EXIT_RETURN, *EXCEPTION_VECTORS]:
            if gdb.command(f"Z0,{address:x},4") != "OK":
                raise RunError(f"cannot set a breakpoint at 0x{address:x}")

    def add_stub(self, name: str) -> int:
        """Breakpoint standing for a library export, the same one for every lookup of that export."""
        for address, known in self.stubs.items():
            if known == name:
                return address
        count = sum(1 for address in self.stubs if address >= LIBRARY_STUB_BASE)
        if count == LIBRARY_STUBS:
            raise RunError("too many library exports looked up")
        address = LIBRARY_STUB_BASE + 8 * count
        if self.gdb.command(f"Z0,{address:x},4") != "OK":
            raise RunError(f"cannot set a breakpoint at 0x{address:x}")
        self.stubs[address] = name
        return address

    def _arguments(self, count: int) -> list[int]:
        values = [self.gdb.reg(REG_A0 + i) for i in range(min(count, 4))]
        if count > 4:
            stack = self.gdb.read(self.gdb.reg(REG_SP) + 16, 4 * (count - 4))
            values += list(struct.unpack(f"<{count - 4}I", stack))
        return values

    def _serve(self, name: str) -> None:
        return_address = self.gdb.reg(REG_RA)
        stack = self.gdb.reg(REG_SP)
        self.fake.report.calls.append(name.partition("!")[2] or name)
        if "!" in name:
            result = self.fake.library_call(name, self._arguments(LIBRARY_ARGUMENTS))
        elif name in NEUTRAL:
            result = NEUTRAL[name][1]
        elif name in ARGUMENTS:
            result = getattr(self.fake, name)(self._arguments(ARGUMENTS[name]))
        else:
            raise RunError(f"import {name} is not emulated")
        self.gdb.set_reg(REG_SP, stack)
        self.gdb.set_reg(REG_V0, result)
        self.gdb.set_reg(REG_PC, return_address)

    def _run_until(self, stop: int) -> None:
        while True:
            self.budget -= 1
            if self.budget < 0:
                raise RunError("too many steps: the program does not finish")
            reply = self.gdb.command("c", timeout=20)
            if not reply.startswith(("S", "T")):
                raise RunError(f"unexpected stop reply {reply}")
            pc = self.gdb.reg(REG_PC)
            if pc == stop:
                return
            if pc in self.stubs:
                self._serve(self.stubs[pc])
                if self.stubs[pc] == "ExitThread":
                    raise _Exited
            elif pc in (CALLBACK_RETURN, EXIT_RETURN):
                raise RunError(f"unexpected return to 0x{pc:x}")
            else:
                cause, bad = self.gdb.reg(REG_CAUSE), self.gdb.reg(REG_BADVADDR)
                raise RunError(f"guest exception at vector 0x{pc:x}: cause 0x{cause:x}, bad address 0x{bad:x}")

    def call(self, address: int, args: list[int]) -> int:
        """Call a guest function (callback) from inside an emulated import, return its result."""
        saved = {n: self.gdb.reg(n) for n in (REG_SP, REG_RA, REG_PC)}
        frame = (saved[REG_SP] - 64) & ~7
        for i, value in enumerate(args[:4]):
            self.gdb.set_reg(REG_A0 + i, value)
        if len(args) > 4:
            self.gdb.write(frame + 16, struct.pack(f"<{len(args) - 4}I", *args[4:]))
        self.gdb.set_reg(REG_SP, frame)
        self.gdb.set_reg(REG_RA, CALLBACK_RETURN)
        self.gdb.set_reg(REG_PC, address)
        self._run_until(CALLBACK_RETURN)
        result = self.gdb.reg(REG_V0)
        for number, value in saved.items():
            self.gdb.set_reg(number, value)
        return result

    def run(self, command_line: str = "") -> Report:
        """Start at the entry point with the WinMain arguments, as the CE loader does."""
        self._prepare()
        self.gdb.write(STRING_AREA, command_line.encode("utf-16-le") + b"\0\0")
        for number, value in ((4, self.image.base), (5, 0), (6, STRING_AREA), (7, 5)):
            self.gdb.set_reg(number, value)
        self.gdb.set_reg(REG_SP, STACK_TOP)
        self.gdb.set_reg(REG_RA, EXIT_RETURN)
        self.gdb.set_reg(REG_PC, self.image.entry)
        with contextlib.suppress(_Exited):
            self._run_until(EXIT_RETURN)
        return self.fake.report


class _Exited(Exception):
    pass


def run(
    path: Path,
    script: list[tuple[int, int, int]],
    module_path: str,
    inputs: dict[str, bytes] | None = None,
    registry: dict[int, Key] | None = None,
    conditions: Conditions | None = None,
) -> Report:
    """Load and run a program; the script lists the messages sent to its window after the first paint (GetMessageW
    returns 0 for a WM_QUIT among them, as on CE).

    inputs: files the program may open, by CE path. registry: the emulated registry (default_registry() if None).
    conditions: what the emulated unit does differently (Conditions()).
    """
    image = load_pe(path.read_bytes())
    machine = Machine(image, lambda gdb: FakeCE(gdb, script, module_path, inputs, registry, conditions))
    try:
        return machine.run()
    finally:
        machine.close()


def demo_scenes() -> list[Scene]:
    """Windows of other programs for a run from the command line: two screens, the second after three looks."""
    home = Foreign(0x7C0A0010, "CGUIEmptyDlg 0018F2A0", "CGUIEmptyDlg 0018F2A0", extended=0x04000000)
    media = Foreign(
        0x7C0A0020, "MediaDlg", "MediaDlg", children=[Foreign(0x7C0A0021, "Button", "Play", (10, 400, 90, 470))]
    )
    hidden = Foreign(0x7C0A0030, "AppBt", "AppBt", (0, 0, 0, 0), 0x03B00002, visible=False, style=0)
    return [
        Scene([home, hidden], home.handle, 0x00402010, turns=3),
        Scene([media, home, hidden], media.handle, 0x00104080),
    ]


def messages(text: str) -> list[tuple[int, int, int]]:
    """A script from its command-line form: 'timer', 'timer*N' and 'tap:X:Y', separated by commas."""
    script = []
    for item in text.split(","):
        name, _, count = item.partition("*")
        if name == "timer":
            script += [(WM_TIMER, 1, 0)] * int(count or 1)
        else:
            _, x, y = name.split(":")
            script.append((WM_LBUTTONDOWN, 1, (int(y) << 16) | int(x)))
    return script


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("program", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--tap", help="tap at X,Y after the first paint (default 400,240)", default="400,240")
    group.add_argument("--timer", action="store_true", help="send WM_TIMER instead of a tap")
    group.add_argument("--messages", help="messages sent after the first paint: timer, timer*N, tap:X:Y, ...")
    parser.add_argument("--scenes", action="store_true", help="show the program windows of other programs")
    parser.add_argument("--waits", action="store_true", help="a program left waiting ends the run (Conditions.waits)")
    parser.add_argument("--module-path", default="\\MD\\hello.exe")
    parser.add_argument("--file", action="append", default=[], help="LOCAL=CE_PATH: a file the program can open")
    args = parser.parse_args(argv)
    inputs = {}
    for item in args.file:
        local, _, ce_path = item.partition("=")
        inputs[ce_path] = Path(local).read_bytes()
    if args.messages:
        script = messages(args.messages)
    elif args.timer:
        script = [(WM_TIMER, 1, 0)]
    else:
        x, y = (int(v) for v in args.tap.split(","))
        script = [(WM_LBUTTONDOWN, 1, (y << 16) | x)]
    try:
        conditions = Conditions(scenes=demo_scenes() if args.scenes else [], waits=args.waits)
        report = run(args.program, script, args.module_path, inputs, conditions=conditions)
    except RunError as error:
        print(f"cerun: {error}", file=sys.stderr)
        return 1
    print("calls:", " ".join(report.calls))
    for text in report.texts:
        print("drawn:", text)
    for path, content in report.files.items():
        if path.lower().endswith(".bmp"):
            print(f"file {path}: {len(content)} bytes")
            continue
        print(f"file {path}:")
        print(content.decode("utf-8", "replace"), end="")
    if report.waiting:
        print("waiting for a message")
        return 0
    print("exit code:", report.exit_code)
    return 0 if report.exit_code is not None else 1


if __name__ == "__main__":
    sys.exit(main())
