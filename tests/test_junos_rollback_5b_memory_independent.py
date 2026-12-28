"""Independent tests of section 16 of DESIGN.md 91.22: a failed Junos change that may still wait is remembered.

Written from the contract before the code existed, by the tester of `test_junos_rollback_5b_independent.py`, with the
false device, the clocks and the words of that file. No socket, no device, no real wait. The memory is emptied before
each test (`forget`, in the fixture `dev`) and not between the two changes of a case.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bogolang import change, clock, device
from bogolang.change import ChangeError, __bogo_change__, __bogo_result__
from bogolang.device import Device, Session
from bogolang.net import IP
from bogolang.units import Duration

from test_junos_rollback_5b_independent import (  # noqa: F401  (the fixtures too)
    A, B, BEFORE_V, CMP, D, EDGE, FALSE_T, GO, KEY, LEAVE, MIN, MIN10, NO_ANSWER, NTP_LINE, OUT, ROLL0, SM9, SM10, SM11,
    SM15, STOPPED, UNDO, V, Box, Check, Clocks, Dev, Do, End, Read, Run, arm, bad_line, box, cisco, clocks, counts, dev,
    done, first_place, forget, hides, late, lost, of_section, raises, reads, refused_before, replay, roll_stopped, run,
    save_ntp, sm1a, sm1b, sm2, sm5, sm6, sm12, sm13, sma1, smb11, smb12, tail, timer4, told, undone, until)

KI = KeyboardInterrupt
REAL_NOW = clock.now_utc
SM17 = "not sent: an earlier change may still wait on the device's own timer"
SM16 = (f"The change on edge1 failed: {FALSE_T}. THE ROLLBACK MAY NOT HAVE GONE IN (the program was stopped while its `commit`"
        f" was sent, {KEY}). The device may have made that commit. {timer4(last='Check the device now.')}")


def sm8(what: str = "the session failed", reason: str = "lost", n: int = 1) -> str:
    return (f"The change on edge1 is not confirmed: {what} while the commit was sent ({reason}). The device may have made"
            f" the commit. If it did, its own timer of {n} minute(s) takes the change back by itself. The change may still"
            f" be active until then: commit nothing on this device until {until(n)}. Check the device.")


def sm7(left: str, n: int = 1, name: str = "edge1", address: str = "192.0.2.1", sent: str = "Nothing was sent.") -> str:
    return (f"The change on {name} was not made: an earlier change of this program on this device ({address}) is not"
            " confirmed, and the device's own timer may still take it back. A commit now could keep it. Try again in"
            f" {left}, after {until(n)}. {sent}")


def left(clocks: Clocks, n: int = 1) -> str:
    s = math.ceil(round(clocks.answered + n * 60 + 120 - clocks.steady, 3))
    m = math.ceil(s / 60)
    return f"{s} second{'' if s == 1 else 's'}" if s < 60 else f"{m} minute{'' if m == 1 else 's'}"


# --- the next change -----------------------------------------------------------------------------

def fresh(d: Dev) -> None:
    """The false device forgets what one change did to its lists. A `Box` keeps its commits and its timer."""
    d.plan, d.waits, d.late = {}, [], []
    d.sent, d.reads, d.cisco = [], [], []
    d.cc, d.compares, d.opened, d.closed = "", 0, 0, 0
    device._RECORD.clear()


def again(dev: Dev, run: Run, target: Device | Session = EDGE, **k: Any) -> End:
    """The next change of the program: a good one, if nothing refuses it."""
    fresh(dev)
    return run(reads(dev, answer=True), target=target, **k)


def is_refused(end: End, dev: Dev, n: int = 1, in_: str = "", name: str = "edge1",
               address: tuple[str, ...] = ("192.0.2.1",)) -> str:
    """SM7 at the first place: no session, no backup, no row, and the fields."""
    assert isinstance(end.error, ChangeError), (end.error, end.res)
    message = str(end.error)
    assert message in [end.words(sm7(in_ or left(dev.clocks, n), n, name, a)) for a in address]
    assert (end.error.device, end.error.rolled_back) == (name, False)
    assert end.error.change is end.res and end.res.why == message
    r = end.res
    assert (r.state, r.rolled_back, r.timer, r.applied, r.stopped) == ("not made", False, "none", [], "")
    assert counts(end)[:3] == (0, 0, 0)
    assert (r.lines, r.backup, end.rows) == ([], None, [])
    assert (dev.opened, dev.reads, dev.sent) == (0, [], [])
    return message


def is_made(end: End, dev: Dev) -> None:
    done(end)
    assert dev.sent == [*GO, "commit", *OUT]


def fail_sm1a(dev: Dev, run: Run, target: Device | Session = EDGE) -> End:
    end = run(reads(dev, 31), target=target)
    told(end, sm1a(), "not rolled back", "runs")
    return end


def until_of(text: str) -> str:
    m = re.search(r"(?:after|until) ((?:\d{4}-\d\d-\d\d )?\d\d:\d\d:\d\d UTC[+-]\d\d:\d\d)", text)
    assert m, text
    return m[1]


# --- the endings (SX67, SX84) --------------------------------------------------------------------

@dataclass
class Ending:
    message: str
    state: str
    timer: str
    sent: list[str]
    plan: dict[str, list[Do]] = field(default_factory=dict)
    check: Callable[[Dev], Check] = reads
    rollback: str = B
    after: Duration = MIN
    stop: str = ""
    applied: bool = True


def true(dev: Dev) -> Check:
    return reads(dev, answer=True)


def hiding(dev: Dev) -> Check:
    return hides


def later(s: float, answer: bool = False) -> Callable[[Dev], Check]:
    return lambda dev: reads(dev, s, answer=answer)


NOT_BACK, NOT_CONF, DOUBT = "not rolled back", "not confirmed", "in doubt"
ENDINGS: dict[str, Callable[[], Ending]] = {
    "SM1a": lambda: Ending(sm1a(), NOT_BACK, "runs", GO + LEAVE, check=later(31)),
    "SM1b": lambda: Ending(sm1b(), NOT_BACK, "runs", [*GO, B, CMP, *LEAVE], {B: [Do(31)]}),
    "SM5": lambda: Ending(sm5(), NOT_CONF, "runs", GO + LEAVE, check=later(31, True)),
    "SMA1": lambda: Ending(sma1(), NOT_BACK, "runs", [*GO, D, CMP, *LEAVE], {"CMP": [Do(ans="")]}, rollback=D),
    "SMB1-1": lambda: Ending(smb11(NO_ANSWER), NOT_BACK, "runs", [*GO, "WAIT", *LEAVE], {"V": [late(120)]}, after=MIN10),
    "SMB1-2": lambda: Ending(smb12(), NOT_CONF, "runs", [*GO, "WAIT", *LEAVE], {"V": [late(120)]}, hiding, after=MIN10),
    "SM8": lambda: Ending(sm8(), DOUBT, "unsure", BEFORE_V + LEAVE, {"CC": [Do(ans=lost())]}, applied=False),
    "SM8 stop": lambda: Ending(sm8("the program was stopped", KEY), DOUBT, "unsure", BEFORE_V + LEAVE,
                               {"CC": [Do(ans=KI())]}, stop=KEY, applied=False),
    "SM9": lambda: Ending(SM9, DOUBT, "unsure", [*GO, "commit", *LEAVE], {"commit": [Do(ans=KI())]}, true, stop=KEY),
    "SM10": lambda: Ending(SM10, DOUBT, "unsure", [*GO, "commit", *OUT], {"commit": [Do(ans=lost())]}, true),
    "SM11": lambda: Ending(SM11, NOT_CONF, "runs", [*GO, "commit", *OUT], {"commit": [Do(ans="error: no")]}, true),
    "SM12": lambda: Ending(sm12(), NOT_BACK, "runs", [*GO, B, *LEAVE], {B: [Do(ans="syntax error.")]}),
    "SM13": lambda: Ending(sm13(), NOT_BACK, "runs", [*GO, B, *LEAVE], {B: [Do(ans=lost())]}),
    "SM13 commit": lambda: Ending(sm13("the device did not complete the commit"), NOT_BACK, "runs",
                                  [*GO, B, CMP, "commit", *LEAVE], {"commit": [Do(ans="error: no")]}),
    "SM14": lambda: Ending(roll_stopped(), NOT_BACK, "runs", [*GO, B, *LEAVE], {B: [Do(ans=KI())]}, stop=KEY),
    "SM15": lambda: Ending(SM15, NOT_BACK, "unsure", [*GO, B, CMP, "commit", *LEAVE], {"commit": [Do(ans=lost())]}),
    "SM16": lambda: Ending(SM16, NOT_BACK, "unsure", [*GO, B, CMP, "commit", *LEAVE], {"commit": [Do(ans=KI())]}, stop=KEY),
}


def end_in(e: Ending, dev: Dev, run: Run) -> tuple[End, int]:
    dev.plan = e.plan
    return run(e.check(dev), rollback=[e.rollback], after=e.after), 10 if e.after is MIN10 else 1


@pytest.mark.parametrize("name", ENDINGS)
def test_sx67_the_next_change_is_refused(dev: Dev, run: Run, name: str) -> None:
    e = ENDINGS[name]()
    first, n = end_in(e, dev, run)
    assert (first.res.state, first.res.timer) == (e.state, e.timer), first.res.why
    is_refused(again(dev, run), dev, n)


def test_sx67_after_the_stop_of_sx64(dev: Dev, run: Run) -> None:
    dev.plan = {"commit": [arm(dev)]}
    first = run(true(dev))
    assert (first.res.state, first.res.stopped) == (DOUBT, KEY)
    is_refused(again(dev, run), dev)


@pytest.mark.parametrize("name", ENDINGS)
def test_sx84_the_words_and_the_fields(dev: Dev, run: Run, name: str) -> None:
    e = ENDINGS[name]()
    first, _ = end_in(e, dev, run)
    told(first, e.message, e.state, e.timer, e.stop)
    assert first.res.applied == ([A] if e.applied else [])
    assert dev.sent == e.sent
    after_cc = [x for x in e.sent[e.sent.index("CC") + 1:] if x != "WAIT"]
    assert [x.split("] ", 1)[1] for x in tail(first)] == after_cc
    assert "within" not in str(first.error) + first.err


def test_sx84_sm6(dev: Dev, run: Run) -> None:
    dev.plan = {"commit": [Do(61)]}
    first = run(true(dev))
    told(first, sm6(), DOUBT, "unsure")
    assert "within" not in str(first.error)


# --- nothing waits (SX68) ------------------------------------------------------------------------

SETTLED: dict[str, tuple[str, dict[str, Callable[[], Do]], Callable[[Dev], Check], str]] = {
    "done": ("done", {}, true, B),
    "UNDONE": ("rolled back", {}, reads, B),
    "SM6": (DOUBT, {"commit": lambda: Do(61)}, true, B),
    "apply line refused": ("not made", {A: lambda: Do(ans="syntax error.")}, true, B),
    "commit check refused": ("not made", {"commit check": lambda: Do(ans="error: x")}, true, B),
    "commit confirmed refused": ("not made", {"CC": lambda: Do(ans="error: commit failed")}, true, B),
    "SM2": ("not made", {}, true, ROLL0),
    "stop at OUT, good": ("done", {"OUT": lambda: Do(ans=KI())}, true, B),
    "stop at OUT, UNDONE": ("rolled back", {"OUT": lambda: Do(ans=KI())}, reads, B),
    "draft of somebody": ("not made", {CMP: lambda: Do(ans="[edit]\n+  x;")}, true, B),
    "exclusive refused": ("not made", {"configure exclusive": lambda: Do(ans="error: configuration database locked")}, true, B),
    "stop before the sending": ("not made", {"commit check": lambda: Do(ans=KI())}, true, B),
}


@pytest.mark.parametrize("name", SETTLED)
def test_sx68_the_next_change_is_made(dev: Dev, run: Run, name: str) -> None:
    state, plan, check, rollback = SETTLED[name]
    dev.plan = {k: [v()] for k, v in plan.items()}
    first = run(check(dev), rollback=[rollback])
    assert first.res.state == state, first.res.why
    is_made(again(dev, run), dev)


# --- how long ------------------------------------------------------------------------------------

def test_sx69_to_the_second(dev: Dev, run: Run) -> None:
    fail_sm1a(dev, run)
    dev.clocks.move(60 + 119)
    is_refused(again(dev, run), dev, in_="1 second")
    dev.clocks.move(1)
    is_made(again(dev, run), dev)


def test_sx70_the_wall_clock_alone_does_not_count(dev: Dev, run: Run) -> None:
    fail_sm1a(dev, run)
    dev.clocks.move(0, 3600)
    is_refused(again(dev, run), dev, in_="3 minutes")


def test_sx70_the_steady_clock_alone_counts(dev: Dev, run: Run) -> None:
    fail_sm1a(dev, run)
    dev.clocks.move(180, 0)
    is_made(again(dev, run), dev)


@pytest.mark.parametrize("cc", [Do(40), Do(120, ans=TimeoutError("no answer"))], ids=["slow", "no answer"])
def test_sx71_it_counts_from_the_answer(dev: Dev, run: Run, cc: Do) -> None:
    dev.plan = {"CC": [Do(cc.s, ans=cc.ans)]}
    first = run(reads(dev))
    if cc.ans is None:
        told(first, sm1a(), NOT_BACK, "runs")
    else:
        told(first, sm8(reason="no answer"), DOUBT, "unsure")
    dev.clocks.move(179)
    said = is_refused(again(dev, run), dev, in_="1 second")
    assert until_of(said) == until_of(str(first.error))
    dev.clocks.move(1)
    is_made(again(dev, run), dev)


def test_sx74_a_wall_clock_that_stands_still(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "now_utc", REAL_NOW)
    monkeypatch.setenv("BOGO_NOW", "2026-11-18T09:00:00+01:00")
    first = run(reads(dev, 31))
    assert "NO ROLLBACK LINE WAS SENT" in str(first.error)
    held = again(dev, run)
    assert "is not confirmed, and the device's own timer may still take it back" in str(held.error)
    dev.clocks.move(180)
    is_made(again(dev, run), dev)


def test_sx78_tries_one_each_minute(dev: Dev, run: Run) -> None:
    fail_sm1a(dev, run)
    said = []
    for in_ in ("3 minutes", "2 minutes", "1 minute"):
        said.append(until_of(is_refused(again(dev, run), dev, in_=in_)))
        dev.clocks.move(60)
    assert len(set(said)) == 1
    is_made(again(dev, run), dev)


@pytest.mark.parametrize(("seconds", "words"), [(660, "11 minutes"), (61, "2 minutes"), (60, "1 minute"), (59.2, "1 minute"),
                                                (1, "1 second"), (0.4, "1 second")])
def test_sx83_the_time_left(dev: Dev, run: Run, seconds: float, words: str) -> None:
    dev.plan = {"commit": [Do(ans="error: no")]}
    run(true(dev), after=MIN10)
    dev.clocks.move(720 - seconds)
    said = is_refused(again(dev, run), dev, 10, words)
    assert until_of(said) == "09:12:00 UTC+01:00"


@pytest.mark.parametrize(("start", "slow", "expected"), [
    (dt.datetime(2026, 12, 24, 8, 0, 0), 31, "09:03:31 UTC+01:00"),
    (dt.datetime(2026, 12, 24, 8, 0, 0, 250000), 31, "09:03:32 UTC+01:00"),
    (dt.datetime(2026, 12, 24, 22, 58, 10), 31, "2026-12-25 00:01:41 UTC+01:00"),
    (dt.datetime(2026, 12, 24, 8, 0, 0), 200, "09:06:20 UTC+01:00")], ids=["same day", "rounded up", "next day", "over"])
def test_sx83_until(dev: Dev, run: Run, start: dt.datetime, slow: int, expected: str) -> None:
    dev.clocks.wall = start.replace(tzinfo=dt.timezone.utc)
    end = run(reads(dev, slow))
    told(end, sm1a(), NOT_BACK, "runs")
    assert until_of(str(end.error)) == expected


def test_sx83_the_offset_is_that_of_the_moment(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_local` as it is: the offset of the moment it is given."""
    for month in (1, 7):
        m = dt.datetime(2026, month, 1, 12, tzinfo=dt.timezone.utc)
        assert change._local(m) == m.astimezone()
        assert change._local(m).utcoffset() == m.astimezone().utcoffset()


