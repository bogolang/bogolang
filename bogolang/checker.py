"""Stages 1 to 3: read every .bogo file, write the Python text, check the types.

The type work is done by mypy, set so that a value of unknown type is refused unless
the line gives it a type (DESIGN.md 4.2). After a clean check, each such line gets a
test that runs with the program.

A generated file is the .bogo file line for line, plus ONE added line that imports the
built-in names. It goes after the docstring and the __future__ imports, which Python
wants first. Lines below it are one lower in the .bogo file.

A program may reuse a built-in name for something of its own, as it may with Python's
own built-ins: the added line leaves out every name the file defines itself.
"""
from __future__ import annotations

import ast
import builtins
import contextlib
import hashlib
import ipaddress
import os
import re
import shutil
import sys
import tempfile
import time
import warnings
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

from .diag import BogoError, Diag, text_of
from .reader import Source, source_of
from . import net, units
from .typemap import ExprType, TypeMap

PRELUDE = "from bogolang.prelude import "
_SKIP_DIRS = {"__pycache__", "node_modules", "venv"}
_LINE = re.compile(r"^(?P<path>.+?):(?P<l>\d+):(?P<c>\d+):(?P<el>\d+):(?P<ec>\d+): "
                   r"(?P<lvl>error|warning|note): (?P<msg>.*?)(?:  \[(?P<code>[\w-]+)\])?$")
_LINE_ONLY = re.compile(r"^(?P<path>.+?):(?P<l>\d+): (?P<lvl>error|warning|note): (?P<msg>.*?)(?:  \[(?P<code>[\w-]+)\])?$")
_UNKNOWN = ('Expression has type "Any"', 'Expression type contains "Any"', "Returning Any from function")
_UNKNOWN_TEXT = "the type of this value is unknown"
_FROM_UNTYPED = re.compile(r'^Incompatible types in assignment \(expression has type "(\w+\.)*Untyped"')
_MODULE_TO_UNTYPED = re.compile(r'^Incompatible types in assignment \(expression has type Module, variable has type "(\w+\.)*Untyped"\)$')
_OPERANDS = re.compile(r'^Unsupported operand types for (\S+) \("(\w+)" and "(\w+)"\)')
_OVERLOAD = re.compile(r'^No overload variant of "__r?(\w+)__" of "(\w+)" matches argument type "(\w+)"')
_UNARY = re.compile(r'^Unsupported operand type for (?:unary )?(\S+) \("(.+)"\)$')
_VARIANT = re.compile(r"^\s*def __(r?)(\w+)__\(self, ([\w. |\[\]]+), /\) -> ([\w. |\[\]]+)$")
_KEY = re.compile(r'^Argument "key" to "\w+"(?: of "\w+")? has incompatible type "Callable\[\[.*?\], (.+)\]"; expected .*SupportsDunder')
_KEY_RETURN = re.compile(r'^Incompatible return value type \(got ".+", expected "SupportsDunder')
_SHADOW = re.compile(r'^(?P<path>.+?): (?:error: This file shadows library module "(?P<name>\w+)"'
                     r"|note: A user-defined top-level module with name .* is not supported)$")
_SIGNS = {"add": "+", "sub": "-", "mul": "*", "truediv": "/", "floordiv": "//", "mod": "%"}
_FLAGS = [
    "--strict", "--allow-untyped-calls", "--disallow-any-expr", "--disallow-any-explicit",
    "--ignore-missing-imports", "--follow-imports=silent", "--namespace-packages", "--explicit-package-bases",
    "--show-column-numbers", "--show-error-end", "--show-absolute-path", "--no-error-summary",
    "--no-pretty", "--hide-error-context", "--no-color-output",
]
# a value written out in the program has a known type: no test needed when it runs
_PLAIN = (ast.Constant, ast.List, ast.Dict, ast.Set, ast.Tuple, ast.JoinedStr,
          ast.ListComp, ast.DictComp, ast.SetComp, ast.Lambda)


@dataclass
class Build:
    root: Path
    gen: Path
    diags: list[Diag] = field(default_factory=list)
    untyped: list[Diag] = field(default_factory=list)  # every line that holds an Untyped object, for review
    files: list[Path] = field(default_factory=list)  # the files of gen this clean build wrote; gen holds others too
    # DESIGN.md 87.2: the types of the expressions of each .bogo file, at the places of its
    # generated Python. None when the type checker did not run or gave no map.
    types: dict[Path, TypeMap] | None = None
    # DESIGN.md 89.5: each file the type checker read, by the path of its generated file: the .bogo
    # file, what was read from it and the number of lines before the added import line
    sources: dict[Path, tuple[Path, Source, int]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not any(d.level == "error" for d in self.diags)


@dataclass
class _File:
    bogo: Path
    out: Path
    src: Source
    tree: ast.Module
    header: int  # number of lines before the added PRELUDE line
    _marks: dict[int, set[int]] | None = None

    def marks(self, line: int) -> set[int]:
        """The columns, in characters, where a node of the written Python starts or ends on this
        line of the generated file."""
        if self._marks is None:
            self._marks = {}
            lines = self.src.text.split("\n")
            for n in ast.walk(self.tree):
                for ln, c in ((getattr(n, "lineno", 0), getattr(n, "col_offset", 0)),
                              (getattr(n, "end_lineno", 0), getattr(n, "end_col_offset", 0))):
                    if ln and c is not None and ln <= len(lines):
                        self._marks.setdefault(ln + (ln > self.header), set()).add(_col(lines[ln - 1], c))
        return self._marks.get(line, set())


def _chars(f: _File, line: int, col: int) -> int:
    """A column of the type checker (from 0) on a line of the generated file, as a count of
    characters. On a line of ASCII only they are one. Observed on mypy 2.4 with Python 3.15: past a
    letter outside ASCII the checker's column is the count of characters less the extra bytes once
    more. Several characters may give that count: the one where a node starts or ends is meant."""
    n = line - (line > f.header)
    lines = f.src.text.split("\n")
    text = lines[n - 1] if 1 <= n <= len(lines) and line != f.header + 1 else ""
    if text.isascii():
        return col
    found = [c for c in range(len(text) + 1) if 2 * c - len(text[:c].encode("utf-8")) == col]
    marks = f.marks(line)
    return next((c for c in found if c in marks), found[0] if found else min(col, len(text)))


def _on_line(f: _File, line: int, msg: str, code: str) -> Diag:
    """A message of the type checker that names a line of the generated file and no column: on that
    line of the .bogo file, from its "# type: ignore" when the message is about one, else from its
    first character."""
    n = line - (line > f.header)
    lines = f.src.text.split("\n")
    text = lines[n - 1] if 1 <= n <= len(lines) else ""
    start = text.find("# type: ignore") if "type: ignore" in msg else -1
    start = start if start >= 0 else len(text) - len(text.lstrip())
    p = f.src.place(n, start, n, max(len(text.rstrip()), start + 1))
    said, hint = _plain(msg, code)
    return Diag(f.bogo, p.line, p.col + 1, p.end_col, "error", said, hint, p.end_line)


def _bogo_files(root: Path, entry: Path) -> list[Path]:
    """The program files under root. A folder whose name cannot be written in an import (my-tools,
    2026) is left out: nothing can import from it, and the type checker would take two files of
    the same name in two such folders for one module. The entry file is always kept."""
    found: list[Path] = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d.isidentifier() and d not in _SKIP_DIRS)
        found.extend(Path(folder) / n for n in sorted(names) if n.endswith(".bogo"))
    return found if entry in found or entry.suffix != ".bogo" else [*found, entry]


# `lazy` may stand first: the lazy import of Python 3.15
_IMPORT = re.compile(r"^\s*(?:lazy\s+)?(?:from\s+(\.*[\w.]*)\s+import\s+(.+)|import\s+(.+))")


def _lone_files(root: Path, entry: Path) -> list[Path]:
    """For a program outside a project: the program and the .bogo files it imports, and theirs.
    Its neighbours in the folder are left alone, so a broken one cannot fail this check.
    ponytail: imports are found by their written line; one made while running is not seen."""
    found, todo = [entry], [entry]
    while todo:
        here = todo.pop()
        try:
            lines = text_of(here).splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for line in lines:
            m = _IMPORT.match(line)
            if m is None:
                continue
            if m[3]:
                wanted = [(root, part.split(" as ")[0].strip()) for part in m[3].split(",")]
            else:
                dots, mod = len(m[1]) - len(m[1].lstrip(".")), m[1].lstrip(".")
                base = root
                for _ in range(dots):
                    base = here.parent if base == root else base.parent
                wanted = [(base, mod)] + [(base, f"{mod}.{n.split(' as ')[0].strip(' ()')}".strip("."))
                                          for n in m[2].split("#")[0].split(",")]
            for base, mod in wanted:
                parts = mod.split(".") if re.fullmatch(r"[\w.]+", mod) else []
                for k in range(1, len(parts) + 1):
                    cand = base.joinpath(*parts[:k]).with_suffix(".bogo")
                    if cand.is_file() and cand not in found:
                        found.append(cand)
                        todo.append(cand)
    return found


def _header(tree: ast.Module) -> int:
    """The last line of the docstring and __future__ imports that open the file, or 0."""
    last = 0
    for i, node in enumerate(tree.body):
        doc = i == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
            and isinstance(node.value.value, str)
        future = isinstance(node, ast.ImportFrom) and node.module == "__future__"
        if not (doc or future):
            break
        last = node.end_lineno or node.lineno
    return last


