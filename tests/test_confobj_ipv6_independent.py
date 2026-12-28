"""Independent tests of step 1d-a of 0.4.0: the configuration object on both families, rules 1d-5 and 1d-6
(DESIGN.md 91.10 sections 2 G13, 4.1, 10 item 16, 11 X138 to X144 and X187, 12).

Written from the contract only, by a worker who never read the code of step 1d-a. The builder may not edit this
file: a disagreement goes to the orchestrator with both readings. The readings taken where the contract can be
read two ways are listed in the notes of the test writer, kept outside the repository, and marked READING here.

Two kinds of test:
- STAYS (names start with test_stays_): "IPv4 values unchanged" (4.1) and every field of 0.3.0 on every saved
  configuration of the repository, on every platform that uses the configuration object. They compare with
  tests/pair1_golden/today.json, captured once at 10c2979 by tests/pair1_golden/capture.py. mode is compared
  with the one change 10 item 16 allows. They pass today.
- NEW (every other test): the behaviour of 1d-a. They fail today, because the feature is missing.

Planted faults of 1d-a and the tests that catch them (section 12):
- PF97 (ipv6_addresses taking an eui-64 or anycast line): test_X138_*, test_X141_*.
- PF98 (mode still "" for ipv6 enable): test_X139_*, test_stays_every_saved_configuration (the lab Loopback2).
- PF104 (a 0.3.0 pickled InterfaceConfig raising AttributeError): test_X144_*.

Nothing is contacted: the configuration object reads no device.
"""
from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path
from typing import Any

import pytest

from bogolang.device import Config, Device
from bogolang.net import IP, IfAddr, Intf

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
GOLDEN = TESTS / "pair1_golden"
sys.path.insert(0, str(GOLDEN))

import p1_answers as A  # noqa: E402
from capture import config_files, shape_interface  # noqa: E402

TODAY = json.loads((GOLDEN / "today.json").read_text(encoding="utf-8"))["configs"]
IOS_LIKE = ["ios", "iosxe", "nxos", "asa"]  # D16: every platform that uses InterfaceConfig


def interfaces(text: str, platform: str = "iosxe") -> list[Any]:
    return Config(Device(name="c1", ip=IP("192.0.2.1"), platform=platform), text, "2026-12-14T08:00:00+00:00").interfaces


def one(body: str, platform: str = "iosxe", name: str = "GigabitEthernet0/1") -> Any:
    (i,) = interfaces(f"interface {name}\n" + "".join(f" {x}\n" for x in body.strip("\n").split("\n")), platform)
    return i


def fields(i: Any) -> list[Any]:
    return [[str(a) for a in i.ipv6_addresses], None if i.ipv6_link_local is None else str(i.ipv6_link_local),
            list(i.ipv6_other)]


def check(i: Any, addresses: list[str], link_local: str | None, other: list[str]) -> None:
    assert type(i.ipv6_addresses) is list and type(i.ipv6_other) is list  # 1d-5: list[IfAddr], list[str]
    assert all(isinstance(a, IfAddr) for a in i.ipv6_addresses)
    assert i.ipv6_addresses == [IfAddr(a) for a in addresses]
    assert i.ipv6_link_local == (None if link_local is None else IP(link_local))
    assert link_local is None or isinstance(i.ipv6_link_local, IP)
    assert i.ipv6_other == other


# ==================================================================================================
# STAYS: every saved configuration, every platform (4.1 "IPv4 values unchanged"; 10 item 16)
# ==================================================================================================

def ipv6_routed(g: dict[str, Any], platform: str) -> bool:
    """10 item 16, 1d-5, 1d-6: the one case where mode moves from "" to "routed"."""
    if platform == "junos":
        return bool(g["find_inet6_address"]) and not g["find_switching"]
    lines = [x.split() for x in g["lines"]]
    return any(w[:2] == ["ipv6", "address"] or w == ["ipv6", "enable"] for w in lines)


