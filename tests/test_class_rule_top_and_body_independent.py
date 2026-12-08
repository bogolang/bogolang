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
# 56.1 The top of a file
# =============================================================================================

GOOD_CLASS = "class Main:\n" + MAIN


def test_top_allowed_forms(tmp_path: Path) -> None:
    src = code('''\
        edition 2027
        """The describing text of the file."""
        # a comment before the imports
        from __future__ import annotations
        import os
        import os.path as osp
        from os import sep
        from os import (linesep,
                        curdir)
        # a comment between the imports and the classes
        from dataclasses import dataclass


        @dataclass
        class Point:
            """A point."""
            x: int = 0
            y: int = 0


        class Main:  # a comment at the end of a line
            @staticmethod
            def main(args: list[str]) -> None:
                print(os.name, osp.sep, sep, linesep, curdir, Point())
        # a comment at the very end
        ''')
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)


def test_top_without_edition_line_is_allowed(tmp_path: Path) -> None:
    b = _build(tmp_path, {"main.bogo": '"""Text."""\nimport os\n\n\n' + GOOD_CLASS}, main=True)
    assert b.ok, show(b)


def test_top_only_classes(tmp_path: Path) -> None:
    b = _build(tmp_path, {"main.bogo": "edition 2027\n" + GOOD_CLASS}, main=True)
    assert b.ok, show(b)


def test_top_empty_library(tmp_path: Path) -> None:
    b = _build(tmp_path, {"lib.bogo": "edition 2027\n# only a comment\n"}, entry="lib.bogo")
    assert b.ok, show(b)


FORBIDDEN_TOP = {
    "function": "def helper() -> int:\n    return 1\n",
    "async function": "async def go() -> None:\n    pass\n",
    "typed assignment": "x: int = 1\n",
    "plain assignment": "x = 1\n",
    "bare annotation": "x: int\n",
    "call": "print('hi')\n",
    "if": "if True:\n    pass\n",
    "main guard": 'if __name__ == "__main__":\n    Main.main([])\n',
    "for": "for i in range(3):\n    print(i)\n    print(i + 1)\n",
    "while": "while False:\n    pass\n",
    "try": "try:\n    pass\nexcept Exception:\n    pass\n",
    "with": "with open('f.txt') as f:\n    pass\n",
    "type alias": "type Port = int\n",
    "second text": '"""A text that is not first."""\n',
    "assert": "assert True\n",
    "del": "del os\n",
    "raise": "raise SystemExit(0)\n",
    "match": "match 1:\n    case 1:\n        pass\n    case _:\n        pass\n",
}


@pytest.mark.parametrize("kind", list(FORBIDDEN_TOP))
def test_top_forbidden_statement(tmp_path: Path, kind: str) -> None:
    # Line 1 edition, 2 import, 3-4 blank, 5-8 the class, 9-10 blank, 11 the statement.
    src = "edition 2027\nimport os\n\n\n" + GOOD_CLASS + "\n\n" + FORBIDDEN_TOP[kind]
    assert src.splitlines()[10] == FORBIDDEN_TOP[kind].splitlines()[0]
    b = _build(tmp_path, {"main.bogo": src})
    found = _errs(b, TOP_MSG)
    assert len(found) == 1, show(b)  # one message per statement, also for a block of several lines
    d = found[0]
    assert (d.line, d.col) == (11, 1), show(b)
    assert d.hint == TOP_HINT, show(b)
    assert not b.ok


def test_top_forbidden_before_the_class(tmp_path: Path) -> None:
    src = "edition 2027\nimport os\nx: int = 1\n" + GOOD_CLASS
    b = _build(tmp_path, {"main.bogo": src})
    assert _lines(b, TOP_MSG) == [3], show(b)


def test_top_one_message_per_statement(tmp_path: Path) -> None:
    src = "edition 2027\nx: int = 1\ny: int = 2\nprint(x)\n" + GOOD_CLASS + "def f() -> None:\n    pass\n"
    b = _build(tmp_path, {"main.bogo": src})
    assert _lines(b, TOP_MSG) == [2, 3, 4, 9], show(b)


