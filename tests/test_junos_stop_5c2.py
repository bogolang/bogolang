"""A stop while a Junos change over SSH ends (step 5c2 of 0.4.0, DESIGN.md 91.22 subsection 20): one ending, one
sentence, made from what is noted, and a draft that is not Bogolang's own is never emptied.

The false device and the false clocks of `test_junos_rollback_5b.py`, no socket and no real wait. The two tests of the
NETCONF way use the lab of `test_netconf_change_independent.py`, on 127.0.0.1 and ::1. The numbers SX are those of
the cases of DESIGN.md 91.22, 20.6."""
from __future__ import annotations

import re
import sys
from collections.abc import Callable
from typing import Any

import pytest
import test_junos_rollback_5b as T
from test_junos_rollback_5b import A, B, CC, CMP, GO, LEAVE, LOST, OUT, START, V, asks, lab  # noqa: F401
from test_junos_change_independent import until
from test_netconf_4c_independent import env, host  # noqa: F401  (the fixtures)
from test_netconf_change_independent import clocks, end_in  # noqa: F401
from test_netconf_change_independent import lab as nclab  # noqa: F401

from bogolang import change, device
from bogolang.change import Change, ChangeError
from bogolang.device import Device, Session
from bogolang.net import IP
from bogolang.units import Duration

KI = KeyboardInterrupt
CF, CX, EX = "configure", "configure exclusive", OUT[0]
Got = tuple[BaseException | None, Change]
Stop = tuple[str, int, str, type[BaseException]]

CUT = "the program was stopped (KeyboardInterrupt) while Bogolang ended the change"
TAIL = f"T{CUT[1:]}."
HELD = " If the device still holds the draft and the lock, it frees them when it ends the session."
OTHERS = " The device holds changes that were not committed. They are somebody else's work and were left as they are."
SM18 = f"The change on edge1 failed. The rollback lines were sent. {TAIL}"
SM19 = (f"The change on edge1 is not confirmed: {CUT}. The device may hold the change. If it does, its own timer of 1 "
        f"minute(s) takes the change back by itself.{T.AFTER}")
SM20 = f"The change on edge1 may be confirmed: {CUT}. {T.MADE}"
SM21 = (f"The change on edge1 may be confirmed: the device took the confirming commit, but {CUT}. The device's own timer of "
        "1 minute(s) may have ended first. Check the device.")
SM22 = f"The change on edge1 was not made: {CUT}. Nothing was applied."
UNCLEAR = ("The change on edge1 may be confirmed: the answer was not clear while the confirming `commit` was sent ({}). "
           + T.MADE)
EMPTIED = ": the draft was emptied."
NOTHING_STOP = f"The change on edge1 was not made: the program was stopped (KeyboardInterrupt). Nothing was applied{EMPTIED}"
BEFORE = "The change on edge1 was not made: the program was stopped (KeyboardInterrupt) before anything was sent."
MADE_CUT = ("The change on edge1 was made and confirmed. The program was stopped (KeyboardInterrupt) while Bogolang left "
            "configuration mode.")
NOT_MADE, BACK = ("not made", "none"), ("rolled back", "confirmed")
SM12 = T.WAITS["SM12"][4]


class Dev(T.Lab):
    """The false device, that knows whether the session stands in configuration mode."""

    inside = False
    then: Callable[[str], None] | None = None  # called behind each answer
    ending: BaseException | None = None  # the close raises this, once
    backup: BaseException | None = None
    slow_close = 0.0

    def step(self, command: str) -> str:
        answer = super().step(command)
        if command.startswith("configure") and not answer.startswith("error"):
            self.inside = True
        if command == EX:
            self.inside = False
        if self.then is not None:
            self.then(command)
        return answer

    def send(self, command: str, change: bool = False) -> str:
        if self.backup is not None:
            raise self.backup
        return super().send(command, change)

    def close(self) -> None:
        super().close()
        self.move(self.slow_close)
        stop, self.ending = self.ending, None
        if stop is not None:
            raise stop


Way = tuple[Dev, bool, str]
WAYS = [(opened, ip) for opened in (False, True) for ip in ("192.0.2.1", "2001:db8::1")]


@pytest.fixture
def dev(lab: T.Lab, monkeypatch: pytest.MonkeyPatch) -> Dev:  # noqa: F811
    """`lab` made the clocks and the rest: the same object, with what is new here."""
    lab.__class__ = Dev
    assert isinstance(lab, Dev)
    return lab