# --- the same device (SX72, SX73, SX86) ----------------------------------------------------------

def edge(ip: str, name: str = "edge1") -> Device:
    return Device(name=name, ip=IP(ip), platform="junos")


def test_sx72_another_name(dev: Dev, run: Run) -> None:
    fail_sm1a(dev, run)
    is_refused(again(dev, run, edge("192.0.2.1", "edge-b")), dev, name="edge-b")


def test_sx72_another_jump_host(dev: Dev, run: Run) -> None:
    jumps = [Device(name=f"jump{n}", ip=IP(f"198.51.100.{n}"), platform="linux") for n in (1, 2)]
    fail_sm1a(dev, run, device.ssh(EDGE, via=jumps[0]))
    session = device.ssh(EDGE, via=jumps[1])
    is_refused(again(dev, run, session), dev)


def test_sx72_then_an_open_session(dev: Dev, run: Run) -> None:
    session = dev.ssh(EDGE)
    fail_sm1a(dev, run)
    is_refused(again(dev, run, session), dev)
    assert dev.closed == 0


@pytest.mark.parametrize(("first", "second", "shown"), [
    ("2001:db8::1", "2001:DB8:0::1", ("2001:db8::1",)),
    ("192.0.2.1", "::ffff:192.0.2.1", (str(IP("::ffff:192.0.2.1")),)),
    ("::ffff:192.0.2.1", "192.0.2.1", ("192.0.2.1",))])
