"""DESIGN.md 87.5: the catalogue of wrong programs, each with the words the check must say.

One or more programs for each finding of the type check, the 60 of the survey of 2026-11-24
(c01 to c60, s01 to s15) and what part 4 added. A message must be the one expected, must hold
no word of the type checker, and must never be the form kept for what no catalogue foresaw
(`the type check refuses this line: ...`).

The programs of the type check are checked together, as one project in one run of the type
checker, so that this file stays small in memory. A program with a mistake of syntax stops
before the type checker, so each of those is checked alone.
"""
from __future__ import annotations

import re
import textwrap
from pathlib import Path

import pytest

from conftest import make_build, show
from test_messages import FORBIDDEN

from bogolang.checker import Build

# more words of the type checker than the list of 68.2, and the place of its cache
WORDS = re.compile(r"\b(?:overload|Any|variance|supertype|Liskov|mypy|Literal\[)|gen-check|\s\[[a-z][a-z-]*\]")
UNFORESEEN = "the type check refuses this line:"

Said = list[tuple[str, int, str, str]]  # (level, line, message, hint)

_T = "Test it first, for example:  if x is not None:"


def _t(name: str) -> str:
    """The hint of a value that may be None, with the name the check found (DESIGN.md 87.14)."""
    return _T.replace(" x ", f" {name} ")

_UNKNOWN = ("It comes from code that has no types. Give it a type on the line where it enters,\n"
            "for example:  count: int = ...")
_REPLACES = ("A method with the name of a method of the class it is made from replaces it, and must fit wherever "
             "that one is used.\nGive it the same types, or another name.")
_TYPE_HERE = "Write a type here, such as int, str or IP."
_ANY = ("Every value has a known type. Write each type in full: a function type lists the types of its inputs.\n"
        "An object of a package with no types is declared Untyped.")
_SAME_KIND = "Compare two values of the same kind."
_FIXED = "A value declared Final is set once. Make a new object, or use a name of your own."
_READ_ONLY = "Make a new value in its place."
_TWICE = "Give it another name, or remove one of the two."
_IGNORE = ("this # type: ignore is not needed: the check finds nothing to ignore here", "Remove the comment.")
_YIELD = ("a method with yield gives back an Iterator",
          "Declare it, for example  -> Iterator[int]\nwith  from collections.abc import Iterator  at the top of the file.")

