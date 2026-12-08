"""Independent tests of ping, ping_all, trace and scan (DESIGN.md 58 and 59).

Written from the contract only, without reading bogolang/icmp.py, bogolang/reach.py or
tests/test_reach.py. Live tests send to this machine only (127.0.0.0/8 and ::1). Every other
address is answered from saved files written here, with BOGO_REPLAY set, so nothing is sent.
"""
from __future__ import annotations

import inspect
import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from bogolang import icmp, prelude
from bogolang.net import IP, Net
from bogolang.reach import Hop, PingResult, ping, ping_all, scan, trace
from bogolang.units import Duration, Percent, Size

WINDOWS = sys.platform == "win32"
LOOP = IP("127.0.0.1")


def ms(x: float) -> Duration:
    return Duration(x, "ms")


def pct(x: float) -> Percent:
    return Percent(x, "pct")


# ---------------------------------------------------------------- helpers


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Turn on replay with an empty folder; returns a function that writes reach/NAME."""
    folder = tmp_path / "replay"
    (folder / "reach").mkdir(parents=True)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)

    def write(name: str, text: str) -> None:
        (folder / "reach" / name).write_text(text, encoding="utf-8")

    return write


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)


@pytest.fixture
def no_send(monkeypatch: pytest.MonkeyPatch, live: None) -> None:
    """Live mode, but any probe or system tool fails the test: used to prove a refusal comes
    before anything is sent."""

    def boom(*a: object, **k: object) -> object:
        raise AssertionError("something was sent before the input was refused")

    monkeypatch.setattr(icmp, "echo_many", boom)
    monkeypatch.setattr(icmp, "trace_hops", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(subprocess, "run", boom)


def ping_json(sent: int, times: list[float | None], reason: str = "") -> str:
    return json.dumps({"sent": sent, "times_ms": times, "reason": reason})


def trace_json(hops: list[list[tuple[str, float | None]]]) -> str:
    return json.dumps({"hops": [[list(p) for p in hop] for hop in hops]})


def ipv6_loopback() -> None:
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as s:
            s.bind(("::1", 0))
    except OSError as e:
        pytest.skip(f"this system has no IPv6 loopback ::1 ({e})")


# ---------------------------------------------------------------- names and defaults (58.1 to 58.3, 59.2)


def test_prelude_exports_the_same_objects() -> None:
    for name in ("ping", "ping_all", "trace", "scan", "PingResult", "Hop"):
        assert getattr(prelude, name) is getattr(__import__("bogolang.reach", fromlist=[name]), name)


def _defaults(f: object) -> dict[str, object]:
    return {n: p.default for n, p in inspect.signature(f).parameters.items()}  # type: ignore[arg-type]


def test_ping_defaults() -> None:
    d = _defaults(ping)
    assert list(d)[:3] == ["host", "count", "timeout"]  # old calls keep working: the first three did not move
    assert d["count"] == 5
    assert d["timeout"] == Duration(2, "s")
    assert d["size"] == Size(56, "B")
    assert d["interval"] == Duration(1, "s")
    assert d["ttl"] == 64
    assert d["source"] is None
    assert d["dont_fragment"] is False
    assert d["dscp"] == 0


def test_ping_all_defaults() -> None:
    d = _defaults(ping_all)
    assert list(d)[0] == "hosts"
    assert d["count"] == 3
    assert d["timeout"] == Duration(2, "s")
    assert d["size"] == Size(56, "B")
    assert d["interval"] == Duration(200, "ms")
    assert d["ttl"] == 64
    assert d["source"] is None
    assert d["dont_fragment"] is False
    assert d["dscp"] == 0


def test_trace_defaults() -> None:
    d = _defaults(trace)
    assert list(d)[:3] == ["host", "max_hops", "probes"]
    assert d["max_hops"] == 30
    assert d["probes"] == 3
    assert d["timeout"] == Duration(2, "s")
    assert d["dscp"] == 0


# ---------------------------------------------------------------- refused inputs (59.2)

PING_BAD = [
    ({"count": 0}, "count"),
    ({"count": -1}, "count"),
    ({"size": Size(65501, "B")}, "size"),
    ({"size": Size(-1, "B")}, "size"),
    ({"size": Size(56.5, "B")}, "size"),
    ({"size": Size(1.0001, "kB")}, "size"),
    ({"interval": Duration(9, "ms")}, "interval"),
    ({"interval": Duration(9.99, "ms")}, "interval"),
    ({"timeout": Duration(0, "s")}, "timeout"),
    ({"timeout": Duration(-1, "s")}, "timeout"),
    ({"ttl": 0}, "ttl"),
    ({"ttl": 256}, "ttl"),
    ({"dscp": -1}, "DSCP"),
    ({"dscp": 64}, "DSCP"),
]

TRACE_BAD = [
    ({"max_hops": 0}, "max_hops"),
    ({"max_hops": 256}, "max_hops"),
    ({"probes": 0}, "probes"),
    ({"probes": 11}, "probes"),
    ({"timeout": Duration(0, "s")}, "timeout"),
    ({"dscp": -1}, "DSCP"),
    ({"dscp": 64}, "DSCP"),
]


@pytest.mark.parametrize(("kw", "word"), PING_BAD)
def test_ping_refuses_before_sending(no_send: None, kw: dict[str, object], word: str) -> None:
    with pytest.raises(ValueError, match=word):
        ping(LOOP, **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(("kw", "word"), PING_BAD)
def test_ping_all_refuses_before_sending(no_send: None, kw: dict[str, object], word: str) -> None:
    with pytest.raises(ValueError, match=word):
        ping_all([LOOP, IP("127.0.0.2")], **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(("kw", "word"), TRACE_BAD)
def test_trace_refuses_before_sending(no_send: None, kw: dict[str, object], word: str) -> None:
    with pytest.raises(ValueError, match=word):
        trace(LOOP, **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(("kw", "word"), PING_BAD)
def test_ping_refuses_before_reading_a_saved_answer(saved, kw: dict[str, object], word: str) -> None:
    """A good saved file exists: the wrong input must still be refused, not answered from it."""
    saved("ping_192.0.2.10.txt", ping_json(2, [1.0, 1.0]))
    with pytest.raises(ValueError, match=word):
        ping(IP("192.0.2.10"), **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(("kw", "word"), PING_BAD)
def test_ping_refuses_in_replay_with_no_saved_file(saved, kw: dict[str, object], word: str) -> None:
    """With no saved file the refusal is a ValueError, not the RuntimeError of a missing file."""
    with pytest.raises(ValueError, match=word):
        ping(IP("192.0.2.10"), **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(("kw", "word"), PING_BAD)
def test_ping_all_refuses_before_reading(saved, kw: dict[str, object], word: str) -> None:
    saved("ping_192.0.2.10.txt", ping_json(2, [1.0, 1.0]))
    with pytest.raises(ValueError, match=word):
        ping_all([IP("192.0.2.10")], **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(("kw", "word"), TRACE_BAD)
def test_trace_refuses_before_reading(saved, kw: dict[str, object], word: str) -> None:
    saved("trace_192.0.2.10.txt", trace_json([[("192.0.2.10", 1.0)]]))
    with pytest.raises(ValueError, match=word):
        trace(IP("192.0.2.10"), **kw)  # type: ignore[arg-type]


PING_GOOD = [
    {"count": 1},
    {"size": Size(0, "B")},
    {"size": Size(65500, "B")},
    {"size": Size(1, "kB")},
    {"interval": Duration(10, "ms")},
    {"timeout": Duration(1, "ms")},
    {"ttl": 1},
    {"ttl": 255},
    {"dscp": 0},
    {"dont_fragment": True},
    {"source": IP("192.0.2.1")},
]


@pytest.mark.parametrize("kw", PING_GOOD)
def test_ping_accepts_the_edges(saved, kw: dict[str, object]) -> None:
    saved("ping_192.0.2.10.txt", ping_json(2, [1.0, 1.0]))
    assert ping(IP("192.0.2.10"), **kw).received == 2  # type: ignore[arg-type]
    assert ping_all([IP("192.0.2.10")], **kw)[0].received == 2  # type: ignore[arg-type]


@pytest.mark.parametrize("kw", [{"max_hops": 1}, {"max_hops": 255}, {"probes": 1}, {"probes": 10}, {"dscp": 0}])
def test_trace_accepts_the_edges(saved, kw: dict[str, object]) -> None:
    saved("trace_192.0.2.10.txt", trace_json([[("192.0.2.10", 1.0)]]))
    hops = trace(IP("192.0.2.10"), **kw)  # type: ignore[arg-type]
    assert hops[-1].ip == IP("192.0.2.10")


@pytest.mark.parametrize("dscp", [1, 46, 63])
def test_dscp_other_than_zero_by_platform(live: None, monkeypatch: pytest.MonkeyPatch, dscp: int) -> None:
    """59.12, which replaced the refusal of 58.10 after a trial: a ping takes a DSCP mark on both systems.
    On Windows a trace, and a ping over IPv6, refuse it with one sentence, before anything is sent."""
    if WINDOWS:
        if not icmp.dscp_refused("ping", False):  # this PC gives this user the raw socket a marked ping needs
            assert ping(LOOP, count=1, dscp=dscp).received == 1
            assert ping_all([LOOP], count=1, dscp=dscp)[0].received == 1

        def boom(*a: object, **k: object) -> object:
            raise AssertionError("sent before the DSCP was refused")

        monkeypatch.setattr(icmp, "echo_many", boom)
        monkeypatch.setattr(icmp, "trace_hops", boom)
        with pytest.raises(ValueError, match="DSCP"):
            trace(LOOP, dscp=dscp)
        with pytest.raises(ValueError, match="DSCP"):
            ping(IP("::1"), count=1, dscp=dscp)
        monkeypatch.setattr(icmp, "_windows_can_mark", lambda: False)  # a PC that refuses the raw socket
        with pytest.raises(ValueError, match="DSCP"):
            ping(LOOP, count=1, dscp=dscp)
        with pytest.raises(ValueError, match="DSCP"):
            ping_all([LOOP], count=1, dscp=dscp)
    else:
        assert ping(LOOP, count=1, dscp=dscp).received == 1
        assert ping_all([LOOP], count=1, dscp=dscp)[0].received == 1
        assert trace(LOOP, probes=1, dscp=dscp)[-1].ip == LOOP


# ---------------------------------------------------------------- PingResult from the new saved form (59.3, 59.4)


def test_ping_json_with_a_lost_packet(saved) -> None:
    saved("ping_192.0.2.10.txt", ping_json(4, [1.0, None, 2.0, 2.0]))
    r = ping(IP("192.0.2.10"))
    assert r.host == IP("192.0.2.10")
    assert (r.sent, r.received) == (4, 3)
    assert r.loss == pct(25)
    assert r.min == ms(1) and r.max == ms(2)
    assert r.avg == ms(5 / 3)
    assert r.times == [ms(1), ms(2), ms(2)]  # the lost packet has no entry
    assert r.jitter == ms(0.5)  # changes 1 then 0
    assert r.reason == ""
    assert r.ok is True and bool(r) is True


def test_ping_json_printed_form_of_the_contract(saved) -> None:
    saved("ping_192.0.2.10.txt", ping_json(4, [1.0, 2.0, 3.0, 2.0]))
    r = ping(IP("192.0.2.10"))
    assert str(r) == "4 sent, 4 received, 0% loss, min/avg/max 1ms/2ms/3ms, jitter 1ms"


def test_jitter_is_the_average_of_the_size_of_the_changes(saved) -> None:
    """Up 2 then down 2: the changes are 2 and 2, so jitter 2ms (not 0, as a signed mean gives)."""
    saved("ping_192.0.2.10.txt", ping_json(3, [1.0, 3.0, 1.0]))
    assert ping(IP("192.0.2.10")).jitter == ms(2)


def test_jitter_is_none_with_one_answer(saved) -> None:
    saved("ping_192.0.2.10.txt", ping_json(3, [None, 5.0, None]))
    r = ping(IP("192.0.2.10"))
    assert (r.sent, r.received) == (3, 1)
    assert r.min == r.avg == r.max == ms(5)
    assert r.times == [ms(5)]
    assert r.jitter is None
    assert r.ok and bool(r)
    assert "None" not in str(r)


def test_no_answer(saved) -> None:
    saved("ping_192.0.2.10.txt", ping_json(4, [None, None, None, None]))
    r = ping(IP("192.0.2.10"))
    assert (r.sent, r.received) == (4, 0)
    assert r.loss == pct(100)
    assert r.min is None and r.avg is None and r.max is None
    assert r.jitter is None
    assert r.times == []
    assert r.ok is False and bool(r) is False
    assert str(r) == "4 sent, 0 received, 100% loss"


def test_reason_is_printed_at_the_end(saved) -> None:
    why = "the packet is too large for the path and may not be split. The path takes 1500 bytes."
    saved("ping_192.0.2.10.txt", ping_json(3, [None, None, None], why))
    r = ping(IP("192.0.2.10"), dont_fragment=True, size=Size(1600, "B"))
    assert r.reason == why
    assert str(r) == f"3 sent, 0 received, 100% loss ({why})"


def test_reason_with_some_answers(saved) -> None:
    saved("ping_192.0.2.10.txt", ping_json(2, [1.0, None], "why"))
    r = ping(IP("192.0.2.10"))
    assert str(r) == "2 sent, 1 received, 50% loss, min/avg/max 1ms/1ms/1ms (why)"


def test_host_as_text_needs_no_lookup(saved) -> None:
    saved("ping_192.0.2.10.txt", ping_json(1, [1.0]))
    assert ping("192.0.2.10").host == IP("192.0.2.10")


def test_count_is_not_part_of_the_saved_answer(saved) -> None:
    """42.3: one answer per target; the count does not pick the file."""
    saved("ping_192.0.2.10.txt", ping_json(4, [1.0, 1.0, 1.0, 1.0]))
    assert ping(IP("192.0.2.10"), count=9).sent == 4


def test_missing_saved_answer_names_the_file(saved) -> None:
    with pytest.raises(RuntimeError, match=r"ping_192\.0\.2\.10\.txt"):
        ping(IP("192.0.2.10"))
    with pytest.raises(RuntimeError, match=r"trace_192\.0\.2\.10\.txt"):
        trace(IP("192.0.2.10"))


def test_old_six_value_result_has_no_host() -> None:
    r = PingResult(4, 4, pct(0), ms(1), ms(2), ms(3))
    assert r.host is None
    assert r.ok and bool(r)
    assert str(r).startswith("4 sent, 4 received, 0% loss, min/avg/max 1ms/2ms/3ms")
    assert "None" not in str(r)


DAMAGED_XFAIL = ()  # was a finding of the first run; corrected (DESIGN.md 59.9)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", marks=DAMAGED_XFAIL),
        pytest.param("hello, this is not a ping", marks=DAMAGED_XFAIL),
        "{not json",
        '{"sent": 4}',
        '{"times_ms": [1.0]}',
    ],
)
def test_damaged_ping_file(saved, text: str) -> None:
    saved("ping_192.0.2.10.txt", text)
    with pytest.raises(Exception) as e:
        ping(IP("192.0.2.10"))
    msg = str(e.value).lower()
    assert "damaged" in msg or "save it again" in msg, msg


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", marks=DAMAGED_XFAIL),
        pytest.param("nothing useful here", marks=DAMAGED_XFAIL),
        "{not json",
        '{"hops": 3}',
    ],
)
def test_damaged_trace_file(saved, text: str) -> None:
    saved("trace_192.0.2.10.txt", text)
    with pytest.raises(Exception) as e:
        trace(IP("192.0.2.10"))
    msg = str(e.value).lower()
    assert "damaged" in msg or "save it again" in msg, msg


# ---------------------------------------------------------------- PingResult from the old text form (58.5, 59.4)

WIN_PING = """\
Pinging 192.0.2.10 with 32 bytes of data:
Reply from 192.0.2.10: bytes=32 time=1ms TTL=64
Reply from 192.0.2.10: bytes=32 time=2ms TTL=64
Request timed out.
Reply from 192.0.2.10: bytes=32 time=3ms TTL=64

