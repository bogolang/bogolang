"""Step 1h of 0.4.0, the small fixes (DESIGN.md 91.2 section 7, 91.9): SNMP to an IPv6 agent and M29, tcping of a
name at each of its addresses, ping and trace of a name at its first address, Trace, ping(source=) of the other
family (M30), the listener `from` list with IPv6 entries (M31a, M31b, M31c, removed by step 3a), and the bare IPv6 literal (M32).
The builder's own tests. Nothing here leaves this machine: the connections go to 127.0.0.1 and ::1, the probes
and the SNMP calls are replaced, and every run of a program carries a replay folder."""
from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from conftest import PROJECT, in_main, make_build, show

from bogolang import clock, device, icmp, listen, logs, reach, snmp
from bogolang.device import Device
from bogolang.diag import render
from bogolang.net import IP, Net
from bogolang.reach import Hop, Trace, ping, ping_all, tcping, trace
from bogolang.units import Duration

V6, V4 = "::1", "127.0.0.1"
M32 = 'this is not valid syntax. If this is an IPv6 address, write it in quotes after ip, for example ip"2001:db8::1".'


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    yield
    listen._reset()


def rows() -> list[tuple[str, str, bool, str]]:
    return [(r.device, r.command, r.ok, r.error) for r in device.record()]


def names(monkeypatch: pytest.MonkeyPatch, *found: str) -> None:
    """The system's answer for the name host.example: these addresses, in this order."""
    real = socket.getaddrinfo

    def answer(host: object, *a: object, **k: object) -> object:
        if host == "host.example":
            return [(0, 0, 0, "", (x, 0)) for x in found]
        return real(host, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(socket, "getaddrinfo", answer)


def nothing_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    def no(*a: object, **k: object) -> None:
        raise AssertionError("something was sent")

    for name in ("_opens", "_probe_many", "_ping_text", "_trace_probes", "_run"):
        monkeypatch.setattr(reach, name, no)
    monkeypatch.setattr(socket, "create_connection", no)


def save(folder: Path, kind: str, key: str, text: str) -> None:
    f = reach._answer_file(str(folder), kind, key)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


# --- 1h-1: SNMP --------------------------------------------------------------------------------------------

def test_x82_udp6_target_for_an_ipv6_device() -> None:
    h = snmp._pysnmp()
    login = {"version": "2c", "community": "x"}  # a made-up value of the test, never sent
    for ip, kind in ((V6, h.Udp6TransportTarget), (V4, h.UdpTransportTarget)):
        engine, _, target = asyncio.run(snmp._open(h, Device(name="A1", ip=IP(ip)), login, 1.0))
        assert type(target) is kind, ip
        engine.close_dispatcher()


@pytest.mark.parametrize("replay", [False, True], ids=["live", "replay"])
def test_x83_m29_a_zone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replay: bool) -> None:
    if replay:
        monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.setattr(snmp, "_live_get", lambda *a: (_ for _ in ()).throw(AssertionError("sent")))
    monkeypatch.setattr(snmp, "_snmp_login", lambda *a: (_ for _ in ()).throw(AssertionError("login read")))
    d = Device(name="A1", ip=IP("fe80::1%eth0"))
    with pytest.raises(ValueError) as e:
        snmp.snmp_get(d, "1.3.6.1.2.1.1.5.0")
    assert type(e.value) is ValueError
    assert str(e.value) == ("snmp: the address fe80::1%eth0 of A1 holds a zone. SNMP to a link-local address is not "
                            "supported in this version. Give its global address.")
    with pytest.raises(ValueError, match="holds a zone"):
        snmp.snmp_walk(d, "1.3.6.1.2.1.2")
    assert rows() == []


def test_m29_is_for_a_zone_not_for_link_local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """1h-1: M29 is said for an address that holds a zone, whatever its scope; a link-local address with no zone is
    read as any other."""
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    (tmp_path / "A1").mkdir()
    (tmp_path / "A1" / "snmp.txt").write_text("1.3.6.1.2.1.1.5.0\ttext\tsw1\n", encoding="utf-8")
    assert snmp.snmp_get(Device(name="A1", ip=IP("fe80::1")), "1.3.6.1.2.1.1.5.0").text == "sw1"
    with pytest.raises(ValueError, match=r"^snmp: the address 2001:db8::1%eth0 of A1 holds a zone\. "):
        snmp.snmp_get(Device(name="A1", ip=IP("2001:db8::1%eth0")), "1.3.6.1.2.1.1.5.0")


