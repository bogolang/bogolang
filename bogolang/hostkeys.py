"""The known host keys of one host, read from the user's OpenSSH file, and the sentences of a refused
key (DESIGN.md 90.45 sections 4 and 5.7). Pure: no socket. paramiko is imported inside the functions
only, so the start of a program does not import it."""
from __future__ import annotations

import base64
import ipaddress
import re
from pathlib import Path
from typing import Any

from bogolang.net import IP

# the host key algorithms of paramiko 3.5.1. ponytail: a type a newer package adds is not turned off,
# so it may be offered; it is then told as "other type" with its fingerprint (90.45 5.4, point 1)
_ALGORITHMS = ("ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
               "rsa-sha2-512", "rsa-sha2-256", "ssh-rsa", "ssh-dss")
_RSA = ("rsa-sha2-512", "rsa-sha2-256", "ssh-rsa")
_SPACES = re.compile(r"[ \t]+")


def file() -> Path:
    """The one file of known keys: known_hosts in the folder .ssh of the home, as Python reads it."""
    return Path.home() / ".ssh" / "known_hosts"


def read_file() -> tuple[bytes, str]:
    """The bytes of the file, and "" when it was read, "missing", or the system's words for why not."""
    try:
        return file().read_bytes(), ""
    except FileNotFoundError:
        return b"", "missing"
    except OSError as e:
        return b"", e.strerror or type(e).__name__


class Known:
    """What the file says of one host. keys: its known keys, each once, with the first line that holds
    it, in the order of the file, the revoked ones taken out. revoked: every revoked key with its first
    @revoked line. two: (TYPE, N, M) when two different keys of one type are known for it."""

    def __init__(self, why: str = "") -> None:
        self.why = why
        self.keys: list[tuple[Any, int]] = []
        self.revoked: list[tuple[Any, int]] = []
        self.two: tuple[str, int, int] | None = None

    def types(self) -> list[str]:
        out: list[str] = []
        for k, _ in self.keys:
            if k.get_name() not in out:
                out.append(k.get_name())
        return out

    def disabled(self) -> dict[str, list[str]]:
        """paramiko's disabled_algorithms that leave only the types known for the host (decision 6)."""
        keep = {a for t in self.types() for a in (_RSA if t == "ssh-rsa" else (t,))}
        return {"keys": [a for a in _ALGORITHMS if a not in keep]}

    def revoked_line(self, key: Any) -> int:
        return next((n for k, n in self.revoked if k.asbytes() == key.asbytes()), 0)


def _key(kind: str, text: str) -> Any:
    """The key of a line, or None when the line cannot be read (section 4.3)."""
    from paramiko import PKey  # type: ignore[import-untyped]

    try:
        blob = base64.b64decode(text, validate=True)
        key = PKey.from_type_string(kind, blob)
    except Exception:  # bad base64, a type paramiko does not know, key data it cannot read
        return None
    size = int.from_bytes(blob[:4], "big")
    return key if blob[4:4 + size] == kind.encode() else None  # the type inside the key data, as OpenSSH


def _names(name: str, ip: IP, port: int) -> bool:
    if name.startswith("|1|"):
        from paramiko import HostKeys

        try:
            return bool(HostKeys.hash_host(str(ip) if port == 22 else f"[{ip}]:{port}", name) == name)
        except Exception:
            return False
    if port != 22:
        m = re.fullmatch(r"\[(.+)\]:(\d+)", name)
        if m is None or m[2] != str(port):
            return False
        name = m[1]
    if "%" in name:
        return False
    try:
        return ipaddress.ip_address(name) == ip.to_python()
    except ValueError:
        return False


def known(data: bytes, ip: IP, port: int, why: str = "") -> Known:
    """The known keys of the host at ip and port, from the bytes of the file (section 4)."""
    out = Known(why)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    lines: list[tuple[int, bool, list[str], Any]] = []
    for n, raw in enumerate(data.split(b"\n"), 1):
        try:
            text = raw.removesuffix(b"\r").decode("utf-8").strip(" \t")
        except UnicodeDecodeError:
            continue
        if not text or text.startswith("#"):
            continue
        fields = _SPACES.split(text)
        revoked = fields[0] == "@revoked"
        if revoked:
            fields = fields[1:]
        elif fields[0].startswith("@"):
            continue
        if len(fields) < 3:
            continue
        key = _key(fields[1], fields[2])
        if key is not None:
            lines.append((n, revoked, fields[0].split(","), key))
    for n, revoked, _, key in lines:
        if revoked and not out.revoked_line(key):
            out.revoked.append((key, n))
    seen: dict[str, Any] = {}
    for n, revoked, names, key in lines:
        if (revoked or any(c in name for name in names for c in "*?!") or out.revoked_line(key)
                or not any(_names(name, ip, port) for name in names)
                or any(k.asbytes() == key.asbytes() for k, _ in out.keys)):
            continue
        out.keys.append((key, n))
        first = seen.setdefault(key.get_name(), (key, n))
        if out.two is None and first[0].asbytes() != key.asbytes():
            out.two = (key.get_name(), first[1], n)
    return out