def _own_names(tree: ast.Module) -> set[str]:
    """Every name the file itself defines at its top level (not inside a function or class)."""
    names: set[str] = set()

    def look(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(child.name)
                continue  # what is inside has its own names
            if isinstance(child, ast.Lambda):
                continue
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                names.add(child.id)
            elif isinstance(child, ast.alias):
                names.add((child.asname or child.name).split(".")[0])
            look(child)

    look(tree)
    return names


def _write(out: Path, text: str) -> None:
    """Write a generated file and give it a time of last change made from its text (DESIGN.md 77.4).
    The type checker trusts its cache when the size and the whole second of a file are those it
    kept, so a change of the same size within one second got the old answer. Now a changed text
    gets another second, and an unchanged one keeps its second, so the cache stays warm.
    The seconds lie between 2001 and 2009: always in the past, 2**28 of them.

    DESIGN.md 82: a run may be reading a file of gen. The same text is left as it is; a new text is
    written beside it and put in its place in one step, so a reader sees the old text or the new
    one, never a part. Windows refuses that step while another process has the file open, for the
    moment of a read: it is tried again for up to one second."""
    data = text.encode("utf-8")
    stamp = 1_000_000_000 + int.from_bytes(hashlib.sha256(data).digest()[:4]) % 2**28
    try:
        if out.stat().st_mtime == stamp and out.read_bytes() == data:
            return
    except OSError:
        pass
    tmp = out.with_name(f"{out.name}.{os.getpid()}.tmp")  # not .py: never taken for a module
    try:
        tmp.write_bytes(data)
        os.utime(tmp, (stamp, stamp))
        for n in range(50):
            try:
                os.replace(tmp, out)
                return
            except PermissionError:
                if n == 49:
                    raise
                time.sleep(0.02)
    finally:
        tmp.unlink(missing_ok=True)



def _with_prelude(text: str, tree: ast.Module, header: int, out: Path) -> str:
    from . import prelude  # here: loading the built-in types is not needed to read a file

    # the helper names (__bogo_...__) are always imported; a program cannot define those
    wanted = [n for n in prelude.__all__ if n.startswith("__bogo_") or n not in _own_names(tree)]
    # DESIGN.md 77: the type checker keeps the messages of a file in its cache, with the path they
    # were found at. On the shared cache, the same program in another folder would get them, at the
    # other path. A mark made from the path of the file makes its text its own.
    mark = hashlib.sha256(str(out).encode("utf-8")).hexdigest()[:16]
    lines = text.split("\n")
    return "\n".join(lines[:header] + [PRELUDE + ", ".join(wanted) + f"  # {mark}"] + lines[header:])


def _col(line: str, byte_offset: int) -> int:
    """ast counts columns in UTF-8 bytes; turn one into a character index."""
    return len(line.encode("utf-8")[:byte_offset].decode("utf-8", "replace"))


def quiet_parse(text: str) -> ast.Module:
    """Python's parse with its warnings kept quiet: the check says them once, at their line."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        return ast.parse(text)


def _warned(bogo: Path, src: Source, said: list[tuple[int, str]]) -> list[Diag]:
    """What Python's parser warns of, as warnings at the line it names (DESIGN.md 78.1). Python
    gives a line and no column, so the place is the line without its indentation."""
    lines: list[str] = src.text.split("\n")
    out: list[Diag] = []
    for n, words in dict.fromkeys(said):
        if not 1 <= n <= len(lines):
            continue
        p = src.place(n, len(lines[n - 1]) - len(lines[n - 1].lstrip()), n, len(lines[n - 1]))
        out.append(Diag(bogo, p.line, p.col + 1, p.end_col, "warning", f"Python warns about this line: {words}",
                        "The line works today. A later Python may refuse it.", p.end_line))
    return out


def _at(bogo: Path, src: Source | None, node: ast.AST, level: str, message: str, hint: str = "",
        whole: bool = False) -> Diag:
    """A message at a node of the written Python, carried back through the writer's map (DESIGN.md
    76.23 C.2): at what holds its first character, or with whole from there to what holds its last.
    A statement with a block is never whole: its place is its header."""
    line, col = getattr(node, "lineno", 1), getattr(node, "col_offset", 0)
    end_line, end = getattr(node, "end_lineno", None) or line, getattr(node, "end_col_offset", None) or col
    if src is None:  # no source to carry it back through: the written columns, as they are
        return Diag(bogo, line, col + 1, max(end if whole else col + 1, col + 1), level, message, hint)
    lines = src.text.split("\n")
    c = _col(lines[line - 1], col) if line <= len(lines) else col
    if whole:
        e = _col(lines[end_line - 1], end) if end_line <= len(lines) else end
        p = src.place(line, c, end_line, e)
    else:
        p = src.place(line, c)
    return Diag(bogo, p.line, p.col + 1, p.end_col, level, message, hint, p.end_line)


def _entry_lines(node: ast.AST) -> list[ast.AnnAssign]:
    """Every 'name: type = value' line of a module or function. Class bodies are left
    alone: there the value is often a field description, not the value itself."""
    found: list[ast.AnnAssign] = []
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.AnnAssign) and child.value is not None and not isinstance(child.value, _PLAIN):
            if not isinstance(node, ast.ClassDef):
                found.append(child)
        found += _entry_lines(child)
    return found


def _add_tests(text: str, tree: ast.Module) -> str:
    """Wrap the value of each entry line in __bogo_enter__(value, type). Keeps the line count."""
    return tests_added(text, tree)[0]


def tests_added(text: str, tree: ast.Module) -> tuple[str, dict[int, list[tuple[int, int]]]]:
    """The text of _add_tests, and what it put in: line -> (column in the text before, length),
    the columns in characters. The run reads it to carry its places back (DESIGN.md 76.23 C.7)."""
    lines = text.split("\n")
    before = list(lines)
    added: dict[int, list[tuple[int, int]]] = {}
    for node in sorted(_entry_lines(tree), key=lambda n: (n.lineno, n.col_offset), reverse=True):
        v = node.value
        assert v is not None
        ann = " ".join((ast.get_source_segment(text, node.annotation) or "object").split())
        end_line = (v.end_lineno or v.lineno) - 1
        end = _col(before[end_line], v.end_col_offset or 0)
        lines[end_line] = lines[end_line][:end] + f", {ann})" + lines[end_line][end:]
        added.setdefault(end_line + 1, []).append((end, len(ann) + 3))
        start = _col(before[v.lineno - 1], v.col_offset)
        lines[v.lineno - 1] = lines[v.lineno - 1][:start] + "__bogo_enter__(" + lines[v.lineno - 1][start:]
        added.setdefault(v.lineno, []).append((start, len("__bogo_enter__(")))
    return "\n".join(lines), added


def _inner(node: ast.AST) -> list[ast.stmt]:
    """The statements held directly inside a statement (its blocks)."""
    found: list[ast.stmt] = []
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.stmt):
            found.append(child)
        elif isinstance(child, (ast.ExceptHandler, ast.match_case)):
            found += _inner(child)
    return found


def _leaves(body: list[ast.stmt], kinds: tuple[type, ...], stop: tuple[type, ...]) -> list[ast.stmt]:
    """Statements of these kinds inside body, not looking inside statements of the stop kinds."""
    found: list[ast.stmt] = []
    for node in body:
        if isinstance(node, kinds):
            found.append(node)
        elif not isinstance(node, stop):
            found += _leaves(_inner(node), kinds, stop)
    return found


def _parallel_mistakes(bogo: Path, tree: ast.Module, src: Source | None = None) -> list[Diag]:
    """break and return cannot leave a parallel block: each item runs on its own (DESIGN.md 6.1)."""
    diags: list[Diag] = []
    defs = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    for node in ast.walk(tree):
        if isinstance(node, ast.For) and isinstance(node.iter, ast.Call) \
                and isinstance(node.iter.func, ast.Name) and node.iter.func.id == "__bogo_parallel__":
            bad = _leaves(node.body, (ast.Break,), (ast.For, ast.While, *defs)) \
                + _leaves(node.body, (ast.Return,), defs)
            for b in bad:
                word = "break" if isinstance(b, ast.Break) else "return"
                diags.append(_at(bogo, src, b, "error", f"{word} cannot be used in a parallel block",
                                 "Each item runs on its own. Use continue to skip the current item."))
    return diags


Pos = tuple[int, int]  # a line from 1 and a column of the Python text


def _end(n: ast.AST) -> Pos:
    line: int = getattr(n, "end_lineno", 0) or getattr(n, "lineno", 0)
    col: int = getattr(n, "end_col_offset", 0) or 0
    return line, col


def _is_parallel(n: ast.AST) -> bool:
    return isinstance(n, ast.For) and isinstance(n.iter, ast.Call) and isinstance(n.iter.func, ast.Name) \
        and n.iter.func.id == "__bogo_parallel__"


class _Given(ast.NodeVisitor):
    """The names some statements give a value to, each with the place after which it has it.
    Not inside a nested def, class or lambda, nor in the block of a parallel loop: each of those
    runs as a function of its own (a parallel block, by _exec._Loops). Not the names a comprehension
    takes for its own. Names declared global or nonlocal are kept apart, in declared."""

    def __init__(self) -> None:
        self.found: list[tuple[str, Pos]] = []
        self.declared: set[str] = set()
        self.at: Pos | None = None  # where the value of the target being read is given

    def target(self, node: ast.AST, at: Pos) -> None:
        old, self.at = self.at, at
        self.visit(node)
        self.at = old

    def visit_Name(self, n: ast.Name) -> None:
        if isinstance(n.ctx, ast.Store):
            self.found.append((n.id, self.at or _end(n)))

    def visit_Assign(self, n: ast.Assign) -> None:
        self.visit(n.value)
        for t in n.targets:
            self.target(t, _end(n))

    def visit_AugAssign(self, n: ast.AugAssign) -> None:
        self.visit(n.value)
        self.target(n.target, _end(n))

    def visit_AnnAssign(self, n: ast.AnnAssign) -> None:
        if n.value is not None:  # x: int alone gives no value
            self.visit(n.value)
            self.target(n.target, _end(n))

    def visit_For(self, n: ast.For | ast.AsyncFor) -> None:
        self.visit(n.iter)
        if _is_parallel(n):
            return  # its name and its block belong to its own runs
        self.target(n.target, _end(n.iter))
        for s in n.body + n.orelse:
            self.visit(s)

    def visit_AsyncFor(self, n: ast.AsyncFor) -> None:
        self.visit_For(n)

    def visit_withitem(self, n: ast.withitem) -> None:
        self.visit(n.context_expr)
        if n.optional_vars is not None:
            self.target(n.optional_vars, _end(n.context_expr))

    def visit_NamedExpr(self, n: ast.NamedExpr) -> None:
        self.visit(n.value)
        self.target(n.target, _end(n))

    def visit_Import(self, n: ast.Import | ast.ImportFrom) -> None:
        self.found += [((a.asname or a.name).split(".")[0], _end(n)) for a in n.names if a.name != "*"]

    def visit_ImportFrom(self, n: ast.ImportFrom) -> None:
        self.visit_Import(n)

    def visit_FunctionDef(self, n: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        self.found.append((n.name, _end(n)))

    def visit_AsyncFunctionDef(self, n: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(n)

    def visit_ClassDef(self, n: ast.ClassDef) -> None:
        self.visit_FunctionDef(n)

    def visit_Lambda(self, n: ast.Lambda) -> None:
        pass

    def visit_ExceptHandler(self, n: ast.ExceptHandler) -> None:
        if n.type is not None:
            self.visit(n.type)
        if n.name:
            self.found.append((n.name, _end(n.type) if n.type is not None else (n.lineno, n.col_offset)))
        for s in n.body:
            self.visit(s)

    def visit_comprehension(self, n: ast.comprehension) -> None:
        self.visit(n.iter)  # its target is the comprehension's own
        for c in n.ifs:
            self.visit(c)

    def visit_MatchAs(self, n: ast.MatchAs) -> None:
        self.generic_visit(n)
        if n.name:
            self.found.append((n.name, _end(n)))

    def visit_MatchStar(self, n: ast.MatchStar) -> None:
        if n.name:
            self.found.append((n.name, _end(n)))

    def visit_MatchMapping(self, n: ast.MatchMapping) -> None:
        self.generic_visit(n)
        if n.rest:
            self.found.append((n.rest, _end(n)))

    def visit_Global(self, n: ast.Global | ast.Nonlocal) -> None:
        self.declared.update(n.names)

    def visit_Nonlocal(self, n: ast.Nonlocal) -> None:
        self.visit_Global(n)


def _given(nodes: list[ast.stmt], target: ast.expr | None = None) -> _Given:
    g = _Given()
    if target is not None:
        g.target(target, _end(target))
    for s in nodes:
        g.visit(s)
    return g


def _reads(nodes: Sequence[ast.AST | None], chain: tuple[ast.For, ...], hidden: frozenset[str],
           out: list[tuple[ast.Name, tuple[ast.For, ...]]]) -> None:
    """Each name read in these nodes, with the parallel loops it stands in. Not inside a nested
    def, class or lambda (a read there may never run), nor a name a comprehension takes for its own."""
    for n in nodes:
        if n is None or isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(n, ast.Name):
            if isinstance(n.ctx, ast.Load) and n.id not in hidden:
                out.append((n, chain))
        elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name):
            if n.target.id not in hidden:  # y += 1 reads y first
                out.append((n.target, chain))
            _reads([n.value], chain, hidden, out)
        elif _is_parallel(n):
            assert isinstance(n, ast.For)
            _reads([n.iter], chain, hidden, out)
            _reads(n.body, (*chain, n), hidden, out)
        elif isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            own = hidden | {x.id for g in n.generators for x in ast.walk(g.target) if isinstance(x, ast.Name)}
            _reads([n.generators[0].iter], chain, hidden, out)
            rest: list[ast.AST | None] = [*n.generators[0].ifs, *n.generators[1:]]
            rest += [n.key, n.value] if isinstance(n, ast.DictComp) else [n.elt]
            _reads(rest, chain, frozenset(own), out)
        else:
            _reads(list(ast.iter_child_nodes(n)), chain, hidden, out)


READ_AFTER_HINT = ("A variable given a value inside a parallel block belongs to that one run. After the loop "
                   "it is as it was before the loop, or has no value.\nMake a list before the loop and add to it "
                   "inside the block. last_failures() gives the items that failed.\n"
                   "In the next edition this is an error.")


def _parallel_reads(bogo: Path, tree: ast.Module, src: Source) -> list[Diag]:
    """A name given a value in the block of a parallel loop and read after the loop in the same
    method, with no new value given to it between (DESIGN.md 76.21 C, reference 8.1.4). The block
    runs as a function of its own, so the name belongs to one run. A warning in edition 2027.

    Certain cases only: a value given through something from outside (a list added to, a field
    set) is no name given a value; a name declared global or nonlocal in the block is left out; a
    read in a nested def or lambda, which may never run, is left out; and a new value given
    anywhere between the loop and the read, even in one branch only, counts as given."""
    diags: list[Diag] = []
    for scope in ast.walk(tree):
        if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        reads: list[tuple[ast.Name, tuple[ast.For, ...]]] = []
        _reads(list(scope.body), (), frozenset(), reads)
        loops = sorted((n for n in _own(scope.body) if isinstance(n, ast.For) and _is_parallel(n)),
                       key=lambda n: (n.lineno, n.col_offset))
        method = _given(scope.body).found  # the values given in the method itself, outside every block
        block: dict[int, set[str]] = {}  # each loop: the names its block gives a value to
        for loop in loops:
            g = _given(loop.body, loop.target)
            block[id(loop)] = {name for name, _ in g.found} - g.declared
        for loop in loops:
            end = _end(loop)
            for name in sorted(block[id(loop)]):
                # a read in a later parallel block that gives the name a value of its own reads its own
                after = sorted((r for r, chain in reads if r.id == name and (r.lineno, r.col_offset) >= end
                                and not any(name in block[id(c)] for c in chain)),
                               key=lambda r: (r.lineno, r.col_offset))
                if not after:
                    continue
                r = after[0]
                if any(n == name and end <= p < (r.lineno, r.col_offset) for n, p in method):
                    continue  # a new value is given before it is read
                diags.append(_at(bogo, src, r, "warning", f'"{name}" is read after the parallel loop of line '
                                 f'{loop.lineno}, but the value its block gave it is not kept', READ_AFTER_HINT, True))
    return diags


def _own(body: list[ast.stmt]) -> list[ast.AST]:
    """The nodes of a method, not inside a nested def, class or lambda."""
    out: list[ast.AST] = []
    todo: list[ast.AST] = list(body)
    while todo:
        n = todo.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        out.append(n)
        todo += ast.iter_child_nodes(n)
    return out


def _retried_changes(bogo: Path, tree: ast.Module, src: Source | None = None) -> list[Diag]:
    """retry around a change is refused: sending a change again is not a way to mend it (DESIGN.md 6.5)."""
    diags: list[Diag] = []

    def named(call: ast.expr, name: str) -> bool:
        return isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == name

    for loop in ast.walk(tree):
        if isinstance(loop, ast.For) and named(loop.iter, "__bogo_retry__"):
            for node in ast.walk(loop):
                if isinstance(node, ast.With) and any(named(i.context_expr, "__bogo_change__") for i in node.items):
                    diags.append(_at(bogo, src, node, "error", "a change cannot be inside a retry block",
                                     "A failed change is rolled back. Find out why it failed before sending it again."))
    return diags


def _alert_mistakes(bogo: Path, tree: ast.Module, src: Source | None = None) -> list[Diag]:
    """Where `alert when` may stand (DESIGN.md 29.3) and what its block may not hold (29.5)."""
    diags: list[Diag] = []
    defs = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)

    def named(e: ast.expr, name: str) -> bool:
        return isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id == name

    def alert_of(node: ast.stmt) -> ast.Call | None:
        if isinstance(node, ast.If) and isinstance(node.test, ast.Compare):
            left = node.test.left.value if isinstance(node.test.left, ast.NamedExpr) else node.test.left
            if named(left, "__bogo_alert__") and isinstance(left, ast.Call):
                return left
        return None

    def say(node: ast.stmt, what: str, hint: str) -> None:
        diags.append(_at(bogo, src, node, "error", what, hint))

    def visit(body: list[ast.stmt], in_every: bool, in_for: bool, in_alert: bool) -> None:
        for node in body:
            if isinstance(node, defs):  # the rule is about where the statement is written
                visit(_inner(node), False, False, False)
                continue
            call = alert_of(node)
            if call is not None:
                no_per = len(call.args) > 4 and isinstance(call.args[4], ast.Constant) and call.args[4].value is None
                if not in_every:
                    say(node, "alert when must be inside an every block",
                        "An alert is tested again and again. Write it under: every 1min:")
                elif in_for and no_per:
                    say(node, "this alert is inside a loop and has no per",
                        "One alert line then serves every turn of the loop and would mix them. "
                        "Give each its own memory, for example: alert when r.loss > 5pct for 3min per d:")
                visit(_inner(node), in_every, in_for, True)
            elif in_alert and isinstance(node, ast.With) and any(named(i.context_expr, "__bogo_change__")
                                                               for i in node.items):
                say(node, "a change cannot be inside an alert block",
                    "An alert fires when nobody is watching. Tell a person, with mail(...) or webhook(...).")
            elif isinstance(node, ast.For) and named(node.iter, "__bogo_every__"):
                visit(_inner(node), True, False, in_alert)
            else:
                visit(_inner(node), in_every, in_for or (in_every and isinstance(node, (ast.For, ast.While))), in_alert)

    visit(tree.body, False, False, False)
    return diags


def _on_mistakes(bogo: Path, tree: ast.Module, src: Source | None = None) -> list[Diag]:
    """An `on` block stands in the body of a class (DESIGN.md 53.4), and holds no change (29.5)."""
    diags: list[Diag] = []
    top = {id(n) for c in ast.walk(tree) if isinstance(c, ast.ClassDef) for n in c.body}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and re.fullmatch(r"__bogo_on_\d+__", node.name):
            if id(node) not in top:
                diags.append(_at(bogo, src, node, "error", "an on block is written in a class, beside its methods",
                                 "Write it in the body of a class, outside every method, loop and block. "
                                 "It listens from the moment the class is read."))
            for inner in ast.walk(node):
                if isinstance(inner, ast.With) and any(
                        isinstance(i.context_expr, ast.Call) and isinstance(i.context_expr.func, ast.Name)
                        and i.context_expr.func.id == "__bogo_change__" for i in inner.items):
                    diags.append(_at(bogo, src, inner, "error", "a change cannot be inside an on block",
                                     "The sender of an event can be forged, and it arrives when nobody is "
                                     "watching. Tell a person, with mail(...) or webhook(...)."))
            # M31a was here until part 3a of 0.4.0: the listeners hear IPv6 now (DESIGN.md 91.20)
    return diags


CLASS_HINT = "Only imports and classes stand at the top of a file. Put this line in a method of a class."
BODY_HINT = "A class holds fields, methods, classes, rule and on. Put this line in a method."
def _untyped_results(bogo: Path, tree: ast.Module, src: Source,
                     types: TypeMap | None = None, header: int = 0) -> list[Diag]:
    """`n = t.count()` where t is an Untyped object: the result must get its type on that line
    (DESIGN.md 70.1, language reference 6.6). Without it the type checker gives n the type Untyped
    silently, and nothing done with n is checked.

    Without types, found by names, before the type check: an error. A name is known to be Untyped
    when it is declared so in the same method (a variable, an input, the target of a `for` or
    `with` over one), or is a field or a method of a class of this file declared so.

    With the map of the types of the file (DESIGN.md 87.3), after the type check: a name given a
    value whose type is or holds Untyped, as an item of a list of them. A warning in edition 2027.
    `header` is the line after which the generated file has the added line of the prelude."""
    def is_untyped(ann: ast.expr | None) -> bool:
        return isinstance(ann, ast.Name) and ann.id == "Untyped"

    def held(x: ast.Name) -> bool:
        line = x.lineno + (x.lineno > header)
        t = types.type_at(line, x.col_offset, line, x.end_col_offset or 0) if types else None
        return t is not None and t.holds("bogolang.runtime.Untyped")

    # class name -> its fields declared Untyped and its methods that give back Untyped
    members: dict[str, set[str]] = {}
    owner: dict[int, str] = {}  # a method (by id) -> the class it is written in, for self.name
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            mine = members.setdefault(node.name, set())
            for item in node.body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name) and is_untyped(item.annotation):
                    mine.add(item.target.id)
                elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    owner[id(item)] = node.name
                    if is_untyped(item.returns):
                        mine.add(item.name)

    def own_nodes(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
        found: list[ast.AST] = []
        todo: list[ast.AST] = list(fn.body)
        while todo:
            n = todo.pop()
            found.append(n)
            if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                todo.extend(ast.iter_child_nodes(n))
        return found

    def names_of(target: ast.expr) -> list[str] | None:
        if isinstance(target, ast.Name):
            return [target.id]
        if isinstance(target, ast.Starred):
            return names_of(target.value)
        if isinstance(target, (ast.Tuple, ast.List)):
            parts = [names_of(e) for e in target.elts]
            return None if any(p is None for p in parts) else [n for p in parts if p for n in p]
        return None  # an attribute or an item: it has a declared type, and the type checker compares

    diags: list[Diag] = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        nodes = own_nodes(fn)
        a = fn.args
        untyped = {x.arg for x in a.posonlyargs + a.args + a.kwonlyargs if is_untyped(x.annotation)}
        declared = {x.arg for x in a.posonlyargs + a.args + a.kwonlyargs}
        first: dict[str, int] = {}  # a name -> the line where it first gets a value in this method

        def seen(target: ast.expr, line: int) -> None:
            for name in names_of(target) or []:
                first[name] = min(first.get(name, line), line)

        for n in nodes:
            if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
                declared.add(n.target.id)
                if is_untyped(n.annotation):
                    untyped.add(n.target.id)
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    seen(t, n.lineno)
            elif isinstance(n, ast.NamedExpr):
                seen(n.target, n.lineno)
            elif isinstance(n, (ast.For, ast.AsyncFor)):
                seen(n.target, n.lineno)
        own_class = members.get(owner.get(id(fn), ""), set())

        def from_untyped(e: ast.expr) -> bool:
            while True:
                if isinstance(e, ast.Call):
                    # for x in xs parallel 4: the reader wraps the items in a helper
                    if isinstance(e.func, ast.Name) and e.func.id == "__bogo_parallel__" and e.args:
                        e = e.args[0]
                    else:
                        e = e.func
                elif isinstance(e, ast.GeneratorExp) and len(e.generators) == 1 and isinstance(e.elt, ast.Name):
                    e = e.generators[0].iter  # for x in xs where c: the reader writes ((x) for x in xs if c)
                elif isinstance(e, (ast.Subscript, ast.Await)):
                    e = e.value
                elif isinstance(e, ast.Attribute):
                    if isinstance(e.value, ast.Name) and e.value.id not in untyped:
                        v = e.value.id  # Class.field, Class.method(), self.field, self.method()
                        if e.attr in members.get(v, set()) or (v in ("self", "cls") and e.attr in own_class):
                            return True
                    e = e.value
                else:
                    return isinstance(e, ast.Name) and e.id in untyped

        changed = True
        while changed:  # for x in t, with t.open() as f: x and f are Untyped too
            changed = False
            for n in nodes:
                pairs: list[tuple[ast.expr, ast.expr]] = []
                if isinstance(n, (ast.For, ast.AsyncFor)):
                    pairs.append((n.target, n.iter))
                elif isinstance(n, (ast.With, ast.AsyncWith)):
                    pairs += [(i.optional_vars, i.context_expr) for i in n.items if i.optional_vars is not None]
                for target, value in pairs:
                    got = names_of(target)
                    if got and from_untyped(value) and not set(got) <= untyped:
                        untyped |= set(got)
                        changed = True
        for n in nodes:
            if isinstance(n, ast.Assign):
                targets = [names_of(t) for t in n.targets]
            elif isinstance(n, ast.NamedExpr):
                targets = [names_of(n.target)]
            else:
                continue
            if any(t is None for t in targets) or (types is None and not from_untyped(n.value)):
                continue
            got = [name for t in targets if t for name in t]
            # a name that has a type already, written or from an earlier value, is the type check's
            # to judge: it compares the result with that type
            if not got or any(name in declared or first.get(name, n.lineno) < n.lineno for name in got):
                continue
            if types is not None:  # the names whose type, as the type check worked it out, holds Untyped
                got = [x.id for t in (n.targets if isinstance(n, ast.Assign) else [n.target])
                       for x in ast.walk(t) if isinstance(x, ast.Name) and held(x)]
                if not got:
                    continue
            where = n.target if isinstance(n, ast.NamedExpr) else n.targets[0]
            diags.append(_at(bogo, src, where, "error" if types is None else "warning", "this result has no type yet",
                             "It comes from an Untyped object. Give it its type on this line, for example:\n"
                             f"    {got[0]}: int = ...\n"
                             f"To leave it unchecked on purpose, declare it:  {got[0]}: Untyped = ..."
                             + ("" if types is None else "\nIn the next edition this is an error."), True))
    return sorted(diags, key=lambda d: (d.line, d.col))


# DESIGN.md 87.4: the kinds of value that are equal only to a value of their own kind
_KINDS = frozenset(f"{m.__name__}.{n}" for m in (units, net) for n, v in vars(m).items()
                   if isinstance(v, type) and v.__module__ == m.__name__ and not n.startswith("_"))


def _side(t: ExprType | None) -> tuple[str, frozenset[str]] | None:
    """The name of one side of a comparison, as the engineer writes it, and its kinds: the units
    and addresses it is or is made from, or a plain number, or a text. None when the rule does
    not judge it: an unknown type, Untyped, a choice of two classes, any other class."""
    if t is None or len(t.classes()) != 1:
        return None
    (name,) = t.classes()
    kinds = t.bases() & _KINDS
    if kinds:
        return name.rsplit(".", 1)[-1], kinds
    if t.bases() & {"builtins.int", "builtins.float"}:
        return "number", frozenset({"number"})
    if "builtins.str" in t.bases():
        return "text", frozenset({"text"})
    return None


def _never_equal(bogo: Path, tree: ast.Module, src: Source, types: TypeMap, header: int) -> list[Diag]:
    """`==`, `!=`, `in` and `not in` between two kinds of value that are never equal (DESIGN.md
    87.4), as `5min == 20Mbps` or a unit against a plain number. The program still runs and the
    result is what it was: a warning in edition 2027. One finding for each comparison."""
    def type_of(e: ast.expr) -> ExprType | None:
        line, end = e.lineno + (e.lineno > header), (e.end_lineno or e.lineno)
        return types.type_at(line, e.col_offset, end + (end > header), e.end_col_offset or 0)

    diags: list[Diag] = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Compare):
            continue
        left = n.left
        for op, right in zip(n.ops, n.comparators):
            said = None
            box = type_of(right) if isinstance(op, (ast.Eq, ast.NotEq, ast.In, ast.NotIn)) else None
            inside = isinstance(op, (ast.In, ast.NotIn))
            a, b = _side(type_of(left)), _side(box.items() if inside and box else None if inside else box)
            if box and a and b and not (a[1] & b[1]) and not {a[0], b[0]} <= {"number", "text"}:
                if not inside:
                    said = f"{_a(a[0])} is never equal to {_a(b[0])}"
                else:
                    word = next(iter(box.classes())).rsplit(".", 1)[-1] if len(box.classes()) == 1 else ""
                    if word not in ("list", "tuple", "set", "frozenset", "range", "dict"):
                        word = "collection"  # dict_keys and the like are not words of the engineer
                    if "typing.Mapping" in box.bases():
                        said = f"{_a(a[0])} is never in {_a(word)} with {b[0]} keys"
                    else:
                        said = f"{_a(a[0])} is never in {_a(word)} of {b[0] + 's' if b[0] in ('number', 'text') else b[0]}"
            if said:
                always = "False" if isinstance(op, (ast.Eq, ast.In)) else "True"
                diags.append(_at(bogo, src, n, "warning", f"this is always {always}: {said}",
                                 "Compare two values of the same kind.\nIn the next edition this is an error.", True))
                break
            left = right
    return sorted(diags, key=lambda d: (d.line, d.col))


def _netconf_changes(bogo: Path, tree: ast.Module, src: Source, types: TypeMap, header: int) -> list[Diag]:
    """A `change on` a NetconfSession (DESIGN.md 91.23 section 13): no show(...) in its verify part, and no
    `rollback 0` written as a line. The run refuses both too, where the check does not know the target."""
    diags: list[Diag] = []
    for block in ast.walk(tree):
        if not isinstance(block, ast.With):
            continue
        for call in (i.context_expr for i in block.items):
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "__bogo_change__"
                    and call.args):
                continue
            on = call.args[0]
            line, end = on.lineno + (on.lineno > header), on.end_lineno or on.lineno
            t = types.type_at(line, on.col_offset, end + (end > header), on.end_col_offset or 0)
            if t is None or t.classes() != {"bogolang.netconf.NetconfSession"}:
                continue
            nc = on.id if isinstance(on, ast.Name) else "nc"
            for n in (x for step in block.body for x in ast.walk(step)):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "check" and (
                        isinstance(n.func.value, ast.Name) and n.func.value.id == "__bogo_c__"):
                    # `show` is the reader in a verify line only, and there a comprehension can take its name
                    names = [x for x in ast.walk(n) if isinstance(x, ast.Name) and x.id == "show"]
                    # (but for what its first `for` goes through, which is read outside of it)
                    own = {id(x) for c in ast.walk(n) if isinstance(c, (ast.ListComp, ast.SetComp, ast.DictComp,
                                                                       ast.GeneratorExp))
                           and any(isinstance(y, ast.Name) and y.id == "show" for g in c.generators
                                   for y in ast.walk(g.target))
                           for x in {*ast.walk(c)} - {*ast.walk(c.generators[0].iter)}}
                    diags += [_at(bogo, src, x, "error", "show() does not work in a change over NETCONF",
                                  f'Read with {nc}.get_config(path), or with ssh(d).show("...").')
                              for x in names if id(x) not in own]
                elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "line"
                      and len(n.args) == 1 and isinstance(n.args[0], ast.Constant)
                      and re.fullmatch(r"\s*rollback\s+0+\s*", str(n.args[0].value))):
                    diags.append(_at(bogo, src, n.args[0], "error", f"`{str(n.args[0].value).strip()}` cannot undo a change "
                                     "over NETCONF: it is the configuration with the change in it", "Write `rollback 1`.",
                                     True))
    return sorted(diags, key=lambda d: (d.line, d.col))


def _rules(bogo: Path, tree: ast.Module, src: Source, strict: bool = False) -> list[Diag]:
    """The messages of Bogolang's own rules on the written Python of one file, before the type check,
    in the order of their places. strict: the project has the rule strict_host_keys."""
    return sorted(_parallel_mistakes(bogo, tree, src) + _parallel_reads(bogo, tree, src)
                  + _retried_changes(bogo, tree, src) + _alert_mistakes(bogo, tree, src)
                  + _on_mistakes(bogo, tree, src) + _class_mistakes(bogo, tree, src)
                  + _untyped_results(bogo, tree, src) + (_strict_false(bogo, tree, src) if strict else []),
                  key=lambda d: (d.line, d.col))


def _strict_false(bogo: Path, tree: ast.Module, src: Source) -> list[Diag]:
    """Rule 10.8 (DESIGN.md 90.45 6.4): in a project with strict_host_keys = true, a call of the
    built-in ssh whose strict is the literal False, by keyword or as the third argument, is refused.
    A call is left alone where the name ssh has its own meaning (9.2): bound at the top of the file,
    or in the function that holds the call or one that encloses it. A method named ssh or a binding
    in another function does not count; an import of the built-in itself is the built-in."""
    scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)

    def own(scope: ast.AST) -> bool:
        """The name ssh is bound in this scope itself (nested scopes give only their own name)."""
        todo = list(ast.iter_child_nodes(scope))
        while todo:
            n = todo.pop()
            if isinstance(n, ast.ImportFrom) and n.module in ("bogolang.device", "bogolang.prelude"):
                todo += [a for a in n.names if a.name != "ssh"]  # the built-in itself
            elif (isinstance(n, ast.Name) and n.id == "ssh" and not isinstance(n.ctx, ast.Load)
                  or isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler,
                                    ast.MatchAs, ast.MatchStar)) and n.name == "ssh"
                  or isinstance(n, ast.MatchMapping) and n.rest == "ssh"
                  or isinstance(n, ast.arg) and n.arg == "ssh"
                  or isinstance(n, ast.alias) and (n.asname or n.name).split(".")[0] == "ssh"):
                return True
            elif not isinstance(n, scopes):
                todo += ast.iter_child_nodes(n)
        return False

    found: list[Diag] = []

    def visit(scope: ast.AST, seen: bool) -> None:
        here = seen or own(scope)
        down = seen if isinstance(scope, ast.ClassDef) else here  # a method does not see its class body
        todo = list(ast.iter_child_nodes(scope))
        while todo:
            call = todo.pop()
            if isinstance(call, scopes):
                visit(call, down)
                continue
            todo += ast.iter_child_nodes(call)
            if not here and isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "ssh":
                given: list[tuple[ast.AST, ast.expr]] = [(k, k.value) for k in call.keywords if k.arg == "strict"]
                for at, v in given + [(a, a) for a in call.args[2:3]]:
                    if isinstance(v, ast.Constant) and v.value is False:
                        found.append(_at(bogo, src, at, "error", "this project checks host keys (strict_host_keys = "
                                         "true in bogo.toml), so strict=False is refused",
                                         "Remove strict=False: every session of this project checks host keys.", True))

    visit(tree, False)
    return found


def _syntax(bogo: Path, src: Source, e: SyntaxError) -> Diag:
    """A mistake of Python's parser, at its place in the file. Where the tokenizer stopped first, or at
    the same place, its stop is said in Bogolang's words (DESIGN.md 76.23 D.1). The columns of a
    SyntaxError count characters, from 1. Three shapes of Bogolang get words of their own (87.5)."""
    line, col = e.lineno or 1, max((e.offset or 1) - 1, 0)
    end_line, end = e.end_lineno or line, (e.end_offset or 0) - 1
    p = src.place(line, col, end_line, end) if (end_line, end) > (line, col) else src.place(line, col)
    if src.stop is not None and (src.stop.line, src.stop.col) <= (p.line, p.col + 1):
        return replace(src.stop, path=bogo)
    shown = src.lines  # the text the check read, not the disk a second time
    s = shown[p.line - 1] if 1 <= p.line <= len(shown) else ""
    a, b = len(s) - len(s.lstrip()), len(s.rstrip())
    for u in _SPACED_UNIT.finditer(s):  # 5 s: the number and its unit, if Python stopped on them
        if u[3] in units.UNITS and u.start() < max(p.end_col, p.col + 1) and p.col < u.end() \
                and s[:u.start()].count('"') % 2 == 0 and s[:u.start()].count("'") % 2 == 0:
            return Diag(bogo, p.line, u.start() + 1, u.end(), "error",
                        f"a unit is written right after its number: {u[1]}{u[3]}, not {u[0]}",
                        "Leave out the space between the number and its unit.")
    if _EDITION_LINE.match(s.strip()):
        if any(_EDITION_LINE.match(t.strip()) for t in shown[:p.line - 1]):
            return Diag(bogo, p.line, a + 1, b, "error", "the edition line is written twice", "Remove this one.")
        return Diag(bogo, p.line, a + 1, b, "error", "the edition line must be the first line of the file",
                    "Only empty lines and comments may stand above it.")
    shared = _shared_line(s.strip())
    if shared is not None:
        return Diag(bogo, p.line, a + 1, b, "error", f"{shared[0]} keeps its line to itself", shared[1])
    said = "this is not valid syntax" if e.msg == "invalid syntax" else f"this is not valid syntax: {e.msg}"
    if _ipv6_at(s, p.col):
        said = _M32
    return Diag(bogo, p.line, p.col + 1, p.end_col, "error", said, "", p.end_line)


_M32 = 'this is not valid syntax. If this is an IPv6 address, write it in quotes after ip, for example ip"2001:db8::1".'
_V6_RUN = re.compile(r"[0-9A-Fa-f:.]+(?:/\d+)?")
_LITERAL_SAID = re.compile(r'^"[^"]*" is not a known unit$|^"[^"]*" looks like a MAC address, ')


def _ipv6_at(s: str, col: int) -> re.Match[str] | None:
    """M32 (DESIGN.md 91.2 1h-8, 91.9 H14): the longest run of hex digits, : and . that holds or touches the
    column col of the line s, with a /N after it, when it is a valid IPv6 address or network; else None. Asked
    only where the check already has an error, so a valid program is never touched."""
    runs = [m for m in _V6_RUN.finditer(s) if m.start() <= col <= m.end()]
    if not runs:
        return None
    m = max(runs, key=lambda r: len(r[0]))
    try:
        return m if ipaddress.ip_interface(m[0]).version == 6 else None
    except ValueError:
        return None


def _m32_literal(raw: str, diags: list[Diag]) -> list[Diag]:
    """91.9 H14: an error of the unit joiner or of the look of a MAC at a valid IPv6 text is M32, said once for
    that text; the other errors stay as they are."""
    lines, out, seen = raw.replace("\r\n", "\n").split("\n"), [], set()
    for d in diags:
        s = lines[d.line - 1] if 1 <= d.line <= len(lines) else ""
        m = _ipv6_at(s, d.col - 1) if d.level == "error" and _LITERAL_SAID.match(d.message) else None
        if m is not None:
            if (d.line, m.start()) not in seen:
                seen.add((d.line, m.start()))
                out.append(Diag(d.path, d.line, m.start() + 1, m.end(), "error", _M32, "", d.line))
            continue
        out.append(d)
    return out


_SPACED_UNIT = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)([ \t]+)([A-Za-z]+)\b")
_EDITION_LINE = re.compile(r"^edition[ \t]+[^\s#=]+[ \t]*(#.*)?$")
_STATEMENT_NAMES = {"wait": "wait until", "only": "only between", "alert": "alert when", "change": "change on"}


def _statement_named(text: str) -> str | None:
    """The name of the statement of section 8 that the text of one line is, with a block or without
    one, or None."""
    from .parser import parse
    from .tree import Statement

    for tail in (":\n    pass\n", "\n"):
        try:
            body = parse(text.strip() + tail).body
        except Exception:  # a piece of a wrong line: only a statement that reads well counts
            continue
        if body and isinstance(body[0], Statement):
            n = body[0]
            if n.kind == "for":
                return "a parallel loop" if "parallel" in n.parts else "a for ... where loop"
            return _STATEMENT_NAMES.get(n.kind, n.kind)
    return None


def _shared_line(s: str) -> tuple[str, str] | None:
    """Rule 8.0.5: a statement of section 8 that shares its logical line, by a colon or a ;. Gives
    the name of the statement and the hint, or None. s is one line, without its indentation."""
    depth, quote = 0, ""
    for i, c in enumerate(s):
        if quote:
            quote = "" if c == quote else quote
        elif c in "\"'":
            quote = c
        elif c == "#":
            return None
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif depth == 0 and c in ":;" and s[i + 1:].strip():
            head, tail = s[:i], s[i + 1:]
            named = _statement_named(head) if c == ";" or not head.startswith(_PY_HEADERS) else None
            if named is not None:
                return named, ("Start its block on the next line, indented under it." if c == ":"
                               else "Write the code after ; on a line of its own.")
            named = _statement_named(tail)
            if named is not None:
                word = head.split()[0] if head.split() else ""
                return named, (f"Write it on a line of its own, in the block of {word}." if c == ":"
                               else "Write it on a line of its own.")
    return None


_PY_HEADERS = ("if ", "elif ", "else", "while ", "with ", "try", "except", "finally", "def ", "class ", "async ")


def _own_module(name: str, root: Path, bogos: list[Path]) -> bool:
    """A file or a folder of the program with this name, not a package: a .bogo file of the build,
    or a folder or a .py file at the root or beside a .bogo file."""
    return name in {b.stem for b in bogos} or any((d / name).is_dir() or (d / f"{name}.py").is_file()
                                                  for d in {root, *(b.parent for b in bogos)})


def _missing_packages(files: list[tuple[Path, ast.Module, Source]], root: Path, python: Path | None,
                      project: bool) -> list[Diag]:
    """An import of a package that is not installed (DESIGN.md 70.3). The type checker is told to
    pass over packages it finds no types for, so it says nothing of one that is not there at all.
    An import inside a `try` that catches the failure is left alone: the program handles it."""
    import importlib.util
    import subprocess
    import sys

    catching = ("ImportError", "ModuleNotFoundError", "Exception", "BaseException")
    wanted: dict[str, tuple[Path, ast.stmt]] = {}
    sources = {b: src for b, _, src in files}

    def visit(bogo: Path, body: list[ast.stmt], guarded: bool) -> None:
        for node in body:
            if isinstance(node, ast.If) and any(isinstance(x, ast.Name) and x.id == "TYPE_CHECKING"
                                                or isinstance(x, ast.Attribute) and x.attr == "TYPE_CHECKING"
                                                for x in ast.walk(node.test)):
                visit(bogo, node.orelse, guarded)  # an import for the type check only never runs
                continue
            if isinstance(node, (ast.Try, ast.TryStar)):
                caught = any(h.type is None or any(isinstance(x, ast.Name) and x.id in catching for x in ast.walk(h.type))
                             for h in node.handlers)
                visit(bogo, node.body, guarded or caught)
                for part in (*[h.body for h in node.handlers], node.orelse, node.finalbody):
                    visit(bogo, part, guarded)
                continue
            if isinstance(node, ast.Import) and not guarded:
                for alias in node.names:
                    wanted.setdefault(alias.name.split(".")[0], (bogo, node))
            elif isinstance(node, ast.ImportFrom) and not guarded and node.level == 0 and node.module:
                wanted.setdefault(node.module.split(".")[0], (bogo, node))
            for name in ("body", "orelse", "finalbody"):
                inner = getattr(node, name, None)
                if isinstance(inner, list) and inner and isinstance(inner[0], ast.stmt):
                    visit(bogo, inner, guarded)
            for case in getattr(node, "cases", []):
                visit(bogo, case.body, guarded)

    for bogo, tree, _ in files:
        visit(bogo, tree.body, False)
    names = [n for n in wanted if n not in sys.stdlib_module_names and n != "bogolang"
             and not _own_module(n, root, [b for b, _, _ in files])]
    if not names:
        return []
    # compared as written, never through links: on Linux the Python of an environment is a link to
    # the engine, and following it would look in the engine's packages in place of the environment's
    if python is None or os.path.normcase(os.path.abspath(python)) == os.path.normcase(os.path.abspath(sys.executable)):
        missing = [n for n in names if importlib.util.find_spec(n) is None]
    else:  # a project has an environment of its own: ask its Python
        code = "import importlib.util, sys; print(' '.join(n for n in sys.argv[1:] if importlib.util.find_spec(n) is None))"
        try:
            asked = subprocess.run([str(python), "-c", code, *names], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return []  # the environment cannot be asked: the run will say what is missing
        if asked.returncode != 0:
            return []
        missing = asked.stdout.split()
    diags: list[Diag] = []
    for n in missing:
        bogo, node = wanted[n]
        hint = (f"Add it to the project with:  bogo add {n}" if project else
                f"A file outside a project uses the packages Bogolang carries. Make a project (bogo new NAME)\n"
                f"and add it there with:  bogo add {n}")
        diags.append(_at(bogo, sources[bogo], node, "error", f"the package {n} is not installed",
                         hint + f"\nThe package may have another name than {n}: see its own page.", True))
    return diags


MAIN_HINT ="Write it as:\n    @staticmethod\n    def main(args: list[str]) -> None:"


def _is_text(node: ast.stmt, first: bool) -> bool:
    """A describing text (docstring), which is the first statement only, or the three dots that
    stand for an empty body."""
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
        and ((first and isinstance(node.value.value, str)) or node.value.value is ...)


def _class_mistakes(bogo: Path, tree: ast.Module, src: Source | None = None) -> list[Diag]:
    """DESIGN.md 53.4: the top of a file holds imports and classes; a class body holds fields,
    methods, classes, rule and on."""
    diags: list[Diag] = []

    def say(node: ast.stmt, what: str, hint: str) -> None:
        diags.append(_at(bogo, src, node, "error", what, hint))

    for i, node in enumerate(tree.body):
        text = i == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
            and isinstance(node.value.value, str)
        # an on block at the top gets its own message from _on_mistakes: one message per statement
        on = isinstance(node, ast.FunctionDef) and re.fullmatch(r"__bogo_on_\d+__", node.name)
        if not (isinstance(node, (ast.Import, ast.ImportFrom, ast.ClassDef)) or text or on):
            say(node, "code must be inside a class", CLASS_HINT)
    members = (ast.Assign, ast.AnnAssign, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Pass, ast.TypeAlias)
    for cls in ast.walk(tree):
        if isinstance(cls, ast.ClassDef):
            for i, node in enumerate(cls.body):
                rule = isinstance(node, ast.For) and isinstance(node.iter, ast.Call) \
                    and isinstance(node.iter.func, ast.Name) and node.iter.func.id == "__bogo_rule__"
                if not (isinstance(node, members) or _is_text(node, i == 0) or rule):
                    say(node, "this line cannot stand in the body of a class", BODY_HINT)
    return diags


def _main_mistakes(bogo: Path, tree: ast.Module, src: Source | None = None) -> list[Diag]:
    """DESIGN.md 53.4: a program starts in main, a static method of the class named after the file."""
    from ._exec import class_key, class_name  # here: the run side is not needed to read a file

    wanted = class_name(bogo.stem)
    cls = next((n for n in tree.body if isinstance(n, ast.ClassDef) and class_key(n.name) == class_key(bogo.stem)), None)
    start = "A program starts in the class named after its file:\n" \
            f"class {wanted}:\n    @staticmethod\n    def main(args: list[str]) -> None:\n        ..."
    if cls is None:
        return [Diag(bogo, 1, 1, 1, "error", f"this file has no class {wanted} with a main method", start)]
    main = next((n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "main"), None)
    if main is None:
        return [_at(bogo, src, cls, "error", f"class {cls.name} has no main method", start)]
    a = main.args
    good = isinstance(main, ast.FunctionDef) \
        and [ast.unparse(d) for d in main.decorator_list] == ["staticmethod"] \
        and [x.arg for x in a.args] == ["args"] and not (a.posonlyargs or a.kwonlyargs or a.vararg or a.kwarg or a.defaults) \
        and a.args[0].annotation is not None and ast.unparse(a.args[0].annotation) == "list[str]" \
        and isinstance(main.returns, ast.Constant) and main.returns.value is None
    if not good:
        return [_at(bogo, src, main, "error", "main is not written the way a program starts", MAIN_HINT)]
    return []


_DISPLAYS = (ast.Dict, ast.List, ast.Set, ast.Tuple, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _written_out(generated: Path) -> set[tuple[int, int, int, int]]:
    """Where the generated file holds a value written out in full (a list, dict, set, tuple or
    comprehension, and each key-value pair of a dict), as (line, column, end line, end column),
    the columns in characters from 0 and the end not part of it.

    Handed to a parameter of code with no types, such a value is typed by the checker from that
    parameter, as "dict[Any, Any]", and reported as unknown. It is not: it is written right there.
    A part of it that really is unknown gets a message of its own, at the part, and that one stays.
    """
    spans: set[tuple[int, int, int, int]] = set()
    try:
        text = generated.read_text(encoding="utf-8")
        tree = quiet_parse(text)
    except (OSError, SyntaxError):
        return spans
    lines = text.split("\n")

    def span(a: ast.AST, b: ast.AST) -> tuple[int, int, int, int]:
        start: int = getattr(a, "lineno", 1)
        end: int = getattr(b, "end_lineno", None) or start
        return (start, _col(lines[start - 1], getattr(a, "col_offset", 0)),
                end, _col(lines[end - 1], getattr(b, "end_col_offset", None) or 0))

    for node in ast.walk(tree):
        if isinstance(node, _DISPLAYS):
            spans.add(span(node, node))
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if k is not None:
                    spans.add(span(k, v))
    return spans


def _key_lambdas(generated: Path) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Where the generated file holds a lambda given as key= of a call, whose body names only its
    own parameters and built-in names: (first line, first column), (last line, end column), the
    columns in characters from 0 (DESIGN.md 64.1).

    The checker reads such a lambda twice: once with no type for its parameter, which it reports
    as unknown, and once with the real type, where a real mistake is still reported. The first
    reading is noise. A lambda that names anything from outside keeps its messages.
    """
    from . import prelude
    found: list[tuple[tuple[int, int], tuple[int, int]]] = []
    try:
        text = generated.read_text(encoding="utf-8")
        tree = quiet_parse(text)
    except (OSError, SyntaxError):
        return found
    lines = text.split("\n")

    # a name the file gives a value of its own is not the built-in one any more
    rebound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    rebound |= {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}
    rebound |= {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    rebound |= {(x.asname or x.name).split(".")[0] for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                and not (isinstance(n, ast.ImportFrom) and n.module == "bogolang.prelude") for x in n.names}

    for node in ast.walk(tree):
        for kw in node.keywords if isinstance(node, ast.Call) else []:
            v = kw.value
            if kw.arg != "key" or not isinstance(v, ast.Lambda):
                continue
            a = v.args
            own = {x.arg for x in a.posonlyargs + a.args + a.kwonlyargs}
            if all(n.id in own or (n.id not in rebound and (hasattr(builtins, n.id) or n.id in prelude.__all__))
                   for n in ast.walk(v.body) if isinstance(n, ast.Name)):
                last = v.end_lineno or v.lineno
                found.append(((v.lineno, _col(lines[v.lineno - 1], v.col_offset)),
                              (last, _col(lines[last - 1], v.end_col_offset or 0))))
    return found


def mypy_path(gen: Path, root: Path) -> str:
    """Where the type checker looks, besides the packages of the Python it is told to use."""
    parts = [gen, root]
    here = Path(__file__).resolve().parent.parent
    # An installed Bogolang is a typed package among the others (it carries py.typed), and the
    # checker finds it there. Naming that folder here would make every package in it look like
    # the user's own code. A Bogolang run from its source folder is not found that way: name it.
    if here.name not in ("site-packages", "dist-packages"):
        parts.append(here)
    return os.pathsep.join(str(p) for p in parts)


def _mypy_args(python: Path | None, cache: Path) -> list[str]:
    """The command-line words of the type check."""
    args = [*_FLAGS, "--cache-dir", str(cache)]
    if python is not None:
        args += ["--python-executable", str(python)]
    return args


@contextlib.contextmanager
def _searched(gen: Path, root: Path) -> Iterator[None]:
    """MYPYPATH set for the type checker while it runs, and put back after."""
    old = os.environ.get("MYPYPATH")
    os.environ["MYPYPATH"] = mypy_path(gen, root)
    try:
        yield
    finally:
        if old is None:
            del os.environ["MYPYPATH"]
        else:
            os.environ["MYPYPATH"] = old


# the stub of DESIGN.md 89.35: its one line, with the import it needs and the word that lets it
# write Any, which the flag --disallow-any-explicit would report as a failure of the type checker
_STUB = '# mypy: disable-error-code="explicit-any"\nfrom typing import Any\ndef __getattr__(name: str) -> Any: ...\n'


def _stub_untyped(gen: Path, root: Path, files: list[tuple[Path, ast.Module]], python: Path | None,
                  cache: Path) -> set[str]:
    """DESIGN.md 89.35: each package of an `import` that the type checker finds with no types, and
    each part of a dotted import of it, gets a stub of one line in the folder of the check (gen is
    gen-check here). The module is then known and each name read from it is unknown, as with
    `from pkg import name`. Gives the modules stubbed. When the finder cannot be asked, no stub is
    written and the check is as before."""
    from . import typemap

    bogos = [b for b, _ in files]
    wanted = sorted({".".join(a.name.split(".")[:k]) for _, tree in files for n in ast.walk(tree)
                     if isinstance(n, ast.Import) for a in n.names for k in range(1, a.name.count(".") + 2)})
    wanted = [w for w in wanted if (top := w.split(".")[0]) not in sys.stdlib_module_names and top != "bogolang"
              and not _own_module(top, root, bogos)]
    if not wanted:
        return set()
    written: list[Path] = []
    try:
        with _searched(gen, root):
            bare = typemap.without_types(_mypy_args(python, cache), wanted)
        for name in bare:
            parts = name.split(".")
            if parts[0] not in bare:  # a part of a package with types is left to the type checker
                continue
            if not (gen / parts[0]).exists():
                written.append(gen / parts[0])
            stub = gen.joinpath(*parts, "__init__.pyi")
            stub.parent.mkdir(parents=True, exist_ok=True)
            stub.write_text(_STUB, encoding="utf-8")
        return {n for n in bare if n.split(".")[0] in bare}
    except (Exception, SystemExit):  # a later type checker: the check of before, with no stub at all
        for made in written:
            shutil.rmtree(made, ignore_errors=True)
        return set()


def _module_lines(tree: ast.Module, stubbed: set[str]) -> set[int]:
    """The lines that give a stubbed package itself, by its name, to a name: `m: Untyped = pkg`.
    Such a line passed before the stub, so its one message, a module is not an Untyped, is taken
    out (DESIGN.md 89.35). The names bound by `import`: `import a.b` binds a, `import a.b as c` c."""
    bound = {(a.asname or a.name.split(".")[0]): (a.name if a.asname else a.name.split(".")[0])
             for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    lines: set[int] = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
            v, parts = n.value, list[str]()
            while isinstance(v, ast.Attribute):
                parts.insert(0, v.attr)
                v = v.value
            if isinstance(v, ast.Name) and v.id in bound and ".".join([bound[v.id], *parts]) in stubbed:
                lines.update(range(n.lineno, (n.end_lineno or n.lineno) + 1))
    return lines


def _run_mypy(gen: Path, root: Path, files: list[Path], python: Path | None,
              cache: Path) -> tuple[str, dict[Path, TypeMap] | None]:
    """The lines of text of the type checker, and the map of the types of each file (DESIGN.md
    87.2). One run, through the build function. When that run or its map cannot be had, the
    documented call of before gives the same lines, and there is no map (None)."""
    args = _mypy_args(python, cache)
    with _searched(gen, root):
        try:
            from . import typemap  # imported here so that commands that do not check start fast

            return typemap.run(args, files)
        except (Exception, SystemExit):  # DESIGN.md 87.2: no map, the lines of the call of before
            from mypy import api

            out, err, _ = api.run(args + [str(f) for f in files])
            return out + err, None


# DESIGN.md 68.2: the messages of the type check in Bogolang's words. A message not known here
# passes through as the checker wrote it, with only the type names cleaned.
_QUALIFIED = re.compile(r"\b(?:bogolang|builtins)\.(?:\w+\.)*(\w+)")
_UNIT_EXAMPLE = {"Rate": "20Mbps", "Duration": "2s", "Distance": "10km", "Power": "-3dBm", "Gain": "3dB",
                 "Frequency": "2.4GHz", "Wavelength": "1550nm", "Size": "1500B", "Percent": "5pct",
                 "Traffic": "2erl", "PacketRate": "100pps"}
_TEXT_EXAMPLE = {"IP": "192.0.2.1", "Net": "192.0.2.0/24", "IfAddr": "192.0.2.1/24", "MAC": "00:00:5e:00:53:01",
                 **_UNIT_EXAMPLE}
_TEST_FIRST = "Test it first, for example:  if x is not None:"
_ASSIGN = re.compile(r'^Incompatible types in assignment \(expression has type "(.+)", variable has type "(.+)"\)$')
_ARG = re.compile(r'^Argument (?:(\d+)|"(\w+)") to "(\w+)"(?: of "[^"]+")? has incompatible type "(.+)"; expected "(.+)"$')
_RETURN = re.compile(r'^Incompatible return value type \(got "(.+)", expected "(.+)"\)$')
# A part of a statement of section 8 is an argument of the helper it is written as. A mistake in
# it is said with the statement and the part, never with the helper's name (0.1.0 showed the name).
_HELPER_ARG = re.compile(r'^Argument (\d+) to "(\w+)"(?: of "(\w+)")? has incompatible type "(.+)"; expected "(.+)"$')
_PARTS: dict[tuple[str, int], str] = {
    ("__bogo_parallel__", 1): "the items of the parallel loop",
    ("__bogo_parallel__", 2): "the number after parallel",
    ("__bogo_wait__", 1): "the condition of wait until",
    ("__bogo_wait__", 2): "the timeout of wait until",
    ("__bogo_wait__", 3): "the time after every in wait until",
    ("__bogo_retry__", 1): "the number of tries of retry",
    ("__bogo_retry__", 2): "the time after every in retry",
    ("__bogo_every__", 1): "the period of every",
    ("__bogo_watch__", 2): "the time after every in watch",
    ("__bogo_watch__", 3): "the time after for in watch",
    ("__bogo_window__", 1): "the first time of only between",
    ("__bogo_window__", 2): "the second time of only between",
    ("__bogo_window__", 3): "the zone of only between",
    ("__bogo_alert__", 4): "the time after for in alert when",
    ("__bogo_change__", 1): "the device of change on",
    ("__bogo_change__", 2): "the time after revert_after in change on",
    ("__bogo_rule__", 2): "the condition after where in a rule",
    ("__bogo_expect__", 1): "a test of a rule",
    ("check", 1): "a test of verify",  # __bogo_c__.check(...) of a change block
}
_CHANGE_CLASSES = ("_Change", "_JunosChange", "_NetconfChange")
_STATEMENT_WORDS = {"parallel": "for ... parallel", "wait": "wait until", "retry": "retry", "every": "every",
                    "watch": "watch", "window": "only between", "alert": "alert when", "change": "change on",
                    "rule": "rule", "expect": "rule"}
_HELPER_NAME = re.compile(r'"?__bogo_(\w+?)__"?')
_CALLABLE_RESULT = re.compile(r"^Callable\[\[.*\], (.+)\]$")
_BOOL_HINT = "Write something that is true or false, such as a comparison:  count > 0"
_LIST_ITEM = re.compile(r'^List item (\d+) has incompatible type "(.+)"; expected "(.+)"$')
_DICT_ENTRY = re.compile(r'^Dict entry (\d+) has incompatible type "(.+)": "(.+)"; expected "(.+)": "(.+)"$')
_MISSING_ARG = re.compile(r'^Missing (?:positional|named) arguments? (.+) (?:in call to|for) "(\w+)"(?: of "(\w+)")?$')
_COUNT = re.compile(r'^Too (many|few) (?:positional )?arguments for "(\w+)"(?: of "\w+")?$')
_KEYWORD = re.compile(r'^Unexpected keyword argument "(\w+)" for "(\w+)"(?: of "\w+")?(?:; did you mean "(\w+)"\?)?$')
_NAME = re.compile(r'^Name "(\w+)" is not defined$')
_ATTR = re.compile(r'^(?:Item "(.+?)" of "(.+)"|"(.+)") has no attribute "(\w+)"(?:; maybe "(\w+)"\?)?( \(not iterable\))?$')
_MODULE_ATTR = re.compile(r'^Module "([\w.]+)" has no attribute "(\w+)"(?:; maybe "(\w+)"\?)?$')
_NOT_CALLABLE = re.compile(r'^"(.+)" not callable$')
_NOT_INDEXABLE = re.compile(r'^Value of type "(.+)" is not indexable$')
_INDEX = re.compile(r'^Invalid index type "(.+)" for "(.+)"; expected type "(.+)"$')
_GETITEM = re.compile(r'^No overload variant of "__getitem__" of "(\w+)" matches argument type "(\w+)"$')
_GETITEM_VARIANT = re.compile(r"^\s*def __getitem__\(self, (.+), /\) -> (.+)$")
_ONE_OPERAND =re.compile(r'^Unsupported (left|right) operand type for (\S+) \("(.+)"\)$')
_UNPACK_MANY = re.compile(r"^Too many values to unpack \((\d+) expected, (\d+) provided\)$")
_UNPACK_FEW = re.compile(r"^Need more than (\d+) values? to unpack \((\d+) expected\)$")
_NEED_TYPE = re.compile(r'^Need type annotation for "(\w+)"(?: \(hint: "(.+)"\))?$')
_REDUNDANT = re.compile(r'^Redundant cast to "(.+)"$')
_TRUTHY = re.compile(r'^Function "(.+)" could always be true in boolean context$')
_COROUTINE = re.compile(r'^Value of type "Coroutine\[.*\]" must be used$')
_DEFINED_IN = re.compile(r'^"(\w+)" defined in "bogolang(?:\.\w+)*"$')
_SIDE = re.compile(r'^(Left|Right) operand is of type "(.+)"$')
_NO_TYPES = {
    "Function is missing a type annotation for one or more parameters":
        ("a parameter of this method has no type",
         "Give each parameter a type, for example:  def f(count: int) -> int:"),
    "Function is missing a return type annotation":
        ("this method does not say what it gives back",
         "Write it after the brackets, for example:  def f(count: int) -> int:\nA method that gives back nothing is  -> None"),
    "Function is missing a type annotation":
        ("this method has no types",
         "Give each parameter a type and say what it gives back, for example:  def f(count: int) -> int:"),
}


def _clean(text: str) -> str:
    """Every type by its Bogolang name: bogolang.net.IP is IP, builtins.str is str."""
    return _QUALIFIED.sub(r"\1", text)


def _a(kind: str) -> str:
    """A type name with its article: an IP, a str."""
    return ("an " if kind[:1] in "aeiouAEIOU" else "a ") + kind


def _may_be_none(kind: str) -> bool:
    return kind == "None" or kind.endswith(" | None") or kind.startswith("None | ")


def _without_none(kind: str) -> str:
    return kind.removesuffix(" | None").removeprefix("None | ")


def _how(got: str, want: str) -> str:
    """What to write when a value of the kind got stands where want is wanted."""
    want = _without_none(want)
    if got in ("int", "float") and want in _UNIT_EXAMPLE:
        return f"Write the unit, for example {_UNIT_EXAMPLE[want]}."
    if got == "str" and want in _TEXT_EXAMPLE:
        return f"Write it without quotes, for example {_TEXT_EXAMPLE[want]}."
    return ""


def _got(got: str, want: str) -> str:
    """The kind of a value given, in words: a plain number where a unit is wanted has no unit."""
    if got in ("int", "float") and _without_none(want) in _UNIT_EXAMPLE:
        return "a number with no unit"
    return _a(got)


def _value(got: str, want: str) -> tuple[str, str] | None:
    """A value of the kind got is put in a variable declared as want."""
    if "Callable[" in want:
        if not want.startswith("Callable[") or not want.endswith("]") or ("Callable[" in got and not got.startswith("Callable[")):
            return None  # a type that holds a function type: said in the type checker's words
        if got.startswith(("Callable[", "def ")):
            return "this function takes or gives back other types than the variable is declared with", ""
        return f"this value is {_a(got)}, but this name holds a function", ""
    if got.startswith("Callable["):
        return ("this is a function, not its result", "Call it: add the brackets and what it needs.")
    if "Callable[" in got:
        return None
    if _may_be_none(got) and not _may_be_none(want):
        return f"this value may be None, but the variable is declared as {want}", _TEST_FIRST
    return f"this value is {_got(got, want)}, but the variable is declared as {want}", _how(got, want)


def _plain(msg: str, code: str = "", always: str = "", name: str = "") -> tuple[str, str]:
    """Say the type errors in Bogolang's own words, chosen by the code the type checker gives with
    the message, then by its text. Returns (message, hint). A message with no words here keeps the
    type checker's text after a fixed opening, so that nothing comes out bare (DESIGN.md 87.5).
    always is "False" or "True" when the comparison written is known, name the value that may be
    None when it is known; without them the general words are said (DESIGN.md 87.14)."""
    msg = _clean(msg)
    said = _said_by_code(code, msg, always) or _said(msg)
    if said is None:  # a helper's name never reaches the engineer: the words of its statement
        said = (_UNFORESEEN + " " + _HELPER_NAME.sub(lambda h: _STATEMENT_WORDS.get(h[1], "a statement"), msg)
                .replace('"check" of "_Change"', "verify").replace('"check" of "_JunosChange"', "verify")
                .replace('"check" of "_NetconfChange"', "verify"), "")
    if name and said[1] == _TEST_FIRST:
        said = said[0], _TEST_FIRST.replace(" x ", f" {name} ")
    return said


def _choices(kind: str) -> list[str]:
    """The classes of a choice, split at its top level only: int | list[int | None] is two."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(kind):
        depth += (ch == "[") - (ch == "]")
        if depth == 0 and kind.startswith(" | ", i):
            parts.append(kind[start:i])
            start = i + 3
    return parts + [kind[start:]]


def _either(kind: str) -> str:
    """A choice in words: int | None is int or None."""
    parts = _choices(_unliteral(kind))
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " or " + parts[-1]


def _one_side(kind: str) -> str:
    """One side of a comparison: an int, or a value that is int or None."""
    return _a(_unliteral(kind)) if len(_choices(kind)) == 1 else "a value that is " + _either(kind)


def _nodes_at(f: _File, at: tuple[int, int, int, int]) -> list[ast.AST]:
    """The nodes of the written Python that span exactly the place the type checker marked, given in
    lines of the generated file and columns in characters."""
    line, end = (n - (n > f.header) for n in (at[0], at[2]))
    lines = f.src.text.split("\n")
    if not (1 <= line <= end <= len(lines)):
        return []
    return [n for n in ast.walk(f.tree) if isinstance(n, (ast.expr, ast.stmt))
            and n.lineno == line and n.end_lineno == end and n.end_col_offset is not None
            and _col(lines[line - 1], n.col_offset) == at[1] and _col(lines[end - 1], n.end_col_offset) == at[3]]


def _always(nodes: Sequence[ast.AST], msg: str) -> str:
    """"False" or "True": what a comparison the type checker finds never equal always gives, by the
    signs written. Empty when that is not certain: no comparison at the place, or a chain whose
    signs of that sort disagree (its text is the same for == and !=, and for in and not in)."""
    m = _EQUALITY.match(msg)
    signs: tuple[type[ast.cmpop], ...] = ((ast.Eq, ast.NotEq) if m and m[1] == "equality" else ()) \
        or ((ast.In, ast.NotIn) if _CONTAINER.match(msg) else ())
    found = {"False" if isinstance(op, (ast.Eq, ast.In)) else "True"
             for n in nodes if isinstance(n, ast.Compare) for op in n.ops if isinstance(op, signs)}
    return found.pop() if signs and len(found) == 1 else ""


_SIGN_OF: dict[type[ast.operator], str] = {
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.MatMult: "@", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%",
    ast.Pow: "**", ast.LShift: "<<", ast.RShift: ">>", ast.BitOr: "|", ast.BitXor: "^", ast.BitAnd: "&"}


def _maybe_none(n: ast.AST, msg: str) -> ast.AST | None:
    """The part of the marked node n that the message says may be None, or None when it is not
    certain which part it is."""
    side = sign = ""
    if (m := _OPERANDS.match(msg)) and (m[2] == "None") != (m[3] == "None"):
        side, sign = "left" if m[2] == "None" else "right", m[1]
    elif (m := _ONE_OPERAND.match(msg)) and _may_be_none(m[3]):
        side, sign = m[1], m[2]
    if side:
        if isinstance(n, (ast.BinOp, ast.AugAssign)) and _SIGN_OF.get(type(n.op)) == sign:
            left, right = (n.left, n.right) if isinstance(n, ast.BinOp) else (n.target, n.value)
            return left if side == "left" else right
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and isinstance(n.ops[0], (ast.In, ast.NotIn)) \
                and side == "right":  # the container of in
            return n.comparators[0]
        return None
    if (m := _UNARY.match(msg)) and _may_be_none(m[2]):
        return n.operand if isinstance(n, ast.UnaryOp) else None
    if (m := _ATTR.match(msg)) and m[1] == "None":
        if m[6]:  # a for loop: the value it goes through
            return n.iter if isinstance(n, (ast.For, ast.AsyncFor)) else n if isinstance(n, ast.expr) else None
        return n.value if isinstance(n, ast.Attribute) else None
    if (m := _NOT_CALLABLE.match(msg)) and _may_be_none(m[1]):
        return n.func if isinstance(n, ast.Call) else None
    if (m := _NOT_INDEXABLE.match(msg)) and _may_be_none(m[1]):
        return n.value if isinstance(n, ast.Subscript) else None
    if ((m := _ASSIGN.match(msg)) and _may_be_none(m[1])) or ((m := _ARG.match(msg)) and _may_be_none(m[4])) \
            or ((m := _HELPER_ARG.match(msg)) and _may_be_none(m[4])):
        return n if isinstance(n, ast.expr) else None  # the type checker marks the value itself
    return None


def _dotted(e: ast.AST) -> str:
    """n, or self.peer: a name and its attributes, else empty."""
    parts: list[str] = []
    while isinstance(e, ast.Attribute):
        parts.append(e.attr)
        e = e.value
    return ".".join([e.id, *reversed(parts)]) if isinstance(e, ast.Name) else ""


def _none_name(f: _File, nodes: Sequence[ast.AST], msg: str) -> str:
    """The name of the value that may be None, for the hint "if n is not None:". Empty when it is
    not certain: no one part found, a part that is not a name, or a name that is not written at
    that place of the .bogo file. A wrong name is worse than the general x (DESIGN.md 87.14)."""
    if _OPERANDS.match(msg):
        # for one class of a choice (int | None), the type checker marks the left operand alone:
        # the sign it belongs to is the one whose left side that operand is
        ids = {id(n) for n in nodes}
        nodes = [*nodes, *(p for p in ast.walk(f.tree) if (isinstance(p, ast.BinOp) and id(p.left) in ids)
                           or (isinstance(p, ast.AugAssign) and id(p.target) in ids))]
    found = {id(e): e for n in nodes if (e := _maybe_none(n, msg)) is not None}
    if len(found) != 1:
        return ""
    (e,) = found.values()
    name = _dotted(e)
    if not name or not isinstance(e, ast.expr) or e.end_lineno != e.lineno or e.end_col_offset is None:
        return ""
    lines = f.src.text.split("\n")
    p = f.src.place(e.lineno, _col(lines[e.lineno - 1], e.col_offset), e.lineno, _col(lines[e.lineno - 1], e.end_col_offset))
    shown = f.src.lines
    ok = p.end_line == p.line and 1 <= p.line <= len(shown) and shown[p.line - 1][p.col:p.end_col] == name
    return name if ok else ""


_UNFORESEEN = "the type check refuses this line:"
_REPLACES = ("A method with the name of a method of the class it is made from replaces it, and must fit wherever "
             "that one is used.\nGive it the same types, or another name.")
_TYPE_HERE = "Write a type here, such as int, str or IP."
_FIXED = "A value declared Final is set once. Make a new object, or use a name of your own."
_RETURN_OVERRIDE = re.compile(r'^Return type "(.+)" of "(\w+)" incompatible with return type "(.+)" in supertype "(\w+)"$')
_ARG_OVERRIDE = re.compile(r'^Argument \d+ of "(\w+)" is incompatible with supertype "(\w+)"; '
                           r'supertype defines the argument type as "(.+)"$')
_SIGNATURE = re.compile(r'^Signature of "(\w+)" incompatible with supertype "(\w+)"$')
_ABSTRACT = re.compile(r'^Cannot instantiate abstract class "(\w+)" with abstract attributes? (.+)$')
_NOT_A_TYPE = re.compile(r'^(Function|Module|Variable) "([\w.]+)" is not valid as a type$')
_NO_TYPE_ARGS = re.compile(r'^Missing type arguments for generic type "(\w+)"$')
_TYPE_ARGS = re.compile(r'^"(\w+)" expects (no|\d+) type arguments?, but (\d+) given$')
_EQUALITY = re.compile(r'^Non-overlapping (equality|identity) check \(left operand type: "(.+)", right operand type: "(.+)"\)$')
_CONTAINER = re.compile(r'^Non-overlapping container check \(element type: "(.+)", container item type: "(.+)"\)$')
_CALL_FORMS = re.compile(r'^No overload variant of "(\w+)"(?: of "(\w+)")? matches argument types? (.+)$')
_REDEFINED = re.compile(r'^Name "(\w+)" already defined (on line \d+|\(possibly by an import\)|\(by an import\))$')
_COMPREHENSION = re.compile(r"^(List|Set) comprehension has incompatible type \w+\[(.+)\]; expected \w+\[(.+)\]$")
_DICT_COMPREHENSION = re.compile(r'^(Key|Value) expression in dictionary comprehension has incompatible type "(.+)"; '
                                 r'expected type "(.+)"$')
_FINAL = re.compile(r'^Cannot assign to final (?:attribute|name) "(\w+)"$')
_READ_ONLY = re.compile(r'^Property "(\w+)" defined in "(\w+)" is read-only$')
_ASSERT_TYPE = re.compile(r'^Expression is of type "(.+)", not "(.+)"$')
_GENERATOR = 'The return type of a generator function should be "Generator" or one of its supertypes'
_EXAMPLE_TYPES = {"list": "list[int]", "set": "set[int]", "frozenset": "frozenset[int]", "dict": "dict[str, int]",
                  "tuple": "tuple[int, str]"}


def _unliteral(kind: str) -> str:
    """A type the checker writes as Literal[...] said as the type of its value: Literal['1'] is str."""
    def one(m: re.Match[str]) -> str:
        v = m[1]
        return ("str" if v[:1] in "'\"" else "bytes" if v[:2] in ("b'", 'b"') else "bool" if v in ("True", "False")
                else "int" if re.fullmatch(r"-?\d+", v) else m[0])
    return re.sub(r"Literal\[([^\],]+)\]", one, kind)


def _kind(kind: str) -> str:
    """A type with its article when it is not a choice: an int, a list[int], int | None."""
    kind = _unliteral(kind)
    return kind if " | " in kind else _a(kind)


def _names(listed: str) -> list[str]:
    """"f", "g" and "h" -> [f, g, h]"""
    return re.findall(r'"(\w+)"', listed)


def _said_by_code(code: str, msg: str, always: str = "") -> tuple[str, str] | None:
    """The messages that part 4 put in Bogolang's words (DESIGN.md 87.5), chosen by their code."""
    if code == "override":
        m = _RETURN_OVERRIDE.match(msg)
        if m:
            return f"{m[2]} gives back {_kind(m[1])}, but the {m[2]} of {m[4]} that it replaces gives back {_kind(m[3])}", \
                _REPLACES
        m = _ARG_OVERRIDE.match(msg)
        if m:
            return f"this parameter must take {_kind(m[3])}, as in the {m[1]} of {m[2]} that it replaces", _REPLACES
        m = _SIGNATURE.match(msg)
        if m:
            return f"{m[1]} does not take the same parameters as the {m[1]} of {m[2]} that it replaces", _REPLACES
    if code == "abstract" and (m := _ABSTRACT.match(msg)):
        names = _names(m[2])
        if names:
            listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            them = "it" if len(names) == 1 else "them"
            return (f"an object of {m[1]} cannot be made: {m[1]} does not write its method{'s' * (len(names) > 1)} {listed}",
                    f"{m[1]} marks {them} @abstractmethod. Make an object of a class made from {m[1]} that writes {them}.")
    if code == "valid-type" and (m := _NOT_A_TYPE.match(msg)):
        return f"{m[2]} is a {m[1].lower()}, not a type", _TYPE_HERE
    if code == "type-arg":
        m = _NO_TYPE_ARGS.match(msg)
        if m:
            example = _EXAMPLE_TYPES.get(m[1])
            return f"{m[1]} needs the types it holds, in brackets", f"For example:  {example}" if example else ""
        m = _TYPE_ARGS.match(msg)
        if m:
            example = _EXAMPLE_TYPES.get(m[1])
            given = f"{m[3]} {'is' if m[3] == '1' else 'are'} given"
            if m[2] == "no":
                return f"{m[1]} takes no types in brackets, but {given}", "Write it without brackets."
            return (f"{m[1]} takes {m[2]} type{'s' * (m[2] != '1')} in brackets, but {given}",
                    f"For example:  {example}" if example else "")
    if code == "explicit-any" and msg == 'Explicit "Any" is not allowed':
        return ("a type that takes any value cannot be written",
                "Every value has a known type. Write each type in full: a function type lists the types of its inputs.\n"
                "An object of a package with no types is declared Untyped.")
    if code == "comparison-overlap":
        # the words of part 3 (87.13). The text is the same for == and !=, and for in and not in:
        # with the sign unknown, the words true of both, with no "this is always ..." (87.14)
        first = f"this is always {always}: " if always else ""
        m = _EQUALITY.match(msg)
        if m and m[1] == "equality":
            return f"{first}{_one_side(m[2])} is never equal to {_one_side(m[3])}", "Compare two values of the same kind."
        if m:
            return (f"{_kind(m[2])} and {_kind(m[3])} are never the same object",
                    "is asks whether two names hold one object. To compare two values, use == between values of the same kind.")
        m = _CONTAINER.match(msg)
        if m:
            return f"{first}{_one_side(m[1])} is never in a collection of {_either(m[2])}", "Compare two values of the same kind."
    if code == "call-overload" and (m := _CALL_FORMS.match(msg)) and not m[1].startswith("__"):
        kinds = [_kind(k) for k in re.findall(r'"([^"]+)"', m[3])]
        if kinds:
            owner = f" of {_a(m[2])}" if m[2] else ""
            listed = kinds[0] if len(kinds) == 1 else ", ".join(kinds[:-1]) + " and " + kinds[-1]
            return f"{m[1]}(){owner} cannot take {listed}", ""
    if code == "no-redef" and (m := _REDEFINED.match(msg)):
        where = {"(possibly by an import)": ", perhaps by an import", "(by an import)": " by an import"}.get(m[2], " " + m[2])
        return f"{m[1]} is already defined{where}", "Give it another name, or remove one of the two."
    if code == "unused-ignore" and re.fullmatch(r'Unused "type: ignore(\[[\w, -]+\])?" comment', msg):
        return "this # type: ignore is not needed: the check finds nothing to ignore here", "Remove the comment."
    if code == "method-assign" and msg == "Cannot assign to a method":
        return "a method cannot be given a new value", ""
    if code == "str-bytes-safe" and msg.startswith("If x = b'abc' then f\"{x}\""):
        return ("these bytes would show in the text as b'...'",
                "Turn them into a text first, for example  data.decode()\nor write  {data!r}  to show them as they are.")
    if code == "assert-type" and (m := _ASSERT_TYPE.match(msg)):
        got = _unliteral(m[1])
        return f"assert_type finds the type {got if got != m[2] else m[1]}, not {m[2]}", ""
    if code not in ("misc", ""):  # these come with the code misc, or with none (a blocking error)
        return None
    if msg == "Type cannot be declared in assignment to non-self attribute":
        return ("a type can be written on an attribute of self only",
                "Leave out the type here. The type of a field is written in its class.")
    m = _COMPREHENSION.match(msg)
    if m:
        return f"this comprehension makes {m[2]} items, but the {m[1].lower()} holds {m[3]}", _how(m[2], m[3])
    m = _DICT_COMPREHENSION.match(msg)
    if m:
        part = m[1].lower() + "s"
        return f"this comprehension makes {m[2]} {part}, but the dict has {m[3]} {part}", _how(m[2], m[3])
    m = _FINAL.match(msg)
    if m:
        return f"{m[1]} is fixed: it cannot be given a new value", _FIXED
    m = _READ_ONLY.match(msg)
    if m:
        return f"{m[1]} of {m[2]} can be read, not given a value", "Make a new value in its place."
    if msg == 'Method must have at least one argument. Did you forget the "self" argument?':
        return ("this method has no self",
                "A method of an object takes self first:  def f(self) -> None:\n"
                "A method of the class itself is marked @staticmethod.")
    if msg == "Tuple index out of range":
        return "this tuple has no item at this index", "The items of a tuple are counted from 0."
    if msg == _GENERATOR:
        return ("a method with yield gives back an Iterator",
                "Declare it, for example  -> Iterator[int]\nwith  from collections.abc import Iterator  at the top of the file.")
    if msg == "No parent module -- cannot perform relative import":
        return ("from . works only in a project",
                "Outside a project, a file beside this one is imported by its name:  import other")
    return None


def _helper_part(func: str, owner: str | None, n: int) -> str | None:
    """The part of a statement of section 8 that an argument of its helper is, or None."""
    if (func == "check") != (owner in _CHANGE_CLASSES):
        return None
    return _PARTS.get((func, n))


def _said_of_part(part: str, got: str, want: str) -> tuple[str, str]:
    """A wrong value in a part of a statement, in the words of that statement."""
    if "Callable[" in want:  # a condition or a test is written as a lambda: what it gives back counts
        got = (r[1] if (r := _CALLABLE_RESULT.match(got)) else got)
        want = (r[1] if (r := _CALLABLE_RESULT.match(_without_none(want))) else want)
    if want == "bool":
        return f"{part} must be true or false, but this one is {_a(got)}", _BOOL_HINT
    if _may_be_none(got) and not _may_be_none(want):
        return f"{part} cannot take a value that may be None", _TEST_FIRST
    return f"{part} wants {_a(_without_none(want))}, got {_got(got, want)}", _how(got, want)


def _said(msg: str) -> tuple[str, str] | None:
    """The message in Bogolang's words, or None when it is not one known here."""
    if msg.startswith(_UNKNOWN):
        return (_UNKNOWN_TEXT,
                "It comes from code that has no types. Give it a type on the line where it enters,\n"
                "for example:  count: int = ...")
    if _FROM_UNTYPED.match(msg):
        return ("this result has no type yet",
                "It comes from an Untyped object. Give it a new name with its type,\n"
                "for example:  count: int = ...")
    m = _OPERANDS.match(msg)
    if m:
        op, a, b = m.groups()
        if "None" in (a, b) and op in ("<", "<=", ">", ">="):
            # the checker names the mirror of the sign that was written: do not repeat it
            return ("cannot compare a value that may be None",
                    "Test it first, for example:  if x is not None and x <= limit")
        if "None" in (a, b):
            return f"cannot use {op} with a value that may be None", _TEST_FIRST
        hint = "Use combine(a, b) to add two power levels." if (op, a, b) == ("+", "Power", "Power") else ""
        return f"cannot use {op} between {a} and {b}", hint
    m = _OVERLOAD.match(msg)
    if m and m[1] in _SIGNS:
        return f"cannot use {_SIGNS[m[1]]} between {m[2]} and {m[3]}", ""
    m = _UNARY.match(msg)
    if m:
        if _may_be_none(m[2]):
            return f"cannot use {m[1]} with a value that may be None", _TEST_FIRST
        return f"cannot use {m[1]} on {m[2]}", ""
    m = _KEY.match(msg)
    if m:
        return (f"the key gives {m[1]}, which cannot be put in order",
                "Give a value that has an order: a number, a text, a Duration. A value that may be None is tested first.")
    m = _ONE_OPERAND.match(msg)
    if m:
        side, op, kind = m.groups()
        if _may_be_none(kind):
            return f"cannot use {op} with a value that may be None", _TEST_FIRST
        return f"cannot use {op} with {_a(kind)} on the {side}", ""
    m = _ASSIGN.match(msg)
    if m:
        if m[1] == "None":
            return (f"None cannot be put in a variable declared as {m[2]}",
                    f"If it may be empty, declare it as  {m[2]} | None")
        return _value(m[1], m[2])
    m = _HELPER_ARG.match(msg)
    if m and (part := _helper_part(m[2], m[3], int(m[1]))) is not None:
        return _said_of_part(part, m[4], m[5].replace(" | NetconfSession", ""))  # as 0.3.0 said it
    m = _ARG.match(msg)
    if m:
        which = f"argument {m[1]}" if m[1] else m[2]
        if _may_be_none(m[4]) and not _may_be_none(m[5]):
            return f"{m[3]}() cannot take a value that may be None for {which}", _TEST_FIRST
        if "Callable[" in m[4] + m[5]:
            return None
        return f"{m[3]}() wants {_a(_without_none(m[5]))} for {which}, got {_got(m[4], m[5])}", _how(m[4], m[5])
    m = _RETURN.match(msg)
    if m:
        if _may_be_none(m[1]) and not _may_be_none(m[2]):
            return (f"this line may give back None, but the method must give back {_a(m[2])}",
                    f"Test it first, or declare the method  -> {m[2]} | None")
        if "Callable[" in m[1] + m[2]:
            return None
        return f"the method must give back {_a(m[2])}, but this line gives back {_a(m[1])}", _how(m[1], m[2])
    m = _LIST_ITEM.match(msg)
    if m:
        return f"item {int(m[1]) + 1} of this list is {_got(m[2], m[3])}, but the list holds {m[3]}", _how(m[2], m[3])
    m = _DICT_ENTRY.match(msg)
    if m:
        return (f"entry {int(m[1]) + 1} of this dict is {m[2]}: {m[3]}, but the dict holds {m[4]}: {m[5]}",
                _how(m[2], m[4]) or _how(m[3], m[5]))
    m = _MISSING_ARG.match(msg)
    if m:
        names = m[1].replace('"', "")
        if names == "self" and m[3]:
            return (f"{m[3]}.{m[2]}() is called on the class, but it needs an object",
                    f"Make an object of {m[3]} first, or mark the method @staticmethod if it does not use self.")
        return f"{m[2]}() needs a value for {names}", ""
    m = _COUNT.match(msg)
    if m:
        return f"{m[2]}() is given too {m[1]} values", ""
    m = _KEYWORD.match(msg)
    if m:
        return f"{m[2]}() has no parameter named {m[1]}", f"Did you mean {m[3]}?" if m[3] else ""
    m = _NAME.match(msg)
    if m:
        import difflib
        from . import prelude
        near = difflib.get_close_matches(m[1], [*prelude.__all__, *dir(builtins)], n=1, cutoff=0.75)
        return f"the name {m[1]} is not known here", f"Did you mean {near[0]}?" if near else ""
    m = _ATTR.match(msg)
    if m:
        item, whole, kind, name, maybe, loop = m.groups()
        if loop:
            if item == "None":
                return "a for loop cannot go through a value that may be None", _TEST_FIRST
            return (f"a for loop cannot go through {_a(item or kind)}",
                    "It needs a list, a dict, a text or another collection.")
        if item == "None":
            return f"this value may be None, and None has no .{name}", _TEST_FIRST
        kind = item or kind
        if kind.startswith("type[") and kind.endswith("]"):
            kind = f"the class {kind[5:-1]}"
        return f"{kind} has no .{name}", f"Did you mean .{maybe}?" if maybe else ""
    m = _MODULE_ATTR.match(msg)
    if m:
        return f"the module {m[1]} has no name {m[2]}", f"Did you mean {m[3]}?" if m[3] else ""
    m = _NOT_CALLABLE.match(msg)
    if m:
        if _may_be_none(m[1]):
            return "this value may be None, so it cannot be called", _TEST_FIRST
        return f"{_a(m[1])} cannot be called", "Only a function or a class is called with brackets."
    m = _NOT_INDEXABLE.match(msg)
    if m:
        if _may_be_none(m[1]):
            return "cannot use [ ] on a value that may be None", _TEST_FIRST
        return f"cannot use [ ] on {_a(m[1])}", ""
    m = _INDEX.match(msg)
    if m:
        return f"{_a(m[2])} takes {_a(m[3])} in [ ], got {_a(m[1])}", ""
    m = _GETITEM.match(msg)
    if m:
        return f"{_a(m[1])} cannot take {_a(m[2])} in [ ]", ""
    m = _UNPACK_MANY.match(msg)
    if m:
        return f"{m[2]} values are given to {m[1]} names", "Give one name for each value."
    m = _UNPACK_FEW.match(msg)
    if m:
        return f"{m[2]} names wait for values, but only {m[1]} are given", "Give one name for each value."
    if msg in _NO_TYPES:
        return _NO_TYPES[msg]
    if msg == "Missing return statement":
        return ("this method does not always give back a value",
                "Every way through it must end with a return, or declare it  -> ... | None")
    if msg == "No return value expected":
        return ("this method gives back nothing (-> None), so its return takes no value",
                "Write  return  alone, or declare what it gives back, for example  -> int")
    m = _NEED_TYPE.match(msg)
    if m:
        return f"{m[1]} needs a type", f"For example:  {m[2]}" if m[2] else ""
    m = _REDUNDANT.match(msg)
    if m:
        return f"this cast does nothing: the value is already {_a(m[1])}", "Remove the cast."
    m = _TRUTHY.match(msg)
    if m:
        return (f"{m[1]} is a function, and a function is always true here",
                f"Call it: write  {m[1]}()")
    if msg == '"await" outside coroutine ("async def")':
        return "await can only stand in an async method", "Write  async def  for this method, or call without await."
    if _COROUTINE.match(msg):
        return "the result of this async call is not used", ""
    return None


def _plain_note(note: str, about: str) -> str:
    """A note of the type checker under the message `about`, in Bogolang's own words."""
    m = _DEFINED_IN.match(note)
    if m:
        return f"To see what {m[1]} takes:  bogo doc {m[1]}"
    note = _clean(note)
    # DESIGN.md 87.5: notes about the type checker itself say nothing to the engineer
    if note.strip() in _NOTES_LEFT_OUT or note.startswith("See https://mypy"):
        return ""
    if re.match(r"\w+\(\)(?: of an? \w+)? cannot take ", about) and (
            note.strip() == "Possible overload variants:" or note.strip().startswith("def ")):
        return ""  # the forms of a function, in the checker's own notation
    if " does not take the same parameters as the " in about:
        side = {"Superclass:": "The method it replaces:", "Subclass:": "This method:"}.get(note.strip())
        return side or "    " + note.strip()
    m = _VARIANT.match(note)
    kind = re.match(r"cannot use \S+ between (\w+) and", about)
    if m and kind and m[2] in _SIGNS:
        left, right = (m[3], kind[1]) if m[1] else (kind[1], m[3])
        return f"    {left} {_SIGNS[m[2]]} {right} gives {m[4]}"
    m = _GETITEM_VARIANT.match(note)
    kind = re.match(r"an? (\w+) cannot take ", about)
    if m and kind:
        index = re.sub(r"slice\[.*\]", "a:b", m[1]).replace("SupportsIndex", "int")
        return f"    {kind[1]}[{index}] gives {m[2].replace('SupportsIndex', 'int')}"
    m = _SIDE.match(note)
    if m:
        return f"The {m[1].lower()} side is {_a(m[2])}." if not _may_be_none(m[2]) else \
            f"The {m[1].lower()} side is {_without_none(m[2])} or None."
    if note == "Are you missing an await?":
        return "Did you forget await before the call?"
    return "What works:" if note == "Possible overload variants:" else note


_NOTES_LEFT_OUT = ("This violates the Liskov substitution principle",
                   'Perhaps you need "Callable[...]" or a callback protocol?',
                   "Perhaps you meant to use a protocol matching the module structure?")

LOCK_WAIT = 30.0  # seconds a check waits for another check of the same cache; the tests make it short


@contextlib.contextmanager
def _lock(path: Path, wait: float) -> Iterator[bool]:
    """Hold the lock file at path, waiting up to `wait` seconds. Gives False if it was not had.
    The system lets go of it when the process ends, also when it dies."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        f = open(path, "a+b")
    except OSError:
        yield False
        return
    with f:
        end, got = time.monotonic() + wait, False
        while not got:
            try:
                if sys.platform == "win32":
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
            except OSError:
                if time.monotonic() >= end:
                    break
                time.sleep(0.1)
        try:
            yield got
        finally:
            if got and sys.platform == "win32":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def build(entry: Path, root: Path, gen: Path, python: Path | None = None,
          project_edition: str | None = None, lone: bool = False, skip: frozenset[Path] = frozenset(),
          main: bool = False, strict_host_keys: bool = False) -> Build:
    """strict_host_keys: the rule of the project (DESIGN.md 90.45 6.4).
    main: the entry file is to be run, so it must hold the class and the main method a program
    starts in (DESIGN.md 53.4). A file that is only checked may be a library.
    skip: files left out of the build, as if they were not there (bogo test leaves out a
    test file with an error, so that the other files are still checked in full).

    DESIGN.md 77: lone programs share one cache of the type check, a project keeps its own. Two
    checks that fill one cache at the same moment can fail inside the type checker (its database
    is locked), and two checks of one folder empty each other's folder gen-check. So one check at
    a time holds the lock of its cache, for the whole build. A check that waited LOCK_WAIT seconds
    goes on with a cache of its own, made for it and removed after: it never fails for the lock."""
    from .project import home

    cache = home() / "cache" / "mypy" if lone else gen.resolve().parent / "mypy_cache"
    with _lock(cache.with_name(cache.name + ".lock"), LOCK_WAIT) as got:
        if got:
            return _build(entry, root, gen, python, project_edition, lone, skip, main, cache, strict_host_keys)
        with tempfile.TemporaryDirectory(prefix="bogo-mypy-", ignore_cleanup_errors=True) as own:
            return _build(entry, root, gen, python, project_edition, lone, skip, main, Path(own), strict_host_keys)


def _build(entry: Path, root: Path, gen: Path, python: Path | None, project_edition: str | None,
           lone: bool, skip: frozenset[Path], main: bool, cache: Path, strict: bool = False) -> Build:
    root, gen, entry = root.resolve(), gen.resolve(), entry.resolve()
    result = Build(root, gen)
    if gen.name != "gen":  # the folder beside it is emptied below: never accept an arbitrary one
        raise ValueError(f"the folder for generated code must be named gen, not {gen.name}")
    # DESIGN.md 82: the type checker reads its own folder, emptied at every check, so it never finds
    # a module whose source is gone. Only a check uses it, one at a time (the lock). gen is what the
    # runs read: shared by every program of the folder or project and every run of them, it is never
    # emptied, and it gets the text of a file only when the check of that text is clean.
    check = gen.with_name("gen-check")
    shutil.rmtree(check, ignore_errors=True)
    files: dict[str, _File] = {}
    for bogo in (_lone_files(root, entry) if lone else _bogo_files(root, entry)):
        if bogo in skip:
            continue
        raw = ""
        try:
            raw = text_of(bogo)
            src = source_of(bogo, raw, project_edition)
        except BogoError as e:
            result.diags += _m32_literal(raw, e.diags)
            continue
        result.diags += src.warnings
        try:
            with warnings.catch_warnings(record=True) as said:
                warnings.simplefilter("always", SyntaxWarning)
                tree = ast.parse(src.text)
        except SyntaxError as e:
            result.diags.append(_syntax(bogo, src, e))
            continue
        result.diags += _warned(bogo, src, [(w.lineno, str(w.message)) for w in said])
        out = check / bogo.relative_to(root).with_suffix(".py")
        out.parent.mkdir(parents=True, exist_ok=True)
        f = _File(bogo, out, src, tree, _header(tree))
        result.untyped += [_at(bogo, src, n, "note",
                               "an Untyped object: what is done with it is not checked before the program runs")
                           for n in ast.walk(tree) if isinstance(n, ast.AnnAssign)
                           and isinstance(n.annotation, ast.Name) and n.annotation.id == "Untyped"]
        result.diags += _rules(bogo, tree, src, strict)
        if main and bogo == entry:
            result.diags += _main_mistakes(bogo, tree, src)
        _write(out, _with_prelude(src.text, tree, f.header, out))
        files[os.path.normcase(str(out))] = f
        result.sources[out] = (bogo, src, f.header)
    result.diags += _missing_packages([(f.bogo, f.tree, f.src) for f in files.values()], root, python, not lone)
    if not result.ok or not files:
        return result

    unknown_seen: set[tuple[Path, int]] = set()
    written_out: dict[Path, set[tuple[int, int, int, int]]] = {}
    key_lambdas: dict[Path, list[tuple[tuple[int, int], tuple[int, int]]]] = {}
    leftover: list[str] = []
    untyped_files: set[Path] = set()  # files with a method that has no types (said by the checker's own words)
    conditions: dict[int, tuple[Path, tuple[int, int, int, int]]] = {}  # message index: the helper call it is about
    stubbed = _stub_untyped(check, root, [(f.bogo, f.tree) for f in files.values()], python, cache)
    module_lines = {f.bogo: _module_lines(f.tree, stubbed) for f in files.values()} if stubbed else {}
    text, maps = _run_mypy(check, root, [f.out for f in files.values()], python, cache)
    if maps is not None:
        result.types = {f.bogo: maps[f.out] for f in files.values()}
    for raw in text.splitlines():
        m = _LINE.match(raw)
        found = files.get(os.path.normcase(str(Path(m["path"]).resolve()))) if m else None
        shadow = _SHADOW.match(raw)
        if shadow:  # a file named as a module of Python, such as types.bogo
            if shadow["name"]:
                named = files.get(os.path.normcase(str(Path(shadow["path"]).resolve())))
                result.diags.append(Diag(named.bogo if named else entry, 1, 1, 1, "error",
                                         f'a file cannot be named {shadow["name"]}.bogo',
                                         f'Python has a module named {shadow["name"]}, and the two would be mixed up.\n'
                                         "Give the file another name, and its class with it."))
            continue
        bare = _LINE_ONLY.match(raw) if m is None else None
        at_line = files.get(os.path.normcase(str(Path(bare["path"]).resolve()))) if bare else None
        if bare and at_line is not None and bare["lvl"] == "error":
            # DESIGN.md 87.5: a message with a line and no column, as for a "# type: ignore" that is not
            # needed, stands on that line (0.1.1 said "the type checker failed" at line 1)
            result.diags.append(_on_line(at_line, int(bare["l"]), bare["msg"], bare["code"] or ""))
            continue
        if m is None or found is None:
            if raw.strip():
                leftover.append(raw)
            continue
        f = found
        # `name: type = result of an Untyped object` is the line where that result gets its type:
        # it is tested when the program runs, like any value from code with no types
        if _FROM_UNTYPED.match(m["msg"]) and any(n.lineno <= int(m["l"]) - (int(m["l"]) > f.header)
                                                 <= (n.end_lineno or n.lineno) for n in _entry_lines(f.tree)):
            continue
        # DESIGN.md 89.35: `m: Untyped = pkg`, a stubbed package itself, passed before its stub: kept
        if _MODULE_TO_UNTYPED.match(m["msg"]) and int(m["l"]) - (int(m["l"]) > f.header) in module_lines.get(f.bogo, ()):
            continue
        # the place in the written text, its columns in characters from 0, the end not part of it
        at = (int(m["l"]), _chars(f, int(m["l"]), int(m["c"]) - 1), int(m["el"]), _chars(f, int(m["el"]), int(m["ec"])))
        if m["msg"].startswith('Expression type contains "Any"'):
            if f.out not in written_out:
                written_out[f.out] = _written_out(f.out)
            if at in written_out[f.out]:
                continue
        if m["msg"] == 'Expression type contains "Any" (has type "type[type]")':
            continue  # the built-in `type` itself, as in isinstance(x, type): it is not an unknown value
        if m["msg"].startswith(_UNKNOWN[:2]):
            if f.out not in key_lambdas:
                key_lambdas[f.out] = _key_lambdas(f.out)
            if any(a <= at[:2] and at[2:] <= b for a, b in key_lambdas[f.out]):
                continue
        if _KEY_RETURN.match(m["msg"]):
            continue  # said once already, at the key
        if m["lvl"] == "note":
            # a note about a "type: ignore" of a helper form is the checker's own affair (76.23, finding 5)
            if result.diags and result.diags[-1].path == f.bogo and "type: ignore" not in m["msg"]:
                d = result.diags[-1]  # a note explains the message before it
                d = replace(d, hint=(d.hint + "\n" + _plain_note(m["msg"], d.message)).strip())
                # the type checker names the inner class that holds the sign (_Div, _Plain); the kind
                # itself is what "kind sign number" gives (DESIGN.md 76.25)
                inner, own = re.search(r" between (_\w+) and ", d.message), _VARIANT.match(_clean(m["msg"]))
                if inner and own and not own[1] and own[3] == "float":
                    d = replace(d, message=d.message.replace(inner[1], own[4]), hint=d.hint.replace(inner[1], own[4]))
                result.diags[-1] = d
            continue
        # back from the generated file to the .bogo file: undo the added line, then through the map
        line, end_line = (n - 1 if n > f.header else n for n in (at[0], at[2]))
        p = f.src.place(line, at[1], end_line, at[3])
        if "missing a type annotation" in m["msg"] or "missing a return type annotation" in m["msg"]:
            untyped_files.add(f.bogo)
        text_said = m["msg"]
        if m["code"] == "no-redef":  # the line it names is a line of the generated file
            text_said = re.sub(r"on line (\d+)$", lambda k: f"on line {int(k[1]) - (int(k[1]) > f.header)}", text_said)
        # DESIGN.md 87.14: the node at the place gives the sign of a comparison and the name to test
        clean = _clean(text_said)
        nodes = _nodes_at(f, at) if m["code"] == "comparison-overlap" or "None" in clean else []
        msg, hint = _plain(text_said, m["code"] or "", _always(nodes, clean), _none_name(f, nodes, clean))
        if m["msg"].startswith(_UNKNOWN):
            shown = f.src.lines
            if p.line <= len(shown) and shown[p.line - 1][p.col:].startswith("lambda"):
                hint = ("The check cannot follow the types through this lambda. Write a small method with types\n"
                        "and give its name instead, for example:  key=Main.peak_of")
            if (f.bogo, p.line) in unknown_seen:
                continue
            unknown_seen.add((f.bogo, p.line))
        # a condition or a test of a statement is a lambda inside its helper call: what it gives
        # back is said once, by the message of the call, placed on the condition itself
        if _RETURN.match(_clean(m["msg"])):
            inside = next((k for k, (path, span) in conditions.items()
                           if path == f.bogo and span[:2] <= at[:2] and at[2:] <= span[2:]), None)
            if inside is not None:
                d = result.diags[inside]
                result.diags[inside] = replace(d, line=p.line, col=p.col + 1, end_col=p.end_col, end_line=p.end_line)
                continue
        result.diags.append(Diag(f.bogo, p.line, p.col + 1, p.end_col, "error", msg, hint, p.end_line))
        h = _HELPER_ARG.match(_clean(m["msg"]))
        if h and "Callable[" in h[5] and _helper_part(h[2], h[3], int(h[1])) is not None:
            conditions[len(result.diags) - 1] = (f.bogo, at)
    # an "unknown type" message is noise when it only follows from another error:
    # one on the same line, or a function in the same file that has no types
    others = {(d.path, d.line) for d in result.diags if d.level == "error" and d.message != _UNKNOWN_TEXT}
    result.diags = [d for d in result.diags if d.message != _UNKNOWN_TEXT
                    or ((d.path, d.line) not in others and d.path not in untyped_files)]
    if result.types is not None:
        # DESIGN.md 87.3: an Untyped object found by its type. The rule by names stopped the check
        # before the type checker when it found one, so these are lines it did not find. A line
        # with an error already gets nothing more: its types may follow from that error.
        errs = {(d.path, d.line) for d in result.diags if d.level == "error"}
        for f in files.values():
            result.diags += [d for d in _untyped_results(f.bogo, f.tree, f.src, result.types[f.bogo], f.header)
                             if (d.path, d.line) not in errs]
            # DESIGN.md 87.4: two kinds of value that are never equal
            result.diags += [d for d in _never_equal(f.bogo, f.tree, f.src, result.types[f.bogo], f.header)
                             if (d.path, d.line) not in errs]
            # DESIGN.md 91.23: what a change over NETCONF does not take
            result.diags += [d for d in _netconf_changes(f.bogo, f.tree, f.src, result.types[f.bogo], f.header)
                             if (d.path, d.line) not in errs]
    if leftover and result.ok:
        # the type checker said something this code did not understand: never hide it
        result.diags.append(Diag(entry, 1, 1, 1, "error", "the type checker failed", _clean("\n".join(leftover[:20]))))

    if result.ok:
        for f in files.values():
            run = gen / f.out.relative_to(check)
            run.parent.mkdir(parents=True, exist_ok=True)
            _write(run, _with_prelude(_add_tests(f.src.text, f.tree), f.tree, f.header, f.out))
            result.files.append(run)
    return result
