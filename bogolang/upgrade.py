"""bogo upgrade (DESIGN.md 60.5, 66, 89.11): read the newest release, verify the signature of the
installer of this system, fetch it, check its sum, run it.

A release holds the two installers, a file NAME.sig beside each, and a file SHA256SUMS that
names them all. The newest release is read at RELEASES, an address that always points at it.
The sum guards against a file that arrived broken or cut short. The signature guards against a
release that was itself replaced: it is made over the line of the installer in SHA256SUMS with
a private key that only the owner of the project holds, and checked here with the public keys
in KEYS.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import os
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

import bogolang
from bogolang import project, web

# Where the files of the newest release are read, with no / at the end (DESIGN.md 71).
RELEASES = "https://bogolang.org/downloads/latest"
SUMS = "SHA256SUMS"
_SYSTEM = "windows-x64.exe" if os.name == "nt" else "linux-x64.run"
_LINE = re.compile(r"^([0-9a-fA-F]{64}) [ *]?(bogolang-(\d+)\.(\d+)\.(\d+)-([a-z0-9-]+\.[a-z]+))$")

# The public keys that may sign a release: KEYID to the 32 raw bytes of the key in base64. More than
# one during a change of key. With no key here every upgrade would be refused.
# Nothing else adds a key: no environment variable, no file, no option.
KEYS: dict[str, str] = {
    "5f024cf808ba3fc3": "QP2ekL9vVR8XoEbAXyPTBNnybmJ4PIwi0jI6c6Toa0c=",  # the owner's key, made on 2026-11-26
}
SIG_LIMIT = 4096  # a .sig file larger than this is refused unread
_SIG = re.compile(rb"ed25519 ([0-9a-f]{16}) ([A-Za-z0-9+/]{86}==)")
_NOT_SIGNED = "The signature of this release is not right. Nothing was downloaded."


class UpgradeError(RuntimeError):
    """The upgrade could not be done. Nothing was changed."""


def signed_text(digest: str, name: str) -> bytes:
    """The bytes a signature covers: the line of the installer in SHA256SUMS, with its line end."""
    return f"{digest.lower()}  {name}\n".encode("ascii")


def key_id(public: bytes) -> str:
    """The KEYID of a public key: the first 16 hex letters of the SHA-256 of its 32 raw bytes."""
    return hashlib.sha256(public).hexdigest()[:16]


def _verdict(text: bytes, sig: bytes, keys: dict[str, str]) -> bool | None:
    """True: a line of a known key is right. False: a known key was named, but no such line is right.
    None: no line names a known key. Never raises for a strange sig."""
    if len(sig) > SIG_LIMIT:
        return None
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    known = False
    for line in sig.splitlines():
        m = _SIG.fullmatch(line)
        if m is None or m[1].decode("ascii") not in keys:
            continue
        try:
            raw = base64.b64decode(keys[m[1].decode("ascii")], validate=True)
            if key_id(raw) != m[1].decode("ascii"):
                continue  # a KEYS entry that does not match its own key is not trusted
            public = Ed25519PublicKey.from_public_bytes(raw)
            signature = base64.b64decode(m[2], validate=True)
        except ValueError:
            continue
        known = True
        try:
            public.verify(signature, text)
            return True
        except InvalidSignature:
            pass
    return False if known else None


def verify(text: bytes, sig: bytes, keys: dict[str, str] | None = None) -> bool:
    """True when at least one line of sig names a key of keys (default: KEYS) whose signature over
    text is right. False for anything else; it never raises for a wrong, cut or strange sig."""
    return _verdict(text, sig, KEYS if keys is None else keys) is True


def base() -> str:
    """The address of the newest release. BOGO_RELEASES replaces it, for a mirror inside a company."""
    address = (os.environ.get("BOGO_RELEASES") or RELEASES).rstrip("/")
    if not address:
        raise UpgradeError("This Bogolang does not know yet where its releases are published. "
                           "Give the address in BOGO_RELEASES, or fetch the installer by hand.")
    parts = urllib.parse.urlsplit(address)
    local = parts.hostname in ("127.0.0.1", "localhost")
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise UpgradeError(f"The address of the releases must start with https://, not {address}")
    return address


def newest(sums: str) -> tuple[tuple[int, int, int], str, str] | None:
    """(version, file name, sum) of the newest installer of this system that the text of SHA256SUMS
    names. The names are text from the network: only the exact shape of an installer name is taken."""
    found: list[tuple[tuple[int, int, int], str, str]] = []
    for line in sums.splitlines():
        m = _LINE.match(line.strip())
        if m and m[6] == _SYSTEM:
            found.append(((int(m[3]), int(m[4]), int(m[5])), m[2], m[1].lower()))
    return max(found) if found else None


def mine() -> tuple[int, int, int]:
    a, b, c = (int(x) for x in bogolang.__version__.split(".")[:3])
    return a, b, c


def fetch(folder: Path, look: bool = False) -> tuple[tuple[int, int, int], Path] | None:
    """Verify the signature of the installer of a newer version, then fetch it into `folder` and
    check its sum. None when this Bogolang is the newest. With look, only say which file it would
    be: nothing but the list is fetched and nothing is verified. UpgradeError when the release
    cannot be read, its signature is not right (then the installer is not fetched), or the file
    does not match."""
    address = base()
    folder.mkdir(parents=True, exist_ok=True)
    listed = folder / SUMS
    try:
        web.download(f"{address}/{SUMS}", listed)
        found = newest(listed.read_text(encoding="utf-8", errors="replace"))
    except OSError as e:
        raise UpgradeError(f"The list of the newest release could not be read at {address}: {e}") from None
    if found is None:
        raise UpgradeError(f"The newest release at {address} names no installer for this system ({_SYSTEM}).")
    version, name, digest = found
    if version <= mine():
        return None
    file = folder / name  # the name passed the exact shape above: letters, digits, dots and dashes
    if look:
        return version, file
    why = _signature_fault(address, digest, name)
    if why:
        file.unlink(missing_ok=True)  # an installer left by an earlier run is not kept beside a bad signature
        raise UpgradeError(f"{_NOT_SIGNED} {why}")
    print(f"Downloading {name}", file=sys.stderr)
    try:
        web.download(f"{address}/{name}", file, seconds=600.0)
    except OSError as e:
        raise UpgradeError(f"The installer could not be downloaded: {e}") from None
    except KeyboardInterrupt:  # stopped: no half installer is left (DESIGN.md 90.18, 2)
        file.unlink(missing_ok=True)
        raise
    if project._sha256(file) != digest:
        file.unlink(missing_ok=True)
        raise UpgradeError("The file that arrived does not match its published sum. It was removed. Nothing was installed.")
    return version, file


def _signature_fault(address: str, digest: str, name: str) -> str:
    """Fetch NAME.sig and verify the line of the installer. The reason it is not right, or ""."""
    try:
        sig = web.download_small(f"{address}/{name}.sig", SIG_LIMIT)
    except ValueError:
        return "Its signature file is too large."
    except (OSError, http.client.HTTPException):
        return "Its signature file could not be read."
    good = _verdict(signed_text(digest, name), sig, KEYS)
    if good is None:
        return "No signature in it is made with a key this Bogolang knows."
    return "" if good else "Its signature does not match."


# The seam of start (DESIGN.md 90.60, 5.1): the tests replace these names on this module only.
_popen = subprocess.Popen
_execv = os.execv
_WINDOWS = os.name == "nt"
# With --yes on Windows the installer shows its progress and asks nothing (DESIGN.md 90.60, U1).
_SWITCHES = ["/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCANCEL"]


def _open_log(path: str) -> None:
    """Make the folder of the log and open the log for appending (U8): Setup stops when it cannot."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a"):
        pass


