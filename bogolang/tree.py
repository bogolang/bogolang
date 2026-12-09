"""The tree of a Bogolang file (DESIGN.md 76.4 and 76.14). parser.py reads a text into it.

Every node holds first and last: the places of its first and last token in File.tokens, both
included. From them come line, col, end_line and end_col, set when the node is made. Lines count
from 1 and columns from 0, in characters, as in the lexer; end_col is not part of the node.

Bogolang reads its own parts (the lines and blocks, the classes, the statements of section 8 of
the reference) and keeps a Python expression or a Python statement it does not define as a leaf:
a run of tokens that Python's parser reads later.
"""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

from .lexer import Mistake, Token


@dataclass(slots=True)
class Node:
    first: int
    last: int
    line: int = 0
    col: int = 0
    end_line: int = 0
    end_col: int = 0


@dataclass(slots=True)
class Span(Node):
    """A leaf: the tokens from first to last. The literals in it are its tokens of kind literal."""


@dataclass(slots=True)
class PyLine(Span):
    """One logical line that Bogolang does not define, up to its last token before the line end
    (a comment at its end belongs to it). Statements written after a ; are in the same PyLine. A
    header of section 8 that has not its form is a PyLine too, beside its mistake in File.errors."""


@dataclass(slots=True)
class PyBlock(Node):
    """One clause of a compound statement of Python. A clause that follows another (else after if)
    is its own PyBlock, next in the same body. async is kept in the header: async def is a def."""
    keyword: str = ""  # if elif else for while try except finally with match case def class
    header: Span = field(default_factory=lambda: Span(0, 0))  # from the keyword to the token before the colon
    body: list[Node] = field(default_factory=list)
    name: str = ""  # for def and class
    decorators: list[PyLine] = field(default_factory=list)  # the @ lines above it


@dataclass(slots=True)
class Statement(Node):
    """One statement of section 8 of the reference.

    kind: for wait retry every only watch alert change rule on.
    parts: the parts of the header by name. A part that a word opens is named by that word, the
    first part by the word of its form in small letters:
        for: target, in, where, parallel           wait: until, timeout, every
        retry: number, every                       every: duration
        only: between, and, zone                   watch: expression, every, for
        alert: when, for, per, as                  change: on, revert_after, as
        rule: name, for, where                     on: kind, port, address, from, matching, as
    body: the statements of its block; for change, its Sections. A statement with a block ends
    at the last token of its body, one with none at its last token before the line end.
    """
    kind: str = ""
    parts: dict[str, Span] = field(default_factory=dict)
    body: list[Node] = field(default_factory=list)


@dataclass(slots=True)
class DeviceLine(Node):
    """One line of device text (8.8.3). In File.tokens it is cut into its pieces: each text is a
    token of kind device, as written ({{ and }} kept), each brace of {..} a token of kind op, and
    the tokens of the expression stand between its braces, at their places.
    pieces: for a text the place of its token, for an expression a Span of its tokens. A line
    with a mistake (a lone brace) stays one device token and has no pieces."""
    pieces: list[int | Span] = field(default_factory=list)


@dataclass(slots=True)
class Section(Node):
    """apply, rollback or verify in a change. The lines of verify are PyLines."""
    name: str = ""
    lines: list[Node] = field(default_factory=list)


@dataclass(slots=True)
class File(Node):
    tokens: list[Token] = field(default_factory=list)
    errors: list[Mistake] = field(default_factory=list)  # in the order of the file, warnings among them
    edition: Span | None = None  # the edition line: from the word edition to its last token, not its comment
    version: str = ""  # the edition it names, as written
    body: list[Node] = field(default_factory=list)
    text: str = ""  # the source as it was given to parse: the writer copies from it (76.16)


def children(node: Node) -> list[Node]:
    """The nodes held directly in a node, in the order of the file."""
    if isinstance(node, PyBlock):
        return [*node.decorators, node.header, *node.body]
    if isinstance(node, Statement):
        return [*sorted(node.parts.values(), key=lambda s: s.first), *node.body]
    if isinstance(node, Section):
        return list(node.lines)
    if isinstance(node, DeviceLine):
        return [p for p in node.pieces if isinstance(p, Span)]
    if isinstance(node, File):
        return ([node.edition] if node.edition else []) + node.body
    return []


def walk(nodes: list[Node]) -> Iterator[Node]:
    """Every node in these and under them, each before what it holds."""
    for n in nodes:
        yield n
        yield from walk(children(n))
