"""What an editor needs from the command line (DESIGN.md 60.4): bogo check --json and --stdin,
bogo fmt --stdin, bogo vscode. And the files of the extension in editors/vscode."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import in_main

REPO = Path(__file__).resolve().parent.parent
EXT = REPO / "editors" / "vscode"
GOOD = in_main('gw: IP = 192.0.2.1\nprint(gw)', name="Page")
BAD = in_main('gw: IP = 192.0.2.1\nspeed: Rate = gw\nprint(speed)', name="Page")


def bogo(folder: Path, *args: str, given: str | None = None, path: str | None = None) -> subprocess.CompletedProcess[bytes]:
    env = {**os.environ, "PYTHONPATH": str(REPO), "NO_COLOR": "1"}
    env.pop("PYTHONIOENCODING", None)  # as an editor starts it: the console encoding of the system
    if path is not None:
        env["PATH"] = path
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=folder, env=env, capture_output=True,
                          input=None if given is None else given.encode("utf-8"), timeout=180)


def mistakes(r: subprocess.CompletedProcess[bytes]) -> list[dict[str, object]]:
    return [json.loads(line) for line in r.stdout.decode("ascii").splitlines()]  # every line is JSON, in plain ASCII


def test_json_gives_each_mistake_as_one_line_and_nothing_else(tmp_path: Path) -> None:
    (tmp_path / "page.bogo").write_text(BAD, encoding="utf-8", newline="\n")
    r = bogo(tmp_path, "check", "page.bogo", "--json")
    found = mistakes(r)
    assert r.returncode == 1 and len(found) == 1, r.stdout + r.stderr
    m = found[0]
    assert set(m) == {"file", "line", "col", "end_col", "level", "message", "hint", "end_line"}
    assert Path(str(m["file"])) == (tmp_path / "page.bogo").resolve() and m["level"] == "error"
    line = BAD.splitlines()[int(str(m["line"])) - 1]
    assert line[int(str(m["col"])) - 1:int(str(m["end_col"]))] == "gw"  # col is the first character, end_col the last
    assert m["end_line"] == m["line"]  # a mistake on one line ends on it (DESIGN.md 76.23 C.1)


def test_json_of_a_clean_file_prints_nothing(tmp_path: Path) -> None:
    (tmp_path / "page.bogo").write_text(GOOD, encoding="utf-8", newline="\n")
    r = bogo(tmp_path, "check", "page.bogo", "--json")
    assert (r.returncode, r.stdout) == (0, b""), r.stderr


def test_stdin_checks_the_text_given_not_the_file_on_the_disk(tmp_path: Path) -> None:
    (tmp_path / "page.bogo").write_text(GOOD, encoding="utf-8", newline="\n")
    r = bogo(tmp_path, "check", "--json", "--stdin", "page.bogo", given=BAD)
    assert r.returncode == 1 and len(mistakes(r)) == 1, r.stderr
    (tmp_path / "page.bogo").write_text(BAD, encoding="utf-8", newline="\n")
    r = bogo(tmp_path, "check", "--json", "--stdin", "page.bogo", given=GOOD)
    assert (r.returncode, r.stdout) == (0, b""), r.stderr
    assert (tmp_path / "page.bogo").read_text(encoding="utf-8") == BAD  # the file is never written


def test_stdin_without_json_shows_the_line_of_the_text_given(tmp_path: Path) -> None:
    (tmp_path / "page.bogo").write_text(GOOD, encoding="utf-8", newline="\n")
    r = bogo(tmp_path, "check", "--stdin", "page.bogo", given=BAD)
    assert r.returncode == 1 and b"speed: Rate = gw" in r.stderr


def test_stdin_for_a_file_not_yet_on_the_disk_and_with_windows_line_ends(tmp_path: Path) -> None:
    r = bogo(tmp_path, "check", "--json", "--stdin", "page.bogo", given=BAD.replace("\n", "\r\n"))
    assert r.returncode == 1 and len(mistakes(r)) == 1, r.stderr
    assert not (tmp_path / "page.bogo").exists()


def test_stdin_sees_the_other_files_of_the_folder(tmp_path: Path) -> None:
    (tmp_path / "tools.bogo").write_text(
        'edition 2027\n"""Shared."""\n\n\nclass Tools:\n    @staticmethod\n    def double(n: int) -> int:\n        return 2 * n\n',
        encoding="utf-8", newline="\n")
    text = in_main("print(Tools.double(4))", name="Page", top="from tools import Tools")
    r = bogo(tmp_path, "check", "--json", "--stdin", "page.bogo", given=text)
    assert (r.returncode, r.stdout) == (0, b""), r.stderr
    r = bogo(tmp_path, "check", "--json", "--stdin", "page.bogo", given=text.replace("double(4)", 'double("x")'))
    assert r.returncode == 1 and len(mistakes(r)) == 1


def test_a_message_with_letters_outside_ascii_is_carried(tmp_path: Path) -> None:
    text = in_main('é: int = "x"\nprint(é)', name="Page")
    r = bogo(tmp_path, "check", "--json", "--stdin", "page.bogo", given=text)
    found = mistakes(r)
    assert r.returncode == 1 and found, r.stderr
    assert text.splitlines()[int(str(found[0]["line"])) - 1].lstrip().startswith("é")


TOML = '[project]\nname = "p"\nedition = "2027"\nengine = "3.15"\n'
BROKEN = {  # DESIGN.md 90.46: what bogo.toml holds, and the line its mistake names
    "syntax": ('[project]\nname = "p"\nedition = "2027"\nengine = 3.15.\n', 4),
    "no_project": ('[other]\nname = "p"\n', 1),
    "strict_yes": (TOML + 'strict_host_keys = "yes"\n', 5),
    "engine_not_installed": ('[project]\nname = "p"\nedition = "2027"\nengine = "9.99"\n', 1),
}


def broken(tmp_path: Path, kind: str) -> Path:
    (tmp_path / "bogo.toml").write_text(BROKEN[kind][0], encoding="utf-8", newline="\n")
    (tmp_path / "main.bogo").write_text(GOOD, encoding="utf-8", newline="\n")
    return tmp_path


@pytest.mark.parametrize("kind", sorted(BROKEN))
@pytest.mark.parametrize("how", ["file", "stdin", "no_file"])
def test_json_gives_an_error_of_bogo_toml_as_a_mistake_on_bogo_toml(tmp_path: Path, kind: str, how: str) -> None:
    folder = broken(tmp_path, kind)
    args = {"file": ["main.bogo"], "stdin": ["--stdin", "main.bogo"], "no_file": []}[how]
    r = bogo(folder, "check", "--json", *args, given=GOOD if how == "stdin" else None)
    found = mistakes(r)
    assert r.returncode == 1 and len(found) == 1, r.stdout + r.stderr
    m = found[0]
    assert set(m) == {"file", "line", "col", "end_col", "level", "message", "hint", "end_line"}
    assert Path(str(m["file"])) == (folder / "bogo.toml").resolve()
    assert (m["line"], m["col"], m["level"]) == (BROKEN[kind][1], 1, "error")
    assert r.stderr == b""  # under --json the mistake goes to the output only, as every other


def test_without_json_an_error_of_bogo_toml_is_text_as_before(tmp_path: Path) -> None:
    folder = broken(tmp_path, "strict_yes")
    r = bogo(folder, "check", "main.bogo")
    assert (r.returncode, r.stdout) == (1, b"")
    assert b"bogo.toml:5:1: error: strict_host_keys must be true or false" in r.stderr


def test_json_still_says_a_check_that_could_not_run_as_text_with_code_2(tmp_path: Path) -> None:
    r = bogo(tmp_path, "check", "--json", "missing.bogo")
    assert (r.returncode, r.stdout) == (2, b"") and b"File not found" in r.stderr


def test_check_refuses_a_file_and_stdin_together(tmp_path: Path) -> None:
    r = bogo(tmp_path, "check", "a.bogo", "--stdin", "page.bogo", given=GOOD)
    assert r.returncode == 2 and r.stdout == b""


def test_fmt_stdin_prints_the_tidied_text_and_touches_no_file(tmp_path: Path) -> None:
    untidy = GOOD.replace("gw: IP = 192.0.2.1", "gw:IP=192.0.2.1")
    (tmp_path / "page.bogo").write_text(untidy, encoding="utf-8", newline="\n")
    r = bogo(tmp_path, "fmt", "--stdin", "page.bogo", given=untidy)
    assert r.returncode == 0, r.stderr
    assert "gw: IP = 192.0.2.1" in r.stdout.decode("utf-8")
    assert (tmp_path / "page.bogo").read_text(encoding="utf-8") == untidy
    again = bogo(tmp_path, "fmt", "--stdin", "page.bogo", given=r.stdout.decode("utf-8"))
    assert again.stdout == r.stdout  # tidy text stays as it is
    crlf = bogo(tmp_path, "fmt", "--stdin", "page.bogo", given=untidy.replace("\n", "\r\n"))
    assert crlf.stdout == r.stdout.replace(b"\n", b"\r\n")  # the text keeps its line ends


def test_fmt_stdin_of_a_text_it_cannot_read_prints_nothing(tmp_path: Path) -> None:
    r = bogo(tmp_path, "fmt", "--stdin", "page.bogo", given=GOOD.replace("print(gw)", "print(gw"))
    assert r.returncode == 1 and r.stdout == b"" and r.stderr


def test_vscode_without_vs_code_says_so(tmp_path: Path) -> None:
    (tmp_path / "bogolang-0.1.0.vsix").write_bytes(b"x")
    r = bogo(tmp_path, "vscode", "bogolang-0.1.0.vsix", path=str(tmp_path))
    assert r.returncode == 2 and b"VS Code was not found" in r.stderr and b"bogolang-0.1.0.vsix" in r.stderr
    r = bogo(tmp_path, "vscode", "nothing.vsix", path=str(tmp_path))
    assert r.returncode == 2 and b"was not found" in r.stderr


def test_vscode_hands_the_file_to_the_command_code(tmp_path: Path) -> None:
    (tmp_path / "bogolang-0.1.0.vsix").write_bytes(b"x")
    if os.name == "nt":
        (tmp_path / "code.cmd").write_text('@echo %* > "%~dp0called.txt"\n', encoding="ascii")
    else:
        (tmp_path / "code").write_text('#!/bin/sh\necho "$@" > "$(dirname "$0")/called.txt"\n', encoding="ascii")
        (tmp_path / "code").chmod(0o755)
    r = bogo(tmp_path, "vscode", "bogolang-0.1.0.vsix", path=str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    assert r.returncode == 0, r.stderr
    called = (tmp_path / "called.txt").read_text(encoding="ascii")
    assert "--install-extension" in called and "bogolang-0.1.0.vsix" in called


# --- the extension ---------------------------------------------------------------------------------


def test_the_extension_names_its_files_and_they_are_there() -> None:
    package = json.loads((EXT / "package.json").read_text(encoding="utf-8"))
    assert package["name"] == "bogolang" and package["main"] == "./extension.js"
    says = package["contributes"]
    named = [g["path"] for g in says["grammars"]] + [s["path"] for s in says["snippets"]] \
        + [x["configuration"] for x in says["languages"] if "configuration" in x] + [package["main"]]
    for name in named:
        assert (EXT / name).is_file(), name
    # the icon of a .bogo file and of the extension (DESIGN.md 80.3): copies of the drawings Bogolang carries
    data = EXT.parent.parent / "bogolang" / "data"
    assert [x["icon"] for x in says["languages"]] == [{"light": "./icon.svg", "dark": "./icon.svg"}]
    assert package["icon"] == "icon.png" and {"icon.png", "icon.svg"} <= set(package["files"])
    assert (EXT / "icon.svg").read_bytes() == (data / "icon-small.svg").read_bytes()
    assert (EXT / "icon.png").read_bytes() == (data / "icon-256.png").read_bytes()
    for f in EXT.rglob("*.json"):
        json.loads(f.read_text(encoding="utf-8"))  # every JSON file can be read
    # the repository holds no package; the extension file carries the client, put in by tools/make_vsix.py (DESIGN.md 89.9)
    assert not (EXT / "node_modules").exists()
    assert list(package["dependencies"]) == ["vscode-languageclient"]
    assert all(v[0].isdigit() for v in package["dependencies"].values()), "an exact version, no ^ or ~"
    lock = json.loads((EXT / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["packages"][""]["dependencies"] == package["dependencies"]
    assert lock["packages"]["node_modules/vscode-languageclient"]["version"] == package["dependencies"]["vscode-languageclient"]


def test_the_changelog_opens_with_the_version_of_the_extension() -> None:
    version = json.loads((EXT / "package.json").read_text(encoding="utf-8"))["version"]
    heads = [line for line in (EXT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines() if line.startswith("## ")]
    assert heads[0] == f"## {version}", "a new version of the extension gets its lines in CHANGELOG.md"


def test_the_grammar_knows_every_unit() -> None:
    from bogolang import units
    text = (EXT / "syntaxes" / "bogo.tmLanguage.json").read_text(encoding="utf-8") \
        + (EXT / "syntaxes" / "bogo.injection.tmLanguage.json").read_text(encoding="utf-8")
    missing = [u for u in units.UNITS if u not in text]
    assert missing == [], "add these units to the grammars of editors/vscode"


def test_the_starting_pieces_pass_the_check(tmp_path: Path) -> None:
    pieces = json.loads((EXT / "snippets" / "bogo.json").read_text(encoding="utf-8"))
    assert len(pieces) >= 3
    import re
    for name, piece in pieces.items():
        body = "\n".join(piece["body"]) if isinstance(piece["body"], list) else str(piece["body"])
        body = re.sub(r"\$\{\d+:\$\{TM_FILENAME_BASE.*\}\}:", "Program:", body)  # the class named after the file
        body = re.sub(r"\$\{\d+:([^}]*)\}", r"\1", body)  # a place to fill, with its first text
        body = re.sub(r"\$\{\d+\|([^,|]*)[^}]*\}", r"\1", body)  # a choice: its first word
        body = re.sub(r"\$\d+", "", body)
        if not body.lstrip().startswith("edition"):
            continue  # a piece of a method: tried by the worker who wrote it, inside a program
        cls = re.search(r"^class (\w+)", body, re.M)
        assert cls is not None, name
        file = tmp_path / f"{cls[1].lower()}.bogo"
        file.write_text(body + "\n", encoding="utf-8", newline="\n")
        r = bogo(tmp_path, "check", file.name)
        assert r.returncode == 0, f"{name}\n{r.stdout.decode()}{r.stderr.decode()}"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node, a tool of the build machine")
def test_the_logic_of_the_extension_with_node() -> None:
    r = subprocess.run(["node", "--test"], cwd=EXT, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
