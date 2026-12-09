"""Access-list test (DESIGN.md 21.5): would this list let this traffic pass, and which line decides?

IOS and IOS-XE lists, standard and extended, with a name or a number, and the object groups
they name (DESIGN.md 90.50); IOS and IOS-XE IPv6 lists (DESIGN.md 90.51); ASA lists, with their
objects and object groups, read with network masks, never wildcards (DESIGN.md 90.53); NX-OS IPv4
and IPv6 lists in block form, with their object groups, read from the maker's published pages
(DESIGN.md 90.54). A Junos firewall filter is read by junosacl.py.

The one rule above all others here: NEVER GUESS. A line this code does not fully
understand, or a line whose answer depends on something the question did not say (the
protocol, a port), stops the test with an AclError that names the line. A wrong
"permitted" is worse than no answer.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Callable, Iterator, TypeVar

from . import junos, platforms
from .confobj import Section, _Node, _parse
from .device import Config
from .net import IP

_T = TypeVar("_T")
_MAX_NEST = 100  # group-object levels a walk follows below the group a line names (DESIGN.md 90.57)
_TOO_DEEP = ("The object group '{}' holds groups nested too deep for the access-list test to follow, so it cannot "
             "read this line: {}")  # E11 (DESIGN.md 90.50, 90.57)
_Test = tuple[str, list[int]]
_Svc = tuple[str, _Test | None, _Test | None, str]  # protocol, source test, destination test, ICMP kind
# an ASA network member or side (DESIGN.md 90.53 8.2): ("in", low, high, "", ""), ("out", 0, 0, "", ""), or
# ("fqdn", 0, 0, object, body): not sure for every IPv4 address
_Net = tuple[str, int, int, str, str]

__all__ = ["Acl", "AclUse", "AclError", "Verdict", "acl"]

_PROTOCOLS = ("ip", "tcp", "udp", "icmp")
# options at the end of a line that do not change which traffic it matches
_HARMLESS = ("log", "log-input")
# the port names IOS writes in place of numbers
_PORTS = {
    "bgp": 179, "biff": 512, "bootpc": 68, "bootps": 67, "chargen": 19, "cmd": 514, "daytime": 13, "discard": 9,
    "dnsix": 195, "domain": 53, "echo": 7, "exec": 512, "finger": 79, "ftp": 21, "ftp-data": 20, "gopher": 70,
    "hostname": 101, "ident": 113, "irc": 194, "isakmp": 500, "klogin": 543, "kshell": 544, "login": 513,
    "lpd": 515, "mobile-ip": 434, "msrpc": 135, "nameserver": 42, "netbios-dgm": 138, "netbios-ns": 137,
    "netbios-ss": 139, "nntp": 119, "non500-isakmp": 4500, "ntp": 123, "pim-auto-rp": 496, "pop2": 109,
    "pop3": 110, "rip": 520, "smtp": 25, "snmp": 161, "snmptrap": 162, "sunrpc": 111, "syslog": 514,
    "tacacs": 49, "talk": 517, "telnet": 23, "tftp": 69, "time": 37, "uucp": 540, "who": 513, "whois": 43,
    "www": 80, "xdmcp": 177,
}
# a protocol may be written as its number
_BY_NUMBER = {"1": "icmp", "6": "tcp", "17": "udp"}
# words that change which traffic a line matches: never to be taken for the tag that may follow `log`
_MEANINGFUL = ("established", "time-range", "fragments", "dscp", "precedence", "tos", "ttl", "option", "reflect",
               "match-all", "match-any", "ack", "fin", "psh", "rst", "syn", "urg", "eq", "neq", "gt", "lt", "range")


class AclError(ValueError):
    """The test cannot answer without guessing."""


class Verdict:
    """True when the traffic passes. .line is the line that decides, .number its place in the list."""
    __slots__ = ("permitted", "line", "number")

    def __init__(self, permitted: bool, line: str, number: int) -> None:
        self.permitted = permitted
        self.line = line
        self.number = number  # 0 for the deny that ends every list

    def __bool__(self) -> bool:
        return self.permitted

    def __str__(self) -> str:
        word = "permitted" if self.permitted else "denied"
        return f"{word} by line {self.number}: {self.line}" if self.number else f"{word}: {self.line}"

    def __repr__(self) -> str:
        return f"Verdict({self})"


def _number(ip: IP) -> int:
    return int(ip.to_python())


def _port(word: str, line: str) -> int:
    if word.isdigit() and 0 <= int(word) <= 65535:
        return int(word)
    if word in _PORTS:
        return _PORTS[word]
    raise AclError(f"The access-list test does not know the port '{word}' in this line: {line}")


class _Words:
    """The words of one line, read from left to right."""

    def __init__(self, line: str) -> None:
        self.line = line
        self.words = line.split()
        self.at = 0
        self.unknown_port = ""  # a port name the test does not know: it matters only if the addresses match
        self.ascii = False  # an IPv6 line: a port number is ASCII digits only (DESIGN.md 90.51, H32)

    def _digits(self, word: str) -> bool:
        return word.isdigit() and (word.isascii() or not self.ascii)

    def _port(self, word: str) -> int:
        if self.ascii and word.isascii() and word.isdigit():  # int() of a very long text fails: zeros first
            digits = word.lstrip("0") or "0"
            if len(digits) <= 5 and int(digits) <= 65535:
                return int(digits)
            raise AclError(f"The access-list test does not know the port '{word}' in this line: {self.line}")
        return _port(word, self.line)

    def peek(self) -> str:
        return self.words[self.at] if self.at < len(self.words) else ""

    def take(self) -> str:
        if self.at >= len(self.words):
            raise AclError(f"The access-list test cannot read this line, it stops too early: {self.line}")
        self.at += 1
        return self.words[self.at - 1]

    def address(self, alone: bool = False) -> tuple[int, int]:
        """(base, wildcard) of `any`, `host A`, `A W` and, with alone (a standard list), a lone `A`."""
        word = self.take()
        if word == "any":
            return 0, 0xFFFFFFFF
        if word in ("object-group", "addrgroup", "any4", "any6", "interface", "object"):
            raise AclError(f"The access-list test does not understand '{word}' in this line: {self.line}")
        if word == "host":
            return self._ip(self.take()), 0
        base = self._ip(word)
        nxt = self.peek()
        if nxt and nxt[0].isdigit() and nxt.count(".") == 3:
            return base, self._ip(self.take())
        if not alone:
            raise AclError(f"The access-list test cannot read this line, the address '{word}' has no wildcard: "
                           f"{self.line}")
        return base, 0

    def _ip(self, word: str) -> int:
        try:
            ip = IP(word)
        except ValueError:
            raise AclError(f"The access-list test cannot read the address '{word}' in this line: {self.line}") from None
        if ip.version != 4:
            raise AclError(f"The access-list test reads IPv4 lists only. Line: {self.line}")
        return _number(ip)

    def ports(self) -> tuple[str, list[int]] | None:
        """The port test that stands here, if one does: (operator, port numbers)."""
        op = self.peek()
        if op not in ("eq", "neq", "gt", "lt", "range"):
            return None
        self.take()
        if op == "range":
            if not self.ascii:
                return op, [self._one_port(), self._one_port()]
            kept, self.unknown_port = self.unknown_port, ""
            written = " ".join(self.words[self.at:self.at + 2])
            found = [self._one_port(), self._one_port()]
            if not self.unknown_port and found[0] > found[1]:  # an IPv6 line: a backwards range is not guessed (H34)
                raise AclError(f"The access-list test does not know the port 'range {written}' in this line: {self.line}")
            self.unknown_port = kept or self.unknown_port
            return op, found
        if op in ("gt", "lt"):
            return op, [self._one_port()]
        found = [self._one_port()]  # eq and neq take a list of ports
        while self.peek() and (self._digits(self.peek()) or self.peek() in _PORTS
                               or self.ascii and self.peek().isdigit()):  # other digits on an IPv6 line: H32
            found.append(self._one_port())
        return op, found


    def _one_port(self) -> int:
        """The port that stands here. A name the test does not know is kept in unknown_port and
        read as 0: the line is then refused only if its addresses match (DESIGN.md 64.2)."""
        word = self.take()
        if self._digits(word) or word in _PORTS or not word.replace("-", "").isalnum() or word in ("any", "host"):
            return self._port(word)
        self.unknown_port = self.unknown_port or word
        return 0


def _addr_match(ip: int, specs: list[tuple[int, int]]) -> bool:
    """Is ip in one of these (base, wildcard) pairs? One pair for an address of a line, one or more
    for each member of a network group."""
    return any((ip ^ base) & ~wild & 0xFFFFFFFF == 0 for base, wild in specs)


# --- object groups (DESIGN.md 90.50) ---------------------------------------------------------------

def _ip4(word: str) -> int | None:
    try:
        ip = IP(word)
    except ValueError:
        return None
    return _number(ip) if ip.version == 4 else None


def _net_member(words: list[str]) -> list[tuple[int, int]] | None:
    """(base, wildcard) pairs of a network member (90.50 4.9); None for a form the test does not know.
    The mask of a member is a net mask, not the wildcard of a list line."""
    if words == ["any"]:
        return [(0, 0xFFFFFFFF)]
    if len(words) == 2 and words[0] == "host":
        a = _ip4(words[1])
        return None if a is None else [(a, 0)]
    if len(words) == 3 and words[0] == "range":
        lo, hi = _ip4(words[1]), _ip4(words[2])
        if lo is None or hi is None or lo > hi:
            return None
        nets = ipaddress.summarize_address_range(ipaddress.IPv4Address(lo), ipaddress.IPv4Address(hi))
        return [(int(n.network_address), int(n.hostmask)) for n in nets]
    length: str | None = None
    if len(words) == 1 and words[0].count("/") == 1:  # A/len
        text, length = words[0].split("/")
    elif len(words) == 2:  # A /len or A M
        text = words[0]
        if words[1].startswith("/"):
            length = words[1][1:]
    else:
        return None
    a = _ip4(text)
    if a is None:
        return None
    if length is not None:
        if not (length.isascii() and length.isdigit()) or int(length) > 32:
            return None
        wild = (1 << (32 - int(length))) - 1
    else:
        mask = _ip4(words[1])
        if mask is None:
            return None
        wild = ~mask & 0xFFFFFFFF
        if wild & (wild + 1):  # ones on the left only
            return None
    return None if a & wild else [(a, wild)]


def _svc_port(word: str) -> int | None:
    if word.isascii() and word.isdigit() and int(word) <= 65535:
        return int(word)
    return _PORTS.get(word)


def _svc_test(words: list[str]) -> tuple[_Test | None, list[str]] | None:
    """The port test at the head of words, if one stands there, and the words after it. None for a
    test that cannot be read."""
    if not words or words[0] not in ("eq", "neq", "lt", "gt", "range"):
        return None, words
    n = 3 if words[0] == "range" else 2
    found = [p for p in map(_svc_port, words[1:n]) if p is not None]
    if len(found) != n - 1 or (n == 3 and found[0] > found[1]):
        return None
    return (words[0], found), words[n:]


def _svc_member(words: list[str]) -> _Svc | None:
    """A service member (90.50 4.10); None for a form the test does not know."""
    first = _BY_NUMBER.get(words[0], words[0])
    if len(words) == 1 and (first in ("ip", "icmp", "tcp", "udp", "tcp-udp") or first in _OTHER_PROTOCOLS
                            or first.isascii() and first.isdigit() and first == str(int(first))
                            and 1 <= int(first) <= 255):  # no leading zero (06): its meaning is not known
        return first, None, None, ""
    if len(words) == 2 and words[0] == "icmp" and ":" not in words[1]:
        return "icmp", None, None, words[1]
    if words[0] not in ("tcp", "udp", "tcp-udp"):
        return None
    rest = words[1:]
    src: _Test | None = None
    if rest[:1] == ["source"]:
        got = _svc_test(rest[1:])
        if got is None or got[0] is None:
            return None
        src, rest = got
    got = _svc_test(rest)
    if got is None or got[1]:
        return None
    return words[0], src, got[0], ""


def _carries(proto: str, protocol: str) -> bool:
    """Can a service member of this protocol carry the protocol asked (tcp, udp or icmp)?"""
    return proto in ("ip", protocol) or (proto == "tcp-udp" and protocol in ("tcp", "udp"))


def _groups(root: _Node) -> dict[str, list[tuple[str, list[str]]]]:
    """Every object group at the top level: name -> [(head line, member lines), one per head]."""
    found: dict[str, list[tuple[str, list[str]]]] = {}
    for node in root.children:
        words = node.text.split()
        if node.indent == 0 and words[:1] == ["object-group"] and len(words) >= 3:
            found.setdefault(words[2], []).append((node.text, [x.strip() for x in Section(node).lines]))
    return found


def _port_match(port: int, test: tuple[str, list[int]]) -> bool:
    op, values = test
    if op == "eq":
        return port in values
    if op == "neq":
        return port not in values
    if op == "gt":
        return port > values[0]
    if op == "lt":
        return port < values[0]
    return values[0] <= port <= values[1]


@dataclass(frozen=True, slots=True)
class AclUse:
    """One place where a configuration applies an access list to traffic. Read-only.

    place: "interface", "line", "global" (ASA access-group ... global) or "control-plane" (ASA
    access-group ... interface NAME control-plane: traffic to the device itself)
    name: the interface as the configuration writes it (on an ASA the name the access-group line gives;
    on Junos interface.unit, such as ge-0/0/0.0); the line (vty 0 4 on IOS, vty on NX-OS); "" for global
    direction: "in" or "out"
    line: the line of the configuration that applies the list: its text with the spaces at both ends
    removed and the inner spaces as written (on Junos the statement, its words joined by single spaces)"""

    place: str
    name: str
    direction: str
    line: str


class Acl:
    """An IPv4 or IPv6 access list, read from a configuration by acl(). On Junos it is a firewall
    filter of family inet or inet6.

    name: its name or number
    kind: "standard", "extended" or "ipv6"; "asa-extended" or "asa-standard" on an ASA (read with
    network masks, never wildcards); "nxos" or "nxos-ipv6" on NX-OS; "filter" or "filter6" on Junos
    lines: the permit and deny lines in order, without sequence numbers (an IPv6 list keeps a
    `sequence N` written at the head of an entry; an ASA list keeps its inactive lines; an NX-OS
    list keeps its sequence numbers, in text order, never sorted, and a list-level `fragments`
    line, and, when an entry has no number, the remarks); on Junos the names of the terms, in
    order
    applied, other_uses: where the configuration applies the list, and the other lines that name
    it (a list read by acl() only)"""

    # DESIGN.md 90.56 (U-D5): the uses live in a slot, not in the instance's dictionary, so vars() stays as it was
    __slots__ = ("_uses", "__dict__", "__weakref__")
    _uses: tuple[tuple[tuple[str, str, str, str], ...], tuple[str, ...]]  # set by acl() only
    _groups: dict[str, list[tuple[str, list[str]]]] = {}  # never changed in place: an Acl pickled by 0.2.0 has none
    # the objects of an ASA configuration; set by acl() on an ASA list only (DESIGN.md 90.53, A-D37)
    _objects: dict[str, list[tuple[str, list[str]]]] = {}

    def __init__(self, name: str, kind: str, lines: list[str]) -> None:
        self.name = name
        self.kind = kind  # "standard", "extended" or "ipv6"; "filter" or "filter6" on Junos
        self.lines = lines  # permit and deny lines only, in order; a `sequence N` written in an IPv6 entry stays
        self._groups = {}  # set by acl(): checked only when a line is read

    def __repr__(self) -> str:
        return f"Acl({self.name}, {self.kind}, {len(self.lines)} lines)"

    def __getstate__(self) -> object:
        # written out: a class with slots and no __getstate__ of its own cannot be pickled with protocols 0 and 1
        return object.__getstate__(self)

    @property
    def applied(self) -> list[AclUse]:
        """Where the configuration applies the list to traffic, in the order of the text: an
        interface, a line of the device, every interface (global) or traffic to the device
        (control-plane). Only the forms the test knows exactly; every other line that names the
        list is in other_uses. Raises AclError for a list that acl() did not read from a
        configuration."""
        return [AclUse(*u) for u in _kept(self)[0]]

    @property
    def other_uses(self) -> list[str]:
        """Every other line of the configuration that names the list, in the order of the text, with
        the lines of its block in front: "route-map RM permit 10 / match ip address WEB". On Junos
        the statement up to the list's name. Banner text, descriptions, remarks and comments are
        not read, and a name is found only as a whole word between spaces. On Junos a name is
        compared as written, quotes kept: input "F"; does not name the filter F. A list whose name
        is a number is named only where the number follows a word that takes a list number (see
        the page). The test does not say what such a line does with the list. Raises AclError for
        a list that acl() did not read from a configuration."""
        return list(_kept(self)[1])

    def permits(self, src: IP, dst: IP, port: int = 0, protocol: str = "ip", src_port: int = 0) -> Verdict:
        """Would this list let the traffic pass? port and src_port of 0 mean "not said".

        Raises AclError when the list cannot be read with certainty, or when the answer
        depends on a protocol or a port that was not given. A line that names an object group is
        judged through the group; a group that cannot be read stops the test when its line is read.
        An IPv6 list is asked with IPv6 addresses; a flow that reaches its end is refused when it may
        be ICMP neighbour discovery. An ASA extended list is asked with IPv4 addresses, as the list
        writes them (real, untranslated); an ASA standard list is not judged. An NX-OS list (kind
        "nxos" or "nxos-ipv6") is asked with addresses of its family; on an NX-OS IPv6 list only
        tcp and udp questions are answered."""
        if protocol not in _PROTOCOLS:
            raise ValueError(f"protocol must be one of {', '.join(_PROTOCOLS)}, not '{protocol}'")
        if self.kind in ("asa-extended", "asa-standard"):  # DESIGN.md 90.53: its own path
            return self._permits_asa(src, dst, port, protocol, src_port)
        if self.kind in ("nxos", "nxos-ipv6"):  # DESIGN.md 90.54: its own path
            return self._permits_nx(src, dst, port, protocol, src_port)
        if self.kind == "ipv6":  # DESIGN.md 90.51, section 10
            if src.version != 6 or dst.version != 6:
                raise AclError(f"'{self.name}' is an IPv6 access list. Ask it with IPv6 addresses.")
            for ip in (src, dst):
                if "%" in str(ip):
                    raise ValueError(f"The access-list test takes addresses without a zone index, not '{ip!s}'.")
        elif src.version != 4 or dst.version != 4:
            raise ValueError("The access-list test reads IPv4 lists only.")
        for p in (port, src_port):
            if isinstance(p, bool) or not isinstance(p, int) or not 0 <= p <= 65535:
                raise ValueError(f"a port is a whole number from 0 to 65535, not {p!r}")
        if (port or src_port) and protocol not in ("tcp", "udp"):
            raise ValueError('A port needs protocol="tcp" or protocol="udp".')
        if self.kind == "ipv6":
            return self._permits6(_number(src), _number(dst), port, protocol, src_port)
        for number, line in enumerate(self.lines, 1):
            answer = self._line(line, _number(src), _number(dst), port, protocol, src_port)
            if answer is True:
                return Verdict(line.split()[0] == "permit", line, number)
        return Verdict(False, "implicit deny", 0)

    def _line(self, line: str, src: int, dst: int, port: int, protocol: str, src_port: int) -> bool:
        """Does this line match? Raises AclError when that cannot be said for sure."""
        w = _Words(line)
        action = w.take()
        if action not in ("permit", "deny"):
            raise AclError(f"The access-list test does not understand this line: {line}")
        if self.kind == "standard":
            spec = w.address(alone=True)
            self._rest(w)
            return _addr_match(src, [spec])

        proto = w.take()
        if proto == "object-group":
            return self._service_line(w, src, dst, port, protocol, src_port)
        proto = _BY_NUMBER.get(proto, proto)
        if proto not in _PROTOCOLS and proto not in _OTHER_PROTOCOLS and not proto.isdigit():
            raise AclError(f"The access-list test does not know the protocol '{proto}' in this line: {line}")
        # DESIGN.md 90.62: `0` or a number not written in plain digits from 1 to 255 (int() only on 1 to 3 ASCII
        # digits) is never passed over by protocol: its addresses are read first, then it refuses
        odd = proto.isdigit() and not (proto.isascii() and len(proto) <= 3 and proto[0] != "0" and int(proto) <= 255)
        if protocol != "ip" and proto not in ("ip", protocol) and not odd:
            return False  # a line for another protocol than the one asked: whatever else it says cannot matter
        src_spec = self._address(w)
        src_test = w.ports() if proto in ("tcp", "udp") else None
        dst_spec = self._address(w)
        dst_test = w.ports() if proto in ("tcp", "udp") else None
        icmp_kind = ""
        if proto == "icmp" and w.peek() and w.peek() not in _HARMLESS:
            icmp_kind = w.take()  # an ICMP type, by name or number, perhaps followed by a code
            if w.peek().isdigit():
                w.take()
        if not (_addr_match(src, src_spec) and _addr_match(dst, dst_spec)):
            return False  # whatever word ends the line, it only narrows it: these addresses never match (DESIGN.md 62)
        if w.unknown_port:
            raise AclError(f"The access-list test does not know the port '{w.unknown_port}' in this line: {line}")
        self._rest(w)
        if proto == "0":  # P5 step 6: the words of A-D18
            raise AclError(f"Line {line!r} of {self.name} names the protocol number 0. The access-list test does "
                           "not know what the device makes of it.")
        if odd:
            raise AclError(f"The access-list test does not know the protocol '{proto}' in this line: {line}")
        # the addresses match: from here the line decides, unless the protocol or a port says otherwise
        if proto != "ip" and proto != protocol:
            if protocol == "ip":
                raise AclError(f"Line {line!r} of {self.name} decides only {proto} traffic between these addresses. "
                               f'Say which protocol you mean, for example protocol="tcp", port=443.')
            return False  # a line for another protocol than the one asked
        if icmp_kind:
            raise AclError(f"Line {line!r} of {self.name} decides only ICMP of kind '{icmp_kind}'. "
                           "The test cannot say which kind of ICMP you mean.")
        for test, value, which in ((src_test, src_port, "src_port"), (dst_test, port, "port")):
            if test is None:
                continue
            if not value:
                raise AclError(f"Line {line!r} of {self.name} decides by port. Give {which}=... to the test.")
            if not _port_match(value, test):
                return False
        return True

    def _permits6(self, src: int, dst: int, port: int, protocol: str, src_port: int) -> Verdict:
        """An IPv6 list (DESIGN.md 90.51): the order check, the entries in text order, the end."""
        if not self.lines:
            raise AclError(f"The IPv6 access list '{self.name}' has no entry. The access-list test does not know "
                           "what the device does with it.")
        entries: list[str] = []
        above = 0
        for at, line in enumerate(self.lines):
            seq, proper = _sequence(line)
            number = seq or above + 10  # 6.4: a written number, else the one above plus 10
            if at and number <= above:
                raise AclError(f"The entries of the IPv6 access list '{self.name}' are not written in the order of "
                               f"their sequence numbers: {self.lines[at - 1]!r} (number {above}) stands above "
                               f"{line!r} (number {number}). The access-list test does not put entries in order "
                               "by itself.")
            above = number
            entries.append(proper)
        for number, line in enumerate(entries, 1):
            if self._line6(line, src, dst, port, protocol, src_port):
                return Verdict(line.split()[0] == "permit", line, number)
        if protocol in ("tcp", "udp"):
            return Verdict(False, "implicit deny", 0)
        end = (f"The flow reaches the end of {self.name}, where the device may permit ICMP neighbour discovery "
               "(nd-na, nd-ns) before the implicit deny. ")
        if protocol == "icmp":
            raise AclError(end + "The test cannot say which kind of ICMP you mean.")
        raise AclError(end + 'Say which protocol you mean, for example protocol="tcp", port=443.')

    def _line6(self, line: str, src: int, dst: int, port: int, protocol: str, src_port: int) -> bool:
        """Does this IPv6 entry match? The steps V1 to V16 of DESIGN.md 90.51 section 7."""
        w = _Words(line)
        w.ascii = True
        if w.take() not in ("permit", "deny"):  # V1
            raise AclError(f"The access-list test does not understand this line: {line}")
        word = w.take()  # V2
        proto = _BY_NUMBER6.get(word, word)
        if proto not in _PROTO6 and not (word.isascii() and word.isdigit() and len(word) <= 3
                                         and word == str(int(word)) and int(word) <= 255):
            raise AclError(f"The access-list test does not know the protocol '{word}' in this line: {line}")
        if protocol != "ip" and proto not in ("ipv6", protocol) and proto not in _EXT:  # V3
            return False
        src_spec = self._address6(w)  # V4 to V7
        src_test = w.ports() if proto in ("tcp", "udp") else None
        dst_spec = self._address6(w)
        dst_test = w.ports() if proto in ("tcp", "udp") else None
        icmp_kind = ""
        if proto == "icmp" and w.peek() and w.peek() not in _WORDS6:  # V8
            icmp_kind = w.take()
            if w.peek().isascii() and w.peek().isdigit():
                w.take()
        if not all((ip ^ base) >> (128 - length) == 0 for ip, (base, length) in ((src, src_spec), (dst, dst_spec))):
            return False  # V9
        if w.unknown_port:  # V10
            raise AclError(f"The access-list test does not know the port '{w.unknown_port}' in this line: {line}")
        while w.peek():  # V11: log and log-input stand alone
            if (end := w.take()) not in _HARMLESS:
                raise AclError(f"The access-list test does not understand '{end}' in this line: {line}")
        if proto in _EXT:  # V12
            raise AclError(f"Line {line!r} of {self.name} names the IPv6 extension header '{word}' as its protocol. "
                           "The test cannot say which extension headers the traffic carries.")
        if protocol == "ip" and proto != "ipv6":  # V13
            raise AclError(f"Line {line!r} of {self.name} decides only {proto} traffic between these addresses. "
                           f'Say which protocol you mean, for example protocol="tcp", port=443.')
        if icmp_kind:  # V14
            raise AclError(f"Line {line!r} of {self.name} decides only ICMP of kind '{icmp_kind}'. "
                           "The test cannot say which kind of ICMP you mean.")
        for test, value, which in ((src_test, src_port, "src_port"), (dst_test, port, "port")):  # V15
            if test is None:
                continue
            if not value:
                raise AclError(f"Line {line!r} of {self.name} decides by port. Give {which}=... to the test.")
            if not _port_match(value, test):
                return False
        return True

    def _address6(self, w: _Words) -> tuple[int, int]:
        """(address, prefix length) of `any`, `host X` or `X/len` (DESIGN.md 90.51 section 8)."""
        word = w.take()
        if word == "any":
            return 0, 0
        if word in ("object-group", "auth"):
            raise AclError(f"The access-list test does not understand '{word}' in this line: {w.line}")
        if word == "host":
            text = w.take()
            a = _ip6(text)
            if a is None:
                raise AclError(f"The access-list test cannot read the address '{text}' in this line: {w.line}")
            return a, 128
        text, slash, length = word.partition("/")
        a = _ip6(text)
        if a is None or not slash or not (length.isascii() and length.isdigit() and len(length) <= 3
                                          and length == str(int(length)) and int(length) <= 128):
            raise AclError(f"The access-list test cannot read the address '{word}' in this line: {w.line}")
        n = int(length)
        if a & ((1 << (128 - n)) - 1):
            raise AclError(f"The prefix '{word}' has bits set after its length. The access-list test does not know "
                           f"how the device reads it. Line: {w.line}")
        return a, n

    def _rest(self, w: _Words) -> None:
        """What is left at the end of a line must be something that changes nothing."""
        while w.peek():
            word = w.take()
            if word not in _HARMLESS:
                raise AclError(f"The access-list test does not understand '{word}' in this line: {w.line}")
            if w.peek() and w.peek() not in _HARMLESS and w.peek() not in _MEANINGFUL:
                w.take()  # the tag that may follow log

    def _address(self, w: _Words) -> list[tuple[int, int]]:
        """The address that stands here in an extended line: today's forms, or a network group."""
        if w.peek() != "object-group":
            return [w.address()]
        w.take()
        return [spec for _, _, specs in self._group(w.take(), "network", w.line, _net_member) for spec in specs]

    def _service_line(self, w: _Words, src: int, dst: int, port: int, protocol: str, src_port: int) -> bool:
        """A line with a service group in the place of the protocol (DESIGN.md 90.50 6.2)."""
        members = self._group(w.take(), "service", w.line, _svc_member)
        if protocol != "ip" and not any(_carries(m[0], protocol) for _, _, m in members):
            return False  # S3: no member can carry the protocol asked
        src_spec = self._address(w)
        if w.peek() in ("eq", "neq", "lt", "gt", "range"):  # the ports come from the group
            raise AclError(f"The access-list test does not understand '{w.peek()}' in this line: {w.line}")
        dst_spec = self._address(w)
        if not (_addr_match(src, src_spec) and _addr_match(dst, dst_spec)):
            return False
        self._rest(w)
        unsure = ""
        for group, member, m in members:  # any certain yes decides; else the first unsure member stops the test
            said = self._member(w.line, group, member, m, port, protocol, src_port)
            if said is True:
                return True
            unsure = unsure or (said if isinstance(said, str) else "")
        if unsure:
            raise AclError(unsure)
        return False

    def _member(self, line: str, group: str, member: str, m: _Svc, port: int, protocol: str,
                src_port: int) -> bool | str:
        """True or False when a service member certainly matches or not; else the sentence of why
        that cannot be said (90.50 6.6)."""
        proto, src_test, dst_test, kind = m
        if proto == "ip":
            return True
        if protocol == "ip":
            return (f"Line {line!r} of {self.name} decides by protocol, through the object group '{group}' (its "
                    f"member '{member}'). Say which protocol you mean, for example protocol=\"tcp\", port=443.")
        if not _carries(proto, protocol):
            return False
        if kind:
            return (f"Line {line!r} of {self.name} decides only ICMP of kind '{kind}', through the object group "
                    f"'{group}'. The test cannot say which kind of ICMP you mean.")
        tests = [(t, v, which) for t, v, which in ((src_test, src_port, "src_port"), (dst_test, port, "port")) if t]
        if any(v and not _port_match(v, t) for t, v, _ in tests):
            return False
        for _, v, which in tests:
            if not v:
                return (f"Line {line!r} of {self.name} decides by port, through the object group '{group}'. "
                        f"Give {which}=... to the test.")
        return True

    def _group(self, name: str, kind: str, line: str, read: Callable[[list[str]], _T | None],
               path: tuple[str, ...] = (), seen: dict[str, list[tuple[str, str, _T]]] | None = None,
               asa: bool = False) -> list[tuple[str, str, _T]]:
        """The members of the group a line names, checked whole in the order of DESIGN.md 90.50 6.3:
        (the group that holds it, the member as written, its meaning), a nested group expanded where
        its group-object line stands. In one walk a group already checked is not read again, and a
        member met again in the same group is dropped, the first kept.

        asa is turned on by the ASA path only (DESIGN.md 90.53 9.3): kind is then what the place
        needs ("network", "service or protocol", "port tcp" ...), the kinds of an ASA group are read
        (a group of ports has a head of four words), an object of the same name is refused, and read
        gets [kind of the group, its name, the member as written]."""
        if seen is None:  # the top of one walk
            try:
                return self._group(name, kind, line, read, path, {}, asa)
            except RecursionError:  # a second guard, for a caller whose own stack is very deep (90.57 D-D3)
                raise AclError(_TOO_DEEP.format(name, line)) from None  # no Python call here: the stack is full
        if name in seen:  # checked whole already: no loop below it, nothing new to say
            return seen[name]
        if len(path) > _MAX_NEST:  # level len(path), checked before the group is read (90.57 D-D1)
            raise AclError(_TOO_DEEP.format(path[0], line))
        heads = self._groups.get(name, [])
        parent = path[-1] if path else ""
        if not heads:
            other = next((g for g in self._groups if g.casefold() == name.casefold()), "")
            named = f", named in the group '{parent}'," if parent else " named"
            hint = f" A group '{other}' exists: names are compared letter for letter." if other else ""
            raise AclError(f"The access-list test cannot find the object group '{name}'{named} in this line: "
                           f"{line}{hint}")
        if asa and name in self._objects:  # one name space for objects and groups (DESIGN.md 90.53, A-D27)
            raise _same_name(name, line)
        if name in path:
            loop = " > ".join(path[path.index(name):] + (name,))
            raise AclError(f"The object group '{name}' holds itself ({loop}), so the access-list test cannot read "
                           f"this line: {line}")
        if len(heads) > 1:
            raise AclError(f"The object group '{name}' is written {len(heads)} times in the configuration, so the "
                           f"access-list test cannot be sure what it holds. Line: {line}")
        head, lines = heads[0]
        found = head.split()[1]
        if asa:
            found = _asa_kind(head)
            _asa_kind_check(name, head, found, kind, parent, line)
        else:
            if parent and found != kind:
                raise AclError(f"The object group '{parent}' holds the {found} group '{name}': a group holds only "
                               f"groups of its own kind. Line: {line}")
            if found not in ("network", "service"):
                raise AclError(f"The access-list test does not know object groups of kind '{found}' ('{name}') in "
                               f"this line: {line}")
            if found != kind:
                raise AclError(f"The object group '{name}' is a {found} group, where this line needs a {kind} group: "
                               f"{line}")

        def unknown(text: str) -> AclError:
            return AclError(f"The access-list test does not understand '{text}' in the object group '{name}' of this "
                            f"line: {line}")

        if len(head.split()) > (4 if found.startswith("port ") else 3):
            raise unknown(head)
        members = [x for x in lines if x.split()[:1] != ["description"]]
        if not members:
            raise AclError(f"The object group '{name}' holds no member, so the access-list test cannot say what "
                           f"this line matches: {line}")
        out: dict[tuple[str, str], tuple[str, str, _T]] = {}
        for member in members:
            words = member.split()
            if words[0] == "group-object":
                if len(words) != 2:
                    raise unknown(member)
                for m in self._group(words[1], found if asa else kind, line, read, path + (name,), seen, asa):
                    out.setdefault((m[0], m[1]), m)
                continue
            if not asa and kind == "network" and any(":" in x for x in words):
                raise AclError(f"The object group '{name}' holds the IPv6 member '{member}'. The access-list test "
                               f"reads IPv4 lists only. Line: {line}")
            if not asa and kind == "network" and len(words) == 1 and _ip4(words[0]) is not None:
                raise AclError(f"The object group '{name}' holds the address '{member}' with no mask and no word "
                               f"host. The access-list test does not know how the device reads it. Line: {line}")
            if not asa and kind == "service" and words[0] == "0":
                raise AclError(f"The object group '{name}' holds the protocol number 0. The access-list test does "
                               f"not know what the device makes of it. Line: {line}")
            meaning = read([found, name, member] if asa else words)  # the ASA readers check E9 and E10 themselves
            if meaning is None:
                raise unknown(member)
            out.setdefault((name, member), (name, member, meaning))
        seen[name] = list(out.values())
        return seen[name]

    # --- ASA lists (DESIGN.md 90.53) ---------------------------------------------------------------

    def _permits_asa(self, src: IP, dst: IP, port: int, protocol: str, src_port: int) -> Verdict:
        """An ASA list: the question R2 to R6, the entries in order, the end (7.0, 7.4)."""
        if self.kind == "asa-standard":  # R2, A-D6
            raise AclError(f"'{self.name}' is a standard access list of an ASA. On an ASA a standard list names "
                           "destination networks for features such as route maps and VPN, and is not applied to "
                           "traffic through an interface, so the access-list test does not judge it.")
        if src.version != 4 or dst.version != 4:  # R3, A-D7
            raise AclError(f"'{self.name}' is an ASA access list. The access-list test asks it with IPv4 addresses only.")
        for p in (port, src_port):  # R4, R5: today's words
            if isinstance(p, bool) or not isinstance(p, int) or not 0 <= p <= 65535:
                raise ValueError(f"a port is a whole number from 0 to 65535, not {p!r}")
        if (port or src_port) and protocol not in ("tcp", "udp"):
            raise ValueError('A port needs protocol="tcp" or protocol="udp".')
        if not self.lines:  # R6, A-D38
            raise AclError(f"The ASA access list '{self.name}' has no entry. The access-list test does not know what "
                           "the device does with it.")
        active = False
        for number, line in enumerate(self.lines, 1):
            said = self._asa_line(line, _number(src), _number(dst), port, protocol, src_port)
            active = active or said is not None
            if said:
                return Verdict(line.split()[0] == "permit", line, number)
        if not active:  # 7.4, A-D9
            raise AclError(f"Every line of access list '{self.name}' is inactive. The access-list test does not know "
                           "what the device does with a list that has no active line.")
        return Verdict(False, "implicit deny", 0)

    def _asa_line(self, line: str, src: int, dst: int, port: int, protocol: str, src_port: int) -> bool | None:
        """Does this entry match? None for an inactive entry. The steps A1 to A19 of 7.3; each part
        of the line is in, out or not sure (7.2), and a line that is not sure stops the test."""
        words = line.split()
        if words and words[-1] == "inactive" and (len(words) < 2 or words[-2] not in _NAME_TAKING):
            return None  # A1
        w = _Words(line)
        if w.take() not in ("permit", "deny"):  # A2
            raise AclError(f"The access-list test does not understand this line: {line}")
        word = w.take()  # A3
        svc: list[tuple[str, str, _Svc]] | None = None  # a service object or group: (holder, member, meaning)
        obj = False
        proto = ""
        if word == "object":
            name = w.take()
            body, m = self._asa_svc_object(name, line, "")
            svc, obj = [(name, body, m)], True
        elif word == "object-group":
            svc = self._group(w.take(), "service or protocol", line, self._asa_svc(line), asa=True)
        else:
            proto = _ASA_BY_NUMBER.get(word, word)
            if proto == "0":  # A-D18
                raise AclError(f"Line {line!r} of {self.name} names the protocol number 0. The access-list test does "
                               "not know what the device makes of it.")
            if proto not in _ASA_PROTOCOLS and not _asa_proto_number(proto):
                raise AclError(f"The access-list test does not know the protocol '{word}' in this line: {line}")
        if svc is None:  # A4
            if proto == "icmp6" or protocol != "ip" and proto not in ("ip", protocol):
                return False
        elif all(m[0] == "icmp6" for _, _, m in svc) or protocol != "ip" and not any(
                _carries(m[0], protocol) for _, _, m in svc):
            return False
        if w.peek() in ("user", "user-group", "object-group-user"):  # A5
            raise AclError(f"The access-list test does not understand '{w.peek()}' in this line: {line}")
        source = self._asa_side(w, line)  # A6
        ported = proto in ("tcp", "udp", "sctp")
        src_test: tuple[_Test, str] | None = None
        if ported and w.peek() == "object-group" and w.at + 1 < len(w.words):  # A7: a group of ports, or the destination
            name = w.words[w.at + 1]
            heads = self._groups.get(name, [])
            if heads and name not in self._objects and _asa_kind(heads[0][0]).startswith("port "):
                raise AclError(f"The object group '{name}' is a group of ports in the place of the source port. The "
                               "maker's pages disagree on that place, so the access-list test does not know what the "
                               f"device makes of it: {line}")
        elif ported:
            src_test = _asa_ports(w, proto, line)
        elif svc is not None and w.peek() in _OPS:
            raise AclError(f"The access-list test does not understand '{w.peek()}' in this line: {line}")
        dest = self._asa_side(w, line)  # A8
        dst_test: tuple[_Test, str] | None = None
        group: list[tuple[str, str, _Svc]] | None = None
        if ported and w.peek() == "object-group":  # A9
            w.take()
            group = self._group(w.take(), "port " + proto, line, self._asa_svc(line), asa=True)
        elif ported:
            dst_test = _asa_ports(w, proto, line)
        elif svc is not None and w.peek() in _OPS + ("object-group",):
            raise AclError(f"The access-list test does not understand '{w.peek()}' in this line: {line}")
        kind = ""
        if proto == "icmp" and w.peek() and w.peek() not in ("log", "time-range", "inactive"):  # A10, A-D19
            kind = w.take()
            if kind == "object-group":
                kind += " " + w.take()
            elif w.peek().isascii() and w.peek().isdigit():
                w.take()
        s_val, d_val = _asa_value(src, source), _asa_value(dst, dest)
        if s_val is False or d_val is False:  # A11
            return False
        timed = _asa_end(w)  # A12

        # A13 to A18: the parts. Any part out passes the line over; else the first part not sure stops the test.
        unsure: list[str] = [t[1] for t in (src_test, dst_test) if t and t[1]]  # A13
        out = False
        if svc is None and protocol == "ip" and proto != "ip":  # A14
            unsure.append(f"Line {line!r} of {self.name} decides only {proto} traffic between these addresses. "
                          'Say which protocol you mean, for example protocol="tcp", port=443.')
        if kind and protocol == "icmp":  # A15
            unsure.append(f"Line {line!r} of {self.name} decides only ICMP of kind '{kind}'. "
                          "The test cannot say which kind of ICMP you mean.")
        for test, value, which in ((src_test, src_port, "src_port"), (dst_test, port, "port")):  # A16
            if test is None or test[1] or proto == "sctp":  # a name kept (A13), or no SCTP port in the question
                continue
            if not value:
                unsure.append(f"Line {line!r} of {self.name} decides by port. Give {which}=... to the test.")
            elif not _port_match(value, test[0]):
                out = True
        if group is not None:
            if not port:
                unsure.append(f"Line {line!r} of {self.name} decides by port. Give port=... to the test.")
            elif not any(m[2] is not None and _port_match(port, m[2]) for _, _, m in group):
                out = True
        if svc is not None:
            said = self._asa_judge(line, svc, obj, port, protocol, src_port)
            if said is False:
                out = True
            elif said is not True:
                unsure.append(said)
        for ip, val in ((src, s_val), (dst, d_val)):  # A17
            if isinstance(val, tuple):
                unsure.append(f"Line {line!r} of {self.name} may match {ipaddress.IPv4Address(ip)} through the object "
                              f"'{val[0]}' ('{val[1]}'): the device learns the addresses of that name from a name server "
                              f"while it runs, so the test cannot say whether {ipaddress.IPv4Address(ip)} is one of them.")
        if timed:  # A18
            unsure.append(f"The access-list test does not understand 'time-range' in this line: {line}")
        if out:  # A19
            return False
        if unsure:
            raise AclError(unsure[0])
        return True

    def _asa_judge(self, line: str, members: list[tuple[str, str, _Svc]], obj: bool, port: int, protocol: str,
                   src_port: int) -> bool | str:
        """The service members of a line (9.2, piece 1 6.6): any yes is in, every no is out, else the
        sentence of the first member not sure."""
        unsure = ""
        for holder, member, (proto, s_test, d_test, kind) in members:
            if proto == "icmp6":
                continue  # nothing of an IPv4 question
            if proto == "ip":
                return True
            at = f"the object '{holder}'" if obj else f"the object group '{holder}'"
            if protocol == "ip":
                said = f" ('{member}')" if obj else f" (its member '{member}')"
                unsure = unsure or (f"Line {line!r} of {self.name} decides by protocol, through {at}{said}. "
                                    'Say which protocol you mean, for example protocol="tcp", port=443.')
                continue
            if not _carries(proto, protocol):
                continue
            if kind:
                unsure = unsure or (f"Line {line!r} of {self.name} decides only ICMP of kind '{kind}', through {at}. "
                                    "The test cannot say which kind of ICMP you mean.")
                continue
            tests = [(t, v, which) for t, v, which in ((s_test, src_port, "src_port"), (d_test, port, "port")) if t]
            if any(v and not _port_match(v, t) for t, v, _ in tests):
                continue
            missing = next((which for _, v, which in tests if not v), "")
            if not missing:
                return True
            unsure = unsure or f"Line {line!r} of {self.name} decides by port, through {at}. Give {missing}=... to the test."
        return unsure or False

    def _asa_side(self, w: _Words, line: str) -> list[_Net]:
        """The source or the destination of a line (8.1), as the meanings of its members."""
        if w.peek() in ("security-group", "object-group-security"):  # A6, A8: on every line (A-D32)
            raise AclError(f"The access-list test does not understand '{w.peek()}' in this line: {line}")
        word = w.take()
        if word in ("any", "any4"):
            return [("in", 0, 0xFFFFFFFF, "", "")]
        if word == "any6":
            return [_OUT]
        if word in ("interface", "object-group-network-service"):  # A-D16
            raise AclError(f"The access-list test does not understand '{word}' in this line: {line}")
        if word == "object":
            return [self._asa_net_object(w.take(), line, "")]
        if word == "object-group":
            return [m for _, _, m in self._group(w.take(), "network", line, self._asa_net(line), asa=True)]
        if word == "host":
            text = w.take()
            got = _asa_host(text)
            if got is None:
                raise AclError(f"The access-list test cannot read the address '{text}' in this line: {line}")
            return [got]
        if "/" in word:
            if _asa_prefix6(word):
                return [_OUT]
            raise AclError(f"The access-list test cannot read the address '{word}' in this line: {line}")
        if _ip4(word) is None:
            raise AclError(f"The access-list test cannot read the address '{word}' in this line: {line}")
        if not _asa_mask(w.peek()):
            raise AclError(f"The access-list test cannot read this line, the address '{word}' has no mask: {line}")
        mask = w.take()
        got = _asa_net_words([word, mask])
        if got is None:  # A-D3
            raise AclError(f"The access-list test does not know how the device reads the address '{word} {mask}' in "
                           f"this line: {line}")
        return [got]

    def _asa_object(self, name: str, need: str, line: str, parent: str) -> str:
        """Check the object a line or a member names (9.1); its body line, or "" when it has none."""
        blocks = self._objects.get(name, [])
        if not blocks:
            other = next((o for o in self._objects if o.casefold() == name.casefold()), "")
            named = f", named in the group '{parent}', in" if parent else " named in"
            hint = f" An object '{other}' exists: names are compared letter for letter." if other else ""
            raise AclError(f"The access-list test cannot find the object '{name}'{named} this line: {line}{hint}")
        if name in self._groups:
            raise _same_name(name, line)
        kinds = [head.split()[1] for head, _ in blocks]
        bodies = [(at, x) for at, (_, lines) in enumerate(blocks) for x in lines
                  if x.split()[0] not in ("description", "nat")]
        holders = len({at for at, _ in bodies})
        if len(set(kinds)) > 1 or holders > 1:
            n = len(blocks) if len(set(kinds)) > 1 else holders
            raise AclError(f"The object '{name}' is written {n} times in the configuration, so the access-list test "
                           f"cannot be sure what it holds. Line: {line}")
        if len(bodies) > 1:
            raise _not_in_object(bodies[1][1], name, line)
        if kinds[0] != need:
            raise AclError(f"The object '{name}' is a {kinds[0]} object, where this line needs a {need} object: {line}")
        if len(blocks[0][0].split()) > 3:
            raise _not_in_object(blocks[0][0], name, line)
        if not bodies:  # A-D20
            what = "address" if need == "network" else "service"
            raise AclError(f"The object '{name}' holds no {what}, so the access-list test cannot say what this line "
                           f"matches: {line}")
        return bodies[0][1]

    def _asa_net_object(self, name: str, line: str, parent: str) -> _Net:
        """The meaning of a network object (8.2)."""
        body = self._asa_object(name, "network", line, parent)
        words = body.split()
        got: _Net | None = None
        if words[0] == "fqdn":
            if len(words) == 3 and words[1] in ("v4", "v6") or len(words) == 2 and words[1] not in ("v4", "v6"):
                got = _OUT if words[1] == "v6" else ("fqdn", 0, 0, name, body)
        elif words[0] == "range" and len(words) == 3:
            lo, hi = _ip4(words[1]), _ip4(words[2])
            lo6, hi6 = _ip6(words[1]), _ip6(words[2])
            if lo is not None and hi is not None and lo <= hi:
                got = ("in", lo, hi, "", "")
            elif lo6 is not None and hi6 is not None and lo6 <= hi6:
                got = _OUT
        elif words[0] == "host" and len(words) == 2:
            got = _asa_host(words[1])
        elif words[0] == "subnet":
            got = _asa_net_words(words[1:]) if len(words) == 3 or len(words) == 2 and "/" in words[1] else None
        if got is None:
            raise _not_in_object(body, name, line)
        return got

    def _asa_svc_object(self, name: str, line: str, parent: str) -> tuple[str, _Svc]:
        """The body and the meaning of a service object (9.2)."""
        body = self._asa_object(name, "service", line, parent)
        words = body.split()
        got = _asa_service(words[1:], False) if words[0] == "service" and len(words) > 1 else None
        if isinstance(got, str):
            proto = _ASA_BY_NUMBER.get(words[1], words[1])
            raise AclError(f"The port name '{got}' in the object '{name}' is not listed for {proto} in the ASA's table "
                           f"of port names, so the access-list test does not know what the device makes of it: {line}")
        if got is None:
            raise _not_in_object(body, name, line)
        return body, got

    def _asa_net(self, line: str) -> Callable[[list[str]], _Net | None]:
        """The reader of a member of a network group (8.2), for the walk of _group."""
        def read(given: list[str]) -> _Net | None:
            _, group, member = given
            words = member.split()
            if words[0] != "network-object" or len(words) < 2:
                return None
            if len(words) == 2 and _ip4(words[1]) is not None:  # E9
                raise AclError(f"The object group '{group}' holds the address '{member}' with no mask and no word "
                               f"host. The access-list test does not know how the device reads it. Line: {line}")
            if words[1] == "object" and len(words) == 3:
                return self._asa_net_object(words[2], line, group)
            if words[1] == "host" and len(words) == 3:
                return _asa_host(words[2])
            return _asa_net_words(words[1:])
        return read

    def _asa_svc(self, line: str) -> Callable[[list[str]], _Svc | None]:
        """The reader of a member of a service, protocol or port group (9.2, 9.4, 9.5)."""
        def read(given: list[str]) -> _Svc | None:
            found, group, member = given
            words = member.split()
            want = {"service": "service-object", "protocol": "protocol-object"}.get(found, "port-object")
            if words[0] != want or len(words) < 2:
                return None
            if words[1] == "0" and found in ("service", "protocol"):  # E10, A-D18
                raise AclError(f"The object group '{group}' holds the protocol number 0. The access-list test does "
                               f"not know what the device makes of it. Line: {line}")
            got: _Svc | str | None = None
            proto = found[5:] if found.startswith("port ") else _ASA_BY_NUMBER.get(words[1], words[1])
            if found == "protocol":
                ok = len(words) == 2 and (proto in _ASA_PROTOCOLS or _asa_proto_number(proto))
                got = (proto, None, None, "") if ok else None
            elif found.startswith("port "):  # port-object eq P, port-object range P1 P2
                test = _asa_test(words[1:], proto) if words[1] in ("eq", "range") else None
                got = test if isinstance(test, str) else ("port", None, test[0], "") if test and not test[1] else None
            elif words[1] == "object" and len(words) == 3:
                return self._asa_svc_object(words[2], line, group)[1]
            else:
                got = _asa_service(words[1:], True)
            if isinstance(got, str):
                raise AclError(f"The port name '{got}' in the object group '{group}' is not listed for {proto} in the "
                               "ASA's table of port names, so the access-list test does not know what the device makes "
                               f"of it: {line}")
            return got
        return read

    # --- NX-OS lists (DESIGN.md 90.54) -------------------------------------------------------------

    def _permits_nx(self, src: IP, dst: IP, port: int, protocol: str, src_port: int) -> Verdict:
        """An NX-OS list: the question Q2 to Q5, the walk S1 to S7, the entries in order, the end (9.6)."""
        v6 = self.kind == "nxos-ipv6"
        if not v6 and (src.version != 4 or dst.version != 4):  # Q2
            raise AclError(f"'{self.name}' is an IPv4 access list. Ask it with IPv4 addresses.")
        if v6 and (src.version != 6 or dst.version != 6):
            raise AclError(f"'{self.name}' is an IPv6 access list. Ask it with IPv6 addresses.")
        for ip in (src, dst) if v6 else ():  # Q3
            if "%" in str(ip):
                raise ValueError(f"The access-list test takes addresses without a zone index, not '{ip!s}'.")
        for p in (port, src_port):  # Q4, Q5: today's words
            if isinstance(p, bool) or not isinstance(p, int) or not 0 <= p <= 65535:
                raise ValueError(f"a port is a whole number from 0 to 65535, not {p!r}")
        if (port or src_port) and protocol not in ("tcp", "udp"):
            raise ValueError('A port needs protocol="tcp" or protocol="udp".')
        entries: list[tuple[int, str]] = []  # (place in lines, line)
        above, above_line = 0, ""
        remark = False  # a remark stands since the last entry with a written number (or the top)
        guessed: str | None = None  # the first entry whose number is a guess (an empty line too), while no
        # written number is met below it
        for place, line in enumerate(self.lines, 1):  # S1 to S6: one walk, the first fault raises
            words = line.split()
            if words in (["statistics", "per-entry"], ["fragments", "permit-all"], ["fragments", "deny-all"]):
                continue  # S1, S3
            written = bool(words) and words[0].isascii() and words[0].isdigit()
            number = _nx_number(words[0], 4294967295) if written else None
            if written and (number is None or number == 0):
                raise AclError(f"The sequence number '{words[0]}' is not one the device takes (1 to 4294967295) in "
                               f"this line: {line}")
            if guessed is not None and written:  # N-D26
                raise AclError(f"Line {guessed!r} of {self.name} has no sequence number and stands below a remark. "
                               "The access-list test cannot say which number the device gives this entry, so it "
                               "cannot be sure of the order of the entries.")
            if words[int(written):int(written) + 1] == ["remark"]:  # S2
                remark = True
                continue
            if v6 and words in (["extension-header", "permit-all"], ["extension-header", "deny-all"]):  # S4
                raise AclError(f"The IPv6 access list '{self.name}' holds '{line}', which the device applies to any "
                               "packet with an extension header before its entries. The test cannot say which "
                               "extension headers the traffic carries.")
            if number is None:  # S5
                number = above + 10
                if guessed is None and remark:
                    guessed = line
            else:
                remark = False
            if number <= above:  # S6
                raise AclError(f"The entries of the access list '{self.name}' are not written in the order of their "
                               f"sequence numbers: {above_line!r} (number {above}) stands above {line!r} (number "
                               f"{number}). The access-list test does not put entries in order by itself.")
            above, above_line = number, line
            entries.append((place, line))
        if not entries:  # S7
            raise AclError(f"The access list '{self.name}' has no entry. The access-list test does not know what the "
                           "device does with it.")
        a, b = _number(src), _number(dst)
        for place, line in entries:
            if self._nx_line(line, a, b, port, protocol, src_port, v6):
                return Verdict("permit" in line.split()[:2], line, place)
        if not v6 or protocol in ("tcp", "udp"):
            return Verdict(False, "implicit deny", 0)
        raise AclError(f"The flow reaches the end of {self.name}, where the device may permit ICMP neighbour discovery "
                       "(nd-na, nd-ns, router-advertisement, router-solicitation) before the implicit deny, by family, "
                       f"release and model. {_nx_tail(protocol)}")

    def _nx_line(self, line: str, src: int, dst: int, port: int, protocol: str, src_port: int, v6: bool) -> bool:
        """Does this entry match? Every word is read (E1 to E12), then the entry is judged (J1 to J8)."""
        w = _Words(line)
        if w.peek().isascii() and w.peek().isdigit():
            w.take()  # E1: the sequence number, checked by the walk
        action = w.take() if w.peek() else ""
        if action not in ("permit", "deny"):
            raise AclError(f"The access-list test does not understand this line: {line}")
        word = w.take()  # E2
        numbered = _nx_number(word, 255) is not None and word != "0"
        if not numbered and word not in (_NX_PROTO6 if v6 else _NX_PROTO4):
            raise AclError(f"The access-list test does not know the protocol '{word}' in this line: {line}")
        proto = {"6": "tcp", "17": "udp", "58" if v6 else "1": "icmp"}.get(word, word) if numbered else word
        ext = v6 and (word == "ahp" or numbered and word in _EXT)  # E12
        ported = word in (("tcp", "udp", "sctp") if v6 else ("tcp", "udp"))
        tests: list[list[_Test] | None] = []
        specs: list[list[tuple[int, int]]] = []
        for _ in ("source", "destination"):  # E3 to E6
            specs.append(self._nx_address(w, v6))
            test: list[_Test] | None = None
            if w.peek() in _OPS + ("portgroup",):
                if numbered:
                    raise AclError(f"The access-list test does not understand '{w.peek()}' in this line: {line}")
                if ported:
                    test = self._nx_ports(w, word)
            tests.append(test)
        kind = ""
        if word == "icmp":  # E7: a name of the family, or a type and perhaps a code
            if w.peek() in (_NX_ICMP6 if v6 else _NX_ICMP4):
                kind = w.take()
            else:
                for _ in range(2):
                    if not (w.peek().isascii() and w.peek().isdigit()):
                        break
                    if _nx_number(w.peek(), 255) is None:
                        raise AclError(f"The access-list test does not understand '{w.peek()}' in this line: {line}")
                    kind = kind or w.peek()
                    w.take()
        if word == "igmp" and (w.peek() in _NX_IGMP or w.peek().isascii() and w.peek().isdigit()):  # E8
            if w.peek() not in _NX_IGMP and _nx_number(w.peek(), 15) is None:
                raise AclError(f"The access-list test does not understand '{w.peek()}' in this line: {line}")
            w.take()
        unsure = ""
        while w.peek():  # E9, E10: the table of 9.4
            opt = w.take()
            row = _NX_OPTIONS.get(opt)
            rule = "" if row is None else row[2] if v6 else row[1]
            ok = {"every": True, "noport": not any(tests), "tcp": word == "tcp", "ip": word == "ip",
                  "ipv6": word == "ipv6"}.get(rule, False)
            if row is None or not ok:
                raise AclError(f"The access-list test does not understand '{opt}' in this line: {line}")
            for _ in range(row[0] + (opt == "packet-length" and w.peek() == "range")):
                w.take()
            if opt == "http-method":
                for then in ("tcp-option-length", "redirect"):
                    if w.peek() == then:
                        w.take()
                        w.take()
            if opt != "log":
                unsure = unsure or opt
        same = _nx_match6 if v6 else _addr_match  # J1
        if not (same(src, specs[0]) and same(dst, specs[1])):
            return False
        if ext:  # J2
            raise AclError(f"Line {line!r} of {self.name} names the IPv6 extension header '{word}' as its protocol. "
                           "The test cannot say which extension headers the traffic carries.")
        if proto not in ("ip", "ipv6") and proto != protocol:  # J3
            if protocol == "ip":
                raise AclError(f"Line {line!r} of {self.name} decides only {word} traffic between these addresses. "
                               'Say which protocol you mean, for example protocol="tcp", port=443.')
            return False
        if kind:  # J4
            raise AclError(f"Line {line!r} of {self.name} decides only ICMP of kind '{kind}'. "
                           "The test cannot say which kind of ICMP you mean.")
        for test, value, which in ((tests[0], src_port, "src_port"), (tests[1], port, "port")):  # J5
            if test is None:
                continue
            if not value:
                raise AclError(f"Line {line!r} of {self.name} decides by port. Give {which}=... to the test.")
            if not any(_port_match(value, t) for t in test):
                return False
        if unsure:  # J6
            raise AclError(f"Line {line!r} of {self.name} also tests '{unsure}', which the access-list test does not "
                           "judge. The flow matches the rest of the line, so the test cannot say whether the line "
                           "decides it.")
        if v6 and protocol in ("icmp", "ip"):  # J7
            raise AclError(f"Line {line!r} of {self.name} may not decide ICMPv6 neighbour solicitations and "
                           "advertisements (nd-ns, nd-na): on some Nexus models they match only entries that name "
                           f"them. {_nx_tail(protocol)}")
        return True  # J8

    def _nx_address(self, w: _Words, v6: bool) -> list[tuple[int, int]]:
        """(base, wildcard) pairs of `any`, `host A`, `A/L`, `A W` or `addrgroup G` (sections 10, 11)."""
        bits = 128 if v6 else 32
        word = w.take()
        if word == "any":
            return [(0, (1 << bits) - 1)]
        if word == "addrgroup":  # section 11, G5
            name = w.take()
            specs: list[tuple[int, int]] = []
            for member, words in self._nx_group(name, "ipv6 address" if v6 else "ip address", w.line):
                spec = _nx_spec(words, v6)
                if spec == "bits":
                    raise AclError(f"The member '{member}' of the object group '{name}' has bits set after its length. "
                                   f"The access-list test does not know how the device reads it. Line: {w.line}")
                if spec == "wild":
                    raise AclError(f"The member '{member}' of the object group '{name}' has bits set under the ones of "
                                   f"its wildcard. The access-list test does not know how the device reads it. "
                                   f"Line: {w.line}")
                if not isinstance(spec, tuple):
                    raise _nx_member(member, name, w.line)
                specs.append(spec)
            return specs
        if word == "host":
            word = w.take()
            spec = _nx_spec(["host", word], v6)
        elif "/" in word:
            spec = _nx_spec([word], v6)
        else:  # A W: M-ADDR on A when W is not an address
            nxt = w.peek()
            spec = _nx_spec([word, nxt], v6) if _nx_ip(nxt, v6) is not None else None
            if spec is not None:
                word = f"{word} {w.take()}"
        if spec == "bits":
            raise AclError(f"The prefix '{word}' has bits set after its length. The access-list test does not know how "
                           f"the device reads it. Line: {w.line}")
        if spec == "wild":
            raise AclError(f"The address '{word}' has bits set under the ones of its wildcard. The access-list test "
                           f"does not know how the device reads it. Line: {w.line}")
        if not isinstance(spec, tuple):
            raise AclError(f"The access-list test cannot read the address '{word}' in this line: {w.line}")
        return [spec]

    def _nx_ports(self, w: _Words, proto: str) -> list[_Test]:
        """The port test that stands here (section 12): one test, or the members of a port group."""
        op = w.take()
        if op == "portgroup":  # G6
            name = w.take()
            found: list[_Test] = []
            for member, words in self._nx_group(name, "ip port", w.line):
                n = len(words)
                ports = [p for p in (_nx_number(x, 65535) for x in words[1:]) if p is not None]
                if len(ports) != n - 1 or not (n == 2 and words[0] in ("eq", "neq", "gt", "lt")
                                               or n == 3 and words[0] == "range" and ports[0] <= ports[1]):
                    raise _nx_member(member, name, w.line)
                found.append((words[0], ports))
            return found
        words = [w.take() for _ in range(2 if op == "range" else 1)]
        got = [_nx_port(x, proto, w.line) for x in words]
        if op == "range" and got[0] > got[1]:  # as 90.51 H34
            raise AclError(f"The access-list test does not know the port 'range {words[0]} {words[1]}' in this line: "
                           f"{w.line}")
        return [(op, got)]

    def _nx_group(self, name: str, need: str, line: str) -> list[tuple[str, list[str]]]:
        """The steps G1 to G4 of a group an entry names: its members as written, each with its words
        after a valid sequence number. No NX-OS page prints a nested group, so nothing is followed."""
        heads = self._groups.get(name, [])
        if not heads:  # G1
            raise AclError(f"The object group '{name}' named in this line is not in the configuration: {line}")
        kinds = [" ".join(head.split()[1:3]) for head, _ in heads]
        if len(heads) > 1:  # G2
            raise AclError(f"The name '{name}' is held by more than one object group ({', '.join(kinds)}). The "
                           f"access-list test does not know which one the device uses in this line: {line}")
        if kinds[0] != need:  # G3
            raise AclError(f"The object group '{name}' is a group of kind '{kinds[0]}', but this line needs a group of "
                           f"kind '{need}': {line}")
        if not heads[0][1]:  # G4
            raise AclError(f"The object group '{name}' has no member. The access-list test does not know what the "
                           f"device does with it. Line: {line}")
        out: list[tuple[str, list[str]]] = []
        for member in heads[0][1]:
            words = member.split()
            if words[:1] and words[0].isascii() and words[0].isdigit():
                if not _nx_number(words[0], 4294967295):
                    raise _nx_member(member, name, line)
                words = words[1:]
            out.append((member, words))
        return out


