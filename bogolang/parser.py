"""The parser of Bogolang, part 2 (DESIGN.md 76.14): the tokens of the lexer read into the tree.

Bogolang reads what is its own: the lines and blocks, the edition line, the classes, and the
statements of section 8 of the reference with their mistakes. A Python statement it does not
define stays a leaf, for Python's parser to read later.

Where the reference does not settle a case, the reading of the statements.py of 0.1.0 (kept as
tests/oracle_statements.py) and of checker.py is the rule (rule 7): the forms, the messages and
the hints below are theirs, word for word.
"""
from __future__ import annotations

import keyword
import re
from typing import TypeVar

from . import platforms
from .lexer import Mistake, Token, lex
from .tree import DeviceLine, File, Node, PyBlock, PyLine, Section, Span, Statement, walk

EDITIONS: tuple[str, ...] = ("2027",)  # the known editions; reader.py gives them on
_EDITION = re.compile(r"^edition[ \t]+([^\s#=]+)[ \t]*(#.*)?$")

_OPEN, _CLOSE = ("(", "[", "{"), (")", "]", "}")
_BLOCKS = ("if", "elif", "else", "for", "while", "try", "except", "finally", "with", "def", "class")
_FOLLOW = ("elif", "else", "except", "finally", "case")  # a clause that continues the one before it
_EVENTS = ("syslog", "trap", "netflow")
_SECTIONS = ("apply", "rollback", "verify")

_WRITE_IT = ("Write it as:\n  change on d:\n      apply:\n          (device lines)\n"
             "      rollback:\n          (device lines)\n      verify:\n          (tests, one per line)")
_ON = ("on needs what to listen to, from whom, and a block", 'Write it as: on syslog from devices matching "UPDOWN" as e:')
_ALERT = ("alert when needs a condition, a time and a block", "Write it as: alert when r.loss > 5pct for 3min per d as a:")
_ONLY = ("only between needs two times and a zone", 'Write it as: only between time"02:00" and time"04:00" UTC:')
_CLASS_HINT = "Only imports and classes stand at the top of a file. Put this line in a method of a class."
_BODY_HINT = "A class holds fields, methods, classes, rule and on. Put this line in a method."

Parts = dict[str, tuple[int, int]]  # a part by name: its first and last place in the header's code
Bad = tuple[str, str] | tuple[str, str, int]  # a header that has not its form: message, hint, the token to show
N = TypeVar("N", bound=Node)


def parse(text: str, name: str = "", shell: bool = False, fstrings: bool = True) -> File:
    """Read a text into its tree. It raises nothing for a mistake of the text: the mistakes are in
    File.errors. name is the name of the file, kept for the messages of later parts. With shell,
    loose lines may stand at the top. A byte order mark is taken off by the caller.
    fstrings: literals are read in the braces of an f-string (DESIGN.md 76.21 A). Only the proof
    of A.6 turns it off, to show that no program that worked is read otherwise."""
    p = _Parser(text, shell, fstrings)
    f = p.file()
    if p.signs:  # a minus opens a part of a header: read again with it as a sign (DESIGN.md 76.23 B)
        f = _Parser(text, shell, fstrings, frozenset(p.signs)).file()
    f.text = text
    return f


class _Head:
    """The code tokens of one logical line, with their depth in brackets, to find the words of a
    header as the statements.py of 0.1.0 found them."""

    def __init__(self, toks: list[Token], code: list[int]) -> None:
        self.code = code
        self.t = [toks[k] for k in code]
        self.depth: list[int] = []
        d = 0
        for t in self.t:
            d -= t.kind == "op" and t.text in _CLOSE
            self.depth.append(d)
            d += t.kind == "op" and t.text in _OPEN

    def word(self, i: int, *names: str) -> bool:
        return i < len(self.t) and self.t[i].kind == "name" and self.t[i].text in names

    def block(self) -> bool:
        """Does the line end with the colon that opens a block?"""
        return len(self.t) > 1 and self.t[-1].text == ":" and self.t[-1].kind == "op" and self.depth[-1] == 0

    def find(self, name: str, start: int, stop: int | None = None, plain: bool = False) -> int | None:
        """The first place at or after start where name stands as a word of the header, outside
        brackets: between the end of one value and the start of the next (8.0.2), or anywhere
        with plain."""
        for i in range(start, len(self.t) if stop is None else stop):
            if self.depth[i] == 0 and self.word(i, name):
                if plain or (i > 0 and _ends_value(self.t[i - 1]) and i + 1 < len(self.t)
                             and _starts_value(self.t[i + 1])):
                    return i
        return None


def _ends_value(t: Token) -> bool:
    if t.kind == "name":  # True, False and None are values too (DESIGN.md 76.23, ruling 4)
        return not keyword.iskeyword(t.text) or t.text in ("None", "True", "False")
    return t.kind in ("number", "string", "literal") or (t.kind == "op" and t.text in _CLOSE)


def _starts_value(t: Token) -> bool:
    if t.kind == "op":
        return t.text in _OPEN or t.text in ("-", "+", "~")
    return t.kind in ("name", "number", "string", "literal")


def _plain_name(t: Token) -> bool:
    return t.kind == "name" and not keyword.iskeyword(t.text)


_AS_HINT = "Write it as: change on sw revert_after 5min as c:"
_OTHER_NAME = "Give the result another name, for example: change on sw as c:"


def _opener(h: _Head, i: int) -> str:
    """The bracket that opens the depth of the token at i."""
    j = i - 1
    while j >= 0 and h.depth[j] >= h.depth[i]:
        j -= 1
    return h.t[j].text if j >= 0 else ""


