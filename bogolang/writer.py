"""The writer of Bogolang, part 3 of the parser (DESIGN.md 76.16): the Python text of a tree, and
the map from that text back to the source.

Each line of the source is written on its own line. The text is copied from the source, so plain
Python comes out sign for sign, with its spaces, tabs and line continuations. Only these are
replaced: a literal by its constructor, the edition line by an empty line, the header of a
statement of section 8 by its helper form, and the lines of a change block and of a rule by their
helper calls. A line with a mistake is copied as it is.

The forms are those the front of 0.1.0 wrote (kept in tests/oracle_*.py), sign for sign (rule 9):
the rules of the check, the run and bogo fmt read that text. Where that text looks odd (the two
spaces before the comment of a header, the comment of a test line dropped), it is copied on purpose.
In the comments below, "as 0.1.0" names that front.
"""
from __future__ import annotations

import bisect
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from .lexer import Token
from .tree import DeviceLine, File, Node, Section, Span, Statement, walk

Pos = tuple[int, int]  # a line from 1 and a column from 0, in characters

# The helper form of each header, by its kind and the optional parts it has. {name} is a part of
# the header, copied from the source; LINE, EVENT and JSON are made here; an absent part is
# written as _ABSENT says.
_FORMS: dict[str, str] = {
    "for where": "for {target} in (({target}) for {target} in {in} if {where}):",
    "for parallel": "for {target} in __bogo_parallel__({in}, {parallel}):",
    "for where parallel":
        "for {target} in __bogo_parallel__((({target}) for {target} in {in} if {where}), {parallel}):",
    "wait": "__bogo_wait__(lambda: ({until}), {timeout})",
    "wait every": "__bogo_wait__(lambda: ({until}), {timeout}, {every})",
    "retry": "for __bogo_try__ in __bogo_retry__({number}):",
    "retry every": "for __bogo_try__ in __bogo_retry__({number}, {every}):",
    "every": "for __bogo_tick__ in __bogo_every__({duration}):",
    "only": "if __bogo_window__({between}, {and}, {zone}):",
    "on": ('def __bogo_on_{LINE}__({as}: {EVENT}, __bogo_r__: bool = __bogo_on_{kind}__(locals(), '
           '"__bogo_on_{LINE}__", {port}, {from}, {matching}, {address})) -> None:  # type: ignore[misc]'),
    # on syslog tcp: the word is written as the text "tcp", the last argument (DESIGN.md 91.20, P3-B1)
    "on tcp": ('def __bogo_on_{LINE}__({as}: {EVENT}, __bogo_r__: bool = __bogo_on_{kind}__(locals(), '
               '"__bogo_on_{LINE}__", {port}, {from}, {matching}, {address}, {tcp})) -> None:  # type: ignore[misc]'),
    "watch": "__bogo_watch__(lambda: ({expression}), {every}, {for}, {JSON})",
    "alert": "if __bogo_alert__(__name__, {LINE}, ({when}), {for}, {per}) is not None:",
    "alert as": "if ({as} := __bogo_alert__(__name__, {LINE}, ({when}), {for}, {per})) is not None:",
    "change": "with __bogo_change__({on}) as __bogo_c__:",
    "change revert_after": "with __bogo_change__({on}, {revert_after}) as __bogo_c__:",
    # NAME is bound first, before the device is read (DESIGN.md 90.44 B2.4)
    "change as": "with __bogo_result__() as {as}, __bogo_change__({on}, result={as}) as __bogo_c__:",
    "change revert_after as":
        "with __bogo_result__() as {as}, __bogo_change__({on}, {revert_after}, result={as}) as __bogo_c__:",
    "rule": "for {for}, config, show in __bogo_rule__({name}):",
    "rule where": "for {for}, config, show in __bogo_rule__({name}, lambda {for}: ({where})):",
}
_SHAPES = {"for": ("where", "parallel"), "wait": ("every",), "retry": ("every",), "alert": ("as",),
           "change": ("revert_after", "as"), "rule": ("where",), "on": ("tcp",)}
