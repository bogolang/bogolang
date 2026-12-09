"""Independent tests of the access-list test on a Junos firewall filter (DESIGN.md 30.7, 21.5).

Written from the contract only, without reading bogolang/junosacl.py. The heart is a second
evaluator that knows only complete packets, compared with the code on random filters. A
filter is made as data here, then written as Junos text (braces or set form) for the code.
The rule above all: the test never guesses. A wrong answer is never accepted.
"""
from __future__ import annotations

import ipaddress
import itertools
import random
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from bogolang.acl import AclError, acl
from bogolang.confobj import load_config
from bogolang.device import Config
from bogolang.net import IP

_N = itertools.count()
_REAL = Path(__file__).parent / "junos_real" / "show_configuration_display_inheritance_no_comments.txt"


def load(tmp: Path, text: str) -> Config:
    p = tmp / f"cfg{next(_N)}.conf"
    p.write_text(text, encoding="utf-8")
    return load_config(str(p), platform="junos")


Answer = tuple[bool, str, int] | str


def ask(f: object, src: str, dst: str, **kw: object) -> Answer:
    try:
        v = f.permits(IP(src), IP(dst), **kw)  # type: ignore[attr-defined]
    except AclError:
        return "ERR"
    assert bool(v) == v.permitted
    return (bool(v), v.line, v.number)


def fil(body: str, extra: str = "", name: str = "F") -> str:
    return ("firewall {\n    family inet {\n        filter " + name + " {\n" + body
            + "\n        }\n    }\n}\n" + extra)


def one(tmp: Path, body: str, extra: str = "", name: str = "F") -> object:
    return acl(load(tmp, fil(body, extra, name)), name)


# ================================================================================================
# The second evaluator and the random filters
# ================================================================================================

PORT_NAMES = {"ssh": 22, "telnet": 23, "http": 80, "https": 443, "domain": 53, "smtp": 25, "ftp": 21,
              "ftp-data": 20, "snmp": 161, "snmptrap": 162, "ntp": 123, "bgp": 179, "syslog": 514, "tftp": 69,
              "ldap": 389, "radius": 1812, "radacct": 1813, "bootps": 67, "bootpc": 68, "pop3": 110,
              "imap": 143, "tacacs": 49}
PROTO = {"tcp": "tcp", "6": "tcp", "udp": "udp", "17": "udp", "icmp": "icmp", "1": "icmp",
         "ospf": "other", "gre": "other", "esp": "other"}
PFX = ["0.0.0.0/0", "10.0.0.0/8", "10.1.0.0/16", "10.1.2.0/24", "10.1.2.128/25", "10.1.2.5/32", "10.2.0.0/16",
       "192.0.2.0/24", "192.0.2.0/28", "198.51.100.0/24", "203.0.113.0/24"]
HOSTS = ["10.1.2.5", "10.1.2.6", "10.1.2.130", "10.1.2.200", "10.1.3.1", "10.2.0.9", "10.9.9.9", "192.0.2.3",
         "192.0.2.77", "198.51.100.4", "203.0.113.9"]
Q_PORTS = [20, 21, 22, 23, 25, 49, 53, 67, 68, 69, 80, 99, 100, 110, 123, 143, 161, 162, 179, 200, 201, 389,
           443, 514, 1023, 1024, 1812, 1813, 8080, 65535]
T_PORT_NUMBERS = ["22", "53", "80", "100", "443", "1024", "8080", "65535", "123"]
T_PORT_RANGES = ["1024-65535", "20-23", "100-200", "1-1023", "161-162"]

ADDR_KINDS = ("source-address", "destination-address", "address")
LIST_KINDS = ("source-prefix-list", "destination-prefix-list", "prefix-list")
PORT_KINDS = ("source-port", "destination-port", "port")
SIDE = {"source-address": "s", "source-prefix-list": "s", "destination-address": "d",
        "destination-prefix-list": "d", "address": "e", "prefix-list": "e"}
ORDER = ADDR_KINDS + LIST_KINDS + ("protocol",) + PORT_KINDS


@dataclass
class Entry:
    value: str
    exc: bool = False
    inactive: bool = False


@dataclass
class Term:
    name: str
    conds: dict[str, list[Entry]] = field(default_factory=dict)
    off_kinds: set[str] = field(default_factory=set)  # whole conditions marked inactive
    action: str | None = None  # accept, discard, reject, reject tcp-reset, next term, or None
    mods: list[str] = field(default_factory=list)  # count c1, log, syslog
    no_then: bool = False
    inactive: bool = False

    def effective(self) -> dict[str, list[Entry]]:
        out = {}
        for k, es in self.conds.items():
            live = [e for e in es if not e.inactive]
            if k not in self.off_kinds and live:
                out[k] = live
        return out


@dataclass
class Filter:
    terms: list[Term]
    lists: dict[str, list[str]]

    def active(self) -> list[Term]:
        return [t for t in self.terms if not t.inactive]

    def sides(self, t: Term) -> dict[str, list[tuple[ipaddress.IPv4Network, bool]]]:
        """The prefixes of each direction of a term, prefix lists unfolded."""
        out: dict[str, list[tuple[ipaddress.IPv4Network, bool]]] = {}
        for k, es in t.effective().items():
            if k in SIDE:
                for e in es:
                    pfx = self.lists[e.value] if k in LIST_KINDS else [e.value]
                    out.setdefault(SIDE[k], []).extend((ipaddress.IPv4Network(p), e.exc) for p in pfx)
        return out