def test_sx72_one_address_two_texts(dev: Dev, run: Run, first: str, second: str, shown: tuple[str, ...]) -> None:
    fail_sm1a(dev, run, edge(first))
    is_refused(again(dev, run, edge(second)), dev, address=shown)


def test_sx73_other_addresses(dev: Dev, run: Run) -> None:
    fail_sm1a(dev, run)
    waits_from = dev.clocks.answered
    is_made(again(dev, run, edge("192.0.2.2", "edge2")), dev)
    dev.clocks.answered = waits_from  # 5b-27: the answer to the change that waits, not the last one
    is_refused(again(dev, run), dev)
    is_made(again(dev, run, edge("2001:db8::1")), dev)  # the stated limit


def test_sx86_the_address_of_the_session(dev: Dev, run: Run) -> None:
    moved = edge("192.0.2.1")
    session = dev.ssh(moved)
    moved.ip = IP("192.0.2.9")
    fail_sm1a(dev, run, session)
    is_refused(again(dev, run, edge("192.0.2.1")), dev)
    is_made(again(dev, run, edge("192.0.2.9")), dev)


# --- two threads ---------------------------------------------------------------------------------

def block(target: Device | Session, check: Check) -> tuple[Any, BaseException | None]:
    """One change, for a thread: nothing of pytest in it."""
    res: Any = None
    try:
        with __bogo_result__() as res, __bogo_change__(target, MIN, result=res) as c:
            c.section("apply")
            c.line(A)
            c.section("rollback")
            c.line(B)
            c.section("verify")
            c.check(check, "T")
    except BaseException as e:
        return res, e
    return res, None


