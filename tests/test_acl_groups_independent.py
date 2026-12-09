"""Independent tests of object groups on IOS and IOS-XE in the access-list test (DESIGN.md 90.50).

Written from the contract (90.50, with 90.8), the pages and tests/test_acl.py only. The writer never
read bogolang/acl.py. The builder never edits this file: a disagreement goes to the orchestrator.

Three parts:
- the golden capture of 0.2.0 (9.5, F3): tests/acl_golden/ios_groups.json, made once from the code
  at 186a778 by _make_golden() below, never made again;
- the second evaluator (10.3): a model of groups and lines, ref() written from sections 2.2 and 4 to
  7, a seeded generator, and the comparison with the real test;
- the numbered cases T1 to T70 (10.2) and the hand pins against the maker's syntax (10.3.7).

Text only: no device, no network, no subprocess.
"""
from __future__ import annotations

import functools
import ipaddress
import json
import random
from pathlib import Path
from typing import Any

import pytest

from bogolang.acl import Acl, AclError, acl
from bogolang.device import Config, Device
from bogolang.net import IP

HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "acl_golden" / "ios_groups.json"
SAMPLE = HERE / "acl_real" / "ios-sample.cfg"

# Today's two object-group sentences (2.1), the words that stand before {line}.
S1_HEAD = "The access-list test does not understand 'object-group' in this line: "
S2_HEAD = "The access-list test does not know the protocol 'object-group' in this line: "


# ============================================================== helpers for the real test

def cfg(text: str) -> Config:
    return Config(Device(name="r1", ip=IP("192.0.2.1"), platform="iosxe"), text, "")


def grp(kind: str, name: str, *members: str) -> str:
    return f"object-group {kind} {name}\n" + "".join(f" {m}\n" for m in members)


def conf(groups: str, *lines: str, name: str = "T", kind: str = "extended", extra: str = "") -> Config:
    body = "".join(f" {x}\n" for x in lines)
    return cfg(f"hostname r1\n!\n{groups}ip access-list {kind} {name}\n{body}!\n{extra}end\n")


def outcome(c: Config, name: str, src: str, dst: str, port: int = 0, protocol: str = "ip", src_port: int = 0) -> list[Any]:
    """The outcome in the golden form: ["answer", permitted, number, line], ["AclError", text] or
    ["ValueError", text]."""
    try:
        v = acl(c, name).permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port)
    except AclError as e:
        assert type(e) is AclError
        return ["AclError", str(e)]
    except ValueError as e:
        return ["ValueError", str(e)]
    return ["answer", bool(v.permitted), int(v.number), str(v.line)]


def say(c: Config, src: str, dst: str, port: int = 0, protocol: str = "ip", src_port: int = 0, name: str = "T") -> str:
    """str() of the verdict, or the text of the AclError (its type checked to be AclError exactly)."""
    o = outcome(c, name, src, dst, port, protocol, src_port)
    if o[0] == "answer":
        return str(acl(c, name).permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port))
    assert o[0] == "AclError", o
    return str(o[1])


def line1(line: str) -> str:
    return f"permitted by line 1: {line}"


DENY = "denied: implicit deny"
NET_LINE = "permit ip object-group N any"
SVC_LINE = "permit object-group SV any any"


def net_list(groups: str, src: str, line: str = NET_LINE) -> str:
    """Network list N of 10.2: one line, asked protocol="ip" from src to 198.51.100.5."""
    return say(conf(groups, line), src, "198.51.100.5")


def svc_list(groups: str, port: int = 0, protocol: str = "ip", src_port: int = 0, line: str = SVC_LINE) -> str:
    """Service list SV of 10.2: one line, asked from 192.0.2.5 to 198.51.100.5."""
    return say(conf(groups, line), "192.0.2.5", "198.51.100.5", port, protocol, src_port)


# ============================================================== the sentences of section 7

def hint(other: str | None) -> str:
    return "" if other is None else f" A group '{other}' exists: names are compared letter for letter."


def e1(g: str, line: str, other: str | None = None) -> str:
    return f"The access-list test cannot find the object group '{g}' named in this line: {line}" + hint(other)


def e1n(g: str, p: str, line: str, other: str | None = None) -> str:
    return f"The access-list test cannot find the object group '{g}', named in the group '{p}', in this line: {line}" + hint(other)


def e2(g: str, line: str) -> str:
    return f"The object group '{g}' holds no member, so the access-list test cannot say what this line matches: {line}"


def e3(member: str, g: str, line: str) -> str:
    return f"The access-list test does not understand '{member}' in the object group '{g}' of this line: {line}"


def e4(g: str, path: list[str], line: str) -> str:
    return f"The object group '{g}' holds itself ({' > '.join(path)}), so the access-list test cannot read this line: {line}"


def e5(g: str, kind: str, need: str, line: str) -> str:
    return f"The object group '{g}' is a {kind} group, where this line needs a {need} group: {line}"


def e5b(p: str, kind: str, g: str, line: str) -> str:
    return f"The object group '{p}' holds the {kind} group '{g}': a group holds only groups of its own kind. Line: {line}"


def e5c(kind: str, g: str, line: str) -> str:
    return f"The access-list test does not know object groups of kind '{kind}' ('{g}') in this line: {line}"


def e6(g: str, n: int, line: str) -> str:
    return (f"The object group '{g}' is written {n} times in the configuration, so the access-list test cannot be sure "
            f"what it holds. Line: {line}")


def e7(g: str, member: str, line: str) -> str:
    return f"The object group '{g}' holds the IPv6 member '{member}'. The access-list test reads IPv4 lists only. Line: {line}"


def e8(word: str, line: str) -> str:
    return f"The access-list test does not understand '{word}' in this line: {line}"


def e9(g: str, member: str, line: str) -> str:
    return (f"The object group '{g}' holds the address '{member}' with no mask and no word host. The access-list test "
            f"does not know how the device reads it. Line: {line}")


def e10(g: str, line: str) -> str:
    return (f"The object group '{g}' holds the protocol number 0. The access-list test does not know what the device "
            f"makes of it. Line: {line}")


def u1(line: str, name: str, g: str, member: str) -> str:
    return (f"Line {line!r} of {name} decides by protocol, through the object group '{g}' (its member '{member}'). "
            f"Say which protocol you mean, for example protocol=\"tcp\", port=443.")


def u2(line: str, name: str, g: str, which: str) -> str:
    return f"Line {line!r} of {name} decides by port, through the object group '{g}'. Give {which}=... to the test."


def u3(line: str, name: str, icmp: str, g: str) -> str:
    return (f"Line {line!r} of {name} decides only ICMP of kind '{icmp}', through the object group '{g}'. "
            f"The test cannot say which kind of ICMP you mean.")


# ============================================================== the model (10.3.1)
#
# Everything is a JSON-friendly list, so that the golden file can carry the model of each
# configuration beside its text.
#
# Address of a line: ["any"], ["host", n], ["wc", base, wc], ["og", name].
# Port test: [op, [[word, value or None], ...]]  (None: a port name the test does not know).
# Plain line: ["plain", action, proto, src, sport, dst, dport, icmp_words, end_words].
# Service-group line: ["svc", action, svname, src, mid_words, dst, end_words].
# Head of a group: [name, kind, members, extra_head_words].
# Network member: ["host", n], ["net", base, length, style], ["range", lo, hi], ["any"], ["group", name],
#   ["desc", text], ["bad", text], ["v6", text], ["lone", text].
# Service member: ["ports", proto, src_test, dst_test], ["ip"], ["icmp", kind or None], ["other", word],
#   ["zero"], ["group", name], ["desc", text], ["bad", text].

PORT_NAMES = {"www": 80, "domain": 53, "isakmp": 500, "non500-isakmp": 4500, "bootpc": 68, "bootps": 67}


def ip(n: int) -> str:
    return str(ipaddress.IPv4Address(n))


def n_(a: str) -> int:
    return int(ipaddress.IPv4Address(a))


def mask(length: int) -> int:
    return (0xFFFFFFFF << (32 - length)) & 0xFFFFFFFF if length else 0


def ptest_text(t: list[Any]) -> str:
    return t[0] + " " + " ".join(w for w, _ in t[1])


def addr_text(a: list[Any]) -> str:
    if a[0] == "any":
        return "any"
    if a[0] == "host":
        return f"host {ip(a[1])}"
    if a[0] == "wc":
        return f"{ip(a[1])} {ip(a[2])}"
    return f"object-group {a[1]}"


def member_text(m: list[Any]) -> str:
    k = m[0]
    if k == "host":
        return f"host {ip(m[1])}"
    if k == "net":
        if m[3] == "mask":
            return f"{ip(m[1])} {ip(mask(m[2]))}"
        if m[3] == "slash":
            return f"{ip(m[1])} /{m[2]}"
        return f"{ip(m[1])}/{m[2]}"
    if k == "range":
        return f"range {ip(m[1])} {ip(m[2])}"
    if k == "group":
        return f"group-object {m[1]}"
    if k == "desc":
        return f"description {m[1]}"
    if k in ("bad", "v6", "lone", "other"):
        return str(m[1])
    if k == "ports":
        words = [m[1]]
        if m[2]:
            words += ["source", ptest_text(m[2])]
        if m[3]:
            words.append(ptest_text(m[3]))
        return " ".join(words)
    if k == "icmp":
        return "icmp" if m[1] is None else f"icmp {m[1]}"
    if k == "zero":
        return "0"
    return k  # "any", "ip"


def line_text(x: list[Any]) -> str:
    if x[0] == "plain":
        _, action, proto, src, sp, dst, dp, icmp, end = x
        words = [action, proto, addr_text(src)] + ([ptest_text(sp)] if sp else []) + [addr_text(dst)]
        words += ([ptest_text(dp)] if dp else []) + list(icmp) + list(end)
    else:
        _, action, sv, src, mid, dst, end = x
        words = [action, "object-group", sv, addr_text(src)] + list(mid) + [addr_text(dst)] + list(end)
    return " ".join(words)


def head_text(h: list[Any]) -> str:
    return " ".join(["object-group", h[1], h[0]] + list(h[3]))


def render(model: dict[str, Any], style: dict[str, Any]) -> tuple[str, str]:
    """The configuration text and the name of the list."""
    groups = "".join(head_text(h) + "\n" + "".join(f" {member_text(m)}\n" for m in h[2]) for h in model["groups"])
    lines = [line_text(x) for x in model["lines"]]
    if style["form"] == "num":
        name = str(style["number"])
        lst = "".join(f"access-list {name} {x}\n" for x in lines)
    else:
        name = "T"
        if style["form"] == "seq":
            body = "".join(f" {10 * i} {x}\n" for i, x in enumerate(lines, 1))
        else:
            body = "".join(f" {x}\n" for x in lines)
        lst = f"ip access-list extended T\n{body}"
    if style["groups_after"]:
        text = f"hostname r1\n!\n{lst}!\n{groups}!\nend\n"
    else:
        text = f"hostname r1\n!\n{groups}!\n{lst}!\nend\n"
    return text, name


# ============================================================== the evaluator (10.3.2)

class Refuse(Exception):
    def __init__(self, code: str, sentence: str | None = None) -> None:
        super().__init__(code)
        self.code, self.sentence = code, sentence


