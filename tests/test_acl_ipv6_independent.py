"""Independent tests of IPv6 access lists on IOS and IOS-XE in the access-list test (DESIGN.md 90.51, step 2a).

Written from the contract (90.51), the pages, tests/test_acl.py and the model file of piece 1
(tests/test_acl_groups_independent.py) only. The writer never read bogolang/acl.py. The builder
never edits this file: a disagreement goes to the orchestrator with both readings.

Four parts:
- the two golden captures of today (13.5, F6), made once from the code at 2f3953f by the two
  makers below, never made again: tests/acl_golden/ios_plain.json and ipv6_today.json;
- the second evaluator (14.3): a model of IPv6 entries, ref6() written from sections 6, 7, 9, 10
  and 11, a seeded generator, and the comparison with the real test;
- the numbered cases T1 to T64 (14.2) on the fixture F4 and on hand lists (F5);
- the hand pins against the maker's published syntax (14.3.6), cited in each docstring.

Text only: no device, no network, no subprocess.
"""
from __future__ import annotations

import functools
import ipaddress
import json
import pickle
import random
from pathlib import Path
from typing import Any

import pytest

from bogolang.acl import Acl, AclError, acl
from bogolang.device import Config, Device
from bogolang.net import IP

HERE = Path(__file__).resolve().parent
PLAIN = HERE / "acl_golden" / "ios_plain.json"
TODAY = HERE / "acl_golden" / "ipv6_today.json"
F4 = HERE / "acl_real" / "ios-ipv6-sample.cfg"

ACL_SHA256 = "bac5bd036b4ee7d61897380106cbfda8c453131b9745f61195de1bbc74d27d6e"  # bogolang/acl.py at 2f3953f, LF
MADE_FROM = "2f3953f"


# ============================================================== helpers for the real test

def cfg(text: str, platform: str = "iosxe") -> Config:
    return Config(Device(name="r1", ip=IP("192.0.2.1"), platform=platform), text, "")


def outcome_of(fn: Any) -> list[Any]:
    """The outcome in the golden form of 90.50 9.5: ["answer", permitted, number, line], ["AclError", text]
    or ["ValueError", text]. An AclError must be exactly AclError, a ValueError exactly ValueError."""
    try:
        v = fn()
    except AclError as e:
        assert type(e) is AclError, type(e)
        return ["AclError", str(e)]
    except ValueError as e:
        assert type(e) is ValueError, type(e)
        return ["ValueError", str(e)]
    return ["answer", bool(v.permitted), int(v.number), str(v.line)]


def outcome(c: Config, name: str, src: str, dst: str, port: int = 0, protocol: str = "ip", src_port: int = 0) -> list[Any]:
    return outcome_of(lambda: acl(c, name).permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port))


def v6(*entries: str, name: str = "T", platform: str = "iosxe", extra: str = "") -> Config:
    body = "".join(f" {e}\n" for e in entries)
    return cfg(f"hostname r1\n!\n{extra}ipv6 access-list {name}\n{body}!\nend\n", platform)


S1 = "2001:db8:1::1"
S2 = "2001:db8:2::1"


def say(c: Config, src: str = S1, dst: str = S2, port: int = 0, protocol: str = "ip", src_port: int = 0, name: str = "T") -> str:
    """str() of the verdict, or 'AclError: text' / 'ValueError: text' with the exact type."""
    o = outcome(c, name, src, dst, port, protocol, src_port)
    if o[0] == "answer":
        return str(acl(c, name).permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port))
    return f"{o[0]}: {o[1]}"


def hand(a: Acl, src: str, dst: str, port: int = 0, protocol: str = "ip", src_port: int = 0) -> str:
    o = outcome_of(lambda: a.permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port))
    if o[0] == "answer":
        return str(a.permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port))
    return f"{o[0]}: {o[1]}"


def by(n: int, line: str, permit: bool = True) -> str:
    return f"{'permitted' if permit else 'denied'} by line {n}: {line}"


DENY = "denied: implicit deny"


# ============================================================== the sentences of section 11

def m_line(line: str) -> str:
    return f"AclError: The access-list test does not understand this line: {line}"


def m_proto(word: str, line: str) -> str:
    return f"AclError: The access-list test does not know the protocol '{word}' in this line: {line}"


def m_addr(word: str, line: str) -> str:
    return f"AclError: The access-list test cannot read the address '{word}' in this line: {line}"


def m_bits(word: str, line: str) -> str:
    return (f"AclError: The prefix '{word}' has bits set after its length. The access-list test does not know how the "
            f"device reads it. Line: {line}")


def m_word(word: str, line: str) -> str:
    return f"AclError: The access-list test does not understand '{word}' in this line: {line}"


def m_port(word: str, line: str) -> str:
    return f"AclError: The access-list test does not know the port '{word}' in this line: {line}"


def m_short(line: str) -> str:
    return f"AclError: The access-list test cannot read this line, it stops too early: {line}"


def m_ext(line: str, name: str, word: str) -> str:
    return (f"AclError: Line {line!r} of {name} names the IPv6 extension header '{word}' as its protocol. The test cannot "
            f"say which extension headers the traffic carries.")


def m_only(line: str, name: str, proto: str) -> str:
    return (f"AclError: Line {line!r} of {name} decides only {proto} traffic between these addresses. Say which protocol "
            f"you mean, for example protocol=\"tcp\", port=443.")


def m_kind(line: str, name: str, kind: str) -> str:
    return (f"AclError: Line {line!r} of {name} decides only ICMP of kind '{kind}'. The test cannot say which kind of "
            f"ICMP you mean.")


def m_give(line: str, name: str, which: str) -> str:
    return f"AclError: Line {line!r} of {name} decides by port. Give {which}=... to the test."


ND = "where the device may permit ICMP neighbour discovery (nd-na, nd-ns) before the implicit deny."


def m_end_icmp(name: str) -> str:
    return f"AclError: The flow reaches the end of {name}, {ND} The test cannot say which kind of ICMP you mean."


def m_end_ip(name: str) -> str:
    return (f"AclError: The flow reaches the end of {name}, {ND} Say which protocol you mean, for example "
            f"protocol=\"tcp\", port=443.")


def m_empty(name: str) -> str:
    return f"AclError: The IPv6 access list '{name}' has no entry. The access-list test does not know what the device does with it."


def m_order(name: str, upper: str, m: int, lower: str, n: int) -> str:
    return (f"AclError: The entries of the IPv6 access list '{name}' are not written in the order of their sequence "
            f"numbers: {upper!r} (number {m}) stands above {lower!r} (number {n}). The access-list test does not put "
            f"entries in order by itself.")


def m_fam6(name: str) -> str:
    return f"AclError: '{name}' is an IPv6 access list. Ask it with IPv6 addresses."


def m_zone(ip: str) -> str:
    return f"ValueError: The access-list test takes addresses without a zone index, not '{ip}'."


# Today's sentences of the question (observed on 2f3953f with an IPv4 list, before any build).
def v_proto(p: str) -> str:
    return f"ValueError: protocol must be one of ip, tcp, udp, icmp, not '{p}'"


def v_port(p: int) -> str:
    return f"ValueError: a port is a whole number from 0 to 65535, not {p}"


V_NEEDS = 'ValueError: A port needs protocol="tcp" or protocol="udp".'
V_V4ONLY = "ValueError: The access-list test reads IPv4 lists only."


# ============================================================== the model (14.3.1)
#
# An entry: {"kind": "line", "action", "proto" (as written), "src", "sp", "dst", "dp", "icmp" (words),
#            "tail" (words), "seq" (int or None)}  or  {"kind": "raw", "text", "seq": None}.
# An address: ["any"], ["host", n], ["net", n, len], ["bits", n, len] (a bit set after len),
#             ["bad", words, fault_word], ["word", words, w] (object-group, auth).
# A port test: [op, [[word, value or None], ...]]  (None: a name the test does not know).
# A style: {"case": "lower"|"upper", "form": "comp"|"full"}.