# name: (mistake, top of the file, body of main, other methods of Main, what is said)
CASES: dict[str, tuple[str, str, str, str, Said]] = {
    "c01": ("len(5)", "", "print(len(5))", "", [("error", 11, "len() wants a Sized for argument 1, got an int", "")]),
    "c02": ("own method, wrong argument", "", "Main.f('a')", "",
            [("error", 11, "f() wants an int for argument 1, got a str", "")]),
    "c03": ("too many arguments", "", "Main.f(1, 2)", "", [("error", 11, "f() is given too many values", "")]),
    "c04": ("missing argument", "", "Main.f()", "", [("error", 11, "f() needs a value for x", "")]),
    "c05": ("unknown keyword", "", "Main.f(y=1)", "", [("error", 11, "f() has no parameter named y", "")]),
    "c06": ("a str from -> int", "", "pass", "    @staticmethod\n    def g() -> int:\n        return 'a'\n",
            [("error", 11, "the method must give back an int, but this line gives back a str", "")]),
    "c07": ("x: int = 'a'", "", "x: int = 'a'", "",
            [("error", 11, "this value is a str, but the variable is declared as int", "")]),
    "c08": ("'a'.foo()", "", "'a'.foo()", "", [("error", 11, "str has no .foo", "")]),
    "c09": ("s.upper() on str | None", "", "s: str | None = None if args else 'a'\nprint(s.upper())", "",
            [("error", 12, "this value may be None, and None has no .upper", _t("s"))]),
    "c10": ("1 + 'a'", "", "print(1 + 'a')", "", [("error", 11, "cannot use + between int and str", "")]),
    "c11": ("-n, n: int | None", "", "n: int | None = None if args else 1\nprint(-n)", "",
            [("error", 12, "cannot use - with a value that may be None", _t("n"))]),
    "c12": ("+n", "", "n: int | None = None if args else 1\nprint(+n)", "",
            [("error", 12, "cannot use + with a value that may be None", _t("n"))]),
    "c13": ("~n", "", "n: int | None = None if args else 1\nprint(~n)", "",
            [("error", 12, "cannot use ~ with a value that may be None", _t("n"))]),
    "c14": ("n + 1", "", "n: int | None = None if args else 1\nprint(n + 1)", "",
            [("error", 12, "cannot use + with a value that may be None", _t("n") + "\nThe left side is int or None.")]),
    "c15": ("1 + n", "", "n: int | None = None if args else 1\nprint(1 + n)", "",
            [("error", 12, "cannot use + with a value that may be None", _t("n") + "\nThe right side is int or None.")]),
    "c16": ("n ** 2", "", "n: int | None = None if args else 1\nprint(n ** 2)", "",
            [("error", 12, "cannot use ** with a value that may be None", _t("n") + "\nThe left side is int or None.")]),
    "c17": ("n & 1", "", "n: int | None = None if args else 1\nprint(n & 1)", "",
            [("error", 12, "cannot use & with a value that may be None", _t("n") + "\nThe left side is int or None.")]),
    "c18": ("n << 1", "", "n: int | None = None if args else 1\nprint(n << 1)", "",
            [("error", 12, "cannot use << with a value that may be None", _t("n") + "\nThe left side is int or None.")]),
    "c19": ("n < 3", "", "n: int | None = None if args else 1\nprint(n < 3)", "",
            [("error", 12, "cannot compare a value that may be None",
              "Test it first, for example:  if x is not None and x <= limit\nThe left side is int or None.")]),
    "c20": ("n += 1", "", "n: int | None = None if args else 1\nn += 1", "",
            [("error", 12, "cannot use + with a value that may be None", _t("n") + "\nThe left side is int or None.")]),
    "c21": ("abs(n)", "", "n: int | None = None if args else 1\nprint(abs(n))", "",
            [("error", 12, "abs() cannot take a value that may be None for argument 1", _t("n"))]),
    "c22": ("xs['a'] on list[int]", "", "xs: list[int] = [1]\nprint(xs['a'])", "",
            [("error", 12, "a list cannot take a str in [ ]",
              "What works:\n    list[int] gives int\n    list[a:b] gives list[int]")]),
    "c23": ("d[1] on dict[str, int]", "", "d: dict[str, int] = {}\nprint(d[1])", "",
            [("error", 12, "a dict[str, int] takes a str in [ ], got an int", "")]),
    "c24": ("a method that changes the result of the one it replaces",
            "class A:\n    def f(self) -> int:\n        return 1\n\n\nclass B(A):\n    def f(self) -> str:\n        return 'a'\n",
            "pass", "", [("error", 8, "f gives back a str, but the f of A that it replaces gives back an int", _REPLACES)]),
    "c25": ("Callable[..., int] (6.9)", "from collections.abc import Callable\n", "pass",
            "    @staticmethod\n    def run(f: Callable[..., int]) -> int:\n        return f()\n",
            [("error", 11, "a type that takes any value cannot be written", _ANY)]),
    "c26": ("def h(x) with no types", "", "pass", "    @staticmethod\n    def h(x):\n        return x\n",
            [("error", 10, "this method has no types",
              "Give each parameter a type and say what it gives back, for example:  def f(count: int) -> int:")]),
    "c27": ("xs = []", "", "xs = []\nprint(xs)", "",
            [("error", 11, "xs needs a type", "For example:  xs: list[<type>] = ..."),
             ("error", 12, "the type of this value is unknown", _UNKNOWN)]),
    "c28": ("print(foo)", "", "print(foo)", "", [("error", 11, "the name foo is not known here", "")]),
    "c29": ("round('a')", "", "print(round('a'))", "", [("error", 11, "round() cannot take a str", "")]),
    "c30": ("an abstract class made",
            "from abc import ABC, abstractmethod\n\n\nclass Base(ABC):\n    @abstractmethod\n    def f(self) -> int: ...\n",
            "b = Base()\nprint(b)", "",
            [("error", 17, "an object of Base cannot be made: Base does not write its method f",
              "Base marks it @abstractmethod. Make an object of a class made from Base that writes it.")]),
    "c31": ("a function as a type", "", "pass", "    @staticmethod\n    def k(x: len) -> None:\n        pass\n",
            [("error", 10, "len is a function, not a type", _TYPE_HERE)]),
    "c32": ("xs: list = []", "", "xs: list = []\nprint(xs)", "",
            [("error", 11, "list needs the types it holds, in brackets", "For example:  list[int]"),
             ("error", 12, "the type of this value is unknown", _UNKNOWN)]),
    "c33": ("list[int, str]", "", "xs: list[int, str] = []\nprint(xs)", "",
            [("error", 11, "list takes 1 type in brackets, but 2 are given", "For example:  list[int]"),
             ("error", 12, "the type of this value is unknown", _UNKNOWN)]),
    "c34": ("return json.loads", "import json\n", "pass",
            "    @staticmethod\n    def j() -> int:\n        return json.loads('1')\n",
            [("error", 12, "the type of this value is unknown", _UNKNOWN)]),
    "c35": ("unreachable code (passes)", "", "x: int = 1\nif isinstance(x, str):\n    print('never')", "", []),
    "c36": ("if f: (a function)", "", "if Main.f:\n    print('x')", "",
            [("error", 11, "f is a function, and a function is always true here", "Call it: write  f()")]),
    "c37": ("global in a method (6.9)", "", "global count\ncount = 1\nprint(count)", "",
            [("error", 12, "the name count is not known here", ""), ("error", 13, "the name count is not known here", "")]),
    "c38": ("p.y: int = 3 (6.9)", "class P:\n    def __init__(self) -> None:\n        self.y = 0\n", "p = P()\np.y: int = 3",
            "", [("error", 15, "a type can be written on an attribute of self only",
                  "Leave out the type here. The type of a field is written in its class.")]),
    "c39": ("1 == '1'", "", "print(1 == '1')", "",
            [("error", 11, "this is always False: an int is never equal to a str", _SAME_KIND)]),
    "c40": ("d is r", "", "d: Duration = 5min\nr: Rate = 20Mbps\nprint(d is r)", "",
            [("error", 13, "a Duration and a Rate are never the same object",
              "is asks whether two names hold one object. To compare two values, use == between values of the same kind.")]),
    "c41": ("x = print('a') (passes)", "", "x = print('a')", "", []),
    "c42": ("s += 1, s: str", "", "s: str = ''\ns += 1", "", [("error", 12, "cannot use + between str and int", "")]),
    "c43": ("[str(i) ...] as list[int]", "", "xs: list[int] = [str(i) for i in range(3)]", "",
            [("error", 11, "this comprehension makes str items, but the list holds int", "")]),
    "c44": ("r.value = 3.0 (Final)", "", "r: Rate = 20Mbps\nr.value = 3.0", "",
            [("error", 12, "value is fixed: it cannot be given a new value", _FIXED)]),
    "c45": ("r.to = 5 (a method)", "", "r: Rate = 20Mbps\nr.to = 5", "",
            [("error", 12, "a method cannot be given a new value", ""),
             ("error", 12, "this value is an int, but this name holds a function", "")]),
    "c46": ("-> int with a body of ...", "", "pass", "    def e(self) -> int: ...\n",
            [("error", 9, "this method does not always give back a value",
              "Every way through it must end with a return, or declare it  -> ... | None")]),
    "c47": ("bytes in an f-string", "", "b: bytes = b'a'\nprint(f'{b}')", "",
            [("error", 12, "these bytes would show in the text as b'...'",
              "Turn them into a text first, for example  data.decode()\nor write  {data!r}  to show them as they are.")]),
    "c48": ("a method written twice", "", "pass", "    @staticmethod\n    def f(x: int) -> None:\n        pass\n",
            [("error", 9, "f is already defined on line 5", _TWICE)]),
    "c49": ("a # type: ignore that is not needed", "", "x: int = 1  # type: ignore", "", [("error", 11, *_IGNORE)]),
    "c50": ("a method with no self", "", "pass", "    def noself() -> None:\n        pass\n",
            [("error", 9, "this method has no self",
              "A method of an object takes self first:  def f(self) -> None:\n"
              "A method of the class itself is marked @staticmethod.")]),
    "c51": ("{5min: 1}.get(20Mbps)", "", "print({5min: 1}.get(20Mbps))", "",
            [("error", 11, "get() of a dict cannot take a Rate", "")]),
    "c52": ("sorted(xs, key=5)", "", "xs: list[int] = [1]\nprint(sorted(xs, key=5))", "",
            [("error", 12, "sorted() cannot take a list[int] and an int", "")]),
    "c53": ("a result that is not callable", "", "n: int = 5\nprint(n())", "",
            [("error", 12, "an int cannot be called", "Only a function or a class is called with brackets.")]),
    "c54": ("str * str", "", "print('a' * 'b')", "", [("error", 11, "cannot use * between str and str", "")]),
    "c55": ("a tuple index out of range", "", "t: tuple[int, int] = (1, 2)\nprint(t[5])", "",
            [("error", 12, "this tuple has no item at this index", "The items of a tuple are counted from 0.")]),
    "c56": ("assert_type wrong", "from typing import assert_type\n", "assert_type(1, str)", "",
            [("error", 12, "assert_type finds the type int, not str", "")]),
    "c57": ("yield in a method -> int", "", "pass", "    @staticmethod\n    def y() -> int:\n        yield 1\n",
            [("error", 10, *_YIELD)]),
    "c58": ("await outside async", "import asyncio\n", "await asyncio.sleep(1)", "",
            [("error", 12, "await can only stand in an async method",
              "Write  async def  for this method, or call without await.")]),
    "c59": ("an attribute that is not there", "", "r: Rate = 20Mbps\nprint(r.nothing)", "",
            [("error", 12, "Rate has no .nothing", "")]),
    "c60": ("5min < 20Mbps", "", "print(5min < 20Mbps)", "", [("error", 11, "cannot use < between Duration and Rate", "")]),
    # ---- added by part 4: other forms of the same findings
    "c61": ("a parameter of another type than in the method replaced",
            "class A:\n    def f(self, a: int) -> int:\n        return a\n\n\nclass B(A):\n    def f(self, a: str) -> int:\n        return 1\n",
            "pass", "", [("error", 8, "this parameter must take an int, as in the f of A that it replaces", _REPLACES)]),
    "c62": ("other parameters than in the method replaced",
            "class A:\n    def f(self, a: int) -> int:\n        return a\n\n\nclass B(A):\n    def f(self) -> int:\n        return 1\n",
            "pass", "", [("error", 8, "f does not take the same parameters as the f of A that it replaces",
                          _REPLACES + "\nThe method it replaces:\n    def f(self, a: int) -> int\n"
                          "This method:\n    def f(self) -> int")]),
    "c63": ("x: Any", "from typing import Any\n", "x: Any = 1\nprint(x)", "",
            [("error", 12, "a type that takes any value cannot be written", _ANY),
             ("error", 13, "the type of this value is unknown", _UNKNOWN)]),
    "c64": ("round(1.5, 'a')", "", "print(round(1.5, 'a'))", "", [("error", 11, "round() cannot take a float and a str", "")]),
    "c65": ("os.path.join(1)", "import os\n", "print(os.path.join(1))", "", [("error", 12, "join() cannot take an int", "")]),
    "c66": ("an abstract class with two methods made",
            "from abc import ABC, abstractmethod\n\n\nclass Base(ABC):\n    @abstractmethod\n    def f(self) -> int: ...\n\n"
            "    @abstractmethod\n    def g(self) -> int: ...\n", "b = Base()\nprint(b)", "",
            [("error", 20, "an object of Base cannot be made: Base does not write its methods f and g",
              "Base marks them @abstractmethod. Make an object of a class made from Base that writes them.")]),
    "c67": ("a module as a type", "import json\n", "pass", "    @staticmethod\n    def k(x: json) -> None:\n        pass\n",
            [("error", 11, "json is a module, not a type", _TYPE_HERE)]),
    "c68": ("d: dict = {}", "", "d: dict = {}\nprint(d)", "",
            [("error", 11, "dict needs the types it holds, in brackets", "For example:  dict[str, int]"),
             ("error", 12, "the type of this value is unknown", _UNKNOWN)]),
    "c69": ("dict[str]", "", "d: dict[str] = {}\nprint(d)", "",
            [("error", 11, "dict takes 2 types in brackets, but 1 is given", "For example:  dict[str, int]"),
             ("error", 11, "dict needs the types it holds, in brackets", "For example:  dict[str, int]"),
             ("error", 12, "the type of this value is unknown", _UNKNOWN)]),
    "c70": ("1 != '1'", "", "print(1 != '1')", "",
            [("error", 11, "this is always True: an int is never equal to a str", _SAME_KIND)]),
    "c71": ("n == 'a', n: int | None", "", "n: int | None = None if args else 1\nprint(n == 'a')", "",
            [("error", 12, "this is always False: a value that is int or None is never equal to a str", _SAME_KIND)]),
    "c72": ("'a' in a list of int", "", "xs: list[int] = [1]\nprint('a' in xs)", "",
            [("error", 12, "this is always False: a str is never in a collection of int", _SAME_KIND)]),
    "c73": ("a set comprehension of another type", "", "xs: set[int] = {str(i) for i in range(3)}", "",
            [("error", 11, "this comprehension makes str items, but the set holds int", "")]),
    "c74": ("a dict comprehension with keys of another type", "", "d: dict[str, int] = {i: i for i in range(3)}", "",
            [("error", 11, "this comprehension makes int keys, but the dict has str keys", "")]),
    "c75": ("a Final field given a new value", "from typing import Final\n", "pass",
            "    LIMIT: Final[int] = 5\n\n    @staticmethod\n    def g() -> None:\n        Main.LIMIT = 6\n",
            [("error", 14, "LIMIT is fixed: it cannot be given a new value", _FIXED)]),
    "c76": ("n.real = 3", "", "n: int = 1\nn.real = 3", "",
            [("error", 12, "real of int can be read, not given a value", _READ_ONLY)]),
    "c77": ("a field of a frozen dataclass given a value",
            "from dataclasses import dataclass\n\n\n@dataclass(frozen=True)\nclass P:\n    x: int\n", "p = P(1)\np.x = 2", "",
            [("error", 18, "x of P can be read, not given a value", _READ_ONLY)]),
    "c78": ("a number put in a function variable", "from collections.abc import Callable\n",
            "f: Callable[[int], int] = 5\nprint(f)", "",
            [("error", 12, "this value is an int, but this name holds a function", "")]),
    "c79": ("a variable declared twice", "", "x: int = 1\nx: str = 'a'", "", [("error", 12, "x is already defined on line 11", _TWICE)]),
    "c80": ("a # type: ignore[code] that is not needed", "", "x: int = 1  # type: ignore[assignment]", "",
            [("error", 11, *_IGNORE)]),
    "c81": ("yield and return in a method -> int", "", "pass",
            "    @staticmethod\n    def y() -> int:\n        yield 1\n        return 2\n", [("error", 10, *_YIELD)]),
    "c82": ("lambda: (yield) (the survey's s14)", "", "f = lambda: (yield)", "",
            [("error", 11, "the type of this value is unknown",
              "The check cannot follow the types through this lambda. Write a small method with types\n"
              "and give its name instead, for example:  key=Main.peak_of")]),
    # ---- added by the corrections of 87.14: the sign of the comparison, the name to test
    "c83": ("'a' not in a list of int", "", "xs: list[int] = [1]\nprint('a' not in xs)", "",
            [("error", 12, "this is always True: a str is never in a collection of int", _SAME_KIND)]),
    "c84": ("1 == 1 != 'a': the sign is not certain", "", "print(1 == 1 != 'a')", "",
            [("error", 11, "an int is never equal to a str", _SAME_KIND)]),
    "c85": ("xs[0], xs: list[int] | None", "", "xs: list[int] | None = None if args else [1]\nprint(xs[0])", "",
            [("error", 12, "cannot use [ ] on a value that may be None", _t("xs"))]),
    "c86": ("for i in xs, xs: list[int] | None", "", "xs: list[int] | None = None if args else [1]\nfor i in xs:\n    pass",
            "", [("error", 12, "a for loop cannot go through a value that may be None", _t("xs"))]),
    "c87": ("p.peer.upper(), a dotted name",
            "class P:\n    def __init__(self) -> None:\n        self.peer: str | None = None\n",
            "p = P()\nprint(p.peer.upper())", "",
            [("error", 15, "this value may be None, and None has no .upper", _t("p.peer"))]),
    "c88": ("-Main.g(): not a name, x stays", "", "print(-Main.g())",
            "    @staticmethod\n    def g() -> int | None:\n        return None\n",
            [("error", 14, "cannot use - with a value that may be None", _T)]),
    "c89": ("g(), g may be None", "from collections.abc import Callable\n",
            "g: Callable[[], int] | None = None if args else Main.one\nprint(g())",
            "    @staticmethod\n    def one() -> int:\n        return 1\n",
            [("error", 16, "this value may be None, so it cannot be called", _t("g"))]),
    "c90": ("r.avg + 5ms, the left side a dotted name", "", "r: PingResult = ping(192.0.2.1)\nprint(r.avg + 5ms)", "",
            [("error", 12, "cannot use + with a value that may be None", _t("r.avg") + "\nThe left side is Duration or None.")]),
}


