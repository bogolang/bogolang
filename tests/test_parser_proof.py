"""The proofs of part 2 of the parser (DESIGN.md 76.14, P2).

Python as it is. Every .py file of the standard library of the engine that runs the tests (not
site-packages), and of bogolang and tests, is parsed. No error and no Statement. Each compound
statement that Python's own ast finds is a PyBlock with the same keyword, the same first line
and the same lines for its body; its clauses (elif, else, except, finally, case) are the
PyBlocks that follow it; its decorators are the same lines. Every PyBlock of the tree is one of
these. Every other statement of ast lies inside one PyLine. And the tokens give the text back:
each token is the text at its place, between two tokens there is only space or a line
continuation, each token is in one leaf at most, and a token in no leaf is a token of structure.
A file is left out only when Python's own ast.parse refuses it, or it cannot be read as text.

The same reading. On the conformance set, the examples and the checked blocks of the pages:
- the lines that hold a statement of section 8, and their kinds, are those that today's
  statements.py rewrites (compared on the lines where neither side reports a mistake);
- each mistake that today's reader, statements.py and the class and on rules of checker.py
  report is in File.errors with the same message, line and hint; and the tree reports no other
  one, but for the class and on rules where today's check never ran them (the reader refused
  the file first, or Python's parser did);
- the warnings are the same.
A program is left out when the lexer stops before reading it all, as in P1.

"Today's reader" and "today's statements.py" below are the oracles, tests/oracle_reader.py and
tests/oracle_statements.py: the front as it was just before the parser (0.1.0 with the corrections
of DESIGN.md 74). This text was written while they were still the front in use.
"""

from __future__ import annotations

import ast
import re
import sysconfig
import time
import tokenize
import warnings
from collections import Counter
from pathlib import Path

import pytest

import oracle_reader as reader
import oracle_statements as statements
from bogolang import checker, parser
from bogolang.diag import BogoError, text_of
from bogolang.parser import parse
from bogolang.tree import DeviceLine, File, Node, PyBlock, PyLine, Section, Span, Statement, walk
from test_docs import blocks

REPO = Path(__file__).resolve().parent.parent
_P = Path("program.bogo")
_KEYWORD = {ast.If: "if", ast.For: "for", ast.AsyncFor: "for", ast.While: "while", ast.Try: "try",
            ast.TryStar: "try", ast.With: "with", ast.AsyncWith: "with", ast.Match: "match",
            ast.FunctionDef: "def", ast.AsyncFunctionDef: "def", ast.ClassDef: "class"}
_STRUCTURE = ("newline", "nl", "indent", "dedent", "comment", "endmarker")
_GAP = re.compile(r"[ \t\f\r\n\\]*")


# ------------------------------------------------------------------ the tokens give the text back

