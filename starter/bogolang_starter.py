"""The starter of Bogolang on PyPI (DESIGN.md 60.5): `pip install bogolang` gives the command
`bogolang-install`, which fetches the installer of this system from the newest release, checks
its sum and runs it.

Bogolang itself is not a package of Python: it carries its own engine and is put in place by its
installer. This file uses the standard library only. It repeats, on purpose, the few lines of
bogolang/upgrade.py that read a release: the two cannot share code, one runs before the other exists.
"""
from __future__ import annotations

import hashlib
import os
import re
import ssl
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

# Where the files of the newest release are read, with no / at the end.
RELEASES = "https://bogolang.org/downloads/latest"
SUMS = "SHA256SUMS"
_SYSTEM = "windows-x64.exe" if os.name == "nt" else "linux-x64.run"
_LINE = re.compile(r"^([0-9a-fA-F]{64}) [ *]?(bogolang-(\d+)\.(\d+)\.(\d+)-([a-z0-9-]+\.[a-z]+))$")


def base() -> str:
    address = (os.environ.get("BOGO_RELEASES") or RELEASES).rstrip("/")
    if not address:
        raise SystemExit("This starter does not know yet where Bogolang is published. Give the address in BOGO_RELEASES.")
    parts = urllib.parse.urlsplit(address)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")):
        raise SystemExit(f"The address of the releases must start with https://, not {address}")
    return address


def newest(sums: str) -> tuple[tuple[int, int, int], str, str] | None:
    """(version, file name, sum) of the newest installer of this system named in the text of SHA256SUMS."""
    found = []
    for line in sums.splitlines():
        m = _LINE.match(line.strip())
        if m and m[6] == _SYSTEM:
            found.append(((int(m[3]), int(m[4]), int(m[5])), m[2], m[1].lower()))
    return max(found) if found else None


def download(url: str, to: Path, seconds: float) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "bogolang-starter"}, method="GET")
    with urllib.request.urlopen(request, timeout=seconds, context=ssl.create_default_context()) as r, open(to, "wb") as f:
        while block := r.read(1 << 20):
            f.write(block)


def sha256(file: Path) -> str:
    h = hashlib.sha256()
    with open(file, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def supported() -> bool:
    """Windows or Linux, on a 64-bit x86 processor: the machines the installers are made for."""
    import platform

    system = os.name == "nt" or sys.platform.startswith("linux")
    return system and sys.maxsize > 2**32 and platform.machine().lower() in ("amd64", "x86_64")


def fetch(folder: Path) -> Path:
    """The installer of this system, fetched into folder, its sum checked."""
    address = base()
    if not supported():
        import platform

        raise SystemExit("Bogolang has an installer for Windows and for Linux, on 64-bit x86 only. "
                         f"This machine is {platform.system()} on {platform.machine() or 'an unknown processor'}. "
                         "Nothing was downloaded.")
    try:
        download(f"{address}/{SUMS}", folder / SUMS, 60.0)
        found = newest((folder / SUMS).read_text(encoding="utf-8", errors="replace"))
    except OSError as e:
        raise SystemExit(f"The list of the newest release could not be read at {address}: {e}") from None
    if found is None:
        raise SystemExit(f"The newest release at {address} names no installer for this system ({_SYSTEM}).")
    _, name, digest = found
    file = folder / name
    print(f"Downloading {name}")
    try:
        download(f"{address}/{name}", file, 600.0)
    except OSError as e:
        raise SystemExit(f"The installer could not be downloaded: {e}") from None
    if sha256(file) != digest:
        file.unlink(missing_ok=True)
        raise SystemExit("The file that arrived does not match its published sum. It was removed. Nothing was installed.")
    return file


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="bogolang-") as tmp:
        file = fetch(Path(tmp))
        print("The sum is right. Starting the installer.")
        done = subprocess.run([str(file)] if os.name == "nt" else ["sh", str(file)])
    if done.returncode == 0:
        print("Open a new terminal and type: bogo --help")
    return done.returncode


if __name__ == "__main__":
    sys.exit(main())