def program(top: str, body: str, extra: str = "") -> str:
    """The program of a case: as tools/c_cases.py of the survey made it, so the lines are those of
    the survey. Body line 1 is line 11 when top and extra are empty."""
    head = "edition 2027\n" + top + "\n\n"
    return (head + "class Main:\n    @staticmethod\n    def f(x: int) -> None:\n        pass\n\n" + extra
            + "    @staticmethod\n    def main(args: list[str]) -> None:\n" + textwrap.indent(body, "        ") + "\n")


def _main(body: str) -> str:
    return ("edition 2027\n\n\nclass Main:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
            + textwrap.indent(body, "        ") + "\n")


_NOT_VALID = "this is not valid syntax"
_OWN_LINE = "Start its block on the next line, indented under it."
_UNIT = "Leave out the space between the number and its unit."
_EDITION = ("the edition line must be the first line of the file",
            "Only empty lines and comments may stand above it.")
_NO_EDITION = ("warning", 1, "this file does not say which edition it is written for", 'Add "edition 2027" as the first line.')

# name: (mistake, the whole program, what is said). Each stops before the type checker.
SYNTAX: dict[str, tuple[str, str, Said]] = {
    "s01": ("5 s", _main("d: Duration = 5 s"),
            [("error", 7, "a unit is written right after its number: 5s, not 5 s", _UNIT)]),
    "s02": ("a parallel loop with its body on its line", _main("for x in [1, 2] parallel 2: print(x)"),
            [("error", 7, "a parallel loop keeps its line to itself", _OWN_LINE)]),
    "s03": ("print 'hi'", _main("print 'hi'"),
            [("error", 7, "this is not valid syntax: Missing parentheses in call to 'print'. Did you mean print(...)?", "")]),
    "s04": ("x = = 1", _main("x = = 1"), [("error", 7, _NOT_VALID, "")]),
    "s05": ("if x = 1:", _main("x = 1\nif x = 1:\n    pass"),
            [("error", 8, "this is not valid syntax: invalid syntax. Maybe you meant '==' or ':=' instead of '='?", "")]),
    "s06": ("print(1 2)", _main("print(1 2)"),
            [("error", 7, "this is not valid syntax: invalid syntax. Perhaps you forgot a comma?", "")]),
    "s07": ("a, b += 1", _main("a = 1\nb = 2\na, b += 1"),
            [("error", 9, "this is not valid syntax: 'tuple' is an illegal expression for augmented assignment", "")]),
    "s08": ("del f()", _main("del print()"), [("error", 7, "this is not valid syntax: cannot delete function call", "")]),
    "s09": ("1 +", _main("x = 1 +"), [("error", 7, _NOT_VALID, "")]),
    "s10": ("else with no if", _main("else:\n    pass"), [("error", 7, _NOT_VALID, "")]),
    "s11": ("retry with its body on its line", _main("retry 3 every 1s: print(1)"),
            [("error", 7, "retry keeps its line to itself", _OWN_LINE)]),
    "s12": ("f(**)", _main("print(**)"), [("error", 7, _NOT_VALID, "")]),
    "s13": ("x := 5 as a statement", _main("x := 5"), [("error", 7, _NOT_VALID, "")]),
    # s14 of the survey passes the syntax: it is c82 above
    "s15": ("an edition line after an import",
            "import json\nedition 2027\n\n\nclass Main:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
            "        print(json.dumps(1))\n", [_NO_EDITION, ("error", 2, *_EDITION)]),
    # ---- added by part 4
    "s16": ("wait until joined to other code by ;", _main("wait until True timeout 5s; print(1)"),
            [("error", 7, "wait until keeps its line to itself", "Write the code after ; on a line of its own.")]),
    "s17": ("wait until after the colon of if", _main("if args: wait until True timeout 5s"),
            [("error", 7, "wait until keeps its line to itself", "Write it on a line of its own, in the block of if.")]),
    "s18": ("every with its body on its line", _main("every 5min: print(1)"),
            [("error", 7, "every keeps its line to itself", _OWN_LINE)]),
    "s19": ("an edition line after a describing text",
            '"""A tool."""\nedition 2027\n\n\nclass Main:\n    @staticmethod\n    def main(args: list[str]) -> None:\n'
            "        print(1)\n", [_NO_EDITION, ("error", 2, *_EDITION)]),
    "s20": ("a unit after a space, in a call", _main("print(ping(192.0.2.1, timeout=2 s))"),
            [("error", 7, "a unit is written right after its number: 2s, not 2 s", _UNIT)]),
    "s21": ("an edition line written twice", "edition 2027\n" + _main("print(1)"),
            [("error", 2, "the edition line is written twice", "Remove this one.")]),
}


