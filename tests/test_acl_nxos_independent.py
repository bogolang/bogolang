"""Independent tests of NX-OS lists in the access-list test (DESIGN.md 90.54, part 5, piece 5).

Written from the contract (90.54) and today's public behaviour, run as a black box, only. The writer
never read bogolang/acl.py nor any other source file. The builder never edits this file: a
disagreement goes to the orchestrator with both readings.

Parts:
- the golden of today, tests/acl_golden/nxos_today.json (18.4, 21), made once from the code at
  c68749b (the code of d56f736: c68749b adds DESIGN.md only) by a script kept outside the
  repository; every captured row identical after the build, the moved rows equal to the contract's
  new outcome;
- the cases C1 to C225 of section 20 on the fixtures of section 19, word for word, exact types;
- the second evaluator (21): a model written from sections 8 to 13, a seeded generator of NX-OS
  lists and the comparison with the real test, exact sentence and exact type of every refusal.

Text only: no device, no network, no subprocess.
"""
from __future__ import annotations

import ipaddress
import json
import pickle
import random
import time
from pathlib import Path
from typing import Any

import pytest

from bogolang.acl import Acl, AclError, acl
from bogolang.confobj import load_config
from bogolang.device import Config, Device
from bogolang.net import IP

HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "acl_golden" / "nxos_today.json"
ACL_SHA256 = "908d155c615182ee0a340fdb2d96cedc45753c6575ff4fe8b5ceea8d56a62fad"  # bogolang/acl.py at d56f736, LF
MADE_FROM = "c68749b"

# ============================================================== every message (section 17)

VALUE_ERROR = {"R1", "R4", "R5", "Z", "N-NOTFOUND", "N-IOS-ON-NX", "N-NX-ON-IOS", "M-ASA-ON-NX", "N-IOSNUM-ON-NX",
               "M-PLATFORM"}
TAIL_ICMP = "The test cannot say which kind of ICMP you mean."
TAIL_IP = "Say which protocol you mean, for example protocol=\"tcp\", port=443."
MSG: dict[str, str] = {
    "R1": "protocol must be one of ip, tcp, udp, icmp, not '{protocol}'",
    "R4": "a port is a whole number from 0 to 65535, not {p!r}",
    "R5": "A port needs protocol=\"tcp\" or protocol=\"udp\".",
    "Z": "The access-list test takes addresses without a zone index, not '{ip}'.",
    "M-V6ASK": "'{name}' is an IPv6 access list. Ask it with IPv6 addresses.",
    "N-V4ASK": "'{name}' is an IPv4 access list. Ask it with IPv4 addresses.",
    "M-LINE": "The access-list test does not understand this line: {line}",
    "M-SHORT": "The access-list test cannot read this line, it stops too early: {line}",
    "M-PROTO": "The access-list test does not know the protocol '{word}' in this line: {line}",
    "M-ADDR": "The access-list test cannot read the address '{word}' in this line: {line}",
    "M-PORT": "The access-list test does not know the port '{word}' in this line: {line}",
    "M-WORD": "The access-list test does not understand '{word}' in this line: {line}",
    "M-ONLY": "Line {line!r} of {name} decides only {proto} traffic between these addresses. Say which protocol you "
              "mean, for example protocol=\"tcp\", port=443.",
    "M-ICMP": "Line {line!r} of {name} decides only ICMP of kind '{kind}'. The test cannot say which kind of ICMP you mean.",
    "M-BYPORT": "Line {line!r} of {name} decides by port. Give {which}=... to the test.",
    "N-PREFIX-BITS": "The prefix '{word}' has bits set after its length. The access-list test does not know how the "
                     "device reads it. Line: {line}",
    "N-WILD-BITS": "The address '{word}' has bits set under the ones of its wildcard. The access-list test does not "
                   "know how the device reads it. Line: {line}",
    "N-SEQ-BAD": "The sequence number '{word}' is not one the device takes (1 to 4294967295) in this line: {line}",
    "N-SEQ-ORDER": "The entries of the access list '{name}' are not written in the order of their sequence numbers: "
                   "{above!r} (number {a}) stands above {line!r} (number {b}). The access-list test does not put "
                   "entries in order by itself.",
    "N-SEQ-GUESS": "Line {line!r} of {name} has no sequence number and stands below a remark. The access-list test "
                   "cannot say which number the device gives this entry, so it cannot be sure of the order of the "
                   "entries.",
    "N-EMPTY": "The access list '{name}' has no entry. The access-list test does not know what the device does with it.",
    "N-PORTNAME-DOUBT": "The maker's pages disagree on the number of the port name '{word}', or print it on one page only, so the access-list "
                        "test does not read it. Line: {line}",
    "N-NOGROUP": "The object group '{G}' named in this line is not in the configuration: {line}",
    "N-GROUPTWICE": "The name '{G}' is held by more than one object group ({kinds}). The access-list test does not know "
                    "which one the device uses in this line: {line}",
    "N-GROUPKIND": "The object group '{G}' is a group of kind '{kind}', but this line needs a group of kind '{need}': "
                   "{line}",
    "N-GROUPEMPTY": "The object group '{G}' has no member. The access-list test does not know what the device does with "
                    "it. Line: {line}",
    "N-MEMBER": "The access-list test does not understand the member '{member}' of the object group '{G}', named in "
                "this line: {line}",
    "N-MEMBER-BITS": "The member '{member}' of the object group '{G}' has bits set after its length. The access-list "
                     "test does not know how the device reads it. Line: {line}",
    "N-MEMBER-WILD-BITS": "The member '{member}' of the object group '{G}' has bits set under the ones of its wildcard. "
                          "The access-list test does not know how the device reads it. Line: {line}",
    "N-NOTSURE": "Line {line!r} of {name} also tests '{word}', which the access-list test does not judge. The flow "
                 "matches the rest of the line, so the test cannot say whether the line decides it.",
    "N-EXTHDR-LIST": "The IPv6 access list '{name}' holds '{line}', which the device applies to any packet with an "
                     "extension header before its entries. The test cannot say which extension headers the traffic "
                     "carries.",
    "N-EXTHDR-PROTO": "Line {line!r} of {name} names the IPv6 extension header '{word}' as its protocol. The test cannot "
                      "say which extension headers the traffic carries.",
    "N-ND6": "Line {line!r} of {name} may not decide ICMPv6 neighbour solicitations and advertisements (nd-ns, nd-na): "
             "on some Nexus models they match only entries that name them. {tail}",
    "N-END6": "The flow reaches the end of {name}, where the device may permit ICMP neighbour discovery (nd-na, nd-ns, "
              "router-advertisement, router-solicitation) before the implicit deny, by family, release and model. "
              "{tail}",
    "N-ONELINE": "Access list '{name}' is written one entry per line ('ip access-list {name} {word} ...'), as on the MDS "
                 "family. The access-list test does not read this form.",
    "N-HEAD": "The access-list test does not understand the head '{head}' of the access list '{name}'.",
    "N-MLT": "'match-local-traffic' is a word of the command '{head}' on NX-OS, not a list name the test can be sure of.",
    "N-BOTH": "The configuration of {dev} holds both an IPv4 and an IPv6 access list named '{name}'. The access-list "
              "test does not know which one you mean.",
    "N-NOTFOUND": "There is no access list '{name}' in the configuration of {dev}. Lists found: {names}.",
    "N-IOS-ON-NX": "Access list '{name}' is written as on IOS ('ip access-list {kind} {name}'), but the configuration "
                   "of {dev} is read as platform 'nxos'. Read it as platform 'ios', for example load_config(path, "
                   "platform=\"ios\").",
    "M-ASA-ON-NX": "Access list '{name}' is written as on an ASA ('access-list {name} {kind} ...'), but the "
                   "configuration of {dev} is read as platform 'nxos'. Read it as platform 'asa', for example "
                   "load_config(path, platform=\"asa\").",
    "N-IOSNUM-ON-NX": "Access list '{name}' is written as a numbered IOS list ('access-list {name} {word} ...'), but "
                      "the configuration of {dev} is read as platform 'nxos'. NX-OS has no numbered lists. Read it as "
                      "platform 'ios', for example load_config(path, platform=\"ios\").",
    "N-NX-ON-IOS": "Access list '{name}' is written as on NX-OS ('ip access-list {name}', with no 'standard' or "
                   "'extended'), but the configuration of {dev} is read as platform '{platform}'. Read it as platform "
                   "'nxos', for example load_config(path, platform=\"nxos\").",
    "M-PLATFORM": "acl() does not work on platform '{platform}' ({dev}). Supported platforms: ios, iosxe, asa, nxos, "
                  "junos.",
}
NETMIKO_TAIL = " A netmiko: platform gets sessions, show, run and saved outputs only."


def m(code: str, **kw: Any) -> str:
    """The expected text 'AclError: words' or 'ValueError: words', with the type of section 17."""
    return f"{'ValueError' if code in VALUE_ERROR else 'AclError'}: {MSG[code].format(**kw)}"


def P(n: int, line: str) -> str:
    return f"permitted by line {n}: {line}"


def D(n: int, line: str) -> str:
    return f"denied by line {n}: {line}"


IMPLICIT = "denied: implicit deny"


def ACL(rep: str, lines: list[str]) -> str:
    return f"acl: {rep} | {lines}"


# ============================================================== the fixtures of section 19, as printed

FX_N1 = """hostname nx1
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

FX_N2 = """hostname nx2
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

FX_N3 = """hostname nx3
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

FX_N4 = """hostname nx4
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