def lpm(entries: list[tuple[ipaddress.IPv4Network, bool]], ip: ipaddress.IPv4Address) -> bool:
    best: tuple[ipaddress.IPv4Network, bool] | None = None
    for net, exc in entries:
        if ip in net and (best is None or net.prefixlen > best[0].prefixlen):
            best = (net, exc)
    return best is not None and not best[1]


def port_in(values: list[Entry], p: int) -> bool:
    for e in values:
        v = e.value
        if "-" in v and v[0].isdigit():
            a, b = v.split("-")
            if int(a) <= p <= int(b):
                return True
        elif (PORT_NAMES[v] if v in PORT_NAMES else int(v)) == p:
            return True
    return False


@dataclass
class Ref:
    kind: str  # "v" verdict or "u" unsure (the true answer depends on bytes the test does not read)
    permitted: bool
    number: int
    line: str
    lenient: bool  # an icmp question met a port term with matching addresses: the code may refuse


def reference(f: Filter, src: str, dst: str, proto: str, sport: int, dport: int) -> Ref:
    """Junos on one complete packet. proto is tcp, udp or icmp; icmp has no ports."""
    s, d = ipaddress.IPv4Address(src), ipaddress.IPv4Address(dst)
    lenient = False
    for i, t in enumerate(f.active(), 1):
        eff, sides = t.effective(), f.sides(t)
        if "s" in sides and not lpm(sides["s"], s):
            continue
        if "d" in sides and not lpm(sides["d"], d):
            continue
        if "e" in sides and not (lpm(sides["e"], s) or lpm(sides["e"], d)):
            continue
        ports = [k for k in PORT_KINDS if k in eff]
        if ports and proto == "icmp":
            lenient = True
        if "protocol" in eff and proto not in {PROTO[e.value] for e in eff["protocol"]}:
            continue
        if ports and proto == "icmp":
            return Ref("u", False, i, t.name, lenient)
        if "source-port" in eff and not port_in(eff["source-port"], sport):
            continue
        if "destination-port" in eff and not port_in(eff["destination-port"], dport):
            continue
        if "port" in eff and not (port_in(eff["port"], sport) or port_in(eff["port"], dport)):
            continue
        if t.action == "next term":
            continue
        return Ref("v", t.action in (None, "accept"), i, t.name, lenient)
    return Ref("v", False, 0, "implicit discard", lenient)


def r_term(rnd: random.Random, name: str, lists: dict[str, list[str]]) -> Term:
    while True:
        t = Term(name)
        if rnd.random() > 0.15:
            for k, p in (("source-address", 0.4), ("destination-address", 0.35), ("address", 0.12)):
                if rnd.random() < p:
                    t.conds[k] = [Entry(x, rnd.random() < 0.25, rnd.random() < 0.07)
                                  for x in rnd.sample(PFX, rnd.randint(1, 3))]
            for k, p in (("source-prefix-list", 0.15), ("destination-prefix-list", 0.12), ("prefix-list", 0.06)):
                if lists and rnd.random() < p:
                    t.conds[k] = [Entry(x, rnd.random() < 0.2, rnd.random() < 0.05)
                                  for x in rnd.sample(sorted(lists), rnd.randint(1, min(2, len(lists))))]
            if rnd.random() < 0.6:
                t.conds["protocol"] = [Entry(x) for x in
                                       {rnd.choice(["tcp", "tcp", "udp", "udp", "icmp", "6", "17", "1", "ospf",
                                                    "gre", "esp"]) for _ in range(rnd.randint(1, 2))}]
            only_l4 = "protocol" in t.conds and all(PROTO[e.value] in ("tcp", "udp") for e in t.conds["protocol"])
            for k, p in (("destination-port", 0.6), ("source-port", 0.2), ("port", 0.15)):
                if rnd.random() < (p if only_l4 else 0.1):
                    vals = []
                    for _ in range(rnd.randint(1, 3)):
                        c = rnd.random()
                        vals.append(rnd.choice(sorted(PORT_NAMES)) if c < 0.35 else
                                    rnd.choice(T_PORT_RANGES) if c < 0.6 else rnd.choice(T_PORT_NUMBERS))
                    t.conds[k] = [Entry(v) for v in dict.fromkeys(vals)]
            for k in list(t.conds):
                if rnd.random() < 0.04:
                    t.off_kinds.add(k)
        c = rnd.random()
        t.action = ("accept" if c < 0.3 else "discard" if c < 0.5 else "reject" if c < 0.6 else
                    "reject tcp-reset" if c < 0.65 else "next term" if c < 0.77 else None)
        if rnd.random() < 0.3:
            t.mods.append(f"count c-{name}")
        if rnd.random() < 0.1:
            t.mods.append("log")
        if rnd.random() < 0.05:
            t.mods.append("syslog")
        if t.action is None and not t.mods:
            if t.conds and rnd.random() < 0.5:
                t.no_then = True
            else:
                t.mods.append(f"count c-{name}")
        if t.no_then and not t.effective():
            # a term with nothing in effect is tried in its own directed test (test_term_with_only_inactive_parts)
            t.no_then = False
            t.mods.append(f"count c-{name}")
        t.inactive = rnd.random() < 0.07
        # one prefix with two meanings in one direction is ambiguous: draw again
        ok = True
        for entries in Filter([t], lists).sides(t).values():
            seen: dict[ipaddress.IPv4Network, bool] = {}
            for net, exc in entries:
                if seen.setdefault(net, exc) != exc:
                    ok = False
        if ok:
            return t


def r_filter(rnd: random.Random) -> Filter:
    lists = {n: rnd.sample(PFX, rnd.randint(1, 3)) for n in ["PL-A", "PL-B", "PL-C"][:rnd.randint(0, 3)]}
    names = rnd.sample(["t1", "t2", "t3", "t4", "t5", "t6", "t7", "t8", "allow-ssh", "block-bad", "mgmt",
                        "rest", "dns-in", "deny-all"], rnd.randint(2, 8))
    return Filter([r_term(rnd, n, lists) for n in names], lists)


