"""Go to the definition into a Python package in bogo lsp (DESIGN.md 90.59, step 6b: rules P1 to
P18, W1 to W7). The builder's own tests. The worker's check runs in this process (lsp._one with the
map of the editor on), with the made-up packages of section 3.0 in a folder of their own that this
process puts on its path, as PYTHONPATH would; the definition is asked of the server's functions with
no server. The functions of P16 are also called alone, on folders made by the test. Every file is
written as bytes."""
from __future__ import annotations

import os
import subprocess
import sys
import sysconfig
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from bogolang import lsp, typemap
from test_lsp_annotations import HOPS, LINKS, MORE

LIMIT = lsp.PACKAGE_FILE_LIMIT if hasattr(lsp, "PACKAGE_FILE_LIMIT") else 262_144
STDLIB = sysconfig.get_path("stdlib")


def _padded(head: str, size: int) -> str:
    """head, then one comment line of # signs and a line end, so that the text holds size bytes."""
    return head + "#" * (size - len(head.encode("utf-8")) - 1) + "\n"


PKGS = {
    "typedpkg/__init__.py": "def f() -> int:\n    return 1\n\n\nLIMIT: int = 5\n\n\nclass Base:\n    def close(self) -> None:\n"
                            "        pass\n\n\nclass Sub(Base):\n    def close(self) -> None:\n        pass\n",
    "typedpkg/py.typed": "",
    "stubbed/__init__.pyi": "class Base:\n    def close(self) -> None: ...\n    def flush(self) -> None: ...\n\n"
                            "class Sub(Base): ...\n\nclass M: ...\n\ndef g() -> int: ...\n\nN: int\n",
    "stubbed/__init__.py": "class Base:\n    def close(self):\n        pass\n\n    def flush(self):\n        pass\n\n\n"
                           "class Sub(Base):\n    def close(self):\n        pass\n\n\nM = dict\n\n\ndef g():\n    return 1\n\n\nN = 1\n",
    "stubbed/py.typed": "",
    "plainpkg/__init__.py": "def h():\n    return 1\n",
    "sep-stubs/__init__.pyi": "def k() -> int: ...\n",
    "sep/__init__.py": "def k():\n    return 1\n",
    "twice/__init__.py": "def t() -> int:\n    return 1\n\n\ndef t() -> int:\n    return 2\n",
    "twice/py.typed": "",
    "comp/__init__.py": "def c() -> int:\n    return 1\n", "comp/py.typed": "", "comp/__init__.cp313-win_amd64.pyd": "",
    "comp2/__init__.py": "def c() -> int:\n    return 1\n", "comp2/py.typed": "",
    "comp2/__init__.cpython-313-x86_64-linux-gnu.so": "",
    "big/__init__.py": _padded("def b() -> int:\n    return 1\n", LIMIT + 1), "big/py.typed": "",
    "helper/__init__.py": "def u() -> int:\n    return 2\n", "helper/py.typed": "",
    "helper2/__init__.py": "def w() -> int:\n    return 2\n", "helper2/py.typed": "",
    "typed2/__init__.py": "class Base:\n    def opened(self) -> int:\n        return 1\n\n\nclass Sub(Base):\n    pass\n",
    "typed2/py.typed": "",
    "broken/__init__.pyi": "def z() -> int: ...\n",
    "broken/__init__.py": "def z(:\n", "broken/py.typed": "",
    "nest2/__init__.pyi": "class Outer:\n    class Inner: ...\n",
    "nest2/__init__.py": "class Outer:\n    class Inner:\n        pass\n", "nest2/py.typed": "",
    "colorsys/__init__.py": "def rgb_to_yiq(r, g, b):\n    return (r, g, b)\n",
    # the amendment of the code review (90.59, L-D28 to L-D34)
    "rex/__init__.py": "__all__ = ['f', 'Widget']\nfrom .impl import f\nfrom .impl import Thing as Widget\n",
    "rex/impl.py": "def f() -> int:\n    return 1\n\n\nclass Thing:\n    def go(self) -> int:\n        return 1\n",
    "rex/py.typed": "",
    "rexbad/__init__.py": "__all__ = ['f']\nfrom .impl import f\n\n\ndef f() -> int:\n    return 2\n",
    "rexbad/impl.py": "def f() -> int:\n    return 1\n", "rexbad/py.typed": "",
    "anyb/__init__.py": "from anyu import UB\n\n\nclass Base:\n    def opened(self) -> int:\n        return 1\n\n\n"
                        "class Sub(UB, Base):\n    pass\n",
    "anyb/py.typed": "", "anyu/__init__.py": "class UB:\n    def opened(self):\n        return 0\n",
    "getb/__init__.py": "class Base:\n    def m(self) -> int:\n        return 1\n\n\nclass Sub(Base):\n"
                        "    def __getattribute__(self, n: str) -> object:\n        return 5\n",
    "getb/py.typed": "",
    "ovl/__init__.py": "from typing import overload\n\n\ndef f(x: int) -> int:\n    return x\n\n\n@overload\n"
                       "def f(x: int) -> int: ...\n",
    "ovl/py.typed": "",
    "nfk/__init__.py": "def ｆ(f: int = 0) -> int:\n    return f\n", "nfk/py.typed": "",
    "star1/__init__.py": "f: int = 1; from .star import *\n", "star1/star.py": "f: int = 2\n", "star1/py.typed": "",
    # the second code review (L-D37, L-D38; F2)
    "selfre/__init__.py": "", "selfre/py.typed": "",
    "selfre/m.py": "def f() -> int:\n    return 1\n\n\nfrom selfre.m import f as g\n\n\n"
                   "def g() -> int:  # type: ignore[no-redef]\n    return 2\n\n\n__all__ = ['f', 'g']\n",
    "metab/__init__.py": "class Meta(type):\n    def __getattribute__(cls, name: str) -> object:\n"
                         "        return super().__getattribute__(name)\n\n\nclass C(metaclass=Meta):\n    @classmethod\n"
                         "    def make(cls) -> int:\n        return 1\n",
    "metab/py.typed": "",
    "metan/__init__.py": "class Meta(type):\n    def make(cls) -> int:\n        return 3\n\n\nclass C(metaclass=Meta):\n"
                         "    @classmethod\n    def make(cls) -> int:  # type: ignore[override]\n        return 1\n",
    "metan/py.typed": "",
    "metaok/__init__.py": "class Meta(type):\n    def hello(cls) -> int:\n        return 3\n\n\nclass C(metaclass=Meta):\n"
                          "    @classmethod\n    def make(cls) -> int:\n        return 1\n",
    "metaok/py.typed": "",
    "getb2/__init__.py": "class Base:\n    def __getattribute__(self, n: str) -> object:\n        return 5\n\n\n"
                         "class Mid(Base):\n    def m(self) -> int:\n        return 1\n\n\nclass Sub(Mid):\n    pass\n",
    "getb2/py.typed": "",
}
NAMED2_LINES = [
    "edition 2027", "import getb2", "import metab", "import metan", "import metaok", "import selfre.m", "", "",
    "class Named2:",  # 9
    "    @staticmethod",
    "    def main(args: list[str]) -> None:",
    "        a: int = selfre.m.g()",  # 12
    "        b: int = metab.C.make()",
    "        c: int = metan.C.make()",
    "        d: int = metaok.C.make()",  # 15
    "        e: int = getb2.Sub().m()",
    "        print(a, b, c, d, e)",
]
NAMED2 = "\n".join(NAMED2_LINES) + "\n"
NAMED_LINES = [
    "edition 2027", "import json", "import anyb", "import getb", "import nfk", "import ovl", "import rex",
    "import rexbad", "import star1", "from rex import f as rf", "", "",
    "class Named:",  # 13
    "    @staticmethod",
    "    def main(args: list[str]) -> None:",
    "        a: int = rex.f()",  # 16
    "        b: int = rf()",
    "        w: rex.Widget = rex.Widget()",
    "        c: int = rexbad.f()",
    "        d: int = anyb.Sub().opened()",  # 20
    "        e: int = getb.Sub().m()",
    "        g: int = ovl.f(1)",
    "        h: int = nfk.f()",
    "        i: int = star1.f",
    "        k: type[json.JSONDecodeError] = json.JSONDecodeError",  # 25
    "        print(a, b, w, c, d, e, g, h, i, k)",
]
NAMED = "\n".join(NAMED_LINES) + "\n"
ORDER = ("edition 2027\nimport colorsys\n\n\nclass Order:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
         "        y: tuple[float, float, float] = colorsys.rgb_to_yiq(0.1, 0.2, 0.3)\n        print(y)\n")
