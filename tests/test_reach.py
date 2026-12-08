"""Reach and lookup commands. Live tests touch only 127.0.0.1 and localhost."""
from __future__ import annotations

import json
import socket
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

from bogolang import device, icmp, reach
from bogolang.net import IP, MAC, Net
from bogolang.reach import Moment, _parse_ping, _parse_trace, now, ping, resolve, scan, tcping, vendor
from bogolang.units import Duration



def answered(ips: list[IP], count: int, *rest: object) -> dict[IP, list[icmp.Probe]]:
    """A stand-in for Bogolang's own probes: every address answers, in 1, 3, 2, 2 ... milliseconds."""
    ms = [1.0, 3.0, 2.0, 2.0]
    return {ip: [icmp.Probe("reply", str(ip), ms[i % 4]) for i in range(count)] for ip in ips}


def silent(ips: list[IP], count: int, *rest: object) -> dict[IP, list[icmp.Probe]]:
    """A stand-in: nothing answers."""
    return {ip: [icmp.Probe("timeout")] * count for ip in ips}


def contacted(*a: object, **k: object) -> None:
    raise AssertionError("contacted")


WIN_EN = """
Pinging 192.0.2.10 with 32 bytes of data:
Reply from 192.0.2.10: bytes=32 time=2ms TTL=254
Reply from 192.0.2.10: bytes=32 time=1ms TTL=254
Reply from 192.0.2.10: bytes=32 time=3ms TTL=254
Reply from 192.0.2.10: bytes=32 time=2ms TTL=254

Ping statistics for 192.0.2.10:
    Packets: Sent = 4, Received = 4, Lost = 0 (0% loss),
Approximate round trip times in milli-seconds:
    Minimum = 1ms, Maximum = 3ms, Average = 2ms
"""

WIN_FR = """
Envoi d'une requête 'Ping'  198.51.100.7 avec 32 octets de données :
Réponse de 198.51.100.7 : octets=32 temps=12 ms TTL=60
Délai d'attente de la demande dépassé.
Réponse de 198.51.100.7 : octets=32 temps=14 ms TTL=60
Réponse de 198.51.100.7 : octets=32 temps=10 ms TTL=60

Statistiques Ping pour 198.51.100.7:
    Paquets : envoyés = 4, reçus = 3, perdus = 1 (perte 25%),
Durée approximative des boucles en millisecondes :
    Minimum = 10ms, Maximum = 14ms, Moyenne = 12ms
"""

WIN_LT1 = """
Pinging 10.20.30.1 with 32 bytes of data:
Reply from 10.20.30.1: bytes=32 time<1ms TTL=255
Reply from 10.20.30.1: bytes=32 time<1ms TTL=255

Ping statistics for 10.20.30.1:
    Packets: Sent = 2, Received = 2, Lost = 0 (0% loss),
Approximate round trip times in milli-seconds:
    Minimum = <1ms, Maximum = <1ms, Average = <1ms
"""

WIN_LOST = """
Pinging 203.0.113.9 with 32 bytes of data:
Request timed out.
Request timed out.
Request timed out.
Request timed out.

Ping statistics for 203.0.113.9:
    Packets: Sent = 4, Received = 0, Lost = 4 (100% loss),
"""

LINUX = """
PING 192.0.2.10 (192.0.2.10) 56(84) bytes of data.
64 bytes from 192.0.2.10: icmp_seq=1 ttl=254 time=1.21 ms
64 bytes from 192.0.2.10: icmp_seq=2 ttl=254 time=1.87 ms
64 bytes from 192.0.2.10: icmp_seq=4 ttl=254 time=0.98 ms

--- 192.0.2.10 ping statistics ---
4 packets transmitted, 3 received, 25% packet loss, time 3004ms
rtt min/avg/max/mdev = 0.982/1.353/1.870/0.374 ms
"""

LINUX_LOST = """
PING 203.0.113.9 (203.0.113.9) 56(84) bytes of data.

--- 203.0.113.9 ping statistics ---
4 packets transmitted, 0 received, 100% packet loss, time 3060ms
"""

