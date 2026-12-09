"""ASA access lists in the access-list test (DESIGN.md 90.53).

The builder's own tests: the hand configuration F-A3 of 14.3, written here word for word, with
the cases T35 to T126; the cases of `acl()` and the platform of 14.4; and a small sample in the
shape of F-A1 (not F-A1 itself, which the independent tests hold), for the cases of 14.2 whose
lines the contract writes out. The independent evaluator is tests/test_acl_asa_independent.py.
"""
from __future__ import annotations

import pickle
from pathlib import Path

import pytest

from bogolang import platforms
from bogolang.acl import Acl, AclError, acl
from bogolang.confobj import load_config
from bogolang.device import Config, Device
from bogolang.net import IP

F_A3 = """\
ASA Version 9.12(4)30
hostname cases-fw1
object network H10
 host 192.0.2.10
object network NET24
 subnet 198.51.100.0 255.255.255.0
object network RNG
 range 192.0.2.20 192.0.2.29
object network 192.0.2.50
 host 192.0.2.51
object network V6HOST
 host 2001:db8::10
object network NAMED
 fqdn v4 www.example.net
object network NAMED6
 fqdn v6 www.example.net
object network FQ2
 fqdn www2.example.net
object network EMPTY
object network srv:a*<b>
 host 192.0.2.70
object network DUP
 host 192.0.2.90
object service WEB
 service tcp destination eq www
object service SRCPORT
 service udp source eq 123 destination eq ntp
object service PING
 service icmp echo
object service TCP
 service udp destination eq domain
object service Web-Svc
 service tcp destination eq www
object service Web-SVC
 service tcp destination eq https
object-group network inactive
 network-object host 192.0.2.30
object-group network MIXED
 network-object host 192.0.2.40
 network-object host 2001:db8::40
object-group network FQ-ONLY
 network-object object NAMED
 network-object object FQ2
object-group network FQ-MIX
 network-object object NAMED
 network-object host 192.0.2.40
object-group network FQ-V6
 network-object object NAMED6
 network-object host 192.0.2.42
object-group network GRP-ODD
 network-object 192.0.2.0 255.254.255.255
 network-object 198.51.100.0 255.254.255.255
 network-object 203.0.113.0 255.254.255.255
object-group network GRP-TOP
 group-object GRP-ODD
object-group network DUP
 network-object host 192.0.2.91
object network DUP
 host 192.0.2.93
object-group network DUP
 network-object host 192.0.2.92
object-group network FQ-V6FIRST
 network-object object NAMED6
 network-object object FQ2
object network TRIPLE
 host 192.0.2.94
object network TRIPLE
 nat (inside,outside) static 203.0.113.9
object network TRIPLE
 host 192.0.2.95
object network MIXK
 host 192.0.2.96
object service MIXK
object-group network PORTY
 port-object eq 80
object-group protocol P6
 protocol-object icmp6
 protocol-object udp
object-group service PT tcp
 group-object QU
object-group service QU udp
 port-object eq ntp
object-group service PT2 tcp
 group-object WEBPORTS
object service NTPT
 service tcp destination eq ntp
object-group protocol TU
 protocol-object tcp
 protocol-object udp
object-group service WEBPORTS tcp
 port-object eq www
 port-object range 8000 8080
object-group icmp-type ECHOES
 icmp-object echo
 icmp-object echo-reply
access-list C1 extended permit tcp object H10 object NET24 eq www
access-list C2 extended permit ip object RNG any4
access-list C3 extended permit ip object 192.0.2.50 any
access-list C4 extended permit ip any6 any
access-list C4 extended permit ip object V6HOST any
access-list C4 extended permit ip object-group MIXED any
access-list C4 extended deny ip any any
access-list C5 extended permit ip object NAMED any
access-list C6 extended permit ip object NAMED6 any
access-list C6 extended deny ip any any
access-list C7 extended permit ip object EMPTY any
access-list C8 extended permit object WEB any any
access-list C9 extended permit object SRCPORT any any
access-list C10 extended permit object PING any any
access-list C11 extended permit ip any object-group inactive
access-list C11 extended permit ip any any inactive
access-list C11 extended deny ip any any
access-list C12 extended permit ip any any log inactive
access-list C12 extended deny ip any any
access-list C13 extended permit object-group TU any any
access-list C14 extended permit tcp any any object-group WEBPORTS
access-list C15 extended permit icmp any any object-group ECHOES
access-list C16 extended permit tcp any any eq ssh log 5 interval 300
access-list C16 extended permit udp any any eq syslog log disable
access-list C17 extended permit ip any any time-range WORKHOURS
access-list C18 extended permit icmp6 any any
access-list C18 extended deny ip any any
access-list C19 extended permit tcp interface inside any
access-list C20 extended permit 0 any any
access-list C21 extended permit ip 192.0.2.0 255.255.255.0 any
access-list C21 extended permit ip 198.51.100.0 0.0.0.255 any
access-list C22 extended permit ip 192.0.2.1 255.255.255.0 any
access-list C23 standard permit host 192.0.2.10
access-list C24 extended permit udp any4 host 192.0.2.65 eq ntp log notifications
access-list C25 extended permit ip object-group GRP-TOP any4
access-list C25 extended deny ip any any
access-list C26 extended permit ip object srv:a*<b> any4
access-list C27 extended permit object Web-Svc any4 any4
access-list C27 extended permit object Web-SVC any4 host 192.0.2.80
access-list C28 extended permit object TCP any4 any4
access-list C29 extended permit ip object DUP any4
access-list C29 extended deny ip any any
access-list C30 extended permit ip object-group DUP any4
access-list C31 extended permit ip object-group FQ-ONLY any4
access-list C31 extended deny ip any any
access-list C32 extended permit ip object-group FQ-MIX any4
access-list C32 extended permit ip any any
access-list C33 extended permit ip object-group FQ-V6 any4
access-list C33 extended deny ip any any
access-list C34 extended permit ip object-group FQ-MIX object-group FQ-MIX
access-list C35 extended permit tcp object-group FQ-MIX any4 eq www
access-list C35 extended deny ip any any
access-list C36 extended permit ip object-group FQ-MIX host 192.0.2.99
access-list C36 extended deny ip any any
access-list C37 extended permit tcp any any eq www time-range WORKHOURS
access-list C37 extended deny ip any any
access-list C38 extended permit tcp any any eq syslog
access-list C39 extended permit tcp any eq 1000 any eq www
access-list C39 extended deny ip any any
access-list C40 extended permit ip object-group FQ-V6FIRST any4
access-list C41 extended permit ip object TRIPLE any4
access-list C42 extended permit ip object MIXK any4
access-list C43 extended permit object WEB any any object-group WEBPORTS
access-list C44 extended permit ip object-group WEBPORTS any
access-list C45 extended permit ip object-group PORTY any4
access-list C46 extended permit object-group P6 any any
access-list C47 extended permit tcp any any object-group PT
access-list C48 extended permit tcp any any object-group PT2
access-list C49 extended permit 6 any any eq www
access-list C50 extended permit object NTPT any any
access-list C51 extended permit icmp any security-group tag 5 any
access-list C52 extended permit tcp host 192.0.2.1 any range 90 80
access-list C53 extended permit tcp any any range 0 65535
access-list C53 extended deny ip any any
access-list C54 extended permit tcp any any gt 65535
access-list C54 extended deny ip any any
"""

