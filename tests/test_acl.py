"""Access-list test (DESIGN.md 21.5). Independent tests written from IOS behaviour.

Text only, no device. A wrong "permitted" is the worst fault, so the random
comparison against a small reference evaluator at the end matters most.
"""
from __future__ import annotations

import ipaddress
import random

import pytest

from bogolang.acl import AclError, acl
from bogolang.device import Config, Device
from bogolang.net import IP


def cfg(text: str) -> Config:
    return Config(Device(name="t", ip=IP("0.0.0.0")), text, "")


def named(kind: str, name: str, *entries: str) -> Config:
    body = "".join(f" {e}\n" for e in entries)
    return cfg(f"hostname R1\n!\nip access-list {kind} {name}\n{body}!\nend\n")


def ext(*entries: str) -> Config:
    return named("extended", "T", *entries)


def std(*entries: str) -> Config:
    return named("standard", "S", *entries)


def ask(c: Config, name: str, src: str, dst: str, port: int = 0, protocol: str = "ip", src_port: int = 0):  # type: ignore[no-untyped-def]
    return acl(c, name).permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port)


A = "10.20.1.5"
B = "192.0.2.10"


# ---------------------------------------------------------------- finding a list

def test_named_extended_found() -> None:
    a = acl(ext("permit tcp any any eq 443", "deny ip any any"), "T")
    assert a.name == "T" and a.kind == "extended"
    assert len(a.lines) == 2


def test_named_standard_found() -> None:
    a = acl(std("permit 10.20.1.0 0.0.0.255"), "S")
    assert a.kind == "standard" and len(a.lines) == 1


def test_remarks_are_not_entries() -> None:
    c = ext("remark allow web", "permit tcp any any eq 443", "remark the rest", "deny ip any any")
    a = acl(c, "T")
    assert len(a.lines) == 2
    v = ask(c, "T", A, B, 443, "tcp")
    assert v.number == 1


def test_numbered_lines_standard_and_extended() -> None:
    c = cfg("access-list 10 remark mgmt\n"
            "access-list 10 permit 10.20.1.0 0.0.0.255\n"
            "access-list 101 permit tcp any host 192.0.2.10 eq 22\n"
            "access-list 101 deny ip any any log\n")
    a10, a101 = acl(c, "10"), acl(c, "101")
    assert a10.kind == "standard" and len(a10.lines) == 1
    assert a101.kind == "extended" and len(a101.lines) == 2
    assert ask(c, "10", A, B).permitted
    assert not ask(c, "10", "10.20.2.5", B).permitted
    assert ask(c, "101", A, B, 22, "tcp").permitted
    assert not ask(c, "101", A, B, 23, "tcp").permitted


@pytest.mark.parametrize("number,kind", [(1, "standard"), (99, "standard"), (1300, "standard"), (1999, "standard"),
                                         (100, "extended"), (199, "extended"), (2000, "extended"), (2699, "extended")])
def test_number_ranges(number: int, kind: str) -> None:
    entry = "permit 10.20.1.0 0.0.0.255" if kind == "standard" else "permit ip 10.20.1.0 0.0.0.255 any"
    c = cfg(f"access-list {number} {entry}\n")
    a = acl(c, str(number))
    assert a.kind == kind
    assert ask(c, str(number), A, B).permitted
    assert not ask(c, str(number), "10.20.9.5", B).permitted


def test_numbered_block() -> None:
    c = cfg("ip access-list extended 150\n 10 permit tcp any any eq 22\n 20 deny ip any any\n"
            "ip access-list standard 20\n 10 permit 10.20.1.0 0.0.0.255\n")
    assert acl(c, "150").kind == "extended"
    assert acl(c, "20").kind == "standard"
    assert ask(c, "150", A, B, 22, "tcp").permitted
    assert ask(c, "20", A, B).permitted


def test_sequence_numbers_accepted() -> None:
    c = ext("10 deny tcp any any eq 23", "20 permit tcp any any", "30 deny ip any any")
    v = ask(c, "T", A, B, 23, "tcp")
    assert not v.permitted and v.number == 1
    v = ask(c, "T", A, B, 22, "tcp")
    assert v.permitted and v.number == 2


def test_sequence_numbers_out_of_order_follow_the_device() -> None:
    # IOS keeps entries sorted by sequence number, whatever the order of the text.
    c = ext("20 permit tcp any any", "10 deny tcp any any eq 23")
    assert not ask(c, "T", A, B, 23, "tcp").permitted