def at(name: str, nth: int = 1, when: str = "before", stop: type[BaseException] = KI) -> Stop:
    return name, nth, when, stop


def cut(dev: Dev, mp: pytest.MonkeyPatch, *stops: Stop, tests: Any = (), verify: bool = True, opened: bool = False,
        ip: str = "192.0.2.1", plan: Any = None, **kw: Any) -> Got:
    """One change on the false device, with a stop just before or just behind the nth call of a function of change.py."""
    if plan is not None:
        dev.plan = {k: list(v) for k, v in plan.items()}
    edge = Device(name="edge1", ip=IP(ip), platform="junos")
    with mp.context() as m:
        for name, nth, when, stop in stops:
            owner: Any = change if hasattr(change, name) else change._JunosChange
            m.setattr(owner, name, stopped(getattr(owner, name), nth, when, stop))
        return T.go(list(tests) or [asks(dev, verdict=True)] if verify else None,
                    target=Session(edge, dev) if opened else edge, **kw)  # type: ignore[arg-type]


def stopped(real: Callable[..., Any], nth: int, when: str, stop: type[BaseException]) -> Callable[..., Any]:
    calls = [0]

    def f(*a: Any, **k: Any) -> Any:
        calls[0] += 1
        if calls[0] == nth and when == "before":
            raise stop
        answer = real(*a, **k)
        if calls[0] == nth and when == "after":
            raise stop
        return answer
    return f


def said(dev: Dev, got: Got, capsys: pytest.CaptureFixture[str], why: str, ending: tuple[str, str],
         kind: type[BaseException] = KI, opened: bool = False, early: bool = False, lines: list[str] | None = None,
         ip: str = "192.0.2.1") -> None:
    """The stop went on, the sentence stands once on the error output and in `why`, the session is as it must be, and
    the next change is let in when `why` says so. early: the sentence was written before LEAVE."""
    e, r = got
    err = capsys.readouterr().err
    assert type(e) is kind and r.stopped == "KeyboardInterrupt", r.stopped
    assert until(r.why) == why
    assert (r.state, r.timer, r.rolled_back) == (*ending, ending == BACK)
    assert err.count("The change on") == 1 and until(r.why) in until(err) and (early or r.why in err)
    assert "before anything was sent" not in err + r.why
    assert (dev.closed, dev.inside) == (0 if opened else 1, False)
    assert lines is None or dev.lines == lines
    following(dev, r, ip=ip)


SHOWN = re.compile("until ([0-9][^.]*)[.] Check")


def following(dev: Dev, r: Change, ip: str = "192.0.2.1") -> None:
    """The next change: refused until the time that `why` shows, or made."""
    shown = SHOWN.search(r.why)
    dev.ending = dev.then = None
    got = T.good(dev, target=Device(name="edge1", ip=IP(ip), platform="junos"))
    if shown:
        assert f", after {shown[1]}. Nothing was sent." in got[1].why
        assert got[1].state == "not made"
    else:
        T.made(dev, got)


# --- the device may hold the change (5b-37, 5b-38) -----------------------------------------------

@pytest.mark.parametrize("replay", [False, True])
@pytest.mark.parametrize("opened, ip", WAYS)
@pytest.mark.parametrize("bad", [LOST, KI()], ids=["lost", "stopped"])
@pytest.mark.parametrize("place", ["_lost", "_hands_off"])  # SX92, SX116
def test_the_commit_confirmed_was_lost(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                       place: str, bad: BaseException, opened: bool, ip: str, replay: bool) -> None:
    if replay:
        monkeypatch.setenv("BOGO_REPLAY", "saved")
    got = cut(dev, monkeypatch, at(place), plan={CC: [(0, bad)]}, opened=opened, ip=ip)
    said(dev, got, capsys, SM19, T.IN_DOUBT, opened=opened, lines=START + LEAVE, ip=ip)


@pytest.mark.parametrize("place, why", [("_hands_off", SM19), (
    "_leave", T.MAY.format("the answer was not clear", "what"))])  # SX93
def test_the_answer_was_not_clear(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                  place: str, why: str) -> None:
    got = cut(dev, monkeypatch, at(place), plan={CC: [(0, "what")]})
    assert "Nothing was applied" not in got[1].why
    said(dev, got, capsys, why, T.IN_DOUBT, lines=START + LEAVE)


