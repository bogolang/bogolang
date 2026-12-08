"""alert when (DESIGN.md 29.1, 29.3, 29.5, 29.11), written from the contract, not the code.

No test contacts anything. The clock is moved with BOGO_NOW: by monkeypatch for the helper,
and by the program itself (os.environ) for the program tests, so nothing waits in real time.
"""
from __future__ import annotations

import csv
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from conftest import PROJECT, code, in_main, make_build, show, where

from bogolang import device, flow
from bogolang.device import Device, RecordEntry
from bogolang.net import IP, Intf
from bogolang.reach import Moment
from bogolang.units import Duration

T0 = datetime.fromisoformat("2026-11-16T03:00:00+01:00")
MOD = "main"


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    flow._forget_alerts()
    device._RECORD.clear()
    monkeypatch.setenv("BOGO_NOW", T0.isoformat())
    yield
    flow._forget_alerts()
    device._RECORD.clear()


def _at(mp: pytest.MonkeyPatch, minutes: float) -> datetime:
    t = T0 + timedelta(minutes=minutes)
    mp.setenv("BOGO_NOW", t.isoformat())
    return t


def _alert(cond: object, period: Duration, key: object = None, line: int = 10, module: str = MOD) -> flow.Alert | None:
    return flow.__bogo_alert__(module, line, cond, period, key)


def _turns(mp: pytest.MonkeyPatch, seq: list[tuple[float, bool]], period: Duration,
           key: object = None, line: int = 10) -> list[tuple[float, flow.Alert]]:
    """Call the helper once per (minute, condition); keep the turns that gave an Alert."""
    out: list[tuple[float, flow.Alert]] = []
    for m, c in seq:
        _at(mp, m)
        a = _alert(c, period, key, line)
        if a is not None:
            out.append((m, a))
    return out


def _moment(minutes: float) -> Moment:
    return Moment(T0 + timedelta(minutes=minutes))


THREE = Duration(3, "min")
ZERO = Duration(0, "s")


# The helper: raise, clear, reset.

def test_raises_once_after_the_whole_period_then_clears_once(monkeypatch: pytest.MonkeyPatch) -> None:
    seq = [(0, True), (1, True), (2, True), (3, True), (4, True), (5, False), (6, False), (7, False)]
    got = _turns(monkeypatch, seq, THREE)
    assert [m for m, _ in got] == [3, 5], got
    up, down = got[0][1], got[1][1]
    assert up.raised is True and up.cleared is False
    assert down.raised is False and down.cleared is True
    assert up.since == _moment(0)
    assert up.lasted >= THREE
    assert up.lasted == Duration(3, "min")
    # since stays the start of the run of true turns; lasted runs to the clear turn
    assert down.since == _moment(0)
    assert down.lasted == Duration(5, "min")


def test_values_have_their_types(monkeypatch: pytest.MonkeyPatch) -> None:
    got = _turns(monkeypatch, [(0, True), (0.5, False)], ZERO)
    assert len(got) == 2
    for _, a in got:
        assert isinstance(a, flow.Alert)
        assert type(a.raised) is bool and type(a.cleared) is bool
        assert isinstance(a.since, Moment)
        assert isinstance(a.lasted, Duration)


def test_not_raised_before_the_period_is_reached(monkeypatch: pytest.MonkeyPatch) -> None:
    got = _turns(monkeypatch, [(0, True), (1, True), (2, True), (2.99, True)], THREE)
    assert got == []


def test_irregular_turns_raise_on_the_first_turn_past_the_period(monkeypatch: pytest.MonkeyPatch) -> None:
    got = _turns(monkeypatch, [(0, True), (2.5, True), (4, True), (5, True)], THREE)
    assert [m for m, _ in got] == [4]
    assert got[0][1].since == _moment(0)
    assert got[0][1].lasted == Duration(4, "min")


