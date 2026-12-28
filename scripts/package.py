#!/usr/bin/env python3
"""Build a reproducible Linux x64 source distribution."""
import argparse
import gzip
import hashlib
import io
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lumibox"))
from core import VERSION
from updater import archive_name


def build(output):
    output.mkdir(parents=True, exist_ok=True)
    target = output / archive_name(VERSION)
    patterns = ("README.md", "install.sh", "uninstall.sh", ".gitignore", ".gitattributes",
                "lumibox/*.py", "lumibox/*.html", "scripts/*.py", "tests/*.py", "systemd/*",
                ".github/workflows/*.yml")
    files = sorted(path for pattern in patterns for path in ROOT.glob(pattern))
    with target.open("wb") as stream, gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as zipped:
        with tarfile.open(fileobj=zipped, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            for path in files:
                relative = path.relative_to(ROOT).as_posix()
                content = path.read_bytes().replace(b"\r\n", b"\n")
                info = tarfile.TarInfo(f"LumiBox-{VERSION}/{relative}")
                info.size = len(content)
                info.mode = 0o755 if relative in ("install.sh", "uninstall.sh") else 0o644
                archive.addfile(info, io.BytesIO(content))
    target.with_name(target.name + ".sha256").write_text(
        f"{hashlib.sha256(target.read_bytes()).hexdigest()}  {target.name}\n",
        encoding="ascii", newline="\n",
    )
    return target


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=ROOT / "dist")
    cli.add_argument("--tag", help="Require a tag matching the source version.")
    args = cli.parse_args()
    if args.tag and args.tag != "v" + VERSION:
        cli.error("tag must match v" + VERSION)
    print(build(args.out))
