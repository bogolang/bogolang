"""Independent tests of DESIGN.md 87.3: an Untyped object found by its type (limit 13.6).

Written from 87.3 and from rule 6.6 and limit 13.6 of the reference before the code of the rule
was read. A line that only the type finds gets a warning in edition 2027; a line the rule by names
refuses stays an error with the same words; one place gets one finding."""
from __future__ import annotations

from pathlib import Path

import pytest
from conftest import code, in_main, make_build, show

from bogolang import checker, typemap

MSG = "this result has no type yet"

# a package with no types: a plain .py file beside the program
OLD = code("""\
    class Conn:
        def count(self):
            return 7

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def connect():
        return Conn()

    def many():
        return [Conn(), Conn()]

    def table():
        return {"a": Conn()}

    def pair():
        return (1, Conn())
    """)

# the lines every program below starts with, inside main
HEAD = """\
    conn: Untyped = old.connect()
    ts: list[Untyped] = old.many()
    d: dict[str, Untyped] = old.table()
    pair: tuple[int, Untyped] = old.pair()
    maybe: Untyped | None = old.connect()
    """


def _build(tmp_path: Path, body: str, top: str = "") -> tuple[checker.Build, list[str]]:
    text = in_main(code(HEAD) + code(body), top="import old\n" + code(top))
    return make_build(tmp_path, {"old.py": OLD, "main.bogo": text}), text.splitlines()


def _line(lines: list[str], snippet: str) -> int:
    (n,) = [i for i, s in enumerate(lines, 1) if snippet in s]
    return n


def _found(b: checker.Build) -> list[tuple[int, str]]:
    """(line, level) of every finding of rule 6.6."""
    return sorted((d.line, d.level) for d in b.diags if d.message == MSG)


# Each case: the body, and the text of the one line that must get the warning.
WARNED = {
    "item of a list": ("x = ts[0]\nprint(x)\n", "x = ts[0]"),
    "value of a dict": ('v = d["a"]\nprint(v)\n', 'v = d["a"]'),
    "result on an item": ("n = ts[0].count()\nprint(n)\n", "n = ts[0].count()"),
    "name of an unpacking": ("k, u = pair\nprint(k, u)\n", "k, u = pair"),
    "a tuple that holds one": ("p = pair\nprint(p)\n", "p = pair"),
    "a choice with None": ("m = maybe\nprint(m)\n", "m = maybe"),
    "a whole list": ("copy = ts\nprint(copy)\n", "copy = ts"),
    "result inside a for over a list": ("for t in ts:\n    n = t.count()\n    print(n)\n", "n = t.count()"),
    "list made by a comprehension": ("cs = [t.count() for t in ts]\nprint(cs)\n", "cs = [t.count() for t in ts]"),
    "list built from two names (87.3 to decide)": ("both = [conn, conn]\nprint(both)\n", "both = [conn, conn]"),
    "walrus": ("if (w := ts[0]) is not None:\n    print(w)\n", "(w := ts[0])"),
    "a method result that holds one": ("r = Shop.all()\nprint(r)\n", "r = Shop.all()"),
    "an attribute that holds one": ("s: Shop = Shop()\ny = s.items[0]\nprint(y)\n", "y = s.items[0]"),
}

SHOP = """\
    class Shop:
        def __init__(self) -> None:
            self.items: list[Untyped] = old.many()

        @staticmethod
        def all() -> list[Untyped]:
            got: list[Untyped] = old.many()
            return got
    """


@pytest.mark.parametrize("case", list(WARNED))
def test_a_line_only_the_type_finds_gets_a_warning(case: str, tmp_path: Path) -> None:
    body, snippet = WARNED[case]
    b, lines = _build(tmp_path, body, top=SHOP)
    assert _found(b) == [(_line(lines, snippet), "warning")], show(b)
    assert b.ok, show(b)  # a warning does not stop the program (87.1)


