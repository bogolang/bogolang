"""Piece 2c-1 of 0.3.0 (DESIGN.md 90.44, part A): what a change says and records. Independent tests.

Written from the contract (90.44 A1 to A8, with 90.25 to 90.43 for the words that do not change)
before the code of 2c-1, by a worker that did not read the code of the change. Nothing here
connects anywhere: the fakes of tests/test_change_record_independent.py (`Box`) and of
tests/test_junos_change_independent.py (the Junos `Lab`) are imported, not edited; where a fake
lacks a switch, it is subclassed here.

Where the contract gives one outcome, the test asserts it word for word. Where it leaves a choice,
the test takes the most literal reading and says so in a comment marked AMBIGUOUS.

Line numbers of the Box (as in the other file): 1 the entry, 2 to 4 the apply lines, 5 `end`, 6 the
rollback's entry, 7 to 9 the rollback lines, 10 its `end`, 11 its `configure confirm`.
"""
from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import test_change_record_independent as rec  # the fakes of 2a, not edited
import test_junos_change_independent as jx  # the Junos fakes, not edited

from bogolang import device, flow
from bogolang.change import ChangeError, _forget_all
from bogolang.device import Device, Session
from bogolang.net import IP
from bogolang.units import Duration

INVALID = rec.INVALID
APPLY, ROLLBACK = rec.APPLY, rec.ROLLBACK
FALSE = rec.FALSE
VERIFY = rec.VERIFY  # "The change on R1 failed: the verify line `the test` is false."
ENTRY5 = "configure terminal revert timer 5"
MIN5 = Duration(5, "min")
EDGE = jx.EDGE  # edge1, Junos, the timer of 10 minutes when no revert_after is given
JVERIFY = "The change on edge1 failed: the verify line `false line` is false."
LEFT = " The program was stopped (KeyboardInterrupt) while Bogolang left configuration mode."


def flat(text: str) -> str:
    return " ".join(text.split())


# --- the fakes -----------------------------------------------------------------------------------

class JLab(jx.Lab):
    """The Junos Lab, with a stop on the n-th time a step is sent, and a backup read that can be
    refused, fail or be stopped."""

    def __init__(self) -> None:
        super().__init__()
        self.stop_at: tuple[str, int] | None = None
        self.stop = KeyboardInterrupt()
        self.seen: dict[str, int] = {}
        self.backup: str | BaseException = jx.CFG
        self.backup_handed = True

    def answer(self, cmd: str) -> str:
        self.seen[cmd] = self.seen.get(cmd, 0) + 1
        if self.stop_at == (cmd, self.seen[cmd]):
            raise self.stop
        return str(super().answer(cmd))

    def ssh(self, d: Device, via: Device | None = None) -> Session:
        self.opened += 1
        return Session(d, JTransport(self))  # type: ignore[arg-type]


class JTransport(jx.FakeTransport):
    def send(self, command: str, change: bool = False) -> str:
        self.lab.log.append(("send", command))
        if command == "show configuration":
            lab: JLab = self.lab  # type: ignore[assignment]
            self.wrote, self.handed = command, lab.backup_handed
            if isinstance(lab.backup, BaseException):
                raise lab.backup
            return lab.backup
        return self.lab.shows.get(command, "")


class AnyRead(dict):  # type: ignore[type-arg]
    """The shows of a Box that answer every read with one text (the backup command of a platform
    need not be known to the test)."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text

    def get(self, key: Any, default: Any = None) -> Any:
        return self.text


class Shop:
    """One Box per Cisco device name, and one Junos lab."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.box = rec.Box()
        self.boxes: dict[str, rec.Box] = {"R1": self.box}
        self.j = JLab()

    def ssh(self, d: Device, via: Device | None = None) -> Session:
        if d.platform == "junos":
            return self.j.ssh(d)
        box = self.boxes.setdefault(d.name, rec.Box(d.name))
        box.name, box.platform = d.name, d.platform
        return Session(d, box)  # type: ignore[arg-type]

    def backups(self) -> list[Path]:
        folder = self.tmp / "backups"
        return list(folder.glob("*")) if folder.exists() else []


@pytest.fixture
def shop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Shop:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-18T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("a real connection was attempted")

    monkeypatch.setattr(device, "_Live", no_live)
    monkeypatch.setattr(device, "_login", no_live)
    s = Shop(tmp_path)
    monkeypatch.setattr(device, "ssh", s.ssh)
    return s


def fail_at(box: rec.Box, at: Callable[[str, int], bool], error: BaseException, handed: bool = True) -> None:
    """The session raises `error` at the line or read `at` names; handed false: before it was handed over."""
    def fail(line: str, n: int) -> BaseException | None:
        if at(line, n):
            if not handed:
                box.handed = False
            return error
        return None

    box.fail = fail


def rows3(section: str = "") -> list[tuple[str, bool, str]]:
    return [r[:3] for r in rec.rows(section)]


def jrows() -> list[tuple[str, bool, str]]:
    return [(e.command, e.ok, e.error) for e in device.record()]


# =============================================================================================
# A1.1, C3c: `configure confirm` handed over, then the session raised (not a time-out)
# =============================================================================================

C3C = ("The change on R1 was sent, but the session failed at `configure confirm` (the session is closed). The device "
       "may have taken the confirmation, or it may go back to its configuration of before the change within 5 "
       "minute(s). Check the device now.")


def test_a1_1_c3c_confirm_handed_then_the_session_raised_says_it_may_be_taken(shop: Shop) -> None:
    fail_at(shop.box, lambda line, n: line == "configure confirm", OSError("the session is closed"))
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=MIN5)
    assert str(e.value) == C3C
    assert e.value.rolled_back is False
    assert shop.box.sent == [ENTRY5, *APPLY, "end", "configure confirm"]  # no rollback line
    assert ("[confirm] configure confirm", False, "the session is closed") in rows3()


