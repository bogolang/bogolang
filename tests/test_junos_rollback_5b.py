"""The Junos change and the device's own timer (step 5b of 0.4.0, DESIGN.md 91.22): the guard, the refusal of
`rollback 0`, the compare before the rollback's commit, and the wait for an answer that is still owed.

A false device in this file, two false clocks, no socket and no real wait. The numbers SX, SXA and SXB1 are
those of the cases of DESIGN.md 91.22 section 8."""
from __future__ import annotations

import re
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import test_change_result_independent as ios  # the fake Cisco device of the change tests, not edited
from conftest import in_main, make_build
from test_junos_change_independent import until

from bogolang import change, clock, device
from bogolang.change import Change, ChangeError, __bogo_change__, _forget_all
from bogolang.device import Device, Session
from bogolang.net import IP
from bogolang.units import Duration

A, B, D = "set system ntp server 192.0.2.123", "rollback 1", "delete system ntp server 192.0.2.123"
NTP = "configuration system ntp"
V, CMP = f"run show {NTP}", "show | compare"
CC = "commit confirmed"
OUT = ["exit configuration-mode"]
LEAVE = ["rollback 0", *OUT]
WAIT = "WAIT"
MIN = Duration(1, "min")
AFTER = " The change may still be active until then: commit nothing on this device until UNTIL. Check the device."
FALSE = "The change on edge1 failed: the verify line `T` is false."
LOADED = " THE ROLLBACK LINES WERE LOADED AND NOT COMMITTED: "
NONE_SENT = " NO ROLLBACK LINE WAS SENT: "
DEAF = "a read before it got no answer, so the answers of the device can no longer be told apart. "
STOPPED = "The change on edge1 failed: the program was stopped (KeyboardInterrupt)."
LEFT = " The program was stopped ({}) while Bogolang left configuration mode."


def over(n: int = 1) -> str:
    return (f"by the clock of this computer, the device's own timer of {n} minute(s) is over or near its end. The "
            f"device takes the change back by itself.{AFTER}")


def runs(n: int = 1) -> str:
    return f"The device's own timer of {n} minute(s) takes the change back by itself.{AFTER}"


SM5 = "The change on edge1 was not confirmed: " + over()
SM6 = ("The change on edge1 may be confirmed: the device took the confirming `commit`, but by the clock of this "
       "computer its own timer of 1 minute(s) may have ended first. If it did, the device went back, and the "
       "commit may have done nothing or made the change again. Check the device.")
SMA1 = (LOADED + "the device showed no difference between them and its active configuration, so their `commit` could "
        "have kept the change. ")


class Lab:
    """The false device and its two clocks. `plan`: for a line, what each sending of it does, in order: the
    seconds it takes, then its answer, or an error it raises; None: the usual answer."""

    def __init__(self) -> None:
        self.s, self.w = 1000.0, datetime(2026, 12, 24, 8, 0, tzinfo=timezone.utc)
        self.lines: list[str] = []
        self.plan: dict[str, list[tuple[float, str | BaseException | None]]] = {}
        self.wait: list[tuple[float, BaseException | None]] = []
        self.closed = self.opened = self.compares = 0
        self.stop_clock_after = ""  # the wall clock raises once, at its first reading after this line

    def again(self) -> None:
        """Another run, that has nothing to do with the one before."""
        self.lines, self.compares = [], 0
        _forget_all()

    def move(self, s: float, w: float | None = None) -> None:
        self.s += s
        self.w += timedelta(seconds=s if w is None else w)

    def now(self) -> datetime:
        if self.stop_clock_after and self.lines and self.lines[-1] == self.stop_clock_after:
            self.stop_clock_after = ""
            raise KeyboardInterrupt
        return self.w

    def usual(self, line: str) -> str:
        if line == CMP:
            self.compares += 1
            return "" if self.compares == 1 else "[edit system ntp]\n+  server 192.0.2.123;"
        return ("Entering configuration mode" if line.startswith("configure") else
                "configuration check succeeds" if line == "commit check" else
                "commit complete" if line.startswith("commit") else
                "load complete" if line.startswith("rollback") else "")

    def step(self, command: str) -> str:
        line = CC if command.startswith(CC) else command
        self.lines.append(line)
        plan = self.plan.get(line)
        seconds, answer = plan.pop(0) if plan else (0.0, None)
        self.move(seconds)
        if isinstance(answer, BaseException):
            raise answer
        usual = self.usual(line)
        return usual if answer is None else answer

    def catch_up(self) -> None:
        self.lines.append(WAIT)
        seconds, error = self.wait.pop(0)
        self.move(seconds)
        if error is not None:
            raise error

    def send(self, command: str, change: bool = False) -> str:
        return "set version 26.2\n"

    def close(self) -> None:
        self.closed += 1

    last_prompt, wrote, handed, ready = "", "", True, None
    before: tuple[str, ...] = ()


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lab:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY", "BOGO_NOW"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    fake = Lab()

    def ssh(d: Device, via: Device | None = None) -> Session:
        fake.opened += 1
        return Session(d, fake)  # type: ignore[arg-type]

    def live(*a: object, **k: object) -> None:
        raise AssertionError("a real connection was attempted")

    monkeypatch.setattr(device, "ssh", ssh)
    monkeypatch.setattr(device, "_Live", live)
    monkeypatch.setattr(time, "monotonic", lambda: fake.s)
    monkeypatch.setattr(clock, "now_utc", fake.now)
    monkeypatch.setattr(change, "_local", lambda t: t.astimezone(timezone(timedelta(hours=1))))
    return fake


EDGE = Device(name="edge1", ip=IP("192.0.2.1"), platform="junos")
Test = Callable[[Callable[[str], Any]], bool]


def asks(lab: Lab, s: float = 0, verdict: bool = False, w: float | None = None, read: bool = True,
         hide: bool = False, then: BaseException | None = None) -> Test:
    """A verify test: the time passes, then it reads the device or not, then its verdict or an error."""
    def test(show: Callable[[str], Any]) -> bool:
        lab.move(s, w)
        if then is not None:
            raise then
        if read:
            try:
                show(NTP)
            except Exception:
                if not hide:
                    raise
        return verdict
    return test


def go(tests: list[Test] | None, rollback: list[str] | None = None, apply: list[str] | None = None,
       revert: Duration | None = MIN, target: Device | Session = EDGE) -> tuple[BaseException | None, Change]:
    """What the rewritten block does. Gives what came out of it, and its result."""
    result = Change()
    try:
        with __bogo_change__(target, revert, result) as c:
            c.section("apply")
            for line in [A] if apply is None else apply:
                c.line(line)
            c.section("rollback")
            for line in [B] if rollback is None else rollback:
                c.line(line)
            if tests is not None:
                c.section("verify")
                for t in tests:
                    c.check(t, "T")
    except BaseException as e:
        if isinstance(e, ChangeError):
            assert e.change is result and e.device == "edge1" and e.rolled_back is result.rolled_back
            assert str(e) == result.why
        return e, result
    return None, result


START = ["configure", CMP, *OUT, "configure exclusive", A, CMP, "commit check", CC]
GO = [*START, V]


def ends(got: tuple[BaseException | None, Change], state: str, timer: str, counts: tuple[int, int, int] = (0, 0, 0),
         why: str | None = None, rolled_back: bool = False) -> None:
    r = got[1]
    assert (r.state, r.rolled_back, r.timer) == (state, rolled_back, timer), r.why
    assert (r.rollback_went, r.rollback_refused, r.rollback_not_sent) == counts
    assert r.applied == ([] if state == "not made" else [A])
    if why is not None:
        assert until(r.why) == why


def undone(lab: Lab, got: tuple[BaseException | None, Change], before: list[str], rollback: list[str]) -> None:
    assert lab.lines == [*before, *rollback, CMP, "commit", *OUT]
    ends(got, "rolled back", "confirmed", (len(rollback), 0, 0), rolled_back=True)
    assert got[1].why.endswith(" The rollback lines were sent.")


def rows(r: Change, *sections: str) -> list[tuple[str, str, str, str]]:
    return [(x.section, x.text, x.state, x.why) for x in r.lines if x.section in sections]


NOT_SENT = "not sent: the device's own timer of 1 minute(s) ran out"