def test_list_partly_numbered_lines() -> None:
    # A block and then numbered lines for the same number: the order of the entries is not certain,
    # so the test refuses instead of guessing (decision of the main session, DESIGN.md 23).
    c = cfg("ip access-list extended 120\n 10 deny tcp any any eq 23\n!\n"
            "access-list 120 permit tcp any any\n")
    with pytest.raises(AclError, match="both as a block"):
        acl(c, "120")


def test_same_prefix_names_kept_apart() -> None:
    c = cfg("ip access-list extended WEB\n permit tcp any any eq 80\n"
            "ip access-list extended WEB-IN\n deny tcp any any eq 80\n permit ip any any\n"
            "access-list 10 deny 10.20.1.0 0.0.0.255\n"
            "access-list 101 permit ip any any\n"
            "access-list 1 permit any\n")
    assert len(acl(c, "WEB").lines) == 1
    assert len(acl(c, "WEB-IN").lines) == 2
    assert ask(c, "WEB", A, B, 80, "tcp").permitted
    assert not ask(c, "WEB-IN", A, B, 80, "tcp").permitted
    assert len(acl(c, "10").lines) == 1 and acl(c, "10").kind == "standard"
    assert len(acl(c, "101").lines) == 1 and acl(c, "101").kind == "extended"
    assert len(acl(c, "1").lines) == 1
    assert not ask(c, "10", A, B).permitted
    assert ask(c, "101", A, B).permitted


def test_missing_name_lists_found() -> None:
    c = cfg("ip access-list extended WEB-IN\n permit ip any any\naccess-list 10 permit any\n")
    with pytest.raises(ValueError) as e:
        acl(c, "WEB")
    assert "WEB-IN" in str(e.value) and "10" in str(e.value)


def test_ipv6_list_read() -> None:
    c = cfg("ipv6 access-list V6\n permit ipv6 any any\n")
    a = acl(c, "V6")
    assert (repr(a), a.kind, a.lines) == ("Acl(V6, ipv6, 1 lines)", "ipv6", ["permit ipv6 any any"])


def test_acl_error_is_value_error() -> None:
    assert issubclass(AclError, ValueError)


# ---------------------------------------------------------------- verdict object

def test_verdict_fields_and_text() -> None:
    c = ext("deny tcp any any eq 23", "permit udp any any eq 53", "permit tcp any any eq 443")
    v = ask(c, "T", A, B, 443, "tcp")
    assert v and v.permitted and v.number == 3
    assert v.line == "permit tcp any any eq 443"
    assert str(v) == "permitted by line 3: permit tcp any any eq 443"
    v = ask(c, "T", A, B, 23, "tcp")
    assert not v and str(v) == "denied by line 1: deny tcp any any eq 23"
    v = ask(c, "T", A, B, 80, "tcp")
    assert not v and not v.permitted and v.number == 0 and v.line == "implicit deny"
    assert str(v) == "denied: implicit deny"


def test_empty_list_is_implicit_deny() -> None:
    c = cfg("ip access-list extended E\n remark nothing yet\n")
    v = ask(c, "E", A, B, 80, "tcp")
    assert not v.permitted and v.number == 0


# ---------------------------------------------------------------- first match

def test_first_match_deny_before_permit() -> None:
    c = ext("deny ip host 10.20.1.5 any", "permit ip 10.20.1.0 0.0.0.255 any")
    assert not ask(c, "T", A, B).permitted
    v = ask(c, "T", "10.20.1.6", B)
    assert v.permitted and v.number == 2


def test_first_match_permit_before_deny() -> None:
    c = ext("permit ip 10.20.1.0 0.0.0.255 any", "deny ip host 10.20.1.5 any")
    v = ask(c, "T", A, B)
    assert v.permitted and v.number == 1


def test_overlapping_ports() -> None:
    c = ext("permit tcp any any range 1 1024", "deny tcp any any eq 80", "permit tcp any any")
    assert ask(c, "T", A, B, 80, "tcp").number == 1
    c = ext("deny tcp any any eq 80", "permit tcp any any range 1 1024")
    assert not ask(c, "T", A, B, 80, "tcp").permitted
    assert ask(c, "T", A, B, 81, "tcp").permitted


# ---------------------------------------------------------------- addresses

