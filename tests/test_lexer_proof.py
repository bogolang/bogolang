"""The proofs of part 1 of the parser (DESIGN.md 76.12): the same reading as today's reader on
every program we have, and Python read as it is.

The same reading. Today's reader is run in its own passes (change blocks, rule blocks, then the
literals) and each literal it rewrites is taken with its place and its Python text. Compared:
- on a line that no change or rule block rewrote: each literal (line, column, end, Python text)
  and each wrong literal (line, column, end, message), exactly;
- on a line that a change or rule block rewrote, the columns of the reader are those of the
  rewritten line: there the Python texts of the literals and the messages of each line are
  compared, with no column;
  the literals of the lexer there include those of each {..} of a device line, read with lex;
- the device lines: the same lines, and the line the reader writes for each is the one made from
  the lexer's token (the indentation past the first line of its section, the text, the end
  spaces taken off as the reader does).
A program is left out only when the reader or the tokenizer stops before reading it all.

"Today's reader" and "today's statements.py" below are the oracles, tests/oracle_reader.py and
tests/oracle_statements.py: the front as it was just before the parser (0.1.0 with the corrections
of DESIGN.md 74). This text was written while they were still the front in use.
"""

from __future__ import annotations

import io
import re
from collections import Counter
import tokenize
from pathlib import Path

import pytest

import oracle_reader as reader
import oracle_statements as statements
from bogolang.diag import text_of
from bogolang.lexer import lex
from test_docs import blocks

REPO = Path(__file__).resolve().parent.parent
_P = Path("program.bogo")
Row = tuple[int, int, int, str]  # line, column, end, Python text or message

A08 = "conformance/02_source/a08_change_in_text.bogo"
L47 = "conformance/04_literals/l47_capital_prefix.bogo"
L61 = "conformance/04_literals/l61_sign_line_start_in_brackets.bogo"
L62 = "conformance/04_literals/l62_minus_after_none.bogo"
F77 = "conformance/08_statements/f77_change_header_brackets.bogo"
F78 = "conformance/08_statements/f78_change_header_backslash.bogo"
F80 = "conformance/08_statements/f80_section_header_comment.bogo"
_HEADER = "76.15 (13.2 lifted): the header of the change runs over two lines, so its device lines are read as such"
_COMMENT = "76.13 ruling 3: a section header may carry a comment, so its device lines are read as such"
_S2 = "conformance/02_source/"
_A = "76.21 A (13.1 lifted): a literal in the braces of an f-string is read"
_S4 = "conformance/04_literals/"
_S8 = "conformance/08_statements/"
_C79 = "79.1: a comment line between the sections of a change is refused by the parser, as since part 2; 0.1.0 did not see the change block and passed the file to Python"
_D2 = "76.23 D.2: a text with the look of an address or a MAC that is none is one mistake of its own words"

