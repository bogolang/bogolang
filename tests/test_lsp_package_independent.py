"""Independent tests of step 6b of part 6 (DESIGN.md 90.59): go to the definition into a Python package.

Written from the contract of part 6 alone (90.59, rules P1 to P18, decisions L-D2 to L-D6, L-D9 to
L-D12, L-D14 to L-D17, L-D21 to L-D27), before the code of the step was read. Every case carries its
number: the server cases T21 to T46, T45b, T52, T53, T56, T66 to T70, T73, and the unit cases U1 to
U96. T57 is not testable on one machine (90.59 7.3): U55 and U56 stand for it.

The server cases use the common example of 90.59 section 3.0, made by `make_tree` of the file of
step 6a. Some server cases ask from a class name in an annotation: they need the rows of step 6a
too (marked "6a row" below). The unit cases call the functions of `bogolang.lsp` that 90.59 P16
names, each looked up inside the test, so the file collects before they exist. Every fixture file
is written as bytes. Nothing here contacts anything but this machine; no program is run.
"""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import sysconfig
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

import test_lsp_annotations_independent as ax  # the fixture of step 6a, not edited
import test_lsp_features_independent as fx  # the client and the requests of part 3, not edited

WIN = sys.platform == "win32"
LIMIT = ax.PACKAGE_FILE_LIMIT  # 262 144, the value of 90.59 P14 point 5, to build the fixtures
STDLIB = sysconfig.get_path("stdlib")

E = pytest.mark.skipif(sys.version_info[:2] != (3, 15),
                       reason="[E] the expected place depends on the 3.15 standard library and its typeshed")
WIN_ONLY = pytest.mark.skipif(not WIN, reason="[Win] the attribute of a file kept in the cloud exists on Windows only")
LINUX_ONLY = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="[Linux] see the case")

Place = tuple[int, int, int]


def lsp_name(name: str) -> Any:
    """A name of bogolang.lsp that 90.59 P16 gives; missing before step 6b (AttributeError)."""
    from bogolang import lsp
    return getattr(lsp, name)


def pd(file: str | Path, names: list[str], kind: str | None = None) -> Any:
    return lsp_name("package_definition")(str(file), names, kind)


def mf(module: str, folders: list[str | Path]) -> Any:
    return lsp_name("module_file")(module, [str(f) for f in folders])


def sf(python: str | Path) -> Any:
    return lsp_name("stdlib_folder")(str(python))


def pp(value: list[str | Path | None], folders: list[str | Path]) -> Any:
    v = [None if x is None else str(x) for x in value]
    return lsp_name("_package_place")(v, [str(f) for f in folders])


