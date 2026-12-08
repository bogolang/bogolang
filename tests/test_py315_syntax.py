"""The syntax of Python 3.15 compared in full with what Bogolang reads (DESIGN.md 73.2).

1. Every form. FORMS holds one small snippet for each form of the grammar: every statement,
   every operator, every kind of parameter, comprehension, pattern, string prefix, number form,
   and the new forms of 3.12 to 3.15 (PEP 695, 696, 701, 750, 758, 765, 798, 810). Each is read
   by the front (parser.parse, then writer.write) at the top of a file (as the shell reads it)
   and inside main (as a program holds it): no mistake, the same text back, the same tree.
2. The words of section 8 are plain names elsewhere (8.0.1): each word in each place a name
   may stand.
3. Complete. Every concrete node class of the running Python's ast module stands in the tree
   of at least one snippet, or in NOT_MADE with its reason. A newer Python that adds a node
   fails here until a snippet shows it.
4. The check. A few programs hold many forms each and must pass `bogo check --json`; one
   program per refused form shows the message and the rule of docs/language-reference.md.

The three faults this file found (DESIGN.md 78.1) are cured. Their tests stay, under the names
FAULT_FORMS, WATCH_FAULT and FAULTS, and now pass. A new fault would be written as the contract
wants it and marked xfail(strict=True).
"""

from __future__ import annotations

import ast
import functools
import json
import sys
import tempfile
import warnings
from pathlib import Path

import pytest

from bogolang.parser import parse
from bogolang.writer import write
from conftest import in_main
from test_conformance import bogo

pytestmark = pytest.mark.skipif(sys.version_info < (3, 15), reason="the forms are those of Python 3.15")

