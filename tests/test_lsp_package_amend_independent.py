"""Independent tests of the amendments L-D28 to L-D40 of DESIGN.md 90.59 (step 6b), and of the cases
two reviews found without a test (R11b, R12, R18, PF47b; A7, A9, F2).

Written from the rulings as the orchestrator gave them and from the contract alone, before reading the
code. Each case: an exact place or null. Where it is cheap, the place is proved first by what Python
really runs: the fixture package is imported in a child process (`python -I`, so nothing of the test
run leaks in) and the file and line of the object are compared with the expected place.

One server answers the server cases. Its PYTHONPATH holds the made-up packages first, then the
ABSOLUTE folder of the Bogolang under test. Made-up names clash with nothing: each was checked against
`sys.stdlib_module_names` and the packages the test Python finds. Every fixture file is written as
bytes. Nothing here contacts anything but this machine; no program is run.
"""
from __future__ import annotations

import json
import os
import py_compile
import subprocess
import sys
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

import bogolang
import test_lsp_annotations_independent as ax  # not edited
import test_lsp_features_independent as fx  # not edited
import test_lsp_package_independent as px  # not edited

WT = Path(bogolang.__file__).resolve().parent.parent  # the absolute folder of the Bogolang under test
E = px.E
LINUX_ONLY = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="[Linux] a FIFO is made with os.mkfifo")

Place = tuple[int, int, int]

# =============================================================================================
# What Python runs: a child process, isolated
# =============================================================================================

RUNS = """
import importlib, inspect, json, sys
sys.path[:0] = json.loads(sys.argv[1])
m = importlib.import_module(sys.argv[2])
v = eval(sys.argv[3], {"m": m})
if sys.argv[4] == "where":
    print(json.dumps([inspect.getsourcefile(v), inspect.getsourcelines(v)[1] - 1]))
elif sys.argv[4] == "file":
    print(json.dumps(m.__file__))
else:
    print(json.dumps(v))
"""


def runs(paths: list[Path], module: str, expr: str, mode: str, cwd: Path | None = None) -> Any:
    r = subprocess.run([sys.executable, "-I", "-c", RUNS, json.dumps([str(p) for p in paths]), module, expr, mode],
                       capture_output=True, timeout=120, cwd=cwd or paths[0])
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[-2000:]
    return json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])


def runs_at(paths: list[Path], module: str, expr: str, file: Path, line: int) -> None:
    got = runs(paths, module, expr, "where")
    assert px.norm(got[0]) == px.norm(file) and got[1] == line, (got, file, line)


def compiled(target: Path, source: str, work: Path) -> None:
    """A real .pyc at TARGET, compiled from SOURCE (any bytes would do for the rule; a real one lets
    the child process show that Python takes it)."""
    src = work / ("src_" + target.parent.name + ".py")
    px.put(src, source)
    target.parent.mkdir(parents=True, exist_ok=True)
    py_compile.compile(str(src), cfile=str(target), doraise=True)
    src.unlink()


# =============================================================================================
# The fixture
# =============================================================================================

F1 = "def f() -> int:\n    return 1\n"
F2 = "def f() -> int:\n    return 2\n"
TYPED = "py.typed"
# L-D37: g is bound by an import of f, then by a later def g (line 7), which Python runs
ZZC_M = ("def f() -> int:\n    return 1\n\n\nfrom zzc.m import f as g\n\n\ndef g() -> int:\n    return 2\n\n\n"
         "__all__ = ['f', 'g']\n")
# L-D38: a metaclass that interferes (C: __getattribute__; C2: a property), and a control (C3)
ZZW = ("from collections.abc import Callable\n\n\n"
       "class Meta(type):\n    def __getattribute__(cls, n: str) -> object:\n        if n == \"make\":\n"
       "            return lambda: 2\n        return super().__getattribute__(n)\n\n\n"
       "class C(metaclass=Meta):\n    @staticmethod\n    def make() -> int:\n        return 1\n\n\n"
       "class Meta2(type):\n    @property\n    def make(cls) -> Callable[[], int]:\n        return lambda: 3\n\n\n"
       "class C2(metaclass=Meta2):\n    @staticmethod\n    def make() -> int:\n        return 1\n\n\n"
       "class C3:\n    @staticmethod\n    def make() -> int:\n        return 1\n")
