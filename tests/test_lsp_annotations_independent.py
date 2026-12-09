"""Independent tests of step 6a of part 6 (DESIGN.md 90.59): a type after a colon in `bogo lsp`.

Written from the contract of part 6 alone (90.59: rules A1 to A10, decisions L-D1, L-D7, L-D8,
L-D18, L-D19, L-D20, and the server cases of step 6a), before the code of the step was read. The
cases carry their number (T1 to T20, T47 to T51, T54, T55, T58 to T65, T70 hover part, T71, T72).

The fixture is the common example of 90.59 section 3.0: three `.bogo` files in a folder ROOT,
`.py` and `.pyi` files beside them, and made-up packages in a folder PKGS that the server gets on
its `PYTHONPATH`. Every file is written as bytes with `\\n` line ends. One server answers every case
(the file must stay small in memory). Nothing here contacts anything but this machine; the
programs are checked, never run.

The cases of step 6b (the jump into a package) are not here. The fixture is a function that the
file of 6b may import (`make_tree`).
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

import test_lsp_features_independent as fx  # the client and the requests of part 3, not edited

PACKAGE_FILE_LIMIT = 262_144  # the value of 90.59 P14 point 5; the name of the code comes in 6b

# =============================================================================================
# The files of 90.59 section 3.0
# =============================================================================================

HOPS = """edition 2027


class Hop:
    gw: IP

    def __init__(self, gw: IP) -> None:
        self.gw = gw


class Dflt[T = Hop]:
    v: int = 0
