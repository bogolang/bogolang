"""Strict host keys, step 3b (DESIGN.md 90.45 section 6): the project rule strict_host_keys of
bogo.toml, the check that refuses strict=False under it, the variable BOGO_STRICT_HOST_KEYS that
carries it to the run, and the packed file that carries it. The sessions go to the test servers of
tests/test_host_keys.py on 127.0.0.1, with its false home and its false login store."""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import code

pytest.importorskip("paramiko")
pytest.importorskip("netmiko")

from test_host_keys import D, RSA, direct, guard, jn, known_hosts, line, login_tried, servers  # noqa: E402,F401

from bogolang import _exec, checker, cli, device, pack, packed, project  # noqa: E402
from bogolang.device import HostKeyError, ssh  # noqa: E402
from bogolang.diag import BogoError  # noqa: E402
from bogolang.reader import read_source  # noqa: E402

VAR = "BOGO_STRICT_HOST_KEYS"
TOML = '[project]\nname = "p"\nedition = "2027"\nengine = "3.15"\n'


@pytest.fixture(autouse=True)
def no_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (VAR, "BOGO_REPLAY", "BOGO_DRY"):  # set first, so that the end of the test puts back what was there
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


def make(root: Path, extra: str = "") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "bogo.toml").write_text(TOML + extra + "\n[packages]\n", encoding="utf-8")
    return root


# --- bogo.toml ----------------------------------------------------------------------------------

def test_the_rule_is_read(tmp_path: Path) -> None:
    assert project.load(make(tmp_path / "a", "strict_host_keys = true\n")).strict_host_keys is True
    assert project.load(make(tmp_path / "b", "strict_host_keys = false\n")).strict_host_keys is False
    assert project.load(make(tmp_path / "c")).strict_host_keys is False


@pytest.mark.parametrize("value", ['"yes"', "1", '"true"', "[true]"])
def test_a_rule_that_is_not_a_boolean_is_an_error_at_its_line(tmp_path: Path, value: str) -> None:
    with pytest.raises(BogoError) as e:
        project.load(make(tmp_path, f"strict_host_keys = {value}\n"))
    (d,) = e.value.diags
    assert (d.message, d.hint, d.line) == ("strict_host_keys must be true or false",
                                          "Write strict_host_keys = true, or remove the line.", 5)


def test_save_keeps_the_rule_and_writes_nothing_new_without_it(tmp_path: Path) -> None:
    p = project.load(make(tmp_path / "a", "strict_host_keys = true\n"))
    p.packages["netaddr"] = "*"
    project.save(p)  # what bogo add, bogo remove and bogo engine use do
    assert project.load(p.root).strict_host_keys is True
    q = project.load(make(tmp_path / "b"))
    project.save(q)
    assert "strict_host_keys" not in (q.root / "bogo.toml").read_text(encoding="utf-8")


# --- the check ----------------------------------------------------------------------------------

def refusals(tmp_path: Path, body: str, strict: bool = True) -> list[int]:
    f = tmp_path / "main.bogo"
    f.write_text(code(body), encoding="utf-8")
    src = read_source(f)
    found = [d for d in checker._rules(f, ast.parse(src.text), src, strict) if "strict" in d.message]
    assert all(d.message == "this project checks host keys (strict_host_keys = true in bogo.toml), so "
               "strict=False is refused" and d.hint == "Remove strict=False: every session of this project checks "
               "host keys." for d in found)
    return [d.line for d in found]


SESSIONS = """\
    edition 2027


    class Main:
        @staticmethod
        def main(args: list[str]) -> None:
            sw: Device = Device(name="sw1", ip=192.0.2.11)
            flag: bool = False
            a: Session = ssh(sw, strict=False)
            b: Session = ssh(sw, None, False)
            c: Session = ssh(sw, strict=True)
            d: Session = ssh(sw, strict=flag)
            e: Session = ssh(sw)
            change on ssh(sw, strict=False):
                apply:
                    vlan 30
                rollback:
                    no vlan 30
    """


