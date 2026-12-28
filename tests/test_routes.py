"""Route lookup (DESIGN.md 21.4) on saved outputs (replay). Nothing here opens a connection."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from bogolang import device
from bogolang.device import Device, Row
from bogolang.net import IP, Net
from bogolang.routes import Route, RouteTable, routes
from bogolang.snapshot import snapshot

IOS = """\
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
      10.0.0.0/8 is variably subnetted, 9 subnets, 4 masks
C        10.20.30.0/24 is directly connected, GigabitEthernet0/0/1
L        10.20.30.1/32 is directly connected, GigabitEthernet0/0/1
O        10.20.40.0/24 [110/2] via 10.20.30.2, 3d04h, GigabitEthernet0/0/1
O IA     10.20.0.0/16 [110/20] via 10.20.30.2, 3d04h, GigabitEthernet0/0/1
D EX     10.20.40.128/25 [170/3072] via 10.20.30.3, 00:12:01, GigabitEthernet0/0/1
O        10.80.0.0/16 [110/3] via 10.20.30.2, 00:01:02, GigabitEthernet0/0/1
                      [110/3] via 10.20.30.3, 00:01:02, GigabitEthernet0/0/1
S        10.70.0.0/16 is directly connected, Null0
B        10.50.0.0/16 [20/0] via 192.0.2.1, 1w2d
      192.0.2.0/24 is variably subnetted, 2 subnets, 2 masks
C        192.0.2.0/24 is directly connected, GigabitEthernet0/0/0
L        192.0.2.10/32 is directly connected, GigabitEthernet0/0/0
"""
IOS_VRF = """\
Routing Table: BLUE
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area

Gateway of last resort is not set

      10.0.0.0/8 is variably subnetted, 3 subnets, 2 masks
C        10.30.1.0/24 is directly connected, GigabitEthernet0/0/2.10
L        10.30.1.1/32 is directly connected, GigabitEthernet0/0/2.10
S        10.31.0.0/16 [1/0] via 10.30.1.2
"""
ASA = """\
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area
       * - candidate default, U - per-user static route, o - ODR
       P - periodic downloaded static route, + - replicated route

Gateway of last resort is 198.51.100.1 to network 0.0.0.0

S*       0.0.0.0 0.0.0.0 [1/0] via 198.51.100.1, outside
C        10.20.40.0 255.255.255.0 is directly connected, inside
L        10.20.40.1 255.255.255.255 is directly connected, inside
S        10.60.0.0 255.255.0.0 [1/0] via 10.20.40.2, inside
                               [1/0] via 10.20.40.3, inside
