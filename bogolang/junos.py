"""A Junos configuration read into paths (DESIGN.md 30.4).

Junos writes a configuration with braces, or as `set` lines. Both say the same thing. Each statement
becomes one path of words, as in the `set` form without the word `set`. Only leaves are statements.

The reader never leaves a line out: a line it cannot turn stops the reading with a ValueError that
names the line. The message never shows the line itself, because a configuration holds secrets.
"""
from __future__ import annotations

import re
from functools import lru_cache

from bogolang.confobj import InterfaceConfig, Section
from bogolang.net import IP, IfAddr, Intf, VlanSet

__all__ = ["Statement", "parse", "find", "sections", "hostname", "set_lines", "inactive", "warnings",
           "interfaces", "JunosInterface"]

Path = tuple[str, ...]
_PREFIXES = ("inactive:", "protect:", "replace:")
# what a virtual chassis or a cluster prints above its prompt
_BANNER = re.compile(r"^\{(master|backup|linecard|primary|secondary)(:[^}]*)?\}$")


class Statement:
    """One leaf of the configuration. `off` is true when Junos ignores it (inactive: or deactivate)."""

    __slots__ = ("path", "off")

    def __init__(self, path: Path, off: bool) -> None:
        self.path = path
        self.off = off

    def __repr__(self) -> str:
        return f"Statement({' '.join(self.path)!r}{', off' if self.off else ''})"


def _bad(line: int, why: str) -> ValueError:
    return ValueError(f"line {line} of the Junos configuration cannot be read: {why}")


