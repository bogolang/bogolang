"""The change block (DESIGN.md 3.3, 6.2, 6.5), written from the step 5 contract, not the code.

Nothing here connects anywhere. Whole programs run in replay (BOGO_REPLAY) or dry mode.
The live steps run in-process: bogolang.device.ssh is replaced by a fake transport.
"""
from __future__ import annotations

import csv
import os
import re
import subprocess
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import PROJECT, code, in_main, make_build, show, where

from bogolang import device
from bogolang.change import ChangeError, __bogo_change__
from bogolang.device import Device, Session
from bogolang.net import IP
from bogolang.units import Duration

RUN_CFG = "hostname LAB-RTR1\n!\ninterface GigabitEthernet1\n description old\n!\nend\n"
DEV = 'd = Device(name="R1", ip=10.20.30.101, platform="iosxe")\n'


# --- helpers -----------------------------------------------------------------------------------

def _save(folder: Path, name: str, command: str, text: str) -> None:
    p = folder / name
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{device._slug(command)}.txt").write_text(text, encoding="utf-8")


def _run(tmp_path: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    root, gen = tmp_path / "src", tmp_path / "gen"
    full = {k: v for k, v in os.environ.items()
            if k not in ("BOGO_NOW", "BOGO_YES", "BOGO_DRY", "BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_RECORD")}
    full["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), full.get("PYTHONPATH")]))
    full["PYTHONIOENCODING"] = "utf-8"
    full.update(env)
    assert "BOGO_REPLAY" in full or full.get("BOGO_DRY") == "1"  # the hard rule: never a live session
    return subprocess.run(
        [sys.executable, "-m", "bogolang._exec", str(root), str(gen), str(root / "main.bogo")],
        cwd=tmp_path, env=full, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120)


def _build_run(tmp_path: Path, text: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    b = make_build(tmp_path, {"main.bogo": text})
    assert b.ok, show(b)
    return _run(tmp_path, env)


def _record(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    return list(csv.DictReader(path.open(encoding="utf-8", newline="")))


def _lines(out: str) -> list[str]:
    return [s.strip() for s in out.splitlines() if s.strip()]


def _errors(tmp_path: Path, text: str) -> set[tuple[str, int]]:
    b = make_build(tmp_path, {"main.bogo": text})
    assert not b.ok, "the checker let this through:\n" + text
    return where(b)


# --- fake transport for the live steps ---------------------------------------------------------

class FakeTransport:
    """Records every call in order. `fail(call)` returns an exception to raise for that call, or None.

    The lines of a change come one at a time (DESIGN.md 90.21). The log keeps one entry for each
    stay in configuration mode, ("config", lines, enter), so the order of what is sent reads as
    before. Each line is given to `fail` as ("line", line, n), n counting the entries into
    configuration mode (1: the apply lines, 2: the rollback), and `answer(line, n)` is its answer."""

    def __init__(self, log: list[tuple[Any, ...]], outputs: dict[str, str],
                 fail: Callable[[tuple[Any, ...]], BaseException | None],
                 answer: Callable[[str, int], str]) -> None:
        self.log, self.outputs, self.fail, self.answer = log, outputs, fail, answer
        self.batch: list[str] = []
        self.enter, self.entered = "", 0
        self.place = ""  # the mode part of the prompt after `config` (DESIGN.md 90.42 point 2.6)

    def _call(self, call: tuple[Any, ...]) -> None:
        self.log.append(call)
        e = self.fail(call)
        if e is not None:
            raise e

    last_prompt = ""  # never a prompt: the rollback always sends its entry (DESIGN.md 90.31)
    before: tuple[str, ...] = ()  # no text before an echo (DESIGN.md 90.32)
    wrote = ""  # the last line written (DESIGN.md 90.33 point c)
    handed = False  # the last line was handed over (DESIGN.md 90.40)

    def send(self, command: str, change: bool = False) -> str:
        self._call(("send", command))
        return self.outputs.get(command, "")

    def config_line(self, line: str) -> str:
        self.wrote, self.handed = line, True  # DESIGN.md 90.40
        if line == "configure confirm":  # read as a line of the change, outside configuration mode (90.31)
            self._call(("confirm", line))
            return self.answer(line, self.entered)
        if line.startswith("configure terminal"):
            self.batch, self.enter, self.entered = [], "" if line == "configure terminal" else line, self.entered + 1
        elif line == "end":
            self.log.append(("config", tuple(self.batch), self.enter))
        else:
            self.batch.append(line)
        e = self.fail(("line", line, self.entered))
        if e is not None:
            raise e
        # the prompt of configuration mode after an entry: without it the entry is refused (DESIGN.md 90.26).
        # After each line in configuration mode, the prompt a device gives: the top after a first-level line
        # that opens nothing, a place after one that opens a place (DESIGN.md 90.42 point 2.6)
        if line.startswith("configure terminal"):
            self.place = ""
        elif line.strip() and not line.startswith((" ", "\t")):
            self.place = "-if" if line.split()[0] in ("interface", "router", "vlan", "line") else ""
        return self.answer(line, self.entered) + ("" if line == "end" else f"\nR1(config{self.place})#")

    def close(self) -> None:
        self._call(("close",))


class Live:
    def __init__(self) -> None:
        self.log: list[tuple[Any, ...]] = []
        self.opened = 0
        self.outputs: dict[str, str] = {"show running-config": RUN_CFG,
                                        "show ip interface brief": "Gi1 10.20.30.1 YES up up\n"}
        self.fail: Callable[[tuple[Any, ...]], BaseException | None] = lambda call: None
        self.answer: Callable[[str, int], str] = lambda line, n: ""

    def ssh(self, d: Device, via: Device | None = None) -> Session:
        self.opened += 1
        return Session(d, FakeTransport(self.log, self.outputs, lambda call: self.fail(call),
                                        lambda line, n: self.answer(line, n)))


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Live:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])  # what bogolang._exec sets

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("a real connection was attempted")

    def no_login(d: Device) -> None:
        raise AssertionError("a login was asked for")

    monkeypatch.setattr(device, "_Live", no_live)
    monkeypatch.setattr(device, "_login", no_login)
    fake = Live()
    monkeypatch.setattr(device, "ssh", fake.ssh)
    return fake


R1 = Device(name="R1", ip=IP("10.20.30.101"), platform="iosxe")
UP = (lambda show: "up" in show("ip interface brief"), '"up" in show("ip interface brief")')
APPLY = ["interface GigabitEthernet1", " description new"]
ROLLBACK = ["interface GigabitEthernet1", " description old"]


def _change(target: Device | Session, checks: list[tuple[Callable[..., bool], str]] | None = None,
            revert: Duration | None = None, apply: list[str] = APPLY, rollback: list[str] = ROLLBACK) -> None:
    """What the rewritten block does."""
    with __bogo_change__(target, revert) as c:
        c.section("apply")
        for line in apply:
            c.line(line)
        c.section("rollback")
        for line in rollback:
            c.line(line)
        if checks is not None:
            c.section("verify")
            for test, text in checks:
                c.check(test, text)


def _rec() -> list[tuple[str, bool]]:
    return [(e.command, e.ok) for e in device.record()]


# =============================================================================================
# Text side (points 1 to 7)
# =============================================================================================

GOOD = in_main("""\
    d = Device(name="R1", ip=10.20.30.101, platform="iosxe")
    port = "Gi1"
    change on d revert_after 5min:
        apply:
            interface {port}
             ip address 10.20.30.1 255.255.255.0
        rollback:
            default interface {port}
        verify:
            "up" in show("ip interface brief")
    with ssh(d) as s:
        change on s:
            apply:
                interface {port}
            rollback:
                default interface {port}
            verify:
                "up" in show("ip interface brief")
    """)


def test_p1_device_and_session_targets_build(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": GOOD})
    assert b.ok and not where(b, "warning"), show(b)


@pytest.mark.parametrize("target", ['"R1"', "5", "10.20.30.101"])
def test_p1_other_targets_refused_on_the_header(tmp_path: Path, target: str) -> None:
    assert _errors(tmp_path, in_main(f"""\
        x = 1
        change on {target}:
            apply:
                interface Gi1
            rollback:
                default interface Gi1
            verify:
                x == 1
        """)) == {("main.bogo", 6)}


def test_p2_braces_errors_on_their_lines(tmp_path: Path) -> None:
    assert _errors(tmp_path, in_main("""\
        d = Device(name="R1", ip=10.20.30.101, platform="iosxe")
        port = "Gi1"
        change on d:
            apply:
                interface {port
                description a } b
            rollback:
                description {}
            verify:
                port == "Gi1"
        """)) == {("main.bogo", 9), ("main.bogo", 10), ("main.bogo", 12)}


def test_p2_inserted_values_are_type_checked(tmp_path: Path) -> None:
    assert _errors(tmp_path, in_main("""\
        d = Device(name="R1", ip=10.20.30.101, platform="iosxe")
        rate = 20Mbps
        change on d:
            apply:
                interface {no_such_name}
                bandwidth {1.5}
                description {rate}
            rollback:
                default interface Gi1
            verify:
                rate == 20Mbps
        """)) == {("main.bogo", 9), ("main.bogo", 10), ("main.bogo", 11)}


def test_p3_allowed_kinds_build(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        d = Device(name="R1", ip=10.20.30.101, platform="iosxe")
        name = "Gi1"
        n = 30
        a = 10.20.30.1
        net = 10.20.30.0/24
        ifa = 10.20.30.1/24
        mac = 00:1a:2b:3c:4d:5e
        port = intf"Gi1/0/24"
        vl = vlan"10-20,30"
        change on d:
            apply:
                interface {name} {n} {a} {net} {ifa} {mac} {port} {vl}
            rollback:
                default interface {port}
            verify:
                n == 30
        """)})
    assert b.ok, show(b)


def test_p3_secret_refused_on_its_line(tmp_path: Path) -> None:
    assert _errors(tmp_path, in_main("""\
        d = Device(name="R1", ip=10.20.30.101, platform="iosxe")
        key = Secret("example")
        change on d:
            apply:
                interface Gi1
                 authentication key {key}
            rollback:
                default interface Gi1
            verify:
                1 == 1
        """)) == {("main.bogo", 10)}


def _block(sections: str) -> str:
    """A program whose change header is on line 6 (in_main puts body line k on line k + 4)."""
    body = "".join("    " + s if s.strip() else s for s in code(sections).splitlines(keepends=True))
    return in_main(DEV + "change on d:\n" + body)


@pytest.mark.parametrize("sections, lines", [
    # no rollback
    ("""\
        apply:
            interface Gi1
        verify:
            1 == 1
    """, {6}),
    # an empty rollback
    ("""\
        apply:
            interface Gi1
        rollback:
        verify:
            1 == 1
    """, {6}),
    # an empty rollback at the end
    ("""\
        apply:
            interface Gi1
        rollback:
    """, {6}),
    # no apply section
    ("""\
        rollback:
            default interface Gi1
        verify:
            1 == 1
    """, {6}),
    # an empty apply
    ("""\
        apply:
        rollback:
            default interface Gi1
    """, {6}),
])
def test_p4_missing_parts_refused(tmp_path: Path, sections: str, lines: set[int]) -> None:
    text = _block(sections)
    assert _errors(tmp_path, text) == {("main.bogo", n) for n in lines}, text


@pytest.mark.parametrize("sections, allowed", [
    # rollback before apply: the header or the misplaced section
    ("""\
        rollback:
            default interface Gi1
        apply:
            interface Gi1
        verify:
            1 == 1
    """, {6, 7, 9}),
    # verify before rollback
    ("""\
        apply:
            interface Gi1
        verify:
            1 == 1
        rollback:
            default interface Gi1
    """, {6, 9, 11}),
    # a section twice
    ("""\
        apply:
            interface Gi1
        rollback:
            default interface Gi1
        apply:
            interface Gi2
        verify:
            1 == 1
    """, {11}),
    # another line at section level, in the middle
    ("""\
        apply:
            interface Gi1
        print("hello")
        rollback:
            default interface Gi1
        verify:
            1 == 1
    """, {9}),
    # another line at section level, first
    ("""\
        print("hello")
        apply:
            interface Gi1
        rollback:
            default interface Gi1
        verify:
            1 == 1
    """, {6, 7}),
    # a misspelt section
    ("""\
        apply:
            interface Gi1
        rollbak:
            default interface Gi1
        verify:
            1 == 1
    """, {6, 9}),
])
def test_p4_order_and_stray_lines_refused(tmp_path: Path, sections: str, allowed: set[int]) -> None:
    text = _block(sections)
    got = _errors(tmp_path, text)
    assert got and got <= {("main.bogo", n) for n in allowed}, (got, text)


def test_p4_no_verify_warns_and_runs(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    _save(folder, "R1", "show running-config", RUN_CFG)
    text = in_main(DEV + code("""\
        change on d:
            apply:
                interface Gi1
            rollback:
                default interface Gi1
        print("after")
        """))
    b = make_build(tmp_path, {"main.bogo": text})
    assert b.ok, show(b)
    assert where(b, "warning") == {("main.bogo", 6)}, show(b)
    rec = tmp_path / "rec.csv"
    p = _run(tmp_path, {"BOGO_REPLAY": str(folder), "BOGO_RECORD": str(rec)})
    assert p.returncode == 0 and _lines(p.stdout) == ["after"], p.stdout + p.stderr
    assert [r["command"] for r in _record(rec)] == ["show running-config", "[apply] interface Gi1"]


@pytest.mark.parametrize("body, lines", [
    ("""\
        retry 3:
            change on d:
                apply:
                    interface Gi1
                rollback:
                    default interface Gi1
                verify:
                    1 == 1
    """, {6, 7}),
    ("""\
        retry 2 every 1s:
            if 1 == 1:
                change on d:
                    apply:
                        interface Gi1
                    rollback:
                        default interface Gi1
    """, {6, 8}),
])
def test_p5_change_inside_retry_refused(tmp_path: Path, body: str, lines: set[int]) -> None:
    got = _errors(tmp_path, in_main(DEV + code(body)))
    assert got and got <= {("main.bogo", n) for n in lines}, got


def test_p7_verify_type_error_on_its_line(tmp_path: Path) -> None:
    assert _errors(tmp_path, in_main("""\
        d = Device(name="R1", ip=10.20.30.101, platform="iosxe")
        change on d:
            apply:
                interface Gi1
            rollback:
                default interface Gi1
            verify:
                "up" in show("ip interface brief")
                "up" in show(5)
        """)) == {("main.bogo", 13)}


# =============================================================================================
# Run side, whole programs on saved outputs (points 2, 6, 10, 11, 12, 13)
# =============================================================================================

def test_p2_p6_p10_p12_replay_sends_text_as_written(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    _save(folder, "R1", "show running-config", RUN_CFG)
    _save(folder, "R1", "show interfaces description", "Gi1  up  up  MTN uplink\n")
    _save(folder, "R2", "show interfaces description", "Gi1  up  up  Camtel\n")
    rec = tmp_path / "rec.csv"
    p = _build_run(tmp_path, in_main("""\
        d = Device(name="R1", ip=10.20.30.101, platform="iosxe")
        port = "Gi1"
        vid = 30
        carrier = "MTN"
        change on d:
            apply:
                interface {port}
                 description 20Mbps link {{lab}}
                 ip address 10.20.30.1 255.255.255.0
                 switchport access vlan {vid}
            rollback:
                interface {port}
                 no ip address
            verify:
                carrier in show("interfaces description")
                "MTN" in show("show interfaces description")
        print("done")
        """), {"BOGO_REPLAY": str(folder), "BOGO_RECORD": str(rec), "BOGO_NOW": "2026-11-16T03:00:00+01:00"})
    assert p.returncode == 0 and _lines(p.stdout) == ["done"], p.stdout + p.stderr
    rows = _record(rec)
    assert [r["command"] for r in rows] == [
        "show running-config",
        "[apply] interface Gi1",
        "[apply]  description 20Mbps link {lab}",
        "[apply]  ip address 10.20.30.1 255.255.255.0",
        "[apply]  switchport access vlan 30",
        "show interfaces description",
        "show interfaces description",
    ], rows
    assert all(r["ok"] == "True" for r in rows) and all(r["device"] == "R1" for r in rows)
    assert not (tmp_path / "src" / "backups").exists(), "a backup was written in replay"


def test_p6_p10_replay_false_verify_rolls_back(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    _save(folder, "R1", "show running-config", RUN_CFG)
    _save(folder, "R1", "show interfaces description", "Gi1  up  up  Camtel\n")
    rec = tmp_path / "rec.csv"
    p = _build_run(tmp_path, in_main("""\
        d = Device(name="R1", ip=10.20.30.101, platform="iosxe")
        try:
            change on d:
                apply:
                    interface Gi1
                     description MTN
                rollback:
                    interface Gi1
                     description Camtel
                verify:
                    "MTN" in show("interfaces description")
                    1 // 0 == 0
        except ChangeError as e:
            print("failed", e.device, e.rolled_back)
        """), {"BOGO_REPLAY": str(folder), "BOGO_RECORD": str(rec)})
    assert p.returncode == 0 and _lines(p.stdout) == ["failed R1 True"], p.stdout + p.stderr
    assert [(r["command"], r["ok"]) for r in _record(rec)] == [
        ("show running-config", "True"),
        ("[apply] interface Gi1", "True"),
        ("[apply]  description MTN", "True"),
        ("show interfaces description", "True"),
        ("[rollback] interface Gi1", "True"),
        ("[rollback]  description Camtel", "True"),
    ]


def test_p12_replay_backup_needs_saved_running_config(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    (folder / "R1").mkdir(parents=True)
    rec = tmp_path / "rec.csv"
    p = _build_run(tmp_path, in_main(DEV + code("""\
        change on d:
            apply:
                interface Gi1
            rollback:
                default interface Gi1
            verify:
                1 == 1
        print("after")
        """)), {"BOGO_REPLAY": str(folder), "BOGO_RECORD": str(rec)})
    assert p.returncode != 0 and "after" not in p.stdout
    assert "show_running_config.txt" in p.stderr, p.stderr
    assert not any(r["command"].startswith("[") for r in _record(rec))


def test_p11_dry_run_prints_sends_nothing_and_goes_on(tmp_path: Path) -> None:
    folder = tmp_path / "empty"  # nothing saved: opening a session and reading would fail
    folder.mkdir()
    rec = tmp_path / "rec.csv"
    p = _build_run(tmp_path, in_main("""\
        d = Device(name="R1", ip=10.20.30.101, platform="iosxe")
        zero = 0
        print("before")
        change on d revert_after 5min:
            apply:
                interface Gi1
                 description 20Mbps link
            rollback:
                default interface Gi1
            verify:
                1 // zero == 0
                "x" in show("version")
        print("after")
        only between time"02:00" and time"04:00" WAT:
            print("inside")
        print("end")
        """), {"BOGO_DRY": "1", "BOGO_REPLAY": str(folder), "BOGO_RECORD": str(rec),
               "BOGO_NOW": "2026-11-16T12:00:00+01:00"})
    assert p.returncode == 0, p.stdout + p.stderr
    out = _lines(p.stdout)
    assert out[0] == "before" and out[1] == "DRY RUN: change on R1. Nothing is sent."
    text = p.stdout
    assert "interface Gi1" in text and "description 20Mbps link" in text and "default interface Gi1" in text
    assert text.index("description 20Mbps link") < text.index("default interface Gi1")
    assert "after" in out and "end" in out and "inside" not in out
    window = [s for s in out[out.index("after"):] if s.startswith("DRY RUN")]
    assert len(window) == 1, out
    assert _record(rec) == []


def test_p13_parallel_one_failure_does_not_stop_the_others(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    for name, desc in (("R1", "MTN"), ("R2", "Camtel"), ("R3", "MTN")):
        _save(folder, name, "show running-config", RUN_CFG)
        _save(folder, name, "show interfaces description", f"Gi1  up  up  {desc}\n")
    rec = tmp_path / "rec.csv"
    p = _build_run(tmp_path, in_main("""\
        devs: list[Device] = [Device(name="R1", ip=10.20.30.101, platform="iosxe"),
                              Device(name="R2", ip=10.20.30.102, platform="ios"),
                              Device(name="R3", ip=10.20.30.103, platform="iosxe")]
        for d in devs parallel 3:
            change on d:
                apply:
                    interface Gi1
                rollback:
                    default interface Gi1
                verify:
                    "MTN" in show("interfaces description")
            print("done", d.name)
        for f in last_failures():
            print("failed", f.item, f.kind)
        """), {"BOGO_REPLAY": str(folder), "BOGO_RECORD": str(rec)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["done R1", "done R3", "failed R2 ChangeError"], p.stdout
    rolled = [r["device"] for r in _record(rec) if r["command"].startswith("[rollback]")]
    assert rolled == ["R2"]


# =============================================================================================
# Run side, in-process with a fake transport (points 7 to 10, 12, 14, 15)
# =============================================================================================

def test_p7_success_order_and_record(live: Live) -> None:
    _change(R1, [UP])
    assert live.log == [
        ("send", "show running-config"),
        ("config", tuple(APPLY), ""),
        ("send", "show ip interface brief"),
        ("close",),
    ]
    assert _rec() == [("show running-config", True), ("[apply] interface GigabitEthernet1", True),
                      ("[apply]  description new", True), ("show ip interface brief", True)]


def test_p12_backup_written_beside_the_program(live: Live, tmp_path: Path) -> None:
    _change(R1, [UP])
    files = list((tmp_path / "backups").glob("*.cfg"))
    assert len(files) == 1, files
    assert re.fullmatch(r"R1_.*\.cfg", files[0].name) and "20261116" in files[0].name
    assert "0200" in files[0].name  # 03:00 WAT is 02:00 UTC
    assert files[0].read_text(encoding="utf-8") == RUN_CFG


def test_p7_false_verify_rolls_back_and_stops_the_verify(live: Live) -> None:
    later: list[str] = []

    def second(show: Callable[[str], Any]) -> bool:
        later.append("ran")
        return True

    with pytest.raises(ChangeError) as e:
        _change(R1, [UP, (lambda show: "MTN" in show("interfaces description"), "mtn"), (second, "second")])
    assert e.value.device == "R1" and e.value.rolled_back is True
    assert later == []
    assert live.log == [
        ("send", "show running-config"),
        ("config", tuple(APPLY), ""),
        ("send", "show ip interface brief"),
        ("send", "show interfaces description"),
        ("config", tuple(ROLLBACK), ""),
        ("close",),
    ]
    assert [c for c, _ in _rec()][-2:] == ["[rollback] interface GigabitEthernet1", "[rollback]  description old"]


def test_p7_raising_verify_rolls_back(live: Live) -> None:
    def boom(show: Callable[[str], Any]) -> bool:
        raise KeyError("no such row")

    with pytest.raises(ChangeError) as e:
        _change(R1, [(boom, "boom"), UP])
    assert e.value.rolled_back is True
    assert ("config", tuple(ROLLBACK), "") in live.log
    assert ("send", "show ip interface brief") not in live.log


def test_p7_p10_refused_apply_rolls_back_without_verify(live: Live) -> None:
    live.answer = lambda line, n: "% Invalid input detected" if (line, n) == (APPLY[0], 1) else ""
    checked: list[int] = []
    with pytest.raises(ChangeError) as e:
        _change(R1, [(lambda show: bool(checked.append(1)) or True, "x")])
    assert e.value.rolled_back is True and checked == []
    assert [c[0] for c in live.log] == ["send", "config", "config", "close"]
    assert live.log[2] == ("config", tuple(ROLLBACK), "")
    rec = device.record()
    applied = [r for r in rec if r.command.startswith("[apply]")]
    assert applied and not applied[0].ok and "Invalid input" in applied[0].error
    assert [r.ok for r in rec if r.command.startswith("[rollback]")] == [True, True]


def test_p7_session_lost_rollback_not_sent_no_timer(live: Live) -> None:
    def fail(call: tuple[Any, ...]) -> BaseException | None:
        if call == ("send", "show ip interface brief") or call == ("line", ROLLBACK[0], 2):
            return ConnectionError("session closed by the device")
        return None

    live.fail = fail
    with pytest.raises(ChangeError) as e:
        _change(R1, [UP])
    msg = str(e.value)
    assert e.value.rolled_back is False and e.value.device == "R1"
    assert "the rollback was not completed (session closed by the device): 0 of 2 rollback lines" in msg.lower()  # the first rollback line was written when the session failed: DESIGN.md 90.35 point 7
    assert "no timer" in msg.lower()
    assert "\u2014" not in msg
    assert [r.ok for r in device.record() if r.command.startswith("[rollback]")] == [False, False]


def test_p7_p8_rollback_not_sent_says_the_timer_will_undo(live: Live) -> None:
    live.fail = lambda call: (ConnectionError("lost") if call in (("send", "show ip interface brief"),
                                                                 ("line", ROLLBACK[0], 2)) else None)
    with pytest.raises(ChangeError) as e:
        _change(R1, [UP], revert=Duration(10, "min"))
    msg = str(e.value)
    assert e.value.rolled_back is False and "the rollback was not completed (lost): 0 of 2" in msg.lower()  # the first rollback line was written when the session failed: DESIGN.md 90.35 point 7
    assert "timer" in msg.lower() and "10" in msg and "no timer" not in msg.lower()


@pytest.mark.parametrize("dur, minutes", [
    (Duration(5, "min"), 5), (Duration(90, "s"), 2), (Duration(61, "s"), 2), (Duration(1, "min"), 1),
    (Duration(1, "h"), 60),
])
def test_p8_revert_timer_and_confirm(live: Live, dur: Duration, minutes: int) -> None:
    _change(R1, [UP], revert=dur)
    assert live.log == [
        ("send", "show running-config"),
        ("config", tuple(APPLY), f"configure terminal revert timer {minutes}"),
        ("send", "show ip interface brief"),
        ("confirm", "configure confirm"),
        ("close",),
    ]
    assert ("[confirm] configure confirm", True) in _rec()


def test_p8_confirm_after_a_rollback_that_worked(live: Live) -> None:
    with pytest.raises(ChangeError) as e:
        _change(R1, [(lambda show: False, "False")], revert=Duration(5, "min"))
    assert e.value.rolled_back is True
    assert live.log[-3:] == [("config", tuple(ROLLBACK), ""), ("confirm", "configure confirm"), ("close",)]


def test_p8_no_confirm_without_timer(live: Live) -> None:
    _change(R1, [UP])
    assert ("confirm", "configure confirm") not in live.log


def test_p8_dry_run_shows_the_timer_lines(live: Live, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    """DESIGN.md 81.2 point 5: the two lines of the timer, in their place. Without a timer, as before."""
    monkeypatch.setenv("BOGO_DRY", "1")
    _change(R1, [UP], revert=Duration(2, "min"))
    assert capsys.readouterr().out.splitlines() == [
        "DRY RUN: change on R1. Nothing is sent.",
        "  apply:", "    configure terminal revert timer 2", "    interface GigabitEthernet1", "     description new",
        "  confirm:", "    configure confirm",
        "  rollback:", "    interface GigabitEthernet1", "     description old"]
    _change(R1, [UP])
    assert capsys.readouterr().out.splitlines() == [
        "DRY RUN: change on R1. Nothing is sent.",
        "  apply:", "    interface GigabitEthernet1", "     description new",
        "  rollback:", "    interface GigabitEthernet1", "     description old"]
    assert live.log == [] and device.record() == []


@pytest.mark.parametrize("platform, dur", [
    ("asa", Duration(5, "min")), ("nxos", Duration(5, "min")),
    ("iosxe", Duration(59, "s")), ("ios", Duration(500, "ms")),
])
def test_p8_bad_revert_after_refused_before_sending(live: Live, platform: str, dur: Duration) -> None:
    d = Device(name="R1", ip=IP("10.20.30.101"), platform=platform)
    with pytest.raises(ValueError):
        _change(d, [UP], revert=dur)
    assert live.log == [] and live.opened == 0 and device.record() == []


@pytest.mark.parametrize("platform", ["ios", "iosxe", "asa", "nxos"])
def test_p9_supported_platforms(live: Live, platform: str) -> None:
    _change(Device(name="R1", ip=IP("10.20.30.101"), platform=platform), [UP])
    assert ("config", tuple(APPLY), "") in live.log


@pytest.mark.parametrize("platform", ["aireos", "netmiko:juniper_junos"])
def test_p9_other_platforms_refused(live: Live, platform: str) -> None:
    d = Device(name="R1", ip=IP("10.20.30.101"), platform=platform)
    with pytest.raises(ValueError):
        _change(d, [UP])
    assert live.log == [] and live.opened == 0 and device.record() == []


def test_p14_stopped_during_verify_rolls_back(live: Live) -> None:
    def stop(show: Callable[[str], Any]) -> bool:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _change(R1, [(stop, "stop")])
    assert ("config", tuple(ROLLBACK), "") in live.log


def test_p14_stopped_during_apply_rolls_back(live: Live) -> None:
    live.fail = lambda call: KeyboardInterrupt() if call == ("line", APPLY[0], 1) else None
    with pytest.raises(KeyboardInterrupt):
        _change(R1, [UP])
    assert ("config", tuple(ROLLBACK), "") in live.log
    assert ("send", "show ip interface brief") not in live.log


def test_p14_stopped_during_apply_rolls_back_without_verify(live: Live) -> None:
    live.fail = lambda call: KeyboardInterrupt() if call == ("line", APPLY[0], 1) else None
    with pytest.raises(KeyboardInterrupt):
        _change(R1, None)
    assert ("config", tuple(ROLLBACK), "") in live.log


def test_p15_session_target_stays_open(live: Live) -> None:
    s = device.ssh(R1)
    _change(s, [UP])
    with pytest.raises(ChangeError):
        _change(s, [(lambda show: False, "False")])
    assert ("close",) not in live.log and live.opened == 1
    s.show("version")  # still usable
    assert live.log[-1] == ("send", "show version")


def test_p15_device_target_closes_its_session_also_on_failure(live: Live) -> None:
    _change(R1, [UP])
    with pytest.raises(ChangeError):
        _change(R1, [(lambda show: False, "False")])
    assert live.log.count(("close",)) == 2 and live.opened == 2


# --- more text cases -------------------------------------------------------------------------

def test_p2_quotes_hash_and_backslash_sent_as_written(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    _save(folder, "R1", "show running-config", RUN_CFG)
    rec = tmp_path / "rec.csv"
    p = _build_run(tmp_path, in_main("""\
        def push(d: Device, text: str) -> None:
            change on d:  # a note on the header
                apply:
                    banner motd ^C "lab" #1 C:\\cfg 'x' ^C
                    description {text} 5s 2.5dB
                rollback:
                    no banner motd
                verify:
                    # a note in verify
                    text == "MTN"
        push(Device(name="R1", ip=10.20.30.101, platform="iosxe"), "MTN")
        print("done")
        """), {"BOGO_REPLAY": str(folder), "BOGO_RECORD": str(rec)})
    assert p.returncode == 0 and _lines(p.stdout) == ["done"], p.stdout + p.stderr
    assert [r["command"] for r in _record(rec)][1:] == [
        "[apply] banner motd ^C \"lab\" #1 C:\\cfg 'x' ^C",
        "[apply] description MTN 5s 2.5dB",
    ]


@pytest.mark.parametrize("value", ["5", "20Mbps", '"5min"'])
def test_p8_revert_after_must_be_a_duration(tmp_path: Path, value: str) -> None:
    assert _errors(tmp_path, in_main(DEV + code(f"""\
        change on d revert_after {value}:
            apply:
                interface Gi1
            rollback:
                default interface Gi1
            verify:
                1 == 1
        """))) == {("main.bogo", 6)}


# --- DESIGN.md 90.35 point 6: a ChangeError reaches the engineer once, in each of the three ways --

_FAILING = """\
d = Device(name="R1", ip=10.20.30.101, platform="iosxe")
change on d:
    apply:
        interface Gi1
    rollback:
        default interface Gi1
    verify:
        1 // 0 == 0
"""


@pytest.mark.parametrize("way", ["run", "caught", "test"])
def test_a_change_error_reaches_the_engineer_once(tmp_path: Path, way: str) -> None:
    folder = tmp_path / "replay"
    _save(folder, "R1", "show running-config", RUN_CFG)
    env = {"BOGO_REPLAY": str(folder)}
    if way == "run":
        p = _build_run(tmp_path, in_main(_FAILING), env)
    elif way == "caught":
        p = _build_run(tmp_path, in_main("try:\n" + textwrap.indent(_FAILING, "    ") +
                                         "except ChangeError as e:\n    print(e)\n"), env)
    else:
        top = "class TestChange:\n    def test_it(self) -> None:\n" + textwrap.indent(_FAILING, "        ")
        b = make_build(tmp_path, {"main.bogo": in_main("pass\n", top=top)})
        assert b.ok, show(b)
        full = {k: v for k, v in os.environ.items() if not k.startswith("BOGO_")}
        full.update(env, PYTHONPATH=os.pathsep.join(filter(None, [str(PROJECT), os.environ.get("PYTHONPATH")])),
                    PYTHONIOENCODING="utf-8")
        root = tmp_path / "src"
        p = subprocess.run([sys.executable, "-m", "bogolang._test", str(root), str(tmp_path / "gen"),
                            str(tmp_path / "totals"), "", str(root / "main.bogo")], cwd=tmp_path, env=full,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120)
    said = p.stdout + p.stderr
    assert said.count("The change on R1 failed: the verify line") == 1, said
