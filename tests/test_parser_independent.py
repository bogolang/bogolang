"""Independent tests of part 2 of the parser: the tree (DESIGN.md 76.4, 76.7, 76.14).

Written from the contract and from the language reference (sections 2, 3, 5, 8 and 13)
before the code of the parser was read. The names of the entries of `parts` are not fixed
by the contract, so a part is found by the text it holds. An exact message is asserted only
where the reference or docs/language.md quotes it; elsewhere the test asks for a mistake at
the right line.

Every source text of this file is kept in SOURCES, and rule 6 (every token in one leaf or a
token of structure, the text given back) is checked on each of them.
"""

from __future__ import annotations

import textwrap

import pytest

from bogolang import parser

parse = parser.parse

SOURCES: list[str] = []


def S(text: str) -> str:
    """Keep a source for the rule 6 test, and give it back."""
    SOURCES.append(text)
    return text


EDITION = "edition 2027\n"
HEAD = EDITION + "class A:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"
OFF = 4  # line k of the body of M() is line k + 4 of the file
OFF_C = 2  # line k of the body of C() is line k + 2 of the file


def M(body: str) -> str:
    """A program with `body` in its main method, 8 columns in."""
    return S(HEAD + textwrap.indent(body.strip("\n") + "\n", " " * 8))


def C(body: str, after: str = "") -> str:
    """A program with `body` in the body of class A, 4 columns in."""
    return S(EDITION + "class A:\n" + textwrap.indent(body.strip("\n") + "\n", " " * 4) + after)


# Helpers ----------------------------------------------------------------------


def cls(n: object) -> str:
    return type(n).__name__


def kids(n: object) -> list:
    if cls(n) == "Section":
        return list(n.lines)
    if cls(n) in ("DeviceLine", "PyLine", "Span"):
        return []
    return list(getattr(n, "body", None) or [])


def label(n: object) -> str:
    c = cls(n)
    if c == "Statement":
        return n.kind
    if c == "PyBlock":
        return n.keyword
    if c == "PyLine":
        return "line"
    if c == "Section":
        return "section " + n.name
    if c == "DeviceLine":
        return "device"
    return c


def walk(nodes: list):
    for n in nodes:
        yield n
        yield from walk(kids(n))


def outline(nodes: list, depth: int = 0) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for n in nodes:
        out.append((depth, label(n)))
        out.extend(outline(kids(n), depth + 1))
    return out


def places(nodes: list) -> list[tuple[str, int, int]]:
    """(kind or keyword, line, end_line) of every node of a tree."""
    return [(label(n), n.line, n.end_line) for n in walk(nodes)]


def at(src: str, line: int, col: int) -> int:
    starts = [0]
    for i, ch in enumerate(src):
        if ch == "\n":
            starts.append(i + 1)
    if line - 1 >= len(starts):
        return len(src)
    return min(starts[line - 1] + col, len(src))


def parts_of(st: object) -> dict:
    p = st.parts
    if isinstance(p, dict):
        items = list(p.items())
    elif p and isinstance(next(iter(p)), tuple):
        items = list(p)
    else:
        items = [(x.name, x) for x in p]
    return {k: v for k, v in items if v is not None}


class P:
    """A parsed source, with the text of its nodes."""

    def __init__(self, src: str, **kw: object) -> None:
        self.src = src
        self.f = parse(src, **kw)

    def text(self, node: object) -> str:
        """The text of a node, from File.tokens[first] to File.tokens[last]."""
        a = self.f.tokens[node.first]
        b = self.f.tokens[node.last]
        return self.src[at(self.src, a.line, a.col) : at(self.src, b.end_line, b.end_col)]

    def place_text(self, node: object) -> str:
        return self.src[at(self.src, node.line, node.col) : at(self.src, node.end_line, node.end_col)]

    def norm(self, node: object) -> str:
        return " ".join(self.text(node).split())

    def ptexts(self, st: object) -> list[str]:
        return sorted(self.norm(v) for v in parts_of(st).values())

    def errors(self) -> list[tuple[int, str]]:
        # warnings are in the list too, with their level (ruling 6): the tests here speak of errors
        return [(e.line, e.message) for e in self.f.errors if e.level == "error"]

    def err_lines(self) -> list[int]:
        return [e.line for e in self.f.errors]

    def top(self) -> list:
        ed = self.f.edition
        return [n for n in self.f.body if ed is None or n.line != ed.line]

    def cls_body(self) -> list:
        c = [n for n in self.f.body if cls(n) == "PyBlock" and n.keyword == "class"]
        assert c, outline(self.f.body)
        return list(c[0].body)

    def main(self) -> list:
        d = [n for n in self.cls_body() if cls(n) == "PyBlock" and n.keyword == "def"]
        assert d, outline(self.cls_body())
        return list(d[0].body)

    def find(self, lab: str) -> object:
        for n in walk(self.f.body):
            if label(n) == lab:
                return n
        raise AssertionError(f"no {lab} in {outline(self.f.body)}")

    def all(self, lab: str) -> list:
        return [n for n in walk(self.f.body) if label(n) == lab]


def name_text(p: P, n: object) -> str:
    v = n.name
    if isinstance(v, str):
        return v
    if hasattr(v, "first"):
        return p.text(v)
    return v.text


def no_statement(p: P) -> None:
    assert [label(n) for n in walk(p.f.body) if cls(n) == "Statement"] == [], outline(p.f.body)


# 1. Each statement of section 8, in each form ----------------------------------