def test_a1_guard_c3a_a_refused_confirm_keeps_its_words(shop: Shop) -> None:
    shop.box.refuse["configure confirm"] = INVALID
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=MIN5)
    assert str(e.value) == (f"The change on R1 was not confirmed: the device refused `configure confirm` ({INVALID}). "
                            "The device's own timer is set: it goes back to its configuration of before the change "
                            "within 5 minute(s).")
    assert e.value.rolled_back is False


def test_a1_guard_c3b_a_confirm_never_handed_over_keeps_its_words(shop: Shop) -> None:
    # AMBIGUOUS: the contract names C3b "never handed over" without its WHY for a plain session error;
    # the words are those of 90.40 ("could not be sent (WHY)") with WHY the error's words.
    fail_at(shop.box, lambda line, n: line == "configure confirm", ConnectionError("lost"), handed=False)
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=MIN5)
    assert str(e.value) == ("The change on R1 was not confirmed: `configure confirm` could not be sent (lost). The "
                            "device's own timer is set: it goes back to its configuration of before the change within 5 "
                            "minute(s).")
    assert e.value.rolled_back is False


def test_a1_guard_c4_a_time_out_at_the_confirm_keeps_its_words(shop: Shop) -> None:
    fail_at(shop.box, lambda line, n: line == "configure confirm", TimeoutError(rec.CONFIRM_LATE))
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=MIN5)
    assert str(e.value) == ("The change on R1 was sent, but `configure confirm` got no answer within 120 seconds. The "
                            "device may have taken the confirmation, or it may go back to its configuration of before "
                            "the change within 5 minute(s). Check the device now.")


def test_a1_guard_c5_unknown_words_after_a_handed_confirm_keep_their_words(shop: Shop) -> None:
    shop.box.say["configure confirm"] = rec.UNKNOWN
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=MIN5)
    assert str(e.value) == (f"The change on R1 was sent, but the device answered `configure confirm` with words "
                            f"Bogolang does not know ({rec.UNKNOWN}). The device may have taken the confirmation, or it "
                            "may go back to its configuration of before the change within 5 minute(s). Check the "
                            "device now.")


def test_a1_guard_c6_a_stop_at_a_handed_confirm_keeps_its_words(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    fail_at(shop.box, lambda line, n: line == "configure confirm", KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        rec.run(rec.dev(), revert=MIN5)
    err = capsys.readouterr().err
    assert ("The change on R1 was sent, but the program was stopped at `configure confirm` (KeyboardInterrupt). The "
            "device may have taken the confirmation, or it may go back to its configuration of before the change "
            "within 5 minute(s). Check the device now.") in err
    assert "the session failed at `configure confirm`" not in err


def test_a1_guard_c7_a_stop_before_the_confirm_was_handed_keeps_its_words(shop: Shop,
                                                                         capsys: pytest.CaptureFixture[str]) -> None:
    fail_at(shop.box, lambda line, n: line == "configure confirm", KeyboardInterrupt(), handed=False)
    with pytest.raises(KeyboardInterrupt):
        rec.run(rec.dev(), revert=MIN5)
    assert ("The change on R1 was not confirmed: `configure confirm` could not be sent (the program was stopped before "
            "it was written, KeyboardInterrupt). The device's own timer is set: it goes back to its configuration of "
            "before the change within 5 minute(s).") in capsys.readouterr().err


# =============================================================================================
# A1.2, R5b: the rollback's `configure confirm` handed over, then the session raised
# =============================================================================================

def test_a1_2_r5b_the_rollback_confirm_handed_then_the_session_raised(shop: Shop) -> None:
    fail_at(shop.box, lambda line, n: line == "configure confirm", OSError("the session is closed"))
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=MIN5, test=FALSE)
    assert str(e.value) == (f"{VERIFY} The rollback lines were sent. The session failed at `configure confirm` (the "
                            "session is closed): the device may have taken the confirmation, or within 5 minute(s) it "
                            "loads its configuration of before the change, which is the same state.")
    assert e.value.rolled_back is True
    assert ("[confirm] configure confirm", False, "the session is closed") in rows3()


R5A = (f"{VERIFY} The rollback lines were sent. The device's timer could not be stopped: within 5 minute(s) it loads "
       "its configuration of before the change, which is the same state.")


def test_a1_guard_r5a_the_rollback_confirm_refused_keeps_its_words(shop: Shop) -> None:
    shop.box.refuse["configure confirm"] = INVALID
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=MIN5, test=FALSE)
    # the words of 90.35 point 7 (DESIGN.md line 15258)
    assert str(e.value) == R5A
    assert e.value.rolled_back is True


def test_a1_guard_r5a_the_rollback_confirm_never_handed_keeps_its_words(shop: Shop) -> None:
    # AMBIGUOUS: the whole sentence of R5a "never handed over" with a session error is not written in
    # the contract; its timer part is (90.35 point 7). Only that part is asserted.
    fail_at(shop.box, lambda line, n: line == "configure confirm", ConnectionError("lost"), handed=False)
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=MIN5, test=FALSE)
    msg = str(e.value)
    assert msg.startswith(f"{VERIFY} The rollback lines were sent.")
    assert "The device's timer could not be stopped: within 5 minute(s) it loads its configuration" in msg
    assert "may have taken" not in msg and "The session failed at" not in msg


def test_a1_guard_r6_a_time_out_at_the_rollback_confirm_keeps_its_words(shop: Shop) -> None:
    fail_at(shop.box, lambda line, n: line == "configure confirm", TimeoutError(rec.CONFIRM_LATE))
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=MIN5, test=FALSE)
    assert str(e.value) == (f"{VERIFY} The rollback lines were sent. `configure confirm` got no answer within 120 "
                            "seconds: the device's timer may still run. If it does, within 5 minute(s) it loads its "
                            "configuration of before the change, which is the same state.")