def test_a_stop_between_the_two_marks_of_an_unclear_commit(dev: Dev, monkeypatch: pytest.MonkeyPatch,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    """5b-37: the ending has begun before the mark of the commit goes."""
    def mark(self: Any, name: str, value: object) -> None:
        object.__setattr__(self, name, value)
        if name == "_sending" and value == "" and hasattr(self, "_state") and self._sent:
            raise KI

    with monkeypatch.context() as m:
        m.setattr(change._JunosChange, "__setattr__", mark, raising=False)
        got = cut(dev, m, plan={CC: [(0, "what")]})
    said(dev, got, capsys, SM19, T.IN_DOUBT, lines=START + LEAVE)


@pytest.mark.parametrize("place, late", [("_ran_out", 0), ("_hands_off", 31)])  # SX94
def test_before_the_confirming_commit(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                      place: str, late: int) -> None:
    ran: list[int] = []
    real = change._JunosChange._ran_out
    monkeypatch.setattr(change._JunosChange, "_ran_out", lambda self, *a, **k: ran.append(1) or real(self, *a, **k))
    cut(dev, monkeypatch, tests=[asks(dev, late, verdict=True)])
    nth = len(ran) - 1 if place == "_ran_out" else 1  # the last reading comes behind the confirming commit
    capsys.readouterr()
    dev.again()
    dev.closed = 0
    got = cut(dev, monkeypatch, at(place, nth), tests=[asks(dev, late, verdict=True)])
    said(dev, got, capsys, SM19, T.IN_DOUBT, lines=GO + LEAVE)


@pytest.mark.parametrize("bad, why", [(LOST, SM20), (KI(), SM20), ("error: no", SM19)],
                         ids=["lost", "stopped", "refused"])
def test_the_confirming_commit_did_not_go_well(dev: Dev, monkeypatch: pytest.MonkeyPatch,  # SX95
                                               capsys: pytest.CaptureFixture[str], bad: Any, why: str) -> None:
    got = cut(dev, monkeypatch, at("_hands_off"), plan={"commit": [(0, bad)]})
    said(dev, got, capsys, why, T.IN_DOUBT, lines=[*GO, "commit", *LEAVE])


@pytest.mark.parametrize("when, late", [("before", 0), ("after", 0), ("after", 61)])  # SX96, SX119
def test_the_confirming_commit_was_taken(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                         when: str, late: int) -> None:
    got = cut(dev, monkeypatch, at("_forget", 1, when), plan={"commit": [(late, None)]})
    said(dev, got, capsys, T.WAITS["SM9"][4] if when == "before" else SM21, T.IN_DOUBT, lines=[*GO, "commit", *LEAVE])


def test_a_second_stop_at_the_start_of_the_rollback(dev: Dev, monkeypatch: pytest.MonkeyPatch,  # SX97 (1)
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    got = cut(dev, monkeypatch, at("_catch_up", 2), plan={V: [(0, KI())]})
    why = T.STOPPED + T.WAITS["SM14"][4].removeprefix(T.FALSE)
    said(dev, got, capsys, why, T.NOT_BACK, lines=GO + LEAVE)


@pytest.mark.parametrize("line, sent", [(B, [B]), ("commit", [B, CMP, "commit"])])  # SX97 (2), (3)
def test_the_rollback_failed(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], line: str,
                             sent: list[str]) -> None:
    got = cut(dev, monkeypatch, at("_hands_off"), plan={line: [(0, LOST)]}, tests=[asks(dev)])
    assert ("the rollback may have gone in (1 of 1 lines in its draft)" in str(got[1])) is (line == "commit")
    said(dev, got, capsys, SM19, T.IN_DOUBT, lines=[*GO, *sent, *LEAVE])


@pytest.mark.parametrize("opened", [False, True])
@pytest.mark.parametrize("when", ["before", "after"])  # SX98, SX119, SX116
def test_the_rollbacks_commit_was_taken(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                        when: str, opened: bool) -> None:
    got = cut(dev, monkeypatch, at("_forget", 1, when), tests=[asks(dev)], opened=opened)
    assert got[1].rollback_went == (when == "after")
    said(dev, got, capsys, *((T.WAITS["SM16"][4], T.NOT_BACK2) if when == "before" else (SM18, BACK)), opened=opened,
         lines=[*GO, B, CMP, "commit", *LEAVE])


# --- the second look (5b-42 (d)) -----------------------------------------------------------------

def looked(dev: Dev, ip: str, left: float = 150) -> None:
    """An earlier change of this program is found once the lock is held; it waits `left` seconds more."""
    def then(command: str) -> None:
        if command == CX:
            w = change._Wait(1)
            w.end = dev.s + left
            change._WAITING[change._place(IP(ip))] = [w]
    dev.then = then


def sm7(ip: str, left: str = "3 minutes", clock: str = "09:02:30") -> str:
    return T.sm7(left, f"{clock} UTC+01:00", ip, sent="No configuration line was sent.")


@pytest.mark.parametrize("ip", ["192.0.2.1", "2001:db8::1"])
@pytest.mark.parametrize("place, tail", [("_fail", True), ("_fill", False), ("_leave", False)])  # SX99
def test_the_second_look(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], place: str,
                         tail: bool, ip: str) -> None:
    looked(dev, ip)
    e, r = cut(dev, monkeypatch, at(place), ip=ip)
    why = sm7(ip) + (f" {TAIL}" if tail else "")
    assert type(e) is KI and r.why == why and (r.state, r.timer, r.stopped) == (*NOT_MADE, "KeyboardInterrupt")
    assert capsys.readouterr().err == why + "\n"
    assert dev.lines == [*START[:4], EX] and dev.closed == 1
    dev.then = None
    assert "after 09:02:30 UTC+01:00. Nothing was sent." in T.good(dev, target=Device(name="edge1", ip=IP(ip),
                                                                                    platform="junos"))[1].why


