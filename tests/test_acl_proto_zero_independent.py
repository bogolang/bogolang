"""Independent tests of protocol 0 on a plain IOS list line (DESIGN.md 90.62).

Written from the contract (90.62, cases Z1 to Z30) only. The writer never read bogolang/acl.py or
bogolang/junosacl.py. The builder never edits this file: a disagreement goes to the orchestrator.

Not checked here, the builder's part of the contract: Z31 (goldens byte for byte), Z32 (Junos),
Z34 (the conformance case), Z35 (pages), Z36 (the whole-file run). Z33: test T63 of
tests/test_acl_groups_independent.py must change its third assert to the M-ZERO sentence
"Line 'deny 0 any any' of T names the protocol number 0. The access-list test does not know what
the device makes of it."; its first two asserts (E10) stay. This file does not touch it.

Text only: no device, no network, no subprocess.
"""
from __future__ import annotations

from typing import Any

import pytest

from bogolang.acl import AclError, acl
from bogolang.device import Config, Device
from bogolang.net import IP

A, B, C = "192.0.2.10", "198.51.100.20", "203.0.113.5"
QT: dict[str, Any] = {"protocol": "tcp", "port": 80}
QU: dict[str, Any] = {"protocol": "udp", "port": 53}
QI: dict[str, Any] = {"protocol": "icmp"}
QP: dict[str, Any] = {"protocol": "ip"}
ALL = {"Qt": QT, "Qu": QU, "Qi": QI, "Qp": QP}
LINE2 = "permitted by line 2: permit ip any any"
SAY = " Say which protocol you mean, for example protocol=\"tcp\", port=443."
BOTH = ["ios", "iosxe"]

# The odd numbers of Z19 and Z20. The 5 000-digit words are built here, not typed.
ODD = ["00", "000", "06", "017", "256", "999", "²", "٦", "６", "0" * 5000, "1" * 5000]
ODD_IDS = ["00", "000", "06", "017", "256", "999", "U+00B2", "U+0666", "U+FF16", "0x5000", "1x5000"]


def cfg(text: str, platform: str = "ios") -> Config:
    return Config(Device(name="r1", ip=IP("192.0.2.1"), platform=platform), text, "")


def named(*lines: str, groups: str = "", name: str = "T", kind: str = "extended") -> str:
    body = "".join(f" {x}\n" for x in lines)
    return f"hostname r1\n!\n{groups}ip access-list {kind} {name}\n{body}!\nend\n"


def ask(c: Config, name: str, q: dict[str, Any], src: str = A, dst: str = B) -> str:
    """str() of the verdict, or the text of the AclError, checked to be AclError exactly.
    Any other exception (ValueError among them) goes through and fails the test (Z30)."""
    try:
        v = acl(c, name).permits(IP(src), IP(dst), **q)
    except AclError as e:
        assert type(e) is AclError, type(e)
        return str(e)
    return str(v)


def all_four(c: Config, name: str = "T", src: str = A, dst: str = B) -> dict[str, str]:
    return {k: ask(c, name, q, src, dst) for k, q in ALL.items()}


def same4(text: str) -> dict[str, str]:
    return {k: text for k in ALL}


def mzero(line: str, name: str = "T") -> str:
    return f"Line {line!r} of {name} names the protocol number 0. The access-list test does not know what the device makes of it."


def mproto(w: str, line: str) -> str:
    return f"The access-list test does not know the protocol '{w}' in this line: {line}"


def decides(line: str, what: str, name: str = "T") -> str:
    return f"Line {line!r} of {name} decides only {what} traffic between these addresses." + SAY


def eword(word: str, line: str) -> str:
    return f"The access-list test does not understand '{word}' in this line: {line}"


def eaddr(word: str, line: str) -> str:
    return f"The access-list test cannot read the address '{word}' in this line: {line}"


def grp(name: str, *members: str, kind: str = "network") -> str:
    return f"object-group {kind} {name}\n" + "".join(f" {m}\n" for m in members)


L_AB = "deny 0 host 192.0.2.10 host 198.51.100.20"


# ============================================================== Z1 to Z30

@pytest.mark.parametrize("platform", BOTH)
def test_z01_deny_zero_matching_hosts(platform: str) -> None:
    c = cfg(named(L_AB, "permit ip any any"), platform)
    assert all_four(c) == same4(mzero(L_AB))


@pytest.mark.parametrize("platform", BOTH)
def test_z02_permit_zero_any_any_then_deny(platform: str) -> None:
    c = cfg(named("permit 0 any any", "deny ip any any"), platform)
    assert all_four(c) == same4(mzero("permit 0 any any"))