@pytest.mark.parametrize("spec,yes,no", [
    ("10.20.0.1 0.0.255.0", ["10.20.0.1", "10.20.77.1", "10.20.255.1"], ["10.20.77.2", "10.21.0.1"]),
    ("10.20.1.0 0.0.0.254", ["10.20.1.0", "10.20.1.2", "10.20.1.254"], ["10.20.1.1", "10.20.1.255"]),
    ("10.20.1.1 0.0.0.254", ["10.20.1.1", "10.20.1.255"], ["10.20.1.0", "10.20.1.2"]),
    ("10.20.1.0 255.255.255.255", ["10.20.1.0", "192.0.2.1", "0.0.0.0"], []),
    ("10.20.1.77 0.0.0.255", ["10.20.1.0", "10.20.1.5", "10.20.1.255"], ["10.20.2.77"]),  # host bits under the wildcard
    ("10.20.1.5 0.0.0.0", ["10.20.1.5"], ["10.20.1.4", "10.20.1.6"]),
    ("host 10.20.1.5", ["10.20.1.5"], ["10.20.1.4"]),
    ("any", ["10.20.1.5", "192.0.2.1"], []),
    ("10.20.0.0 0.0.3.255", ["10.20.3.9"], ["10.20.4.0"]),
    ("10.20.1.5 0.255.0.0", ["10.0.1.5", "10.255.1.5"], ["10.20.1.6"]),
])
def test_source_wildcards(spec: str, yes: list[str], no: list[str]) -> None:
    c = ext(f"permit ip {spec} any")
    for s in yes:
        assert ask(c, "T", s, B).permitted, s
    for s in no:
        assert not ask(c, "T", s, B).permitted, s
    c = ext(f"permit ip any {spec}")
    for d in yes:
        assert ask(c, "T", B, d).permitted, d
    for d in no:
        assert not ask(c, "T", B, d).permitted, d


def test_both_addresses_must_match() -> None:
    c = ext("permit ip host 10.20.1.5 host 192.0.2.10")
    assert ask(c, "T", A, B).permitted
    assert not ask(c, "T", A, "192.0.2.11").permitted
    assert not ask(c, "T", "10.20.1.6", B).permitted
    assert not ask(c, "T", B, A).permitted  # direction matters


def test_standard_lists_look_at_source_only() -> None:
    c = std("deny host 10.20.1.6", "permit 10.20.1.0 0.0.0.255")
    assert ask(c, "S", A, B).permitted
    assert ask(c, "S", A, "10.20.99.99", 80, "tcp").permitted
    assert ask(c, "S", A, B, 53, "udp", 5000).permitted
    assert ask(c, "S", A, B, protocol="icmp").permitted
    assert not ask(c, "S", "10.20.1.6", B).permitted
    assert not ask(c, "S", "10.20.2.1", B).permitted


def test_standard_lone_address_is_a_host() -> None:
    c = std("permit 10.20.1.5")
    assert ask(c, "S", A, B).permitted
    assert not ask(c, "S", "10.20.1.6", B).permitted
    c = cfg("access-list 5 permit 10.20.1.5\n")
    assert ask(c, "5", A, B).permitted
    assert not ask(c, "5", "10.20.1.4", B).permitted


def test_standard_any_and_log() -> None:
    c = std("deny 10.20.1.0 0.0.0.255 log", "permit any")
    assert not ask(c, "S", A, B).permitted
    assert ask(c, "S", "10.20.2.1", B).number == 2


# ---------------------------------------------------------------- ports

@pytest.mark.parametrize("test,yes,no", [
    ("eq 80", [80], [79, 81]),
    ("eq 80 443 8080", [80, 443, 8080], [81, 444, 22]),
    ("neq 23", [22, 24, 1, 65535], [23]),
    ("gt 1023", [1024, 65535], [1023, 1, 22]),
    ("lt 1024", [1, 1023], [1024, 2000]),
    ("range 1000 2000", [1000, 1500, 2000], [999, 2001]),
    ("range 22 22", [22], [21, 23]),
    ("eq www", [80], [443]),
    ("eq telnet", [23], [22]),
    ("eq bgp", [179], [178]),
    ("eq smtp", [25], [26]),
    ("eq ftp", [21], [20]),
    ("eq ftp-data", [20], [21]),
    ("eq tacacs", [49], [50]),
    ("eq domain", [53], [54]),
    ("range ftp-data ftp", [20, 21], [19, 22]),
    ("lt www", [79], [80]),
    ("gt www", [81], [80]),
])
def test_tcp_destination_ports(test: str, yes: list[int], no: list[int]) -> None:
    c = ext(f"permit tcp any any {test}")
    for p in yes:
        v = ask(c, "T", A, B, p, "tcp")
        assert v.permitted and v.number == 1, p
    for p in no:
        v = ask(c, "T", A, B, p, "tcp")
        assert not v.permitted and v.number == 0, p


