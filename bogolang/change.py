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

import math
import os
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import TracebackType

from . import clock, device, platforms
from .device import Device, Output, Session
from .net import IP, MAC, IfAddr, Intf, Net, VlanSet
from .secret import Secret
from .units import Duration

__all__ = ["ChangeError", "__bogo_change__"]

# what may be put in device text with {..}. A Secret is not in the list, so the checker refuses it.
Insertable = str | int | IP | Net | IfAddr | MAC | Intf | VlanSet


class ChangeError(RuntimeError):
    """A change did not go through. rolled_back says whether the rollback lines were sent."""

    def __init__(self, message: str, device: str, rolled_back: bool) -> None:
        super().__init__(message)
        self.device = device
        self.rolled_back = rolled_back


def _say(error: ChangeError) -> None:
    """A stop from outside goes on as it is, so nobody raises this error: its sentence, which says
    whether the rollback went in, is written on the error output instead (DESIGN.md 74.2)."""
    print(error, file=sys.stderr)


class _Change:
    def __init__(self, target: Device | Session, revert_after: Duration | None) -> None:
        self._owned = isinstance(target, Device)  # a session opened here is closed here
        self._target = target
        self._device = target if isinstance(target, Device) else target.device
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

    # --- what the rewritten block calls ---------------------------------------------------

    def __enter__(self) -> _Change:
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

    def check(self, test: Callable[[Callable[[str], Output]], bool], text: str) -> None:
        if self._state != "applied":
            return  # a dry run, or the change is already undone
        try:
            ok = bool(test(self._show))
        except Exception as e:
            raise self._undo(f"the verify line `{text}` could not be read ({type(e).__name__}: {e})") from None
        if not ok:
            raise self._undo(f"the verify line `{text}` is false")

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        try:
            if kind is None and self._state == "new":
                self._start()  # a block with no verify section
            if kind is None and self._state == "applied":
                if self._minutes:
                    self._send("confirm", "configure confirm")
                self._state = "done"
            elif self._state == "applied":  # stopped from outside, Ctrl+C for one: do not leave it half done
                _say(self._undo(f"the program was stopped ({kind.__name__ if kind else ''})"))
        finally:
            if self._owned and self._session is not None:
                self._session.close()

    # --- the steps --------------------------------------------------------------------------

    def _show(self, command: str) -> Output:
        assert self._session is not None
        return self._session.show(command)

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
            self._state = "dry"
            return
        if not self._lines["apply"] or not self._lines["rollback"]:
            raise ChangeError(f"The change on {name} has no apply lines or no rollback lines. Nothing was sent.",
                              name, False)
        self._session = device.ssh(self._target) if isinstance(self._target, Device) else self._target
        self._backup()
        self._state = "applied"  # from here on, a failure is followed by the rollback
        try:
            self._config("apply", self._lines["apply"],
                         f"configure terminal revert timer {self._minutes}" if self._minutes else "")
        except Exception as e:
            raise self._undo(f"the device did not take the apply lines ({e})") from None
        except BaseException as e:  # Ctrl+C while the lines go out: undo, then let the stop go on
            _say(self._undo(f"the program was stopped ({type(e).__name__})"))
            raise

    def _timer_lines(self) -> tuple[list[str], list[str], list[str]]:
        """What the run sends for the device's timer: before the apply lines, after them, and to confirm."""
        if not self._minutes:
            return [], [], []
        return [f"configure terminal revert timer {self._minutes}"], [], ["configure confirm"]

    def _backup(self) -> None:
        """Step 2. The running configuration, kept in a file beside the program."""
        assert self._session is not None
        text = self._session.run(platforms.command(self._device, "config") or "show running-config").text
        if os.environ.get("BOGO_REPLAY"):
            return  # a replay changes nothing, so there is nothing to keep
        folder = Path(sys.argv[0]).resolve().parent / "backups"
        folder.mkdir(exist_ok=True)
        stamp = clock.now_utc().strftime("%Y%m%dT%H%M%SZ")
        (folder / f"{self._device.name}_{stamp}.cfg").write_text(text, encoding="utf-8")

    def _config(self, phase: str, lines: list[str], enter: str) -> None:
        """Send configuration lines. Each one is a line of the run record."""
        assert self._session is not None
        start, t0 = clock.now_utc(), time.monotonic()
        error = ""
        try:
            self._session._t.config(lines, enter)  # raises when the device does not take a line
        except Exception as e:
            error = str(e) or type(e).__name__
        seconds = time.monotonic() - t0
        for text in ([enter] if enter else []) + lines:
            device._RECORD.append(device.RecordEntry(self._device.name, f"[{phase}] {text}", start, seconds,
                                                     not error, error))
        if error:
            raise RuntimeError(error)

    def _send(self, phase: str, command: str) -> None:
        assert self._session is not None
        start, t0 = clock.now_utc(), time.monotonic()
        error = ""
        try:
            self._session._t.send(command)
        except Exception as e:
            error = str(e) or type(e).__name__
        device._RECORD.append(device.RecordEntry(self._device.name, f"[{phase}] {command}", start,
                                                 time.monotonic() - t0, not error, error))
        if error:
            raise RuntimeError(error)

    def _undo(self, why: str) -> ChangeError:
        """Step 7. Send the rollback lines. Returns the error for the caller to raise."""
        name = self._device.name
        self._state = "undone"
        try:
            self._config("rollback", self._lines["rollback"], "")
        except Exception as e:
            timer = (f" The device's own timer was set: it goes back to its configuration of before the change "
                     f"within {self._minutes} minute(s)." if self._minutes else
                     " No timer was set on the device: check it by hand now.")
            return ChangeError(f"The change on {name} failed: {why}. THE ROLLBACK COULD NOT BE SENT ({e}).{timer}",
                               name, False)
        note = ""
        if self._minutes:
            try:
                self._send("confirm", "configure confirm")  # stop the timer: the rollback is already in
            except Exception:
                note = (f" The device's timer could not be stopped: within {self._minutes} minute(s) it loads "
                        "its configuration of before the change, which is the same state.")
        return ChangeError(f"The change on {name} failed: {why}. The rollback lines were sent.{note}", name, True)


