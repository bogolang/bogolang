"""What Bogolang can do on each platform (DESIGN.md 26.6): one table, read by the other modules.

Each platform has its netmiko name and a list of things it has. A thing is either a command that
reads it ("routes": "show ip route") or "" for a thing that needs no command of its own (the change
block, the device timer, the configuration object, the acl() test). A thing that is not in the list
is one the platform does not have, or one Bogolang does not do on it yet.

A device of another maker is written netmiko:NAME. It gets sessions, show, run and saved outputs,
and nothing else.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bogolang.device import Device

__all__ = ["NETMIKO", "netmiko_name", "serial_type", "has", "command", "need", "from_word", "MARKS", "sort_answer",
           "CONFIRMED", "confirmed", "OPENERS", "NESTED_OPENERS",
           "opens", "Shape"]

_IOS = {"config": "show running-config", "routes": "show ip route", "interfaces": "show ip interface brief",
        "cdp": "show cdp neighbors detail", "lldp": "show lldp neighbors detail",
        "optics": "show interfaces transceiver detail", "change": "", "timer": "", "confobj": "", "acl": "",
        "vrfs": "show vrf"}

_TABLE: dict[str, tuple[str, dict[str, str]]] = {
    "ios": ("cisco_ios", _IOS),
    "iosxe": ("cisco_ios", _IOS),
    "asa": ("cisco_asa", {"config": "show running-config", "routes": "show route",
                          "interfaces": "show interface ip brief", "change": "", "confobj": "", "acl": ""}),
    # netmiko knows it as cisco_wlc_ssh, and it is the name the public templates use
    "aireos": ("cisco_wlc_ssh", {"config": "show run-config commands", "interfaces": "show interface summary",
                                 "cdp": "show cdp neighbors detail"}),
    "nxos": ("cisco_nxos", {"config": "show running-config", "routes": "show ip route",
                            "interfaces": "show ip interface brief", "cdp": "show cdp neighbors detail",
                            "lldp": "show lldp neighbors detail", "change": "", "confobj": "", "vrfs": "show vrf",
                            "acl": ""}),
    # DESIGN.md 30. "paths" is the Junos form of the configuration object; "inherit" reads the
    # configuration with what it takes from groups.
    # The readers of 30.3 read the XML answers.
    "junos": ("juniper_junos", {"config": "show configuration", "confobj": "", "paths": "", "change": "", "timer": "", "acl": "",
                                "inherit": "show configuration | display inheritance no-comments",
                                "routes": "show route active-path | display xml",
                                "interfaces": "show interfaces terse | display xml",
                                "lldp": "show lldp neighbors detail | display xml",
                                "optics": "show interfaces diagnostics optics | display xml",
                                "vrfs": "show route instance | display xml"}),
}
NETMIKO: dict[str, str] = {p: n for p, (n, _) in _TABLE.items()}
_OTHER = "netmiko:"


def _netmiko_types() -> list[str]:
    try:
        from netmiko.ssh_dispatcher import platforms
    except ImportError as e:  # netmiko imports pyserial itself
        from bogolang.device import _missing
        raise _missing("pyserial" if e.name == "serial" else "netmiko") from None
    return platforms


def netmiko_name(platform: str) -> str:
    """The name netmiko and the templates use. ValueError for a platform nobody knows."""
    if platform in NETMIKO:
        return NETMIKO[platform]
    if platform.startswith(_OTHER):
        name = platform[len(_OTHER):]
        if name not in _netmiko_types():
            raise ValueError(f"'{name}' is not a platform netmiko knows. Its names are written as in "
                             "netmiko's own list, for example netmiko:arista_eos or netmiko:hp_procurve.")
        return name
    raise ValueError(f"'{platform}' is not a known platform. Known platforms: {', '.join(NETMIKO)}, "
                     f"or {_OTHER}NAME for a device of another maker.")


# other common spellings of the platforms Bogolang knows, as inventory systems write them
_ALIASES = {"cisco_ios": "ios", "cisco_xe": "iosxe", "cisco_iosxe": "iosxe", "ios-xe": "iosxe", "ios_xe": "iosxe",
            "cisco_asa": "asa", "cisco_nxos": "nxos", "nx-os": "nxos", "nx_os": "nxos",
            "cisco_wlc": "aireos", "cisco_wlc_ssh": "aireos",
            "juniper_junos": "junos", "juniper": "junos"}


def from_word(word: str) -> str:
    """The Bogolang platform for a platform word of an inventory, or "" when the word is not known.
    Many inventory systems write the names of the SSH package (cisco_ios, arista_eos ...):
    those are understood, and a maker Bogolang has no table for becomes netmiko:NAME."""
    w = word.strip().lower()
    if w in NETMIKO or w.startswith("netmiko:"):
        return w
    if w in _ALIASES:
        return _ALIASES[w]
    return f"netmiko:{w}" if w and w in _netmiko_types() else ""


def serial_type(platform: str) -> str:
    """netmiko's driver for the console port of this platform."""
    name = netmiko_name(platform) + "_serial"
    types = _netmiko_types()
    if name not in types:
        ok = [p for p, n in NETMIKO.items() if f"{n}_serial" in types]
        raise ValueError(f"netmiko has no console driver for platform '{platform}'. "
                         f"serial() works on: {', '.join(ok)}.")
    return name


