"""The lexer of Bogolang (DESIGN.md 76.12): Python's own tokenizer, and a joiner above it.

The tokens are those of tokenize.generate_tokens. A run of tokens that touch and has the form
of a literal (192.0.2.0/24, 20Mbps, intf"Gi1/0/24") is joined into one token of kind literal,
with its type and the Python text it is written as. The lines under apply: and rollback: of a
change block are device text: each is one token of kind device, and the tokenizer never gives
a token for them.

The forms, the edges and the Python text of each literal are those of the reader of 0.1.0, kept in tests/oracle_reader.py (rule 7).
"""
from __future__ import annotations

import difflib
import io
import json
import keyword
import re
import tokenize
from dataclasses import dataclass

from . import net, units

_PREFIXED: dict[str, type] = {"intf": net.Intf, "vlan": net.VlanSet, "mac": net.MAC,
                              "time": units.ClockTime}  # ip is decided by its text
_MAC = re.compile(r"(?<![\w:.])[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}(?![\w:])")
# the looks of D.2: pairs of one or two hex digits joined by colons, four pairs or more; four
# numbers of one to four digits joined by dots, with a prefix of any length
_MAC_LOOK = re.compile(r"(?<![\w:.])[0-9A-Fa-f]{1,2}(?::[0-9A-Fa-f]{1,2}){3,}(?![\w:])")
_IP_LOOK = re.compile(r"(?<![\w.])(\d{1,4}(?:\.\d{1,4}){3})(?:/(\d+))?(?!\w|\.\d)")
_IP = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(/\d{1,3})?(?!\w|\.\d)")
# a number of Python, left to Python: 0x1F, 2.5e3, 3j
_PYNUM = re.compile(r"(?<![\w.])(?:0[xX][\da-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+"
                    r"|\d[\d_]*(?:\.[\d_]*)?(?:[eE][-+]?\d+)?[jJ]?)(?![\w.])")
_QTY = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)([A-Za-z]+)(?!\w)")
_CODE = (tokenize.NAME, tokenize.NUMBER, tokenize.OP)  # what a literal may be made of
_SKIP = (tokenize.COMMENT, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER)


@dataclass
class Token:
    kind: str  # literal, device, or the name Python's tokenizer gives, in small letters
    text: str
    line: int  # from 1
    col: int  # from 0, in characters
    end_line: int
    end_col: int
    type: str = ""  # for a literal, the name of its type
    python: str = ""  # the Python text it is written as


@dataclass
class Mistake:
    message: str
    line: int
    col: int
    end_col: int
    hint: str = ""  # what to write in its place
    level: str = "error"  # or warning
    # where it comes from: literal, syntax (the tokenizer stopped), edition, header, change, rule,
    # body (5.2, the body of a class), structure (5.1 and the place of on) or comprehension
    # (parallel in a comprehension, DESIGN.md 76.21 B.3) or parallel (the else of a parallel loop,
    # 76.23 A). The front of the
    # check leaves out body and structure: the check finds those itself (DESIGN.md 76.18, point 3).
    origin: str = ""
    end_line: int = 0  # the line end_col is on, when it is not the line (a header over lines)


@dataclass
class Lexed:
    tokens: list[Token]
    errors: list[Mistake]