MAPPED = {"6": "tcp", "17": "udp", "58": "icmp"}
PROTO6_WORDS = {"ipv6", "tcp", "udp", "icmp", "sctp", "ahp", "esp", "pcp"}
EXT = {"hbh", "ahp", "0", "43", "44", "51", "60", "135", "139", "140", "253", "254"}
WORDS6 = ["auth", "dest-option", "dest-option-type", "dscp", "established", "flow-label", "fragments", "hbh", "log",
          "log-input", "mobility", "mobility-type", "reflect", "routing", "routing-type", "sequence", "time-range",
          "undetermined-transport", "ack", "fin", "psh", "rst", "syn", "urg", "match-all", "match-any", "eq", "neq", "lt",
          "gt", "range"]
OPS = {"eq", "neq", "lt", "gt", "range"}
PORT_NAMES = {"www": 80, "domain": 53, "telnet": 23}  # a part of today's table, observed on IPv4 lines


def is_proto6(w: str) -> bool:
    if w in PROTO6_WORDS:
        return True
    return w.isascii() and w.isdigit() and (w == "0" or not w.startswith("0")) and int(w) <= 255


def fmt(n: int, style: dict[str, Any]) -> str:
    a = ipaddress.IPv6Address(n)
    t = a.exploded if style["form"] == "full" else str(a)
    return t.upper() if style["case"] == "upper" else t


def addr_words(a: list[Any], style: dict[str, Any]) -> list[str]:
    if a[0] == "any":
        return ["any"]
    if a[0] == "host":
        return ["host", fmt(a[1], style)]
    if a[0] in ("net", "bits"):
        return [f"{fmt(a[1], style)}/{a[2]}"]
    return list(a[1])


def port_words(t: list[Any] | None) -> list[str]:
    return [] if not t else [t[0]] + [w for w, _ in t[1]]


def proper(e: dict[str, Any], style: dict[str, Any]) -> str:
    """The entry proper (6.2): without its written sequence number."""
    if e["kind"] == "raw":
        return str(e["text"])
    words = [e["action"], e["proto"]] + addr_words(e["src"], style) + port_words(e["sp"])
    words += addr_words(e["dst"], style) + port_words(e["dp"]) + list(e["icmp"]) + list(e["tail"])
    return " ".join(words)


def written(e: dict[str, Any], style: dict[str, Any]) -> str:
    """The entry as held in Acl.lines (6.6)."""
    return (f"sequence {e['seq']} " if e["seq"] is not None else "") + proper(e, style)


def in_addr(a: list[Any], n: int) -> bool:
    if a[0] == "any":
        return True
    if a[0] == "host":
        return n == a[1]
    return (n ^ a[1]) >> (128 - a[2]) == 0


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
    return bool(vals[0] <= p <= vals[1])


# ============================================================== the evaluator ref6 (14.3.2)

def numbers(entries: list[dict[str, Any]]) -> list[int]:
    """6.4: the written number, or the number of the entry above plus 10 (the first: 10)."""
    out: list[int] = []
    for e in entries:
        out.append(e["seq"] if e["seq"] is not None else (out[-1] if out else 0) + 10)
    return out


def ref6(entries: list[dict[str, Any]], name: str, style: dict[str, Any], q: tuple[str, str, int, str, int]) -> tuple[Any, ...]:
    """("answer", permitted, number, line) or ("refuse", code, "Type: sentence")."""
    src, dst, port, proto, sport = q
    # section 10: the question (the generator asks only ip, tcp, udp, icmp, and ports only with tcp, udp)
    if ":" not in src or ":" not in dst:
        return ("refuse", "M-FAM6", m_fam6(name))
    for a in (src, dst):
        if "%" in a:
            return ("refuse", "M-ZONE", m_zone(a))
    # section 9: no entry, then the order
    if not entries:
        return ("refuse", "M-EMPTY", m_empty(name))
    nums = numbers(entries)
    for i in range(1, len(entries)):
        if nums[i] <= nums[i - 1]:
            return ("refuse", "M-ORDER", m_order(name, written(entries[i - 1], style), nums[i - 1],
                                                 written(entries[i], style), nums[i]))
    s, d = int(ipaddress.IPv6Address(src)), int(ipaddress.IPv6Address(dst))
    for i, e in enumerate(entries, 1):
        line = proper(e, style)
        if e["kind"] == "raw":  # V1
            return ("refuse", "M-LINE", m_line(line))
        word = e["proto"]
        if word == "object-group":  # V2
            return ("refuse", "M-PROTO", m_proto(word, line))
        lp = MAPPED.get(word, word)
        if not (is_proto6(lp) or lp == "hbh"):
            return ("refuse", "M-PROTO", m_proto(word, line))
        if proto != "ip" and lp not in ("ipv6", proto) and lp not in EXT:  # V3
            continue
        for a in (e["src"], e["dst"]):  # V4, V6 (no port over 65535 is generated, so V5 refuses nothing)
            if a[0] == "word":
                return ("refuse", "M-WORD", m_word(a[2], line))
            if a[0] == "bad":
                return ("refuse", "M-ADDR", m_addr(a[2], line))
            if a[0] == "bits":
                return ("refuse", "M-BITS", m_bits(addr_words(a, style)[0], line))
        if not (in_addr(e["src"], s) and in_addr(e["dst"], d)):  # V9
            continue
        for t in (e["sp"], e["dp"]):  # V10
            if t:
                for w, v in t[1]:
                    if v is None:
                        return ("refuse", "M-PORT", m_port(w, line))
        for w in e["tail"]:  # V11
            if w not in ("log", "log-input"):
                return ("refuse", "M-WORD", m_word(w, line))
        if lp in EXT:  # V12
            return ("refuse", "M-EXT", m_ext(line, name, word))
        if proto == "ip" and lp != "ipv6":  # V13
            return ("refuse", "M-ONLY", m_only(line, name, lp))
        if e["icmp"]:  # V14
            return ("refuse", "M-KIND", m_kind(line, name, e["icmp"][0]))
        passed = False
        for t, p, which in ((e["sp"], sport, "src_port"), (e["dp"], port, "port")):  # V15, the source test first
            if t:
                if p == 0:
                    return ("refuse", "M-GIVE", m_give(line, name, which))
                if not port_ok(t, p):
                    passed = True
                    break
        if passed:
            continue
        return ("answer", e["action"] == "permit", i, line)  # V16
    if proto in ("tcp", "udp"):
        return ("answer", False, 0, "implicit deny")
    if proto == "icmp":
        return ("refuse", "M-END-ICMP", m_end_icmp(name))
    return ("refuse", "M-END-IP", m_end_ip(name))


def agrees(want: tuple[Any, ...], got: list[Any]) -> bool:
    if want[0] == "answer":
        return got == ["answer", want[1], want[2], want[3]]
    return f"{got[0]}: {got[1]}" == want[2] if got[0] != "answer" else False


# ============================================================== the generator (14.3.3)

A48 = int(ipaddress.IPv6Address("2001:db8:a::"))
B48 = int(ipaddress.IPv6Address("2001:db8:b::"))
LENGTHS = [0, 32, 48, 56, 64, 96, 120, 127, 128]
PORT_POOL = [0, 0, 0, 22, 23, 53, 79, 80, 81, 443, 1023, 1024, 1025, 5060, 32768, 65535]


def r_num(r: random.Random) -> int:
    return r.choice([A48, B48]) | (r.randrange(4) << 64) | (r.randrange(2) << 8) | r.randrange(1, 6)


def r_addr(r: random.Random) -> list[Any]:
    k = r.random()
    if k < 0.3:
        return ["any"]
    if k < 0.6:
        return ["host", r_num(r)]
    length = r.choice(LENGTHS)
    n = r_num(r)
    return ["net", (n >> (128 - length)) << (128 - length) if length else 0, length]


def r_port(r: random.Random) -> list[Any]:
    if r.random() < 0.25:
        w = r.choice(sorted(PORT_NAMES))
        return [w, PORT_NAMES[w]]
    p = r.choice([22, 23, 53, 80, 443, 1023, 1024, 5060, 32768, 65535])
    return [str(p), p]


def r_test(r: random.Random) -> list[Any]:
    op = r.choice(["eq", "eq", "neq", "lt", "gt", "range"])
    if op == "range":
        a, b = r_port(r), r_port(r)
        if a[1] > b[1]:
            a, b = b, a
        return [op, [a, b]]
    if op == "eq" and r.random() < 0.25:
        return [op, [r_port(r), r_port(r)]]
    if r.random() < 0.04:
        return [op, [["nosuch", None]]]
    return [op, [r_port(r)]]


