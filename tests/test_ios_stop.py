"""A stop while a change on the IOS family ends (DESIGN.md 91.25). False devices only: nothing connects.

The false device is `Rack`, by way of the `Kit` and `Bench` of tests/test_change_result_independent.py; the tests
of the close run over the `Honest` channel of tests/test_change_record_independent.py, below the SSH package.

A stop is placed by counting: after line X was answered, it is raised at the k-th line of the package that then
runs. Two lines are the stated limits, found by their text and not by a number: the first `try:` of
`_Change.__exit__`, and its `except Exception: raise`."""
from __future__ import annotations

import inspect
import io
import linecache
import sys
from collections.abc import Callable, Iterator
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import test_change_record_independent as rec
import test_change_result_independent as res

from bogolang import change, clock, device
from bogolang.change import ChangeError, __bogo_change__, __bogo_result__
from bogolang.device import Device, Session
from bogolang.net import IP
from bogolang.units import Duration

honest = rec.honest  # the fixture

MON, TOOL = sys.monitoring, 4
PACKAGE = str(Path(change.__file__).parent)
V4, V6 = "192.0.2.1", "2001:db8::1"
APPLY, RB = res.APPLY, res.RB
ENTRY, ENTRY5, CONFIRM = "configure terminal", res.ENTRY5, "configure confirm"
T0, T5 = None, Duration(5, "min")
WORDS = "% Invalid input detected at '^' marker."
KI = "KeyboardInterrupt"
MAY = " The apply lines may still be on the device."
OPEN = (" The session is still open, and the device may still be in configuration mode on it: close it before you go "
        "on.")
NO_TIMER = " No timer was set on the device: check it by hand now."
OWN5 = " The device's own timer was set: it goes back to its configuration of before the change within 5 minute(s)."
STOPPED = "The change on R1 failed: the program was stopped (KeyboardInterrupt)"
FALSE_LINE = "The change on R1 failed: the verify line `the test` is false."
SAME = "within 5 minute(s) it loads its configuration of before the change, which is the same state."
IM4 = STOPPED + (" before its first apply line was sent. No apply line was sent, so no rollback line was sent.")
C7 = ("The change on R1 was not confirmed: `configure confirm` could not be sent (the program was stopped before it was "
      "written, KeyboardInterrupt). The device's own timer is set: it goes back to its configuration of before the "
      "change within 5 minute(s).")
C6 = ("The change on R1 was sent, but the program was stopped at `configure confirm` (KeyboardInterrupt). The device may "
      "have taken the confirmation, or it may go back to its configuration of before the change within 5 minute(s). "
      "Check the device now.")
R1 = f"{FALSE_LINE} The rollback lines were sent."
A2 = "The change on R1 was not made: the program was stopped (KeyboardInterrupt) before anything was sent."


def r17(n: int, tail: str, why: str = FALSE_LINE, of: int = 3) -> str:
    return f"{why} THE ROLLBACK WAS STOPPED (KeyboardInterrupt): {n} of {of} rollback lines were sent.{tail}"


# --- the false run -----------------------------------------------------------------------------------------

@dataclass
class Run:
    """One change, and one stop (or two) placed in it."""
    platform: str = "iosxe"
    ip: str = V4
    revert: Duration | None = T0
    verify: bool = True
    checks: Any = None  # the test of the verify line; true when it is None
    setup: tuple[res.Step, ...] = ()
    own: bool = True  # the change opens its own session
    named: bool = False  # with `as NAME`
    apply: list[str] = field(default_factory=lambda: list(APPLY))
    rollback: list[str] = field(default_factory=lambda: list(RB))
    error: Callable[[], BaseException] | None = None  # raised by the program after its verify line
    # where the counting starts: a line and its number, "" the start of the block, "out" the way out of it
    after: tuple[str, int] = ("", 1)
    k: int = 0  # the stop at the k-th line of the package from there; 0: none
    stop: Callable[[], BaseException] = KeyboardInterrupt
    until: str = ""  # stop counting when this line arrives
    k2: int = 0  # a second stop, SystemExit, at the k2-th line after the first; 0: none

    # what came out
    raised: BaseException | None = None
    err: str = ""
    result: Any = None
    bench: Any = None
    where: str = ""  # the line of the package the stop fell on
    at: int = -1  # the lines that had arrived at the stop
    mode: str = ""  # where the device stood at the stop
    count: int = 0
    armed: bool = False
    name: str = ""  # the function the stop fell in
    path: list[tuple[str, int]] = field(default_factory=list)  # with no stop: the lines that ran
    outer: bool = False  # in the guard of `as NAME`: the change itself had ended
    second: tuple[str, str] = ("", "")  # the function and the line the second stop fell on
    record: list[tuple[str, str]] = field(default_factory=list)  # the run record: command and error

    def go(self, tmp: Path) -> Run:
        with pytest.MonkeyPatch.context() as mp:
            b = self.bench = res.fresh(mp, tmp)
            for step in self.setup:
                step(b, mp)
            d = Device(name="R1", ip=IP(self.ip), platform=self.platform)
            b.kit.platform = self.platform
            seen: dict[str, int] = {}
            line = b.kit.config_line

            def config_line(text: str) -> str:
                key = text.strip()
                if self.until and self.armed and key == self.until:
                    self.armed = False
                seen[key] = seen.get(key, 0) + 1
                try:
                    return str(line(text))
                finally:
                    if self.after == (key, seen[key]):
                        self.armed = True
            b.kit.config_line = config_line
            out, err = io.StringIO(), io.StringIO()
            old = sys.gettrace()
            self.armed = self.after[0] == ""
            try:
                with redirect_stdout(out), redirect_stderr(err):
                    if self.k2:  # Python takes a trace function away when it raises: two stops need the other way
                        MON.use_tool_id(TOOL, "two stops")
                        MON.register_callback(TOOL, MON.events.LINE, lambda code, no: self._line(sys._getframe(1)))
                        MON.set_events(TOOL, MON.events.LINE)
                    else:
                        sys.settrace(self._trace)
                    try:
                        self._block(d if self.own else Session(d, b.kit))
                    finally:
                        sys.settrace(old)
                        if self.k2:
                            MON.set_events(TOOL, 0)
                            MON.register_callback(TOOL, MON.events.LINE, None)
                            MON.free_tool_id(TOOL)
            except BaseException as e:  # noqa: B036
                self.raised = e
            self.err = err.getvalue()
            self.record = [(x.command, x.error) for x in device._RECORD]
        return self

    def _block(self, target: Any) -> None:
        if self.named:
            with __bogo_result__() as name, __bogo_change__(target, self.revert, result=name) as c:
                self.result = name
                self._body(c)
        else:
            cm = __bogo_change__(target, self.revert)
            self.result = cm._result
            with cm as c:
                self._body(c)

    def _body(self, c: Any) -> None:
        c.section("apply")
        for x in self.apply:
            c.line(x)
        c.section("rollback")
        for x in self.rollback:
            c.line(x)
        if self.verify:
            c.section("verify")
            c.check(self.checks or res.TRUE, "the test")
        if self.error is not None:
            raise self.error()
        if self.after[0] == "out":
            self.armed = True

    def _trace(self, frame: Any, event: str, arg: Any) -> Any:
        if not frame.f_code.co_filename.startswith(PACKAGE):
            return None
        if event == "line":
            self._line(frame)
        return self._trace

    def _line(self, frame: Any) -> None:
        if self.armed and frame.f_code.co_filename.startswith(PACKAGE):
            self.count += 1
            if not self.k:
                self.path.append((frame.f_code.co_filename, frame.f_lineno))
            if self.k2 and self.count == self.k + self.k2:
                self.armed = False
                self.second = frame.f_code.co_name, linecache.getline(frame.f_code.co_filename, frame.f_lineno).strip()
                raise SystemExit(3)
            if self.count == self.k:
                self.armed = self.k2 > 0
                self.where = linecache.getline(frame.f_code.co_filename, frame.f_lineno).strip()
                self.at, self.mode = len(self.bench.kit.arrived), self.bench.kit.mode
                self.name, self.outer = frame.f_code.co_name, frame.f_code.co_qualname.startswith("_Result.")
                raise self.stop()

    @property
    def lines(self) -> list[str]:
        return [x[0].strip() for x in self.bench.kit.arrived]

    @property
    def later(self) -> list[str]:
        """The lines that arrived after the stop."""
        return self.lines[self.at:]

    @property
    def closed(self) -> bool:
        return ("close",) in self.bench.kit.log

    @property
    def limit(self) -> bool:
        """The stop fell on one of the two lines that cannot be covered."""
        return not self.outer and self.name == "__exit__" and (self.where.startswith("try:") or
                                            self.where.startswith("except Exception: raise"))

    def is_(self, state: str, timer: str, why: str, told: bool = True) -> None:
        r = self.result
        assert (r.state, r.timer) == (state, timer), (self.k, self.where, r.state, r.timer, r.why)
        assert r.why == why, (self.k, self.where)
        assert self.err == (why + "\n" if told else ""), (self.k, self.where)
        assert r.stopped == KI