"""

# Line N of the list is line N of the file (index 0 is a filler, never written).
LINKS_LINES = [
    "",
    "edition 2027",  # 1
    "import collections.abc",
    "import json",
    "import logging",
    "import math",  # 5
    "",
    "import big",
    "import comp",
    "import comp2",
    "import helper",  # 10
    "import plainpkg",
    "import sep",
    "import stubbed",
    "import twice",
    "import typedpkg",  # 15
    "from hops import Hop",
    "from hops import Hop as H",
    "",
    "",
    "class Link:",  # 20
    "    a: IP",
    "    hops: list[Hop]",
    "",
    "    def __init__(self, a: IP, hops: list[Hop]) -> None:",
    "        self.a = a",  # 25
    "        self.hops = hops",
    "",
    "    def first(self) -> Hop | None:",
    "        return self.hops[0] if self.hops else None",
    "",  # 30
    "",
    "class Nest:",
    "    class Hop:",
    '        name: str = ""',
    "",  # 35
    "    inner: Hop = Hop()",
    "",
    "",
    "class Links:",
    "    def keep(self, k: Link) -> Link:",  # 40
    "        return k",
    "",
    "    @staticmethod",
    "    def main(args: list[str]) -> None:",
    "        link: Link = Link(192.0.2.1, [Hop(198.51.100.1)])",  # 45
    '        many: dict[str, list[Link]] = {"core": [link]}',
    "        other: H = H(203.0.113.1)",
    '        s: str = "\u00e9"; again: Link = link',  # one letter outside ASCII (U+00E9)
    "        a1: int = typedpkg.f()",
    "        a2: int = typedpkg.LIMIT",  # 50
    "        s1: typedpkg.Sub = typedpkg.Sub()",
    "        s1.close()",
    "        s2: stubbed.Sub = stubbed.Sub()",
    "        s2.close()",
    "        b2: stubbed.Base = stubbed.Base()",  # 55
    "        b2.close()",
    "        g2: int = stubbed.g()",
    "        n2: int = stubbed.N",
    "        m2: type[stubbed.M] = stubbed.M",
    "        h2: Untyped = plainpkg.h()",  # 60
    "        k2: int = sep.k()",
    "        t2: int = twice.t()",
    "        c2: int = comp.c() + comp2.c()",
    "        z2: int = big.b()",
    "        u2: int = helper.u()",  # 65
    '        d: dict[str, int] = json.loads("{}")',
    "        lv: int = logging.INFO",
    '        fh: logging.FileHandler = logging.FileHandler("x.log", delay=True)',
    "        fh.close()",
    "        m: collections.abc.Mapping[str, int] = d",  # 70
    "        r: float = math.sqrt(2.0)",
    "        print(many, other, s, again, a1, a2, s1, s2, b2, g2, n2, m2, h2, k2, t2, c2, z2, u2, lv, m, r)",
]
LINKS = "\n".join(LINKS_LINES[1:]) + "\n"

MORE_LINES = [
    "",
    "edition 2027",  # 1
    "from typing import Callable, Optional, overload",
    "import broken",
    "import duo, solo",
    "import helper2",  # 5
    "import nest2",
    "import plainpkg",
    "import typed2",
    "from hops import Dflt, Hop",
    "class Ali:",  # 10
    "    type HHH = Hop",
    "",
    "",
    "class Box[T]:",
    "    item: T",  # 15
    "",
    "    def __init__(self, item: T) -> None:",
    "        self.item = item",
    "",
    "",  # 20
    "class More:",
    "    note: Hop",
    "",
    "    def __init__(self, note: Hop) -> None:",
    "        self.note = note",  # 25
    "",
    "    def walk(self, flag: bool, *a: Hop, **k: Hop) -> None:",
    "        if flag:",
    "            h1: Hop = Hop(192.0.2.1)",
    "        for i in range(1):",  # 30
    "            h2: Hop = Hop(192.0.2.2)",
    "        while flag:",
    "            h3: Hop = Hop(192.0.2.3)",
    "            break",
    '        with open("x.txt") as fh:',  # 35
    "            h4: Hop = Hop(192.0.2.4)",
    "        try:",
    "            h5: Hop = Hop(192.0.2.5)",
    "        except ValueError:",
    "            h6: Hop = Hop(192.0.2.6)",  # 40
    "        match flag:",
    "            case True:",
    "                h7: Hop = Hop(192.0.2.7)",
    "            case _:",
    "                pass",  # 45
    "",
    "        def inner(x: Hop) -> Hop:",
    "            return x",
    "",
    "        self.last: Hop = Hop(192.0.2.8)",  # 50
    "        print(h1, h2, h3, h4, h5, h6, h7, inner, fh, a, k)",
    "",
    "    def kinds(self, c: Callable[[Hop], Box[Hop]], o: Optional[Hop], t: tuple[Hop, int]) -> type[Hop]:",
    "        return Hop",
    "",  # 55
    "    def odd(self, hs: Ali.HHH, b: Box[Hop]) -> None:",
    '        q: "Hop" = Hop(192.0.2.9)',
    '        r: r"Hop" = Hop(192.0.2.10)',
    "        m: (Hop) = Hop(192.0.2.11)",
    "        dd: Dflt = Dflt()",  # 60
    "        print(hs, b, q, r, m, dd)",
    "",
    "    @overload",
    "    def pick(self, x: int) -> Hop: ...",
    "    @overload",  # 65
    "    def pick(self, x: str) -> Box[Hop]: ...",
    "    def pick(self, x: int | str) -> Hop | Box[Hop]:",
    "        return Hop(192.0.2.12)",
    "",
    "    @staticmethod",  # 70
    "    def main(args: list[str]) -> None:",
    "        class Inner:",
    "            v: int = 0",
    "",
    "        x: Inner = Inner()",  # 75
    "        s3: typed2.Sub = typed2.Sub()",
    "        p1: int = s3.opened()",
    "        p2: int = broken.z()",
    "        c: Untyped = plainpkg.h()",
    "        y: Untyped = c.x",  # 80
    "        p3: int = helper2.w()",
    "        p4: int = solo.s()",
    "        p5: int = duo.w()",
    "        ni: nest2.Outer.Inner = nest2.Outer.Inner()",
    "        print(x, p1, p2, y, p3, p4, p5, ni)",  # 85
    '        w: str = "' + "\u4e2d" * 6 + '"; h9: Hop = Hop(192.0.2.13)',  # six letters of 3 bytes
    "        print(w, h9)",
]
MORE = "\n".join(MORE_LINES[1:]) + "\n"

# T71: the text of the contract, word for word.
LIS = ('edition 2027\n\n\nclass Lis:\n    on syslog port 5514 address 192.0.2.1 from 192.0.2.0/24 matching "UPDOWN" '
       'as e:\n        print(e.device, e.code, e.message)\n\n    @staticmethod\n    def main(args: list[str]) -> None:\n'
       '        listen()\n')

# T55: a file stopped by a rule of Bogolang (code outside a class), with `x: Link` in a method.
LOOSE = """edition 2027
from Links import Link
y: int = 1