def heads_of(model: dict[str, Any], name: str) -> list[list[Any]]:
    return [h for h in model["groups"] if h[0] == name]


def other_name(model: dict[str, Any], name: str) -> str | None:
    for h in model["groups"]:
        if h[0].lower() == name.lower():
            return str(h[0])
    return None


def check_body(model: dict[str, Any], head: list[Any], path: list[str], line: str) -> None:
    """Steps 5 to 7 of 6.3 for one head."""
    name, kind, members, extra = head
    if extra:
        raise Refuse("E3", e3(head_text(head), name, line))
    real = [m for m in members if m[0] != "desc"]
    if not real:
        raise Refuse("E2", e2(name, line))
    for m in real:
        if m[0] == "group":
            child = m[1]
            ch = heads_of(model, child)
            if not ch:
                raise Refuse("E1", e1n(child, name, line, other_name(model, child)))
            if child in path:
                start = path.index(child)
                raise Refuse("E4", e4(child, path[start:] + [child], line))
            if len(ch) > 1:
                raise Refuse("E6", e6(child, len(ch), line))
            if ch[0][1] != kind:
                raise Refuse("E5", e5b(name, ch[0][1], child, line))
            check_body(model, ch[0], path + [child], line)
        elif kind == "network":
            if m[0] == "v6":
                raise Refuse("E7", e7(name, member_text(m), line))
            if m[0] == "lone":
                raise Refuse("E9", e9(name, member_text(m), line))
            if m[0] not in ("host", "net", "range", "any"):
                raise Refuse("E3", e3(member_text(m), name, line))
        else:
            if m[0] == "zero":
                raise Refuse("E10", e10(name, line))
            if m[0] not in ("ports", "ip", "icmp", "other"):
                raise Refuse("E3", e3(member_text(m), name, line))


def check_group(model: dict[str, Any], name: str, need: str, line: str) -> list[Any]:
    """6.3, for a group named in a position of a line. Returns its head."""
    hs = heads_of(model, name)
    if not hs:
        raise Refuse("E1", e1(name, line, other_name(model, name)))
    if len(hs) > 1:
        raise Refuse("E6", e6(name, len(hs), line))
    kind = hs[0][1]
    if kind not in ("network", "service"):
        raise Refuse("E5", e5c(kind, name, line))
    if kind != need:
        raise Refuse("E5", e5(name, kind, need, line))
    check_body(model, hs[0], [name], line)
    return hs[0]


def walk(model: dict[str, Any], name: str) -> list[tuple[str, list[Any]]]:
    """The members of a checked group, nested groups expanded where they stand, each with the group
    that holds it directly."""
    out: list[tuple[str, list[Any]]] = []
    for m in heads_of(model, name)[0][2]:
        if m[0] == "desc":
            continue
        if m[0] == "group":
            out += walk(model, m[1])
        else:
            out.append((name, m))
    return out


def in_member(m: list[Any], a: int) -> bool:
    k = m[0]
    if k == "host":
        return a == m[1]
    if k == "net":
        return (a & mask(m[2])) == (m[1] & mask(m[2]))
    if k == "range":
        return m[1] <= a <= m[2]
    return k == "any"


def addr_match(model: dict[str, Any], x: list[Any], a: int) -> bool:
    if x[0] == "any":
        return True
    if x[0] == "host":
        return a == x[1]
    if x[0] == "wc":
        return (a & ~x[2] & 0xFFFFFFFF) == (x[1] & ~x[2] & 0xFFFFFFFF)
    return any(in_member(m, a) for _, m in walk(model, x[1]))


def port_ok(t: list[Any], p: int) -> bool:
    op, vals = t[0], [v for _, v in t[1]]
    if op == "eq":
        return p in vals
    if op == "neq":
        return p != vals[0]
    if op == "lt":
        return p < vals[0]
    if op == "gt":
        return p > vals[0]
    return vals[0] <= p <= vals[1]


NUMBERS = {"1": "icmp", "6": "tcp", "17": "udp"}
END_WORDS = ("log", "log-input")


def end_fault(end: list[str]) -> str | None:
    """O11: the first word that is not log, log-input or a tag after one of them."""
    i = 0
    while i < len(end):
        if end[i] not in END_WORDS:
            return end[i]
        i += 1
        # a tag: one word that is not a meaningful word and not log or log-input (generated tags: MYTAG)
        if i < len(end) and end[i] not in END_WORDS and end[i] == "MYTAG":
            i += 1
    return None


def carries(m: list[Any]) -> set[str]:
    k = m[0]
    if k == "ip":
        return {"tcp", "udp", "icmp"}
    if k == "ports":
        return {"tcp", "udp"} if m[1] == "tcp-udp" else {m[1]}
    if k == "icmp":
        return {"icmp"}
    if k == "other":
        w = NUMBERS.get(m[1], m[1])
        return {w} & {"tcp", "udp", "icmp"}
    return set()


def judge_member(m: list[Any], q: tuple[int, int, int, str, int]) -> tuple[str, Any]:
    """6.6: ("yes"|"no"|"U1"|"U2"|"U3", detail)."""
    _, _, port, proto, sport = q
    if m[0] == "ip":
        return "yes", None
    if proto == "ip":
        return "U1", None
    if proto not in carries(m):
        return "no", None
    if m[0] == "ports":
        for t, p in ((m[2], sport), (m[3], port)):
            if t and p != 0 and not port_ok(t, p):
                return "no", None
        for t, p, which in ((m[2], sport, "src_port"), (m[3], port, "port")):
            if t and p == 0:
                return "U2", which
        return "yes", None
    if m[0] == "icmp" and m[1] is not None:
        return "U3", m[1]
    return "yes", None


def ref(model: dict[str, Any], name: str, q: tuple[int, int, int, str, int]) -> tuple[tuple[Any, ...], bool]:
    """The second evaluator. Returns (("answer", permitted, number) or ("refuse", code, sentence), touched),
    touched being True when a line with a group was read past its pass-over (O3 or S3)."""
    touched = False
    src, dst, port, proto, sport = q
    for i, x in enumerate(model["lines"], 1):
        line = line_text(x)
        try:
            if x[0] == "plain":
                _, action, lp, s, sp, d, dp, icmp, end = x
                lp = NUMBERS.get(lp, lp)
                if proto != "ip" and lp != "ip" and lp != proto:  # O3
                    continue
                if s[0] == "og" or d[0] == "og":
                    touched = True
                if s[0] == "og":
                    check_group(model, s[1], "network", line)  # O4
                if d[0] == "og":
                    check_group(model, d[1], "network", line)  # O6
                if not (addr_match(model, s, src) and addr_match(model, d, dst)):  # O9
                    continue
                for t in (sp, dp):  # O10
                    if t and any(v is None for _, v in t[1]):
                        raise Refuse("OLD")
                if end_fault(end) is not None:  # O11
                    raise Refuse("OLD")
                if proto == "ip" and lp != "ip":  # O12
                    raise Refuse("OLD")
                if icmp:  # O13
                    raise Refuse("OLD")
                passed = False
                for t, p in ((sp, sport), (dp, port)):  # O14, the source test first
                    if t:
                        if p == 0:
                            raise Refuse("OLD")
                        if not port_ok(t, p):
                            passed = True
                            break
                if passed:
                    continue
                return ("answer", action == "permit", i), touched  # O15
            _, action, sv, s, mid, d, end = x
            check_group(model, sv, "service", line)  # S2
            members = walk(model, sv)
            if proto != "ip" and not any(proto in carries(m) for _, m in members):  # S3
                continue
            touched = True
            if s[0] == "og":
                check_group(model, s[1], "network", line)  # S4
            if mid:
                raise Refuse("E8", e8(mid[0], line))  # S5
            if d[0] == "og":
                check_group(model, d[1], "network", line)
            if not (addr_match(model, s, src) and addr_match(model, d, dst)):  # S7
                continue
            word = end_fault(end)
            if word is not None:
                raise Refuse("E8", e8(word, line))  # S8
            results = [(g, m, judge_member(m, q)) for g, m in members]  # S9
            if any(r[0] == "yes" for _, _, r in results):
                return ("answer", action == "permit", i), touched
            if all(r[0] == "no" for _, _, r in results):
                continue
            g, m, (code, detail) = next(t for t in results if t[2][0] != "no")
            if code == "U1":
                raise Refuse("U1", u1(line, name, g, member_text(m)))
            if code == "U2":
                raise Refuse("U2", u2(line, name, g, detail))
            raise Refuse("U3", u3(line, name, detail, g))
        except Refuse as r:
            return ("refuse", r.code, r.sentence), touched
    return ("answer", False, 0), touched


def agrees(want: tuple[Any, ...], got: list[Any], model: dict[str, Any]) -> bool:
    if want[0] == "answer":
        if got[0] != "answer" or got[1] != want[1] or got[2] != want[2]:
            return False
        return got[3] == ("implicit deny" if want[2] == 0 else line_text(model["lines"][want[2] - 1]))
    if got[0] != "AclError":
        return False
    return want[1] == "OLD" or got[1] == want[2]


# ============================================================== the generator (10.3.3)

BASES = [n_("192.0.2.0"), n_("198.51.100.0")]
WILDCARDS = ["0.0.0.255", "0.0.0.127", "0.0.0.63", "0.0.0.15", "0.0.0.3", "0.0.0.0", "0.0.0.254"]
PORT_POOL = [0, 0, 0, 22, 53, 67, 68, 79, 80, 81, 443, 500, 1023, 1024, 1025, 4500, 5060, 32768, 65535]
T32_BAD = ["host server1", "192.0.2.0 0.0.0.255", "192.0.2.1 255.255.255.0", "192.0.2.0 255.0.255.0",
           "range 192.0.2.9 192.0.2.1", "192.0.2.0 /33", "192.0.2.0 255.255.255.0 extra", "fqdn example.com",
           "subnet 192.0.2.0 255.255.255.0"]
T34_BAD = ["tcp 80", "tcp eq 80 81", "tcp eq nosuchport", "tcp range 90 80", "icmp echo 0", "tcp source",
           "udp eq 53 log", "256"]
V6_BAD = ["2001:db8::/32", "host 2001:db8::1"]


def r_addr_num(r: random.Random) -> int:
    return r.choice(BASES) + r.randrange(256)


def r_port_word(r: random.Random, names: bool = True) -> list[Any]:
    if names and r.random() < 0.25:
        w = r.choice(["www", "domain", "isakmp"])
        return [w, PORT_NAMES[w]]
    p = r.choice([22, 53, 80, 443, 500, 1023, 1024, 4500, 5060, 8080, 32768, 65535])
    return [str(p), p]


def r_test(r: random.Random, plain: bool) -> list[Any]:
    op = r.choice(["eq", "eq", "neq", "lt", "gt", "range"])
    if op == "range":
        a, b = r_port_word(r), r_port_word(r)
        if a[1] > b[1]:
            a, b = b, a
        return [op, [a, b]]
    if op == "eq" and plain and r.random() < 0.25:
        return [op, [r_port_word(r), r_port_word(r)]]
    w = r_port_word(r)
    if plain and r.random() < 0.04:
        w = ["nosuchport", None]
    return [op, [w]]


def r_line_addr(r: random.Random) -> list[Any]:
    k = r.random()
    if k < 0.3:
        return ["any"]
    if k < 0.65:
        return ["host", r_addr_num(r)]
    wc = n_(r.choice(WILDCARDS))
    return ["wc", r_addr_num(r) & ~wc & 0xFFFFFFFF, wc]