@pytest.mark.parametrize("name,number", [
    ("domain", 53), ("ntp", 123), ("snmp", 161), ("tftp", 69), ("syslog", 514), ("isakmp", 500),
    ("bootps", 67), ("bootpc", 68), ("snmptrap", 162),
])
def test_udp_port_names(name: str, number: int) -> None:
    c = ext(f"permit udp any any eq {name}")
    assert ask(c, "T", A, B, number, "udp").permitted
    assert not ask(c, "T", A, B, number + 1, "udp").permitted


def test_source_port_tests() -> None:
    c = ext("permit udp any eq domain any", "deny ip any any")
    assert ask(c, "T", B, A, 40000, "udp", src_port=53).permitted
    assert not ask(c, "T", B, A, 40000, "udp", src_port=54).permitted
    c = ext("permit tcp any range 1024 65535 host 192.0.2.10 eq 443")
    assert ask(c, "T", A, B, 443, "tcp", 1024).permitted
    assert ask(c, "T", A, B, 443, "tcp", 65535).permitted
    assert not ask(c, "T", A, B, 443, "tcp", 1023).permitted
    assert not ask(c, "T", A, B, 444, "tcp", 5000).permitted
    c = ext("deny tcp any gt 1023 any", "permit tcp any any")
    assert not ask(c, "T", A, B, 22, "tcp", 1024).permitted
    assert ask(c, "T", A, B, 22, "tcp", 1023).number == 2


def test_port_entry_does_not_match_other_protocol() -> None:
    c = ext("permit tcp any any eq 53", "deny udp any any eq 53", "permit ip any any")
    assert ask(c, "T", A, B, 53, "tcp").permitted
    v = ask(c, "T", A, B, 53, "udp")
    assert not v.permitted and v.number == 2


# ---------------------------------------------------------------- protocols

@pytest.mark.parametrize("proto,port", [("ip", 0), ("tcp", 80), ("udp", 53), ("icmp", 0), ("tcp", 0), ("udp", 0)])
def test_ip_entry_decides_for_every_protocol(proto: str, port: int) -> None:
    c = ext("deny ip host 10.20.1.5 any", "permit ip any any")
    v = ask(c, "T", A, B, port, proto)
    assert not v.permitted and v.number == 1
    v = ask(c, "T", "10.20.1.6", B, port, proto)
    assert v.permitted and v.number == 2


def test_icmp_entries() -> None:
    c = ext("deny icmp any host 192.0.2.10", "permit icmp any any", "deny ip any any")
    assert not ask(c, "T", A, B, protocol="icmp").permitted
    assert ask(c, "T", A, "192.0.2.11", protocol="icmp").permitted
    v = ask(c, "T", A, "192.0.2.11", 80, "tcp")
    assert not v.permitted and v.number == 3


def test_other_protocol_entries_skipped() -> None:
    c = ext("deny gre any any", "deny esp any any", "deny ospf any any", "deny udp any any",
            "deny icmp any any echo", "permit tcp any any")
    v = ask(c, "T", A, B, 22, "tcp")
    assert v.permitted and v.number == 6


def test_tcp_entry_without_ports_needs_no_port() -> None:
    c = ext("permit tcp any host 192.0.2.10", "deny ip any any")
    assert ask(c, "T", A, B, protocol="tcp").permitted
    assert not ask(c, "T", A, B, protocol="udp").permitted


def test_log_and_log_input() -> None:
    c = ext("deny tcp any any eq 23 log", "permit tcp any any eq 22 log-input", "permit ip any any log")
    assert not ask(c, "T", A, B, 23, "tcp").permitted
    assert ask(c, "T", A, B, 22, "tcp").number == 2
    assert ask(c, "T", A, B, 99, "udp").number == 3


# ---------------------------------------------------------------- never guess