def test_a1_guard_r7_unknown_words_at_the_rollback_confirm_keep_their_words(shop: Shop) -> None:
    shop.box.say["configure confirm"] = rec.UNKNOWN
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=MIN5, test=FALSE)
    assert str(e.value) == (f"{VERIFY} The rollback lines were sent. The device answered `configure confirm` with "
                            f"words Bogolang does not know ({rec.UNKNOWN}): the device's timer may still run. If it "
                            "does, within 5 minute(s) it loads its configuration of before the change, which is the "
                            "same state.")


def test_a1_guard_r8_a_stop_at_the_handed_rollback_confirm_keeps_its_words(
        shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    fail_at(shop.box, lambda line, n: line == "configure confirm", KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        rec.run(rec.dev(), revert=MIN5, test=FALSE)
    assert (f"{VERIFY} The rollback lines were sent. The program was stopped at `configure confirm` "
            "(KeyboardInterrupt): the device may have taken the confirmation, or within 5 minute(s) it loads its "
            "configuration of before the change, which is the same state.") in capsys.readouterr().err


def test_a1_guard_r9_a_stop_before_the_rollback_confirm_was_handed_keeps_its_words(
        shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    fail_at(shop.box, lambda line, n: line == "configure confirm", KeyboardInterrupt(), handed=False)
    with pytest.raises(KeyboardInterrupt):
        rec.run(rec.dev(), revert=MIN5, test=FALSE)
    assert (f"{VERIFY} The rollback lines were sent. `configure confirm` could not be sent (the program was stopped "
            "before it was written, KeyboardInterrupt). The device's timer could not be stopped: within 5 minute(s) it "
            "loads its configuration of before the change, which is the same state.") in capsys.readouterr().err


# =============================================================================================
# A1.5: an apply line after which the session raised
# =============================================================================================

LATE = "the device did not give its prompt back within 120 seconds after `description new`"


@pytest.mark.parametrize("error, why", [(ConnectionError("session closed by the device"), "session closed by the device"),
                                        (TimeoutError(LATE), LATE)], ids=["lost", "time-out"])
def test_a1_5_an_apply_line_handed_then_the_session_raised_may_or_may_not_be_taken(
        shop: Shop, error: BaseException, why: str) -> None:
    fail_at(shop.box, lambda line, n: n == 3, error)
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev())
    assert str(e.value) == (f"The change on R1 failed: the session failed at the apply line `description new` ({why}): "
                            "the device may or may not have taken it. 1 of 3 apply lines went in before it. The "
                            "rollback lines were sent.")
    assert e.value.rolled_back is True
    assert ("[apply]  description new", False, why) in rows3("apply")


def test_a1_5_an_apply_line_never_handed_over_could_not_be_sent(shop: Shop) -> None:
    fail_at(shop.box, lambda line, n: n == 3, ConnectionError("lost"), handed=False)
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev())
    assert str(e.value) == ("The change on R1 failed: the apply line `description new` could not be sent (lost). 1 of 3 "
                            "apply lines went in before it. The rollback lines were sent.")
    assert e.value.rolled_back is True


def test_a1_guard_a_refused_apply_line_keeps_its_words(shop: Shop) -> None:
    shop.box.refuse["no shutdown"] = INVALID
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev())
    assert str(e.value) == (f"The change on R1 failed: the device refused the apply line `no shutdown` ({INVALID}). "
                            "2 of 3 apply lines went in before it. The rollback lines were sent.")
    assert e.value.rolled_back is True


def test_a1_guard_a_stop_at_an_apply_line_keeps_its_words(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    fail_at(shop.box, lambda line, n: n == 3, KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        rec.run(rec.dev())
    err = capsys.readouterr().err
    assert "The change on R1 failed: the program was stopped (KeyboardInterrupt). The rollback lines were sent." in err
    assert "the session failed at the apply line" not in err and "could not be sent" not in err


# =============================================================================================
# A1.6: the entry with `revert_after` refused by its prompt (B1b), and its guards B1a, B1c, B2
# =============================================================================================

def b1b(words: str) -> str:
    return (f"The change on R1 failed: the device refused `{ENTRY5}` ({words}). No apply line and no rollback line was "
            "sent. The device may have set its own timer: it would go back to its configuration of before the change "
            "within 5 minute(s), which is the same. Check the device now: whether it still stands in configuration "
            "mode, and whether a timer is pending (`show archive config rollback timer`).")


@pytest.mark.parametrize("prompt, why", [
    ("R1#", "the prompt after it is R1#, not a prompt of configuration mode"),
    ("", "no prompt came after it"),
    ("R1(config-if)#", rec.INSIDE)])
def test_a1_6_b1b_the_timer_entry_refused_by_its_prompt_may_have_set_the_timer(shop: Shop, prompt: str, why: str) -> None:
    shop.box.prompt_for = lambda line, n: prompt if n == 1 else None
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=MIN5)
    assert str(e.value) == b1b(why)
    assert e.value.rolled_back is False
    assert shop.box.sent == [ENTRY5]


def test_a1_6_b1b_with_the_words_of_a_warning_before_the_wrong_prompt(shop: Shop) -> None:
    shop.box.say[ENTRY5] = "% something no page names"
    shop.box.prompt_for = lambda line, n: "R1#" if n == 1 else None
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=MIN5)
    assert str(e.value) == b1b("% something no page names / the prompt after it is R1#, not a prompt of configuration "
                               "mode")
    assert shop.box.sent == [ENTRY5]


@pytest.mark.parametrize("revert, enter", [(None, "configure terminal"), (MIN5, ENTRY5)])
def test_a1_guard_b1a_an_entry_refused_by_a_mark_keeps_nothing_was_changed(shop: Shop, revert: Duration | None,
                                                                            enter: str) -> None:
    shop.box.refuse[enter] = INVALID
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=revert)
    assert str(e.value) == (f"The change on R1 failed: the device refused `{enter}` ({INVALID}). "
                            "Nothing was changed: no apply line and no rollback line was sent.")


