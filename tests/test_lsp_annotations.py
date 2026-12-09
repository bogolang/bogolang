"""A class name written after a colon gets a row in bogo lsp (DESIGN.md 90.59, step 6a: rules A1 to
A10). The builder's own tests. The worker's check runs in this process (lsp._one with the map of the
editor on), and hover, definition and completion are asked of the server's functions with no server.
The files are those of the common example of 90.59 section 3.0, with the made-up packages in the
folder of the program."""
from __future__ import annotations

import re
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from bogolang import lsp, typemap

E = "\u00e9"  # a letter of 2 bytes in UTF-8
Z = "\u4e2d"  # a letter of 3 bytes in UTF-8


def _strip(text: str) -> str:
    """The text of a listing of 90.59 3.0 without the line numbers on the right."""
    return "\n".join(re.sub(r"\s+#\s*\d+$", "", s) for s in text.split("\n"))


HOPS = """edition 2027


class Hop:
    gw: IP

    def __init__(self, gw: IP) -> None:
        self.gw = gw


class Dflt[T = Hop]:
    v: int = 0
"""

LINKS = _strip("""edition 2027                                                         #  1
import collections.abc                                               #  2
import json                                                          #  3
import logging                                                       #  4
import math                                                          #  5
                                                                     #  6
import big                                                           #  7
import comp                                                          #  8
import comp2                                                         #  9
import helper                                                        # 10
import plainpkg                                                      # 11
import sep                                                           # 12
import stubbed                                                       # 13
import twice                                                         # 14
import typedpkg                                                      # 15
from hops import Hop                                                 # 16
from hops import Hop as H                                            # 17
                                                                     # 18
                                                                     # 19
class Link:                                                          # 20
    a: IP                                                            # 21
    hops: list[Hop]                                                  # 22
                                                                     # 23
    def __init__(self, a: IP, hops: list[Hop]) -> None:              # 24
        self.a = a                                                   # 25
        self.hops = hops                                             # 26
                                                                     # 27
    def first(self) -> Hop | None:                                   # 28
        return self.hops[0] if self.hops else None                   # 29
                                                                     # 30
                                                                     # 31
class Nest:                                                          # 32
    class Hop:                                                       # 33
        name: str = ""                                               # 34
                                                                     # 35
    inner: Hop = Hop()                                               # 36
                                                                     # 37
                                                                     # 38
class Links:                                                         # 39
    def keep(self, k: Link) -> Link:                                 # 40
        return k                                                     # 41
                                                                     # 42
    @staticmethod                                                    # 43
    def main(args: list[str]) -> None:                               # 44
        link: Link = Link(192.0.2.1, [Hop(198.51.100.1)])            # 45
        many: dict[str, list[Link]] = {"core": [link]}               # 46
        other: H = H(203.0.113.1)                                    # 47
        s: str = "X"; again: Link = link                             # 48
        a1: int = typedpkg.f()                                       # 49
        a2: int = typedpkg.LIMIT                                     # 50
        s1: typedpkg.Sub = typedpkg.Sub()                            # 51
        s1.close()                                                   # 52
        s2: stubbed.Sub = stubbed.Sub()                              # 53
        s2.close()                                                   # 54
        b2: stubbed.Base = stubbed.Base()                            # 55
        b2.close()                                                   # 56
        g2: int = stubbed.g()                                        # 57
        n2: int = stubbed.N                                          # 58
        m2: type[stubbed.M] = stubbed.M                              # 59
        h2: Untyped = plainpkg.h()                                   # 60
        k2: int = sep.k()                                            # 61
        t2: int = twice.t()                                          # 62
        c2: int = comp.c() + comp2.c()                               # 63
        z2: int = big.b()                                            # 64
        u2: int = helper.u()                                         # 65
        d: dict[str, int] = json.loads("{}")                         # 66
        lv: int = logging.INFO                                       # 67
        fh: logging.FileHandler = logging.FileHandler("x.log", delay=True)   # 68
        fh.close()                                                   # 69
        m: collections.abc.Mapping[str, int] = d                     # 70
        r: float = math.sqrt(2.0)                                    # 71
        print(many, other, s, again, a1, a2, s1, s2, b2, g2, n2, m2, h2, k2, t2, c2, z2, u2, lv, m, r)   # 72
""").replace('"X"', f'"{E}"')