# --- the guard, before the first rollback line ---------------------------------------------------

@pytest.mark.parametrize("s, w", [(31, 31), (0, 31), (31, 0), (31, -3600), (0, 3600)])  # SX1, SX3 to SX5
def test_late_before_the_rollback(lab: Lab, s: float, w: float) -> None:
    got = go([asks(lab, s, w=w)])
    assert lab.lines == GO + LEAVE and lab.closed == 1
    ends(got, "not rolled back", "runs", (0, 0, 1), FALSE + NONE_SENT + over())
    assert rows(got[1], "rollback", "compare")[1:] == [("rollback", B, "not sent", NOT_SENT)]
    assert [e.command for e in device.record()][-3:] == [f"[verify] {V}", "[leave] rollback 0",
                                                          "[leave] exit configuration-mode"]
    assert str(got[1]) == ("Change on edge1: not rolled back, 1 of 1 apply lines went in, 0 warnings; rollback 0 of 1 "
                           "went in, 1 not sent")


@pytest.mark.parametrize("s, w", [(29, 29), (30, 30), (29, -3600)])  # SX2, SX4
def test_not_late_before_the_rollback(lab: Lab, s: float, w: float) -> None:
    undone(lab, go([asks(lab, s, w=w)]), GO, [B])


def test_ten_minutes_with_no_revert_after(lab: Lab) -> None:  # SX6
    ends(go([asks(lab, 571)], revert=None), "not rolled back", "runs", (0, 0, 1), FALSE + NONE_SENT + over(10))
    lab.again()
    undone(lab, go([asks(lab, 569)], revert=None), GO, [B])


def test_late_on_a_session_of_the_program(lab: Lab) -> None:  # SX11
    ends(go([asks(lab, 31)], target=device.ssh(EDGE)), "not rolled back", "runs", (0, 0, 1))
    assert lab.lines == GO + LEAVE and lab.closed == 0


def test_two_lines_and_an_error_of_the_program(lab: Lab) -> None:  # SX7, SX9
    got = go([asks(lab, 31, then=KeyError("no such row"))], [D, B])
    assert lab.lines == START + LEAVE
    ends(got, "not rolled back", "runs", (0, 0, 2), "The change on edge1 failed: the verify line `T` could not be read "
         "(KeyError: 'no such row')." + NONE_SENT + over())


@pytest.mark.parametrize("s", [31, 0])  # SX63
def test_ipv6(lab: Lab, s: float) -> None:
    six = Device(name="edge1", ip=IP("2001:db8::1"), platform="junos")
    add, remove = "set system ntp server 2001:db8::123", "delete system ntp server 2001:db8::123"
    lab.plan[CMP] = [(0, None), (0, None), (0, "[edit system ntp]\n-  server 2001:db8::123;")]
    _, r = go([asks(lab, s)], [remove], [add], target=six)
    assert until(r.why).endswith(NONE_SENT + over() if s else " The rollback lines were sent.") and r.applied == [add]
    assert lab.lines[9:] == (LEAVE if s else [remove, CMP, "commit", *OUT])


# --- the time counts from the sending ------------------------------------------------------------

@pytest.mark.parametrize("commit, verify", [(70, 0), (20, 11)])  # SX12, SX15
def test_a_slow_commit_counts(lab: Lab, commit: float, verify: float) -> None:
    lab.plan[CC] = [(commit, None)]
    ends(go([asks(lab, verify)]), "not rolled back", "runs", (0, 0, 1), FALSE + NONE_SENT + over())


def test_a_slow_commit_is_not_confirmed(lab: Lab) -> None:  # SX13, SX14
    lab.plan[CC] = [(70, None), (31, None)]
    got = go([asks(lab, verdict=True)])
    assert lab.lines == GO + LEAVE
    ends(got, "not confirmed", "runs", why=SM5)
    assert rows(got[1], "rollback") == []
    lab.again()
    ends(go(None), "not confirmed", "runs", why=SM5)
    assert lab.lines == START + LEAVE


@pytest.mark.parametrize("line", [A, "commit check"])
def test_what_comes_before_the_sending_does_not_count(lab: Lab, line: str) -> None:  # SX16
    lab.plan[line] = [(31, None)]
    undone(lab, go([asks(lab)]), GO, [B])


@pytest.mark.parametrize("stop", [False, True])  # SX17, SX18
def test_a_refused_commit_starts_no_rollback(lab: Lab, stop: bool) -> None:
    lab.plan[CC] = [(40, "error: commit failed")]
    if stop:
        lab.plan["rollback 0"] = [(0, KeyboardInterrupt())]
    got = go([asks(lab)])
    assert lab.lines == START + (["rollback 0"] if stop else []) + LEAVE
    ends(got, "not made", "none", why="The change on edge1 was not made: the device did not complete the commit. "
         # stopped at `rollback 0`: not known to be emptied (DESIGN.md 91.22, 22, F3)
         + ("Nothing was applied. If the device still holds the draft and the lock, it frees them when it ends the session."
            + LEFT.format("KeyboardInterrupt") if stop else "Nothing was applied: the draft was emptied."))


# --- the guard, before the rollback's commit -----------------------------------------------------

@pytest.mark.parametrize("rollback, slow", [([B], B), ([D, B], D), ([B], CMP)])  # SX19, SX21, SXA3
def test_late_before_the_rollbacks_commit(lab: Lab, rollback: list[str], slow: str) -> None:
    lab.plan[slow] = [(0, None), (0, None), (31, None)] if slow == CMP else [(31, None)]
    got = go([asks(lab)], rollback)
    assert lab.lines == [*GO, *rollback, CMP, *LEAVE]
    ends(got, "not rolled back", "runs", why=FALSE + LOADED + over())
    assert rows(got[1], "rollback", "compare")[1:] == [("rollback", x, "taken", "") for x in rollback] + [
        ("compare", CMP, "taken", "")]


def test_the_time_of_verify_and_of_the_rollback_together(lab: Lab) -> None:  # SX22
    lab.plan[B] = [(11, None), (1, None)]
    ends(go([asks(lab, 20)]), "not rolled back", "runs", why=FALSE + LOADED + over())
    lab.again()
    undone(lab, go([asks(lab, 29)]), GO, [B])


def test_a_slow_commit_of_the_rollback_is_as_before(lab: Lab) -> None:  # SX25
    lab.plan["commit"] = [(70, None)]
    undone(lab, go([asks(lab)]), GO, [B])


@pytest.mark.parametrize("bad, words", [  # SX26, SX27
    ("syntax error.", "THE ROLLBACK WAS NOT COMMITTED (the device refused the rollback line `rollback 1`)"),
    (ConnectionError("lost"), "THE ROLLBACK COULD NOT BE SENT (lost).")])
def test_an_ending_that_comes_first_keeps_its_words(lab: Lab, bad: str | BaseException, words: str) -> None:
    lab.plan[B] = [(31, bad)]
    assert words in go([asks(lab)])[1].why
    assert lab.lines == [*GO, B, *LEAVE]


# --- what the guard is for: a device with a list of commits and a timer ----------------------------

class Commits(Lab):
    """The active configuration is entry 0. The timer of `commit confirmed` starts when the line arrives."""

    def __init__(self) -> None:
        super().__init__()
        self.old: frozenset[str] = frozenset({"server 192.0.2.10"})
        self.entries, self.draft, self.end = [self.old], self.old, 0.0

    def move(self, s: float, w: float | None = None) -> None:
        super().move(s, w)
        if self.end and self.s >= self.end:
            self.end = 0.0
            self.entries.insert(0, self.old)

    def usual(self, line: str) -> str:
        words = line.split()
        if line == CMP:
            new, now = self.draft, self.entries[0]
            return "\n".join([f"+  {x};" for x in sorted(new - now)] + [f"-  {x};" for x in sorted(now - new)])
        if words[0] in ("set", "delete"):
            x = {" ".join(words[3:])}
            self.draft = self.draft | x if words[0] == "set" else self.draft - x
        elif words[0] == "rollback":
            self.draft = self.entries[int(words[1])]
        elif line == "commit":
            self.entries.insert(0, self.draft)
            self.end = 0.0
        return super().usual(line)

    def step(self, command: str) -> str:
        if command.startswith(CC):  # it is made at once; only its answer can be late
            self.entries.insert(0, self.draft)
            self.end = self.s + 60 * int(command.split()[2])
        return super().step(command)


