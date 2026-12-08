"""Snapshots and their comparison, all on saved outputs (replay). Nothing here opens a connection."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from bogolang import device
from bogolang.device import Device
from bogolang.net import IP
from bogolang.reach import Moment
from bogolang.snapshot import Snapshot, compare, load_snapshot, snapshot

CODES = """\
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area
       N1 - OSPF NSSA external type 1, N2 - OSPF NSSA external type 2
       E1 - OSPF external type 1, E2 - OSPF external type 2
       i - IS-IS, su - IS-IS summary, L1 - IS-IS level-1, L2 - IS-IS level-2
       ia - IS-IS inter area, * - candidate default, U - per-user static route
       o - ODR, P - periodic downloaded static route, H - NHRP, l - LISP
       a - application route
       + - replicated route, % - next hop override, p - overrides from PfR

Gateway of last resort is 192.0.2.1 to network 0.0.0.0

S*    0.0.0.0/0 [1/0] via 192.0.2.1
      10.0.0.0/8 is variably subnetted, 5 subnets, 3 masks
C        10.20.30.0/24 is directly connected, GigabitEthernet0/0/1
L        10.20.30.1/32 is directly connected, GigabitEthernet0/0/1
C        10.20.30.254/32 is directly connected, Loopback0
"""
TAIL = """\
      192.0.2.0/24 is variably subnetted, 2 subnets, 2 masks
C        192.0.2.0/24 is directly connected, GigabitEthernet0/0/0
L        192.0.2.10/32 is directly connected, GigabitEthernet0/0/0
"""
ROUTE_V1 = CODES + """\
O        10.40.0.0/16 [110/2] via 10.20.30.2, 3d04h, GigabitEthernet0/0/1
B        10.50.0.0/16 [20/0] via 192.0.2.1, 1w2d
""" + TAIL
ROUTE_LATER = ROUTE_V1.replace("3d04h", "3d05h").replace("1w2d", "1w3d")  # only the uptimes moved
ROUTE_V2 = CODES + """\
O        10.40.0.0/16 [110/2] via 10.20.30.2, 3d05h, GigabitEthernet0/0/1
S        10.99.0.0/16 [1/0] via 10.20.30.3
""" + TAIL

CDP_SW1 = """\
-------------------------
Device ID: LAB-SW1.example.net
Entry address(es):
  IP address: 10.20.30.2
Platform: cisco C9300-48P,  Capabilities: Switch IGMP
Interface: GigabitEthernet0/0/1,  Port ID (outgoing port): GigabitEthernet1/0/48
Holdtime : 150 sec

Version :
Cisco IOS Software [Cupertino], Catalyst L3 Switch Software (CAT9K_IOSXE), Version 17.9.4a, RELEASE SOFTWARE (fc3)
Copyright (c) 1986-2023 by Cisco Systems, Inc.

advertisement version: 2
Duplex: full
Management address(es):
  IP address: 10.20.30.2

"""
CDP_RTR2 = """\
-------------------------
Device ID: LAB-RTR2
Entry address(es):
  IP address: 192.0.2.1
Platform: cisco ISR4331/K9,  Capabilities: Router Switch IGMP
Interface: GigabitEthernet0/0/0,  Port ID (outgoing port): GigabitEthernet0/0/2
Holdtime : 172 sec

Version :
Cisco IOS Software [Amsterdam], ISR Software (X86_64_LINUX_IOSD-UNIVERSALK9-M), Version 17.3.4a, RELEASE SOFTWARE (fc3)
Copyright (c) 1986-2021 by Cisco Systems, Inc.

advertisement version: 2
Duplex: full
Management address(es):
  IP address: 192.0.2.1