@pytest.mark.parametrize("entry", [
    "permit tcp any any established",
    "permit tcp any any eq 22 established",
    "permit tcp any object-group SRV eq 22",
    "permit object-group SVC any any",
    "permit tcp any any eq 22 time-range WORK",
    "permit ip any any fragments",
    "permit tcp any any dscp ef",
    "permit tcp any any precedence 5",
    "permit tcp any any ttl eq 1",
    "permit tcp any any reflect MIRROR",
    "evaluate MIRROR",
    "permit tcp any any ack",
    "permit tcp any any syn",
    "permit tcp any any match-any +syn +ack",
    "permit tcp any any eq notaport",
    "permit tcp 10.20.1.999 0.0.0.255 any",
    "permit tcp 10.20.1.0 any",
])
def test_not_understood_entry_reached_raises(entry: str) -> None:
    c = ext(entry, "permit ip any any")
    with pytest.raises(AclError) as e:
        ask(c, "T", A, B, 22, "tcp")
    assert entry.split()[-1] in str(e.value) or entry in str(e.value)


@pytest.mark.parametrize("entry", [
    "permit tcp any any established",
    "permit ip any any fragments",
    "permit tcp any any eq notaport",
    "permit tcp any any eq 22 time-range WORK",
    "permit tcp any object-group SRV eq 22",
])
def test_not_understood_entry_after_decision_is_ignored(entry: str) -> None:
    c = ext("permit tcp any any eq 22", entry)
    assert ask(c, "T", A, B, 22, "tcp").permitted
    c = ext("deny ip host 10.20.1.5 any", entry)
    assert not ask(c, "T", A, B, 22, "tcp").permitted


@pytest.mark.parametrize("entry", [
    "permit udp any any eq notaport",
    "permit udp any any time-range WORK",
    "permit icmp any any echo time-range WORK",
    "permit gre any any dscp ef",
    "permit esp any any fragments",
])
def test_not_understood_other_protocol_entry_skipped(entry: str) -> None:
    c = ext(entry, "permit tcp any any")
    v = ask(c, "T", A, B, 22, "tcp")
    assert v.permitted and v.number == 2


@pytest.mark.parametrize("number,proto,port", [("6", "tcp", 80), ("17", "udp", 53), ("1", "icmp", 0)])
def test_protocol_numbers(number: str, proto: str, port: int) -> None:
    c = ext(f"deny {number} any any", "permit ip any any")
    try:
        v = ask(c, "T", A, B, port, proto)
    except AclError:
        return  # refusing is also acceptable
    assert not v.permitted


def test_dynamic_entry_not_dropped() -> None:
    c = ext("dynamic TEMP timeout 10 permit ip any any")
    with pytest.raises(AclError):
        ask(c, "T", A, B)


def test_log_with_cookie_word() -> None:
    # "log WORD" only tags the log message; the answer is certain. Refusing is allowed (too strict).
    c = ext("permit tcp any any eq 22 log MYTAG")
    try:
        assert ask(c, "T", A, B, 22, "tcp").permitted
    except AclError:
        pass


@pytest.mark.parametrize("entry", ["permit tcp any any", "permit udp any any eq 53", "deny icmp any any",
                                   "permit gre any any", "permit esp any any", "permit ospf any any"])
def test_protocol_not_said_raises(entry: str) -> None:
    c = ext(entry, "permit ip any any")
    with pytest.raises(AclError) as e:
        ask(c, "T", A, B)
    assert entry in str(e.value)


def test_protocol_not_said_but_addresses_do_not_match() -> None:
    c = ext("deny tcp host 10.20.9.9 any", "deny udp any host 192.0.2.99", "permit ip any any")
    v = ask(c, "T", A, B)
    assert v.permitted and v.number == 3


def test_protocol_not_said_after_decision() -> None:
    c = ext("permit ip any any", "deny tcp any any")
    assert ask(c, "T", A, B).permitted


def test_port_not_said_raises() -> None:
    c = ext("deny tcp any any eq 23", "permit ip any any")
    with pytest.raises(AclError):
        ask(c, "T", A, B, protocol="tcp")
    c = ext("deny udp any any range 1 100", "permit ip any any")
    with pytest.raises(AclError):
        ask(c, "T", A, B, protocol="udp")