# F2 of the review: a base class binds __getattribute__, the subclass defines m
ZZF = ("class B:\n    def __getattribute__(self, n: str) -> object:\n        if n == \"m\":\n"
       "            return lambda: 2\n        return object.__getattribute__(self, n)\n\n\n"
       "class C(B):\n    def m(self) -> int:\n        return 1\n")

PKGS: dict[str, str] = {
    # L-D28 (a) to (h): re-exports
    "rx_a/__init__.py": "from .impl import f as f\n",
    "rx_a/impl.py": F1,
    "rx_b/__init__.py": "from .impl import f as f\n\n\ndef f() -> int:\n    return 2\n",
    "rx_b/impl.py": F1,
    "rx_c/__init__.py": "from .impl import f as f\nfrom .other import *\n",
    "rx_c/impl.py": F1,
    "rx_c/other.py": "def f() -> int:\n    return 3\n",
    "rx_d/__init__.py": "from .impl import f as f\n\n\ndef _wrap(x):\n    return x\n\n\nf = _wrap(f)\n",
    "rx_d/impl.py": F1,
    "rx_e/__init__.py": "from ._core import *\n\n\ndef g() -> int:\n    return 1\n",
    "rx_e/_core.py": "def g() -> int:\n    return 2\n",
    "rx_f/__init__.py": "from .impl import f as f\n\nFLAG = False\nif FLAG:\n    from .impl2 import f as f\n",
    "rx_f/impl.py": F1,
    "rx_f/impl2.py": "def f() -> int:\n    return 5\n",
    "rx_g/__init__.py": "from .a import f as f\n",
    "rx_g/a.py": "from .b import f as f\n",
    "rx_g/b.py": F1,
    "rx_h/__init__.py": "from .a import f as f\n",
    "rx_h/a.py": "from .b import f as f\n\n\ndef f() -> int:\n    return 4\n",
    "rx_h/b.py": F1,
    # L-D29: a base the type checker sees as Any
    "untyped_ub/__init__.py": "class UB:\n    def opened(self):\n        return 2\n",
    "mro_pkg/__init__.py": "from untyped_ub import UB\n\n\nclass Base:\n    def opened(self) -> int:\n        return 1\n\n\n"
                           "class Sub(UB, Base):\n    pass\n\n\nclass Sub2(Base):\n    pass\n",
    # L-D30 inside a typed package (zd/m/__init__.pyc is made by `compiled`)
    "zd/__init__.py": "",
    "zd/m.py": F1,
    "ze/__init__.py": "",
    "ze/m.py": F1,
    # L-D31
    "ln_a/__init__.py": "f: int = 1; from .star import *\n",
    "ln_a/star.py": "f: int = 2\n",
    "ln_b/__init__.py": "from .star import *; f: int = 1\n",
    "ln_b/star.py": "f: int = 2\n",
    "ln_c/__init__.py": "from .star import *; f: int = 1\n",
    "ln_c/star.py": "g: int = 2\n",
    # L-D32: the def is written with a fullwidth f (U+FF46); Python reads the name as f (NFKC)
    "uw_a/__init__.py": "def \uff46() -> int: f = 1; return f\n",
    "uw_c/__init__.py": "def f() -> int: f = 1; return f\n",
    # L-D33
    "ga_pkg/__init__.py": "class Base:\n    def m(self) -> int:\n        return 1\n\n\nclass Sub(Base):\n"
                          "    def __getattribute__(self, n: str) -> object:\n        return lambda: 2\n\n\n"
                          "class Sub2(Base):\n    pass\n",
    # R11b
    "pk/__init__.py": "",
    "pk/sub.py": "def s() -> int:\n    return 1\n",
    # L-D37, L-D38, F2
    "zzc/__init__.py": "",
    "zzc/m.py": ZZC_M,
    "zzw/__init__.py": ZZW,
    "zzf/__init__.py": ZZF,
    # A7 and A9: two packages that both define f
    "zqs/__init__.py": F1,
    "zqt/__init__.py": F2,
    "zzt/__init__.py": F1,
    "zzs/__init__.py": F2,
}
UNTYPED = {"untyped_ub"}

TOOLS = "edition 2027\n\n\nclass Tool:\n    v: int = 0\n"  # L-D36: a .bogo module named like a bare folder

