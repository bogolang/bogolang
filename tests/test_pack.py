"""`bogo pack` (DESIGN.md 40.7, 51): the parts around PyInstaller, and one real packed program."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import code

from bogolang import _exec, cli, pack, packed


def test_the_files_of_a_project_that_travel(tmp_path: Path) -> None:
    for name in ("main.bogo", "lib/links.bogo", "helper.py", "tests/test_main.bogo", "dist/old.py",
                 ".bogo/gen/main.py", ".git/hook.py", "notes.txt", "data/sites.csv", "build/x.py"):
        f = tmp_path / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("", encoding="utf-8")
    found = [f.relative_to(tmp_path).as_posix() for f in pack._own_files(tmp_path, tmp_path / "main.bogo", lone=False)]
    assert found == ["helper.py", "lib/links.bogo", "main.bogo"]


def test_the_files_of_a_single_program_that_travel(tmp_path: Path) -> None:
    for name in ("report.bogo", "helper.py", "other.bogo", "sub/deep.py", "notes.txt"):
        f = tmp_path / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("", encoding="utf-8")
    found = [f.name for f in pack._own_files(tmp_path, tmp_path / "report.bogo", lone=True)]
    assert found == ["helper.py", "other.bogo", "report.bogo"]  # the files beside it, not the folders below


def test_the_imports_of_the_program_are_named_to_the_builder(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("import json\nimport os.path\nfrom xml.dom import minidom\n"
                                   "def f() -> None:\n    import csv\nfrom . import near\nfrom .x import y\n", encoding="utf-8")
    (tmp_path / "broken.py").write_text("def (:\n", encoding="utf-8")  # must not stop the pack
    assert pack._imports([tmp_path / "a.py", tmp_path / "broken.py", tmp_path / "none.py"]) == \
        {"json", "os.path", "xml.dom", "csv"}


@pytest.fixture
def inside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """packed.main as inside a packed file: the folder it carries is tmp_path, and the run is caught."""
    ran: list[list[str]] = []
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(_exec, "main", lambda argv: ran.append(list(argv)))
    for name in ("BOGO_DRY", "BOGO_YES", "BOGO_RECORD", "BOGO_REPLAY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(name, raising=False)
    return ran


def test_a_packed_program_takes_the_safety_options_first(inside: list[list[str]], tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["app", "--dry", "--replay", "saved", "--yes", "--record", "site1", "--", "--dry", "x"])
    packed.main("sub/main.bogo")
    root = tmp_path / "root"
    # the first word that is no option ends them; after -- the second --dry is the program's own
    assert inside == [[str(root), str(tmp_path / "gen"), str(root / "sub/main.bogo"), "site1", "--dry", "x"]]
    assert os.environ["BOGO_DRY"] == "1" and os.environ["BOGO_YES"] == "1" and os.environ["BOGO_RECORD"] == "-"
    assert os.environ["BOGO_REPLAY"] == str((tmp_path / "saved").resolve())
    assert "BOGO_SAVE_REPLAY" not in os.environ


def test_a_packed_program_refuses_a_safety_option_written_late(inside: list[list[str]], tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    # DESIGN.md 78.4: as bogo run does, or a run meant to be on saved answers would be a live one
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["app", "site1", "--replay", "saved"])
    with pytest.raises(SystemExit) as e:
        packed.main("main.bogo")
    assert e.value.code == 2 and inside == [] and "BOGO_REPLAY" not in os.environ
    assert "--replay stands after the first word for the program" in capsys.readouterr().err


def test_a_packed_program_writes_its_record_to_a_file(inside: list[list[str]], tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["app", "--record-file", "run.csv", "--save-replay", "keep"])
    packed.main("main.bogo")
    assert inside[0][3:] == []
    assert os.environ["BOGO_RECORD"] == str((tmp_path / "run.csv").resolve())
    assert os.environ["BOGO_SAVE_REPLAY"] == str((tmp_path / "keep").resolve())


def test_an_option_without_its_path_stops_the_packed_program(inside: list[list[str]], monkeypatch: pytest.MonkeyPatch,
                                                             capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["app", "--replay"])
    with pytest.raises(SystemExit) as e:
        packed.main("main.bogo")
    assert e.value.code == 2 and inside == []
    assert "--replay needs a path" in capsys.readouterr().err


@pytest.mark.parametrize("word", ["login", "logout"])
def test_a_packed_program_stores_and_removes_a_login(inside: list[list[str]], monkeypatch: pytest.MonkeyPatch,
                                                     word: str) -> None:
    asked: list[list[str]] = []
    monkeypatch.setattr(cli, "main", lambda argv: asked.append(list(argv)) or 0)
    monkeypatch.setattr(sys, "argv", ["app", f"--{word}", "core", "--snmp"])
    with pytest.raises(SystemExit) as e:
        packed.main("main.bogo")
    assert e.value.code == 0
    assert asked == [[word, "core", "--snmp"]] and inside == []  # the program itself did not run


def test_an_error_inside_a_packed_program_names_the_options_of_the_file(monkeypatch: pytest.MonkeyPatch) -> None:
    said = "RuntimeError: No login is stored for profile 'core'. Store a login first with: bogo login core\n"
    assert _exec.for_packed(said) == said  # an ordinary run names the bogo command
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(Path("somewhere") / "audit.exe"))
    assert _exec.for_packed(said).endswith("Store a login first with: audit.exe --login core\n")
    assert _exec.for_packed("Store one first with: bogo login --snmp lab") == "Store one first with: audit.exe --login --snmp lab"
    assert _exec.for_packed("The package netmiko is not installed. Run bogo sync to install it.") == \
        "The package netmiko is not installed. Run audit.exe --about to see what this file holds."


def test_a_packed_program_says_what_it_holds(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(packed, "NEEDED", ("json", "no_such_package_needed"))
    monkeypatch.setattr(packed, "OPTIONAL", ("no_such_package_optional",))
    assert packed.about() == 1  # a package of the built-in commands that does not load is a failure
    out = capsys.readouterr().out
    assert "Made with Bogolang" in out and "  json: inside" in out
    assert "  no_such_package_needed: MISSING (ModuleNotFoundError" in out
    assert "  no_such_package_optional: not inside" in out
    monkeypatch.setattr(packed, "NEEDED", ("json",))
    assert packed.about() == 0


def test_pack_says_at_once_what_the_system_lacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    import shutil

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(shutil, "which", lambda name, path=None: None)
    assert "sudo apt install binutils" in pack.system_lacks() and "sudo dnf install binutils" in pack.system_lacks()
    assert "objdump and objcopy" in pack.system_lacks()
    (tmp_path / "p.bogo").write_text("edition 2027\nx: int = \"three\"\n", encoding="utf-8")
    assert cli.main(["pack", str(tmp_path / "p.bogo")]) == 2
    err = capsys.readouterr().err
    assert "objdump" in err and "error" not in err  # before the program is even checked
    monkeypatch.setattr(shutil, "which", lambda name, path=None: None if name == "objcopy" else "/usr/bin/" + name)
    assert "tool objcopy " in pack.system_lacks()  # the second tool the builder starts (DESIGN.md 54.2)
    monkeypatch.setattr(shutil, "which", lambda name, path=None: "/usr/bin/" + name)
    assert pack.system_lacks() == ""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(shutil, "which", lambda name, path=None: None)
    assert pack.system_lacks() == ""  # Windows needs nothing of the kind


def test_the_carried_tools_come_first_on_the_path_of_the_builder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """DESIGN.md 53.7: the installed Bogolang carries objdump and objcopy in its folder tools."""
    (tmp_path / "tools").mkdir()
    monkeypatch.setenv("PATH", "elsewhere")
    monkeypatch.setattr(pack, "install_dir", lambda: tmp_path)
    assert pack.tools_path().split(os.pathsep) == [str(tmp_path / "tools"), "elsewhere"]
    monkeypatch.setattr(pack, "install_dir", lambda: None)  # a Bogolang installed another way
    assert pack.tools_path() == "elsewhere"


def test_a_program_with_an_error_is_not_packed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("BOGOLANG_HOME", str(tmp_path / "home"))
    (tmp_path / "bad.bogo").write_text("edition 2027\nx: int = \"three\"\n", encoding="utf-8")
    assert cli.main(["pack", str(tmp_path / "bad.bogo")]) == 1
    assert "A program with an error is not packed." in capsys.readouterr().err
    assert not (tmp_path / "dist").exists()


@pytest.mark.parametrize("name", ["../up", "a/b", "a\\b", " lead", "trail.", "semi;colon"])
def test_a_name_that_is_no_file_name_is_refused(tmp_path: Path, name: str, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "p.bogo").write_text("edition 2027\nprint(1)\n", encoding="utf-8")
    assert cli.main(["pack", "--name", name, str(tmp_path / "p.bogo")]) == 2
    assert "cannot be the name of the file" in capsys.readouterr().err
    assert not (tmp_path / "dist").exists()


def test_pack_says_so_when_the_file_or_the_icon_is_missing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["pack", str(tmp_path / "none.bogo")]) == 2
    (tmp_path / "p.bogo").write_text("edition 2027\nprint(1)\n", encoding="utf-8")
    assert cli.main(["pack", "--icon", str(tmp_path / "none.ico"), str(tmp_path / "p.bogo")]) == 2
    assert capsys.readouterr().err.count("File not found") == 2


@pytest.mark.skipif(importlib.util.find_spec("PyInstaller") is None, reason="PyInstaller is not installed here")
def test_a_packed_program_runs_on_its_own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real thing, once: pack a program with a helper file beside it, then run the file with
    settings that would break a program that still leaned on a Python of the computer."""
    monkeypatch.setenv("BOGOLANG_HOME", str(tmp_path / "home"))
    src = tmp_path / "src"
    src.mkdir()
    (src / "helper.py").write_text("def shout(text: str) -> str:\n    return text.upper()\n", encoding="utf-8")
    (src / "report.bogo").write_text(code("""\
        edition 2027
        import json

        import helper

        class Report:
            @staticmethod
            def main(args: list[str]) -> None:
                uplinks: list[Rate] = [1Gbps, 500Mbps]
                total: Rate = 0bps
                for r in uplinks:
                    total = total + r
                gw: IP = 10.20.30.1
                print(helper.shout("report"), total, gw in Net("10.20.30.0/24"), json.dumps(args))
                if "boom" in args:
                    empty: list[int] = []
                    print(empty[5])
        """), encoding="utf-8")
    assert cli.main(["pack", "--name", "site report", str(src / "report.bogo")]) == 0
    made = src / "dist" / ("site report.exe" if os.name == "nt" else "site report")
    assert made.is_file()

    away = tmp_path / "another place"
    away.mkdir()
    there = away / made.name
    there.write_bytes(made.read_bytes())
    there.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "BOGO"))}
    env.update(PYTHONHOME=str(tmp_path / "nowhere"), PYTHONPATH=str(tmp_path / "nowhere"))
    r = subprocess.run([str(there), "--yes", "one", "two words"], cwd=away, env=env, capture_output=True, text=True)
    assert r.stdout.split() == ["REPORT", "1.5Gbps", "True", '["one",', '"two', 'words"]'], r.stderr
    assert r.returncode == 0

    r = subprocess.run([str(there), "boom"], cwd=away, env=env, capture_output=True, text=True)
    assert r.returncode == 1
    assert "IndexError" in r.stderr and "print(empty[5])" in r.stderr and "report.bogo" in r.stderr
    assert "_exec.py" not in r.stderr  # the program's own lines only, not the inside of Bogolang

    r = subprocess.run([str(there), "--about"], cwd=away, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout  # every package of the built-in commands is inside and loads
    assert all(f"  {name}: inside" in r.stdout for name in packed.NEEDED)
