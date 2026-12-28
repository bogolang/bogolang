"""Piece 2c-2 of 0.3.0, step B-i (DESIGN.md 90.44 part B): the result of a change as a value. Independent tests.

Written from the contract (90.44 B4 to B10, B14 B-i, B20, B21; part A for the sentences) before the
code of B-i, by a worker that did not read the change code. Nothing here connects anywhere: the
fakes of the earlier independent files are imported, not edited (`Rack` of
tests/test_rollback_goes_on_independent.py for the IOS family, the Junos `JLab` of
tests/test_change_says_independent.py); where a fake lacks a switch, it is subclassed here.

No test here uses the word `as` (step B-ii). The result is read through `e.change` of the
`ChangeError` a failed change raises (B4), and, for a change that worked and for the endings a stop
reaches, through the private result the change object holds (B14 B-i allows it): see `result_of`.

Where the contract gives one outcome, the test asserts it. Where it leaves a choice, the test takes
the most literal reading and says so in a comment marked AMBIGUOUS, with the line of DESIGN.md.
"""
from __future__ import annotations

import csv
import io
import sys
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import test_change_record_independent as rec  # the fakes of 2a, not edited
import test_change_says_independent as says  # the Junos lab of 2c-1, not edited
import test_junos_change_independent as jx  # the Junos fakes, not edited
import test_rollback_goes_on_independent as gx  # Rack, the fake of 2b, not edited

from bogolang import device, flow, prelude
from bogolang.change import ChangeError, __bogo_change__, _forget_all
from bogolang.device import Device, Session
from bogolang.net import IP
from bogolang.output import export, table
from bogolang.reach import Moment
from bogolang.units import Duration

REAL_SSH = device.ssh  # for a replay only: device._Live stays replaced, so nothing can connect

# =============================================================================================
# How a test reaches the result
# =============================================================================================

# The private attribute of the change object that holds its `Change` (B14 B-i: "through the private
# result the change object holds"). The builder chooses the name: SET THIS ONE CONSTANT TO IT.
PRIVATE = "_result"


def result_of(source: Any) -> Any:
    """The `Change` of a change. A `ChangeError` gives it the public way, `e.change` (B4). Anything
    else is the change object made by `__bogo_change__`, and its private result is read."""
    if isinstance(source, ChangeError):
        return source.change
    return getattr(source, PRIVATE)


# =============================================================================================
# The names of the contract
# =============================================================================================

# B5 and B9.2: the scalar fields of `Change`, in their order; the list fields are properties
CHANGE_FIELDS = ["device", "name", "state", "done", "dry", "rolled_back", "revert_after", "timer", "stopped",
                 "apply_total", "rollback_total", "rollback_went", "rollback_refused", "rollback_not_sent",
                 "backup", "started", "lasted", "why", "refused"]
LIST_FIELDS = ["lines", "applied", "warnings"]
# B6 and B9.2: the fields of `ChangeLine`, in their order
LINE_FIELDS = ["section", "text", "state", "kind", "answer", "said", "why", "own", "prompt", "start", "lasted"]
STATES = {"new", "dry", "applied", "done", "rolled back", "not rolled back", "not made", "not confirmed", "in doubt"}
TIMERS = {"none", "runs", "confirmed", "unsure"}
IOS_SECTIONS = {"open", "read", "timer", "apply", "verify", "confirm", "rollback"}
JUNOS_SECTIONS = {"open", "read", "enter", "apply", "compare", "check", "commit", "verify", "confirm", "rollback", "leave"}
KINDS = {"", "information", "warning", "refusal"}

INVALID = gx.INVALID
EXIT_MARK = gx.EXIT_MARK
LEFT = says.LEFT  # " The program was stopped (KeyboardInterrupt) while Bogolang left configuration mode."
ENTRY5 = "configure terminal revert timer 5"
MIN5 = Duration(5, "min")
WARN = "% Warning: use /31 mask on non point-to-point interface cautiously"  # a warning on IOS-XE (2a)
APPLY = ["interface GigabitEthernet1/0/48", " description new"]
RB = ["no vlan 30", "no vlan 31", "no vlan 32"]
SWITCHPORT = gx.SWITCHPORT
EDGE = jx.EDGE  # edge1, Junos
J_LOST = "session closed by the device"


def flat(text: str) -> str:
    return " ".join(text.split())


def rdev(name: str = "R1", platform: str = "iosxe") -> Device:
    return Device(name=name, ip=IP("192.0.2.1"), platform=platform)


TRUE: Callable[[Callable[[str], Any]], bool] = lambda show: True
FALSE: Callable[[Callable[[str], Any]], bool] = lambda show: False


def reads(show: Callable[[str], Any]) -> bool:
    return "up" in str(show("show clock"))


# =============================================================================================
# The fakes, and one change driven as the rewritten block drives it
# =============================================================================================

class Kit(gx.Rack):
    """Rack, with what these tests need more: an entry or `configure confirm` refused or answered
    with words, a read that fails, a close cut by a stop, and the prompt after each line kept."""

    def __init__(self, name: str = "R1") -> None:
        super().__init__(name)
        self.after: list[tuple[str, str | None]] = []  # (line, the prompt printed after it; None: cut short)
        self.read_fail: dict[str, tuple[BaseException, bool]] = {}  # command: (error, handed over)
        self.close_stop: BaseException | None = None

    def _run(self, line: str, key: str, occ: int) -> str:
        if key.startswith("configure") and key in self.refuse:
            self._arr(line, "refused")
            return self.refuse[key]
        got = super()._run(line, key, occ)
        if key == "configure confirm" and key in self.say:
            return self.say[key]
        return got

    def config_line(self, line: str) -> str:
        try:
            out = super().config_line(line)
        except BaseException:
            self.after.append((line, None))  # cut short: no prompt was read
            raise
        self.after.append((line, self.last_prompt))
        return out

    def send(self, command: str, change: bool = False) -> str:
        if command in self.read_fail:
            error, handed = self.read_fail[command]
            self.log.append(("send", command))
            self.reads.append((command, change))
            self.last_prompt, self.wrote, self.handed = "", command, handed
            raise error
        return super().send(command, change)

    def close(self) -> None:
        super().close()
        if self.close_stop is not None:
            stop, self.close_stop = self.close_stop, None
            raise stop


class Bench:
    """One Kit per Cisco device name, one Junos lab, and every change object made, in order."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.kits: dict[str, Kit] = {"R1": Kit()}
        self.j = says.JLab()
        self.cms: list[Any] = []
        self.open_error: BaseException | None = None

    @property
    def kit(self) -> Kit:
        return self.kits["R1"]

    def ssh(self, d: Device, via: Device | None = None, **kw: Any) -> Session:
        if self.open_error is not None:
            raise self.open_error
        if d.platform == "junos":
            return self.j.ssh(d)
        kit = self.kits.setdefault(d.name, Kit(d.name))
        kit.platform = d.platform
        return Session(d, kit)  # type: ignore[arg-type]


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("a real connection was attempted")


def fresh(mp: pytest.MonkeyPatch, tmp: Path) -> Bench:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        mp.delenv(k, raising=False)
    mp.setenv("BOGO_NOW", "2026-11-18T09:00:00+01:00")  # jx.STAMP is 08:00 UTC of this moment
    mp.setattr(device, "_RECORD", [])
    mp.setattr(sys, "argv", [str(tmp / "main.bogo")])
    mp.setattr(device, "_Live", no_live)
    mp.setattr(device, "_login", no_live)
    b = Bench(tmp)
    mp.setattr(device, "ssh", b.ssh)
    return b


def drive(b: Bench, d: Device, apply: list[str], rollback: list[str], checks: list[Any] | None,
          revert: Duration | None, inside: Callable[[Bench], None] | None = None) -> None:
    """What the rewritten block does, with the change object kept before anything can fail.
    `inside` runs as the program's own code in the apply section, before its lines."""
    cm = __bogo_change__(d, revert)
    b.cms.append(cm)
    with cm as c:
        c.section("apply")
        if inside is not None:
            inside(b)
        for line in apply:
            c.line(line)
        c.section("rollback")
        for line in rollback:
            c.line(line)
        if checks is not None:
            c.section("verify")
            for test, text in checks:
                c.check(test, text)


# =============================================================================================
# The cases: one per row of B7 and B7a that B-i can reach
# =============================================================================================

Step = Callable[[Bench, pytest.MonkeyPatch], None]


def refuse(key: str, words: str = INVALID) -> Step:
    return lambda b, mp: b.kit.refuse.__setitem__(key, words)


def say(key: str, words: str) -> Step:
    return lambda b, mp: b.kit.say.__setitem__(key, words)


def boom(key: str, n: int, make: Callable[[], BaseException], handed: bool = True) -> Step:
    """The n-th line `key` raises; handed false: before it was handed over."""
    def step(b: Bench, mp: pytest.MonkeyPatch) -> None:
        b.kit.raise_at[(key, n)] = make()
        if not handed:
            b.kit.unhanded.add((key, n))
    return step


def prompt(key: str, n: int, text: str) -> Step:
    return lambda b, mp: b.kit.prompt_at.__setitem__((key, n), text)


def before(key: str, n: int, text: str) -> Step:
    return lambda b, mp: b.kit.before_at.__setitem__((key, n), text)


def clocked(b: Bench, mp: pytest.MonkeyPatch) -> None:
    if b.kit.clock is None:
        b.kit.clock = jx._fake_clock(mp)  # the false clock of the timer guard (90.36)


def cost(key: str, n: int, seconds: float) -> Step:
    def step(b: Bench, mp: pytest.MonkeyPatch) -> None:
        clocked(b, mp)
        b.kit.cost_at[(key, n)] = seconds
    return step


