"""medianav/waveshare/core: the key disk built sector by sector, through the host tool (built with AddressSanitizer):
the whole image against fsck.fat and mtools, the board's demo records against tools/values_file.py, the overlay and
the root file reader, and the NBD server against QEMU's own client and a minimal one."""

import importlib.util
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

MEDIANAV = Path(__file__).resolve().parents[1]
WAVESHARE = MEDIANAV / "waveshare"
SECTOR = 512
PART_START = 2048
DISK_SECTORS = 2048 + 67584
DATA_START = 3120  # the layout of `make key`: 32 reserved sectors, two FATs of 520 sectors
TOOLS = all(shutil.which(tool) for tool in ("clang-20", "fsck.fat", "mtype", "mcopy", "mdir"))
MTOOLS_ENV = dict(os.environ, MTOOLS_SKIP_CHECK="1")

pytestmark = pytest.mark.skipif(not TOOLS, reason="clang-20, fsck.fat or mtools missing")


def load_values_file():
    spec = importlib.util.spec_from_file_location("values_file", MEDIANAV / "tools" / "values_file.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


values_file = load_values_file()


@pytest.fixture(scope="module")
def host(tmp_path_factory):
    work = tmp_path_factory.mktemp("keydisk")
    program = work / "keydisk_host"
    sources = [WAVESHARE / "core" / "keydisk.c", WAVESHARE / "core" / "record.c", WAVESHARE / "host" / "keydisk_host.c"]
    flags = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-g", "-Wall", "-Wextra", "-Werror"]
    subprocess.run(
        ["clang-20", *flags, "-Wconversion", f"-I{WAVESHARE / 'core'}", *map(str, sources), "-o", str(program)],
        check=True,
    )
    exe = work / "program.exe"
    exe.write_bytes(bytes((i * 7 + i // 512) & 0xFF for i in range(15872 + 100)))  # not a multiple of a sector
    return program, exe, work


def run(host, *args, **kwargs):
    program, _, _ = host
    return subprocess.run([str(program), *map(str, args)], capture_output=True, check=False, **kwargs)


class Script:
    """keydisk_host script: one command, one answer."""

    def __init__(self, host, exe=None, slots=8):
        program, default_exe, work = host
        # A file, not a pipe: a sanitizer report larger than a pipe would block the program.
        self.errors = tempfile.TemporaryFile(mode="w+", dir=work)  # noqa: SIM115 (closed in close())
        self.process = subprocess.Popen(
            [str(program), "script", str(exe or default_exe), str(slots)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.errors,
            text=True,
        )

    def ask(self, command):
        self.process.stdin.write(command + "\n")
        self.process.stdin.flush()
        answer = self.process.stdout.readline()
        if not answer:
            self.errors.seek(0)
            raise AssertionError(f"no answer to {command[:40]!r}: {self.errors.read()[-3000:]}")
        return answer.strip()

    def read(self, lba):
        return bytes.fromhex(self.ask(f"r {lba}"))

    def write(self, lba, data):
        return int(self.ask(f"W {lba} {data.hex()}"))

    def file(self, name):
        answer = self.ask(f"f {name}")
        if answer.startswith("-"):
            return int(answer)
        size, _, data = answer.partition(" ")
        return int(size), bytes.fromhex(data)

    def close(self):
        self.process.stdin.close()
        code = self.process.wait(timeout=10)
        self.errors.seek(0)
        stderr = self.errors.read()
        self.errors.close()
        assert code == 0, stderr
        assert "Sanitizer" not in stderr, stderr


@pytest.fixture
def script(host):
    s = Script(host)
    yield s
    s.close()


def record_lba(exe_size):
    return DATA_START + 1 + (exe_size + SECTOR - 1) // SECTOR


@pytest.fixture(scope="module")
def image(host):
    _, exe, work = host
    disk = work / "disk.img"
    result = run(host, "image", exe, disk, 37)
    assert result.returncode == 0, result.stderr
    return disk


def test_image_is_a_clean_fat32_volume_with_the_layout_of_make_key(image):
    data = image.read_bytes()
    assert len(data) == DISK_SECTORS * SECTOR
    entry = data[446:462]
    assert entry[4] == 0x0C and struct.unpack_from("<II", entry, 8) == (PART_START, 67584)
    assert data[510:512] == b"\x55\xaa"
    part = image.with_name("part.img")
    part.write_bytes(data[PART_START * SECTOR :])
    result = subprocess.run(["fsck.fat", "-n", "-v", str(part)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "520 sectors" in result.stdout and "Data area starts at byte 548864" in result.stdout
    assert "Free cluster summary wrong" not in result.stdout
    boot = data[PART_START * SECTOR : (PART_START + 1) * SECTOR]
    assert boot == data[(PART_START + 6) * SECTOR : (PART_START + 7) * SECTOR]  # backup boot sector


def test_image_holds_the_program_and_a_record(host, image):
    _, exe, work = host
    listing = subprocess.run(
        ["mdir", "-i", f"{image}@@{PART_START * SECTOR}", "::/"],
        capture_output=True,
        text=True,
        env=MTOOLS_ENV,
        check=True,
    ).stdout
    assert "ULC2_recovery.exe" in listing and "values   txt" in listing and "DCIPHER" in listing
    copy = work / "copy.exe"
    subprocess.run(
        ["mcopy", "-n", "-i", f"{image}@@{PART_START * SECTOR}", "::/ULC2_recovery.exe", str(copy)],
        check=True,
        env=MTOOLS_ENV,
    )
    assert copy.read_bytes() == exe.read_bytes()
    record = subprocess.run(
        ["mtype", "-i", f"{image}@@{PART_START * SECTOR}", "::/values.txt"],
        capture_output=True,
        env=MTOOLS_ENV,
        check=True,
    ).stdout
    assert record == values_file.encode(38, values_file.demo(37, 10))
    assert values_file.find(image) == record_lba(exe.stat().st_size) * SECTOR


def test_board_records_are_those_of_values_file(host):
    steps = [(0, 700), (12_345_678, 3)]  # a full 60 s drive and its repeat, then a large step
    for first, count in steps:
        result = run(host, "records", first, count)
        assert result.returncode == 0, result.stderr
        records = [result.stdout[i : i + 1024] for i in range(0, len(result.stdout), 1024)]
        assert len(records) == count
        for step, record in zip(range(first, first + count), records, strict=True):
            assert record == values_file.encode(step + 1, values_file.demo(step, 10)), step


def test_encoder_refuses_what_the_reader_would(script):
    assert script.ask("e 1 23 11") == "0"
    assert script.ask("e 0 1 1") == "-1"  # sequence 0
    assert script.ask("e 1 1 0") == "-1"  # empty value
    assert script.ask("e 1 72 11") == "-1"  # more than 1024 bytes (72 lines of 14)
    assert script.ask("e 1 0 0") == "0"


def test_out_of_range_sectors_are_refused(script):
    assert script.ask(f"r {DISK_SECTORS}") == "range"
    assert script.ask(f"w {DISK_SECTORS} 1") == "-1"
    assert len(script.read(DISK_SECTORS - 1)) == SECTOR


def test_record_is_frozen_by_its_first_sector(host, script):
    _, exe, _ = host
    lba = record_lba(exe.stat().st_size)
    script.ask("s 5")
    first = script.read(lba)
    script.ask("s 9")
    second = script.read(lba + 1)  # the read cut in two keeps the record of its first sector
    assert first + second == values_file.encode(6, values_file.demo(5, 10))
    assert script.read(lba)[:7] == b"DCV1 10"
    script.ask("s 11")
    assert script.ask(f"w {lba} 65") == "0"  # dropped: the record stays the producer's
    assert script.read(lba)[:7] == b"DCV1 12"
    assert "record_reads 3 dropped_writes 1" in script.ask("c")


def test_second_sector_alone_takes_a_record(host, script):
    _, exe, _ = host
    lba = record_lba(exe.stat().st_size)
    script.ask("s 3")
    assert script.read(lba + 1) == values_file.encode(4, values_file.demo(3, 10))[SECTOR:]


def test_overlay_keeps_writes_until_full(host):
    s = Script(host, slots=2)
    assert s.ask("w 100 7") == "0" and s.ask("w 101 8") == "0"
    assert s.ask("w 100 9") == "0"  # a sector already held is rewritten in place
    assert s.ask("w 102 1") == "-2"
    assert s.read(100) == b"\x09" * SECTOR and s.read(101) == b"\x08" * SECTOR
    assert s.read(102) == bytes(SECTOR)
    assert s.ask("c").endswith("failed_writes 1 overlay 2/2")
    s.close()


def test_init_refuses_an_empty_or_huge_program(host, tmp_path):
    empty = tmp_path / "empty.exe"
    empty.write_bytes(b"")
    huge = tmp_path / "huge.exe"
    huge.write_bytes(bytes(16 * 1024 * 1024 + 1))
    for exe in (empty, huge):
        result = run(host, "image", exe, tmp_path / "out.img")
        assert result.returncode == 1 and b"too big" in result.stderr
    assert run(host, "image", tmp_path / "missing.exe", tmp_path / "out.img").returncode == 1


def changed_sectors(before, after):
    return {
        lba: after[lba * SECTOR : (lba + 1) * SECTOR]
        for lba in range(len(before) // SECTOR)
        if before[lba * SECTOR : (lba + 1) * SECTOR] != after[lba * SECTOR : (lba + 1) * SECTOR]
    }


def test_root_files_are_read_back_as_the_host_left_them(host, image, tmp_path):
    """The host's writes, made here by mtools on a copy of the image, replayed into the overlay: new files with
    long names, one deleted, one over several clusters, enough entries for the root folder to grow a cluster."""
    before = image.read_bytes()
    after = tmp_path / "after.img"
    after.write_bytes(before)
    target = f"{after}@@{PART_START * SECTOR}"
    log = b"".join(b"%06d seq %d\r\n" % (i * 10, i) for i in range(200))  # 4 KiB: eight clusters
    (tmp_path / "ULC2_recovery.log").write_bytes(log)
    (tmp_path / "gone.txt").write_bytes(b"x")
    for name in ["gone.txt", "ULC2_recovery.log"]:
        subprocess.run(["mcopy", "-i", target, str(tmp_path / name), "::/"], check=True, env=MTOOLS_ENV)
    subprocess.run(["mdel", "-i", target, "::/gone.txt"], check=True, env=MTOOLS_ENV)
    for i in range(12):
        (tmp_path / f"a rather long file name {i:02d}.txt").write_bytes(b"%d" % i)
        subprocess.run(
            ["mcopy", "-i", target, str(tmp_path / f"a rather long file name {i:02d}.txt"), "::/"],
            check=True,
            env=MTOOLS_ENV,
        )
    changes = changed_sectors(before, after.read_bytes())
    lba = values_file.find(image) // SECTOR
    assert lba not in changes and DATA_START in changes
    s = Script(host, slots=len(changes))
    for sector, data in changes.items():
        assert s.write(sector, data) == 0
    assert s.file("ULC2_recovery.log") == (len(log), log)
    assert s.file("ulc2_recovery.LOG") == (len(log), log)  # names compared without case
    assert s.file("a rather long file name 11.txt") == (2, b"11")
    assert s.file("ULC2_R~1.EXE")[0] == host[1].stat().st_size
    assert s.file("values.txt")[1][:5] == b"DCV1 "
    assert s.file("gone.txt") == -4 and s.file("DCIPHER") == -4
    s.close()
    fresh = Script(host)
    assert fresh.file("ULC2_recovery.log") == -4
    fresh.close()


def short_entry(name):
    return name.encode().ljust(11) + bytes([0x20]) + bytes(14) + struct.pack("<HI", 0, 0)


def long_entry(part, last, checksum, text):
    chars = [ord(c) for c in text] + [0] + [0xFFFF] * 12
    entry = bytearray(32)
    entry[0] = part | (0x40 if last else 0)
    entry[11], entry[13] = 0x0F, checksum
    for offset, c in zip([1, 3, 5, 7, 9, 14, 16, 18, 20, 22, 24, 28, 30], chars[:13], strict=True):
        struct.pack_into("<H", entry, offset, c)
    return bytes(entry)


def test_orphan_long_name_parts_and_a_full_root_cluster(script):
    """Long name parts whose checksums disagree name nothing; a root cluster with no free entry ends the search
    at the end of its chain."""
    root = long_entry(2, True, 0x11, "b.txt") + long_entry(1, False, 0x22, "long name of") + short_entry("ORPHAN  TXT")
    root += b"".join(short_entry(f"FILL{i:02d}  TXT") for i in range(13))
    assert len(root) == SECTOR and script.write(DATA_START, root) == 0
    assert script.file("ORPHAN.TXT") == (0, b"")
    assert script.file("long name ofb.txt") == -4
    assert script.file("FILL12.TXT") == (0, b"")
    assert script.file("missing.txt") == -4


class Nbd:
    """Minimal NBD client: fixed newstyle handshake, simple replies."""

    def __init__(self, path, export_name=False, options=()):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(str(path))
        head = self.take(18)
        assert head[:16] == b"NBDMAGICIHAVEOPT" and struct.unpack(">H", head[16:])[0] == 3
        self.sock.sendall(struct.pack(">I", 3))
        for code in options:  # options the server does not know get NBD_REP_ERR_UNSUP
            self.option(code, b"")
            magic, option, reply, length = struct.unpack(">QIII", self.take(20))
            assert (option, reply, length) == (code, 0x80000001, 0)
        if export_name:
            self.option(1, b"")
            self.size, self.flags = struct.unpack(">QH", self.take(10))
            return
        self.option(7, struct.pack(">IH", 0, 0))
        magic, option, reply, length = struct.unpack(">QIII", self.take(20))
        assert (magic, option, reply, length) == (0x3E889045565A9, 7, 3, 12)
        kind, self.size, self.flags = struct.unpack(">HQH", self.take(12))
        assert kind == 0
        assert struct.unpack(">QIII", self.take(20))[2] == 1  # ACK

    def take(self, n):
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise EOFError
            data += chunk
        return data

    def option(self, code, data):
        self.sock.sendall(b"IHAVEOPT" + struct.pack(">II", code, len(data)) + data)

    def request(self, kind, offset, length, data=b"", handle=0x1234):
        self.sock.sendall(struct.pack(">IHHQQI", 0x25609513, 0, kind, handle, offset, length) + data)
        magic, error, got = struct.unpack(">IIQ", self.take(16))
        assert (magic, got) == (0x67446698, handle)
        return error, self.take(length) if kind == 0 and not error else b""

    def close(self):
        self.sock.sendall(struct.pack(">IHHQQI", 0x25609513, 0, 2, 0, 0, 0))
        self.sock.close()


class Server:
    def __init__(self, host, path, *options):
        program, exe, _ = host
        self.path = path
        self.process = subprocess.Popen(
            [str(program), "serve", str(exe), str(path), *map(str, options)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 10
        while not path.exists() and self.process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)

    def finish(self):
        stdout, stderr = self.process.communicate(timeout=20)
        assert "Sanitizer" not in stderr, stderr
        return self.process.returncode, stdout.splitlines()


@pytest.fixture
def socket_path():
    """A short path: a Unix socket path holds 107 bytes at most."""
    base = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
    path = base / f"keydisk-test-{os.getpid()}.sock"
    yield path
    path.unlink(missing_ok=True)


@pytest.mark.skipif(not shutil.which("qemu-img"), reason="qemu-img missing")
def test_qemu_reads_the_whole_disk_over_nbd(host, image, socket_path, tmp_path):
    server = Server(host, socket_path)
    copy = tmp_path / "via-nbd.img"
    subprocess.run(
        ["qemu-img", "convert", "-f", "raw", "-O", "raw", f"nbd+unix:///?socket={socket_path}", str(copy)], check=True
    )
    code, lines = server.finish()
    assert code == 0 and lines[0] == f"listening {socket_path}"
    data, base = copy.read_bytes(), image.read_bytes()
    lba = values_file.find(image) // SECTOR
    assert data[: lba * SECTOR] == base[: lba * SECTOR] and data[(lba + 2) * SECTOR :] == base[(lba + 2) * SECTOR :]
    seq, values = values_file.decode(data[lba * SECTOR : (lba + 2) * SECTOR])
    assert values == values_file.demo(seq - 1, 10)


def test_nbd_writes_reach_the_overlay_and_the_file_copy(host, image, socket_path, tmp_path):
    before = image.read_bytes()
    after = tmp_path / "after.img"
    after.write_bytes(before)
    (tmp_path / "ULC2_recovery.log").write_bytes(b"0001 start\r\n")
    target = f"{after}@@{PART_START * SECTOR}"
    subprocess.run(["mcopy", "-i", target, str(tmp_path / "ULC2_recovery.log"), "::/"], check=True, env=MTOOLS_ENV)
    changes = changed_sectors(before, after.read_bytes())
    copied = tmp_path / "copied.log"
    server = Server(host, socket_path, "--file", f"ULC2_recovery.log={copied}", "--file", f"none.txt={tmp_path}/n")
    client = Nbd(socket_path, options=[8, 3])  # structured replies and list: not offered
    assert client.size == DISK_SECTORS * SECTOR and client.flags == 1 | 4
    for lba, data in sorted(changes.items()):
        assert client.request(1, lba * SECTOR, SECTOR, data)[0] == 0
    assert copied.read_bytes() == b"0001 start\r\n" and not (tmp_path / "n").exists()
    for lba, data in changes.items():
        assert client.request(0, lba * SECTOR, SECTOR) == (0, data)
    assert client.request(3, 0, 0)[0] == 0  # flush
    assert client.request(0, 1, SECTOR)[0] == 22  # not on a sector
    assert client.request(0, DISK_SECTORS * SECTOR, SECTOR)[0] == 22  # past the end
    assert client.request(1, 3, 2, b"ab")[0] == 22
    assert client.request(4, 0, SECTOR)[0] == 22  # trim: not offered
    client.close()
    code, lines = server.finish()
    assert code == 0
    assert [int(line.split()[1]) for line in lines if line.startswith("write")] == sorted(changes)
    assert lines[-1].endswith(f"overlay {len(changes)}/4096")


def test_nbd_read_only_export_refuses_writes(host, socket_path):
    server = Server(host, socket_path, "--read-only", "--slots", "4", "--rate", "50")
    client = Nbd(socket_path, export_name=True)
    assert client.flags == 1 | 2 | 4
    assert client.request(1, 100 * SECTOR, SECTOR, bytes(SECTOR))[0] == 1
    assert client.request(0, 0, SECTOR)[1][510:] == b"\x55\xaa"
    client.close()
    code, lines = server.finish()
    assert code == 0 and lines[-1].endswith("writes 0 record_reads 0 dropped_writes 0 failed_writes 0 overlay 0/4")


def test_nbd_server_full_overlay_and_broken_client(host, socket_path):
    server = Server(host, socket_path, "--slots", "1")
    client = Nbd(socket_path)
    assert client.request(1, 200 * SECTOR, 2 * SECTOR, bytes(2 * SECTOR))[0] == 28  # the second sector finds no slot
    client.sock.sendall(b"garbage" * 4)
    client.sock.close()
    code, lines = server.finish()
    assert code == 1 and lines[-1].endswith("failed_writes 1 overlay 1/1")


def test_nbd_client_that_aborts_or_lies(host, socket_path):
    server = Server(host, socket_path)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(str(socket_path))
    sock.recv(18)
    sock.sendall(struct.pack(">I", 3) + b"IHAVEOPT" + struct.pack(">II", 2, 0))  # abort
    assert struct.unpack(">QIII", sock.recv(20))[2] == 1
    sock.close()
    assert server.finish()[0] == 1
    server = Server(host, socket_path)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(str(socket_path))
    sock.recv(18)
    sock.sendall(struct.pack(">I", 3) + b"IHAVEOPT" + struct.pack(">II", 7, 5000))  # option longer than allowed
    sock.close()
    assert server.finish()[0] == 1


def test_serve_refuses_bad_arguments(host, tmp_path):
    long_path = tmp_path / ("x" * 120)
    assert run(host, "serve", host[1], long_path).returncode == 2
    assert run(host, "serve", host[1], "s.sock", "--rate", "0").returncode == 2
    assert run(host, "serve", host[1], "s.sock", "--bogus").returncode == 2
    assert run(host, "serve", tmp_path / "missing.exe", "s.sock").returncode == 1
    assert run(host).returncode == 2
    assert run(host, "image").returncode == 2 and run(host, "records").returncode == 2
    assert run(host, "script").returncode == 2 and run(host, "serve").returncode == 2
    result = subprocess.run(
        [str(host[0]), "script", str(host[1]), "1"], input="?\n", capture_output=True, text=True, check=True
    )
    assert result.stdout == "bad command\n"