# A small sample in the shape of F-A1 (14.2): the groups, objects and lines the contract writes out.
SAMPLE = """\
ASA Version 9.12(4)30
hostname sample-fw1
object network api.example.net
 fqdn api.example.net
object network 192.0.2.50
 host 192.0.2.50
object network SRV01
 host 192.0.2.48
object network host-192.0.2.3
 host 192.0.2.3
object service UDP-3478
 service udp destination eq 3478
object-group network INSIDE_NETWORK_1
 network-object 192.168.8.0 255.255.255.0
 network-object host 192.0.2.11
 network-object object api.example.net
 network-object object 192.0.2.50
 network-object 192.0.2.52 255.255.255.255
 network-object 192.0.2.54 255.254.255.255
object-group network Outer-Group
 group-object INSIDE_NETWORK_1
object-group network SIP-GW
 network-object host 203.0.113.21
 network-object host 203.0.113.22
object-group network DMZ-SERVERS
 network-object 198.51.100.0 255.255.255.0
object-group network external-ntp
 network-object host 203.0.113.30
object-group service SERVICE_1
 service-object object UDP-3478
 service-object tcp-udp destination eq 8037
 service-object tcp-udp destination eq domain
 service-object tcp-udp destination eq www
 service-object tcp destination eq www
 service-object tcp destination eq https
object-group service SIP
 service-object tcp destination eq sip
 service-object udp destination eq sip
 service-object tcp destination eq 5061
object-group service RTP
 service-object udp destination range 16384 32767
 service-object icmp
object-group service NTP_UDP_1 udp
 port-object eq domain
 port-object eq ntp
access-list in-list remark first
access-list in-list extended permit object-group SERVICE_1 object-group INSIDE_NETWORK_1 object-group Outer-Group
access-list in-list extended permit tcp object SRV01 any eq smtp
access-list in-list extended permit ip object-group INSIDE_NETWORK_1 any
access-list in-list extended deny ip any any
access-list dmz-list extended permit object-group SIP object host-192.0.2.3 object-group SIP-GW log
access-list dmz-list extended permit object-group RTP object host-192.0.2.3 object-group SIP-GW
access-list dmz-list extended permit ip object-group SIP-GW object host-192.0.2.3 log
access-list dmz-list extended permit tcp object-group DMZ-SERVERS object host-192.0.2.3 eq www
access-list dmz-list extended permit udp object-group DMZ-SERVERS object-group external-ntp object-group NTP_UDP_1
access-list dmz-list extended permit icmp 192.168.10.8 255.255.255.248 any echo-reply
access-list dmz-list extended permit ip any4 host 192.0.2.4
access-list dmz-list extended deny ip any any
access-list Split-Tunnel-List standard permit 192.168.0.0 255.255.0.0
access-list Split-Tunnel-List standard permit 10.0.0.0 255.0.0.0
access-list out-list extended permit ip any any inactive
access-list redirect-list extended permit ip any any
"""
SAMPLE2 = SAMPLE.replace(" network-object 192.0.2.54 255.254.255.255\n", "")


def cfg(text: str, platform: str = "asa", name: str = "cases-fw1") -> Config:
    return Config(Device(name=name, ip=IP("192.0.2.1"), platform=platform), text, "")


A3 = cfg(F_A3)
S1 = cfg(SAMPLE, name="sample-fw1")
S2 = cfg(SAMPLE2, name="sample-fw1")


def ask(c: Config | Acl, name: str, src: str = "192.0.2.5", dst: str = "203.0.113.1", proto: str = "ip",
        port: int = 0, sport: int = 0) -> str:
    """The answer as text, or the exception type and its words."""
    try:
        a = c if isinstance(c, Acl) else acl(c, name)
        return str(a.permits(IP(src), IP(dst), port=port, protocol=proto, src_port=sport))
    except ValueError as e:
        return f"{type(e).__name__}: {e}"


def made(c: Config, name: str) -> str:
    try:
        a = acl(c, name)
        return f"{a!r} {a.lines}"
    except ValueError as e:
        return f"{type(e).__name__}: {e}"


def line_of(c: Config, name: str, n: int) -> str:
    return acl(c, name).lines[n - 1]


def P(n: int, line: str) -> str:
    return f"permitted by line {n}: {line}"


def D(n: int, line: str) -> str:
    return f"denied by line {n}: {line}"


IMPLICIT = "denied: implicit deny"


def WORD(w: str, line: str) -> str:
    return f"AclError: The access-list test does not understand '{w}' in this line: {line}"


def ONLY(line: str, lst: str, proto: str) -> str:
    return (f"AclError: Line {line!r} of {lst} decides only {proto} traffic between these addresses. "
            'Say which protocol you mean, for example protocol="tcp", port=443.')


def GIVE(line: str, lst: str, which: str = "port") -> str:
    return f"AclError: Line {line!r} of {lst} decides by port. Give {which}=... to the test."


def FQDN(line: str, lst: str, ip: str, o: str, body: str) -> str:
    return (f"AclError: Line {line!r} of {lst} may match {ip} through the object '{o}' ('{body}'): the device "
            f"learns the addresses of that name from a name server while it runs, so the test cannot say whether "
            f"{ip} is one of them.")


def STANDARD(lst: str) -> str:
    return (f"AclError: '{lst}' is a standard access list of an ASA. On an ASA a standard list names destination "
            "networks for features such as route maps and VPN, and is not applied to traffic through an interface, "
            "so the access-list test does not judge it.")


def E3(member: str, group: str, line: str) -> str:
    return f"AclError: The access-list test does not understand '{member}' in the object group '{group}' of this line: {line}"


# --- 14.3: the hand configuration F-A3 -------------------------------------------------------------

def test_t35_t36_objects_in_a_tcp_line() -> None:
    l1 = "permit tcp object H10 object NET24 eq www"
    assert ask(A3, "C1", "192.0.2.10", "198.51.100.7", "tcp", 80) == P(1, l1)
    assert ask(A3, "C1", "192.0.2.10", "198.51.100.7", "tcp", 81) == IMPLICIT
    assert ask(A3, "C1", "192.0.2.11", "198.51.100.7", "tcp", 80) == IMPLICIT
    assert ask(A3, "C1", "192.0.2.10", "198.51.100.7") == ONLY(l1, "C1", "tcp")


def test_t37_range_ends_included() -> None:
    got = [ask(A3, "C2", s) for s in ("192.0.2.20", "192.0.2.29", "192.0.2.19", "192.0.2.30")]
    assert got == [P(1, "permit ip object RNG any4")] * 2 + [IMPLICIT] * 2


def test_t38_a_name_is_not_an_address() -> None:
    assert ask(A3, "C3", "192.0.2.51") == P(1, "permit ip object 192.0.2.50 any")
    assert ask(A3, "C3", "192.0.2.50") == IMPLICIT


