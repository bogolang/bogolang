"""Independent tests of DESIGN.md 91.25: a stop (Ctrl+C) while a change on the IOS family ends. Cases IX1 to IX82.

Written from the contract before the code existed, by a worker that read neither `change.py` nor `device.py`. The false
devices are the `Box` and the `Finds` of `test_change_record_independent.py`, not edited. No socket, no device, no real
wait. This file holds the rig and the cases on a false session. `test_ios_stop_wire_independent.py` holds the cases that
need the package's own close, the ones compared with a golden, and the real key press.

A stop is placed as section 7.1 says. "In X": the false device raises it before any answer. "After X, k": it is raised at the
k-th Python line that runs in the package after the whole answer to X. The lines are counted with `sys.monitoring`, on
which `sys.settrace` itself stands: it can place two stops in one run. The first two lines of the call that leaves the
`with` statement are the limit IS-21 (e). They are never counted, but in IX77.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import sys
import time as real_time
from collections.abc import Callable, Iterator
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import CodeType, SimpleNamespace
from typing import Any

import pytest
import test_change_record_independent as rec  # the false devices, not edited

import bogolang
from bogolang import change, device
from bogolang.change import ChangeError, __bogo_change__, __bogo_result__
from bogolang.device import Device, Session
from bogolang.net import IP
from bogolang.units import Duration

REAL_SSH = device.ssh
PACKAGE = str(Path(bogolang.__file__).parent).lower()
RESULT = "_result"  # the private result of a change with no `as NAME` (90.44 B14)
Key = tuple[str, int]  # a line of the change, stripped, and which time it is sent
Stop = Callable[[], BaseException]
KI = "KeyboardInterrupt"

ENTER, ENTER5, END, CONFIRM = "configure terminal", "configure terminal revert timer 5", "end", "configure confirm"
A1, A2, A3 = "interface GigabitEthernet1", "description new", "no shutdown"
APPLY = [A1, " " + A2]
RB = ["no vlan 30", "no vlan 31", "no vlan 32"]
BACKUP, READ = "show running-config", "show clock"
INVALID, LATE, UNKNOWN = rec.INVALID, rec.CONFIRM_LATE, rec.UNKNOWN


# =============================================================================================
# Where a stop is placed
# =============================================================================================

class Steps:
    """Counts the lines of the package once it is on, and raises the stop at the k-th. `plan` holds (k, stop): the second
    pair is counted from the first stop. `skip` counts the lines of the way out that are the limit IS-21 (e)."""

    TOOL = 4

    def __init__(self, plan: list[tuple[int, Stop]], limit: bool, mark: Callable[[], None]) -> None:
        self.plan, self.limit, self.mark = list(plan), limit, mark
        self.on, self.count, self.skip, self.fired = False, 0, 0, 0

    def arm(self) -> None:
        if self.plan and not self.fired:
            self.on, self.count = True, 0

    def off(self) -> None:
        self.on = False

    def leave(self) -> None:
        self.skip = 0 if self.limit else 2

    def line(self, code: CodeType, number: int) -> object:
        if not code.co_filename.lower().startswith(PACKAGE):
            return sys.monitoring.DISABLE
        if self.skip:
            self.skip -= 1
            return None
        if not self.on:
            return None
        self.count += 1
        if self.count < self.plan[0][0]:
            return None
        stop = self.plan.pop(0)[1]()
        self.on, self.count, self.fired = bool(self.plan), 0, self.fired + 1
        self.mark()
        raise stop

    def __enter__(self) -> Steps:
        m = sys.monitoring
        m.use_tool_id(self.TOOL, "ios stop tests")
        m.register_callback(self.TOOL, m.events.LINE, self.line)
        m.set_events(self.TOOL, m.events.LINE)
        return self

    def __exit__(self, *a: object) -> None:
        m = sys.monitoring
        m.set_events(self.TOOL, 0)
        m.register_callback(self.TOOL, m.events.LINE, None)
        m.free_tool_id(self.TOOL)


class Clocks:
    """time.monotonic and clock.now_utc of `bogolang.change`. They stand still: only the device moves them."""

    def __init__(self) -> None:
        self.steady, self.wall = 5000.0, dt.datetime(2026, 11, 29, 8, 0, tzinfo=dt.timezone.utc)

    def move(self, s: float) -> None:
        self.steady += s
        self.wall += dt.timedelta(seconds=s)


# =============================================================================================
# The false devices
# =============================================================================================

@dataclass
class Plan:
    """What the device does at one line, by its text and which time it is sent. An error is raised after the line arrived."""

    raises: dict[Key, Stop] = field(default_factory=dict)
    never: dict[Key, Stop] = field(default_factory=dict)  # raised before the line is taken: it never arrives (IX82)
    refuse: dict[Key, str] = field(default_factory=dict)
    say: dict[Key, str] = field(default_factory=dict)
    before: dict[Key, str] = field(default_factory=dict)  # printed before the echo of the line
    prompt: dict[Key, str] = field(default_factory=dict)
    cost: dict[Key, float] = field(default_factory=dict)  # seconds before the answer is given
    close: Stop | None = None  # raised by the close of the session, once
    open: Stop | None = None


class Watch:
    """What both false devices share: the keys of the lines, the window of the stop, and where it came."""

    def __init__(self, plan: Plan, arm: Key | str | None, until: Callable[[str], bool]) -> None:
        self.plan, self.arm, self.until = plan, arm, until
        self.seen: dict[str, int] = {}
        self.clocks = Clocks()
        self.steps: Steps = None  # type: ignore[assignment]
        self.log: list[tuple[str, str]] = []  # ("line" | "read" | "close" | "write", text), in order
        self.first_at = -1  # the length of the log when the first stop came
        self.at = -1  # the length of the log when the last stop came
        self.rows_at: list[str] = []  # the commands of the record at that moment
        self.closed = 0
        self.answered: dt.datetime | None = None  # the wall clock when the entry was answered
        self.opened = 0

    def mark(self) -> None:
        self.at = len(self.log)
        self.first_at = self.at if self.first_at < 0 else self.first_at
        self.rows_at = [e.command for e in device._RECORD]

    def arrive(self, kind: str, text: str) -> Key:
        text = text.strip()
        self.seen[text] = self.seen.get(text, 0) + 1
        key = (text, self.seen[text])
        if self.until(text):
            self.steps.off()
        self.log.append((kind, text))
        return key

    def error(self, key: Key) -> BaseException | None:
        """The error of a line that arrived. A stop is marked; the window may open here (IX13, IX20, IX30)."""
        make = self.plan.raises.get(key)
        if make is None:
            return None
        self.clocks.move(self.plan.cost.get(key, 0))
        e = make()
        if not isinstance(e, Exception):
            self.mark()
        if key == self.arm:
            self.steps.arm()
        return e

    def answer(self, key: Key) -> None:
        self.clocks.move(self.plan.cost.get(key, 0))
        if key[0].startswith(ENTER) and self.answered is None:
            self.answered = self.clocks.wall

    def given(self, key: Key) -> None:
        if key == self.arm or (self.arm == "backup" and key[0] == BACKUP):
            self.steps.arm()

    def left(self) -> None:
        self.closed += 1
        self.log.append(("close", ""))
        if self.until("close"):
            self.steps.off()
        if self.plan.close is not None:
            e, self.plan.close = self.plan.close(), None
            if not isinstance(e, Exception):
                self.mark()
            raise e


class Dev(rec.Box):
    """The `Box`, which keeps a true mode and place, with the plan of one case."""

    def __init__(self, w: Watch) -> None:
        super().__init__()
        self.w = w
        self.shows[READ] = "09:00:00"

    def config_line(self, line: str) -> str:
        w, p = self.w, self.w.plan
        nxt = (line.strip(), w.seen.get(line.strip(), 0) + 1)
        if nxt in p.never:  # it never arrives, and the next one that arrives is the first
            self.handed = False
            raise p.never.pop(nxt)()
        key = w.arrive("line", line)
        text = key[0]
        self.fail = lambda *_: w.error(key)
        self.refuse = {text: p.refuse[key]} if key in p.refuse else {}
        self.say = {text: p.say[key]} if key in p.say else {}
        self.log_first = {text: p.before[key]} if key in p.before else {}
        self.prompt_for = lambda *_: p.prompt.get(key)
        w.answer(key) if key not in p.raises else None
        try:
            out = super().config_line(line)
        except BaseException:
            if text == END:  # it arrived: the device leaves configuration mode, though its answer was never read
                self.mode, self.stack = "exec", []
            raise
        w.given(key)
        return out

    def send(self, command: str, change: bool = False) -> str:
        key = self.w.arrive("read", command)
        self.fail = lambda *_: self.w.error(key)
        self.w.answer(key) if key not in self.w.plan.raises else None
        out = super().send(command, change)
        self.w.given(key)
        return out

    def close(self) -> None:
        super().close()
        self.w.left()


class Net(rec.Finds):
    """The package's real reading, writing and CLOSE over a false channel, with the plan of one case."""

    def __init__(self, w: Watch) -> None:
        super().__init__()
        self.w, self.key, self.boom = w, None, None  # type: Watch, Key | None, BaseException | None
        self.shows = {BACKUP: "hostname R1", READ: "09:00:00", "show version": "Version 17.3"}

    def device_write(self, out_data: str) -> None:
        w, text = self.w, out_data.strip()
        if not text or out_data.startswith("\x03") or text == "exit":
            w.log.append(("write", text or "\n"))
            super().device_write(out_data)
            return
        self.key = w.arrive("read" if text.startswith("show") else "line", text)
        self.boom = w.error(self.key)
        self.refuse = {text} if self.key in w.plan.refuse else set()
        w.answer(self.key) if self.boom is None else None
        super().device_write(out_data)

    def device_read(self) -> str:
        if self.boom is not None:
            e, self.boom, self.key = self.boom, None, None
            raise e
        out = super().device_read()
        if out and not self.queue and self.key is not None:
            key, self.key = self.key, None
            self.w.given(key)
        return out