CONFIGS = [(rel, p, plat) for rel, p, plats in config_files() for plat in plats]
# Added 2026-12-15 by step 1i (DESIGN.md 91.18): the example dual_stack carries two copies of the lab
# configuration tests/ipv6_lab/R1/show_running_config.txt, made after the capture. The golden is never made
# again, so they are left out here, and only while they stay copies of a file the golden holds.
_AFTER_CAPTURE = {"examples/dual_stack/saved/edge-rt1/show_running_config.txt",
                  "examples/dual_stack/saved_before/edge-rt1/show_running_config.txt"}
assert {rel for rel, _, plat in CONFIGS if f"{rel} {plat}" not in TODAY} == _AFTER_CAPTURE
_LAB = "tests/ipv6_lab/R1/show_running_config.txt"
assert all(f"{_LAB} {plat}" in TODAY for plat in IOS_LIKE)
assert all(p.read_bytes().replace(b"\r", b"") == (p.parents[4] / _LAB).read_bytes().replace(b"\r", b"")
           for rel, p, _ in CONFIGS if rel in _AFTER_CAPTURE)  # line ends set aside, read as bytes
CONFIGS = [c for c in CONFIGS if c[0] not in _AFTER_CAPTURE]
# the new tests run only where they have something to say today
WITH_INTERFACES = [c for c in CONFIGS if TODAY[f"{c[0]} {c[2]}"].get("result")]
MOVED = [c for c in WITH_INTERFACES if any(w["mode"] == "" and ipv6_routed(w, c[2])
                                           for w in TODAY[f"{c[0]} {c[2]}"]["result"])]


@pytest.mark.parametrize("rel, path, platform", CONFIGS, ids=[f"{r} {p}" for r, _, p in CONFIGS])
def test_stays_every_saved_configuration(rel: str, path: Path, platform: str) -> None:
    g = TODAY[f"{rel} {platform}"]
    got = interfaces(A.read(path), platform)
    want = g["result"]
    assert len(got) == len(want)
    for i, w in zip(got, want):
        s = shape_interface(i)
        for k in ("name", "description", "shutdown", "address", "access_vlan", "trunk_vlans", "repr", "lines"):
            assert s[k] == w[k], (w["name"], k)
        if not (w["mode"] == "" and ipv6_routed(w, platform)):
            assert s["mode"] == w["mode"], w["name"]


@pytest.mark.parametrize("rel, path, platform", MOVED, ids=[f"{r} {p}" for r, _, p in MOVED])
def test_10_16_mode_routed_for_ipv6_only_interfaces_of_saved_configurations(rel: str, path: Path,
                                                                            platform: str) -> None:
    # 10 item 16 [PF98]: mode is routed for an interface with IPv6 lines only (it was ""); every other mode as 0.3.0
    for i, w in zip(interfaces(A.read(path), platform), TODAY[f"{rel} {platform}"]["result"]):
        expected = "routed" if w["mode"] == "" and ipv6_routed(w, platform) else w["mode"]
        assert i.mode == expected, (w["name"], w["mode"])


@pytest.mark.parametrize("rel, path, platform", WITH_INTERFACES, ids=[f"{r} {p}" for r, _, p in WITH_INTERFACES])
def test_1d_5_new_fields_on_every_saved_configuration(rel: str, path: Path, platform: str) -> None:
    # 1d-5, 1d-6: an interface with no IPv6 address line has [], None, []; every ipv6 address line is kept
    # somewhere ("A line is never dropped"), in block order
    for i, w in zip(interfaces(A.read(path), platform), TODAY[f"{rel} {platform}"]["result"]):
        if platform == "junos":
            n = len(w["find_inet6_address"])
        else:
            n = sum(1 for x in w["lines"] if x.split()[:2] == ["ipv6", "address"])
        kept = len(i.ipv6_addresses) + len(i.ipv6_other) + (i.ipv6_link_local is not None)
        assert kept <= n and (n == 0) == (kept == 0), (w["name"], fields(i))
        if n == 0:
            assert fields(i) == [[], None, []]