FX_I = """!Command: show running-config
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

# ============================================================== helpers for the real test


def cfg(text: str, platform: str = "nxos", device: str = "nx1") -> Config:
    return Config(Device(name=device, ip=IP("192.0.2.1"), platform=platform), text, "")


def outcome_of(fn: Any) -> list[Any]:
    """["answer", permitted, number, line], ["AclError", text] or ["ValueError", text], types exact."""
    try:
        v = fn()
    except AclError as e:
        assert type(e) is AclError, type(e)
        return ["AclError", str(e)]
    except ValueError as e:
        assert type(e) is ValueError, type(e)
        return ["ValueError", str(e)]
    return ["answer", bool(v.permitted), int(v.number), str(v.line)]


def row_text(o: list[Any]) -> str:
    """One string for every outcome form, the form of the expected column of the cases."""
    if o[0] == "answer":
        if o[2] == 0:
            return f"{'permitted' if o[1] else 'denied'}: {o[3]}"
        return f"{'permitted' if o[1] else 'denied'} by line {o[2]}: {o[3]}"
    if o[0] == "acl":
        return ACL(o[1], o[2])
    if o[0] == "vars":
        return f"vars: {o[1]}"
    return f"{o[0]}: {o[1]}"


def ask_acl(a: Acl, q: tuple[str, str, int, str, int]) -> str:
    o = outcome_of(lambda: a.permits(IP(q[0]), IP(q[1]), port=q[2], protocol=q[3], src_port=q[4]))
    if o[0] == "answer":  # str() of the real verdict, so that its own form is pinned too
        s = str(a.permits(IP(q[0]), IP(q[1]), port=q[2], protocol=q[3], src_port=q[4]))
        assert s == row_text(o), (s, o)
    return row_text(o)


def load(text: str, platform: str, tmp: Path) -> Config:
    p = tmp / "x.cfg"
    p.write_bytes(text.encode("utf-8"))
    return load_config(str(p), platform)


def run_row(row: dict[str, Any], tmp: Path) -> list[Any]:
    """One golden row run on the code at hand; the outcome in the form the golden keeps."""
    src, call = row["source"], row["call"]
    if src == "ip":
        return outcome_of(lambda: IP(row["text"])) if call == "IP" else ["?"]
    if src == "hand":
        a = Acl(row["name"], row["kind"], list(row["lines"]))
        if call == "vars":
            return ["vars", sorted(vars(a))]
        if call == "pickle":
            b = pickle.loads(pickle.dumps(a))
            return ["acl", repr(b), list(b.lines)]
        if call == "pickle_permits":
            a = pickle.loads(pickle.dumps(a))
        q = row["question"]
        return outcome_of(lambda: a.permits(IP(q[0]), IP(q[1]), port=q[2], protocol=q[3], src_port=q[4]))
    c = cfg(row["text"], row["platform"], row["device"]) if src == "config" else load(row["text"], row["platform"], tmp)
    if call == "acl":
        try:
            got = acl(c, row["name"])
        except AclError as e:
            assert type(e) is AclError
            return ["AclError", str(e)]
        except ValueError as e:
            assert type(e) is ValueError
            return ["ValueError", str(e)]
        return ["acl", repr(got), list(got.lines)]
    q = row["question"]
    return outcome_of(lambda: acl(c, row["name"]).permits(IP(q[0]), IP(q[1]), port=q[2], protocol=q[3],
                                                           src_port=q[4]))


# ============================================================== the cases of section 20

Q = tuple[str, str, int, str, int]
V4 = ("192.0.2.5", "198.51.100.1")
V6 = ("2001:db8::1", "2001:db8::2")


def q(s: str, d: str, proto: str = "ip", port: int = 0, sport: int = 0) -> Q:
    return (s, d, port, proto, sport)


def q4(proto: str = "ip", port: int = 0, sport: int = 0) -> Q:
    return (V4[0], V4[1], port, proto, sport)


def q6(proto: str = "ip", port: int = 0, sport: int = 0) -> Q:
    return (V6[0], V6[1], port, proto, sport)


S1 = ("config", FX_N1, "nxos", "nx1")
S2 = ("config", FX_N2, "nxos", "nx2")
S3 = ("config", FX_N3, "nxos", "nx3")
S4 = ("config", FX_N4, "nxos", "nx4")


def H(kind: str, *lines: str) -> tuple[str, str, list[str]]:
    return ("hand", kind, list(lines))


A1L = ["20 permit tcp 192.0.2.0/24 198.51.100.10/32 eq www", "30 permit tcp 192.0.2.0 0.0.0.255 host 198.51.100.11 eq 443",
       "40 permit udp any any eq domain", "50 deny icmp any any echo", "60 permit ip 203.0.113.0/25 any",
       "70 deny ip any any log"]
G1L = ["10 permit tcp any addrgroup SRV portgroup WEB", "20 permit udp addrgroup SRV portgroup NOT22 any",
       "30 deny ip any any"]
W1L = ["10 permit ip 192.0.2.0 0.0.0.240 any", "20 deny ip any any"]
N1L = ["10 permit tcp any host 198.51.100.20 eq 22 established", "20 deny tcp any host 198.51.100.20",
       "30 permit ip any any time-range WORK"]
X1L = ["10 permit gre any any", "20 permit igmp any any host-query", "30 permit 6 any host 198.51.100.40",
       "40 permit tcp any any range 1000 1010", "50 permit tcp any gt 1023 any lt 1024", "60 permit udp any any neq 53"]
V1L = ["10 permit tcp 2001:db8:a::/48 any eq 22", "20 permit icmp any any nd-na",
       "30 permit udp any addrgroup SRV6 eq domain", "40 deny ipv6 2001:db8:dead::/48 any"]
HBL = ["10 permit ip any host 198.51.100.1", "20 remark x", "permit ip any any", "25 deny ip any any"]
F25 = ("192.0.2.5", "198.51.100.1", 25, "tcp", 0)  # the question of the refusal table of FX-N1
NOTFOUND3 = dict(dev="nx3", names="DUP, SPLIT")
V6MGMT = ["statistics per-entry", "10 permit tcp 2001:db8::/32 any eq 22", "20 deny ipv6 any any"]
TXT_STD = "hostname r1\nip access-list standard\n  10 permit ip any any\n"
TXT_DIGITS = "hostname r1\nip access-list 10\n  10 permit ip any any\n"


# (id, source, call, list name, question, expected)
CASES: list[tuple[str, Any, str, str, Any, str]] = [
    # ---- FX-N1, list A1
    ("C1", S1, "ask", "A1", q("192.0.2.5", "198.51.100.10", "tcp", 80), P(1, A1L[0])),
    ("C2", S1, "ask", "A1", q("192.0.2.5", "198.51.100.10", "tcp", 81), D(6, A1L[5])),
    ("C3", S1, "ask", "A1", q("192.0.2.5", "198.51.100.11", "tcp", 443), P(2, A1L[1])),
    ("C4", S1, "ask", "A1", q("192.0.2.5", "198.51.100.11", "tcp"), m("M-BYPORT", line=A1L[1], name="A1", which="port")),
    ("C5", S1, "ask", "A1", q("192.0.2.5", "198.51.100.10"), m("M-ONLY", line=A1L[0], name="A1", proto="tcp")),
    ("C6", S1, "ask", "A1", q("203.0.113.5", "198.51.100.99", "udp", 53), P(3, A1L[2])),
    ("C7", S1, "ask", "A1", q("203.0.113.5", "198.51.100.99", "udp"), m("M-BYPORT", line=A1L[2], name="A1", which="port")),
    ("C8", S1, "ask", "A1", q("203.0.113.5", "198.51.100.99", "icmp"), m("M-ICMP", line=A1L[3], name="A1", kind="echo")),
    ("C9", S1, "ask", "A1", q("203.0.113.5", "198.51.100.99"), m("M-ONLY", line=A1L[2], name="A1", proto="udp")),
    ("C10", S1, "ask", "A1", q("203.0.113.200", "198.51.100.99", "tcp", 22), D(6, A1L[5])),
    ("C11", S1, "ask", "A1", q("203.0.113.5", "198.51.100.99", "tcp", 22), P(5, A1L[4])),
    ("C12", S1, "ask", "A1", q("2001:db8::1", "2001:db8::2"), m("N-V4ASK", name="A1")),
    ("C13", S1, "ask", "A1", q("192.0.2.5", "198.51.100.10", "gre"), m("R1", protocol="gre")),
    ("C14", S1, "ask", "A1", q("192.0.2.5", "198.51.100.10", "tcp", 70000), m("R4", p=70000)),
    ("C15", S1, "ask", "A1", q("192.0.2.5", "198.51.100.10", "ip", 80), m("R5")),
    ("C16", S1, "ask", "A1", q("192.0.2.5", "198.51.100.10", "tcp", 80, 5000), P(1, A1L[0])),
    # ---- FX-N1, list G1
    ("C17", S1, "ask", "G1", q("192.0.2.5", "198.51.100.10", "tcp", 443), P(1, G1L[0])),
    ("C18", S1, "ask", "G1", q("192.0.2.5", "198.51.100.20", "tcp", 8085), P(1, G1L[0])),
    ("C19", S1, "ask", "G1", q("192.0.2.5", "198.51.100.32", "tcp", 80), D(3, G1L[2])),
    ("C20", S1, "ask", "G1", q("192.0.2.5", "203.0.113.9", "tcp", 8091), D(3, G1L[2])),
    ("C21", S1, "ask", "G1", q("198.51.100.10", "192.0.2.5", "udp", 53, 22), D(3, G1L[2])),
    ("C22", S1, "ask", "G1", q("198.51.100.10", "192.0.2.5", "udp", 53, 23), P(2, G1L[1])),
    ("C23", S1, "ask", "G1", q("198.51.100.10", "192.0.2.5", "udp", 53),
     m("M-BYPORT", line=G1L[1], name="G1", which="src_port")),
    ("C24", S1, "ask", "G1", q("192.0.2.5", "198.51.100.10"), m("M-ONLY", line=G1L[0], name="G1", proto="tcp")),
    ("C25", S1, "ask", "G1", q("192.0.2.5", "198.51.100.10", "tcp"), m("M-BYPORT", line=G1L[0], name="G1", which="port")),
    # ---- FX-N1, wildcards and prefixes
    ("C26", S1, "ask", "W1", q("192.0.2.48", "198.51.100.1"), P(1, W1L[0])),
    ("C27", S1, "ask", "W1", q("192.0.2.49", "198.51.100.1"), D(2, W1L[1])),
    ("C28", S1, "ask", "W1", q("192.0.2.0", "198.51.100.1"), P(1, W1L[0])),
    ("C29", S1, "ask", "W1", q("198.51.100.0", "198.51.100.1"), D(2, W1L[1])),
    ("C30", S1, "ask", "ODD1", q("192.0.2.160", "203.0.113.1"), P(1, "10 permit ip addrgroup ODD any")),
    ("C31", S1, "ask", "ODD1", q("192.0.2.164", "203.0.113.1"), IMPLICIT),
    ("C32", S1, "ask", "B1", q("192.0.2.5", "198.51.100.1"),
     m("N-PREFIX-BITS", word="192.0.2.5/24", line="10 permit ip 192.0.2.5/24 any")),
    ("C33", S1, "ask", "B1", q("203.0.113.1", "198.51.100.1"),
     m("N-PREFIX-BITS", word="192.0.2.5/24", line="10 permit ip 192.0.2.5/24 any")),
    ("C132", S1, "ask", "W2", q("192.0.2.5", "198.51.100.1"),
     m("N-WILD-BITS", word="192.0.2.77 0.0.0.255", line="10 permit ip 192.0.2.77 0.0.0.255 any")),
    *[(f"C155{t}", S1, "ask", "WB1", qq,
       m("N-MEMBER-WILD-BITS", member="10 192.0.2.16 0.0.0.240", G="WBITS", line="10 permit ip addrgroup WBITS any"))
      for t, qq in (("", q4()), ("b", q4("tcp", 80)), ("c", q("203.0.113.1", "192.0.2.16", "icmp")))],
    # ---- FX-N1, options, names, order, empty, fragments
    ("C34", S1, "ask", "N1", q("192.0.2.5", "198.51.100.20", "tcp", 22),
     m("N-NOTSURE", line=N1L[0], name="N1", word="established")),
    ("C35", S1, "ask", "N1", q("192.0.2.5", "198.51.100.20", "tcp", 23), D(2, N1L[1])),
    ("C36", S1, "ask", "N1", q("192.0.2.5", "198.51.100.21", "tcp", 22),
     m("N-NOTSURE", line=N1L[2], name="N1", word="time-range")),
    ("C37", S1, "ask", "N1", q("192.0.2.5", "198.51.100.21"), m("N-NOTSURE", line=N1L[2], name="N1", word="time-range")),
    ("C38", S1, "ask", "N1", q("192.0.2.5", "198.51.100.20"), m("M-ONLY", line=N1L[0], name="N1", proto="tcp")),
    ("C39", S1, "ask", "P1", q4("tcp", 25), m("N-PORTNAME-DOUBT", word="pop3", line="10 permit tcp any any eq pop3")),
    ("C40", S1, "ask", "P1", q4("udp", 25), m("N-PORTNAME-DOUBT", word="pop3", line="10 permit tcp any any eq pop3")),
    ("C41", S1, "ask", "O1", q4(), m("N-SEQ-ORDER", name="O1", above="20 permit ip any any", a=20,
                                     line="10 deny ip any any", b=10)),
    ("C42", S1, "acl", "E1", None, ACL("Acl(E1, nxos, 0 lines)", [])),
    ("C43", S1, "ask", "E1", q4(), m("N-EMPTY", name="E1")),
    ("C44", S1, "ask", "F1", q("192.0.2.5", "198.51.100.30", "tcp", 80), P(2, "10 permit tcp any host 198.51.100.30 eq 80")),
    ("C45", S1, "ask", "F1", q("192.0.2.5", "198.51.100.31", "tcp", 80), IMPLICIT),
    # ---- FX-N1, list X1
    ("C46", S1, "ask", "X1", q4(), m("M-ONLY", line=X1L[0], name="X1", proto="gre")),
    ("C47", S1, "ask", "X1", q("192.0.2.5", "198.51.100.40", "tcp", 443), P(3, X1L[2])),
    ("C48", S1, "ask", "X1", q("192.0.2.5", "198.51.100.41", "tcp", 1005), P(4, X1L[3])),
    ("C49", S1, "ask", "X1", q("192.0.2.5", "198.51.100.41", "tcp", 2000, 2000), IMPLICIT),
    ("C50", S1, "ask", "X1", q("192.0.2.5", "198.51.100.41", "tcp", 80, 2000), P(5, X1L[4])),
    ("C51", S1, "ask", "X1", q("192.0.2.5", "198.51.100.41", "tcp", 80),
     m("M-BYPORT", line=X1L[4], name="X1", which="src_port")),
    ("C52", S1, "ask", "X1", q("192.0.2.5", "198.51.100.41", "udp", 53), IMPLICIT),
    ("C53", S1, "ask", "X1", q("192.0.2.5", "198.51.100.41", "udp", 54), P(6, X1L[5])),
    ("C54", S1, "ask", "X1", q("192.0.2.5", "198.51.100.41", "icmp"), IMPLICIT),
    # ---- FX-N1, refusals of forms and groups (192.0.2.5 -> 198.51.100.1 tcp 25 unless said)
    ("C55", S1, "ask", "U1", F25, m("M-WORD", word="vlan", line="10 permit ip any any vlan 10")),
    ("C56", S1, "ask", "D1", F25, m("N-GROUPTWICE", G="TWIN", kinds="ip address, ip port",
                                    line="10 permit tcp any addrgroup TWIN")),
    ("C57", S1, "ask", "K1", F25, m("N-GROUPKIND", G="WEB", kind="ip port", need="ip address",
                                    line="10 permit ip addrgroup WEB any")),
    ("C58", S1, "ask", "Z1", F25, m("N-GROUPEMPTY", G="NONE", line="10 permit tcp any addrgroup NONE")),
    ("C59", S1, "ask", "M1", F25, m("N-MEMBER", member="10 host server-a", G="NAMED",
                                    line="10 permit ip addrgroup NAMED any")),
    ("C60", S1, "ask", "Q1", F25, m("N-MEMBER-BITS", member="10 198.51.100.5/24", G="BITS",
                                    line="10 permit ip addrgroup BITS any")),
    ("C61", S1, "ask", "R1", F25, m("N-MEMBER", member="10 range 90 80", G="BACK",
                                    line="10 permit tcp any any portgroup BACK")),
    ("C62", S1, "ask", "S1", F25, m("N-MEMBER", member="10 eq www", G="PNAME", line="10 permit tcp any any portgroup PNAME")),
    ("C63", S1, "ask", "V6IN4", F25, m("M-ADDR", word="2001:db8:1::1/64", line="10 permit ip any 2001:db8:1::1/64 log")),
    ("C64", S1, "ask", "LOGTAG", F25, m("M-WORD", word="extra", line="10 permit ip any any log extra")),
    ("C65", S1, "ask", "PROTO0", F25, m("M-PROTO", word="0", line="10 permit 0 any any")),
    ("C66", S1, "ask", "NOGRP", F25, m("N-NOGROUP", G="MISSING", line="10 permit ip addrgroup MISSING any")),
    ("C67", S1, "ask", "IPPORT", F25, m("M-WORD", word="eq", line="10 permit ip any any eq 80")),
    ("C68", ("hand", "nxos", list(G1L)), "ask", "G1", q("192.0.2.5", "198.51.100.10", "tcp", 443),
     m("N-NOGROUP", G="SRV", line=G1L[0])),
    ("C209", S1, "ask", "ZP1", q4("tcp", 80), m("N-MEMBER", member="10 eq 080", G="ZPORT",
                                               line="10 permit tcp any any portgroup ZPORT")),
    ("C212", S1, "ask", "TW1", q4(), m("N-GROUPTWICE", G="TWO", kinds="ip address, ip address",
                                       line="10 permit ip addrgroup TWO any")),
    ("C217", S1, "ask", "CASE1", q4(), m("N-NOGROUP", G="srv", line="10 permit ip addrgroup srv any")),
    ("C218", S1, "ask", "RL1", q4(), m("N-NOGROUP", G="RELAY", line="10 permit ip addrgroup RELAY any")),
    # ---- FX-N2 (IPv6)
    ("C69", S2, "ask", "V1", q("2001:db8:a::1", "2001:db8:1::1", "tcp", 22), P(1, V1L[0])),
    ("C70", S2, "ask", "V1", q("2001:db8:b::1", "2001:db8:1::1", "tcp", 22), IMPLICIT),
    ("C71", S2, "ask", "V1", q("2001:db8:b::1", "2001:db8:2::5", "udp", 53), P(3, V1L[2])),
    ("C72", S2, "ask", "V1", q("2001:db8:b::1", "2001:db8:3::5", "udp", 53), IMPLICIT),
    ("C73", S2, "ask", "V1", q("2001:db8:b::1", "2001:db8:3::5", "icmp"), m("M-ICMP", line=V1L[1], name="V1", kind="nd-na")),
    ("C74", S2, "ask", "V1", q("2001:db8:dead::1", "2001:db8:3::5"), m("M-ONLY", line=V1L[1], name="V1", proto="icmp")),
    ("C75", S2, "ask", "V1", q("2001:db8:dead::1", "2001:db8:3::5", "tcp", 80), D(4, V1L[3])),
    ("C76", S2, "ask", "V1", q("192.0.2.1", "198.51.100.1"), m("M-V6ASK", name="V1")),
    ("C77", S2, "ask", "V1", q("fe80::1%eth0", "2001:db8::1"), m("Z", ip="fe80::1%eth0")),
    ("C78", S2, "ask", "V2", q("2001:db8:b::1", "2001:db8:1::1", "icmp"), m("N-END6", name="V2", tail=TAIL_ICMP)),
    ("C79", S2, "ask", "V2", q("2001:db8:b::1", "2001:db8:1::1"), m("N-END6", name="V2", tail=TAIL_IP)),
    ("C80", S2, "ask", "V2", q("2001:db8:b::1", "2001:db8:1::1", "udp", 53), IMPLICIT),
    ("C81", S2, "ask", "V3", q6("tcp", 80), m("N-EXTHDR-LIST", name="V3", line="extension-header deny-all")),
    ("C82", S2, "ask", "V4", q6("tcp", 80), m("N-EXTHDR-PROTO", line="10 permit ahp any any", name="V4", word="ahp")),
    ("C83", S2, "ask", "V5", q("2001:db8::abcd", "2001:db8:1::1", "tcp", 80), P(1, "10 permit ipv6 2001:db8:: ::ffff any")),
    ("C84", S2, "ask", "V5", q("2001:db8::1:0", "2001:db8:1::1", "tcp", 80), D(2, "20 deny ipv6 any any")),
    ("C85", S2, "ask", "V6", q6("tcp", 2905), IMPLICIT),
    ("C86", S2, "ask", "V6", q6(), m("M-ONLY", line="10 permit sctp any any eq 2905", name="V6", proto="sctp")),
    ("C87", S2, "ask", "V7", q6("tcp", 80), m("N-NOTSURE", line="10 permit ipv6 any any flow-label 5", name="V7",
                                             word="flow-label")),
    ("C88", S2, "ask", "V8", q6("tcp", 80), m("N-GROUPKIND", G="SRV4", kind="ip address", need="ipv6 address",
                                             line="10 permit ipv6 addrgroup SRV4 any")),
    ("C89", S2, "ask", "V9", q6("tcp", 80), m("N-PREFIX-BITS", word="2001:db8::1/64", line="10 permit ipv6 2001:db8::1/64 any")),
    ("C90", S2, "ask", "V10", q6("icmp"), m("N-ND6", line="10 permit 58 any any", name="V10", tail=TAIL_ICMP)),
    ("C91", S2, "ask", "V10", q6("tcp", 80), IMPLICIT),
    ("C131", S2, "ask", "V11", q6("tcp", 80), m("M-WORD", word="echo", line="10 permit icmp any any echo")),
    ("C133", S2, "ask", "ND1", q6("icmp"), m("N-ND6", line="10 deny ipv6 any any", name="ND1", tail=TAIL_ICMP)),
    ("C134", S2, "ask", "ND1", q6(), m("N-ND6", line="10 deny ipv6 any any", name="ND1", tail=TAIL_IP)),
    ("C135", S2, "ask", "ND1", q6("tcp", 80), D(1, "10 deny ipv6 any any")),
    ("C136", S2, "ask", "ND2", q6("icmp"), m("N-ND6", line="10 permit icmp any any", name="ND2", tail=TAIL_ICMP)),
    ("C137", S2, "ask", "ND2", q6(), m("M-ONLY", line="10 permit icmp any any", name="ND2", proto="icmp")),
    ("C138", S2, "ask", "ND2", q6("udp", 53), IMPLICIT),
    ("C154", S2, "ask", "V12", q6("tcp", 80), m("N-WILD-BITS", word="2001:db8::1 ::ffff",
                                               line="10 permit ipv6 2001:db8::1 ::ffff any")),
    ("C219", S2, "ask", "V5", q("2001:db8:1::abcd", "2001:db8:1::1", "tcp", 80), D(2, "20 deny ipv6 any any")),
    # ---- FX-N3 and FX-N4 (acl())
    ("C92", S3, "acl", "DUP", None, m("N-BOTH", dev="nx3", name="DUP")),
    ("C93", S3, "acl", "ONE", None, m("N-ONELINE", name="ONE", word="permit")),
    ("C94", S3, "acl", "OLD", None, m("N-IOS-ON-NX", name="OLD", kind="extended", dev="nx3")),
    ("C95", S3, "acl", "SPLIT", None, ACL("Acl(SPLIT, nxos, 2 lines)", ["10 permit ip 192.0.2.0/24 any", "20 deny ip any any"])),
    ("C96", S3, "acl", "NOPE", None, m("N-NOTFOUND", name="NOPE", **NOTFOUND3)),
    ("C97", S3, "acl", "MAC1", None, m("N-NOTFOUND", name="MAC1", **NOTFOUND3)),
    ("C98", S3, "acl", "dup", None, m("N-NOTFOUND", name="dup", **NOTFOUND3)),
    ("C99", S1, "acl", "A1", None, ACL("Acl(A1, nxos, 6 lines)", A1L)),
    ("C100", S2, "acl", "V1", None, ACL("Acl(V1, nxos-ipv6, 4 lines)", V1L)),
    ("C157", S4, "acl", "HB", None, ACL("Acl(HB, nxos, 4 lines)", HBL)),
    ("C157q", S4, "ask", "HB", q("192.0.2.5", "198.51.100.9"), m("N-SEQ-GUESS", line="permit ip any any", name="HB")),
    ("C161", S3, "acl", "match-local-traffic", None, m("N-NOTFOUND", name="match-local-traffic", **NOTFOUND3)),
    ("C162", S4, "acl", "match-local-traffic", None, m("N-MLT", head="ip access-list match-local-traffic")),
    ("C163", S4, "acl", "NOPE", None, m("N-NOTFOUND", name="NOPE", dev="nx4", names="A, HB")),
    ("C164", S3, "acl", "NEST", None, m("N-NOTFOUND", name="NEST", **NOTFOUND3)),
    ("C165", S3, "acl", "CL", None, m("N-HEAD", head="ip access-list CL client a b", name="CL")),
    ("C202", S4, "acl", "A", None, ACL("Acl(A, nxos, 1 lines)", ["10 permit ip any any"])),
    ("C211", S3, "acl", "OLD2", None, m("N-IOS-ON-NX", name="OLD2", kind="standard", dev="nx3")),
    ("C220", S3, "acl", "T", None, m("M-ASA-ON-NX", name="T", kind="extended", dev="nx3")),
    ("C221", S3, "acl", "101", None, m("N-IOSNUM-ON-NX", name="101", word="permit", dev="nx3")),
    # ---- platforms and the IOS hint
    ("C101", ("config", "x\n", "aireos", "fw1"), "acl", "X", None, m("M-PLATFORM", platform="aireos", dev="fw1")),
    ("C102", ("config", "x\n", "netmiko:hp_procurve", "fw1"), "acl", "X", None,
     m("M-PLATFORM", platform="netmiko:hp_procurve", dev="fw1") + NETMIKO_TAIL),
    ("C103", ("load", FX_N1, "cisco_nxos"), "acl", "A1", None, ACL("Acl(A1, nxos, 6 lines)", A1L)),
    ("C104", ("load", FX_I, "ios"), "acl", "ACL-WEB", None,
     m("N-NX-ON-IOS", name="ACL-WEB", dev="sample-sw1", platform="ios")),
    ("C105", ("load", FX_I, "iosxe"), "acl", "ACL-GRP", None,
     m("N-NX-ON-IOS", name="ACL-GRP", dev="sample-sw1", platform="iosxe")),
    ("C106", ("load", FX_I, "ios"), "acl", "EMPTY", None, m("N-NOTFOUND", name="EMPTY", dev="sample-sw1", names="none")),
    ("C107", ("load", FX_I, "ios"), "acl", "V6-MGMT", None, ACL("Acl(V6-MGMT, ipv6, 3 lines)", V6MGMT)),
    ("C108", ("load", FX_I, "ios"), "acl", "MDS-LIST", None,
     m("N-NOTFOUND", name="MDS-LIST", dev="sample-sw1", names="none")),
    ("C222", ("config", TXT_STD, "ios", "r1"), "acl", "standard", None,
     m("N-NOTFOUND", name="standard", dev="r1", names="none")),
    ("C223", ("config", TXT_DIGITS, "ios", "r1"), "acl", "10", None, m("N-NX-ON-IOS", name="10", dev="r1", platform="ios")),
    # ---- hand-built
    ("C109", H("nxos", "permit ip 192.0.2.0/24 any"), "ask", "H", q4(), P(1, "permit ip 192.0.2.0/24 any")),
    ("C110", H("nxos", "10 remark x", "20 permit ip any any"), "ask", "H", q4(), P(2, "20 permit ip any any")),
    ("C111", H("nxos", "permit ip any any", "5 deny ip any any"), "ask", "H", q4(),
     m("N-SEQ-ORDER", name="H", above="permit ip any any", a=10, line="5 deny ip any any", b=5)),
    ("C112", H("nxos", "0 permit ip any any"), "ask", "H", q4(), m("N-SEQ-BAD", word="0", line="0 permit ip any any")),
    ("C113", H("nxos", "4294967296 permit ip any any"), "ask", "H", q4(),
     m("N-SEQ-BAD", word="4294967296", line="4294967296 permit ip any any")),
    ("C114", H("nxos-ipv6", "permit ipv6 any any"), "ask", "H", q4(), m("M-V6ASK", name="H")),
    ("C115", H("nxos", "permit ip any any"), "pickle_ask", "H", q4(), P(1, "permit ip any any")),
    ("C115v", H("nxos", "permit ip any any"), "vars", "H", None, "vars: ['_groups', 'kind', 'lines', 'name']"),
    ("C116", H("extended", "10 permit ip 192.0.2.0/24 any"), "ask", "H", q4(),
     m("M-LINE", line="10 permit ip 192.0.2.0/24 any")),
    ("C117", H("nxos", "permit tcp any any eq gopher"), "ask", "H", q4("tcp", 70),
     m("N-PORTNAME-DOUBT", word="gopher", line="permit tcp any any eq gopher")),
    ("C118", H("nxos", "permit udp any any eq bgp"), "ask", "H", q4("udp", 179),
     m("M-PORT", word="bgp", line="permit udp any any eq bgp")),
    ("C119", H("nxos", "permit tcp any any eq 80 443"), "ask", "H", q4("tcp", 80),
     m("M-WORD", word="443", line="permit tcp any any eq 80 443")),
    ("C120", H("nxos", "permit tcp any any range 90 80"), "ask", "H", q4("tcp", 85),
     m("M-PORT", word="range 90 80", line="permit tcp any any range 90 80")),
    ("C121", H("nxos", "permit tcp 192.0.2.0 0.0.0.255"), "ask", "H", q4("tcp", 80),
     m("M-SHORT", line="permit tcp 192.0.2.0 0.0.0.255")),
    ("C122", H("nxos", "permit tcp any any eq 22 log"), "ask", "H", q4("tcp", 22), P(1, "permit tcp any any eq 22 log")),
    ("C123", H("nxos", "permit icmp any any 8 0"), "ask", "H", q4("icmp"),
     m("M-ICMP", line="permit icmp any any 8 0", name="H", kind="8")),
    ("C124", H("nxos", "permit icmp any any 256"), "ask", "H", q4("icmp"),
     m("M-WORD", word="256", line="permit icmp any any 256")),
    ("C125", H("nxos", "permit ip any any all"), "ask", "H", q4(),
     m("N-NOTSURE", line="permit ip any any all", name="H", word="all")),
    ("C126", H("nxos", "permit tcp any any portgroup P"), "ask", "H", q4("tcp", 80),
     m("N-NOGROUP", G="P", line="permit tcp any any portgroup P")),
    ("C127", H("nxos", "permit ip any portgroup P any"), "ask", "H", q4(),
     m("M-ADDR", word="portgroup", line="permit ip any portgroup P any")),
    ("C128", H("nxos", "permit udp any any eq tacacs"), "ask", "H", q4("udp", 49), P(1, "permit udp any any eq tacacs")),
    ("C129", H("nxos", "permit tcp any any eq netbios-ss"), "ask", "H", q4("tcp", 139),
     m("M-PORT", word="netbios-ss", line="permit tcp any any eq netbios-ss")),
    ("C130", H("nxos", "permit tcp any any eq ssh"), "ask", "H", q4("tcp", 22),
     m("M-PORT", word="ssh", line="permit tcp any any eq ssh")),
    ("C139", H("nxos", "permit 47 any any"), "ask", "H", q4(), m("M-ONLY", line="permit 47 any any", name="H", proto="47")),
    ("C140", H("nxos", "permit 47 any any"), "ask", "H", q4("tcp", 80), IMPLICIT),
    ("C141", H("nxos", "permit 6 any any"), "ask", "H", q4(), m("M-ONLY", line="permit 6 any any", name="H", proto="6")),
    ("C142", H("nxos", "permit 6 any any"), "ask", "H", q4("tcp", 80), P(1, "permit 6 any any")),
    ("C143", H("nxos", "permit 6 any any eq 80"), "ask", "H", q4("tcp", 80),
     m("M-WORD", word="eq", line="permit 6 any any eq 80")),
    ("C144", H("nxos", "permit 6 any eq 80 any"), "ask", "H", q4("tcp", 80),
     m("M-WORD", word="eq", line="permit 6 any eq 80 any")),
    ("C145", H("nxos", "permit 1 any any echo"), "ask", "H", q4("icmp"), m("M-WORD", word="echo", line="permit 1 any any echo")),
    ("C146", H("nxos", "permit 6 any any established"), "ask", "H", q4("tcp", 80),
     m("M-WORD", word="established", line="permit 6 any any established")),
    ("C147", H("nxos", "permit 58 any any"), "ask", "H", q4("icmp"), IMPLICIT),
    ("C148", H("nxos-ipv6", "permit 1 any any"), "ask", "H", q6("icmp"), m("N-END6", name="H", tail=TAIL_ICMP)),
    ("C149", H("nxos", "permit 06 any any"), "ask", "H", q4(), m("M-PROTO", word="06", line="permit 06 any any")),
    ("C150", H("nxos", "permit 256 any any"), "ask", "H", q4(), m("M-PROTO", word="256", line="permit 256 any any")),
    ("C151", H("nxos-ipv6", "permit 6 any any"), "ask", "H", q6("tcp", 80), P(1, "permit 6 any any")),
    ("C152", H("nxos", "permit 17 any any dscp af11"), "ask", "H", q4("udp", 53),
     m("N-NOTSURE", line="permit 17 any any dscp af11", name="H", word="dscp")),
    ("C153", H("nxos-ipv6", "permit 51 any any"), "ask", "H", q6("tcp", 80),
     m("N-EXTHDR-PROTO", line="permit 51 any any", name="H", word="51")),
    ("C156", H("nxos", *HBL), "ask", "H", q("192.0.2.5", "198.51.100.9"),
     m("N-SEQ-GUESS", line="permit ip any any", name="H")),
    ("C158", H("nxos", "remark x", "permit ip any any"), "ask", "H", q4(), P(2, "permit ip any any")),
    ("C224", H("nxos", "10 permit ip any host 198.51.100.1", "remark x", "permit ip any any", "25 deny ip any any"), "ask",
     "H", q("192.0.2.5", "198.51.100.9"), m("N-SEQ-GUESS", line="permit ip any any", name="H")),
    ("C225", H("nxos", "10 permit ip any host 198.51.100.1", "remark x", "permit ip any any"), "ask", "H",
     q("192.0.2.5", "198.51.100.9"), P(3, "permit ip any any")),
    ("C159", H("nxos", "0 remark x", "permit ip any any"), "ask", "H", q4(), m("N-SEQ-BAD", word="0", line="0 remark x")),
    ("C160", H("nxos", "010 remark x", "20 permit ip any any"), "ask", "H", q4(),
     m("N-SEQ-BAD", word="010", line="010 remark x")),
    ("C166", H("nxos", "permit ip any any dscp af11"), "ask", "H", q4(),
     m("N-NOTSURE", line="permit ip any any dscp af11", name="H", word="dscp")),
    ("C167", H("nxos", "permit ip any host 198.51.100.99 dscp af11"), "ask", "H", q4(), IMPLICIT),
    ("C168", H("nxos", "permit ip any any precedence critical"), "ask", "H", q4(),
     m("N-NOTSURE", line="permit ip any any precedence critical", name="H", word="precedence")),
    ("C169", H("nxos", "permit ip any host 198.51.100.99 precedence critical"), "ask", "H", q4(), IMPLICIT),
    ("C170", H("nxos", "permit ip any any fragments"), "ask", "H", q4(),
     m("N-NOTSURE", line="permit ip any any fragments", name="H", word="fragments")),
    ("C171", H("nxos", "permit ip any host 198.51.100.99 fragments"), "ask", "H", q4(), IMPLICIT),
    ("C172", H("nxos", "permit ip any any packet-length eq 100"), "ask", "H", q4(),
     m("N-NOTSURE", line="permit ip any any packet-length eq 100", name="H", word="packet-length")),
    ("C173", H("nxos", "permit ip any any packet-length range 100 200"), "ask", "H", q4(),
     m("N-NOTSURE", line="permit ip any any packet-length range 100 200", name="H", word="packet-length")),
    ("C174", H("nxos", "permit ip any host 198.51.100.99 packet-length range 100 200"), "ask", "H", q4(), IMPLICIT),
    ("C175", H("nxos", "permit ip any any udf U 0x1 0xff"), "ask", "H", q4(),
     m("N-NOTSURE", line="permit ip any any udf U 0x1 0xff", name="H", word="udf")),
    ("C176", H("nxos", "permit tcp any any http-method get tcp-option-length 4 redirect eth1"), "ask", "H", q4("tcp", 80),
     m("N-NOTSURE", line="permit tcp any any http-method get tcp-option-length 4 redirect eth1", name="H",
       word="http-method")),
    ("C177", H("nxos", "permit tcp any host 198.51.100.99 http-method get tcp-option-length 4 redirect eth1"), "ask", "H",
     q4("tcp", 80), IMPLICIT),
    ("C178", H("nxos", "permit ip any any route-tag default-route"), "ask", "H", q4(),
     m("N-NOTSURE", line="permit ip any any route-tag default-route", name="H", word="route-tag")),
    ("C179", H("nxos", "permit tcp any any syn"), "ask", "H", q4("tcp", 80),
     m("N-NOTSURE", line="permit tcp any any syn", name="H", word="syn")),
    ("C180", H("nxos", "permit tcp any host 198.51.100.99 syn"), "ask", "H", q4("tcp", 80), IMPLICIT),
    ("C181", H("nxos", "permit tcp any any eq 80 dscp af11 established"), "ask", "H", q4("tcp", 80),
     m("N-NOTSURE", line="permit tcp any any eq 80 dscp af11 established", name="H", word="dscp")),
    ("C182", H("nxos", "permit ip any any log time-range WORK"), "ask", "H", q4(),
     m("N-NOTSURE", line="permit ip any any log time-range WORK", name="H", word="time-range")),
    ("C183", H("nxos", "permit ip any any redirect eth1"), "ask", "H", q4(),
     m("M-WORD", word="redirect", line="permit ip any any redirect eth1")),
    ("C184", H("nxos", "permit tcp any any tcp-option-length 4"), "ask", "H", q4("tcp", 80),
     m("M-WORD", word="tcp-option-length", line="permit tcp any any tcp-option-length 4")),
    ("C185", H("nxos", "permit udp any any established"), "ask", "H", q4("udp", 53),
     m("M-WORD", word="established", line="permit udp any any established")),
    ("C186", H("nxos", "permit udp any any syn"), "ask", "H", q4("udp", 53), m("M-WORD", word="syn", line="permit udp any any syn")),
    ("C187", H("nxos-ipv6", "permit ipv6 any any precedence critical"), "ask", "H", q6("tcp", 80),
     m("M-WORD", word="precedence", line="permit ipv6 any any precedence critical")),
    ("C188", H("nxos", "permit udp any any http-method get"), "ask", "H", q4("udp", 53),
     m("M-WORD", word="http-method", line="permit udp any any http-method get")),
    ("C189", H("nxos", "permit tcp any any eq 80 fragments"), "ask", "H", q4("tcp", 80),
     m("M-WORD", word="fragments", line="permit tcp any any eq 80 fragments")),
    ("C190", H("nxos", "permit tcp any any capture session 1"), "ask", "H", q4("tcp", 80),
     m("M-WORD", word="capture", line="permit tcp any any capture session 1")),
    ("C191", H("nxos", "permit tcp any any tcp-flags-mask 2"), "ask", "H", q4("tcp", 80),
     m("M-WORD", word="tcp-flags-mask", line="permit tcp any any tcp-flags-mask 2")),
    ("C192", H("nxos", "permit udp any any udf U 0x1 0xff"), "ask", "H", q4("udp", 53),
     m("M-WORD", word="udf", line="permit udp any any udf U 0x1 0xff")),
    ("C193", H("nxos", "permit ip any any dscp"), "ask", "H", q4(), m("M-SHORT", line="permit ip any any dscp")),
    ("C194", H("nxos", "permit ip any any packet-length range 100"), "ask", "H", q4(),
     m("M-SHORT", line="permit ip any any packet-length range 100")),
    ("C195", H("nxos", "permit ip any any flow-label 5"), "ask", "H", q4(),
     m("M-WORD", word="flow-label", line="permit ip any any flow-label 5")),
    ("C196", H("nxos", "permit udp any host 198.51.100.99 established"), "ask", "H", q4("udp", 53),
     m("M-WORD", word="established", line="permit udp any host 198.51.100.99 established")),
    ("C197", H("nxos", "permit udp any any eq pop3"), "ask", "H", q4("udp", 110),
     m("N-PORTNAME-DOUBT", word="pop3", line="permit udp any any eq pop3")),
    ("C198", H("nxos-ipv6", "permit sctp any any eq gopher"), "ask", "H", q6("tcp", 70),
     m("N-PORTNAME-DOUBT", word="gopher", line="permit sctp any any eq gopher")),
    ("C199", H("nxos-ipv6", "20 permit ipv6 any any", "10 deny ipv6 any any", "extension-header deny-all"), "ask", "H",
     q6("tcp", 80), m("N-SEQ-ORDER", name="H", above="20 permit ipv6 any any", a=20, line="10 deny ipv6 any any", b=10)),
    ("C200", H("nxos-ipv6", "extension-header deny-all", "20 permit ipv6 any any", "10 deny ipv6 any any"), "ask", "H",
     q6("tcp", 80), m("N-EXTHDR-LIST", name="H", line="extension-header deny-all")),
    ("C201", H("nxos", "permit igmp any any host-query"), "ask", "H", q4("tcp", 80), IMPLICIT),
    ("C203", H("nxos", "statistics  per-entry", "permit ip any any"), "ask", "H", q4(), P(2, "permit ip any any")),
    ("C204", H("nxos", "permit tcp any any eq 080"), "ask", "H", q4("tcp", 80),
     m("M-PORT", word="080", line="permit tcp any any eq 080")),
    ("C205", H("nxos", "permit ip 192.0.2.0/024 any"), "ask", "H", q4(),
     m("M-ADDR", word="192.0.2.0/024", line="permit ip 192.0.2.0/024 any")),
    ("C206", H("nxos", "permit ip 192.0.2.0/33 any"), "ask", "H", q4(),
     m("M-ADDR", word="192.0.2.0/33", line="permit ip 192.0.2.0/33 any")),
    ("C207", H("nxos", "permit icmp any any 08"), "ask", "H", q4("icmp"), m("M-WORD", word="08", line="permit icmp any any 08")),
    ("C208", H("nxos", "010 permit ip any any"), "ask", "H", q4(), m("N-SEQ-BAD", word="010", line="010 permit ip any any")),
    ("C210", H("nxos", "permit tcp any any eq ٢٢"), "ask", "H", q4("tcp", 22),
     m("M-PORT", word="٢٢", line="permit tcp any any eq ٢٢")),
    ("C213", H("nxos", "permit ip host 192.0.2.300 any"), "ask", "H", q4(),
     m("M-ADDR", word="192.0.2.300", line="permit ip host 192.0.2.300 any")),
    ("C214", H("nxos", "permit igmp any any host-query"), "ask", "H", q4(),
     m("M-ONLY", line="permit igmp any any host-query", name="H", proto="igmp")),
    ("C215", H("nxos", "permit ip any any"), "ask", "H", q("192.0.2.5", "2001:db8::1"), m("N-V4ASK", name="H")),
    ("C216", H("nxos-ipv6", "permit ipv6 any any"), "ask", "H", q("2001:db8::1", "192.0.2.5"), m("M-V6ASK", name="H")),
]
UNCHANGED = {"C106", "C107", "C108", "C116", "C222"}  # 18.4: these give today's outcome after the build


def case_row(c: tuple[str, Any, str, str, Any, str]) -> dict[str, Any]:
    """A case of section 20 as a golden row (inputs only)."""
    cid, src, call, name, qq, _ = c
    row: dict[str, Any] = {"case": f"G-{cid}"}
    if src[0] == "hand":
        row.update(source="hand", name=name, kind=src[1], lines=list(src[2]))
    elif src[0] == "config":
        row.update(source="config", text=src[1], platform=src[2], device=src[3], name=name)
    else:
        row.update(source="load", text=src[1], platform=src[2], name=name)
    row["call"] = {"ask": "permits", "acl": "acl", "pickle_ask": "pickle_permits", "vars": "vars"}[call]
    if qq is not None:
        row["question"] = list(qq)
    return row


def test_case_ids_once_each() -> None:
    """Section 20: C1 to C225, every number once (and the four parts written here as their own rows)."""
    ids = [c[0] for c in CASES]
    assert len(ids) == len(set(ids))
    nums = sorted({int("".join(ch for ch in x[1:] if ch.isdigit())) for x in ids})
    assert nums == list(range(1, 226)), sorted(set(range(1, 226)) - set(nums))


def run_case(c: tuple[str, Any, str, str, Any, str], tmp: Path) -> str:
    return row_text(run_row(case_row(c), tmp))


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_case(case: tuple[str, Any, str, str, Any, str], tmp_path: Path) -> None:
    assert run_case(case, tmp_path) == case[5]


def test_aliases_read_as_nxos(tmp_path: Path) -> None:
    """N-D1: the aliases the table turns into nxos (cisco_nxos is C103) take the NX-OS reader."""
    for p in ("nx-os", "nx_os", "nxos"):
        c = load(FX_N1, p, tmp_path)
        assert c.device.platform == "nxos"
        a = acl(c, "A1")
        assert (repr(a), list(a.lines), a.kind) == ("Acl(A1, nxos, 6 lines)", A1L, "nxos")


def test_kinds_and_vars_of_lists_read_by_acl() -> None:
    """N-D2, N-D24: the kind words; no new attribute on an Acl read from a configuration."""
    a = acl(cfg(FX_N1), "G1")
    b = acl(cfg(FX_N2, device="nx2"), "V1")
    assert (a.kind, b.kind) == ("nxos", "nxos-ipv6")
    assert sorted(vars(a)) == sorted(vars(b)) == ["_groups", "kind", "lines", "name"]


def test_pickle_of_a_list_read_by_acl_keeps_its_groups() -> None:
    """N-D24: _groups holds the NX-OS groups; a pickled list answers as before (C17)."""
    a = pickle.loads(pickle.dumps(acl(cfg(FX_N1), "G1")))
    assert ask_acl(a, q("192.0.2.5", "198.51.100.10", "tcp", 443)) == P(1, G1L[0])


def test_hand_built_list_has_no_groups() -> None:
    """11: a hand-built Acl has _groups = {} (C68), and a group named in it is not found."""
    assert Acl("H", "nxos", ["permit ip any any"])._groups == {}


# ============================================================== the golden (18.4, 21)

def _golden() -> dict[str, Any]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


HEAD_SHAPES: list[tuple[str, str, str]] = [
    ("std-name", "hostname r1\nip access-list standard\n  10 permit ip any any\n", "standard"),
    ("ext-name", "hostname r1\nip access-list extended\n  10 permit ip any any\n", "extended"),
    ("digits", "hostname r1\nip access-list 10\n  10 permit ip any any\n", "10"),
    ("digits+numbered", "hostname r1\naccess-list 10 permit any\nip access-list 10\n  10 permit ip any any\n", "10"),
    ("persistent", "hostname r1\nip access-list persistent\n", "persistent"),
    ("logging", "hostname r1\nip access-list logging interval 10\n", "logging"),
    ("resequence", "hostname r1\nip access-list resequence X 10 10\nip access-list extended X\n permit ip any any\n",
     "resequence"),
    ("role-based", "hostname r1\nip access-list role-based RB\n 10 permit tcp\n", "RB"),
    ("role-based-kw", "hostname r1\nip access-list role-based RB\n 10 permit tcp\n", "role-based"),
    ("mlt", "hostname r1\nip access-list match-local-traffic\n", "match-local-traffic"),
    ("mlt6", "hostname r1\nipv6 access-list match-local-traffic\n", "match-local-traffic"),
    ("nested", "hostname r1\ninterface Vlan1\n ip access-list X\n  10 permit ip any any\n", "X"),
    ("asa+nx", "hostname r1\naccess-list X extended permit ip any any\nip access-list X\n  10 permit ip any any\n", "X"),
    ("nx+ios-same", "hostname r1\nip access-list X\n  10 permit ip any any\nip access-list extended X\n permit ip any any\n",
     "X"),
    ("client", "hostname r1\nip access-list X client a b\n  10 permit ip any any\n", "X"),
    ("nx-v4+v6", "hostname r1\nip access-list X\n  10 deny ip any any\nipv6 access-list X\n  permit ipv6 any any\n", "X"),
]
HB_LINES = [(["permit ip 192.0.2.0 0.0.0.255 any"], q4()), (["permit 6 any any"], q4("tcp", 80)),
            (["permit tcp any any eq 80 443"], q4("tcp", 443)), (["10 permit ip any any"], q4())]
K_KINDS = ["nxos", "nxos-ipv6", "nxos-ipv4", "nxos-ip"]
STAY_KINDS = {"standard", "extended", "ipv6", "asa-extended", "asa-standard", "asa"}
ASA_P4_TEXT = ("ASA Version 9.12(4)30\nhostname fw1\naccess-list alert-interval 300\naccess-list 10 standard permit "
               "192.168.0.0 255.255.0.0\naccess-list 101 extended permit ip 192.0.2.0 255.255.255.0 any\naccess-list 101 "
               "extended deny ip any any\naccess-list R remark only a remark\naccess-list T extended permit tcp any4 any4 "
               "eq 631\naccess-list T extended deny ip any any\n")
# 2.1 rows the contract does not print in full: not captured (see NOT_CAPTURED in the golden)
NOT_CAPTURED = {
    "N2-N4": "2.1 prints 'Config with platform nxos, any name, even an IOS-form list', not the texts nor the names",
    "I-ask-v6e": "2.1 prints 'I-ask-v6d, v6e | V6-NOSEQ asked tcp 22' with one input for two rows; what v6e differs by is "
                 "not printed",
    "H1, H6, H10": "2.1 prints '[... \"192.0.2.0/24\" ...]', not the lines",
    "H4, H5": "2.1 prints 'addrgroup, portgroup in an extended line', not the lines",
    "H8": "2.1 prints only the word '192.0.2.0/255.255.255.0', not the line",
    "IP-others": "2.1 prints 'IP(\"192.0.2.0/24\") and other prefixes'; only the first is printed",
}


def golden_inputs() -> list[dict[str, Any]]:
    """Every row of 18.4, inputs only, in a fixed order. The capture script adds the outcomes."""
    rows: list[dict[str, Any]] = []

    def add(case: str, source: str, **kw: Any) -> None:
        r: dict[str, Any] = {"case": case, "source": source}
        r.update(kw)
        rows.append(r)

    # G-2.1 (the K rows are G-K too)
    for p in ("nxos", "cisco_nxos", "nx-os"):
        add(f"N1-{p}", "load", text=FX_I, platform=p, call="acl", name="ACL-WEB")
    for plat in ("ios", "iosxe"):
        for n in ("ACL-WEB", "ACL-GRP", "EMPTY", "NOPE", "MDS-LIST", "10"):
            add(f"I-{plat}-{n}", "load", text=FX_I, platform=plat, call="acl", name=n)
    add("I-ios-V6-MGMT", "load", text=FX_I, platform="ios", call="acl", name="V6-MGMT")
    for case, n, qq in (("I-ask-v6", "V6-MGMT", q6("tcp", 22)), ("I-ask-v6b", "V6-NOSTAT", q6("tcp", 22)),
                        ("I-ask-v6c", "V6-NOSTAT", q6()), ("I-ask-v6d", "V6-NOSEQ", q6("tcp", 22)),
                        ("I-ask-v6f", "V6-GRP", q6()), ("I-ask-v6g", "V6-ICMP", q6("icmp")),
                        ("I-ask-v6h", "V6-NOSEQ", q4()), ("I-ask-v6i", "V6-NOSEQ", q6("udp", 53))):
        add(case, "load", text=FX_I, platform="ios", call="permits", name=n, question=list(qq))
    for case, kind, lines, qq in (("H2", "extended", ["10 permit ip 192.0.2.0/24 any"], q4()),
                                  ("H3", "extended", ["permit ip 192.0.2.0 0.0.0.255 any"], q4()),
                                  ("H7", "extended", ["statistics per-entry"], q4()),
                                  ("H11", "ipv6", ["10 permit ipv6 any any"], q6()),
                                  ("H12", "ipv6", ["permit ipv6 2001:db8::/32 any"], q6("tcp", 80)),
                                  ("H13", "ipv6", ["permit ipv6 addrgroup G6 any"], q6()),
                                  ("H14", "ipv6", ["permit icmp any any nd-na"], q6("icmp"))):
        add(case, "hand", name="H", kind=kind, lines=lines, call="permits", question=list(qq))
    for kind in K_KINDS:
        add(f"K-{kind}", "hand", name="K", kind=kind, lines=["10 permit ip 192.0.2.0/24 any"], call="permits",
            question=list(q4()))
        add(f"K2-{kind}", "hand", name="K", kind=kind, lines=["permit ip 192.0.2.0 0.0.0.255 any"], call="permits",
            question=list(q4()))
        add(f"K3-{kind}", "hand", name="K", kind=kind, lines=["permit ip any any"], call="permits", question=list(q6()))
    add("IP-1", "ip", text="192.0.2.0/24", call="IP")
    add("Z1", "hand", name="Z", kind="nxos", lines=["10 permit ip any any"], call="vars")
    add("Z2", "hand", name="Z", kind="nxos", lines=["10 permit ip any any"], call="pickle")
    # G-HEAD
    for shape, text, n in HEAD_SHAPES:
        for plat in ("ios", "iosxe", "asa"):
            add(f"G-HEAD-{shape}-{plat}", "config", text=text, platform=plat, device="r1", call="acl", name=n)
    # G-HB
    for kind in ("nxos", "nxos-ipv6"):
        for k, (lines, qq) in enumerate(HB_LINES, 1):
            add(f"G-HB-{kind}-{k}", "hand", name="H", kind=kind, lines=list(lines), call="permits", question=list(qq))
    # G-P4-nxos and G-T71-nxos
    add("G-P4-nxos", "config", text=ASA_P4_TEXT, platform="nxos", device="fw1", call="acl", name="T")
    add("G-T71-nxos", "config", text="access-list T extended permit ip any any\n", platform="nxos", device="fw1",
        call="acl", name="T")
    # G-NUM (2.3)
    for num in ("47", "6", "0"):
        for proto, port in (("ip", 0), ("tcp", 80), ("icmp", 0)):
            add(f"G-NUM-{num}-{proto}", "hand", name="H", kind="extended", lines=[f"permit {num} any any"],
                call="permits", question=list(q4(proto, port)))
    # G-C
    rows.extend(case_row(c) for c in CASES)
    # S: hand-built lists of other kinds, a sample from the existing goldens (21), and two of kind filter*
    for f in ("asa_today.json", "ipv6_today.json"):
        for r in json.loads((HERE / "acl_golden" / f).read_text(encoding="utf-8"))["rows"]:
            if r["source"] == "hand" and r.get("kind") in STAY_KINDS and "question" in r:
                add(f"S-{f.split('_')[0]}-{r['case']}", "hand", name=r["name"], kind=r["kind"], lines=list(r["lines"]),
                    call="permits", question=list(r["question"]))
    for kind in ("filter", "filter-inet6"):
        for k, (lines, qq) in enumerate(HB_LINES, 1):
            add(f"S-{kind}-{k}", "hand", name="H", kind=kind, lines=list(lines), call="permits", question=list(qq))
    return rows


def nx_on_ios(name: str, dev: str, platform: str) -> str:
    return m("N-NX-ON-IOS", name=name, dev=dev, platform=platform)


ACL_WEB_NX = ["20 permit tcp 192.0.2.0/24 198.51.100.10/32 eq www",
              "30 permit tcp 192.0.2.0 0.0.0.255 host 198.51.100.11 eq 443", "40 permit udp any any eq domain",
              "50 permit icmp any any echo", "60 deny ip any any log"]
EXPECTED_C = {f"G-{c[0]}": c[5] for c in CASES}


def moved(case: str) -> str | None:
    """18.1 and 18.4: the new outcome of a row that moves (in the form of row_text); None for a row that stays."""
    if case.startswith("N1-"):  # L8 and _entries_nx on FX-I (derived here: 18.1 item 1 says "the list")
        return ACL("Acl(ACL-WEB, nxos, 5 lines)", ACL_WEB_NX)
    for plat in ("ios", "iosxe"):
        for n in ("ACL-WEB", "ACL-GRP"):
            if case == f"I-{plat}-{n}":
                return nx_on_ios(n, "sample-sw1", plat)
        if case == f"G-HEAD-digits-{plat}":
            return nx_on_ios("10", "r1", plat)
    table = {
        "K-nxos": P(1, "10 permit ip 192.0.2.0/24 any"),
        "K3-nxos": m("N-V4ASK", name="K"),
        "K-nxos-ipv6": m("M-V6ASK", name="K"),
        "K2-nxos-ipv6": m("M-V6ASK", name="K"),
        "K3-nxos-ipv6": m("M-PROTO", word="ip", line="permit ip any any"),
        "G-HB-nxos-3": m("M-WORD", word="443", line="permit tcp any any eq 80 443"),
        "G-HB-nxos-4": P(1, "10 permit ip any any"),
        "G-P4-nxos": m("M-ASA-ON-NX", name="T", kind="extended", dev="fw1"),
        "G-T71-nxos": m("M-ASA-ON-NX", name="T", kind="extended", dev="fw1"),
    }
    for k in range(1, 5):
        table[f"G-HB-nxos-ipv6-{k}"] = m("M-V6ASK", name="H")
    for proto in ("ip", "tcp", "icmp"):  # DESIGN.md 90.62 section 12: an Acl built by hand is on the IOS path
        table[f"G-NUM-0-{proto}"] = ("AclError: Line 'permit 0 any any' of H names the protocol number 0. "
                                     "The access-list test does not know what the device makes of it.")
    if case in table:
        return table[case]
    if case in EXPECTED_C and case[2:] not in UNCHANGED:
        return EXPECTED_C[case]
    return None


def test_golden_shape() -> None:
    """18.4: every row in order, made from the code of d56f736, LF only, the rows not printed in full named."""
    g = _golden()
    assert (g["acl_sha256"], g["made_from"]) == (ACL_SHA256, MADE_FROM)
    assert g["not_captured"] == NOT_CAPTURED
    want = golden_inputs()
    assert [r["case"] for r in g["rows"]] == [r["case"] for r in want]
    for r, w in zip(g["rows"], want):
        assert {k: v for k, v in r.items() if k != "outcome"} == w, r["case"]
    assert b"\r" not in GOLDEN.read_bytes()


def test_golden_rows_that_stay(tmp_path: Path) -> None:
    """18.2: every row not listed in 18.1 or 18.4 as moving gives its captured outcome word for word."""
    bad = []
    for row in _golden()["rows"]:
        if moved(row["case"]) is not None:
            continue
        got = run_row(row, tmp_path)
        if got != row["outcome"]:
            bad.append((row["case"], row["outcome"], got))
    assert not bad, bad


def test_golden_rows_that_move(tmp_path: Path) -> None:
    """18.1, 18.4: each moving row gives the new outcome written by hand (for G-C rows, section 20)."""
    bad = []
    rows = _golden()["rows"]
    for row in rows:
        want = moved(row["case"])
        if want is None:
            continue
        got = row_text(run_row(row, tmp_path))
        if got != want:
            bad.append((row["case"], want, got))
    assert not bad, f"{len(bad)} rows: {bad[:5]}"


def test_golden_unchanged_c_rows_equal_their_case(tmp_path: Path) -> None:
    """18.4: C106 to C108, C116, C222 are 'unchanged': the captured outcome is the outcome section 20 writes."""
    for row in _golden()["rows"]:
        if row["case"][2:] in UNCHANGED:
            assert row_text(row["outcome"]) == EXPECTED_C[row["case"]], row["case"]


def test_junos_sample_stays() -> None:
    """21: a sample of the Junos golden (first 20 configurations, first 5 questions each) does not move."""
    g = json.loads((HERE / "acl_golden" / "junos_inet.json").read_text(encoding="utf-8"))
    bad = []
    for x in g["configs"][:20]:
        c = cfg(x["text"], "junos", "lab1")
        for qq, out in x["rows"][:5]:
            got = outcome_of(lambda: acl(c, x["filter"]).permits(IP(qq[0]), IP(qq[1]), port=qq[2], protocol=qq[3],
                                                                  src_port=qq[4]))
            if got != out:
                bad.append((x["filter"], qq, out, got))
    assert not bad, bad


# ============================================================== the second evaluator (21)

PROTO4 = {"ahp", "eigrp", "esp", "gre", "icmp", "igmp", "ip", "nos", "ospf", "pcp", "pim", "tcp", "udp"}
PROTO6 = {"ahp", "esp", "icmp", "ipv6", "pcp", "sctp", "tcp", "udp"}
EXT6 = {"43", "44", "51", "60", "135", "139", "140", "253", "254"}
NX_TCP = {"bgp": 179, "chargen": 19, "cmd": 514, "daytime": 13, "discard": 9, "domain": 53, "echo": 7, "exec": 512,
          "finger": 79, "ftp": 21, "ftp-data": 20, "ident": 113, "irc": 194, "klogin": 543, "kshell": 544, "login": 513,
          "lpd": 515, "nntp": 119, "pim-auto-rp": 496, "smtp": 25, "sunrpc": 111, "tacacs": 49, "talk": 517,
          "telnet": 23, "time": 37, "whois": 43, "www": 80}
NX_UDP = {"biff": 512, "bootpc": 68, "bootps": 67, "discard": 9, "dnsix": 195, "domain": 53, "echo": 7,
          "mobile-ip": 434, "nameserver": 42, "netbios-dgm": 138, "netbios-ns": 137, "netbios-ss": 139, "ntp": 123,
          "pim-auto-rp": 496, "snmp": 161, "snmptrap": 162, "sunrpc": 111, "syslog": 514, "tacacs": 49, "talk": 517,
          "tftp": 69, "time": 37, "who": 513, "xdmcp": 177}
NX_DOUBT = {"gopher", "hostname", "pop2", "pop3", "uucp", "drip", "isakmp", "non500-isakmp", "rip"}
ICMP4 = set("""administratively-prohibited alternate-address conversion-error dod-host-prohibited dod-net-prohibited echo
echo-reply general-parameter-problem host-isolated host-precedence-unreachable host-redirect host-tos-redirect
host-tos-unreachable host-unknown host-unreachable information-reply information-request mask-reply mask-request
mobile-redirect net-redirect net-tos-redirect net-tos-unreachable net-unreachable network-unknown no-room-for-option
option-missing packet-too-big parameter-problem port-unreachable precedence-unreachable protocol-unreachable
reassembly-timeout redirect router-advertisement router-solicitation source-quench source-route-failed time-exceeded
timestamp-reply timestamp-request traceroute ttl-exceeded unreachable""".split())
ICMP6 = set("""beyond-scope destination-unreachable echo-reply echo-request header hop-limit mld-query mld-reduction
mld-report nd-na nd-ns next-header no-admin no-route packet-too-big parameter-option parameter-problem port-unreachable
reassembly-timeout redirect renum-command renum-result renum-seq-number router-advertisement router-renumbering
router-solicitation time-exceeded unreachable""".split())
IGMP_MSG = {"dvmrp", "host-query", "host-report", "pim", "trace"}
FLAGS = {"ack", "fin", "psh", "rst", "syn", "urg"}
PORT_WORDS = {"eq", "neq", "gt", "lt", "range", "portgroup"}


def test_tables_as_typed() -> None:
    """12.2, F14, F31: 27 and 24 port names, 9 doubted, 44 and 28 ICMP names."""
    assert (len(NX_TCP), len(NX_UDP), len(NX_DOUBT), len(ICMP4), len(ICMP6)) == (27, 24, 9, 44, 28)
    assert not (NX_DOUBT & (set(NX_TCP) | set(NX_UDP)))


def digits(w: str) -> bool:
    return w != "" and all("0" <= ch <= "9" for ch in w)


def number(w: str, top: int) -> int | None:
    """N-D32: ASCII digits, no sign, no leading zero ('0' alone is a number), at most top."""
    if not digits(w) or (len(w) > 1 and w[0] == "0") or int(w) > top:
        return None
    return int(w)


def seq_ok(w: str) -> bool:
    n = number(w, 4294967295)
    return n is not None and n >= 1


def addr_value(w: str | None, v6: bool) -> int | None:
    if w is None or "/" in w or "%" in w:
        return None
    try:
        return int(ipaddress.IPv6Address(w)) if v6 else int(ipaddress.IPv4Address(w))
    except ValueError:
        return None


class Refused(Exception):
    def __init__(self, code: str, **kw: Any) -> None:
        super().__init__(code)
        self.code = code
        self.text = m(code, **kw)


Groups = dict[str, list[tuple[str, list[str]]]]


class Entry:
    def __init__(self) -> None:
        self.action = ""
        self.pw = ""  # the protocol as written
        self.eff = ""  # ip, tcp, udp, icmp or other
        self.ext = False
        self.src: list[tuple[int, int]] = []
        self.dst: list[tuple[int, int]] = []
        self.sp: list[tuple[str, int, int]] | None = None
        self.dp: list[tuple[str, int, int]] | None = None
        self.msg: str | None = None
        self.notsure: list[str] = []


class Reader:
    """E1 to E12 and section 11, for one entry. Every word is read before the entry is judged (N-D8)."""

    def __init__(self, line: str, kind: str, name: str, groups: Groups) -> None:
        self.line, self.name, self.groups = line, name, groups
        self.w = line.split()
        self.i = 0
        self.v6 = kind == "nxos-ipv6"
        self.bits = 128 if self.v6 else 32

    def peek(self) -> str | None:
        return self.w[self.i] if self.i < len(self.w) else None

    def take(self) -> str:
        if self.i >= len(self.w):
            raise Refused("M-SHORT", line=self.line)
        self.i += 1
        return self.w[self.i - 1]

    def no(self, code: str, **kw: Any) -> Refused:
        return Refused(code, line=self.line, **kw)

    def parse(self) -> Entry:
        e = Entry()
        w0 = self.peek()
        if w0 is not None and digits(w0):
            self.i += 1
        if self.peek() not in ("permit", "deny"):
            raise self.no("M-LINE")
        e.action = self.take()
        pw = e.pw = self.take()
        if pw in (PROTO6 if self.v6 else PROTO4):
            bynum = False
            e.eff = {"ip": "ip", "ipv6": "ip", "tcp": "tcp", "udp": "udp", "icmp": "icmp"}.get(pw, "other")
        else:
            n = number(pw, 255)
            if n is None or n == 0:
                raise self.no("M-PROTO", word=pw)
            bynum = True
            e.eff = ({6: "tcp", 17: "udp", 58: "icmp"} if self.v6 else {1: "icmp", 6: "tcp", 17: "udp"}).get(n, "other")
        e.ext = self.v6 and (pw == "ahp" or (bynum and pw in EXT6))
        ported = not bynum and pw in (("tcp", "udp", "sctp") if self.v6 else ("tcp", "udp"))
        e.src = self.address()
        e.sp = self.ports(bynum, ported, pw)
        e.dst = self.address()
        e.dp = self.ports(bynum, ported, pw)
        if not bynum and pw == "icmp":
            e.msg = self.icmp()
        if not bynum and pw == "igmp":
            self.igmp()
        e.notsure = self.options(pw, bynum, e.sp is not None or e.dp is not None)
        return e

    def address(self) -> list[tuple[int, int]]:
        full = (1 << self.bits) - 1
        w = self.take()
        if w == "any":
            return [(0, full)]
        if w == "host":
            a = self.take()
            v = addr_value(a, self.v6)
            if v is None:
                raise self.no("M-ADDR", word=a)
            return [(v, 0)]
        if w == "addrgroup":
            return self.group(self.take(), "ipv6 address" if self.v6 else "ip address")
        if "/" in w:
            a, _, ln = w.partition("/")
            v, n = addr_value(a, self.v6), number(ln, self.bits)
            if v is None or n is None:
                raise self.no("M-ADDR", word=w)
            wild = (1 << (self.bits - n)) - 1
            if v & wild:
                raise self.no("N-PREFIX-BITS", word=w)
            return [(v, wild)]
        v = addr_value(w, self.v6)
        if v is None:
            raise self.no("M-ADDR", word=w)
        nx = self.peek()
        wv = addr_value(nx, self.v6)
        if wv is None:
            raise self.no("M-ADDR", word=w)
        self.i += 1
        if v & wv:
            raise self.no("N-WILD-BITS", word=f"{w} {nx}")
        return [(v, wv)]

    def port(self, w: str, pw: str) -> int:
        if digits(w):
            n = number(w, 65535)
            if n is None:
                raise self.no("M-PORT", word=w)
            return n
        if w in NX_DOUBT:
            raise self.no("N-PORTNAME-DOUBT", word=w)
        if pw == "tcp" and w in NX_TCP:
            return NX_TCP[w]
        if pw == "udp" and w in NX_UDP:
            return NX_UDP[w]
        raise self.no("M-PORT", word=w)

    def ports(self, bynum: bool, ported: bool, pw: str) -> list[tuple[str, int, int]] | None:
        w = self.peek()
        if bynum and w in PORT_WORDS:
            raise self.no("M-WORD", word=w)
        if not ported or w not in PORT_WORDS:
            return None
        self.i += 1
        if w == "portgroup":
            return self.group(self.take(), "ip port")  # type: ignore[return-value]
        if w == "range":
            a = self.take()
            pa = self.port(a, pw)
            b = self.take()
            pb = self.port(b, pw)
            if pa > pb:
                raise self.no("M-PORT", word=f"range {a} {b}")
            return [("range", pa, pb)]
        return [(w, self.port(self.take(), pw), 0)]

    def icmp(self) -> str | None:
        w = self.peek()
        if w is None:
            return None
        own, other = (ICMP6, ICMP4) if self.v6 else (ICMP4, ICMP6)
        if w in own:
            self.i += 1
            return w
        if digits(w):
            self.i += 1
            if number(w, 255) is None:
                raise self.no("M-WORD", word=w)
            c = self.peek()
            if c is not None and digits(c):
                self.i += 1
                if number(c, 255) is None:
                    raise self.no("M-WORD", word=c)
            return w
        if w in other:
            raise self.no("M-WORD", word=w)
        return None

    def igmp(self) -> None:
        w = self.peek()
        if w is None:
            return
        if w in IGMP_MSG:
            self.i += 1
        elif digits(w):
            self.i += 1
            if number(w, 15) is None:
                raise self.no("M-WORD", word=w)

    def options(self, pw: str, bynum: bool, ported: bool) -> list[str]:
        out: list[str] = []
        tcpn = not bynum and pw == "tcp"
        while self.peek() is not None:
            w = self.take()
            if w == "log":
                continue
            if w in ("dscp", "time-range") or (w == "precedence" and not self.v6) or (w == "flow-label" and self.v6):
                self.take()
            elif w == "fragments" and not ported:
                pass
            elif w == "packet-length":
                op = self.take()
                self.take()
                if op == "range":
                    self.take()
            elif (w in FLAGS or w == "established") and tcpn:
                pass
            elif w == "http-method" and tcpn and not self.v6:
                self.take()
                if self.peek() == "tcp-option-length":
                    self.i += 1
                    self.take()
                if self.peek() == "redirect":
                    self.i += 1
                    self.take()
            elif w == "udf" and not self.v6 and not bynum and pw == "ip":
                self.take()
                self.take()
                self.take()
            elif w == "route-tag" and not bynum and pw == ("ipv6" if self.v6 else "ip"):
                self.take()
            elif w == "all":
                pass
            else:
                raise self.no("M-WORD", word=w)
            out.append(w)
        return out

    def group(self, g: str, need: str) -> list[Any]:
        heads = self.groups.get(g, [])
        if not heads:
            raise self.no("N-NOGROUP", G=g)
        if len(heads) > 1:
            raise self.no("N-GROUPTWICE", G=g, kinds=", ".join(" ".join(h.split()[1:3]) for h, _ in heads))
        head, members = heads[0]
        kind = " ".join(head.split()[1:3])
        if kind != need:
            raise self.no("N-GROUPKIND", G=g, kind=kind, need=need)
        if not members:
            raise self.no("N-GROUPEMPTY", G=g)
        return [self.member(x, g, need) for x in members]

    def member(self, mem: str, g: str, need: str) -> Any:
        w = mem.split()
        bad = self.no("N-MEMBER", member=mem, G=g)
        if w and digits(w[0]):
            if not seq_ok(w[0]):
                raise bad
            w = w[1:]
        if need == "ip port":
            if len(w) == 2 and w[0] in ("eq", "neq", "gt", "lt"):
                p = number(w[1], 65535)
                if p is None:
                    raise bad
                return (w[0], p, 0)
            if len(w) == 3 and w[0] == "range":
                a, b = number(w[1], 65535), number(w[2], 65535)
                if a is None or b is None or a > b:
                    raise bad
                return ("range", a, b)
            raise bad
        v6 = need == "ipv6 address"
        bits = 128 if v6 else 32
        if len(w) == 2 and w[0] == "host":
            v = addr_value(w[1], v6)
            if v is None:
                raise bad
            return (v, 0)
        if len(w) == 1 and "/" in w[0]:
            a, _, ln = w[0].partition("/")
            v, n = addr_value(a, v6), number(ln, bits)
            if v is None or n is None:
                raise bad
            wild = (1 << (bits - n)) - 1
            if v & wild:
                raise self.no("N-MEMBER-BITS", member=mem, G=g)
            return (v, wild)
        if len(w) == 2:
            v, wv = addr_value(w[0], v6), addr_value(w[1], v6)
            if v is None or wv is None:
                raise bad
            if v & wv:
                raise self.no("N-MEMBER-WILD-BITS", member=mem, G=g)
            return (v, wv)
        raise bad


def in_net(x: int, nets: list[tuple[int, int]]) -> bool:
    return any((x & ~wild) == base for base, wild in nets)


def port_ok(x: int, tests: list[tuple[str, int, int]]) -> bool:
    for op, a, b in tests:
        if ((op == "eq" and x == a) or (op == "neq" and x != a) or (op == "gt" and x > a) or (op == "lt" and x < a)
                or (op == "range" and a <= x <= b)):
            return True
    return False


def ref_permits(kind: str, name: str, lines: list[str], groups: Groups, qq: Q) -> tuple[str, str]:
    """The model: (text, code) where code is 'answer' or the id of the refusal."""
    try:
        return ref_judge(kind, name, lines, groups, qq)
    except Refused as r:
        return r.text, r.code


def ref_judge(kind: str, name: str, lines: list[str], groups: Groups, qq: Q) -> tuple[str, str]:
    s, d, port, proto, sport = qq
    v6 = kind == "nxos-ipv6"
    if proto not in ("ip", "tcp", "udp", "icmp"):  # Q1
        raise Refused("R1", protocol=proto)
    if not v6 and (":" in s or ":" in d):  # Q2
        raise Refused("N-V4ASK", name=name)
    if v6 and not (":" in s and ":" in d):
        raise Refused("M-V6ASK", name=name)
    if v6:  # Q3
        for t in (s, d):
            if "%" in t:
                raise Refused("Z", ip=t)
    for p in (port, sport):  # Q4
        if type(p) is not int or not 0 <= p <= 65535:
            raise Refused("R4", p=p)
    if proto in ("ip", "icmp") and (port or sport):  # Q5
        raise Refused("R5")
    # S1 to S7
    entries: list[tuple[int, str]] = []
    prev = 0
    remark_since = False
    for k, line in enumerate(lines):
        w = line.split()
        if w == ["statistics", "per-entry"]:
            continue
        if w and (w[0] == "remark" or (digits(w[0]) and len(w) > 1 and w[1] == "remark")):
            if w[0] != "remark" and not seq_ok(w[0]):
                raise Refused("N-SEQ-BAD", word=w[0], line=line)
            remark_since = True
            continue
        if w in (["fragments", "permit-all"], ["fragments", "deny-all"]):
            continue
        if v6 and w in (["extension-header", "permit-all"], ["extension-header", "deny-all"]):
            raise Refused("N-EXTHDR-LIST", name=name, line=line)
        if w and digits(w[0]):
            if not seq_ok(w[0]):
                raise Refused("N-SEQ-BAD", word=w[0], line=line)
            n = int(w[0])
            remark_since = False
        else:
            if remark_since and any(x.split() and digits(x.split()[0]) for x in lines[k + 1:]):
                raise Refused("N-SEQ-GUESS", line=line, name=name)
            n = prev + 10
        if entries and n <= prev:
            raise Refused("N-SEQ-ORDER", name=name, above=lines[entries[-1][0]], a=prev, line=line, b=n)
        prev = n
        entries.append((k, line))
    if not entries:
        raise Refused("N-EMPTY", name=name)
    si = int(ipaddress.ip_address(s))
    di = int(ipaddress.ip_address(d))
    tail = TAIL_ICMP if proto == "icmp" else TAIL_IP
    for k, line in entries:
        e = Reader(line, kind, name, groups).parse()
        if not (in_net(si, e.src) and in_net(di, e.dst)):  # J1
            continue
        if e.ext:  # J2
            raise Refused("N-EXTHDR-PROTO", line=line, name=name, word=e.pw)
        if e.eff != "ip" and e.eff != proto:  # J3
            if proto == "ip":
                raise Refused("M-ONLY", line=line, name=name, proto=e.pw)
            continue
        if e.msg is not None and proto == "icmp":  # J4
            raise Refused("M-ICMP", line=line, name=name, kind=e.msg)
        fail = False
        for tests, val, which in ((e.sp, sport, "src_port"), (e.dp, port, "port")):  # J5
            if tests is not None:
                if val == 0:
                    raise Refused("M-BYPORT", line=line, name=name, which=which)
                if not port_ok(val, tests):
                    fail = True
                    break
        if fail:
            continue
        if e.notsure:  # J6
            raise Refused("N-NOTSURE", line=line, name=name, word=e.notsure[0])
        if v6 and proto in ("icmp", "ip"):  # J7
            raise Refused("N-ND6", line=line, name=name, tail=tail)
        return (P if e.action == "permit" else D)(k + 1, line), "answer"  # J8
    if v6 and proto in ("icmp", "ip"):
        raise Refused("N-END6", name=name, tail=tail)
    return IMPLICIT, "answer"


def ref_entries(raw: list[str]) -> list[str]:
    """_entries_nx (section 8): words joined by one space, statistics dropped, remarks dropped when every entry has a
    written number."""
    kept = [" ".join(x.split()) for x in raw]
    kept = [x for x in kept if x.split() != ["statistics", "per-entry"]]

    def remark(x: str) -> bool:
        w = x.split()
        return bool(w) and (w[0] == "remark" or (len(w) > 1 and w[1] == "remark" and seq_ok(w[0])))

    special = (["fragments", "permit-all"], ["fragments", "deny-all"], ["extension-header", "permit-all"],
               ["extension-header", "deny-all"])
    ents = [x for x in kept if not remark(x) and x.split() not in special]
    if all(x.split() and digits(x.split()[0]) for x in ents):
        kept = [x for x in kept if not remark(x)]
    return kept


def test_ref_agrees_with_every_hand_case() -> None:
    """The model gives the answer of section 20 on every hand-built case of the NX-OS kinds and on the fixtures it can
    read (one list, no acl() step). Tests the model only, so it passes today."""
    fx = {"nx1": FX_N1, "nx2": FX_N2}
    bad = []
    for cid, src, call, name, qq, want in CASES:
        if call not in ("ask", "pickle_ask"):
            continue
        if src[0] == "hand" and src[1] in ("nxos", "nxos-ipv6"):
            got = ref_permits(src[1], name, list(src[2]), {}, qq)[0]
        elif src[0] == "config" and src[3] in fx:
            text = fx[src[3]]
            kind, lines, groups = read_fixture(text, name)
            got = ref_permits(kind, name, ref_entries(lines), groups, qq)[0]
        else:
            continue
        if got != want:
            bad.append((cid, want, got))
    assert not bad, bad


def read_fixture(text: str, name: str) -> tuple[str, list[str], Groups]:
    """The block of NAME and the four-word group heads of a flat fixture (two levels, indent two)."""
    kind, lines, groups = "", [], {}  # type: ignore[var-annotated]
    cur: list[str] | None = None
    for raw in text.splitlines():
        if raw[:1] not in (" ", "\t"):
            w = raw.split()
            cur = None
            if w[:2] in (["ip", "access-list"], ["ipv6", "access-list"]) and len(w) == 3 and w[2] == name:
                kind = "nxos" if w[0] == "ip" else "nxos-ipv6"
                cur = lines
            elif len(w) == 4 and w[0] == "object-group":
                cur = []
                groups.setdefault(w[3], []).append((raw, cur))
        elif cur is not None:
            cur.append(raw.strip())
    return kind, lines, groups


# ---- the generator

SEED = 90542026
N_CONFIGS = 500
Q_PER = 14
V4_POOL = ["192.0.2.0", "192.0.2.1", "192.0.2.5", "192.0.2.16", "192.0.2.48", "192.0.2.49", "192.0.2.130",
           "192.0.2.255", "198.51.100.1", "198.51.100.10", "198.51.100.20", "203.0.113.5", "203.0.113.200"]
V6_POOL = ["2001:db8::1", "2001:db8::2", "2001:db8::abcd", "2001:db8::1:0", "2001:db8:1::1", "2001:db8:1::abcd",
           "2001:db8:a::5", "2001:db8:2::10", "2001:db8:dead::1", "2001:db8:7::abcd"]
V4_ADDR = [("any", ""), ("any", ""), ("host 192.0.2.5", "host"), ("host 198.51.100.10", "host"), ("192.0.2.0/24", "pfx"),
           ("192.0.2.16/28", "pfx"), ("198.51.100.0/24", "pfx"), ("203.0.113.0/25", "pfx"), ("0.0.0.0/0", "pfx"),
           ("192.0.2.0 0.0.0.255", "wild"), ("198.51.100.0 0.0.0.15", "wild"), ("192.0.2.0 0.0.0.240", "wild-odd"),
           ("192.0.2.1 0.0.0.254", "wild-odd"), ("0.0.2.0 255.255.0.255", "wild-odd")]
V4_BAD = ["192.0.2.5/24", "192.0.2.77 0.0.0.255", "192.0.2.0/024", "192.0.2.0/33", "host 192.0.2.300",
          "2001:db8::1/64", "host 2001:db8::1", "portgroup"]
V6_ADDR = [("any", ""), ("any", ""), ("host 2001:db8::1", "host"), ("host 2001:db8:1::abcd", "host"),
           ("2001:db8::/32", "pfx"), ("2001:db8::/64", "pfx"), ("2001:db8:1::/48", "pfx"), ("2001:db8:a::/48", "pfx"),
           ("::/0", "pfx"), ("2001:db8:: ::ffff", "wild6"), ("2001:db8::abcd 0:0:ffff::", "wild6-odd"),
           ("2001:db8:: 0:0:ffff::ffff", "wild6-odd")]
V6_BAD = ["2001:db8::1/64", "2001:db8::1 ::ffff", "host 192.0.2.1", "192.0.2.0/24", "2001:db8::/129"]
V4_MEM = ["host 192.0.2.5", "198.51.100.16/28", "203.0.113.0 0.0.0.255", "192.0.2.0 0.0.0.240", "192.0.2.128/25"]
V4_MEM_BAD = ["host server-a", "198.51.100.5/24", "192.0.2.16 0.0.0.240", "192.0.2.0/024", "eq 80", "0 host 192.0.2.1"]
V6_MEM = ["host 2001:db8:1::1", "2001:db8:2::/64", "2001:db8::abcd 0:0:ffff::", "2001:db8:a::/48"]
V6_MEM_BAD = ["2001:db8::1/64", "2001:db8::1 ::ffff", "host 192.0.2.1"]
PORT_MEM = ["eq 80", "eq 443", "range 8080 8090", "neq 22", "gt 1023", "lt 1024", "eq 53"]
PORT_MEM_BAD = ["eq www", "eq 080", "range 90 80", "eq 70000", "host 192.0.2.1"]
OPTIONS = ["dscp af11", "time-range WORK", "packet-length eq 100", "packet-length range 100 200", "all", "fragments",
           "precedence critical", "flow-label 5", "established", "syn", "ack", "http-method get",
           "http-method get tcp-option-length 4 redirect eth1", "udf U 0x1 0xff", "route-tag default-route",
           "vlan 10", "ttl 5", "capture session 1", "redirect eth1", "tcp-flags-mask 2", "log extra", "dscp"]


class Gen:
    """One random NX-OS configuration with one list, and its questions (seeded, so every run is the same)."""

    def __init__(self, rnd: random.Random, k: int) -> None:
        self.r = rnd
        self.v6 = k % 2 == 1
        self.kind = "nxos-ipv6" if self.v6 else "nxos"
        self.groups: Groups = {}
        self.text: list[str] = []
        self.tags: dict[str, set[str]] = {}

    def pick(self, xs: list[Any]) -> Any:
        return xs[self.r.randrange(len(xs))]

    def chance(self, p: float) -> bool:
        return self.r.random() < p

    def add_group(self, name: str, kind: str, members: list[str]) -> None:
        head = f"object-group {kind} {name}"
        self.text.append(head)
        self.text.extend(f"  {x}" for x in members)
        self.groups.setdefault(name, []).append((head, list(members)))

    def members(self, good: list[str], badl: list[str]) -> list[str]:
        out = []
        for j in range(self.r.randint(1, 3)):
            mem = self.pick(badl) if self.chance(0.025) else self.pick(good)
            out.append(f"{(j + 1) * 10} {mem}" if self.chance(0.6) and not mem.startswith("0 ") else mem)
        return out

    def make_groups(self) -> None:
        fam = "ipv6 address" if self.v6 else "ip address"
        good, badl = (V6_MEM, V6_MEM_BAD) if self.v6 else (V4_MEM, V4_MEM_BAD)
        self.add_group("A1", fam, self.members(good, badl))
        self.add_group("A2", fam, self.members(good, badl))
        self.add_group("P1", "ip port", self.members(PORT_MEM, PORT_MEM_BAD))
        self.add_group("P2", "ip port", self.members(PORT_MEM, PORT_MEM_BAD))
        if self.chance(0.3):
            self.add_group("AX", "ip address" if self.v6 else "ipv6 address", ["host 2001:db8::1" if not self.v6
                                                                                else "host 192.0.2.1"])
        if self.chance(0.3):
            self.add_group("AE", fam, [])
        if self.chance(0.3):
            self.add_group("AT", fam, [self.pick(good)])
            self.add_group("AT", "ip port", ["eq 80"])

    def addr(self, tags: set[str]) -> str:
        if self.chance(0.12):
            g = self.pick(["A1", "A2"] * 6 + ["AX", "AE", "AT", "MISSING"])
            tags.add("group")
            return f"addrgroup {g}"
        if self.chance(0.015):
            return str(self.pick(V6_BAD if self.v6 else V4_BAD))
        t, tag = self.pick(V6_ADDR if self.v6 else V4_ADDR)
        if tag:
            tags.add(tag)
        return str(t)

    def port_name(self, pw: str) -> str:
        if self.chance(0.03):
            return str(self.pick(["pop3", "gopher", "rip", "drip", "non500-isakmp"]))
        if self.chance(0.04):
            return str(self.pick(["pop3", "gopher", "isakmp", "rip", "bgp", "netbios-ss", "ssh", "http", "080", "70000"]))
        if pw == "tcp" and self.chance(0.3):
            return str(self.pick(["www", "smtp", "telnet", "bgp", "ftp"]))
        if pw == "udp" and self.chance(0.3):
            return str(self.pick(["domain", "ntp", "snmp", "tacacs", "syslog"]))
        return str(self.pick([22, 25, 53, 80, 443, 1023, 1024, 2905]))

    def port_side(self, pw: str, tags: set[str]) -> str:
        if not self.chance(0.45):
            return ""
        op = self.pick(["eq", "eq", "neq", "gt", "lt", "range", "portgroup", "portgroup"])
        if op == "portgroup":
            tags.add("portgroup")
            return f" portgroup {self.pick(['P1', 'P2'] * 5 + ['MISSING', 'A1'])}"
        if op == "range":
            a, b = self.pick([(1000, 1010), (80, 443), (20, 25), (90, 80)])
            return f" range {a} {b}"
        tags.add("port")
        return f" {op} {self.port_name(pw)}"

    def entry(self) -> tuple[str, set[str]]:
        tags: set[str] = set()
        if self.v6:
            protos = ["ipv6"] * 16 + ["tcp"] * 16 + ["udp"] * 12 + ["icmp"] * 8 + ["6", "17", "58", "1", "51", "ahp",
                                                                                    "sctp", "esp", "ip", "icmp6"]
        else:
            protos = ["ip"] * 16 + ["tcp"] * 16 + ["udp"] * 12 + ["icmp"] * 8 + ["6", "17", "1", "58", "47", "gre",
                                                                                 "igmp", "pim", "0", "06", "sctp"]
        pw = str(self.pick(protos)) if self.chance(0.6) else str(self.pick(protos[:52]))
        if not digits(pw):
            tags.add(f"proto-{pw}")
        else:
            tags.add("proto-number")
        ported = pw in (("tcp", "udp", "sctp") if self.v6 else ("tcp", "udp"))
        s = self.addr(tags)
        sp = self.port_side(pw, tags) if ported and self.chance(0.6) else ""
        d = self.addr(tags)
        dp = self.port_side(pw, tags) if ported else ""
        if digits(pw) and self.chance(0.08):
            dp = " eq 80"
        if pw == "ip" and self.chance(0.04):
            dp = " eq 80"
        body = f"{self.pick(['permit', 'permit', 'deny'])} {pw} {s}{sp} {d}{dp}"
        if pw == "icmp" and self.chance(0.35):
            own = ["nd-na", "nd-ns", "echo-request", "router-advertisement"] if self.v6 else ["echo", "echo-reply",
                                                                                           "unreachable", "redirect"]
            body += " " + str(self.pick(own + ["8", "8 0", "256", "08", "echo" if self.v6 else "nd-na"]))
            tags.add("icmp-msg")
        if pw == "igmp" and self.chance(0.5):
            body += " " + str(self.pick(["host-query", "3", "16"]))
        if self.chance(0.15):
            fit = ["dscp af11", "time-range WORK", "packet-length eq 100", "packet-length range 100 200", "all"]
            fit += ["flow-label 5"] if self.v6 else ["precedence critical"]
            fit += [] if (sp or dp) else ["fragments"]
            if pw == "tcp":
                fit += ["established", "syn", "ack"] + ([] if self.v6 else ["http-method get",
                                                                            "http-method get tcp-option-length 4 redirect eth1"])
            if pw == ("ipv6" if self.v6 else "ip"):
                fit += ["route-tag default-route"] + ([] if self.v6 else ["udf U 0x1 0xff"])
            for _ in range(self.r.randint(1, 2)):
                body += " " + str(self.pick(fit if self.chance(0.75) else OPTIONS))
            tags.add("option")
        if self.chance(0.12):
            body += " log"
            tags.add("log")
        return body, tags

    def make(self) -> tuple[str, str, list[str]]:
        self.text = ["hostname gen-nx"]
        self.make_groups()
        bodies = [self.entry() for _ in range(self.r.randint(2, 6))]
        mode = self.r.random()
        lines: list[str] = []
        if self.chance(0.2):
            lines.append("statistics per-entry")
        if self.chance(0.08):
            lines.append("fragments permit-all")
        if self.v6 and self.chance(0.02):
            lines.append("extension-header deny-all")
        num = 0
        for j, (body, tags) in enumerate(bodies):
            if self.chance(0.12):
                lines.append(f"{num + 5} remark note" if mode < 0.65 and self.chance(0.5) else "remark note")
            if mode < 0.65:
                num += self.r.randint(1, 20)
                n = str(num)
                if self.chance(0.015):
                    n = str(self.pick(["0", "010", "4294967296", str(max(1, num - 25))]))
                line = f"{n} {body}"
            elif mode < 0.8:
                line = body
            else:
                num += 10
                line = f"{max(1, num + self.r.randint(-12, 12))} {body}" if self.chance(0.5) else body
            lines.append(line)
            self.tags.setdefault(line, set()).update(tags)
        head = "ipv6 access-list L" if self.v6 else "ip access-list L"
        self.text.append(head)
        self.text.extend(f"  {x}" for x in lines)
        return "\n".join(self.text) + "\n", "L", lines

    def questions(self) -> list[Q]:
        out: list[Q] = []
        pool, other = (V6_POOL, V4_POOL) if self.v6 else (V4_POOL, V6_POOL)
        for _ in range(Q_PER):
            s = str(self.pick(pool if self.chance(0.97) else other))
            d = str(self.pick(pool))
            proto = str(self.pick(["ip", "ip", "tcp", "tcp", "udp", "udp", "icmp", "icmp"]))
            if self.chance(0.01):
                proto = "gre"
            port = sport = 0
            if proto in ("tcp", "udp"):
                port = int(self.pick([0, 22, 25, 53, 80, 80, 443, 443, 1005, 8085, 2905, 1023, 1024, 110]))
                sport = int(self.pick([0, 0, 0, 22, 23, 2000, 1023]))
            elif self.chance(0.02):
                port = 80
            out.append((s, d, port, proto, sport))
        return out


def generated() -> list[tuple[Gen, str, str, list[str], list[Q]]]:
    rnd = random.Random(SEED)
    out = []
    for k in range(N_CONFIGS):
        g = Gen(rnd, k)
        text, name, lines = g.make()
        out.append((g, text, name, lines, g.questions()))
    return out


def test_generator_reaches_what_it_must() -> None:
    """21: the generated lists reach IPv4 and IPv6 lists, both address forms, groups, options, sequence numbers, the
    neighbour-discovery rule and the end rules, with answers. Tests the generator and the model only."""
    codes: dict[str, int] = {}
    decided: dict[str, int] = {}
    v6_answers = {"tcp": 0, "udp": 0}
    for g, _text, name, lines, qs in generated():
        kept = ref_entries(lines)
        for qq in qs:
            text, code = ref_permits(g.kind, name, kept, g.groups, qq)
            codes[code] = codes.get(code, 0) + 1
            if code == "answer":
                key = ("v6 " if g.v6 else "v4 ") + ("end" if text.startswith("denied: ") else "line")
                decided[key] = decided.get(key, 0) + 1
                if g.v6:
                    v6_answers[qq[3]] = v6_answers.get(qq[3], 0) + 1
                if not text.startswith("denied: "):
                    line = text.split(": ", 1)[1]
                    for t in g.tags.get(line, set()):
                        decided[t] = decided.get(t, 0) + 1
    assert codes["answer"] >= 1500, (codes, decided)
    for key in ("v4 line", "v4 end", "v6 line", "v6 end"):
        assert decided.get(key, 0) >= 100, (key, decided)
    for tag in ("pfx", "wild", "wild-odd", "wild6", "wild6-odd", "host", "group", "portgroup", "port", "log",
                "proto-number"):  # an entry with another option never decides (J6): it is counted by N-NOTSURE below
        assert decided.get(tag, 0) >= 3, (tag, decided)
    assert v6_answers["tcp"] >= 100 and v6_answers["udp"] >= 100, v6_answers
    assert not set(v6_answers) - {"tcp", "udp"}, v6_answers  # 9.6, N-D25: no icmp or ip answer on nxos-ipv6
    for code in ("N-ND6", "N-END6", "N-NOTSURE", "M-WORD", "M-ONLY", "M-BYPORT", "M-ICMP", "N-SEQ-GUESS", "N-SEQ-ORDER",
                 "N-SEQ-BAD", "N-PORTNAME-DOUBT", "M-PORT", "N-PREFIX-BITS", "N-WILD-BITS", "N-MEMBER", "N-MEMBER-BITS",
                 "N-MEMBER-WILD-BITS", "N-NOGROUP", "N-GROUPKIND", "N-GROUPEMPTY", "N-GROUPTWICE", "N-EXTHDR-LIST",
                 "N-EXTHDR-PROTO", "M-PROTO", "M-ADDR", "N-V4ASK", "M-V6ASK", "R1", "R5"):
        assert codes.get(code, 0) >= 3, (code, codes)


def test_second_evaluator_against_the_real_test() -> None:
    """21: the model and permits agree on every generated question, through acl() and through a hand-built list of the
    same lines: equal answers, and for every refusal the same type and the same exact sentence."""
    t0 = time.monotonic()
    bad = []
    v6_answered = []
    for g, text, name, lines, qs in generated():
        kept = ref_entries(lines)
        try:
            a = acl(cfg(text, "nxos", "gen-nx"), name)
        except ValueError as e:
            bad.append((text, "acl() refused", type(e).__name__, str(e)))
            continue
        if (repr(a), list(a.lines)) != (f"Acl({name}, {g.kind}, {len(kept)} lines)", kept):
            bad.append((text, "acl()", repr(a), list(a.lines), kept))
            continue
        hand = Acl(name, g.kind, list(lines))
        for qq in qs:
            for lst, ls, groups in ((a, kept, g.groups), (hand, lines, {})):
                want = ref_permits(g.kind, name, ls, groups, qq)[0]
                got = ask_acl(lst, qq)
                if got != want:
                    bad.append((text, qq, "acl" if lst is a else "hand", want, got))
                if g.v6 and qq[3] in ("icmp", "ip") and not (got.startswith("AclError") or got.startswith("ValueError")):
                    v6_answered.append((text, qq, got))
    assert not v6_answered, v6_answered[:3]
    assert not bad, f"{len(bad)} differences; the first: {bad[:3]}"
    assert time.monotonic() - t0 < 120