def _named(h: _Head, at: int, parts: Parts) -> Bad | None:
    """The five refusals of `as NAME` in a change header, in their order (DESIGN.md 90.44 B2.3); None
    when the name may be used. at: the place of `as`."""
    c, last = h.t, len(h.t) - 1
    after = c[at + 1:last]  # the tokens between as and the colon
    if not after or not _plain_name(after[0]) or (len(after) > 1 and after[1].kind != "name"):
        return "as needs one plain name", _AS_HINT
    if len(after) > 1:
        return "as comes last in change on", _AS_HINT
    name = after[0].text
    if name == "show":
        return "show is the name a verify line reads the device with", _OTHER_NAME
    if name.startswith("__bogo_"):
        return "a name that starts with __bogo_ belongs to Bogolang", _OTHER_NAME
    # case 5: NAME read in the header itself, at any depth and in the braces of an f-string; not after a
    # dot (an attribute), nor as the name of a keyword argument (P3)
    for a, b in parts.values():
        for i in range(a, b + 1):
            t = c[i]
            if t.kind != "name" or t.text != name:
                continue
            if c[i - 1].kind == "op" and c[i - 1].text == ".":
                continue
            if (h.depth[i] > 0 and c[i - 1].kind == "op" and c[i - 1].text in ("(", ",") and i + 1 < len(c)
                    and c[i + 1].kind == "op" and c[i + 1].text == "=" and _opener(h, i) == "("):
                continue  # a keyword argument; in the braces of an f-string `c=` is a read (its debug mark)
            return "the name after as is also used in this header", _OTHER_NAME
    return None


