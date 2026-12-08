"""Configuration as an object (DESIGN.md 21.1). Text only, no device."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from bogolang.confobj import InterfaceConfig, Section, load_config
from bogolang.device import Config, Device
from bogolang.net import IP, IfAddr, Intf, VlanSet
from conftest import build_and_run, in_main

ROUTER = """\
Building configuration...

Current configuration : 4120 bytes
!
! Last configuration change at 02:10:11 UTC Mon Nov 16 2026
!
version 17.6
service timestamps log datetime msec
!
hostname LAB-RTR1
!
vrf definition MGMT
 address-family ipv4
 exit-address-family
!
class-map match-any VOICE
 match dscp ef
class-map match-any VIDEO
 match dscp af41
!
policy-map WAN-OUT
 class VOICE
  priority percent 30
 class VIDEO
  bandwidth percent 20
 class class-default
  fair-queue
!
interface Loopback0
 ip address 10.255.0.1 255.255.255.255
!
interface GigabitEthernet0/0/0
 description Uplink to Carrier A
 ip address 192.0.2.10 255.255.255.0
 ip address 192.0.2.200 255.255.255.0 secondary
 service-policy output WAN-OUT
!
interface GigabitEthernet0/0/1
 no ip address
 shutdown
!
interface GigabitEthernet0/0/1.100
 encapsulation dot1Q 100
 ip address 10.20.100.1 255.255.255.0
!
interface GigabitEthernet0/0/2
 description Backup internet
 ip address dhcp
!
interface Tunnel110
 description DMVPN hub
 ip address 10.110.0.1 255.255.255.0
 tunnel source GigabitEthernet0/0/0
!
interface Cellular0/1/0
 ip address 203.0.113.9 255.255.255.252
!
interface GigabitEthernet0/0/3 point-to-point
 description name with a keyword after it
 ip address 198.51.100.1 255.255.255.252
!
interface Weird!Name
 description cannot be read as an interface name
!
router ospf 10
 router-id 10.255.0.1
 passive-interface default
 no passive-interface Tunnel110
 network 10.110.0.0 0.0.0.255 area 0
!
router bgp 65000
 bgp log-neighbor-changes
 neighbor 192.0.2.1 remote-as 65001
 !
 address-family ipv4
  network 10.20.100.0 mask 255.255.255.0
  neighbor 192.0.2.1 activate
  neighbor 192.0.2.1 route-map CARRIER-IN in
 exit-address-family
 !
 address-family ipv4 vrf MGMT
  redistribute connected
 exit-address-family
!
ip access-list extended MGMT-IN
 10 permit tcp 10.20.0.0 0.0.255.255 any eq 22
 20 deny   ip any any log
!
ip route 0.0.0.0 0.0.0.0 192.0.2.1
!
banner motd ^C
interface FAKE0/0
 router ospf 99
   Authorised access only.
!
^C
!
line con 0
 exec-timeout 5 0
line vty 0 4
 access-class MGMT-IN in
 transport input ssh
line vty 5 15
 transport input none
!
end
"""

SWITCH = """\
hostname LAB-SW1
!
banner login #Lab switch, authorised users only.#
!
vlan 10
 name USERS
!
interface GigabitEthernet1/0/1
 description User port
 switchport access vlan 10
 switchport mode access
 spanning-tree portfast
!
interface GigabitEthernet1/0/2
 description Spare
 switchport access vlan 10
 switchport mode access
 shutdown
!
interface GigabitEthernet1/0/48
 description Trunk to core
 switchport trunk allowed vlan 10,20,30-35
 switchport trunk allowed vlan add 40,50-52
 switchport trunk allowed vlan add 60
 switchport mode trunk
!
interface TenGigabitEthernet1/1/1
 switchport trunk allowed vlan all
 switchport trunk allowed vlan remove 1
 switchport mode trunk
!
interface Port-channel1
 switchport mode trunk
!
interface TenGigabitEthernet1/1/2
 no switchport
 ip address 10.30.0.1 255.255.255.252
!
interface Vlan10
 ip address 10.10.10.1 255.255.255.0