def read_fails(command: str, make: Callable[[], BaseException], handed: bool = True) -> Step:
    return lambda b, mp: b.kit.read_fail.__setitem__(command, (make(), handed))


def shows(command: str, text: str) -> Step:
    return lambda b, mp: b.kit.shows.__setitem__(command, text)


def open_fails(make: Callable[[], BaseException]) -> Step:
    return lambda b, mp: setattr(b, "open_error", make())


def close_stops(b: Bench, mp: pytest.MonkeyPatch) -> None:
    b.kit.close_stop = KeyboardInterrupt()


def dry(b: Bench, mp: pytest.MonkeyPatch) -> None:
    mp.setenv("BOGO_DRY", "1")


def replay(b: Bench, mp: pytest.MonkeyPatch) -> None:
    folder = b.tmp / "replay"
    (folder / "R1").mkdir(parents=True, exist_ok=True)
    (folder / "R1" / "show_running_config.txt").write_text("hostname R1\n", encoding="utf-8")
    mp.setenv("BOGO_REPLAY", str(folder))
    mp.setattr(device, "ssh", REAL_SSH)


def slow(seconds: float, verdict: bool) -> Callable[[Bench], list[Any]]:
    """A verify test that takes `seconds` on the false clock, then gives `verdict`."""
    def make(b: Bench) -> list[Any]:
        now = b.kit.clock
        assert now is not None

        def look(show: Callable[[str], Any]) -> bool:
            now[0] += seconds
            return verdict
        return [(look, "the test")]
    return make


def raiser(make: Callable[[], BaseException]) -> Callable[[Bench], None]:
    def inside(b: Bench) -> None:
        raise make()
    return inside


def nested(b: Bench) -> None:
    """The program runs another change, on R2, inside the apply section of this one; it fails."""
    b.kits.setdefault("R2", Kit("R2")).refuse["description new"] = INVALID
    drive(b, rdev("R2"), APPLY, RB, [(TRUE, "the test")], None)


def J_STEP(cmd: str, make: Callable[[Bench], Any]) -> Step:
    return lambda b, mp: b.j.queue.__setitem__(cmd, [make(b)])


def J_PREFIX(cmd: str, make: Callable[[Bench], Any]) -> Step:
    return lambda b, mp: b.j.prefix.__setitem__(cmd, make(b))


def jstop(b: Bench) -> BaseException:
    return b.j.stop


def jlost(b: Bench) -> BaseException:
    return ConnectionError(J_LOST)


def setup_of(*steps: Step, **kw: Any) -> Callable[[Bench, pytest.MonkeyPatch], dict[str, Any]]:
    def setup(b: Bench, mp: pytest.MonkeyPatch) -> dict[str, Any]:
        for s in steps:
            s(b, mp)
        got = dict(kw)
        if callable(got.get("checks")):
            got["checks"] = got["checks"](b)
        return got
    return setup


def j_slow(b: Bench, mp: pytest.MonkeyPatch) -> None:
    b.__dict__["jnow"] = jx._fake_clock(mp)


def j_slow_checks(b: Bench) -> list[Any]:
    return [jx._slow(b.__dict__["jnow"], 31)]


def j_cost(line: str, seconds: float) -> Step:
    """The answer to `line` takes `seconds` on the false clock. A line that ends with a space is a beginning."""
    def step(b: Bench, mp: pytest.MonkeyPatch) -> None:
        j_slow(b, mp)
        now, answer = b.__dict__["jnow"], b.j.answer

        def slow_answer(cmd: str) -> str:
            got = answer(cmd)
            if cmd == line or (line.endswith(" ") and cmd.startswith(line)):
                now[0] += seconds
            return got
        mp.setattr(b.j, "answer", slow_answer)
    return step


def j_no_answer(b: Bench, mp: pytest.MonkeyPatch) -> None:
    """The read of the verify part gets no answer, and the answer never comes (DESIGN.md 91.22)."""
    b.j.queue["run show configuration system ntp"] = [TimeoutError("late")]

    def never(self: Any) -> None:
        raise TimeoutError("the device did not finish its answer")
    mp.setattr(jx.FakeTransport, "catch_up", never)


def j_hides(show: Callable[[str], Any]) -> bool:
    try:
        show("configuration system ntp")
    except Exception:
        pass
    return True


@dataclass(frozen=True)
class Case:
    id: str
    setup: Callable[[Bench, pytest.MonkeyPatch], dict[str, Any]]
    state: str
    rolled_back: bool
    timer: str
    ends: str = "change"  # change: a ChangeError of this change; stop; other: an error of today or the program's; none
    why: str | Callable[[Out], str] | None = None  # a sentence made for the result only (B5 why, step 3)
    quiet: bool = False  # nothing printed by Bogolang for this ending
    began: bool = False  # the rollback began (B6)
    counts: tuple[int, int, int, int, int, int] | None = None  # N, K, J, F, L, E (B6)
    junos: bool = False
    maybe: bool = False  # J7b, J8b: not known whether the rollback's commit was made (B9.1)
    apply_rows: bool = True  # the apply section began: its rows (own false) are P in number (B6)
    dry: bool = False
    replay: bool = False


def j_case(id: str, setup: Callable[[Bench, pytest.MonkeyPatch], dict[str, Any]], state: str, rolled_back: bool,
           timer: str, **kw: Any) -> Case:
    return Case(id, setup, state, rolled_back, timer, junos=True, **kw)


C_FALSE = [(FALSE, "the test")]
STOP = KeyboardInterrupt
LOST: Callable[[], BaseException] = lambda: ConnectionError("lost")
CLOSED: Callable[[], BaseException] = lambda: OSError("the session is closed")
LATE: Callable[[], BaseException] = lambda: TimeoutError(rec.CONFIRM_LATE)
ALL3 = (3, 0, 0, 0, 0, 0)
NONE3 = (0, 0, 3, 0, 0, 0)

A2_ERR = "The change on R1 was not made: the block ended with an error before anything was sent ({})."
A2_STOP = "The change on R1 was not made: the program was stopped (KeyboardInterrupt) before anything was sent."
E1_STOP = ("The change on R1 was not made: the program was stopped (KeyboardInterrupt) while the session was opened. "
           "Nothing was sent.")
E3_STOP = ("The change on R1 was not made: the program was stopped (KeyboardInterrupt) during the backup read. "
           "Nothing was sent.")
J1S = ("The change on edge1 was made and confirmed. The program was stopped (KeyboardInterrupt) while Bogolang left "
       "configuration mode.")