def render_braces(f: Filter, old: bool) -> str:
    out: list[str] = []
    for t in f.terms:
        out.append(("inactive: " if t.inactive else "") + f"term {t.name} {{")
        if t.conds:
            out.append("from {")
            for k in ORDER:
                if k not in t.conds:
                    continue
                pre = "inactive: " if k in t.off_kinds else ""
                es = t.conds[k]
                if k in SIDE:
                    out.append(f"{pre}{k} {{")
                    out += [("inactive: " if e.inactive else "") + e.value + (" except" if e.exc else "") + ";"
                            for e in es]
                    out.append("}")
                elif len(es) == 1:
                    out.append(f"{pre}{k} {es[0].value};")
                else:
                    out.append(f"{pre}{k} [ " + " ".join(e.value for e in es) + " ];")
            out.append("}")
        items = t.mods + ([t.action] if t.action else [])
        if not t.no_then:
            out.append(f"then {items[0]};" if len(items) == 1 else "then {\n" + "".join(f"{x};\n" for x in items) + "}")
        out.append("}")
    body = "\n".join(out)
    filters = "filter OTHER {\nterm o {\nthen accept;\n}\n}\nfilter F {\n" + body + "\n}\n"
    v6 = "family inet6 {\nfilter V6 {\nterm v {\nthen accept;\n}\n}\n}\n"
    fw = ("firewall {\n" + filters + v6 + "}\n") if old else ("firewall {\nfamily inet {\n" + filters + "}\n" + v6 + "}\n")
    pol = ""
    if f.lists:
        pol = "policy-options {\n" + "".join(
            f"prefix-list {n} {{\n" + "".join(f"{p};\n" for p in ps) + "}\n" for n, ps in f.lists.items()) + "}\n"
    return "system {\nhost-name lab1;\n}\n" + fw + pol


def render_set(f: Filter, old: bool) -> str:
    base = "set firewall filter" if old else "set firewall family inet filter"
    deact = base.replace("set ", "deactivate ", 1)
    out = ["set system host-name lab1", f"{base} OTHER term o then accept",
           "set firewall family inet6 filter V6 term v then accept"]
    late: list[str] = []
    for t in f.terms:
        p = f"{base} F term {t.name}"
        for k in ORDER:
            for e in t.conds.get(k, []):
                out.append(f"{p} from {k} {e.value}" + (" except" if e.exc else ""))
                if e.inactive:
                    late.append(f"{deact} F term {t.name} from {k} {e.value}")
            if k in t.off_kinds:
                late.append(f"{deact} F term {t.name} from {k}")
        if not t.no_then:
            out += [f"{p} then {x}" for x in t.mods + ([t.action] if t.action else [])]
        if t.inactive:
            late.append(f"{deact} F term {t.name}")
    for n, ps in f.lists.items():
        out += [f"set policy-options prefix-list {n} {x}" for x in ps]
    return "\n".join(out + late) + "\n"


def describe(f: Filter, text: str) -> str:
    return text if len(text) < 3000 else text[:3000] + "..."


def test_against_reference_evaluator(tmp_path: Path) -> None:
    rnd = random.Random(20261118)
    failures: list[str] = []
    counts = {"tcp/udp asked": 0, "tcp/udp answered": 0, "icmp asked": 0, "icmp answered": 0,
              "icmp refused (allowed)": 0, "icmp unsure refused": 0, "partial asked": 0, "partial answered": 0,
              "partial refused": 0, "completions checked": 0}
    for n in range(320):
        f = r_filter(rnd)
        old = rnd.random() < 0.2
        text = render_set(f, old) if rnd.random() < 0.4 else render_braces(f, old)
        a = acl(load(tmp_path, text), "F")
        assert a.name == "F" and a.kind == "filter", text
        assert list(a.lines) == [t.name for t in f.active()], text
        for _ in range(30):
            src, dst = rnd.choice(HOSTS), rnd.choice(HOSTS)
            proto = rnd.choices(["tcp", "udp", "icmp"], [0.4, 0.4, 0.2])[0]
            sport = dport = 0
            if proto != "icmp":
                sport, dport = rnd.choice(Q_PORTS), rnd.choice(Q_PORTS)
            want = reference(f, src, dst, proto, sport, dport)
            q = f"permits({src}, {dst}, port={dport}, protocol={proto!r}, src_port={sport})"
            counts["icmp asked" if proto == "icmp" else "tcp/udp asked"] += 1
            got = ask(a, src, dst, port=dport, protocol=proto, src_port=sport)
            if got == "ERR":
                if want.kind == "u":
                    counts["icmp unsure refused"] += 1
                elif proto == "icmp" and want.lenient:
                    counts["icmp refused (allowed)"] += 1
                else:
                    failures.append(f"{describe(f, text)}\n  {q}\n  code refused; reference "
                                    f"{want.permitted} {want.line} {want.number}")
                continue
            counts["icmp answered" if proto == "icmp" else "tcp/udp answered"] += 1
            if want.kind == "u":
                failures.append(f"{describe(f, text)}\n  {q}\n  code said {got}; must refuse at term {want.line}")
            elif got != (want.permitted, want.line, want.number):
                failures.append(f"{describe(f, text)}\n  {q}\n  code said {got}; reference "
                                f"{(want.permitted, want.line, want.number)}")
        # questions with a part left out: an answer must hold for every packet the question covers
        for _ in range(10):
            src, dst = rnd.choice(HOSTS), rnd.choice(HOSTS)
            c = rnd.random()
            if c < 0.4:
                proto, sport, dport = "ip", 0, 0
            else:
                proto = rnd.choice(["tcp", "udp"])
                sport, dport = rnd.choice(Q_PORTS), rnd.choice(Q_PORTS)
                if c < 0.7:
                    dport = 0
                elif c < 0.9:
                    sport = 0
                else:
                    sport = dport = 0
            counts["partial asked"] += 1
            got = ask(a, src, dst, port=dport, protocol=proto, src_port=sport)
            if got == "ERR":
                counts["partial refused"] += 1
                continue
            counts["partial answered"] += 1
            for _ in range(20):
                p = proto if proto != "ip" else rnd.choice(["tcp", "udp", "icmp"])
                sp = 0 if p == "icmp" else (sport or rnd.choice(Q_PORTS))
                dp = 0 if p == "icmp" else (dport or rnd.choice(Q_PORTS))
                want = reference(f, src, dst, p, sp, dp)
                counts["completions checked"] += 1
                if want.kind == "u" or (got[0], got[2]) != (want.permitted, want.number):  # type: ignore[index]
                    failures.append(f"{describe(f, text)}\n  partial permits({src}, {dst}, port={dport}, "
                                    f"protocol={proto!r}, src_port={sport}) -> code said {got}\n  but packet "
                                    f"{p} {sp}->{dp}: reference {want.kind} {want.permitted} {want.line} "
                                    f"{want.number}")
                    break
    print(counts)
    assert counts["tcp/udp answered"] >= 0.95 * counts["tcp/udp asked"], counts
    assert counts["tcp/udp asked"] + counts["icmp asked"] >= 9000
    assert counts["partial answered"] > 500, counts
    assert not failures, f"{len(failures)} disagreements, first ones:\n" + "\n\n".join(failures[:5])


