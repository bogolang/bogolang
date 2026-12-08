"""bogo fmt: tidy the layout of a .bogo file (DESIGN.md 40.4).

Black does the tidying, but it cannot read Bogolang. So what is not Python is replaced by a
mark that is, Black works on that, and the marks are turned back:

    192.0.2.0/24, 20Mbps, intf"Gi1/0/1"      a name, at least as long as the literal (in the
                                             braces of an f-string too)
    where in a comprehension                 if, and where again after Black (the n-th if)
    a header of a new statement              if _bgh3_:     (or _bgs3_ when it opens no block)
    the inside of a change or rule block     _bgb3_         (device text and one-line tests)
    the edition line                         #:bogo-edition

Headers and the inside of change and rule blocks come back exactly as they were written.

The guarantee: the Python that Bogolang builds from the file is the same before and after,
compared as a syntax tree. If it is not, NotSafe is raised and nothing is written.
"""
from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path

from . import reader
from .checker import quiet_parse
from .lexer import Token
from .parser import parse
from .tree import Statement, walk

WIDTH = 100
_EDITION_MARK = "#:bogo-edition"
_ANY_MARK = re.compile(r"_bg[lhsb]\d+_")
_LITERAL = re.compile(r"_bgl(\d+)_+")
_LINE = re.compile(r"(?:if _bg(h)(\d+)_:|_bg([sb])(\d+)_)")
Pos = tuple[int, int]  # a line from 1 and a column from 0


class NotSafe(RuntimeError):
    """The file cannot be tidied with the guarantee. It is left as it was."""


def _shape(path: Path, text: str) -> str:
    """The Python of a file as a syntax tree, without what a new layout may move: the line
    numbers written into the text, and the white space of documentation strings."""
    py = reader.source_of(path, text, reader.NEWEST).text
    py = re.sub(r"__bogo_on_\d+__", "__bogo_on__", py)
    py = re.sub(r"(__bogo_alert__\(__name__, )\d+", r"\g<1>0", py)
    tree = quiet_parse(py)  # a warning of Python is the check's to say, once (reference 10.7)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                    and isinstance(first.value.value, str):
                first.value.value = "\n".join(x.strip() for x in first.value.value.strip().splitlines())
    return ast.dump(tree)


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


def _mask(path: Path, text: str) -> tuple[str, list[str], dict[int, str], dict[int, list[str]], str, set[Pos]]:
    """(Python text with marks, literals, headers, blocks, edition line, where). The marks are set
    from the tree: the headers and blocks are its statements, the literals its literal tokens. The
    where of a comprehension is written as if; where holds the places of those if in the masked
    text, to be put back after Black (DESIGN.md 76.21 B.5)."""
    f = parse(text, str(path))
    toks = f.tokens
    lines = text.split("\n")
    at = f.edition.line - 1 if f.edition is not None else -1
    edition = lines[at].rstrip() if at >= 0 else ""
    heads: dict[int, tuple[int, Statement]] = {}  # the first line of a header (from 0) -> its last, its statement
    for st in walk(f.body):
        if isinstance(st, Statement):
            k = st.first
            while k < len(toks) - 1 and toks[k].kind != "newline":
                k += 1
            heads.setdefault(st.line - 1, (toks[k].line - 1, st))

    by_line: dict[int, list[Token]] = {}
    for t in toks:
        if t.kind == "literal" or (t.kind == "name" and t.python != t.text):  # a where written as if
            by_line.setdefault(t.line - 1, []).append(t)
    literals: list[str] = []
    wheres: set[Pos] = set()

    def named(i: int, at: int) -> str:
        """Line i, which is line at (from 1) of the masked text, with each literal as a name, at
        least as long: a tidied line cannot grow past the width. A sign stays outside the name, as
        Black may space it. A where of a comprehension is written if.
        ponytail: if is three signs shorter than where, so a tidied line with one may pass the width by three."""
        s, out, k = lines[i], "", 0
        for t in sorted(by_line.get(i, []), key=lambda t: t.col):
            if t.kind == "name":
                out += s[k:t.col]
                wheres.add((at, len(out)))
                out += "if"
            else:
                sign = len(t.text) - len(t.text.lstrip("- \t"))
                mark = f"_bgl{len(literals)}_"
                literals.append(t.text[sign:])
                out += s[k:t.col + sign] + mark + "_" * (t.end_col - t.col - sign - len(mark))
            k = t.end_col
        return out + s[k:]

    headers: dict[int, str] = {}
    blocks: dict[int, list[str]] = {}
    out: list[str] = []
    i = 0
    while i < len(lines):
        pad = _indent(lines[i])
        if i == at:
            out.append(_EDITION_MARK)
        elif i in heads:
            last, st = heads[i]
            headers[i] = "\n".join([lines[i].strip(), *lines[i + 1:last + 1]])  # a header over lines comes back as written
            end = last + 1
            if st.kind in ("change", "rule"):
                while end < len(lines) and (not lines[end].strip() or len(_indent(lines[end])) > len(pad)):
                    end += 1
                while not lines[end - 1].strip():
                    end -= 1  # the empty lines after the block are Black's to arrange
                blocks[i] = lines[last + 1:end]
                out += [f"{pad}if _bgh{i}_:", f"{pad}    _bgb{i}_"]
            else:
                out.append(f"{pad}_bgs{i}_" if st.kind in ("wait", "watch") else f"{pad}if _bgh{i}_:")
            i = end
            continue
        else:
            out.append(named(i, len(out) + 1))
        i += 1
    return "\n".join(out), literals, headers, blocks, edition, wheres