# --- Junos (DESIGN.md 30.6) -------------------------------------------------------------------

_JUNOS_APPLY = ("set", "delete", "activate", "deactivate", "rename", "insert", "copy", "annotate")
_JUNOS_REFUSED = device._JUNOS_REFUSED  # one list of the device's words for a line it did not take
# what the device prints around an answer in configuration mode, and while a confirmed commit waits
_JUNOS_NOISE = re.compile(r"\[edit[^\]]*\]|# commit confirmed will be rolled back in \d+ minutes?"
                          r"|\{(master|backup|linecard|primary|secondary)(:[^}]*)?\}|[\w.@:-]+[>#]")
_JUNOS_GUARD = 30  # seconds: closer than this to the device's timer, a change is not confirmed


def _junos_clean(text: str) -> str:
    lines = [x for x in text.replace("\r", "").split("\n") if not _JUNOS_NOISE.fullmatch(x.strip())]
    return "\n".join(lines).strip("\n")


class _JunosChange(_Change):
    """Junos applies a draft as one piece. Lines go into the draft, `commit confirmed` applies it with
    the device's own timer behind it, and a second `commit` confirms. A line the device refuses, or a
    draft that fails `commit check`, costs nothing: the draft is emptied and nothing was applied."""

    def __init__(self, target: Device | Session, revert_after: Duration | None) -> None:
        super().__init__(target, revert_after)
        self._minutes = self._minutes or 10  # every change on Junos has the timer behind it
        self._committed = 0.0  # time.monotonic() of the confirmed commit; 0 before it
        self._sending = ""  # the commit line while its answer is awaited: it may be made (DESIGN.md 75.1)
        self._inside = False  # in configuration mode

    def _timer_lines(self) -> tuple[list[str], list[str], list[str]]:
        """Every change on Junos has the timer: 10 minutes when no revert_after is given."""
        return [], [f'commit confirmed {self._minutes} comment "bogolang <UTC time>"'], ["commit"]

    def _step(self, phase: str, command: str) -> str:
        """Send one line, write it to the run record, and give the device's answer without its noise."""
        assert self._session is not None
        start, t0 = clock.now_utc(), time.monotonic()
        error, text = "", ""
        try:
            text = _junos_clean(self._session._t.step(command))
        except Exception as e:
            error = str(e) or type(e).__name__
        device._RECORD.append(device.RecordEntry(self._device.name, f"[{phase}] {command}", start,
                                                 time.monotonic() - t0, not error, error))
        if error:
            raise RuntimeError(error)
        return text

    def _show(self, command: str) -> Output:
        c = command.strip()
        c = c if c.lower().startswith("show ") else f"show {c}"
        device._check(c, "junos")  # a verify line reads, and nothing else
        return Output(self._step("verify", f"run {c}"), c, self._device)

    def _refuse(self, title: str, line: str) -> ChangeError:
        name = self._device.name
        return ChangeError(f"The change on {name} has a {title} line Junos must not be sent: `{line}`. A line starts "
                           f"with {', '.join(_JUNOS_APPLY)}" + (", or is `rollback N`" if title == "rollback" else "")
                           + ", is written with its full path, and holds no |. Nothing was sent.", name, False)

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

    def _leave(self, empty: bool) -> None:
        """Out of configuration mode, the draft emptied first when asked. Never raises."""
        for command in (["rollback 0"] if empty else []) + ["exit configuration-mode"]:
            try:
                self._step("leave", command)
            except Exception:
                pass
        self._inside = False

    def _nothing(self, why: str) -> ChangeError:
        if device._RECORD and device._RECORD[-1].device == self._device.name and device._RECORD[-1].ok:
            # the line went out, and the device said no: the run record must not call it a success
            device._RECORD[-1].ok, device._RECORD[-1].error = False, why
        self._leave(empty=True)
        self._state = "undone"
        name = self._device.name
        return ChangeError(f"The change on {name} was not made: {why}. Nothing was applied: the draft was emptied.",
                           name, False)

    def _lost(self, why: str, what: str = "the session failed") -> ChangeError:
        """The session failed, or the program was stopped, while `commit confirmed` was sent. The commit
        may have been made: only the device's timer is sure (DESIGN.md 75.1)."""
        name, command = self._device.name, f"[commit] {self._sending}"
        last = device._RECORD[-1] if device._RECORD else None
        if last is not None and last.device == name and last.command == command:
            last.ok, last.error = False, last.error or why
        else:  # a stop from outside leaves no line of its own
            device._RECORD.append(device.RecordEntry(name, command, clock.now_utc(), 0.0, False, why))
        self._sending = ""
        self._state = "undone"
        self._leave(empty=True)  # never raises: a second failure does not hide the sentence
        return ChangeError(f"The change on {name} is not confirmed: {what} while the commit was sent "
                           f"({why}). The device may have made the commit. It was not confirmed, so the device "
                           f"takes it back by itself within {self._minutes} minute(s). Check the device.",
                           name, False)

    def _start(self) -> None:
        name = self._device.name
        dry = os.environ.get("BOGO_DRY") == "1"
        if dry or (self._lines["apply"] and self._lines["rollback"]):
            self._check_lines()  # before anything is sent, and in a dry run too
        if dry or not self._lines["apply"] or not self._lines["rollback"]:
            return super()._start()  # the dry run, and the error of an empty section, are the same everywhere
        self._session = device.ssh(self._target) if isinstance(self._target, Device) else self._target
        self._backup()
        try:
            self._draft()
        except ChangeError:
            raise
        except Exception as e:
            if self._sending:
                raise self._lost(str(e) or type(e).__name__) from None
            raise (self._undo(f"the session failed ({e})") if self._committed else self._nothing(f"the session failed ({e})")) from None
        except BaseException as e:  # Ctrl+C while the lines go out
            if self._sending:
                _say(self._lost(type(e).__name__, "the program was stopped"))
            elif self._committed:
                _say(self._undo(f"the program was stopped ({type(e).__name__})"))
            else:
                _say(self._nothing(f"the program was stopped ({type(e).__name__})"))
            raise

    def _opened(self, answer: str) -> None:
        """The device must have let us into configuration mode: a login without the right, or a
        configuration locked by somebody else, answers with an error and leaves us outside."""
        m = _JUNOS_REFUSED.search(answer)
        if m:
            self._state = "undone"
            line = next((x.strip() for x in answer.splitlines() if _JUNOS_REFUSED.search(x)), m.group(0))
            raise ChangeError(f"The change on {self._device.name} was not made: the device did not open its "
                              f"configuration ({line}). Nothing was sent.", self._device.name, False)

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
            raise ChangeError(f"The change on {self._device.name} was not made: the device already holds changes "
                              "that were not committed. They are somebody else's work and were left as they are. "
                              "Nothing was sent.", self._device.name, False)
        self._opened(self._step("enter", "configure exclusive"))
        self._inside = True
        for line in self._lines["apply"]:
            answer = self._step("apply", line)
            if _JUNOS_REFUSED.search(answer):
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

    def _late(self) -> bool:
        return time.monotonic() - self._committed > self._minutes * 60 - _JUNOS_GUARD

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        name = self._device.name
        try:
            if kind is None and self._state == "new":
                self._start()  # a block with no verify section
            if kind is None and self._state == "applied":
                if self._late():  # the timer must not win the race: a commit now would confirm nothing
                    self._state = "undone"
                    self._leave(empty=True)
                    raise ChangeError(f"The change on {name} failed: the verify lines took too long, and the device's "
                                      f"own timer of {self._minutes} minute(s) takes the change back by itself. "
                                      "It was not confirmed.", name, False)
                try:
                    ok = "commit complete" in self._step("confirm", "commit")
                except Exception:
                    ok = False
                self._leave(empty=False)
                if not ok:
                    self._state = "undone"
                    raise ChangeError(f"The change on {name} could not be confirmed. The device takes it back by "
                                      f"itself within {self._minutes} minute(s).", name, False)
                self._state = "done"
            elif self._state == "applied":  # stopped from outside, Ctrl+C for one
                _say(self._undo(f"the program was stopped ({kind.__name__ if kind else ''})"))
        finally:
            if self._inside:
                self._leave(empty=True)
            if self._owned and self._session is not None:
                self._session.close()

    def _undo(self, why: str) -> ChangeError:
        """Step 7, after the commit: send the rollback lines, then `commit`, which also stops the timer."""
        name = self._device.name
        self._state = "undone"
        timer = (f" The device's own timer is set: it goes back to its configuration of before the change "
                 f"within {self._minutes} minute(s).")
        try:
            for line in self._lines["rollback"]:
                if _JUNOS_REFUSED.search(self._step("rollback", line)):
                    raise RuntimeError(f"the device refused `{line}`")
            if "commit complete" not in self._step("rollback", "commit"):
                raise RuntimeError("the device did not complete the commit")
        except Exception as e:
            self._leave(empty=True)
            return ChangeError(f"The change on {name} failed: {why}. THE ROLLBACK COULD NOT BE SENT ({e}).{timer}",
                               name, False)
        self._leave(empty=False)
        return ChangeError(f"The change on {name} failed: {why}. The rollback lines were sent.", name, True)


def __bogo_change__(target: Device | Session, revert_after: Duration | None = None) -> _Change:
    d = target if isinstance(target, Device) else target.device
    return _JunosChange(target, revert_after) if d.platform == "junos" else _Change(target, revert_after)