def has(platform: str, thing: str) -> bool:
    return platform in _TABLE and thing in _TABLE[platform][1]


def command(d: Device, thing: str) -> str | None:
    """The command that reads this thing on d's platform, None when the platform has none."""
    return _TABLE[d.platform][1].get(thing) if d.platform in _TABLE else None


# --- the answers of a device to the lines of a change (DESIGN.md 90.21, 90.24) -----------------
#
# One row: (kind, mark, where, source). `where` is "start" (at the start of a line, after its
# spaces, letters as written), "any case" (the same, letters in any case) or "anywhere" (anywhere
# in a line). `source`: "seen" on a device, with its release; "maker", the maker's pages; "quoted",
# sessions quoted in public lists; "kept from 0.2.0", the marks 0.2.0 stopped a change on;
# "kept", the list of 0.2.0 on Junos; "chosen", in no page, chosen in 90.24.
# What no mark names is a warning, but on Junos, which prints what it does: there, information.
Mark = tuple[str, str, str, str]
_CARET: Mark = ("refusal", "at '^' marker", "anywhere", "maker")
# what 0.2.0 stopped a change on, on IOS, IOS-XE, ASA and NX-OS alike, anywhere in what the device
# printed: one mark too many only stops a change; one too few lets it go on (DESIGN.md 90.33 point 2)
_KEPT: list[Mark] = [("refusal", f"%{gap}{word}", "anywhere", "kept from 0.2.0")
                     for word in ("Invalid input", "Invalid command", "Incomplete command", "Ambiguous command",
                                  "Unknown command", "Unrecognized command") for gap in (" ", "")]
_IOS_MARKS: list[Mark] = [
    _CARET, *_KEPT,
    ("refusal", "% Invalid input", "start", "seen IOS-XE 17.3; maker"),
    ("refusal", "% Incomplete command", "start", "maker"),
    ("refusal", "% Ambiguous command", "start", "maker"),
    ("refusal", "%ERROR:", "start", "quoted"),
    ("refusal", "% Command failed", "start", "quoted"),
    ("refusal", "Command rejected", "anywhere", "quoted"),
    ("refusal", "command rejected", "anywhere", "quoted"),
    ("information", "Enter configuration commands, one per line.", "start", "seen IOS-XE 17.3; maker"),
    ("information", "Rollback Confirmed Change:", "start", "seen IOS-XE 17.3; quoted"),
    ("information", 'Enter "configure confirm"', "start", "quoted"),
]
MARKS: dict[str, list[Mark]] = {
    "ios": _IOS_MARKS,
    "iosxe": _IOS_MARKS,
    "asa": [_CARET, *_KEPT,
            ("refusal", "ERROR:", "start", "maker"),
            ("warning", "WARNING:", "start", "maker"),
            ("information", "INFO:", "start", "maker")],
    "nxos": [_CARET, *_KEPT,
             ("refusal", "% Invalid command", "start", "seen NX-OS 6.2; maker"),
             ("refusal", "% Permission denied", "start", "quoted"),
             ("refusal", "%Permission denied", "start", "quoted"),
             ("refusal", "Syntax error while parsing", "start", "quoted"),
             ("refusal", "ERROR:", "start", "chosen"),
             ("refusal", "Error:", "start", "chosen"),
             ("warning", "Warning:", "start", "maker"),
             ("information", "Enter configuration commands, one per line.", "start", "maker")],
    "junos": [("refusal", "syntax error", "start", "maker"),
              ("refusal", "unknown command", "start", "kept"),
              ("refusal", "missing argument", "start", "kept"),
              ("refusal", "error:", "any case", "maker"),
              ("warning", "warning:", "any case", "maker")],
}
# the answers to `configure confirm` known to mean the confirmation was taken, log messages apart; an
# empty answer is always taken. One row: (the whole answer, its rows joined by " / ", and its source).
# Empty: no page gives the device's words (90.24), and on IOS-XE 17.3 the answer seen was empty, which
# the rule above already takes (DESIGN.md 90.39). A row is added only with words seen, with the release
CONFIRMED: dict[str, list[tuple[str, str]]] = {"ios": [], "iosxe": []}