def test_a1_guard_b1c_an_entry_without_timer_refused_by_its_prompt_keeps_nothing_was_changed(shop: Shop) -> None:
    shop.box.prompt_for = lambda line, n: "R1#" if n == 1 else None
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev())
    assert str(e.value) == ("The change on R1 failed: the device refused `configure terminal` (the prompt after it is "
                            "R1#, not a prompt of configuration mode). Nothing was changed: no apply line and no "
                            "rollback line was sent.")


@pytest.mark.parametrize("revert", [None, MIN5])
def test_a1_guard_b2_the_entry_handed_then_the_session_raised_keeps_its_words(shop: Shop,
                                                                              revert: Duration | None) -> None:
    fail_at(shop.box, lambda line, n: n == 1, ConnectionError("closed"))
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), revert=revert)
    enter = ENTRY5 if revert else "configure terminal"
    want = f"The change on R1 failed: the session failed at `{enter}` (closed). {rec.NO_ROLLBACK}"
    if revert:
        want += (" The device may have set its own timer: it would go back to its configuration of before the change "
                 "within 5 minute(s), which is the same.")
    assert str(e.value) == want
    assert "apply line" not in str(e.value).replace("No apply line was sent", "")


# =============================================================================================
# A1.3, J4c and A1.4, J7b: Junos, the session raised while a `commit` was sent
# =============================================================================================

LOST = "session closed by the device"


def test_a1_3_j4c_junos_session_raised_at_the_confirming_commit_may_be_confirmed(shop: Shop) -> None:
    shop.j.queue["commit"] = [ConnectionError(LOST)]
    with pytest.raises(ChangeError) as e:
        jx._change(EDGE, [jx.NTP_OK])
    assert jx.until(str(e.value)) == ("The change on edge1 may be confirmed: the session failed while the confirming "
                                      f"`commit` was sent ({LOST}). The device may have made the commit. {jx.TIMER4}")
    assert e.value.rolled_back is False
    got = [r for r in jrows() if r[0] == "[confirm] commit"]
    assert len(got) == 1 and got[0][1] is False


def test_a1_guard_j4b_junos_confirming_commit_not_complete_keeps_its_words(shop: Shop) -> None:
    shop.j.queue["commit"] = ["error: commit failed: (missing mandatory statements)"]
    with pytest.raises(ChangeError) as e:
        jx._change(EDGE, [jx.NTP_OK])
    msg = str(e.value)
    assert "could not be confirmed" in msg.lower() and "10 minute" in msg
    assert "may be confirmed" not in msg and "session failed" not in msg


