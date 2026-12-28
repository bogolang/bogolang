"""Independent tests of the Junos `family inet6` filter in the access-list test (DESIGN.md 90.52).

Written from the contract only (90.52, and 90.51 where it points), never from bogolang/junosacl.py.
- the golden of today's `family inet` answers, made ONCE from the code at c347b8c (bogolang/ identical
  to 7e884e6) before any build, never made again: tests/acl_golden/junos_inet.json (14.3, J-F3);
- the fixtures J-F1 and J-F2 of a virtual Junos switch (15.1), and the questions FQ0 to FQ32 on their
  variants V0 to V5 (15.2);
- the hand cases J-T1 to J-T22 (15.3), whole sentences and exact types;
- a second evaluator `ref6` on a model of a filter, compared with the code on random inet6 filters
  (15.4, J-T26), and braces against set form (J-T27).
Every message is in the block MSG below, so that a ruling on a wording is changed in one place.
"""
from __future__ import annotations

import ipaddress
import itertools
import json
import pickle
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from bogolang.acl import AclError, acl
from bogolang.confobj import load_config
from bogolang.device import Config, Device
from bogolang.net import IP

HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "acl_golden" / "junos_inet.json"
J_F1 = HERE / "junos_real" / "inet6" / "filter_display_set.txt"
J_F2 = HERE / "junos_real" / "inet6" / "filter_braces.txt"
TODAY_90_51 = HERE / "acl_golden" / "ipv6_today.json"

JUNOSACL_SHA256 = "8f4de413e7f26ca9f956274e4df165aaa8a34606614185a455517cc13e054bc2"  # 7e884e6, LF
ACL_SHA256 = "be3f44662a5feeacf22ab19a1d08ad3bd1e0038ba14884d91ef90f859bf9e127"  # 7e884e6, LF
GOLDEN_SEED = 20261209
GOLDEN_LIMIT = 1_572_864

# ================================================================================================
# The messages of section 13, word for word: the one place to change a wording
# ================================================================================================

MSG = {
    # new (90.52 section 13)
    "J-FAM6": "'{name}' is an IPv6 filter. Ask it with IPv6 addresses.",
    "J-ZONE": "The access-list test takes addresses without a zone index, not '{ip}'.",
    "J-PREFIX6": "The filter test cannot read the IPv6 prefix '{word}' in {where}.",
    "J-BITS6": "The prefix '{word}' in {where} has bits set after its length. The filter test does not know how "
               "the device reads it.",
    "J-MIX": "The prefix list '{list}' of {where} holds the IPv4 prefix '{word}'. The filter test does not know how "
             "an IPv6 filter reads it.",
    "J-EXT": "The {where} names the IPv6 extension header '{word}'. The test cannot say which extension headers the "
             "traffic carries.",
    "J-ICMP4": "The {where} names the protocol 'icmp'. The test is not certain whether the device reads it as ICMP "
               "for IPv4 or for IPv6. In an IPv6 filter write icmp6.",
    "J-END-ICMP": "The flow reaches the end of filter {name}, where the device discards the traffic. The test is not "
                  "certain that the device discards ICMP neighbour discovery there too. The test cannot say which "
                  "kind of ICMP you mean.",
    "J-END-IP": "The flow reaches the end of filter {name}, where the device discards the traffic. The test is not "
                "certain that the device discards ICMP neighbour discovery there too. Say which protocol you mean, "
                "for example protocol=\"tcp\", port=443.",
    # today's, for both families
    "T-PROTO": "protocol must be one of ip, tcp, udp, icmp, not '{p}'",
    "T-PORTQ": "a port is a whole number from 0 to 65535, not {p!r}",
    "T-PORTP": "A port needs protocol=\"tcp\" or protocol=\"udp\".",
    "T-NOFILTER": "There is no firewall filter '{name}' in the configuration of {device}. Filters found: {found}.",
    "T-FSTMT": "The filter test does not understand '{rest}' in filter {name}.",
    "T-OTHER": "The filter test does not understand '{words}' in {where}.",
    "T-SHAPE": "The filter test cannot read '{condition}' in {where}.",
    "T-NOLIST": "The prefix list '{list}' of {where} is not in this configuration.",
    "T-EMPTY": "The prefix list '{list}' of {where} is empty. The test cannot say what it matches.",
    "T-UNPROTO": "The filter test does not know the protocol '{word}' in {where}.",
    "T-COND": "The filter test does not understand the condition '{condition}' in {where}.",
    "T-ONLY": "The {where} decides only {protos} traffic between these addresses. Say which protocol you mean, for "
              "example protocol=\"tcp\", port=443.",
    "T-PORTNAME": "The filter test does not know the port '{value}' in {where}.",
    "T-PORTS": "The filter test cannot read the ports '{value}' in {where}.",
    "T-BYPORT": "The {where} decides by port. Say protocol=\"tcp\" or protocol=\"udp\" and the port.",
    "T-GIVE": "The {where} decides by port. Give {which}=... to the test.",
    "T-EITHER": "The {where} decides by either port. Give port=... and src_port=... to the test.",
    "T-ACTION": "The filter test does not understand the action '{action}' in {where}.",
    "T-TWO": "The filter test cannot read {where}: it has more than one final action.",
    # today's family sentence of an inet filter asked with IPv6 (J-D2)
    "T-FAM4": "The access-list test reads IPv4 lists only.",
}
PLAIN = {"J-ZONE", "T-PROTO", "T-PORTQ", "T-PORTP", "T-NOFILTER", "T-FAM4"}  # a plain ValueError; the rest AclError


def where(t: str, f: str = "G") -> str:
    return f"term {t} of filter {f}"


def err(msg: str, t: str | None = None, f: str = "G", /, **kw: Any) -> list[Any]:
    """The outcome of a refusal: [type name, whole sentence]."""
    if t is not None:
        kw["where"] = where(t, f)
    return ["ValueError" if msg in PLAIN else "AclError", MSG[msg].format(**kw)]


def A(n: int, t: str) -> list[Any]:
    return ["answer", True, n, t]


def D(n: int, t: str) -> list[Any]:
    return ["answer", False, n, t]


END = ["answer", False, 0, "implicit discard"]

# ================================================================================================
# Helpers
# ================================================================================================

_N = itertools.count()


def load(tmp: Path, text: str, device: str = "r1") -> Config:
    """The text in a new folder as DEVICE.conf, so that the device name in a sentence is DEVICE."""
    d = tmp / f"c{next(_N)}"
    d.mkdir()
    p = d / f"{device}.conf"
    p.write_bytes(text.encode("utf-8"))
    return load_config(str(p), platform="junos")


def outcome_of(fn: Any) -> list[Any]:
    """["answer", permitted, number, line], ["acl", repr, lines], ["AclError", text] or ["ValueError", text]."""
    try:
        v = fn()
    except AclError as e:
        return ["AclError" if type(e) is AclError else f"AclError subclass {type(e).__name__}", str(e)]
    except ValueError as e:
        return ["ValueError" if type(e) is ValueError else f"ValueError subclass {type(e).__name__}", str(e)]
    if hasattr(v, "permitted"):
        assert bool(v) == v.permitted
        return ["answer", bool(v.permitted), int(v.number), str(v.line)]
    return ["acl", repr(v), list(v.lines)]


def ask(f: Any, src: str, dst: str, port: Any = 0, protocol: str = "ip", src_port: Any = 0) -> list[Any]:
    return outcome_of(lambda: f.permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port))


def get(c: Config, name: str) -> list[Any]:
    return outcome_of(lambda: acl(c, name))


def ask_c(c: Config, name: str, src: str, dst: str, port: Any = 0, protocol: str = "ip", src_port: Any = 0) -> list[Any]:
    """acl() then permits(); a refusal of either is the outcome."""
    return outcome_of(lambda: acl(c, name).permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port))


SG = "set firewall family inet6 filter G "
S0 = "2001:db8:1::1"
D0 = "2001:db8:2::1"


def sets(*lines: str) -> str:
    return "".join(x + "\n" for x in lines)


def probe6(*conds: str, extra: str = "") -> str:
    """Probe term (15.3): term a with the conditions and then discard, then term b with then accept."""
    return extra + sets(*[f"{SG}term a from {c}" for c in conds], f"{SG}term a then discard", f"{SG}term b then accept")


def braces6(body: str, name: str = "G", extra: str = "") -> str:
    return extra + "firewall {\n    family inet6 {\n        filter " + name + " {\n" + body + "\n        }\n    }\n}\n"


PA, PB = D(1, "a"), A(2, "b")  # "a" and "b" of a probe term

# J-T1's filter G
G1_SET = sets(f"{SG}term a from next-header tcp", f"{SG}term a then accept", f"{SG}term b then discard")
G1_BRACES = braces6("term a {\nfrom {\nnext-header tcp;\n}\nthen accept;\n}\nterm b {\nthen discard;\n}")

# ================================================================================================
# J-T24: the golden of today's inet answers (14.3)
# ================================================================================================


def _golden() -> dict[str, Any]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _golden_ask(tmp: Path, text: str, name: str, q: list[Any] | None) -> list[Any]:
    c = load(tmp, text, device="golden")
    if q is None:
        return get(c, name)
    return ask_c(c, name, q[0], q[1], q[2], q[3], q[4])


K5_NEW = ["acl", "Acl(F6, filter6, 1 terms)", ["a"]]  # 14.3 item 8, written by hand
# DESIGN.md 91.6 J2: an inet term `protocol hop-by-hop` whose addresses match is M27 for the name,
# written by hand (the golden keeps the 0.3.0 answer "permitted by line 2: b" and is never changed)
JH24_NEW = ["AclError", "Term 'a' of filter 'F' names the protocol 'hop-by-hop' (number 0). "
                        "The filter test does not know what the device makes of it."]