def test_one_false_turn_starts_the_count_again(monkeypatch: pytest.MonkeyPatch) -> None:
    seq = [(0, True), (1, True), (2, True), (2.5, False), (3, True), (4, True), (5, True), (5.5, True), (6, True)]
    got = _turns(monkeypatch, seq, THREE)
    assert [m for m, _ in got] == [6], got
    assert got[0][1].raised and got[0][1].since == _moment(3)


def test_false_turns_before_a_raise_never_run_the_block(monkeypatch: pytest.MonkeyPatch) -> None:
    got = _turns(monkeypatch, [(0, False), (1, True), (2, False), (3, False)], THREE)
    assert got == []  # a clear needs a raise first


def test_for_0s_raises_on_the_first_true_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    got = _turns(monkeypatch, [(0, False), (1, True), (2, True), (3, False), (4, True)], ZERO)
    assert [(m, a.raised) for m, a in got] == [(1, True), (3, False), (4, True)]
    assert got[0][1].since == _moment(1)
    assert got[2][1].since == _moment(4)


def test_after_a_clear_raising_needs_the_whole_period_again(monkeypatch: pytest.MonkeyPatch) -> None:
    seq = [(0, True), (3, True), (4, False), (5, True), (6, True), (7, True), (8, True), (9, False)]
    got = _turns(monkeypatch, seq, THREE)
    assert [(m, a.raised) for m, a in got] == [(3, True), (4, False), (8, True), (9, False)], got
    assert got[2][1].since == _moment(5)


def test_condition_is_read_by_truth(monkeypatch: pytest.MonkeyPatch) -> None:
    _at(monkeypatch, 0)
    assert _alert(0, ZERO) is None
    a = _alert("yes", ZERO)
    assert a is not None and a.raised
    _at(monkeypatch, 1)
    b = _alert([], ZERO)
    assert b is not None and b.cleared


# The helper: memories.

def test_memory_is_separate_per_line_and_per_module(monkeypatch: pytest.MonkeyPatch) -> None:
    _at(monkeypatch, 0)
    assert _alert(True, THREE, line=10) is None
    _at(monkeypatch, 2)
    assert _alert(True, THREE, line=20) is None
    assert flow.__bogo_alert__("other", 10, True, THREE, None) is None
    _at(monkeypatch, 3)
    a = _alert(True, THREE, line=10)
    assert a is not None and a.raised
    assert _alert(True, THREE, line=20) is None  # true only since minute 2
    assert flow.__bogo_alert__("other", 10, True, THREE, None) is None
    _at(monkeypatch, 5)
    b = _alert(True, THREE, line=20)
    assert b is not None and b.raised and b.since == _moment(2)


def test_memory_is_separate_per_text_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _at(monkeypatch, 0)
    assert _alert(True, THREE, "r1") is None
    assert _alert(False, THREE, "r2") is None
    _at(monkeypatch, 3)
    a = _alert(True, THREE, "r1")
    assert a is not None and a.raised
    assert _alert(True, THREE, "r2") is None
    _at(monkeypatch, 4)
    # r2 false clears nothing of r1
    assert _alert(False, THREE, "r2") is None
    assert _alert(True, THREE, "r1") is None


def test_two_devices_with_the_same_name_are_one_key(monkeypatch: pytest.MonkeyPatch) -> None:
    d1 = Device(name="r1", ip=IP("192.0.2.1"), platform="iosxe")
    d1b = Device(name="r1", ip=IP("192.0.2.1"), platform="iosxe")
    d2 = Device(name="r2", ip=IP("192.0.2.2"), platform="iosxe")
    _at(monkeypatch, 0)
    assert _alert(True, THREE, d1) is None
    assert _alert(True, THREE, d2) is None
    _at(monkeypatch, 3)
    a = _alert(True, THREE, d1b)  # a new object, same device
    assert a is not None and a.raised and a.since == _moment(0)
    assert _alert(False, THREE, d2) is None  # never raised: nothing to clear
    _at(monkeypatch, 4)
    c = _alert(False, THREE, d1)
    assert c is not None and c.cleared