# =============================================================================================
# One change
# =============================================================================================

@dataclass
class End:
    k: int
    error: BaseException | None
    err: str
    res: Any
    w: Watch
    dev: Any
    rows: list[tuple[str, bool, str]]
    fired: int
    session: Any
    stops: list[str]
    open: bool = False  # the session, when the change was over
    upto: int | None = None  # the length of the log when the change was over

    @property
    def after(self) -> list[str]:
        """What the device got after the last stop, the close of the package included."""
        assert self.w.at >= 0, "no stop came"
        return [("read: " if kind == "read" else "") + text for kind, text in self.w.log[self.w.at:self.upto]
                if kind != "close"]

    @property
    def shut(self) -> bool:
        return self.dev.transport.closed if isinstance(self.dev, Net) else self.w.closed >= 1

    @property
    def lines(self) -> list[str]:
        return [text for kind, text in self.w.log if kind == "line"]

    @property
    def short(self) -> str:
        r = self.res
        return f"{r.state} / {r.timer} / stopped={r.stopped!r} / after={self.after if self.w.at >= 0 else '-'} / why={r.why!r}"


def every_line(text: str) -> bool:
    return True


def lines_of_the_change(text: str) -> bool:
    return text.startswith("configure")


def first_rollback(text: str) -> bool:
    return text == RB[0]


def nothing_ends_it(text: str) -> bool:
    return False


class Rig:
    """A case with its defaults of section 7.1: R1, iosxe, 192.0.2.1, two apply lines, three rollback lines, one true
    `verify` line, one KeyboardInterrupt, no timer."""

    def __init__(self, tmp: Path, **base: Any) -> None:
        self.tmp, self.base = tmp, base

    def of(self, **kw: Any) -> Rig:
        return Rig(self.tmp, **{**self.base, **kw})

    @property
    def s(self) -> str:
        """STOP in the sentences."""
        return type(self.base.get("stop", KeyboardInterrupt)()).__name__

    def play(self, k: int = 0, **kw: Any) -> End:
        return play(self.tmp, k=k, **{**self.base, **kw})

    def sweep(self, **kw: Any) -> list[End]:
        got: list[End] = []
        for k in range(1, 5000):
            e = self.play(k, **kw)
            if not e.fired:
                break
            got.append(e)
        assert got, "no line of the package runs in this window"
        return got

    def said(self, **kw: Any) -> str:
        """The sentence of the same ending with no stop: IS-9 keeps its words."""
        e = self.play(0, **{"named": True, "later": None, **kw})
        assert isinstance(e.error, ChangeError), e.error
        assert e.err == "" or "The change on" not in e.err
        return str(e.error)


def one_change(tmp: Path, k: int = 0, *, platform: str = "iosxe", ip: str = "192.0.2.1", timer: int = 0,
         verify: str | None = "true", apply: list[str] = APPLY, rollback: list[str] = RB, plan: dict[str, Any] | None = None,
         arm: Key | str | None = None, until: Callable[[str], bool] = every_line, stop: Stop = KeyboardInterrupt,
         second: tuple[int, Stop] | None = None, named: bool = False, session: bool = False, limit: bool = False,
         begins: Stop | None = None, ends: Stop | None = None, wire: bool = False, replay: bool = False, dry: bool = False,
         serial: bool = False, start: dt.datetime | None = None, later: Callable[[End], None] | None = None) -> Iterator[End]:
    """One change, as the rewritten block drives it. begins, ends: raised by the program in the `apply` section, or at the
    very end of the block. later: what the program does after the stop, in the same settings."""
    w = Watch(Plan(**{x: (dict(y) if isinstance(y, dict) else y) for x, y in (plan or {}).items()}), arm, until)
    if start is not None:
        w.clocks.wall = start
    w.steps = Steps(([(k, stop)] if k else []) + ([second] if second and k else []), limit, w.mark)
    if second and not k:  # the first stop is the device's
        w.steps.plan = [second]
    d = Device(name="R1", ip=IP(ip), platform=platform)
    out, err = io.StringIO(), io.StringIO()
    error: BaseException | None = None
    session_: Any = None
    with pytest.MonkeyPatch.context() as mp:
        for name in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
            mp.delenv(name, raising=False)
        mp.setenv("BOGO_NOW", "2026-11-29T09:00:00+01:00")
        dev: Any = Net(w) if wire else Dev(w)
        if wire:
            rec._install(dev, tmp, mp)
            if serial:
                import keyring
                import netmiko

                mp.setattr(netmiko, "ConnectHandler", lambda **_: dev)
                mp.setattr(keyring, "get_password", lambda *_: None)
                session_ = device.serial("COM3", platform=platform, login="console")
                d = session_.device
        else:
            mp.setattr(device, "_RECORD", [])
            mp.setattr(sys, "argv", [str(tmp / "main.bogo")])
            mp.setattr(device, "_Live", refused)
            mp.setattr(device, "_login", refused)
            dev.name, dev.platform = d.name, d.platform

            def ssh(d_: Device, via: Device | None = None, **_: Any) -> Session:
                w.opened += 1
                if w.plan.open is not None:
                    raise w.plan.open()
                return Session(d_, dev)  # type: ignore[arg-type]

            mp.setattr(device, "ssh", ssh)
        mp.setattr(change, "time", SimpleNamespace(**{**vars(real_time), "monotonic": lambda: w.clocks.steady}))
        mp.setattr(change.clock, "now_utc", lambda: w.clocks.wall)
        if dry:
            mp.setenv("BOGO_DRY", "1")
        if replay:
            saved(tmp, mp, w)
        if session and session_ is None:
            session_ = device.ssh(d)
        w.closed, w.log[:] = 0, []

        def test(show: Callable[[str], Any]) -> bool:
            if verify in ("true", "false"):
                show(READ)
            if arm == "verify":
                w.steps.arm()
            return verify in ("true", "true with no read")

        def block(c: Any) -> None:
            try:
                if arm == "body":
                    w.steps.arm()
                c.section("apply")
                if begins is not None:
                    e = begins()
                    if not isinstance(e, Exception):
                        w.mark()
                    raise e
                for line in apply:
                    c.line(line)
                c.section("rollback")
                for line in rollback:
                    c.line(line)
                if verify is not None:
                    c.section("verify")
                    c.check(test, "the test")
                if ends is not None:
                    e = ends()
                    if not isinstance(e, Exception):
                        w.mark()
                    raise e
            finally:
                w.steps.leave()
                if arm == "out":
                    w.steps.arm()

        cm: Any = None
        res: Any = None
        target = session_ if session_ is not None else d
        revert = Duration(timer, "min") if timer else None
        with redirect_stdout(out), redirect_stderr(err), w.steps:
            try:
                if named:
                    with __bogo_result__() as res, __bogo_change__(target, revert, result=res) as c:
                        cm = c
                        block(c)
                else:
                    with __bogo_change__(target, revert) as c:
                        cm = c
                        block(c)
            except BaseException as e:
                error = e
            w.steps.off()
        if res is None and cm is not None:
            res = getattr(cm, RESULT)
        rows = [(e.command, e.ok, e.error) for e in device._RECORD]
        names = ([type(stop()).__name__] if k else []) + ([type(second[1]()).__name__] if second else [])
        end = End(k, error, err.getvalue(), res, w, dev, rows, w.steps.fired, session_, names)
        end.upto, end.open = len(w.log), not end.shut
        if later is not None and (end.fired or not k):
            later(end)
    yield end


def play(tmp: Path, k: int = 0, **kw: Any) -> End:
    """`one_change`, as a generator: Python then keeps the error being handled apart for each change. A stop raised in the
    last lines of an `except` block would else stay the context of every later error of the test run."""
    return next(one_change(tmp, k, **kw))


def refused(*a: object, **k: object) -> None:
    raise AssertionError("a real connection was attempted")


def saved(tmp: Path, mp: pytest.MonkeyPatch, w: Watch) -> None:
    """`--replay` on: Bogolang's own transport of the replay, with each line shown to the watch first."""
    folder = tmp / "replay" / "R1"
    if not folder.is_dir():
        folder.mkdir(parents=True)
        (folder / "show_running_config.txt").write_text("hostname R1\n", encoding="utf-8")
        (folder / "show_clock.txt").write_text("09:00:00\n", encoding="utf-8")
    mp.setenv("BOGO_REPLAY", str(folder.parent))
    mp.setattr(device, "ssh", REAL_SSH)
    real = {n: getattr(device._Replay, n) for n in ("config_line", "send", "close")}

    def passes(name: str, kind: str) -> Callable[..., Any]:
        def f(self: Any, text: str, *a: Any, **k: Any) -> Any:
            key = w.arrive(kind, text)
            on, w.steps.on = w.steps.on, False
            got = real[name](self, text, *a, **k)
            w.steps.on = on
            e = w.error(key)
            if e is not None:
                raise e
            w.answer(key)
            w.given(key)
            return got
        return f

    def close(self: Any) -> None:
        real["close"](self)
        w.left()

    mp.setattr(device._Replay, "config_line", passes("config_line", "line"))
    mp.setattr(device._Replay, "send", passes("send", "read"))
    mp.setattr(device._Replay, "close", close)


