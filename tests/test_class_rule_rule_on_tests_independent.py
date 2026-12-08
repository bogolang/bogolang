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
GOOD_CLASS = "class Main:\n" + MAIN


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
# 56.4 rule and on
# =============================================================================================

def test_rule_in_class_body_and_in_method(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            rule "has hostname" for d:
                config.has("hostname")

            @staticmethod
            def main(args: list[str]) -> None:
                rule "has ntp" for d:
                    config.has("ntp server")
                print("rules written")
        """)
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)
    p = run_prog(tmp_path, "main.bogo")
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.strip() == "rules written"


def test_rule_reaches_field_through_class(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            wanted: str = "hostname"

            rule "has wanted line" for d:
                config.has(Main.wanted)

            @staticmethod
            def main(args: list[str]) -> None:
                pass
        """)
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)


def test_on_in_class_body_accepted_with_field_through_class(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            routers: list[IP] = [10.20.30.1]

            on syslog port 55140 from [127.0.0.1] as e:
                print(Main.routers, e)

            @staticmethod
            def main(args: list[str]) -> None:
                stop_listening()
        """)
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)


def test_on_in_class_body_runs_and_stops(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            on syslog port 55141 from [127.0.0.1] as e:
                print(e)

            @staticmethod
            def main(args: list[str]) -> None:
                print("main ran")
                stop_listening()
        """)
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)
    p = run_prog(tmp_path, "main.bogo")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "main ran" in p.stdout


def _assert_on_refused(b, line: int) -> None:  # type: ignore[no-untyped-def]
    found = _errs(b, ON_MSG)
    assert [d.line for d in found] == [line], show(b)
    assert found[0].hint == ON_HINT, show(b)
    assert not b.ok


def test_on_in_method_refused(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                on syslog port 55140 from [127.0.0.1] as e:
                    print(e)
        """)
    _assert_on_refused(_build(tmp_path, {"main.bogo": src}), 7)


def test_on_in_instance_method_refused(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            def listen_now(self) -> None:
                on trap port 55162 from [127.0.0.1] as t:
                    print(t)

            @staticmethod
            def main(args: list[str]) -> None:
                pass
        """)
    _assert_on_refused(_build(tmp_path, {"main.bogo": src}), 6)


def test_on_in_loop_in_method_refused(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                for i in range(1):
                    on syslog port 55140 from [127.0.0.1] as e:
                        print(e)
        """)
    _assert_on_refused(_build(tmp_path, {"main.bogo": src}), 8)


def test_on_in_if_in_method_refused(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                if True:
                    on syslog port 55140 from [127.0.0.1] as e:
                        print(e)
        """)
    _assert_on_refused(_build(tmp_path, {"main.bogo": src}), 8)


def test_on_in_class_inside_method_accepted(tmp_path: Path) -> None:
    # 56.4 as made clear after the first run of these tests: the body of a class is a class body
    # wherever the class is written, also inside a method.
    src = code("""\
        edition 2027


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                class Local:
                    on syslog port 55140 from [127.0.0.1] as e:
                        print(e)
                print(Local)
        """)
    b = _build(tmp_path, {"main.bogo": src})
    assert b.ok, show(b)