# protocols a list may name that are simply "not tcp, udp or icmp"
_OTHER_PROTOCOLS = ("ahp", "eigrp", "esp", "gre", "igmp", "ipinip", "nos", "ospf", "pcp", "pim", "sctp")


def _entries(lines: list[str]) -> list[str]:
    """The entries of a list, in the order the device uses, without their sequence numbers.
    Remarks are left out. Any other line is kept: one that is not understood (evaluate, dynamic ...)
    must stop the test when it is reached, not vanish."""
    found: list[tuple[int, str]] = []
    for line in lines:
        words = line.split()
        number = -1
        if words and words[0].isdigit():
            number, words = int(words[0]), words[1:]
        if words and words[0] != "remark":
            found.append((number, " ".join(words)))
    if found and all(n >= 0 for n, text in found):
        found.sort(key=lambda pair: pair[0])  # the device orders by sequence number, whatever the text order
    return [text for n, text in found]


# --- IPv6 lists (DESIGN.md 90.51) ------------------------------------------------------------------

_PROTO6 = ("ipv6", "tcp", "udp", "icmp", "sctp", "ahp", "esp", "pcp", "hbh")  # and a number 0 to 255
_BY_NUMBER6 = {"6": "tcp", "17": "udp", "58": "icmp"}
# extension headers as a protocol: never passed over (H11)
_EXT = ("hbh", "ahp", "0", "43", "44", "51", "60", "135", "139", "140", "253", "254")
# words that are never an ICMP kind (V8)
_WORDS6 = ("auth", "dest-option", "dest-option-type", "dscp", "established", "flow-label", "fragments", "hbh", "log",
           "log-input", "mobility", "mobility-type", "reflect", "routing", "routing-type", "sequence", "time-range",
           "undetermined-transport", "ack", "fin", "psh", "rst", "syn", "urg", "match-all", "match-any", "eq", "neq",
           "lt", "gt", "range")