Ping statistics for 192.0.2.10:
    Packets: Sent = 4, Received = 3, Lost = 1 (25% loss),
Approximate round trip times in milli-seconds:
    Minimum = 1ms, Maximum = 3ms, Average = 2ms
"""

LINUX_PING = """\
PING 192.0.2.10 (192.0.2.10) 56(84) bytes of data.
64 bytes from 192.0.2.10: icmp_seq=1 ttl=64 time=1.00 ms
64 bytes from 192.0.2.10: icmp_seq=3 ttl=64 time=3.00 ms

--- 192.0.2.10 ping statistics ---
3 packets transmitted, 2 received, 33.3333% packet loss, time 2003ms
rtt min/avg/max/mdev = 1.000/2.000/3.000/1.000 ms
"""

WIN_PING_DEAD = """\
Pinging 192.0.2.10 with 32 bytes of data:
Request timed out.
Request timed out.

Ping statistics for 192.0.2.10:
    Packets: Sent = 2, Received = 0, Lost = 2 (100% loss),
"""

LINUX_PING_DEAD = """\
PING 192.0.2.10 (192.0.2.10) 56(84) bytes of data.

--- 192.0.2.10 ping statistics ---
2 packets transmitted, 0 received, 100% packet loss, time 1010ms
"""


def test_old_windows_ping_text(saved) -> None:
    saved("ping_192.0.2.10.txt", WIN_PING)
    r = ping(IP("192.0.2.10"))
    assert r.host == IP("192.0.2.10")
    assert (r.sent, r.received) == (4, 3)
    assert r.loss == pct(25)
    assert (r.min, r.avg, r.max) == (ms(1), ms(2), ms(3))
    assert r.ok and bool(r)
    assert r.reason == ""


def test_old_linux_ping_text(saved) -> None:
    saved("ping_192.0.2.10.txt", LINUX_PING)
    r = ping(IP("192.0.2.10"))
    assert r.host == IP("192.0.2.10")
    assert (r.sent, r.received) == (3, 2)
    assert r.loss == pct(100 / 3) or abs(r.loss.value - 33.3333) < 1e-3
    assert (r.min, r.avg, r.max) == (ms(1), ms(2), ms(3))
    assert r.ok


@pytest.mark.parametrize("text", [WIN_PING_DEAD, LINUX_PING_DEAD])
def test_old_ping_text_no_answer(saved, text: str) -> None:
    saved("ping_192.0.2.10.txt", text)
    r = ping(IP("192.0.2.10"))
    assert (r.sent, r.received) == (2, 0)
    assert r.loss == pct(100)
    assert r.min is None and r.avg is None and r.max is None
    assert r.jitter is None
    assert not r.ok and not bool(r)
    assert str(r) == "2 sent, 0 received, 100% loss"


@pytest.mark.parametrize(("text", "times"), [(WIN_PING, [1, 2, 3]), (LINUX_PING, [1, 3])])
def test_old_ping_text_gives_times_and_jitter(saved, text: str, times: list[float]) -> None:
    """The old texts carry each answer time, so .times and .jitter can be filled."""
    saved("ping_192.0.2.10.txt", text)
    r = ping(IP("192.0.2.10"))
    assert r.times == [ms(t) for t in times]
    changes = [abs(b - a) for a, b in zip(times, times[1:])]
    assert r.jitter == ms(sum(changes) / len(changes))


# ---------------------------------------------------------------- ping_all (58.2, 59.3, 59.4)


def test_ping_all_order_twice_and_text(saved) -> None:
    saved("ping_192.0.2.10.txt", ping_json(3, [1.0, 1.0, 1.0]))
    saved("ping_192.0.2.11.txt", LINUX_PING.replace("192.0.2.10", "192.0.2.11"))
    saved("ping_192.0.2.12.txt", ping_json(3, [None, None, None]))
    hosts: list[object] = [IP("192.0.2.12"), "192.0.2.10", IP("192.0.2.11"), IP("192.0.2.10")]
    rs = ping_all(hosts)  # type: ignore[arg-type]
    assert [r.host for r in rs] == [IP("192.0.2.12"), IP("192.0.2.10"), IP("192.0.2.11"), IP("192.0.2.10")]
    assert [r.received for r in rs] == [0, 3, 2, 3]
    assert [r.ok for r in rs] == [False, True, True, True]
    assert str(rs[1]) == str(rs[3]) and rs[1].times == rs[3].times  # the same host twice: equal results


def test_ping_all_missing_file_names_it(saved) -> None:
    saved("ping_192.0.2.10.txt", ping_json(1, [1.0]))
    with pytest.raises(RuntimeError, match=r"ping_192\.0\.2\.11\.txt"):
        ping_all([IP("192.0.2.10"), IP("192.0.2.11")])


# ---------------------------------------------------------------- trace from saved answers (58.3, 59.3, 59.4)


def test_trace_json_fields(saved) -> None:
    saved(
        "trace_192.0.2.10.txt",
        trace_json([
            [("10.0.0.1", 1.0), ("10.0.0.2", 3.0), ("10.0.0.1", 2.0)],  # two routers at one hop
            [("", None), ("", None), ("", None)],  # no answer
            [("10.0.0.9", 1.0), ("", None), ("10.0.0.9", 3.0)],  # one probe lost
            [("192.0.2.10", 4.0), ("192.0.2.10", 4.0), ("192.0.2.10", 4.0)],  # the target
        ]),
    )
    hops = trace(IP("192.0.2.10"))
    assert [h.number for h in hops] == [1, 2, 3, 4]

    a, b, c, d = hops
    assert a.ip == IP("10.0.0.1")
    assert a.ips == [IP("10.0.0.1"), IP("10.0.0.2")]  # in order, each once
    assert (a.sent, a.received) == (3, 3)
    assert a.loss == pct(0)
    assert (a.min, a.avg, a.max) == (ms(1), ms(2), ms(3))
    assert a.rtt == a.avg

    assert b.ip is None and b.rtt is None
    assert b.ips == []
    assert (b.sent, b.received) == (3, 0)
    assert b.loss == pct(100)
    assert b.min is None and b.avg is None and b.max is None

    assert c.ips == [IP("10.0.0.9")]
    assert (c.sent, c.received) == (3, 2)
    assert c.loss == pct(33.3)  # to one decimal (DESIGN.md 62)
    assert (c.min, c.avg, c.max) == (ms(1), ms(2), ms(3))

    assert d.ip == IP("192.0.2.10") and d.rtt == ms(4)


def test_trace_printed_forms(saved) -> None:
    saved(
        "trace_192.0.2.10.txt",
        trace_json([
            [("10.0.0.1", 1.0), ("10.0.0.1", 2.0)],
            [("", None), ("", None)],
            [("192.0.2.10", 1.5), ("192.0.2.10", 1.5)],
        ]),
    )
    hops = trace(IP("192.0.2.10"), probes=2)
    assert str(hops[0]) == "1  10.0.0.1  1.5ms  0% loss"
    assert str(hops[1]) == "2  *  *  100% loss"


def test_trace_printed_with_one_probe_shows_no_loss(saved) -> None:
    saved("trace_192.0.2.10.txt", trace_json([[("10.0.0.1", 1.5)], [("", None)], [("192.0.2.10", 2.0)]]))
    hops = trace(IP("192.0.2.10"), probes=1)
    assert str(hops[0]) == "1  10.0.0.1  1.5ms"
    assert str(hops[1]) == "2  *  *"


def test_trace_host_as_text(saved) -> None:
    saved("trace_192.0.2.10.txt", trace_json([[("192.0.2.10", 1.0)]]))
    hops = trace("192.0.2.10")  # type: ignore[arg-type]
    assert len(hops) == 1 and hops[0].ip == IP("192.0.2.10")


LINUX_TRACE = """\
traceroute to 192.0.2.10 (192.0.2.10), 30 hops max, 60 byte packets
 1  10.0.0.1  1.000 ms  2.000 ms  3.000 ms
 2  * * *
 3  192.0.2.10  5.000 ms  5.000 ms  5.000 ms
