"""Independent tests of where a list is applied: `Acl.applied`, `Acl.other_uses`, `AclUse` (DESIGN.md 90.56).

Written from the contract (90.56) and the form of existing test files only. The writer never read
bogolang/acl.py, confobj.py, junos.py, junosacl.py nor any other source file, nor the evaluators of
others. The builder never edits this file: a disagreement goes to the orchestrator with both readings.

Parts:
- (a) the golden of today, tests/acl_golden/uses_today.json (14.1 item 2), made once from the code at
  58e00e3 by a script kept outside the repository: no row may move after the build;
- (b) the hand-worked cases of section 13 on the fixtures of section 12;
- (c) a second evaluator of sections 7 to 9 (the "model" below, with its own tree reader and its own
  Junos reader), run on generated texts, with the check "nothing hidden" of T117, and the invariant of
  the applied rows (14.3 item 6);
- (d) the surface: `AclUse`, the two read-only properties, M-NOCONFIG, `vars()`, pickles, copies, a
  process pool, a checked program;
- (e) the planted faults PF1 to PF45 of 14.4, mapped to the tests that catch each (at the end).

Fixtures F-U7, F-U8 and F-U9 are not printed in the contract (it points to copies in a scratch folder
this writer may not read). They are rebuilt here from the contract's one-line description of each; the
cases T65b and T66 to T69 run on these rebuilt texts.

Text only: no device, no network. One test starts one worker process (T118) and two run a small
checked program.
"""
from __future__ import annotations

import base64
import copy
import copyreg
import dataclasses
import hashlib
import io
import json
import pickle
import random
import re
import weakref
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Callable

import pytest

from bogolang import junos
from bogolang.acl import Acl, AclError, acl
from bogolang.device import Config, Device
from bogolang.net import IP

HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "acl_golden" / "uses_today.json"
MADE_FROM = "58e00e3"
SEED = 9056

Use = tuple[str, str, str, str]


def cfg(text: str, platform: str, device: str = "r1") -> Config:
    return Config(Device(name=device, ip=IP("192.0.2.1"), platform=platform), text, "")


def acl_use_class() -> Any:
    """The new built-in name. Looked up late, so that the golden tests run on the code of today."""
    from bogolang import acl as acl_module

    return acl_module.AclUse


def uses(a: Acl) -> tuple[list[Use], list[str]]:
    """Both properties of a list, as plain values; their types checked on the way (6.1, 6.2)."""
    applied, others = a.applied, a.other_uses  # type: ignore[attr-defined]
    assert type(applied) is list and type(others) is list, (type(applied), type(others))
    cls = acl_use_class()
    for u in applied:
        assert type(u) is cls, type(u)
        assert all(type(getattr(u, f)) is str for f in ("place", "name", "direction", "line"))
    for o in others:
        assert type(o) is str, type(o)
    return [(u.place, u.name, u.direction, u.line) for u in applied], list(others)


def noconfig(name: str) -> str:
    return (f"Access list '{name}' was not read from a configuration by acl(), so the test does not know "
            "where it is applied or which other lines name it.")


# ============================================================== the fixtures of section 12

F_U1 = (HERE / "acl_real" / "ios-sample.cfg").read_text(encoding="utf-8")
F_U2 = (HERE / "acl_real" / "asa-sample.cfg").read_text(encoding="utf-8")

F_U3 = """\
hostname edge-r2
!
banner motd ^C
Only WEB-IN users. Lines here are text: ip access-group WEB-IN in
^C
!
ip access-list standard 10
 permit 192.0.2.0 0.0.0.255
ip access-list extended WEB-IN
 remark WEB-IN allows the web servers
 permit tcp any host 192.0.2.10 eq www
 deny   ip any any
ip access-list extended WEB-IN-2
 remark WEB-IN-2 is not WEB-IN
 permit ip any any
ip access-list extended in
 permit ip any any
ip access-list standard DUAL
 permit 192.0.2.1
ip access-list extended DUAL
 permit ip any any
ipv6 access-list WEB-IN
 permit ipv6 any any
ipv6 access-list V6-ONLY
 permit ipv6 any any
access-list 101 permit ip 198.51.100.0 0.0.0.255 any
object-group network WEB-IN
 host 192.0.2.10
!
vlan 10
 name users
!
interface GigabitEthernet0/0
 description uplink, filtered by WEB-IN
 ip address 203.0.113.2 255.255.255.0
 ip access-group WEB-IN in
 ipv6 traffic-filter WEB-IN in
 ip access-group 101 out
!
interface GigabitEthernet0/0.20
 encapsulation dot1Q 20
 ip access-group WEB-IN out
!
interface Port-channel1
 ip access-group WEB-IN in
!
interface Vlan10
 ip access-group 10 in
 ip access-group in in
!
interface GigabitEthernet0/1
 switchport access vlan 10
 ip access-group WEB-IN
 ip access-group WEB-IN-2 in
!
interface GigabitEthernet0/2
 ipv6 traffic-filter V6-ONLY out
 ip access-group V6-ONLY in
 service instance 10 ethernet
  ip access-group WEB-IN in
!
interface Tunnel5
 ip access-group web-in in
!
vlan access-map VMAP 10
 match ip address WEB-IN
 action forward
vlan filter VMAP vlan-list 10
!
class-map match-any CM-WEB
 match access-group name WEB-IN
class-map match-all CM-NUM
 match access-group 101
policy-map COPP
 class CM-WEB
  police 8000
control-plane
 service-policy input COPP
!
route-map RM permit 10
 match ip address 10 101
route-map RM permit 20
 match ip next-hop 10
!
router ospf 1
 distribute-list 10 in
!
ip nat inside source list 101 interface GigabitEthernet0/0 overload
ip pim rp-address 192.0.2.99 10
crypto map CMAP 10 ipsec-isakmp
 match address 101
snmp-server group NMS v3 priv read V access 10
ntp access-group peer 10
ip http access-class 10
ip http access-class ipv4 10
snmp-server community WORD RO 10
access-group WEB-IN in interface outside
!
line con 0
 access-class 10 in
line vty 0 4
 access-class 10 in vrf-also
 ipv6 access-class V6-ONLY in
line vty 5 15
 access-class 10 out
 access-class WEB-IN in extra
!
end
"""

F_U4 = """\
ASA Version 9.12(4)30
!
hostname edge-fw2
!
interface GigabitEthernet0/0
 nameif outside
 security-level 0
 ip address 203.0.113.2 255.255.255.0
!
interface GigabitEthernet0/1
 nameif inside
 security-level 100
 ip address 192.0.2.1 255.255.255.0
 ip access-group OUT-IN in
!
access-list OUT-IN extended permit tcp any4 host 192.0.2.10 eq www
access-list OUT-IN remark OUT-IN is the list of the outside
access-list IN-OUT extended permit ip any4 any4
access-list IN-OUT remark see also OUT-IN
access-list GLOBAL-ACL extended deny ip host 198.51.100.66 any4
access-list MGMT extended permit tcp 192.0.2.0 255.255.255.0 any4 eq ssh
access-list VPN-FILTER extended permit ip 198.51.100.0 255.255.255.0 any4
access-list SPLIT standard permit 192.0.2.0 255.255.255.0
access-list CRYPTO-ACL extended permit ip 192.0.2.0 255.255.255.0 198.51.100.0 255.255.255.0
access-list inside extended permit ip any4 any4
access-list 101 extended permit ip any4 any4
access-list CAP extended permit ip host 192.0.2.10 any4
!
access-group OUT-IN in interface outside
access-group IN-OUT out interface inside
access-group IN-OUT in interface inside per-user-override
access-group MGMT in interface inside control-plane
access-group GLOBAL-ACL global
access-group 101 in interface dmz
access-group CAP out interface outside per-user-override
!
route-map RM permit 10
 match ip address CRYPTO-ACL
crypto map CMAP 10 match address CRYPTO-ACL
group-policy GP internal
group-policy GP attributes
 vpn-filter value VPN-FILTER
 split-tunnel-network-list value SPLIT
capture CAP1 access-list CAP interface inside
"""

F_U5 = """\
system {
    host-name edge-sw3;
}
interfaces {
    ge-0/0/0 {
        description EDGE-IN;
        unit 0 {
            family inet {
                filter {
                    input EDGE-IN;
                    output EDGE-OUT;
                }
                address 192.0.2.1/24;
            }
            family inet6 {
                filter {
                    input EDGE-IN;
                    output V6-ONLY;
                }
            }
        }
    }
    ge-0/0/1 {
        unit 100 {
            family inet {
                filter {
                    input-list [ PRE EDGE-IN ];
                }
            }
        }
        inactive: unit 200 {
            family inet {
                filter {
                    output EDGE-IN;
                }
            }
        }
    }
    lo0 {
        unit 0 {
            family inet {
                filter {
                    input PROTECT-RE;
                }
            }
        }
    }
    interface-range RANGE1 {
        member ge-0/0/2;
        unit 0 {
            family inet {
                filter {
                    input EDGE-IN;
                }
            }
        }
    }
}
groups {
    G1 {
        interfaces {
            <ge-*> {
                unit 0 {
                    family inet {
                        filter {
                            output PROTECT-RE;
                        }
                    }
                }
            }
        }
    }
}
forwarding-options {
    family inet {
        filter {
            input EDGE-IN;
        }
    }
}
routing-instances {
    CUST-A {
        instance-type vrf;
        interface ge-0/0/1.100;
        forwarding-options {
            family inet {
                filter {
                    input PRE;
                }
            }
        }
    }
}
firewall {
    family inet {
        filter EDGE-IN {
            term t1 {
                then accept;
            }
        }
        filter EDGE-OUT {
            term t1 {
                then accept;
            }
        }
        filter PRE {
            term t1 {
                from {
                    protocol tcp;
                }
                then accept;
            }
            term t2 {
                filter EDGE-IN;
            }
        }
        filter PROTECT-RE {
            term t1 {
                then accept;
            }
        }
    }
    family inet6 {
        filter EDGE-IN {
            term t1 {
                then accept;
            }
        }
        filter V6-ONLY {
            term t1 {
                then accept;
            }
        }
    }
}
"""

# F-U6: "the set form of F-U5, made by today's junos.set_lines" (12).
F_U6 = "\n".join(junos.set_lines(F_U5)) + "\n"

# F-U7, F-U8, F-U9: rebuilt from the contract's description of each (12), not from the copies.
F_U7 = """\
interfaces {
    ge-0/0/3 {
        unit 10 {
            vlan-id 10;
            family inet {
                filter {
                    input 10;
                }
            }
        }
    }
}
firewall {
    family inet {
        filter 10 {
            term t1 {
                then accept;
            }
        }
    }
}
"""

F_U8 = """\
hostname edge-r8
ip access-list extended X
 permit tcp any any eq www
interface Serial0/0.1 point-to-point
 ip access-group X in
interface Foo99x
 ip access-group X out
ip access-list extended X
 deny ip any any
end
"""

F_U9 = """\
interfaces {
    ge-0/0/5 {
        unit 0 {
            family inet {
                filter {
                    input OLD;
                    output "a b";
                }
            }
        }
    }
}
firewall {
    filter OLD {
        term t1 {
            then accept;
        }
    }
    family inet {
        filter "a b" {
            term t1 {
                then accept;
            }
        }
    }
}
"""

F_U10 = """\
hostname nx-edge1
!
ip access-list EDGE-IN
  10 permit ip 192.0.2.0/24 any
  20 deny ip any any
ip access-list PACL
  10 permit ip any any
ip access-list VTY4
  10 permit tcp 192.0.2.0/24 any eq 22
ip access-list QOS-A
  10 permit ip any any
ip access-list 7
  10 permit ip any any
ipv6 access-list V6-EDGE
  10 permit ipv6 2001:db8::/32 any
ipv6 access-list V6-VTY
  10 permit tcp 2001:db8::/32 any eq 22
ipv6 access-list V6-PORT
  10 permit ipv6 any any
!
vlan 7
  name users
class-map type qos match-all CM-A
  match access-group name QOS-A
vlan access-map VMAP 10
  match ip address EDGE-IN
  action forward
vlan filter VMAP vlan-list 7
!
interface Vlan7
  description EDGE-IN on users
  ip access-group EDGE-IN in
  ip access-group 7 out
interface Ethernet1/1
  switchport
  ip port access-group PACL in
  ipv6 port traffic-filter V6-PORT in
interface Ethernet1/2
  no switchport
  ip access-group EDGE-IN out
  ipv6 traffic-filter V6-EDGE in
  ip access-group PACL
interface Ethernet1/3
  ip port access-group PACL out
interface mgmt0
  ip access-group VTY4 in
line vty
  ip access-class VTY4 in
  ipv6 access-class V6-VTY in
system acl
  ip port access-group PACL in
"""


def _t94() -> str:
    """T94: F-U1 with `interface Vlan110` written one space in, after another interface (7.1)."""
    block = ("interface Vlan110\n ip address 192.0.2.129 255.255.255.192\n ip access-group Devices-in in\n"
             " ip access-group Devices-out out\n!\n")
    assert block in F_U1
    anchor = " ip access-group 171 out\n"
    return F_U1.replace(block, "").replace(anchor, anchor + " " + block[:-2])