def test_z03_permit_zero_alone() -> None:
    assert all_four(cfg(named("permit 0 any any"))) == same4(mzero("permit 0 any any"))


def test_z04_source_does_not_match() -> None:
    assert all_four(cfg(named(f"deny 0 host {C} any", "permit ip any any"))) == same4(LINE2)


def test_z05_destination_does_not_match() -> None:
    assert all_four(cfg(named(f"deny 0 any host {C}", "permit ip any any"))) == same4(LINE2)


@pytest.mark.parametrize("line, expect", [
    ("deny 0 192.0.2.0 0.0.0.255 any", "zero"),
    ("deny 0 192.0.2.0 0.0.255.10 any", "zero"),
    ("deny 0 192.0.2.0 0.0.255.5 any", "line2"),
], ids=["wild-255", "gaps-holds-A", "gaps-not-A"])
def test_z06_wildcards(line: str, expect: str) -> None:
    got = all_four(cfg(named(line, "permit ip any any")))
    assert got == same4(mzero(line) if expect == "zero" else LINE2)


def test_z07_sequence_numbers() -> None:
    c = cfg(named(f"10 {L_AB}", "20 permit ip any any"))
    assert all_four(c) == same4(mzero(L_AB))


@pytest.mark.parametrize("platform", BOTH)
@pytest.mark.parametrize("number", ["101", "2001"])
def test_z08_numbered_list(platform: str, number: str) -> None:
    text = f"hostname r1\n!\naccess-list {number} {L_AB}\naccess-list {number} permit ip any any\n!\nend\n"
    assert all_four(cfg(text, platform), number) == same4(mzero(L_AB, number))


@pytest.mark.parametrize("tail", ["log", "log-input", "log MYTAG"])
def test_z09_log_words(tail: str) -> None:
    line = f"{L_AB} {tail}"
    assert all_four(cfg(named(line, "permit ip any any"))) == same4(mzero(line))


def test_z10_port_test_after_destination() -> None:
    line = "deny 0 any any eq 80"
    assert all_four(cfg(named(line, "permit ip any any"))) == same4(eword("eq", line))


def test_z11_port_test_source_not_matching() -> None:
    assert all_four(cfg(named(f"deny 0 host {C} any eq 80", "permit ip any any"))) == same4(LINE2)


@pytest.mark.parametrize("tail, word", [
    ("fragments", "fragments"), ("time-range T1", "time-range"), ("established", "established"), ("dscp ef", "dscp"),
])
def test_z12_unknown_words(tail: str, word: str) -> None:
    line = f"deny 0 any any {tail}"
    assert all_four(cfg(named(line, "permit ip any any"))) == same4(eword(word, line))
    assert all_four(cfg(named(f"deny 0 host {C} any {tail}", "permit ip any any"))) == same4(LINE2)


Z13 = [
    ("", f"deny 0 host {C} eq 80 any", eaddr("eq", f"deny 0 host {C} eq 80 any")),
    ("", f"deny 0 {C} any",
     f"The access-list test cannot read this line, the address '{C}' has no wildcard: deny 0 {C} any"),
    ("", "deny 0 host 2001:db8::1 any",
     "The access-list test reads IPv4 lists only. Line: deny 0 host 2001:db8::1 any"),
    ("", "deny 0 object-group MISSING any",
     "The access-list test cannot find the object group 'MISSING' named in this line: deny 0 object-group MISSING any"),
    (grp("BAD", "host name.example"), "deny 0 object-group BAD any",
     "The access-list test does not understand 'host name.example' in the object group 'BAD' of this line: "
     "deny 0 object-group BAD any"),
]


@pytest.mark.parametrize("groups, line, message", Z13, ids=["eq", "no-wildcard", "ipv6", "missing", "bad-member"])
def test_z13_read_errors(groups: str, line: str, message: str) -> None:
    assert all_four(cfg(named(line, "permit ip any any", groups=groups))) == same4(message)


def test_z14_network_group_on_a_zero_line() -> None:
    c = cfg(named("deny 0 object-group G any", "permit ip any any", groups=grp("G", f"host {C}")))
    assert all_four(c) == same4(LINE2)
    c = cfg(named("deny 0 object-group G2 any", "permit ip any any", groups=grp("G2", f"host {A}")))
    assert all_four(c) == same4(mzero("deny 0 object-group G2 any"))