def test_t39_ipv6_forms_are_out() -> None:
    assert ask(A3, "C4", "192.0.2.40") == P(3, "permit ip object-group MIXED any")
    assert ask(A3, "C4", "192.0.2.41") == D(4, "deny ip any any")


def test_t40_t41_fqdn_objects() -> None:
    assert ask(A3, "C5") == FQDN("permit ip object NAMED any", "C5", "192.0.2.5", "NAMED", "fqdn v4 www.example.net")
    assert ask(A3, "C6") == D(2, "deny ip any any")


def test_t42_object_with_no_body() -> None:
    assert ask(A3, "C7") == ("AclError: The object 'EMPTY' holds no address, so the access-list test cannot say what "
                             "this line matches: permit ip object EMPTY any")


def test_t43_service_object() -> None:
    l1 = "permit object WEB any any"
    assert ask(A3, "C8", proto="tcp", port=80) == P(1, l1)
    assert ask(A3, "C8", proto="tcp", port=81) == IMPLICIT
    assert ask(A3, "C8", proto="udp", port=80) == IMPLICIT
    assert ask(A3, "C8") == (f"AclError: Line {l1!r} of C8 decides by protocol, through the object 'WEB' ('service tcp "
                             "destination eq www'). Say which protocol you mean, for example protocol=\"tcp\", port=443.")
    assert ask(A3, "C8", proto="tcp") == f"AclError: Line {l1!r} of C8 decides by port, through the object 'WEB'. Give port=... to the test."


def test_t44_source_port_in_a_service_object() -> None:
    l1 = "permit object SRCPORT any any"
    assert ask(A3, "C9", proto="udp", port=123, sport=123) == P(1, l1)
    assert ask(A3, "C9", proto="udp", port=123) == (f"AclError: Line {l1!r} of C9 decides by port, through the object "
                                                    "'SRCPORT'. Give src_port=... to the test.")
    assert ask(A3, "C9", proto="udp", port=123, sport=124) == IMPLICIT


def test_t45_icmp_service_object() -> None:
    assert ask(A3, "C10", proto="icmp") == ("AclError: Line 'permit object PING any any' of C10 decides only ICMP of kind "
                                            "'echo', through the object 'PING'. The test cannot say which kind of ICMP you mean.")
    assert ask(A3, "C10", proto="tcp", port=80) == IMPLICIT


def test_t46_t47_inactive() -> None:
    assert ask(A3, "C11", dst="192.0.2.30") == P(1, "permit ip any object-group inactive")
    assert ask(A3, "C11", "198.51.100.1", "192.0.2.31") == D(3, "deny ip any any")
    assert ask(A3, "C12") == D(2, "deny ip any any")


def test_t48_protocol_group() -> None:
    l1 = "permit object-group TU any any"
    assert ask(A3, "C13", proto="tcp", port=80) == P(1, l1)
    assert ask(A3, "C13", proto="udp", port=53) == P(1, l1)
    assert ask(A3, "C13", proto="icmp") == IMPLICIT
    assert ask(A3, "C13") == (f"AclError: Line {l1!r} of C13 decides by protocol, through the object group 'TU' (its "
                              "member 'protocol-object tcp'). Say which protocol you mean, for example protocol=\"tcp\", port=443.")


def test_t49_typed_group_after_the_destination() -> None:
    l1 = "permit tcp any any object-group WEBPORTS"
    assert [ask(A3, "C14", proto="tcp", port=p) for p in (80, 8000, 8080, 8081, 443)] == [P(1, l1)] * 3 + [IMPLICIT] * 2
    assert ask(A3, "C14", proto="tcp") == GIVE(l1, "C14")
    assert ask(A3, "C14", proto="udp", port=80) == IMPLICIT


def test_t50_icmp_group_not_looked_up() -> None:
    l1 = "permit icmp any any object-group ECHOES"
    assert ask(A3, "C15", proto="icmp") == (f"AclError: Line {l1!r} of C15 decides only ICMP of kind 'object-group "
                                            "ECHOES'. The test cannot say which kind of ICMP you mean.")
    assert ask(A3, "C15", proto="tcp", port=80) == IMPLICIT
    assert ask(A3, "C15") == ONLY(l1, "C15", "icmp")


def test_t51_log_options_and_table_7() -> None:
    assert ask(A3, "C16", proto="tcp", port=22) == P(1, "permit tcp any any eq ssh log 5 interval 300")
    assert ask(A3, "C16", proto="udp", port=514) == P(2, "permit udp any any eq syslog log disable")


def test_t52_t53_t54_t55() -> None:
    l17 = "permit ip any any time-range WORKHOURS"
    assert ask(A3, "C17") == WORD("time-range", l17)
    assert ask(A3, "C17", proto="tcp", port=80) == WORD("time-range", l17)
    for kw in ({}, {"proto": "tcp", "port": 80}, {"proto": "icmp"}):
        assert ask(A3, "C18", **kw) == D(2, "deny ip any any")  # type: ignore[arg-type]
    assert ask(A3, "C19", proto="tcp", port=22) == WORD("interface", "permit tcp interface inside any")
    zero = ("AclError: Line 'permit 0 any any' of C20 names the protocol number 0. The access-list test does not know "
            "what the device makes of it.")
    assert ask(A3, "C20") == zero
    assert ask(A3, "C20", proto="tcp", port=80) == zero


def test_t56_t57_masks() -> None:
    assert ask(A3, "C21", "192.0.2.77") == P(1, "permit ip 192.0.2.0 255.255.255.0 any")
    assert ask(A3, "C21", "198.51.100.5") == ("AclError: The access-list test does not know how the device reads the "
                                              "address '198.51.100.0 0.0.0.255' in this line: permit ip 198.51.100.0 0.0.0.255 any")
    assert ask(A3, "C22", "192.0.2.1") == ("AclError: The access-list test does not know how the device reads the "
                                           "address '192.0.2.1 255.255.255.0' in this line: permit ip 192.0.2.1 255.255.255.0 any")


def test_t58_standard_list() -> None:
    assert made(A3, "C23") == "Acl(C23, asa-standard, 1 lines) ['permit host 192.0.2.10']"
    assert ask(A3, "C23", "198.51.100.1", "192.0.2.10") == STANDARD("C23")


def test_t91_log_notifications() -> None:
    l1 = "permit udp any4 host 192.0.2.65 eq ntp log notifications"
    assert ask(A3, "C24", "192.0.2.5", "192.0.2.65", "udp", 123) == P(1, l1)
    assert ask(A3, "C24", "192.0.2.5", "192.0.2.65", "tcp", 123) == IMPLICIT


def test_t92_nested_odd_mask() -> None:
    want = E3("network-object 192.0.2.0 255.254.255.255", "GRP-ODD", "permit ip object-group GRP-TOP any4")
    assert ask(A3, "C25", "192.0.2.5", "198.51.100.1") == want
    assert ask(A3, "C25", "192.0.2.5", "198.51.100.1", "tcp", 80) == want