"""

WIN_TRACE = """\

Tracing route to 192.0.2.10 over a maximum of 30 hops

  1     1 ms     2 ms     3 ms  10.0.0.1
  2     *        *        *     Request timed out.
  3     5 ms     5 ms     5 ms  192.0.2.10

Trace complete.
"""


@pytest.mark.parametrize("text", [LINUX_TRACE, WIN_TRACE])
def test_old_trace_text(saved, text: str) -> None:
    saved("trace_192.0.2.10.txt", text)
    hops = trace(IP("192.0.2.10"))
    assert [h.number for h in hops] == [1, 2, 3]
    assert hops[0].ip == IP("10.0.0.1") and hops[0].rtt == ms(2)
    assert hops[1].ip is None and hops[1].rtt is None
    assert hops[2].ip == IP("192.0.2.10") and hops[2].rtt == ms(5)


@pytest.mark.parametrize("text", [LINUX_TRACE, WIN_TRACE])
def test_old_trace_text_new_fields(saved, text: str) -> None:
    saved("trace_192.0.2.10.txt", text)
    a, b, _ = trace(IP("192.0.2.10"))
    assert (a.sent, a.received) == (3, 3)
    assert (a.min, a.avg, a.max) == (ms(1), ms(2), ms(3))
    assert a.ips == [IP("10.0.0.1")]
    assert (b.sent, b.received) == (3, 0)
    assert b.loss == pct(100)
    assert b.ips == []


def test_old_linux_trace_two_routers_at_a_hop(saved) -> None:
    saved(
        "trace_192.0.2.10.txt",
        "traceroute to 192.0.2.10 (192.0.2.10), 30 hops max, 60 byte packets\n"
        " 1  10.0.0.5  1.000 ms 10.0.0.6  2.000 ms  3.000 ms\n"
        " 2  192.0.2.10  4.000 ms  4.000 ms  4.000 ms\n",
    )
    a, _ = trace(IP("192.0.2.10"))
    assert a.ip == IP("10.0.0.5")
    assert a.ips == [IP("10.0.0.5"), IP("10.0.0.6")]


# ---------------------------------------------------------------- live, this machine only


def _same(a: PingResult, b: PingResult) -> None:
    assert (a.host, a.sent, a.received, a.loss) == (b.host, b.sent, b.received, b.loss)
    assert (a.min, a.avg, a.max, a.jitter) == (b.min, b.avg, b.max, b.jitter)
    assert a.times == b.times and a.reason == b.reason and str(a) == str(b)


@pytest.mark.parametrize("size", [56, 112, 224])
def test_live_ping_sizes(live: None, size: int) -> None:
    r = ping(LOOP, count=3, interval=Duration(10, "ms"), size=Size(size, "B"))
    assert r.host == LOOP
    assert (r.sent, r.received) == (3, 3)
    assert r.loss == pct(0)
    assert len(r.times) == 3
    assert r.min is not None and r.avg is not None and r.max is not None
    assert r.min <= r.avg <= r.max
    assert r.jitter is not None
    assert r.ok and bool(r) and r.reason == ""


def test_live_ping_ttl_source_dont_fragment(live: None) -> None:
    r = ping(LOOP, count=2, interval=Duration(10, "ms"), ttl=1, source=LOOP, dont_fragment=True)
    assert r.received == 2


def test_live_ping_text_host(live: None) -> None:
    assert ping("127.0.0.1", count=1).host == LOOP


def test_live_ping_default_count(live: None) -> None:
    r = ping(LOOP)
    assert r.sent == 5 and r.received == 5


def test_live_old_three_value_call(live: None) -> None:
    r = ping(LOOP, 4, Duration(1, "s"))
    assert (r.sent, r.received) == (4, 4)


def test_live_ping_ipv6(live: None) -> None:
    ipv6_loopback()
    r = ping(IP("::1"), count=2, interval=Duration(10, "ms"))
    assert r.host == IP("::1")
    assert r.received == 2


def test_live_ping_all(live: None, monkeypatch: pytest.MonkeyPatch) -> None:
    sent_to: list[list[str]] = []
    real = icmp.echo_many

    def spy(targets: list[str], *a: object, **k: object) -> object:
        sent_to.append(list(targets))
        return real(targets, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(icmp, "echo_many", spy)
    hosts: list[object] = [IP("127.0.0.3"), "127.0.0.1", IP("127.0.0.2"), IP("127.0.0.3")]
    rs = ping_all(hosts)  # type: ignore[arg-type]
    assert [r.host for r in rs] == [IP("127.0.0.3"), LOOP, IP("127.0.0.2"), IP("127.0.0.3")]
    assert all(r.sent == 3 and r.received == 3 for r in rs)
    for targets in sent_to:  # the same host written twice is pinged once
        assert len(targets) == len(set(targets))


def test_live_trace_one_hop(live: None) -> None:
    hops = trace(LOOP)
    assert len(hops) == 1
    h = hops[0]
    assert h.number == 1 and h.ip == LOOP and h.ips == [LOOP]
    assert (h.sent, h.received) == (3, 3)
    assert h.rtt is not None and h.rtt == h.avg


def test_live_trace_old_two_value_call(live: None) -> None:
    hops = trace(LOOP, 5)
    assert len(hops) == 1 and hops[0].ip == LOOP


def test_live_trace_ipv6(live: None) -> None:
    ipv6_loopback()
    hops = trace(IP("::1"), probes=2)
    assert len(hops) == 1 and hops[0].ip == IP("::1")
    assert (hops[0].sent, hops[0].received) == (2, 2)


def test_live_scan_of_a_loopback_net(live: None) -> None:
    found = scan(Net("127.0.0.0/29"))
    assert {str(a) for a in found} == {f"127.0.0.{i}" for i in range(1, 7)}


# ---------------------------------------------------------------- save, then replay (59.4)


def test_save_then_replay_ping(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "saved"
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(folder))
    first_all = ping_all([LOOP, IP("127.0.0.2")], count=2, interval=Duration(10, "ms"))

    f = folder / "reach" / "ping_127.0.0.1.txt"
    data = json.loads(f.read_text(encoding="utf-8"))
    assert set(data) >= {"sent", "times_ms", "reason"}
    assert (folder / "reach" / "ping_127.0.0.2.txt").exists()  # one file per host

    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))

    def boom(*a: object, **k: object) -> object:
        raise AssertionError("a replay sent a probe")

    monkeypatch.setattr(icmp, "echo_many", boom)
    again_all = ping_all([LOOP, IP("127.0.0.2")])
    _same(again_all[1], first_all[1])
    _same(again_all[0], first_all[0])
    _same(ping(LOOP), first_all[0])  # ping reads the file ping_all wrote: the same file


def test_save_then_replay_ping_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "saved"
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(folder))
    first = ping(LOOP, count=3, interval=Duration(10, "ms"))
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    _same(ping(LOOP), first)


def test_save_then_replay_trace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "saved"
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(folder))
    first = trace(LOOP, probes=2)
    data = json.loads((folder / "reach" / "trace_127.0.0.1.txt").read_text(encoding="utf-8"))
    assert isinstance(data["hops"], list) and len(data["hops"]) == 1
    assert len(data["hops"][0]) == 2 and data["hops"][0][0][0] == "127.0.0.1"

    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))

    def boom(*a: object, **k: object) -> object:
        raise AssertionError("a replay sent a probe")

    monkeypatch.setattr(icmp, "trace_hops", boom)
    again = trace(LOOP, probes=2)
    assert [str(h) for h in again] == [str(h) for h in first]
    for a, b in zip(again, first):
        assert (a.number, a.ip, a.ips, a.sent, a.received, a.loss) == (b.number, b.ip, b.ips, b.sent, b.received, b.loss)
        assert (a.min, a.avg, a.max, a.rtt) == (b.min, b.avg, b.max, b.rtt)


def test_save_then_replay_ipv6(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The contract names the file ping_ADDRESS.txt and does not say how ::1 is written in a file
    name; this only checks that the round trip works."""
    ipv6_loopback()
    folder = tmp_path / "saved"
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(folder))
    first = ping(IP("::1"), count=2, interval=Duration(10, "ms"))
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    _same(ping(IP("::1")), first)
