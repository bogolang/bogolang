"""Independent tests of step 5c2 (DESIGN.md 91.22, subsection 20): a stop while a Junos change over SSH ends.

Written from the contract before the code existed. The false device, the clocks and the older words are those of
`test_junos_rollback_5b_independent.py` and `test_junos_rollback_5b_memory_independent.py`. No socket, no device, no real
wait. A stop is placed from outside: by an answer of the false device, by the close, or at the call of a function that the
contract names. No line number is used. The numbers in the test names are those of the contract.
"""
from __future__ import annotations

import builtins
import datetime as dt
import re
import sys
from collections.abc import Callable
from pathlib import Path
from types import FrameType
from typing import Any

import pytest

from bogolang import change, device
from bogolang.change import ChangeError
from bogolang.device import Device, Session
from bogolang import netconf as N
from bogolang.net import IP

from test_junos_rollback_5b_independent import (  # noqa: F401  (the fixtures too)
    A, B, BEFORE_V, CMP, D, FALSE_T, GO, KEY, LEAVE, MIN, MIN10, NTP, OUT, ROLL0, SM9, SM10, SM11, STOPPED, V, Check,
    Clocks, Dev, Do, End, Read, Run, clocks, dev, done, forget, lost, reads, replay, roll_stopped, run, save_ntp, sm1a, sm5,
    sm6, sm12, sma1, sm4, timer4, told, undone, until)
from test_junos_rollback_5b_memory_independent import SM16, again, edge, is_made, is_refused, sm7, sm8, until_of
from test_netconf_4c_independent import saved
from test_netconf_change_independent import J1
from test_netconf_change_memory_independent import SAVED

KI = KeyboardInterrupt

# --- the private names, one place each. The contract gives every one of them ----------------------------

LOST, HANDS_OFF, FAIL, FILL, LEAVES = "_lost", "_hands_off", "_fail", "_fill", "_leave"
RAN_OUT, CATCH_UP, OPENED, NOTHING, SETTER = "_ran_out", "_catch_up", "_opened", "_nothing", "_set"
NETCONF_DONE, FORGET, REMEMBER, WAITS, LOCK = "_done", "_forget", "_remember", "_waits", "_WAITING_LOCK"
SSH_CHANGE, NETCONF_CHANGE = "_JunosChange", "_NetconfChange"

# --- the words of 20.5 ----------------------------------------------------------------------------------

EXCL = "configure exclusive"
FIRST_LOOK = ["configure", CMP, *OUT]
TO_LINE = [*FIRST_LOOK, EXCL, A]
BY_STOP = f"the program was stopped ({KEY}) while Bogolang ended the change"
HELD = " If the device still holds the draft and the lock, it frees them when it ends the session."
OTHERS = " The device holds changes that were not committed. They are somebody else's work and were left as they are."
SM18 = f"The change on edge1 failed. The rollback lines were sent. T{BY_STOP[1:]}."
SM21 = (f"The change on edge1 may be confirmed: the device took the confirming commit, but {BY_STOP}. The device's own timer"
        " of 1 minute(s) may have ended first. Check the device.")
SM20 = f"The change on edge1 may be confirmed: {BY_STOP}. The device may have made the commit. {timer4()}"
SM22 = f"The change on edge1 was not made: {BY_STOP}. Nothing was applied."
NOTHING_STOP = f"The change on edge1 was not made: {STOPPED}. Nothing was applied: the draft was emptied."
UNMADE = f"The change on edge1 was not made: {STOPPED} before anything was sent."
OPEN_STOP = f"The change on edge1 was not made: {STOPPED} while the session was opened. Nothing was sent."
READ_STOP = f"The change on edge1 was not made: {STOPPED} during the backup read. Nothing was sent."
J1S = "The change on edge1 was made and confirmed. The program was stopped (KeyboardInterrupt) while Bogolang left" \
      " configuration mode."
NO_LINE = "No configuration line was sent."
MAY_HAVE = "the rollback may have gone in (1 of 1 lines in its draft)"


def sm19(n: int = 1) -> str:
    return (f"The change on edge1 is not confirmed: {BY_STOP}. The device may hold the change. If it does, its own timer of {n}"
            " minute(s) takes the change back by itself. The change may still be active until then: commit nothing on this"
            f" device until {until(n)}. Check the device.")


def sm24(why: str, last: str = "") -> str:
    return f"The change on edge1 was not made: {why}. Nothing was applied.{last}"


def sm25(answer: str) -> str:
    return ("The change on edge1 may be confirmed: the answer was not clear while the confirming `commit` was sent"
            f" ({answer}). The device may have made the commit. {timer4()}")


BY_SECOND = sm19().replace(KEY, "SystemExit")  # STOP is the one that cut the ending, `stopped` the first (as SX45)


def ten(text: str) -> str:
    """The same sentence for a timer of 10 minutes."""
    return text.replace("1 minute(s)", "10 minute(s)").replace(until(1), until(10))


# --- where a stop is placed -----------------------------------------------------------------------------

class Arm:
    """A stop waits until the ending under test has begun: `on` is set by an answer of the device or by a verify line."""

    def __init__(self, on: bool = False) -> None:
        self.on = on
        self.hits = 0

    def __call__(self) -> None:
        self.on = True

    def fire(self) -> bool:
        if not self.on:
            return False
        self.on = False
        self.hits += 1
        return True


def stop_at(mp: pytest.MonkeyPatch, name: str, arm: Arm, what: type[BaseException] = KI, behind: bool = False,
            where: Any = None) -> None:
    """A stop at the first call of `name` after the arm is on, before its first step or just behind it."""
    at = getattr(change, SSH_CHANGE) if where is None else where
    real = getattr(at, name)

    def f(*a: Any, **k: Any) -> Any:
        if not behind and arm.fire():
            raise what
        got = real(*a, **k)
        if behind and arm.fire():
            raise what
        return got

    mp.setattr(at, name, f)