def r_net_member(r: random.Random, later: list[str]) -> list[Any]:
    k = r.random()
    if k < 0.45:
        return ["host", r_addr_num(r)]
    if k < 0.65:
        length = r.choice([24, 25, 26, 27, 28, 29, 30, 32])
        return ["net", r_addr_num(r) & mask(length), length, "mask"]
    if k < 0.73:
        lo = r_addr_num(r)
        hi = min(lo + r.randrange(0, 40), (lo | 0xFF))
        return ["range", lo, hi]
    if k < 0.76:
        return ["any"]
    if k < 0.82:
        length = r.choice([24, 25, 26, 28, 30])
        return ["net", r_addr_num(r) & mask(length), length, r.choice(["slash", "slashj"])]
    if k < 0.95 and later:
        return ["group", r.choice(later)]
    if k < 0.95:
        return ["host", r_addr_num(r)]
    return ["desc", "some words"]


def r_svc_member(r: random.Random, later: list[str]) -> list[Any]:
    k = r.random()
    if k < 0.55:
        s = r_test(r, False) if r.random() < 0.3 else None
        d = r_test(r, False) if (r.random() < 0.85 or s is None) else None
        return ["ports", r.choice(["tcp", "udp", "tcp-udp"]), s, d]
    if k < 0.65:
        return ["ports", r.choice(["tcp", "udp", "tcp-udp"]), None, None]
    if k < 0.70:
        return ["ip"]
    if k < 0.78:
        return ["icmp", None]
    if k < 0.83:
        return ["icmp", r.choice(["echo", "echo-reply", "8"])]
    if k < 0.90 or not later:
        return ["other", r.choice(["gre", "esp", "47", "50", "6", "17", "1", "ospf"])]
    return ["group", r.choice(later)]


def r_plain(r: random.Random, src: list[Any], dst: list[Any], grouped: bool) -> list[Any]:
    proto = r.choice(["ip", "ip", "tcp", "tcp", "tcp", "udp", "udp", "udp", "icmp", "gre", "esp", "1", "6", "17", "47"])
    norm = NUMBERS.get(proto, proto)
    sp = dp = None
    icmp: list[str] = []
    if norm in ("tcp", "udp"):
        if r.random() < (0.2 if grouped else 0.25):
            sp = r_test(r, True)
        if r.random() < (0.3 if grouped else 0.6):
            dp = r_test(r, True)
    if norm == "icmp" and r.random() < 0.25:
        icmp = r.choice([["echo"], ["echo-reply"], ["3", "4"]])
    k = r.random()
    end = [] if k >= 0.19 else ["log"] if k < 0.1 else ["log-input"] if k < 0.13 else ["log", "MYTAG"] if k < 0.16 else ["established"]
    return ["plain", r.choice(["permit", "deny"]), proto, src, sp, dst, dp, icmp, end]


def r_line(r: random.Random, nets: list[str], svcs: list[str]) -> list[Any]:
    k = r.random()
    if k < 0.25 and svcs:
        s = ["og", r.choice(nets)] if r.random() < 0.35 else r_line_addr(r)
        d = ["og", r.choice(nets)] if r.random() < 0.35 else r_line_addr(r)
        return ["svc", r.choice(["permit", "deny"]), r.choice(svcs), s, [], d, ["log"] if r.random() < 0.1 else []]
    if k < 0.60:
        where = r.choice(["src", "dst", "both"])
        s = ["og", r.choice(nets)] if where in ("src", "both") else r_line_addr(r)
        d = ["og", r.choice(nets)] if where in ("dst", "both") else r_line_addr(r)
        return r_plain(r, s, d, True)
    return r_plain(r, r_line_addr(r), r_line_addr(r), False)


def group_refs(x: list[Any]) -> list[tuple[int, str]]:
    """Positions in a line that hold a group name: 2 for the service group, 3 and 5 or 3 and 5 (svc)."""
    out = []
    if x[0] == "svc":
        out.append((2, x[2]))
        for pos in (3, 5):
            if x[pos][0] == "og":
                out.append((pos, x[pos][1]))
    else:
        for pos in (3, 5):
            if x[pos][0] == "og":
                out.append((pos, x[pos][1]))
    return out


def set_ref(x: list[Any], pos: int, name: str) -> None:
    if pos == 2:
        x[2] = name
    else:
        x[pos] = ["og", name]


FAULTS = ["missing_line", "missing_nested", "case", "empty", "desc_only", "unknown", "v6", "lone", "zero", "loop",
          "kind_pos", "kind_nested", "kind_unknown", "twice", "svc_mid", "svc_tail", "head_extra"]


def inject_fault(r: random.Random, model: dict[str, Any], nets: list[str], svcs: list[str]) -> None:
    groups, lines = model["groups"], model["lines"]
    with_refs = [x for x in lines if group_refs(x)]
    svc_lines = [x for x in lines if x[0] == "svc"]
    kind = r.choice(FAULTS)
    if kind in ("zero",) and not svcs or kind in ("svc_mid", "svc_tail") and not svc_lines:
        kind = "unknown"
    if kind in ("missing_line", "case", "kind_pos") and not with_refs:
        kind = "missing_nested"
    target = r.choice(groups)
    if kind == "missing_line":
        x = r.choice(with_refs)
        pos, _ = r.choice(group_refs(x))
        set_ref(x, pos, "NOSV" if pos == 2 else "NOPE")
    elif kind == "missing_nested":
        target[2].insert(r.randrange(len(target[2]) + 1), ["group", "NOPE"])
    elif kind == "case":
        x = r.choice(with_refs)
        pos, name = r.choice(group_refs(x))
        set_ref(x, pos, name.swapcase())
    elif kind == "empty":
        target[2] = []
    elif kind == "desc_only":
        target[2] = [["desc", "only words"]]
    elif kind == "unknown":
        bad = r.choice(T32_BAD if target[1] == "network" else T34_BAD)
        target[2].insert(r.randrange(len(target[2]) + 1), ["bad", bad])
    elif kind == "v6":
        t = r.choice([h for h in groups if h[1] == "network"])
        t[2].insert(r.randrange(len(t[2]) + 1), ["v6", r.choice(V6_BAD)])
    elif kind == "lone":
        t = r.choice([h for h in groups if h[1] == "network"])
        t[2].insert(r.randrange(len(t[2]) + 1), ["lone", ip(r_addr_num(r))])
    elif kind == "zero":
        t = r.choice([h for h in groups if h[1] == "service"])
        t[2].insert(r.randrange(len(t[2]) + 1), ["zero"])
    elif kind == "loop":
        same = [h for h in groups if h[1] == target[1]]
        ring = r.sample(same, min(len(same), r.randint(1, 3)))
        for a, b in zip(ring, ring[1:] + ring[:1]):
            a[2].insert(r.randrange(len(a[2]) + 1), ["group", b[0]])
    elif kind == "kind_pos":
        x = r.choice(with_refs)
        pos, _ = r.choice(group_refs(x))
        if pos == 2:
            set_ref(x, pos, r.choice(nets))
        elif svcs:
            set_ref(x, pos, r.choice(svcs))
        else:
            set_ref(x, pos, "NOPE")
    elif kind == "kind_nested":
        others = [h[0] for h in groups if h[1] != target[1]]
        target[2].insert(r.randrange(len(target[2]) + 1), ["group", r.choice(others) if others else "NOPE"])
    elif kind == "kind_unknown":
        groups.append(["V6G", "v6-network", [["bad", "host 2001:db8::1"]], []])
        if with_refs and r.random() < 0.5:
            x = r.choice(with_refs)
            pos = r.choice([p for p, _ in group_refs(x)])
            set_ref(x, pos, "V6G")
        else:
            target[2].insert(r.randrange(len(target[2]) + 1), ["group", "V6G"])
    elif kind == "twice":
        other_kind = target[1] if r.random() < 0.6 else ("service" if target[1] == "network" else "network")
        groups.insert(r.randrange(len(groups) + 1), [target[0], other_kind, [["host", r_addr_num(r)]] if other_kind == "network"
                                                     else [["ip"]], []])
    elif kind == "svc_mid":
        r.choice(svc_lines)[4] = ["eq", "80"]
    elif kind == "svc_tail":
        r.choice(svc_lines)[6] = r.choice([["eq", "80"], ["established"], ["echo"]])
    else:  # head_extra
        target[3] = ["extra"]


def net_name(r: random.Random, i: int) -> str:
    if r.random() < 0.2:
        return r.choice(["any.edge.example", "Host-Grp", "SIP", "4-e-0003.g-jectne.example", "web"]) + f"{i}"
    return f"N{i}"


def gen_config(r: random.Random) -> tuple[dict[str, Any], dict[str, Any]]:
    nets = [net_name(r, i) for i in range(r.randint(1, 6))]
    svcs = [f"SV{i}" for i in range(r.randint(0, 3))]
    groups = []
    for i, name in enumerate(nets):
        members = [r_net_member(r, nets[i + 1:]) for _ in range(r.randint(1, 5))]
        if all(m[0] == "desc" for m in members):
            members.append(["host", r_addr_num(r)])
        groups.append([name, "network", members, []])
    for i, name in enumerate(svcs):
        members = [r_svc_member(r, svcs[i + 1:]) for _ in range(r.randint(1, 4))]
        groups.append([name, "service", members, []])
    lines = [r_line(r, nets, svcs) for _ in range(r.randint(1, 6))]
    model: dict[str, Any] = {"groups": groups, "lines": lines}
    if r.random() < 0.15:
        inject_fault(r, model, nets, svcs)
    k = r.random()
    style = {"groups_after": r.random() < 0.1, "form": "seq" if k < 0.35 else "num" if k < 0.6 else "plain",
             "number": r.randint(100, 199)}
    return model, style


def interesting(model: dict[str, Any]) -> list[int]:
    out: list[int] = []
    for h in model["groups"]:
        for m in h[2]:
            if m[0] == "host":
                out += [m[1], m[1] + 1]
            elif m[0] == "net":
                size = 1 << (32 - m[2])
                out += [m[1], m[1] + size - 1, m[1] + size, m[1] - 1]
            elif m[0] == "range":
                out += [m[1], m[2], m[1] - 1, m[2] + 1]
    for x in model["lines"]:
        for pos in (3, 5):
            a = x[pos]
            if a[0] == "host":
                out.append(a[1])
            elif a[0] == "wc":
                out += [a[1], a[1] | a[2], (a[1] | a[2]) + 1]
    # keep to the two documentation /24 of the generator
    return [a for a in out if any(b <= a <= b + 255 for b in BASES)]


def gen_question(r: random.Random, pool: list[int]) -> tuple[int, int, int, str, int]:
    def one() -> int:
        return r.choice(pool) if pool and r.random() < 0.8 else r_addr_num(r)
    proto = r.choice(["ip", "ip", "ip", "tcp", "tcp", "tcp", "udp", "udp", "icmp"])
    port = sport = 0
    if proto in ("tcp", "udp"):
        port = r.choice(PORT_POOL)
        sport = r.choice(PORT_POOL) if r.random() < 0.5 else 0
    return one(), one(), port, proto, sport