def test_ipv6_device_without_zone_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    (tmp_path / "A1").mkdir()
    (tmp_path / "A1" / "snmp.txt").write_text("1.3.6.1.2.1.1.5.0\ttext\tsw1\n", encoding="utf-8")
    assert snmp.snmp_get(Device(name="A1", ip=IP("2001:db8::7")), "1.3.6.1.2.1.1.5.0").text == "sw1"


# --- 1h-2: tcping of a name ---------------------------------------------------------------------------------

@pytest.fixture
def opened() -> Iterator[int]:
    s = socket.socket()
    s.bind((V4, 0))
    s.listen(8)
    yield int(s.getsockname()[1])
    s.close()


def test_x84_closed_v6_open_v4(monkeypatch: pytest.MonkeyPatch, opened: int) -> None:
    names(monkeypatch, V6, V4)  # nothing listens on ::1 at that port
    assert tcping("host.example", opened, Duration(1, "s")) is True
    tried = [r for r in rows() if r[1].startswith("tcping")]
    assert tried == [(V6, f"tcping port {opened}", False, "the port did not open"),
                     (V4, f"tcping port {opened}", True, "")]


def fake_opens(monkeypatch: pytest.MonkeyPatch, open_at: set[str]) -> list[tuple[str, float]]:
    calls: list[tuple[str, float]] = []

    def opens(ip: IP, port: int, timeout: Duration) -> bool:
        calls.append((str(ip), timeout.to("s")))
        return str(ip) in open_at

    monkeypatch.setattr(reach, "_opens", opens)
    return calls


def test_x85_both_closed_two_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    names(monkeypatch, V6, V4)
    calls = fake_opens(monkeypatch, set())
    assert tcping("host.example", 22, Duration(3, "s")) is False
    assert calls == [(V6, 3.0), (V4, 3.0)]  # each with the full timeout
    assert [r[0] for r in rows() if r[1] == "tcping port 22"] == [V6, V4]


def test_stops_at_the_first_that_opens(monkeypatch: pytest.MonkeyPatch) -> None:
    names(monkeypatch, V4, V6, "127.0.0.2")
    calls = fake_opens(monkeypatch, {V4, V6})
    assert tcping("host.example", 22) is True
    assert [c[0] for c in calls] == [V4]
    assert [r for r in rows() if r[1] == "tcping port 22"] == [(V4, "tcping port 22", True, "")]


@pytest.mark.parametrize("host", [IP(V4), V4, Device(name="A1", ip=IP(V4))], ids=["IP", "text", "device"])
def test_one_address_tried_as_today(monkeypatch: pytest.MonkeyPatch, host: object) -> None:
    calls = fake_opens(monkeypatch, set())
    assert tcping(host, 22) is False  # type: ignore[arg-type]
    assert calls == [(V4, 2.0)] and rows() == [(V4, "tcping port 22", False, "the port did not open")]