IOS_CASES = [
    # B7, before the change is sent (B3.5, A2; B5 why step 3)
    Case("A2-error", setup_of(inside=raiser(lambda: ValueError("bad value"))), "not made", False, "none",
         ends="other", why=A2_ERR.format("ValueError: bad value"), quiet=True, apply_rows=False),
    Case("A2-error-no-words", setup_of(inside=raiser(lambda: ValueError())), "not made", False, "none",
         ends="other", why=A2_ERR.format("ValueError"), quiet=True, apply_rows=False),
    Case("A2-own-ChangeError", setup_of(inside=raiser(lambda: ChangeError("my own words", "R1", False))),
         "not made", False, "none", ends="other", why=A2_ERR.format("ChangeError: my own words"), quiet=True,
         apply_rows=False),
    Case("A2-inner-change", setup_of(inside=nested), "not made", False, "none", ends="other",
         why=lambda o: A2_ERR.format(f"ChangeError: {o.error}"), apply_rows=False),
    Case("A2-stop", setup_of(inside=raiser(STOP)), "not made", False, "none", ends="stop", why=A2_STOP, quiet=True,
         apply_rows=False),
    Case("A3-no-apply", setup_of(apply=[]), "not made", False, "none", apply_rows=False),
    Case("A3-no-rollback", setup_of(rollback=[]), "not made", False, "none", apply_rows=False),
    Case("E1", setup_of(open_fails(lambda: ConnectionError("refused"))), "not made", False, "none", ends="other",
         apply_rows=False),
    Case("E1-stop", setup_of(open_fails(STOP)), "not made", False, "none", ends="stop", why=E1_STOP, quiet=True,
         apply_rows=False),
    Case("E2-failed", setup_of(read_fails("show running-config", LOST)), "not made", False, "none", ends="other",
         apply_rows=False),
    Case("E2-not-sent", setup_of(read_fails("show running-config", LOST, handed=False)), "not made", False, "none",
         ends="other", apply_rows=False),
    Case("E2-time-out", setup_of(read_fails("show running-config", lambda: TimeoutError("no answer"))), "not made",
         False, "none", ends="other", apply_rows=False),
    Case("E3-handed", setup_of(read_fails("show running-config", STOP)), "not made", False, "none", ends="stop",
         why=E3_STOP, quiet=True, apply_rows=False),
    Case("E3-not-handed", setup_of(read_fails("show running-config", STOP, handed=False)), "not made", False, "none",
         ends="stop", why=E3_STOP, quiet=True, apply_rows=False),
    Case("E4", setup_of(shows("show running-config", INVALID)), "not made", False, "none", apply_rows=False),
    # B7, the entry
    Case("B1a", setup_of(refuse("configure terminal")), "not made", False, "none"),
    Case("B1a-timer", setup_of(refuse(ENTRY5), revert=MIN5), "not made", False, "none"),
    Case("B1b", setup_of(prompt(ENTRY5, 1, "R1#"), revert=MIN5), "not made", False, "unsure"),
    Case("B1c", setup_of(prompt("configure terminal", 1, "R1#")), "not made", False, "none"),
    Case("B2", setup_of(boom("configure terminal", 1, LOST)), "not made", False, "none"),
    Case("B2-timer", setup_of(boom(ENTRY5, 1, LOST), revert=MIN5), "not made", False, "unsure"),
    Case("B3", setup_of(boom("configure terminal", 1, LOST, handed=False)), "not made", False, "none"),
    Case("B3-timer", setup_of(boom(ENTRY5, 1, LOST, handed=False), revert=MIN5), "not made", False, "none"),
    Case("B4", setup_of(boom("configure terminal", 1, STOP)), "not made", False, "none", ends="stop"),
    Case("B4-timer", setup_of(boom(ENTRY5, 1, STOP), revert=MIN5), "not made", False, "unsure", ends="stop"),
    Case("B5", setup_of(boom("configure terminal", 1, STOP, handed=False)), "not made", False, "none", ends="stop"),
    Case("B5-timer", setup_of(boom(ENTRY5, 1, STOP, handed=False), revert=MIN5), "not made", False, "none",
         ends="stop"),
    # B7, no failure, and the confirmation
    Case("C1", setup_of(), "done", False, "none", ends="none"),
    Case("C1-warning", setup_of(say("description new", WARN)), "done", False, "none", ends="none"),
    Case("C1-read", setup_of(shows("show clock", "up"), checks=[(reads, "the test")]), "done", False, "none",
         ends="none"),
    Case("C2", setup_of(revert=MIN5), "done", False, "confirmed", ends="none"),
    Case("C3a", setup_of(refuse("configure confirm"), revert=MIN5), "not confirmed", False, "runs"),
    Case("C3b", setup_of(boom("configure confirm", 1, LOST, handed=False), revert=MIN5), "not confirmed", False,
         "runs"),
    Case("C3c", setup_of(boom("configure confirm", 1, CLOSED), revert=MIN5), "in doubt", False, "unsure"),
    Case("C4", setup_of(boom("configure confirm", 1, LATE), revert=MIN5), "in doubt", False, "unsure"),
    Case("C5", setup_of(say("configure confirm", rec.UNKNOWN), revert=MIN5), "in doubt", False, "unsure"),
    Case("C6", setup_of(boom("configure confirm", 1, STOP), revert=MIN5), "in doubt", False, "unsure", ends="stop"),
    Case("C7", setup_of(boom("configure confirm", 1, STOP, handed=False), revert=MIN5), "not confirmed", False,
         "runs", ends="stop"),
    Case("C8", setup_of(clocked, checks=slow(280, True), revert=MIN5), "not confirmed", False, "runs"),
    # C9 leads to a row R; with every rollback line taken, R1 with `confirmed` (B7 R1 "confirmed after C9")
    Case("C9-R1", setup_of(before("configure confirm", 1, INVALID), revert=MIN5), "rolled back", True,
         "confirmed", began=True, counts=ALL3),
    # B7, the rollback
    Case("R1", setup_of(checks=C_FALSE), "rolled back", True, "none", began=True, counts=ALL3),
    Case("R1-after-a-refused-apply-line", setup_of(refuse("description new")), "rolled back", True, "none",
         began=True, counts=ALL3),
    Case("R2", setup_of(checks=C_FALSE, revert=MIN5), "rolled back", True, "confirmed", began=True, counts=ALL3),
    Case("R3", setup_of(boom("end", 2, LOST), checks=C_FALSE), "rolled back", True, "none", began=True,
         counts=ALL3),
    Case("R3-timer", setup_of(boom("end", 2, LOST), checks=C_FALSE, revert=MIN5), "rolled back", True, "runs",
         began=True, counts=ALL3),
    Case("R4", setup_of(prompt("end", 2, "R1(config)#"), checks=C_FALSE), "rolled back", True, "none", began=True,
         counts=ALL3),
    Case("R4-timer", setup_of(prompt("end", 2, "R1(config)#"), checks=C_FALSE, revert=MIN5), "rolled back", True,
         "confirmed", began=True, counts=ALL3),
    Case("R5a", setup_of(refuse("configure confirm"), checks=C_FALSE, revert=MIN5), "rolled back", True, "runs",
         began=True, counts=ALL3),
    Case("R5a-not-handed", setup_of(boom("configure confirm", 1, LOST, handed=False), checks=C_FALSE, revert=MIN5),
         "rolled back", True, "runs", began=True, counts=ALL3),
    Case("R5b", setup_of(boom("configure confirm", 1, CLOSED), checks=C_FALSE, revert=MIN5), "rolled back", True,
         "unsure", began=True, counts=ALL3),
    Case("R6", setup_of(boom("configure confirm", 1, LATE), checks=C_FALSE, revert=MIN5), "rolled back", True,
         "unsure", began=True, counts=ALL3),
    Case("R7", setup_of(say("configure confirm", rec.UNKNOWN), checks=C_FALSE, revert=MIN5), "rolled back", True,
         "unsure", began=True, counts=ALL3),
    Case("R8", setup_of(boom("configure confirm", 1, STOP), checks=C_FALSE, revert=MIN5), "rolled back", True,
         "unsure", ends="stop", began=True, counts=ALL3),
    Case("R9", setup_of(boom("configure confirm", 1, STOP, handed=False), checks=C_FALSE, revert=MIN5),
         "rolled back", True, "runs", ends="stop", began=True, counts=ALL3),
    Case("R10", setup_of(cost("end", 2, 280), checks=C_FALSE, revert=MIN5), "rolled back", True, "runs",
         began=True, counts=ALL3),
    Case("R11", setup_of(before("configure confirm", 1, INVALID), checks=C_FALSE, revert=MIN5), "not rolled back",
         False, "confirmed", began=True, counts=ALL3),
    Case("R12", setup_of(boom("configure terminal", 2, LOST), checks=C_FALSE), "not rolled back", False, "none",
         began=True, counts=NONE3),
    # with a timer the change's entry is ENTRY5, so the rollback's entry is the first plain `configure terminal`
    Case("R12-timer", setup_of(boom("configure terminal", 1, LOST), checks=C_FALSE, revert=MIN5), "not rolled back",
         False, "runs", began=True, counts=NONE3),
    Case("R13", setup_of(boom("no vlan 31", 1, LOST), checks=C_FALSE), "not rolled back", False, "none",
         began=True, counts=(1, 0, 1, 1, 0, 0)),
    Case("R15", setup_of(checks=C_FALSE, rollback=["no vlan 30", "exit", "no vlan 31"]), "not rolled back", False,
         "none", began=True, counts=(1, 0, 1, 0, 1, 0)),
    Case("R16", setup_of(refuse("no vlan 30"), before("end", 2, INVALID), checks=C_FALSE,
                         rollback=["no vlan 30", "no vlan 31"]),
         "not rolled back", False, "none", began=True, counts=(1, 1, 0, 0, 0, 0)),
    Case("R17", setup_of(boom("no vlan 31", 1, STOP), checks=C_FALSE), "not rolled back", False, "none",
         ends="stop", began=True),
    # AMBIGUOUS (B7 R18, line 17571; B6 line 17429 "when R18 marked its lines"): the second stop is put on the
    # `end` that follows a first stop at an apply line; every rollback line is then a row `not sent`.
    Case("R18", setup_of(boom("description new", 1, STOP), boom("end", 1, STOP)), "not rolled back", False, "none",
         ends="stop", began=True, counts=NONE3),
    # AMBIGUOUS (B7 line 17572 against B6 line 17429): R19 says no rollback line was sent, and the header of the
    # rows R (line 17549) says the rollback began in every row R. Read literally: rows `not sent`, J = M.
    Case("R19", setup_of(clocked, checks=slow(280, False), revert=MIN5), "not rolled back", False, "runs",
         began=True, counts=NONE3),
    Case("R20", setup_of(cost("no vlan 30", 1, 280), checks=C_FALSE, revert=MIN5), "not rolled back", False, "runs",
         began=True, counts=(1, 0, 2, 0, 0, 0)),
    Case("R21", setup_of(refuse("no vlan 29"), checks=C_FALSE, revert=MIN5,
                         rollback=["no vlan 29", "no vlan 30", "exit", "no vlan 31"]),
         "not rolled back", False, "runs", began=True, counts=(2, 1, 1, 0, 0, 0)),
    Case("R21-exit-of-Bogolang", setup_of(refuse(SWITCHPORT), checks=C_FALSE, rollback=list(gx.DOCS)),
         "not rolled back", False, "none", began=True, counts=(2, 1, 0, 0, 0, 0)),
    Case("R22", setup_of(refuse("logging host 198.51.100.7"), checks=C_FALSE,
                         rollback=["logging host 198.51.100.7", "snmp-server location ROOM-2",
                                   "no logging host 192.0.2.50"]),
         "not rolled back", False, "none", began=True, counts=(0, 1, 2, 0, 0, 0)),
    Case("R23", setup_of(prompt("description old", 1, ""), checks=C_FALSE,
                         rollback=["interface GigabitEthernet1/0/2", " description old", " shutdown"]),
         "not rolled back", False, "none", began=True, counts=(2, 0, 1, 0, 0, 0)),
    # B7 S1: a stop during the close while the ChangeError of R1 was in flight
    Case("S1", setup_of(close_stops, checks=C_FALSE), "rolled back", True, "none", ends="stop", began=True,
         counts=ALL3),
    # B8: a stop that cuts a verify read; the rollback follows (90.18)
    Case("B8", setup_of(read_fails("show clock", STOP), checks=[(reads, "the test")]), "rolled back", True, "none",
         ends="stop", began=True, counts=ALL3),
    # X1, X2
    Case("X1", setup_of(dry, revert=MIN5), "dry", False, "none", ends="none", dry=True, counts=NONE3),
    Case("X1-no-timer", setup_of(dry), "dry", False, "none", ends="none", dry=True, counts=NONE3),
    Case("X2", setup_of(replay, checks=None), "done", False, "none", ends="none", replay=True),
    Case("X2-rollback", setup_of(replay, checks=C_FALSE), "rolled back", True, "none", began=True, counts=ALL3,
         replay=True),
]