@functools.lru_cache(maxsize=2)  # three tests read the same 1 200 configurations; nothing mutates them
def generate(seed: int, count: int) -> list[tuple[dict[str, Any], str, str, list[tuple[int, int, int, str, int]]]]:
    r = random.Random(seed)
    out = []
    for _ in range(count):
        model, style = gen_config(r)
        text, name = render(model, style)
        pool = interesting(model)
        qs = [gen_question(r, pool) for _ in range(5)]
        out.append((model, text, name, qs))
    return out


def q_json(q: tuple[int, int, int, str, int]) -> list[Any]:
    return [ip(q[0]), ip(q[1]), q[2], q[3], q[4]]


# ============================================================== the golden (9.5, F3)

def _make_golden() -> None:
    """Made ONCE, from the code at 186a778, before any build (G21). Never run again."""
    if GOLDEN.exists():
        raise SystemExit(f"{GOLDEN} exists: the golden is never made again (DESIGN.md 90.50, 9.5)")
    configs = []
    for model, text, name, qs in generate(20261206, 400):
        c = cfg(text)
        rows = [[q_json(q), outcome(c, name, *[str(v) for v in q_json(q)[:2]], q[2], q[3], q[4])] for q in qs[:4]]
        configs.append({"text": text, "list": name, "rows": rows, "model": model})
    doc = {"acl_sha256": "c24df21d3702d8fe52675cacc6162291c743d83ea417e4e52c69e006c553d597", "made_from": "186a778",
           "seed": 20261206, "configs": configs}
    data = json.dumps(doc, separators=(",", ":")) + "\n"
    if len(data.encode()) > 1_000_000:
        raise SystemExit(f"the golden would be {len(data)} bytes, over the limit of 1 MB: stop and report")
    GOLDEN.parent.mkdir(exist_ok=True)
    GOLDEN.write_bytes(data.encode())


def _golden() -> dict[str, Any]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _moved(out: list[Any]) -> bool:
    return out[0] == "AclError" and (out[1].startswith(S1_HEAD) or out[1].startswith(S2_HEAD))


@functools.lru_cache(maxsize=1)
def _golden_rows() -> list[tuple[dict[str, Any], str, list[Any], list[Any], list[Any]]]:
    g = _golden()
    rows = []
    for c in g["configs"]:
        conf_ = cfg(c["text"])
        for q, out in c["rows"]:
            got = outcome(conf_, c["list"], q[0], q[1], q[2], q[3], q[4])
            rows.append((c["model"], c["list"], q, out, got))
    return rows


def _qtuple(q: list[Any]) -> tuple[int, int, int, str, int]:
    return n_(q[0]), n_(q[1]), q[2], q[3], q[4]


def test_golden_file_shape() -> None:
    g = _golden()
    assert g["made_from"] == "186a778" and g["seed"] == 20261206
    assert g["acl_sha256"] == "c24df21d3702d8fe52675cacc6162291c743d83ea417e4e52c69e006c553d597"
    assert len(g["configs"]) == 400
    assert sum(len(c["rows"]) for c in g["configs"]) == 1600
    assert GOLDEN.stat().st_size <= 1_000_000
    assert b"\r" not in GOLDEN.read_bytes()


def test_golden_ios_groups() -> None:
    """T2, 9.5: every row that does not hold S1 or S2 is identical word for word. A row with S1 or S2
    is either still today's or agrees with the second evaluator (the next test asks the second)."""
    bad = []
    for model, name, q, out, got in _golden_rows():
        if _moved(out):
            if got != out and not agrees(ref(model, name, _qtuple(q))[0], got, model):
                bad.append((q, out, got))
        elif got != out:
            bad.append((q, out, got))
    assert not bad, f"{len(bad)} rows differ, first: {bad[:3]}"


def test_golden_moved_rows_agree_with_second_evaluator() -> None:
    """T2, 9.5: the rows that held S1 or S2 on 0.2.0 now agree with ref, the exact sentence for E and U.
    Fails before the build: today they still hold S1 or S2."""
    bad = []
    moved = 0
    for model, name, q, out, got in _golden_rows():
        if _moved(out):
            moved += 1
            want = ref(model, name, _qtuple(q))[0]
            if not agrees(want, got, model):
                bad.append((q, want, got))
    assert moved > 0
    assert not bad, f"{len(bad)} of {moved} rows disagree, first: {bad[:3]}"


def test_golden_rows_today_agree_with_second_evaluator_where_no_group_is_read() -> None:
    """A check of ref itself, true before and after the build: where ref reads no group line, its answer
    is the golden answer."""
    bad = []
    for model, name, q, out, _got in _golden_rows():
        want, touched = ref(model, name, _qtuple(q))
        if not touched and not _moved(out) and not agrees(want, out, model):
            bad.append((q, want, out))
    assert not bad, bad[:3]


# ============================================================== the comparison (10.3.4)

def test_second_evaluator_comparison() -> None:
    diffs = []
    reached = 0
    total = 0
    for model, text, name, qs in generate(20261205, 1200):
        c = cfg(text)
        for q in qs:
            total += 1
            want, touched = ref(model, name, q)
            if touched and want[0] == "answer":
                reached += 1
            got = outcome(c, name, ip(q[0]), ip(q[1]), q[2], q[3], q[4])
            if not agrees(want, got, model):
                diffs.append((q, want, got, text))
    assert total == 6000
    assert reached >= 2000, reached
    assert not diffs, f"{len(diffs)} differences, first:\n" + "\n".join(
        f"{q_json(q)} want {w} got {g}\n{t}" for q, w, g, t in diffs[:3])


def test_second_evaluator_agrees_where_no_group_is_read() -> None:
    """ref follows O1 to O15 on plain lines: where it reads no group line, it agrees with the code,
    today and after the build."""
    diffs = []
    for model, text, name, qs in generate(20261205, 1200):
        c = cfg(text)
        for q in qs:
            want, touched = ref(model, name, q)
            if touched:
                continue
            got = outcome(c, name, ip(q[0]), ip(q[1]), q[2], q[3], q[4])
            if not _moved(got) and not agrees(want, got, model):
                diffs.append(f"{q_json(q)} want {want} got {got}\n{text}")
    assert not diffs, f"{len(diffs)} differences, first:\n" + "\n".join(diffs[:3])


def test_generator_reaches_every_fault() -> None:
    """The generator makes every code of section 7 at least once, so the comparison sees each."""
    seen = set()
    for model, _text, name, qs in generate(20261205, 1200):
        for q in qs:
            want, _ = ref(model, name, q)
            if want[0] == "refuse":
                seen.add(want[1])
    assert {"E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E9", "E10", "U1", "U2", "U3", "OLD"} <= seen, seen


# ============================================================== F1 as a model (10.3.6)

def H(a: str) -> list[Any]:
    return ["host", n_(a)]


def W(a: str, w: str) -> list[Any]:
    return ["wc", n_(a), n_(w)]


def OG(name: str) -> list[Any]:
    return ["og", name]


ANY = ["any"]


def P(action: str, proto: str, s: list[Any], d: list[Any], sp: list[Any] | None = None, dp: list[Any] | None = None,
      icmp: list[str] | None = None, end: list[str] | None = None) -> list[Any]:
    return ["plain", action, proto, s, sp, d, dp, icmp or [], end or []]


def EQ(*words: str) -> list[Any]:
    return ["eq", [[w, PORT_NAMES.get(w, int(w) if w.isdigit() else None)] for w in words]]


def NET(a: str, m: str) -> list[Any]:
    return ["net", n_(a), bin(n_(m)).count("1"), "mask"]


F1_GROUPS: list[list[Any]] = [
    ["4-e-0003.g-jectne.example", "network", [H("192.0.2.1")], []],
    ["SERVER-A01.examplenet.example", "network", [H("192.0.2.2")], []],
    ["Server-Group", "network", [["group", "SERVER-A01.examplenet.example"]], []],
    ["any.edge.example.com", "network", [H("192.0.2.3"), H("192.0.2.4")], []],
    ["Outer-Group", "network", [["group", "SERVER-A01.examplenet.example"], ["group", "any.edge.example.com"]], []],
    ["THREAT-NETS", "network", [["desc", "Example networks to refuse"], NET("198.51.100.0", "255.255.255.0"),
                                H("203.0.113.10")], []],
    ["PRIVATE-NETS", "network", [["desc", "RFC1918 ranges"], NET("10.0.0.0", "255.0.0.0"), NET("172.16.0.0", "255.240.0.0"),
                                 NET("192.168.0.0", "255.255.0.0")], []],
    ["REFUSED", "network", [["desc", "Refused networks"], ["group", "THREAT-NETS"], ["group", "PRIVATE-NETS"]], []],
    ["SIP-GW", "network", [H("203.0.113.21"), H("203.0.113.22")], []],
    ["RTP-GW", "network", [H("203.0.113.31"), H("203.0.113.32")], []],
    ["VPN-PEERS", "network", [["desc", "Peers of site to site tunnels"], H("198.51.100.41"), H("198.51.100.42")], []],
    ["RTP", "service", [["ports", "udp", None, ["range", [["32768", 32768], ["65535", 65535]]]]], []],
    ["SIP", "service", [["ports", "tcp-udp", None, ["eq", [["5060", 5060]]]], ["ports", "tcp", None, ["eq", [["5061", 5061]]]]], []],
]