MORE = _strip("""edition 2027                                                         #  1
from typing import Callable, Optional, overload                      #  2
import broken                                                        #  3
import duo, solo                                                     #  4
import helper2                                                       #  5
import nest2                                                         #  6
import plainpkg                                                      #  7
import typed2                                                        #  8
from hops import Dflt, Hop                                           #  9
class Ali:                                                           # 10
    type HHH = Hop                                                   # 11
                                                                     # 12
                                                                     # 13
class Box[T]:                                                        # 14
    item: T                                                          # 15
                                                                     # 16
    def __init__(self, item: T) -> None:                             # 17
        self.item = item                                             # 18
                                                                     # 19
                                                                     # 20
class More:                                                          # 21
    note: Hop                                                        # 22
                                                                     # 23
    def __init__(self, note: Hop) -> None:                           # 24
        self.note = note                                             # 25
                                                                     # 26
    def walk(self, flag: bool, *a: Hop, **k: Hop) -> None:           # 27
        if flag:                                                     # 28
            h1: Hop = Hop(192.0.2.1)                                 # 29
        for i in range(1):                                           # 30
            h2: Hop = Hop(192.0.2.2)                                 # 31
        while flag:                                                  # 32
            h3: Hop = Hop(192.0.2.3)                                 # 33
            break                                                    # 34
        with open("x.txt") as fh:                                    # 35
            h4: Hop = Hop(192.0.2.4)                                 # 36
        try:                                                         # 37
            h5: Hop = Hop(192.0.2.5)                                 # 38
        except ValueError:                                           # 39
            h6: Hop = Hop(192.0.2.6)                                 # 40
        match flag:                                                  # 41
            case True:                                               # 42
                h7: Hop = Hop(192.0.2.7)                             # 43
            case _:                                                  # 44
                pass                                                 # 45
                                                                     # 46
        def inner(x: Hop) -> Hop:                                    # 47
            return x                                                 # 48
                                                                     # 49
        self.last: Hop = Hop(192.0.2.8)                              # 50
        print(h1, h2, h3, h4, h5, h6, h7, inner, fh, a, k)           # 51
                                                                     # 52
    def kinds(self, c: Callable[[Hop], Box[Hop]], o: Optional[Hop], t: tuple[Hop, int]) -> type[Hop]:   # 53
        return Hop                                                   # 54
                                                                     # 55
    def odd(self, hs: Ali.HHH, b: Box[Hop]) -> None:                 # 56
        q: "Hop" = Hop(192.0.2.9)                                    # 57
        r: r"Hop" = Hop(192.0.2.10)                                  # 58
        m: (Hop) = Hop(192.0.2.11)                                   # 59
        dd: Dflt = Dflt()                                            # 60
        print(hs, b, q, r, m, dd)                                    # 61
                                                                     # 62
    @overload                                                        # 63
    def pick(self, x: int) -> Hop: ...                               # 64
    @overload                                                        # 65
    def pick(self, x: str) -> Box[Hop]: ...                          # 66
    def pick(self, x: int | str) -> Hop | Box[Hop]:                  # 67
        return Hop(192.0.2.12)                                       # 68
                                                                     # 69
    @staticmethod                                                    # 70
    def main(args: list[str]) -> None:                               # 71
        class Inner:                                                 # 72
            v: int = 0                                               # 73
                                                                     # 74
        x: Inner = Inner()                                           # 75
        s3: typed2.Sub = typed2.Sub()                                # 76
        p1: int = s3.opened()                                        # 77
        p2: int = broken.z()                                         # 78
        c: Untyped = plainpkg.h()                                    # 79
        y: Untyped = c.x                                             # 80
        p3: int = helper2.w()                                        # 81
        p4: int = solo.s()                                           # 82
        p5: int = duo.w()                                            # 83
        ni: nest2.Outer.Inner = nest2.Outer.Inner()                  # 84
        print(x, p1, p2, y, p3, p4, p5, ni)                          # 85
        w: str = "YYYYYY"; h9: Hop = Hop(192.0.2.13)                 # 86
        print(w, h9)                                                 # 87
""").replace("YYYYYY", Z * 6)

LIS = ('edition 2027\n\n\nclass Lis:\n    on syslog port 5514 address 192.0.2.1 from 192.0.2.0/24 matching "UPDOWN" as e:\n'
       '        print(e.device, e.code, e.message)\n\n    @staticmethod\n    def main(args: list[str]) -> None:\n'
       '        listen()\n')

LOOSE = ('edition 2027\nfrom Links import Link\nloose: int = 1\n\n\nclass Loose:\n    @staticmethod\n'
         '    def main(args: list[str]) -> None:\n        x: Link = Link(192.0.2.1, [])\n        print(x, loose)\n')

# the made-up packages, in the folder of the program here (90.59 3.0 puts them in PKGS); step 6a
# reads only the class of an annotation, which does not depend on the folder
PACKAGES = {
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
    "comp/__init__.py": "def c() -> int:\n    return 1\n", "comp/py.typed": "",
    "comp2/__init__.py": "def c() -> int:\n    return 1\n", "comp2/py.typed": "",
    "big/__init__.py": "def b() -> int:\n    return 1\n", "big/py.typed": "",
    "typed2/__init__.py": "class Base:\n    def opened(self) -> int:\n        return 1\n\n\nclass Sub(Base):\n    pass\n",
    "typed2/py.typed": "",
    "broken/__init__.pyi": "def z() -> int: ...\n",
    "broken/__init__.py": "def z(:\n", "broken/py.typed": "",
    "nest2/__init__.pyi": "class Outer:\n    class Inner: ...\n",
    "nest2/__init__.py": "class Outer:\n    class Inner:\n        pass\n", "nest2/py.typed": "",
    "helper.py": "def u() -> int:\n    return 1\n",
    "solo.py": "def s() -> int:\n    return 1\n",
    "duo.py": "def w() -> int:\n    return 1\n", "duo.pyi": "def w() -> int: ...\n",
    "helper2.py": "def w() -> int:\n    return 1\n", "helper2.pyi": "def w() -> int: ...\n",
}