def each(tmp: Path, make: Callable[[int], Run], skip: int = 0) -> Iterator[Run]:
    """The run with its stop at k = 1, 2, 3 ... until the counting ends."""
    k = skip
    while True:
        k += 1
        run = make(k).go(tmp)
        if run.at < 0:
            assert k > skip + 1, "no place for a stop"
            return
        yield run


def state_of(run: Run) -> tuple[str, str]:
    return run.result.state, run.result.timer


def cut_in(key: str) -> res.Step:
    """The device takes the line, and the stop comes from the read of its answer."""
    def step(b: Any, mp: pytest.MonkeyPatch) -> None:
        line, left = b.kit.config_line, [True]

        def stops(text: str) -> str:
            got = str(line(text))
            if text.strip() == key and left:
                left.clear()
                b.kit.last_prompt = ""
                raise KeyboardInterrupt
            return got
        b.kit.config_line = stops
    return step


def turns(runs: Iterator[Run], *allowed: tuple[str, str, str | None]) -> list[Run]:
    """Each run is one of the allowed forms (state, timer, why), in their order, and the last form is reached.
    A form that was left never comes back."""
    at, got = 0, []
    for run in runs:
        if run.limit:
            continue
        r = run.result
        while at < len(allowed) and not (state_of(run) == allowed[at][:2] and allowed[at][2] in (None, r.why)):
            at += 1
        assert at < len(allowed), (run.k, run.name, run.where, r.state, r.timer, r.why, run.later)
        got.append(run)
    assert at == len(allowed) - 1, ("the last form was never reached", got[-1].k, got[-1].result.why)
    return got


# --- the sweep: one stop at each line of the package, in every ending ------------------------------------------

def _refused(key: str) -> tuple[res.Step, ...]:
    return (res.refuse(key, WORDS),)


# the endings that are swept: the stop goes to each line of the package that runs between the start of the block and
# its last line, so to every place of 91.25, section 3
ENDINGS: dict[str, dict[str, Any]] = {
    "made": {},
    "entry refused": {"setup": _refused(ENTRY) + _refused(ENTRY5)},
    "apply refused": {"setup": _refused("description new")},
    "refusal before an apply line": {"setup": (res.before("description new", 1, WORDS),)},
    "verify false": {"checks": res.FALSE},
    "program error": {"error": lambda: ValueError("x")},
    "end refused": {"setup": (res.prompt("end", 1, "R1(config)#"),)},
    "rollback refused, stops": {"checks": res.FALSE, "rollback": ["vlan 30", "vlan 31", "no vlan 32"],
                                "setup": _refused("vlan 30")},
    "rollback refused, goes on": {"checks": res.FALSE, "setup": _refused("no vlan 31")},
    "refusal before a rollback line": {"checks": res.FALSE, "setup": (res.before("no vlan 31", 1, WORDS),)},
    "session dies in the rollback": {"checks": res.FALSE,
                                     "setup": (res.boom("no vlan 31", 1, lambda: ConnectionError("gone")),)},
    "session dies in its end": {"checks": res.FALSE, "setup": (res.boom("end", 2, lambda: ConnectionError("gone")),)},
}
TIMED: dict[str, dict[str, Any]] = {
    "confirm refused": {"setup": _refused(CONFIRM)},
    "confirm with no answer": {"setup": (res.boom(CONFIRM, 1, lambda: TimeoutError("late")),)},
    "refusal before the confirm": {"setup": (res.before(CONFIRM, 1, WORDS),)},
    "refusal before the confirm of the rollback": {"checks": res.FALSE, "setup": (res.before(CONFIRM, 1, WORDS),)},
    "time out at an apply line": {"setup": (res.cost("description new", 1, 400),)},
    "time out at the entry": {"setup": (res.cost(ENTRY5, 1, 290),)},
}
FORMS = [("ios", V4, True), ("iosxe", V4, True), ("iosxe", V6, True), ("iosxe", V4, False), ("nxos", V4, True),
         ("nxos", V6, False), ("asa", V4, True), ("asa", V6, False)]


