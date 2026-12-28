"""The tests added by the code review of step 5c2 (DESIGN.md 91.22, subsection 20): what no other file held.

The false device and the helpers of `test_junos_stop_5c2.py`, the false Cisco device of `test_change_result_independent.py`
and the NETCONF lab of `test_netconf_change_independent.py`, on 127.0.0.1 and ::1. No real wait."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
import test_change_result_independent as R
import test_junos_rollback_5b as T
from test_junos_rollback_5b import A, CC, LOST, lab  # noqa: F401
from test_junos_stop_5c2 import (CUT, EMPTIED, EX, HELD, KI, NOT_MADE, SM19, WAYS, Dev, at, clocks, cut, dev,  # noqa: F401
                                 end_in, ended, env, following, host, looked, nclab, said, sm7, until)

from bogolang import change

Say = pytest.CaptureFixture[str]
Patch = pytest.MonkeyPatch


# --- a stop while the row of a line is made: the stop goes on, never an error of the list of rows ------------

@pytest.mark.parametrize("verify", [False, True])
@pytest.mark.parametrize("line", ["commit confirmed", "commit"])
def test_a_stop_while_the_row_of_a_commit_is_made(dev: Dev, monkeypatch: Patch, capsys: Say, line: str,  # noqa: F811
                                                  verify: bool) -> None:
    real, armed = change._Sent.line, [True]

    def row(self: Any) -> Any:
        if armed[0] and (self.text == "commit" if line == "commit" else self.text.startswith(line)):
            armed[0] = False
            raise KI
        return real(self)
    monkeypatch.setattr(change._Sent, "line", row)
    got = e, r = cut(dev, monkeypatch, verify=verify)
    err = capsys.readouterr().err
    assert not armed[0] and type(e) is KI and r.stopped == "KeyboardInterrupt"
    assert (r.state, r.timer) == T.IN_DOUBT and "commit nothing on this device until " in r.why
    assert err.count("The change on") == 1 and r.why in err
    if line != "commit":  # its row is mended by the ending, so it is in the result
        assert [x.state for x in got[1].lines if x.text.startswith(line)] == ["failed"]
    following(dev, r)


# --- an ordinary error of the close, behind a stop that came at the end of the block --------------------------

@pytest.mark.parametrize("ip", ["192.0.2.1", "2001:db8::1"])
@pytest.mark.parametrize("verify", [False, True])
def test_an_error_of_the_close_hides_no_stop(dev: Dev, monkeypatch: Patch, capsys: Say, verify: bool,  # noqa: F811
                                             ip: str) -> None:
    dev.ending = OSError("closed badly")
    e, r = cut(dev, monkeypatch, at("_hands_off"), plan={CC: [(0, LOST)]}, verify=verify, ip=ip)
    err = capsys.readouterr().err
    assert type(e) is OSError and (r.state, r.timer, r.stopped) == (*T.IN_DOUBT, "KeyboardInterrupt")
    assert until(r.why) == SM19 and err.count("The change on") == 1 and r.why in err
    following(dev, r, ip)


@pytest.mark.parametrize("ip", ["192.0.2.1", "2001:db8::1"])
def test_an_error_of_the_end_hides_no_stop_of_the_block(dev: Dev, monkeypatch: Patch, capsys: Say, ip: str) -> None:  # noqa: F811
    """The block was stopped, then its end raised an ordinary error before any ending was set."""
    e, r = cut(dev, monkeypatch, at("_undo", stop=OSError), plan={T.V: [(0, KI())]}, ip=ip)
    err = capsys.readouterr().err
    assert type(e) is OSError and (r.state, r.timer, r.stopped) == (*T.IN_DOUBT, "KeyboardInterrupt")
    assert until(r.why) == SM19 and err.count("The change on") == 1 and r.why in err
    following(dev, r, ip)


# --- "the draft was emptied" after a stop, when the device did not take `rollback 0` -------------------------

LINE_LOST = "The change on edge1 was not made: the session failed (lost). Nothing was applied"


@pytest.mark.parametrize("opened, ip", WAYS)
@pytest.mark.parametrize("taken", [False, True])
def test_a_stop_before_leave_and_a_draft_that_stays(dev: Dev, monkeypatch: Patch, capsys: Say, opened: bool,  # noqa: F811
                                                    ip: str, taken: bool) -> None:
    plan = {A: [(0, LOST)], **({} if taken else {"rollback 0": [(0, LOST)], EX: [(0, None), (0, LOST)]})}
    e, r = cut(dev, monkeypatch, at("_again"), plan=plan, opened=opened, ip=ip)
    err = capsys.readouterr().err
    assert type(e) is KI and (r.state, r.timer) == NOT_MADE
    assert r.why == LINE_LOST + (EMPTIED if taken else f".{HELD}")
    assert err.count("The change on") == 1 and r.why in err and dev.lines[-2:] == ["rollback 0", EX]


@pytest.mark.parametrize("taken", [False, True])
def test_a_stop_in_rollback_0_and_a_draft_that_stays(dev: Dev, monkeypatch: Patch, capsys: Say,  # noqa: F811
                                                     taken: bool) -> None:
    """Whether the draft was emptied is not known when the line is written: the line and `why` say so, both."""
    plan = {A: [(0, LOST)], "rollback 0": [(0, KI()), (0, None if taken else LOST)]}
    e, r = cut(dev, monkeypatch, plan=plan, opened=True)
    assert type(e) is KI and dev.lines[-3:] == ["rollback 0", "rollback 0", EX]
    assert r.why == (f"{LINE_LOST}.{HELD} The program was stopped (KeyboardInterrupt) while Bogolang left configuration "
                     "mode.")
    assert capsys.readouterr().err == f"{r.why}\n"


@pytest.mark.parametrize("ip", ["192.0.2.1", "2001:db8::1"])
def test_a_stop_just_behind_leave_and_a_draft_that_stays(dev: Dev, monkeypatch: Patch, capsys: Say, ip: str) -> None:  # noqa: F811
    e, r = cut(dev, monkeypatch, at("_left_now"), plan={A: [(0, LOST)], "rollback 0": [(0, LOST)]}, ip=ip)
    err = capsys.readouterr().err
    assert type(e) is KI and (r.state, r.timer) == NOT_MADE and r.why == f"{LINE_LOST}.{HELD}"
    assert err.count("The change on") == 1 and r.why in err


def test_the_words_of_an_error_are_never_changed(dev: Dev, monkeypatch: Patch) -> None:  # noqa: F811
    """Only Bogolang's own sentence goes, not the same words in what the session said."""
    lost = OSError("lost: the draft was emptied.")
    e, r = cut(dev, monkeypatch, plan={A: [(0, lost)], "rollback 0": [(0, LOST)]})
    assert str(e) == r.why == ("The change on edge1 was not made: the session failed (lost: the draft was emptied.). "
                               f"Nothing was applied.{HELD}")