# (body in main, kind, body line of the header, texts of the parts, labels of the body)
STMT_CASES = [
    ("for d in ds where d.up:\n    print(d)", "for", 1, ["d", "d.up", "ds"], ["line"]),
    ("for d in ds parallel 4:\n    print(d)", "for", 1, ["4", "d", "ds"], ["line"]),
    ("for d in ds where d.up parallel 4:\n    print(d)", "for", 1, ["4", "d", "d.up", "ds"], ["line"]),
    ("for a, b in pairs where a != b:\n    print(a)", "for", 1, ["a != b", "a, b", "pairs"], ["line"]),
    ('for d in ds where d.name == "a parallel b":\n    pass', "for", 1, ['d.name == "a parallel b"', "d", "ds"], ["line"]),
    ("for d in ds where f(parallel=2) parallel 3:\n    pass", "for", 1, ["3", "d", "ds", "f(parallel=2)"], ["line"]),
    ("for d in ds where d.loss > 5pct:\n    pass", "for", 1, ["d", "d.loss > 5pct", "ds"], ["line"]),
    ("wait until ok() timeout 2min", "wait", 1, ["2min", "ok()"], []),
    ("wait until ok() timeout 2min every 10s", "wait", 1, ["10s", "2min", "ok()"], []),
    ("wait until tcping(192.0.2.1, 22) timeout 2min every 10s", "wait", 1, ["10s", "2min", "tcping(192.0.2.1, 22)"], []),
    ("wait until a(timeout=1) timeout 2min", "wait", 1, ["2min", "a(timeout=1)"], []),
    ("wait until x.timeout timeout 2min", "wait", 1, ["2min", "x.timeout"], []),
    ("retry 3:\n    print(1)", "retry", 1, ["3"], ["line"]),
    ("retry 3 every 5s:\n    print(1)", "retry", 1, ["3", "5s"], ["line"]),
    ("retry n + 1 every pause:\n    print(1)", "retry", 1, ["n + 1", "pause"], ["line"]),
    ("every 1min:\n    print(1)", "every", 1, ["1min"], ["line"]),
    ("every period * 2:\n    print(1)\n    print(2)", "every", 1, ["period * 2"], ["line", "line"]),
    ('only between time"22:00" and time"04:00" UTC:\n    print(1)', "only", 1, ['time"04:00"', 'time"22:00"', "UTC"], ["line"]),
    ('only between time"22:00" and time"04:00" "Europe/Paris":\n    pass', "only", 1, ['"Europe/Paris"', 'time"04:00"', 'time"22:00"'], ["line"]),
    ("watch ping(192.0.2.10, count=1).avg every 1s", "watch", 1, ["1s", "ping(192.0.2.10, count=1).avg"], []),
    ("watch ping(192.0.2.10, count=1).avg every 1s for 1min", "watch", 1, ["1min", "1s", "ping(192.0.2.10, count=1).avg"], []),
    ("watch f(every=1) every 1s", "watch", 1, ["1s", "f(every=1)"], []),
    ("watch(x) every 1s", "watch", 1, ["(x)", "1s"], []),
    ("every 1min:\n    alert when r.loss > 5pct for 3min:\n        print(1)", "alert", 2, ["3min", "r.loss > 5pct"], ["line"]),
    ("every 1min:\n    alert when r.loss > 5pct for 3min per h:\n        print(1)", "alert", 2, ["3min", "h", "r.loss > 5pct"], ["line"]),
    ("every 1min:\n    alert when r.loss > 5pct for 3min as a:\n        print(a)", "alert", 2, ["3min", "a", "r.loss > 5pct"], ["line"]),
    ("every 1min:\n    alert when r.loss > 5pct for 3min per h.name as a:\n        print(a)", "alert", 2, ["3min", "a", "h.name", "r.loss > 5pct"], ["line"]),
    ('rule "no telnet" for d:\n    not config.has("x")', "rule", 1, ['"no telnet"', "d"], ["line"]),
    ('rule "no telnet" for d where d.role != "server":\n    not config.has("x")\n    True', "rule", 1, ['"no telnet"', "d", 'd.role != "server"'], ["line", "line"]),
    ("change on sw:\n    apply:\n        vlan 9\n    rollback:\n        no vlan 9\n    verify:\n        True", "change", 1, ["sw"], ["section apply", "section rollback", "section verify"]),
    ("change on sw revert_after 5min:\n    apply:\n        vlan 9\n    rollback:\n        no vlan 9\n    verify:\n        True", "change", 1, ["5min", "sw"], ["section apply", "section rollback", "section verify"]),
    ("change on devs[0] revert_after t * 2:\n    apply:\n        vlan 9\n    rollback:\n        no vlan 9\n    verify:\n        True", "change", 1, ["devs[0]", "t * 2"], ["section apply", "section rollback", "section verify"]),
]
STMT_SRC = [M(c[0]) for c in STMT_CASES]


@pytest.mark.parametrize("i", range(len(STMT_CASES)), ids=[f"{n}-{c[1]}" for n, c in enumerate(STMT_CASES)])
def test_statement_form(i: int) -> None:
    body, kind, k, parts, inner = STMT_CASES[i]
    p = P(STMT_SRC[i])
    assert p.errors() == []
    st = p.find(kind)
    assert cls(st) == "Statement"
    assert st.line == k + OFF
    assert p.ptexts(st) == sorted(parts)
    assert [label(n) for n in st.body] == inner
    assert len([n for n in walk(p.f.body) if cls(n) == "Statement"]) == (2 if kind == "alert" else 1)


# (kind, body) of the reference example of 8.10, inside main where it may stand
REF_EXAMPLE = S(
    "edition 2027\n"
    "\n"
    "\n"
    "class Page:\n"
    '    devices: list[Device] = [Device(name="core-sw1", ip=192.0.2.1, platform="iosxe")]\n'
    "\n"
    '    rule "no telnet on the vty lines" for d where d.role != "server":\n'
    '        not config.has("transport input telnet")\n'
    "\n"
    '    on syslog port 5514 from devices matching "UPDOWN" as e:\n'
    "        print(e.received, e.device, e.message)\n"
    "\n"
    "    @staticmethod\n"
    "    def main(args: list[str]) -> None:\n"
    '        for d in Page.devices where d.platform == "iosxe" parallel 4:\n'
    "            print(d.name)\n"
    "        wait until tcping(192.0.2.1, 22) timeout 2min every 10s\n"
    "        retry 3 every 5s:\n"
    "            print(ping(192.0.2.1, count=2))\n"
    '        only between time"22:00" and time"04:00" UTC:\n'
    "            change on Page.devices[0]:\n"
    "                apply:\n"
    "                    vlan 30\n"
    "                     name users-{len(args)}\n"
    "                rollback:\n"
    "                    no vlan 30\n"
    "                verify:\n"
    '                    "30" in show("vlan brief").text\n'
    "        every 1min:\n"
    "            for d in Page.devices:\n"
    "                r: PingResult = ping(d.ip, count=4)\n"
    "                alert when r.loss > 5pct for 3min per d.name as a:\n"
    '                    print(d.name, "raised" if a.raised else "cleared")\n'
)


def test_reference_example_of_8_10() -> None:
    p = P(REF_EXAMPLE)
    assert p.errors() == []
    got = [(label(n), n.line) for n in walk(p.f.body) if cls(n) in ("Statement", "Section")]
    assert got == [
        ("rule", 7),
        ("on", 10),
        ("for", 15),
        ("wait", 17),
        ("retry", 18),
        ("only", 20),
        ("change", 21),
        ("section apply", 22),
        ("section rollback", 25),
        ("section verify", 27),
        ("every", 29),
        ("alert", 32),
    ]
    # the inner `for d in Page.devices:` is Python's
    assert [(n.keyword, n.line) for n in p.all("for") if cls(n) == "PyBlock"] == [("for", 30)]


