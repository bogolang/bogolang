"""Configuration as an object (DESIGN.md 21.1): blocks found by indentation.

A line belongs to the nearest line above it that is less indented. Lines that
are empty or start with "!" are not content. A banner's text is kept whole under
its first line and is never read as configuration (on `asa` each banner line is one line).
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from bogolang import platforms
from bogolang.device import Config, Device
from bogolang.net import IP, IfAddr, Intf, VlanSet

__all__ = ["Section", "InterfaceConfig", "load_config"]

# The two lines IOS writes above "show running-config".
_HEADERS = ("Building configuration", "Current configuration :")


class _Node:
    __slots__ = ("raw", "indent", "children", "is_text")

    def __init__(self, raw: str, indent: int, is_text: bool = False) -> None:
        self.raw = raw
        self.indent = indent
        self.children: list[_Node] = []
        self.is_text = is_text  # banner text: shown in .lines, never searched

    @property
    def text(self) -> str:
        return self.raw.strip()


def _banner_end(line: str) -> str | None:
    """The delimiter of a banner that is still open after this line, else None."""
    words = line.split(maxsplit=2)
    if len(words) < 3 or words[0] != "banner":
        return None
    body = words[2]
    delim = "^C" if body.startswith("^C") else body[0]
    return None if delim in body[len(delim):] else delim


def _parse(text: str, *, platform: str = "") -> _Node:
    root = _Node("", -1)
    stack = [root]
    banner: _Node | None = None
    delim = ""
    for raw in text.splitlines():
        raw = raw.rstrip()
        if banner is not None:
            banner.children.append(_Node(raw, banner.indent + 1, is_text=True))
            if delim in raw:
                banner = None
            continue
        stripped = raw.strip()
        if not stripped or stripped.startswith("!") or stripped.startswith(_HEADERS):
            continue
        node = _Node(raw, len(raw) - len(raw.lstrip()))
        if stripped.startswith("interface "):
            # IOS-XE writes some interfaces (StackWise Virtual links) one space in, right after another
            # interface. An interface is never inside an interface: put it at that one's level.
            node.indent = next((a.indent for a in stack if a.text.startswith("interface ")), node.indent)
        while stack[-1].indent >= node.indent:
            stack.pop()
        stack[-1].children.append(node)
        stack.append(node)
        end = None if platform == "asa" else _banner_end(stripped)
        if end is not None:
            banner, delim = node, end
    return root


def _walk(node: _Node) -> list[_Node]:
    """Every line under node, in order, at any depth, banner text left out."""
    out: list[_Node] = []
    todo = node.children[::-1]  # no recursion: any depth, the same in every process (DESIGN.md 90.58)
    while todo:
        c = todo.pop()
        if not c.is_text:
            out.append(c)
            todo += c.children[::-1]
    return out


def _find(node: _Node, start: str) -> list[str]:
    return [n.text for n in _walk(node) if n.text.startswith(start)]


def _sections(node: _Node, start: str) -> list[Section]:
    return [Section(n) for n in _walk(node) if n.text.startswith(start)]


def _lines(node: _Node, base: int) -> list[str]:
    out: list[str] = []
    todo = node.children[::-1]
    while todo:
        c = todo.pop()
        out.append(c.raw if c.is_text else c.raw[min(base, c.indent):])
        todo += c.children[::-1]
    return out


class Section:
    """One block: its first line and the lines under it."""

    def __init__(self, node: _Node) -> None:
        self._node = node

    @property
    def line(self) -> str:
        """The first line of the block, without its indentation."""
        return self._node.text

    @property
    def lines(self) -> list[str]:
        """The lines under the first one, the block's own indentation removed."""
        kids = [c.indent for c in self._node.children if not c.is_text]
        return _lines(self._node, min(kids, default=0))

    def find(self, start: str) -> list[str]:
        """Every line under the first one, at any depth, that starts with this text, without its indentation."""
        return _find(self._node, start)

    def has(self, start: str) -> bool:
        """True when find() finds at least one line."""
        return bool(self.find(start))

    def section(self, start: str) -> list[Section]:
        """Every block inside this one, at any depth, whose first line starts with this text."""
        return _sections(self._node, start)

    def __repr__(self) -> str:
        return f"Section({self.line!r})"


def _v4(value: str) -> bool:
    """The value of an "ipv6 address" line is an IPv4 address: the line is not IPv6 (91.13 A7 on ios, R1)."""
    try:
        return IP(value.split("/")[0]).version == 4
    except ValueError:
        return False


def _vlans(old: VlanSet | None, words: list[str]) -> VlanSet:
    """Apply 'switchport trunk allowed vlan ...' words to what was allowed before."""
    every = VlanSet("1-4094")
    op, rest = (words[0], words[1:]) if words[0] in ("add", "remove", "except") else ("", words)
    arg = "".join(rest)
    if op == "add":
        return (old or VlanSet("")) + VlanSet(arg)
    if op == "remove":
        return (old or every) - VlanSet(arg)
    if op == "except":
        return every - VlanSet(arg)
    return every if arg == "all" else VlanSet("" if arg == "none" else arg)