_HEX6 = frozenset("0123456789abcdefABCDEF:.")


def _ip6(text: str) -> int | None:
    """The IPv6 address written here, as a number; None for any other form (8.1)."""
    if ":" not in text or not set(text) <= _HEX6:
        return None
    try:
        return int(ipaddress.IPv6Address(text))
    except ValueError:
        return None


def _sequence(line: str) -> tuple[int, str]:
    """(N, the entry proper) of an entry that opens with `sequence N`; else (0, the line) (6.2, 6.3)."""
    words = line.split(None, 2)
    if len(words) == 3 and words[0] == "sequence" and words[1].isascii() and words[1].isdigit() \
            and words[1][0] != "0" and len(words[1]) <= 10 and int(words[1]) <= 4294967295:
        return int(words[1]), words[2]
    return 0, line


def _entries6(lines: list[str]) -> list[str]:
    """The entries of an IPv6 list in text order, words joined by one space, remarks left out (6.1)."""
    found = [" ".join(x.split()) for x in lines]
    return [x for x in found if x and _sequence(x)[1].split()[0] != "remark"]


# --- ASA lists (DESIGN.md 90.53) -------------------------------------------------------------------

_ASA_KINDS = ("extended", "standard", "remark", "webtype", "ethertype")
# Table 6 of the maker's page on protocols (P33), and sctp, a keyword of the entry (P10)
_ASA_PROTOCOLS = ("ah", "eigrp", "esp", "gre", "icmp", "icmp6", "igmp", "igrp", "ip", "ipinip", "ipsec", "nos", "ospf",
                  "pcp", "pim", "pptp", "snp", "tcp", "udp", "sctp")