AMEND_LINES = [
    "edition 2027",
    "import json",
    "import ga_pkg",
    "import ln_a",
    "import ln_b",
    "import ln_c",
    "import mro_pkg",
    "import pk.sub",
    "import rx_a",
    "import rx_b",
    "import rx_c",
    "import rx_d",
    "import rx_e",
    "import rx_f",
    "import rx_g",
    "import rx_h",
    "import uw_a",
    "import uw_c",
    "import zc",
    "import zd.m",
    "import ze.m",
    "import zg",
    "import zzc.m",
    "import zzf",
    "import zzw",
    "from tools import Tool",
    "",
    "",
    "class Amend:",
    "    @staticmethod",
    "    def main(args: list[str]) -> None:",
    "        a: int = rx_a.f()",
    "        b: int = rx_b.f()",
    "        c: int = rx_c.f()",
    "        d: int = rx_d.f()",
    "        e: int = rx_e.g()",
    "        g6: int = rx_f.f()",
    "        g7: int = rx_g.f()",
    "        g8: int = rx_h.f()",
    "        j: type[json.JSONDecodeError] = json.JSONDecodeError",
    "        o1: int = mro_pkg.Sub().opened()",
    "        o2: int = mro_pkg.Sub2().opened()",
    "        z1: int = zc.f()",
    "        z2: int = zd.m.f()",
    "        z3: int = ze.m.f()",
    "        z4: int = zg.f()",
    "        l1: int = ln_a.f",
    "        l2: int = ln_b.f",
    "        l3: int = ln_c.f",
    "        w1: int = uw_a.f()",
    "        w3: int = uw_c.f()",
    "        x1: int = ga_pkg.Sub().m()",
    "        x2: int = ga_pkg.Sub2().m()",
    "        n: int = pk.sub.s()",
    "        t: Tool = Tool()",
    "        k1: int = zzc.m.g()",
    "        k2: int = zzc.m.f()",
    "        k3: int = zzw.C.make()",
    "        k4: int = zzw.C2.make()",
    "        k5: int = zzw.C3.make()",
    "        k6: int = zzf.C().m()",
    "        print(a, b, c, d, e, g6, g7, g8, j, o1, o2, z1, z2, z3, z4, l1, l2, l3, w1, w3, x1, x2, n, t)",
    "        print(k1, k2, k3, k4, k5, k6)",
]
AMEND = "\n".join(AMEND_LINES) + "\n"


def ri(name: str, pkg: str) -> str:
    """L-D28 (i): the program writes `from Z import f`, then uses `f`."""
    return (f"edition 2027\nfrom {pkg} import f\n\n\nclass {name}:\n    @staticmethod\n"
            "    def main(args: list[str]) -> None:\n        n: int = f()\n        print(n)\n")


RI1, RI2 = ri("Ri1", "rx_a"), ri("Ri2", "rx_b")
# A7: f comes by a star import and by a named import (line 9 uses it)
RA7 = ("edition 2027\nfrom zqs import *\nfrom zqt import f\n\n\nclass Ra7:\n    @staticmethod\n"
       "    def main(args: list[str]) -> None:\n        n: int = f()\n        print(n)\n")
# A9: each method imports its own f (lines 8 and 14 use them); the language reference counts an import
# among what binds a name in a function (10.8), and the fixture asserts the file is clean
RA9 = ("edition 2027\n\n\nclass Ra9:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
       "        from zzt import f\n        n: int = f()\n        print(n, Ra9.other())\n\n"
       "    @staticmethod\n    def other() -> int:\n        from zzs import f\n        return f()\n")


def line_of(start: str) -> int:
    """The line (from 1) of AMEND that starts, after its spaces, with START."""
    found = [i + 1 for i, s in enumerate(AMEND_LINES) if s.strip().startswith(start)]
    assert len(found) == 1, start
    return found[0]


@dataclass
class Setup:
    c: fx.Client
    root: Path
    pkgs: Path
    amend: Path


def make_amend(base: Path) -> tuple[Path, Path]:
    root, pkgs, work = base / "root", base / "pkgs", base / "work"
    work.mkdir(parents=True)
    for name, text in PKGS.items():
        px.put(pkgs / name, text)
    for top in {n.split("/")[0] for n in PKGS} - UNTYPED:
        px.put(pkgs / top / TYPED, "")
    compiled(pkgs / "zd" / "m" / "__init__.pyc", "def f() -> int:\n    return 9\n", work)
    px.put(root / "zc.py", F1)
    compiled(root / "zc" / "__init__.pyc", "def f() -> int:\n    return 9\n", work)
    px.put(root / "zg.py", F1)
    px.put(root / "tools.bogo", TOOLS)
    px.put(root / "Amend.bogo", AMEND)
    px.put(root / "Ri1.bogo", RI1)
    px.put(root / "Ri2.bogo", RI2)
    px.put(root / "Ra7.bogo", RA7)
    px.put(root / "Ra9.bogo", RA9)
    return root, pkgs