FILES = {"hops.bogo": HOPS, "Links.bogo": LINKS, "More.bogo": MORE, "Lis.bogo": LIS}

# the programs of the code review of step 6a (90.59), in `Hop(...)` an address in place of 1. In
# each helper the default of the type parameter stands on line 8 at the column of a word of line 8
# of the program, so that the type checker reports the default there
SEVEN = "edition 2027\nfrom hops import Hop\n\n\n\n\n\n"
REVIEW = {
    "dhelp.bogo": SEVEN + "class Dflt2[T =   Hop]:\n    v: int = 0\n",
    "C33.bogo": "edition 2027\nfrom typing import Optional\nfrom dhelp import Dflt2\n\n\nclass C33:\n"
                "    def m(self) -> None:\n        xxxxxxxx: Optional[Dflt2] = None\n        print(xxxxxxxx)\n\n"
                "    @staticmethod\n    def main(args: list[str]) -> None:\n        C33().m()\n",
    "dh5.bogo": SEVEN + "class Dflt5[T =  Hop]:\n    v: int = 0\n",
    "A5.bogo": "edition 2027\nfrom typing import Optional\nfrom dh5 import Dflt5\n\n\nclass A5:\n"
               "    def m(self) -> None:\n        if True: xx: Optional[Dflt5] = None; print(xx)\n\n"
               "    @staticmethod\n    def main(args: list[str]) -> None:\n        A5().m()\n",
    "dh3.bogo": SEVEN + "class Dflt3[T =   Hop]:\n    v: int = 0\n",
    "P3.bogo": "edition 2027\nfrom typing import Optional\nfrom dh3 import Dflt3\n\nclass P3:\n    @staticmethod\n"
               "    def main(args: list[str]) -> None:\n        oooooooo: Optional[int] = None\n        dd: Dflt3 = Dflt3()\n"
               "        print(dd, oooooooo)\n",
    # the default falls after its parent, on a word of the same annotation (the builder's probe)
    "dh6.bogo": SEVEN + "class Dflt6[T =                 Hop]:\n    v: int = 0\n",
    "A6.bogo": "edition 2027\nfrom typing import Callable\nfrom dh6 import Dflt6\n\n\n\nclass A6:\n"
               "    def m(self, c: tuple[Dflt6, Callable[[int], int]]) -> None:\n        print(c)\n\n"
               "    @staticmethod\n    def main(args: list[str]) -> None:\n        print(1)\n",
    # defaults of four kinds; the arguments written stay
    "dh7.bogo": "edition 2027\nfrom hops import Hop\n\n\nclass Dl[T = list[Hop]]:\n    v: int = 0\n\n\n"
                "class Dv[*Ts = *tuple[Hop, int]]:\n    v: int = 0\n\n\nclass Du[T = Hop | None]:\n    v: int = 0\n\n\n"
                "class D2[A, B = Hop]:\n    v: int = 0\n",
    "A7.bogo": "edition 2027\nfrom dh7 import Dl, Dv, Du, D2\nfrom hops import Hop\n\n\nclass A7:\n"
               "    def m(self, a: Dl, b: Dv, c: Du, d: D2[int], e: D2[int, Hop], f: Dv[int, Hop]) -> None:\n"
               "        print(a, b, c, d, e, f)\n\n    @staticmethod\n    def main(args: list[str]) -> None:\n        print(1)\n",
    "C05.bogo": "edition 2027\nimport hops\n\n\nclass C05:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
                "        z: (hops.\n            Hop) = hops.Hop(192.0.2.1)\n        print(z)\n",
    "C69.bogo": "edition 2027\nimport hops\nfrom hops import Hop\n\n\nclass C69:\n    @staticmethod\n"
                "    def main(args: list[str]) -> None:\n        x: dict[str, \\\n            Hop] = {}\n"
                "        y: hops. \\\n            Hop = hops.Hop(192.0.2.1)\n        print(x, y)\n",
    "C71.bogo": "edition 2027\nfrom hops import Hop\n\n\nclass C71:\n    def f(\n        self,\n"
                f'        s: str = "{E}",\n        h: Hop = Hop(192.0.2.1),\n    ) -> Hop:\n        return h\n\n'
                "    @staticmethod\n    def main(args: list[str]) -> None:\n        print(C71().f())\n",
}
CHECKED = ("Links.bogo", "More.bogo", "Lis.bogo", "C33.bogo", "A5.bogo", "P3.bogo", "A6.bogo", "A7.bogo",
           "C05.bogo", "C69.bogo", "C71.bogo")


