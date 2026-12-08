"""Running a built program with bogolang._exec (DESIGN.md 2, 4.2, 7)."""
from __future__ import annotations

import re
from pathlib import Path

from conftest import build_and_run, code, in_main

UNTYPED = code("""\
    def read_count():
        return "seven"

    def read_good():
        return 7

    def str_items():
        return ["a", "b"]

    def a_dict():
        return {"a": 1}
    """)


def _names_line(out: str, line: int, name: str = "main.bogo") -> bool:
    """True when the output points at name and line, as a traceback or as file:line."""
    return re.search(rf'{re.escape(name)}["\']?(?:, line |:){line}\b', out) is not None


def test_entry_runs_as_main_with_argv_and_exit_code(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": code("""\
        edition 2027
        import sys

        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                print("argv0=" + sys.argv[0])
                print("args=" + ",".join(args))
                sys.exit(3)
        """)}, "one", "two words")
    assert p.returncode == 3, p.stdout + p.stderr
    lines = p.stdout.splitlines()
    argv0 = next(ln for ln in lines if ln.startswith("argv0="))[len("argv0="):]
    assert Path(argv0).resolve() == (tmp_path / "src" / "main.bogo").resolve()
    assert "args=one,two words" in lines


def test_traceback_names_the_bogo_file_and_line(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": code("""\
        edition 2027

        # comment

        class Main:
            @staticmethod
            def fail(n: int) -> int:
                raise ValueError("boom")

            @staticmethod
            def main(args: list[str]) -> None:
                Main.fail(1)
        """)})
    out = p.stdout + p.stderr
    assert p.returncode != 0
    assert "boom" in out
    assert _names_line(out, 8), out
    assert _names_line(out, 12), out
    assert "main.py" not in out, out


def test_rule5_wrong_type_from_untyped_code_stops_on_that_line(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {
        "untyped_module.py": UNTYPED,
        "main.bogo": in_main("""\
            count: int = untyped_module.read_count()
            print("not reached")
            """, top="import untyped_module\n"),
    })
    out = p.stdout + p.stderr
    assert p.returncode != 0
    assert "not reached" not in out
    assert _names_line(out, 6), out  # line 1 of main, after edition, the import and the 3 lines of the class head
    assert "int" in out and "str" in out, out
    assert "main.py" not in out, out


def test_rule5_right_type_from_untyped_code_runs_normally(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {
        "untyped_module.py": UNTYPED,
        "main.bogo": in_main("""\
            count: int = untyped_module.read_good()
            print(count + 1)
            """, top="import untyped_module\n"),
    })
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.splitlines() == ["8"]


def test_rule5_container_checks_only_the_outside(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {
        "untyped_module.py": UNTYPED,
        "main.bogo": in_main("""\
            items: list[int] = untyped_module.str_items()
            print(len(items))
            other: list[int] = untyped_module.a_dict()
            print("not reached")
            """, top="import untyped_module\n"),
    })
    out = p.stdout + p.stderr
    assert p.returncode != 0
    assert p.stdout.splitlines()[:1] == ["2"], out
    assert "not reached" not in out
    assert _names_line(out, 8), out
    assert "list" in out and "dict" in out, out


def test_rule7_import_between_bogo_files_works_at_run_time(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {
        "helper.bogo": code("""\
            edition 2027

            class Helper:
                @staticmethod
                def double(n: int) -> int:
                    return n * 2
            """),
        "pkg/mod.bogo": "edition 2027\nclass Mod:\n    VALUE: int = 4\n",
        "main.bogo": in_main("""\
            print(helper.Helper.double(5) + Helper.double(pkg.mod.Mod.VALUE))
            """, top="import helper\nimport pkg.mod\nfrom helper import Helper\n"),
    })
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.splitlines() == ["18"]


def test_traceback_in_imported_bogo_file_names_that_file(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {
        "helper.bogo": code("""\
            edition 2027

            class Helper:
                @staticmethod
                def explode() -> int:
                    raise RuntimeError("inside helper")
            """),
        "main.bogo": in_main("helper.Helper.explode()\n", top="import helper\n"),
    })
    out = p.stdout + p.stderr
    assert p.returncode != 0
    assert _names_line(out, 6, "helper.bogo"), out
    assert _names_line(out, 6, "main.bogo"), out
    assert "helper.py" not in out and "main.py" not in out, out


def test_run_of_a_file_with_no_start_class_ends_with_code_2(tmp_path: Path) -> None:
    # DESIGN.md 56.3: the run stage alone on a library file says so and ends with code 2.
    p = build_and_run(tmp_path, {"main.bogo": "edition 2027\nclass Other:\n    X: int = 1\n"})
    assert p.returncode == 2, p.stdout + p.stderr
    assert "This file has no class Main with a main method." in p.stderr
