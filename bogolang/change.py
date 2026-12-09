"""The run-time side of the `change` block (DESIGN.md 6.2).

The reader turns

    change on d revert_after 5min:        with __bogo_change__(d, Duration(5, "min")) as __bogo_c__:
        apply:                                __bogo_c__.section("apply")
            interface {port}                  __bogo_c__.line("interface ", (port))
        rollback:                             __bogo_c__.section("rollback")
            default interface {port}          __bogo_c__.line("default interface ", (port))
        verify:                               __bogo_c__.section("verify")
            "up" in show("ip int brief")      __bogo_c__.check(lambda show: (...), "...")

Nothing is sent while the lines are collected. The change starts when the verify
section opens, or at the end of the block when there is none. The order is: backup,
arm the device's own timer if asked, apply, verify, then confirm or roll back.
"""
from __future__ import annotations

import copy
import math
import os
import re
import sys
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import TracebackType
from typing import NoReturn, cast

from . import clock, device, diag, platforms
from .device import _PROMPT_IN_FRONT, Device, Output, Session, _is_echo, in_configuration
from .net import IP, MAC, IfAddr, Intf, Net, VlanSet
from .reach import Moment
from .secret import Secret
from .units import Duration

__all__ = ["Change", "ChangeLine", "ChangeError", "__bogo_result__", "__bogo_change__"]

# what may be put in device text with {..}. A Secret is not in the list, so the checker refuses it.
Insertable = str | int | IP | Net | IfAddr | MAC | Intf | VlanSet


class ChangeLine:
    """One row of a change: a line sent, a read, a verify test, or the opening of the session.
    Read-only. section: open, read, timer, apply, verify, confirm, rollback (on Junos also enter,
    compare, check, commit, leave). state: taken, refused, not sent, failed; a verify test is true,
    false or not read. own: Bogolang wrote the row, not the program."""

    __slots__ = ("section", "text", "state", "kind", "answer", "said", "why", "own", "prompt", "start", "lasted")
    section: str
    text: str
    state: str
    kind: str
    answer: str
    said: str
    why: str
    own: bool
    prompt: str
    start: Moment
    lasted: Duration

    def __init__(self, section: str, text: str, state: str, kind: str, answer: str, said: str, why: str, own: bool,
                 prompt: str, start: Moment, lasted: Duration) -> None:
        values = (section, text, state, kind, answer, said, why, own, prompt, start, lasted)
        for name, value in zip(ChangeLine.__slots__, values):
            object.__setattr__(self, name, value)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError("a ChangeLine is read-only")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError("a ChangeLine is read-only")

    def __copy__(self) -> ChangeLine:
        return self  # read-only: a copy is the object itself

    def __deepcopy__(self, memo: dict[int, object]) -> ChangeLine:
        return self

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        raise TypeError("A ChangeLine cannot be pickled. Read its fields, or write the lines to a file with export().")

    def __repr__(self) -> str:
        return f"ChangeLine({self.section}: {self.text.strip()}, {self.state})"


class Change:
    """The result of a change block (DESIGN.md 90.44 B5). Bogolang fills it as the change goes; a
    program reads it. state: new, dry, applied, done, rolled back, not rolled back, not made, not
    confirmed, in doubt. timer: none, runs, confirmed, unsure. Read-only."""

    __slots__ = ("device", "name", "state", "done", "dry", "rolled_back", "revert_after", "timer", "stopped",
                 "apply_total", "rollback_total", "rollback_went", "rollback_refused", "rollback_not_sent",
                 "backup", "started", "lasted", "why", "refused", "_lines", "_applied", "_began", "_maybe",
                 "_attached")
    device: Device | None
    name: str
    state: str
    done: bool
    dry: bool
    rolled_back: bool
    revert_after: Duration | None
    timer: str
    stopped: str
    apply_total: int
    rollback_total: int
    rollback_went: int
    rollback_refused: int
    rollback_not_sent: int
    backup: Path | None
    started: Moment | None
    lasted: Duration
    why: str
    refused: str
    _lines: list[ChangeLine]
    _applied: list[str]
    _began: bool  # the rollback began
    _maybe: bool  # whether the rollback's commit was made is not known (Junos, J7b and J8b)
    _attached: bool  # a change object fills it (DESIGN.md 90.44 B2.4)

    def __init__(self) -> None:
        # every slot is set here: a table takes the columns of a row from the slots it has (B5)
        self._set(device=None, name="", state="new", rolled_back=False, revert_after=None, timer="none", stopped="",
                  apply_total=0, rollback_total=0, rollback_went=0, rollback_refused=0, rollback_not_sent=0,
                  backup=None, started=None, lasted=Duration(0, "s"), why="", refused="", _lines=[], _applied=[],
                  _began=False, _maybe=False, _attached=False)

    def _set(self, **values: object) -> None:
        """Bogolang's own way to fill the result; a program cannot set a field."""
        for name, value in values.items():
            object.__setattr__(self, name, value)
        object.__setattr__(self, "done", self.state == "done")
        object.__setattr__(self, "dry", self.state == "dry")

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError("a Change is read-only")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError("a Change is read-only")

    def __copy__(self) -> Change:
        return self  # read-only: a copy is the object itself

    def __deepcopy__(self, memo: dict[int, object]) -> Change:
        return self

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        raise TypeError("A Change cannot be pickled. Read its fields, or write its lines to a file with export().")

    @property
    def lines(self) -> list[ChangeLine]:
        """Every row of the change, in the order it went. A new list at each read."""
        return list(self._lines)

    @property
    def applied(self) -> list[str]:
        """The text of each apply line the device took. A new list at each read."""
        return list(self._applied)

    @property
    def warnings(self) -> list[ChangeLine]:
        """The program's own lines the device took with a warning. A new list at each read."""
        return [x for x in self._lines if x.kind == "warning" and x.state == "taken" and not x.own]

    def __repr__(self) -> str:
        head = "Change" if self.device is None else f"Change on {self.name}"
        if self.state in ("new", "dry", "not made"):
            return f"{head}: " + {"new": "new, nothing sent yet", "not made": "not made, nothing was applied",
                                  "dry": f"dry, nothing sent ({self.apply_total} apply lines, {self.rollback_total} "
                                         "rollback lines)"}[self.state]
        w = len(self.warnings)
        text = (f"{head}: {self.state}, {len(self._applied)} of {self.apply_total} apply lines went in, "
                f"{w} warning{'' if w == 1 else 's'}")
        if self._began:
            m = self.rollback_total
            if self._maybe:
                e = sum(x.section == "rollback" and not x.own and x.state == "taken" for x in self._lines)
                text += f"; the rollback may have gone in ({e} of {m} lines in its draft)"
            else:
                text += f"; rollback {self.rollback_went} of {m} went in"
            text += f", {self.rollback_refused} refused" if self.rollback_refused else ""
            text += f", {self.rollback_not_sent} not sent" if self.rollback_not_sent else ""
        return text

    __str__ = __repr__


class ChangeError(RuntimeError):
    """A change did not go through. rolled_back says whether the rollback lines were sent."""

    def __init__(self, message: str, device: str, rolled_back: bool, *, change: Change | None = None) -> None:
        super().__init__(message)
        self.device = device
        self.rolled_back = rolled_back
        if change is not None:
            self._change: object = change

    @property
    def change(self) -> Change:
        """The result of the change block that raised this error (DESIGN.md 90.44 B4)."""
        try:
            found = self._change  # what a program's own subclass set is given back, whatever it is
        except AttributeError:  # nothing was ever set, or its Change stayed in another process
            if getattr(self, "_ChangeError__away", False):
                raise AttributeError("This ChangeError came from another process. Its result stayed in that "
                                     "process; its words, device and rolled_back came with it.") from None
            raise AttributeError("This ChangeError was not raised by a change block, so it holds no result.") from None
        return cast(Change, found)

    @change.setter
    def change(self, value: object) -> None:
        # a program's own subclass that sets `self.change` to anything reads it back as before 2c (review of B-i)
        self._change = value

    # DESIGN.md 90.49: made again without __init__; pickle leaves a Change behind (90.44 point 13), copy keeps it
    def __reduce__(self) -> tuple[object, ...]:
        state = diag.state(self)
        if isinstance(state.get("_change"), Change):
            del state["_change"]
            state["_ChangeError__away"] = True  # the mangled name of a private mark: no subclass meets it
        return (diag.remade, (type(self), self.args), state)

    def __copy__(self) -> BaseException:
        e = diag.remade(type(self), self.args)
        e.__setstate__(diag.state(self))
        return e

    def __deepcopy__(self, memo: dict[int, object]) -> BaseException:
        e = diag.remade(type(self), self.args)
        memo[id(self)] = e  # before the state, so an error held in a cycle comes back as itself
        e.__setstate__(copy.deepcopy(diag.state(self), memo))
        return e


class _Sent:
    """One row of a change as the change knows it (DESIGN.md 90.21, 90.44 B6): its row of the run record
    when it has one, and what the record does not hold. state: taken, refused, not sent, or failed (the
    session failed or the program was stopped while the line was sent: the device may have taken it);
    true, false or not read for a verify test. left: a line after which the device was out of
    configuration mode. at: its place in the result."""

    __slots__ = ("section", "text", "state", "said", "kind", "start", "seconds", "answer", "why", "own", "prompt",
                 "row", "left", "at")

    def __init__(self, section: str, text: str, state: str, said: str, kind: str, start: datetime,
                 seconds: float, answer: str = "", why: str = "", own: bool = False, prompt: str = "",
                 row: device.RecordEntry | None = None) -> None:
        self.section, self.text, self.state, self.said, self.kind = section, text, state, said, kind
        self.start, self.seconds = start, seconds
        self.answer, self.why, self.own, self.prompt, self.row = answer, why, own, prompt, row
        self.left, self.at = False, -1

    def line(self) -> ChangeLine:
        """The one place a ChangeLine is made: from the record's row and what the change knows (B6)."""
        # a row of the record lasts what the record measured; a row `not sent` that only the result has, 0 s
        start, seconds = ((self.row.start, self.row.seconds) if self.row is not None else
                          (self.start, 0.0 if self.state == "not sent" else self.seconds))
        return ChangeLine(self.section, self.text, self.state, self.kind, self.answer, self.said, self.why, self.own,
                          self.prompt, Moment(start), Duration(seconds, "s"))


def _clean(raw: str, line: str, last: str = "") -> tuple[list[str], list[str]]:
    """What the device printed before the echo of the line, and the answer to the line: without the
    echo, the prompts, the empty lines and the line of carets under the echo (DESIGN.md 90.21 point 2).
    Before the echo, a prompt alone and the echo of the line sent before (`last`) are not kept; its log
    messages go with the answer, where they are set apart (90.24 point 4, 90.30 point 3)."""
    rows = [x.strip() for x in raw.replace("\r", "").split("\n") if x.strip()]
    echo = next((i for i, x in enumerate(rows) if line.strip() and _is_echo(x, line.strip())), None)
    before: list[str] = []
    if echo is not None:  # no echo at all: all of it is the answer, as before
        logs = [x for x in rows[:echo] if platforms._LOG.match(x)]
        before = device._before(rows[:echo], line, last)
        rows = logs + rows[echo:]
    # every row that is the line, with a prompt in front or not: the device may draw it again after a
    # log message (`logging synchronous`). A row with other words in front is an answer (90.29)
    if line.strip():
        rows = [x for x in rows if not _is_echo(x, line.strip())]
    # ponytail: a prompt is known by its form alone; a line of an answer of that form would be lost
    return before, [x for x in rows if not re.search(device.CISCO_PROMPT, x) and set(x) != {"^"}]


# the top of configuration mode: a name (an ASA in a context: with slashes), then (config)# (DESIGN.md 90.28)
_TOP = re.compile(r"[\w.@:/-]+\(config\)#[ \t]*")
_TOP_MODE = "(config)#"  # the top, as the parent's prompt of a first-level rollback line (DESIGN.md 90.42)
_MARK = "[sent by Bogolang to reach the top of configuration mode]"  # first in the `said` of its `exit`