# ==================================================================================================
# NEW: 1d-5 on ios, iosxe, nxos, asa (X138 to X142, X187)
# ==================================================================================================

@pytest.mark.parametrize("platform", IOS_LIKE)
def test_X138_three_forms(platform: str) -> None:
    # X138 [PF97]: one IfAddr, the link-local IP, ["2001:DB8:0:100::/64 eui-64"]; mode routed
    (i,) = interfaces(A.X138, platform)
    check(i, ["2001:DB8:0:A::1/64"], "FE80::1", ["2001:DB8:0:100::/64 eui-64"])
    assert i.mode == "routed"
    assert str(i.address) == "192.0.2.1/24"  # IPv4 values unchanged


def test_X138_lab_configuration_of_R1() -> None:
    # X138 on the lab configuration (tests/ipv6_lab/R1/show_running_config.txt), block order (D17)
    read = interfaces(A.read(TESTS / "ipv6_lab" / "R1" / "show_running_config.txt"))
    got = {k: next(i for i in read if i.name == Intf(k)) for k in
           ("Loopback0", "Loopback2", "Ethernet0/1.100", "Ethernet0/2", "Ethernet0/3", "Ethernet0/0")}
    check(got["Loopback0"], ["2001:DB8:0:FE::1/128", "2001:DB8:0:FF::1/128"], None, [])
    check(got["Loopback2"], [], None, [])
    assert got["Loopback2"].mode == "routed"  # ipv6 enable only (X139)
    check(got["Ethernet0/1.100"], ["2001:DB8:0:B100::1/64"], "FE80::AAAA:BBBB:CCCC:1", [])
    check(got["Ethernet0/2"], ["2001:DB8:0:B::1/64"], "FE80::1", [])
    check(got["Ethernet0/3"], [], None, ["2001:DB8:0:100::/64 eui-64"])
    check(got["Ethernet0/0"], [], None, [])  # "ipv6 nd ra suppress all" is not an address line


def test_X139_ipv6_enable_only_is_routed() -> None:
    # X139 [PF98]
    i = one("ipv6 enable", name="Loopback2")
    assert i.mode == "routed" and i.address is None
    check(i, [], None, [])


@pytest.mark.parametrize("line", ["ipv6 address 2001:DB8::1/64", "ipv6 address FE80::1 link-local",
                                  "ipv6 address 2001:DB8::/64 eui-64", "ipv6 address autoconfig"])
def test_1d_5_any_ipv6_address_line_makes_routed(line: str) -> None:
    assert one(line).mode == "routed"


@pytest.mark.parametrize("mode", ["access", "trunk"])
def test_X140_switchport_mode_wins(mode: str) -> None:
    # X140: switchport mode access and ipv6 address: access (trunk the same)
    i = one(f"switchport mode {mode}\nipv6 address 2001:DB8::1/64")
    assert i.mode == mode
    check(i, ["2001:DB8::1/64"], None, [])
    assert one(f"ipv6 enable\nswitchport mode {mode}").mode == mode


def test_X141_forms_never_seen_are_text() -> None:
    # X141 [PF97], D57: autoconfig, dhcp, anycast in ipv6_other as written, in order
    i = one("ipv6 address autoconfig\nipv6 address dhcp\nipv6 address 2001:DB8::1/64 anycast")
    check(i, [], None, ["autoconfig", "dhcp", "2001:DB8::1/64 anycast"])
    assert i.mode == "routed"


def test_X142_asa_standby() -> None:
    # X142: an ASA "ipv6 address 2001:DB8::1/64 standby 2001:DB8::2" is in ipv6_other
    i = one("nameif inside\nipv6 address 2001:DB8::1/64 standby 2001:DB8::2", "asa")
    check(i, [], None, ["2001:DB8::1/64 standby 2001:DB8::2"])


