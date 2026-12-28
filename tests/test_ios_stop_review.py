"""Tests added by the code review of the step of DESIGN.md 91.25 (a stop while a change on the IOS family ends): one for
the fault it found, and those for the planted faults that no other file caught. False devices only, no socket. The run and
its false device are those of tests/test_ios_stop.py."""
from __future__ import annotations

import dis
import linecache
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import CodeType
from typing import Any

import pytest
import test_change_result_independent as res
from test_ios_stop import (APPLY, CONFIRM, ENTRY5, FALSE_LINE, KI, MAY, NO_TIMER, OPEN, OWN5, PACKAGE, RB, STOPPED, T0, T5,
                           WORDS, Run)

from bogolang import change, device

MON = sys.monitoring
SE = "SystemExit"


@dataclass
class At(Run):
    """Stops at lines of the package known by their text: each of `stops` at the first line that holds it, one after the
    other. The first is a Ctrl+C, those after it a SystemExit, unless `kinds` says so."""

    stops: tuple[str, ...] = ()
    kinds: tuple[type[BaseException], ...] = (KeyboardInterrupt, SystemExit, SystemExit)
    met: list[str] = field(default_factory=list)

    def go(self, tmp: Path) -> At:
        self.k2 = 1  # the way of two stops: nothing takes the watch away when a stop is raised
        super().go(tmp)
        assert self.met == list(self.stops), (self.met, self.where)
        return self

    def _line(self, frame: Any) -> None:
        if not self.armed or not frame.f_code.co_filename.startswith(PACKAGE) or len(self.met) == len(self.stops):
            return
        text = linecache.getline(frame.f_code.co_filename, frame.f_lineno)
        if self.stops[len(self.met)] in text:
            self.met.append(self.stops[len(self.met)])
            self.where, self.at = text.strip(), len(self.bench.kit.arrived)
            raise self.kinds[len(self.met) - 1]()


# --- the fault: a sentence written twice ------------------------------------------------------------------

def _places(code: CodeType) -> set[int]:
    """Where Python itself can take a Ctrl+C in this function: right after a call, and at a jump back."""
    got, called = set(), False
    for i in dis.get_instructions(code):
        if called or i.opname.startswith("JUMP_BACKWARD"):
            got.add(i.offset)
        called = i.opname.startswith("CALL") and i.opname != "CALL_INTRINSIC_1"
    return got


@pytest.mark.parametrize("revert", [T0, T5], ids=["T0", "T5"])
def test_a_real_key_press_never_writes_the_sentence_twice(revert: Any, tmp_path: Path) -> None:
    """A Ctrl+C is taken right after the call of `print`, in the middle of a line. No stop at a line can show it."""
    code, places = change._Change._tell.__code__, _places(change._Change._tell.__code__)
    k = 0
    while True:
        k += 1
        seen = 0

        def step(ran: CodeType, offset: int, k: int = k) -> None:
            nonlocal seen
            if ran is code and offset in places:
                seen += 1
                if seen == k:
                    raise KeyboardInterrupt

        MON.use_tool_id(3, "review")
        MON.register_callback(3, MON.events.INSTRUCTION, step)
        MON.set_local_events(3, code, MON.events.INSTRUCTION)
        try:
            run = Run(revert=revert, error=lambda: ValueError("x")).go(tmp_path)
        finally:
            MON.set_local_events(3, code, 0)
            MON.register_callback(3, MON.events.INSTRUCTION, None)
            MON.free_tool_id(3)
        if seen < k:
            break
        assert type(run.raised) is KeyboardInterrupt
        assert run.err == run.result.why + "\n" and run.result.stopped == KI, (k, run.err)
        assert run.result.state == "rolled back"
    assert k > 3  # some places were tried


# --- the planted faults no other file caught ----------------------------------------------------------------

def test_the_first_stop_is_named_when_a_second_one_cuts_its_note(tmp_path: Path) -> None:
    """IF28: `stopped` is written in two places. Between the note of the first stop and its name, a second one comes."""
    run = At(after=("out", 1), stops=("self._way_out(kind, exc)", "self._stopped_by(type(e).__name__)")).go(tmp_path)
    assert run.result.stopped == KI and run.result.state != "applied", run.result