@pytest.mark.parametrize("commit, verify, line, back", [  # SX29 to SX32, SXA6
    (0, 70, B, False), (70, 0, B, False), (0, 45, B, False), (0, 10, B, True), (0, 10, D, True),
    (0, 10, "delete system ntp server 192.0.2.99", False)])
def test_the_old_configuration_comes_back(lab: Lab, monkeypatch: pytest.MonkeyPatch, commit: float, verify: float,
                                          line: str, back: bool) -> None:
    dev = Commits()
    monkeypatch.setattr(device, "ssh", lambda d: Session(d, dev))  # type: ignore[arg-type]
    monkeypatch.setattr(time, "monotonic", lambda: dev.s)
    monkeypatch.setattr(clock, "now_utc", dev.now)
    dev.plan[CC] = [(commit, None)]
    got = go([asks(dev, verify)], [line])
    assert got[1].rolled_back is back
    if verify == 45:
        assert dev.entries[0] != dev.old  # the timer still runs
    dev.move(120)
    assert dev.entries[0] == dev.old


# --- the confirm ---------------------------------------------------------------------------------

@pytest.mark.parametrize("s, w", [(31, 0), (0, 31)])  # SX33
def test_late_at_the_confirm(lab: Lab, s: float, w: float) -> None:
    ends(go([asks(lab, s, True, w)]), "not confirmed", "runs", why=SM5)
    assert lab.lines == GO + LEAVE


def test_not_late_at_the_confirm(lab: Lab) -> None:  # SX34
    error, r = go([asks(lab, 29, True)])
    assert error is None and (r.state, r.timer) == ("done", "confirmed") and lab.lines == [*GO, "commit", *OUT]


@pytest.mark.parametrize("seconds, done", [(61, False), (60, True), (31, True)])  # SX35, SX36
def test_a_confirm_answered_late(lab: Lab, seconds: float, done: bool) -> None:
    lab.plan["commit"] = [(seconds, None)]
    got = go([asks(lab, verdict=True)])
    assert lab.lines == [*GO, "commit", *OUT]
    if done:
        assert got[0] is None and got[1].state == "done"
    else:
        ends(got, "in doubt", "unsure", why=SM6)
        assert rows(got[1], "confirm", "rollback") == [("confirm", "commit", "taken", "")]


@pytest.mark.parametrize("bad, words", [  # SX38
    ("error: no", "could not be confirmed. The device's own timer of 1 minute(s) takes the change back by itself."),
    (ConnectionError("lost"), "the session failed while the confirming `commit` was sent (lost)")])
def test_a_late_confirm_that_failed_keeps_its_words(lab: Lab, bad: str | BaseException, words: str) -> None:
    lab.plan["commit"] = [(61, bad)]
    assert words in go([asks(lab, verdict=True)])[1].why


# --- Ctrl+C --------------------------------------------------------------------------------------

def told(got: tuple[BaseException | None, Change], capsys: pytest.CaptureFixture[str], why: str,
         kind: type[BaseException] = KeyboardInterrupt) -> None:
    """The stop came out, and the sentence stands once on the error output."""
    assert type(got[0]) is kind and got[1].stopped == "KeyboardInterrupt"
    assert until(got[1].why) == until(why)
    err = capsys.readouterr().err
    assert err.count(got[1].why) == 1 and err.count("The change on") == 1