def test_t93_t94_t95_names() -> None:
    assert ask(A3, "C26", "192.0.2.70") == P(1, "permit ip object srv:a*<b> any4")
    assert ask(A3, "C26", "192.0.2.71") == IMPLICIT
    assert ask(A3, "C27", proto="tcp", port=80) == P(1, "permit object Web-Svc any4 any4")
    assert ask(A3, "C27", dst="192.0.2.80", proto="tcp", port=443) == P(2, "permit object Web-SVC any4 host 192.0.2.80")
    assert ask(A3, "C27", dst="192.0.2.81", proto="tcp", port=443) == IMPLICIT
    assert ask(A3, "C28", proto="udp", port=53) == P(1, "permit object TCP any4 any4")
    assert ask(A3, "C28", proto="tcp", port=53) == IMPLICIT
    assert ask(A3, "C28") == ("AclError: Line 'permit object TCP any4 any4' of C28 decides by protocol, through the "
                              "object 'TCP' ('service udp destination eq domain'). Say which protocol you mean, for "
                              "example protocol=\"tcp\", port=443.")


def test_t96_object_and_group_of_one_name() -> None:
    for lst, line in (("C29", "permit ip object DUP any4"), ("C30", "permit ip object-group DUP any4")):
        assert ask(A3, lst, "192.0.2.90") == ("AclError: The configuration holds both an object and an object group "
                                              f"named 'DUP', so the access-list test cannot be sure what this line names: {line}")


def test_t97_to_t102_fqdn_truth_table() -> None:
    assert ask(A3, "C31") == FQDN("permit ip object-group FQ-ONLY any4", "C31", "192.0.2.5", "NAMED", "fqdn v4 www.example.net")
    l32 = "permit ip object-group FQ-MIX any4"
    assert ask(A3, "C32", "192.0.2.40") == P(1, l32)
    assert ask(A3, "C32", "192.0.2.41") == FQDN(l32, "C32", "192.0.2.41", "NAMED", "fqdn v4 www.example.net")
    assert ask(A3, "C33", "192.0.2.42") == P(1, "permit ip object-group FQ-V6 any4")
    assert ask(A3, "C33", "192.0.2.43") == D(2, "deny ip any any")
    l34 = "permit ip object-group FQ-MIX object-group FQ-MIX"
    named = ("NAMED", "fqdn v4 www.example.net")
    assert ask(A3, "C34", "192.0.2.41", "192.0.2.41") == FQDN(l34, "C34", "192.0.2.41", *named)
    assert ask(A3, "C34", "192.0.2.40", "192.0.2.41") == FQDN(l34, "C34", "192.0.2.41", *named)
    assert ask(A3, "C34", "192.0.2.40", "192.0.2.40") == P(1, l34)
    l35 = "permit tcp object-group FQ-MIX any4 eq www"
    assert ask(A3, "C35", "192.0.2.41", proto="tcp", port=443) == D(2, "deny ip any any")
    assert ask(A3, "C35", "192.0.2.41", proto="tcp", port=80) == FQDN(l35, "C35", "192.0.2.41", *named)
    assert ask(A3, "C35", "192.0.2.40", proto="tcp", port=80) == P(1, l35)
    assert ask(A3, "C36", "192.0.2.41", "192.0.2.98") == D(2, "deny ip any any")
    assert ask(A3, "C36", "192.0.2.41", "192.0.2.99") == FQDN("permit ip object-group FQ-MIX host 192.0.2.99", "C36",
                                                              "192.0.2.41", *named)


def test_t103_time_range_last() -> None:
    assert ask(A3, "C37", proto="tcp", port=443) == D(2, "deny ip any any")
    assert ask(A3, "C37", proto="tcp", port=80) == WORD("time-range", "permit tcp any any eq www time-range WORKHOURS")
    assert ask(A3, "C37", proto="udp", port=80) == D(2, "deny ip any any")


def test_t104_name_not_listed_for_the_protocol() -> None:
    assert ask(A3, "C38", proto="tcp", port=514) == (
        "AclError: The port name 'syslog' is not listed for tcp in the ASA's table of port names, so the access-list "
        "test does not know what the device makes of it: permit tcp any any eq syslog")
    assert ask(A3, "C38", proto="udp", port=514) == IMPLICIT


def test_t105_one_port_test_out() -> None:
    l1 = "permit tcp any eq 1000 any eq www"
    assert ask(A3, "C39", proto="tcp", port=443) == D(2, "deny ip any any")
    assert ask(A3, "C39", proto="tcp", port=80) == GIVE(l1, "C39", "src_port")
    assert ask(A3, "C39", proto="tcp", port=80, sport=1000) == P(1, l1)


def test_t113_nested_port_groups() -> None:
    assert ask(A3, "C47", proto="tcp", port=123) == (
        "AclError: The object group 'PT' holds the group 'QU', which is not a group of tcp ports: a group of ports "
        "holds only groups of ports of its own protocol. Line: permit tcp any any object-group PT")
    assert ask(A3, "C48", proto="tcp", port=8080) == P(1, "permit tcp any any object-group PT2")
    assert ask(A3, "C48", proto="tcp", port=443) == IMPLICIT


def test_t114_protocol_number() -> None:
    l1 = "permit 6 any any eq www"
    assert ask(A3, "C49") == ONLY(l1, "C49", "tcp")
    assert ask(A3, "C49", proto="tcp", port=80) == P(1, l1)
    assert ask(A3, "C49", proto="tcp", port=81) == IMPLICIT
    assert ask(A3, "C49", proto="udp", port=80) == IMPLICIT


def test_t115_fqdn_v6_never_named() -> None:
    assert ask(A3, "C40") == FQDN("permit ip object-group FQ-V6FIRST any4", "C40", "192.0.2.5", "FQ2",
                                  "fqdn www2.example.net")


def test_t116_objects_written_twice() -> None:
    for o in ("TRIPLE", "MIXK"):
        assert ask(A3, {"TRIPLE": "C41", "MIXK": "C42"}[o], "192.0.2.94") == (
            f"AclError: The object '{o}' is written 2 times in the configuration, so the access-list test cannot be "
            f"sure what it holds. Line: permit ip object {o} any4")


def test_t117_t118_t119_wrong_places() -> None:
    assert ask(A3, "C43", proto="tcp", port=80) == WORD("object-group", "permit object WEB any any object-group WEBPORTS")
    assert ask(A3, "C43", proto="udp", port=80) == IMPLICIT
    assert ask(A3, "C44") == ("AclError: The object group 'WEBPORTS' is a port group, where this line needs a network "
                              "group: permit ip object-group WEBPORTS any")
    assert ask(A3, "C45") == E3("port-object eq 80", "PORTY", "permit ip object-group PORTY any4")


def test_t121_protocol_group_with_icmp6_first() -> None:
    l1 = "permit object-group P6 any any"
    assert ask(A3, "C46") == (f"AclError: Line {l1!r} of C46 decides by protocol, through the object group 'P6' (its "
                              "member 'protocol-object udp'). Say which protocol you mean, for example protocol=\"tcp\", port=443.")
    assert ask(A3, "C46", proto="udp", port=53) == P(1, l1)
    assert ask(A3, "C46", proto="tcp", port=80) == IMPLICIT


