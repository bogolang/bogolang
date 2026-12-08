"""DESIGN.md 70: three rules of the check, tested from the contract, not from the code.

70.1 a result of an Untyped object gets its type on its line; 70.2 the built-in `type` as a value;
70.3 an import of a package that is not installed. Language reference 6.4 to 6.6, 10.4.1, 13.6.

A line to be refused ends with the comment `# R`. Each test compares the set of lines with an
error with the set of marked lines, so a false alarm and a missed refusal both show by line.
Packages "not installed" have invented names (nopkg_...). Nothing is installed or downloaded;
the one environment made here is an empty venv with no pip. Nothing contacts another machine.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from conftest import code, in_main, make_build, run_prog, show, where

from bogolang.checker import build

# A plain Python file with no types beside the program: the source of the Untyped objects.
LIB = code('''\
    class Thing:
        def __init__(self):
            self.items = [1, 2, 3]
            self.data = {"a": 1}

        def count(self):
            return len(self.items)

        def pair(self):
            return (1, 2)

        def rows(self):
            return [{"a": 1}, {"a": 2}]

        def open(self):
            return self

        def close(self):
            return None

        def child(self):
            return self

        async def fetch(self):
            return 1

        def __iter__(self):
            return iter(self.rows())

        def __getitem__(self, k):
            return self.data[k]

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False


    def make():
        return Thing()
    ''')

NO_TYPE = "this result has no type yet"


# --- helpers -------------------------------------------------------------------------------------


def marked(text: str, mark: str = "# R") -> set[tuple[str, int]]:
    return {("main.bogo", i) for i, line in enumerate(text.splitlines(), 1) if line.rstrip().endswith(mark)}


def line_of(text: str, piece: str) -> int:
    hits = [i for i, line in enumerate(text.splitlines(), 1) if piece in line]
    assert len(hits) == 1, (piece, hits)
    return hits[0]


def col_of(text: str, piece: str) -> int:
    """1-based column of the start of piece on its line."""
    return text.splitlines()[line_of(text, piece) - 1].index(piece) + 1


def diags_at(b, line: int, file: str = "main.bogo"):  # type: ignore[no-untyped-def]
    return [d for d in b.diags if d.line == line and d.level == "error" and Path(d.path).name == file]


def lib_build(tmp_path: Path, text: str, **more: str):  # type: ignore[no-untyped-def]
    return make_build(tmp_path, {"main.bogo": text, "lib.py": LIB, **more})


# =================================================================================================
# 70.1 A result of an Untyped object gets its type on its line
# =================================================================================================


def test_bare_results_of_untyped_objects_are_refused_line_by_line(tmp_path: Path) -> None:
    text = in_main("""\
        t: Untyped = lib.make()
        n = t.count()                       # R
        a, b = t.pair()                     # R
        v = t["a"]                          # R
        w = t.child().count()               # R
        p = t.data                          # R
        for row in t:
            x = row["a"]                    # R
        with t.open() as f:
            y = f.count()                   # R
        for r2 in t.rows():
            z = r2["a"]                     # R
        print(n, a, b, v, w, p)
        """, top="import lib")
    b = lib_build(tmp_path, text)
    assert where(b) == marked(text), show(b)


def test_the_message_line_column_and_hint_name_the_variable(tmp_path: Path) -> None:
    text = in_main("""\
        t: Untyped = lib.make()
        count_now = t.count()
        for row in t:
            if True:
                deep = row["a"]
        first, second = t.pair()
        print(count_now, deep, first, second)
        """, top="import lib")
    b = lib_build(tmp_path, text)
    for piece, name in (("count_now = ", "count_now"), ("deep = ", "deep"), ("first, second = ", "first")):
        line = line_of(text, piece)
        ds = diags_at(b, line)
        assert len(ds) == 1, show(b)
        d = ds[0]
        assert d.col == col_of(text, piece), (piece, show(b))
        assert d.message == NO_TYPE, show(b)
        assert "It comes from an Untyped object" in d.hint, show(b)
        assert f"{name}: int = ..." in d.hint, show(b)
        assert f"{name}: Untyped = ..." in d.hint, show(b)


def test_column_after_a_literal_on_the_same_line(tmp_path: Path) -> None:
    # 20Mbps and 192.0.2.1 are rewritten before the check: the column must still be the one written
    text = in_main("""\
        t: Untyped = lib.make()
        r: Rate = 20Mbps; n = t.count()
        h: IP = 192.0.2.1; m = t.count()
        print(r, n, h, m)
        """, top="import lib")
    b = lib_build(tmp_path, text)
    for piece in ("n = t.count()", "m = t.count()"):
        ds = diags_at(b, line_of(text, piece))
        assert [d.col for d in ds] == [col_of(text, piece)], show(b)


def test_inputs_fields_and_methods_declared_untyped_are_seen(tmp_path: Path) -> None:
    text = code("""\
        edition 2027
        import lib
        class Box:
            data: Untyped
            size: int
            def __init__(self, data: Untyped) -> None:
                self.data = data
                self.size = 0
            def get(self) -> Untyped:
                return self.data
            @staticmethod
            def make() -> Untyped:
                return lib.make()
            def use(self, other: Untyped) -> None:
                a = other.count()                     # R
                b = self.data.count()                 # R
                c = self.get()                        # R
                d = self.size
                e = Box.make()                        # R
                print(a, b, c, d, e)
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                box: Box = Box(lib.make())
                f = Box.make()                        # R
                g = box.size
                print(f, g)
        """)
    b = lib_build(tmp_path, text)
    assert where(b) == marked(text), show(b)


def test_every_accepted_form_of_70_1_passes_the_whole_check(tmp_path: Path) -> None:
    text = code("""\
        edition 2027
        import lib
        class Keeper:
            seen: Untyped
            def __init__(self, t: Untyped) -> None:
                self.seen = t.rows()
            def take(self, t: Untyped) -> None:
                self.seen = t.rows()
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                t: Untyped = lib.make()
                n: int = t.count()
                k: Untyped = t.rows()
                k = t.rows()
                t.close()
                t.child().close()
                t.child().child().count()
                print(t.count())
                s: str = str(t.count())
                for row in t:
                    print(row)
                with t.open() as f:
                    f.close()
                keeper: Keeper = Keeper(t)
                keeper.take(t)
                keeper.seen = t.rows()
                print(n, s)
        """)
    b = lib_build(tmp_path, text)
    assert b.ok, show(b)
    p = run_prog(tmp_path)
    assert p.returncode == 0, p.stderr
    assert p.stdout.splitlines()[-1] == "3 3", p.stdout


def test_a_name_already_declared_is_left_to_the_type_check(tmp_path: Path) -> None:
    # 70.1: "an assignment to a name that already has a declared type in the method (the type check
    # compares)". The type check may refuse Untyped into int, but with its own message, not with
    # the hint of 70.1 that tells to declare the name again.
    text = code("""\
        edition 2027
        import lib
        class Keeper:
            total: int
            def __init__(self) -> None:
                self.total = 0
            def take(self, t: Untyped) -> None:
                self.total = t.count()
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                t: Untyped = lib.make()
                total: int = 0
                total = t.count()
                later: int
                later = t.count()
                keeper: Keeper = Keeper()
                keeper.total = t.count()
                print(total, later)
        """)
    b = lib_build(tmp_path, text)
    for piece in ("self.total = t.count()", "total = t.count()", "later = t.count()", "keeper.total = t"):
        line = [i for i, x in enumerate(text.splitlines(), 1) if x.strip().startswith(piece)][0]
        assert not [d for d in diags_at(b, line) if "To leave it unchecked on purpose" in d.hint], (piece, show(b))


def test_same_names_typed_elsewhere_are_not_refused(tmp_path: Path) -> None:
    # t and row are Untyped in main only. In another method, in a nested function and in a
    # comprehension the same names are ordinary typed variables.
    text = code("""\
        edition 2027
        import lib
        class Helper:
            @staticmethod
            def one() -> None:
                t: Untyped = lib.make()
                n: int = t.count()
                print(n)
            @staticmethod
            def two() -> None:
                t: str = "abc"
                n = t.upper()
                row = "x"
                f = row.upper()
                print(n, f)
            @staticmethod
            def three(t: str) -> None:
                n = t.upper()
                print(n)
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                t: Untyped = lib.make()
                for row in t:
                    print(row)
                def inner(t: str, row: str) -> int:
                    c = t.count("a")
                    d = row.count("b")
                    return c + d
                words: list[str] = ["ab", "cd"]
                ups = [t.upper() for t in words]
                size = (lambda t: len(t))("abc")
                print(inner("aa", "bb"), ups, size)
                Helper.one()
                Helper.two()
                Helper.three("q")
        """)
    b = lib_build(tmp_path, text)
    assert b.ok, show(b)


def test_a_field_name_untyped_in_one_class_is_not_untyped_in_another(tmp_path: Path) -> None:
    # 70.1: a field or method of a class "reached as Class.name or self.name". Plain.data is a
    # str, Plain.get gives a str, and Path.name is Python's: none of them is an Untyped object.
    text = code("""\
        edition 2027
        import lib
        from pathlib import Path
        class Store:
            data: Untyped
            name: Untyped
            def __init__(self) -> None:
                self.data = lib.make()
                self.name = lib.make()
            def get(self) -> Untyped:
                return self.data
        class Plain:
            data: str
            def __init__(self) -> None:
                self.data = "abc"
            def get(self) -> str:
                return self.data
            def show(self) -> None:
                d = self.data
                g = self.get()
                print(d.upper(), g.upper())
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                p: Plain = Plain()
                e = p.data
                h = p.get()
                where: Path = Path("a.txt")
                stem = where.name
                p.show()
                print(e.upper(), h.upper(), stem.upper())
        """)
    b = lib_build(tmp_path, text)
    assert b.ok, show(b)


def test_a_name_with_a_type_from_its_first_value_is_not_refused(tmp_path: Path) -> None:
    # 70.1 accepts "an assignment to a name that already has a declared type in the method (the
    # type check compares)". By 6.3 `total = 0` gives total its type, int: the type check compares
    # just the same. The 70.1 hint "total: int = ..." would tell to declare the name a second time.
    text = in_main("""\
        t: Untyped = lib.make()
        total = 0
        total = t.count()
        print(total)
        """, top="import lib")
    b = lib_build(tmp_path, text)
    ds = diags_at(b, line_of(text, "total = t.count()"))
    assert not [d for d in ds if "To leave it unchecked on purpose" in d.hint], show(b)


def test_refused_inside_async_if_try_except_match_while_and_where(tmp_path: Path) -> None:
    text = code("""\
        edition 2027
        import lib
        import asyncio
        class Main:
            @staticmethod
            async def work() -> None:
                t: Untyped = lib.make()
                n = await t.fetch()                   # R
                async with asyncio.timeout(1):
                    m = t.count()                     # R
                print(n, m)
            @staticmethod
            def main(args: list[str]) -> None:
                t: Untyped = lib.make()
                if len(args) > 0:
                    a = t.count()                     # R
                else:
                    a2 = t.count()                    # R
                try:
                    b = t.count()                     # R
                except ValueError:
                    c = t.count()                     # R
                finally:
                    c2 = t.count()                    # R
                match len(args):
                    case 0:
                        d = t.count()                 # R
                    case _:
                        pass
                while len(args) > 9:
                    e = t.count()                     # R
                for row in t where row["a"] > 1:
                    x = row["a"]                      # R
                asyncio.run(Main.work())
                print(a, a2, b, c, c2, d, e, x)
        """)
    b = lib_build(tmp_path, text)
    assert where(b) == marked(text), show(b)


def test_walrus_and_starred_targets_are_refused_too(tmp_path: Path) -> None:
    # Not named in 70.1 word for word, but the same thing: a name given a result of an Untyped
    # object with no type on that line. If these pass, the variable is unchecked from then on.
    text = in_main("""\
        t: Untyped = lib.make()
        if (w := t.count()):                  # R
            print(w)
        first, *rest = t.pair()               # R
        print(first, rest)
        """, top="import lib")
    b = lib_build(tmp_path, text)
    assert where(b) == marked(text), show(b)


def test_refused_in_an_imported_bogo_file_at_its_own_line(tmp_path: Path) -> None:
    helper = code("""\
        edition 2027
        import lib
        class Helper:
            @staticmethod
            def go() -> None:
                t: Untyped = lib.make()
                n = t.count()
                print(n)
        """)
    text = in_main("Helper.go()\n", top="from helper import Helper")
    b = lib_build(tmp_path, text, **{"helper.bogo": helper})
    assert where(b) == {("helper.bogo", 7)}, show(b)
    assert [d.col for d in diags_at(b, 7, "helper.bogo")] == [9], show(b)


# =================================================================================================
# 70.2 The built-in `type` as a value
# =================================================================================================


def test_type_as_a_value_is_accepted_and_runs(tmp_path: Path) -> None:
    text = in_main("""\
        x: object = Rate(20, "Mbps")
        print(isinstance(x, type))
        print(isinstance(Rate, type))
        k = type
        print(k is type)
        print(issubclass(type, object))
        """)
    b = make_build(tmp_path, {"main.bogo": text})
    assert b.ok, show(b)
    p = run_prog(tmp_path)
    assert p.returncode == 0, p.stderr
    assert p.stdout.splitlines() == ["False", "True", "True", "True"], p.stdout


def test_type_as_a_value_in_other_places_is_accepted(tmp_path: Path) -> None:
    # "and the like": the value is the built-in itself wherever it stands
    text = in_main("""\
        kinds: list[type] = [int, type]
        pair: tuple[type, int] = (type, 1)
        def name_of(v: object) -> str:
            return str(v)
        print(kinds, pair, name_of(type))
        """)
    b = make_build(tmp_path, {"main.bogo": text})
    assert b.ok, show(b)


def test_a_truly_unknown_type_is_still_refused(tmp_path: Path) -> None:
    # 6.4: the exception is for the built-in `type`, not for the type of an unknown value
    text = in_main("""\
        k = type(json.loads("1"))             # R
        print(k)
        """, top="import json")
    b = make_build(tmp_path, {"main.bogo": text})
    assert marked(text) <= where(b), show(b)


# =================================================================================================
# 70.3 An import of a package that is not installed
# =================================================================================================


def test_missing_packages_are_errors_at_the_line_of_the_import(tmp_path: Path) -> None:
    text = in_main("""\
        try:
            import nopkg_zz7                  # R
        finally:
            pass
        try:
            import nopkg_zz8                  # R
        except ValueError:
            pass
        try:
            import json as j2
        except ImportError:
            import nopkg_zz9                  # R
        try:
            import json as j3
        except ImportError:
            pass
        else:
            import nopkg_zz10                 # R
        for i in range(1):
            import nopkg_zz11                 # R
        """, top="""\
        import nopkg_zz1                      # R
        import json, nopkg_zz2                # R
        import nopkg_zz3.sub.part             # R
        from nopkg_zz4 import thing           # R
        from nopkg_zz5.sub import thing2      # R
        lazy import nopkg_zz6                 # R
        """)
    b = make_build(tmp_path, {"main.bogo": text})
    assert where(b) == marked(text), show(b)


def test_missing_package_message_and_hint_in_a_project(tmp_path: Path) -> None:
    text = in_main("print(1)\n", top="""\
        import json
        import nopkg_zz3.sub.part
        """)
    b = make_build(tmp_path, {"main.bogo": text})
    ds = diags_at(b, 3)
    assert len(ds) == 1, show(b)
    d = ds[0]
    assert d.col == 1, show(b)
    assert d.message == "the package nopkg_zz3 is not installed", show(b)  # the first part only
    assert "Add it to the project with:  bogo add nopkg_zz3" in d.hint, show(b)
    assert "The package may have another name than nopkg_zz3: see its own page." in d.hint, show(b)


def test_missing_package_hint_outside_a_project(tmp_path: Path) -> None:
    root = tmp_path / "src"
    root.mkdir()
    (root / "main.bogo").write_text(in_main("print(1)\n", top="import nopkg_lone"), encoding="utf-8")
    b = build(root / "main.bogo", root, tmp_path / "gen", lone=True)
    ds = [d for d in b.diags if d.level == "error"]
    assert [(d.line, d.message) for d in ds] == [(2, "the package nopkg_lone is not installed")], show(b)
    hint = ds[0].hint
    assert "packages Bogolang carries" in hint, hint
    assert "bogo new" in hint and "bogo add nopkg_lone" in hint, hint


SENTINEL = "import nopkg_sentinel                     # R"


def test_imports_that_are_not_errors(tmp_path: Path) -> None:
    # One refused import (the sentinel) stops the build before the type check, so only this rule
    # speaks: every other import line must be free of errors.
    text = in_main("""\
        try:
            import nopkg_a1
        except ImportError:
            pass
        try:
            import nopkg_a2
        except ModuleNotFoundError:
            pass
        try:
            import nopkg_a3
        except (ImportError, OSError):
            pass
        try:
            import nopkg_a4
        except Exception:
            pass
        try:
            import nopkg_a5
        except:
            pass
        try:
            import nopkg_a6
        except ValueError:
            pass
        except ImportError:
            pass
        try:
            try:
                import nopkg_a7
            finally:
                pass
        except ImportError:
            pass
        try:
            if len(args) > 0:
                from nopkg_a8 import thing
        except ImportError as e:
            print(e)
        import os.path
        import importlib.util
        """, top=f"""\
        from __future__ import annotations
        import os.path
        import xml.etree.ElementTree
        import importlib.util
        import collections.abc
        import tomllib
        import helper
        import other
        import pkgdir
        from pkgdir import thing
        import sub.deep
        import yaml
        import netmiko
        import openpyxl
        import bogolang
        lazy import json
        {SENTINEL}
        """)
    b = make_build(tmp_path, {"main.bogo": text, "helper.py": "X = 1\n", "pkgdir/__init__.py": "thing = 1\n",
                              "other.bogo": "edition 2027\nclass Other:\n    pass\n",
                              "sub/deep.bogo": "edition 2027\nclass Deep:\n    pass\n"})
    assert where(b) == marked(text), show(b)


def test_relative_imports_are_not_errors_of_this_rule(tmp_path: Path) -> None:
    text = in_main("print(1)\n", top=f"""\
        from . import nopkg_rel1
        from .nopkg_rel2 import thing
        from ..nopkg_rel3 import other
        {SENTINEL}
        """)
    b = make_build(tmp_path, {"main.bogo": text})
    assert where(b) == marked(text), show(b)


def test_except_star_import_error_is_left_to_the_program(tmp_path: Path) -> None:
    # except* ImportError catches the failure of the import as except ImportError does
    text = in_main("""\
        try:
            import nopkg_star
        except* ImportError:
            pass
        """, top=SENTINEL)
    b = make_build(tmp_path, {"main.bogo": text})
    assert where(b) == marked(text), show(b)


def test_beside_the_program_outside_a_project_is_not_an_error(tmp_path: Path) -> None:
    root = tmp_path / "src"
    for name, body in {"helper.py": "X = 1\n", "pkgdir/__init__.py": "", "nsdir/mod.py": "Y = 2\n",
                       "other.bogo": "edition 2027\nclass Other:\n    pass\n"}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(body, encoding="utf-8")
    text = in_main("print(1)\n", top=f"""\
        import helper
        import pkgdir
        import nsdir.mod
        from other import Other
        {SENTINEL}
        """)
    (root / "main.bogo").write_text(text, encoding="utf-8")
    b = build(root / "main.bogo", root, tmp_path / "gen", lone=True)
    assert where(b) == marked(text), show(b)


def test_missing_package_in_an_imported_bogo_file_is_at_its_line(tmp_path: Path) -> None:
    helper = "edition 2027\nimport json\nimport nopkg_in_helper\nclass Helper:\n    pass\n"
    text = in_main("print(Helper)\n", top="from helper import Helper")
    b = make_build(tmp_path, {"main.bogo": text, "helper.bogo": helper})
    assert where(b) == {("helper.bogo", 3)}, show(b)


def test_packages_are_looked_for_in_the_environment_the_program_runs_in(tmp_path: Path) -> None:
    # yaml is in Bogolang's own environment; an empty environment of a project does not have it
    env = tmp_path / "env"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(env)], check=True, timeout=180,
                   capture_output=True)
    python = env / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    assert python.is_file()
    root = tmp_path / "src"
    root.mkdir()
    text = in_main("print(1)\n", top="import json\nimport yaml")
    (root / "main.bogo").write_text(text, encoding="utf-8")
    b = build(root / "main.bogo", root, tmp_path / "gen", python=python)
    errors = [(d.line, d.message) for d in b.diags if d.level == "error"]
    assert errors == [(3, "the package yaml is not installed")], show(b)


def test_carried_packages_and_python_modules_pass_the_whole_check(tmp_path: Path) -> None:
    text = in_main("""\
        try:
            import nopkg_opt
        except ImportError:
            print("none")
        print(os.path.basename("x/y.txt"), helper.X)
        """, top="""\
        import os.path
        import yaml
        import helper
        """)
    b = make_build(tmp_path, {"main.bogo": text, "helper.py": "X = 1\n"})
    assert b.ok, show(b)
    p = run_prog(tmp_path)
    assert p.returncode == 0, p.stderr
    assert p.stdout.splitlines() == ["none", "y.txt 1"], p.stdout

