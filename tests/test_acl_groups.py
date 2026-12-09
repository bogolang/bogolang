"""Object groups on IOS and IOS-XE in the access-list test (DESIGN.md 90.50). The builder's own tests:
the main cases of the contract, each message once, and what must stay as 0.2.0. Text only, no device.
The independent tests are in test_acl_groups_independent.py."""
from __future__ import annotations

from pathlib import Path

import pytest

from bogolang.acl import Acl, AclError, acl
from bogolang.device import Config, Device
from bogolang.net import IP

SAMPLE = Path(__file__).parent / "acl_real" / "ios-sample.cfg"


def cfg(text: str) -> Config:
    return Config(Device(name="r1", ip=IP("192.0.2.1"), platform="iosxe"), text, "")


def ask(c: Config, name: str, src: str, dst: str, port: int = 0, protocol: str = "ip", src_port: int = 0) -> str:
    return str(acl(c, name).permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port))


def refusal(c: Config, name: str, src: str, dst: str, port: int = 0, protocol: str = "ip", src_port: int = 0) -> str:
    with pytest.raises(AclError) as e:
        acl(c, name).permits(IP(src), IP(dst), port=port, protocol=protocol, src_port=src_port)
    assert type(e.value) is AclError
    return str(e.value)


def groups(groups_text: str, *lines: str) -> Config:
    return cfg(groups_text + "ip access-list extended T\n" + "".join(f" {x}\n" for x in lines))


def net(*members: str, name: str = "N") -> str:
    return f"object-group network {name}\n" + "".join(f" {m}\n" for m in members)


def svc(*members: str, name: str = "SV") -> str:
    return f"object-group service {name}\n" + "".join(f" {m}\n" for m in members)


S = cfg(SAMPLE.read_text(encoding="utf-8"))
L1 = "permitted by line 1: "
DENY = "denied: implicit deny"


# --- the neutral sample ---------------------------------------------------------------------------

def test_sample_network_groups_net_masks_and_nesting() -> None:
    assert ask(S, "REFUSED-IN", "198.51.100.5", "192.0.2.9") == L1 + "permit ip object-group REFUSED any"
    for src in ("10.200.1.1", "172.31.255.255", "192.168.77.1", "203.0.113.10"):  # a mask, not a wildcard
        assert ask(S, "REFUSED-IN", src, "192.0.2.9").startswith(L1)
    for src in ("192.0.2.9", "203.0.113.11"):
        assert ask(S, "REFUSED-IN", src, "192.0.2.9") == DENY
    c = groups(net("10.16.0.0 255.240.0.0"), "permit ip object-group N any")  # both edges of a /12 mask
    assert ask(c, "T", "10.31.255.255", "192.0.2.9").startswith(L1)
    for src in ("10.32.0.1", "10.15.255.255"):
        assert ask(c, "T", src, "192.0.2.9") == DENY
    assert ask(S, "REFUSED-OUT", "192.0.2.9", "198.51.100.200", 80, "tcp") == L1 + "permit ip any object-group REFUSED"
    assert ask(S, "SERVER-ACCESS", "192.0.2.2", "192.0.2.3") == \
        L1 + "permit ip object-group Server-Group object-group Outer-Group"
    assert ask(S, "SERVER-ACCESS", "192.0.2.70", "198.51.100.9") == DENY


def test_sample_port_test_after_a_host_destination() -> None:
    v1 = "permitted by line 1: permit udp object-group VPN-PEERS host 192.0.2.60 eq isakmp"
    assert ask(S, "VPN-IN", "198.51.100.41", "192.0.2.60", 500, "udp") == v1
    assert ask(S, "VPN-IN", "198.51.100.41", "192.0.2.60", 4500, "udp").startswith("permitted by line 2: ")
    assert ask(S, "VPN-IN", "198.51.100.43", "192.0.2.60", 500, "udp") == DENY
    assert ask(S, "VPN-IN", "198.51.100.41", "192.0.2.60", 80, "tcp") == DENY  # as 0.2.0