class Root:
    """The folder, the texts, and what the worker gave for each file."""

    def __init__(self, folder: Path, texts: dict[str, str], data: dict[str, Any]) -> None:
        self.folder = folder
        self.texts = texts
        self.data = data

    def good(self, name: str) -> lsp.Good | None:
        path = str(self.folder / name)
        rows = self.data["files"].get(path)
        return None if rows is None else lsp.Good(self.texts[name], lsp._key(path), rows)


@pytest.fixture(scope="module")
def root(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Root]:
    folder = tmp_path_factory.mktemp("ann").resolve()
    every = {**FILES, **REVIEW}
    for name, text in {**PACKAGES, **every}.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(text.encode("utf-8"))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(typemap, "EXTRA", True)
        texts = {str(folder / n): t for n, t in every.items()}
        data: dict[str, Any] = {"files": {}, "members": {}}
        for name in CHECKED:  # each as the server checks the file it opens
            got = lsp._one({"file": str(folder / name), "texts": texts})
            assert got.get("diags") == [] and "data" in got, got
            data["files"][str(folder / name)] = got["data"]["files"][str(folder / name)]
            data["members"].update(got["data"]["members"])
        yield Root(folder, every, data)


SEEN: list[Any] = []


def pos(text: str, line: int, word: str, nth: int = 1, shift: int = 0) -> tuple[int, int]:
    """The protocol's place (line from 0, UTF-16 units) of the nth whole word on a line from 1."""
    s = text.split("\n")[line - 1]
    found = [m.start() for m in re.finditer(rf"(?<!\w){re.escape(word)}(?!\w)", s)]
    col = found[nth - 1] + shift
    return line - 1, len(s[:col].encode("utf-16-le")) // 2


def hover(r: Root, name: str, at: tuple[int, int], text: str | None = None) -> str | None:
    text = r.texts[name] if text is None else text
    got = lsp.hover(lsp.Now(text, r.folder / name, None), r.good(name), at[0], at[1], False)
    SEEN.append(got)
    return None if got is None else str(got["contents"]["value"])


def define(r: Root, name: str, at: tuple[int, int], text: str | None = None) -> tuple[str, int, int, int] | None:
    text = r.texts[name] if text is None else text
    path = r.folder / name
    got = lsp.define(lsp.Now(text, path, None), r.good(name), lsp._key(path), path.as_uri(), {}, at[0], at[1])
    SEEN.append(got)
    if got is None:
        return None
    where = Path(urllib.request.url2pathname(urllib.parse.urlparse(got["uri"]).path)).name
    g = got["range"]
    assert g["start"]["line"] == g["end"]["line"], got
    return where, g["start"]["line"], g["start"]["character"], g["end"]["character"]


def complete(r: Root, name: str, text: str, line: int) -> list[dict[str, Any]]:
    s = text.split("\n")[line - 1]
    got = lsp.complete(lsp.Now(text, r.folder / name, None), r.good(name), r.data["members"], line - 1, len(s))
    SEEN.append(got)
    return got


def cls(word: str) -> str:
    return f"class {word}"


# ---------------------------------------------------------------- L1 in Links.bogo


def test_hover_on_a_class_after_a_colon(root: Root) -> None:
    L = "Links.bogo"
    for line, word, nth in ((45, "Link", 1), (46, "Link", 1), (22, "Hop", 1), (24, "Hop", 1), (28, "Hop", 1),
                            (36, "Hop", 1), (46, "dict", 1), (46, "str", 1), (51, "Sub", 1), (59, "M", 1),
                            (44, "list", 1), (44, "str", 1), (40, "Link", 1), (40, "Link", 2), (68, "FileHandler", 1),
                            (70, "Mapping", 1)):
        assert hover(root, L, pos(LINKS, line, word, nth)) == cls(word), (line, word, nth)
    assert hover(root, L, pos(LINKS, 47, "H")) == cls("H")  # the word written: an alias of hops.Hop
    sig, first = lsp._paragraph("IP")
    assert hover(root, L, pos(LINKS, 21, "IP")) == f"{sig}\n\n{first}"  # row 3, as in 0.2.0
    # the whole line counts (A3 point 4): `str` stands before the letter outside ASCII on line 48
    for line, word, nth in ((51, "typedpkg", 1), (59, "type", 1), (48, "Link", 1), (48, "str", 1),
                            (70, "collections", 1), (70, "abc", 1)):
        assert hover(root, L, pos(LINKS, line, word, nth)) is None, (line, word)


