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
# on Cisco the first rollback line was written when the session failed: it may have gone in (DESIGN.md 90.35 point 7)
NOT_DONE = "THE ROLLBACK WAS NOT COMPLETED (session closed by the device): 0 of 2 rollback lines were sent"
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
    """The lines of a change on Cisco come one at a time (DESIGN.md 90.21). The log keeps one entry
    for each stay in configuration mode, ("config", lines, enter); `fail` gets each line as
    ("line", line, n), n counting the entries into configuration mode (1: apply, 2: rollback)."""

    def __init__(self, lab: Lab) -> None:
        self.lab = lab
        self.batch: list[str] = []
        self.enter, self.entered = "", 0

    last_prompt = ""  # never a prompt: the rollback always sends its entry (DESIGN.md 90.31)
    before: tuple[str, ...] = ()  # no text before an echo (DESIGN.md 90.32)
    wrote = ""  # the last line written (DESIGN.md 90.33 point c)
    handed = False  # the last line was handed over (DESIGN.md 90.40)

    def send(self, command: str, change: bool = False) -> str:
        self.lab.call(("send", command))
        if command == "show configuration":
            return "set system host-name edge1\n"
        if command == "show running-config":
            return "hostname R1\n!\nend\n"
        return "Gi1 192.0.2.1 YES up up\n"

    def step(self, command: str) -> str:
        self.lab.call(("step", command))
        return self.lab.answer(command)

    place = ""  # the mode part of the prompt after `config` (DESIGN.md 90.42 point 2.6)

    def config_line(self, line: str) -> str:
        self.wrote, self.handed = line, True  # DESIGN.md 90.40
        if line.startswith("configure terminal"):
            self.batch, self.enter, self.entered = [], "" if line == "configure terminal" else line, self.entered + 1
        elif line == "end":
            self.lab.log.append(("config", tuple(self.batch), self.enter))
        else:
            self.batch.append(line)
        e = self.lab.fail(("line", line, self.entered))
        if e is not None:
            raise e
        # the prompt of configuration mode after an entry: without it the entry is refused (DESIGN.md 90.26).
        # After each line in configuration mode, the prompt a device gives (DESIGN.md 90.42 point 2.6)
        if line.startswith("configure terminal"):
            self.place = ""
        elif line.strip() and not line.startswith((" ", "\t")):
            self.place = "-if" if line.split()[0] in ("interface", "router", "vlan", "line") else ""
        return "" if line == "end" else f"R1(config{self.place})#"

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
        return lambda c: e if c == ("line", self.apply[0], 1) else None

    def fail_rollback(self, e: BaseException) -> Fail:
        if self.junos:
            return lambda c: e if c == ("step", self.rollback[0]) else None
        return lambda c: e if c == ("line", self.rollback[0], 2) else None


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
    assert _on_one_line(err, NOT_SENT if f.junos else NOT_DONE), err


@pytest.mark.parametrize("f", FORMS, ids=IDS)
def test_error_in_body_rollback_not_sent_is_said(lab: Lab, f: Form, capsys: pytest.CaptureFixture[str]) -> None:
    lab.fail = f.fail_rollback(ConnectionError("session closed by the device"))
    with pytest.raises(ValueError):
        _change(f, after_verify=ValueError("bad value in the program"))
    err = capsys.readouterr().err
    assert _on_one_line(err, NOT_SENT if f.junos else NOT_DONE), err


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