def test_sample_service_groups() -> None:
    line1 = "permit object-group SIP object-group SIP-GW host 192.0.2.61"
    for port, proto in ((5060, "udp"), (5060, "tcp"), (5061, "tcp")):
        assert ask(S, "VOICE-IN", "203.0.113.21", "192.0.2.61", port, proto) == L1 + line1
    assert ask(S, "VOICE-IN", "203.0.113.21", "192.0.2.61", 5061, "udp") == DENY
    assert ask(S, "VOICE-IN", "203.0.113.31", "192.0.2.61", 40000, "udp").startswith("permitted by line 2: ")
    assert ask(S, "VOICE-IN", "203.0.113.21", "192.0.2.61", protocol="icmp") == DENY
    assert refusal(S, "VOICE-IN", "203.0.113.21", "192.0.2.61") == (  # U1
        f"Line {line1!r} of VOICE-IN decides by protocol, through the object group 'SIP' (its member "
        "'tcp-udp eq 5060'). Say which protocol you mean, for example protocol=\"tcp\", port=443.")
    assert refusal(S, "VOICE-IN", "203.0.113.21", "192.0.2.61", protocol="udp") == (  # U2
        f"Line {line1!r} of VOICE-IN decides by port, through the object group 'SIP'. Give port=... to the test.")


# --- what stays as 0.2.0 ----------------------------------------------------------------------------

def test_pass_over_comes_before_any_group() -> None:
    c = groups("", "permit udp object-group NOPE any", "permit ip any any")
    assert ask(c, "T", "192.0.2.5", "198.51.100.5", 22, "tcp") == "permitted by line 2: permit ip any any"
    c = groups(svc("udp eq 53"), "permit object-group SV object-group NOPE any", "permit ip any any")
    assert ask(c, "T", "192.0.2.5", "198.51.100.5", 80, "tcp") == "permitted by line 2: permit ip any any"


def test_a_broken_group_that_no_line_reads() -> None:
    bad = net("fqdn x", name="BAD") + net("host 192.0.2.10", name="BAD")
    assert ask(groups(bad, "permit ip any any"), "T", "192.0.2.5", "198.51.100.5") == L1 + "permit ip any any"
    c = cfg(bad + "ip access-list extended T2\n permit ip object-group BAD any\n"
                  "ip access-list extended T\n permit ip any any\n")
    assert ask(c, "T", "192.0.2.5", "198.51.100.5") == L1 + "permit ip any any"


def test_a_broken_group_behind_a_deciding_line() -> None:
    c = groups(net("fqdn x", name="BAD"), "permit ip any any", "permit ip object-group BAD any")
    assert ask(c, "T", "192.0.2.5", "198.51.100.5") == L1 + "permit ip any any"


def test_standard_list_and_other_words_keep_their_sentences() -> None:
    c = cfg(net("host 192.0.2.10", name="G") + "ip access-list standard S\n permit object-group G\n")
    assert refusal(c, "S", "192.0.2.10", "198.51.100.5") == \
        "The access-list test does not understand 'object-group' in this line: permit object-group G"
    c = groups("", "permit ip addrgroup X any")
    assert refusal(c, "T", "192.0.2.10", "198.51.100.5") == \
        "The access-list test does not understand 'addrgroup' in this line: permit ip addrgroup X any"
    c = groups("", "permit ip any any object-group G")
    assert refusal(c, "T", "192.0.2.10", "198.51.100.5") == \
        "The access-list test does not understand 'object-group' in this line: permit ip any any object-group G"


def test_public_constructor_has_no_groups() -> None:
    with pytest.raises(AclError) as e:
        Acl("H", "extended", ["permit ip object-group G any"]).permits(IP("192.0.2.5"), IP("198.51.100.5"))
    assert str(e.value) == ("The access-list test cannot find the object group 'G' named in this line: "
                            "permit ip object-group G any")


# --- the forms -------------------------------------------------------------------------------------