class Loose:
    @staticmethod
    def main(args: list[str]) -> None:
        x: Link = Link(192.0.2.1, [])
        print(x, y)
"""

_BIG_HEAD = "def b() -> int:\n    return 1\n"
_DEEP_HEAD = "def d() -> int:\n    return 1\nx = "


def _padded(head: str, size: int) -> str:
    """HEAD, then one comment line of `#` signs and a line end, so that the text holds SIZE bytes."""
    n = size - len(head.encode("utf-8")) - 1
    assert n >= 1
    return head + "#" * n + "\n"


def _deep() -> str:
    terms = (PACKAGE_FILE_LIMIT - len(_DEEP_HEAD) - 2 - 100) // 2
    return _padded(_DEEP_HEAD + "a+" * terms + "a\n", PACKAGE_FILE_LIMIT)


PKG_FILES: dict[str, str] = {
    "typedpkg/__init__.py": "def f() -> int:\n    return 1\n\n\nLIMIT: int = 5\n\n\nclass Base:\n    def close(self) -> None:\n"
                            "        pass\n\n\nclass Sub(Base):\n    def close(self) -> None:\n        pass\n",
    "typedpkg/py.typed": "",
    "stubbed/__init__.pyi": "class Base:\n    def close(self) -> None: ...\n    def flush(self) -> None: ...\n\n"
                            "class Sub(Base): ...\n\nclass M: ...\n\ndef g() -> int: ...\n\nN: int\n",
    "stubbed/__init__.py": "class Base:\n    def close(self):\n        pass\n\n    def flush(self):\n        pass\n\n\n"
                           "class Sub(Base):\n    def close(self):\n        pass\n\n\nM = dict\n\n\ndef g():\n    return 1\n\n\n"
                           "N = 1\n",
    "stubbed/py.typed": "",
    "plainpkg/__init__.py": "def h():\n    return 1\n",
    "sep-stubs/__init__.pyi": "def k() -> int: ...\n",
    "sep/__init__.py": "def k():\n    return 1\n",
    "twice/__init__.py": "def t() -> int:\n    return 1\n\n\ndef t() -> int:\n    return 2\n",
    "twice/py.typed": "",
    "comp/__init__.py": "def c() -> int:\n    return 1\n",
    "comp/py.typed": "",
    "comp/__init__.cp313-win_amd64.pyd": "",
    "comp2/__init__.py": "def c() -> int:\n    return 1\n",
    "comp2/py.typed": "",
    "comp2/__init__.cpython-313-x86_64-linux-gnu.so": "",
    "big/__init__.py": _padded(_BIG_HEAD, PACKAGE_FILE_LIMIT + 1),
    "big/py.typed": "",
    "helper/__init__.py": "def u() -> int:\n    return 2\n",
    "helper/py.typed": "",
    "helper2/__init__.py": "def w() -> int:\n    return 2\n",
    "helper2/py.typed": "",
    "typed2/__init__.py": "class Base:\n    def opened(self) -> int:\n        return 1\n\n\nclass Sub(Base):\n    pass\n",
    "typed2/py.typed": "",
    "broken/__init__.pyi": "def z() -> int: ...\n",
    "broken/__init__.py": "def z(:\n",
    "broken/py.typed": "",
    "nest2/__init__.pyi": "class Outer:\n    class Inner: ...\n",
    "nest2/__init__.py": "class Outer:\n    class Inner:\n        pass\n",
    "nest2/py.typed": "",
    "colorsys/__init__.py": "def rgb_to_yiq(r, g, b):\n    return (r, g, b)\n",
    "deep/__init__.pyi": "def d() -> int: ...\n",
    "deep/py.typed": "",
    "deep/__init__.py": _deep(),
}

ROOT_FILES: dict[str, str] = {
    "hops.bogo": HOPS,
    "Links.bogo": LINKS,
    "More.bogo": MORE,
    "helper.py": "def u() -> int:\n    return 1\n",
    "solo.py": "def s() -> int:\n    return 1\n",
    "duo.py": "def w() -> int:\n    return 1\n",
    "duo.pyi": "def w() -> int: ...\n",
    "helper2.py": "def w() -> int:\n    return 1\n",
    "helper2.pyi": "def w() -> int: ...\n",
}


def write(path: Path, text: str) -> None:
    """A fixture file as bytes: UTF-8, `\\n` line ends, the same size on every system."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def make_tree(base: Path) -> tuple[Path, Path]:
    """ROOT and PKGS of 90.59 section 3.0 inside BASE."""
    root, pkgs = base / "root", base / "pkgs"
    for name, text in ROOT_FILES.items():
        write(root / name, text)
    for name, text in PKG_FILES.items():
        write(pkgs / name, text)
    assert os.path.getsize(pkgs / "big" / "__init__.py") == PACKAGE_FILE_LIMIT + 1
    assert os.path.getsize(pkgs / "deep" / "__init__.py") == PACKAGE_FILE_LIMIT
    return root, pkgs