def test_golden_shape() -> None:
    data = GOLDEN.read_bytes()
    assert len(data) <= GOLDEN_LIMIT and b"\r" not in data
    g = _golden()
    assert set(g) == {"junosacl_sha256", "acl_sha256", "made_from", "seed", "configs", "probe", "hand"}
    assert (g["junosacl_sha256"], g["acl_sha256"], g["made_from"], g["seed"]) == (
        JUNOSACL_SHA256, ACL_SHA256, "7e884e6", GOLDEN_SEED)
    assert len(g["configs"]) == 480 and all(len(c["rows"]) == 8 for c in g["configs"])
    assert all(set(c) == {"text", "filter", "rows", "missing"} and c["filter"] == "F" for c in g["configs"])
    assert [r["case"] for r in g["probe"]] == [f"K{i}" for i in range(1, 15)]
    assert [r["case"] for r in g["hand"]] == [f"JH{i}" for i in range(1, 32)]


def test_golden_configs_identical(tmp_path: Path) -> None:
    """14.3 item 8: every row identical, word for word and by type."""
    bad = []
    for i, c in enumerate(_golden()["configs"]):
        cfg = load(tmp_path, c["text"], device="golden")
        for q, out in c["rows"]:
            got = ask_c(cfg, "F", q[0], q[1], q[2], q[3], q[4])
            if got != out:
                bad.append((i, q, out, got))
        if c["missing"] is not None and get(cfg, "NOPE") != c["missing"]:
            bad.append((i, "NOPE", c["missing"], get(cfg, "NOPE")))
    assert not bad, f"{len(bad)} rows differ, first: {bad[:3]}"


def test_golden_probe_and_hand_rows_identical(tmp_path: Path) -> None:
    """14.3 item 8: K1 to K14 (but K5) and JH1 to JH31 (but JH24, DESIGN.md 91.6 J2) identical."""
    g = _golden()
    bad = []
    for r in g["probe"] + g["hand"]:
        if r["case"] in ("K5", "JH24"):
            continue
        got = _golden_ask(tmp_path, r["text"], r["name"], r["question"])
        if got != r["outcome"]:
            bad.append((r["case"], r["outcome"], got))
    assert not bad, bad


def test_golden_k5_moved(tmp_path: Path) -> None:
    """14.3 item 8: K5, `acl()` on an inet6 filter, now returns it."""
    r = next(x for x in _golden()["probe"] if x["case"] == "K5")
    assert _golden_ask(tmp_path, r["text"], r["name"], r["question"]) == K5_NEW


def test_golden_jh24_moved(tmp_path: Path) -> None:
    """DESIGN.md 91.6 J2: JH24, an inet term `protocol hop-by-hop` asked a TCP question, now M27."""
    r = next(x for x in _golden()["hand"] if x["case"] == "JH24")
    assert r["outcome"] == ["answer", True, 2, "b"]
    assert _golden_ask(tmp_path, r["text"], r["name"], r["question"]) == JH24_NEW


def test_today_golden_of_90_51_row_j1_moved() -> None:
    """J-T25 (14.2): the row J1 of the 'today' golden of 90.51 moves to the inet6 filter."""
    row = next(x for x in json.loads(TODAY_90_51.read_text(encoding="utf-8"))["rows"] if x["case"] == "J1")
    c = Config(Device(name="r1", ip=IP("192.0.2.1"), platform=row["platform"]), row["text"], "")
    assert get(c, row["name"]) == ["acl", "Acl(F6, filter6, 1 terms)", ["t1"]]


# ================================================================================================
# J-T23: the fixtures J-F1, J-F2 and the questions FQ0 to FQ32 (15.1, 15.2)
# ================================================================================================

def _fixture(p: Path) -> str:
    return p.read_text(encoding="utf-8").replace("\r\n", "\n")  # line ends do not matter here


def test_fixtures_as_written() -> None:
    f1, f2 = _fixture(J_F1), _fixture(J_F2)
    assert f1.count("\n") == 51 and f1.endswith("term t-nhx then accept\n")
    assert f1.startswith("set policy-options prefix-list BOGO-V6-PL 2001:db8:bad::/48\n")
    assert f2.count("\n") == 140 and f2.startswith("policy-options {\n") and f2.endswith("        }\n    }\n}\n")


ALL15 = ["t-ssh", "t-num", "t-nd", "t-icmpnum", "t-nolen", "t-exc", "t-pl", "t-udp", "t-bits", "t-hop", "t-tc",
         "t-est", "t-flags", "t-pp", "t-nhx"]
VARIANTS = {
    "V0": [],
    "V1": ["t-bits"],
    "V2": ["t-bits", "t-hop", "t-tc"],
    "V3": ["t-bits", "t-hop", "t-tc", "t-est", "t-flags"],
    "V4": ["t-bits", "t-hop", "t-tc", "t-est", "t-flags", "t-pp", "t-nhx"],
    "V5": ["t-bits", "t-hop", "t-tc", "t-est", "t-flags", "t-pp", "t-nhx", "t-nd", "t-icmpnum"],
}


def variant(form: str, v: str) -> str:
    off = VARIANTS[v]
    if form == "set":
        return _fixture(J_F1) + "".join(f"deactivate firewall family inet6 filter BOGO-V6 term {t}\n" for t in off)
    text = _fixture(J_F2)
    for t in off:
        old = f"\n            term {t} {{\n"
        assert text.count(old) == 1
        text = text.replace(old, f"\n            inactive: term {t} {{\n")
    return text


FA, FB, FZ = "2001:db8:a::5", "2001:db8::b", "2001:db8:9::9"
FE, FE1, FX, FX1 = "2001:db8:e::5", "2001:db8:e:1::5", "2001:db8:bad::7", "2001:db8:bad:1::1"
FF, FC = "2001:db8:f::1", "2001:db8:c::5"
BV = "BOGO-V6"


def fw(t: str) -> str:
    return where(t, BV)


BITS_FQ3 = err("J-BITS6", "t-bits", BV, word="2001:db8:c::1/48")
COND_ND = err("T-COND", "t-nd", BV, condition="icmp-type neighbor-solicit")

# question: (src, dst, port, protocol, src_port)
FQ = {
    "FQ1": (FA, FZ, 22, "tcp", 40000), "FQ2": (FA, FZ, 22, "tcp", 0), "FQ3": (FA, FZ, 23, "tcp", 40000),
    "FQ4": (FZ, FB, 443, "tcp", 50000), "FQ5": (FZ, "2001:0DB8:0000:0000:0000:0000:0000:000B", 443, "tcp", 50000),
    "FQ6": (FZ, FB, 443, "tcp", 0), "FQ7": (FZ, FB, 8082, "tcp", 1024), "FQ8": (FZ, FB, 53, "udp", 5353),
    "FQ9": (FZ, FZ, 123, "udp", 0), "FQ10": (FZ, FZ, 123, "udp", 456), "FQ11": (FZ, FZ, 0, "icmp", 0),
    "FQ12": (FZ, FZ, 0, "ip", 0), "FQ13": (FA, FZ, 0, "ip", 0), "FQ14": (FZ, FB, 0, "ip", 0),
    "FQ15": (FE, FZ, 80, "tcp", 1024), "FQ16": (FE1, FZ, 80, "tcp", 1024), "FQ17": (FZ, FE, 53, "udp", 53),
    "FQ18": (FX, FX1, 80, "tcp", 1024), "FQ19": (FF, FZ, 22, "tcp", 40000), "FQ20": (FA, FZ, 0, "icmp", 0),
    "FQ21a": ("192.0.2.1", "198.51.100.1", 22, "tcp", 0), "FQ21b": (FA, "192.0.2.1", 22, "tcp", 0),
    "FQ22": ("2001:db8:a::5%eth0", FZ, 22, "tcp", 0),
    "FQ23c": (FC, FZ, 22, "tcp", 40000),
}
FQ_CASES: list[tuple[str, str, str, list[Any]]] = [
    ("FQ1", "V0", "FQ1", A(1, "t-ssh")),
    ("FQ2", "V0", "FQ2", A(1, "t-ssh")),
    ("FQ3", "V0", "FQ3", BITS_FQ3),
    ("FQ4", "V0", "FQ4", A(2, "t-num")),
    ("FQ5", "V0", "FQ5", A(2, "t-num")),
    ("FQ6", "V0", "FQ6", err("T-GIVE", "t-num", BV, which="src_port")),
    ("FQ7", "V0", "FQ7", BITS_FQ3),
    ("FQ8", "V0", "FQ8", D(8, "t-udp")),
    ("FQ9", "V0", "FQ9", err("T-EITHER", "t-udp", BV)),
    ("FQ10", "V0", "FQ10", BITS_FQ3),
    ("FQ11", "V0", "FQ11", COND_ND),
    ("FQ12", "V0", "FQ12", COND_ND),
    ("FQ13", "V0", "FQ13", err("T-ONLY", "t-ssh", BV, protos="tcp")),
    ("FQ14", "V0", "FQ14", err("T-ONLY", "t-num", BV, protos="tcp")),
    ("FQ15", "V0", "FQ15", D(6, "t-exc")),
    ("FQ16", "V0", "FQ16", BITS_FQ3),
    ("FQ17", "V0", "FQ17", D(6, "t-exc")),
    ("FQ18", "V0", "FQ18", BITS_FQ3),
    ("FQ19", "V0", "FQ19", BITS_FQ3),
    ("FQ20", "V0", "FQ20", COND_ND),
    ("FQ21a", "V0", "FQ21a", err("J-FAM6", name=BV)),
    ("FQ21b", "V0", "FQ21b", err("J-FAM6", name=BV)),
    ("FQ22", "V0", "FQ22", err("J-ZONE", ip="2001:db8:a::5%eth0")),
    ("FQ23a", "V1", "FQ3", err("T-COND", "t-hop", BV, condition="hop-limit 255")),
    ("FQ23b", "V1", "FQ19", err("T-COND", "t-hop", BV, condition="hop-limit 255")),
    ("FQ23c", "V1", "FQ23c", err("T-COND", "t-hop", BV, condition="hop-limit 255")),
    ("FQ24", "V2", "FQ3", err("T-COND", "t-est", BV, condition="tcp-established")),
    ("FQ25", "V2", "FQ10", err("T-COND", "t-nhx", BV, condition="next-header-except tcp")),
    ("FQ26", "V3", "FQ3", A(9, "t-pp")),
    ("FQ27", "V3", "FQ10", err("T-COND", "t-nhx", BV, condition="next-header-except tcp")),
    ("FQ28a", "V4", "FQ3", END),
    ("FQ28b", "V4", "FQ10", END),
    ("FQ29", "V4", "FQ12", COND_ND),
    ("FQ30", "V5", "FQ11", err("J-END-ICMP", name=BV)),
    ("FQ31", "V5", "FQ12", err("T-ONLY", "t-udp", BV, protos="udp")),
    ("FQ32", "V5", "FQ3", END),
]
V_LINES = {
    "V0": ALL15,
    "V1": [t for t in ALL15 if t not in VARIANTS["V1"]],
    "V2": [t for t in ALL15 if t not in VARIANTS["V2"]],
    "V3": [t for t in ALL15 if t not in VARIANTS["V3"]],
    "V4": [t for t in ALL15 if t not in VARIANTS["V4"]],
    "V5": ["t-ssh", "t-num", "t-nolen", "t-exc", "t-pl", "t-udp"],
}