def _sound(run: Run, apply: list[str], rollback: list[str]) -> None:
    """What holds after every stop, wherever it falls (91.25, 7.1)."""
    r, lines, tag = run.result, run.lines, (run.k, run.name, run.where, run.result.state, run.lines, run.later)
    entered = any(x.startswith(ENTRY) for x in lines[:run.at])
    went = [x for x in lines if x in (apply[0], apply[1].strip())]
    back = [x for x in lines[:run.at] if x in rollback]
    assert type(run.raised) is KeyboardInterrupt, tag
    assert run.closed or not run.own or not run.bench.kit.reads, tag  # before the backup read: IS-21 (i)
    assert r.state not in ("new", "applied"), tag
    assert r.stopped == KI, tag
    if r.state == "done" or r.why == A2 or "Nothing was sent." in r.why:
        assert run.err == "", tag
        assert r.why, tag
    else:
        assert run.err.count(r.why) == 1 and run.err.count("The change on") == 1, tag
    if not went:
        assert run.later == [], tag
        assert r.state in ("not made", "not confirmed"), tag
        assert not [x for x in lines if x in rollback], tag
    if back or CONFIRM in lines[:run.at]:
        assert run.later == [], tag  # the rollback had begun, or the change was being confirmed
    if run.later:  # the rollback, and nothing else
        want = ["end"] if run.mode == "config" else []
        if run.later[0] == "end" and not want:  # `end` itself was refused before the stop
            want = ["end"]
        want += [ENTRY, *rollback, "end"] + ([CONFIRM] if run.revert is not None else [])
        # some endings stop their own rollback, or find the device already in configuration mode
        assert [x for x in run.later if x not in want] == [], tag
        assert r.rolled_back or "ROLLBACK" in r.why or "rollback" in r.why, tag
    if r.state == "rolled back":
        assert r.rolled_back and all(x in lines for x in rollback), tag
    if r.state == "done":
        assert not back, tag
    rows_ = [x for x, _ in run.record if x.startswith(("[apply] ", "[rollback] ")) and x.split("] ")[1] != "end"]
    rows_ = [x for x in rows_ if ENTRY not in x]
    assert len(rows_) == len(set(rows_)), (tag, run.record)  # no line twice in the run record (IS-19)
    if entered and r.lines:
        rows = [x for x in r.lines if x.section == "apply" and not x.own]
        assert [x.text for x in rows] == apply, tag
        rows = [x for x in r.lines if x.section == "rollback" and not x.own]
        assert [x.text for x in rows] in ([], rollback), tag


def _sweep(tmp: Path, form: tuple[str, str, bool], spec: dict[str, Any], revert: Duration | None) -> None:
    platform, ip, verify = form
    limits: set[str] = set()

    def make(k: int) -> Run:
        return Run(platform=platform, ip=ip, verify=verify, revert=revert, k=k, **spec)
    # the first and the last time that each line of the package runs, in the run with no stop
    path = make(0).go(tmp).path
    places = sorted({path.index(x) + 1 for x in set(path)} | {len(path) - path[::-1].index(x) for x in set(path)})
    for k in places:
        run = make(k).go(tmp)
        if run.result is None or run.name in ("__enter__", "_set") and run.result.state == "new" and not run.lines:
            continue  # the `change` line itself is being built (91.25, 1)
        if run.limit:
            limits.add(run.where)
            assert run.later == []
            continue
        _sound(run, run.apply, run.rollback)
    assert len(limits) <= 2, limits


def _name(form: tuple[str, str, bool]) -> str:
    return f"{form[0]}-{'6' if ':' in form[1] else '4'}-{'verify' if form[2] else 'none'}"


# every ending on iosxe and nxos over IPv4; on the others those that a platform word or a family could change
SHORT = ["made", "entry refused", "apply refused", "verify false", "rollback refused, goes on"]
SWEPT = [(f, e) for f in FORMS for e in ENDINGS
         if (f[:2] in (("iosxe", V4), ("nxos", V4)) or e in SHORT) and
         (f[2] or not {"checks", "error"} & set(ENDINGS[e]))]
SWEPT5 = [(f, e) for f in FORMS[:4] for e in [*ENDINGS, *TIMED]
          if (f[:2] == ("iosxe", V4) or e in SHORT or e in list(TIMED)[:1]) and
          (f[2] or not {"checks", "error"} & set({**ENDINGS, **TIMED}[e]))]


@pytest.mark.parametrize("form,ending", SWEPT, ids=[f"{_name(f)}-{e}" for f, e in SWEPT])
def test_a_stop_at_every_line(tmp_path: Path, form: tuple[str, str, bool], ending: str) -> None:
    _sweep(tmp_path, form, ENDINGS[ending], T0)


@pytest.mark.parametrize("form,ending", SWEPT5, ids=[f"{_name(f)}-{e}" for f, e in SWEPT5])
def test_a_stop_at_every_line_with_the_timer(tmp_path: Path, form: tuple[str, str, bool], ending: str) -> None:
    _sweep(tmp_path, form, {**ENDINGS, **TIMED}[ending], T5)


def test_the_two_uncovered_lines_are_the_only_ones() -> None:
    """The first line of the way out, and the line that lets an error pass (91.25, IS-21 e, and as built)."""
    body = [x.strip() for x in inspect.getsource(change._Change.__exit__).split("\n")[1:]]
    assert body[0].startswith("try:")
    assert sum(x.startswith("try:") for x in body) == 1
    assert sum(x.startswith("except Exception: raise") for x in body) == 1


# --- before the first apply line -------------------------------------------------------------------------------

def _until(moment: datetime) -> str:
    return change._until((moment - clock.now_utc()).total_seconds())


UNSURE = (" The device may have set its own timer: it would go back to its configuration of before the change within 5 "
          "minute(s), which is the same.")
NOW = datetime(2026, 11, 18, 8, 0, tzinfo=timezone.utc)  # BOGO_NOW of the bench


def im10(moment: datetime) -> str:
    end = moment + timedelta(minutes=5, seconds=120)
    there = change._local(end)
    day = "" if there.date() == change._local(NOW).date() else f"{there:%Y-%m-%d} "
    return (f" It may still do so at about {day}{there:%H:%M:%S} UTC{there:%:z}. A change made on this device before then "
            "may be taken back: change nothing on it until then.")


IM5 = (IM4 + " The device's own timer was set: within 5 minute(s) it loads its configuration of before this change.")
B4 = STOPPED.replace("the program was stopped", "the program was stopped at `configure terminal`") + \
    ". No apply line was sent, so no rollback line was sent."
B4T = B4.replace("terminal`", "terminal revert timer 5`") + UNSURE


@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos", "asa"])
@pytest.mark.parametrize("verify", [True, False])
def test_a_stop_after_the_entry_sends_nothing(tmp_path: Path, platform: str, verify: bool) -> None:
    runs = turns(each(tmp_path, lambda k: Run(platform=platform, verify=verify, after=(ENTRY, 1), until=APPLY[0], k=k)),
                 ("not made", "none", B4), ("not made", "none", IM4))
    assert all(x.later == [] and x.lines == [ENTRY] for x in runs)
    rows = [(x.section, x.state) for x in runs[-1].result.lines if x.section in ("apply", "rollback")]
    assert rows == [("apply", "not sent")] * 2


@pytest.mark.parametrize("ip", [V4, V6])
def test_a_stop_after_the_entry_with_a_timer(tmp_path: Path, ip: str) -> None:
    runs = turns(each(tmp_path, lambda k: Run(ip=ip, revert=T5, after=(ENTRY5, 1), until=APPLY[0], k=k)),
                 ("not made", "unsure", B4T + im10(NOW)), ("not made", "runs", IM5 + im10(NOW)))
    assert all(x.later == [] for x in runs)