TRACERT = """
Tracing route to 203.0.113.5 over a maximum of 30 hops

  1    <1 ms    <1 ms    <1 ms  10.20.30.1
  2     *        *        *     Request timed out.
  3     9 ms     8 ms    11 ms  198.51.100.1
  4    12 ms    12 ms    13 ms  203.0.113.5

Trace complete.
"""

TRACEROUTE = """
traceroute to 203.0.113.5 (203.0.113.5), 30 hops max, 60 byte packets
 1  10.20.30.1  0.512 ms  0.480 ms  0.455 ms
 2  * * *
 3  198.51.100.1  8.902 ms  9.110 ms 198.51.100.2  9.330 ms
 4  203.0.113.5  12.400 ms  12.380 ms  12.390 ms
"""


def ms(x: float) -> Duration:
    return Duration(x, "ms")


def test_ping_windows_english() -> None:
    r = _parse_ping(WIN_EN, 4)
    assert (r.sent, r.received, r.loss.value) == (4, 4, 0)
    assert (r.min, r.avg, r.max) == (ms(1), ms(2), ms(3))
    assert r.ok and bool(r)
    # the time of each answer is read from its line, so the jitter is known too (DESIGN.md 59.9)
    assert [d.to("ms") for d in r.times] == [2, 1, 3, 2]
    assert str(r) == "4 sent, 4 received, 0% loss, min/avg/max 1ms/2ms/3ms, jitter 1.333ms"


def test_ping_windows_french() -> None:
    r = _parse_ping(WIN_FR, 4)
    assert (r.sent, r.received, r.loss.value) == (4, 3, 25)
    assert (r.min, r.avg, r.max) == (ms(10), ms(12), ms(14))


def test_ping_windows_below_1ms() -> None:
    r = _parse_ping(WIN_LT1, 2)
    assert r.ok and r.loss.value == 0
    assert r.avg == ms(0)


def test_ping_windows_total_loss() -> None:
    r = _parse_ping(WIN_LOST, 4)
    assert (r.sent, r.received, r.loss.value) == (4, 0, 100)
    assert r.min is None and r.avg is None and r.max is None
    assert not r


def test_ping_linux() -> None:
    r = _parse_ping(LINUX, 4)
    assert (r.sent, r.received, r.loss.value) == (4, 3, 25)
    assert (r.min, r.avg, r.max) == (ms(0.982), ms(1.353), ms(1.870))


def test_ping_linux_total_loss() -> None:
    r = _parse_ping(LINUX_LOST, 4)
    assert not r.ok and r.loss.value == 100 and r.avg is None


def test_ping_no_output() -> None:
    assert not _parse_ping("", 3).ok


@pytest.mark.parametrize("text", [TRACERT, TRACEROUTE])
def test_trace_parse(text: str) -> None:
    hops = _parse_trace(text)
    assert [h.number for h in hops] == [1, 2, 3, 4]
    assert hops[0].ip == IP("10.20.30.1")
    assert hops[1].ip is None and hops[1].rtt is None
    assert hops[2].ip == IP("198.51.100.1")
    assert hops[3].ip == IP("203.0.113.5")
    assert hops[3].rtt is not None and hops[3].rtt > ms(10)


# ---------------------------------------------------------------- live, loopback only

def test_ping_loopback() -> None:
    r = ping("127.0.0.1", count=2)
    assert r.ok and r.loss.value == 0, str(r)


@pytest.fixture
def listener() -> Iterator[socket.socket]:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(8)
    yield s
    s.close()


def test_tcping_open_and_closed(listener: socket.socket) -> None:
    port = listener.getsockname()[1]
    assert tcping(IP("127.0.0.1"), port)
    spare = socket.socket()
    spare.bind(("127.0.0.1", 0))
    closed = spare.getsockname()[1]
    spare.close()
    assert not tcping(IP("127.0.0.1"), closed, Duration(1, "s"))


def test_tcping_bad_port() -> None:
    with pytest.raises(ValueError, match="1 to 65535"):
        tcping(IP("127.0.0.1"), 70000)


