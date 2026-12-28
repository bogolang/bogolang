"""One routing table of both families on ios and iosxe (DESIGN.md 91.2 step 1b, 91.4 T1): the builder's own
tests. Nothing here opens a connection: every read is a saved answer under BOGO_REPLAY or a fake session.
Answers use the ranges kept for documents."""
from __future__ import annotations

import pickle
import re
from pathlib import Path

import pytest

from bogolang import device, routes as routes_mod, snapshot as snapshot_mod
from bogolang.device import Device, Output, Row, Session
from bogolang.net import IP, Net
from bogolang.routes import Route, RouteTable, routes
from bogolang.snapshot import VrfError, snapshot

R1 = Device(name="R1", ip=IP("192.0.2.101"), platform="iosxe")
R2 = Device(name="R2", ip=IP("192.0.2.102"), platform="ios")
V4 = """\
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area

Gateway of last resort is 192.0.2.1 to network 0.0.0.0

S*    0.0.0.0/0 [1/0] via 192.0.2.1
      192.0.2.0/24 is variably subnetted, 2 subnets, 2 masks
C        192.0.2.0/24 is directly connected, GigabitEthernet0/0/0
L        192.0.2.10/32 is directly connected, GigabitEthernet0/0/0
"""
V4_ROWS = ["S 0.0.0.0/0 via 192.0.2.1", "C 192.0.2.0/24 is directly connected, GigabitEthernet0/0/0",
           "L 192.0.2.10/32 is directly connected, GigabitEthernet0/0/0"]
V4_VRF = """\
Routing Table: {}
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP

Gateway of last resort is not set

      198.51.100.0/24 is variably subnetted, 2 subnets, 2 masks
C        198.51.100.0/26 is directly connected, GigabitEthernet0
L        198.51.100.1/32 is directly connected, GigabitEthernet0
"""
# the legend of F-A1: four lines (17.03) and seven lines (16.06, 16.09: two last lines)
LEG4 = ("Codes: C - Connected, L - Local, S - Static, U - Per-user Static route\n"
        "       B - BGP, R - RIP, H - NHRP, HG - NHRP registered\n"
        "       Hg - NHRP registration summary, HE - NHRP External, I1 - ISIS L1\n"
        "       I2 - ISIS L2, IA - ISIS interarea, IS - ISIS summary, D - EIGRP\n")
LEG7 = LEG4 + ("       EX - EIGRP external, ND - ND Default, NDp - ND Prefix, DCE - Destination\n"
               "       NDr - Redirect, O - OSPF Intra, OI - OSPF Inter, OE1 - OSPF ext 1\n")
LEG7A = LEG7 + "       OE2 - OSPF ext 2, ON1 - OSPF NSSA ext 1, ON2 - OSPF NSSA ext 2\n"
LEG7B = LEG7 + "       OE2 - OSPF ext 2, ON1 - OSPF NSSA ext 1, ON2 - OSPF NSSA ext 2, a - Application\n"
FF = "L   FF00::/8 [0/0]\n     via Null0, receive\n"
FF_ROW = "L ff00::/8 receives the traffic itself, Null0"
CMD = "show ipv6 route"


def head(n: int, name: str = "default", legend: str = LEG4) -> str:
    """The header and a legend of four lines: the first route is line 6."""
    return f"IPv6 Routing Table - {name} - {n} entries\n" + legend