def _mode(prompt: str) -> str:
    """The bracketed part of a prompt, `config-if` in `R1(config-if)#` (DESIGN.md 90.42 point 1)."""
    return prompt[prompt.find("(") + 1:prompt.rfind(")")] if "(" in prompt else ""


def _same(a: str, b: str) -> bool:
    """Two prompts are the same when their modes are: the name in front is never compared (90.42)."""
    return _mode(a) == _mode(b)


def _top(prompt: str) -> bool:
    return _mode(prompt) == "config"


def _words(e: BaseException, bare: bool = False) -> str:
    """The words of an error, or its type's name when it has none or they cannot be read ("" with bare):
    reading them never puts another error in place of this one (review of 2c-2)."""
    try:
        words = str(e)
    except Exception:
        words = ""
    return words or ("" if bare else type(e).__name__)


class _NotLeft(RuntimeError):
    """`end` failed or was refused after the apply lines, or a refusal was printed before it
    (DESIGN.md 90.26 point 4, 90.32). Its words are the whole reason."""


class _Doubt(RuntimeError):
    """A refusal was printed before a rollback line, its `end` or its confirm (DESIGN.md 90.32)."""


class _RanOut(RuntimeError):
    """The device's timer ran out before a line was written: nothing more is sent but `end` (DESIGN.md 90.36)."""


class _Unknown(RuntimeError):
    """`configure confirm` answered with words not known to mean it was taken (DESIGN.md 90.37 point 2)."""


class _Raised(RuntimeError):
    """The session raised after `configure confirm` was handed over, not a time-out: the device may
    have taken it (DESIGN.md 90.44 A1.1, A1.2)."""


# seconds: closer than this to the end of the device's timer, no more line of the change is written
# (DESIGN.md 30.6 for Junos, 90.36 for IOS): the two clocks are not in step, and a line takes time to travel
_GUARD = 30


def _printed(what: str, words: str) -> str:
    """The words of a refusal printed before a line, which cannot be tied to one line (DESIGN.md 90.32)."""
    return f"the device printed a refusal before {what} that cannot be tied to one line ({words})"