@pytest.mark.parametrize("ip", ["192.0.2.1", "2001:db8::1"])
def test_the_second_look_is_read_once(dev: Dev, monkeypatch: pytest.MonkeyPatch, ip: str) -> None:  # SX99, the last
    """The entry runs out just behind the look: refused by the one number that was read."""
    looked(dev, ip, 1)
    real = change._waits

    def waits(where: IP) -> float:
        n = real(where)
        if n:
            dev.move(2)
        return n

    monkeypatch.setattr(change, "_waits", waits)
    e, r = cut(dev, monkeypatch, ip=ip)
    assert isinstance(e, ChangeError) and r.state == "not made" and "Try again in 1 second, after 09:00:0" in r.why
    assert A not in dev.lines


@pytest.mark.parametrize("ip", ["192.0.2.1", "2001:db8::1"])
def test_the_second_look_and_a_slow_leave(dev: Dev, monkeypatch: pytest.MonkeyPatch, ip: str) -> None:  # SX113
    looked(dev, ip)
    _, r = cut(dev, monkeypatch, at("_fail"), plan={EX: [(0, None), (240, None)]}, ip=ip)
    assert r.why == f"{sm7(ip)} {TAIL}" and dev.s == 1240


# --- nothing was committed -----------------------------------------------------------------------

@pytest.mark.parametrize("opened", [False, True])
@pytest.mark.parametrize("bad, place, why", [  # SX100, SX116
    ("syntax error.", "_fill", NOTHING_STOP),
    ("syntax error.", "_leave", f"The change on edge1 was not made: the device refused the line `{A}`. Nothing was applied"
     + EMPTIED),
    (LOST, "_fill", SM22 + HELD), (KI(), "_fill", SM22 + HELD), (KI(), "_leave", NOTHING_STOP)])
def test_an_apply_line(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], bad: Any, place: str,
                       why: str, opened: bool) -> None:
    got = cut(dev, monkeypatch, at(place), plan={A: [(0, bad)]}, opened=opened)
    said(dev, got, capsys, why, NOT_MADE, opened=opened, lines=[*START[:5], *LEAVE])


@pytest.mark.parametrize("replay", [False, True])
@pytest.mark.parametrize("opened, ip", WAYS)
@pytest.mark.parametrize("stop", [False, True], ids=["lost", "stopped"])
@pytest.mark.parametrize("line, foreign, last", [(CF, False, ""), (CMP, False, ""), (EX, False, ""), (CX, False, HELD),
                                                 (EX, True, OTHERS)])  # SX103, SX104