def in_a_thread(what: Callable[[], None]) -> None:
    t = threading.Thread(target=what, daemon=True)
    t.start()
    t.join(20)
    assert not t.is_alive()


@pytest.fixture
def two(dev: Dev, clocks: Clocks, monkeypatch: pytest.MonkeyPatch) -> tuple[Dev, Dev]:
    """Two transports: `.1` of the pair serves the thread named `second`, `.0` every other one."""
    pair = (dev, Dev(clocks))
    monkeypatch.setattr(device, "ssh", lambda d, via=None, strict=False: pair[d.name == "second"].ssh(d))
    return pair


SECOND = edge("192.0.2.1", "second")  # the same address; the name tells the two transports apart


def test_sx75_the_first_change_stands_in_verify(two: tuple[Dev, Dev]) -> None:
    one, other = two
    got: list[tuple[Any, BaseException | None]] = []

    def check(show: Read) -> bool:
        show("configuration system ntp")
        in_a_thread(lambda: got.append(block(SECOND, reads(other, answer=True))))
        return True

    _, error = block(EDGE, check)
    assert error is None
    [(res, refused)] = got
    assert isinstance(refused, ChangeError)
    assert str(refused) == sm7("3 minutes", name="second").replace(until(1), one.clocks.until(1))
    assert res.state == "not made"
    assert (other.opened, other.reads, other.sent) == (0, [], [])


