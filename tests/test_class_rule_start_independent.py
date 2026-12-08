"""Independent tests of the class rule (DESIGN.md 53.4 and 56).

Written from the contract only, before reading checker.py, _exec.py, _test.py, statements.py or
listen.py. Programs use example addresses only. Nothing here contacts anything but 127.0.0.1.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from bogolang.diag import Diag

from conftest import PROJECT, code, run_prog, show, write_tree

TOP_MSG = "code must be inside a class"
TOP_HINT = "Only imports and classes stand at the top of a file. Put this line in a method of a class."
BODY_MSG = "this line cannot stand in the body of a class"
BODY_HINT = "A class holds fields, methods, classes, rule and on. Put this line in a method."
ON_MSG = "an on block is written in a class, beside its methods"
ON_HINT = ("Write it in the body of a class, outside every method, loop and block. "
           "It listens from the moment the class is read.")
NO_MAIN_LINE = "main is not written the way a program starts"
TEST_SELF_ONLY = "a test takes self only. Write it as: def test_"

MAIN = "    @staticmethod\n    def main(args: list[str]) -> None:\n        pass\n"


# ---------------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------------

def _build(tmp_path: Path, files: dict[str, str], entry: str = "main.bogo", main: bool = False):  # type: ignore[no-untyped-def]
    from bogolang.checker import build

    root = tmp_path / "src"
    gen = tmp_path / "gen"
    write_tree(root, files)
    return build(root / entry, root, gen, main=main)


def _errs(b, message: str) -> list[Diag]:  # type: ignore[no-untyped-def]
    return [d for d in b.diags if d.level == "error" and d.message == message]


def _lines(b, message: str) -> list[int]:  # type: ignore[no-untyped-def]
    return sorted(d.line for d in _errs(b, message))


def _env(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if k not in ("BOGO_NOW", "BOGO_YES", "BOGO_DRY", "BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_RECORD")}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), env.get("PYTHONPATH")]))
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOGOLANG_HOME"] = str(home)
    return env


def _bogo(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """The command bogo, in its own process, with a home folder of its own."""
    return subprocess.run(
        [sys.executable, "-c", "import sys\nfrom bogolang import cli\nsys.exit(cli.main(sys.argv[1:]))", *args],
        cwd=cwd, env=_env(cwd / "home"), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=600)


def _results(out: str) -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for ln in out.splitlines()
            if (m := re.fullmatch(r"\s*(passed|FAILED)\s+(\S+)\s*", ln))]


# =============================================================================================
# 56.3 Where a program starts: the name of the start class
# =============================================================================================

@pytest.mark.parametrize("fname,cname", [
    ("link_check.bogo", "LinkCheck"),
    ("LinkCheck.bogo", "LinkCheck"),
    ("link-check.bogo", "LinkCheck"),
    ("link_check.bogo", "Link_Check"),
    ("linkcheck.bogo", "LINKCHECK"),
    ("LinkCheck.bogo", "linkcheck"),
    ("my2_routers.bogo", "My2Routers"),
    ("1st_check.bogo", "_1stCheck"),
])
def test_start_class_name_matches(tmp_path: Path, fname: str, cname: str) -> None:
    src = f"edition 2027\n\n\nclass {cname}:\n" + MAIN
    b = _build(tmp_path, {fname: src}, entry=fname, main=True)
    assert b.ok, show(b)


@pytest.mark.parametrize("fname,shown", [
    ("link_check.bogo", "LinkCheck"),
    ("link-check.bogo", "LinkCheck"),
    ("LinkCheck.bogo", "LinkCheck"),
    ("my2_routers.bogo", "My2Routers"),
    ("1st_check.bogo", "_1stCheck"),  # 56.3: a name cannot start with a digit, so it gets an underscore
    ("main.bogo", "Main"),
])
def test_no_start_class_message(tmp_path: Path, fname: str, shown: str) -> None:
    src = "edition 2027\n\n\nclass Other:\n" + MAIN
    b = _build(tmp_path, {fname: src}, entry=fname, main=True)
    msg = f"this file has no class {shown} with a main method"
    found = _errs(b, msg)
    assert len(found) == 1, show(b)
    assert found[0].line == 1
    hint = found[0].hint
    assert f"class {shown}:" in hint, hint
    assert "@staticmethod" in hint and "def main(args: list[str]) -> None:" in hint, hint
    assert not b.ok


def test_hint_for_digit_file_name_is_accepted(tmp_path: Path) -> None:
    src = "edition 2027\n\n\nclass Main:\n" + MAIN
    b = _build(tmp_path, {"1st_check.bogo": src}, entry="1st_check.bogo", main=True)
    hint = [d.hint for d in b.diags if d.level == "error"][0]
    cls = re.search(r"class (\w+):", hint)
    assert cls, hint
    fixed = f"edition 2027\n\n\nclass {cls.group(1)}:\n" + MAIN
    b2 = _build(tmp_path / "again", {"1st_check.bogo": fixed}, entry="1st_check.bogo", main=True)
    assert b2.ok, show(b2)


def test_start_class_must_be_at_the_top(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Outer:
            class LinkCheck:
                @staticmethod
                def main(args: list[str]) -> None:
                    pass
        """)
    b = _build(tmp_path, {"link_check.bogo": src}, entry="link_check.bogo", main=True)
    assert _lines(b, "this file has no class LinkCheck with a main method") == [1], show(b)