def test_evaluator_self_check() -> None:
    """The evaluator itself on a few hand-made cases, so that agreement means something."""
    f = Filter([Term("a", {"source-address": [Entry("10.0.0.0/8"), Entry("10.1.0.0/16", exc=True)]},
                     action="discard"),
                Term("b", {"protocol": [Entry("tcp")], "port": [Entry("ssh")]}, action="next term"),
                Term("c", {}, mods=["count x"])], {})
    assert (r := reference(f, "10.2.0.9", "192.0.2.3", "tcp", 1, 2)).number == 1 and not r.permitted
    assert (r := reference(f, "10.1.2.5", "192.0.2.3", "tcp", 22, 2)).number == 3 and r.permitted
    assert reference(f, "10.1.2.5", "192.0.2.3", "icmp", 0, 0).lenient
    assert reference(f, "10.1.2.5", "192.0.2.3", "icmp", 0, 0).kind == "v"


def test_both_renderings_agree(tmp_path: Path) -> None:
    rnd = random.Random(7)
    for _ in range(40):
        f = r_filter(rnd)
        a1 = acl(load(tmp_path, render_braces(f, False)), "F")
        a2 = acl(load(tmp_path, render_set(f, rnd.random() < 0.5)), "F")
        assert list(a1.lines) == list(a2.lines)
        for _ in range(20):
            src, dst = rnd.choice(HOSTS), rnd.choice(HOSTS)
            proto = rnd.choice(["ip", "tcp", "udp", "icmp"])
            kw: dict[str, object] = {"protocol": proto}
            if proto in ("tcp", "udp"):
                kw.update(port=rnd.choice(Q_PORTS + [0]), src_port=rnd.choice(Q_PORTS + [0]))
            assert ask(a1, src, dst, **kw) == ask(a2, src, dst, **kw)


# ================================================================================================
# Directed tests, one group per bullet of the contract
# ================================================================================================

def term(name: str, frm: str = "", then: str = "then accept;") -> str:
    return f"term {name} {{ " + (f"from {{ {frm} }} " if frm else "") + then + " }"


# --- longest prefix and except -------------------------------------------------------------------

def test_except_is_the_longest_match(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-address { 10.0.0.0/8; 10.1.0.0/16 except; }"))
    assert ask(f, "10.1.2.5", "192.0.2.1") == (False, "implicit discard", 0)
    assert ask(f, "10.2.0.9", "192.0.2.1") == (True, "a", 1)


def test_except_less_specific_than_a_match(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-address { 10.0.0.0/8 except; 10.1.0.0/16; }", "then discard;")
            + term("b"))
    assert ask(f, "10.1.2.5", "192.0.2.1") == (False, "a", 1)
    assert ask(f, "10.2.0.9", "192.0.2.1") == (True, "b", 2)


def test_only_except_entries_never_match(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "destination-address { 10.1.0.0/16 except; }", "then discard;") + term("b"))
    assert ask(f, "192.0.2.1", "10.1.2.5") == (True, "b", 2)
    assert ask(f, "192.0.2.1", "10.2.0.9") == (True, "b", 2)


def test_everything_but(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-address { 0.0.0.0/0; 192.0.2.0/24 except; 192.0.2.8/29; }",
                           "then reject;"))
    assert ask(f, "198.51.100.1", "10.0.0.1") == (False, "a", 1)
    assert ask(f, "192.0.2.1", "10.0.0.1") == (False, "implicit discard", 0)
    assert ask(f, "192.0.2.9", "10.0.0.1") == (False, "a", 1)