def test_a_stop_in_the_entry(tmp_path: Path) -> None:
    run = Run(setup=(res.boom(ENTRY, 1, KeyboardInterrupt),)).go(tmp_path)
    run.is_("not made", "none", B4)
    run = Run(revert=T5, setup=(res.boom(ENTRY5, 1, KeyboardInterrupt),)).go(tmp_path)
    run.is_("not made", "unsure", B4T + im10(NOW))
    run = Run(revert=T5, setup=(res.boom(ENTRY5, 1, KeyboardInterrupt, handed=False),)).go(tmp_path)
    run.is_("not made", "none", "The change on R1 failed: `configure terminal revert timer 5` could not be sent (the "
            "program was stopped before it was written, KeyboardInterrupt). No apply line was sent, so no rollback line "
            "was sent. No timer was set by this change.")


@pytest.mark.parametrize("handed,answered,stopped,until", [
    ("14:00:10", "14:00:40", "14:01:00", "14:07:40"), ("23:55:10", "23:55:40", "23:56:00", "2026-11-19 00:02:40")])
def test_until_counts_from_the_answer(tmp_path: Path, handed: str, answered: str, stopped: str, until: str) -> None:
    zone = timezone(timedelta(hours=1))
    now = [f"2026-11-18T{handed}"]

    def times(b: Any, mp: pytest.MonkeyPatch) -> None:
        mp.setattr(clock, "now_utc", lambda: datetime.fromisoformat(now[0]).replace(tzinfo=zone).astimezone(timezone.utc))
        mp.setattr(change, "_local", lambda m: m.astimezone(zone))
        line = b.kit.config_line

        def slow(text: str) -> str:
            got = line(text)
            if text.startswith(ENTRY5):
                now[0] = f"2026-11-18T{answered}"
            return str(got)
        b.kit.config_line = slow

    def stop() -> BaseException:
        now[0] = f"2026-11-18T{stopped}"
        return KeyboardInterrupt()

    def make(k: int) -> Run:
        now[0] = f"2026-11-18T{handed}"
        return Run(revert=T5, setup=(times,), after=(ENTRY5, 1), until=APPLY[0], k=k, stop=stop)
    late = "2026-11-19 00:03:00" if handed > "23" else "14:08:00"
    seen = set()
    for run in each(tmp_path, make):
        said = run.result.why.split("at about ")[1].split(" UTC+01:00.")[0]
        assert said == (until if run.result.timer == "runs" else until if said == until else late)
        seen.add((run.result.timer, said))
    assert ("runs", until) in seen
    assert ("unsure", late) in seen


def test_a_second_stop_with_no_apply_line_is_never_a_rollback(tmp_path: Path) -> None:
    """IX74: the first stop inside the entry line, the second at any line after it."""
    for run in each(tmp_path, lambda k: Run(setup=(res.boom(ENTRY, 1, KeyboardInterrupt),), after=(ENTRY, 1), k=k,
                                            stop=lambda: SystemExit(3))):
        if run.result.state == "applied":  # a second stop while the first is handled (IS-21 a)
            assert run.limit, run.where
            continue
        assert run.result.state == "not made"
        assert "THE ROLLBACK" not in run.result.why and "by hand" not in run.result.why
        assert run.later == []


# --- the rollback of a stop ------------------------------------------------------------------------------------

@pytest.mark.parametrize("platform,revert", [("ios", T5), ("iosxe", T0), ("iosxe", T5), ("nxos", T0), ("asa", T0)])
@pytest.mark.parametrize("verify", [True, False])
def test_the_rollback_goes_in_from_where_the_device_is(tmp_path: Path, platform: str, revert: Duration | None,
                                                       verify: bool) -> None:
    """W21: a stop between the last apply line and the `end` after it. This device refuses `configure terminal` inside
    configuration mode, so with no `end` first the rollback would not go in."""
    tail = [CONFIRM] if revert else []
    runs = [x for x in each(tmp_path, lambda k: Run(platform=platform, revert=revert, verify=verify,
                                                    after=("description new", 1), until="end", k=k))]
    for run in runs:
        assert run.mode == "config"
        assert run.later == ["end", ENTRY, *RB, "end", *tail], (run.k, run.where, run.later)
        run.is_("rolled back", "confirmed" if revert else "none", f"{STOPPED}. The rollback lines were sent.")
        assert all(verdict == "ran" for _, _, verdict in run.bench.kit.arrived)


@pytest.mark.parametrize("revert", [T0, T5])
@pytest.mark.parametrize("line", ["description new", "end"])
@pytest.mark.parametrize("verify", [True, False])
def test_a_stop_in_a_line_of_the_apply_part(tmp_path: Path, revert: Duration | None, line: str, verify: bool) -> None:
    run = Run(revert=revert, verify=verify, setup=(cut_in(line),)).go(tmp_path)
    run.is_("rolled back", "confirmed" if revert else "none", f"{STOPPED}. The rollback lines were sent.")
    assert run.result.apply_total == 2


@pytest.mark.parametrize("platform", ["iosxe", "nxos", "asa"])
def test_no_verify_a_stop_after_the_end_is_done_only_when_it_was_judged(tmp_path: Path, platform: str) -> None:
    runs = turns(each(tmp_path, lambda k: Run(platform=platform, verify=False, after=("end", 1), k=k)),
                 ("rolled back", "none", f"{STOPPED}. The rollback lines were sent."),
                 ("done", "none", "The change on R1 was made. The program was stopped (KeyboardInterrupt) while Bogolang "
                                  "ended the change."))
    assert all(x.later == ([] if x.result.done else [ENTRY, *RB, "end"]) for x in runs)
    assert all(x.err == "" for x in runs if x.result.done)


def test_the_reason_of_a_program_error_is_kept(tmp_path: Path) -> None:
    def make(k: int) -> Run:
        return Run(error=lambda: ValueError("x"), k=k, until="no vlan 30", after=("end", 1))
    seen = set()
    for run in each(tmp_path, make):
        if run.limit:
            continue
        assert "a second stop" not in run.result.why
        if "ValueError" in run.result.why:
            seen.add(run.result.state)
            assert run.result.why.startswith("The change on R1 failed: the program was stopped (ValueError). ")
            assert isinstance(run.raised.__context__, ValueError)  # type: ignore[union-attr]
    assert seen == {"rolled back", "not rolled back"}


@pytest.mark.parametrize("platform,revert,timer,tail", [("iosxe", T0, "none", NO_TIMER), ("iosxe", T5, "runs", OWN5),
                                                       ("nxos", T0, "none", NO_TIMER), ("asa", T0, "none", NO_TIMER)])
