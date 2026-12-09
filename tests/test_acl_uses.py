"""Where a list is applied: Acl.applied and Acl.other_uses (DESIGN.md 90.56).

The builder's own tests (14.2): the cases of section 13 with their fixtures F-U3 to F-U10 written here
as text (F-U1 and F-U2 are tests/acl_real), the surface cases, and the invariant of the applied rows
(7.4). The independent evaluator is tests/test_acl_uses_independent.py.
"""
from __future__ import annotations

import concurrent.futures
import copy
import dataclasses
import pickle
import time
import weakref
from pathlib import Path

import pytest
from conftest import build_and_run, in_main

from bogolang import junos
from bogolang.acl import Acl, AclError, AclUse, acl
from bogolang.device import Config, Device
from bogolang.junosacl import junos_filter
from bogolang.net import IP

REAL = Path(__file__).parent / "acl_real"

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

F_U6 = "\n".join(junos.set_lines(F_U5)) + "\n"  # 12: made from F-U5 by today's set_lines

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
            term t {
                then accept;
            }
        }
    }
}
"""

F_U8 = """\
interface Serial0/0.1 point-to-point
 ip access-group X in
interface Foo99x
 ip access-group X out
ip access-list extended X
 permit ip any any
ip access-list extended X
 deny ip any any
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
        term t {
            then accept;
        }
    }
    family inet {
        filter "a b" {
            term t {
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


def C(text: str, plat: str, name: str = "r1") -> Config:
    return Config(Device(name=name, ip=IP("192.0.2.1"), platform=plat), text, "2026-12-07T00:00:00+00:00")


def uses(text: str, plat: str, n: str) -> tuple[list[tuple[str, ...]], list[str]]:
    a = acl(C(text, plat), n)
    return [dataclasses.astuple(u) for u in a.applied], a.other_uses


I, L, E = "interface", "line", []
S1 = (REAL / "ios-sample.cfg").read_text(encoding="utf-8")
S2 = (REAL / "asa-sample.cfg").read_text(encoding="utf-8")
ACL_E = "ip access-list extended E\n permit ip any any\n"

T29 = ["ipv6 access-list WEB-IN", "object-group network WEB-IN", "interface GigabitEthernet0/0 / ipv6 traffic-filter WEB-IN in",
       "interface GigabitEthernet0/1 / ip access-group WEB-IN",
       "interface GigabitEthernet0/2 / service instance 10 ethernet / ip access-group WEB-IN in",
       "vlan access-map VMAP 10 / match ip address WEB-IN", "class-map match-any CM-WEB / match access-group name WEB-IN",
       "access-group WEB-IN in interface outside", "line vty 5 15 / access-class WEB-IN in extra"]
T35 = ["interface GigabitEthernet0/0 / ip access-group WEB-IN in", "interface GigabitEthernet0/0 / ipv6 traffic-filter WEB-IN in",
       "interface Port-channel1 / ip access-group WEB-IN in", "interface Vlan10 / ip access-group 10 in",
       "interface GigabitEthernet0/1 / ip access-group WEB-IN-2 in", "interface GigabitEthernet0/2 / ip access-group V6-ONLY in",
       "interface GigabitEthernet0/2 / service instance 10 ethernet / ip access-group WEB-IN in",
       "interface Tunnel5 / ip access-group web-in in", "router ospf 1 / distribute-list 10 in",
       "access-group WEB-IN in interface outside", "line con 0 / access-class 10 in", "line vty 0 4 / access-class 10 in vrf-also",
       "line vty 0 4 / ipv6 access-class V6-ONLY in", "line vty 5 15 / access-class WEB-IN in extra"]
T36 = ["class-map match-all CM-NUM / match access-group 101", "route-map RM permit 10 / match ip address 10 101",
       "ip nat inside source list 101 interface GigabitEthernet0/0 overload", "crypto map CMAP 10 ipsec-isakmp / match address 101"]
T39 = ["route-map RM permit 10 / match ip address 10 101", "route-map RM permit 20 / match ip next-hop 10",
       "router ospf 1 / distribute-list 10 in", "snmp-server group NMS v3 priv read V access 10", "ntp access-group peer 10",
       "ip http access-class 10", "ip http access-class ipv4 10", "snmp-server community WORD RO 10", "line con 0 / access-class 10 in"]
T60 = ["interfaces ge-0/0/0 unit 0 family inet6 filter input EDGE-IN", "inactive: interfaces ge-0/0/1 unit 200 family inet filter output EDGE-IN",
       "interfaces interface-range RANGE1 unit 0 family inet filter input EDGE-IN", "forwarding-options family inet filter input EDGE-IN",
       "firewall family inet filter PRE term t2 filter EDGE-IN", "firewall family inet6 filter EDGE-IN"]

# (case, text, platforms, list, applied, other uses)
CASES: list[tuple[str, str, tuple[str, ...], str, list[tuple[str, ...]], list[str]]] = [
    ("T1", S1, ("iosxe", "ios"), "Devices-in", [(I, "Vlan110", "in", "ip access-group Devices-in in")], E),
    ("T2", S1, ("iosxe", "ios"), "Devices-out", [(I, "Vlan110", "out", "ip access-group Devices-out out")], E),
    ("T3", S1, ("iosxe", "ios"), "170", [(I, "Vlan120", "in", "ip access-group 170 in")], E),
    ("T4", S1, ("iosxe", "ios"), "171", [(I, "Vlan120", "out", "ip access-group 171 out")], E),
    ("T5", S1, ("iosxe", "ios"), "VTY_ACCESS", [(L, "vty 0 4", "in", "access-class VTY_ACCESS in")], E),
    ("T6", S1, ("iosxe", "ios"), "MGMT_VTY_IN", [(L, "vty 16 19", "in", "access-class MGMT_VTY_IN in")], E),
    ("T7", S1, ("iosxe", "ios"), "MGMT_VTY_OUT", [(L, "vty 16 19", "out", "access-class MGMT_VTY_OUT out")], E),
    ("T8", S1, ("iosxe", "ios"), "SNMP-HOSTS", E, ["snmp-server group NMS-GROUP v3 priv read NMS-VIEW access SNMP-HOSTS"]),
    ("T9", S1, ("iosxe", "ios"), "INET-OUT", E, ["route-map PBR-INET permit 10 / match ip address INET-OUT"]),
    ("T10", S1, ("iosxe", "ios"), "HOST-ROUTE", E,
     ["route-map HOST-ROUTE permit 10", "route-map HOST-ROUTE permit 10 / match ip address HOST-ROUTE"]),
    ("T11", S1, ("iosxe", "ios"), "GRE-IN", E,
     ["class-map type inspect match-all GRE-IN", "class-map type inspect match-all GRE-IN / match access-group name GRE-IN",
      "policy-map type inspect OUTSIDE-TO-INSIDE / class type inspect GRE-IN"]),
    ("T12", S1, ("iosxe", "ios"), "HOST-PAIR", E, ["class-map type inspect match-all HOST-PAIR"]),
    ("T13", S1, ("iosxe", "ios"), "CERT-ACCESS", E,
     ["class-map type inspect match-all CM-CERT-ACCESS / match access-group name CERT-ACCESS"]),
    ("T14", S1, ("iosxe", "ios"), "VOICE-IN", E, ["class-map type inspect match-all CM_VOICE_IN_UDP / match access-group name VOICE-IN"]),
    ("T15", S1, ("iosxe", "ios"), "VPN-IN", E, ["class-map type inspect match-any CM_VPN_IN / match access-group name VPN-IN"]),
    ("T16", S1, ("iosxe", "ios"), "REFUSED-IN", E, ["class-map type inspect match-any CM_REFUSED_IN / match access-group name REFUSED-IN"]),
    ("T17", S1, ("iosxe", "ios"), "VALID_ICMP", E, ["class-map type inspect match-all CM_ICMP / match access-group name VALID_ICMP"]),
    ("T18", S1, ("iosxe", "ios"), "LINK-IPV6-ROUTING", E,
     ["class-map match-any LINK-CONTROL / match access-group name LINK-IPV6-ROUTING"]),
    *[(t, S1, ("iosxe", "ios"), n, E, E) for t, n in (("T19", "100"), ("T20", "101"), ("T21", "PROTECT_RADIOS"), ("T22", "REFUSED-OUT"),
                                                       ("T23", "VOICE-OUT"), ("T24", "INTERNET-IN"), ("T25", "SERVER-ACCESS"))],
    ("T28-29", F_U3, ("ios", "iosxe"), "WEB-IN", [(I, "GigabitEthernet0/0", "in", "ip access-group WEB-IN in"),
                                                  (I, "GigabitEthernet0/0.20", "out", "ip access-group WEB-IN out"),
                                                  (I, "Port-channel1", "in", "ip access-group WEB-IN in")], T29),
    ("T31", F_U3, ("ios", "iosxe"), "WEB-IN-2", [(I, "GigabitEthernet0/1", "in", "ip access-group WEB-IN-2 in")], E),
    ("T32", F_U3, ("ios", "iosxe"), "V6-ONLY", [(I, "GigabitEthernet0/2", "out", "ipv6 traffic-filter V6-ONLY out"),
                                                (L, "vty 0 4", "in", "ipv6 access-class V6-ONLY in")],
     ["interface GigabitEthernet0/2 / ip access-group V6-ONLY in"]),
    ("T33", F_U3, ("ios", "iosxe"), "DUAL", E, ["ip access-list extended DUAL"]),
    ("T34-35", F_U3, ("ios", "iosxe"), "in", [(I, "Vlan10", "in", "ip access-group in in")], T35),
    ("T36-37", F_U3, ("ios", "iosxe"), "101", [(I, "GigabitEthernet0/0", "out", "ip access-group 101 out")], T36),
    ("T38-40", F_U3, ("ios", "iosxe"), "10", [(I, "Vlan10", "in", "ip access-group 10 in"), (L, "vty 0 4", "in", "access-class 10 in vrf-also"),
                                              (L, "vty 5 15", "out", "access-class 10 out")], T39),
    ("T43", S2, ("asa",), "in-list", [(I, "inside", "in", "access-group in-list in interface inside")], E),
    ("T44", S2, ("asa",), "out-list", [(I, "outside", "in", "access-group out-list in interface outside")], E),
    ("T45", S2, ("asa",), "dmz-list", [(I, "dmz", "in", "access-group dmz-list in interface dmz")], E),
    ("T46", S2, ("asa",), "redirect-list", E, ["class-map redirect-class / match access-list redirect-list"]),
    ("T47", S2, ("asa",), "Split-Tunnel-List", E,
     ["group-policy GroupPolicy_VPN attributes / split-tunnel-network-list value Split-Tunnel-List"]),
    ("T48", S2, ("asa",), "Client_Local_Print", E, E),
    ("T49", S2, ("asa",), "Partner_Access", E, E),
    ("T50-51", F_U4, ("asa",), "OUT-IN", [(I, "outside", "in", "access-group OUT-IN in interface outside")],
     ["interface GigabitEthernet0/1 / ip access-group OUT-IN in"]),
    ("T52", F_U4, ("asa",), "IN-OUT", [(I, "inside", "out", "access-group IN-OUT out interface inside"),
                                       (I, "inside", "in", "access-group IN-OUT in interface inside per-user-override")], E),
    ("T53", F_U4, ("asa",), "MGMT", [("control-plane", "inside", "in", "access-group MGMT in interface inside control-plane")], E),
    ("T54", F_U4, ("asa",), "GLOBAL-ACL", [("global", "", "in", "access-group GLOBAL-ACL global")], E),
    ("T55", F_U4, ("asa",), "101", [(I, "dmz", "in", "access-group 101 in interface dmz")], E),
    ("T56", F_U4, ("asa",), "inside", E, ["interface GigabitEthernet0/1 / nameif inside", "access-group IN-OUT out interface inside",
                                          "access-group IN-OUT in interface inside per-user-override",
                                          "access-group MGMT in interface inside control-plane",
                                          "capture CAP1 access-list CAP interface inside"]),
    ("T57", F_U4, ("asa",), "CRYPTO-ACL", E, ["route-map RM permit 10 / match ip address CRYPTO-ACL",
                                              "crypto map CMAP 10 match address CRYPTO-ACL"]),
    ("T58", F_U4, ("asa",), "VPN-FILTER", E, ["group-policy GP attributes / vpn-filter value VPN-FILTER"]),
    ("T59a", F_U4, ("asa",), "SPLIT", E, ["group-policy GP attributes / split-tunnel-network-list value SPLIT"]),
    ("T59b", F_U4, ("asa",), "CAP", E, ["access-group CAP out interface outside per-user-override",
                                        "capture CAP1 access-list CAP interface inside"]),
    ("T65b", F_U7, ("junos",), "10", [(I, "ge-0/0/3.10", "in", "interfaces ge-0/0/3 unit 10 family inet filter input 10")], E),
    ("T66-67", F_U8, ("ios",), "X", [(I, "Foo99x", "out", "ip access-group X out")],
     ["interface Serial0/0.1 point-to-point / ip access-group X in"]),
    ("T68", F_U9, ("junos",), "OLD", [(I, "ge-0/0/5.0", "in", "interfaces ge-0/0/5 unit 0 family inet filter input OLD")], E),
    ("T69", F_U9, ("junos",), '"a b"', [(I, "ge-0/0/5.0", "out", 'interfaces ge-0/0/5 unit 0 family inet filter output "a b"')], E),
    ("T70", F_U10, ("nxos",), "EDGE-IN", [(I, "Vlan7", "in", "ip access-group EDGE-IN in"),
                                         (I, "Ethernet1/2", "out", "ip access-group EDGE-IN out")],
     ["vlan access-map VMAP 10 / match ip address EDGE-IN"]),
    ("T71", F_U10, ("nxos",), "PACL", [(I, "Ethernet1/1", "in", "ip port access-group PACL in")],
     ["interface Ethernet1/2 / ip access-group PACL", "interface Ethernet1/3 / ip port access-group PACL out",
      "system acl / ip port access-group PACL in"]),
    ("T72", F_U10, ("nxos",), "VTY4", [(I, "mgmt0", "in", "ip access-group VTY4 in"), (L, "vty", "in", "ip access-class VTY4 in")], E),
    ("T73", F_U10, ("nxos",), "QOS-A", E, ["class-map type qos match-all CM-A / match access-group name QOS-A"]),
    ("T74", F_U10, ("nxos",), "7", [(I, "Vlan7", "out", "ip access-group 7 out")], E),
    ("T75", F_U10, ("nxos",), "V6-EDGE", [(I, "Ethernet1/2", "in", "ipv6 traffic-filter V6-EDGE in")], E),
    ("T76", F_U10, ("nxos",), "V6-VTY", [(L, "vty", "in", "ipv6 access-class V6-VTY in")], E),
    ("T77", F_U10, ("nxos",), "V6-PORT", [(I, "Ethernet1/1", "in", "ipv6 port traffic-filter V6-PORT in")], E),
]
for tag, J in (("", F_U5), ("/T65a", F_U6)):
    CASES += [
        ("T59-61" + tag, J, ("junos",), "EDGE-IN", [(I, "ge-0/0/0.0", "in", "interfaces ge-0/0/0 unit 0 family inet filter input EDGE-IN"),
                                                    (I, "ge-0/0/1.100", "in",
                                                     "interfaces ge-0/0/1 unit 100 family inet filter input-list EDGE-IN")], T60),
        ("T62" + tag, J, ("junos",), "EDGE-OUT", [(I, "ge-0/0/0.0", "out", "interfaces ge-0/0/0 unit 0 family inet filter output EDGE-OUT")], E),
        ("T63" + tag, J, ("junos",), "PRE", [(I, "ge-0/0/1.100", "in", "interfaces ge-0/0/1 unit 100 family inet filter input-list PRE")],
         ["routing-instances CUST-A forwarding-options family inet filter input PRE"]),
        ("T64" + tag, J, ("junos",), "PROTECT-RE", [(I, "lo0.0", "in", "interfaces lo0 unit 0 family inet filter input PROTECT-RE")],
         ["groups G1 interfaces <ge-*> unit 0 family inet filter output PROTECT-RE"]),
        ("T65" + tag, J, ("junos",), "V6-ONLY", [(I, "ge-0/0/0.0", "out", "interfaces ge-0/0/0 unit 0 family inet6 filter output V6-ONLY")], E),
    ]

IOS = ("ios", "iosxe")  # a small IOS text is read on both
SMALL: list[tuple[str, tuple[str, ...], str, str, list[tuple[str, ...]], list[str]]] = [
    ("T78", IOS, ACL_E + "interface Vlan1\n ip access-group E in\n ip access-group E in\n", "E", [(I, "Vlan1", "in", "ip access-group E in")], E),
    ("T79", IOS, ACL_E + "interface Vlan1\n ip access-group E in\ninterface Vlan2\n ip access-group E in\n", "E",
     [(I, "Vlan1", "in", "ip access-group E in"), (I, "Vlan2", "in", "ip access-group E in")], E),
    ("T81", IOS, ACL_E + "interface Vlan1\n ip access-group e in\n", "E", E, E),
    ("T82", IOS, ACL_E + "interface Vlan1\n ip access-group E-2 in\n", "E", E, E),
    ("T83", IOS, "ip access-list standard 5\n permit any\nvlan 5\ninterface Vlan5\n switchport access vlan 5\n access-class 5 in\n", "5",
     E, ["interface Vlan5 / access-class 5 in"]),
    ("T84", IOS, "ip access-list standard 5\n permit any\nline vty 0 4\n access-class 5 in vrf-also\n access-class 5 in vrf X\n", "5",
     [(L, "vty 0 4", "in", "access-class 5 in vrf-also")], ["line vty 0 4 / access-class 5 in vrf X"]),
    ("T85", IOS, ACL_E + "interface Vlan1\n ip access-group E in extra\n", "E", E, ["interface Vlan1 / ip access-group E in extra"]),
    ("T86", IOS, ACL_E + "template T\n ip access-group E in\n", "E", E, ["template T / ip access-group E in"]),
    ("T87", IOS, ACL_E + "alias exec e show ip access-lists E\nsnmp-server location E\n", "E", E,
     ["alias exec e show ip access-lists E", "snmp-server location E"]),
    ("T88", IOS, ACL_E + "banner login ^C E ^C\n", "E", E, E),
    ("T89", IOS, ACL_E + "ip access-list extended F\n remark see E\n 10 remark E too\n permit ip any any\n", "E", E, E),
    ("T90", IOS, "ip access-list standard 7\n permit any\nip as-path access-list 7 permit _1_\nip prefix-list P seq 7 permit 192.0.2.0/24\n",
     "7", E, E),
    ("T91", IOS, "ip access-list standard 7\n permit any\nntp access-group ipv4 serve-only 7\nntp access-group query-only 7 kod\n", "7", E,
     ["ntp access-group ipv4 serve-only 7", "ntp access-group query-only 7 kod"]),
    ("T92", IOS, "ip access-list standard 7\n permit any\n7 permit any\n", "7", E, E),
    ("T93", IOS, "ipv6 access-list V\n permit ipv6 any any\ninterface Vlan1\n ipv6 traffic-filter V in\n ipv6 traffic-filter V\n", "V",
     [(I, "Vlan1", "in", "ipv6 traffic-filter V in")], ["interface Vlan1 / ipv6 traffic-filter V"]),
    ("T95", ("asa",), "access-list A extended permit ip any4 any4\naccess-group A in interface inside per-user-override control-plane\n"
     "access-group A in interface\naccess-group A out interface inside control-plane\n", "A", E,
     ["access-group A in interface inside per-user-override control-plane", "access-group A in interface",
      "access-group A out interface inside control-plane"]),
    ("T96", ("asa",), "access-list A extended permit ip any4 any4\ninterface GigabitEthernet0/0\n nameif A\n description A side\n", "A", E,
     ["interface GigabitEthernet0/0 / nameif A"]),
    ("T97", ("asa",), "access-list 5 extended permit ip any4 any4\naccess-group 5 global\nobject network 5\n host 192.0.2.5\n", "5",
     [("global", "", "in", "access-group 5 global")], E),
    ("T98", ("asa",), "access-list A extended permit ip any4 any4\naccess-group A in interface outside\naccess-group A in interface outside\n",
     "A", [(I, "outside", "in", "access-group A in interface outside")], E),
    ("T99", ("nxos",), "ip access-list A\n  10 permit ip any any\ninterface Ethernet1/1 , Ethernet1/2\n  ip access-group A in\n", "A", E,
     ["interface Ethernet1/1 , Ethernet1/2 / ip access-group A in"]),
    ("T100", ("nxos",), "ip access-list A\n  10 permit ip any any\nline console\n  ip access-class A in\nline vty\n  access-class A in\n", "A", E,
     ["line console / ip access-class A in", "line vty / access-class A in"]),
    ("T101", ("nxos",), "ipv6 access-list B\n  10 permit ipv6 any any\ninterface Ethernet1/1\n  ip access-group B in\n  ipv6 traffic-filter B out\n",
     "B", [(I, "Ethernet1/1", "out", "ipv6 traffic-filter B out")], ["interface Ethernet1/1 / ip access-group B in"]),
    ("T102", ("nxos",), "ip access-list A\n  10 permit ip any any\n  20 remark A again\ninterface Ethernet1/1\n  description A\n", "A", E, E),
    ("T103", ("junos",), "set interfaces ge-0/0/1 unit 0 family inet filter input F\ndeactivate interfaces ge-0/0/1 unit 0 family inet filter input F\n"
     "set firewall family inet filter F term t then accept\n", "F", E, ["inactive: interfaces ge-0/0/1 unit 0 family inet filter input F"]),
    ("T104", ("junos",), "set interfaces ge-0/0/1 unit 0 filter input F\nset interfaces ge-0/0/1 unit 0 family ethernet-switching filter input F\n"
     "set firewall family inet filter F term t then accept\n", "F", E,
     ["interfaces ge-0/0/1 unit 0 filter input F", "interfaces ge-0/0/1 unit 0 family ethernet-switching filter input F"]),
    ("T105", ("junos",), "set logical-systems LS interfaces ge-0/0/1 unit 0 family inet filter input F\n"
     "set firewall family inet filter F term t then accept\n", "F", E,
     ["logical-systems LS interfaces ge-0/0/1 unit 0 family inet filter input F"]),
    ("T106", ("junos",), "set interfaces lo0 unit 5 family inet filter output F\nset firewall family inet filter F term t then accept\n", "F",
     [(I, "lo0.5", "out", "interfaces lo0 unit 5 family inet filter output F")], E),
    ("T119", ("asa",), "access-list OUT-IN extended permit ip any4 any4\nbanner motd Authorized access only\nbanner motd Disconnect now\n"
     "access-group OUT-IN in interface outside\ninterface GigabitEthernet0/0\n nameif outside\n", "OUT-IN",
     [(I, "outside", "in", "access-group OUT-IN in interface outside")], E),
    ("T120", ("junos",), "set interfaces ge-0/0/1 unit 0 description x\ndeactivate interfaces ge-0/0/1 unit 0\n"
     "set interfaces ge-0/0/1 unit 0 family inet filter input F\nset firewall family inet filter F term t then accept\n", "F",
     E, ["inactive: interfaces ge-0/0/1 unit 0 family inet filter input F"]),
    ("T121", ("junos",), "set interfaces ge-0/0/1 unit 0 family inet filter input-list [ F G ]\n"
     "set firewall family inet filter F term t then accept\n", "F", E, ["interfaces ge-0/0/1 unit 0 family inet filter input-list [ F"]),
    ("T122", ("junos",), 'interfaces { ge-0/0/1 { unit 0 { family inet { filter { input "F"; } } } } }\n'
     "firewall { family inet { filter F { term t { then accept; } } } }\n", "F", E, E),
    ("T123", ("junos",), "interfaces { ge-0/0/1 { /* uses F */ unit 0 { family inet { filter { input F; } } } } }\n"
     "# F is the edge filter\nfirewall { family inet { filter F { term t { then accept; } } } }\n", "F",
     [(I, "ge-0/0/1.0", "in", "interfaces ge-0/0/1 unit 0 family inet filter input F")], E),
    ("T124", IOS, "ipv6 access-list 10\n permit ipv6 any any\ninterface Vlan1\n ipv6 traffic-filter 10 in\n", "10",
     [(I, "Vlan1", "in", "ipv6 traffic-filter 10 in")], E),
    ("T125", IOS, ACL_E + "policy-map type control subscriber P\n ip access-list extended E\n  deny ip any any\n"
     "interface Vlan1\n ip access-group E in\n", "E", [(I, "Vlan1", "in", "ip access-group E in")], E),
    ("T126", ("asa",), "access-list A extended permit ip any4 any4\nfoo\n access-list A extended deny ip any4 any4\n"
     "access-group A in interface outside\n", "A", [(I, "outside", "in", "access-group A in interface outside")], E),
    ("T127", ("nxos",), "ip access-list A\n  10 permit ip any any\nfoo\n  ip access-list A\n    20 deny ip any any\n"
     "interface Ethernet1/1\n  ip access-group A in\n", "A", [(I, "Ethernet1/1", "in", "ip access-group A in")], ["foo / ip access-list A"]),
    ("T128", IOS, "ip access-list standard 10\n permit any\nroute-map R permit 10\n match ip address 5 10\n match ip address WEB 10\n"
     " match ip route-source 5 10\n match ip next-hop 5 6 10\n match ip address prefix-list P 10\nntp access-group peer 5 10\n"
     "crypto map M 10 ipsec-isakmp\n match address 5 10\n", "10", E,
     ["route-map R permit 10 / match ip address 5 10", "route-map R permit 10 / match ip route-source 5 10",
      "route-map R permit 10 / match ip next-hop 5 6 10"]),
    ("T129", ("nxos",), "ip access-list 7\n  10 permit ip any any\nvlan 7\n  name 7\ninterface Vlan7\n  ip access-group 7 in\n", "7",
     [(I, "Vlan7", "in", "ip access-group 7 in")], ["vlan 7 / name 7"]),
    ("T130", IOS, ACL_E + "macro name M\ninterface Vlan1\n ip access-group E in\n@\n", "E", [(I, "Vlan1", "in", "ip access-group E in")], E),
    ("T131", IOS, ACL_E + "! E is for the web\ninterface Vlan1\n description x\n", "E", E, E),
    ("T132", IOS, "ip access-list extended WEB\n permit ip any any\nevent manager applet A\n action 1.0 cli command \"show ip access-lists WEB\"\n"
     " action 2.0 cli command \"ip access-group WEB in\"\nsnmp-server location rack,WEB\n", "WEB", E,
     ['event manager applet A / action 2.0 cli command "ip access-group WEB in"']),
    ("T133", IOS, "ip access-list standard 5\n permit any\nline 1 5\n access-class 5 in\nline aux 0\n access-class 5 in\nline vty 0 4\n"
     " access-class 5 in\n", "5", [(L, "vty 0 4", "in", "access-class 5 in")], ["line 1 5 / access-class 5 in", "line aux 0 / access-class 5 in"]),
    ("T134", IOS, "access-list 10 permit any\nip nat inside source list 10 pool P\nsnmp-server community WORD view V RO 10\n"
     "snmp-server community WORD RO ipv6 V6 10\nsnmp-server user U G v3 access 10\nrate-limit input access-group 10 8000 8000 8000 "
     "conform-action transmit exceed-action drop\nip igmp access-group 10\nip wccp web-cache redirect-list 10\nip pim rp-address 192.0.2.1 10\n"
     "track 10 list boolean and\n", "10", E,
     ["ip nat inside source list 10 pool P", "snmp-server community WORD view V RO 10", "snmp-server user U G v3 access 10",
      "rate-limit input access-group 10 8000 8000 8000 conform-action transmit exceed-action drop", "ip igmp access-group 10"]),
    ("T135", ("asa",), "access-list 101 extended permit ip any4 any4\naaa authentication match 101 inside RADIUS\nnat (inside) 0 access-list 101\n"
     "wccp web-cache redirect-list 101\ngroup-policy G attributes\n vpn-filter value 101\n address-pools value 101\n banner value 101\n"
     "crypto map M 10 match address 101\n", "101", E,
     ["nat (inside) 0 access-list 101", "group-policy G attributes / vpn-filter value 101", "group-policy G attributes / address-pools value 101",
      "crypto map M 10 match address 101"]),
    ("T136", ("nxos",), "ip access-list 7\n  10 permit ip any any\nntp access-group peer 7\nsnmp-server community WORD use-acl 7\n"
     "ip igmp access-group 7\nroute-map R permit 10\n  match ip address 7\nip arp inspection filter 7 vlan 7\n", "7", E,
     ["ip igmp access-group 7", "route-map R permit 10 / match ip address 7"]),
    ("T137", ("junos",), "set interfaces ge-0/0/3 unit 0 family inet policer input 10\nset interfaces ge-0/0/3 unit 0 family inet simple-filter input 10\n"
     "set interfaces ge-0/0/3 unit 0 family inet rpf-check fail-filter 10\nset forwarding-options sampling input rate 10\n"
     "set vlans v10 forwarding-options filter input 10\nset firewall family inet filter 10 term t then accept\n"
     "set firewall family ethernet-switching filter 10 term t then accept\n", "10", E,
     ["interfaces ge-0/0/3 unit 0 family inet policer input 10", "interfaces ge-0/0/3 unit 0 family inet simple-filter input 10",
      "vlans v10 forwarding-options filter input 10", "firewall family ethernet-switching filter 10"]),
    ("T138", IOS, "access-list 10 permit any\nfoo\n access-list 10 deny any\ninterface Vlan1\n ip access-group 10 in\n", "10",
     [(I, "Vlan1", "in", "ip access-group 10 in")], E),
    ("T139", ("nxos",), "ip access-list A\n  10 permit ip any any\ninterface Ethernet1/1-4\n  ip access-group A in\n", "A",
     [(I, "Ethernet1/1-4", "in", "ip access-group A in")], E),
    ("T140", IOS, "ip access-list extended A\n permit ip any any\ninterface range Gi1/0/1 - 4\n ip access-group A in\n", "A", E,
     ["interface range Gi1/0/1 - 4 / ip access-group A in"]),
    ("T141", IOS, "ip access-list standard remark\n permit any\nline vty 0 4\n access-class remark in\n", "remark",
     [(L, "vty 0 4", "in", "access-class remark in")], E),
    ("T142", ("asa",), "access-list remark extended permit ip any4 any4\naccess-group remark in interface outside\n", "remark",
     [(I, "outside", "in", "access-group remark in interface outside")], E),
    ("T143", IOS, ACL_E + "interface Vlan1\n description up\n  ip access-group E in\n", "E", E,
     ["interface Vlan1 / description up / ip access-group E in"]),
    ("T144", IOS, "access-list 10 permit any\n ip access-group 10 in\n", "10", E, ["access-list 10 permit any / ip access-group 10 in"]),
    ("T145", ("asa",), "access-list A extended permit ip any4 any4\n access-group A in interface outside\n", "A", E,
     ["access-list A extended permit ip any4 any4 / access-group A in interface outside"]),
    ("T146", ("junos",), "set interfaces ge-0/0/1 unit 0 family inet filter input F # edge\nset firewall family inet filter F term t then accept\n",
     "F", E, ["interfaces ge-0/0/1 unit 0 family inet filter input F"]),
    ("T147", IOS, "access-list 10 permit any\nvlan access-map V 10\n match ip address 5 10\n", "10", E,
     ["vlan access-map V 10 / match ip address 5 10"]),
    ("T148", IOS, "access-list 10 permit any\nmatch ip address 5 10\n", "10", E, ["match ip address 5 10"]),
    ("T149", IOS, ACL_E + "interface Vlan1\n ip access-group E\n ip access-group E\n", "E", E, ["interface Vlan1 / ip access-group E"]),
    ("T150", IOS, "ip access-list standard 10\n permit any\nip access-list extended 10\n permit ip any any\nobject-group network 10\n"
     " host 192.0.2.1\n", "10", E, E),
    ("T151", ("asa",), "access-list 101 extended permit ip any4 any4\nroute-map R permit 10\n match ip address 5 101\n", "101", E, E),
    ("T152", ("nxos",), "ip access-list 7\n  10 permit ip any any\nroute-map R permit 10\n  match ip address 5 7\n", "7", E, E),
    ("T153", ("junos",), "set interfaces ge-0/0/1 unit 0 family inet filter input-list [ 5 10 ]\n"
     "set firewall family inet filter 10 term t then accept\n", "10", E, E),
]
CASES += [(tag, text, plats, n, a, o) for tag, plats, text, n, a, o in SMALL]
RUNS = [pytest.param(text, plat, n, a, o, id=f"{tag}-{plat}") for tag, text, plats, n, a, o in CASES for plat in plats]


@pytest.mark.parametrize("text,plat,n,want_a,want_o", RUNS)
def test_case(text: str, plat: str, n: str, want_a: list[tuple[str, ...]], want_o: list[str]) -> None:
    assert uses(text, plat, n) == (want_a, want_o)


def test_t27_t116_refusals_unchanged() -> None:
    with pytest.raises(ValueError, match="There is no access list 'DENY_MPLS' in the configuration of r1. Lists found: "):
        acl(C(S1, "iosxe"), "DENY_MPLS")
    with pytest.raises(Exception) as e:
        acl(C(F_U3, "aireos"), "WEB-IN")
    assert "aireos" in str(e.value)


def test_t94_interface_one_space_in() -> None:
    # In F-U1 Vlan110 is the first interface: an empty interface is put right above it, and its head one space in
    assert S1.count("\ninterface Vlan110\n") == 1
    text = S1.replace("\ninterface Vlan110\n", "\ninterface Loopback9\n interface Vlan110\n")
    assert uses(text, "iosxe", "Devices-in") == ([(I, "Vlan110", "in", "ip access-group Devices-in in")], [])
    assert uses(text, "iosxe", "Devices-out") == ([(I, "Vlan110", "out", "ip access-group Devices-out out")], [])


def test_deep_staircase_nxos() -> None:
    # code review 2026-12-07: 1 100 lines, each one space further in; acl() read it before this piece
    stair = "".join(" " * i + f"x{i}\n" for i in range(1100))
    head = "ip access-list NX\n  10 permit ip any any\n"
    assert uses(head + stair, "nxos", "NX") == ([], [])
    # at the bottom of the staircase the line is no direct child of a top-level node (U-D21): an other use
    bottom = " " * 1100 + "ip access-group NX in\n"
    want = " / ".join([f"x{i}" for i in range(1100)] + ["ip access-group NX in"])
    assert uses(head + stair + bottom, "nxos", "NX") == ([], [want])


def test_k_word_case_kept() -> None:
    # the words of K are compared letter for letter (7.4): PEER and Access-Group are not K words
    text = "access-list 10 permit any\nntp access-group PEER 10\ninterface G\n ip Access-Group 10 in\n"
    assert uses(text, "ios", "10") == ([], [])


def test_names_case_kept() -> None:
    # a word that differs from the name only in case does not name it, also where the name stands in the line
    assert uses("access-list E extended permit ip any4 any4\naccess-group e in interface EDGE\n", "asa", "E") == ([], [])
    assert uses(ACL_E + "alias exec E-show show ip access-lists e\n", "ios", "E") == ([], [])
    assert uses("set interfaces ge-0/0/1 unit 0 family inet filter input f\nset firewall family inet filter F term t then accept\n",
                "junos", "F") == ([], [])


def test_nxos_line_vty_exactly() -> None:
    # N5: the head is exactly `line vty`
    assert uses("ip access-list A\n  10 permit ip any any\nline vty 0 4\n  ip access-class A in\n", "nxos", "A") == \
        ([], ["line vty 0 4 / ip access-class A in"])


def test_vrf_also_only_on_access_class_ipv4() -> None:
    # I3 and I7: `vrf-also` only after `access-class N in`, on an IPv4 list
    v6 = "ipv6 access-list V\n permit ipv6 any any\nline vty 0 4\n ipv6 access-class V in vrf-also\n access-class V in vrf-also\n"
    assert uses(v6, "ios", "V") == ([], ["line vty 0 4 / ipv6 access-class V in vrf-also", "line vty 0 4 / access-class V in vrf-also"])
    assert uses(ACL_E + "line vty 0 4\n ip access-class E in vrf-also\n", "ios", "E") == ([], ["line vty 0 4 / ip access-class E in vrf-also"])


NOCONFIG = ("Access list '{}' was not read from a configuration by acl(), so the test does not know where it is applied or "
            "which other lines name it.")


def test_t107_t108_no_config() -> None:
    h = Acl("H", "extended", ["permit ip any any"])
    for prop in ("applied", "other_uses"):
        with pytest.raises(AclError) as e:
            getattr(h, prop)
        assert type(e.value) is AclError and str(e.value) == NOCONFIG.format("H")
    f = junos_filter(C(F_U5, "junos"), "EDGE-IN")
    with pytest.raises(AclError) as e:
        f.applied
    assert str(e.value) == NOCONFIG.format("EDGE-IN")


def test_t80_old_pickle() -> None:
    a = acl(C(F_U3, "ios"), "WEB-IN")
    old = Acl.__new__(Acl)  # an Acl of before this piece: its state is the dictionary alone
    old.__dict__.update(vars(a))
    for p in range(6):
        b = pickle.loads(pickle.dumps(old, p))
        assert sorted(vars(b)) == ["_groups", "kind", "lines", "name"]
        for prop in ("applied", "other_uses"):
            with pytest.raises(AclError, match="'WEB-IN' was not read"):
                getattr(b, prop)
        assert str(b.permits(IP("192.0.2.5"), IP("192.0.2.10"), port=80, protocol="tcp")) == \
            "permitted by line 1: permit tcp any host 192.0.2.10 eq www"


def test_t109_t113_pickles_copies_new_lists() -> None:
    a = acl(C(F_U3, "ios"), "WEB-IN")
    want = (a.applied, a.other_uses)
    assert [u.line for u in want[0]] == ["ip access-group WEB-IN in", "ip access-group WEB-IN out", "ip access-group WEB-IN in"]
    assert want[1] == T29
    for b in [pickle.loads(pickle.dumps(a, p)) for p in range(6)] + [copy.copy(a), copy.deepcopy(a)]:
        assert (b.applied, b.other_uses) == want
        assert vars(b).keys() == vars(a).keys()
    t = acl(C(F_U3, "ios"), "10")
    x = t.applied
    x.clear()
    assert len(t.applied) == 3 and t.applied is not t.applied
    o = t.other_uses
    o.clear()
    assert len(t.other_uses) == 9 and t.other_uses is not t.other_uses


def test_t110_t111_vars_and_slot() -> None:
    keys = {
        ("ios", "WEB-IN", F_U3): ["_groups", "kind", "lines", "name"], ("ios", "101", F_U3): ["_groups", "kind", "lines", "name"],
        ("ios", "V6-ONLY", F_U3): ["_groups", "kind", "lines", "name"], ("nxos", "EDGE-IN", F_U10): ["_groups", "kind", "lines", "name"],
        ("nxos", "V6-EDGE", F_U10): ["_groups", "kind", "lines", "name"],
        ("asa", "OUT-IN", F_U4): ["_groups", "_objects", "kind", "lines", "name"],
        ("junos", "EDGE-OUT", F_U5): ["_groups", "_prefix_lists", "_terms", "kind", "lines", "name"],
        ("junos", "V6-ONLY", F_U5): ["_groups", "_prefix_lists", "_terms", "kind", "lines", "name"],
    }
    for (plat, n, text), want in keys.items():
        a = acl(C(text, plat), n)
        assert sorted(vars(a)) == want
        for p in range(6):
            assert sorted(vars(pickle.loads(pickle.dumps(a, p)))) == want
    h = Acl("H", "extended", [])
    assert sorted(vars(h)) == ["_groups", "kind", "lines", "name"]
    assert "_uses" in Acl.__slots__ and getattr(h, "_uses", None) is None


def test_t112_aclUse_value() -> None:
    u = acl(C(S1, "iosxe"), "Devices-in").applied[0]
    assert isinstance(u, AclUse)
    with pytest.raises(dataclasses.FrozenInstanceError, match="cannot assign to field 'place'"):
        u.place = "x"  # type: ignore[misc]
    v = AclUse("interface", "Vlan110", "in", "ip access-group Devices-in in")
    assert u == v and hash(u) == hash(v)
    assert repr(u) == "AclUse(place='interface', name='Vlan110', direction='in', line='ip access-group Devices-in in')"
    assert pickle.loads(pickle.dumps(u)) == u


def test_t115_no_setter() -> None:
    a = Acl("H", "extended", [])
    with pytest.raises(AttributeError):
        a.applied = "mine"  # type: ignore[misc,assignment]
    with pytest.raises(AttributeError):
        setattr(a, "other_uses", [])


def test_t118_pool_and_weakref() -> None:
    a = acl(C(F_U3, "ios"), "10")
    with concurrent.futures.ProcessPoolExecutor(max_workers=1) as pool:
        b = pool.submit(copy.copy, a).result(timeout=120)
    assert b.applied == a.applied and b.other_uses == a.other_uses
    assert weakref.ref(a)() is a
    big = "\n".join(f"interface Vlan{i}\n ip access-group WEB in\n description x\n!" for i in range(4000)) + \
        "\nip access-list extended WEB\n permit ip any any\n"
    t = time.perf_counter()
    w = acl(C(big, "iosxe"), "WEB")
    assert len(w.applied) == 4000 and w.other_uses == []
    assert time.perf_counter() - t < 30  # a guard only: the speed rule U-D30 is measured in the record of the build


def test_t114_bogo_program(tmp_path: Path) -> None:
    prog = in_main("""\
        cfg: Config = load_config(args[0], platform="iosxe")
        u: AclUse = acl(cfg, "Devices-in").applied[0]
        print(u.place, u.name, u.direction)
        """)
    p = build_and_run(tmp_path, {"main.bogo": prog}, str(REAL / "ios-sample.cfg"))
    assert p.returncode == 0, p.stderr
    assert p.stdout.strip() == "interface Vlan110 in"


def _invariant_rows() -> list[tuple[str, str, str, str]]:
    """Every applied row of section 8, each direction, a name of digits and a plain name (7.4, 14.3 item 6)."""
    rows = []
    for n in ("10", "E"):
        std, v6 = f"ip access-list standard {n}\n permit any\n", f"ipv6 access-list {n}\n permit ipv6 any any\n"
        for d in ("in", "out"):
            for plat in IOS:
                rows += [("I1", plat, std + f"interface Vlan1\n ip access-group {n} {d}\n", n),
                         ("I2", plat, v6 + f"interface Vlan1\n ipv6 traffic-filter {n} {d}\n", n),
                         ("I3", plat, std + f"line vty 0 4\n access-class {n} {d}\n", n),
                         ("I4", plat, v6 + f"line vty 0 4\n ipv6 access-class {n} {d}\n", n)]
        rows += [("I3 vrf-also", plat, std + f"line vty 0 4\n access-class {n} in vrf-also\n", n) for plat in IOS]
        asa = f"access-list {n} extended permit ip any4 any4\n"
        rows += [(r, "asa", asa + line + "\n", n) for r, line in (
            ("S1", f"access-group {n} in interface outside"), ("S2", f"access-group {n} out interface outside"),
            ("S3", f"access-group {n} in interface outside per-user-override"),
            ("S4", f"access-group {n} in interface outside control-plane"), ("S5", f"access-group {n} global"))]
        nx4, nx6 = f"ip access-list {n}\n  10 permit ip any any\n", f"ipv6 access-list {n}\n  10 permit ipv6 any any\n"
        for d in ("in", "out"):
            rows += [("N1", "nxos", nx4 + f"interface Ethernet1/1\n  ip access-group {n} {d}\n", n),
                     ("N3", "nxos", nx6 + f"interface Ethernet1/1\n  ipv6 traffic-filter {n} {d}\n", n),
                     ("N5", "nxos", nx4 + f"line vty\n  ip access-class {n} {d}\n", n),
                     ("N6", "nxos", nx6 + f"line vty\n  ipv6 access-class {n} {d}\n", n)]
        rows += [("N2", "nxos", nx4 + f"interface Ethernet1/1\n  ip port access-group {n} in\n", n),
                 ("N4", "nxos", nx6 + f"interface Ethernet1/1\n  ipv6 port traffic-filter {n} in\n", n)]
        for fam in ("inet", "inet6"):
            for j, w in (("J1", "input"), ("J2", "output"), ("J3", "input-list"), ("J4", "output-list")):
                rows.append((j, "junos", f"set interfaces ge-0/0/1 unit 0 family {fam} filter {w} {n}\n"
                             f"set firewall family {fam} filter {n} term t then accept\n", n))
                rows.append((j, "junos", f"interfaces {{ ge-0/0/1 {{ unit 0 {{ family {fam} {{ filter {{ {w} {n}; }} }} }} }} }}\n"
                             f"firewall {{ family {fam} {{ filter {n} {{ term t {{ then accept; }} }} }} }}\n", n))
    return rows


def test_invariant_every_applied_row() -> None:
    rows = _invariant_rows()
    assert len(rows) == 98
    for row, plat, text, n in rows:
        a, o = uses(text, plat, n)
        assert len(a) == 1 and o == [], (row, plat, n, a, o)
