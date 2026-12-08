"""The bogo command."""
from __future__ import annotations

import os
import subprocess
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path

import pytest

try:
    import bogolang.reader  # noqa: F401
except ImportError:  # the lead's reader is not there yet
    fake = types.ModuleType("bogolang.reader")
    fake.EDITIONS, fake.NEWEST = ("2027",), "2027"  # type: ignore[attr-defined]
    sys.modules["bogolang.reader"] = fake

import bogolang
from bogolang import cli, project
from bogolang.diag import Diag


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGOLANG_HOME", str(tmp_path / "bogohome"))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return work


@dataclass
class FakeBuild:
    root: Path
    gen: Path
    diags: list[Diag] = field(default_factory=list)
    untyped: list[Diag] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(d.level == "error" for d in self.diags)


@pytest.fixture
def fake_checker(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """Replace checker.build and record its arguments. Set calls_diags to return messages."""
    calls: list[dict[str, object]] = []
    mod = types.ModuleType("bogolang.checker")

    def build(entry: Path, root: Path, gen: Path, python: Path | None = None,
              project_edition: str | None = None, lone: bool = False, skip: frozenset[Path] = frozenset(),
              main: bool = False) -> FakeBuild:
        calls.append(dict(entry=entry, root=root, gen=gen, python=python, project_edition=project_edition,
                          main=main))
        diags = [Diag(entry, 1, 1, 1, lvl, f"a {lvl}") for lvl in getattr(mod, "levels", [])]
        return FakeBuild(root, gen, diags)

    mod.build = build  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "bogolang.checker", mod)
    monkeypatch.setattr(bogolang, "checker", mod, raising=False)
    calls.append({"module": mod})
    return calls


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["version"]) == 0
    out = capsys.readouterr().out
    assert bogolang.__version__ in out and project.running_engine() in out


def test_new(isolated: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["new", "demo"]) == 0
    assert (isolated / "demo" / "bogo.toml").is_file()
    assert cli.main(["new", "demo"]) == 2
    assert "already exists" in capsys.readouterr().err
    assert cli.main(["new", "../x"]) == 2


def test_env_outside_project(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["env"]) == 0
    assert "Not inside a Bogolang project" in capsys.readouterr().out


def test_engine_list(isolated: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["engine", "list"]) == 0
    out = capsys.readouterr().out
    assert project.running_engine() in out and "*" not in out
    cli.main(["new", "demo"])
    os.chdir(isolated / "demo")
    capsys.readouterr()
    cli.main(["engine", "list"])
    assert f"* {project.running_engine()}" in capsys.readouterr().out


def test_engine_use(isolated: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["engine", "use", "3.14"]) == 2  # not in a project
    cli.main(["new", "demo"])
    os.chdir(isolated / "demo")
    assert cli.main(["engine", "use", "2.0"]) == 1
    assert "not installed" in capsys.readouterr().err
    assert cli.main(["engine", "use", project.running_engine()]) == 0


def test_add_outside_project(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["add", "requests"]) == 2
    assert "bogo new" in capsys.readouterr().err