def said(b: Build, name: str) -> Said:
    return [(d.level, d.line, d.message, d.hint) for d in b.diags if Path(d.path).stem == name]


def words_of_the_type_checker(s: Said) -> list[str]:
    return [m + " / " + h for _, _, m, h in s if any(w in m + h for w in FORBIDDEN) or WORDS.search(m + h)
            or UNFORESEEN in m]


@pytest.fixture(scope="module")
def together(tmp_path_factory: pytest.TempPathFactory) -> Build:
    files = {f"{name}.bogo": program(top, body, extra) for name, (_, top, body, extra, _) in CASES.items()}
    return make_build(tmp_path_factory.mktemp("catalogue"), files, entry="c01.bogo")


@pytest.mark.parametrize("name", list(CASES))
def test_a_finding_of_the_type_check(name: str, together: Build) -> None:
    got = said(together, name)
    assert got == CASES[name][4], show(together)
    assert words_of_the_type_checker(got) == []


@pytest.mark.parametrize("name", list(SYNTAX))
def test_a_mistake_of_syntax(name: str, tmp_path: Path) -> None:
    b = make_build(tmp_path, {f"{name}.bogo": SYNTAX[name][1]}, entry=f"{name}.bogo")
    got = said(b, name)
    assert got == SYNTAX[name][2], show(b)
    # 87.5: after "this is not valid syntax:" stand Python's own words, as Python says them
    assert words_of_the_type_checker([s for s in got if not s[2].startswith(_NOT_VALID + ":")]) == []


def test_a_relative_import_outside_a_project(tmp_path: Path) -> None:
    # 6.9: the type checker stops on it before it types anything, and gives no code with it
    from bogolang.checker import build

    (tmp_path / "other.bogo").write_text(_main("print(1)").replace("Main", "Other"), encoding="utf-8")
    text = "edition 2027\nfrom . import other\n\n\n" + _main("print(other)").removeprefix("edition 2027\n\n\n")
    (tmp_path / "rel.bogo").write_text(text, encoding="utf-8")
    b = build(tmp_path / "rel.bogo", tmp_path, tmp_path / "gen", lone=True)
    got = said(b, "rel")
    assert got == [("error", 2, "from . works only in a project",
                    "Outside a project, a file beside this one is imported by its name:  import other")], show(b)
    assert words_of_the_type_checker(got) == []


def test_the_catalogue_holds_the_sixty_of_the_survey() -> None:
    survey = {f"c{k:02}" for k in range(1, 61)} | {f"s{k:02}" for k in range(1, 16)} - {"s14"}
    assert survey <= set(CASES) | set(SYNTAX)