def test_1d_5_general_prefix_is_text() -> None:
    # 1d-5: a general prefix [N] is text
    check(one("ipv6 address GLOBAL-PFX ::1:0:0:0:1/64"), [], None, ["GLOBAL-PFX ::1:0:0:0:1/64"])


def test_X187_values_not_version_6_are_text() -> None:
    # X187: each in ipv6_other as written; ipv6_addresses == []; ipv6_link_local is None
    i = one("ipv6 address 2001:DB8::1/129\nipv6 address 192.0.2.1/24\nipv6 address ZZZ link-local")
    check(i, [], None, ["2001:DB8::1/129", "192.0.2.1/24", "ZZZ link-local"])
    assert i.address is None


def test_X187_link_local_that_is_ipv4_is_text() -> None:
    # 1d-5: "the line ipv6 address A link-local whose A IP reads as version 6"; else ipv6_other
    check(one("ipv6 address 192.0.2.1 link-local"), [], None, ["192.0.2.1 link-local"])


def test_X187_dot1q_tunnel_with_ipv6_enable_is_routed() -> None:
    # X187, 1d-5: "switchport mode dot1q-tunnel with ipv6 enable gives routed"
    assert one("switchport mode dot1q-tunnel\nipv6 enable").mode == "routed"


def test_1d_5_last_link_local_wins() -> None:
    # 1d-5: "the last one when there are two" [I]
    check(one("ipv6 address FE80::1 link-local\nipv6 address FE80::2 link-local"), [], "FE80::2", [])


def test_1d_5_block_order() -> None:
    # D17: read in block order
    i = one("ipv6 address 2001:DB8:2::1/64\nipv6 address dhcp\nipv6 address 2001:DB8:1::1/64\n"
            "ipv6 address 2001:DB8::/64 eui-64")
    check(i, ["2001:DB8:2::1/64", "2001:DB8:1::1/64"], None, ["dhcp", "2001:DB8::/64 eui-64"])


def test_stays_1d_5_ipv4_address_unchanged() -> None:
    # 4.1 "IPv4 values unchanged": the ip address line is read as in 0.3.0 beside the IPv6 lines
    i = one("ip address 192.0.2.1 255.255.255.252\nipv6 address 2001:DB8::1/64")
    assert str(i.address) == "192.0.2.1/30"


def test_1d_5_not_address_lines_are_not_kept() -> None:
    # only lines that start with the two words "ipv6 address"; "no ipv6 address" and "ipv6 nd ..." are not
    i = one("no ipv6 address\nipv6 nd ra suppress all\nipv6 ospf 1 area 0")
    check(i, [], None, [])
    assert i.mode == ""


def test_READING9_ipv6_address_with_nothing_after() -> None:
    # READING 9, ruled 2026-12-14 (DESIGN.md 91.13 A6): "ipv6 address" alone is kept as text, an empty text, and does
    # not make the interface routed, as "ip address" with nothing after it
    i = one("ipv6 address")
    check(i, [], None, [""])
    assert i.mode == ""


# ==================================================================================================
# NEW: 1d-6 on junos (X143, X187)
# ==================================================================================================

def junos(text: str) -> dict[str, Any]:
    return {str(i.name): i for i in interfaces(text, "junos")}


def test_X143_junos_inet6() -> None:
    # X143: one address, one other, the dhcpv6-client line not kept (D58); mode routed (D59)
    got = junos("set interfaces ge-0/0/1 unit 0 family inet6 address 2001:db8::1/64\n"
                "set interfaces ge-0/0/1 unit 0 family inet6 address 2001:db8:0:1::/64 eui-64\n"
                "set interfaces ge-0/0/1 unit 0 family inet6 dhcpv6-client client-type stateful\n")
    u = got["ge-0/0/1.0"]
    check(u, ["2001:db8::1/64"], None, ["2001:db8:0:1::/64 eui-64"])
    assert u.mode == "routed" and u.address is None
    check(got["ge-0/0/1"], [], None, [])  # the physical interface holds no unit statement
    assert got["ge-0/0/1"].mode == ""