@pytest.fixture(scope="module")
def srv(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Setup]:
    root, pkgs = make_amend(tmp_path_factory.mktemp("amend"))
    saved = dict(os.environ)
    os.environ["PYTHONPATH"] = str(pkgs) + os.pathsep + str(WT)  # absolute: the server under test
    try:
        c = fx.Client(root)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    try:
        c.initialize(fx.SLOW, fx.MARKDOWN)
        files = {"tools.bogo": TOOLS, "Amend.bogo": AMEND, "Ri1.bogo": RI1, "Ri2.bogo": RI2, "Ra7.bogo": RA7,
                 "Ra9.bogo": RA9}
        for name, text in files.items():
            c.open(root / name, text, 1)
        for name in files:
            assert c.published(root / name, 1) == [], f"{name} should be clean"
        c.status()
        yield Setup(c, root, pkgs, root / "Amend.bogo")
    finally:
        c.kill()


def ask(s: Setup, start: str, word: str, rank: int = 1) -> Any:
    return px.define_at(s.c, s.amend, AMEND, line_of(start), word, rank)


# =============================================================================================
# L-D28: a name reached through a re-export
# =============================================================================================


def test_LD28a_a_plain_re_export(srv: Setup) -> None:
    impl = srv.pkgs / "rx_a" / "impl.py"
    runs_at([srv.pkgs], "rx_a", "m.f", impl, 0)
    px.at_place(ask(srv, "a: int", "f"), impl, (0, 4, 5))


@pytest.mark.parametrize(("case", "pkg", "start", "word", "proof"), [
    ("b-def-after", "rx_b", "b: int", "f", ("__init__.py", 3)),  # Python runs the def of __init__
    ("c-star-after", "rx_c", "c: int", "f", ("other.py", 0)),  # Python runs other.py's f
    ("d-rebound", "rx_d", "d: int", "f", None),
    ("f-re-import-in-if", "rx_f", "g6: int", "f", None),
    ("h-second-hop-defines", "rx_h", "g8: int", "f", ("a.py", 3)),  # Python runs a.py's def
], ids=lambda v: v if isinstance(v, str) and "-" in v else None)
def test_LD28_null(srv: Setup, case: str, pkg: str, start: str, word: str, proof: tuple[str, int] | None) -> None:
    if proof is not None:  # what runs is not impl.py: an answer there would be wrong
        runs_at([srv.pkgs], pkg, "m.f", srv.pkgs / pkg / proof[0], proof[1])
    assert ask(srv, start, word) is None


def test_LD28e_star_import_before_a_def(srv: Setup) -> None:
    init = srv.pkgs / "rx_e" / "__init__.py"
    runs_at([srv.pkgs], "rx_e", "m.g", init, 3)
    got = ask(srv, "e: int", "g")
    # the rule: never _core.py; __init__'s `def g` if the type checker's node is there, else null
    assert got is None or (fx.path_of(got["uri"]) == px.norm(init) and got["range"] == {
        "start": {"line": 3, "character": 4}, "end": {"line": 3, "character": 5}}), got


def test_LD28g_two_hops(srv: Setup) -> None:
    b = srv.pkgs / "rx_g" / "b.py"
    runs_at([srv.pkgs], "rx_g", "m.f", b, 0)
    px.at_place(ask(srv, "g7: int", "f"), b, (0, 4, 5))


def test_LD28i_from_import_then_a_use(srv: Setup) -> None:
    px.at_place(px.define_at(srv.c, srv.root / "Ri1.bogo", RI1, 8, "f"), srv.pkgs / "rx_a" / "impl.py", (0, 4, 5))
    assert px.define_at(srv.c, srv.root / "Ri2.bogo", RI2, 8, "f") is None


@E
def test_LD28j_json_decode_error(srv: Setup) -> None:
    path, want = px.stdlib_place("json/decoder.py", lambda s: s.startswith("class JSONDecodeError("), "JSONDecodeError")
    px.at_place(ask(srv, "j: type", "JSONDecodeError", 2), path, want)