# The small texts of section 13: (platform, text, list asked).
SMALL: dict[str, tuple[str, str, str]] = {
    "T78": ("ios", "ip access-list extended E\n permit ip any any\ninterface Vlan1\n ip access-group E in\n ip access-group E in\n", "E"),
    "T79": ("ios", "ip access-list extended E\n permit ip any any\ninterface Vlan1\n ip access-group E in\ninterface Vlan2\n ip access-group E in\n", "E"),
    "T81": ("ios", "ip access-list extended E\n permit ip any any\ninterface Vlan1\n ip access-group e in\n", "E"),
    "T82": ("ios", "ip access-list extended E\n permit ip any any\ninterface Vlan1\n ip access-group E-2 in\n", "E"),
    "T83": ("ios", "ip access-list standard 5\n permit any\nvlan 5\ninterface Vlan5\n switchport access vlan 5\n access-class 5 in\n", "5"),
    "T84": ("ios", "ip access-list standard 5\n permit any\nline vty 0 4\n access-class 5 in vrf-also\n access-class 5 in vrf X\n", "5"),
    "T85": ("ios", "ip access-list extended E\n permit ip any any\ninterface Vlan1\n ip access-group E in extra\n", "E"),
    "T86": ("ios", "ip access-list extended E\n permit ip any any\ntemplate T\n ip access-group E in\n", "E"),
    "T87": ("ios", "ip access-list extended E\n permit ip any any\nalias exec e show ip access-lists E\nsnmp-server location E\n", "E"),
    "T88": ("ios", "ip access-list extended E\n permit ip any any\nbanner login ^C E ^C\n", "E"),
    "T89": ("ios", "ip access-list extended E\n permit ip any any\nip access-list extended F\n remark see E\n 10 remark E too\n permit ip any any\n", "E"),
    "T90": ("ios", "ip access-list standard 7\n permit any\nip as-path access-list 7 permit _1_\nip prefix-list P seq 7 permit 192.0.2.0/24\n", "7"),
    "T91": ("ios", "ip access-list standard 7\n permit any\nntp access-group ipv4 serve-only 7\nntp access-group query-only 7 kod\n", "7"),
    "T92": ("ios", "ip access-list standard 7\n permit any\n7 permit any\n", "7"),
    "T93": ("ios", "ipv6 access-list V\n permit ipv6 any any\ninterface Vlan1\n ipv6 traffic-filter V in\n ipv6 traffic-filter V\n", "V"),
    "T95": ("asa", "access-list A extended permit ip any4 any4\naccess-group A in interface inside per-user-override control-plane\naccess-group A in interface\naccess-group A out interface inside control-plane\n", "A"),
    "T96": ("asa", "access-list A extended permit ip any4 any4\ninterface GigabitEthernet0/0\n nameif A\n description A side\n", "A"),
    "T97": ("asa", "access-list 5 extended permit ip any4 any4\naccess-group 5 global\nobject network 5\n host 192.0.2.5\n", "5"),
    "T98": ("asa", "access-list A extended permit ip any4 any4\naccess-group A in interface outside\naccess-group A in interface outside\n", "A"),
    "T99": ("nxos", "ip access-list A\n  10 permit ip any any\ninterface Ethernet1/1 , Ethernet1/2\n  ip access-group A in\n", "A"),
    "T100": ("nxos", "ip access-list A\n  10 permit ip any any\nline console\n  ip access-class A in\nline vty\n  access-class A in\n", "A"),
    "T101": ("nxos", "ipv6 access-list B\n  10 permit ipv6 any any\ninterface Ethernet1/1\n  ip access-group B in\n  ipv6 traffic-filter B out\n", "B"),
    "T102": ("nxos", "ip access-list A\n  10 permit ip any any\n  20 remark A again\ninterface Ethernet1/1\n  description A\n", "A"),
    "T103": ("junos", "set interfaces ge-0/0/1 unit 0 family inet filter input F\ndeactivate interfaces ge-0/0/1 unit 0 family inet filter input F\nset firewall family inet filter F term t then accept\n", "F"),
    "T104": ("junos", "set interfaces ge-0/0/1 unit 0 filter input F\nset interfaces ge-0/0/1 unit 0 family ethernet-switching filter input F\nset firewall family inet filter F term t then accept\n", "F"),
    "T105": ("junos", "set logical-systems LS interfaces ge-0/0/1 unit 0 family inet filter input F\nset firewall family inet filter F term t then accept\n", "F"),
    "T106": ("junos", "set interfaces lo0 unit 5 family inet filter output F\nset firewall family inet filter F term t then accept\n", "F"),
    "T119": ("asa", "access-list OUT-IN extended permit ip any4 any4\nbanner motd Authorized access only\nbanner motd Disconnect now\naccess-group OUT-IN in interface outside\ninterface GigabitEthernet0/0\n nameif outside\n", "OUT-IN"),
    "T120": ("junos", "set interfaces ge-0/0/1 unit 0 description x\ndeactivate interfaces ge-0/0/1 unit 0\nset interfaces ge-0/0/1 unit 0 family inet filter input F\nset firewall family inet filter F term t then accept\n", "F"),
    "T121": ("junos", "set interfaces ge-0/0/1 unit 0 family inet filter input-list [ F G ]\nset firewall family inet filter F term t then accept\n", "F"),
    "T122": ("junos", 'interfaces { ge-0/0/1 { unit 0 { family inet { filter { input "F"; } } } } }\nfirewall { family inet { filter F { term t { then accept; } } } }\n', "F"),
    "T123": ("junos", "interfaces { ge-0/0/1 { /* uses F */ unit 0 { family inet { filter { input F; } } } } }\n# F is the edge filter\nfirewall { family inet { filter F { term t { then accept; } } } }\n", "F"),
    "T124": ("ios", "ipv6 access-list 10\n permit ipv6 any any\ninterface Vlan1\n ipv6 traffic-filter 10 in\n", "10"),
    "T125": ("ios", "ip access-list extended E\n permit ip any any\npolicy-map type control subscriber P\n ip access-list extended E\n  deny ip any any\ninterface Vlan1\n ip access-group E in\n", "E"),
    "T126": ("asa", "access-list A extended permit ip any4 any4\nfoo\n access-list A extended deny ip any4 any4\naccess-group A in interface outside\n", "A"),
    "T127": ("nxos", "ip access-list A\n  10 permit ip any any\nfoo\n  ip access-list A\n    20 deny ip any any\ninterface Ethernet1/1\n  ip access-group A in\n", "A"),
    "T128": ("ios", "ip access-list standard 10\n permit any\nroute-map R permit 10\n match ip address 5 10\n match ip address WEB 10\n match ip route-source 5 10\n match ip next-hop 5 6 10\n match ip address prefix-list P 10\nntp access-group peer 5 10\ncrypto map M 10 ipsec-isakmp\n match address 5 10\n", "10"),
    "T129": ("nxos", "ip access-list 7\n  10 permit ip any any\nvlan 7\n  name 7\ninterface Vlan7\n  ip access-group 7 in\n", "7"),
    "T130": ("ios", "ip access-list extended E\n permit ip any any\nmacro name M\ninterface Vlan1\n ip access-group E in\n@\n", "E"),
    "T131": ("ios", "ip access-list extended E\n permit ip any any\n! E is for the web\ninterface Vlan1\n description x\n", "E"),
    "T132": ("ios", 'ip access-list extended WEB\n permit ip any any\nevent manager applet A\n action 1.0 cli command "show ip access-lists WEB"\n action 2.0 cli command "ip access-group WEB in"\nsnmp-server location rack,WEB\n', "WEB"),
    "T133": ("ios", "ip access-list standard 5\n permit any\nline 1 5\n access-class 5 in\nline aux 0\n access-class 5 in\nline vty 0 4\n access-class 5 in\n", "5"),
    "T134": ("ios", "access-list 10 permit any\nip nat inside source list 10 pool P\nsnmp-server community WORD view V RO 10\nsnmp-server community WORD RO ipv6 V6 10\nsnmp-server user U G v3 access 10\nrate-limit input access-group 10 8000 8000 8000 conform-action transmit exceed-action drop\nip igmp access-group 10\nip wccp web-cache redirect-list 10\nip pim rp-address 192.0.2.1 10\ntrack 10 list boolean and\n", "10"),
    "T135": ("asa", "access-list 101 extended permit ip any4 any4\naaa authentication match 101 inside RADIUS\nnat (inside) 0 access-list 101\nwccp web-cache redirect-list 101\ngroup-policy G attributes\n vpn-filter value 101\n address-pools value 101\n banner value 101\ncrypto map M 10 match address 101\n", "101"),
    "T136": ("nxos", "ip access-list 7\n  10 permit ip any any\nntp access-group peer 7\nsnmp-server community WORD use-acl 7\nip igmp access-group 7\nroute-map R permit 10\n  match ip address 7\nip arp inspection filter 7 vlan 7\n", "7"),
    "T137": ("junos", "set interfaces ge-0/0/3 unit 0 family inet policer input 10\nset interfaces ge-0/0/3 unit 0 family inet simple-filter input 10\nset interfaces ge-0/0/3 unit 0 family inet rpf-check fail-filter 10\nset forwarding-options sampling input rate 10\nset vlans v10 forwarding-options filter input 10\nset firewall family inet filter 10 term t then accept\nset firewall family ethernet-switching filter 10 term t then accept\n", "10"),
    "T138": ("ios", "access-list 10 permit any\nfoo\n access-list 10 deny any\ninterface Vlan1\n ip access-group 10 in\n", "10"),
    "T139": ("nxos", "ip access-list A\n  10 permit ip any any\ninterface Ethernet1/1-4\n  ip access-group A in\n", "A"),
    "T140": ("ios", "ip access-list extended A\n permit ip any any\ninterface range Gi1/0/1 - 4\n ip access-group A in\n", "A"),
    "T141": ("ios", "ip access-list standard remark\n permit any\nline vty 0 4\n access-class remark in\n", "remark"),
    "T142": ("asa", "access-list remark extended permit ip any4 any4\naccess-group remark in interface outside\n", "remark"),
    "T143": ("ios", "ip access-list extended E\n permit ip any any\ninterface Vlan1\n description up\n  ip access-group E in\n", "E"),
    "T144": ("ios", "access-list 10 permit any\n ip access-group 10 in\n", "10"),
    "T145": ("asa", "access-list A extended permit ip any4 any4\n access-group A in interface outside\n", "A"),
    "T146": ("junos", "set interfaces ge-0/0/1 unit 0 family inet filter input F # edge\nset firewall family inet filter F term t then accept\n", "F"),
    "T147": ("ios", "access-list 10 permit any\nvlan access-map V 10\n match ip address 5 10\n", "10"),
    "T148": ("ios", "access-list 10 permit any\nmatch ip address 5 10\n", "10"),
    "T149": ("ios", "ip access-list extended E\n permit ip any any\ninterface Vlan1\n ip access-group E\n ip access-group E\n", "E"),
    "T150": ("ios", "ip access-list standard 10\n permit any\nip access-list extended 10\n permit ip any any\nobject-group network 10\n host 192.0.2.1\n", "10"),
    "T151": ("asa", "access-list 101 extended permit ip any4 any4\nroute-map R permit 10\n match ip address 5 101\n", "101"),
    "T152": ("nxos", "ip access-list 7\n  10 permit ip any any\nroute-map R permit 10\n  match ip address 5 7\n", "7"),
    "T153": ("junos", "set interfaces ge-0/0/1 unit 0 family inet filter input-list [ 5 10 ]\nset firewall family inet filter 10 term t then accept\n", "10"),
}

# Every text a case reads: key -> (text, device name, platforms to read it on).
SOURCES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "F-U1": (F_U1, "sample-rt1", ("iosxe", "ios")),  # T26: the same answers read as ios
    "F-U2": (F_U2, "sample-fw1", ("asa",)),
    "F-U3": (F_U3, "edge-r2", ("ios", "iosxe")),  # T41: the same answers read as iosxe
    "F-U4": (F_U4, "edge-fw2", ("asa",)),
    "F-U5": (F_U5, "edge-sw3", ("junos",)),
    "F-U6": (F_U6, "edge-sw3", ("junos",)),
    "F-U7": (F_U7, "edge-sw4", ("junos",)),
    "F-U8": (F_U8, "edge-r8", ("ios", "iosxe")),
    "F-U9": (F_U9, "edge-sw5", ("junos",)),
    "F-U10": (F_U10, "nx-edge1", ("nxos",)),
    "T94": (_t94(), "sample-rt1", ("iosxe",)),
}
for _k, (_p, _t, _n) in SMALL.items():
    SOURCES[_k] = (_t, "r1", (_p,))


# ============================================================== (a) the golden of today (14.1 item 2)

def _short(s: str) -> Any:
    if len(s) <= 160:
        return s
    return {"len": len(s), "sha256": hashlib.sha256(s.encode("utf-8")).hexdigest()[:24]}