@pytest.fixture(scope="module")
def fixture_filters(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[str, str], Any]:
    tmp = tmp_path_factory.mktemp("jf")
    out: dict[tuple[str, str], Any] = {}
    for v in VARIANTS:
        for form in ("set", "braces"):
            c = load(tmp, variant(form, v))
            got = get(c, BV)
            out[(v, form)] = acl(c, BV) if got[0] == "acl" else got  # a refusal is kept as its outcome
    return out


@pytest.mark.parametrize("v", sorted(VARIANTS))
def test_fixture_variant_lines(fixture_filters: dict[tuple[str, str], Any], v: str) -> None:
    for form in ("set", "braces"):
        f = fixture_filters[(v, form)]
        assert not isinstance(f, list), f"{form}: {f}"
        assert (repr(f), f.kind, list(f.lines)) == (f"Acl(BOGO-V6, filter6, {len(V_LINES[v])} terms)", "filter6",
                                                    V_LINES[v])
    if v == "V1":
        assert V_LINES[v].index("t-hop") + 1 == 9
    if v == "V2":
        assert [V_LINES[v].index(t) + 1 for t in ("t-est", "t-flags", "t-pp", "t-nhx")] == [9, 10, 11, 12]
    if v == "V3":
        assert [V_LINES[v].index(t) + 1 for t in ("t-pp", "t-nhx")] == [9, 10]


def test_fq0(tmp_path: Path) -> None:
    for form in ("set", "braces"):
        c = load(tmp_path, variant(form, "V0"))
        want = ["acl", "Acl(BOGO-V6, filter6, 15 terms)", ALL15]
        assert get(c, BV) == want and get(c, " BOGO-V6 ") == want
        assert acl(c, BV).kind == "filter6"
        assert get(c, "BOGO-V6-PL") == err("T-NOFILTER", name="BOGO-V6-PL", device="r1", found="none")


@pytest.mark.parametrize("case,v,q,want", FQ_CASES, ids=[c[0] for c in FQ_CASES])
def test_fixture_questions(fixture_filters: dict[tuple[str, str], Any], case: str, v: str, q: str,
                           want: list[Any]) -> None:
    got = {}
    for form in ("set", "braces"):
        f = fixture_filters[(v, form)]
        assert not isinstance(f, list), f"{form}: {f}"
        got[form] = ask(f, *FQ[q][:2], port=FQ[q][2], protocol=FQ[q][3], src_port=FQ[q][4])
    assert got["set"] == got["braces"] == want


def test_fixture_printed_answers(fixture_filters: dict[tuple[str, str], Any]) -> None:
    f = fixture_filters[("V0", "set")]
    assert not isinstance(f, list), f
    assert str(f.permits(IP(FA), IP(FZ), port=22, protocol="tcp", src_port=40000)) == "permitted by line 1: t-ssh"
    assert str(f.permits(IP(FZ), IP(FB), port=53, protocol="udp", src_port=5353)) == "denied by line 8: t-udp"
    g = fixture_filters[("V4", "braces")]
    assert not isinstance(g, list), g
    assert str(g.permits(IP(FA), IP(FZ), port=23, protocol="tcp", src_port=40000)) == "denied: implicit discard"


# ================================================================================================
# J-T1 to J-T22: the hand cases (15.3)
# ================================================================================================

def check(tmp: Path, text: str, qs: list[tuple[tuple[Any, ...], list[Any]]], name: str = "G") -> None:
    """Each question (src, dst, port, protocol, src_port) asked on acl(cfg, name), with its whole outcome."""
    c = load(tmp, text)
    got = [(q, ask_c(c, name, *q)) for q, _ in qs]
    bad = [(q, w, g) for (q, w), (_, g) in zip(qs, got) if w != g]
    assert not bad, f"{len(bad)} differ:\n" + "\n".join(f"  {q}\n    want {w}\n    got  {g}" for q, w, g in bad)


def Q(src: str = S0, dst: str = D0, port: Any = 0, protocol: str = "ip", src_port: Any = 0) -> tuple[Any, ...]:
    return (src, dst, port, protocol, src_port)


TCP22, UDP53, ICMP, IPQ = Q(port=22, protocol="tcp"), Q(port=53, protocol="udp"), Q(protocol="icmp"), Q()


def test_jt1_find(tmp_path: Path) -> None:
    for text in (G1_SET, G1_BRACES):
        c = load(tmp_path, text)
        for n in ("G", " G "):
            assert get(c, n) == ["acl", "Acl(G, filter6, 2 terms)", ["a", "b"]]
            assert acl(c, n).kind == "filter6" and acl(c, n).name == "G"


INET_GX = "set firewall family inet filter G term x then accept\n"
INET_GX_BRACES = ("firewall {\n    family inet {\n        inactive: filter G {\n            term x {\n"
                  "                then accept;\n            }\n        }\n    }\n"
                  "    family inet6 {\n        filter G {\n            term a {\n                from {\n"
                  "                    next-header tcp;\n                }\n                then accept;\n"
                  "            }\n            term b {\n                then discard;\n            }\n"
                  "        }\n    }\n}\n")


def test_jt2_one_name_in_both_families(tmp_path: Path) -> None:
    c = load(tmp_path, INET_GX + G1_SET)
    assert get(c, "G") == ["acl", "Acl(G, filter, 1 terms)", ["x"]]
    assert ask_c(c, "G", "192.0.2.1", "198.51.100.1") == A(1, "x")
    assert ask_c(c, "G", S0, D0) == err("T-FAM4")
    for text in (INET_GX + G1_SET + "deactivate firewall family inet filter G\n", INET_GX_BRACES):
        c = load(tmp_path, text)
        assert get(c, "G") == ["acl", "Acl(G, filter6, 2 terms)", ["a", "b"]], text
        assert ask_c(c, "G", *TCP22) == A(1, "a")


def test_jt3_missing_name(tmp_path: Path) -> None:
    assert get(load(tmp_path, G1_SET), "NOPE") == err("T-NOFILTER", name="NOPE", device="r1", found="none")
    c = load(tmp_path, G1_SET + "set firewall family inet filter F term x then accept\n")
    assert get(c, "NOPE") == err("T-NOFILTER", name="NOPE", device="r1", found="F")


def test_jt4_switched_off(tmp_path: Path) -> None:
    gone = err("T-NOFILTER", name="G", device="r1", found="none")
    # (a) the filter as a whole
    assert get(load(tmp_path, G1_SET + "deactivate firewall family inet6 filter G\n"), "G") == gone
    assert get(load(tmp_path, G1_BRACES.replace("filter G {", "inactive: filter G {")), "G") == gone
    # (b) a term
    c = load(tmp_path, G1_SET + "deactivate firewall family inet6 filter G term a\n")
    assert get(c, "G") == ["acl", "Acl(G, filter6, 1 terms)", ["b"]]
    assert ask_c(c, "G", *TCP22) == D(1, "b")
    # (c) a condition: the term stays, with no condition
    c = load(tmp_path, G1_SET + "deactivate firewall family inet6 filter G term a from next-header tcp\n")
    assert ask_c(c, "G", *UDP53) == A(1, "a")
    # (d) both terms, one by one
    c = load(tmp_path, G1_SET + "deactivate firewall family inet6 filter G term a\n"
                                "deactivate firewall family inet6 filter G term b\n")
    assert get(c, "G") == ["acl", "Acl(G, filter6, 0 terms)", []]
    assert ask_c(c, "G", *TCP22) == END
    assert ask_c(c, "G", *ICMP) == err("J-END-ICMP", name="G")
    # (e) a mark above the filter
    for extra in ("deactivate firewall family inet6\n", "deactivate firewall\n",
                  "set firewall family inet filter F term x then accept\ndeactivate firewall\n"):
        assert get(load(tmp_path, G1_SET + extra), "G") == gone, extra


def test_jt5_family(tmp_path: Path) -> None:
    c = load(tmp_path, G1_SET)
    fam = err("J-FAM6", name="G")
    assert ask_c(c, "G", "192.0.2.1", D0) == fam
    assert ask_c(c, "G", S0, "198.51.100.1") == fam
    assert ask_c(c, "G", "192.0.2.1", "198.51.100.1") == fam
    i = load(tmp_path, "set firewall family inet filter F term x then accept\n")
    assert ask_c(i, "F", S0, D0) == err("T-FAM4")


def test_jt6_zone(tmp_path: Path) -> None:
    check(tmp_path, G1_SET, [
        (Q("2001:db8:1::1%eth0", D0), err("J-ZONE", ip="2001:db8:1::1%eth0")),
        (Q(S0, "2001:db8:2::1%7"), err("J-ZONE", ip="2001:db8:2::1%7")),
        (Q("2001:db8:1::1%eth0", "2001:db8:2::1%7"), err("J-ZONE", ip="2001:db8:1::1%eth0")),
    ])