def test_tcping_bad_timeout_is_refused_before_anything() -> None:
    # as ping does: a timeout of zero or less is a mistake of the program, and no line is written
    before = len(device.record())
    for t in (Duration(0, "s"), Duration(-1, "s")):
        with pytest.raises(ValueError, match="timeout must be more than zero, got"):
            tcping(IP("127.0.0.1"), 22, t)
    assert len(device.record()) == before


def test_scan_loopback(listener: socket.socket) -> None:
    port = listener.getsockname()[1]
    assert IP("127.0.0.1") in scan(Net("127.0.0.0/30"), port=port)


def test_resolve_localhost() -> None:
    found = resolve("localhost")
    assert any(ip.to_python().is_loopback for ip in found)


def test_unknown_name(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*a: object) -> object:
        raise socket.gaierror("no such name")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    assert resolve("nothing.example") == []
    with pytest.raises(ValueError, match="does not resolve"):
        ping("nothing.example")


def test_scan_large(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="allow_large"):
        scan(Net("10.20.0.0/16"))
    monkeypatch.setattr(reach, "_answering", lambda hosts, port: [ip for ip in hosts if ip == IP("10.20.5.6")])
    assert scan(Net("10.20.0.0/16"), allow_large=True) == [IP("10.20.5.6")]


# ---------------------------------------------------------------- vendor

def test_vendor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = tmp_path / "oui.tsv"
    f.write_text("001a2b\tExample Networks\n00-1B-2C\tSample Radio\n", encoding="utf-8")
    monkeypatch.setattr(reach, "OUI_FILE", f)
    assert vendor(MAC("00:1a:2b:3c:4d:5e")) == "Example Networks"
    assert vendor(MAC("001b.2c00.0001")) == "Sample Radio"
    assert vendor(MAC("ff:ff:ff:00:00:00")) == ""
    monkeypatch.setattr(reach, "OUI_FILE", tmp_path / "missing.tsv")
    with pytest.raises(RuntimeError, match="not installed"):
        vendor(MAC("00:1a:2b:3c:4d:5e"))


# ---------------------------------------------------------------- now

def test_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T18:40:05+01:00")
    t = now("WAT")
    assert str(t) == "2026-11-16 18:40:05 WAT"
    assert (t.hour, t.minute, t.date, t.clock) == (18, 40, "2026-11-16", "18:40")
    u = now("UTC")
    assert str(u) == "2026-11-16 17:40:05 UTC"
    assert t == u and t.utc == u and u.in_zone("WAT") == t
    later = t + Duration(90, "min")
    assert later.clock == "20:10" and later > t and t < later
    assert later - t == Duration(90, "min")
    assert later - Duration(90, "min") == t
    assert t.to_python().utcoffset() is not None
    assert isinstance(now(), Moment)