class InterfaceConfig(Section):
    """An 'interface' block, read once when it is made. A line it cannot read leaves its field empty.

    name: the interface, as an Intf
    description: the description text, or empty
    shutdown: True when the block holds "shutdown"
    address: the primary IPv4 address as an IfAddr, or None
    mode: "access", "trunk", "routed" or empty
    access_vlan: the access VLAN number, or None
    trunk_vlans: the allowed VLANs of a trunk as a VlanSet, or None when not written
    ipv6_addresses: each "ipv6 address A/L" line with nothing after it, as an IfAddr, in block order
    ipv6_link_local: the address of the last "ipv6 address A link-local" line, or None
    ipv6_other: every other "ipv6 address" line, as written, without those two words"""

    # the value of an object pickled by version 0.3.0, which has no such field (DESIGN.md 91.10 1d-5, G13)
    _ipv6_link_local: IP | None = None

    # a property, so that a table of these objects keeps the columns of 0.3.0 in their order, this one last (91.13 A1)
    @property
    def ipv6_link_local(self) -> IP | None:
        """The address of the last "ipv6 address A link-local" line, or None."""
        return self._ipv6_link_local

    def __setstate__(self, state: dict[str, object]) -> None:
        self.__dict__.update({"ipv6_addresses": [], "ipv6_other": [], **state})

    def __init__(self, node: _Node) -> None:
        super().__init__(node)
        self.name = Intf(node.text.split()[1])  # ValueError when the name cannot be read
        self.description = ""
        self.shutdown = False
        self.address: IfAddr | None = None
        self.access_vlan: int | None = None
        self.trunk_vlans: VlanSet | None = None
        self.ipv6_addresses: list[IfAddr] = []
        self._ipv6_link_local = None
        self.ipv6_other: list[str] = []
        self._mode = ""
        routed = False
        for c in node.children:
            w = c.text.split()
            routed = routed or w == ["no", "switchport"] or (w[:2] == ["ip", "address"] and len(w) > 2) \
                or (w[:2] == ["ipv6", "address"] and len(w) > 2 and not _v4(w[2])) or w == ["ipv6", "enable"]  # 1d-5
            if w[:2] == ["ipv6", "address"]:
                self._ipv6(c.text.strip(), w)
                continue
            try:
                self._read(c.text, w)
            except (ValueError, IndexError):
                continue  # a line it cannot read leaves its field empty, never drops the interface
        self.mode = self._mode or ("routed" if routed else "")

    def _ipv6(self, line: str, w: list[str]) -> None:
        """An "ipv6 address" line (1d-5): only the forms seen are read, every other one is kept as text."""
        try:
            if len(w) == 3 and "/" in w[2] and IfAddr(w[2]).ip.version == 6:
                self.ipv6_addresses.append(IfAddr(w[2]))
                return
            if len(w) == 4 and w[3] == "link-local" and IP(w[2]).version == 6:
                self._ipv6_link_local = IP(w[2])
                return
        except ValueError:
            pass
        self.ipv6_other.append(line.split(None, 2)[2] if len(w) > 2 else "")

    def _read(self, line: str, w: list[str]) -> None:
        if w[0] == "description":
            self.description = line[len("description"):].strip()
        elif w == ["shutdown"]:
            self.shutdown = True
        elif w[:2] == ["ip", "address"] and len(w) > 2:
            if "secondary" not in w and w[2] != "dhcp":
                self.address = IfAddr(w[2] if "/" in w[2] else f"{w[2]}/{w[3]}")
        elif w[:3] == ["switchport", "mode", "access"]:
            self._mode = "access"
        elif w[:3] == ["switchport", "mode", "trunk"]:
            self._mode = "trunk"
        elif w[:3] == ["switchport", "access", "vlan"] and len(w) == 4:
            self.access_vlan = int(w[3])
        elif w[:4] == ["switchport", "trunk", "allowed", "vlan"] and len(w) > 4:
            self.trunk_vlans = _vlans(self.trunk_vlans, w[4:])


def interfaces(text: str, *, platform: str = "") -> list[InterfaceConfig]:
    """Every top-level interface block. One whose name Intf cannot read is left out."""
    out: list[InterfaceConfig] = []
    for n in _parse(text, platform=platform).children:
        if n.text.startswith("interface ") and len(n.text.split()) > 1:
            try:
                out.append(InterfaceConfig(n))
            except ValueError:
                continue
    return out


def hostname(text: str, *, platform: str = "") -> str:
    for n in _parse(text, platform=platform).children:
        w = n.text.split()
        if w[0] == "hostname" and len(w) > 1:
            return w[1]
    return ""


def find(text: str, start: str, *, platform: str = "") -> list[str]:
    return _find(_parse(text, platform=platform), start)


def sections(text: str, start: str, *, platform: str = "") -> list[Section]:
    return _sections(_parse(text, platform=platform), start)


def load_config(path: str, platform: str = "ios") -> Config:
    """A saved configuration, such as a nightly backup. Reads no device."""
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="replace")  # FileNotFoundError when missing
    taken = datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
    word = platforms.from_word(platform) or platform
    if word == "junos":
        from bogolang import junos
        name = junos.hostname(text)
    else:
        name = hostname(text, platform=word)
    return Config(Device(name=name or p.stem, ip=IP("0.0.0.0"), platform=word), text, taken)