def test_the_check_refuses_a_written_strict_false(tmp_path: Path) -> None:
    assert refusals(tmp_path, SESSIONS) == [9, 10, 14]
    assert refusals(tmp_path, SESSIONS, strict=False) == []


def test_a_file_with_its_own_ssh_is_not_refused(tmp_path: Path) -> None:
    assert refusals(tmp_path, """\
        edition 2027


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                print(ssh("x", 22, False), ssh("x", strict=False))


        class ssh:
            def __init__(self, name: str, port: int = 22, strict: bool = True) -> None:
                self.name: str = name
        """) == []
    assert refusals(tmp_path, """\
        edition 2027


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                ssh: str = "local"
                print(ssh)
                print(ssh("x", 22, False))
        """) == []  # a name bound inside a method: the call may not be the built-in


def scoped(top: str, before: str = "", other: str = "") -> str:
    """A file whose main calls ssh(sw, strict=False) at line 9 plus the lines of top and before."""
    return ("edition 2027\n" + top + "\n\nclass Main:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
            + before + '        sw: Device = Device(name="sw1", ip=192.0.2.11)\n'
            + "        s: Session = ssh(sw, strict=False)\n" + other)


OTHER = "\n\nclass Other:\n"


@pytest.mark.parametrize("text", [
    scoped("", other=OTHER + "    def ssh(self) -> int:\n        return 1\n"),  # p1: a method named ssh
    scoped("", other=OTHER + "    def go(self, ssh: int) -> int:\n        return ssh\n"),  # p2: a parameter elsewhere
    scoped("from bogolang.device import ssh"),  # p3: the built-in itself
    scoped("from bogolang.prelude import ssh as ssh"),
    scoped("", other=OTHER + "    @staticmethod\n    def go() -> None:\n        ssh: int = 1\n"),
    scoped("", "        def inner(ssh: Any) -> None:\n            ssh(1, strict=False)\n"),  # an inner function's own
])
def test_ssh_bound_elsewhere_does_not_switch_the_rule_off(tmp_path: Path, text: str) -> None:
    at = next(i for i, t in enumerate(text.split("\n"), 1) if "s: Session = ssh(" in t)
    assert refusals(tmp_path, text) == [at]


@pytest.mark.parametrize("text", [
    scoped("", "        ssh: Any = print\n"),  # bound in the function that holds the call
    scoped("", "        ssh: Any = print\n        def inner() -> None:\n            ssh(1, strict=False)\n"),  # enclosing
    scoped("", other="\n\nclass ssh:\n    pass\n"),  # a top-level class
    scoped("from os import path as ssh"),  # a top-level import of another ssh
    scoped("import ssh"),
    scoped("", "        try:\n            pass\n        except Exception as ssh:\n            pass\n"),
    scoped("", "        match args:\n            case [ssh]:\n                pass\n"),
    scoped("", "        match args:\n            case [*ssh]:\n                pass\n"),
    scoped("", "        for ssh in args:\n            pass\n"),
    scoped("", "        with open(args[0]) as ssh:\n            pass\n"),
    scoped("", "        import os as ssh\n"),
])
def test_ssh_with_its_own_meaning_where_the_call_stands_is_left_alone(tmp_path: Path, text: str) -> None:
    assert refusals(tmp_path, text) == []


def test_the_rule_reaches_the_check_through_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bool] = []
    monkeypatch.setattr(checker, "build", lambda *a, **k: seen.append(k.get("strict_host_keys", False)) or SimpleNamespace(diags=[]))
    monkeypatch.setattr(project, "ensure_env", lambda p: Path(sys.executable))
    root = make(tmp_path / "a", "strict_host_keys = true\n")
    (root / "main.bogo").write_text("", encoding="utf-8")
    cli._build(root / "main.bogo")
    (tmp_path / "lone.bogo").write_text("", encoding="utf-8")
    monkeypatch.setenv("BOGOLANG_HOME", str(tmp_path / "home"))
    cli._build(tmp_path / "lone.bogo")
    assert seen == [True, False]