def _ifs(text: str) -> list[Pos]:
    """The place of each word if of a Python text, in order. Black moves words, but never adds,
    drops or swaps one, so the n-th if before is the n-th if after."""
    try:
        return [t.start for t in tokenize.generate_tokens(io.StringIO(text).readline)
                if t.type == tokenize.NAME and t.string == "if"]
    except (tokenize.TokenError, SyntaxError):
        raise NotSafe("the layout tool cannot read it") from None


def _put_where(text: str, at: list[Pos]) -> str:
    """Write where back over the if at each of these places."""
    lines = text.split("\n")
    for line, col in sorted(at, reverse=True):
        s = lines[line - 1]
        lines[line - 1] = s[:col] + "where" + s[col + 2:]
    return "\n".join(lines)


def _unmask(text: str, literals: list[str], headers: dict[int, str], blocks: dict[int, list[str]], edition: str) -> str:
    out: list[str] = []
    for line in text.split("\n"):
        pad, body = _indent(line), line.strip()
        m = _LINE.fullmatch(body)
        if body == _EDITION_MARK:
            out.append(edition)
        elif m and (m.group(1) or m.group(3) == "s"):
            out.append(pad + headers[int(m.group(2) or m.group(4))])
        elif m:
            block = blocks[int(m.group(4))]
            base = min(len(_indent(x)) for x in block if x.strip())
            out += [(pad + x[base:]).rstrip() if x.strip() else "" for x in block]
        else:
            out.append(_LITERAL.sub(lambda lit: literals[int(lit.group(1))], line))
    return "\n".join(out)


def tidy(path: Path, text: str) -> str:
    """The tidied text of a .bogo file. path is only named in the messages.
    BogoError: the file has an error. NotSafe: it cannot be tidied with the guarantee."""
    try:
        import black
        from black.parsing import InvalidInput
    except ImportError:
        raise RuntimeError("bogo fmt needs the package black, which is not installed here.") from None

    text = text.replace("\r\n", "\n")
    before = _shape(path, text)  # BogoError and SyntaxError leave from here: the file has an error
    if _ANY_MARK.search(text) or _EDITION_MARK in text:
        raise NotSafe("it holds a name that bogo fmt uses for its own marks")
    masked, literals, headers, blocks, edition, wheres = _mask(path, text)
    before_ifs = _ifs(masked)
    try:
        done = black.format_str(masked, mode=black.Mode(line_length=WIDTH))
    except InvalidInput as e:
        raise NotSafe(f"the layout tool cannot read it ({e})") from None
    after_ifs = _ifs(done)
    if len(after_ifs) != len(before_ifs):
        raise NotSafe("tidying it would change what the program does")
    done = _put_where(done, [after_ifs[k] for k, p in enumerate(before_ifs) if p in wheres])
    result = _unmask(done, literals, headers, blocks, edition)
    try:
        same = _shape(path, result) == before
    except Exception:  # whatever went wrong, the tidied text is not the same program
        same = False
    if not same:
        raise NotSafe("tidying it would change what the program does")
    return result


def tidy_file(path: Path, check: bool = False) -> bool:
    """Tidy one file in place. True when it changed (with check: when it would change)."""
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    old = raw.decode("utf-8-sig")
    new = tidy(path, old)
    if "\r\n" in old:
        new = new.replace("\n", "\r\n")  # the file keeps its line endings
    if new == old:
        return False
    if not check:
        path.write_bytes(new.encode("utf-8-sig" if bom else "utf-8"))
    return True
