"""A stopped change says what became of the rollback (DESIGN.md 74.2), written from the contract, not the code.

Nothing here connects anywhere: bogolang.device.ssh is replaced by a fake transport whose answers
the tests control. Example names and documentation addresses only.
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from bogolang import device
from bogolang.change import ChangeError, __bogo_change__
from bogolang.device import Device, Session
from bogolang.net import IP

SENT = "rollback lines were sent"  # compared in lower case
NOT_SENT = "THE ROLLBACK COULD NOT BE SENT"
NOTHING = "nothing was applied"  # compared in lower case

Fail = Callable[[tuple[Any, ...]], BaseException | None]


# --- one fake device for both forms ----------------------------------------------------------

class Lab:
    """Every call goes into one log. `fail(call)` returns an exception to raise for that call, or None."""

    def __init__(self) -> None:
        self.log: list[tuple[Any, ...]] = []
        self.fail: Fail = lambda call: None
        self.compares = 0

    def call(self, c: tuple[Any, ...]) -> None:
        self.log.append(c)
        e = self.fail(c)
        if e is not None:
            raise e

    def answer(self, cmd: str) -> str:  # a healthy Junos
        if cmd == "show | compare":
            self.compares += 1
            return "" if self.compares == 1 else "[edit system ntp]\n+    server 192.0.2.123;"
        if cmd == "commit check":
            return "configuration check succeeds"
        if cmd.startswith("commit confirmed"):
            return f"commit confirmed will be automatically rolled back in {cmd.split()[2]} minutes unless confirmed\ncommit complete"
        if cmd == "commit":
            return "commit complete"
        if cmd.startswith("rollback "):
            return "load complete"
        if cmd.startswith("run show "):
            return "server 192.0.2.123;"
        return ""

    def ssh(self, d: Device, via: Device | None = None) -> Session:
        return Session(d, FakeTransport(self))


class FakeTransport:
    def __init__(self, lab: Lab) -> None:
        self.lab = lab

    def send(self, command: str) -> str:
        self.lab.call(("send", command))
        if command == "show configuration":
            return "set system host-name edge1\n"
        if command == "show running-config":
            return "hostname R1\n!\nend\n"
        return "Gi1 192.0.2.1 YES up up\n"

    def step(self, command: str) -> str:
        self.lab.call(("step", command))
        return self.lab.answer(command)

    def config(self, lines: list[str], enter: str) -> str:
        self.lab.call(("config", tuple(lines), enter))
        return ""

    def close(self) -> None:
        self.lab.log.append(("close",))


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lab:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-23T09:00:00+01:00")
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


# --- the two forms ---------------------------------------------------------------------------

class Form:
    def __init__(self, platform: str, apply: list[str], rollback: list[str]) -> None:
        self.platform, self.apply, self.rollback = platform, apply, rollback
        self.dev = Device(name="R1", ip=IP("192.0.2.1"), platform=platform)

    @property
    def junos(self) -> bool:
        return self.platform == "junos"

    def applied(self, lab: Lab) -> bool:
        if self.junos:
            return ("step", self.apply[0]) in lab.log
        return ("config", tuple(self.apply), "") in lab.log

    def rolled(self, lab: Lab) -> bool:
        if self.junos:
            return ("step", self.rollback[0]) in lab.log
        return ("config", tuple(self.rollback), "") in lab.log

    def fail_apply(self, e: BaseException) -> Fail:
        if self.junos:
            return lambda c: e if c == ("step", self.apply[0]) else None
        return lambda c: e if c[:2] == ("config", tuple(self.apply)) else None

    def fail_rollback(self, e: BaseException) -> Fail:
        if self.junos:
            return lambda c: e if c == ("step", self.rollback[0]) else None
        return lambda c: e if c[:2] == ("config", tuple(self.rollback)) else None


CISCO = [Form(p, ["interface GigabitEthernet1", " description new"],
              ["interface GigabitEthernet1", " description old"]) for p in ("ios", "iosxe")]
JUNOS = Form("junos", ["set system ntp server 192.0.2.123"], ["rollback 1"])
FORMS = CISCO + [JUNOS]
IDS = ["ios", "iosxe", "junos"]


def _change(f: Form, checks: list[Callable[[Callable[[str], Any]], bool]] | None = None,
            after_verify: BaseException | None = None) -> None:
    """What the rewritten block does. `after_verify` is raised by the program's own code in the
    block once the verify section has opened, that is once the apply lines went in."""
    with __bogo_change__(f.dev, None) as c:
        c.section("apply")
        for line in f.apply:
            c.line(line)
        c.section("rollback")
        for line in f.rollback:
            c.line(line)
        if checks is not None or after_verify is not None:
            c.section("verify")
            for i, test in enumerate(checks or []):
                c.check(test, f"line {i}")
            if after_verify is not None:
                raise after_verify


def _ctrl_c(show: Callable[[str], Any]) -> bool:
    raise KeyboardInterrupt


def _on_one_line(err: str, words: str, lower: bool = False) -> bool:
    return any(words in (s.lower() if lower else s) for s in err.splitlines())


# --- (a) Ctrl+C after the apply lines went in ------------------------------------------------

@pytest.mark.parametrize("f", FORMS, ids=IDS)
def test_ctrl_c_in_a_verify_line_says_rollback_sent(lab: Lab, f: Form, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(KeyboardInterrupt):
        _change(f, [_ctrl_c])
    assert f.applied(lab) and f.rolled(lab)
    err = capsys.readouterr().err
    assert _on_one_line(err, SENT, lower=True), err
    assert NOT_SENT not in err


@pytest.mark.parametrize("f", FORMS, ids=IDS)
def test_ctrl_c_in_the_block_body_says_rollback_sent(lab: Lab, f: Form, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(KeyboardInterrupt):
        _change(f, after_verify=KeyboardInterrupt())
    assert f.applied(lab) and f.rolled(lab)
    err = capsys.readouterr().err
    assert _on_one_line(err, SENT, lower=True), err


@pytest.mark.parametrize("f", CISCO, ids=IDS[:2])
def test_cisco_the_sentence_is_one_line(lab: Lab, f: Form, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(KeyboardInterrupt):
        _change(f, [_ctrl_c])
    err = capsys.readouterr().err
    assert len([s for s in err.splitlines() if s.strip()]) == 1, err


# --- (b) Ctrl+C and the rollback cannot be sent ----------------------------------------------

@pytest.mark.parametrize("f", FORMS, ids=IDS)
def test_ctrl_c_rollback_not_sent_is_said(lab: Lab, f: Form, capsys: pytest.CaptureFixture[str]) -> None:
    lab.fail = f.fail_rollback(ConnectionError("session closed by the device"))
    with pytest.raises(KeyboardInterrupt):
        _change(f, [_ctrl_c])
    err = capsys.readouterr().err
    assert _on_one_line(err, NOT_SENT), err


@pytest.mark.parametrize("f", FORMS, ids=IDS)
def test_error_in_body_rollback_not_sent_is_said(lab: Lab, f: Form, capsys: pytest.CaptureFixture[str]) -> None:
    lab.fail = f.fail_rollback(ConnectionError("session closed by the device"))
    with pytest.raises(ValueError):
        _change(f, after_verify=ValueError("bad value in the program"))
    err = capsys.readouterr().err
    assert _on_one_line(err, NOT_SENT), err


# --- (c) Ctrl+C while the apply lines go out -------------------------------------------------

@pytest.mark.parametrize("f", CISCO, ids=IDS[:2])
def test_cisco_ctrl_c_during_apply_says_rollback_sent(lab: Lab, f: Form, capsys: pytest.CaptureFixture[str]) -> None:
    lab.fail = f.fail_apply(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        _change(f, [lambda show: True])
    assert f.rolled(lab)
    err = capsys.readouterr().err
    assert _on_one_line(err, SENT, lower=True), err


@pytest.mark.parametrize("f", CISCO, ids=IDS[:2])
def test_cisco_ctrl_c_during_apply_without_verify(lab: Lab, f: Form, capsys: pytest.CaptureFixture[str]) -> None:
    lab.fail = f.fail_apply(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        _change(f, None)
    assert f.rolled(lab)
    assert _on_one_line(capsys.readouterr().err, SENT, lower=True)


# --- (d) an ordinary error of the program inside the block -----------------------------------

@pytest.mark.parametrize("f", FORMS, ids=IDS)
def test_value_error_in_body_comes_out_and_sentence_is_written(lab: Lab, f: Form,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(ValueError) as e:
        _change(f, after_verify=ValueError("bad value in the program"))
    assert not isinstance(e.value, ChangeError)
    assert str(e.value) == "bad value in the program"
    assert f.applied(lab) and f.rolled(lab)
    err = capsys.readouterr().err
    assert _on_one_line(err, SENT, lower=True), err


# --- (e) Junos: a stop before the commit -----------------------------------------------------

def test_junos_stop_before_commit_says_nothing_applied(lab: Lab, capsys: pytest.CaptureFixture[str]) -> None:
    lab.fail = JUNOS.fail_apply(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt) as e:
        _change(JUNOS, [lambda show: True])
    assert not isinstance(e.value, ChangeError)
    assert not [c for c in lab.log if c[0] == "step" and str(c[1]).startswith("commit")]
    err = capsys.readouterr().err
    assert _on_one_line(err, NOTHING, lower=True), err


# --- (f) a change that goes through ----------------------------------------------------------

@pytest.mark.parametrize("f", FORMS, ids=IDS)
def test_success_writes_none_of_this(lab: Lab, f: Form, capsys: pytest.CaptureFixture[str]) -> None:
    _change(f, [lambda show: True])
    assert f.applied(lab) and not f.rolled(lab)
    err = capsys.readouterr().err
    assert SENT not in err.lower() and NOT_SENT not in err and NOTHING not in err.lower()


# --- (g) a false verify line is unchanged ----------------------------------------------------

@pytest.mark.parametrize("f", FORMS, ids=IDS)
def test_false_verify_still_raises_change_error(lab: Lab, f: Form) -> None:
    with pytest.raises(ChangeError) as e:
        _change(f, [lambda show: False])
    assert e.value.rolled_back is True and e.value.device == "R1"
    assert SENT in str(e.value).lower()
    assert f.rolled(lab)