def test_both_directions_must_match(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-address { 10.1.0.0/16; } destination-address { 192.0.2.0/24; }"))
    assert ask(f, "10.1.2.5", "192.0.2.1") == (True, "a", 1)
    assert ask(f, "10.1.2.5", "198.51.100.1")[2] == 0  # type: ignore[index]
    assert ask(f, "10.2.0.9", "192.0.2.1")[2] == 0  # type: ignore[index]


def test_address_either_side(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "address { 10.0.0.0/8; 10.1.0.0/16 except; }", "then discard;") + term("b"))
    assert ask(f, "10.2.0.9", "192.0.2.1") == (False, "a", 1)
    assert ask(f, "192.0.2.1", "10.2.0.9") == (False, "a", 1)
    assert ask(f, "10.1.2.5", "10.2.0.9") == (False, "a", 1)  # the destination holds
    assert ask(f, "10.1.2.5", "192.0.2.1") == (True, "b", 2)


# --- prefix lists ---------------------------------------------------------------------------------

PL = "policy-options {\n    prefix-list NETS {\n        10.0.0.0/8;\n        192.0.2.0/24;\n    }\n" \
     "    prefix-list EMPTY;\n}\n"


def test_prefix_list_found(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-prefix-list { NETS; }"), PL)
    assert ask(f, "192.0.2.4", "203.0.113.1") == (True, "a", 1)
    assert ask(f, "198.51.100.4", "203.0.113.1") == (False, "implicit discard", 0)
    g = one(tmp_path, term("a", "destination-prefix-list { NETS; }"), PL)
    assert ask(g, "203.0.113.1", "10.9.9.9") == (True, "a", 1)
    assert ask(g, "10.9.9.9", "203.0.113.1")[2] == 0  # type: ignore[index]


def test_prefix_list_either_side(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "prefix-list { NETS; }"), PL)
    assert ask(f, "203.0.113.1", "10.9.9.9") == (True, "a", 1)
    assert ask(f, "10.9.9.9", "203.0.113.1") == (True, "a", 1)
    assert ask(f, "203.0.113.1", "198.51.100.1")[2] == 0  # type: ignore[index]


def test_prefix_list_except(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-address { 0.0.0.0/0; } source-prefix-list { NETS except; }",
                           "then discard;") + term("b"), PL)
    assert ask(f, "10.1.2.5", "203.0.113.1") == (True, "b", 2)
    assert ask(f, "198.51.100.4", "203.0.113.1") == (False, "a", 1)


def test_prefix_list_joins_the_address_condition(tmp_path: Path) -> None:
    # one list per direction: the longest prefix wins across the address and the list
    f = one(tmp_path, term("a", "source-address { 10.1.0.0/16 except; } source-prefix-list { NETS; }",
                           "then discard;") + term("b"), PL)
    assert ask(f, "10.1.2.5", "203.0.113.1") == (True, "b", 2)
    assert ask(f, "10.2.0.9", "203.0.113.1") == (False, "a", 1)


def test_prefix_list_missing(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-prefix-list { NOPE; }"), PL)
    assert ask(f, "10.1.2.5", "203.0.113.1") == "ERR"
    g = one(tmp_path, term("z") + term("a", "source-prefix-list { NOPE; }"), PL)
    assert ask(g, "10.1.2.5", "203.0.113.1") == (True, "z", 1)


def test_prefix_list_empty(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-prefix-list { EMPTY; }", "then discard;") + term("b"), PL)
    assert ask(f, "10.1.2.5", "203.0.113.1") == "ERR"


def test_prefix_list_in_set_form(tmp_path: Path) -> None:
    text = ("set firewall family inet filter F term a from destination-prefix-list NETS except\n"
            "set firewall family inet filter F term a from destination-address 0.0.0.0/0\n"
            "set firewall family inet filter F term a then accept\n"
            "set policy-options prefix-list NETS 192.0.2.0/24\n")
    f = acl(load(tmp_path, text), "F")
    assert ask(f, "10.1.2.5", "192.0.2.1") == (False, "implicit discard", 0)
    assert ask(f, "10.1.2.5", "198.51.100.1") == (True, "a", 1)


# --- protocol and ports --------------------------------------------------------------------------

@pytest.mark.parametrize("word,proto", [("tcp", "tcp"), ("6", "tcp"), ("udp", "udp"), ("17", "udp"),
                                        ("icmp", "icmp"), ("1", "icmp")])
def test_protocol_names_and_numbers(tmp_path: Path, word: str, proto: str) -> None:
    f = one(tmp_path, term("a", f"protocol {word};"))
    for p in ("tcp", "udp", "icmp"):
        assert ask(f, "10.1.2.5", "192.0.2.1", protocol=p) == ((True, "a", 1) if p == proto
                                                               else (False, "implicit discard", 0))


@pytest.mark.parametrize("word", ["ospf", "gre", "esp"])
def test_other_protocols_never_match_tcp_udp_icmp(tmp_path: Path, word: str) -> None:
    f = one(tmp_path, term("a", f"protocol {word};") + term("b", "", "then discard;"))
    for p in ("tcp", "udp", "icmp"):
        assert ask(f, "10.1.2.5", "192.0.2.1", protocol=p) == (False, "b", 2)


def test_several_protocols_are_alternatives(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "protocol [ tcp udp ];"))
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="udp") == (True, "a", 1)
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="icmp") == (False, "implicit discard", 0)


@pytest.mark.parametrize("name,number", sorted(PORT_NAMES.items()))
def test_port_names(tmp_path: Path, name: str, number: int) -> None:
    f = one(tmp_path, term("a", f"protocol tcp; destination-port {name};"))
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="tcp", port=number, src_port=40000) == (True, "a", 1)
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="tcp", port=number + 1, src_port=40000)[2] == 0  # type: ignore[index]


