"""Independent tests of step 5b (DESIGN.md 91.22): a Junos change over SSH and the device's own timer.

Written from section 91.22 before the code of the step existed, by a tester who read neither
`bogolang/change.py` nor `bogolang/device.py`. The numbers in the test names are those of the contract.

No socket, no device and no real wait: the session stands on a false transport (`Dev`) and the two
clocks move only when a test moves them. The false transport follows the class `Lab` of
`tests/test_junos_change_independent.py`, the one helper the contract names.
"""
from __future__ import annotations

import datetime as dt
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from bogolang import change, clock, device
from bogolang.change import ChangeError, __bogo_change__, __bogo_result__
from bogolang.device import Device, Session
from bogolang.net import IP
from bogolang.units import Duration

from conftest import in_main, make_build, run_prog, show

REAL_SSH, REAL_LIVE = device.ssh, device._Live  # the fixtures replace both

# --- the words of the contract (91.22, section 7) ------------------------------------------------

A = "set system ntp server 192.0.2.123"
B = "rollback 1"
D = "delete system ntp server 192.0.2.123"
NTP = "configuration system ntp"
V = f"run show {NTP}"
CMP = "show | compare"
OUT = ["exit configuration-mode"]
LEAVE = ["rollback 0", *OUT]
BEFORE_V = ["configure", CMP, *OUT, "configure exclusive", A, CMP, "commit check", "CC"]
GO = [*BEFORE_V, V]
UNDO = [B, CMP, "commit", *OUT]

FALSE_T = "the verify line `T` is false"
KEY = "KeyboardInterrupt"
STOPPED = f"the program was stopped ({KEY})"
NOT_IN_STEP = "a read before it got no answer"


def until(n: int) -> str:
    """The place of UNTIL (section 16). `End.words` writes the time there when the change has ended."""
    return f"<UNTIL {n}>"


def timer(n: int = 1) -> str:
    return (f"by the clock of this computer, the device's own timer of {n} minute(s) is over or near its end. The device"
            " takes the change back by itself. The change may still be active until then: commit nothing on this device"
            f" until {until(n)}. Check the device.")


def timer2(n: int = 1) -> str:
    """TIMER2 of section 7, which is TIMER3 since section 16."""
    return (f"The device's own timer of {n} minute(s) takes the change back by itself. The change may still be active until"
            f" then: commit nothing on this device until {until(n)}. Check the device.")


def timer4(n: int = 1, last: str = "Check the device.") -> str:
    return (f"If it did not, its own timer of {n} minute(s) takes the change back by itself: commit nothing on this device"
            f" until {until(n)}. {last}")


def sm1a(why: str = FALSE_T, n: int = 1) -> str:
    return f"The change on edge1 failed: {why}. NO ROLLBACK LINE WAS SENT: {timer(n)}"


def sm1b(why: str = FALSE_T, n: int = 1) -> str:
    return f"The change on edge1 failed: {why}. THE ROLLBACK LINES WERE LOADED AND NOT COMMITTED: {timer(n)}"


def sm2(line: str) -> str:
    return (f"The change on edge1 has a rollback line Junos must not be sent: `{line}`. `rollback 0` is the configuration"
            " with the change in it. Write `rollback 1`. Nothing was sent.")


def sm3(n: int = 1) -> str:
    return f"not sent: the device's own timer of {n} minute(s) ran out"


def sm4(first: str, stop: str = KEY) -> str:
    return f"{first} The program was stopped ({stop}) while Bogolang left configuration mode."


def sm5(n: int = 1) -> str:
    return f"The change on edge1 was not confirmed: {timer(n)}"


def sm6(n: int = 1) -> str:
    return ("The change on edge1 may be confirmed: the device took the confirming `commit`, but by the clock of this"
            f" computer its own timer of {n} minute(s) may have ended first. If it did, the device went back, and the"
            " commit may have done nothing or made the change again. Check the device.")


def sma1(why: str = FALSE_T, n: int = 1) -> str:
    return (f"The change on edge1 failed: {why}. THE ROLLBACK LINES WERE LOADED AND NOT COMMITTED: the device showed no"
            " difference between them and its active configuration, so their `commit` could have kept the change. "
            + timer2(n))


def smb11(why: str, n: int = 10) -> str:
    return (f"The change on edge1 failed: {why}. NO ROLLBACK LINE WAS SENT: a read before it got no answer, so the answers"
            f" of the device can no longer be told apart. {timer2(n)}")


def smb12(n: int = 10) -> str:
    return ("The change on edge1 was not confirmed: a read before it got no answer, so the answers of the device can no"
            f" longer be told apart. {timer2(n)}")


SMB13 = "not sent: a read before it got no answer"


def bad_line(section: str, line: str) -> str:
    word, more = ("rollback", ", or is `rollback N`") if section == "rollback" else ("apply", "")
    return (f"The change on edge1 has a {word} line Junos must not be sent: `{line}`. A"
            " line starts with set, delete, activate, deactivate, rename, insert, copy, annotate"
            f"{more}, is written with its full path, and holds no |. Nothing was sent.")


def unread(words: str) -> str:
    return f"the verify line `T` could not be read ({words})"


# Endings of the released code, seen in docs/changes.md and in a run at 3db87cf. Those that said "within N minute(s)"
# have the words of section 16.

def undone(why: str = FALSE_T) -> str:
    return f"The change on edge1 failed: {why}. The rollback lines were sent."


def sm12(why: str = FALSE_T, n: int = 1) -> str:
    return (f"The change on edge1 failed: {why}. THE ROLLBACK WAS NOT COMMITTED (the device refused the rollback line"
            f" `rollback 1`): Bogolang emptied the draft and committed nothing. {timer2(n)}")


def sm13(reason: str = "lost", why: str = FALSE_T, n: int = 1) -> str:
    return f"The change on edge1 failed: {why}. THE ROLLBACK COULD NOT BE SENT ({reason}). {timer2(n)}"


def roll_stopped(why: str = FALSE_T, n: int = 1) -> str:  # SM14
    return (f"The change on edge1 failed: {why}. THE ROLLBACK WAS STOPPED ({KEY}) before its commit: Bogolang empties the"
            f" draft and commits nothing. {timer2(n)}")


SM9 = (f"The change on edge1 was sent, but the program was stopped at the confirming `commit` ({KEY}). The device may have"
       f" made the commit. {timer4()}")
SM10 = ("The change on edge1 may be confirmed: the session failed while the confirming `commit` was sent (lost). The device"
        f" may have made the commit. {timer4()}")
SM11 = f"The change on edge1 could not be confirmed. {timer2()}"
SM15 = (f"The change on edge1 failed: {FALSE_T}. THE ROLLBACK MAY NOT HAVE GONE IN (the session failed while its `commit` was"
        f" sent (lost)). The device may have made that commit. {timer4(last='Check the device now.')}")


# --- the clocks ----------------------------------------------------------------------------------

class Clocks:
    """S (`steady`) stands for time.monotonic, W (`wall`) for clock.now_utc."""

    def __init__(self) -> None:
        self.steady = 5000.0
        self.wall = dt.datetime(2026, 11, 18, 8, 0, 0, tzinfo=dt.timezone.utc)
        self.stop_next = False  # W raises KeyboardInterrupt once, at its next reading
        self.on_move: Callable[[], None] = lambda: None
        self.answered = self.steady  # when `commit confirmed` was answered, or its wait ended

    def until(self, n: int) -> str:
        """UNTIL of 5b-30, for a computer one hour ahead of UTC: now and the time left, up to a whole second."""
        zone = dt.timezone(dt.timedelta(hours=1))
        end = self.wall + dt.timedelta(seconds=self.answered + n * 60 + 120 - self.steady)
        if end.microsecond:
            end = end.replace(microsecond=0) + dt.timedelta(seconds=1)
        end, now = end.astimezone(zone), self.wall.astimezone(zone)
        return end.strftime("%H:%M:%S UTC+01:00" if end.date() == now.date() else "%Y-%m-%d %H:%M:%S UTC+01:00")

    def move(self, s: float, w: float | None = None) -> None:
        self.steady += s
        self.wall += dt.timedelta(seconds=s if w is None else w)
        self.on_move()

    def now_utc(self) -> dt.datetime:
        if self.stop_next:
            self.stop_next = False
            raise KeyboardInterrupt
        return self.wall


# --- the false device ----------------------------------------------------------------------------

@dataclass
class Do:
    """What happens at one occurrence of a line: the clocks move, then it is answered or raises."""

    s: float = 0
    w: float | None = None  # None: as s
    ans: str | BaseException | None = None  # None: the answer of the setting
    after: Callable[[], None] | None = None
    owed: bool = False  # its answer is still on its way: B1, the late device