def test_the_draft_of_somebody_else_is_never_emptied(
        dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], line: str, foreign: bool, last: str,
        stop: bool, opened: bool, ip: str, replay: bool) -> None:
    if replay:
        monkeypatch.setenv("BOGO_REPLAY", "saved")
    plan: Any = {line: [(0, KI() if stop else LOST)]}
    if foreign:
        plan[CMP] = [(0, "+  x;")]
    got = cut(dev, monkeypatch, plan=plan, opened=opened, ip=ip)
    why = ("The change on edge1 was not made: " + ("the program was stopped (KeyboardInterrupt)" if stop else
                                                   "the session failed (lost)") + f". Nothing was applied.{last}")
    lines = [*START[:START.index(line) + 1], EX]
    if stop:
        said(dev, got, capsys, why, NOT_MADE, opened=opened, lines=lines, ip=ip)
    else:
        assert isinstance(got[0], ChangeError) and str(got[0]) == got[1].why == why and dev.lines == lines
        assert capsys.readouterr().err == "" and got[1].stopped == "" and not dev.inside
        following(dev, got[1], ip)


@pytest.mark.parametrize("line, answer, last", [  # SX105
    (CF, "error: permission denied", ""), (CX, "error: configuration database locked", HELD), (CMP, "+  x;", OTHERS)])
def test_a_refused_entry(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], line: str,
                         answer: str, last: str) -> None:
    got = cut(dev, monkeypatch, at("_fail"), plan={line: [(0, answer)]})
    said(dev, got, capsys, SM22 + last, NOT_MADE, lines=START[:{CF: 1, CX: 4, CMP: 3}[line]])


@pytest.mark.parametrize("place", ["_opened", "_waits"])  # SX106
def test_behind_the_second_entry(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                 place: str) -> None:
    got = cut(dev, monkeypatch, at(place, 2))
    said(dev, got, capsys, NOTHING_STOP.replace(EMPTIED, ".") + HELD, NOT_MADE, lines=[*START[:4], EX])


@pytest.mark.parametrize("opened", [False, True])  # SX110
def test_two_stops_at_the_second_entry(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                       opened: bool) -> None:
    got = cut(dev, monkeypatch, at("_nothing"), plan={CX: [(0, KI())]}, opened=opened)
    said(dev, got, capsys, SM22 + HELD, NOT_MADE, opened=opened, lines=[*START[:4], EX])


SILENT = TimeoutError("no answer")


@pytest.mark.parametrize("empty, emptied", [(SILENT, False), ("error: no", False), (None, True)])  # SX121
def test_whether_the_draft_was_emptied(dev: Dev, monkeypatch: pytest.MonkeyPatch, empty: Any, emptied: bool) -> None:
    plan = {A: [(0, SILENT)], "rollback 0": [(0, empty)], EX: [(0, None), (0, None if emptied else SILENT)]}
    e, r = cut(dev, monkeypatch, plan=plan, opened=True)
    assert isinstance(e, ChangeError) and dev.lines == [*START[:5], *LEAVE] and (r.state, r.timer) == NOT_MADE
    assert str(e) == r.why == ("The change on edge1 was not made: the session failed (no answer). Nothing was applied" +
                               (EMPTIED if emptied else "." + HELD))


# --- the ending was made: its sentence is said (5b-39 to 5b-41, 5b-46) -----------------------------------

SM6 = ({"commit": [(61, None)]}, [], {"verdict": True}, T.IN_DOUBT, T.SM6, [*GO, "commit", EX])
UNDONE = ({}, [], {}, BACK, T.FALSE + " The rollback lines were sent.", [*GO, B, CMP, "commit", EX])
ENDINGS: dict[str, Any] = {**T.WAITS, "SM6": SM6, "UNDONE": UNDONE}


def ended(dev: Dev, mp: pytest.MonkeyPatch, name: str, *stops: Stop, **kw: Any) -> Got:
    plan, wait, test, *_ = ENDINGS[name]
    dev.wait = list(wait)
    return cut(dev, mp, *stops, plan=plan, tests=[asks(dev, **test)], **kw)


SAID_FIRST = ["SM9", "SM14", "SM16"]  # a stop: their sentence is written before the last LEAVE


@pytest.mark.parametrize("name, opened", [(x, y) for x in ENDINGS for y in (False, True)
                                          if not (y and x in SAID_FIRST)])  # SX101
def test_a_stop_on_the_way_out(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str,
                               opened: bool) -> None:
    dev.ending = None if opened else KI()
    got = ended(dev, monkeypatch, name, *[at("_again")] * opened, opened=opened)
    *_, ending, why, lines = ENDINGS[name]
    said(dev, got, capsys, why, ending, opened=opened, lines=lines if lines[-2:] == LEAVE or not opened else None)