R_ADMIN = W("192.168.20.0", "0.0.0.15")
F1_LISTS: dict[str, list[list[Any]]] = {
    "REFUSED-IN": [P("permit", "ip", OG("REFUSED"), ANY)],
    "REFUSED-OUT": [P("permit", "ip", ANY, OG("REFUSED"))],
    "VPN-IN": [P("permit", "udp", OG("VPN-PEERS"), H("192.0.2.60"), dp=EQ("isakmp")),
               P("permit", "udp", OG("VPN-PEERS"), H("192.0.2.60"), dp=EQ("non500-isakmp")),
               P("permit", "esp", OG("VPN-PEERS"), H("192.0.2.60"))],
    "VOICE-IN": [["svc", "permit", "SIP", OG("SIP-GW"), [], H("192.0.2.61"), []],
                 ["svc", "permit", "RTP", OG("RTP-GW"), [], H("192.0.2.61"), []]],
    "VOICE-OUT": [["svc", "permit", "SIP", H("192.0.2.61"), [], OG("SIP-GW"), []],
                  ["svc", "permit", "RTP", H("192.0.2.61"), [], OG("RTP-GW"), []]],
    "CERT-ACCESS": [P("permit", "tcp", OG("THREAT-NETS"), H("192.0.2.62"), dp=EQ("www"))],
    "INTERNET-IN": [P("permit", "udp", ANY, ANY, dp=EQ("bootpc")),
                    P("permit", "udp", ANY, ANY, sp=EQ("isakmp"), dp=EQ("isakmp")),
                    P("permit", "udp", ANY, ANY, sp=EQ("non500-isakmp"), dp=EQ("non500-isakmp")),
                    P("permit", "esp", ANY, ANY), P("deny", "ip", ANY, ANY)],
    "VALID_ICMP": [P("permit", "icmp", ANY, ANY, icmp=[k]) for k in
                   ["unreachable", "administratively-prohibited", "packet-too-big", "time-exceeded"]],
    "GRE-IN": [P("permit", "gre", H("192.0.2.63"), ANY), P("permit", "ip", ANY, H("192.0.2.63"), end=["log"])],
    "HOST-PAIR": [P("permit", "ip", H("192.0.2.64"), H("192.0.2.65")),
                  P("permit", "ip", H("192.0.2.64"), H("192.0.2.66"), end=["log"])],
    "SERVER-ACCESS": [P("permit", "ip", OG("Server-Group"), OG("Outer-Group")),
                      P("permit", "ip", H("192.0.2.70"), OG("Outer-Group"))],
    "PROTECT_RADIOS": [P("permit", "ip", H("192.0.2.71"), W("203.0.113.0", "0.0.0.255")),
                       P("permit", "ip", W("192.168.10.0", "0.0.0.15"), W("203.0.113.0", "0.0.0.255")),
                       P("permit", "ip", W("192.168.12.0", "0.0.1.255"), W("203.0.113.0", "0.0.0.255")),
                       P("deny", "ip", ANY, W("203.0.113.0", "0.0.0.255"), end=["log"]),
                       P("permit", "ip", ANY, ANY)],
    "Devices-in": [P("permit", "tcp", H("192.0.2.80"), ANY), P("permit", "udp", H("192.0.2.80"), ANY),
                   P("permit", "icmp", ANY, ANY),
                   P("permit", "udp", ANY, ANY, sp=EQ("bootpc"), dp=EQ("bootps"), end=["log"]),
                   P("permit", "udp", ANY, H("192.0.2.81"), sp=EQ("bootpc"), dp=EQ("bootps")),
                   P("permit", "udp", ANY, H("192.0.2.81"), sp=EQ("bootps"), dp=EQ("bootpc")),
                   P("permit", "tcp", R_ADMIN, ANY, sp=EQ("www"), end=["established"]),
                   P("permit", "tcp", R_ADMIN, ANY, sp=EQ("443"), end=["established"]),
                   P("permit", "tcp", R_ADMIN, ANY, dp=EQ("443")),
                   P("deny", "ip", ANY, ANY)],
    "Devices-out": [P("permit", "udp", ANY, H("192.0.2.82")), P("permit", "tcp", ANY, H("192.0.2.82")),
                    P("permit", "icmp", ANY, ANY), P("permit", "udp", ANY, ANY, sp=EQ("bootpc"), dp=EQ("bootps")),
                    P("permit", "tcp", R_ADMIN, W("192.168.30.0", "0.0.0.255")),
                    P("permit", "tcp", ANY, R_ADMIN, dp=EQ("www")), P("permit", "tcp", ANY, R_ADMIN, dp=EQ("443")),
                    P("permit", "tcp", ANY, R_ADMIN, sp=EQ("443")), P("permit", "udp", ANY, R_ADMIN, sp=EQ("bootps")),
                    P("deny", "ip", ANY, ANY)],
    "MGMT_VTY_IN": [P("permit", "tcp", H("192.0.2.90"), ANY, dp=EQ("2222")), P("deny", "tcp", ANY, ANY)],
    "MGMT_VTY_OUT": [P("permit", "tcp", ANY, H("192.0.2.90"), dp=EQ("2022")), P("deny", "tcp", ANY, ANY)],
    "INET-OUT": [P("deny", "ip", ANY, W("10.0.0.0", "0.255.255.255")), P("deny", "ip", ANY, W("172.16.0.0", "0.15.255.255")),
                 P("deny", "ip", ANY, W("192.168.0.0", "0.0.255.255")), P("permit", "ip", H("192.0.2.91"), ANY)],
    "HOST-ROUTE": [P("permit", "ip", H("192.0.2.92"), H("192.0.2.93"))],
    "170": [P("permit", "icmp", ANY, ANY), P("permit", "ip", ANY, H("192.0.2.100")),
            P("permit", "ip", ANY, W("192.168.40.0", "0.0.0.255")),
            P("permit", "udp", ANY, H("192.0.2.101"), dp=EQ("1985")), P("permit", "udp", ANY, H("192.0.2.101")),
            P("deny", "tcp", W("192.168.0.0", "0.0.255.255"), ANY, dp=EQ("5009"))],
    "171": [P("permit", "icmp", ANY, ANY), P("permit", "ip", H("192.0.2.100"), ANY),
            P("permit", "ip", W("192.168.40.0", "0.0.0.255"), ANY),
            P("permit", "udp", H("192.0.2.101"), ANY, dp=EQ("1985"))],
    "100": [P("permit", "udp", H("192.0.2.110"), H("192.0.2.111"), sp=EQ("isakmp"))],
    "101": [P("permit", "ip", W("192.168.50.0", "0.0.0.255"), ANY), P("permit", "ip", W("192.168.51.0", "0.0.0.255"), ANY)],
}


def sample_text() -> str:
    return SAMPLE.read_text(encoding="utf-8")


def sample_groups_moved_down() -> str:
    """F1 with every group block moved below the last list (T50, G1)."""
    lines = sample_text().split("\n")
    groups, rest, in_group = [], [], False
    for x in lines:
        if x.startswith("object-group "):
            in_group = True
            groups.append(x)
        elif in_group and x.startswith(" "):
            groups.append(x)
        else:
            in_group = False
            rest.append(x)
    end = rest.index("end")
    return "\n".join(rest[:end] + groups + ["!"] + rest[end:])


def f1_addresses(lines: list[list[Any]]) -> list[str]:
    model = {"groups": F1_GROUPS, "lines": lines}
    pool = []
    for x in lines:
        for pos in (3, 5):
            a = x[pos]
            if a[0] == "host":
                pool.append(a[1])
            elif a[0] == "wc":
                pool += [a[1], a[1] | a[2]]
            elif a[0] == "og":
                pool += [m[1] for _, m in walk(model, a[1]) if m[0] in ("host", "net")]
    return [ip(a) for a in pool] + ["192.0.2.5", "203.0.113.200"]


def test_f1_lists_through_both() -> None:
    """10.3.6: every extended list of F1 with 6 fixed questions, through ref and through the code."""
    c = cfg(sample_text())
    bad = []
    for name, lines in F1_LISTS.items():
        assert [line_text(x) for x in lines] == list(acl(c, name).lines), name  # the model is F1
        r = random.Random(name)
        pool = f1_addresses(lines)
        model = {"groups": F1_GROUPS, "lines": lines}
        for _ in range(6):
            proto = r.choice(["ip", "tcp", "udp", "icmp"])
            port = r.choice([0, 53, 67, 68, 80, 443, 500, 1985, 2022, 2222, 4500, 5060, 5061, 40000]) if proto in ("tcp", "udp") else 0
            sport = r.choice([0, 0, 67, 68, 80, 443, 500, 4500]) if proto in ("tcp", "udp") else 0
            q = (n_(r.choice(pool)), n_(r.choice(pool)), port, proto, sport)
            want, _ = ref(model, name, q)
            got = outcome(c, name, ip(q[0]), ip(q[1]), port, proto, sport)
            if not agrees(want, got, model):
                bad.append((name, q_json(q), want, got))
    assert not bad, bad[:5]


# ============================================================== T1 to T24

def test_t01_existing_files_are_there() -> None:
    """T1: tests/test_acl.py, tests/test_design62_independent.py and tests/test_junos_acl*.py run
    unchanged. They run as files of the suite; this test only checks that they are there. No file
    matches test_junos_acl*.py at e81880b: the Junos filter test is test_junos_filter_independent.py."""
    assert (HERE / "test_acl.py").exists() and (HERE / "test_design62_independent.py").exists()
    assert (HERE / "test_junos_filter_independent.py").exists()


def test_t03_vpn_in_tcp_passes_over() -> None:
    assert say(cfg(sample_text()), "198.51.100.41", "192.0.2.60", 80, "tcp", name="VPN-IN") == DENY


def test_t04_cert_access_udp_passes_over() -> None:
    assert say(cfg(sample_text()), "198.51.100.5", "192.0.2.62", 80, "udp", name="CERT-ACCESS") == DENY


def test_t05_line_after_the_decision_is_not_read() -> None:
    c = conf("", "permit ip any any", "permit ip object-group NOPE any")
    assert say(c, "192.0.2.5", "198.51.100.5") == line1("permit ip any any")


def test_t06_other_protocol_line_passed_over_before_its_group() -> None:
    c = conf("", "permit udp object-group NOPE any", "permit ip any any")
    assert say(c, "192.0.2.5", "198.51.100.5", 22, "tcp") == "permitted by line 2: permit ip any any"


def test_t07_group_in_a_standard_list_unchanged() -> None:
    g = grp("network", "G", "host 192.0.2.10")
    c = conf(g, "permit object-group G any", name="S", kind="standard")
    assert say(c, "192.0.2.10", "198.51.100.5", name="S") == S1_HEAD + "permit object-group G any"
    # The line of the contract, with the word ip: today's sentence on 0.2.0, kept as it is.
    c = conf(g, "permit ip object-group G any", name="S", kind="standard")
    assert say(c, "192.0.2.10", "198.51.100.5", name="S") == (
        "The access-list test cannot read the address 'ip' in this line: permit ip object-group G any")


# T8: today's answers on F1 for lists without a group, captured from the code at 186a778 on 2026-12-05
# by the writer of these tests (the probe of the contract is kept outside the repository; these are the
# writer's own questions on the same lists).
T8 = [
    ("INET-OUT", "192.0.2.91", "10.1.2.3", 0, "ip", 0),
    ("INET-OUT", "192.0.2.91", "198.51.100.5", 0, "ip", 0),
    ("INET-OUT", "192.0.2.92", "198.51.100.5", 443, "tcp", 0),
    ("INET-OUT", "192.0.2.91", "172.20.0.1", 53, "udp", 0),
    ("Devices-in", "192.0.2.80", "198.51.100.5", 22, "tcp", 0),
    ("Devices-in", "192.0.2.5", "198.51.100.5", 0, "icmp", 0),
    ("Devices-in", "192.168.20.5", "198.51.100.5", 1024, "tcp", 80),
    ("Devices-in", "192.168.20.5", "198.51.100.5", 443, "tcp", 1024),
    ("Devices-in", "192.0.2.5", "192.0.2.81", 67, "udp", 68),
    ("Devices-in", "192.0.2.5", "192.0.2.81", 0, "ip", 0),
    ("170", "192.0.2.5", "192.0.2.100", 0, "ip", 0),
    ("170", "192.0.2.5", "192.0.2.101", 1985, "udp", 0),
    ("170", "192.168.1.1", "198.51.100.5", 5009, "tcp", 0),
    ("170", "192.0.2.5", "198.51.100.5", 0, "icmp", 0),
    ("SNMP-HOSTS", "192.0.2.50", "198.51.100.5", 0, "ip", 0),
    ("SNMP-HOSTS", "192.0.2.51", "198.51.100.5", 161, "udp", 0),
    ("101", "192.168.50.7", "198.51.100.5", 0, "ip", 0),
    ("101", "192.168.52.7", "198.51.100.5", 0, "ip", 0),
    ("LINK-IPV6-ROUTING", "192.0.2.5", "198.51.100.5", 0, "ip", 0),
    ("LINK-BPDU", "192.0.2.5", "198.51.100.5", 0, "ip", 0),
    ("DENY_MPLS", "192.0.2.5", "198.51.100.5", 0, "ip", 0),
]
_FOUND = ("Lists found: 100, 101, 170, 171, CERT-ACCESS, Devices-in, Devices-out, GRE-IN, HOST-PAIR, HOST-ROUTE, "
          "INET-OUT, INTERNET-IN, MGMT_VTY_IN, MGMT_VTY_OUT, PROTECT_RADIOS, REFUSED-IN, REFUSED-OUT, SERVER-ACCESS, "
          "SNMP-HOSTS, VALID_ICMP, VOICE-IN, VOICE-OUT, VPN-IN, VTY_ACCESS.")
