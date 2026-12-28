"""Junos: a session lost while the commit is sent (DESIGN.md 75.1), written from the contract, not the code.

Nothing here connects anywhere: bogolang.device.ssh is replaced by a fake transport whose answers
the tests control. Example names and documentation addresses only.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from bogolang import device
from bogolang.change import ChangeError, __bogo_change__
from bogolang.device import Device, Session
from bogolang.net import IP

STAMP = "2026-11-18T08:00:00Z"  # BOGO_NOW below is 09:00 WAT
COMMIT = f'commit confirmed 10 comment "bogolang {STAMP}"'
WHY = "session closed by the device"
HEAD = "The change on edge1 is not confirmed: the session failed while the commit was sent ("
MIDDLE = ("). The device may have made the commit. If it did, its own timer of 10 minute(s) takes the change back by "
          "itself. The change may still be active until then: commit nothing on this device until ")
TAIL = "Check the device."
NOTHING = "nothing was applied"  # compared in lower case

Answer = str | BaseException


class Lab:
    """A healthy Junos. `fail_at` makes one command raise; `dead` makes every step after the commit raise."""

    def __init__(self) -> None:
        self.log: list[tuple[str, ...]] = []
        self.fail_at: dict[str, Answer] = {}
        self.dead = False
        self.dead_after = False
        self.compares = 0

    def answer(self, cmd: str) -> str:
        if self.dead:
            raise ConnectionError("socket is closed")
        for k, a in self.fail_at.items():
            if cmd.startswith(k):
                if k.startswith("commit confirmed") and self.dead_after:
                    self.dead = True
                if isinstance(a, BaseException):
                    raise a
                return a
        if cmd == "show | compare":
            self.compares += 1
            return "" if self.compares == 1 else "[edit system ntp]\n+    server 192.0.2.123;"
        if cmd == "commit check":
            return "configuration check succeeds"
        if cmd.startswith("commit confirmed"):
            return "commit confirmed will be automatically rolled back in 10 minutes unless confirmed\ncommit complete"
        if cmd == "commit":
            return "commit complete"
        if cmd.startswith("run show "):
            return "server 192.0.2.10;\nserver 192.0.2.123;"
        if cmd.startswith("rollback "):
            return "load complete"
        if cmd == "exit configuration-mode":
            return "Exiting configuration mode"
        if cmd.startswith("configure"):
            return "Entering configuration mode"
        return ""

    def ssh(self, d: Device, via: Device | None = None) -> Session:
        return Session(d, FakeTransport(self))


class FakeTransport:
    def __init__(self, lab: Lab) -> None:
        self.lab = lab

    def send(self, command: str) -> str:
        self.lab.log.append(("send", command))
        if command == "show configuration":
            return "set version 26.2\nset system host-name edge1\n"
        return ""

    def step(self, command: str) -> str:
        self.lab.log.append(("step", command))
        return self.lab.answer(command)

    def config(self, lines: list[str], enter: str) -> str:
        self.lab.log.append(("config", "\n".join(lines), enter))
        return ""

    def close(self) -> None:
        self.lab.log.append(("close",))


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lab:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-18T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("a real connection was attempted")

    def no_login(d: Device) -> None:
        raise AssertionError("a login was asked for")

    monkeypatch.setattr(device, "_Live", no_live)
    monkeypatch.setattr(device, "_login", no_login)
    fake = Lab()
    monkeypatch.setattr(device, "ssh", fake.ssh)
    return fake


EDGE = Device(name="edge1", ip=IP("192.0.2.1"), platform="junos")
APPLY = "set system ntp server 192.0.2.123"


def _change() -> None:
    with __bogo_change__(EDGE, None) as c:
        c.section("apply")
        c.line(APPLY)
        c.section("rollback")
        c.line("rollback 1")
        c.section("verify")
        c.check(lambda show: "192.0.2.123" in show("configuration system ntp"), "ntp")


def _flat(text: str) -> str:
    return " ".join(text.split())


def _the_sentence(text: str) -> bool:
    t = _flat(text)
    return HEAD in t and MIDDLE in t and TAIL in t


def _steps(lab: Lab) -> list[str]:
    return [c[1] for c in lab.log if c[0] == "step"]


def _after_commit(lab: Lab) -> list[str]:
    s = _steps(lab)
    return s[s.index(COMMIT) + 1:]


# --- a session failure while commit confirmed is sent ------------------------------------------

def test_session_lost_at_commit_gives_the_sentence(lab: Lab) -> None:
    lab.fail_at["commit confirmed"] = ConnectionError(WHY)
    with pytest.raises(ChangeError) as e:
        _change()
    msg = str(e.value)
    assert e.value.rolled_back is False
    assert _the_sentence(msg), msg
    assert f"({WHY})" in _flat(msg), msg
    assert NOTHING not in msg.lower()
    assert "exit configuration-mode" in _after_commit(lab)  # leaving is still tried
    assert lab.log[-1] == ("close",)


def test_session_lost_at_commit_record_line_failed(lab: Lab) -> None:
    lab.fail_at["commit confirmed"] = ConnectionError(WHY)
    with pytest.raises(ChangeError):
        _change()
    lines = [e for e in device._RECORD if e.command.startswith("[commit] commit confirmed")]
    assert len(lines) == 1, [e.command for e in device._RECORD]
    assert lines[0].ok is False


def test_leave_fails_too_sentence_still_raised(lab: Lab) -> None:
    lab.fail_at["commit confirmed"] = ConnectionError(WHY)
    lab.dead_after = True  # every step after the commit fails too
    with pytest.raises(ChangeError) as e:
        _change()
    msg = str(e.value)
    assert _the_sentence(msg), msg
    assert f"({WHY})" in _flat(msg), msg
    assert e.value.rolled_back is False
    assert NOTHING not in msg.lower()
    assert "exit configuration-mode" in _after_commit(lab)


# --- a stop from outside at the same moment ----------------------------------------------------

def test_ctrl_c_at_commit_writes_the_sentence(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.fail_at["commit confirmed"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt) as e:
        _change()
    assert not isinstance(e.value, ChangeError)
    err = capsys.readouterr().err
    flat = _flat(err)  # DESIGN.md 75.1: for a stop the sentence opens with the stop, then goes on the same
    assert ("The change on edge1 is not confirmed: the program was stopped while the commit was sent "
            "(KeyboardInterrupt") in flat, err
    assert MIDDLE in flat and TAIL in flat, err
    assert NOTHING not in err.lower()


# --- failures that are not this case -----------------------------------------------------------

@pytest.mark.parametrize("where", [APPLY, "commit check"])
def test_failure_before_commit_says_nothing_applied(lab: Lab, where: str) -> None:
    lab.fail_at[where] = ConnectionError(WHY)
    with pytest.raises(ChangeError) as e:
        _change()
    msg = str(e.value)
    assert e.value.rolled_back is False
    assert NOTHING in msg.lower(), msg
    assert "may have made the commit" not in msg
    assert not [s for s in _steps(lab) if s.startswith("commit confirmed")]


def test_answer_without_commit_complete_is_not_this_case(lab: Lab) -> None:
    lab.fail_at["commit confirmed"] = "commit confirmed will be automatically rolled back in 10 minutes unless confirmed"
    with pytest.raises(ChangeError) as e:
        _change()
    msg = str(e.value)
    # neither a refusal nor `commit complete`: not clear, so a commit may wait (DESIGN.md 91.22, 5b-26)
    assert "is not confirmed: the answer was not clear while the commit was sent (commit confirmed will be " in msg, msg
    assert MIDDLE in msg and "nothing was applied" not in msg.lower()
    assert "session failed while the commit was sent" not in msg


def test_change_that_goes_through_is_untouched(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    _change()
    s = _steps(lab)
    assert s[-4:] == [COMMIT, "run show configuration system ntp", "commit", "exit configuration-mode"]
    assert all(e.ok for e in device._RECORD)
    err = capsys.readouterr().err
    assert "not confirmed" not in err and NOTHING not in err.lower()