def test_z15_group_nested_too_deep() -> None:
    # G0 holds G1, ..., G100 holds G101: G101 is at level 101 (90.57). The bottom holds A.
    groups = "".join(grp(f"G{i}", f"group-object G{i + 1}") for i in range(101)) + grp("G101", f"host {A}")
    line = "deny 0 object-group G0 any"
    c = cfg(named(line, "permit ip any any", groups=groups))
    e11 = ("The object group 'G0' holds groups nested too deep for the access-list test to follow, so it cannot "
           f"read this line: {line}")
    assert ask(c, "T", QT) == e11
    assert ask(c, "T", QP) == e11


def test_z16_order_tcp_line_first() -> None:
    c = cfg(named("permit tcp any any", "deny 0 any any"))
    assert all_four(c) == {
        "Qt": "permitted by line 1: permit tcp any any",
        "Qu": mzero("deny 0 any any"),
        "Qi": mzero("deny 0 any any"),
        "Qp": decides("permit tcp any any", "tcp"),
    }


def test_z17_deciding_line_first() -> None:
    c = cfg(named(f"deny ip host {A} host {B}", "deny 0 object-group MISSING any"))
    assert all_four(c) == same4(f"denied by line 1: deny ip host {A} host {B}")


@pytest.mark.parametrize("platform", BOTH)
def test_z18_after_another_protocol(platform: str) -> None:
    c = cfg(named("permit gre any any", "deny 0 any any", "permit ip any any"), platform)
    z = mzero("deny 0 any any")
    assert all_four(c) == {"Qt": z, "Qu": z, "Qi": z, "Qp": decides("permit gre any any", "gre")}


@pytest.mark.parametrize("platform", BOTH)
@pytest.mark.parametrize("w", ODD, ids=ODD_IDS)
def test_z19_odd_numbers_that_match(platform: str, w: str) -> None:
    line = f"deny {w} host {A} host {B}"
    assert all_four(cfg(named(line, "permit ip any any"), platform)) == same4(mproto(w, line))


@pytest.mark.parametrize("w", ODD, ids=ODD_IDS)
def test_z20_odd_numbers_that_do_not_match(w: str) -> None:
    assert all_four(cfg(named(f"deny {w} host {C} any", "permit ip any any"))) == same4(LINE2)


@pytest.mark.parametrize("line, message", [
    (f"deny 06 host {C} eq 80 any", eaddr("eq", f"deny 06 host {C} eq 80 any")),
    ("deny 256 any any eq 80", eword("eq", "deny 256 any any eq 80")),
], ids=["06-address", "256-port"])
def test_z21_odd_numbers_with_a_read_error(line: str, message: str) -> None:
    assert all_four(cfg(named(line, "permit ip any any"))) == same4(message)


def test_z22_plain_numbers_unchanged() -> None:
    def c(w: str) -> Config:
        return cfg(named(f"deny {w} host {A} host {B}", "permit ip any any"))
    line1 = f"deny 1 host {A} host {B}"
    assert all_four(c("1")) == {
        "Qt": LINE2, "Qu": LINE2, "Qi": f"denied by line 1: {line1}", "Qp": decides(line1, "icmp")}
    assert ask(c("6"), "T", QT) == f"denied by line 1: deny 6 host {A} host {B}"
    assert ask(c("17"), "T", QU) == f"denied by line 1: deny 17 host {A} host {B}"
    for w in ("255", "50"):
        got = all_four(c(w))
        assert got == {"Qt": LINE2, "Qu": LINE2, "Qi": LINE2, "Qp": decides(f"deny {w} host {A} host {B}", w)}


def test_z23_plain_numbers_keep_the_early_pass_over() -> None:
    line = f"deny 255 host {C} eq 80 any"
    assert all_four(cfg(named(line, "permit ip any any"))) == {
        "Qt": LINE2, "Qu": LINE2, "Qi": LINE2, "Qp": eaddr("eq", line)}


def test_z24_protocol_names_unchanged() -> None:
    got = all_four(cfg(named(f"deny esp host {A} host {B}", "permit ip any any")))
    assert {k: got[k] for k in ("Qt", "Qu", "Qi")} == {"Qt": LINE2, "Qu": LINE2, "Qi": LINE2}
    line = f"deny hopopt host {C} any"
    assert all_four(cfg(named(line, "permit ip any any"))) == same4(mproto("hopopt", line))