# The differences allowed by DESIGN.md 76.9, 76.12, 76.13 and 76.15, each at its place: (program, line) ->
# (why, what the lexer reads there: a text that one of the mismatches forgiven at that line holds).
# An entry that forgives nothing, or whose reading is not met, fails.
ALLOWED: dict[tuple[str, int], tuple[str, str]] = {
    (L61, 13): ("76.12 and 76.13 (13.7 lifted): a minus at the start of a line inside brackets, after a value, "
                "is a subtraction", "literal (13, 14, 17, 'Gain(3, \"dB\")'): lexer only"),
    # In IP"192.0.2.1" the reader takes the quote after IP for code (its pattern for a text wants no
    # letter before it) and rewrites the address inside the text. The tokenizer reads a text there,
    # and 2.3 says a text is never read. The case expects the error of line 10 either way.
    (L47, 10): ("76.13: the reader reads inside a text that follows a name in capitals; the lexer follows 2.3",
                "literal (10, 15, 24, 'IP(\"192.0.2.1\")'): reader only"),
    (L62, 11): ("76.13 ruling 5: a minus after None is a subtraction, not a sign",
                "literal (11, 20, 23, 'Gain(3, \"dB\")'): lexer only"),
    (A08, 19): ("76.9 fault 1: a change header inside a text of three quotes opens nothing",
                "device line only for the reader"),
    (A08, 21): ("76.9 fault 1: the same text", "device line only for the reader"),
    (A08, 22): ("76.9 fault 1: the same text", "device line only for the reader"),
    (F77, 15): (_HEADER, "from 'vlan 30'"),
    (F77, 17): (_HEADER, "from 'no vlan 30'"),
    (F78, 15): (_HEADER, "from 'vlan 30'"),
    (F78, 17): (_HEADER, "from 'no vlan 30'"),
    # DESIGN.md 90.44 B14: the four cases of a header with as over two lines; no new token, the reason of
    # 76.15 above
    **{(f"conformance/08_statements/{n}.bogo", line): (_HEADER, f"from {text!r}")
       for n, first in (("f118_change_as_brackets_device_error", 15), ("f119_change_as_brackets_name_error", 14),
                        ("f120_change_as_backslash_device_error", 15), ("f121_change_as_backslash_name_error", 14))
       for line, text in ((first, "vlan 30"), (first + 2, "no vlan 30"))},
    (F80, 14): (_COMMENT, "from 'vlan 30'"),
    (F80, 16): (_COMMENT, "from 'no vlan 30'"),
    # Part 5 (76.21 A): a literal in the braces of an f-string or of a template string is read. Each
    # case below was written for that rule; the reader of 0.1.0 read nothing there.
    (_S2 + "a06_fstring_braces.bogo", 11): (_A, "literal (11, 17, 23, 'Rate(20, \"Mbps\")'): lexer only"),
    (_S2 + "a10_fstring_literal_kinds.bogo", 11): (_A, "literal (11, 51, 64, 'Intf(\"Gi1/0/1\")'): lexer only"),
    (_S2 + "a11_fstring_expression.bogo", 13): (_A, "literal (13, 24, 28, 'Duration(5, \"min\")'): lexer only"),
    (_S2 + "a11_fstring_expression.bogo", 14): (_A, "literal (14, 17, 26, 'IP(\"192.0.2.1\")'): lexer only"),
    (_S2 + "a13_fstring_brace_in_format.bogo", 11): (_A, "literal (11, 30, 36, 'Rate(20, \"Mbps\")'): lexer only"),
    # the reader of 0.1.0 took the quote of mac"..." in the braces for the end of the f-string (76.12)
    (_S2 + "a14_fstring_mac_brackets.bogo", 11): (_A, "literal (11, 39, 61, 'MAC(\"00:1a:2b:3c:4d:5e\")'): lexer only"),
    (_S2 + "a16_fstring_equals.bogo", 11): (_A, "literal (11, 17, 23, 'Rate(20, \"Mbps\")'): lexer only"),
    (_S2 + "a17_template_string.bogo", 12): (_A, "literal (12, 25, 31, 'Rate(20, \"Mbps\")'): lexer only"),
    (_S2 + "a18_fstring_forms.bogo", 12): (_A, "literal (12, 19, 25, 'Rate(20, \"Mbps\")'): lexer only"),
    (_S2 + "a18_fstring_forms.bogo", 13): (_A, "literal (13, 32, 35, 'Gain(3, \"dB\")'): lexer only"),
    (_S2 + "a19_fstring_quantity_format.bogo", 11): (_A, "literal (11, 22, 28, 'Rate(20, \"Mbps\")'): lexer only"),
    ("conformance/08_statements/f84_where_comprehension_places.bogo", 15):
        (_A, "literal (15, 45, 51, 'Rate(20, \"Mbps\")'): lexer only"),
    # Part 6 (76.23): the three looks of D.2, each one mistake of its own words on the whole text, and
    # the place of the quantity after a subtraction (C.5)
    (_S4 + "l08_four_digits.bogo", 10): (_D2, '"192.0.2.0001" looks like an address, but a number of it has four digits'),
    (_S4 + "l09_prefix_33.bogo", 10): (_D2, "'the prefix length /33 is out of range'): lexer only"),
    (_S4 + "l18_mac_seven_pairs.bogo", 10):
        (_D2, '"00:1a:2b:3c:4d:5e:6f" looks like a MAC address, but a MAC is six pairs of two hex digits'),
    (_S4 + "l69_looks_of_literals.bogo", 13): (_D2, "'the prefix length /33 is out of range'): lexer only"),
    (_S4 + "l69_looks_of_literals.bogo", 14):
        (_D2, '"192.0.2.1000" looks like an address, but a number of it has four digits'),
    (_S4 + "l69_looks_of_literals.bogo", 15):
        (_D2, '"00:1a:2b:3c:4d:5e:6f" looks like a MAC address, but a MAC is six pairs of two hex digits'),
    (_S4 + "l68_wrong_unit_after_subtraction.bogo", 11):
        ("76.17 ruling 2 and 76.23 C.5: the place of the quantity after a subtraction is the quantity",
         "(11, 25, 29, '\"xyz\" is not a known unit'): lexer only"),
    # DESIGN.md 79.1: a comment line between the sections of a change. 0.1.0 did not see the change
    # block, so it read no device line there; the lexer reads the device lines of each section.
    (_S8 + "f99_comment_between_sections.bogo", 14): (_C79, "from 'vlan 30'"),
    (_S8 + "f99_comment_between_sections.bogo", 16): (_C79, "from 'no vlan 30'"),
}