class Dev:
    """A device and its transport. `plan` holds what is special, by the name of the line: the line itself, `CC` for
    `commit confirmed`, `CMP` for the compare after CC, `V`, `OUT` for the last exit, `backup`. A list is used up
    one occurrence at a time; then the answers of the setting come."""

    last_prompt = ""
    before: tuple[str, ...] = ()
    wrote = ""
    handed = False
    _unsure = False

    def __init__(self, clocks: Clocks) -> None:
        self.clocks = clocks
        self.plan: dict[str, list[Do]] = {}
        self.sent: list[str] = []
        self.cisco: list[str] = []
        self.cc = ""  # the text of `commit confirmed`, as sent
        self.reads: list[str] = []
        self.opened = self.closed = self.compares = 0
        self.waits: list[Do | None] = []  # the answer comes (Do) or never comes (None)
        self.late: list[str] = []

    # the transport

    def ssh(self, d: Device, via: Device | None = None, strict: bool = False) -> Session:
        self.opened += 1
        return Session(d, self)  # type: ignore[arg-type]

    def _act(self, name: str, default: str) -> str:
        do = self.plan[name].pop(0) if self.plan.get(name) else Do()
        self.clocks.move(do.s, do.w)
        if do.after:
            do.after()
        ans = default if do.ans is None else do.ans
        if do.owed:
            self.late.append(default)
        if isinstance(ans, BaseException):
            raise ans
        return ans

    def send(self, command: str, change: bool = False) -> str:
        self.reads.append(command)
        if command in ("show configuration", "show running-config"):
            return self._act("backup", "set version 26.2\nset system host-name edge1\n")
        return self._act("read", "synchronized")

    def default(self, cmd: str) -> str:
        if cmd in ("configure", "configure exclusive"):
            return "Entering configuration mode"
        if cmd == CMP:
            return "" if self.compares == 1 else "[edit system ntp]\n+  server 192.0.2.123;"
        if cmd == "commit check":
            return "configuration check succeeds"
        if cmd == "commit" or cmd.startswith("commit confirmed"):
            return "commit complete"
        return "load complete" if re.match(r"rollback\s", cmd) else ""

    def step(self, command: str) -> str:
        name = command
        if command.startswith("commit confirmed"):
            self.cc, name = command, "CC"
        self.sent.append(name)
        if command == CMP:
            self.compares += 1
            name = "CMP" if self.cc else CMP
        elif command == OUT[0] and self.cc:
            name = "OUT"
        elif command == V:
            name = "V"
        owing = bool(self.late)
        try:
            answer = self._act(name, self.default(command))
        finally:
            if name in ("CC", "OUT"):  # 5b-33: again when the change leaves
                self.clocks.answered = self.clocks.steady
        if not owing:
            return answer
        self.late.append(answer)
        return self.late.pop(0)

    def catch_up(self) -> None:
        self.sent.append("WAIT")
        do = self.waits.pop(0) if self.waits else None
        if do is None:
            self.clocks.move(30)
            raise TimeoutError("the device did not finish its answer")
        self.clocks.move(do.s)
        if isinstance(do.ans, BaseException):
            raise do.ans
        self.clocks.move(1)
        assert self.late, "a wait and nothing is owed"
        self.late.pop(0)

    def config_line(self, line: str) -> str:
        """The Cisco side: one line at a time, and each answer ends with the prompt."""
        self.wrote, self.handed = line, True
        self.cisco.append(line)
        self.last_prompt = "edge1#" if line == "end" else "edge1(config)#"
        return self.last_prompt

    def close(self) -> None:
        self.closed += 1


@pytest.fixture
def clocks(monkeypatch: pytest.MonkeyPatch) -> Clocks:
    c = Clocks()
    monkeypatch.setattr(time, "monotonic", lambda: c.steady)
    monkeypatch.setattr(clock, "now_utc", c.now_utc)
    monkeypatch.setattr(change, "_local", lambda m: m.astimezone(dt.timezone(dt.timedelta(hours=1))), raising=False)
    return c


def forget() -> None:
    """Empty the memory of section 16. The code of before that section has none."""
    getattr(change, "_forget_all", lambda: None)()


@pytest.fixture
def dev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clocks: Clocks) -> Dev:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY", "BOGO_NOW"):
        monkeypatch.delenv(k, raising=False)
    forget()
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("a real connection was attempted")

    monkeypatch.setattr(device, "_Live", no_live)
    monkeypatch.setattr(device, "_login", no_live)
    d = Dev(clocks)
    monkeypatch.setattr(device, "ssh", d.ssh)
    return d


# --- one change ----------------------------------------------------------------------------------

EDGE = Device(name="edge1", ip=IP("192.0.2.1"), platform="junos")
EDGE6 = Device(name="edge1", ip=IP("2001:db8::1"), platform="junos")
MIN = Duration(1, "min")
MIN10 = Duration(10, "min")
Read = Callable[[str], Any]
Check = Callable[[Read], bool]


@dataclass
class End:
    """How a change ended: the result, what came out of the block, and the rows of the run record."""

    res: Any
    error: BaseException | None
    rows: list[tuple[str, bool, str]]
    err: str = ""
    out: str = ""
    until: Callable[[int], str] = str

    def words(self, message: str) -> str:
        return re.sub(r"<UNTIL (\d+)>", lambda m: self.until(int(m[1])), message)


Run = Callable[..., End]


@pytest.fixture
def run(dev: Dev, capsys: pytest.CaptureFixture[str]) -> Run:
    def go(checks: list[Check] | Check | None = None, apply: list[str] | None = None, rollback: list[str] | None = None,
           target: Device | Session = EDGE, after: Duration | None = MIN,
           inside: Callable[[], None] = lambda: None) -> End:
        error: BaseException | None = None
        res: Any = None
        tests = [checks] if callable(checks) else checks
        try:
            with __bogo_result__() as res, __bogo_change__(target, after, result=res) as c:
                c.section("apply")
                for line in [A] if apply is None else apply:
                    c.line(line)
                inside()
                c.section("rollback")
                for line in [B] if rollback is None else rollback:
                    c.line(line)
                if tests:
                    c.section("verify")
                    for n, test in enumerate(tests):
                        c.check(test, "T" if n == len(tests) - 1 else f"T{n}")
        except BaseException as e:
            error = e
        cap = capsys.readouterr()
        rows = [(r.command, r.ok, r.error) for r in device._RECORD]
        return End(res, error, rows, cap.err, cap.out, dev.clocks.until)

    return go


def reads(dev: Dev, s: float = 0, w: float | None = None, answer: bool = False) -> Check:
    """A verify line: the time passes, then V is read, then it is true or false."""
    def test(show: Read) -> bool:
        dev.clocks.move(s, w)
        show(NTP)
        return answer
    return test


def raises(dev: Dev, e: BaseException, s: float = 0) -> Check:
    def test(show: Read) -> bool:
        dev.clocks.move(s)
        raise e
    return test


def hides(show: Read) -> bool:
    """A verify line that hides the error of its read and gives true."""
    try:
        show(NTP)
    except Exception:
        pass
    return True


def late(s: float, e: BaseException | None = None) -> Do:
    return Do(s, ans=e or TimeoutError("no answer"), owed=True)


# --- what is looked at in an ending --------------------------------------------------------------

def of_section(end: End, *sections: str) -> list[tuple[str, str, str, str]]:
    return [(x.section, x.text, x.state, x.why) for x in end.res.lines if x.section in sections]


def tail(end: End) -> list[str]:
    """The run record after the row of `commit confirmed`."""
    names = [r[0] for r in end.rows]
    at = [i for i, n in enumerate(names) if n.startswith("[commit] commit confirmed")]
    assert len(at) == 1, names
    return names[at[0] + 1:]


def told(end: End, message: str, state: str, timer_is: str, stop: str = "", out: str | None = None,
         rolled_back: bool = False) -> None:
    """The message in the error (or once on the error output, after a stop), and the fields every ending has."""
    r = end.res
    message = end.words(message)
    if stop:
        assert type(end.error).__name__ == (out or stop), end.error
        assert end.err.count(message) == 1, end.err
        assert end.err.count("The change on edge1") == 1, end.err
    else:
        assert isinstance(end.error, ChangeError), end.error
        assert str(end.error) == message
        assert (end.error.device, end.error.rolled_back) == ("edge1", rolled_back)
        assert end.error.change is r
        assert "The change on edge1" not in end.err
    assert r.why == message
    assert (r.state, r.timer, r.rolled_back, r.stopped) == (state, timer_is, rolled_back, stop)
    assert (r.done, r.refused) == (False, "")


def counts(end: End) -> tuple[int, int, int, int]:
    r = end.res
    return r.rollback_went, r.rollback_refused, r.rollback_not_sent, r.rollback_total


def all_applied(end: End) -> None:
    given = [x.text for x in end.res.lines if x.section == "apply"]
    assert end.res.applied == given and len(given) == end.res.apply_total > 0


