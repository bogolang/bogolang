# The frozen reader.py: the front as it was just before the parser, that is 0.1.0 with the
# corrections of DESIGN.md 74. Kept as the judge of the new parser (DESIGN.md 76.18, 76.20).
# Only its import lines and these comment lines were changed. It is not installed.
"""Stage 1: turn the text of a .bogo file into Python text (DESIGN.md sections 2 and 3).

Bogolang adds the edition line, the bare literals (10.20.30.0/24, 20Mbps), the
prefixed strings (intf"Gi1/0/24") and new statements (see statements.py). A literal is
rewritten into a call such as Net("10.20.30.0/24"). Every rewrite stays on its own line, so a line of the Python
text is the same line of the .bogo file. Columns do move, and `edits` records how.

Known limit: a literal inside the {} of an f-string is not recognised.
"""
from __future__ import annotations

import bisect
import difflib
import json
import keyword
import re
from dataclasses import dataclass, field
from pathlib import Path

import oracle_statements as statements
from bogolang.diag import BogoError, Diag, text_of

EDITIONS: tuple[str, ...] = ("2027",)
NEWEST: str = EDITIONS[-1]

_EDITION = re.compile(r"^edition[ \t]+([^\s#=]+)[ \t]*(#.*)?$")
_PREFIXED = {"intf": "Intf", "vlan": "VlanSet", "mac": "MAC", "time": "ClockTime"}  # ip is decided by its text

# Tried in this order at each position. Strings and comments are matched so that they
# are skipped; ordinary Python numbers and names likewise.
_TOKEN = re.compile(r"""
    (?P<ours>(?<![\w.])(?P<pfx>intf|vlan|ip|mac|time)(?P<q>"[^"\n\\]*"|'[^'\n\\]*'))
  | (?P<str>(?<!\w)(?i:[rbuft]{0,3})(?:\"\"\"[\s\S]*?\"\"\"|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'))
  | (?P<comment>\#[^\n]*)
  | (?P<mac>(?<![\w:.])[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}(?![\w:]))
  | (?P<ip>(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?P<plen>/\d{1,3})?(?!\w|\.\d))
  | (?P<pynum>(?<![\w.])(?:0[xX][\da-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+
                          |\d[\d_]*(?:\.[\d_]*)?(?:[eE][-+]?\d+)?[jJ]?)(?![\w.]))
  | (?P<qty>(?P<sign>-[ \t]*)?(?<![\w.])(?P<num>\d+(?:\.\d+)?)(?P<unit>[A-Za-z]+)(?!\w))
  | (?P<word>[A-Za-z_]\w*|\d[\w.]*)
""", re.VERBOSE)
_UNARY_BEFORE = set("([{,=:+-*/%<>!&|^~@")
_LAST_WORD = re.compile(r"([A-Za-z_]\w*)$")


@dataclass
class Source:
    text: str  # Python text, line for line with the .bogo file
    edition: str
    warnings: list[Diag] = field(default_factory=list)
    # line (1-based) -> [(source start, source end, output start, output end)], 0-based columns, ends exclusive
    edits: dict[int, list[tuple[int, int, int, int]]] = field(default_factory=dict)
    # lines whose statement was rewritten as a whole: an error there is shown on the whole line
    coarse: set[int] = field(default_factory=set)


def source_col(edits: list[tuple[int, int, int, int]], out_col: int, end: bool = False) -> int:
    """Turn a 0-based column of the Python text into the column of the .bogo text."""
    shift = 0
    for s0, s1, o0, o1 in edits:
        if out_col < o0:
            break
        if out_col < o1:
            return s1 - 1 if end else s0  # inside a rewritten literal: point at the literal
        shift = o1 - s1  # everything this line has grown by, up to here
    return out_col - shift


def _is_unary(before: str) -> bool:
    """Is a minus sign that follows this text a sign, not a subtraction?"""
    before = before.rstrip(" \t")
    if not before or before[-1] == "\n" or before[-1] in _UNARY_BEFORE:
        return True
    m = _LAST_WORD.search(before)
    return bool(m and keyword.iskeyword(m.group(1)))