!
interface GigabitEthernet1/0/3
!
end
"""


def cfg(text: str) -> Config:
    return Config(Device(name="t", ip=IP("0.0.0.0")), text, "")


def intf(c: Config, name: str) -> InterfaceConfig:
    return next(i for i in c.interfaces if i.name == Intf(name))


# --- Config -----------------------------------------------------------------------------------

def test_hostname() -> None:
    assert cfg(ROUTER).hostname == "LAB-RTR1"
    assert cfg(SWITCH).hostname == "LAB-SW1"
    assert cfg("interface Vlan1\n").hostname == ""


def test_find_any_depth_case_sensitive_and_leading_spaces_ignored() -> None:
    c = cfg(ROUTER)
    assert c.find("neighbor 192.0.2.1") == [
        "neighbor 192.0.2.1 remote-as 65001",
        "neighbor 192.0.2.1 activate",
        "neighbor 192.0.2.1 route-map CARRIER-IN in",
    ]
    assert c.find("priority percent") == ["priority percent 30"]
    assert c.find("Hostname") == []
    assert c.find("ip route ") == ["ip route 0.0.0.0 0.0.0.0 192.0.2.1"]


def test_comments_and_headers_are_not_content() -> None:
    c = cfg(ROUTER)
    assert c.find("!") == []
    assert c.find("Building") == []
    assert c.find("Current configuration") == []


def test_has() -> None:
    c = cfg(ROUTER)
    assert c.has("router ospf 10")
    assert c.has("transport input ssh")
    assert not c.has("router eigrp")


def test_section_and_lines() -> None:
    c = cfg(ROUTER)
    [ospf] = c.section("router ospf")
    assert isinstance(ospf, Section)
    assert ospf.line == "router ospf 10"
    assert ospf.lines == [
        "router-id 10.255.0.1",
        "passive-interface default",
        "no passive-interface Tunnel110",
        "network 10.110.0.0 0.0.0.255 area 0",
    ]
    assert [s.line for s in c.section("line vty")] == ["line vty 0 4", "line vty 5 15"]
    [acl] = c.section("ip access-list extended MGMT-IN")
    assert acl.lines == ["10 permit tcp 10.20.0.0 0.0.255.255 any eq 22", "20 deny   ip any any log"]
    assert c.section("router eigrp") == []


def test_section_lines_keep_relative_indentation() -> None:
    [pm] = cfg(ROUTER).section("policy-map WAN-OUT")
    assert pm.lines == [
        "class VOICE",
        " priority percent 30",
        "class VIDEO",
        " bandwidth percent 20",
        "class class-default",
        " fair-queue",
    ]


def test_nested_section_inside_section() -> None:
    [bgp] = cfg(ROUTER).section("router bgp")
    afs = bgp.section("address-family ipv4")
    assert [a.line for a in afs] == ["address-family ipv4", "address-family ipv4 vrf MGMT"]
    assert afs[0].lines == [
        "network 10.20.100.0 mask 255.255.255.0",
        "neighbor 192.0.2.1 activate",
        "neighbor 192.0.2.1 route-map CARRIER-IN in",
    ]
    assert afs[1].has("redistribute connected")
    assert not afs[0].has("redistribute")
    assert bgp.find("neighbor 192.0.2.1 activate") == ["neighbor 192.0.2.1 activate"]
    # exit-address-family is at the address-family's level, so it is a line of bgp, not of the family.
    assert "exit-address-family" in bgp.lines
    assert not afs[0].has("exit-address-family")
    [pm] = cfg(ROUTER).section("policy-map")
    voice = pm.section("class VOICE")[0]
    assert voice.lines == ["priority percent 30"]


def test_banner_does_not_break_blocks() -> None:
    c = cfg(ROUTER)
    # The banner text holds lines that look like configuration. They are not read as such.
    assert not c.has("interface FAKE0/0")
    assert [s.line for s in c.section("router ospf")] == ["router ospf 10"]
    assert all(i.name != Intf("FAKE0/0") for i in c.interfaces)
    [b] = c.section("banner motd")
    assert b.lines == ["interface FAKE0/0", " router ospf 99", "   Authorised access only.", "!", "^C"]
    # The blocks after the banner are found as usual.
    assert c.section("line con 0")[0].lines == ["exec-timeout 5 0"]
    # A banner on one line with another delimiter.
    s = cfg(SWITCH)
    assert s.find("banner login") == ["banner login #Lab switch, authorised users only.#"]
    assert s.section("vlan 10")[0].lines == ["name USERS"]


# --- interfaces -------------------------------------------------------------------------------

def test_interfaces_list_and_unreadable_name() -> None:
    names = [str(i.name) for i in cfg(ROUTER).interfaces]
    assert names == ["Lo0", "Gi0/0/0", "Gi0/0/1", "Gi0/0/1.100", "Gi0/0/2", "Tu110", "Cellular0/1/0", "Gi0/0/3"]
    # 'interface Weird!Name' is left out of cfg.interfaces, still found as a section.
    assert cfg(ROUTER).section("interface Weird")[0].lines == ["description cannot be read as an interface name"]


def test_router_interfaces() -> None:
    c = cfg(ROUTER)
    g0 = intf(c, "Gi0/0/0")
    assert isinstance(g0, Section)
    assert g0.line == "interface GigabitEthernet0/0/0"
    assert g0.description == "Uplink to Carrier A"
    assert g0.address == IfAddr("192.0.2.10/24")  # the secondary is not the address
    assert g0.mode == "routed"
    assert not g0.shutdown
    assert g0.has("service-policy output WAN-OUT")
    g1 = intf(c, "Gi0/0/1")
    assert g1.shutdown and g1.address is None and g1.mode == "" and g1.description == ""
    assert intf(c, "Gi0/0/1.100").address == IfAddr("10.20.100.1/24")
    dhcp = intf(c, "Gi0/0/2")
    assert dhcp.address is None and dhcp.mode == "routed"
    assert intf(c, "Lo0").address == IfAddr("10.255.0.1/32")
    assert intf(c, "Tunnel110").description == "DMVPN hub"
    assert intf(c, "Gi0/0/3").address == IfAddr("198.51.100.1/30")
    assert all(i.access_vlan is None and i.trunk_vlans is None for i in c.interfaces)


def test_switch_interfaces() -> None:
    s = cfg(SWITCH)
    a = intf(s, "Gi1/0/1")
    assert (a.mode, a.access_vlan, a.trunk_vlans, a.address, a.shutdown) == ("access", 10, None, None, False)
    assert intf(s, "Gi1/0/2").shutdown
    t = intf(s, "Gi1/0/48")
    assert t.mode == "trunk"
    assert t.trunk_vlans == VlanSet("10,20,30-35,40,50-52,60")
    assert t.access_vlan is None
    assert intf(s, "Te1/1/1").trunk_vlans == VlanSet("2-4094")
    po = intf(s, "Po1")
    assert po.mode == "trunk" and po.trunk_vlans is None
    routed = intf(s, "Te1/1/2")
    assert routed.mode == "routed" and routed.address == IfAddr("10.30.0.1/30")
    assert intf(s, "Vlan10").mode == "routed"
    empty = intf(s, "Gi1/0/3")
    assert (empty.mode, empty.description, empty.lines) == ("", "", [])


def test_a_bad_line_does_not_drop_the_interface() -> None:
    c = cfg("interface GigabitEthernet0/1\n description still here\n ip address 10.1.1.1\n"
            " switchport trunk allowed vlan 5000\n")
    [i] = c.interfaces
    assert i.description == "still here"
    assert i.address is None and i.trunk_vlans is None
    assert i.mode == "routed"


def test_trunk_none_and_except() -> None:
    c = cfg("interface Gi0/1\n switchport trunk allowed vlan none\n"
            "interface Gi0/2\n switchport trunk allowed vlan except 1-9\n")
    assert intf(c, "Gi0/1").trunk_vlans == VlanSet("")
    assert intf(c, "Gi0/2").trunk_vlans == VlanSet("10-4094")


def test_nxos_prefix_address() -> None:
    c = cfg("interface Ethernet1/1\n  no switchport\n  ip address 10.40.0.1/31\n")
    [i] = c.interfaces
    assert i.address == IfAddr("10.40.0.1/31") and i.mode == "routed"


# --- load_config ------------------------------------------------------------------------------

def test_load_config(tmp_path: Path) -> None:
    p = tmp_path / "nightly.cfg"
    p.write_text(ROUTER, encoding="utf-8")
    os.utime(p, (1_790_000_000, 1_790_000_000))
    c = load_config(str(p))
    assert isinstance(c, Config)
    assert c.text == ROUTER
    assert c.device.name == "LAB-RTR1"
    assert c.device.ip == IP("0.0.0.0")
    assert c.device.platform == "ios"
    assert c.taken == "2026-09-21T14:13:20+00:00"
    assert c.hostname == "LAB-RTR1"


def test_load_config_without_hostname_and_platform(tmp_path: Path) -> None:
    p = tmp_path / "edge-fw.txt"
    p.write_text("interface GigabitEthernet0/0\n nameif outside\n ip address 192.0.2.5 255.255.255.0 standby 192.0.2.6\n",
                 encoding="utf-8")
    c = load_config(str(p), platform="asa")
    assert c.device.name == "edge-fw" and c.device.platform == "asa"
    assert c.interfaces[0].address == IfAddr("192.0.2.5/24")


def test_load_config_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(str(tmp_path / "nope.cfg"))


# --- a whole program ----------------------------------------------------------------------------

def test_program_reads_a_saved_config(tmp_path: Path) -> None:
    (tmp_path / "sw.cfg").write_text(SWITCH, encoding="utf-8")
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        c = load_config("sw.cfg")
        print("host=" + c.hostname)
        for i in c.interfaces:
            if i.mode == "trunk" and i.trunk_vlans is not None:
                print(str(i.name) + " " + str(i.trunk_vlans))
        for s in c.section("vlan "):
            print(s.line + ":" + ",".join(s.lines))
        print(c.has("spanning-tree portfast"))
        """, top="from bogolang.confobj import load_config\n")})
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.splitlines() == [
        "host=LAB-SW1",
        "Gi1/0/48 10,20,30-35,40,50-52,60",
        "Te1/1/1 2-4094",
        "vlan 10:name USERS",
        "True",
    ]


def test_an_interface_written_one_space_in_is_still_its_own_interface(tmp_path: Path) -> None:
    # seen in real IOS-XE backups of a StackWise Virtual pair
    f = tmp_path / "svl.cfg"
    f.write_text("hostname CORE\n!\ninterface TenGigabitEthernet1/0/1\n stackwise-virtual link 1\n"
                 " description first\n !\n interface TenGigabitEthernet1/0/2\n stackwise-virtual link 1\n"
                 " description second\n!\ninterface Vlan10\n ip address 10.20.30.1 255.255.255.0\n",
                 encoding="utf-8")
    ports = load_config(str(f)).interfaces
    assert [(p.name.short, p.description) for p in ports] == [("Te1/0/1", "first"), ("Te1/0/2", "second"),
                                                              ("Vl10", "")]
    assert ports[0].lines == ["stackwise-virtual link 1", "description first"]