def test_X143_junos_curly_form() -> None:
    # 1d-6 on the form of tests/junos_real/show_configuration.txt (braces): the same reading
    got = junos("interfaces {\n    ge-0/0/1 {\n        unit 0 {\n            family inet6 {\n"
                "                address 2001:db8::1/64;\n            }\n        }\n    }\n}\n")
    check(got["ge-0/0/1.0"], ["2001:db8::1/64"], None, [])
    assert got["ge-0/0/1.0"].mode == "routed"


def test_X187_junos_ipv4_value_in_inet6_is_text() -> None:
    # X187, 1d-6: family inet6 address 192.0.2.1/24 in ipv6_other.
    # READING 10, ruled 2026-12-14 (DESIGN.md 91.13 A7): an IPv4 value is not an IPv6 address; it is kept in ipv6_other
    # and does not make the unit routed.
    u = junos("set interfaces ge-0/0/2 unit 0 family inet6 address 192.0.2.1/24\n")["ge-0/0/2.0"]
    check(u, [], None, ["192.0.2.1/24"])
    assert u.mode == ""


def test_1d_6_junos_ethernet_switching_wins() -> None:
    # D59: routed only with no family ethernet-switching
    u = junos("set interfaces ge-0/0/3 unit 0 family inet6 address 2001:db8::3/64\n"
              "set interfaces ge-0/0/3 unit 0 family ethernet-switching interface-mode access\n")["ge-0/0/3.0"]
    assert u.mode == "access"
    check(u, ["2001:db8::3/64"], None, [])


def test_1d_6_junos_inet_and_inet6() -> None:
    u = junos("set interfaces ge-0/0/4 unit 0 family inet address 192.0.2.4/24\n"
              "set interfaces ge-0/0/4 unit 0 family inet6 address 2001:db8::4/64\n")["ge-0/0/4.0"]
    assert str(u.address) == "192.0.2.4/24" and u.mode == "routed"
    check(u, ["2001:db8::4/64"], None, [])


def test_1d_6_junos_saved_set_configuration() -> None:
    # F-B19: the dhcpv6-client lines of tests/junos_real are not kept; fxp0.0 keeps its 0.3.0 mode
    got = junos(A.read(TESTS / "junos_real" / "show_configuration_display_set.txt"))
    check(got["fxp0.0"], [], None, [])


# ==================================================================================================
# NEW: G13, X144
# ==================================================================================================

def test_X144_pickled_interface_config() -> None:
    # X144 [PF104]: an InterfaceConfig pickled with the class of 10c2979 and loaded: [], None, []
    i = pickle.loads((GOLDEN / "interface_config_0_3_0.pickle").read_bytes())
    assert str(i.address) == "192.0.2.1/24" and i.mode == "routed"
    assert i.ipv6_addresses == [] and i.ipv6_link_local is None and i.ipv6_other == []


def test_X144_pickled_junos_interface() -> None:
    # G13 for the Junos subclass (it is an InterfaceConfig)
    i = pickle.loads((GOLDEN / "junos_interface_0_3_0.pickle").read_bytes())
    assert str(i.address) == "192.0.2.1/24"
    assert i.ipv6_addresses == [] and i.ipv6_link_local is None and i.ipv6_other == []


def test_X144_default_lists_are_not_shared() -> None:
    # [I] from 1d-5 ("a property or a __setstate__"): the default of a pickled object is not one list shared by
    # every object
    a = pickle.loads((GOLDEN / "interface_config_0_3_0.pickle").read_bytes())
    b = pickle.loads((GOLDEN / "interface_config_0_3_0.pickle").read_bytes())
    a.ipv6_other.append("x")
    assert b.ipv6_other == []

