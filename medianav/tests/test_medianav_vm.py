"""medianav/vm: the unit's Windows CE kernel boots in the QEMU machine `medianav` until its launcher starts, and
with an eMMC image the launcher runs the program it finds on \\Storage Card.

Needs a QEMU built by medianav/vm/build.sh and the unit's kernel as a flat image; both stay outside the repository,
so the tests are skipped when either is missing. The machine runs with -icount, which makes the boot deterministic.
The eMMC boot also needs the MIPS build of hello.exe (`make` in medianav/) and the tools of make_emmc.py; the MICOM
responder test needs micomtest.exe, the GPU scenes gltest.exe. The boot of the unit's own files with the
responder needs their eMMC image (make_emmc.py from a copy of the unit, MEDIANAV_UNIT_EMMC), which stays outside the
repository: it holds the unit's personal data. GPU shaders are disassembled when Mesa's lima_disasm is built
(MEDIANAV_LIMA_DISASM), a check skipped otherwise.
"""

import importlib.util
import itertools
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import time
from pathlib import Path

import pytest

CACHE = Path.home() / ".cache" / "voiture-ecu"
QEMU = Path(os.environ.get("MEDIANAV_QEMU", CACHE / "qemu-build" / "qemu-system-mipsel"))
KERNEL = Path(os.environ.get("MEDIANAV_KERNEL", CACHE / "medianav-vm" / "nk528.flat"))
HELLO = Path(os.environ.get("MEDIANAV_HELLO", CACHE / "medianav-build" / "mips" / "hello.exe"))
MICOMTEST = Path(os.environ.get("MEDIANAV_MICOMTEST", CACHE / "medianav-build" / "mips" / "micomtest.exe"))
DISKTEST = Path(os.environ.get("MEDIANAV_DISKTEST", CACHE / "medianav-build" / "mips" / "disktest.exe"))
GLTEST = Path(os.environ.get("MEDIANAV_GLTEST", CACHE / "medianav-build" / "mips" / "gltest.exe"))
DASH = Path(os.environ.get("MEDIANAV_DASH", CACHE / "medianav-build" / "mips" / "dash.exe"))
UNIT_EMMC = Path(os.environ.get("MEDIANAV_UNIT_EMMC", CACHE / "medianav-vm" / "emmc-528.img"))
LIMA_DISASM = Path(os.environ.get("MEDIANAV_LIMA_DISASM", CACHE / "lima-disasm" / "lima_disasm"))
VM = Path(__file__).resolve().parents[1] / "vm"
MAKE_EMMC = VM / "make_emmc.py"
EMMC_TOOLS = all(shutil.which(tool) for tool in ("sfdisk", "mkfs.fat", "mcopy", "mtype"))
BOOT_TIMEOUT = 90
PROGRAM_TIMEOUT = 60

# Debug lines of the 5.2.8 kernel, in boot order: OAL, the first drivers (DRVMGR is one of the unit's drivers),
# the display driver that GWES loads, then the unit's launcher (started from HKLM\init after GWES).
MILESTONES = [
    "Au13xx AA (PRId 800C8000)",
    "-OEMInit",
    "MEMPOOL: Found      LCD Memory Region(2)",
    "[DRVMGR] Driver Manager is initialized.",
    "Using panel 11 Innonux 800x480 BPP:16",
    "LCD Register re-init",
    "[LAUNCHER] ULC launcher started.",
]

pytestmark = pytest.mark.skipif(
    not (QEMU.is_file() and KERNEL.is_file()), reason="medianav QEMU build or kernel image missing"
)


def qemu_command(work, *extra, machine="medianav"):
    """The machine with the unit's kernel; UART2 (the kernel's debug output) goes to work/uart2.txt."""
    return [
        str(QEMU),
        "-M",
        machine,
        "-kernel",
        str(KERNEL),
        "-icount",
        "shift=1,align=off,sleep=off",
        "-display",
        "none",
        "-monitor",
        "stdio",
        "-nic",
        "none",
        "-serial",
        "null",
        "-serial",
        "null",
        "-serial",
        f"file:{work / 'uart2.txt'}",
        "-d",
        "unimp,guest_errors",
        "-D",
        str(work / "unimp.log"),
        *extra,
    ]


# The DDMA model's line for an interrupt merged into the one before: the SD driver then loses track of its buffers.
LOST_DMA_INTERRUPT = "descriptor done while its interrupt is still pending"


def wait_for(qemu, condition, timeout):
    """Polls condition() every half second while QEMU runs; returns its last value."""
    deadline = time.monotonic() + timeout
    value = condition()
    while not value and time.monotonic() < deadline and qemu.poll() is None:
        time.sleep(0.5)
        value = condition()
    return value


def monitor(qemu, command):
    qemu.stdin.write(f"{command}\n".encode())
    qemu.stdin.flush()


def serial_text(work):
    uart2 = work / "uart2.txt"
    return uart2.read_text(errors="replace") if uart2.exists() else ""


def stop(qemu):
    """Quits QEMU (killing it if the monitor does not answer); returns its error output."""
    try:
        if qemu.poll() is None:
            monitor(qemu, "quit")
            qemu.wait(timeout=20)
    finally:
        qemu.kill()
        stderr = qemu.communicate()[1].decode(errors="replace")
    return stderr


def read_ppm(path):
    """(width, height, pixels) of a binary PPM, as QEMU's screendump writes it; None while incomplete."""
    data = path.read_bytes() if path.exists() else b""
    header = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\s", data)
    if not header:
        return None
    width, height = int(header[1]), int(header[2])
    pixels = data[header.end() :]
    return (width, height, pixels) if len(pixels) == width * height * 3 else None