def test_a_refusal_before_the_confirm_is_doubt_as_soon_as_it_is_noted(tmp_path: Path) -> None:
    """IF45: the refusal is noted, the device's word on the confirm is not judged yet: never `rolled back` (IM13)."""
    run = At(revert=T5, checks=res.FALSE, setup=(res.before(CONFIRM, 1, WORDS),), after=(CONFIRM, 1),
             stops=("prompts = [",)).go(tmp_path)
    run.is_("not rolled back", "unsure",
            f"{FALSE_LINE} THE ROLLBACK MAY NOT HAVE GONE IN (the device printed a refusal before `configure confirm` that "
            f"cannot be tied to one line ({WORDS}); 3 of 3 rollback lines had been sent when it was seen). The program was "
            f"stopped at `configure confirm` ({KI}): the device may have taken the confirmation, or it may go back to its "
            "configuration of before the change within 5 minute(s). Check the device now.")
    assert run.later == [] and not run.result.rolled_back


@pytest.mark.parametrize(("key", "cost", "where"), [
    ("description new", 400, "all 2 apply lines went in"), (ENTRY5, 290, "0 of 2 apply lines had been sent")],
    ids=["the last line", "the entry"])
@pytest.mark.parametrize("place", ["elif not self._mark", "raise _RanOut"])
def test_the_time_is_out_as_soon_as_it_is_noted(key: str, cost: int, where: str, place: str, tmp_path: Path) -> None:
    """IF54 and IF69: the clock said that the timer is over, and the stop comes before the error of it is made. The words
    are those of the time that is over, and nothing is sent."""
    run = At(revert=T5, setup=(res.cost(key, 1, cost),), stops=(place,)).go(tmp_path)
    run.is_("not confirmed", "runs",
            f"The change on R1 failed: the device's own timer of 5 minute(s) ran out before the change was confirmed, after "
            f"{where}. The device goes back to its configuration of before the change by itself. No rollback line was sent. "
            "Check the device now.")
    assert run.later == []


@pytest.mark.parametrize("revert", [T0, T5], ids=["T0", "T5"])
def test_all_lines_in_and_their_end_not_good_is_a_whole_rollback_at_once(revert: Any, tmp_path: Path) -> None:
    """IF72: the lines went in and their `end` failed. A stop just after that is judged gives the ending of no stop."""
    kw: dict[str, Any] = dict(revert=revert, checks=res.FALSE, setup=(res.boom("end", 2, lambda: ConnectionError("gone")),))
    alone = Run(**kw).go(tmp_path).result
    assert alone.state == "rolled back"
    run = At(**kw, after=("end", 2), stops=('if self._left.startswith("`end` after them failed"):',)).go(tmp_path)
    run.is_("rolled back", alone.timer, alone.why)
    assert run.later == []


BEFORE_IT = "return self._undo(why)"  # the line that starts the rollback after a stop


@pytest.mark.parametrize("revert", [T0, T5], ids=["T0", "T5"])
def test_two_key_presses_send_no_rollback(revert: Any, tmp_path: Path) -> None:
    """R16: two stops of one kind are two stops. The other files give a SystemExit as the second one."""
    run = At(revert=revert, after=("description new", 1), stops=("prompts = [", BEFORE_IT),
             kinds=(KeyboardInterrupt, KeyboardInterrupt)).go(tmp_path)
    run.is_("not rolled back", "runs" if revert else "none",
            f"{STOPPED}. THE ROLLBACK WAS NOT SENT (a second stop, {KI}, came before it started).{OWN5 if revert else NO_TIMER}")
    assert run.later == [] and not any(x in RB for x in run.lines)


def test_a_stop_of_the_program_itself_is_the_first_one(tmp_path: Path) -> None:
    """R18: the first stop falls in the lines of the program, so the change meets it only on the way out. A second one comes
    before it is noted: they are two, in their order."""
    run = At(error=KeyboardInterrupt, after=("end", 1), stops=("self._cut(exc)",), kinds=(SystemExit,)).go(tmp_path)
    run.is_("not rolled back", "none",
            f"{STOPPED}. THE ROLLBACK WAS NOT SENT (a second stop, {SE}, came before it started).{NO_TIMER}")
    assert run.later == [] and type(run.raised) is SystemExit