ROOTFILES = {
    "hops.bogo": HOPS, "Links.bogo": LINKS, "More.bogo": MORE, "Order.bogo": ORDER, "Named.bogo": NAMED, "Named2.bogo": NAMED2,
    "helper.py": "def u() -> int:\n    return 1\n",
    "solo.py": "def s() -> int:\n    return 1\n",
    "duo.py": "def w() -> int:\n    return 1\n", "duo.pyi": "def w() -> int: ...\n",
    "helper2.py": "def w() -> int:\n    return 1\n", "helper2.pyi": "def w() -> int: ...\n",
}
CHECKED = ("Links.bogo", "More.bogo", "Order.bogo", "Named.bogo", "Named2.bogo")


def _write(folder: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(text.encode("utf-8"))


class Root:
    def __init__(self, folder: Path, pkgs: Path, data: dict[str, Any]) -> None:
        self.folder, self.pkgs, self.data = folder, pkgs, data

    def good(self, name: str) -> lsp.Good | None:
        path = str(self.folder / name)
        got = self.data[path]
        return lsp.Good(ROOTFILES[name], lsp._key(path), got["files"][path], got.get("folders"))


@pytest.fixture(scope="module")
def root(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Root]:
    from mypy import modulefinder

    folder = tmp_path_factory.mktemp("pkgroot").resolve()
    pkgs = tmp_path_factory.mktemp("pkgs").resolve()
    _write(folder, ROOTFILES)
    _write(pkgs, PKGS)
    assert os.path.getsize(pkgs / "big" / "__init__.py") == LIMIT + 1
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(typemap, "EXTRA", True)
        mp.setattr(sys, "path", [sys.path[0], str(pkgs), *sys.path[1:]])  # as PYTHONPATH would
        modulefinder.get_search_dirs.cache_clear()
        texts = {str(folder / n): t for n, t in ROOTFILES.items() if n.endswith(".bogo")}
        data: dict[str, Any] = {}
        for name in CHECKED:
            got = lsp._one({"file": str(folder / name), "texts": texts})
            assert got.get("diags") == [] and "data" in got, got
            data[str(folder / name)] = got["data"]
        modulefinder.get_search_dirs.cache_clear()
    yield Root(folder, pkgs, data)


def pos(text: str, line: int, word: str, nth: int = 1) -> tuple[int, int]:
    import re

    s = text.split("\n")[line - 1]
    col = [m.start() for m in re.finditer(rf"(?<!\w){re.escape(word)}(?!\w)", s)][nth - 1]
    return line - 1, len(s[:col].encode("utf-16-le")) // 2


def _norm(p: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def define(r: Root, name: str, line: int, word: str, nth: int = 1) -> tuple[str, int, int, int] | None:
    path = r.folder / name
    at = pos(ROOTFILES[name], line, word, nth)
    got = lsp.define(lsp.Now(ROOTFILES[name], path, None), r.good(name), lsp._key(path), path.as_uri(), {}, *at)
    if got is None:
        return None
    p = urllib.request.url2pathname(urllib.parse.urlparse(got["uri"]).path)
    s, e = got["range"]["start"], got["range"]["end"]
    assert s["line"] == e["line"]
    return _norm(p), s["line"], s["character"], e["character"]


def pk(r: Root, rel: str, line: int, s: int, e: int) -> tuple[str, int, int, int]:
    return _norm(r.pkgs / rel), line, s, e


def std(rel: str, starts: str, word: str) -> tuple[str, int, int, int]:
    """The place of the one line of a file of the standard library that starts with starts."""
    f = Path(STDLIB) / rel
    lines = f.read_bytes().decode("utf-8").replace("\r\n", "\n").split("\n")
    found = [n for n, s in enumerate(lines) if s.startswith(starts)]
    assert len(found) == 1, found
    c = lines[found[0]].index(word)
    return _norm(f), found[0], c, c + len(word)


# ---------------------------------------------------------------- through the worker (7.1, 7.2, 7.2b)


def test_a_typed_package(root: Root) -> None:
    assert define(root, "Links.bogo", 51, "Sub", 1) == pk(root, "typedpkg/__init__.py", 12, 6, 9)  # T21
    assert define(root, "Links.bogo", 49, "f") == pk(root, "typedpkg/__init__.py", 0, 4, 5)  # T22
    assert define(root, "Links.bogo", 50, "LIMIT") == pk(root, "typedpkg/__init__.py", 4, 0, 5)  # T23
    assert define(root, "Links.bogo", 51, "Sub", 2) == pk(root, "typedpkg/__init__.py", 12, 6, 9)  # T24
    assert define(root, "Links.bogo", 52, "close") == pk(root, "typedpkg/__init__.py", 13, 8, 13)  # T25
    assert define(root, "More.bogo", 77, "opened") == pk(root, "typed2/__init__.py", 1, 8, 14)  # T66
    for n in (1, 2):  # T69
        assert define(root, "More.bogo", 76, "Sub", n) == pk(root, "typed2/__init__.py", 5, 6, 9)


def test_a_package_read_through_a_stub(root: Root) -> None:
    for n in (1, 2):  # T26
        assert define(root, "Links.bogo", 53, "Sub", n) == pk(root, "stubbed/__init__.py", 8, 6, 9)
    assert define(root, "Links.bogo", 54, "close") is None  # T27: the stub names Base.close, the receiver is Sub
    assert define(root, "Links.bogo", 56, "close") == pk(root, "stubbed/__init__.py", 1, 8, 13)  # T28
    assert define(root, "Links.bogo", 55, "Base", 1) == pk(root, "stubbed/__init__.py", 0, 6, 10)  # T29
    assert define(root, "Links.bogo", 57, "g") == pk(root, "stubbed/__init__.py", 16, 4, 5)  # T30
    assert define(root, "Links.bogo", 58, "N") == pk(root, "stubbed/__init__.py", 20, 0, 1)  # T31
    for n in (1, 2):  # T32: a class in the stub, an assignment in the source
        assert define(root, "Links.bogo", 59, "M", n) is None
    assert define(root, "Links.bogo", 61, "k") == pk(root, "sep/__init__.py", 0, 4, 5)  # T34


def test_a_package_with_no_types(root: Root) -> None:
    assert define(root, "Links.bogo", 60, "h") == pk(root, "plainpkg/__init__.py", 0, 4, 5)  # T33
    assert define(root, "More.bogo", 80, "x") is None  # T68: a member of a package with no types


def test_nowhere_when_not_certain(root: Root, capsys: pytest.CaptureFixture[str]) -> None:
    assert define(root, "Links.bogo", 62, "t") is None  # T35: two definitions
    for n in (1, 2):  # T36: a compiled module beside the source
        assert define(root, "Links.bogo", 63, "c", n) is None
    assert define(root, "Links.bogo", 64, "b") is None  # T37: one byte over the limit
    assert define(root, "Links.bogo", 65, "u") is None  # T38: ROOT and PKGS both hold helper
    assert define(root, "More.bogo", 81, "w") is None  # T69: ROOT and PKGS both hold helper2
    assert define(root, "More.bogo", 78, "z") is None  # T67: a syntax error in the source
    for n in (1, 2):  # T70: a nested class of a module read through a stub
        assert define(root, "More.bogo", 84, "Inner", n) is None
    assert "failed" not in capsys.readouterr().err


def test_module_names_and_builtins_go_nowhere(root: Root) -> None:
    for line, word in ((49, "typedpkg"), (60, "plainpkg"), (66, "json"), (72, "print"), (71, "sqrt")):  # T39, T40
        assert define(root, "Links.bogo", line, word) is None, word


def test_a_py_file_of_the_root(root: Root) -> None:
    assert define(root, "More.bogo", 82, "s") == (_norm(root.folder / "solo.py"), 0, 4, 5)  # T69
    assert define(root, "More.bogo", 83, "w") == (_norm(root.folder / "duo.py"), 0, 4, 5)  # T69: duo.pyi was read


def test_the_standard_library(root: Root) -> None:  # [E]
    assert define(root, "Links.bogo", 66, "loads") == std("json/__init__.py", "def loads(", "loads")  # T41
    assert define(root, "Links.bogo", 67, "INFO") == std("logging/__init__.py", "INFO = 20", "INFO")  # T42
    for n in (1, 2):  # T43
        assert define(root, "Links.bogo", 68, "FileHandler", n) == std(
            "logging/__init__.py", "class FileHandler(", "FileHandler")
    assert define(root, "Links.bogo", 69, "close") is None  # T44: the stub lists close on Handler
    assert define(root, "Links.bogo", 70, "Mapping") is None  # T45: a class in the stub, not in the source
    assert define(root, "Order.bogo", 8, "rgb_to_yiq") is None  # T45b: PKGS holds colorsys too


def test_hover_and_the_rows_of_today_stay(root: Root) -> None:
    path = root.folder / "Links.bogo"
    now = lsp.Now(LINKS, path, None)
    got = lsp.hover(now, root.good("Links.bogo"), *pos(LINKS, 49, "f"), False)
    assert got is not None and "def f() -> int" in got["contents"]["value"]  # T46
    assert define(root, "Links.bogo", 45, "link") == (_norm(path), 44, 8, 12)  # T47


def test_the_rows_and_the_folders(root: Root) -> None:
    got = root.data[str(root.folder / "Links.bogo")]
    rows = got["files"][str(root.folder / "Links.bogo")]
    assert rows and all(len(r) == 10 for r in rows)
    folders = [_norm(f) for f in got["folders"]]
    assert folders[0] == _norm(root.folder)  # P3: the root first
    assert _norm(STDLIB) in folders and _norm(root.pkgs) in folders
    assert folders.index(_norm(STDLIB)) < folders.index(_norm(root.pkgs))
    assert not any(f.endswith(_norm("gen-check")) for f in folders)
    values = {(r[4], tuple(r[9]) if r[9] else None) for r in rows if r[0] in (52, 66)}
    # seven values since the amendment L-D28: a member through a receiver has no named module
    assert ("close", ("typedpkg", "Sub.close", _norm(root.pkgs / "typedpkg/__init__.py"), "def", "typedpkg.Sub",
                      None, None)) in {(n, (*v[:2], _norm(v[2]), *v[3:]) if v else None) for n, v in values}
    assert ("loads", ("json", "loads", None, "def", None, "json", "loads")) in values
    assert not any(n == "json" and v for n, v in values)  # a module has no tenth value
    assert not any(r[9] for r in rows if r[4] in ("link", "Link", "Hop", "H"))  # a class of the program: where


def test_the_file_is_read_when_asked(root: Root) -> None:  # T53
    f = root.pkgs / "typedpkg" / "__init__.py"
    old = f.read_bytes()
    try:
        f.write_bytes(b"# moved\n" + old)
        assert define(root, "Links.bogo", 49, "f") == pk(root, "typedpkg/__init__.py", 1, 4, 5)
    finally:
        f.write_bytes(old)


def test_a_good_check_keeps_rows_of_ten() -> None:  # U84, W5
    r9, r10, r11 = list(range(9)), list(range(10)), list(range(11))
    g = lsp.Good("x\n", "k", [r9, r10, r11])  # type: ignore[list-item]
    assert g.rows == [r10] and g.folders is None
    assert lsp.Good("x\n", "k", [], []).folders == []


# ---------------------------------------------------------------- the amendment L-D28 to L-D34, through the worker


def test_a_name_re_exported(root: Root) -> None:  # L-D28
    impl = "rex/impl.py"
    assert define(root, "Named.bogo", 16, "f") == pk(root, impl, 0, 4, 5)  # rex binds f once, by an import
    assert define(root, "Named.bogo", 17, "rf") == pk(root, impl, 0, 4, 5)  # from rex import f as rf
    for n in (1, 2):  # rex binds Widget as Thing; the annotation and the value
        assert define(root, "Named.bogo", 18, "Widget", n) == pk(root, impl, 4, 6, 11)
    assert define(root, "Named.bogo", 19, "f") is None  # rexbad binds f twice
    assert define(root, "Named.bogo", 24, "f") is None  # L-D31: a star import after, on the same line
    for n in (1, 2):  # kept: json binds JSONDecodeError once, from .decoder
        assert define(root, "Named.bogo", 25, "JSONDecodeError", n) == std(
            "json/decoder.py", "class JSONDecodeError(", "JSONDecodeError")


def test_members_and_defs_that_are_not_certain(root: Root) -> None:
    assert define(root, "Named.bogo", 20, "opened") is None  # L-D29: a base that is Any
    assert define(root, "Named.bogo", 21, "m") is None  # L-D33: __getattribute__ in the order
    assert define(root, "Named.bogo", 22, "f") is None  # L-D34: an overload after the def
    assert define(root, "Named.bogo", 23, "f") is None  # L-D32: the def's own name is a full-width f


def test_the_second_review(root: Root) -> None:
    assert define(root, "Named2.bogo", 12, "g") is None  # L-D37, N03: g re-exported from f, then def g
    assert define(root, "Named2.bogo", 13, "make") is None  # L-D38, N23: the metaclass binds __getattribute__
    assert define(root, "Named2.bogo", 14, "make") is None  # L-D38: the metaclass binds make too
    assert define(root, "Named2.bogo", 15, "make") == pk(root, "metaok/__init__.py", 7, 8, 12)  # a plain metaclass
    assert define(root, "Named2.bogo", 16, "m") is None  # F2: __getattribute__ on a base above Mid


def test_the_named_values(root: Root) -> None:  # the sixth and seventh values
    path = str(root.folder / "Named.bogo")
    rows = root.data[path]["files"][path]
    got = {(r[0], r[4]): r[9] for r in rows}
    assert got[(17, "rf")] is not None and got[(17, "rf")][5:] == ["rex", "f"]
    assert got[(16, "f")] is not None and got[(16, "f")][5:] == ["rex", "f"]
    assert got[(26, "print")] is None  # a built-in name: no import, no tenth value


# ---------------------------------------------------------------- module_file (P5)


def files(folder: Path, spec: dict[str, str | bytes]) -> None:
    for name, text in spec.items():
        p = folder / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))