def _reader(text: str) -> tuple[list[Row], list[Row], set[int], dict[int, str]] | None:
    """What today's reader finds: literals, wrong literals, rewritten lines and device lines."""
    lines = text.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines):  # the edition line, as source_of reads it
        if not line.strip() or line.strip().startswith("#"):
            continue
        m = reader._EDITION.match(line)
        if m:
            if m[1] not in reader.EDITIONS:
                return None
            lines[i] = ""
        break
    t1, changed, _ = statements.rewrite_changes(_P, "\n".join(lines))
    t2, ruled, _ = statements.rewrite_rules(_P, t1)
    t3, edits, errs, _ = reader._rewrite(_P, t2)
    out = t3.split("\n")
    lits = []
    for ln, spans in edits.items():
        for s0, s1, o0, o1 in spans:
            py = out[ln - 1][o0:o1]
            sign = re.match(r"-[ \t]*", py)  # a subtraction: the reader keeps the minus before the call
            if sign:
                s0, py = s0 + sign.end(), py[sign.end():]
            lits.append((ln, s0, s1, py))
    wrong = [(d.line, d.col - 1, d.end_col, d.message) for d in errs]
    device = {n + 1: s for n, s in enumerate(t1.split("\n")) if "__bogo_c__.line(" in s}
    return lits, wrong, changed | ruled, device


def _braces(body: str) -> list[tuple[int, str]]:
    """The place and text of each {..} of a device line, cut as statements._parts cuts them."""
    found, k = [], 0
    while k < len(body):
        if body.startswith(("{{", "}}"), k):
            k += 2
        elif body[k] == "{":
            depth, j, quote = 1, k + 1, ""
            while j < len(body) and depth:
                c = body[j]
                if quote:
                    j += c == "\\"
                    quote = "" if c == quote else quote
                elif c in "\"'":
                    quote = c
                elif c in "{[(":
                    depth += 1
                elif c in "}])":
                    depth -= 1
                j += 1
            found.append((k + 1, body[k + 1:j - 1]))
            k = j
        else:
            k += 1
    return found


def compare(name: str, text: str) -> tuple[list[tuple[int, str]], str]:
    """The mismatches of one program as (line, what), and why it was left out (empty if compared)."""
    got = _reader(text)
    if got is None:
        return [], "the reader stops at its edition line"
    r_lits, r_wrong, rewritten, r_device = got
    lexed = lex(text, fstrings=True)  # as the parser reads since part 5 (76.21 A)
    stops = [e for e in lexed.errors if e.origin == "syntax"]  # the tokenizer stopped (76.23 D.1 gave it words)
    if stops:
        return [], f"the tokenizer stops at line {stops[0].line}: {stops[0].message}"
    src = text.replace("\r\n", "\n").split("\n")
    lits = [(t.line, t.col, t.end_col, t.python) for t in lexed.tokens if t.kind == "literal"]
    wrong = [(e.line, e.col, e.end_col, e.message) for e in lexed.errors]
    bad: list[tuple[int, str]] = []
    first = -1
    for i, t in enumerate(lexed.tokens):
        if t.kind != "device":
            continue
        prev = [x.kind for x in lexed.tokens[:i] if x.kind not in ("nl", "comment", "indent", "dedent")]
        first = first if prev and prev[-1] == "device" else t.col  # the first line of its section
        parts, mistake = statements._parts(src[t.line - 1][first:t.col] + t.text.rstrip())
        out = r_device.get(t.line)
        made = "" if out is None else out[:len(out) - len(out.lstrip())] + \
            "__bogo_c__.line(" + ", ".join(['""'] if mistake else parts) + ")"
        if made != out:
            bad.append((t.line, f"device line: reader {out!r}, lexer {made.strip()!r} from {t.text!r}"))
        if mistake:
            continue  # the reader keeps no value of a line with a lone brace
        for at, expr in _braces(t.text):  # what stands in {..} of a device line is Bogolang
            inner = lex(expr.strip(), True, line=t.line, col=t.col + at + len(expr) - len(expr.lstrip()))
            lits += [(x.line, x.col, x.end_col, x.python) for x in inner.tokens if x.kind == "literal"]
            wrong += [(e.line, e.col, e.end_col, e.message) for e in inner.errors]
    bad += [(n, "device line only for the reader") for n in set(r_device) - {t.line for t in lexed.tokens
                                                                             if t.kind == "device"}]
    for what, theirs, ours in (("literal", r_lits, lits), ("wrong literal", r_wrong, wrong)):
        # exact on the lines kept as written; on the rewritten ones, the texts of each line, no column
        a = Counter(r if r[0] not in rewritten else (r[0], -1, -1, r[3]) for r in theirs)
        b = Counter(r if r[0] not in rewritten else (r[0], -1, -1, r[3]) for r in ours)
        bad += [(r[0], f"{what} {r}: reader only") for r in a - b]
        bad += [(r[0], f"{what} {r}: lexer only") for r in b - a]
    for n, what in sorted(set(bad)):
        if (name, n) in ALLOWED:
            FORGIVEN.setdefault((name, n), []).append(what)
    return [(n, w) for n, w in sorted(set(bad)) if (name, n) not in ALLOWED], ""