# =============================================================================================
# The sentences: section 6, and the ones of today
# =============================================================================================

NO_LINE = "No apply line was sent, so no rollback line was sent."
BY_HAND = " No timer was set on the device: check it by hand now."
SENT = " The rollback lines were sent."
IM11 = (" The session is still open, and the device may still be in configuration mode on it: close it before you go on.")
IM14 = " The apply lines may still be on the device."
VERIFY = "The change on R1 failed: the verify line `the test` is false."
TAIL5 = " The device's own timer was set: it goes back to its configuration of before the change within 5 minute(s)."
TAIL_CONFIRMED = " The device's timer was stopped by the confirmation: check it by hand now."
LOST_WHY = "The change on R1 failed: the program was stopped ({})."


def stopped(s: str = KI) -> str:
    return LOST_WHY.format(s)


def a2(s: str = KI) -> str:
    return f"The change on R1 was not made: the program was stopped ({s}) before anything was sent."


def e1(s: str = KI) -> str:
    return f"The change on R1 was not made: the program was stopped ({s}) while the session was opened. Nothing was sent."


def e3(s: str = KI) -> str:
    return f"The change on R1 was not made: the program was stopped ({s}) during the backup read. Nothing was sent."


def until_text(at: dt.datetime, now: dt.datetime, n: int = 5) -> str:
    """UNTIL, in the zone of this machine."""
    end = (at + dt.timedelta(seconds=n * 60 + 120)).astimezone()
    same = end.date() == now.astimezone().date()
    return end.strftime("%H:%M:%S UTC%:z" if same else "%Y-%m-%d %H:%M:%S UTC%:z")


def im10(e: End, at: dt.datetime | None = None) -> str:
    when = until_text(at or e.w.answered or e.w.clocks.wall, e.w.clocks.wall)
    return (f" It may still do so at about {when}. A change made on this device before then may be taken back: change nothing"
            " on it until then.")


def b4(e: End, timer: int, s: str = KI) -> str:
    enter = ENTER5 if timer else ENTER
    said = f"The change on R1 failed: the program was stopped at `{enter}` ({s}). {NO_LINE}"
    if timer:
        said += (" The device may have set its own timer: it would go back to its configuration of before the change within 5"
                 " minute(s), which is the same.") + im10(e)
    return said


def b5(timer: int, s: str = KI) -> str:
    return (f"The change on R1 failed: `{ENTER5 if timer else ENTER}` could not be sent (the program was stopped before it was"
            f" written, {s}). {NO_LINE}" + (" No timer was set by this change." if timer else ""))


def im4(s: str = KI) -> str:
    return f"The change on R1 failed: the program was stopped ({s}) before its first apply line was sent. {NO_LINE}"


def im5(e: End, s: str = KI) -> str:
    return (im4(s) + " The device's own timer was set: within 5 minute(s) it loads its configuration of before this change."
            + im10(e))


def im1(s: str = KI) -> str:
    return f"The change on R1 was made. The program was stopped ({s}) while Bogolang ended the change."


def im2(s: str = KI) -> str:
    return f"The change on R1 was made and confirmed. The program was stopped ({s}) while Bogolang ended the change."


IM3 = (f"The change on R1 failed: the device printed a refusal before `configure confirm` that cannot be tied to one line"
       f" ({INVALID}). THE ROLLBACK WAS NOT SENT (the program was stopped, KeyboardInterrupt, before it started). The device's"
       " timer was stopped by the confirmation: check it by hand now. The apply lines may still be on the device.")
IM12 = ("The change on R1 may be on the device: the program was stopped ({}) as the change ended, and Bogolang could not"
        " finish. Check the device now.")
IM13 = (f"{VERIFY} THE ROLLBACK MAY NOT HAVE GONE IN (the device printed a refusal before `configure confirm` that cannot be"
        f" tied to one line ({INVALID}); 3 of 3 rollback lines had been sent when it was seen). The program was stopped at"
        " `configure confirm` (KeyboardInterrupt): the device may have taken the confirmation, or it may go back to its"
        " configuration of before the change within 5 minute(s). Check the device now.")


def c6(s: str = KI) -> str:
    return (f"The change on R1 was sent, but the program was stopped at `configure confirm` ({s}). The device may have taken the"
            " confirmation, or it may go back to its configuration of before the change within 5 minute(s). Check the device"
            " now.")


def c7(s: str = KI) -> str:
    return (f"The change on R1 was not confirmed: `configure confirm` could not be sent (the program was stopped before it was"
            f" written, {s}). The device's own timer is set: it goes back to its configuration of before the change within 5"
            " minute(s).")


def r8(why: str = VERIFY, s: str = KI) -> str:
    return (f"{why}{SENT} The program was stopped at `configure confirm` ({s}): the device may have taken the confirmation, or"
            " within 5 minute(s) it loads its configuration of before the change, which is the same state.")


def r9(why: str = VERIFY, s: str = KI) -> str:
    return (f"{why}{SENT} `configure confirm` could not be sent (the program was stopped before it was written, {s}). The"
            " device's timer could not be stopped: within 5 minute(s) it loads its configuration of before the change, which is"
            " the same state.")


def r17(why: str, n: int, timer: int, s: str = KI, m: int = 3, tail: str = "", last: str = IM14) -> str:
    return (f"{why} THE ROLLBACK WAS STOPPED ({s}): {n} of {m} rollback lines were sent."
            f"{tail or (TAIL5 if timer else BY_HAND)}{last}")


def r18(why: str, second: str, timer: int) -> str:
    return (f"{why} THE ROLLBACK WAS NOT SENT (a second stop, {second}, came before it started)."
            f"{TAIL5 if timer else BY_HAND}")


# =============================================================================================
# What is looked at in every case
# =============================================================================================

Check = Callable[[End], None]


def whole(e: End, state: str, timer: str, why: str | set[str], *, printed: bool = True, stop: str = "",
          raised: str = "", maybe_lost: bool = False) -> None:
    """The result, the sentence, what the caller sees, and the close of a session Bogolang opened (7.1)."""
    r = e.res
    first = stop or (e.stops[0] if e.stops else KI)
    raised = raised or (e.stops[-1] if e.stops else KI)
    assert (r.state, r.timer, r.rolled_back, r.stopped) == (state, timer, state == "rolled back", first), e.short
    assert (r.done, r.dry) == (state == "done", state == "dry")
    whys = {why} if isinstance(why, str) else why
    assert r.why in whys, f"{e.short}\n  wanted {sorted(whys)}"
    said = [x for x in e.err.splitlines() if x.startswith("The change ")]
    if maybe_lost and not said:
        LOST.append(e.k)
    else:
        assert said == ([r.why] if printed else []), (said, e.short)
    assert type(e.error).__name__ == raised, repr(e.error)
    assert e.open is (e.session is not None), "the session Bogolang opened was not closed, or that of the program was"


LOST: list[int] = []  # the k of a second stop that lost the sentence (IS-21 a)


def no_line(e: End) -> None:
    assert e.after == [], e.short


def rolls(e: End, timer: int = 0, rollback: list[str] = RB) -> None:
    """7.1: a cancel key when a line was cut, `end` when the session stands in configuration mode, `configure terminal`,
    the rollback lines, `end`, and with a timer `configure confirm`. Nothing else."""
    after = list(e.after)
    if after[:1] == ["\x03"]:
        after.pop(0)
    tail = [*[x.strip() for x in rollback], END] + ([CONFIRM] if timer else [])
    assert after[-len(tail):] == tail, e.short
    assert after[:-len(tail)] in ([], [END], [ENTER], [END, ENTER]), e.short
    if isinstance(e.dev, Dev):  # the entry is never sent inside configuration mode, and the lines arrive at its top
        came = [(x.strip(), p) for x, p in e.dev.arrived]
        assert all("(config" not in p for x, p in came if x == ENTER), came
        assert (rollback[0], "R1(config)#") in came, came


def rolled(timer: int, *whys: str) -> Check:
    """The rollback after the first stop went in whole (R1, R2)."""
    def check(e: End) -> None:
        whole(e, "rolled back", "confirmed" if timer else "none", {w + SENT for w in whys})
        rolls(e, timer)
        assert (e.res.rollback_went, e.res.rollback_refused, e.res.rollback_not_sent) == (3, 0, 0)
    return check


def quiet(state: str, timer: str, why: str | set[str] | Callable[[End], str], **kw: Any) -> Check:
    """An ending after which nothing is written."""
    def check(e: End) -> None:
        whole(e, state, timer, why(e) if callable(why) else why, **kw)
        no_line(e)
    return check


def cut(n: int, timer: int, *whys: str, **kw: Any) -> Check:
    """R17: the rollback had begun, and the stop cut it after n of its lines."""
    t = "confirmed" if kw.get("tail") == TAIL_CONFIRMED else "runs" if timer else "none"
    return quiet("not rolled back", t, {r17(w, n, timer, **kw) for w in whys})


def any_of(*checks: Check) -> Check:
    def check(e: End) -> None:
        said = []
        for c in checks:
            try:
                return c(e)
            except AssertionError as x:
                said.append(str(x).splitlines()[0])
        raise AssertionError(" | ".join(said))
    return check