"""
CDP_V1 = CDP_SW1 + CDP_RTR2 + "\nTotal cdp entries displayed : 2\n"
CDP_LATER = CDP_V1.replace("150 sec", "121 sec").replace("172 sec", "133 sec")
CDP_V2 = CDP_RTR2 + "\nTotal cdp entries displayed : 1\n"

BRIEF_V1 = """\
Interface              IP-Address      OK? Method Status                Protocol
GigabitEthernet0/0/0   192.0.2.10      YES NVRAM  up                    up
GigabitEthernet0/0/1   10.20.30.1      YES NVRAM  up                    up
GigabitEthernet0/0/2   unassigned      YES NVRAM  administratively down down
Loopback0              10.20.30.254    YES NVRAM  up                    up
"""
BRIEF_V2 = BRIEF_V1.replace("10.20.30.1      YES NVRAM  up                    up",
                            "10.20.30.1      YES NVRAM  down                  down")

RUN_V1 = """\
Building configuration...

Current configuration : 1200 bytes
!
! Last configuration change at 02:10:11 UTC Mon Nov 16 2026
!
hostname LAB-RTR1
!
interface GigabitEthernet0/0/1
 description Link to LAB-SW1
 ip address 10.20.30.1 255.255.255.0
!
ip route 0.0.0.0 0.0.0.0 192.0.2.1
end
"""
RUN_LATER = RUN_V1.replace("1200 bytes", "1201 bytes").replace("02:10:11", "05:00:00")
RUN_V2 = RUN_V1.replace("Link to LAB-SW1", "Link to LAB-SW9")

ASA_ROUTE = """\
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area
       * - candidate default, U - per-user static route, o - ODR
       P - periodic downloaded static route, + - replicated route

Gateway of last resort is 198.51.100.1 to network 0.0.0.0

S*       0.0.0.0 0.0.0.0 [1/0] via 198.51.100.1, outside
C        10.20.40.0 255.255.255.0 is directly connected, inside
L        10.20.40.1 255.255.255.255 is directly connected, inside
S        10.60.0.0 255.255.0.0 [1/0] via 10.20.40.2, inside
C        198.51.100.0 255.255.255.0 is directly connected, outside
L        198.51.100.10 255.255.255.255 is directly connected, outside
"""
ASA_BRIEF = """\
Interface                  IP-Address      OK? Method Status                Protocol
GigabitEthernet0/0         198.51.100.10   YES CONFIG up                    up
GigabitEthernet0/1         10.20.40.1      YES CONFIG up                    up
GigabitEthernet0/2         unassigned      YES unset  administratively down down
Management0/0              unassigned      YES unset  down                  down
"""
ASA_RUN = """\
: Saved
:
ASA Version 9.16(4)
!
hostname LAB-FW1
!
interface GigabitEthernet0/0
 nameif outside
 security-level 0
 ip address 198.51.100.10 255.255.255.0