def r_proto(r: random.Random) -> str:
    k = r.random()
    if k < 0.05:
        return r.choice(["hbh", "ahp", "0", "43", "51", "60"])
    if k < 0.08:
        return r.choice(["ip", "gre"])
    if k < 0.18:
        return r.choice(["sctp", "esp", "pcp", "6", "17", "58", "1", "47", "50"])
    return r.choice(["ipv6", "ipv6", "ipv6", "tcp", "tcp", "tcp", "udp", "udp", "icmp", "icmp"])


def r_entry(r: random.Random) -> dict[str, Any]:
    proto = r_proto(r)
    lp = MAPPED.get(proto, proto)
    e: dict[str, Any] = {"kind": "line", "action": r.choice(["permit", "deny"]), "proto": proto, "src": r_addr(r),
                         "sp": None, "dst": r_addr(r), "dp": None, "icmp": [], "tail": [], "seq": None}
    if lp in ("tcp", "udp"):
        if r.random() < 0.25:
            e["sp"] = r_test(r)
        if r.random() < 0.6:
            e["dp"] = r_test(r)
    if lp == "icmp" and r.random() < 0.25:
        e["icmp"] = r.choice([["echo-request"], ["nd-na"], ["128"], ["1", "4"]])
    if r.random() < 0.10:
        e["tail"].append(r.choice(["log", "log-input"]))
    if r.random() < 0.08:
        pool = [w for w in WORDS6 if w not in ("log", "log-input")]
        if lp in ("tcp", "udp"):
            pool = [w for w in pool if w not in OPS]  # an operator there would open a port test
        e["tail"].append(r.choice(pool))
    return e


QFAULTS = ["bits", "ipv4", "zone", "len064", "object-group", "auth", "seq_end", "bare", "seq_alone", "empty"]


