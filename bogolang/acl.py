"""Access-list test (DESIGN.md 21.5): would this list let this traffic pass, and which line decides?

IOS and IOS-XE lists, standard and extended, with a name or a number. A Junos firewall
filter is read by junosacl.py.

The one rule above all others here: NEVER GUESS. A line this code does not fully
understand, or a line whose answer depends on something the question did not say (the
protocol, a port), stops the test with an AclError that names the line. A wrong
"permitted" is worse than no answer.
"""
from __future__ import annotations

from . import platforms
from .device import Config
from .net import IP

__all__ = ["Acl", "AclError", "Verdict", "acl"]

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
            return op, [self._one_port(), self._one_port()]
        if op in ("gt", "lt"):
            return op, [self._one_port()]
        found = [self._one_port()]  # eq and neq take a list of ports
        while self.peek() and (self.peek().isdigit() or self.peek() in _PORTS):
            found.append(_port(self.take(), self.line))
        return op, found


    def _one_port(self) -> int:
        """The port that stands here. A name the test does not know is kept in unknown_port and
        read as 0: the line is then refused only if its addresses match (DESIGN.md 64.2)."""
        word = self.take()
        if word.isdigit() or word in _PORTS or not word.replace("-", "").isalnum() or word in ("any", "host"):
            return _port(word, self.line)
        self.unknown_port = self.unknown_port or word
        return 0


def _addr_match(ip: int, spec: tuple[int, int]) -> bool:
    base, wild = spec
    return (ip ^ base) & ~wild & 0xFFFFFFFF == 0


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


class Acl:
    """An IPv4 access list, read from a configuration by acl(). On Junos it is a firewall filter
    of family inet.

    name: its name or number
    kind: "standard" or "extended"; "filter" on Junos
    lines: the permit and deny lines in order, without sequence numbers; on Junos the names of
    the terms, in order"""

    def __init__(self, name: str, kind: str, lines: list[str]) -> None:
        self.name = name
        self.kind = kind  # "standard" or "extended"; "filter" on Junos
        self.lines = lines  # permit and deny lines only, in order, without sequence numbers

    def __repr__(self) -> str:
        return f"Acl({self.name}, {self.kind}, {len(self.lines)} lines)"

    def permits(self, src: IP, dst: IP, port: int = 0, protocol: str = "ip", src_port: int = 0) -> Verdict:
        """Would this list let the traffic pass? port and src_port of 0 mean "not said".

        Raises AclError when the list cannot be read with certainty, or when the answer
        depends on a protocol or a port that was not given."""
        if protocol not in _PROTOCOLS:
            raise ValueError(f"protocol must be one of {', '.join(_PROTOCOLS)}, not '{protocol}'")
        if src.version != 4 or dst.version != 4:
            raise ValueError("The access-list test reads IPv4 lists only.")
        for p in (port, src_port):
            if isinstance(p, bool) or not isinstance(p, int) or not 0 <= p <= 65535:
                raise ValueError(f"a port is a whole number from 0 to 65535, not {p!r}")
        if (port or src_port) and protocol not in ("tcp", "udp"):
            raise ValueError('A port needs protocol="tcp" or protocol="udp".')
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
            return _addr_match(src, spec)

        proto = w.take()
        proto = _BY_NUMBER.get(proto, proto)
        if proto not in _PROTOCOLS and proto not in _OTHER_PROTOCOLS and not proto.isdigit():
            raise AclError(f"The access-list test does not know the protocol '{proto}' in this line: {line}")
        if protocol != "ip" and proto not in ("ip", protocol):
            return False  # a line for another protocol than the one asked: whatever else it says cannot matter
        src_spec = w.address()
        src_test = w.ports() if proto in ("tcp", "udp") else None
        dst_spec = w.address()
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

    def _rest(self, w: _Words) -> None:
        """What is left at the end of a line must be something that changes nothing."""
        while w.peek():
            word = w.take()
            if word not in _HARMLESS:
                raise AclError(f"The access-list test does not understand '{word}' in this line: {w.line}")
            if w.peek() and w.peek() not in _HARMLESS and w.peek() not in _MEANINGFUL:
                w.take()  # the tag that may follow log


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


def _kind_of_number(number: int) -> str:
    return "standard" if 1 <= number <= 99 or 1300 <= number <= 1999 else "extended"


def acl(cfg: Config, name: str) -> Acl:
    """The access list of that name or number in a configuration. On a Junos configuration, the
    firewall filter of that name (family inet)."""
    platforms.need(cfg.device, "acl", "acl()")  # ASA and NX-OS lists come later (DESIGN.md 26.6)
    if cfg.device.platform == "junos":  # a firewall filter (DESIGN.md 30.7)
        from bogolang.junosacl import junos_filter
        return junos_filter(cfg, name)
    name = str(name).strip()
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
    if any(s.line.split()[2:3] == [name] for s in cfg.section("ipv6 access-list ")):
        raise AclError(f"'{name}' is an IPv6 access list. The access-list test reads IPv4 lists only.")
    known = sorted({s.line.split()[3] for k in ("standard", "extended")
                    for s in cfg.section(f"ip access-list {k} ") if len(s.line.split()) > 3}
                   | {x.split()[1] for x in cfg.find("access-list ") if len(x.split()) > 1})
    raise ValueError(f"There is no access list '{name}' in the configuration of {cfg.device.name}. "
                     f"Lists found: {', '.join(known) or 'none'}.")