FORMS: dict[str, str] = {
    # statements
    "assign": "a = 1\n",
    "assign-chain": "a = b = 1\n",
    "assign-tuple": "a, b = 1, 2\n",
    "assign-list-target": "[a, b] = 1, 2\n",
    "assign-star-target": "a, *b = [1, 2, 3]\n",
    "assign-attr-sub": "o.x = 1\no[0] = 2\no[1:2] = []\n",
    "annassign": "a: int\nb: int = 1\n(c): int = 2\no.x: int = 3\no[0]: int = 4\n",
    "augassign-all": "a += 1\na -= 1\na *= 1\na /= 1\na //= 1\na %= 1\na **= 1\na @= m\na <<= 1\na >>= 1\na |= 1\na &= 1\na ^= 1\n",
    "expr-stmt": "f(1)\n",
    "pass": "pass\n",
    "ellipsis-stmt": "...\n",
    "del": "del a, b[0], c.d, e[1:2]\n",
    "assert": "assert a\nassert a, 'message'\n",
    "raise": "def f():\n    raise\n\ndef g():\n    raise ValueError('x') from None\n\ndef h():\n    raise ValueError from e\n",
    "return-yield": "def f():\n    return\n\ndef g():\n    return 1, 2\n\ndef h():\n    yield\n    yield 1\n    x = yield 2\n    yield from range(3)\n    return 3\n",
    "global-nonlocal": "def f():\n    global a, b\n    a = 1\n\ndef g():\n    x = 1\n    def h():\n        nonlocal x\n        x = 2\n    h()\n",
    "import": "import os\nimport os.path\nimport os.path as p, sys\n",
    "import-from": "from os import path\nfrom os import (path as p, sep,)\n",
    "import-relative": "from . import x\nfrom .. import y\nfrom .a.b import c\n",
    # control flow
    "if-elif-else": "if a:\n    pass\nelif b:\n    pass\nelse:\n    pass\n",
    "if-one-line": "if a: b = 1\n",
    "tabs": "if a:\n\tb = 1\n",
    "while-else": "while a:\n    break\nelse:\n    pass\n",
    "for-else": "for x in xs:\n    continue\nelse:\n    pass\n",
    "for-targets": "for a, (b, *c) in xs:\n    pass\nfor o.x in xs:\n    pass\nfor o[0] in xs:\n    pass\n",
    "try-full": ("try:\n    pass\nexcept ValueError:\n    pass\nexcept (KeyError, IndexError) as e:\n    pass\n"
                 "except:\n    pass\nelse:\n    pass\nfinally:\n    pass\n"),
    "try-finally": "try:\n    pass\nfinally:\n    pass\n",
    "try-star": "try:\n    pass\nexcept* ValueError:\n    pass\nexcept* (KeyError, IndexError) as e:\n    pass\n",
    "except-no-brackets": "try:\n    pass\nexcept KeyError, IndexError:\n    pass\n",  # PEP 758
    "except-star-no-brackets": "try:\n    pass\nexcept* KeyError, IndexError:\n    pass\n",
    "finally-control": ("def f():\n    for x in xs:\n        try:\n            pass\n        finally:\n            continue\n"
                        "    try:\n        pass\n    finally:\n        return 1\n"),  # PEP 765: a warning of Python
    "with": "with a:\n    pass\nwith a as b, c as d:\n    pass\nwith a as (b, c):\n    pass\n",
    "with-brackets": "with (\n    a as b,\n    c as d,\n):\n    pass\nwith (a, c):\n    pass\n",
    "match-patterns": (
        "match v:\n"
        "    case 1 | 2 | -3 | 1.5 | 1+2j | 'a' 'b' | b'x':\n        pass\n"
        "    case None | True | False:\n        pass\n"
        "    case [a, *rest]:\n        pass\n"
        "    case (a, b, *_):\n        pass\n"
        "    case {'k': x, 1: y, **others}:\n        pass\n"
        "    case Point(1, y=0) | Point():\n        pass\n"
        "    case Color.RED:\n        pass\n"
        "    case (1 | 2) as n if n > 0:\n        pass\n"
        "    case str() as s:\n        pass\n"
        "    case x:\n        pass\n"
        "match v:\n    case _:\n        pass\n"),
    "match-subject-tuple": "match a, b:\n    case _:\n        pass\n",
    # functions and classes
    "def-params": "def f(a, b=1, /, c=2, *args, d, e=3, **kw):\n    pass\n",
    "def-posonly": "def f(a, /):\n    pass\n",
    "def-kwonly": "def f(*, a, b=1):\n    pass\n",
    "def-annotations": "def f(a: int, *args: str, b: int = 1, **kw: float) -> None:\n    pass\n",
    "def-star-annotation": "def f(*args: *Ts):\n    pass\n",
    "def-one-line": "def f(): return 1\n",
    "def-generic": "def f[T, *Ts, **P](a: T) -> T:\n    return a\n",
    "def-generic-bound": "def f[T: int, U: (int, str)](a: T, b: U) -> T:\n    return a\n",
    "def-generic-default": "def f[T = int, *Ts = *tuple[int], **P = [int]]():\n    pass\n",  # PEP 696
    "decorators": "@d.e\n@d\n@d(1)\n@d[0]\n@(lambda f: f)\n@a if b else c\ndef f():\n    pass\n",
    "class": "class A:\n    pass\n",
    "class-bases": "class A(B, C, metaclass=M, flag=True):\n    x = 1\n",
    "class-generic": "class A[S, T: int = int, *Ts = *tuple[int], **P = [int]](B[T]):\n    pass\n",
    "class-decorated": "@dataclass(frozen=True)\nclass A:\n    x: int = 1\n",
    "type-alias": "type A = int\ntype B[T] = list[T]\ntype C[T = str] = dict[str, T]\n",
    "async": (
        "async def f():\n"
        "    await g()\n"
        "    async for x in y:\n        pass\n"
        "    else:\n        pass\n"
        "    async with a as b, c:\n        pass\n"
        "    r = [x async for x in y if await x]\n"
        "    s = [await x for x in z]\n"
        "    t = (x async for x in y)\n"
        "    return r, s, t\n"),
    "async-generator": "async def f():\n    yield 1\n",
    "lambda": "f = lambda: 0\ng = lambda a, b=1, /, c=2, *args, d, e=3, **kw: a\nh = lambda *, k: k\n",
    # expressions
    "binops": "x = a + b - c * d / e // f % g ** h @ i << j >> k | l & m ^ n\n",
    "unary": "x = -a, +b, ~c, not d\n",
    "boolops": "x = a and b or c and not d\n",
    "compare-all": "x = a < b <= c > d >= e == f != g in h not in i is j is not k\n",
    "ifexp": "x = a if b else c\n",
    "walrus": "if (n := len(a)) > 3:\n    pass\nx = [y for z in a if (y := z)]\nf(x := 1)\n",
    "call-forms": "f(a, *b, c=1, **d)\nf(*a, *b, **c, **d)\nf(x for x in y)\nf(a)(b)[c].d\n",
    "attribute-subscript": "x = a.b.c[0][1, 2]\n",
    "slices": "x = a[1:2], a[1:2:3], a[::2], a[:], a[1:], a[:2], a[a:b:c], a[1:2, 3:4], a[..., 0], a[-1:]\n",
    "subscript-star": "x = a[*b]\ny = a[1, *b]\nz: tuple[*Ts]\n",
    "displays": "x = [1, 2], (1, 2), (1,), (), {1, 2}, {1: 2, 'a': 3}, {}, [], {0:1}\n",
    "displays-unpack": "x = [*a, *b], (*a, 1), {*a, *b}, {**a, 'k': 1, **b}\n",
    "comprehensions": "x = [a for a in b], {a for a in b}, {a: c for a, c in d}, (a for a in b)\ny = [a for b in c if b if not b for a in b]\n",
    "comprehension-unpack": "x = [*a for a in b], {*a for a in b}, {**d for d in e}, (*a for a in b)\n",  # PEP 798
    "starred-expr": "x = *a, *b\nprint(*a)\n",
    "yield-expr": "def f():\n    x = yield\n    y = (yield 1)\n    z = yield from g()\n",
    "await-expr": "async def f():\n    return await a + (await b)\n",
    # constants and literals
    "numbers": ("x = 0, 1, 10, 0x1F, 0X1f, 0o17, 0O17, 0b101, 0B1, 1_000, 0_0, 00, 1.5, 1., .5, 1e5, 1E5, 1e-3, "
                "1.5e+3, 1_0.0_1, 3j, 3J, 1.5j, 1e3j, 1.j, 0xdB, 0xBad, 0x1e5, 1_000.5, 1E+5j\n"),
    "number-then-keyword": "x = 1if a else 2\ny = [0for z in w]\nv = 1or 2\nu = 1in a\n",  # a warning of Python
    "number-attribute": "x = 1 .real, 1..real, 1.5.hex(), 0x1F.bit_length()\n",
    "strings": "x = 'a', \"b\", '''c''', \"\"\"d\"\"\", r'\\d', R'\\d', u'e', U'e', b'f', B'f', rb'g', bR'g', Rb'g', BR'g'\n",
    "string-concat": "x = 'a' 'b' \"c\"\ny = b'a' b'b'\nz = ('a'\n     'b')\n",
    "string-escapes": "x = 'a\\nb\\t\\x41\\u00e9\\N{BULLET}\\\\'\n",
    "constants": "x = None, True, False, ..., Ellipsis\n",
    "fstring-basic": "x = f'{a}', F'{a}', rf'{a}\\d', fR'{a}', f'{{a}}', f''\n",
    "fstring-conversion-format": "x = f'{a!r}', f'{a!s}', f'{a!a}', f'{a:>10}', f'{a!r:>10}', f'{a:{w}.{p}}', f'{a:{w}}'\n",
    "fstring-format-like-literals": ("x = f'{a:10s}', f'{a:5d}', f'{a:>8d}', f'{a:.2f}', f'{a:%H:%M:%S}', "
                                     "f'{a:192.0.2.10}', f'{a:5min}', f'{a:{w}d}', f'{x:00:1a:2b:3c:4d:5e}', "
                                     "f'{a!r:1:2:3:4}'\n"),
    "fstring-format-walrus-like": "x = f'{a:=10}', f'{a:=^10}'\n",
    "fstring-debug": "x = f'{a=}', f'{a = }', f'{a=!r}', f'{a=:>5}'\n",
    "fstring-nested-quotes": "x = f'{d['k']}', f\"{d[\"k\"]}\", f'{f'{a}'}', f'{\"\\n\".join(a)}'\n",  # PEP 701
    "fstring-in-brackets": "x = f'{a[1:2]}', f'{ {0:1}[0] }', f'{(lambda b: b)(1)}', f'{(y := 1)}', f'{a if b else c}', f'{a[1:]:>5}'\n",
    "fstring-multiline": "x = f'''{\n    a  # a comment\n    + b\n}'''\ny = f\"\"\"line\n{a}\n\"\"\"\n",
    "tstring": "x = t'{a}', T'{a!r:>5}', t'{a=}', rt'{a}\\d', tr'{a}', t'{a:10s}', t'{t'{a}'}', t'''{a}'''\n",  # PEP 750
    "line-continuation": "x = 1 + \\\n    2\nif a and \\\n        b:\n    pass\n",
    "semicolons": "a = 1; b = 2; f(a)\n",
    "comments": "a = 1  # a comment\n# a line\n",
    "type-ignore": "a = f()  # type: ignore\n",
    "unicode-names": "café = 1\nΔ = café\n",
    "soft-keywords-as-names": "match = 1\ncase = 2\ntype = 3\n_ = 4\nlazy = 5\nprint(match, case, type, _, lazy)\nmatch.x = 1\ntype(x)\n",
    # Python allows these at the top of a module only
    "future-import": "from __future__ import annotations\n",
    "star-import": "from os import *\n",
    "lazy-import": "lazy import json\nlazy import os.path as p\nlazy from os import path, sep\nlazy from . import x\n",  # PEP 810
}
TOP_ONLY = {"future-import", "star-import", "lazy-import"}