def lex(text: str, fstrings: bool = False, line: int = 1, col: int = 0,
        signs: frozenset[tuple[int, int]] = frozenset()) -> Lexed:
    """Read a text into tokens and the mistakes found. It raises nothing for a mistake of the text.

    line and col are where the text starts in its file: col moves the places of the first line
    only. signs: the places of the minuses that open a part of a header (reference 4.2.4,
    DESIGN.md 76.23 B). The parser finds them; before a quantity each is a sign. Every end_col is
    exclusive, as in the tokenizer's own places. A byte order mark is taken off by the caller, as
    text_of does.
    """
    src = [s.removesuffix("\r") for s in text.split("\n")]  # the lines as written
    work = [s + "\n" for s in text.split("\n")]  # what the tokenizer reads
    work[-1] = work[-1][:-1]
    devices: list[Token] = []
    done: set[int] = set()  # section headers whose device lines are set aside
    aside: set[tuple[int, int]] = set()  # places of literals set aside (rule 6)
    errors: list[Mistake] = []
    while True:
        toks, stop = _tokenize(work)
        head = _next_section(toks, done)
        if head is not None:
            done.add(head[0])
            for n in _device_lines(src, *head):
                body = src[n - 1].lstrip()
                devices.append(Token("device", body, n, len(src[n - 1]) - len(body), n, len(src[n - 1]), "", body))
                work[n - 1] = "\n" if work[n - 1].endswith("\n") else ""
            continue
        if stop is not None:
            message, sl, sc = stop
            span = _literal_at(src[sl - 1], sc) if 1 <= sl <= len(src) else None
            if span is not None and (sl, span[0]) not in aside:
                # the tokenizer stopped at a literal: read it as a name of the same length
                aside.add((sl, span[0]))
                w = work[sl - 1]
                work[sl - 1] = w[:span[0]] + "_" * (span[1] - span[0]) + w[span[1]:]
                continue
            errors.append(_stopped(message, sl, sc, src, toks))
        else:
            errors += _brackets(toks)
        break
    lines = {d.line for d in devices}
    tokens = [t for t in _join(toks, src, fstrings, aside, errors, signs) if not (t.kind == "nl" and t.line in lines)]
    # a device line that ends the file with no line end: the tokenizer closes the blocks on that
    # line, and those closing tokens come after it, not before
    tokens = sorted(tokens + devices, key=lambda t: (t.line, t.kind in ("dedent", "endmarker") and t.line in lines,
                                                     t.col))
    for t in tokens:
        t.col += col if t.line == 1 else 0
        t.end_col += col if t.end_line == 1 else 0
        t.line, t.end_line = t.line + line - 1, t.end_line + line - 1
    for e in errors:
        e.col, e.end_col = (e.col + col, e.end_col + col) if e.line == 1 else (e.col, e.end_col)
        e.line += line - 1
        e.end_line += (line - 1) if e.end_line else 0
    return Lexed(tokens, sorted(errors, key=lambda e: (e.line, e.col)))


def _tokenize(work: list[str]) -> tuple[list[tokenize.TokenInfo], tuple[str, int, int] | None]:
    """The tokens of Python, and where it stopped if it did. The tokens before a stop are sound."""
    toks: list[tokenize.TokenInfo] = []
    try:
        for t in tokenize.generate_tokens(io.StringIO("".join(work)).readline):
            toks.append(t)
    except tokenize.TokenError as e:
        message, (line, col) = e.args
        return toks, (message, line, col)
    except SyntaxError as e:  # an indentation that matches no outer level
        return toks, (e.msg, e.lineno or 1, max((e.offset or 1) - 1, 0))
    return toks, None


_PAIRS = {")": "(", "]": "[", "}": "{"}
_NUMBERS = {"octal": "An octal number holds the digits 0 to 7 after 0o, as in 0o17.",
            "binary": "A binary number holds the digits 0 and 1 after 0b, as in 0b101.",
            "hexadecimal": "A hexadecimal number holds 0 to 9 and a to f after 0x, as in 0x1F.",
            "decimal": "A number is digits, with at most one _ between two of them, as in 1_000."}