def test_z25_standard_lists_unchanged() -> None:
    zero = eaddr("0", "permit 0")
    assert all_four(cfg("hostname r1\n!\naccess-list 1 permit 0\n!\nend\n"), "1") == same4(zero)
    assert all_four(cfg(named("permit 0", "deny any", name="S", kind="standard")), "S") == same4(zero)
    text = "hostname r1\n!\naccess-list 1 permit 0.0.0.0\naccess-list 1 deny any\n!\nend\n"
    assert all_four(cfg(text), "1") == same4("denied by line 2: deny any")


def test_z26_service_member_unchanged() -> None:
    c = cfg(named("permit object-group S0 any any", "deny ip any any", groups=grp("S0", "0", kind="service")))
    assert all_four(c) == same4(
        "The object group 'S0' holds the protocol number 0. The access-list test does not know what the device "
        "makes of it. Line: permit object-group S0 any any")


def test_z27_asa_unchanged() -> None:
    text = (f"hostname fw1\naccess-list T extended deny 0 host {C} any\n"
            "access-list T extended permit ip any any\n")
    assert all_four(cfg(text, "asa")) == same4(mzero(f"deny 0 host {C} any"))


def test_z28_nxos_unchanged() -> None:
    text = f"hostname sw1\nip access-list T\n  10 deny 0 {C}/32 any\n  20 permit ip any any\n"
    assert all_four(cfg(text, "nxos")) == same4(mproto("0", f"10 deny 0 {C}/32 any"))


def test_z29_ipv6_unchanged() -> None:
    first = "permit 0 host 2001:db8::1 host 2001:db8::2"
    text = (f"hostname r1\n!\nipv6 access-list V6\n {first}\n deny 0 host 2001:db8::9 any\n"
            " permit ipv6 any any\n!\nend\n")
    c = cfg(text)
    assert all_four(c, "V6", "2001:db8::1", "2001:db8::2") == same4(
        f"Line {first!r} of V6 names the IPv6 extension header '0' as its protocol. The test cannot say which "
        "extension headers the traffic carries.")
    assert all_four(c, "V6", "2001:db8::5", "2001:db8::2") == same4("permitted by line 3: permit ipv6 any any")


# Z30: every list of Z1 to Z21, all four questions, nothing but AclError or a verdict. ask() lets any
# other exception through, so each test above checks it too; this one checks it without the answers.
Z30_LISTS: list[tuple[str, str]] = [
    ("Z1", named(L_AB, "permit ip any any")),
    ("Z2", named("permit 0 any any", "deny ip any any")),
    ("Z3", named("permit 0 any any")),
    ("Z4", named(f"deny 0 host {C} any", "permit ip any any")),
    ("Z5", named(f"deny 0 any host {C}", "permit ip any any")),
    ("Z6", named("deny 0 192.0.2.0 0.0.255.10 any", "permit ip any any")),
    ("Z7", named(f"10 {L_AB}", "20 permit ip any any")),
    ("Z9", named(f"{L_AB} log MYTAG", "permit ip any any")),
    ("Z10", named("deny 0 any any eq 80", "permit ip any any")),
    ("Z11", named(f"deny 0 host {C} any eq 80", "permit ip any any")),
    ("Z12", named("deny 0 any any dscp ef", "permit ip any any")),
    ("Z14", named("deny 0 object-group G2 any", "permit ip any any", groups=grp("G2", f"host {A}"))),
    ("Z16", named("permit tcp any any", "deny 0 any any")),
    ("Z17", named(f"deny ip host {A} host {B}", "deny 0 object-group MISSING any")),
    ("Z18", named("permit gre any any", "deny 0 any any", "permit ip any any")),
    ("Z21", named("deny 256 any any eq 80", "permit ip any any")),
] + [(f"Z13-{i}", named(line, "permit ip any any", groups=g)) for i, (g, line, _) in enumerate(Z13)] \
  + [(f"Z19-{i}", named(f"deny {w} host {A} host {B}", "permit ip any any")) for i, w in zip(ODD_IDS, ODD)] \
  + [(f"Z20-{i}", named(f"deny {w} host {C} any", "permit ip any any")) for i, w in zip(ODD_IDS, ODD)]


@pytest.mark.parametrize("platform", BOTH)
@pytest.mark.parametrize("key, text", Z30_LISTS, ids=[k for k, _ in Z30_LISTS])
def test_z30_only_acl_error(platform: str, key: str, text: str) -> None:
    c = cfg(text, platform)
    for q in ALL.values():
        for src in (A, C):
            ask(c, "T", q, src)
    numbered = f"access-list 101 {L_AB}\naccess-list 101 permit ip any any\n"
    for q in ALL.values():
        ask(cfg(numbered, platform), "101", q)