@pytest.mark.parametrize("verify", [True, False])
def test_two_stops_send_no_rollback(tmp_path: Path, platform: str, revert: Duration | None, timer: str, tail: str,
                                    verify: bool) -> None:
    """R18: the first stop inside an apply line, the second before the first rollback line."""
    r18 = (f"{STOPPED}. THE ROLLBACK WAS NOT SENT (a second stop, SystemExit, came before it started).{tail}")
    cut = f"{STOPPED}. THE ROLLBACK WAS STOPPED (SystemExit): 0 of 3 rollback lines were sent.{tail}{MAY}"
    seen = set()
    for run in each(tmp_path, lambda k: Run(platform=platform, revert=revert, verify=verify,
                                            setup=(res.boom("description new", 1, KeyboardInterrupt),),
                                            after=("description new", 1), until=RB[0], k=k, stop=lambda: SystemExit(3))):
        assert isinstance(run.raised, SystemExit)
        if run.result.why == f"{'The change on R1 failed: the program was stopped (SystemExit)'}. The rollback lines were sent.":
            seen.add("first")  # before the first stop was noted, it is taken as the first (IS-21 a)
            continue
        assert run.result.why in (r18, cut), (run.k, run.name, run.where, run.result.why)
        assert state_of(run) == ("not rolled back", timer)
        assert run.result.stopped == KI and run.err == run.result.why + "\n"
        assert not [x for x in run.lines if x in RB]
        rows = [(x.text, x.state) for x in run.result.lines if x.section == "rollback" and not x.own]
        assert rows == [(x, "not sent") for x in RB]
        seen.add("r18" if run.result.why == r18 else "cut")
    assert seen >= {"r18", "cut"}


# where a second stop is lost, when the first one fell on the `try:` of `_way_out` (91.25, 12.1): nothing else
LOST = [("__exit__", "except Exception: raise"), ("__exit__", "except BaseException as e:"),
        ("__exit__", "self._last_words(e, exc, kind is None)"), ("_last_words", "try:")]


@pytest.mark.parametrize("platform,revert,timer,tail", [("iosxe", T0, "none", NO_TIMER), ("iosxe", T5, "runs", OWN5),
                                                       ("nxos", T0, "none", NO_TIMER)])
def test_two_stops_after_a_program_error(tmp_path: Path, platform: str, revert: Duration | None, timer: str,
                                         tail: str) -> None:
    """The first stop falls on the one line of the way out that its own guard does not hold; the second anywhere later,
    the rollback included."""
    def make(k: int, k2: int = 0) -> Run:
        return Run(platform=platform, revert=revert, error=lambda: ValueError("x"), after=("end", 1), k=k, k2=k2)
    never = 10 ** 9
    first = next(x.k for x in each(tmp_path, lambda k: make(k, never)) if x.name == "_way_out" and x.where.startswith("try:"))
    failed = "The change on R1 failed: the program was stopped (ValueError)"
    lost, seen, k2 = [], set(), 0
    while True:
        k2 += 1
        run = make(first, k2).go(tmp_path)
        if not run.second[0]:
            break
        r = run.result
        assert isinstance(run.raised, SystemExit)
        if r.state == "applied":
            lost.append((run.second[0], run.second[1]))
            continue
        assert run.closed and run.err == r.why + "\n" and r.stopped, (k2, run.second)
        gone = sum(x in RB for x in run.lines)
        if r.state == "rolled back":
            assert gone == 3
        elif "THE ROLLBACK WAS NOT SENT" in r.why:
            assert gone == 0 and r.why == (f"{failed}, then the program was stopped (KeyboardInterrupt). THE ROLLBACK WAS "
                                           f"NOT SENT (a second stop, SystemExit, came before it started).{tail}")
        elif revert is None or "WAS STOPPED" in r.why:
            assert r.why.startswith(f"{failed}. THE ROLLBACK WAS STOPPED (SystemExit): ") and r.why.endswith(tail + MAY)
            assert state_of(run) == ("not rolled back", timer)
        seen.add((r.state, gone))
    assert {(a, b.split("  #")[0]) for a, b in lost} <= set(LOST) and len(lost) <= len(LOST), lost
    assert {("not rolled back", n) for n in (0, 1, 2, 3)} | {("rolled back", 3)} <= seen


@pytest.mark.parametrize("line", ["description new", "no vlan 31"])
def test_no_line_twice_in_the_run_record(tmp_path: Path, line: str) -> None:
    """A stop at each line while the row of a line is made and kept: the run record holds the lines of the result."""
    for run in each(tmp_path, lambda k: Run(checks=res.FALSE, after=(line, 1), until="end" if line[0] == "d" else RB[2],
                                            k=k)):
        rows = [x.split("] ")[1] for x, _ in run.record if x.startswith(("[apply] ", "[rollback] "))]
        assert rows == [x.text for x in run.result.lines if x.section in ("apply", "rollback")], (run.k, run.where)


# --- the change is in ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos", "asa"])
@pytest.mark.parametrize("named", [False, True])
def test_on_the_way_out_of_a_good_change(tmp_path: Path, platform: str, named: bool) -> None:
    runs = list(each(tmp_path, lambda k: Run(platform=platform, named=named, after=("out", 1), k=k)))
    assert [x.k for x in runs if x.limit] == [1]
    for run in runs:
        assert run.later == []
        if run.outer:
            assert run.result.state == "done"
        elif run.limit:
            if named:
                run.is_("in doubt", "none", "The change on R1 may be on the device: the program was stopped "
                        "(KeyboardInterrupt) as the change ended, and Bogolang could not finish. Check the device now.")
        else:
            run.is_("done", "none", "The change on R1 was made. The program was stopped (KeyboardInterrupt) while Bogolang "
                    "ended the change.", told=False)
            assert run.closed


def test_on_the_way_out_with_a_timer(tmp_path: Path) -> None:
    runs = list(each(tmp_path, lambda k: Run(named=True, revert=T5, after=("out", 1), until=CONFIRM, k=k)))
    for run in runs:
        assert run.later == []
        if run.limit:
            run.is_("in doubt", "unsure", "The change on R1 may be on the device: the program was stopped "
                    "(KeyboardInterrupt) as the change ended, and Bogolang could not finish. Check the device now. Its "
                    "own timer of 5 minute(s) may still run.")
        else:
            run.is_("not confirmed", "runs", C7)
    runs = turns(each(tmp_path, lambda k: Run(revert=T5, after=(CONFIRM, 1), k=k)), ("in doubt", "unsure", C6),
                 ("done", "confirmed", "The change on R1 was made and confirmed. The program was stopped "
                                       "(KeyboardInterrupt) while Bogolang ended the change."))
    assert all(x.later == [] and x.closed for x in runs)


def test_the_confirm_refused_or_not_clear(tmp_path: Path) -> None:
    c3a = (f"The change on R1 was not confirmed: the device refused `configure confirm` ({WORDS}). The device's own timer "
           "is set: it goes back to its configuration of before the change within 5 minute(s).")
    turns(each(tmp_path, lambda k: Run(revert=T5, setup=_refused(CONFIRM), after=(CONFIRM, 1), k=k)),
          ("in doubt", "unsure", C6), ("not confirmed", "runs", c3a))
    for step in (res.say(CONFIRM, "strange words"), res.boom(CONFIRM, 1, lambda: TimeoutError("late")),
                 res.boom(CONFIRM, 1, lambda: ConnectionError("gone"))):
        turns(each(tmp_path, lambda k: Run(revert=T5, setup=(step,), after=(CONFIRM, 1), k=k)),
              ("in doubt", "unsure", C6), ("in doubt", "unsure", None))