J_FALSE = [jx.FALSE]
MIN1 = Duration(1, "min")
J_ENDINGS: dict[str, tuple[Callable[[Bench, pytest.MonkeyPatch], dict[str, Any]], str, bool, str, dict[str, Any]]] = {
    "J1": (setup_of(), "done", False, "confirmed", {"ends": "none"}),
    "J2": (setup_of(J_STEP(jx.APPLY[0], lambda b: "\nsyntax error.")), "not made", False, "none", {}),
    "J3": (setup_of(J_PREFIX("commit confirmed", jlost)), "in doubt", False, "unsure", {}),
    "J4a": (setup_of(j_slow, checks=j_slow_checks, revert=Duration(1, "min")), "not confirmed", False, "runs", {}),
    "J4b": (setup_of(J_STEP("commit", lambda b: "error: commit failed: (missing mandatory statements)")),
            "not confirmed", False, "runs", {}),
    "J4c": (setup_of(J_STEP("commit", jlost)), "in doubt", False, "unsure", {}),
    "J5": (setup_of(checks=J_FALSE), "rolled back", True, "confirmed", {"began": True, "counts": (1, 0, 0, 0, 0, 0)}),
    "J6": (setup_of(J_STEP("rollback 1", lambda b: "\nsyntax error."), checks=J_FALSE), "not rolled back", False,
           "runs", {"began": True, "counts": (0, 1, 0, 0, 0, 0)}),
    "J7a": (setup_of(J_STEP("rollback 1", jlost), checks=J_FALSE), "not rolled back", False, "runs",
            {"began": True, "counts": (0, 0, 0, 1, 0, 0)}),
    "J7b": (setup_of(J_STEP("commit", jlost), checks=J_FALSE), "not rolled back", False, "unsure",
            {"began": True, "counts": (0, 0, 0, 0, 0, 1), "maybe": True}),
    # DESIGN.md 91.22: the device's own timer, a rollback that changes nothing, an answer that never comes
    "SM1a": (setup_of(j_cost("commit confirmed ", 31), checks=J_FALSE, revert=MIN1), "not rolled back", False, "runs",
             {"began": True, "counts": (0, 0, 1, 0, 0, 0)}),
    "SM1b": (setup_of(j_cost("rollback 1", 31), checks=J_FALSE, revert=MIN1), "not rolled back", False, "runs",
             {"began": True, "counts": (0, 0, 0, 0, 0, 1)}),
    "SM5": (setup_of(j_cost("commit confirmed ", 31), revert=MIN1), "not confirmed", False, "runs", {}),
    "SM6": (setup_of(j_cost("commit", 61), revert=MIN1), "in doubt", False, "unsure", {}),
    "SMA1": (setup_of(lambda b, mp: b.j.queue.__setitem__("show | compare", ["", jx.DIFF, "[edit]"]), checks=J_FALSE),
             "not rolled back", False, "runs", {"began": True, "counts": (0, 0, 0, 0, 0, 1)}),
    "SMB1-1": (setup_of(j_no_answer, checks=J_FALSE), "not rolled back", False, "runs",
               {"began": True, "counts": (0, 0, 1, 0, 0, 0)}),
    "SMB1-2": (setup_of(j_no_answer, checks=[(j_hides, "the test")]), "not confirmed", False, "runs", {}),
}


def leave_stop(base: Callable[[Bench, pytest.MonkeyPatch], dict[str, Any]]
               ) -> Callable[[Bench, pytest.MonkeyPatch], dict[str, Any]]:
    """B7a: the ending of `base`, then a stop at its last `exit configuration-mode` (the leave step).
    The ending is run once alone first, to learn its sentence and how many times it leaves."""
    def setup(b: Bench, mp: pytest.MonkeyPatch) -> dict[str, Any]:
        mp.setattr(device, "_RECORD", [])
        kw = {**J_DEFAULT, **base(b, mp)}
        sentence = ""
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            try:
                drive(b, **kw)
            except ChangeError as e:
                sentence = str(e)
        _forget_all()  # the same change again, to compare: it must not be refused (DESIGN.md 91.22)
        n = jx._steps(b.j).count("exit configuration-mode")
        b.j = says.JLab()
        b.j.stop_at = ("exit configuration-mode", n)
        b.cms.clear()
        mp.setattr(device, "_RECORD", [])
        got = base(b, mp)
        got["why"] = sentence + LEFT if sentence else J1S
        return got
    return setup


J_CASES = [j_case(k, s, st, rb, t, **extra) for k, (s, st, rb, t, extra) in J_ENDINGS.items()] + [
    j_case("J2-commit-check", setup_of(J_PREFIX("commit check", lambda b: "error: configuration check-out failed")),
           "not made", False, "none"),
    j_case("J3-stop", setup_of(J_PREFIX("commit confirmed", jstop)), "in doubt", False, "unsure", ends="stop"),
    j_case("J4d", setup_of(J_STEP("commit", jstop)), "in doubt", False, "unsure", ends="stop"),
    j_case("J7a-commit-not-complete", setup_of(J_STEP("commit", lambda b: "error: commit failed: (missing statements)"),
                                               checks=J_FALSE),
           "not rolled back", False, "runs", began=True, counts=(0, 0, 0, 0, 0, 1)),
    j_case("J8a", setup_of(J_STEP("rollback 1", jstop), checks=J_FALSE), "not rolled back", False, "runs",
           ends="stop", began=True, counts=(0, 0, 0, 1, 0, 0)),
    j_case("J8b", setup_of(J_STEP("commit", jstop), checks=J_FALSE), "not rolled back", False, "unsure",
           ends="stop", began=True, counts=(0, 0, 0, 0, 0, 1), maybe=True),
    j_case("A4", setup_of(apply=[jx.APPLY[0], "edit system"]), "not made", False, "none", apply_rows=False),
    j_case("X1-junos", setup_of(dry, apply=["set system ntp server 192.0.2.123", "set system ntp server 192.0.2.124"],
                                rollback=["delete system ntp server 192.0.2.123",
                                          "delete system ntp server 192.0.2.124"]),
           "dry", False, "none", ends="none", dry=True, counts=(0, 0, 2, 0, 0, 0)),
] + [
    j_case(f"{k}s", leave_stop(s), st, rb, t, ends="stop", quiet=(k == "J1"),
           **{x: v for x, v in extra.items() if x != "ends"})
    for k, (s, st, rb, t, extra) in J_ENDINGS.items()
]

CASES = IOS_CASES + J_CASES
BY_ID = {c.id: c for c in CASES}
RAISED = [c for c in CASES if c.ends == "change"]

IOS_DEFAULT: dict[str, Any] = {"apply": APPLY, "rollback": RB, "checks": [(TRUE, "the test")], "revert": None}
J_DEFAULT: dict[str, Any] = {"d": EDGE, "apply": list(jx.APPLY), "rollback": list(jx.ROLLBACK),
                             "checks": [jx.NTP_OK], "revert": None}


# =============================================================================================
# Playing a case, once per session
# =============================================================================================

@dataclass
class Out:
    case: Case
    error: BaseException | None
    err: str
    out: str
    record: list[Any]
    cms: list[Any]
    kit: Kit
    kw: dict[str, Any]
    set_why: str | None = None

    @property
    def result(self) -> Any:
        if self.case.ends == "change":
            assert isinstance(self.error, ChangeError), f"{self.case.id}: a ChangeError was expected, got {self.error!r}"
            return result_of(self.error)
        assert self.cms, f"{self.case.id}: no change object was made"
        return result_of(self.cms[0])

    @property
    def name(self) -> str:
        return "edge1" if self.case.junos else "R1"


def play(case: Case, base: Path) -> Out:
    tmp = base / case.id
    tmp.mkdir(parents=True, exist_ok=True)
    _forget_all()  # one test may play many endings
    with pytest.MonkeyPatch.context() as mp:
        b = fresh(mp, tmp)
        default = J_DEFAULT if case.junos else {"d": rdev(), **IOS_DEFAULT}
        kw = {**default, **case.setup(b, mp)}
        set_why = kw.pop("why", None)
        so, se = io.StringIO(), io.StringIO()
        error: BaseException | None = None
        with redirect_stdout(so), redirect_stderr(se):
            try:
                drive(b, **kw)
            except BaseException as e:  # a stop too: it is what some endings leave with
                error = e
        record = list(device._RECORD)
    return Out(case, error, se.getvalue(), so.getvalue(), record, list(b.cms), b.kit, kw, set_why)


class Bank:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.got: dict[str, Out] = {}

    def __getitem__(self, cid: str) -> Out:
        if cid not in self.got:
            self.got[cid] = play(BY_ID[cid], self.base)
        return self.got[cid]


@pytest.fixture(scope="module")
def bank(tmp_path_factory: pytest.TempPathFactory) -> Bank:
    return Bank(tmp_path_factory.mktemp("result"))


def ids(cases: list[Case]) -> list[str]:
    return [c.id for c in cases]


# =============================================================================================
# What a test expects of a row, from the contract
# =============================================================================================

def expected_why(o: Out) -> str | None:
    """B5 `why`: a sentence made for the result; else the words of the error raised; "" when the change
    worked; None when the sentence was written on the error output (checked against what was printed)."""
    if o.set_why is not None:
        return o.set_why
    if callable(o.case.why):
        return o.case.why(o)
    if o.case.why is not None:
        return o.case.why
    if o.case.ends in ("change", "other"):
        assert o.error is not None
        return str(o.error) or type(o.error).__name__
    if o.case.ends == "none":
        return ""
    return None


