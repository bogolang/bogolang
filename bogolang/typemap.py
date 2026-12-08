"""The type of each expression of a program, as the type checker worked it out (DESIGN.md 87.2).

The check starts the type checker through its build function, with the request to keep the type
of every expression. One run gives the lines of text, as the documented call gives them, and the
map. This module is the one place that reads the type checker's own objects. What it hands back
holds plain names only, so nothing of the type checker stays alive after the run.

A file that the type checker takes from its cache has no tree and no types. So the files of the
program are handed to it with their text, read fresh at each check. The packages and Bogolang's own
modules still come from the cache.
"""
from __future__ import annotations

import io
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

Place = tuple[int, int, int, int]  # line, column, end line, end column

# the containers a type is looked through by holds() (DESIGN.md 87.3: a list, a dictionary, a tuple)
_CONTAINERS = frozenset({"builtins.list", "builtins.dict", "builtins.tuple", "builtins.set"})

# DESIGN.md 89.5: the worker of the language server asks for more than the check needs (the text of
# each type, the definitions, the members of the classes). bogo check leaves it off.
EXTRA = False


@dataclass(frozen=True)
class Info:
    """What the editor is told of one expression (DESIGN.md 89.5). place: in the generated Python,
    lines from 1, columns in characters from 0. name: the name of a name or an attribute, else "".
    role: class (a class named), def (a function or a method), or value. text: the type in
    Bogolang's names; for a def its signature, for a class its name. where: the definition of a
    name or an attribute: the file the type checker read, its line from 1 and its column in
    characters; None when not known. classes: the classes of the type, None taken off; for a class
    named, that class."""
    place: Place
    name: str
    role: str
    text: str
    where: tuple[str, int, int] | None
    classes: tuple[str, ...]


Member = tuple[str, str, tuple[str, ...]]  # role (def or value), the text of its type, the classes of its type


@dataclass(frozen=True)
class ExprType:
    """The type of one expression. `held`: the full names of every class the type is, or holds
    through a container or a choice, with the classes each of them is made from. `named`: the
    classes of the type with None taken off, or nothing when a part of it is not a class."""
    held: frozenset[str]
    named: frozenset[str]
    made_from: frozenset[str] = frozenset()  # the classes of `named` and every class they are made from
    item: ExprType | None = None  # what `in` compares with, for a container that takes any value (87.4)

    def holds(self, name: str) -> bool:
        """The type is, or holds through list, dict, tuple, set or a choice, the class with this
        full name or a class made from it."""
        return name in self.held

    def classes(self) -> frozenset[str]:
        """The full names of the classes of the type, None taken off: `Duration | None` gives
        {"bogolang.units.Duration"}. Empty when a part is not a class (Any, a letter of a generic
        class, a function), so that no rule takes it for a known kind."""
        return self.named

    def bases(self) -> frozenset[str]:
        """The classes of the type with None taken off, and every class each is made from.
        Empty when classes() is."""
        return self.made_from

    def items(self) -> ExprType | None:
        """The type of the items that `x in this` compares x with: the items of a list, a set, a
        tuple or a range, the keys of a dictionary. None when the container decides `in` with its
        own typed method (a subnet, a text, a VLAN set), which the type checker already checks."""
        return self.item


class TypeMap:
    """The types of the expressions of one generated file."""

    def __init__(self, lines: list[str], found: dict[Place, ExprType | None], info: list[Info] | None = None,
                 members: dict[str, dict[str, Member]] | None = None) -> None:
        self._lines = lines
        self._found = found
        self.info = info or []  # with EXTRA only: one for each place with a type, the first met there
        self.members = members or {}  # with EXTRA only: the public members of each class met, by full name

    def type_at(self, line: int, col: int, end_line: int, end_col: int) -> ExprType | None:
        """The type of the expression that spans this place of the generated Python, as Python's
        ast gives it (lines from 1, columns in bytes of UTF-8 from 0). None when it is not known."""
        return self._found.get((line, self._col(line, col), end_line, self._col(end_line, end_col)))

    def _col(self, line: int, col: int) -> int:
        # The type checker counts a column past a letter outside ASCII as the characters less the
        # extra bytes once more (the same as _chars of checker.py). ast counts the bytes.
        text = self._lines[line - 1] if 1 <= line <= len(self._lines) else ""
        if text.isascii():
            return col
        chars = len(text.encode("utf-8")[:col].decode("utf-8", "ignore"))
        return 2 * chars - col