V_ROW = f"[verify] {V}"
LEAVE_ROWS = [f"[leave] {x}" for x in LEAVE]


def first_place(end: End, message: str, lines: tuple[str, ...] = (B,), why: str = "", stop: str = "",
                out: str | None = None, verify: tuple[str, ...] = (V_ROW,), n: int = 1,
                leave: list[str] | None = None, backup: bool = True) -> None:
    """LATE1, field by field, and its record. SMB1-1 has the same fields."""
    told(end, message, "not rolled back", "runs", stop, out)
    assert counts(end) == (0, 0, len(lines), len(lines))
    all_applied(end)
    assert of_section(end, "rollback") == [("rollback", x, "not sent", why or sm3(n)) for x in lines]
    assert (end.res.backup is not None) is backup
    assert tail(end) == [*verify, *(leave or LEAVE_ROWS)]


def second_place(end: End, message: str, lines: tuple[str, ...] = (B,), stop: str = "", out: str | None = None,
                 verify: tuple[str, ...] = (V_ROW,), leave: list[str] | None = None) -> None:
    """LATE2, field by field, and its record. SMA1 has the same fields."""
    told(end, message, "not rolled back", "runs", stop, out)
    assert counts(end) == (0, 0, 0, len(lines))
    all_applied(end)
    assert of_section(end, "rollback") == [("rollback", x, "taken", "") for x in lines]
    after_cc = [x for x in end.res.lines if x.section in ("rollback", "compare")][-len(lines) - 1:]
    assert [(x.section, x.text, x.state) for x in after_cc] == [
        *(("rollback", x, "taken") for x in lines), ("compare", CMP, "taken")]
    assert end.res.backup is not None
    assert tail(end) == [*verify, *(f"[rollback] {x}" for x in lines), f"[compare] {CMP}", *(leave or LEAVE_ROWS)]


def not_confirmed(end: End, message: str, stop: str = "", rows: list[str] | None = None) -> None:
    """SM5 and SMB1-2: the fields a late confirm has today."""
    told(end, message, "not confirmed", "runs", stop)
    assert of_section(end, "rollback", "confirm") == []
    assert counts(end)[:3] == (0, 0, 0)
    all_applied(end)
    if rows is not None:
        assert tail(end) == rows


def went_back(end: End, why: str = FALSE_T, stop: str = "", lines: tuple[str, ...] = (B,),
              verify: tuple[str, ...] = (V_ROW,)) -> None:
    """The ending of UNDONE: today's words, and the row of the compare."""
    if stop:
        assert type(end.error).__name__ == stop
        assert end.err.count(undone(why)) == 1
    else:
        assert isinstance(end.error, ChangeError), end.error
        assert str(end.error) == undone(why)
        assert end.error.rolled_back is True
    assert end.res.why == undone(why)
    assert (end.res.state, end.res.timer, end.res.rolled_back, end.res.stopped) == ("rolled back", "confirmed", True, stop)
    assert counts(end) == (len(lines), 0, 0, len(lines))
    assert tail(end) == [*verify, *(f"[rollback] {x}" for x in lines), f"[compare] {CMP}", "[rollback] commit",
                         "[leave] exit configuration-mode"]


def done(end: End) -> None:
    assert end.error is None, end.error
    assert (end.res.state, end.res.timer, end.res.done, end.res.why) == ("done", "confirmed", True, "")


def refused_before(end: End, dev: Dev, message: str, total: int = 1) -> None:
    """SM2 or today's sentence: nothing is opened, read or sent. The last column of section 5."""
    told(end, message, "not made", "none")
    assert counts(end) == (0, 0, 0, total)
    assert (end.res.applied, end.res.lines, end.res.backup, end.rows) == ([], [], None, [])
    assert (dev.opened, dev.reads, dev.sent) == (0, [], [])


KI = KeyboardInterrupt
ROLL0 = "rollback 0"


def lost() -> ConnectionError:
    return ConnectionError("lost")


# --- the first place -----------------------------------------------------------------------------

def test_sx1_late_in_verify(dev: Dev, run: Run) -> None:
    end = run(reads(dev, 31))
    first_place(end, sm1a())
    assert dev.sent == GO + LEAVE
    assert (dev.opened, dev.closed) == (1, 1)
    assert ("Change on edge1: not rolled back, 1 of 1 apply lines went in, 0 warnings; rollback 0 of 1 went in, 1 not"
            " sent") == str(end.res)


@pytest.mark.parametrize("s", [29, 30])
def test_sx2_not_late(dev: Dev, run: Run, s: int) -> None:
    went_back(run(reads(dev, s)))
    assert dev.sent == GO + UNDO


@pytest.mark.parametrize(("s", "w"), [(0, 31), (31, 0)], ids=["wall", "steady"])
def test_sx3_one_clock_alone(dev: Dev, run: Run, s: int, w: int) -> None:
    first_place(run(reads(dev, s, w)), sm1a())
    assert dev.sent == GO + LEAVE


def test_sx4_wall_clock_set_back_late(dev: Dev, run: Run) -> None:
    first_place(run(reads(dev, 31, -3600)), sm1a())
    assert dev.sent == GO + LEAVE


def test_sx4_wall_clock_set_back_not_late(dev: Dev, run: Run) -> None:
    went_back(run(reads(dev, 29, -3600)))
    assert dev.sent == GO + UNDO


def test_sx5_wall_clock_set_forward(dev: Dev, run: Run) -> None:
    first_place(run(reads(dev, 0, 3600)), sm1a())
    assert dev.sent == GO + LEAVE


def test_sx6_no_revert_after_late(dev: Dev, run: Run) -> None:
    first_place(run(reads(dev, 571), after=None), sm1a(n=10), n=10)
    assert dev.sent == GO + LEAVE


def test_sx6_no_revert_after_not_late(dev: Dev, run: Run) -> None:
    went_back(run(reads(dev, 569), after=None))
    assert dev.sent == GO + UNDO
    assert dev.cc.startswith('commit confirmed 10 comment "bogolang ')


def test_sx7_error_before_any_read(dev: Dev, run: Run) -> None:
    end = run(raises(dev, KeyError("no such row"), 31))
    first_place(end, sm1a(unread("KeyError: 'no such row'")), verify=())
    assert dev.sent == BEFORE_V + LEAVE


def test_sx8_session_lost_at_the_read(dev: Dev, run: Run) -> None:
    dev.plan = {"V": [Do(ans=lost())], ROLL0: [Do(ans=lost())], "OUT": [Do(ans=lost())]}
    dev.waits = [Do(ans=lost())]
    end = run(reads(dev, 31))
    first_place(end, sm1a(unread("RuntimeError: lost")))
    assert dev.sent == [*GO, "WAIT", *LEAVE]
    assert [x[2] for x in of_section(end, "leave")] == ["failed", "failed"]
    assert [x.state for x in end.res.lines if x.text == V] == ["failed"]


def test_5b13_session_lost_at_the_read_and_not_late(dev: Dev, run: Run) -> None:
    """No case has a number for it: ruling 5b-13, and the note on SX8 in section 14."""
    dev.plan, dev.waits = {"V": [Do(ans=lost())]}, [Do(ans=lost())]
    first_place(run(reads(dev)), smb11(unread("RuntimeError: lost"), 1), why=SMB13)
    assert dev.sent == [*GO, "WAIT", *LEAVE]


def test_sx9_two_rollback_lines(dev: Dev, run: Run) -> None:
    first_place(run(reads(dev, 31), rollback=[D, B]), sm1a(), (D, B))
    assert dev.sent == GO + LEAVE


def test_sx10_two_verify_lines(dev: Dev, run: Run) -> None:
    first_place(run([reads(dev, 20, answer=True), reads(dev, 11)]), sm1a(), verify=(V_ROW, V_ROW))
    assert dev.sent == [*GO, V, *LEAVE]


def test_sx11_on_an_open_session(dev: Dev, run: Run) -> None:
    first_place(run(reads(dev, 31), target=dev.ssh(EDGE)), sm1a())
    assert dev.sent == GO + LEAVE
    assert (dev.opened, dev.closed) == (1, 0)


# --- the time counts from the sending ------------------------------------------------------------

def test_sx12_slow_commit_then_false(dev: Dev, run: Run) -> None:
    dev.plan = {"CC": [Do(70)]}
    first_place(run(reads(dev)), sm1a())
    assert dev.sent == GO + LEAVE


def test_sx13_slow_commit_then_true(dev: Dev, run: Run) -> None:
    dev.plan = {"CC": [Do(70)]}
    not_confirmed(run(reads(dev, answer=True)), sm5(), rows=[V_ROW, *LEAVE_ROWS])
    assert dev.sent == GO + LEAVE


