"""Projects, engines, environments and packages."""
from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path

import pytest

try:
    import bogolang.reader  # noqa: F401
except ImportError:  # the lead's reader is not there yet
    fake = types.ModuleType("bogolang.reader")
    fake.EDITIONS, fake.NEWEST = ("2027",), "2027"  # type: ignore[attr-defined]
    sys.modules["bogolang.reader"] = fake

from bogolang import project
from bogolang.diag import BogoError
from bogolang.project import Project


@pytest.fixture(autouse=True)
def bogo_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "bogohome"
    monkeypatch.setenv("BOGOLANG_HOME", str(home))
    return home


def test_toml_round_trip(tmp_path: Path) -> None:
    p = Project(tmp_path, "my proj", "2027", "3.14", {"netmiko": ">=4", "zope.interface": "*"})
    project.save(p)
    assert project.load(tmp_path) == p


def test_bad_toml(tmp_path: Path) -> None:
    (tmp_path / "bogo.toml").write_text('[project]\nname = "x"\nedition = 2027 =\n', encoding="utf-8")
    with pytest.raises(BogoError) as e:
        project.load(tmp_path)
    d = e.value.diags[0]
    assert d.path == tmp_path / "bogo.toml" and d.line == 3 and d.hint


def test_missing_key(tmp_path: Path) -> None:
    (tmp_path / "bogo.toml").write_text('[project]\nname = "x"\nedition = "2027"\n', encoding="utf-8")
    with pytest.raises(BogoError, match="engine"):
        project.load(tmp_path)


def test_unknown_edition(tmp_path: Path) -> None:
    (tmp_path / "bogo.toml").write_text('[project]\nname = "x"\nedition = "1999"\nengine = "3.14"\n',
                                        encoding="utf-8")
    with pytest.raises(BogoError) as e:
        project.load(tmp_path)
    assert e.value.diags[0].line == 3 and "2027" in e.value.diags[0].hint


def test_find_project_walks_up(tmp_path: Path) -> None:
    p = project.new(tmp_path, "demo")
    deep = p.root / "a" / "b"
    deep.mkdir(parents=True)
    found = project.find_project(deep)
    assert found is not None and found.root == p.root.resolve() and found.name == "demo"
    assert project.find_project(tmp_path) is None


def test_new_layout(tmp_path: Path) -> None:
    p = project.new(tmp_path, "demo")
    from bogolang.reader import NEWEST

    assert (p.root / "tests").is_dir()
    assert project.load(p.root) == Project(p.root, "demo", NEWEST, project.running_engine(), {})
    main = (p.root / "main.bogo").read_text(encoding="utf-8")
    assert main.splitlines()[0] == "edition 2027"
    # DESIGN.md 56.6: the starter holds class Main and the main a program starts in.
    assert "class Main:" in main and "def main(args: list[str]) -> None:" in main
    with pytest.raises(FileExistsError):
        project.new(tmp_path, "demo")


def test_new_main_passes_checker(tmp_path: Path) -> None:
    checker = pytest.importorskip("bogolang.checker")
    p = project.new(tmp_path, "demo")
    b = checker.build(p.root / "main.bogo", p.root, tmp_path / "gen", project_edition=p.edition, main=True)
    assert b.ok, b.diags


def test_engines(bogo_home: Path) -> None:
    found = project.engines()
    assert found[project.running_engine()] == Path(sys.executable)
    exe = bogo_home / "engines" / "3.99" / "bin" / "python3"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    assert project.engines()["3.99"] == exe
    assert project.engine_python("3.99") == exe


def test_engine_python_missing() -> None:
    with pytest.raises(BogoError) as e:
        project.engine_python("2.0")
    assert project.running_engine() in e.value.diags[0].hint


# ---------------------------------------------------------------- one real environment

@pytest.fixture(scope="module")
def real_project(tmp_path_factory: pytest.TempPathFactory) -> Project:
    root = tmp_path_factory.mktemp("env") / "proj"
    root.mkdir()
    p = Project(root, "proj", "2027", project.running_engine(), {})
    project.save(p)
    project.ensure_env(p)
    return p