# =============================================================================================
# L-D29, L-D30, L-D31, L-D32, L-D33 and R11b through the server
# =============================================================================================


def test_LD29_a_base_the_type_checker_sees_as_any(srv: Setup) -> None:
    init = srv.pkgs / "mro_pkg" / "__init__.py"
    assert runs([srv.pkgs], "mro_pkg", "m.Sub().opened()", "value") == 2  # Python runs UB.opened
    assert ask(srv, "o1: int", "opened") is None
    runs_at([srv.pkgs], "mro_pkg", "m.Sub2.opened", init, 4)
    px.at_place(ask(srv, "o2: int", "opened"), init, (4, 8, 14))


def test_LD30_a_folder_with_a_pyc_beside_the_py(srv: Setup) -> None:
    assert runs([srv.root], "zc", "0", "file").endswith("__init__.pyc")  # Python takes the folder
    assert runs([srv.pkgs], "zd.m", "0", "file").endswith("__init__.pyc")
    assert ask(srv, "z1: int", "f") is None
    assert ask(srv, "z2: int", "f") is None
    px.at_place(ask(srv, "z3: int", "f"), srv.pkgs / "ze" / "m.py", (0, 4, 5))  # control
    px.at_place(ask(srv, "z4: int", "f"), srv.root / "zg.py", (0, 4, 5))  # control


def test_LD31_a_star_import_on_the_same_line(srv: Setup) -> None:
    assert runs([srv.pkgs], "ln_a", "m.f", "value") == 2  # the star import, after f, wins
    assert ask(srv, "l1: int", "f") is None
    # ruling of the orchestrator on L-D31: in ln_b the star module also defines f, so f is bound twice
    # in the named module and L-D28 gives null (certain or nowhere)
    assert runs([srv.pkgs], "ln_b", "m.f", "value") == 1
    assert ask(srv, "l2: int", "f") is None
    assert runs([srv.pkgs], "ln_c", "m.f", "value") == 1  # control: the star module defines g only
    px.at_place(ask(srv, "l3: int", "f"), srv.pkgs / "ln_c" / "__init__.py", (0, 21, 22))


def test_LD32_a_name_written_in_other_letters(srv: Setup) -> None:
    assert runs([srv.pkgs], "uw_a", "m.f()", "value") == 1
    assert ask(srv, "w1: int", "f") is None
    px.at_place(ask(srv, "w3: int", "f"), srv.pkgs / "uw_c" / "__init__.py", (0, 4, 5))  # control


def test_LD33_getattribute_of_a_subclass(srv: Setup) -> None:
    init = srv.pkgs / "ga_pkg" / "__init__.py"
    assert runs([srv.pkgs], "ga_pkg", "m.Sub().m()", "value") == 2  # the hook, not Base.m
    assert ask(srv, "x1: int", "m") is None
    runs_at([srv.pkgs], "ga_pkg", "m.Sub2.m", init, 1)
    px.at_place(ask(srv, "x2: int", "m"), init, (1, 8, 9))  # control


def test_R11b_a_submodule(srv: Setup) -> None:
    sub = srv.pkgs / "pk" / "sub.py"
    runs_at([srv.pkgs], "pk.sub", "m.s", sub, 0)
    px.at_place(ask(srv, "n: int", "s"), sub, (0, 4, 5))


def test_LD36_a_bogo_module_named_like_a_bare_folder(srv: Setup) -> None:
    # `tools` is a plain folder (no __init__.py) at the root of the worktree, which stands on the
    # server's PYTHONPATH: a bare holder of the name. The .bogo module answers as in 0.2.0.
    assert (WT / "tools").is_dir() and not (WT / "tools" / "__init__.py").exists()
    px.at_place(ask(srv, "t: Tool", "Tool", 2), srv.root / "tools.bogo", (3, 6, 10))


def test_LD37_the_name_of_the_node_itself(srv: Setup) -> None:
    m = srv.pkgs / "zzc" / "m.py"
    runs_at([srv.pkgs], "zzc.m", "m.g", m, 7)  # Python runs the later def g, not f of line 0
    assert ask(srv, "k1: int", "g") is None
    runs_at([srv.pkgs], "zzc.m", "m.f", m, 0)
    px.at_place(ask(srv, "k2: int", "f"), m, (0, 4, 5))  # control