def test_module_file(tmp_path: Path) -> None:
    import importlib.machinery

    a, b = tmp_path / "a", tmp_path / "b"
    files(a, {"pkg/__init__.py": "", "pkg/mod.py": "x = 1\n", "only.pyi": "", "pc.pyc": b"\x00",
              "cx.py": "", "cx" + importlib.machinery.EXTENSION_SUFFIXES[0]: "", "ns/a.txt": "",
              "reg/__init__.py": "", "reg/ns/mod.py": "", "top.py": ""})
    files(b, {"pkg/mod2.py": "", "ns/mod.py": "", "top.py": ""})
    assert _norm(lsp.module_file("pkg", [str(a)]) or "") == _norm(a / "pkg/__init__.py")  # U1
    assert _norm(lsp.module_file("pkg.mod", [str(a)]) or "") == _norm(a / "pkg/mod.py")  # U2
    assert lsp.module_file("only", [str(a)]) is None  # U3
    assert lsp.module_file("cx", [str(a)]) is None  # U4
    assert lsp.module_file("pc", [str(a)]) is None  # U5
    assert lsp.module_file("pkg.mod2", [str(a), str(b)]) is None  # U6: a regular package hides the later one
    assert _norm(lsp.module_file("ns.mod", [str(a), str(b)]) or "") == _norm(b / "ns/mod.py")  # U7
    assert _norm(lsp.module_file("top", [str(a), str(b)]) or "") == _norm(a / "top.py")  # U8
    assert lsp.module_file("reg.ns.mod", [str(a)]) is None  # U81
    for m, f in (("nothere", [str(a)]), ("", [str(a)]), ("top", [])):  # U11
        assert lsp.module_file(m, f) is None