def drop_answer(said: str, answer: str) -> str:
    """`said` without its `answer` part (B6, the map of the record, column `said`)."""
    if not answer or answer not in said:
        return said
    i = said.index(answer)
    left, right = said[:i], said[i + len(answer):]
    parts = [p for p in (left.removesuffix(" / "), right.removeprefix(" / ")) if p]
    return " / ".join(parts)


def commands_of(line: Any, junos: bool) -> set[str]:
    """B6, the map of the record, column `command`."""
    if line.section in ("read", "open"):
        return {line.text, f"[verify] {line.text}"} if junos else {line.text}
    if not junos and line.section == "timer":
        return {f"[apply] {line.text}"}
    return {f"[{line.section}] {line.text}"}


def map_to_record(res: Any, record: list[Any], junos: bool, dry: bool = False) -> None:
    """Every row of the record for this device is one row of `lines`, in the same order, with the
    values of the map of B6; the rows of `lines` the record has not are only those B6 lists."""
    mine = [r for r in record if r.device == res.name]
    lines = res.lines
    if dry:
        assert mine == [], "a dry run records nothing (X1)"
        assert all(x.lasted.value == 0 for x in lines)
        return
    j = 0
    for x in lines:
        if j < len(mine) and mine[j].command in commands_of(x, junos):
            r = mine[j]
            j += 1
            assert r.start == x.start.to_python(), (x.text, r.start, x.start)
            assert abs(r.seconds - x.lasted.value) < 1e-6, (x.text, r.seconds, x.lasted)
            assert r.ok == (x.state == "taken"), (x.text, r.ok, x.state)
            if x.section == "read" and x.state == "not sent" and r.error and not r.error.startswith("not sent: "):
                # ruling after the build of B-i: a read not handed over because of an error keeps its record
                # row as today (the bare words); the row's `why` is `not sent: WORDS`
                assert x.why == f"not sent: {r.error}", (x.text, r.error, x.why)
            elif x.state in ("not sent", "failed") or x.section == "open":
                assert r.error == x.why, (x.text, r.error, x.why)
            elif x.state == "refused":
                assert r.error == x.answer or (junos and r.error == x.why), (x.text, r.error, x.answer, x.why)
            if x.state in ("taken", "failed"):
                assert r.said == x.said, (x.text, r.said, x.said)
            else:
                assert r.said == drop_answer(x.said, x.answer), (x.text, r.said, x.said, x.answer)
        else:
            # differences (1) and (5) of B6: a verify row, or a row not sent the record has not
            assert x.section == "verify" or x.state == "not sent", (
                f"a row of lines with no row of the record: {x.section} {x.text!r} {x.state}", [r.command for r in mine])
            if x.state == "not sent":
                assert x.lasted.value == 0, (x.text, x.lasted)  # a row only `lines` has lasts 0 s (ruling 1)
    assert j == len(mine), f"rows of the record not in lines: {[r.command for r in mine[j:]]}"


def rb_rows(res: Any) -> list[Any]:
    return [x for x in res.lines if x.section == "rollback" and not x.own]


def ap_rows(res: Any) -> list[Any]:
    return [x for x in res.lines if x.section == "apply" and not x.own]


# =============================================================================================
# B7 and B7a: every row, every field
# =============================================================================================

@pytest.mark.parametrize("cid", ids(CASES))
def test_b7_state_rolled_back_timer_and_stopped_of_each_ending(bank: Bank, cid: str) -> None:
    o = bank[cid]
    res = o.result
    assert (res.state, res.rolled_back, res.timer) == (o.case.state, o.case.rolled_back, o.case.timer)
    assert res.stopped == ("KeyboardInterrupt" if o.case.ends == "stop" else "")
    assert res.done is (o.case.state == "done") and res.dry is (o.case.state == "dry")


@pytest.mark.parametrize("cid", ids(CASES))
def test_b7_why_is_the_sentence_the_program_got_word_for_word(bank: Bank, cid: str) -> None:
    o = bank[cid]
    res = o.result
    want = expected_why(o)
    assert isinstance(res.why, str) and not res.why.endswith("\n")
    if want is not None:
        assert res.why == want
    else:  # a sentence written for a stop (B7 "written")
        assert res.why.startswith(f"The change on {o.name} "), res.why
        assert flat(o.err).count(flat(res.why)) == 1, (res.why, o.err)
    if o.case.ends == "stop" and want and not o.case.quiet:
        assert flat(o.err).count(flat(want)) == 1, (want, o.err)  # what is written is the same sentence
    if o.case.quiet:
        assert f"The change on {o.name}" not in o.err, o.err  # nothing printed by Bogolang (as today)


@pytest.mark.parametrize("cid", ids(CASES))
def test_b7_the_error_that_leaves_is_as_today(bank: Bank, cid: str) -> None:
    """Raised: a ChangeError; written: the stop goes on; other: the error of today or of the program."""
    o = bank[cid]
    if o.case.ends == "change":
        assert isinstance(o.error, ChangeError), o.error
        assert o.error.rolled_back is o.case.rolled_back
    elif o.case.ends == "stop":
        assert isinstance(o.error, KeyboardInterrupt), o.error
    elif o.case.ends == "none":
        assert o.error is None, o.error
    else:
        assert o.error is not None


@pytest.mark.parametrize("cid", ids(CASES))
def test_b5_the_scalar_fields_of_each_ending(bank: Bank, cid: str) -> None:
    o = bank[cid]
    res = o.result
    for name in CHANGE_FIELDS:  # every slot set when made (B5)
        assert hasattr(res, name), name
    assert res.device is o.kw["d"] and res.name == o.name
    want_revert = o.kw["revert"] if o.kw["revert"] is not None or not o.case.junos else Duration(10, "min")
    if want_revert is None:
        assert res.revert_after is None
    else:
        assert isinstance(res.revert_after, Duration) and res.revert_after.value == want_revert.value
    # B5 P and M (ruling 2): the lines the block gave; 0 when it raised before any line (every A2 case here)
    totals = (0, 0) if o.case.id.startswith("A2") else (len(o.kw["apply"]), len(o.kw["rollback"]))
    assert (res.apply_total, res.rollback_total) == totals
    # backup: the file of the read before; None in a dry run, a replay, and when none was written
    first = res.lines[0] if res.lines else None
    taken = first is not None and first.section == "read" and first.state == "taken"
    if o.case.dry or o.case.replay or not taken:
        assert res.backup is None
    else:
        assert isinstance(res.backup, Path) and res.backup.exists(), res.backup
    # started and lasted: from the first to the end of the last row that is not `not sent`
    went = [x for x in res.lines if x.state != "not sent"]
    if not went:
        assert res.started is None and isinstance(res.lasted, Duration) and res.lasted.value == 0
    else:
        assert res.started == went[0].start
        end = went[-1].start + went[-1].lasted
        assert abs((end - went[0].start).value - res.lasted.value) < 1e-6
    # refused: one text, the stripped text of the apply row refused, or ""
    refused = [x.text.strip() for x in ap_rows(res) if x.state == "refused"]
    assert isinstance(res.refused, str) and res.refused == (refused[0] if refused else "")
    assert len(refused) <= 1
    # applied: the apply rows taken; on Junos only once `commit confirmed` was made
    applied = [x.text.strip() for x in ap_rows(res) if x.state == "taken"]
    if o.case.junos and not any(x.section == "commit" and x.state == "taken" for x in res.lines):
        applied = []
    assert res.applied == applied
    # warnings: the rows of kind warning, taken, and not Bogolang's own (ruling 8)
    assert [(x.section, x.text) for x in res.warnings] == [
        (x.section, x.text) for x in res.lines if x.kind == "warning" and x.state == "taken" and not x.own]


@pytest.mark.parametrize("cid", ids(CASES))
def test_b6_the_counts_and_their_sum(bank: Bank, cid: str) -> None:
    o = bank[cid]
    res = o.result
    m, p = len(o.kw["rollback"]), len(o.kw["apply"])
    rb = rb_rows(res)
    tally = {s: sum(1 for x in rb if x.state == s) for s in ("taken", "refused", "not sent", "failed")}
    if o.case.began or o.case.dry:
        assert len(rb) == m == res.rollback_total
        assert sum(tally.values()) == m
        assert res.rollback_refused == tally["refused"] and res.rollback_not_sent == tally["not sent"]
        if o.case.counts is not None:
            n, k, j, f, el, e = o.case.counts
            assert (res.rollback_went, res.rollback_refused, res.rollback_not_sent) == (n, k, j)
            assert (tally["taken"], tally["refused"], tally["not sent"], tally["failed"]) == (n + el + e, k, j, f)
            assert m == n + k + j + f + el + e  # the sum of B6 (L is 0 on Junos)
            if o.case.junos:
                assert el == 0
        else:
            assert res.rollback_went <= tally["taken"]
    else:  # the rollback never began: no rows, counts 0
        assert rb == []
        assert (res.rollback_went, res.rollback_refused, res.rollback_not_sent) == (0, 0, 0)
    ap = ap_rows(res)
    if o.case.apply_rows:
        assert len(ap) == p, [(x.text, x.state) for x in ap]
        assert all(x.state in ("taken", "refused", "not sent", "failed") for x in ap)
    else:
        assert ap == []


@pytest.mark.parametrize("cid", ids(CASES))
def test_b6_lines_map_row_by_row_to_the_run_record(bank: Bank, cid: str) -> None:
    o = bank[cid]
    map_to_record(o.result, o.record, o.case.junos, o.case.dry)