def _stopped(message: str, line: int, col: int, src: list[str], toks: list[tokenize.TokenInfo]) -> Mistake:
    """A stop of the tokenizer in Bogolang's words, at the place that helps (DESIGN.md 76.23 D.1).
    col is the tokenizer's: from 1 for a text and a number, from 0 for an indentation."""
    s = src[line - 1] if 1 <= line <= len(src) else ""
    if message.startswith(("unterminated", "EOF in multi-line string")):  # a text: its opening quote
        q = next((k for k in range(max(col - 1, 0), len(s)) if s[k] in "\"'"), max(col - 1, 0))
        size = 3 if s[q:q + 3] in ('"""', "'''") else 1
        hint = ("End it with the same three quotes it starts with. A text of three quotes may run over "
                "several lines." if size == 3 else "End it with the quote it starts with, on the same line.")
        return Mistake("this text is never closed", line, q, q + size, hint, origin="syntax")
    if message.startswith("unexpected EOF in multi-line statement"):  # a bracket, the one opened last
        open_ = _unclosed(toks)
        if open_:
            t = open_[-1]
            close = {v: k for k, v in _PAIRS.items()}[t.string]
            return Mistake(f"this {t.string} is never closed", *t.start, t.end[1],
                           f"Close it with {close}. Every bracket opened in a line is closed in it, or in "
                           "a line below.", origin="syntax")
    if message.startswith("unindent does not match"):  # the indentation of the line
        size = len(s) - len(s.lstrip(" \t"))
        return Mistake("this line is indented as no line above it", line, 0, max(size, 1),
                       "Indent it as far as the other lines of its block, or as a block around it. "
                       "Write the indentation the same way on every line: spaces, not tabs.", origin="syntax")
    kind = next((k for k in _NUMBERS if f"{k} literal" in message), "")
    if kind:  # a number Python cannot read: the number
        k = max(col - 1, 0)
        a, b = k, k
        while a > 0 and (s[a - 1].isalnum() or s[a - 1] in "_."):
            a -= 1
        while b < len(s) and (s[b].isalnum() or s[b] in "_."):
            b += 1
        return Mistake("this number cannot be read", line, a, max(b, a + 1),
                       f"Python says: {message}.\n{_NUMBERS[kind]}", origin="syntax")
    return Mistake(f"this is not valid syntax: {message}", line, col, col, origin="syntax")


def _unclosed(toks: list[tokenize.TokenInfo]) -> list[tokenize.TokenInfo]:
    """The brackets still open after these tokens."""
    stack: list[tokenize.TokenInfo] = []
    for t in toks:
        if t.type == tokenize.OP and t.string in "([{":
            stack.append(t)
        elif t.type == tokenize.OP and t.string in _PAIRS and stack and stack[-1].string == _PAIRS[t.string]:
            stack.pop()
    return stack


def _brackets(toks: list[tokenize.TokenInfo]) -> list[Mistake]:
    """The first closing bracket with none open, or of another kind than the one open
    (DESIGN.md 76.23 D.1). Python's tokenizer goes on past it; Python's parser stops there."""
    stack: list[tokenize.TokenInfo] = []
    for t in toks:
        if t.type != tokenize.OP:
            continue
        if t.string in "([{":
            stack.append(t)
        elif t.string in _PAIRS:
            if not stack:
                return [Mistake(f"this {t.string} closes no bracket", *t.start, t.end[1],
                                f"Take it out, or open it before with {_PAIRS[t.string]}.", origin="syntax")]
            o = stack.pop()
            if o.string != _PAIRS[t.string]:
                close = {v: k for k, v in _PAIRS.items()}[o.string]
                return [Mistake(f"this {t.string} does not close the {o.string} it meets", *t.start, t.end[1],
                                f"The {o.string} opens at line {o.start[0]}, column {o.start[1] + 1}. Close it "
                                f"with {close} first.", origin="syntax")]
    return []


def _next_section(toks: list[tokenize.TokenInfo], done: set[int]) -> tuple[int, int] | None:
    """The first apply: or rollback: of a change block not yet set aside: its line and its column."""
    change = -1  # the column of the change block we are in, or -1
    group: list[tokenize.TokenInfo] = []
    for t in toks:
        if t.type not in (tokenize.NEWLINE, *_SKIP) or (t.type == tokenize.COMMENT and group):
            group.append(t)
            continue
        if t.type != tokenize.NEWLINE or not group:
            continue
        code = [g for g in group if g.type != tokenize.COMMENT]  # a comment may end a header
        first, words = code[0], [g.string for g in code]
        if change >= 0 and first.start[1] <= change:
            change = -1
        if (len(code) > 1 and code[0].type == code[1].type == tokenize.NAME and words[:2] == ["change", "on"]
                and code[-1].string == ":"):
            change = first.start[1]
        elif (change >= 0 and first.type == tokenize.NAME and words in (["apply", ":"], ["rollback", ":"])
              and first.start[0] not in done):
            return first.start
        group = []
    return None


def _device_lines(src: list[str], line: int, col: int) -> list[int]:
    """The lines under a section header that are indented deeper than it, blank lines among them."""
    found: list[int] = []
    for n in range(line + 1, len(src) + 1):
        s = src[n - 1]
        if not s.strip():
            continue
        if len(s) - len(s.lstrip()) <= col:
            break
        found.append(n)
    return found