def test_t123_t124() -> None:
    want = ("AclError: The port name 'ntp' in the object 'NTPT' is not listed for tcp in the ASA's table of port names, "
            "so the access-list test does not know what the device makes of it: permit object NTPT any any")
    assert ask(A3, "C50", proto="tcp", port=123) == want
    assert ask(A3, "C50", proto="udp", port=123) == want
    assert ask(A3, "C51", proto="icmp") == WORD("security-group", "permit icmp any security-group tag 5 any")
    assert ask(A3, "C51", proto="tcp", port=80) == IMPLICIT


def test_t126_refusals_kept_on_purpose() -> None:
    assert ask(A3, "C52", "192.0.2.2", proto="tcp", port=85) == (
        "AclError: The access-list test does not know the port 'range 90 80' in this line: "
        "permit tcp host 192.0.2.1 any range 90 80")
    l53 = "permit tcp any any range 0 65535"
    assert ask(A3, "C53", proto="tcp") == GIVE(l53, "C53")
    assert ask(A3, "C53", proto="tcp", port=80) == P(1, l53)
    assert ask(A3, "C54", proto="tcp") == GIVE("permit tcp any any gt 65535", "C54")
    assert ask(A3, "C54", proto="tcp", port=80) == D(2, "deny ip any any")


# --- 14.4: hand lists and small texts --------------------------------------------------------------

def H(*lines: str) -> Acl:
    return Acl("X", "asa-extended", list(lines))


def test_t72_network_mask_on_a_hand_list() -> None:
    a = H("permit ip any 192.168.10.8 255.255.255.248")
    got = [ask(a, "", "192.0.2.5", f"192.168.10.{n}") for n in (9, 8, 15, 16, 0)]
    assert got == [P(1, "permit ip any 192.168.10.8 255.255.255.248")] * 3 + [IMPLICIT] * 2


def test_t73_t106_t122_hand_lists() -> None:
    assert ask(H("permit ip object A any"), "") == ("AclError: The access-list test cannot find the object 'A' named in "
                                                    "this line: permit ip object A any")
    assert ask(Acl("S", "asa-standard", ["permit 192.168.0.0 255.255.0.0"]), "", "192.168.1.1", "192.168.0.5") == STANDARD("S")
    assert ask(Acl("E", "asa-extended", []), "", "192.0.2.1", "198.51.100.1") == (
        "AclError: The ASA access list 'E' has no entry. The access-list test does not know what the device does with it.")
    assert ask(Acl("E", "asa-standard", []), "", "192.0.2.1", "198.51.100.1") == STANDARD("E")


def test_hand_list_dict_and_question_checks() -> None:
    a = H("permit ip any any")
    assert sorted(vars(a)) == ["_groups", "kind", "lines", "name"]
    assert ask(a, "", "2001:db8::1", "2001:db8::2") == "AclError: 'X' is an ASA access list. The access-list test asks it with IPv4 addresses only."
    assert ask(a, "", proto="gre") == "ValueError: protocol must be one of ip, tcp, udp, icmp, not 'gre'"
    assert ask(a, "", proto="icmp", port=80) == 'ValueError: A port needs protocol="tcp" or protocol="udp".'
    assert ask(acl(A3, "C1"), "", "2001:db8::1", "198.51.100.1") == ("AclError: 'C1' is an ASA access list. The "
                                                                     "access-list test asks it with IPv4 addresses only.")


@pytest.mark.parametrize("form", ["log", "log 0", "log 7", "log emergencies", "log alerts", "log critical", "log errors",
                                  "log warnings", "log notifications", "log informational", "log debugging",
                                  "log interval 600", "log interval 1", "log 3 interval 1", "log debugging interval 5",
                                  "log disable", "log default"])
def test_t82_log_forms_taken(form: str) -> None:
    assert ask(H(f"permit ip any any {form}", "deny ip any any"), "") == P(1, f"permit ip any any {form}")


@pytest.mark.parametrize("form, word", [("log 8", "8"), ("log Debugging", "Debugging"), ("log NOTIFICATIONS", "NOTIFICATIONS"),
                                        ("log notification", "notification"), ("log interval 0", "0"),
                                        ("log interval 601", "601"), ("log interval 0300", "0300"), ("log foo", "foo"),
                                        ("log 5 5", "5"), ("log disable 5", "5")])
def test_t82_log_forms_refused(form: str, word: str) -> None:
    line = f"permit ip any any {form}"
    assert ask(H(line, "deny ip any any"), "") == WORD(word, line)


def test_t82_log_interval_at_the_end() -> None:
    line = "permit ip any any log interval"
    assert ask(H(line), "") == f"AclError: The access-list test cannot read this line, it stops too early: {line}"


def test_t81_t83_t84_protocol_words() -> None:
    assert ask(H("permit tcp any any eq 80 443"), "", proto="tcp", port=80) == WORD("443", "permit tcp any any eq 80 443")
    for p in ("ipsec", "pptp", "ah", "snp", "sctp", "50"):
        assert ask(H(f"permit {p} any any", "deny ip any any"), "", proto="tcp", port=80) == D(2, "deny ip any any")
    assert ask(H("permit 58 any any", "deny ip any any"), "") == D(2, "deny ip any any")
    for p in ("TCP", "egp", "tcp-udp"):
        assert ask(H(f"permit {p} any any"), "") == (f"AclError: The access-list test does not know the protocol '{p}' in "
                                                     f"this line: permit {p} any any")


def test_t87_t88_t89() -> None:
    a = H("permit icmp any any object-group NOPE")
    assert ask(a, "", proto="icmp") == ("AclError: Line 'permit icmp any any object-group NOPE' of X decides only ICMP of "
                                        "kind 'object-group NOPE'. The test cannot say which kind of ICMP you mean.")
    assert ask(a, "") == ONLY("permit icmp any any object-group NOPE", "X", "icmp")
    assert ask(a, "", proto="tcp", port=80) == IMPLICIT
    assert ask(H("permit ip host 2001:db8::1 any", "deny ip any any"), "") == D(2, "deny ip any any")
    assert ask(H("permit ip 2001:db8::/32 any", "deny ip any any"), "") == D(2, "deny ip any any")
    assert ask(H("permit ip 2001:db8::1/32 any"), "") == ("AclError: The access-list test cannot read the address "
                                                          "'2001:db8::1/32' in this line: permit ip 2001:db8::1/32 any")
    line = "permit ip user CORP\\alice any any"
    assert ask(H(line), "") == WORD("user", line)
    assert ask(H("permit ip any security-group name G any"), "") == WORD("security-group", "permit ip any security-group name G any")
    assert ask(H("permit ip object-group-network-service NS any"), "") == WORD(
        "object-group-network-service", "permit ip object-group-network-service NS any")


def asa(text: str) -> Config:
    return cfg("hostname fw1\n" + text, name="fw1")