def test_a_stop_when_it_is_late(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:  # SX39
    told(go([asks(lab, 31, then=KeyboardInterrupt())]), capsys, STOPPED + NONE_SENT + over())
    assert lab.lines == START + LEAVE


def test_a_stop_in_time_then_a_slow_rollback(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:  # SX41
    lab.plan[B] = [(31, None)]
    told(go([asks(lab, 5, then=KeyboardInterrupt())]), capsys, STOPPED + LOADED + over())


def test_two_stops(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:  # SX45
    lab.plan["rollback 0"] = [(0, SystemExit())]
    told(go([asks(lab, 31, then=KeyboardInterrupt())]), capsys,
         STOPPED + NONE_SENT + over() + LEFT.format("SystemExit"), SystemExit)


@pytest.mark.parametrize("verdict, plan, wait, why, at", [  # SX42 to SX44, SX65
    (False, {CC: [(31, None)]}, [], FALSE + NONE_SENT + over(), "rollback 0"),
    (False, {B: [(31, None)]}, [], FALSE + LOADED + over(), "exit"),
    (True, {CC: [(31, None)]}, [], SM5, "rollback 0"),
    (True, {"commit": [(61, None)]}, [], SM6, "exit"),
    (False, {CMP: [(0, None), (0, None), (0, "")]}, [], FALSE + SMA1 + runs(), "rollback 0"),
    (False, {V: [(0, TimeoutError())]}, [(1, TimeoutError())], FALSE + NONE_SENT + DEAF + runs(), "rollback 0"),
    (True, {V: [(0, TimeoutError())]}, [(1, TimeoutError())],
     "The change on edge1 was not confirmed: " + DEAF + runs(), "rollback 0")])
def test_a_stop_while_leaving(lab: Lab, capsys: pytest.CaptureFixture[str], verdict: bool, plan: Any, wait: Any,
                              why: str, at: str) -> None:
    lab.plan = {k: list(v) for k, v in plan.items()}
    lab.wait = list(wait)
    lab.plan.update({"rollback 0": [(0, KeyboardInterrupt())]} if at == "rollback 0" else
                    {OUT[0]: [(0, None), (0, KeyboardInterrupt())]})
    told(go([asks(lab, verdict=verdict, hide=True)]), capsys, why + LEFT.format("KeyboardInterrupt"))


@pytest.mark.parametrize("after, sent, row", [  # SX47, SX66
    (V, [], ("rollback", B, "not sent", "not sent: the program was stopped")),
    (CMP, [B, CMP], ("rollback", B, "taken", ""))])
def test_a_stop_while_the_clock_is_read_in_the_rollback(lab: Lab, capsys: pytest.CaptureFixture[str], after: str,
                                                        sent: list[str], row: tuple[str, ...]) -> None:
    def arm(show: Callable[[str], Any]) -> bool:
        show(NTP)
        lab.stop_clock_after = after
        return False

    got = go([arm])
    assert type(got[0]) is KeyboardInterrupt and got[1].stopped == "KeyboardInterrupt"
    assert lab.lines == [*GO, *sent, *LEAVE]
    assert "THE ROLLBACK WAS STOPPED (KeyboardInterrupt) before its commit" in got[1].why
    assert rows(got[1], "rollback") == [row] and capsys.readouterr().err.count(got[1].why) == 1


def test_a_stop_while_the_clock_is_read_after_the_confirm(lab: Lab) -> None:  # SX64
    lab.stop_clock_after = "commit"
    got = go([asks(lab, verdict=True)])
    assert type(got[0]) is KeyboardInterrupt and lab.lines == [*GO, "commit", *LEAVE]
    ends(got, "in doubt", "unsure")
    assert "the program was stopped at the confirming `commit` (KeyboardInterrupt)" in got[1].why


# --- dry run, replay, rollback 0 -------------------------------------------------------------------

def test_replay(lab: Lab, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # SX49, SXA5, SXB1-16
    folder = tmp_path / "saved" / "edge1"
    folder.mkdir(parents=True)
    (folder / "show_configuration.txt").write_text("set version 26.2\n", encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(folder.parent))
    monkeypatch.setattr(device, "ssh", lambda d: Session(d, device._Replay(folder.parent, d)))
    got = go([asks(lab)])  # no saved answer for the read
    ends(got, "rolled back", "confirmed", (1, 0, 0), rolled_back=True)
    assert rows(got[1], "compare")[-1] == ("compare", CMP, "taken", "")
    ends(go([asks(lab, 31)]), "not rolled back", "runs", (0, 0, 1))


BAD = ["rollback 0", "rollback  0", "rollback\t0", "rollback\u00a00", "  rollback 0  ", "rollback 0\r", "rollback 00",
       "rollback 000"]


@pytest.mark.parametrize("rollback", [[x] for x in BAD] + [[D, "rollback 0"], ["rollback 0", D]])
@pytest.mark.parametrize("mode", ["", "BOGO_DRY", "BOGO_REPLAY"])
def test_rollback_0_is_refused(lab: Lab, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                               rollback: list[str], mode: str) -> None:  # SX50 to SX53
    if mode:
        monkeypatch.setenv(mode, "1")
    got = go([asks(lab)], rollback)
    line = next(x for x in rollback if x != D)
    ends(got, "not made", "none", why="The change on edge1 has a rollback line Junos must not be sent: "
         f"`{line}`. `rollback 0` is the configuration with the change in it. Write `rollback 1`. Nothing was sent.")
    assert lab.opened == 0 and got[1].lines == [] and got[1].backup is None and capsys.readouterr().out == ""


@pytest.mark.parametrize("line", ["rollback", "Rollback 0", "rollback 0 # x", "rollback 0;", "rollback 0 | no-more",
                                  "rollback +0", 'rollback "0"', "rollback \u0660", "rollback \uff10",
                                  "rollback \uff11", "rollback \u00b2"])
def test_other_forms_keep_the_sentence_of_today(lab: Lab, line: str) -> None:  # SX54
    assert "A line starts with set, delete, activate" in go([asks(lab)], [line])[1].why
    assert lab.opened == 0


@pytest.mark.parametrize("line", ["rollback 1", "rollback 01", "rollback 2", "rollback 49"])
def test_other_numbers_are_sent(lab: Lab, line: str) -> None:  # SX55
    undone(lab, go([asks(lab)], [line]), GO, [line])


# --- the compare before the rollback's commit --------------------------------------------------------

@pytest.mark.parametrize("answer, seconds", [("", 0), ("[edit]", 0), ("error: x", 0), ("", 31)])  # SXA1, SXA3
def test_no_difference_no_commit(lab: Lab, answer: str, seconds: float, capsys: pytest.CaptureFixture[str]) -> None:
    lab.plan[CMP] = [(0, None), (0, None), (seconds, answer)]
    got = go([asks(lab)], [D])
    assert lab.lines == [*GO, D, CMP, *LEAVE]
    ends(got, "not rolled back", "runs", why=FALSE + SMA1 + runs())
    assert rows(got[1], "compare")[-1] == ("compare", CMP, "taken", "")


@pytest.mark.parametrize("sign", ["-", "+", "!"])  # SXA2
def test_a_difference_is_committed(lab: Lab, sign: str) -> None:
    lab.plan[CMP] = [(0, None), (0, None), (0, f"[edit system ntp]\n  {sign}  server 192.0.2.123;")]
    undone(lab, go([asks(lab)], [D]), GO, [D])


@pytest.mark.parametrize("bad, words", [(ConnectionError("lost"), "THE ROLLBACK COULD NOT BE SENT (lost)."),  # SXA4
                                        (KeyboardInterrupt(), "THE ROLLBACK WAS STOPPED (KeyboardInterrupt)")])
def test_the_compare_is_lost(lab: Lab, bad: BaseException, words: str) -> None:
    lab.plan[CMP] = [(0, None), (0, None), (0, bad)]
    assert words in go([asks(lab)])[1].why and lab.lines == [*GO, B, CMP, *LEAVE]


# --- the answer that is still owed ---------------------------------------------------------------------

LATE = TimeoutError("late")
NEVER = (30.0, TimeoutError("the device did not finish its answer"))
TEN = Duration(10, "min")


@pytest.mark.parametrize("bad", [KeyboardInterrupt(), LATE])  # SXB1-1, SXB1-2
def test_the_answer_comes_and_the_rollback_goes_in(lab: Lab, bad: BaseException) -> None:
    lab.plan[V], lab.wait = [(120, bad)], [(3, None)]
    got = go([asks(lab)], revert=TEN)
    undone(lab, got, [*GO, WAIT], [B])
    assert not [x for x in got[1].lines if x.text == WAIT]


@pytest.mark.parametrize("bad, why", [  # SXB1-4, SXB1-5
    (LATE, "The change on edge1 failed: the verify line `T` could not be read (RuntimeError: late)."),
    (KeyboardInterrupt(), STOPPED)])
def test_the_answer_never_comes(lab: Lab, capsys: pytest.CaptureFixture[str], bad: BaseException, why: str) -> None:
    lab.plan[V], lab.wait = [(120, bad)], [NEVER]
    got = go([asks(lab)], revert=TEN)
    assert lab.lines == [*GO, WAIT, *LEAVE]
    ends(got, "not rolled back", "runs", (0, 0, 1), why + NONE_SENT + DEAF + runs(10))
    assert rows(got[1], "rollback") == [("rollback", B, "not sent", "not sent: a read before it got no answer")]
    if isinstance(bad, KeyboardInterrupt):
        told(got, capsys, got[1].why)


@pytest.mark.parametrize("wait, late", [((21, None), True), ((15, None), False), (NEVER, True)])  # SXB1-6, SXB1-7
def test_the_wait_counts_in_the_time(lab: Lab, wait: Any, late: bool) -> None:
    lab.plan[V], lab.wait = [(10, LATE)], [wait]
    got = go([asks(lab)])
    if late:
        assert until(got[1].why).endswith(NONE_SENT + over()) and lab.lines == [*GO, WAIT, *LEAVE]
    else:
        undone(lab, got, [*GO, WAIT], [B])


def test_a_hidden_time_out_and_the_confirm(lab: Lab) -> None:  # SXB1-8 to SXB1-10
    lab.plan[V], lab.wait = [(10, LATE), (10, LATE), (10, LATE)], [(3, None), NEVER, (21, None)]
    error, r = go([asks(lab, verdict=True, hide=True)], revert=TEN)
    assert error is None and r.state == "done" and lab.lines == [*GO, WAIT, "commit", *OUT]
    for revert, why in ((TEN, DEAF + runs(10)), (MIN, over())):
        lab.again()
        ends(go([asks(lab, verdict=True, hide=True)], revert=revert), "not confirmed", "runs",
             why="The change on edge1 was not confirmed: " + why)
        assert lab.lines == [*GO, WAIT, *LEAVE]


def test_two_reads(lab: Lab) -> None:  # SXB1-11, SXB1-12, SXB1-19
    lab.plan[V], lab.wait = [(10, LATE)], [(3, None)]
    undone(lab, go([asks(lab, verdict=True, hide=True), asks(lab)], revert=TEN), [*GO, WAIT, V], [B])
    lab.again()
    lab.plan[V], lab.wait = [(10, LATE)], [NEVER]
    got = go([asks(lab, verdict=True, hide=True), asks(lab)], revert=TEN)
    assert lab.lines == [*GO, WAIT, *LEAVE]
    assert "(RuntimeError: a read before it got no answer)." + NONE_SENT + DEAF in got[1].why
    assert len(rows(got[1], "read")) == 2  # the backup and the first read
    assert rows(got[1], "verify")[-1] == ("verify", "T", "not read", "a read before it got no answer")
    lab.again()
    lab.plan[V], lab.wait = [(10, LATE), (10, LATE)], [(3, None), (3, None)]
    error, _ = go([asks(lab, verdict=True, hide=True)] * 2, revert=TEN)
    assert error is None and lab.lines == [*GO, WAIT, V, WAIT, "commit", *OUT]


@pytest.mark.parametrize("tests, why", [  # SXB1-13, SXB1-14, SXB1-18
    ([(False, False)], "THE ROLLBACK WAS STOPPED (KeyboardInterrupt) before its commit"),
    ([(True, True)], "The change on edge1 was not confirmed: " + DEAF + runs(10)),
    ([(True, True), (False, False)], STOPPED + NONE_SENT + DEAF + runs(10))])
def test_a_stop_in_the_wait(lab: Lab, capsys: pytest.CaptureFixture[str], tests: list[tuple[bool, bool]],
                            why: str) -> None:
    lab.plan[V], lab.wait = [(10, LATE)], [(1, KeyboardInterrupt())]
    got = go([asks(lab, verdict=v, hide=h) for v, h in tests], revert=TEN)
    assert lab.lines == [*GO, WAIT, *LEAVE] and why in until(got[1].why)
    told(got, capsys, got[1].why)


def test_nothing_is_owed_after_a_read_that_was_not_sent(lab: Lab) -> None:  # SXB1-15
    undone(lab, go([lambda show: bool(show("version | save x"))]), START, [B])


class Conn:
    """The session package: text that comes at given times, and nothing may be written."""

    def __init__(self, now: list[float], comes: list[tuple[float, str | BaseException]]) -> None:
        self.now, self.comes = now, comes

    def read_channel(self) -> str:
        got = ""
        while self.comes and self.comes[0][0] <= self.now[0] + 1e-6:
            x = self.comes.pop(0)[1]
            if isinstance(x, BaseException):
                raise x
            got += x
        return got


@pytest.mark.parametrize("comes, end", [  # SXB1-17
    ([(2, "server 192.0.2.1;\n\nadmin@edge1# ")], 3), ([(2, "x\nadmin@edge1> ")], 3),
    ([(2, "x\n\n{master:0}[edit]\nadmin@edge1# ")], 3), ([(0, "st# ")], 1),
    ([(0, "configuration>\n"), (0.5, "x\nadmin@edge1# ")], 1.5), ([], None), ([(0, "# ")], None),
    ([(0, "no prompt")], None), ([(29.5, "admin@edge1# ")], None), ([(1, ConnectionError("lost"))], ConnectionError),
    ([(1, KeyboardInterrupt())], KeyboardInterrupt)])
def test_the_method(monkeypatch: pytest.MonkeyPatch, comes: list[tuple[float, str | BaseException]], end: Any) -> None:
    now = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    monkeypatch.setattr(time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    live = object.__new__(device._Live)
    live._conn, live._unsure = Conn(now, comes), False  # type: ignore[assignment]
    if isinstance(end, type):
        with pytest.raises(end):
            live.catch_up()
    elif end is None:
        with pytest.raises(TimeoutError, match="the device did not finish its answer"):
            live.catch_up()
        assert 29.9 < now[0] < 30.2
    else:
        live.catch_up()
        assert end - 0.01 < now[0] < end + 0.2 and comes == []
    assert live._unsure is False


@pytest.mark.parametrize("wait", [(2.0, None), NEVER])  # SXB2-6
def test_late_already_before_the_wait(lab: Lab, wait: Any) -> None:
    lab.plan[V], lab.wait = [(120, LATE)], [wait]
    assert until(go([asks(lab)])[1].why).endswith(NONE_SENT + over()) and lab.lines == [*GO, WAIT, *LEAVE]


def test_the_session_is_gone_and_it_is_late(lab: Lab) -> None:  # SX8
    lost = ConnectionError("lost")
    lab.plan.update({V: [(0, lost)], "rollback 0": [(0, lost)], OUT[0]: [(0, None), (0, lost)]})
    lab.wait = [(0, lost)]
    got = go([asks(lab, 31)])
    assert lab.lines == [*GO, WAIT, *LEAVE]
    ends(got, "not rolled back", "runs", (0, 0, 1),
         "The change on edge1 failed: the verify line `T` could not be read (RuntimeError: lost)." + NONE_SENT + over())
    assert [x[2] for x in rows(got[1], "leave")] == ["failed", "failed"]


@pytest.mark.parametrize("bad, state", [(ConnectionError("lost"), "failed"), ("error: no", "refused")])  # SX23
def test_the_draft_is_not_emptied(lab: Lab, bad: str | BaseException, state: str) -> None:
    lab.plan.update({B: [(31, None)], "rollback 0": [(0, bad)]})
    got = go([asks(lab)])
    assert lab.lines == [*GO, B, CMP, *LEAVE]
    ends(got, "not rolled back", "runs", why=FALSE + LOADED + over())
    assert rows(got[1], "leave")[-2][2] == state


def test_the_answer_comes_and_the_rollback_line_is_refused(lab: Lab) -> None:  # SXB1-3
    lab.plan.update({V: [(2, KeyboardInterrupt())], B: [(0, "syntax error.")]})
    lab.wait = [(3, None)]
    assert "THE ROLLBACK WAS NOT COMMITTED" in go([asks(lab)], revert=TEN)[1].why
    assert lab.lines == [*GO, WAIT, B, *LEAVE]


def test_a_stop_at_a_slow_rollback_line(lab: Lab) -> None:  # SX46
    lab.plan[B] = [(31, KeyboardInterrupt())]
    got = go([asks(lab)])
    assert "THE ROLLBACK WAS STOPPED (KeyboardInterrupt) before its commit" in got[1].why
    assert type(got[0]) is KeyboardInterrupt and lab.lines == [*GO, B, *LEAVE]

# --- the other cases of section 8 --------------------------------------------------

def test_two_verify_lines_share_the_time(lab: Lab) -> None:  # SX10
    ends(go([asks(lab, 20, True), asks(lab, 11)]), "not rolled back", "runs", (0, 0, 1), FALSE + NONE_SENT + over())
    assert lab.lines == [*GO, V, *LEAVE]


@pytest.mark.parametrize("s, w", [(0, 31), (31, 0)])  # SX20
def test_one_clock_alone_before_the_rollbacks_commit(lab: Lab, s: float, w: float) -> None:
    usual = lab.usual

    def slow(line: str) -> str:
        if line == B:
            lab.move(s, w)
        return usual(line)

    lab.usual = slow  # type: ignore[method-assign]
    ends(go([asks(lab)], target=device.ssh(EDGE)), "not rolled back", "runs", why=FALSE + LOADED + over())
    assert lab.lines == [*GO, B, CMP, *LEAVE] and lab.closed == 0  # SX24


@pytest.mark.parametrize("s, w", [(0, 61), (61, 0)])  # SX37
def test_one_clock_alone_at_the_answer_of_the_confirm(lab: Lab, s: float, w: float) -> None:
    usual = lab.usual

    def slow(line: str) -> str:
        if line == "commit":
            lab.move(s, w)
        return usual(line)

    lab.usual = slow  # type: ignore[method-assign]
    ends(go([asks(lab, verdict=True)]), "in doubt", "unsure", why=SM6)


def test_a_stop_in_time_and_its_rollback(lab: Lab) -> None:  # SX40
    got = go([asks(lab, 5, then=KeyboardInterrupt())])
    assert type(got[0]) is KeyboardInterrupt
    undone(lab, got, START, [B])


def test_a_refused_apply_line_still_empties_the_draft(lab: Lab) -> None:  # SX59
    lab.plan[A] = [(0, "syntax error.")]
    _, r = go([asks(lab)])
    assert lab.lines == [*START[:5], *LEAVE] and (r.state, r.timer) == ("not made", "none")
    assert r.why == (f"The change on edge1 was not made: the device refused the line `{A}`. Nothing was applied: the "
                     "draft was emptied.")


def test_which_mistake_is_said_first(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:  # SX56, SX57
    for apply, rollback in ((["rollback 0"], [B]), (["edit system"], ["rollback 0"])):
        why = go([asks(lab)], rollback, apply)[1].why
        assert f"apply line Junos must not be sent: `{apply[0]}`" in why
    assert "rollback line Junos must not" not in go([asks(lab)], ["rollback 0"], [])[1].why
    monkeypatch.setenv("BOGO_DRY", "1")
    assert "rollback line Junos must not" in go([asks(lab)], ["rollback 0"], [])[1].why and lab.opened == 0


def test_the_check_says_nothing_of_rollback_0(tmp_path: Path) -> None:  # SX58: it does not know the platform
    b = make_build(tmp_path, {"main.bogo": in_main(
        'd: Device = Device(name="edge1", ip=192.0.2.1, platform="junos")\n'
        "change on d:\n    apply:\n        set system ntp server 192.0.2.123\n    rollback:\n        rollback 0\n")})
    assert b.ok and not [x for x in b.diags if "rollback 0" in x.message]


@pytest.mark.parametrize("platform", ["iosxe", "nxos", "asa"])  # SX61, SXA7, SX82
def test_a_cisco_change_is_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    b = ios.fresh(monkeypatch, tmp_path)
    ios.clocked(b, monkeypatch)
    for _ in range(2):  # a failed change does not refuse the next one
        with pytest.raises(ChangeError) as e:
            ios.drive(b, ios.rdev(platform=platform), ios.APPLY, [*ios.RB, "rollback 0"], ios.slow(3600, False)(b),
                      None)
        assert str(e.value) == ("The change on R1 failed: the verify line `the test` is false. The rollback lines "
                                "were sent.")
    assert b.kit.sent.count("rollback 0") == 2 and not [x for x in b.kit.sent if "compare" in x]


def test_an_ios_timer_keeps_its_words(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # SX62, SX82
    b = ios.fresh(monkeypatch, tmp_path)
    ios.clocked(b, monkeypatch)
    for _ in range(2):
        with pytest.raises(ChangeError, match="ran out before the rollback started. The device goes back") as e:
            ios.drive(b, ios.rdev(), ios.APPLY, ios.RB, ios.slow(31, False)(b), MIN)
        assert "commit nothing" not in str(e.value)


# --- a change that waits is remembered (DESIGN.md 91.22 section 16) --------------------------------------

LOST, STOP = ConnectionError("lost"), KeyboardInterrupt()
MAY = ("The change on edge1 is not confirmed: {} while the commit was sent ({}). The device may have made the commit. "
       "If it did, its own timer of 1 minute(s) takes the change back by itself." + AFTER)
EITHER = ("The device may have made {} commit. If it did not, its own timer of 1 minute(s) takes the change back by "
          "itself: commit nothing on this device until UNTIL. Check the device{}.")
MADE, GONE_IN = EITHER.format("the", ""), EITHER.format("that", " now")
NOT_IN = FALSE + " THE ROLLBACK MAY NOT HAVE GONE IN ({}). " + GONE_IN
IN_DOUBT, NOT_CONFIRMED = ("in doubt", "unsure"), ("not confirmed", "runs")
NOT_BACK, NOT_BACK2 = ("not rolled back", "runs"), ("not rolled back", "unsure")
Ending = tuple[dict[str, Any], list[Any], dict[str, Any], tuple[str, str], str, list[str]]
# the plan, the waits, the verify test, the state and the timer, the sentence, the lines sent
WAITS: dict[str, Ending] = {
    "SM1a": ({}, [], {"s": 31}, NOT_BACK, FALSE + NONE_SENT + over(), GO + LEAVE),
    "SM1b": ({B: [(31, None)]}, [], {}, NOT_BACK, FALSE + LOADED + over(), [*GO, B, CMP, *LEAVE]),
    "SM5": ({}, [], {"s": 31, "verdict": True}, NOT_CONFIRMED, SM5, GO + LEAVE),
    "SMA1": ({CMP: [(0, None), (0, None), (0, "")]}, [], {}, NOT_BACK, FALSE + SMA1 + runs(), [*GO, B, CMP, *LEAVE]),
    "SMB1-1": ({V: [(0, LATE)]}, [(1, LATE)], {"hide": True}, NOT_BACK, FALSE + NONE_SENT + DEAF + runs(),
               [*GO, WAIT, *LEAVE]),
    "SMB1-2": ({V: [(0, LATE)]}, [(1, LATE)], {"hide": True, "verdict": True}, NOT_CONFIRMED,
               "The change on edge1 was not confirmed: " + DEAF + runs(), [*GO, WAIT, *LEAVE]),
    "SM8-lost": ({CC: [(0, LOST)]}, [], {}, IN_DOUBT, MAY.format("the session failed", "lost"), START + LEAVE),
    "SM8-stop": ({CC: [(0, STOP)]}, [], {}, IN_DOUBT, MAY.format("the program was stopped", "KeyboardInterrupt"),
                 START + LEAVE),
    "SM9": ({"commit": [(0, STOP)]}, [], {"verdict": True}, IN_DOUBT, "The change on edge1 was sent, but the program "
            "was stopped at the confirming `commit` (KeyboardInterrupt). " + MADE, [*GO, "commit", *LEAVE]),
    "SM10": ({"commit": [(0, LOST)]}, [], {"verdict": True}, IN_DOUBT, "The change on edge1 may be confirmed: the "
             "session failed while the confirming `commit` was sent (lost). " + MADE, [*GO, "commit", *OUT]),
    "SM11": ({"commit": [(0, "error: no")]}, [], {"verdict": True}, NOT_CONFIRMED,
             "The change on edge1 could not be confirmed. " + runs(), [*GO, "commit", *OUT]),
    "SM12": ({B: [(0, "syntax error.")]}, [], {}, NOT_BACK, FALSE + " THE ROLLBACK WAS NOT COMMITTED (the device "
             "refused the rollback line `rollback 1`): Bogolang emptied the draft and committed nothing. " + runs(),
             [*GO, B, *LEAVE]),
    "SM13": ({B: [(0, LOST)]}, [], {}, NOT_BACK, FALSE + " THE ROLLBACK COULD NOT BE SENT (lost). " + runs(),
             [*GO, B, *LEAVE]),
    "SM14": ({B: [(0, STOP)]}, [], {}, NOT_BACK, FALSE + " THE ROLLBACK WAS STOPPED (KeyboardInterrupt) before its "
             "commit: Bogolang empties the draft and commits nothing. " + runs(), [*GO, B, *LEAVE]),
    "SM15": ({"commit": [(0, LOST)]}, [], {}, NOT_BACK2,
             NOT_IN.format("the session failed while its `commit` was sent (lost)"), [*GO, B, CMP, "commit", *LEAVE]),
    "SM16": ({"commit": [(0, STOP)]}, [], {}, NOT_BACK2, NOT_IN.format("the program was stopped while its `commit` was "
             "sent, KeyboardInterrupt"), [*GO, B, CMP, "commit", *LEAVE]),
}


def first(lab: Lab, name: str, **kw: Any) -> tuple[BaseException | None, Change]:
    plan, wait, test, *_ = WAITS[name]
    lab.plan, lab.wait = {k: list(v) for k, v in plan.items()}, list(wait)
    return go([asks(lab, **test)], **kw)


def sm7(left: str, at: str, ip: str = "192.0.2.1", name: str = "edge1", sent: str = "Nothing was sent.") -> str:
    return (f"The change on {name} was not made: an earlier change of this program on this device ({ip}) is not "
            "confirmed, and the device's own timer may still take it back. A commit now could keep it. Try again in "
            f"{left}, after {at}. {sent}")


def refused(got: tuple[BaseException | None, Change], left: str = "3 minutes", at: str = "09:03:00 UTC+01:00",
            **kw: str) -> None:
    ends(got, "not made", "none", why=sm7(left, at, **kw))
    assert isinstance(got[0], ChangeError)


def nothing_new(lab: Lab, act: Callable[[], None]) -> None:
    """No session, no line, no row and no backup file more than before."""
    def now() -> tuple[int, int, int, int]:
        return lab.opened, len(lab.lines), len(device.record()), len(list(Path(sys.argv[0]).parent.rglob("*.txt")))
    was = now()
    act()
    assert now() == was


def made(lab: Lab, got: tuple[BaseException | None, Change]) -> None:
    assert got[0] is None and got[1].state == "done"


def good(lab: Lab, **kw: Any) -> tuple[BaseException | None, Change]:
    lab.plan, lab.compares = {}, 0
    return go([asks(lab, verdict=True)], **kw)


@pytest.mark.parametrize("name", list(WAITS))  # SX67, SX84
def test_an_ending_that_waits_refuses_the_next_change(lab: Lab, name: str) -> None:
    got = first(lab, name)
    *_, (state, timer), why, lines = WAITS[name]
    r = got[1]
    assert (r.state, r.timer, r.rolled_back, lab.lines) == (state, timer, False, lines)
    at = f"{lab.w + timedelta(hours=1, seconds=180):%H:%M:%S} UTC+01:00"  # from the leave (5b-33)
    assert r.why == why.replace("UNTIL", at) and "within" not in r.why
    nothing_new(lab, lambda: refused(good(lab), at=at))
    assert good(lab)[1].backup is None


def test_a_stop_after_the_confirm_was_answered_still_waits(lab: Lab) -> None:  # SX64, SX67
    lab.stop_clock_after = "commit"
    go([asks(lab, verdict=True)])
    refused(good(lab))


@pytest.mark.parametrize("plan, test", [  # SX68
    ({}, {"verdict": True}), ({}, {}), ({"commit": [(61, None)]}, {"verdict": True}),
    ({A: [(0, "syntax error.")]}, {}), ({"commit check": [(0, "error: no")]}, {}),
    ({CC: [(0, "error: commit failed")]}, {}), ({CC: [(0, "x\nsyntax error.")]}, {}),
    ({OUT[0]: [(0, None), (0, STOP)]}, {"verdict": True}), ({OUT[0]: [(0, None), (0, STOP)]}, {}),
    ({CMP: [(0, "+ x;")]}, {}), ({"configure exclusive": [(0, "error: configuration database locked")]}, {}),
    ({"commit check": [(0, STOP)]}, {})])
def test_an_ending_that_does_not_wait(lab: Lab, plan: dict[str, Any], test: dict[str, Any]) -> None:
    lab.plan = {k: list(v) for k, v in plan.items()}
    go([asks(lab, **test)])
    made(lab, good(lab))


def test_a_refused_rollback_0_does_not_wait(lab: Lab) -> None:  # SX68, SM2
    go([asks(lab)], ["rollback 0"])
    made(lab, good(lab))


@pytest.mark.parametrize("revert, lasts", [(MIN, 180), (None, 720)])  # SX69, SX78
def test_how_long_it_waits(lab: Lab, revert: Duration | None, lasts: int) -> None:
    lab.plan[CC] = [(lasts - 125, None)]  # late whatever the verify line does; the time counts from the answer
    got = go([asks(lab)], revert=revert)
    assert (got[1].state, got[1].timer) == ("not rolled back", "runs")
    at = "09:03:55 UTC+01:00" if revert else "09:21:55 UTC+01:00"
    assert at in got[1].why
    seen = []
    for _ in range(3):
        seen.append(re.search("again in (.*), after (.*)[.] Nothing", good(lab)[1].why))
        lab.move(1 if lasts == 180 else 60)
    n = lasts // 60
    assert [m and m[2] for m in seen] == [at] * 3
    assert [m and m[1] for m in seen] == [f"{x} minutes" for x in ((n, n, n) if lasts == 180 else (n, n - 1, n - 2))]
    lab.move(lasts - 1 - (lab.s - (1000 + lasts - 125)))
    refused(good(lab), "1 second", at)
    lab.move(1)
    made(lab, good(lab))


OUT_LINE = "exit configuration-mode"


@pytest.mark.parametrize("plan, leave, tail", [  # SX88
    ({OUT_LINE: [(0, None), (5, None)]}, 5, ""),
    ({"rollback 0": [(120, LATE)], OUT_LINE: [(0, None), (120, LATE)]}, 240, ""),
    ({OUT_LINE: [(0, None), (5, STOP)]}, 5, LEFT.format("KeyboardInterrupt"))], ids=["slow", "no answer", "stop"])
def test_the_wait_starts_again_at_the_leave(lab: Lab, plan: dict[str, Any], leave: int, tail: str) -> None:
    lab.plan = {k: list(v) for k, v in plan.items()}
    got = go([asks(lab, 200)])  # longer than the whole wait, counted from the answer
    at = f"{lab.w + timedelta(hours=1, seconds=180):%H:%M:%S} UTC+01:00"
    assert lab.s == 1200 + leave
    assert got[1].why == (FALSE + NONE_SENT + over()).replace("UNTIL", at) + tail
    assert str(got[0]) == got[1].why or tail
    lab.move(179)
    refused(good(lab), "1 second", at)
    lab.move(1)
    made(lab, good(lab))


def test_the_wait_starts_again_before_the_leave_too(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:  # SX89
    """The entry ran out in a long verify: a change of another thread is refused already while this one leaves."""
    seen: list[Any] = []
    began: list[int] = []
    step = lab.step

    def slow(command: str) -> str:
        if command == OUT_LINE and CC in lab.lines and not began:  # once: the other change leaves by this too
            began.append(1)
            nothing_new(lab, lambda: seen.append(in_thread(lambda: good(lab))))
        return step(command)

    monkeypatch.setattr(lab, "step", slow)
    go([asks(lab, 200)])
    refused(*seen, at="09:06:20 UTC+01:00")


@pytest.mark.parametrize("leave", [None, STOP])
@pytest.mark.parametrize("plan, verdict", [({}, True), ({}, False), ({CC: [(0, "error: commit failed")]}, True)],
                         ids=["done", "undone", "refused"])
def test_an_entry_taken_out_is_not_put_back(lab: Lab, plan: dict[str, Any], verdict: bool, leave: Any) -> None:  # SX90
    lab.plan = {k: list(v) for k, v in plan.items()} | {OUT_LINE: [(0, None), (5, leave)]}
    go([asks(lab, verdict=verdict)])
    assert change._waits(EDGE.ip) == 0
    made(lab, good(lab))


def test_a_stop_before_the_entry_is_in_leaves_one(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:  # SX91
    remember, calls = change._remember, []

    def stopped(ip: IP, w: Any) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise KeyboardInterrupt
        remember(ip, w)

    monkeypatch.setattr(change, "_remember", stopped)
    got = go([asks(lab)])
    assert isinstance(got[0], KeyboardInterrupt) and not [x for x in lab.lines if x.startswith(CC)]
    assert until(got[1].why) == MAY.format("the program was stopped", "KeyboardInterrupt")
    refused(good(lab))


def test_the_steady_clock_alone_counts(lab: Lab) -> None:  # SX70, SX74
    first(lab, "SM1a")
    lab.move(0, 3600)
    refused(good(lab), at="10:03:31 UTC+01:00")
    lab.move(180, 0)
    made(lab, good(lab))


def test_the_time_after_a_commit_with_no_answer(lab: Lab) -> None:  # SX71
    lab.plan[CC] = [(120, TimeoutError("no answer"))]
    assert "until 09:05:00 UTC+01:00. Check" in go([asks(lab)])[1].why
    lab.move(179)
    refused(good(lab), "1 second", "09:05:00 UTC+01:00")
    lab.move(1)
    made(lab, good(lab))


@pytest.mark.parametrize("a, b, same", [  # SX72, SX73
    ("192.0.2.1", "192.0.2.1", True), ("2001:db8::1", "2001:DB8:0::1", True), ("192.0.2.1", "::ffff:192.0.2.1", True),
    ("::ffff:192.0.2.1", "192.0.2.1", True), ("fe80::1%1", "fe80::1%1", True), ("fe80::1%1", "fe80::1%2", False),
    ("192.0.2.1", "192.0.2.9", False), ("192.0.2.1", "2001:db8::1", False)])
@pytest.mark.parametrize("opened", [False, True])
def test_the_same_device_is_the_same_address(lab: Lab, a: str, b: str, same: bool, opened: bool) -> None:
    first(lab, "SM1a", target=Device(name="edge1", ip=IP(a), platform="junos"))
    other = Device(name="edge1", ip=IP(b), platform="junos")
    got = good(lab, target=device.ssh(other) if opened else other)
    if same:
        refused(got, at="09:03:31 UTC+01:00", ip=str(IP(b)))
    else:
        made(lab, got)
        assert "an earlier change" in good(lab, target=Device(name="edge1", ip=IP(a), platform="junos"))[1].why  # SF47


def test_another_name(lab: Lab) -> None:  # SX72
    first(lab, "SM1a")
    with pytest.raises(ChangeError) as e:
        with __bogo_change__(Device(name="core9", ip=IP("192.0.2.1"), platform="junos"), MIN) as c:
            c.section("apply")
            c.line(A)
            c.section("rollback")
            c.line(B)
    assert str(e.value) == sm7("3 minutes", "09:03:31 UTC+01:00", name="core9")


def test_the_address_of_the_session_counts(lab: Lab) -> None:  # SX86
    d = Device(name="edge1", ip=IP("192.0.2.1"), platform="junos")
    session = device.ssh(d)
    d.ip = IP("192.0.2.9")
    first(lab, "SM1a", target=session)
    refused(good(lab), at="09:03:31 UTC+01:00")
    refused(good(lab, target=session), at="09:03:31 UTC+01:00")
    made(lab, good(lab, target=d))


def in_thread(act: Callable[[], Any]) -> Any:
    got: list[Any] = []
    t = threading.Thread(target=lambda: got.append(act()))
    t.start()
    t.join(20)
    return got[0]


def test_a_change_in_verify_stops_the_one_of_another_thread(lab: Lab) -> None:  # SX75
    got: list[Any] = []

    def test(show: Callable[[str], Any]) -> bool:
        nothing_new(lab, lambda: got.append(in_thread(lambda: go([asks(lab)]))))
        return True

    made(lab, go([test]))
    refused(got[0])
    made(lab, good(lab))


def test_a_change_waits_from_the_sending(lab: Lab) -> None:  # SF33: the lock can be free before the answer comes
    got: list[Any] = []
    usual = lab.usual

    def slow(line: str) -> str:
        if line == CC and not got:
            nothing_new(lab, lambda: got.append(in_thread(lambda: go([asks(lab)]))))
        return usual(line)

    lab.usual = slow  # type: ignore[method-assign]
    made(lab, go([asks(lab, verdict=True)]))
    refused(got[0])


def test_a_change_that_fails_while_another_one_starts(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:  # SX76
    second = Lab()
    labs = [second, lab]
    monkeypatch.setattr(device, "ssh", lambda d: Session(d, labs.pop(0)))  # type: ignore[arg-type]

    def send(command: str, change: bool = False) -> str:
        in_thread(lambda: first(lab, "SM1a"))
        return "set version 26.2\n"

    second.send = send  # type: ignore[method-assign]
    got = go([asks(second)])
    refused(got, at="09:03:31 UTC+01:00", sent="No configuration line was sent.")
    assert second.lines == ["configure", CMP, *OUT, "configure exclusive", *OUT] and second.closed == 1
    assert got[1].backup is not None and got[1].backup.exists()
    assert rows(got[1], "apply", "rollback") == [
        ("apply", A, "not sent", "not sent: an earlier change may still wait on the device's own timer")]
    assert [x[1] for x in rows(got[1], "enter")] == ["configure", CMP, *OUT, "configure exclusive"]


def test_the_next_change_does_not_keep_the_failed_one(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:  # SX77
    more = "set system ntp server 192.0.2.99"
    for remembered in (True, False):
        _forget_all()
        dev = Commits()
        monkeypatch.setattr(device, "ssh", lambda d: Session(d, dev))  # type: ignore[arg-type]
        monkeypatch.setattr(time, "monotonic", lambda: dev.s)
        monkeypatch.setattr(clock, "now_utc", dev.now)
        go([asks(dev, 45)])
        assert dev.entries[0] != dev.old
        if not remembered:  # what happened before: the first change stays for good
            _forget_all()
        dev.compares = 0
        got = go([asks(dev, verdict=True)], [B], [more])
        dev.move(180)
        assert (got[1].state == "not made") is remembered and (dev.entries[0] == dev.old) is remembered


def test_a_mistake_of_the_program_is_said_first(lab: Lab) -> None:  # SX79
    first(lab, "SM1a")
    assert "apply line Junos must not be sent" in go([asks(lab)], [B], ["edit system"])[1].why
    assert "`rollback 0` is the configuration" in go([asks(lab)], ["rollback 0"])[1].why
    assert "an earlier change" not in go([asks(lab)], [B], [])[1].why


def test_a_dry_run_asks_nothing(lab: Lab, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for fails in (False, True):  # SX80, SX48
        if fails:
            first(lab, "SM1a")
        monkeypatch.setenv("BOGO_DRY", "1")
        got = go([asks(lab, 3600, w=0)])
        assert got[0] is None and got[1].state == "dry" and "DRY RUN: change on edge1" in capsys.readouterr().out
        monkeypatch.delenv("BOGO_DRY")
        if not fails:
            made(lab, good(lab))


def test_a_replay_remembers(lab: Lab, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # SX81
    test_replay(lab, tmp_path, monkeypatch)  # its last change ends in SM1a, 31 s after its commit
    assert change._waits(IP("192.0.2.1")) == 180  # SX88: from the leave
    assert "an earlier change of this program on this device (192.0.2.1)" in go([asks(lab)])[1].why


@pytest.mark.parametrize("seconds, words", [(660, "11 minutes"), (61, "2 minutes"), (60, "1 minute"),
                                            (59.2, "1 minute"), (59, "59 seconds"), (40, "40 seconds"),
                                            (1, "1 second"), (0.4, "1 second")])
def test_the_time_left_in_words(seconds: float, words: str) -> None:  # SX83
    assert change._left(seconds) == words


def test_until(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:  # SX83
    assert change._until(180) == "09:03:00 UTC+01:00" and change._until(180.2) == "09:03:01 UTC+01:00"
    assert change._until(-5) == "08:59:55 UTC+01:00"
    lab.w = datetime(2026, 12, 24, 22, 59, 10, tzinfo=timezone.utc)
    assert change._until(120) == "2026-12-25 00:01:10 UTC+01:00"
    # the offset is that of the moment itself, not of now: the clocks change in between
    change_at = lab.w + timedelta(seconds=60)
    monkeypatch.setattr(change, "_local", lambda t: t.astimezone(timezone(timedelta(hours=2 if t < change_at else 1))))
    assert change._until(120) == "00:01:10 UTC+01:00"


@pytest.mark.parametrize("answer, words", [  # SX85
    ("commit confirmed will be automatically rolled back in 1 minutes unless confirmed",
     "commit confirmed will be automatically rolled back in 1 minutes unless confirmed"),
    ("configuration check succeeds\nwarning: x", "configuration check succeeds / warning: x"), ("", "an empty answer")])
def test_an_answer_that_is_not_clear(lab: Lab, answer: str, words: str) -> None:
    lab.plan[CC] = [(0, answer)]
    got = go([asks(lab)])
    assert until(got[1].why) == MAY.format("the answer was not clear", words) and lab.lines == START + LEAVE
    assert (got[1].state, got[1].timer, got[1].applied, got[1].rolled_back) == ("in doubt", "unsure", [], False)
    assert [x[2] for x in rows(got[1], "commit")] == ["failed"] and rows(got[1], "rollback") == []
    row = next(e for e in device.record() if e.command.startswith("[commit]"))
    assert row.ok is False and row.error == words
    refused(good(lab))


TIMER_RUNS = "commit confirmed will be automatically rolled back in 1 minutes unless confirmed"


@pytest.mark.parametrize("answer", [  # SX87
    TIMER_RUNS + "\nerror: x", TIMER_RUNS.upper() + "\nerror: x", "error: x\n" + TIMER_RUNS])
def test_a_refusal_that_names_the_running_timer_is_not_clear(lab: Lab, answer: str) -> None:
    """The device may have made the commit: to forget it would let the next commit keep it."""
    lab.plan[CC] = [(0, answer)]
    got = go([asks(lab)])
    assert until(got[1].why) == MAY.format("the answer was not clear", answer.replace("\n", " / "))
    assert lab.lines == START + LEAVE
    assert (got[1].state, got[1].timer, got[1].applied, got[1].rolled_back) == ("in doubt", "unsure", [], False)
    assert [x[2] for x in rows(got[1], "commit")] == ["failed"] and rows(got[1], "rollback") == []
    refused(good(lab))


def test_a_stop_just_after_the_rollback_was_committed(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    """The commit was answered `commit complete`: the ending does not say that it was stopped before it (SM16)."""
    def stop(ip: IP, w: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(change, "_forget", stop)
        got = go([asks(lab)])
    assert isinstance(got[0], KeyboardInterrupt)
    ends(got, *NOT_BACK2, why=WAITS["SM16"][4])
    assert lab.lines == [*GO, B, CMP, "commit", *LEAVE]
    refused(good(lab))


def test_two_devices_behind_one_address(lab: Lab) -> None:
    """The entry of one change is never taken for that of another: each takes out its own."""
    ip, a, b = IP("192.0.2.1"), change._Wait(1), change._Wait(1)
    change._remember(ip, a)
    change._remember(ip, b)
    change._forget(ip, b)
    assert change._waits(ip) == 180
    change._forget(ip, a)
    assert change._waits(ip) == 0