_ASA_BY_NUMBER = {"1": "icmp", "6": "tcp", "17": "udp", "58": "icmp6"}
# Table 7: the port names, the protocols each is listed for (t, u or both), and the port (9.6)
_ASA_PORTS: dict[str, tuple[str, int]] = {
    "aol": ("t", 5190), "bgp": ("t", 179), "biff": ("u", 512), "bootpc": ("u", 68), "bootps": ("u", 67),
    "chargen": ("t", 19), "cifs": ("tu", 3020), "citrix-ica": ("t", 1494), "cmd": ("t", 514), "ctiqbe": ("t", 2748),
    "daytime": ("t", 13), "discard": ("tu", 9), "dnsix": ("u", 195), "domain": ("tu", 53), "echo": ("tu", 7),
    "exec": ("t", 512), "finger": ("t", 79), "ftp": ("t", 21), "ftp-data": ("t", 20), "gopher": ("t", 70),
    "h323": ("t", 1720), "hostname": ("t", 101), "http": ("tu", 80), "https": ("t", 443), "ident": ("t", 113),
    "imap4": ("t", 143), "irc": ("t", 194), "isakmp": ("u", 500), "klogin": ("t", 543), "kshell": ("t", 544),
    "ldap": ("t", 389), "ldaps": ("t", 636), "login": ("t", 513), "lotusnotes": ("t", 1352), "lpd": ("t", 515),
    "mobile-ip": ("u", 434), "nameserver": ("u", 42), "netbios-dgm": ("u", 138), "netbios-ns": ("u", 137),
    "netbios-ssn": ("t", 139), "nfs": ("tu", 2049), "nntp": ("t", 119), "ntp": ("u", 123),
    "pcanywhere-data": ("t", 5631), "pcanywhere-status": ("u", 5632), "pim-auto-rp": ("tu", 496), "pop2": ("t", 109),
    "pop3": ("t", 110), "pptp": ("t", 1723), "radius": ("u", 1645), "radius-acct": ("u", 1646), "rip": ("u", 520),
    "rsh": ("t", 514), "rtsp": ("t", 554), "secureid-udp": ("u", 5510), "sip": ("tu", 5060), "smtp": ("t", 25),
    "snmp": ("u", 161), "snmptrap": ("u", 162), "sqlnet": ("t", 1521), "ssh": ("t", 22), "sunrpc": ("tu", 111),
    "syslog": ("u", 514), "tacacs": ("tu", 49), "talk": ("tu", 517), "telnet": ("t", 23), "tftp": ("u", 69),
    "time": ("u", 37), "uucp": ("t", 540), "vxlan": ("u", 4789), "who": ("u", 513), "whois": ("t", 43),
    "www": ("tu", 80), "xdmcp": ("u", 177),
}
_ASA_LEVELS = ("0", "1", "2", "3", "4", "5", "6", "7", "emergencies", "alerts", "critical", "errors", "warnings",
               "notifications", "informational", "debugging")  # A-D30, letter for letter