@contextmanager
def started(root: Path, pkgs: Path, env: dict[str, str] | None = None) -> Iterator[fx.Client]:
    """A markdown server on ROOT with PKGS first on its PYTHONPATH (90.59 7.0). The folders already
    on the PYTHONPATH of the test run stay after it, so the server runs the Bogolang under test."""
    saved = dict(os.environ)
    old = os.environ.get("PYTHONPATH", "")
    os.environ["PYTHONPATH"] = str(pkgs) + (os.pathsep + old if old else "")
    os.environ.update(env or {})
    try:
        c = fx.Client(root)  # the process takes the environment now
    finally:
        os.environ.clear()
        os.environ.update(saved)
    try:
        c.initialize(fx.SLOW, fx.MARKDOWN)
        yield c
    finally:
        c.kill()


@dataclass
class Setup:
    c: fx.Client
    root: Path
    pkgs: Path
    links: Path
    more: Path
    hops: Path
    lis: Path
    loose: Path
    versions: dict[str, int] = field(default_factory=dict)

    def change(self, path: Path, text: str) -> None:
        self.versions[path.name] = self.versions.get(path.name, 1) + 1
        self.c.change(path, text, self.versions[path.name])


@pytest.fixture(scope="module")
def srv(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Setup]:
    root, pkgs = make_tree(tmp_path_factory.mktemp("annotations"))
    write(root / "Lis.bogo", LIS)
    write(root / "Loose.bogo", LOOSE)
    with started(root, pkgs) as c:
        opened = {"hops.bogo": HOPS, "Links.bogo": LINKS, "More.bogo": MORE, "Lis.bogo": LIS, "Loose.bogo": LOOSE}
        for name, text in opened.items():
            c.open(root / name, text, 1)
        for name in ("hops.bogo", "Links.bogo", "More.bogo", "Lis.bogo"):
            assert c.published(root / name, 1) == [], f"{name} should be clean"
        loose = c.published(root / "Loose.bogo", 1)
        assert loose and "code must be inside a class" in loose[0]["message"], loose
        c.status()
        yield Setup(c, root, pkgs, root / "Links.bogo", root / "More.bogo", root / "hops.bogo",
                    root / "Lis.bogo", root / "Loose.bogo")