def test_sx14_slow_commit_no_verify(dev: Dev, run: Run) -> None:
    dev.plan = {"CC": [Do(31)]}
    not_confirmed(run(), sm5(), rows=LEAVE_ROWS)
    assert dev.sent == BEFORE_V + LEAVE


def test_sx15_commit_and_verify_late_together(dev: Dev, run: Run) -> None:
    dev.plan = {"CC": [Do(20)]}
    first_place(run(reads(dev, 11)), sm1a())
    assert dev.sent == GO + LEAVE


def test_sx15_commit_and_verify_not_late(dev: Dev, run: Run) -> None:
    dev.plan = {"CC": [Do(20)]}
    went_back(run(reads(dev, 10)))
    assert dev.sent == GO + UNDO


@pytest.mark.parametrize("where", ["backup", A, "commit check"])
def test_sx16_time_before_the_sending_does_not_count(dev: Dev, run: Run, where: str) -> None:
    dev.plan = {where: [Do(31)]}
    went_back(run(reads(dev)))
    assert dev.sent == GO + UNDO


NOT_MADE = ("The change on edge1 was not made: the device did not complete the commit. Nothing was applied: the draft was"
            " emptied.")


def test_sx17_refused_commit(dev: Dev, run: Run) -> None:
    dev.plan = {"CC": [Do(40, ans="error: commit failed")]}
    end = run(reads(dev))
    told(end, NOT_MADE, "not made", "none")
    assert end.res.applied == []
    assert dev.sent == BEFORE_V + LEAVE


def test_sx18_refused_commit_and_a_stop(dev: Dev, run: Run) -> None:
    dev.plan = {"CC": [Do(ans="error: commit failed")], ROLL0: [Do(ans=KI())]}
    end = run(reads(dev))
    # `rollback 0` was stopped: not known to be emptied (DESIGN.md 91.22, 22, F3)
    held = NOT_MADE.replace(": the draft was emptied.", ". If the device still holds the draft and the lock, it frees them when "
                            "it ends the session.")
    told(end, sm4(held), "not made", "none", KEY)
    assert end.res.applied == []
    assert dev.sent == [*BEFORE_V, ROLL0, *LEAVE]


# --- the second place ----------------------------------------------------------------------------

def test_sx19_late_at_the_rollback_line(dev: Dev, run: Run) -> None:
    dev.plan = {B: [Do(31)]}
    end = run(reads(dev))
    second_place(end, sm1b())
    assert dev.sent == [*GO, B, CMP, *LEAVE]
    assert ("Change on edge1: not rolled back, 1 of 1 apply lines went in, 0 warnings; rollback 0 of 1 went in"
            ) == str(end.res)


@pytest.mark.parametrize(("s", "w"), [(0, 31), (31, 0)], ids=["wall", "steady"])
def test_sx20_one_clock_alone(dev: Dev, run: Run, s: int, w: int) -> None:
    dev.plan = {B: [Do(s, w)]}
    second_place(run(reads(dev)), sm1b())
    assert dev.sent == [*GO, B, CMP, *LEAVE]


def test_sx21_no_guard_between_two_lines(dev: Dev, run: Run) -> None:
    dev.plan = {D: [Do(31)]}
    second_place(run(reads(dev), rollback=[D, B]), sm1b(), (D, B))
    assert dev.sent == [*GO, D, B, CMP, *LEAVE]


def test_sx22_verify_and_line_late_together(dev: Dev, run: Run) -> None:
    dev.plan = {B: [Do(11)]}
    second_place(run(reads(dev, 20)), sm1b())
    assert dev.sent == [*GO, B, CMP, *LEAVE]


def test_sx22_verify_and_line_not_late(dev: Dev, run: Run) -> None:
    dev.plan = {B: [Do(1)]}
    went_back(run(reads(dev, 29)))
    assert dev.sent == GO + UNDO


@pytest.mark.parametrize("state", ["failed", "refused"])
def test_sx23_leaving_goes_wrong(dev: Dev, run: Run, state: str) -> None:
    dev.plan = {B: [Do(31)], ROLL0: [Do(ans=lost() if state == "failed" else "error: no")]}
    end = run(reads(dev))
    second_place(end, sm1b())
    assert dev.sent == [*GO, B, CMP, *LEAVE]
    assert [(x[1], x[2]) for x in of_section(end, "leave")] == [(ROLL0, state), (OUT[0], "taken")]


@pytest.mark.parametrize("state", ["failed", "refused"])
def test_sx24_leaving_goes_wrong_on_an_open_session(dev: Dev, run: Run, state: str) -> None:
    dev.plan = {B: [Do(31)], ROLL0: [Do(ans=lost() if state == "failed" else "error: no")]}
    end = run(reads(dev), target=dev.ssh(EDGE))
    second_place(end, sm1b())
    assert dev.sent == [*GO, B, CMP, *LEAVE]
    assert of_section(end, "leave")[0][2] == state
    assert dev.closed == 0


def test_sx25_slow_commit_of_the_rollback(dev: Dev, run: Run) -> None:
    dev.plan = {"commit": [Do(70)]}
    went_back(run(reads(dev)))
    assert dev.sent == GO + UNDO


# --- the endings of today that come first --------------------------------------------------------

def test_sx26_refused_line_comes_first(dev: Dev, run: Run) -> None:
    dev.plan = {B: [Do(31, ans="syntax error.")]}
    end = run(reads(dev))
    told(end, sm12(), "not rolled back", "runs")
    assert counts(end) == (0, 1, 0, 1)
    assert dev.sent == [*GO, B, *LEAVE]


def test_sx27_lost_session_comes_first(dev: Dev, run: Run) -> None:
    dev.plan = {B: [Do(31, ans=lost())]}
    told(run(reads(dev)), sm13(), "not rolled back", "runs")
    assert dev.sent == [*GO, B, *LEAVE]


def test_sx28_lost_at_the_commit_of_the_rollback(dev: Dev, run: Run) -> None:
    dev.plan = {"commit": [Do(ans=lost())]}
    told(run(reads(dev)), SM15, "not rolled back", "unsure")
    assert dev.sent == [*GO, B, CMP, "commit", *LEAVE]


# --- what the guard is for -----------------------------------------------------------------------

class Box(Dev):
    """A device with a list of commits and a timer. A line does its work when it arrives, and its answer may be slow."""

    OLD = frozenset({"system ntp server 192.0.2.10"})

    def __init__(self, clocks: Clocks) -> None:
        super().__init__(clocks)
        self.commits: list[frozenset[str]] = [self.OLD]  # the first is the active one
        self.draft = self.OLD
        self.ends: float | None = None
        self.old = self.OLD
        clocks.on_move = self.tick

    @property
    def active(self) -> frozenset[str]:
        return self.commits[0]

    def tick(self) -> None:
        if self.ends is not None and self.clocks.steady >= self.ends:
            self.ends = None
            clean = self.draft == self.active
            self.commits.insert(0, self.old)
            if clean:
                self.draft = self.active

    def default(self, cmd: str) -> str:
        word, _, rest = cmd.partition(" ")
        if cmd == CMP:
            rows = [f"+  {x}" for x in self.draft - self.active] + [f"-  {x}" for x in self.active - self.draft]
            return "\n".join(["[edit]", *rows]) if rows else ""
        if word == "set":
            self.draft |= {rest}
        elif word == "delete":
            self.draft -= {rest}
        elif word == "rollback":
            self.draft = self.commits[int(rest)]
        elif cmd == "commit" or cmd.startswith("commit confirmed"):
            self.ends = None
            if cmd != "commit":
                self.old, self.ends = self.active, self.clocks.steady + 60 * int(cmd.split()[2])
            self.commits.insert(0, self.draft)
        return super().default(cmd)


NEW = Box.OLD | {"system ntp server 192.0.2.123"}


@pytest.fixture
def box(dev: Dev, clocks: Clocks, monkeypatch: pytest.MonkeyPatch) -> Box:
    b = Box(clocks)
    monkeypatch.setattr(device, "ssh", b.ssh)
    return b


def test_sx29_the_timer_ended_during_verify(box: Box, run: Run) -> None:
    end = run(reads(box, 70))
    box.clocks.move(120)
    assert (box.active, end.res.rolled_back) == (Box.OLD, False)


def test_sx30_the_timer_ended_before_the_answer(box: Box, run: Run) -> None:
    box.plan = {"CC": [Do(70)]}
    end = run(reads(box))
    box.clocks.move(120)
    assert (box.active, end.res.rolled_back) == (Box.OLD, False)


@pytest.mark.parametrize("line", [B, D])
def test_sx31_a_rollback_in_time(box: Box, run: Run, line: str) -> None:
    end = run(reads(box, 10), rollback=[line])
    box.clocks.move(120)
    assert (box.active, end.res.rolled_back) == (Box.OLD, True)
    assert box.sent == [*GO, line, CMP, "commit", *OUT]