# words whose next word is a name (7.1); host too, since a host may be written by name (A-D40)
_NAME_TAKING = ("object", "object-group", "object-group-user", "object-group-security", "object-group-network-service",
                "user", "user-group", "interface", "time-range", "name", "tag", "host")
_OPS = ("eq", "neq", "lt", "gt", "range")
_OUT: _Net = ("out", 0, 0, "", "")


def _listed(name: str, proto: str) -> bool:
    """Is this name of Table 7 listed for this protocol? tcp-udp needs both columns; sctp has none."""
    cols = _ASA_PORTS[name][0]
    return {"tcp": "t" in cols, "udp": "u" in cols, "tcp-udp": cols == "tu"}.get(proto, False)


def _asa_number(word: str) -> int | None:
    """A port written as a number: 0 to 65535, ASCII digits, no leading zero."""
    if word.isascii() and word.isdigit() and len(word) <= 5 and (word == "0" or word[0] != "0") and int(word) <= 65535:
        return int(word)
    return None


def _asa_proto_number(word: str) -> bool:
    """A protocol written as a plain number 2 to 255 (1, 6, 17 and 58 are read as their names first)."""
    return word.isascii() and word.isdigit() and len(word) <= 3 and word[0] != "0" and 2 <= int(word) <= 255


def _asa_ports(w: _Words, proto: str, line: str) -> tuple[_Test, str] | None:
    """The port test of a line that stands here (A7, A9), with the sentence of a port name kept for
    A13 ("" when none): a name not in Table 7, or not listed for the protocol of the line."""
    op = w.peek()
    if op not in _OPS:
        return None
    w.take()
    words = [w.take(), w.take()] if op == "range" else [w.take()]
    found: list[int | None] = []
    kept = ""
    for word in words:
        n = _asa_number(word)
        if n is None and word in _ASA_PORTS:
            n = _ASA_PORTS[word][1]
            if not _listed(word, proto):
                kept = kept or (f"The port name '{word}' is not listed for {proto} in the ASA's table of port names, "
                                f"so the access-list test does not know what the device makes of it: {line}")
        elif n is None:
            kept = kept or f"The access-list test does not know the port '{word}' in this line: {line}"
        found.append(n)
    if op == "range" and found[0] is not None and found[1] is not None and found[0] > found[1]:
        raise AclError(f"The access-list test does not know the port 'range {words[0]} {words[1]}' in this line: {line}")
    return (op, [n or 0 for n in found]), kept