# --- a stop while the counts of an ending are made: the ending is whole all the same --------------------------

def cut_counts(mp: Patch) -> list[int]:
    """A stop in the first count that an ending makes."""
    real, hits = change._Change._sync, [0]

    def sync(self: Any) -> None:
        if sys._getframe(1).f_code.co_name == "_end_as" and not hits[0]:
            hits[0] = 1
            raise KI
        real(self)
    mp.setattr(change._Change, "_sync", sync)
    return hits


@pytest.mark.parametrize("cid", [c.id for c in R.IOS_CASES if c.state in ("rolled back", "done", "not rolled back")
                                 and not c.dry and not c.replay and c.ends in ("change", "none")][:12])
def test_a_stop_in_the_counts_on_ios(tmp_path: Path, monkeypatch: Patch, cid: str) -> None:
    case = R.BY_ID[cid]
    before = R.play(case, tmp_path)
    hits = cut_counts(monkeypatch)
    after = R.play(case, tmp_path)
    a, b = (R.result_of(x.cms[0]) for x in (before, after))
    assert hits[0] and type(after.error) is KI
    assert (b.state, b.timer, b.rolled_back, b.done) == (a.state, a.timer, a.rolled_back, a.done)
    assert b.why.startswith(a.why.split(".")[0])


@pytest.mark.parametrize("name", ["SM5", "SM11", "UNDONE"])
def test_a_stop_in_the_counts_on_junos(dev: Dev, monkeypatch: Patch, capsys: Say, name: str) -> None:  # noqa: F811
    from test_junos_stop_5c2 import ENDINGS
    hits = cut_counts(monkeypatch)
    got = ended(dev, monkeypatch, name)
    *_, ending, why, _lines = ENDINGS[name]
    assert hits[0]
    said(dev, got, capsys, why, ending)