@pytest.mark.parametrize("name", SAID_FIRST)
def test_a_stop_in_the_last_leave_and_an_open_session(dev: Dev, monkeypatch: pytest.MonkeyPatch,  # SX101, a limit
                                                      capsys: pytest.CaptureFixture[str], name: str) -> None:
    """The last LEAVE is not tried a third time, and the open session of the program is not closed."""
    got = ended(dev, monkeypatch, name, at("_again"), opened=True)
    assert until(got[1].why) == ENDINGS[name][4] and capsys.readouterr().err.count("The change on") == 1
    assert (dev.closed, dev.lines) == (0, ENDINGS[name][5][:-2])


TEN = Duration(10, "min")


@pytest.mark.parametrize("place", ["_again", "_left_now"])
@pytest.mark.parametrize("name", SAID_FIRST)  # SX102
def test_the_time_after_a_stop_in_the_last_leave(dev: Dev, monkeypatch: pytest.MonkeyPatch,
                                                 capsys: pytest.CaptureFixture[str], name: str, place: str) -> None:
    plan, _, test, *_ = ENDINGS[name]
    got = cut(dev, monkeypatch, at(place), plan={**plan, "rollback 0": [(20, None)]}, tests=[asks(dev, 25, **test)],
              revert=TEN)
    err, r = capsys.readouterr().err, got[1]
    assert dev.closed == 1 and err.count("The change on") == 1
    shown, last = (SHOWN.search(x) for x in (err, r.why))
    assert shown and last and shown[1] <= last[1]
    assert change._waits(IP("192.0.2.1")) == 720
    following(dev, r)


@pytest.mark.parametrize("place, why", [("_lost", SM19), ("_leave", T.MAY.format("the session failed", "lost"))])
def test_the_time_after_a_slow_leave(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                     place: str, why: str) -> None:  # SX102, the last
    plan = {CC: [(0, LOST)], "rollback 0": [(120, SILENT)], EX: [(0, None), (120, SILENT)]}
    dev.slow_close = 5
    got = cut(dev, monkeypatch, at(place), plan=plan)
    dev.slow_close = 0
    assert dev.s == 1245 and "until 09:07:05 UTC+01:00" in got[1].why  # LEAVE and the close, then the whole 180 s
    dev.inside = False  # the two lines got no answer
    said(dev, got, capsys, why, T.IN_DOUBT)


@pytest.mark.parametrize("name", ["SM1a", "SM12", "SMA1"])  # SX111
def test_a_stop_at_the_start_of_leave(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                      name: str) -> None:
    got = ended(dev, monkeypatch, name, at("_leave"))
    said(dev, got, capsys, ENDINGS[name][4], ENDINGS[name][3], lines=ENDINGS[name][5])


@pytest.mark.parametrize("place", ["line", "behind", "close"])  # SX112
def test_a_stop_after_done(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], place: str) -> None:
    dev.ending = KI() if place == "close" else None
    e, r = cut(dev, monkeypatch, *[at("_left_now")] * (place == "behind"),
               plan={EX: [(0, None), (0, KI())]} if place == "line" else {})
    assert type(e) is KI and (r.state, r.timer, r.stopped, r.why) == ("done", "confirmed", "KeyboardInterrupt", MADE_CUT)
    assert "The change on" not in capsys.readouterr().err and dev.closed == 1
    T.made(dev, T.good(dev))


@pytest.mark.parametrize("place", ["_lost", "_leave", CC, "commit"])  # SX117
def test_the_first_stop_is_named(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                 place: str) -> None:
    second = at(place, stop=SystemExit)
    dev.wait = [(0, None)]
    if place == "_lost":
        got = cut(dev, monkeypatch, second, plan={CC: [(0, KI())]})
        why, ending = SM19.replace("KeyboardInterrupt", "SystemExit"), T.IN_DOUBT
    elif place == "_leave":
        got = cut(dev, monkeypatch, second, plan={V: [(0, KI())], B: [(0, "syntax error.")]})
        why, ending = T.STOPPED + SM12.removeprefix(T.FALSE), T.NOT_BACK
    else:  # the first stop finds an ending under way, in the block or behind it, the second cuts the last LEAVE
        got = cut(dev, monkeypatch, at("_hands_off"), plan={
            place: [(0, LOST if place == CC else "error: no")], "rollback 0": [(0, SystemExit())]})
        why, ending = SM19.replace("KeyboardInterrupt", "SystemExit"), T.IN_DOUBT
        dev.inside = False  # not tried a third time; the session was closed
    said(dev, got, capsys, why, ending, SystemExit)