def norm(p: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def put(path: Path, data: str | bytes) -> Path:
    """A fixture file as bytes (text in UTF-8 with \\n line ends)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    return path


def same_file(got: Any, path: str | Path) -> None:
    assert isinstance(got, str), got
    assert norm(got) == norm(path), (got, path)


def placed(got: Any, path: str | Path, want: Place) -> None:
    """(FILE, L, S, E), the file compared after normcase and normpath."""
    assert isinstance(got, tuple) and len(got) == 4, got
    assert norm(got[0]) == norm(path) and tuple(got[1:]) == want, (got, path, want)


def test_the_limit_is_the_contract_value() -> None:
    assert lsp_name("PACKAGE_FILE_LIMIT") == 262_144 == LIMIT


# =============================================================================================
# The server (90.59 7.0)
# =============================================================================================

ORDER = """edition 2027
import colorsys


class Order:
    @staticmethod
    def main(args: list[str]) -> None:
        y: tuple[float, float, float] = colorsys.rgb_to_yiq(0.1, 0.2, 0.3)
        print(y)
"""

DEEP = "edition 2027\nimport deep\n\n\nclass Deep:\n    @staticmethod\n    def main(args: list[str]) -> None:\n        n: int = deep.d()\n        print(n)\n"


@dataclass
class Setup:
    c: fx.Client
    root: Path
    pkgs: Path
    links: Path
    more: Path
    order: Path
    deep: Path


@pytest.fixture(scope="module")
def srv(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Setup]:
    root, pkgs = ax.make_tree(tmp_path_factory.mktemp("packages"))
    put(root / "Order.bogo", ORDER)
    put(root / "Deep.bogo", DEEP)
    with ax.started(root, pkgs) as c:
        opened = {"hops.bogo": ax.HOPS, "Links.bogo": ax.LINKS, "More.bogo": ax.MORE, "Order.bogo": ORDER,
                  "Deep.bogo": DEEP}
        for name, text in opened.items():
            c.open(root / name, text, 1)
        for name in opened:
            assert c.published(root / name, 1) == [], f"{name} should be clean"
        c.status()
        yield Setup(c, root, pkgs, root / "Links.bogo", root / "More.bogo", root / "Order.bogo", root / "Deep.bogo")


def define_at(c: fx.Client, path: Path, text: str, line: int, word: str, rank: int = 1) -> Any:
    return fx.define(c, path, ax.at(text, line, word, rank))


def at_place(result: Any, path: Path, want: Place) -> None:
    assert isinstance(result, dict), f"one location was expected, got {result!r}"
    assert fx.path_of(result["uri"]) == norm(path), result
    ln, s, e = want
    assert result["range"] == {"start": {"line": ln, "character": s}, "end": {"line": ln, "character": e}}, result


def no_failed_line(c: fx.Client) -> None:
    err = bytes(c.err).decode("utf-8", "replace")
    assert not re.search(r"bogo lsp: textDocument/\S+ failed", err), c.tail()


# (case, file, line, word, rank, expected): expected None, or (folder, path inside it, L, S, E),
# folder "pkgs" or "root". "6a row" marks a request from a class name in an annotation.
SERVER: list[tuple[str, str, int, str, int, tuple[str, str, int, int, int] | None]] = [
    ("T21-6a-row", "L", 51, "Sub", 1, ("pkgs", "typedpkg/__init__.py", 12, 6, 9)),
    ("T22", "L", 49, "f", 1, ("pkgs", "typedpkg/__init__.py", 0, 4, 5)),
    ("T23", "L", 50, "LIMIT", 1, ("pkgs", "typedpkg/__init__.py", 4, 0, 5)),
    ("T24", "L", 51, "Sub", 2, ("pkgs", "typedpkg/__init__.py", 12, 6, 9)),
    ("T25", "L", 52, "close", 1, ("pkgs", "typedpkg/__init__.py", 13, 8, 13)),
    ("T26-1-6a-row", "L", 53, "Sub", 1, ("pkgs", "stubbed/__init__.py", 8, 6, 9)),
    ("T26-2", "L", 53, "Sub", 2, ("pkgs", "stubbed/__init__.py", 8, 6, 9)),
    ("T27", "L", 54, "close", 1, None),
    ("T28", "L", 56, "close", 1, ("pkgs", "stubbed/__init__.py", 1, 8, 13)),
    ("T29-6a-row", "L", 55, "Base", 1, ("pkgs", "stubbed/__init__.py", 0, 6, 10)),
    ("T30", "L", 57, "g", 1, ("pkgs", "stubbed/__init__.py", 16, 4, 5)),
    ("T31", "L", 58, "N", 1, ("pkgs", "stubbed/__init__.py", 20, 0, 1)),
    ("T32-1", "L", 59, "M", 1, None),
    ("T32-2", "L", 59, "M", 2, None),
    ("T33", "L", 60, "h", 1, ("pkgs", "plainpkg/__init__.py", 0, 4, 5)),
    ("T34", "L", 61, "k", 1, ("pkgs", "sep/__init__.py", 0, 4, 5)),
    ("T35", "L", 62, "t", 1, None),
    ("T36-1", "L", 63, "c", 1, None),
    ("T36-2", "L", 63, "c", 2, None),
    ("T37", "L", 64, "b", 1, None),
    ("T38", "L", 65, "u", 1, None),
    ("T39-typedpkg", "L", 49, "typedpkg", 1, None),
    ("T39-plainpkg", "L", 60, "plainpkg", 1, None),
    ("T39-json", "L", 66, "json", 1, None),
    ("T40-print", "L", 72, "print", 1, None),
    ("T40-sqrt", "L", 71, "sqrt", 1, None),
    ("T44", "L", 69, "close", 1, None),
    ("T45-def", "L", 70, "Mapping", 1, None),
    ("T66", "M", 77, "opened", 1, ("pkgs", "typed2/__init__.py", 1, 8, 14)),
    ("T68", "M", 80, "x", 1, None),
    ("T69-helper2", "M", 81, "w", 1, None),
    ("T69-solo", "M", 82, "s", 1, ("root", "solo.py", 0, 4, 5)),
    ("T69-duo", "M", 83, "w", 1, ("root", "duo.py", 0, 4, 5)),
    ("T69-Sub-1-6a-row", "M", 76, "Sub", 1, ("pkgs", "typed2/__init__.py", 5, 6, 9)),
    ("T69-Sub-2", "M", 76, "Sub", 2, ("pkgs", "typed2/__init__.py", 5, 6, 9)),
    ("T70-1", "M", 84, "Inner", 1, None),
    ("T70-2", "M", 84, "Inner", 2, None),
]


def ask_server(s: Setup, file: str, line: int, word: str, rank: int) -> Any:
    path, text = (s.links, ax.LINKS) if file == "L" else (s.more, ax.MORE)
    return define_at(s.c, path, text, line, word, rank)


def expect(s: Setup, got: Any, want: tuple[str, str, int, int, int] | None) -> None:
    if want is None:
        assert got is None, got
        return
    base = s.pkgs if want[0] == "pkgs" else s.root
    at_place(got, base / want[1], want[2:])


@pytest.mark.parametrize(("case", "file", "line", "word", "rank", "want"), SERVER, ids=[x[0] for x in SERVER])
def test_definition_into_a_package(srv: Setup, case: str, file: str, line: int, word: str, rank: int,
                                   want: tuple[str, str, int, int, int] | None) -> None:
    expect(srv, ask_server(srv, file, line, word, rank), want)


def stdlib_place(rel: str, pick: Callable[[str], bool], word: str) -> tuple[Path, Place]:
    """The one line of STDLIB/REL that PICK accepts, and the range of WORD on it (an ASCII line)."""
    path = Path(STDLIB) / rel
    lines = path.read_bytes().decode("utf-8").replace("\r\n", "\n").split("\n")
    found = [i for i, s in enumerate(lines) if pick(s)]
    assert len(found) == 1, (rel, found)
    s = lines[found[0]]
    assert s.isascii()
    col = re.search(rf"(?<!\w){word}(?!\w)", s)
    assert col is not None
    return path, (found[0], col.start(), col.start() + len(word))


@E
def test_T41_json_loads(srv: Setup) -> None:
    path, want = stdlib_place("json/__init__.py", lambda s: s.startswith("def loads("), "loads")
    at_place(ask_server(srv, "L", 66, "loads", 1), path, want)


@E
def test_T42_logging_info(srv: Setup) -> None:
    path, want = stdlib_place("logging/__init__.py", lambda s: s == "INFO = 20", "INFO")
    assert want[1:] == (0, 4)
    at_place(ask_server(srv, "L", 67, "INFO", 1), path, want)


@E
@pytest.mark.parametrize("rank", [1, 2], ids=["1-6a-row", "2"])
def test_T43_logging_filehandler(srv: Setup, rank: int) -> None:
    path, want = stdlib_place("logging/__init__.py", lambda s: s.startswith("class FileHandler("), "FileHandler")
    assert want[1:] == (6, 17)
    at_place(ask_server(srv, "L", 68, "FileHandler", rank), path, want)


@E
def test_T45_hover_on_mapping_6a_row(srv: Setup) -> None:
    # the definition part is in the table above (T45-def, null)
    h = fx.hover(srv.c, srv.links, ax.at(ax.LINKS, 70, "Mapping"))
    ax.assert_class(h, "Mapping")


@E
def test_T45b_a_package_folder_holds_a_name_of_the_standard_library(srv: Setup) -> None:
    assert define_at(srv.c, srv.order, ORDER, 8, "rgb_to_yiq") is None


def test_T46_hover_on_a_package_name_as_today(srv: Setup) -> None:
    # P18; holds today
    fx.check_type(fx.hover(srv.c, srv.links, ax.at(ax.LINKS, 49, "f")), True, "def f() -> int")


def test_T67_a_source_with_a_syntax_error(srv: Setup) -> None:
    assert define_at(srv.c, srv.more, ax.MORE, 78, "z") is None
    no_failed_line(srv.c)


def test_T53_the_file_is_read_when_asked(srv: Setup) -> None:
    path = srv.pkgs / "typedpkg" / "__init__.py"
    old = path.read_bytes()
    try:
        path.write_bytes(b"# moved\n" + old)
        at_place(define_at(srv.c, srv.links, ax.LINKS, 49, "f"), path, (1, 4, 5))
    finally:
        path.write_bytes(old)


def test_T73_a_file_nested_too_deep_for_the_stack(srv: Setup) -> None:
    got = define_at(srv.c, srv.deep, DEEP, 8, "d")
    if got is not None:  # whichever the system's stack gives (P15 point 4)
        at_place(got, srv.pkgs / "deep" / "__init__.py", (0, 4, 5))
    no_failed_line(srv.c)
    assert srv.c.proc.poll() is None, "the server ended"
    at_place(define_at(srv.c, srv.links, ax.LINKS, 49, "f"), srv.pkgs / "typedpkg" / "__init__.py", (0, 4, 5))


def test_T54_of_6b_no_failed_request(srv: Setup) -> None:
    # every answer above went through fx.doc_request, which refuses `__bogo_` in an answer
    srv.c.status()
    no_failed_line(srv.c)


@pytest.fixture()
def alone(srv: Setup) -> Setup:
    """The shared server is ended first (the PC is short of memory): the tests below it start their own."""
    srv.c.kill()
    return srv


def test_T52_a_cold_cache(alone: Setup, tmp_path: Path) -> None:
    # reading: "only the two files open" are hops.bogo and Links.bogo
    s = alone
    home = tmp_path / "home"
    home.mkdir()
    with ax.started(s.root, s.pkgs, {"BOGOLANG_HOME": str(home)}) as c:
        for name, text in (("hops.bogo", ax.HOPS), ("Links.bogo", ax.LINKS)):
            c.open(s.root / name, text, 1)
        for name in ("hops.bogo", "Links.bogo"):
            assert c.published(s.root / name, 1) == [], name
        c.status()

        def answers() -> None:
            at_place(define_at(c, s.links, ax.LINKS, 45, "Link", 1), s.links, (19, 6, 10))  # T14, 6a row
            t = s.pkgs / "typedpkg" / "__init__.py"
            at_place(define_at(c, s.links, ax.LINKS, 49, "f"), t, (0, 4, 5))  # T22
            for rank in (1, 2):  # T26
                at_place(define_at(c, s.links, ax.LINKS, 53, "Sub", rank), s.pkgs / "stubbed" / "__init__.py", (8, 6, 9))
            at_place(define_at(c, s.links, ax.LINKS, 60, "h"), s.pkgs / "plainpkg" / "__init__.py", (0, 4, 5))  # T33

        answers()
        start = c.count()
        c.save(s.links)
        assert c.published(s.links, None, start) == []
        c.status()
        answers()
        no_failed_line(c)


# T56: a project, made as tests/test_untyped_package_independent.py makes one.


def make_wheel(folder: Path, dist: str, files: dict[str, str], version: str = "1.0") -> Path:
    import base64
    import hashlib
    info = f"{dist}-{version}.dist-info"
    entries = dict(files)
    entries[f"{info}/METADATA"] = f"Metadata-Version: 2.1\nName: {dist}\nVersion: {version}\nSummary: a test package\n"
    entries[f"{info}/WHEEL"] = "Wheel-Version: 1.0\nGenerator: by-hand\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    record = []
    for name, text in entries.items():
        data = text.encode("utf-8")
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append(f"{name},sha256={digest},{len(data)}")
    record.append(f"{info}/RECORD,,")
    entries[f"{info}/RECORD"] = "\n".join(record) + "\n"
    path = folder / f"{dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in entries.items():
            z.writestr(name, text)
    return path


MAIN = """edition 2027
import json

import projpkg


class Main:
    @staticmethod
    def main(args: list[str]) -> None:
        n: int = projpkg.p()
        d: dict[str, int] = json.loads("{}")
        print(n, d)
"""


def bogo(args: list[str], cwd: Path) -> None:
    r = subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=cwd, capture_output=True, timeout=600,
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 0, (args, r.stdout[-2000:], r.stderr[-2000:])


def test_T56_a_project_environment(alone: Setup, tmp_path: Path) -> None:
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    make_wheel(wheels, "projpkg", {"projpkg/__init__.py": "def p() -> int:\n    return 1\n", "projpkg/py.typed": ""})
    bogo(["new", "demo"], tmp_path)
    root = tmp_path / "demo"
    bogo(["add", "projpkg", "--from", str(wheels)], root)
    for p in root.glob("*.bogo"):
        if p.is_file():
            p.unlink()  # the starter program; on Windows main.bogo and Main.bogo are one file
    main = put(root / "Main.bogo", MAIN)
    c = fx.Client(root)  # the test run's own PYTHONPATH: the server under test, no PKGS
    try:
        c.initialize(fx.SLOW, fx.MARKDOWN)
        c.open(main, MAIN, 1)
        assert c.published(main, 1) == []
        c.status()
        got = define_at(c, main, MAIN, 10, "p")
        assert isinstance(got, dict), got
        path = fx.path_of(got["uri"])
        assert path.endswith(norm("projpkg/__init__.py")), path
        assert path.startswith(norm(root / ".bogo") + os.sep), (path, "not inside the environment of the project")
        assert got["range"] == {"start": {"line": 0, "character": 4}, "end": {"line": 0, "character": 5}}, got
        if sys.version_info[:2] == (3, 15):  # [E]
            # reading: the environment was made from the engine that runs the tests
            want, place = stdlib_place("json/__init__.py", lambda s: s.startswith("def loads("), "loads")
            at_place(define_at(c, main, MAIN, 11, "loads"), want, place)
        no_failed_line(c)
    finally:
        c.kill()


# T57: the folders of a project on another engine cannot be tested on one machine without a second
# engine (90.59 7.3); U55 and U56 prove stdlib_folder on both layouts instead.


# =============================================================================================
# 7.4 module_file
# =============================================================================================


def test_U1(tmp_path: Path) -> None:
    f = put(tmp_path / "pkg" / "__init__.py", "")
    same_file(mf("pkg", [tmp_path]), f)


def test_U2(tmp_path: Path) -> None:
    put(tmp_path / "pkg" / "__init__.py", "")
    f = put(tmp_path / "pkg" / "mod.py", "x = 1\n")
    same_file(mf("pkg.mod", [tmp_path]), f)


def test_U3(tmp_path: Path) -> None:
    put(tmp_path / "top.pyi", "def f() -> int: ...\n")
    assert mf("top", [tmp_path]) is None


def test_U4(tmp_path: Path) -> None:
    import importlib.machinery
    put(tmp_path / "top.py", "def f(): pass\n")
    put(tmp_path / ("top" + importlib.machinery.EXTENSION_SUFFIXES[0]), b"")
    assert mf("top", [tmp_path]) is None


def test_U5(tmp_path: Path) -> None:
    put(tmp_path / "top.pyc", b"\x00\x01\x02\x03 any bytes")
    assert mf("top", [tmp_path]) is None


def test_U6(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    put(a / "pkg" / "__init__.py", "")
    put(b / "pkg" / "mod.py", "x = 1\n")
    assert mf("pkg.mod", [a, b]) is None


def test_U7(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    (a / "ns").mkdir(parents=True)
    f = put(b / "ns" / "mod.py", "x = 1\n")
    same_file(mf("ns.mod", [a, b]), f)


def test_U8(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    f = put(a / "top.py", "x = 1\n")
    put(b / "top.py", "x = 2\n")
    same_file(mf("top", [a, b]), f)


def test_U9(tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    with zipfile.ZipFile(z, "w") as zz:
        zz.writestr("top.py", "def f(): pass\n")
    assert mf("top", [z]) is None


def test_U10(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    b.mkdir()
    mark = b / "MARK"
    put(a / "pkg" / "__init__.py", f'open(r"{mark}", "w").write("ran")\n')
    f = put(a / "pkg" / "mod.py", "x = 1\n")
    assert "pkg" not in sys.modules
    same_file(mf("pkg.mod", [a]), f)
    assert not mark.exists()
    assert "pkg" not in sys.modules


def test_U11(tmp_path: Path) -> None:
    assert mf("nothere", [tmp_path]) is None
    assert mf("", [tmp_path]) is None
    assert mf("top", []) is None


def test_U81(tmp_path: Path) -> None:
    put(tmp_path / "a" / "__init__.py", "")
    put(tmp_path / "a" / "ns" / "mod.py", "x = 1\n")
    assert mf("a.ns.mod", [tmp_path]) is None


# =============================================================================================
# 7.4 package_definition: the text of FOLDER/top.py, the names, the expected (L, S, E) or None
# =============================================================================================

OVERLOAD = ("from typing import overload\n@overload\ndef f(x: int) -> int: ...\n@overload\ndef f(x: str) -> str: ...\n"
            "def f(x): return x\n")

PD: list[tuple[str, str | bytes, list[str], Place | None]] = [
    ("U12", "def f():\n    pass\n", ["f"], (0, 4, 5)),
    ("U13", "class C:\n    def m(self):\n        pass\n", ["C", "m"], (1, 8, 9)),
    ("U14", "def f(): pass\ndef f(): pass\n", ["f"], None),
    ("U15", OVERLOAD, ["f"], (5, 4, 5)),
    ("U16", "import typing\n" + "@typing.overload\ndef f(x: int) -> int: ...\ndef f(x): return x\n", ["f"], (3, 4, 5)),
    ("U17", "class C:\n    @property\n    def p(self): return 1\n    @p.setter\n    def p(self, v): pass\n", ["C", "p"],
     (2, 8, 9)),
    ("U18", "try:\n    from _x import f\nexcept ImportError:\n    def f(): pass\n", ["f"], None),
    ("U19", 'import sys\nif sys.platform == "win32":\n    def f(): pass\nelse:\n    def f(): pass\n', ["f"], None),
    ("U20-plain", "f = 1\n", ["f"], (0, 0, 1)),
    ("U20-annotated", "f: int = 1\n", ["f"], (0, 0, 1)),
    ("U21", "def f(:\n", ["f"], None),
    ("U22", "def g():\n    def f(): pass\n", ["f"], None),
    ("U23", "class D: pass\nC = D\n", ["C", "x"], None),
    ("U24", b"# -*- coding: latin-1 -*-\n\xe9 = 0; f = 1\n", ["f"], (1, 7, 8)),
    ("U25", 'x = "\U0001F600"; f = 1\n', ["f"], (0, 10, 11)),
    ("U26", "async def f(): pass\n", ["f"], (0, 10, 11)),
    ("U27", "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    class C: pass\nelse:\n    class C: pass\n", ["C"],
     None),
    ("U28", "def f(): pass\n", [], None),
    ("U29-import", "import f\ndef f(): pass\n", ["f"], None),
    ("U29-import-dotted", "import f.g\ndef f(): pass\n", ["f"], None),
    ("U29-del", "def f(): pass\ndel f\n", ["f"], None),
    ("U29-as", "import x as f\ndef f(): pass\n", ["f"], None),
    ("U30", "from os import *\ndef f(): pass\n", ["f"], (1, 4, 5)),
    ("U31", "def f(): pass\nfrom os import *\n", ["f"], None),
    ("U32", "class C:\n    def m(self):\n        self.f = 1\n    def f(self): pass\n", ["C", "f"], (3, 8, 9)),
    ("U33-tuple", "a, f = 1, 2\n", ["f"], None),
    ("U33-star", "[a, *f] = [1, 2]\n", ["f"], None),
    ("U34", "@decorate\ndef f(): pass\n", ["f"], (1, 4, 5)),
    ("U35", "a = f = 1\n", ["f"], None),
    ("U36", "f: int\n", ["f"], None),
    ("U37", "from _c import *\nf: int\n", ["f"], None),
    ("U38", "class C:\n    f: int\n", ["C", "f"], (1, 4, 5)),
    ("U39", "def f(): pass\ntry:\n    pass\nexcept* ValueError as f:\n    pass\n", ["f"], None),
    ("U40", "def f(): pass\nx = [f := 1 for _ in range(1)]\n", ["f"], None),
    ("U41", "def f(): pass\ng = lambda: (f := 1)\n", ["f"], (0, 4, 5)),
    ("U42", "def f(): pass\nmatch 1:\n    case f:\n        pass\n", ["f"], None),
    ("U43", "def \\\n    f(): pass\n", ["f"], None),
    ("U44-augmented", "def f(): pass\nf += 1\n", ["f"], None),
    ("U44-for", "def f(): pass\nfor f in []: pass\n", ["f"], None),
    ("U44-with", "def f(): pass\nwith x as f: pass\n", ["f"], None),
    ("U52", "class C:\n    class D:\n        def m(self): pass\n", ["C", "D", "m"], (2, 12, 13)),
    ("U53", "def f(): pass\nclass C:\n    pass\n", ["C", "f"], None),
    ("U59", "from os import *\nif X:\n    def f(): pass\n", ["f"], None),
    ("U60", "if X:\n    def f(): pass\n", ["f"], (1, 8, 9)),
    ("U61", "def __getattr__(n):\n    return 1\nif X:\n    def f(): pass\n", ["f"], None),
    ("U62", "def __getattr__(n):\n    return 1\ndef f(): pass\n", ["f"], (2, 4, 5)),
    ("U63", "class C:\n    def __getattr__(self, n): return 1\n    if X:\n        def m(self): pass\n", ["C", "m"], None),
    ("U64-getattribute-def", "class C:\n    def __getattribute__(self, n): return 1\n    def m(self): pass\n", ["C", "m"],
     None),
    ("U64-getattribute-assign", "class C:\n    __getattribute__ = object.__getattribute__\n    def m(self): pass\n",
     ["C", "m"], None),
    ("U64-control-getattr", "class C:\n    def __getattr__(self, n): return 1\n    def m(self): pass\n", ["C", "m"],
     (2, 8, 9)),
    ("U64-control-inherited", "class B:\n    def __getattribute__(self, n): return 1\nclass C(B):\n    def m(self): pass\n",
     ["C", "m"], (3, 8, 9)),
    ("U65-tempdir", "tempdir = None\ndef setup():\n    global tempdir\n    tempdir = '/x'\n", ["tempdir"], None),
    ("U65-f", "def f():\n    pass\ndef patch():\n    global f\n    f = 2\n", ["f"], None),
    ("U66-default", "def f(): pass\ndef g(x=(f := 1)):\n    pass\n", ["f"], None),
    ("U66-base", "def f(): pass\nclass C((f := object)):\n    pass\n", ["f"], None),
    ("U66-decorator", "def f(): pass\n@(f := lambda g: g)\ndef h(): pass\n", ["f"], None),
    ("U66-lambda-default", "def f(): pass\ng = lambda x=(f := 1): x\n", ["f"], None),
    ("U67-controls", b"# a\x1cb\x0cc\ndef f(): pass\n", ["f"], (1, 4, 5)),
    ("U67-separators", "x = '\u2028\u0085'\ndef f(): pass\n", ["f"], (1, 4, 5)),
    ("U68", b"# coding: cp1252\nx = '\x80\x80'; f = 1\n", ["f"], (1, 10, 11)),
    ("U69-unknown-coding", b"# coding: nosuch\nf = 1\n", ["f"], None),
    ("U69-not-utf8", b"x = '\xff'\nf = 1\n", ["f"], None),
    ("U69-nul", b"f = 1\n\x00\n", ["f"], None),
    ("U70-except", "def f(): pass\ntry:\n    pass\nexcept ValueError as f:\n    pass\n", ["f"], None),
    ("U70-star", "def f(): pass\nmatch x:\n    case [*f]:\n        pass\n", ["f"], None),
    ("U70-double-star", "def f(): pass\nmatch x:\n    case {**f}:\n        pass\n", ["f"], None),
    ("U70-as", "def f(): pass\nmatch x:\n    case 1 as f:\n        pass\n", ["f"], None),
    ("U71", "class C:\n    @property\n    def p(self): return 1\n    @p.getter\n    def p(self): return 2\n    @p.deleter\n"
            "    def p(self): pass\n", ["C", "p"], (2, 8, 9)),
    ("U72", "from os import *\nfor i in []:\n    def f(): pass\n", ["f"], None),
    ("U73", "if X:\n    from os import *\ndef f(): pass\n", ["f"], (2, 4, 5)),
    ("U74", "def f(): pass\nasync with x as f:\n    pass\n", ["f"], None),
    ("U94-sub", "class Base:\n    def run(self): pass\nclass Sub(Base):\n    if X:\n        def run(self): pass\n",
     ["Sub", "run"], None),
    ("U94-if", "class C:\n    if X:\n        def m(self): pass\n", ["C", "m"], None),
    ("U94-try", "class C:\n    try:\n        def m(self): pass\n    except ImportError:\n        pass\n", ["C", "m"], None),
    ("U94-control", "if X:\n    def f(): pass\n", ["f"], (1, 8, 9)),
    ("U95-assign", "import lazy\n__getattr__ = lazy.attach()\nif X:\n    def f(): pass\n", ["f"], None),
    ("U95-import", "from lazy import __getattr__\nif X:\n    def f(): pass\n", ["f"], None),
    ("U95-in-if", "if Y:\n    __getattr__ = g\nif X:\n    def f(): pass\n", ["f"], None),
    ("U95-tuple", "__getattr__, y = g, 1\nif X:\n    def f(): pass\n", ["f"], None),
    ("U95-global", "def h():\n    global __getattr__\n    __getattr__ = g\nif X:\n    def f(): pass\n", ["f"], None),
    ("U95-control", "__getattr__ = g\ndef f(): pass\n", ["f"], (1, 4, 5)),
]


@pytest.mark.parametrize(("case", "text", "names", "want"), PD, ids=[x[0] for x in PD])
def test_package_definition(tmp_path: Path, case: str, text: str | bytes, names: list[str], want: Place | None) -> None:
    f = put(tmp_path / "top.py", text)
    got = pd(f, names, None)
    # the file is given back as given (P16)
    assert got == (None if want is None else (str(f), *want)), got


def test_U45_kinds(tmp_path: Path) -> None:
    f = put(tmp_path / "top.py", "def f(): pass\n")
    assert pd(f, ["f"], "def") == (str(f), 0, 4, 5)
    assert pd(f, ["f"], "class") is None
    assert pd(f, ["f"], "value") is None
    assert pd(f, ["f"], None) == (str(f), 0, 4, 5)


def test_U46_kind_class(tmp_path: Path) -> None:
    f = put(tmp_path / "top.py", "class C: pass\n")
    assert pd(f, ["C"], "class") == (str(f), 0, 6, 7)
    put(f, "C = 1\n")
    assert pd(f, ["C"], "class") is None


@pytest.mark.parametrize("sibling", ["top.pyd", "top.so", "top.cp313-win_amd64.pyd", "top.cpython-313-x86_64-linux-gnu.so",
                                     "top.abi3.so", "top.a.b.pyd"], ids=lambda s: ("U79-" if s == "top.a.b.pyd" else "U47-") + s)
def test_U47_U79_a_compiled_sibling(tmp_path: Path, sibling: str) -> None:
    f = put(tmp_path / "top.py", "def f(): pass\n")
    assert pd(f, ["f"]) == (str(f), 0, 4, 5)
    put(tmp_path / sibling, b"")
    assert pd(f, ["f"]) is None


@pytest.mark.parametrize("other", ["topx.pyd", "other.so"])
def test_U47_an_unrelated_compiled_file(tmp_path: Path, other: str) -> None:
    f = put(tmp_path / "top.py", "def f(): pass\n")
    put(tmp_path / other, b"")
    assert pd(f, ["f"]) == (str(f), 0, 4, 5)


def test_U48(tmp_path: Path) -> None:
    f = put(tmp_path / "pkg" / "__init__.py", "def f(): pass\n")
    put(tmp_path / "pkg" / "__init__.cp313-win_amd64.pyd", b"")
    assert pd(f, ["f"]) is None


def test_U49_the_size_limit(tmp_path: Path) -> None:
    f = tmp_path / "top.py"
    put(f, ax._padded("def f(): pass\n", LIMIT))
    assert os.path.getsize(f) == LIMIT
    assert pd(f, ["f"]) == (str(f), 0, 4, 5)
    put(f, ax._padded("def f(): pass\n", LIMIT + 1))
    assert os.path.getsize(f) == LIMIT + 1
    assert pd(f, ["f"]) is None


def test_U50(tmp_path: Path) -> None:
    f = put(tmp_path / "top.pyi", "def f(): pass\n")
    assert pd(f, ["f"]) is None
    assert pd(tmp_path / "nothere.py", ["f"]) is None


def test_U51(tmp_path: Path) -> None:
    f = put(tmp_path / "top.py", "x = 1\ntype f = int\n")
    assert pd(f, ["f"], "value") == (str(f), 1, 5, 6)


def test_U75_a_folder_named_like_a_file(tmp_path: Path) -> None:
    (tmp_path / "top.py").mkdir()
    assert pd(tmp_path / "top.py", ["f"]) is None


@WIN_ONLY
def test_U76_the_offline_attribute(tmp_path: Path) -> None:
    f = put(tmp_path / "top.py", "def f(): pass\n")
    subprocess.run(["attrib", "+O", str(f)], check=True, capture_output=True, timeout=60)
    try:
        assert os.stat(f).st_file_attributes & stat.FILE_ATTRIBUTE_OFFLINE  # type: ignore[attr-defined]
        assert pd(f, ["f"]) is None
    finally:
        subprocess.run(["attrib", "-O", str(f)], check=True, capture_output=True, timeout=60)
    assert pd(f, ["f"]) == (str(f), 0, 4, 5)


@WIN_ONLY
@pytest.mark.parametrize("attr", [0x40000, 0x400000], ids=["RECALL_ON_OPEN", "RECALL_ON_DATA_ACCESS"])
def test_U77_the_recall_attributes(tmp_path: Path, attr: int) -> None:
    f = put(tmp_path / "top.py", "def f(): pass\n")
    real = os.stat

    def fake(path: Any, *a: Any, **k: Any) -> os.stat_result:
        st = real(path, *a, **k)
        # reading: only the file itself is given the attribute; every other path gets its real result
        if isinstance(path, (str, os.PathLike)) and norm(os.fspath(path)) == norm(f):
            return os.stat_result(tuple(st), {"st_file_attributes": attr})  # type: ignore[arg-type]
        return st

    with mock.patch("os.stat", fake):
        assert pd(f, ["f"]) is None


def test_U78_a_compiled_sibling_in_other_letters(tmp_path: Path) -> None:
    f = put(tmp_path / "top.py", "def f(): pass\n")
    put(tmp_path / "TOP.PYD", b"")
    if WIN:
        assert pd(f, ["f"]) is None  # [Win]
    else:
        assert pd(f, ["f"]) == (str(f), 0, 4, 5)  # [Linux]


@LINUX_ONLY
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root can list any folder")
def test_U80_a_folder_that_cannot_be_listed(tmp_path: Path) -> None:
    d = tmp_path / "d"
    f = put(d / "top.py", "def f(): pass\n")
    os.chmod(d, 0)
    try:
        assert pd(f, ["f"]) is None
    finally:
        os.chmod(d, 0o755)


# =============================================================================================
# Depth (U91 to U93): a fresh process each time, at the limit 1 000 and at 16 384
# =============================================================================================

DEPTH_SCRIPT = """
import json, sys
from bogolang.lsp import package_definition
if sys.argv[1] == "big":
    sys.setrecursionlimit(16384)
print(json.dumps([package_definition(f, ["f"], None) for f in sys.argv[2:]]))
"""


def in_fresh_process(files: list[Path], limit: str) -> list[Any]:
    r = subprocess.run([sys.executable, "-c", DEPTH_SCRIPT, limit, *map(str, files)], capture_output=True, timeout=300)
    assert r.returncode == 0, r.stderr[-3000:]
    out: list[Any] = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])
    return out


def exactly(head: str, unit: str, tail: str, size: int) -> str:
    """HEAD, UNIT repeated, TAIL, then one comment line, so that the text holds exactly SIZE bytes."""
    n = (size - len(head) - len(tail) - 3) // len(unit)
    return ax._padded(head + unit * n + tail, size)


@pytest.mark.parametrize("limit", ["default", "big"])
def test_U91_a_chain_every_system_parses(tmp_path: Path, limit: str) -> None:
    f = put(tmp_path / "top.py", "x = " + "+".join(["a"] * 3000) + "\ndef f(): pass\n")
    got = in_fresh_process([f], limit)
    assert got == [[str(f), 1, 4, 5]], got


@pytest.mark.parametrize("limit", ["default", "big"])
def test_U92_a_chain_that_depends_on_the_stack(tmp_path: Path, limit: str) -> None:
    plus = put(tmp_path / "a" / "top.py", exactly("def f(): pass\nx = ", "a+", "a\n", LIMIT))
    dots = put(tmp_path / "b" / "top.py", exactly("def f(): pass\nx = a", ".b", "\n", LIMIT))
    plain = put(tmp_path / "c" / "top.py", "def f():\n    pass\n")  # the file of U12
    assert os.path.getsize(plus) == LIMIT and os.path.getsize(dots) == LIMIT
    got = in_fresh_process([plus, dots, plain], limit)
    for g, f in zip(got[:2], (plus, dots)):
        assert g is None or g == [str(f), 0, 4, 5], g
    assert got[2] == [str(plain), 0, 4, 5], got


@pytest.mark.parametrize("limit", ["default", "big"])
def test_U93_a_chain_no_system_parses(tmp_path: Path, limit: str) -> None:
    f = put(tmp_path / "top.py", exactly("def f(): pass\nx = ", "-", "a\n", LIMIT))
    assert in_fresh_process([f], limit) == [None]


# =============================================================================================
# stdlib_folder (U54 to U58, U82, U83) and lsp.Good (U84)
# =============================================================================================


def test_U54() -> None:
    assert norm(sf(sys.executable)) == norm(sysconfig.get_path("stdlib"))


def venv(base: Path, scripts: str, cfg: str) -> Path:
    py = put(base / "V" / scripts, b"")
    put(base / "V" / "pyvenv.cfg", cfg)
    return py


def test_U55_U57_windows_layout(tmp_path: Path) -> None:
    e = tmp_path / "E"
    os_py = put(e / "Lib" / "os.py", b"")
    py = venv(tmp_path, "Scripts/python.exe", f"home = {e}\nversion = 3.13.1\n")
    same_file(sf(py), e / "Lib")  # U55
    os_py.unlink()
    assert sf(py) is None  # U57


def test_U56_linux_layout(tmp_path: Path) -> None:
    e = tmp_path / "E"
    put(e / "lib" / "python3.13" / "os.py", b"")
    py = venv(tmp_path, "bin/python", f"home = {e / 'bin'}\nversion_info = 3.13.1.final.0\n")
    same_file(sf(py), e / "lib" / "python3.13")


def test_U58(tmp_path: Path) -> None:
    e = tmp_path / "E"
    put(e / "python.exe", b"")
    put(e / "Lib" / "os.py", b"")
    assert not (tmp_path / "pyvenv.cfg").exists()
    assert sf(e / "python.exe") is None
    # reading: the second call is a V whose pyvenv.cfg holds no home line, only a version
    py = venv(tmp_path, "Scripts/python.exe", "version = 3.13.1\n")
    assert sf(py) is None


def test_U82(tmp_path: Path) -> None:
    e = tmp_path / "E"
    put(e / "Lib" / "os.py", b"")
    py = venv(tmp_path, "Scripts/python.exe", f"home = {e}\n")
    assert sf(py) is None


@pytest.mark.skipif(WIN, reason="[Linux] making a link on Windows needs a right a test may lack")
def test_U83_a_link_is_not_resolved(tmp_path: Path) -> None:
    e = tmp_path / "E"
    put(e / "lib" / "python3.13" / "os.py", b"")
    target = put(e / "bin" / "python3.13", b"")
    (tmp_path / "V" / "bin").mkdir(parents=True)
    py = tmp_path / "V" / "bin" / "python"
    py.symlink_to(target)
    put(tmp_path / "V" / "pyvenv.cfg", f"home = {e / 'bin'}\nversion_info = 3.13.1.final.0\n")
    same_file(sf(py), e / "lib" / "python3.13")


def test_U84_good_keeps_rows_of_ten_values() -> None:
    good = lsp_name("Good")
    r10: list[Any] = [0, 0, 0, 1, "x", "name", "x: int", None, ["builtins.int"], None]
    r9, r11 = r10[:9], r10 + [None]
    assert good("x\n", "k", [r9, r10, r11]).rows == [r10]


# =============================================================================================
# _package_place (U85 to U90, U96)
# =============================================================================================


def test_U85_two_holders(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    f = put(a / "top.py", "def f(): pass\n")
    put(b / "top" / "__init__.py", "def f(): pass\n")
    assert pp(["top", "f", f, None, None], [a, b]) is None
    placed(pp(["top", "f", f, None, None], [a]), f, (0, 4, 5))


def test_U86_a_name_of_the_standard_library(tmp_path: Path) -> None:
    f = put(tmp_path / "math.py", "def sqrt(x): pass\n")
    assert pp(["math", "sqrt", f, None, None], [tmp_path]) is None


def test_U87_the_file_read_is_not_in_the_holder(tmp_path: Path) -> None:
    a, c = tmp_path / "a", tmp_path / "c"
    put(a / "top.py", "def f(): pass\n")
    f3 = put(c / "top.py", "def f(): pass\n")
    assert pp(["top", "f", f3, None, None], [a]) is None


def test_U88_bogolang_own_stub(tmp_path: Path) -> None:
    f = put(tmp_path / "top" / "__init__.py", "class C:\n    def m(self): pass\n")
    assert pp(["top", "C.m", "x.pyi", "any", None], [tmp_path]) is None
    placed(pp(["top", "C", "x.pyi", "any", None], [tmp_path]), f, (0, 6, 7))


def test_U89_no_folder(tmp_path: Path) -> None:
    f = put(tmp_path / "top.py", "def f(): pass\n")
    assert pp(["top", "f", f, None, None], []) is None


def test_U90_a_stub_beside_the_source(tmp_path: Path) -> None:
    py = put(tmp_path / "duo.py", "def w() -> int:\n    return 1\n")
    pyi = put(tmp_path / "duo.pyi", "def w() -> int: ...\n")
    placed(pp(["duo", "w", pyi, "def", None], [tmp_path]), py, (0, 4, 5))
    assert pp(["duo", "w", pyi, "class", None], [tmp_path]) is None


def test_U96_the_compiled_folder_of_the_standard_library(tmp_path: Path) -> None:
    assert "zzmod" not in sys.stdlib_module_names
    e, e2, two = tmp_path / "E", tmp_path / "E2", tmp_path / "F2"
    put(e / "Lib" / "os.py", b"")
    pyd = put(e / "DLLs" / "zzmod.pyd", b"")
    lib2 = e2 / "lib" / "python3.13"
    put(lib2 / "os.py", b"")
    so = put(lib2 / "lib-dynload" / "zzmod.cpython-313-x86_64-linux-gnu.so", b"")
    f = put(two / "zzmod.py", "def f(): pass\n")
    value: list[str | Path | None] = ["zzmod", "f", f, None, None]
    assert pp(value, [e / "Lib", two]) is None
    assert pp(value, [lib2, two]) is None
    pyd.unlink()
    so.unlink()
    placed(pp(value, [e / "Lib", two]), f, (0, 4, 5))
    placed(pp(value, [lib2, two]), f, (0, 4, 5))