def inject(r: random.Random, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    kind = r.choice(QFAULTS)
    if kind == "empty":
        return []
    e = r.choice(entries)
    if kind in ("bare", "seq_alone"):
        i = entries.index(e)
        text = f"{r.choice([10, 20, 30])} permit ipv6 any any" if kind == "bare" else f"sequence {r.choice([10, 20, 30])}"
        entries[i] = {"kind": "raw", "text": text, "seq": None}
        return entries
    if kind == "seq_end":
        e["tail"] = e["tail"] + ["sequence", "10"]
        return entries
    pos = r.choice(["src", "dst"])
    n = r_num(r)
    if kind == "bits":
        length = r.choice([48, 56, 64, 96, 120])
        e[pos] = ["bits", ((n >> (128 - length)) << (128 - length)) | 1, length]
    elif kind == "ipv4":
        e[pos] = r.choice([["bad", ["host", "192.0.2.1"], "192.0.2.1"], ["bad", ["192.0.2.0/24"], "192.0.2.0/24"]])
    elif kind == "zone":
        t = str(ipaddress.IPv6Address(n))
        e[pos] = r.choice([["bad", ["host", f"{t}%1"], f"{t}%1"], ["bad", [f"{t}%1/128"], f"{t}%1/128"]])
    elif kind == "len064":
        w = f"{ipaddress.IPv6Address((n >> 64) << 64)}/064"
        e[pos] = ["bad", [w], w]
    else:  # object-group, auth
        e[pos] = ["word", ["object-group", "G6"], "object-group"] if kind == "object-group" else ["word", ["auth"], "auth"]
    return entries


def number(r: random.Random, entries: list[dict[str, Any]]) -> None:
    """50 %: a written sequence N on some or all entries; of those one in five out of order or repeated."""
    if r.random() >= 0.5 or not entries:
        return
    every = r.random() < 0.5
    prev = 0
    for e in entries:
        if e["kind"] == "line" and (every or r.random() < 0.5):
            e["seq"] = prev + r.choice([1, 5, 10, 10, 20])
            prev = e["seq"]
        else:
            prev += 10
    if r.random() < 0.2:
        held = [i for i, e in enumerate(entries) if e["seq"] is not None and i > 0]
        if held:
            i = r.choice(held)
            above = numbers(entries)[i - 1]
            entries[i]["seq"] = r.choice([above, max(1, above - r.choice([1, 5, 10]))])


def gen_list(r: random.Random, faults: bool = True) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    entries = [r_entry(r) for _ in range(r.randint(1, 6))]
    if faults and r.random() < 0.10:
        entries = inject(r, entries)
    number(r, entries)
    style = {"case": "upper" if r.random() < 0.2 else "lower", "form": "full" if r.random() < 0.15 else "comp"}
    return entries, style


def render6(r: random.Random, entries: list[dict[str, Any]], style: dict[str, Any], name: str) -> str:
    body = []
    for e in entries:
        if r.random() < 0.05:
            body.append(" remark some words")
        body.append(f" {written(e, style)}")
    return f"ipv6 access-list {name}\n" + "".join(x + "\n" for x in body)


def near(entries: list[dict[str, Any]]) -> list[int]:
    out: list[int] = []
    for e in entries:
        if e["kind"] != "line":
            continue
        for a in (e["src"], e["dst"]):
            if a[0] == "host":
                out += [a[1], a[1] + 1]
            elif a[0] == "net" and a[2] >= 48:
                size = 1 << (128 - a[2])
                out += [a[1], a[1] + size - 1, a[1] + size, a[1] - 1]
    return out


def gen_question(r: random.Random, pool: list[int]) -> tuple[str, str, int, str, int]:
    def one() -> str:
        return str(ipaddress.IPv6Address(r.choice(pool) if pool and r.random() < 0.8 else r_num(r)))
    src, dst = one(), one()
    if r.random() < 0.02:
        bad = r.choice(["192.0.2.7", f"{src}%eth0"])
        if r.random() < 0.5:
            src = bad
        else:
            dst = bad.replace(src, dst)
    proto = r.choice(["ip", "ip", "tcp", "tcp", "tcp", "udp", "udp", "icmp"])
    port = sport = 0
    if proto in ("tcp", "udp"):
        port = r.choice(PORT_POOL)
        sport = r.choice(PORT_POOL) if r.random() < 0.5 else 0
    return src, dst, port, proto, sport


@functools.lru_cache(maxsize=1)
def generate(seed: int, count: int) -> list[tuple[list[dict[str, Any]], dict[str, Any], str, list[tuple[str, str, int, str, int]]]]:
    r = random.Random(seed)
    out = []
    for _ in range(count):
        entries, style = gen_list(r)
        text = "hostname r1\n!\n" + render6(r, entries, style, "T") + "!\nend\n"
        pool = near(entries)
        out.append((entries, style, text, [gen_question(r, pool) for _ in range(5)]))
    return out


# ============================================================== the comparison (14.3.4)

def compare() -> tuple[list[str], int, int, int, set[str]]:
    diffs: list[str] = []
    answers = ends = total = 0
    codes: set[str] = set()
    for entries, style, text, qs in generate(20261207, 1500):
        c = cfg(text)
        for q in qs:
            total += 1
            want = ref6(entries, "T", style, q)
            if want[0] == "answer":
                answers += 1
                if want[2] == 0:
                    ends += 1
            else:
                codes.add(want[1])
            got = outcome(c, "T", *q)
            if not agrees(want, got):
                diffs.append(f"{list(q)} want {want} got {got}\n{text}")
    return diffs, answers, ends, total, codes


@functools.lru_cache(maxsize=1)
def compared() -> tuple[list[str], int, int, int, set[str]]:
    return compare()


def test_generator_is_not_refusing_everything() -> None:
    """14.3.4: at least 2 500 answers and 300 ends with tcp or udp (counted on ref6, true before the build)."""
    _, answers, ends, total, _ = compared()
    assert total == 7500
    assert answers >= 2500, answers
    assert ends >= 300, ends


def test_generator_reaches_every_code() -> None:
    _, _, _, _, codes = compared()
    want = {"M-LINE", "M-PROTO", "M-ADDR", "M-BITS", "M-WORD", "M-PORT", "M-EXT", "M-ONLY", "M-KIND", "M-GIVE",
            "M-END-ICMP", "M-END-IP", "M-EMPTY", "M-ORDER", "M-FAM6", "M-ZONE"}
    assert want <= codes, want - codes


def test_second_evaluator_comparison() -> None:
    """14.3.4: 1 500 lists, 7 500 questions; the code equals ref6, exact sentence and type included."""
    diffs, _, _, total, _ = compared()
    assert total == 7500
    assert not diffs, f"{len(diffs)} differences, first:\n" + "\n".join(diffs[:3])


# ============================================================== the golden of plain IPv4 lines (13.5, H25)

BASES4 = [int(ipaddress.IPv4Address("192.0.2.0")), int(ipaddress.IPv4Address("198.51.100.0"))]
WILDCARDS = ["0.0.0.255", "0.0.0.127", "0.0.0.63", "0.0.0.15", "0.0.0.3", "0.0.0.0"]
PORT_POOL4 = [0, 0, 0, 22, 53, 79, 80, 81, 443, 1023, 1024, 1025, 5060, 65535]


def ip4(n: int) -> str:
    return str(ipaddress.IPv4Address(n))


def r_a4(r: random.Random) -> int:
    return r.choice(BASES4) + r.randrange(256)


def r_addr4(r: random.Random) -> str:
    k = r.random()
    if k < 0.3:
        return "any"
    if k < 0.65:
        return f"host {ip4(r_a4(r))}"
    wc = int(ipaddress.IPv4Address(r.choice(WILDCARDS)))
    return f"{ip4(r_a4(r) & ~wc & 0xFFFFFFFF)} {ip4(wc)}"


def r_port4(r: random.Random) -> str:
    if r.random() < 0.25:
        return r.choice(["www", "domain"])
    return str(r.choice([22, 53, 80, 443, 1023, 1024, 5060, 8080, 65535]))


def r_test4(r: random.Random) -> str:
    op = r.choice(["eq", "eq", "neq", "lt", "gt", "range"])
    if op == "range":
        a, b = sorted([r.choice([22, 53, 80, 443, 1023, 1024, 5060]), r.choice([22, 53, 80, 443, 1023, 1024, 5060])])
        return f"range {a} {b}"
    if op == "eq" and r.random() < 0.25:
        return f"eq {r_port4(r)} {r_port4(r)}"
    if r.random() < 0.04:
        return f"{op} nosuchport"
    return f"{op} {r_port4(r)}"


def r_ext4(r: random.Random) -> str:
    proto = r.choice(["ip", "ip", "tcp", "tcp", "tcp", "udp", "udp", "udp", "icmp", "gre", "esp", "1", "6", "17", "47"])
    norm = {"1": "icmp", "6": "tcp", "17": "udp"}.get(proto, proto)
    words = [r.choice(["permit", "deny"]), proto, r_addr4(r)]
    if norm in ("tcp", "udp") and r.random() < 0.25:
        words.append(r_test4(r))
    words.append(r_addr4(r))
    if norm in ("tcp", "udp") and r.random() < 0.6:
        words.append(r_test4(r))
    if norm == "icmp" and r.random() < 0.25:
        words.append(r.choice(["echo", "echo-reply", "3 4"]))
    k = r.random()
    if k < 0.19:
        words.append("log" if k < 0.1 else "log-input" if k < 0.13 else "log MYTAG" if k < 0.16 else "established")
    return " ".join(words)


def r_std4(r: random.Random) -> str:
    return " ".join([r.choice(["permit", "deny"]), r_addr4(r)] + (["log"] if r.random() < 0.1 else []))


def gen_plain(r: random.Random) -> tuple[str, str]:
    """One configuration of the plain golden: an IPv4 list and one IPv6 block of 1 to 3 lines of section 7."""
    standard = r.random() < 0.15
    lines = [r_std4(r) if standard else r_ext4(r) for _ in range(r.randint(1, 6))]
    form = r.choice(["named", "named_seq", "numbered"])
    if form == "numbered":
        name = str(r.randint(1, 99) if standard else r.randint(100, 199))
        v4 = "".join(f"access-list {name} {x}\n" for x in lines)
    else:
        name = "S" if standard else "T"
        body = "".join(f" {10 * i} {x}\n" if form == "named_seq" else f" {x}\n" for i, x in enumerate(lines, 1))
        v4 = f"ip access-list {'standard' if standard else 'extended'} {name}\n{body}"
    k = r.random()
    asked, v6name = (("ABSENT", "V6-OWN") if k < 0.1 else (name, name) if k < 0.2 else (name, "V6-OWN"))
    entries = [r_entry(r) for _ in range(r.randint(1, 3))]
    number(r, entries)
    style = {"case": "upper" if r.random() < 0.2 else "lower", "form": "full" if r.random() < 0.15 else "comp"}
    block = render6(r, entries, style, v6name)
    parts = [v4, block] if r.random() < 0.5 else [block, v4]
    return f"hostname r1\n!\n{parts[0]}!\n{parts[1]}!\nend\n", asked


def gen_q4(r: random.Random) -> list[Any]:
    proto = r.choice(["ip", "ip", "ip", "tcp", "tcp", "tcp", "udp", "udp", "icmp"])
    port = sport = 0
    if proto in ("tcp", "udp"):
        port = r.choice(PORT_POOL4)
        sport = r.choice(PORT_POOL4) if r.random() < 0.5 else 0
    return [ip4(r_a4(r)), ip4(r_a4(r)), port, proto, sport]


def _make_plain_golden() -> None:
    """Made ONCE, from the code at 2f3953f, before any build (13.5, H25). Never run again."""
    if PLAIN.exists():
        raise SystemExit(f"{PLAIN} exists: the golden is never made again (DESIGN.md 90.51, 13.5)")
    r = random.Random(20261208)
    configs = []
    for _ in range(400):
        text, name = gen_plain(r)
        qs = [gen_q4(r) for _ in range(5)]
        c = cfg(text)
        configs.append({"text": text, "list": name, "rows": [[q, outcome(c, name, *q)] for q in qs[:4]]})
    doc = {"acl_sha256": ACL_SHA256, "made_from": MADE_FROM, "seed": 20261208, "configs": configs}
    data = (json.dumps(doc, separators=(",", ":")) + "\n").encode()
    if len(data) > 1_048_576:
        raise SystemExit(f"the golden would be {len(data)} bytes, over the limit of 1 MB: stop and report")
    PLAIN.write_bytes(data)


def test_plain_golden_shape() -> None:
    g = json.loads(PLAIN.read_text(encoding="utf-8"))
    assert set(g) == {"acl_sha256", "made_from", "seed", "configs"}
    assert (g["acl_sha256"], g["made_from"], g["seed"]) == (ACL_SHA256, MADE_FROM, 20261208)
    assert len(g["configs"]) == 400 and sum(len(c["rows"]) for c in g["configs"]) == 1600
    assert all(set(c) == {"text", "list", "rows"} for c in g["configs"])
    assert all("ipv6 access-list " in c["text"] for c in g["configs"])
    assert PLAIN.stat().st_size <= 1_048_576 and b"\r" not in PLAIN.read_bytes()


def test_plain_golden_every_row_identical() -> None:
    """13.5: every row identical word for word, no exception."""
    g = json.loads(PLAIN.read_text(encoding="utf-8"))
    bad = []
    for c in g["configs"]:
        conf_ = cfg(c["text"])
        for q, out in c["rows"]:
            got = outcome(conf_, c["list"], *q)
            if got != out:
                bad.append((c["list"], q, out, got))
    assert not bad, f"{len(bad)} rows differ, first: {bad[:3]}"


# ============================================================== the golden of today (13.5, the rows of 2.1)

P_V6 = "hostname r1\n!\nipv6 access-list V6\n permit ipv6 any FF02::/124\n!\nend\n"
P_V4 = "hostname r1\n!\nip access-list extended T\n permit ip any any\n!\nip access-list standard S\n permit any\n!\nend\n"
P_BOTH = P_V4.replace("end\n", "") + "ipv6 access-list V6\n sequence 10 permit tcp any any eq www\n!\nend\n"
P_SAME = "ip access-list extended X\n permit ip any any\n!\nipv6 access-list X\n deny ipv6 any any\n!\n"
P_J6 = ("set firewall family inet6 filter F6 term t1 from next-header tcp\n"
        "set firewall family inet6 filter F6 term t1 then accept\n")
P_J4 = ("set firewall family inet filter F4 term t1 from source-address 192.0.2.0/24\n"
        "set firewall family inet filter F4 term t1 then accept\n"
        "set firewall family inet filter F4X term t1 from source-address 2001:db8::/32\n"
        "set firewall family inet filter F4X term t1 then accept\n")
Q4 = ["192.0.2.1", "192.0.2.2", 0, "ip", 0]


def _c(case: str, text: str, name: str, platform: str = "iosxe", question: list[Any] | None = None) -> dict[str, Any]:
    row: dict[str, Any] = {"case": case, "source": "config", "text": text, "platform": platform,
                           "call": "acl" if question is None else "permits", "name": name}
    if question is not None:
        row["question"] = question
    return row


def _h(case: str, kind: str, lines: list[str], question: list[Any] | None) -> dict[str, Any]:
    row: dict[str, Any] = {"case": case, "source": "hand", "kind": kind, "lines": lines,
                           "call": "repr" if question is None else "permits", "name": "H"}
    if question is not None:
        row["question"] = question
    return row


TODAY_ROWS = [
    _c("A1", P_V6, "V6"), _c("A2", P_V6, "v6"), _c("A3", P_V6, "NOPE"), _c("A4", P_BOTH, "NOPE"), _c("A5", P_SAME, "X"),
    _c("A6", P_V6, "V6", "ios"), _c("A7", "ipv6 access-list 101\n permit ipv6 any any\n", "101"), _c("A8", P_BOTH, "V6"),
    _c("A9", P_V6, " V6 "),
    _c("B1", P_V4, "T", question=["2001:db8::1", "192.0.2.10", 0, "ip", 0]),
    _c("B2", P_V4, "T", question=["192.0.2.10", "2001:db8::1", 0, "ip", 0]),
    _c("B3", P_V4, "T", question=["2001:db8::1", "2001:db8::2", 0, "ip", 0]),
    _c("B4", P_V4, "S", question=["2001:db8::1", "192.0.2.10", 0, "ip", 0]),
    _c("B5", P_V4, "T", question=["2001:db8::1", "2001:db8::2", 80, "tcp", 0]),
    _c("B6", P_V4, "T", question=["192.0.2.1", "192.0.2.2", 0, "ipv6", 0]),
    _c("B7", P_V4, "T", question=["192.0.2.1", "192.0.2.2", 0, "icmpv6", 0]),
    _c("B8", P_V4, "T", question=["2001:db8::1", "192.0.2.2", 0, "ipv6", 0]),
    _c("B9", P_V4, "T", question=["2001:db8::1", "192.0.2.2", 70000, "ip", 0]),
    _h("C1", "extended", ["permit ipv6 any any"], Q4),
    _h("C2", "extended", ["permit ipv6 any any"], ["2001:db8::1", "2001:db8::2", 0, "ip", 0]),
    _h("C3", "extended", ["permit ip host 2001:db8::1 any"], Q4),
    _h("C4", "extended", ["permit ip 2001:db8::/32 any"], Q4),
    _h("C5", "extended", ["permit tcp any any eq www", "sequence 20 permit ip any any"], ["192.0.2.1", "192.0.2.2", 80, "tcp", 0]),
    _h("C6", "extended", ["permit tcp any any eq www", "sequence 20 permit ip any any"], ["192.0.2.1", "192.0.2.2", 81, "tcp", 0]),
    _h("C7", "ipv6", ["permit ipv6 any any"], Q4),
    _h("C8", "extended", ["permit ipv6 any any"], None),
    _c("D1", "ip access-list extended T\n permit ip host 2001:db8::1 any\n permit ip any any\n", "T", question=Q4),
    _c("D2", "ip access-list extended T\n permit ipv6 any any\n", "T", question=Q4),
    _c("D3", "ip access-list extended T\n permit ipv6 any any\n", "T", question=["192.0.2.1", "192.0.2.2", 80, "tcp", 0]),
    _c("J1", P_J6, "F6", "junos"), _c("J2", P_J6, "NOPE", "junos"),
    _c("J3", P_J4, "F4", "junos", ["2001:db8::1", "192.0.2.1", 0, "ip", 0]),
    _c("J4", P_J4, "F4X", "junos", Q4),
    _c("J5", P_J6.replace("F6", "F4") + P_J4, "F4", "junos", Q4),
]

# 13.5: the rows whose new outcome is written by hand; every other row keeps today's.
TODAY_MOVED = {
    "A1": ["acl", "Acl(V6, ipv6, 1 lines)", ["permit ipv6 any FF02::/124"]],
    "A6": ["acl", "Acl(V6, ipv6, 1 lines)", ["permit ipv6 any FF02::/124"]],
    "A7": ["acl", "Acl(101, ipv6, 1 lines)", ["permit ipv6 any any"]],
    "A8": ["acl", "Acl(V6, ipv6, 1 lines)", ["sequence 10 permit tcp any any eq www"]],
    "A9": ["acl", "Acl(V6, ipv6, 1 lines)", ["permit ipv6 any FF02::/124"]],
    "C7": ["AclError", "'H' is an IPv6 access list. Ask it with IPv6 addresses."],
    "J1": ["acl", "Acl(F6, filter6, 1 terms)", ["t1"]],
}


def run_today(row: dict[str, Any]) -> list[Any]:
    if row["source"] == "hand":
        a = Acl(row["name"], row["kind"], list(row["lines"]))
        if row["call"] == "repr":
            return ["repr", repr(a)]
    else:
        c = cfg(row["text"], row["platform"])
        if row["call"] == "acl":
            try:
                got = acl(c, row["name"])
            except AclError as e:
                assert type(e) is AclError
                return ["AclError", str(e)]
            except ValueError as e:
                assert type(e) is ValueError
                return ["ValueError", str(e)]
            return ["acl", repr(got), list(got.lines)]
        a = None
    q = row["question"]

    def ask() -> Any:
        target = a if a is not None else acl(cfg(row["text"], row["platform"]), row["name"])
        return target.permits(IP(q[0]), IP(q[1]), port=q[2], protocol=q[3], src_port=q[4])
    return outcome_of(ask)


def _make_today_golden() -> None:
    """Made ONCE, from the code at 2f3953f, before any build (13.5, H25). Never run again."""
    if TODAY.exists():
        raise SystemExit(f"{TODAY} exists: the golden is never made again (DESIGN.md 90.51, 13.5)")
    rows = [dict(row, outcome=run_today(row)) for row in TODAY_ROWS]
    doc = {"acl_sha256": ACL_SHA256, "made_from": MADE_FROM, "rows": rows}
    TODAY.write_bytes((json.dumps(doc, indent=1) + "\n").encode())


def _today() -> dict[str, Any]:
    return json.loads(TODAY.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def test_today_golden_shape() -> None:
    g = _today()
    assert (g["acl_sha256"], g["made_from"]) == (ACL_SHA256, MADE_FROM)
    cases = [row["case"] for row in g["rows"]]
    assert cases == [f"A{i}" for i in range(1, 10)] + [f"B{i}" for i in range(1, 10)] + [f"C{i}" for i in range(1, 9)] \
        + ["D1", "D2", "D3"] + [f"J{i}" for i in range(1, 6)]
    assert b"\r" not in TODAY.read_bytes()


def test_today_golden_rows_that_stay() -> None:
    """13.5: every row but A1, A6, A7, A8, A9, C7 and J1 (J1: DESIGN.md 90.52) identical word for word."""
    bad = []
    for row in _today()["rows"]:
        if row["case"] in TODAY_MOVED:
            continue
        got = run_today(row)
        if got != row["outcome"]:
            bad.append((row["case"], row["outcome"], got))
    assert not bad, bad


@pytest.mark.parametrize("case", sorted(TODAY_MOVED))
def test_today_golden_rows_that_move(case: str) -> None:
    """13.5: the new outcome written by hand in the contract."""
    row = next(x for x in _today()["rows"] if x["case"] == case)
    assert run_today(row) == TODAY_MOVED[case]


# ============================================================== the cases on F4 (14.2)

@functools.lru_cache(maxsize=2)
def f4(platform: str = "iosxe") -> Config:
    return cfg(F4.read_text(encoding="utf-8"), platform)


E = "EDGE6-IN"
L = "LINK-IPV6-ROUTING"
C = "2001:db8:c::5"


def e4(src: str, dst: str, port: int = 0, protocol: str = "ip", src_port: int = 0) -> str:
    return say(f4(), src, dst, port, protocol, src_port, name=E)


def link(dst: str, port: int = 0, protocol: str = "ip", platform: str = "iosxe") -> str:
    return say(f4(platform), "2001:db8:f::1", dst, port, protocol, name=L)


def test_f4_fixture_as_written() -> None:
    """F4 is word for word the text of 14.1, documentation addresses only, LF line ends."""
    raw = F4.read_bytes()
    assert b"\r" not in raw and raw.endswith(b"end\n")
    assert raw.count(b"\n") == 23


def test_t01_acl_on_f4() -> None:
    a = acl(f4(), E)
    assert isinstance(a, Acl)
    assert (repr(a), a.kind, len(a.lines)) == ("Acl(EDGE6-IN, ipv6, 11 lines)", "ipv6", 11)
    assert a.lines[2] == "sequence 25 deny tcp any host 2001:db8:b::10 eq telnet log"


def test_t02() -> None:
    assert e4("2001:db8:a::1", "2001:db8:b::10", 22, "tcp") == by(1, "permit tcp 2001:DB8:A::/48 host 2001:DB8:B::10 eq 22")


def test_t03() -> None:
    assert e4(C, "2001:db8:b::10", 22, "tcp") == DENY


def test_t04_upper_case_in_the_question() -> None:
    """Hand pin 14.3.6: upper and lower case are the same address (S18; [I] prints upper case as entered)."""
    assert e4(C, "2001:DB8:B::10", 80, "tcp") == by(2, "permit tcp any host 2001:db8:b::10 eq www")


def test_t05() -> None:
    assert e4(C, "2001:db8:b::10", 23, "tcp") == by(3, "deny tcp any host 2001:db8:b::10 eq telnet log", False)


def test_t06() -> None:
    assert e4(C, "2001:db8:b::53", 53, "udp") == by(4, "permit udp any host 2001:db8:b::53 eq domain")


def test_t07() -> None:
    assert e4(C, "2001:db8:b::10", protocol="icmp") == m_kind("permit icmp any 2001:db8:b::/64 echo-request", E, "echo-request")


def test_t08() -> None:
    assert e4(C, "2001:db8:d::1", protocol="icmp") == m_kind("permit icmp any any nd-na", E, "nd-na")


def test_t09() -> None:
    assert e4("2001:db8:bad::1", "2001:db8:d::1", 80, "tcp") == by(8, "deny ipv6 2001:db8:bad::/48 any log-input", False)


def test_t10_only_before_kind() -> None:
    assert e4(C, "2001:db8:b::1") == m_only("permit icmp any 2001:db8:b::/64 echo-request", E, "icmp")


def test_t11() -> None:
    assert e4(C, "2001:db8:b::20", 443, "tcp") == m_word("established", "permit tcp any host 2001:db8:b::20 established")


def test_t12() -> None:
    assert e4(C, "2001:db8:b::20", 53, "udp") == DENY


def test_t13() -> None:
    line = "permit udp any range 1024 65535 host 2001:db8:b::30 eq 5060"
    assert e4(C, "2001:db8:b::30", 5060, "udp", 40000) == by(11, line)
    assert e4(C, "2001:db8:b::30", 5060, "udp", 0) == m_give(line, E, "src_port")
    assert e4(C, "2001:db8:b::30", 5060, "udp", 53) == DENY


def test_t14() -> None:
    assert e4(C, "2001:db8:d::1", 80, "tcp") == DENY


def test_t15() -> None:
    assert e4(C, "2001:db8:d::1") == m_only("permit icmp any any nd-na", E, "icmp")


def test_t16_link_list_upper_case() -> None:
    """Hand pin 14.3.6: the upper-case prefix FF02::/124 of the real form matches lower and upper questions."""
    want = by(1, "permit ipv6 any FF02::/124")
    assert link("ff02::5") == want
    assert link("FF02::A", 80, "tcp") == want
    assert link("ff02::f", 521, "udp") == want


def test_t17_the_end_of_the_list() -> None:
    """Hand pin 14.3.6 (end table, section 9): tcp and udp are denied; icmp and ip are refused, since IOS adds
    permit icmp any any nd-na and nd-ns before the implicit deny ipv6 any any ([A], [B], [C], S9)."""
    assert link("ff02::10", 80, "tcp") == DENY
    assert link("ff02::10", 53, "udp") == DENY
    assert link("ff02::10", protocol="icmp") == m_end_icmp(L)
    assert link("ff02::10") == m_end_ip(L)


def test_t18_family() -> None:
    assert say(f4(), "192.0.2.5", "198.51.100.5", name=L) == m_fam6(L)
    assert say(f4(), "2001:db8:f::1", "192.0.2.5", name=L) == m_fam6(L)


def test_t19_ipv4_list_with_ipv6_question() -> None:
    assert say(f4(), "2001:db8::1", "192.0.2.10", name="V4-IN") == V_V4ONLY


# ============================================================== hand cases (F5, 14.2)

def test_t20_order_down() -> None:
    """Hand pin 14.3.6 (order, H33)."""
    c = v6("sequence 20 permit tcp any any eq 22", "sequence 10 deny tcp any any eq 22")
    assert say(c, port=22, protocol="tcp") == m_order("T", "sequence 20 permit tcp any any eq 22", 20,
                                                       "sequence 10 deny tcp any any eq 22", 10)


def test_t21_unnumbered_gets_above_plus_ten() -> None:
    """Hand pin 14.3.6: an entry with no number is the number above plus 10 ([I], S15); never sorted."""
    c = v6("sequence 20 permit tcp any any eq 22", "deny tcp any any eq 22")
    assert say(c, port=22, protocol="tcp") == by(1, "permit tcp any any eq 22")


def test_t22_sequence_at_the_end() -> None:
    """Hand pin 14.3.6: the published example 'permit udp any any sequence 10' ([B], S15b) is the show layout."""
    line = "permit tcp any any eq 22 sequence 10"
    assert say(v6(line), port=22, protocol="tcp") == m_word("sequence", line)
    line = "permit udp any any sequence 10"
    assert say(v6(line), port=53, protocol="udp") == m_word("sequence", line)


def test_t23_bare_number_and_sequence_alone() -> None:
    assert say(v6("10 permit ipv6 any any")) == m_line("10 permit ipv6 any any")
    assert say(v6("sequence 10")) == m_line("sequence 10")


def test_t24_evaluate() -> None:
    assert say(v6("evaluate REFLECTOUT")) == m_line("evaluate REFLECTOUT")


def test_t25_remarks() -> None:
    c = v6("remark x", "sequence 5 remark y", "permit ipv6 any any")
    assert say(c) == by(1, "permit ipv6 any any")
    assert acl(c, "T").lines == ["permit ipv6 any any"]


def test_t26_empty() -> None:
    for c in (v6("remark x"), v6()):
        assert say(c, port=22, protocol="tcp") == m_empty("T")
        assert len(acl(c, "T").lines) == 0


@pytest.mark.parametrize("p", ["ip", "gre", "icmpv6", "06", "256", "object-group"])
def test_t27_protocols_not_known(p: str) -> None:
    assert say(v6(f"permit {p} any any", "deny ipv6 any any"), port=22, protocol="tcp") == m_proto(p, f"permit {p} any any")


def test_t28_numbers_6_17_58() -> None:
    """Hand pin 14.3.6: 6, 17 and 58 are TCP, UDP and ICMPv6 (H10, next-header values)."""
    c = v6("permit 6 any any eq 22")
    assert say(c, port=22, protocol="tcp") == by(1, "permit 6 any any eq 22")
    assert say(c, port=23, protocol="tcp") == DENY
    assert say(v6("permit 58 any any"), protocol="icmp") == by(1, "permit 58 any any")
    assert say(v6("permit 17 any any eq 53"), port=53, protocol="udp") == by(1, "permit 17 any any eq 53")


def test_t29_one_is_not_icmpv6() -> None:
    """Hand pin 14.3.6: 1 is ICMP for IPv4, another protocol in an IPv6 list (H10)."""
    c = v6("permit 1 any any", "deny ipv6 any any")
    assert say(c, protocol="icmp") == by(2, "deny ipv6 any any", False)
    assert say(c) == m_only("permit 1 any any", "T", "1")


@pytest.mark.parametrize("p", ["sctp", "esp", "pcp", "50"])
def test_t30_other_protocols(p: str) -> None:
    assert say(v6(f"permit {p} any any", "deny ipv6 any any"), port=22, protocol="tcp") == by(2, "deny ipv6 any any", False)


def test_t30_ahp() -> None:
    """Hand pin 14.3.6: the device finds TCP past the authentication header ([B], S15b, S22b)."""
    c = v6("permit ahp any any", "deny ipv6 any any")
    assert say(c, port=22, protocol="tcp") == m_ext("permit ahp any any", "T", "ahp")


@pytest.mark.parametrize("p", ["hbh", "0", "43", "44", "51", "60", "135"])
def test_t31_extension_headers(p: str) -> None:
    """Hand pin 14.3.6 for 51 (AH, [B]); the rest from IANA 'IPv6 Extension Header Types' (H11)."""
    line = f"permit {p} any any"
    assert say(v6(line, "permit ipv6 any any"), port=22, protocol="tcp") == m_ext(line, "T", p)


def test_t32_addresses_before_ext() -> None:
    c = v6("permit hbh host 2001:db8:9::9 any", "permit ipv6 any any")
    assert say(c, port=22, protocol="tcp") == by(2, "permit ipv6 any any")


@pytest.mark.parametrize("w", ["fragments", "routing", "routing-type 0", "hbh", "mobility", "mobility-type 5",
                               "dest-option-type 201", "flow-label 7", "dscp 46", "time-range WORK", "reflect R",
                               "undetermined-transport", "log extra"])
def test_t33_matchers(w: str) -> None:
    line = f"permit ipv6 any any {w}"
    word = "extra" if w == "log extra" else w.split()[0]
    assert say(v6(line, "deny ipv6 any any"), port=22, protocol="tcp") == m_word(word, line)


@pytest.mark.parametrize("w", ["ack", "syn", "established"])
def test_t34_tcp_flags(w: str) -> None:
    line = f"permit tcp any any eq 22 {w}"
    assert say(v6(line), port=22, protocol="tcp") == m_word(w, line)


@pytest.mark.parametrize("w", ["log", "log-input"])
def test_t35_log(w: str) -> None:
    line = f"permit tcp any any eq 22 {w}"
    assert say(v6(line), port=22, protocol="tcp") == by(1, line)


def test_t36() -> None:
    c = v6("permit tcp host 2001:db8:9::9 any eq 22 established", "deny ipv6 any any")
    assert say(c, port=22, protocol="tcp") == by(2, "deny ipv6 any any", False)


def test_t37_icmp_kinds() -> None:
    """Hand pin 14.3.6: icmp in an IPv6 list is ICMPv6; its kinds are those of [B] (S12)."""
    for line, kind in (("permit icmp any any 128", "128"), ("permit icmp any any 1 4", "1"),
                       ("permit icmp any any router-solicitation", "router-solicitation")):
        assert say(v6(line, "deny ipv6 any any"), protocol="icmp") == m_kind(line, "T", kind)
    assert say(v6("permit icmp any any log", "deny ipv6 any any"), protocol="icmp") == by(1, "permit icmp any any log")


def test_t38() -> None:
    line = "permit icmp any any dscp 46"
    assert say(v6(line), protocol="icmp") == m_word("dscp", line)


def test_t39_prefix_arithmetic() -> None:
    """Hand pin 14.3.6: /48, /0, a full form in upper case, /128 (S16: X/prefix-length, any is ::/0)."""
    line = "permit ipv6 2001:db8:1::/48 any"
    assert say(v6(line), "2001:db8:1:ffff::1", port=22, protocol="tcp") == by(1, line)
    assert say(v6(line), "2001:db8:2::1", port=22, protocol="tcp") == DENY
    line = "permit ipv6 ::/0 any"
    assert say(v6(line), port=22, protocol="tcp") == by(1, line)
    line = "permit ipv6 host 2001:0DB8:0001:0000:0000:0000:0000:0001 any"
    assert say(v6(line), "2001:db8:1::1", port=22, protocol="tcp") == by(1, line)
    line = "permit ipv6 2001:db8:1::1/128 any"
    assert say(v6(line), "2001:db8:1::1", port=22, protocol="tcp") == by(1, line)
    assert say(v6(line), "2001:db8:1::2", port=22, protocol="tcp") == DENY


def test_t39_prefix_127() -> None:
    """Hand pin 14.3.6: /127 holds two addresses."""
    line = "permit ipv6 2001:db8:1::/127 any"
    assert say(v6(line), "2001:db8:1::1", port=22, protocol="tcp") == by(1, line)
    assert say(v6(line), "2001:db8:1::2", port=22, protocol="tcp") == DENY


def test_t40_mapped() -> None:
    line = "permit ipv6 any ::ffff:192.0.2.0/120"
    assert say(v6(line), dst="::ffff:192.0.2.9", port=22, protocol="tcp") == by(1, line)
    assert say(v6(line), dst="::ffff:198.51.100.9", port=22, protocol="tcp") == DENY


@pytest.mark.parametrize("a,word", [("2001:db8::1", "2001:db8::1"), ("host 192.0.2.1", "192.0.2.1"),
                                    ("192.0.2.0/24", "192.0.2.0/24"), ("2001:db8:: /32", "2001:db8::"),
                                    ("2001:db8::1%1/128", "2001:db8::1%1/128"), ("2001:db8::/129", "2001:db8::/129"),
                                    ("2001:db8::/064", "2001:db8::/064"), ("2001:db8::/+32", "2001:db8::/+32"),
                                    ("2001:db8:: 2001:db8::1", "2001:db8::")])
def test_t41_not_readable(a: str, word: str) -> None:
    line = f"permit ipv6 {a} any"
    assert say(v6(line, "permit ipv6 any any"), port=22, protocol="tcp") == m_addr(word, line)


def test_t42_bits() -> None:
    line = "permit ipv6 2001:db8::1/32 any"
    assert say(v6(line, "permit ipv6 any any"), port=22, protocol="tcp") == m_bits("2001:db8::1/32", line)


@pytest.mark.parametrize("a,word", [("object-group G", "object-group"), ("auth", "auth")])
def test_t43_source_words(a: str, word: str) -> None:
    line = f"permit ipv6 {a} any"
    assert say(v6(line, "permit ipv6 any any"), port=22, protocol="tcp") == m_word(word, line)


def test_t44_v6_service_group() -> None:
    c = v6("permit object-group SVC any any", extra="object-group v6-service SVC\n tcp eq 22\n!\n")
    assert say(c, port=22, protocol="tcp") == m_proto("object-group", "permit object-group SVC any any")


def test_t45_hand_built_ipv6() -> None:
    h = Acl("H", "ipv6", ["permit ipv6 any any"])
    assert hand(h, "2001:db8::1", "2001:db8::2") == by(1, "permit ipv6 any any")
    assert hand(h, "192.0.2.1", "192.0.2.2") == m_fam6("H")
    # 13.2: the one answer that changes (0.2.0 answered "permitted by line 1" to both)
    assert hand(Acl("X", "ipv6", ["permit ip any any"]), "192.0.2.1", "198.51.100.1") == m_fam6("X")
    assert hand(Acl("X", "ipv6", ["permit tcp any any eq 22"]), "192.0.2.1", "198.51.100.1", 22, "tcp") == m_fam6("X")


def test_t46_extended_hand_list_unchanged() -> None:
    h = Acl("H", "extended", ["permit ipv6 any any"])
    assert hand(h, "192.0.2.1", "192.0.2.2") == m_proto("ipv6", "permit ipv6 any any")
    assert hand(h, "2001:db8::1", "2001:db8::2") == V_V4ONLY


def test_t47_question_checks() -> None:
    c = v6("permit ipv6 any any")
    assert say(c, "2001:db8::1", "2001:db8::2", protocol="ipv6") == v_proto("ipv6")
    assert say(c, "2001:db8::1", "192.0.2.1") == m_fam6("T")
    assert say(c, "2001:db8::1%eth0", "2001:db8::2") == m_zone("2001:db8::1%eth0")
    assert say(c, "2001:db8::1", "2001:db8::2", 70000, "tcp") == v_port(70000)
    assert say(c, "2001:db8::1", "2001:db8::2", 80, "icmp") == V_NEEDS


def test_t48_order_of_question_checks() -> None:
    c = v6("permit ipv6 any any")
    assert say(c, "192.0.2.1", S2, protocol="ipv6") == v_proto("ipv6")
    assert say(c, "192.0.2.1", S2, 70000, "tcp") == m_fam6("T")


def test_t49_same_name_both_families() -> None:
    c = cfg("hostname r1\n!\nip access-list extended X\n permit ip any any\n!\nipv6 access-list X\n deny ipv6 any any\n!\nend\n")
    assert repr(acl(c, "X")).startswith("Acl(X, extended, ")


def test_t50_names() -> None:
    c = v6("permit ipv6 any any", name="V6")
    for n in ("v6", "NOPE"):
        assert outcome_of(lambda n=n: acl(c, n).permits(IP(S1), IP(S2))) == [
            "ValueError", f"There is no access list '{n}' in the configuration of r1. Lists found: none."]


def test_t51_two_blocks_joined() -> None:
    c = cfg("hostname r1\n!\nipv6 access-list T\n deny tcp any any eq 22\n!\nipv6 access-list T\n permit ipv6 any any\n!\nend\n")
    assert say(c, port=22, protocol="tcp") == by(1, "deny tcp any any eq 22", False)
    assert say(c, port=23, protocol="tcp") == by(2, "permit ipv6 any any")


def test_t52_ports() -> None:
    """Hand pin 14.3.6: range both ends, neq, lt and gt strict ([B], S19); a full-width port is a name (H32)."""
    def p(line: str, port: int, proto: str = "tcp") -> str:
        return say(v6(line), port=port, protocol=proto)
    line = "permit tcp any any range 20 21"
    assert [p(line, 20), p(line, 21), p(line, 22)] == [by(1, line), by(1, line), DENY]
    line = "permit tcp any any neq 80"
    assert [p(line, 80), p(line, 81)] == [DENY, by(1, line)]
    line = "permit tcp any any lt 1024"
    assert [p(line, 1023), p(line, 1024)] == [by(1, line), DENY]
    line = "permit udp any any gt 1023"
    assert [p(line, 1024, "udp"), p(line, 1023, "udp")] == [by(1, line), DENY]
    assert p("permit tcp any any eq nosuch", 22) == m_port("nosuch", "permit tcp any any eq nosuch")
    full = "２２"
    line = f"permit tcp any any eq {full}"
    assert p(line, 22) == m_port(full, line)


def test_t52_port_names_of_the_table() -> None:
    """Hand pin 14.3.6: the port table of IPv4 lines (H26): www, telnet, domain."""
    assert say(v6("permit tcp any any eq www"), port=80, protocol="tcp") == by(1, "permit tcp any any eq www")
    assert say(v6("permit tcp any any eq telnet"), port=23, protocol="tcp") == by(1, "permit tcp any any eq telnet")
    assert say(v6("permit udp any any eq domain"), port=53, protocol="udp") == by(1, "permit udp any any eq domain")


def test_t53_give() -> None:
    assert say(v6("permit tcp any any eq 22"), protocol="tcp") == m_give("permit tcp any any eq 22", "T", "port")


def test_t54_short() -> None:
    assert say(v6("permit tcp any"), port=22, protocol="tcp") == m_short("permit tcp any")


def test_t55_verdict() -> None:
    v = acl(f4(), L).permits(IP("2001:db8:f::1"), IP("ff02::5"))
    assert str(v) == "permitted by line 1: permit ipv6 any FF02::/124" and bool(v) is True
    assert v.line == "permit ipv6 any FF02::/124" and v.number == 1


def test_t56_pickle() -> None:
    a = pickle.loads(pickle.dumps(acl(f4(), E)))
    b = pickle.loads(pickle.dumps(acl(f4(), L)))
    assert repr(a) == "Acl(EDGE6-IN, ipv6, 11 lines)"
    assert str(a.permits(IP("2001:db8:a::1"), IP("2001:db8:b::10"), port=22, protocol="tcp")) == \
        by(1, "permit tcp 2001:DB8:A::/48 host 2001:DB8:B::10 eq 22")
    assert str(b.permits(IP("2001:db8:f::1"), IP("ff02::10"), port=80, protocol="tcp")) == DENY
    assert outcome_of(lambda: b.permits(IP("2001:db8:f::1"), IP("ff02::10"), protocol="icmp")) == ["AclError", m_end_icmp(L)[10:]]
    # 12: no new attribute in an instance's dict
    assert sorted(acl(f4(), E).__dict__) == ["_groups", "kind", "lines", "name"]


def test_t57_ipv4_list_beside_ipv6_lists() -> None:
    assert say(f4(), "203.0.113.5", "192.0.2.10", 80, "tcp", name="V4-IN") == by(1, "permit tcp any host 192.0.2.10 eq www")


def test_t58_explicit_deny_at_the_end() -> None:
    c = v6("deny ipv6 any any")
    for s, d in ((S1, S2), ("2001:db8:a::1", "ff02::1"), ("::", "::1")):
        assert say(c, s, d, protocol="icmp") == by(1, "deny ipv6 any any", False)


def test_t59_quote_in_a_line() -> None:
    line = "permit tcp any any eq 22 time-range it's"
    assert say(v6(line), port=22, protocol="tcp") == m_word("time-range", line)
    line = "permit icmp any any it's"
    got = say(v6(line), protocol="icmp")
    assert got == m_kind(line, "T", "it's")
    assert "\"permit icmp any any it's\"" in got


@pytest.mark.parametrize("platform", ["ios", "iosxe"])
def test_t60_platforms(platform: str) -> None:
    assert say(f4(platform), "2001:db8:a::1", "2001:db8:b::10", 22, "tcp", name=E) == \
        by(1, "permit tcp 2001:DB8:A::/48 host 2001:DB8:B::10 eq 22")
    assert link("ff02::10", 80, "tcp", platform) == DENY
    assert link("ff02::10", protocol="icmp", platform=platform) == m_end_icmp(L)
    assert link("ff02::10", platform=platform) == m_end_ip(L)


def test_t61_auth_after_the_destination() -> None:
    """Hand pin 14.3.6: 'permit tcp any any auth sequence 20' is published in [B] (S15b, S22)."""
    for line in ("permit tcp any any auth", "permit tcp any any auth sequence 20"):
        assert say(v6(line, "permit ipv6 any any"), port=22, protocol="tcp") == m_word("auth", line)


T62_LINES = ("permit tcp host 2001:db8:9::1 any eq 22", "permit tcp any any eq 22", "sequence 15 deny tcp host 2001:db8:1::1 any eq 22")


def test_t62_planned_file_out_of_order() -> None:
    """Hand pin 14.3.6: entries numbered 10, 20, 15 by 6.4 ([I]); refused, never reordered."""
    c = v6(*T62_LINES)
    want = m_order("T", "permit tcp any any eq 22", 20, "sequence 15 deny tcp host 2001:db8:1::1 any eq 22", 15)
    assert say(c, "2001:db8:1::1", port=22, protocol="tcp") == want
    assert say(c, "2001:db8:9::1", port=22, protocol="tcp") == want


def test_t63_equal_numbers() -> None:
    c = v6("sequence 10 permit tcp any any eq 22", "sequence 10 deny tcp any any eq 22")
    assert say(c, port=22, protocol="tcp") == m_order("T", "sequence 10 permit tcp any any eq 22", 10,
                                                       "sequence 10 deny tcp any any eq 22", 10)


def test_t64_device_order() -> None:
    """Hand pin 14.3.6: 10, 15, 25 go up; the written number stays in Acl.lines (H31)."""
    c = v6(T62_LINES[0], T62_LINES[2], T62_LINES[1])
    assert say(c, "2001:db8:1::1", port=22, protocol="tcp") == by(2, "deny tcp host 2001:db8:1::1 any eq 22", False)
    assert acl(c, "T").lines[1] == "sequence 15 deny tcp host 2001:db8:1::1 any eq 22"


def test_v5_port_number_over_65535_in_a_line() -> None:
    """V5: a port number over 65535 in the line raises M-PORT when it is read, before the addresses are judged."""
    line = "permit tcp host 2001:db8:9::9 any eq 70000"
    assert say(v6(line, "permit ipv6 any any"), port=22, protocol="tcp") == m_port("70000", line)