# Cured faults (DESIGN.md 78.1, fault 1): a valid form the front once read otherwise. The contract: read
# with no mistake, like the others. The second text of each entry says what the front said before.
FAULT_FORMS: dict[str, tuple[str, str]] = {
    "fstring-format-colons": ("x = f'{a:1:2:3:4}', t'{a:1:2:3}', f'{a:0:0:0:0}'\n",
                              "2.3.2: the format part is not read, yet a:1:2:3:4 is taken for a MAC"),
}

# Node classes no snippet can show, with the reason.
NOT_MADE = {
    "AugLoad": "kept for old code; the parser never makes it",
    "AugStore": "kept for old code; the parser never makes it",
    "Param": "kept for old code; the parser never makes it",
    "Suite": "kept for old code; the parser never makes it",
    "Index": "kept for old code since 3.9; the parser never makes it",
    "ExtSlice": "kept for old code since 3.9; the parser never makes it",
    "Expression": "the root of mode eval, not of a file",
    "Interactive": "the root of mode single, not of a file",
    "FunctionType": "the root of mode func_type, not of a file",
}

WORDS = ("where", "parallel", "every", "until", "timeout", "watch", "alert", "when", "change", "rule",
         "on", "wait", "retry", "only", "between", "apply", "rollback", "verify", "per", "revert_after",
         "edition", "syslog", "trap", "netflow", "port", "address", "matching")