def test_module_file_imports_nothing(tmp_path: Path) -> None:  # U10
    mark = tmp_path / "mark"
    files(tmp_path / "f", {"pkgx9/__init__.py": f"open(r'{mark}', 'w').write('ran')\n", "pkgx9/mod.py": ""})
    assert _norm(lsp.module_file("pkgx9.mod", [str(tmp_path / "f")]) or "") == _norm(tmp_path / "f/pkgx9/mod.py")
    assert not mark.exists() and "pkgx9" not in sys.modules


def test_module_file_in_a_zip(tmp_path: Path) -> None:  # U9
    import zipfile

    z = tmp_path / "z.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("top.py", "def f(): pass\n")
    assert lsp.module_file("top", [str(z)]) is None


# ---------------------------------------------------------------- package_definition (P7 to P15)

CASES: list[tuple[str, str | bytes, list[str], str | None, tuple[int, int, int] | None]] = [
    ("U12", "def f():\n    pass\n", ["f"], None, (0, 4, 5)),
    ("U13", "class C:\n    def m(self):\n        pass\n", ["C", "m"], None, (1, 8, 9)),
    ("U14", "def f(): pass\ndef f(): pass\n", ["f"], None, None),
    ("U15", "from typing import overload\n@overload\ndef f(x: int) -> int: ...\n@overload\ndef f(x: str) -> str: ...\n"
            "def f(x): return x\n", ["f"], None, (5, 4, 5)),
    ("U16", "import typing\n" "@typing.overload\ndef f(x: int) -> int: ...\ndef f(x): return x\n", ["f"], None, (3, 4, 5)),
    ("U17", "class C:\n    @property\n    def p(self): return 1\n    @p.setter\n    def p(self, v): pass\n",
     ["C", "p"], None, (2, 8, 9)),
    ("U18", "try:\n    from _x import f\nexcept ImportError:\n    def f(): pass\n", ["f"], None, None),
    ("U19", "import sys\nif sys.platform == 'win32':\n    def f(): pass\nelse:\n    def f(): pass\n", ["f"], None, None),
    ("U20a", "f = 1\n", ["f"], None, (0, 0, 1)),
    ("U20b", "f: int = 1\n", ["f"], None, (0, 0, 1)),
    ("U21", "def f(:\n", ["f"], None, None),
    ("U22", "def g():\n    def f(): pass\n", ["f"], None, None),
    ("U23", "class D: pass\nC = D\n", ["C", "x"], None, None),
    ("U24", b"# -*- coding: latin-1 -*-\n\xe9 = 0; f = 1\n", ["f"], None, (1, 7, 8)),
    ("U25", "x = \"\U0001F600\"; f = 1\n", ["f"], None, (0, 10, 11)),
    ("U26", "async def f(): pass\n", ["f"], None, (0, 10, 11)),
    ("U27", "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    class C: pass\nelse:\n    class C: pass\n",
     ["C"], None, None),
    ("U28", "def f(): pass\n", [], None, None),
    ("U29a", "import f\ndef f(): pass\n", ["f"], None, None),
    ("U29b", "import f.g\ndef f(): pass\n", ["f"], None, None),
    ("U29c", "def f(): pass\ndel f\n", ["f"], None, None),
    ("U29d", "import x as f\ndef f(): pass\n", ["f"], None, None),
    ("U30", "from os import *\ndef f(): pass\n", ["f"], None, (1, 4, 5)),
    ("U31", "def f(): pass\nfrom os import *\n", ["f"], None, None),
    ("U32", "class C:\n    def m(self):\n        self.f = 1\n    def f(self): pass\n", ["C", "f"], None, (3, 8, 9)),
    ("U33a", "a, f = 1, 2\n", ["f"], None, None),
    ("U33b", "[a, *f] = [1, 2]\n", ["f"], None, None),
    ("U34", "@decorate\ndef f(): pass\n", ["f"], None, (1, 4, 5)),
    ("U35", "a = f = 1\n", ["f"], None, None),
    ("U36", "f: int\n", ["f"], None, None),
    ("U37", "from _c import *\nf: int\n", ["f"], None, None),
    ("U38", "class C:\n    f: int\n", ["C", "f"], None, (1, 4, 5)),
    ("U39", "def f(): pass\ntry:\n    pass\nexcept* ValueError as f:\n    pass\n", ["f"], None, None),
    ("U40", "def f(): pass\nx = [f := 1 for _ in range(1)]\n", ["f"], None, None),
    ("U41", "def f(): pass\ng = lambda: (f := 1)\n", ["f"], None, (0, 4, 5)),
    ("U42", "def f(): pass\nmatch 1:\n    case f:\n        pass\n", ["f"], None, None),
    ("U43", "def \\\n    f(): pass\n", ["f"], None, None),
    ("U44a", "def f(): pass\nf += 1\n", ["f"], None, None),
    ("U44b", "def f(): pass\nfor f in []: pass\n", ["f"], None, None),
    ("U44c", "def f(): pass\nwith x as f: pass\n", ["f"], None, None),
    ("U45a", "def f(): pass\n", ["f"], "def", (0, 4, 5)),
    ("U45b", "def f(): pass\n", ["f"], "class", None),
    ("U45c", "def f(): pass\n", ["f"], "value", None),
    ("U46a", "class C: pass\n", ["C"], "class", (0, 6, 7)),
    ("U46b", "C = 1\n", ["C"], "class", None),
    ("U51", "x = 1\ntype f = int\n", ["f"], "value", (1, 5, 6)),
    ("U52", "class C:\n    class D:\n        def m(self): pass\n", ["C", "D", "m"], None, (2, 12, 13)),
    ("U53", "def f(): pass\nclass C:\n    pass\n", ["C", "f"], None, None),
    ("U59", "from os import *\nif X:\n    def f(): pass\n", ["f"], None, None),
    ("U60", "if X:\n    def f(): pass\n", ["f"], None, (1, 8, 9)),
    ("U61", "def __getattr__(n):\n    return 1\nif X:\n    def f(): pass\n", ["f"], None, None),
    ("U62", "def __getattr__(n):\n    return 1\ndef f(): pass\n", ["f"], None, (2, 4, 5)),
    ("U63", "class C:\n    def __getattr__(self, n): return 1\n    if X:\n        def m(self): pass\n", ["C", "m"], None, None),
    ("U64a", "class C:\n    def __getattribute__(self, n): return 1\n    def m(self): pass\n", ["C", "m"], None, None),
    ("U64b", "class C:\n    __getattribute__ = object.__getattribute__\n    def m(self): pass\n", ["C", "m"], None, None),
    ("U64c", "class C:\n    def __getattr__(self, n): return 1\n    def m(self): pass\n", ["C", "m"], None, (2, 8, 9)),
    ("U64d", "class B:\n    def __getattribute__(self, n): return 1\nclass C(B):\n    def m(self): pass\n",
     ["C", "m"], None, (3, 8, 9)),
    ("U65a", "tempdir = None\ndef setup():\n    global tempdir\n    tempdir = '/x'\n", ["tempdir"], None, None),
    ("U65b", "def f():\n    pass\ndef patch():\n    global f\n    f = 2\n", ["f"], None, None),
    ("U66a", "def f(): pass\ndef g(x=(f := 1)):\n    pass\n", ["f"], None, None),
    ("U66b", "def f(): pass\nclass C((f := object)):\n    pass\n", ["f"], None, None),
    ("U66c", "def f(): pass\n@(f := lambda g: g)\ndef h(): pass\n", ["f"], None, None),
    ("U66d", "def f(): pass\ng = lambda x=(f := 1): x\n", ["f"], None, None),
    ("U67a", b"# a\x1cb\x0cc\ndef f(): pass\n", ["f"], None, (1, 4, 5)),
    ("U67b", "x = '\u2028\u0085'\ndef f(): pass\n", ["f"], None, (1, 4, 5)),
    ("U68", b"# coding: cp1252\nx = '\x80\x80'; f = 1\n", ["f"], None, (1, 10, 11)),
    ("U69a", b"# coding: nosuch\nf = 1\n", ["f"], None, None),
    ("U69b", b"x = '\xff'\nf = 1\n", ["f"], None, None),
    ("U69c", b"f = 1\n\x00\n", ["f"], None, None),
    ("U70a", "def f(): pass\ntry:\n    pass\nexcept ValueError as f:\n    pass\n", ["f"], None, None),
    ("U70b", "def f(): pass\nmatch x:\n    case [*f]:\n        pass\n", ["f"], None, None),
    ("U70c", "def f(): pass\nmatch x:\n    case {**f}:\n        pass\n", ["f"], None, None),
    ("U70d", "def f(): pass\nmatch x:\n    case 1 as f:\n        pass\n", ["f"], None, None),
    ("U71", "class C:\n    @property\n    def p(self): return 1\n    @p.getter\n    def p(self): return 2\n"
            "    @p.deleter\n    def p(self): pass\n", ["C", "p"], None, (2, 8, 9)),
    ("U72", "from os import *\nfor i in []:\n    def f(): pass\n", ["f"], None, None),
    ("U73", "if X:\n    from os import *\ndef f(): pass\n", ["f"], None, (2, 4, 5)),
    ("U74", "def f(): pass\nasync with x as f:\n    pass\n", ["f"], None, None),
    ("U91", "x = " + "a+" * 2999 + "a\ndef f(): pass\n", ["f"], None, (1, 4, 5)),
    ("U93", "def f(): pass\nx = " + "-" * 200_000 + "a\n", ["f"], None, None),
    ("U94a", "class Base:\n    def run(self): pass\nclass Sub(Base):\n    if X:\n        def run(self): pass\n",
     ["Sub", "run"], None, None),
    ("U94b", "class C:\n    if X:\n        def m(self): pass\n", ["C", "m"], None, None),
    ("U94c", "class C:\n    try:\n        def m(self): pass\n    except ImportError:\n        pass\n", ["C", "m"], None, None),
    ("U95a", "import lazy\n__getattr__ = lazy.attach()\nif X:\n    def f(): pass\n", ["f"], None, None),
    ("U95b", "from lazy import __getattr__\nif X:\n    def f(): pass\n", ["f"], None, None),
    ("U95c", "if Y:\n    __getattr__ = g\nif X:\n    def f(): pass\n", ["f"], None, None),
    ("U95d", "__getattr__, y = g, 1\nif X:\n    def f(): pass\n", ["f"], None, None),
    ("U95e", "def h():\n    global __getattr__\n    __getattr__ = g\nif X:\n    def f(): pass\n", ["f"], None, None),
    ("U95f", "__getattr__ = g\ndef f(): pass\n", ["f"], None, (1, 4, 5)),
    ("crlf", b"x = 1\r\ny = 2\rdef f(): pass\r\n", ["f"], None, (2, 4, 5)),
    ("bom", b"\xef\xbb\xbfdef f(): pass\n", ["f"], None, (0, 4, 5)),
    ("walrus-if", "def f(): pass\nif (f := 1):\n    pass\n", ["f"], None, None),
    # the amendment of the code review (L-D31, L-D32, L-D34) and the plants no test caught (R12, R18)
    ("LD31-after", "f: int = 1; from star import *\n", ["f"], None, None),
    ("LD31-os", "sep: str = 'x'; from os import *\n", ["sep"], None, None),
    ("LD31-before", "from star import *; f: int = 1\n", ["f"], None, (0, 20, 21)),
    ("LD32-fullwidth", "def \uff46(f=0):\n    return f\n", ["f"], None, None),
    ("LD32-class", "class \uff23: C = 1\n", ["C"], None, None),
    ("LD32-tab", "def\tf(): pass\n", ["f"], None, (0, 4, 5)),
    ("LD32-spaces", "async  def   f(): pass\n", ["f"], None, (0, 13, 14)),
    ("LD32-formfeed", "class \x0cC: pass\n", ["C"], None, (0, 7, 8)),
    # E1, E2 of the second review: a guard only; a program cannot show it, the type checker's names are NFKC
    ("LD32-not-nfkc", "\uff46 = 1\n", ["\uff46"], None, None),
    ("LD32-target", "\uff46 = 1\n", ["f"], None, (0, 0, 1)),
    ("LD34-after", "from typing import overload\ndef f(x): return x\n@overload\ndef f(x: int) -> int: ...\n",
     ["f"], None, None),
    ("LD34-class", "import typing\nclass C:\n    def m(self): pass\n    @typing.overload\n    def m(self): ...\n",
     ["C", "m"], None, None),
    ("R12", "class C:\n    @property\n    def p(self): return 1\n    @q.setter\n    def p(self, v): pass\n",
     ["C", "p"], None, None),
    ("R18", "class C:\n    x = 1\n", ["C", "x"], "value", (1, 4, 5)),
]


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_package_definition(tmp_path: Path, case: tuple[str, str | bytes, list[str], str | None, Any]) -> None:
    _, text, names, kind, want = case
    files(tmp_path, {"top.py": text})
    f = str(tmp_path / "top.py")
    assert lsp.package_definition(f, names, kind) == (None if want is None else (f, *want))