@pytest.fixture()
def links_edit(srv: Setup) -> Iterator[Setup]:
    """Links.bogo given back its checked text after the test."""
    try:
        yield srv
    finally:
        srv.change(srv.links, LINKS)


# =============================================================================================
# Places and answers
# =============================================================================================


def at(text: str, line: int, word: str, rank: int = 1) -> tuple[int, int]:
    """The protocol position (line from 0, UTF-16 column) of the RANK-th whole word WORD on LINE
    (from 1) of TEXT."""
    s = text.split("\n")[line - 1]
    found = [m.start() for m in re.finditer(rf"(?<!\w){re.escape(word)}(?!\w)", s)]
    assert len(found) >= rank, (line, word, rank, s)
    return line - 1, fx.u16(s[: found[rank - 1]])


def span(text: str, line: int, word: str, rank: int = 1) -> fx.Msg:
    ln, col = at(text, line, word, rank)
    return {"start": {"line": ln, "character": col}, "end": {"line": ln, "character": col + fx.u16(word)}}


def class_text(word: str) -> str:
    return fx.code(f"class {word}", True)


def is_class_text(h: Any) -> bool:
    if not isinstance(h, dict):
        return False
    return re.fullmatch(r"```bogo\nclass [^\n]*\n```", str(h["contents"]["value"]).strip()) is not None


def hover_at(s: Setup, path: Path, text: str, line: int, word: str, rank: int = 1) -> Any:
    return fx.hover(s.c, path, at(text, line, word, rank))


def define_at(s: Setup, path: Path, text: str, line: int, word: str, rank: int = 1) -> Any:
    return fx.define(s.c, path, at(text, line, word, rank))


def assert_class(h: Any, word: str) -> None:
    assert fx.value_of(h, True).strip() == class_text(word), h


def assert_place(result: Any, path: Path, line: int, start: int, end: int) -> None:
    """One location: PATH, LINE from 0, START and END in UTF-16 units."""
    assert isinstance(result, dict), f"one location was expected, got {result!r}"
    assert fx.path_of(result["uri"]) == fx.norm(path), result
    assert result["range"] == {"start": {"line": line, "character": start},
                               "end": {"line": line, "character": end}}, result


# =============================================================================================
# 7.1 Server cases, L1: hover
# =============================================================================================


def test_T1_hover_annotation_of_a_local(srv: Setup) -> None:
    h = hover_at(srv, srv.links, LINKS, 45, "Link", 1)
    assert_class(h, "Link")
    assert h["range"] == span(LINKS, 45, "Link", 1)


@pytest.mark.parametrize(("case", "line", "word", "rank", "want"), [
    ("T2", 46, "Link", 1, "Link"),  # inside brackets
    ("T3", 22, "Hop", 1, "Hop"),  # a field in a class body
    ("T4", 24, "Hop", 1, "Hop"),  # a parameter, inside brackets
    ("T5", 28, "Hop", 1, "Hop"),  # a result, in a union with None
    ("T6", 47, "H", 1, "H"),  # an alias import: the word written
    ("T8-dict", 46, "dict", 1, "dict"),  # a class of Python
    ("T8-str", 46, "str", 1, "str"),
    ("T9-Sub", 51, "Sub", 1, "Sub"),  # the last name of a dotted name
    ("T10", 36, "Hop", 1, "Hop"),  # the nested class of the class body
    ("T12-M", 59, "M", 1, "M"),  # inside type[...]
    ("T13-list", 44, "list", 1, "list"),
    ("T13-str", 44, "str", 1, "str"),
], ids=lambda v: v if isinstance(v, str) and v.startswith("T") else None)
def test_hover_class_text_on_an_annotation(srv: Setup, case: str, line: int, word: str, rank: int, want: str) -> None:
    h = hover_at(srv, srv.links, LINKS, line, word, rank)
    assert_class(h, want)
    assert h["range"] == span(LINKS, line, word, rank)