def test_the_range_of_a_hover_is_the_word(root: Root) -> None:
    got = lsp.hover(lsp.Now(LINKS, root.folder / "Links.bogo", None), root.good("Links.bogo"),
                    *pos(LINKS, 45, "Link", shift=2), False)
    assert got is not None
    start, end = pos(LINKS, 45, "Link"), pos(LINKS, 45, "Link", shift=4)
    assert got["range"] == {"start": {"line": start[0], "character": start[1]},
                            "end": {"line": end[0], "character": end[1]}}


def test_definition_from_a_class_after_a_colon(root: Root) -> None:
    L = "Links.bogo"
    assert define(root, L, pos(LINKS, 45, "Link")) == ("Links.bogo", 19, 6, 10)
    assert define(root, L, pos(LINKS, 28, "Hop")) == ("hops.bogo", 3, 6, 9)
    assert define(root, L, pos(LINKS, 47, "H", 1)) == ("hops.bogo", 3, 6, 9)
    assert define(root, L, pos(LINKS, 47, "H", 2)) == ("hops.bogo", 3, 6, 9)  # the call: null in 0.2.0 (A6)
    assert define(root, L, pos(LINKS, 36, "Hop", 1)) == ("Links.bogo", 32, 10, 13)  # the nested class
    assert define(root, L, pos(LINKS, 36, "Hop", 2)) == ("Links.bogo", 32, 10, 13)
    assert define(root, L, pos(LINKS, 45, "link")) == ("Links.bogo", 44, 8, 12)  # as in 0.2.0
    for line, word in ((21, "IP"), (46, "dict"), (44, "list"), (48, "Link")):
        assert define(root, L, pos(LINKS, line, word)) is None, (line, word)


def test_changed_lines(root: Root) -> None:
    L = "Links.bogo"
    lines = LINKS.split("\n")
    changed = lines.copy()
    changed[65] = '        d: dict[str, int] = json.loads("[]")'
    now = "\n".join(changed)
    assert hover(root, L, pos(now, 66, "dict"), now) is None and define(root, L, pos(now, 66, "loads"), now) is None
    moved = "\n".join(lines[:44] + ["", ""] + lines[44:])
    assert hover(root, L, pos(moved, 47, "Link"), moved) == cls("Link")
    assert define(root, L, pos(moved, 47, "Link"), moved) == ("Links.bogo", 19, 6, 10)
    renamed = "\n".join(lines[:19] + ["class Link2:"] + lines[20:])
    assert define(root, L, pos(renamed, 45, "Link"), renamed) is None


def test_completion_after_a_class_named_only_in_annotations(root: Root) -> None:
    lines = LINKS.split("\n")
    now = "\n".join(lines[:41] + ["        Link."] + lines[41:])
    got = complete(root, "Links.bogo", now, 42)
    assert sorted((i["label"], i["kind"]) for i in got) == [("a", 5), ("first", 2), ("hops", 5)]
    now = "\n".join(lines[:25] + ["        IP."] + lines[25:])
    assert complete(root, "Links.bogo", now, 26) == []  # IP of `a: IP` has no annotation row (A3 point 2)


# ---------------------------------------------------------------- L1 in More.bogo


def test_the_bodies_and_the_kinds_of_types(root: Root) -> None:
    M = "More.bogo"
    for line in (22, 24, 29, 31, 33, 36, 38, 40, 43, 50, 59):
        assert hover(root, M, pos(MORE, line, "Hop")) == cls("Hop"), line
    assert hover(root, M, pos(MORE, 47, "Hop", 1)) == cls("Hop") and hover(root, M, pos(MORE, 47, "Hop", 2)) == cls("Hop")
    for line, words in ((27, ("bool", "Hop", "Hop")), (64, ("int", "Hop")), (66, ("str", "Box", "Hop")),
                        (67, ("int", "str", "Hop", "Box", "Hop")),
                        (53, ("Hop", "Hop", "Hop", "Hop", "Hop", "Box", "int"))):
        for word in set(words):
            for nth in range(1, words.count(word) + 1):
                assert hover(root, M, pos(MORE, line, word, nth)) == cls(word), (line, word, nth)
    assert define(root, M, pos(MORE, 67, "Box")) == ("More.bogo", 13, 6, 9)
    for line, word, nth in ((53, "Callable", 1), (53, "Optional", 1), (53, "tuple", 1), (53, "type", 1),
                            (56, "Ali", 1), (56, "HHH", 1), (15, "T", 1), (57, "Hop", 1), (58, "r", 2), (58, "Hop", 1),
                            (11, "Hop", 1)):
        assert (hover(root, M, pos(MORE, line, word, nth)) or "").startswith("class ") is False, (line, word, nth)
    assert define(root, M, pos(MORE, 11, "Hop")) is None
    assert hover(root, M, pos(MORE, 60, "Dflt")) == cls("Dflt")
    assert define(root, M, pos(MORE, 60, "Dflt")) == ("hops.bogo", 10, 6, 10)