!
route inside 10.60.0.0 255.255.0.0 10.20.40.2 1
: end
"""

R1 = Device(name="R1", ip=IP("10.20.30.101"), platform="iosxe")
FW1 = Device(name="FW1", ip=IP("10.20.40.1"), platform="asa")


def _write(folder: Path, name: str, command: str, text: str) -> None:
    d = folder / name
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{device._slug(command)}.txt").write_text(text, encoding="utf-8")


def _ios(folder: Path, name: str = "R1", route: str = ROUTE_V1, cdp: str = CDP_V1, brief: str = BRIEF_V1,
         run: str = RUN_V1) -> Path:
    for cmd, text in (("show ip route", route), ("show cdp neighbors detail", cdp),
                      ("show ip interface brief", brief), ("show running-config", run)):
        _write(folder, name, cmd, text)
    return folder


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = _ios(tmp_path / "before")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return folder


def _after(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **outputs: str) -> Snapshot:
    """A second snapshot of R1, read from its own replay folder an hour later."""
    monkeypatch.setenv("BOGO_REPLAY", str(_ios(tmp_path / "after", **outputs)))
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T04:00:00+01:00")
    return snapshot(R1)


# --- taking and saving -----------------------------------------------------------------------

def test_snapshot_ios(replay: Path) -> None:
    s = snapshot(R1)
    assert (s.device, s.platform) == ("R1", "iosxe")
    assert isinstance(s.taken, Moment) and (s.taken.utc.date, s.taken.utc.clock) == ("2026-11-16", "02:00")
    assert len(s.routes) == 8 and len(s.neighbors) == 2 and len(s.interfaces) == 4
    assert s.routes[4].network == "10.40.0.0" and s.routes[4].nexthop_if == "GigabitEthernet0/0/1"
    assert s.neighbors[0].neighbor_name == "LAB-SW1.example.net"
    assert s.config.text == RUN_V1 and s.config.device is R1 and s.config.taken == "2026-11-16T02:00:00+00:00"
    assert [e.command for e in device.record()] == [
        "show ip route", "show cdp neighbors detail", "show ip interface brief", "show running-config"]
    assert repr(s).startswith("Snapshot(R1, iosxe, taken ") and "8 routes, 2 neighbours, 4 interfaces" in repr(s)


def test_snapshot_asa(replay: Path) -> None:
    _write(replay, "FW1", "show route", ASA_ROUTE)
    _write(replay, "FW1", "show interface ip brief", ASA_BRIEF)
    _write(replay, "FW1", "show running-config", ASA_RUN)
    s = snapshot(FW1)
    assert s.neighbors == [] and len(s.routes) == 6 and len(s.interfaces) == 4
    assert s.routes[3].nexthopip == "10.20.40.2" and "hostname LAB-FW1" in s.config.lines
    assert not any("cdp" in e.command for e in device.record())


def test_snapshot_unsupported(replay: Path) -> None:
    with pytest.raises(ValueError, match=r"platform 'netmiko:hp_procurve' \(N1\). Supported platforms: ios, iosxe, asa, aireos, nxos, junos\."):
        snapshot(Device(name="N1", ip=IP("10.20.30.5"), platform="netmiko:hp_procurve"))
    assert device.record() == []


def test_save_and_load(replay: Path, tmp_path: Path) -> None:
    s = snapshot(R1)
    f = tmp_path / "r1.json"
    s.save(str(f))
    assert json.loads(f.read_text(encoding="utf-8"))["device"] == "R1"
    back = load_snapshot(str(f))
    assert back == s and back is not s
    assert back.taken == s.taken and back.config.text == s.config.text and back.config.device.ip == R1.ip
    assert [r.columns for r in back.routes] == [r.columns for r in s.routes]
    assert not compare(s, back)


@pytest.mark.parametrize("text, words", [
    ("{not json", ["not valid JSON"]),
    ("[1, 2]", ["not a snapshot file"]),
    ('{"format": "something else"}', ["not a snapshot file"]),
    ('{"format": "bogolang snapshot", "version": 7}', ["version 7"]),
    ('{"format": "bogolang snapshot", "version": 1, "device": "R1"}', ["damaged", "'ip'"]),
])
def test_load_damaged(tmp_path: Path, text: str, words: list[str]) -> None:
    f = tmp_path / "bad.json"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError) as e:
        load_snapshot(str(f))
    for w in [str(f), *words]:
        assert w in str(e.value)


def test_load_damaged_rows(replay: Path, tmp_path: Path) -> None:
    f = tmp_path / "r1.json"
    snapshot(R1).save(str(f))
    j = json.loads(f.read_text(encoding="utf-8"))
    j["routes"] = "lost"
    f.write_text(json.dumps(j), encoding="utf-8")
    with pytest.raises(ValueError, match="damaged snapshot file: 'routes' is missing or is not a list"):
        load_snapshot(str(f))


# --- compare ---------------------------------------------------------------------------------

def test_compare_no_change(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = snapshot(R1)
    after = _after(tmp_path, monkeypatch, route=ROUTE_LATER, cdp=CDP_LATER, run=RUN_LATER)
    assert after.routes[4].uptime == "3d05h"  # the uptime did move, and it is ignored
    d = compare(before, after)
    assert not d and str(d) == "No difference."
    assert d.routes_added == d.routes_removed == d.neighbors_removed == d.interfaces_changed == []


def test_compare_routes(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = compare(snapshot(R1), _after(tmp_path, monkeypatch, route=ROUTE_V2))
    assert d
    assert [(r.protocol, r.network, r.nexthop_ip) for r in d.routes_added] == [("S", "10.99.0.0", "10.20.30.3")]
    assert [(r.protocol, r.network) for r in d.routes_removed] == [("B", "10.50.0.0")]
    assert not d.neighbors_added and not d.interfaces_changed and not d.config


def test_compare_neighbor_lost(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = compare(snapshot(R1), _after(tmp_path, monkeypatch, cdp=CDP_V2))
    assert [r.neighbor_name for r in d.neighbors_removed] == ["LAB-SW1.example.net"]
    assert d.neighbors_added == [] and d.routes_added == []


def test_compare_interface_down(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = compare(snapshot(R1), _after(tmp_path, monkeypatch, brief=BRIEF_V2))
    assert len(d.interfaces_changed) == 1
    was, now = d.interfaces_changed[0]
    assert was.interface == now.interface == "GigabitEthernet0/0/1"
    assert (was.status, now.status, now.proto) == ("up", "down", "down")
    assert d.interfaces_added == d.interfaces_removed == []


def test_compare_config_line(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = compare(snapshot(R1), _after(tmp_path, monkeypatch, run=RUN_V2))
    assert d and d.config.removed == ["interface GigabitEthernet0/0/1 / description Link to LAB-SW1"]
    assert d.config.added == ["interface GigabitEthernet0/0/1 / description Link to LAB-SW9"]


def test_compare_two_devices(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r1 = snapshot(R1)
    _ios(replay, name="R2")
    r2 = snapshot(Device(name="R2", ip=IP("10.20.30.102"), platform="ios"))
    with pytest.raises(ValueError, match="two devices, R1 and R2"):
        compare(r1, r2)


def test_report_text(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = compare(snapshot(R1), _after(tmp_path, monkeypatch, route=ROUTE_V2, cdp=CDP_V2, brief=BRIEF_V2, run=RUN_V2))
    assert str(d) == (
        "Routes\n"
        "  + S 10.99.0.0/16 via 10.20.30.3\n"
        "  - B 10.50.0.0/16 via 192.0.2.1\n"
        "Neighbours\n"
        "  - LAB-SW1.example.net on GigabitEthernet0/0/1, its port GigabitEthernet1/0/48\n"
        "Interfaces\n"
        "  ~ GigabitEthernet0/0/1: 10.20.30.1 up/up, now 10.20.30.1 down/down\n"
        "Configuration\n"
        "  - interface GigabitEthernet0/0/1 / description Link to LAB-SW1\n"
        "  + interface GigabitEthernet0/0/1 / description Link to LAB-SW9")
    assert chr(0x2014) not in str(d)  # no em dash


def test_report_asa_route(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for folder, route in ((replay, ASA_ROUTE), (tmp_path / "fw_after", ASA_ROUTE.replace("10.60.0.0", "10.61.0.0"))):
        _write(folder, "FW1", "show route", route)
        _write(folder, "FW1", "show interface ip brief", ASA_BRIEF)
        _write(folder, "FW1", "show running-config", ASA_RUN)
    before = snapshot(FW1)
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "fw_after"))
    d = compare(before, snapshot(FW1))
    assert str(d) == "Routes\n  + S 10.61.0.0/16 via 10.20.40.2, inside\n  - S 10.60.0.0/16 via 10.20.40.2, inside"


def test_a_whole_program_with_snapshot_and_snmp(replay: Path, tmp_path: Path) -> None:
    from conftest import build_and_run, in_main

    (replay / "R1" / "snmp.txt").write_text("1.3.6.1.2.1.1.5.0\ttext\tR1\n1.3.6.1.2.1.2.2.1.5.1\tgauge\t1000000000\n",
                                             encoding="utf-8")
    saved = (tmp_path / "before.json").as_posix()
    p = build_and_run(tmp_path, {"main.bogo": in_main(f"""\
        d = Device(name="R1", ip=10.20.30.1, platform="ios")
        before = snapshot(d)
        before.save("{saved}")
        print(compare(load_snapshot("{saved}"), snapshot(d)))
        print(snmp_get(d, "1.3.6.1.2.1.1.5.0").text)
        for v in snmp_walk(d, "1.3.6.1.2.1.2.2.1.5"):
            print(v.oid, v.number + 1)
        """)})
    assert p.returncode == 0, p.stderr
    assert p.stdout.splitlines() == ["No difference.", "R1", "1.3.6.1.2.1.2.2.1.5.1 1000000001"]