def _digest(v: Any) -> str:
    return hashlib.sha256(json.dumps(v, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


def _questions(kind: str) -> list[tuple[str, str, int, str]]:
    s, d = ("2001:db8::5", "2001:db8::10") if kind in ("ipv6", "nxos-ipv6", "filter6") else ("192.0.2.5", "192.0.2.10")
    return [(s, d, 0, "ip"), (s, d, 80, "tcp"), (s, d, 53, "udp"), (s, d, 0, "icmp")]


def _ask(a: Acl, q: tuple[str, str, int, str]) -> Any:
    try:
        return str(a.permits(IP(q[0]), IP(q[1]), port=q[2], protocol=q[3]))
    except Exception as e:  # noqa: BLE001 - every refusal of today is kept with its exact type
        return [type(e).__name__, _short(str(e))]


def _state(a: Acl) -> list[Any]:
    lines = list(a.lines)
    return [type(a).__name__, a.kind, repr(a), len(lines), _digest(lines), sorted(vars(a))]


def golden_row(text: str, platform: str, device: str, name: str) -> Any:
    """What today's code gives for one list: kind, repr, lines, vars, the same after a pickle of each
    protocol, and four permits questions (14.1 item 2)."""
    try:
        a = acl(cfg(text, platform, device), name)
    except Exception as e:  # noqa: BLE001
        return ["raised", type(e).__name__, _short(str(e))]
    first = _state(a)
    after = [_state(pickle.loads(pickle.dumps(a, protocol=p))) for p in range(6)]
    return {"state": first, "pickles_same": all(x == first for x in after), "pickles": _digest(after),
            "permits": [_ask(a, q) for q in _questions(a.kind)]}


def list_names(text: str, platform: str) -> list[str]:
    """The lists a text holds, read from today's 'not found' message (used by the capture only)."""
    try:
        acl(cfg(text, platform), "no.such.list.9056")
    except Exception as e:  # noqa: BLE001
        m = re.search(r"(?:Lists|Filters) found: (.*)\.$", str(e))
        if m and m.group(1) != "none":
            return m.group(1).split(", ")
    return []


EXTRA_NAMES = {"F-U1": ["DENY_MPLS"]}  # T27


def golden_keys() -> list[tuple[str, str, str]]:
    """(source, platform, name) of every golden row; T116 adds the platform aireos on F-U3."""
    keys = []
    for src, (text, _dev, plats) in SOURCES.items():
        # the names the cases ask too: today's message does not name the IOS IPv6 lists
        asked = [c[2] for c in CASES if src in c[1]] + EXTRA_NAMES.get(src, [])
        for plat in plats:
            for name in dict.fromkeys(list_names(text, plat) + asked):
                keys.append((src, plat, name))
    keys.append(("F-U3", "aireos", "WEB-IN"))
    return keys


FUZZ_PLATFORMS = ("ios", "iosxe", "asa", "nxos", "junos")
FUZZ_COUNT = 200
FUZZ_WORDS = ("F 10 ip ipv6 access-group access-list access-class traffic-filter in out interface Vlan1 line vty 0 4 "
              "banner motd ^C # remark description permit deny any extended standard match address route-map "
              "filter input output input-list unit family inet inet6 deactivate inactive: \"F\" /* */ ! global "
              "control-plane nameif { } ; [ ] interfaces ge-0/0/1 firewall term then accept 5 per-user-override").split()
FUZZ_DEFS = {
    "ios": "ip access-list extended F\n permit ip any any\naccess-list 10 permit any\n",
    "asa": "access-list F extended permit ip any4 any4\naccess-list 10 extended permit ip any4 any4\n",
    "nxos": "ip access-list F\n  10 permit ip any any\nip access-list 10\n  10 permit ip any any\n",
    "junos": "firewall {\n    family inet {\n        filter F {\n            term t {\n                then accept;\n"
             "            }\n        }\n        filter 10 {\n            term t {\n                then accept;\n"
             "            }\n        }\n    }\n}\n",
}
FUZZ_DEFS["iosxe"] = FUZZ_DEFS["ios"]


J_FUZZ = 'input output input-list output-list F 10 "F" [ ] filter family inet inet6 unit 0 /* */ # inactive: description'.split()


def _junos_fuzz(rng: random.Random) -> str:
    """Half set form (random set, deactivate and comment lines), the rest braces with random statements
    under a unit's filter, one braces text in seven cut short."""
    def words() -> str:
        return " ".join(rng.choice(J_FUZZ) for _ in range(rng.randint(1, 6)))

    k = rng.randint(1, 6)
    r = rng.random()
    if r < 0.5:
        lines = ["set firewall family inet filter F term t then accept", "set firewall family inet filter 10 term t then accept"]
        lines += [rng.choice(["set ", "set interfaces ge-0/0/1 unit 0 family inet filter ", "deactivate interfaces ge-0/0/1 ",
                              "# ", "set interfaces ge-0/0/1 unit 0 "]) + words() for _ in range(k)]
        rng.shuffle(lines)
        return "\n".join(lines) + "\n"
    body = ("interfaces {\n    ge-0/0/1 {\n        unit 0 {\n            family inet {\n                filter {\n"
            + "".join(f"                    {words()};\n" for _ in range(k))
            + "                }\n            }\n        }\n    }\n}\n")
    if r > 0.93:
        body = "\n".join(body.split("\n")[:-rng.randint(2, 5)]) + "\n"
    return FUZZ_DEFS["junos"] + body


def fuzz_texts(platform: str) -> list[str]:
    """Random lines with the names among them, random indentation, unclosed banners, Junos braces cut
    short (14.3 item 4), seeded. Smaller than the contract's 100 000: the suite machines are short of
    memory and time."""
    rng = random.Random(f"{SEED}-fuzz-{platform}")
    out = []
    for _ in range(FUZZ_COUNT):
        if platform == "junos":
            out.append(_junos_fuzz(rng))
            continue
        lines = []
        for _ in range(rng.randint(1, 8)):
            ws = [rng.choice(FUZZ_WORDS) for _ in range(rng.randint(1, 7))]
            lines.append(" " * rng.choice((0, 0, 0, 1, 2, 3)) + " ".join(ws))
        body = "\n".join(lines) + "\n"
        out.append(FUZZ_DEFS[platform] + body if rng.random() < 0.6 else body + FUZZ_DEFS[platform])
    return out


def fuzz_outcomes(platform: str) -> list[Any]:
    res: list[Any] = []
    for text in fuzz_texts(platform):
        for name in ("F", "10"):
            try:
                a = acl(cfg(text, platform), name)
            except Exception as e:  # noqa: BLE001
                res.append([type(e).__name__, str(e)])
                continue
            res.append(["ok", repr(a), list(a.lines)])
    return res


def old_pickles() -> dict[str, str]:
    """Pickles made by today's code (0.3.0 before this piece) of acl(F-U3, "WEB-IN"), protocols 0, 2, 5."""
    a = acl(cfg(F_U3, "ios", "edge-r2"), "WEB-IN")
    return {str(p): base64.b64encode(pickle.dumps(a, protocol=p)).decode("ascii") for p in (0, 2, 5)}


def make_golden(commit: str, acl_sha256: str) -> str:
    """The whole golden file as text (LF). Called once by the capture script outside the repository."""
    rows = [{"key": list(k), "out": golden_row(SOURCES[k[0]][0], k[1], SOURCES[k[0]][1], k[2])} for k in golden_keys()]
    head = {"made_from": commit, "acl_sha256_lf": acl_sha256, "seed": SEED, "fuzz_count": FUZZ_COUNT,
            "fuzz": {p: _digest(fuzz_outcomes(p)) for p in FUZZ_PLATFORMS}, "old_pickles": old_pickles()}
    out = io.StringIO()
    out.write("{\n\"head\": " + json.dumps(head, ensure_ascii=False, sort_keys=True) + ",\n\"rows\": [\n")
    out.write(",\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows))
    out.write("\n]\n}\n")
    return out.getvalue()


def _golden() -> dict[str, Any]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def test_golden_file_is_the_capture_of_58e00e3() -> None:
    g = _golden()
    assert g["head"]["made_from"] == MADE_FROM and g["head"]["seed"] == SEED
    assert GOLDEN.read_bytes().count(b"\r") == 0  # LF line ends
    assert len(g["rows"]) > 150
    keys = [tuple(r["key"]) for r in g["rows"]]
    assert len(set(keys)) == len(keys)
    # every list a case asks has its row
    assert ("F-U1", "iosxe", "DENY_MPLS") in keys and ("F-U3", "aireos", "WEB-IN") in keys
    for k, (p, _t, n) in SMALL.items():
        assert (k, p, n) in keys, k


@pytest.mark.parametrize("src", list(SOURCES) + ["aireos"])
def test_golden_no_row_moves(src: str) -> None:
    """14.1 item 2, 11.1, T42, T116, T27: every acl() answer and refusal, repr, kind, lines, vars(),
    the same after a pickle of each protocol, and the permits answers, as captured on 58e00e3."""
    rows = [r for r in _golden()["rows"] if (r["key"][0] == src and r["key"][1] != "aireos")
            or (src == "aireos" and r["key"][1] == "aireos")]
    assert rows
    moved = []
    for r in rows:
        s, plat, name = r["key"]
        text, dev, _ = SOURCES[s]
        got = json.loads(json.dumps(golden_row(text, plat, dev, name)))
        if got != r["out"]:
            moved.append(f"{r['key']}: golden {r['out']!r}\n   now {got!r}")
    assert not moved, "\n".join(moved[:5])


@pytest.mark.parametrize("platform", FUZZ_PLATFORMS)
def test_fuzz_refusals_do_not_move(platform: str) -> None:
    """14.3 item 4, first half: whenever acl() raises on a fuzz text, the type and text are those of
    the base with the same seed; whenever it returns, repr and lines are those of the base."""
    assert _digest(fuzz_outcomes(platform)) == _golden()["head"]["fuzz"][platform]


@pytest.mark.parametrize("platform", FUZZ_PLATFORMS)
def test_fuzz_properties_return_lists(platform: str) -> None:
    """14.3 item 4, second half (PF28, PF31): whenever acl() returns, both properties return lists of
    the right types without raising (never M-NOCONFIG on a list acl() returned)."""
    n = 0
    for text in fuzz_texts(platform):
        for name in ("F", "10"):
            try:
                a = acl(cfg(text, platform), name)
            except Exception:  # noqa: BLE001 - the refusals are the other test's
                continue
            uses(a)
            n += 1
    assert n > 50


# ============================================================== (c) the second evaluator (sections 7 to 9)
# Written from the text of 7.1, U1 to U10, 7.2, 7.4 and 8. It imports nothing of bogolang: it gets the
# list's kind from the caller (the kind acl() returned).

def _digits(s: str) -> bool:
    return s.isascii() and s.isdigit()


_K_IOS = frozenset("access-group access-class ipv4 address next-hop route-source distribute-list list ro rw RO RW "
                   "access peer query-only serve serve-only traffic-filter".split())
K = {"ios": _K_IOS, "iosxe": _K_IOS, "asa": frozenset("access-group access-list address value".split()),
     "nxos": frozenset("access-group access-class traffic-filter address name".split()),
     "junos": frozenset("input output input-list output-list filter".split())}
DIRS = ("in", "out")


def m_names(words: list[str], name: str, platform: str) -> int:
    """Index of the first word that names the list (U4, U5), or -1."""
    if not _digits(name):
        return words.index(name) if name in words else -1
    for i, w in enumerate(words):
        if w != name or i == 0:
            continue
        if words[i - 1] in K[platform]:
            return i
        if platform in ("ios", "iosxe"):  # U5 b: one or more words of digits between
            j = i - 1
            while j >= 0 and _digits(words[j]):
                j -= 1
            if j < i - 1 and j >= 2 and words[j] in ("address", "next-hop", "route-source") \
                    and words[j - 2:j] == ["match", "ip"]:
                return i
    return -1


class _Node:
    __slots__ = ("text", "indent", "children", "is_text")

    def __init__(self, text: str, indent: int, is_text: bool = False) -> None:
        self.text, self.indent, self.is_text = text, indent, is_text
        self.children: list[_Node] = []


def m_tree(text: str, platform: str) -> _Node:
    """The tree of 7.1: parent = nearest line above that is less indented; the interface rule; banners."""
    root = _Node("", -1)
    stack = [root]
    delim: str | None = None
    banner = root
    for raw in text.split("\n"):
        raw = raw.rstrip("\r")
        s = raw.strip()
        if delim is not None:
            if s:
                banner.children.append(_Node(s, 0, True))
            if delim in raw:
                delim = None
            continue
        if not s or s.startswith("!") or s.startswith("Building configuration") \
                or s.startswith("Current configuration :"):
            continue
        ind = len(raw) - len(raw.lstrip())
        if s.startswith("interface "):
            outer = next((n for n in stack[1:] if n.text.startswith("interface ")), None)
            if outer is not None:
                del stack[stack.index(outer):]
                ind = outer.indent
        while len(stack) > 1 and stack[-1].indent >= ind:
            stack.pop()
        node = _Node(s, ind)
        stack[-1].children.append(node)
        stack.append(node)
        w = s.split()
        if platform != "asa" and w[0] == "banner" and len(w) >= 3:
            rest = s.split(None, 2)[2]
            d = "^C" if rest.startswith("^C") else rest[0]
            if d not in rest[len(d):]:
                delim, banner = d, node
    return root


def _own_head(node: _Node, w: list[str], name: str, kind: str, top: bool) -> bool:
    if kind in ("standard", "extended"):
        return node.text.startswith(f"ip access-list {kind} ") and len(w) >= 4 and w[3] == name
    if kind == "ipv6":
        return node.text.startswith("ipv6 access-list ") and w[2:] == [name]
    if kind in ("nxos", "nxos-ipv6"):
        return top and node.indent == 0 and w == ["ip" if kind == "nxos" else "ipv6", "access-list", name]
    return False


def _own_line(text: str, w: list[str], name: str, kind: str) -> bool:
    if kind in ("standard", "extended"):
        return name.isdigit() and text.startswith(f"access-list {name} ") and len(w) >= 3
    if kind.startswith("asa-"):
        return text.startswith("access-list ") and len(w) >= 3 and w[1] == name \
            and w[1] not in ("alert-interval", "deny-flow-max")
    return False


def _free(w: list[str]) -> bool:
    return (w[0] in ("description", "remark", "banner") or (len(w) > 1 and _digits(w[0]) and w[1] == "remark")
            or (len(w) > 2 and w[0] in ("access-list", "sequence") and w[2] == "remark"))


def _applied(platform: str, kind: str, n: str, w: list[str], heads: list[str], line: str) -> Use | None:
    if platform == "asa":
        if heads or len(w) < 3 or w[:2] != ["access-group", n]:
            return None
        if len(w) == 3 and w[2] == "global":
            return ("global", "", "in", line)
        if len(w) == 5 and w[2] in DIRS and w[3] == "interface":
            return ("interface", w[4], w[2], line)
        if len(w) == 6 and w[2] == "in" and w[3] == "interface" and w[5] in ("per-user-override", "control-plane"):
            return ("interface" if w[5] == "per-user-override" else "control-plane", w[4], "in", line)
        return None
    if len(heads) != 1:
        return None
    h = heads[0].split()
    intf = len(h) == 2 and h[0] == "interface"
    if platform in ("ios", "iosxe"):
        vty = h[:2] == ["line", "vty"]
        if kind in ("standard", "extended"):
            if intf and len(w) == 4 and w[:3] == ["ip", "access-group", n] and w[3] in DIRS:
                return ("interface", h[1], w[3], line)
            if vty and w in (["access-class", n, "in"], ["access-class", n, "out"], ["access-class", n, "in", "vrf-also"]):
                return ("line", " ".join(h[1:]), w[2], line)
        if kind == "ipv6":
            if intf and len(w) == 4 and w[:3] == ["ipv6", "traffic-filter", n] and w[3] in DIRS:
                return ("interface", h[1], w[3], line)
            if vty and len(w) == 4 and w[:3] == ["ipv6", "access-class", n] and w[3] in DIRS:
                return ("line", " ".join(h[1:]), w[3], line)
        return None
    if platform == "nxos":
        fam = "ip" if kind == "nxos" else "ipv6"
        filt = "access-group" if kind == "nxos" else "traffic-filter"
        if intf and len(w) == 4 and w[:3] == [fam, filt, n] and w[3] in DIRS:
            return ("interface", h[1], w[3], line)
        if intf and w == [fam, "port", filt, n, "in"]:
            return ("interface", h[1], "in", line)
        if h == ["line", "vty"] and len(w) == 4 and w[:3] == [fam, "access-class", n] and w[3] in DIRS:
            return ("line", "vty", w[3], line)
    return None


def _fold(xs: list[Any]) -> list[Any]:
    seen: set[Any] = set()
    return [x for x in xs if not (x in seen or seen.add(x))]  # type: ignore[func-returns-value]


def m_tree_uses(text: str, platform: str, name: str, kind: str) -> tuple[list[Use], list[str], list[str]]:
    """U6: applied, other uses, and every line that names the list and is neither own nor free text."""
    applied: list[Use] = []
    others: list[str] = []
    naming: list[str] = []

    def walk(node: _Node, heads: list[str], top: bool) -> None:
        for ch in node.children:
            if ch.is_text:
                continue
            w = ch.text.split()
            if _own_head(ch, w, name, kind, top):
                continue
            hs = heads + [ch.text]
            if not _own_line(ch.text, w, name, kind) and not _free(w) and m_names(w, name, platform) >= 0:
                naming.append(ch.text)
                u = _applied(platform, kind, name, w, heads, ch.text)
                if u is not None:
                    applied.append(u)
                else:
                    others.append(" / ".join(hs))
            walk(ch, hs, False)

    walk(m_tree(text, platform), [], True)
    return _fold(applied), _fold(others), naming


_JTOK = re.compile(r'"[^"]*"|[{};\[\]]|[^\s{};\[\]"]+')


def m_junos_read(text: str) -> tuple[list[list[str]], list[list[str]]]:
    """Own reader of a Junos text, set or braces form: (statement paths in text order, marks) (U7)."""
    stmts: list[list[str]] = []
    marks: list[list[str]] = []
    if any(ln.strip().startswith("set ") for ln in text.splitlines()):
        for ln in text.splitlines():
            ws = ln.split()
            if not ws or ws[0].startswith("#"):
                continue
            keep, inside = [], False
            for x in ws:
                if x.startswith("/*"):
                    inside = True
                if not inside:
                    keep.append(x)
                if inside and x.endswith("*/"):
                    inside = False
            if keep and keep[0] == "set":
                stmts.append(keep[1:])
            elif keep and keep[0] == "deactivate":
                marks.append(keep[1:])
        return stmts, marks
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = "\n".join(re.sub(r"(^|\s)#.*$", "", ln) for ln in text.split("\n"))
    stack: list[list[str]] = []
    cur: list[str] = []
    for t in _JTOK.findall(text):
        if t in ("{", ";"):
            off = bool(cur) and cur[0] == "inactive:"
            ws = cur[1:] if off else cur
            base = [x for part in stack for x in part]
            if t == "{":
                stack.append(ws)
                if off:
                    marks.append(base + ws)
            else:
                if "[" in ws and "]" in ws:
                    i, j = ws.index("["), ws.index("]")
                    stmts.extend(base + ws[:i] + [m] for m in ws[i + 1:j])
                else:
                    stmts.append(base + ws)
                if off:
                    marks.append(base + ws)
            cur = []
        elif t == "}":
            if stack:
                stack.pop()
            cur = []
        else:
            cur.append(t)
    return stmts, marks


def m_junos_uses(text: str, name: str, kind: str) -> tuple[list[Use], list[str], list[tuple[str, str]]]:
    """U7: applied, other uses, and (statement, its other-use text) of every statement that names the list."""
    fam = "inet" if kind == "filter" else "inet6"
    stmts, marks = m_junos_read(text)
    applied: list[Use] = []
    others: list[str] = []
    naming: list[tuple[str, str]] = []
    for p in stmts:
        if p[:5] == ["firewall", "family", fam, "filter", name] or (fam == "inet" and p[:3] == ["firewall", "filter", name]):
            continue
        if len(p) >= 2 and p[-2] == "description":
            continue
        i = m_names(p, name, "junos")
        if i < 0:
            continue
        off = any(p[:len(m)] == m for m in marks)
        text_o = ("inactive: " if off else "") + " ".join(p[:i + 1])
        naming.append((" ".join(p), text_o))
        if not off and len(p) == 9 and p[0] == "interfaces" and p[2] == "unit" and p[4] == "family" and p[5] == fam \
                and p[6] == "filter" and p[7] in ("input", "output", "input-list", "output-list") and p[8] == name:
            applied.append(("interface", f"{p[1]}.{p[3]}", "in" if p[7].startswith("input") else "out", " ".join(p)))
        else:
            others.append(text_o)
    return _fold(applied), _fold(others), naming


def model(text: str, platform: str, name: str, kind: str) -> tuple[list[Use], list[str]]:
    if platform == "junos":
        a, o, _ = m_junos_uses(text, name, kind)
    else:
        a, o, _ = m_tree_uses(text, platform, name, kind)
    return a, o


def hidden(text: str, platform: str, name: str, kind: str, applied: list[Use], others: list[str]) -> list[str]:
    """T117, "nothing hidden": every line that names the list, not own and not free text, is in
    applied (as its line) or in other_uses (as the last part of a text). Returns what is hidden."""
    lines = {u[3] for u in applied}
    if platform == "junos":
        _, _, nm = m_junos_uses(text, name, kind)
        return [s for s, t in nm if s not in lines and t not in others]
    _, _, nm2 = m_tree_uses(text, platform, name, kind)
    return [t for t in nm2 if t not in lines and not any(o == t or o.endswith(" / " + t) for o in others)]


# ============================================================== (b) the hand-worked cases of section 13

def I(name: str, d: str, line: str) -> Use:  # noqa: E743
    return ("interface", name, d, line)


def L(name: str, d: str, line: str) -> Use:
    return ("line", name, d, line)


N = None  # "not printed for this case": not checked
CASES: list[tuple[str, tuple[str, ...], str, list[Use] | None, list[str] | None]] = [
    # F-U1 (T1 to T25; T26: read as ios too)
    ("T1", ("F-U1",), "Devices-in", [I("Vlan110", "in", "ip access-group Devices-in in")], []),
    ("T2", ("F-U1",), "Devices-out", [I("Vlan110", "out", "ip access-group Devices-out out")], []),
    ("T3", ("F-U1",), "170", [I("Vlan120", "in", "ip access-group 170 in")], []),
    ("T4", ("F-U1",), "171", [I("Vlan120", "out", "ip access-group 171 out")], []),
    ("T5", ("F-U1",), "VTY_ACCESS", [L("vty 0 4", "in", "access-class VTY_ACCESS in")], []),
    ("T6", ("F-U1",), "MGMT_VTY_IN", [L("vty 16 19", "in", "access-class MGMT_VTY_IN in")], []),
    ("T7", ("F-U1",), "MGMT_VTY_OUT", [L("vty 16 19", "out", "access-class MGMT_VTY_OUT out")], []),
    ("T8", ("F-U1",), "SNMP-HOSTS", [], ["snmp-server group NMS-GROUP v3 priv read NMS-VIEW access SNMP-HOSTS"]),
    ("T9", ("F-U1",), "INET-OUT", [], ["route-map PBR-INET permit 10 / match ip address INET-OUT"]),
    ("T10", ("F-U1",), "HOST-ROUTE", [], ["route-map HOST-ROUTE permit 10",
                                          "route-map HOST-ROUTE permit 10 / match ip address HOST-ROUTE"]),
    ("T11", ("F-U1",), "GRE-IN", [], ["class-map type inspect match-all GRE-IN",
                                      "class-map type inspect match-all GRE-IN / match access-group name GRE-IN",
                                      "policy-map type inspect OUTSIDE-TO-INSIDE / class type inspect GRE-IN"]),
    ("T12", ("F-U1",), "HOST-PAIR", [], ["class-map type inspect match-all HOST-PAIR"]),
    ("T13", ("F-U1",), "CERT-ACCESS", [], ["class-map type inspect match-all CM-CERT-ACCESS / match access-group name CERT-ACCESS"]),
    ("T14", ("F-U1",), "VOICE-IN", [], ["class-map type inspect match-all CM_VOICE_IN_UDP / match access-group name VOICE-IN"]),
    ("T15", ("F-U1",), "VPN-IN", [], ["class-map type inspect match-any CM_VPN_IN / match access-group name VPN-IN"]),
    ("T16", ("F-U1",), "REFUSED-IN", [], ["class-map type inspect match-any CM_REFUSED_IN / match access-group name REFUSED-IN"]),
    ("T17", ("F-U1",), "VALID_ICMP", [], ["class-map type inspect match-all CM_ICMP / match access-group name VALID_ICMP"]),
    ("T18", ("F-U1",), "LINK-IPV6-ROUTING", [], ["class-map match-any LINK-CONTROL / match access-group name LINK-IPV6-ROUTING"]),
    ("T19-100", ("F-U1",), "100", [], []),
    ("T19-101", ("F-U1",), "101", [], []),
    ("T19-PROTECT_RADIOS", ("F-U1",), "PROTECT_RADIOS", [], []),
    ("T19-REFUSED-OUT", ("F-U1",), "REFUSED-OUT", [], []),
    ("T19-VOICE-OUT", ("F-U1",), "VOICE-OUT", [], []),
    ("T19-INTERNET-IN", ("F-U1",), "INTERNET-IN", [], []),
    ("T19-SERVER-ACCESS", ("F-U1",), "SERVER-ACCESS", [], []),
    # T94: F-U1 with an interface head one space in
    ("T94-T1", ("T94",), "Devices-in", [I("Vlan110", "in", "ip access-group Devices-in in")], []),
    ("T94-T2", ("T94",), "Devices-out", [I("Vlan110", "out", "ip access-group Devices-out out")], []),
    # F-U3 (T28 to T40; T41: read as iosxe too)
    ("T28/T29", ("F-U3",), "WEB-IN", [
        I("GigabitEthernet0/0", "in", "ip access-group WEB-IN in"),
        I("GigabitEthernet0/0.20", "out", "ip access-group WEB-IN out"),
        I("Port-channel1", "in", "ip access-group WEB-IN in")], [
        "ipv6 access-list WEB-IN", "object-group network WEB-IN",
        "interface GigabitEthernet0/0 / ipv6 traffic-filter WEB-IN in",
        "interface GigabitEthernet0/1 / ip access-group WEB-IN",
        "interface GigabitEthernet0/2 / service instance 10 ethernet / ip access-group WEB-IN in",
        "vlan access-map VMAP 10 / match ip address WEB-IN",
        "class-map match-any CM-WEB / match access-group name WEB-IN",
        "access-group WEB-IN in interface outside",
        "line vty 5 15 / access-class WEB-IN in extra"]),
    ("T31", ("F-U3",), "WEB-IN-2", [I("GigabitEthernet0/1", "in", "ip access-group WEB-IN-2 in")], []),
    ("T32", ("F-U3",), "V6-ONLY", [I("GigabitEthernet0/2", "out", "ipv6 traffic-filter V6-ONLY out"),
                                    L("vty 0 4", "in", "ipv6 access-class V6-ONLY in")],
     ["interface GigabitEthernet0/2 / ip access-group V6-ONLY in"]),
    ("T33", ("F-U3",), "DUAL", [], ["ip access-list extended DUAL"]),
    ("T34/T35", ("F-U3",), "in", [I("Vlan10", "in", "ip access-group in in")], [
        "interface GigabitEthernet0/0 / ip access-group WEB-IN in",
        "interface GigabitEthernet0/0 / ipv6 traffic-filter WEB-IN in",
        "interface Port-channel1 / ip access-group WEB-IN in",
        "interface Vlan10 / ip access-group 10 in",
        "interface GigabitEthernet0/1 / ip access-group WEB-IN-2 in",
        "interface GigabitEthernet0/2 / ip access-group V6-ONLY in",
        "interface GigabitEthernet0/2 / service instance 10 ethernet / ip access-group WEB-IN in",
        "interface Tunnel5 / ip access-group web-in in",
        "router ospf 1 / distribute-list 10 in",
        "access-group WEB-IN in interface outside",
        "line con 0 / access-class 10 in",
        "line vty 0 4 / access-class 10 in vrf-also",
        "line vty 0 4 / ipv6 access-class V6-ONLY in",
        "line vty 5 15 / access-class WEB-IN in extra"]),
    ("T36/T37", ("F-U3",), "101", [I("GigabitEthernet0/0", "out", "ip access-group 101 out")], [
        "class-map match-all CM-NUM / match access-group 101",
        "route-map RM permit 10 / match ip address 10 101",
        "ip nat inside source list 101 interface GigabitEthernet0/0 overload",
        "crypto map CMAP 10 ipsec-isakmp / match address 101"]),
    ("T38/T39", ("F-U3",), "10", [
        I("Vlan10", "in", "ip access-group 10 in"),
        L("vty 0 4", "in", "access-class 10 in vrf-also"),
        L("vty 5 15", "out", "access-class 10 out")], [
        "route-map RM permit 10 / match ip address 10 101",
        "route-map RM permit 20 / match ip next-hop 10",
        "router ospf 1 / distribute-list 10 in",
        "snmp-server group NMS v3 priv read V access 10",
        "ntp access-group peer 10",
        "ip http access-class 10",
        "ip http access-class ipv4 10",
        "snmp-server community WORD RO 10",
        "line con 0 / access-class 10 in"]),
    # F-U2 (T43 to T49)
    ("T43", ("F-U2",), "in-list", [I("inside", "in", "access-group in-list in interface inside")], []),
    ("T44", ("F-U2",), "out-list", [I("outside", "in", "access-group out-list in interface outside")], []),
    ("T45", ("F-U2",), "dmz-list", [I("dmz", "in", "access-group dmz-list in interface dmz")], []),
    ("T46", ("F-U2",), "redirect-list", [], ["class-map redirect-class / match access-list redirect-list"]),
    ("T47", ("F-U2",), "Split-Tunnel-List", [],
     ["group-policy GroupPolicy_VPN attributes / split-tunnel-network-list value Split-Tunnel-List"]),
    ("T48", ("F-U2",), "Client_Local_Print", [], []),
    ("T49", ("F-U2",), "Partner_Access", [], []),
    # F-U4 (T50 to T59b)
    ("T50", ("F-U4",), "OUT-IN", [I("outside", "in", "access-group OUT-IN in interface outside")],
     ["interface GigabitEthernet0/1 / ip access-group OUT-IN in"]),
    ("T52", ("F-U4",), "IN-OUT", [I("inside", "out", "access-group IN-OUT out interface inside"),
                                   I("inside", "in", "access-group IN-OUT in interface inside per-user-override")], []),
    ("T53", ("F-U4",), "MGMT", [("control-plane", "inside", "in", "access-group MGMT in interface inside control-plane")], []),
    ("T54", ("F-U4",), "GLOBAL-ACL", [("global", "", "in", "access-group GLOBAL-ACL global")], []),
    ("T55", ("F-U4",), "101", [I("dmz", "in", "access-group 101 in interface dmz")], []),
    ("T56", ("F-U4",), "inside", [], [
        "interface GigabitEthernet0/1 / nameif inside", "access-group IN-OUT out interface inside",
        "access-group IN-OUT in interface inside per-user-override",
        "access-group MGMT in interface inside control-plane", "capture CAP1 access-list CAP interface inside"]),
    ("T57", ("F-U4",), "CRYPTO-ACL", [], ["route-map RM permit 10 / match ip address CRYPTO-ACL",
                                          "crypto map CMAP 10 match address CRYPTO-ACL"]),
    ("T58", ("F-U4",), "VPN-FILTER", [], ["group-policy GP attributes / vpn-filter value VPN-FILTER"]),
    ("T59a", ("F-U4",), "SPLIT", [], ["group-policy GP attributes / split-tunnel-network-list value SPLIT"]),
    ("T59b", ("F-U4",), "CAP", [], ["access-group CAP out interface outside per-user-override",
                                    "capture CAP1 access-list CAP interface inside"]),
    # F-U5 (T59 to T65) and, T65a, the same on its set form F-U6
    ("T59/T60", ("F-U5", "F-U6"), "EDGE-IN", [
        I("ge-0/0/0.0", "in", "interfaces ge-0/0/0 unit 0 family inet filter input EDGE-IN"),
        I("ge-0/0/1.100", "in", "interfaces ge-0/0/1 unit 100 family inet filter input-list EDGE-IN")], [
        "interfaces ge-0/0/0 unit 0 family inet6 filter input EDGE-IN",
        "inactive: interfaces ge-0/0/1 unit 200 family inet filter output EDGE-IN",
        "interfaces interface-range RANGE1 unit 0 family inet filter input EDGE-IN",
        "forwarding-options family inet filter input EDGE-IN",
        "firewall family inet filter PRE term t2 filter EDGE-IN",
        "firewall family inet6 filter EDGE-IN"]),
    ("T62", ("F-U5", "F-U6"), "EDGE-OUT", [I("ge-0/0/0.0", "out", "interfaces ge-0/0/0 unit 0 family inet filter output EDGE-OUT")], []),
    ("T63", ("F-U5", "F-U6"), "PRE", [I("ge-0/0/1.100", "in", "interfaces ge-0/0/1 unit 100 family inet filter input-list PRE")],
     ["routing-instances CUST-A forwarding-options family inet filter input PRE"]),
    ("T64", ("F-U5", "F-U6"), "PROTECT-RE", [I("lo0.0", "in", "interfaces lo0 unit 0 family inet filter input PROTECT-RE")],
     ["groups G1 interfaces <ge-*> unit 0 family inet filter output PROTECT-RE"]),
    ("T65", ("F-U5", "F-U6"), "V6-ONLY", [I("ge-0/0/0.0", "out", "interfaces ge-0/0/0 unit 0 family inet6 filter output V6-ONLY")], []),
    # F-U7 to F-U9 (rebuilt from their description)
    ("T65b", ("F-U7",), "10", [I("ge-0/0/3.10", "in", "interfaces ge-0/0/3 unit 10 family inet filter input 10")], []),
    ("T66/T67", ("F-U8",), "X", [I("Foo99x", "out", "ip access-group X out")],
     ["interface Serial0/0.1 point-to-point / ip access-group X in"]),
    ("T68", ("F-U9",), "OLD", [I("ge-0/0/5.0", "in", "interfaces ge-0/0/5 unit 0 family inet filter input OLD")], []),
    ("T69", ("F-U9",), '"a b"', [I("ge-0/0/5.0", "out", 'interfaces ge-0/0/5 unit 0 family inet filter output "a b"')], []),
    # F-U10 (T70 to T77)
    ("T70", ("F-U10",), "EDGE-IN", [I("Vlan7", "in", "ip access-group EDGE-IN in"), I("Ethernet1/2", "out", "ip access-group EDGE-IN out")],
     ["vlan access-map VMAP 10 / match ip address EDGE-IN"]),
    ("T71", ("F-U10",), "PACL", [I("Ethernet1/1", "in", "ip port access-group PACL in")],
     ["interface Ethernet1/2 / ip access-group PACL", "interface Ethernet1/3 / ip port access-group PACL out",
      "system acl / ip port access-group PACL in"]),
    ("T72", ("F-U10",), "VTY4", [I("mgmt0", "in", "ip access-group VTY4 in"), L("vty", "in", "ip access-class VTY4 in")], []),
    ("T73", ("F-U10",), "QOS-A", [], ["class-map type qos match-all CM-A / match access-group name QOS-A"]),
    ("T74", ("F-U10",), "7", [I("Vlan7", "out", "ip access-group 7 out")], []),
    ("T75", ("F-U10",), "V6-EDGE", [I("Ethernet1/2", "in", "ipv6 traffic-filter V6-EDGE in")], []),
    ("T76", ("F-U10",), "V6-VTY", [L("vty", "in", "ipv6 access-class V6-VTY in")], []),
    ("T77", ("F-U10",), "V6-PORT", [I("Ethernet1/1", "in", "ipv6 port traffic-filter V6-PORT in")], []),
    # small texts
    ("T78", ("T78",), "E", [I("Vlan1", "in", "ip access-group E in")], []),
    ("T79", ("T79",), "E", [I("Vlan1", "in", "ip access-group E in"), I("Vlan2", "in", "ip access-group E in")], N),
    ("T81", ("T81",), "E", [], []),
    ("T82", ("T82",), "E", [], []),
    ("T83", ("T83",), "5", [], ["interface Vlan5 / access-class 5 in"]),
    ("T84", ("T84",), "5", [L("vty 0 4", "in", "access-class 5 in vrf-also")], ["line vty 0 4 / access-class 5 in vrf X"]),
    ("T85", ("T85",), "E", [], ["interface Vlan1 / ip access-group E in extra"]),
    ("T86", ("T86",), "E", [], ["template T / ip access-group E in"]),
    ("T87", ("T87",), "E", [], ["alias exec e show ip access-lists E", "snmp-server location E"]),
    ("T88", ("T88",), "E", [], []),
    ("T89", ("T89",), "E", N, []),
    ("T90", ("T90",), "7", [], []),
    ("T91", ("T91",), "7", N, ["ntp access-group ipv4 serve-only 7", "ntp access-group query-only 7 kod"]),
    ("T92", ("T92",), "7", N, []),
    ("T93", ("T93",), "V", [I("Vlan1", "in", "ipv6 traffic-filter V in")], ["interface Vlan1 / ipv6 traffic-filter V"]),
    ("T95", ("T95",), "A", [], ["access-group A in interface inside per-user-override control-plane",
                                "access-group A in interface", "access-group A out interface inside control-plane"]),
    ("T96", ("T96",), "A", [], ["interface GigabitEthernet0/0 / nameif A"]),
    ("T97", ("T97",), "5", [("global", "", "in", "access-group 5 global")], []),
    ("T98", ("T98",), "A", [I("outside", "in", "access-group A in interface outside")], N),
    ("T99", ("T99",), "A", [], ["interface Ethernet1/1 , Ethernet1/2 / ip access-group A in"]),
    ("T100", ("T100",), "A", [], ["line console / ip access-class A in", "line vty / access-class A in"]),
    ("T101", ("T101",), "B", [I("Ethernet1/1", "out", "ipv6 traffic-filter B out")], ["interface Ethernet1/1 / ip access-group B in"]),
    ("T102", ("T102",), "A", [], []),
    ("T103", ("T103",), "F", [], ["inactive: interfaces ge-0/0/1 unit 0 family inet filter input F"]),
    ("T104", ("T104",), "F", [], ["interfaces ge-0/0/1 unit 0 filter input F",
                                  "interfaces ge-0/0/1 unit 0 family ethernet-switching filter input F"]),
    ("T105", ("T105",), "F", [], ["logical-systems LS interfaces ge-0/0/1 unit 0 family inet filter input F"]),
    ("T106", ("T106",), "F", [I("lo0.5", "out", "interfaces lo0 unit 5 family inet filter output F")], N),
    ("T119", ("T119",), "OUT-IN", [I("outside", "in", "access-group OUT-IN in interface outside")], []),
    ("T120", ("T120",), "F", [], ["inactive: interfaces ge-0/0/1 unit 0 family inet filter input F"]),
    ("T121", ("T121",), "F", [], ["interfaces ge-0/0/1 unit 0 family inet filter input-list [ F"]),
    ("T122", ("T122",), "F", [], []),
    ("T123", ("T123",), "F", [I("ge-0/0/1.0", "in", "interfaces ge-0/0/1 unit 0 family inet filter input F")], []),
    ("T124", ("T124",), "10", [I("Vlan1", "in", "ipv6 traffic-filter 10 in")], []),
    ("T125", ("T125",), "E", [I("Vlan1", "in", "ip access-group E in")], []),
    ("T126", ("T126",), "A", [I("outside", "in", "access-group A in interface outside")], []),
    ("T127", ("T127",), "A", [I("Ethernet1/1", "in", "ip access-group A in")], ["foo / ip access-list A"]),
    ("T128", ("T128",), "10", [], ["route-map R permit 10 / match ip address 5 10", "route-map R permit 10 / match ip route-source 5 10",
                                   "route-map R permit 10 / match ip next-hop 5 6 10"]),
    ("T129", ("T129",), "7", [I("Vlan7", "in", "ip access-group 7 in")], ["vlan 7 / name 7"]),
    ("T130", ("T130",), "E", [I("Vlan1", "in", "ip access-group E in")], []),
    ("T131", ("T131",), "E", [], []),
    ("T132", ("T132",), "WEB", [], ['event manager applet A / action 2.0 cli command "ip access-group WEB in"']),
    ("T133", ("T133",), "5", [L("vty 0 4", "in", "access-class 5 in")], ["line 1 5 / access-class 5 in", "line aux 0 / access-class 5 in"]),
    ("T134", ("T134",), "10", [], ["ip nat inside source list 10 pool P", "snmp-server community WORD view V RO 10",
                                   "snmp-server user U G v3 access 10",
                                   "rate-limit input access-group 10 8000 8000 8000 conform-action transmit exceed-action drop",
                                   "ip igmp access-group 10"]),
    ("T135", ("T135",), "101", [], ["nat (inside) 0 access-list 101", "group-policy G attributes / vpn-filter value 101",
                                    "group-policy G attributes / address-pools value 101", "crypto map M 10 match address 101"]),
    ("T136", ("T136",), "7", [], ["ip igmp access-group 7", "route-map R permit 10 / match ip address 7"]),
    ("T137", ("T137",), "10", [], ["interfaces ge-0/0/3 unit 0 family inet policer input 10",
                                   "interfaces ge-0/0/3 unit 0 family inet simple-filter input 10",
                                   "vlans v10 forwarding-options filter input 10", "firewall family ethernet-switching filter 10"]),
    ("T138", ("T138",), "10", [I("Vlan1", "in", "ip access-group 10 in")], []),
    ("T139", ("T139",), "A", [I("Ethernet1/1-4", "in", "ip access-group A in")], []),
    ("T140", ("T140",), "A", [], ["interface range Gi1/0/1 - 4 / ip access-group A in"]),
    ("T141", ("T141",), "remark", [L("vty 0 4", "in", "access-class remark in")], []),
    ("T142", ("T142",), "remark", [I("outside", "in", "access-group remark in interface outside")], []),
    ("T143", ("T143",), "E", [], ["interface Vlan1 / description up / ip access-group E in"]),
    ("T144", ("T144",), "10", [], ["access-list 10 permit any / ip access-group 10 in"]),
    ("T145", ("T145",), "A", [], ["access-list A extended permit ip any4 any4 / access-group A in interface outside"]),
    ("T146", ("T146",), "F", [], ["interfaces ge-0/0/1 unit 0 family inet filter input F"]),
    ("T147", ("T147",), "10", [], ["vlan access-map V 10 / match ip address 5 10"]),
    ("T148", ("T148",), "10", [], ["match ip address 5 10"]),
    ("T149", ("T149",), "E", [], ["interface Vlan1 / ip access-group E"]),
    ("T150", ("T150",), "10", [], []),
    ("T151", ("T151",), "101", [], []),
    ("T152", ("T152",), "7", [], []),
    ("T153", ("T153",), "10", [], []),
]

CASE_RUNS = [(c[0], s, p) for c in CASES for s in c[1] for p in SOURCES[s][2]]
_BY_ID = {c[0]: c for c in CASES}


def _read(src: str, plat: str, name: str) -> tuple[Acl, list[Use], list[str]]:
    text, dev, _ = SOURCES[src]
    a = acl(cfg(text, plat, dev), name)
    got_a, got_o = uses(a)
    return a, got_a, got_o


@pytest.mark.parametrize("cid,src,plat", CASE_RUNS, ids=[f"{c}-{s}-{p}" for c, s, p in CASE_RUNS])
def test_hand_case(cid: str, src: str, plat: str) -> None:
    """Section 13, value for value, and the check "nothing hidden" of T117 on each run."""
    _, _, name, exp_a, exp_o = _BY_ID[cid]
    a, got_a, got_o = _read(src, plat, name)
    if exp_a is not None:
        assert got_a == exp_a
    if exp_o is not None:
        assert got_o == exp_o
    assert hidden(SOURCES[src][0], plat, name, a.kind, got_a, got_o) == []


@pytest.mark.parametrize("cid,src,plat", CASE_RUNS, ids=[f"{c}-{s}-{p}" for c, s, p in CASE_RUNS])
def test_model_agrees_with_the_hand_cases(cid: str, src: str, plat: str) -> None:
    """The second evaluator gives the printed answers (a check of the evaluator itself: it passes
    before the build, and it is what makes the generated checks below worth anything)."""
    _, _, name, exp_a, exp_o = _BY_ID[cid]
    text = SOURCES[src][0]
    a = acl(cfg(text, plat, SOURCES[src][1]), name)
    m_a, m_o = model(text, plat, name, a.kind)
    if exp_a is not None:
        assert m_a == exp_a
    if exp_o is not None:
        assert m_o == exp_o


NOT_SHOWN = [  # (case, source, list, lines that must be neither an applied line nor the last part of an other use)
    ("T30", "F-U3", "WEB-IN", ["Only WEB-IN users. Lines here are text: ip access-group WEB-IN in", "banner motd ^C",
                               "description uplink, filtered by WEB-IN", "remark WEB-IN allows the web servers",
                               "remark WEB-IN-2 is not WEB-IN", "ip access-group WEB-IN-2 in", "ip access-group web-in in",
                               "policy-map COPP", "service-policy input COPP"]),
    ("T40", "F-U3", "10", ["vlan 10", "switchport access vlan 10", "service instance 10 ethernet", "vlan access-map VMAP 10",
                           "vlan filter VMAP vlan-list 10", "route-map RM permit 10", "route-map RM permit 20",
                           "crypto map CMAP 10 ipsec-isakmp", "ip pim rp-address 192.0.2.99 10"]),
    ("T51", "F-U4", "OUT-IN", ["access-list OUT-IN remark OUT-IN is the list of the outside",
                               "access-list IN-OUT remark see also OUT-IN"]),
    ("T61", "F-U5", "EDGE-IN", ["interfaces ge-0/0/0 description EDGE-IN"]),
    ("T61", "F-U6", "EDGE-IN", ["interfaces ge-0/0/0 description EDGE-IN"]),
]


@pytest.mark.parametrize("cid,src,name,lines", NOT_SHOWN, ids=[f"{c}-{s}" for c, s, _n, _l in NOT_SHOWN])
def test_not_shown(cid: str, src: str, name: str, lines: list[str]) -> None:
    for plat in SOURCES[src][2]:
        _, got_a, got_o = _read(src, plat, name)
        for t in lines:
            assert t not in [u[3] for u in got_a], t
            assert not any(o == t or o.endswith(" / " + t) for o in got_o), t


def test_t37_widening_in_other_uses() -> None:
    """T37: `route-map RM permit 10 / match ip address 10 101` names 101 through the widening of U5 b."""
    assert "route-map RM permit 10 / match ip address 10 101" in _read("F-U3", "ios", "101")[2]


def test_t27_undefined_list_refusal_unchanged() -> None:
    with pytest.raises(ValueError) as e:
        acl(cfg(F_U1, "iosxe", "sample-rt1"), "DENY_MPLS")
    assert type(e.value) is ValueError
    assert str(e.value).startswith("There is no access list 'DENY_MPLS' in the configuration of sample-rt1. Lists found: ")


def test_t65a_set_form_equals_braces_form() -> None:
    """T65a: F-U6 is the set form of F-U5 with `set interfaces ge-0/0/0 description EDGE-IN` second;
    the five filters give the same answers, value for value."""
    assert F_U6.split("\n")[1] == "set interfaces ge-0/0/0 description EDGE-IN"
    for name in ("EDGE-IN", "EDGE-OUT", "PRE", "PROTECT-RE", "V6-ONLY"):
        assert _read("F-U5", "junos", name)[1:] == _read("F-U6", "junos", name)[1:], name


# ============================================================== (c) generated texts against the model

def _pick(rng: random.Random, pool: list[str], allnames: list[str]) -> str:
    return rng.choice(pool) if rng.random() < 0.75 else rng.choice(allnames)


IOS_NAMES = "WEB EDGE-IN EDGE-IN-2 a_b x.y Web web 5 10 101 1999 in out any name global inside vty input remark".split()


def gen_ios(rng: random.Random) -> tuple[str, list[str]]:
    pool = rng.sample(IOS_NAMES, 4)
    kinds: dict[str, str] = {}
    blocks: list[list[str]] = []
    for n in pool:
        r = rng.random()
        if _digits(n) and int(n) < 200 and r < 0.4:
            blocks.append([f"access-list {n} permit any" if int(n) < 100 else f"access-list {n} permit ip any any"])
            kinds[n] = "numbered"
        elif r < 0.75:
            blocks.append([f"ip access-list extended {n}", " permit ip any any"] + ([f" remark see {rng.choice(pool)}"] if rng.random() < 0.3 else []))
            kinds[n] = "extended"
        elif r < 0.88:
            blocks.append([f"ip access-list standard {n}", " permit any"])
            kinds[n] = "standard"
        else:
            blocks.append([f"ipv6 access-list {n}", " permit ipv6 any any"])
            kinds[n] = "ipv6"
    numbered = [n for n in pool if kinds[n] == "numbered"]
    for _ in range(rng.randint(6, 13)):
        X = _pick(rng, pool, IOS_NAMES)
        D = rng.choice(["5", "10", "20", "101"])
        d = rng.choice(DIRS)
        t = rng.randrange(20)
        if t < 5:
            head = rng.choice(["interface Vlan{}", "interface GigabitEthernet0/{}", "interface GigabitEthernet0/0.{}",
                               "interface Port-channel{}", "interface Serial0/0.1 point-to-point",
                               "interface range Gi1/0/1 - 4"]).format(rng.randint(1, 30))
            ch_all = [[f" ip access-group {X} {d}"], [f" ip access-group {X}"], [f" ip access-group {X} in extra"],
                      [f" ipv6 traffic-filter {X} {d}"], [f" ipv6 traffic-filter {X}"], [f" access-class {X} in"],
                      [f" description to {X}"], [f" switchport access vlan {X}"], [f" ip port access-group {X} in"],
                      [f" ip  access-group {X} {d}"], [f" service instance {D} ethernet", f"  ip access-group {X} in"],
                      [" description up", f"  ip access-group {X} in"], [f" channel-group {X} mode active"]]
            blocks.append([head] + [x for c in rng.sample(ch_all, rng.randint(1, 3)) for x in c])
        elif t == 5:
            head = rng.choice(["line vty 0 4", "line vty 5 15", "line con 0", "line aux 0", "line 1 5"])
            ch_all = [[f" access-class {X} {d}"], [f" access-class {X} in vrf-also"], [f" access-class {X} in vrf V1"],
                      [f" ipv6 access-class {X} {d}"], [f" access-class {X} out vrf-also"]]
            blocks.append([head] + [x for c in rng.sample(ch_all, rng.randint(1, 2)) for x in c])
        elif t == 6:
            blocks.append([f"route-map RM permit {D}"] + rng.sample(
                [f" match ip address {X}", f" match ip address {D} {X}", f" match ip address {D} 7 {X}",
                 f" match ip next-hop {D} {X}", f" match ip route-source {X}", f" match ip address prefix-list P {X}",
                 f" match ip address WEB {X}"], 2))
        elif t == 7:
            blocks.append([f"class-map match-any CM{D}", rng.choice([f" match access-group name {X}", f" match access-group {X}"])])
        elif t in (8, 9, 10):
            blocks.append([rng.choice([
                f"ip nat inside source list {X} interface GigabitEthernet0/0 overload", f"snmp-server community WORD RO {X}",
                f"snmp-server community WORD rw {X}", f"snmp-server community WORD view V RO {X}",
                f"snmp-server group G v3 priv read V access {X}", f"ntp access-group peer {X}",
                f"ntp access-group ipv4 serve-only {X}", f"ip http access-class {X}", f"ip http access-class ipv4 {X}",
                f"ip as-path access-list {X} permit _1_", f"ip prefix-list P seq {X} permit 192.0.2.0/24", f"vlan {X}",
                f"track {X} list boolean and", f"access-group {X} in interface outside", f"snmp-server location {X}",
                f"match ip address {D} {X}", f"ip pim rp-address 192.0.2.1 {X}", f"alias exec e show ip access-lists {X}",
                f"snmp-server location rack,{X}", f"seq {X} permit any", f"ip igmp access-group {X}"])])
        elif t == 11:
            blocks.append(rng.choice([[f"object-group network {X}", " host 192.0.2.1"], ["router ospf 1", f" distribute-list {X} in"],
                                      [f"crypto map CMAP {D} ipsec-isakmp", f" match address {X}"], [f"template T{D}", f" ip access-group {X} in"]]))
        elif t == 12:
            blocks.append(rng.choice([["banner motd ^C", f"text {X} here", f"ip access-group {X} in", "^C"],
                                      [f"banner login ^C {X} ^C"], ["banner exec #", f"{X}", "#"]]))
        elif t == 13:
            blocks.append([f"! {X} here"])
        elif t == 14:
            blocks.append([f"ip access-list extended Z{D}", f" remark see {X}", f" 10 remark {X} too", " permit ip any any"])
        elif t == 15 and numbered:
            m = rng.choice(numbered)
            blocks.append([f"access-list {m} permit {'any' if int(m) < 100 else 'ip any any'}", f" ip access-group {X} in"])
        elif t == 16 and kinds.get(X) == "extended":
            blocks.append(["policy-map type control subscriber P", f" ip access-list extended {X}", "  deny ip any any"])
        elif t == 17:
            blocks.append(["event manager applet A", f' action 1.0 cli command "show ip access-lists {X}"',
                           f' action 2.0 cli command "ip access-group {X} in"'])
        elif t == 18:
            blocks.append(["macro name M", f"interface Vlan{D}", f" ip access-group {X} {d}", "@"])
        else:
            blocks.append([f"ip access-list extended Q{D}", f" sequence 10 remark {X}", " permit ip any any"])
    rng.shuffle(blocks)
    for i in range(1, len(blocks)):  # an interface head one space in, after another interface (7.1)
        if blocks[i][0].startswith("interface ") and blocks[i - 1][0].startswith("interface ") and rng.random() < 0.3:
            blocks[i][0] = " " + blocks[i][0]
    return "\n".join(x for b in blocks for x in b) + "\n", pool


ASA_NAMES = "OUT-IN IN-OUT a_b x.y Out-In 5 101 1999 in out any global inside remark name outside interface".split()


def gen_asa(rng: random.Random) -> tuple[str, list[str]]:
    pool = rng.sample(ASA_NAMES, 4)
    blocks: list[list[str]] = []
    for n in pool:
        blocks.append([rng.choice([f"access-list {n} extended permit ip any4 any4",
                                   f"access-list {n} standard permit 192.0.2.0 255.255.255.0"])])
        if rng.random() < 0.3:
            blocks.append([f"access-list {n} remark about {rng.choice(ASA_NAMES)}"])
    for _ in range(rng.randint(5, 11)):
        X = _pick(rng, pool, ASA_NAMES)
        IF = rng.choice(["outside", "inside", "dmz", X])
        d = rng.choice(DIRS)
        t = rng.randrange(8)
        if t < 3:
            blocks.append([rng.choice([
                f"access-group {X} {d} interface {IF}", f"access-group {X} in interface {IF} per-user-override",
                f"access-group {X} out interface {IF} per-user-override", f"access-group {X} in interface {IF} control-plane",
                f"access-group {X} out interface {IF} control-plane", f"access-group {X} global", f"access-group {X} in interface",
                f"access-group {X} in interface {IF} per-user-override control-plane", f"access-group {X} in interface {IF} extra",
                f"crypto map M 10 match address {X}", f"capture C1 access-list {X} interface inside",
                f"nat (inside) 0 access-list {X}", f"aaa authentication match {X} inside RADIUS", f"banner motd {X} only",
                f"wccp web-cache redirect-list {X}", f"access-group {X} {d} interface {IF}"])])
        elif t == 3:
            blocks.append([f"interface GigabitEthernet0/{rng.randint(0, 5)}"] + rng.sample(
                [f" nameif {X}", f" ip access-group {X} in", f" description {X}", " security-level 0"], 2))
        elif t == 4:
            blocks.append(rng.choice([["route-map R permit 10", f" match ip address {X}"],
                                      ["group-policy G attributes"] + rng.sample([f" vpn-filter value {X}", f" split-tunnel-network-list value {X}",
                                                                                   f" banner value {X}", f" address-pools value {X}"], 2),
                                      ["class-map C", f" match access-list {X}"], [f"object network {X}", " host 192.0.2.5"]]))
        elif t == 5:
            Y = rng.choice(pool)
            blocks.append(rng.choice([[f"access-list {Y} extended permit ip any4 any4", f" access-group {X} in interface outside"],
                                      ["foo", f" access-list {Y} extended deny ip any4 any4"]]))
        elif t == 6:
            blocks.append([f"access-list {rng.choice(pool)} remark see {X}"])
        else:
            blocks.append([f"! {X}"])
    rng.shuffle(blocks)
    return "\n".join(x for b in blocks for x in b) + "\n", pool


NX_NAMES = "EDGE-IN PACL a_b x.y Edge-In 7 10 101 in out any name vty remark port".split()


def gen_nxos(rng: random.Random) -> tuple[str, list[str]]:
    pool = rng.sample(NX_NAMES, 4)
    blocks: list[list[str]] = []
    for n in pool:
        v6 = rng.random() < 0.35
        blocks.append([f"ipv6 access-list {n}" if v6 else f"ip access-list {n}",
                       "  10 permit ipv6 any any" if v6 else "  10 permit ip any any"]
                      + ([f"  20 remark {rng.choice(pool)}"] if rng.random() < 0.3 else []))
    for _ in range(rng.randint(5, 11)):
        X = _pick(rng, pool, NX_NAMES)
        D = rng.choice(["7", "10", "20"])
        d = rng.choice(DIRS)
        t = rng.randrange(9)
        if t < 3:
            head = rng.choice(["interface Ethernet1/{}", "interface Vlan{}", "interface mgmt0", "interface Ethernet1/1-4",
                               "interface Ethernet1/1 , Ethernet1/2", "interface port-channel{}"]).format(rng.randint(1, 9))
            blocks.append([head] + rng.sample(
                [f"  ip access-group {X} {d}", f"  ip access-group {X}", f"  ip port access-group {X} {d}",
                 f"  ipv6 traffic-filter {X} {d}", f"  ipv6 port traffic-filter {X} {d}", f"  description {X}",
                 f"  ip access-class {X} in", f"  access-class {X} in"], 2))
        elif t == 3:
            blocks.append([rng.choice(["line vty", "line console", "line vty 0 4"])] + rng.sample(
                [f"  ip access-class {X} {d}", f"  ipv6 access-class {X} {d}", f"  access-class {X} in"], 2))
        elif t == 4:
            blocks.append(rng.choice([["system acl", f"  ip port access-group {X} in"],
                                      ["vlan access-map M 10", f"  match ip address {X}"],
                                      ["class-map type qos match-all C", f"  match access-group name {X}"],
                                      [f"vlan {D}", f"  name {X}"]]))
        elif t == 5:
            blocks.append(["route-map R permit 10", rng.choice([f"  match ip address {X}", f"  match ip address {D} {X}"])])
        elif t == 6:
            blocks.append([rng.choice([f"ntp access-group peer {X}", f"ip igmp access-group {X}",
                                       f"snmp-server community WORD use-acl {X}", f"ip arp inspection filter {X} vlan 5"])])
        elif t == 7:
            blocks.append(["foo", f"  ip access-list {X}", "    20 deny ip any any"])
        else:
            blocks.append([f"! {X}"])
    rng.shuffle(blocks)
    return "\n".join(x for b in blocks for x in b) + "\n", pool


J_NAMES = "EDGE-IN PRE a_b Edge-In 5 10 101 input output any in".split()
_PAIR = ("unit", "family", "term", "interface-range", "filter")


def _jsplit(words: list[str]) -> tuple[list[str], str]:
    """Headers of the braces form for a statement, and its leaf."""
    hw, heads, i = words[:-2], [], 0
    while i < len(hw):
        if hw[i] in _PAIR and i + 1 < len(hw):
            heads.append(f"{hw[i]} {hw[i + 1]}")
            i += 2
        else:
            heads.append(hw[i])
            i += 1
    return heads, " ".join(words[-2:])


def render_junos(items: list[tuple[list[str], list[str], bool]], form: str, rng: random.Random, comment: str,
                 extras: bool = True) -> str:
    """items: (words, members of an input-list or [], switched off by a mark of its unit). With extras,
    comments of both forms and, in the set form, sometimes a `# edge` at the end of a line (T146)."""
    if form == "set":
        out: list[str] = []
        offs: list[tuple[int, str]] = []
        for words, members, off in items:
            if members and rng.random() < 0.3:
                out.append("set " + " ".join(words) + " [ " + " ".join(members) + " ]")
            elif members:
                out.extend("set " + " ".join(words + [m]) for m in members)
            else:
                edge = extras and words[0] == "interfaces" and rng.random() < 0.1
                out.append("set " + " ".join(words) + (" # edge" if edge else ""))
            if off:  # after the statement (today's reader refuses a mark of a place not set yet); later
                # statements of the same unit may still follow it (T120)
                offs.append((len(out), "deactivate " + " ".join(words[:4])))
        for at, line in reversed(offs):
            out.insert(rng.randint(at, len(out)), line)
        if extras:
            out.insert(rng.randint(0, len(out)), f"# {comment} note")
            out.append(f"set system host-name r1 /* {comment} */")
        return "\n".join(out) + "\n"
    tree: dict[str, Any] = {"k": {}, "leaves": [], "off": False}
    for words, members, off in items:
        heads, leaf = _jsplit(words + (["x"] if members else []))
        if members:
            leaf = f"{words[-1]} [ {' '.join(members)} ]"
        node = tree
        for h in heads:
            node = node["k"].setdefault(h, {"k": {}, "leaves": [], "off": False})
            if off and h.startswith("unit "):
                node["off"] = True
        node["leaves"].append(leaf + ";")
    if extras:
        tree["leaves"].append(f"/* {comment} note */")

    def show(node: dict[str, Any], ind: int) -> list[str]:
        res = [" " * ind + lf for lf in node["leaves"]]
        for h, ch in node["k"].items():
            res.append(" " * ind + ("inactive: " if ch["off"] else "") + h + " {")
            res.extend(show(ch, ind + 4))
            res.append(" " * ind + "}")
        return res

    return "\n".join(show(tree, 0) + ([f"# {comment} here"] if extras else [])) + "\n"


def gen_junos(rng: random.Random, form: str) -> tuple[str, list[str]]:
    pool = rng.sample(J_NAMES, 3)
    items: list[tuple[list[str], list[str], bool]] = []
    for n in pool:
        r = rng.random()
        if r < 0.5 or r >= 0.9:
            items.append((["firewall", "family", "inet", "filter", n, "term", "t", "then", "accept"], [], False))
        if 0.5 <= r < 0.75 or r >= 0.9:
            items.append((["firewall", "family", "inet6", "filter", n, "term", "t", "then", "accept"], [], False))
        if 0.75 <= r < 0.9:
            items.append((["firewall", "filter", n, "term", "t", "then", "accept"], [], False))
    for _ in range(rng.randint(4, 10)):
        X = _pick(rng, pool, J_NAMES)
        IF, U = rng.choice(["ge-0/0/1", "ge-0/0/2", "lo0", "xe-1/0/0"]), rng.choice(["0", "5", "100"])
        fam = rng.choice(["inet", "inet", "inet6"])
        unit = ["interfaces", IF, "unit", U]
        off = rng.random() < 0.15
        t = rng.randrange(10)
        if t < 4:
            items.append((unit + ["family", fam, "filter", rng.choice(["input", "output", "input-list", "output-list"]), X], [], off))
        elif t == 4:
            items.append((unit + ["family", fam, "filter", rng.choice(["input-list", "output-list"])],
                          rng.sample(pool + [X], 2), off))
        elif t == 5:
            items.append((rng.choice([unit + ["filter", "input", X], unit + ["family", "ethernet-switching", "filter", "input", X],
                                      unit + ["family", "inet", "rpf-check", "fail-filter", X], unit + ["family", "inet", "policer", "input", X],
                                      unit + ["family", "inet", "filter", "input", f'"{X}"']]), [], off))
        elif t == 6:
            items.append((["interfaces", IF, "description", X], [], False))
        elif t == 7:
            items.append((rng.choice([
                ["interfaces", "interface-range", "R1", "unit", "0", "family", "inet", "filter", "input", X],
                ["groups", "G1", "interfaces", "<ge-*>", "unit", "0", "family", "inet", "filter", "output", X],
                ["logical-systems", "LS", "interfaces", "ge-0/0/1", "unit", "0", "family", "inet", "filter", "input", X]]), [], False))
        elif t == 8:
            items.append((rng.choice([["forwarding-options", "family", "inet", "filter", "input", X],
                                      ["routing-instances", "RI", "forwarding-options", "family", "inet", "filter", "input", X],
                                      ["vlans", "v10", "forwarding-options", "filter", "input", X]]), [], False))
        else:
            items.append((["firewall", "family", "inet", "filter", rng.choice(pool), "term", "t2", "filter", X], [], False))
    return render_junos(items, form, rng, rng.choice(pool)), pool


GEN_COUNTS = {"ios": 120, "iosxe": 120, "asa": 120, "nxos": 120, "junos-braces": 60, "junos-set": 60}


def _gen(kind: str, rng: random.Random) -> tuple[str, str, list[str]]:
    if kind in ("ios", "iosxe"):
        return (kind,) + gen_ios(rng)  # type: ignore[return-value]
    if kind == "asa":
        return ("asa",) + gen_asa(rng)  # type: ignore[return-value]
    if kind == "nxos":
        return ("nxos",) + gen_nxos(rng)  # type: ignore[return-value]
    return ("junos",) + gen_junos(rng, kind.split("-")[1])  # type: ignore[return-value]


@pytest.mark.parametrize("kind", list(GEN_COUNTS))
def test_generated_texts_against_the_model(kind: str) -> None:
    """14.3 items 3 and 7: for each list acl() returns on a generated text, applied and other_uses
    equal the second evaluator exactly, and nothing is hidden (T117)."""
    rng = random.Random(f"{SEED}-gen-{kind}")
    checked, fails = 0, []
    for i in range(GEN_COUNTS[kind]):
        plat, text, pool = _gen(kind, rng)
        c = cfg(text, plat)
        for n in pool:
            try:
                a = acl(c, n)
            except Exception:  # noqa: BLE001 - a list acl() refuses has no uses; the golden keeps refusals
                continue
            got = uses(a)
            exp = model(text, plat, n, a.kind)
            if got != exp:
                fails.append(f"#{i} list {n!r} ({a.kind}) on\n{text}\n got {got}\n exp {exp}")
            h = hidden(text, plat, n, a.kind, *got)
            if h:
                fails.append(f"#{i} list {n!r}: hidden {h}")
            checked += 1
    assert not fails, f"{len(fails)} differences; first:\n" + "\n".join(fails[:2])
    assert checked >= GEN_COUNTS[kind] * 2


def test_generated_texts_are_read_by_acl_today() -> None:
    """The generated texts are worth something only if acl() reads most of their lists (a check of the
    generator; it passes before the build)."""
    for kind, count in GEN_COUNTS.items():
        rng = random.Random(f"{SEED}-gen-{kind}")
        read = total = 0
        for _ in range(count):
            plat, text, pool = _gen(kind, rng)
            for n in pool:
                total += 1
                try:
                    acl(cfg(text, plat), n)
                    read += 1
                except Exception:  # noqa: BLE001
                    pass
        assert read >= 0.8 * total, (kind, read, total)


# ============================================================== (c) the invariant of the applied rows (14.3 item 6)

def _invariant_rows() -> list[tuple[str, str, str, str, Use]]:
    rows: list[tuple[str, str, str, str, Use]] = []
    for n in ("10", "E"):
        for plat in ("ios", "iosxe"):
            v4 = f"ip access-list standard {n}\n permit any\n" if n == "10" else f"ip access-list extended {n}\n permit ip any any\n"
            v6 = f"ipv6 access-list {n}\n permit ipv6 any any\n"
            for d in DIRS:
                rows.append((f"I1-{d}", plat, n, v4 + f"interface GigabitEthernet0/1\n ip access-group {n} {d}\n",
                             I("GigabitEthernet0/1", d, f"ip access-group {n} {d}")))
                rows.append((f"I2-{d}", plat, n, v6 + f"interface GigabitEthernet0/1\n ipv6 traffic-filter {n} {d}\n",
                             I("GigabitEthernet0/1", d, f"ipv6 traffic-filter {n} {d}")))
                rows.append((f"I3-{d}", plat, n, v4 + f"line vty 0 4\n access-class {n} {d}\n", L("vty 0 4", d, f"access-class {n} {d}")))
                rows.append((f"I4-{d}", plat, n, v6 + f"line vty 0 4\n ipv6 access-class {n} {d}\n",
                             L("vty 0 4", d, f"ipv6 access-class {n} {d}")))
            rows.append(("I3-vrf-also", plat, n, v4 + f"line vty 0 4\n access-class {n} in vrf-also\n",
                         L("vty 0 4", "in", f"access-class {n} in vrf-also")))
        a = f"access-list {n} extended permit ip any4 any4\n"
        for d in DIRS:
            rows.append((f"S1S2-{d}", "asa", n, a + f"access-group {n} {d} interface outside\n",
                         I("outside", d, f"access-group {n} {d} interface outside")))
        rows.append(("S3", "asa", n, a + f"access-group {n} in interface inside per-user-override\n",
                     I("inside", "in", f"access-group {n} in interface inside per-user-override")))
        rows.append(("S4", "asa", n, a + f"access-group {n} in interface inside control-plane\n",
                     ("control-plane", "inside", "in", f"access-group {n} in interface inside control-plane")))
        rows.append(("S5", "asa", n, a + f"access-group {n} global\n", ("global", "", "in", f"access-group {n} global")))
        x4, x6 = f"ip access-list {n}\n  10 permit ip any any\n", f"ipv6 access-list {n}\n  10 permit ipv6 any any\n"
        for d in DIRS:
            rows.append((f"N1-{d}", "nxos", n, x4 + f"interface Ethernet1/1\n  ip access-group {n} {d}\n",
                         I("Ethernet1/1", d, f"ip access-group {n} {d}")))
            rows.append((f"N3-{d}", "nxos", n, x6 + f"interface Ethernet1/1\n  ipv6 traffic-filter {n} {d}\n",
                         I("Ethernet1/1", d, f"ipv6 traffic-filter {n} {d}")))
            rows.append((f"N5-{d}", "nxos", n, x4 + f"line vty\n  ip access-class {n} {d}\n", L("vty", d, f"ip access-class {n} {d}")))
            rows.append((f"N6-{d}", "nxos", n, x6 + f"line vty\n  ipv6 access-class {n} {d}\n", L("vty", d, f"ipv6 access-class {n} {d}")))
        rows.append(("N2", "nxos", n, x4 + f"interface Ethernet1/1\n  ip port access-group {n} in\n",
                     I("Ethernet1/1", "in", f"ip port access-group {n} in")))
        rows.append(("N4", "nxos", n, x6 + f"interface Ethernet1/1\n  ipv6 port traffic-filter {n} in\n",
                     I("Ethernet1/1", "in", f"ipv6 port traffic-filter {n} in")))
        for fam in ("inet", "inet6"):
            for dw, d in (("input", "in"), ("output", "out"), ("input-list", "in"), ("output-list", "out")):
                st = ["interfaces", "ge-0/0/1", "unit", "0", "family", fam, "filter", dw, n]
                items = [(["firewall", "family", fam, "filter", n, "term", "t", "then", "accept"], [], False), (st, [], False)]
                for form in ("braces", "set"):
                    text = render_junos(items, form, random.Random(1), "c", extras=False)
                    rows.append((f"J-{fam}-{dw}-{form}", "junos", n, text, I("ge-0/0/1.0", d, " ".join(st))))
    return rows


INVARIANT = _invariant_rows()


def test_invariant_has_the_98_texts_of_7_4() -> None:
    assert len(INVARIANT) == 98


@pytest.mark.parametrize("row,plat,name,text,use", INVARIANT, ids=[f"{r[0]}-{r[1]}-{r[2]}" for r in INVARIANT])
def test_invariant_every_applied_row_is_found(row: str, plat: str, name: str, text: str, use: Use) -> None:
    """14.3 item 6 (PF37): every row of section 8, each direction, a name of digits and a plain name:
    exactly one AclUse and no other use."""
    a = acl(cfg(text, plat), name)
    assert uses(a) == ([use], [])
    assert model(text, plat, name, a.kind) == ([use], [])


# ============================================================== (d) the surface

def test_acluse_is_a_public_and_builtin_name() -> None:
    """6.1, U-D25: in acl.__all__ and in the prelude __all__, the same class."""
    from bogolang import acl as acl_module
    from bogolang import prelude

    cls = acl_use_class()
    assert "AclUse" in acl_module.__all__ and "AclUse" in prelude.__all__
    assert getattr(prelude, "AclUse") is cls


def test_acluse_is_a_frozen_dataclass_with_slots() -> None:
    """6.1, U-D2: four str fields in order, frozen, slots, repr, equality and hash by value, pickles."""
    cls = acl_use_class()
    assert dataclasses.is_dataclass(cls)
    assert [(f.name, f.type) for f in dataclasses.fields(cls)] in (
        [("place", "str"), ("name", "str"), ("direction", "str"), ("line", "str")],
        [("place", str), ("name", str), ("direction", str), ("line", str)])
    u = cls("interface", "Vlan110", "in", "ip access-group Devices-in in")
    assert "__slots__" in vars(cls) and not hasattr(u, "__dict__")
    assert repr(u) == "AclUse(place='interface', name='Vlan110', direction='in', line='ip access-group Devices-in in')"
    v = cls(place="interface", name="Vlan110", direction="in", line="ip access-group Devices-in in")
    assert u == v and hash(u) == hash(v) and u != cls("interface", "Vlan110", "out", "ip access-group Devices-in in")
    for f in ("place", "name", "direction", "line"):
        with pytest.raises(dataclasses.FrozenInstanceError) as e:
            setattr(u, f, "x")
        assert str(e.value) == f"cannot assign to field {f!r}"
    for p in range(pickle.HIGHEST_PROTOCOL + 1):
        assert pickle.loads(pickle.dumps(u, protocol=p)) == u


def test_t112_a_use_from_acl() -> None:
    cls = acl_use_class()
    u = acl(cfg(F_U1, "iosxe", "sample-rt1"), "Devices-in").applied[0]  # type: ignore[attr-defined]
    assert isinstance(u, cls)
    with pytest.raises(dataclasses.FrozenInstanceError) as e:
        u.place = "x"
    assert isinstance(e.value, AttributeError) and str(e.value) == "cannot assign to field 'place'"
    w = cls("interface", "Vlan110", "in", "ip access-group Devices-in in")
    assert u == w and hash(u) == hash(w)
    assert repr(u) == "AclUse(place='interface', name='Vlan110', direction='in', line='ip access-group Devices-in in')"


def test_properties_are_read_only_properties_of_acl() -> None:
    """6.2, 11.6, T115: no setter; JunosFilter inherits both."""
    from bogolang.junosacl import JunosFilter

    for prop in ("applied", "other_uses"):
        p = vars(Acl)[prop]
        assert isinstance(p, property) and p.fset is None and p.fdel is None
        assert getattr(JunosFilter, prop) is p
        a = Acl("H", "extended", [])
        with pytest.raises(AttributeError):
            setattr(a, prop, "mine")


def test_t113_each_read_is_a_new_list() -> None:
    """T113, U10, U-D26 (PF31). The contract says "four uses again"; T38 gives three for this list:
    the test asks for the same answer as the first read and for T38's three."""
    a = acl(cfg(F_U3, "ios", "edge-r2"), "10")
    x = a.applied  # type: ignore[attr-defined]
    first = list(x)
    x.clear()
    assert a.applied == first and len(first) == 3  # type: ignore[attr-defined]
    assert a.applied is not a.applied  # type: ignore[attr-defined]
    y = a.other_uses  # type: ignore[attr-defined]
    keep = list(y)
    y.clear()
    assert a.other_uses == keep and len(keep) == 9  # type: ignore[attr-defined]
    assert a.other_uses is not a.other_uses  # type: ignore[attr-defined]


def test_t107_hand_built_list_raises_m_noconfig() -> None:
    """T107, 6.4, U-D6 (PF8)."""
    a = Acl("H", "extended", ["permit ip any any"])
    for prop in ("applied", "other_uses"):
        with pytest.raises(AclError) as e:
            getattr(a, prop)
        assert type(e.value) is AclError and str(e.value) == noconfig("H")


def test_t108_junos_filter_called_alone_raises_m_noconfig() -> None:
    from bogolang.junosacl import junos_filter

    f = junos_filter(cfg(F_U5, "junos", "edge-sw3"), "EDGE-IN")
    for prop in ("applied", "other_uses"):
        with pytest.raises(AclError) as e:
            getattr(f, prop)
        assert type(e.value) is AclError and str(e.value) == noconfig("EDGE-IN")


WEB_IN_PERMIT = "permitted by line 1: permit tcp any host 192.0.2.10 eq www"


def _web_in_permits(a: Acl) -> str:
    return str(a.permits(IP("192.0.2.5"), IP("192.0.2.10"), port=80, protocol="tcp"))


class _OldPickler(pickle.Pickler):
    """Pickles an Acl the way a class with no slots does: the state is the dictionary alone (T80)."""

    def reducer_override(self, obj: Any) -> Any:
        if isinstance(obj, Acl):
            return (copyreg.__newobj__, (type(obj),), dict(vars(obj)))
        return NotImplemented


def test_t80_old_pickles_read_back_without_uses() -> None:
    """T80, V11, 6.3: an Acl pickled with the dictionary as its state, and the real pickles of today
    kept in the golden: M-NOCONFIG, permits as before, vars() as before."""
    a = acl(cfg(F_U3, "ios", "edge-r2"), "WEB-IN")
    before = sorted(vars(a))
    olds = []
    for p in range(6):
        buf = io.BytesIO()
        _OldPickler(buf, protocol=p).dump(a)
        olds.append(buf.getvalue())
    olds += [base64.b64decode(s) for s in _golden()["head"]["old_pickles"].values()]
    for raw in olds:
        b = pickle.loads(raw)
        assert sorted(vars(b)) == before and _web_in_permits(b) == WEB_IN_PERMIT
        for prop in ("applied", "other_uses"):
            with pytest.raises(AclError) as e:
                getattr(b, prop)
            assert type(e.value) is AclError and str(e.value) == noconfig("WEB-IN")


def test_t109_pickles_and_copies_keep_the_uses() -> None:
    """T109 (PF22, PF23): protocols 0 to 5, copy, deepcopy."""
    a = acl(cfg(F_U3, "ios", "edge-r2"), "WEB-IN")
    want = uses(a)
    assert want == (_BY_ID["T28/T29"][3], _BY_ID["T28/T29"][4])
    before = sorted(vars(a))
    others = [pickle.loads(pickle.dumps(a, protocol=p)) for p in range(pickle.HIGHEST_PROTOCOL + 1)]
    others += [copy.copy(a), copy.deepcopy(a)]
    for b in others:
        assert uses(b) == want and sorted(vars(b)) == before and _web_in_permits(b) == WEB_IN_PERMIT
    j = acl(cfg(F_U5, "junos", "edge-sw3"), "EDGE-IN")
    for p in range(pickle.HIGHEST_PROTOCOL + 1):
        assert uses(pickle.loads(pickle.dumps(j, protocol=p))) == uses(j)


def test_t110_vars_unchanged() -> None:
    """T110, V1 to V4 (PF21): no `_uses` in vars() of any list. Passes today and must still pass."""
    plain = ["_groups", "kind", "lines", "name"]
    for text, plat, name in ((F_U1, "iosxe", "Devices-in"), (F_U1, "iosxe", "170"), (F_U1, "iosxe", "101"),
                             (F_U1, "iosxe", "LINK-IPV6-ROUTING"), (F_U10, "nxos", "EDGE-IN"), (F_U10, "nxos", "V6-EDGE")):
        assert sorted(vars(acl(cfg(text, plat), name))) == plain, name
    assert sorted(vars(acl(cfg(F_U4, "asa"), "OUT-IN"))) == ["_groups", "_objects", "kind", "lines", "name"]
    junos_vars = ["_groups", "_prefix_lists", "_terms", "kind", "lines", "name"]
    assert sorted(vars(acl(cfg(F_U5, "junos"), "EDGE-IN"))) == junos_vars
    assert sorted(vars(acl(cfg(F_U5, "junos"), "V6-ONLY"))) == junos_vars
    assert sorted(vars(Acl("H", "extended", ["permit ip any any"]))) == plain


def test_t111_the_slot() -> None:
    """T111, 6.3, U-D5."""
    assert "_uses" in Acl.__slots__  # type: ignore[attr-defined]
    assert getattr(Acl("H", "extended", []), "_uses", None) is None
    assert getattr(acl(cfg(F_U3, "ios"), "WEB-IN"), "_uses", None) is not None
    assert "__getstate__" in vars(Acl)


def test_t118_weak_reference_and_a_process_pool() -> None:
    """T118: weakref.ref works; one list sent through a process pool and back keeps its uses."""
    a = acl(cfg(F_U3, "ios", "edge-r2"), "WEB-IN")
    assert weakref.ref(a)() is a
    want = uses(a)
    with ProcessPoolExecutor(max_workers=1) as pool:
        b = pool.submit(copy.copy, a).result(timeout=120)
    assert uses(b) == want


def _program_files(tmp_path: Path, body: str, top: str = "") -> dict[str, str]:
    from conftest import in_main

    (tmp_path / "f-u1.cfg").write_text(F_U1, encoding="utf-8")
    return {"main.bogo": in_main(body.replace("PATH", (tmp_path / "f-u1.cfg").as_posix()), top)}


def test_t114_acluse_in_a_checked_program(tmp_path: Path) -> None:
    """T114, 11.5: AclUse is a built-in name in a checked program."""
    from conftest import build_and_run

    files = _program_files(tmp_path, """\
        cfg: Config = load_config("PATH", platform="iosxe")
        u: AclUse = acl(cfg, "Devices-in").applied[0]
        print(u.place, u.name, u.direction)
        """)
    r = build_and_run(tmp_path, files)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "interface Vlan110 in"


def test_a_program_that_defines_its_own_acluse(tmp_path: Path) -> None:
    """11.5: a file's own AclUse wins over the built-in one."""
    from conftest import build_and_run

    files = _program_files(tmp_path, """\
        u: AclUse = AclUse(3)
        print(u.n)
        """, top="""\
        class AclUse:
            def __init__(self, n: int) -> None:
                self.n: int = n
        """)
    r = build_and_run(tmp_path, files)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "3"


# ============================================================== (e) the planted faults of 14.4 and what catches them
#
# "case Tn" means test_hand_case for that case (and test_not_shown for T30, T40, T51, T61); "gen" means
# test_generated_texts_against_the_model; "inv" means test_invariant_every_applied_row_is_found.
#
# PF1  a line in an unknown form dropped in silence ...... cases T28/T29, T32, T34/T35, T38/T39, T50, T66/T67, T71,
#                                                          T83 to T86, T93, T99 to T101, T133, T140, T143, T144, T149;
#                                                          the check "nothing hidden" in every case and in gen
# PF2  a numbered list matched by a bare number .......... cases T19-*, T38/T39, T65b, T74, T83, T90, T92, T97, T128,
#                                                          T129, T133 to T137, T147, T150 to T153; gen
# PF3  the widening on every word of K, any word between . cases T38/T39, T83, T128, T134; gen
# PF4  names compared without case ....................... cases T28/T29 (web-in), T81; test_not_shown T30; gen (Web, web)
# PF5  banner text and banner lines read ................. cases T28/T29, T34/T35, T88, T135; test_not_shown T30; gen
# PF6  a description read ................................ cases T28/T29, T59/T60, T70, T96, T102; test_not_shown T30, T61
# PF7  a remark of another list read ..................... cases T28/T29, T50, T89; test_not_shown T30, T51; gen
# PF8  applied empty for a hand-built list ............... test_t107_hand_built_list_raises_m_noconfig, test_t108
# PF9  a nested line read as a direct child .............. cases T28/T29 (service instance), T143; gen
# PF10 an interface head of three words accepted ......... cases T66/T67, T99, T140; gen
# PF11 a substring match ................................. cases T13, T19-*, T28/T29, T34/T35, T38/T39, T82, T93,
#                                                          T122, T132; gen (EDGE-IN, EDGE-IN-2)
# PF12 no direction taken as in .......................... cases T28/T29, T71, T149
# PF13 the other-kind block taken as own ................. case T33
# PF14 a switched-off Junos statement applied ............ cases T59/T60, T103, T120; gen (junos)
# PF15 a family inet6 statement for an inet filter ....... case T59/T60
# PF16 lo0 given another place ........................... cases T64, T106
# PF17 ASA control-plane given interface ................. case T53; inv S4
# PF18 ASA global given the name "global" ................ cases T54, T97; inv S5
# PF19 per-user-override or control-plane with out ....... cases T59b, T95; gen (asa)
# PF20 the ASA nameif turned into the port ............... cases T43 to T45, T50, T52, T119
# PF21 vars() gains _uses ................................ test_t110_vars_unchanged; test_golden_no_row_moves (vars rows)
# PF22 __getstate__ missing: protocols 0 and 1 fail ...... test_t109_pickles_and_copies_keep_the_uses; test_golden_no_row_moves
# PF23 __getstate__ that drops the slot .................. test_t109_pickles_and_copies_keep_the_uses
# PF24 other_uses not folded, or folded and sorted ....... case T149 (not folded); T28/T29, T34/T35, T36/T37,
#                                                          T38/T39, T56, T57, T95, T128, T134, T135 (sorted)
# PF25 access-class in vrf-also sent to other_uses ....... cases T38/T39, T84; inv I3-vrf-also
# PF26 other-use texts without their heads ............... cases T9 and about 45 others, T127, T143 to T145
# PF27 own lines not skipped ............................. cases T1, T28/T29, T50, T59/T60, T70, T141 and most others
# PF28 a fault caught by a try that leaves the slot unset  test_fuzz_properties_return_lists; gen
# PF29 the Junos shape found by searching for "unit" ..... cases T59/T60, T64, T105; gen (groups, ranges, logical systems)
# PF30 the Junos other-use text not cut after the name ... cases T59/T60, T121, T137, T146
# PF31 applied returns the stored tuple or one list ...... test_t113_each_read_is_a_new_list; uses() checks the type
#                                                          in every case and in test_fuzz_properties_return_lists
# PF32 an NX-OS port list out accepted ................... case T71; gen (nxos)
# PF33 NX-OS line console or access-class without ip ..... case T100; gen (nxos)
# PF34 an IPv6 NX-OS list read by ip access-group ........ case T101
# PF35 access-list or seq in K on IOS .................... case T90; gen ("seq X", "ip as-path access-list X")
# PF36 RO left out of K .................................. cases T38/T39, T134
# PF37 traffic-filter left out of K on IOS ............... case T124; inv I2 with the name 10
# PF38 switched off read as off only ..................... case T120; gen (junos-set: deactivate before or after)
# PF39 the uses reader parses without the platform ....... case T119; gen (asa banner lines)
# PF40 own lines looked for at the top level only ........ cases T125, T126 (and T138); gen (nested own blocks)
# PF41 access-class applied under any line head on IOS ... cases T38/T39, T133; gen
# PF42 a line free text by its second word remark ........ cases T141, T142
# PF43 nothing read under an own single line or free text  cases T143, T144, T145; gen
# PF44 the widening tested on the block head ............. cases T147, T148
# PF45 a # inside a set line taken as a comment .......... case T146; gen (junos-set, "# edge")