def test_sx32_late_and_the_timer_still_runs(box: Box, run: Run) -> None:
    end = run(reads(box, 45))
    assert (box.active, end.res.rolled_back) == (NEW, False)
    box.clocks.move(15)
    assert box.active == Box.OLD


# --- the confirm ---------------------------------------------------------------------------------

@pytest.mark.parametrize(("s", "w"), [(0, 31), (31, 0)], ids=["wall", "steady"])
def test_sx33_late_at_the_confirm(dev: Dev, run: Run, s: int, w: int) -> None:
    not_confirmed(run(reads(dev, s, w, True)), sm5(), rows=[V_ROW, *LEAVE_ROWS])
    assert dev.sent == GO + LEAVE


def test_sx34_confirm_in_time(dev: Dev, run: Run) -> None:
    done(run(reads(dev, 29, answer=True)))
    assert dev.sent == [*GO, "commit", *OUT]


def confirmed_late(end: End, message: str, stop: str = "", leave: list[str] | None = None) -> None:
    told(end, message, "in doubt", "unsure", stop)
    all_applied(end)
    assert counts(end) == (0, 0, 0, 1)
    assert of_section(end, "rollback", "confirm") == [("confirm", "commit", "taken", "")]
    assert end.res.backup is not None
    assert tail(end) == [V_ROW, "[confirm] commit", *(leave or LEAVE_ROWS[1:])]


def test_sx35_confirm_answered_too_late(dev: Dev, run: Run) -> None:
    dev.plan = {"commit": [Do(61)]}
    confirmed_late(run(reads(dev, answer=True)), sm6())
    assert dev.sent == [*GO, "commit", *OUT]


@pytest.mark.parametrize("s", [60, 31])
def test_sx36_confirm_answered_in_time(dev: Dev, run: Run, s: int) -> None:
    dev.plan = {"commit": [Do(s)]}
    done(run(reads(dev, answer=True)))
    assert dev.sent == [*GO, "commit", *OUT]


@pytest.mark.parametrize(("s", "w"), [(0, 61), (61, 0)], ids=["wall", "steady"])
def test_sx37_confirm_too_late_by_one_clock(dev: Dev, run: Run, s: int, w: int) -> None:
    dev.plan = {"commit": [Do(s, w)]}
    confirmed_late(run(reads(dev, answer=True)), sm6())


def test_sx38_slow_confirm_refused(dev: Dev, run: Run) -> None:
    dev.plan = {"commit": [Do(61, ans="error: no")]}
    told(run(reads(dev, answer=True)), SM11, "not confirmed", "runs")
    assert dev.sent == [*GO, "commit", *OUT]


def test_sx38_slow_confirm_lost(dev: Dev, run: Run) -> None:
    dev.plan = {"commit": [Do(61, ans=lost())]}
    told(run(reads(dev, answer=True)), SM10, "in doubt", "unsure")
    assert dev.sent == [*GO, "commit", *OUT]


# --- Ctrl+C --------------------------------------------------------------------------------------

def test_sx39_stop_in_verify_late(dev: Dev, run: Run) -> None:
    first_place(run(raises(dev, KI(), 31)), sm1a(STOPPED), stop=KEY, verify=())
    assert dev.sent == BEFORE_V + LEAVE


def test_sx40_stop_in_verify_not_late(dev: Dev, run: Run) -> None:
    went_back(run(raises(dev, KI(), 5)), STOPPED, KEY, verify=())
    assert dev.sent == BEFORE_V + UNDO


def test_sx41_stop_in_verify_then_a_slow_line(dev: Dev, run: Run) -> None:
    dev.plan = {B: [Do(31)]}
    second_place(run(raises(dev, KI(), 5)), sm1b(STOPPED), stop=KEY, verify=())
    assert dev.sent == [*BEFORE_V, B, CMP, *LEAVE]


def test_sx42_stop_while_leaving_the_first_place(dev: Dev, run: Run) -> None:
    dev.plan = {ROLL0: [Do(ans=KI())]}
    first_place(run(reads(dev, 31)), sm4(sm1a()), stop=KEY, leave=[LEAVE_ROWS[0], *LEAVE_ROWS])
    assert dev.sent == [*GO, ROLL0, *LEAVE]


def test_sx43_stop_while_leaving_the_second_place(dev: Dev, run: Run) -> None:
    dev.plan = {B: [Do(31)], "OUT": [Do(ans=KI())]}
    second_place(run(reads(dev)), sm4(sm1b()), stop=KEY, leave=LEAVE_ROWS * 2)
    assert dev.sent == [*GO, B, CMP, *LEAVE, *LEAVE]


def test_sx44_stop_while_leaving_after_sm5(dev: Dev, run: Run) -> None:
    dev.plan = {ROLL0: [Do(ans=KI())]}
    not_confirmed(run(reads(dev, 31, answer=True)), sm4(sm5()), KEY)
    assert dev.sent == [*GO, ROLL0, *LEAVE]


def test_sx44_stop_while_leaving_after_sm6(dev: Dev, run: Run) -> None:
    dev.plan = {"commit": [Do(61)], "OUT": [Do(ans=KI())]}
    confirmed_late(run(reads(dev, answer=True)), sm4(sm6()), KEY, [LEAVE_ROWS[1], *LEAVE_ROWS])
    assert dev.sent == [*GO, "commit", *OUT, *LEAVE]


def test_sx45_two_stops(dev: Dev, run: Run) -> None:
    dev.plan = {ROLL0: [Do(ans=SystemExit())]}
    first_place(run(raises(dev, KI(), 31)), sm4(sm1a(STOPPED), "SystemExit"), stop=KEY, out="SystemExit", verify=(),
                leave=[LEAVE_ROWS[0], *LEAVE_ROWS])


def test_sx46_stop_at_the_rollback_line(dev: Dev, run: Run) -> None:
    dev.plan = {B: [Do(31, ans=KI())]}
    told(run(reads(dev)), roll_stopped(), "not rolled back", "runs", KEY)
    assert dev.sent == [*GO, B, *LEAVE]


NOT_SENT_STOP = "not sent: the program was stopped"


def test_sx47_stop_while_the_clock_is_read_first_place(dev: Dev, run: Run) -> None:
    def test(show: Read) -> bool:
        show(NTP)
        dev.clocks.stop_next = True
        return False

    end = run(test)
    told(end, roll_stopped(), "not rolled back", "runs", KEY)
    assert of_section(end, "rollback") == [("rollback", B, "not sent", NOT_SENT_STOP)]
    assert dev.sent == GO + LEAVE


def arm(dev: Dev) -> Do:
    """The answer comes at once, and the next reading of W is a stop."""
    return Do(after=lambda: setattr(dev.clocks, "stop_next", True))


def test_sx64_stop_while_the_clock_is_read_after_the_confirm(dev: Dev, run: Run) -> None:
    dev.plan = {"commit": [arm(dev)]}
    told(run(reads(dev, answer=True)), SM9, "in doubt", "unsure", KEY)
    assert dev.sent == [*GO, "commit", *LEAVE]


def test_sx66_stop_while_the_clock_is_read_second_place(dev: Dev, run: Run) -> None:
    dev.plan = {"CMP": [arm(dev)]}
    end = run(reads(dev))
    told(end, roll_stopped(), "not rolled back", "runs", KEY)
    assert [x[:3] for x in of_section(end, "rollback", "compare")][1:] == [
        ("rollback", B, "taken"), ("compare", CMP, "taken")]
    assert counts(end) == (0, 0, 0, 1)
    assert dev.sent == [*GO, B, CMP, *LEAVE]


def test_sx65_stop_while_leaving_after_sma1(dev: Dev, run: Run) -> None:
    dev.plan = {"CMP": [Do(ans="")], ROLL0: [Do(ans=KI())]}
    second_place(run(reads(dev), rollback=[D]), sm4(sma1()), (D,), KEY, leave=[LEAVE_ROWS[0], *LEAVE_ROWS])
    assert dev.sent == [*GO, D, CMP, ROLL0, *LEAVE]


def test_sx65_stop_while_leaving_after_smb11(dev: Dev, run: Run) -> None:
    dev.plan = {"V": [late(120)], ROLL0: [Do(ans=KI())]}
    first_place(run(reads(dev), after=MIN10), sm4(smb11(NO_ANSWER)), why=SMB13, stop=KEY,
                leave=[LEAVE_ROWS[0], *LEAVE_ROWS])
    assert dev.sent == [*GO, "WAIT", ROLL0, *LEAVE]


def test_sx65_stop_while_leaving_after_smb12(dev: Dev, run: Run) -> None:
    dev.plan = {"V": [late(120)], ROLL0: [Do(ans=KI())]}
    not_confirmed(run(hides, after=MIN10), sm4(smb12()), KEY)
    assert dev.sent == [*GO, "WAIT", ROLL0, *LEAVE]


