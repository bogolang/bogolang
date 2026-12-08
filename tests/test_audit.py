"""Audit rules (DESIGN.md 21.2), written from the group B contract, not the code.

Nothing here connects anywhere. Whole programs run with a configs folder or with BOGO_REPLAY.
The live steps (point 9) run in-process: bogolang.device.ssh is replaced by a fake transport.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from conftest import PROJECT, code, in_main, make_build, show, where

from bogolang import audit as audit_mod
from bogolang import device
from bogolang.audit import AuditResult, __bogo_add_rule__, __bogo_expect__, audit
from bogolang.device import Device, Session
from bogolang.net import IP

CFG_R1 = ("hostname R1\n!\nservice password-encryption\n!\nline vty 0 4\n transport input ssh\n!\n"
          "interface GigabitEthernet1\n description uplink\n!\nend\n")
CFG_R2 = ("hostname R2\n!\nline vty 0 4\n transport input telnet\n!\n"
          "interface GigabitEthernet1\n description uplink\n!\nend\n")
DEVS = code("""\
    r1 = Device(name="R1", ip=10.20.30.101, platform="iosxe", role="router")
    r2 = Device(name="R2", ip=10.20.30.102, platform="iosxe", role="switch")
    devices: list[Device] = [r1, r2]
    """)


# --- helpers -----------------------------------------------------------------------------------

def _main(body: str, top: str = "") -> str:
    """A class-form program: the devices, then body, all in Main.main. Line k of body is line k + 7."""
    return in_main(DEVS + code(body), top)


def _configs(tmp_path: Path, files: dict[str, str] | None = None) -> str:
    folder = tmp_path / "cfgs"
    folder.mkdir(exist_ok=True)
    for name, text in (files if files is not None else {"R1": CFG_R1, "R2": CFG_R2}).items():
        (folder / f"{name}.cfg").write_text(text, encoding="utf-8")
    return folder.as_posix()


def _save(folder: Path, name: str, command: str, text: str) -> None:
    p = folder / name
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{device._slug(command)}.txt").write_text(text, encoding="utf-8")


def _run(tmp_path: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    root, gen = tmp_path / "src", tmp_path / "gen"
    full = {k: v for k, v in os.environ.items()
            if k not in ("BOGO_NOW", "BOGO_YES", "BOGO_DRY", "BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_RECORD")}
    full["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), full.get("PYTHONPATH")]))
    full["PYTHONIOENCODING"] = "utf-8"
    full.update(env or {})
    return subprocess.run(
        [sys.executable, "-m", "bogolang._exec", str(root), str(gen), str(root / "main.bogo")],
        cwd=tmp_path, env=full, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120)


def _build_run(tmp_path: Path, files: dict[str, str] | str,
               env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Build (it must pass the checker), then run. Every program here uses configs= or BOGO_REPLAY."""
    if isinstance(files, str):
        files = {"main.bogo": files}
    assert "configs=" in files["main.bogo"] or "BOGO_REPLAY" in (env or {}), "the hard rule: never a live session"
    b = make_build(tmp_path, files)
    assert b.ok, show(b)
    return _run(tmp_path, env)


def _lines(out: str) -> list[str]:
    return [s.strip() for s in out.splitlines() if s.strip()]


def _errors(tmp_path: Path, files: dict[str, str] | str) -> set[tuple[str, int]]:
    if isinstance(files, str):
        files = {"main.bogo": files}
    b = make_build(tmp_path, files)
    assert not b.ok, "the checker let this through:\n" + files["main.bogo"]
    return where(b)


# =============================================================================================
# Point 1: the three names, and the program's own functions and variables
# =============================================================================================