def test_T7_hover_builtin_name_in_an_annotation_keeps_its_reference_text(srv: Setup) -> None:
    # holds today too (row 3 comes first, A7)
    h = hover_at(srv, srv.links, LINKS, 21, "IP")
    fx.check_builtin(fx.value_of(h, True), True, "IP")


@pytest.mark.parametrize(("case", "line", "word", "rank"), [
    ("T9-typedpkg", 51, "typedpkg", 1),  # A4: the row stands on the last name only
    ("T11", 48, "Link", 1),  # A3 point 4, L-D18: a letter outside ASCII on the line
    ("T12-type", 59, "type", 1),  # A2: `type` gets no row
], ids=lambda v: v if isinstance(v, str) and v.startswith("T") else None)
def test_hover_null_on_an_annotation(srv: Setup, case: str, line: int, word: str, rank: int) -> None:
    assert hover_at(srv, srv.links, LINKS, line, word, rank) is None


# =============================================================================================
# 7.1 Server cases, L1: go to the definition
# =============================================================================================


def test_T14_definition_from_an_annotation_in_the_same_file(srv: Setup) -> None:
    assert_place(define_at(srv, srv.links, LINKS, 45, "Link", 1), srv.links, 19, 6, 10)


@pytest.mark.parametrize(("case", "line", "word", "rank"), [
    ("T15", 28, "Hop", 1),
    ("T16", 47, "H", 1),  # the alias in the annotation (A6, L-D8)
    ("T17", 47, "H", 2),  # the alias in the call: null in 0.2.0 (L-D8, 5.3 point 3)
], ids=lambda v: v if isinstance(v, str) and v.startswith("T") else None)
def test_definition_into_the_other_bogo_file(srv: Setup, case: str, line: int, word: str, rank: int) -> None:
    assert_place(define_at(srv, srv.links, LINKS, line, word, rank), srv.hops, 3, 6, 9)


@pytest.mark.parametrize("rank", [1, 2])
def test_T18_definition_of_the_nested_class(srv: Setup, rank: int) -> None:
    # (1) the annotation, (2) the call: both the nested class Nest.Hop (L-D7)
    assert_place(define_at(srv, srv.links, LINKS, 36, "Hop", rank), srv.links, 32, 10, 13)


@pytest.mark.parametrize(("case", "line", "word"), [
    ("T19", 21, "IP"),  # a built-in name of Bogolang
    ("T20-dict", 46, "dict"),  # a class of builtins (A8)
    ("T20-list", 44, "list"),
], ids=lambda v: v if isinstance(v, str) and v.startswith("T") else None)
def test_definition_null_from_an_annotation(srv: Setup, case: str, line: int, word: str) -> None:
    # holds today too (no row); stays null in 6b (P5, P18)
    assert define_at(srv, srv.links, LINKS, line, word) is None


def test_T47_definition_of_a_local_as_today(srv: Setup) -> None:
    # holds today (a row of 0.2.0)
    assert_place(define_at(srv, srv.links, LINKS, 45, "link", 1), srv.links, 44, 8, 12)


# =============================================================================================
# 7.2b Server cases on More.bogo
# =============================================================================================


T59 = [(22, "Hop", 1), (24, "Hop", 1)] + [(n, "Hop", 1) for n in (29, 31, 33, 36, 38, 40, 43, 50)] + \
      [(47, "Hop", 1), (47, "Hop", 2)]


