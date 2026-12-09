"""NX-OS lists in the access-list test (DESIGN.md 90.54).

The builder's own tests: the fixtures FX-N1 to FX-N4 and FX-I of section 19, written here word for
word, with the cases C1 to C225 of section 20, a few rows of 18.4 and some guards of the build (long
numbers, the type of every refusal). The independent evaluator is tests/test_acl_nxos_independent.py.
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

FX_N1 = """\
hostname nx1
object-group ip address SRV
  10 host 198.51.100.10
  20 198.51.100.16/28
  30 203.0.113.0 0.0.0.255
object-group ip address ODD
  10 192.0.2.0 0.0.0.240
object-group ip address WBITS
  10 192.0.2.16 0.0.0.240
object-group ip address BITS
  10 198.51.100.5/24
object-group ip address NONE
object-group ip address NAMED
  10 host server-a
object-group ip address TWIN
  10 host 192.0.2.77
object-group ip port TWIN
  10 eq 25
object-group ip address TWO
  10 host 192.0.2.1
object-group ip address TWO
  10 host 192.0.2.2
object-group udp relay ip address RELAY
  10 192.0.2.0/24
object-group ip port WEB
  10 eq 80
  20 eq 443
  30 range 8080 8090
object-group ip port NOT22
  10 neq 22
object-group ip port PNAME
  10 eq www
object-group ip port BACK
  10 range 90 80
object-group ip port ZPORT
  10 eq 080
ip access-list A1
  statistics per-entry
  10 remark web servers
  20 permit tcp 192.0.2.0/24 198.51.100.10/32 eq www
  30 permit tcp 192.0.2.0 0.0.0.255 host 198.51.100.11 eq 443
  40 permit udp any any eq domain
  50 deny icmp any any echo
  60 permit ip 203.0.113.0/25 any
  70 deny ip any any log
ip access-list G1
  10 permit tcp any addrgroup SRV portgroup WEB
  20 permit udp addrgroup SRV portgroup NOT22 any
  30 deny ip any any
ip access-list W1
  10 permit ip 192.0.2.0 0.0.0.240 any
  20 deny ip any any
ip access-list W2
  10 permit ip 192.0.2.77 0.0.0.255 any
ip access-list ODD1
  10 permit ip addrgroup ODD any
ip access-list WB1
  10 permit ip addrgroup WBITS any
ip access-list B1
  10 permit ip 192.0.2.5/24 any
ip access-list N1
  10 permit tcp any host 198.51.100.20 eq 22 established
  20 deny tcp any host 198.51.100.20
  30 permit ip any any time-range WORK
ip access-list P1
  10 permit tcp any any eq pop3
  20 permit tcp any any eq 25
ip access-list O1
  20 permit ip any any
  10 deny ip any any
ip access-list E1
ip access-list F1
  fragments permit-all
  10 permit tcp any host 198.51.100.30 eq 80
ip access-list X1
  10 permit gre any any
  20 permit igmp any any host-query
  30 permit 6 any host 198.51.100.40
  40 permit tcp any any range 1000 1010
  50 permit tcp any gt 1023 any lt 1024
  60 permit udp any any neq 53
ip access-list U1
  10 permit ip any any vlan 10
  20 permit ip any any
ip access-list D1
  10 permit tcp any addrgroup TWIN
ip access-list TW1
  10 permit ip addrgroup TWO any
ip access-list K1
  10 permit ip addrgroup WEB any
ip access-list Z1
  10 permit tcp any addrgroup NONE
ip access-list M1
  10 permit ip addrgroup NAMED any
ip access-list Q1
  10 permit ip addrgroup BITS any
ip access-list R1
  10 permit tcp any any portgroup BACK
ip access-list S1
  10 permit tcp any any portgroup PNAME
ip access-list ZP1
  10 permit tcp any any portgroup ZPORT
ip access-list RL1
  10 permit ip addrgroup RELAY any
ip access-list CASE1
  10 permit ip addrgroup srv any
ip access-list V6IN4
  10 permit ip any 2001:db8:1::1/64 log
ip access-list LOGTAG
  10 permit ip any any log extra
ip access-list PROTO0
  10 permit 0 any any
ip access-list NOGRP
  10 permit ip addrgroup MISSING any
ip access-list IPPORT
  10 permit ip any any eq 80
"""

FX_N2 = """\
hostname nx2
object-group ipv6 address SRV6
  10 host 2001:db8:1::10
  20 2001:db8:2::/64
object-group ip address SRV4
  10 host 192.0.2.10
ipv6 access-list V1
  statistics per-entry
  10 permit tcp 2001:db8:a::/48 any eq 22
  20 permit icmp any any nd-na
  30 permit udp any addrgroup SRV6 eq domain
  40 deny ipv6 2001:db8:dead::/48 any
ipv6 access-list V2
  10 permit tcp 2001:db8:a::/48 any eq 22
ipv6 access-list V3
  extension-header deny-all
  10 permit ipv6 any any
ipv6 access-list V4
  10 permit ahp any any
  20 permit ipv6 any any
ipv6 access-list V5
  10 permit ipv6 2001:db8:: ::ffff any
  20 deny ipv6 any any
ipv6 access-list V6
  10 permit sctp any any eq 2905
ipv6 access-list V7
  10 permit ipv6 any any flow-label 5
ipv6 access-list V8
  10 permit ipv6 addrgroup SRV4 any
ipv6 access-list V9
  10 permit ipv6 2001:db8::1/64 any
ipv6 access-list V10
  10 permit 58 any any
ipv6 access-list V11
  10 permit icmp any any echo
ipv6 access-list V12
  10 permit ipv6 2001:db8::1 ::ffff any
ipv6 access-list ND1
  10 deny ipv6 any any
ipv6 access-list ND2
  10 permit icmp any any
  20 deny icmp any any nd-na
"""

FX_N3 = """\
hostname nx3
ip access-list DUP
  10 permit ip any any
ipv6 access-list DUP
  10 permit ipv6 any any
ip access-list ONE permit ip 192.0.2.0 0.0.0.255 any
ip access-list ONE deny ip any any
ip access-list extended OLD
 permit ip any any
ip access-list standard OLD2
 permit any
ip access-list extended OLD2
 permit ip any any
ip access-list SPLIT
  10 permit ip 192.0.2.0/24 any
ip access-list SPLIT
  20 deny ip any any
ip access-list match-local-traffic
ipv6 access-list match-local-traffic
ip access-list CL client a b
  10 permit ip any any
access-list T extended permit ip any any
access-list 101 permit ip any any
interface Vlan1
  ip access-list NEST
    10 permit ip any any
mac access-list MAC1
  10 permit any any
"""

FX_N4 = """\
hostname nx4
ip access-list A
  statistics  per-entry
  10   permit   ip  any  any
ip access-list match-local-traffic
  10 permit ip any any
ip access-list HB
  10 permit ip any host 198.51.100.1
  20 remark x
  permit ip any any
  25 deny ip any any
"""

FX_I = """\
!Command: show running-config
!Time: written by hand from the maker's printed syntax, no device
version 10.3(4a)
hostname sample-sw1
object-group ip address WEB-SERVERS
  10 host 198.51.100.10
  20 198.51.100.16/28
  30 203.0.113.0 0.0.0.255
object-group ipv6 address V6-SERVERS
  10 host 2001:db8:1::10
  20 2001:db8:2::/64
object-group ip port WEB-PORTS
  10 eq 80
  20 eq 443
  30 range 8080 8090
ip access-list ACL-WEB
  statistics per-entry
  10 remark web servers
  20 permit tcp 192.0.2.0/24 198.51.100.10/32 eq www
  30 permit tcp 192.0.2.0 0.0.0.255 host 198.51.100.11 eq 443
  40 permit udp any any eq domain
  50 permit icmp any any echo
  60 deny ip any any log
ip access-list ACL-GRP
  fragments permit-all
  10 permit tcp addrgroup WEB-SERVERS portgroup WEB-PORTS any
  20 permit tcp any addrgroup WEB-SERVERS portgroup WEB-PORTS
  30 deny ip any any
ip access-list EMPTY
ipv6 access-list V6-MGMT
  statistics per-entry
  10 permit tcp 2001:db8::/32 any eq 22
  20 deny ipv6 any any
ipv6 access-list V6-NOSTAT
  10 permit tcp 2001:db8::/32 any eq 22
  20 permit icmp any any nd-na