def test_top_docstring_after_import_refused(tmp_path: Path) -> None:
    src = 'edition 2027\nimport os\n"""Not first."""\n' + GOOD_CLASS
    b = _build(tmp_path, {"main.bogo": src})
    assert _lines(b, TOP_MSG) == [3], show(b)


def test_top_two_texts_second_refused(tmp_path: Path) -> None:
    src = 'edition 2027\n"""First."""\n"""Second."""\n' + GOOD_CLASS
    b = _build(tmp_path, {"main.bogo": src})
    assert _lines(b, TOP_MSG) == [3], show(b)


def test_top_number_expression_refused(tmp_path: Path) -> None:
    src = "edition 2027\n42\n" + GOOD_CLASS
    b = _build(tmp_path, {"main.bogo": src})
    assert _lines(b, TOP_MSG) == [2], show(b)


def test_top_rule_refused(tmp_path: Path) -> None:
    src = 'edition 2027\nrule "has hostname" for d:\n    config.has("hostname")\n' + GOOD_CLASS
    b = _build(tmp_path, {"main.bogo": src})
    assert not b.ok
    assert 2 in [d.line for d in b.diags if d.level == "error"], show(b)


def test_edition_line_not_first_refused(tmp_path: Path) -> None:
    src = "import os\nedition 2027\n" + GOOD_CLASS
    b = _build(tmp_path, {"main.bogo": src})
    assert not b.ok, show(b)


# =============================================================================================
# 56.2 The body of a class
# =============================================================================================

ALLOWED_MEMBERS = {
    "docstring": '    """The describing text."""\n',
    "ellipsis": "    ...\n",
    "pass": "    pass\n",
    "typed field": "    count: int = 0\n",
    "net field": "    routers: list[IP] = [10.20.30.1, 10.20.30.2]\n",
    "declared field": "    name: str\n",
    "method": "    def hello(self) -> str:\n        return 'hi'\n",
    "async method": "    async def later(self) -> None:\n        pass\n",
    "class method": "    @classmethod\n    def make(cls) -> int:\n        return 1\n",
    "property": "    @property\n    def size(self) -> int:\n        return 2\n",
    "static method": "    @staticmethod\n    def helper() -> int:\n        return 3\n",
    "inner class": '    class Inner:\n        """Inner."""\n        size: int = 3\n\n        def area(self) -> int:\n            return self.size * 2\n',
    "type alias": "    type Port = int\n",
    "rule": '    rule "has hostname" for d:\n        config.has("hostname")\n',
    "on": "    on syslog port 55140 from [127.0.0.1] as e:\n        print(e)\n",
    "comment": "    # a comment\n",
}


@pytest.mark.parametrize("kind", list(ALLOWED_MEMBERS))
def test_class_body_allowed_member(tmp_path: Path, kind: str) -> None:
    src = "edition 2027\n\n\nclass Main:\n" + ALLOWED_MEMBERS[kind] + "\n" + MAIN
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)


def test_class_body_untyped_field_not_refused_by_class_rule(tmp_path: Path) -> None:
    # 56.2: "fields (with or without a written type)".
    src = "edition 2027\n\n\nclass Main:\n    limit = 5\n" + MAIN
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert not _errs(b, BODY_MSG), show(b)
    assert not _errs(b, TOP_MSG), show(b)


FORBIDDEN_MEMBERS = {
    "for": "    for i in range(3):\n        print(i)\n",
    "while": "    while False:\n        pass\n",
    "if": "    if True:\n        x: int = 1\n",
    "print": "    print('hi')\n",
    "try": "    try:\n        pass\n    except Exception:\n        pass\n",
    "with": "    with open('f.txt') as f:\n        pass\n",
    "import": "    import os\n",
    "from import": "    from os import sep\n",
    "assert": "    assert True\n",
    "raise": "    raise SystemExit(0)\n",
    "match": "    match 1:\n        case _:\n            pass\n",
    "number expression": "    42\n",
}


@pytest.mark.parametrize("kind", list(FORBIDDEN_MEMBERS))
def test_class_body_forbidden_member(tmp_path: Path, kind: str) -> None:
    # Lines: 1 edition, 2-3 blank, 4 class, 5 the member.
    src = "edition 2027\n\n\nclass Main:\n" + FORBIDDEN_MEMBERS[kind] + MAIN
    b = _build(tmp_path, {"main.bogo": src})
    found = _errs(b, BODY_MSG)
    assert [d.line for d in found] == [5], show(b)
    assert found[0].hint == BODY_HINT, show(b)
    assert not b.ok