def own_wanted(x: Any, i: int, lines: list[Any], junos: bool, program: dict[str, list[str]]) -> bool:
    """B6 `own`."""
    if x.section in ("open", "timer", "confirm", "enter", "compare", "check", "commit", "leave"):
        return True
    if x.section == "read":  # the backup read only: it comes before any line of the change
        return all(y.section in ("read", "open") for y in lines[:i + 1]) and i == min(
            n for n, y in enumerate(lines) if y.section == "read")
    if x.section == "verify":
        return False
    if junos:  # every step that is not a line of the program is own, the rollback's `commit` included (ruling 3)
        return x.text not in program.get(x.section, [])
    return x.text.startswith("configure terminal") or x.text == "end" or x.said.startswith(EXIT_MARK)


@pytest.mark.parametrize("cid", ids(CASES))
def test_b6_each_row_is_whole(bank: Bank, cid: str) -> None:
    o = bank[cid]
    res = o.result
    lines = res.lines
    after = list(o.kit.after)
    sections = JUNOS_SECTIONS if o.case.junos else IOS_SECTIONS
    for i, x in enumerate(lines):
        for name in LINE_FIELDS:  # every slot set when made
            assert hasattr(x, name), name
        assert all(isinstance(getattr(x, n), str) for n in LINE_FIELDS if n not in ("own", "start", "lasted"))
        assert isinstance(x.own, bool) and isinstance(x.start, Moment) and isinstance(x.lasted, Duration)
        assert x.section in sections, x.section
        if x.section == "verify":
            assert x.state in ("true", "false", "not read"), x.state
        elif x.section == "open":
            assert x.state == "failed"
        else:
            assert x.state in ("taken", "refused", "not sent", "failed"), x.state
        assert x.kind in KINDS
        if x.section in ("open", "read", "verify"):
            assert x.kind == ""
        # why (D6)
        if x.state == "not sent":
            assert x.why.startswith("not sent: "), x.why
            if o.case.dry:  # its `lasted` is checked by the map of the record (ruling 1)
                assert x.why == "not sent: dry run"
        elif x.state in ("failed", "not read") or x.section == "open":
            assert x.why != ""
        elif x.state == "refused" and o.case.junos:
            pass  # a mended Junos row keeps the record's new `error` as its `why` (B6)
        else:
            assert x.why == "", (x.text, x.why)
        program = {"apply": o.kw["apply"], "rollback": o.kw["rollback"]}
        assert x.own is own_wanted(x, i, lines, o.case.junos, program), (x.section, x.text, x.own)
        # said holds the answer when there is one; an exit of Bogolang begins with its mark
        if x.answer:
            assert x.answer in x.said, (x.answer, x.said)
        # prompt (D12, ruling 4, line 17420): the last prompt of the answer Bogolang read with its own line
        # reading, whatever the state, the entry included; "" where no prompt was read (a row not sent, a
        # line cut short, a Junos step, a read, open, verify, a replay)
        read_line = x.section in ("timer", "apply", "rollback", "confirm") and x.state != "not sent"
        if o.case.junos or o.case.replay or o.case.dry or not read_line:
            assert x.prompt == "", (x.section, x.text, x.prompt)
        else:
            k = next(n for n, (line, _) in enumerate(after) if line == x.text)
            assert x.prompt == (after[k][1] or ""), (x.text, x.prompt, after[k][1])
            after = after[k + 1:]
        if o.case.replay and x.section in ("apply", "rollback") and x.state == "taken":
            assert (x.answer, x.said) == ("", "")
    verify = [x for x in lines if x.section == "verify"]
    texts = [t for _, t in (o.kw["checks"] or [])]
    assert [x.text for x in verify] == texts[:len(verify)]
    assert all(not x.own for x in verify)


def test_b6_the_dry_rows_on_the_ios_family(bank: Bank) -> None:
    res = bank["X1"].result
    assert [(x.section, x.text, x.state) for x in res.lines] == (
        [("timer", ENTRY5, "not sent")] + [("apply", t, "not sent") for t in APPLY] +
        [("confirm", "configure confirm", "not sent")] + [("rollback", t, "not sent") for t in RB])


def test_b6_the_dry_rows_without_a_timer(bank: Bank) -> None:
    # AMBIGUOUS (B7, line 17510): the list names the timer entry and `configure confirm`, which a change
    # with no `revert_after` never sends; read as: those two rows only when there is a timer
    res = bank["X1-no-timer"].result
    assert [(x.section, x.text) for x in res.lines] == [("apply", t) for t in APPLY] + [("rollback", t) for t in RB]


def test_b6_the_dry_rows_on_junos(bank: Bank) -> None:
    o = bank["X1-junos"]
    res = o.result
    # X1 (line 17511) and what the dry run prints: the time is the literal `<UTC time>` (ruling 5)
    stamp = 'commit confirmed 10 comment "bogolang <UTC time>"'
    assert [(x.section, x.text, x.state) for x in res.lines] == (
        [("apply", t, "not sent") for t in o.kw["apply"]] + [("commit", stamp, "not sent"),
                                                             ("confirm", "commit", "not sent")] +
        [("rollback", t, "not sent") for t in o.kw["rollback"]])


def test_b6_the_exit_of_bogolang_is_an_own_rollback_row_with_its_mark(bank: Bank) -> None:
    res = bank["R21-exit-of-Bogolang"].result
    exits = [x for x in res.lines if x.section == "rollback" and x.text == "exit"]
    assert len(exits) == 1 and exits[0].own is True and exits[0].said.startswith(EXIT_MARK)
    assert exits[0].state == "taken"


def test_b6_the_program_exit_is_its_own_line(bank: Bank) -> None:
    res = bank["R15"].result
    exits = [x for x in res.lines if x.section == "rollback" and x.text == "exit"]
    assert len(exits) == 1 and exits[0].own is False and exits[0].state == "taken"


def test_b6_the_backup_read_and_a_verify_read(bank: Bank) -> None:
    res = bank["C1-read"].result
    reads_ = [x for x in res.lines if x.section == "read"]
    assert [(x.text, x.own, x.state, x.kind) for x in reads_] == [
        ("show running-config", True, "taken", ""), ("show clock", False, "taken", "")]
    verify = [x for x in res.lines if x.section == "verify"]
    assert [(x.text, x.state, x.own, x.why, x.kind, x.prompt) for x in verify] == [
        ("the test", "true", False, "", "", "")]


def test_b6_a_false_verify_row(bank: Bank) -> None:
    verify = [x for x in bank["R1"].result.lines if x.section == "verify"]
    assert [(x.text, x.state, x.why) for x in verify] == [("the test", "false", "")]


def test_b8_a_stop_that_cuts_a_verify_read(bank: Bank) -> None:
    res = bank["B8"].result
    read = [x for x in res.lines if x.section == "read" and x.text == "show clock"]
    assert len(read) == 1 and read[0].state == "failed" and read[0].why == "KeyboardInterrupt"
    verify = [x for x in res.lines if x.section == "verify"]
    assert [(x.state, x.why) for x in verify] == [("not read", "KeyboardInterrupt")]


def test_b7_e4_a_refused_backup_read(bank: Bank) -> None:
    res = bank["E4"].result
    assert [(x.section, x.text, x.state, x.answer, x.own) for x in res.lines] == [
        ("read", "show running-config", "refused", INVALID, True)]
    assert res.backup is None


@pytest.mark.parametrize("cid, state", [("E2-failed", "failed"), ("E2-not-sent", "not sent"), ("E2-time-out", "failed"),
                                        ("E3-handed", "failed"), ("E3-not-handed", "not sent")])
def test_b7_e2_e3_the_backup_read_row(bank: Bank, cid: str, state: str) -> None:
    res = bank[cid].result
    assert [(x.section, x.text, x.state, x.own) for x in res.lines] == [("read", "show running-config", state, True)]


def test_b7_e1_a_session_that_could_not_open_has_no_line_sent(bank: Bank) -> None:
    res = bank["E1"].result
    assert [x for x in res.lines if x.section != "open"] == []
    assert res.why == "refused"


@pytest.mark.parametrize("cid", ["B1a", "B1b", "B2", "B3", "B4", "B5"])
def test_b7_the_entry_rows_then_the_apply_lines_not_sent(bank: Bank, cid: str) -> None:
    res = bank[cid].result
    entry = [x for x in res.lines if x.text.startswith("configure terminal")]
    assert len(entry) == 1 and entry[0].own is True
    assert [x.state for x in ap_rows(res)] == ["not sent"] * len(APPLY)
    assert rb_rows(res) == []


def test_b7_a_plain_entry_that_went_well_has_no_row(bank: Bank) -> None:
    # ruling 6: the record has no row for it, and `lines` holds the record's rows (B6, "Which rows exist")
    assert [x for x in bank["C1"].result.lines if x.text == "configure terminal"] == []


def test_b7_the_timer_entry_answered_with_words_is_information(bank: Bank) -> None:
    # B6 `kind` is the kind of the line's own answer; the entry's words are information (2a); its prompt is
    # the prompt of configuration mode (ruling 4)
    entry = [x for x in bank["C2"].result.lines if x.section == "timer"]
    assert [(x.text, x.kind, x.answer, x.own, x.state, x.prompt) for x in entry] == [
        (ENTRY5, "information", gx.ENTER, True, "taken", "R1(config)#")]


def test_b7_a_warning_row(bank: Bank) -> None:
    res = bank["C1-warning"].result
    assert [(x.text, x.kind, x.answer, x.said) for x in res.warnings] == [(" description new", "warning", WARN, WARN)]


def test_b7_the_confirm_row_and_its_prompt(bank: Bank) -> None:
    rows = [x for x in bank["C2"].result.lines if x.section == "confirm"]
    assert [(x.text, x.state, x.own, x.prompt) for x in rows] == [("configure confirm", "taken", True, "R1#")]