@pytest.mark.parametrize(("line", "word", "rank"), T59, ids=[f"M{n}-{r}" for n, _, r in T59])
def test_T59_hover_in_every_kind_of_body(srv: Setup, line: int, word: str, rank: int) -> None:
    h = hover_at(srv, srv.more, MORE, line, word, rank)
    assert_class(h, word)
    assert h["range"] == span(MORE, line, word, rank)


T60 = [(27, "bool", 1), (27, "Hop", 1), (27, "Hop", 2), (64, "int", 1), (64, "Hop", 1),
       (66, "str", 1), (66, "Box", 1), (66, "Hop", 1),
       (67, "int", 1), (67, "str", 1), (67, "Hop", 1), (67, "Box", 1), (67, "Hop", 2)]


@pytest.mark.parametrize(("line", "word", "rank"), T60, ids=[f"M{n}-{w}-{r}" for n, w, r in T60])
def test_T60_hover_star_args_overload_items_and_impl(srv: Setup, line: int, word: str, rank: int) -> None:
    assert_class(hover_at(srv, srv.more, MORE, line, word, rank), word)


def test_T60_definition_from_the_impl_of_an_overload(srv: Setup) -> None:
    assert_place(define_at(srv, srv.more, MORE, 67, "Box"), srv.more, 13, 6, 9)


T61 = [(53, "Hop", r) for r in range(1, 6)] + [(53, "Box", 1), (53, "int", 1)]


@pytest.mark.parametrize(("line", "word", "rank"), T61, ids=[f"M{n}-{w}-{r}" for n, w, r in T61])
def test_T61_hover_inside_callable_optional_tuple_and_type(srv: Setup, line: int, word: str, rank: int) -> None:
    assert_class(hover_at(srv, srv.more, MORE, line, word, rank), word)


T62 = [(53, "Callable", 1), (53, "Optional", 1), (53, "tuple", 1), (53, "type", 1), (56, "Ali", 1),
       (56, "HHH", 1), (15, "T", 1), (57, "Hop", 1), (58, "r", 2), (58, "Hop", 1)]


@pytest.mark.parametrize(("line", "word", "rank"), T62, ids=[f"M{n}-{w}-{r}" for n, w, r in T62])
def test_T62_no_class_text_on_alias_parameter_or_string(srv: Setup, line: int, word: str, rank: int) -> None:
    # A2, A3 point 6, PF7, PF39
    assert not is_class_text(hover_at(srv, srv.more, MORE, line, word, rank))


def test_T63_hover_in_parentheses(srv: Setup) -> None:
    assert_class(hover_at(srv, srv.more, MORE, 59, "Hop", 1), "Hop")


def test_T64_default_type_argument_gets_no_row(srv: Setup) -> None:
    # A3 point 3, PF38: the default argument of Dflt is reported at the place of M 11 `Hop`
    assert not is_class_text(hover_at(srv, srv.more, MORE, 11, "Hop"))
    assert define_at(srv, srv.more, MORE, 11, "Hop") is None
    assert_class(hover_at(srv, srv.more, MORE, 60, "Dflt", 1), "Dflt")
    assert_place(define_at(srv, srv.more, MORE, 60, "Dflt", 1), srv.hops, 10, 6, 10)


@pytest.mark.parametrize("rank", [1, 2])
def test_T65_class_made_inside_a_function(srv: Setup, rank: int) -> None:
    # (1) the annotation: null in 0.2.0; (2) the call: the same in 0.2.0 (L-D20, PF42)
    assert_place(define_at(srv, srv.more, MORE, 75, "Inner", rank), srv.more, 71, 14, 19)


def test_T70_hover_part_nested_class_of_a_stub_read_package(srv: Setup) -> None:
    # the definition part of T70 belongs to step 6b
    assert_class(hover_at(srv, srv.more, MORE, 84, "Inner", 1), "Inner")