def test_equal_addresses_and_interfaces_are_one_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _at(monkeypatch, 0)
    assert _alert(True, THREE, IP("192.0.2.9")) is None
    assert _alert(True, THREE, Intf("Gi1/0/24")) is None
    _at(monkeypatch, 3)
    a = _alert(True, THREE, IP("192.0.2.9"))
    assert a is not None and a.raised
    b = _alert(True, THREE, Intf("GigabitEthernet1/0/24"))
    assert b is not None and b.raised


def test_keys_of_different_kinds_do_not_collide(monkeypatch: pytest.MonkeyPatch) -> None:
    d1 = Device(name="r1", ip=IP("192.0.2.1"), platform="iosxe")
    _at(monkeypatch, 0)
    assert _alert(True, THREE, d1) is None
    assert _alert(True, THREE, IP("192.0.2.1")) is None
    _at(monkeypatch, 2)
    # texts that print like the keys above start their own memories
    assert _alert(True, THREE, "r1") is None
    assert _alert(True, THREE, "192.0.2.1") is None
    _at(monkeypatch, 3)
    assert _alert(True, THREE, "r1") is None
    assert _alert(True, THREE, "192.0.2.1") is None
    a = _alert(True, THREE, d1)
    b = _alert(True, THREE, IP("192.0.2.1"))
    assert a is not None and a.raised and b is not None and b.raised


def test_forget_alerts_empties_the_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    _at(monkeypatch, 0)
    assert _alert(True, ZERO) is not None
    flow._forget_alerts()
    _at(monkeypatch, 1)
    assert _alert(False, ZERO) is None  # the raise was forgotten: no clear
    a = _alert(True, ZERO)
    assert a is not None and a.raised and a.since == _moment(1)


def test_importable_from_the_prelude() -> None:
    from bogolang import prelude

    assert prelude.__bogo_alert__ is flow.__bogo_alert__


# Run record.

def test_record_has_one_entry_per_raise_and_per_clear(monkeypatch: pytest.MonkeyPatch) -> None:
    seq = [(0, True), (1, True), (2, True), (3, True), (4, True), (5, False), (6, False),
           (7, True), (8, False)]
    got = _turns(monkeypatch, seq, THREE)
    assert len(got) == 2
    assert len(device._RECORD) == 2
    assert all(isinstance(e, RecordEntry) for e in device._RECORD)


def test_record_counts_each_key(monkeypatch: pytest.MonkeyPatch) -> None:
    for m, c in [(0, True), (1, False), (2, True)]:
        _at(monkeypatch, m)
        for k in ("r1", "r2", "r3"):
            _alert(c, ZERO, k)
    assert len(device._RECORD) == 9


# Threads.