def _form(h: _Head) -> tuple[str, Parts | Bad] | None:
    """The kind and the parts of a header of section 8, or its kind and (message, hint) when it
    has not its form, or None when the line is not one: then it is Python's."""
    c, last = h.t, len(h.t) - 1
    if c[0].kind != "name":
        return None
    w = c[0].text
    parts: Parts
    if w == "for" and h.block():
        at = h.find("in", 2, plain=True)
        if at is None:
            return None
        where = h.find("where", at + 2)
        parallel = h.find("parallel", (where or at) + 2)
        if where is None and parallel is None:
            return None
        parts = {"target": (1, at - 1), "in": (at + 1, (where or parallel or last) - 1)}
        if where is not None:
            parts["where"] = (where + 1, (parallel or last) - 1)
        if parallel is not None:
            if parallel + 1 > last - 1:
                return w, ("parallel needs a number", "Write it as: for d in devices parallel 10:")
            parts["parallel"] = (parallel + 1, last - 1)
        return w, parts

    if w == "wait" and h.word(1, "until"):
        timeout = h.find("timeout", 3)
        if timeout is None and not h.block() and last >= 3 and h.word(last, "timeout") and h.depth[last] == 0:
            return w, ("wait until needs a time after timeout", "Write it as: wait until ready() timeout 2min")
        if timeout is None or h.block():
            return w, ("wait until needs a timeout", "Write it as: wait until ready() timeout 2min")
        every = h.find("every", timeout + 2)
        if every is None and h.word(last, "every") and h.depth[last] == 0 and last > timeout + 1:
            return w, ("wait until needs a time after every", "Write it as: wait until ready() timeout 2min every 10s")
        parts = {"until": (2, timeout - 1), "timeout": (timeout + 1, (every or last + 1) - 1)}
        if every is not None:
            parts["every"] = (every + 1, last)
        return w, parts

    # retry 3: and every 5min: start with a name followed at once by a value, which Python never allows.
    # A bracket may follow the word (76.14, ruling 5): retry (3) every 5s: ends with its colon, so it
    # is no call; the statements.py of 0.1.0 left it to Python, which refuses it.
    # A minus may follow it too: it opens the first part, as a sign (76.23, ruling 6).
    if w in ("retry", "every") and h.block() and last >= 2 and (c[1].kind != "op" or c[1].text in (*_OPEN, "-")) \
            and not (c[1].kind == "name" and keyword.iskeyword(c[1].text)):
        if w == "every":
            return w, {"duration": (1, last - 1)}
        every = h.find("every", 2)
        if every is None and last >= 3 and h.word(last - 1, "every") and h.depth[last - 1] == 0:
            return w, ("retry needs a time after every", "Write it as: retry 3 every 5s:")
        parts = {"number": (1, (every or last) - 1)}
        if every is not None:
            parts["every"] = (every + 1, last - 1)
        return w, parts

    if w == "only" and h.word(1, "between"):
        both = h.find("and", 3, plain=True)
        if not h.block() or both is None or last - both < 3 or c[last - 1].kind not in ("name", "string"):
            return w, _ONLY
        return w, {"between": (2, both - 1), "and": (both + 1, last - 2), "zone": (last - 1, last - 1)}

    # on KIND [tcp] [port N] [address IP] from SENDERS [matching TEXT] [as NAME]:   two names in a row are never
    # Python. tcp is a word of syslog only, and wants a port (DESIGN.md 91.20, P3-B1 and P3-B2).
    if w == "on" and last >= 1 and _plain_name(c[1]):
        if c[1].text not in _EVENTS:
            return w, (f"on {c[1].text} is not known", "Bogolang listens to: on syslog, on trap, on netflow.")
        tcp = h.word(2, "tcp")
        if tcp and c[1].text != "syslog":
            return w, (f"on {c[1].text} takes no tcp", f"Only syslog is heard over TCP: write on {c[1].text} without tcp.")
        at = 3 if tcp else 2  # where the port part starts
        source = h.find("from", at, plain=True)
        if not h.block() or source is None:
            return w, _ON
        addr = h.find("address", at, stop=source, plain=True)
        head = source if addr is None else addr  # where the port part ends
        if tcp and not (h.word(at, "port") and head > at + 1):
            return w, ("on syslog tcp needs a port",
                       "Makers send syslog over TCP to different ports, so there is no default. "
                       "Write the port the devices send to: on syslog tcp port 6514 from devices as e:")
        if (head > at and not (h.word(at, "port") and head > at + 1)) or (addr is not None and source - addr < 2):
            return w, _ON
        named = h.find("as", source + 2, plain=True)
        matching = h.find("matching", source + 2, stop=named)
        stop = matching or named or last
        if stop - 1 < source + 1 or (matching is not None and (named or last) - 1 < matching + 1):
            return w, _ON
        if matching is not None and c[1].text == "netflow":
            return w, ("on netflow takes no matching", "Test the flow with an if in the block.")
        parts = {"kind": (1, 1)}
        if tcp:
            parts["tcp"] = (2, 2)
        if head > at:
            parts["port"] = (at + 1, head - 1)
        if addr is not None:
            parts["address"] = (addr + 1, source - 1)
        parts["from"] = (source + 1, stop - 1)
        if matching is not None:
            parts["matching"] = (matching + 1, (named or last) - 1)
        if named is not None:
            if named + 2 != last or not _plain_name(c[named + 1]):
                return w, ("as needs one plain name", "Write it as: on syslog from devices as e:")
            parts["as"] = (named + 1, named + 1)
        return w, parts

    # watch stays an ordinary name when no every follows a value: watch = 3, watch(x), watch.on
    if w == "watch" and last >= 1:
        every = h.find("every", 2)
        if every is None:
            # watch and x, watch if x else y, watch is None, watch in xs: Python's words that follow a name
            word = c[1].text in ("and", "or", "if", "is", "in") or [t.text for t in c[1:3]] == ["not", "in"]
            if (c[1].kind == "op" or word) and not h.block():
                return None
            return w, ("watch needs every and a time", "Write it as: watch ping(host) every 1s")
        lasting = h.find("for", every + 2, plain=True)
        if lasting == last:
            return w, ("watch needs a time after for", "Write it as: watch ping(host) every 1s for 5min")
        if h.block():
            return w, ("watch is one line, with no block", "Write it as: watch ping(host) every 1s for 5min")
        parts = {"expression": (1, every - 1), "every": (every + 1, (lasting or last + 1) - 1)}
        if lasting is not None:
            parts["for"] = (lasting + 1, last)
        return w, parts

    if w == "alert" and h.word(1, "when"):
        lasting = h.find("for", 3, plain=True)
        if not h.block() or lasting is None:
            return w, _ALERT
        named = h.find("as", lasting + 2, plain=True)
        per = h.find("per", lasting + 2, stop=named)
        stop = per or named or last
        if stop - 1 < lasting + 1 or (per is not None and (named or last) - 1 < per + 1):
            return w, _ALERT
        parts = {"when": (2, lasting - 1), "for": (lasting + 1, stop - 1)}
        if per is not None:
            parts["per"] = (per + 1, (named or last) - 1)
        if named is not None:
            if named + 2 != last or not _plain_name(c[named + 1]):
                return w, ("as needs one plain name", "Write it as: alert when r.loss > 5pct for 3min as a:")
            parts["as"] = (named + 1, named + 1)
        return w, parts

    if w == "change" and h.word(1, "on") and h.block() and last >= 3:
        # change on TARGET [revert_after DURATION] [as NAME]: as stands last (DESIGN.md 90.44 B2)
        named = h.find("as", 3, plain=True)
        head = last if named is None else named  # where the parts before as end
        timer = h.find("revert_after", 3, stop=head)
        if timer is not None and timer + 1 > head - 1:
            return None
        parts = {"on": (2, (timer or head) - 1)}
        if timer is not None:
            parts["revert_after"] = (timer + 1, head - 1)
        if named is not None:
            bad = _named(h, named, parts)
            if bad is not None:
                return w, bad
            parts["as"] = (named + 1, named + 1)
        return w, parts

    if w == "rule" and last >= 4 and c[1].kind == "string" and h.word(2, "for") and _plain_name(c[3]) and h.block():
        parts = {"name": (1, 1), "for": (3, 3)}
        if last == 4:
            return w, parts
        if h.word(4, "where") and last >= 6:
            parts["where"] = (5, last - 1)
            return w, parts
    # rule NAME for d: with a name in place of the text: two names in a row are never Python (76.23, ruling 10)
    if w == "rule" and last >= 4 and _plain_name(c[1]) and h.word(2, "for") and _plain_name(c[3]) and h.block():
        return w, ("the name of a rule is a text in quotes", f'Write it as: rule "{c[1].text}" for {c[3].text}:', 1)
    return None


def _colon(toks: list[Token], code: list[int]) -> int | None:
    """Where the header of a compound statement ends: the first colon outside brackets that is not
    the colon of a lambda. A place in code."""
    depth = lambdas = 0
    for j, k in enumerate(code):
        t = toks[k]
        if t.kind == "name" and t.text == "lambda" and depth == 0:
            lambdas += 1
        elif t.kind == "op":
            if t.text in _OPEN:
                depth += 1
            elif t.text in _CLOSE:
                depth -= 1
            elif t.text == ":" and depth == 0:
                if not lambdas:
                    return j
                lambdas -= 1
    return None