def in_leave(mp: pytest.MonkeyPatch, call: int, arm: Arm) -> Callable[[Callable[[], End]], End]:
    """A stop at the first call made inside LEAVE number `call` of a change (1 is the first). Python's own trace finds it."""
    seen = [0]
    real = getattr(getattr(change, SSH_CHANGE), LEAVES)

    def f(*a: Any, **k: Any) -> Any:
        seen[0] += 1
        return real(*a, **k)

    mp.setattr(getattr(change, SSH_CHANGE), LEAVES, f)

    def trace(frame: FrameType, event: str, arg: Any) -> None:
        back = frame.f_back
        if event == "call" and back is not None and back.f_code is real.__code__ and seen[0] == call and arm.fire():
            raise KI

    return lambda go: traced(trace, go)


def traced(trace: Any, go: Callable[[], End]) -> End:
    was = sys.gettrace()
    sys.settrace(trace)
    try:
        return go()
    finally:
        sys.settrace(was)


def raiser(what: type[BaseException] = KI) -> Callable[..., Any]:
    def f(*a: Any, **k: Any) -> Any:
        raise what
    return f


def then(dev: Dev, arm: Arm, answer: bool, s: float = 0) -> Check:
    """A verify line that is true or false, and arms the stop when it is over."""
    inner = reads(dev, s, answer=answer)

    def test(show: Read) -> bool:
        got = inner(show)
        arm()
        return got
    return test


# --- what is looked at ----------------------------------------------------------------------------------

BOTH = pytest.mark.parametrize("ip", ["192.0.2.1", "2001:db8::1"], ids=["v4", "v6"])
KINDS = pytest.mark.parametrize("kind", ["device", "session"])
WAYS = pytest.mark.parametrize("kind", ["device", "session", "replay"])
Go = Callable[..., End]