ipv6 access-list V6-NOSEQ
  permit tcp 2001:db8::/32 any eq 22
  permit icmp any any nd-na
ipv6 access-list V6-GRP
  10 permit tcp addrgroup V6-SERVERS any eq 22
ipv6 access-list V6-ICMP
  10 permit icmp any any echo-request
ip access-list MDS-LIST permit ip 192.0.2.0 0.0.0.255 any
ip access-list MDS-LIST deny ip any any
interface Ethernet1/1
  ip access-group ACL-WEB in
interface Ethernet1/2
  ip port access-group ACL-GRP in
  ipv6 port traffic-filter V6-MGMT in
interface mgmt0
  ipv6 traffic-filter V6-MGMT in
line vty
  ip access-class ACL-WEB in
"""

# section 17, word for word: (type, words)
MSG: dict[str, tuple[type, str]] = {
    "R1": (ValueError, "protocol must be one of ip, tcp, udp, icmp, not '{protocol}'"),
    "R4": (ValueError, "a port is a whole number from 0 to 65535, not {p!r}"),
    "R5": (ValueError, 'A port needs protocol="tcp" or protocol="udp".'),
    "Z": (ValueError, "The access-list test takes addresses without a zone index, not '{ip}'."),
    "M-V6ASK": (AclError, "'{name}' is an IPv6 access list. Ask it with IPv6 addresses."),
    "N-V4ASK": (AclError, "'{name}' is an IPv4 access list. Ask it with IPv4 addresses."),
    "M-LINE": (AclError, "The access-list test does not understand this line: {line}"),
    "M-SHORT": (AclError, "The access-list test cannot read this line, it stops too early: {line}"),
    "M-PROTO": (AclError, "The access-list test does not know the protocol '{word}' in this line: {line}"),
    "M-ADDR": (AclError, "The access-list test cannot read the address '{word}' in this line: {line}"),
    "M-PORT": (AclError, "The access-list test does not know the port '{word}' in this line: {line}"),
    "M-WORD": (AclError, "The access-list test does not understand '{word}' in this line: {line}"),
    "M-ONLY": (AclError, "Line {line!r} of {name} decides only {proto} traffic between these addresses. Say which "
                         'protocol you mean, for example protocol="tcp", port=443.'),
    "M-ICMP": (AclError, "Line {line!r} of {name} decides only ICMP of kind '{kind}'. The test cannot say which kind "
                         "of ICMP you mean."),
    "M-BYPORT": (AclError, "Line {line!r} of {name} decides by port. Give {which}=... to the test."),
    "N-PREFIX-BITS": (AclError, "The prefix '{word}' has bits set after its length. The access-list test does not "
                                "know how the device reads it. Line: {line}"),
    "N-WILD-BITS": (AclError, "The address '{word}' has bits set under the ones of its wildcard. The access-list test "
                              "does not know how the device reads it. Line: {line}"),
    "N-SEQ-BAD": (AclError, "The sequence number '{word}' is not one the device takes (1 to 4294967295) in this "
                            "line: {line}"),
    "N-SEQ-ORDER": (AclError, "The entries of the access list '{name}' are not written in the order of their "
                              "sequence numbers: {above!r} (number {a}) stands above {line!r} (number {b}). The "
                              "access-list test does not put entries in order by itself."),
    "N-SEQ-GUESS": (AclError, "Line {line!r} of {name} has no sequence number and stands below a remark. The "
                              "access-list test cannot say which number the device gives this entry, so it cannot be "
                              "sure of the order of the entries."),
    "N-EMPTY": (AclError, "The access list '{name}' has no entry. The access-list test does not know what the device "
                          "does with it."),
    "N-PORTNAME-DOUBT": (AclError, "The maker's pages disagree on the number of the port name '{word}', or print it "
                                   "on one page only, so the access-list test does not read it. Line: {line}"),
    "N-NOGROUP": (AclError, "The object group '{G}' named in this line is not in the configuration: {line}"),
    "N-GROUPTWICE": (AclError, "The name '{G}' is held by more than one object group ({kinds}). The access-list test "
                               "does not know which one the device uses in this line: {line}"),
    "N-GROUPKIND": (AclError, "The object group '{G}' is a group of kind '{kind}', but this line needs a group of kind "
                              "'{need}': {line}"),
    "N-GROUPEMPTY": (AclError, "The object group '{G}' has no member. The access-list test does not know what the "
                               "device does with it. Line: {line}"),
    "N-MEMBER": (AclError, "The access-list test does not understand the member '{member}' of the object group '{G}', "
                           "named in this line: {line}"),
    "N-MEMBER-BITS": (AclError, "The member '{member}' of the object group '{G}' has bits set after its length. The "
                                "access-list test does not know how the device reads it. Line: {line}"),
    "N-MEMBER-WILD-BITS": (AclError, "The member '{member}' of the object group '{G}' has bits set under the ones of "
                                     "its wildcard. The access-list test does not know how the device reads it. "
                                     "Line: {line}"),
    "N-NOTSURE": (AclError, "Line {line!r} of {name} also tests '{word}', which the access-list test does not judge. "
                            "The flow matches the rest of the line, so the test cannot say whether the line decides "
                            "it."),
    "N-EXTHDR-LIST": (AclError, "The IPv6 access list '{name}' holds '{line}', which the device applies to any packet "
                                "with an extension header before its entries. The test cannot say which extension "
                                "headers the traffic carries."),
    "N-EXTHDR-PROTO": (AclError, "Line {line!r} of {name} names the IPv6 extension header '{word}' as its protocol. "
                                 "The test cannot say which extension headers the traffic carries."),
    "N-ND6": (AclError, "Line {line!r} of {name} may not decide ICMPv6 neighbour solicitations and advertisements "
                        "(nd-ns, nd-na): on some Nexus models they match only entries that name them. {tail}"),
    "N-END6": (AclError, "The flow reaches the end of {name}, where the device may permit ICMP neighbour discovery "
                         "(nd-na, nd-ns, router-advertisement, router-solicitation) before the implicit deny, by "
                         "family, release and model. {tail}"),
    "N-ONELINE": (AclError, "Access list '{name}' is written one entry per line ('ip access-list {name} {word} ...'), "
                            "as on the MDS family. The access-list test does not read this form."),
    "N-HEAD": (AclError, "The access-list test does not understand the head '{head}' of the access list '{name}'."),
    "N-MLT": (AclError, "'match-local-traffic' is a word of the command '{head}' on NX-OS, not a list name the test "
                        "can be sure of."),
    "N-BOTH": (AclError, "The configuration of {dev} holds both an IPv4 and an IPv6 access list named '{name}'. The "
                         "access-list test does not know which one you mean."),
    "N-NOTFOUND": (ValueError, "There is no access list '{name}' in the configuration of {dev}. Lists found: {names}."),
    "N-IOS-ON-NX": (ValueError, "Access list '{name}' is written as on IOS ('ip access-list {kind} {name}'), but the "
                                "configuration of {dev} is read as platform 'nxos'. Read it as platform 'ios', for "
                                'example load_config(path, platform="ios").'),
    "M-ASA-ON-NX": (ValueError, "Access list '{name}' is written as on an ASA ('access-list {name} {kind} ...'), but "
                                "the configuration of {dev} is read as platform 'nxos'. Read it as platform 'asa', for "
                                'example load_config(path, platform="asa").'),
    "N-IOSNUM-ON-NX": (ValueError, "Access list '{name}' is written as a numbered IOS list ('access-list {name} {word} "
                                   "...'), but the configuration of {dev} is read as platform 'nxos'. NX-OS has no "
                                   "numbered lists. Read it as platform 'ios', for example load_config(path, "
                                   'platform="ios").'),
    "N-NX-ON-IOS": (ValueError, "Access list '{name}' is written as on NX-OS ('ip access-list {name}', with no "
                                "'standard' or 'extended'), but the configuration of {dev} is read as platform "
                                "'{platform}'. Read it as platform 'nxos', for example load_config(path, "
                                'platform="nxos").'),
    "M-PLATFORM": (ValueError, "acl() does not work on platform '{platform}' ({dev}). Supported platforms: ios, iosxe, "
                               "asa, nxos, junos."),
}
TAIL_ICMP = "The test cannot say which kind of ICMP you mean."
TAIL_IP = 'Say which protocol you mean, for example protocol="tcp", port=443.'
NETMIKO_TAIL = " A netmiko: platform gets sessions, show, run and saved outputs only."


def m(key: str, **kw: object) -> str:
    kind, words = MSG[key]
    return f"{kind.__name__}: {words.format(**kw)}"


def cfg(text: str, platform: str = "nxos", name: str = "nx1") -> Config:
    return Config(Device(name=name, ip=IP("192.0.2.1"), platform=platform), text, "")


N1, N2, N3, N4 = cfg(FX_N1), cfg(FX_N2, name="nx2"), cfg(FX_N3, name="nx3"), cfg(FX_N4, name="nx4")


def ask(c: Config | Acl, name: str = "H", src: str = "192.0.2.5", dst: str = "198.51.100.1", proto: str = "ip",
        port: object = 0, sport: object = 0) -> str:
    """The answer as text, or the exact type of the refusal and its words."""
    try:
        a = c if isinstance(c, Acl) else acl(c, name)
        return str(a.permits(IP(src), IP(dst), port=port, protocol=proto, src_port=sport))  # type: ignore[arg-type]
    except ValueError as e:
        assert type(e) in (ValueError, AclError)
        return f"{type(e).__name__}: {e}"


def ask6(c: Config | Acl, name: str = "H", src: str = "2001:db8::1", dst: str = "2001:db8::2", proto: str = "ip",
         port: int = 0, sport: int = 0) -> str:
    return ask(c, name, src, dst, proto, port, sport)


def made(c: Config, name: str) -> str:
    try:
        a = acl(c, name)
        return f"{a!r} {a.lines}"
    except ValueError as e:
        assert type(e) in (ValueError, AclError)
        return f"{type(e).__name__}: {e}"


def H(kind: str, *lines: str) -> Acl:
    return Acl("H", kind, list(lines))


def P(n: int, line: str) -> str:
    return f"permitted by line {n}: {line}"


def D(n: int, line: str) -> str:
    return f"denied by line {n}: {line}"


IMPLICIT = "denied: implicit deny"

A1_LINES = ["20 permit tcp 192.0.2.0/24 198.51.100.10/32 eq www",
            "30 permit tcp 192.0.2.0 0.0.0.255 host 198.51.100.11 eq 443", "40 permit udp any any eq domain",
            "50 deny icmp any any echo", "60 permit ip 203.0.113.0/25 any", "70 deny ip any any log"]
G1_LINES = ["10 permit tcp any addrgroup SRV portgroup WEB", "20 permit udp addrgroup SRV portgroup NOT22 any",
            "30 deny ip any any"]
V1_LINES = ["10 permit tcp 2001:db8:a::/48 any eq 22", "20 permit icmp any any nd-na",
            "30 permit udp any addrgroup SRV6 eq domain", "40 deny ipv6 2001:db8:dead::/48 any"]

CASES: list[tuple[str, str, str]] = [
    # FX-N1, list A1
    ("C1", ask(N1, "A1", "192.0.2.5", "198.51.100.10", "tcp", 80), P(1, A1_LINES[0])),
    ("C2", ask(N1, "A1", "192.0.2.5", "198.51.100.10", "tcp", 81), D(6, A1_LINES[5])),
    ("C3", ask(N1, "A1", "192.0.2.5", "198.51.100.11", "tcp", 443), P(2, A1_LINES[1])),
    ("C4", ask(N1, "A1", "192.0.2.5", "198.51.100.11", "tcp"), m("M-BYPORT", line=A1_LINES[1], name="A1", which="port")),
    ("C5", ask(N1, "A1", "192.0.2.5", "198.51.100.10"), m("M-ONLY", line=A1_LINES[0], name="A1", proto="tcp")),
    ("C6", ask(N1, "A1", "203.0.113.5", "198.51.100.99", "udp", 53), P(3, A1_LINES[2])),
    ("C7", ask(N1, "A1", "203.0.113.5", "198.51.100.99", "udp"), m("M-BYPORT", line=A1_LINES[2], name="A1",
                                                                    which="port")),
    ("C8", ask(N1, "A1", "203.0.113.5", "198.51.100.99", "icmp"), m("M-ICMP", line=A1_LINES[3], name="A1",
                                                                     kind="echo")),
    ("C9", ask(N1, "A1", "203.0.113.5", "198.51.100.99"), m("M-ONLY", line=A1_LINES[2], name="A1", proto="udp")),
    ("C10", ask(N1, "A1", "203.0.113.200", "198.51.100.99", "tcp", 22), D(6, A1_LINES[5])),
    ("C11", ask(N1, "A1", "203.0.113.5", "198.51.100.99", "tcp", 22), P(5, A1_LINES[4])),
    ("C12", ask(N1, "A1", "2001:db8::1", "2001:db8::2"), m("N-V4ASK", name="A1")),
    ("C13", ask(N1, "A1", proto="gre"), m("R1", protocol="gre")),
    ("C14", ask(N1, "A1", proto="tcp", port=70000), m("R4", p=70000)),
    ("C15", ask(N1, "A1", port=80), m("R5")),
    ("C16", ask(N1, "A1", "192.0.2.5", "198.51.100.10", "tcp", 80, 5000), P(1, A1_LINES[0])),
    # FX-N1, list G1
    ("C17", ask(N1, "G1", "192.0.2.5", "198.51.100.10", "tcp", 443), P(1, G1_LINES[0])),
    ("C18", ask(N1, "G1", "192.0.2.5", "198.51.100.20", "tcp", 8085), P(1, G1_LINES[0])),
    ("C19", ask(N1, "G1", "192.0.2.5", "198.51.100.32", "tcp", 80), D(3, G1_LINES[2])),
    ("C20", ask(N1, "G1", "192.0.2.5", "203.0.113.9", "tcp", 8091), D(3, G1_LINES[2])),
    ("C21", ask(N1, "G1", "198.51.100.10", "192.0.2.5", "udp", 53, 22), D(3, G1_LINES[2])),
    ("C22", ask(N1, "G1", "198.51.100.10", "192.0.2.5", "udp", 53, 23), P(2, G1_LINES[1])),
    ("C23", ask(N1, "G1", "198.51.100.10", "192.0.2.5", "udp", 53), m("M-BYPORT", line=G1_LINES[1], name="G1",
                                                                       which="src_port")),
    ("C24", ask(N1, "G1", "192.0.2.5", "198.51.100.10"), m("M-ONLY", line=G1_LINES[0], name="G1", proto="tcp")),
    ("C25", ask(N1, "G1", "192.0.2.5", "198.51.100.10", "tcp"), m("M-BYPORT", line=G1_LINES[0], name="G1",
                                                                   which="port")),
    # wildcards and prefixes
    ("C26", ask(N1, "W1", "192.0.2.48"), P(1, "10 permit ip 192.0.2.0 0.0.0.240 any")),
    ("C27", ask(N1, "W1", "192.0.2.49"), D(2, "20 deny ip any any")),
    ("C28", ask(N1, "W1", "192.0.2.0"), P(1, "10 permit ip 192.0.2.0 0.0.0.240 any")),
    ("C29", ask(N1, "W1", "198.51.100.0"), D(2, "20 deny ip any any")),
    ("C30", ask(N1, "ODD1", "192.0.2.160", "203.0.113.1"), P(1, "10 permit ip addrgroup ODD any")),
    ("C31", ask(N1, "ODD1", "192.0.2.164", "203.0.113.1"), IMPLICIT),
    ("C32", ask(N1, "B1"), m("N-PREFIX-BITS", word="192.0.2.5/24", line="10 permit ip 192.0.2.5/24 any")),
    ("C33", ask(N1, "B1", "203.0.113.1"), m("N-PREFIX-BITS", word="192.0.2.5/24", line="10 permit ip 192.0.2.5/24 any")),
    ("C132", ask(N1, "W2"), m("N-WILD-BITS", word="192.0.2.77 0.0.0.255", line="10 permit ip 192.0.2.77 0.0.0.255 any")),
    ("C155", ask(N1, "WB1", proto="tcp", port=80), m("N-MEMBER-WILD-BITS", member="10 192.0.2.16 0.0.0.240", G="WBITS",
                                                     line="10 permit ip addrgroup WBITS any")),
    # options, names, order, empty, fragments
    ("C34", ask(N1, "N1", "192.0.2.5", "198.51.100.20", "tcp", 22),
     m("N-NOTSURE", line="10 permit tcp any host 198.51.100.20 eq 22 established", name="N1", word="established")),
    ("C35", ask(N1, "N1", "192.0.2.5", "198.51.100.20", "tcp", 23), D(2, "20 deny tcp any host 198.51.100.20")),
    ("C36", ask(N1, "N1", "192.0.2.5", "198.51.100.21", "tcp", 22),
     m("N-NOTSURE", line="30 permit ip any any time-range WORK", name="N1", word="time-range")),
    ("C37", ask(N1, "N1", "192.0.2.5", "198.51.100.21"),
     m("N-NOTSURE", line="30 permit ip any any time-range WORK", name="N1", word="time-range")),
    ("C38", ask(N1, "N1", "192.0.2.5", "198.51.100.20"),
     m("M-ONLY", line="10 permit tcp any host 198.51.100.20 eq 22 established", name="N1", proto="tcp")),
    ("C39", ask(N1, "P1", proto="tcp", port=25), m("N-PORTNAME-DOUBT", word="pop3", line="10 permit tcp any any eq pop3")),
    ("C40", ask(N1, "P1", proto="udp", port=25), m("N-PORTNAME-DOUBT", word="pop3", line="10 permit tcp any any eq pop3")),
    ("C41", ask(N1, "O1"), m("N-SEQ-ORDER", name="O1", above="20 permit ip any any", a=20, line="10 deny ip any any", b=10)),
    ("C42", made(N1, "E1"), "Acl(E1, nxos, 0 lines) []"),
    ("C43", ask(N1, "E1"), m("N-EMPTY", name="E1")),
    ("C44", ask(N1, "F1", "192.0.2.5", "198.51.100.30", "tcp", 80), P(2, "10 permit tcp any host 198.51.100.30 eq 80")),
    ("C45", ask(N1, "F1", "192.0.2.5", "198.51.100.31", "tcp", 80), IMPLICIT),
    # X1
    ("C46", ask(N1, "X1"), m("M-ONLY", line="10 permit gre any any", name="X1", proto="gre")),
    ("C47", ask(N1, "X1", "192.0.2.5", "198.51.100.40", "tcp", 443), P(3, "30 permit 6 any host 198.51.100.40")),
    ("C48", ask(N1, "X1", "192.0.2.5", "198.51.100.41", "tcp", 1005), P(4, "40 permit tcp any any range 1000 1010")),
    ("C49", ask(N1, "X1", "192.0.2.5", "198.51.100.41", "tcp", 2000, 2000), IMPLICIT),
    ("C50", ask(N1, "X1", "192.0.2.5", "198.51.100.41", "tcp", 80, 2000), P(5, "50 permit tcp any gt 1023 any lt 1024")),
    ("C51", ask(N1, "X1", "192.0.2.5", "198.51.100.41", "tcp", 80),
     m("M-BYPORT", line="50 permit tcp any gt 1023 any lt 1024", name="X1", which="src_port")),
    ("C52", ask(N1, "X1", "192.0.2.5", "198.51.100.41", "udp", 53), IMPLICIT),
    ("C53", ask(N1, "X1", "192.0.2.5", "198.51.100.41", "udp", 54), P(6, "60 permit udp any any neq 53")),
    ("C54", ask(N1, "X1", "192.0.2.5", "198.51.100.41", "icmp"), IMPLICIT),
    # refusals of forms and groups
    ("C55", ask(N1, "U1", proto="tcp", port=25), m("M-WORD", word="vlan", line="10 permit ip any any vlan 10")),
    ("C56", ask(N1, "D1", proto="tcp", port=25), m("N-GROUPTWICE", G="TWIN", kinds="ip address, ip port",
                                                   line="10 permit tcp any addrgroup TWIN")),
    ("C57", ask(N1, "K1", proto="tcp", port=25), m("N-GROUPKIND", G="WEB", kind="ip port", need="ip address",
                                                   line="10 permit ip addrgroup WEB any")),
    ("C58", ask(N1, "Z1", proto="tcp", port=25), m("N-GROUPEMPTY", G="NONE", line="10 permit tcp any addrgroup NONE")),
    ("C59", ask(N1, "M1", proto="tcp", port=25), m("N-MEMBER", member="10 host server-a", G="NAMED",
                                                   line="10 permit ip addrgroup NAMED any")),
    ("C60", ask(N1, "Q1", proto="tcp", port=25), m("N-MEMBER-BITS", member="10 198.51.100.5/24", G="BITS",
                                                   line="10 permit ip addrgroup BITS any")),
    ("C61", ask(N1, "R1", proto="tcp", port=25), m("N-MEMBER", member="10 range 90 80", G="BACK",
                                                   line="10 permit tcp any any portgroup BACK")),
    ("C62", ask(N1, "S1", proto="tcp", port=25), m("N-MEMBER", member="10 eq www", G="PNAME",
                                                   line="10 permit tcp any any portgroup PNAME")),
    ("C63", ask(N1, "V6IN4", proto="tcp", port=25), m("M-ADDR", word="2001:db8:1::1/64",
                                                      line="10 permit ip any 2001:db8:1::1/64 log")),
    ("C64", ask(N1, "LOGTAG", proto="tcp", port=25), m("M-WORD", word="extra", line="10 permit ip any any log extra")),
    ("C65", ask(N1, "PROTO0", proto="tcp", port=25), m("M-PROTO", word="0", line="10 permit 0 any any")),
    ("C66", ask(N1, "NOGRP", proto="tcp", port=25), m("N-NOGROUP", G="MISSING", line="10 permit ip addrgroup MISSING any")),
    ("C67", ask(N1, "IPPORT", proto="tcp", port=25), m("M-WORD", word="eq", line="10 permit ip any any eq 80")),
    ("C68", ask(Acl("G1", "nxos", list(G1_LINES)), "G1", "192.0.2.5", "198.51.100.10", "tcp", 443),
     m("N-NOGROUP", G="SRV", line=G1_LINES[0])),
    ("C209", ask(N1, "ZP1", proto="tcp", port=80), m("N-MEMBER", member="10 eq 080", G="ZPORT",
                                                     line="10 permit tcp any any portgroup ZPORT")),
    ("C212", ask(N1, "TW1"), m("N-GROUPTWICE", G="TWO", kinds="ip address, ip address",
                               line="10 permit ip addrgroup TWO any")),
    ("C217", ask(N1, "CASE1"), m("N-NOGROUP", G="srv", line="10 permit ip addrgroup srv any")),
    ("C218", ask(N1, "RL1"), m("N-NOGROUP", G="RELAY", line="10 permit ip addrgroup RELAY any")),
    # FX-N2, IPv6
    ("C69", ask6(N2, "V1", "2001:db8:a::1", "2001:db8:1::1", "tcp", 22), P(1, V1_LINES[0])),
    ("C70", ask6(N2, "V1", "2001:db8:b::1", "2001:db8:1::1", "tcp", 22), IMPLICIT),
    ("C71", ask6(N2, "V1", "2001:db8:b::1", "2001:db8:2::5", "udp", 53), P(3, V1_LINES[2])),
    ("C72", ask6(N2, "V1", "2001:db8:b::1", "2001:db8:3::5", "udp", 53), IMPLICIT),
    ("C73", ask6(N2, "V1", "2001:db8:b::1", "2001:db8:3::5", "icmp"), m("M-ICMP", line=V1_LINES[1], name="V1",
                                                                         kind="nd-na")),
    ("C74", ask6(N2, "V1", "2001:db8:dead::1", "2001:db8:3::5"), m("M-ONLY", line=V1_LINES[1], name="V1", proto="icmp")),
    ("C75", ask6(N2, "V1", "2001:db8:dead::1", "2001:db8:3::5", "tcp", 80), D(4, V1_LINES[3])),
    ("C76", ask(N2, "V1", "192.0.2.1", "198.51.100.1"), m("M-V6ASK", name="V1")),
    ("C77", ask(N2, "V1", "fe80::1%eth0", "2001:db8::1"), m("Z", ip="fe80::1%eth0")),
    ("C78", ask6(N2, "V2", "2001:db8:b::1", "2001:db8:1::1", "icmp"), m("N-END6", name="V2", tail=TAIL_ICMP)),
    ("C79", ask6(N2, "V2", "2001:db8:b::1", "2001:db8:1::1"), m("N-END6", name="V2", tail=TAIL_IP)),
    ("C80", ask6(N2, "V2", "2001:db8:b::1", "2001:db8:1::1", "udp", 53), IMPLICIT),
    ("C81", ask6(N2, "V3", proto="tcp", port=80), m("N-EXTHDR-LIST", name="V3", line="extension-header deny-all")),
    ("C82", ask6(N2, "V4", proto="tcp", port=80), m("N-EXTHDR-PROTO", line="10 permit ahp any any", name="V4",
                                                   word="ahp")),
    ("C83", ask6(N2, "V5", "2001:db8::abcd", "2001:db8:1::1", "tcp", 80), P(1, "10 permit ipv6 2001:db8:: ::ffff any")),
    ("C84", ask6(N2, "V5", "2001:db8::1:0", "2001:db8:1::1", "tcp", 80), D(2, "20 deny ipv6 any any")),
    ("C85", ask6(N2, "V6", proto="tcp", port=2905), IMPLICIT),
    ("C86", ask6(N2, "V6"), m("M-ONLY", line="10 permit sctp any any eq 2905", name="V6", proto="sctp")),
    ("C87", ask6(N2, "V7", proto="tcp", port=80), m("N-NOTSURE", line="10 permit ipv6 any any flow-label 5", name="V7",
                                                   word="flow-label")),
    ("C88", ask6(N2, "V8", proto="tcp", port=80), m("N-GROUPKIND", G="SRV4", kind="ip address", need="ipv6 address",
                                                   line="10 permit ipv6 addrgroup SRV4 any")),
    ("C89", ask6(N2, "V9", proto="tcp", port=80), m("N-PREFIX-BITS", word="2001:db8::1/64",
                                                   line="10 permit ipv6 2001:db8::1/64 any")),
    ("C90", ask6(N2, "V10", proto="icmp"), m("N-ND6", line="10 permit 58 any any", name="V10", tail=TAIL_ICMP)),
    ("C91", ask6(N2, "V10", proto="tcp", port=80), IMPLICIT),
    ("C131", ask6(N2, "V11", proto="tcp", port=80), m("M-WORD", word="echo", line="10 permit icmp any any echo")),
    ("C133", ask6(N2, "ND1", proto="icmp"), m("N-ND6", line="10 deny ipv6 any any", name="ND1", tail=TAIL_ICMP)),
    ("C134", ask6(N2, "ND1"), m("N-ND6", line="10 deny ipv6 any any", name="ND1", tail=TAIL_IP)),
    ("C135", ask6(N2, "ND1", proto="tcp", port=80), D(1, "10 deny ipv6 any any")),
    ("C136", ask6(N2, "ND2", proto="icmp"), m("N-ND6", line="10 permit icmp any any", name="ND2", tail=TAIL_ICMP)),
    ("C137", ask6(N2, "ND2"), m("M-ONLY", line="10 permit icmp any any", name="ND2", proto="icmp")),
    ("C138", ask6(N2, "ND2", proto="udp", port=53), IMPLICIT),
    ("C154", ask6(N2, "V12", proto="tcp", port=80), m("N-WILD-BITS", word="2001:db8::1 ::ffff",
                                                     line="10 permit ipv6 2001:db8::1 ::ffff any")),
    ("C219", ask6(N2, "V5", "2001:db8:1::abcd", "2001:db8:1::1", "tcp", 80), D(2, "20 deny ipv6 any any")),
    # FX-N3 and FX-N4
    ("C92", made(N3, "DUP"), m("N-BOTH", dev="nx3", name="DUP")),
    ("C93", made(N3, "ONE"), m("N-ONELINE", name="ONE", word="permit")),
    ("C94", made(N3, "OLD"), m("N-IOS-ON-NX", name="OLD", kind="extended", dev="nx3")),
    ("C95", made(N3, "SPLIT"), "Acl(SPLIT, nxos, 2 lines) ['10 permit ip 192.0.2.0/24 any', '20 deny ip any any']"),
    ("C96", made(N3, "NOPE"), m("N-NOTFOUND", name="NOPE", dev="nx3", names="DUP, SPLIT")),
    ("C97", made(N3, "MAC1"), m("N-NOTFOUND", name="MAC1", dev="nx3", names="DUP, SPLIT")),
    ("C98", made(N3, "dup"), m("N-NOTFOUND", name="dup", dev="nx3", names="DUP, SPLIT")),
    ("C99", made(N1, "A1"), f"Acl(A1, nxos, 6 lines) {A1_LINES}"),
    ("C100", made(N2, "V1"), f"Acl(V1, nxos-ipv6, 4 lines) {V1_LINES}"),
    ("C157-acl", made(N4, "HB"), "Acl(HB, nxos, 4 lines) ['10 permit ip any host 198.51.100.1', '20 remark x', "
                                 "'permit ip any any', '25 deny ip any any']"),
    ("C157", ask(N4, "HB", "192.0.2.5", "198.51.100.9"), m("N-SEQ-GUESS", line="permit ip any any", name="HB")),
    ("C161", made(N3, "match-local-traffic"), m("N-NOTFOUND", name="match-local-traffic", dev="nx3", names="DUP, SPLIT")),
    ("C162", made(N4, "match-local-traffic"), m("N-MLT", head="ip access-list match-local-traffic")),
    ("C163", made(N4, "NOPE"), m("N-NOTFOUND", name="NOPE", dev="nx4", names="A, HB")),
    ("C164", made(N3, "NEST"), m("N-NOTFOUND", name="NEST", dev="nx3", names="DUP, SPLIT")),
    ("C165", made(N3, "CL"), m("N-HEAD", head="ip access-list CL client a b", name="CL")),
    ("C202", made(N4, "A"), "Acl(A, nxos, 1 lines) ['10 permit ip any any']"),
    ("C211", made(N3, "OLD2"), m("N-IOS-ON-NX", name="OLD2", kind="standard", dev="nx3")),
    ("C220", made(N3, "T"), m("M-ASA-ON-NX", name="T", kind="extended", dev="nx3")),
    ("C221", made(N3, "101"), m("N-IOSNUM-ON-NX", name="101", word="permit", dev="nx3")),
    # platforms and the IOS hint
    ("C101", made(cfg("x\n", "aireos", "fw1"), "X"), m("M-PLATFORM", platform="aireos", dev="fw1")),
    ("C102", made(cfg("x\n", "netmiko:hp_procurve", "fw1"), "X"),
     m("M-PLATFORM", platform="netmiko:hp_procurve", dev="fw1") + NETMIKO_TAIL),
    ("C104", made(cfg(FX_I, "ios", "sample-sw1"), "ACL-WEB"),
     m("N-NX-ON-IOS", name="ACL-WEB", dev="sample-sw1", platform="ios")),
    ("C105", made(cfg(FX_I, "iosxe", "sample-sw1"), "ACL-GRP"),
     m("N-NX-ON-IOS", name="ACL-GRP", dev="sample-sw1", platform="iosxe")),
    ("C106", made(cfg(FX_I, "ios", "sample-sw1"), "EMPTY"),
     "ValueError: There is no access list 'EMPTY' in the configuration of sample-sw1. Lists found: none."),
    ("C107", made(cfg(FX_I, "ios", "sample-sw1"), "V6-MGMT"),
     "Acl(V6-MGMT, ipv6, 3 lines) ['statistics per-entry', '10 permit tcp 2001:db8::/32 any eq 22', "
     "'20 deny ipv6 any any']"),
    ("C108", made(cfg(FX_I, "ios", "sample-sw1"), "MDS-LIST"),
     "ValueError: There is no access list 'MDS-LIST' in the configuration of sample-sw1. Lists found: none."),
    ("C222", made(cfg("hostname r1\nip access-list standard\n  10 permit ip any any\n", "ios", "r1"), "standard"),
     "ValueError: There is no access list 'standard' in the configuration of r1. Lists found: none."),
    ("C223", made(cfg("hostname r1\nip access-list 10\n  10 permit ip any any\n", "ios", "r1"), "10"),
     m("N-NX-ON-IOS", name="10", dev="r1", platform="ios")),
    # hand-built
    ("C109", ask(H("nxos", "permit ip 192.0.2.0/24 any")), P(1, "permit ip 192.0.2.0/24 any")),
    ("C110", ask(H("nxos", "10 remark x", "20 permit ip any any")), P(2, "20 permit ip any any")),
    ("C111", ask(H("nxos", "permit ip any any", "5 deny ip any any")),
     m("N-SEQ-ORDER", name="H", above="permit ip any any", a=10, line="5 deny ip any any", b=5)),
    ("C112", ask(H("nxos", "0 permit ip any any")), m("N-SEQ-BAD", word="0", line="0 permit ip any any")),
    ("C113", ask(H("nxos", "4294967296 permit ip any any")),
     m("N-SEQ-BAD", word="4294967296", line="4294967296 permit ip any any")),
    ("C114", ask(H("nxos-ipv6", "permit ipv6 any any")), m("M-V6ASK", name="H")),
    ("C116", ask(H("extended", "10 permit ip 192.0.2.0/24 any")), m("M-LINE", line="10 permit ip 192.0.2.0/24 any")),
    ("C117", ask(H("nxos", "permit tcp any any eq gopher"), proto="tcp", port=70),
     m("N-PORTNAME-DOUBT", word="gopher", line="permit tcp any any eq gopher")),
    ("C118", ask(H("nxos", "permit udp any any eq bgp"), proto="udp", port=179),
     m("M-PORT", word="bgp", line="permit udp any any eq bgp")),
    ("C119", ask(H("nxos", "permit tcp any any eq 80 443"), proto="tcp", port=80),
     m("M-WORD", word="443", line="permit tcp any any eq 80 443")),
    ("C120", ask(H("nxos", "permit tcp any any range 90 80"), proto="tcp", port=85),
     m("M-PORT", word="range 90 80", line="permit tcp any any range 90 80")),
    ("C121", ask(H("nxos", "permit tcp 192.0.2.0 0.0.0.255"), proto="tcp", port=80),
     m("M-SHORT", line="permit tcp 192.0.2.0 0.0.0.255")),
    ("C122", ask(H("nxos", "permit tcp any any eq 22 log"), proto="tcp", port=22), P(1, "permit tcp any any eq 22 log")),
    ("C123", ask(H("nxos", "permit icmp any any 8 0"), proto="icmp"),
     m("M-ICMP", line="permit icmp any any 8 0", name="H", kind="8")),
    ("C124", ask(H("nxos", "permit icmp any any 256"), proto="icmp"),
     m("M-WORD", word="256", line="permit icmp any any 256")),
    ("C125", ask(H("nxos", "permit ip any any all")), m("N-NOTSURE", line="permit ip any any all", name="H", word="all")),
    ("C126", ask(H("nxos", "permit tcp any any portgroup P"), proto="tcp", port=80),
     m("N-NOGROUP", G="P", line="permit tcp any any portgroup P")),
    ("C127", ask(H("nxos", "permit ip any portgroup P any")),
     m("M-ADDR", word="portgroup", line="permit ip any portgroup P any")),
    ("C128", ask(H("nxos", "permit udp any any eq tacacs"), proto="udp", port=49), P(1, "permit udp any any eq tacacs")),
    ("C129", ask(H("nxos", "permit tcp any any eq netbios-ss"), proto="tcp", port=139),
     m("M-PORT", word="netbios-ss", line="permit tcp any any eq netbios-ss")),
    ("C130", ask(H("nxos", "permit tcp any any eq ssh"), proto="tcp", port=22),
     m("M-PORT", word="ssh", line="permit tcp any any eq ssh")),
    ("C139", ask(H("nxos", "permit 47 any any")), m("M-ONLY", line="permit 47 any any", name="H", proto="47")),
    ("C140", ask(H("nxos", "permit 47 any any"), proto="tcp", port=80), IMPLICIT),
    ("C141", ask(H("nxos", "permit 6 any any")), m("M-ONLY", line="permit 6 any any", name="H", proto="6")),
    ("C142", ask(H("nxos", "permit 6 any any"), proto="tcp", port=80), P(1, "permit 6 any any")),
    ("C143", ask(H("nxos", "permit 6 any any eq 80"), proto="tcp", port=80),
     m("M-WORD", word="eq", line="permit 6 any any eq 80")),
    ("C144", ask(H("nxos", "permit 6 any eq 80 any"), proto="tcp", port=80),
     m("M-WORD", word="eq", line="permit 6 any eq 80 any")),
    ("C145", ask(H("nxos", "permit 1 any any echo"), proto="icmp"), m("M-WORD", word="echo", line="permit 1 any any echo")),
    ("C146", ask(H("nxos", "permit 6 any any established"), proto="tcp", port=80),
     m("M-WORD", word="established", line="permit 6 any any established")),
    ("C147", ask(H("nxos", "permit 58 any any"), proto="icmp"), IMPLICIT),
    ("C148", ask6(H("nxos-ipv6", "permit 1 any any"), proto="icmp"), m("N-END6", name="H", tail=TAIL_ICMP)),
    ("C149", ask(H("nxos", "permit 06 any any")), m("M-PROTO", word="06", line="permit 06 any any")),
    ("C150", ask(H("nxos", "permit 256 any any")), m("M-PROTO", word="256", line="permit 256 any any")),
    ("C151", ask6(H("nxos-ipv6", "permit 6 any any"), proto="tcp", port=80), P(1, "permit 6 any any")),
    ("C152", ask(H("nxos", "permit 17 any any dscp af11"), proto="udp", port=53),
     m("N-NOTSURE", line="permit 17 any any dscp af11", name="H", word="dscp")),
    ("C153", ask6(H("nxos-ipv6", "permit 51 any any"), proto="tcp", port=80),
     m("N-EXTHDR-PROTO", line="permit 51 any any", name="H", word="51")),
    ("C156", ask(H("nxos", "10 permit ip any host 198.51.100.1", "20 remark x", "permit ip any any", "25 deny ip any any"),
                 dst="198.51.100.9"), m("N-SEQ-GUESS", line="permit ip any any", name="H")),
    ("C158", ask(H("nxos", "remark x", "permit ip any any")), P(2, "permit ip any any")),
    ("C224", ask(H("nxos", "10 permit ip any host 198.51.100.1", "remark x", "permit ip any any", "25 deny ip any any"),
                 dst="198.51.100.9"), m("N-SEQ-GUESS", line="permit ip any any", name="H")),
    ("C225", ask(H("nxos", "10 permit ip any host 198.51.100.1", "remark x", "permit ip any any"), dst="198.51.100.9"),
     P(3, "permit ip any any")),
    ("C159", ask(H("nxos", "0 remark x", "permit ip any any")), m("N-SEQ-BAD", word="0", line="0 remark x")),
    ("C160", ask(H("nxos", "010 remark x", "20 permit ip any any")), m("N-SEQ-BAD", word="010", line="010 remark x")),
    ("C166", ask(H("nxos", "permit ip any any dscp af11")),
     m("N-NOTSURE", line="permit ip any any dscp af11", name="H", word="dscp")),
    ("C167", ask(H("nxos", "permit ip any host 198.51.100.99 dscp af11")), IMPLICIT),
    ("C168", ask(H("nxos", "permit ip any any precedence critical")),
     m("N-NOTSURE", line="permit ip any any precedence critical", name="H", word="precedence")),
    ("C169", ask(H("nxos", "permit ip any host 198.51.100.99 precedence critical")), IMPLICIT),
    ("C170", ask(H("nxos", "permit ip any any fragments")),
     m("N-NOTSURE", line="permit ip any any fragments", name="H", word="fragments")),
    ("C171", ask(H("nxos", "permit ip any host 198.51.100.99 fragments")), IMPLICIT),
    ("C172", ask(H("nxos", "permit ip any any packet-length eq 100")),
     m("N-NOTSURE", line="permit ip any any packet-length eq 100", name="H", word="packet-length")),
    ("C173", ask(H("nxos", "permit ip any any packet-length range 100 200")),
     m("N-NOTSURE", line="permit ip any any packet-length range 100 200", name="H", word="packet-length")),
    ("C174", ask(H("nxos", "permit ip any host 198.51.100.99 packet-length range 100 200")), IMPLICIT),
    ("C175", ask(H("nxos", "permit ip any any udf U 0x1 0xff")),
     m("N-NOTSURE", line="permit ip any any udf U 0x1 0xff", name="H", word="udf")),
    ("C176", ask(H("nxos", "permit tcp any any http-method get tcp-option-length 4 redirect eth1"), proto="tcp", port=80),
     m("N-NOTSURE", line="permit tcp any any http-method get tcp-option-length 4 redirect eth1", name="H",
       word="http-method")),
    ("C177", ask(H("nxos", "permit tcp any host 198.51.100.99 http-method get tcp-option-length 4 redirect eth1"),
                 proto="tcp", port=80), IMPLICIT),
    ("C178", ask(H("nxos", "permit ip any any route-tag default-route")),
     m("N-NOTSURE", line="permit ip any any route-tag default-route", name="H", word="route-tag")),
    ("C179", ask(H("nxos", "permit tcp any any syn"), proto="tcp", port=80),
     m("N-NOTSURE", line="permit tcp any any syn", name="H", word="syn")),
    ("C180", ask(H("nxos", "permit tcp any host 198.51.100.99 syn"), proto="tcp", port=80), IMPLICIT),
    ("C181", ask(H("nxos", "permit tcp any any eq 80 dscp af11 established"), proto="tcp", port=80),
     m("N-NOTSURE", line="permit tcp any any eq 80 dscp af11 established", name="H", word="dscp")),
    ("C182", ask(H("nxos", "permit ip any any log time-range WORK")),
     m("N-NOTSURE", line="permit ip any any log time-range WORK", name="H", word="time-range")),
    ("C183", ask(H("nxos", "permit ip any any redirect eth1")),
     m("M-WORD", word="redirect", line="permit ip any any redirect eth1")),
    ("C184", ask(H("nxos", "permit tcp any any tcp-option-length 4"), proto="tcp", port=80),
     m("M-WORD", word="tcp-option-length", line="permit tcp any any tcp-option-length 4")),
    ("C185", ask(H("nxos", "permit udp any any established"), proto="udp", port=53),
     m("M-WORD", word="established", line="permit udp any any established")),
    ("C186", ask(H("nxos", "permit udp any any syn"), proto="udp", port=53),
     m("M-WORD", word="syn", line="permit udp any any syn")),
    ("C187", ask6(H("nxos-ipv6", "permit ipv6 any any precedence critical"), proto="tcp", port=80),
     m("M-WORD", word="precedence", line="permit ipv6 any any precedence critical")),
    ("C188", ask(H("nxos", "permit udp any any http-method get"), proto="udp", port=53),
     m("M-WORD", word="http-method", line="permit udp any any http-method get")),
    ("C189", ask(H("nxos", "permit tcp any any eq 80 fragments"), proto="tcp", port=80),
     m("M-WORD", word="fragments", line="permit tcp any any eq 80 fragments")),
    ("C190", ask(H("nxos", "permit tcp any any capture session 1"), proto="tcp", port=80),
     m("M-WORD", word="capture", line="permit tcp any any capture session 1")),
    ("C191", ask(H("nxos", "permit tcp any any tcp-flags-mask 2"), proto="tcp", port=80),
     m("M-WORD", word="tcp-flags-mask", line="permit tcp any any tcp-flags-mask 2")),
    ("C192", ask(H("nxos", "permit udp any any udf U 0x1 0xff"), proto="udp", port=53),
     m("M-WORD", word="udf", line="permit udp any any udf U 0x1 0xff")),
    ("C193", ask(H("nxos", "permit ip any any dscp")), m("M-SHORT", line="permit ip any any dscp")),
    ("C194", ask(H("nxos", "permit ip any any packet-length range 100")),
     m("M-SHORT", line="permit ip any any packet-length range 100")),
    ("C195", ask(H("nxos", "permit ip any any flow-label 5")),
     m("M-WORD", word="flow-label", line="permit ip any any flow-label 5")),
    ("C196", ask(H("nxos", "permit udp any host 198.51.100.99 established"), proto="udp", port=53),
     m("M-WORD", word="established", line="permit udp any host 198.51.100.99 established")),
    ("C197", ask(H("nxos", "permit udp any any eq pop3"), proto="udp", port=110),
     m("N-PORTNAME-DOUBT", word="pop3", line="permit udp any any eq pop3")),
    ("C198", ask6(H("nxos-ipv6", "permit sctp any any eq gopher"), proto="tcp", port=70),
     m("N-PORTNAME-DOUBT", word="gopher", line="permit sctp any any eq gopher")),
    ("C199", ask6(H("nxos-ipv6", "20 permit ipv6 any any", "10 deny ipv6 any any", "extension-header deny-all"),
                  proto="tcp", port=80),
     m("N-SEQ-ORDER", name="H", above="20 permit ipv6 any any", a=20, line="10 deny ipv6 any any", b=10)),
    ("C200", ask6(H("nxos-ipv6", "extension-header deny-all", "20 permit ipv6 any any", "10 deny ipv6 any any"),
                  proto="tcp", port=80), m("N-EXTHDR-LIST", name="H", line="extension-header deny-all")),
    ("C201", ask(H("nxos", "permit igmp any any host-query"), proto="tcp", port=80), IMPLICIT),
    ("C203", ask(H("nxos", "statistics  per-entry", "permit ip any any")), P(2, "permit ip any any")),
    ("C204", ask(H("nxos", "permit tcp any any eq 080"), proto="tcp", port=80),
     m("M-PORT", word="080", line="permit tcp any any eq 080")),
    ("C205", ask(H("nxos", "permit ip 192.0.2.0/024 any")), m("M-ADDR", word="192.0.2.0/024",
                                                              line="permit ip 192.0.2.0/024 any")),
    ("C206", ask(H("nxos", "permit ip 192.0.2.0/33 any")), m("M-ADDR", word="192.0.2.0/33",
                                                             line="permit ip 192.0.2.0/33 any")),
    ("C207", ask(H("nxos", "permit icmp any any 08"), proto="icmp"), m("M-WORD", word="08", line="permit icmp any any 08")),
    ("C208", ask(H("nxos", "010 permit ip any any")), m("N-SEQ-BAD", word="010", line="010 permit ip any any")),
    ("C210", ask(H("nxos", "permit tcp any any eq \u0662\u0662"), proto="tcp", port=22),
     m("M-PORT", word="\u0662\u0662", line="permit tcp any any eq \u0662\u0662")),
    ("C213", ask(H("nxos", "permit ip host 192.0.2.300 any")), m("M-ADDR", word="192.0.2.300",
                                                                 line="permit ip host 192.0.2.300 any")),
    ("C214", ask(H("nxos", "permit igmp any any host-query")),
     m("M-ONLY", line="permit igmp any any host-query", name="H", proto="igmp")),
    ("C215", ask(H("nxos", "permit ip any any"), dst="2001:db8::1"), m("N-V4ASK", name="H")),
    ("C216", ask(H("nxos-ipv6", "permit ipv6 any any"), "H", "2001:db8::1", "192.0.2.5"), m("M-V6ASK", name="H")),
    # rows of 18.4: the hand-built rows of 2.2, the K rows of 2.1, the ASA text read as nxos
    ("G-HB-nxos-1", ask(H("nxos", "permit ip 192.0.2.0 0.0.0.255 any")), P(1, "permit ip 192.0.2.0 0.0.0.255 any")),
    ("G-HB-nxos-2", ask(H("nxos", "permit 6 any any"), proto="tcp", port=80), P(1, "permit 6 any any")),
    ("G-HB-nxos-4", ask(H("nxos", "10 permit ip any any")), P(1, "10 permit ip any any")),
    ("G-HB-nxos-ipv6-1", ask(H("nxos-ipv6", "permit ip 192.0.2.0 0.0.0.255 any")), m("M-V6ASK", name="H")),
    ("G-K-nxos", ask(Acl("K", "nxos", ["10 permit ip 192.0.2.0/24 any"]), "K"), P(1, "10 permit ip 192.0.2.0/24 any")),
    ("G-K2-nxos", ask(Acl("K", "nxos", ["permit ip 192.0.2.0 0.0.0.255 any"]), "K"),
     P(1, "permit ip 192.0.2.0 0.0.0.255 any")),
    ("G-K3-nxos", ask(Acl("K", "nxos", ["permit ip any any"]), "K", "2001:db8::1", "2001:db8::2"), m("N-V4ASK", name="K")),
    ("G-K-nxos-ipv6", ask(Acl("K", "nxos-ipv6", ["10 permit ip 192.0.2.0/24 any"]), "K"), m("M-V6ASK", name="K")),
    ("G-K3-nxos-ipv6", ask(Acl("K", "nxos-ipv6", ["permit ip any any"]), "K", "2001:db8::1", "2001:db8::2"),
     m("M-PROTO", word="ip", line="permit ip any any")),
    ("G-K-nxos-ipv4", ask(Acl("K", "nxos-ipv4", ["10 permit ip 192.0.2.0/24 any"]), "K"),
     m("M-LINE", line="10 permit ip 192.0.2.0/24 any")),
    ("G-K2-nxos-ip", ask(Acl("K", "nxos-ip", ["permit ip 192.0.2.0 0.0.0.255 any"]), "K"),
     P(1, "permit ip 192.0.2.0 0.0.0.255 any")),
    ("G-K3-nxos-ip", ask(Acl("K", "nxos-ip", ["permit ip any any"]), "K", "2001:db8::1", "2001:db8::2"),
     "ValueError: The access-list test reads IPv4 lists only."),
    ("G-T71-nxos", made(cfg("access-list T extended permit ip any any\n", "nxos", "fw1"), "T"),
     m("M-ASA-ON-NX", name="T", kind="extended", dev="fw1")),
    ("G-HEAD-digits-iosxe", made(cfg("hostname r1\nip access-list 10\n  10 permit ip any any\n", "iosxe", "r1"), "10"),
     m("N-NX-ON-IOS", name="10", dev="r1", platform="iosxe")),
    ("G-HEAD-nested-ios", made(cfg("hostname r1\ninterface Vlan1\n ip access-list X\n  10 permit ip any any\n", "ios",
                                   "r1"), "X"),
     "ValueError: There is no access list 'X' in the configuration of r1. Lists found: none."),
    ("G-HEAD-mlt-ios", made(cfg("hostname r1\nip access-list match-local-traffic\n  10 permit ip any any\n", "ios",
                                "r1"), "match-local-traffic"),
     "ValueError: There is no access list 'match-local-traffic' in the configuration of r1. Lists found: none."),
    # guards of the build: numbers of thousands of digits, and the type of the refusal
    ("long-seq", ask(H("nxos", "9" * 5000 + " permit ip any any")),
     m("N-SEQ-BAD", word="9" * 5000, line="9" * 5000 + " permit ip any any")),
    ("long-remark-seq", ask(H("nxos", "9" * 5000 + " remark x", "permit ip any any")),
     m("N-SEQ-BAD", word="9" * 5000, line="9" * 5000 + " remark x")),
    ("long-port", ask(H("nxos", "permit tcp any any eq " + "9" * 5000), proto="tcp", port=80),
     m("M-PORT", word="9" * 5000, line="permit tcp any any eq " + "9" * 5000)),
    ("long-proto", ask(H("nxos", "permit " + "9" * 5000 + " any any")),
     m("M-PROTO", word="9" * 5000, line="permit " + "9" * 5000 + " any any")),
    ("long-len", ask(H("nxos", "permit ip 192.0.2.0/" + "9" * 5000 + " any")),
     m("M-ADDR", word="192.0.2.0/" + "9" * 5000, line="permit ip 192.0.2.0/" + "9" * 5000 + " any")),
    ("long-len6", ask6(H("nxos-ipv6", "permit tcp 2001:db8::/" + "9" * 5000 + " any"), proto="tcp", port=80),
     m("M-ADDR", word="2001:db8::/" + "9" * 5000, line="permit tcp 2001:db8::/" + "9" * 5000 + " any")),
    ("long-icmp", ask(H("nxos", "permit icmp any any " + "9" * 5000), proto="icmp"),
     m("M-WORD", word="9" * 5000, line="permit icmp any any " + "9" * 5000)),
    ("long-igmp", ask(H("nxos", "permit igmp any any " + "9" * 5000)),
     m("M-WORD", word="9" * 5000, line="permit igmp any any " + "9" * 5000)),
    ("igmp-16", ask(H("nxos", "permit igmp any any 16")), m("M-WORD", word="16", line="permit igmp any any 16")),
    ("icmp6-name-in-v4", ask(H("nxos", "permit icmp any any nd-na"), proto="icmp"),
     m("M-WORD", word="nd-na", line="permit icmp any any nd-na")),
    ("icmp6-word", ask6(H("nxos-ipv6", "permit icmp6 any any"), proto="tcp", port=80),
     m("M-PROTO", word="icmp6", line="permit icmp6 any any")),
    ("only-number", ask(H("nxos", "10")), m("M-LINE", line="10")),
    ("ext-in-v4", ask(H("nxos", "extension-header deny-all", "permit ip any any")),
     m("M-LINE", line="extension-header deny-all")),
    ("v6-wild-128", ask6(H("nxos-ipv6", "permit tcp 2001:db8:: ::ffff any"), "H", "2001:db9::1", "2001:db8::2", "tcp",
                         80), IMPLICIT),
    ("v4-noncontig", ask(H("nxos", "permit ip 192.0.0.0 0.0.255.0 any"), src="192.0.7.0"),
     P(1, "permit ip 192.0.0.0 0.0.255.0 any")),
    ("v4-noncontig-out", ask(H("nxos", "permit ip 192.0.0.0 0.0.255.0 any"), src="192.0.7.1"), IMPLICIT),
    # the code review of 2026-12-07 (DESIGN.md 90.54, "The code review")
    ("rv-empty-line-guess", ask(H("nxos", "10 permit ip any any", "remark x", "", "30 deny ip any any")),
     m("N-SEQ-GUESS", line="", name="H")),
    ("rv-nd6-after-out", ask6(H("nxos-ipv6", "10 deny ipv6 2001:db8:dead::/48 any", "20 permit ipv6 any any"),
                              proto="icmp"),
     m("N-ND6", line="20 permit ipv6 any any", name="H", tail=TAIL_ICMP)),
    ("rv-port-65536", ask(H("nxos", "permit tcp any any eq 65536"), proto="tcp", port=80),
     m("M-PORT", word="65536", line="permit tcp any any eq 65536")),
    ("rv-ios-standard", made(cfg("ip access-list standard S\n permit any\n"), "S"),
     m("N-IOS-ON-NX", name="S", kind="standard", dev="nx1")),
    ("rv-mlt-text-order", made(cfg("ipv6 access-list match-local-traffic\n  10 permit ipv6 any any\n"
                                   "ip access-list match-local-traffic\n  10 permit ip any any\n"),
                               "match-local-traffic"),
     m("N-MLT", head="ipv6 access-list match-local-traffic")),
    ("rv-iosnum-remark-first", made(cfg("access-list 10 remark mgmt\naccess-list 10 permit 192.0.2.0 0.0.0.255\n"), "10"),
     m("N-IOSNUM-ON-NX", name="10", word="permit", dev="nx1")),
    ("rv-digits-remark-only", made(cfg("access-list 10 remark mgmt\n"), "10"),
     m("N-NOTFOUND", name="10", dev="nx1", names="none")),
]


@pytest.mark.parametrize("got, want", [(c[1], c[2]) for c in CASES], ids=[c[0] for c in CASES])
def test_case(got: str, want: str) -> None:
    assert got == want


def test_case_ids_once_each() -> None:
    ids = [c[0] for c in CASES]
    assert len(ids) == len(set(ids))


def test_c103_alias(tmp_path: Path) -> None:
    p = tmp_path / "x.cfg"
    p.write_text(FX_N1, encoding="utf-8")
    assert made(load_config(str(p), "cisco_nxos"), "A1") == f"Acl(A1, nxos, 6 lines) {A1_LINES}"


def test_c115_pickle_and_keys() -> None:
    a = H("nxos", "permit ip any any")
    b = pickle.loads(pickle.dumps(a))
    assert ask(b) == P(1, "permit ip any any")
    assert sorted(vars(b)) == ["_groups", "kind", "lines", "name"]
    c = acl(N1, "G1")
    assert sorted(vars(c)) == ["_groups", "kind", "lines", "name"]
    d = pickle.loads(pickle.dumps(c))
    assert ask(d, "G1", "192.0.2.5", "198.51.100.10", "tcp", 443) == P(1, G1_LINES[0])


def test_platform_row() -> None:
    assert platforms.has("nxos", "acl")


def test_exact_types() -> None:
    with pytest.raises(AclError) as e:
        H("nxos", "permit ip any any").permits(IP("2001:db8::1"), IP("2001:db8::2"))
    assert type(e.value) is AclError
    with pytest.raises(ValueError) as f:
        acl(N3, "NOPE")
    assert type(f.value) is ValueError


def test_a_failing_question_is_checked_first() -> None:
    # the question is checked before any line is read (Q1 to Q5)
    a = H("nxos", "permit foo")
    assert ask(a, proto="gre") == m("R1", protocol="gre")
    assert ask(a, proto="tcp", port=-1) == m("R4", p=-1)
    assert ask(a, proto="tcp", port=True) == m("R4", p=True)
    assert ask(a, port=80) == m("R5")
    assert ask(a, sport=80, proto="icmp") == m("R5")
    b = H("nxos-ipv6", "permit foo")
    assert ask(b, "H", "fe80::1%eth0", "2001:db8::1") == m("Z", ip="fe80::1%eth0")