def _in_verify(show: Any) -> bool:
    raise KeyboardInterrupt


@pytest.mark.parametrize(("kw", "kinds"), [
    # R19: in a `verify` line, then while its row is made
    (dict(checks=_in_verify, after=("end", 1), stops=('judged("not read", type(e).__name__)',)),
     (SystemExit,)),
    # R20: between two apply lines, then as the change looks at what was sent
    (dict(after=(APPLY[0], 1), stops=("self._through = i + 1", "if self._fate is not None:")),
     (KeyboardInterrupt, SystemExit))], ids=["verify", "between two lines"])
def test_a_stop_is_noted_before_anything_else_is_done(kw: dict[str, Any], kinds: Any, tmp_path: Path) -> None:
    """R19, R20: a second stop just after the first one is a second stop, and no rollback line goes (IS-6)."""
    run = At(kinds=kinds, **kw).go(tmp_path)
    run.is_("not rolled back", "none",
            f"{STOPPED}. THE ROLLBACK WAS NOT SENT (a second stop, {SE}, came before it started).{NO_TIMER}")
    assert run.later == []


def test_a_rollback_line_not_given_yet_is_counted_as_not_sent(tmp_path: Path) -> None:
    """H1: the stop comes just before the next rollback line is given, in a rollback that went on after a refused line."""
    run = At(checks=res.FALSE, after=("no vlan 31", 1), setup=(res.refuse("no vlan 30", WORDS),),
             stops=('kind, words = self._one("rollback", line, inside=True)',)).go(tmp_path)
    run.is_("not rolled back", "none",
            f"{FALSE_LINE} THE ROLLBACK WAS STOPPED ({KI}): 1 of 3 rollback lines went in; the device refused 1, "
            f"`no vlan 30` ({WORDS}); 1 was not sent.{NO_TIMER}{MAY}")
    assert (run.result.rollback_went, run.result.rollback_refused, run.result.rollback_not_sent) == (1, 1, 1)


def test_no_end_goes_when_a_line_already_left_configuration_mode(tmp_path: Path) -> None:
    """H15: the apply lines left configuration mode, and the stop comes then. The rollback opens it, with no `end` before."""
    run = At(apply=[APPLY[0], "exit", "exit", "vlan 5"], after=("exit", 2),
             stops=('return line, self._out, i, "left"',)).go(tmp_path)
    run.is_("rolled back", "none", f"{STOPPED}. The rollback lines were sent.")
    assert run.later == ["configure terminal", *RB, "end"]


def test_an_entry_refused_by_its_prompt_may_leave_the_open_session_inside(tmp_path: Path) -> None:
    """H19: the program's own session, an entry whose prompt shows a place inside configuration mode, then a stop."""
    run = At(own=False, setup=(res.prompt("configure terminal", 1, "R1(config-if)#"),), after=("configure terminal", 1),
             stops=("if refused and refused[2] < 0:",)).go(tmp_path)
    assert run.result.state == "not made" and run.result.timer == "none"
    assert run.result.why.endswith(OPEN)
    assert run.later == []


def test_the_line_in_flight_has_the_row_of_a_line_that_was_sent(tmp_path: Path) -> None:
    """H22, H23: the answer was read, and the stop comes before its row is begun. A line that went is never `not sent`. An
    `exit` of Bogolang in flight is no line of the program: the line after it was not sent."""
    answered = ("n, got = len(self._sent), None",)
    run = At(after=("description new", 1), stops=answered).go(tmp_path)
    assert [x.state for x in run.result.lines if x.section == "apply"] == ["taken", "failed"]
    back = [APPLY[0], " no description new", "no vlan 30", "no vlan 31"]
    run = At(checks=res.FALSE, rollback=back, setup=(res.refuse("no description new", WORDS),), after=("exit", 1),
             stops=answered).go(tmp_path)
    assert run.lines[-1] == "exit"
    assert [x.state for x in run.result.lines if x.section == "rollback"] == ["taken", "refused", "not sent", "not sent"]