def _reason(e: OSError) -> str:
    return e.strerror or str(e)


def start(file: Path, yes: bool = False) -> int:
    """Run the installer. It replaces this Bogolang, so this process must not stay in its way."""
    if not _WINDOWS:
        _execv("/bin/sh", ["sh", str(file)])  # the installer takes the terminal: it may ask a question
        return 2  # execv never returns; if it ever did, nothing may fall through to the Windows start
    folder = project.home() / "upgrade"
    cmd = [str(file)]
    log = ""
    if yes:
        cmd += _SWITCHES
        log = str((folder / "install.log").resolve())
        try:
            _open_log(log)
            cmd.append("/LOG=" + log)
        except OSError as e:
            print(f"The log could not be made at {log}: {_reason(e)}. The installer runs without a log.", file=sys.stderr)
            log = ""
    try:
        p = _popen(cmd, close_fds=True, cwd=str(folder))  # this command ends now: it waits for nothing
    except OSError as e:
        print(f"The installer could not be started: {_reason(e)}. Nothing was installed. "
              f"The file stays at {file}: run it by hand.", file=sys.stderr)
        return 2
    if not yes:
        print("The installer has started. Follow its pages.")
        return 0
    print("The installer has started. It shows its progress and asks nothing. Wait until it ends before you use bogo again.")
    print(f"Installer process: {p.pid}")
    if log:
        print(f"Its log: {log}")
    return 0


def run(check: bool, yes: bool) -> int:
    """The command. 0: done or nothing to do. 1: a newer version exists (with check). 2: it could not be done."""
    if not check and project.install_dir() is None:  # looking is allowed to any Bogolang
        print("This Bogolang was not put in place by its installer. Upgrade it the way it was installed.", file=sys.stderr)
        return 2
    folder = project.home() / "upgrade"
    try:
        got = fetch(folder, look=check)
    except UpgradeError as e:
        print(e, file=sys.stderr)
        return 2
    now = bogolang.__version__
    if got is None:
        print(f"Bogolang {now} is the newest version.")
        return 0
    version, file = got
    new = ".".join(str(n) for n in version)
    if check:
        print(f"Bogolang {new} is published. This one is {now}. Type: bogo upgrade")
        return 1
    print(f"Bogolang {new} is downloaded. Its signature and its sum are right: {file}")
    if not yes:
        print(f"Install it now over Bogolang {now}? Projects and stored logins are kept. [y/N] ", end="", flush=True)
        try:
            typed = input()
        except EOFError:  # no keyboard: the same as no
            typed = ""
        if typed.strip().lower() not in ("y", "yes"):
            print("Nothing was installed. The file stays where it is.")
            return 0
    return start(file, yes)