@pytest.mark.parametrize("member, yes, no", [
    ("203.0.113.0 255.255.255.128", "203.0.113.127", "203.0.113.128"),
    ("range 192.0.2.10 192.0.2.20", "192.0.2.20", "192.0.2.21"),
    ("range 192.0.2.10 192.0.2.20", "192.0.2.10", "192.0.2.9"),
    ("192.0.2.0 /25", "192.0.2.127", "192.0.2.128"),
    ("192.0.2.0/25", "192.0.2.0", "192.0.2.128"),
    ("192.0.2.1 255.255.255.255", "192.0.2.1", "192.0.2.2"),
])
def test_network_forms(member: str, yes: str, no: str) -> None:
    c = groups(net(member), "permit ip object-group N any")
    assert ask(c, "T", yes, "198.51.100.5").startswith(L1)
    assert ask(c, "T", no, "198.51.100.5") == DENY


def test_any_member_and_port_test_after_a_group() -> None:
    assert ask(groups(net("any"), "permit ip object-group N any"), "T", "198.51.100.7", "192.0.2.1").startswith(L1)
    c = groups(net("host 192.0.2.10", name="G"), "permit tcp object-group G eq 1024 any")
    assert ask(c, "T", "192.0.2.10", "198.51.100.1", 80, "tcp", 1024).startswith(L1)
    assert ask(c, "T", "192.0.2.10", "198.51.100.1", 80, "tcp", 1025) == DENY
    assert refusal(c, "T", "192.0.2.10", "198.51.100.1", 80, "tcp") == \
        "Line 'permit tcp object-group G eq 1024 any' of T decides by port. Give src_port=... to the test."


@pytest.mark.parametrize("members, question, expected", [
    (("tcp source eq 1024 eq 80",), (80, "tcp", 1024), "line 1"),
    (("tcp source eq 1024 eq 80",), (81, "tcp", 0), "deny"),          # a given port fails: no
    (("tcp source eq 1024 eq 80",), (80, "tcp", 0), "src_port"),
    (("tcp lt 1024",), (1023, "tcp", 0), "line 1"),
    (("tcp lt 1024",), (1024, "tcp", 0), "deny"),
    (("tcp gt 1024",), (1024, "tcp", 0), "deny"),
    (("tcp neq 80",), (80, "tcp", 0), "deny"),
    (("udp range 32768 65535",), (65535, "udp", 0), "line 1"),
    (("udp range 32768 65535",), (32768, "udp", 0), "line 1"),    # both ends of a range
    (("udp range 32768 65535",), (32767, "udp", 0), "deny"),
    (("tcp eq 80", "udp eq 53"), (0, "tcp", 0), "port"),
    (("tcp eq 80", "udp eq 53"), (53, "udp", 0), "line 1"),
    (("tcp eq 80", "ip"), (0, "ip", 0), "line 1"),               # one certain yes decides
    (("gre",), (80, "tcp", 0), "deny"),
    (("6",), (80, "tcp", 0), "line 1"),
    (("tcp-udp",), (1, "udp", 0), "line 1"),
    (("icmp",), (0, "icmp", 0), "line 1"),
])
def test_service_members(members: tuple[str, ...], question: tuple[int, str, int], expected: str) -> None:
    c = groups(svc(*members), "permit object-group SV any any")
    port, proto, sport = question
    if expected in ("port", "src_port"):
        assert refusal(c, "T", "192.0.2.5", "198.51.100.5", port, proto, sport).endswith(f"Give {expected}=... to the test.")
    else:
        assert ask(c, "T", "192.0.2.5", "198.51.100.5", port, proto, sport) == \
            (L1 + "permit object-group SV any any" if expected == "line 1" else DENY)


# --- each message once -------------------------------------------------------------------------------

NL = "permit ip object-group N any"
SL = "permit object-group SV any any"