def test_jt7_question_order(tmp_path: Path) -> None:
    check(tmp_path, G1_SET, [
        (Q("192.0.2.1", D0, protocol="gre"), err("T-PROTO", p="gre")),
        (Q("192.0.2.1", D0, 70000, "tcp"), err("J-FAM6", name="G")),
        (Q("2001:db8:1::1%eth0", D0, 70000, "tcp"), err("J-ZONE", ip="2001:db8:1::1%eth0")),
        (Q(port=70000, protocol="tcp"), err("T-PORTQ", p=70000)),
        (Q(port=80, protocol="icmp"), err("T-PORTP")),
        (Q(port=80, protocol="ip"), err("T-PORTP")),
        (Q(port=True, protocol="tcp"), err("T-PORTQ", p=True)),
    ])


def _from(src: str) -> tuple[Any, ...]:
    return Q(src, D0, 22, "tcp")


@pytest.mark.parametrize("w,asked", [
    ("2001:DB8:1::/48", [(S0, PA), (D0, PB)]),
    ("2001:0db8:0001:0000:0000:0000:0000:0001/128", [(S0, PA), ("2001:db8:1::2", PB)]),
    ("2001:db8:1::1", [(S0, PA), ("2001:db8:1::2", PB)]),
    ("::/0", [(S0, PA)]),
    ("2001:db8:1::/127", [("2001:db8:1::", PA), (S0, PA), ("2001:db8:1::2", PB)]),
    ("::ffff:192.0.2.0/120", [("::ffff:192.0.2.9", PA), ("::ffff:198.51.100.9", PB)]),
    ("2001:db8::/32", [("2001:DB8:1::1", PA)]),
])
def test_jt8_addresses_read(tmp_path: Path, w: str, asked: list[tuple[str, list[Any]]]) -> None:
    check(tmp_path, probe6(f"source-address {w}"), [(_from(s), want) for s, want in asked])


@pytest.mark.parametrize("w", ["192.0.2.0/24", "192.0.2.1", "2001:db8::/129", "2001:db8::/064", "2001:db8::/+32",
                               "2001:db8::/", "2001:db8::/32/64", "2001:db8::1%1/128", "2001:db8:::/48",
                               "2001:db8::/３２", "2001:ｄb8::/32", "g::/16", "2001:db8::/1e2"])
def test_jt9_not_readable(tmp_path: Path, w: str) -> None:
    check(tmp_path, probe6(f"source-address {w}"), [(_from(S0), err("J-PREFIX6", "a", word=w))])


@pytest.mark.parametrize("w", ["2001:db8::1/32", "2001:db8:c::1/48", "2001:db8::/0", "2001:db8::1/127"])
def test_jt10_host_bits(tmp_path: Path, w: str) -> None:
    # TWO READINGS: J-T10 names no protocol for the first part; 15.3 says "a case that names no protocol asks ip".
    # Read literally: ip. The other reading (tcp 22, as J-T8 and J-T9) gives the same sentence; both are asked.
    check(tmp_path, probe6(f"source-address {w}"), [(Q(S0, D0), err("J-BITS6", "a", word=w)),
                                                     (_from(S0), err("J-BITS6", "a", word=w))])


def test_jt10_addresses_before_protocol(tmp_path: Path) -> None:
    check(tmp_path, probe6("source-address 2001:db8::1/32", "next-header udp"),
          [(_from(S0), err("J-BITS6", "a", word="2001:db8::1/32"))])


def _acc(*conds: str) -> str:
    """Term a with the conditions and then accept, then term b with then discard (J-T11)."""
    return sets(*[f"{SG}term a from {c}" for c in conds], f"{SG}term a then accept", f"{SG}term b then discard")


def test_jt11_longest_prefix_and_except(tmp_path: Path) -> None:
    a, b = A(1, "a"), D(2, "b")
    check(tmp_path, _acc("address 2001:db8::/32", "address 2001:db8:1::/48 except"),
          [(Q(S0, D0, 22, "tcp"), a), (Q(S0, "2001:db8:1::2", 22, "tcp"), b)])
    check(tmp_path, _acc("source-address 2001:db8:1::/48 except"),
          [(Q(S0, D0, 22, "tcp"), b), (Q("2001:db8:9::1", D0, 22, "tcp"), b)])
    check(tmp_path, _acc("source-address 2001:db8:1::/48", "source-address 2001:db8:1::/48 except"),
          [(Q(S0, D0, 22, "tcp"), b)])
    check(tmp_path, _acc("source-address 2001:db8:1::/48", "destination-address 2001:db8:2::/48"),
          [(Q(S0, D0, 22, "tcp"), a), (Q(D0, S0, 22, "tcp"), b)])
    check(tmp_path, _acc("source-address 2001:db8:1::/48", "source-address 2001:db8:1:5::/64 except",
                         "source-address 2001:db8:1:5:5::/80"),
          [(Q("2001:db8:1:5:5::1", D0, 22, "tcp"), a), (Q("2001:db8:1:5::1", D0, 22, "tcp"), b)])


PL = "set policy-options prefix-list P "


def test_jt12_prefix_lists(tmp_path: Path) -> None:
    t = probe6("source-prefix-list P")
    check(tmp_path, sets(PL + "2001:db8:1::/48") + t, [(_from(S0), PA), (_from("2001:db8:9::1"), PB)])
    check(tmp_path, sets(PL + "2001:db8:1::1") + t, [(_from(S0), PA), (_from("2001:db8:1::2"), PB)])
    check(tmp_path, sets(PL + "2001:DB8:1::/48") + t, [(_from(S0), PA)])
    check(tmp_path, t, [(_from(S0), err("T-NOLIST", "a", list="P"))])
    check(tmp_path, sets("set policy-options prefix-list P") + t, [(_from(S0), err("T-EMPTY", "a", list="P"))])
    ap = 'apply-path "interfaces <*> unit <*> family inet6 address <*>"'
    check(tmp_path, sets(PL + ap) + t, [(_from(S0), err("J-PREFIX6", "a", word=ap))])
    mix = err("J-MIX", "a", list="P", word="192.0.2.0/24")
    check(tmp_path, sets(PL + "192.0.2.0/24", PL + "2001:db8:1::/48") + t, [(_from(S0), mix)])
    check(tmp_path, sets(PL + "2001:db8:1::/48", PL + "192.0.2.0/24") + t, [(_from(S0), mix)])
    check(tmp_path, sets(PL + "192.0.2.1/24") + t, [(_from(S0), err("J-MIX", "a", list="P", word="192.0.2.1/24"))])
    check(tmp_path, sets(PL + "2001:db8:1::1/48") + t, [(_from(S0), err("J-BITS6", "a", word="2001:db8:1::1/48"))])
    check(tmp_path, sets("set groups GR policy-options prefix-list P 2001:db8:1::/48") + t,
          [(_from(S0), err("T-NOLIST", "a", list="P"))])


def test_jt13_lists_shared_and_either_side(tmp_path: Path) -> None:
    text = sets("set policy-options prefix-list P4 192.0.2.0/24", "set policy-options prefix-list P6 2001:db8:1::/48",
                "set firewall family inet filter F term x from source-prefix-list P4",
                "set firewall family inet filter F term x then accept") + probe6("source-prefix-list P6")
    check(tmp_path, text, [(Q("192.0.2.1", "198.51.100.1", 22, "tcp"), A(1, "x"))], name="F")
    check(tmp_path, text, [(_from(S0), PA)])
    k8 = sets("set policy-options prefix-list P 2001:db8::/32", "set firewall family inet filter F term a from "
              "source-prefix-list P", "set firewall family inet filter F term a then discard",
              "set firewall family inet filter F term b then accept")
    check(tmp_path, k8, [(Q("192.0.2.1", "198.51.100.1", 22, "tcp", 9),
                          ["AclError", "The filter test cannot read the IPv4 prefix '2001:db8::/32' in term a of "
                                       "filter F."])], name="F")
    p6 = sets("set policy-options prefix-list P6 2001:db8:1::/48")
    check(tmp_path, p6 + probe6("prefix-list P6"), [(Q(S0, D0, 22, "tcp"), PA), (Q(D0, S0, 22, "tcp"), PA),
                                                    (Q("2001:db8:9::1", "2001:db8:9::2", 22, "tcp"), PB)])
    check(tmp_path, p6 + probe6("destination-prefix-list P6 except"), [(Q(D0, S0, 22, "tcp"), PB)])


FOUR = (TCP22, UDP53, ICMP, IPQ)


def four(tmp: Path, text: str, wants: list[list[Any]]) -> None:
    check(tmp, text, list(zip(FOUR, wants)))


def only(protos: str, t: str = "a") -> list[Any]:
    return err("T-ONLY", t, protos=protos)


OTHERS = ["egp", "esp", "gre", "igmp", "ipip", "ipv6", "no-next-header", "ospf", "pim", "rsvp", "sctp", "vrrp", "2",
          "47", "50", "59", "255"]
J_ICMP4 = err("J-ICMP4", "a")


@pytest.mark.parametrize("v,wants", [
    ("tcp", [PA, PB, PB, only("tcp")]), ("6", [PA, PB, PB, only("tcp")]),
    ("udp", [PB, PA, PB, only("udp")]), ("17", [PB, PA, PB, only("udp")]),
    ("icmp6", [PB, PB, PA, only("icmp6")]), ("58", [PB, PB, PA, only("icmp6")]),
    ("icmp", [PB, PB, J_ICMP4, only("icmp")]), ("1", [PB, PB, PB, only("1")]),
] + [(v, [PB, PB, PB, only(v)]) for v in OTHERS])
def test_jt14_next_header(tmp_path: Path, v: str, wants: list[list[Any]]) -> None:
    four(tmp_path, probe6(f"next-header {v}"), wants)


EXT = ["hop-by-hop", "routing", "fragment", "dstopts", "ah", "0", "43", "44", "51", "60", "135"]
UNKNOWN = ["icmpv6", "mobility", "TCP", "Tcp", "06", "00", "256", "1000", "6-17", "６", "-1"]


@pytest.mark.parametrize("v", EXT)
def test_jt15_extension_headers(tmp_path: Path, v: str) -> None:
    four(tmp_path, probe6(f"next-header {v}"), [err("J-EXT", "a", word=v)] * 4)