def test_the_time_is_out_after_the_wait_for_a_prompt(tmp_path: Path) -> None:
    """H27: the session waited for its prompt before it wrote the line. The clock is read again, and the stop comes there."""
    def waits(b: Any, mp: pytest.MonkeyPatch) -> None:
        res.clocked(b, mp)
        kit = b.kit
        line_of = kit.config_line

        def config_line(line: str) -> str:
            if line.strip() == "description new":
                kit.clock[0] += 400
                kit.handed = False
                kit.ready()  # what the live session does after such a wait, before it writes (90.37 point 4)
            return str(line_of(line))
        kit.config_line = config_line

    run = At(revert=T5, setup=(waits,), stops=("raise _RanOut",)).go(tmp_path)
    run.is_("not confirmed", "runs",
            "The change on R1 failed: the device's own timer of 5 minute(s) ran out before the change was confirmed, after 1 "
            "of 2 apply lines had been sent. The device goes back to its configuration of before the change by itself. No "
            "rollback line was sent. Check the device now.")
    assert run.later == [] and "description new" not in run.lines


@pytest.mark.parametrize("stopped", [False, True], ids=["no stop", "a stop"])
def test_a_close_that_fails_is_not_tried_again(stopped: bool, tmp_path: Path) -> None:
    """C3: an error of the close goes to the caller, after one close."""
    closes = []

    def fails(b: Any, mp: pytest.MonkeyPatch) -> None:
        def close() -> None:
            closes.append(1)
            raise OSError("gone")
        b.kit.close = close

    error = {"error": KeyboardInterrupt} if stopped else {}
    run = Run(setup=(fails,), **error).go(tmp_path)
    assert type(run.raised) is OSError and len(closes) == 1
    assert (run.result.state, run.result.stopped) == (("rolled back", KI) if stopped else ("done", ""))


def test_a_stop_after_the_confirmation_of_the_rollback_is_no_doubt(tmp_path: Path) -> None:
    """H31: the device took it, and this was judged. No timer runs any more."""
    run = At(revert=T5, checks=res.FALSE, after=(CONFIRM, 1), stops=('tm = "confirmed"',)).go(tmp_path)
    run.is_("rolled back", "confirmed", f"{FALSE_LINE} The rollback lines were sent.")
    assert run.later == []


def test_the_error_of_another_change_is_said_when_the_close_is_stopped(tmp_path: Path) -> None:
    """C6: the block held an error of another change, and the stop takes its place on the way out."""
    other = change.ChangeError("The change on R2 failed: x.", "R2", False)

    def raises() -> BaseException:
        return other
    run = Run(setup=(res.close_stops,), error=raises).go(tmp_path)
    assert type(run.raised) is KeyboardInterrupt
    assert run.err.count("The change on R2 failed: x.\n") == 1


def test_the_session_is_closed_when_the_sentence_cannot_be_written(tmp_path: Path) -> None:
    """C9: standard error is gone. The error goes to the caller, and the session is closed."""
    def no_words(b: Any, mp: pytest.MonkeyPatch) -> None:
        def broken(*a: Any, **k: Any) -> None:
            raise OSError("no standard error")
        mp.setattr(change, "print", broken, raising=False)

    run = Run(setup=(no_words,), error=KeyboardInterrupt).go(tmp_path)
    assert type(run.raised) is OSError and run.closed
    assert (run.result.state, run.result.stopped) == ("rolled back", KI)


def test_the_open_session_is_spoken_of_once(tmp_path: Path) -> None:
    """S7: the ending of a stop is judged, and one more stop comes before its sentence is written."""
    run = At(own=False, after=("configure terminal", 1), stops=("self._entered = True", "self._tell(error, stop)")).go(tmp_path)
    assert run.result.why.count(OPEN) == 1 and run.result.why.endswith(OPEN)
    assert run.err.count(OPEN) == 1 and run.later == []


def test_the_time_is_out_in_a_read_of_the_verify_part(tmp_path: Path) -> None:
    """S14: the words name the verify part, also when the stop comes before the error of the clock is made."""
    benches: list[Any] = []

    def clocked(b: Any, mp: pytest.MonkeyPatch) -> None:
        res.clocked(b, mp)
        benches.append(b)

    def look(show: Any) -> bool:
        benches[0].kit.clock[0] += 400
        return bool(show("show version"))

    run = At(revert=T5, setup=(clocked,), checks=look, stops=("raise _RanOut",)).go(tmp_path)
    run.is_("not confirmed", "runs",
            "The change on R1 failed: the device's own timer of 5 minute(s) ran out before the change was confirmed, after "
            "all 2 apply lines went in, while the verify part was running. The device goes back to its configuration of "
            "before the change by itself. No rollback line was sent. Check the device now.")
    assert run.later == []


