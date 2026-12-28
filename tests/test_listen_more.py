"""Listeners: on syslog|trap|netflow, listen(), stop_listening() (DESIGN.md 29.1, 29.5 to 29.8, 29.11).

Written from the contract, not the code. Every packet goes to 127.0.0.1 or ::1 on a high port picked
free by the test; the sender is the program under test itself, so every source is 127.0.0.1 or ::1.
A test that needs ::1 skips, with its reason, on a machine that has none (DESIGN.md 91.20, P3-G1).
Some tests hold a port without sending anything. Since step 3a a listener with no `address` refuses a
port held on 0.0.0.0, 127.0.0.1, :: or ::1 alike ("another program already holds it"). Observed on
Windows, where it needs SO_EXCLUSIVEADDRUSE; inferred on Linux until its suite runs (91.20, S3a-11).
"""
from __future__ import annotations

import csv
import ipaddress
import json
import os
import random
import re
import socket
import struct
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from conftest import PROJECT, code, make_build, show, where

# Split from test_listen.py: one file with every listener test needs more memory than the
# 4 GiB Linux test VM has, because the type checker runs inside the test process.
from test_listen import (  # the helpers live in test_listen.py
    free_port, held, _run, _build_and_run, _out, COUNT_KEYS, _counts, _both, HEAD, prog, syslog_line, updown, _trap, _get_request, _v5, FLOW_A, FLOW_B, FLOW_C, _hex,
)


def test_one_block_at_a_time_in_arrival_order_across_listeners(tmp_path: Path) -> None:
    sport, nport = free_port(), free_port()
    p = _build_and_run(tmp_path, prog("""\
        active: list[int] = []
        overlaps: list[int] = []
        order: list[int] = []
        flows: list[int] = []
        on syslog port SPORT from 127.0.0.1 as e:
            Main.active.append(1)
            if len(Main.active) > 1:
                Main.overlaps.append(1)
            n = int(e.message.split()[-1])
            Main.order.append(n)
            time.sleep(0.003)
            Main.active.pop()
            if len(Main.order) + len(Main.flows) == 60:
                stop_listening()
        on netflow port NPORT from 127.0.0.1 as f:
            Main.active.append(1)
            if len(Main.active) > 1:
                Main.overlaps.append(1)
            n = f.packets
            Main.flows.append(n)
            time.sleep(0.003)
            Main.active.pop()
            if len(Main.order) + len(Main.flows) == 60:
                stop_listening()
        """, """\
        for i in range(30):
            Tool.send_udp(SPORT, ("<14>Nov 17 08:00:00 r9 number " + str(i)).encode())
            Tool.send_udp(NPORT, FLOW)
        Tool.show_counts(listen(30s))
        print("got", Main.order == list(range(30)), len(Main.flows), len(Main.overlaps))
        """, SPORT=sport, NPORT=nport, FLOW=_hex(_v5(FLOW_A))))
    assert p.returncode == 0, _both(p)
    assert _out(p) == ["got True 30 0"], _both(p)
    cs = _counts(p)
    assert [(c["kind"], c["port"]) for c in cs] == [("syslog", sport), ("netflow", nport)], cs


def test_listen_gives_counts_in_the_order_of_the_on_lines(tmp_path: Path) -> None:
    a, b, c = free_port(), free_port(), free_port()
    p = _build_and_run(tmp_path, prog("""\
        on netflow port PA from 127.0.0.1:
            pass
        on syslog port PB from 127.0.0.1:
            pass
        on trap port PC from 127.0.0.1:
            pass
        """, """\
        Tool.show_counts(listen(1s))
        Tool.show_counts(listen(1s))
        """, PA=a, PB=b, PC=c), timeout=60)
    assert p.returncode == 0, _both(p)
    cs = _counts(p)
    # the second listen() has no listener open any more: it gives an empty list
    assert [(x["kind"], x["port"], x["received"]) for x in cs] == [("netflow", a, 0), ("syslog", b, 0),
                                                                  ("trap", c, 0)], cs


def test_listen_without_listener_returns_at_once(tmp_path: Path) -> None:
    p = _build_and_run(tmp_path, prog("", """\
        cs = listen(1h)
        print("got", len(cs))
        """), timeout=60)
    assert p.returncode == 0, _both(p)
    assert _out(p) == ["got 0"]


