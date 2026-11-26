"""Builds a raw eMMC image for the `medianav` QEMU machine (-drive if=none,id=emmc,format=raw,file=IMAGE).

The unit's eMMC holds four FAT volumes that Windows CE mounts as \\Storage Card, \\Storage Card2, \\Storage Card3 and
\\Storage Card4. The image gets an MBR with four primary partitions, each formatted FAT32 and filled from the folder
of the same name under SOURCE when it exists (a copy of the unit's files, as dump.exe makes it).

    python3 -I make_emmc.py SOURCE IMAGE [--sizes 304,104,404,2848]

Sizes are in MiB. Requires sfdisk, mkfs.fat and mtools (mcopy). The image is sparse; SOURCE is only read.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

SECTOR = 512
ALIGN = 2048  # first partition at 1 MiB
VOLUMES = ["Storage Card", "Storage Card2", "Storage Card3", "Storage Card4"]
DEFAULT_SIZES = [304, 104, 404, 2848]
FAT32_LBA = "c"


def layout(sizes_mib):
    """(start sector, sector count) of each partition, aligned on 1 MiB."""
    start, parts = ALIGN, []
    for size in sizes_mib:
        count = size * 1024 * 1024 // SECTOR
        parts.append((start, count))
        start += count
    return parts, start


def run(command, **kwargs):
    """Runs a formatting tool quietly; its output becomes the error message when it fails."""
    result = subprocess.run(command, capture_output=True, check=False, **kwargs)
    if result.returncode:
        output = (result.stdout + result.stderr).decode(errors="replace").strip()
        raise RuntimeError(f"{command[0]} failed: {output}")


def build(source, image, sizes_mib):
    """Writes the image: partition table, then each volume formatted and filled. Returns the layout."""
    parts, total = layout(sizes_mib)
    image.parent.mkdir(parents=True, exist_ok=True)
    with open(image, "wb") as f:
        f.truncate(total * SECTOR)
    table = "label: dos\n" + "".join(f"start={s}, size={n}, type={FAT32_LBA}\n" for s, n in parts)
    run(["sfdisk", "--no-reread", "--no-tell-kernel", str(image)], input=table.encode())
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1", MTOOLS_NO_VFAT="0")
    for index, (start, count) in enumerate(parts):
        label = f"EMMC{index + 1}"
        kib = count * SECTOR // 1024
        run(["mkfs.fat", "-F", "32", "-S", str(SECTOR), "-n", label, "--offset", str(start), str(image), str(kib)])
        folder = source / VOLUMES[index]
        entries = sorted(folder.iterdir()) if folder.is_dir() else []
        if entries:
            run(["mcopy", "-i", f"{image}@@{start * SECTOR}", "-s", "-m", "-Q", *map(str, entries), "::/"], env=env)
    return parts


def main(argv=None):
    """Command line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path, help="folder holding 'Storage Card', 'Storage Card2'... (may be empty)")
    parser.add_argument("image", type=Path)
    parser.add_argument("--sizes", default=",".join(map(str, DEFAULT_SIZES)), help="four sizes in MiB")
    args = parser.parse_args(argv)
    sizes = [int(v) for v in args.sizes.split(",")]
    if len(sizes) != len(VOLUMES) or min(sizes) < 33:
        parser.error("four sizes of at least 33 MiB (FAT32 minimum)")
    for (start, count), name in zip(build(args.source, args.image, sizes), VOLUMES, strict=True):
        print(f"{name}: sectors {start}-{start + count - 1}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