def test_LD38_a_metaclass_that_interferes(srv: Setup) -> None:
    # Python runs the metaclass's lambda (2) and the metaclass's property (3); only C3 runs its own make
    assert runs([srv.pkgs], "zzw", "[m.C.make(), m.C2.make(), m.C3.make()]", "value") == [2, 3, 1]
    assert ask(srv, "k3: int", "make") is None
    assert ask(srv, "k4: int", "make") is None
    c3 = ZZW.split("\n").index("class C3:") + 2  # the line of `def make` (inspect would give the decorator)
    px.at_place(ask(srv, "k5: int", "make"), srv.pkgs / "zzw" / "__init__.py", (c3, 8, 12))  # control


def test_F2_getattribute_of_a_base(srv: Setup) -> None:
    assert runs([srv.pkgs], "zzf", "m.C().m()", "value") == 2  # the base's hook, not C.m
    assert ask(srv, "k6: int", "m") is None


def test_A7_a_star_import_and_a_named_import(srv: Setup) -> None:
    assert px.define_at(srv.c, srv.root / "Ra7.bogo", RA7, 9, "f") is None


def test_A9_one_import_in_each_method(srv: Setup) -> None:
    assert px.define_at(srv.c, srv.root / "Ra9.bogo", RA9, 8, "f") is None
    assert px.define_at(srv.c, srv.root / "Ra9.bogo", RA9, 14, "f") is None


def test_no_failed_request(srv: Setup) -> None:
    srv.c.status()
    px.no_failed_line(srv.c)


# =============================================================================================
# Unit cases: package_definition (L-D32, L-D34, R12, R18, PF47b)
# =============================================================================================

PD: list[tuple[str, str, list[str], Place | None]] = [
    ("LD32-fullwidth-def", "def \uff46() -> int: f = 1; return f\n", ["f"], None),
    ("LD32-bold-class", "class \U0001D402: C = 1\n", ["C"], None),
    ("LD32-control", "def f() -> int: f = 1; return f\n", ["f"], (0, 4, 5)),
    ("LD34-overload-last", "from typing import overload\ndef f(x): return x\n@overload\ndef f(x: int) -> int: ...\n",
     ["f"], None),
    ("LD34-control", "from typing import overload\n@overload\ndef f(x: int) -> int: ...\ndef f(x): return x\n",
     ["f"], (3, 4, 5)),
    ("R12-setter-of-another-property", "class C:\n    q = property(lambda s: 1)\n    def p(self): return 1\n"
                                       "    @q.setter\n    def p(self, v): pass\n", ["C", "p"], None),
    ("R18-a-def-is-not-a-scope", "def C():\n    def m(): pass\n", ["C", "m"], None),
]


@pytest.mark.parametrize(("case", "text", "names", "want"), PD, ids=[x[0] for x in PD])
def test_package_definition(tmp_path: Path, case: str, text: str, names: list[str], want: Place | None) -> None:
    f = px.put(tmp_path / "top.py", text)
    assert px.pd(f, names, None) == (None if want is None else (str(f), *want))


def test_LD32_python_reads_the_names_as_ascii(tmp_path: Path) -> None:
    # the proof that the two texts above bind f and C (NFKC)
    px.put(tmp_path / "top.py", "def \uff46() -> int: f = 1; return f\nclass \U0001D402: C = 1\n")
    assert runs([tmp_path], "top", "[m.f(), m.C.C]", "value") == [1, 1]


@LINUX_ONLY
def test_PF47b_a_fifo_is_not_read(tmp_path: Path) -> None:
    f = tmp_path / "top.py"
    os.mkfifo(f)  # type: ignore[attr-defined]
    script = ("import json, sys\nfrom bogolang.lsp import package_definition\n"
              "print(json.dumps(package_definition(sys.argv[1], ['f'], None)))\n")
    env = dict(os.environ, PYTHONPATH=str(WT))
    r = subprocess.run([sys.executable, "-c", script, str(f)], capture_output=True, timeout=60, env=env)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.decode().strip().splitlines()[-1] == "null"


# =============================================================================================
# Unit cases: holders (L-D36), on _package_place
# =============================================================================================

DEF_F = "def f(): pass\n"