@pytest.mark.parametrize("place", [B, "commit", "confirming", "wait"])  # SX117, 5b-38
def test_the_first_stop_is_named_when_its_sentence_is_cut(dev: Dev, monkeypatch: pytest.MonkeyPatch,
                                                          capsys: pytest.CaptureFixture[str], place: str) -> None:
    """The second stop comes while the sentence for the first one is made."""
    plan: Any = {B: {B: [(0, KI())]}, "wait": {V: [(10, SILENT)]}}.get(place, {"commit": [(0, KI())]})
    dev.wait = [(1, KI())] if place == "wait" else []
    tests = [asks(dev, verdict=place in ("confirming", "wait"), hide=place == "wait")]
    got = cut(dev, monkeypatch, at("_hands_off", stop=SystemExit), plan=plan, tests=tests)
    dev.wait = []
    said(dev, got, capsys, (SM20 if place == "confirming" else SM19).replace("KeyboardInterrupt", "SystemExit"),
         T.IN_DOUBT, SystemExit)


def test_the_first_stop_is_named_after_the_rollbacks_commit(  # SX117, P9
        dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    got = cut(dev, monkeypatch, at("_again", stop=SystemExit), plan={"commit": [(0, KI())]}, tests=[asks(dev)])
    dev.inside = False
    said(dev, got, capsys, T.WAITS["SM16"][4], T.NOT_BACK2, SystemExit, lines=[*GO, B, CMP, "commit"])


# --- an ending is set whole or not at all (5b-45) ---------------------------------------------------------

SETS: dict[str, Any] = {"SM5": ENDINGS["SM5"], "SM12": ENDINGS["SM12"], "UNDONE": UNDONE,
                        "done": ({}, [], {"verdict": True}, ("done", "confirmed"), "", [])}


SETTER = Change._set.__code__


class Shot:
    """A stop at the nth line that runs inside the setter of the result."""

    def __init__(self, nth: int) -> None:
        self.nth, self.n = nth, 0

    def __call__(self, frame: Any, event: str, arg: object) -> Any:
        return self.line if frame.f_code is SETTER else None

    def line(self, frame: Any, event: str, arg: object) -> Any:
        if event == "line":
            self.n += 1
            if self.n == self.nth:
                sys.settrace(None)
                raise KI
        return self.line


@pytest.mark.parametrize("name", list(SETS))  # SX107
def test_a_stop_inside_the_setter(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                  name: str) -> None:
    ENDINGS.setdefault("done", SETS["done"])
    nth, tried = 0, 0
    while True:
        nth += 1
        dev.again()
        dev.closed, dev.inside = 0, False
        shot, old = Shot(nth), sys.gettrace()
        sys.settrace(shot)
        try:
            e, r = ended(dev, monkeypatch, name)
        except KI:  # before the block, where no change stands yet
            continue
        finally:
            sys.settrace(old)
        err = capsys.readouterr().err
        if shot.n < nth:
            break
        if CF not in dev.lines:
            continue
        tried += 1
        assert type(e) is KI and r.stopped == "KeyboardInterrupt", nth
        assert r.state not in ("new", "applied"), nth
        assert r.why, nth
        assert err.count("The change on") == (r.state != "done"), nth
        waits = change._waits(IP("192.0.2.1")) > 0
        assert not (waits and r.timer in ("none", "confirmed")), (nth, r.state, r.timer)
        assert waits or "until" not in r.why, nth
    assert tried > 40


@pytest.mark.parametrize("nth", range(1, 12))
def test_a_stop_inside_the_setter_over_netconf(nclab: Any, nth: int) -> None:  # SX107  # noqa: F811
    """K5: the entry stays, so no state of an ending may come with an empty `why` or the timer `none`."""
    real, seen = Change._set, []

    def _set(self: Change, **values: Any) -> None:
        if values.get("state") == "not confirmed" and not seen:
            seen.append(1)
            shot = Shot(nth)
            sys.settrace(shot)
            try:
                return real(self, **values)
            finally:
                sys.settrace(None)
        real(self, **values)

    nclab.env.mp.setattr(Change, "_set", _set)
    end, _ = end_in(nclab, "K5")
    assert seen and isinstance(end.error, KI) and end.err.count("The change on R1") == 1
    assert (end.res.state, end.res.timer) in (("not confirmed", "runs"), ("in doubt", "unsure"))
    assert end.res.why and end.res.why in end.err


def test_an_error_that_leaves_an_ending_over_netconf(nclab: Any) -> None:  # SX118  # noqa: F811
    """An ordinary error of an ending already made is raised, and nothing is written."""
    end, _ = end_in(nclab, "K5")
    assert isinstance(end.error, ChangeError) and str(end.error) == end.res.why
    assert "The change on" not in end.err


# --- the answer to the confirming commit is not clear (5b-47) -------------------------------------------

@pytest.mark.parametrize("answer", ["", "what"])  # SX108
def test_a_stop_after_an_unclear_confirm(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                         answer: str) -> None:
    got = cut(dev, monkeypatch, at("_fail"), plan={"commit": [(0, answer)]})
    said(dev, got, capsys, SM20, T.IN_DOUBT, lines=[*GO, "commit", *LEAVE])


@pytest.mark.parametrize("ip", ["192.0.2.1", "2001:db8::1"])
@pytest.mark.parametrize("answer, why, ending", [  # SX120
    ("", UNCLEAR.format("an empty answer"), T.IN_DOUBT), ("what", UNCLEAR.format("what"), T.IN_DOUBT),
    ("what\n\n  now", UNCLEAR.format("what / now"), T.IN_DOUBT),
    ("error: no", T.WAITS["SM11"][4], T.NOT_CONFIRMED)])
def test_an_unclear_confirm(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], answer: str,
                            why: str, ending: tuple[str, str], ip: str) -> None:
    e, r = cut(dev, monkeypatch, plan={"commit": [(0, answer)]}, ip=ip)
    assert isinstance(e, ChangeError) and until(r.why) == why and (r.state, r.timer) == ending and not r.rolled_back
    assert dev.lines == [*GO, "commit", EX] and "The change on" not in capsys.readouterr().err
    following(dev, r, ip)