S        10.90.0.0 255.255.0.0 is directly connected, outside
O IA     10.95.0.0 255.255.0.0 [110/20] via 10.20.40.5, 1d02h, inside
"""
R1 = Device(name="R1", ip=IP("10.20.30.101"), platform="iosxe")
R2 = Device(name="R2", ip=IP("10.20.30.102"), platform="ios")
FW1 = Device(name="FW1", ip=IP("10.20.40.1"), platform="asa")


def _write(folder: Path, name: str, command: str, text: str) -> None:
    d = folder / name
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{device._slug(command)}.txt").write_text(text, encoding="utf-8")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _write(tmp_path, "R1", "show ip route", IOS)
    _write(tmp_path, "R1", "show ip route vrf BLUE", IOS_VRF)
    _write(tmp_path, "R2", "show ip route", IOS)
    _write(tmp_path, "FW1", "show route", ASA)
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-17T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return tmp_path


def _hop(t: RouteTable, ip: str) -> str:
    r = t.lookup(IP(ip))
    return str(r) if r else "none"


def test_ios_table(replay: Path) -> None:
    t = routes(R1)
    assert len(t) == 12 and repr(t) == "RouteTable(12 routes)" and list(t) == t.routes
    assert [e.command for e in device.record()] == ["show ip route"]
    assert device.record()[0].device == "R1" and device.record()[0].ok
    default = t.routes[0]
    assert (default.net, default.protocol, default.next_hop, default.interface, default.distance, default.metric) == (
        Net("0.0.0.0/0"), "S", IP("192.0.2.1"), "", 1, 0)
    connected, local = t.routes[1], t.routes[2]
    assert (connected.protocol, connected.next_hop, connected.interface, connected.distance, connected.metric) == (
        "C", None, "GigabitEthernet0/0/1", 0, 0)
    assert (local.protocol, local.net) == ("L", Net("10.20.30.1/32"))
    assert str(t.routes[3]) == "O 10.20.40.0/24 via 10.20.30.2, GigabitEthernet0/0/1"
    assert (t.routes[3].distance, t.routes[3].metric) == (110, 2)
    assert t.routes[4].protocol == "O IA" and t.routes[5].protocol == "D EX" and t.routes[5].metric == 3072
    null = t.routes[8]
    assert (null.protocol, null.net, null.next_hop, null.interface, null.distance) == (
        "S", Net("10.70.0.0/16"), None, "Null0", 1)
    assert repr(null) == "S 10.70.0.0/16 discards the traffic, Null0"  # as on Junos (DESIGN.md 81.6)
    assert str(t.routes[9]) == "B 10.50.0.0/16 via 192.0.2.1"


def test_longest_match(replay: Path) -> None:
    t = routes(R1)
    assert _hop(t, "10.20.40.200") == "D EX 10.20.40.128/25 via 10.20.30.3, GigabitEthernet0/0/1"
    assert _hop(t, "10.20.40.5") == "O 10.20.40.0/24 via 10.20.30.2, GigabitEthernet0/0/1"
    assert _hop(t, "10.20.99.1") == "O IA 10.20.0.0/16 via 10.20.30.2, GigabitEthernet0/0/1"
    assert _hop(t, "10.20.30.1").startswith("L 10.20.30.1/32")
    assert _hop(t, "10.70.1.1") == "S 10.70.0.0/16 discards the traffic, Null0"
    assert _hop(t, "203.0.113.9") == "S 0.0.0.0/0 via 192.0.2.1"  # the default matches everything
    # DESIGN.md 91.2 section 10, item 4: an IPv6 lookup on a table not read for IPv6 is an error (it was None)
    with pytest.raises(ValueError, match=r"^The routing table of R1 was not read for IPv6: .* lookup\(2001:db8::1\) "):
        t.lookup(IP("2001:db8::1"))
    with pytest.raises(ValueError, match=r"^The routing table of R1 was not read for IPv6: .* lookup_all\(2001:db8::1\) "):
        t.lookup_all(IP("2001:db8::1"))


def test_equal_cost(replay: Path) -> None:
    t = routes(R1)
    both = t.lookup_all(IP("10.80.5.5"))
    assert [str(r.next_hop) for r in both] == ["10.20.30.2", "10.20.30.3"]
    assert t.lookup(IP("10.80.5.5")) is both[0]
    assert len(t.lookup_all(IP("10.20.40.5"))) == 1


def test_no_default_no_match(replay: Path) -> None:
    t = routes(R1, vrf="BLUE")
    assert len(t) == 3 and [e.command for e in device.record()] == ["show ip route vrf BLUE"]
    assert t.lookup(IP("10.31.2.3")) is not None and str(t.lookup(IP("10.31.2.3"))) == "S 10.31.0.0/16 via 10.30.1.2"
    assert t.lookup(IP("203.0.113.9")) is None and t.lookup_all(IP("203.0.113.9")) == []


def test_no_recursion(replay: Path) -> None:
    # 10.50.0.0/16 is via 192.0.2.1: the lookup gives that line, not the connected route under it
    r = routes(R1).lookup(IP("10.50.1.1"))
    assert r is not None and r.protocol == "B" and r.interface == ""


def test_asa(replay: Path) -> None:
    t = routes(FW1)
    assert len(t) == 7 and [e.command for e in device.record()] == ["show route"]
    assert str(t.routes[0]) == "S 0.0.0.0/0 via 198.51.100.1, outside"
    assert (t.routes[2].net, t.routes[2].protocol) == (Net("10.20.40.1/32"), "L")
    assert [str(r.next_hop) for r in t.lookup_all(IP("10.60.1.1"))] == ["10.20.40.2", "10.20.40.3"]
    out = t.lookup(IP("10.90.0.1"))
    assert out is not None and (out.next_hop, out.interface, out.distance) == (None, "outside", 1)
    assert t.routes[-1].protocol == "O IA" and (t.routes[-1].distance, t.routes[-1].metric) == (110, 20)


def test_asa_vrf_refused(replay: Path) -> None:
    with pytest.raises(ValueError, match="ASA"):
        routes(FW1, vrf="BLUE")
    assert device.record() == []


def test_unsupported_platform(replay: Path) -> None:
    with pytest.raises(ValueError, match=r"platform 'aireos' \(N1\). Supported platforms: ios, iosxe, asa, nxos, junos\."):
        routes(Device(name="N1", ip=IP("10.20.30.5"), platform="aireos"))
    with pytest.raises(ValueError, match="not a vrf name"):
        routes(R1, vrf="BLUE\nshow run")
    assert device.record() == []


def test_ios_platform(replay: Path) -> None:
    assert len(routes(R2)) == 12 and device.record()[0].device == "R2"


def test_from_snapshot(replay: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for cmd, text in (("show cdp neighbors detail", ""),
                      ("show ip interface brief",
                       "Interface              IP-Address      OK? Method Status                Protocol\n"),
                      ("show running-config", "hostname R1\n")):
        _write(replay, "R1", cmd, text)
    s = snapshot(R1)
    monkeypatch.setattr(device, "_RECORD", [])
    t = routes(s)
    assert device.record() == []  # no device contacted
    assert len(t) == 12 and _hop(t, "10.20.40.200").startswith("D EX 10.20.40.128/25")
    with pytest.raises(ValueError, match="holds no route of the vrf 'BLUE'. It holds the main table only"):
        routes(s, vrf="BLUE")  # a snapshot keeps the global table only: said, not an empty table (DESIGN.md 64.3)


def test_snapshot_rows_vrf_and_asa() -> None:
    from bogolang.reach import Moment
    from bogolang.snapshot import Snapshot
    from bogolang.device import Config
    from datetime import datetime, timezone
    rows = [Row({"vrf": "BLUE", "protocol": "S", "type": "", "network": "10.31.0.0", "prefix_length": "16",
                 "distance": "1", "metric": "0", "nexthop_ip": "10.30.1.2", "nexthop_if": ""}),
            Row({"vrf": "", "protocol": "C", "type": "", "network": "10.30.1.0", "prefix_length": "24",
                 "distance": "", "metric": "", "nexthop_ip": "", "nexthop_if": "Gi0/0/2"}),
            Row({"protocol": "S", "type": "", "network": "10.60.0.0", "netmask": "255.255.0.0",
                 "distance": "1", "metric": "0", "nexthopip": "10.20.40.2", "nexthopif": "inside"}),
            Row({"vrf": "", "protocol": "S", "network": "10.31.0.1", "prefix_length": "16"}),  # host bits: skipped
            Row({"vrf": "", "protocol": "S", "network": "", "prefix_length": ""})]  # no network: skipped
    s = Snapshot("R1", "iosxe", Moment(datetime(2026, 11, 17, tzinfo=timezone.utc)), rows, [], [],
                 Config(R1, "", ""))
    assert len(routes(s)) == 3
    blue = routes(s, vrf="BLUE")
    assert [str(r) for r in blue] == ["S 10.31.0.0/16 via 10.30.1.2"]
    asa = routes(s).routes[2]
    assert (asa.net, asa.interface, asa.next_hop) == (Net("10.60.0.0/16"), "inside", IP("10.20.40.2"))


def test_bad_row_skipped(replay: Path) -> None:
    # DESIGN.md 90.61 C7: a row that makes no route is refused (it was left out in silence up to 0.2.0)
    _write(replay, "R1", "show ip route", IOS.replace("O        10.20.40.0/24", "O        10.20.40.7/24"))
    with pytest.raises(ValueError, match=r"^R1 answered 'show ip route' with a route whose network Bogolang cannot "
                                         r"read as a subnet, line 17: 'O        10\.20\.40\.7/24 "):
        routes(R1)


def test_speed() -> None:
    hop = IP("10.0.0.1")
    many = [Route(Net(f"10.{i >> 8 & 255}.{i & 255}.0/24"), "O", hop, "Gi0/0/1", 110, i) for i in range(50_000)]
    many += [Route(Net(f"172.{16 + (i >> 16 & 15)}.{i >> 8 & 255}.{i & 255}/32"), "B", hop, "", 20, 0)
             for i in range(50_000)]
    start = time.perf_counter()
    t = RouteTable(many + [Route(Net("0.0.0.0/0"), "S", hop, "", 1, 0)])
    for i in range(1_000):
        r = t.lookup(IP(f"10.{i % 190}.{i % 250}.9"))
        assert r is not None and r.net.prefix == 24
    elapsed = time.perf_counter() - start
    assert len(t) == 100_001 and elapsed < 2.0, elapsed