def test_two_stops_after_a_change_that_was_made_leave_their_words(tmp_path: Path) -> None:
    """S21: the change is made, a stop comes, and one more before it is dealt with."""
    run = At(after=("end", 1), stops=("self._close(exc)", "r, name, stop = self._result")).go(tmp_path)
    assert (run.result.state, run.result.stopped, run.err) == ("done", KI, "")
    assert run.result.why == (f"The change on R1 was made. The program was stopped ({KI}) while Bogolang ended the change.")
    assert run.closed and run.later == []


@pytest.mark.parametrize("place", ["device._RECORD.append(self._row)", "self._rows.append(self._row)", "self._last = s",
                                   "self._keep(s)", "self._kept.append(s)", "self._put(s)", "s.at = len(lines)",
                                   "lines.append(line)", "self._add(s)", "r, line = self._result"])
@pytest.mark.parametrize("line", ["description new", "no vlan 31"])
def test_a_stop_inside_the_making_of_a_row_leaves_one_row(line: str, place: str, tmp_path: Path) -> None:
    """L2, L3, L4, L8: a line that was answered has one row in the run record and one in the result, and is counted once."""
    run = At(checks=res.FALSE, after=(line, 1), stops=(place,)).go(tmp_path)
    r, texts = run.result, [*APPLY, *RB]
    assert [x.text for x in r.lines if x.section in ("apply", "rollback") and x.text in texts] == texts
    assert [x for x, _ in run.record if x.startswith(("[apply]", "[rollback]"))] == [
        f"[{'apply' if x in APPLY else 'rollback'}] {x}" for x in texts]
    states = [x.state for x in r.lines if x.section == "rollback"]
    assert (r.rollback_went, r.rollback_refused, r.rollback_not_sent) == tuple(
        states.count(x) for x in ("taken", "refused", "not sent"))
    assert [x.strip() for x in r.applied] == [x.strip() for x in APPLY]


class _Goes_On(At):
    """The program catches the first stop, which came in its verify line, and goes on to the end of the block."""

    def _body(self, c: Any) -> None:
        try:
            super()._body(c)
        except KeyboardInterrupt:
            self.armed = True


def test_the_guard_of_the_name_keeps_the_stop_that_was_noted(tmp_path: Path) -> None:
    """E4: the first stop is noted by the change, the second passes it by on its first line (IS-21 e, IS-27)."""
    run = _Goes_On(named=True, checks=_in_verify, after=("out", 1), stops=("try:  # a stop on this line passes by",),
                   kinds=(SystemExit,)).go(tmp_path)
    assert (run.result.state, run.result.stopped) == ("in doubt", KI)
    assert f"the program was stopped ({KI}) as the change ended" in run.err


def test_the_guard_of_the_name_when_nothing_was_sent(tmp_path: Path) -> None:
    """E9: with no `verify` the change starts on its way out. A stop on the first line of it passes the change by."""
    run = At(named=True, verify=False, after=("out", 1), stops=("try:  # a stop on this line passes by",)).go(tmp_path)
    run.is_("not made", "none", f"The change on R1 was not made: the program was stopped ({KI}) before anything was sent.", "")
    assert run.lines == [] and run.result.stopped == KI


def test_of_three_stops_the_last_one_is_named(tmp_path: Path) -> None:
    """R15: the caller sees the last stop, and the sentence names that one beside the first."""
    run = At(after=("description new", 1), stops=("prompts = [", BEFORE_IT, "self._began = True  # its lines are marked"),
             kinds=(KeyboardInterrupt, KeyboardInterrupt, SystemExit)).go(tmp_path)
    run.is_("not rolled back", "none",
            f"{STOPPED}. THE ROLLBACK WAS NOT SENT (a second stop, {SE}, came before it started).{NO_TIMER}")
    assert run.later == [] and type(run.raised) is SystemExit