# The same words where they are not a statement
NOT_STMT = [
    'x = "retry 3:"',
    'x = "change on sw:"',
    "x = 'every 1min:'",
    'x = """\nchange on sw:\n    apply:\n        vlan 9\nrule "a" for d:\n    True\n"""',
    "x = '''\nretry 3:\non syslog from d:\n'''",
    "f(\n    retry, every)",
    "x = [\n    wait,\n    watch,\n]",
    "y = (1,\n     every)",
    "# retry 3:\npass",
    "pass  # change on sw:",
    "retry = 3",
    "every.x = 1",
    "watch(x)",
    "change = 1",
    'rule = "x"',
    "on = True",
    "wait = 5",
    "only = 2",
    "alert = 1",
    "a.retry(3)",
    "f(every)",
    "print(change, on, rule)",
    "every[0] = 1",
    "retry: int = 3",
    "every: int = 3",
    "on: bool = True",
    "watch: int = 1",
    "change: int = 1",
    "retry(3)",
    "on(x)",
    'rule("x")',
    "wait.until = 1",
    "change.on = 1",
    "alert(x)",
    "only(x)",
    "x = 1 if on else 2",
    "x = retry if every else watch",
    'x = f"{retry} every 1s"',
    "edition = 3",
]
NOT_STMT_SRC = [M(b) for b in NOT_STMT]


@pytest.mark.parametrize("i", range(len(NOT_STMT)), ids=[b.splitlines()[0][:30] for b in NOT_STMT])
def test_words_that_are_not_a_statement(i: int) -> None:
    p = P(NOT_STMT_SRC[i])
    assert p.errors() == []
    no_statement(p)
    assert all(cls(n) in ("PyLine", "PyBlock") for n in walk(p.main()))


# 2. for ------------------------------------------------------------------------

FOR_PY = [
    "for x in xs:\n    pass",
    "for x in f(where=1):\n    pass",
    "for x in g(parallel=4):\n    pass",
    "for x in [y for y in z if y]:\n    pass",
    'for x in (a, "where b parallel 2"):\n    pass',
    "for x in (xs\n        where):\n    pass",
    "for where in xs:\n    pass",
    "for parallel in xs:\n    pass",
    "for x in where:\n    pass",
    "for x in xs.where:\n    pass",
    "for x in xs:  # where x parallel 4\n    pass",
]
FOR_PY_SRC = [M(b) for b in FOR_PY]


@pytest.mark.parametrize("i", range(len(FOR_PY)), ids=[b.splitlines()[0] for b in FOR_PY])
def test_for_of_python(i: int) -> None:
    p = P(FOR_PY_SRC[i])
    assert p.errors() == []
    no_statement(p)
    assert outline(p.main()) == [(0, "for"), (1, "line")]
    assert p.main()[0].line == 1 + OFF


FOR_ELSE = M("for x in xs:\n    pass\nelse:\n    pass")


def test_for_else_of_python() -> None:
    p = P(FOR_ELSE)
    assert outline(p.main()) == [(0, "for"), (1, "line"), (0, "else"), (1, "line")]
    assert [cls(n) for n in p.main()] == ["PyBlock", "PyBlock"]


FOR_NESTED = M("for d in ds where d.up:\n    retry 3:\n        pass\n    for x in d.xs:\n        pass")


def test_for_statement_holds_statements_and_blocks() -> None:
    p = P(FOR_NESTED)
    assert p.errors() == []
    assert outline(p.main()) == [(0, "for"), (1, "retry"), (2, "line"), (1, "for"), (2, "line")]
    st = p.main()[0]
    assert cls(st) == "Statement" and cls(st.body[1]) == "PyBlock"


STMT_IN_BLOCK = M("if x:\n    retry 3:\n        pass\nelse:\n    every 1s:\n        pass")


def test_statement_inside_python_block() -> None:
    p = P(STMT_IN_BLOCK)
    assert p.errors() == []
    assert outline(p.main()) == [(0, "if"), (1, "retry"), (2, "line"), (0, "else"), (1, "every"), (2, "line")]


# 3. A header continued over lines (13.2 lifted) --------------------------------

# (body, kind, part texts, labels of the main body)
CONT_CASES = [
    ('for d in devices(\n        "a", "b") where d.up parallel 4:\n    print(d)', "for", ["4", "d", "d.up", 'devices( "a", "b")'], ["for"]),
    ("for d in ds \\\n        where d.up:\n    print(d)", "for", ["d", "d.up", "ds"], ["for"]),
    ("wait until ok(\n    1) timeout 2min\nprint(1)", "wait", ["2min", "ok( 1)"], ["wait", "line"]),
    ("wait until ok() \\\n    timeout 2min every 10s\nprint(1)", "wait", ["10s", "2min", "ok()"], ["wait", "line"]),
    # `retry (3) every 5s:` opens with a bracket, as the Python call retry(3): left out, see the report
    ("retry n + (\n    3) every 5s:\n    print(1)", "retry", ["5s", "n + ( 3)"], ["retry"]),
    ('only between time"22:00" \\\n        and time"04:00" UTC:\n    pass', "only", ['time"04:00"', 'time"22:00"', "UTC"], ["only"]),
    ("watch f(1,\n      2) every 1s\npass", "watch", ["1s", "f(1, 2)"], ["watch", "line"]),
    (
        "change on devs[\n    0] revert_after 5min:\n    apply:\n        vlan 9\n    rollback:\n        no vlan 9\n    verify:\n        True",
        "change",
        ["5min", "devs[ 0]"],
        ["change"],
    ),
    ("every 1min:\n    alert when (a >\n            b) for 3min:\n        pass", "alert", ["(a > b)", "3min"], ["every"]),
]
CONT_SRC = [M(c[0]) for c in CONT_CASES]


@pytest.mark.parametrize("i", range(len(CONT_CASES)), ids=[c[1] + str(n) for n, c in enumerate(CONT_CASES)])
def test_header_over_lines_is_one_statement(i: int) -> None:
    body, kind, parts, top = CONT_CASES[i]
    p = P(CONT_SRC[i])
    assert p.errors() == []
    assert [label(n) for n in p.main()] == top
    sts = [n for n in walk(p.f.body) if cls(n) == "Statement"]
    assert [s.kind for s in sts if s.kind == kind] == [kind]
    st = p.find(kind)
    assert p.ptexts(st) == sorted(parts)
    first_line = OFF + (2 if kind == "alert" else 1)
    assert st.line == first_line
    assert st.end_line > first_line


def test_continued_header_body_is_right() -> None:
    p = P(CONT_SRC[0])
    st = p.main()[0]
    assert [(label(n), n.line) for n in st.body] == [("line", 3 + OFF)]
    assert p.norm(st.body[0]) == "print(d)"


# 4. change on ------------------------------------------------------------------

CHANGE = M(
    "change on sw revert_after 5min:\n"
    "    apply:\n"
    "        interface {port}\n"
    "         description CAM-{n}\n"
    "\n"
    "        vlan 30\n"
    "    rollback:\n"
    "        interface {port}\n"
    "         no description\n"
    "    verify:\n"
    '        "CAM" in show(f"interfaces {port} description")\n'
    "        True\n"
    "retry 3:\n"
    "    pass\n"
)


