"""DESIGN.md 53.6: every new feature of Python 3.15 is usable in a .bogo file, inside the class rule."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from conftest import build_and_run, make_build, show, where

pytestmark = pytest.mark.skipif(sys.version_info < (3, 15), reason="the new syntax needs the Python 3.15 engine")

LIB = """\
edition 2027


class Tools:
    @staticmethod
    def twice(n: int) -> int:
        return n * 2
"""

MAIN = """\
edition 2027
lazy import json
lazy from ipaddress import ip_address
lazy import tools


class Main:
    groups: list[list[int]] = [[1, 2], [3]]

    @staticmethod
    def main(args: list[str]) -> None:
        flat = [*g for g in Main.groups]
        merged = {**d for d in [{"a": 1}, {"b": 2}]}
        seen = {*g for g in Main.groups}
        fixed = frozendict(a=1, b=2)
        nets = [10.20.30.0/24, 10.20.40.0/24]
        print(flat, merged, sorted(seen), fixed["a"], json.dumps([1]), ip_address("10.20.30.1"))
        print(tools.Tools.twice(len(nets)), [*n.split(25) for n in nets][3])
"""


def test_new_syntax_checks_and_runs(tmp_path: Path) -> None:
    r = build_and_run(tmp_path, {"main.bogo": MAIN, "tools.bogo": LIB})
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["[1, 2, 3] {'a': 1, 'b': 2} [1, 2, 3] 1 [1] 10.20.30.1", "4 10.20.40.128/25"]


def test_a_lazy_import_brings_a_bogo_file_of_a_single_program(tmp_path: Path) -> None:
    """A program outside a project is checked with the .bogo files it imports: a lazy import counts."""
    from bogolang.checker import build

    root = tmp_path / "src"
    root.mkdir()
    (root / "main.bogo").write_text(MAIN, encoding="utf-8")
    (root / "tools.bogo").write_text(LIB, encoding="utf-8")
    (root / "broken.bogo").write_text("edition 2027\nx = 1\n", encoding="utf-8")  # a neighbour, not imported
    b = build(root / "main.bogo", root, tmp_path / "gen", lone=True, main=True)
    assert b.ok, show(b)
    assert (tmp_path / "gen" / "tools.py").is_file()


def test_a_type_mistake_in_the_new_syntax_is_found(tmp_path: Path) -> None:
    bad = MAIN.replace("flat = [*g for g in Main.groups]", "flat: list[str] = [*g for g in Main.groups]")
    b = make_build(tmp_path, {"main.bogo": bad, "tools.bogo": LIB})
    assert ("main.bogo", 12) in where(b), show(b)