def confirmed(platform: str, answer: list[str]) -> bool:
    """The answer of `configure confirm`, log messages apart, says the confirmation was taken."""
    return not answer or " / ".join(answer) in [text for text, _ in CONFIRMED.get(platform, [])]


_GRAVE = {"": 0, "information": 1, "warning": 2, "refusal": 3}
# a log message of the device: %NAME-DIGIT-NAME:, with or without a time in front (90.24 point 4).
# In front may stand a sequence number, a date, an uptime (00:00:46, 1d02h), a clock time with the
# zone name the engineer gave after it, then one host name. A zone name is 1 to 8 letters, digits,
# + - _, of any case (IOS allows 7), and only right after a clock time: never a word alone such as
# WARNING: or ERROR:, which is itself a mark (DESIGN.md 90.35 point 3). One rule, for the answers and
# for the prompt (device.CISCO_PROMPT). It holds no group that captures and never crosses a line end.
LOG_MESSAGE = (r"[ \t]*(?:[*.]?(?:\d{1,2}:\d\d:\d\d(?:\.\d+)?:?[ \t]+[A-Za-z][\w+-]{0,7}:?"
               r"|\d[\d.:]*|\d+[ywdh]\d+[wdhm]:?|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
               r"[ \t]+)*(?:[\w.-]+[ \t]+)?%[A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)*-\d-[A-Za-z0-9_]+:")
_LOG = re.compile(LOG_MESSAGE)


def _kind_of_line(platform: str, line: str) -> str:
    text = line.strip()
    kinds = []
    for kind, mark, where, _ in MARKS.get(platform, []):
        if (mark in line if where == "anywhere" else
                text.lower().startswith(mark.lower()) if where == "any case" else text.startswith(mark)):
            kinds.append(kind)
    if kinds:
        return max(kinds, key=_GRAVE.__getitem__)
    return "information" if platform == "junos" else "warning"


def sort_answer(platform: str, lines: list[str]) -> tuple[str, list[str], list[str]]:
    """The kind of an answer (refusal, warning, information, or "" for none), its lines, and the log
    messages of the device that were among them, set apart. The answer takes the gravest kind of its
    lines. `lines` hold no echo, no prompt and no empty line."""
    logs = [x for x in lines if _LOG.match(x)]
    answer = [x for x in lines if not _LOG.match(x)]
    kind = max((_kind_of_line(platform, x) for x in answer), key=_GRAVE.__getitem__, default="")
    return kind, answer, logs


def need(d: Device, thing: str, what: str) -> None:
    """Refuse, in one plain sentence, a platform that does not have this thing. `what` names the function."""
    netmiko_name(d.platform)  # an unknown platform says so first
    if has(d.platform, thing):
        return
    ok = [p for p in _TABLE if has(p, thing)]
    other = " A netmiko: platform gets sessions, show, run and saved outputs only." if d.platform.startswith(_OTHER) else ""
    raise ValueError(f"{what} does not work on platform '{d.platform}' ({d.name}). "
                     f"Supported platforms: {', '.join(ok)}.{other}")


# --- the structure of the lines of a change (DESIGN.md 90.42) -------------------------------------