# --- dry run and replay --------------------------------------------------------------------------

def test_sx48_dry_run_reads_no_clock(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_DRY", "1")
    end = run(reads(dev), inside=lambda: dev.clocks.move(0, 3600))
    assert end.error is None
    assert end.out == (f"DRY RUN: change on edge1. Nothing is sent.\n  apply:\n    {A}\n"
                       '    commit confirmed 1 comment "bogolang <UTC time>"\n'
                       "  confirm:\n    commit\n  rollback:\n    rollback 1\n")
    assert end.res.state == "dry"
    assert (dev.opened, dev.sent) == (0, [])


@pytest.fixture
def replay(dev: Dev, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """`--replay`, with the real `ssh`. `_Live` still refuses. The folder has the backup only."""
    folder = tmp_path / "saved" / "edge1"
    folder.mkdir(parents=True)
    (folder / "show_configuration.txt").write_text("set version 26.2\n", encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "saved"))
    monkeypatch.setattr(device, "ssh", REAL_SSH)
    return folder


def save_ntp(replay: Path) -> None:
    (replay / "show_configuration_system_ntp.txt").write_text("server 192.0.2.10;\n", encoding="utf-8")


def test_sx49_sxa5_replay_not_late(dev: Dev, run: Run, replay: Path) -> None:
    save_ntp(replay)
    end = run(reads(dev))
    went_back(end)
    assert end.res.backup is None


def test_sx49_replay_late(dev: Dev, run: Run, replay: Path) -> None:
    save_ntp(replay)
    end = run(reads(dev, 31))
    dev.clocks.answered = dev.clocks.steady  # 5b-33: from the leave; the replay is not this false device
    first_place(end, sm1a(), backup=False)


# --- rollback 0 ----------------------------------------------------------------------------------

@pytest.mark.parametrize("line", ["rollback 0", "rollback  0", "rollback\t0", "rollback\u00a00", "  rollback 0  ",
                                  "rollback 0\r", "rollback 00", "rollback 000"])
def test_sx50_rollback_0_is_refused(dev: Dev, run: Run, line: str) -> None:
    refused_before(run(reads(dev), rollback=[line]), dev, sm2(line))


@pytest.mark.parametrize("lines", [[D, ROLL0], [ROLL0, D]], ids=["last", "first"])
def test_sx51_beside_another_line(dev: Dev, run: Run, lines: list[str]) -> None:
    refused_before(run(reads(dev), rollback=lines), dev, sm2(ROLL0), 2)


def test_sx52_line_made_from_a_value(dev: Dev, run: Run) -> None:
    n = 0
    refused_before(run(reads(dev), rollback=[f"rollback {n}"]), dev, sm2(ROLL0))


def test_sx52_value_of_two_lines(dev: Dev, run: Run) -> None:
    refused_before(run(reads(dev), rollback=[f"{D}\n{ROLL0}"]), dev, sm2(ROLL0), 2)


def test_sx53_in_a_dry_run(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_DRY", "1")
    end = run(reads(dev), rollback=[ROLL0])
    refused_before(end, dev, sm2(ROLL0))
    assert "DRY RUN" not in end.out + end.err


def test_sx53_in_a_replay(dev: Dev, run: Run, replay: Path) -> None:
    save_ntp(replay)
    refused_before(run(reads(dev), rollback=[ROLL0]), dev, sm2(ROLL0))


@pytest.mark.parametrize("line", [
    "rollback", "Rollback 0", "ROLLBACK 0", "rollback 0 # text", "rollback 0 /* text */", "rollback 0;",
    "rollback 0 | no-more", "rollback +0", 'rollback "0"', "rollback rescue",
    "rollback \u0660", "rollback \uff10", "rollback \uff11"])
def test_sx54_other_forms_keep_todays_sentence(dev: Dev, run: Run, line: str) -> None:
    refused_before(run(reads(dev), rollback=[line]), dev, bad_line("rollback", line))


@pytest.mark.parametrize("line", [B, "rollback 01", "rollback 2", "rollback 49", "rollback 50"])
def test_sx55_other_numbers_are_sent(dev: Dev, run: Run, line: str) -> None:
    went_back(run(reads(dev), rollback=[line]), lines=(line,))
    assert dev.sent == [*GO, line, CMP, "commit", *OUT]


@pytest.mark.parametrize(("apply", "rollback"), [(ROLL0, B), ("edit system", ROLL0)])
def test_sx56_apply_line_named_first(dev: Dev, run: Run, apply: str, rollback: str) -> None:
    refused_before(run(reads(dev), [apply], [rollback]), dev, bad_line("apply", apply))


def test_sx57_no_apply_line_live(dev: Dev, run: Run) -> None:
    refused_before(run(reads(dev), [], [ROLL0]), dev,
                   "The change on edge1 has no apply lines or no rollback lines. Nothing was sent.")


def test_sx57_no_apply_line_dry(dev: Dev, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_DRY", "1")
    refused_before(run(reads(dev), [], [ROLL0]), dev, sm2(ROLL0))


PROGRAM = in_main("""\
sw: Device = Device(name="edge1", ip=192.0.2.1, platform="junos")
change on sw:
    apply:
        set system ntp server 192.0.2.123
    rollback:
        rollback 0
    verify:
        "192.0.2.123" in show("configuration system ntp")
""")


def test_sx58_the_check_says_nothing(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": PROGRAM})
    assert b.ok
    assert show(b) == "(no messages)"


def test_sx60_a_whole_program_in_a_dry_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The program of the case. The file of the folder `conformance` itself belongs to the build."""
    for k in ("BOGO_REPLAY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_DRY", "1")
    b = make_build(tmp_path, {"main.bogo": PROGRAM})
    assert b.ok, show(b)
    p = run_prog(tmp_path)
    assert p.returncode != 0, p.stdout
    assert "ChangeError" in p.stderr and "Write `rollback 1`" in p.stderr, p.stderr
    assert "DRY RUN" not in p.stdout


def test_sx59_bogolangs_own_rollback_0_stays(dev: Dev, run: Run) -> None:
    dev.plan = {A: [Do(ans="syntax error.")]}
    told_refused = run(reads(dev))
    assert str(told_refused.error) == (f"The change on edge1 was not made: the device refused the line `{A}`. Nothing was"
                                       " applied: the draft was emptied.")
    assert dev.sent == [*BEFORE_V[:5], *LEAVE]


# --- nothing else moved --------------------------------------------------------------------------

NTP_LINE = "ntp server 192.0.2.123"


def cisco(platform: str) -> Device:
    return Device(name="edge1", ip=IP("192.0.2.1"), platform=platform)


def slow_status(dev: Dev, s: float) -> Check:
    def test(show: Read) -> bool:
        dev.clocks.move(s)
        show("ntp status")
        return False
    return test


@pytest.mark.parametrize("platform", ["iosxe", "nxos", "asa"])
def test_sx61_no_guard_without_a_timer(dev: Dev, run: Run, platform: str) -> None:
    end = run(slow_status(dev, 3600), [NTP_LINE], [f"no {NTP_LINE}"], cisco(platform), None)
    assert dev.cisco == ["configure terminal", NTP_LINE, "end", "configure terminal", f"no {NTP_LINE}", "end"]
    assert str(end.error) == undone()
    assert (end.res.state, end.res.rolled_back, dev.sent) == ("rolled back", True, [])


def test_sx62_the_guard_of_ios_keeps_its_words(dev: Dev, run: Run) -> None:
    end = run(slow_status(dev, 31), [NTP_LINE], [f"no {NTP_LINE}"], cisco("iosxe"))
    assert str(end.error) == (
        "The change on edge1 failed: the device's own timer of 1 minute(s) ran out before the change was confirmed, after all"
        " 1 apply lines went in, while the verify part was running. The device goes back to its configuration of before the"
        " change by itself. No rollback line was sent. Check the device now.")
    assert dev.cisco == ["configure terminal revert timer 1", NTP_LINE, "end"]


def test_sx62_rollback_0_on_iosxe_is_text(dev: Dev, run: Run) -> None:
    end = run(slow_status(dev, 0), [NTP_LINE], [ROLL0], cisco("iosxe"), None)
    assert dev.cisco == ["configure terminal", NTP_LINE, "end", "configure terminal", ROLL0, "end"]
    assert str(end.error) == undone()


A6, D6 = "set system ntp server 2001:db8::123", "delete system ntp server 2001:db8::123"
GO6 = [A6 if x == A else x for x in GO]


def test_sx63_ipv6_first_place(dev: Dev, run: Run) -> None:
    first_place(run(reads(dev, 31), [A6], [D6], EDGE6), sm1a(), (D6,))
    assert dev.sent == GO6 + LEAVE


def test_sx63_ipv6_second_place(dev: Dev, run: Run) -> None:
    dev.plan = {D6: [Do(31)]}
    second_place(run(reads(dev), [A6], [D6], EDGE6), sm1b(), (D6,))
    assert dev.sent == [*GO6, D6, CMP, *LEAVE]


def test_sx63_ipv6_late_at_the_confirm(dev: Dev, run: Run) -> None:
    not_confirmed(run(reads(dev, 31, answer=True), [A6], [D6], EDGE6), sm5(), rows=[V_ROW, *LEAVE_ROWS])
    assert dev.sent == GO6 + LEAVE


def test_sx63_ipv6_confirm_answered_too_late(dev: Dev, run: Run) -> None:
    dev.plan = {"commit": [Do(61)]}
    confirmed_late(run(reads(dev, answer=True), [A6], [D6], EDGE6), sm6())
    assert dev.sent == [*GO6, "commit", *OUT]


def test_sx63_ipv6_rollback_0(dev: Dev, run: Run) -> None:
    refused_before(run(reads(dev), [A6], [ROLL0], EDGE6), dev, sm2(ROLL0))


# --- A: the compare ------------------------------------------------------------------------------

@pytest.mark.parametrize("answer", ["", "[edit]", "error: x"])
def test_sxa1_no_difference(dev: Dev, run: Run, answer: str) -> None:
    dev.plan = {"CMP": [Do(ans=answer)]}
    second_place(run(reads(dev), rollback=[D]), sma1(), (D,))
    assert dev.sent == [*GO, D, CMP, *LEAVE]


@pytest.mark.parametrize("sign", ["-", "+", "!"])
def test_sxa2_a_difference(dev: Dev, run: Run, sign: str) -> None:
    dev.plan = {"CMP": [Do(ans=f"[edit system ntp]\n{sign}  server 192.0.2.123;")]}
    went_back(run(reads(dev), rollback=[D]), lines=(D,))
    assert dev.sent == [*GO, D, CMP, "commit", *OUT]


@pytest.mark.parametrize("differs", [True, False])
def test_sxa3_a_slow_compare(dev: Dev, run: Run, differs: bool) -> None:
    dev.plan = {"CMP": [Do(31, ans=None if differs else "")]}
    second_place(run(reads(dev)), sm1b() if differs else sma1())
    assert dev.sent == [*GO, B, CMP, *LEAVE]


def test_sxa4_the_compare_is_lost(dev: Dev, run: Run) -> None:
    dev.plan = {"CMP": [Do(ans=lost())]}
    end = run(reads(dev))
    told(end, sm13(), "not rolled back", "runs")
    assert end.res.rollback_went == 0
    assert dev.sent == [*GO, B, CMP, *LEAVE]


def test_sxa4_a_stop_at_the_compare(dev: Dev, run: Run) -> None:
    dev.plan = {"CMP": [Do(ans=KI())]}
    end = run(reads(dev))
    told(end, roll_stopped(), "not rolled back", "runs", KEY)
    assert end.res.rollback_went == 0
    assert dev.sent == [*GO, B, CMP, *LEAVE]


def test_sxa6_a_rollback_that_changes_nothing(box: Box, run: Run) -> None:
    end = run(reads(box, 10), rollback=["delete system ntp server 198.51.100.9"])
    box.clocks.move(120)
    assert (box.active, end.res.rolled_back) == (Box.OLD, False)
    assert str(end.error) == end.words(sma1())


def test_sxa7_no_compare_on_iosxe(dev: Dev, run: Run) -> None:
    run(slow_status(dev, 0), [NTP_LINE], [f"no {NTP_LINE}"], cisco("iosxe"), None)
    assert CMP not in dev.cisco + dev.sent + dev.reads


def test_sxa7_no_compare_more_in_a_good_change(dev: Dev, run: Run) -> None:
    end = run(reads(dev, answer=True))
    done(end)
    assert dev.sent == [*GO, "commit", *OUT]
    assert tail(end) == [V_ROW, "[confirm] commit", LEAVE_ROWS[1]]


# --- B1: the late device -------------------------------------------------------------------------

NO_ANSWER = unread("RuntimeError: no answer")


def test_sxb1_1_stop_during_the_read(dev: Dev, run: Run) -> None:
    dev.plan, dev.waits = {"V": [late(2, KI())]}, [Do(2)]
    end = run(reads(dev), after=MIN10)
    went_back(end, STOPPED, KEY)
    assert dev.sent == [*GO, "WAIT", *UNDO]
    assert [x.section for x in end.res.lines][-6:] == ["read", "verify", "rollback", "compare", "rollback", "leave"]


def test_sxb1_2_time_out_and_the_answer_comes(dev: Dev, run: Run) -> None:
    dev.plan, dev.waits = {"V": [late(120)]}, [Do(5)]
    went_back(run(reads(dev), after=MIN10), NO_ANSWER)
    assert dev.sent == [*GO, "WAIT", *UNDO]


def test_sxb1_3_the_refusal_is_read_at_its_own_line(dev: Dev, run: Run) -> None:
    dev.plan, dev.waits = {"V": [late(2, KI())], B: [Do(ans="syntax error.")]}, [Do(2)]
    end = run(reads(dev), after=MIN10)
    told(end, sm12(STOPPED, 10), "not rolled back", "runs", KEY)
    assert counts(end) == (0, 1, 0, 1)
    assert dev.sent == [*GO, "WAIT", B, *LEAVE]


@pytest.mark.parametrize("answer", [None, "syntax error."], ids=["would take B", "would refuse B"])
def test_sxb1_4_the_answer_never_comes(dev: Dev, run: Run, answer: str | None) -> None:
    dev.plan = {"V": [late(120)], B: [Do(ans=answer)]}
    first_place(run(reads(dev), after=MIN10), smb11(NO_ANSWER), why=SMB13)
    assert dev.sent == [*GO, "WAIT", *LEAVE]


def test_sxb1_5_stop_and_the_answer_never_comes(dev: Dev, run: Run) -> None:
    dev.plan = {"V": [late(2, KI())]}
    first_place(run(reads(dev), after=MIN10), smb11(STOPPED), why=SMB13, stop=KEY)
    assert dev.sent == [*GO, "WAIT", *LEAVE]


def test_sxb1_6_the_wait_makes_it_late(dev: Dev, run: Run) -> None:
    dev.plan, dev.waits = {"V": [late(10)]}, [Do(21)]
    first_place(run(reads(dev)), sm1a(NO_ANSWER))
    assert dev.sent == [*GO, "WAIT", *LEAVE]


def test_sxb1_6_the_wait_fits(dev: Dev, run: Run) -> None:
    dev.plan, dev.waits = {"V": [late(10)]}, [Do(15)]
    went_back(run(reads(dev)), NO_ANSWER)
    assert dev.sent == [*GO, "WAIT", *UNDO]


def test_sxb1_7_never_comes_and_late(dev: Dev, run: Run) -> None:
    dev.plan = {"V": [late(10)]}
    first_place(run(reads(dev)), sm1a(NO_ANSWER))
    assert dev.sent == [*GO, "WAIT", *LEAVE]


def test_sxb1_8_a_hidden_time_out_then_the_confirm(dev: Dev, run: Run) -> None:
    dev.plan, dev.waits = {"V": [late(120)]}, [Do(2)]
    done(run(hides, after=MIN10))
    assert dev.sent == [*GO, "WAIT", "commit", *OUT]


def test_sxb1_9_a_hidden_time_out_and_no_answer(dev: Dev, run: Run) -> None:
    dev.plan = {"V": [late(120)]}
    not_confirmed(run(hides, after=MIN10), smb12(), rows=[V_ROW, *LEAVE_ROWS])
    assert dev.sent == [*GO, "WAIT", *LEAVE]


def test_sxb1_10_the_wait_makes_the_confirm_late(dev: Dev, run: Run) -> None:
    dev.plan, dev.waits = {"V": [late(10)]}, [Do(21)]
    not_confirmed(run(hides), sm5(), rows=[V_ROW, *LEAVE_ROWS])
    assert dev.sent == [*GO, "WAIT", *LEAVE]


def test_sxb1_11_the_wait_stands_before_the_next_read(dev: Dev, run: Run) -> None:
    dev.plan, dev.waits = {"V": [late(120)]}, [Do(2)]
    went_back(run([hides, reads(dev)], after=MIN10), verify=(V_ROW, V_ROW))
    assert dev.sent == [*GO, "WAIT", V, *UNDO]


def test_sxb1_12_the_next_read_is_not_sent(dev: Dev, run: Run) -> None:
    dev.plan = {"V": [late(120)]}
    end = run([hides, reads(dev)], after=MIN10)
    first_place(end, smb11(unread(f"RuntimeError: {NOT_IN_STEP}")), why=SMB13)
    assert dev.sent == [*GO, "WAIT", *LEAVE]
    assert [x.state for x in end.res.lines if x.text == V] == ["failed"]
    assert of_section(end, "verify")[-1] == ("verify", "T", "not read", NOT_IN_STEP)


def test_sxb1_13_stop_in_the_wait_before_the_rollback(dev: Dev, run: Run) -> None:
    dev.plan, dev.waits = {"V": [late(120)]}, [Do(ans=KI())]
    end = run(reads(dev), after=MIN10)
    told(end, roll_stopped(NO_ANSWER, 10), "not rolled back", "runs", KEY)
    assert of_section(end, "rollback") == [("rollback", B, "not sent", NOT_SENT_STOP)]
    assert dev.sent == [*GO, "WAIT", *LEAVE]


def test_sxb1_14_stop_in_the_wait_before_the_confirm(dev: Dev, run: Run) -> None:
    dev.plan, dev.waits = {"V": [late(120)]}, [Do(ans=KI())]
    not_confirmed(run(hides, after=MIN10), smb12(), KEY, [V_ROW, *LEAVE_ROWS])
    assert dev.sent == [*GO, "WAIT", *LEAVE]


def test_sxb1_15_a_read_refused_by_bogolang(dev: Dev, run: Run) -> None:
    def test(show: Read) -> bool:
        return bool(show("version | save x"))

    end = run(test, after=MIN10)
    assert re.fullmatch(r"The change on edge1 failed: the verify line `T` could not be read \(PermissionError: .*\)\."
                        r" The rollback lines were sent\.", str(end.error))
    assert end.res.state == "rolled back"
    assert dev.sent == BEFORE_V + UNDO


@pytest.mark.parametrize(("error", "why", "stop"), [
    (KeyError("no such row"), unread("KeyError: 'no such row'"), ""), (KI(), STOPPED, KEY)], ids=["error", "stop"])
def test_sxb1_15_an_error_outside_a_read(dev: Dev, run: Run, error: BaseException, why: str, stop: str) -> None:
    went_back(run(raises(dev, error), after=MIN10), why, stop, verify=())
    assert dev.sent == BEFORE_V + UNDO


def test_sxb1_16_replay_with_no_saved_answer(dev: Dev, run: Run, replay: Path) -> None:
    end = run(reads(dev), after=MIN10)
    assert isinstance(end.error, ChangeError)
    assert (end.res.state, end.res.rolled_back) == ("rolled back", True)
    assert tail(end)[-4:] == [f"[rollback] {B}", f"[compare] {CMP}", "[rollback] commit", LEAVE_ROWS[1]]


def test_sxb1_18_stop_in_the_wait_before_the_next_read(dev: Dev, run: Run) -> None:
    dev.plan, dev.waits = {"V": [late(120)]}, [Do(ans=KI())]
    end = run([hides, reads(dev)], after=MIN10)
    told(end, smb11(STOPPED), "not rolled back", "runs", KEY)
    assert counts(end) == (0, 0, 1, 1)
    assert of_section(end, "rollback") == [("rollback", B, "not sent", SMB13)]
    assert dev.sent == [*GO, "WAIT", *LEAVE]
    assert tail(end) == [V_ROW, *LEAVE_ROWS]


def test_sxb1_19_two_hidden_time_outs(dev: Dev, run: Run) -> None:
    dev.plan, dev.waits = {"V": [late(120), late(120)]}, [Do(2), Do(2)]
    done(run([hides, hides], after=MIN10))
    assert dev.sent == [*GO, "WAIT", V, "WAIT", "commit", *OUT]


@pytest.mark.parametrize("comes", [True, False])
def test_sxb2_6_late_wins_over_no_answer(dev: Dev, run: Run, comes: bool) -> None:
    dev.plan, dev.waits = {"V": [late(120)]}, [Do(2) if comes else None]
    first_place(run(reads(dev)), sm1a(NO_ANSWER))
    assert dev.sent == [*GO, "WAIT", *LEAVE]


def test_sxb2_8_no_wait_on_iosxe(dev: Dev, run: Run) -> None:
    dev.plan = {"read": [Do(120, ans=TimeoutError("no answer"))]}
    end = run(slow_status(dev, 0), [NTP_LINE], [f"no {NTP_LINE}"], cisco("iosxe"), None)
    assert dev.cisco == ["configure terminal", NTP_LINE, "end", "configure terminal", f"no {NTP_LINE}", "end"]
    assert str(end.error) == undone(unread("TimeoutError: no answer"))  # the words of today on this platform
    assert dev.sent == []


# --- B1: the method (SXB1-17) --------------------------------------------------------------------

class Wire:
    """A connection that gives text at given times. Whatever is called on it besides `read_channel` is noted."""

    def __init__(self, clocks: Clocks, comes: list[tuple[float, str | BaseException]]) -> None:
        self.clocks, self.t0 = clocks, clocks.steady
        self.comes = comes
        self.other: list[str] = []
        self.turns = 0

    def read_channel(self) -> str:
        self.turns += 1
        assert self.turns < 2000, "the wait never ends"
        text = ""
        while self.comes and self.comes[0][0] <= self.clocks.steady - self.t0:
            what = self.comes.pop(0)[1]
            if isinstance(what, BaseException):
                raise what
            text += what
        return text

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: self.other.append(name)


Live = Callable[..., tuple[Any, Wire]]


@pytest.fixture
def live(dev: Dev, clocks: Clocks, monkeypatch: pytest.MonkeyPatch) -> Live:
    """The live transport of a session, on a false connection in place of the SSH package's own."""
    import netmiko

    from bogolang.secret import Secret

    def make(*comes: tuple[float, str | BaseException]) -> tuple[Any, Wire]:
        wire = Wire(clocks, list(comes))
        monkeypatch.setattr(netmiko, "ConnectHandler", lambda *a, **k: wire)
        monkeypatch.setattr(device, "_login", lambda d, ask=True: ("user", Secret("made-up"), None))
        monkeypatch.setattr(device, "_Live", REAL_LIVE)
        monkeypatch.setattr(time, "sleep", clocks.move)
        transport = REAL_SSH(EDGE)._t
        assert wire.turns == 0
        wire.other.clear()
        return transport, wire

    return make


def waited(live: Live, *comes: tuple[float, str | BaseException], unsure: bool = False) -> tuple[float, BaseException | None, Wire]:
    transport, wire = live(*comes)
    transport._unsure = unsure
    error: BaseException | None = None
    call = transport.catch_up  # a missing method is a failure here, and not an ending of the wait
    try:
        assert call() is None
    except (Exception, KeyboardInterrupt) as e:
        error = e
    assert wire.other == []
    assert transport._unsure is unsure
    return wire.clocks.steady - wire.t0, error, wire


@pytest.mark.parametrize("unsure", [False, True])
@pytest.mark.parametrize("text", ["server 192.0.2.10;\n\nadmin@edge1# ", "server 192.0.2.10;\n\nadmin@edge1> ",
                                  "server 192.0.2.10;\n\n{master:0}[edit]\nadmin@edge1# "])
def test_sxb1_17_the_prompt_comes(live: Live, text: str, unsure: bool) -> None:
    took, error, wire = waited(live, (2, text), unsure=unsure)
    assert error is None
    assert 2.9 <= took <= 3.4
    assert wire.comes == []


def test_sxb1_17_the_rest_of_a_cut_prompt(live: Live) -> None:
    took, error, _ = waited(live, (0, "st# "))
    assert error is None and 0.9 <= took <= 1.4


def test_sxb1_17_a_row_that_looks_like_a_prompt(live: Live) -> None:
    took, error, wire = waited(live, (0, "configuration>\n"), (0.5, "</rpc-reply>\n\nadmin@edge1# "))
    assert error is None and 1.4 <= took <= 1.9
    assert wire.comes == []


@pytest.mark.parametrize("comes", [[], [(0, "# ")], [(1, "server 192.0.2.10;\n")], [(29.5, "admin@edge1# ")]],
                         ids=["nothing", "a lone sign", "no prompt", "too near the end"])
def test_sxb1_17_no_prompt(live: Live, comes: list[tuple[float, str | BaseException]]) -> None:
    took, error, _ = waited(live, *comes)
    assert type(error) is TimeoutError and str(error) == "the device did not finish its answer"
    assert 29.9 <= took <= 30.3


@pytest.mark.parametrize("what", [OSError("lost"), KeyboardInterrupt()], ids=["error", "stop"])
def test_sxb1_17_errors_go_out_as_they_are(live: Live, what: BaseException) -> None:
    took, error, _ = waited(live, (1, what))
    assert error is what and took <= 1.2


def test_sxb1_17_on_a_replay_it_does_nothing(dev: Dev, run: Run, replay: Path) -> None:
    transport: Any = REAL_SSH(EDGE)._t
    before = dev.clocks.steady
    assert transport.catch_up() is None
    assert dev.clocks.steady == before