def _words(text: str, line: int = 0) -> list[str]:
    """Cut at spaces. A quoted string is one word and keeps its quotes."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        if text[i].isspace():
            i += 1
            continue
        j = i
        while j < n and not text[j].isspace():
            if text[j] == '"':
                j += 1
                while j < n and text[j] != '"':
                    j += 2 if text[j] == "\\" else 1
                if j >= n:
                    raise _bad(line, "a quoted string is never closed.") if line else \
                        ValueError(f"a quoted string is never closed in '{text}'")
            j += 1
        out.append(text[i:j])
        i = j
    return out


def _tokens(text: str) -> list[tuple[str, str, int]]:
    """(kind, text, line). Kinds: w (word), { } ; [ ] and nl (end of line)."""
    out: list[tuple[str, str, int]] = []
    i, n, line = 0, len(text), 1
    while i < n:
        c = text[i]
        if c == "\n":
            out.append(("nl", "", line))
            line += 1
            i += 1
        elif c.isspace():
            i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                raise _bad(line, "a comment that starts with /* is never closed.")
            line += text.count("\n", i, end)
            i = end + 2
        elif c == "#":
            while i < n and text[i] != "\n":
                i += 1
        elif c in "{};[]":
            out.append((c, c, line))
            i += 1
        else:
            j, start = i, line
            while j < n and not text[j].isspace() and text[j] not in "{};[]":
                if text[j] == '"':
                    j += 1
                    while j < n and text[j] != '"':
                        if text[j] == "\n":
                            line += 1
                        j += 2 if text[j] == "\\" else 1
                    if j >= n:
                        raise _bad(start, "a quoted string is never closed.")
                j += 1
            out.append(("w", text[i:j], start))
            i = j
    out.append(("nl", "", line))
    return out


_Marks = list[tuple[Path, int]]  # a switched-off path, and how many statements stood before its end


def _braces(text: str) -> tuple[list[Statement], _Marks]:
    text = "\n".join("" if _BANNER.match(x.strip()) else x for x in text.split("\n"))
    stmts: list[Statement] = []
    marks: _Marks = []
    stack: list[tuple[Path, bool, bool, int, int]] = []  # path, off, marked, line, statements before
    cur: list[str] = []
    members: list[str] | None = None  # the words of a [ list ]
    closed = False  # the list has met its ]
    mark = False  # inactive: stands in front
    began = False  # a prefix or a word of a statement has been read
    for kind, word, line in _tokens(text):
        prefix: Path = stack[-1][0] if stack else ()
        off = (stack[-1][1] if stack else False) or mark
        if kind == "w":
            if closed:
                raise _bad(line, "there are words after a ].")
            if members is not None:
                members.append(word)
            elif not cur and word in _PREFIXES:
                mark = mark or word == "inactive:"
                began = True
            else:
                cur.append(word)
                began = True
        elif kind == "[":
            if not cur or members is not None:
                raise _bad(line, "a [ is not where a list can start.")
            members = []
        elif kind == "]":
            if members is None or closed:
                raise _bad(line, "a ] closes no list.")
            closed = True
        elif kind == ";":
            if not cur or (members is not None and not closed):
                raise _bad(line, "a ; ends no statement.")
            base = prefix + tuple(cur)
            for path in [base + (m,) for m in members or []] or [base]:
                stmts.append(Statement(path, off))
            if mark:
                marks.append((base, len(stmts)))
            cur, members, closed, mark, began = [], None, False, False, False
        elif kind == "{":
            if not cur or members is not None:
                raise _bad(line, "a { opens no block.")
            stack.append((prefix + tuple(cur), off, mark, line, len(stmts)))
            cur, mark, began = [], False, False
        elif kind == "}":
            if began:
                raise _bad(line, "a statement does not end with ; or {.")
            if not stack:
                raise _bad(line, "a } closes no block.")
            path, was_off, marked, _, before = stack.pop()
            if len(stmts) == before:  # an empty block is a statement
                stmts.append(Statement(path, was_off))
            if marked:
                marks.append((path, len(stmts)))
        elif began:  # the end of a line
            raise _bad(line, "a statement does not end with ; or {.")
    if stack:
        raise _bad(stack[-1][3], "the block opened here is never closed.")
    return stmts, marks


def _starts(path: Path, words: Path) -> bool:
    return path[:len(words)] == words


def _no_comments(words: list[str]) -> list[str]:
    """Without the /* ... */ the device writes in a set line, such as /* SECRET-DATA */ for a secret it hides."""
    out: list[str] = []
    inside = False
    for w in words:
        if not inside and w.startswith("/*"):
            inside = True
        if not inside:
            out.append(w)
        if inside and w.endswith("*/"):
            inside = False
    return out


def _set(text: str) -> tuple[list[Statement], _Marks]:
    stmts: list[Statement] = []
    marks: _Marks = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#") or _BANNER.match(line):
            continue
        w = _no_comments(_words(line, n))
        rest = tuple(w[1:])
        if w[0] == "protect":
            continue
        if w[0] not in ("set", "deactivate") or not rest:
            raise _bad(n, "in the set form a line starts with set or deactivate, and names a statement.")
        if w[0] == "set":
            stmts.append(Statement(rest, False))
            continue
        hit = [i for i, s in enumerate(stmts) if _starts(s.path, rest)]
        if not hit:
            raise _bad(n, "it switches off a statement that is not in the lines above it.")
        for i in hit:
            stmts[i].off = True
        marks.append((rest, hit[-1] + 1))
    marks.sort(key=lambda m: m[1])  # stable: the lines of one place keep their order
    return stmts, marks


def _first(text: str) -> str:
    for raw in text.splitlines():
        if raw.strip() and not raw.strip().startswith("#"):
            return raw.strip()
    return ""


@lru_cache(maxsize=8)
def _read(text: str) -> tuple[tuple[Statement, ...], tuple[tuple[Path, int], ...]]:
    stmts, marks = _set(text) if _first(text).split(None, 1)[:1] in (["set"], ["deactivate"]) else _braces(text)
    return tuple(stmts), tuple(marks)


def parse(text: str) -> list[Statement]:
    """Every statement, in the order of the text, from either form."""
    return [Statement(s.path, s.off) for s in _read(text)[0]]


def _needle(start: str) -> Path:
    words = tuple(_words(start))
    if not words:
        raise ValueError("Give the first words of the statements to find. The text given is empty.")
    return words


def _in_effect(text: str, needle: Path) -> list[Path]:
    """Not switched off, and not a pattern under `groups`, unless the search itself starts with groups."""
    groups = needle[0] == "groups"
    return [s.path for s in _read(text)[0] if not s.off and (groups or s.path[0] != "groups")]


def _at(path: Path, needle: Path) -> int:
    """Where the words stand side by side in the path, -1 when they do not."""
    for i in range(len(path) - len(needle) + 1):
        if path[i:i + len(needle)] == needle:
            return i
    return -1


def _find(paths: list[Path], needle: Path) -> list[str]:
    return [" ".join(p) for p in paths if _at(p, needle) >= 0]


def _sections(paths: list[Path], needle: Path) -> list[Section]:
    blocks: dict[Path, list[Path]] = {}
    for p in paths:
        i = _at(p, needle)
        if i >= 0:
            rest = p[i + len(needle):]
            blocks.setdefault(p[:i + len(needle)], []).extend([rest] if rest else [])
    return [JunosSection(block, rests) for block, rests in blocks.items()]


class JunosSection(Section):
    """One block of a Junos configuration: its path, and the statements under it without that path."""

    def __init__(self, path: Path, rests: list[Path]) -> None:  # the IOS reading of Section is not used
        self._path = path
        self._rests = rests

    @property
    def line(self) -> str:
        return " ".join(self._path)

    @property
    def lines(self) -> list[str]:
        return [" ".join(r) for r in self._rests]

    def find(self, start: str) -> list[str]:
        return _find(self._rests, _needle(start))

    def has(self, start: str) -> bool:
        return bool(self.find(start))

    def section(self, start: str) -> list[Section]:
        return _sections(self._rests, _needle(start))

    def __repr__(self) -> str:
        return f"Section({self.line!r})"


def find(text: str, start: str) -> list[str]:
    needle = _needle(start)
    return _find(_in_effect(text, needle), needle)


def sections(text: str, start: str) -> list[Section]:
    needle = _needle(start)
    return _sections(_in_effect(text, needle), needle)


def hostname(text: str) -> str:
    for p in _in_effect(text, ("system",)):
        if p[:2] == ("system", "host-name") and len(p) == 3:
            return p[2].strip('"')
    return ""


def set_lines(text: str) -> list[str]:
    """The whole configuration in the set form. A deactivate line follows the last statement of what it switches off."""
    stmts, marks = _read(text)
    out: list[str] = []
    for i in range(len(stmts) + 1):
        out.extend("deactivate " + " ".join(path) for path, at in marks if at == i)
        if i < len(stmts):
            out.append("set " + " ".join(stmts[i].path))
    return out


def inactive(text: str) -> list[str]:
    return [" ".join(path) for path, _ in _read(text)[1]]


def warnings(text: str, inherited: bool = False) -> list[str]:
    """`inherited`: the text was read from the device with what it takes from groups."""
    paths = _in_effect(text, ("system",))
    out: list[str] = []
    if "/* SECRET-DATA */" in text:  # seen on Junos 26.2: a login without the `secret` permission
        out.append("The device hid its secrets from this login (SECRET-DATA). "
                   "This configuration cannot restore them.")
    if inherited:
        return out
    if any("apply-groups" in p for p in paths):
        out.append("This configuration uses apply-groups. The statements it inherits from groups are not counted: "
                   "a saved file does not show them. An audit of the live device reads them.")
    if any(p[:2] == ("interfaces", "interface-range") for p in paths):
        out.append("This configuration uses interfaces interface-range. In cfg.interfaces the members of an "
                   "interface-range do not get its statements.")
    return out


# Words under `interfaces` that are not interfaces.
_NOT_INTERFACES = frozenset({"interface-range", "interface-set", "traceoptions", "apply-groups",
                             "apply-groups-except"})


class JunosInterface(JunosSection, InterfaceConfig):
    """An interface or a unit of a Junos configuration (DESIGN.md 30.4). The IOS reading is not used."""

    def __init__(self, name: Intf, path: Path, rests: list[Path], off: bool, vlans: dict[str, int]) -> None:
        JunosSection.__init__(self, path, rests)
        self.name = name
        self.description = ""
        self.shutdown = off or ("disable",) in rests
        self.address: IfAddr | None = None
        self.access_vlan: int | None = None
        self.trunk_vlans: VlanSet | None = None
        self.mode = ""
        self.ipv6_addresses: list[IfAddr] = []
        self._ipv6_link_local = None  # Junos has no such line (1d-6)
        self.ipv6_other: list[str] = []
        for r in rests:
            if r[0] == "description" and len(r) == 2:
                q = r[1]
                self.description = q[1:-1] if len(q) > 1 and q[0] == q[-1] == '"' else q
                break
        if path[2:3] != ("unit",):
            return
        switching = [r[2:] for r in rests if r[:2] == ("family", "ethernet-switching")]
        addresses = [r for r in rests if r[:3] == ("family", "inet", "address") and len(r) > 3]
        if addresses:
            try:
                self.address = IfAddr(addresses[0][3])
            except ValueError:
                pass  # a value that cannot be read leaves its field empty
        addresses6 = [r for r in rests if r[:3] == ("family", "inet6", "address") and len(r) > 3]
        routed6 = False  # 91.13 A7: only a value whose address reads as IPv6 makes the unit routed
        for r in addresses6:
            try:
                routed6 = routed6 or IP(r[3].split("/")[0]).version == 6
            except ValueError:
                pass
        for r in addresses6:  # 1d-6: only A/L with nothing after it; other family inet6 lines are not kept (D58)
            try:
                if len(r) == 4 and "/" in r[3] and IfAddr(r[3]).ip.version == 6:
                    self.ipv6_addresses.append(IfAddr(r[3]))
                    continue
            except ValueError:
                pass
            self.ipv6_other.append(" ".join(r[3:]))
        if switching:
            modes = [r[1] for r in switching if r[:1] in (("interface-mode",), ("port-mode",)) and len(r) == 2]
            # no mode word is access, the Junos default; a word it cannot read leaves the mode empty
            self.mode = (modes[0] if modes[0] in ("trunk", "access") else "") if modes else "access"
            members = [r[2] for r in switching if r[:2] == ("vlan", "members") and len(r) == 3]
            found = [_members(m, vlans) for m in members]
            if self.mode == "access":
                if len(found) == 1 and found[0] is not None and len(found[0]) == 1:
                    self.access_vlan = next(iter(found[0]))
            elif self.mode == "trunk" and found and all(f is not None for f in found):
                self.trunk_vlans = VlanSet(",".join(str(f) for f in found if f is not None))
        elif addresses or routed6:  # an inet6 address alone makes it routed too (D59, 91.13 A7)
            self.mode = "routed"


def _members(word: str, vlans: dict[str, int]) -> VlanSet | None:
    """One `vlan members` word: a number, a range, all, or a VLAN name. None when it cannot be read."""
    if word == "all":
        return VlanSet("1-4094")
    if re.fullmatch(r"\d+(-\d+)?", word):
        try:
            return VlanSet(word)
        except ValueError:
            return None
    n = vlans.get(word.strip('"'))
    return VlanSet(str(n)) if n is not None else None


def interfaces(text: str) -> list[InterfaceConfig]:
    """One entry per interface, then one per unit, in the order of the text. Only statements in effect.
    An interface whose name cannot be read is left out, as on IOS."""
    paths = _in_effect(text, ("interfaces",))
    vlans: dict[str, int] = {}
    for p in paths:
        if len(p) == 4 and p[0] == "vlans" and p[2] == "vlan-id" and p[3].isdigit():
            vlans.setdefault(p[1].strip('"'), int(p[3]))
    blocks: dict[str, dict[str, list[Path]]] = {}  # interface -> unit ("" for the interface) -> rests
    for p in paths:
        if p[0] != "interfaces" or len(p) < 2 or p[1] in _NOT_INTERFACES:
            continue
        units = blocks.setdefault(p[1], {"": []})
        units[""].extend([p[2:]] if len(p) > 2 else [])
        if p[2:3] == ("unit",) and len(p) > 3:
            units.setdefault(p[3], []).extend([p[4:]] if len(p) > 4 else [])
    out: list[InterfaceConfig] = []
    for intf, units in blocks.items():
        try:
            name = Intf.exact(intf)
        except ValueError:
            continue
        top = JunosInterface(name, ("interfaces", intf), units[""], False, vlans)
        out.append(top)
        for unit, rests in units.items():
            if unit:
                try:
                    uname = Intf.exact(f"{intf}.{unit}")
                except ValueError:
                    continue
                out.append(JunosInterface(uname, ("interfaces", intf, "unit", unit), rests, top.shutdown, vlans))
    return out
