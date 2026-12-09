"""IPv6 access lists of IOS and IOS-XE in the access-list test (DESIGN.md 90.51, step 2a).

The builder's own tests: the main cases of 14.2, each message of section 11 once, the end of the
list, the order rule, the family mistakes, the hand-built object and pickling. The independent
evaluator is tests/test_acl_ipv6_independent.py.
"""
from __future__ import annotations

import pickle

import pytest

from bogolang.acl import Acl, AclError, Verdict, acl
from bogolang.device import Config, Device
from bogolang.net import IP

SAMPLE = """hostname r1
!
ipv6 access-list LINK-IPV6-ROUTING
 permit ipv6 any FF02::/124
!
ipv6 access-list EDGE6-IN
 remark admin range to the server
 permit tcp 2001:DB8:A::/48 host 2001:DB8:B::10 eq 22
 permit tcp any host 2001:db8:b::10 eq www
 sequence 25 deny tcp any host 2001:db8:b::10 eq telnet log
 permit udp any host 2001:db8:b::53 eq domain
 permit icmp any 2001:db8:b::/64 echo-request
 permit icmp any any nd-na
 permit icmp any any nd-ns
 deny ipv6 2001:db8:bad::/48 any log-input
 permit esp any host 2001:db8:b::1
 permit tcp any host 2001:db8:b::20 established
 permit udp any range 1024 65535 host 2001:db8:b::30 eq 5060
!
ip access-list extended V4-IN
 permit tcp any host 192.0.2.10 eq www
!
end
"""
C = "2001:db8:c::5"
EDGE = "EDGE6-IN"
LINK = "LINK-IPV6-ROUTING"


def cfg(text: str, platform: str = "iosxe") -> Config:
    return Config(Device(name="r1", ip=IP("192.0.2.1"), platform=platform), text, "")


def v6(*entries: str) -> Config:
    return cfg("ipv6 access-list T\n" + "".join(f" {e}\n" for e in entries) + "!\nend\n")


def ask(c: Config | Acl, name: str, src: str, dst: str, port: int = 0, protocol: str = "ip",
        src_port: int = 0) -> Verdict:
    a = c if isinstance(c, Acl) else acl(c, name)
    return a.permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port)


def said(c: Config | Acl, name: str, *q: object, **kw: object) -> tuple[str, str]:
    """(type name, text) of what the question gives: the verdict as text, or the error."""
    try:
        return "answer", str(ask(c, name, *q, **kw))  # type: ignore[arg-type]
    except ValueError as e:
        return type(e).__name__, str(e)


S = cfg(SAMPLE)
P, Q = "2001:db8:1::1", "2001:db8:2::1"


def word(w: str, line: str) -> tuple[str, str]:
    return "AclError", f"The access-list test does not understand '{w}' in this line: {line}"


# ---------------------------------------------------------------- finding the list (section 5)

def test_sample_read() -> None:  # T1
    a = acl(S, EDGE)
    assert (repr(a), a.kind, len(a.lines)) == ("Acl(EDGE6-IN, ipv6, 11 lines)", "ipv6", 11)
    assert a.lines[2] == "sequence 25 deny tcp any host 2001:db8:b::10 eq telnet log"


def test_ipv4_list_of_same_name_first_and_names() -> None:  # T49, T50
    c = cfg("ip access-list extended X\n permit ip any any\n!\nipv6 access-list X\n deny ipv6 any any\n!\n")
    assert repr(acl(c, "X")) == "Acl(X, extended, 1 lines)"
    c = cfg("ipv6 access-list V6\n permit ipv6 any any\n")
    for name in ("v6", "NOPE"):
        with pytest.raises(ValueError) as e:
            acl(c, name)
        assert type(e.value) is ValueError
        assert str(e.value) == f"There is no access list '{name}' in the configuration of r1. Lists found: none."
    assert acl(c, " V6 ").lines == ["permit ipv6 any any"]