@pytest.mark.parametrize("text, lines, question, message", [
    ("", (NL,), (), f"The access-list test cannot find the object group 'N' named in this line: {NL}"),
    (net("group-object NOPE"), (NL,), (),
     f"The access-list test cannot find the object group 'NOPE', named in the group 'N', in this line: {NL}"),
    (net("host 192.0.2.10", name="Web") + net("host 192.0.2.10", name="WEB"), ("permit ip object-group web any",), (),
     "The access-list test cannot find the object group 'web' named in this line: permit ip object-group web any "
     "A group 'Web' exists: names are compared letter for letter."),
    (net("description only"), (NL,), (),
     f"The object group 'N' holds no member, so the access-list test cannot say what this line matches: {NL}"),
    (net("host 192.0.2.5", "192.0.2.0 0.0.0.255"), (NL,), (),
     f"The access-list test does not understand '192.0.2.0 0.0.0.255' in the object group 'N' of this line: {NL}"),
    ("object-group network N extra\n", (NL,), (),
     f"The access-list test does not understand 'object-group network N extra' in the object group 'N' of this "
     f"line: {NL}"),
    (net("group-object A") + net("group-object B", name="A") + net("group-object A", name="B"), (NL,), (),
     f"The object group 'A' holds itself (A > B > A), so the access-list test cannot read this line: {NL}"),
    (svc("tcp eq 80", name="N"), (NL,), (),
     f"The object group 'N' is a service group, where this line needs a network group: {NL}"),
    (net("group-object SV") + svc("tcp eq 80"), (NL,), (),
     f"The object group 'N' holds the service group 'SV': a group holds only groups of its own kind. Line: {NL}"),
    ("object-group v6-network N\n host 2001:db8::1\n", (NL,), (),
     f"The access-list test does not know object groups of kind 'v6-network' ('N') in this line: {NL}"),
    (net("host 192.0.2.10") + svc("ip", name="N"), (NL,), (),
     f"The object group 'N' is written 2 times in the configuration, so the access-list test cannot be sure what "
     f"it holds. Line: {NL}"),
    (net("host 2001:db8::1"), (NL,), (),
     f"The object group 'N' holds the IPv6 member 'host 2001:db8::1'. The access-list test reads IPv4 lists only. "
     f"Line: {NL}"),
    (svc("tcp eq 80"), ("permit object-group SV any any eq 80",), (80, "tcp"),
     "The access-list test does not understand 'eq' in this line: permit object-group SV any any eq 80"),
    (svc("tcp eq 80") + net("host 192.0.2.10", name="G"), ("permit object-group SV object-group G eq 80 any",),
     (80, "tcp"),
     "The access-list test does not understand 'eq' in this line: permit object-group SV object-group G eq 80 any"),
    (net("host 192.0.2.5", "192.0.2.1"), (NL,), (),
     f"The object group 'N' holds the address '192.0.2.1' with no mask and no word host. The access-list test does "
     f"not know how the device reads it. Line: {NL}"),
    (svc("ip", "0"), (SL,), (),
     f"The object group 'SV' holds the protocol number 0. The access-list test does not know what the device makes "
     f"of it. Line: {SL}"),
    (net("host 192.0.2.5", "192.0.2.5 255.255.255.0"), (NL,), (),  # host bits are refused, never cleared
     f"The access-list test does not understand '192.0.2.5 255.255.255.0' in the object group 'N' of this line: {NL}"),
    (svc("group-object IN") + svc("icmp echo", name="IN"), (SL,), (0, "icmp"),
     f"Line {SL!r} of T decides only ICMP of kind 'echo', through the object group 'IN'. The test cannot say which "
     "kind of ICMP you mean."),
])
def test_messages(text: str, lines: tuple[str, ...], question: tuple[int, str], message: str) -> None:
    assert refusal(groups(text, *lines), "T", "192.0.2.5", "198.51.100.5", *question) == message


def test_order_inside_a_line_and_a_group() -> None:
    # a destination group is read before the addresses are judged (G12)
    c = groups("", "permit ip host 192.0.2.99 object-group NOPE")
    assert "'NOPE'" in refusal(c, "T", "192.0.2.1", "198.51.100.5")
    # the service group first, then the source group
    c = groups("", "permit object-group NOSVC object-group NOPE any")
    assert "'NOSVC'" in refusal(c, "T", "192.0.2.1", "198.51.100.5", 53, "udp")
    # the first member at fault, depth first
    assert "'NOPE'" in refusal(groups(net("group-object NOPE", "fqdn x"), NL), "T", "192.0.2.5", "198.51.100.5")
    assert "'fqdn x'" in refusal(groups(net("fqdn x", "group-object NOPE"), NL), "T", "192.0.2.5", "198.51.100.5")
    # a group written after the list is the same group
    c = cfg("ip access-list extended T\n permit ip object-group N any\n" + net("host 192.0.2.5"))
    assert ask(c, "T", "192.0.2.5", "198.51.100.5").startswith(L1)