def test_t59_to_t67_acl_refusals() -> None:
    assert made(asa("access-list W webtype permit url http://www.example.net/*\n"), "W") == (
        "AclError: Access list 'W' is a webtype list. The access-list test reads extended and standard lists only.")
    assert made(asa("access-list E ethertype permit bpdu\n"), "E") == (
        "AclError: Access list 'E' is a ethertype list. The access-list test reads extended and standard lists only.")
    assert made(asa("access-list K extended permit ip any any\naccess-list K standard permit any4\n"), "K") == (
        "AclError: Access list 'K' holds both extended and standard lines. The access-list test cannot be sure how the "
        "device reads it.")
    assert made(asa("access-list R remark text\n"), "R") == (
        "AclError: Access list 'R' holds remarks only. The access-list test does not know what the device does with it.")
    assert made(asa("access-list L line 1 extended permit ip any any\n"), "L") == (
        "AclError: The access-list test does not understand the line 'access-list L line 1 extended permit ip any any': a "
        "configuration read from an ASA never writes 'line N', and the test does not put lines in order by itself.")
    assert made(asa("access-list N permit ip any any\n"), "N") == (
        "AclError: The access-list test does not understand the line 'access-list N permit ip any any': an ASA writes the "
        "kind of the list (extended, standard, remark) after its name.")
    assert made(asa("ip access-list extended I\n permit ip any any\n"), "I") == (
        "ValueError: Access list 'I' is written as on IOS ('ip access-list extended I'), but the configuration of fw1 is "
        "read as platform 'asa'. An ASA writes its lists as 'access-list I extended ...'.")
    assert made(asa("ipv6 access-list V6 permit ip any any\n"), "V6") == (
        "ValueError: Access list 'V6' is written 'ipv6 access-list V6', a form of ASA releases before 9.0. The "
        "access-list test reads the lists written 'access-list V6 extended ...'.")
    assert made(asa("access-list alert-interval 300\naccess-list deny-flow-max 4096\naccess-list T extended deny ip any any\n"),
                "NOPE") == "ValueError: There is no access list 'NOPE' in the configuration of fw1. Lists found: T."
    assert made(asa(""), "NOPE") == "ValueError: There is no access list 'NOPE' in the configuration of fw1. Lists found: none."


def test_t120_asa_lists_read_as_ios() -> None:
    text = ("hostname fw1\naccess-list Q remark first\naccess-list Q permit ip any any\n"
            "access-list Q webtype permit url http://www.example.net/*\naccess-list Q extended permit ip any any\n"
            "access-list Q2 remark x\naccess-list Q2 permit ip any any\n")
    for platform in ("ios", "iosxe"):
        c = cfg(text, platform, "fw1")
        for name, kind in (("Q", "webtype"), ("Q2", "remark")):
            with pytest.raises(ValueError) as e:
                acl(c, name)
            assert type(e.value) is ValueError
            assert str(e.value) == (f"Access list '{name}' is written as on an ASA ('access-list {name} {kind} ...'), but "
                                    f"the configuration of fw1 is read as platform '{platform}'. Read it as platform "
                                    "'asa', for example load_config(path, platform=\"asa\").")


def test_t69_t70_ios_readings_unchanged() -> None:
    c = cfg("hostname fw1\naccess-list 101 extended permit ip 192.0.2.0 255.255.255.0 any\n"
            "access-list 101 extended deny ip any any\naccess-list 120 permit ip 192.0.2.0 255.255.255.0 any\n",
            "ios", "fw1")
    a = acl(c, "101")
    assert (repr(a), a.lines) == ("Acl(101, extended, 2 lines)", ["extended permit ip 192.0.2.0 255.255.255.0 any",
                                                                  "extended deny ip any any"])
    assert ask(a, "") == ("AclError: The access-list test does not understand this line: "
                          "extended permit ip 192.0.2.0 255.255.255.0 any")
    line = "permit ip 192.0.2.0 255.255.255.0 any"
    assert [ask(c, "120", s) for s in ("192.0.2.7", "192.0.2.0", "203.0.113.0")] == [IMPLICIT, P(1, line), P(1, line)]


def test_t71_platform_sentence() -> None:
    for p in ("aireos", "netmiko:hp_procurve"):
        with pytest.raises(ValueError) as e:
            acl(cfg("x\n", p, "fw1"), "X")
        extra = " A netmiko: platform gets sessions, show, run and saved outputs only." if p.startswith("netmiko") else ""
        assert str(e.value) == (f"acl() does not work on platform '{p}' (fw1). Supported platforms: ios, iosxe, asa, "
                                f"nxos, junos.{extra}")
    assert platforms.has("asa", "acl")
    assert platforms.has("nxos", "acl")


def test_t68_and_load_config(tmp_path: Path) -> None:
    p = tmp_path / "s.cfg"
    p.write_text(SAMPLE, encoding="utf-8")
    with pytest.raises(ValueError) as e:
        acl(load_config(str(p)), "in-list")
    assert type(e.value) is ValueError and "('access-list in-list extended ...')" in str(e.value)
    for word in ("asa", "cisco_asa"):
        assert repr(acl(load_config(str(p), word), "in-list")) == "Acl(in-list, asa-extended, 4 lines)"


def test_t75_t76_t77_t78_t79_t80() -> None:
    c = asa("object network Web\n host 192.0.2.1\naccess-list A extended permit ip object web any\n")
    assert ask(c, "A") == ("AclError: The access-list test cannot find the object 'web' named in this line: permit ip "
                           "object web any An object 'Web' exists: names are compared letter for letter.")
    nat = ("object network N\n host 192.0.2.5\nobject network N\n nat (inside,outside) static 203.0.113.9\n"
           "access-list A extended permit ip object N any\n")
    assert ask(asa(nat), "A") == P(1, "permit ip object N any")
    twice = nat.replace("static 203.0.113.9\n", "static 203.0.113.9\n host 192.0.2.6\n")
    assert ask(asa(twice), "A") == ("AclError: The object 'N' is written 2 times in the configuration, so the access-list "
                                    "test cannot be sure what it holds. Line: permit ip object N any")
    c = asa("object-group service S\n service-object tcp eq 80\naccess-list A extended permit object-group S any any\n")
    assert ask(c, "A", proto="tcp", port=80) == E3("service-object tcp eq 80", "S", "permit object-group S any any")
    c = asa("object-group service U udp\n port-object eq 53\nobject-group network N\n network-object host 192.0.2.10\n"
            "access-list A extended permit tcp any any object-group U\naccess-list B extended permit tcp any any object-group N\n"
            "object-group service P tcp\n port-object eq www\n"
            "access-list C extended permit tcp object-group N object-group P any\n"
            "access-list D extended permit tcp object-group N object-group NOPE any\n")
    assert ask(c, "A", proto="tcp", port=53) == ("AclError: The object group 'U' holds udp ports, where this line is for "
                                                 "tcp: permit tcp any any object-group U")
    assert ask(c, "B", proto="tcp", port=53) == ("AclError: The object group 'N' is not a group of ports (its head is "
                                                 "'object-group network N'), where this line needs one after the "
                                                 "destination: permit tcp any any object-group N")
    srcgrp = ("AclError: The object group 'P' is a group of ports in the place of the source port. The maker's pages "
              "disagree on that place, so the access-list test does not know what the device makes of it: permit tcp "
              "object-group N object-group P any")
    assert ask(c, "C", "192.0.2.10", proto="tcp", port=80, sport=80) == srcgrp
    assert ask(c, "C", "192.0.2.11", proto="tcp", port=80, sport=80) == srcgrp
    assert ask(c, "D", "192.0.2.10", proto="tcp", port=80) == ("AclError: The access-list test cannot find the object "
                                                               "group 'NOPE' named in this line: permit tcp object-group "
                                                               "N object-group NOPE any")