def test_a_class_made_in_a_function_and_a_nested_class_of_a_package(root: Root) -> None:
    M = "More.bogo"
    assert define(root, M, pos(MORE, 75, "Inner", 1)) == ("More.bogo", 71, 14, 19)
    assert define(root, M, pos(MORE, 75, "Inner", 2)) == ("More.bogo", 71, 14, 19)  # as in 0.2.0
    assert hover(root, M, pos(MORE, 84, "Inner", 1)) == cls("Inner")
    assert hover(root, M, pos(MORE, 76, "Sub", 1)) == cls("Sub")


def test_a_line_with_a_letter_outside_ascii(root: Root) -> None:
    line = MORE.split("\n")[85]
    start = pos(MORE, 86, "Hop")[1]
    for k in range(start, start + 3):
        assert not (hover(root, "More.bogo", (85, k)) or "").startswith("class "), k
        assert define(root, "More.bogo", (85, k)) is None, k
    assert line.count("Hop") == 2
    assert hover(root, "More.bogo", pos(MORE, 86, "str")) is None  # before the letters, on the same line


def test_the_generated_header_of_an_on_block(root: Root) -> None:
    for k in range(len(LIS.split("\n")[4]) + 1):
        assert hover(root, "Lis.bogo", (4, k)) != cls("bool"), k


def test_nothing_of_bogolang_in_the_answers(root: Root) -> None:
    assert SEEN and "__bogo_" not in repr(SEEN)
    for rows in root.data["files"].values():
        assert all(len(r) == 10 for r in rows)  # 9 in step 6a; the tenth value since step 6b (90.59 W4)
    rows = root.data["files"][str(root.folder / "Links.bogo")]
    assert not [r for r in rows if r[0] in (21, 24) and r[4] == "IP"]  # a class of Bogolang's own gets no row (A3)