def chars(text: str, col: int) -> int:
    """A column of the type checker on a line of text, as a count of characters (the rule of _col
    above, the other way). Several counts may give that column: the first is taken."""
    if text.isascii():
        return col
    return next((c for c in range(len(text) + 1) if 2 * c - len(text[:c].encode("utf-8")) == col), min(col, len(text)))


def run(args: list[str], files: list[Path]) -> tuple[str, dict[Path, TypeMap]]:
    """Run the type checker with these command-line words on these files. Gives its lines of text,
    the same as the documented call gives them, and the map of each file. Raises when the run or a
    map cannot be had: the caller then falls back to the documented call."""
    from mypy import build
    from mypy.defaults import RECURSION_LIMIT
    from mypy.fscache import FileSystemCache
    from mypy.main import process_options
    from mypy.modulefinder import BuildSource
    from mypy.util import decode_python_encoding

    sys.setrecursionlimit(RECURSION_LIMIT)  # as the documented call does
    out, err = io.StringIO(), io.StringIO()
    fscache = FileSystemCache()
    sources, options = process_options(args + [str(f) for f in files], stdout=out, stderr=err, fscache=fscache)
    options.export_types = True  # keep the type of every expression
    # Keep the trees, to find the expressions of each file: the setting of the whole run does that.
    # The same setting given to each module would also make the type checker read the bodies of
    # the packages it otherwise passes over: a check on a cold cache took 20 s in place of 6. So
    # each module keeps the setting of the documented call, by a pattern of the checker's config.
    options.preserve_asts = True
    options.per_module_options["*.*"] = {**options.per_module_options.get("*.*", {}), "preserve_asts": False}
    wanted = {os.path.normcase(os.path.abspath(f)): f for f in files}
    texts: dict[str, tuple[Path, str]] = {}  # module: its file and its text
    fresh: list[BuildSource] = []
    for s in sources:
        f = wanted.get(os.path.normcase(os.path.abspath(s.path))) if s.path else None
        if f is None:
            fresh.append(s)
            continue
        text = decode_python_encoding(fscache.read(s.path or ""))
        texts[s.module] = (f, text)
        fresh.append(BuildSource(s.path, s.module, text, s.base_dir, s.followed))

    def flush(filename: str | None, messages: list[str], serious: bool) -> None:
        # what the documented call writes: each message on its line, a serious one to stderr
        for m in messages:
            (err if serious else out).write(m + "\n")

    res = build.build(fresh, options, None, flush, fscache, out, err)  # a blocking error raises
    try:
        maps = {f: _map(res, module, text) for module, (f, text) in texts.items()}
    finally:
        res.manager.metastore.close()
    if set(maps) != set(files):
        raise LookupError("a file of the program has no map")
    return out.getvalue() + err.getvalue(), maps


def without_types(args: list[str], names: list[str]) -> list[str]:
    """The names, of those given, that the type checker's own finder finds with no types (DESIGN.md
    89.35), with the command-line words of the check. Two of its reasons count: a package installed
    with no py.typed, and a package whose stubs are known but not installed. The second only when
    the package itself is installed: the finder gives it for a known name even where it is absent.
    Raises when the finder cannot be asked: the caller then writes no stub."""
    from mypy.build import default_data_dir
    from mypy.main import process_options
    from mypy.modulefinder import FindModuleCache, ModuleNotFoundReason, compute_search_paths

    said = io.StringIO()
    sources, options = process_options(args + ["-c", "pass"], stdout=said, stderr=said)
    paths = compute_search_paths(sources, options, default_data_dir())
    finder = FindModuleCache(paths, None, options)

    def installed(top: str) -> bool:  # what the finder itself takes for a package there: a folder or a .py file
        return any(os.path.isdir(os.path.join(d, top)) or os.path.isfile(os.path.join(d, top + ".py"))
                   for d in paths.package_path)

    found = []
    for n in names:
        why = finder.find_module(n)
        if why is ModuleNotFoundReason.FOUND_WITHOUT_TYPE_HINTS or (
                why is ModuleNotFoundReason.APPROVED_STUBS_NOT_INSTALLED and installed(n.split(".")[0])):
            found.append(n)
    return found