@pytest.mark.parametrize("v", UNKNOWN)
def test_jt15_unknown_values(tmp_path: Path, v: str) -> None:
    four(tmp_path, probe6(f"next-header {v}"), [err("T-UNPROTO", "a", word=v)] * 4)


def test_jt16_ext_only_when_reached(tmp_path: Path) -> None:
    ext = err("J-EXT", "a", word="routing")
    check(tmp_path, probe6("source-address 2001:db8:9::/48", "next-header routing"),
          [(_from(S0), PB), (_from("2001:db8:9::1"), ext)])
    check(tmp_path, probe6("next-header tcp", "next-header routing"), [(UDP53, ext), (TCP22, ext)])
    check(tmp_path, probe6("source-address 2001:db8:9::/48", "next-header icmp"),
          [(Q(S0, D0, protocol="icmp"), PB), (Q("2001:db8:9::1", D0, protocol="icmp"), J_ICMP4)])
    check(tmp_path, probe6("next-header icmp", "next-header routing"), [(ICMP, ext)])
    check(tmp_path, probe6("next-header routing", "next-header icmp"), [(ICMP, ext)])


def _braces_probe(cond: str) -> str:
    return braces6(f"term a {{\nfrom {{\n{cond}\n}}\nthen discard;\n}}\nterm b {{\nthen accept;\n}}")


def test_jt17_payload_protocol(tmp_path: Path) -> None:
    four(tmp_path, probe6("payload-protocol tcp"), [PA, PB, PB, only("tcp")])
    four(tmp_path, probe6("next-header tcp", "payload-protocol udp"), [PB, PB, PB, only("tcp, udp")])
    four(tmp_path, probe6("next-header tcp", "payload-protocol tcp"), [PA, PB, PB, only("tcp")])
    four(tmp_path, probe6("payload-protocol 58"), [PB, PB, PA, only("icmp6")])
    four(tmp_path, probe6("payload-protocol fragment"), [err("J-EXT", "a", word="fragment")] * 4)
    rt = err("J-EXT", "a", word="routing")
    four(tmp_path, probe6("next-header udp", "payload-protocol routing"), [PB, rt, PB, rt])
    four(tmp_path, probe6("payload-protocol mobility"), [err("T-UNPROTO", "a", word="mobility")] * 4)
    four(tmp_path, probe6("next-header-except tcp"), [err("T-COND", "a", condition="next-header-except tcp")] * 4)
    four(tmp_path, probe6("payload-protocol-except tcp"),
         [err("T-COND", "a", condition="payload-protocol-except tcp")] * 4)
    four(tmp_path, probe6("payload-protocol icmp"), [PB, PB, J_ICMP4, only("icmp")])
    four(tmp_path, probe6("next-header icmp6", "payload-protocol icmp"), [PB, PB, J_ICMP4, only("icmp6, icmp")])
    four(tmp_path, _braces_probe("next-header [ tcp udp ];"), [PA, PA, PB, only("tcp, udp")])
    four(tmp_path, _braces_probe("payload-protocol [ tcp udp ];"), [PA, PA, PB, only("tcp, udp")])


REFUSED_18 = ["apply-groups G1", "apply-groups-except G1", "destination-class C1", "destination-class-except C1",
              "destination-port-except 22", "ecn 1", "flexible-match-mask M1", "flexible-match-range R1",
              "forwarding-class FC1", "forwarding-class-except FC1", "hop-limit 255", "hop-limit-except 255",
              "icmp-code 0", "icmp-code-except 0", "icmp-type echo-request", "icmp-type-except echo-request",
              "interface ge-0/0/1.0", "interface-group 1", "interface-group-except 1", "interface-set S1",
              "loss-priority high", "loss-priority-except high", "next-header-except tcp", "packet-length 100",
              "packet-length-except 100", "payload-protocol-except tcp", "policy-map P1", "policy-map-except P1",
              "port-except 22", "service-filter-hit", "source-class C1", "source-class-except C1",
              "source-port-except 22", "tcp-established", 'tcp-flags "syn & !ack"', "tcp-initial",
              "traffic-class ef", "traffic-class-except ef", "vxlan V1",
              "protocol tcp", "protocol-except tcp", "extension-headers routing", "flow-label 1", "is-fragment",
              "destination-port [ 22 80 ]", "next-header [ tcp udp ]"]


@pytest.mark.parametrize("cond", REFUSED_18)
def test_jt18_conditions_refused(tmp_path: Path, cond: str) -> None:
    check(tmp_path, probe6(cond), [(TCP22, err("T-COND", "a", condition=cond))])
    check(tmp_path, probe6(cond, "source-address 2001:db8:9::/48"), [(TCP22, PB)])


def test_jt18_word_list_is_section_10() -> None:
    """The 39 words of section 10 are the first 39 rows above, each once."""
    words = [c.split()[0] for c in REFUSED_18[:39]]
    assert len(set(words)) == 39


def test_jt19_icmp_type(tmp_path: Path) -> None:
    et = err("T-COND", "a", condition="icmp-type echo-request")
    check(tmp_path, probe6("next-header icmp6", "icmp-type echo-request"), [(TCP22, PB), (ICMP, et), (IPQ, et)])
    check(tmp_path, probe6("icmp-type neighbor-solicit"),
          [(TCP22, err("T-COND", "a", condition="icmp-type neighbor-solicit"))])


@pytest.mark.parametrize("w", ["destination-port ２２", "destination-port ²", "destination-port 99999",
                               "destination-port " + "1" * 6000, "destination-port nosuch",
                               "destination-port ssh-http"])
def test_jt20_port_names_refused(tmp_path: Path, w: str) -> None:
    check(tmp_path, probe6("next-header tcp", w), [(TCP22, err("T-PORTNAME", "a", value=w.split(" ", 1)[1]))])


def test_jt20_ports(tmp_path: Path) -> None:
    nh = "next-header tcp"
    check(tmp_path, probe6(nh, "destination-port ssh"),
          [(Q(port=22, protocol="tcp", src_port=1000), PA), (Q(port=23, protocol="tcp"), PB),
           (Q(port=22, protocol="tcp"), PA)])
    check(tmp_path, probe6(nh, "destination-port 1024-2048"),
          [(Q(port=1024, protocol="tcp"), PA), (Q(port=2049, protocol="tcp"), PB)])
    check(tmp_path, probe6(nh, "source-port 1024-65535"),
          [(Q(port=80, protocol="tcp"), err("T-GIVE", "a", which="src_port")),
           (Q(port=80, protocol="tcp", src_port=1023), PB)])
    check(tmp_path, probe6("next-header udp", "port domain"),
          [(Q(port=53, protocol="udp"), PA), (Q(port=123, protocol="udp"), err("T-EITHER", "a")),
           (Q(port=123, protocol="udp", src_port=53), PA), (Q(port=123, protocol="udp", src_port=456), PB)])
    check(tmp_path, probe6("destination-port 22"),
          [(ICMP, err("T-BYPORT", "a")), (IPQ, err("T-BYPORT", "a"))])
    check(tmp_path, probe6(nh, "destination-port 2048-1024"), [(TCP22, err("T-PORTS", "a", value="2048-1024"))])
    check(tmp_path, probe6(nh, "destination-port 0080"), [(Q(port=80, protocol="tcp"), PA)])


def _act(*thens: str) -> str:
    return sets(f"{SG}term a from source-address 2001:db8:1::/48", *[f"{SG}term a then {x}" for x in thens],
                f"{SG}term b then accept")


@pytest.mark.parametrize("thens,want", [
    (["reject"], D(1, "a")), (["reject tcp-reset"], D(1, "a")), (["reject address-unreachable"], D(1, "a")),
    (["count C1"], A(1, "a")), (["next term"], A(2, "b")), (["count C1", "discard"], D(1, "a")),
    (["log", "accept"], A(1, "a")), (["accept", "discard"], err("T-TWO", "a")),
    (["policer P1"], err("T-ACTION", "a", action="policer P1")),
    (["routing-instance R1"], err("T-ACTION", "a", action="routing-instance R1")),
])
def test_jt21_actions(tmp_path: Path, thens: list[str], want: list[Any]) -> None:
    check(tmp_path, _act(*thens), [(TCP22, want)])


def test_jt22_the_end(tmp_path: Path) -> None:
    ends = [END, END, err("J-END-ICMP", name="G"), err("J-END-IP", name="G")]
    four(tmp_path, sets(f"{SG}term a from source-address 2001:db8:9::/48", f"{SG}term a then discard"), ends)
    only_is = sets(f"{SG}interface-specific")
    assert get(load(tmp_path, only_is), "G") == ["acl", "Acl(G, filter6, 0 terms)", []]
    four(tmp_path, only_is, ends)
    check(tmp_path, sets(f"{SG}term a then next term"), [(TCP22, END), (ICMP, err("J-END-ICMP", name="G"))])


def test_jt22_other_list_and_filter_statement(tmp_path: Path) -> None:
    check(tmp_path, sets(f"{SG}term a filter H", f"{SG}term a from source-address 2001:db8:9::/48"),
          [(TCP22, err("T-OTHER", "a", words="filter H"))])
    fst = err("T-FSTMT", rest="accounting-profile P1", name="G")
    # TWO READINGS: (e) gives the text as the one line `set firewall family inet6 filter G accounting-profile P1`;
    # read literally it is alone; with the terms of J-T1 beside it (as JH5 on inet) the answer is the same.
    assert get(load(tmp_path, sets(f"{SG}accounting-profile P1")), "G") == fst
    assert get(load(tmp_path, G1_SET + sets(f"{SG}accounting-profile P1")), "G") == fst


