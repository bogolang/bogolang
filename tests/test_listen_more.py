"""Listeners: on syslog|trap|netflow, listen(), stop_listening() (DESIGN.md 29.1, 29.5 to 29.8, 29.11).

Written from the contract, not the code. Every packet goes to 127.0.0.1 on a high port picked free
by the test; the sender is the program under test itself, so every source is 127.0.0.1.
Two tests hold a port on the wildcard address without sending anything: on Windows a socket on
127.0.0.1 does not stop another program from binding 0.0.0.0, so it is the only portable way to
make a port "held by another program".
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