def test_start_class_without_main(tmp_path: Path) -> None:
    src = 'edition 2027\n\n\nclass LinkCheck:\n    """No main here."""\n    count: int = 0\n'
    b = _build(tmp_path, {"link_check.bogo": src}, entry="link_check.bogo", main=True)
    found = _errs(b, "class LinkCheck has no main method")
    assert [d.line for d in found] == [4], show(b)
    assert "@staticmethod" in found[0].hint and "def main(args: list[str]) -> None:" in found[0].hint
    assert not b.ok


def test_start_class_main_message_uses_written_name(tmp_path: Path) -> None:
    src = "edition 2027\n\n\nclass Link_Check:\n    count: int = 0\n"
    b = _build(tmp_path, {"link_check.bogo": src}, entry="link_check.bogo", main=True)
    assert _lines(b, "class Link_Check has no main method") == [4], show(b)


WRONG_MAIN = {
    "no decorator": "    def main(args: list[str]) -> None:\n        pass\n",
    "classmethod": "    @classmethod\n    def main(cls, args: list[str]) -> None:\n        pass\n",
    "extra decorator": "    @staticmethod\n    @functools.cache\n    def main(args: list[str]) -> None:\n        pass\n",
    "async": "    @staticmethod\n    async def main(args: list[str]) -> None:\n        pass\n",
    "input name": "    @staticmethod\n    def main(argv: list[str]) -> None:\n        pass\n",
    "input type": "    @staticmethod\n    def main(args: list[int]) -> None:\n        pass\n",
    "default": "    @staticmethod\n    def main(args: list[str] = []) -> None:\n        pass\n",
    "extra input": "    @staticmethod\n    def main(args: list[str], verbose: bool) -> None:\n        pass\n",
    "extra input with default": "    @staticmethod\n    def main(args: list[str], verbose: bool = False) -> None:\n        pass\n",
    "no input": "    @staticmethod\n    def main() -> None:\n        pass\n",
    "star input": "    @staticmethod\n    def main(*args: str) -> None:\n        pass\n",
    "keyword only": "    @staticmethod\n    def main(*, args: list[str]) -> None:\n        pass\n",
    "result int": "    @staticmethod\n    def main(args: list[str]) -> int:\n        return 0\n",
    "no result type": "    @staticmethod\n    def main(args: list[str]):\n        pass\n",
    "instance method": "    def main(self, args: list[str]) -> None:\n        pass\n",
}


@pytest.mark.parametrize("kind", list(WRONG_MAIN))
def test_main_written_wrong(tmp_path: Path, kind: str) -> None:
    body = WRONG_MAIN[kind]
    # Lines: 1 edition, 2 import, 3-4 blank, 5 class, 6.. main; the def line is the one with "def".
    src = "edition 2027\nimport functools\n\n\nclass Main:\n" + body
    def_line = 6 + [i for i, ln in enumerate(body.splitlines()) if "def main" in ln][0]
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    found = _errs(b, NO_MAIN_LINE)
    assert [d.line for d in found] == [def_line], show(b)
    assert "@staticmethod" in found[0].hint and "def main(args: list[str]) -> None:" in found[0].hint
    assert not b.ok


def test_main_written_wrong_not_asked_of_a_library(tmp_path: Path) -> None:
    src = "edition 2027\n\n\nclass Main:\n    def main(self) -> int:\n        return 1\n"
    b = _build(tmp_path, {"main.bogo": src})
    assert not _errs(b, NO_MAIN_LINE), show(b)
    assert b.ok, show(b)


def test_library_build_does_not_ask_for_start_class(tmp_path: Path) -> None:
    src = "edition 2027\n\n\nclass Helper:\n    size: int = 1\n"
    b = _build(tmp_path, {"lib.bogo": src}, entry="lib.bogo")
    assert b.ok, show(b)


# =============================================================================================
# 56.3 Which command asks for a start class
# =============================================================================================

LIB = "edition 2027\n\n\nclass Helper:\n    size: int = 1\n"


def test_bogo_check_on_library_passes(tmp_path: Path) -> None:
    (tmp_path / "lib_tools.bogo").write_text(LIB, encoding="utf-8")
    p = _bogo(tmp_path, "check", "lib_tools.bogo")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "has no class" not in p.stdout + p.stderr