def _cut(d: Token, fstrings: bool) -> tuple[list[list[Token]], str, list[Mistake]]:
    """Cut one device line into its pieces, as statements._parts of 0.1.0 cut it: a text is a group of one
    device token; an expression is a group of its brace, its tokens and its closing brace.
    Returns (groups, mistake, the mistakes of the literals in the expressions)."""
    body, line, col = d.text.rstrip(), d.line, d.col
    out: list[list[Token]] = []
    found: list[Mistake] = []
    start, k = 0, 0  # start: where the text being read began

    def text(end: int) -> None:
        if end > start:
            out.append([Token("device", body[start:end], line, col + start, line, col + end, "", body[start:end])])

    while k < len(body):
        ch = body[k]
        if body.startswith(("{{", "}}"), k):
            k += 2
        elif ch == "}":
            return [], "a single } stands alone in this line", []
        elif ch == "{":
            # ponytail: brackets are counted and quotes skipped; a text of three quotes inside {..} is not handled
            depth, j, quote = 1, k + 1, ""
            while j < len(body) and depth:
                c = body[j]
                if quote:
                    if c == "\\":
                        j += 1
                    elif c == quote:
                        quote = ""
                elif c in "\"'":
                    quote = c
                elif c in "{[(":
                    depth += 1
                elif c in "}])":
                    depth -= 1
                j += 1
            raw = body[k + 1:j - 1]
            expr = raw.strip()
            if depth or not expr:
                return [], "a { in this line is not closed" if depth else "there is nothing between { and }", []
            text(k)
            at = col + k + 1 + len(raw) - len(raw.lstrip())
            lexed = lex(expr, fstrings, line=line, col=at)  # what stands in {..} is Bogolang
            found += lexed.errors
            out.append([Token("op", "{", line, col + k, line, col + k + 1, "", "{"),
                        *[t for t in lexed.tokens if t.kind not in ("newline", "nl", "endmarker")],
                        Token("op", "}", line, col + j - 1, line, col + j, "", "}")])
            start = k = j
        else:
            k += 1
    text(len(body))
    return out, "", found


_PARALLEL = ("parallel cannot stand in a comprehension",
             "A comprehension gives one value, so its turns cannot run at once. "
             "Write a for loop with parallel, and add to a list made before it.")
# reference 8.1.7: the run drops the else block of a parallel loop, as 0.1.0 did (DESIGN.md 76.23 A)
_PARALLEL_ELSE = ("the else block of a parallel loop is not run",
                  "A parallel loop has no else, and the program leaves this block out.\nWrite its lines "
                  "after the loop, without else: a parallel block has no break, so they always run.\n"
                  "In the next edition this is an error.")


def _a_value(t: Token) -> bool:
    """Does a value end with this token (DESIGN.md 76.21 B.2)? A where already taken is no value."""
    if t.kind == "name":
        return t.python == t.text and (not keyword.iskeyword(t.text) or t.text in ("None", "True", "False"))
    return t.kind in ("number", "string", "literal", "fstring_end", "tstring_end") or (t.kind == "op" and t.text in _CLOSE)


def _comprehensions(toks: list[Token]) -> list[Mistake]:
    """where in a comprehension (reference 8.1.5): the name where right after a value, inside the
    brackets of a comprehension, after the in of a for clause at the same depth. Its python is set
    to if: the writer writes if there and maps it back to the word. parallel in that place is a
    mistake (8.1.6). Anywhere else both stay names. Returns the mistakes."""
    found: list[Mistake] = []
    frames: list[list[bool]] = []  # for each open bracket: [a for seen at its depth, the in after it seen]
    prev: Token | None = None  # the code token before this one, in the same logical line
    for t in toks:
        if t.kind in ("newline", "endmarker"):
            frames, prev = [], None
            continue
        if t.kind in ("comment", "nl", "indent", "dedent"):
            continue
        if t.kind == "op" and t.text in _OPEN:
            frames.append([False, False])
        elif t.kind == "op" and t.text in _CLOSE:
            if frames:
                frames.pop()
        elif t.kind == "name" and frames:
            top = frames[-1]
            if t.text == "for":
                top[0] = True
            elif t.text == "in" and top[0]:
                top[1] = True
            elif t.text in ("where", "parallel") and top[1] and prev is not None and _a_value(prev):
                if t.text == "where":
                    t.python = "if"
                else:
                    found.append(Mistake(_PARALLEL[0], t.line, t.col, t.end_col, _PARALLEL[1],
                                         origin="comprehension"))
        prev = t
    return found