def test_class_body_augmented_assignment_refused(tmp_path: Path) -> None:
    src = "edition 2027\n\n\nclass Main:\n    count: int = 0\n    count += 1\n" + MAIN
    b = _build(tmp_path, {"main.bogo": src})
    assert _lines(b, BODY_MSG) == [6], show(b)


def test_class_body_second_text_refused(tmp_path: Path) -> None:
    # 56.2 names "a describing text"; a later bare text is a loose statement.
    src = 'edition 2027\n\n\nclass Main:\n    """First."""\n    count: int = 0\n    """Second."""\n' + MAIN
    b = _build(tmp_path, {"main.bogo": src})
    assert _lines(b, BODY_MSG) == [7], show(b)


def test_class_body_several_loose_lines_each_reported(tmp_path: Path) -> None:
    src = "edition 2027\n\n\nclass Main:\n    print(1)\n    count: int = 0\n    print(2)\n" + MAIN
    b = _build(tmp_path, {"main.bogo": src})
    assert _lines(b, BODY_MSG) == [5, 7], show(b)


def test_class_inside_class_obeys_rule(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            class Inner:
                size: int = 3
                for i in range(2):
                    pass

            @staticmethod
            def main(args: list[str]) -> None:
                pass
        """)
    b = _build(tmp_path, {"main.bogo": src})
    assert _lines(b, BODY_MSG) == [7], show(b)


def test_class_inside_method_obeys_rule(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                class Local:
                    size: int = 3
                    print("loose")

                print(Local.size)
        """)
    b = _build(tmp_path, {"main.bogo": src})
    assert _lines(b, BODY_MSG) == [9], show(b)


def test_python_class_features_stay(tmp_path: Path) -> None:
    src = code("""\
        edition 2027
        from dataclasses import dataclass
        from enum import Enum
        from typing import Protocol


        class Named(Protocol):
            def label(self) -> str: ...


        class Colour(Enum):
            RED = 1
            GREEN = 2


        @dataclass
        class Port:
            name: str
            speed: int = 1000

            def label(self) -> str:
                return f"{self.name}/{self.speed}"


        class FastPort(Port):
            @property
            def fast(self) -> bool:
                return self.speed >= 1000

            @classmethod
            def make(cls, name: str) -> FastPort:
                return cls(name, 10000)


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                p: FastPort = FastPort.make("Gi1")
                n: Named = p
                print(n.label(), p.fast, Colour.GREEN.name)
        """)
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)
    p = run_prog(tmp_path, "main.bogo")
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.strip() == "Gi1/10000 True GREEN"


def test_all_of_python_inside_a_method(tmp_path: Path) -> None:
    src = code("""\
        edition 2027
        import contextlib


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                def double(n: int) -> int:
                    return n * 2

                class Local:
                    \"\"\"A local class that obeys the rule.\"\"\"
                    size: int = 4

                    def area(self) -> int:
                        return self.size * self.size

                total: int = 0
                for i in range(3):
                    total += double(i)
                while total > 100:
                    total -= 1
                with contextlib.suppress(ValueError):
                    int("x")
                try:
                    raise KeyError("k")
                except KeyError:
                    total += 1
                squares: list[int] = [i * i for i in range(3)]
                match total:
                    case 7:
                        print("seven", Local().area(), squares, (lambda x: x + 1)(1))
                    case _:
                        print("other", total)
        """)
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)
    p = run_prog(tmp_path, "main.bogo")
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.strip() == "seven 16 [0, 1, 4] 2"


def test_bogolang_statements_inside_a_method(tmp_path: Path) -> None:
    src = code("""\
        edition 2027


        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                hosts: list[IP] = [10.20.30.1, 192.0.2.1]
                for h in hosts where h in 10.20.30.0/24:
                    print(h)
        """)
    b = _build(tmp_path, {"main.bogo": src}, main=True)
    assert b.ok, show(b)
    p = run_prog(tmp_path, "main.bogo")
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.strip() == "10.20.30.1"