def test_repr_of_a_line_with_a_quote() -> None:
    c = groups(svc("tcp", name="it's"), "permit object-group it's any any")
    assert refusal(c, "T", "192.0.2.5", "198.51.100.5").startswith(
        "Line \"permit object-group it's any any\" of T decides by protocol, through the object group 'it's' ")


# --- corrections after the review of the code (2026-12-05) -------------------------------------------

@pytest.mark.parametrize("member, proto, port", [("06", "tcp", 80), ("017", "udp", 53), ("001", "icmp", 0)])
def test_a_protocol_number_with_a_leading_zero_is_refused(member: str, proto: str, port: int) -> None:
    c = groups(svc(member), "deny object-group SV any any", "permit ip any any")
    assert refusal(c, "T", "192.0.2.5", "198.51.100.5", port, proto) == (
        f"The access-list test does not understand '{member}' in the object group 'SV' of this line: "
        "deny object-group SV any any")


def test_service_line_end_words_after_the_addresses() -> None:
    c = groups(svc("tcp eq 80"), "permit object-group SV host 192.0.2.99 any established", "permit ip any any")
    assert ask(c, "T", "192.0.2.5", "198.51.100.5", 80, "tcp") == "permitted by line 2: permit ip any any"
    for end in ("log", "log MYTAG", "log-input"):
        c = groups(svc("tcp eq 80"), f"permit object-group SV any any {end}")
        assert ask(c, "T", "192.0.2.5", "198.51.100.5", 80, "tcp") == L1 + f"permit object-group SV any any {end}"


def _diamond(depth: int, kind: str, bottom: str) -> str:
    text = ""
    for i in range(depth):
        text += f"object-group {kind} D{i}\n group-object D{i}a\n group-object D{i}b\n"
        text += f"object-group {kind} D{i}a\n group-object D{i + 1}\n"
        text += f"object-group {kind} D{i}b\n group-object D{i + 1}\n"
    return text + f"object-group {kind} D{depth}\n {bottom}\n"


def test_a_shared_group_is_read_once() -> None:
    import time
    start = time.perf_counter()
    c = groups(_diamond(20, "network", "host 192.0.2.5"), "permit ip object-group D0 any")
    assert ask(c, "T", "192.0.2.5", "198.51.100.5") == L1 + "permit ip object-group D0 any"
    assert ask(c, "T", "192.0.2.6", "198.51.100.5") == DENY
    c = groups(_diamond(20, "service", "tcp eq 80"), "permit object-group D0 any any")
    assert ask(c, "T", "192.0.2.5", "198.51.100.5", 80, "tcp") == L1 + "permit object-group D0 any any"
    assert ask(c, "T", "192.0.2.5", "198.51.100.5", 81, "tcp") == DENY
    assert refusal(c, "T", "192.0.2.5", "198.51.100.5", 0, "tcp").endswith("Give port=... to the test.")
    assert time.perf_counter() - start < 1.0


def test_a_chain_too_deep_is_an_acl_error() -> None:
    text = "".join(f"object-group network C{i}\n group-object C{i + 1}\n" for i in range(1000))
    line = "permit ip object-group C0 any"
    c = groups(text + "object-group network C1000\n host 192.0.2.5\n", line)
    assert refusal(c, "T", "192.0.2.5", "198.51.100.5") == (
        f"The object group 'C0' holds groups nested too deep for the access-list test to follow, so it cannot "
        f"read this line: {line}")


def test_an_acl_pickled_without_groups() -> None:  # an Acl pickled by 0.2.0 has no _groups
    import pickle
    a = acl(groups(net("host 192.0.2.5"), NL), "T")
    del a._groups
    b = pickle.loads(pickle.dumps(a))
    assert "_groups" not in vars(b)
    with pytest.raises(AclError) as e:
        b.permits(IP("192.0.2.5"), IP("198.51.100.5"))
    assert str(e.value) == f"The access-list test cannot find the object group 'N' named in this line: {NL}"