# the lines that open a place, by first words: for the warning of `bogo check` only; the run never
# reads it (DESIGN.md 90.42 point 11). One list for all platforms, long rather than short
OPENERS = ("interface", "vlan", "router", "line", "policy-map", "class-map", "class", "route-map",
           "ip access-list", "ipv6 access-list", "mac access-list", "object-group", "object", "vrf",
           "ip vrf", "vrf definition", "address-family", "ip dhcp pool", "ipv6 dhcp pool",
           "crypto pki trustpoint", "crypto map", "crypto isakmp policy", "crypto ikev2 proposal",
           "crypto ikev2 policy", "crypto ikev2 profile", "crypto ikev2 keyring", "key chain",
           "track", "ip sla", "zone", "zone-pair", "vsan database", "parameter-map", "aaa group server",
           "tunnel-group", "group-policy", "flow exporter", "flow monitor", "flow record", "dial-peer",
           "controller", "spanning-tree mst configuration", "event manager applet", "port-profile",
           "voice service", "archive", "redundancy", "monitor session")


# below another line, only these first words open a place (90.42 correction A): a missing warning
# costs nothing, a false one costs trust (` vrf forwarding A` under an interface opens nothing)
NESTED_OPENERS = ("address-family", "class")


def opens(line: str, nested: bool = False) -> bool:
    """The line starts with the words of a line that opens a place, in any letter case (90.42 point 11);
    nested: a line below another line, by the short list."""
    words = line.lower().split()
    return any(words[:len(o.split())] == o.split() for o in (NESTED_OPENERS if nested else OPENERS))


def _lead(line: str) -> str:
    """Leading white space: spaces and tabs (DESIGN.md 90.42 point 1)."""
    return line[:len(line) - len(line.lstrip(" \t"))]


class Shape:
    """What the indentation of the lines of a section says (DESIGN.md 90.42 point 1): which lines are
    command lines, their level, parent, next command line, the lines under them, and the three cases
    of an indentation that cannot be read. Indexes are those of `lines`; -1 is none."""

    def __init__(self, lines: list[str]) -> None:
        n = len(lines)
        self.command = [bool(x.strip(" \t")) and not x.lstrip(" \t").startswith("!") for x in lines]
        self.level = [len(_lead(x)) for x in lines]
        self.parent, self.next = [-1] * n, [-1] * n
        # (index, kind) of the first line of each case that cannot be read: "tab", "parent", "uneven"
        self.fault: list[tuple[int, str]] = []
        cmds = [i for i in range(n) if self.command[i]]
        least = min((self.level[i] for i in cmds), default=0)
        self._least = least
        self.levels = len({self.level[i] for i in cmds})
        for i, c in enumerate(cmds):
            for k in range(cmds[i - 1] + 1 if i else 0, c):
                self.next[k] = c
            if i:
                self.next[cmds[i - 1]] = c
        tab = next((i for i, x in enumerate(lines) if "\t" in _lead(x)), -1)
        found: dict[str, int] = {} if tab < 0 else {"tab": tab}
        open_: list[int] = []  # the command lines still open above, levels rising
        for i, c in enumerate(cmds):
            before = cmds[i - 1] if i else -1
            while open_ and self.level[open_[-1]] >= self.level[c]:
                open_.pop()
            # a dedent must come back to the level of a line still open above, as Python reads one
            if before >= 0 and self.level[c] < self.level[before] and not self._was_open(c, before):
                found.setdefault("uneven", c)
            if open_:
                self.parent[c] = open_[-1]
            elif self.level[c] > least:
                found.setdefault("parent", c)
            open_.append(c)
        self.fault = sorted(((i, k) for k, i in found.items()), key=lambda f: f[0])

    def _was_open(self, c: int, before: int) -> bool:
        """The level of c is the level of the line before it or of one of its ancestors (90.42 point 1, case 3)."""
        if self.level[c] == self._least:  # the first level is always open; a line with no parent is case 2
            return True
        k = before
        while k >= 0:
            if self.level[k] == self.level[c]:
                return True
            k = self.parent[k]
        return False

    def first(self, i: int) -> bool:
        return self.command[i] and self.level[i] == self._least

    def under(self, i: int) -> bool:
        """Command line i has lines under it: the next command line is more indented."""
        return self.next[i] >= 0 and self.level[self.next[i]] > self.level[i]

    def sibling(self, a: int, b: int) -> bool:
        return a >= 0 and b >= 0 and self.level[a] == self.level[b] and self.parent[a] == self.parent[b]

    def block(self, i: int) -> list[int]:
        """The command lines under command line i, in order."""
        out, k = [], self.next[i]
        while k >= 0 and self.level[k] > self.level[i]:
            out.append(k)
            k = self.next[k]
        return out