def test_port_ranges_and_lists(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "protocol udp; destination-port [ 1024-65535 53 ];"))
    for p, ok in ((1023, False), (1024, True), (65535, True), (53, True), (54, False)):
        got = ask(f, "10.1.2.5", "192.0.2.1", protocol="udp", port=p, src_port=5)
        assert got == ((True, "a", 1) if ok else (False, "implicit discard", 0)), p


def test_source_port(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "protocol tcp; source-port 179;"))
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="tcp", port=40000, src_port=179) == (True, "a", 1)
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="tcp", port=179, src_port=40000)[2] == 0  # type: ignore[index]
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="tcp", port=179) == "ERR"


def test_port_either_side(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "protocol udp; port 53;", "then discard;") + term("b"))
    k = {"protocol": "udp"}
    assert ask(f, "10.1.2.5", "192.0.2.1", port=53, src_port=5000, **k) == (False, "a", 1)
    assert ask(f, "10.1.2.5", "192.0.2.1", port=5000, src_port=53, **k) == (False, "a", 1)
    assert ask(f, "10.1.2.5", "192.0.2.1", port=5000, src_port=6000, **k) == (True, "b", 2)
    assert ask(f, "10.1.2.5", "192.0.2.1", port=53, **k) == (False, "a", 1)  # one given port in the set
    assert ask(f, "10.1.2.5", "192.0.2.1", src_port=53, **k) == (False, "a", 1)
    assert ask(f, "10.1.2.5", "192.0.2.1", port=80, **k) == "ERR"  # the other side is not known
    assert ask(f, "10.1.2.5", "192.0.2.1", src_port=80, **k) == "ERR"


def test_unknown_port_name(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-address { 203.0.113.0/24; } protocol tcp; destination-port foo-bar;"))
    # these addresses cannot match the term: it is passed over, whatever its port says (DESIGN.md 64.2)
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="tcp", port=80, src_port=5) == (False, "implicit discard", 0)
    assert ask(f, "203.0.113.9", "192.0.2.1", protocol="tcp", port=80, src_port=5) == "ERR"
    g = one(tmp_path, term("z") + term("a", "protocol tcp; destination-port foo-bar;"))
    assert ask(g, "10.1.2.5", "192.0.2.1", protocol="tcp", port=80, src_port=5) == (True, "z", 1)


# --- the test never guesses ----------------------------------------------------------------------

def test_protocol_not_said(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-address { 10.1.0.0/16; } protocol tcp;") + term("b", "", "then discard;"))
    assert ask(f, "10.1.2.5", "192.0.2.1") == "ERR"
    assert ask(f, "10.2.0.9", "192.0.2.1") == (False, "b", 2)  # the addresses do not match


def test_port_not_said(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-address { 10.1.0.0/16; } protocol tcp; destination-port ssh;")
            + term("b", "", "then discard;"))
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="tcp") == "ERR"
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="tcp", src_port=5) == "ERR"
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="udp") == (False, "b", 2)  # the protocol does not match
    assert ask(f, "10.2.0.9", "192.0.2.1", protocol="tcp") == (False, "b", 2)


def test_port_term_and_icmp_or_ip_question(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "destination-port 22;") + term("b", "", "then discard;"))
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="icmp") == "ERR"
    assert ask(f, "10.1.2.5", "192.0.2.1") == "ERR"


# --- what the test does not understand -----------------------------------------------------------

UNKNOWN_FROM = ["tcp-established;", 'tcp-flags "syn & !ack";', "tcp-initial;", "icmp-type echo-request;",
                "icmp-code 0;", "dscp ef;", "is-fragment;", "first-fragment;", "fragment-offset 0;",
                "packet-length 100;", "ttl 1;", "interface ge-0/0/0.0;", "source-port-except 22;",
                "destination-port-except 22;", "protocol-except tcp;"]
UNKNOWN_THEN = ["policer P1;", "forwarding-class expedited-forwarding;", "loss-priority high;", "sample;",
                "routing-instance R1;"]


@pytest.mark.parametrize("cond", UNKNOWN_FROM)
def test_unknown_condition(tmp_path: Path, cond: str) -> None:
    f = one(tmp_path, term("x", f"source-address {{ 203.0.113.0/24; }} {cond}") + term("b"))
    # addresses that cannot match the term: it is passed over, whatever its condition (DESIGN.md 64.2)
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="tcp", port=80, src_port=5) == (True, "b", 2)
    assert ask(f, "203.0.113.5", "192.0.2.1", protocol="tcp", port=80, src_port=5) == "ERR"
    g = one(tmp_path, term("a", "source-address { 10.0.0.0/8; }") + term("x", cond))
    assert ask(g, "10.1.2.5", "192.0.2.1", protocol="tcp", port=80, src_port=5) == (True, "a", 1)
    assert ask(g, "203.0.113.5", "192.0.2.1", protocol="tcp", port=80, src_port=5) == "ERR"


@pytest.mark.parametrize("action", UNKNOWN_THEN)
def test_unknown_action(tmp_path: Path, action: str) -> None:
    then = f"then {{ {action} accept; }}"
    f = one(tmp_path, term("x", "source-address { 203.0.113.0/24; }", then))
    assert ask(f, "203.0.113.5", "192.0.2.1", protocol="udp", port=53, src_port=5) == "ERR"
    g = one(tmp_path, term("a") + term("x", "", then))
    assert ask(g, "203.0.113.5", "192.0.2.1", protocol="udp", port=53, src_port=5) == (True, "a", 1)