def text_back(text: str, f: File) -> list[str]:
    """Rule 6: the mismatches of one file."""
    bad: list[str] = []
    src = [s.removesuffix("\r") for s in text.split("\n")]
    joined = "\n".join(src)
    starts = [0]
    for s in src:
        starts.append(starts[-1] + len(s) + 1)

    def at(line: int, col: int) -> int:
        return starts[line - 1] + col

    pos = 0
    for k, t in enumerate(f.tokens):
        if t.kind in ("newline", "nl", "dedent", "endmarker"):
            continue
        if t.kind.endswith("string_middle"):
            # Python's tokenizer gives {{ of an f-string as {, at a place that does not fit: the
            # text is the one that follows the token before, with its braces written twice
            want = t.text.replace("{", "{{").replace("}", "}}")
            if joined[pos:pos + len(want)] != want:
                bad.append(f"{t.line}:{t.col}: the text {t.text!r} of an f-string is not there")
            pos += len(want)
            continue
        a, b = at(t.line, t.col), at(t.end_line, t.end_col)
        if joined[a:b] != t.text:
            bad.append(f"{t.line}:{t.col}: token {t.text!r} is not the text there, {joined[a:b]!r}")
        if a < pos or not _GAP.fullmatch(joined[pos:a]):
            bad.append(f"{t.line}:{t.col}: before the token {t.text!r} stands {joined[pos:a]!r}")
        pos = max(pos, b)
    if not _GAP.fullmatch(joined[pos:]):
        bad.append(f"after the last token stands {joined[pos:][:40]!r}")
    seen: Counter[int] = Counter()
    header: set[int] = set()  # the words and colons of the headers of section 8 and of a section
    nodes: list[Node] = list(walk(f.body)) + ([f.edition] if f.edition else [])
    for n in nodes:
        if isinstance(n, DeviceLine):  # its texts are leaves, its braces structure, its expressions Spans
            spans = {k for p in n.pieces if isinstance(p, Span) for k in range(p.first, p.last + 1)}
            for k in range(n.first, n.last + 1):
                if f.tokens[k].kind == "device":
                    seen[k] += 1
                elif k not in spans:
                    header.add(k)
        if isinstance(n, Span):
            seen.update(range(n.first, n.last + 1))
            inside = [x.kind for x in f.tokens[n.first:n.last + 1] if x.kind in ("newline", "indent", "dedent")]
            if inside:
                bad.append(f"{n.line}:{n.col}: a leaf holds {inside}")
        elif isinstance(n, PyBlock):  # the colon of its header
            header.update(k for k in range(n.header.last + 1, n.body[0].first if n.body else n.last + 1)
                          if f.tokens[k].text == ":")
        elif isinstance(n, Statement):
            body = [x.first for x in n.body]
            header.update(range(n.first, min(body) if body else n.last + 1))
        elif isinstance(n, Section):
            header.update(range(n.first, n.lines[0].first if n.lines else n.last + 1))
    for k, t in enumerate(f.tokens):
        if seen[k] > 1:
            bad.append(f"{t.line}:{t.col}: token {t.text!r} is in {seen[k]} leaves")
        elif not seen[k] and t.kind not in _STRUCTURE and k not in header:
            bad.append(f"{t.line}:{t.col}: token {t.kind} {t.text!r} is in no leaf")
    return bad


# ------------------------------------------------------------------ Python as it is