def test_on_in_inner_class_body_accepted(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            class Listener:
                on syslog port 55140 from [127.0.0.1] as e:
                    print(e)

            @staticmethod
            def main(args: list[str]) -> None:
                stop_listening()
        """)
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)


def test_on_at_top_refused(tmp_path: Path) -> None:
    # 56.4: an on block at the top gets the message of on, and that one only.
    src = "edition 2027\n\n\non syslog port 55140 from [127.0.0.1] as e:\n    print(e)\n\n\n" + GOOD_CLASS
    b = _build(tmp_path, {"main.bogo": src})
    assert not b.ok
    hits = [d for d in b.diags if d.level == "error" and d.message in (ON_MSG, TOP_MSG)]
    assert [(d.line, d.message) for d in hits] == [(4, ON_MSG)], show(b)


# =============================================================================================
# 56.5 Tests
# =============================================================================================

TESTS_FILE = code("""\
    edition 2027


    class Helper:
        def test_not_a_test(self) -> None:
            raise RuntimeError("helper ran")


    class TestCounter:
        count: int = 0

        def __init__(self) -> None:
            self.items: list[int] = []

        def test_zulu(self) -> None:
            self.count += 1
            self.items.append(1)
            assert self.count == 1 and self.items == [1]

        def test_alpha(self) -> None:
            self.count += 1
            self.items.append(2)
            assert self.count == 1 and self.items == [2]

        def helper_not_test(self) -> None:
            raise RuntimeError("not a test")

        class TestNested:
            def test_nested(self) -> None:
                raise RuntimeError("nested class ran")


    class TestOther:
        def test_middle(self) -> None:
            assert True

        def test_extra(self, n: int) -> None:
            assert n == 1
    """)


@pytest.fixture(scope="module")
def tests_run(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, subprocess.CompletedProcess[str]]:
    base = tmp_path_factory.mktemp("tests_run")
    (base / "tests").mkdir()
    (base / "tests" / "test_rule.bogo").write_text(TESTS_FILE, encoding="utf-8")
    return base, _bogo(base, "test", "tests/test_rule.bogo")


def test_tests_shown_names_and_order(tests_run: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    _, p = tests_run
    names = [n for _, n in _results(p.stdout)]
    assert names == ["TestCounter.test_zulu", "TestCounter.test_alpha", "TestOther.test_middle",
                     "TestOther.test_extra"], p.stdout + p.stderr


def test_tests_new_object_per_test(tests_run: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    _, p = tests_run
    r = dict((n, s) for s, n in _results(p.stdout))
    assert r.get("TestCounter.test_zulu") == "passed", p.stdout
    assert r.get("TestCounter.test_alpha") == "passed", p.stdout


def test_tests_non_test_class_not_run(tests_run: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    _, p = tests_run
    out = p.stdout + p.stderr
    assert "helper ran" not in out and "test_not_a_test" not in out
    assert "nested class ran" not in out and "test_nested" not in out
    assert "helper_not_test" not in out and "not a test" not in out


def test_tests_extra_input_fails_with_message(tests_run: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    _, p = tests_run
    assert ("FAILED", "TestOther.test_extra") in _results(p.stdout), p.stdout
    assert TEST_SELF_ONLY in p.stdout + p.stderr, p.stdout + p.stderr
    assert p.returncode == 1
    assert p.stdout.strip().splitlines()[-1] == "3 passed, 1 failed", p.stdout


def test_tests_k_on_class_part(tmp_path: Path, tests_run: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    base, _ = tests_run
    p = _bogo(base, "test", "tests/test_rule.bogo", "-k", "Counter")
    assert [n for _, n in _results(p.stdout)] == ["TestCounter.test_zulu", "TestCounter.test_alpha"], p.stdout
    assert p.returncode == 0, p.stdout + p.stderr


def test_tests_k_on_method_part(tests_run: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    base, _ = tests_run
    p = _bogo(base, "test", "tests/test_rule.bogo", "-k", "middle")
    assert _results(p.stdout) == [("passed", "TestOther.test_middle")], p.stdout
    assert p.returncode == 0


def test_tests_k_across_the_dot(tests_run: tuple[Path, subprocess.CompletedProcess[str]]) -> None:
    base, _ = tests_run
    p = _bogo(base, "test", "tests/test_rule.bogo", "-k", "Other.test_m")
    assert _results(p.stdout) == [("passed", "TestOther.test_middle")], p.stdout


def test_tests_top_function_refused(tmp_path: Path) -> None:
    (tmp_path / "test_old.bogo").write_text("edition 2027\n\n\ndef test_old() -> None:\n    assert True\n",
                                            encoding="utf-8")
    p = _bogo(tmp_path, "test", "test_old.bogo")
    assert p.returncode == 1, p.stdout + p.stderr
    assert TOP_MSG in p.stdout + p.stderr
    assert ("passed", "test_old") not in _results(p.stdout)


def test_tests_project_run_finds_class_tests(tmp_path: Path) -> None:
    from bogolang import project

    project.new(tmp_path, "demo")
    root = tmp_path / "demo"
    (root / "tests" / "test_a.bogo").write_text(code("""\
        edition 2027


        class TestA:
            def test_one(self) -> None:
                assert 2 > 1
        """), encoding="utf-8")
    p = _bogo(root, "test")
    assert ("passed", "TestA.test_one") in _results(p.stdout), p.stdout + p.stderr