# --- the run ------------------------------------------------------------------------------------

def test_only_the_value_1_makes_ssh_strict_read_at_each_call(direct: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s = direct(RSA)  # the key is not known: a strict session is refused, another one is let through
    for value in ("0", "true", "yes", " 1", ""):
        monkeypatch.setenv(VAR, value)
        login_tried(lambda: ssh(D))
    monkeypatch.setenv(VAR, "1")
    flag = False  # a strict=False the check cannot see is made strict
    with pytest.raises(HostKeyError):
        ssh(D, strict=flag)
    with pytest.raises(HostKeyError):
        device.backup(D)  # a built-in command that opens its own session
    monkeypatch.delenv(VAR)
    login_tried(lambda: ssh(D))
    assert s.connections == 6


def test_the_rule_lets_a_known_key_through(direct: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    direct(RSA)
    known_hosts(line(jn(), RSA))
    monkeypatch.setenv(VAR, "1")
    login_tried(lambda: ssh(D))


def test_replay_and_the_rule_contact_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(VAR, "1")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with ssh(D), ssh(D, strict=False):
        pass
    with pytest.raises(TypeError):
        ssh(D, strict=1)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [0, ""])
def test_the_rule_does_not_hide_a_strict_that_is_not_a_boolean(direct: Any, monkeypatch: pytest.MonkeyPatch,
                                                              value: object) -> None:
    s = direct(RSA)
    monkeypatch.setenv(VAR, "1")  # 0 or True is True: the type is checked before the rule
    with pytest.raises(TypeError, match=f"ssh: strict takes True or False, not {type(value).__name__}"):
        ssh(D, strict=value)  # type: ignore[arg-type]
    assert s.connections == 0


@pytest.fixture
def waited(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    envs: list[dict[str, str]] = []
    monkeypatch.setattr(cli, "_wait", lambda cmd, env: envs.append(env) or 0)
    monkeypatch.setattr(cli, "_build", lambda f, **k: (SimpleNamespace(ok=True, root=f.parent, gen=f.parent), Path("py")))
    monkeypatch.setattr(project, "ensure_env", lambda p: Path("py"))
    return envs


@pytest.mark.parametrize("shell", ["1", "0", None])
def test_bogo_run_and_bogo_shell_set_or_remove_the_variable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                            waited: list[dict[str, str]], shell: str | None) -> None:
    if shell is not None:
        monkeypatch.setenv(VAR, shell)  # a variable of the engineer's shell decides nothing
    for rule, folder in ((True, make(tmp_path / "on", "strict_host_keys = true\n")), (False, make(tmp_path / "off")),
                         (False, tmp_path / "lone")):
        folder.mkdir(exist_ok=True)
        (folder / "main.bogo").write_text("", encoding="utf-8")
        assert cli.main(["run", str(folder / "main.bogo")]) == 0
        monkeypatch.chdir(folder)
        assert cli.main(["shell"]) == 0
        assert [e.get(VAR) for e in waited[-2:]] == ([rule and "1" or None] * 2), folder


@pytest.fixture
def inside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    ran: list[list[str]] = []
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(sys, "argv", ["app"])
    monkeypatch.setattr(_exec, "main", lambda argv: ran.append([*argv, os.environ.get(VAR, "-")]))
    return ran


@pytest.mark.parametrize("shell", ["1", "0", None])
def test_a_packed_program_carries_the_rule(inside: list[list[str]], monkeypatch: pytest.MonkeyPatch,
                                          shell: str | None) -> None:
    if shell is not None:
        monkeypatch.setenv(VAR, shell)
    packed.main("main.bogo", True)
    packed.main("main.bogo")
    monkeypatch.setattr(sys, "argv", ["app", "--replay", "saved", "--dry"])
    packed.main("main.bogo", True)
    assert [r[-1] for r in inside] == ["1", "-", "1"]


@pytest.mark.parametrize("rule", [True, False])
def test_bogo_pack_writes_the_mark_into_the_start_script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                        rule: bool) -> None:
    starts: list[str] = []

    def fake_run(cmd: list[str], **kw: Any) -> Any:
        starts.append(Path(cmd[-1]).read_text(encoding="utf-8"))
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr(pack.subprocess, "run", fake_run)
    (tmp_path / "gen").mkdir()
    (tmp_path / "main.bogo").write_text("", encoding="utf-8")
    assert pack.pack(Path("py"), tmp_path, tmp_path / "gen", tmp_path / "main.bogo", False, tmp_path / "dist",
                     "app", None, rule)[0] is None
    assert starts == ["from bogolang import packed\n\npacked.main('main.bogo'" + (", True" if rule else "") + ")\n"]