def table(ends: list[End]) -> str:
    """The endings of a sweep, the same ones in a row put together."""
    rows: list[list[Any]] = []
    for e in ends:
        if rows and rows[-1][2] == e.short:
            rows[-1][1] = e.k
        else:
            rows.append([e.k, e.k, e.short])
    return "\n".join(f"  k {a} to {b}: {x}" for a, b, x in rows)


def forms(ends: list[End], *checks: Check, first: int = 0) -> None:
    """Section 7.1, "Two forms": the forms come in this order, one never comes back, and the last one comes at least once.
    first: at least so many k in the first form."""
    at, seen = 0, [0] * len(checks)
    for e in ends:
        errors = []
        for j in range(at, len(checks)):
            try:
                checks[j](e)
            except AssertionError as x:
                errors.append(f"form {'ABC'[j]}: {str(x)[:700]}")
                continue
            at = j
            seen[j] += 1
            break
        else:
            pytest.fail(f"k = {e.k} of {len(ends)} is no form that may come there:\n" + "\n".join(errors)
                        + f"\nall:\n{table(ends)}", pytrace=False)
    assert seen[-1], f"the last form never came:\n{table(ends)}"
    assert seen[0] >= first, f"the first form came {seen[0]} times:\n{table(ends)}"


def unsaid(ends: list[End], named: bool = False) -> list[End]:
    """IS-21 (l): one stop can take the place of the error of a made ending. Then the sentence is not printed and `stopped`
    is empty, at one k, and at one more with `as NAME`. Such an ending comes back with these two put right, so that `forms`
    looks at all the rest of it: state, timer, `why`, lines, the caller and the close."""
    got, lost = [], []
    for e in ends:
        if e.res.stopped == "":
            lost.append(e.k)
            assert "The change " not in e.err, (e.k, e.err)
            fields = ("state", "timer", "done", "dry", "rolled_back", "why")
            res = SimpleNamespace(**{f: getattr(e.res, f) for f in fields}, stopped=e.stops[0])
            e = replace(e, res=res, err=e.res.why + chr(10))
        got.append(e)
    assert len(lost) <= (2 if named else 1), f"IS-21 (l): {lost}"
    return got


def each(ends: list[End], check: Check) -> None:
    forms(ends, check)


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    LOST.clear()
    yield Rig(tmp_path)


KEYS = {"plan": {"raises": {}}}
T = pytest.mark.parametrize("t", [0, 5], ids=["T0", "T5"])
OTHERS = pytest.mark.parametrize("platform", ["nxos", "asa"])


def raises(key: Key, what: Stop = KeyboardInterrupt, **more: Any) -> dict[str, Any]:
    return {"raises": {key: what}, **more}


def enter(t: int) -> Key:
    return (ENTER5 if t else ENTER, 1)


def back(t: int) -> Key:
    """The entry of the rollback."""
    return (ENTER, 1 if t else 2)


# =============================================================================================
# Before the first apply line (IX1 to IX13)
# =============================================================================================

def test_ix1_before_the_session_opens(rig: Rig) -> None:
    e = rig.play(begins=KeyboardInterrupt)
    r = e.res
    assert (r.state, r.timer, r.stopped, r.why) == ("not made", "none", KI, a2())
    assert e.err == "" and e.w.log == [] and e.w.opened == 0 and isinstance(e.error, KeyboardInterrupt)


def test_ix2_no_verify_until_the_first_line(rig: Rig) -> None:
    left_open = []
    for e in rig.sweep(verify=None, arm="body", until=lines_of_the_change):
        r = e.res
        assert (r.state, r.timer, r.stopped) == ("not made", "none", KI), e.short
        assert r.why in {a2(), e1(), e3(), b5(0)}, e.short
        assert e.err == (r.why + "\n" if r.why == b5(0) else "")
        assert e.lines == [] and isinstance(e.error, KeyboardInterrupt)
        assert [x for x in e.after if x != "read: " + BACKUP] == []
        if e.w.opened and not e.w.closed:
            left_open.append(e.k)
    assert len(left_open) <= 3, f"IS-21 (i): only before the change holds the session: {left_open}"


@T
def test_ix3_ix4_before_the_entry_line(rig: Rig, t: int) -> None:
    before = any_of(quiet("not made", "none", {a2(), e3()}, printed=False), quiet("not made", "none", b5(t)))
    each(rig.sweep(timer=t, arm="backup", until=lines_of_the_change), before)


@T
def test_ix5_ix6_in_the_entry_line(rig: Rig, t: int) -> None:
    e = rig.play(timer=t, plan=raises(enter(t)))
    quiet("not made", "unsure" if t else "none", b4(e, t))(e)
    assert e.lines == [enter(t)[0]]


def ix7(rig: Rig, t: int = 0, **kw: Any) -> list[End]:
    """IX7 and IX8: the entry was answered, and no apply line went."""
    s = rig.s
    ends = rig.sweep(timer=t, arm=enter(t), **kw)
    forms(ends, quiet("not made", "unsure" if t else "none", lambda e: b4(e, t, s)),
          quiet("not made", "runs" if t else "none", lambda e: im5(e, s) if t else im4(s)))
    assert all(e.lines == [enter(t)[0]] for e in ends)
    return ends


@T
def test_ix7_ix8_after_the_entry_line(rig: Rig, t: int) -> None:
    ix7(rig, t)


def test_ix9_after_the_entry_line_with_no_verify(rig: Rig) -> None:
    ix7(rig, verify=None)


@OTHERS
def test_ix10_after_the_entry_line_on_the_others(rig: Rig, platform: str) -> None:
    ix7(rig.of(platform=platform))


def test_ix11_the_entry_refused_by_a_mark(rig: Rig) -> None:
    kw: dict[str, Any] = {"plan": {"refuse": {enter(0): INVALID}}}
    ends = rig.sweep(arm=enter(0), **kw)
    forms(ends, quiet("not made", "none", b4(ends[0], 0)), quiet("not made", "none", rig.said(**kw)))


def test_ix12_the_entry_refused_by_its_prompt(rig: Rig) -> None:
    kw: dict[str, Any] = {"timer": 5, "plan": {"prompt": {enter(5): "R1#"}}}
    ends = rig.sweep(arm=enter(5), **kw)
    forms(ends, quiet("not made", "unsure", lambda e: b4(e, 5)), quiet("not made", "unsure", rig.said(**kw)))


@T
def test_ix13_the_entry_with_no_answer_in_time(rig: Rig, t: int) -> None:
    late = f"the device did not give its prompt back within 120 seconds after `{enter(t)[0]}`"
    kw: dict[str, Any] = {"timer": t, "plan": raises(enter(t), lambda: TimeoutError(late))}
    timer = "unsure" if t else "none"
    ends = rig.sweep(arm=enter(t), **kw)
    forms(ends, quiet("not made", timer, lambda e: b4(e, t)), quiet("not made", timer, rig.said(**kw)))


# =============================================================================================
# The apply part (IX14 to IX22, IX80, IX75)
# =============================================================================================

@T
def test_ix14_ix15_in_the_first_apply_line(rig: Rig, t: int) -> None:
    e = rig.play(timer=t, plan=raises((A1, 1)))
    rolled(t, stopped())(e)
    assert e.after[0] == END, e.after  # the session stands in configuration mode


@pytest.mark.parametrize("verify", [None, "true"], ids=["no-verify", "verify"])
def test_ix16_after_the_last_apply_line(rig: Rig, verify: str | None) -> None:
    """The contract names the block with no `verify`. Row 18 of 5.1 is the same with one, so both are looked at."""
    each(rig.sweep(verify=verify, arm=(A2, 1)), rolled(0, stopped()))


def refused_line(rig: Rig, **kw: Any) -> str:
    """WHY of a refused second apply line, in the words of today."""
    return rig.said(plan={"refuse": {(A2, 1): INVALID}}, **kw).removesuffix(SENT)


def test_refused_line_keeps_its_words(rig: Rig) -> None:
    assert refused_line(rig, verify=None) == (f"The change on R1 failed: the device refused the apply line `description new` "
                                              f"({INVALID}). 1 of 2 apply lines went in before it.")


@pytest.mark.parametrize("platform", ["iosxe", "nxos", "asa"])
def test_ix17_ix18_no_verify_and_a_refused_line(rig: Rig, platform: str) -> None:
    rig = rig.of(platform=platform, verify=None)
    whys = (stopped(), refused_line(rig))
    forms(rig.sweep(arm=(A2, 1), until=first_rollback, plan={"refuse": {(A2, 1): INVALID}}),
          rolled(0, *whys), cut(0, 0, *whys), first=1)


@T
def test_ix19_in_the_verify_read(rig: Rig, t: int) -> None:
    rolled(t, stopped())(rig.play(timer=t, plan=raises((READ, 1))))


def two_stops(e: End) -> None:
    assert isinstance(e.error, SystemExit), repr(e.error)


def ix20(rig: Rig, t: int = 0) -> list[End]:
    """A KeyboardInterrupt in an apply line, then a SystemExit at the k-th line after it."""
    def a(e: End) -> None:  # the second stop came before the first was noted: IS-21 (a)
        two_stops(e)
        rolls(e, t)
        whole(e, "rolled back", "confirmed" if t else "none", {stopped() + SENT, stopped("SystemExit") + SENT},
              stop=e.res.stopped, raised="SystemExit", maybe_lost=True)
        assert e.res.stopped in (KI, "SystemExit"), e.short

    def b(e: End) -> None:
        two_stops(e)
        no_line(e)
        whole(e, "not rolled back", "runs" if t else "none",
              {r18(stopped(), "SystemExit", t), r17(stopped(), 0, t, "SystemExit")}, stop=KI, raised="SystemExit",
              maybe_lost=True)

    ends = rig.sweep_second(timer=t, plan=raises((A1, 1)), arm=(A1, 1), until=first_rollback)
    forms(ends, a, b)
    assert len(LOST) <= 3, f"the sentence is lost for more than a few k: {LOST}"
    return ends