class _Parser:
    def __init__(self, text: str, shell: bool, fstrings: bool, signs: frozenset[tuple[int, int]] = frozenset()) -> None:
        self.src = [s.removesuffix("\r") for s in text.split("\n")]
        lexed = lex(text, fstrings, signs=signs)
        self.errors: list[Mistake] = list(lexed.errors)
        self.shell = shell
        self.i = 0
        # each device line cut into its pieces (8.8.3): its first token -> (its last, pieces, mistake, literals)
        self.toks: list[Token] = []
        self.device: dict[int, tuple[int, list[int | Span], str, list[Mistake]]] = {}
        for t in lexed.tokens:
            if t.kind != "device":
                self.toks.append(t)
                continue
            groups, mistake, found = _cut(t, fstrings)
            first = len(self.toks)
            pieces: list[int | Span] = []
            for g in groups or [[t]]:
                at = len(self.toks)
                self.toks += g
                pieces.append(at if len(g) == 1 else Span(at + 1, at + len(g) - 2))
            self.device[first] = (len(self.toks) - 1, [] if mistake else pieces, mistake, found)
        for pieces in [v[1] for v in self.device.values()]:
            for p in pieces:
                if isinstance(p, Span):
                    self._node(p)
        self.errors += _comprehensions(self.toks)
        # reference 4.2.4: a minus that opens a part of a header, or the condition after where in a
        # comprehension, is a sign. Found here when the lexer took it for a subtraction from the word.
        self.signs: set[tuple[int, int]] = set()
        for k, t in enumerate(self.toks):
            if t.text == "where" and t.python == "if":
                self._sign(k + 1)

    # ---------------------------------------------------------------- helpers

    def _node(self, node: N) -> N:
        """Set the places of a node from its first and last token."""
        if self.toks:
            a, b = self.toks[node.first], self.toks[node.last]
            node.line, node.col, node.end_line, node.end_col = a.line, a.col, b.end_line, b.end_col
        return node

    def _sign(self, k: int) -> None:
        """Keep the place of the minus at k when a literal follows it: it is a sign (4.2.4)."""
        if k + 1 < len(self.toks) and self.toks[k].kind == "op" and self.toks[k].text == "-" \
                and self.toks[k + 1].kind == "literal":
            self.signs.add((self.toks[k].line, self.toks[k].col))

    def _say(self, message: str, hint: str, line: int, col: int, end_col: int, level: str = "error",
             origin: str = "") -> None:
        self.errors.append(Mistake(message, line, col, end_col, hint, level, origin))

    def _say_head(self, h: _Head, message: str, hint: str = "", level: str = "error", origin: str = "",
                  at: int | None = None) -> None:
        """A mistake on a header, from its word to its colon or its last token (76.23 C.3), or on
        its token at."""
        a, b = (h.t[0], h.t[-1]) if at is None else (h.t[at], h.t[at])
        self.errors.append(Mistake(message, a.line, a.col, b.end_col, hint, level, origin,
                                   b.end_line if b.end_line != a.line else 0))

    def _say_line(self, line: int, message: str, hint: str = "", level: str = "error") -> None:
        """A mistake shown on the whole line without its indentation: a line of a change or a rule block
        that is not of its form."""
        raw = self.src[line - 1]
        indent = len(raw) - len(raw.lstrip())
        self._say(message, hint, line, indent, max(len(raw.rstrip()), indent + 1), level)

    def _eol(self, start: int) -> int:
        """The place of the line end of the logical line that starts here, or the end of the tokens."""
        k = start
        while k < len(self.toks) and self.toks[k].kind != "newline":
            k += 1
        return k

    def _code(self, start: int, end: int) -> list[int]:
        return [k for k in range(start, end) if self.toks[k].kind not in ("comment", "nl")]

    def _skip(self) -> None:
        """Pass over blank lines and comment lines: tokens of structure."""
        while self.i < len(self.toks) and self.toks[self.i].kind in ("nl", "comment", "newline", "endmarker"):
            self.i += 1

    def _peek(self) -> Token | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def _dedent(self) -> None:
        if self.i < len(self.toks) and self.toks[self.i].kind == "dedent":
            self.i += 1

    def _line(self, first: int, end: int) -> PyLine:
        """A PyLine from first to the last token before the line end at end."""
        self.i = end + 1
        return self._node(PyLine(first, max(first, end - 1)))

    def _end(self, node: N, body: list[Node]) -> N:
        """A block ends at the last token of the last statement of its body."""
        if body:
            node.last = body[-1].last
        return self._node(node)

    # ---------------------------------------------------------------- the file

    def file(self) -> File:
        edition, version = self._edition()
        body: list[Node] = []
        while self.i < len(self.toks):
            body += self._body()
            self.i += 1  # a dedent no block closes: Python's tokenizer never gives one
        f = File(0, max(len(self.toks) - 1, 0), tokens=self.toks, edition=edition, version=version, body=body)
        self._node(f)
        self._rules(body, "top")
        f.errors = sorted(self.errors, key=lambda e: (e.line, e.col))
        return f

    def _edition(self) -> tuple[Span | None, str]:
        """The edition line (3.1): the first line that is neither empty nor a comment. The shell
        reads none, as in 0.1.0: a line of the shell is Python's."""
        if self.shell:
            return None, ""
        for n, s in enumerate(self.src, 1):
            if not s.strip() or s.strip().startswith("#"):
                continue
            m = _EDITION.match(s)
            mine = [k for k, t in enumerate(self.toks) if t.line == n and t.kind not in ("comment", "newline", "nl")]
            if not m or not mine:
                break
            # the lexer's reading of the name of an edition is not Bogolang: 2027a is not a unit
            self.errors = [e for e in self.errors if e.line != n]
            if m[1] not in EDITIONS:
                self._say(f'"{m[1]}" is not a known edition', "Known editions: " + ", ".join(EDITIONS) + ".",
                          n, m.start(1), m.end(1), origin="edition")
            self.i = self._eol(mine[-1]) + 1
            return self._node(Span(mine[0], mine[-1])), m[1]
        self._say("this file does not say which edition it is written for",
                  f'Add "edition {EDITIONS[-1]}" as the first line.', 1, 0, 1, "warning", "edition")
        return None, ""

    # ---------------------------------------------------------------- lines and blocks

    def _body(self, plain: bool = False, match: bool = False) -> list[Node]:
        """The statements up to the dedent that closes this block (not taken) or the end.
        plain: every line is a PyLine (the tests of a rule, of verify). match: the body of a match."""
        out: list[Node] = []
        while True:
            self._skip()
            t = self._peek()
            if t is None or t.kind == "dedent":
                return out
            if t.kind == "indent":  # an indent that no header opened: Python refuses it later
                self.i += 1
                out += self._body(plain)
                self._dedent()
            elif self.i in self.device:  # device text outside a section of a change
                last = self.device[self.i][0]
                out.append(self._node(PyLine(self.i, last)))
                self.i = last + 1
            else:
                out += self._statement(plain, match)

    def _suite(self, plain: bool = False, match: bool = False) -> list[Node]:
        """The indented block after a header that ends its line with a colon."""
        self._skip()
        t = self._peek()
        if t is None or t.kind != "indent":
            return []
        self.i += 1
        body = self._body(plain, match)
        self._dedent()
        return body

    def _statement(self, plain: bool, match: bool) -> list[Node]:
        start = self.i
        end = self._eol(start)
        code = self._code(start, end)
        t0 = self.toks[code[0]]
        if plain:
            return [self._line(code[0], end)]
        if t0.kind == "op" and t0.text == "@":
            return self._decorated(end, code)
        h = _Head(self.toks, code)
        form = _form(h)
        if form is not None:
            return [self._bogo(form[0], form[1], h, end)]
        w = [self.toks[k].text if self.toks[k].kind == "name" else "" for k in code[:2]] + [""]
        kw = w[1] if w[0] == "async" and w[1] in ("def", "for", "with") else w[0]
        colon = _colon(self.toks, code)
        if kw == "match":  # a soft word: a statement only when a block follows the colon
            if colon != len(code) - 1 or len(code) < 3 or not self._indent_after(end):
                kw = ""
        elif kw == "case" and not match:
            kw = ""
        if (kw in _BLOCKS or kw in ("match", "case")) and colon is not None and colon > 0:
            return [self._pyblock(kw, code, colon, end)]
        return [self._line(code[0], end)]

    def _indent_after(self, end: int) -> bool:
        k = end + 1
        while k < len(self.toks) and self.toks[k].kind in ("nl", "comment"):
            k += 1
        return k < len(self.toks) and self.toks[k].kind == "indent"

    def _pyblock(self, kw: str, code: list[int], colon: int, end: int) -> PyBlock:
        header = self._node(Span(code[0], code[colon - 1]))
        at = 2 if self.toks[code[0]].text == "async" else 1  # the place of the name after def or class
        name = self.toks[code[at]].text if kw in ("def", "class") and at < colon else ""
        if colon < len(code) - 1:  # the body on the header's own line: the rest of the line
            body: list[Node] = [self._line(code[colon + 1], end)]
        else:
            self.i = end + 1
            body = self._suite(match=kw == "match")
        node = PyBlock(code[0], max(code[colon], end - 1), keyword=kw, header=header, body=body, name=name)
        return self._end(node, body)

    def _decorated(self, end: int, code: list[int]) -> list[Node]:
        decorators = [self._line(code[0], end)]
        while True:
            self._skip()
            t = self._peek()
            if t is None or t.kind != "op" or t.text != "@":
                break
            e = self._eol(self.i)
            decorators.append(self._line(self._code(self.i, e)[0], e))
        t = self._peek()
        if t is None or t.kind in ("indent", "dedent") or self.i in self.device:
            return list(decorators)
        nodes = self._statement(False, False)
        if isinstance(nodes[0], PyBlock) and nodes[0].keyword in ("def", "class"):
            nodes[0].decorators = decorators
            return nodes
        return [*decorators, *nodes]

    # ---------------------------------------------------------------- the statements of section 8

    def _bogo(self, kind: str, got: Parts | Bad, h: _Head, end: int) -> Node:
        t0 = h.t[0]
        if isinstance(got, tuple):  # a header that has not its form: its tokens stay a PyLine
            self._say_head(h, got[0], got[1], origin="header", at=got[2] if len(got) == 3 else None)
            return self._line(h.code[0], end)
        parts = {n: self._node(Span(h.code[a], h.code[b])) for n, (a, b) in got.items()}
        for part in parts.values():
            self._sign(part.first)
        self.i = end + 1
        body: list[Node] = []
        mark = len(self.errors)
        if h.block():
            body = self._change(h, end) if kind == "change" else self._suite(plain=kind == "rule")
        node = self._end(Statement(h.code[0], max(h.code[-1], end - 1), kind=kind, parts=parts, body=body), body)
        if kind == "rule":
            self._rule_lines(node, h)
        if kind in ("change", "rule"):  # the mistakes of the block itself; a literal keeps its own origin
            for e in self.errors[mark:]:
                e.origin = e.origin or kind
        return node

    def _change(self, h: _Head, end: int) -> list[Node]:
        """The sections of a change block (8.8), with the rules of 8.8.1 and 8.8.2. A block that
        does not start with a section is a change block too (76.14, ruling 4)."""
        head = h.t[0]
        body: list[Node] = []
        seen: list[str] = []
        count = dict.fromkeys(_SECTIONS, 0)
        wrong = False  # an error in this block, after its header
        self._skip()
        t = self._peek()
        if t is not None and t.kind == "indent":
            self.i += 1
            level = self.toks[self.i].col
            while True:
                self._skip()
                t = self._peek()
                if t is None or t.kind == "dedent":
                    break
                if t.kind == "indent":  # the lines under a line that is not a section
                    self.i += 1
                    body += self._body(plain=True)
                    self._dedent()
                    continue
                if self.i in self.device:
                    last = self.device[self.i][0]
                    body.append(self._node(PyLine(self.i, last)))
                    self.i = last + 1
                    continue
                e = self._eol(self.i)
                code = self._code(self.i, e)
                words = [self.toks[k].text for k in code]
                if not (len(words) == 2 and words[0] in _SECTIONS and words[1] == ":" and t.kind == "name"):
                    self._say_line(t.line, "a change block holds only apply:, rollback: and verify:", _WRITE_IT)
                    wrong = True
                    body.append(self._line(code[0], e))
                    continue
                name = words[0]
                if name in seen:
                    self._say_line(t.line, f"{name}: is written twice in this change block")
                    wrong = True
                seen.append(name)
                section = Section(code[0], max(code[1], e - 1), name=name)
                self.i = e + 1
                if name == "verify":
                    section.lines = self._suite(plain=True)
                    count[name] += len(section.lines)
                else:
                    bad, lines = self._device_lines(section)
                    wrong, count[name] = wrong or bad, count[name] + lines
                    self._device_warnings(section)
                body.append(self._end(section, section.lines))
            # a comment line at the level of the sections is not a section, as in 0.1.0 (reference 8.8.1)
            for c in self.toks[end + 1:self.i]:
                if c.kind == "comment" and head.col < c.col <= level and not self.src[c.line - 1][:c.col].strip():
                    self._say_line(c.line, "a change block holds only apply:, rollback: and verify:", _WRITE_IT)
                    wrong = True
            self._dedent()
        if not count["rollback"]:
            self._say_head(h, "this change has no rollback",
                           "A change is refused unless it says how to undo it.\n" + _WRITE_IT)
        elif not count["apply"]:
            self._say_head(h, "this change has no apply lines", _WRITE_IT)
        elif seen[:2] != ["apply", "rollback"] or seen[2:] not in ([], ["verify"]):
            if not wrong:
                self._say_head(h, "the sections of a change come in this order: apply, rollback, verify",
                               _WRITE_IT)
        elif not count["verify"]:
            self._say_head(h, "this change has no verify",
                           "Without a test, a change that went wrong is not noticed and not rolled back.", "warning")
        return body

    def _device_lines(self, section: Section) -> tuple[bool, int]:
        """The device lines of apply or rollback. Returns whether one has a mistake, and how many
        count as lines of the section: as in 0.1.0, a line with a lone brace counts, a line that
        starts to the left of the first line of its section does not."""
        first, wrong, counted = -1, False, 0  # first: the column of the first line of the section
        while self.i < len(self.toks) and (self.toks[self.i].kind == "nl" or self.i in self.device):
            if self.toks[self.i].kind == "nl":
                self.i += 1
                continue
            d = self.toks[self.i]
            last, pieces, mistake, found = self.device[self.i]
            first = d.col if first < 0 else first
            line = self._node(DeviceLine(self.i, last))
            if d.col < first:
                self._say_line(d.line, "this line starts to the left of the first line of its section")
                wrong = True
            elif mistake:
                self._say_line(d.line, mistake, "{name} puts a value in the line. Write {{ and }} for real braces.")
                wrong, counted = True, counted + 1
            else:
                line.pieces = pieces
                self.errors += found
                counted += 1
            section.lines.append(line)
            self.i = last + 1
        return wrong, counted

    def _device_warnings(self, section: Section) -> None:
        """The warnings of DESIGN.md 90.42 point 11, never a refusal, in `rollback` only (correction A):
        an indentation that cannot be read, a tab or uneven indentation, each at its first line (a line
        to the left of the first is already an error); a line that opens a place with nothing under it
        and its sibling after it. A line made by a placeholder is not seen."""
        rows = [d for d in section.lines if isinstance(d, DeviceLine)]
        if not rows or section.name != "rollback":
            return
        first = self.toks[rows[0].first].col
        rows = [d for d in rows if self.toks[d.first].col >= first]
        texts = [self.src[d.line - 1][first:] for d in rows]
        shape = platforms.Shape(texts)
        stop = "this rollback will stop at its first refused line"
        if shape.fault:
            for i, kind in shape.fault:
                if kind in ("tab", "uneven"):
                    what = "a tab in the indentation" if kind == "tab" else "uneven indentation"
                    self._say_line(rows[i].line, f"{what}: {stop}", "", "warning")
            return
        for i, text in enumerate(texts):
            j, nested = shape.next[i], not shape.first(i)
            if not shape.command[i] or not platforms.opens(text, nested) or shape.under(i) or not shape.sibling(i, j):
                continue
            if platforms.opens(texts[j], nested) or texts[j].split()[0].lower() in ("no", "default"):
                continue
            line = text.strip()
            self._say_line(rows[i].line, f"the lines after `{line}` stand at its level; if they belong to it, write "
                           f"them under it; if `{line}` is refused, this rollback stops there", "", "warning")

    def _rule_lines(self, node: Statement, h: _Head) -> None:
        """Each line of a rule is one test on one line (8.9.1), checked line by line as in 0.1.0. head is
        the last line of the header, which may run over several lines (13.2)."""
        tests, level = 0, -1
        head = h.t[-1].end_line
        for n in range(head + 1, (node.body[-1].end_line if node.body else head) + 1):
            raw = self.src[n - 1]
            if not raw.strip():
                continue
            indent = len(raw) - len(raw.lstrip())
            level = indent if level < 0 else level
            text = raw.strip()
            if text.startswith("#"):
                continue
            if indent != level or text.endswith(":"):
                self._say_line(n, "each line of a rule is one test, written on one line",
                               "A rule holds no blocks. Write each test as one line that is true or false.")
                continue
            tests += 1
        if not tests:
            self._say_head(h, "this rule has no test",
                           'Write it as:\n  rule "name" for d:\n      config.has("service password-encryption")')

    # ---------------------------------------------------------------- what stands where (5.1, 5.2, 8.10)

    def _rules(self, nodes: list[Node], place: str) -> None:
        """place: top, class (the body of a class), or empty (anywhere else)."""
        for i, n in enumerate(nodes):
            if place == "top" and not self.shell:
                self._top(n, i == 0)
            elif place == "class":
                self._member(n, i == 0)
            before = nodes[i - 1] if i else None
            if (isinstance(n, PyBlock) and n.keyword == "else" and isinstance(before, Statement)
                    and before.kind == "for" and "parallel" in before.parts):
                t = self.toks[n.first]
                self._say(*_PARALLEL_ELSE, t.line, t.col, t.end_col, "warning", "parallel")
            if isinstance(n, Statement) and n.kind == "on":
                if place != "class" and not (self.shell and place == "top"):  # the shell allows it, as in 0.1.0
                    t = self.toks[n.first]
                    self._say("an on block is written in a class, beside its methods",
                              "Write it in the body of a class, outside every method, loop and block. "
                              "It listens from the moment the class is read.", t.line, t.col, t.col + 2,
                              origin="structure")
                for inner in walk(n.body):
                    if isinstance(inner, Statement) and inner.kind == "change" and inner.parts:
                        t = self.toks[inner.first]
                        self._say("a change cannot be inside an on block",
                                  "The sender of an event can be forged, and it arrives when nobody is "
                                  "watching. Tell a person, with mail(...) or webhook(...).", t.line, t.col, t.col + 6,
                                  origin="structure")
            if isinstance(n, PyBlock):
                self._rules(n.body, "class" if n.keyword == "class" else "")
            elif isinstance(n, Statement):
                self._rules(n.body, "")

    def _pieces_of(self, n: PyLine) -> list[list[Token]]:
        """The statements of a PyLine: its code cut at each ; outside brackets."""
        out: list[list[Token]] = [[]]
        depth = 0
        for t in self.toks[n.first:n.last + 1]:
            if t.kind in ("comment", "nl"):
                continue
            if t.kind == "op":
                depth += (t.text in _OPEN) - (t.text in _CLOSE)
                if t.text == ";" and depth == 0:
                    out.append([])
                    continue
            out[-1].append(t)
        return [p for p in out if p]

    def _top(self, n: Node, first: bool) -> None:
        """5.1: the top of a file holds the edition line, a describing text first, imports, classes."""
        if isinstance(n, PyLine):
            for j, p in enumerate(self._pieces_of(n)):
                words = [t.text for t in p[:2] if t.kind == "name"]
                if words[:1] in (["import"], ["from"]) or words in (["lazy", "import"], ["lazy", "from"]):
                    continue
                if first and j == 0 and _is_text(p):
                    continue
                self._say("code must be inside a class", _CLASS_HINT, p[0].line, p[0].col, p[0].col + 1,
                          origin="structure")
        elif isinstance(n, PyBlock):
            if n.keyword not in ("class", *_FOLLOW):
                self._say_at(n, "code must be inside a class", _CLASS_HINT, "structure")
        elif isinstance(n, Statement) and n.kind != "on":  # an on block at the top has its own message
            self._say_at(n, "code must be inside a class", _CLASS_HINT, "structure")

    def _member(self, n: Node, first: bool) -> None:
        """5.2: the body of a class holds a describing text first, ..., pass, fields, methods,
        classes, type aliases, rule and on."""
        if isinstance(n, PyLine):
            for j, p in enumerate(self._pieces_of(n)):
                if [t.text for t in p] in (["pass"], ["..."]) or (first and j == 0 and _is_text(p)) or _is_field(p):
                    continue
                self._say("this line cannot stand in the body of a class", _BODY_HINT, p[0].line, p[0].col,
                          p[0].col + 1, origin="body")
        elif isinstance(n, PyBlock):
            if n.keyword not in ("def", "class", *_FOLLOW):
                self._say_at(n, "this line cannot stand in the body of a class", _BODY_HINT, "body")
        elif isinstance(n, Statement) and n.kind not in ("rule", "on"):
            self._say_at(n, "this line cannot stand in the body of a class", _BODY_HINT, "body")

    def _say_at(self, n: Node, message: str, hint: str, origin: str) -> None:
        t = self.toks[n.first]
        self._say(message, hint, t.line, t.col, t.col + 1, origin=origin)


def _is_text(p: list[Token]) -> bool:
    """A describing text: strings only, none of them bytes (an f-string is not one)."""
    return all(t.kind == "string" and "b" not in t.text[:t.text.index(t.text[-1])].lower() for t in p)


def _is_field(p: list[Token]) -> bool:
    """An assignment, a field with its type, or a type alias: an = or a : outside brackets that is
    not part of a lambda."""
    depth = lambdas = 0
    for t in p:
        if t.kind == "name" and t.text == "lambda" and depth == 0:
            lambdas += 1
        elif t.kind == "op":
            if t.text in _OPEN:
                depth += 1
            elif t.text in _CLOSE:
                depth -= 1
            elif depth == 0 and t.text == ":" and lambdas:
                lambdas -= 1
            elif depth == 0 and t.text in ("=", ":") and not lambdas:
                return True
    return False