FORGIVEN: dict[tuple[str, int], list[str]] = {}  # what each entry of ALLOWED forgave in this run


def _unmet(names: set[str]) -> list[str]:
    """The entries of ALLOWED for these programs that forgave nothing, or not what they say."""
    return [f"{k[0]}:{k[1]}: UNUSED or not met, {v[0]}" for k, v in ALLOWED.items()
            if k[0] in names and not any(v[1] in w for w in FORGIVEN.get(k, []))]


def _prove(programs: list[tuple[str, str]], minimum: int) -> None:
    bad: list[str] = []
    left: list[str] = []
    FORGIVEN.clear()
    for name, text in programs:
        found, why = compare(name, text)
        bad += [f"{name}:{n}: {what}" for n, what in found]
        if why:
            left.append(f"{name}: {why}")
    compared = len(programs) - len(left)
    print(f"\n{compared} of {len(programs)} programs compared; left out:\n  " + "\n  ".join(left))
    assert compared >= minimum, left
    assert not bad, "\n".join(bad)
    assert not _unmet({n for n, _ in programs}), _unmet({n for n, _ in programs})


def test_an_entry_that_forgives_nothing_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(ALLOWED, ("conformance/x.bogo", 1), ("76.0: forgives nothing", "x"))
    FORGIVEN.clear()
    assert _unmet({"conformance/x.bogo"})


def _files(folder: str) -> list[tuple[str, str]]:
    return [(p.relative_to(REPO).as_posix(), text_of(p)) for p in sorted((REPO / folder).rglob("*.bogo"))]


def test_the_same_reading_on_the_conformance_set() -> None:
    _prove(_files("conformance"), 250)


def test_the_same_reading_on_the_examples() -> None:
    _prove(_files("examples"), 13)


def test_the_same_reading_on_the_blocks_of_the_pages() -> None:
    _prove(blocks(False), 40)


def test_python_as_it_is() -> None:
    """On every Python file of bogolang and tests the lexer finds no literal and no mistake, and
    its tokens are the tokenizer's. In the braces of f-strings too (fstrings=True)."""
    # the independent tests of the lexer are written by another hand and are not read here
    files = [p for d in ("bogolang", "tests") for p in sorted((REPO / d).rglob("*.py"))
             if p.name != "test_lexer_independent.py"]
    bad: list[str] = []
    for p in files:
        text = p.read_text(encoding="utf-8")
        want = [(tokenize.tok_name[t.type].lower(), t.string, *t.start, *t.end)
                for t in tokenize.generate_tokens(io.StringIO(text).readline)]
        for fstrings in (False, True):
            lexed = lex(text, fstrings=fstrings)
            got = [(t.kind, t.text, t.line, t.col, t.end_line, t.end_col) for t in lexed.tokens]
            bad += [f"{p.name}:{e.line}:{e.col} ({fstrings=}): {e.message}" for e in lexed.errors]
            bad += [f"{p.name}:{t.line}:{t.col} ({fstrings=}): {t.kind} {t.text!r}" for t in lexed.tokens
                    if t.kind in ("literal", "device")]
            if got != want:
                at = next((i for i, (g, w) in enumerate(zip(got, want)) if g != w), min(len(got), len(want)))
                bad.append(f"{p.name} ({fstrings=}): tokens differ at {want[at:at + 1]} / {got[at:at + 1]}")
    print(f"\n{len(files)} Python files read")
    assert len(files) > 100
    assert not bad, "\n".join(bad)