@pytest.fixture(scope="module")
def boot(tmp_path_factory):
    """Boots once until the launcher starts, then dumps the LCD; returns serial lines, unimp log and screen dump."""
    work = tmp_path_factory.mktemp("medianav-vm")
    screen = work / "screen.png"
    qemu = subprocess.Popen(
        qemu_command(work), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
    )
    try:
        wait_for(qemu, lambda: MILESTONES[-1] in serial_text(work), BOOT_TIMEOUT)
        if qemu.poll() is None:
            monitor(qemu, f"screendump {screen} -f png")
    finally:
        stderr = stop(qemu)
    lines = serial_text(work).replace("\r", "").splitlines()
    return lines, (work / "unimp.log").read_text(), screen, stderr


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, VM / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_tool_from(folder, name):
    spec = importlib.util.spec_from_file_location(name, folder / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_make_emmc():
    return load_tool("make_emmc")


def program_log(image, start):
    """Log that our program, started as \\Storage Card\\System\\UpgradeManager.exe, writes next to itself."""
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
    result = subprocess.run(
        ["mtype", "-i", f"{image}@@{start * 512}", "::/System/UpgradeManager.log"],
        capture_output=True,
        check=False,
        env=env,
    )
    return result.stdout.decode(errors="replace")


@pytest.fixture(scope="module")
def emmc_boot(tmp_path_factory):
    """Boots with a small eMMC image whose \\Storage Card\\System\\UpgradeManager.exe is hello.exe, which the launcher
    starts when the volume arrives; waits for hello's log and window. Returns serial lines, unimp log, hello's log,
    the LCD dump and QEMU's error output."""
    if not (HELLO.is_file() and EMMC_TOOLS):
        pytest.skip("hello.exe MIPS build or eMMC image tools missing")
    work = tmp_path_factory.mktemp("medianav-emmc")
    system = work / "unit" / "Storage Card" / "System"
    system.mkdir(parents=True)
    shutil.copyfile(HELLO, system / "UpgradeManager.exe")
    image, screen = work / "emmc.img", work / "screen.ppm"
    start = load_make_emmc().build(work / "unit", image, [33, 33, 33, 33])[0][0]

    def window_shown():
        monitor(qemu, f"screendump {screen}")
        time.sleep(1)
        frame = read_ppm(screen)
        return "paint" in program_log(image, start) and frame and len(set(frame[2])) > 1

    command = qemu_command(work, "-drive", f"if=none,id=emmc,format=raw,file={image}")
    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        wait_for(qemu, lambda: "Start launcher" in serial_text(work), BOOT_TIMEOUT)
        wait_for(qemu, window_shown, PROGRAM_TIMEOUT)
    finally:
        stderr = stop(qemu)
    lines = serial_text(work).replace("\r", "").splitlines()
    return lines, (work / "unimp.log").read_text(), program_log(image, start), read_ppm(screen), stderr


def test_unit_kernel_boots_until_the_launcher_starts(boot):
    lines, unimp, _, stderr = boot
    positions = [next((i for i, line in enumerate(lines) if m in line), None) for m in MILESTONES]
    assert None not in positions, f"missing milestones {positions}; qemu: {stderr}; serial tail: {lines[-5:]}"
    assert positions == sorted(positions)
    # The catch-all logs the guest PC of each access; recovering that PC must leave the guest undisturbed.
    assert not any("Exception" in line for line in lines), lines[-3:]
    assert "medianav:" in unimp  # the catch-all logs what the drivers touch


def test_smbus_and_touch_driver_start(boot):
    """PSC3 comes up as SMBus master (its line is not followed by the PSC timeout), and TouchI2C.dll, which opens
    SMB1: and writes the controller's registers, starts its sampling thread."""
    lines, _, _, stderr = boot
    psc3 = next((i for i, line in enumerate(lines) if "Initializing PSC3 for SMBUS operation" in line), None)
    assert psc3 is not None, f"qemu: {stderr}; serial tail: {lines[-5:]}"
    assert "Failed waiting for SR" not in lines[psc3 + 1]
    assert any(line.startswith("TOUCH:ThrdPrio") for line in lines)
    # TouchI2C.dll's messages when the controller does not acknowledge its register writes
    assert not any(re.search(r"SMBusWrite\w*\(\) (is failed|failure count)", line) for line in lines)


MALI_BANNER = "Mali200/GP2."
MALI_FAILED = "Mali device driver init failed"


@pytest.fixture(scope="module")
def mali_boot(tmp_path_factory):
    """Boots with mali=on until the launcher starts; returns serial lines, unimp log and QEMU's error output."""
    work = tmp_path_factory.mktemp("medianav-mali")
    command = qemu_command(work, machine="medianav,mali=on")
    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        wait_for(qemu, lambda: MILESTONES[-1] in serial_text(work), BOOT_TIMEOUT)
    finally:
        stderr = stop(qemu)
    return serial_text(work).replace("\r", "").splitlines(), (work / "unimp.log").read_text(), stderr


@pytest.mark.parametrize(
    ("machine", "expected"),
    [
        # GP version, PP version, MMU status (idle, replay buffer empty), graphics memory readable
        ("medianav,mali=on", ["0a070004", "c8070004", "00000018", "00000000"]),
        ("medianav", ["00000000", "00000000", "00000000", None]),
    ],
)
def test_mali_registers_at_power_on(tmp_path, machine, expected):
    """Reads the identity and MMU status registers from the monitor before the guest runs."""
    addresses = ["0x1050206c", "0x10501000", "0x10503004", "0x38000000"]
    command = qemu_command(tmp_path, "-S", machine=machine)
    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    script = "".join(f"xp /1wx {address}\n" for address in addresses) + "quit\n"
    stdout, stderr = qemu.communicate(script.encode(), timeout=30)
    text = stdout.decode(errors="replace")
    values = []
    for address in addresses:
        found = re.search(rf"0*{address[2:]}: 0x([0-9a-f]{{8}})", text)
        values.append(found[1] if found else None)
    assert values == expected, f"monitor: {text[-400:]}; qemu: {stderr.decode(errors='replace')}"


def test_mali_driver_finds_no_gpu_by_default(boot):
    """Without mali=on the GPU registers read as zero: MaliDrv.dll reads 0 as the MaliGP2 version and gives up."""
    lines, unimp, _, stderr = boot
    assert any(MALI_BANNER in line for line in lines), f"qemu: {stderr}; serial tail: {lines[-5:]}"
    assert any("maligp version register: 0x0" in line for line in lines)
    assert any(MALI_FAILED in line for line in lines)
    assert "medianav: read  0x1050206c" in unimp


def test_mali_driver_starts_with_the_gpu(mali_boot):
    """With mali=on, MaliDrv.dll accepts both cores (product ids 0x0a07 and 0xc807), stops their bus, resets them
    and the MMU and reports no error; the boot reaches the launcher as without it, and every GPU access lands in the
    model."""
    lines, unimp, stderr = mali_boot
    banner = next((i for i, line in enumerate(lines) if MALI_BANNER in line), None)
    assert banner is not None, f"qemu: {stderr}; serial tail: {lines[-5:]}"
    assert not any(line.startswith("Mali:") for line in lines), [line for line in lines if "Mali" in line]
    assert any(MILESTONES[-1] in line for line in lines)
    assert not any("Exception" in line for line in lines), lines[-3:]
    assert not re.search(r"medianav: (read |write) 0x105", unimp)


# Frames nngnavi renders before the home screen is touched: the first two come before any wait for the vertical
# blank to end, so a third one shows the LCD model's SA at every frame.
NNGNAVI_FRAMES = 3
MALI_DRIVER_ERRORS = ("Interrupt from a core not running a job", "Aborting core", "too many jiffies")


@pytest.fixture(scope="module")
def nngnavi_gpu(tmp_path_factory):
    """The unit's files with mali=on and mali-dump, until nngnavi has started NNGNAVI_FRAMES PP jobs; returns the
    work directory, serial lines, unimp log and QEMU's error output."""
    if not UNIT_EMMC.is_file():
        pytest.skip("eMMC image of the unit's files missing")
    work = tmp_path_factory.mktemp("medianav-nngnavi-gpu")
    table = work / "micom.txt"
    load_tool("micom").write_table(table, {}, boot_flags=0x4)
    dump = work / "dump"
    dump.mkdir()
    command = qemu_command(
        work,
        "-drive",
        f"if=none,id=emmc,format=raw,file={UNIT_EMMC},snapshot=on",
        machine=f"medianav,micom=on,micom-table={table},mali=on,mali-dump={dump}",
    )
    unimp = work / "unimp.log"

    def frames_logged():
        return unimp.exists() and unimp.read_text(errors="replace").count("medianav: mali pp start") >= NNGNAVI_FRAMES

    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        wait_for(qemu, frames_logged, BOOT_TIMEOUT + 2 * PROGRAM_TIMEOUT)
    finally:
        stderr = stop(qemu)
    lines = serial_text(work).replace("\r", "").splitlines()
    return work, lines, unimp.read_text(errors="replace") if unimp.exists() else "", stderr


def test_nngnavi_gets_past_egl_with_the_gpu(nngnavi_gpu):
    """eglInitialize succeeds in nngnavi.exe, which no longer dies on the NULL vendor string; EGL takes LCD window 2
    as its overlay and the first GP job reaches the GPU, where it is logged."""
    _, lines, unimp, stderr = nngnavi_gpu
    assert "medianav: mali gp start" in unimp, f"qemu: {stderr}; serial tail: {lines[-5:]}"
    assert any("EGL Using Au13XXLCD Overlay #2" in line for line in lines)
    assert any("Mali using overlay" in line for line in lines)
    assert not any("Access Violation" in line and "nngnavi.exe" in line for line in lines)


def test_gpu_jobs_end_and_nngnavi_renders_frames(nngnavi_gpu):
    """Each GP job ends (VS and PLBU idle, end-of-list interrupts) and MaliDrv.dll takes it as done: the PP job of the
    frame follows, then the next frame's GP job, and the driver reports no stray interrupt, abort or timeout."""
    _, lines, unimp, stderr = nngnavi_gpu
    starts = re.findall(r"medianav: mali (gp|pp) start", unimp)
    assert starts.count("pp") >= NNGNAVI_FRAMES, f"qemu: {stderr}; serial tail: {lines[-5:]}"
    assert starts[: 2 * NNGNAVI_FRAMES] == ["gp", "pp"] * NNGNAVI_FRAMES
    assert not [line for line in lines if any(error in line for error in MALI_DRIVER_ERRORS)]


def test_pp_jobs_write_into_the_egl_draw_buffers(nngnavi_gpu):
    """The PP jobs write their colour buffer as RGB565 lines of 800 pixels, through the Mali MMU, into the draw
    buffers that EGL reports in the LCD memory pool, one after the other."""
    work, lines, _, _ = nngnavi_gpu
    buffers = [int(m[1], 16) for line in lines if (m := re.search(r"RGB memory: \d+ size:\d+ Phys:([0-9a-f]+)", line))]
    assert len(buffers) == 3, lines[-5:]
    mali_dump = load_tool("mali_dump")
    targets = []
    for path in sorted((work / "dump").glob("job-*-pp.bin")):
        job = mali_dump.pp_job(mali_dump.load(path))
        assert job.problems == []
        (wb,) = job.writebacks
        assert (wb.type, mali_dump.PIXEL_FORMATS[wb.pixel_format], wb.layout, wb.pitch) == (2, "B5G6R5", 0, 1600)
        targets.append(wb.pa)
    assert len(targets) >= NNGNAVI_FRAMES
    assert set(targets) <= set(buffers)
    assert all(a != b for a, b in itertools.pairwise(targets))


def first_gp_job(work):
    mali_dump = load_tool("mali_dump")
    jobs = sorted((work / "dump").glob("job-*-gp.bin"))
    assert jobs, "no GP job snapshot"
    return mali_dump, mali_dump.gp_job(mali_dump.load(jobs[0]))


def test_first_gp_job_snapshot_holds_its_lists_and_shaders(nngnavi_gpu):
    """The snapshot of nngnavi's first GP job: the MMU tables lead to both command lists, which end where the GP
    registers say; the vertex shader has the size shader_info gives and the fragment shader ends on its stop bit."""
    mali_dump, job = first_gp_job(nngnavi_gpu[0])
    assert job.problems == []
    assert any(mali_dump.vs_name(c) == "draw" for c in job.vs)
    assert mali_dump.plbu_name(job.plbu[-1]) == "end"
    assert job.rsws
    kinds = {s.kind: s for s in job.shaders}
    assert set(kinds) == {"vertex", "fragment"}
    assert kinds["vertex"].note == ""
    assert len(kinds["vertex"].code) % mali_dump.GP_INSTR_SIZE == 0
    assert kinds["fragment"].note == "stop"


@pytest.mark.skipif(not LIMA_DISASM.is_file(), reason="Mesa's lima_disasm is not built")
def test_lima_disassembles_the_first_gp_job_shaders(nngnavi_gpu, tmp_path):
    """Lima's disassembler reads both shaders, and what it reads agrees with the VS list: one numbered line per
    vertex shader instruction (16 bytes each); the attributes, varyings and uniform vectors the vertex shader names
    are as many as varying_attribute_count and uniforms_address give; the fragment shader's last instruction
    stops."""
    mali_dump, job = first_gp_job(nngnavi_gpu[0])
    draw = job.draws[0]
    for shader in job.shaders:
        path = tmp_path / f"{shader.kind}.mbs"
        path.write_bytes(mali_dump.mbs1(shader))
        result = subprocess.run([str(LIMA_DISASM), str(path)], check=True, capture_output=True, timeout=30)
        text = result.stdout.decode(errors="replace")
        if shader.kind == "vertex":
            numbered = re.findall(r"^(\d{3}):", text, re.MULTILINE)
            assert len(numbered) == len(shader.code) // mali_dump.GP_INSTR_SIZE, text
            assert len(set(re.findall(r"\ba(\d+)\.", text))) == draw.attributes, text
            assert len(set(re.findall(r"/v(\d+)\.", text))) == draw.varyings, text
            uniforms = max(int(n) for n in re.findall(r"\bt\[(\d+)\]", text)) + 1
            assert uniforms * 16 == draw.uniform_bytes, text
        else:
            assert text.rstrip().endswith("stop"), text


# Window coordinates of a clip-space point on the 800 x 480 surface, with y down from the top line as the
# unit's library sets its viewport, depth range 0 to 1: what the GP writes as a vertex position, with 1 / w last.
SURFACE = (800, 480)


def window(x, y, z=0.0, w=1.0):
    return [SURFACE[0] / 2 * (1 + x / w), SURFACE[1] / 2 * (1 - y / w), (1 + z / w) / 2, 1 / w]


def vectors_at(snapshot, va, stride, vertices, components):
    return [
        list(struct.unpack(f"<{components}f", snapshot.read(va + v * stride, 4 * components))) for v in range(vertices)
    ]


def gp_refusals(unimp):
    """Lines of the GP model on what it could not run (vs list, vertex shader, plbu list)."""
    return [line for line in unimp.splitlines() if "medianav: mali gp " in line and " start " not in line]


def pp_refusals(unimp):
    """Lines of the PP model on what it could not run or write: render list, polygon lists, states, write-back."""
    return [line for line in unimp.splitlines() if "medianav: mali pp " in line and " start " not in line]


def flat(vectors):
    return [x for vector in vectors for x in vector]


def fixed_vectors(snapshot, stream, vertices):
    """Vectors of a 16.16 fixed-point stream, with the components it lacks as (0, 0, 0, 1)."""
    out = []
    for v in range(vertices):
        values = struct.unpack(
            f"<{stream.components}i", snapshot.read(stream.va + v * stream.stride, 4 * stream.components)
        )
        out.append([x / 65536 for x in values] + [0.0, 0.0, 0.0, 1.0][stream.components :])
    return out


def test_nngnavi_vertex_shader_outputs_follow_its_matrix(nngnavi_gpu):
    """The GP runs nngnavi's three draws of its first job: each position output is the window position of its vertex
    through the 4 x 4 matrix in the first four uniform vectors (columns), and the varying is the texture coordinate
    attribute. The first draw is the whole screen: corners at 0 and 800, 0 and 480; the other two are small quads."""
    work, _, unimp, _ = nngnavi_gpu
    mali_dump, job = first_gp_job(work)
    snapshots = sorted((work / "dump").glob("job-*.bin"))
    assert snapshots[1].name.endswith("-pp.bin")
    after = mali_dump.load(snapshots[1])
    gp = mali_dump.load(snapshots[0])
    uniform_va = [c.first for c in job.vs if mali_dump.vs_name(c) == "uniforms_address"]
    assert len(job.draws) == len(uniform_va) == 3
    for draw, va in zip(job.draws, uniform_va, strict=True):
        columns = vectors_at(gp, va, 16, 4, 4)
        uv, position = draw.streams[mali_dump.GP_OUTPUTS : mali_dump.GP_OUTPUTS + 2]
        expected_positions, expected_uv = [], []
        for p, t in zip(fixed_vectors(gp, draw.streams[1], 4), fixed_vectors(gp, draw.streams[0], 4), strict=True):
            clip = [sum(columns[k][i] * p[k] for k in range(4)) for i in range(4)]
            expected_positions.append(window(*clip))
            expected_uv += t[:2]
        got = vectors_at(after, position.va, position.stride, 4, 4)
        assert flat(got) == pytest.approx(flat(expected_positions), abs=1e-3)
        assert flat(vectors_at(after, uv.va, uv.stride, 4, 2)) == pytest.approx(expected_uv)
        if draw is job.draws[0]:
            assert sorted((round(x), round(y)) for x, y, _, _ in got) == [(0, 0), (0, 480), (800, 0), (800, 480)]
            assert sorted(set(round(x) for x in expected_uv)) == [0, 1]
    assert gp_refusals(unimp) == []


TILE = 16


def block_shifts(mali_dump, gp_job):
    """Tiles per block, as log2 across and down, from the block_step command of a GP job's PLBU list."""
    (step,) = [c.first for c in gp_job.plbu if mali_dump.plbu_name(c) == "block_step"]
    return step & 0xFFFF, (step >> 16) & 0xFFF


def covers(corners, x, y):
    """True when the point is inside the triangle or on its edges (either winding)."""
    (ax, ay), (bx, by), (cx, cy) = corners
    sides = [(bx - ax) * (y - ay) - (by - ay) * (x - ax), (cx - bx) * (y - by) - (cy - by) * (x - bx),
             (ax - cx) * (y - cy) - (ay - cy) * (x - cx)]  # fmt: skip
    return all(v >= 0 for v in sides) or all(v <= 0 for v in sides)


def check_tile_lists(mali_dump, pp, shifts):
    """Tile lists of a PP job snapshot, checked against the triangles they name, from their positions in memory:
    every tile where a triangle covers a pixel centre reaches it, and no tile reaches one whose bounding box misses
    the tile's whole block. Returns the tile lists and the corners of each triangle."""
    tiles = mali_dump.tile_lists(pp)
    corners = {}
    for t in {t for triangles in tiles.values() for t in triangles}:
        corners[t] = [struct.unpack("<2f", pp.read(t.positions + 16 * v, 8)) for v in t.vertices]
    width, height = TILE << shifts[0], TILE << shifts[1]
    for (x, y), triangles in tiles.items():
        bx, by = (x >> shifts[0]) * width, (y >> shifts[1]) * height
        for t, c in corners.items():
            xs, ys = [p[0] for p in c], [p[1] for p in c]
            # A box that misses the tile's pixel centres covers none of them.
            box = min(xs) <= x * TILE + TILE - 0.5 and max(xs) >= x * TILE + 0.5
            box = box and min(ys) <= y * TILE + TILE - 0.5 and max(ys) >= y * TILE + 0.5
            hit = box and any(
                covers(c, x * TILE + i + 0.5, y * TILE + j + 0.5) for i in range(TILE) for j in range(TILE)
            )
            assert t in triangles or not hit, (x, y, t)
            near = min(xs) <= bx + width and max(xs) >= bx and min(ys) <= by + height and max(ys) >= by
            assert t not in triangles or near, (x, y, t)
    return tiles, corners


def tile_calls(mali_dump, pp):
    """Polygon list addresses that each tile of a PP job's render list calls, by tile (x, y)."""
    va = mali_dump.pp_job(pp).frame["render_list"]
    calls, tile = {}, None
    while (words := pp.words(va, 2))[1] != mali_dump.PP_CMD_END:
        low, high = words
        if high & 0xFF000000 == mali_dump.PP_CMD_TILE:
            tile = (high & 0xFF, (high >> 8) & 0xFF)
        elif high == mali_dump.PP_CMD_CALL:
            calls.setdefault(tile, []).append(mali_dump.call_target(low))
        va += 8
    return calls


def test_nngnavi_tiles_reach_the_triangles_under_them(nngnavi_gpu):
    """The PLBU bins nngnavi's first job: its PP job's render list names the 50 x 30 tiles, each calls its block's
    polygon list, and through them every tile reaches the two triangles of the full-screen draw; the six triangles
    of the three quads reach the tiles under them and no tile far from them."""
    work, _, unimp, _ = nngnavi_gpu
    mali_dump, job = first_gp_job(work)
    snapshots = sorted((work / "dump").glob("job-*.bin"))
    pp = mali_dump.load(snapshots[1])
    shifts = block_shifts(mali_dump, job)
    tiles, corners = check_tile_lists(mali_dump, pp, shifts)
    assert sorted(tiles) == [(x, y) for x in range(50) for y in range(30)]
    (table,) = [c.first for c in job.plbu if mali_dump.plbu_name(c) == "block_table"]
    (block_w,) = [c.first for c in job.plbu if mali_dump.plbu_name(c) == "block_stride"]
    blocks = pp.words(table, block_w * ((30 + (1 << shifts[1]) - 1) >> shifts[1]))
    assert tile_calls(mali_dump, pp) == {
        (x, y): [blocks[(y >> shifts[1]) * block_w + (x >> shifts[0])]] for x, y in tiles
    }
    assert len(corners) == 6
    full = [t for t, c in corners.items() if {round(x) for x, _ in c} | {round(y) for _, y in c} <= {0, 480, 800}]
    assert len(full) == 2
    assert all(set(full) <= set(triangles) for triangles in tiles.values())
    assert gp_refusals(unimp) == []


def block_texel(n):
    """Place (x, y) of texel number n inside a 16 x 16 block of a layout 3 texture: bit 2i of n is x_i ^ y_i, bit
    2i + 1 is y_i."""
    x = y = 0
    for i in range(4):
        yi = (n >> (2 * i + 1)) & 1
        x |= (((n >> (2 * i)) & 1) ^ yi) << i
        y |= yi << i
    return x, y


def texture_image(snapshot, texture):
    """Texels of a layout 3 texture as a dict (x, y) -> bytes, with its size from the descriptor."""
    words = snapshot.words(texture.descriptor, 4)
    size = (words[3] << 32 | words[2]) >> 22
    width, height = size & 0x1FFF, (size >> 13) & 0x1FFF
    bpp = {0x0E: 2, 0x16: 4}[texture.format]
    across = (width + 15) // 16
    raw = snapshot.read(texture.va, across * ((height + 15) // 16) * 256 * bpp)
    image = {}
    for i in range(len(raw) // bpp):
        block, n = divmod(i, 256)
        x, y = block_texel(n)
        x, y = (block % across) * 16 + x, (block // across) * 16 + y
        if x < width and y < height:
            image[x, y] = raw[i * bpp : (i + 1) * bpp]
    return width, height, image


def test_nngnavi_first_frame_shows_its_loading_screen(nngnavi_gpu):
    """The PP model draws nngnavi's first frame, read from the next job's snapshot: three textured quads blended over
    the frame. Outside the progress bar's quad the frame is the background texture bit for bit, the third quad's
    texture being fully transparent; inside it, the bar texture with its light one-texel border, top and left. The
    bar texture is laid out in 16 x 16 blocks: read in that order, its border is a clean rectangle."""
    work, _, unimp, _ = nngnavi_gpu
    mali_dump, job = first_gp_job(work)
    snapshots = sorted((work / "dump").glob("job-*.bin"))
    pp, after = mali_dump.load(snapshots[1]), mali_dump.load(snapshots[2])
    (wb,) = mali_dump.pp_job(pp).writebacks
    frame = struct.unpack(f"<{FRAME_PIXELS}H", after.read(wb.va, 2 * FRAME_PIXELS))
    images = {rsw: texture_image(pp, textures[0]) for rsw, textures in job.textures.items()}
    sizes = sorted(image[:2] for image in images.values())
    assert sizes == [(15, 38), (480, 6), (800, 480)]
    by_size = {image[:2]: (rsw, image[2]) for rsw, image in images.items()}
    background, transparent, bar = by_size[800, 480][1], by_size[15, 38][1], by_size[480, 6][1]
    assert set(transparent.values()) == {bytes(4)}
    light, dark = bytes.fromhex("00ccf8ff"), bytes.fromhex("004458ff")
    assert {xy for xy, t in bar.items() if t == light} == {(x, y) for x, y in bar if x in (0, 479) or y in (0, 5)}
    assert {t for xy, t in bar.items() if t != light} == {dark}

    tiles = mali_dump.tile_lists(pp)
    corners = [
        [struct.unpack("<2f", pp.read(t.positions + 16 * v, 8)) for v in t.vertices]
        for t in {t for triangles in tiles.values() for t in triangles}
        if t.rsw == by_size[480, 6][0]
    ]
    xs, ys = [x for c in corners for x, _ in c], [y for c in corners for _, y in c]
    inside = [
        (x, y) for y in range(480) for x in range(800) if min(xs) < x + 0.5 < max(xs) and min(ys) < y + 0.5 < max(ys)
    ]
    outside = [
        (x, y)
        for y in range(480)
        for x in range(800)
        if not min(xs) <= x + 0.5 <= max(xs) or not min(ys) <= y + 0.5 <= max(ys)
    ]
    assert len(inside) + len(outside) == FRAME_PIXELS
    texel = {xy: int.from_bytes(t, "little") for xy, t in background.items()}
    assert [frame[800 * y + x] for x, y in outside] == [texel[xy] for xy in outside]
    assert len(set(texel.values())) > 1

    shown = {xy: frame[800 * xy[1] + xy[0]] for xy in inside}
    lights, darks = float565([b / 255 for b in light]), float565([b / 255 for b in dark])
    top, left = min(y for _, y in inside), min(x for x, _ in inside)
    assert {p for (x, y), p in shown.items() if y == top or x == left} == {lights}
    assert set(shown.values()) == {lights, darks}
    assert pp_refusals(unimp) == []


def test_lcd_screen_has_the_size_the_display_driver_set(boot):
    _, _, screen, stderr = boot
    data = screen.read_bytes() if screen.exists() else b""
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"no screen dump; qemu: {stderr}"
    assert struct.unpack(">II", data[16:24]) == (800, 480)


def test_launcher_starts_our_program_from_the_emmc(emmc_boot):
    lines, unimp, log, _, stderr = emmc_boot
    assert "SDIOInitializeSlot:: Slot:0x0" in lines
    assert any("setting for 8 bit mode" in line for line in lines), "the SD bus driver switched the card to 8 bits"
    assert "window created" in log, f"hello's log: {log!r}; qemu: {stderr}; serial tail: {lines[-5:]}"
    assert "800x480, paint 1" in log
    assert "eMMC read" not in unimp and "eMMC write" not in unimp  # every access stayed inside the image


def test_our_program_window_reaches_the_lcd(emmc_boot):
    *_, frame, stderr = emmc_boot
    assert frame, f"no screen dump; qemu: {stderr}"
    width, height, pixels = frame
    assert (width, height) == (800, 480)
    assert len(set(pixels)) > 1  # not the black screen of the boot


def test_audio_driver_finds_its_i2s_ports(boot):
    """PSC2 and PSC0 come up as I2S: without them the audio driver reports no device, and the USB host stack, which
    asks for one, does not start."""
    lines, unimp, _, stderr = boot
    assert any("Initializing PSC2 for I2S operation" in line for line in lines), f"qemu: {stderr}; {lines[-5:]}"
    assert any("Initializing PSC0 for I2S2 operation" in line for line in lines)
    assert not any("I2S: Failed to initialize registers" in line for line in lines)
    assert not re.search(r"medianav: (read |write) 0x10a0[02]", unimp)


def test_usb_controller_registers_at_power_on(tmp_path):
    """EHCI capability word (version 1.0, operational registers at 0x20), the first OHCI controller (not modelled),
    OHCI revision 1.0 and the USB block's interrupt status, from the monitor before the guest runs."""
    addresses = ["0x14020000", "0x14020400", "0x14020800", "0x140210c4"]
    qemu = subprocess.Popen(
        qemu_command(tmp_path, "-S"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    script = "".join(f"xp /1wx {address}\n" for address in addresses) + "quit\n"
    stdout, stderr = qemu.communicate(script.encode(), timeout=30)
    text = stdout.decode(errors="replace")
    values = [re.search(rf"0*{address[2:]}: 0x([0-9a-f]{{8}})", text) for address in addresses]
    values = [found[1] if found else None for found in values]
    assert values == ["01000020", "00000000", "00000010", "00000000"], f"{text[-400:]}; {stderr.decode()}"


def test_usb_host_stack_starts_on_both_controllers(boot):
    """USBware.dll (UWD) finds the EHCI and OHCI controllers and their root hubs, and its stack starts. The device
    stack (UDD, Synopsys OTG controller, not modelled) still fails before it."""
    lines, _, _, stderr = boot
    uwd = next((i for i, line in enumerate(lines) if "USBware::UWD_Init" in line), None)
    assert uwd is not None, f"qemu: {stderr}; serial tail: {lines[-5:]}"
    host = lines[uwd:]
    assert "ehci_local0: EHCI version 1.0, with 6 ports" in host
    assert "ohci_local0: OHCI version 1.0" in host
    assert any(line.startswith("uhub0: 6 ports") for line in host)
    assert any(line.startswith("uhub1: 3 ports") for line in host)
    assert not any("j_stack_init" in line for line in host), [line for line in host if "j_stack_init" in line]


def key_log(image, start):
    """Log that our program, started from the USB key as ULC2_recovery.exe, writes next to itself."""
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
    result = subprocess.run(
        ["mtype", "-i", f"{image}@@{start * 512}", "::/ULC2_recovery.log"], capture_output=True, check=False, env=env
    )
    return result.stdout.decode(errors="replace")


@pytest.fixture(
    scope="module", params=[("ehci.0", False), ("ohci.0", False), ("ehci.0", True)], ids=["ehci", "ohci", "hotplug"]
)
def usb_key_boot(request, tmp_path_factory):
    """Boots with a USB key whose ULC2_recovery.exe is hello.exe, the program the launcher starts when the key
    arrives: on the EHCI or the OHCI bus from power on, or plugged in from the monitor once the launcher runs; waits
    for hello's window. Returns serial lines, hello's log and QEMU's error output."""
    if not (HELLO.is_file() and EMMC_TOOLS):
        pytest.skip("hello.exe MIPS build or FAT image tools missing")
    bus, hotplug = request.param
    work = tmp_path_factory.mktemp("medianav-usb-key")
    root = work / "key" / "Storage Card"
    root.mkdir(parents=True)
    shutil.copyfile(HELLO, root / "ULC2_recovery.exe")
    image = work / "key.img"
    start = load_make_emmc().build(work / "key", image, [33])[0][0]
    drive, device = f"if=none,id=key,format=raw,file={image}", f"usb-storage,bus={bus},drive=key"
    command = qemu_command(work) if hotplug else qemu_command(work, "-drive", drive, "-device", device)
    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        if hotplug:
            wait_for(qemu, lambda: MILESTONES[-1] in serial_text(work), BOOT_TIMEOUT)
            monitor(qemu, f"drive_add 0 {drive}")
            monitor(qemu, f"device_add {device}")
        wait_for(qemu, lambda: "Start Recovery application" in serial_text(work), BOOT_TIMEOUT)
        wait_for(qemu, lambda: "paint" in key_log(image, start), PROGRAM_TIMEOUT)
    finally:
        stderr = stop(qemu)
    return serial_text(work).replace("\r", "").splitlines(), key_log(image, start), stderr


def test_launcher_starts_our_program_from_the_usb_key(usb_key_boot):
    """The host stack enumerates the key, the mass storage driver takes it, and the launcher starts
    ULC2_recovery.exe from it, which writes its log on the key."""
    lines, log, stderr = usb_key_boot
    assert any("QEMU QEMU USB HARDDRIVE" in line for line in lines), f"qemu: {stderr}; serial tail: {lines[-5:]}"
    assert "os_register_usbmass_attach" in lines
    assert "Start Recovery application" in lines
    assert "window created" in log, f"hello's log: {log!r}; serial tail: {lines[-5:]}"
    assert "800x480, paint 1" in log


def unimp_text(work):
    log = work / "unimp.log"
    return log.read_text(errors="replace") if log.exists() else ""


def dash_key_image(work):
    """Key image with dash.exe as ULC2_recovery.exe and a values file holding the demo's first record. Returns the
    image, the start sector of its volume, and feed(qemu, seconds), which rewrites the record in place about ten
    times a second while QEMU runs and returns the last sequence written. MEDIANAV_FEED_VALUES, a JSON object of
    values, replaces those of the demo in the records fed, to look at a given state in the frames."""
    values_file = load_tool_from(VM.parent / "tools", "values_file")
    root = work / "key" / "Storage Card"
    root.mkdir(parents=True)
    shutil.copyfile(DASH, root / "ULC2_recovery.exe")
    (root / "values.txt").write_bytes(values_file.encode(1, values_file.demo(0, 10)))
    image = work / "key.img"
    start = load_make_emmc().build(work / "key", image, [33])[0][0]
    offset = values_file.find(image)
    seq = 1
    fixed = json.loads(os.environ.get("MEDIANAV_FEED_VALUES", "{}"))

    def feed(qemu, seconds):
        nonlocal seq
        begin = time.monotonic()
        while time.monotonic() - begin < seconds and qemu.poll() is None:
            seq += 1
            values = {**values_file.demo(seq * 20, 10), **fixed}
            values_file.write_in_place(image, values_file.encode(seq, values), offset)
            time.sleep(0.1)
        return seq

    return image, start, feed


def dash_machine(work, image, gpu):
    """QEMU command and QMP port of the unit's own files (MICOM responder) with a key image plugged in, with the GPU or
    not."""
    table = work / "micom.txt"
    load_tool("micom").write_table(table, {}, boot_flags=0x4)
    port = free_port()
    command = qemu_command(
        work,
        "-drive",
        f"if=none,id=emmc,format=raw,file={UNIT_EMMC},snapshot=on",
        "-drive",
        f"if=none,id=key0,format=raw,file={image}",
        "-device",
        "usb-storage,bus=ehci.0,drive=key0,id=keydev0",
        "-qmp",
        f"tcp:127.0.0.1:{port},server=on,wait=off",
        machine=f"medianav,micom=on,micom-table={table}" + (",mali=on" if gpu else ""),
    )
    return command, port


def shows_map(frame):
    """Whether most of the screen is the light ground of the navigation's map, which the GPU draws."""
    land = [pixel(frame, x, y) for x in range(200, 700, 50) for y in range(120, 400, 40)]
    return sum(min(colour) > 90 for colour in land) > len(land) / 2


class DashBench:
    """The unit's own files running with the dashboard's key, for a test that taps the screen as a driver would, reads
    the program's log from the key image and rewrites the record there."""

    def __init__(self, work, gpu):
        self.work, self.gpu = work, gpu
        self.image, self.start, self.write = dash_key_image(work)
        command, port = dash_machine(work, self.image, gpu)
        self.frames, self.seq = [], 0
        self.qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            self.qmp = Qmp(port)
        except BaseException:
            stop(self.qemu)
            raise

    def close(self):
        """Stops the machine; its error output."""
        self.qmp.close()
        return stop(self.qemu)

    def feed(self, seconds):
        """Rewrites the record about ten times a second."""
        self.seq = self.write(self.qemu, seconds)

    def frame(self):
        """The LCD now."""
        screen = self.work / "screen.ppm"
        monitor(self.qemu, f"screendump {screen}")
        time.sleep(1)
        kept = os.environ.get("MEDIANAV_FRAMES")
        if kept and screen.exists():
            name = f"{self.work.name}-{'gpu' if self.gpu else 'gdi'}-{len(self.frames)}.ppm"
            shutil.copyfile(screen, Path(kept) / name)
        return read_ppm(screen)

    def lines(self):
        """The dashboard's log, without the times."""
        return [line.split(" ", 1)[-1] for line in key_log(self.image, self.start).replace("\r", "").splitlines()]

    def wait_line(self, line, after=0):
        """Waits for a line past the first `after` ones."""
        wait_for(self.qemu, lambda: line in self.lines()[after:], PROGRAM_TIMEOUT)

    def wait_tile(self, after=0):
        """Waits for the tile on the home screen. The "Nav / System Error" box can come over it while the unit starts:
        OK closes it."""

        def tile_up():
            if is_nav_error_box(self.frame()):
                self.qmp.tap(400, 358)
            return "tile shown" in self.lines()[after:]

        wait_for(self.qemu, tile_up, PROGRAM_TIMEOUT)

    def boot(self):
        """Until the tile shows and, with the GPU, until nngnavi.exe has set up the plane."""
        wait_for(self.qemu, lambda: "seq 1" in self.lines(), BOOT_TIMEOUT + PROGRAM_TIMEOUT)
        self.wait_tile()
        if self.gpu:
            wait_for(self.qemu, lambda: "mali pp start" in unimp_text(self.work), PROGRAM_TIMEOUT)

    def tap(self, x, y, line):
        """Taps the screen and waits for a new line of the log."""
        mark = len(self.lines())
        self.qmp.tap(x, y)
        self.wait_line(line, mark)

    def wait_timed(self):
        """Feeds the Drive tab until the program has timed its frames."""

        def timed():
            self.feed(2)
            return any(" ms a frame, " in line for line in self.lines())

        wait_for(self.qemu, timed, PROGRAM_TIMEOUT)

    def navigation(self):
        """From the home screen, the navigation's map; keeps its frame. The Map tile first gives the driving notice,
        whose button takes no tap at first."""

        def map_up():
            self.qmp.tap(455, 450)
            self.feed(3)
            return shows_map(self.frame())

        self.qmp.tap(180, 330)
        self.feed(8)
        wait_for(self.qemu, map_up, PROGRAM_TIMEOUT)
        self.feed(3)
        self.frames.append(self.frame())

    def navigation_and_back(self):
        """The navigation's map, then the dashboard opened again; a frame of each. From and to the home screen."""
        self.navigation()
        mark = len(self.lines())
        self.qmp.tap(54, 450)
        self.wait_line("tile shown", mark)
        self.tap(180, 180, "open")
        self.feed(2)
        self.frames.append(self.frame())
        self.tap(54, 450, "tile shown")


@pytest.fixture(scope="module", params=["gdi", "gpu"])
def dash_key(request, tmp_path_factory):
    """Boots the unit's own files (MICOM responder) with a USB key holding dash.exe as ULC2_recovery.exe and a values
    file, and goes through the dashboard as a driver would: waits for its tile over the home screen's Radio tile,
    rewrites the record in the key image about ten times a second, taps the tile, each tab, then the home button, and
    once the tile is back opens the system settings. Returns the mode, the dashboard's log, the LCD frames (tile on the
    home screen, dashboard opened, Stats and Debug tabs, home screen again, settings), the last sequence written and
    QEMU's error output. The machine has the GPU or not; with it, the Drive tab stays open until the program has timed
    its frames, and before the settings come the navigation's map then the dashboard opened again, each with its frame.
    With MEDIANAV_FRAMES set to a folder, the frames are also kept there, to be looked at."""
    if not (DASH.is_file() and EMMC_TOOLS and UNIT_EMMC.is_file()):
        pytest.skip("dash.exe MIPS build, FAT image tools or eMMC image of the unit's files missing")
    bench = DashBench(tmp_path_factory.mktemp("medianav-dash"), request.param == "gpu")
    try:
        bench.boot()
        bench.frames.append(bench.frame())
        bench.feed(15)
        for x, y, line in ((180, 180, "open"), (455, 450, "Stats"), (685, 450, "Debug")):
            bench.feed(3)  # values live on each page
            bench.tap(x, y, line)
            if line == "open" and bench.gpu:
                bench.wait_timed()
            bench.frames.append(bench.frame())
        bench.feed(3)
        bench.tap(54, 450, "closed")
        bench.wait_line("tile shown", bench.lines().index("closed"))
        bench.frames.append(bench.frame())
        if bench.gpu:
            bench.navigation_and_back()
        bench.tap(617, 330, "tile hidden")  # settings tile, bottom right
        # The tile goes as soon as the settings tile lights up, before the settings are drawn.
        wait_for(bench.qemu, lambda: is_system_settings(bench.frame()), PROGRAM_TIMEOUT)
        bench.frames.append(bench.frame())
    finally:
        stderr = bench.close()
    return request.param, bench.lines(), bench.frames, bench.seq, stderr


# A pixel of the tile's gauge icon (amber) where the Radio tile has its white radio icon, and the colours.
TILE_ICON = (207, 170)
AMBER = (255, 176, 0)


def near(colour, expected, tolerance=12):
    return all(abs(a - b) <= tolerance for a, b in zip(colour, expected, strict=True))


def test_dashboard_on_the_key_opens_from_its_tile_and_follows_the_values_file(dash_key):
    """With the unit's own screens: the dashboard starts hidden and its tile covers the Radio tile of the home
    screen; a tap on the tile opens the dashboard, which follows the records the host rewrites in the key image
    (CE reads the key again at each tick, unbuffered); the home button gives the home screen back with the tile, and the
    tile hides on another screen."""
    mode, log, frames, seq, stderr = dash_key
    assert "window created, off-screen drawing" in log, f"dash log: {log}; qemu: {stderr}"
    seen = [int(line.split()[1]) for line in log if line.startswith("seq ")]
    assert seen[0] == 1 and len(seen) >= 3 and seen[-1] > 50, seen  # a line every 50 records
    assert seen[-1] <= seq
    assert "state no file -> live" in log
    failed = [line for line in log if line.startswith("read:")]
    assert all(line.endswith(", torn") for line in failed), failed  # a record caught while rewritten is dropped
    names = ("tile shown", "tile hidden", "open", "Stats", "Debug", "Home", "closed")
    steps = [line for line in log if line in names]
    again = ["tile shown", "tile hidden"]
    assert steps[: len(names)] == [*names] and steps[-2:] == again, steps
    assert mode == "gpu" or steps == [*names, *again], steps
    assert all(f and f[:2] == (800, 480) for f in frames)
    home, opened, stats, debug, back, *_, settings = frames
    assert len({opened[2], stats[2], debug[2]}) == 3
    assert is_home_screen(home_tile_colours(home)) and near(pixel(home, *TILE_ICON), AMBER)
    assert not is_home_screen(home_tile_colours(opened)) and opened[2] != debug[2]
    assert is_home_screen(home_tile_colours(back)) and near(pixel(back, *TILE_ICON), AMBER)
    assert is_system_settings(settings) and not near(pixel(settings, *TILE_ICON), AMBER)


def test_dashboard_draws_with_the_gpu_beside_the_navigation(dash_key):
    """With the GPU, on the plane that nngnavi.exe set up: no fall back to GDI, and the edges of the Drive tab's arcs
    smooth. The navigation then has its map on the screen, and the dashboard its tab when opened again. Without the GPU,
    GDI draws and says why."""
    mode, log, frames, _seq, _stderr = dash_key
    ready = [line for line in log if line.startswith("gpu: ready in ")]
    fallback = [line for line in log if ", drawing with GDI" in line]
    greys = {pixel(frames[1], x, y) for y in range(20, 400, 20) for x in range(200, 600)}
    if mode == "gdi":
        assert not ready and fallback[0].startswith("gpu: waiting for the navigation"), log
        return
    assert len(ready) == 1 and not fallback, log
    assert any(re.fullmatch(r"gpu: \d+ ms a frame, \d+ triangles", line) for line in log), log
    assert len(greys) > 40  # flat shapes alone have about twenty colours there
    chart, again = frames[5:7]
    assert shows_map(chart)  # drawn on the plane, not left black
    # It opens on the tab it was closed on, Debug, whose button is in reverse.
    assert near(pixel(again, 600, 440), (240, 244, 250), 16) and not near(pixel(again, 160, 440), (240, 244, 250), 16)


def test_dashboard_opened_before_the_navigation_turns_to_the_gpu(tmp_path):
    """Opened from its tile as soon as it shows, and again when the unit puts its home screen back as it starts: the
    dashboard goes on with the GPU once nngnavi.exe has set up the plane, without being closed, and the navigation has
    its map after it."""
    if not (DASH.is_file() and EMMC_TOOLS and UNIT_EMMC.is_file()):
        pytest.skip("dash.exe MIPS build, FAT image tools or eMMC image of the unit's files missing")
    bench = DashBench(tmp_path, gpu=True)

    def ready():
        steps = [line for line in bench.lines() if line in ("tile shown", "tile hidden", "open")]
        if not steps or steps[-1] == "tile shown":
            if is_nav_error_box(bench.frame()):
                bench.qmp.tap(400, 358)
            else:
                bench.qmp.tap(180, 180)
        bench.feed(0.3)
        return any(line.startswith("gpu: ready in ") for line in bench.lines())

    try:
        wait_for(bench.qemu, lambda: "tile shown" in bench.lines(), BOOT_TIMEOUT + PROGRAM_TIMEOUT)
        wait_for(bench.qemu, ready, PROGRAM_TIMEOUT)
        bench.feed(5)
        bench.frames.append(bench.frame())
        bench.tap(54, 450, "tile shown")
        bench.navigation()
    finally:
        bench.close()
    log = bench.lines()
    drive, chart = bench.frames
    waiting = log.index("gpu: waiting for the navigation, drawing with GDI meanwhile")
    turned = next(i for i, line in enumerate(log) if line.startswith("gpu: ready in "))
    assert waiting < turned and log.index("closed") > turned, log
    assert not any(line.endswith(", drawing with GDI") for line in log), log
    assert near(pixel(drive, 160, 440), (240, 244, 250), 16)  # the Drive button, in reverse
    assert shows_map(chart)


@pytest.fixture(scope="module", params=["gdi", "gpu"])
def dash_key_replug(request, tmp_path_factory):
    """Boots the unit's own files with the dashboard key, opens the dashboard from its tile, then pulls the key out
    from the monitor and puts it back after ten seconds, as a board that restarts while the unit runs would, and opens
    the dashboard again. Returns the mode, the dashboard's log lines written before and after the key came back, the LCD
    frames (dashboard opened, key away, key back with the tile shown, dashboard opened again), QEMU's
    unimplemented-feature log and its error output. The machine has the GPU or not."""
    if not (DASH.is_file() and EMMC_TOOLS and UNIT_EMMC.is_file()):
        pytest.skip("dash.exe MIPS build, FAT image tools or eMMC image of the unit's files missing")
    bench = DashBench(tmp_path_factory.mktemp("medianav-dash-replug"), request.param == "gpu")
    try:
        bench.boot()
        bench.tap(180, 180, "open")
        bench.feed(3)
        bench.frames.append(bench.frame())
        mark = len(bench.lines())
        assert bench.qmp.execute("device_del", id="keydev0") == {"return": {}}
        time.sleep(10)
        bench.frames.append(bench.frame())
        monitor(bench.qemu, f"drive_add 0 if=none,id=key1,format=raw,file={bench.image}")
        time.sleep(0.5)
        answer = bench.qmp.execute("device_add", driver="usb-storage", bus="ehci.0", drive="key1", id="keydev1")
        assert answer == {"return": {}}, answer
        bench.wait_line("start", mark)
        bench.wait_tile(mark)
        bench.feed(3)
        bench.frames.append(bench.frame())
        bench.tap(180, 180, "open")
        bench.feed(3)
        bench.frames.append(bench.frame())
    finally:
        stderr = bench.close()
    lines = bench.lines()
    return request.param, lines[:mark], lines[mark:], bench.frames, unimp_text(bench.work), stderr


def test_dashboard_key_pulled_out_and_back_starts_one_dashboard_again(dash_key_replug):
    """Pulled out while the dashboard shows, the key takes the dashboard and its tile away (the unit's own Radio tile
    is back); put back, the launcher starts the dashboard once more, hidden, with its tile over the Radio tile, and it
    opens as the first time. CE
    sends the key no control request outside the standard and mass storage ones, so a vendor request can be kept
    for the laptop."""
    mode, before, after, frames, unimp, stderr = dash_key_replug
    for run in (before, after):
        assert any(line.startswith("gpu: ready in ") for line in run) == (mode == "gpu"), run
    assert after.count("start") == 1, f"dash log after the key came back: {after}; qemu: {stderr}"
    assert after.index("tile shown") < after.index("open"), after
    assert all(f and f[:2] == (800, 480) for f in frames)
    opened, away, back, again = frames
    for shown in (opened, again):
        assert not is_home_screen(home_tile_colours(shown))
        assert near(pixel(shown, 160, 440), (240, 244, 250), 16)  # the selected tab, in reverse
    assert is_home_screen(home_tile_colours(away)) and not near(pixel(away, *TILE_ICON), AMBER)
    assert is_home_screen(home_tile_colours(back)) and near(pixel(back, *TILE_ICON), AMBER)
    assert b"usb-storage: control request" in QEMU.read_bytes(), "QEMU built without vm/qemu-usb-storage-log-control"
    assert "usb-storage: control request" not in unimp, unimp


KEY = VM.parent / "key"


@pytest.fixture(scope="module", params=["writable", "read-only", "full"])
def keydisk_dash(request, tmp_path_factory):
    """Boots with the key disk of the board (key/core) served over NBD by keydisk_host, dash.exe
    as its program and the board's demo record changing ten times a second. Writable: the dashboard's log is copied
    out of the overlay after each write, runs until the log has three `seq` lines (a line every 50 records). Read
    only: the export is write protected, runs 30 s. Full: an overlay of one sector, so CE's writes fail from the
    second one; runs 40 s, then takes two screen dumps 10 s apart. Returns the mode, the log lines, the server's
    output, the serial output, the screen dumps and QEMU's error output."""
    if not (DASH.is_file() and shutil.which("clang-20")):
        pytest.skip("dash.exe MIPS build or clang-20 missing")
    mode = request.param
    work = tmp_path_factory.mktemp("medianav-keydisk")
    host = work / "keydisk_host"
    sources = [KEY / "core" / name for name in ("keydisk.c", "probe.c", "record.c")] + [KEY / "host" / "keydisk_host.c"]
    subprocess.run(["clang-20", "-O1", f"-I{KEY / 'core'}", *map(str, sources), "-o", str(host)], check=True)
    sock = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"medianav-keydisk-{os.getpid()}.sock"
    log, screen, report = work / "dash.log", work / "screen.ppm", work / "report.txt"
    options = {
        "writable": ["--file", f"ULC2_recovery.log={log}", "--file", f"report.txt={report}"],
        "read-only": ["--read-only"],
        "full": ["--slots", "1", "--file", f"ULC2_recovery.log={log}"],
    }[mode]
    with open(work / "serve.out", "w") as out:
        server = subprocess.Popen([str(host), "serve", str(DASH), str(sock), *options], stdout=out, stderr=out)
    deadline = time.monotonic() + 10
    while not sock.exists() and server.poll() is None and time.monotonic() < deadline:
        time.sleep(0.1)
    drive = f"if=none,id=key,format=raw,file=nbd+unix:///?socket={sock}" + (
        ",readonly=on" if mode == "read-only" else ""
    )
    command = qemu_command(work, "-drive", drive, "-device", "usb-storage,bus=ehci.0,drive=key")
    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    text = lambda: log.read_text(errors="replace") if log.exists() else ""  # noqa: E731

    def frame():
        monitor(qemu, f"screendump {screen}")
        time.sleep(1)
        return read_ppm(screen)

    frames = []
    try:
        wait_for(qemu, lambda: "Start Recovery application" in serial_text(work), BOOT_TIMEOUT)
        if mode == "read-only":
            wait_for(qemu, lambda: False, 30)
        elif mode == "full":
            wait_for(qemu, lambda: False, 40)
            frames.append(frame())
            wait_for(qemu, lambda: False, 10)
            frames.append(frame())
        else:
            wait_for(qemu, lambda: len(re.findall(r" seq \d+", text())) >= 3, BOOT_TIMEOUT + PROGRAM_TIMEOUT)
    finally:
        stderr = stop(qemu)
        server.wait(timeout=20)
        sock.unlink(missing_ok=True)
    lines = [line.split(" ", 1)[1] for line in text().replace("\r", "").splitlines() if " " in line]
    served = (work / "serve.out").read_text().splitlines()
    return mode, lines, served, serial_text(work), frames, stderr, report.read_text() if report.exists() else ""


def test_dashboard_reads_the_board_record_from_the_built_key_disk(keydisk_dash):
    """The launcher starts dash.exe from the disk built sector by sector; each tick reads a whole record (frozen by
    its first sector), so no read fails. CE writes only its log: its FAT sector in each copy, the root
    folder and the log's data, all kept in the overlay. Write protected, it still starts and reads, and writes
    nothing. With the overlay full, the first failed write of the log stops dash.exe before it reads the record or
    draws: the reason the board shows the key write protected when it has no overlay."""
    mode, log, served, serial, frames, stderr, _ = keydisk_dash
    assert "Start Recovery application" in serial, f"qemu: {stderr}; server: {served[-3:]}"
    words = served[-1].split()
    counters = dict(zip(words[::2], words[1::2], strict=True))
    assert counters["dropped_writes"] == "0"
    if mode == "full":
        assert int(counters["failed_writes"]) > 0 and int(counters["record_reads"]) == 0, served[-1]
        assert all(f and f[:2] == (800, 480) and not any(f[2]) for f in frames)  # black: nothing drawn
        return
    assert int(counters["record_reads"]) > 100, served[-1]
    written = {int(line.split()[1]) for line in served if line.startswith("write ")}
    if mode == "read-only":
        assert counters["writes"] == "0" and counters["failed_writes"] == "0" and not written and log == []
        return
    assert counters["failed_writes"] == "0"
    # FAT32, one sector a cluster, 128 entries a FAT sector: the root folder is cluster 2, at sector 3120.
    fat = (min(sector for sector in written if sector > 3120) - 3120 + 2) // 128
    assert {2080 + fat, 2600 + fat, 3120} <= written and len(written) <= 6, written
    assert "window created, off-screen drawing" in log and "state no file -> live" in log, log
    seen = [int(line.split()[1]) for line in log if line.startswith("seq ")]
    assert len(seen) >= 3 and seen == sorted(seen) and seen[-1] - seen[0] >= 100, seen
    assert not [line for line in log if line.startswith("read:")], log


def test_board_probe_follows_the_dashboard_reads_and_log(keydisk_dash):
    """The probe's report as the board would show it after a run: the record reads it counted, and the dashboard's
    log read back from the overlay, its last seq line the one copied out."""
    mode, log, _, _, _, _, report = keydisk_dash
    if mode != "writable":
        pytest.skip("the report is taken in the writable run")
    assert report.startswith("dCipher MediaNav key: what the board saw"), report
    reads = int(re.search(r"record: (\d+) reads", report).group(1))
    seq_lines = [line for line in log if line.startswith("seq ")]
    assert reads > 100 and "dashboard read failures 0" in report and "over 500 ms" in report, report
    found = re.search(r"seq lines (\d+) \(last seq (\d+)\)", report)
    assert int(found.group(1)) == len(seq_lines) and found.group(2) == seq_lines[-1].split()[1], report


@pytest.fixture(scope="module")
def micom_exchange(tmp_path_factory):
    """Boots with micom=on and a table, and micomtest.exe as \\Storage Card\\System\\UpgradeManager.exe; returns its
    log, the frames the guest sent on UART1, the unimp log and QEMU's error output."""
    if not (MICOMTEST.is_file() and EMMC_TOOLS):
        pytest.skip("micomtest.exe MIPS build or eMMC image tools missing")
    micom = load_tool("micom")
    work = tmp_path_factory.mktemp("medianav-micom")
    system = work / "unit" / "Storage Card" / "System"
    system.mkdir(parents=True)
    shutil.copyfile(MICOMTEST, system / "UpgradeManager.exe")
    image, table = work / "emmc.img", work / "micom.txt"
    start = load_make_emmc().build(work / "unit", image, [33, 33, 33, 33])[0][0]
    micom.write_table(table, {(2, 0x10): bytes.fromhex("c0ffee"), (3, 0x30): bytes(range(40))}, boot_flags=0x14)
    command = qemu_command(
        work,
        "-drive",
        f"if=none,id=emmc,format=raw,file={image}",
        machine=f"medianav,micom=on,micom-table={table}",
    )
    command[command.index(f"file:{work / 'uart2.txt'}") - 2] = f"file:{work / 'uart1.bin'}"
    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        wait_for(qemu, lambda: "Start launcher" in serial_text(work), BOOT_TIMEOUT)
        wait_for(qemu, lambda: "exit" in program_log(image, start), PROGRAM_TIMEOUT)
    finally:
        stderr = stop(qemu)
    log = {}
    for line in program_log(image, start).replace("\r", "").splitlines():
        name, _, value = line.partition(" ")[2].partition(":")
        if _:
            log[name] = bytes.fromhex(value)
    sent = micom.decode((work / "uart1.bin").read_bytes())
    return log, sent, (work / "unimp.log").read_text(), stderr


def test_micom_responder_answers_as_micom_manager_expects(micom_exchange):
    micom = load_tool("micom")
    log, _, _, stderr = micom_exchange
    assert log, f"micomtest.exe wrote no answer; qemu: {stderr}"
    answer = lambda manager, group, command, payload: micom.encode(micom.Frame(manager, group, command, payload))  # noqa: E731
    assert log["ack"] == b"\xa6"
    assert log["read"] == answer(2, 0xD, 3, bytes.fromhex("c0ffee"))
    assert log["short"] == answer(2, 0xD, 6, bytes.fromhex("c0ffee000000"))  # padded to the length asked
    assert log["missing"] == log["again"] == answer(2, 0xD, 4, bytes(4))
    assert log["long"] == answer(3, 0xD, 40, bytes(range(40)))  # more than the 16-byte receive FIFO
    assert log["write"] == b"\xa6"
    assert log["readback"] == answer(2, 0xD, 2, b"\x12\x34")  # the write was stored
    assert log["boot"] == b"\xa6" + answer(1, 2, 0, b"\x14\x00")  # boot flags of the table, little-endian
    assert log["badxor"] == b""


def test_micom_responder_leaves_the_uart_capture_whole(micom_exchange):
    _, sent, unimp, _ = micom_exchange
    kinds = [kind for kind, _ in sent]
    assert kinds.count("frame") == 9 and kinds.count("bad") == 1, sent  # every exchange but badxor
    assert "MICOM frame 11 ff 00 with XOR" in unimp  # -d guest_errors reports the spoiled frame
    assert unimp.count("MICOM item 2:0x40 (4 bytes) not in the table") == 1  # logged once, not on the second read
    assert "MICOM item 2:0x10" not in unimp


# Centres of the label bands of the home screen's six tiles (two rows of three), on the 800 x 480 LCD.
HOME_TILES = [(x, y) for y in (220, 368) for x in (110, 330, 550)]


def home_tile_colours(frame):
    """Colours at the centres of the home screen's tile labels, None without a full 800 x 480 frame."""
    if not frame or frame[:2] != (800, 480):
        return None
    pixels = frame[2]
    return [tuple(pixels[(y * 800 + x) * 3 : (y * 800 + x) * 3 + 3]) for x, y in HOME_TILES]


def is_home_screen(colours):
    """The six tile bands are coloured and mostly different; the radio code screen has grey keys there."""
    return bool(colours) and all(max(c) - min(c) > 20 for c in colours) and len(set(colours)) >= 5


def test_home_screen_check_tells_the_tiles_from_the_code_screen():
    tiles = [(82, 69, 0), (90, 28, 0), (90, 0, 66), (0, 85, 82), (0, 81, 90), (0, 32, 90)]
    assert is_home_screen(tiles)
    assert not is_home_screen([(57, 56, 57)] * 6)  # keypad of the radio code screen
    assert not is_home_screen([(0, 0, 0)] * 6)
    assert not is_home_screen(None)
    frame = bytearray(800 * 480 * 3)
    for (x, y), colour in zip(HOME_TILES, tiles, strict=True):
        frame[(y * 800 + x) * 3 : (y * 800 + x) * 3 + 3] = bytes(colour)
    assert home_tile_colours((800, 480, bytes(frame))) == tiles
    assert home_tile_colours((640, 480, bytes(frame))) is None


def disktest_finished(log):
    """True once disktest.exe has logged its last line, or a failure."""
    ends = ("exit", "failed", "no memory", "short read", "mismatch")
    return any(end in line for line in log.splitlines() for end in ends)


def disktest_pattern(size):
    """The bytes disktest.c writes: (i * 7 + (i >> 9)) & 0xff."""
    return bytes((i * 7 + (i >> 9)) & 0xFF for i in range(size))


@pytest.mark.skipif(not (DISKTEST.is_file() and EMMC_TOOLS), reason="disktest.exe MIPS build or eMMC tools missing")
def test_large_file_round_trip_on_the_emmc(tmp_path):
    """disktest.exe writes 200 KiB in one call and flushes: the unit's storage driver sends a SET_BLOCK_COUNT
    multiple-block write through its two 16 KiB DMA buffers. The write must end (the card leaves the receive state
    after the counted blocks, the DMA descriptors finish one at a time), read back the same, and leave the volume
    usable for a second file."""
    system = tmp_path / "unit" / "Storage Card" / "System"
    system.mkdir(parents=True)
    shutil.copyfile(DISKTEST, system / "UpgradeManager.exe")
    image = tmp_path / "emmc.img"
    start = load_make_emmc().build(tmp_path / "unit", image, [33, 33, 33, 33])[0][0]
    command = qemu_command(tmp_path, "-drive", f"if=none,id=emmc,format=raw,file={image}")
    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        wait_for(qemu, lambda: "Start launcher" in serial_text(tmp_path), BOOT_TIMEOUT)
        wait_for(qemu, lambda: disktest_finished(program_log(image, start)), PROGRAM_TIMEOUT)
    finally:
        stderr = stop(qemu)
    steps = [line.split(" ", 1)[1] for line in program_log(image, start).splitlines() if " " in line]
    assert steps == ["start", f"written {200 * 1024}", "flushed", "read ok", "second ok", "exit"], (
        f"log {steps}; qemu: {stderr}"
    )
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
    data = subprocess.run(
        ["mtype", "-i", f"{image}@@{start * 512}", "::/System/disktest.dat"], capture_output=True, check=True, env=env
    ).stdout
    assert data == disktest_pattern(200 * 1024)
    assert LOST_DMA_INTERRUPT not in (tmp_path / "unimp.log").read_text(errors="replace")


@pytest.mark.skipif(not UNIT_EMMC.is_file(), reason="eMMC image of the unit's files missing")
def test_micom_manager_starts_appmain_with_the_responder(tmp_path):
    """The unit's own files: MicomManager restores the DTC table, polls the MICOM until the boot frame, reads the
    configuration and starts AppMain, with no command left unanswered. With the code flag set, the anti-theft
    timer is not armed, the unit stays unlocked and AppMain draws its home screen, after starting Blue.exe."""
    table = tmp_path / "micom.txt"
    load_tool("micom").write_table(table, {}, boot_flags=0x4)
    screen = tmp_path / "screen.ppm"
    command = qemu_command(
        tmp_path,
        "-drive",
        f"if=none,id=emmc,format=raw,file={UNIT_EMMC},snapshot=on",
        machine=f"medianav,micom=on,micom-table={table}",
    )

    def home_shown():
        monitor(qemu, f"screendump {screen}")
        time.sleep(1)
        unlocked = "m_bIsLocked-0" in serial_text(tmp_path)
        return unlocked and is_home_screen(home_tile_colours(read_ppm(screen)))

    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        wait_for(qemu, lambda: "[AppMain]" in serial_text(tmp_path), BOOT_TIMEOUT + PROGRAM_TIMEOUT)
        wait_for(qemu, home_shown, PROGRAM_TIMEOUT)
        wait_for(qemu, lambda: "Blue.exe excute!!" in serial_text(tmp_path), PROGRAM_TIMEOUT)
    finally:
        stderr = stop(qemu)
    lines = serial_text(tmp_path).replace("\r", "").splitlines()
    first = lambda text: next((i for i, line in enumerate(lines) if text in line), None)  # noqa: E731
    steps = [first(text) for text in ("Restore DTC table to MICOM", "OK Read boot logo type from Micom", "[AppMain]")]
    assert None not in steps, f"steps {steps}; qemu: {stderr}; serial tail: {lines[-5:]}"
    assert steps == sorted(steps)
    assert not any("TIMEOUT!!!" in line for line in lines)
    assert not any("FCODE TIMEOUT" in line for line in lines)
    assert any("m_bIsLocked-0" in line for line in lines)
    # AppMain's WM_CREATE starts Blue.exe and only returns once CreateProcessW does.
    assert any("Blue.exe excute!!" in line for line in lines)
    colours = home_tile_colours(read_ppm(screen))
    assert is_home_screen(colours), f"tile colours {colours}"


def pixel(frame, x, y):
    width, _, pixels = frame
    return tuple(pixels[(y * width + x) * 3 : (y * width + x) * 3 + 3])


def is_nav_error_box(frame):
    """The grey body of the "Nav / System Error" box AppMain shows over the home screen when nngnavi.exe fails."""
    if not frame or frame[:2] != (800, 480):
        return False
    body = [pixel(frame, x, 250) for x in (200, 600)]
    return all(max(c) - min(c) < 8 and 40 < sum(c) / 3 < 80 for c in body)


def is_system_settings(frame):
    """The system settings page: blue page-up and page-down buttons at the right edge, no home tiles."""
    if not frame or frame[:2] != (800, 480):
        return False
    arrows = [pixel(frame, 757, y) for y in (160, 330)]
    return all(b > 60 and r < 20 for r, _, b in arrows) and not is_home_screen(home_tile_colours(frame))


def test_screen_checks_tell_the_error_box_and_the_settings_apart():
    def frame_with(points):
        frame = bytearray(800 * 480 * 3)
        for (x, y), colour in points.items():
            frame[(y * 800 + x) * 3 : (y * 800 + x) * 3 + 3] = bytes(colour)
        return (800, 480, bytes(frame))

    box = frame_with({(200, 250): (57, 60, 57), (600, 250): (57, 60, 57)})
    settings = frame_with({(757, 160): (0, 32, 90), (757, 330): (0, 32, 90)})
    assert is_nav_error_box(box) and not is_system_settings(box)
    assert is_system_settings(settings) and not is_nav_error_box(settings)
    assert not is_nav_error_box(frame_with({})) and not is_system_settings(frame_with({}))
    assert not is_nav_error_box(None) and not is_system_settings((640, 480, b""))


class Qmp:
    """Minimal QMP client: commands and their answers, events skipped."""

    def __init__(self, port):
        deadline = time.monotonic() + 10
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port))
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)
        self.file = self.sock.makefile("rw")
        self.file.readline()  # greeting
        self.execute("qmp_capabilities")

    def execute(self, command, **arguments):
        self.file.write(json.dumps({"execute": command, "arguments": arguments}) + "\n")
        self.file.flush()
        while True:
            answer = json.loads(self.file.readline())
            if "return" in answer or "error" in answer:
                return answer

    def tap(self, x, y):
        """Left button down then up at a pixel of the 800 x 480 panel (absolute axes span 0 to 0x7fff)."""
        position = [
            {"type": "abs", "data": {"axis": "x", "value": x * 0x7FFF // 799}},
            {"type": "abs", "data": {"axis": "y", "value": y * 0x7FFF // 479}},
        ]
        for down in (True, False):
            button = {"type": "btn", "data": {"down": down, "button": "left"}}
            answer = self.execute("input-send-event", events=[*position, button])
            assert answer == {"return": {}}, answer
            time.sleep(0.3)

    def close(self):
        self.sock.close()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


RICH_CURSOR = -239
ALPHA_CURSOR = -314


class Rfb:
    """Minimal VNC client: no security, the server's pixel format (32 bits per pixel), no framebuffer requests."""

    def __init__(self, path, encodings):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(str(path))
        self.sock.settimeout(PROGRAM_TIMEOUT)
        self.read(12)
        self.sock.sendall(b"RFB 003.008\n")
        assert 1 in self.read(self.read(1)[0]), "no 'None' security type"
        self.sock.sendall(b"\x01")
        assert self.read(4) == bytes(4)
        self.sock.sendall(b"\x01")  # shared
        self.read(20)
        self.read(struct.unpack(">I", self.read(4))[0])
        self.sock.sendall(struct.pack(f">BBH{len(encodings)}i", 2, 0, len(encodings), *encodings))

    def read(self, size):
        data = b""
        while len(data) < size:
            chunk = self.sock.recv(size - len(data))
            assert chunk, "server closed the connection"
            data += chunk
        return data

    def cursor(self):
        """Waits for the first cursor rectangle: (encoding, hot spot, size, number of opaque pixels)."""
        while True:
            kind = self.read(1)[0]
            assert kind == 0, f"unexpected server message {kind}"
            self.read(1)
            for _ in range(struct.unpack(">H", self.read(2))[0]):
                hot_x, hot_y, width, height, encoding = struct.unpack(">HHHHi", self.read(12))
                if encoding == RICH_CURSOR:
                    self.read(width * height * 4)
                    mask = self.read((width + 7) // 8 * height)
                    return encoding, (hot_x, hot_y), (width, height), sum(bin(b).count("1") for b in mask)
                if encoding == ALPHA_CURSOR:
                    self.read(4)  # pixel encoding, raw
                    pixels = self.read(width * height * 4)
                    opaque = sum(1 for i in range(3, len(pixels), 4) if pixels[i])
                    return encoding, (hot_x, hot_y), (width, height), opaque
                raise AssertionError(f"unexpected rectangle encoding {encoding}")

    def close(self):
        self.sock.close()


def test_vnc_clients_get_a_host_side_pointer(tmp_path):
    """The machine defines a pointer for display clients from the first display refresh, so a VNC viewer shows
    where a click lands; it is the client that draws it, in either cursor encoding."""
    vnc = tmp_path / "vnc.sock"
    command = qemu_command(tmp_path)
    command[command.index("-display") + 1] = f"vnc=unix:{vnc}"
    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        assert wait_for(qemu, vnc.exists, 10), "no VNC socket"
        for encoding in (RICH_CURSOR, ALPHA_CURSOR):
            client = Rfb(vnc, [0, encoding])
            try:
                got, hot, size, opaque = client.cursor()
            finally:
                client.close()
            assert got == encoding
            assert size == (32, 32) and hot[0] < 4 and hot[1] < 4  # arrow, hot spot at its tip
            assert 20 < opaque < 32 * 32 // 2
    finally:
        stop(qemu)


@pytest.mark.skipif(not UNIT_EMMC.is_file(), reason="eMMC image of the unit's files missing")
def test_touch_closes_the_nav_error_box_then_opens_the_settings(tmp_path):
    """Taps through QMP reach AppMain as the unit's touch panel would: OK closes the "Nav / System Error" box that
    nngnavi.exe's failure leaves over the home screen, and the settings tile opens the system settings."""
    table = tmp_path / "micom.txt"
    load_tool("micom").write_table(table, {}, boot_flags=0x4)
    screen = tmp_path / "screen.ppm"
    port = free_port()
    command = qemu_command(
        tmp_path,
        "-drive",
        f"if=none,id=emmc,format=raw,file={UNIT_EMMC},snapshot=on",
        "-qmp",
        f"tcp:127.0.0.1:{port},server=on,wait=off",
        machine=f"medianav,micom=on,micom-table={table}",
    )

    def home(frame):
        return is_home_screen(home_tile_colours(frame))

    def shown(check):
        def condition():
            monitor(qemu, f"screendump {screen}")
            time.sleep(1)
            return check(read_ppm(screen))

        return condition

    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    qmp = None
    try:
        qmp = Qmp(port)
        # The home screen shows first and the box comes over it later: a tap before the box would be lost.
        boxed = wait_for(qemu, shown(is_nav_error_box), BOOT_TIMEOUT + 2 * PROGRAM_TIMEOUT)
        assert boxed, "no Nav / System Error box: if nngnavi.exe no longer fails, tap the settings tile at once"
        qmp.tap(400, 358)  # OK
        uncovered = wait_for(qemu, shown(home), PROGRAM_TIMEOUT)
        assert uncovered, f"home screen not uncovered: {home_tile_colours(read_ppm(screen))}"
        qmp.tap(617, 330)  # settings tile, bottom right
        assert wait_for(qemu, shown(is_system_settings), PROGRAM_TIMEOUT), "system settings not opened"
    finally:
        if qmp:
            qmp.close()
        stop(qemu)


@pytest.mark.parametrize(
    ("table", "machine", "message"),
    [
        ("item 16 0x01 00", "medianav,micom=on", ':1: cannot read "item 16 0x01 00"'),
        ("item 1 0x01 0", "medianav,micom=on", ':1: cannot read "item 1 0x01 0"'),
        ("item 1 0x01 zz", "medianav,micom=on", ':1: bad hex "zz"'),
        ("boot 10000", "medianav,micom=on", ':1: cannot read "boot 10000"'),
        ("boot 0014", "medianav", "micom-table needs micom=on"),
    ],
)
def test_machine_refuses_a_bad_micom_table(tmp_path, table, machine, message):
    path = tmp_path / "micom.txt"
    path.write_text(f"{table}\n")
    command = qemu_command(tmp_path, machine=f"{machine},micom-table={path}")
    result = subprocess.run(command, check=False, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    assert result.returncode != 0
    assert message in result.stderr.decode(errors="replace")


def test_machine_refuses_mali_dump_without_the_gpu(tmp_path):
    command = qemu_command(tmp_path, machine=f"medianav,mali-dump={tmp_path}")
    result = subprocess.run(command, check=False, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    assert result.returncode != 0
    assert "mali-dump needs mali=on" in result.stderr.decode(errors="replace")


# What gltest.c draws: clear colours per scene as the PP job packs them (alpha, blue, green, red from the top byte),
# triangle corners, quad positions and texture coordinates, the triangle's colour as 16-bit floats, and the 2 x 2
# texture as the unit's library lays it out in a 16 x 16 block: (0, 0), (1, 0), (1, 1), (0, 1).
GLTEST_CLEARS = [0xFF3366CC, 0xFF99331A, 0xFFCC9966, 0xFF663399, 0xFF99CC33, 0xFF6699CC, 0xFF993366]
GLTEST_SCENES = (1, 2, 3, 4, 5, 6, 7)
GLTEST_TRIANGLE = [-0.5, -0.5, 0.5, -0.5, 0.0, 0.5]
GLTEST_QUAD_XY = [-1.0, -1.0, 1.0, -1.0, -1.0, 1.0, 1.0, 1.0]
GLTEST_QUAD_UV = [0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 1.0]
GLTEST_COLOUR = struct.pack("<4H", 0x3266, 0x3B33, 0x3666, 0x3C00)
GLTEST_TEXELS = bytes.fromhex("ff0000ff00ff00ffffffffff0000ffff")
# Scene 4's quads in order, depth test LEQUAL: x from and to (full height), z, colour, depth written.
GLTEST_DEPTH_QUADS = [
    ((-1.0, 0.0), -0.5, (1.0, 0.25, 0.0), True),
    ((-1.0, 1.0), 0.5, (0.0, 0.75, 0.0), True),
    ((-1.0, 1.0), 0.0, (1.0, 1.0, 1.0), False),
    ((-1.0, 1.0), 0.2, (0.125, 0.5, 1.0), False),
]
# Scene 6's strip: x of slice edge i as the compiler computes -1.0f + i / 100.0f in single precision, y from -1 (bottom
# vertex) to 0.5 (top vertex); its colour.
GLTEST_STRIP_SLICES = 200
GLTEST_STRIP_TOP = 0.5
GLTEST_STRIP_COLOUR = (0.375, 0.625, 0.875, 1.0)
# Scene 7: its 2 x 2 texture in 5-6-5 (red, green, then blue, magenta, bottom line first), and the primitive_setup
# word of each draw as the unit's libMali writes it: culling the back faces, the front faces, both.
GLTEST_CULL_TEXELS = struct.pack("<4H", 0xF800, 0x07E0, 0x001F, 0xF81F)
GLTEST_CULL_SETUPS = [0x22000, 0x42000, 0x62000]
LCD_POOL = range(0x30000000, 0x38000000)


def single(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def gltest_strip():
    """Scene 6's vertices, x and y each."""
    xs = [single(-1.0 + single(i / 100)) for i in range(GLTEST_STRIP_SLICES + 1)]
    return [v for x in xs for v in (x, -1.0, x, GLTEST_STRIP_TOP)]


def gltest_finished(log):
    """True once gltest.exe has logged its last line."""
    return any(line.endswith(" exit") for line in log.splitlines())


def gltest_image(work, *markers):
    """eMMC image with gltest.exe as System\\UpgradeManager.exe and the marker files named; returns the image and
    its first volume's start sector."""
    system = work / "unit" / "Storage Card" / "System"
    system.mkdir(parents=True)
    shutil.copyfile(GLTEST, system / "UpgradeManager.exe")
    for marker in markers:
        (system / marker).write_bytes(b"")
    image = work / "emmc.img"
    return image, load_make_emmc().build(work / "unit", image, [33, 33, 33, 33])[0][0]


def rgb565(clear):
    """Pixel that the PP model writes for a clear colour: the top bits of each channel."""
    r, g, b = clear & 0xFF, (clear >> 8) & 0xFF, (clear >> 16) & 0xFF
    return (r >> 3) << 11 | (g >> 2) << 5 | b >> 3


def lcd_rgb(pixel):
    """Red, green and blue bytes that the LCD model shows for a 5-6-5 pixel (top bits repeated below)."""
    r, g, b = pixel >> 11, (pixel >> 5) & 63, pixel & 31
    return bytes([r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2])


FRAME_PIXELS = 800 * 480


def lcd_frame(pixels):
    """Bytes of the screen dump for a frame of 5-6-5 pixels."""
    lcd = {p: lcd_rgb(p) for p in set(pixels)}
    return b"".join(lcd[p] for p in pixels)


def float565(rgba):
    """Pixel that the PP model writes for a colour from 0 to 1: rounded to 8 bits, then the top bits of each."""
    r, g, b = (round(min(max(c, 0.0), 1.0) * 255) for c in rgba[:3])
    return (r >> 3) << 11 | (g >> 2) << 5 | b >> 3


def gltest_scene(n):
    """The frame that gltest's scene n should leave in its draw buffer, top line first, as 5-6-5 pixels: from the
    scene's own constants, a pixel being drawn when its centre is inside the triangle (none of the three edges goes
    through a pixel centre)."""
    clear = rgb565(GLTEST_CLEARS[n - 1])
    if n == 1:
        return [clear] * FRAME_PIXELS
    if n == 2:
        # Window corners in half pixels (y down), so that a pixel centre (x + 0.5, y + 0.5) is (2x + 1, 2y + 1).
        xy = GLTEST_TRIANGLE
        corners = [(round((xy[i] + 1) * 800), round((1 - xy[i + 1]) * 480)) for i in (0, 2, 4)]
        colour = float565(struct.unpack("<4e", GLTEST_COLOUR))
        return [colour if covers(corners, 2 * x + 1, 2 * y + 1) else clear for y in range(480) for x in range(800)]
    if n == 4:
        return [depth_scene_half(x >= 400) for _ in range(480) for x in range(800)]
    if n == 5:
        return [float565(linear_sample((x + 0.5) / 800, 1 - (y + 0.5) / 480)) for y in range(480) for x in range(800)]
    if n == 7:
        # The top left and bottom right quadrants show the texture, nearest, (0, 0) at each quadrant's bottom left.
        red, green, blue, magenta = struct.unpack("<4H", GLTEST_CULL_TEXELS)
        quadrant = ((blue, magenta), (red, green))

        def pixel(x, y):
            if (x >= 400) != (y >= 240):
                return clear
            return quadrant[y % 240 >= 120][x % 400 >= 200]

        return [pixel(x, y) for y in range(480) for x in range(800)]
    if n == 6:
        # The slices tile the rectangle from the left edge to the right one and from the bottom up to y = 0.5, a line
        # between pixels: every pixel centre below it is in exactly one triangle or on an edge between two.
        top = round((1 - GLTEST_STRIP_TOP) * 240)
        return [clear] * (800 * top) + [float565(GLTEST_STRIP_COLOUR)] * (800 * (480 - top))
    # Texture coordinate (0, 0) at the bottom left: texel row 0 (red, green) below the middle, row 1 (blue, white)
    # above it.
    texels = [float565([b / 255 for b in GLTEST_TEXELS[i : i + 4]]) for i in range(0, 16, 4)]
    red, green, white, blue = texels  # memory order of a 2 x 2 texture in blocks: (0, 0), (1, 0), (1, 1), (0, 1)
    return [((blue, white) if y < 240 else (red, green))[x >= 400] for y in range(480) for x in range(800)]


def depth_scene_half(right):
    """The pixel of scene 4 in its left or right half: depth cleared to 1, each quad that covers the half passing
    when its window depth is less than or equal to the depth there, and writing it when it does."""
    colour, depth = rgb565(GLTEST_CLEARS[3]), 1.0
    for (x0, x1), z, rgb, write in GLTEST_DEPTH_QUADS:
        if (x1 > 0 if right else x0 < 0) and (1 + z) / 2 <= depth:
            colour = float565([*rgb, 1.0])
            depth = (1 + z) / 2 if write else depth
    return colour


def linear_sample(u, v):
    """Scene 5's texture at (u, v), linear filtering: the four texels around the point, weighed by distance to their
    centres, clamped to the edge."""
    texel = {(x, y): [b / 255 for b in GLTEST_TEXELS[4 * i : 4 * i + 4]] for i, (x, y) in enumerate(BLOCK_ORDER)}

    def around(c):
        scaled = 2 * c - 0.5
        if not scaled > 0:
            return 0, 0, 0.0
        if scaled >= 1:
            return 1, 1, 0.0
        return 0, 1, scaled

    x0, x1, wx = around(u)
    y0, y1, wy = around(v)
    top = [a + (b - a) * wx for a, b in zip(texel[x0, y0], texel[x1, y0], strict=True)]
    bottom = [a + (b - a) * wx for a, b in zip(texel[x0, y1], texel[x1, y1], strict=True)]
    return [a + (b - a) * wy for a, b in zip(top, bottom, strict=True)]


# Texel coordinates of a 2 x 2 texture in memory order (16 x 16 blocks).
BLOCK_ORDER = [(0, 0), (1, 0), (1, 1), (0, 1)]


def readback_rgba(pixel):
    """Bytes that the unit's glReadPixels returns for a 5-6-5 pixel: each channel scaled to 0-255 and rounded."""
    r, g, b = pixel >> 11, (pixel >> 5) & 63, pixel & 31
    return bytes([(r * 255 + 15) // 31, (g * 255 + 31) // 63, (b * 255 + 15) // 31, 0xFF])


def run_gltest(work, readback):
    """gltest.exe as System\\UpgradeManager.exe with mali=on,mali-dump; returns its log, the snapshots by scene (its
    GP job, then its PP job: the library may start the GP job of a scene before the PP job of the scene before), the
    image and its first volume's start sector, and QEMU's error output."""
    image, start = gltest_image(work, *(["gltest.readback"] if readback else []))
    dump = work / "dump"
    dump.mkdir()
    command = qemu_command(
        work, "-drive", f"if=none,id=emmc,format=raw,file={image}", machine=f"medianav,mali=on,mali-dump={dump}"
    )
    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        wait_for(qemu, lambda: "Start launcher" in serial_text(work), BOOT_TIMEOUT)
        wait_for(qemu, lambda: gltest_finished(program_log(image, start)), PROGRAM_TIMEOUT)
    finally:
        stderr = stop(qemu)
    mali_dump = load_tool("mali_dump")
    paths = sorted(dump.glob("job-*.bin"))
    gp, pp = ([mali_dump.load(p) for p in paths if p.name.endswith(f"-{core}.bin")] for core in ("gp", "pp"))
    jobs = [job for pair in zip(gp, pp, strict=False) for job in pair] + gp[len(pp) :] + pp[len(gp) :]
    return program_log(image, start), jobs, image, start, stderr


@pytest.fixture(scope="module")
def gltest_gpu(tmp_path_factory):
    if not (GLTEST.is_file() and EMMC_TOOLS):
        pytest.skip("gltest.exe MIPS build or eMMC image tools missing")
    return run_gltest(tmp_path_factory.mktemp("medianav-gltest"), readback=False)


def log_steps(log):
    return [line.split(" ", 1)[1] for line in log.splitlines() if " " in line]


def floats_at(snapshot, stream, vertices):
    return [
        struct.unpack("<f", snapshot.read(stream.va + v * stream.stride + 4 * c, 4))[0]
        for v in range(vertices)
        for c in range(stream.components)
    ]


def test_gltest_renders_its_scenes_through_the_unit_libraries(gltest_gpu):
    """The unit's libEGL.dll and libGLESv2.dll start on our window, compile and link the three programs, and the seven
    scenes give one GP job and one PP job each."""
    log, jobs, _, _, stderr = gltest_gpu
    steps = log_steps(log)
    assert steps[-2:] == ["scenes done", "exit"], f"log {steps}; qemu: {stderr}"
    assert "gl renderer Mali-200" in steps and "surface 800x480" in steps
    assert [s.split(":")[0] for s in steps if "compiled" in s or "linked" in s] == [
        "vertex shader compiled 1",
        "fragment shader compiled 1",
        "flat program linked 1",
        "vertex shader compiled 1",
        "fragment shader compiled 1",
        "textured program linked 1",
        "vertex shader compiled 1",
        "fragment shader compiled 1",
        "opaque program linked 1",
    ]
    mali_dump = load_tool("mali_dump")
    assert [j.core for j in jobs] == [mali_dump.CORE_GP, mali_dump.CORE_PP] * len(GLTEST_SCENES)


def test_gltest_pp_jobs_clear_to_each_scene_colour(gltest_gpu):
    """Each PP job clears to its scene's colour and depth 1.0 (24 bits) and writes RGB565 lines of 800 pixels into a
    draw buffer of the LCD pool, three buffers in turn."""
    _, jobs, _, _, _ = gltest_gpu
    mali_dump = load_tool("mali_dump")
    pp = [mali_dump.pp_job(j) for j in jobs[1::2]]
    assert [job.frame["clear_color"] for job in pp] == GLTEST_CLEARS
    assert [job.frame["clear_depth"] for job in pp] == [0xFFFFFF] * len(GLTEST_SCENES)
    targets = []
    for job in pp:
        (wb,) = job.writebacks
        assert (mali_dump.PIXEL_FORMATS[wb.pixel_format], wb.layout, wb.pitch) == ("B5G6R5", 0, 1600)
        assert wb.pa in LCD_POOL
        targets.append(wb.pa)
    assert len(set(targets)) == 3 and targets[3:] == targets[: len(targets) - 3]


def test_gltest_gp_jobs_hold_each_scene(gltest_gpu):
    """Scene 1 (clear only) has no vertex shader commands; scene 2 one draw of the three triangle corners with the
    colour in the fragment uniforms; scene 3 one draw of the four quad corners and texture coordinates, with the
    texture's texels in memory."""
    _, jobs, _, _, _ = gltest_gpu
    mali_dump = load_tool("mali_dump")
    clear, flat, textured = (mali_dump.gp_job(j) for j in jobs[0:6:2])
    assert clear.vs == [] and clear.draws == []
    (draw,) = flat.draws
    assert (draw.vertices, draw.attributes) == (3, 1)
    assert floats_at(jobs[2], draw.streams[0], 3) == GLTEST_TRIANGLE
    ((_, uniforms),) = flat.uniforms.items()
    assert uniforms[:8] == GLTEST_COLOUR
    assert sorted(s.kind for s in flat.shaders) == ["fragment", "vertex"]
    (draw,) = textured.draws
    assert (draw.vertices, draw.attributes, draw.varyings) == (4, 2, 2)
    assert floats_at(jobs[4], draw.streams[0], 4) == GLTEST_QUAD_XY
    assert floats_at(jobs[4], draw.streams[1], 4) == GLTEST_QUAD_UV
    ((texture,),) = textured.textures.values()
    assert (mali_dump.TEXEL_FORMATS[texture.format], mali_dump.TEX_LAYOUTS[texture.layout]) == (
        "RGBA8888",
        "16x16 blocks",
    )
    assert jobs[4].read(texture.va, 16) == GLTEST_TEXELS
    assert flat.problems == textured.problems == []


def test_gltest_gp_jobs_hold_the_depth_and_linear_scenes(gltest_gpu):
    """Scene 4: one draw per quad with its corners and z, render state depth word 0x37 (LEQUAL, depth written, near
    and far clipping off) for the two quads that write their depth and 0x36 for the two that do not; word 10 is 1
    without varyings. Scene 5: scene 3's texture with descriptor bits 75-76 cleared (linear, not nearest), no mipmap
    filter, and its quad as the frame's only draw."""
    _, jobs, _, _, _ = gltest_gpu
    mali_dump = load_tool("mali_dump")
    depth, linear = mali_dump.gp_job(jobs[6]), mali_dump.gp_job(jobs[8])
    assert len(depth.draws) == len(GLTEST_DEPTH_QUADS)
    for draw, ((x0, x1), z, _, _) in zip(depth.draws, GLTEST_DEPTH_QUADS, strict=True):
        assert (draw.vertices, draw.attributes) == (4, 1)
        assert floats_at(jobs[6], draw.streams[0], 4) == pytest.approx([x0, -1, z, x1, -1, z, x0, 1, z, x1, 1, z])
    words = [w for _, w in depth.rsws]
    assert [w[3] for w in words] == [0x37 if write else 0x36 for *_, write in GLTEST_DEPTH_QUADS]
    assert [(w[10], w[15]) for w in words] == [(1, 0)] * len(GLTEST_DEPTH_QUADS)
    (draw,) = linear.draws
    assert floats_at(jobs[8], draw.streams[1], 4) == GLTEST_QUAD_UV
    descriptors = []
    for gp, snapshot in ((mali_dump.gp_job(jobs[4]), jobs[4]), (linear, jobs[8])):
        ((texture,),) = gp.textures.values()
        descriptors.append(snapshot.words(texture.descriptor, 4)[2])
        assert snapshot.read(texture.va, 16) == GLTEST_TEXELS
    assert [(d >> 9 & 3, d >> 11 & 3) for d in descriptors] == [(0, 3), (0, 0)]
    assert [mali_dump.plbu_name(c) for c in linear.plbu if mali_dump.plbu_name(c).startswith("draw")] == ["draw_arrays"]
    assert depth.problems == linear.problems == []


def test_gltest_gp_job_holds_the_dense_strip(gltest_gpu):
    """Scene 6: one draw of the strip's 402 vertices, as the compiler laid out gltest's constants, in one PLBU
    draw_arrays."""
    _, jobs, _, _, _ = gltest_gpu
    mali_dump = load_tool("mali_dump")
    job = mali_dump.gp_job(jobs[10])
    (draw,) = job.draws
    assert (draw.vertices, draw.attributes) == (2 * (GLTEST_STRIP_SLICES + 1), 1)
    assert floats_at(jobs[10], draw.streams[0], draw.vertices) == gltest_strip()
    assert [mali_dump.plbu_name(c) for c in job.plbu if mali_dump.plbu_name(c).startswith("draw")] == ["draw_arrays"]
    assert job.problems == []


def test_gltest_gp_job_culls_faces(gltest_gpu):
    """Scene 7: three draws of 12 vertices, each with its culling side in primitive_setup, the 5-6-5 texture in
    blocks and one fragment shader; in the vertex shader's output, the counter-clockwise triangles have a negative
    area (window coordinates, y down), the clockwise ones a positive one."""
    _, jobs, _, _, _ = gltest_gpu
    mali_dump = load_tool("mali_dump")
    job = mali_dump.gp_job(jobs[12])
    assert [(d.vertices, d.attributes, d.varyings) for d in job.draws] == [(12, 2, 2)] * 3
    setups = [c.first for c in job.plbu if mali_dump.plbu_name(c) == "primitive_setup"]
    assert setups == [0, *GLTEST_CULL_SETUPS]
    assert len({w[9] for _, w in job.rsws}) == 1
    for texture in (t for textures in job.textures.values() for t in textures):
        assert (mali_dump.TEXEL_FORMATS[texture.format], mali_dump.TEX_LAYOUTS[texture.layout]) == (
            "BGR565",
            "16x16 blocks",
        )
        # In a block, texels (0, 0), (1, 0), (1, 1), (0, 1) in turn.
        red, green, blue, magenta = struct.unpack("<4H", GLTEST_CULL_TEXELS)
        assert jobs[12].read(texture.va, 8) == struct.pack("<4H", red, green, magenta, blue)
    for draw in job.draws:
        out = draw.streams[mali_dump.GP_OUTPUTS + 1]
        corners = vectors_at(jobs[13], out.va, out.stride, 12, 2)
        areas = [signed_area(corners[3 * t : 3 * t + 3]) for t in range(4)]
        assert [a < 0 for a in areas] == [True, True, False, False]
    assert job.problems == []


def signed_area(corners):
    (ax, ay), (bx, by), (cx, cy) = corners
    return (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)


def test_gltest_vertex_shaders_write_window_positions(gltest_gpu):
    """The GP runs the vertex shader of scenes 2 and 3: in the next PP job's snapshot, the position output of each
    vertex holds the window coordinates of gltest's corners and the quad's varying its texture coordinates."""
    _, jobs, image, _, _ = gltest_gpu
    mali_dump = load_tool("mali_dump")
    (triangle,) = mali_dump.gp_job(jobs[2]).draws
    out = triangle.streams[mali_dump.GP_OUTPUTS]
    corners = list(zip(GLTEST_TRIANGLE[0::2], GLTEST_TRIANGLE[1::2], strict=True))
    assert flat(vectors_at(jobs[3], out.va, out.stride, 3, 4)) == pytest.approx(flat(window(x, y) for x, y in corners))
    (textured,) = mali_dump.gp_job(jobs[4]).draws
    uv, position = textured.streams[mali_dump.GP_OUTPUTS : mali_dump.GP_OUTPUTS + 2]
    corners = list(zip(GLTEST_QUAD_XY[0::2], GLTEST_QUAD_XY[1::2], strict=True))
    assert flat(vectors_at(jobs[5], position.va, position.stride, 4, 4)) == pytest.approx(
        flat(window(x, y) for x, y in corners)
    )
    assert flat(vectors_at(jobs[5], uv.va, uv.stride, 4, 2)) == pytest.approx(GLTEST_QUAD_UV)
    # Scene 4: z from -1 to 1 becomes a window depth from 0 to 1, which the PP tests.
    for draw, ((x0, x1), z, _, _) in zip(mali_dump.gp_job(jobs[6]).draws, GLTEST_DEPTH_QUADS, strict=True):
        out = draw.streams[mali_dump.GP_OUTPUTS]
        corners = [(x0, -1), (x1, -1), (x0, 1), (x1, 1)]
        assert flat(vectors_at(jobs[7], out.va, out.stride, 4, 4)) == pytest.approx(
            flat(window(x, y, z) for x, y in corners)
        )
    assert gp_refusals((image.parent / "unimp.log").read_text(errors="replace")) == []


def test_gltest_tiles_reach_each_scene_triangles(gltest_gpu):
    """Scene 1 draws nothing: its tiles reach no triangle. Scene 2's triangle reaches the tiles under it; scene 3's
    strip gives two triangles, (0, 1, 2) then (2, 1, 3), that together reach every tile."""
    _, jobs, _, _, _ = gltest_gpu
    mali_dump = load_tool("mali_dump")
    lists = [
        check_tile_lists(mali_dump, pp, block_shifts(mali_dump, mali_dump.gp_job(gp)))
        for gp, pp in zip(jobs[0::2], jobs[1::2], strict=True)
    ]
    assert [len(tiles) for tiles, _ in lists] == [50 * 30] * len(GLTEST_SCENES)
    assert lists[0][1] == {}
    ((triangle, corners),) = lists[1][1].items()
    expected = sorted(
        tuple(window(x, y)[:2]) for x, y in zip(GLTEST_TRIANGLE[0::2], GLTEST_TRIANGLE[1::2], strict=True)
    )
    assert flat(sorted(corners)) == pytest.approx(flat(expected))
    assert sum(triangle in triangles for triangles in lists[1][0].values()) < 50 * 30
    strip = sorted(lists[2][1], key=lambda t: t.vertices)
    assert [t.vertices for t in strip] == [(0, 1, 2), (2, 1, 3)]
    assert all(set(strip) <= set(triangles) for triangles in lists[2][0].values())
    # Scene 6: the 400 triangles of the strip; a tile under it reaches more than the 14 triangles that a block's own
    # polygon list holds after its draw state, so its list goes on in the heap.
    tiles, corners = lists[5]
    assert len(corners) == 2 * GLTEST_STRIP_SLICES
    assert min(len(tiles[x, 29]) for x in range(50)) > 14
    # Scene 7: only the two triangles kept by each of the first two draws, the top left (counter-clockwise, back faces
    # culled) and bottom right ones (clockwise, front faces culled); the third draw keeps none.
    corners = lists[6][1]
    centres = sorted((sum(x for x, _ in c) / 3 < 400, sum(y for _, y in c) / 3 < 240) for c in corners.values())
    assert centres == [(False, False)] * 2 + [(True, True)] * 2
    assert len({t.positions for t in corners}) == 2


@pytest.mark.skipif(not LIMA_DISASM.is_file(), reason="Lima's disassembler not built")
def test_lima_reads_the_gltest_fragment_shaders(gltest_gpu, tmp_path):
    """The flat fragment shader moves its uniform to the output; the textured one loads the varying and samples; the
    opaque one sets alpha from a constant."""
    _, jobs, _, _, _ = gltest_gpu
    mali_dump = load_tool("mali_dump")
    texts = []
    for snapshot in (jobs[2], jobs[4], jobs[12]):
        (shader,) = [s for s in mali_dump.gp_job(snapshot).shaders if s.kind == "fragment"]
        path = tmp_path / f"fragment-{shader.va:08x}.mbs"
        path.write_bytes(mali_dump.mbs1(shader))
        texts.append(subprocess.run([str(LIMA_DISASM), str(path)], capture_output=True, text=True, check=True).stdout)
    assert "^uniform" in texts[0] and "stop" in texts[0]
    assert "load.v" in texts[1] and "texld" in texts[1]
    # Scene 7: the texture's colour and alpha from a constant, through the scalar accumulator, as nngnavi's map
    # background.
    assert "mov.s1 $0.w ^const0.y" in texts[2] and "const0 0.000000 1.000000" in texts[2]


@pytest.mark.skipif(not (GLTEST.is_file() and EMMC_TOOLS), reason="gltest.exe MIPS build or eMMC tools missing")
def test_gltest_readback_adds_no_gpu_job(gltest_gpu, tmp_path):
    """glReadPixels before each swap leaves the jobs as they were and writes each frame beside the program, bottom
    line first: the unit's library reads the PP model's draw buffer in GL's orientation, so that scene 3 starts with
    the red and green half of its texture."""
    log, jobs, image, start, stderr = run_gltest(tmp_path, readback=True)
    steps = log_steps(log)
    assert steps[1] == "readback on" and steps[-2:] == ["scenes done", "exit"], f"log {steps}; qemu: {stderr}"
    for n in GLTEST_SCENES:
        centre = [i for i, s in enumerate(steps) if s.startswith(f"scene {n} centre ")]
        assert len(centre) == 1 and centre[0] < steps.index(f"scene {n} swapped")
    mali_dump = load_tool("mali_dump")
    assert [j.core for j in jobs] == [j.core for j in gltest_gpu[1]]
    assert [mali_dump.pp_job(j).frame["clear_color"] for j in jobs[1::2]] == GLTEST_CLEARS
    targets = [[wb.pa for wb in mali_dump.pp_job(j).writebacks] for j in jobs[1::2]]
    assert targets == [[wb.pa for wb in mali_dump.pp_job(j).writebacks] for j in gltest_gpu[1][1::2]]
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
    for n in GLTEST_SCENES:
        pixels = gltest_scene(n)
        rgba = {p: readback_rgba(p) for p in set(pixels)}
        # GL's line 240 from the bottom is line 239 from the top.
        assert f"scene {n} centre {rgba[pixels[239 * 800 + 400]].hex()}" in steps
        frame = subprocess.run(
            ["mtype", "-i", f"{image}@@{start * 512}", f"::/System/scene-{n}.rgba"],
            capture_output=True,
            check=True,
            env=env,
        ).stdout
        assert frame == b"".join(rgba[p] for y in range(479, -1, -1) for p in pixels[800 * y : 800 * (y + 1)])
    unimp = (tmp_path / "unimp.log").read_text(errors="replace")
    assert pp_refusals(unimp) == []
    assert LOST_DMA_INTERRUPT not in unimp


def test_rgb565_and_lcd_expansion():
    """The packing the tests expect: scene 1's (0.8, 0.4, 0.2) is 25, 25, 6 in 5-6-5, shown as ce, 65, 31."""
    assert [rgb565(c) for c in GLTEST_CLEARS] == [0xCB26, 0x1993, 0x64D9, 0x998C, 0x3673, 0xCCCC, 0x6193]
    assert lcd_rgb(0xCB26) == bytes.fromhex("ce6531")
    assert lcd_rgb(0xFFFF) == b"\xff\xff\xff" and lcd_rgb(0) == b"\0\0\0"
    assert [readback_rgba(rgb565(c)).hex() for c in GLTEST_CLEARS] == [
        "ce6531ff",
        "19319cff",
        "639aceff",
        "9c3163ff",
        "31ce9cff",
        "ce9a63ff",
        "63319cff",
    ]
    assert readback_rgba(0xFFFF) == b"\xff" * 4 and readback_rgba(0) == b"\0\0\0\xff"
    assert float565(struct.unpack("<4e", GLTEST_COLOUR)) == 0x372C  # 51, 229, 102
    assert float565([0.5, -1.0, 2.0, 1.0]) == 0x801F


def test_gltest_expected_scenes():
    """Scene 2's triangle covers half of 400 x 240 pixels, centred, apex up; scene 3's four quarters follow the
    texture, blue and white on top. Scene 4: the near quad's colour on the left, the last quad's on the right (it
    passes because the quad before it did not write its depth). Scene 5: the texels in the corners, constant within
    a quarter of the width or height of each edge, the four texels' mean in the centre. Scene 7: the texture in the
    top left and bottom right quadrants only."""
    clear = rgb565(GLTEST_CLEARS[1])
    scene = gltest_scene(2)
    assert sum(p != clear for p in scene) == 400 * 240 // 2
    assert scene[240 * 800 + 400] == 0x372C and scene[125 * 800 + 400] == 0x372C and scene[119 * 800 + 400] == clear
    assert scene[359 * 800 + 201] == 0x372C and scene[360 * 800 + 400] == clear
    scene = gltest_scene(3)
    assert [scene[0], scene[799], scene[479 * 800], scene[480 * 800 - 1]] == [0x001F, 0xFFFF, 0xF800, 0x07E0]
    assert len(set(scene[0 : 240 * 800 : 800])) == 1 and scene[239 * 800 + 399] == 0x001F and scene[240 * 800] == 0xF800
    scene = gltest_scene(4)
    assert scene == ([0xFA00] * 400 + [0x241F] * 400) * 480
    scene = gltest_scene(5)
    assert [scene[0], scene[799], scene[479 * 800], scene[480 * 800 - 1]] == [0x001F, 0xFFFF, 0xF800, 0x07E0]
    assert set(scene[0:200]) == {0x001F} and set(scene[0 : 120 * 800 : 800]) == {0x001F}
    assert scene[300] != 0x001F and scene[180 * 800] != 0x001F
    # The centre pixel is half a pixel from the texture's centre: red and blue fall just under the mean.
    assert scene[240 * 800 + 400] == float565(linear_sample(400.5 / 800, 239.5 / 480)) == 0x7C0F
    assert linear_sample(0.5, 0.5) == [0.5, 0.5, 0.5, 1.0]
    # Scene 6: the clear colour on the top quarter, the strip's colour (96, 159, 223) below; slice edges every 4 pixels.
    scene = gltest_scene(6)
    assert set(scene[: 120 * 800]) == {0xCCCC} and set(scene[120 * 800 :]) == {0x64FB}
    assert [round(window(x, 0)[0], 3) for x in gltest_strip()[0:12:4]] == [0, 4, 8]
    assert gltest_strip()[-4:] == [1.0, -1.0, 1.0, 0.5]
    # Scene 7: blue in the top left corner, green in the bottom right, the clear colour in the two other quadrants.
    scene = gltest_scene(7)
    assert [scene[0], scene[799], scene[479 * 800], scene[480 * 800 - 1]] == [0x001F, 0x6193, 0x6193, 0x07E0]
    assert scene[399] == 0xF81F and scene[239 * 800 + 399] == 0x07E0 and scene[240 * 800 + 400] == 0x001F
    assert sum(p != 0x6193 for p in scene) == 2 * 400 * 240


@pytest.mark.skipif(not (GLTEST.is_file() and EMMC_TOOLS), reason="gltest.exe MIPS build or eMMC tools missing")
def test_gltest_scenes_show_on_the_screen_one_after_the_other(tmp_path):
    """With gltest.hold, each scene stays until a tap: its PP job has written the scene in 5-6-5 into the draw
    buffer (clear colour, triangle, textured quad), and the screen shows it over the whole panel, top line first, a
    different buffer per scene."""
    image, start = gltest_image(tmp_path, "gltest.hold")
    dump = tmp_path / "dump"
    dump.mkdir()
    screen = tmp_path / "screen.ppm"
    port = free_port()
    command = qemu_command(
        tmp_path,
        "-drive",
        f"if=none,id=emmc,format=raw,file={image}",
        "-qmp",
        f"tcp:127.0.0.1:{port},server=on,wait=off",
        machine=f"medianav,mali=on,mali-dump={dump}",
    )
    mali_dump = load_tool("mali_dump")
    seen, targets, buffers = [], [], []

    def showing(colour):
        def condition():
            screen.unlink(missing_ok=True)
            monitor(qemu, f"screendump {screen}")
            frame = wait_for(qemu, lambda: read_ppm(screen), 10)
            if frame:
                seen.append(sorted(set(frame[2][i : i + 3] for i in range(0, len(frame[2]), 3)))[:4])
            return frame and frame[2] == colour

        return condition

    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    qmp = None
    try:
        qmp = Qmp(port)
        wait_for(qemu, lambda: "Start launcher" in serial_text(work=tmp_path), BOOT_TIMEOUT)
        for n in GLTEST_SCENES:
            pixels = gltest_scene(n)
            shown = wait_for(qemu, showing(lcd_frame(pixels)), PROGRAM_TIMEOUT)
            assert shown, f"scene {n}: screen colours {seen[-1:]}, log {log_steps(program_log(image, start))}"
            (wb,) = mali_dump.pp_job(mali_dump.load(dump / f"job-{2 * n - 1:04d}-pp.bin")).writebacks
            targets.append(wb.pa)
            path = tmp_path / f"buffer-{n}.bin"
            answer = qmp.execute("pmemsave", val=wb.pa, size=2 * FRAME_PIXELS, filename=str(path))
            assert answer == {"return": {}}, answer
            buffers.append(path.read_bytes())
            assert buffers[-1] == struct.pack(f"<{FRAME_PIXELS}H", *pixels)
            qmp.tap(400, 240)
            # A tap can be lost: tap again if the scene is still held after a while.
            for _ in range(2):
                held = f"scene {n + 1} held"
                if n == GLTEST_SCENES[-1] or wait_for(qemu, lambda held=held: held in program_log(image, start), 20):
                    break
                qmp.tap(400, 240)
        wait_for(qemu, lambda: gltest_finished(program_log(image, start)), PROGRAM_TIMEOUT)
    finally:
        if qmp:
            qmp.close()
        stderr = stop(qemu)
    steps = log_steps(program_log(image, start))
    assert steps[-2:] == ["scenes done", "exit"], f"log {steps}; qemu: {stderr}"
    assert "hold on" in steps and "overlay 2 enable 1" in steps
    assert [s for s in steps if s.endswith(" held")] == [f"scene {n} held" for n in GLTEST_SCENES]
    assert len(set(targets)) == 3 and all(pa in LCD_POOL for pa in targets)
    unimp = (tmp_path / "unimp.log").read_text(errors="replace")
    assert pp_refusals(unimp) == []
    assert LOST_DMA_INTERRUPT not in unimp