def forget() -> None:
    """Empty the one cache of the type checker that keeps each run alive (DESIGN.md 89.21): a cache
    on a method of its source finder, whose keys hold the finder of each run. The name is private to
    the type checker, so a version without it is passed over. Nothing is imported here: a process
    that never checked has nothing to empty."""
    finder = getattr(sys.modules.get("mypy.find_sources"), "SourceFinder", None)
    helper: object = getattr(finder, "_crawl_up_helper", None)
    if hasattr(helper, "cache_clear"):
        helper.cache_clear()


def _map(res: object, module: str, text: str) -> TypeMap:
    from mypy.build import BuildResult
    from mypy.server.subexpr import get_subexpressions

    assert isinstance(res, BuildResult)
    state = res.graph.get(module)
    if state is None or state.tree is None:
        raise LookupError(f"the type checker kept no tree for {module}")
    seen: dict[object, ExprType] = {}
    found: dict[Place, ExprType | None] = {}
    for e in get_subexpressions(state.tree):
        t = res.types.get(e)
        if t is None or e.line < 1 or e.end_line is None or e.end_column is None:
            continue
        if t not in seen:
            seen[t] = _kind(t)
        place = (e.line, e.column, e.end_line, e.end_column)
        if place in found and found[place] != seen[t]:
            found[place] = None  # two expressions of two types at one place: not known
        else:
            found.setdefault(place, seen[t])
    lines = text.split("\n")
    if not EXTRA:
        return TypeMap(lines, found)
    info: list[Info] = []
    members: dict[str, dict[str, Member]] = {}
    met: set[Place] = set()
    files = {mid: st.xpath for mid, st in res.graph.items()}
    options = res.manager.options

    def line_of(n: int) -> str:
        return lines[n - 1] if 1 <= n <= len(lines) else ""

    for e in get_subexpressions(state.tree):
        t = res.types.get(e)
        if t is None or e.line < 1 or e.end_line is None or e.end_column is None:
            continue
        place = (e.line, e.column, e.end_line, e.end_column)
        if place in met:  # the first expression met at a place answers for it
            continue
        met.add(place)
        one = _info(e, t, res, files, module, seen[t], options)
        here = (e.line, chars(line_of(e.line), e.column), e.end_line, chars(line_of(e.end_line), e.end_column))
        info.append(Info(here, *one))
    info += _defs(state.tree, files.get(module), options, line_of)
    for i in info:
        for c in i.classes:
            if c not in members:
                members[c] = _members(c, res, options)
    # ponytail: one level more, so that self.size. finds the members of the type of size; deeper
    # chains know only the classes met in the file
    for c in {k for ms in list(members.values()) for _, _, ks in ms.values() for k in ks}:
        if c not in members:
            members[c] = _members(c, res, options)
    return TypeMap(lines, found, info, members)


def _defs(tree: object, path: str | None, options: object, line_of: Callable[[int], str]) -> list[Info]:
    """The names a file defines, at their own place (they are no expressions): each class, each def
    with its signature, each parameter with its type. self, which has no written type, is the
    class of its method."""
    from mypy.nodes import ClassDef, Decorator, FuncDef, MypyFile, OverloadedFuncDef, TypeInfo
    from mypy.typeops import bind_self
    from mypy.types import CallableType, get_proper_type

    assert isinstance(tree, MypyFile)
    out: list[Info] = []

    def add(name: str, line: int, col: int, role: str, text: str, classes: tuple[str, ...]) -> None:
        s = line_of(line)
        m = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)").search(s, chars(s, col)) if text else None
        if m is not None:
            out.append(Info((line, m.start(), line, m.end()), name, role, text,
                            (path, line, col) if path else None, classes))

    def func(f: FuncDef, owner: TypeInfo | None) -> None:
        t = get_proper_type(f.type) if f.type is not None else None
        bound = owner is not None and not f.is_static
        if isinstance(t, CallableType):
            if f.is_property:
                k = _kind(t.ret_type, deep=False)
                add(f.name, f.line, f.column, "value", _text(t.ret_type, options), tuple(sorted(k.classes())))
            else:
                add(f.name, f.line, f.column, "def", _text(bind_self(t, is_classmethod=f.is_class) if bound else t,
                                                         options, "def"), ())
        for n, a in enumerate(f.arguments):
            v = a.variable
            if v.type is not None:
                add(v.name, a.line, a.column, "value", _text(v.type, options),
                    tuple(sorted(_kind(v.type, deep=False).classes())))
            elif n == 0 and bound and owner is not None and not f.is_class:
                add(v.name, a.line, a.column, "value", owner.name, (owner.fullname,))

    def walk(body: list[object], owner: TypeInfo | None) -> None:
        for s in body:
            if isinstance(s, ClassDef):
                add(s.name, s.line, s.column, "class", s.name, (s.info.fullname,))
                walk(list(s.defs.body), s.info)
            elif isinstance(s, Decorator):
                func(s.func, owner)
            elif isinstance(s, FuncDef):
                func(s, owner)
            elif isinstance(s, OverloadedFuncDef):
                for item in s.items[:1]:
                    func(item.func if isinstance(item, Decorator) else item, owner)

    walk(list(tree.defs), None)
    return out