def test_filter_called_from_a_term(tmp_path: Path) -> None:
    text = fil(term("a", "", "filter OTHER;") + term("b"), name="F").replace(
        "        filter F {", "        filter OTHER {\n" + term("o") + "\n        }\n        filter F {")
    f = acl(load(tmp_path, text), "F")
    assert ask(f, "10.1.2.5", "192.0.2.1") == "ERR"
    g = acl(load(tmp_path, text.replace("term a {", "term z { then discard; }\nterm a {")), "F")
    assert ask(g, "10.1.2.5", "192.0.2.1") == (False, "z", 1)


# --- actions ------------------------------------------------------------------------------------

@pytest.mark.parametrize("then", ["then reject;", "then reject tcp-reset;", "then reject administratively-prohibited;",
                                  "then { count c1; reject tcp-reset; }", "then discard;",
                                  "then { log; syslog; discard; }"])
def test_actions_that_stop_traffic(tmp_path: Path, then: str) -> None:
    f = one(tmp_path, term("r", "", then) + term("b"))
    assert ask(f, "10.1.2.5", "192.0.2.1") == (False, "r", 1)


@pytest.mark.parametrize("then", ["then accept;", "then { count c1; accept; }", "then count c1;", "then log;",
                                  "then { count c1; log; }", "then syslog;", ""])
def test_actions_that_pass(tmp_path: Path, then: str) -> None:
    frm = "source-address { 10.0.0.0/8; }"
    body = (f"term p {{ from {{ {frm} }} {then} }}") + term("b", "", "then discard;")
    f = one(tmp_path, body)
    assert ask(f, "10.1.2.5", "192.0.2.1") == (True, "p", 1)
    assert ask(f, "192.0.2.5", "192.0.2.1") == (False, "b", 2)


def test_next_term(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-address { 10.0.0.0/8; }", "then { count c1; next term; }")
            + term("b", "source-address { 10.1.0.0/16; }", "then discard;") + term("c"))
    assert ask(f, "10.1.2.5", "192.0.2.1") == (False, "b", 2)
    assert ask(f, "10.2.0.9", "192.0.2.1") == (True, "c", 3)
    g = one(tmp_path, term("a", "", "then next term;"))
    assert ask(g, "10.1.2.5", "192.0.2.1") == (False, "implicit discard", 0)


def test_term_without_from_matches_everything(tmp_path: Path) -> None:
    f = one(tmp_path, term("all", "", "then discard;") + term("b"))
    for p in ("ip", "icmp"):
        assert ask(f, "10.1.2.5", "192.0.2.1", protocol=p) == (False, "all", 1)
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="tcp") == (False, "all", 1)


def test_empty_filter_part_and_implicit_discard(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "source-address { 192.0.2.0/24; }"))
    v = f.permits(IP("10.1.2.5"), IP("198.51.100.1"))  # type: ignore[attr-defined]
    assert not v and v.line == "implicit discard" and v.number == 0


# --- inactive, groups, old form, both forms ------------------------------------------------------

def test_inactive_term(tmp_path: Path) -> None:
    f = one(tmp_path, "inactive: " + term("a", "", "then discard;") + "\n" + term("b"))
    assert list(f.lines) == ["b"]  # type: ignore[attr-defined]
    assert ask(f, "10.1.2.5", "192.0.2.1") == (True, "b", 1)


def test_term_with_only_inactive_parts(tmp_path: Path) -> None:
    # the condition is left out, the term stays: no condition and no action, so it accepts everything
    f = one(tmp_path, "term a { from { inactive: source-address { 10.0.0.0/8; } } }\n" + term("b", "", "then discard;"))
    assert list(f.lines) == ["a", "b"]  # type: ignore[attr-defined]
    assert ask(f, "10.1.2.5", "192.0.2.1") == (True, "a", 1)


def test_inactive_term_set_form(tmp_path: Path) -> None:
    text = ("set firewall family inet filter F term a then discard\n"
            "set firewall family inet filter F term b then accept\n"
            "deactivate firewall family inet filter F term a\n")
    f = acl(load(tmp_path, text), "F")
    assert list(f.lines) == ["b"]
    assert ask(f, "10.1.2.5", "192.0.2.1") == (True, "b", 1)


def test_inactive_condition(tmp_path: Path) -> None:
    f = one(tmp_path, term("a", "inactive: source-address { 192.0.2.0/24; } protocol udp;", "then discard;")
            + term("b"))
    assert ask(f, "10.1.2.5", "198.51.100.1", protocol="udp") == (False, "a", 1)
    g = one(tmp_path, term("a", "source-address { 192.0.2.0/24; inactive: 10.0.0.0/8; }", "then discard;")
            + term("b"))
    assert ask(g, "10.1.2.5", "198.51.100.1") == (True, "b", 2)
    h = one(tmp_path, term("a", "inactive: tcp-established;", "then discard;") + term("b"))
    assert ask(h, "10.1.2.5", "198.51.100.1") == (False, "a", 1)


def test_groups_are_not_read(tmp_path: Path) -> None:
    grp = "groups {\n    G {\n        firewall {\n            family inet {\n                filter F {\n" \
          "                    term g { then accept; }\n                }\n            }\n        }\n    }\n}\n"
    f = acl(load(tmp_path, grp + fil(term("b", "", "then discard;"))), "F")
    assert list(f.lines) == ["b"]
    assert ask(f, "10.1.2.5", "192.0.2.1") == (False, "b", 1)
    with pytest.raises(ValueError):
        acl(load(tmp_path, grp + fil(term("b"), name="OTHER")), "F")