def test_t85_t86_group_faults() -> None:
    line = "permit ip object-group G any"
    loop = asa("object-group network G\n group-object H\nobject-group network H\n group-object G\n"
               f"access-list A extended {line}\n")
    assert ask(loop, "A") == f"AclError: The object group 'G' holds itself (G > H > G), so the access-list test cannot read this line: {line}"
    empty = asa(f"object-group network G\n description x\naccess-list A extended {line}\n")
    assert ask(empty, "A") == f"AclError: The object group 'G' holds no member, so the access-list test cannot say what this line matches: {line}"
    twice = asa(f"object-group network G\n network-object host 192.0.2.1\nobject-group network G\n network-object host 192.0.2.2\n"
                f"access-list A extended {line}\n")
    assert ask(twice, "A") == f"AclError: The object group 'G' is written 2 times in the configuration, so the access-list test cannot be sure what it holds. Line: {line}"
    user = asa(f"object-group user G\n user LOCAL\\u1\naccess-list A extended {line}\n")
    assert ask(user, "A") == f"AclError: The access-list test does not know object groups of kind 'user' ('G') in this line: {line}"
    nest = asa("object-group service S\n group-object P\nobject-group service P tcp\n port-object eq www\n"
               "access-list A extended permit object-group S any any\n")
    assert ask(nest, "A", proto="tcp", port=80) == ("AclError: The object group 'S' holds the port group 'P': a group holds "
                                                    "only groups of its own kind. Line: permit object-group S any any")


def test_t107_to_t112_ports_and_bodies() -> None:
    assert ask(H("permit tcp any any range 90 80"), "", proto="tcp", port=85) == (
        "AclError: The access-list test does not know the port 'range 90 80' in this line: permit tcp any any range 90 80")
    assert ask(H("permit udp any any eq dns"), "", proto="udp", port=53) == (
        "AclError: The access-list test does not know the port 'dns' in this line: permit udp any any eq dns")
    line = "permit object-group S any any"
    c = asa(f"object-group service S\n service-object tcp-udp destination eq ntp\naccess-list A extended {line}\n")
    assert ask(c, "A", proto="udp", port=123) == (
        "AclError: The port name 'ntp' in the object group 'S' is not listed for tcp-udp in the ASA's table of port names, "
        f"so the access-list test does not know what the device makes of it: {line}")
    c = asa("object service O\n service tcp-udp destination eq domain\naccess-list A extended permit object O any any\n")
    assert ask(c, "A", proto="tcp", port=53) == ("AclError: The access-list test does not understand 'service tcp-udp "
                                                 "destination eq domain' in the object 'O' of this line: permit object O any any")
    c = asa("object-group service P tcp\n port-object eq ntp\naccess-list A extended permit tcp any any object-group P\n")
    assert ask(c, "A", proto="tcp", port=123) == (
        "AclError: The port name 'ntp' in the object group 'P' is not listed for tcp in the ASA's table of port names, "
        "so the access-list test does not know what the device makes of it: permit tcp any any object-group P")
    c = asa("object network F\n fqdn v4\naccess-list A extended permit ip object F any\n")
    assert ask(c, "A") == ("AclError: The access-list test does not understand 'fqdn v4' in the object 'F' of this line: "
                           "permit ip object F any")


def test_t74_pickle_and_dict() -> None:
    a = acl(S1, "dmz-list")
    assert sorted(vars(a)) == ["_groups", "_objects", "kind", "lines", "name"]
    b = pickle.loads(pickle.dumps(a))
    assert str(b.permits(IP("192.0.2.3"), IP("203.0.113.21"), port=5060, protocol="tcp")) == str(
        a.permits(IP("192.0.2.3"), IP("203.0.113.21"), port=5060, protocol="tcp"))
    assert sorted(vars(acl(cfg("ip access-list extended E\n permit ip any any\n", "ios"), "E"))) == ["_groups", "kind", "lines", "name"]


def test_deep_nesting_and_long_digits() -> None:
    chain = "".join(f"object-group network G{i}\n group-object G{i + 1}\n" for i in range(1000))
    chain += "object-group network G1000\n network-object host 192.0.2.1\naccess-list A extended permit ip object-group G0 any\n"
    got = ask(asa(chain), "A")
    assert got == ("AclError: The object group 'G0' holds groups nested too deep for the access-list test to follow, so "
                   "it cannot read this line: permit ip object-group G0 any")
    big = "9" * 5000
    assert ask(H(f"permit tcp any any eq {big}"), "", proto="tcp", port=80).startswith(
        "AclError: The access-list test does not know the port '999")
    assert ask(H(f"permit {big} any any"), "").startswith("AclError: The access-list test does not know the protocol '999")
    assert ask(H(f"permit ip any any log interval {big}"), "").startswith("AclError: The access-list test does not understand '999")


# --- 14.2, on the small sample ---------------------------------------------------------------------

L1 = "permit object-group SERVICE_1 object-group INSIDE_NETWORK_1 object-group Outer-Group"