def test_bogo_check_still_refuses_top_code(tmp_path: Path) -> None:
    (tmp_path / "lib_tools.bogo").write_text(LIB + "print(Helper.size)\n", encoding="utf-8")
    p = _bogo(tmp_path, "check", "lib_tools.bogo")
    assert p.returncode != 0, p.stdout + p.stderr
    assert TOP_MSG in p.stdout + p.stderr


def test_bogo_run_on_library_refused(tmp_path: Path) -> None:
    (tmp_path / "lib_tools.bogo").write_text(LIB, encoding="utf-8")
    p = _bogo(tmp_path, "run", "lib_tools.bogo")
    assert p.returncode != 0, p.stdout + p.stderr
    assert "this file has no class LibTools with a main method" in p.stdout + p.stderr


def test_bogo_file_form_on_library_refused(tmp_path: Path) -> None:
    (tmp_path / "lib_tools.bogo").write_text(LIB, encoding="utf-8")
    p = _bogo(tmp_path, "lib_tools.bogo")
    assert p.returncode != 0, p.stdout + p.stderr
    assert "this file has no class LibTools with a main method" in p.stdout + p.stderr


def test_bogo_test_does_not_ask_for_start_class(tmp_path: Path) -> None:
    (tmp_path / "test_lib.bogo").write_text(code("""\
        edition 2027


        class TestLib:
            def test_one(self) -> None:
                assert 1 + 1 == 2
        """), encoding="utf-8")
    p = _bogo(tmp_path, "test", "test_lib.bogo")
    assert p.returncode == 0, p.stdout + p.stderr
    assert ("passed", "TestLib.test_one") in _results(p.stdout), p.stdout


# =============================================================================================
# 56.3 When the program runs
# =============================================================================================

def test_run_fields_first_then_main_with_args(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Other:
            note: None = print("other read")


        class Main:
            routers: list[IP] = [10.20.30.1, 10.20.30.2]
            note: None = print("main read")

            @staticmethod
            def main(args: list[str]) -> None:
                print("main", args, Main.routers[1])
        """)
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)
    p = run_prog(tmp_path, "main.bogo", "one", "two words")
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.splitlines() == ["other read", "main read", "main ['one', 'two words'] 10.20.30.2"]


def test_run_main_with_no_words(tmp_path: Path) -> None:
    src = "edition 2027\n\n\nclass Main:\n    @staticmethod\n    def main(args: list[str]) -> None:\n        print(len(args))\n"
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)
    p = run_prog(tmp_path, "main.bogo")
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.strip() == "0"


def test_field_through_self_in_method(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            limit: int = 7

            def show(self) -> int:
                return self.limit + Main.limit

            @staticmethod
            def main(args: list[str]) -> None:
                print(Main().show())
        """)
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)
    p = run_prog(tmp_path, "main.bogo")
    assert p.stdout.strip() == "14", p.stdout + p.stderr


def test_imported_file_read_but_main_not_called(tmp_path: Path) -> None:
    lib = code("""\
        edition 2027


        class Lib:
            note: None = print("lib read")
            size: int = 3

            @staticmethod
            def main(args: list[str]) -> None:
                print("LIB MAIN CALLED")
        """)
    main = code("""\
        edition 2027
        from lib import Lib


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                print("main", Lib.size)
        """)
    b = _build(tmp_path, {"main.bogo": main, "lib.bogo": lib}, main=True)
    assert b.ok, show(b)
    p = run_prog(tmp_path, "main.bogo")
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.splitlines() == ["lib read", "main 3"]


def test_run_stage_alone_on_library(tmp_path: Path) -> None:
    b = _build(tmp_path, {"link_check.bogo": LIB}, entry="link_check.bogo")
    assert b.ok, show(b)
    p = run_prog(tmp_path, "link_check.bogo")
    assert p.returncode == 2, p.stdout + p.stderr
    assert "This file has no class LinkCheck with a main method." in p.stdout + p.stderr
    assert "Traceback" not in p.stderr


def test_bogo_run_passes_words(tmp_path: Path) -> None:
    (tmp_path / "link_check.bogo").write_text(code("""\
        edition 2027


        class LinkCheck:
            @staticmethod
            def main(args: list[str]) -> None:
                print("words", args)
        """), encoding="utf-8")
    p = _bogo(tmp_path, "run", "link_check.bogo", "alpha", "beta")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "words ['alpha', 'beta']" in p.stdout


def test_bogo_file_form_runs_main(tmp_path: Path) -> None:
    (tmp_path / "link-check.bogo").write_text(code("""\
        edition 2027


        class Link_Check:
            @staticmethod
            def main(args: list[str]) -> None:
                print("ran", args)
        """), encoding="utf-8")
    p = _bogo(tmp_path, "link-check.bogo", "x")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "ran ['x']" in p.stdout