def test_change_sections_in_order() -> None:
    p = P(CHANGE)
    assert p.errors() == []
    st = p.main()[0]
    assert st.kind == "change"
    secs = [n for n in st.body if cls(n) == "Section"]
    assert [(s.name, s.line) for s in secs] == [("apply", 2 + OFF), ("rollback", 7 + OFF), ("verify", 10 + OFF)]
    assert [cls(x) for x in secs[0].lines] == ["DeviceLine"] * 3  # the blank line is no line
    assert [x.line for x in secs[0].lines] == [3 + OFF, 4 + OFF, 6 + OFF]
    assert [cls(x) for x in secs[1].lines] == ["DeviceLine"] * 2
    assert [cls(x) for x in secs[2].lines] == ["PyLine"] * 2
    assert p.norm(secs[2].lines[1]) == "True"
    assert [label(n) for n in p.main()] == ["change", "retry"]


def pieces(p: P, dl: object) -> tuple[list[str], list[str]]:
    """(texts, leaf texts) of a device line."""
    texts: list[str] = []
    leaves: list[str] = []
    for x in dl.pieces:
        if hasattr(x, "first"):
            leaves.append(p.place_text(x).strip().strip("{}").strip())
        else:  # DESIGN.md 76.15, ruling 1: a text piece is the place of its `device` token
            texts.append(p.f.tokens[x].text)
    return texts, leaves


DEV_CASES = [
    ("vlan 30", []),
    ("interface {port}", ["port"]),
    ("description {a}-{b.c}-{len(x)}", ["a", "b.c", "len(x)"]),
    ("banner {{x}}", []),
    ("set {{ {n} }}", ["n"]),
    ('description it\'s "open', []),
    ("banner motd (open [", []),
    ("remark # not a comment", []),
    ("ip address 192.0.2.1 255.255.255.0", []),
]
DEV_SRC = [
    M(
        "change on sw:\n    apply:\n        " + line + "\n    rollback:\n        no vlan 30\n    verify:\n        True\n"
        "retry 3:\n    pass"
    )
    for line, _ in DEV_CASES
]


@pytest.mark.parametrize("i", range(len(DEV_CASES)), ids=[c[0] for c in DEV_CASES])
def test_device_line_pieces(i: int) -> None:
    line, leaves = DEV_CASES[i]
    p = P(DEV_SRC[i])
    assert p.errors() == []
    st = p.main()[0]
    apply = [n for n in st.body if cls(n) == "Section"][0]
    assert apply.name == "apply"
    assert [cls(x) for x in apply.lines] == ["DeviceLine"]
    texts, got = pieces(p, apply.lines[0])
    assert got == leaves
    if "{" not in line:
        assert "".join(texts) == line
    # a device line never opens a string or a bracket for what follows
    assert [label(n) for n in p.main()] == ["change", "retry"]
    assert p.main()[1].line == 8 + OFF


def test_device_text_holds_no_literal_or_string() -> None:
    p = P(DEV_SRC[8])
    t = [x for x in p.f.tokens if x.line == 3 + OFF]
    assert [x.kind for x in t if x.kind in ("literal", "string", "comment")] == []


SECTION_COMMENT = M(
    "change on sw:\n    apply:  # note\n        vlan 9\n    rollback:  # undo\n        no vlan 9\n    verify:  # tests\n        True"
)


def test_section_header_with_a_comment() -> None:
    """Ruling 3 of 76.13: `apply:  # note` opens the section."""
    p = P(SECTION_COMMENT)
    assert p.errors() == []
    secs = [n for n in p.main()[0].body if cls(n) == "Section"]
    assert [s.name for s in secs] == ["apply", "rollback", "verify"]
    assert [cls(x) for x in secs[0].lines] == ["DeviceLine"]
    assert [cls(x) for x in secs[1].lines] == ["DeviceLine"]
    assert pieces(p, secs[0].lines[0])[0] == ["vlan 9"]


SECOND = "class B:\n    print(\"hi\")\n"  # a second mistake, quoted in docs/language.md

# (name, change body, lines of the block where the mistake may stand, exact line or 0)
CHANGE_BAD = [
    ("no rollback", "change on sw:\n    apply:\n        vlan 9\n    verify:\n        True", 0),
    ("empty rollback", "change on sw:\n    apply:\n        vlan 9\n    rollback:\n    verify:\n        True", 0),
    ("empty rollback, blank line", "change on sw:\n    apply:\n        vlan 9\n    rollback:\n\n    verify:\n        True", 0),
    ("no apply lines", "change on sw:\n    apply:\n    rollback:\n        no vlan 9\n    verify:\n        True", 0),
    ("no apply section", "change on sw:\n    rollback:\n        no vlan 9\n    verify:\n        True", 0),
    ("out of order", "change on sw:\n    rollback:\n        no vlan 9\n    apply:\n        vlan 9\n    verify:\n        True", 0),
    ("verify first", "change on sw:\n    verify:\n        True\n    apply:\n        vlan 9\n    rollback:\n        no vlan 9", 0),
    ("something else", "change on sw:\n    apply:\n        vlan 9\n    print(1)\n    rollback:\n        no vlan 9\n    verify:\n        True", 4),
    ("unknown section", "change on sw:\n    apply:\n        vlan 9\n    rollback:\n        no vlan 9\n    check:\n        True", 6),
    ("section twice", "change on sw:\n    apply:\n        vlan 9\n    apply:\n        vlan 10\n    rollback:\n        no vlan 9\n    verify:\n        True", 0),
    ("nothing at all", "change on sw:\n    pass", 0),
]
CHANGE_BAD_SRC = [S(HEAD + textwrap.indent(b + "\n", " " * 8) + SECOND) for _, b, _ in CHANGE_BAD]


@pytest.mark.parametrize("i", range(len(CHANGE_BAD)), ids=[c[0] for c in CHANGE_BAD])
def test_change_block_mistakes(i: int) -> None:
    name, body, exact = CHANGE_BAD[i]
    p = P(CHANGE_BAD_SRC[i])
    n = len(body.splitlines())
    lines = p.err_lines()
    inside = [ln for ln in lines if OFF + 1 <= ln <= OFF + n]
    assert inside, (name, p.errors())
    if exact:
        assert exact + OFF in inside, p.errors()
    # the reading goes on: the mistake of class B further down is also reported
    second = OFF + n + 2
    assert (second, "this line cannot stand in the body of a class") in p.errors()
    assert lines == sorted(lines)


# 5. rule and on ----------------------------------------------------------------