# --- a block with no verify section, and what comes before the draft part (5b-43) -------------------------

@pytest.mark.parametrize("plan, place, why, ending", [  # SX109 (2) to (4)
    ({CC: [(0, LOST)]}, "_lost", SM19, T.IN_DOUBT), ({A: [(0, "syntax error.")]}, "_nothing", NOTHING_STOP, NOT_MADE),
    ({"commit": [(0, "error: no")]}, "_leave", T.WAITS["SM11"][4], T.NOT_CONFIRMED)])
def test_no_verify_section(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], plan: Any,
                           place: str, why: str, ending: tuple[str, str]) -> None:
    said(dev, cut(dev, monkeypatch, at(place), plan=plan, verify=False), capsys, why, ending)


def quiet(got: Got, capsys: pytest.CaptureFixture[str], why: str) -> None:
    e, r = got
    assert type(e) is KI and (r.state, r.timer, r.stopped, r.why) == (*NOT_MADE, "KeyboardInterrupt", why)
    assert "The change on" not in capsys.readouterr().err


@pytest.mark.parametrize("verify", [True, False])
def test_a_stop_before_the_draft_part(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                      verify: bool) -> None:
    quiet(cut(dev, monkeypatch, at("_save"), verify=verify), capsys, BEFORE)  # SX109 (1)
    assert (dev.lines, dev.closed) == ([], 1)
    dev.backup = KI()  # SX114
    first = "The change on edge1 was not made: the program was stopped (KeyboardInterrupt) "
    quiet(cut(dev, monkeypatch, verify=verify), capsys, first + "during the backup read. Nothing was sent.")
    monkeypatch.setattr(device, "ssh", stopped(device.ssh, 1, "before", KI))
    quiet(cut(dev, monkeypatch, verify=verify), capsys, first + "while the session was opened. Nothing was sent.")
    assert dev.lines == []


@pytest.mark.parametrize("verify", [True, False])  # SX115
def test_a_stop_in_a_dry_run(dev: Dev, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                             verify: bool) -> None:
    monkeypatch.setenv("BOGO_DRY", "1")
    quiet(cut(dev, monkeypatch, at("_timer_lines"), verify=verify), capsys, BEFORE)
    assert (dev.opened, dev.lines) == (0, [])
