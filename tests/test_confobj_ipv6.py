"""Step 1d-a of 0.4.0: the IPv6 fields of the configuration object (DESIGN.md 91.10, 4.1, cases X138 to X144, X187)."""
from __future__ import annotations

import pickle
from pathlib import Path

import pytest

from bogolang import output
from bogolang.confobj import InterfaceConfig, load_config
from bogolang.device import Config, Device
from bogolang.net import IP, IfAddr, Intf

LAB = Path(__file__).parent / "ipv6_lab"


def cfg(text: str) -> Config:
    return Config(Device(name="t", ip=IP("192.0.2.1")), text, "")


def one(text: str) -> InterfaceConfig:
    return cfg(text).interfaces[0]


def junos(tmp_path: Path, text: str) -> Config:
    p = tmp_path / "x.cfg"
    p.write_text(text, encoding="utf-8")
    return load_config(str(p), platform="junos")


def test_x138_three_forms() -> None:
    i = one("interface Ethernet0/1\n ipv6 address 2001:DB8:0:A::1/64\n ipv6 address FE80::1 link-local\n"
            " ipv6 address 2001:DB8:0:100::/64 eui-64\n")
    assert i.ipv6_addresses == [IfAddr("2001:DB8:0:A::1/64")]
    assert i.ipv6_link_local == IP("FE80::1")
    assert i.ipv6_other == ["2001:DB8:0:100::/64 eui-64"]
    assert i.mode == "routed" and i.address is None


def test_lab_configuration() -> None:
    c = cfg((LAB / "R1" / "show_running_config.txt").read_text(encoding="utf-8"))
    by = {k: next(i for i in c.interfaces if i.name == Intf(k)) for k in ("Lo0", "Lo2", "Et0/0", "Et0/1.100", "Et0/3")}
    assert by["Lo0"].ipv6_addresses == [IfAddr("2001:DB8:0:FE::1/128"), IfAddr("2001:DB8:0:FF::1/128")]
    assert by["Lo2"].ipv6_addresses == [] and by["Lo2"].mode == "routed"  # ipv6 enable only
    assert by["Et0/1.100"].ipv6_link_local == IP("FE80::AAAA:BBBB:CCCC:1")
    assert by["Et0/3"].ipv6_other == ["2001:DB8:0:100::/64 eui-64"] and by["Et0/3"].ipv6_addresses == []
    assert by["Et0/0"].ipv6_addresses == [] and by["Et0/0"].ipv6_other == []  # "ipv6 nd" is not an address line


def test_x139_x140_mode() -> None:
    assert one("interface Loopback2\n ipv6 enable\n").mode == "routed"
    assert one("interface Gi1/0/1\n switchport mode access\n ipv6 address 2001:DB8::1/64\n").mode == "access"
    assert one("interface Gi1/0/1\n switchport mode trunk\n ipv6 enable\n").mode == "trunk"
    assert one("interface Gi1/0/1\n switchport mode dot1q-tunnel\n ipv6 enable\n").mode == "routed"  # X187
    assert one("interface Gi1/0/1\n description x\n").mode == ""


def test_x141_x142_x187_other_forms_kept_as_text() -> None:
    i = one("interface Vlan10\n ipv6 address autoconfig\n ipv6 address dhcp\n ipv6 address 2001:DB8::1/64 anycast\n"
            " ipv6 address 2001:DB8::1/64 standby 2001:DB8::2\n ipv6 address 2001:DB8::1/129\n"
            " ipv6 address 192.0.2.1/24\n ipv6 address ZZZ link-local\n")
    assert i.ipv6_other == ["autoconfig", "dhcp", "2001:DB8::1/64 anycast", "2001:DB8::1/64 standby 2001:DB8::2",
                            "2001:DB8::1/129", "192.0.2.1/24", "ZZZ link-local"]
    assert i.ipv6_addresses == [] and i.ipv6_link_local is None


def test_last_link_local_wins() -> None:
    i = one("interface Gi1\n ipv6 address FE80::1 link-local\n ipv6 address FE80::2 link-local\n")
    assert i.ipv6_link_local == IP("FE80::2")


def test_x143_x187_junos(tmp_path: Path) -> None:
    c = junos(tmp_path, "set interfaces ge-0/0/0 unit 0 family inet6 address 2001:db8::1/64\n"
                        "set interfaces ge-0/0/0 unit 0 family inet6 address 2001:db8:0:1::/64 eui-64\n"
                        "set interfaces ge-0/0/0 unit 0 family inet6 address 192.0.2.1/24\n"
                        "set interfaces ge-0/0/0 unit 0 family inet6 dhcpv6-client client-type stateful\n"
                        "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.5/30\n")
    unit = next(i for i in c.interfaces if str(i.name) == "ge-0/0/0.0")
    assert unit.ipv6_addresses == [IfAddr("2001:db8::1/64")]
    assert unit.ipv6_other == ["2001:db8:0:1::/64 eui-64", "192.0.2.1/24"]
    assert unit.ipv6_link_local is None and unit.mode == "routed" and unit.address is None
    other = next(i for i in c.interfaces if str(i.name) == "ge-0/0/1.0")
    assert (other.ipv6_addresses, other.ipv6_link_local, other.ipv6_other, other.mode) == ([], None, [], "routed")
    phys = next(i for i in c.interfaces if str(i.name) == "ge-0/0/0")
    assert (phys.ipv6_addresses, phys.ipv6_link_local, phys.ipv6_other) == ([], None, [])