def test_head_of_more_words_is_not_the_list_and_blocks_join() -> None:  # 5.2, T51
    c = cfg("ipv6 access-list T extra\n permit ipv6 any any\n!\nipv6 access-list T\n deny tcp any any eq 22\n!\n"
            "ipv6 access-list T\n permit ipv6 any any\n!\n")
    assert acl(c, "T").lines == ["deny tcp any any eq 22", "permit ipv6 any any"]
    assert said(c, "T", P, Q, 22, "tcp") == ("answer", "denied by line 1: deny tcp any any eq 22")
    assert said(c, "T", P, Q, 23, "tcp") == ("answer", "permitted by line 2: permit ipv6 any any")


# ---------------------------------------------------------------- the sample (14.2, on F4)

@pytest.mark.parametrize("src,dst,port,proto,sport,want", [
    ("2001:db8:a::1", "2001:db8:b::10", 22, "tcp", 0,
     "permitted by line 1: permit tcp 2001:DB8:A::/48 host 2001:DB8:B::10 eq 22"),
    (C, "2001:db8:b::10", 22, "tcp", 0, "denied: implicit deny"),
    (C, "2001:DB8:B::10", 80, "tcp", 0, "permitted by line 2: permit tcp any host 2001:db8:b::10 eq www"),
    (C, "2001:db8:b::10", 23, "tcp", 0, "denied by line 3: deny tcp any host 2001:db8:b::10 eq telnet log"),
    (C, "2001:db8:b::53", 53, "udp", 0, "permitted by line 4: permit udp any host 2001:db8:b::53 eq domain"),
    ("2001:db8:bad::1", "2001:db8:d::1", 80, "tcp", 0, "denied by line 8: deny ipv6 2001:db8:bad::/48 any log-input"),
    (C, "2001:db8:b::20", 53, "udp", 0, "denied: implicit deny"),
    (C, "2001:db8:b::30", 5060, "udp", 40000,
     "permitted by line 11: permit udp any range 1024 65535 host 2001:db8:b::30 eq 5060"),
    (C, "2001:db8:b::30", 5060, "udp", 53, "denied: implicit deny"),
    (C, "2001:db8:d::1", 80, "tcp", 0, "denied: implicit deny"),
])
def test_sample_answers(src: str, dst: str, port: int, proto: str, sport: int, want: str) -> None:  # T2 to T14
    assert said(S, EDGE, src, dst, port, proto, sport) == ("answer", want)


def test_sample_refusals() -> None:  # T7, T10, T11, T13
    kind = "Line 'permit icmp any 2001:db8:b::/64 echo-request' of EDGE6-IN decides only ICMP of kind " \
           "'echo-request'. The test cannot say which kind of ICMP you mean."
    assert said(S, EDGE, C, "2001:db8:b::10", protocol="icmp") == ("AclError", kind)
    only = "Line 'permit icmp any 2001:db8:b::/64 echo-request' of EDGE6-IN decides only icmp traffic between " \
           "these addresses. Say which protocol you mean, for example protocol=\"tcp\", port=443."
    assert said(S, EDGE, C, "2001:db8:b::1") == ("AclError", only)
    assert said(S, EDGE, C, "2001:db8:b::20", 443, "tcp") == \
        word("established", "permit tcp any host 2001:db8:b::20 established")
    assert said(S, EDGE, C, "2001:db8:b::30", 5060, "udp") == ("AclError", (
        "Line 'permit udp any range 1024 65535 host 2001:db8:b::30 eq 5060' of EDGE6-IN decides by port. "
        "Give src_port=... to the test."))


# ---------------------------------------------------------------- the end of the list (section 9)