def test_many_threads_on_one_key_raise_exactly_once(monkeypatch: pytest.MonkeyPatch) -> None:
    n = 32
    start = threading.Barrier(n)
    results: list[flow.Alert | None] = []
    lock = threading.Lock()

    def one() -> None:
        start.wait()
        r = _alert(True, ZERO, "r1")
        with lock:
            results.append(r)

    ts = [threading.Thread(target=one) for _ in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert len(results) == n
    assert sum(1 for r in results if r is not None) == 1
    assert len(device._RECORD) == 1


def test_many_threads_on_many_keys_raise_once_per_key(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = [f"r{i}" for i in range(40)]
    rounds = 3
    start = threading.Barrier(len(keys) * rounds)
    raised: list[str] = []
    lock = threading.Lock()

    def one(k: str) -> None:
        start.wait()
        r = _alert(True, ZERO, k)
        if r is not None:
            with lock:
                raised.append(k)

    ts = [threading.Thread(target=one, args=(k,)) for k in keys for _ in range(rounds)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert sorted(raised) == sorted(keys)
    assert len(device._RECORD) == len(keys)


# The checker.

ALERT_OK = in_main("""\
    every 1s:
        x = 3
        alert when x > 2 for 0s as a:
            print(a.raised)
        break
    """)


def test_check_direct_in_every_needs_no_per(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": ALERT_OK})
    assert b.ok, show(b)


def _errors(tmp_path: Path, text: str) -> set[tuple[str, int]]:
    b = make_build(tmp_path, {"main.bogo": text})
    assert not b.ok, "the checker accepted:\n" + text
    return where(b)


def test_check_refuses_alert_outside_every(tmp_path: Path) -> None:
    assert ("main.bogo", 6) in _errors(tmp_path, in_main("""\
        x = 3
        alert when x > 2 for 1min:
            print("bad")
        """))


def test_check_refuses_alert_in_a_plain_loop_or_while(tmp_path: Path) -> None:
    errs = _errors(tmp_path, in_main("""\
        xs: list[int] = [1, 2]
        for x in xs:
            alert when x > 1 for 1min per x as a:
                print(a.raised)
        """))
    assert ("main.bogo", 7) in errs


def test_check_refuses_alert_in_a_function_called_from_every(tmp_path: Path) -> None:
    # The function is a method of another class; its alert when stands on line 5.
    errs = _errors(tmp_path, in_main("""\
        every 1s:
            Look.look(3)
            break
        """, top="""\
        class Look:
            @staticmethod
            def look(x: int) -> None:
                alert when x > 2 for 1min:
                    print("bad")
        """))
    assert ("main.bogo", 5) in errs


def test_check_refuses_alert_in_a_function_defined_inside_every(tmp_path: Path) -> None:
    errs = _errors(tmp_path, in_main("""\
        every 1s:
            def look(x: int) -> None:
                alert when x > 2 for 1min:
                    print("bad")
            look(3)
            break
        """))
    assert ("main.bogo", 7) in errs


def test_check_refuses_alert_in_a_for_inside_every_without_per(tmp_path: Path) -> None:
    errs = _errors(tmp_path, in_main("""\
        xs: list[int] = [1, 2]
        every 1s:
            for x in xs:
                alert when x > 1 for 1min:
                    print("bad")
            for y in xs parallel 2:
                alert when y > 1 for 1min as a:
                    print(a.raised)
            break
        """))
    assert errs == {("main.bogo", 8), ("main.bogo", 11)}


def test_check_accepts_alert_in_a_for_inside_every_with_per(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        devs: list[Device] = [Device(name="r1", ip=192.0.2.1, platform="iosxe")]
        names: list[str] = ["a", "b"]
        every 1s:
            for d in devs parallel 2:
                alert when d.name == "r1" for 3min per d as a:
                    print(d.name, a.raised, a.lasted)
            for n in names:
                for k in range(2):
                    alert when k > 0 for 0s per n:
                        print(n)
            for ip in [192.0.2.1, 192.0.2.2]:
                alert when True for 1min per ip:
                    pass
            break
        """)})
    assert b.ok, show(b)


def test_check_refuses_change_inside_an_alert_block(tmp_path: Path) -> None:
    errs = _errors(tmp_path, in_main("""\
        d = Device(name="r1", ip=192.0.2.1, platform="iosxe")
        every 1s:
            alert when True for 0s as a:
                if a.raised:
                    change on d:
                        apply:
                            interface Gi1/0/1
                             shutdown
                        rollback:
                            interface Gi1/0/1
                             no shutdown
            break
        """))
    assert ("main.bogo", 9) in errs, errs


@pytest.mark.parametrize("header", [
    "alert when x > 2:",                 # no for DURATION
    "alert when for 1min:",              # no condition
    "alert when x > 2 for 1min",         # no colon
    "alert when x > 2 for 1min as a.b:",  # as: not one plain name
    "alert when x > 2 for 1min as a, b:",
    "alert when x > 2 for 1min as 3:",
    "alert when x > 2 for 1min as:",
])
def test_check_refuses_a_broken_header(tmp_path: Path, header: str) -> None:
    errs = _errors(tmp_path, in_main(f"""\
        x = 3
        every 1s:
            {header}
                print("bad")
            break
        """))
    assert ("main.bogo", 7) in errs, errs


def test_check_knows_the_types_of_the_alert_name(tmp_path: Path) -> None:
    errs = _errors(tmp_path, in_main("""\
        every 1s:
            alert when True for 1min as a:
                ok1: bool = a.raised
                ok2: bool = a.cleared
                ok3: Moment = a.since
                ok4: Duration = a.lasted
                bad1 = a.lasted + 1
                bad2 = a.nothing
                bad3: int = a.since
                bad4: str = a.raised
            break
        """))
    assert errs == {("main.bogo", n) for n in (11, 12, 13, 14)}, errs


def test_alert_and_per_stay_ordinary_names(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        def alert(x: int) -> int:
            return x + 1

        per = 2
        print("call", alert(per))

        def names() -> None:
            alert = 3
            per = 4
            when = 5
            print("names", alert, per, when)

        names()
        every 1ms:
            alert2 = alert(1)
            per2 = per * 2
            print("in every", alert2, per2)
            break
        """)})
    assert b.ok, show(b)
    p = _run(tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["call 3", "names 3 4 5", "in every 2 4"], p.stdout


# Programs. Each sets BOGO_NOW itself per turn of a fast every block.

def _run(tmp_path: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    root = tmp_path / "src"
    gen = tmp_path / "gen"
    full = {k: v for k, v in os.environ.items()
            if k not in ("BOGO_NOW", "BOGO_YES", "BOGO_DRY", "BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_RECORD")}
    full["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), full.get("PYTHONPATH")]))
    full["PYTHONIOENCODING"] = "utf-8"
    full.update(env or {})
    return subprocess.run(
        [sys.executable, "-m", "bogolang._exec", str(root), str(gen), str(root / "main.bogo")],
        cwd=tmp_path, env=full, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )


def _lines(out: str) -> list[str]:
    return [s.strip() for s in out.splitlines() if s.strip()]


def _build_and_run(tmp_path: Path, text: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    b = make_build(tmp_path, {"main.bogo": text})
    assert b.ok, show(b)
    return _run(tmp_path, env)


# The imports stand at the top of the file; the clock lines open main.
CLOCK_TOP = """\
import os
from datetime import datetime, timedelta
"""
CLOCK = """\
t0 = datetime.fromisoformat("2026-11-16T03:00:00+01:00")
turn = 0
def tick(n: int) -> None:
    os.environ["BOGO_NOW"] = (t0 + timedelta(minutes=n)).isoformat()
"""


def test_program_raise_and_clear_with_as(tmp_path: Path) -> None:
    p = _build_and_run(tmp_path, in_main(CLOCK + code("""\
        bad: list[bool] = [True, True, True, True, True, False, False, True, False]
        every 1ms:
            tick(turn)
            alert when bad[turn] for 3min as a:
                if a.raised:
                    print("raised", turn, a.since.in_zone("UTC").clock, a.lasted)
                else:
                    print("cleared", turn, a.cleared, a.lasted)
            turn += 1
            if turn == len(bad):
                break
        print("end", turn)
        """), top=CLOCK_TOP))
    assert p.returncode == 0, p.stdout + p.stderr
    out = _lines(p.stdout)
    assert len(out) == 3, out
    assert out[0].startswith("raised 3 02:00 "), out
    assert out[1].startswith("cleared 5 True "), out
    assert out[2] == "end 9", out
    assert out[0].split()[3] == str(Duration(3, "min")), out
    assert out[1].split()[3] == str(Duration(5, "min")), out


def test_program_without_as_runs_the_block_twice(tmp_path: Path) -> None:
    p = _build_and_run(tmp_path, in_main(CLOCK + code("""\
        bad: list[bool] = [False, True, True, False, False]
        every 1ms:
            tick(turn)
            alert when bad[turn] for 0s:
                print("block", turn)
            turn += 1
            if turn == len(bad):
                break
        """), top=CLOCK_TOP))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["block 1", "block 3"], p.stdout


def test_program_per_device_keeps_separate_memories(tmp_path: Path) -> None:
    p = _build_and_run(tmp_path, in_main(CLOCK + code("""\
        devs: list[Device] = [Device(name="r1", ip=192.0.2.1, platform="iosxe"),
                              Device(name="r2", ip=192.0.2.2, platform="iosxe")]
        bad: dict[str, list[bool]] = {"r1": [True, True, True, False, False],
                                      "r2": [False, True, True, True, False]}
        every 1ms:
            tick(turn)
            for d in devs:
                alert when bad[d.name][turn] for 1min per d as a:
                    print(d.name, "raised" if a.raised else "cleared", turn)
            turn += 1
            if turn == 5:
                break
        """), top=CLOCK_TOP))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["r1 raised 1", "r2 raised 2", "r1 cleared 3", "r2 cleared 4"], p.stdout


def test_program_per_device_in_parallel_loop(tmp_path: Path) -> None:
    p = _build_and_run(tmp_path, in_main(CLOCK + code("""\
        devs: list[Device] = [Device(name=f"r{i}", ip=192.0.2.1, platform="iosxe") for i in range(8)]
        hits: list[str] = []
        every 1ms:
            tick(turn)
            for d in devs parallel 8:
                alert when turn < 2 for 0s per d as a:
                    hits.append(("up " if a.raised else "down ") + d.name)
            turn += 1
            if turn == 4:
                break
        print(len(hits), len([h for h in hits if h.startswith("up")]))
        """), top=CLOCK_TOP))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["16 8"], p.stdout


def test_program_break_and_continue_act_on_the_engineers_loop(tmp_path: Path) -> None:
    p = _build_and_run(tmp_path, in_main(CLOCK + code("""\
        names: list[str] = ["a", "b", "c"]
        every 1ms:
            tick(turn)
            for n in names:
                alert when n != "b" for 0s per n as al:
                    if n == "a":
                        continue
                    break
                print("body", turn, n)
            print("after for", turn)
            turn += 1
            if turn == 2:
                break
        print("end")
        """), top=CLOCK_TOP))
    assert p.returncode == 0, p.stdout + p.stderr
    # turn 0: a raises and continue skips its body; b has no alert; c raises and break leaves the for.
    # turn 1: nothing raises or clears, so every body line prints.
    assert _lines(p.stdout) == ["body 0 b", "after for 0",
                                "body 1 a", "body 1 b", "body 1 c", "after for 1", "end"], p.stdout


def test_program_break_in_alert_directly_in_every_leaves_every(tmp_path: Path) -> None:
    p = _build_and_run(tmp_path, in_main(CLOCK + code("""\
        every 1ms:
            tick(turn)
            turn += 1
            alert when turn >= 3 for 0s:
                break
            if turn > 10:
                print("never left")
                break
        print("left at", turn)
        """), top=CLOCK_TOP))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["left at 3"], p.stdout


def test_program_record_has_one_line_per_raise_and_clear(tmp_path: Path) -> None:
    rec = tmp_path / "record.csv"
    p = _build_and_run(tmp_path, in_main(CLOCK + code("""\
        bad: list[bool] = [True, True, False, True, True, True, False]
        every 1ms:
            tick(turn)
            alert when bad[turn] for 0s:
                pass
            turn += 1
            if turn == len(bad):
                break
        """), top=CLOCK_TOP), {"BOGO_RECORD": str(rec)})
    assert p.returncode == 0, p.stdout + p.stderr
    with open(rec, encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    assert len(rows) - 1 == 4, rows  # header, then raise, clear, raise, clear