def test_x144_pickled_by_030() -> None:
    i = one("interface Gi1\n ipv6 address 2001:DB8::1/64\n")
    for k in ("ipv6_addresses", "_ipv6_link_local", "ipv6_other"):
        del i.__dict__[k]  # an object of 0.3.0 has none of the three
    old = pickle.loads(pickle.dumps(i))
    assert (old.ipv6_addresses, old.ipv6_link_local, old.ipv6_other) == ([], None, [])
    old.ipv6_addresses.append(IfAddr("2001:DB8::2/64"))  # its own list, not one shared by the class
    assert pickle.loads(pickle.dumps(i)).ipv6_addresses == []
    new = pickle.loads(pickle.dumps(one("interface Gi1\n ipv6 address 2001:DB8::1/64\n")))
    assert new.ipv6_addresses == [IfAddr("2001:DB8::1/64")] and new.name == Intf("Gi1")


def test_a1_table_columns_of_030_first_in_their_order(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # DESIGN.md 91.13 A1 as ruled on 2026-12-14: the columns of 0.3.0 keep their order, the new one comes last
    old = ["name", "description", "shutdown", "address", "access_vlan", "trunk_vlans", "mode", "line"]
    for c in (cfg("interface Gi1\n ipv6 address FE80::1 link-local\n"),
              junos(tmp_path, "set interfaces ge-0/0/0 unit 0 family inet6 address 2001:db8::1/64\n")):
        output.table(c.interfaces)
        assert capsys.readouterr().out.splitlines()[0].split() == old + ["ipv6_link_local"]


# ---- Fix round of 2026-12-14 (DESIGN.md 91.13 R1, R9) ----

def test_r1_ios_ipv4_value_alone_is_not_routed() -> None:
    # R1: an "ipv6 address" line whose value is an IPv4 address is not IPv6 and does not make the interface routed,
    # as on Junos (A7); 0.3.0 gave "" for it too. It is kept as text. Any other value keeps making it routed.
    i = one("interface Ethernet0/1\n ipv6 address 192.0.2.9/24\n")
    assert i.mode == "" and i.ipv6_other == ["192.0.2.9/24"] and i.ipv6_addresses == []
    assert one("interface Ethernet0/1\n ipv6 address 192.0.2.9 link-local\n").mode == ""
    assert one("interface Ethernet0/1\n ipv6 address 192.0.2.9/24\n ipv6 enable\n").mode == "routed"
    assert one("interface Ethernet0/1\n ipv6 address autoconfig\n").mode == "routed"  # ruled: stays routed
    assert one("interface Ethernet0/1\n ipv6 address 2001:DB8::/64 eui-64\n").mode == "routed"


def test_r1_junos_eui64_alone_is_routed_autoconfig_is_not(tmp_path: Path) -> None:
    # R1 [J-routed-plain-only]: an eui-64 line with an IPv6 prefix makes the unit routed (ruled, both platforms);
    # "autoconfig" is not a Junos form, so it makes nothing routed
    c = junos(tmp_path, "set interfaces ge-0/0/0 unit 0 family inet6 address 2001:db8::/64 eui-64\n"
                        "set interfaces ge-0/0/1 unit 0 family inet6 address autoconfig\n")
    by = {str(i.name): i for i in c.interfaces}
    assert by["ge-0/0/0.0"].mode == "routed" and by["ge-0/0/0.0"].ipv6_other == ["2001:db8::/64 eui-64"]
    assert by["ge-0/0/1.0"].mode == "" and by["ge-0/0/1.0"].ipv6_other == ["autoconfig"]


def test_r9_address_with_no_length_is_text() -> None:
    # A2 [A-slash-off]: ipv6_addresses needs the form A/L; an address with no length is kept as text
    i = one("interface Ethernet0/1\n ipv6 address 2001:DB8::1\n")
    assert i.ipv6_addresses == [] and i.ipv6_other == ["2001:DB8::1"] and i.mode == "routed"


def test_r9_other_kept_as_written() -> None:
    # 1d-5 [A-other-normalised]: ipv6_other keeps the line as written after "ipv6 address", its spaces included
    i = one("interface Ethernet0/1\n ipv6 address 2001:DB8::/64   eui-64\n")
    assert i.ipv6_other == ["2001:DB8::/64   eui-64"]