def against_ast(text: str, tree: ast.Module, f: File) -> list[str]:
    """The mismatches between Python's ast and the tree of one Python file."""
    bad: list[str] = []
    src = text.split("\n")

    def col(line: int, offset: int) -> int:  # ast counts bytes, the tree characters
        return len(src[line - 1].encode("utf-8")[:offset].decode("utf-8", "replace"))

    by_line: dict[int, PyBlock] = {}
    after: dict[int, PyBlock] = {}  # a PyBlock (by id) -> the PyBlock next to it in the same body
    lines: dict[int, list[PyLine]] = {}
    bodies: list[list[Node]] = [f.body]
    for n in walk(f.body):
        if isinstance(n, PyBlock):
            if n.line in by_line:
                bad.append(f"{n.line}: two PyBlocks start on this line")
            by_line[n.line] = n
            bodies.append(n.body)
        elif isinstance(n, Statement):
            bad.append(f"{n.line}: a Statement {n.kind}")
            bodies.append(n.body)
        if isinstance(n, PyLine):
            for ln in range(n.line, n.end_line + 1):
                lines.setdefault(ln, []).append(n)
    for body in bodies:
        for a, b in zip(body, body[1:]):
            if isinstance(a, PyBlock) and isinstance(b, PyBlock):
                after[id(a)] = b
    matched: set[int] = set()

    def first_lines(body: list[Node] | list[ast.stmt]) -> list[int]:
        """The first lines of the statements of a body. A clause that continues the one before it
        is part of that statement for ast."""
        return sorted({n.lineno if isinstance(n, ast.stmt) else n.line for n in body
                       if not (isinstance(n, PyBlock) and n.keyword in ("elif", "else", "except", "finally"))})

    def block(line: int, kw: str, body: list[ast.stmt], what: str) -> PyBlock | None:
        b = by_line.get(line)
        if b is None or b.keyword != kw:
            bad.append(f"{line}: ast has {what} '{kw}', the tree has {b.keyword if b else 'no PyBlock'}")
            return None
        matched.add(id(b))
        if kw != "match" and first_lines(b.body) != first_lines(body):
            bad.append(f"{line}: the body of '{kw}': ast {first_lines(body)}, tree {first_lines(b.body)}")
        return b

    def clause(b: PyBlock, kw: str, body: list[ast.stmt], line: int = 0) -> PyBlock | None:
        nb = after.get(id(b))
        if nb is None or nb.keyword != kw or (line and nb.line != line):
            bad.append(f"{b.line}: ast has '{kw}' after '{b.keyword}', the tree has "
                       f"{(nb.keyword, nb.line) if nb else 'nothing'}")
            return None
        if kw != "elif":
            block(nb.line, kw, body, "a clause")
        return nb

    def none_after(b: PyBlock, *kws: str) -> None:
        nb = after.get(id(b))
        if nb is not None and nb.keyword in kws:
            bad.append(f"{b.line}: the tree has '{nb.keyword}' after '{b.keyword}' at {nb.line}, ast has none")

    for node in ast.walk(tree):
        if not isinstance(node, ast.stmt):
            continue
        kw = _KEYWORD.get(type(node))
        if kw is None:  # a simple statement lies inside one PyLine
            start = (node.lineno, col(node.lineno, node.col_offset))
            end = (node.end_lineno or node.lineno, col(node.end_lineno or node.lineno, node.end_col_offset or 0))
            if not any((p.line, p.col) <= start and end <= (p.end_line, p.end_col) for p in lines.get(node.lineno, [])):
                bad.append(f"{node.lineno}: ast has {type(node).__name__} {start}-{end}, in no PyLine")
            continue
        if isinstance(node, ast.If) and src[node.lineno - 1][col(node.lineno, node.col_offset):].startswith("elif"):
            kw = "elif"
        b = block(node.lineno, kw, getattr(node, "body", None) or [], "a statement")
        if b is None:
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if b.name != node.name:
                bad.append(f"{node.lineno}: the name {node.name!r}, the tree has {b.name!r}")
            if [d.line for d in b.decorators] != [d.lineno for d in node.decorator_list]:
                bad.append(f"{node.lineno}: the decorators: ast {[d.lineno for d in node.decorator_list]}, "
                           f"tree {[d.line for d in b.decorators]}")
        if isinstance(node, ast.If):
            o = node.orelse
            if o and isinstance(o[0], ast.If) and len(o) == 1 and \
                    src[o[0].lineno - 1][col(o[0].lineno, o[0].col_offset):].startswith("elif"):
                clause(b, "elif", o, o[0].lineno)
            elif o:
                clause(b, "else", o)
            else:
                none_after(b, "elif", "else")
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            if node.orelse:
                clause(b, "else", node.orelse)
            else:
                none_after(b, "else")
        elif isinstance(node, (ast.Try, ast.TryStar)):
            cur: PyBlock | None = b
            for h in node.handlers:
                cur = clause(cur, "except", h.body, h.lineno) if cur else None
            if node.orelse and cur:
                cur = clause(cur, "else", node.orelse)
            if node.finalbody and cur:
                cur = clause(cur, "finally", node.finalbody)
            if cur:
                none_after(cur, "except", "else", "finally")
        elif isinstance(node, ast.Match):
            got = [(c.keyword, c.line) for c in b.body if isinstance(c, PyBlock)]
            # ast gives a case no line of its own: its pattern may start on a later line, in brackets
            at = [next(n for n in range(c.pattern.lineno, 0, -1) if src[n - 1].lstrip().startswith("case"))
                  for c in node.cases]
            want = [("case", n) for n in at]
            if got != want or len(b.body) != len(want):
                bad.append(f"{node.lineno}: the cases: ast {want}, tree {got}")
            for c, n in zip(node.cases, at):
                block(n, "case", c.body, "a case")
    for n in walk(f.body):
        if isinstance(n, PyBlock) and id(n) not in matched:
            bad.append(f"{n.line}: the tree has a PyBlock '{n.keyword}' that ast has not")
    return bad


def python_file(path: Path) -> tuple[list[str], str]:
    """The mismatches of one Python file, and why it was left out (empty if compared)."""
    try:
        with tokenize.open(path) as fh:  # the encoding the file declares
            text = fh.read()
    except (SyntaxError, UnicodeDecodeError) as e:
        return [], f"cannot be read as text: {e}"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError) as e:
        return [], f"ast.parse refuses it: {type(e).__name__}"
    f = parse(text)
    # Python as it is has no edition line and code at the top: the rules of what stands where
    # (5.1, 5.2) are Bogolang's, and are not judged here. Every other mistake is.
    bad = [f"{e.line}:{e.col}: an {e.level}: {e.message}" for e in f.errors
           if e.message != "this file does not say which edition it is written for" and e.message not in _LATE]
    return bad + against_ast(text, tree, f) + text_back(text, f), ""