def test_a_refusal_printed_before_the_confirm(tmp_path: Path) -> None:
    printed = f"the device printed a refusal before `configure confirm` that cannot be tied to one line ({WORDS})"
    im3 = (f"The change on R1 failed: {printed}. THE ROLLBACK WAS NOT SENT (the program was stopped, KeyboardInterrupt, "
           "before it started). The device's timer was stopped by the confirmation: check it by hand now. The apply lines "
           "may still be on the device.")
    before = (res.before(CONFIRM, 1, WORDS),)
    runs = turns(each(tmp_path, lambda k: Run(revert=T5, setup=before, after=(CONFIRM, 1), until=ENTRY, k=k)),
                 ("in doubt", "unsure", C6), ("not rolled back", "confirmed", None))
    assert any(x.result.why == im3 for x in runs)
    assert all(x.result.why == im3 or "0 of 3 rollback lines were sent" in x.result.why and x.result.why.endswith(MAY)
               for x in runs if x.result.timer == "confirmed")
    assert all(x.later == [] for x in runs)
    # and in the rollback: IM13, then R11, never `rolled back` again
    im13 = (f"{FALSE_LINE} THE ROLLBACK MAY NOT HAVE GONE IN ({printed}; 3 of 3 rollback lines had been sent when it was "
            "seen). The program was stopped at `configure confirm` (KeyboardInterrupt): the device may have taken the "
            "confirmation, or it may go back to its configuration of before the change within 5 minute(s). Check the "
            "device now.")
    r11 = (f"{FALSE_LINE} THE ROLLBACK MAY NOT HAVE GONE IN ({printed}; 3 of 3 rollback lines had been sent when it was "
           "seen). The device took the confirmation, so its timer is stopped: check the device by hand now.")
    turns(each(tmp_path, lambda k: Run(revert=T5, checks=res.FALSE, setup=before, after=(CONFIRM, 1), k=k)),
          ("rolled back", "unsure", None), ("not rolled back", "unsure", im13), ("not rolled back", "confirmed", r11))


# --- the rollback has begun ------------------------------------------------------------------------------------

@pytest.mark.parametrize("platform,revert,timer,tail", [("iosxe", T0, "none", NO_TIMER), ("iosxe", T5, "runs", OWN5),
                                                       ("nxos", T0, "none", NO_TIMER), ("asa", T0, "none", NO_TIMER)])
def test_a_stop_after_a_false_verify(tmp_path: Path, platform: str, revert: Duration | None, timer: str,
                                     tail: str) -> None:
    def make(k: int) -> Run:
        return Run(platform=platform, revert=revert, checks=res.FALSE, after=("end", 1), until=RB[0], k=k,
                   apply=[*APPLY, " no shutdown"], rollback=[*RB, "no vlan 33", "no vlan 34"])
    seen = set()
    for run in each(tmp_path, make):
        if run.result.rolled_back:
            seen.add("sent")
            continue
        assert state_of(run) == ("not rolled back", timer)
        assert run.result.why == r17(0, tail + MAY, of=5), run.where  # never the count of the apply lines (IS-23)
        assert not [x for x in run.later if x != "end"]
        seen.add("cut")
    assert seen == {"sent", "cut"}


def test_a_stop_in_and_after_the_rollback_lines(tmp_path: Path) -> None:
    run = Run(checks=res.FALSE, setup=(res.boom("no vlan 31", 1, KeyboardInterrupt),)).go(tmp_path)
    run.is_("not rolled back", "none", r17(1, NO_TIMER + MAY))
    assert run.lines[-1] == "no vlan 30" and "no vlan 32" not in run.bench.kit.sent
    assert [x.state for x in run.result.lines if x.section == "rollback"] == ["taken", "failed", "not sent"]
    runs = turns(each(tmp_path, lambda k: Run(checks=res.FALSE, after=("end", 2), k=k)),
                 ("not rolled back", "none", r17(3, NO_TIMER + MAY)), ("rolled back", "none", R1))
    assert all(x.later == [] for x in runs)
    turns(each(tmp_path, lambda k: Run(checks=res.FALSE, revert=T5, after=("end", 2), until=CONFIRM, k=k)),
          ("not rolled back", "runs", r17(3, OWN5 + MAY)),
          ("rolled back", "runs", f"{R1} `configure confirm` could not be sent (the program was stopped before it was "
                                  f"written, KeyboardInterrupt). The device's timer could not be stopped: {SAME}"))
    turns(each(tmp_path, lambda k: Run(checks=res.FALSE, revert=T5, after=(CONFIRM, 1), k=k)),
          ("rolled back", "unsure", f"{R1} The program was stopped at `configure confirm` (KeyboardInterrupt): the device "
                                    f"may have taken the confirmation, or {SAME}"),
          ("rolled back", "confirmed", R1))


@pytest.mark.parametrize("step,form", [
    (res.prompt("end", 2, "R1(config)#"), "the device refused `end` after them (the prompt after it is R1(config)#, still "
                                          "in configuration mode)"),
    (res.boom("end", 2, lambda: ConnectionError("gone")), "`end` after them failed (gone)")])
def test_the_end_of_the_rollback_refused_or_lost(tmp_path: Path, step: res.Step, form: str) -> None:
    turns(each(tmp_path, lambda k: Run(platform="nxos", checks=res.FALSE, setup=(step,), after=("end", 2), k=k)),
          ("not rolled back", "none", r17(3, NO_TIMER + MAY)),
          ("rolled back", "none", f"{FALSE_LINE} The rollback lines were sent, but {form}.{NO_TIMER}"))


def test_a_refusal_before_an_apply_line_does_not_spoil_the_rollback(tmp_path: Path) -> None:
    """IX81: the refusal is the reason of the failure, not one of the rollback."""
    runs = turns(each(tmp_path, lambda k: Run(setup=(res.before("description new", 1, WORDS),), after=("end", 2), k=k)),
                 ("not rolled back", "none", None), ("rolled back", "none", None))
    assert "printed a refusal before the apply line `description new`" in runs[-1].result.why
    runs = turns(each(tmp_path, lambda k: Run(revert=T5, setup=(res.before(CONFIRM, 1, WORDS),), after=("end", 2), k=k)),
                 ("not rolled back", "confirmed", None), ("rolled back", "confirmed", None))
    assert all(x.later == [] for x in runs)