class _Change:
    def __init__(self, target: Device | Session, revert_after: Duration | None, result: Change | None = None) -> None:
        self._owned = isinstance(target, Device)  # a session opened here is closed here
        self._target = target
        self._device = target if isinstance(target, Device) else target.device
        # the result: its device first, before any check can fail (DESIGN.md 90.44 B2.4)
        self._result = Change() if result is None else result
        self._result._set(device=self._device, name=self._device.name, revert_after=revert_after)
        self._rows: list[device.RecordEntry] = []  # every row of the record this change made, handed to it (P1)
        self._kept: list[_Sent] = []  # every row of the change, in order: the rows of its result (B6)
        self._last: _Sent | None = None  # the row of self._row
        self._began = False  # the rollback began (DESIGN.md 90.44 B6)
        self._committed = 0.0  # Junos: time.monotonic() of the confirmed commit; 0 before it
        self._rolled = False  # Junos: the rollback's commit was made
        self._minutes = 0
        if revert_after is not None:
            platforms.need(self._device, "timer", "revert_after")
            if revert_after.value < 60:
                raise ValueError("revert_after needs at least 1 minute: the device counts in whole minutes.")
            self._minutes = math.ceil(revert_after.value / 60)
        platforms.need(self._device, "change", "A change block")
        self._lines: dict[str, list[str]] = {"apply": [], "rollback": []}
        self._section = ""
        self._state = "new"  # new -> applied -> done | undone;  or new -> dry
        self._session: Session | None = None
        self._sent: list[_Sent] = []  # every line as it went, in order (DESIGN.md 90.21, for 2c)
        self._entered = False  # the last entry into configuration mode was taken (DESIGN.md 90.26)
        self._through = 0  # how many lines of the section being sent the device answered
        self._stop = ""  # the words of a refusal printed before the last line sent (DESIGN.md 90.32)
        self._first: BaseException | None = None  # the first stop the change took (DESIGN.md 90.34 point 3)
        self._handed = 0  # lines of the section handed to the session when it failed (DESIGN.md 90.35 point 7)
        self._left = ""  # what went wrong with the `end` after all the rollback lines (DESIGN.md 90.35 point 7)
        self._armed = 0.0  # time.monotonic() when the entry with the timer was handed over; 0: no timer runs (90.36)
        self._armed_at = clock.now_utc()  # the wall clock at that moment: a PC that sleeps (90.37 point 3)
        self._read = False  # the verify part read the device
        self._out = ""  # the prompt out of configuration mode after the last line sent, "" when not (90.37)
        self._after = ""  # the last prompt of the answer to the last line sent, "" when none (DESIGN.md 90.42)
        self._mark = ""  # put first in the `said` of the line being sent: an `exit` of Bogolang (90.42 point 9)
        # piece 2b, the rollback that goes on (DESIGN.md 90.42): what became of each rollback line (taken,
        # refused, not sent, "" in flight or not reached), None when the rollback runs as in 2a
        self._fate: list[str] | None = None
        self._refusals: list[tuple[str, str]] = []  # (line, words) of each refused rollback line, in order
        self._skipped = 0  # S: the rollback lines not sent by a rule of 90.42
        self._halt = ""  # REASON of a stop of 90.42; "" when none came
        self._halt_taken = False  # that stop came at a line the device took (90.42 point 9, S5)
        self._end_words = ""  # a refusal printed before the rollback's `end`
        self._flying, self._from = -1, 0  # the rollback line in flight (-1: none), the first one not reached
        # the last row this change made: a mend is made on it, never on the last row of the shared record,
        # which in a `parallel` loop may be another device's (DESIGN.md 90.44 A4)
        self._row: device.RecordEntry | None = None
        self._by_prompt = False  # the last entry was refused by its prompt alone, no mark (DESIGN.md 90.44 A1.6)

    # --- what the rewritten block calls ---------------------------------------------------

    def __enter__(self) -> _Change:
        # from here on this change alone fills its result; a stop before it leaves `not made` (90.44 B2.4)
        self._result._set(_attached=True)
        return self

    def section(self, name: str) -> None:
        self._section = name
        if name == "verify":
            self._start()

    def line(self, *parts: Insertable) -> None:
        if any(isinstance(p, Secret) for p in parts):  # the checker refuses this first; this is the second lock
            raise TypeError("A Secret cannot be put in device text.")
        # a value of several lines, a filled template for one, is sent as several lines (DESIGN.md 21.3)
        self._lines[self._section] += "".join(str(p) for p in parts).split("\n")
        self._result._set(apply_total=len(self._lines["apply"]), rollback_total=len(self._lines["rollback"]))

    def check(self, test: Callable[[Callable[[str], Output]], bool], text: str) -> None:
        if self._state != "applied":
            return  # a dry run, or the change is already undone
        start, t0 = clock.now_utc(), time.monotonic()

        def judged(state: str, why: str = "") -> None:  # the row of the test, after its reads (DESIGN.md 90.44 B6)
            self._keep(_Sent("verify", text, state, "", "", start, time.monotonic() - t0, why=why))

        try:
            ok = bool(test(self._show))
        except _RanOut as e:
            judged("not read", _words(e))
            raise self._expired(f"all {len(self._lines['apply'])} apply lines went in, while the verify part was "
                                "running") from None
        except Exception as e:
            judged("not read", _words(e))
            raise self._undo(f"the verify line `{text}` could not be read ({type(e).__name__}: {e})") from None
        except BaseException as e:  # a stop: the test was not read (DESIGN.md 90.44 B8)
            judged("not read", type(e).__name__)
            raise
        judged("true" if ok else "false")
        if not ok:
            raise self._undo(f"the verify line `{text}` is false")

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        flying = exc  # the error on its way out, from the block or from here (DESIGN.md 90.35 point 6)
        try:
            self._exit(kind, exc)
        except BaseException as e:
            flying = e
            raise
        finally:
            if self._session is not None:
                self._session._t.ready = None  # the block ends: no timer of this change to check (90.37)
            if self._owned and self._session is not None:
                try:
                    self._session.close()
                except BaseException as stop:
                    # a stop during the close: the sentence of the change's error in flight is said first,
                    # once; the error is lost to the stop that replaces it (DESIGN.md 90.35 point 6)
                    if not isinstance(stop, Exception) and isinstance(flying, ChangeError):
                        if getattr(flying, "_change", None) is self._result:  # S1: this change's own error
                            self._tell(flying, type(stop).__name__)
                        else:
                            print(flying, file=sys.stderr)
                    raise

    def _exit(self, kind: type[BaseException] | None, exc: BaseException | None) -> None:
        """The end of the block, but the close of the session (DESIGN.md 90.35 point 6)."""
        self._unmade(kind, exc)
        if kind is None and self._state == "new":
            self._start()  # a block with no verify section
        if kind is None and self._state == "applied":
            name = self._device.name
            if self._minutes:
                try:
                    self._send("confirm", "configure confirm")
                except _RanOut:  # DESIGN.md 90.36: a confirmation now would confirm nothing
                    n = len(self._lines["apply"])
                    raise self._expired(f"all {n} apply lines went in" +
                                        (", and the verify part was done" if self._read else "")) from None
                except BaseException as e:  # DESIGN.md 90.25, 90.28: the timer still runs, the change is not done
                    self._state = "undone"
                    # DESIGN.md 90.30 point 2, 90.37 point 2: it may have been taken
                    if isinstance(e, (TimeoutError, _Unknown)):
                        how = (f"the device answered `configure confirm` with words Bogolang does not know ({e})"
                               if isinstance(e, _Unknown) else
                               f"`configure confirm` got no answer within {device.LINE_WAIT} seconds")
                        raise self._fail(
                            f"The change on {name} was sent, but {how}. The device may have taken the "
                            "confirmation, or it may go back to its configuration of before the change within "
                            f"{self._minutes} minute(s). Check the device now.", False, "in doubt", "unsure") from None
                    if isinstance(e, _Raised):  # DESIGN.md 90.44 A1.1: handed, then the session raised
                        raise self._fail(
                            f"The change on {name} was sent, but the session failed at `configure "
                            f"confirm` ({e}). The device may have taken the confirmation, or it may go back to its "
                            f"configuration of before the change within {self._minutes} minute(s). Check the device "
                            "now.", False, "in doubt", "unsure") from None
                    timer = (f"The device's own timer is set: it goes back to its configuration of before the "
                             f"change within {self._minutes} minute(s).")
                    if isinstance(e, Exception):  # _send gives a RuntimeError, or the stop itself
                        raise self._fail(f"The change on {name} was not confirmed: {e}. {timer}", False,
                                         "not confirmed", "runs") from None
                    assert self._session is not None
                    # DESIGN.md 90.34 point 2: once written, the device may have taken it
                    handed = self._session._t.handed
                    self._tell(self._fail(
                        f"The change on {name} was sent, but the program was stopped at `configure "
                        f"confirm` ({type(e).__name__}). The device may have taken the confirmation, or it may go "
                        f"back to its configuration of before the change within {self._minutes} minute(s). Check "
                        "the device now." if handed else
                        f"The change on {name} was not confirmed: `configure confirm` could not be "
                        f"sent (the program was stopped before it was written, {type(e).__name__}). {timer}",
                        False, "in doubt" if handed else "not confirmed", "unsure" if handed else "runs"),
                        type(e).__name__)
                    raise
                self._armed = 0.0  # taken: no timer runs any more (DESIGN.md 90.36)
                if self._stop:  # DESIGN.md 90.32: taken, so the timer is stopped; the rollback follows
                    n = len(self._lines["apply"])
                    raise self._undo(f"{_printed('`configure confirm`', self._stop)}. {n} of {n} apply lines had "
                                     "been sent when it was seen. The device took the confirmation, so its timer "
                                     "is stopped", timer=False)
            self._state = "done"
            self._end_as("done", "confirmed" if self._minutes else "none")
        elif self._state == "applied":  # stopped from outside, Ctrl+C for one: do not leave it half done
            stop = "" if kind is None or issubclass(kind, Exception) else kind.__name__
            self._stopped_by(stop)
            self._tell(self._undo(f"the program was stopped ({kind.__name__ if kind else ''})"), stop)

    # --- the result (DESIGN.md 90.44 B5 to B7) ---------------------------------------------------

    def _keep(self, s: _Sent) -> None:
        """A row of the change, given to its result."""
        self._kept.append(s)
        self._put(s)

    def _put(self, s: _Sent) -> None:
        """The ChangeLine of a row, new, or made again after a mend (DESIGN.md 90.44 A4, B6)."""
        lines = self._result._lines
        if s.at < 0:
            s.at = len(lines)
            lines.append(s.line())
            self._add(s)
        else:
            lines[s.at] = s.line()
            self._sync()  # a mend is rare: the whole count again

    def _add(self, s: _Sent) -> None:
        """The counts with one new row, in steps of one: the work grows with the rows, never faster (review
        of B-i). _sync counts them all again, at an ending and after a mend."""
        r, line = self._result, self._result._lines[s.at]
        junos = isinstance(self, _JunosChange)
        if not s.own and s.section == "rollback":
            if s.state == "taken" and not s.left and (not junos or self._rolled):
                r._set(rollback_went=r.rollback_went + 1)
            elif s.state == "refused":
                r._set(rollback_refused=r.rollback_refused + 1)
            elif s.state == "not sent":
                r._set(rollback_not_sent=r.rollback_not_sent + 1)
        if not s.own and s.section == "apply":
            if s.state == "taken" and (not junos or self._committed):
                r._applied.append(s.text.strip())
            elif s.state == "refused" and not r.refused:
                r._set(refused=s.text.strip())
        if line.state != "not sent":
            started = r.started if r.started is not None else line.start
            end = line.start.to_python() + timedelta(seconds=line.lasted.value)
            r._set(started=started, lasted=Duration((end - started.to_python()).total_seconds(), "s"))
        r._set(_began=self._began)

    def _take(self, n: int, section: str, own: bool, raised: bool) -> None:
        """The rows a read or the opening handed to the change, from its n-th one (DESIGN.md 90.44 P1)."""
        handed = self._session is not None and self._session._t.handed
        for row in self._rows[n:]:
            if section == "open":
                state = "failed"
            elif not raised:
                state = "taken" if row.ok else "refused"
            else:
                state = "not sent" if row.error.startswith("not sent") or not handed else "failed"
            answer = row.error if state == "refused" else ""
            why = ("" if state in ("taken", "refused") else
                   f"not sent: {row.error}" if state == "not sent" and not row.error.startswith("not sent") else
                   row.error)
            said = " / ".join(x for x in (answer, row.said) if x)
            self._keep(_Sent(section, row.command, state, said, "", row.start, row.seconds, answer=answer, why=why,
                             own=own, row=row))

    def _sync(self) -> None:
        """The counts, the times and the lists of the result, from its rows (DESIGN.md 90.44 B5, B6)."""
        junos = isinstance(self, _JunosChange)
        mine = [s for s in self._kept if not s.own]
        back = [s for s in mine if s.section == "rollback"]
        # N: on Junos only once the rollback's commit was made; else those lines are in its draft (E)
        went = sum(s.state == "taken" and not s.left for s in back) if not junos or self._rolled else 0
        applied = [s.text.strip() for s in mine if s.section == "apply" and s.state == "taken"]
        lines = [x for x in self._result._lines if x.state != "not sent"]
        started = lines[0].start if lines else None
        lasted = 0.0
        if started is not None:
            end = lines[-1].start.to_python() + timedelta(seconds=lines[-1].lasted.value)
            lasted = (end - started.to_python()).total_seconds()
        self._result._set(
            apply_total=len(self._lines["apply"]), rollback_total=len(self._lines["rollback"]), rollback_went=went,
            rollback_refused=sum(s.state == "refused" for s in back),
            rollback_not_sent=sum(s.state == "not sent" for s in back),
            refused=next((s.text.strip() for s in mine if s.section == "apply" and s.state == "refused"), ""),
            _applied=applied if not junos or self._committed else [], started=started,
            lasted=Duration(lasted, "s"), _began=self._began)

    def _end_as(self, state: str, timer: str, why: str = "", rolled_back: bool = False) -> None:
        """The one place an ending is set on the result (DESIGN.md 90.44 B7)."""
        self._result._set(state=state, timer=timer, why=why, rolled_back=rolled_back)
        self._sync()

    def _fail(self, message: str, rolled_back: bool, state: str, timer: str) -> ChangeError:
        """The error of an ending, carrying the result (DESIGN.md 90.44 B4): the error is made here."""
        self._end_as(state, timer, message, rolled_back)
        return ChangeError(message, self._device.name, rolled_back, change=self._result)

    def _stopped_by(self, stop: str) -> None:
        """The first stop that ended or cut the change (DESIGN.md 90.44 D2)."""
        if stop and not self._result.stopped:
            self._result._set(stopped=stop)

    def _tell(self, error: ChangeError, stop: str) -> None:
        """A stop from outside goes on as it is, so nobody raises this error: its sentence, which says
        whether the rollback went in, is written on the error output instead (DESIGN.md 74.2). The
        result holds it (90.44 B3.4)."""
        self._result._set(why=str(error))
        self._stopped_by(stop)
        print(error, file=sys.stderr)

    def _unmade(self, kind: type[BaseException] | None, exc: BaseException | None) -> None:
        """A block that ended with an error of the program, or a stop, before anything was sent (B7 row A2)."""
        if kind is None or self._result.state != "new":
            return
        name = self._device.name
        if issubclass(kind, Exception):
            words = _words(exc, bare=True) if exc is not None else ""
            why = (f"The change on {name} was not made: the block ended with an error before anything was sent "
                   f"({kind.__name__}: {words})." if words else
                   f"The change on {name} was not made: the block ended with an error before anything was sent "
                   f"({kind.__name__}).")
        else:
            why = (f"The change on {name} was not made: the program was stopped ({kind.__name__}) before anything "
                   "was sent.")
            self._stopped_by(kind.__name__)
        self._end_as("not made", "none", why)

    # --- the steps --------------------------------------------------------------------------

    def _show(self, command: str) -> Output:
        assert self._session is not None
        shown = device._shown(command)
        n = len(self._rows)
        try:
            self._guard("verify", shown.strip())
            out = self._session._read(shown, change=True, rows=self._rows)  # read as a line is (DESIGN.md 90.31)
        except BaseException:
            self._take(n, "read", False, True)
            raise
        self._take(n, "read", False, False)
        self._read = True
        return out

    def _open(self) -> Session:
        """The session of a change that opens its own. A failed opening hands its row to the change
        (DESIGN.md 90.44 P1); the ending is E1."""
        if not isinstance(self._target, Device):
            return self._target
        n, name = len(self._rows), self._device.name
        device._OPENING.rows = self._rows
        try:
            return device.ssh(self._target)
        except Exception as e:
            self._take(n, "open", True, True)
            self._end_as("not made", "none", _words(e))
            raise
        except BaseException as e:
            self._stopped_by(type(e).__name__)
            self._end_as("not made", "none", f"The change on {name} was not made: the program was stopped "
                                             f"({type(e).__name__}) while the session was opened. Nothing was sent.")
            raise
        finally:
            device._OPENING.rows = None

    def _start(self) -> None:
        name = self._device.name
        if os.environ.get("BOGO_DRY") == "1":  # step 1: say what would be sent, send nothing
            print(f"DRY RUN: change on {name}. Nothing is sent.")
            first, last, confirm = self._timer_lines()  # DESIGN.md 81.2: the timer lines, in their place
            sections = [("apply", first + self._lines["apply"] + last)]
            sections += [("confirm", confirm)] if confirm else []
            for title, lines in sections + [("rollback", self._lines["rollback"])]:
                print(f"  {title}:")
                for text in lines:
                    print(f"    {text}")
            # the rows of the result: what the dry run printed, in its order, each not sent (DESIGN.md 90.44 X1)
            now = clock.now_utc()
            for section, texts, own in (("timer", first, True), ("apply", self._lines["apply"], False),
                                        ("commit", last, True), ("confirm", confirm, True),
                                        ("rollback", self._lines["rollback"], False)):
                for text in texts:
                    self._keep(_Sent(section, text, "not sent", "", "", now, 0.0, why="not sent: dry run", own=own))
            self._state = "dry"
            self._end_as("dry", "none")
            return
        if not self._lines["apply"] or not self._lines["rollback"]:
            raise self._fail(f"The change on {name} has no apply lines or no rollback lines. Nothing was sent.",
                             False, "not made", "none")
        self._session = self._open()
        self._backup()
        self._state = "applied"  # from here on, a failure is followed by the rollback
        self._result._set(state="applied")
        enter = f"configure terminal revert timer {self._minutes}" if self._minutes else ""
        try:
            refused = self._config("apply", self._lines["apply"], enter)
        except _NotLeft as e:
            raise self._undo(str(e)) from None
        except _RanOut:  # DESIGN.md 90.36: no apply line more, no rollback line
            raise self._expired(f"{self._through} of {len(self._lines['apply'])} apply lines had been sent") from None
        except Exception as e:
            if not self._entered:  # DESIGN.md 90.26 point 1: no apply line went, so no rollback
                raise self._not_entered(f"the session failed at `{enter or 'configure terminal'}` ({e})",
                                        str(e) or type(e).__name__) from None
            # DESIGN.md 90.44 A1.5: the line in flight, handed over or not (_config counted it in _handed)
            cut, why = self._lines["apply"][self._through].strip(), _words(e)
            went = f"{self._through} of {len(self._lines['apply'])} apply lines went in before it"
            raise self._undo(f"the session failed at the apply line `{cut}` ({why}): the device may or may not have "
                             f"taken it. {went}" if self._handed > self._through else
                             f"the apply line `{cut}` could not be sent ({why}). {went}") from None
        except BaseException as e:  # Ctrl+C while the lines go out: undo, then let the stop go on
            if not self._entered:
                self._tell(self._not_entered(f"the program was stopped at `{enter or 'configure terminal'}` "
                                             f"({type(e).__name__})", "the program was stopped before it was "
                                             f"written, {type(e).__name__}"), type(e).__name__)
                raise
            taken = self._first or e
            self._stopped_by(type(taken).__name__)
            if e is not taken:  # DESIGN.md 90.34 point 3: a second stop before the rollback started
                self._state = "undone"
                self._began = True  # its lines are marked: the rollback began (DESIGN.md 90.44 B6)
                self._skip("rollback", self._lines["rollback"], "the program was stopped")
                self._tell(self._fail(
                    f"The change on {name} failed: the program was stopped ({type(taken).__name__}). THE ROLLBACK WAS "
                    f"NOT SENT (a second stop, {type(e).__name__}, came before it started).{self._timer_sentence()}",
                    False, "not rolled back", "runs" if self._minutes else "none"), type(e).__name__)
                raise
            self._tell(self._undo(f"the program was stopped ({type(e).__name__})"), type(e).__name__)
            raise
        if refused and refused[2] < 0:  # DESIGN.md 90.25: configuration mode was not opened
            self._state = "undone"
            if self._minutes and self._by_prompt:  # DESIGN.md 90.44 A1.6: it may have set its timer
                raise self._fail(
                    f"The change on {name} failed: the device refused `{refused[0]}` ({refused[1]}). No apply line and "
                    "no rollback line was sent. The device may have set its own timer: it would go back to its "
                    f"configuration of before the change within {self._minutes} minute(s), which is the same. Check "
                    "the device now: whether it still stands in configuration mode, and whether a timer is pending "
                    "(`show archive config rollback timer`).", False, "not made", "unsure")
            raise self._fail(f"The change on {name} failed: the device refused `{refused[0]}` ({refused[1]}). "
                             "Nothing was changed: no apply line and no rollback line was sent.", False, "not made",
                             "none")
        if refused:
            line, words, n, how = refused
            total = len(self._lines["apply"])
            if how == "left":  # DESIGN.md 90.37 point 5: the lines after it would go out in exec mode
                raise self._undo(f"the apply line `{line.strip()}` left configuration mode after {n + 1} of {total} "
                                 f"apply lines went in (the prompt after it is {words})") from None
            if how == "printed":  # DESIGN.md 90.32: the lines are counted as sent; their answers are in doubt
                raise self._undo(f"{_printed(f'the apply line `{line.strip()}`', words)}. {n} of {total} apply "
                                 "lines had been sent when it was seen") from None
            raise self._undo(f"the device refused the apply line `{line.strip()}` ({words}). "
                             f"{n} of {total} apply lines went in before it") from None

    def _not_entered(self, why: str, unwritten: str) -> ChangeError:
        """The entry into configuration mode failed or was stopped: no apply line went (DESIGN.md 90.26).
        When the session never wrote the entry line, it was not sent and set no timer: `unwritten` says
        why, as for `configure confirm` (DESIGN.md 90.33 point b, 90.35 point 4)."""
        self._state = "undone"
        enter = f"configure terminal revert timer {self._minutes}" if self._minutes else "configure terminal"
        assert self._session is not None
        handed = self._session._t.handed
        if not handed:  # the session says it (DESIGN.md 90.40)
            why = f"`{enter}` could not be sent ({unwritten})"
            timer = " No timer was set by this change." if self._minutes else ""
        else:
            timer = (f" The device may have set its own timer: it would go back to its configuration of before "
                     f"the change within {self._minutes} minute(s), which is the same." if self._minutes else "")
        return self._fail(f"The change on {self._device.name} failed: {why}. No apply line was sent, so no rollback "
                          f"line was sent.{timer}", False, "not made", "unsure" if handed and self._minutes else "none")

    def _guard(self, section: str, text: str, own: bool = False) -> None:
        """Before a line is written: when the device's timer has run out, or is within _GUARD seconds of
        it, the line is recorded `not sent` and _RanOut raised (DESIGN.md 90.36). It works from the time
        alone: no state of the timer is read from the device. A read of the verify part is recorded in
        the form of a read that went, the command alone (DESIGN.md 90.37 point 8)."""
        why = self._ran_out()
        if why:
            if section == "verify":  # the caller makes its ChangeLine (DESIGN.md 90.44 P1)
                row = device.RecordEntry(self._device.name, text, clock.now_utc(), 0.0, False, f"not sent: {why}")
                device._RECORD.append(row)
                self._rows.append(row)
            elif not self._mark:  # an `exit` of Bogolang kept back gets no row (DESIGN.md 90.42, ruling 8)
                self._note(section, text, clock.now_utc(), 0.0, "not sent", why=f"not sent: {why}", own=own)
            raise _RanOut(why)

    def _ran_out(self) -> str:
        """Why no line may be written any more: the device's timer has run out, or is within _GUARD seconds
        of it; "" when time is left or no timer runs (DESIGN.md 90.36). The time passed is the larger of
        the monotonic one and the wall clock's: the first stops while a PC sleeps (90.37 point 3)."""
        if not self._armed:
            return ""
        passed = max(time.monotonic() - self._armed, (clock.now_utc() - self._armed_at).total_seconds())
        return f"the device's own timer of {self._minutes} minute(s) ran out" if \
            passed > self._minutes * 60 - _GUARD else ""

    def _check_timer(self) -> None:
        """Called by the session after a settle, before it writes: the same check, recorded by the
        caller, which knows the line was not written (DESIGN.md 90.37 point 4)."""
        why = self._ran_out()
        if why:
            raise _RanOut(why)

    def _expired(self, where: str) -> ChangeError:
        """The timer ran out before the change was confirmed: no rollback line was sent (DESIGN.md 90.36)."""
        self._state = "undone"
        name = self._device.name
        return self._fail(f"The change on {name} failed: the device's own timer of {self._minutes} minute(s) ran out "
                          f"before the change was confirmed, after {where}. The device goes back to its configuration "
                          "of before the change by itself. No rollback line was sent. Check the device now.",
                          False, "not confirmed", "runs")

    def _timer_lines(self) -> tuple[list[str], list[str], list[str]]:
        """What the run sends for the device's timer: before the apply lines, after them, and to confirm."""
        if not self._minutes:
            return [], [], []
        return [f"configure terminal revert timer {self._minutes}"], [], ["configure confirm"]

    def _backup(self) -> None:
        """Step 2. The running configuration, kept in a file beside the program."""
        assert self._session is not None
        n, name = len(self._rows), self._device.name
        try:
            out = self._session._read(platforms.command(self._device, "config") or "show running-config", backup=True,
                                      rows=self._rows)
        except Exception as e:  # B7 row E2: the error of today
            self._take(n, "read", True, True)
            self._end_as("not made", "none", _words(e))
            raise
        except BaseException as e:  # B7 row E3: nothing printed, as today
            self._take(n, "read", True, True)
            self._stopped_by(type(e).__name__)
            self._end_as("not made", "none", f"The change on {name} was not made: the program was stopped "
                                             f"({type(e).__name__}) during the backup read. Nothing was sent.")
            raise
        self._take(n, "read", True, False)
        text = out.text
        words = device._refusal(text, self._device.platform)  # the words of the record's `error`
        if words:  # a refusal is no backup: judged before any file is written (DESIGN.md 90.44 A4b)
            self._state = "undone"
            raise self._fail(f"The change on {name} failed: the device refused the backup read `{out.command}` "
                             f"({words}). Nothing was changed: no line of the change was sent, and no backup was "
                             "written.", False, "not made", "none")
        if os.environ.get("BOGO_REPLAY"):
            return  # a replay changes nothing, so there is nothing to keep
        folder = Path(sys.argv[0]).resolve().parent / "backups"
        stamp = clock.now_utc().strftime("%Y%m%dT%H%M%SZ")
        kept = folder / f"{self._device.name}_{stamp}.cfg"
        try:
            folder.mkdir(exist_ok=True)
            kept.write_text(text, encoding="utf-8")
        except Exception as e:  # B7 row E5: the file cannot be written; the error of today goes on
            self._end_as("not made", "none", _words(e))
            raise
        self._result._set(backup=kept)

    def _note(self, section: str, text: str, start: datetime, seconds: float, state: str, kind: str = "",
              answer: list[str] | None = None, logs: list[str] | None = None, why: str = "",
              before: list[str] | None = None, own: bool = False, prompt: str = "") -> None:
        """Keep one line, write it in the run record, and print it when the device warned (DESIGN.md 90.21).
        `before`: what the device printed before the echo, never an answer of this line (90.30 point 3)."""
        words = " / ".join(answer or [])
        apart = " / ".join([f"[{x}]" for x in logs or []] +  # log messages of the device (90.24 point 4)
                           [f"[before the line: {x}]" for x in before or []])
        both = " / ".join(x for x in (words, apart) if x)
        # the column of the record: a refusal is in `error`; a failed line keeps the words it got (90.37)
        said = both if state in ("taken", "failed") else apart
        if self._mark:  # an `exit` of Bogolang says so first (DESIGN.md 90.42 point 9)
            said, both = (f"{self._mark} / {x}" if x else self._mark for x in (said, both))
        error = why if state in ("not sent", "failed") else words if state == "refused" else ""
        self._row = device.RecordEntry(self._device.name, f"[{'apply' if section == 'timer' else section}] {text}",
                                       start, seconds, state == "taken", error, said)
        device._RECORD.append(self._row)
        self._rows.append(self._row)
        # a Junos read of the verify part is a row `read` of the result (DESIGN.md 90.44 D5)
        s = _Sent("read" if section == "verify" else section, text, state, both, kind, start, seconds, answer=words,
                  why=why, own=own, prompt=prompt, row=self._row)
        self._sent.append(s)
        self._last = s
        self._keep(s)
        if kind == "warning" and state == "taken":  # a failed line's words are in the error's sentence
            print(f"warning: {self._device.name} answered to '{text.strip()}': {words}", file=sys.stderr)
        if before:
            print(f"warning: {self._device.name} printed before '{text.strip()}': {' / '.join(before)}",
                  file=sys.stderr)

    def _one(self, section: str, text: str, keep: bool = True, entry: bool = False,
             leave: bool = False, inside: bool = False) -> tuple[str, str]:
        """Send one line in configuration mode. Gives the kind of the answer and its words. A line
        that is not one of the change (`configure terminal`, `end`) is kept only when it is not plain,
        or when text came before its echo (DESIGN.md 90.31).
        An entry is refused unless the last prompt shows configuration mode (DESIGN.md 90.26 point 2);
        `end` (leave) is refused when it does (90.32 point 2). A refusal printed before the line, but
        before an entry, is kept in self._stop for the caller (90.32 point 1). Every line but `end` is
        first checked against the device's timer (90.36).
        inside: an apply or rollback line; when the prompt after it is out of configuration mode, its
        record says so and self._out holds that prompt for the caller (90.37 point 5). `configure
        confirm` whose answer is not known to mean it was taken is failed, and _Unknown raised (90.37)."""
        assert self._session is not None
        self._session._t.handed = False  # a stop before the session is called hands nothing over (90.40)
        own = not inside or bool(self._mark)  # a row Bogolang wrote, not the program (DESIGN.md 90.44 D6)
        if not leave:
            self._guard(section, text, own)
        start, t0 = clock.now_utc(), time.monotonic()
        # the line written before, as the session knows it: a `verify` read too (DESIGN.md 90.33 point c)
        last, self._stop, self._out, self._after = self._session._t.wrote, "", "", ""
        self._by_prompt = False
        try:
            raw = self._session._t.config_line(text)
        except BaseException as e:
            why = str(e) or type(e).__name__
            # a line not of the change is in the record only when it is where the session failed first;
            # a line the timer stopped always is (DESIGN.md 90.37 point 4, 90.38 point 2)
            if self._mark and isinstance(e, _RanOut) and not self._session._t.handed:
                pass  # an `exit` of Bogolang kept back by the timer gets no row (DESIGN.md 90.42, ruling 8)
            elif keep or isinstance(e, _RanOut) or not any(x.state == "failed" for x in self._sent):
                if not self._session._t.handed:  # never handed to the package (DESIGN.md 90.33 point b, 90.40)
                    self._note(section, text, start, time.monotonic() - t0, "not sent", why=f"not sent: {why}",
                               own=own)
                else:
                    self._note(section, text, start, time.monotonic() - t0, "failed", why=why, own=own)
            raise
        # from here the answer was read: a stop (or an error) before its entry is made still records the
        # line, with what is known, then goes on (DESIGN.md 90.28 point 3.2, 90.35 point 5)
        n, got = len(self._sent), None
        try:
            before, rows = _clean(raw, text, last)
            kind, answer, logs = platforms.sort_answer(self._device.platform, rows)
            got = kind, answer, logs
            ahead, said, _ = platforms.sort_answer(self._device.platform, before)  # the same marks (90.32)
            if ahead == "refusal" and not entry:
                self._stop = " / ".join(said)
            prompts = [x.strip() for x in raw.replace("\r", "").split("\n") if _PROMPT_IN_FRONT.fullmatch(x.strip())]
            top = bool(prompts) and _TOP.fullmatch(prompts[-1]) is not None
            self._after = prompts[-1] if prompts else ""  # the last prompt of the whole answer (90.42 point 1)
            if entry and kind != "refusal" and not top and not isinstance(self._session._t, device._Replay):
                kind = "refusal"  # DESIGN.md 90.28 point 1: only the top prompt says the entry was taken; a replay has none
                self._by_prompt = True
                answer.append("no prompt came after it" if not prompts else
                              f"the prompt after it is {prompts[-1]}, a place inside configuration mode, not its top"
                              if in_configuration(prompts[-1]) else
                              f"the prompt after it is {prompts[-1]}, not a prompt of configuration mode")
            # inside or outside configuration mode: one rule, the bracketed part (DESIGN.md 90.38 point 1)
            if leave and prompts and in_configuration(prompts[-1]):  # DESIGN.md 90.32 point 2; a replay has no prompt
                if kind != "refusal":
                    answer.append(f"the prompt after it is {prompts[-1]}, still in configuration mode")
                kind = "refusal"
            # a line of the change that left configuration mode (90.37 point 5); a replay has no prompt
            if inside and kind != "refusal" and prompts and not in_configuration(prompts[-1]):
                self._out = prompts[-1]
                answer.append(f"the prompt after it is {self._out}, out of configuration mode")
            unknown = (text.strip() == "configure confirm" and kind != "refusal" and
                       not platforms.confirmed(self._device.platform, answer))
            # the prompt of the result: the last prompt of the answer read, an entry's too (D12; ruling 4 of B-i)
            prompt = self._after
            if unknown:  # DESIGN.md 90.37 point 2: the device may not have taken it
                self._note(section, text, start, time.monotonic() - t0, "failed", kind, answer, logs,
                           why="the device answered with words Bogolang does not know", before=before, own=own,
                           prompt=prompt)
                raise _Unknown(" / ".join(answer))
            if keep or kind in ("warning", "refusal") or before:  # text before the line is never dropped (90.31)
                self._note(section, text, start, time.monotonic() - t0, "refused" if kind == "refusal" else "taken",
                           kind, answer, logs, before=before, own=own, prompt=prompt)
                if self._out and self._last is not None:
                    self._last.left = True  # out of configuration mode after it: in no count but L (B6)
                    self._sync()
        except BaseException as e:
            if len(self._sent) == n and (keep or not any(x.state == "failed" for x in self._sent)):
                if got is None:
                    self._note(section, text, start, time.monotonic() - t0, "failed", why=str(e) or type(e).__name__,
                               own=own)
                else:
                    self._note(section, text, start, time.monotonic() - t0,
                               "refused" if got[0] == "refusal" else "taken", got[0], got[1], got[2], own=own,
                               prompt=self._after)
            raise
        return kind, " / ".join(answer)

    def _config(self, section: str, lines: list[str], enter: str) -> tuple[str, str, int, str] | None:
        """Open configuration mode, with `enter` when it is given, send the lines one at a time, and
        leave. The first refused line stops the sending: gives that line, the words of the device,
        how many lines went in before it (-1: configuration mode itself was refused), and ""; a
        refusal printed before a line stops it too: that line, its words, how many lines were sent,
        and "printed" (DESIGN.md 90.32); a line that left configuration mode: that line, the prompt
        after it, the lines before it, and "left", with no `end` sent (90.37 point 5). A session that
        fails raises, the lines after it not sent. After the apply lines, a failed or refused `end`
        raises _NotLeft (DESIGN.md 90.26 point 4)."""
        assert self._session is not None
        i, refused = -1, None
        self._entered, self._through, self._handed, self._left = False, 0, 0, ""
        shape = self._shape(section, lines)
        try:
            # `end` was refused at the top: no second entry (90.28). Only when the session's very last
            # read was that prompt: a read, a cancel key or an error after it clears it (90.31)
            if section == "rollback" and _TOP.fullmatch(self._session._t.last_prompt):
                self._after = self._session._t.last_prompt  # the prompt before the first line (90.42 point 1)
                self._note(section, "configure terminal", clock.now_utc(), 0.0, "not sent",
                           why="not sent: the session already stands at the top of configuration mode", own=True)
            else:
                if enter:  # the device starts its timer when it takes this line: the clock starts now (90.36)
                    self._armed, self._armed_at = time.monotonic(), clock.now_utc()
                    self._session._t.ready = self._check_timer  # checked again after a settle (90.37)
                kind, words = self._one("timer" if enter else section, enter or "configure terminal",
                                        keep=bool(enter), entry=True)
                if kind == "refusal":  # still outside configuration mode: nothing more, not even `end`
                    self._skip(section, lines, "the line before was refused")
                    return enter or "configure terminal", words, -1, ""
            self._entered = True
            if shape is not None:  # the rollback that goes on (DESIGN.md 90.42)
                refused = self._go_on(lines, shape)
                if refused is not None and refused[3] in ("left", "out"):
                    return refused  # out of configuration mode: no `end` (90.37 point 5, 90.42 point 6)
            for i, line in enumerate(lines if shape is None else []):
                kind, words = self._one(section, line, inside=True)
                if kind == "refusal":
                    self._skip(section, lines[i + 1:], "the line before was refused")
                    refused = line, words, i, ""
                    break
                self._through = i + 1
                if self._stop:  # a refusal printed before the line: no line after it (DESIGN.md 90.32)
                    self._skip(section, lines[i + 1:], "a refusal was printed before the line before")
                    refused = line, self._stop, i + 1, "printed"
                    break
                if self._out:  # out of configuration mode: no line after it, and no `end` (DESIGN.md 90.37)
                    self._skip(section, lines[i + 1:], "a line before left configuration mode")
                    return line, self._out, i, "left"
        except BaseException as e:
            ran_out = isinstance(e, _RanOut)  # the line at i was not written (DESIGN.md 90.36)
            # the lines handed to the session: those answered, and the one in flight when it was written
            why = str(e) if ran_out else "the session failed" if isinstance(e, Exception) else "the program was stopped"
            if not isinstance(e, Exception) and self._first is None:
                self._first = e  # the first stop the change took: any other is a second one (DESIGN.md 90.34)
            if self._fate is not None:  # 90.42: the lines not reached yet, in order
                self._handed = self._through + (not ran_out and self._session._t.handed)
                if self._flying >= 0 and (ran_out or not self._session._t.handed):
                    self._fate[self._flying] = "not sent"  # never written: the guard, or a lost prompt (90.36, 90.40)
                for k in range(self._from, len(lines)):
                    if not self._fate[k]:
                        self._fate[k] = "not sent"
                        self._note(section, lines[k], clock.now_utc(), 0.0, "not sent", why=f"not sent: {why}")
            else:
                self._handed = self._through + (not ran_out and 0 <= i == self._through and self._session._t.handed)
                self._skip(section, lines[i + 1:], why)
            # an entry that failed or was stopped, or a stop that cuts the rollback: nothing more at all
            # (DESIGN.md 90.30 point 1, 90.33 point 3). The timer ran out: `end` when in configuration mode (90.36)
            # the timer ran out: `end` unless the last prompt is known to be outside (DESIGN.md 90.38 point 1)
            known = self._session._t.last_prompt
            inside = self._entered or ran_out and (not known or in_configuration(known))
            if inside and (section == "apply" or isinstance(e, Exception)):
                self._end(section, True, len(lines))
            raise
        if shape is not None and (self._halt or self._refusals or self._skipped) and self._after and \
                not in_configuration(self._after):
            # DESIGN.md 90.42 point 8.1, correction D and ruling R2: no `end` out of configuration mode, after
            # a stop of 90.42 or with a tail only; otherwise as 2a writes it
            return refused
        printed = self._end(section, refused is not None or section != "apply", len(lines))
        self._end_words = printed if section == "rollback" else ""
        if printed and refused is None and not self._halt:  # before the rollback's `end` (DESIGN.md 90.32)
            refused = "end", printed, len(lines), "printed"
        return refused

    def _shape(self, section: str, lines: list[str]) -> platforms.Shape | None:
        """The structure of the rollback lines when piece 2b applies to them; None when they run as in
        2a: the apply lines, a replay (it reads no prompt, 90.42 point 2.6), and an indentation that
        cannot be read (90.42 point 1)."""
        assert self._session is not None
        if section != "rollback" or isinstance(self._session._t, device._Replay):
            return None
        shape = platforms.Shape(lines)
        return None if shape.fault else shape

    def _go_on(self, lines: list[str], s: platforms.Shape) -> tuple[str, str, int, str] | None:
        """Send the rollback lines by the rules of DESIGN.md 90.42: where the device is after a taken
        line (point 3), the going-on after a refused one (point 4), the next line (point 5), the `exit`
        of Bogolang (point 6), the lines with no command (point 7). A stop of 90.42 sets self._halt, and
        the lines after it are not sent. Gives what the 2a loop gives for the stops of 2a it keeps (point
        2.3): a refusal printed before a line ("printed"; "printed-exit" before an `exit` of Bogolang), a
        line that left configuration mode ("left"); and "out" for an `exit` that left it. After "left" and
        "out" no `end` is sent."""
        total = len(lines)
        fate = [""] * total
        self._fate, self._refusals, self._skipped, self._halt, self._halt_taken = fate, [], 0, "", False
        why = [""] * total  # a reason of 90.42 given to a line ahead of its turn
        said = [""] * total  # the reason each line not sent was given: a line with no command takes it on
        place: dict[int, str] = {}  # the place prompt of a command line in its own place (point 1)
        prompt, flat, gap, last = self._after, "", False, -1
        limit = max(1, s.levels - 1)  # the tries of `exit` (point 6.2)
        inside = ""  # the place prompt of the last first-level line in its own place: one level in (correction B)
        at_top = "the device already stands at the top of configuration mode"

        def stop(reason: str, taken: bool) -> None:
            self._halt, self._halt_taken = reason, taken

        def mark(idx: list[int], reason: str) -> None:
            for c in idx:
                why[c] = why[c] or reason

        def skip(k: int, reason: str, ours: bool = True) -> None:
            fate[k], said[k] = "not sent", reason
            self._skipped += ours
            self._note("rollback", lines[k], clock.now_utc(), 0.0, "not sent", why=f"not sent: {reason}")

        self._flying, self._from = -1, 0
        for k, line in enumerate(lines):
            text = line.strip()
            before = max((c for c in range(k) if s.command[c]), default=-1)  # the command line before it
            inherited = said[before] if not s.command[k] and before >= 0 and fate[before] == "not sent" else ""
            reason = why[k] or inherited or (f"the rollback stopped ({self._halt})" if self._halt else "")
            if reason:
                skip(k, reason)
                continue
            # correction B: the engineer's own first-level `exit`, in the going-on state
            own_exit = s.first(k) and (text.split()[:1] or [""])[0].lower() == "exit"
            was_gap, handed = gap, False
            if s.command[k] and gap:  # point 5: the next line after a refused line or a line not sent
                gap = False
                # correction B(1) and ruling 2: X goes in place of Bogolang's `exit` only when the prompt
                # already is the remembered one of one level in; otherwise Bogolang's own reach the top
                target = inside if own_exit and inside and _same(prompt, inside) else ""
                handed = bool(target)  # X goes in place of an `exit` of Bogolang, and is checked as one (R1)
                if not prompt:
                    stop(f"the prompt after the rollback line `{lines[last].strip()}` is not known",
                         fate[last] == "taken")
                elif s.first(k) and not _top(prompt) and not (target and _same(prompt, target)):
                    # point 6: Bogolang's own `exit`, as many as needed
                    self._flying, self._from = -1, k
                    for tries in range(1, limit + 1):
                        was = prompt
                        self._mark = _MARK
                        try:
                            kind, words = self._one("rollback", "exit", inside=True)
                        finally:
                            self._mark = ""
                        prompt = self._after
                        if self._stop:  # 2.3: a refusal printed before it stops as in 2a
                            return self._printed_at(lines, k, "exit", "printed-exit")
                        if kind == "refusal":
                            stop(f"the device refused `exit` ({words})", False)
                        elif self._out:  # no `end` and no `configure confirm` after it (90.37 point 5)
                            stop(f"`exit` left configuration mode (the prompt after it is {self._out})", False)
                            for c in range(k, total):
                                skip(c, f"the rollback stopped ({self._halt})")
                            return "exit", self._out, 0, "out"
                        elif not prompt:
                            stop("the prompt after `exit` is not known", False)
                        elif _same(prompt, was) or not _top(prompt) and tries == limit and \
                                not (target and _same(prompt, target)):
                            stop("`exit` did not bring the device to the top of configuration mode (the prompt "
                                 f"after it is {prompt})", False)
                        if self._halt or _top(prompt) or target and _same(prompt, target):
                            break
                elif not s.first(k) and not s.sibling(k, last):
                    stop(f"the rollback line `{text}` follows a refused or skipped line and belongs to an outer "
                         "place that Bogolang cannot check", False)
                elif not s.first(k) and not _same(prompt, place[s.parent[k]]):  # correction C: its own place
                    stop(f"the device is not in the place `{lines[s.parent[k]].strip()}` the rollback line `{text}` "
                         f"was written for (the prompt is {prompt})", False)
                if self._halt:
                    skip(k, f"the rollback stopped ({self._halt})")
                    continue
            # correction B(2) and ruling 1: anywhere in the going-on state, the engineer's first-level `exit`
            # at the top would leave configuration mode, so it is not sent. With K = 0 and S = 0: as in 2a
            if own_exit and _top(prompt) and (self._refusals or self._skipped):
                skip(k, at_top)
                gap = was_gap
                continue
            was, self._flying, self._from = prompt, k, k + 1
            kind, words = self._one("rollback", line, inside=True)
            self._flying, prompt = -1, self._after
            if kind == "refusal":
                self._refusals.append((text, words))
            if self._stop:  # 2.3: a refusal printed before the line, as in 2a; the line counts by its answer
                fate[k] = "refused" if kind == "refusal" else "taken"
                self._through += 1
                return self._printed_at(lines, k + 1, line, "printed")  # 2a counts the lines sent
            if self._out:  # 2.3: out of configuration mode, as in 2a; this line is in no count
                for c in range(k + 1, total):
                    skip(c, "a line before left configuration mode", False)
                return line, self._out, self._through, "left"  # 2a counts the lines before it
            fate[k] = "refused" if kind == "refusal" else "taken"
            self._through += 1
            if not s.command[k]:  # point 7: judged by its answer and its prompt
                if not prompt and kind != "refusal":  # ruling 5 of 2026-12-02: REASON 7
                    stop(f"the prompt after the rollback line `{text}` is not known", True)
                elif kind == "refusal" or not _same(prompt, was):
                    stop(f"the line `{text}`, which holds no command, was refused or moved the device (the prompt "
                         f"after it is {prompt or 'not known'})", kind != "refusal")
                continue
            last, nxt = k, s.next[k]
            first = (text.split()[:1] or [""])[0].lower()
            in_place = "the rollback line the engineer wrote in place of an `exit` of Bogolang"
            if handed and kind == "refusal":  # ruling R1: checked as point 6.4 checks Bogolang's own
                stop(f"the device refused `exit`, {in_place} ({words})", False)
                continue
            if handed and prompt and not _top(prompt):
                stop(f"`exit`, {in_place}, did not bring the device to the top of configuration mode (the prompt "
                     f"after it is {prompt})", False)
                continue
            if kind == "refusal":  # point 4, its steps in their order (the rule "fewer lines", 2.7)
                if flat:
                    stop(flat, False)
                elif not was or not prompt:
                    stop(f"the prompt after the rollback line `{text}` is not known", False)
                elif not _same(prompt, was) and not _top(prompt):
                    stop(f"the prompt after the refused rollback line `{text}` is {prompt}, not the one before it or "
                         "the top", False)
                elif not s.under(k) and s.sibling(k, nxt) and first not in ("no", "default"):
                    stop(f"the lines after `{text}` may belong to it" if s.first(k) else
                         f"the lines after `{text}` in `{lines[s.parent[k]].strip()}` may depend on it", False)
                else:
                    mark(s.block(k), "the line it belongs to was refused")
                    if _top(prompt) and not _top(was) and not s.first(k):  # step 6: the device left the place
                        a = k
                        while s.parent[a] >= 0:
                            a = s.parent[a]
                        c, rest = s.next[s.block(k)[-1]] if s.under(k) else nxt, []
                        while c >= 0 and not s.first(c):
                            rest.append(c)
                            c = s.next[c]
                        mark(rest, f"the device left the place of `{lines[a].strip()}`")
                    gap = True
                continue
            # point 3: a taken command line. Q is the parent's prompt; outs, the prompts further out
            outs, a = [], s.parent[k]
            while a >= 0:
                a = s.parent[a]
                outs.append(place[a] if a >= 0 else _TOP_MODE)
            q = place[s.parent[k]] if s.parent[k] >= 0 else _TOP_MODE
            if not prompt:
                stop(f"the prompt after the rollback line `{text}` is not known", True)
            elif _same(prompt, q):  # (a) it opened nothing
                if s.under(k):
                    mark(s.block(k), f"the device did not enter a place after `{text}`")
                    gap = True
            elif (first == "exit" or first.startswith("exit-")) and outs and _same(prompt, outs[0]) \
                    and not s.under(k) and not s.sibling(k, nxt):
                pass  # (a2) the engineer's own `exit` closes its block (S1)
            elif any(_same(prompt, o) for o in outs):  # (b) it ran in a place further out
                note = f"the prompt after it is {prompt}, further out than the place it was written for"
                assert self._row is not None
                for entry in (self._row, self._sent[-1]):  # its own row (DESIGN.md 90.44 A4)
                    entry.said = f"{entry.said} / {note}" if entry.said else note
                self._put(self._sent[-1])  # its ChangeLine, made again from the mended row
                stop(f"the rollback line `{text}` left the place it was written for (the prompt after it is "
                     f"{prompt})", True)
            elif s.under(k):  # (c) in its own place
                place[k] = prompt
                inside = prompt if s.first(k) else inside
            elif s.sibling(k, nxt) and not flat:  # (c) flat from here to the end (decision 6)
                flat = (f"the prompt after `{text}` is {prompt}, a place, and the lines after `{text}` stand at its "
                        "level")
        return None

    def _printed_at(self, lines: list[str], at: int, line: str, how: str) -> tuple[str, str, int, str]:
        """A refusal printed before a line or an `exit` of Bogolang (90.32, kept by 90.42 point 2.3): the
        lines from `at` on are not sent, as in 2a; `end` follows."""
        assert self._fate is not None
        for k in range(at, len(lines)):
            if not self._fate[k]:
                self._fate[k] = "not sent"
                self._note("rollback", lines[k], clock.now_utc(), 0.0, "not sent",
                           why="not sent: a refusal was printed before the line before")
        return line, self._stop, self._through, how

    def _tail(self) -> str | None:
        """The tail of DESIGN.md 90.42 point 9, or None when it is not added: K = 0, S = 0 and no stop
        of 90.42, or a rollback that ran as in 2a."""
        if self._fate is None or not (self._refusals or self._skipped or self._halt):
            return None
        k, j, out = len(self._refusals), self._fate.count("not sent"), ""
        if k:
            line, words = self._refusals[0]
            out = f"; the device refused 1, `{line}` ({words})" if k == 1 else \
                f"; the device refused {k}, the first `{line}` ({words})"
        if j:
            out += "; 1 was not sent" if j == 1 else f"; {j} were not sent"
        return out

    def _went(self) -> int:
        """N: the rollback lines the device took (DESIGN.md 90.42 point 9)."""
        return (self._fate or []).count("taken")

    def _end(self, section: str, quiet: bool, total: int) -> str:
        """Leave configuration mode. Quiet: what failed before is what is said, and the answer is only
        recorded. Gives the words of a refusal printed before `end` when quiet (DESIGN.md 90.32)."""
        try:
            kind, words = self._one(section, "end", keep=False, leave=True)
        except Exception as e:
            if quiet:
                # the session is gone. After the apply lines what failed is already said; after all the
                # rollback lines this is what failed (DESIGN.md 90.35 point 7)
                self._left = f"`end` after them failed ({str(e) or type(e).__name__})"
                return ""
            raise _NotLeft(f"the session failed at `end` ({str(e) or type(e).__name__}) after all {total} apply "
                           "lines went in") from None
        if quiet:
            if kind == "refusal":
                self._left = f"the device refused `end` after them ({words})"
            return self._stop
        if kind == "refusal":
            raise _NotLeft(f"the device refused `end` ({words}) after all {total} apply lines went in")
        if self._stop:
            raise _NotLeft(f"{_printed('`end`', self._stop)}. {total} of {total} apply lines had been sent when it "
                           "was seen")
        return ""

    def _skip(self, section: str, lines: list[str], why: str) -> None:
        for text in lines:
            self._note(section, text, clock.now_utc(), 0.0, "not sent", why=f"not sent: {why}")

    def _send(self, phase: str, command: str) -> None:
        """A line of operational mode (`configure confirm`), sent and read as a line of the change:
        its wait, its prompt, its echo (DESIGN.md 90.30 point 2, 90.31)."""
        try:
            kind, words = self._one(phase, command)  # a stop too is in the record (90.28 point 3), then goes on
        except (_RanOut, _Unknown):
            raise
        except Exception as e:
            assert self._session is not None
            if not self._session._t.handed:  # never written: the timer surely runs (DESIGN.md 90.33 point b)
                raise RuntimeError(f"`{command}` could not be sent ({str(e) or type(e).__name__})") from None
            # a time-out stays one: the device may have taken the line (DESIGN.md 90.30 point 2); any other
            # error after the hand-over may have been taken too (DESIGN.md 90.44 A1.1, A1.2)
            raise (TimeoutError if isinstance(e, TimeoutError) else _Raised)(_words(e)) from None
        if kind == "refusal":
            raise RuntimeError(f"the device refused `{command}` ({words})")

    def _undo(self, why: str, timer: bool = True) -> ChangeError:
        """Step 7. Send the rollback lines. Returns the error for the caller to raise. timer=False: the
        device took the confirmation, so no timer runs and no second confirmation is sent (90.32)."""
        name = self._device.name
        self._state = "undone"
        self._began = True
        total = len(self._lines["rollback"])
        sentence = self._timer_sentence(timer)
        # the timer by the sentence, "by T" (DESIGN.md 90.44 B7)
        by_t = "confirmed" if not timer else "runs" if self._minutes else "none"

        def ends(message: str, rolled_back: bool = False, tm: str = by_t) -> ChangeError:
            return self._fail(message, rolled_back, "rolled back" if rolled_back else "not rolled back", tm)

        try:
            refused = self._config("rollback", self._lines["rollback"], "")
            tail = self._tail()  # DESIGN.md 90.42 point 9: None when nothing was refused, skipped or stopped
            if refused and refused[3] != "out":
                line, words, n, how = refused
                if how == "left":  # DESIGN.md 90.37 point 5: nothing more, not its `end`, not its confirm
                    return ends(f"The change on {name} failed: {why}. THE ROLLBACK WAS NOT COMPLETED (the "
                                f"rollback line `{line.strip()}` left configuration mode): "
                                f"{n if tail is None else self._went()} of {total} rollback lines went in "
                                f"before it{tail or ''}.{sentence}")
                if how.startswith("printed"):  # DESIGN.md 90.32: a refusal printed before a rollback line or its `end`
                    what = ("`exit`, sent by Bogolang," if how == "printed-exit" else "`end`" if line == "end" else
                            f"the rollback line `{line.strip()}`")
                    raise _Doubt(f"{_printed(what, words)}; {n} of {total} rollback lines had been sent when it was "
                                 "seen" if tail is None else
                                 f"{_printed(what, words)}; {self._went()} of {total} rollback lines went in{tail}")
                if n < 0:  # `configure terminal` itself: no rollback line was written
                    raise RuntimeError(f"the device refused `{line.strip()}` ({words})")
                # DESIGN.md 90.35 point 7: the lines before it went in; a rollback that runs as in 2a stops here
                return ends(f"The change on {name} failed: {why}. THE ROLLBACK WAS NOT COMPLETED (the device "
                            f"refused the rollback line `{line.strip()}` ({words})): {n} of {total} rollback "
                            f"lines went in before it.{sentence}")
            if tail is not None:  # DESIGN.md 90.42 point 9: the rollback went on to its end, or stopped by 90.42
                end = (f", and {self._left}" if self._left else
                       f", and the device printed a refusal before `end` ({self._end_words})" if self._end_words else "")
                head = "THE ROLLBACK MAY HAVE GONE INTO THE WRONG PLACE" if self._halt_taken else \
                    "THE ROLLBACK WAS NOT COMPLETED"
                return ends(f"The change on {name} failed: {why}. {head}{f' ({self._halt})' if self._halt else ''}"
                            f": {self._went()} of {total} rollback lines went in{tail}{end}.{sentence}")
        except Exception as e:
            tail = self._tail()
            if isinstance(e, _RanOut):  # DESIGN.md 90.36: the device goes back by itself; no line more
                if tail is not None:
                    return ends(f"The change on {name} failed: {why}. THE ROLLBACK WAS NOT COMPLETED: "
                                f"{self._went()} of {total} rollback lines went in before {e}{tail}. The device "
                                "loads its configuration of before the change by itself, which is the same "
                                "state. Check the device now.", tm="runs")
                if self._through:
                    return ends(f"The change on {name} failed: {why}. THE ROLLBACK WAS NOT COMPLETED: "
                                f"{self._through} of {total} rollback lines were sent before {e}. The device "
                                "loads its configuration of before the change by itself, which is the same "
                                "state. Check the device now.", tm="runs")
                return ends(f"The change on {name} failed: {why}. No rollback line was sent: {e} before the "
                            "rollback started. The device goes back to its configuration of before the change "
                            "by itself. Check the device now.", tm="runs")
            if isinstance(e, _Doubt):
                return ends(f"The change on {name} failed: {why}. THE ROLLBACK MAY NOT HAVE GONE IN ({e}).{sentence}")
            if self._handed and tail is not None:  # DESIGN.md 90.42 point 9
                return ends(f"The change on {name} failed: {why}. THE ROLLBACK WAS NOT COMPLETED ({e}): "
                            f"{self._went()} of {total} rollback lines went in{tail}.{sentence}")
            if self._handed:  # some rollback lines were written: say how many the device answered (90.35)
                return ends(f"The change on {name} failed: {why}. THE ROLLBACK WAS NOT COMPLETED ({e}): "
                            f"{self._through} of {total} rollback lines were sent.{sentence}")
            return ends(f"The change on {name} failed: {why}. THE ROLLBACK COULD NOT BE SENT ({e}).{sentence}")
        except BaseException as e:  # a stop cut the rollback (90.18 point 5): say how far it got (90.28 point 3)
            tail = self._tail()
            self._tell(ends(f"The change on {name} failed: {why}. THE ROLLBACK WAS STOPPED ({type(e).__name__}): " +
                            (f"{self._through} of {total} rollback lines were sent" if tail is None else
                             f"{self._went()} of {total} rollback lines went in{tail}") + f".{sentence}"),
                       type(e).__name__)
            raise
        # every rollback line answered, then its `end` failed or was refused: said (DESIGN.md 90.35 point 7)
        sent = f"The rollback lines were sent, but {self._left}." if self._left else "The rollback lines were sent."
        if self._left.startswith("`end` after them failed"):  # the session is gone: no confirm can be written
            after = (f" `configure confirm` was not sent: within {self._minutes} minute(s) the device loads its "
                     "configuration of before the change, which is the same state." if self._minutes and timer else
                     sentence)
            return ends(f"The change on {name} failed: {why}. {sent}{after}", True)
        note = "" if self._minutes and timer or not self._left else sentence
        tm = by_t  # the timer after the rollback's `configure confirm`, when one is sent
        if self._minutes and timer:
            stopped: BaseException | None = None
            try:
                self._send("confirm", "configure confirm")  # stop the timer: the rollback is already in
                tm = "confirmed"
                if self._stop:  # DESIGN.md 90.32: a refusal printed before it; the confirmation was taken
                    return ends(
                        f"The change on {name} failed: {why}. THE ROLLBACK MAY NOT HAVE GONE IN "
                        f"({_printed('`configure confirm`', self._stop)}; {total} of {total} rollback lines had "
                        "been sent when it was seen). The device took the confirmation, so its timer is stopped: "
                        "check the device by hand now.", tm="confirmed")
            except _RanOut as e:  # DESIGN.md 90.36: the timer brings the same state back
                tm = "runs"
                note = (f" `configure confirm` was not sent: {e} first. The device loads its configuration of "
                        "before the change by itself, which is the same state.")
            except BaseException as e:
                stopped = None if isinstance(e, Exception) else e
                tm = "unsure" if isinstance(e, (TimeoutError, _Unknown, _Raised)) else "runs"
                note = (f" `configure confirm` got no answer within {device.LINE_WAIT} seconds: the device's timer "
                        f"may still run. If it does, within {self._minutes} minute(s) it loads its configuration of "
                        "before the change, which is the same state." if isinstance(e, TimeoutError) else
                        f" The device answered `configure confirm` with words Bogolang does not know ({e}): the "
                        f"device's timer may still run. If it does, within {self._minutes} minute(s) it loads its "
                        "configuration of before the change, which is the same state." if isinstance(e, _Unknown) else
                        f" The session failed at `configure confirm` ({e}): the device may have taken the confirmation, "
                        f"or within {self._minutes} minute(s) it loads its configuration of before the change, which is "
                        "the same state." if isinstance(e, _Raised) else  # DESIGN.md 90.44 A1.2
                        f" The device's timer could not be stopped: within {self._minutes} minute(s) it loads "
                        "its configuration of before the change, which is the same state.")
            if stopped is not None:  # the stop goes on, after its sentence; written or not (DESIGN.md 90.34)
                assert self._session is not None
                stop = type(stopped).__name__
                handed = self._session._t.handed
                self._tell(ends(
                    f"The change on {name} failed: {why}. {sent} " +
                    (f"The program was stopped at `configure confirm` ({stop}): the device may have taken the "
                     f"confirmation, or within {self._minutes} minute(s) it loads its configuration of before the "
                     "change, which is the same state." if handed else
                     f"`configure confirm` could not be sent (the program was stopped before it was written, {stop})."
                     f"{note}"), True, "unsure" if handed else "runs"), stop)
                raise stopped
        return ends(f"The change on {name} failed: {why}. {sent}{note}", True, tm)

    def _timer_sentence(self, timer: bool = True) -> str:
        """What a rollback that did not go in leaves behind, by the device's timer."""
        return (" The device's timer was stopped by the confirmation: check it by hand now." if not timer else
                f" The device's own timer was set: it goes back to its configuration of before the change "
                f"within {self._minutes} minute(s)." if self._minutes else
                " No timer was set on the device: check it by hand now.")