def _prove_python(files: list[Path], minimum: int) -> None:
    began = time.perf_counter()
    bad: list[str] = []
    left: list[str] = []
    for p in files:
        found, why = python_file(p)
        bad += [f"{p}:{w}" for w in found]
        if why:
            left.append(f"{p.name}: {why}")
    took = time.perf_counter() - began
    print(f"\n{len(files) - len(left)} of {len(files)} Python files compared in {took:.0f} s; left out "
          f"({len(left)}):\n  " + "\n  ".join(left))
    assert len(files) - len(left) >= minimum, left
    assert not bad, f"{len(bad)} mismatches, the first 40:\n" + "\n".join(bad[:40])


def stdlib_files() -> list[Path]:
    root = Path(sysconfig.get_paths()["stdlib"])
    return sorted(p for p in root.rglob("*.py") if "site-packages" not in p.parts)


def own_files() -> list[Path]:
    # the independent tests of the parser are written by another hand and are not read here
    return [p for d in ("bogolang", "tests") for p in sorted((REPO / d).rglob("*.py"))
            if p.name not in ("test_parser_independent.py", "test_lexer_independent.py")]


def test_python_as_it_is_the_standard_library() -> None:
    # 76.11 counted 2 238 files; the engine on this PC has no test folder in its library and holds
    # 758. Every file there is read; the count asked is what a library without its tests holds.
    _prove_python(stdlib_files(), 600)


def test_python_as_it_is_bogolang_and_its_tests() -> None:
    _prove_python(own_files(), 100)


# ------------------------------------------------------------------ the same reading

Row = tuple[str, int, str]  # message, line, hint
_LATE = ("code must be inside a class", "this line cannot stand in the body of a class",
         "an on block is written in a class, beside its methods", "a change cannot be inside an on block")

_S = "conformance/08_statements/"
_HEADER = "76.14 and 76.15 (13.2 lifted): a header continued over lines is one header; today it is left to Python"