def _text(t: object, options: object, role: str = "value") -> str:
    """A type as the messages of the check write it (checker._clean); for a def, its signature."""
    from mypy.messages import format_type_bare, pretty_callable
    from mypy.options import Options
    from mypy.types import CallableType, Overloaded, Type, get_proper_type

    from .checker import _clean

    assert isinstance(t, Type) and isinstance(options, Options)
    p = get_proper_type(t)
    if role == "def" and isinstance(p, Overloaded) and p.items:
        p = p.items[0]
    if role == "def" and isinstance(p, CallableType):
        return _clean(pretty_callable(p, options, skip_self=True))
    return _clean(format_type_bare(t, options))


def _role(node: object) -> str:
    from mypy.nodes import Decorator, FuncBase, OverloadedFuncDef, TypeInfo

    if isinstance(node, TypeInfo):
        return "class"
    if isinstance(node, OverloadedFuncDef) and node.items:
        node = node.items[0]
    if isinstance(node, Decorator):
        node = node.func
    if isinstance(node, FuncBase):
        return "value" if getattr(node, "is_property", False) else "def"
    return "value"


def _info(e: object, t: object, res: object, files: dict[str, str], module: str,
          kind: ExprType, options: object) -> tuple[str, str, str, tuple[str, int, int] | None, tuple[str, ...]]:
    """The name, the role, the text, the definition and the classes of one expression."""
    from mypy.build import BuildResult
    from mypy.nodes import MemberExpr, MypyFile, NameExpr, TypeInfo
    from mypy.types import CallableType, Instance, Type, TypeType, get_proper_type

    assert isinstance(res, BuildResult)
    classes = tuple(sorted(kind.classes()))
    p = get_proper_type(t) if isinstance(t, Type) else None
    if isinstance(p, CallableType) and p.is_type_obj():  # the class itself as a value (c = Page): its members
        classes = (p.type_object().fullname,)
    elif isinstance(p, TypeType) and isinstance(p.item, Instance):
        classes = (p.item.type.fullname,)
    if not isinstance(e, (NameExpr, MemberExpr)):
        return "", "value", _text(t, options), None, classes
    node = e.node
    if node is None and isinstance(e, MemberExpr):  # an attribute of an object: look in its class
        base = get_proper_type(res.types.get(e.expr))
        owner = None
        if isinstance(base, Instance):
            owner = base.type
        elif isinstance(base, CallableType) and base.is_type_obj():  # a class named as a value: Note.say
            owner = base.type_object()
        elif isinstance(base, TypeType) and isinstance(base.item, Instance):
            owner = base.item.type
        sym = owner.get(e.name) if owner is not None else None
        node = sym.node if sym is not None else None
    role = _role(node)
    if isinstance(node, TypeInfo):
        return e.name, role, e.name, _where(node, files, module), (node.fullname,)
    if isinstance(node, MypyFile):
        return e.name, role, _text(t, options), None, classes
    return e.name, role, _text(t, options, role), _where(node, files, module), classes


def _where(node: object, files: dict[str, str], module: str) -> tuple[str, int, int] | None:
    """The file, line and column of a definition, or None. A module the type checker took from its
    cache has no line: the built-in names and the packages have no place (DESIGN.md 89.21)."""
    from mypy.nodes import Decorator, OverloadedFuncDef, SymbolNode

    if isinstance(node, OverloadedFuncDef) and node.items:
        node = node.items[0]
    if isinstance(node, Decorator):
        node = node.func
    if not isinstance(node, SymbolNode) or node.line < 1:
        return None
    # the module of the definition: the longest module name that starts its full name; a local
    # variable or a parameter has a bare name: this file
    parts = node.fullname.split(".")
    owner = next((m for m in (".".join(parts[:k]) for k in range(len(parts) - 1, 0, -1)) if m in files), module)
    path = files.get(owner)
    return (path, node.line, max(node.column, 0)) if path else None