@pytest.mark.parametrize("revert,tail,last", [(T0, NO_TIMER, "none"), (T5, OWN5, "runs")])
def test_the_rollback_after_an_apply_line_never_handed(tmp_path: Path, revert: Duration | None, tail: str,
                                                       last: str) -> None:
    """IX82: the rollback goes, as today with no stop; the sentence does not say that apply lines may be there."""
    lost = res.boom(APPLY[0], 1, lambda: ConnectionError("gone"), handed=False)
    run = Run(revert=revert, setup=(lost, res.boom("no vlan 31", 1, KeyboardInterrupt))).go(tmp_path)
    assert state_of(run) == ("not rolled back", last)
    assert run.result.why.endswith(f"THE ROLLBACK WAS STOPPED (KeyboardInterrupt): 1 of 3 rollback lines were sent.{tail}")
    runs = turns(each(tmp_path, lambda k: Run(revert=revert, setup=(lost,), after=("end", 2), until=CONFIRM, k=k)),
                 ("not rolled back", last, None), ("rolled back", last, None))
    assert all(MAY not in x.result.why and "no rollback line was sent" not in x.result.why for x in runs)


# --- the time of the timer -------------------------------------------------------------------------------------

def test_the_time_is_out_while_the_apply_part_runs(tmp_path: Path) -> None:
    def c8(where: str) -> str:
        return ("The change on R1 failed: the device's own timer of 5 minute(s) ran out before the change was confirmed, "
                f"after {where}. The device goes back to its configuration of before the change by itself. No rollback "
                "line was sent. Check the device now.")
    runs = turns(each(tmp_path, lambda k: Run(revert=T5, setup=(res.cost(ENTRY5, 1, 290),), after=(ENTRY5, 1), k=k)),
                 ("not made", "unsure", None), ("not made", "runs", None),
                 ("not confirmed", "runs", c8("0 of 2 apply lines had been sent")))
    assert all(not [x for x in run.lines if x in (*APPLY, *RB)] for run in runs)
    three = [*APPLY, " no shutdown"]
    for run in each(tmp_path, lambda k: Run(revert=T5, apply=three, setup=(res.cost("description new", 1, 290),),
                                            after=("description new", 1), k=k)):
        if run.limit:
            continue
        assert not [x for x in run.lines if x in ("no shutdown", *RB)]
        assert run.result.why == c8("2 of 3 apply lines had been sent") and state_of(run) == ("not confirmed", "runs") or \
            "No rollback line was sent: the device's own timer of 5 minute(s) ran out before the rollback started" in \
            run.result.why, (run.where, run.result.why)

    def late(b: Any, mp: pytest.MonkeyPatch) -> None:
        res.clocked(b, mp)

    def slow(show: Any) -> bool:
        run_now.bench.kit.clock[0] += 290
        return True

    def make(k: int) -> Run:
        nonlocal run_now
        run_now = Run(revert=T5, setup=(late,), checks=slow, after=("out", 1), k=k)
        return run_now
    run_now = Run()
    turns(each(tmp_path, make), ("not confirmed", "runs", C7), ("not confirmed", "runs", c8("all 2 apply lines went in")))


# --- the close, and an open session of the program ----------------------------------------------------------------

def test_a_stop_while_the_session_closes(tmp_path: Path) -> None:
    run = Run(setup=(res.close_stops,)).go(tmp_path)
    run.is_("done", "none", "The change on R1 was made. The program was stopped (KeyboardInterrupt) while Bogolang ended "
            "the change.", told=False)
    run = Run(checks=res.FALSE, setup=(res.close_stops,)).go(tmp_path)
    run.is_("rolled back", "none", R1)
    assert type(run.raised) is KeyboardInterrupt


def test_an_error_of_the_close_comes_after_the_sentence(tmp_path: Path) -> None:
    def breaks(b: Any, mp: pytest.MonkeyPatch) -> None:
        b.kit.close_stop = OSError("gone")
    run = Run(checks=res.FALSE, setup=(breaks, res.boom("no vlan 32", 1, KeyboardInterrupt))).go(tmp_path)
    assert isinstance(run.raised, OSError)
    run.is_("not rolled back", "none", r17(2, NO_TIMER + MAY))


def test_an_open_session_is_not_closed_and_the_sentence_says_where_it_stands(tmp_path: Path) -> None:
    run = Run(own=False, checks=res.FALSE, setup=(res.boom("no vlan 31", 1, KeyboardInterrupt),)).go(tmp_path)
    run.is_("not rolled back", "none", r17(1, NO_TIMER + MAY) + OPEN)
    assert not run.closed and run.bench.kit._unsure is True
    turns(each(tmp_path, lambda k: Run(own=False, after=(ENTRY, 1), until=APPLY[0], k=k)),
          ("not made", "none", B4 + OPEN), ("not made", "none", IM4 + OPEN))
    run = Run(own=False, setup=(res.boom(ENTRY, 1, KeyboardInterrupt, handed=False),)).go(tmp_path)
    assert OPEN not in run.result.why
    for run in each(tmp_path, lambda k: Run(own=False, revert=T5, after=("out", 1), until=CONFIRM, k=k)):
        assert run.limit or run.result.why == C7 and run.bench.kit.ready is None  # the last `end` was judged good
    run = Run(own=False).go(tmp_path)
    assert not hasattr(run.bench.kit, "_unsure")  # with no stop nothing is marked


@pytest.mark.parametrize("ip", [V4, V6])
def test_the_open_session_after_an_ending_already_judged(tmp_path: Path, ip: str) -> None:
    """IS-9 and IS-26: the judged words stay, and the sentence says that the session may stand in configuration mode."""
    refused = (res.prompt("end", 2, "R1(config)#"),)
    words = (f"{FALSE_LINE} The rollback lines were sent, but the device refused `end` after them (the prompt after it is "
             f"R1(config)#, still in configuration mode).{NO_TIMER}{OPEN}")
    turns(each(tmp_path, lambda k: Run(ip=ip, own=False, checks=res.FALSE, setup=refused, after=("end", 2), k=k)),
          ("not rolled back", "none", r17(3, NO_TIMER + MAY) + OPEN), ("rolled back", "none", words))
    late = (res.boom(ENTRY, 1, lambda: TimeoutError("late")),)
    got = [x for x in each(tmp_path, lambda k: Run(ip=ip, own=False, setup=late, after=(ENTRY, 1), k=k)) if not x.limit]
    assert all(x.result.why.endswith(OPEN) and x.result.why.count(OPEN) == 1 and x.err == x.result.why + "\n"
               for x in got), [(x.k, x.where, x.result.why) for x in got if not x.result.why.endswith(OPEN)][:2]
    # refused by a mark, or the last `end` judged good: nothing about configuration mode
    for run in each(tmp_path, lambda k: Run(ip=ip, own=False, setup=_refused(ENTRY), after=(ENTRY, 1), k=k)):
        assert run.limit or not (OPEN in run.result.why and "refused" in run.result.why), run.where
    assert "refused" in run.result.why
    runs = [x for x in each(tmp_path, lambda k: Run(ip=ip, own=False, checks=res.FALSE, after=("end", 2), k=k))]
    assert OPEN in runs[0].result.why and OPEN not in runs[-1].result.why