def test_stop_listening_in_a_block_drops_what_waits(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        on syslog port PORT from 127.0.0.1 as e:
            print("got one")
            time.sleep(0.3)
            stop_listening()
        """, """\
        for i in range(5):
            Tool.send_udp(PORT, MSG)
        Tool.show_counts(listen(20s))
        """, PORT=port, MSG=_hex(updown(1))))
    assert p.returncode == 0, _both(p)
    assert _out(p) == ["got one"], _both(p)
    (c,) = _counts(p)
    assert c["handled"] == 1, c


def test_an_error_in_a_block_is_shown_the_listener_goes_on_and_the_run_fails(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        seen: list[str] = []
        on syslog port PORT from 127.0.0.1 as e:
            Main.seen.append(e.message)
            if "Gi0/2," in e.message:
                raise ValueError("broken block")
            print("got", [w for w in e.message.split() if w.startswith("Gi")][0])
            if len(Main.seen) == 3:
                stop_listening()
        """, """\
        Tool.send_udp(PORT, ONE)
        Tool.send_udp(PORT, TWO)
        Tool.send_udp(PORT, THREE)
        Tool.show_counts(listen(20s))
        print("got end")
        """, PORT=port, ONE=_hex(updown(1)), TWO=_hex(updown(2)), THREE=_hex(updown(3))))
    assert p.returncode != 0, _both(p)
    assert _out(p) == ["got Gi0/1,", "got Gi0/3,", "got end"], _both(p)
    assert "broken block" in p.stderr, _both(p)
    assert "Gi0/2" in p.stderr, "the event must be shown with the error\n" + _both(p)


def test_program_end_keeps_listening_until_a_block_stops(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        seen: list[str] = []
        on syslog port PORT from 127.0.0.1 as e:
            Main.seen.append(e.message)
            print("got", len(Main.seen))
            if len(Main.seen) == 2:
                stop_listening()
        """, """\
        Tool.send_udp(PORT, ONE)
        print("got last line")
        Tool.send_udp(PORT, TWO)
        """, PORT=port, ONE=_hex(updown(1)), TWO=_hex(updown(2))), timeout=60)
    assert p.returncode == 0, _both(p)
    out = _out(p)
    assert "got last line" in out and [x for x in out if x != "got last line"] == ["got 1", "got 2"], _both(p)


def test_program_end_with_a_failed_block_exits_non_zero(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        on syslog port PORT from 127.0.0.1 as e:
            stop_listening()
            raise RuntimeError("block failed")
        """, """\
        Tool.send_udp(PORT, ONE)
        """, PORT=port, ONE=_hex(updown(1))), timeout=60)
    assert p.returncode != 0, _both(p)
    assert "block failed" in p.stderr


def test_block_variables_belong_to_one_run(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        seen: list[int] = []
        base = 100
        on syslog port PORT from 127.0.0.1 as e:
            k: int = Main.base
            k += len(Main.seen)
            Main.seen.append(k)
            if len(Main.seen) == 3:
                stop_listening()
        """, """\
        for i in range(3):
            Tool.send_udp(PORT, MSG)
        listen(20s)
        print("got", Main.seen)
        """, PORT=port, MSG=_hex(updown(1))))
    assert p.returncode == 0, _both(p)
    assert _out(p) == ["got [100, 101, 102]"], _both(p)


def test_two_listeners_on_one_port_is_an_error_at_the_second(tmp_path: Path) -> None:
    port = free_port()
    text = prog("""\
        on syslog port PORT from 127.0.0.1:
            print("got a")
        on netflow port PORT from 127.0.0.1:
            print("got b")
        """, """\
        print("got after")
        """, PORT=port)
    second = [s.strip() for s in text.splitlines()].index(f"on netflow port {port} from 127.0.0.1:") + 1
    b = make_build(tmp_path, {"main.bogo": text})
    if not b.ok:
        assert ("main.bogo", second) in where(b), show(b)
        return
    p = _run(tmp_path, timeout=60)
    assert p.returncode != 0, _both(p)
    assert "got after" not in p.stdout
    assert str(second) in p.stderr, _both(p)


def test_a_port_held_by_another_program(tmp_path: Path) -> None:
    port = free_port()
    text = prog("""\
        on syslog port PORT from 127.0.0.1:
            print("got event")
        """, """\
        print("got after")
        """, PORT=port)
    b = make_build(tmp_path, {"main.bogo": text})
    assert b.ok, show(b)
    with held(port):
        p = _run(tmp_path, timeout=60)
    assert p.returncode != 0, _both(p)
    assert "got after" not in p.stdout
    assert re.search(r"another program", p.stderr, re.I), _both(p)
    assert re.search(r"\bport\b", p.stderr), _both(p)


def test_too_many_waiting_events_are_dropped_and_counted(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        gate: threading.Event = threading.Event()
        done: list[int] = []
        on syslog port PORT from 127.0.0.1 as e:
            Main.gate.wait(60.0)
            Main.done.append(1)
        """, """\
        for i in range(12000):
            Tool.send_udp(PORT, b"<14>Nov 17 08:00:00 r9 x")
            if i % 50 == 0:
                time.sleep(0.001)
        time.sleep(1.0)
        Main.gate.set()
        Tool.show_counts(listen(1s))
        print("got", len(Main.done))
        """, "import threading\n", PORT=port), timeout=240)
    assert p.returncode == 0, _both(p)[:3000]
    (c,) = _counts(p)
    (got,) = _out(p)
    done = int(got.split()[1])
    assert c["too_many"] > 0, c
    assert c["handled"] == done, (c, done)
    assert c["handled"] <= 10_001, c  # 10,000 waiting plus the one in the block
    assert c["received"] == c["handled"] + c["too_many"] + c["unreadable"], c
    assert c["received"] <= 12_000 and c["unreadable"] == 0, c