def test_jt22_order_of_refusals(tmp_path: Path) -> None:
    hl = err("T-COND", "a", condition="hop-limit 5")
    mob = err("T-UNPROTO", "a", word="mobility")
    check(tmp_path, probe6("next-header mobility", "hop-limit 5"), [(TCP22, mob)])  # (f)
    check(tmp_path, probe6("hop-limit 5", "next-header mobility"), [(TCP22, hl)])
    check(tmp_path, probe6("next-header routing", "hop-limit 5"), [(TCP22, hl)])  # (g)
    check(tmp_path, probe6("hop-limit 5", "next-header routing"), [(TCP22, hl)])
    check(tmp_path, probe6("next-header routing", "destination-port nosuch"),
          [(TCP22, err("J-EXT", "a", word="routing"))])  # (h)
    check(tmp_path, probe6("next-header tcp", "destination-port nosuch"),
          [(IPQ, err("T-PORTNAME", "a", value="nosuch"))])  # (i)
    check(tmp_path, probe6("next-header udp", "hop-limit 5"), [(TCP22, PB)])  # (j)
    check(tmp_path, probe6("next-header mobility", "next-header tcp"), [(UDP53, mob)])  # (k)
    check(tmp_path, probe6("source-address 192.0.2.0/24", "next-header udp"),
          [(TCP22, err("J-PREFIX6", "a", word="192.0.2.0/24"))])  # (l)
    t = probe6("source-prefix-list P")
    check(tmp_path, sets(PL + "2001:db8::1/32", PL + "192.0.2.0/24") + t,
          [(TCP22, err("J-BITS6", "a", word="2001:db8::1/32"))])  # (m)
    check(tmp_path, sets(PL + "192.0.2.0/24", PL + "2001:db8::1/32") + t,
          [(TCP22, err("J-MIX", "a", list="P", word="192.0.2.0/24"))])
    check(tmp_path, probe6("next-header udp", "destination-port nosuch"),
          [(TCP22, PB), (Q(port=53, protocol="udp", src_port=9), err("T-PORTNAME", "a", value="nosuch"))])  # (o)
    check(tmp_path, probe6("next-header icmp", "hop-limit 5"), [(ICMP, hl)])  # (p)
    check(tmp_path, probe6("hop-limit 5", "next-header icmp"), [(ICMP, hl)])


# TWO READINGS: (n) says "then J-T1's questions", but J-T1 asks no question (only acl() calls). Read here as: the
# acl() facts of J-T1 (repr, kind, lines) and the questions J-T5 and J-T7 ask of J-T1's G, plus one of each
# protocol on its terms.
J_T1_QS = [TCP22, UDP53, ICMP, IPQ, Q("192.0.2.1", D0), Q(port=70000, protocol="tcp"), Q("2001:db8:1::1%eth0", D0)]


def test_jt22_pickle_filter(tmp_path: Path) -> None:
    f = acl(load(tmp_path, G1_SET), "G")
    g = pickle.loads(pickle.dumps(f))
    assert (repr(g), g.kind, list(g.lines), g.name) == ("Acl(G, filter6, 2 terms)", "filter6", ["a", "b"], "G")
    for q in J_T1_QS:
        assert ask(g, *q[:2], port=q[2], protocol=q[3], src_port=q[4]) == ask(f, *q[:2], port=q[2], protocol=q[3],
                                                                             src_port=q[4])
    assert ask(g, *TCP22[:2], port=22, protocol="tcp") == A(1, "a")
    assert ask(g, *UDP53[:2], port=53, protocol="udp") == D(2, "b")


def _raised(fn: Any) -> BaseException:
    try:
        fn()
    except ValueError as e:
        return e
    raise AssertionError("nothing raised")


def test_jt22_pickle_new_messages(tmp_path: Path) -> None:
    def on(text: str, q: tuple[Any, ...]) -> BaseException:
        c = load(tmp_path, text)
        return _raised(lambda: acl(c, "G").permits(IP(q[0]), IP(q[1]), port=q[2], protocol=q[3], src_port=q[4]))
    cases = {
        "J-FAM6": on(G1_SET, Q("192.0.2.1", D0)),
        "J-ZONE": on(G1_SET, Q("2001:db8:1::1%eth0", D0)),
        "J-PREFIX6": on(probe6("source-address 192.0.2.0/24"), TCP22),
        "J-BITS6": on(probe6("source-address 2001:db8::1/32"), TCP22),
        "J-MIX": on(sets(PL + "192.0.2.0/24") + probe6("source-prefix-list P"), TCP22),
        "J-EXT": on(probe6("next-header routing"), TCP22),
        "J-ICMP4": on(probe6("next-header icmp"), ICMP),
        "J-END-ICMP": on(sets(f"{SG}term a then next term"), ICMP),
        "J-END-IP": on(sets(f"{SG}term a then next term"), IPQ),
    }
    for name, e in cases.items():
        want = err(name, "a", name="G", ip="2001:db8:1::1%eth0", word={"J-PREFIX6": "192.0.2.0/24",
                   "J-BITS6": "2001:db8::1/32", "J-MIX": "192.0.2.0/24", "J-EXT": "routing"}.get(name, ""), list="P")
        assert [("ValueError" if type(e) is ValueError else "AclError" if type(e) is AclError else repr(type(e))),
                str(e)] == want, name
        back = pickle.loads(pickle.dumps(e))
        assert type(back) is type(e) and str(back) == str(e), name


# ================================================================================================
# J-T26: the second evaluator (15.4), on a model of a filter
# ================================================================================================

ADDR = {"source-address": "s", "destination-address": "d", "address": "e"}
LISTK = {"source-prefix-list": "s", "destination-prefix-list": "d", "prefix-list": "e"}
PROTOK = ("next-header", "payload-protocol")
PORTK = ("source-port", "destination-port", "port")
EXT_SET = {"hop-by-hop", "routing", "fragment", "dstopts", "ah", "0", "43", "44", "60", "51", "135"}
OTHER_NAMES = {"egp", "esp", "gre", "igmp", "ipip", "ipv6", "no-next-header", "ospf", "pim", "rsvp", "sctp", "vrrp"}
PORT_NAMES = {"ssh": 22, "telnet": 23, "http": 80, "https": 443, "domain": 53, "smtp": 25, "ftp": 21,
              "ftp-data": 20, "snmp": 161, "snmptrap": 162, "ntp": 123, "bgp": 179, "syslog": 514, "tftp": 69,
              "ldap": 389, "radius": 1812, "radacct": 1813, "bootps": 67, "bootpc": 68, "pop3": 110,
              "imap": 143, "tacacs": 49}  # the names the random filters use (those of the inet test)
Q_PORTS = [20, 21, 22, 23, 25, 49, 53, 67, 68, 69, 80, 99, 100, 110, 123, 143, 161, 162, 179, 200, 201, 389,
           443, 514, 1023, 1024, 1812, 1813, 8080, 65535]
T_PORT_NUMBERS = ["22", "53", "80", "100", "443", "1024", "8080", "65535", "123"]
T_PORT_RANGES = ["1024-65535", "20-23", "100-200", "1-1023", "161-162"]
DIGITS = set("0123456789")
HEXW = set("0123456789abcdefABCDEF:.")


@dataclass
class Term6:
    name: str
    conds: list[list[str]]  # each statement after `from`, as its words, in text order
    then: list[str]  # each statement after `then`
    off: bool = False


@dataclass
class Filter6:
    terms: list[Term6]
    lists: dict[str, list[str]]  # prefix lists by name; [] is an empty list


class Refuse(Exception):
    def __init__(self, msg: str, /, **kw: Any) -> None:
        super().__init__(msg)
        self.msg, self.kw = msg, kw


def read_word(word: str, in_list: bool, where_: str, lst: str = "") -> tuple[int, int]:
    """Section 8: a prefix word as (network, length), or Refuse."""
    if in_list and ":" not in word and set(word) <= DIGITS | {".", "/"} and word.count("/") <= 1:
        try:
            ipaddress.IPv4Network(word, strict=False)
            raise Refuse("J-MIX", list=lst, word=word, where=where_)
        except ValueError:
            pass
    bad = Refuse("J-PREFIX6", word=word, where=where_)
    if word.count("/") > 1:
        raise bad
    addr, slash, ln = word.partition("/")
    if ":" not in addr or not set(addr) <= HEXW:
        raise bad
    try:
        a = int(ipaddress.IPv6Address(addr))
    except ValueError:
        raise bad from None
    if not slash:
        n = 128
    else:
        if not ln or not set(ln) <= DIGITS or (len(ln) > 1 and ln[0] == "0") or int(ln) > 128:
            raise bad
        n = int(ln)
    if a & ((1 << (128 - n)) - 1):
        raise Refuse("J-BITS6", word=word, where=where_)
    return a, n


def meaning(v: str) -> str | None:
    """Section 9: tcp, udp, icmp, ext, icmpname, other; None for unknown."""
    if v in ("tcp", "6"):
        return "tcp"
    if v in ("udp", "17"):
        return "udp"
    if v in ("icmp6", "58"):
        return "icmp"
    if v in EXT_SET:
        return "ext"
    if v == "icmp":
        return "icmpname"
    if v in OTHER_NAMES:
        return "other"
    if v and set(v) <= DIGITS and len(v) <= 3 and (v == "0" or v[0] != "0") and int(v) <= 255:
        return "other"
    return None


def printed(v: str) -> str:
    return {"6": "tcp", "17": "udp", "58": "icmp6"}.get(v, v)


def lpm(entries: list[tuple[int, int, bool]], ip: int) -> bool:
    best: tuple[int, bool] | None = None
    for net, n, exc in entries:
        if (ip ^ net) >> (128 - n) == 0:
            if best is None or n > best[0] or (n == best[0] and exc):
                best = (n, exc)
    return best is not None and not best[1]


def port_set(v: str, where_: str) -> tuple[int, int]:
    if v in PORT_NAMES:
        return PORT_NAMES[v], PORT_NAMES[v]
    if v and set(v) <= DIGITS:
        if len(v.lstrip("0")) > 5 or int(v) > 65535:
            raise Refuse("T-PORTNAME", value=v, where=where_)
        return int(v), int(v)
    a, dash, b = v.partition("-")
    if dash and a and b and set(a) <= DIGITS and set(b) <= DIGITS:
        if int(a) > int(b):
            raise Refuse("T-PORTS", value=v, where=where_)
        return int(a), int(b)
    raise Refuse("T-PORTNAME", value=v, where=where_)


def ref6(f: Filter6, name: str, q: tuple[Any, ...]) -> list[Any]:
    try:
        return ["answer", *_ref6(f, name, q)]
    except Refuse as r:
        return ["ValueError" if r.msg in PLAIN else "AclError", MSG[r.msg].format(**r.kw)]