SILENT = {
    "a written type": "x: Untyped = ts[0]\nprint(x)\n",
    "a written plain type": "n: int = ts[0].count()\nprint(n)\n",
    "a written container type": "both: list[Untyped] = [conn, conn]\nprint(both)\n",
    "a written choice": "m: Untyped | None = maybe\nprint(m)\n",
    "a result handed to a call": "print(ts[0].count())\nprint(d['a'])\n",
    "the name of a for": "for t in ts:\n    print(t)\n",
    "the name of a with": "with ts[0] as c:\n    print(c)\n",
    "the name of a comprehension": "print([t for t in ts])\n",
    "plain typed values": "n = 3\nk, s = (1, 'a')\nxs = [n, n]\nprint(n, k, s, xs)\n",
    "a typed result taken in a for": "for t in ts:\n    n: int = t.count()\n    print(n)\n",
}


@pytest.mark.parametrize("case", list(SILENT))
def test_lines_6_6_allows_get_no_finding(case: str, tmp_path: Path) -> None:
    b, _ = _build(tmp_path, SILENT[case])
    assert _found(b) == [] and b.ok, show(b)


def test_an_object_of_a_class_with_written_types_gets_no_finding(tmp_path: Path) -> None:
    # added after the code was read (DESIGN.md 87.12): a NamedTuple was taken for a plain tuple
    top = code(SHOP) + "class Pt(NamedTuple):\n    n: int\n    c: Untyped\n"
    b, _ = _build(tmp_path, "s = Shop()\np = Pt(1, conn)\nprint(s, p)\n", top="from typing import NamedTuple\n" + top)
    assert _found(b) == [] and b.ok, show(b)


def test_what_the_name_rule_refuses_stays_one_error(tmp_path: Path) -> None:
    b, lines = _build(tmp_path, "n = conn.count()\nprint(n)\n")
    assert _found(b) == [(_line(lines, "n = conn.count()"), "error")], show(b)


def test_the_warning_has_the_hint_of_the_error(tmp_path: Path) -> None:
    err, _ = _build(tmp_path / "a", "n = conn.count()\nprint(n)\n")
    warn, _ = _build(tmp_path / "b", "n = ts[0].count()\nprint(n)\n")
    (e,) = [d for d in err.diags if d.message == MSG]
    (w,) = [d for d in warn.diags if d.message == MSG]
    assert e.hint and w.hint == e.hint + "\nIn the next edition this is an error."


def test_a_renamed_variable_is_found_once(tmp_path: Path) -> None:
    # 87.3 does not say whether the rule by names follows `u = conn`; either way the line gets
    # exactly one finding.
    b, lines = _build(tmp_path, "u = conn\nprint(u)\n")
    found = _found(b)
    assert [line for line, _ in found] == [_line(lines, "u = conn")], show(b)


def test_each_place_is_reported_once(tmp_path: Path) -> None:
    b, lines = _build(tmp_path, "x = ts[0]\ny = ts[1]\nprint(x, y)\n")
    assert _found(b) == [(_line(lines, "x = ts[0]"), "warning"), (_line(lines, "y = ts[1]"), "warning")], show(b)


def test_a_value_the_check_could_not_type_gives_no_finding(tmp_path: Path) -> None:
    b, lines = _build(tmp_path, "x = nowhere[0]\nprint(x)\n")
    assert not b.ok  # the unknown name is the error
    assert _found(b) == [], show(b)


def test_without_the_map_the_check_is_that_of_0_1_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(*args: object) -> None:
        raise RuntimeError("no build function")

    monkeypatch.setattr(typemap, "run", fails)
    b, _ = _build(tmp_path, "x = ts[0]\nprint(x)\n")
    assert b.types is None
    assert _found(b) == [] and b.ok, show(b)


def test_the_warning_does_not_stop_the_run(tmp_path: Path) -> None:
    b, _ = _build(tmp_path, "n = ts[0].count()\nprint(n)\n")
    assert b.ok and [d.level for d in b.diags if d.message == MSG] == ["warning"], show(b)