def test_sample_shape_cases() -> None:
    assert ask(S1, "in-list", "192.0.2.61", "192.168.8.5", "tcp", 443) == E3("network-object 192.0.2.54 255.254.255.255",
                                                                            "INSIDE_NETWORK_1", L1)
    assert ask(S2, "in-list", "192.168.8.20", "192.0.2.52", "tcp", 443) == P(1, L1)
    assert ask(S2, "in-list", "192.168.8.20", "192.0.2.11", "udp", 53) == P(1, L1)
    assert ask(S2, "in-list", "192.0.2.11", "192.0.2.50", "tcp", 443) == P(1, L1)
    api = ("api.example.net", "fqdn api.example.net")
    assert ask(S2, "in-list", "192.0.2.61", "192.168.8.5", "tcp", 443) == FQDN(L1, "in-list", "192.0.2.61", *api)
    assert ask(S2, "in-list", "192.168.8.20", "198.51.100.9", "tcp", 443) == FQDN(L1, "in-list", "198.51.100.9", *api)
    assert ask(S2, "in-list", "192.0.2.61", "192.168.8.5", "tcp", 9999) == FQDN(
        "permit ip object-group INSIDE_NETWORK_1 any", "in-list", "192.0.2.61", *api)
    assert ask(S2, "in-list", "192.0.2.11", "198.51.100.1", "icmp") == P(3, "permit ip object-group INSIDE_NETWORK_1 any")
    d1 = "permit object-group SIP object host-192.0.2.3 object-group SIP-GW log"
    assert ask(S1, "dmz-list", "192.0.2.3", "203.0.113.21", "tcp", 5060) == P(1, d1)
    assert ask(S1, "dmz-list", "192.0.2.3", "203.0.113.22", "tcp", 5061) == P(1, d1)
    assert ask(S1, "dmz-list", "192.0.2.3", "203.0.113.21", "udp", 5061) == D(8, "deny ip any any")
    assert ask(S1, "dmz-list", "192.0.2.3", "203.0.113.21", "udp", 20000) == P(
        2, "permit object-group RTP object host-192.0.2.3 object-group SIP-GW")
    assert ask(S1, "dmz-list", "192.0.2.3", "203.0.113.21") == (
        f"AclError: Line {d1!r} of dmz-list decides by protocol, through the object group 'SIP' (its member "
        "'service-object tcp destination eq sip'). Say which protocol you mean, for example protocol=\"tcp\", port=443.")
    d5 = "permit udp object-group DMZ-SERVERS object-group external-ntp object-group NTP_UDP_1"
    assert [ask(S1, "dmz-list", "198.51.100.7", "203.0.113.30", "udp", p) for p in (123, 53, 54)] == [
        P(5, d5), P(5, d5), D(8, "deny ip any any")]
    assert ask(S1, "dmz-list", "192.168.10.9", "198.51.100.1", "icmp") == (
        "AclError: Line 'permit icmp 192.168.10.8 255.255.255.248 any echo-reply' of dmz-list decides only ICMP of kind "
        "'echo-reply'. The test cannot say which kind of ICMP you mean.")
    for s in ("192.168.10.0", "192.168.10.16"):
        assert ask(S1, "dmz-list", s, "198.51.100.1", "icmp") == D(8, "deny ip any any")
    assert ask(S1, "Split-Tunnel-List", "192.0.2.5", "192.168.200.1") == STANDARD("Split-Tunnel-List")
    assert ask(S1, "Split-Tunnel-List", "2001:db8::1", "192.168.200.1", "tcp", 443) == STANDARD("Split-Tunnel-List")
    assert ask(S1, "out-list") == ("AclError: Every line of access list 'out-list' is inactive. The access-list test does "
                                   "not know what the device does with a list that has no active line.")
    assert ask(S1, "redirect-list") == P(1, "permit ip any any")
    assert made(S1, "Split-Tunnel-List") == ("Acl(Split-Tunnel-List, asa-standard, 2 lines) "
                                             "['permit 192.168.0.0 255.255.0.0', 'permit 10.0.0.0 255.0.0.0']")
    assert made(S1, "NOPE") == ("ValueError: There is no access list 'NOPE' in the configuration of sample-fw1. Lists "
                                "found: Split-Tunnel-List, dmz-list, in-list, out-list, redirect-list.")


def test_t34_blocks_below_the_lists() -> None:
    head, _, tail = SAMPLE2.partition("access-list in-list remark first\n")
    moved = cfg("access-list in-list remark first\n" + tail + head, name="sample-fw1")
    for q in (("192.168.8.20", "192.0.2.52", "tcp", 443), ("192.0.2.61", "192.168.8.5", "tcp", 443)):
        assert ask(moved, "in-list", *q) == ask(S2, "in-list", *q)  # type: ignore[arg-type]


# --- the code review (DESIGN.md 90.53, "The code review"): cases a planted fault went past ------------

def test_host_before_a_final_inactive() -> None:  # A-D40
    a = H("deny ip any host inactive", "permit ip any any")
    assert ask(a, "", dst="192.0.2.5") == ("AclError: The access-list test cannot read the address 'inactive' in this "
                                           "line: deny ip any host inactive")
    assert ask(H("permit ip host 192.0.2.1 any inactive", "deny ip any any"), "", "192.0.2.1") == D(2, "deny ip any any")


def test_leading_zero_in_a_port() -> None:
    assert ask(H("permit tcp any any eq 080"), "", proto="tcp", port=80) == (
        "AclError: The access-list test does not know the port '080' in this line: permit tcp any any eq 080")
    c = asa("object-group service S\n service-object tcp destination eq 080\nobject-group service T tcp\n port-object eq 080\n"
            "access-list A extended permit object-group S any any\naccess-list B extended permit tcp any any object-group T\n")
    assert ask(c, "A", proto="tcp", port=80) == E3("service-object tcp destination eq 080", "S", "permit object-group S any any")
    assert ask(c, "B", proto="tcp", port=80) == E3("port-object eq 080", "T", "permit tcp any any object-group T")


def test_backwards_range_in_a_member() -> None:
    c = asa("object-group service S\n service-object tcp destination range 90 80\nobject-group service T tcp\n"
            " port-object range 90 80\naccess-list A extended permit object-group S any any\n"
            "access-list B extended permit tcp any any object-group T\n")
    assert ask(c, "A", proto="tcp", port=80) == E3("service-object tcp destination range 90 80", "S",
                                                   "permit object-group S any any")
    assert ask(c, "B", proto="tcp", port=80) == E3("port-object range 90 80", "T", "permit tcp any any object-group T")


@pytest.mark.parametrize("body,place", [("object network R6\n range 2001:db8::1 2001:db8::9\n", "object R6"),
                                        ("object network S6\n subnet 2001:db8::/32\n", "object S6"),
                                        ("object-group network G6\n network-object 2001:db8::/32\n", "object-group G6")],
                         ids=["range", "subnet", "member"])
def test_ipv6_members_are_out(body: str, place: str) -> None:
    c = asa(body + f"access-list A extended permit ip {place} any\naccess-list A extended deny ip any any\n")
    assert ask(c, "A") == D(2, "deny ip any any")


def test_same_name_through_group_object() -> None:
    c = asa("object network N\n host 192.0.2.5\nobject-group network N\n network-object host 192.0.2.5\n"
            "object-group network TOP\n group-object N\naccess-list A extended permit ip object-group TOP any\n")
    assert ask(c, "A") == ("AclError: The configuration holds both an object and an object group named 'N', so the "
                           "access-list test cannot be sure what this line names: permit ip object-group TOP any")


def test_time_range_named_inactive() -> None:
    assert ask(H("permit ip any any time-range inactive", "deny ip any any"), "") == WORD(
        "time-range", "permit ip any any time-range inactive")


def test_protocol_number_with_a_leading_zero() -> None:
    assert ask(H("permit 006 any any"), "") == ("AclError: The access-list test does not know the protocol '006' in this "
                                                "line: permit 006 any any")


def test_icmp6_service_group_and_sctp_ports() -> None:
    c = asa("object-group service I6\n service-object icmp6\n service-object icmp6 echo\n"
            "access-list A extended permit object-group I6 any any\naccess-list A extended deny ip any any\n")
    assert ask(c, "A") == D(2, "deny ip any any")
    a = H("permit sctp any any eq 80", "deny ip any any")
    assert ask(a, "") == ONLY("permit sctp any any eq 80", "X", "sctp")
    assert ask(a, "", proto="tcp", port=80) == D(2, "deny ip any any")