def test_the_file_as_given(tmp_path: Path) -> None:  # ruling 3: not normalised
    files(tmp_path / "x", {"top.py": "def f(): pass\n"})
    given = str(tmp_path) + os.sep + "x" + os.sep + "." + os.sep + "top.py"
    assert lsp.package_definition(given, ["f"], None) == (given, 0, 4, 5)


@pytest.mark.parametrize("sibling", ["top.pyd", "top.so", "top.cp313-win_amd64.pyd", "top.cpython-313-x86_64-linux-gnu.so",
                                     "top.abi3.so", "top.a.b.pyd"])
def test_a_compiled_sibling(tmp_path: Path, sibling: str) -> None:  # U47, U79, ruling 7
    files(tmp_path, {"top.py": "def f(): pass\n", sibling: ""})
    assert lsp.package_definition(str(tmp_path / "top.py"), ["f"], None) is None


def test_unrelated_files_refuse_nothing(tmp_path: Path) -> None:  # U47, ruling 7
    files(tmp_path, {"top.py": "def f(): pass\n", "topx.pyd": "", "other.so": "", "top.txt": ""})
    f = str(tmp_path / "top.py")
    assert lsp.package_definition(f, ["f"], None) == (f, 0, 4, 5)


def test_a_compiled_init(tmp_path: Path) -> None:  # U48
    files(tmp_path, {"pkg/__init__.py": "def f(): pass\n", "pkg/__init__.cp313-win_amd64.pyd": ""})
    assert lsp.package_definition(str(tmp_path / "pkg/__init__.py"), ["f"], None) is None