def sweep_second(self: Rig, **kw: Any) -> list[End]:
    """The first stop is the device's. The second, a SystemExit, comes at each k after it."""
    got: list[End] = []
    for k in range(1, 5000):
        e = self.play(0, second=(k, SystemExit), **kw)
        if not e.fired:
            break
        e.k = k
        got.append(e)
    assert got, "no line of the package runs in this window"
    return got


Rig.sweep_second = sweep_second  # type: ignore[attr-defined]


@T
def test_ix20_ix21_a_second_stop_before_the_rollback(rig: Rig, t: int) -> None:
    ix20(rig, t)


def test_ix22_a_second_stop_with_no_verify(rig: Rig) -> None:
    ix20(rig.of(verify=None))


def test_ix71_no_rollback_line_once_the_first_stop_is_held(rig: Rig) -> None:
    for e in ix20(rig.of(platform="nxos", verify=None)):
        sent = any(x in e.after for x in RB)
        if e.res.stopped == KI:
            assert not sent, e.short
        if sent:  # IF53: the first stop is noted before the row of its line is made
            assert f"[apply] {A1}" not in e.w.rows_at, (e.k, e.w.rows_at)


@pytest.mark.parametrize("verify", ["true", None], ids=["verify", "no-verify"])
@T
def test_ix75_in_the_end_after_the_apply_lines(rig: Rig, t: int, verify: str | None) -> None:
    rolled(t, stopped())(rig.play(timer=t, verify=verify, plan=raises((END, 1))))


def test_ix80_before_the_second_apply_line(rig: Rig) -> None:
    each(rig.sweep(arm=(A1, 1)), rolled(0, stopped()))


# =============================================================================================
# The way out of a change that is made, and its confirmation (IX23 to IX35)
# =============================================================================================

def ix23(rig: Rig, **kw: Any) -> list[End]:
    ends = rig.sweep(arm="out", **kw)
    each(ends, quiet("done", "none", im1(rig.s), printed=False))
    return ends


def test_ix23_on_the_way_out(rig: Rig) -> None:
    ix23(rig)


def test_ix24_no_verify_after_the_end_of_the_apply_lines(rig: Rig) -> None:
    forms(rig.sweep(verify=None, arm=(END, 1), until=nothing_ends_it), rolled(0, stopped()),
          quiet("done", "none", im1(), printed=False))


def test_if56_an_answer_that_was_not_judged_is_never_taken(rig: Rig) -> None:
    """IF56: IX24 with its answer replaced by a refusal: never `done`."""
    plan = {"refuse": {(END, 1): INVALID}}
    for e in rig.sweep(verify=None, arm=(END, 1), until=nothing_ends_it, plan=plan):
        assert e.res.state in ("rolled back", "not rolled back"), e.short


@OTHERS
def test_ix25_on_the_way_out_on_the_others(rig: Rig, platform: str) -> None:
    ix23(rig.of(platform=platform))


def ix26(rig: Rig, **kw: Any) -> list[End]:
    ends = rig.sweep(timer=5, arm="out", **kw)
    each(ends, quiet("not confirmed", "runs", c7(rig.s)))
    return ends


def test_ix26_before_the_confirmation(rig: Rig) -> None:
    ix26(rig)


def test_ix27_in_the_confirmation(rig: Rig) -> None:
    quiet("in doubt", "unsure", c6())(rig.play(timer=5, plan=raises((CONFIRM, 1))))


def ix28(rig: Rig, **kw: Any) -> list[End]:
    s = rig.s
    ends = rig.sweep(timer=5, arm=(CONFIRM, 1), until=nothing_ends_it, **kw)
    forms(ends, quiet("in doubt", "unsure", c6(s)), quiet("done", "confirmed", im2(s), printed=False))
    return ends


def test_ix28_after_the_confirmation_was_taken(rig: Rig) -> None:
    ix28(rig)


@pytest.mark.parametrize("named", [False, True], ids=["plain", "as-name"])
def test_ix29_after_the_confirmation_was_refused(rig: Rig, named: bool) -> None:
    kw: dict[str, Any] = {"timer": 5, "named": named, "plan": {"refuse": {(CONFIRM, 1): INVALID}}}
    forms(unsaid(rig.sweep(arm=(CONFIRM, 1), until=nothing_ends_it, **kw), named), quiet("in doubt", "unsure", c6()),
          quiet("not confirmed", "runs", rig.said(**kw)))


CLOSED = "the session is closed"
UNCLEAR: dict[str, dict[str, Any]] = {
    "IX30": raises((CONFIRM, 1), lambda: TimeoutError(LATE)),
    "IX31": {"say": {(CONFIRM, 1): UNKNOWN}},
    "IX32": raises((CONFIRM, 1), lambda: OSError(CLOSED)),
}


def unclear(rig: Rig, case: str, named: bool = False) -> list[End]:
    kw: dict[str, Any] = {"timer": 5, "plan": UNCLEAR[case], "named": named}
    said = rig.said(**{**kw, "session": False})
    ends = rig.sweep(arm=(CONFIRM, 1), until=nothing_ends_it, **kw)
    forms(unsaid(ends, named), quiet("in doubt", "unsure", c6()), quiet("in doubt", "unsure", said))
    return ends


@pytest.mark.parametrize("named", [False, True], ids=["plain", "as-name"])
@pytest.mark.parametrize("case", UNCLEAR)
def test_ix30_to_ix32_an_unclear_confirmation(rig: Rig, case: str, named: bool) -> None:
    unclear(rig, case, named)


@pytest.mark.parametrize("named", [False, True], ids=["plain", "as-name"])
def test_ix33_the_time_is_out_before_the_confirmation(rig: Rig, named: bool) -> None:
    kw: dict[str, Any] = {"timer": 5, "named": named, "plan": {"cost": {(READ, 1): 271.0}}}
    forms(unsaid(rig.sweep(arm="out", until=nothing_ends_it, **kw), named), quiet("not confirmed", "runs", c7()),
          quiet("not confirmed", "runs", rig.said(**kw)))


BEFORE_CONFIRM: dict[str, Any] = {"timer": 5, "plan": {"before": {(CONFIRM, 1): INVALID}}}


def confirm_refusal(rig: Rig) -> str:
    return rig.said(**BEFORE_CONFIRM).removesuffix(SENT)


def test_ix34_a_refusal_printed_before_the_confirmation(rig: Rig) -> None:
    b = any_of(quiet("not rolled back", "confirmed", IM3), cut(0, 5, confirm_refusal(rig), tail=TAIL_CONFIRMED))
    forms(rig.sweep(arm=(CONFIRM, 1), until=lambda x: x == ENTER, **BEFORE_CONFIRM), quiet("in doubt", "unsure", c6()), b)


def test_ix35_in_the_entry_of_the_rollback_after_it(rig: Rig) -> None:
    plan = {**BEFORE_CONFIRM["plan"], **raises(back(5))}
    cut(0, 5, confirm_refusal(rig), tail=TAIL_CONFIRMED)(rig.play(timer=5, plan=plan))


# =============================================================================================
# The rollback (IX36 to IX48, IX66, IX67, IX70, IX76)
# =============================================================================================

def ix36(rig: Rig, t: int = 0, m: int = 3, **kw: Any) -> list[End]:
    s = rig.s
    ends = rig.sweep(timer=t, verify="false", arm=(READ, 1), until=first_rollback, **kw)
    whys = (VERIFY, stopped(s))

    def a(e: End) -> None:
        whole(e, "rolled back", "confirmed" if t else "none", {w + SENT for w in whys})
        rolls(e, t, kw.get("rollback", RB))

    forms(ends, a, cut(0, t, *whys, s=s, m=m), first=1)
    return ends


@T
def test_ix36_ix37_a_false_verify_line(rig: Rig, t: int) -> None:
    ix36(rig, t)


@OTHERS
def test_ix38_a_false_verify_line_on_the_others(rig: Rig, platform: str) -> None:
    ix36(rig.of(platform=platform))


def ix39(rig: Rig, t: int = 0, **kw: Any) -> End:
    e = rig.play(timer=t, verify="false", plan=raises((RB[1], 1)), **kw)
    cut(1, t, VERIFY)(e)
    return e


@T
def test_ix39_in_the_second_rollback_line(rig: Rig, t: int) -> None:
    ix39(rig, t)


def ix40(rig: Rig, last: str = IM14, **kw: Any) -> list[End]:
    s = rig.s
    ends = rig.sweep(verify="false", arm=(END, 2), until=nothing_ends_it, **kw)
    forms(ends, cut(3, 0, VERIFY, s=s, last=last), quiet("rolled back", "none", VERIFY + SENT))
    return ends


def test_ix40_after_the_end_of_the_rollback(rig: Rig) -> None:
    ix40(rig)


def test_ix41_the_same_with_a_timer(rig: Rig) -> None:
    forms(rig.sweep(timer=5, verify="false", arm=(END, 2)), cut(3, 5, VERIFY), quiet("rolled back", "runs", r9()))