def test_bad_toml_is_exit_1(isolated: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (isolated / "bogo.toml").write_text("[project\n", encoding="utf-8")
    assert cli.main(["env"]) == 1
    err = capsys.readouterr().err
    assert "bogo.toml:1:1: error:" in err and "Traceback" not in err


def test_check_missing_file(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["check", "nope.bogo"]) == 2
    assert "File not found" in capsys.readouterr().err
    assert cli.main(["check"]) == 2  # no FILE and no project


def test_check_exit_2_when_the_check_could_not_be_made(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Rule 10.2 of the reference: 2 when the check could not be made. No conformance case can
    bring it about by its own text (DESIGN.md 75.4), so it is tested here, in the editor's form too."""
    assert cli.main(["check", "--json", str(tmp_path / "nope.bogo")]) == 2
    assert "File not found" in capsys.readouterr().err
    assert cli.main(["check", "--stdin", str(tmp_path / "no_folder" / "page.bogo")]) == 2
    assert "Folder not found" in capsys.readouterr().err
    assert cli.main(["check", "--stdin", "page.bogo", "page.bogo"]) == 2
    assert "not both" in capsys.readouterr().err


def test_check_script(isolated: Path, fake_checker: list[dict[str, object]],
                      capsys: pytest.CaptureFixture[str]) -> None:
    (isolated / "s.bogo").write_text("edition 2027\n", encoding="utf-8")
    assert cli.main(["check", "s.bogo"]) == 0
    assert "no errors" in capsys.readouterr().out
    call = fake_checker[1]
    assert call["root"] == isolated.resolve() and call["python"] == Path(sys.executable)
    assert call["project_edition"] is None
    assert call["main"] is False  # bogo check does not ask for a start class (DESIGN.md 56.3)
    gen = Path(str(call["gen"]))
    assert gen.name == "gen" and len(gen.parent.name) == 16
    assert gen.parent.parent == project.home() / "cache"


def test_check_reports_diags(isolated: Path, fake_checker: list[dict[str, object]],
                             capsys: pytest.CaptureFixture[str]) -> None:
    (isolated / "s.bogo").write_text("edition 2027\n", encoding="utf-8")
    mod = fake_checker[0]["module"]
    mod.levels = ["warning"]  # type: ignore[attr-defined]
    assert cli.main(["check", "s.bogo"]) == 0
    assert "warning: a warning" in capsys.readouterr().err
    mod.levels = ["error"]  # type: ignore[attr-defined]
    assert cli.main(["check", "s.bogo"]) == 1
    assert "error: a error" in capsys.readouterr().err


def test_check_project_main(isolated: Path, fake_checker: list[dict[str, object]],
                            monkeypatch: pytest.MonkeyPatch) -> None:
    cli.main(["new", "demo"])
    root = (isolated / "demo").resolve()
    (root / "sub").mkdir()
    os.chdir(root / "sub")
    envpy = Path("envpy")
    monkeypatch.setattr(project, "ensure_env", lambda p: envpy)
    assert cli.main(["check"]) == 0
    call = fake_checker[1]
    assert call["entry"] == root / "main.bogo" and call["root"] == root
    assert call["gen"] == root / ".bogo" / "gen" and call["python"] == envpy
    assert call["project_edition"] == "2027"


def test_run(isolated: Path, fake_checker: list[dict[str, object]], monkeypatch: pytest.MonkeyPatch) -> None:
    (isolated / "s.bogo").write_text("edition 2027\n", encoding="utf-8")
    seen: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(cmd: list[str], env: dict[str, str], **kw: object) -> subprocess.CompletedProcess[str]:
        seen.append((cmd, env))
        return subprocess.CompletedProcess(cmd, 7)

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert cli.main(["run", "s.bogo", "a", "--b"]) == 7
    cmd, env = seen[0]
    call = fake_checker[1]
    assert call["main"] is True  # bogo run asks for the start class (DESIGN.md 56.3)
    assert cmd == [sys.executable, "-m", "bogolang._exec", str(call["root"]), str(call["gen"]),
                   str((isolated / "s.bogo").resolve()), "a", "--b"]
    pkg_parent = str(Path(bogolang.__file__).resolve().parent.parent)
    assert env["PYTHONPATH"].split(os.pathsep)[0] == pkg_parent


def test_run_short_form(isolated: Path, fake_checker: list[dict[str, object]], monkeypatch: pytest.MonkeyPatch) -> None:
    """DESIGN.md 53.3: `bogo FILE.bogo` is `bogo run FILE.bogo`, and no compiled mode exists any more."""
    (isolated / "s.bogo").write_text("edition 2027\n", encoding="utf-8")
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], env: dict[str, str], **kw: object) -> subprocess.CompletedProcess[str]:
        assert "BOGO_NATIVE" not in env
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 3)

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert cli.main(["s.bogo", "a"]) == 3
    assert seen[0][-2:] == [str((isolated / "s.bogo").resolve()), "a"]
    for gone in (["build", "s.bogo"], ["run", "--compiled", "s.bogo"]):
        with pytest.raises(SystemExit):
            cli.main(gone)


def test_run_stops_on_error(isolated: Path, fake_checker: list[dict[str, object]],
                            monkeypatch: pytest.MonkeyPatch) -> None:
    (isolated / "s.bogo").write_text("edition 2027\n", encoding="utf-8")
    fake_checker[0]["module"].levels = ["error"]  # type: ignore[attr-defined]
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("ran a program with errors"))
    assert cli.main(["run", "s.bogo"]) == 1