RULE_CLASS = C('rule "no telnet" for d where d.role != "server":\n    not config.has("transport input telnet")\n    config.has("x")')
RULE_PLAIN = C('rule "r" for d:\n    True')


def test_rule_in_class_body() -> None:
    p = P(RULE_CLASS)
    assert p.errors() == []
    st = p.cls_body()[0]
    assert (cls(st), st.kind, st.line) == ("Statement", "rule", 1 + OFF_C)
    assert p.ptexts(st) == sorted(['"no telnet"', "d", 'd.role != "server"'])
    assert [label(n) for n in st.body] == ["line", "line"]
    q = P(RULE_PLAIN)
    assert q.errors() == []
    assert q.ptexts(q.cls_body()[0]) == ['"r"', "d"]


RULE_EMPTY = C('rule "a" for d:\nx: int = 1', after="class B:\n    print(\"hi\")\n")
RULE_BLOCK = C('rule "a" for d:\n    True\n    if x:\n        y', after="class B:\n    print(\"hi\")\n")
RULE_TOP = S(EDITION + 'rule "a" for d:\n    True\nclass A:\n    pass\n')
RULE_METHOD = M('rule "a" for d where d.up:\n    d.up')


def test_rule_with_no_test() -> None:
    p = P(RULE_EMPTY)
    assert 1 + OFF_C in p.err_lines(), p.errors()
    assert (6, "this line cannot stand in the body of a class") in p.errors()


def test_rule_holding_a_block() -> None:
    p = P(RULE_BLOCK)
    assert [ln for ln in p.err_lines() if 1 + OFF_C <= ln <= 4 + OFF_C], p.errors()
    assert (8, "this line cannot stand in the body of a class") in p.errors()


def test_rule_at_top_is_refused() -> None:
    p = P(RULE_TOP)
    assert 2 in p.err_lines(), p.errors()


def test_rule_in_method() -> None:
    p = P(RULE_METHOD)
    assert p.errors() == []
    assert p.find("rule").line == 1 + OFF


KINDS = {"syslog", "trap", "netflow"}
# (header, part texts, without the KIND)
ON_CASES = [
    ("on syslog from devices:", ["devices"]),
    ('on syslog port 5514 from devices matching "UPDOWN" as e:', ['"UPDOWN"', "5514", "devices", "e"]),
    ("on syslog port 5514 address 192.0.2.50 from devices as e:", ["192.0.2.50", "5514", "devices", "e"]),
    ("on syslog address 2001:db8::5 from devices:", ["2001:db8::5", "devices"]),
    ('on trap from devs matching "1.3.6.1.6.3.1.1.5" as t:', ['"1.3.6.1.6.3.1.1.5"', "devs", "t"]),
    ("on trap port 1162 from A.devs as t:", ["1162", "A.devs", "t"]),
    ("on netflow port 2055 from devs as fl:", ["2055", "devs", "fl"]),
    ("on netflow from [d1, d2]:", ["[d1, d2]"]),
]
ON_SRC = [C(h + "\n    print(1)") for h, _ in ON_CASES]


@pytest.mark.parametrize("i", range(len(ON_CASES)), ids=[c[0] for c in ON_CASES])
def test_on_forms(i: int) -> None:
    head, parts = ON_CASES[i]
    p = P(ON_SRC[i])
    assert p.errors() == []
    st = p.cls_body()[0]
    assert (cls(st), st.kind, st.line) == ("Statement", "on", 1 + OFF_C)
    assert sorted(set(p.ptexts(st)) - KINDS) == sorted(parts)
    assert [label(n) for n in st.body] == ["line"]


ON_TOP = S(EDITION + "on syslog from d:\n    pass\nclass A:\n    pass\n")
ON_METHOD = M("on syslog from d:\n    pass")


def test_on_at_top_has_its_own_message() -> None:
    """5.1.2: an on block at the top gets the message of 8.10.3 in place of the class one."""
    p = P(ON_TOP)
    at2 = [m for ln, m in p.errors() if ln == 2]
    assert at2, p.errors()
    assert "code must be inside a class" not in at2


def test_on_in_method_is_refused() -> None:
    p = P(ON_METHOD)
    assert 1 + OFF in p.err_lines(), p.errors()


# 6. Python's compound statements (rule 2) --------------------------------------

PY_CASES = [
    ("if x:\n    a\nelif y:\n    b\nelse:\n    c", [(0, "if"), (1, "line"), (0, "elif"), (1, "line"), (0, "else"), (1, "line")]),
    ("while x:\n    a\nelse:\n    b", [(0, "while"), (1, "line"), (0, "else"), (1, "line")]),
    (
        "try:\n    a\nexcept E as e:\n    b\nexcept:\n    c\nelse:\n    d\nfinally:\n    e",
        [(0, "try"), (1, "line"), (0, "except"), (1, "line"), (0, "except"), (1, "line"), (0, "else"), (1, "line"), (0, "finally"), (1, "line")],
    ),
    ("try:\n    a\nfinally:\n    b", [(0, "try"), (1, "line"), (0, "finally"), (1, "line")]),
    ("try:\n    a\nexcept* E:\n    b", [(0, "try"), (1, "line"), (0, "except"), (1, "line")]),
    ("with a as b, c:\n    d", [(0, "with"), (1, "line")]),
    ("with (\n    a as b,\n    c as d,\n):\n    e", [(0, "with"), (1, "line")]),
    (
        'match cmd:\n    case [x, y]:\n        a\n    case {"k": v}:\n        b\n    case P(x=0) if v > 1:\n        c\n    case _:\n        d',
        [(0, "match"), (1, "case"), (2, "line"), (1, "case"), (2, "line"), (1, "case"), (2, "line"), (1, "case"), (2, "line")],
    ),
    ("match (x):\n    case 1:\n        a", [(0, "match"), (1, "case"), (2, "line")]),
    ("def f(x: int = 1, *a: int, **k: str) -> dict[str, int]:\n    return {}", [(0, "def"), (1, "line")]),
    ("class B(Base, metaclass=M):\n    x: int = 1", [(0, "class"), (1, "line")]),
    (
        "async def f() -> None:\n    async for x in y:\n        a\n    async with z as w:\n        b",
        [(0, "def"), (1, "for"), (2, "line"), (1, "with"), (2, "line")],
    ),
    ("if x: y", [(0, "if"), (1, "line")]),
    ("class C: pass", [(0, "class"), (1, "line")]),
    ("def g(): return 1", [(0, "def"), (1, "line")]),
    ("try: a\nexcept E: b", [(0, "try"), (1, "line"), (0, "except"), (1, "line")]),
    ("with open(p) as fh: data = fh.read()", [(0, "with"), (1, "line")]),
    ("if x:\n    pass\nelif y: pass\nelse: pass", [(0, "if"), (1, "line"), (0, "elif"), (1, "line"), (0, "else"), (1, "line")]),
    ("if (lambda: 1)():\n    a", [(0, "if"), (1, "line")]),
    ("if lambda: 0:\n    a", [(0, "if"), (1, "line")]),
    ("x = lambda a: a", [(0, "line")]),
    ("lambda: 1", [(0, "line")]),
    ("for f in [lambda: 1]:\n    a", [(0, "for"), (1, "line")]),
    ("while (n := n - 1):\n    a", [(0, "while"), (1, "line")]),
    ("if d[1:2] == {1: 2}[1]:\n    a", [(0, "if"), (1, "line")]),
    ('x: dict[str, int] = {"a": 1}', [(0, "line")]),
    ("y = d[1:2]", [(0, "line")]),
    ("match = 3", [(0, "line")]),
    ("case.x = 1", [(0, "line")]),
    ("match(x)", [(0, "line")]),
    ("case = [1]", [(0, "line")]),
    ("match = {1: 2}", [(0, "line")]),
    ("print(x) if y else z", [(0, "line")]),
    ("type X = int", [(0, "line")]),
    ("global a", [(0, "line")]),
    ("if x:\n    # a comment\n    a", [(0, "if"), (1, "line")]),
    ("if x:\n\n    a\n\n    # c\nb", [(0, "if"), (1, "line"), (0, "line")]),
    ("if a and \\\n        b:\n    c", [(0, "if"), (1, "line")]),
    ("if (a and\n        b):\n    c", [(0, "if"), (1, "line")]),
    ("if a:  # x: y\n    b", [(0, "if"), (1, "line")]),
    ('if a == ":":\n    b', [(0, "if"), (1, "line")]),
    (
        "if a:\n    for b in c:\n        while d:\n            with e:\n                f\n    g",
        [(0, "if"), (1, "for"), (2, "while"), (3, "with"), (4, "line"), (1, "line")],
    ),
    ("@d1\n@d2(x=1)\ndef f() -> None:\n    pass", [(0, "def"), (1, "line")]),
]
PY_SRC = [M(c[0]) for c in PY_CASES]