_ABSENT = {"as": "__bogo_e__", "port": "None", "address": "None", "matching": "None", "for": "None", "per": "None"}
_EVENTS = {"syslog": "SyslogEvent", "trap": "Trap", "netflow": "Flow"}  # what the block of on is given
_SLOT = re.compile(r"(\{\w+\})")
_STRUCTURE = ("newline", "nl", "indent", "dedent", "endmarker")

# one piece of a written line: its start and end there, and either a fixed place, or None and the
# place in the source it was copied from
_Seg = tuple[int, int, "Place | None", int, int]


@dataclass(frozen=True)
class Place:
    """A place in the source: lines from 1, columns from 0 in characters; end_col is not part of it."""
    line: int
    col: int
    end_line: int
    end_col: int


class Written:
    """The Python text of a file, and the map from it back to the source."""

    def __init__(self, text: str, segs: list[list[_Seg]], src: list[str], tokens: list[Token]) -> None:
        self.text = text
        self.lines = src  # the lines of the source, the line end of Windows made plain
        self._segs = segs
        self._starts = [[s[0] for s in line] for line in segs]
        ends = sorted(((t.line, t.col), (t.end_line, t.end_col)) for t in tokens
                      if t.kind not in _STRUCTURE and (t.line, t.col) < (t.end_line, t.end_col))
        self._keys = [a for a, _ in ends]
        self._ends = [b for _, b in ends]
        self._copied: dict[Pos, Pos] | None = None  # made by forward when first asked
        self._pieces: list[tuple[Place, Pos]] = []

    def forward(self, line: int, col: int) -> Pos:
        """The place in the Python text of a place in the source (DESIGN.md 89.5, 89.21 proof B).

        A copied sign gives the first sign it was copied to, so place(forward(p)) gives p back. A
        sign inside a piece the writer wrote (a literal, a header, a line of a change or a rule)
        gives the first sign of that piece, the innermost one when pieces hold each other. A sign
        written as nothing (the edition line, the indentation of a line written as a call, a
        dropped comment) gives the start of its Python line, which has the same number."""
        if self._copied is None:
            self._copied = {}
            seen: set[Place] = set()
            for n, segs in enumerate(self._segs, start=1):
                for start, end, fixed, sl, sc in segs:
                    if fixed is None:
                        for k in range(end - start):
                            self._copied.setdefault((sl, sc + k), (n, start + k))
                    elif fixed not in seen:
                        seen.add(fixed)
                        self._pieces.append((fixed, (n, start)))
        p = (line, col)
        if p in self._copied:
            return self._copied[p]
        # ponytail: a scan of every piece; an index by line if a caller asks for many places
        best: tuple[int, int, Pos] | None = None
        for f, q in self._pieces:
            if (f.line, f.col) <= p < (f.end_line, f.end_col):
                size = (f.end_line - f.line, f.end_col - f.col)
                if best is None or size < best[:2]:
                    best = (*size, q)
        return best[2] if best is not None else (min(max(line, 1), len(self._segs)), 0)

    def place(self, line: int, col: int) -> Place:
        """The place in the source of a place in the written text (rules of the map 1 to 6).

        A copied sign gives the same sign of the source and the end of its token. A space, an
        indentation or a line continuation copied from the source is a copied sign too: it gives
        itself, one sign wide (the ruling on rule 5). A space the writer puts in gives the token
        before it: the two spaces before the comment of a header give its colon. What a literal,
        a header or a device line was written as gives the literal, the header (from its word to
        its colon, or to its last token for wait and watch), or the piece of the device line. What a
        section header or a test of a rule or of verify was written as gives that line itself, never
        the header of its block on another line (DESIGN.md 76.23 C.8).
        A column past the end of a line, and the empty line after the last line end, give the
        end of that source line."""
        n = min(max(line, 1), len(self._segs))
        segs, col = self._segs[n - 1], max(col, 0)
        i = bisect.bisect_right(self._starts[n - 1], col) - 1
        if i < 0 or col >= segs[i][1]:  # past the end of the line: the end of the source line
            end = len(self.lines[n - 1])
            return Place(n, end, n, end)
        start, _, fixed, sl, sc = segs[i]
        if fixed is not None:
            return fixed
        c = sc + col - start  # a copied sign: the same sign of the source, and the end of its token
        k = bisect.bisect_right(self._keys, (sl, c)) - 1
        if k >= 0 and (sl, c) < self._ends[k]:
            return Place(sl, c, *self._ends[k])
        return Place(sl, c, sl, c + 1)  # a space between tokens: that one sign