WORD_FORMS = (
    "W = 1\n", "x = W + 1\n", "W: int = 2\n", "W[0]: int = 2\n", "W.a: int = 2\n", "def W(): ...\n",
    "class W: ...\n", "W(1)\n", "W (1)\n", "W[0]\n", "W[1:2:3]\n", "W.x = 1\n", "W, y = 1, 2\n",
    "for W in xs: pass\n", "for x in W: pass\n", "for x in xs: W = 1\n", "x = W if c else d\n",
    "W if c else d\n", "W and x\n", "W or x\n", "W is None\n", "W is not None\n", "W in xs\n",
    "W not in xs\n", "not W\n", "x = -W\n", "x = W - 3\n", "W - 3\n", "W += 1\n", "del W\n",
    "with a as W: pass\n", "lambda W: W\n", "@W\ndef f(): ...\n", "print(W)\n", "x = {W: 1}\n",
    "x = [W for W in xs if W]\n", "x = [y for y in W]\n", "x = [y for y in xs if y == W]\n",
    "match W:\n    case W:\n        pass\n", "W = lambda: 0\n", "W: int\n", "W = every = 1\n",
    "x = f'{W}'\n", "W\n", "W;\n", "W = 1; W\n", "x = a[W:W:W]\n", "f(W=1)\n", "def f(*, W=1): ...\n",
)
# A cured fault (DESIGN.md 78.1, fault 2): the line was read as a watch statement. The contract
# (8.0.1): watch is an ordinary name here.
WATCH_FAULT = ("W if c else d\n", "W and x\n", "W or x\n", "W is None\n", "W is not None\n", "W in xs\n",
               "W not in xs\n")


def compiles(text: str) -> bool:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # 1if, return in finally: Python warns and accepts
        try:
            compile(text, "form", "exec")
        except SyntaxError:
            return False
    return True


def as_python(program: str) -> str:
    """The Python of a program made by in_main: the edition line is a blank line."""
    return program.replace("edition 2027\n", "\n", 1)


def read_back(source: str, shell: bool) -> list[str]:
    """What is wrong when the front reads a Python text: mistakes, another text, another tree."""
    f = parse(source, shell=shell)
    wrong = [f"mistake: {m.message} (line {m.line})" for m in f.errors]
    text = write(f).text
    python = source if shell else as_python(source)
    if text != python:
        wrong.append(f"another text: {text!r}")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if ast.dump(ast.parse(text)) != ast.dump(ast.parse(python)):
            wrong.append("another tree")
    return wrong


@pytest.mark.parametrize("name", sorted(FORMS))
def test_the_snippet_is_python(name: str) -> None:
    assert compiles(FORMS[name]), name
    assert compiles(as_python(in_main(FORMS[name]))) != (name in TOP_ONLY), name


@pytest.mark.parametrize("name,place", [(n, p) for n in sorted(FORMS) for p in ("top", "main") if not (p == "main" and n in TOP_ONLY)])
def test_python_as_it_is(name: str, place: str) -> None:
    source = FORMS[name] if place == "top" else in_main(FORMS[name])
    assert read_back(source, shell=place == "top") == []


@pytest.mark.parametrize("name", sorted(FAULT_FORMS))
def test_python_as_it_is_fault(name: str) -> None:
    snippet = FAULT_FORMS[name][0]
    assert compiles(snippet)
    assert read_back(snippet, shell=True) == [] and read_back(in_main(snippet), shell=False) == []


@pytest.mark.parametrize("word", WORDS)
def test_a_word_is_a_plain_name(word: str) -> None:
    """8.0.1: a word of a statement is an ordinary name anywhere but its own place."""
    wrong = []
    for form in WORD_FORMS:
        if word == "watch" and form in WATCH_FAULT:
            continue
        snippet = form.replace("W", word)
        assert compiles(snippet), snippet
        for source, shell in ((snippet, True), (in_main(snippet), False)):
            if found := read_back(source, shell):
                wrong.append(f"{snippet!r}: {found}")
    assert wrong == []