def test_a_stop_in_the_counts_over_netconf(nclab: Any, monkeypatch: Patch) -> None:  # noqa: F811
    hits = cut_counts(monkeypatch)
    end, _ = end_in(nclab, "K5")
    assert hits[0] and type(end.error) is KI and (end.res.state, end.res.timer) == ("not confirmed", "runs")
    assert CUT not in end.err and end.err.count("The change on") == 1


def test_a_stop_behind_the_second_look_over_netconf(nclab: Any, monkeypatch: Patch) -> None:  # noqa: F811
    """The line of SM23 is the one of 91.23: the configuration was locked."""
    real, armed = change._NetconfChange._fill, [True]

    def fill(self: Any, *a: Any) -> None:
        if self._looked and armed[0]:
            armed[0] = False
            raise KI
        real(self, *a)
    monkeypatch.setattr(change._NetconfChange, "_fill", fill)
    end, _ = end_in(nclab, "K16")
    assert not armed[0] and type(end.error) is KI and (end.res.state, end.res.timer) == NOT_MADE
    assert end.res.why.endswith("UTC+01:00. The configuration was locked. No line of the change was sent. The program was "
                                "stopped (KeyboardInterrupt) while Bogolang ended the change.")
    assert end.err.count("The change on") == 1


# --- the two entries: between them the session is out of configuration mode (20.3) --------------------------

@pytest.mark.parametrize("opened, ip", WAYS)
def test_a_stop_between_the_two_entries_sends_no_line(dev: Dev, monkeypatch: Patch, capsys: Say, opened: bool,  # noqa: F811
                                                      ip: str) -> None:
    def mark(self: Any, name: str, value: object) -> None:
        if name == "_began_apply" and value:
            raise KI
        object.__setattr__(self, name, value)

    with monkeypatch.context() as m:
        m.setattr(change._JunosChange, "__setattr__", mark, raising=False)
        got = cut(dev, m, opened=opened, ip=ip)
    said(dev, got, capsys, "The change on edge1 was not made: the program was stopped (KeyboardInterrupt). Nothing was "
         "applied.", NOT_MADE, opened=opened, ip=ip, lines=["configure", T.CMP, EX])


# --- the second look: its note alone begins the ending (5b-37) ----------------------------------------------

@pytest.mark.parametrize("ip", ["192.0.2.1", "2001:db8::1"])
def test_a_stop_just_behind_the_note_of_the_second_look(dev: Dev, monkeypatch: Patch, capsys: Say, ip: str) -> None:  # noqa: F811
    def mark(self: Any, name: str, value: object) -> None:
        object.__setattr__(self, name, value)
        if name == "_looked" and value:
            raise KI

    looked(dev, ip)
    with monkeypatch.context() as m:
        m.setattr(change._JunosChange, "__setattr__", mark, raising=False)
        e, r = cut(dev, m, ip=ip)
    assert type(e) is KI and (r.state, r.timer, r.stopped) == (*NOT_MADE, "KeyboardInterrupt")
    assert r.why == (f"{sm7(ip)} The program was stopped (KeyboardInterrupt) while Bogolang "
                     "ended the change.")
    assert capsys.readouterr().err.count("The change on") == 1 and dev.lines[-1] == EX and "rollback 0" not in dev.lines


# --- an error of the program in a block with no verify section, before the draft part (21-d) ------------------

@pytest.mark.parametrize("error", [ValueError("bad"), KI()])
def test_the_program_ends_the_block_before_the_draft(dev: Dev, capsys: Say, error: BaseException) -> None:  # noqa: F811
    result = change.Change()
    with pytest.raises(type(error)):
        with change.__bogo_change__(T.EDGE, T.MIN, result) as c:
            c.section("apply")
            c.line(A)
            raise error
    assert (result.state, result.timer) == NOT_MADE and "before anything was sent" in result.why
    assert result.stopped == ("" if isinstance(error, ValueError) else "KeyboardInterrupt")
    assert (dev.opened, dev.lines) == (0, []) and "The change on" not in capsys.readouterr().err


# --- only `commit complete` is a taken commit -----------------------------------------------------------------

@pytest.mark.parametrize("answer, ending", [("error: commit failed", T.NOT_CONFIRMED), ("commit", T.IN_DOUBT)])
def test_the_word_commit_alone_confirms_nothing(dev: Dev, monkeypatch: Patch, answer: str,  # noqa: F811
                                                ending: tuple[str, str]) -> None:
    e, r = cut(dev, monkeypatch, plan={"commit": [(0, answer)]})
    assert isinstance(e, change.ChangeError) and (r.state, r.timer) == ending
    following(dev, r)