_SAY = " Say which protocol you mean, for example protocol=\"tcp\", port=443."
_EST = "The access-list test does not understand 'established' in this line: permit tcp 192.168.20.0 0.0.0.15 eq www any established"
T8_TODAY: list[list[Any]] = [
    ["answer", False, 1, "deny ip any 10.0.0.0 0.255.255.255"],
    ["answer", True, 4, "permit ip host 192.0.2.91 any"],
    ["answer", False, 0, "implicit deny"],
    ["answer", False, 2, "deny ip any 172.16.0.0 0.15.255.255"],
    ["answer", True, 1, "permit tcp host 192.0.2.80 any"],
    ["answer", True, 3, "permit icmp any any"],
    ["AclError", _EST],
    ["AclError", _EST],
    ["answer", True, 4, "permit udp any eq bootpc any eq bootps log"],
    ["AclError", "Line 'permit icmp any any' of Devices-in decides only icmp traffic between these addresses." + _SAY],
    ["AclError", "Line 'permit icmp any any' of 170 decides only icmp traffic between these addresses." + _SAY],
    ["answer", True, 4, "permit udp any host 192.0.2.101 eq 1985"],
    ["answer", False, 6, "deny tcp 192.168.0.0 0.0.255.255 any eq 5009"],
    ["answer", True, 1, "permit icmp any any"],
    ["answer", True, 1, "permit 192.0.2.50"],
    ["answer", False, 2, "deny any log"],
    ["answer", True, 1, "permit ip 192.168.50.0 0.0.0.255 any"],
    ["answer", False, 0, "implicit deny"],
    ["AclError", "'LINK-IPV6-ROUTING' is an IPv6 access list. Ask it with IPv6 addresses."],
    ["ValueError", "There is no access list 'LINK-BPDU' in the configuration of r1. " + _FOUND],
    ["ValueError", "There is no access list 'DENY_MPLS' in the configuration of r1. " + _FOUND],
]


def test_t08_lists_without_groups_unchanged() -> None:
    c = cfg(sample_text())
    got = [outcome(c, name, s, d, port, proto, sport) for name, s, d, port, proto, sport in T8]
    assert got == T8_TODAY


T9_TO_T23: list[tuple[str, str, str, int, str, int, str]] = [
    # T9
    ("REFUSED-IN", "198.51.100.5", "192.0.2.9", 0, "ip", 0, line1("permit ip object-group REFUSED any")),
    # T10: net masks, not wildcards
    ("REFUSED-IN", "10.200.1.1", "192.0.2.9", 0, "ip", 0, line1("permit ip object-group REFUSED any")),
    ("REFUSED-IN", "172.31.255.255", "192.0.2.9", 0, "ip", 0, line1("permit ip object-group REFUSED any")),
    ("REFUSED-IN", "192.168.77.1", "192.0.2.9", 0, "ip", 0, line1("permit ip object-group REFUSED any")),
    ("REFUSED-IN", "192.0.2.9", "192.0.2.9", 0, "ip", 0, DENY),
    ("REFUSED-IN", "203.0.113.11", "192.0.2.9", 0, "ip", 0, DENY),
    # T11
    ("REFUSED-IN", "203.0.113.10", "192.0.2.9", 0, "ip", 0, line1("permit ip object-group REFUSED any")),
    ("REFUSED-IN", "203.0.113.11", "192.0.2.9", 0, "ip", 0, DENY),
    # T12
    ("REFUSED-OUT", "192.0.2.9", "198.51.100.200", 0, "ip", 0, line1("permit ip any object-group REFUSED")),
    ("REFUSED-OUT", "192.0.2.9", "198.51.100.200", 80, "tcp", 0, line1("permit ip any object-group REFUSED")),
    ("REFUSED-OUT", "192.0.2.9", "198.51.100.200", 0, "icmp", 0, line1("permit ip any object-group REFUSED")),
    # T13
    ("VPN-IN", "198.51.100.41", "192.0.2.60", 500, "udp", 0,
     line1("permit udp object-group VPN-PEERS host 192.0.2.60 eq isakmp")),
    ("VPN-IN", "198.51.100.41", "192.0.2.60", 4500, "udp", 0,
     "permitted by line 2: permit udp object-group VPN-PEERS host 192.0.2.60 eq non500-isakmp"),
    ("VPN-IN", "198.51.100.41", "192.0.2.60", 53, "udp", 0, DENY),
    ("VPN-IN", "198.51.100.43", "192.0.2.60", 500, "udp", 0, DENY),
    ("VPN-IN", "198.51.100.41", "192.0.2.99", 500, "udp", 0, DENY),
    # T14
    ("VPN-IN", "198.51.100.42", "192.0.2.60", 0, "ip", 0,
     "Line 'permit udp object-group VPN-PEERS host 192.0.2.60 eq isakmp' of VPN-IN decides only udp traffic between "
     "these addresses. Say which protocol you mean, for example protocol=\"tcp\", port=443."),
    # T15
    ("VOICE-IN", "203.0.113.21", "192.0.2.61", 5060, "udp", 0, line1("permit object-group SIP object-group SIP-GW host 192.0.2.61")),
    ("VOICE-IN", "203.0.113.21", "192.0.2.61", 5060, "tcp", 0, line1("permit object-group SIP object-group SIP-GW host 192.0.2.61")),
    ("VOICE-IN", "203.0.113.21", "192.0.2.61", 5061, "tcp", 0, line1("permit object-group SIP object-group SIP-GW host 192.0.2.61")),
    # T16
    ("VOICE-IN", "203.0.113.21", "192.0.2.61", 5061, "udp", 0, DENY),
    ("VOICE-IN", "203.0.113.31", "192.0.2.61", 40000, "udp", 0,
     "permitted by line 2: permit object-group RTP object-group RTP-GW host 192.0.2.61"),
    ("VOICE-IN", "203.0.113.31", "192.0.2.61", 40000, "tcp", 0, DENY),
    # T17
    ("VOICE-IN", "203.0.113.21", "192.0.2.61", 0, "ip", 0,
     u1("permit object-group SIP object-group SIP-GW host 192.0.2.61", "VOICE-IN", "SIP", "tcp-udp eq 5060")),
    # T18
    ("VOICE-IN", "203.0.113.21", "192.0.2.61", 0, "udp", 0,
     u2("permit object-group SIP object-group SIP-GW host 192.0.2.61", "VOICE-IN", "SIP", "port")),
    # T19
    ("VOICE-IN", "203.0.113.21", "192.0.2.61", 0, "icmp", 0, DENY),
    # T20
    ("VOICE-OUT", "192.0.2.61", "203.0.113.22", 5061, "tcp", 0, line1("permit object-group SIP host 192.0.2.61 object-group SIP-GW")),
    ("VOICE-OUT", "192.0.2.61", "203.0.113.32", 32768, "udp", 0,
     "permitted by line 2: permit object-group RTP host 192.0.2.61 object-group RTP-GW"),
    # T21
    ("SERVER-ACCESS", "192.0.2.2", "192.0.2.3", 0, "ip", 0, line1("permit ip object-group Server-Group object-group Outer-Group")),
    # T22
    ("SERVER-ACCESS", "192.0.2.70", "192.0.2.4", 0, "ip", 0, "permitted by line 2: permit ip host 192.0.2.70 object-group Outer-Group"),
    ("SERVER-ACCESS", "192.0.2.70", "198.51.100.9", 0, "ip", 0, DENY),
    # T23
    ("CERT-ACCESS", "198.51.100.5", "192.0.2.62", 80, "tcp", 0, line1("permit tcp object-group THREAT-NETS host 192.0.2.62 eq www")),
    ("CERT-ACCESS", "198.51.100.5", "192.0.2.62", 443, "tcp", 0, DENY),
    ("CERT-ACCESS", "198.51.100.5", "192.0.2.62", 0, "tcp", 0,
     "Line 'permit tcp object-group THREAT-NETS host 192.0.2.62 eq www' of CERT-ACCESS decides by port. Give port=... to the test."),
]


def _f1_case(text: str, case: tuple[str, str, str, int, str, int, str]) -> None:
    name, s, d, port, proto, sport, want = case
    assert say(cfg(text), s, d, port, proto, sport, name=name) == want, case


@pytest.mark.parametrize("case", T9_TO_T23, ids=lambda c: f"{c[0]}-{c[1]}-{c[2]}-{c[4]}{c[3]}")
def test_t09_to_t23_on_f1(case: tuple[str, str, str, int, str, int, str]) -> None:
    _f1_case(sample_text(), case)


def test_t24_str_of_the_verdict() -> None:
    v = acl(cfg(sample_text()), "REFUSED-IN").permits(IP("198.51.100.5"), IP("192.0.2.9"))
    assert str(v) == "permitted by line 1: permit ip object-group REFUSED any"
    assert v.permitted and v.number == 1 and v.line == "permit ip object-group REFUSED any"


# ============================================================== T25 to T52

def test_t25_missing_group_named_by_a_line() -> None:
    for line, g in [("permit ip object-group NOPE any", "NOPE"), ("permit ip any object-group NOPE", "NOPE"),
                    ("permit object-group NOSVC any any", "NOSVC")]:
        assert say(conf("", line), "192.0.2.5", "198.51.100.5") == e1(g, line)


def test_t26_missing_nested_group() -> None:
    assert net_list(grp("network", "N", "group-object NOPE"), "192.0.2.5") == e1n("NOPE", "N", NET_LINE)
    c = conf(grp("network", "G", "group-object NOPE"), "permit ip object-group G any")
    assert say(c, "192.0.2.5", "198.51.100.5") == (
        "The access-list test cannot find the object group 'NOPE', named in the group 'G', in this line: "
        "permit ip object-group G any")


def test_t27_letter_case_hint() -> None:
    c = conf(grp("network", "Web", "host 192.0.2.10"), "permit ip object-group web any")
    assert say(c, "192.0.2.10", "198.51.100.5") == (
        "The access-list test cannot find the object group 'web' named in this line: permit ip object-group web any"
        " A group 'Web' exists: names are compared letter for letter.")


def test_t28_destination_group_read_although_the_source_cannot_match() -> None:
    line = "permit ip host 192.0.2.99 object-group NOPE"
    assert say(conf("", line), "192.0.2.1", "198.51.100.5") == e1("NOPE", line)


def test_t29_pass_over_before_the_group() -> None:
    c = conf("", "permit tcp object-group NOPE any", "permit ip any any")
    assert say(c, "192.0.2.5", "198.51.100.5", 53, "udp") == "permitted by line 2: permit ip any any"


def test_t30_service_group_checked_before_the_pass_over() -> None:
    line = "permit object-group NOSVC any any"
    assert say(conf("", line), "192.0.2.5", "198.51.100.5", 53, "udp") == e1("NOSVC", line)