def _ref6(f: Filter6, name: str, q: tuple[Any, ...]) -> tuple[bool, int, str]:
    src, dst, port, proto, sport = q
    if proto not in ("ip", "tcp", "udp", "icmp"):
        raise Refuse("T-PROTO", p=proto)
    for x in (src, dst):
        if ipaddress.ip_address(x).version != 6:
            raise Refuse("J-FAM6", name=name)
    for x in (src, dst):
        if "%" in x:
            raise Refuse("J-ZONE", ip=x)
    for p in (port, sport):
        if isinstance(p, bool) or not isinstance(p, int) or not 0 <= p <= 65535:
            raise Refuse("T-PORTQ", p=p)
    if (port or sport) and proto not in ("tcp", "udp"):
        raise Refuse("T-PORTP")
    s, d = int(ipaddress.IPv6Address(src)), int(ipaddress.IPv6Address(dst))
    for i, t in enumerate([t for t in f.terms if not t.off], 1):
        w = f"term {t.name} of filter {name}"
        # J-S2: every address condition read, in order
        sides: dict[str, list[tuple[int, int, bool]]] = {}
        for c in t.conds:
            k = c[0]
            if k not in ADDR and k not in LISTK:
                continue
            if not (len(c) == 2 or (len(c) == 3 and c[2] == "except")):
                raise Refuse("T-SHAPE", condition=" ".join(c), where=w)
            exc = len(c) == 3
            if k in ADDR:
                sides.setdefault(ADDR[k], []).append((*read_word(c[1], False, w), exc))
                continue
            if c[1] not in f.lists:
                raise Refuse("T-NOLIST", list=c[1], where=w)
            if not f.lists[c[1]]:
                raise Refuse("T-EMPTY", list=c[1], where=w)
            for e in f.lists[c[1]]:
                sides.setdefault(LISTK[k], []).append((*read_word(e, True, w, c[1]), exc))
        # J-S3
        if "s" in sides and not lpm(sides["s"], s):
            continue
        if "d" in sides and not lpm(sides["d"], d):
            continue
        if "e" in sides and not (lpm(sides["e"], s) or lpm(sides["e"], d)):
            continue
        # J-S4
        problem: Refuse | None = None
        unknown = False
        pv: list[tuple[str, str, str]] = []  # (kind, value, meaning)
        ports: dict[str, list[str]] = {}
        for c in t.conds:
            k = c[0]
            if k in ADDR or k in LISTK:
                continue
            if k in PROTOK and len(c) == 2:
                m = meaning(c[1])
                if m is None:
                    unknown = True
                    problem = problem or Refuse("T-UNPROTO", word=c[1], where=w)
                else:
                    pv.append((k, c[1], m))
            elif k in PORTK and len(c) == 2:
                ports.setdefault(k, []).append(c[1])
            else:
                problem = problem or Refuse("T-COND", condition=" ".join(c), where=w)
        # J-S5
        if proto != "ip" and not unknown:
            passed = False
            for kind in PROTOK:
                ms = [m for k, _, m in pv if k == kind]
                if ms and "ext" not in ms and not (proto == "icmp" and "icmpname" in ms) and proto not in ms:
                    passed = True
            if passed:
                continue
        # J-S6, J-S7
        if problem:
            raise problem
        ext = [v for _, v, m in pv if m == "ext"]
        if ext:
            raise Refuse("J-EXT", word=ext[0], where=w)
        if proto == "icmp" and any(m == "icmpname" for _, _, m in pv):
            raise Refuse("J-ICMP4", where=w)
        # J-S8
        ranges = {k: [port_set(v, w) for v in vs] for k, vs in ports.items()}
        # J-S9 to J-S11
        if proto == "ip" and pv:
            raise Refuse("T-ONLY", protos=", ".join(dict.fromkeys(printed(v) for _, v, _ in pv)), where=w)
        if ranges:
            if proto not in ("tcp", "udp"):
                raise Refuse("T-BYPORT", where=w)
            # J-S12, J-S13: one side after the other; a source port given and not in its ports passes the term
            # over before the destination side is looked at (today's order on inet, seen on the code at c347b8c)
            out = False
            for k, which, p in (("source-port", "src_port", sport), ("destination-port", "port", port)):
                if k in ranges:
                    if p == 0:
                        raise Refuse("T-GIVE", which=which, where=w)
                    if not any(a <= p <= b for a, b in ranges[k]):
                        out = True
                        break
            if out:
                continue
            if "port" in ranges:
                given = [p for p in (port, sport) if p]
                if not any(a <= p <= b for p in given for a, b in ranges["port"]):
                    if len(given) < 2:
                        raise Refuse("T-EITHER", where=w)
                    continue
        # J-S14
        finals: list[str] = []
        for x in t.then:
            if x in ("accept", "discard", "next term") or x == "reject" or x.startswith("reject "):
                finals.append("discard" if x.startswith("reject") else x)
            elif x.split()[0] in ("count", "log", "syslog"):
                pass
            else:
                raise Refuse("T-ACTION", action=x, where=w)
        if len(set(finals)) > 1:
            raise Refuse("T-TWO", where=w)
        fin = finals[0] if finals else "accept"
        if fin == "next term":
            continue
        return fin == "accept", i, t.name
    if proto in ("tcp", "udp"):
        return False, 0, "implicit discard"
    raise Refuse("J-END-ICMP" if proto == "icmp" else "J-END-IP", name=name)


# ---- writing a model as Junos text (braces or set form)