def _asa_end(w: _Words) -> bool:
    """The end words of a line (A12): log and its options, then time-range NAME. True when a time
    range is named."""
    if w.peek() == "log":
        w.take()
        if w.peek() in ("disable", "default"):
            w.take()
        else:
            if w.peek() in _ASA_LEVELS:
                w.take()
            if w.peek() == "interval":
                w.take()
                secs = w.take()
                if not (secs.isascii() and secs.isdigit() and secs[0] != "0" and len(secs) <= 3 and int(secs) <= 600):
                    raise AclError(f"The access-list test does not understand '{secs}' in this line: {w.line}")
    timed = w.peek() == "time-range"
    if timed:
        w.take()
        w.take()
    if w.peek():
        raise AclError(f"The access-list test does not understand '{w.peek()}' in this line: {w.line}")
    return timed


def _asa_value(ip: int, side: list[_Net]) -> bool | tuple[str, str]:
    """In (True), out (False), or not sure: (the first object not sure, its body) (7.2, 8.3)."""
    first: tuple[str, str] | None = None
    for tag, low, high, name, body in side:
        if tag == "in" and low <= ip <= high:
            return True
        if tag == "fqdn" and first is None:
            first = (name, body)
    return first if first is not None else False


def _asa_host(text: str) -> _Net | None:
    a = _ip4(text)
    if a is not None:
        return ("in", a, a, "", "")
    return _OUT if _ip6(text) is not None else None


def _asa_prefix6(word: str) -> bool:
    """A valid IPv6 prefix A6/len with no bit set after its length."""
    text, _, length = word.partition("/")
    a = _ip6(text)
    if a is None or not (length.isascii() and length.isdigit() and len(length) <= 3 and length == str(int(length))
                         and int(length) <= 128):
        return False
    return not a & ((1 << (128 - int(length))) - 1)


def _asa_mask(word: str) -> bool:
    """Four groups of ASCII digits joined by dots, that IP() reads as an IPv4 address (8.1)."""
    parts = word.split(".")
    return len(parts) == 4 and all(p.isascii() and p.isdigit() for p in parts) and _ip4(word) is not None


def _asa_net_words(words: list[str]) -> _Net | None:
    """`A MASK` (a contiguous network mask, no bit of A outside it) or a valid `A6/len`; else None."""
    if len(words) == 1 and "/" in words[0]:
        return _OUT if _asa_prefix6(words[0]) else None
    if len(words) == 2 and _asa_mask(words[1]):
        got = _net_member(words)
        if got:
            a, wild = got[0]
            return ("in", a, a | wild, "", "")
    return None


def _asa_test(words: list[str], proto: str) -> tuple[_Test, list[str]] | str | None:
    """A port test at the head of words in a member or an object (9.2), and the words after it; a
    name of Table 7 not listed for the protocol is returned alone; None for a form not known."""
    if not words or words[0] not in _OPS:
        return None
    n = 3 if words[0] == "range" else 2
    if len(words) < n:
        return None
    found: list[int] = []
    for word in words[1:n]:
        p = _asa_number(word)
        if p is None:
            if word not in _ASA_PORTS:
                return None
            if not _listed(word, proto):
                return word
            p = _ASA_PORTS[word][1]
        found.append(p)
    if n == 3 and found[0] > found[1]:
        return None
    return (words[0], found), words[n:]


def _asa_service(words: list[str], member: bool) -> _Svc | str | None:
    """The words after `service` or `service-object` (9.2); a port name not listed for the protocol
    is returned alone; None for a form not known."""
    p = _ASA_BY_NUMBER.get(words[0], words[0])
    if p in ("tcp", "udp", "sctp") or member and p == "tcp-udp":
        rest = words[1:]
        tests: list[_Test | None] = []
        for side in ("source", "destination"):
            test: _Test | None = None
            if rest[:1] == [side]:
                got = _asa_test(rest[1:], p)
                if not isinstance(got, tuple):
                    return got
                test, rest = got
            tests.append(test)
        return None if rest else (p, tests[0], tests[1], "")
    if p == "icmp" and (len(words) <= 2 or len(words) == 3 and words[2].isascii() and words[2].isdigit()):
        return "icmp", None, None, words[1] if len(words) > 1 else ""
    if p == "icmp6":
        return "icmp6", None, None, ""
    if len(words) == 1 and p != "0" and (p in _ASA_PROTOCOLS or _asa_proto_number(p)):
        return p, None, None, ""
    return None


def _asa_kind(head: str) -> str:
    """The kind of an ASA group: "port tcp", "port udp" or "port tcp-udp" for a group of ports, else
    the second word of its head."""
    words = head.split()
    if words[1] == "service" and len(words) == 4 and words[3] in ("tcp", "udp", "tcp-udp"):
        return "port " + words[3]
    return words[1]


def _asa_kind_check(name: str, head: str, found: str, need: str, parent: str, line: str) -> None:
    """The kind of an ASA group against its place (9.3, A3, 8.1, A9)."""
    shown = found.split()[0]
    if parent:
        if need.startswith("port ") and found != need and (found == "service" or shown == "port"):  # A-D34
            raise AclError(f"The object group '{parent}' holds the group '{name}', which is not a group of {need[5:]} "
                           f"ports: a group of ports holds only groups of ports of its own protocol. Line: {line}")
        if found != need:
            raise AclError(f"The object group '{parent}' holds the {shown} group '{name}': a group holds only groups "
                           f"of its own kind. Line: {line}")
    elif need.startswith("port "):
        if shown != "port":
            raise AclError(f"The object group '{name}' is not a group of ports (its head is '{head}'), where this line "
                           f"needs one after the destination: {line}")
        if not _carries(found[5:], need[5:]):
            raise AclError(f"The object group '{name}' holds {found[5:]} ports, where this line is for {need[5:]}: {line}")
    elif shown not in ("network", "service", "port", "protocol", "icmp-type"):
        raise AclError(f"The access-list test does not know object groups of kind '{shown}' ('{name}') in this line: "
                       f"{line}")
    elif found not in need.split(" or "):
        raise AclError(f"The object group '{name}' is a {shown} group, where this line needs a {need} group: {line}")


def _same_name(name: str, line: str) -> AclError:
    return AclError(f"The configuration holds both an object and an object group named '{name}', so the access-list "
                    f"test cannot be sure what this line names: {line}")


def _not_in_object(text: str, name: str, line: str) -> AclError:
    return AclError(f"The access-list test does not understand '{text}' in the object '{name}' of this line: {line}")


def _objects(root: _Node) -> dict[str, list[tuple[str, list[str]]]]:
    """Every object at the top level: name -> [(head line, body lines), one per block] (F8)."""
    found: dict[str, list[tuple[str, list[str]]]] = {}
    for node in root.children:
        words = node.text.split()
        if node.indent == 0 and words[:1] == ["object"] and words[1:2] in (["network"], ["service"]) and len(words) >= 3:
            found.setdefault(words[2], []).append((node.text, [x.strip() for x in Section(node).lines]))
    return found