# The differences allowed by DESIGN.md 76.9, 76.13, 76.14 and 76.15, each at its place: (program, line) ->
# (why, what the tree reads there: a text that one of the mismatches forgiven at that line holds).
# An entry that forgives nothing, or whose reading is not met, fails.
ALLOWED: dict[tuple[str, int], tuple[str, str]] = {
    (_S + "f66_header_two_lines.bogo", 10): (_HEADER, "statement for: tree only"),
    (_S + "f69_retry_header_brackets.bogo", 13): (_HEADER, "statement retry: tree only"),
    (_S + "f70_retry_header_backslash.bogo", 13): (_HEADER, "statement retry: tree only"),
    (_S + "f70_retry_header_backslash.bogo", 14):
        ("76.9 fault 2: today the second line of that header is taken for a statement every of its own",
         "statement every: today only"),
    (_S + "f71_where_header_brackets.bogo", 12): (_HEADER, "statement for: tree only"),
    (_S + "f72_where_header_backslash.bogo", 12): (_HEADER, "statement for: tree only"),
    (_S + "f73_wait_header_brackets.bogo", 11): (_HEADER, "statement wait: tree only"),
    (_S + "f74_wait_header_backslash.bogo", 11): (_HEADER, "statement wait: tree only"),
    (_S + "f75_rule_header_brackets.bogo", 8): (_HEADER, "statement rule: tree only"),
    (_S + "f76_rule_header_backslash.bogo", 8): (_HEADER, "statement rule: tree only"),
    (_S + "f79_retry_bracket_after_word.bogo", 13):
        ("76.15 ruling 5: a bracket may follow the word retry; today Python refuses the line",
         "statement retry: tree only"),
    (_S + "f85_parallel_in_comprehension.bogo", 11):
        ("76.21 B.3: parallel in a comprehension is a mistake of Bogolang's own; today Python refuses the line",
         "tree only: 'parallel cannot stand in a comprehension'"),
    **{("conformance/04_literals/" + n, line): (
        "76.23 D.2: a text with the look of an address or a MAC that is none is one mistake of its own words", w)
        for n, line, w in (
            ("l08_four_digits.bogo", 10, "tree only: '\"192.0.2.0001\" looks like an address"),
            ("l09_prefix_33.bogo", 10, "tree only: 'the prefix length /33 is out of range'"),
            ("l18_mac_seven_pairs.bogo", 10, "tree only: '\"00:1a:2b:3c:4d:5e:6f\" looks like a MAC address"),
            ("l69_looks_of_literals.bogo", 13, "tree only: 'the prefix length /33 is out of range'"),
            ("l69_looks_of_literals.bogo", 14, "tree only: '\"192.0.2.1000\" looks like an address"),
            ("l69_looks_of_literals.bogo", 15, "tree only: '\"00:1a:2b:3c:4d:5e:6f\" looks like a MAC address"))},
    ("conformance/04_literals/l67_sign_after_first_word.bogo", 13):
        ("76.24 ruling 1: a minus right after the first word of a header opens its first part; today it is "
         "left to Python", "statement every: tree only"),
    (_S + "f92_word_after_true.bogo", 13):
        ("76.24 ruling 2 (fault 4): True, False and None are values, so the word after them is the word of the header",
         "today only: 'wait until needs a timeout'"),
    (_S + "f91_parallel_else_warning.bogo", 16):
        ("76.23 A: the else of a parallel loop gets a warning of Bogolang's own; today nothing is said",
         "warning tree only: 'the else block of a parallel loop is not run'"),
    ("conformance/02_source/a08_change_in_text.bogo", 17):
        ("76.9 fault 1: a change header inside a text of three quotes opens nothing; today it is rewritten",
         "statement change: today only"),
    # DESIGN.md 79.1 point 3: a word of a header with no value after it
    (_S + "f95_watch_for_no_time.bogo", 11): ("79.1 point 3: a word of a header with no value after it gets words of its own", "tree only: 'watch needs a time after for'"),
    (_S + "f96_retry_every_no_time.bogo", 11): ("79.1 point 3: a word of a header with no value after it gets words of its own; today it is left to Python",
                                               "tree only: 'retry needs a time after every'"),
    (_S + "f97_wait_timeout_no_time.bogo", 11): ("79.1 point 3: a word of a header with no value after it gets words of its own",
                                                "tree only: 'wait until needs a time after timeout'"),
    # DESIGN.md 90.42 point 11: the warnings of the indentation of a change (0.3.0)
    (_S + "f101_rollback_tab_warning.bogo", 17): ("90.42 point 11: the warnings of the indentation of a change, new in 0.3.0; 0.1.0 had none",
                                                  "warning tree only: 'a tab in the indentation"),
    (_S + "f102_rollback_uneven_warning.bogo", 18): ("90.42 point 11: the warnings of the indentation of a change, new in 0.3.0; 0.1.0 had none",
                                                     "warning tree only: 'uneven indentation"),
    (_S + "f103_opener_sibling_warning.bogo", 16): ("90.42 point 11: the warnings of the indentation of a change, new in 0.3.0; 0.1.0 had none",
                                                    "warning tree only: 'the lines after `interface"),
    # DESIGN.md 90.44 B2.3: the refusals of `as NAME` in a change header (0.3.0); 0.1.0 wrote
    # __bogo_change__(d as c) and left the refusal to Python
    **{(_S + n, 11): ("90.44 B2.3: a refusal of as NAME in a change header, new in 0.3.0; today Python refuses the line",
                      f"tree only: {w!r}")
       for n, w in (("f109_change_as_words_after.bogo", "as comes last in change on"),
                    ("f110_change_as_no_plain_name.bogo", "as needs one plain name"),
                    ("f111_change_as_show.bogo", "show is the name a verify line reads the device with"),
                    ("f112_change_as_bogo_name.bogo", "a name that starts with __bogo_ belongs to Bogolang"),
                    ("f116_change_as_name_in_header.bogo", "the name after as is also used in this header"),
                    ("f119_change_as_brackets_name_error.bogo", "as comes last in change on"),
                    ("f121_change_as_backslash_name_error.bogo", "as needs one plain name"))},
    # DESIGN.md 91.20, P3-B1 and P3-B2 (0.4.0, step 3b): on syslog tcp. Today (0.1.0) refuses every on header
    # with the word tcp; the tree reads on syslog tcp port N, and refuses the rest with words of its own.
    **{(_S + n, line): ("91.20 P3-B1 and P3-B2: on syslog tcp is a new form; today refuses every on header with tcp", w)
       for n, line, w in (("f130_on_syslog_tcp.bogo", 15, "today only: 'on needs what to listen to"),
                          ("f131_on_syslog_tcp_no_port.bogo", 9, "tree only: 'on syslog tcp needs a port'"),
                          ("f132_on_trap_netflow_tcp.bogo", 10, "tree only: 'on trap takes no tcp'"),
                          ("f132_on_trap_netflow_tcp.bogo", 13, "tree only: 'on netflow takes no tcp'"),
                          ("f133_on_udp_and_tcp_one_port.bogo", 14, "today only: 'on needs what to listen to"))},
}
FORGIVEN: dict[tuple[str, int], list[str]] = {}  # what each entry of ALLOWED forgave in this run