def test_end_of_list() -> None:  # T16, T17, T58
    for dst, port, proto in (("ff02::5", 0, "ip"), ("FF02::A", 80, "tcp"), ("ff02::f", 521, "udp")):
        assert said(S, LINK, "2001:db8:f::1", dst, port, proto) == \
            ("answer", "permitted by line 1: permit ipv6 any FF02::/124")
    head = "The flow reaches the end of LINK-IPV6-ROUTING, where the device may permit ICMP neighbour discovery " \
           "(nd-na, nd-ns) before the implicit deny. "
    assert said(S, LINK, "2001:db8:f::1", "ff02::10", 80, "tcp") == ("answer", "denied: implicit deny")
    assert said(S, LINK, "2001:db8:f::1", "ff02::10", 53, "udp") == ("answer", "denied: implicit deny")
    assert said(S, LINK, "2001:db8:f::1", "ff02::10", protocol="icmp") == \
        ("AclError", head + "The test cannot say which kind of ICMP you mean.")
    assert said(S, LINK, "2001:db8:f::1", "ff02::10") == \
        ("AclError", head + 'Say which protocol you mean, for example protocol="tcp", port=443.')
    assert said(v6("deny ipv6 any any"), "T", P, Q, protocol="icmp") == \
        ("answer", "denied by line 1: deny ipv6 any any")
    v = ask(S, LINK, "2001:db8:f::1", "ff02::5")
    assert bool(v) and v.number == 1 and v.line == "permit ipv6 any FF02::/124"


def test_empty_list() -> None:  # T26
    for c in (v6("remark x"), cfg("ipv6 access-list T\n!\nend\n")):
        assert acl(c, "T").lines == []
        assert said(c, "T", P, Q, 22, "tcp") == \
            ("AclError", "The IPv6 access list 'T' has no entry. The access-list test does not know what the device "
                         "does with it.")


# ---------------------------------------------------------------- entries and order (section 6)

def test_remarks_and_sequence_kept() -> None:  # T25, T21, T64
    c = v6("remark x", "sequence 5 remark y", "permit ipv6 any any")
    assert acl(c, "T").lines == ["permit ipv6 any any"]
    assert said(c, "T", P, Q) == ("answer", "permitted by line 1: permit ipv6 any any")
    c = v6("sequence 20 permit tcp any any eq 22", "deny tcp any any eq 22")
    assert said(c, "T", P, Q, 22, "tcp") == ("answer", "permitted by line 1: permit tcp any any eq 22")
    c = v6("permit tcp host 2001:db8:9::1 any eq 22", "sequence 15 deny tcp host 2001:db8:1::1 any eq 22",
           "permit tcp any any eq 22")
    v = ask(c, "T", "2001:db8:1::1", Q, 22, "tcp")
    assert (str(v), v.line) == ("denied by line 2: deny tcp host 2001:db8:1::1 any eq 22",
                                "deny tcp host 2001:db8:1::1 any eq 22")
    assert acl(c, "T").lines[1] == "sequence 15 deny tcp host 2001:db8:1::1 any eq 22"


@pytest.mark.parametrize("entries,upper,m,lower,n", [
    (["sequence 20 permit tcp any any eq 22", "sequence 10 deny tcp any any eq 22"],
     "sequence 20 permit tcp any any eq 22", 20, "sequence 10 deny tcp any any eq 22", 10),
    (["permit tcp host 2001:db8:9::1 any eq 22", "permit tcp any any eq 22",
      "sequence 15 deny tcp host 2001:db8:1::1 any eq 22"],
     "permit tcp any any eq 22", 20, "sequence 15 deny tcp host 2001:db8:1::1 any eq 22", 15),
    (["sequence 10 permit tcp any any eq 22", "sequence 10 deny tcp any any eq 22"],
     "sequence 10 permit tcp any any eq 22", 10, "sequence 10 deny tcp any any eq 22", 10),
])
def test_order(entries: list[str], upper: str, m: int, lower: str, n: int) -> None:  # T20, T62, T63
    want = (f"The entries of the IPv6 access list 'T' are not written in the order of their sequence numbers: "
            f"{upper!r} (number {m}) stands above {lower!r} (number {n}). The access-list test does not put "
            f"entries in order by itself.")
    for src in ("2001:db8:1::1", "2001:db8:9::1"):
        assert said(v6(*entries), "T", src, Q, 22, "tcp") == ("AclError", want)