# --- run record ----------------------------------------------------------------------------------


def test_record_has_one_line_at_open_and_one_at_close(tmp_path: Path) -> None:
    port = free_port()
    rec = tmp_path / "record.csv"
    p = _build_and_run(tmp_path, prog("""\
        seen: list[int] = []
        on trap port PORT from 127.0.0.1 as t:
            Main.seen.append(1)
            if len(Main.seen) == 5:
                stop_listening()
        """, """\
        for i in range(5):
            Tool.send_udp(PORT, TRAP)
        Tool.show_counts(listen(20s))
        """, PORT=port, TRAP=_hex(_trap("1.3.6.1.6.3.1.1.5.3", community="c0mm-secret-77"))),
        {"BOGO_RECORD": str(rec)})
    assert p.returncode == 0, _both(p)
    text = rec.read_text(encoding="utf-8")
    with open(rec, encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    assert len(rows) - 1 == 2, rows
    assert "c0mm-secret-77" not in text
    assert "c0mm-secret-77" not in p.stdout + p.stderr


# --- save and replay -----------------------------------------------------------------------------


SYSLOG_RT = """\
seen: list[str] = []
on syslog port PORT from 127.0.0.1 matching "UPDOWN" as e:
    Main.seen.append(e.message)
    print("got", e.severity, e.source, e.device, e.message)
    if len(Main.seen) == 2:
        stop_listening()
"""
SYSLOG_RT_MAIN = """\
SENDS
Tool.show_counts(listen(WAIT))
"""


def test_syslog_round_trip_save_then_replay(tmp_path: Path) -> None:
    port = free_port()
    folder = tmp_path / "saved"
    # the lines of main stand 8 spaces in
    sends = "\n        ".join(f"Tool.send_udp(PORT, {_hex(x)})" for x in
                               (updown(1), syslog_line("%SYS-5-CONFIG_I: Configured"), updown(2)))
    live = prog(SYSLOG_RT, SYSLOG_RT_MAIN, SENDS=sends, WAIT="20s", PORT=port)
    p1 = _build_and_run(tmp_path / "live", live, {"BOGO_SAVE_REPLAY": str(folder)})
    assert p1.returncode == 0, _both(p1)
    assert len(_out(p1)) == 2, _both(p1)
    saved = (folder / "listen" / "syslog.txt").read_text(encoding="utf-8").splitlines()
    # saved after `from` and before `matching`, so that a replay can try another matching
    assert len([s for s in saved if s.strip()]) == 3, saved
    for s in saved:
        if s.strip():
            assert isinstance(json.loads(s), dict), s

    # The same program in replay: no packet is sent and the port must stay closed.
    replay = prog(SYSLOG_RT, SYSLOG_RT_MAIN, SENDS="pass", WAIT="1h", PORT=port)
    with held(port):  # if the program opened the port it would fail here
        p2 = _build_and_run(tmp_path / "replay", replay, {"BOGO_REPLAY": str(folder)}, timeout=90)
    assert p2.returncode == 0, _both(p2)
    assert _out(p2) == _out(p1), (_out(p1), _out(p2))
    (c,) = _counts(p2)
    assert c["handled"] == 2, c


def test_replay_passes_saved_events_through_from_and_matching(tmp_path: Path) -> None:
    port = free_port()
    folder = tmp_path / "saved"
    # the lines of main stand 8 spaces in
    sends = "\n        ".join(f"Tool.send_udp(PORT, {_hex(updown(i))})" for i in (1, 2, 3))
    p1 = _build_and_run(tmp_path / "live", prog("""\
        seen: list[int] = []
        on syslog port PORT from 127.0.0.1 as e:
            Main.seen.append(1)
            if len(Main.seen) == 3:
                stop_listening()
        """, """\
        SENDS
        listen(20s)
        """, SENDS=sends, PORT=port), {"BOGO_SAVE_REPLAY": str(folder)})
    assert p1.returncode == 0, _both(p1)

    p2 = _build_and_run(tmp_path / "match", prog("""\
        on syslog port PORT from 127.0.0.1 matching "Gi0/2," as e:
            print("got", [w for w in e.message.split() if w.startswith("Gi")][0])
        """, """\
        Tool.show_counts(listen(1h))
        """, PORT=port), {"BOGO_REPLAY": str(folder)}, timeout=90)
    assert p2.returncode == 0, _both(p2)
    assert _out(p2) == ["got Gi0/2,"], _both(p2)
    (c,) = _counts(p2)
    assert (c["handled"], c["not_matching"]) == (1, 2), c

    p3 = _build_and_run(tmp_path / "from", prog("""\
        on syslog port PORT from 192.0.2.0/24 as e:
            print("got", e.message)
        """, """\
        Tool.show_counts(listen(1h))
        """, PORT=port), {"BOGO_REPLAY": str(folder)}, timeout=90)
    assert p3.returncode == 0, _both(p3)
    assert _out(p3) == [], _both(p3)
    (c,) = _counts(p3)
    assert (c["handled"], c["not_from"]) == (0, 3), c


def test_replay_without_listen_ends_by_itself(tmp_path: Path) -> None:
    port = free_port()
    folder = tmp_path / "saved"
    p1 = _build_and_run(tmp_path / "live", prog("""\
        on netflow port PORT from 127.0.0.1 as f:
            print("got", f.src, f.dst_port, f.protocol)
            if f.dst_port == 5060:
                stop_listening()
        """, """\
        Tool.send_udp(PORT, PACKET)
        """, PORT=port, PACKET=_hex(_v5(FLOW_A, FLOW_B))), {"BOGO_SAVE_REPLAY": str(folder)}, timeout=60)
    assert p1.returncode == 0, _both(p1)
    assert _out(p1) == ["got 192.0.2.10 443 tcp", "got 192.0.2.11 5060 udp"], _both(p1)
    assert (folder / "listen" / "netflow.txt").exists()

    p2 = _build_and_run(tmp_path / "replay", prog("""\
        on netflow port PORT from 127.0.0.1 as f:
            print("got", f.src, f.dst_port, f.protocol)
        """, """\
        print("got last line")
        """, PORT=port), {"BOGO_REPLAY": str(folder)}, timeout=60)
    assert p2.returncode == 0, _both(p2)
    assert sorted(_out(p2)) == sorted(_out(p1) + ["got last line"]), _both(p2)


def test_trap_save_never_holds_the_community_and_replays(tmp_path: Path) -> None:
    port = free_port()
    folder = tmp_path / "saved"
    secret = "c0mm-secret-77"
    p1 = _build_and_run(tmp_path / "live", prog("""\
        on trap port PORT from 127.0.0.1 as t:
            print("got", t.oid, len(t.values))
            stop_listening()
        """, """\
        Tool.send_udp(PORT, TRAP)
        listen(20s)
        """, PORT=port, TRAP=_hex(_trap("1.3.6.1.6.3.1.1.5.3", community=secret))),
        {"BOGO_SAVE_REPLAY": str(folder)})
    assert p1.returncode == 0, _both(p1)
    raw = (folder / "listen" / "trap.txt").read_bytes()
    assert raw.strip(), "nothing was saved"
    assert secret.encode() not in raw
    assert secret.encode().hex().encode() not in raw.lower()
    for f in folder.rglob("*"):
        if f.is_file():
            assert secret.encode() not in f.read_bytes(), f

    p2 = _build_and_run(tmp_path / "replay", prog("""\
        on trap port PORT from 127.0.0.1 as t:
            print("got", t.oid, len(t.values))
        """, """\
        Tool.show_counts(listen(1h))
        """, PORT=port), {"BOGO_REPLAY": str(folder)}, timeout=90)
    assert p2.returncode == 0, _both(p2)
    assert _out(p2) == _out(p1), _both(p2)


def test_an_event_that_comes_before_the_block_exists_waits_for_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Found on Linux: in a replay the first event reached the handler before Python had bound the
    # function of the block, about two runs in five. Here the function is bound 100 ms late on purpose.
    import threading
    import time

    from bogolang import listen
    from bogolang.net import IP

    folder = tmp_path / "listen"
    folder.mkdir()
    (folder / "syslog.txt").write_text(json.dumps({"from": "127.0.0.1", "event": {
        "raw": "<14>Nov 17 08:00:00 r9 hello", "source": "127.0.0.1",
        "received": "2026-11-17T08:00:00+00:00", "device": "r9"}}) + "\n", encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    listen._reset()
    got: list[str] = []
    scope: dict[str, Any] = {}
    try:
        assert listen.__bogo_on_syslog__(scope, "__bogo_on_1__", None, IP("127.0.0.1"), None)
        time.sleep(0.1)
        scope["__bogo_on_1__"] = lambda e: got.append(str(e.message))
        counts = listen.listen()
    finally:
        listen._reset()
    assert got == ["hello"] and counts[0].handled == 1 and listen.at_end() == 0
    assert threading.active_count() >= 1


# --- step 3a of 0.4.0: IPv6 (DESIGN.md 91.20) ----------------------------------------------------
# In the test process, with real sockets on 127.0.0.1 and ::1 only. A test that needs ::1 skips, with
# the reason, on a machine that has none.

def _collect(monkeypatch: pytest.MonkeyPatch, sources: Any, kind: str = "syslog") -> tuple[Any, list[Any]]:
    """A listener whose events are kept in a list in place of the queue of the blocks."""
    from bogolang import listen
    got: list[Any] = []
    lis = listen._Listener(kind, 5514, sources, None, got.append)
    monkeypatch.setattr(lis, "event", lambda e, wait: got.append(e))
    return lis, got


def _live(monkeypatch: pytest.MonkeyPatch, port: int, sources: Any, address: Any = None) -> list[Any]:
    from bogolang import listen
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    listen._reset()
    got: list[Any] = []
    listen._open("syslog", port, sources, None, got.append, address)
    return got


def _wait_for(got: list[Any], n: int) -> None:
    import time
    end = time.monotonic() + 10
    while len(got) < n and time.monotonic() < end:
        time.sleep(0.02)


def _send(family: socket.AddressFamily, to: str, port: int, data: bytes) -> None:
    with socket.socket(family, socket.SOCK_DGRAM) as s:
        s.sendto(data, (to, port))


def test_3a_no_address_hears_ipv4_and_ipv6_on_one_socket(monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    from bogolang import listen
    from bogolang.net import IP
    from test_listen import v6_free_port
    port = v6_free_port()
    got = _live(monkeypatch, port, [IP("127.0.0.1"), IP("::1")])
    try:
        _send(socket.AF_INET, "127.0.0.1", port, updown(4))
        _send(socket.AF_INET6, "::1", port, updown(6))
        _wait_for(got, 2)
    finally:
        counts = listen._close()
    assert sorted(str(e.source) for e in got) == ["127.0.0.1", "::1"]
    assert (counts[0].received, counts[0].not_from, counts[0].unreadable) == (2, 0, 0)
    assert f"bogo: listening for syslog on UDP port {port}, IPv4 and IPv6." in capsys.readouterr().err


def test_3a_a_0_3_0_script_on_ipv4_sees_source_and_saves_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # the IPv4 sender arrives on the socket of both families as ::ffff:127.0.0.1; .source, the device and the
    # saved file are those of 0.3.0 (3a-5)
    from bogolang import listen
    from bogolang.device import Device
    from bogolang.net import IP
    port = free_port()
    got = _live(monkeypatch, port, [Device(name="r1", ip=IP("127.0.0.1"))])
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    try:
        _send(socket.AF_INET, "127.0.0.1", port, updown(1))
        _wait_for(got, 1)
    finally:
        listen._close()
    (e,) = got
    assert (e.source, str(e.source), e.device) == (IP("127.0.0.1"), "127.0.0.1", "r1")
    (saved,) = (tmp_path / "listen" / "syslog.txt").read_text(encoding="utf-8").splitlines()
    assert json.loads(saved)["from"] == "127.0.0.1" and json.loads(saved)["event"]["source"] == "127.0.0.1"


def test_3a_address_ipv6_hears_ipv6_alone(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from bogolang import listen
    from bogolang.net import IP
    from test_listen import v6_free_port
    port = v6_free_port()
    got = _live(monkeypatch, port, [IP("::1")], IP("::1"))
    try:
        _send(socket.AF_INET6, "::1", port, updown(6))
        _wait_for(got, 1)
    finally:
        listen._close()
    assert [str(e.source) for e in got] == ["::1"]
    assert f"on UDP port {port}, IPv6 only." in capsys.readouterr().err


@pytest.mark.parametrize("address, family, v6only, families", [
    (None, socket.AF_INET6, 0, "IPv4 and IPv6"), ("127.0.0.1", socket.AF_INET, None, "IPv4 only"),
    ("0.0.0.0", socket.AF_INET, None, "IPv4 only"), ("::1", socket.AF_INET6, 1, "IPv6 only"),
])
def test_3a_the_bind_rule(address: str | None, family: socket.AddressFamily, v6only: int | None, families: str) -> None:
    from bogolang import listen
    from bogolang.net import IP
    if family == socket.AF_INET6:
        from test_listen import v6_free_port
        v6_free_port()  # skips on a machine with no ::1
    s, said = listen._bind("syslog", 0, None if address is None else IP(address))
    try:
        assert (s.family, said) == (family, families)
        if v6only is not None:
            assert s.getsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY) == v6only
    finally:
        s.close()


@pytest.mark.parametrize("holder", ["0.0.0.0", "127.0.0.1", "::", "::1"])
def test_3a_a_port_held_by_another_program_on_either_family_is_said(holder: str) -> None:
    # found on Windows: the socket of both families was bound over a port held on 0.0.0.0, and heard nothing
    from bogolang import listen
    from test_listen import v6_free_port
    port = v6_free_port()
    h = socket.socket(socket.AF_INET6 if ":" in holder else socket.AF_INET, socket.SOCK_DGRAM)
    try:
        h.bind((holder, port))
        with pytest.raises(RuntimeError) as e:
            listen._bind("syslog", port)
    finally:
        h.close()
    assert str(e.value) == (f"on syslog: UDP port {port} cannot be opened: another program already holds it. Stop that "
                            f"program, or use another port, for example: on syslog port {port + 5000} ....")


@pytest.mark.parametrize("from_v6", [True, False])
def test_3a_no_ipv6_on_this_computer_falls_back_to_ipv4(monkeypatch: pytest.MonkeyPatch,
                                                        capsys: pytest.CaptureFixture[str], from_v6: bool) -> None:
    # 3a-2: the computer is made to look as one with IPv6 switched off; the line is said only when from names IPv6
    from bogolang import listen
    from bogolang.device import Device
    from bogolang.net import IP
    monkeypatch.setattr(socket, "has_ipv6", False)
    port = free_port()
    sources = [Device(name="c6", ip=IP("2001:db8::6")), IP("127.0.0.1")] if from_v6 else [IP("127.0.0.1")]
    got = _live(monkeypatch, port, sources)
    try:
        _send(socket.AF_INET, "127.0.0.1", port, updown(1))
        _wait_for(got, 1)
    finally:
        listen._close()
    err = capsys.readouterr().err
    assert [str(e.source) for e in got] == ["127.0.0.1"]
    assert f"on UDP port {port}, IPv4 only." in err
    line = "bogo: on syslog: IPv6 is not available on this computer, so nothing from c6 (2001:db8::6) can arrive."
    assert (line in err.splitlines()) is from_v6, err


def test_3a_a_zone_in_from_or_on_a_device_is_refused_at_the_start() -> None:
    from bogolang import listen
    from bogolang.device import Device
    from bogolang.net import IP
    with pytest.raises(ValueError) as e:
        listen._Listener("trap", 162, [IP("192.0.2.1"), IP("fe80::db8:1%eth0")], None, print)
    assert str(e.value) == ("on trap: fe80::db8:1%eth0 in from, which carries a zone (%eth0). A listener does not tell "
                            "one link from another: write the address without its zone, fe80::db8:1.")
    with pytest.raises(ValueError, match=r"^on syslog: the device c6 has the address fe80::1%12, which carries a zone"):
        listen._Listener("syslog", 514, Device(name="c6", ip=IP("fe80::1%12")), None, print)


@pytest.mark.parametrize("replay", [False, True])
def test_3a_a_link_local_address_to_listen_on_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         replay: bool) -> None:
    from bogolang import listen
    from bogolang.net import IP
    listen._reset()
    if replay:
        (tmp_path / "listen").mkdir()
        (tmp_path / "listen" / "syslog.txt").write_text("", encoding="utf-8")
        monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    else:
        monkeypatch.delenv("BOGO_REPLAY", raising=False)
    with pytest.raises(ValueError) as e:
        listen._open("syslog", 45514, [IP("2001:db8::5")], None, print, IP("fe80::1"))
    assert str(e.value) == ("on syslog: address fe80::1 is a link-local address. A listener does not take one in this "
                            "version: give a global address of this computer, or no address to hear every one.")
    assert listen._close() == []  # nothing was opened


def test_3a_everybody_is_written_per_family(monkeypatch: pytest.MonkeyPatch) -> None:
    # 3a-6: 0.0.0.0/0 stays IPv4 only, ::/0 is every IPv6 sender
    from bogolang.net import IP, Net
    v4, _ = _collect(monkeypatch, Net("0.0.0.0/0"))
    both, _ = _collect(monkeypatch, [Net("0.0.0.0/0"), Net("::/0")])
    assert v4.accepts(IP("192.0.2.1")) and not v4.accepts(IP("2001:db8::1"))
    assert both.accepts(IP("192.0.2.1")) and both.accepts(IP("2001:db8::1")) and both.accepts(IP("fe80::1"))


def test_3a_a_mapped_from_entry_is_its_ipv4_address(monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang.net import IP
    lis, got = _collect(monkeypatch, [IP("::ffff:192.0.2.14")])
    lis.packet(updown(1), ("::ffff:192.0.2.14", 514, 0, 0))
    lis.packet(updown(2), ("192.0.2.14", 514))
    assert [str(e.source) for e in got] == ["192.0.2.14", "192.0.2.14"]


def _real(name: str) -> list[tuple[str, str, str, int, bytes]]:
    from test_real_packets import lines
    return lines(name)


@pytest.mark.parametrize("name", ["syslog-udp-ipv6-rfc3164.hex.txt", "syslog-udp-ipv6-rfc5424.hex.txt",
                                  "trap-udp-ipv6-v2c.hex.txt"])
@pytest.mark.parametrize("zone", ["eth0", "12"])
def test_3a_real_ipv6_packets_from_a_link_local_sender_with_a_zone(monkeypatch: pytest.MonkeyPatch, name: str,
                                                                   zone: str) -> None:
    # 3a-3: the zone a live socket gives (Linux by name, Windows by number) is dropped; from names the bare address
    from bogolang.net import IP
    rows = _real(name)
    sender = rows[0][2]
    assert IP(sender).to_python().is_link_local and "%" not in sender
    lis, got = _collect(monkeypatch, [IP(sender)], "trap" if name.startswith("trap") else "syslog")
    for _, _, who, port, data in rows:
        lis.packet(data, (f"{who}%{zone}", port, 0, 2))
    c = lis.count
    assert (c.received, c.not_from, c.unreadable) == (len(rows), 0, 0)
    assert len(got) == len(rows) and {str(e.source) for e in got} == {sender}


@pytest.mark.parametrize("name", ["syslog-udp-ipv4-rfc3164.hex.txt", "syslog-udp-ipv4-rfc5424.hex.txt",
                                  "trap-udp-ipv4-v2c.hex.txt"])
def test_3a_real_ipv4_packets_mapped_read_as_plain_ipv4(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    # 3a-5: the same packets given as a socket of both families gives them, and as an IPv4 socket gives them
    from bogolang.net import IP
    rows = _real(name)
    kind = "trap" if name.startswith("trap") else "syslog"
    lis, got = _collect(monkeypatch, [IP(rows[0][2])], kind)
    plain, before = _collect(monkeypatch, [IP(rows[0][2])], kind)
    for _, _, who, port, data in rows:
        lis.packet(data, (f"::ffff:{who}", port, 0, 0))
        plain.packet(data, (who, port))
    assert (lis.count.received, lis.count.not_from, lis.count.unreadable) == (len(rows), 0, 0)
    assert [(str(e.source), repr(e)) for e in got] == [(str(e.source), repr(e)) for e in before]
    assert {str(e.source) for e in got} == {rows[0][2]}


# --- the fix round of step 3a (DESIGN.md 91.20, R1 to R13) ------------------------------------------------------

def test_3a_a_device_written_in_the_mapped_form_gets_its_name(monkeypatch: pytest.MonkeyPatch) -> None:
    # S3a-2 (planted fault F15): the device is found by its IPv4 address
    from bogolang.device import Device
    from bogolang.net import IP
    lis, got = _collect(monkeypatch, [Device(name="m4", ip=IP("::ffff:192.0.2.14"))])
    lis.packet(updown(1), ("::ffff:192.0.2.14", 514, 0, 0))
    lis.packet(updown(2), ("192.0.2.14", 514))
    assert [(str(e.source), e.device) for e in got] == [("192.0.2.14", "m4"), ("192.0.2.14", "m4")]


@pytest.mark.parametrize("address", [("not an address", 1), ("", 1), ()])
def test_3a_a_sender_that_is_no_address_is_not_from(monkeypatch: pytest.MonkeyPatch, address: tuple[Any, ...]) -> None:
    # planted fault F24, and R10: counted in .not_from, never .unreadable; an empty tuple is a ValueError too
    from bogolang import listen
    from bogolang.net import Net
    with pytest.raises(ValueError):
        listen._sender(address)
    lis, got = _collect(monkeypatch, [Net("0.0.0.0/0"), Net("::/0")])
    lis.packet(updown(1), address)
    assert (lis.count.received, lis.count.not_from, lis.count.unreadable, got) == (1, 1, 0, [])


@pytest.mark.parametrize("address, said", [
    ("2001:db8::1%eth0", "on syslog: address 2001:db8::1%eth0 carries a zone (%eth0). A listener does not take a "
                         "zone: write the address without it, 2001:db8::1."),
    ("::1%1", "on syslog: address ::1%1 carries a zone (%1). A listener does not take a zone: write the address "
              "without it, ::1."),
    ("fe80::1%eth0", "on syslog: address fe80::1%eth0 is a link-local address and carries a zone (%eth0). A listener "
                     "takes neither in this version: give a global address of this computer, or no address to hear "
                     "every one."),
])
@pytest.mark.parametrize("replay", [False, True])
def test_3a_an_address_with_a_zone_is_refused_at_the_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                           address: str, said: str, replay: bool) -> None:
    # R1
    from bogolang import listen
    from bogolang.net import IP
    listen._reset()
    if replay:
        (tmp_path / "listen").mkdir()
        (tmp_path / "listen" / "syslog.txt").write_text("", encoding="utf-8")
        monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    else:
        monkeypatch.delenv("BOGO_REPLAY", raising=False)
    with pytest.raises(ValueError) as e:
        listen._open("syslog", 45514, [IP("2001:db8::5")], None, print, IP(address))
    assert str(e.value) == said
    assert listen._close() == []


@pytest.mark.parametrize("port, low", [(514, True), (45514, False)])
def test_3a_access_denied_speaks_of_1024_only_below_it(monkeypatch: pytest.MonkeyPatch, port: int, low: bool) -> None:
    # R2: the bind is made to answer "access denied", as Windows does for a port held with the exclusive option
    from bogolang import listen

    class Denied(socket.socket):
        def bind(self, where: Any) -> None:
            raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(listen.socket, "socket", Denied)
    with pytest.raises(RuntimeError) as e:
        listen._bind("syslog", port)
    said = str(e.value)
    assert said.startswith(f"on syslog: UDP port {port} cannot be opened: ")
    if low:
        assert "only an administrator open a port below 1024" in said
    else:
        assert "below 1024" not in said and "another program already holds it, or the system keeps it for itself" in said


def test_3a_an_ipv6_address_on_a_computer_with_no_ipv6_gives_a_sentence(monkeypatch: pytest.MonkeyPatch) -> None:
    # R7
    from bogolang import listen
    from bogolang.net import IP
    real = socket.socket

    class NoSix(real):  # type: ignore[misc, valid-type]
        def __init__(self, family: int = -1, *a: Any, **k: Any) -> None:
            if family == socket.AF_INET6:
                raise OSError(97, "Address family not supported by protocol")
            super().__init__(family, *a, **k)

    monkeypatch.setattr(listen.socket, "socket", NoSix)
    with pytest.raises(RuntimeError) as e:
        listen._bind("syslog", 45514, IP("2001:db8::1"))
    assert str(e.value) == ("on syslog: UDP port 45514 cannot be opened: IPv6 is not available on this computer, so it "
                            "cannot listen on 2001:db8::1. Give an IPv4 address, or no address.")


def test_3a_a_mapped_address_binds_as_its_ipv4_address(monkeypatch: pytest.MonkeyPatch) -> None:
    # R8
    from bogolang import listen
    from bogolang.net import IP
    port = free_port()
    got = _live(monkeypatch, port, [IP("127.0.0.1")], IP("::ffff:127.0.0.1"))
    try:
        assert listen._LISTENERS[0].sock is not None and listen._LISTENERS[0].sock.family == socket.AF_INET
        _send(socket.AF_INET, "127.0.0.1", port, updown(1))
        _wait_for(got, 1)
    finally:
        listen._close()
    assert [str(e.source) for e in got] == ["127.0.0.1"]