def _asa_list(cfg: Config, name: str) -> Acl:
    """The steps F3 to F8 of DESIGN.md 90.53 section 6."""
    texts = cfg.find("access-list ")
    every = [x.split() for x in texts]
    mine = [(t, w) for t, w in zip(texts, every) if len(w) >= 3 and w[1] == name
            and not (w[1] in ("alert-interval", "deny-flow-max") and w[2].isdigit())]  # F3
    if not mine:  # F4
        for s in cfg.section("ip access-list "):
            if s.line.split()[2:4] in (["standard", name], ["extended", name]):
                raise ValueError(f"Access list '{name}' is written as on IOS ('{s.line}'), but the configuration of "
                                 f"{cfg.device.name} is read as platform 'asa'. An ASA writes its lists as "
                                 f"'access-list {name} extended ...'.")
        if any(x.split()[2:3] == [name] for x in cfg.find("ipv6 access-list ")):
            raise ValueError(f"Access list '{name}' is written 'ipv6 access-list {name}', a form of ASA releases "
                             f"before 9.0. The access-list test reads the lists written 'access-list {name} extended ...'.")
        known = sorted({w[1] for w in every if len(w) >= 3 and w[2] in _ASA_KINDS})
        raise ValueError(f"There is no access list '{name}' in the configuration of {cfg.device.name}. "
                         f"Lists found: {', '.join(known) or 'none'}.")
    for text, w in mine:  # F5
        if w[2] == "line":
            raise AclError(f"The access-list test does not understand the line '{text}': a configuration read from an "
                           "ASA never writes 'line N', and the test does not put lines in order by itself.")
        if w[2] not in _ASA_KINDS:
            raise AclError(f"The access-list test does not understand the line '{text}': an ASA writes the kind of the "
                           "list (extended, standard, remark) after its name.")
    kinds = [w[2] for _, w in mine]  # F6
    other = next((k for k in kinds if k in ("webtype", "ethertype")), "")
    if other:
        raise AclError(f"Access list '{name}' is a {other} list. The access-list test reads extended and standard "
                       "lists only.")
    if "extended" in kinds and "standard" in kinds:
        raise AclError(f"Access list '{name}' holds both extended and standard lines. The access-list test cannot be "
                       "sure how the device reads it.")
    if "extended" not in kinds and "standard" not in kinds:
        raise AclError(f"Access list '{name}' holds remarks only. The access-list test does not know what the device "
                       "does with it.")
    kind = "extended" if "extended" in kinds else "standard"
    return Acl(name, "asa-" + kind, [" ".join(w[3:]) for _, w in mine if w[2] == kind])  # F7, F8


# --- NX-OS lists (DESIGN.md 90.54) -----------------------------------------------------------------

_NX_PROTO4 = ("ahp", "eigrp", "esp", "gre", "icmp", "igmp", "ip", "nos", "ospf", "pcp", "pim", "tcp", "udp")  # F6
_NX_PROTO6 = ("ahp", "esp", "icmp", "ipv6", "pcp", "sctp", "tcp", "udp")  # F28
# the port names of the maker's tables (F13), less the nine whose numbers the pages do not agree on
_NX_TCP = {
    "bgp": 179, "chargen": 19, "cmd": 514, "daytime": 13, "discard": 9, "domain": 53, "echo": 7, "exec": 512,
    "finger": 79, "ftp": 21, "ftp-data": 20, "ident": 113, "irc": 194, "klogin": 543, "kshell": 544, "login": 513,
    "lpd": 515, "nntp": 119, "pim-auto-rp": 496, "smtp": 25, "sunrpc": 111, "tacacs": 49, "talk": 517, "telnet": 23,
    "time": 37, "whois": 43, "www": 80,
}
_NX_UDP = {
    "biff": 512, "bootpc": 68, "bootps": 67, "discard": 9, "dnsix": 195, "domain": 53, "echo": 7, "mobile-ip": 434,
    "nameserver": 42, "netbios-dgm": 138, "netbios-ns": 137, "netbios-ss": 139, "ntp": 123, "pim-auto-rp": 496,
    "snmp": 161, "snmptrap": 162, "sunrpc": 111, "syslog": 514, "tacacs": 49, "talk": 517, "tftp": 69, "time": 37,
    "who": 513, "xdmcp": 177,
}
_NX_DOUBT = ("gopher", "hostname", "pop2", "pop3", "uucp", "drip", "isakmp", "non500-isakmp", "rip")
_NX_ICMP4 = (  # F14
    "administratively-prohibited", "alternate-address", "conversion-error", "dod-host-prohibited", "dod-net-prohibited",
    "echo", "echo-reply", "general-parameter-problem", "host-isolated", "host-precedence-unreachable", "host-redirect",
    "host-tos-redirect", "host-tos-unreachable", "host-unknown", "host-unreachable", "information-reply",
    "information-request", "mask-reply", "mask-request", "mobile-redirect", "net-redirect", "net-tos-redirect",
    "net-tos-unreachable", "net-unreachable", "network-unknown", "no-room-for-option", "option-missing",
    "packet-too-big", "parameter-problem", "port-unreachable", "precedence-unreachable", "protocol-unreachable",
    "reassembly-timeout", "redirect", "router-advertisement", "router-solicitation", "source-quench",
    "source-route-failed", "time-exceeded", "timestamp-reply", "timestamp-request", "traceroute", "ttl-exceeded",
    "unreachable")
_NX_ICMP6 = (  # F31
    "beyond-scope", "destination-unreachable", "echo-reply", "echo-request", "header", "hop-limit", "mld-query",
    "mld-reduction", "mld-report", "nd-na", "nd-ns", "next-header", "no-admin", "no-route", "packet-too-big",
    "parameter-option", "parameter-problem", "port-unreachable", "reassembly-timeout", "redirect", "renum-command",
    "renum-result", "renum-seq-number", "router-advertisement", "router-renumbering", "router-solicitation",
    "time-exceeded", "unreachable")
_NX_IGMP = ("dvmrp", "host-query", "host-report", "pim", "trace")  # F15
# the table of 9.4: option -> (words after it, where it stands on IPv4, where on IPv6). "every": every
# line; "noport": a line with no port test and no portgroup; "tcp", "ip", "ipv6": a line whose protocol
# is written as that word; "": no line. packet-length takes one more word before `range`.
_NX_OPTIONS: dict[str, tuple[int, str, str]] = {
    "log": (0, "every", "every"), "dscp": (1, "every", "every"), "precedence": (1, "every", ""),
    "fragments": (0, "noport", "noport"), "time-range": (1, "every", "every"), "packet-length": (2, "every", "every"),
    "flow-label": (1, "", "every"), "ack": (0, "tcp", "tcp"), "fin": (0, "tcp", "tcp"), "psh": (0, "tcp", "tcp"),
    "rst": (0, "tcp", "tcp"), "syn": (0, "tcp", "tcp"), "urg": (0, "tcp", "tcp"), "established": (0, "tcp", "tcp"),
    "http-method": (1, "tcp", ""), "udf": (3, "ip", ""), "route-tag": (1, "ip", "ipv6"), "all": (0, "every", "every"),
}


def _nx_number(word: str, top: int) -> int | None:
    """A whole number 0 to top in ASCII digits, with no sign and no leading zero (N-D32); else None.
    The length is checked first, so that a text of thousands of digits never reaches int()."""
    if word.isascii() and word.isdigit() and (word == "0" or word[0] != "0") and len(word) <= len(str(top)):
        return int(word) if int(word) <= top else None
    return None


def _nx_ip(text: str, v6: bool) -> int | None:
    """An address of the family written alone, as a number; None for any other word."""
    return _ip6(text) if v6 else _ip4(text)


def _nx_spec(words: list[str], v6: bool) -> tuple[int, int] | str | None:
    """(base, wildcard) of `host A`, `A/L` or `A W` (section 10); "bits" for a prefix with bits set
    after its length, "wild" for an address with bits set under the ones of its wildcard; None for
    any other form."""
    bits = 128 if v6 else 32
    if len(words) == 2 and words[0] == "host":
        a = _nx_ip(words[1], v6)
        return None if a is None else (a, 0)
    if len(words) == 1 and words[0].count("/") == 1:
        text, length = words[0].split("/")
        a, n = _nx_ip(text, v6), _nx_number(length, bits)
        if a is None or n is None:
            return None
        wild = (1 << (bits - n)) - 1
        return "bits" if a & wild else (a, wild)
    if len(words) == 2:
        a, wild2 = _nx_ip(words[0], v6), _nx_ip(words[1], v6)
        if a is None or wild2 is None:
            return None
        return "wild" if a & wild2 else (a, wild2)
    return None


def _nx_match6(ip: int, specs: list[tuple[int, int]]) -> bool:
    """Is ip in one of these IPv6 (base, wildcard) pairs? All 128 bits are compared (N-D33)."""
    return any((ip ^ base) & ~wild & ((1 << 128) - 1) == 0 for base, wild in specs)


def _nx_port(word: str, proto: str, line: str) -> int:
    """A port of an entry (12.1, 12.2): a doubted name first, then a number, then the table of the line."""
    if word in _NX_DOUBT:
        raise AclError(f"The maker's pages disagree on the number of the port name '{word}', or print it on one "
                       f"page only, so the access-list test does not read it. Line: {line}")
    n = _nx_number(word, 65535)
    if n is None:
        n = {"tcp": _NX_TCP, "udp": _NX_UDP}.get(proto, {}).get(word)
    if n is None:
        raise AclError(f"The access-list test does not know the port '{word}' in this line: {line}")
    return n


def _nx_member(member: str, name: str, line: str) -> AclError:
    return AclError(f"The access-list test does not understand the member '{member}' of the object group '{name}', "
                    f"named in this line: {line}")


def _nx_tail(protocol: str) -> str:
    if protocol == "icmp":
        return "The test cannot say which kind of ICMP you mean."
    return 'Say which protocol you mean, for example protocol="tcp", port=443.'


def _nx_groups(root: _Node) -> dict[str, list[tuple[str, list[str]]]]:
    """Every object group at the top level whose head has four words (`object-group ip address G`):
    G -> [(head line, member lines), one per head, in text order]."""
    found: dict[str, list[tuple[str, list[str]]]] = {}
    for node in root.children:
        words = node.text.split()
        if node.indent == 0 and words[:1] == ["object-group"] and len(words) == 4:
            found.setdefault(words[3], []).append((node.text, [x.strip() for x in Section(node).lines]))
    return found


def _entries_nx(lines: list[str]) -> list[str]:
    """The lines of an NX-OS list in text order, words joined by one space; `statistics per-entry`
    left out, and the remarks too when every entry has a written sequence number (DESIGN.md 90.54, 8)."""
    found = [" ".join(x.split()) for x in lines]
    found = [x for x in found if x and x != "statistics per-entry"]
    special = ("fragments permit-all", "fragments deny-all", "extension-header permit-all", "extension-header deny-all")

    def remark(x: str) -> bool:
        w = x.split()
        return w[0] == "remark" or len(w) > 1 and w[1] == "remark" and _nx_number(w[0], 4294967295) not in (None, 0)

    entries = [x for x in found if not remark(x) and x not in special]
    if all(w.isascii() and w.isdigit() for w in (x.split()[0] for x in entries)):
        found = [x for x in found if not remark(x)]
    return found


def _nx_list(cfg: Config, name: str) -> Acl:
    """The steps L3 to L12 of DESIGN.md 90.54 section 8, on the top-level lines only (N-D28)."""
    tops = [(n, n.text.split()) for n in _parse(cfg.text, platform=cfg.device.platform).children if n.indent == 0]
    dev = cfg.device.name
    for _, w in tops:  # L3: the one-line form of the MDS family
        if len(w) > 3 and w[:3] == ["ip", "access-list", name] and w[3] in ("permit", "deny", "remark"):
            raise AclError(f"Access list '{name}' is written one entry per line ('ip access-list {name} {w[3]} ...'), as "
                           "on the MDS family. The access-list test does not read this form.")
    for n, w in tops:  # L4
        if len(w) > 3 and w[0] in ("ip", "ipv6") and w[1:3] == ["access-list", name] and n.children \
                and not (len(w) == 4 and w[2] in ("standard", "extended")):
            raise AclError(f"The access-list test does not understand the head '{' '.join(w)}' of the access list "
                           f"'{name}'.")
    blocks = {fam: [n for n, w in tops if w == [fam, "access-list", name]] for fam in ("ip", "ipv6")}
    if name == "match-local-traffic":  # L5: a global command when it has no line
        for n, w in tops:  # the first head with lines in text order, whichever family
            if n.children and w in (["ip", "access-list", name], ["ipv6", "access-list", name]):
                raise AclError(f"'match-local-traffic' is a word of the command '{' '.join(n.text.split())}' on NX-OS, "
                               "not a list name the test can be sure of.")
        blocks = {"ip": [], "ipv6": []}
    if blocks["ip"] and blocks["ipv6"]:  # L7
        raise AclError(f"The configuration of {dev} holds both an IPv4 and an IPv6 access list named '{name}'. The "
                       "access-list test does not know which one you mean.")
    for fam, kind in (("ip", "nxos"), ("ipv6", "nxos-ipv6")):  # L8
        if blocks[fam]:
            return Acl(name, kind, _entries_nx([x for b in blocks[fam] for x in Section(b).lines]))
    ios = [w[2] for _, w in tops if len(w) == 4 and w[:2] == ["ip", "access-list"] and w[2] in ("standard", "extended")
           and w[3] == name]
    if ios:  # L9
        raise ValueError(f"Access list '{name}' is written as on IOS ('ip access-list {ios[0]} {name}'), but the "
                         f"configuration of {dev} is read as platform 'nxos'. Read it as platform 'ios', for example "
                         "load_config(path, platform=\"ios\").")
    lines = [w for _, w in tops if len(w) >= 3 and w[:2] == ["access-list", name]]
    digits = name.isascii() and name.isdigit()
    numbered = [w[2] for w in lines if w[2] in ("permit", "deny")]
    if digits and numbered:  # L11, checked before L10 (N-D36)
        raise ValueError(f"Access list '{name}' is written as a numbered IOS list ('access-list {name} {numbered[0]} "
                         f"...'), but the configuration of {dev} is read as platform 'nxos'. NX-OS has no numbered "
                         "lists. Read it as platform 'ios', for example load_config(path, platform=\"ios\").")
    asa = [w[2] for w in lines if w[2] in _ASA_KINDS and not (digits and w[2] == "remark")]
    if asa:  # L10 (N-D36: remark alone never makes an ASA hint for a name of digits)
        kind = next((k for k in asa if k != "remark"), "remark")
        raise ValueError(f"Access list '{name}' is written as on an ASA ('access-list {name} {kind} ...'), but the "
                         f"configuration of {dev} is read as platform 'nxos'. Read it as platform 'asa', for example "
                         "load_config(path, platform=\"asa\").")
    known = sorted({w[2] for _, w in tops if len(w) == 3 and w[0] in ("ip", "ipv6") and w[1] == "access-list"
                    and w[2] != "match-local-traffic"})
    raise ValueError(f"There is no access list '{name}' in the configuration of {dev}. "
                     f"Lists found: {', '.join(known) or 'none'}.")