@pytest.mark.parametrize("form", WATCH_FAULT)
def test_watch_before_an_operator_word_is_a_name(form: str) -> None:
    snippet = form.replace("W", "watch")
    assert compiles(snippet)
    assert read_back(snippet, shell=True) == [] and read_back(in_main(snippet), shell=False) == []


def test_every_node_of_this_python_is_shown() -> None:
    def subclasses(c: type) -> list[type]:
        return [s for k in c.__subclasses__() for s in (k, *subclasses(k))]

    concrete = {c.__name__ for c in subclasses(ast.AST) if c.__module__ == "ast" and not c.__subclasses__()}
    seen: set[str] = set()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for snippet in [*FORMS.values(), *(s for s, _ in FAULT_FORMS.values())]:
            seen |= {type(n).__name__ for n in ast.walk(ast.parse(snippet, type_comments=True))}
    assert sorted(concrete - seen - set(NOT_MADE)) == [], "a node of this Python has no snippet: add one to FORMS"
    assert sorted(set(NOT_MADE) - concrete) == [], "a node of NOT_MADE is gone from this Python: take it out"
    assert sorted(set(NOT_MADE) & seen) == [], "a node of NOT_MADE is made after all: take it out"


# The check. Each program is checked once, in a folder of its own, by `bogo check --json`.

def _q(text: str) -> str:
    return text.replace("QQQ", '"""')