def test_sx76_the_first_change_fails_during_the_backup_of_the_second(two: tuple[Dev, Dev]) -> None:
    one, other = two
    got: list[tuple[Any, BaseException | None]] = []
    other.plan = {"backup": [Do(after=lambda: in_a_thread(lambda: got.append(block(EDGE, reads(one, 31)))))]}
    res, error = block(SECOND, reads(other, answer=True))
    assert "NO ROLLBACK LINE WAS SENT" in str(got[0][1])
    assert isinstance(error, ChangeError)
    assert str(error) == sm7("3 minutes", name="second", sent="No configuration line was sent.").replace(
        until(1), one.clocks.until(1))
    assert other.sent == ["configure", CMP, *OUT, "configure exclusive", *OUT]
    assert (res.state, res.timer, res.rolled_back, res.applied) == ("not made", "none", False, [])
    assert (res.rollback_went, res.rollback_refused, res.rollback_not_sent) == (0, 0, 0)
    assert res.backup is not None and res.backup.exists()
    assert [x.text for x in res.lines if x.section == "enter"] == ["configure", CMP, *OUT, "configure exclusive"]
    assert [(x.text, x.state, x.why) for x in res.lines if x.section == "apply"] == [(A, "not sent", SM17)]
    assert of_section(SimpleNamespace(res=res), "rollback") == []  # type: ignore[arg-type]
    assert other.closed == 1