def _literal_at(s: str, col: int) -> tuple[int, int] | None:
    """The span of a literal in this line that holds the column, if there is one."""
    for p in range(len(s)):
        for pat in (_MAC, _IP, _QTY):
            m = pat.match(s, p)
            if m and m.start() <= col <= m.end():
                return m.span()
    return None


def _plain(t: tokenize.TokenInfo, src: list[str], aside: set[tuple[int, int]]) -> Token:
    text = t.string
    if t.start in aside:  # a literal set aside and not joined: its own text comes back
        text = src[t.start[0] - 1][t.start[1]:t.end[1]]
    return Token(tokenize.tok_name[t.type].lower(), text, *t.start, *t.end, "", text)


def _join(toks: list[tokenize.TokenInfo], src: list[str], fstrings: bool, aside: set[tuple[int, int]],
          errors: list[Mistake], signs: frozenset[tuple[int, int]]) -> list[Token]:
    out: list[Token] = []
    depth, i = 0, 0  # depth: how many f-strings or template strings we are inside
    while i < len(toks):
        t = toks[i]
        name = tokenize.tok_name[t.type]
        depth += name.endswith("STRING_START") - name.endswith("STRING_END")
        if t.type in (tokenize.NAME, tokenize.NUMBER) and (fstrings or not depth):
            after = _literal(toks, i, src, out, errors, signs, depth > 0)
            if after:
                last, lit = toks[after - 1], out[-1]
                if last.end[1] > lit.end_col:  # 24. was one number: its dot is a token of its own
                    out.append(Token("op", ".", lit.line, lit.end_col, lit.line, last.end[1], "", "."))
                i = after
                continue
        out.append(_plain(t, src, aside))
        i += 1
    return out


def _literal(toks: list[tokenize.TokenInfo], i: int, src: list[str], out: list[Token],
             errors: list[Mistake], signs: frozenset[tuple[int, int]], inside: bool = False) -> int:
    """Join the literal that starts at token i into out. Return the index after it, or 0."""
    t = toks[i]
    ln, c = t.start
    s = src[ln - 1]
    edge = c == 0 or not re.match(r"[\w.]", s[c - 1])
    if t.string in _PREFIXED or t.string == "ip":
        q = toks[i + 1] if i + 1 < len(toks) else None
        if (edge and q is not None and q.type == tokenize.STRING and q.start == t.end and q.end[0] == ln
                and q.string[0] in "\"'" and "\\" not in q.string and not q.string.startswith(('"""', "'''"))):
            body = q.string[1:-1]
            cls = (net.Net if "/" in body else net.IP) if t.string == "ip" else _PREFIXED[t.string]
            return _put(out, errors, cls, (body,), s, ln, c, q.end[1], i + 2)
    if any(e.line == ln and e.col <= c < e.end_col for e in errors):
        return 0  # inside a text already said to be wrong
    # in an f-string a name and its format part, {a:1:2:3:4}, have the look of a MAC: Python's (2.3.2)
    look = _looks(s, c, mac=not inside)
    if look is not None:
        errors.append(Mistake(look[0], ln, c, look[1], look[2], origin="literal"))
        return 0
    for pat in (_MAC, _IP, _PYNUM, _QTY):
        m = pat.match(s, c)
        if m and pat is _PYNUM:
            return 0
        end = _end(toks, i, m.end()) if m else 0
        if not m or not end:
            continue
        if pat is _MAC:
            return _put(out, errors, net.MAC, (m.group(),), s, ln, c, m.end(), end)
        if pat is _IP:
            cls = net.IP
            if m.group(1):
                try:
                    net.Net(m.group())
                    cls = net.Net
                except ValueError:
                    cls = net.IfAddr  # the host part is not zero: an address with its prefix
            return _put(out, errors, cls, (m.group(),), s, ln, c, m.end(), end)
        num, unit = m.groups()
        if keyword.iskeyword(unit) or keyword.issoftkeyword(unit):
            return 0  # Python allows 1if x else y
        minus = out[-1] if out and out[-1].text == "-" and out[-1].kind == "op" and out[-1].line == ln \
            and not s[out[-1].end_col:c].strip(" \t") else None
        sign = minus is not None and (_is_sign(out[:-1]) or (minus.line, minus.col) in signs)
        start = minus.col if minus and sign else c  # a sign is part of the literal; after a subtraction it is not (C.5)
        known = units.UNITS.get(unit)
        if known is None:
            # the same letters in another case first: 5Kbps is 5kbps, not 5bps
            near = ([u for u in units.UNITS if u.lower() == unit.lower()]
                    or difflib.get_close_matches(unit, list(units.UNITS), 1, 0.5))
            hint = f"Did you mean {num}{near[0]}?" if near else "Known units: " + ", ".join(sorted(units.UNITS)) + "."
            errors.append(Mistake(f'"{unit}" is not a known unit', ln, start, m.end(), hint, origin="literal"))
            return 0
        number: int | float = float(num) if "." in num else int(num)
        if sign:
            return _put(out, errors, known, (-number, unit), s, ln, start, m.end(), end, sign=True)
        return _put(out, errors, known, (number, unit), s, ln, c, m.end(), end)
    return 0


