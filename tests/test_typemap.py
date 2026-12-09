"""The map of the types of the expressions (DESIGN.md 87.2), with two of its guards: the type
checker of tools/versions.txt gives the map, and a check that cannot have the map gives the same
result by the call of before. Each test checks one or two programs in this process."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from bogolang import checker, cli, typemap

REPO = Path(__file__).resolve().parent.parent

GOOD = '''edition 2027


class Probe:
    @staticmethod
    def main(args: list[str]) -> None:
        d: Duration = 5min
        r: Rate = 20Mbps
        maybe: Duration | None = d
        xs: list[Duration] = [d, d]
        pair: tuple[str, Duration] = ("café été", d)
        table: dict[str, list[Rate]] = {"é": [r]}
        print(d == d, maybe, xs, pair, table, len("ü") + 1)
'''

BAD = '''edition 2027
import json


class Probe:
    @staticmethod
    def main(args: list[str]) -> None:
        d: Duration = 5min
        n: int = d
        x = json.loads("3")
        print(n, x, "é", d.nothing)
'''


def _check(tmp_path: Path, text: str) -> checker.Build:
    src = tmp_path / "probe.bogo"
    src.write_text(text, encoding="utf-8", newline="\n")
    return cli._build(src, show=False)[0]


def _places(b: checker.Build) -> dict[str, tuple[int, int, int, int]]:
    """Each expression of the generated Python by its text, at the place ast gives it."""
    gen = next(b.gen.with_name("gen-check").rglob("probe.py"))
    text = gen.read_text(encoding="utf-8")
    return {f"{n.lineno}:{ast.get_source_segment(text, n)}": (n.lineno, n.col_offset, n.end_lineno or 0, n.end_col_offset or 0)
            for n in ast.walk(ast.parse(text)) if isinstance(n, ast.expr)}


def test_the_pinned_type_checker_gives_the_map(tmp_path: Path) -> None:
    import mypy.version

    pinned = re.search(r"^mypy==(\S+)$", (REPO / "tools" / "versions.txt").read_text(encoding="utf-8"), re.M)
    assert pinned is not None, "tools/versions.txt names no version of mypy"
    assert mypy.version.__version__ == pinned[1], (
        f"The type checker installed is mypy {mypy.version.__version__}, but tools/versions.txt pins {pinned[1]}. "
        "The map of DESIGN.md 87.2 is proven on the pinned one only: install it, or prove the new one first.")
    b = _check(tmp_path, GOOD)
    assert b.ok, b.diags
    assert b.types is not None, (f"mypy {pinned[1]} gave no map of the types (DESIGN.md 87.2). The check fell back "
                                 "to the call of before. A newer type checker enters only when this test passes.")
    m = b.types[(tmp_path / "probe.bogo").resolve()]
    at = _places(b)

    def kind(key: str) -> typemap.ExprType:
        t = m.type_at(*at[key])
        assert t is not None, key
        return t

    duration, rate = "bogolang.units.Duration", "bogolang.units.Rate"
    assert kind("8:d").classes() == {duration} and kind("8:d").holds(duration)
    assert kind("9:r").classes() == {rate} and not kind("9:r").holds(duration)
    assert kind("10:maybe").classes() == {duration}  # None taken off
    assert kind("11:[d, d]").classes() == {"builtins.list"} and kind("11:[d, d]").holds(duration)
    # past letters outside ASCII on the same line
    assert kind('12:("café été", d)').holds(duration) and kind("12:d").classes() == {duration}
    assert kind('13:{"é": [r]}').holds(rate) and not kind('13:{"é": [r]}').holds(duration)
    assert kind('14:len("ü") + 1').classes() == {"builtins.int"}
    assert kind("14:d == d").classes() == {"builtins.bool"}
    assert kind("14:print").classes() == frozenset()  # a function is not a class
    assert m.type_at(8, 0, 8, 1) is None  # no expression spans this place


# DESIGN.md 89.21 and 89.5: what the extended map (typemap.EXTRA, asked by the worker of bogo lsp)
# reads of the type checker, beyond the map of the check. A newer type checker enters only when
# each is there and the test below passes.
EXTRA_READ = {
    "mypy.build.State": ["xpath"], "mypy.build.BuildManager": ["options", "modules", "search_paths"],
    "mypy.nodes.NameExpr": ["node", "name"], "mypy.nodes.MemberExpr": ["node", "name", "expr"],
    "mypy.nodes.TypeInfo": ["fullname", "names", "mro", "get", "defn", "fallback_to_any", "metaclass_type",
                            "calculate_metaclass_type"],
    "mypy.nodes.Decorator": ["func"], "mypy.nodes.OverloadedFuncDef": ["items", "impl"],
    "mypy.nodes.FuncBase": ["type", "is_static", "is_property"],
    "mypy.nodes.SymbolNode": ["line", "column", "fullname"], "mypy.nodes.SymbolTableNode": ["node"],
    "mypy.types.CallableType": ["is_type_obj", "type_object", "ret_type", "arg_types"], "mypy.types.TypeType": ["item"],
    "mypy.types.Overloaded": ["items"], "mypy.options.Options": [],
    "mypy.messages.format_type_bare": [], "mypy.messages.pretty_callable": [],
    "mypy.lookup.lookup_fully_qualified": [], "mypy.typeops.bind_self": [],
    # the names a file defines, at their own place (DESIGN.md 89.6 row 4, ruling of part 3)
    "mypy.nodes.ClassDef": ["info", "defs", "name", "line", "column", "type_vars"], "mypy.nodes.Block": ["body"],
    "mypy.nodes.FuncDef": ["arguments", "name", "is_class", "is_static", "is_property", "type", "line", "column", "body"],
    "mypy.nodes.Argument": ["variable", "line", "column"], "mypy.nodes.Var": ["name", "type"],
    "mypy.nodes.MypyFile": ["defs", "names", "imports"],
    # a class name written after a colon (DESIGN.md 90.59, step 6a: A1 and A2)
    "mypy.nodes.AssignmentStmt": ["type", "rvalue"], "mypy.nodes.IfStmt": ["body", "else_body"],
    "mypy.nodes.ForStmt": ["body", "else_body"], "mypy.nodes.WhileStmt": ["body", "else_body"],
    "mypy.nodes.WithStmt": ["body"], "mypy.nodes.TryStmt": ["body", "handlers", "else_body", "finally_body"],
    "mypy.nodes.MatchStmt": ["bodies"], "mypy.nodes.TypeAlias": [],
    "mypy.nodes.Context": ["line", "column", "end_line", "end_column"], "mypy.nodes.TempNode": ["no_rhs"],
    "mypy.types.Instance": ["type", "args"], "mypy.types.UnionType": ["items"], "mypy.types.TupleType": ["items"],
    # the defaults of the type parameters of a class, whose places mark the arguments the type checker
    # filled in (90.59 A2, the code review of step 6a; TypeInfo.defn and ClassDef.type_vars above)
    "mypy.types.TypeVarLikeType": ["default"], "mypy.types.UnpackType": ["type"],
    # the full name of a name of a package and the folders of the run (90.59, step 6b: P1 and W3);
    # RefExpr.node tells a module before the dot, which gives no receiver (P1 point 5)
    "mypy.modulefinder.SearchPaths": ["package_path"], "mypy.nodes.RefExpr": ["node"],
    # the amendment of the code review of step 6b: the module the program named (L-D28: its imports,
    # and MypyFile.names and .imports above); TypeInfo.fallback_to_any above, the type checker's own
    # mark of a base it treats as Any (L-D29); TypeInfo.metaclass_type and calculate_metaclass_type
    # above, the metaclass of a class reached as an object (L-D38, the second code review)
    "mypy.nodes.ImportFrom": ["id", "names", "relative"], "mypy.nodes.ImportAll": [],
}


# DESIGN.md 89.35: what the check reads of the type checker's finder, to stub a package with no types
FINDER_READ = {
    "mypy.build.default_data_dir": [], "mypy.main.process_options": [],
    "mypy.modulefinder.compute_search_paths": [], "mypy.modulefinder.FindModuleCache": ["find_module"],
    "mypy.modulefinder.SearchPaths": ["package_path"],
    "mypy.modulefinder.ModuleNotFoundReason": ["FOUND_WITHOUT_TYPE_HINTS", "APPROVED_STUBS_NOT_INSTALLED"],
}


def test_the_pinned_type_checker_finds_yaml_with_no_types(tmp_path: Path) -> None:
    import importlib

    for path, names in FINDER_READ.items():
        module, name = path.rsplit(".", 1)
        obj = getattr(importlib.import_module(module), name, None)
        assert obj is not None, path
        for n in names:
            assert hasattr(obj, n), f"{path}.{n}"
    # the cases t34 to t40 of conformance/06_types use yaml as the package with no types
    found = typemap.without_types(checker._mypy_args(None, tmp_path / "cache"), ["yaml", "yaml.resolver", "json"])
    assert found == ["yaml", "yaml.resolver"], (
        "The type checker no longer finds yaml with no types. The conformance cases t34 to t40 then test "
        "nothing of DESIGN.md 89.35: give them another package with no types.")


def test_the_pinned_type_checker_gives_the_extended_map(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    for path, names in EXTRA_READ.items():
        module, name = path.rsplit(".", 1)
        obj = getattr(importlib.import_module(module), name, None)
        assert obj is not None, path
        for n in names:
            assert hasattr(obj, n) or any(n in getattr(c, "__slots__", ()) for c in obj.__mro__), f"{path}.{n}"
    monkeypatch.setattr(typemap, "EXTRA", True)
    b = _check(tmp_path, '''edition 2027


class Link:
    name: str = "é"

    def label(self, prefix: str) -> str:
        return prefix + self.name


class Probe:
    @staticmethod
    def main(args: list[str]) -> None:
        link: Link = Link()
        r: PingResult = ping(192.0.2.1)
        print("é", link.label("x"), r.loss)
''')
    assert b.ok and b.types is not None, b.diags
    m = b.types[(tmp_path / "probe.bogo").resolve()]
    gen = str(next(b.gen.with_name("gen-check").rglob("probe.py")))
    got = {(i.place[0], i.name): i for i in m.info if i.name}

    def row(line: int, name: str) -> tuple[object, ...]:
        i = got[(line, name)]
        return i.role, i.text, i.where, i.classes

    # lines of the generated file: one more than the source, for the import line at its top
    assert row(17, "label") == ("def", "def label(prefix: str) -> str", (gen, 8, 4), ())
    assert got[(17, "link")].place == (17, 19, 17, 23)  # in characters past the letter outside ASCII (mypy says 18)
    assert row(17, "link") == ("value", "Link", (gen, 15, 8), ("probe.Link",))
    assert row(15, "Link")[:2] == ("class", "Link")
    assert got[(16, "ping")].where is None  # a built-in name comes from the cache: no place
    assert row(17, "loss") == ("value", "Percent", None, ("bogolang.units.Percent",))
    assert m.members["probe.Link"] == {"name": ("value", "str", ("builtins.str",)),
                                       "label": ("def", "def label(prefix: str) -> str", ())}
    assert len(m.members["bogolang.reach.PingResult"]) == 11
    # the names the file defines, at the place of the name: a class, a def, self, a parameter
    assert got[(5, "Link")].place == (5, 6, 5, 10) and row(5, "Link") == ("class", "Link", (gen, 5, 0), ("probe.Link",))
    assert got[(8, "label")].place == (8, 8, 8, 13) and row(8, "label")[:2] == ("def", "def label(prefix: str) -> str")
    assert row(8, "self")[:2] == ("value", "Link") and row(8, "self")[3] == ("probe.Link",)
    assert row(8, "prefix")[:2] == ("value", "str")
    monkeypatch.setattr(typemap, "EXTRA", False)
    plain = _check(tmp_path, GOOD).types
    assert plain is not None and all(not t.info and not t.members for t in plain.values())  # bogo check reads none of it


def test_an_item_of_a_list_of_untyped_objects(tmp_path: Path) -> None:
    b = _check(tmp_path, '''edition 2027
import json


class Probe:
    @staticmethod
    def main(args: list[str]) -> None:
        t: Untyped = json.loads("[1]")
        xs: list[Untyped] = [t, t]
        print(xs[0])
''')
    assert b.ok and b.types is not None, b.diags
    t = b.types[(tmp_path / "probe.bogo").resolve()].type_at(*_places(b)["11:xs[0]"])
    assert t is not None and t.holds("bogolang.runtime.Untyped")


def test_a_named_tuple_is_a_class_not_a_container(tmp_path: Path) -> None:
    # DESIGN.md 87.12: its fields have written types, as those of any class; a plain tuple is looked into
    b = _check(tmp_path, '''edition 2027
import json
from typing import NamedTuple


class Pt(NamedTuple):
    c: Untyped


class Probe:
    @staticmethod
    def main(args: list[str]) -> None:
        t: Untyped = json.loads("[1]")
        print(Pt(t), (1, t))
''')
    assert b.ok and b.types is not None, b.diags
    m, places = b.types[(tmp_path / "probe.bogo").resolve()], _places(b)
    named, plain = m.type_at(*places["15:Pt(t)"]), m.type_at(*places["15:(1, t)"])
    assert named is not None and not named.holds("bogolang.runtime.Untyped")
    assert named.classes() == {"probe.Pt"}
    assert plain is not None and plain.holds("bogolang.runtime.Untyped")


def test_the_bases_of_a_type_and_the_items_that_in_compares_with(tmp_path: Path) -> None:
    # DESIGN.md 87.4: a class made from a unit keeps the unit among its bases; `in` compares with
    # the items of a container that takes any value, and the type checker judges the others
    b = _check(tmp_path, """edition 2027