def no_decorators(nodes: list) -> list:
    """The body without the decorator lines, should a reading keep them there too."""
    deco = {id(d) for n in walk(nodes) if cls(n) == "PyBlock" for d in (n.decorators or [])}
    out = []
    for n in nodes:
        if id(n) in deco:
            continue
        out.append(n)
    return out


@pytest.mark.parametrize("i", range(len(PY_CASES)), ids=[c[0].splitlines()[0][:40] for c in PY_CASES])
def test_python_blocks(i: int) -> None:
    body, want = PY_CASES[i]
    p = P(PY_SRC[i])
    assert p.errors() == []
    no_statement(p)
    assert outline(no_decorators(p.main())) == want
    for n in walk(p.main()):
        if cls(n) == "PyBlock":
            head = p.f.tokens[n.header.first].text
            assert head in (n.keyword, "async"), (head, n.keyword)
            assert p.norm(n.header).startswith(n.keyword if head != "async" else "async " + n.keyword)


ASYNC = M("async def f() -> None:\n    async for x in y:\n        a\n    async with z as w:\n        b")


def test_async_kept_in_header() -> None:
    p = P(ASYNC)
    d = p.main()[0]
    assert d.keyword == "def" and name_text(p, d) == "f"
    assert p.norm(d.header).startswith("async def f()")
    assert [(n.keyword, p.norm(n.header).split()[:2]) for n in d.body] == [("for", ["async", "for"]), ("with", ["async", "with"])]


DEFS = M("def f(x: int) -> int:\n    return x\nclass B:\n    def m(self) -> None:\n        pass")


def test_names_of_def_and_class() -> None:
    p = P(DEFS)
    m = p.main()
    assert [(n.keyword, name_text(p, n)) for n in m] == [("def", "f"), ("class", "B")]
    assert name_text(p, m[1].body[0]) == "m"


DECO = PY_SRC[-1]


def test_decorators() -> None:
    p = P(DECO)
    d = [n for n in p.main() if cls(n) == "PyBlock"][0]
    assert d.keyword == "def" and d.line == 3 + OFF
    assert [cls(x) for x in d.decorators] == ["PyLine", "PyLine"]
    assert [p.norm(x) for x in d.decorators] == ["@d1", "@d2(x=1)"]
    assert [x.line for x in d.decorators] == [1 + OFF, 2 + OFF]


def test_header_leaf_of_if_and_else() -> None:
    p = P(PY_SRC[0])
    m = p.main()
    assert p.norm(m[0].header) in ("if x:", "if x")
    assert p.norm(m[2].header) in ("else:", "else")
    assert p.norm(m[0].body[0]) == "a"


SEMI = M("if x: y; z")


def test_body_on_header_line_with_semicolon() -> None:
    """Rule 2: a body on the header's line is read as statements. One PyLine or two is not settled."""
    p = P(SEMI)
    b = p.main()[0]
    assert b.body and all(cls(n) == "PyLine" for n in b.body)
    assert "".join(p.text(n) for n in b.body).replace(" ", "").rstrip("\n") in ("y;z", "yz", "y;z;")


NO_END = S(EDITION + "class A:\n    def m(self) -> None:\n        if x:\n            pass")


def test_file_with_no_line_end() -> None:
    p = P(NO_END)
    assert p.errors() == []
    assert outline(p.top()) == [(0, "class"), (1, "def"), (2, "if"), (3, "line")]


BLANKS = S(
    "# head\n\nedition 2027\n# after\n\n\nimport os  # why\n\n# c\nclass A:\n\n    # in\n    x: int = 1\n\n"
    "    def m(self) -> None:\n        # in m\n\n        y = [\n            1,  # one\n\n            2,\n        ]\n# end\n"
)


def test_blank_lines_and_comments_anywhere() -> None:
    p = P(BLANKS)
    assert p.errors() == []
    assert p.f.edition is not None and p.f.edition.line == 3
    assert outline(p.top()) == [(0, "line"), (0, "class"), (1, "line"), (1, "def"), (2, "line")]
    assert [(label(n), n.line) for n in p.top()] == [("line", 7), ("class", 10)]


# 7. Rule 3: every other line is a PyLine, not judged ----------------------------

BAD_PY = ["x = = 3", "print x", "if x", "return return", "1 +", "def", "else", "x = 1 2 3"]
BAD_PY_SRC = [M(b) for b in BAD_PY]


@pytest.mark.parametrize("i", range(len(BAD_PY)), ids=BAD_PY)
def test_invalid_python_is_a_pyline(i: int) -> None:
    p = P(BAD_PY_SRC[i])
    assert p.errors() == []
    assert [(label(n), n.line) for n in p.main()] == [("line", 1 + OFF)]


# 8. The structure of a program (5.1, 5.2) and rule 5 ---------------------------