@pytest.mark.parametrize("entry,line", [
    ("10 permit ipv6 any any", "10 permit ipv6 any any"),
    ("sequence 10", "sequence 10"),
    ("evaluate REFLECTOUT", "evaluate REFLECTOUT"),
    ("sequence 010 permit ipv6 any any", "sequence 010 permit ipv6 any any"),
    ("sequence 4294967296 permit ipv6 any any", "sequence 4294967296 permit ipv6 any any"),
])
def test_line_not_understood(entry: str, line: str) -> None:  # T23, T24, 6.3
    assert said(v6(entry), "T", P, Q) == ("AclError", f"The access-list test does not understand this line: {line}")


def test_sequence_at_the_end() -> None:  # T22
    assert said(v6("permit tcp any any eq 22 sequence 10"), "T", P, Q, 22, "tcp") == \
        word("sequence", "permit tcp any any eq 22 sequence 10")
    assert said(v6("permit udp any any sequence 10"), "T", P, Q, 53, "udp") == \
        word("sequence", "permit udp any any sequence 10")
    c = v6("sequence 4294967295 permit tcp any any eq 22 sequence 10")
    assert said(c, "T", P, Q, 22, "tcp") == word("sequence", "permit tcp any any eq 22 sequence 10")


# ---------------------------------------------------------------- protocols (V2, V3, V12, V13)

@pytest.mark.parametrize("p", ["ip", "gre", "icmpv6", "06", "256", "object-group"])
def test_protocol_unknown(p: str) -> None:  # T27
    assert said(v6(f"permit {p} any any", "deny ipv6 any any"), "T", P, Q, 22, "tcp") == \
        ("AclError", f"The access-list test does not know the protocol '{p}' in this line: permit {p} any any")


def test_protocol_numbers() -> None:  # T28, T29
    assert said(v6("permit 6 any any eq 22"), "T", P, Q, 22, "tcp") == ("answer", "permitted by line 1: permit 6 any any eq 22")
    assert said(v6("permit 6 any any eq 22"), "T", P, Q, 23, "tcp") == ("answer", "denied: implicit deny")
    assert said(v6("permit 58 any any"), "T", P, Q, protocol="icmp") == ("answer", "permitted by line 1: permit 58 any any")
    assert said(v6("permit 17 any any eq 53"), "T", P, Q, 53, "udp") == ("answer", "permitted by line 1: permit 17 any any eq 53")
    c = v6("permit 1 any any", "deny ipv6 any any")
    assert said(c, "T", P, Q, protocol="icmp") == ("answer", "denied by line 2: deny ipv6 any any")
    assert said(c, "T", P, Q) == ("AclError", "Line 'permit 1 any any' of T decides only 1 traffic between these "
                                              "addresses. Say which protocol you mean, for example protocol=\"tcp\", port=443.")


@pytest.mark.parametrize("p", ["sctp", "esp", "pcp", "50"])
def test_other_protocol_passed_over(p: str) -> None:  # T30
    assert said(v6(f"permit {p} any any", "deny ipv6 any any"), "T", P, Q, 22, "tcp") == \
        ("answer", "denied by line 2: deny ipv6 any any")


@pytest.mark.parametrize("p", ["ahp", "hbh", "0", "43", "44", "51", "60", "135", "139", "140", "253", "254"])
def test_extension_header(p: str) -> None:  # T30, T31
    assert said(v6(f"permit {p} any any", "permit ipv6 any any"), "T", P, Q, 22, "tcp") == \
        ("AclError", f"Line 'permit {p} any any' of T names the IPv6 extension header '{p}' as its protocol. "
                     "The test cannot say which extension headers the traffic carries.")


def test_extension_header_addresses_first() -> None:  # T32
    assert said(v6("permit hbh host 2001:db8:9::9 any", "permit ipv6 any any"), "T", P, Q, 22, "tcp") == \
        ("answer", "permitted by line 2: permit ipv6 any any")


# ---------------------------------------------------------------- end words and ICMP (V8, V11, V14)