def _unmet(names: set[str]) -> list[str]:
    """The entries of ALLOWED for these programs that forgave nothing, or not what they say."""
    return [f"{k[0]}:{k[1]}: UNUSED or not met, {v[0]}" for k, v in ALLOWED.items()
            if k[0] in names and not any(v[1] in w for w in FORGIVEN.get(k, []))]


def today(text: str) -> tuple[list[Row], list[Row], set[tuple[int, str]], bool]:
    """What today's code finds: its errors, its warnings, the statements it rewrites (line, kind),
    and whether its class and on rules ran."""
    lines = text.replace("\r\n", "\n").split("\n")
    warned: list[Row] = []
    for i, line in enumerate(lines):  # the edition line, as reader.source_of reads it
        if not line.strip() or line.strip().startswith("#"):
            continue
        m = reader._EDITION.match(line)
        if m:
            if m[1] not in reader.EDITIONS:
                try:
                    reader.source_of(_P, text)
                except BogoError as e:
                    return [(d.message, d.line, d.hint) for d in e.diags], [], set(), False
            lines[i] = ""
        break
    else:
        m = None
    if m is None:
        warned.append(("this file does not say which edition it is written for", 1,
                       f'Add "edition {reader.NEWEST}" as the first line.'))
    t1, changed, notes = statements.rewrite_changes(_P, "\n".join(lines))
    t2, ruled, more = statements.rewrite_rules(_P, t1)
    t3, _, errs, inside = reader._rewrite(_P, t2)
    t4, coarse, more2 = statements.rewrite(_P, t3, inside)
    errors = [d for d in notes if d.level == "error"] + more + errs + more2
    warned += [(d.message, d.line, d.hint) for d in notes if d.level != "error"]
    found: set[tuple[int, str]] = set()
    out1, out2, out3 = t1.split("\n"), t2.split("\n"), t3.split("\n")
    for n in changed:
        if out1[n - 1].lstrip().startswith("with __bogo_change__("):
            found.add((n, "change"))
    for n in ruled:
        if out2[n - 1].lstrip().startswith("for ") and "__bogo_rule__(" in out2[n - 1]:
            found.add((n, "rule"))
    for n in coarse:
        found.add((n, re.match(r"\s*(\w+)", out3[n - 1])[1]))  # type: ignore[index]
    ran = False
    if not errors:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = ast.parse(t4)
            errors += checker._on_mistakes(_P, tree) + checker._class_mistakes(_P, tree)
            ran = True
        except SyntaxError:
            pass
    return [(d.message, d.line, d.hint) for d in errors], warned, found, ran


def same_reading(name: str, text: str) -> tuple[list[tuple[int, str]], str, tuple[int, int]]:
    """The mismatches of one program as (line, what), why it was left out, and how many mistakes
    and statements of today were compared."""
    f = parse(text)
    stops = [e for e in f.errors if e.origin == "syntax"]  # the tokenizer stopped (76.23 D.1 gave it words)
    if stops:
        return [], f"the lexer stops at line {stops[0].line}: {stops[0].message}", (0, 0)
    want, warned, rewritten, ran = today(text)
    got = [(e.message, e.line, e.hint) for e in f.errors if e.level == "error"]
    # the seventh allowed difference (76.15, ruling 4): a change block whose body does not start
    # with a section is one for the tree; today's reader leaves it to Python, which refuses it
    seventh = [(n.line, n.end_line) for n in walk(f.body) if isinstance(n, Statement) and n.kind == "change"
               and (n.line, "change") not in rewritten]
    bad: list[tuple[int, str]] = []
    for r in Counter(want) - Counter(got):
        bad.append((r[1], f"today only: {r[0]!r} hint {r[2]!r}"))
    for r in Counter(got) - Counter(want):
        if not ran and r[0] in _LATE:
            continue  # today's class and on rules did not run on this program
        if any(a <= r[1] <= b for a, b in seventh) and (r[0].startswith(("a change block holds", "this change has"))
                                                       or r[0].endswith(("in this change block", "of its section"))):
            continue
        bad.append((r[1], f"tree only: {r[0]!r} hint {r[2]!r}"))
    mine = [(w.message, w.line, w.hint) for w in f.errors if w.level == "warning"]
    for r in set(warned) ^ set(mine):
        bad.append((r[1], f"warning {'today' if r in warned else 'tree'} only: {r[0]!r}"))
    stated = {(n.line, n.kind) for n in walk(f.body) if isinstance(n, Statement)}
    quiet = {r[1] for r in want} | {r[1] for r in got}
    for line, kind in sorted(stated ^ rewritten):
        if line not in quiet and not (kind == "change" and any(a == line for a, _ in seventh)):
            bad.append((line, f"statement {kind}: {'tree' if (line, kind) in stated else 'today'} only"))
    bad += [(0, f"text back: {w}") for w in text_back(text, f)]
    for n, w in sorted(set(bad)):
        if (name, n) in ALLOWED:
            FORGIVEN.setdefault((name, n), []).append(w)
    return [(n, w) for n, w in sorted(set(bad)) if (name, n) not in ALLOWED], "", (len(want), len(rewritten))