def _rewrite(path: Path, text: str) -> tuple[str, dict[int, list[tuple[int, int, int, int]]], list[Diag], set[int]]:
    from bogolang import net, units  # here, so that reading the edition alone does not load them

    line_starts = [0] + [m.end() for m in re.finditer("\n", text)]
    edits: dict[int, list[tuple[int, int, int, int]]] = {}
    grown: dict[int, int] = {}  # line -> characters added so far on that line
    errors: list[Diag] = []
    inside_text: set[int] = set()  # lines that lie inside a text of several lines

    def fail(m: re.Match[str], message: str, hint: str = "") -> str:
        line = bisect.bisect_right(line_starts, m.start())
        col = m.start() - line_starts[line - 1]
        errors.append(Diag(path, line, col + 1, col + len(m.group()), "error", message, hint))
        return m.group()

    def make(m: re.Match[str], cls: type, *args: object) -> str:
        """Check the value now by building it, then return the call text."""
        try:
            cls(*args)
        except ValueError as e:
            return fail(m, str(e))
        return f"{cls.__name__}({', '.join(json.dumps(a) for a in args)})"

    def sub(m: re.Match[str]) -> str:
        kind = m.lastgroup
        if kind in ("str", "comment", "pynum", "word"):
            if kind == "str" and "\n" in m.group():
                first = bisect.bisect_right(line_starts, m.start())
                inside_text.update(range(first + 1, first + m.group().count("\n") + 1))
            return m.group()
        if kind == "ours":
            body = m.group("q")
            if m.group("pfx") == "ip":
                cls: type = net.Net if "/" in body else net.IP
            else:
                name = _PREFIXED[m.group("pfx")]
                cls = getattr(net, name, None) or getattr(units, name)
            out = make(m, cls, body[1:-1])
        elif kind == "mac":
            out = make(m, net.MAC, m.group())
        elif kind == "ip":
            if m.group("plen"):
                try:
                    net.Net(m.group())
                    cls = net.Net
                except ValueError:
                    cls = net.IfAddr  # the host part is not zero: an address with its prefix
            else:
                cls = net.IP
            out = make(m, cls, m.group())
        else:  # a number followed by letters
            unit, sign = m.group("unit"), m.group("sign") or ""
            if keyword.iskeyword(unit) or keyword.issoftkeyword(unit):
                return m.group()  # Python allows 1if x else y
            known = units.UNITS.get(unit)
            if known is None:
                # the same letters in another case first: 5Kbps is 5kbps, not 5bps
                near = ([u for u in units.UNITS if u.lower() == unit.lower()]
                        or difflib.get_close_matches(unit, list(units.UNITS), 1, 0.5))
                hint = (f"Did you mean {m.group('num')}{near[0]}?" if near
                        else "Known units: " + ", ".join(sorted(units.UNITS)) + ".")
                return fail(m, f'"{unit}" is not a known unit', hint)
            cls = known
            number = float(m.group("num")) if "." in m.group("num") else int(m.group("num"))
            if sign and _is_unary(text[:m.start()]):
                out = make(m, cls, -number, unit)
            else:
                out = make(m, cls, number, unit)
                if out != m.group():
                    out = sign + out
        if out != m.group():
            line = bisect.bisect_right(line_starts, m.start())
            s0 = m.start() - line_starts[line - 1]
            o0 = s0 + grown.get(line, 0)
            edits.setdefault(line, []).append((s0, s0 + len(m.group()), o0, o0 + len(out)))
            grown[line] = grown.get(line, 0) + len(out) - len(m.group())
        return out

    return _TOKEN.sub(sub, text), edits, errors, inside_text


def read_source(path: Path, project_edition: str | None = None) -> Source:
    """Read a .bogo file. Raise BogoError when it cannot be read."""
    return source_of(path, text_of(path), project_edition)


def source_of(path: Path, raw: str, project_edition: str | None = None) -> Source:
    """The same from the text of the file. path is only named in the messages."""
    lines = raw.replace("\r\n", "\n").split("\n")
    edition = None
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = _EDITION.match(line)
        if m:
            edition = m.group(1)
            if edition not in EDITIONS:
                raise BogoError([Diag(path, i + 1, m.start(1) + 1, m.end(1), "error",
                                      f'"{edition}" is not a known edition',
                                      "Known editions: " + ", ".join(EDITIONS) + ".")])
            lines[i] = ""
        break  # only the first real line can be the edition line
    warnings: list[Diag] = []
    if edition is None:
        edition = project_edition or NEWEST
        if project_edition is None:
            warnings.append(Diag(path, 1, 1, 1, "warning",
                                 "this file does not say which edition it is written for",
                                 f'Add "edition {NEWEST}" as the first line.'))
    # change blocks first: their device text must not be read as Bogolang literals
    text, change_lines, notes = statements.rewrite_changes(path, "\n".join(lines))
    errors = [d for d in notes if d.level == "error"]
    warnings += [d for d in notes if d.level != "error"]
    text, rule_lines, more = statements.rewrite_rules(path, text)
    errors += more
    change_lines |= rule_lines
    text, edits, more, inside_text = _rewrite(path, text)
    errors += more
    text, coarse, more = statements.rewrite(path, text, inside_text)
    if errors or more:
        raise BogoError(sorted(errors + more, key=lambda d: (d.line, d.col)))
    return Source(text, edition, warnings, edits, coarse | change_lines)


def read(path: Path, project_edition: str | None = None) -> tuple[str, str, list[Diag]]:
    """Return (python_text, edition, warnings). Raise BogoError if the file cannot be read."""
    s = read_source(path, project_edition)
    return s.text, s.edition, s.warnings