def test_port_not_said_opposites() -> None:
    c = ext("deny tcp any host 192.0.2.99 eq 23", "deny tcp any any eq 23", "permit ip any any")
    with pytest.raises(AclError):  # second entry matches the addresses
        ask(c, "T", A, B, protocol="tcp")
    c = ext("deny tcp any host 192.0.2.99 eq 23", "permit ip any any")
    assert ask(c, "T", A, B, protocol="tcp").number == 2  # addresses do not match
    c = ext("deny udp any any eq 53", "permit ip any any")
    assert ask(c, "T", A, B, protocol="tcp").number == 2  # other protocol
    c = ext("permit tcp any any", "deny tcp any any eq 23")
    assert ask(c, "T", A, B, protocol="tcp").permitted  # after the decision


def test_source_port_not_said_raises() -> None:
    c = ext("permit udp any eq domain any", "deny ip any any")
    with pytest.raises(AclError):
        ask(c, "T", B, A, 40000, "udp")
    c = ext("permit tcp any gt 1023 any eq 443", "deny ip any any")
    with pytest.raises(AclError):
        ask(c, "T", A, B, 443, "tcp")


def test_source_port_not_said_opposites() -> None:
    c = ext("permit udp host 192.0.2.99 eq domain any", "deny ip any any")
    assert not ask(c, "T", B, A, 40000, "udp").permitted  # addresses do not match
    c = ext("permit tcp any any eq 443", "deny tcp any eq 53 any")
    assert ask(c, "T", A, B, 443, "tcp").permitted  # after the decision


def test_icmp_type_raises() -> None:
    for entry in ["permit icmp any any echo", "deny icmp any any echo-reply log", "permit icmp any any 8",
                  "permit icmp any any 3 4", "permit icmp any any unreachable"]:
        c = ext(entry, "permit ip any any")
        with pytest.raises(AclError):
            ask(c, "T", A, B, protocol="icmp")


def test_icmp_type_opposites() -> None:
    c = ext("deny icmp any host 192.0.2.99 echo", "permit icmp any any")
    assert ask(c, "T", A, B, protocol="icmp").number == 2
    c = ext("deny icmp any any", "permit icmp any any echo")
    assert not ask(c, "T", A, B, protocol="icmp").permitted
    c = ext("permit icmp any any echo", "permit udp any any")
    assert ask(c, "T", A, B, 53, "udp").number == 2


def test_error_names_the_line() -> None:
    c = ext("permit tcp any any eq 80", "permit tcp any any established", "deny ip any any")
    with pytest.raises(AclError) as e:
        ask(c, "T", A, B, 22, "tcp")
    assert "permit tcp any any established" in str(e.value)


# ---------------------------------------------------------------- bad questions

@pytest.mark.parametrize("kw", [
    dict(protocol="gre"), dict(protocol="esp"), dict(protocol="TCPX"),
    dict(protocol="tcp", port=65536), dict(protocol="tcp", port=-1),
    dict(protocol="udp", src_port=70000), dict(protocol="udp", src_port=-5),
    dict(protocol="ip", port=80), dict(protocol="icmp", port=80),
    dict(protocol="ip", src_port=80), dict(protocol="icmp", src_port=80),
])
def test_bad_questions(kw: dict) -> None:  # type: ignore[type-arg]
    c = ext("permit ip any any")
    with pytest.raises(ValueError):
        acl(c, "T").permits(IP(A), IP(B), **kw)


def test_ipv6_question_refused() -> None:
    c = ext("permit ip any any")
    with pytest.raises(ValueError):
        acl(c, "T").permits(IP("2001:db8::1"), IP(B))
    with pytest.raises(ValueError):
        acl(c, "T").permits(IP(A), IP("2001:db8::1"))
    with pytest.raises(ValueError):
        acl(std("permit any"), "S").permits(IP("2001:db8::1"), IP(B))


def test_port_65535_and_zero_wildcards_accepted() -> None:
    c = ext("permit tcp any any eq 65535")
    assert ask(c, "T", A, B, 65535, "tcp").permitted


# ---------------------------------------------------------------- reference comparison