# --- what the memory is for ----------------------------------------------------------------------

def test_sx77_the_next_change_would_keep_the_first(box: Box, run: Run) -> None:
    told(run(reads(box, 45)), sm1a(), NOT_BACK, "runs")
    is_refused(again(box, run), box)
    box.clocks.move(120)
    assert box.active == Box.OLD


# --- what comes before it, dry run and replay ----------------------------------------------------

@pytest.mark.parametrize(("apply", "rollback", "message"), [
    (["edit system"], [B], bad_line("apply", "edit system")), ([A], [ROLL0], sm2(ROLL0)),
    ([], [B], "The change on edge1 has no apply lines or no rollback lines. Nothing was sent.")],
    ids=["BAD-LINE", "SM2", "empty"])
def test_sx79_the_line_rules_come_first(dev: Dev, run: Run, apply: list[str], rollback: list[str], message: str) -> None:
    fail_sm1a(dev, run)
    refused_before(again(dev, run, apply=apply, rollback=rollback), dev, message)


DRY = (f"DRY RUN: change on edge1. Nothing is sent.\n  apply:\n    {A}\n    commit confirmed 1 comment \"bogolang <UTC time>\"\n"
       "  confirm:\n    commit\n  rollback:\n    rollback 1\n")


def test_sx80_a_dry_run_asks_nothing(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    fail_sm1a(dev, run)
    monkeypatch.setenv("BOGO_DRY", "1")
    end = again(dev, run)
    assert (end.error, end.out, end.res.state) == (None, DRY, "dry")


def test_sx80_a_dry_run_fills_nothing(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_DRY", "1")
    assert run(reads(dev, 31)).res.state == "dry"
    monkeypatch.delenv("BOGO_DRY")
    is_made(again(dev, run), dev)


def test_sx81_under_replay(dev: Dev, run: Run, replay: Path) -> None:
    save_ntp(replay)
    end = run(reads(dev, 31))
    dev.clocks.answered = dev.clocks.steady  # 5b-33: from the leave; the replay is not this false device
    first_place(end, sm1a(), backup=False)
    is_refused(again(dev, run), dev)


def test_sx82_iosxe_has_no_memory(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    good = dev.config_line

    def loses(line: str) -> str:
        if line.startswith("no "):
            raise lost()
        return good(line)

    monkeypatch.setattr(dev, "config_line", loses)

    def status(answer: bool) -> Check:
        def test(show: Read) -> bool:
            show("ntp status")
            return answer
        return test

    first = run(status(False), [NTP_LINE], [f"no {NTP_LINE}"], cisco("iosxe"))
    assert str(first.error) == (f"The change on edge1 failed: {FALSE_T}. THE ROLLBACK COULD NOT BE SENT (lost). The device's own"
                                " timer was set: it goes back to its configuration of before the change within 1 minute(s).")
    fresh(dev)
    done(run(status(True), [NTP_LINE], [f"no {NTP_LINE}"], cisco("iosxe")))
    assert dev.cisco == ["configure terminal revert timer 1", NTP_LINE, "end", "configure confirm"]


# --- an answer that is not clear -----------------------------------------------------------------

@pytest.mark.parametrize(("answer", "reason"), [
    ("commit confirmed will be automatically rolled back in 10 minutes unless confirmed",) * 2,
    ("configuration check succeeds",) * 2, ("", "an empty answer"),
    ("configuration check succeeds\nre0:", "configuration check succeeds / re0:")], ids=["timer", "check", "empty", "two lines"])
def test_sx85_the_answer_is_not_clear(dev: Dev, run: Run, answer: str, reason: str) -> None:
    dev.plan = {"CC": [Do(ans=answer)]}
    first = run(reads(dev), after=MIN10)
    told(first, sm8("the answer was not clear", reason, 10), DOUBT, "unsure")
    assert first.res.applied == []
    assert [x[2] for x in of_section(first, "commit")] == ["failed"]
    assert dev.sent == BEFORE_V + LEAVE
    is_refused(again(dev, run), dev, 10)