@pytest.mark.parametrize("w,first", [
    ("fragments", "fragments"), ("routing", "routing"), ("routing-type 0", "routing-type"), ("hbh", "hbh"),
    ("mobility", "mobility"), ("mobility-type 5", "mobility-type"), ("dest-option-type 201", "dest-option-type"),
    ("flow-label 7", "flow-label"), ("dscp 46", "dscp"), ("time-range WORK", "time-range"), ("reflect R", "reflect"),
    ("undetermined-transport", "undetermined-transport"), ("log extra", "extra"), ("routing-type", "routing-type"),
])
def test_end_words(w: str, first: str) -> None:  # T33
    line = f"permit ipv6 any any {w}"
    assert said(v6(line, "deny ipv6 any any"), "T", P, Q, 22, "tcp") == word(first, line)


def test_tcp_flags_log_auth() -> None:  # T34, T35, T36, T61
    for f in ("ack", "syn", "established"):
        assert said(v6(f"permit tcp any any eq 22 {f}"), "T", P, Q, 22, "tcp") == word(f, f"permit tcp any any eq 22 {f}")
    for f in ("log", "log-input"):
        assert said(v6(f"permit tcp any any eq 22 {f}"), "T", P, Q, 22, "tcp")[1].startswith("permitted by line 1")
    c = v6("permit tcp host 2001:db8:9::9 any eq 22 established", "deny ipv6 any any")
    assert said(c, "T", P, Q, 22, "tcp") == ("answer", "denied by line 2: deny ipv6 any any")
    assert said(v6("permit tcp any any auth", "permit ipv6 any any"), "T", P, Q, 22, "tcp") == \
        word("auth", "permit tcp any any auth")
    assert said(v6("permit tcp any any auth sequence 20", "permit ipv6 any any"), "T", P, Q, 22, "tcp") == \
        word("auth", "permit tcp any any auth sequence 20")


def test_icmp_kinds() -> None:  # T37, T38, T59
    for line, kind in (("permit icmp any any 128", "128"), ("permit icmp any any 1 4", "1"),
                       ("permit icmp any any router-solicitation", "router-solicitation")):
        assert said(v6(line, "deny ipv6 any any"), "T", P, Q, protocol="icmp") == \
            ("AclError", f"Line '{line}' of T decides only ICMP of kind '{kind}'. The test cannot say which kind of "
                         "ICMP you mean.")
    assert said(v6("permit icmp any any log"), "T", P, Q, protocol="icmp")[1] == "permitted by line 1: permit icmp any any log"
    assert said(v6("permit icmp any any dscp 46"), "T", P, Q, protocol="icmp") == word("dscp", "permit icmp any any dscp 46")
    assert said(v6("permit icmp any any it's"), "T", P, Q, protocol="icmp") == \
        ("AclError", "Line \"permit icmp any any it's\" of T decides only ICMP of kind 'it's'. The test cannot say "
                     "which kind of ICMP you mean.")


# ---------------------------------------------------------------- addresses (section 8)

def test_addresses_read() -> None:  # T39, T40
    one = "permitted by line 1: "
    c = v6("permit ipv6 2001:db8:1::/48 any")
    assert said(c, "T", "2001:db8:1:ffff::1", Q, 22, "tcp")[1].startswith(one)
    assert said(c, "T", "2001:db8:2::1", Q, 22, "tcp")[1] == "denied: implicit deny"
    assert said(v6("permit ipv6 ::/0 any"), "T", P, Q, 22, "tcp")[1].startswith(one)
    assert said(v6("permit ipv6 host 2001:0DB8:0001:0000:0000:0000:0000:0001 any"), "T", P, Q, 22, "tcp")[1].startswith(one)
    c = v6("permit ipv6 2001:db8:1::1/128 any")
    assert said(c, "T", "2001:db8:1::1", Q, 22, "tcp")[1].startswith(one)
    assert said(c, "T", "2001:db8:1::2", Q, 22, "tcp")[1] == "denied: implicit deny"
    c = v6("permit ipv6 any ::ffff:192.0.2.0/120")
    assert said(c, "T", P, "::ffff:192.0.2.9", 22, "tcp")[1].startswith(one)
    assert said(c, "T", P, "::ffff:198.51.100.9", 22, "tcp")[1] == "denied: implicit deny"
    c = v6("permit ipv6 2001:db8:1::/127 any")
    assert said(c, "T", "2001:db8:1::1", Q, 22, "tcp")[1].startswith(one)
    assert said(c, "T", "2001:db8:1::2", Q, 22, "tcp")[1] == "denied: implicit deny"