TOP_OK = S(
    'edition 2027\n"""Doc."""\nimport os\nfrom x import y\nfrom __future__ import annotations\nlazy import json\n'
    "# c\n\n\n@dataclass\nclass B:\n    x: int = 0\n\n\nclass A:\n    pass\n"
)
CLASS_OK = C(
    '"""Doc."""\n...\npass\nx: int = 1\ny = 2\nz: str\ntype T = int\n'
    "def m(self) -> None:\n    pass\nasync def n(self) -> None:\n    pass\n"
    "@staticmethod\ndef s() -> None:\n    retry 3:\n        pass\nclass Inner:\n    pass\n"
    'rule "r" for d:\n    True\non syslog from ds:\n    pass\n'
)


def test_top_and_class_body_that_are_allowed() -> None:
    assert P(TOP_OK).errors() == []
    assert P(CLASS_OK).errors() == []


TOP_BAD = [
    "x = 1",
    "x: int = 1",
    'print("hi")',
    "def f() -> None:\n    pass",
    "async def f() -> None:\n    pass",
    "if x:\n    pass\nelse:\n    pass",
    "for x in y:\n    pass",
    "while x:\n    pass",
    "try:\n    pass\nexcept E:\n    pass",
    "with a:\n    pass",
    "match x:\n    case 1:\n        pass",
    "type X = int",
    '"""A second text."""',
    "retry 3:\n    pass",
    "every 1s:\n    pass",
    "wait until x timeout 1s",
    "for d in ds where d.up:\n    pass",
]
TOP_BAD_SRC = [S(EDITION + "import os\n" + b + "\nclass A:\n    pass\n") for b in TOP_BAD]


@pytest.mark.parametrize("i", range(len(TOP_BAD)), ids=[b.splitlines()[0] for b in TOP_BAD])
def test_top_of_file_refuses(i: int) -> None:
    """5.1.2, and docs/language.md: one message per statement."""
    p = P(TOP_BAD_SRC[i])
    assert p.errors() == [(3, "code must be inside a class")]


CLASS_BAD = [
    'print("hi")',
    "f(1)",
    "if x:\n    pass",
    "for x in y:\n    pass",
    "while True:\n    pass",
    "try:\n    pass\nexcept E:\n    pass",
    "with a:\n    pass",
    "match x:\n    case 1:\n        pass",
    "import os",
    "retry 3:\n    pass",
    "every 1s:\n    pass",
    "wait until x timeout 1s",
    "watch x every 1s",
    "change on sw:\n    apply:\n        vlan 9\n    rollback:\n        no vlan 9\n    verify:\n        True",
]
CLASS_BAD_SRC = [C("x: int = 1\n" + b) for b in CLASS_BAD]


@pytest.mark.parametrize("i", range(len(CLASS_BAD)), ids=[b.splitlines()[0] for b in CLASS_BAD])
def test_class_body_refuses(i: int) -> None:
    p = P(CLASS_BAD_SRC[i])
    assert p.errors() == [(2 + OFF_C, "this line cannot stand in the body of a class")]


SECOND_DOC = C('"""a"""\n"""b"""')
CLASS_IN_METHOD = M('class B:\n    x: int = 1\n    print("hi")')
CLASS_IN_CLASS = C('class B:\n    print("hi")')


def test_class_rule_everywhere() -> None:
    assert P(SECOND_DOC).errors() == [(2 + OFF_C, "this line cannot stand in the body of a class")]
    assert P(CLASS_IN_METHOD).errors() == [(3 + OFF, "this line cannot stand in the body of a class")]
    assert P(CLASS_IN_CLASS).errors() == [(2 + OFF_C, "this line cannot stand in the body of a class")]


SHELL = S("x = 1\nprint(x)\nif x:\n    pass\nretry 3:\n    pass\nimport os\nfor d in ds where d.up:\n    pass\n")
SHELL_CLASS = S("x = 1\nclass A:\n    print(1)\n")


def test_shell_allows_loose_lines() -> None:
    a = P(SHELL, shell=True)
    assert a.errors() == []
    b = P(SHELL)
    assert len(b.errors()) == 5 and all(m == "code must be inside a class" for _, m in b.errors())
    assert places(a.f.body) == places(b.f.body)
    assert [label(n) for n in a.top()] == ["line", "line", "if", "retry", "line", "for"]


def test_shell_keeps_the_class_rule() -> None:
    p = P(SHELL_CLASS, shell=True)
    assert p.errors() == [(3, "this line cannot stand in the body of a class")]


# 9. The edition line (3) --------------------------------------------------------

ED_OK = S("edition 2027\nclass A:\n    pass\n")
ED_COMMENT = S("edition 2027  # the first\nclass A:\n    pass\n")
ED_LATER = S("# a head comment\n\nedition 2027\nclass A:\n    pass\n")
ED_NONE = S("class A:\n    pass\n")
ED_UNKNOWN = S("edition 1999\nclass A:\n    pass\n")
ED_NOT_FIRST = S("import os\nedition 2027\nclass A:\n    pass\n")
ED_TWICE = S("edition 2027\nedition 2027\nclass A:\n    pass\n")


@pytest.mark.parametrize("src,line", [(ED_OK, 1), (ED_COMMENT, 1), (ED_LATER, 3)], ids=["first", "comment", "after-comment"])
def test_edition_right(src: str, line: int) -> None:
    p = P(src)
    assert p.errors() == []
    assert p.f.edition is not None and p.f.edition.line == line


def test_edition_missing() -> None:
    p = P(ED_NONE)
    assert p.f.edition is None
    assert [label(n) for n in p.top()] == ["class"]


def test_edition_unknown_lists_the_known() -> None:
    p = P(ED_UNKNOWN)
    assert [ln for ln, _ in p.errors()] == [1]
    e = [x for x in p.f.errors if x.level == "error"][0]
    assert "2027" in e.message + " " + e.hint  # the list of the known ones is the hint


@pytest.mark.parametrize("src", [ED_NOT_FIRST, ED_TWICE], ids=["not-first", "twice"])
def test_edition_out_of_place(src: str) -> None:
    p = P(src)
    assert 2 in p.err_lines(), p.errors()


# 11. Several mistakes of Bogolang's own (rule 4) --------------------------------

THREE = S(
    "edition 2027\n"
    "x = 1\n"
    "class A:\n"
    '    print("hi")\n'
    "    @staticmethod\n"
    "    def main(args: list[str]) -> None:\n"
    "        on syslog from d:\n"
    "            pass\n"
)


def test_three_mistakes_in_order() -> None:
    p = P(THREE)
    e = p.errors()
    assert [ln for ln, _ in e] == [2, 4, 7], e
    assert e[0] == (2, "code must be inside a class")
    assert e[1] == (4, "this line cannot stand in the body of a class")