def _conds_braces(conds: list[list[str]]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(conds):
        j = i
        while j < len(conds) and conds[j][0] == conds[i][0]:
            j += 1
        run, k = conds[i:j], conds[i][0]
        if k in ADDR or k in LISTK:
            out += [f"{k} {{"] + [" ".join(c[1:]) + ";" for c in run] + ["}"]
        elif k in PROTOK + PORTK and all(len(c) == 2 for c in run) and len(run) > 1:
            out.append(f"{k} [ " + " ".join(c[1] for c in run) + " ];")  # brackets in braces only (L8)
        else:
            out += [" ".join(c) + ";" for c in run]
        i = j
    return out


def render(f: Filter6, form: str, name: str = "R6") -> str:
    if form == "set":
        base = f"set firewall family inet6 filter {name} term "
        out = ["set system host-name lab1", "set firewall family inet filter OTHER term o then accept"]
        for t in f.terms:
            out += [f"{base}{t.name} from " + " ".join(c) for c in t.conds]
            out += [f"{base}{t.name} then {x}" for x in t.then]
        for n, es in f.lists.items():
            out += [f"set policy-options prefix-list {n} {e}" for e in es] or [f"set policy-options prefix-list {n}"]
        out += [f"deactivate firewall family inet6 filter {name} term {t.name}" for t in f.terms if t.off]
        return "\n".join(out) + "\n"
    body: list[str] = []
    for t in f.terms:
        body.append(("inactive: " if t.off else "") + f"term {t.name} {{")
        if t.conds:
            body += ["from {"] + _conds_braces(t.conds) + ["}"]
        if len(t.then) == 1:
            body.append(f"then {t.then[0]};")
        elif t.then:
            body += ["then {"] + [f"{x};" for x in t.then] + ["}"]
        body.append("}")
    pol = ""
    if f.lists:
        pol = "policy-options {\n" + "".join(
            (f"prefix-list {n} {{\n" + "".join(f"{e};\n" for e in es) + "}\n") if es else f"prefix-list {n};\n"
            for n, es in f.lists.items()) + "}\n"
    return ("system {\nhost-name lab1;\n}\nfirewall {\nfamily inet {\nfilter OTHER {\nterm o {\nthen accept;\n}\n}\n"
            "}\nfamily inet6 {\nfilter " + name + " {\n" + "\n".join(body) + "\n}\n}\n}\n" + pol)


# ---- the random filters (15.4 item 3)

LENS = [0, 32, 48, 56, 64, 96, 120, 127, 128]
BASES = [0x20010DB8000A << 80, 0x20010DB8000B << 80]
OUTSIDE = 0x20010DB80009 << 80
REFUSED_R = ["hop-limit 255", "tcp-established", "tcp-flags syn", "icmp-type echo-request", "icmp-code 0",
             "traffic-class ef", "next-header-except tcp", "payload-protocol-except udp", "source-port-except 22",
             "destination-port-except 22", "port-except 53", "packet-length 100", "interface ge-0/0/1.0",
             "protocol tcp", "extension-headers routing", "flow-label 1", "is-fragment", "dscp ef",
             "service-filter-hit", "tcp-initial"]
UNKNOWN_R = ["06", "00", "256", "6-17", "icmpv6", "mobility", "TCP", "６", "1000"]
OTHER_R = sorted(OTHER_NAMES) + ["2", "47", "50", "59", "139", "140", "253", "254", "255"]


def style(rnd: random.Random, net: int, n: int) -> str:
    a = ipaddress.IPv6Address(net)
    c = rnd.random()
    text = a.exploded if c < 0.15 else a.compressed.upper() if c < 0.3 else a.compressed
    return text if n == 128 and rnd.random() < 0.5 else f"{text}/{n}"


def r_prefix(rnd: random.Random, pool: list[int]) -> str:
    a = rnd.choice(BASES) | rnd.getrandbits(80)
    pool.append(a)
    n = rnd.choice(LENS)
    return style(rnd, a & ~((1 << (128 - n)) - 1) & ((1 << 128) - 1), n)


def r_proto(rnd: random.Random) -> str:
    c = rnd.random()
    if c < 0.05:
        return rnd.choice(sorted(EXT_SET))
    if c < 0.08:
        return rnd.choice(UNKNOWN_R)
    if c < 0.13:
        return rnd.choice(["icmp", "1"])
    if c < 0.85:
        return rnd.choice(["tcp", "tcp", "6", "udp", "udp", "17", "icmp6", "58"])
    return rnd.choice(OTHER_R)


def r_fault(rnd: random.Random, lists: dict[str, list[str]], pool: list[int]) -> list[list[str]]:
    c = rnd.randrange(7)
    k = rnd.choice(sorted(ADDR))
    if c == 0:  # host bits
        a = rnd.choice(BASES) | rnd.getrandbits(80) | 1
        pool.append(a)
        n = rnd.choice([32, 48, 64, 120])
        return [[k, style(rnd, a, n)]]
    if c == 1:
        return [[k, "192.0.2.0/24"]]
    if c == 2:
        return [[k, "2001:db8:a::1%1/128"]]
    if c == 3:
        return [[k, "2001:db8:a::/064"]]
    lk = rnd.choice(sorted(LISTK))
    if c == 4:
        lists["PL-MIX"] = rnd.sample([r_prefix(rnd, pool), "198.51.100.0/24"], 2)
        return [[lk, "PL-MIX"]]
    if c == 5:
        return [[lk, "PL-NONE"]]
    lists["PL-EMPTY"] = []
    return [[lk, "PL-EMPTY"]]


def r_term6(rnd: random.Random, name: str, lists: dict[str, list[str]], pool: list[int]) -> Term6:
    groups: list[list[list[str]]] = []
    if rnd.random() < 0.8:
        for k, p in (("source-address", 0.45), ("destination-address", 0.4), ("address", 0.12)):
            if rnd.random() < p:
                groups.append([[k, r_prefix(rnd, pool)] + (["except"] if rnd.random() < 0.15 else [])
                               for _ in range(rnd.randint(1, 3))])
    if rnd.random() < 0.2:
        ln = rnd.choice(["PL-A", "PL-B"])
        lists.setdefault(ln, [r_prefix(rnd, pool) for _ in range(rnd.randint(1, 3))])
        groups.append([[rnd.choice(sorted(LISTK)), ln] + (["except"] if rnd.random() < 0.15 else [])])
    nh: list[str] = []
    if rnd.random() < 0.55:
        nh = list(dict.fromkeys(r_proto(rnd) for _ in range(rnd.randint(1, 2))))
        groups.append([["next-header", v] for v in nh])
    if rnd.random() < 0.1:
        groups.append([["payload-protocol", r_proto(rnd)]])
    only_l4 = bool(nh) and all(meaning(v) in ("tcp", "udp") for v in nh)
    for k, p in (("destination-port", 0.6), ("source-port", 0.2), ("port", 0.15)):
        if rnd.random() < (p if only_l4 else 0.1):
            vals = []
            for _ in range(rnd.randint(1, 3)):
                c = rnd.random()
                vals.append(rnd.choice(sorted(PORT_NAMES)) if c < 0.35 else
                            rnd.choice(T_PORT_RANGES) if c < 0.6 else rnd.choice(T_PORT_NUMBERS))
            groups.append([[k, v] for v in dict.fromkeys(vals)])
    if rnd.random() < 0.08:
        groups.append([rnd.choice(REFUSED_R).split()])
    if rnd.random() < 0.08:
        groups.append(r_fault(rnd, lists, pool))
    rnd.shuffle(groups)
    conds = [c for g in groups for c in g]
    c = rnd.random()
    action = ("accept" if c < 0.3 else "discard" if c < 0.5 else "reject" if c < 0.6 else
              "reject tcp-reset" if c < 0.65 else "next term" if c < 0.77 else None)
    then = [f"count c-{name}"] if rnd.random() < 0.3 else []
    if rnd.random() < 0.1:
        then.append("log")
    if action:
        then.append(action)
    if not then and not (conds and rnd.random() < 0.5):
        then.append(f"count c-{name}")
    return Term6(name, conds, then, rnd.random() < 0.05)


def r_filter6(rnd: random.Random) -> tuple[Filter6, list[int]]:
    lists: dict[str, list[str]] = {}
    pool: list[int] = []
    names = rnd.sample(["t1", "t2", "t3", "t4", "t5", "t6", "allow-ssh", "block-bad", "mgmt", "rest"], rnd.randint(1, 6))
    return Filter6([r_term6(rnd, n, lists, pool) for n in names], lists), pool


def r_addr(rnd: random.Random, pool: list[int]) -> str:
    c = rnd.random()
    if pool and c < 0.45:
        a = rnd.choice(pool)
    elif pool and c < 0.7:
        a = rnd.choice(pool) ^ (1 << rnd.randrange(0, 80))
    elif c < 0.85:
        a = rnd.choice(BASES) | rnd.getrandbits(80)
    else:
        a = OUTSIDE | rnd.getrandbits(80)
    return ipaddress.IPv6Address(a).compressed


def r_question(rnd: random.Random, pool: list[int]) -> tuple[Any, ...]:
    src, dst = r_addr(rnd, pool), r_addr(rnd, pool)
    proto = rnd.choices(["ip", "tcp", "udp", "icmp"], [0.15, 0.35, 0.35, 0.15])[0]
    port = sport = 0
    if proto in ("tcp", "udp"):
        port, sport = rnd.choice(Q_PORTS + [0]), rnd.choice(Q_PORTS + [0])
    if rnd.random() < 0.02:  # an IPv4 address or a zone
        c = rnd.randrange(3)
        src, dst = ("192.0.2.1", dst) if c == 0 else (src, "198.51.100.1") if c == 1 else (src + "%eth0", dst)
    return (src, dst, port, proto, sport)


def _ref_counts(results: list[tuple[tuple[Any, ...], list[Any]]]) -> tuple[int, int]:
    answered = sum(r[0] == "answer" for _, r in results)
    end = sum(r == END and q[3] in ("tcp", "udp") for q, r in results)
    return answered, end


def test_second_evaluator_against_the_code(tmp_path: Path) -> None:
    """15.4 item 4: 400 filters, 10 000 questions; the code's result equals ref6's, sentence included."""
    rnd = random.Random(20261210)
    bad: list[str] = []
    results = []
    for _ in range(400):
        f, pool = r_filter6(rnd)
        text = render(f, rnd.choice(["set", "braces"]))
        c = load(tmp_path, text)
        got_f = get(c, "R6")
        want_f = ["acl", f"Acl(R6, filter6, {sum(not t.off for t in f.terms)} terms)",
                  [t.name for t in f.terms if not t.off]]
        if got_f != want_f:
            bad.append(f"{text}\n  acl(): want {want_f}\n  got {got_f}")
            for _ in range(25):
                results.append((r_question(rnd, pool), ["skipped"]))
            continue
        a = acl(c, "R6")
        for _ in range(25):
            q = r_question(rnd, pool)
            want = ref6(f, "R6", q)
            results.append((q, want))
            got = ask(a, q[0], q[1], port=q[2], protocol=q[3], src_port=q[4])
            if got != want:
                bad.append(f"{text}\n  {q}\n  want {want}\n  got  {got}")
    assert len(results) == 10_000
    assert not bad, f"{len(bad)} disagreements, first ones:\n" + "\n\n".join(x[-3000:] for x in bad[:3])
    answered, end = _ref_counts(results)
    assert answered >= 3000 and end >= 300, (answered, end)


def test_second_evaluator_counts() -> None:
    """15.4 item 4 on the evaluator alone: the random questions are worth asking (runs without the code)."""
    rnd = random.Random(20261210)
    results = []
    for _ in range(400):
        f, pool = r_filter6(rnd)
        rnd.choice(["set", "braces"])
        results += [(q, ref6(f, "R6", q)) for q in (r_question(rnd, pool) for _ in range(25))]
    answered, end = _ref_counts(results)
    assert answered >= 3000 and end >= 300, (answered, end)


def test_second_evaluator_self_check() -> None:
    """ref6 on models of some hand cases, so that agreement means something (runs without the code)."""
    def probe(*conds: str, lists: dict[str, list[str]] | None = None) -> Filter6:
        return Filter6([Term6("a", [c.split() for c in conds], ["discard"]), Term6("b", [], ["accept"])], lists or {})
    g = "G"
    assert ref6(probe("address 2001:db8::/32", "address 2001:db8:1::/48 except"), g, TCP22) == PA
    assert ref6(probe("source-address 2001:db8:9::/48", "next-header routing"), g, TCP22) == PB
    assert ref6(probe("next-header routing", "next-header icmp"), g, ICMP) == err("J-EXT", "a", word="routing")
    assert ref6(probe("next-header icmp6", "payload-protocol icmp"), g, IPQ) == only("icmp6, icmp")
    assert ref6(probe("next-header udp", "destination-port nosuch"), g, TCP22) == PB
    assert ref6(probe("next-header icmp", "hop-limit 5"), g, ICMP) == err("T-COND", "a", condition="hop-limit 5")
    assert ref6(probe("source-port 1024-65535", "destination-port 22"), g, Q(port=23, protocol="tcp")) == err(
        "T-GIVE", "a", which="src_port")
    assert ref6(probe("source-prefix-list P", lists={"P": ["2001:db8::1/32", "192.0.2.0/24"]}), g, TCP22) == err(
        "J-BITS6", "a", word="2001:db8::1/32")
    assert ref6(probe("source-address 2001:DB8:1::/48"), g, TCP22) == PA
    assert ref6(Filter6([Term6("a", [], ["next term"])], {}), g, ICMP) == err("J-END-ICMP", name="G")
    assert ref6(probe(), g, Q("192.0.2.1", D0, 70000, "tcp")) == err("J-FAM6", name="G")


def test_both_renderings_agree(tmp_path: Path) -> None:
    """J-T27: random filters in braces and set form agree on every question (own seed 20261211)."""
    rnd = random.Random(20261211)
    for _ in range(60):
        f, pool = r_filter6(rnd)
        c1, c2 = load(tmp_path, render(f, "braces")), load(tmp_path, render(f, "set"))
        a1, a2 = get(c1, "R6"), get(c2, "R6")
        assert a1 == a2 and a1[0] == "acl" and "filter6" in a1[1], (a1, a2)
        f1, f2 = acl(c1, "R6"), acl(c2, "R6")
        for _ in range(20):
            q = r_question(rnd, pool)
            kw = {"port": q[2], "protocol": q[3], "src_port": q[4]}
            assert ask(f1, q[0], q[1], **kw) == ask(f2, q[0], q[1], **kw), q