def test_b7_x2_a_replay(bank: Bank) -> None:
    res = bank["X2"].result
    assert res.backup is None
    assert all(x.prompt == "" for x in res.lines)
    assert [x.state for x in ap_rows(res)] == ["taken"] * len(APPLY)
    assert [x.state for x in res.lines if x.section == "read"] == ["taken"]


def test_b7a_j1s_the_sentence_made_for_the_result(bank: Bank) -> None:
    o = bank["J1s"]
    assert o.result.why == J1S and o.err.count("The change on") == 0


def test_b7a_a_leave_step_cut_by_a_stop_has_its_row(bank: Bank) -> None:
    # ruling 7: the cut step's row stands where it was made; the rows of today's `finally` come after it
    res = bank["J5s"].result
    cut = [n for n, x in enumerate(res.lines) if x.section == "leave" and x.state == "failed"]
    assert len(cut) == 1, [(x.section, x.text, x.state) for x in res.lines]
    x = res.lines[cut[0]]
    assert (x.text, x.why) == ("exit configuration-mode", "KeyboardInterrupt")
    assert all(y.section == "leave" for y in res.lines[cut[0] + 1:])


# =============================================================================================
# The rule over both steps: the fields never contradict each other (90.44 line 16903)
# =============================================================================================

# Invariants, each from the contract:
#  I1  done == (state == "done"), dry == (state == "dry")               B5 `done`, `dry`
#  I2  state in the nine states, timer in the four                      B5 `state`, `timer`
#  I3  rolled_back == (state == "rolled back")                          B5 `rolled_back`; B7: true only in R1-R10, J5
#  I4  rolled_back: no rollback row refused or not sent, N == M         B6 counts; R1-R10 "all lines taken/answered"
#  I5  state "in doubt": timer "unsure"                                 B5 `in doubt`; B7 C3c-C6, J3, J4c, J4d
#  I6  state "not confirmed": timer "runs"                              B5 `not confirmed`; B7 C3a, C3b, C7, C8, J4
#  I7  state "not made": nothing applied, nothing rolled back           B5 `not made`; B7 A*, E*, B*, J2
#  I8  why "" exactly when the state is new, dry, applied or done with no stop   B5 `why`, steps 3 and 4
#  I9  stopped is "" or a stop's name; set exactly when a stop ended or cut it   B5 `stopped`
#  I10 dry: timer "none", not rolled back, no backup                    B7 X1
#  I11 timer "confirmed": state done, rolled back or not rolled back    B7 C2, C9, R1-R4, R11, J1, J5
#  I12 name is the device's name and never "" (no A1 in B-i)            B5 `name`
#  I13 not rolled back: the rollback began (it has rows)                B7 "in every row R the rollback began"; J6-J8b

def check_invariants(o: Out) -> list[str]:
    res = o.result
    bad: list[str] = []

    def need(ok: bool, what: str) -> None:
        if not ok:
            bad.append(f"{o.case.id}: {what}")

    need(res.done == (res.state == "done") and res.dry == (res.state == "dry"), "I1")
    need(res.state in STATES and res.timer in TIMERS, "I2")
    need(res.rolled_back == (res.state == "rolled back"), "I3")
    if res.rolled_back:
        need(res.rollback_refused == 0 and res.rollback_not_sent == 0 and res.rollback_went == res.rollback_total, "I4")
    if res.state == "in doubt":
        need(res.timer == "unsure", "I5")
    if res.state == "not confirmed":
        need(res.timer == "runs", "I6")
    if res.state == "not made":
        need(not res.rolled_back and res.applied == [] and res.rollback_went == 0, "I7")
    quiet = res.state in ("new", "dry", "applied") or (res.state == "done" and res.stopped == "")
    need((res.why == "") == quiet, "I8")
    need(res.stopped in ("", "KeyboardInterrupt") and (res.stopped != "") == (o.case.ends == "stop"), "I9")
    if res.dry:
        need(res.timer == "none" and not res.rolled_back and res.backup is None, "I10")
    if res.timer == "confirmed":
        need(res.state in ("done", "rolled back", "not rolled back"), "I11")
    need(res.name != "" and res.name == res.device.name, "I12")
    if res.state == "not rolled back":
        need(bool(rb_rows(res)), "I13")
    return bad


def test_the_fields_never_contradict_each_other_in_any_ending(bank: Bank) -> None:
    bad: list[str] = []
    for c in CASES:
        bad += check_invariants(bank[c.id])
    assert bad == []


# =============================================================================================
# B4: ChangeError.change
# =============================================================================================

@pytest.mark.parametrize("cid", ids(RAISED))
def test_b4_each_changeerror_of_a_change_carries_its_result(bank: Bank, cid: str) -> None:
    o = bank[cid]
    assert isinstance(o.error, ChangeError)
    assert o.error.change is result_of(o.cms[0])  # the same object the change filled
    assert o.error.device == o.name and isinstance(o.error.device, str)


NO_RESULT = "This ChangeError was not raised by a change block, so it holds no result."


def test_b4_a_changeerror_the_program_makes_holds_no_result() -> None:
    e = ChangeError("my own words", "R1", False)
    with pytest.raises(AttributeError) as got:
        e.change
    assert str(got.value) == NO_RESULT
    assert str(e) == "my own words" and e.device == "R1" and e.rolled_back is False


def test_b4_change_is_a_keyword_of_changeerror(bank: Bank) -> None:
    res = bank["C1"].result
    e = ChangeError("words", "R1", True, change=res)
    assert e.change is res and str(e) == "words" and e.rolled_back is True


def test_b4_a_subclass_that_sets_change_keeps_working(bank: Bank) -> None:
    res = bank["C1"].result

    class Mine(ChangeError):
        def __init__(self, message: str, c: Any) -> None:
            super().__init__(message, "R1", False)
            self.change = c

    e = Mine("mine", res)
    assert e.change is res and str(e) == "mine"


def test_b4_a_changeerror_of_the_program_passes_the_block_with_no_result(bank: Bank) -> None:
    o = bank["A2-own-ChangeError"]
    assert isinstance(o.error, ChangeError) and str(o.error) == "my own words"
    with pytest.raises(AttributeError) as got:
        o.error.change
    assert str(got.value) == NO_RESULT


def test_b4_an_inner_changes_error_keeps_the_inner_result(bank: Bank) -> None:
    o = bank["A2-inner-change"]
    assert isinstance(o.error, ChangeError)
    inner = o.error.change
    assert inner.name == "R2" and inner is result_of(o.cms[1])
    assert inner is not result_of(o.cms[0]) and result_of(o.cms[0]).name == "R1"


# =============================================================================================
# B9: what print, table and export show
# =============================================================================================

def words_for(o: Out) -> str:
    """B9.1, from the expected values of the case."""
    res, c = o.result, o.case
    head = f"Change on {o.name}: "
    p, m = len(o.kw["apply"]), len(o.kw["rollback"])
    if c.state == "dry":
        return head + f"dry, nothing sent ({p} apply lines, {m} rollback lines)"
    if c.state == "not made":
        return head + "not made, nothing was applied"
    w = len(res.warnings)
    s = head + f"{c.state}, {len(res.applied)} of {p} apply lines went in, " + ("1 warning" if w == 1 else f"{w} warnings")
    if c.began:
        n, k, j = res.rollback_went, res.rollback_refused, res.rollback_not_sent
        if c.counts is not None:
            n, k, j = c.counts[:3]
        if c.maybe:
            assert c.counts is not None
            s += f"; the rollback may have gone in ({c.counts[5]} of {m} lines in its draft)"
        else:
            s += f"; rollback {n} of {m} went in"
        s += (f", {k} refused" if k else "") + (f", {j} not sent" if j else "")
    return s


@pytest.mark.parametrize("cid", ids(CASES))
def test_b9_print_and_repr_say_the_state_in_one_line(bank: Bank, cid: str) -> None:
    o = bank[cid]
    want = words_for(o)
    assert str(o.result) == want and repr(o.result) == want


@pytest.mark.parametrize("cid, want", [
    ("C1", "Change on R1: done, 2 of 2 apply lines went in, 0 warnings"),
    ("C1-warning", "Change on R1: done, 2 of 2 apply lines went in, 1 warning"),
    ("X1", "Change on R1: dry, nothing sent (2 apply lines, 3 rollback lines)"),
    ("A2-error", "Change on R1: not made, nothing was applied"),
    ("C3a", "Change on R1: not confirmed, 2 of 2 apply lines went in, 0 warnings"),
    ("C3c", "Change on R1: in doubt, 2 of 2 apply lines went in, 0 warnings"),
    ("R1", "Change on R1: rolled back, 2 of 2 apply lines went in, 0 warnings; rollback 3 of 3 went in"),
    ("R1-after-a-refused-apply-line",
     "Change on R1: rolled back, 1 of 2 apply lines went in, 0 warnings; rollback 3 of 3 went in"),
    ("R22", "Change on R1: not rolled back, 2 of 2 apply lines went in, 0 warnings; rollback 0 of 3 went in, "
            "1 refused, 2 not sent"),
    ("J7b", "Change on edge1: not rolled back, 1 of 1 apply lines went in, 0 warnings; the rollback may have gone in "
            "(1 of 1 lines in its draft)"),
    ("J1", "Change on edge1: done, 1 of 1 apply lines went in, 0 warnings"),
])
def test_b9_print_word_for_word(bank: Bank, cid: str, want: str) -> None:
    assert str(bank[cid].result) == want


def test_b9_table_of_the_lines_shows_the_columns_of_b6(bank: Bank, capsys: pytest.CaptureFixture[str]) -> None:
    res = bank["C1-warning"].result
    capsys.readouterr()
    table(res.lines)
    shown = capsys.readouterr().out.splitlines()
    assert shown[0].split() == LINE_FIELDS
    assert len(shown) == 2 + len(res.lines)