@pytest.mark.parametrize("a,w", [
    ("2001:db8::1", "2001:db8::1"), ("host 192.0.2.1", "192.0.2.1"), ("192.0.2.0/24", "192.0.2.0/24"),
    ("2001:db8:: /32", "2001:db8::"), ("2001:db8::1%1/128", "2001:db8::1%1/128"), ("2001:db8::/129", "2001:db8::/129"),
    ("2001:db8::/064", "2001:db8::/064"), ("2001:db8::/+32", "2001:db8::/+32"), ("2001:db8:: 2001:db8::1", "2001:db8::"),
    ("host 2001:db8::1%1", "2001:db8::1%1"), ("2001:db8::/３２", "2001:db8::/３２"), ("host ２001:db8::1", "２001:db8::1"),
])
def test_addresses_not_read(a: str, w: str) -> None:  # T41
    line = f"permit ipv6 {a} any"
    assert said(v6(line, "permit ipv6 any any"), "T", P, Q, 22, "tcp") == \
        ("AclError", f"The access-list test cannot read the address '{w}' in this line: {line}")


def test_host_bits_and_words_in_address() -> None:  # T42, T43, T44
    assert said(v6("permit ipv6 2001:db8::1/32 any", "permit ipv6 any any"), "T", P, Q, 22, "tcp") == \
        ("AclError", "The prefix '2001:db8::1/32' has bits set after its length. The access-list test does not know "
                     "how the device reads it. Line: permit ipv6 2001:db8::1/32 any")
    for w in ("object-group", "auth"):
        assert said(v6(f"permit ipv6 {w} G any", "permit ipv6 any any"), "T", P, Q, 22, "tcp") == \
            word(w, f"permit ipv6 {w} G any")
    c = cfg("object-group v6-service SVC\n tcp eq 22\n!\nipv6 access-list T\n permit object-group SVC any any\n!\n")
    assert said(c, "T", P, Q, 22, "tcp") == \
        ("AclError", "The access-list test does not know the protocol 'object-group' in this line: "
                     "permit object-group SVC any any")


# ---------------------------------------------------------------- ports (V5, V7, V15)

def test_ports() -> None:  # T52, T53, T54
    def got(line: str, port: int, proto: str = "tcp") -> str:
        return said(v6(line), "T", P, Q, port, proto)[1]
    assert [got("permit tcp any any range 20 21", p)[:8] for p in (20, 21, 22)] == ["permitte", "permitte", "denied: "]
    assert [got("permit tcp any any neq 80", p)[:8] for p in (80, 81)] == ["denied: ", "permitte"]
    assert [got("permit tcp any any lt 1024", p)[:8] for p in (1023, 1024)] == ["permitte", "denied: "]
    assert [got("permit udp any any gt 1023", p, "udp")[:8] for p in (1024, 1023)] == ["permitte", "denied: "]
    assert [got("permit tcp any any eq 22 80 www", p)[:8] for p in (22, 80, 81)] == ["permitte", "permitte", "denied: "]
    for p in ("nosuch", "２２", "70000"):
        assert said(v6(f"permit tcp any any eq {p}"), "T", P, Q, 22, "tcp") == \
            ("AclError", f"The access-list test does not know the port '{p}' in this line: permit tcp any any eq {p}")
    assert said(v6("permit tcp host 2001:db8:9::9 any eq nosuch"), "T", P, Q, 22, "tcp")[1] == "denied: implicit deny"
    assert said(v6("permit tcp any any eq 22"), "T", P, Q, protocol="tcp") == \
        ("AclError", "Line 'permit tcp any any eq 22' of T decides by port. Give port=... to the test.")
    assert said(v6("permit tcp any"), "T", P, Q, 22, "tcp") == \
        ("AclError", "The access-list test cannot read this line, it stops too early: permit tcp any")