def test_an_upper_case_sibling(tmp_path: Path) -> None:  # U78
    files(tmp_path, {"top.py": "def f(): pass\n", "TOP.PYD": ""})
    f = str(tmp_path / "top.py")
    assert lsp.package_definition(f, ["f"], None) == (None if sys.platform == "win32" else (f, 0, 4, 5))


def test_the_size_limit(tmp_path: Path) -> None:  # U49, ruling 6
    for size, want in ((LIMIT, (0, 4, 5)), (LIMIT + 1, None)):
        files(tmp_path, {"top.py": _padded("def f(): pass\n", size)})
        f = str(tmp_path / "top.py")
        assert os.path.getsize(f) == size
        assert lsp.package_definition(f, ["f"], None) == (None if want is None else (f, *want))


def test_files_that_are_refused(tmp_path: Path) -> None:
    files(tmp_path, {"top.pyi": "def f(): pass\n", "dir.py/x.txt": ""})
    for f in (tmp_path / "top.pyi", tmp_path / "nothere.py", tmp_path / "dir.py"):  # U50, U75
        assert lsp.package_definition(str(f), ["f"], None) is None


@pytest.mark.skipif(sys.platform != "win32", reason="the offline attribute is of Windows only")
def test_a_file_not_on_the_disk(tmp_path: Path) -> None:  # U76, U77, ruling 5
    files(tmp_path, {"top.py": "def f(): pass\n"})
    f = str(tmp_path / "top.py")
    real = os.stat
    for bits in (0x1000, 0x40000, 0x400000):
        def fake(p: Any, *a: Any, **k: Any) -> Any:
            st = real(p, *a, **k)
            if os.path.normcase(str(p)) != os.path.normcase(f):
                return st
            return mock.Mock(st_mode=st.st_mode, st_size=st.st_size, st_file_attributes=st.st_file_attributes | bits)
        with mock.patch("os.stat", fake):
            assert lsp.package_definition(f, ["f"], None) is None, hex(bits)
    subprocess.run(["attrib", "+O", f], check=True)
    try:
        assert lsp.package_definition(f, ["f"], None) is None
    finally:
        subprocess.run(["attrib", "-O", f], check=True)
    assert lsp.package_definition(f, ["f"], None) == (f, 0, 4, 5)