def test_b9_export_of_the_lines(bank: Bank, tmp_path: Path) -> None:
    res = bank["R1"].result
    path = tmp_path / "lines.csv"
    export(res.lines, str(path))
    with open(path, encoding="utf-8-sig", newline="") as f:
        got = list(csv.reader(f))
    assert got[0] == LINE_FIELDS
    assert len(got) == 1 + len(res.lines)
    assert [r[0] for r in got[1:]] == [x.section for x in res.lines]
    assert got[1][LINE_FIELDS.index("own")] == "yes"  # the backup read is Bogolang's own


def test_b9_table_of_forty_results_shows_the_scalar_fields_only(tmp_path: Path,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    results = [play(Case(f"C1-{n}", setup_of(), "done", False, "none", ends="none"), tmp_path).result
                for n in range(40)]
    path = tmp_path / "forty.csv"
    export(results, str(path))
    with open(path, encoding="utf-8-sig", newline="") as f:
        got = list(csv.reader(f))
    assert got[0] == CHANGE_FIELDS
    assert len(got) == 41 and all(len(r) == len(CHANGE_FIELDS) for r in got)
    assert all(r[CHANGE_FIELDS.index("name")] == "R1" and r[CHANGE_FIELDS.index("state")] == "done" for r in got[1:])
    capsys.readouterr()
    table(results)
    assert capsys.readouterr().out.splitlines()[0].split() == CHANGE_FIELDS


# =============================================================================================
# B10: read-only, fresh lists, the types and the names
# =============================================================================================

def test_b10_a_change_is_read_only(bank: Bank) -> None:
    res = bank["C1-warning"].result
    for name in [*CHANGE_FIELDS, *LIST_FIELDS, "something_new"]:
        with pytest.raises(AttributeError) as e:
            setattr(res, name, None)
        assert str(e.value) == "a Change is read-only", name
        with pytest.raises(AttributeError) as e:
            delattr(res, name)
        assert str(e.value) == "a Change is read-only", name


def test_b10_a_changeline_is_read_only(bank: Bank) -> None:
    x = bank["C1-warning"].result.lines[0]
    for name in [*LINE_FIELDS, "something_new"]:
        with pytest.raises(AttributeError) as e:
            setattr(x, name, None)
        assert str(e.value) == "a ChangeLine is read-only", name
        with pytest.raises(AttributeError) as e:
            delattr(x, name)
        assert str(e.value) == "a ChangeLine is read-only", name


def fields(x: Any) -> tuple[Any, ...]:
    return tuple(getattr(x, n) for n in LINE_FIELDS)


def test_b10_each_read_of_a_list_field_is_a_fresh_list(bank: Bank) -> None:
    res = bank["C1-warning"].result
    for name in LIST_FIELDS:
        a, b = getattr(res, name), getattr(res, name)
        assert isinstance(a, list) and a is not b
        assert [fields(x) if name != "applied" else x for x in a] == [fields(x) if name != "applied" else x for x in b]


@pytest.mark.parametrize("cid", ["C1-warning", "R22"])
def test_b10_changing_a_list_that_was_read_changes_nothing(bank: Bank, cid: str) -> None:
    res = bank[cid].result
    shown = str(res)
    counts = (res.rollback_went, res.rollback_refused, res.rollback_not_sent, res.apply_total, res.rollback_total)
    lines = [fields(x) for x in res.lines]
    applied, warnings = res.applied, [fields(x) for x in res.warnings]
    res.lines.append(None)
    res.lines.clear()
    res.applied.clear()
    res.applied.append("x")
    w = res.warnings
    if w:
        w.pop()
    assert [fields(x) for x in res.lines] == lines
    assert res.applied == applied and [fields(x) for x in res.warnings] == warnings
    assert str(res) == shown
    assert (res.rollback_went, res.rollback_refused, res.rollback_not_sent, res.apply_total,
            res.rollback_total) == counts


def test_b10_the_types_of_the_fields(bank: Bank) -> None:
    res = bank["C2"].result
    assert isinstance(res.device, Device)
    assert all(isinstance(getattr(res, n), str) for n in ("name", "state", "timer", "stopped", "why", "refused"))
    assert all(type(getattr(res, n)) is bool for n in ("done", "dry", "rolled_back"))
    assert all(type(getattr(res, n)) is int for n in ("apply_total", "rollback_total", "rollback_went",
                                                      "rollback_refused", "rollback_not_sent"))
    assert isinstance(res.revert_after, Duration) and isinstance(res.lasted, Duration)
    assert isinstance(res.started, Moment) and isinstance(res.backup, Path)
    assert isinstance(res.applied, list) and all(isinstance(t, str) for t in res.applied)


def test_b10_change_and_changeline_are_built_in_names(bank: Bank) -> None:
    res = bank["C1"].result
    assert "Change" in prelude.__all__ and "ChangeLine" in prelude.__all__
    assert type(res) is getattr(prelude, "Change")
    assert all(type(x) is getattr(prelude, "ChangeLine") for x in res.lines)


# =============================================================================================
# B14.2, P1: two changes in a parallel loop on --replay; each holds its own rows only
# =============================================================================================

def test_p1_in_a_parallel_loop_each_change_holds_only_its_own_rows(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    (folder / "R1").mkdir(parents=True)
    (folder / "R1" / "show_running_config.txt").write_text("hostname R1\n", encoding="utf-8")
    (folder / "R1" / "show_clock.txt").write_text("up\n", encoding="utf-8")
    held: dict[str, Any] = {}
    with pytest.MonkeyPatch.context() as mp:
        fresh(mp, tmp_path)
        mp.setattr(device, "ssh", REAL_SSH)
        mp.setenv("BOGO_REPLAY", str(folder))  # R2 has no saved answers: it cannot open or read
        mp.setattr(sys, "stdout", sys.stdout)  # the loop wraps it; put it back after

        def body(d: Device) -> None:
            cm = __bogo_change__(d, None)
            held[d.name] = cm
            with cm as c:
                c.section("apply")
                for line in APPLY:
                    c.line(line)
                c.section("rollback")
                for line in RB:
                    c.line(line)
                c.section("verify")
                c.check(reads, "the test")

        with redirect_stderr(io.StringIO()):
            try:
                flow.__bogo_run_parallel__(body, [rdev("R1"), rdev("R2")], 2)
            except BaseException:
                pass
            flow.last_failures()
        record = list(device._RECORD)
    assert set(held) == {"R1", "R2"}
    for name in ("R1", "R2"):
        res = result_of(held[name])
        assert res.name == name
        map_to_record(res, record, junos=False)


# =============================================================================================
# B11, B14.7, B21: a program that never reads `e.change` sees what it saw after 2c-1
# =============================================================================================

WHY = "The change on R1 failed: the verify line `the test` is false."
HAND = gx.HAND


def plain(cid: str, base: Path, **kw: Any) -> Out:
    return play(Case(cid, setup_of(**kw), "", False, ""), base)


def test_compat_a_false_verify_is_as_after_2c1(tmp_path: Path) -> None:
    o = plain("compat-R1", tmp_path, checks=C_FALSE)
    assert isinstance(o.error, ChangeError) and str(o.error) == f"{WHY} The rollback lines were sent."
    assert o.error.rolled_back is True and o.error.device == "R1"
    assert o.kit.sent == ["configure terminal", *APPLY, "end", "configure terminal", *RB, "end"]
    assert all(r.ok for r in o.record)


def test_compat_a_change_that_works_prints_nothing_and_records_as_before(tmp_path: Path) -> None:
    o = plain("compat-C2", tmp_path, revert=MIN5)
    assert o.error is None
    assert o.kit.sent == [ENTRY5, *APPLY, "end", "configure confirm"]
    assert "The change on" not in o.err
    assert [r.command for r in o.record if r.command != "[apply] end"] == [
        "show running-config", f"[apply] {ENTRY5}", *[f"[apply] {x}" for x in APPLY], "[confirm] configure confirm"]


def test_compat_a_rollback_line_that_leaves_configuration_mode(tmp_path: Path) -> None:
    o = plain("compat-R15", tmp_path, checks=C_FALSE, rollback=["no vlan 30", "exit", "no vlan 31"])
    assert isinstance(o.error, ChangeError)
    assert str(o.error) == (f"{WHY} THE ROLLBACK WAS NOT COMPLETED (the rollback line `exit` left configuration mode): "
                            f"1 of 3 rollback lines went in before it. {HAND}")
    assert o.error.rolled_back is False


def test_compat_a_stop_at_an_apply_line_writes_its_sentence(tmp_path: Path) -> None:
    o = play(Case("compat-stop", setup_of(boom("description new", 1, STOP)), "", False, ""), tmp_path)
    assert isinstance(o.error, KeyboardInterrupt)
    assert "The change on R1 failed: the program was stopped (KeyboardInterrupt). The rollback lines were sent." in o.err


def test_compat_a_junos_false_verify(tmp_path: Path) -> None:
    o = play(Case("compat-J5", setup_of(checks=J_FALSE), "", False, "", junos=True), tmp_path)
    assert isinstance(o.error, ChangeError) and o.error.rolled_back is True
    assert str(o.error).startswith(says.JVERIFY)
    assert [r.command for r in o.record][-4:] == ["[rollback] rollback 1", "[compare] show | compare",
                                                  "[rollback] commit",
                                                  "[leave] exit configuration-mode"]


def test_compat_the_changeerror_of_a_plain_change_holds_change(tmp_path: Path) -> None:
    o = plain("compat-has-change", tmp_path, checks=C_FALSE)
    assert isinstance(o.error, ChangeError)
    assert o.error.change.state == "rolled back"