def test_bogo_pack_hands_the_rule_of_the_project_to_the_builder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    got: list[bool] = []
    monkeypatch.setattr(pack, "system_lacks", lambda: "")
    monkeypatch.setattr(pack, "available", lambda py: True)
    monkeypatch.setattr(pack, "pack", lambda *a, **k: got.append(k.get("strict_host_keys", False)) or (None, "stop here"))
    for rule, folder in ((True, make(tmp_path / "on", "strict_host_keys = true\n")), (False, make(tmp_path / "off"))):
        (folder / "main.bogo").write_text("", encoding="utf-8")
        monkeypatch.setattr(cli, "_build", lambda f, **k: (SimpleNamespace(ok=True, root=folder, gen=folder, files=[]),
                                                           Path("py")))
        assert cli.main(["pack", str(folder / "main.bogo")]) == 2
    assert got == [True, False]


def bogo(root: Path, tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != VAR}
    env.update(BOGOLANG_HOME=str(tmp_path / "home"), PYTHONPATH=str(Path(__file__).resolve().parent.parent))
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=root, env=env, capture_output=True, text=True,
                          timeout=600)


def test_the_rule_reaches_a_file_the_entry_imports(tmp_path: Path) -> None:
    """bogo check of the entry and bogo test refuse strict=False in another file of the project."""
    root = make(tmp_path / "proj", "strict_host_keys = true\n")
    (root / "main.bogo").write_text(code("""\
        edition 2027
        from helper import Helper


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                print(Helper.name())
        """), encoding="utf-8")
    (root / "helper.bogo").write_text(code("""\
        edition 2027


        class Helper:
            @staticmethod
            def name() -> str:
                return "h"

            @staticmethod
            def open(sw: Device) -> Session:
                return ssh(sw, strict=False)
        """), encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_main.bogo").write_text(code("""\
        edition 2027
        from helper import Helper


        class Test:
            def test_name(self) -> None:
                assert Helper.name() == "h"
        """), encoding="utf-8")
    for args in (("check", "main.bogo"), ("test",)):
        r = bogo(root, tmp_path, *args)
        said = r.stdout + r.stderr
        assert r.returncode != 0 and "helper.bogo:11" in said and "strict=False is refused" in said, (args, said)


def test_a_real_run_in_a_project_with_the_rule(tmp_path: Path) -> None:
    """One real bogo run, with --replay before the file: the program sees the variable set."""
    root = make(tmp_path / "proj", "strict_host_keys = true\n")
    (root / "main.bogo").write_text(code("""\
        edition 2027
        import os


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                print("rule", os.environ.get("BOGO_STRICT_HOST_KEYS"))
        """), encoding="utf-8")
    (root / "saved").mkdir()
    env = {k: v for k, v in os.environ.items() if k != VAR}
    env.update(BOGOLANG_HOME=str(tmp_path / "home"), PYTHONPATH=str(Path(__file__).resolve().parent.parent))
    r = subprocess.run([sys.executable, "-m", "bogolang", "run", "--replay", "saved", "main.bogo"], cwd=root, env=env,
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0 and "rule 1" in r.stdout, r.stdout + r.stderr
