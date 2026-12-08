# The frozen fmt.py: the front as it was just before the parser, that is 0.1.0 with the
# corrections of DESIGN.md 74. Kept as the judge of the new parser (DESIGN.md 76.18, 76.20).
# Only its import lines and these comment lines were changed. It is not installed.
"""bogo fmt: tidy the layout of a .bogo file (DESIGN.md 40.4).

Black does the tidying, but it cannot read Bogolang. So what is not Python is replaced by a
mark that is, Black works on that, and the marks are turned back:

    10.20.30.0/24, 20Mbps, intf"Gi1/0/1"     a name, at least as long as the literal
    a header of a new statement              if _bgh3_:     (or _bgs3_ when it opens no block)
    the inside of a change or rule block     _bgb3_         (device text and one-line tests)
    the edition line                         #:bogo-edition

Headers and the inside of change and rule blocks come back exactly as they were written.

The guarantee: the Python that Bogolang builds from the file is the same before and after,
compared as a syntax tree. If it is not, NotSafe is raised and nothing is written.
"""
from __future__ import annotations

import ast
import keyword
import re
from pathlib import Path

import oracle_reader as reader, oracle_statements as statements

WIDTH = 100
_EDITION_MARK = "#:bogo-edition"
_ANY_MARK = re.compile(r"_bg[lhsb]\d+_")
_LITERAL = re.compile(r"_bgl(\d+)_+")
_LINE = re.compile(r"(?:if _bg(h)(\d+)_:|_bg([sb])(\d+)_)")


class NotSafe(RuntimeError):
    """The file cannot be tidied with the guarantee. It is left as it was."""


def _shape(path: Path, text: str) -> str:
    """The Python of a file as a syntax tree, without what a new layout may move: the line
    numbers written into the text, and the white space of documentation strings."""
    py = reader.source_of(path, text, reader.NEWEST).text
    py = re.sub(r"__bogo_on_\d+__", "__bogo_on__", py)
    py = re.sub(r"(__bogo_alert__\(__name__, )\d+", r"\g<1>0", py)
    tree = ast.parse(py)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                    and isinstance(first.value.value, str):
                first.value.value = "\n".join(x.strip() for x in first.value.value.strip().splitlines())
    return ast.dump(tree)


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


def _mask(path: Path, text: str) -> tuple[str, list[str], dict[int, str], dict[int, list[str]], str]:
    """(Python text with marks, literals, headers, blocks, edition line)."""
    from bogolang import units

    lines = text.split("\n")
    edition, at = "", -1
    for i, line in enumerate(lines):
        if line.strip() and not line.strip().startswith("#"):
            if reader._EDITION.match(line):
                edition, at = line.rstrip(), i
            break
    plain = list(lines)
    if at >= 0:
        plain[at] = ""
    # the same passes as the reader, only to learn which lines hold a new statement
    t, change_lines, _ = statements.rewrite_changes(path, "\n".join(plain))
    t, rule_lines, _ = statements.rewrite_rules(path, t)
    t, _, _, inside = reader._rewrite(path, t)
    _, coarse, _ = statements.rewrite(path, t, inside)
    blocks_at = change_lines | rule_lines

    headers: dict[int, str] = {}
    blocks: dict[int, list[str]] = {}
    out: list[str] = []
    i = 0
    while i < len(lines):
        line, pad = lines[i], _indent(lines[i])
        if i == at:
            out.append(_EDITION_MARK)
        elif i + 1 in blocks_at and (statements._change_header(line) or statements._rule_header(line)):
            end = i + 1
            while end < len(lines) and (not lines[end].strip() or len(_indent(lines[end])) > len(pad)):
                end += 1
            while not lines[end - 1].strip():
                end -= 1  # the empty lines after the block are Black's to arrange
            headers[i] = line.strip()
            blocks[i] = lines[i + 1:end]
            out += [f"{pad}if _bgh{i}_:", f"{pad}    _bgb{i}_"]
            i = end
            continue
        elif i + 1 in coarse:
            toks = statements._tokens(line.strip()) or []
            headers[i] = line.strip()
            out.append(f"{pad}if _bgh{i}_:" if statements._Line(line.strip(), toks).block() else f"{pad}_bgs{i}_")
        else:
            out.append(line)
        i += 1

    literals: list[str] = []

    def name(literal: str) -> str:
        mark = f"_bgl{len(literals)}_"
        literals.append(literal)
        return mark + "_" * (len(literal) - len(mark))  # never shorter: a tidied line cannot grow past the width

    def sub(m: re.Match[str]) -> str:
        kind = m.lastgroup
        if kind in ("ours", "mac", "ip"):
            return name(m.group())
        if kind == "qty":
            unit = m.group("unit")
            if keyword.iskeyword(unit) or keyword.issoftkeyword(unit) or unit not in units.UNITS:
                return m.group()
            sign = m.group("sign") or ""
            return sign + name(m.group()[len(sign):])
        return m.group()

    return reader._TOKEN.sub(sub, "\n".join(out)), literals, headers, blocks, edition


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
    masked, literals, headers, blocks, edition = _mask(path, text)
    try:
        done = black.format_str(masked, mode=black.Mode(line_length=WIDTH))
    except InvalidInput as e:
        raise NotSafe(f"the layout tool cannot read it ({e})") from None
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