def _kind_of_number(number: int) -> str:
    return "standard" if 1 <= number <= 99 or 1300 <= number <= 1999 else "extended"


def acl(cfg: Config, name: str) -> Acl:
    """The access list of that name or number in a configuration: IOS and IOS-XE lists, standard and
    extended, with a name or a number, and the object groups they name, and IPv6 lists
    (`ipv6 access-list NAME`). On an ASA configuration (platform "asa"), the list written
    `access-list NAME extended ...` or `access-list NAME standard ...`, with the objects and object
    groups it names. On an NX-OS configuration (platform "nxos"), the block `ip access-list NAME`
    or `ipv6 access-list NAME`, with the object groups it names. On a Junos configuration,
    the firewall filter of that name (family inet, or family inet6). Its applied and other_uses
    say where the same configuration applies the list and which other lines name it."""
    found = _list(cfg, name)
    # the uses are read here, never raising on a text acl() accepted; no try (DESIGN.md 90.56, U1)
    if cfg.device.platform == "junos":
        found._uses = _junos_uses(cfg.text, found)
        return found
    root = _parse(cfg.text, platform=cfg.device.platform)  # one parse for the groups, the objects and the uses (U-D27)
    if cfg.device.platform == "nxos":
        found._groups = _nx_groups(root)  # DESIGN.md 90.54: the groups are keyed by their fourth word
    else:
        found._groups = _groups(root)
    if cfg.device.platform == "asa":
        found._objects = _objects(root)  # on an ASA list only (DESIGN.md 90.53, A-D37)
    found._uses = _uses(cfg.device.platform, root, found)
    return found


# --- Where a list is applied (DESIGN.md 90.56) ----------------------------------------------------

_Uses = tuple[tuple[tuple[str, str, str, str], ...], tuple[str, ...]]  # (applied uses, other-use texts)
# table K: the words right before a list number (7.4); IOS and IOS-XE share one
_K = {"ios": frozenset(("access-group", "access-class", "ipv4", "address", "next-hop", "route-source", "distribute-list",
                        "list", "ro", "rw", "RO", "RW", "access", "peer", "query-only", "serve", "serve-only",
                        "traffic-filter")),
      "asa": frozenset(("access-group", "access-list", "address", "value")),
      "nxos": frozenset(("access-group", "access-class", "traffic-filter", "address", "name")),
      "junos": frozenset(("input", "output", "input-list", "output-list", "filter"))}
_K["iosxe"] = _K["ios"]


def _kept(a: Acl) -> _Uses:
    kept: _Uses | None = getattr(a, "_uses", None)
    if kept is None:  # M-NOCONFIG
        raise AclError(f"Access list '{a.name}' was not read from a configuration by acl(), so the test does not know "
                       "where it is applied or which other lines name it.")
    return kept


def _digits(word: str) -> bool:
    return word.isascii() and word.isdigit()


def _naming(words: list[str], name: str, platform: str) -> int:
    """The place of the first word that names the list (U4, U5), else -1."""
    for i, w in enumerate(words):
        if w != name:
            continue
        if not _digits(name) or i and words[i - 1] in _K[platform]:  # R-WORD, R-NUM (a)
            return i
        if platform in ("ios", "iosxe"):  # R-NUM (b): `match ip address|next-hop|route-source 5 6 N`
            j = i - 1
            while j >= 0 and _digits(words[j]):
                j -= 1
            if 2 <= j < i - 1 and words[j] in ("address", "next-hop", "route-source") and words[j - 2:j] == ["match", "ip"]:
                return i
    return -1


def _own(text: str, words: list[str], indent: int, top: bool, kind: str, name: str) -> str:
    """'block' for an own block head (skipped with its subtree), 'line' for an own single line, else '' (U6.1)."""
    if kind in ("standard", "extended"):
        if text.startswith(f"ip access-list {kind} ") and words[3:4] == [name]:
            return "block"
        return "line" if name.isdigit() and text.startswith(f"access-list {name} ") and len(words) >= 3 else ""
    if kind == "ipv6":
        return "block" if text.startswith("ipv6 access-list ") and words[2:] == [name] else ""
    if kind in ("nxos", "nxos-ipv6"):
        head = ["ip" if kind == "nxos" else "ipv6", "access-list", name]
        return "block" if top and indent == 0 and words == head else ""
    return "line" if text.startswith("access-list ") and len(words) >= 3 and words[1] == name \
        and not (name in ("alert-interval", "deny-flow-max") and words[2].isdigit()) else ""  # an ASA list


def _free(words: list[str]) -> bool:
    """Free text, known by its first words only (U6.2)."""
    return words[0] in ("description", "remark", "banner") or len(words) > 1 and words[1] == "remark" and _digits(words[0]) \
        or len(words) > 2 and words[0] in ("access-list", "sequence") and words[2] == "remark"


def _applied(platform: str, kind: str, words: list[str], heads: list[str], name: str) -> tuple[str, str, str] | None:
    """The rows of section 8 for IOS, IOS-XE, ASA and NX-OS: (place, name, direction), else None."""
    if platform == "asa":  # S1 to S5, top-level lines only
        r = words[2:] if not heads and words[:2] == ["access-group", name] else []
        if r == ["global"]:
            return ("global", "", "in")
        if len(r) == 3 and r[0] in ("in", "out") and r[1] == "interface":
            return ("interface", r[2], r[0])
        if len(r) == 4 and r[:2] == ["in", "interface"] and r[3] in ("per-user-override", "control-plane"):
            return ("interface" if r[3] == "per-user-override" else "control-plane", r[2], "in")
        return None
    if len(heads) != 1:  # a direct child of a top-level line only (U-D21)
        return None
    h = heads[0].split()
    face = len(h) == 2 and h[0] == "interface"
    pre, last = words[:-1], words[-1]
    two = last in ("in", "out")
    if platform == "nxos":  # N1 to N6
        fam, filt = ("ip", "access-group") if kind == "nxos" else ("ipv6", "traffic-filter")
        if face and (two and pre == [fam, filt, name] or words == [fam, "port", filt, name, "in"]):
            return ("interface", h[1], last)
        return ("line", "vty", last) if h == ["line", "vty"] and two and pre == [fam, "access-class", name] else None
    vty = h[:2] == ["line", "vty"]  # I1 to I4
    v6 = kind == "ipv6"
    if face and two and pre == (["ipv6", "traffic-filter", name] if v6 else ["ip", "access-group", name]):
        return ("interface", h[1], last)
    if vty and (two and pre == (["ipv6", "access-class", name] if v6 else ["access-class", name])
                or not v6 and words == ["access-class", name, "in", "vrf-also"]):
        return ("line", " ".join(h[1:]), words[2] if not v6 else last)
    return None


def _uses(platform: str, root: _Node, found: Acl) -> _Uses:
    """IOS, IOS-XE, ASA and NX-OS: every line of the tree that names the list, (applied uses, other-use texts),
    each in text order, a value kept once (U1 to U9)."""
    name, kind = found.name, found.kind
    applied: list[tuple[str, str, str, str]] = []
    other: list[str] = []

    # a stack, not recursion: a text may be indented deeper than Python's recursion limit (code review 2026-12-07)
    stack: list[tuple[Iterator[_Node], list[str]]] = [(iter(root.children), [])]
    while stack:
        it, heads = stack[-1]
        for c in it:
            if c.is_text:
                continue  # banner text
            text = c.text
            if name in text:  # else it names nothing and is not own: only what stands under it is read
                words = text.split()
                own = _own(text, words, c.indent, not heads, kind, name)
                if own == "block":
                    continue
                if not own and not _free(words) and _naming(words, name, platform) >= 0:
                    use = _applied(platform, kind, words, heads, name)
                    if use:
                        applied.append(use + (text,))
                    else:
                        other.append(" / ".join(heads + [text]))
            if c.children:
                stack.append((iter(c.children), heads + [text]))
                break  # the lines under it first, then the rest of this level
        else:
            stack.pop()
    return tuple(dict.fromkeys(applied)), tuple(dict.fromkeys(other))


def _junos_uses(text: str, found: Acl) -> _Uses:
    """Junos: every statement, switched off and under groups included (U7), as _uses."""
    name = found.name
    fam = "inet" if found.kind == "filter" else "inet6"
    applied: list[tuple[str, str, str, str]] = []
    other: list[str] = []
    stmts, marks = junos._read(text)
    dead = [m for m, _ in marks]
    for s in stmts:
        p = s.path
        if p[:5] == ("firewall", "family", fam, "filter", name) or fam == "inet" and p[:3] == ("firewall", "filter", name):
            continue  # own
        if len(p) >= 2 and p[-2] == "description":
            continue  # free text
        i = _naming(list(p), name, "junos")
        if i < 0:
            continue
        off = s.off or any(p[:len(m)] == m for m in dead)
        if not off and len(p) == 9 and p[0] == "interfaces" and p[2] == "unit" and p[4:7] == ("family", fam, "filter") \
                and p[7] in ("input", "output", "input-list", "output-list") and p[8] == name:  # J1 to J4
            applied.append(("interface", f"{p[1]}.{p[3]}", "in" if p[7].startswith("input") else "out", " ".join(p)))
        else:
            other.append(("inactive: " if off else "") + " ".join(p[:i + 1]))
    return tuple(dict.fromkeys(applied)), tuple(dict.fromkeys(other))


def _list(cfg: Config, name: str) -> Acl:
    platforms.need(cfg.device, "acl", "acl()")  # ASA lists: DESIGN.md 90.53; NX-OS lists: DESIGN.md 90.54
    if cfg.device.platform == "junos":  # a firewall filter (DESIGN.md 30.7)
        from bogolang.junosacl import junos_filter
        return junos_filter(cfg, name)
    name = str(name).strip()
    if cfg.device.platform == "nxos":
        return _nx_list(cfg, name)
    if cfg.device.platform == "asa":
        return _asa_list(cfg, name)
    numbered = [x.split(None, 2)[2] for x in cfg.find(f"access-list {name} ")
                if len(x.split(None, 2)) == 3] if name.isdigit() else []
    for kind in ("standard", "extended"):
        blocks = [s for s in cfg.section(f"ip access-list {kind} ") if s.line.split()[3:4] == [name]]
        if blocks:
            if numbered:  # 5. one list written in two forms: the order of its entries is not certain
                raise AclError(f"Access list {name} is written both as a block and as 'access-list {name}' lines. "
                               "The test cannot be sure of the order of its entries.")
            return Acl(name, kind, _entries([x for b in blocks for x in b.lines]))
    if numbered:
        return Acl(name, _kind_of_number(int(name)), _entries(numbered))
    blocks = [s for s in cfg.section("ipv6 access-list ") if s.line.split()[2:] == [name]]  # DESIGN.md 90.51
    if blocks:
        return Acl(name, "ipv6", _entries6([x for b in blocks for x in b.lines]))
    known = sorted({s.line.split()[3] for k in ("standard", "extended")
                    for s in cfg.section(f"ip access-list {k} ") if len(s.line.split()) > 3}
                   | {x.split()[1] for x in cfg.find("access-list ") if len(x.split()) > 1})
    asa = [w[2] for w in (x.split() for x in cfg.find(f"access-list {name} "))
           if len(w) >= 3 and w[1] == name and w[2] in _ASA_KINDS]
    if asa:  # written as on an ASA (DESIGN.md 90.53, A-D2)
        kind = next((k for k in asa if k != "remark"), "remark")
        raise ValueError(f"Access list '{name}' is written as on an ASA ('access-list {name} {kind} ...'), but the "
                         f"configuration of {cfg.device.name} is read as platform '{cfg.device.platform}'. Read it as "
                         "platform 'asa', for example load_config(path, platform=\"asa\").")
    if name not in ("standard", "extended", "match-local-traffic") and any(  # written as on NX-OS (DESIGN.md 90.54)
            n.indent == 0 and n.children and n.text.split() == ["ip", "access-list", name]
            for n in _parse(cfg.text, platform=cfg.device.platform).children):
        raise ValueError(f"Access list '{name}' is written as on NX-OS ('ip access-list {name}', with no 'standard' or "
                         f"'extended'), but the configuration of {cfg.device.name} is read as platform "
                         f"'{cfg.device.platform}'. Read it as platform 'nxos', for example load_config(path, "
                         "platform=\"nxos\").")
    raise ValueError(f"There is no access list '{name}' in the configuration of {cfg.device.name}. "
                     f"Lists found: {', '.join(known) or 'none'}.")