def write(file: File) -> Written:
    """The Python text of a parsed file, with its map. It raises nothing for a mistake of the program."""
    return _Writer(file).write()


def _at(t: Token) -> Place:
    return Place(t.line, t.col, t.end_line, t.end_col)


def _of(n: Node) -> Place:
    return Place(n.line, n.col, n.end_line, n.end_col)


def _indent(s: str) -> int:
    return len(s) - len(s.lstrip())


class _Writer:
    def __init__(self, f: File) -> None:
        self.f, self.toks = f, f.tokens
        self.src = [s.removesuffix("\r") for s in f.text.split("\n")]  # the line end of Windows made plain
        self.joined = "\n".join(self.src)
        self.starts = [0]
        for s in self.src:
            self.starts.append(self.starts[-1] + len(s) + 1)
        # what is written otherwise than as it stands: a literal, and the where of a comprehension,
        # whose python is if (DESIGN.md 76.21 B)
        self.lits = sorted((t for t in self.toks if t.kind == "literal" or (t.kind == "name" and t.python != t.text)),
                           key=lambda t: (t.line, t.col))
        self.lit_at = [(t.line, t.col) for t in self.lits]
        self.comments = {t.line: t for t in self.toks if t.kind == "comment"}
        self.chunks: list[str] = []
        self.segs: list[list[_Seg]] = [[]]
        self.col = 0

    # ---------------------------------------------------------------- putting text out

    def off(self, p: Pos) -> int:
        return self.starts[p[0] - 1] + p[1]

    def put(self, text: str, place: Place | None, at: Pos = (0, 0)) -> None:
        """Write text: with a place, every sign of it maps there; without, it was copied from at."""
        line, col = at
        for k, piece in enumerate(text.split("\n")):
            if k:
                self.segs.append([])
                self.col, line, col = 0, line + 1, 0
            if piece:
                self.segs[-1].append((self.col, self.col + len(piece), place, line, col))
                self.col, col = self.col + len(piece), col + len(piece)
        self.chunks.append(text)

    def copy(self, a: Pos, b: Pos) -> None:
        if a < b:
            self.put(self.joined[self.off(a):self.off(b)], None, a)

    def emit(self, a: Pos, b: Pos) -> None:
        """The source from a to b, each literal in it written as its constructor (rules 2 and 3)."""
        i = bisect.bisect_left(self.lit_at, a)
        while i < len(self.lits) and self.lit_at[i] < b:
            t = self.lits[i]
            self.copy(a, (t.line, t.col))
            self.put(t.python, _at(t))
            a, i = (t.line, t.end_col), i + 1
        self.copy(a, b)

    def span(self, s: Span) -> tuple[Pos, Pos]:
        a, b = self.toks[s.first], self.toks[s.last]
        return (a.line, a.col), (b.end_line, b.end_col)

    # ---------------------------------------------------------------- the file

    def write(self) -> Written:
        regions: list[tuple[Pos, Pos, Callable[[], None]]] = []
        if self.f.edition is not None:  # rule 4: the edition line is written as an empty line
            n = self.f.edition.line
            regions.append(((n, 0), (n, len(self.src[n - 1])), lambda: None))
        for st in walk(self.f.body):
            if isinstance(st, Statement):
                regions += self.statement(st)
        pos: Pos = (1, 0)
        for a, b, act in sorted(regions, key=lambda r: r[0]):
            if a < pos:  # ponytail: regions never overlap in a file the parser read; skip one if they do
                continue
            self.emit(pos, a)
            act()
            pos = b
        self.emit(pos, (len(self.src), len(self.src[-1])))
        return Written("".join(self.chunks), self.segs, self.src, self.toks)

    def statement(self, st: Statement) -> list[tuple[Pos, Pos, Callable[[], None]]]:
        """The regions a statement of section 8 replaces: its header, and the lines of a change or a rule."""
        t0 = self.toks[st.first]
        end, comment, k = t0, None, st.first  # the last code token of the header, and a comment after it
        while k < len(self.toks) and self.toks[k].kind != "newline":
            t = self.toks[k]
            if t.kind == "comment":
                comment = t
            elif t.kind != "nl":
                end, comment = t, None
            k += 1
        hp = Place(t0.line, t0.col, end.end_line, end.end_col)  # rule 3 of the map: from the word to the colon
        out: list[tuple[Pos, Pos, Callable[[], None]]] = [
            ((t0.line, t0.col), (end.end_line, len(self.src[end.end_line - 1])),
             partial(self.header, st, hp, end, comment))]
        if st.kind in ("change", "rule"):
            lines, n = [], end.end_line + 1  # the lines of the block as 0.1.0 read them: deeper than its header
            while n <= len(self.src) and (not self.src[n - 1].strip() or _indent(self.src[n - 1]) > t0.col):
                if self.src[n - 1].strip():
                    lines.append(n)
                n += 1
            if lines:
                out += self.change(st, lines) if st.kind == "change" else self.rule(lines)
        return out

    # ---------------------------------------------------------------- rule 5: the headers

    def header(self, st: Statement, hp: Place, end: Token, comment: Token | None) -> None:
        """The helper form of a header. When the header runs over several lines, each line break
        between its parts is written as a line continuation before the part that follows it, so the
        form runs over the same lines; a part written twice that runs over lines is written flat."""
        t0 = self.toks[st.first]
        order = sorted(st.parts, key=lambda name: st.parts[name].first)
        breaks: dict[str, int] = {}
        prev: Pos = (t0.line, t0.col)
        for name in order:
            a, b = self.span(st.parts[name])
            breaks[name], prev = self.joined[self.off(prev):self.off(a)].count("\n"), b
        tail = self.joined[self.off(prev):self.off((end.end_line, end.end_col))].count("\n")
        written: dict[str, str] = {}
        shape = [p for p in _SHAPES.get(st.kind, ()) if p in st.parts]
        for piece in _SLOT.split(_FORMS[" ".join([st.kind, *shape])]):
            name = piece[1:-1] if piece.startswith("{") else ""
            if not name:
                self.put(piece, hp)
            elif name == "LINE":
                self.put(str(t0.line), hp)
            elif name == "EVENT":
                self.put(_EVENTS[self.toks[st.parts["kind"].first].text], hp)
            elif name == "JSON":  # the expression as written in Python, kept for the message of watch
                self.put(json.dumps(written["expression"]), hp)
            elif name not in st.parts:
                self.put(_ABSENT[name], hp)
            elif name in written:  # a part written twice: the target of for, the name of rule
                if "\n" in written[name]:
                    s = st.parts[name]
                    flat = [t.python for t in self.toks[s.first:s.last + 1] if t.kind not in ("comment", "nl")]
                    self.put(" ".join(flat), hp)
                else:
                    self.emit(*self.span(st.parts[name]))
            else:
                self.put("\\\n" * breaks[name], hp)
                mark = len(self.chunks)
                zone = self.toks[st.parts[name].first]
                if name in ("zone", "tcp") and zone.kind != "string":  # a bare word, written as a text
                    self.put(f'"{zone.text}"', _at(zone))
                else:
                    self.emit(*self.span(st.parts[name]))
                written[name] = "".join(self.chunks[mark:])
                if name == order[-1]:
                    self.put("\\\n" * tail, hp)
        if comment is not None:  # 0.1.0 wrote two spaces, then the comment
            self.put("  ", _at(end))
            text = comment.text.rstrip()
            self.put(text, None, (comment.line, comment.col))

    # ---------------------------------------------------------------- rule 6: the change block

    def change(self, st: Statement, lines: list[int]) -> list[tuple[Pos, Pos, Callable[[], None]]]:
        """Each line of the block as 0.1.0 wrote it. pad is the indentation of the first line."""
        pad = self.src[lines[0] - 1][:_indent(self.src[lines[0] - 1])]
        sections = {s.line: s for s in st.body if isinstance(s, Section)}
        devices = {d.line: d for s in sections.values() for d in s.lines if isinstance(d, DeviceLine) and d.pieces}
        out: list[tuple[Pos, Pos, Callable[[], None]]] = []
        cur: Section | None = None
        first = -1  # the column of the first line of the section
        for n in lines:
            raw = self.src[n - 1]
            whole = ((n, 0), (n, len(raw)))
            if n in sections:
                cur, first = sections[n], -1
                sp = Place(n, cur.col, n, cur.col + len(cur.name) + 1)  # its own line: the word and its colon (76.23 C.8)
                out.append((*whole, partial(self.put, f'{pad}__bogo_c__.section("{cur.name}")', sp)))
                continue
            if cur is None or _indent(raw) <= cur.col:
                continue  # a line with a mistake: copied
            first = _indent(raw) if first < 0 else first
            if _indent(raw) < first:
                continue
            if cur.name != "verify":
                d = devices.get(n)
                if d is not None:
                    out.append((*whole, partial(self.device, d, pad, first)))
                continue
            body = raw[first:].rstrip()
            here = Place(n, first, n, first + len(body))  # what is written for a test is its own line
            if body.startswith("#"):
                out.append((*whole, partial(self.call, n, pad, first, body, "", "", here)))
                continue
            body = self.no_comment(n, first, body)
            tail = f"), {json.dumps(body, ensure_ascii=False)})"
            here = Place(n, first, n, first + len(body))
            out.append((*whole, partial(self.call, n, pad, first, body, "__bogo_c__.check(lambda show: (", tail, here)))
        return out

    def device(self, d: DeviceLine, pad: str, first: int) -> None:
        """__bogo_c__.line(...): each text in quotes with its braces made single, each {..} in brackets.
        The indentation past the first line of the section stays in the first text, as in 0.1.0."""
        dp = _of(d)
        extra = self.src[d.line - 1][first:self.toks[d.first].col]
        self.put(f"{pad}__bogo_c__.line(", dp)
        for k, p in enumerate(d.pieces):
            if k:
                self.put(", ", dp)
            if isinstance(p, int):
                t = self.toks[p]
                text = (extra if k == 0 else "") + t.text.replace("{{", "{").replace("}}", "}")
                self.put(json.dumps(text, ensure_ascii=False), _at(t))
                continue
            if k == 0 and extra:
                self.put(json.dumps(extra, ensure_ascii=False) + ", ", dp)
            self.put("(", _of(p))
            self.emit(*self.span(p))
            self.put(")", _of(p))
        self.put(")", dp)

    def call(self, n: int, pad: str, start: int, body: str, head: str, tail: str, place: Place) -> None:
        """pad, head, the body of line n from start with its literals, then tail."""
        self.put(pad + head, place)
        self.emit((n, start), (n, start + len(body)))
        self.put(tail, place)

    def no_comment(self, n: int, start: int, body: str) -> str:
        """The body of a test line without the comment at its end, as in 0.1.0."""
        c = self.comments.get(n)
        if c is not None and c.col >= start:
            return self.src[n - 1][start:c.col].rstrip()
        return body

    # ---------------------------------------------------------------- the rule block

    def rule(self, lines: list[int]) -> list[tuple[Pos, Pos, Callable[[], None]]]:
        """Each test as __bogo_expect__((test), "test"). A comment line stays; a comment after a test
        is dropped, as in 0.1.0."""
        level = _indent(self.src[lines[0] - 1])
        out: list[tuple[Pos, Pos, Callable[[], None]]] = []
        for n in lines:
            raw = self.src[n - 1]
            body = raw.strip()
            if body.startswith("#") or _indent(raw) != level or body.endswith(":"):
                continue  # a comment, or a line with a mistake: copied
            body = self.no_comment(n, level, body)
            tail = f"), {json.dumps(body, ensure_ascii=False)})"
            here = Place(n, level, n, level + len(body))  # what is written for a test is its own line (76.23 C.8)
            out.append(((n, 0), (n, len(raw)), partial(self.call, n, raw[:level], level, body, "__bogo_expect__((",
                                                       tail, here)))
        return out