def test_ensure_env_works(real_project: Project) -> None:
    py = project.ensure_env(real_project)
    assert py == project.env_python(real_project)
    out = subprocess.run([str(py), "-c", "import sys; print(sys.prefix)"], capture_output=True, text=True)
    assert Path(out.stdout.strip()).resolve() == project.env_dir(real_project).resolve()


def test_ensure_env_keeps_good_env(real_project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project, "sync", lambda p, source=None: pytest.fail("rebuilt a good environment"))
    project.ensure_env(real_project)


def test_ensure_env_rebuilds_on_engine_change(real_project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Project] = []
    monkeypatch.setattr(project, "sync", lambda p, source=None: calls.append(p) or Path("x"))
    other = Project(real_project.root, "proj", "2027", "3.99", {})
    project.ensure_env(other)
    assert calls == [other]


# ---------------------------------------------------------------- packages, pip faked

@pytest.fixture
def pip_log(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    log: list[list[str]] = []

    def fake_run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        log.append([str(c) for c in cmd])
        out = "netmiko==4.3.0\nparamiko==3.4.0\n" if "freeze" in cmd else ""
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    # the packages of the built-in commands have their own test below
    monkeypatch.setattr(project, "RUNTIME", [])
    return log


@pytest.fixture
def proj(tmp_path: Path) -> Project:
    p = project.new(tmp_path, "demo")
    return p


def test_add(proj: Project, pip_log: list[list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    py = project.env_python(proj)
    monkeypatch.setattr(project, "ensure_env", lambda p: py)
    project.add(proj, "netmiko>=4")
    assert pip_log[0] == [str(py), "-m", "pip", "install", "netmiko>=4"]
    assert pip_log[1] == [str(py), "-m", "pip", "freeze", "--local"]
    assert project.load(proj.root).packages == {"netmiko": ">=4"}
    assert "netmiko==4.3.0" in (proj.root / "bogo.lock").read_text(encoding="utf-8")

    project.add(proj, "requests", source=Path("pkgs"))
    assert pip_log[2] == [str(py), "-m", "pip", "install", "requests", "--no-index", "--find-links", "pkgs"]
    assert project.load(proj.root).packages == {"netmiko": ">=4", "requests": "*"}


def test_add_bad_spec(proj: Project) -> None:
    with pytest.raises(BogoError):
        project.add(proj, ">=4")


def test_add_pip_fails(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project, "ensure_env", lambda p: Path("py"))
    monkeypatch.setattr(subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "ERROR: No matching distribution"))
    with pytest.raises(BogoError) as e:
        project.add(proj, "nosuchthing")
    assert "No matching distribution" in e.value.diags[0].hint
    assert project.load(proj.root).packages == {}


def test_remove(proj: Project, pip_log: list[list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    py = project.env_python(proj)
    monkeypatch.setattr(project, "ensure_env", lambda p: py)
    proj.packages = {"Netmiko": ">=4", "requests": "*"}
    project.save(proj)
    project.remove(proj, "netmiko")
    assert pip_log[0] == [str(py), "-m", "pip", "uninstall", "-y", "Netmiko"]
    assert pip_log[1][-2:] == ["freeze", "--local"]
    assert project.load(proj.root).packages == {"requests": "*"}
    with pytest.raises(BogoError, match="not in bogo.toml"):
        project.remove(proj, "netmiko")


def test_sync_from_toml(proj: Project, pip_log: list[list[str]]) -> None:
    proj.packages = {"netmiko": ">=4", "requests": "*"}
    project.save(proj)
    (proj.root / ".bogo" / "env").mkdir(parents=True)
    (proj.root / ".bogo" / "env" / "old").write_text("x")
    py = project.sync(proj, source=Path("pkgs"))
    assert not (proj.root / ".bogo" / "env" / "old").exists()
    assert pip_log[0] == [sys.executable, "-m", "venv", str(project.env_dir(proj))]
    assert pip_log[1] == [str(py), "-m", "pip", "install", "netmiko>=4", "requests",
                          "--no-index", "--find-links", "pkgs"]
    assert pip_log[2][-2:] == ["freeze", "--local"]
    assert (proj.root / "bogo.lock").is_file()


def test_sync_from_lock(proj: Project, pip_log: list[list[str]]) -> None:
    proj.packages = {"netmiko": ">=4"}
    project.save(proj)
    lock = proj.root / "bogo.lock"
    lock.write_text("netmiko==4.1.0\n", encoding="utf-8")
    py = project.sync(proj)
    assert pip_log[1] == [str(py), "-m", "pip", "install", "-r", str(lock)]
    assert len(pip_log) == 2
    assert lock.read_text(encoding="utf-8") == "netmiko==4.1.0\n"


def test_sync_installs_what_the_built_in_commands_need(proj: Project, pip_log: list[list[str]],
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project, "RUNTIME", ["netmiko>=4.3", "keyring>=24"])
    py = project.sync(proj)
    # on the engine Bogolang runs on, the environment sees them through one file: nothing is downloaded
    assert len(pip_log) == 1
    site = next(project.env_dir(proj).rglob("site-packages"))
    shared = (site / "bogolang.pth").read_text(encoding="utf-8").splitlines()
    assert str(Path(project.__file__).resolve().parent.parent) in shared
    assert all(Path(d).is_dir() for d in shared)
    # an environment on another engine needs its own copies
    monkeypatch.setattr(project, "running_engine", lambda: "0.0")
    monkeypatch.setattr(project, "engine_python", lambda version, where=None: Path(sys.executable))
    py = project.sync(proj)
    assert pip_log[2] == [str(py), "-m", "pip", "install", "netmiko>=4.3", "keyring>=24"]


def test_sync_goes_on_when_those_packages_cannot_be_installed(proj: Project, monkeypatch: pytest.MonkeyPatch,
                                                             capsys: pytest.CaptureFixture[str]) -> None:
    def fake_run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        failed = "pip" in cmd and "install" in cmd
        return subprocess.CompletedProcess(cmd, 1 if failed else 0, "", "ERROR: no network" if failed else "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(project, "RUNTIME", ["netmiko>=4.3"])
    monkeypatch.setattr(project, "running_engine", lambda: "0.0")
    monkeypatch.setattr(project, "engine_python", lambda version, where=None: Path(sys.executable))
    project.sync(proj)  # must not raise: a program that opens no session still runs
    assert "warning" in capsys.readouterr().err
    assert not (proj.root / ".bogo" / "env-unfinished").exists()  # DESIGN.md 90.47 point 2


# ---------------------------------------------------------------- an install that did not end (DESIGN.md 90.47)

def _fake_pip(monkeypatch: pytest.MonkeyPatch, p: Project, fail: object = None) -> list[list[str]]:
    """subprocess.run faked: venv makes the two files ensure_env reads; pip install fails as told
    (an exit code, or an exception raised)."""
    log: list[list[str]] = []

    def fake_run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        log.append([str(c) for c in cmd])
        if "venv" in cmd:
            py = project.env_python(p)
            py.parent.mkdir(parents=True, exist_ok=True)
            py.write_text("")
            (project.env_dir(p) / "pyvenv.cfg").write_text(f"version = {p.engine}.0\n", encoding="utf-8")
        if "install" in cmd and fail is not None:
            if isinstance(fail, BaseException):
                raise fail
            return subprocess.CompletedProcess(cmd, 1, "", "ERROR: No matching distribution")
        return subprocess.CompletedProcess(cmd, 0, "netmiko==4.3.0\n" if "freeze" in cmd else "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(project, "RUNTIME", [])
    return log


def _marker(p: Project) -> Path:
    return p.root / ".bogo" / "env-unfinished"


def test_failed_lock_install_is_made_again(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    (proj.root / "bogo.lock").write_text("netmiko==4.1.0\n", encoding="utf-8")
    log = _fake_pip(monkeypatch, proj, fail=1)
    with pytest.raises(BogoError, match="could not install the packages in bogo.lock"):
        project.sync(proj)
    assert project.env_python(proj).is_file() and _marker(proj).is_file()
    # the next command does not take the half-made environment: it makes it again, the same error
    with pytest.raises(BogoError, match="could not install the packages in bogo.lock"):
        project.ensure_env(proj)
    assert sum("venv" in c for c in log) == 2
    assert _marker(proj).is_file()


def test_failed_toml_install_is_made_again(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    proj.packages = {"netmiko": ">=4"}
    project.save(proj)
    log = _fake_pip(monkeypatch, proj, fail=1)
    with pytest.raises(BogoError, match="could not install the packages in bogo.toml"):
        project.sync(proj)
    assert _marker(proj).is_file() and not (proj.root / "bogo.lock").exists()
    with pytest.raises(BogoError, match="could not install the packages in bogo.toml"):
        project.ensure_env(proj)
    assert sum("venv" in c for c in log) == 2


def test_good_sync_leaves_no_marker(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    (proj.root / "bogo.lock").write_text("netmiko==4.1.0\n", encoding="utf-8")
    _fake_pip(monkeypatch, proj)
    py = project.sync(proj)
    assert not _marker(proj).exists()
    monkeypatch.setattr(project, "sync", lambda p, source=None: pytest.fail("rebuilt a good environment"))
    assert project.ensure_env(proj) == py


def test_environment_with_no_marker_is_kept(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    # as an older Bogolang leaves it: the two files, no marker
    _fake_pip(monkeypatch, proj)
    subprocess.run(["python", "-m", "venv", "x"])
    monkeypatch.setattr(project, "sync", lambda p, source=None: pytest.fail("rebuilt a good environment"))
    assert project.ensure_env(proj) == project.env_python(proj)


def test_stopped_install_leaves_the_marker(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    (proj.root / "bogo.lock").write_text("netmiko==4.1.0\n", encoding="utf-8")
    _fake_pip(monkeypatch, proj, fail=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        project.sync(proj)
    assert _marker(proj).is_file()


def test_marker_goes_only_after_the_lock(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    proj.packages = {"netmiko": ">=4"}
    project.save(proj)
    _fake_pip(monkeypatch, proj)

    def no_lock(p: Project, py: Path) -> None:
        raise project._fail(p.root / "bogo.toml", "could not list the installed packages")

    monkeypatch.setattr(project, "_write_lock", no_lock)
    with pytest.raises(BogoError):
        project.sync(proj)
    assert _marker(proj).is_file()


def test_marker_that_cannot_be_written(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    (proj.root / ".bogo").write_text("")  # a file where the folder should be
    _fake_pip(monkeypatch, proj)
    with pytest.raises(BogoError) as e:
        project.sync(proj)
    d = e.value.diags[0]
    assert d.path == proj.root / "bogo.toml" and d.message == "could not make the project environment"
    assert "Check that the folder .bogo of the project can be written." in d.hint


def test_marker_is_written_before_anything_is_deleted(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_pip(monkeypatch, proj)
    project.sync(proj)  # a good environment
    _marker(proj).mkdir()  # the marker cannot be written: a folder stands in its place
    with pytest.raises(BogoError, match="could not make the project environment"):
        project.sync(proj)
    assert project.env_python(proj).is_file()  # the environment is still there


def test_hint_names_the_file_to_correct(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    (proj.root / "bogo.lock").write_text("netmiko==4.1.0\n", encoding="utf-8")
    _fake_pip(monkeypatch, proj, fail=1)
    with pytest.raises(BogoError) as e:
        project.sync(proj)
    assert e.value.diags[0].hint.endswith(
        "For an offline install use --from FOLDER. Correct the line in bogo.lock, "
        "then run the command again.")


def test_hint_names_bogo_toml_with_no_lock(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    proj.packages = {"netmiko": ">=4"}
    project.save(proj)
    _fake_pip(monkeypatch, proj, fail=1)
    with pytest.raises(BogoError) as e:
        project.sync(proj)
    assert e.value.diags[0].hint.endswith(
        "For an offline install use --from FOLDER. Correct the line in bogo.toml, "
        "then run the command again.")


def test_bogo_env_fails_at_every_call_on_a_failed_install(proj: Project, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    from bogolang import cli

    (proj.root / "bogo.lock").write_text("netmiko==4.1.0\n", encoding="utf-8")
    _fake_pip(monkeypatch, proj, fail=1)
    monkeypatch.chdir(proj.root)
    assert cli.main(["env"]) == 1
    assert cli.main(["env"]) == 1  # before 90.47: code 0 and a list the second time
    assert "could not install the packages in bogo.lock" in capsys.readouterr().err