def test_a_deep_file_in_a_fresh_process(tmp_path: Path) -> None:  # U91, U92, ruling 6
    deep = tmp_path / "deep.py"
    deep.write_bytes(_padded("def f(): pass\nx = " + "a+" * 130_000 + "a\n", LIMIT).encode())
    assert os.path.getsize(deep) == LIMIT
    plain = tmp_path / "plain.py"
    plain.write_bytes(b"def f(): pass\n")
    wide = tmp_path / "wide.py"  # U91: every system parses it; a walk that recurses fails at the limit 1000
    wide.write_bytes(("x = " + "a+" * 2999 + "a\ndef f(): pass\n").encode())
    for limit in (1000, 16384):
        code = (f"import sys; sys.setrecursionlimit({limit}); from bogolang import lsp; "
                "a, b, c = (lsp.package_definition(f, ['f'], None) for f in sys.argv[1:]); "
                "print(a is None or a[1:] == (0, 4, 5), b[1:] if b else b, c[1:] if c else c)")
        r = subprocess.run([sys.executable, "-c", code, str(deep), str(plain), str(wide)], capture_output=True, text=True,
                           env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        assert r.returncode == 0 and r.stdout.split() == ["True", "(0,", "4,", "5)", "(1,", "4,", "5)"], (r.stdout, r.stderr)


# ---------------------------------------------------------------- stdlib_folder (P16)


def test_stdlib_folder(tmp_path: Path) -> None:
    assert lsp.stdlib_folder(sys.executable) == sysconfig.get_path("stdlib")  # U54
    e, v = tmp_path / "E", tmp_path / "V"
    files(tmp_path, {"E/Lib/os.py": "", "V/Scripts/python.exe": "", "E/python.exe": ""})
    cfg = v / "pyvenv.cfg"
    cfg.write_bytes(f"home = {e}\nversion = 3.13.1\n".encode())
    assert _norm(lsp.stdlib_folder(str(v / "Scripts/python.exe")) or "") == _norm(e / "Lib")  # U55
    assert lsp.stdlib_folder(str(e / "python.exe")) is None  # U58: no pyvenv.cfg
    cfg.write_bytes(f"home = {e}\n".encode())
    assert lsp.stdlib_folder(str(v / "Scripts/python.exe")) is None  # U82: no version
    cfg.write_bytes(b"version = 3.13.1\n")
    assert lsp.stdlib_folder(str(v / "Scripts/python.exe")) is None  # U58, ruling 4: no home
    cfg.write_bytes(f"home = {e}\nversion = 3.13.1\n".encode())
    (e / "Lib/os.py").unlink()
    assert lsp.stdlib_folder(str(v / "Scripts/python.exe")) is None  # U57


def test_stdlib_folder_of_the_linux_layout(tmp_path: Path) -> None:  # U56, on any system
    e2, v2 = tmp_path / "E2", tmp_path / "V2"
    files(tmp_path, {"E2/lib/python3.13/os.py": "", "V2/bin/python": ""})
    (v2 / "pyvenv.cfg").write_bytes(f"home = {e2 / 'bin'}\nversion_info = 3.13.1.final.0\n".encode())
    assert _norm(lsp.stdlib_folder(str(v2 / "bin/python")) or "") == _norm(e2 / "lib/python3.13")


def test_stdlib_folder_never_walks_through_dot_dot(tmp_path: Path) -> None:  # U56 as Linux sees it, on any system
    # Linux walks `HOME/../lib` on the disk and fails when HOME is missing; Windows shortens it first.
    # The fake refuses every path that still holds `..`, as Linux does here (the fault of 2026-12-08).
    e2, v2 = tmp_path / "E2", tmp_path / "V2"
    files(tmp_path, {"E2/lib/python3.13/os.py": "", "V2/bin/python": ""})
    (v2 / "pyvenv.cfg").write_bytes(f"home = {e2 / 'bin'}\nversion_info = 3.13.1.final.0\n".encode())
    real = os.path.isfile
    with mock.patch("os.path.isfile", lambda p: ".." not in Path(p).parts and real(p)):
        assert _norm(lsp.stdlib_folder(str(v2 / "bin/python")) or "") == _norm(e2 / "lib/python3.13")


# ---------------------------------------------------------------- _package_place (P6, P3a)


def test_one_holder_only(tmp_path: Path) -> None:
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    files(tmp_path, {"a/top.py": "def f(): pass\n", "b/top/__init__.py": "def f(): pass\n", "c/top.py": "def f(): pass\n",
                     "a/math.py": "def sqrt(x): pass\n"})
    f = str(a / "top.py")
    assert lsp._package_place(["top", "f", f, None, None], [str(a), str(b)]) is None  # U85
    assert lsp._package_place(["top", "f", f, None, None], [str(a)]) == (f, 0, 4, 5)
    # one folder named twice, in another spelling too, is one holder: the type checker names the
    # site-packages of an environment twice (T56)
    twice = [str(a), str(b / ".." / "a"), str(a) + os.sep]
    assert lsp._package_place(["top", "f", f, None, None], twice) == (f, 0, 4, 5)
    assert lsp._package_place(["top", "f", None, "def", None], twice) == (f, 0, 4, 5)
    assert lsp._package_place(["math", "sqrt", str(a / "math.py"), None, None], [str(a)]) is None  # U86
    assert lsp._package_place(["top", "f", str(c / "top.py"), None, None], [str(a)]) is None  # U87
    assert lsp._package_place(["top", "f", f, None, None], []) is None  # U89


def test_the_kinds_of_a_place(tmp_path: Path) -> None:
    files(tmp_path, {"top/__init__.py": "class C:\n    def m(self): pass\n", "duo.py": "def w() -> int:\n    return 1\n",
                     "duo.pyi": "def w() -> int: ...\n"})
    t = str(tmp_path)
    assert lsp._package_place(["top", "C.m", "x.pyi", "any", None], [t]) is None  # U88
    assert _norm((lsp._package_place(["top", "C", "x.pyi", "any", None], [t]) or ("",))[0]) == _norm(tmp_path / "top/__init__.py")
    assert lsp._package_place(["top", "C", "x.pyi", "any", None], [t])[1:] == (0, 6, 7)  # type: ignore[index]
    got = lsp._package_place(["duo", "w", None, "def", None], [t])  # U90
    assert got is not None and _norm(got[0]) == _norm(tmp_path / "duo.py") and got[1:] == (0, 4, 5)
    assert lsp._package_place(["duo", "w", None, "class", None], [t]) is None
    assert lsp._package_place(["top", "C.m", None, "def", "top.D"], [t]) is None  # the receiver's own class only
    got = lsp._package_place(["top", "C.m", None, "def", "top.C"], [t])
    assert got is not None and got[1:] == (1, 8, 9)
    assert lsp._package_place(["top", "C", None, None, None], [t]) is None  # no kind, no file: nowhere


def test_the_compiled_folder_of_the_standard_library(tmp_path: Path) -> None:  # U96
    files(tmp_path, {"E/Lib/os.py": "", "E/DLLs/zzmod.pyd": "", "E2/lib/python3.13/os.py": "",
                     "E2/lib/python3.13/lib-dynload/zzmod.cpython-313-x86_64-linux-gnu.so": "",
                     "F2/zzmod.py": "def f(): pass\n"})
    f = str(tmp_path / "F2/zzmod.py")
    value = ["zzmod", "f", f, None, None]
    layouts = ([str(tmp_path / "E/Lib"), str(tmp_path / "F2")], [str(tmp_path / "E2/lib/python3.13"), str(tmp_path / "F2")])
    for folders in layouts:
        assert lsp._package_place(value, folders) is None
    (tmp_path / "E/DLLs/zzmod.pyd").unlink()
    (tmp_path / "E2/lib/python3.13/lib-dynload/zzmod.cpython-313-x86_64-linux-gnu.so").unlink()
    for folders in layouts:
        assert lsp._package_place(value, folders) == (f, 0, 4, 5)


def test_nothing_raised(tmp_path: Path) -> None:
    for bad in ([None, None, None, None, None], ["top"], [1, 2, 3, 4, 5], "x"):
        assert lsp._package_place(bad, [str(tmp_path)]) is None  # type: ignore[arg-type]
    assert lsp.package_definition(str(tmp_path / "x.py"), ["f"], None) is None
    assert lsp.stdlib_folder("") is None or isinstance(lsp.stdlib_folder(""), str)
    files(tmp_path, {"top.py": "def f(): pass\n"})
    f = str(tmp_path / "top.py")
    assert lsp._package_place(["top", "f", f, None, None, "top"], [str(tmp_path)]) is None  # six values
    assert lsp._package_place(["top", "f", f, None, None, "top", "f", "x"], [str(tmp_path)]) is None  # eight


# ---------------------------------------------------------------- the amendment: chains (L-D28), the finder (L-D30), holders (L-D36)


def _value(module: str, rest: str, named: str, first: str, file: str | None, kind: str = "def") -> list[str | None]:
    return [module, rest, file, kind, None, named, first]


def test_a_chain_of_re_exports(tmp_path: Path) -> None:  # L-D28
    t = [str(tmp_path)]
    files(tmp_path, {
        "pa/__init__.py": "from .sub import f\n", "pa/sub/__init__.py": "from ..impl import g as f\n",
        "pa/impl.py": "def g(): pass\n",
        "pb/__init__.py": "from .impl import f\nfrom .other import *\n", "pb/impl.py": "def f(): pass\n", "pb/other.py": "",
        "pc/__init__.py": "import sys\nif sys:\n    from .impl import f\n", "pc/impl.py": "def f(): pass\n",
        "pd/__init__.py": "from .impl import f\ndef h():\n    global f\n", "pd/impl.py": "def f(): pass\n",
        "pe/__init__.py": "from . import impl\nf = impl.f\n", "pe/impl.py": "def f(): pass\n",
        "pf/__init__.py": "from .impl import *\n", "pf/impl.py": "def f(): pass\n",
        "pg/__init__.py": "from .impl import f\nfrom .impl import f\n", "pg/impl.py": "def f(): pass\n",
        "ph/__init__.py": "import ph.impl as f\n", "ph/impl.py": "def f(): pass\n",
    })
    impl = str(tmp_path / "pa" / "impl.py")
    assert lsp._package_place(_value("pa.impl", "g", "pa", "f", impl), t) == (impl, 0, 4, 5)  # two steps, one relative
    got = lsp._package_place(_value("pa.impl", "g", "pa", "f", None), t)  # through point 3
    assert got is not None and _norm(got[0]) == _norm(impl)
    for p in ("pb", "pc", "pd", "pe", "pf", "pg", "ph"):  # star after, conditional, global, assignment, star, twice, import
        assert lsp._package_place(_value(p + ".impl", "f", p, "f", str(tmp_path / p / "impl.py")), t) is None, p
    pb = str(tmp_path / "pb" / "impl.py")
    assert lsp._package_place(_value("pb.impl", "f", "pb.impl", "f", pb), t) == (pb, 0, 4, 5)  # named is the module
    assert lsp._package_place(["pb.impl", "f", pb, "def", None], t) == (pb, 0, 4, 5)  # five values: no named module
    assert lsp._package_place(_value("pa.impl", "g", "nowhere", "f", impl), t) is None  # a module not found


def test_a_chain_of_eight_steps_at_most(tmp_path: Path) -> None:  # L-D28
    spec: dict[str, str | bytes] = {f"c{k}/__init__.py": f"from c{k + 1} import f\n" for k in range(9)}
    spec["c9/__init__.py"] = "def f(): pass\n"
    files(tmp_path, spec)
    f9 = str(tmp_path / "c9" / "__init__.py")
    assert lsp._package_place(_value("c9", "f", "c1", "f", f9), [str(tmp_path)]) == (f9, 0, 4, 5)  # 8 steps
    assert lsp._package_place(_value("c9", "f", "c0", "f", f9), [str(tmp_path)]) is None  # 9 steps


def test_python_s_finder_must_agree(tmp_path: Path) -> None:  # L-D30
    files(tmp_path, {"a/top.py": "def f(): pass\n", "a/top/__init__.pyc": b"\x00",
                     "b/top.py": "def f(): pass\n", "b/top/__init__.py": "",
                     "c/top.py": "def f(): pass\n", "c/top/x.txt": ""})
    for d in ("a", "b"):  # a package folder beside the module: Python imports the folder
        f = str(tmp_path / d / "top.py")
        assert lsp._package_place(["top", "f", f, None, None, "top", "f"], [str(tmp_path / d)]) is None, d
        assert lsp._package_place(["top", "f", None, "def", None, "top", "f"], [str(tmp_path / d)]) is None, d
    f = str(tmp_path / "c" / "top.py")  # a plain folder beside it: Python imports the module
    assert lsp._package_place(["top", "f", f, None, None, "top", "f"], [str(tmp_path / "c")]) == (f, 0, 4, 5)


def test_regular_holders_first(tmp_path: Path) -> None:  # L-D36, R16
    files(tmp_path, {"a/top/x.txt": "", "b/top.py": "def f(): pass\n", "c/top/__init__.pyc": b"\x00", "d/top.pyc": b"\x00",
                     "e/top/y.txt": "", "f/top/__init__.py": "",
                     "E/Lib/os.py": "", "E/Scripts/x.txt": "", "R/lib.py": "", "R/scripts/__init__.py": ""})

    def h(top: str, *ds: str) -> str:
        return _norm(lsp._holder(top, [str(tmp_path / d) for d in ds]) or "-")

    assert h("top", "a", "b") == _norm(tmp_path / "b")  # a bare folder does not count beside a regular one
    assert h("top", "b", "a") == _norm(tmp_path / "b")
    assert h("top", "b", "c") == "-"  # an __init__.pyc makes a regular package
    assert h("top", "b", "d") == "-"  # R16: a sourceless .pyc counts
    assert h("top", "a", "e") == "-"  # two bare folders
    assert h("top", "a") == _norm(tmp_path / "a")  # one bare folder
    assert h("top", "e", "f") == _norm(tmp_path / "f")
    # an engine's own folders (Lib, Scripts) no longer hide a module of the project of that name
    assert h("lib", "R", "E/Lib", "E") == _norm(tmp_path / "R")
    assert h("scripts", "R", "E/Lib", "E") == _norm(tmp_path / "R")


def test_the_longest_module_of_a_full_name() -> None:  # R11b
    from mypy.nodes import Var

    v = Var("s")
    v._fullname = "pk.sub.s"
    got = typemap._full(v, {"pk": "a.py", "pk.sub": "b.py"}, None)
    assert got is not None and got[:3] == ("pk.sub", "s", "b.py")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="a FIFO is a file of Linux")