def _looks(s: str, c: int, mac: bool = True) -> tuple[str, int, str] | None:
    """A text at c with the look of an address or a MAC that is none, said as such (DESIGN.md 76.23
    D.2): its message, its end and the hint. Python reads none of these looks, so no program of
    Python is caught. The look of a MAC: four pairs or more of one or two hex digits joined by
    colons, touching nothing but what may stand around a literal."""
    m = _MAC_LOOK.match(s, c) if mac else None
    if m and not _MAC.fullmatch(m.group()):
        return (f'"{m.group()}" looks like a MAC address, but a MAC is six pairs of two hex digits', m.end(),
                "Write it as six pairs joined by colons, as in 00:00:5e:00:53:01.")
    m = _IP_LOOK.match(s, c)
    if m and any(len(n) == 4 for n in m.group(1).split(".")):
        return (f'"{m.group()}" looks like an address, but a number of it has four digits', m.end(),
                "Each of the four numbers of an address has one to three digits, and is 0 to 255.")
    if m and m.group(2) and int(m.group(2)) > 32:
        return (f"the prefix length /{m.group(2)} is out of range", m.end(),
                "The prefix length of an IPv4 address is 0 to 32, as in 192.0.2.0/24.")
    return None


def _end(toks: list[tokenize.TokenInfo], i: int, end: int) -> int:
    """The index after the run of touching tokens from i that ends at this column, or 0.

    The last token may go one dot further: in 192.0.2.0/24.prefix the tokenizer reads 24. as one
    number. _join then gives that dot as a token of its own."""
    ln = toks[i].start[0]
    for k in range(i, len(toks)):
        t = toks[k]
        if t.type not in _CODE or t.start[0] != ln or (k > i and t.start != toks[k - 1].end):
            return 0
        if t.end[1] == end or (t.end[1] == end + 1 and t.type == tokenize.NUMBER and t.string.endswith(".")):
            return k + 1
        if t.end[1] > end:
            return 0
    return 0


def _is_sign(before: list[Token]) -> bool:
    """Is a minus after these tokens a sign (rule 3)? After a value it is a subtraction."""
    for t in reversed(before):
        if t.kind in ("comment", "nl"):
            continue
        if t.kind in ("newline", "indent", "dedent"):
            return True
        if t.kind == "op":
            return t.text not in (")", "]", "}", "...")  # ... is a value, as for the reader and Python
        if t.kind == "name":
            return keyword.iskeyword(t.text) and t.text not in ("None", "True", "False")
        return False  # a number, a text, a literal
    return True


def _put(out: list[Token], errors: list[Mistake], cls: type, args: tuple[object, ...], s: str, ln: int,
         start: int, end: int, after: int, sign: bool = False) -> int:
    """Check the value now by building it, then put the literal in out. Return after, or 0."""
    try:
        cls(*args)
    except ValueError as e:
        errors.append(Mistake(str(e), ln, start, end, origin="literal"))
        return 0
    if sign:
        out.pop()  # the minus is part of the literal
    python = f"{cls.__name__}({', '.join(json.dumps(a) for a in args)})"
    out.append(Token("literal", s[start:end], ln, start, ln, end, cls.__name__, python))
    return after