def test_a1_guard_j4a_junos_verify_too_long_keeps_its_words(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    now = jx._fake_clock(monkeypatch)
    with pytest.raises(ChangeError) as e:
        jx._change(EDGE, [jx._slow(now, 31)], revert=Duration(1, "min"))
    assert "by the clock of this computer, the device's own timer of 1 minute(s) is over or near its end" in str(e.value)
    assert "may be confirmed" not in str(e.value)


def test_a1_4_j7b_junos_session_raised_at_the_rollback_commit_may_not_have_gone_in(shop: Shop) -> None:
    shop.j.queue["commit"] = [ConnectionError(LOST)]  # with a false verify, the first `commit` is the rollback's
    with pytest.raises(ChangeError) as e:
        jx._change(EDGE, [jx.FALSE])
    assert jx.until(str(e.value)) == (f"{JVERIFY} THE ROLLBACK MAY NOT HAVE GONE IN (the session failed while its "
                                      f"`commit` was sent ({LOST})). The device may have made that commit. "
                                      f"{jx.TIMER4_NOW}")
    assert e.value.rolled_back is False


@pytest.mark.parametrize("where, bad", [("rollback 1", ConnectionError(LOST)),
                                        ("commit", "error: commit failed: (missing statements)")])
def test_a1_guard_j7a_junos_rollback_could_not_be_sent_keeps_its_words(shop: Shop, where: str, bad: Any) -> None:
    shop.j.queue[where] = [bad]
    with pytest.raises(ChangeError) as e:
        jx._change(EDGE, [jx.FALSE])
    assert "THE ROLLBACK COULD NOT BE SENT" in str(e.value)
    assert "MAY NOT HAVE GONE IN" not in str(e.value)


def test_a1_guard_j6_junos_a_refused_rollback_line_keeps_its_words(shop: Shop) -> None:
    shop.j.queue["rollback 1"] = ["\nsyntax error."]
    with pytest.raises(ChangeError) as e:
        jx._change(EDGE, [jx.FALSE])
    assert jx.until(str(e.value)) == (f"{JVERIFY} THE ROLLBACK WAS NOT COMMITTED (the device refused the rollback line "
                                      f"`rollback 1`): Bogolang emptied the draft and committed nothing. {jx.TIMER3}")


def test_a1_guard_j3_junos_session_lost_at_commit_confirmed_keeps_its_words(shop: Shop) -> None:
    shop.j.prefix["commit confirmed"] = ConnectionError(LOST)
    with pytest.raises(ChangeError) as e:
        jx._change(EDGE, [jx.NTP_OK])
    msg = flat(str(e.value))
    assert msg.startswith(f"The change on edge1 is not confirmed: the session failed while the commit was sent ({LOST})"
                          ". The device may have made the commit. If it did, its own timer of 10 minute(s) takes the "
                          "change back by itself. The change may still be active until then: commit nothing on this "
                          "device until "), msg
    assert msg.endswith("Check the device.")


# =============================================================================================
# A2.6 to A2.8: Junos endings that had no sentence
# =============================================================================================

def test_a2_6_junos_a_stop_at_the_confirming_commit_is_said(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    shop.j.queue["commit"] = [shop.j.stop]
    with pytest.raises(KeyboardInterrupt) as e:
        jx._change(EDGE, [jx.NTP_OK])
    assert e.value is shop.j.stop
    err = capsys.readouterr().err
    want = ("The change on edge1 was sent, but the program was stopped at the confirming `commit` (KeyboardInterrupt). "
            f"The device may have made the commit. {jx.TIMER4}")
    assert jx.until(flat(err)).count(want) == 1, err
    assert jx._steps(shop.j)[-1] == "exit configuration-mode"  # the finally of today still leaves


def test_a2_7_junos_a_stop_at_a_rollback_line_is_said(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    shop.j.queue["rollback 1"] = [shop.j.stop]
    with pytest.raises(KeyboardInterrupt) as e:
        jx._change(EDGE, [jx.FALSE])
    assert e.value is shop.j.stop
    err = capsys.readouterr().err
    want = (f"{JVERIFY} THE ROLLBACK WAS STOPPED (KeyboardInterrupt) before its commit: Bogolang empties the draft and "
            f"commits nothing. {jx.TIMER3}")
    assert jx.until(flat(err)).count(want) == 1, err
    steps = jx._steps(shop.j)
    assert "commit" not in steps[steps.index("rollback 1"):]


def test_a2_8_junos_a_stop_at_the_rollback_commit_is_said(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    shop.j.queue["commit"] = [shop.j.stop]
    with pytest.raises(KeyboardInterrupt) as e:
        jx._change(EDGE, [jx.FALSE])
    assert e.value is shop.j.stop
    err = capsys.readouterr().err
    want = (f"{JVERIFY} THE ROLLBACK MAY NOT HAVE GONE IN (the program was stopped while its `commit` was sent, "
            f"KeyboardInterrupt). The device may have made that commit. {jx.TIMER4_NOW}")
    assert jx.until(flat(err)).count(want) == 1, err


def test_a5_guard_j3_a_stop_at_commit_confirmed_keeps_its_words_and_one_row(
        shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    shop.j.prefix["commit confirmed"] = shop.j.stop
    with pytest.raises(KeyboardInterrupt):
        jx._change(EDGE, [jx.NTP_OK])
    err = flat(capsys.readouterr().err)
    assert ("The change on edge1 is not confirmed: the program was stopped while the commit was sent "
            "(KeyboardInterrupt") in err
    got = [r for r in jrows() if r[0].startswith("[commit] commit confirmed")]
    assert len(got) == 1 and got[0][1] is False  # A5: still one row for the commit


# =============================================================================================
# A2.9: a Junos stop in a leave step prints the ending's sentence once, then the stop goes on
# =============================================================================================

def _j1(lab: JLab, mp: pytest.MonkeyPatch) -> tuple[list[Any], Duration | None]:
    return [jx.NTP_OK], None


def _j2(lab: JLab, mp: pytest.MonkeyPatch) -> tuple[list[Any], Duration | None]:
    lab.queue[jx.APPLY[0]] = ["\nsyntax error."]
    return [jx.NTP_OK], None


def _j3(lab: JLab, mp: pytest.MonkeyPatch) -> tuple[list[Any], Duration | None]:
    lab.prefix["commit confirmed"] = ConnectionError(LOST)
    return [jx.NTP_OK], None


def _j4a(lab: JLab, mp: pytest.MonkeyPatch) -> tuple[list[Any], Duration | None]:
    now = jx._fake_clock(mp)
    return [jx._slow(now, 31)], Duration(1, "min")


def _j5(lab: JLab, mp: pytest.MonkeyPatch) -> tuple[list[Any], Duration | None]:
    return [jx.FALSE], None


def _j6(lab: JLab, mp: pytest.MonkeyPatch) -> tuple[list[Any], Duration | None]:
    lab.queue["rollback 1"] = ["\nsyntax error."]
    return [jx.FALSE], None


def _j7a(lab: JLab, mp: pytest.MonkeyPatch) -> tuple[list[Any], Duration | None]:
    lab.queue["rollback 1"] = [ConnectionError(LOST)]
    return [jx.FALSE], None


def _j7b(lab: JLab, mp: pytest.MonkeyPatch) -> tuple[list[Any], Duration | None]:
    lab.queue["commit"] = [ConnectionError(LOST)]
    return [jx.FALSE], None


ENDINGS = {"J2": _j2, "J3": _j3, "J4a": _j4a, "J5": _j5, "J6": _j6, "J7a": _j7a, "J7b": _j7b}
LEAVES = ["rollback 0", "exit configuration-mode"]


def _jgo(shop: Shop, mp: pytest.MonkeyPatch, setup: Any, stop: tuple[str, int] | None = None) -> tuple[Any, list[str]]:
    """One Junos change on a fresh lab: (what it raised or None, the steps sent)."""
    shop.j = JLab()
    shop.j.stop_at = stop
    mp.setattr(device, "_RECORD", [])
    checks, revert = setup(shop.j, mp)
    got: Any = None
    try:
        jx._change(EDGE, checks, revert)
    except (ChangeError, KeyboardInterrupt) as e:
        got = e
    return got, jx._steps(shop.j)


def _last_leave(steps: list[str], cmd: str) -> int:
    """The n of the last time `cmd` was sent: the leave step after the ending (ENTER has an earlier exit)."""
    return steps.count(cmd)


@pytest.mark.parametrize("cmd", LEAVES)
@pytest.mark.parametrize("ending", list(ENDINGS))
def test_a2_9_a_junos_stop_in_a_leave_step_prints_the_ending_once_then_goes_on(
        shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ending: str, cmd: str) -> None:
    setup = ENDINGS[ending]
    first, steps = _jgo(shop, monkeypatch, setup)
    assert isinstance(first, ChangeError), (ending, first)
    if cmd not in steps or (cmd == "exit configuration-mode" and steps.count(cmd) < 2):
        pytest.skip(f"{ending} sends no `{cmd}` after its ending")
    _forget_all()  # two runs to compare with each other: the second one must not be refused (DESIGN.md 91.22)
    sentence = str(first)  # the sentence of the ending, word for word as it would have been raised
    if ending == "J2" and cmd == "rollback 0":  # stopped: not known to be emptied (DESIGN.md 91.22, 5b-48 and 22)
        sentence = sentence.replace(": the draft was emptied.", ". If the device still holds the draft and the lock, it frees "
                                    "them when it ends the session.")
    capsys.readouterr()
    got, _ = _jgo(shop, monkeypatch, setup, (cmd, _last_leave(steps, cmd)))
    assert got is shop.j.stop, got  # the stop is the one that leaves
    err = flat(capsys.readouterr().err)
    assert err.count(flat(sentence + LEFT)) == 1, err


def test_a2_9_guard_after_j1_a_stop_in_the_leave_step_prints_nothing(
        shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    first, steps = _jgo(shop, monkeypatch, _j1)
    assert first is None
    capsys.readouterr()
    got, _ = _jgo(shop, monkeypatch, _j1, ("exit configuration-mode", _last_leave(steps, "exit configuration-mode")))
    assert got is shop.j.stop
    err = capsys.readouterr().err
    assert "The change on" not in err and "left configuration mode" not in err


def test_a3_a_junos_leave_step_cut_by_a_stop_has_its_row(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    _, steps = _jgo(shop, monkeypatch, _j5)
    _jgo(shop, monkeypatch, _j5, ("exit configuration-mode", _last_leave(steps, "exit configuration-mode")))
    # AMBIGUOUS: the section of a leave step is taken as it stands in the record today (`[leave]`)
    got = jrows()
    after = got[[r[0] for r in got].index("[rollback] commit") + 1:]
    # the cut step has its row first; what the `finally` of today sends after it is not judged here
    assert after[:1] == [("[leave] exit configuration-mode", False, "KeyboardInterrupt")], str(after)


# =============================================================================================
# A3: a stop that cuts a read of a change, or its backup read, leaves one row
# =============================================================================================

def _reads(show: Callable[[str], Any]) -> bool:
    return "up" in str(show("show clock"))


@pytest.mark.parametrize("handed, error", [(True, "KeyboardInterrupt"), (False, "not sent: KeyboardInterrupt")])
def test_a3_a_verify_read_cut_by_a_stop_has_its_row(shop: Shop, handed: bool, error: str) -> None:
    fail_at(shop.box, lambda line, n: line == "show clock", KeyboardInterrupt(), handed)
    with pytest.raises(KeyboardInterrupt):
        rec.run(rec.dev(), test=_reads)
    got = [r for r in rows3() if r[0] == "show clock"]
    assert got == [("show clock", False, error)], rows3()


@pytest.mark.parametrize("platform", ["iosxe", "asa"])
@pytest.mark.parametrize("handed, error", [(True, "KeyboardInterrupt"), (False, "not sent: KeyboardInterrupt")])
def test_a3_the_backup_read_cut_by_a_stop_has_its_row_and_nothing_is_said(
        shop: Shop, capsys: pytest.CaptureFixture[str], platform: str, handed: bool, error: str) -> None:
    fail_at(shop.box, lambda line, n: n == 0 and not shop.box.reads[1:], KeyboardInterrupt(), handed)
    with pytest.raises(KeyboardInterrupt):
        rec.run(rec.dev(platform))
    command = shop.box.reads[0][0]
    assert rows3() == [(command, False, error)]
    assert shop.box.sent == []  # E3: nothing sent
    assert "The change on" not in capsys.readouterr().err  # E3: nothing printed, as today


def test_a3_the_junos_backup_read_cut_by_a_stop_has_its_row(shop: Shop) -> None:
    shop.j.backup = shop.j.stop
    with pytest.raises(KeyboardInterrupt):
        jx._change(EDGE, [jx.NTP_OK])
    assert jrows() == [("show configuration", False, "KeyboardInterrupt")]
    assert jx._steps(shop.j) == []


def test_a3_a_junos_step_cut_by_a_stop_has_its_row(shop: Shop) -> None:
    shop.j.queue["run show configuration system ntp"] = [shop.j.stop]
    with pytest.raises(KeyboardInterrupt):
        jx._change(EDGE, [jx.NTP_OK])
    assert ("[verify] run show configuration system ntp", False, "KeyboardInterrupt") in jrows()


def test_a3_a_junos_confirming_commit_cut_by_a_stop_has_its_row(shop: Shop) -> None:
    shop.j.queue["commit"] = [shop.j.stop]
    with pytest.raises(KeyboardInterrupt):
        jx._change(EDGE, [jx.NTP_OK])
    assert ("[confirm] commit", False, "KeyboardInterrupt") in jrows()


def test_a3_guard_a_read_outside_a_change_cut_by_a_stop_has_no_row(shop: Shop) -> None:
    fail_at(shop.box, lambda line, n: line == "show clock", KeyboardInterrupt())
    s = device.ssh(rec.dev())
    with pytest.raises(KeyboardInterrupt):
        s.show("show clock")
    assert [r for r in rows3() if r[0] == "show clock"] == []


# =============================================================================================
# A4: a mend is made on the row itself
# =============================================================================================

def test_a4_after_a_junos_stop_at_an_apply_line_the_row_before_keeps_ok(shop: Shop) -> None:
    apply = ["set system ntp server 192.0.2.123", "set system ntp server 192.0.2.124"]
    shop.j.queue[apply[1]] = [shop.j.stop]
    with pytest.raises(KeyboardInterrupt):
        jx._change(EDGE, [jx.NTP_OK], apply=apply)
    got = jrows()
    assert (f"[apply] {apply[0]}", True, "") in got, got
    assert (f"[apply] {apply[1]}", False, "KeyboardInterrupt") in got, got  # A3, and unchanged by the mend


@pytest.mark.parametrize("how", ["stop-at-apply", "lost-at-commit"])
def test_a4_in_a_parallel_loop_a_mend_never_touches_another_devices_row(shop: Shop, monkeypatch: pytest.MonkeyPatch,
                                                                        how: str) -> None:
    """edge1 (Junos) mends a row (A4): `_nothing` after a stop at its second apply line, or `_lost`
    after the session failed at `commit confirmed`. The interleaving is fixed: right after edge1's row
    before that step is made, edge1 waits until R2 has run its whole change in the other thread; then
    edge1 sends the step and mends."""
    r2 = Device(name="R2", ip=IP("198.51.100.2"), platform="iosxe")
    apply = ["set system ntp server 192.0.2.123", "set system ntp server 192.0.2.124"]
    if how == "stop-at-apply":
        shop.j.queue[apply[1]] = [shop.j.stop]
        before = f"[apply] {apply[0]}"
    else:
        shop.j.prefix["commit confirmed"] = ConnectionError(LOST)
        before = "[check] commit check"
    a_row, b_done = threading.Event(), threading.Event()

    class Hooked(list):  # type: ignore[type-arg]
        def append(self, e: Any) -> None:
            super().append(e)
            if e.device == "edge1" and e.command == before:
                a_row.set()
                b_done.wait(10)

    monkeypatch.setattr(device, "_RECORD", Hooked())
    monkeypatch.setattr(sys, "stdout", sys.stdout)  # the loop wraps it; put it back after

    def body(d: Device) -> None:
        if d.platform == "junos":
            jx._change(d, [jx.NTP_OK], apply=apply)
            return
        try:
            a_row.wait(10)
            rec.run(d)
        finally:
            b_done.set()

    if how == "stop-at-apply":
        with pytest.raises(KeyboardInterrupt):  # a stop is no failure of an item: it goes on out of the loop
            flow.__bogo_run_parallel__(body, [EDGE, r2], 2)
        flow.last_failures()
    else:
        flow.__bogo_run_parallel__(body, [EDGE, r2], 2)
        assert [f.kind for f in flow.last_failures()] == ["ChangeError"]
    assert a_row.is_set() and b_done.is_set()
    theirs = [(e.command, e.ok, e.error) for e in device.record() if e.device == "R2"]
    assert theirs and all(ok and error == "" for _, ok, error in theirs), theirs
    mine = [(e.command, e.ok, e.error) for e in device.record() if e.device == "edge1"]
    assert (f"[apply] {apply[0]}", True, "") in mine, mine
    if how == "lost-at-commit":
        commits = [r for r in mine if r[0].startswith("[commit] commit confirmed")]
        assert len(commits) == 1 and commits[0][1] is False, mine


FURTHER_OUT = "the prompt after it is R1(config)#, further out than the place it was written for"


def test_a4_in_a_parallel_loop_the_2b_note_goes_on_its_own_row(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    """R1 rolls back with ` exit` and a sibling after it (90.42 case N1: the row of ` exit` gets the note
    "further out" in its `said`). Right after R1's row of ` exit` is made, R1 waits until R2 has run its
    whole change in the other thread; then R1 adds its note."""
    r2 = Device(name="R2", ip=IP("198.51.100.2"), platform="iosxe")
    rb = ["interface GigabitEthernet1", " description old", " exit", " shutdown"]
    a_row, b_done = threading.Event(), threading.Event()

    class Hooked(list):  # type: ignore[type-arg]
        def append(self, e: Any) -> None:
            super().append(e)
            if e.device == "R1" and e.command == "[rollback]  exit":
                a_row.set()
                b_done.wait(10)

    monkeypatch.setattr(device, "_RECORD", Hooked())
    monkeypatch.setattr(sys, "stdout", sys.stdout)

    def body(d: Device) -> None:
        if d.name == "R1":
            rec.run(d, rollback=rb, test=FALSE)
            return
        try:
            a_row.wait(10)
            rec.run(d)
        finally:
            b_done.set()

    flow.__bogo_run_parallel__(body, [rec.dev(), r2], 2)
    assert [f.kind for f in flow.last_failures()] == ["ChangeError"]
    assert a_row.is_set() and b_done.is_set()
    theirs = [(e.command, e.ok, e.error, e.said) for e in device.record() if e.device == "R2"]
    assert theirs and all(ok and error == "" and said == "" for _, ok, error, said in theirs), theirs
    mine = [e.said for e in device.record() if e.device == "R1" and e.command == "[rollback]  exit"]
    assert len(mine) == 1 and FURTHER_OUT in mine[0], mine


# =============================================================================================
# A4b: a backup read the device refuses stops the change
# =============================================================================================

def a4b(command: str, words: str, name: str = "R1") -> str:
    return (f"The change on {name} failed: the device refused the backup read `{command}` ({words}). Nothing was "
            "changed: no line of the change was sent, and no backup was written.")


@pytest.mark.parametrize("platform, answer, words", [
    ("ios", INVALID, INVALID),
    ("iosxe", "% Incomplete command.", "% Incomplete command."),
    ("asa", "ERROR: % Invalid input detected at '^' marker.", "ERROR: % Invalid input detected at '^' marker."),
    ("nxos", "                    ^\n% Invalid command at '^' marker.", "% Invalid command at '^' marker."),
])
def test_a_refused_backup_read_stops_the_change(shop: Shop, capsys: pytest.CaptureFixture[str], platform: str,
                                                answer: str, words: str) -> None:
    shop.box.shows = AnyRead(answer)  # type: ignore[assignment]
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(platform))
    command = shop.box.reads[0][0]
    assert str(e.value) == a4b(command, words)
    assert e.value.rolled_back is False
    assert shop.box.sent == [] and len(shop.box.reads) == 1  # only the backup read reached the device
    assert shop.backups() == []
    assert rows3() == [(command, False, words)]
    assert [w for w in rec.warnings(capsys.readouterr().err) if w.startswith(f"warning: R1 refused '{command}'")]


def test_a_refused_backup_read_stops_a_junos_change(shop: Shop) -> None:
    shop.j.backup = "syntax error, expecting <command>."
    with pytest.raises(ChangeError) as e:
        jx._change(EDGE, [jx.NTP_OK])
    assert str(e.value) == a4b("show configuration", "syntax error, expecting <command>.", "edge1")
    assert e.value.rolled_back is False
    assert jx._steps(shop.j) == []
    assert shop.backups() == []


def test_a_refused_backup_read_stops_the_change_in_a_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "replay"
    (folder / "R1").mkdir(parents=True)
    (folder / "R1" / "show_running_config.txt").write_text(f"{INVALID}\n", encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_DRY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), verify=False)
    assert str(e.value) == a4b("show running-config", INVALID)
    assert e.value.rolled_back is False
    assert not [r for r in rows3() if r[0].startswith("[") and r[1]]  # no line of the change taken


@pytest.mark.parametrize("error, words", [(ConnectionError("lost"), "lost"), (TimeoutError("no answer"), "no answer")])
def test_a4b_guard_a_backup_read_that_fails_or_times_out_is_as_today(shop: Shop, error: BaseException,
                                                                     words: str) -> None:
    fail_at(shop.box, lambda line, n: line == "show running-config", error)
    with pytest.raises(Exception) as e:
        rec.run(rec.dev())
    assert words in str(e.value)
    assert "refused the backup read" not in str(e.value)
    assert shop.box.sent == [] and shop.backups() == []
    assert [r for r in rows3() if r[0] == "show running-config"][0][1] is False


@pytest.mark.parametrize("platform, mark", [("iosxe", INVALID), ("asa", "ERROR: % Invalid input detected"),
                                            ("nxos", "% Invalid command at '^' marker.")])
def test_a4b_guard_a_refusal_mark_deep_in_the_configuration_is_a_good_backup(shop: Shop, platform: str,
                                                                             mark: str) -> None:
    text = ("Building configuration...\n\nhostname R1\n!\ninterface GigabitEthernet1\n"
            f" description {mark}\n!\nbanner motd ^C\n{mark}\n^C\nend\n")
    shop.box.shows = AnyRead(text)  # type: ignore[assignment]
    rec.run(rec.dev(platform))
    assert shop.box.sent == ["configure terminal", *APPLY, "end"]
    files = shop.backups()
    assert len(files) == 1 and files[0].read_text(encoding="utf-8") == text


# =============================================================================================
# A5: nothing else changes
# =============================================================================================

def test_a5_guard_a_plain_change_is_as_today(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    rec.run(rec.dev(), revert=MIN5)
    assert shop.box.sent == [ENTRY5, *APPLY, "end", "configure confirm"]
    assert all(r[1] and r[2] == "" for r in rows3())
    # `end` taken with no answer has no row of its own today (90.25); it is left out of the comparison
    assert [r[0] for r in rows3() if r[0] != "[apply] end"] == [
        "show running-config", f"[apply] {ENTRY5}", *[f"[apply] {x}" for x in APPLY], "[confirm] configure confirm"]
    assert "The change on" not in capsys.readouterr().err
    assert len(shop.backups()) == 1


def test_a5_guard_a_false_verify_is_as_today(shop: Shop) -> None:
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), test=FALSE)
    assert str(e.value) == f"{VERIFY} The rollback lines were sent."
    assert e.value.rolled_back is True
    assert shop.box.sent == ["configure terminal", *APPLY, "end", "configure terminal", *ROLLBACK, "end"]
    assert all(r[1] for r in rows3())


def test_a5_guard_a_rollback_that_goes_on_is_as_today(shop: Shop) -> None:
    shop.box.refuse["description old"] = INVALID
    with pytest.raises(ChangeError) as e:
        rec.run(rec.dev(), test=FALSE)
    assert str(e.value) == (f"{VERIFY} THE ROLLBACK WAS NOT COMPLETED (the lines after `description old` in `interface "
                            f"GigabitEthernet1` may depend on it): 1 of 3 rollback lines went in; the device refused 1, "
                            f"`description old` ({INVALID}); 1 was not sent.{rec.BY_HAND}")
    assert e.value.rolled_back is False


def test_a5_guard_a_dry_run_is_as_today(shop: Shop, monkeypatch: pytest.MonkeyPatch,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("BOGO_DRY", "1")
    rec.run(rec.dev(), revert=MIN5)
    assert shop.box.log == [] and device.record() == []
    assert "The change on" not in capsys.readouterr().err


def test_a5_guard_a_replay_is_as_today(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "replay"
    (folder / "R1").mkdir(parents=True)
    (folder / "R1" / "show_running_config.txt").write_text("hostname R1\n", encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_DRY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    rec.run(rec.dev(), verify=False)
    assert rec.rows("apply") == [(f"[apply] {x}", True, "", "") for x in APPLY]


def test_a5_guard_a_junos_change_and_its_record_are_as_today(shop: Shop) -> None:
    jx._change(EDGE, [jx.NTP_OK])
    assert jx._steps(shop.j) == jx._success()
    cmds = [e.command for e in device.record()]
    assert cmds[0] == "show configuration" and cmds[-2] == "[confirm] commit"
    assert all(e.ok for e in device.record())


def test_a5_guard_a_junos_false_verify_is_as_today(shop: Shop) -> None:
    with pytest.raises(ChangeError) as e:
        jx._change(EDGE, [jx.FALSE])
    assert e.value.rolled_back is True
    assert jx._steps(shop.j)[-4:] == ["rollback 1", "show | compare", "commit", "exit configuration-mode"]
    assert [e.command for e in device.record()][-4:] == ["[rollback] rollback 1", "[compare] show | compare",
                                                         "[rollback] commit",
                                                         "[leave] exit configuration-mode"]