def test_ix42_in_the_confirmation_of_the_rollback(rig: Rig) -> None:
    quiet("rolled back", "unsure", r8())(rig.play(timer=5, verify="false", plan=raises((CONFIRM, 1))))


def ix43(rig: Rig, **kw: Any) -> list[End]:
    ends = rig.sweep(timer=5, verify="false", arm=(CONFIRM, 1), until=nothing_ends_it, **kw)
    forms(ends, quiet("rolled back", "unsure", r8()), quiet("rolled back", "confirmed", VERIFY + SENT))
    return ends


def test_ix43_after_it_was_taken(rig: Rig) -> None:
    ix43(rig)


def test_ix44_after_it_was_refused(rig: Rig) -> None:
    kw: dict[str, Any] = {"timer": 5, "verify": "false", "plan": {"refuse": {(CONFIRM, 1): INVALID}}}
    forms(rig.sweep(arm=(CONFIRM, 1), until=nothing_ends_it, **kw), quiet("rolled back", "unsure", r8()),
          quiet("rolled back", "runs", rig.said(**kw)))


def test_ix45_a_refused_rollback_line_that_ends_the_rollback(rig: Rig) -> None:
    kw: dict[str, Any] = {"verify": "false", "rollback": [A1, " description old", " shutdown"],
                          "plan": {"refuse": {("description old", 1): INVALID}}}
    ends = rig.sweep(arm=("description old", 1), until=nothing_ends_it, **kw)
    judged = (f"{VERIFY} THE ROLLBACK WAS STOPPED (KeyboardInterrupt): 1 of 3 rollback lines went in; the device refused 1, "
              f"`description old` ({INVALID}); 1 was not sent.{BY_HAND}{IM14}")  # R17 once the refusal was judged (IS-29)
    forms(ends, cut(1, 0, VERIFY), quiet("not rolled back", "none", judged), quiet("not rolled back", "none", rig.said(**kw)))
    assert ends[-1].res.rollback_went == 1 and ends[-1].res.rollback_refused == 1


def test_ix46_a_refused_rollback_line_and_it_goes_on(rig: Rig) -> None:
    kw: dict[str, Any] = {"verify": "false", "plan": {"refuse": {(RB[1], 1): INVALID}}}
    a = (f"{VERIFY} THE ROLLBACK WAS STOPPED (KeyboardInterrupt): 2 of 3 rollback lines went in; the device refused 1, "
         f"`{RB[1]}` ({INVALID}).{BY_HAND}{IM14}")
    ends = rig.sweep(arm=(END, 2), until=nothing_ends_it, **kw)
    forms(ends, quiet("not rolled back", "none", a), quiet("not rolled back", "none", rig.said(**kw)))
    assert {(e.res.rollback_went, e.res.rollback_refused, e.res.rollback_not_sent) for e in ends} == {(2, 1, 0)}


def test_ix47_the_entry_of_the_rollback_refused(rig: Rig) -> None:
    kw: dict[str, Any] = {"verify": "false", "plan": {"refuse": {back(0): INVALID}}}
    ends = rig.sweep(arm=back(0), until=nothing_ends_it, **kw)
    forms(ends, cut(0, 0, VERIFY), quiet("not rolled back", "none", rig.said(**kw)))
    assert not any(x in e.lines for e in ends for x in RB)


def test_ix48_the_session_dies_in_a_rollback_line(rig: Rig) -> None:
    kw: dict[str, Any] = {"verify": "false", "plan": raises((RB[1], 1), lambda: ConnectionError("lost"))}
    said = rig.said(**kw)
    assert "1 of 3 rollback lines were sent" in said
    forms(rig.sweep(arm=(RB[1], 1), until=nothing_ends_it, **kw), cut(1, 0, VERIFY), quiet("not rolled back", "none", said))


def test_ix66_a_refusal_before_the_confirmation_of_the_rollback(rig: Rig) -> None:
    kw: dict[str, Any] = {"verify": "false", **BEFORE_CONFIRM}
    forms(rig.sweep(arm=(CONFIRM, 1), until=nothing_ends_it, **kw), quiet("rolled back", "unsure", r8()),
          quiet("not rolled back", "unsure", IM13), quiet("not rolled back", "confirmed", rig.said(**kw)))


@T
def test_ix67_a_refusal_before_the_end_of_the_rollback(rig: Rig, t: int) -> None:
    kw: dict[str, Any] = {"timer": t, "verify": "false", "plan": {"before": {(END, 2): INVALID}}}
    ends = rig.sweep(arm=(END, 2), until=nothing_ends_it, **kw)
    forms(ends, cut(3, t, VERIFY), quiet("not rolled back", "runs" if t else "none", rig.said(**kw)))
    assert not any(CONFIRM in e.lines for e in ends)


FIVE = ["no vlan 30", "no vlan 31", "no vlan 32", "no vlan 33", "no vlan 34"]


def test_ix70_the_count_is_that_of_the_rollback_lines(rig: Rig) -> None:
    for e in ix36(rig, m=5, apply=[A1, A2, A3], rollback=FIVE):
        assert "3 of 5" not in e.res.why, e.short


@pytest.mark.parametrize("how", ["refused", "lost"])
def test_ix76_the_end_of_the_rollback_not_good_on_nxos(rig: Rig, how: str) -> None:
    rig = rig.of(platform="nxos")
    plan = {"refuse": {(END, 2): INVALID}} if how == "refused" else raises((END, 2), lambda: ConnectionError("lost"))
    kw: dict[str, Any] = {"verify": "false", "plan": plan}
    said = rig.said(**kw)
    assert said.endswith("check it by hand now.") and "The rollback lines were sent, but" in said
    forms(rig.sweep(arm=(END, 2), until=nothing_ends_it, **kw), cut(3, 0, VERIFY), quiet("rolled back", "none", said))


# =============================================================================================
# The close, the caller, the kinds of target and of stop (IX49 to IX59, IX61)
# =============================================================================================

@T
def test_ix49_during_the_close_of_a_change_that_is_made(rig: Rig, t: int) -> None:
    e = rig.play(timer=t, plan={"close": KeyboardInterrupt})
    quiet("done", "confirmed" if t else "none", im2() if t else im1(), printed=False)(e)


def test_ix50_during_the_close_with_an_error_on_its_way(rig: Rig) -> None:
    quiet("rolled back", "none", VERIFY + SENT)(rig.play(verify="false", plan={"close": KeyboardInterrupt}))


def test_ix51_an_error_of_the_close(rig: Rig) -> None:
    ends = rig.sweep(verify="false", arm=(END, 2), until=lambda x: x == "close",
                     plan={"close": lambda: OSError("the close failed")})
    forms(ends, quiet("not rolled back", "none", r17(VERIFY, 3, 0), raised="OSError"),
          quiet("rolled back", "none", VERIFY + SENT, raised="OSError"))


BY_ERROR = "The change on R1 failed: the program was stopped (ValueError)."


def wrong() -> ValueError:
    return ValueError("bad value")


def ix64(rig: Rig, t: int = 0) -> list[End]:
    ends = rig.sweep(timer=t, arm="out", until=first_rollback, ends=wrong)
    whys = (BY_ERROR, stopped())
    forms(ends, rolled(t, *whys), cut(0, t, *whys), first=1)
    assert not any("a second stop" in e.err + e.res.why for e in ends)
    return ends


@pytest.mark.parametrize(("platform", "t"), [("iosxe", 0), ("iosxe", 5), ("nxos", 0)])
def test_ix64_ix52_a_program_error_and_one_stop(rig: Rig, platform: str, t: int) -> None:
    seen = 0
    for e in ix64(rig.of(platform=platform), t):
        chain, x = [], e.error
        while x is not None and len(chain) < 20:
            chain.append(type(x).__name__)
            x = x.__context__
        assert "ValueError" in chain, (e.k, chain)  # IX52: the ValueError is behind the stop
        seen += e.res.state == "rolled back"
    assert seen


def left_applied(e: End, pairs: list[int]) -> None:
    """The limit of 12.1, IS-21 (a): nothing said, and no rollback line sent. The session may stay open. At most 4 second
    places for one first place."""
    says_nothing(e)
    no_line(e)
    assert isinstance(e.error, SystemExit) and not any(x in e.lines for x in RB), e.short
    pairs.append(e.k)
    assert len(pairs) <= 4, pairs