# --- Junos (DESIGN.md 30.6) -------------------------------------------------------------------

_JUNOS_APPLY = ("set", "delete", "activate", "deactivate", "rename", "insert", "copy", "annotate")
_JUNOS_REFUSED = device._JUNOS_REFUSED  # one list of the device's words for a line it did not take
# what the device prints around an answer in configuration mode, and while a confirmed commit waits
_JUNOS_NOISE = re.compile(r"\[edit[^\]]*\]|# commit confirmed will be rolled back in \d+ minutes?"
                          r"|\{(master|backup|linecard|primary|secondary)(:[^}]*)?\}|[\w.@:-]+[>#]")
_JUNOS_GUARD = _GUARD  # seconds: closer than this to the device's timer, a change is not confirmed


def _junos_clean(text: str) -> str:
    lines = [x for x in text.replace("\r", "").split("\n") if not _JUNOS_NOISE.fullmatch(x.strip())]
    return "\n".join(lines).strip("\n")


class _JunosChange(_Change):
    """Junos applies a draft as one piece. Lines go into the draft, `commit confirmed` applies it with
    the device's own timer behind it, and a second `commit` confirms. A line the device refuses, or a
    draft that fails `commit check`, costs nothing: the draft is emptied and nothing was applied."""

    def __init__(self, target: Device | Session, revert_after: Duration | None, result: Change | None = None) -> None:
        super().__init__(target, revert_after, result)
        self._minutes = self._minutes or 10  # every change on Junos has the timer behind it
        self._result._set(revert_after=revert_after or Duration(10, "min"))
        self._began_apply = False  # `configure exclusive` was tried: the apply lines began (DESIGN.md 90.44 B6)
        self._sending = ""  # the commit line while its answer is awaited: it may be made (DESIGN.md 75.1)
        self._inside = False  # in configuration mode
        self._told: BaseException | None = None  # a stop in a leave step whose ending was said (DESIGN.md 90.44 A2.9)

    def _timer_lines(self) -> tuple[list[str], list[str], list[str]]:
        """Every change on Junos has the timer: 10 minutes when no revert_after is given."""
        return [], [f'commit confirmed {self._minutes} comment "bogolang <UTC time>"'], ["commit"]

    def _step(self, phase: str, command: str) -> str:
        """Send one line, write it to the run record, and give the device's answer without its noise.
        The answer is sorted at every step but the reads (DESIGN.md 90.21): a warning is printed."""
        assert self._session is not None
        start, t0 = clock.now_utc(), time.monotonic()
        error, text = "", ""
        # a row Bogolang wrote: every step but the program's apply and rollback lines and its reads (D6)
        own = phase not in ("apply", "rollback", "verify") or command == "commit"
        try:
            text = _junos_clean(self._session._t.step(command))
        except Exception as e:
            error = str(e) or type(e).__name__
        except BaseException as e:  # a step cut by a stop keeps its row; it counts as written (DESIGN.md 90.44 A3)
            self._note(phase, command, start, time.monotonic() - t0, "failed", why=type(e).__name__, own=own)
            raise
        seconds = time.monotonic() - t0
        if error:
            self._note(phase, command, start, seconds, "failed", why=error, own=own)
            raise RuntimeError(error)
        if phase in ("verify", "compare"):  # a read: its answer is data
            self._note(phase, command, start, seconds, "taken", own=own)
            return text
        lines = [x.strip() for x in text.split("\n") if x.strip() and set(x.strip()) != {"^"}]
        kind, answer, logs = platforms.sort_answer("junos", lines)
        self._note(phase, command, start, seconds, "refused" if kind == "refusal" else "taken", kind, answer, logs,
                   own=own)
        return text

    def _fill(self, section: str, why: str) -> None:
        """A row `not sent` for each line of a section that began and was never reached, where the record
        has no row for it (DESIGN.md 90.44 B6)."""
        if section == "apply" and not self._began_apply:
            return
        reached = sum(s.section == section and not s.own for s in self._kept)
        for text in self._lines[section][reached:]:
            self._keep(_Sent(section, text, "not sent", "", "", clock.now_utc(), 0.0, why=f"not sent: {why}"))

    def _refused(self) -> bool:
        return bool(self._sent) and self._sent[-1].state == "refused"

    def _show(self, command: str) -> Output:
        c = command.strip()
        c = c if c.lower().startswith("show ") else f"show {c}"
        device._check(c, "junos")  # a verify line reads, and nothing else
        return Output(self._step("verify", f"run {c}"), c, self._device)

    def _refuse(self, title: str, line: str) -> ChangeError:
        name = self._device.name
        return self._fail(f"The change on {name} has a {title} line Junos must not be sent: `{line}`. A line starts "
                          f"with {', '.join(_JUNOS_APPLY)}" + (", or is `rollback N`" if title == "rollback" else "")
                          + ", is written with its full path, and holds no |. Nothing was sent.", False, "not made",
                          "none")

    def _check_lines(self) -> None:
        for title in ("apply", "rollback"):
            for line in self._lines[title]:
                w = line.split()
                back = title == "rollback" and len(w) == 2 and w[0] == "rollback" and w[1].isdigit()
                try:
                    piped = bool(device._pipes(line))
                except PermissionError:
                    piped = True  # a quoted string that is never closed
                if piped or not (back or (w[:1] and w[0] in _JUNOS_APPLY)):
                    raise self._refuse(title, line)

    def _leave(self, empty: bool, ending: ChangeError | None = None) -> None:
        """Out of configuration mode, the draft emptied first when asked. Raises only a stop: then the
        sentence of the ending reached, when one is given, is written first, once (DESIGN.md 90.44 A2.9)."""
        for command in (["rollback 0"] if empty else []) + ["exit configuration-mode"]:
            try:
                self._step("leave", command)
            except Exception:
                pass
            except BaseException as stop:
                if ending is not None:
                    self._told = stop
                    self._tell(ChangeError(f"{ending} The program was stopped ({type(stop).__name__}) while Bogolang "
                                           "left configuration mode.", ending.device, ending.rolled_back),
                               type(stop).__name__)
                raise
        self._inside = False

    def _nothing(self, why: str, mend: bool = True, cut: str = "the line before was refused") -> ChangeError:
        """mend=False after a stop: the row of the step it cut is its own, and no other row is touched.
        cut: why the apply lines not reached were not sent."""
        last, s = self._row, self._last  # this change's own row, never another device's (DESIGN.md 90.44 A4)
        if mend and last is not None and (last.ok or self._refused()):
            # the line went out, and the device said no: the run record must not call it a success
            last.ok, last.error = False, f"{why} ({last.error})" if self._refused() and last.error else why
            if s is not None:  # its ChangeLine, made again from the mended row (DESIGN.md 90.44 B6)
                s.state, s.why = "refused", last.error
                self._put(s)
        self._fill("apply", cut)
        self._state = "undone"
        name = self._device.name
        error = self._fail(f"The change on {name} was not made: {why}. Nothing was applied: the draft was emptied.",
                           False, "not made", "none")
        self._leave(empty=True, ending=error)
        return error

    def _lost(self, why: str, what: str = "the session failed") -> ChangeError:
        """The session failed, or the program was stopped, while `commit confirmed` was sent. The commit
        may have been made: only the device's timer is sure (DESIGN.md 75.1)."""
        name, command = self._device.name, f"[commit] {self._sending}"
        last, s = self._row, self._last  # the commit's own row, made by _step (DESIGN.md 90.44 A3, A4)
        if last is not None and s is not None and last.command == command:
            last.ok, last.error = False, last.error or why
            s.state, s.why = "failed", last.error
            self._put(s)
        else:  # a stop from outside leaves no line of its own: the same row as before, made by _note
            self._note("commit", self._sending, clock.now_utc(), 0.0, "failed", why=why, own=True)
        self._sending = ""
        self._state = "undone"
        error = self._fail(f"The change on {name} is not confirmed: {what} while the commit was sent "
                           f"({why}). The device may have made the commit. It was not confirmed, so the device "
                           f"takes it back by itself within {self._minutes} minute(s). Check the device.",
                           False, "in doubt", "unsure")
        self._leave(empty=True, ending=error)  # a second failure does not hide the sentence
        return error

    def _start(self) -> None:
        name = self._device.name
        dry = os.environ.get("BOGO_DRY") == "1"
        if dry or (self._lines["apply"] and self._lines["rollback"]):
            self._check_lines()  # before anything is sent, and in a dry run too
        if dry or not self._lines["apply"] or not self._lines["rollback"]:
            return super()._start()  # the dry run, and the error of an empty section, are the same everywhere
        self._session = self._open()
        self._backup()
        try:
            self._draft()
        except ChangeError:
            raise
        except Exception as e:
            if self._sending:
                raise self._lost(str(e) or type(e).__name__) from None
            raise (self._undo(f"the session failed ({e})") if self._committed else
                   self._nothing(f"the session failed ({e})", cut="the session failed")) from None
        except BaseException as e:  # Ctrl+C while the lines go out
            if e is self._told:  # a stop while an ending left: its sentence is said (DESIGN.md 90.44 A2.9)
                raise
            stop = type(e).__name__
            self._stopped_by(stop)
            if self._sending:
                self._tell(self._lost(stop, "the program was stopped"), stop)
            elif self._committed:
                self._tell(self._undo(f"the program was stopped ({stop})"), stop)
            else:
                self._tell(self._nothing(f"the program was stopped ({stop})", mend=False,
                                         cut="the program was stopped"), stop)
            raise

    def _opened(self, answer: str) -> None:
        """The device must have let us into configuration mode: a login without the right, or a
        configuration locked by somebody else, answers with an error and leaves us outside."""
        m = _JUNOS_REFUSED.search(answer)
        if m:
            self._state = "undone"
            line = next((x.strip() for x in answer.splitlines() if _JUNOS_REFUSED.search(x)), m.group(0))
            self._fill("apply", "the line before was refused")
            raise self._fail(f"The change on {self._device.name} was not made: the device did not open its "
                             f"configuration ({line}). Nothing was sent.", False, "not made", "none")

    def _draft(self) -> None:
        """Steps 3 to 5: look for somebody else's draft, write ours, check it, commit it with the timer."""
        # A plain `configure` first: leaving it throws nothing away, and `show | compare` there shows
        # a draft that somebody left. `configure exclusive` would discard it on exit.
        self._opened(self._step("enter", "configure"))
        self._inside = True
        foreign = self._step("enter", "show | compare")
        self._step("enter", "exit configuration-mode")
        self._inside = False
        if foreign.strip():
            self._state = "undone"
            raise self._fail(f"The change on {self._device.name} was not made: the device already holds changes "
                             "that were not committed. They are somebody else's work and were left as they are. "
                             "Nothing was sent.", False, "not made", "none")
        self._began_apply = True  # the entry of the apply lines is tried (DESIGN.md 90.44 B6)
        self._opened(self._step("enter", "configure exclusive"))
        self._inside = True
        for line in self._lines["apply"]:
            self._step("apply", line)
            if self._refused():
                raise self._nothing(f"the device refused the line `{line}`")
        compare = self._step("compare", "show | compare")
        print(f"Junos {self._device.name} will change:\n{compare or '(nothing)'}", file=sys.stderr)
        if "configuration check succeeds" not in self._step("check", "commit check"):
            raise self._nothing("the device refused the draft at `commit check`")
        stamp = clock.now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")
        self._sending = f'commit confirmed {self._minutes} comment "bogolang {stamp}"'
        answer = self._step("commit", self._sending)
        self._sending = ""  # the device answered: what it said decides below
        if "commit complete" not in answer:
            raise self._nothing("the device did not complete the commit")
        self._committed = time.monotonic()
        self._state = "applied"  # from here on, a failure is followed by the rollback
        self._result._set(state="applied")
        self._sync()  # `applied` lists its lines once the commit was made (DESIGN.md 90.44 B5)

    def _late(self) -> bool:
        return time.monotonic() - self._committed > self._minutes * 60 - _JUNOS_GUARD

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        name = self._device.name
        try:
            self._unmade(kind, exc)
            if kind is None and self._state == "new":
                self._start()  # a block with no verify section
            if kind is None and self._state == "applied":
                if self._late():  # the timer must not win the race: a commit now would confirm nothing
                    self._state = "undone"
                    late = self._fail(f"The change on {name} failed: the verify lines took too long, and the device's "
                                      f"own timer of {self._minutes} minute(s) takes the change back by itself. "
                                      "It was not confirmed.", False, "not confirmed", "runs")
                    self._leave(empty=True, ending=late)
                    raise late
                raised = ""  # the session raised while the confirming `commit` was sent (DESIGN.md 90.44 A1.3)
                try:
                    ok = "commit complete" in self._step("confirm", "commit")
                except Exception as e:
                    ok, raised = False, _words(e)
                except BaseException as e:  # DESIGN.md 90.44 A2.6; the `finally` below leaves, as today
                    self._tell(self._fail(
                        f"The change on {name} was sent, but the program was stopped at the confirming `commit` "
                        f"({type(e).__name__}). The device may have made the commit, or it takes the change back by "
                        f"itself within {self._minutes} minute(s). Check the device.", False, "in doubt", "unsure"),
                        type(e).__name__)
                    raise
                ending = None if ok else self._fail(
                    f"The change on {name} may be confirmed: the session failed while the confirming `commit` was sent "
                    f"({raised}). The device may have made the commit, or it takes the change back by itself within "
                    f"{self._minutes} minute(s). Check the device." if raised else
                    f"The change on {name} could not be confirmed. The device takes it back by "
                    f"itself within {self._minutes} minute(s).", False, "in doubt" if raised else "not confirmed",
                    "unsure" if raised else "runs")
                if ending is None:  # J1: made and confirmed, before the leave a stop may cut (DESIGN.md 90.44 B7a)
                    self._end_as("done", "confirmed")
                try:
                    self._leave(empty=False, ending=ending)
                except BaseException as cut:  # _leave raises a stop only; J1 prints nothing (B7a row J1s)
                    if ending is None:
                        self._result._set(why=f"The change on {name} was made and confirmed. The program was stopped "
                                              f"({type(cut).__name__}) while Bogolang left configuration mode.")
                        self._stopped_by(type(cut).__name__)
                    raise
                if ending is not None:
                    self._state = "undone"
                    raise ending
                self._state = "done"
            elif self._state == "applied":  # stopped from outside, Ctrl+C for one
                stop = "" if kind is None or issubclass(kind, Exception) else kind.__name__
                self._stopped_by(stop)
                self._tell(self._undo(f"the program was stopped ({kind.__name__ if kind else ''})"), stop)
        finally:
            if self._inside:
                self._leave(empty=True)
            if self._owned and self._session is not None:
                self._session.close()

    def _undo(self, why: str, timer: bool = True) -> ChangeError:  # timer: for the signature of _Change
        """Step 7, after the commit: send the rollback lines, then `commit`, which also stops the timer."""
        name = self._device.name
        self._state = "undone"
        self._began = True
        sentence = (f" The device's own timer is set: it goes back to its configuration of before the change "
                    f"within {self._minutes} minute(s).")
        committing = False  # the rollback's `commit` is being sent (DESIGN.md 90.44 A1.4, A2.8)

        def ends(message: str, rolled_back: bool = False, tm: str = "runs") -> ChangeError:
            if tm == "unsure":  # whether the rollback's commit was made is not known (J7b, J8b)
                self._result._set(_maybe=True)
            return self._fail(message, rolled_back, "rolled back" if rolled_back else "not rolled back", tm)

        try:
            for line in self._lines["rollback"]:
                self._step("rollback", line)
                if self._refused():  # DESIGN.md 90.42 point 10: lines before it may be in the draft
                    self._fill("rollback", "the line before was refused")
                    error = ends(f"The change on {name} failed: {why}. THE ROLLBACK WAS NOT COMMITTED (the "
                                 f"device refused the rollback line `{line.strip()}`): Bogolang emptied the draft "
                                 f"and committed nothing.{sentence}")
                    self._leave(empty=True, ending=error)
                    return error
            committing = True
            answer = self._step("rollback", "commit")
            committing = False
            if "commit complete" not in answer:
                raise RuntimeError("the device did not complete the commit")
        except Exception as e:
            if not committing:
                self._fill("rollback", "the session failed")
            error = ends(
                f"The change on {name} failed: {why}. THE ROLLBACK MAY NOT HAVE GONE IN (the session failed while its "
                f"`commit` was sent ({e})): the device may have made that commit, or its own timer takes the change back "
                f"within {self._minutes} minute(s). Check the device now." if committing else
                f"The change on {name} failed: {why}. THE ROLLBACK COULD NOT BE SENT ({e}).{sentence}",
                tm="unsure" if committing else "runs")
            self._leave(empty=True, ending=error)
            return error
        except BaseException as e:  # a stop during the rollback (DESIGN.md 90.44 A2.7, A2.8); the `finally` leaves
            if e is not self._told:  # a stop while an ending left has its sentence already (A2.9)
                stop = type(e).__name__
                if not committing:
                    self._fill("rollback", "the program was stopped")
                self._tell(ends(
                    f"The change on {name} failed: {why}. THE ROLLBACK MAY NOT HAVE GONE IN (the program was stopped "
                    f"while its `commit` was sent, {stop}): the device may have made that commit, or its own timer "
                    f"takes the change back within {self._minutes} minute(s). Check the device now." if committing else
                    f"The change on {name} failed: {why}. THE ROLLBACK WAS STOPPED ({stop}) before its commit: "
                    f"Bogolang empties the draft and commits nothing.{sentence}", tm="unsure" if committing else "runs"),
                    stop)
            raise
        self._rolled = True  # its commit was made: the rollback lines went in (DESIGN.md 90.44 B6)
        error = ends(f"The change on {name} failed: {why}. The rollback lines were sent.", True, "confirmed")
        self._leave(empty=False, ending=error)
        return error


class _Result:
    """The first item of `change on ... as NAME` (DESIGN.md 90.44 B2.4): a new Change bound to NAME before
    the device expression is read. Its __exit__ acts only when no change object was attached to it (the
    device expression or __bogo_change__ raised: row A1), and never swallows an error."""

    def __init__(self) -> None:
        self._r = Change()

    def __enter__(self) -> Change:
        return self._r

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        r = self._r
        if kind is None or r._attached:
            return None
        if issubclass(kind, Exception):
            why = _words(exc) if exc is not None else kind.__name__
        else:
            on = "" if r.device is None else f" on {r.name}"
            why = f"The change{on} was not made: the program was stopped ({kind.__name__}) before it could start."
            r._set(stopped=kind.__name__)
        r._set(state="not made", timer="none", why=why)
        return None


def __bogo_result__() -> _Result:
    return _Result()


def __bogo_change__(target: Device | Session, revert_after: Duration | None = None,
                    result: Change | None = None) -> _Change:
    d = target if isinstance(target, Device) else target.device
    return (_JunosChange(target, revert_after, result) if d.platform == "junos" else
            _Change(target, revert_after, result))