def _test_project(isolated: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project with one test file, its environment the Python of the tests (none is made)."""
    assert cli.main(["new", "p"]) == 0
    root = isolated / "p"
    (root / "tests" / "test_a.bogo").write_text("edition 2027\n", encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.setattr(project, "ensure_env", lambda p: Path(sys.executable))
    return root


def test_an_error_in_another_file_of_the_project_stops_the_tests(isolated: Path, fake_checker: list[dict[str, object]],
                                                                 monkeypatch: pytest.MonkeyPatch,
                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    # a project is checked as a whole: the file with the error need not be one that the tests import
    root = _test_project(isolated, monkeypatch)
    mod = fake_checker[0]["module"]
    real = mod.build  # type: ignore[attr-defined]

    def build(entry: Path, root_: Path, gen: Path, **kw: object) -> FakeBuild:
        b: FakeBuild = real(entry, root_, gen, **kw)
        b.diags.append(Diag(root / "draft.bogo", 9, 1, 1, "error", "a mistake"))
        return b

    monkeypatch.setattr(mod, "build", build)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("a test ran"))
    assert cli.main(["test"]) == 2
    assert "No test was run: the errors above are in other files of the project." in capsys.readouterr().err


def test_k_that_matches_no_test_says_so(isolated: Path, fake_checker: list[dict[str, object]],
                                        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _test_project(isolated, monkeypatch)

    def run_file(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        Path(cmd[cmd.index("bogolang._test") + 3]).write_text("0 0", encoding="utf-8")  # no test held the word
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", run_file)
    assert cli.main(["test", "-k", "zzz"]) == 2
    assert 'No test name holds "zzz".' in capsys.readouterr().err
    assert cli.main(["test"]) == 2  # with no -k: there is no test at all
    assert "No test found." in capsys.readouterr().err


def test_vscode_takes_the_newest_extension_file_by_its_number(tmp_path: Path) -> None:
    for v in ("0.1.9", "0.1.10", "0.2.0", "0.1.2"):
        (tmp_path / f"bogolang-{v}.vsix").write_bytes(b"x")
    (tmp_path / "bogolang-odd.vsix").write_bytes(b"x")
    assert [f.name for f in cli.newest_vsix(tmp_path)] == [
        "bogolang-odd.vsix", "bogolang-0.1.2.vsix", "bogolang-0.1.9.vsix", "bogolang-0.1.10.vsix", "bogolang-0.2.0.vsix"]
    assert cli.newest_vsix(tmp_path / "none") == []


def test_a_dash_dash_before_the_file_is_refused(isolated: Path, monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("ran"))
    for words in (["run", "--", "s.bogo"], ["run", "--replay", "saved", "--", "s.bogo"]):
        assert cli.main(words) == 2
        assert "-- stands before the file" in capsys.readouterr().err
    assert cli._file_before(["--replay", "saved", "--dry", "s.bogo"])
    assert not cli._file_before(["--record-file", "r.csv", "--yes"])


def test_the_short_form_takes_any_case_of_the_ending(isolated: Path, fake_checker: list[dict[str, object]],
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    (isolated / "S.BOGO").write_text("edition 2027\n", encoding="utf-8")
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 4))
    assert cli.main(["S.BOGO"]) == 4


@pytest.mark.parametrize("words", [["login"], ["login", "--snmp"], ["login", "--mail"], ["login", "--api", "t"],
                                   ["login", "--webhook", "h"]])
def test_login_with_no_keyboard_stores_nothing_and_ends_cleanly(words: list[str], monkeypatch: pytest.MonkeyPatch,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    # the end of the input at every question, also at the hidden ones: no traceback, nothing stored
    import getpass
    import io

    from bogolang import device, mail, snmp, web

    def no_keyboard(prompt: str = "") -> str:
        raise EOFError  # what getpass does when the input ends

    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    monkeypatch.setattr(getpass, "getpass", no_keyboard)
    for module, name in ((device, "store_login"), (snmp, "store_snmp_login"), (mail, "store_mail_login"),
                         (web, "store_token"), (web, "store_webhook")):
        monkeypatch.setattr(module, name, lambda *a, **k: pytest.fail("an empty login was stored"))
    assert cli.main(words) == 2
    assert "Nothing stored:" in capsys.readouterr().err


def test_login_asks_no_password_when_the_user_name_is_empty(monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    import getpass
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("\n"))
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": pytest.fail("a password was asked"))
    assert cli.main(["login", "lab"]) == 2
    assert "Nothing stored: the user name is needed." in capsys.readouterr().err


def test_a_question_with_no_keyboard_is_answered_no(monkeypatch: pytest.MonkeyPatch) -> None:
    # DESIGN.md 78.3: the end of the input is an empty answer, never a traceback.
    import io

    from bogolang import cli

    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert cli._typed() == ""
    monkeypatch.setattr("sys.stdin", io.StringIO("  Yes \n"))
    assert cli._typed() == "Yes"