# --- the sentences (section 5.7) ----------------------------------------------------------------

class Where:
    """The host a sentence is about: a device reached directly, a device behind the jump host `jump`
    (its name and address), or the jump host itself. jump_port: the port of the jump host, the one of
    the device when None."""

    def __init__(self, name: str, ip: IP, port: int, jump: tuple[str, IP] | None = None,
                 is_jump: bool = False, jump_port: int | None = None) -> None:
        self.name, self.ip, self.port, self.jump, self.is_jump = name, ip, port, jump, is_jump
        self.jump_port = port if jump_port is None else jump_port

    def text(self, start: bool = False) -> str:
        if self.is_jump:
            return f"{'T' if start else 't'}he jump host {self.name} ({self.ip}, port {self.port})"
        through = f", through {self.jump[0]}" if self.jump else ""
        return f"{self.name} ({self.ip}, port {self.port}{through})"

    def to_know(self) -> str:
        p = self.port
        if self.jump is None:
            return f"ssh {self.ip}" if p == 22 else f"ssh -p {p} {self.ip}"
        j = self.jump[1]
        jump = f"[{j}]" if j.version == 6 else str(j)
        if self.jump_port != 22:
            jump += f":{self.jump_port}"
        return f"ssh -J {jump} {self.ip}" if p == 22 else f"ssh -J {jump} -p {p} {self.ip}"

    def remove(self) -> str:
        return f"ssh-keygen -R {self.ip}" if self.port == 22 else f'ssh-keygen -R "[{self.ip}]:{self.port}"'


def _list(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def unknown(w: Where, k: Known) -> str:
    f = file()
    source = (f"There is no file {f}, so no key is known." if k.why == "missing" else
              f"{f} could not be read ({k.why}), so no key is known." if k.why else
              f"Known keys are read from {f} only.")
    return (f"The host key of {w.text()} is not known, and this session checks host keys. Nothing was sent to it. "
            f"{source} To make its key known, connect once with OpenSSH from this computer, check the fingerprint "
            f"it shows with the owner of the device, and answer yes: {w.to_know()}")


def two_keys(w: Where, k: Known) -> str:
    assert k.two is not None
    kind, n, m = k.two
    return (f"{file()} holds two different {kind} keys for {w.text()} (lines {n} and {m}), and Bogolang cannot "
            f"tell which is right. Nothing was sent to it. Remove the wrong line with an editor, or both with "
            f"{w.remove()} and make the right key known again: {w.to_know()}")


def changed(w: Where, k: Known, offered: Any) -> str:
    old, n = next((key, n) for key, n in k.keys if key.get_name() == offered.get_name())
    return (f"The host key of {w.text()} has changed: it offered the {offered.get_name()} key "
            f"{offered.fingerprint}, and {file()}, line {n}, holds {old.fingerprint} for it. No login was sent to "
            "it. The device or its key may have been replaced, or another machine answers in its place. Check with "
            f"the owner of the device. If the new key is right, remove the old one with {w.remove()}, then make "
            f"the new one known: {w.to_know()}")


def other_type(w: Where, k: Known, offered: Any = None) -> str:
    n = k.keys[0][1]
    tail = (f"No login was sent to it. Check with the owner of the device. If its key was replaced by one of "
            f"another type, remove the old ones with {w.remove()}, then make the new one known: {w.to_know()}")
    if offered is None:
        return (f"{w.text(start=True)} offers no host key of the types known for it in {file()} "
                f"({_list(k.types())}, line {n}). {tail}")
    return (f"The host key of {w.text()} is of a type not known for it: it offered the {offered.get_name()} key "
            f"{offered.fingerprint}, and {file()} holds only {_list(k.types())} keys for it (line {n}). {tail}")


def revoked(w: Where, k: Known, offered: Any) -> str:
    return (f"The host key of {w.text()} is revoked in {file()}, line {k.revoked_line(offered)}: it offered the "
            f"{offered.get_name()} key {offered.fingerprint}. No login was sent to it. Check with the owner of the "
            "device.")


def no_key(name: str, ip: IP, platform: str) -> str:
    return (f"{name} ({ip}) uses the platform {platform}, which runs over Telnet or a serial line and has no host "
            "key, and this session checks host keys. Nothing was sent to it. Use an SSH platform for it.")