CLEAN: dict[str, str] = {
    "statements": _q(r"""edition 2027
QQQPython statements and expressions inside a method.QQQ
from __future__ import annotations

import dataclasses
lazy import json
lazy from os import sep
from os.path import *


@dataclasses.dataclass
class Point:
    x: int
    y: int = 0


class Statements:
    @staticmethod
    def main(args: list[str]) -> None:
        a = 1; b = 2; c = a + b
        a = b = 3
        a, b = b, a
        [d, e] = 4, 5
        first, *rest = [1, 2, 3]
        p = Point(1)
        p.x = 2
        nums: list[int] = [1, 2, 3, 4]
        nums[0] = 9
        nums[1:2] = []
        (h): int = 1
        n = 10
        n += 1; n -= 1; n *= 2; n //= 2; n %= 7; n **= 2; n <<= 1; n >>= 1; n |= 1; n &= 7; n ^= 2
        f = 1.0
        f /= 2
        f = a + b - c * d / e // 2 % 3 ** 2 + (a << 1) + (b >> 1) + (a | b) + (a & b) + (a ^ b)
        g = -a + +b + ~c
        ok = not (a < b <= c > d >= e == a != b) and a in nums or b not in nums
        same = p is p and p is not None
        pick = a if ok else b
        if (size := len(nums)) > 3:
            print(size)
        found = [y for z in nums if (y := z) > 1]
        total = 1 + \
            2
        x0 = nums[1:2], nums[1:2:1], nums[::2], nums[:], nums[1:], nums[:2], nums[a:b:c], nums[-1:]
        grid = {(1, 2): "a"}
        print(grid[1, 2])
        tuples = (1, 2), (1,), ()
        sets = {1, 2}, {*nums, *nums}
        maps = {1: 2}, {0:1}, {**{"k": 1}, "j": 2}
        lists = [*nums, *nums], [1, 2]
        comps = [i for i in nums], {i for i in nums}, {i: i for i in nums}, sum(i for i in nums)
        nested = [i for j in [nums] if j if not False for i in j]
        rows = [[1, 2], [3]]
        flat = [*r for r in rows], {*r for r in rows}, {**m for m in [{"a": 1}]}, list(*r for r in rows)
        star = *nums, *nums
        print(*nums, sep=",")
        numbers = (0, 1, 10, 0x1F, 0X1f, 0o17, 0O17, 0b101, 0B1, 1_000, 0_0, 00, 1.5, 1., .5, 1e5, 1E5, 1e-3,
                   1.5e+3, 1_0.0_1, 3j, 3J, 1.5j, 1e3j, 1.j, 1 .real, 1..real, 0x1F.bit_length(), 0xdB, 0xBad)
        texts = ('a', "b", '''c''', QQQdQQQ, r'\d', R'\d', u'e', U'e', 'a' 'b', 'a\n\t\x41\u00e9\N{BULLET}\\')
        raw = (b'f', B'f', rb'g', bR'g', Rb'g', BR'g', b'a' b'b')
        consts = (None, True, False, ..., Ellipsis)
        café = 1
        del nums[0], p.y
        del café
        assert ok or True
        assert ok or True, "message"
        while a > 100:
            break
        else:
            pass
        for i in nums:
            continue
        else:
            pass
        for k, (v, *w) in [(1, (2, 3))]:
            print(k, v, w)
        if a: print(a)
        if a and \
                b:
            pass
        elif b:
            pass
        else:
            pass
        try:
            pass
        except ValueError:
            pass
        except (KeyError, IndexError) as err:
            print(err)
        except:
            pass
        else:
            pass
        finally:
            pass
        try:
            pass
        except* ValueError:
            pass
        except* (KeyError, IndexError) as group:
            print(group)
        try:
            pass
        except KeyError, IndexError:
            pass
        try:
            pass
        except* KeyError, IndexError:
            pass
        try:
            raise ValueError("x") from None
        except ValueError as problem:
            print(problem)
        with open(__file__) as one, open(__file__) as two:
            print(one, two)
        with (
            open(__file__) as one,
            open(__file__) as two,
        ):
            pass
        value: object = p
        match value:
            case 1 | 2 | -3 | 1.5 | 1+2j | 'a' 'b' | b'x':
                pass
            case None | True | False:
                pass
            case [m, *more]:
                print(m, more)
            case (m, n2, *_):
                print(m, n2)
            case Point(1, y=0) | Point():
                pass
            case (1 | 2) as num if num > 0:
                print(num)
            case str() as s:
                print(s)
            case other:
                print(other)
        table: dict[str, int] = {'k': 1}
        match table:
            case {'k': m, 'j': n2, **others}:
                print(m, n2, others)
        match a, b:
            case _:
                pass
        print(a, b, c, d, e, first, rest, h, n, f, g, ok, same, pick, found, total, x0, tuples, sets, maps)
        print(lists, comps, nested, flat, star, numbers, texts, raw, consts, json.dumps(1), sep, curdir)
"""),
    "shapes": _q(r"""edition 2027
QQQMethods, classes, generics, async and generators.QQQ
import asyncio
import functools
from collections.abc import AsyncIterator, Callable, Iterator


class Meta(type):
    pass


class Base:
    pass


class Tagged(Base, metaclass=Meta):
    QQQA describing text.QQQ
    count = 1
    size: int = 2
    label: str
    type Pair = tuple[int, int]
    ...
    pass

    def __init__(self, label: str) -> None:
        self.label = label

    class Inner:
        pass


class Box[T, *Ts, **P]:
    def __init__(self, item: T) -> None:
        self.item = item


class Bounded[T: int, U: (int, str) = int, *Ts = *tuple[int], **P = [int]]:
    pass


class Util:
    @staticmethod
    def keep[F](f: F) -> F:
        return f


class Shapes:
    pairs: Tagged.Pair = (1, 2)

    @staticmethod
    def params(a: int, b: int = 1, /, c: int = 2, *args: int, d: int, e: int = 3, **kw: str) -> int:
        return a + b + c + d + e + len(args) + len(kw)

    @staticmethod
    def only_positional(a: int, /) -> int: return a

    @staticmethod
    def only_keyword(*, a: int, b: int = 1) -> int:
        return a + b

    @staticmethod
    def first[T](items: list[T]) -> T:
        return items[0]

    @staticmethod
    def pick[T: (int, str)](a: T, b: T) -> T:
        return a

    @classmethod
    def make(cls) -> Shapes:
        return cls()

    @property
    def name(self) -> str:
        return "shape"

    @staticmethod
    @functools.wraps(print)
    def called(n: int) -> int:
        return n

    @Util.keep
    @(Util.keep if True else Util.keep)
    @staticmethod
    def decorated() -> int:
        return 1

    @staticmethod
    def numbers() -> Iterator[int]:
        yield 1
        got = yield 2
        print(got)
        yield from range(3)

    @staticmethod
    async def ticks() -> AsyncIterator[int]:
        yield 1

    @staticmethod
    async def run() -> int:
        await asyncio.sleep(0)
        async for t in Shapes.ticks():
            print(t)
        else:
            pass
        lock = asyncio.Lock()
        async with lock:
            pass
        r = [t async for t in Shapes.ticks() if t]
        s = [await asyncio.sleep(0, i) for i in [1, 2]]
        return len(r) + len(s) + await asyncio.sleep(0, 1)

    @staticmethod
    def main(args: list[str]) -> None:
        type Row = dict[str, int]
        row: Row = {"a": 1}
        total = 0

        def add(n: int) -> None:
            nonlocal total
            total += n

        add(1)
        twice: Callable[[int], int] = lambda n: n * 2
        zero: Callable[[], int] = lambda: 0
        alone: Callable[[int], int] = lambda a, /: a
        print(Shapes.params(1, 2, 3, 4, d=5, x="y"), Shapes.only_positional(1), Shapes.only_keyword(a=1))
        print(Shapes.first([1]), Shapes.pick(1, 2), Shapes.make().name, Shapes.called(1), Shapes.decorated())
        print(list(Shapes.numbers()), asyncio.run(Shapes.run()), row, total, twice(2), zero(), alone(1))
        print(Box(1).item, Bounded(), Tagged("x").label, Tagged.Inner(), Shapes.pairs)
"""),
    "texts": _q(r"""edition 2027
QQQf-strings and template strings.QQQ
from string.templatelib import Template


class Texts:
    @staticmethod
    def main(args: list[str]) -> None:
        a, w, p = 3.25, 10, 2
        name = "core"
        d = {"k": "v"}
        names = ["x", "y"]
        basic = (f'{a}', F'{a}', rf'{a}\d', fR'{a}', f'{{a}}', f'')
        conversions = (f'{a!r}', f'{a!s}', f'{a!a}', f'{a:>10}', f'{a!r:>10}', f'{a:{w}.{p}}', f'{a:{w}}')
        specs = (f'{name:10s}', f'{w:5d}', f'{w:>8d}', f'{a:.2f}', f'{w:{w}d}', f'{name:5min}', f'{a:192.0.2.10}')
        walrus_like = (f'{w:=10}', f'{w:=^10}')
        debug = (f'{a=}', f'{a = }', f'{a=!r}', f'{a=:>5}')
        quotes = (f'{d['k']}', f"{d["k"]}", f'{f'{a}'}', f'{"\n".join(names)}')
        brackets = (f'{names[0:1]}', f'{ {0: 1}[0] }', f'{(lambda b: b)(1)}', f'{(y := 1)}', f'{a if w else p}',
                    f'{names[1:]!s:>5}')
        multi = f'''{
            a  # a comment
            + w
        }'''
        more = fQQQline
{a}
QQQ
        temp: tuple[Template, ...] = (t'{a}', T'{a!r:>5}', t'{a=}', rt'{a}\d', tr'{a}', t'{name:10s}',
                                      t'''{a}''')
        print(basic, conversions, specs, walrus_like, debug, quotes, brackets, multi, more, y, temp)
"""),
    "words": _q(r"""edition 2027
QQQThe words of section 8, and the soft keywords, as plain names (8.0.1).QQQ


class Words:
    every: int = 3
    parallel = 2
    where: list[int] = [1, 2]

    @staticmethod
    def watch(x: int) -> int:
        return x

    @staticmethod
    def retry(until: int, timeout: int = 1, *, per: int = 0) -> int:
        return until + timeout + per

    @staticmethod
    def main(args: list[str]) -> None:
        where = [1, 2, 3]
        parallel: int = 2
        every = parallel + 1
        until, timeout = 1, 2
        alert = change = rule = 0
        wait = only = between = 4
        on: dict[str, int] = {"a": 1}
        apply, rollback, verify = "a", "b", "c"
        per = when = revert_after = 5
        syslog = trap = netflow = port = address = matching = 6
        edition = 2027
        match = case = lazy = _ = 7
        every += 1
        x = every - 3
        y = -every
        z = where[1:2:3], where[0:1], {where[0]:1}
        for parallel in where:
            print(parallel)
        for item in where: until = item
        picked = [w for w in where if w == every]
        inner = [where for where in [1]]
        s = Words.watch(1) if every else Words.retry(until, timeout=timeout, per=per)
        print(every and where, every or where, every is None, every in where, every not in where, not every)
        print(Words.watch(every), Words.watch (every), Words.every, Words.where[0], match, case, lazy, _)
        match every:
            case 4:
                pass
            case alert:
                print(alert)
        print(f'{every}', x, y, z, picked, inner, s, wait, only, between, on, apply, rollback, verify, when)
        print(revert_after, syslog, trap, netflow, port, address, matching, edition, change, rule)
"""),
}