def test_t31_empty_group() -> None:
    assert net_list(grp("network", "N"), "192.0.2.5") == e2("N", NET_LINE)
    assert net_list(grp("network", "N", "description only words"), "192.0.2.5") == e2("N", NET_LINE)


@pytest.mark.parametrize("member", T32_BAD)
def test_t32_network_member_not_known(member: str) -> None:
    assert net_list(grp("network", "N", "host 192.0.2.5", member), "192.0.2.5") == e3(member, "N", NET_LINE)


@pytest.mark.parametrize("member", V6_BAD)
def test_t33_ipv6_member(member: str) -> None:
    assert net_list(grp("network", "N", "host 192.0.2.5", member), "192.0.2.5") == e7("N", member, NET_LINE)


@pytest.mark.parametrize("member", [*T34_BAD, "06", "017"])  # a leading zero: 4.10, corrected 2026-12-05
def test_t34_service_member_not_known(member: str) -> None:
    assert svc_list(grp("service", "SV", "tcp eq 80", member), 80, "tcp") == e3(member, "SV", SVC_LINE)


def test_t35_loops() -> None:
    assert net_list(grp("network", "G", "group-object G"), "192.0.2.5", "permit ip object-group G any") == \
        e4("G", ["G", "G"], "permit ip object-group G any")
    ab = grp("network", "A", "group-object B") + grp("network", "B", "group-object A")
    line = "permit ip object-group A any"
    assert net_list(ab, "192.0.2.5", line) == e4("A", ["A", "B", "A"], line)
    abc = grp("network", "A", "group-object B") + grp("network", "B", "group-object C") + grp("network", "C", "group-object A")
    assert net_list(abc, "192.0.2.5", line) == e4("A", ["A", "B", "C", "A"], line)
    line = "permit ip object-group X any"
    assert net_list(grp("network", "X", "group-object A") + ab, "192.0.2.5", line) == e4("A", ["A", "B", "A"], line)


def test_t36_kind_in_a_position() -> None:
    line = "permit ip object-group SV any"
    assert say(conf(grp("service", "SV", "tcp eq 80"), line), "192.0.2.5", "198.51.100.5") == \
        e5("SV", "service", "network", line)
    line = "permit object-group N any any"
    assert say(conf(grp("network", "N", "host 192.0.2.10"), line), "192.0.2.5", "198.51.100.5") == \
        e5("N", "network", "service", line)


def test_t37_kind_of_a_nested_group() -> None:
    g = grp("network", "N", "host 192.0.2.10", "group-object SV") + grp("service", "SV", "tcp eq 80")
    assert net_list(g, "192.0.2.10") == e5b("N", "service", "SV", NET_LINE)
    g = grp("service", "SV", "tcp eq 80", "group-object N") + grp("network", "N", "host 192.0.2.10")
    assert svc_list(g, 80, "tcp") == e5b("SV", "network", "N", SVC_LINE)


def test_t38_kind_not_known() -> None:
    line = "permit ip object-group X any"
    c = conf(grp("v6-network", "X", "host 2001:db8::1"), line)
    assert say(c, "192.0.2.5", "198.51.100.5") == e5c("v6-network", "X", line)


def test_t39_written_twice() -> None:
    g = grp("network", "G", "host 192.0.2.10") + grp("network", "G", "host 192.0.2.11")
    line = "permit ip object-group G any"
    assert net_list(g, "192.0.2.10", line) == e6("G", 2, line)
    g = grp("network", "G", "host 192.0.2.10") + grp("service", "G", "tcp eq 80")
    assert net_list(g, "192.0.2.10", line) == e6("G", 2, line)


def test_t40_port_test_after_the_destination_of_a_service_group_line() -> None:
    line = "permit object-group SV any any eq 80"
    assert svc_list(grp("service", "SV", "tcp eq 80"), 80, "tcp", line=line) == (
        "The access-list test does not understand 'eq' in this line: permit object-group SV any any eq 80")


def test_t41_service_group_first() -> None:
    line = "permit object-group NOSV object-group NOPE any"
    assert say(conf("", line), "192.0.2.5", "198.51.100.5") == e1("NOSV", line)


T42 = [
    ("203.0.113.0 255.255.255.128", [("203.0.113.127", True), ("203.0.113.128", False)]),
    ("range 192.0.2.10 192.0.2.20", [("192.0.2.9", False), ("192.0.2.10", True), ("192.0.2.20", True), ("192.0.2.21", False)]),
    ("any", [("198.51.100.7", True)]),
    ("192.0.2.0 /25", [("192.0.2.127", True), ("192.0.2.128", False)]),
    ("192.0.2.0/25", [("192.0.2.127", True), ("192.0.2.128", False)]),
    ("0.0.0.0 0.0.0.0", [("203.0.113.5", True)]),
    ("host 192.0.2.1", [("192.0.2.1", True), ("192.0.2.2", False)]),
]


@pytest.mark.parametrize("member,cases", T42)
def test_t42_network_forms_read(member: str, cases: list[tuple[str, bool]]) -> None:
    for src, yes in cases:
        assert net_list(grp("network", "N", member), src) == (line1(NET_LINE) if yes else DENY), (member, src)


T43 = [
    ("ip", 0, "ip", line1(SVC_LINE)),
    ("tcp-udp", 1, "udp", line1(SVC_LINE)),
    ("gre", 80, "tcp", DENY),
    ("gre", 0, "ip", u1(SVC_LINE, "T", "SV", "gre")),
    ("50", 0, "ip", u1(SVC_LINE, "T", "SV", "50")),
    ("6", 80, "tcp", line1(SVC_LINE)),
    ("icmp", 0, "icmp", line1(SVC_LINE)),
    ("icmp echo", 0, "icmp", u3(SVC_LINE, "T", "echo", "SV")),
]


@pytest.mark.parametrize("member,port,protocol,want", T43)
def test_t43_service_forms(member: str, port: int, protocol: str, want: str) -> None:
    assert svc_list(grp("service", "SV", member), port, protocol) == want


def test_t44_source_word() -> None:
    g = grp("service", "SV", "tcp source eq 1024 eq 80")
    assert svc_list(g, 80, "tcp", 1024) == line1(SVC_LINE)
    assert svc_list(g, 81, "tcp", 1024) == DENY
    assert svc_list(g, 81, "tcp", 0) == DENY  # G14: a member stops less than O14
    assert svc_list(g, 80, "tcp", 0) == u2(SVC_LINE, "T", "SV", "src_port")
    assert svc_list(g, 0, "tcp", 1024) == u2(SVC_LINE, "T", "SV", "port")


def test_t45_any_member_decides() -> None:
    assert svc_list(grp("service", "SV", "tcp eq 80", "ip"), 0, "ip") == line1(SVC_LINE)
    g = grp("service", "SV", "tcp eq 80", "udp eq 53")
    assert svc_list(g, 0, "tcp") == u2(SVC_LINE, "T", "SV", "port")
    assert svc_list(g, 80, "tcp") == line1(SVC_LINE)
    assert svc_list(g, 81, "tcp") == DENY
    assert svc_list(g, 53, "udp") == line1(SVC_LINE)


def test_t46_first_unsure_member() -> None:
    assert svc_list(grp("service", "SV", "icmp echo", "tcp eq 80"), 0, "ip") == u1(SVC_LINE, "T", "SV", "icmp echo")


def test_t47_innermost_group_named() -> None:
    g = grp("service", "SV", "group-object INNER") + grp("service", "INNER", "udp eq 53")
    assert svc_list(g, 0, "udp") == u2(SVC_LINE, "T", "INNER", "port")


def test_t48_port_test_after_a_group() -> None:
    g = grp("network", "G", "host 192.0.2.10")
    line = "permit tcp object-group G eq 1024 any"
    c = conf(g, line)
    assert say(c, "192.0.2.10", "198.51.100.1", 80, "tcp", 1024) == line1(line)
    assert say(c, "192.0.2.10", "198.51.100.1", 80, "tcp", 1025) == DENY
    assert say(c, "192.0.2.10", "198.51.100.1", 80, "tcp", 0) == (
        "Line 'permit tcp object-group G eq 1024 any' of T decides by port. Give src_port=... to the test.")
    assert say(c, "192.0.2.11", "198.51.100.1", 80, "tcp", 1024) == DENY
    line = "permit tcp any object-group G eq 80"
    c = conf(g, line)
    assert say(c, "192.0.2.5", "192.0.2.10", 80, "tcp") == line1(line)
    assert say(c, "192.0.2.5", "192.0.2.10", 81, "tcp") == DENY


def test_t49_numbered_lists() -> None:
    g = grp("network", "G", "host 192.0.2.10", "host 192.0.2.11")
    c = cfg(f"hostname r1\n!\n{g}access-list 120 permit ip object-group G any\n!\nend\n")
    assert say(c, "192.0.2.10", "198.51.100.5", name="120") == line1("permit ip object-group G any")
    assert say(c, "192.0.2.12", "198.51.100.5", name="120") == DENY
    c = cfg(f"hostname r1\n!\n{g}ip access-list extended 130\n 20 permit ip object-group G any\n"
            " 10 deny ip host 192.0.2.10 any\n!\nend\n")
    assert say(c, "192.0.2.10", "198.51.100.5", name="130") == "denied by line 1: deny ip host 192.0.2.10 any"
    assert say(c, "192.0.2.11", "198.51.100.5", name="130") == "permitted by line 2: permit ip object-group G any"


@pytest.mark.parametrize("case", T9_TO_T23, ids=lambda c: f"{c[0]}-{c[1]}-{c[2]}-{c[4]}{c[3]}")
def test_t50_groups_written_after_the_lists(case: tuple[str, str, str, int, str, int, str]) -> None:
    text = sample_groups_moved_down()
    assert text.index("object-group network") > text.index("ip access-list extended 171")
    _f1_case(text, case)


def test_t51_acl_built_by_hand_has_no_groups() -> None:
    a = Acl("H", "extended", ["permit ip object-group G any"])
    with pytest.raises(AclError) as e:
        a.permits(IP("192.0.2.5"), IP("198.51.100.5"))
    assert type(e.value) is AclError
    assert str(e.value) == e1("G", "permit ip object-group G any")


@pytest.mark.parametrize("name", ["any", "host", "4-e-0003.g-jectne.example", "any.edge.example.com", "SIP"])
def test_t52_group_names(name: str) -> None:
    line = f"permit ip object-group {name} any"
    g = grp("network", name, "host 192.0.2.10")
    assert net_list(g, "192.0.2.10", line) == line1(line)
    assert net_list(g, "192.0.2.11", line) == DENY


# ============================================================== T53 to T70

def test_t53_end_words_after_the_addresses() -> None:
    c = conf("", "permit tcp host 192.0.2.99 any established", "deny ip any any")
    assert say(c, "192.0.2.5", "198.51.100.5", 80, "tcp") == "denied by line 2: deny ip any any"
    line = "permit tcp object-group G any established"
    c = conf(grp("network", "G", "host 192.0.2.99"), line, "deny ip any any")
    assert say(c, "192.0.2.5", "198.51.100.5", 80, "tcp") == "denied by line 2: deny ip any any"
    assert say(c, "192.0.2.99", "198.51.100.5", 80, "tcp") == e8("established", line)