class Uplink(Rate):
    'A rate.'


class Probe:
    @staticmethod
    def main(args: list[str]) -> None:
        u: Uplink = Uplink(1, "Gbps")
        n: Net = 192.0.2.0/24
        t: Duration = 5s
        v: VlanSet = vlan"10"
        d: dict[Rate, str] = {u: "a"}
        print(u, [u], (u, t), d, range(3), n, "ab", v, {t})
""")
    assert b.ok and b.types is not None, b.diags
    m, places = b.types[(tmp_path / "probe.bogo").resolve()], _places(b)

    def kind(key: str) -> typemap.ExprType:
        t = m.type_at(*places[key])
        assert t is not None, key
        return t

    rate, duration = "bogolang.units.Rate", "bogolang.units.Duration"
    u = kind("17:u")
    assert u.classes() == {"probe.Uplink"} and {"probe.Uplink", rate} <= u.bases() and u.items() is None

    def items(key: str) -> frozenset[str]:
        got = kind(key).items()
        assert got is not None, key
        return got.classes()

    assert items("17:[u]") == {"probe.Uplink"}
    assert items("17:(u, t)") == {"probe.Uplink", duration}
    assert items("17:d") == {rate}  # the keys of a dictionary
    assert items("17:range(3)") == {"builtins.int"}
    assert items("17:{t}") == {duration}
    for own in ("17:n", '17:"ab"', "17:v"):  # a subnet, a text, a VLAN set: their own `in`
        assert kind(own).items() is None, own


def test_each_file_of_a_project_with_a_sub_folder_has_a_map(tmp_path: Path) -> None:
    # the file of the sub-folder is the module tools.helper: a name with a dot keeps its map too
    root = tmp_path / "proj"
    (root / "tools").mkdir(parents=True)
    (root / "bogo.toml").write_text('[project]\nname = "p"\nedition = "2027"\nengine = "3.15"\n', encoding="utf-8")
    (root / "main.bogo").write_text('''edition 2027
from tools.helper import Helper


class Main:
    @staticmethod
    def main(args: list[str]) -> None:
        print(Helper.wait())
''', encoding="utf-8", newline="\n")
    (root / "tools" / "helper.bogo").write_text('''edition 2027


class Helper:
    @staticmethod
    def wait() -> Duration:
        w: Duration = 5min
        return w
''', encoding="utf-8", newline="\n")
    # as bogo check does for a project, without making its environment (as tests/test_cache.py does)
    b = checker.build(root / "main.bogo", root, root / ".bogo" / "gen", project_edition="2027")
    assert b.ok and b.types is not None, b.diags
    assert set(b.types) == {(root / "main.bogo").resolve(), (root / "tools" / "helper.bogo").resolve()}
    helper = b.types[(root / "tools" / "helper.bogo").resolve()]
    gen = (root / ".bogo" / "gen-check" / "tools" / "helper.py").read_text(encoding="utf-8")
    returned = next(n for n in ast.walk(ast.parse(gen)) if isinstance(n, ast.Return))
    assert returned.value is not None
    v = returned.value
    t = helper.type_at(v.lineno, v.col_offset, v.end_lineno or 0, v.end_col_offset or 0)
    assert t is not None and t.classes() == {"bogolang.units.Duration"}  # a name inside a method body


@pytest.mark.parametrize("text", [GOOD, BAD], ids=["clean", "with errors"])
def test_without_the_map_the_check_is_the_same(text: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    new = _check(tmp_path, text)
    assert new.types is not None

    def fails(*args: object) -> None:
        raise RuntimeError("no build function")

    monkeypatch.setattr(typemap, "run", fails)
    old = _check(tmp_path, text)
    assert old.types is None  # the result says it has no map
    assert (old.ok, old.diags, old.untyped, old.files) == (new.ok, new.diags, new.untyped, new.files)
    assert new.ok == (text is GOOD)