def test_old_form(tmp_path: Path) -> None:
    text = "firewall {\n    filter F {\n" + term("a", "source-address { 10.0.0.0/8; }") + "\n" \
           + term("b", "", "then discard;") + "\n    }\n}\n"
    f = acl(load(tmp_path, text), "F")
    assert ask(f, "10.1.2.5", "192.0.2.1") == (True, "a", 1)
    assert ask(f, "192.0.2.2", "192.0.2.1") == (False, "b", 2)
    g = acl(load(tmp_path, "set firewall filter F term a then reject\n"), "F")
    assert ask(g, "10.1.2.5", "192.0.2.1") == (False, "a", 1)


def test_braces_and_set_give_the_same_answers(tmp_path: Path) -> None:
    braces = fil(term("a", "source-address { 10.0.0.0/8; 10.1.0.0/16 except; } protocol tcp; "
                           "destination-port [ ssh 8080 ];", "then { count c1; accept; }")
                 + term("b", "", "then reject tcp-reset;"))
    sets = ("set firewall family inet filter F term a from source-address 10.0.0.0/8\n"
            "set firewall family inet filter F term a from source-address 10.1.0.0/16 except\n"
            "set firewall family inet filter F term a from protocol tcp\n"
            "set firewall family inet filter F term a from destination-port ssh\n"
            "set firewall family inet filter F term a from destination-port 8080\n"
            "set firewall family inet filter F term a then count c1\n"
            "set firewall family inet filter F term a then accept\n"
            "set firewall family inet filter F term b then reject tcp-reset\n")
    f, g = acl(load(tmp_path, braces), "F"), acl(load(tmp_path, sets), "F")
    assert list(f.lines) == list(g.lines) == ["a", "b"]
    for src in HOSTS:
        for p in (22, 8080, 80):
            kw: dict[str, object] = {"protocol": "tcp", "port": p, "src_port": 999}
            assert ask(f, src, "192.0.2.1", **kw) == ask(g, src, "192.0.2.1", **kw)
    assert ask(f, "10.2.0.9", "192.0.2.1", protocol="tcp", port=22, src_port=9) == (True, "a", 1)
    assert ask(f, "10.1.2.5", "192.0.2.1", protocol="tcp", port=22, src_port=9) == (False, "b", 2)


# --- finding the filter, and the questions themselves --------------------------------------------

def test_names_and_lines(tmp_path: Path) -> None:
    f = one(tmp_path, term("first") + term("second") + term("third"))
    assert f.name == "F" and f.kind == "filter"  # type: ignore[attr-defined]
    assert list(f.lines) == ["first", "second", "third"]  # type: ignore[attr-defined]


def test_missing_filter_lists_the_ones_found(tmp_path: Path) -> None:
    c = load(tmp_path, fil(term("a"), name="EDGE-IN") + "firewall {\n    filter OLD-ONE {\n"
             + term("b") + "\n    }\n}\n")
    with pytest.raises(ValueError) as e:
        acl(c, "NOPE")
    assert "EDGE-IN" in str(e.value) and "OLD-ONE" in str(e.value)


def test_inet6_filter_read(tmp_path: Path) -> None:
    c = load(tmp_path, "firewall {\n    family inet6 {\n        filter V6 {\n" + term("a")
             + "\n        }\n    }\n}\n")
    f = acl(c, "V6")
    assert (repr(f), f.kind, list(f.lines)) == ("Acl(V6, filter6, 1 terms)", "filter6", ["a"])


@pytest.mark.parametrize("kw", [{"port": 80}, {"src_port": 80}, {"port": 80, "protocol": "icmp"},
                                {"src_port": 5, "protocol": "icmp"}, {"protocol": "gre"}])
def test_bad_questions(tmp_path: Path, kw: dict[str, object]) -> None:
    f = one(tmp_path, term("a"))
    with pytest.raises(ValueError):
        f.permits(IP("10.1.2.5"), IP("192.0.2.1"), **kw)  # type: ignore[attr-defined]


def test_ipv6_question_refused(tmp_path: Path) -> None:
    f = one(tmp_path, term("a"))
    with pytest.raises(ValueError):
        f.permits(IP("2001:db8::1"), IP("192.0.2.1"))  # type: ignore[attr-defined]
    with pytest.raises(ValueError):
        f.permits(IP("192.0.2.1"), IP("2001:db8::1"))  # type: ignore[attr-defined]


# --- the filter of a real switch ------------------------------------------------------------------

def test_real_filter_mgmt_in() -> None:
    f = acl(load_config(str(_REAL), platform="junos"), "mgmt-in")
    assert f.name == "mgmt-in" and f.kind == "filter"
    assert list(f.lines) == ["ssh", "icmp", "rest"]
    assert ask(f, "192.0.2.10", "10.0.0.1", protocol="tcp", port=22, src_port=50000) == (True, "ssh", 1)
    assert ask(f, "192.0.2.10", "10.0.0.1", protocol="tcp", port=22) == (True, "ssh", 1)
    assert ask(f, "198.51.100.1", "10.0.0.1", protocol="tcp", port=22, src_port=50000) == (False, "rest", 3)
    assert ask(f, "198.51.100.1", "10.0.0.1", protocol="icmp") == (True, "icmp", 2)
    assert ask(f, "192.0.2.10", "10.0.0.1", protocol="icmp") == (True, "icmp", 2)
    assert ask(f, "192.0.2.10", "10.0.0.1", protocol="udp", port=22, src_port=5) == (False, "rest", 3)
    assert ask(f, "192.0.2.10", "10.0.0.1", protocol="tcp", port=443, src_port=5) == (False, "rest", 3)
    assert ask(f, "192.0.2.10", "10.0.0.1") == "ERR"
    assert ask(f, "198.51.100.1", "10.0.0.1") == "ERR"  # term icmp tests the protocol
    assert ask(f, "192.0.2.10", "10.0.0.1", protocol="tcp") == "ERR"