@pytest.fixture
def wired(dev: Dev, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Turns `--replay` on. The transport is Bogolang's own; each line passes the false device first, which notes it,
    moves the clocks and raises what the test asks for."""
    def on() -> None:
        save_ntp(request.getfixturevalue("replay"))
        step = device._Replay.step

        def both(self: Any, command: str) -> str:
            dev.step(command)
            return step(self, command)

        monkeypatch.setattr(device._Replay, "step", both)
        monkeypatch.setattr(device._Replay, "close", lambda self: dev.close())
    return on


@pytest.fixture
def go(dev: Dev, run: Run, wired: Callable[[], None]) -> Go:
    """One change on a `Device`, on an open session, or under `--replay`. What every case of 20.6 has is looked at here:
    the session, configuration mode, and no line of the change after the stop."""
    def change_(check: Any = None, kind: str = "device", ip: str = "192.0.2.1", arm: Arm | None = None,
                around: Callable[[Callable[[], End]], End] | None = None, clean: bool = True, **k: Any) -> End:
        target: Device | Session = edge(ip)
        if kind == "replay":
            wired()
        elif kind == "session":
            target = dev.ssh(edge(ip))
        dev.closed = 0

        def work() -> End:
            return run(check, target=target, **k)

        end = around(work) if around else work()
        dev.clocks.answered = dev.clocks.steady  # 5b-40: the time starts again after LEAVE and the close
        assert arm is None or arm.hits == 1, f"the stop was never placed: {dev.sent}"
        assert dev.closed == (0 if kind == "session" else 1)
        assert not clean or not inside(dev.sent), dev.sent
        assert "before anything was sent" not in end.err + end.res.why
        return end
    return change_


def inside(sent: list[str]) -> bool:
    """Does the session stand in configuration mode after these lines? A lost entry counts as an entry."""
    mode = False
    for x in sent:
        mode = x.startswith("configure") or (mode and x != OUT[0])
    return mode


def ends_with_leave(sent: list[str], before: list[str]) -> None:
    """These lines, then LEAVE once. After a `commit` that was answered the draft is clean: both forms pass (reading 1)."""
    assert sent[:len(before)] == before
    assert sent[len(before):] in ([OUT, LEAVE] if before[-1] == "commit" else [LEAVE]), sent


def doubt(end: End, message: str, stop: str = KEY, out: str | None = None) -> None:
    told(end, message, "in doubt", "unsure", stop, out)


def not_made(end: End, message: str, stop: str = KEY, refused: str = "") -> None:
    r, message = end.res, end.words(message)
    assert r.why == message
    if stop:
        assert isinstance(end.error, KI)
        assert end.err.count(message) == 1 and end.err.count("The change on edge1") == 1, end.err
    else:
        assert isinstance(end.error, ChangeError) and str(end.error) == message
        assert "The change on edge1" not in end.err
    assert (r.state, r.timer, r.rolled_back, r.done, r.stopped, r.refused) == ("not made", "none", False, False, stop, refused)
    assert r.applied == []


def held_back(first: End, dev: Dev, run: Run, ip: str = "192.0.2.1", n: int = 1) -> None:
    """The next change is refused with the same UNTIL, to the last second of it, and then it is made."""
    target = edge(ip)
    said = is_refused(again(dev, run, target), dev, n, address=(ip,))
    assert until_of(said) == until_of(first.res.why)
    dev.clocks.move(n * 60 + 119)
    is_refused(again(dev, run, target), dev, n, in_="1 second", address=(ip,))
    dev.clocks.move(1)
    is_made(again(dev, run, target), dev)


def let_in(dev: Dev, run: Run, ip: str = "192.0.2.1") -> None:
    assert getattr(change, WAITS)(IP(ip)) == 0
    is_made(again(dev, run, edge(ip)), dev)


# --- commit confirmed (SX92, SX93) ----------------------------------------------------------------------

@BOTH
@WAYS
@pytest.mark.parametrize("at", [LOST, HANDS_OFF])
@pytest.mark.parametrize("first", ["lost", "stopped"])
def test_sx92_commit_confirmed_got_no_answer(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, ip: str, kind: str,
                                             at: str, first: str) -> None:
    arm = Arm()
    dev.plan = {"CC": [Do(ans=lost() if first == "lost" else KI(), after=arm)], "OUT": [Do(7)]}
    stop_at(monkeypatch, at, arm)
    end = go(reads(dev, answer=True), kind, ip, arm)
    doubt(end, sm19())
    assert dev.sent == BEFORE_V + LEAVE
    held_back(end, dev, run, ip)


@pytest.mark.parametrize("at", [HANDS_OFF, LEAVES])
def test_sx93_commit_confirmed_got_an_unclear_answer(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch,
                                                     at: str) -> None:
    arm = Arm()
    dev.plan = {"CC": [Do(ans="what", after=arm)], "OUT": [Do(7)]}
    stop_at(monkeypatch, at, arm)
    end = go(reads(dev, answer=True), arm=arm)
    doubt(end, sm19() if at == HANDS_OFF else sm8("the answer was not clear", "what"))
    assert "Nothing was applied" not in end.err
    assert dev.sent == BEFORE_V + LEAVE
    held_back(end, dev, run)


# --- the confirming commit (SX94 to SX96, SX108, SX119, SX120) ------------------------------------------

@pytest.mark.parametrize(("at", "s"), [(RAN_OUT, 0), (HANDS_OFF, 31)], ids=["in time", "late"])
def test_sx94_before_the_confirming_commit(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, at: str,
                                           s: int) -> None:
    arm = Arm()
    stop_at(monkeypatch, at, arm)
    end = go(then(dev, arm, True, s), arm=arm)
    doubt(end, sm19())
    assert end.res.applied == [A]
    ends_with_leave(dev.sent, GO)
    held_back(end, dev, run)


@pytest.mark.parametrize("at", [HANDS_OFF, FAIL])
@pytest.mark.parametrize(("answer", "message"), [("lost", SM20), ("stop", SM20), ("error: no", sm19()), ("", SM20),
                                                 ("what", SM20)], ids=["lost", "stopped", "refused", "empty", "unknown"])
def test_sx95_sx108_the_sentence_of_the_confirming_commit(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch,
                                                          at: str, answer: str, message: str) -> None:
    arm = Arm()
    dev.plan = {"commit": [Do(ans={"lost": lost(), "stop": KI()}.get(answer, answer), after=arm)]}
    stop_at(monkeypatch, at, arm)
    end = go(reads(dev, answer=True), arm=arm)
    doubt(end, message)
    ends_with_leave(dev.sent, [*GO, "commit"])
    held_back(end, dev, run)


def test_sx96_a_stop_before_the_entry_goes_out(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch) -> None:
    arm = Arm()
    dev.plan = {"commit": [Do(after=arm)]}
    stop_at(monkeypatch, FORGET, arm, where=change)
    end = go(reads(dev, answer=True), arm=arm)
    doubt(end, SM9)
    held_back(end, dev, run)


@KINDS
@pytest.mark.parametrize("s", [0, 61], ids=["in time", "late"])
def test_sx96_sx119_a_stop_behind_the_entry_that_went_out(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch,
                                                          kind: str, s: int) -> None:
    arm = Arm()
    dev.plan = {"commit": [Do(s, after=arm)]}
    stop_at(monkeypatch, FORGET, arm, behind=True, where=change)
    end = go(reads(dev, answer=True), kind, arm=arm)
    doubt(end, SM21)
    ends_with_leave(dev.sent, [*GO, "commit"])
    let_in(dev, run)


class Door:
    """The lock of the table, with a stop on the way out of it."""

    def __init__(self, lock: Any, arm: Arm) -> None:
        self.lock, self.arm = lock, arm

    def __enter__(self) -> Any:
        return self.lock.__enter__()

    def __exit__(self, *a: Any) -> None:
        self.lock.__exit__(*a)
        if self.arm.fire():
            raise KI


@pytest.mark.parametrize("which", ["confirm", "confirm late", "rollback"])
def test_sx119_a_stop_on_the_way_out_of_the_lock(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch,
                                                 which: str) -> None:
    arm = Arm()
    dev.plan = {"commit": [Do(61 if which == "confirm late" else 0, after=arm)]}
    monkeypatch.setattr(change, LOCK, Door(getattr(change, LOCK), arm))
    end = go(reads(dev, answer=which != "rollback"), arm=arm)
    if which == "rollback":
        told(end, SM18, "rolled back", "confirmed", KEY, rolled_back=True)
    else:
        doubt(end, SM21)
    assert not re.search(r"until \d", end.err)
    let_in(dev, run)


@BOTH
@KINDS
@pytest.mark.parametrize(("answer", "said"), [("", "an empty answer"), ("what", "what"), ("what\nnow", "what / now")])
def test_sx120_an_unclear_answer_to_the_confirming_commit(dev: Dev, run: Run, go: Go, ip: str, kind: str, answer: str,
                                                          said: str) -> None:
    dev.plan = {"commit": [Do(ans=answer)], "OUT": [Do(7)]}
    end = go(reads(dev, answer=True), kind, ip)
    doubt(end, sm25(said), "")
    assert dev.sent == [*GO, "commit", *OUT]
    held_back(end, dev, run, ip)


@BOTH
@pytest.mark.parametrize("answer", ["error: no", "syntax error."])
def test_sx120_a_refusal_keeps_its_words(dev: Dev, run: Run, go: Go, ip: str, answer: str) -> None:
    dev.plan = {"commit": [Do(ans=answer)]}
    end = go(reads(dev, answer=True), ip=ip)
    told(end, SM11, "not confirmed", "runs")
    assert dev.sent == [*GO, "commit", *OUT]
    held_back(end, dev, run, ip)


# --- the rollback (SX97, SX98) --------------------------------------------------------------------------

def test_sx97_1_a_second_stop_as_the_rollback_starts(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch) -> None:
    arm = Arm()

    def stopped(show: Read) -> bool:
        arm()
        raise KI

    stop_at(monkeypatch, CATCH_UP, arm)
    end = go(stopped, arm=arm)
    told(end, roll_stopped(STOPPED), "not rolled back", "runs", KEY)
    ends_with_leave(dev.sent, BEFORE_V)
    held_back(end, dev, run)


@KINDS
@pytest.mark.parametrize(("line", "sent"), [(B, [*GO, B]), ("commit", [*GO, B, CMP, "commit"])], ids=["line", "commit"])
def test_sx97_the_rollback_failed(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, kind: str, line: str,
                                  sent: list[str]) -> None:
    arm = Arm()
    dev.plan = {line: [Do(ans=lost(), after=arm)]}
    stop_at(monkeypatch, HANDS_OFF, arm)
    end = go(reads(dev), kind, arm=arm)
    doubt(end, sm19())
    ends_with_leave(dev.sent, sent)
    assert str(end.res).endswith(MAY_HAVE) is (line == "commit"), str(end.res)
    held_back(end, dev, run)


def test_sx98_a_stop_before_the_entry_goes_out(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch) -> None:
    arm = Arm()
    dev.plan = {"commit": [Do(after=arm)]}
    stop_at(monkeypatch, FORGET, arm, where=change)
    end = go(reads(dev), arm=arm)
    told(end, SM16, "not rolled back", "unsure", KEY)
    held_back(end, dev, run)


@KINDS
@pytest.mark.parametrize(("name", "behind"), [(FORGET, True), (FAIL, False)])
def test_sx98_sx116_the_rollback_went_in(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, kind: str, name: str,
                                         behind: bool) -> None:
    arm = Arm()
    dev.plan = {"commit": [Do(after=arm)]}
    stop_at(monkeypatch, name, arm, behind=behind, where=change if name == FORGET else None)
    end = go(reads(dev), kind, arm=arm)
    told(end, SM18, "rolled back", "confirmed", KEY, rolled_back=True)
    ends_with_leave(dev.sent, [*GO, B, CMP, "commit"])
    let_in(dev, run)


# --- the second look finds an earlier change (SX99, SX113) ----------------------------------------------

def earlier(dev: Dev, ip: str) -> tuple[Do, list[str]]:
    """Another change on this device fails during the backup read. The list gets UNTIL of that moment."""
    said: list[str] = []

    def meanwhile() -> None:
        getattr(change, REMEMBER)(IP(ip), change._Wait(1))
        dev.clocks.answered = dev.clocks.steady
        said.append(dev.clocks.until(1))
    return Do(after=meanwhile), said


def looked(ip: str, said: list[str], stop: bool) -> str:
    """SM23, or SM7 as it was noted at the look."""
    return sm7("3 minutes", address=ip, sent=NO_LINE + (f" T{BY_STOP[1:]}." if stop else "")).replace(until(1), said[0])


@BOTH
@KINDS
@pytest.mark.parametrize("at", [FAIL, FILL, LEAVES])
def test_sx99_a_stop_as_the_earlier_change_is_told(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, ip: str,
                                                   kind: str, at: str) -> None:
    arm = Arm()
    backup, said = earlier(dev, ip)
    dev.plan = {"backup": [backup], EXCL: [Do(after=arm)]}
    stop_at(monkeypatch, at, arm)
    end = go(reads(dev, answer=True), kind, ip, arm)
    not_made(end, looked(ip, said, at == FAIL))
    assert dev.sent == [*FIRST_LOOK, EXCL, *OUT]
    refused = is_refused(again(dev, run, edge(ip)), dev, address=(ip,))
    assert until_of(refused) == said[0]


@BOTH
@pytest.mark.parametrize("stop", [False, True], ids=["no stop", "stop"])
def test_sx99_the_earlier_change_ends_behind_the_look(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, ip: str,
                                                      stop: bool) -> None:
    """The entry runs out before anybody reads the table a second time: a second reading finds nothing."""
    arm, real = Arm(), getattr(change, WAITS)
    found: list[float] = []

    def waits(at: IP) -> float:
        if len(found) == 1:
            dev.clocks.move(180)
        left = float(real(at))
        if left or found:
            found.append(left)
        return left

    backup, said = earlier(dev, ip)
    dev.plan = {"backup": [backup]}
    if stop:
        dev.plan[EXCL] = [Do(after=arm)]
        stop_at(monkeypatch, FAIL, arm)
    monkeypatch.setattr(change, WAITS, waits)
    end = go(reads(dev, answer=True), ip=ip)
    assert found[0] == 180
    if end.res.done:
        done(end)
        assert dev.sent == [*GO, "commit", *OUT]
    else:
        not_made(end, looked(ip, said, stop), KEY if stop else "")
        assert dev.sent == [*FIRST_LOOK, EXCL, *OUT]
    let_in(dev, run, ip)


@BOTH
def test_sx113_the_words_are_those_of_the_look(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, ip: str) -> None:
    arm = Arm()
    backup, said = earlier(dev, ip)
    dev.plan = {"backup": [backup], EXCL: [Do(after=arm)], OUT[0]: [Do(), Do(240)]}
    stop_at(monkeypatch, FAIL, arm)
    end = go(reads(dev, answer=True), ip=ip, arm=arm)
    not_made(end, looked(ip, said, True))
    let_in(dev, run, ip)


# --- a line of the change (SX100, SX121) ----------------------------------------------------------------

@KINDS
@pytest.mark.parametrize(("answer", "at", "message"), [
    ("refused", FILL, NOTHING_STOP),
    ("refused", LEAVES, f"The change on edge1 was not made: the device refused the line `{A}`. Nothing was applied: the draft"
                        " was emptied."),
    ("lost", FILL, SM22 + HELD), ("stopped", FILL, SM22 + HELD), ("stopped", LEAVES, NOTHING_STOP)],
    ids=["1", "2", "3", "4", "5"])
def test_sx100_an_own_line(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, kind: str, answer: str, at: str,
                           message: str) -> None:
    arm = Arm()
    answers: dict[str, str | BaseException] = {"refused": "syntax error.", "lost": lost(), "stopped": KI()}
    dev.plan = {A: [Do(ans=answers[answer], after=arm)]}
    stop_at(monkeypatch, at, arm)
    end = go(reads(dev, answer=True), kind, arm=arm)
    not_made(end, message, refused=A if answer == "refused" else "")
    assert dev.sent == TO_LINE + LEAVE
    let_in(dev, run)


@pytest.mark.parametrize("stop", [False, True], ids=["lost", "stopped"])
@pytest.mark.parametrize("roll", ["lost", "refused", "answered"])
def test_sx121_is_the_draft_emptied(dev: Dev, go: Go, stop: bool, roll: str) -> None:
    silent = [Do(120, ans=TimeoutError("no answer"))]
    dev.plan = {A: [Do(ans=KI())] if stop else list(silent), ROLL0: list(silent), OUT[0]: [Do(), *silent]}
    if roll != "lost":
        dev.plan[ROLL0] = [Do(ans="error: no" if roll == "refused" else None)]
        dev.plan.pop(OUT[0])
    end = go(reads(dev, answer=True), "session")
    why = STOPPED if stop else "the session failed (no answer)"
    if roll == "answered":
        not_made(end, sm24(why)[:-1] + ": the draft was emptied.", KEY if stop else "")
    elif not stop:
        not_made(end, sm24(why, HELD), "")
    else:  # reading 2: the line on the screen can be out before the answer of `rollback 0`
        assert isinstance(end.error, KI) and end.err.count("The change on edge1") == 1
        assert (end.res.state, end.res.timer, end.res.stopped, end.res.why) == ("not made", "none", KEY, sm24(why, HELD))
    assert dev.sent == TO_LINE + LEAVE


# --- before the first own line (SX103 to SX106, SX110) --------------------------------------------------

@BOTH
@WAYS
@pytest.mark.parametrize("stop", [False, True], ids=["lost", "stopped"])
@pytest.mark.parametrize(("line", "sent", "last"), [
    ("configure", ["configure"], ""), (CMP, ["configure", CMP], ""), (OUT[0], FIRST_LOOK, ""), (EXCL, [*FIRST_LOOK, EXCL], HELD)],
    ids=["configure", "compare", "exit", "exclusive"])
def test_sx103_no_rollback_0_before_an_own_line(dev: Dev, run: Run, go: Go, ip: str, kind: str, stop: bool, line: str,
                                                sent: list[str], last: str) -> None:
    dev.plan = {line: [Do(ans=KI() if stop else lost())]}
    end = go(reads(dev, answer=True), kind, ip)
    not_made(end, sm24(STOPPED if stop else "the session failed (lost)", last), KEY if stop else "")
    assert dev.sent == sent + OUT
    assert "emptied" not in end.err + str(end.error)
    let_in(dev, run, ip)


@KINDS
@pytest.mark.parametrize("stop", [False, True], ids=["lost", "stopped"])
def test_sx104_the_draft_of_somebody_else(dev: Dev, run: Run, go: Go, kind: str, stop: bool) -> None:
    dev.plan = {CMP: [Do(ans="[edit]\n+  x;")], OUT[0]: [Do(ans=KI() if stop else lost())]}
    end = go(reads(dev, answer=True), kind)
    not_made(end, sm24(STOPPED if stop else "the session failed (lost)", OTHERS), KEY if stop else "")
    assert dev.sent == FIRST_LOOK + OUT
    let_in(dev, run)


@KINDS
@pytest.mark.parametrize(("line", "answer", "sent", "last"), [
    ("configure", "error: no", ["configure"], ""), (EXCL, "error: no", [*FIRST_LOOK, EXCL], HELD),
    (CMP, "[edit]\n+  x;", FIRST_LOOK, OTHERS)], ids=["1", "2", "3"])
def test_sx105_no_line_after_the_stop(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, kind: str, line: str,
                                      answer: str, sent: list[str], last: str) -> None:
    arm = Arm()
    dev.plan = {line: [Do(ans=answer, after=arm)]}
    stop_at(monkeypatch, FAIL, arm)
    end = go(reads(dev, answer=True), kind, arm=arm, clean=False)  # a refused entry is no configuration mode
    not_made(end, SM22 + last)
    assert dev.sent == sent
    let_in(dev, run)


@KINDS
@pytest.mark.parametrize("line", ["configure", EXCL, CMP])
def test_5b44_the_same_places_with_no_stop(dev: Dev, go: Go, kind: str, line: str) -> None:
    """20.3, the table: at these three `rollback 0` was never sent, and the words stay."""
    dev.plan = {line: [Do(ans="[edit]\n+  x;" if line == CMP else "error: no")]}
    end = go(reads(dev, answer=True), kind, clean=False)
    assert isinstance(end.error, ChangeError) and "Nothing was sent." in str(end.error)
    assert dev.sent == {"configure": ["configure"], EXCL: [*FIRST_LOOK, EXCL], CMP: FIRST_LOOK}[line]


@KINDS
@pytest.mark.parametrize(("at", "where"), [(OPENED, None), (WAITS, change)], ids=["1", "2"])
def test_sx106_exclusive_was_answered(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, kind: str, at: str,
                                      where: Any) -> None:
    arm = Arm()
    dev.plan = {EXCL: [Do(after=arm)]}
    stop_at(monkeypatch, at, arm, where=where)
    end = go(reads(dev, answer=True), kind, arm=arm)
    not_made(end, sm24(STOPPED, HELD))
    assert dev.sent == [*FIRST_LOOK, EXCL, *OUT]
    let_in(dev, run)


@KINDS
def test_sx110_two_stops_at_exclusive(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    arm = Arm()
    dev.plan = {EXCL: [Do(ans=KI(), after=arm)]}
    stop_at(monkeypatch, NOTHING, arm)
    end = go(reads(dev, answer=True), kind, arm=arm)  # `go` looks at the mode and at the open session
    not_made(end, SM22 + HELD)
    assert dev.sent == [*FIRST_LOOK, EXCL, *OUT]
    let_in(dev, run)


# --- the ending was made (SX101, SX102, SX109, SX111, SX112, SX117) ---------------------------------------

Row = tuple[str, str, str, dict[str, Any], float, bool, str]  # message, state, timer, answers, time and answer of verify, rollback
MADE: dict[str, Row] = {
    "SM1a": (sm1a(), "not rolled back", "runs", {}, 31, False, B),
    "SM5": (sm5(), "not confirmed", "runs", {}, 31, True, B),
    "SM6": (sm6(), "in doubt", "unsure", {"commit": 61}, 0, True, B),
    "SM8": (sm8(), "in doubt", "unsure", {"CC": lost}, 0, True, B),
    "SM9": (SM9, "in doubt", "unsure", {"commit": KI}, 0, True, B),
    "SM10": (SM10, "in doubt", "unsure", {"commit": lost}, 0, True, B),
    "SM11": (SM11, "not confirmed", "runs", {"commit": "error: no"}, 0, True, B),
    "SM12": (sm12(), "not rolled back", "runs", {B: "syntax error."}, 0, False, B),
    "SMA1": (sma1(), "not rolled back", "runs", {"CMP": ""}, 0, False, D),
    "UNDONE": (undone(), "rolled back", "confirmed", {}, 0, False, B),
}


def plan_of(answers: dict[str, Any]) -> dict[str, list[Do]]:
    return {k: [Do(v) if isinstance(v, int) else Do(ans=v() if callable(v) else v)] for k, v in answers.items()}


def ending(name: str, dev: Dev, arm: Arm) -> tuple[Check, dict[str, Any]]:
    """The plan of an ending. The stop is armed when `verify` is over, or when `commit confirmed` failed."""
    _, _, _, answers, s, answer, rollback = MADE[name]
    dev.plan = plan_of(answers)
    if "CC" in dev.plan:
        dev.plan["CC"][0].after = arm
    return then(dev, arm, answer, s), {"rollback": [rollback]}


def its_own(end: End, name: str, dev: Dev, run: Run, also_sm4: bool = False) -> None:
    message, state, timer, *_ = MADE[name]
    if also_sm4 and end.res.why == end.words(sm4(message)):
        message = sm4(message)
    told(end, message, state, timer, KEY, rolled_back=name == "UNDONE")
    if name in ("SM6", "UNDONE"):
        let_in(dev, run)
    else:
        held_back(end, dev, run)


CLOSE = ["SM1a", "SM5", "SM6", "SM8", "SM9", "SM10", "SM11", "SM12", "UNDONE"]


@pytest.mark.parametrize("name", CLOSE)
def test_sx101_a_stop_at_the_close(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    arm = Arm()
    check, k = ending(name, dev, arm)
    stop_at(monkeypatch, "close", arm, where=dev, behind=True)
    end = go(check, arm=arm, **k)
    its_own(end, name, dev, run)


@pytest.mark.parametrize("name", CLOSE)
def test_sx101_a_stop_inside_the_last_leave(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """The number of LEAVEs is counted in a run with no stop. The stop is then at the first call inside the last one."""
    calls = [0]
    with monkeypatch.context() as m:
        real = getattr(getattr(change, SSH_CHANGE), LEAVES)

        def count(*a: Any, **k: Any) -> Any:
            calls[0] += 1
            return real(*a, **k)

        m.setattr(getattr(change, SSH_CHANGE), LEAVES, count)
        check, k = ending(name, dev, Arm())
        run(check, target=dev.ssh(edge("192.0.2.1")), **k)
    forget()
    dev.sent, dev.cc, dev.compares = [], "", 0
    device._RECORD.clear()
    arm = Arm()
    check, k = ending(name, dev, arm)
    end = go(check, "session", arm=arm, around=in_leave(monkeypatch, calls[0], arm), clean=False, **k)
    its_own(end, name, dev, run, also_sm4=True)  # reading 3


def moment(clocks: Clocks, text: str) -> float:
    """Seconds from now to the UNTIL shown in the text."""
    t = dt.datetime.strptime(until_of(text)[:8], "%H:%M:%S").time()
    now = clocks.wall.astimezone(dt.timezone(dt.timedelta(hours=1)))
    return (now.replace(hour=t.hour, minute=t.minute, second=t.second, microsecond=0) - now).total_seconds()


def never_before(end: End, dev: Dev, run: Run) -> None:
    """The next change is refused one second before the UNTIL on the screen and before that of `why`. It is made at the later."""
    assert 0 < moment(dev.clocks, end.err) <= moment(dev.clocks, end.res.why)
    for text in (end.err, end.res.why):
        dev.clocks.move(moment(dev.clocks, text) - 1)
        refused = again(dev, run)
        assert "A commit now could keep it" in str(refused.error) and dev.opened == 0, refused.error
    dev.clocks.move(1)
    is_made(again(dev, run), dev)


def same_words(end: End, message: str) -> None:
    """The sentence once on the screen and in `why`, whatever UNTIL each of them shows."""
    def bare(text: str) -> str:
        return re.sub(r"\d\d:\d\d:\d\d UTC\+01:00", "TIME", text)
    want = bare(end.words(message))
    assert bare(end.err).count(want) == 1 and end.err.count("The change on edge1") == 1, end.err
    assert bare(end.res.why) == want


@pytest.mark.parametrize("behind", [False, True], ids=["before", "behind"])
@pytest.mark.parametrize("name", ["SM9", "SM14", "SM16"])
def test_sx102_a_second_stop_in_the_last_leave(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, name: str,
                                               behind: bool) -> None:
    arm = Arm()
    message, state, timer = {"SM9": (SM9, "in doubt", "unsure"), "SM14": (roll_stopped(), "not rolled back", "runs"),
                             "SM16": (SM16, "not rolled back", "unsure")}[name]
    dev.plan = {B if name == "SM14" else "commit": [Do(ans=KI(), after=arm)]}
    stop_at(monkeypatch, LEAVES, arm, behind=behind)
    end = go(reads(dev, 25, answer=name == "SM9"), arm=arm, clean=behind, after=MIN10)  # `go` looks at the close
    assert isinstance(end.error, KI)
    same_words(end, ten(message))
    assert (end.res.state, end.res.timer, end.res.stopped) == (state, timer, KEY)
    assert until_of(end.res.why) == dev.clocks.until(10)
    never_before(end, dev, run)


@pytest.mark.parametrize("at", [LOST, LEAVES])
def test_sx102_a_leave_that_is_never_answered(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, at: str) -> None:
    arm = Arm()
    silent = Do(120, ans=TimeoutError("no answer"))
    dev.plan = {"CC": [Do(ans=lost(), after=arm)], ROLL0: [silent], "OUT": [silent]}
    stop_at(monkeypatch, at, arm)
    end = go(reads(dev, answer=True), arm=arm, after=MIN10)
    doubt(end, sm19(10) if at == LOST else sm8(n=10))
    assert dev.sent == BEFORE_V + LEAVE
    held_back(end, dev, run, n=10)


@pytest.mark.parametrize("name", ["SM1a", "SM12", "SMA1"])
def test_sx111_a_stop_at_the_start_of_leave(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    arm = Arm()
    check, k = ending(name, dev, arm)
    stop_at(monkeypatch, LEAVES, arm)
    end = go(check, arm=arm, **k)
    assert dev.sent[-2:] == LEAVE and dev.sent.count(ROLL0) == 1
    its_own(end, name, dev, run)


@pytest.mark.parametrize("at", ["the line", "behind it", "close"])
def test_sx112_a_stop_after_done(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, at: str) -> None:
    arm = Arm()
    if at == "the line":
        dev.plan = {"OUT": [Do(ans=KI())]}
    elif at == "behind it":
        stop_at(monkeypatch, LEAVES, arm, behind=True)
    else:
        stop_at(monkeypatch, "close", arm, where=dev, behind=True)
    end = go(then(dev, arm, True), arm=None if at == "the line" else arm)
    assert isinstance(end.error, KI)
    assert "The change on edge1" not in end.err and "stopped" not in end.err
    r = end.res
    assert (r.state, r.timer, r.done, r.stopped, r.why) == ("done", "confirmed", True, KEY, J1S)
    let_in(dev, run)


@pytest.mark.parametrize(("plan", "at", "message", "state", "timer"), [
    ("CC", LOST, BY_SECOND, "in doubt", "unsure"), ("CC", LEAVES, sm8("the program was stopped", KEY), "in doubt", "unsure"),
    (B, HANDS_OFF, BY_SECOND, "in doubt", "unsure"), (B, LEAVES, roll_stopped(), "not rolled back", "runs"),
    ("commit", LEAVES, SM16, "not rolled back", "unsure")], ids=["P1", "P1 made", "P8", "P8 made", "P9 made"])
def test_sx117_two_different_stops(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, plan: str, at: str, message: str,
                                   state: str, timer: str) -> None:
    arm = Arm()
    dev.plan = {plan: [Do(ans=KI(), after=arm)]}
    stop_at(monkeypatch, at, arm, SystemExit)
    end = go(reads(dev), arm=arm, clean=False)
    told(end, message, state, timer, KEY, "SystemExit")
    held_back(end, dev, run)


# --- each pass of the setter (SX107) ----------------------------------------------------------------------

def of_an_ending(frame: FrameType) -> bool:
    """Is the setter about to write the state, the timer or the sentence? It writes the rows of the record too."""
    return any(x in ("state", "timer", "why") for v in frame.f_locals.values() if isinstance(v, (dict, str))
               for x in ([v] if isinstance(v, str) else v))


def sweep(run_it: Callable[[Arm], End], after: Callable[[End, bool], None], reset: Callable[[], None]) -> None:
    """A stop at each step of the setter of the result, from the first field of the ending on, one run for each step. No line
    number is known here: Python's own trace gives the steps one by one."""
    code = getattr(change.Change, SETTER).__code__
    k = 0
    while True:
        k += 1
        reset()
        arm, seen, began = Arm(), [0], [False]

        def steps(frame: FrameType, event: str, arg: Any, arm: Arm = arm, seen: list[int] = seen, k: int = k) -> Any:
            if event == "line" and arm.on:
                seen[0] += 1
                if seen[0] == k:
                    arm.fire()
                    raise KI
            return steps

        def trace(frame: FrameType, event: str, arg: Any, steps: Any = steps, arm: Arm = arm,
                  began: list[bool] = began) -> Any:
            if frame.f_code is not code or not arm.on:
                return None
            began[0] = began[0] or of_an_ending(frame)
            return steps if began[0] else None

        end = traced(trace, lambda: run_it(arm))
        after(end, arm.hits == 1)
        if not arm.hits:
            assert k > 4, "the setter was not seen"
            return


def whole(end: End, stopped: bool, allowed: dict[str, tuple[str, str]], waits: float) -> None:
    """The ending whole, or the row of 5b-38."""
    r = end.res
    if not stopped:
        return
    assert isinstance(end.error, KI) and r.stopped == KEY
    if waits:
        assert r.timer != "none", (r.state, r.why)
    if r.done:  # 20.10: `done` is written before `state`; nothing is printed after it
        assert r.state in ("done", "applied") and "The change on" not in end.err
        return
    assert r.state in allowed, (r.state, r.timer, r.why)
    message, timer = allowed[r.state]
    # the ending whole; SM4 when the stop came in a line of LEAVE, whose row the setter writes too
    assert (r.why, r.timer) in ((end.words(message), timer), (end.words(sm4(message)), timer))
    assert end.err.count(r.why) == 1 and end.err.count("The change on") == 1, end.err


@pytest.mark.parametrize("name", ["SM5", "SM12", "UNDONE", "done"])
def test_sx107_each_step_of_the_setter(dev: Dev, run: Run, name: str) -> None:
    row = {"in doubt": (sm19(), "unsure")}
    allowed = {"SM5": row | {"not confirmed": (sm5(), "runs")}, "SM12": row | {"not rolled back": (sm12(), "runs")},
               "UNDONE": {"rolled back": (undone(), "confirmed")}, "done": {"in doubt": (SM21, "unsure")}}[name]

    def one(arm: Arm) -> End:
        if name == "done":
            return run(then(dev, arm, True))
        check, k = ending(name, dev, arm)
        return run(check, **k)

    def after(end: End, stopped: bool) -> None:
        dev.clocks.answered = dev.clocks.steady
        if name == "UNDONE" and end.res.why == SM18:  # both have the same state and the same timer
            assert (end.res.state, end.res.timer, end.res.rolled_back) == ("rolled back", "confirmed", True)
            assert end.err.count(SM18) == 1
            return
        if name == "SM12" and end.res.why == end.words(roll_stopped()):  # no ending was set yet: SM14 (5b-37)
            allowed["not rolled back"] = (roll_stopped(), "runs")
        else:
            allowed.update({"not rolled back": (sm12(), "runs")} if name == "SM12" else {})
        whole(end, stopped, allowed, getattr(change, WAITS)(IP("192.0.2.1")))

    def reset() -> None:
        forget()
        dev.plan, dev.sent, dev.cc, dev.compares = {}, [], "", 0

    sweep(one, after, reset)


# --- NETCONF, under --replay: no socket (SX107, SX118) ------------------------------------------------------

@pytest.fixture
def netconf(dev: Dev, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[], Any]:
    folder = tmp_path / "netconf-saved"
    saved(folder, SAVED, "edge1", J1)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    return lambda: N.netconf(edge("192.0.2.1"))


def late_true(dev: Dev, arm: Arm) -> Check:
    def test(show: Read) -> bool:
        dev.clocks.move(31)
        arm()
        return True
    return test


def test_sx107_the_setter_over_netconf(dev: Dev, run: Run, netconf: Callable[[], Any]) -> None:
    """K5: the confirm would come too late."""
    def after(end: End, stopped: bool) -> None:
        r = end.res
        assert (r.state, r.timer) in (("not confirmed", "runs"), ("in doubt", "unsure")), (r.state, r.timer, r.why)
        assert r.why.startswith("The change on edge1 was not confirmed: " if r.state == "not confirmed" else
                                f"The change on edge1 is not confirmed: {BY_STOP}.")
        assert getattr(change, WAITS)(IP("192.0.2.1")) > 0
        if stopped:
            assert isinstance(end.error, KI) and r.stopped == KEY
            assert end.err.count(r.why) == 1 and end.err.count("The change on edge1") == 1, end.err

    sweep(lambda arm: run(late_true(dev, arm), target=netconf()), after, forget)


def test_sx118_an_ordinary_error_leaves_a_netconf_ending(dev: Dev, run: Run, netconf: Callable[[], Any],
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    arm = Arm()

    class Odd(RuntimeError):
        pass

    stop_at(monkeypatch, NETCONF_DONE, arm, Odd, where=getattr(change, NETCONF_CHANGE))
    end = run(late_true(dev, arm), target=netconf())
    assert arm.hits == 1 and type(end.error) is Odd
    assert "The change on edge1" not in end.err
    assert (end.res.state, end.res.timer) == ("not confirmed", "runs") and end.res.why.startswith("The change on edge1 was not")


# --- no verify section (SX109) ----------------------------------------------------------------------------

def quiet(end: End, message: str) -> None:
    """The endings of `_unmade`: in the result, and nothing on the error output."""
    r = end.res
    assert isinstance(end.error, KI)
    assert (r.state, r.timer, r.rolled_back, r.stopped, r.why) == ("not made", "none", False, KEY, message)
    assert "The change on edge1" not in end.err
    assert r.applied == []


@pytest.mark.parametrize("verify", [False, True], ids=["no verify", "verify"])
def test_sx109_1_a_stop_as_the_backup_is_written(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch, verify: bool) -> None:
    hits: list[str] = []

    def guarded(real: Any) -> Any:
        def f(at: Any, *a: Any, **k: Any) -> Any:
            if "backups" in str(at) and not hits:
                hits.append(str(at))
                raise KI
            return real(at, *a, **k)
        return f

    with monkeypatch.context() as m:
        for name in ("write_text", "write_bytes", "open", "mkdir"):
            m.setattr(Path, name, guarded(getattr(Path, name)))
        m.setattr(builtins, "open", guarded(builtins.open))
        end = run(reads(dev, answer=True) if verify else None)
    assert hits
    quiet(end, UNMADE)
    assert (dev.sent, dev.closed) == ([], 1)
    is_made(again(dev, run), dev)


@pytest.mark.parametrize(("plan", "at", "sent", "state", "timer", "message"), [
    ({"CC": lost}, LOST, BEFORE_V, "in doubt", "unsure", sm19()),
    ({A: "syntax error."}, NOTHING, TO_LINE, "not made", "none", NOTHING_STOP),
    ({"commit": "error: no"}, LEAVES, None, "not confirmed", "runs", SM11)], ids=["2", "3", "4"])
def test_sx109_no_verify_section(dev: Dev, run: Run, go: Go, monkeypatch: pytest.MonkeyPatch, plan: dict[str, Any], at: str,
                                 sent: list[str] | None, state: str, timer: str, message: str) -> None:
    arm = Arm()
    dev.plan = plan_of(plan)
    next(iter(dev.plan.values()))[0].after = arm
    stop_at(monkeypatch, at, arm)
    end = go(None, arm=arm, clean=False)
    if state == "not made":
        not_made(end, message, refused=A)
    else:
        told(end, message, state, timer, KEY)
    if sent is not None:
        assert dev.sent == sent + LEAVE
    if timer == "none":
        let_in(dev, run)
    else:
        held_back(end, dev, run)


# --- the endings of today that stay (SX114, SX115) ----------------------------------------------------------

@pytest.mark.parametrize("verify", [False, True], ids=["no verify", "verify"])
@pytest.mark.parametrize("where", ["open", "backup"])
def test_sx114_before_the_draft_part(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch, where: str, verify: bool) -> None:
    check = reads(dev, answer=True) if verify else None
    with monkeypatch.context() as m:
        if where == "open":
            m.setattr(device, "ssh", raiser())
        else:
            dev.plan = {"backup": [Do(ans=KI())]}
        end = run(check)
    quiet(end, OPEN_STOP if where == "open" else READ_STOP)
    assert dev.sent == []
    is_made(again(dev, run), dev)


@pytest.mark.parametrize("verify", [False, True], ids=["no verify", "verify"])
def test_sx115_a_dry_run(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch, verify: bool) -> None:
    hits: list[int] = []

    def stopped(*a: Any, **k: Any) -> None:
        hits.append(1)
        raise KI

    with monkeypatch.context() as m:
        m.setenv("BOGO_DRY", "1")
        m.setattr(change, "print", stopped, raising=False)
        end = run(reads(dev, answer=True) if verify else None)
    assert hits
    quiet(end, UNMADE)
    assert end.err == ""
    assert (dev.opened, dev.reads, dev.sent, end.rows) == (0, [], [], [])
    is_made(again(dev, run), dev)