def test_backwards_range_refused() -> None:  # H34: a range whose first port is above the second is not guessed
    for line in ("deny tcp any any range 23 21", "deny tcp any range 23 21 any", "permit udp any any range 0100 99"):
        r = line[line.index("range"):].split()[:3]
        for port, proto in ((22, line.split()[1]), (0, "ip")):
            assert said(v6(line), "T", P, Q, port, proto, 22 if port else 0) == \
                ("AclError", f"The access-list test does not know the port '{' '.join(r)}' in this line: {line}")
    for line in ("permit tcp any any range 21 21", "permit tcp any any range 0 1"):  # equal or ordered ports stay
        assert said(v6(line), "T", P, Q, 1 if "0 1" in line else 21, "tcp")[0] == "answer"
    assert said(v6("permit tcp any any range nosuch 21"), "T", P, Q, 22, "tcp") == \
        ("AclError", "The access-list test does not know the port 'nosuch' in this line: permit tcp any any range nosuch 21")
    assert said(v6("permit tcp any any range 23 nosuch"), "T", P, Q, 22, "tcp") == \
        ("AclError", "The access-list test does not know the port 'nosuch' in this line: permit tcp any any range 23 nosuch")


@pytest.mark.parametrize("p", ["２３", "²", "٢٣"])
@pytest.mark.parametrize("side", ["any any eq 22 {p}", "any eq 22 {p} any", "any any neq 22 {p}"])
def test_second_port_in_other_digits(p: str, side: str) -> None:  # H32 for a second port after eq or neq
    line = f"permit tcp {side.format(p=p)}"
    assert said(v6(line), "T", P, Q, 22, "tcp", 22) == \
        ("AclError", f"The access-list test does not know the port '{p}' in this line: {line}")


def test_ipv4_reader_takes_full_width_digits() -> None:  # pin of H32: IPv4 lines keep the reader of 0.2.0
    c = cfg("ip access-list extended E\n permit tcp any any eq ２２\n!\nend\n")
    assert said(c, "E", "192.0.2.1", "198.51.100.1", 22, "tcp") == ("answer", "permitted by line 1: permit tcp any any eq ２２")


# ---------------------------------------------------------------- the question (section 10)

def test_question_checks() -> None:  # T18, T19, T47, T48
    c = v6("permit ipv6 any any")
    fam = ("AclError", "'T' is an IPv6 access list. Ask it with IPv6 addresses.")
    assert said(c, "T", "192.0.2.5", "198.51.100.5") == fam
    assert said(c, "T", P, "192.0.2.5") == fam
    assert said(c, "T", "192.0.2.1", P, port=70000) == fam
    assert said(c, "T", P, Q, protocol="ipv6") == ("ValueError", "protocol must be one of ip, tcp, udp, icmp, not 'ipv6'")
    assert said(c, "T", "192.0.2.1", Q, protocol="ipv6")[0] == "ValueError"
    assert said(c, "T", "2001:db8::1%eth0", "2001:db8::2") == \
        ("ValueError", "The access-list test takes addresses without a zone index, not '2001:db8::1%eth0'.")
    assert said(c, "T", P, "2001:db8::2%1") == \
        ("ValueError", "The access-list test takes addresses without a zone index, not '2001:db8::2%1'.")
    assert said(c, "T", P, Q, 70000, "tcp") == ("ValueError", "a port is a whole number from 0 to 65535, not 70000")
    assert said(c, "T", P, Q, 80, "icmp") == ("ValueError", 'A port needs protocol="tcp" or protocol="udp".')
    assert said(S, "V4-IN", "2001:db8::1", "192.0.2.10") == ("ValueError", "The access-list test reads IPv4 lists only.")