def test_LD36a_a_bare_folder_and_a_regular_module(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    (a / "top").mkdir(parents=True)
    f = px.put(b / "top.py", DEF_F)
    assert px.norm(runs([a, b], "top", "0", "file")) == px.norm(f)  # the regular module wins
    px.placed(px.pp(["top", "f", f, None, None], [a, b]), f, (0, 4, 5))


def test_LD36b_two_regular_holders(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    f = px.put(a / "top.py", DEF_F)
    px.put(b / "top" / "__init__.py", DEF_F)
    assert px.pp(["top", "f", f, None, None], [a, b]) is None


def test_LD36c_one_regular_and_two_bare(tmp_path: Path) -> None:
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    (a / "top").mkdir(parents=True)
    (b / "top").mkdir(parents=True)
    f = px.put(c / "top.py", DEF_F)
    assert px.norm(runs([a, b, c], "top", "0", "file")) == px.norm(f)
    px.placed(px.pp(["top", "f", f, None, None], [a, b, c]), f, (0, 4, 5))


def test_LD36d_bare_holders_only(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    mod = px.put(a / "top" / "mod.py", DEF_F)
    # reading: "as the contract's namespace rule" is read as: one folder holds the name, so the
    # file the type checker read is searched (P6 point 1)
    px.placed(px.pp(["top.mod", "f", mod, None, None], [a]), mod, (0, 4, 5))
    (b / "top").mkdir(parents=True)
    assert px.pp(["top.mod", "f", mod, None, None], [a, b]) is None


def test_LD36e_a_pyc_holder(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    px.put(a / "top.pyc", b"\x00 any bytes")
    f = px.put(b / "top.py", DEF_F)
    assert px.pp(["top", "f", f, None, None], [a, b]) is None


# =============================================================================================
# Unit cases: a holder by a stub only (L-D39), an entry that is not a folder (L-D40)
# =============================================================================================


def test_LD39a_a_stub_is_a_second_holder(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    f = px.put(a / "top.py", DEF_F)
    px.put(b / "top.pyi", DEF_F)
    assert px.norm(runs([a, b], "top", "0", "file")) == px.norm(f)
    assert px.pp(["top", "f", f, None, None], [a, b]) is None  # two holders


def test_LD39b_a_stub_folder_is_never_the_holder(tmp_path: Path) -> None:
    f1, f2 = tmp_path / "f1", tmp_path / "f2"
    run = px.put(f1 / "zzns" / "sub.py", DEF_F)  # a bare folder, first on the path
    px.put(f2 / "zzns" / "__init__.pyi", "")
    px.put(f2 / "zzns" / TYPED, "")
    read = px.put(f2 / "zzns" / "sub.py", DEF_F)  # what the type checker reads, by the stub
    assert px.norm(runs([f1, f2], "zzns.sub", "0", "file")) == px.norm(run)  # Python runs FOLDER1's file
    assert px.pp(["zzns.sub", "f", read, None, None], [f1, f2]) is None


def zipped(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A real zip holding zzzip/__init__.py, and a folder holding the same package."""
    z = tmp_path / "zz.zip"
    with zipfile.ZipFile(z, "w") as w:
        w.writestr("zzzip/__init__.py", DEF_F)
    folder = tmp_path / "folder"
    init = px.put(folder / "zzzip" / "__init__.py", DEF_F)
    return z, folder, init


def test_LD40a_a_zip_before_the_holder_blocks(tmp_path: Path) -> None:
    z, folder, init = zipped(tmp_path)
    got = runs([z, folder], "zzzip", "0", "file", cwd=tmp_path)
    assert px.norm(got).startswith(px.norm(z) + os.sep), got  # Python runs the zip's copy
    assert px.pp(["zzzip", "f", init, None, None], [z, folder]) is None


def test_LD40b_a_zip_after_the_holder(tmp_path: Path) -> None:
    z, folder, init = zipped(tmp_path)
    assert px.norm(runs([folder, z], "zzzip", "0", "file")) == px.norm(init)
    got = px.pp(["zzzip", "f", init, None, None], [folder, z])
    if got is not None:  # the builder may block wherever the zip stands; else only the folder's place
        px.placed(got, init, (0, 4, 5))


def test_LD40c_a_missing_entry_changes_nothing(tmp_path: Path) -> None:
    _, folder, init = zipped(tmp_path)
    missing = tmp_path / "missing"
    assert not missing.exists()
    px.placed(px.pp(["zzzip", "f", init, None, None], [missing, folder]), init, (0, 4, 5))