def test_p1_device_config_and_program_names(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    # the rule stands in the class body and reaches the class's own field and method (DESIGN.md 56.4)
    p = _build_run(tmp_path, code(f"""\
        edition 2027
        class Main:
            wanted: str = "hostname"

            @staticmethod
            def mentions(c: Config, word: str) -> bool:
                return any(word in line for line in c.lines)

            rule "names" for dev:
                dev.name in config.text
                Main.mentions(config, Main.wanted)
                config.lines[0] == "hostname " + dev.name
                isinstance(config, Config)

            @staticmethod
            def main(args: list[str]) -> None:
                r1 = Device(name="R1", ip=10.20.30.101, platform="iosxe", role="router")
                r2 = Device(name="R2", ip=10.20.30.102, platform="iosxe", role="switch")
                devices: list[Device] = [r1, r2]
                result = audit(devices, configs="{folder}")
                print([(r.device, r.rule, r.passed, r.detail) for r in result.rows])
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["[('R1', 'names', True, ''), ('R2', 'names', True, '')]"], p.stdout


def test_p1_show_runs_on_that_device_in_replay(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    for name, cfg, state in (("R1", CFG_R1, "up"), ("R2", CFG_R2, "down")):
        _save(folder, name, "show running-config", cfg)
        _save(folder, name, "show ip interface brief", f"Gi1  10.20.30.1  YES  {state}  {state}\n")
    p = _build_run(tmp_path, _main("""\
        rule "uplink up" for d:
            "up" in show("ip interface brief")

        result = audit(devices)
        print([(r.device, r.passed, r.detail) for r in result.rows])
        """), {"BOGO_REPLAY": str(folder)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == [
        """[('R1', True, ''), ('R2', False, '"up" in show("ip interface brief")')]"""], p.stdout


# =============================================================================================
# Point 2: one test per line, checked before the run
# =============================================================================================

@pytest.mark.parametrize("bad", ["config.lines", "config.text", "d.name", "[1, 2]", "len(config.lines)"])
def test_p2_a_line_that_is_not_true_or_false_is_refused_on_its_line(tmp_path: Path, bad: str) -> None:
    assert _errors(tmp_path, _main(f"""\
        rule "r" for d:
            config.has("hostname")
            {bad}
        """)) == {("main.bogo", 10)}


def test_p2_a_block_inside_a_rule_is_refused(tmp_path: Path) -> None:
    errs = _errors(tmp_path, _main("""\
        rule "r" for d:
            config.has("hostname")
            if d.role == "router":
                config.has("line vty")
        """))
    assert ("main.bogo", 10) in errs and errs <= {("main.bogo", 10), ("main.bogo", 11)}, errs


def test_p2_a_line_indented_deeper_is_refused(tmp_path: Path) -> None:
    assert _errors(tmp_path, _main("""\
        rule "r" for d:
            config.has("hostname")
                config.has("line vty")
        """)) == {("main.bogo", 10)}


def test_p2_a_rule_with_no_test_is_refused(tmp_path: Path) -> None:
    assert _errors(tmp_path, _main("""\
        rule "empty" for d:
            # only a comment
        print("after")
        """)) == {("main.bogo", 8)}


def test_p2_comment_lines_are_allowed_and_not_tests(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, _main(f"""\
        rule "commented" for d:
            # the hostname first
            config.has("hostname")

            # then the end
            config.has("end")
        result = audit(devices, configs="{folder}")
        print(result.passed, len(result.rows))
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["True 2"], p.stdout


def test_p2_a_test_with_a_trailing_comment(tmp_path: Path) -> None:
    """A Python line may end with a comment; the test before it is still one test."""
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, _main(f"""\
        rule "trailing" for d:
            config.has("no such line")  # R1 and R2 both lack it
        result = audit(devices, configs="{folder}")
        print([r.detail for r in result.rows])
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout)[0].startswith("""['config.has("no such line")"""), p.stdout


# =============================================================================================
# Point 3: where
# =============================================================================================

def test_p3_where_limits_the_rule_and_gives_no_row_for_others(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, _main(f"""\
        kind = "router"
        rule "routers only" for d where d.role == kind:
            config.has("service password-encryption")
        rule "everyone" for d:
            config.has("hostname")
        result = audit(devices, configs="{folder}")
        print([(r.device, r.rule) for r in result.rows])
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["[('R1', 'routers only'), ('R1', 'everyone'), ('R2', 'everyone')]"], p.stdout


# =============================================================================================
# Point 4: AuditResult, order, printing
# =============================================================================================

def test_p4_rows_in_device_order_then_rule_order_failed_passed_truthy(tmp_path: Path) -> None:
    folder = _configs(tmp_path, {"R1": CFG_R1, "R2": CFG_R2, "R3": CFG_R1.replace("R1", "R3")})
    p = _build_run(tmp_path, _main(f"""\
        r3 = Device(name="R3", ip=10.20.30.103, platform="iosxe")
        rule "zeta" for d:
            config.has("hostname")
        rule "alpha" for d:
            config.has("service password-encryption")
        result = audit([r2, r3, r1], configs="{folder}")
        print([(r.device, r.rule, r.passed) for r in result.rows])
        print([(r.device, r.rule) for r in result.failed])
        print(result.passed, bool(result), isinstance(result, AuditResult))
        print(all(isinstance(r, AuditRow) for r in result.rows))
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == [
        "[('R2', 'zeta', True), ('R2', 'alpha', False), ('R3', 'zeta', True), ('R3', 'alpha', True), "
        "('R1', 'zeta', True), ('R1', 'alpha', True)]",
        "[('R2', 'alpha')]",
        "False False True",
        "True",
    ], p.stdout


def test_p4_all_passed_is_truthy(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, _main(f"""\
        rule "host" for d:
            config.has("hostname")
        result = audit(devices, configs="{folder}")
        if result:
            print("ok", result.passed, len(result.failed))
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["ok True 0"], p.stdout


def test_p4_printed_table(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, _main(f"""\
        rule "encrypted" for d:
            config.has("service password-encryption")
        result = audit(devices, configs="{folder}")
        print(result)
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    out = _lines(p.stdout)
    assert out[0].split() == ["device", "rule", "result", "detail"], p.stdout
    assert out[1].startswith("R1") and "encrypted" in out[1] and out[1].split()[-1] != "", p.stdout
    assert out[2].startswith("R2") and 'config.has("service password-encryption")' in out[2], p.stdout
    assert out[-1] == "1 of 2 failed", p.stdout


def test_p4_no_rule_prints_the_sentence(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, _main(f"""\
        result = audit(devices, configs="{folder}")
        print(result)
        print(result.passed, len(result.rows))
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["No rule was run.", "True 0"], p.stdout


# =============================================================================================
# Point 5: the detail
# =============================================================================================

def test_p5_detail_is_first_false_test_as_written_and_later_tests_are_not_run(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, _main(f"""\
        def noisy(name: str) -> bool:
            print("ran", name)
            return True

        rule "order" for d where d.name == "R2":
            config.has(  "hostname" )
            not  any(v.has("transport input telnet") for v in config.section("line vty"))
            noisy(d.name)
        result = audit(devices, configs="{folder}")
        print(repr(result.rows[0].detail))
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == [
        """'not  any(v.has("transport input telnet") for v in config.section("line vty"))'"""], p.stdout


# =============================================================================================
# Point 6: an error in a test
# =============================================================================================

def test_p6_an_error_fails_that_row_and_the_audit_goes_on(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, _main(f"""\
        rule "breaks" for d:
            1 // (len(d.name) - 2) == 0
        rule "fine" for d:
            config.has("hostname")
        result = audit(devices, configs="{folder}")
        for r in result.rows:
            print(r.device, r.rule, r.passed, "ZeroDivision" in r.detail or "division" in r.detail)
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["R1 breaks False True", "R1 fine True False",
                                "R2 breaks False True", "R2 fine True False"], p.stdout


# =============================================================================================
# Point 7: a device that cannot be read
# =============================================================================================

def test_p7_no_saved_file_fails_all_its_rules_and_goes_on(tmp_path: Path) -> None:
    folder = _configs(tmp_path, {"R2": CFG_R2})
    p = _build_run(tmp_path, _main(f"""\
        rule "a" for d:
            config.has("hostname")
        rule "b" for d:
            config.has("end")
        result = audit(devices, configs="{folder}")
        for r in result.rows:
            print(r.device, r.rule, r.passed, "R1.cfg" in r.detail)
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["R1 a False True", "R1 b False True", "R2 a True False", "R2 b True False"], p.stdout


def test_p7_replay_session_that_cannot_read_fails_its_rules(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    _save(folder, "R2", "show running-config", CFG_R2)
    (folder / "R1").mkdir(parents=True)  # nothing saved for R1: the session cannot read it
    p = _build_run(tmp_path, _main("""\
        rule "a" for d:
            config.has("hostname")
        result = audit(devices)
        for r in result.rows:
            print(r.device, r.passed, len(r.detail) > 0)
        """), {"BOGO_REPLAY": str(folder)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["R1 False True", "R2 True False"], p.stdout


# =============================================================================================
# Point 8: configs mode limits
# =============================================================================================

def test_p8_show_in_configs_mode_fails_with_a_sentence(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, _main(f"""\
        rule "live" for d:
            "up" in show("ip interface brief")
        rule "saved" for d:
            config.has("hostname")
        result = audit(devices, configs="{folder}")
        for r in result.rows:
            print(r.device, r.rule, r.passed, "live device" in r.detail)
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["R1 live False True", "R1 saved True False",
                                "R2 live False True", "R2 saved True False"], p.stdout


def test_p8_missing_configs_folder_is_an_error_at_once(tmp_path: Path) -> None:
    missing = (tmp_path / "nowhere").as_posix()
    p = _build_run(tmp_path, _main(f"""\
        rule "a" for d:
            config.has("hostname")
        print("before")
        result = audit(devices, configs="{missing}")
        print("after")
        """))
    assert p.returncode != 0
    assert _lines(p.stdout) == ["before"], p.stdout
    assert "nowhere" in p.stderr, p.stderr


# =============================================================================================
# Point 9: one read and one session per device (in-process, fake transport)
# =============================================================================================

class FakeTransport:
    def __init__(self, live: Live, name: str) -> None:
        self.live, self.name = live, name

    def send(self, command: str) -> str:
        self.live.sent.append((self.name, command))
        delay = self.live.delay.get(self.name, 0.0)
        if delay:
            time.sleep(delay)
        if command == "show running-config":
            return f"hostname {self.name}\nservice password-encryption\nend\n"
        return "Gi1 up up\n"

    def config(self, lines: list[str], enter: str) -> str:
        raise AssertionError("an audit sent configuration lines")

    def close(self) -> None:
        with self.live.lock:
            self.live.closed.append(self.name)


class Live:
    def __init__(self) -> None:
        self.opened: list[str] = []
        self.closed: list[str] = []
        self.sent: list[tuple[str, str]] = []
        self.fail: set[str] = set()
        self.delay: dict[str, float] = {}
        self.lock = threading.Lock()

    def ssh(self, d: Device, via: Device | None = None) -> Session:
        with self.lock:
            self.opened.append(d.name)
        if d.name in self.fail:
            raise ConnectionError(f"{d.name} did not answer")
        return Session(d, FakeTransport(self, d.name))


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Live:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(audit_mod, "_RULES", [])  # the module keeps the rules of the run

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("a real connection was attempted")

    monkeypatch.setattr(device, "_Live", no_live)
    fake = Live()
    monkeypatch.setattr(device, "ssh", fake.ssh)
    return fake


def _dev(name: str, role: str = "router") -> Device:
    return Device(name=name, ip=IP("10.20.30.101"), platform="iosxe", role=role)


def _rule(name: str, tests: list[tuple[Any, str]], where: Any = None) -> None:
    """What a rewritten rule block does: each test is (lambda d, config, show: value, text)."""
    def run(d: Device, config: Any, show: Any) -> None:
        for test, text in tests:
            __bogo_expect__(test(d, config, show), text)
    __bogo_add_rule__(run, name, where)


def test_p9_one_read_and_one_session_per_device_closed_at_end(live: Live) -> None:
    _rule("a", [(lambda d, c, s: c.has("hostname"), 'config.has("hostname")')])
    _rule("b", [(lambda d, c, s: "up" in s("ip interface brief"), '"up" in show("ip interface brief")')])
    _rule("c", [(lambda d, c, s: d.name in c.text, "d.name in config.text")])
    result = audit([_dev("R1"), _dev("R2")], parallel=1)
    assert result.passed and len(result.rows) == 6, result.rows
    assert sorted(live.opened) == ["R1", "R2"]
    assert sorted(live.closed) == ["R1", "R2"]
    assert sorted(c for c in live.sent if c[1] == "show running-config") == [
        ("R1", "show running-config"), ("R2", "show running-config")]
    assert sorted(live.sent) == sorted([
        ("R1", "show running-config"), ("R1", "show ip interface brief"),
        ("R2", "show running-config"), ("R2", "show ip interface brief")])


def test_p9_device_with_no_rule_is_not_contacted(live: Live) -> None:
    _rule("routers", [(lambda d, c, s: True, "True")], where=lambda d: d.role == "router")
    result = audit([_dev("R1"), _dev("S1", role="switch")])
    assert [(r.device, r.rule) for r in result.rows] == [("R1", "routers")]
    assert live.opened == ["R1"] and live.closed == ["R1"]


def test_p9_session_closed_when_a_test_errors(live: Live) -> None:
    _rule("boom", [(lambda d, c, s: 1 // 0 == 0, "1 // 0 == 0")])
    result = audit([_dev("R1")])
    assert not result.passed and "ZeroDivisionError" in result.rows[0].detail
    assert live.closed == ["R1"]


def test_p7_failed_live_session_fails_all_rules_and_goes_on(live: Live) -> None:
    live.fail = {"R1"}
    _rule("a", [(lambda d, c, s: True, "True")])
    _rule("b", [(lambda d, c, s: True, "True")])
    result = audit([_dev("R1"), _dev("R2")])
    assert [(r.device, r.rule, r.passed) for r in result.rows] == [
        ("R1", "a", False), ("R1", "b", False), ("R2", "a", True), ("R2", "b", True)]
    assert all("did not answer" in r.detail for r in result.failed), result.rows


def test_p6_p7_a_test_error_does_not_stop_the_other_devices(live: Live) -> None:
    _rule("x", [(lambda d, c, s: {}["missing"], 'config_map["missing"]')])  # KeyError
    result = audit([_dev("R1"), _dev("R2")])
    assert [(r.device, r.passed) for r in result.rows] == [("R1", False), ("R2", False)]
    assert all("missing" in r.detail for r in result.rows)


def test_p4_row_order_kept_when_a_where_raises(live: Live) -> None:
    def bad_where(d: Device) -> bool:
        raise KeyError("site")
    _rule("first", [(lambda d, c, s: True, "True")])
    _rule("second", [(lambda d, c, s: True, "True")], where=bad_where)
    result = audit([_dev("R1")])
    assert [r.rule for r in result.rows] == ["first", "second"]


# =============================================================================================
# Point 10: duplicate rule names
# =============================================================================================

def test_p10_two_rules_with_one_name_is_an_error(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    text = _main(f"""\
        rule "same" for d:
            config.has("hostname")
        rule "same" for d:
            config.has("end")
        result = audit(devices, configs="{folder}")
        print("audited", len(result.rows))
        """)
    b = make_build(tmp_path, {"main.bogo": text})
    if b.ok:  # not refused by the checker: it must then stop the run
        p = _run(tmp_path)
        assert p.returncode != 0 and "audited" not in p.stdout, p.stdout + p.stderr
        assert "same" in p.stderr, p.stderr
    else:
        assert ("main.bogo", 10) in where(b) or ("main.bogo", 8) in where(b), show(b)


def test_p10_duplicate_across_an_imported_module(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    files = {
        "checks.bogo": code("""\
            edition 2027
            class Checks:
                rule "same" for d:
                    config.has("hostname")
            """),
        "main.bogo": _main(f"""\
            rule "same" for d:
                config.has("end")
            result = audit(devices, configs="{folder}")
            print("audited", len(result.rows))
            """, top="import checks\n"),
    }
    b = make_build(tmp_path, files)
    if b.ok:
        p = _run(tmp_path)
        assert p.returncode != 0 and "audited" not in p.stdout, p.stdout + p.stderr
        assert "same" in p.stderr, p.stderr
    else:
        assert where(b), show(b)


def test_p10_rules_from_an_imported_module_are_run(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, {
        "checks.bogo": code("""\
            edition 2027
            class Checks:
                rule "from module" for d:
                    config.has("hostname")
            """),
        # both rules stand in a class body: they register when each file is read, the module first
        "main.bogo": code(f"""\
            edition 2027
            import checks

            class Main:
                rule "from main" for d:
                    config.has("end")

                @staticmethod
                def main(args: list[str]) -> None:
                    devices: list[Device] = [Device(name="R1", ip=10.20.30.101, platform="iosxe"),
                                             Device(name="R2", ip=10.20.30.102, platform="iosxe")]
                    result = audit(devices, configs="{folder}")
                    print([(r.device, r.rule) for r in result.rows])
            """),
    })
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == [
        "[('R1', 'from module'), ('R1', 'from main'), ('R2', 'from module'), ('R2', 'from main')]"], p.stdout


# =============================================================================================
# Point 11: parallel
# =============================================================================================

@pytest.mark.parametrize("n", [0, -1])
def test_p11_parallel_below_one_is_an_error(live: Live, n: int) -> None:
    _rule("a", [(lambda d, c, s: True, "True")])
    with pytest.raises(Exception):
        audit([_dev("R1")], parallel=n)
    assert live.opened == []


def test_p11_parallel_below_one_in_a_program(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, _main(f"""\
        rule "a" for d:
            config.has("hostname")
        print("before")
        result = audit(devices, configs="{folder}", parallel=0)
        print("after")
        """))
    assert p.returncode != 0 and _lines(p.stdout) == ["before"], p.stdout + p.stderr


def test_p11_rows_keep_device_order_whatever_finishes_first(live: Live) -> None:
    names = ["R1", "R2", "R3", "R4"]
    live.delay = {"R1": 0.4, "R2": 0.3, "R3": 0.2, "R4": 0.0}
    _rule("a", [(lambda d, c, s: True, "True")])
    _rule("b", [(lambda d, c, s: d.name != "R3", 'd.name != "R3"')])
    result = audit([_dev(n) for n in names], parallel=4)
    assert [(r.device, r.rule) for r in result.rows] == [(n, x) for n in names for x in ("a", "b")]
    assert [r.device for r in result.failed] == ["R3"]


def test_p11_parallel_one_works(live: Live) -> None:
    _rule("a", [(lambda d, c, s: True, "True")])
    assert audit([_dev("R1"), _dev("R2")], parallel=1).passed


# =============================================================================================
# Point 12: replay and the run record
# =============================================================================================

def test_p12_replay_reads_saved_outputs_and_records_each_command(tmp_path: Path) -> None:
    folder = tmp_path / "replay"
    for name, cfg in (("R1", CFG_R1), ("R2", CFG_R2)):
        _save(folder, name, "show running-config", cfg)
        _save(folder, name, "show version", f"Cisco IOS XE {name}\n")
    p = _build_run(tmp_path, _main("""\
        rule "encrypted" for d:
            config.has("service password-encryption")
        rule "xe" for d:
            "IOS XE" in show("version")
        result = audit(devices)
        print([(r.device, r.rule, r.passed) for r in result.rows])
        """), {"BOGO_REPLAY": str(folder), "BOGO_RECORD": "-"})
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == [
        "[('R1', 'encrypted', True), ('R1', 'xe', True), ('R2', 'encrypted', False), ('R2', 'xe', True)]"], p.stdout
    rec = [line.split() for line in _lines(p.stderr)]
    pairs = [(r[0], " ".join(r[1:3])) for r in rec[1:] if r and r[0] in ("R1", "R2")]
    assert sorted(pairs) == sorted([("R1", "show running-config"), ("R1", "show version"),
                                    ("R2", "show running-config"), ("R2", "show version")]), p.stderr


def test_p12_configs_mode_contacts_nothing_and_records_nothing(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, _main(f"""\
        rule "a" for d:
            config.has("hostname")
        result = audit(devices, configs="{folder}")
        print(result.passed)
        """), {"BOGO_RECORD": "-"})
    assert p.returncode == 0 and _lines(p.stdout) == ["True"], p.stdout + p.stderr
    assert "show running-config" not in p.stderr, p.stderr


# =============================================================================================
# Point 13: errors before the run point at the .bogo file and line
# =============================================================================================

def test_p13_errors_in_an_imported_module_point_at_that_file(tmp_path: Path) -> None:
    assert _errors(tmp_path, {
        "checks.bogo": code("""\
            edition 2027
            class Checks:
                x: int = 1
                rule "bad" for d:
                    config.has("hostname")
                    config.lines
            """),
        "main.bogo": in_main("print(checks.Checks.x)\n", top="import checks\n"),
    }) == {("checks.bogo", 6)}


def test_p13_rule_inside_an_indented_block_errors_on_the_right_line(tmp_path: Path) -> None:
    assert _errors(tmp_path, _main("""\
        strict = True
        if strict:
            rule "inner" for d:
                config.has("hostname")
                config.text
        """)) == {("main.bogo", 12)}


# =============================================================================================
# Outside the numbered points: "rule" stays an ordinary name elsewhere (DESIGN.md: new words
# are special only in their own place)
# =============================================================================================

def test_rule_is_still_an_ordinary_name(tmp_path: Path) -> None:
    folder = _configs(tmp_path)
    p = _build_run(tmp_path, _main(f"""\
        rule = "keep"
        print(rule)
        result = audit(devices, configs="{folder}")
        print(result)
        """))
    assert p.returncode == 0, p.stdout + p.stderr
    assert _lines(p.stdout) == ["keep", "No rule was run."], p.stdout