def test_a_fifo_goes_nowhere(tmp_path: Path) -> None:  # PF47b: never opened, so never waits
    os.mkfifo(tmp_path / "top.py")  # type: ignore[attr-defined,unused-ignore]
    code = "import sys\nfrom bogolang import lsp\nprint(lsp.package_definition(sys.argv[1], ['f'], None))\n"
    r = subprocess.run([sys.executable, "-c", code, str(tmp_path / "top.py")], capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "None", r.stderr


# ---------------------------------------------------------------- the second code review (L-D37 to L-D40; A7 to A10, H2, H3)


def test_the_named_module_of_a_program() -> None:  # A7, A8, A9
    from mypy.nodes import ImportAll, ImportBase, ImportFrom, MypyFile, SymbolTable

    def named(*imports: ImportBase, name: str = "f") -> tuple[str, str] | None:
        tree = MypyFile([], list(imports))
        tree.names = SymbolTable()  # the type checker fills it during its analysis
        return typemap._named(tree, [name], typemap._imports(tree))

    assert named(ImportFrom("zqt", 0, [("f", None)])) == ("zqt", "f")
    assert named(ImportFrom("zqt", 0, [("f", "g")]), name="g") == ("zqt", "f")
    assert named(ImportFrom("zqt", 0, [("f", None)]), ImportAll("other", 0)) is None  # A7: a star import too
    assert named(ImportFrom("helper", 1, [("f", None)])) is None  # A8: relative (allowed in a project only)
    assert named(ImportFrom("a", 0, [("f", None)]), ImportFrom("b", 0, [("f", None)])) is None  # A9: twice
    assert named() is None  # no import at all: a built-in name


def test_the_name_looked_up_is_the_node_s_own(tmp_path: Path) -> None:  # L-D37, N03
    files(tmp_path, {"m.py": "def f() -> int:\n    return 1\n\n\nfrom m import f as g\n\n\ndef g() -> int:\n    return 2\n",
                     "pz/__init__.py": "from .impl import g as f\n", "pz/impl.py": "def g(): pass\n\n\ndef f(): pass\n"})
    t, m = [str(tmp_path)], str(tmp_path / "m.py")
    assert lsp._package_place(["m", "f", m, "def", None, "m", "g"], t) is None  # the program named g, the node is f
    assert lsp._package_place(["m", "f", m, "def", None, "m", "f"], t) == (m, 0, 4, 5)
    impl = str(tmp_path / "pz" / "impl.py")
    assert lsp._package_place(["pz.impl", "f", impl, "def", None, "pz", "f"], t) is None  # the chain ends at g
    assert lsp._package_place(["pz.impl", "g", impl, "def", None, "pz", "f"], t) == (impl, 0, 4, 5)


def test_a_step_of_a_chain_in_two_folders(tmp_path: Path) -> None:  # A10
    files(tmp_path, {"a/pa/__init__.py": "from pa.impl import f\n", "a/pa/impl.py": "def f(): pass\n",
                     "b/pa/__init__.py": ""})
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    assert lsp._chain("pa", "f", "pa.impl", [a]) == "f"
    assert lsp._chain("pa", "f", "pa.impl", [a, b]) is None


def test_a_folder_with_a_stub_only(tmp_path: Path) -> None:  # L-D39, H2, N34
    files(tmp_path, {"a/top.py": "def f(): pass\n", "b/top.pyi": "def f() -> None: ...\n",
                     "c/top/__init__.pyi": "", "d/top/__init__.pyi": "", "d/top/__init__.py": "",
                     "e/zzns/sub.py": "def f(): pass\n", "f/zzns/__init__.pyi": "", "f/zzns/sub.py": "def f(): pass\n"})

    def h(top: str, *ds: str) -> str:
        return _norm(lsp._holder(top, [str(tmp_path / d) for d in ds]) or "-")

    assert h("top", "a", "b") == "-"  # H2: two holders
    assert h("top", "b") == "-" and h("top", "c") == "-"  # a stub only is never the holder
    assert h("top", "d") == _norm(tmp_path / "d")  # an __init__.py beside the stub: regular
    assert h("zzns", "e", "f") == "-"  # N34: a bare folder, then a folder with __init__.pyi only
    sub = str(tmp_path / "f" / "zzns" / "sub.py")
    assert lsp._package_place(["zzns.sub", "f", sub, "def", None, "zzns.sub", "f"],
                              [str(tmp_path / "e"), str(tmp_path / "f")]) is None


def test_a_folder_that_cannot_be_listed(tmp_path: Path) -> None:  # H3
    files(tmp_path, {"a/top/x.py": "", "b/top.py": "def f(): pass\n"})
    real = os.listdir

    def listdir(p: Any = ".") -> list[str]:
        if _norm(p) == _norm(tmp_path / "a" / "top"):
            raise PermissionError(p)
        return real(p)

    with mock.patch("os.listdir", listdir):
        assert lsp._holder("top", [str(tmp_path / "a"), str(tmp_path / "b")]) is None
    assert _norm(lsp._holder("top", [str(tmp_path / "a"), str(tmp_path / "b")]) or "") == _norm(tmp_path / "b")


def test_a_file_in_the_folder_list(tmp_path: Path) -> None:  # L-D40, N35
    import zipfile

    files(tmp_path, {"b/top.py": "def f(): pass\n"})
    z = tmp_path / "z.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("top/__init__.py", "def f(): pass\n")
    b = str(tmp_path / "b")
    f = str(tmp_path / "b" / "top.py")
    assert lsp._holder("top", [str(z), b]) is None  # before the holder
    assert lsp._holder("top", [b, str(z)]) is None  # after it too: the order of the list is not Python's
    assert lsp._package_place(["top", "f", f, "def", None, "top", "f"], [str(z), b]) is None
    assert _norm(lsp._holder("top", [str(tmp_path / "gone.zip"), b]) or "") == _norm(b)  # a missing entry: nothing
