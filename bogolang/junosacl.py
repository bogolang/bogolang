"""The access-list test on Junos: a firewall filter (DESIGN.md 30.7).

A filter is a list of named terms. A term has conditions (`from`) and actions (`then`). The first
term whose conditions all match decides, unless its action is `next term`. When no term matches,
Junos discards.

The rule of section 21.5 holds here too: the test never guesses. A condition or an action it does
not understand stops it with an AclError when that term is reached.
"""
from __future__ import annotations

import ipaddress

from bogolang import junos
from bogolang.acl import _PROTOCOLS, Acl, AclError, Verdict
from bogolang.device import Config
from bogolang.net import IP

__all__ = ["JunosFilter", "junos_filter"]

Path = tuple[str, ...]
_Net = ipaddress.IPv4Network

# The port names Junos accepts in a filter, with their numbers.
_PORTS = {
    "afs": 1483, "bgp": 179, "biff": 512, "bootpc": 68, "bootps": 67, "cmd": 514, "cvspserver": 2401, "dhcp": 67,
    "domain": 53, "eklogin": 2105, "ekshell": 2106, "exec": 512, "finger": 79, "ftp": 21, "ftp-data": 20,
    "http": 80, "https": 443, "ident": 113, "imap": 143, "kerberos-sec": 88, "klogin": 543, "kpasswd": 761,
    "krb-prop": 754, "krbupdate": 760, "kshell": 544, "ldap": 389, "ldp": 646, "login": 513, "mobileip-agent": 434,
    "mobilip-mn": 435, "msdp": 639, "netbios-dgm": 138, "netbios-ns": 137, "netbios-ssn": 139, "nfsd": 2049,
    "nntp": 119, "ntalk": 518, "ntp": 123, "pop3": 110, "pptp": 1723, "printer": 515, "radacct": 1813,
    "radius": 1812, "rip": 520, "rkinit": 2108, "smtp": 25, "snmp": 161, "snmptrap": 162, "snpp": 444,
    "socks": 1080, "ssh": 22, "sunrpc": 111, "syslog": 514, "tacacs": 49, "tacacs-ds": 65, "talk": 517,
    "telnet": 23, "tftp": 69, "timed": 525, "who": 513, "xdmcp": 177,
}
_PROTOCOL_NUMBERS = {"1": "icmp", "6": "tcp", "17": "udp"}
# protocols a term may name that are simply "not tcp, udp or icmp"
_OTHER_PROTOCOLS = ("ah", "dstopts", "egp", "esp", "fragment", "gre", "hop-by-hop", "icmp6", "icmpv6", "igmp",
                    "ipip", "ipv6", "no-next-header", "ospf", "pim", "routing", "rsvp", "sctp", "vrrp")
_ADDRESSES = {"source-address": "src", "destination-address": "dst", "address": "any",
              "source-prefix-list": "src", "destination-prefix-list": "dst", "prefix-list": "any"}
_PORT_KEYS = {"source-port": "src", "destination-port": "dst", "port": "any"}
_HARMLESS = ("count", "log", "syslog")  # actions that change nothing for the traffic


class _Term:
    def __init__(self, name: str) -> None:
        self.name = name
        self.conditions: list[Path] = []  # each without the word `from`
        self.actions: list[Path] = []  # each without the word `then`
        self.other: list[Path] = []  # what is neither: it stops the test when the term is reached


def _network(word: str, where: str) -> _Net:
    try:
        return ipaddress.IPv4Network(word, strict=False)
    except ValueError:
        raise AclError(f"The filter test cannot read the IPv4 prefix '{word}' in {where}.") from None


def _port_set(values: list[str], where: str) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for v in values:
        ends = v.split("-") if v[:1].isdigit() else [v]
        numbers: list[int] = []
        for e in ends:
            if e.isdigit() and 0 <= int(e) <= 65535:
                numbers.append(int(e))
            elif e in _PORTS:
                numbers.append(_PORTS[e])
            else:
                raise AclError(f"The filter test does not know the port '{v}' in {where}.")
        if len(numbers) > 2 or (len(numbers) == 2 and numbers[0] > numbers[1]):
            raise AclError(f"The filter test cannot read the ports '{v}' in {where}.")
        out.append((numbers[0], numbers[-1]))
    return out


def _in_ports(port: int, ranges: list[tuple[int, int]]) -> bool:
    return any(low <= port <= high for low, high in ranges)


def _listed(ip: ipaddress.IPv4Address, entries: list[tuple[_Net, bool]]) -> bool:
    """Junos takes the longest prefix that holds the address. It matches unless that prefix says `except`."""
    best: tuple[_Net, bool] | None = None
    for net, excepted in entries:
        if ip in net and (best is None or net.prefixlen > best[0].prefixlen
                          or (net.prefixlen == best[0].prefixlen and excepted)):
            best = (net, excepted)
    return best is not None and not best[1]