_BODY = "this line cannot stand in the body of a class"
_TOP = "code must be inside a class"

# Refused forms whose refusal a rule of the reference states: (program, the errors (line, message), rule).
REFUSED: dict[str, tuple[str, set[tuple[int, str]], str]] = {
    "top": ("""edition 2027
from typing import TYPE_CHECKING
x = 1
type Alias = int
def helper() -> None:
    pass
if TYPE_CHECKING:
    import json
try:
    import json
except ImportError:
    pass
print(x)
@staticmethod
def deco() -> None:
    pass


class Top:
    pass
""", {(3, _TOP), (4, _TOP), (5, _TOP), (7, _TOP), (9, _TOP), (13, _TOP), (15, _TOP)}, "5.1.2"),
    "body": ("""edition 2027


class Body:
    count = 1
    count += 1
    if count:
        pass
    for i in [1]:
        pass
    import json
    print(count)
    del count
    "a second text"
    assert True
    with open("x"):
        pass
    try:
        pass
    except Exception:
        pass
    while False:
        pass
    match 1:
        case _:
            pass
    x, y = 1, 2
    z: int = 3
""", {(n, _BODY) for n in (6, 7, 9, 11, 12, 13, 14, 15, 16, 18, 22, 24)}, "5.2.2"),
    "nested": ("""edition 2027


class Nested:
    @staticmethod
    def main(args: list[str]) -> None:
        def inner(a):
            return a
        print(inner(1))
""", {(7, "this method has no types")}, "6.2"),
    "lam": ("""edition 2027


class Lam:
    @staticmethod
    def main(args: list[str]) -> None:
        f = lambda n: n
        print(f(1))
""", {(7, "the type of this value is unknown")}, "6.4"),
    "glob": ("""edition 2027


class Glob:
    @staticmethod
    def main(args: list[str]) -> None:
        global counter
        counter = 1
        print(counter)
""", {(8, "the name counter is not known here"), (9, "the name counter is not known here")}, "8.1.4"),
}