TCP_NAMES = {"www": 80, "telnet": 23, "bgp": 179, "smtp": 25, "ftp": 21, "ftp-data": 20, "domain": 53, "tacacs": 49}
UDP_NAMES = {"domain": 53, "ntp": 123, "snmp": 161, "tftp": 69, "syslog": 514, "isakmp": 500, "bootps": 67, "bootpc": 68}
PORT_POOL = [1, 20, 21, 22, 23, 25, 53, 67, 68, 69, 80, 123, 161, 179, 443, 500, 514, 1023, 1024, 8080, 65534, 65535]
ADDR_POOL = ["10.20.0.0", "10.20.0.1", "10.20.0.5", "10.20.1.0", "10.20.1.5", "10.20.1.255", "10.20.2.1", "192.0.2.1", "192.0.2.10"]
WC_POOL = ["0.0.0.0", "0.0.0.255", "0.0.0.254", "0.0.0.1", "0.0.1.255", "0.0.255.0", "0.0.255.255", "0.0.3.7",
           "255.255.255.255", "0.255.0.0"]


def n(a: str) -> int:
    return int(ipaddress.IPv4Address(a))


class Spec:
    def __init__(self, text: str, base: int, wc: int) -> None:
        self.text, self.base, self.wc = text, base, wc

    def match(self, ip: int) -> bool:
        return (ip & ~self.wc) == (self.base & ~self.wc)


def r_addr(rnd: random.Random, standard: bool) -> Spec:
    k = rnd.random()
    if k < 0.2:
        return Spec("any", 0, 0xFFFFFFFF)
    a = rnd.choice(ADDR_POOL)
    if k < 0.4:
        return Spec(f"host {a}", n(a), 0)
    if standard and k < 0.5:
        return Spec(a, n(a), 0)
    w = rnd.choice(WC_POOL) if rnd.random() < 0.8 else str(ipaddress.IPv4Address(rnd.getrandbits(32) & 0x0003FFFF))
    return Spec(f"{a} {w}", n(a), n(w))


def r_ports(rnd: random.Random, proto: str) -> tuple[str, object] | None:
    if rnd.random() < 0.45:
        return None
    names = TCP_NAMES if proto == "tcp" else UDP_NAMES

    def one() -> tuple[str, int]:
        if rnd.random() < 0.3:
            nm = rnd.choice(sorted(names))
            return nm, names[nm]
        p = rnd.choice(PORT_POOL)
        return str(p), p
    op = rnd.choice(["eq", "eq", "neq", "gt", "lt", "range"])
    if op == "eq":
        ps = [one() for _ in range(rnd.choice([1, 1, 2, 3]))]
        return "eq " + " ".join(t for t, _ in ps), ("eq", [p for _, p in ps])
    if op == "range":
        (t1, p1), (t2, p2) = one(), one()
        if p1 > p2:
            (t1, p1), (t2, p2) = (t2, p2), (t1, p1)
        return f"range {t1} {t2}", ("range", [p1, p2])
    t, p = one()
    if op == "gt" and p == 65535 or op == "lt" and p <= 1:
        t, p = "1024", 1024
    return f"{op} {t}", (op, [p])


def port_ok(p: int, test: object) -> bool:
    op, v = test  # type: ignore[misc]
    if op == "eq":
        return p in v
    if op == "neq":
        return p != v[0]
    if op == "gt":
        return p > v[0]
    if op == "lt":
        return p < v[0]
    return v[0] <= p <= v[1]


class Entry:
    def __init__(self, action: str, proto: str, src: Spec, sp: object, dst: Spec | None, dp: object, text: str) -> None:
        self.action, self.proto, self.src, self.sp, self.dst, self.dp, self.text = action, proto, src, sp, dst, dp, text


def r_list(rnd: random.Random) -> tuple[str, list[Entry]]:
    kind = "standard" if rnd.random() < 0.2 else "extended"
    out = []
    for _ in range(rnd.randint(1, 6)):
        action = rnd.choice(["permit", "deny"])
        if kind == "standard":
            s = r_addr(rnd, True)
            out.append(Entry(action, "ip", s, None, None, None, f"{action} {s.text}" + (" log" if rnd.random() < 0.1 else "")))
            continue
        proto = rnd.choice(["ip", "ip", "tcp", "udp"])
        s, d = r_addr(rnd, False), r_addr(rnd, False)
        sp = r_ports(rnd, proto) if proto != "ip" and rnd.random() < 0.3 else None
        dp = r_ports(rnd, proto) if proto != "ip" else None
        words = [action, proto, s.text] + ([sp[0]] if sp else []) + [d.text] + ([dp[0]] if dp else [])
        if rnd.random() < 0.1:
            words.append(rnd.choice(["log", "log-input"]))
        out.append(Entry(action, proto, s, sp[1] if sp else None, d, dp[1] if dp else None, " ".join(words)))
    return kind, out