def _members(cls: str, res: object, options: object) -> dict[str, Member]:
    """The public members of a class and of the classes it is made from, object left out."""
    from mypy.build import BuildResult
    from mypy.lookup import lookup_fully_qualified
    from mypy.nodes import Decorator, FuncBase, OverloadedFuncDef, TypeInfo, Var
    from mypy.typeops import bind_self
    from mypy.types import CallableType, Overloaded, get_proper_type

    assert isinstance(res, BuildResult)
    found: dict[str, Member] = {}
    sym = lookup_fully_qualified(cls, res.manager.modules, raise_on_missing=False)
    ti = sym.node if sym is not None else None
    if not isinstance(ti, TypeInfo):
        return found
    for base in ti.mro:
        if base.fullname == "builtins.object":
            continue
        for name, s in base.names.items():
            if name.startswith("_") or name in found:
                continue
            node = s.node
            role = _role(node)
            if isinstance(node, OverloadedFuncDef) and node.items:
                node = node.items[0]
            if isinstance(node, Decorator):
                node = node.func
            t = node.type if isinstance(node, (FuncBase, Var)) else None
            p = get_proper_type(t) if t is not None else None
            if role == "value" and isinstance(node, FuncBase):  # a property: the type it gives
                if isinstance(p, Overloaded) and p.items:
                    p = p.items[0]
                t = p.ret_type if isinstance(p, CallableType) else None
            elif role == "def" and isinstance(node, FuncBase) and not node.is_static and isinstance(p, CallableType):
                t = bind_self(p)  # as it is called on an object: without self
            if t is None:
                found[name] = (role, "", ())
                continue
            k = _kind(t, deep=False)
            found[name] = (role, _text(t, options, role), tuple(sorted(k.classes())) if role == "value" else ())
    return found


def _kind(t: object, deep: bool = True) -> ExprType:
    from mypy.maptype import map_instance_to_supertype
    from mypy.types import (CallableType, Instance, LiteralType, NoneType, TupleType, Type, UnionType,
                            get_proper_type)

    def held(t: Type) -> set[str]:
        p = get_proper_type(t)
        if isinstance(p, LiteralType):
            p = p.fallback
        if isinstance(p, TupleType):
            names = {i.fullname for i in p.partial_fallback.type.mro}
            if p.partial_fallback.type.fullname != "builtins.tuple":
                return names  # a class of its own, as a NamedTuple: its fields have written types
            return names.union(*(held(i) for i in p.items))
        if isinstance(p, UnionType):
            return set().union(*(held(i) for i in p.items))
        if isinstance(p, Instance):
            names = {i.fullname for i in p.type.mro}
            if p.type.fullname in _CONTAINERS:
                names = names.union(*(held(a) for a in p.args))
            return names
        return set()

    def instances(t: Type) -> list[Instance] | None:
        p = get_proper_type(t)
        found: list[Instance] = []
        for i in p.items if isinstance(p, UnionType) else [p]:
            i = get_proper_type(i)
            if isinstance(i, LiteralType):
                i = i.fallback
            if isinstance(i, TupleType):
                i = i.partial_fallback
            if isinstance(i, NoneType):
                continue
            if not isinstance(i, Instance):
                return None
            found.append(i)
        return found

    def item(t: Type) -> ExprType | None:
        p = get_proper_type(t)
        if isinstance(p, TupleType):
            if p.partial_fallback.type.fullname != "builtins.tuple" or not p.items:
                return None
            return _kind(UnionType.make_union(p.items), deep=False)
        if not isinstance(p, Instance):
            return None
        node = p.type.get("__contains__")
        sig = get_proper_type(node.type) if node is not None and node.type is not None else None
        if not isinstance(sig, CallableType) or len(sig.arg_types) != 2:
            return None
        arg = get_proper_type(sig.arg_types[1])
        if not (isinstance(arg, Instance) and arg.type.fullname == "builtins.object"):
            return None  # the container's own `in` takes a typed value: the type checker checks it
        for base in p.type.mro:
            if base.fullname == "typing.Iterable":
                return _kind(map_instance_to_supertype(p, base).args[0], deep=False)
        return None

    assert isinstance(t, Type)
    got = instances(t)
    named = frozenset(i.type.fullname for i in got) if got is not None else frozenset()
    made_from = frozenset(b.fullname for i in got for b in i.type.mro) if got is not None else frozenset()
    return ExprType(frozenset(held(t)), named, made_from, item(t) if deep else None)