class JunosFilter(Acl):
    """A firewall filter of family inet. .lines holds the names of its terms, in order."""

    def __init__(self, name: str, terms: list[_Term], prefix_lists: dict[str, list[str]]) -> None:
        super().__init__(name, "filter", [t.name for t in terms])
        self._terms = terms
        self._prefix_lists = prefix_lists

    def __repr__(self) -> str:
        return f"Acl({self.name}, filter, {len(self.lines)} terms)"

    def permits(self, src: IP, dst: IP, port: int = 0, protocol: str = "ip", src_port: int = 0) -> Verdict:
        """Would this filter let the traffic pass? port and src_port of 0 mean "not said".

        Raises AclError when the filter cannot be read with certainty, or when the answer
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
        s, d = ipaddress.IPv4Address(str(src)), ipaddress.IPv4Address(str(dst))
        for number, term in enumerate(self._terms, 1):
            if term.other:
                raise AclError(f"The filter test does not understand '{' '.join(term.other[0])}' in {self._where(term)}.")
            # a term these addresses or this protocol can never match is passed over, whatever else
            # it says (DESIGN.md 64.2). One that can match must be understood whole.
            if not self._matches(term, s, d, port, protocol, src_port):
                continue
            action = self._action(term)
            if action != "next":
                return Verdict(action == "accept", term.name, number)
        return Verdict(False, "implicit discard", 0)

    # --- one term ----------------------------------------------------------------------------

    def _where(self, term: _Term) -> str:
        return f"term {term.name} of filter {self.name}"

    def _action(self, term: _Term) -> str:
        """accept, discard (also for reject) or next. A term with no final action accepts, as Junos does."""
        where = self._where(term)
        found: list[str] = []
        for a in term.actions:
            if a[0] in ("accept", "discard") and len(a) == 1:
                found.append(a[0])
            elif a[0] == "reject":  # with or without its reason: the traffic does not pass
                found.append("discard")
            elif a == ("next", "term"):
                found.append("next")
            elif a[0] not in _HARMLESS:
                raise AclError(f"The filter test does not understand the action '{' '.join(a)}' in {where}.")
        if len(set(found)) > 1:
            raise AclError(f"The filter test cannot read {where}: it has more than one final action.")
        return found[0] if found else "accept"

    def _addresses(self, term: _Term) -> dict[str, list[tuple[_Net, bool]]]:
        where = self._where(term)
        out: dict[str, list[tuple[_Net, bool]]] = {}
        for c in term.conditions:
            if c[0] not in _ADDRESSES:
                continue
            excepted = c[-1] == "except" and len(c) == 3
            if len(c) != 2 and not excepted:
                raise AclError(f"The filter test cannot read '{' '.join(c)}' in {where}.")
            if c[0].endswith("prefix-list"):
                if c[1] not in self._prefix_lists:
                    raise AclError(f"The prefix list '{c[1]}' of {where} is not in this configuration.")
                if not self._prefix_lists[c[1]]:
                    raise AclError(f"The prefix list '{c[1]}' of {where} is empty. The test cannot say what it matches.")
                words = self._prefix_lists[c[1]]
            else:
                words = [c[1]]
            out.setdefault(_ADDRESSES[c[0]], []).extend((_network(w, where), excepted) for w in words)
        return out

    def _matches(self, term: _Term, src: ipaddress.IPv4Address, dst: ipaddress.IPv4Address, port: int,
                 protocol: str, src_port: int) -> bool:
        """Does this term match? Raises AclError when that cannot be said for sure."""
        where = self._where(term)
        # every condition of a term narrows it. So the addresses are judged first: when they
        # cannot match, no other word of the term can make it match.
        lists = self._addresses(term)
        if "src" in lists and not _listed(src, lists["src"]):
            return False
        if "dst" in lists and not _listed(dst, lists["dst"]):
            return False
        if "any" in lists and not (_listed(src, lists["any"]) or _listed(dst, lists["any"])):
            return False
        protocols: list[str] = []
        ports: dict[str, list[str]] = {}
        problem, unknown_protocol = "", False
        for c in term.conditions:
            if c[0] in _ADDRESSES:
                continue
            if c[0] == "protocol" and len(c) == 2:
                p = _PROTOCOL_NUMBERS.get(c[1], c[1])
                if p not in ("tcp", "udp", "icmp") and p not in _OTHER_PROTOCOLS and not p.isdigit():
                    unknown_protocol = True
                    problem = problem or f"The filter test does not know the protocol '{c[1]}' in {where}."
                protocols.append(p)
            elif c[0] in _PORT_KEYS and len(c) == 2:
                ports.setdefault(_PORT_KEYS[c[0]], []).append(c[1])
            else:  # tcp-established, tcp-flags, icmp-type, dscp, fragments, *-except ...
                problem = problem or f"The filter test does not understand the condition '{' '.join(c)}' in {where}."
        # then the protocol: a term for other protocols than the one asked cannot match either
        if protocols and protocol != "ip" and not unknown_protocol and protocol not in protocols:
            return False
        if problem:
            raise AclError(problem)
        tests = {side: _port_set(values, where) for side, values in ports.items()}
        # the addresses match: from here the term decides, unless the protocol or a port says otherwise
        if protocols and protocol == "ip":
            raise AclError(f"The {where} decides only {', '.join(protocols)} traffic between these addresses. "
                           'Say which protocol you mean, for example protocol="tcp", port=443.')
        if not tests:
            return True
        if protocol not in ("tcp", "udp"):
            # Junos reads the port from the place where TCP and UDP carry it, whatever the protocol is
            raise AclError(f"The {where} decides by port. Say protocol=\"tcp\" or protocol=\"udp\" and the port.")
        for side, value, which in (("src", src_port, "src_port"), ("dst", port, "port")):
            if side in tests:
                if not value:
                    raise AclError(f"The {where} decides by port. Give {which}=... to the test.")
                if not _in_ports(value, tests[side]):
                    return False
        if "any" in tests:
            given = [v for v in (port, src_port) if v]
            if any(_in_ports(v, tests["any"]) for v in given):
                return True
            if len(given) < 2:
                raise AclError(f"The {where} decides by either port. Give port=... and src_port=... to the test.")
            return False
        return True


def junos_filter(cfg: Config, name: str) -> Acl:
    """The firewall filter of that name: `firewall family inet filter NAME`, or the older `firewall filter NAME`."""
    name = str(name).strip()
    # Every statement is read, the switched-off ones too: a term whose conditions are all switched off
    # is still a term, and it then matches everything. Only a mark on the term itself, or above it,
    # takes the term away.
    stmts, marks = junos._read(cfg.text)
    dead = [path for path, _ in marks]

    def gone(path: Path) -> bool:
        return any(path[:len(m)] == m for m in dead)

    filters: dict[str, list[tuple[Path, bool]]] = {}  # what stands under the filter, and whether it is switched off
    six: set[str] = set()
    for s in stmts:
        p = s.path
        root = 5 if p[:4] == ("firewall", "family", "inet", "filter") else 3 if p[:2] == ("firewall", "filter") else 0
        if root and len(p) >= root and not gone(p[:root]):
            filters.setdefault(p[root - 1], []).append((p, s.off))
        elif p[:4] == ("firewall", "family", "inet6", "filter") and len(p) > 4 and not s.off:
            six.add(p[4])
    if name not in filters:
        if name in six:
            raise AclError(f"'{name}' is an IPv6 filter. The access-list test reads IPv4 filters only.")
        raise ValueError(f"There is no firewall filter '{name}' in the configuration of {cfg.device.name}. "
                         f"Filters found: {', '.join(sorted(filters)) or 'none'}.")
    terms: dict[str, _Term] = {}
    for p, off in filters[name]:
        root = 5 if p[1] == "family" else 3
        rest = p[root:]
        if rest[:1] != ("term",) or len(rest) < 2:
            if off or not rest or rest == ("interface-specific",):
                continue  # one counter per interface: nothing for the traffic
            raise AclError(f"The filter test does not understand '{' '.join(rest)}' in filter {name}.")
        if gone(p[:root + 2]):
            continue  # the term itself is switched off
        term = terms.setdefault(rest[1], _Term(rest[1]))
        body = rest[2:]
        if off:
            continue  # a condition or an action that is switched off: the term stays, without it
        if body[:1] == ("from",) and len(body) > 1:
            term.conditions.append(body[1:])
        elif body[:1] == ("then",) and len(body) > 1:
            term.actions.append(body[1:])
        elif body and body not in (("from",), ("then",)):
            term.other.append(body)
    lists: dict[str, list[str]] = {}
    for p in junos._in_effect(cfg.text, ("policy-options",)):
        if p[:2] == ("policy-options", "prefix-list") and len(p) > 2:
            # a list written another way (apply-path) keeps its words: they stop the test when the list is used
            lists.setdefault(p[2], []).extend([" ".join(p[3:])] if len(p) > 3 else [])
    return JunosFilter(name, list(terms.values()), lists)