def reference(kind: str, entries: list[Entry], src: int, dst: int, port: int, proto: str, sport: int) -> tuple[str, bool, int, bool]:
    """('verdict', permitted, number, lenient) or ('unsure', ...). lenient: the code may refuse
    because an earlier entry tested a port not given, although that entry failed on the other port."""
    lenient = False
    for i, e in enumerate(entries, 1):
        if kind == "standard":
            if e.src.match(src):
                return "verdict", e.action == "permit", i, lenient
            continue
        if e.proto != "ip" and proto != "ip" and e.proto != proto:
            continue
        if not (e.src.match(src) and e.dst is not None and e.dst.match(dst)):
            continue
        if e.proto != "ip" and proto == "ip":
            return "unsure", False, i, lenient
        res = []
        for test, p in ((e.sp, sport), (e.dp, port)):
            if test is not None:
                res.append("?" if p == 0 else port_ok(p, test))
        if False in res:
            if "?" in res:
                lenient = True
            continue
        if "?" in res:
            return "unsure", False, i, lenient
        return "verdict", e.action == "permit", i, lenient
    return "verdict", False, 0, lenient


def render(rnd: random.Random, kind: str, entries: list[Entry]) -> tuple[Config, str]:
    style = rnd.random()
    if style < 0.25:
        number = rnd.choice([10, 55, 1400] if kind == "standard" else [101, 150, 2100])
        text = "".join(f"access-list {number} {e.text}\n" for e in entries)
        other = f"access-list {number}1 permit any\n" if kind == "standard" else f"access-list {number + 1} permit ip any any\n"
        return cfg(other + text), str(number)
    seq = style < 0.6
    body = []
    for i, e in enumerate(entries, 1):
        if rnd.random() < 0.15:
            body.append(" remark some words here")
        body.append(f" {i * 10} {e.text}" if seq else f" {e.text}")
    text = f"ip access-list {kind} L\n" + "\n".join(body) + "\n!\nip access-list extended L-OTHER\n permit ip any any\n"
    return cfg(text), "L"


def test_against_reference_evaluator() -> None:
    rnd = random.Random(20261117)
    failures: list[str] = []
    too_strict = 0
    checked = 0
    for _ in range(1500):
        kind, entries = r_list(rnd)
        c, name = render(rnd, kind, entries)
        a = acl(c, name)
        assert a.kind == kind and len(a.lines) == len(entries), "\n".join(e.text for e in entries)
        for _ in range(4):
            src = n(rnd.choice(ADDR_POOL)) ^ (rnd.getrandbits(32) & rnd.choice([0, 0, 0xFF, 0x3FF, 0xFFFF]))
            dst = n(rnd.choice(ADDR_POOL)) ^ (rnd.getrandbits(32) & rnd.choice([0, 0, 0xFF, 0x3FF]))
            proto = rnd.choice(["ip", "tcp", "tcp", "udp", "udp"])
            port = sport = 0
            if proto != "ip":
                port = rnd.choice(PORT_POOL + [0, 0, 2000, 30000])
                sport = rnd.choice(PORT_POOL + [0, 0, 0, 40000])
            want = reference(kind, entries, src, dst, port, proto, sport)
            q = f"permits({ipaddress.IPv4Address(src)}, {ipaddress.IPv4Address(dst)}, port={port}, protocol={proto!r}, src_port={sport})"
            lst = f"{kind} {name}: " + " | ".join(e.text for e in entries)
            checked += 1
            try:
                got = a.permits(IP(str(ipaddress.IPv4Address(src))), IP(str(ipaddress.IPv4Address(dst))),
                                port=port, protocol=proto, src_port=sport)
            except AclError as err:
                if want[0] == "unsure":
                    continue
                if want[3]:
                    too_strict += 1
                    continue
                failures.append(f"{lst}\n  {q}\n  code refused ({err}); reference {want[1]} line {want[2]}")
                continue
            if want[0] == "unsure":
                failures.append(f"{lst}\n  {q}\n  code said {got.permitted} line {got.number}; should refuse at line {want[2]}")
            elif (got.permitted, got.number) != (want[1], want[2]):
                failures.append(f"{lst}\n  {q}\n  code said {got.permitted} line {got.number}; reference {want[1]} line {want[2]}")
    assert checked >= 5000
    assert not failures, f"{len(failures)} disagreements, first ones:\n" + "\n".join(failures[:8])