WAIT_TWICE = M("wait until ok()\nprint(1)\nwait until ok() every 5s")


def test_header_without_its_form_twice() -> None:
    """8.2.3: `timeout` is required. The reading goes on to the next line."""
    p = P(WAIT_TWICE)
    assert p.err_lines() == [1 + OFF, 3 + OFF], p.errors()
    assert (2 + OFF) in [n.line for n in walk(p.main()) if label(n) == "line"]


# 12. The places ----------------------------------------------------------------

PLACE_ONE = M("wait until ok() timeout 2min\nprint(1)")


def test_place_of_statement_on_one_line() -> None:
    p = P(PLACE_ONE)
    st = p.main()[0]
    text = "wait until ok() timeout 2min"
    assert (st.line, st.col, st.end_line) == (1 + OFF, 8, 1 + OFF)
    assert st.end_col >= 8 + len(text)
    assert p.text(st).startswith(text)
    nxt = p.main()[1]
    assert st.last < nxt.first


def test_place_of_statement_over_lines() -> None:
    p = P(CONT_SRC[0])
    st = p.main()[0]
    assert (st.line, st.col) == (1 + OFF, 8)
    assert st.end_line >= 3 + OFF  # the header is on two lines, the body on the third


PLACE_BLOCK = M("if x:\n    a\n    b\nc")


def test_place_of_block() -> None:
    p = P(PLACE_BLOCK)
    b, c = p.main()
    assert (b.line, b.col) == (1 + OFF, 8)
    assert b.end_line >= 3 + OFF
    assert b.last < c.first
    assert (b.body[1].line, b.body[1].col, b.body[1].end_line) == (3 + OFF, 12, 3 + OFF)
    assert b.body[1].end_col >= 13
    assert (c.line, c.col) == (4 + OFF, 8)


PLACE_LEAF = M("for d in ds where d.up parallel 4:\n    pass")


def test_place_of_leaf() -> None:
    p = P(PLACE_LEAF)
    st = p.main()[0]
    line = p.src.splitlines()[OFF]
    spans = {p.text(v): v for v in parts_of(st).values()}
    w = spans["d.up"]
    col = line.index("d.up")
    assert (w.line, w.col, w.end_line, w.end_col) == (1 + OFF, col, 1 + OFF, col + 4)
    n = spans["4"]
    assert (n.line, n.col, n.end_col) == (1 + OFF, line.index(" 4:") + 1, line.index(" 4:") + 2)


def test_place_of_header_leaf() -> None:
    p = P(PLACE_BLOCK)
    h = p.main()[0].header
    assert (h.line, h.col, h.end_line) == (1 + OFF, 8, 1 + OFF)


# 10. Rule 6: every token once, in order, and the text given back ---------------

STRUCT_KINDS = {"newline", "nl", "indent", "dedent", "comment", "endmarker", "device"}
STRUCT_WORDS = {
    "for", "in", "where", "parallel", "wait", "until", "timeout", "every", "retry", "only",
    "between", "and", "watch", "alert", "when", "per", "as", "change", "on", "revert_after",
    "apply", "rollback", "verify", "rule", "port", "address", "from", "matching",
    "syslog", "trap", "netflow",
}


def check_rule6(src: str, f: object) -> None:
    toks = f.tokens
    # the tokens give the text back, in order
    prev = 0
    for t in toks:
        a = at(src, t.line, t.col)
        b = at(src, t.end_line, t.end_col)
        assert a >= prev, ("tokens out of order", t)
        gap = src[prev:a].replace("\\\n", "")
        assert gap.strip() == "", ("text between tokens", repr(src[prev:a]), t)
        assert src[a:b] == t.text, ("token is not its text", t, repr(src[a:b]))
        prev = max(prev, b)
    assert src[prev:].strip() == ""
    # each node's place comes from its tokens
    for n in walk(f.body):
        a, b = toks[n.first], toks[n.last]
        assert (n.line, n.col, n.end_line, n.end_col) == (a.line, a.col, b.end_line, b.end_col), label(n)
    # each token in at most one leaf
    leaves: list[tuple[int, int, str]] = []
    seen: set[int] = set()
    device_texts: set[int] = set()

    def add(span: object, what: str) -> None:
        if span is None or id(span) in seen:
            return
        seen.add(id(span))
        assert 0 <= span.first <= span.last < len(toks), what
        leaves.append((span.first, span.last, what))

    def go(nodes: list) -> None:
        for n in nodes:
            c = cls(n)
            if c == "PyLine":
                add(n, "line")
            elif c == "PyBlock":
                for d in n.decorators or []:
                    add(d, "decorator")
                add(n.header, "header " + n.keyword)
                go(n.body)
            elif c == "Statement":
                for k, v in parts_of(n).items():
                    add(v, f"{n.kind}.{k}")
                go(n.body)
            elif c == "Section":
                go(n.lines)
            elif c == "DeviceLine":
                # DESIGN.md 76.15, ruling 1: a device line is cut into text tokens, brace tokens
                # (structure) and the tokens of each expression, which are leaves
                for x in n.pieces:
                    if hasattr(x, "first"):
                        add(x, "device expression")
                    else:
                        device_texts.add(x)
            else:
                raise AssertionError(f"unknown node {c}")

    go(f.body)
    leaves.sort()
    for x, y in zip(leaves, leaves[1:]):
        assert x[1] < y[0], ("a token in two leaves", x, y)
    covered = {i for a, b, _ in leaves for i in range(a, b + 1)}
    device_lines = [n.first for n in walk(f.body) if cls(n) == "DeviceLine"]
    ed = f.edition.line if f.edition is not None else None
    for i, t in enumerate(toks):
        if i in covered or t.kind in STRUCT_KINDS or t.text == ":" or t.line == ed:
            continue
        if t.kind == "op" and t.text in "{}" and any(abs(i - j) <= 2 or toks[j].line == t.line for j in device_lines):
            continue  # a brace of a device line is structure (ruling 1)
        assert t.kind == "name" and t.text in STRUCT_WORDS, ("a token in no leaf", t)


CHUNK = 3  # sources per case, to keep the count of cases small


@pytest.mark.parametrize("n", range(0, len(SOURCES), CHUNK))
def test_rule6_every_token_once(n: int) -> None:
    for k in range(n, min(n + CHUNK, len(SOURCES))):
        src = SOURCES[k]
        try:
            check_rule6(src, parse(src, shell=src in (SHELL, SHELL_CLASS)))
        except AssertionError as e:
            raise AssertionError(f"source {k}: {src!r}\n{e}") from None


def test_parse_raises_nothing_and_keeps_tokens() -> None:
    f = parse(THREE, name="three.bogo")
    assert f.tokens and f.tokens[0].line == 1
    assert isinstance(f.errors, list) and isinstance(f.body, list)