def test_now_full_zone_name(monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo("Asia/Kolkata")
    except Exception:
        pytest.skip("no time zone database on this machine")
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T18:40:05+01:00")
    assert str(now("Africa/Douala")) == "2026-11-16 18:40:05 WAT"
    assert str(now("Asia/Kolkata")) == "2026-11-16 23:10:05 IST"
    assert str(now("Asia/Dubai")) == "2026-11-16 21:40:05 +04:00"


# ---------------------------------------------------------------- types

def test_types(tmp_path: Path) -> None:
    from mypy import api

    head = "from bogolang.net import IP\nfrom bogolang.reach import ping, resolve, scan, tcping\n"
    wrong = [
        'tcping("h", "22")',
        "ping(5)",
        'scan(IP("10.20.30.1"))',
        'x: str = resolve("name")',
        'y: list[IP] = resolve(IP("10.20.30.1"))',
    ]
    right = textwrap.dedent("""\
        class Box:
            @property
            def ip(self) -> IP:
                return IP("10.20.30.1")
        a: list[IP] = resolve("name")
        b: str = resolve(IP("10.20.30.1"))
        def f() -> None:
            ping(Box())
        """)

    def check(name: str, body: str) -> str:
        f = tmp_path / name
        f.write_text(head + body, encoding="utf-8")
        return api.run(["--strict", "--no-error-summary", "--cache-dir", str(tmp_path / "c"), str(f)])[0]

    out = check("wrong.py", "\n".join(wrong) + "\n")
    for line in range(3, 3 + len(wrong)):
        assert f"wrong.py:{line}: error" in out, out
    assert check("right.py", right) == ""


def test_the_shipped_vendor_list_knows_a_cisco_address() -> None:
    assert "Cisco" in reach.vendor(MAC("e8:0a:b9:00:00:01"))


# ---------------------------------------------------------------- saved answers (DESIGN.md 42)

@pytest.fixture
def saving(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    return tmp_path


def _replay(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """From here on, any contact is a failure of the test."""
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    _replay_only(folder, monkeypatch)


def _replay_only(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(folder))

    def no(*a: object, **k: object) -> None:
        raise AssertionError("a replay contacted the network")

    for name in ("_run", "_opens", "_ping_text", "_probe_many", "_trace_probes"):
        monkeypatch.setattr(reach, name, no)
    for name in ("getaddrinfo", "gethostbyaddr", "create_connection"):
        monkeypatch.setattr(socket, name, no)


def test_ping_saved_then_replayed(saving: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reach, "_probe_many", answered)
    live = ping(IP("192.0.2.10"), count=4)
    assert str(live) == "4 sent, 4 received, 0% loss, min/avg/max 1ms/2ms/3ms, jitter 1ms"
    saved = json.loads((saving / "reach" / "ping_192.0.2.10.txt").read_text(encoding="utf-8"))
    assert saved == {"sent": 4, "times_ms": [1.0, 3.0, 2.0, 2.0], "reason": ""}  # the numbers, not a text (58.5)
    _replay(saving, monkeypatch)
    again = ping(IP("192.0.2.10"), count=4)
    assert str(again) == str(live) and again.ok and again.host == IP("192.0.2.10")
    assert [d.to("ms") for d in again.times] == [1.0, 3.0, 2.0, 2.0]
    assert ping("192.0.2.10", count=4).ok  # an address as text needs no lookup


def test_tcping_saved_then_replayed(saving: Path, listener: socket.socket, monkeypatch: pytest.MonkeyPatch) -> None:
    port = listener.getsockname()[1]
    assert tcping(IP("127.0.0.1"), port)
    monkeypatch.setattr(reach, "_opens", lambda ip, port, timeout: False)
    assert not tcping(IP("127.0.0.1"), 9)
    _replay(saving, monkeypatch)
    assert tcping(IP("127.0.0.1"), port) is True
    assert tcping(IP("127.0.0.1"), 9) is False


def test_trace_saved_then_replayed(saving: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hops = [[icmp.Probe("ttl", "10.0.0.1", 1.0), icmp.Probe("ttl", "10.0.0.1", 2.0), icmp.Probe("ttl", "10.0.0.9", 3.0)],
            [icmp.Probe("timeout")] * 3,
            [icmp.Probe("reply", "192.0.2.10", 9.0), icmp.Probe("timeout"), icmp.Probe("reply", "192.0.2.10", 11.0)]]
    monkeypatch.setattr(reach, "_trace_probes", lambda ip, max_hops, probes, timeout, dscp: hops)
    live = reach.trace(IP("192.0.2.10"))
    _replay(saving, monkeypatch)
    assert [str(h) for h in reach.trace(IP("192.0.2.10"))] == [str(h) for h in live]
    assert len(live) == 3 and live[1].ip is None and live[1].received == 0 and live[1].loss.value == 100
    first, last = live[0], live[2]
    assert (first.ip, first.ips, first.sent, first.received) == (IP("10.0.0.1"), [IP("10.0.0.1"), IP("10.0.0.9")], 3, 3)
    assert (first.min, first.avg, first.max, first.rtt) == (Duration(1, "ms"), Duration(2, "ms"), Duration(3, "ms"), Duration(2, "ms"))
    assert (last.received, round(last.loss.value, 1), last.rtt) == (2, 33.3, Duration(10, "ms"))


def test_a_saved_answer_of_the_old_form_is_still_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """DESIGN.md 58.5: a saved answer made before 2026-11-20 holds the text of a system tool."""
    (tmp_path / "reach").mkdir()
    (tmp_path / "reach" / "ping_192.0.2.10.txt").write_text(WIN_EN, encoding="utf-8")
    (tmp_path / "reach" / "trace_192.0.2.10.txt").write_text(" 1  10.0.0.1  1.2 ms\n 2  * * *\n 3  192.0.2.10  9 ms\n",
                                                             encoding="utf-8")
    _replay_only(tmp_path, monkeypatch)
    r = ping(IP("192.0.2.10"), count=4)
    assert (r.sent, r.received, r.host) == (4, 4, IP("192.0.2.10")) and r.avg == Duration(2, "ms")
    old = reach.trace(IP("192.0.2.10"))
    assert [h.ip for h in old] == [IP("10.0.0.1"), None, IP("192.0.2.10")]


def test_resolve_saved_then_replayed(saving: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: [(0, 0, 0, "", ("192.0.2.10", 0)), (0, 0, 0, "", ("192.0.2.11", 0))])
    monkeypatch.setattr(socket, "gethostbyaddr", lambda a: ("core1.example.net", [], [a]))
    assert resolve("core1.example.net") == [IP("192.0.2.10"), IP("192.0.2.11")]
    assert resolve(IP("192.0.2.10")) == "core1.example.net"
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: (_ for _ in ()).throw(OSError()))
    assert resolve("gone.example.net") == []
    _replay(saving, monkeypatch)
    assert resolve("core1.example.net") == [IP("192.0.2.10"), IP("192.0.2.11")]
    assert resolve(IP("192.0.2.10")) == "core1.example.net"
    assert resolve("gone.example.net") == []  # "it does not exist" is an answer, and it is saved


def test_scan_saved_as_one_answer(saving: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reach, "_answering", lambda hosts, port: [ip for ip in hosts if ip == IP("192.0.2.2")])
    assert scan(Net("192.0.2.0/29")) == [IP("192.0.2.2")]
    assert scan(Net("192.0.2.0/29"), port=22) == [IP("192.0.2.2")]
    assert sorted(f.name for f in (saving / "reach").iterdir()) == ["scan_192.0.2.0_29.txt", "scan_192.0.2.0_29_port_22.txt"]
    _replay(saving, monkeypatch)
    monkeypatch.setattr(reach, "_answering", contacted)
    assert scan(Net("192.0.2.0/29")) == [IP("192.0.2.2")]
    assert scan(Net("192.0.2.0/29"), port=22) == [IP("192.0.2.2")]


@pytest.mark.parametrize("call, words", [
    (lambda: ping(IP("192.0.2.99")), "ping 192.0.2.99"),
    (lambda: tcping(IP("192.0.2.99"), 22), "tcping 192.0.2.99 port 22"),
    (lambda: reach.trace(IP("192.0.2.99")), "trace 192.0.2.99"),
    (lambda: resolve("nowhere.example.net"), "resolve nowhere.example.net"),
    (lambda: resolve(IP("192.0.2.99")), "resolve 192.0.2.99"),
    (lambda: scan(Net("192.0.2.0/30")), "scan 192.0.2.0/30"),
    (lambda: ping("nowhere.example.net"), "resolve nowhere.example.net"),
])
def test_replay_without_a_saved_answer_names_it(call: object, words: str, tmp_path: Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    _replay(tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match="no saved answer for " + words.replace(".", "[.]")):
        call()  # type: ignore[operator]


def test_a_replay_saves_nothing_and_a_plain_run_saves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(reach, "_probe_many", answered)
    assert ping(IP("192.0.2.10")).ok
    assert list(tmp_path.iterdir()) == []


def test_damaged_saved_answers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "reach").mkdir()
    (tmp_path / "reach" / "tcping_192.0.2.10_port_22.txt").write_text("maybe", encoding="utf-8")
    (tmp_path / "reach" / "scan_192.0.2.0_30.txt").write_text("not-an-address", encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with pytest.raises(RuntimeError, match="damaged"):
        tcping(IP("192.0.2.10"), 22)
    with pytest.raises(RuntimeError, match="damaged"):
        scan(Net("192.0.2.0/30"))


# ---------------------------------------------------------------- the run record (DESIGN.md 43)

def test_reach_commands_are_in_the_run_record(saving: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import device

    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(reach, "_probe_many", answered)
    monkeypatch.setattr(reach, "_opens", lambda ip, port, timeout: port == 22)
    monkeypatch.setattr(reach, "_trace_probes", lambda ip, max_hops, probes, timeout, dscp: [[icmp.Probe("reply", str(ip), 1.0)]])
    monkeypatch.setattr(reach, "_answering", lambda hosts, port: hosts)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: [(0, 0, 0, "", ("192.0.2.10", 0))])
    monkeypatch.setattr(socket, "gethostbyaddr", lambda a: (a, [], [a]))
    ping(IP("192.0.2.10"))
    tcping(IP("192.0.2.10"), 22)
    tcping(IP("192.0.2.10"), 23)
    reach.trace(IP("192.0.2.10"))
    resolve("core1.example.net")
    resolve(IP("192.0.2.10"))
    scan(Net("192.0.2.0/30"))
    scan(Net("192.0.2.0/30"), port=22)
    ping("core1.example.net")  # the lookup of the name is a line of its own, before the ping
    rows = [(e.device, e.command, e.ok, e.error) for e in device._RECORD]
    assert rows == [
        ("192.0.2.10", "ping", True, ""),
        ("192.0.2.10", "tcping port 22", True, ""),
        ("192.0.2.10", "tcping port 23", False, "the port did not open"),
        ("192.0.2.10", "trace", True, ""),
        ("core1.example.net", "resolve", True, ""),
        ("192.0.2.10", "resolve", False, "no name"),
        ("192.0.2.0/30", "scan", True, ""),  # one line for a scan, not one per address
        ("192.0.2.0/30", "scan port 22", True, ""),
        ("core1.example.net", "resolve", True, ""),
        ("192.0.2.10", "ping", True, ""),
    ]
    assert all(e.seconds >= 0 and e.start.tzinfo is not None for e in device._RECORD)


def test_a_ping_with_no_reply_and_a_missing_saved_answer_are_recorded_as_failed(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import device

    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(reach, "_probe_many", silent)
    assert not ping(IP("192.0.2.10")).ok
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with pytest.raises(RuntimeError):
        ping(IP("192.0.2.11"))
    with pytest.raises(ValueError):
        tcping(IP("192.0.2.11"), 70000)  # a mistake of the program is not a command that was sent
    rows = [(e.device, e.command, e.ok) for e in device._RECORD]
    assert rows == [("192.0.2.10", "ping", False), ("192.0.2.11", "ping", False)]
    assert device._RECORD[0].error == "no reply" and "no saved answer" in device._RECORD[1].error


# ---------------------------------------------------------------- Bogolang's own ping and trace (DESIGN.md 58)

def test_the_guard_of_the_tests_refuses_another_machine() -> None:
    """tests/conftest.py: no test sends a probe to a machine that is not this one."""
    with pytest.raises(AssertionError, match="Tests contact this machine only"):
        icmp.echo_many(["192.0.2.10"], 1, 1.0, 1.0, 56, 64, False, 0, None)
    with pytest.raises(AssertionError, match="Tests contact this machine only"):
        icmp.trace_hops("192.0.2.10", 1, 1, 1.0, 0)


def test_a_linux_that_refuses_our_ping_uses_the_ping_of_the_system(monkeypatch: pytest.MonkeyPatch,
                                                                    capsys: pytest.CaptureFixture[str]) -> None:
    """DESIGN.md 58.4: where the setting of the system closes the socket, the old way serves, and says so once."""
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(icmp, "available", lambda: False)
    monkeypatch.setattr(reach, "_said_fallback", False)
    monkeypatch.setattr(reach, "_ping_text", lambda ip, count, timeout: WIN_EN)
    first, second = ping(IP("192.0.2.10"), count=4), reach.ping_all([IP("192.0.2.10"), IP("192.0.2.11")])
    assert first.ok and first.host == IP("192.0.2.10") and [r.host for r in second] == [IP("192.0.2.10"), IP("192.0.2.11")]
    assert capsys.readouterr().err.count("ping_group_range") == 1


def test_why_packets_were_lost_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(reach, "_probe_many", lambda ips, count, *a: {ip: [icmp.Probe("too_big", "10.0.0.1", 1.0, 1400)] * count for ip in ips})
    r = ping(IP("192.0.2.10"), count=2, size=reach.Size(1472, "B"), dont_fragment=True)
    assert not r.ok and r.loss.value == 100
    assert r.reason == "the packet is too large for the path and may not be split. The path takes 1400 bytes."
    assert "may not be split" in str(r)


def test_the_inputs_of_ping_and_trace_are_checked() -> None:
    ms, lo = Duration(100, "ms"), IP("127.0.0.1")
    for bad, word in ((dict(count=0), "count"), (dict(size=reach.Size(70, "kB")), "size"), (dict(interval=Duration(5, "ms")), "interval"),
                      (dict(ttl=0), "ttl"), (dict(ttl=256), "ttl"), (dict(dscp=64), "DSCP"), (dict(timeout=Duration(0, "s")), "timeout")):
        with pytest.raises(ValueError, match=word):
            ping(lo, **bad)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match=word):
            reach.ping_all([lo], **bad)  # type: ignore[arg-type]
    for bad, word in ((dict(max_hops=0), "max_hops"), (dict(probes=0), "probes"), (dict(probes=11), "probes"), (dict(dscp=-1), "DSCP")):
        with pytest.raises(ValueError, match=word):
            reach.trace(lo, **bad)  # type: ignore[arg-type]
    assert ms.to("ms") == 100


def test_ping_all_and_trace_on_this_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    """Live, on 127.0.0.1 only. Skipped on a Linux that refuses our own ping to this user."""
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    if not icmp.available():
        pytest.skip("this system refuses the ICMP socket to this user")
    lo = IP("127.0.0.1")
    r = ping(lo, count=3, interval=Duration(20, "ms"), size=reach.Size(224, "B"), dont_fragment=True)
    assert (r.sent, r.received, r.host, len(r.times)) == (3, 3, lo, 3) and r.jitter is not None and r.reason == ""
    many = reach.ping_all([lo, IP("127.0.0.2"), lo], count=2, interval=Duration(20, "ms"))
    assert [(x.host, x.received) for x in many] == [(lo, 2), (IP("127.0.0.2"), 2), (lo, 2)]
    hops = reach.trace(lo, probes=2, timeout=Duration(1, "s"))
    assert len(hops) == 1 and (hops[0].ip, hops[0].sent, hops[0].received) == (lo, 2, 2)
    assert scan(Net("127.0.0.0/29")) == [IP(f"127.0.0.{i}") for i in range(1, 7)]
    # every answer of many hosts at once is kept: the first form of this code lost 32 of 254 (DESIGN.md 59)
    crowd = reach.ping_all(list(Net("127.0.0.0/24").hosts), count=1)
    assert len(crowd) == 254 and all(x.ok for x in crowd)


def test_a_system_tool_that_cannot_run_is_not_a_silent_target() -> None:
    # DESIGN.md 78.3: a system ping that ends with an error and says nothing sent no packet.
    import sys

    quiet = [sys.executable, "-c", "import sys; sys.exit(2)"]
    with pytest.raises(RuntimeError, match="could not run here"):
        reach._run(quiet, 20)
    refused = [sys.executable, "-c", "import sys; sys.stderr.write('ping: socket: Operation not permitted'); sys.exit(2)"]
    with pytest.raises(RuntimeError, match="Operation not permitted"):
        reach._run(refused, 20)
    denied = [sys.executable, "-c", "import sys; sys.stderr.write('ping: permission denied (are you root?)'); sys.exit(1)"]
    with pytest.raises(RuntimeError, match="permission denied"):
        reach._run(denied, 20)
    # a target that cannot be reached is an answer of the tool, not a failure to run
    no_way = [sys.executable, "-c", "import sys; sys.stderr.write('connect: Network is unreachable'); sys.exit(2)"]
    assert reach._run(no_way, 20) == ""
    lost = [sys.executable, "-c", "import sys; print('3 packets transmitted, 0 received'); sys.exit(1)"]
    assert "0 received" in reach._run(lost, 20)