def test_T71_no_row_on_the_generated_header_of_an_on_block(srv: Setup) -> None:
    # A3 point 7, PF40; holds today (no annotation rows yet)
    line = LIS.split("\n")[4]
    assert line.startswith("    on syslog")
    for ch in range(fx.u16(line) + 1):
        h = fx.hover(srv.c, srv.lis, (4, ch))
        if isinstance(h, dict):
            assert str(h["contents"]["value"]).strip() != class_text("bool"), (ch, h)


def test_T72_no_class_row_on_a_line_with_letters_outside_ascii(srv: Setup) -> None:
    # A3 point 4, L-D18, PF5, PF41. The misplaced row of h9 (0.2.0) is kept: it is not a class row.
    ln, col = at(MORE, 86, "Hop", 1)
    for ch in range(col, col + 3):
        assert not is_class_text(fx.hover(srv.c, srv.more, (ln, ch))), ch
        # reading: "null each" is read as applying to the definition at each character
        assert fx.define(srv.c, srv.more, (ln, ch)) is None, ch


# =============================================================================================
# 7.3 Server cases, state and safety
# =============================================================================================


def edited(line: int, new: list[str], replace: bool) -> str:
    """LINKS with NEW put after LINE (replace False) or in place of LINE (replace True)."""
    lines = LINKS_LINES[1:]
    i = line - 1 if replace else line
    lines[i : i + (1 if replace else 0)] = new
    return "\n".join(lines) + "\n"


def test_T48_changed_line(links_edit: Setup) -> None:
    s = links_edit
    text = edited(66, ['        d: dict[str, int] = json.loads("[]")'], True)
    s.change(s.links, text)
    # the definition part passes in 6a with no code (90.59 section 9); it tests 6b
    assert define_at(s, s.links, text, 66, "loads") is None
    assert hover_at(s, s.links, text, 66, "dict") is None


def test_T49_unchanged_line_below_inserted_lines(links_edit: Setup) -> None:
    s = links_edit
    text = edited(44, ["", ""], False)
    s.change(s.links, text)
    assert_class(hover_at(s, s.links, text, 47, "Link", 1), "Link")
    assert_place(define_at(s, s.links, text, 47, "Link", 1), s.links, 19, 6, 10)


def test_T50_completion_after_a_class_used_only_in_annotations(links_edit: Setup) -> None:
    s = links_edit
    text = edited(41, ["        Link."], False)
    s.change(s.links, text)
    items = fx.complete(s.c, s.links, (41, len("        Link.")), dot=True)
    got = {it["label"]: it["kind"] for it in items}
    assert got == {"first": 2, "a": 5, "hops": 5}, items


def test_T51_definition_null_when_the_class_line_changed(links_edit: Setup) -> None:
    s = links_edit
    text = edited(20, ["class Link2:"], True)
    s.change(s.links, text)
    assert define_at(s, s.links, text, 45, "Link", 1) is None


def test_T58_no_annotation_row_for_a_class_of_bogolang(links_edit: Setup) -> None:
    # PF1; holds today too (an empty list)
    s = links_edit
    text = edited(25, ["        IP."], False)
    s.change(s.links, text)
    assert fx.complete(s.c, s.links, (25, len("        IP.")), dot=True) == []


def test_T55_file_stopped_by_a_rule(srv: Setup) -> None:
    # A9; holds today too
    assert hover_at(srv, srv.loose, LOOSE, 9, "Link", 1) is None
    assert define_at(srv, srv.loose, LOOSE, 9, "Link", 1) is None


def test_T54_no_helper_name_and_no_failed_request(srv: Setup) -> None:
    # Every answer above went through fx.doc_request, which refuses `__bogo_` in an answer. This
    # test runs last in the file and reads the standard error of the one server.
    srv.c.status()
    err = bytes(srv.c.err).decode("utf-8", "replace")
    assert not re.search(r"bogo lsp: textDocument/\S+ failed", err), srv.c.tail()
    assert "__bogo_" not in json.dumps(srv.c.since(0), ensure_ascii=False)