def test_ix65_a_program_error_and_two_stops(rig: Rig) -> None:
    whys = (BY_ERROR, stopped(), stopped("SystemExit"))
    both = BY_ERROR.removesuffix(".") + ", then the program was stopped (KeyboardInterrupt)."  # WHY of R18 (ruling D5b)

    def a(e: End) -> None:
        rolls(e)
        whole(e, "rolled back", "none", {w + SENT for w in whys}, stop=e.res.stopped)
        assert e.res.stopped in (KI, "SystemExit"), e.short

    def second_as_first(e: End) -> None:
        """Ruling D5c, IS-21 (a): the first stop was not noted yet, so the second is taken as the first. `forms` lets it come
        only before the first k that names the first stop."""
        no_line(e)
        whole(e, "not rolled back", "none", r17(BY_ERROR, 0, 0, "SystemExit"), stop="SystemExit")

    def b(e: End) -> None:
        no_line(e)
        whole(e, "not rolled back", "none", {r18(both, "SystemExit", 0), r18(stopped(), "SystemExit", 0),
                                             *(r17(w, 0, 0, s) for w in whys for s in (KI, "SystemExit"))})

    n = len(rig.sweep(arm="out", until=first_rollback, ends=wrong))
    silent: dict[int, list[int]] = {}
    for first in sorted({1, 2, 3, 5, 8, n // 4, n // 2}):
        ends = []
        for k in range(1, 5000):
            e = rig.play(first, second=(k, SystemExit), arm="out", until=first_rollback, ends=wrong)
            if e.fired < 2:
                break
            e.k = k
            if e.res.state == "applied":
                left_applied(e, silent.setdefault(first, []))
            else:
                ends.append(e)
        forms(ends, a, second_as_first, b)
        not_noted = [e.k for e in ends if e.res.stopped == "SystemExit"]
        assert len(not_noted) <= 20, f"IS-21 (a) is a few instructions: {first}, {not_noted}"
    assert len(silent) <= 2, f"12.1: two first places at most: {silent}"


def test_ix65_the_second_stop_inside_the_rollback(rig: Rig) -> None:
    """Ruling D2, 12.1: the second stop at every line to the very end of the change, not only before the first rollback line.
    It gives R18, or R17 with the true count, or it comes when the ending is made. Each ending has one sentence."""
    both = BY_ERROR.removesuffix(".") + ", then the program was stopped (KeyboardInterrupt)."
    for first in (1, 2):
        silent: list[int] = []
        seen: set[int] = set()
        for k in range(1, 5000):
            e = rig.play(first, second=(k, SystemExit), arm="out", until=nothing_ends_it, ends=wrong)
            if e.fired < 2:
                break
            e.k = k
            if e.res.state == "applied":
                left_applied(e, silent)
            elif e.res.stopped == "SystemExit" and e.res.state == "rolled back":  # taken as the first: IS-21 (a)
                rolls(e)
                whole(e, "rolled back", "none", BY_ERROR + SENT, stop="SystemExit")
            elif e.res.state == "rolled back":
                quiet("rolled back", "none", {w + SENT for w in (BY_ERROR, stopped())})(e)
            else:
                sent = sum(x in e.lines for x in RB)
                # a line that arrived counts once its answer was judged, as in IX39 (IS-29)
                counts = {sent, max(sent - 1, 0)}
                seen |= {n for n in counts if f": {n} of 3 rollback lines" in e.res.why}
                quiet("not rolled back", "none", {r17(w, n, 0, "SystemExit") for w in (BY_ERROR, stopped()) for n in counts}
                      | ({r18(w, "SystemExit", 0) for w in (both, stopped())} if not sent else set()))(e)
        assert seen == {0, 1, 2, 3}, (first, seen)


def on_a_session(ends: list[End], im11: bool | None = False) -> None:
    """im11: whether every sentence ends with IM11. None: the forms of the case looked at it."""
    for e in ends:
        assert e.w.closed == 0
        assert im11 is None or e.res.why.endswith(IM11) is im11, e.short
        assert getattr(e.dev, "ready", None) is None, "the check of the device's timer stays on the session"


def test_ix53_an_open_session_of_the_program(rig: Rig) -> None:
    def reads_later(e: End) -> None:
        e.w.clocks.move(3600)
        assert e.session.show("show version") is not None

    rig = rig.of(session=True, later=reads_later)
    on_a_session(ix26(rig))
    on_a_session(ix28(rig))
    on_a_session(unclear(rig, "IX32"))
    ends = rig.sweep(verify="false", arm=(END, 2), until=nothing_ends_it)
    forms(ends, cut(3, 0, VERIFY, last=IM14 + IM11), cut(3, 0, VERIFY),  # IS-26: no IM11 once that `end` was judged good
          quiet("rolled back", "none", VERIFY + SENT), first=1)
    on_a_session(ends, None)


def test_ix53_the_end_of_the_rollback_refused_on_an_open_session(rig: Rig) -> None:
    """Ruling D9: an ending already judged keeps its words (IS-9), and IM11 is added after them. With no stop it is not."""
    rig = rig.of(session=True)
    kw: dict[str, Any] = {"verify": "false", "plan": {"refuse": {(END, 2): INVALID}}}
    said = rig.said(**kw)
    assert "the device refused `end` after them" in said and IM11 not in said
    ends = rig.sweep(arm=(END, 2), until=nothing_ends_it, **kw)
    forms(ends, cut(3, 0, VERIFY, last=IM14 + IM11), quiet("rolled back", "none", said + IM11), first=1)
    on_a_session(ends, True)


@T
def test_ix53_the_entry_with_no_answer_on_an_open_session(rig: Rig, t: int) -> None:
    """Ruling D9, the entry handed and never answered."""
    rig = rig.of(session=True)
    late = f"the device did not give its prompt back within 120 seconds after `{enter(t)[0]}`"
    kw: dict[str, Any] = {"timer": t, "plan": raises(enter(t), lambda: TimeoutError(late))}
    timer, said = "unsure" if t else "none", rig.said(**kw)
    assert IM11 not in said
    ends = rig.sweep(arm=enter(t), until=nothing_ends_it, **kw)
    forms(ends, quiet("not made", timer, lambda e: b4(e, t) + IM11), quiet("not made", timer, said + IM11), first=1)
    on_a_session(ends, True)


IX54: dict[str, Callable[[Rig], object]] = {"IX7": ix7, "IX26": ix26, "IX28": ix28, "IX36": ix36, "IX43": ix43}
IX55: dict[str, Callable[[Rig], object]] = {"IX7": ix7, "IX23": ix23, "IX28": ix28, "IX36": ix36, "IX40": ix40}


@pytest.mark.parametrize("case", IX54)
def test_ix54_the_same_over_ipv6(rig: Rig, case: str) -> None:
    IX54[case](rig.of(ip="2001:db8::1"))


@pytest.mark.parametrize("case", IX55)
def test_ix55_the_same_on_ios(rig: Rig, case: str) -> None:
    IX55[case](rig.of(platform="ios"))


@pytest.mark.parametrize("case", ["IX23", "IX28", "IX36"])
def test_ix56_a_system_exit(rig: Rig, case: str) -> None:
    ends: Any = IX55[case](rig.of(stop=lambda: SystemExit(3)))
    assert {e.error.code for e in ends} == {3}


@pytest.mark.parametrize("case", ["IX23", "IX26", "IX36"])
def test_ix57_with_as_name(rig: Rig, case: str) -> None:
    ends: Any = {**IX54, **IX55}[case](rig.of(named=True))
    assert not any("Bogolang could not finish" in e.err + e.res.why for e in ends)


@pytest.mark.parametrize("case", ["IX7", "IX23", "IX40"])
def test_ix58_under_replay(rig: Rig, case: str) -> None:
    IX55[case](rig.of(replay=True))


@pytest.mark.parametrize("named", [False, True], ids=["plain", "as-name"])
@pytest.mark.parametrize(("verify", "arm"), [("true", "out"), (None, "body")])
def test_ix59_a_dry_run(rig: Rig, verify: str | None, arm: str, named: bool) -> None:
    for e in rig.sweep(dry=True, verify=verify, arm=arm, timer=5, named=named, until=nothing_ends_it):
        assert e.res.state in ("dry", "not made"), e.short
        assert e.err == "" and e.w.log == [] and isinstance(e.error, KeyboardInterrupt)


def rows_of(e: End, section: str) -> list[tuple[str, bool, str]]:
    return [(c.removeprefix(f"[{section}] ").strip(), ok, why) for c, ok, why in e.rows if c.startswith(f"[{section}] ")]


def one_row_each(e: End, lines: list[str], section: str, may_miss: int = 0) -> None:
    """IS-19: one row for each line. A stop inside the making of a row can lose that row."""
    got = [c for c, _, _ in rows_of(e, section)]
    want = [x.strip() for x in lines]
    n = [got.count(x) for x in want]
    assert max(n) == 1 and n.count(0) <= may_miss, (e.k, section, e.rows)
    sent = e.lines.count(want[-1])
    assert sent or all(why.startswith("not sent") for c, _, why in rows_of(e, section) if c == want[-1]), e.rows


def test_ix61_the_record(rig: Rig) -> None:
    ends = ix7(rig)
    for e in ends:
        one_row_each(e, APPLY, "apply", 1)
        assert rows_of(e, "rollback") == []
        assert all(why.startswith("not sent") for c, _, why in rows_of(e, "apply") if c != ENTER), e.rows
    one_row_each(ends[-1], APPLY, "apply")
    for sweep in (ix20(rig), ix36(rig), [ix39(rig)]):
        for e in sweep:
            one_row_each(e, APPLY, "apply", 1)
            one_row_each(e, RB, "rollback", 1)
        one_row_each(sweep[-1], APPLY, "apply")
        one_row_each(sweep[-1], RB, "rollback")
    assert [why for _, _, why in rows_of(sweep[-1], "rollback")][-1] == "not sent: the program was stopped"


ROW_OF: dict[str, dict[str, Any]] = {
    "apply": {"arm": (A1, 1)},
    "last-apply-no-verify": {"arm": (A2, 1), "verify": None},
    "refused-apply": {"arm": (A2, 1), "plan": {"refuse": {(A2, 1): INVALID}}},
    "rollback": {"arm": (RB[0], 1), "verify": "false"},
}


@pytest.mark.parametrize("case", ROW_OF)
def test_ix61_no_line_stands_twice_after_one_stop_while_a_row_is_made(rig: Rig, case: str) -> None:
    """Ruling D3, IS-19: such a stop can lose the row. It never makes two, neither in the record nor in the result."""
    for e in rig.sweep(**ROW_OF[case]):
        for section, lines in (("apply", APPLY), ("rollback", RB)):
            one_row_each(e, lines, section, 1)
            got = [x.text.strip() for x in e.res.lines if x.section == section]
            assert all(got.count(x.strip()) <= 1 for x in lines), (e.k, section, got)


# =============================================================================================
# The device's timer (IX72, IX73, IX78)
# =============================================================================================

RAN_OUT = "the device's own timer of 5 minute(s) ran out"
BEFORE_ROLLBACK = (f" No rollback line was sent: {RAN_OUT} before the rollback started. The device goes back to its configuration"
                   " of before the change by itself. Check the device now.")


def r19(e: End) -> None:
    """The stop came before the time was noted: the clock is read at the rollback's first line. `end` may go before."""
    whole(e, "not rolled back", "runs", stopped() + BEFORE_ROLLBACK)
    assert e.after in ([], [END]), e.short


def test_ix72_1_a_line_that_waited_too_long(rig: Rig) -> None:
    kw: dict[str, Any] = {"timer": 5, "apply": [A1, A2, A3], "plan": {"cost": {(A2, 1): 271.0}}}
    ends = rig.sweep(arm=(A2, 1), until=nothing_ends_it, **kw)
    forms(ends, r19, quiet("not confirmed", "runs", rig.said(**kw)))
    assert not any(x in e.lines for e in ends for x in (A3, *RB))


def test_ix72_2_an_entry_that_waited_too_long(rig: Rig) -> None:
    kw: dict[str, Any] = {"timer": 5, "apply": [A1, A2, A3], "plan": {"cost": {enter(5): 290.0}}}
    said = rig.said(**kw)
    assert "0 of 3 apply lines" in said
    ends = rig.sweep(arm=enter(5), until=nothing_ends_it, **kw)
    forms(ends, quiet("not made", "unsure", lambda e: b4(e, 5)), quiet("not made", "runs", im5),
          quiet("not confirmed", "runs", said))
    assert not any(x in e.lines for e in ends for x in (A1, *RB))


@pytest.mark.parametrize("named", [False, True], ids=["plain", "as-name"])
def test_ix73_a_verify_read_that_waited_too_long(rig: Rig, named: bool) -> None:
    def two(e: End) -> None:  # the way out before the clock is read: the words of IX33
        quiet("not confirmed", "runs", c7())(e)

    kw: dict[str, Any] = {"timer": 5, "named": named, "plan": {"cost": {(READ, 1): 271.0}}}
    ends = rig.sweep(arm=(READ, 1), until=nothing_ends_it, **kw)
    forms(unsaid(ends, named), r19, two, quiet("not confirmed", "runs", rig.said(**kw)))
    assert not any(x in e.lines for e in ends for x in (*RB, CONFIRM))


def local(*at: int) -> dt.datetime:
    """A time on the clock of this machine, whatever its zone: the hours below are the same in every zone."""
    return dt.datetime(*at).astimezone()  # type: ignore[arg-type]


@pytest.mark.parametrize(("start", "said"), [
    (local(2026, 11, 29, 14, 0, 10), "14:07:40"),
    (local(2026, 11, 29, 23, 55, 10), "2026-11-30 00:02:40")], ids=["day", "midnight"])
def test_ix78_until_after_the_answer_was_read(rig: Rig, start: dt.datetime, said: str) -> None:
    """Handed at 14:00:10, answered at 14:00:40 on the clock of this machine."""
    ends = rig.sweep(timer=5, arm=enter(5), start=start, plan={"cost": {enter(5): 30.0}})
    last = [e for e in ends if e.res.timer == "runs"]
    assert last, table(ends)
    for e in last:
        assert f" It may still do so at about {said} UTC{start:%:z}." in e.res.why, e.short


def test_ix78_until_when_no_answer_was_read(rig: Rig) -> None:
    """Handed at 14:00:10, the stop at 14:01:00."""
    start = local(2026, 11, 29, 14, 0, 10)
    e = rig.play(timer=5, start=start, plan=raises(enter(5), cost={enter(5): 50.0}))
    assert f" It may still do so at about 14:08:00 UTC{start:%:z}." in e.res.why, e.short


# =============================================================================================
# Two stops with no apply line, the limit of the way out, a refusal before a line, a line never taken (IX74, IX77, IX81, IX82)
# =============================================================================================

@T
def test_ix74_a_second_stop_with_no_apply_line(rig: Rig, t: int) -> None:
    n = len(rig.sweep(timer=t, arm=enter(t)))
    for first in sorted({1, 2, 3, n // 2, n}):
        lost = 0
        for k in range(1, 5000):
            e = rig.play(first, second=(k, SystemExit), timer=t, arm=enter(t), until=nothing_ends_it)
            if e.fired < 2:
                break
            e.k = k
            # n comes from a sweep, which once counted one line more than the plays here. The first stop at n then falls
            # after the first apply line arrived. That is another case, where the rollback is right: it is left out.
            if ("line", A1) in e.w.log[:e.w.first_at]:
                assert first == n, (first, n)
                continue
            assert e.res.state == "not made" and e.after == [] and isinstance(e.error, SystemExit), (first, k, e.short)
            assert e.res.timer in (("unsure", "runs") if t else ("none",)) and e.res.why, (first, k, e.short)
            words = e.err + e.res.why
            assert "a second stop" not in words and "check it by hand" not in words, words
            assert e.err.count("The change on R1") <= 1
            lost += not e.err
        assert k > 1 and lost <= 3, (first, lost)


@pytest.mark.parametrize("named", [True, False], ids=["as-name", "plain"])
@pytest.mark.parametrize("k", [1, 2])
@T
def test_ix77_1_the_first_lines_of_the_way_out(rig: Rig, t: int, k: int, named: bool) -> None:
    e = rig.play(k, timer=t, arm="out", limit=True, named=named)
    assert e.fired == 1 and e.after == [] and isinstance(e.error, KeyboardInterrupt)
    if t:
        ending = quiet("not confirmed", "runs", c7())
    else:
        ending = quiet("done", "none", im1(), printed=False)
    if named:
        limit = in_doubt(t, KI)
    else:
        limit = says_nothing
    any_of(ending, limit)(e)


def in_doubt(t: int, *names: str) -> Check:
    """IM12, by the outer guard of `as NAME` (IS-27)."""
    def check(e: End) -> None:
        r = e.res
        whys = {IM12.format(n) + (" Its own timer of 5 minute(s) may still run." if t else "") for n in names}
        assert (r.state, r.timer, r.rolled_back) == ("in doubt", "unsure" if t else "none", False), e.short
        assert r.why in whys and r.stopped in names, e.short
        assert e.err.splitlines() == [r.why], e.err
    return check


def says_nothing(e: End) -> None:
    assert e.err == "" and e.res.state == "applied", e.short


@pytest.mark.parametrize("named", [True, False], ids=["as-name", "plain"])
@pytest.mark.parametrize("k", [1, 2])
@T
def test_ix77_2_with_a_first_stop_from_the_block(rig: Rig, t: int, k: int, named: bool) -> None:
    e = rig.play(k, timer=t, arm="out", limit=True, named=named, ends=KeyboardInterrupt, stop=SystemExit)
    assert e.fired == 1 and isinstance(e.error, SystemExit)
    names = {"stop": KI, "raised": "SystemExit"}
    endings = [quiet("not rolled back", "runs" if t else "none",
                     {r18(stopped(), "SystemExit", t), r17(stopped(), 0, t, "SystemExit")}, **names)]
    if e.after:
        rolls(e, t)
        assert e.res.state == "rolled back", e.short
        return
    any_of(*endings, in_doubt(t, KI, "SystemExit") if named else says_nothing)(e)


def test_ix81_a_refusal_before_an_apply_line_is_not_one_of_the_rollback(rig: Rig) -> None:
    kw: dict[str, Any] = {"plan": {"before": {(A2, 1): INVALID}}}
    said = rig.said(**kw)
    forms(rig.sweep(arm=(END, 2), until=nothing_ends_it, **kw), cut(3, 0, said.removesuffix(SENT)),
          quiet("rolled back", "none", said))


@pytest.mark.parametrize("named", [False, True], ids=["plain", "as-name"])
def test_ix81_a_refusal_before_the_confirmation_is_not_one_of_the_rollback(rig: Rig, named: bool) -> None:
    said = rig.said(**BEFORE_CONFIRM)
    forms(unsaid(rig.sweep(arm=(END, 2), until=nothing_ends_it, named=named, **BEFORE_CONFIRM), named),
          cut(3, 5, said.removesuffix(SENT), tail=TAIL_CONFIRMED), quiet("rolled back", "confirmed", said))


NOT_TAKEN: dict[str, Any] = {"never": {(A1, 1): lambda: RuntimeError("the line could not be given")}}


@T
def test_ix82_a_first_apply_line_that_was_never_taken(rig: Rig, t: int) -> None:
    def why() -> str:  # WHY of today, from the same failure with no stop
        return rig.said(timer=t, plan=dict(NOT_TAKEN)).removesuffix(SENT)

    e = rig.play(timer=t, plan={**NOT_TAKEN, **raises((RB[1], 1))})
    assert A1 not in e.lines
    cut(1, t, why(), last="")(e)
    last = (END, e.lines.count(END) + 1)
    ends = rig.sweep(timer=t, arm=last, plan=dict(NOT_TAKEN))
    forms(ends, cut(3, t, why(), last=""),
          quiet("rolled back", "runs", r9(why())) if t else quiet("rolled back", "none", why() + SENT))