def test_saving_keeps_each_address(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    names(monkeypatch, V6, V4)
    fake_opens(monkeypatch, {V4})
    assert tcping("host.example", 22)
    assert reach._answer_file(str(tmp_path), "tcping", f"{V6} port 22").read_text() == "closed\n"
    assert reach._answer_file(str(tmp_path), "tcping", f"{V4} port 22").read_text() == "open\n"


def replay_with(folder: Path, monkeypatch: pytest.MonkeyPatch, answers: dict[str, str]) -> None:
    save(folder, "resolve", "host.example", f"{V6}\n{V4}\n")
    for ip, text in answers.items():
        save(folder, "tcping", f"{ip} port 22", text)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    nothing_sent(monkeypatch)


def test_x86_a_030_folder_first_address_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replay_with(tmp_path, monkeypatch, {V6: "closed\n"})
    assert tcping("host.example", 22) is False
    assert [r for r in rows() if r[1] == "tcping port 22"] == [(V6, "tcping port 22", False, "the port did not open")]


def test_replay_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replay_with(tmp_path, monkeypatch, {V6: "closed\n", V4: "open\n"})
    assert tcping("host.example", 22) is True
    assert [r[0] for r in rows() if r[1] == "tcping port 22"] == [V6, V4]


def test_replay_skips_an_address_with_no_saved_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replay_with(tmp_path, monkeypatch, {V4: "open\n"})
    assert tcping("host.example", 22) is True
    assert [r for r in rows() if r[1] == "tcping port 22"] == [(V4, "tcping port 22", True, "")]  # no row for ::1


def test_x87_h1_no_saved_answer_at_all(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replay_with(tmp_path, monkeypatch, {})
    f = reach._answer_file(str(tmp_path), "tcping", f"{V6} port 22")
    want = f"Replay mode has no saved answer for tcping {V6} port 22. The file needed is {f}."
    with pytest.raises(RuntimeError) as e:
        tcping("host.example", 22)
    assert str(e.value) == want
    assert [r for r in rows() if r[1] == "tcping port 22"] == [(V6, "tcping port 22", False, want)]  # as 0.3.0


def test_replay_damaged_answer_as_today(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replay_with(tmp_path, monkeypatch, {V6: "maybe\n", V4: "open\n"})
    with pytest.raises(RuntimeError, match="is damaged"):
        tcping("host.example", 22)


# --- 1h-3, 1h-6: ping, ping_all, and the source --------------------------------------------------------------

def answered(ips: list[IP], count: int, *a: object) -> dict[IP, list[icmp.Probe]]:
    return {ip: [icmp.Probe("reply", str(ip), 1.0)] * count for ip in ips}


def test_ping_of_a_name_first_address(monkeypatch: pytest.MonkeyPatch) -> None:
    names(monkeypatch, V6, V4)
    monkeypatch.setattr(reach, "_probe_many", answered)
    assert ping("host.example", count=1).host == IP(V6)
    assert [r.host for r in ping_all(["host.example", V4], count=1)] == [IP(V6), IP(V4)]


def test_source_picks_the_address_of_its_family(monkeypatch: pytest.MonkeyPatch) -> None:
    names(monkeypatch, V6, V4)
    seen: list[list[IP]] = []

    def probe(ips: list[IP], count: int, *a: object) -> dict[IP, list[icmp.Probe]]:
        seen.append(ips)
        return answered(ips, count)

    monkeypatch.setattr(reach, "_probe_many", probe)
    assert ping("host.example", count=1, source=IP(V4)).host == IP(V4)
    assert ping("host.example", count=1, source=IP(V6)).host == IP(V6)
    assert seen == [[IP(V4)], [IP(V6)]]


@pytest.mark.parametrize("host, source, said", [
    (IP(V4), IP(V6), f"the source {V6} is an IPv6 address and the host {V4} has no IPv6 address"),
    (IP(V6), IP(V4), f"the source {V4} is an IPv4 address and the host {V6} has no IPv4 address"),
    (V4, IP(V6), f"the source {V6} is an IPv6 address and the host {V4} has no IPv6 address"),
    ("host.example", IP(V6), f"the source {V6} is an IPv6 address and the host host.example has no IPv6 address"),
    (Device(name="A1", ip=IP(V4)), IP(V6), f"the source {V6} is an IPv6 address and the host {V4} has no IPv6 address"),
], ids=["ip", "ip-swapped", "text", "name", "device"])
@pytest.mark.parametrize("way", ["own", "system", "replay"])
def test_x89_m30(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host: object, source: IP, said: str,
                 way: str) -> None:
    names(monkeypatch, V4, "127.0.0.2")
    if way == "system":  # the Linux whose own ping is closed: the system's ping, as before (PF50)
        monkeypatch.setattr(icmp, "available", lambda: False)
    if way == "replay":
        save(tmp_path, "resolve", "host.example", f"{V4}\n")
        save(tmp_path, "ping", V4, json.dumps({"sent": 1, "times_ms": [1.0], "reason": ""}))
        monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    for name in ("_probe_many", "_ping_text", "_run", "_from_saved"):
        monkeypatch.setattr(reach, name, lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent or read")))
    if way == "replay":  # the name is still read from its saved answer
        monkeypatch.setattr(reach, "_resolve", lambda t: [IP(V4)])
    want = f"ping: {said}. Give a source of the same family as the host."
    for call in (lambda: ping(host, source=source), lambda: ping_all([host], source=source)):  # type: ignore
        with pytest.raises(ValueError) as e:
            call()
        assert type(e.value) is ValueError and str(e.value) == want
    assert not [r for r in rows() if r[1] == "ping"]


# --- 1h-4: trace gives a Trace ------------------------------------------------------------------------------

HOPS = [[icmp.Probe("ttl", "127.0.0.5", 1.0)], [icmp.Probe("reply", V6, 2.0)]]


def check_trace(t: Trace, host: str) -> None:
    assert isinstance(t, Trace) and isinstance(t, list) and t.host == IP(host)
    assert t == list(t) and [str(h) for h in t] == [str(h) for h in list(t)]
    for plain in (list(t), t[:], t[0:1]):
        assert type(plain) is list and not hasattr(plain, "host")
    with pytest.raises(AttributeError):
        t.host = IP(V4)  # type: ignore[misc]  # read-only


def test_x88_trace_live_saved_and_old_form(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    names(monkeypatch, V6, V4)
    monkeypatch.setattr(reach, "_trace_probes", lambda ip, *a: HOPS)
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    live = trace("host.example")
    check_trace(live, V6)
    assert [(h.number, h.ip) for h in live] == [(1, IP("127.0.0.5")), (2, IP(V6))]
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    nothing_sent(monkeypatch)
    again = trace("host.example")
    check_trace(again, V6)
    assert [str(h) for h in again] == [str(h) for h in live]
    save(tmp_path, "trace", V4, " 1  127.0.0.5  1 ms\n 2  127.0.0.1  2 ms\n")  # the old form of a saved answer
    check_trace(trace(IP(V4)), V4)


def test_x88_check_passes_list_of_hop(tmp_path: Path) -> None:
    # 91.9 H13: trace() is declared list[Hop] as in 0.3.0; host is read by Trace.of or after isinstance
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        x: list[Hop] = trace(ip"192.0.2.1")
        all = [trace(ip"192.0.2.1"), trace("host.example")]
        h: IP = Trace.of(all[0]).host
        t = all[1]
        if isinstance(t, Trace):
            print(t.host)
        print(len(x), len(all), h)
        """)})
    assert b.ok, show(b)


# 91.9 H13: the seven programs of 0.3.0 that hold the result of trace() as a list must pass the check as before
H13_PROGRAMS = {
    "slice": 'hops = trace(ip"192.0.2.1")\nhops = hops[1:]\nprint(len(hops))\n',
    "empty": 'hops = trace(ip"192.0.2.1")\nif len(hops) > 3:\n    hops = []\nprint(len(hops))\n',
    "sorted": 'hops = trace(ip"192.0.2.1")\nhops = sorted(hops, key=lambda h: h.number)\nprint(len(hops))\n',
    "comprehension": 'hops = trace(ip"192.0.2.1")\nhops = [h for h in hops if h.ip is not None]\nprint(len(hops))\n',
    "plus": 'hops = trace(ip"192.0.2.1")\nhops = hops + []\nprint(len(hops))\n',
    "list": 'all = [trace(ip"192.0.2.1")]\nall.append([])\nprint(len(all))\n',
    "dict": 'd = {"a": trace(ip"192.0.2.1")}\nd["b"] = []\nprint(len(d))\n',
}


@pytest.mark.parametrize("name", list(H13_PROGRAMS))
def test_h13_programs_of_0_3_0_pass_the_check(tmp_path: Path, name: str) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(H13_PROGRAMS[name])})
    assert b.ok and not [d for d in b.diags if d.level == "error"], show(b)


def test_h13_trace_is_declared_list_of_hop() -> None:
    import typing
    assert typing.get_type_hints(trace)["return"] == list[Hop]


def test_h13_trace_of(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reach, "_trace_probes", lambda ip, *a: HOPS)
    t = trace(IP(V4))
    assert Trace.of(t) is t and Trace.of(t).host == IP(V4)
    said = ("Trace.of: this list of hops is not the one trace() gave, so it has no host. A slice, a copy or a list "
            "made by hand is a plain list. Give the list that trace() returned.")
    for plain in (t[1:], t[:], list(t), [t[0]], []):  # slices, a copy, lists made by hand
        with pytest.raises(ValueError) as e:
            Trace.of(plain)
        assert type(e.value) is ValueError and str(e.value) == said


# --- 1h-7: the listener from list, as part 3a of 0.4.0 left it (DESIGN.md 91.20) -------------------------------
# M31a, M31b and M31c were removed by step 3a: the listeners hear IPv6, so an IPv6 entry is said nowhere.

def handler(e: object) -> None:
    pass


@pytest.mark.parametrize("sources", [[IP("2001:db8::5")], IP("2001:db8::5"), [Net("2001:db8::/32")],
                                     [Device(name="S6", ip=IP("2001:db8::6")), IP("2001:db8::5")]],
                         ids=["ip", "alone", "net", "device-and-ip"])
@pytest.mark.parametrize("kind", ["syslog", "trap", "netflow"])
def test_x92_all_ipv6_list_is_taken_since_3a(kind: str, sources: object, capsys: pytest.CaptureFixture[str]) -> None:
    lis = listen._Listener(kind, 5514, sources, None, handler)  # type: ignore[arg-type]
    assert capsys.readouterr().err == ""  # M31c gone
    assert lis.accepts(IP("2001:db8::5")) or lis.accepts(IP("2001:db8::6"))


def test_ipv6_entries_say_nothing_since_3a(capsys: pytest.CaptureFixture[str]) -> None:
    items = [Device(name="S6", ip=IP("2001:db8::6")), IP("192.0.2.1"), Net("2001:db8:1::/48"), IP("2001:db8::5"),
             Net("198.51.100.0/24")]
    listen._Listener("syslog", 5514, items, None, handler)  # type: ignore[arg-type]
    assert capsys.readouterr().err == ""  # M31b gone


def test_ipv4_only_list_says_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    listen._Listener("trap", 5162, [IP("192.0.2.1"), Net("198.51.100.0/24")], None, handler)
    assert capsys.readouterr().err == ""


def test_h9_ipv6_entries_stay_in_the_accept_sets() -> None:
    # 91.9 H9: the IPv6 entries are kept; since part 3a (91.20) a socket can bring them
    items = [Device(name="S6", ip=IP("2001:db8::6")), IP("2001:db8::5"), Net("2001:db8:1::/48"), IP("192.0.2.1")]
    lis = listen._Listener("syslog", 5514, items, None, handler)  # type: ignore[arg-type]
    for ip in ("2001:db8::6", "2001:db8::5", "2001:db8:1::9", "192.0.2.1"):
        assert lis.accepts(IP(ip)), ip
    assert not lis.accepts(IP("2001:db8:2::1"))


def test_h6_trace_is_built_in_and_its_constructor_public() -> None:
    from bogolang import prelude
    assert "Trace" in prelude.__all__
    t = Trace([], IP(V4))
    assert t == [] and t.host == IP(V4)


def test_x90_mixed_list_runs_and_handles_the_ipv4_sender(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                          capsys: pytest.CaptureFixture[str]) -> None:
    e = logs.packet_event(b"<189>%LINK-3-UPDOWN: up", IP("192.0.2.1"), clock.now_utc(), "")
    (tmp_path / "listen").mkdir()
    (tmp_path / "listen" / "syslog.txt").write_text(
        json.dumps({"from": "192.0.2.1", "event": logs.event_dump(e)}) + "\n", encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    got: list[object] = []
    listen._open("syslog", None, [Device(name="S6", ip=IP("2001:db8::6")), IP("192.0.2.1")], None, got.append)
    counts = listen.listen()
    assert len(got) == 1 and counts[0].handled == 1
    assert capsys.readouterr().err == ""  # no M31b since 3a


def test_h5_nothing_before_the_listening_line(monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    """Since 3a nothing is said before the port opens, and the line names the families (91.20, 3a-8). The port
    is opened on 127.0.0.1 only and nothing is sent to it."""
    opened: list[str] = []
    bind = listen._bind

    def spy(*a: object, **k: object) -> tuple[socket.socket, str]:
        opened.append(capsys.readouterr().err)
        return bind(*a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(listen, "_bind", spy)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((V4, 0))
    port = int(s.getsockname()[1])
    s.close()
    listen._open("syslog", port, [IP("2001:db8::5"), IP("192.0.2.1")], None, handler, IP(V4))
    listen.stop_listening()
    assert opened == [""]
    assert capsys.readouterr().err.startswith(f"bogo: listening for syslog on UDP port {port}, IPv4 only.")


def test_x91_no_m31a_at_the_check_since_3a(tmp_path: Path) -> None:
    text = ("edition 2027\nclass Main:\n    on syslog from [ip\"2001:db8::5\", ip\"192.0.2.1\"] as e:\n"
            "        print(e.message)\n    @staticmethod\n    def main(args: list[str]) -> None:\n        listen()\n")
    b = make_build(tmp_path, {"main.bogo": text})
    assert b.ok, show(b)
    assert not [d for d in b.diags if "listeners" in d.message or "IPv6" in d.message], show(b)


def test_x91_nothing_for_ipv4_or_a_list_built_at_run_time(tmp_path: Path) -> None:
    text = ("edition 2027\nclass Main:\n    on trap from [ip\"192.0.2.1\", ip\"198.51.100.0/24\"] as t:\n"
            "        print(t)\n    @staticmethod\n    def main(args: list[str]) -> None:\n        listen()\n")
    b = make_build(tmp_path, {"main.bogo": text})
    assert b.ok and not [d for d in b.diags if "listeners" in d.message], show(b)


@pytest.mark.parametrize("froms", [
    '[ip"2001:db8::5", ip"192.0.2.1"]', '[ip"2001:db8:0:0:0:0:0:5", ip"192.0.2.1"]', '[ip"2001:db8::/32", 192.0.2.1]',
    '[IP("2001:db8::5"), Net("198.51.100.0/24")]', 'ip"2001:db8::5"', '[ip"2001:db8::5", ip"2001:db8::/32"]',
    '[ip"2001:db8::5", Main.peer]', '[ip"2001:db8::5", Main.peers()[0]]',
    '[ip"2001:db8::5", Device(name="c6", ip=ip"2001:db8::6")]',
], ids=["literal-v4", "full-form", "net-bare-v4", "calls", "alone", "all-six", "variable", "call", "device"])
def test_no_check_warning_for_any_ipv6_from_since_3a(tmp_path: Path, froms: str) -> None:
    text = (f"edition 2027\nclass Main:\n    peer: IP = ip\"192.0.2.1\"\n"
            f"    on syslog from {froms} as e:\n        print(e.message)\n    @staticmethod\n"
            "    def peers() -> list[IP]:\n        return [Main.peer]\n    @staticmethod\n"
            "    def main(args: list[str]) -> None:\n        listen()\n")
    b = make_build(tmp_path, {"main.bogo": text})
    assert b.ok, show(b)
    assert not [d for d in b.diags if "listeners" in d.message], show(b)


def bogo(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("BOGO_REPLAY", "BOGO_SAVE_REPLAY")}
    env["PYTHONPATH"] = str(PROJECT)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=tmp_path, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=180, stdin=subprocess.DEVNULL)


def test_x91_check_then_run_under_replay(tmp_path: Path) -> None:
    (tmp_path / "Main.bogo").write_text(
        "edition 2027\nclass Main:\n    on syslog from [ip\"2001:db8::5\", ip\"192.0.2.1\"] as e:\n"
        "        print(\"got\", e.message)\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
        "        listen()\n", encoding="utf-8")
    e = logs.packet_event(b"<189>%LINK-3-UPDOWN: up", IP("192.0.2.1"), clock.now_utc(), "")
    (tmp_path / "saved" / "listen").mkdir(parents=True)
    (tmp_path / "saved" / "listen" / "syslog.txt").write_text(
        json.dumps({"from": "192.0.2.1", "event": logs.event_dump(e)}) + "\n", encoding="utf-8")
    checked = bogo(tmp_path, "check", "Main.bogo")
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert "IPv6" not in checked.stdout + checked.stderr  # no M31a since 3a
    ran = bogo(tmp_path, "run", "--replay", "saved", "Main.bogo")
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert "IPv6" not in ran.stderr  # no M31b since 3a
    assert ran.stdout.splitlines() == ["got up"]


# --- 1h-8: the bare IPv6 literal ----------------------------------------------------------------------------

SYNTAX = "this is not valid syntax"


@pytest.mark.parametrize("line, message", [
    ("x = 2001:db8::1", M32), ("x = fe80::1", M32), ("x = ::1", M32), ("x = [2001:db8::1]", M32),
    ("print(2001:db8::192.0.2.1)", M32), ("x = 2001:0db8::1", M32), ("x = cafe::", M32),
    ("x = 2001:db8::/32", M32), ("x = fe80::1%eth0", M32), ("x = 2001:db8:0:0:0:0:0:5", M32),
    ("x = fe80::20c:29ff:fe9c:1", M32), ("x = 2001:db8:1a::1", M32),  # 91.9 H14: before the unit joiner's words
    ("t = 10:30:00", SYNTAX),  # 91.9 H14: not a valid IPv6 address, so no M32 (X93 as amended)
    ("a = 1:2", SYNTAX), ("x = 1 2", SYNTAX), ("x = 2001:dbz::1", SYNTAX), ("d = {1:2:3}", SYNTAX),
    ("x = 192.0.2.1:80:1", SYNTAX), ("x = 10:30:0g", '"g" is not a known unit'),
    ("x = 2001:db8::1g", M32),  # H14: the run of hex digits, : and . is 2001:db8::1, a valid address
    ("x = 192.0.2.1 192.0.2.2", SYNTAX),  # H14: an IPv4 address at the error is not IPv6
    ("x = 2001:db8::/129", SYNTAX),  # H14: the run takes its /N, and /129 is not a valid network
], ids=["global", "link-local", "loopback", "in-a-list", "dotted-tail", "leading-zero", "ends-in-colons", "network",
        "zone", "full-form", "eui64-unit", "hex-word-unit", "clock-x93", "one-colon-x93", "no-colon", "not-hex",
        "dict", "ipv4-port", "letter", "letter-after-address", "ipv4-at-error", "prefix-too-long"])
def test_x93_m32(tmp_path: Path, line: str, message: str) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(line)})
    errors = [d for d in b.diags if d.level == "error"]
    assert len(errors) == 1, show(b)
    assert errors[0].message == message and (errors[0].hint == "" or message != M32)  # H3: M32 has no hint line
    assert errors[0].line == 5


def test_h14_m32_only_where_the_check_already_has_an_error(tmp_path: Path) -> None:
    """91.9 H14: a valid program is never touched: a slice, a MAC address."""
    b = make_build(tmp_path, {"main.bogo": in_main("a = [1, 2, 3, 4]\nx = a[1:2:3]\nm = aa:bb:cc:dd:ee:ff\n"
                                                   "print(x, m)\n")})
    assert b.ok and not [d for d in b.diags if d.level == "error"], show(b)
    b = make_build(tmp_path / "2", {"main.bogo": "edition 2027\nclass Main:\n    @staticmethod\n"
                                                 "    def f(a:b:c) -> None:\n        pass\n"})
    assert [d.message for d in b.diags if d.level == "error"] == [SYNTAX], show(b)


def test_h14_a_run_that_ends_where_python_stopped(tmp_path: Path) -> None:
    """91.9 H14: the run is taken around the error position, so a run that ends right where Python stopped counts
    (here 1::1 before the =)."""
    b = make_build(tmp_path, {"main.bogo": in_main("a = [1]\nx = a[1::1=]\n")})
    assert [(d.line, d.message) for d in b.diags if d.level == "error"] == [(6, M32)], show(b)