# ---------------------------------------------------------------- the object (section 12)

def test_hand_built() -> None:  # T45, T46
    h = Acl("H", "ipv6", ["permit ipv6 any any"])
    assert said(h, "H", "2001:db8::1", "2001:db8::2") == ("answer", "permitted by line 1: permit ipv6 any any")
    assert said(h, "H", "192.0.2.1", "192.0.2.2") == ("AclError", "'H' is an IPv6 access list. Ask it with IPv6 addresses.")
    fam = ("AclError", "'X' is an IPv6 access list. Ask it with IPv6 addresses.")
    assert said(Acl("X", "ipv6", ["permit ip any any"]), "X", "192.0.2.1", "198.51.100.1") == fam
    assert said(Acl("X", "ipv6", ["permit tcp any any eq 22"]), "X", "192.0.2.1", "198.51.100.1", 22, "tcp") == fam
    assert said(Acl("H", "ipv6", ["remark x", "permit ipv6 any any"]), "H", P, Q) == \
        ("AclError", "The access-list test does not understand this line: remark x")
    e = Acl("H", "extended", ["permit ipv6 any any"])
    assert said(e, "H", "192.0.2.1", "192.0.2.2") == \
        ("AclError", "The access-list test does not know the protocol 'ipv6' in this line: permit ipv6 any any")
    assert said(e, "H", P, Q) == ("ValueError", "The access-list test reads IPv4 lists only.")


def test_pickle_and_platforms() -> None:  # T56, T60
    a = acl(S, EDGE)
    b = pickle.loads(pickle.dumps(a))
    assert sorted(b.__dict__) == ["_groups", "kind", "lines", "name"]
    for x in (a, b, acl(cfg(SAMPLE, "ios"), EDGE)):
        assert said(x, EDGE, "2001:db8:a::1", "2001:db8:b::10", 22, "tcp")[1].startswith("permitted by line 1")
    link = pickle.loads(pickle.dumps(acl(S, LINK)))
    assert said(link, LINK, "2001:db8:f::1", "ff02::10", 80, "tcp") == ("answer", "denied: implicit deny")
    old = Acl("T", "ipv6", ["permit ipv6 any any"])
    del old.__dict__["_groups"]  # the shape an older Bogolang pickles
    assert said(old, "T", P, Q) == ("answer", "permitted by line 1: permit ipv6 any any")


def test_very_long_numbers_refused_not_crashed() -> None:  # int() of more than 4300 digits fails
    big = "9" * 5000
    c = v6(f"sequence {big} permit ipv6 any any")
    assert acl(c, "T").lines == [f"sequence {big} permit ipv6 any any"]
    assert said(c, "T", P, Q)[1] == f"The access-list test does not understand this line: sequence {big} permit ipv6 any any"
    assert said(v6(f"permit {big} any any"), "T", P, Q, 22, "tcp")[1].startswith(f"The access-list test does not know the protocol '{big}'")
    assert said(v6(f"permit ipv6 2001:db8::/{big} any"), "T", P, Q, 22, "tcp")[1].startswith(
        f"The access-list test cannot read the address '2001:db8::/{big}'")
    for p in (big, "0" * 5000 + "70000"):
        assert said(v6(f"permit tcp any any eq {p}"), "T", P, Q, 22, "tcp")[1].startswith(
            f"The access-list test does not know the port '{p}'")
    assert said(v6("permit tcp any any eq 000080"), "T", P, Q, 80, "tcp")[1] == \
        "permitted by line 1: permit tcp any any eq 000080"  # today's reader: zeros in front change nothing


def test_long_list_is_quick() -> None:
    import time
    a = Acl("BIG", "ipv6", [f"deny tcp host 2001:db8:9::{i:x} any eq 22" for i in range(1, 5001)])
    t = time.perf_counter()
    for i in range(20):
        assert not ask(a, "BIG", "2001:db8:1::1", Q, 22, "tcp")
    assert time.perf_counter() - t < 5