def test_t54_protocol_numbers() -> None:
    c = conf("", "permit 6 any any eq 80")
    assert say(c, "192.0.2.5", "198.51.100.5", 80, "tcp") == line1("permit 6 any any eq 80")
    assert say(c, "192.0.2.5", "198.51.100.5", 81, "tcp") == DENY
    line = "permit 17 object-group G eq 53 any"
    c = conf(grp("network", "G", "host 192.0.2.10"), line)
    assert say(c, "192.0.2.10", "198.51.100.5", 0, "udp", 53) == line1(line)


def test_t55_end_words_on_a_service_group_line() -> None:
    g = grp("service", "SV", "tcp eq 80")
    line = "permit object-group SV any any log"
    assert say(conf(g, line), "192.0.2.5", "198.51.100.5", 80, "tcp") == line1(line)
    line = "permit object-group SV host 192.0.2.99 any established"
    c = conf(g, line, "deny ip any any")
    assert say(c, "192.0.2.5", "198.51.100.5", 80, "tcp") == "denied by line 2: deny ip any any"
    assert say(c, "192.0.2.99", "198.51.100.5", 80, "tcp") == e8("established", line)


def test_t56_port_operator_after_the_source_of_a_service_group_line() -> None:
    line = "permit object-group SV object-group G eq 80 any"
    g = grp("service", "SV", "tcp eq 80") + grp("network", "G", "host 192.0.2.10")
    assert say(conf(g, line), "192.0.2.5", "198.51.100.5", 80, "tcp") == (
        "The access-list test does not understand 'eq' in this line: permit object-group SV object-group G eq 80 any")


T57 = [
    ("permit tcp any eq object-group P any", "tcp",
     "The access-list test cannot read the address 'P' in this line: permit tcp any eq object-group P any"),
    ("permit tcp host 192.0.2.99 any eq object-group", "tcp", "denied by line 2: deny ip any any"),
    ("permit tcp any any eq object-group", "tcp",
     "The access-list test does not know the port 'object-group' in this line: permit tcp any any eq object-group"),
    ("permit ip any any object-group G", "ip",
     "The access-list test does not understand 'object-group' in this line: permit ip any any object-group G"),
]


@pytest.mark.parametrize("line,protocol,want", T57)
def test_t57_object_group_outside_an_address(line: str, protocol: str, want: str) -> None:
    c = conf(grp("network", "G", "host 192.0.2.10") + grp("network", "P", "host 192.0.2.10"), line, "deny ip any any")
    assert say(c, "192.0.2.5", "198.51.100.5", 80 if protocol == "tcp" else 0, protocol) == want


@pytest.mark.parametrize("word", ["addrgroup", "object", "interface", "any4", "any6"])
def test_t58_other_address_words(word: str) -> None:
    line = f"permit ip {word} X any"
    assert say(conf("", line), "192.0.2.5", "198.51.100.5") == e8(word, line)


def test_t59_nested_kind_not_known() -> None:
    g = grp("network", "N", "group-object V") + grp("v6-network", "V", "host 2001:db8::1")
    assert net_list(g, "192.0.2.5") == (
        "The object group 'N' holds the v6-network group 'V': a group holds only groups of its own kind. "
        "Line: permit ip object-group N any")


def test_t60_hint_names_the_first_head() -> None:
    g = grp("network", "Web", "host 192.0.2.10") + grp("network", "WEB", "host 192.0.2.11")
    line = "permit ip object-group web any"
    assert say(conf(g, line), "192.0.2.10", "198.51.100.5") == e1("web", line, "Web")


def test_t61_a_group_no_read_line_reaches() -> None:
    bad = grp("network", "BAD", "host 192.0.2.10") + grp("network", "BAD", "fqdn x")
    assert say(conf(bad, "permit ip any any"), "192.0.2.10", "198.51.100.5") == line1("permit ip any any")
    c = conf(bad, "permit ip any any", extra="ip access-list extended T2\n permit ip object-group BAD any\n!\n")
    assert say(c, "192.0.2.10", "198.51.100.5") == line1("permit ip any any")
    c = conf(bad, "permit ip any any", "permit ip object-group BAD any")
    assert say(c, "192.0.2.10", "198.51.100.5") == line1("permit ip any any")


def test_t62_service_line_passed_over_never_reads_its_network_groups() -> None:
    c = conf(grp("service", "SV", "udp eq 53"), "permit object-group SV object-group NOPE any", "permit ip any any")
    assert say(c, "192.0.2.5", "198.51.100.5", 80, "tcp") == "permitted by line 2: permit ip any any"


def test_t63_protocol_zero() -> None:
    assert svc_list(grp("service", "SV", "0")) == e10("SV", SVC_LINE)
    assert svc_list(grp("service", "SV", "0", "ip")) == e10("SV", SVC_LINE)
    c = conf("", "deny 0 any any", "permit ip any any")
    assert say(c, "192.0.2.5", "198.51.100.5", 80, "tcp") == "Line 'deny 0 any any' of T names the protocol number 0. The access-list test does not know what the device makes of it."


def test_t64_lone_address() -> None:
    assert net_list(grp("network", "N", "192.0.2.1"), "192.0.2.5") == e9("N", "192.0.2.1", NET_LINE)
    assert net_list(grp("network", "N", "host 192.0.2.5", "192.0.2.1"), "192.0.2.5") == e9("N", "192.0.2.1", NET_LINE)
    assert net_list(grp("network", "N", "192.0.2.1"), "192.0.2.5").startswith(
        "The object group 'N' holds the address '192.0.2.1' with no mask and no word host. ")


def test_t65_order_of_checks_inside_a_group() -> None:
    line = "permit ip object-group G any"
    g = grp("network", "G", "host 192.0.2.10") + grp("network", "G", "fqdn x")
    assert net_list(g, "192.0.2.10", line) == e6("G", 2, line)  # (a)
    assert net_list(grp("network", "G", "group-object NOPE", "fqdn x"), "192.0.2.10", line) == e1n("NOPE", "G", line)  # (b)
    assert net_list(grp("network", "G", "fqdn x", "group-object NOPE"), "192.0.2.10", line) == e3("fqdn x", "G", line)  # (c)
    assert net_list("object-group network G extra\n", "192.0.2.10", line) == \
        e3("object-group network G extra", "G", line)  # (d)
    g = grp("network", "N", "group-object C") + grp("network", "C", "host 192.0.2.10") + grp("service", "C", "tcp eq 80")
    assert net_list(g, "192.0.2.10") == e6("C", 2, NET_LINE)  # (e)
    line = "permit ip object-group NOPE object-group E"
    assert say(conf(grp("network", "E"), line), "192.0.2.5", "198.51.100.5") == e1("NOPE", line)  # (f)


def test_t66_lt_and_gt_are_strict() -> None:
    g = grp("service", "SV", "tcp lt 1024")
    assert svc_list(g, 1023, "tcp") == line1(SVC_LINE)
    assert svc_list(g, 1024, "tcp") == DENY
    g = grp("service", "SV", "tcp gt 1024")
    assert svc_list(g, 1025, "tcp") == line1(SVC_LINE)
    assert svc_list(g, 1024, "tcp") == DENY


def test_t67_neq_and_the_ends_of_a_port_range() -> None:
    g = grp("service", "SV", "tcp neq 80")
    assert svc_list(g, 81, "tcp") == line1(SVC_LINE)
    assert svc_list(g, 80, "tcp") == DENY
    g = grp("service", "SV", "udp range 32768 65535")
    assert svc_list(g, 32767, "udp") == DENY
    assert svc_list(g, 32768, "udp") == line1(SVC_LINE)
    assert svc_list(g, 65535, "udp") == line1(SVC_LINE)


def test_t68_empty_group_inside_a_group() -> None:
    g = grp("network", "N", "host 192.0.2.10", "group-object E") + grp("network", "E")
    assert net_list(g, "192.0.2.10") == e2("E", NET_LINE)


def test_t69_host_written_as_a_network() -> None:
    g = grp("network", "N", "192.0.2.1 255.255.255.255")
    assert net_list(g, "192.0.2.1") == line1(NET_LINE)
    assert net_list(g, "192.0.2.2") == DENY


def test_t70_repr_of_a_line_with_a_quote() -> None:
    line = "permit object-group it's any any"
    got = say(conf(grp("service", "it's", "tcp"), line), "192.0.2.5", "198.51.100.5")
    assert got == u1(line, "T", "it's", "tcp")
    assert got.startswith("Line \"permit object-group it's any any\" of T decides by protocol")


# ============================================================== hand pins against the maker's syntax (10.3.7)

def test_pin_net_mask_in_a_member_wildcard_in_a_line() -> None:
    """A member writes a net mask, a line a wildcard: the same network, written two ways."""
    g = grp("network", "N", "192.0.2.0 255.255.255.192")
    for src, yes in [("192.0.2.0", True), ("192.0.2.63", True), ("192.0.2.64", False), ("192.0.2.200", False)]:
        assert net_list(g, src) == (line1(NET_LINE) if yes else DENY), src
        plain = say(conf("", "permit ip 192.0.2.0 0.0.0.63 any"), src, "198.51.100.5")
        assert plain == (line1("permit ip 192.0.2.0 0.0.0.63 any") if yes else DENY), src
    # the wildcard written in a member is not a mask (E3), and the mask written in a line is not a wildcard
    assert net_list(grp("network", "N", "192.0.2.0 0.0.0.63"), "192.0.2.5") == e3("192.0.2.0 0.0.0.63", "N", NET_LINE)


def test_pin_strict_lt_gt_and_neq_on_udp_and_tcp_udp() -> None:
    g = grp("service", "SV", "tcp-udp lt 53")
    assert svc_list(g, 52, "udp") == line1(SVC_LINE)
    assert svc_list(g, 53, "udp") == DENY
    assert svc_list(g, 52, "tcp") == line1(SVC_LINE)
    g = grp("service", "SV", "udp gt 53")
    assert svc_list(g, 54, "udp") == line1(SVC_LINE)
    assert svc_list(g, 53, "udp") == DENY
    assert svc_list(g, 54, "tcp") == DENY  # udp only
    g = grp("service", "SV", "udp neq 53")
    assert svc_list(g, 53, "udp") == DENY
    assert svc_list(g, 1, "udp") == line1(SVC_LINE)


def test_pin_ends_of_a_network_range() -> None:
    g = grp("network", "N", "range 198.51.100.250 198.51.100.255")
    assert net_list(g, "198.51.100.249") == DENY
    assert net_list(g, "198.51.100.250") == line1(NET_LINE)
    assert net_list(g, "198.51.100.255") == line1(NET_LINE)


def test_pin_nested_group_expanded() -> None:
    g = grp("network", "N", "group-object INNER") + grp("network", "INNER", "host 192.0.2.10", "192.0.2.64 255.255.255.224")
    assert net_list(g, "192.0.2.10") == line1(NET_LINE)
    assert net_list(g, "192.0.2.95") == line1(NET_LINE)
    assert net_list(g, "192.0.2.96") == DENY


def test_pin_port_names_in_a_service_member() -> None:
    g = grp("service", "SV", "tcp eq www", "udp eq domain")
    assert svc_list(g, 80, "tcp") == line1(SVC_LINE)
    assert svc_list(g, 53, "udp") == line1(SVC_LINE)
    assert svc_list(g, 53, "tcp") == DENY