def test_where_the_error_of_an_ending_passes(tmp_path: Path) -> None:
    """IS-21 (l): the only two lines where a stop takes the sentence of an error away. All else is right."""
    silent = []
    for run in each(tmp_path, lambda k: Run(named=True, revert=T5, setup=_refused(CONFIRM), after=(CONFIRM, 1), k=k)):
        assert state_of(run) in (("in doubt", "unsure"), ("not confirmed", "runs")) and run.closed
        if not run.err or not run.result.stopped:
            assert (run.err, run.result.stopped, state_of(run)) == ("", "", ("not confirmed", "runs"))
            assert run.result.why.startswith("The change on R1 was not confirmed: the device refused")
            silent.append((run.outer, run.where.split(":")[0]))
    assert silent == [(False, "except Exception"), (True, "if kind is not None and not (self._r._attached and "
                                                    "issubclass(kind, Exception))")]


CASES_WIRE = ["entry", "apply", "in the rollback", "after the rollback", "good"]


@pytest.mark.parametrize("own", [True, False])
@pytest.mark.parametrize("case", CASES_WIRE)
def test_the_close_writes_nothing_after_a_stop(honest: Any, monkeypatch: pytest.MonkeyPatch, case: str, own: bool,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    """Through the package's own close: a stop between two lines, right after an answer was read."""
    at = {"entry": (ENTRY, 1), "apply": ("description new", 1), "in the rollback": ("description old", 1),
          "after the rollback": ("end", 2), "good": ("end", 1)}[case]
    seen: dict[str, int] = {}
    mark = [-1]
    sort = change.platforms.sort_answer

    def stops(platform: str, lines: list[str]) -> Any:
        """The judging of the answer of the line: the stop comes just behind it."""
        if mark[0] < 0:
            key = honest.written[-1].strip()
            if key != seen.get("last"):  # type: ignore[comparison-overlap]
                seen["last"] = key  # type: ignore[assignment]
                seen[key] = seen.get(key, 0) + 1
            if (key, seen[key]) == at and case != "good":
                mark[0] = len(honest.written)
                raise KeyboardInterrupt
        return sort(platform, lines)
    monkeypatch.setattr(change.platforms, "sort_answer", stops)
    d = rec.dev()
    target: Any = d if own else device.ssh(d)

    def test_(show: Any) -> bool:
        if case == "good":
            mark[0] = len(honest.written)
            return True
        return "rollback" not in case
    with pytest.raises(KeyboardInterrupt), __bogo_change__(target) as c:
        c.section("apply")
        for x in rec.APPLY:
            c.line(x)
        c.section("rollback")
        for x in rec.ROLLBACK:
            c.line(x)
        c.section("verify")
        c.check(test_, "the test")
        if case == "good":
            raise KeyboardInterrupt
    after = [x.strip() for x in honest.written[mark[0]:]]
    if case in ("apply", "good"):  # the rollback of the stop, and nothing behind its `end`
        back = [x.strip() for x in rec.ROLLBACK]
        assert after == (["end"] if case == "apply" else []) + [ENTRY, *back, "end"]
    else:
        assert after == []
    assert honest.transport.closed is own
    said = capsys.readouterr().err
    assert said.endswith(OPEN + "\n") == (not own and case in ("entry", "in the rollback", "after the rollback"))
    if not own:  # the program goes on with it: the cancel key first; and its close writes nothing
        n = len(honest.written)
        target.close()
        assert honest.written[n:] == [] and honest.transport.closed


def test_the_open_session_finds_its_prompt_first(honest: Any) -> None:
    s = device.ssh(rec.dev())
    with pytest.raises(KeyboardInterrupt), __bogo_change__(s) as c:
        c.section("apply")
        c.line("description new")
        c.section("rollback")
        c.line("description old")
        c.section("verify")
        raise KeyboardInterrupt
    n = len(honest.written)
    setattr(s._t, "_settles", True)  # as the constructor sets it for ios, iosxe, nxos and asa
    assert "up" in str(s.run("show version"))
    assert honest.written[n] == "\x03"


# --- as NAME, dry, replay, Junos ----------------------------------------------------------------------------------

def test_the_outer_guard_keeps_an_ending_that_was_made(tmp_path: Path) -> None:
    run = Run(named=True, checks=res.FALSE, setup=(res.boom("no vlan 31", 1, KeyboardInterrupt),)).go(tmp_path)
    run.is_("not rolled back", "none", r17(1, NO_TIMER + MAY))


def test_the_outer_guard_names_the_first_stop(tmp_path: Path) -> None:
    """A first stop left the block, and a second one fell on the first line of the way out."""
    for got in each(tmp_path, lambda k: Run(named=True, revert=T5, error=KeyboardInterrupt, after=("end", 1), until=ENTRY,
                                            k=k, stop=lambda: SystemExit(3))):
        assert got.result.state != "applied", got.where
        if got.limit:
            assert state_of(got) == ("in doubt", "unsure") and got.result.stopped == KI
            assert got.later == []


@pytest.mark.parametrize("verify", [True, False])
def test_a_dry_run_says_nothing(tmp_path: Path, verify: bool) -> None:
    for run in each(tmp_path, lambda k: Run(verify=verify, setup=(res.dry,), k=k)):
        if run.result is None or run.name in ("__enter__", "_set") and run.result.state == "new" or run.limit:
            continue
        assert run.result.state in ("dry", "not made"), (run.name, run.where)
        assert run.err == "" and run.lines == []


def test_a_replay_ends_as_a_live_session(tmp_path: Path) -> None:
    """A replay prints no prompt: the entry is judged taken, and the endings are the same."""
    real: list[Any] = []

    def setup(b: Any, mp: pytest.MonkeyPatch) -> None:
        res.replay(b, mp)
        line = device._Replay.config_line

        def stops(self: Any, text: str) -> str:
            real.append(text.strip())
            if text.strip() == "no vlan 31":
                self.handed = True
                raise KeyboardInterrupt
            return line(self, text)
        mp.setattr(device._Replay, "config_line", stops)
    run = Run(checks=res.FALSE, setup=(setup,)).go(tmp_path)
    run.is_("not rolled back", "none", r17(1, NO_TIMER + MAY))
    assert real[-1] == "no vlan 31"


def test_the_outer_guard_leaves_junos_alone() -> None:
    d = Device(name="edge1", ip=IP(V4), platform="junos")
    guard = __bogo_result__()
    r = guard.__enter__()
    __bogo_change__(d, None, result=r).__enter__()
    r._set(state="applied")
    guard.__exit__(KeyboardInterrupt, KeyboardInterrupt(), None)
    assert (r.state, r.stopped, r.why) == ("applied", "", "")


def test_with_no_stop_the_error_is_the_one_of_the_change(tmp_path: Path) -> None:
    run = Run(checks=res.FALSE).go(tmp_path)
    assert isinstance(run.raised, ChangeError) and str(run.raised) == R1 and run.err == ""
    assert run.result.stopped == ""