def test_a_file_stopped_by_a_rule_has_no_rows(root: Root, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(typemap, "EXTRA", True)
    path = root.folder / "Loose.bogo"
    path.write_bytes(LOOSE.encode("utf-8"))
    try:
        got = lsp._one({"file": str(path), "texts": {str(path): LOOSE}})
    finally:
        path.unlink()
    assert got.get("diags") and not got.get("data", {}).get("files", {}).get(str(path))
    assert hover(root, "Loose.bogo", pos(LOOSE, 9, "Link"), LOOSE) is None


def test_the_rows_of_an_annotation_in_the_map(root: Root) -> None:
    # A4: one row on the last name of a dotted name, role class, the class's full name
    rows = root.data["files"][str(root.folder / "Links.bogo")]
    at70 = [r for r in rows if r[0] == 70]
    assert sorted((r[4], r[6], tuple(r[8])) for r in at70 if r[5] == "class") == [
        ("Mapping", "Mapping", ("typing.Mapping",)), ("int", "int", ("builtins.int",)), ("str", "str", ("builtins.str",))]
    s1 = [r for r in rows if r[0] == 51 and r[4] == "Sub"]
    assert any(r[1] == LINKS.split("\n")[50].index("Sub") and r[8] == ["typedpkg.Sub"] for r in s1), s1


# ---------------------------------------------------------------- the corrections of the code review


def rows_of(root: Root, name: str) -> list[list[Any]]:
    return list(root.data["files"][str(root.folder / name)])


def test_a_default_of_another_file_gives_no_row(root: Root) -> None:
    # finding 1: the default of a type parameter, reported at its place in its own file
    assert hover(root, "C33.bogo", pos(REVIEW["C33.bogo"], 8, "Optional")) is None
    assert hover(root, "C33.bogo", pos(REVIEW["C33.bogo"], 8, "Dflt2")) == cls("Dflt2")
    assert hover(root, "A6.bogo", pos(REVIEW["A6.bogo"], 8, "Callable")) is None  # after its parent
    assert hover(root, "A6.bogo", pos(REVIEW["A6.bogo"], 8, "Dflt6")) == cls("Dflt6")
    for nth in (1, 2):
        assert hover(root, "A6.bogo", pos(REVIEW["A6.bogo"], 8, "int", nth)) == cls("int")
    # an argument written stays, beside a default of each kind
    a7 = REVIEW["A7.bogo"]
    for word, nth in (("Dl", 1), ("Dv", 1), ("Du", 1), ("D2", 1), ("D2", 2), ("Dv", 2), ("int", 1), ("int", 2),
                      ("Hop", 1), ("int", 3), ("Hop", 2)):
        assert hover(root, "A7.bogo", pos(a7, 7, word, nth)) == cls(word), (word, nth)
    assert sum(r[5] == "class" for r in rows_of(root, "A7.bogo") if r[0] == 7) == 11


def test_a_default_of_another_file_on_another_statement(root: Root) -> None:
    # A3 point 3: the default of Dflt3 is reported on line 8, a statement other than its own
    assert hover(root, "P3.bogo", pos(REVIEW["P3.bogo"], 8, "Optional")) is None
    assert hover(root, "P3.bogo", pos(REVIEW["P3.bogo"], 9, "Dflt3")) == cls("Dflt3")


def test_a_default_on_the_name_of_the_target(root: Root) -> None:
    # A5: a row of today at the place of xx wins; one row there, and it is the variable
    col = REVIEW["A5.bogo"].split("\n")[7].index("xx")
    there = [r for r in rows_of(root, "A5.bogo") if (r[0], r[1]) == (8, col)]
    assert len(there) == 1 and there[0][4] == "xx" and there[0][5] == "value", there


def test_the_header_of_an_on_block_gives_no_class_row(root: Root) -> None:
    rows = rows_of(root, "Lis.bogo")
    assert not [r for r in rows if r[4] == "bool"]
    # the literals of the header keep their rows of 0.2.0 (IP, Net); no other class row stands there
    assert not [r for r in rows if r[5] == "class" and r[0] <= 5 <= r[2] and not r[8][0].startswith("bogolang.")]


def test_a_dotted_name_cut_by_a_line_end(root: Root) -> None:
    # finding 2: the name starts and ends on one line (A4), else no row
    assert hover(root, "C05.bogo", pos(REVIEW["C05.bogo"], 8, "hops")) is None
    assert not [r for r in rows_of(root, "C05.bogo") if r[0] == 8 and r[5] == "class"]
    assert hover(root, "C69.bogo", pos(REVIEW["C69.bogo"], 11, "hops")) is None
    assert not [r for r in rows_of(root, "C69.bogo") if r[0] == 11 and r[5] == "class"]
    assert hover(root, "C69.bogo", pos(REVIEW["C69.bogo"], 10, "Hop")) == cls("Hop")  # one name on its line


def test_each_line_of_a_def_stands_alone(root: Root) -> None:
    c71 = REVIEW["C71.bogo"]
    assert hover(root, "C71.bogo", pos(c71, 8, "str")) is None  # the letter outside ASCII is on this line
    assert hover(root, "C71.bogo", pos(c71, 9, "Hop", 1)) == cls("Hop")
    assert hover(root, "C71.bogo", pos(c71, 10, "Hop")) == cls("Hop")


# every row of role class of the two programs of 90.59 3.0 (the line, the word under the row, its
# class), read by hand: the rows of 0.2.0 and one row for each class name written after a colon
LINKS_CLASS_ROWS = [
    (20, 'Link', 'Links.Link'), (22, 'Hop', 'hops.Hop'), (22, 'list', 'builtins.list'), (24, 'Hop', 'hops.Hop'),
    (24, 'list', 'builtins.list'), (28, 'Hop', 'hops.Hop'), (32, 'Nest', 'Links.Nest'),
    (33, 'Hop', 'Links.Nest.Hop'), (34, 'str', 'builtins.str'), (36, 'Hop', 'Links.Nest.Hop'),
    (36, 'Hop', 'Links.Nest.Hop'), (39, 'Links', 'Links.Links'), (40, 'Link', 'Links.Link'),
    (40, 'Link', 'Links.Link'), (44, 'list', 'builtins.list'), (44, 'str', 'builtins.str'),
    (45, '192.0.2.1', 'bogolang.net.IP'), (45, '198.51.100.1', 'bogolang.net.IP'), (45, 'Hop', 'hops.Hop'),
    (45, 'Link', 'Links.Link'), (45, 'Link', 'Links.Link'), (46, 'Link', 'Links.Link'),
    (46, 'dict', 'builtins.dict'), (46, 'list', 'builtins.list'), (46, 'str', 'builtins.str'),
    (47, '203.0.113.1', 'bogolang.net.IP'), (47, 'H', 'hops.Hop'), (47, 'H', 'hops.Hop'),
    (49, 'int', 'builtins.int'), (50, 'int', 'builtins.int'), (51, 'Sub', 'typedpkg.Sub'),
    (51, 'typedpkg.Sub', 'typedpkg.Sub'), (53, 'Sub', 'stubbed.Sub'), (53, 'stubbed.Sub', 'stubbed.Sub'),
    (55, 'Base', 'stubbed.Base'), (55, 'stubbed.Base', 'stubbed.Base'), (57, 'int', 'builtins.int'),
    (58, 'int', 'builtins.int'), (59, 'M', 'stubbed.M'), (59, 'stubbed.M', 'stubbed.M'),
    (61, 'int', 'builtins.int'), (62, 'int', 'builtins.int'), (63, 'int', 'builtins.int'),
    (64, 'int', 'builtins.int'), (65, 'int', 'builtins.int'), (66, 'dict', 'builtins.dict'),
    (66, 'int', 'builtins.int'), (66, 'str', 'builtins.str'), (67, 'int', 'builtins.int'),
    (68, 'FileHandler', 'logging.FileHandler'), (68, 'logging.FileHandler', 'logging.FileHandler'),
    (70, 'Mapping', 'typing.Mapping'), (70, 'int', 'builtins.int'), (70, 'str', 'builtins.str'),
    (71, 'float', 'builtins.float'),
]
MORE_CLASS_ROWS = [
    (10, 'Ali', 'More.Ali'), (14, 'Box', 'More.Box'), (21, 'More', 'More.More'), (22, 'Hop', 'hops.Hop'),
    (24, 'Hop', 'hops.Hop'), (27, 'Hop', 'hops.Hop'), (27, 'Hop', 'hops.Hop'), (27, 'bool', 'builtins.bool'),
    (29, '192.0.2.1', 'bogolang.net.IP'), (29, 'Hop', 'hops.Hop'), (29, 'Hop', 'hops.Hop'),
    (30, 'range', 'builtins.range'), (31, '192.0.2.2', 'bogolang.net.IP'), (31, 'Hop', 'hops.Hop'),
    (31, 'Hop', 'hops.Hop'), (33, '192.0.2.3', 'bogolang.net.IP'), (33, 'Hop', 'hops.Hop'),
    (33, 'Hop', 'hops.Hop'), (36, '192.0.2.4', 'bogolang.net.IP'), (36, 'Hop', 'hops.Hop'),
    (36, 'Hop', 'hops.Hop'), (38, '192.0.2.5', 'bogolang.net.IP'), (38, 'Hop', 'hops.Hop'),
    (38, 'Hop', 'hops.Hop'), (39, 'ValueError', 'builtins.ValueError'), (40, '192.0.2.6', 'bogolang.net.IP'),
    (40, 'Hop', 'hops.Hop'), (40, 'Hop', 'hops.Hop'), (43, '192.0.2.7', 'bogolang.net.IP'),
    (43, 'Hop', 'hops.Hop'), (43, 'Hop', 'hops.Hop'), (47, 'Hop', 'hops.Hop'), (47, 'Hop', 'hops.Hop'),
    (50, '192.0.2.8', 'bogolang.net.IP'), (50, 'Hop', 'hops.Hop'), (50, 'Hop', 'hops.Hop'),
    (53, 'Box', 'More.Box'), (53, 'Hop', 'hops.Hop'), (53, 'Hop', 'hops.Hop'), (53, 'Hop', 'hops.Hop'),
    (53, 'Hop', 'hops.Hop'), (53, 'Hop', 'hops.Hop'), (53, 'int', 'builtins.int'), (54, 'Hop', 'hops.Hop'),
    (56, 'Box', 'More.Box'), (56, 'Hop', 'hops.Hop'), (57, '192.0.2.9', 'bogolang.net.IP'),
    (57, 'Hop', 'hops.Hop'), (58, '192.0.2.10', 'bogolang.net.IP'), (58, 'Hop', 'hops.Hop'),
    (59, '192.0.2.11', 'bogolang.net.IP'), (59, 'Hop', 'hops.Hop'), (59, 'Hop', 'hops.Hop'),
    (60, 'Dflt', 'hops.Dflt'), (60, 'Dflt', 'hops.Dflt'), (64, 'Hop', 'hops.Hop'), (64, 'int', 'builtins.int'),
    (66, 'Box', 'More.Box'), (66, 'Hop', 'hops.Hop'), (66, 'str', 'builtins.str'), (67, 'Box', 'More.Box'),
    (67, 'Hop', 'hops.Hop'), (67, 'Hop', 'hops.Hop'), (67, 'int', 'builtins.int'), (67, 'str', 'builtins.str'),
    (68, '192.0.2.12', 'bogolang.net.IP'), (68, 'Hop', 'hops.Hop'), (71, 'list', 'builtins.list'),
    (71, 'str', 'builtins.str'), (73, 'int', 'builtins.int'), (75, 'Inner', 'More.Inner@73'),
    (75, 'Inner', 'More.Inner@73'), (76, 'Sub', 'typed2.Sub'), (76, 'typed2.Sub', 'typed2.Sub'),
    (77, 'int', 'builtins.int'), (78, 'int', 'builtins.int'), (81, 'int', 'builtins.int'),
    (82, 'int', 'builtins.int'), (83, 'int', 'builtins.int'), (84, 'Inner', 'nest2.Outer.Inner'),
    (84, 'nest2.Outer.Inner', 'nest2.Outer.Inner'), (86, '192.0.2.13', 'bogolang.net.IP'), (86, 'Hop', 'hops.Hop'),
]


def class_rows(root: Root, name: str) -> list[tuple[int, str, str]]:
    """Every row of role class of a file: its line, the word under it, its class."""
    lines = root.texts[name].split("\n")
    return sorted((r[0], lines[r[0] - 1][r[1]:r[3]], r[8][0]) for r in rows_of(root, name) if r[5] == "class")


def test_the_exact_class_rows_of_the_example(root: Root) -> None:
    assert class_rows(root, "Links.bogo") == LINKS_CLASS_ROWS
    assert class_rows(root, "More.bogo") == MORE_CLASS_ROWS