# Refused forms that no rule of the reference states, or with the type checker's own words: only
# the refusal and its line are tested here, the message waits for a ruling (see the report).
UNSTATED: dict[str, tuple[str, int]] = {
    "attr": ("""edition 2027


class Point:
    y: int = 0


class Attr:
    @staticmethod
    def main(args: list[str]) -> None:
        p = Point()
        p.y: int = 3
        print(p.y)
""", 12),
    "dots": ("""edition 2027
from collections.abc import Callable


class Dots:
    @staticmethod
    def main(args: list[str]) -> None:
        f: Callable[..., int] = len
        print(f(""))
""", 8),
    "rel": ("""edition 2027
from . import other


class Rel:
    @staticmethod
    def main(args: list[str]) -> None:
        print(other)
""", 2),
}

# Accepted: a form Python accepts with a warning of its own.
WARNED: dict[str, str] = {
    "fin": """edition 2027


class Fin:
    @staticmethod
    def value() -> int:
        try:
            pass
        finally:
            return 1

    @staticmethod
    def main(args: list[str]) -> None:
        print(Fin.value())
""",
    "numkw": """edition 2027


class Numkw:
    @staticmethod
    def main(args: list[str]) -> None:
        a = 1if args else 2
        b = [0for c in args]
        print(a, b)
""",
}

# Cured faults (DESIGN.md 78.1): the contract says these pass the check. The second text of each
# entry says what the check said before.
FAULTS: dict[str, tuple[str, str]] = {
    "watchname": ("""edition 2027


class Watchname:
    @staticmethod
    def main(args: list[str]) -> None:
        watch = len(args)
        watch and print(watch)
        watch if watch else print(0)
""", "8.0.1: watch is an ordinary name; the check says: watch needs every and a time"),
    "fmac": ("""edition 2027


class Fmac:
    @staticmethod
    def main(args: list[str]) -> None:
        a = 1
        print(f"{a:1:2:3:4}")
""", "2.3.2: the format part is not read; the check says: looks like a MAC address"),
}


@functools.cache
def check(name: str, program: str) -> tuple[int, list[dict[str, object]], str]:
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / f"{name}.bogo").write_text(program, encoding="utf-8")
        r = bogo(Path(tmp), "check", "--json", f"{name}.bogo")
    return r.returncode, [json.loads(line) for line in r.stdout.splitlines() if line.strip()], r.stderr


def errors(found: list[dict[str, object]]) -> set[tuple[object, object]]:
    return {(d["line"], d["message"]) for d in found if d["level"] == "error"}


@pytest.mark.parametrize("name", sorted(CLEAN))
def test_the_forms_pass_the_check(name: str) -> None:
    code, found, err = check(name, CLEAN[name])
    assert (code, found) == (0, []), err


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_a_refused_form_has_its_rule(name: str) -> None:
    program, wanted, rule = REFUSED[name]
    code, found, _ = check(name, program)
    assert code == 1 and errors(found) == wanted, rule


@pytest.mark.parametrize("name", sorted(UNSTATED))
def test_a_refusal_no_rule_states(name: str) -> None:
    program, line = UNSTATED[name]
    code, found, _ = check(name, program)
    assert code == 1 and line in {d["line"] for d in found if d["level"] == "error"}


@pytest.mark.parametrize("name", sorted(WARNED))
def test_a_form_python_warns_of_passes(name: str) -> None:
    # DESIGN.md 78.1: the check says Python's warning itself, as a warning at the line
    code, found, _ = check(name, WARNED[name])
    assert code == 0 and {d["level"] for d in found} <= {"warning"}, found


def test_a_warning_of_python_names_the_file() -> None:
    _, _, err = check("numkw", WARNED["numkw"])
    assert "<unknown>" not in err


@pytest.mark.parametrize("name", sorted(FAULTS))
def test_a_fault_of_the_check(name: str) -> None:
    code, found, _ = check(name, FAULTS[name][0])
    assert (code, found) == (0, [])