def _prove_same(programs: list[tuple[str, str]], minimum: int) -> None:
    bad: list[str] = []
    left: list[str] = []
    mistakes = stated = 0
    FORGIVEN.clear()
    for name, text in programs:
        found, why, (n, k) = same_reading(name, text)
        mistakes, stated = mistakes + n, stated + k
        bad += [f"{name}:{line}: {what}" for line, what in found]
        if why:
            left.append(f"{name}: {why}")
    compared = len(programs) - len(left)
    print(f"\n{compared} of {len(programs)} programs compared, {mistakes} mistakes and {stated} statements of "
          f"today compared; left out:\n  " + "\n  ".join(left))
    assert compared >= minimum, left
    assert not bad, f"{len(bad)} mismatches, the first 40:\n" + "\n".join(bad[:40])
    assert not _unmet({n for n, _ in programs}), _unmet({n for n, _ in programs})


def test_an_entry_that_forgives_nothing_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(ALLOWED, ("conformance/x.bogo", 1), ("76.0: forgives nothing", "x"))
    FORGIVEN.clear()
    assert _unmet({"conformance/x.bogo"})


def _files(folder: str) -> list[tuple[str, str]]:
    return [(p.relative_to(REPO).as_posix(), text_of(p)) for p in sorted((REPO / folder).rglob("*.bogo"))]


def test_the_same_reading_on_the_conformance_set() -> None:
    _prove_same(_files("conformance"), 250)


def test_the_same_reading_on_the_examples() -> None:
    _prove_same(_files("examples"), 13)


def test_the_same_reading_on_the_blocks_of_the_pages() -> None:
    _prove_same(blocks(False), 40)


def test_the_editions_are_the_readers() -> None:
    assert parser.EDITIONS == reader.EDITIONS


# ------------------------------------------------------------------ the proofs can fail

def test_a_rule_forced_wrong_gives_mismatches_on_python(monkeypatch: pytest.MonkeyPatch) -> None:
    """The colon of a header forced to be the first colon, in brackets too: def f(x: int): breaks."""
    def first_colon(toks: list[object], code: list[int]) -> int | None:
        return next((j for j, k in enumerate(code) if getattr(toks[k], "text") == ":"), None)

    monkeypatch.setattr(parser, "_colon", first_colon)
    found, why = python_file(REPO / "bogolang" / "parser.py")
    assert not why and len(found) > 10, found


def test_a_rule_forced_wrong_gives_mismatches_on_programs(monkeypatch: pytest.MonkeyPatch) -> None:
    """wait until forced to be Python's: the statements and the mistakes of today are missed."""
    real = parser._form

    def no_wait(h: parser._Head) -> object:
        return None if h.t[0].text == "wait" else real(h)

    monkeypatch.setattr(parser, "_form", no_wait)
    programs = [(n, t) for n, t in _files("conformance") if "wait until" in t]
    found = [w for n, t in programs for w in same_reading(n, t)[0]]
    assert len(programs) > 3 and any("statement wait: today only" in w for _, w in found), found
    assert any("today only: 'wait until needs a timeout'" in w for _, w in found), found