def write(folder: Path, name: str, command: str, text: str) -> Path:
    path = folder / name / (device._slug(command) + ".txt")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("NTC_TEMPLATES_DIR", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return tmp_path


def both(folder: Path, v6: str, v4: str = V4, d: Device = R1) -> None:
    write(folder, d.name, "show ip route", v4)
    write(folder, d.name, CMD, v6)


def suffix(folder: Path, command: str = CMD, name: str = "R1") -> str:
    return f"; under --replay this answer is the saved file {folder / name / (device._slug(command) + '.txt')}"


def m33(reason: str, name: str = "R1", vrf: str = "") -> str:
    of = f" of the vrf '{vrf}'" if vrf else ""
    return (f"warning: {name}: the IPv6 routing table{of} was not read: {reason}. The IPv4 table is given; an IPv6 "
            "lookup on it is an error.\n")


def u(kind: str, n: int, line: str, more: int = 0, command: str = CMD) -> str:
    words = {"U1": "a line Bogolang does not read in an IPv6 routing table",
             "U2": "an IPv6 route that no via line follows", "U3": "a via line under no IPv6 route"}[kind]
    return f"line {n} of the answer to '{command}' is {words}: '{line}'" + (f", and {more} more" if more else "")


def strs(t: RouteTable) -> list[str]:
    return [str(r) for r in t]


def not_read(t: RouteTable, reason: str, err: str, name: str = "R1", vrf: str = "") -> None:
    """X40 to X60: IPv4 rows as 0.3.0, families (4,), the reason word for word, M33 once, M19 quoting it."""
    assert strs(t) == (V4_ROWS if not vrf else strs(t.ipv4))
    assert t.families == (4,) and t.ipv6_unread == reason
    assert err == m33(reason, name, vrf)
    msg = f"The routing table of {name} was not read for IPv6: {reason}. lookup(2001:db8::1) cannot say whether a route exists."
    with pytest.raises(ValueError) as e:
        t.lookup(IP("2001:db8::1"))
    assert str(e.value) == msg
    with pytest.raises(ValueError) as e:
        t.lookup_all(IP("2001:db8::1"))
    assert str(e.value) == msg.replace("lookup(", "lookup_all(")
    with pytest.raises(ValueError) as e:
        t.ipv6
    assert str(e.value) == f"The routing table of {name} was not read for IPv6: {reason}. Its IPv6 routes cannot be given."


# --- the observed forms -----------------------------------------------------------------------------------------

def test_x25_one_table(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    both(saved, head(1) + FF)
    t = routes(R1)
    assert strs(t) == V4_ROWS + [FF_ROW]
    assert t.families == (4, 6) and t.ipv6_unread == ""
    assert capsys.readouterr().err == ""
    assert [(e.command, e.ok) for e in device.record()] == [("show ip route", True), (CMD, True)]
    assert repr(t) == "RouteTable(4 routes)"


@pytest.mark.parametrize("legend", [LEG7A, LEG7B])
def test_x26_seven_line_legends(saved: Path, legend: str, capsys: pytest.CaptureFixture[str]) -> None:
    both(saved, head(1, legend=legend) + FF)
    t = routes(R1)
    assert strs(t)[-1] == FF_ROW and t.families == (4, 6) and capsys.readouterr().err == ""


def test_ios_platform_too(saved: Path) -> None:
    both(saved, head(1) + FF, d=R2)
    assert strs(routes(R2))[-1] == FF_ROW


def test_x27_lookups_and_families(saved: Path) -> None:
    both(saved, head(1) + FF)
    t = routes(R1)
    assert t.lookup(IP("2001:db8::1")) is None and t.lookup_all(IP("2001:db8::1")) == []
    assert str(t.lookup(IP("ff02::5"))) == FF_ROW
    v4 = t.ipv4
    assert strs(v4) == V4_ROWS and v4.families == (4,) and v4.ipv6_unread == ""
    with pytest.raises(ValueError) as e:
        v4.lookup(IP("2001:db8::1"))
    assert str(e.value) == ("This table holds the IPv4 routes of R1 only (t.ipv4). lookup(2001:db8::1) cannot say "
                            "whether an IPv6 route exists; use the whole table.")
    v6 = t.ipv6
    assert strs(v6) == [FF_ROW] and v6.families == (6,)
    with pytest.raises(ValueError) as e:
        v6.lookup(IP("192.0.2.1"))
    assert str(e.value) == ("This table holds the IPv6 routes of R1 only (t.ipv6). lookup(192.0.2.1) cannot say "
                            "whether an IPv4 route exists; use the whole table.")
    assert t.ipv4 is v4 and t.ipv6 is v6  # built once and kept (D27)


def test_receive_row(saved: Path) -> None:
    both(saved, head(1) + FF)
    r = routes(R1).routes[-1]
    assert (r.net, r.protocol, r.next_hop, r.interface, r.distance, r.metric) == (Net("ff00::/8"), "L", None, "Null0", 0, 0)
    assert "discards" not in str(r)
    assert r.interface == "Null0"  # a program that lists discard routes by interface still finds it (item 5)


def test_x28_vrf_both_parts(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(saved, "R1", "show ip route vrf Mgmt-vrf", V4_VRF.format("Mgmt-vrf"))
    write(saved, "R1", "show ipv6 route vrf Mgmt-vrf", head(1, "Mgmt-vrf") + FF)
    t = routes(R1, vrf="Mgmt-vrf")
    assert len(t) == 3 and strs(t)[-1] == FF_ROW and t.families == (4, 6) and capsys.readouterr().err == ""
    assert [e.command for e in device.record()] == ["show ip route vrf Mgmt-vrf", "show ipv6 route vrf Mgmt-vrf"]


def test_x29_vrf_with_ipv4_only(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(saved, "R1", "show ip route vrf BLUE", V4_VRF.format("BLUE"))
    write(saved, "R1", "show ipv6 route vrf BLUE", "% IPv6 routing table BLUE does not exist\n")
    t = routes(R1, vrf="BLUE")
    assert len(t) == 2 and t.families == (4, 6) and t.ipv6_unread == "" and capsys.readouterr().err == ""
    assert t.lookup(IP("2001:db8::1")) is None


def test_x30_v15_other_letters(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(saved, "R1", "show ip route vrf BLUE", V4_VRF.format("BLUE"))
    write(saved, "R1", "show ipv6 route vrf BLUE", "% IPv6 routing table blue does not exist\n")
    t = routes(R1, vrf="BLUE")
    reason = ("the answer to 'show ipv6 route vrf BLUE' names the vrf 'blue', not 'BLUE'"
              + suffix(saved, "show ipv6 route vrf BLUE"))
    not_read(t, reason, capsys.readouterr().err, vrf="BLUE")


def test_x31_unknown_vrf_sends_nothing_ipv6(saved: Path) -> None:
    write(saved, "R1", "show ip route vrf NOSUCH", "% IP routing table vrf NOSUCH does not exist\n")
    write(saved, "R1", "show ipv6 route vrf NOSUCH", "% IPv6 routing table NOSUCH does not exist\n")
    with pytest.raises(VrfError):
        routes(R1, vrf="NOSUCH")
    # changed 2026-12-15 (DESIGN.md 91.16, 1f-2; the X31 note): the IPv6 proof is sent after the IPv4 sentence
    assert [e.command for e in device.record()] == ["show ip route vrf NOSUCH", "show ipv6 route vrf NOSUCH"]


def test_v15_on_the_global_table_is_u4(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    both(saved, "% IPv6 routing table default does not exist\n")
    reason = ("the answer to 'show ipv6 route' holds no line 'IPv6 Routing Table - default - N entries'; it said: "
              "'% IPv6 routing table default does not exist'" + suffix(saved))
    not_read(routes(R1), reason, capsys.readouterr().err)


@pytest.mark.parametrize("said", ["% IPv6 routing table BLUE does not exist x", "x % IPv6 routing table BLUE does not exist"],
                         ids=["after", "before"])
def test_b11_v15_is_the_whole_line(saved: Path, said: str, capsys: pytest.CaptureFixture[str]) -> None:
    write(saved, "R1", "show ip route vrf BLUE", V4_VRF.format("BLUE"))
    write(saved, "R1", "show ipv6 route vrf BLUE", said + "\n")
    reason = ("the answer to 'show ipv6 route vrf BLUE' holds no line 'IPv6 Routing Table - BLUE - N entries'; it said: "
              f"'{said}'" + suffix(saved, "show ipv6 route vrf BLUE"))  # 91.7 ruling B11: U4, not V15
    not_read(routes(R1, vrf="BLUE"), reason, capsys.readouterr().err, vrf="BLUE")


def test_x32_zero_entries(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    both(saved, head(0))
    t = routes(R1)
    assert strs(t) == V4_ROWS and t.families == (4, 6) and capsys.readouterr().err == ""


def test_x33_global_header_names_another_table(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    both(saved, head(1, "Mgmt-vrf") + FF)
    reason = ("line 1 of the answer to 'show ipv6 route' is the IPv6 table of 'Mgmt-vrf', not of 'default' (a vrf "
              "name is case-sensitive)" + suffix(saved))
    not_read(routes(R1), reason, capsys.readouterr().err)


def test_vrf_header_names_another_table(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(saved, "R1", "show ip route vrf BLUE", V4_VRF.format("BLUE"))
    write(saved, "R1", "show ipv6 route vrf BLUE", head(1, "blue") + FF)
    reason = ("line 1 of the answer to 'show ipv6 route vrf BLUE' is the IPv6 table of 'blue', not of 'BLUE' (a vrf "
              "name is case-sensitive)" + suffix(saved, "show ipv6 route vrf BLUE"))
    not_read(routes(R1, vrf="BLUE"), reason, capsys.readouterr().err, vrf="BLUE")


def test_x34_timestamps_and_a_log_line(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log = "*Dec  9 08:00:00.000: %LINK-3-UPDOWN: Interface GigabitEthernet0/1, changed state to up"
    text = ("Load for five secs: 1%/0%; one minute: 1%; five minutes: 1%\n"
            "Time source is NTP, 08:00:00.000 WAT Wed Dec 9 2026\n"
            "IPv6 Routing Table - default - 1 entries\nCodes: C - Connected, L - Local\n" + log + "\n"
            "       O - OSPF Intra\n" + FF)
    both(saved, text)
    t = routes(R1)
    assert strs(t)[-1] == FF_ROW and t.families == (4, 6)
    assert capsys.readouterr().err == (f"warning: R1 printed a log message inside its answer to '{CMD}', line 5; it "
                                       f"is not part of the table: '{log}'\n")


# --- the maker's forms [P] and the forms of the lab [O, 91.4 T1] -----------------------------------------------------

OE2 = "OE2 2001:DB8:5::/64 [110/20]\n     via FE80::2, GigabitEthernet0/1\n     via FE80::3, GigabitEthernet0/2\n"


@pytest.mark.parametrize("v6, rows", [
    (head(2) + OE2 + FF, ["OE2 2001:db8:5::/64 via fe80::2, GigabitEthernet0/1",
                          "OE2 2001:db8:5::/64 via fe80::3, GigabitEthernet0/2", FF_ROW]),  # X35
    (head(2) + "S   ::/0 [1/0]\n     via 2001:DB8::1\n" + FF, ["S ::/0 via 2001:db8::1", FF_ROW]),  # X36
    (head(3) + "C   2001:DB8:1::/64 [0/0]\n     via GigabitEthernet0/0.100, directly connected\n"
     "OE2 2001:DB8:5::/64 [110/20]\n     via FE80::2, Port-channel1\n" + FF,
     ["C 2001:db8:1::/64 is directly connected, GigabitEthernet0/0.100", "OE2 2001:db8:5::/64 via fe80::2, Port-channel1",
      FF_ROW]),  # X37
    (head(2) + "C   2001:DB8:1::/64 [0/0]\n     via Serial0/1/0:0, directly connected\n" + FF,
     ["C 2001:db8:1::/64 is directly connected, Serial0/1/0:0", FF_ROW]),  # X38
    (head(2) + OE2.replace("\n     via FE80::3", "\n\n     via FE80::3") + FF,
     ["OE2 2001:db8:5::/64 via fe80::2, GigabitEthernet0/1", "OE2 2001:db8:5::/64 via fe80::3, GigabitEthernet0/2",
      FF_ROW]),  # X39
    (head(2) + "S   2001:DB8:7::/64 [1/0]\n     via FE80::1, Tunnel5\n" + FF,
     ["S 2001:db8:7::/64 via fe80::1, Tunnel5", FF_ROW]),  # X95
    (head(2) + "C   2001:DB8:1::/64 [0/0]\n     via Fa0/0, directly connected\n" + FF,
     ["C 2001:db8:1::/64 is directly connected, Fa0/0", FF_ROW]),  # X96
    (head(2) + "S   2001:DB8:F6::/48 [1/0], tag 77\n     via Null0, directly connected\n" + FF,
     ["S 2001:db8:f6::/48 discards the traffic, Null0", FF_ROW]),  # X99
    (head(2) + "OE2 2001:DB8:EE::/48 [110/20], tag 77\n     via FE80::2, Ethernet0/2\n     via FE80::3, Ethernet0/1\n" + FF,
     ["OE2 2001:db8:ee::/48 via fe80::2, Ethernet0/2", "OE2 2001:db8:ee::/48 via fe80::3, Ethernet0/1", FF_ROW]),  # X100
    (head(2) + "LC  2001:DB8:0:FE::1/128 [0/0]\n     via Loopback0, receive\n" + FF,
     ["LC 2001:db8:0:fe::1/128 receives the traffic itself, Loopback0", FF_ROW]),  # codes of the lab
    (head(2) + "ND  ::/0 [2/0]\n     via FE80::A8BB:CCFF:FE00:210, Ethernet0/1\n" + FF,
     ["ND ::/0 via fe80::a8bb:ccff:fe00:210, Ethernet0/1", FF_ROW]),
    (head(2) + "S   2001:DB8:7::/64 [1/0]\n     via FE80::1, Serial0/0/0:0\n" + FF,  # 91.7 ruling B9: a colon alone
     ["S 2001:db8:7::/64 via fe80::1, Serial0/0/0:0", FF_ROW]),
], ids=["X35", "X36", "X37", "X38", "X39", "X95", "X96", "X99", "X100", "LC", "ND", "B9-serial"])
def test_read_whole(saved: Path, v6: str, rows: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    both(saved, v6)
    t = routes(R1)
    assert strs(t) == V4_ROWS + rows and t.families == (4, 6) and capsys.readouterr().err == ""


def test_x36_default_route_answers(saved: Path) -> None:
    both(saved, head(2) + "S   ::/0 [1/0]\n     via 2001:DB8::1\n" + FF)
    t = routes(R1)
    assert str(t.lookup(IP("2001:db8:ffff::9"))) == "S ::/0 via 2001:db8::1"
    assert len(t.lookup_all(IP("ff02::1"))) == 1


def test_x99_the_tag_is_not_kept(saved: Path) -> None:
    both(saved, head(2) + "S   2001:DB8:F6::/48 [1/0], tag 77\n     via Null0, directly connected\n" + FF)
    r = routes(R1).routes[3]
    assert (r.protocol, r.net, r.interface, r.distance, r.metric) == ("S", Net("2001:db8:f6::/48"), "Null0", 1, 0)
    assert not hasattr(r, "tag")


# the global table of the lab of 91.4 T1 (IOS XE 26.02.1): 21 route lines, 26 via lines, the tag line among them
LAB = """\
IPv6 Routing Table - default - 21 entries
Codes: C - Connected, L - Local, S - Static, U - Per-user Static route
       B - BGP, R - RIP, H - NHRP, HG - NHRP registered
       Hg - NHRP registration summary, HE - NHRP External, I1 - ISIS L1
       I2 - ISIS L2, IA - ISIS interarea, IS - ISIS summary, D - EIGRP
       EX - EIGRP external, ND - ND Default, NDp - ND Prefix, DCE - Destination
       NDr - Redirect, RL - RPL, O - OSPF Intra, OI - OSPF Inter
       OE1 - OSPF ext 1, OE2 - OSPF ext 2, ON1 - OSPF NSSA ext 1
       ON2 - OSPF NSSA ext 2, la - LISP alt, lr - LISP site-registrations
       ld - LISP dyn-eid, lA - LISP away, le - LISP extranet-policy
       lp - LISP publications, ls - LISP destinations-summary, a - Application
       m - OMP
S   ::/0 [1/0]
     via 2001:DB8:0:A::2
C   2001:DB8:0:A::/64 [0/0]
     via Ethernet0/1, directly connected
L   2001:DB8:0:A::1/128 [0/0]
     via Ethernet0/1, receive
C   2001:DB8:0:B::/64 [0/0]
     via Ethernet0/2, directly connected
L   2001:DB8:0:B::1/128 [0/0]
     via Ethernet0/2, receive
OI  2001:DB8:0:F2::1/128 [110/10]
     via FE80::2, Ethernet0/2
     via FE80::A8BB:CCFF:FE00:210, Ethernet0/1
LC  2001:DB8:0:FE::1/128 [0/0]
     via Loopback0, receive
LC  2001:DB8:0:FF::1/128 [0/0]
     via Loopback0, receive
O   2001:DB8:0:FF::2/128 [110/10]
     via FE80::2, Ethernet0/2
     via FE80::A8BB:CCFF:FE00:210, Ethernet0/1
C   2001:DB8:0:100::/64 [0/0]
     via Ethernet0/3, directly connected
L   2001:DB8:0:100:A8BB:CCFF:FE00:130/128 [0/0]
     via Ethernet0/3, receive
OE1 2001:DB8:E1::/64 [110/30]
     via FE80::2, Ethernet0/2
     via FE80::A8BB:CCFF:FE00:210, Ethernet0/1
OE2 2001:DB8:EE::/48 [110/20]
     via FE80::2, Ethernet0/2
     via FE80::A8BB:CCFF:FE00:210, Ethernet0/1
S   2001:DB8:F1::/48 [1/0]
     via 2001:DB8:0:A::2
S   2001:DB8:F2::/48 [1/0]
     via Ethernet0/1, directly connected
S   2001:DB8:F3::/48 [1/0]
     via FE80::2, Ethernet0/2
S   2001:DB8:F4::/48 [1/0]
     via 2001:DB8:0:A::2
     via 2001:DB8:0:B::2
S   2001:DB8:F6::/48 [1/0], tag 77
     via Null0, directly connected
S   2001:DB8:F7::/48 [1/0]
     via Null0, directly connected
S   2001:DB8:DEAD::/48 [1/0]
     via Null0, directly connected
L   FF00::/8 [0/0]
     via Null0, receive
"""


def test_x102_the_lab_table(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    both(saved, LAB)
    t = routes(R1)
    assert len(t) == 3 + 26 and len(t.ipv6) == 26 and t.families == (4, 6) and capsys.readouterr().err == ""
    assert strs(t)[:3] == V4_ROWS  # IPv4 first (D9)
    assert str(t.lookup(IP("2001:db8:0:a::1"))) == "L 2001:db8:0:a::1/128 receives the traffic itself, Ethernet0/1"
    assert [str(r) for r in t.lookup_all(IP("2001:db8:f4::9"))] == ["S 2001:db8:f4::/48 via 2001:db8:0:a::2",
                                                                    "S 2001:db8:f4::/48 via 2001:db8:0:b::2"]
    assert str(t.lookup(IP("2001:db8:f6::1"))) == "S 2001:db8:f6::/48 discards the traffic, Null0"


def test_x102_with_console_line_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 91.4 T1: a console capture holds \r\r\n at the end of some lines; splitlines() makes a blank line (X72)
    text = LAB.replace("C   2001:DB8:0:100::/64 [0/0]\n", "C   2001:DB8:0:100::/64 [0/0]\r\r\n")
    t = fake(monkeypatch, {"show ip route": V4, CMD: text.replace("\n", "\r\n")})
    assert len(t.ipv6) == 26 and t.families == (4, 6)


# --- "not read" ------------------------------------------------------------------------------------------------

ROUTE7 = "S   2001:DB8:7::/64 [1/0]\n"


def one(via: str) -> str:
    return head(2) + ROUTE7 + f"     via {via}\n" + FF


@pytest.mark.parametrize("v6, kind, n, line, more", [
    (head(3) + ROUTE7 + "     via 2001:DB8::1\nfoo bar\nS   2001:DB8:8::/64 [1/0]\n     via 2001:DB8::1\nbaz\n" + FF,
     "U1", 8, "foo bar", 1),  # X45
    (head(2) + ROUTE7 + FF, "U2", 6, "S   2001:DB8:7::/64 [1/0]", 0),  # X46
    (head(2) + FF + ROUTE7, "U2", 8, "S   2001:DB8:7::/64 [1/0]", 0),  # X47
    (head(1) + "     via 2001:DB8::1\n" + FF, "U3", 6, "     via 2001:DB8::1", 0),  # X48
    (head(1) + FF + "       O - OSPF Intra\n", "U1", 8, "       O - OSPF Intra", 0),  # X49
    (one("::, FastEthernet0/0"), "U1", 7, "     via ::, FastEthernet0/0", 0),  # X50
    (one("::FFFF:192.0.2.9"), "U1", 7, "     via ::FFFF:192.0.2.9", 0),  # X51
    (one("::FFFF:192.0.2.9, indirectly connected"), "U1", 7, "     via ::FFFF:192.0.2.9, indirectly connected", 0),
    (one("2001:DB8::2%default"), "U1", 7, "     via 2001:DB8::2%default", 0),  # X52
    (one("2001:DB8::2%default, indirectly connected"), "U1", 7, "     via 2001:DB8::2%default, indirectly connected", 0),
    (one("2001:DB8::1, receive"), "U1", 7, "     via 2001:DB8::1, receive", 0),  # X53
    (one("FF02::1"), "U1", 7, "     via FF02::1", 0),  # X54
    (one("::1"), "U1", 7, "     via ::1", 0),
    (one("::"), "U1", 7, "     via ::", 0),
    (one("2001:DB8:1::1, Null"), "U1", 7, "     via 2001:DB8:1::1, Null", 0),  # X55
    (one("2001:DB8::1, Tunnel1 [Shortcut]"), "U1", 7, "     via 2001:DB8::1, Tunnel1 [Shortcut]", 0),
    (one("2001:DB8::1,"), "U1", 7, "     via 2001:DB8::1,", 0),
    (one("::192.0.2.9"), "U1", 7, "     via ::192.0.2.9", 0),  # X94
    (one("::C000:209"), "U1", 7, "     via ::C000:209", 0),
    (one("::ffff:192.0.2.9, Tunnel1"), "U1", 7, "     via ::ffff:192.0.2.9, Tunnel1", 0),
    (one("::FFFF:C000:209"), "U1", 7, "     via ::FFFF:C000:209", 0),  # mapped, written in hex
    (one("2001:DB8::192.0.2.9"), "U1", 7, "     via 2001:DB8::192.0.2.9", 0),  # a dot in ADDR
    (one("FE80::1"), "U1", 7, "     via FE80::1", 0),  # X95
    (one("2001:DB8::1, fe80"), "U1", 7, "     via 2001:DB8::1, fe80", 0),  # X96
    (one("2001:DB8::1, Fa0"), "U1", 7, "     via 2001:DB8::1, Fa0", 0),  # hex digits only: not an interface
    (one("2001:DB8::1, GigabitEthernet0/0 extra"), "U1", 7, "     via 2001:DB8::1, GigabitEthernet0/0 extra", 0),
    (one("Null0, connected"), "U1", 7, "     via Null0, connected", 0),
    (one("2001:DB8::1, Tunnel1, Tunnel2"), "U1", 7, "     via 2001:DB8::1, Tunnel1, Tunnel2", 0),
    (head(2) + "B  %2001:DB8:E::/48 [20/0]\n     via 2001:DB8::1\n" + FF, "U1", 6, "B  %2001:DB8:E::/48 [20/0]", 1),  # X56
    (head(2) + "S   192.0.2.0/24 [1/0]\n     via 2001:DB8::1\n" + FF, "U1", 6, "S   192.0.2.0/24 [1/0]", 1),
    (head(2) + "S   2001:DB8::1/64 [1/0]\n     via 2001:DB8::1\n" + FF, "U1", 6, "S   2001:DB8::1/64 [1/0]", 1),
    (head(2) + "S   10/8 [1/0]\n     via 2001:DB8::1\n" + FF, "U1", 6, "S   10/8 [1/0]", 1),
    (head(1) + FF + "IPv6 Routing Table - default - 1 entries\n", "U1", 8, "IPv6 Routing Table - default - 1 entries", 0),  # X58
    (head(3) + ROUTE7 + "     via 2001:DB8::1\nfoo\n" + FF, "U1", 8, "foo", 0),  # X59: the line wins over the count
    (head(3) + ROUTE7 + "     via 2001:DB8::1\nS   192.0.2.0/24 [1/0]\n     via 2001:DB8::2\n" + FF, "U1", 8,
     "S   192.0.2.0/24 [1/0]", 0),  # 91.7 ruling B1: the dotted line fails V5's pattern, so it is an unread
    # line (V9), and the via line under it still belongs to the route above (as the rule script); no U3
    (head(2) + ROUTE7 + "foo\n     via 2001:DB8::1\n" + FF, "U1", 7, "foo", 0),  # 91.7 ruling B1: the via stays the route's
    (head(3) + ROUTE7 + "foo\nS   2001:DB8:8::/64 [1/0]\n     via 2001:DB8::1\n" + FF, "U2", 6,
     "S   2001:DB8:7::/64 [1/0]", 1),  # B1: the next read line is a route, so U2 on the first, and U1 on foo
    # 91.7 ruling B5: a line of V5's pattern whose prefix fails is U1, and the via line under it is U3 (MORE 1)
    (head(3) + ROUTE7 + "     via 2001:DB8::1\nS   2001:DB8::1/64 [1/0]\n     via 2001:DB8::2\n" + FF, "U1", 8,
     "S   2001:DB8::1/64 [1/0]", 1),
    (head(3) + ROUTE7 + "     via 2001:DB8::1\nS   10/8 [1/0]\n     via 2001:DB8::2\n" + FF, "U1", 8, "S   10/8 [1/0]", 1),
    (one("2001:DB8::2 , Gi0/0"), "U1", 7, "     via 2001:DB8::2 , Gi0/0", 0),  # B8: V6b is exact
    (one("2001:DB8::2,Gi0/0"), "U1", 7, "     via 2001:DB8::2,Gi0/0", 0),
    (one("2001:DB8::2,  Gi0/0"), "U1", 7, "     via 2001:DB8::2,  Gi0/0", 0),
    (one("2001:DB8::1, FF02::1"), "U1", 7, "     via 2001:DB8::1, FF02::1", 0),  # B9: an address is not IF
    (one("FE80::1%Vlan1, directly connected"), "U1", 7, "     via FE80::1%Vlan1, directly connected", 0),
    (one("2001:DB8::1, Gi0/0%1"), "U1", 7, "     via 2001:DB8::1, Gi0/0%1", 0),
    (head(2) + "S   2001:DB8:7::/64 [\u0661/\u0660]\n     via 2001:DB8::1\n" + FF, "U1", 6,
     "S   2001:DB8:7::/64 [\u0661/\u0660]", 1),  # B10: Arabic-Indic digits are not read
    (head(2) + "S   2001:DB8:7::/64 [1/0], tag \u0667\u0667\n     via Null0, directly connected\n" + FF, "U1", 6,
     "S   2001:DB8:7::/64 [1/0], tag \u0667\u0667", 1),
    (head(2) + "S\u00a0  2001:DB8:7::/64 [1/0]\n     via 2001:DB8::1\n" + FF, "U1", 6, "S\u00a0  2001:DB8:7::/64 [1/0]", 1),
    (one("2001:DB8::1,\u00a0Gi0/0"), "U1", 7, "     via 2001:DB8::1,\u00a0Gi0/0", 0),  # B10: a no-break space
    (one("2001:DB8::1, Gi0/\u0660"), "U1", 7, "     via 2001:DB8::1, Gi0/\u0660", 0),  # B10: IF is ASCII
    (head(2) + ROUTE7 + "\u00a0    via 2001:DB8::1\n" + FF, "U2", 6, "S   2001:DB8:7::/64 [1/0]", 1),
    (head(2) + "S*  2001:DB8:7::/64 [1/0]\n     via 2001:DB8::1\n" + FF, "U1", 6, "S*  2001:DB8:7::/64 [1/0]", 1),  # B11
    ("Codes: C - Connected\n" + head(1) + FF, "U1", 1, "Codes: C - Connected", 0),  # a legend before the header
    (head(1) + FF + "Load for five secs: 1%/0%\n", "U1", 8, "Load for five secs: 1%/0%", 0),  # V2 before only
    (head(1) + "--More--\n" + FF, "U1", 6, "--More--", 0),
    # 91.7 ruling B15: a prefix length with a leading zero is U1, as B5 (the via line under it is U3); a line of
    # no-break spaces, or of other spaces that are not ASCII, is not blank (V1) but unread (U1); the quote has its end
    # spaces removed, as for every quoted line, so it is empty
    (head(2) + "S   2001:DB8:7::/064 [1/0]\n     via 2001:DB8::1\n" + FF, "U1", 6, "S   2001:DB8:7::/064 [1/0]", 1),
    (head(2) + ROUTE7 + "\u00a0\u00a0\n     via 2001:DB8::1\n" + FF, "U1", 7, "", 0),
    (head(2) + ROUTE7 + "\u3000\n     via 2001:DB8::1\n" + FF, "U1", 7, "", 0),
], ids=["X45", "X46", "X47", "X48", "X49", "X50", "X51", "X51t", "X52", "X52t", "X53", "X54", "X54lo", "X54any",
        "X55null", "X55short", "X55comma", "X94dots", "X94hex", "X94mapped", "mapped-hex", "dot", "X95", "X96", "hexif", "space", "word",
        "commas", "X56flag", "X56v4", "X56host", "X56v4short", "X58", "X59", "via-under-bad", "via-after-unknown", "route-after-unknown", "B5-host-bits", "B5-ipv4",
        "B8-space-before", "B8-no-space", "B8-two-spaces", "B9-multicast-if", "B9-zone-if", "B9-percent-if",
        "B10-bracket", "B10-tag", "B10-nbsp-route", "B10-nbsp-via", "B10-if-digit", "B10-nbsp-indent", "B11-flag", "legend-first", "late-load", "more",
        "B15-zero", "B15-nbsp-line", "B15-ideographic-line"])
def test_not_read_line(saved: Path, v6: str, kind: str, n: int, line: str, more: int,
                       capsys: pytest.CaptureFixture[str]) -> None:
    both(saved, v6)
    t = routes(R1)
    not_read(t, u(kind, n, line, more) + suffix(saved), capsys.readouterr().err)


@pytest.mark.parametrize("tail", [",tag 77", ", tag", ", tag 0x4D", ", Tag 77", ", tag 77, name X", " tag 77"])
def test_x101_other_tag_tails(saved: Path, tail: str, capsys: pytest.CaptureFixture[str]) -> None:
    line = f"S   2001:DB8:F6::/48 [1/0]{tail}"
    both(saved, head(2) + line + "\n     via Null0, directly connected\n" + FF)
    # the route line is not read, so its via line stands under no route (MORE counts it)
    not_read(routes(R1), u("U1", 6, line, 1) + suffix(saved), capsys.readouterr().err)


@pytest.mark.parametrize("v6, said", [
    (FF, "the answer to 'show ipv6 route' holds no line 'IPv6 Routing Table - default - N entries'; it said: "
         "'L   FF00::/8 [0/0]'"),  # X41
    ("", "the answer to 'show ipv6 route' was empty"),  # X42
    ("\n\n", "the answer to 'show ipv6 route' was empty"),
    ("IPv6 Routing Table - 9 entries\nCodes: C - Connected\n" + FF,
     "the answer to 'show ipv6 route' holds no line 'IPv6 Routing Table - default - N entries'; it said: "
     "'IPv6 Routing Table - 9 entries'"),  # X43
    ("IPv6 Routing Table VRF1 - 6 entries\nCodes: C - Connected\n" + FF,
     "the answer to 'show ipv6 route' holds no line 'IPv6 Routing Table - default - N entries'; it said: "
     "'IPv6 Routing Table VRF1 - 6 entries'"),  # X44
    ("foo\n" + FF, "the answer to 'show ipv6 route' holds no line 'IPv6 Routing Table - default - N entries'; it "
                   "said: 'foo'"),  # X60
    (head(2) + FF, "the answer to 'show ipv6 route' counts 2 entries in its first line, and Bogolang read 1 routes"),  # X57
    ("\n   \n\t\n\n", "the answer to 'show ipv6 route' was empty"),  # 91.7 ruling B6: blank lines only
    ("IPv6 Routing Table - default - \u0661 entries\n" + LEG4 + FF,  # B10: the count in Arabic-Indic digits
     "the answer to 'show ipv6 route' holds no line 'IPv6 Routing Table - default - N entries'; it said: "
     "'IPv6 Routing Table - default - \u0661 entries'"),
    ("IPv6 Routing Table - default - 1 entries x\n" + LEG4 + FF,  # B11: the header has an end
     "the answer to 'show ipv6 route' holds no line 'IPv6 Routing Table - default - N entries'; it said: "
     "'IPv6 Routing Table - default - 1 entries x'"),
], ids=["X41", "X42", "X42blank", "X43", "X44", "X60", "X57", "B6-blanks", "B10-count", "B11-header-tail"])
def test_not_read_answer(saved: Path, v6: str, said: str, capsys: pytest.CaptureFixture[str]) -> None:
    both(saved, v6)
    not_read(routes(R1), said + suffix(saved), capsys.readouterr().err)


def test_x40_refused(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    both(saved, "               ^\n% Invalid input detected at '^' marker.\n")
    t = routes(R1)
    reason = "the device refused 'show ipv6 route': % Invalid input detected at '^' marker"  # no replay suffix on U6
    err = capsys.readouterr().err
    not_read(t, reason, err)
    assert err.count("\n") == 1  # ONE line: the read is made with warn=False (G7, PF30)
    assert [(e.command, e.ok) for e in device.record()] == [("show ip route", True), (CMD, False)]


def test_b7_a_log_line_before_the_refusal(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log = "*Dec 13 10:00:00.000: %SYS-5-CONFIG_I: Configured from console by vty0"
    both(saved, log + "\n               ^\n% Invalid input detected at '^' marker.\n")
    t = routes(R1)
    reason = "the device refused 'show ipv6 route': % Invalid input detected at '^' marker"  # 91.7 ruling B7: V7, then V8
    m9 = f"warning: R1 printed a log message inside its answer to '{CMD}', line 1; it is not part of the table: '{log}'\n"
    err = capsys.readouterr().err
    assert err.startswith(m9)
    not_read(t, reason, err[len(m9):])


# X97: an answer cut short. FF00::/8 last: each cut is seen; another route last: the stated limit (section 13)
FULL = head(3) + "S   ::/0 [1/0]\n     via 2001:DB8::1\n" + OE2 + FF


@pytest.mark.parametrize("v6, reason", [
    (FULL[: FULL.rindex("receive") + 3], u("U1", 12, "     via Null0, rec")),
    (FULL[: FULL.rindex("     via Null0")], u("U2", 11, "L   FF00::/8 [0/0]")),
    (FULL[: FULL.index("     via FE80::3")], "the answer to 'show ipv6 route' counts 3 entries in its first line, and "
                                            "Bogolang read 2 routes"),
], ids=["inside-ff00-via", "after-ff00-route", "between-paths"])
def test_x97_cuts_seen(saved: Path, v6: str, reason: str, capsys: pytest.CaptureFixture[str]) -> None:
    both(saved, v6)
    not_read(routes(R1), reason + suffix(saved), capsys.readouterr().err)


def test_x97_known_limit(saved: Path) -> None:
    both(saved, head(3) + "S   ::/0 [1/0]\n     via 2001:DB8::1\n" + FF + OE2[: OE2.index("     via FE80::3")])
    assert routes(R1).families == (4, 6)  # a path lost in silence: the limit of section 13
    both(saved, head(2) + FF + "OE2 2001:DB8:5::/64 [110/20]\n     via FE80::2, GigabitEthernet0\n")
    assert strs(routes(R1))[-1] == "OE2 2001:db8:5::/64 via fe80::2, GigabitEthernet0"


def test_x62_folder_of_0_3_0(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(saved, "R1", "show ip route", V4)
    t = routes(R1)
    path = saved / "R1" / "show_ipv6_route.txt"
    reason = (f"there is no saved answer for 'show ipv6 route' under --replay (the file needed is {path}; save the "
              "answers again with --save-replay to see the IPv6 routes)")
    not_read(t, reason, capsys.readouterr().err)
    assert [e.command for e in device.record()] == ["show ip route"]  # not sent: no record row (D2, PF20)


def test_missing_ipv4_file_stays_todays_error(saved: Path) -> None:
    write(saved, "R1", CMD, head(1) + FF)
    with pytest.raises(RuntimeError, match=r"^Replay mode has no saved output for 'show ip route'"):
        routes(R1)  # G4, PF19


def test_unreadable_ipv6_file_is_u6(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(saved, "R1", "show ip route", V4)
    (saved / "R1" / "show_ipv6_route.txt").write_bytes(b"IPv6 Routing Table - default - 1 entries\n\xff\xfe\n")
    t = routes(R1)
    assert t.families == (4,) and t.ipv6_unread.startswith("reading 'show ipv6 route' failed: UnicodeDecodeError: ")
    assert capsys.readouterr().err == m33(t.ipv6_unread)


def test_folder_in_place_of_the_ipv6_file_is_u6(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(saved, "R1", "show ip route", V4)
    (saved / "R1" / "show_ipv6_route.txt").mkdir()  # 91.7 ruling B2: something exists there, so U6, not U8
    t = routes(R1)
    # ruling B12: the error of the system (PermissionError on Windows, IsADirectoryError elsewhere); not sent, no row
    assert re.fullmatch(r"reading 'show ipv6 route' failed: (PermissionError|IsADirectoryError): \S.*", t.ipv6_unread)
    assert "no saved output" not in t.ipv6_unread
    not_read(t, t.ipv6_unread, capsys.readouterr().err)
    assert [e.command for e in device.record()] == ["show ip route"]


def test_x66_x67_ipv4_fails_nothing_ipv6_sent(saved: Path) -> None:
    both(saved, head(1) + FF, v4="% Invalid input detected at '^' marker.\n")
    with pytest.raises(ValueError):
        routes(R1)
    assert [e.command for e in device.record()] == ["show ip route"]
    device._RECORD.clear()
    both(saved, head(1) + FF, v4=V4.replace("C        192.0.2.0/24 is directly connected, GigabitEthernet0/0/0",
                                             "C        192.0.2.0/24 is directly connected, GigabitEthernet0/0/0 junk"))
    with pytest.raises(ValueError):
        routes(R1)
    assert [e.command for e in device.record()] == ["show ip route"]


# --- fake sessions ----------------------------------------------------------------------------------------------

class Fake:
    """A transport that answers from a dict; a value that is an exception is raised. Records what was sent."""

    handed = False
    before: tuple[str, ...] = ()
    last_prompt = ""

    def __init__(self, answers: dict[str, object], closing: BaseException | None = None) -> None:
        self.answers, self.closing = answers, closing
        self.sent: list[str] = []

    def send(self, command: str, change: bool = False) -> str:
        self.sent.append(command)
        a = self.answers[command]
        if isinstance(a, BaseException):
            raise a
        return str(a)

    def close(self) -> None:
        if self.closing is not None:
            raise self.closing


def fake(monkeypatch: pytest.MonkeyPatch, answers: dict[str, object], closing: BaseException | None = None,
         keep: list[Fake] | None = None) -> RouteTable:
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    t = Fake(answers, closing)
    if keep is not None:
        keep.append(t)
    monkeypatch.setattr(routes_mod, "ssh", lambda d: Session(d, t))
    return routes(R1)


def test_g8_ipv6_last(monkeypatch: pytest.MonkeyPatch) -> None:
    kept: list[Fake] = []
    fake(monkeypatch, {"show ip route": V4, CMD: head(1) + FF}, keep=kept)
    assert kept[0].sent == ["show ip route", CMD]


def test_x63_timeout(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    t = fake(monkeypatch, {"show ip route": V4, CMD: TimeoutError("R1 did not answer in 10 s.")})
    reason = "reading 'show ipv6 route' failed: TimeoutError: R1 did not answer in 10 s"
    not_read(t, reason, capsys.readouterr().err)
    assert [(e.command, e.ok) for e in device.record()] == [("show ip route", True), (CMD, False)]


def test_x64_close_raises_after_u6(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    t = fake(monkeypatch, {"show ip route": V4, CMD: OSError("Socket is closed")}, closing=OSError("Socket is closed."))
    reason = ("reading 'show ipv6 route' failed: OSError: Socket is closed; closing the session then failed: OSError: "
              "Socket is closed")
    not_read(t, reason, capsys.readouterr().err)


def test_close_raises_after_a_whole_read(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(OSError, match="gone"):  # no IPv6 failure: close() raises as in 0.3.0
        fake(monkeypatch, {"show ip route": V4, CMD: head(1) + FF}, closing=OSError("gone"))


def test_x65_ctrl_c(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(KeyboardInterrupt):
        fake(monkeypatch, {"show ip route": V4, CMD: KeyboardInterrupt()})


def test_x72_line_ends_as_one_end_counts(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    text = "IPv6 Routing Table - default - 1 entries\r\r\nCodes: C - Connected\r\nfoo\rL   FF00::/8 [0/0]\n     via Null0, receive\n"
    t = fake(monkeypatch, {"show ip route": V4, CMD: text})
    assert t.ipv6_unread == u("U1", 3, "foo")  # 91.7 ruling B3: device._one_end, \r\r\n is one line end, a lone \r one
    capsys.readouterr()
    t = fake(monkeypatch, {"show ip route": V4, CMD: text.replace("foo\r", "")})
    assert strs(t)[-1] == FF_ROW


def test_x74_two_vrf_names_one_saved_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    monkeypatch.setattr(snapshot_mod, "_SAVED", {})
    answers: dict[str, object] = {}
    for n in ("A", "a"):
        answers[f"show ip route vrf {n}"] = V4_VRF.format(n)
        answers[f"show ipv6 route vrf {n}"] = head(1, n) + FF
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    t = Fake(answers)
    monkeypatch.setattr(routes_mod, "ssh", lambda d: Session(d, t))
    routes(R1, vrf="A")
    assert capsys.readouterr().err == ""
    routes(R1, vrf="a")
    err = capsys.readouterr().err
    for c in ("show_ip_route_vrf_a.txt", "show_ipv6_route_vrf_a.txt"):
        assert f"warning: the saved answer {tmp_path / 'R1' / c} of the vrf 'a' replaces the one of the vrf 'A'" in err
    assert err.count("\n") == 2


# --- RouteTable ------------------------------------------------------------------------------------------------

def made() -> list[Route]:
    return [Route(Net("192.0.2.0/24"), "C", None, "Gi0/0"), Route(Net("2001:db8::/32"), "S", IP("2001:db8:1::1"))]


def test_x68_by_hand() -> None:
    t = RouteTable(made())
    assert t.families is None and t.ipv6_unread == ""
    assert str(t.lookup(IP("2001:db8::5"))) == "S 2001:db8::/32 via 2001:db8:1::1"
    assert strs(t.ipv6) == ["S 2001:db8::/32 via 2001:db8:1::1"] and t.ipv6.families is None
    assert strs(t.ipv4) == ["C 192.0.2.0/24 is directly connected, Gi0/0"] and t.ipv4.families is None
    assert t.ipv4.lookup(IP("2001:db8::5")) is None  # families None answers as 0.3.0
    assert t.ipv4.ipv4 is t.ipv4


def test_x69_kept_check(saved: Path) -> None:
    write(saved, "R1", "show ip route", V4)
    t = routes(R1)
    copy = RouteTable([r for r in t if r.protocol != "S"], families=t.families, ipv6_unread=t.ipv6_unread)
    with pytest.raises(ValueError, match=r"^This table was built with families \(4,\)\. lookup\(2001:db8::1\) cannot "
                                         r"say whether an IPv6 route exists: there is no saved answer"):
        copy.lookup(IP("2001:db8::1"))
    assert RouteTable([r for r in t]).lookup(IP("2001:db8::1")) is None  # 1b-4: by hand, 0.3.0's answer
    with pytest.raises(ValueError, match="needs ipv6_unread"):
        RouteTable(list(t.ipv4), families=t.ipv4.families, ipv6_unread=t.ipv4.ipv6_unread)
    assert RouteTable(list(t.ipv4), families=(4,), ipv6_unread="IPv4 routes only").ipv6_unread == "IPv4 routes only"


def test_x70_pickled_by_0_3_0() -> None:
    t = RouteTable(made())
    old = RouteTable.__new__(RouteTable)  # what unpickling a 0.3.0 table makes: only the attributes it had
    old.__dict__.update({k: t.__dict__[k] for k in ("routes", "_index", "_lengths")})
    back = pickle.loads(pickle.dumps(old))
    assert back.families is None and back.ipv6_unread == ""
    assert str(back.lookup(IP("2001:db8::5"))) == "S 2001:db8::/32 via 2001:db8:1::1"
    assert back.lookup(IP("198.51.100.1")) is None and len(back) == 2


def test_x98_origins(saved: Path) -> None:
    with pytest.raises(ValueError) as e:
        RouteTable(made(), families=(4,))
    assert str(e.value) == ("RouteTable: families=(4,) needs ipv6_unread, the reason the IPv6 routes are not there. "
                            "Give it, or leave families out.")
    for bad in ((5,), (6, 4), [4, 6], 4, (), (4.0,), (6.0,), (4, 6.0)):  # 91.7 ruling B16: int members only
        with pytest.raises(ValueError, match=repr(bad).replace("(", r"\(").replace(")", r"\)").replace("[", r"\[")
                           .replace("]", r"\]")):
            RouteTable(made(), families=bad)  # type: ignore[arg-type]
    six = RouteTable(made()[1:], families=(6,))
    with pytest.raises(ValueError) as e:
        six.lookup(IP("192.0.2.1"))
    assert str(e.value) == ("This table was built with families (6,). lookup(192.0.2.1) cannot say whether an IPv4 "
                            "route exists.")
    with pytest.raises(ValueError) as e:  # 91.7 ruling B4: the reason is quoted only for an IPv6 question
        RouteTable(made()[1:], families=(6,), ipv6_unread="kept apart").lookup(IP("192.0.2.1"))
    assert str(e.value) == ("This table was built with families (6,). lookup(192.0.2.1) cannot say whether an IPv4 "
                            "route exists.")
    with pytest.raises(ValueError) as e:
        six.lookup_all(IP("192.0.2.1"))
    assert str(e.value).startswith("This table was built with families (6,). lookup_all(192.0.2.1) cannot say")
    both(saved, head(1) + FF)
    t = routes(R1)
    with pytest.raises(ValueError) as e:
        t.ipv4.ipv6
    assert str(e.value) == ("This table holds the IPv4 routes of R1 only (t.ipv4). Its IPv6 routes cannot be given; "
                            "use the whole table.")
    with pytest.raises(ValueError) as e:
        t.ipv6.ipv4
    assert str(e.value) == ("This table holds the IPv6 routes of R1 only (t.ipv6). Its IPv4 routes cannot be given; "
                            "use the whole table.")
    assert t.ipv4.ipv4 is t.ipv4 and t.ipv6.ipv6 is t.ipv6
    # PF75: two tables with families (4,) say what each is
    four = RouteTable(made()[:1], families=(4,), ipv6_unread="IPv4 routes only")
    with pytest.raises(ValueError) as e:
        four.lookup(IP("2001:db8::1"))
    assert str(e.value) == ("This table was built with families (4,). lookup(2001:db8::1) cannot say whether an IPv6 "
                            "route exists: IPv4 routes only.")
    with pytest.raises(ValueError, match=r"^This table holds the IPv4 routes of R1 only \(t\.ipv4\)\. lookup\("):
        t.ipv4.lookup(IP("2001:db8::1"))


def test_m19_keyed_on_families_alone() -> None:
    # G2, PF25: families decides; ipv6_unread is only quoted
    t = RouteTable(made(), families=(4, 6), ipv6_unread="text of a program")
    assert str(t.lookup(IP("2001:db8::5"))) == "S 2001:db8::/32 via 2001:db8:1::1"


def test_x73_snapshot(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for cmd, text in (("show ip route", V4), ("show cdp neighbors detail", ""),
                      ("show ip interface brief",
                       "Interface              IP-Address      OK? Method Status                Protocol\n"),
                      ("show running-config", "hostname R1\n")):
        write(saved, "R1", cmd, text)
    s = snapshot(R1)
    assert "show ipv6 route" not in [e.command for e in device.record()]  # the snapshot is IPv4 only in this half
    # changed 2026-12-14 (DESIGN.md 91.10 1f-5, 1f-10, X167): the folder has no IPv6 file, so the snapshot's IPv6
    # part is not read, with U8 as its reason (U10 is no longer given), and one M35 line
    u8 = (f"there is no saved answer for 'show ipv6 route' under --replay (the file needed is "
          f"{saved / 'R1' / 'show_ipv6_route.txt'}; save the answers again with --save-replay to see the IPv6 routes)")
    for t in (routes(s), routes(s, vrf="")):
        assert strs(t) == V4_ROWS and t.families == (4,)
        assert t.ipv6_unread == u8
        with pytest.raises(ValueError) as e:
            t.lookup(IP("2001:db8::1"))
        assert str(e.value) == (f"The routing table built from a snapshot of R1 was not read for IPv6: {u8}. "
                                "lookup(2001:db8::1) cannot say whether a route exists.")
    assert capsys.readouterr().err == (f"warning: R1: snapshot(): the IPv6 part was not read: {u8}. The snapshot holds "
                                       "the IPv4 part only.\n")


def test_junos_nh_types_keep_their_words() -> None:
    from bogolang.routes import _route  # PF79: only the reader's word makes a receive row
    for kind, said in (("Local", "is directly connected"), ("MultiRecv", "is directly connected"),
                       ("Discard", "discards the traffic"), ("Reject", "rejects the traffic"), ("Receive", "is directly")):
        r = _route(Row({"protocol": "Local", "network": "2001:db8::", "prefix_length": "64", "nexthop_type": kind,
                        "nexthop_if": "ge-0/0/0.0"}))
        assert r is not None and said in str(r)


def test_ipv4_rows_do_not_change() -> None:
    assert str(Route(Net("192.0.2.1/32"), "L", None, "Gi0/0")) == "L 192.0.2.1/32 is directly connected, Gi0/0"
    assert str(Route(Net("10.70.0.0/16"), "S", None, "Null0")) == "S 10.70.0.0/16 discards the traffic, Null0"


def test_x71_output_table_unchanged() -> None:
    import ntc_templates.parse  # type: ignore[import-untyped]
    text = head(3) + "C   2001:DB8:1::/64 [0/0]\n     via GigabitEthernet0/0.100, directly connected\n" \
        "OE2 2001:DB8:5::/64 [110/20]\n     via FE80::2, Port-channel1\n" + FF
    rows = [dict(zip(r.columns, (r[c] for c in r.columns))) for r in Output(text, CMD, R1).table()]
    assert rows == ntc_templates.parse.parse_output(platform="cisco_ios", command=CMD, data=text)
    assert rows[0]["nexthop_if"] == "GigabitEthernet0/0"  # the layout's own value (F-A16), not Bogolang's


def test_other_platforms_untouched_in_1b(saved: Path) -> None:
    # step 1g sets families on nxos, asa and junos; until then nothing IPv6 is sent there
    fw = Device(name="FW1", ip=IP("192.0.2.104"), platform="asa")
    write(saved, "FW1", "show route", V4.replace("S*    0.0.0.0/0 [1/0] via 192.0.2.1",
                                                 "S*       0.0.0.0 0.0.0.0 [1/0] via 192.0.2.1, outside")
          .replace("      192.0.2.0/24 is variably subnetted, 2 subnets, 2 masks\n", "")
          .replace("C        192.0.2.0/24 is directly connected, GigabitEthernet0/0/0",
                   "C        192.0.2.0 255.255.255.0 is directly connected, outside")
          .replace("L        192.0.2.10/32 is directly connected, GigabitEthernet0/0/0",
                   "L        192.0.2.10 255.255.255.255 is directly connected, outside"))
    routes(fw)
    assert [e.command for e in device.record()] == ["show route"]
