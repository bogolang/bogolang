"""The parser of Bogolang, part 2 (DESIGN.md 76.14): the nodes, the seven rules and the rulings.

The messages and hints are compared with today's statements.py, reader.py and checker.py by
tests/test_parser_proof.py on every program we have; here each case is shown on its own.
"""

from __future__ import annotations

import pytest

from bogolang.parser import parse
from bogolang.tree import DeviceLine, File, Node, PyBlock, PyLine, Section, Span, Statement, walk

E = "edition 2027\n"


def text(f: File, n: Node) -> str:
    return " ".join(t.text for t in f.tokens[n.first:n.last + 1] if t.kind not in ("nl", "comment"))


def errors(source: str, shell: bool = False) -> list[tuple[str, int]]:
    return [(e.message, e.line) for e in parse(source, shell=shell).errors if e.level == "error"]


def in_main(body: str) -> str:
    lines = "".join("        " + s + "\n" for s in body.split("\n"))
    return E + "class P:\n    @staticmethod\n    def main(args: list[str]) -> None:\n" + lines


def nodes(source: str, kind: type, shell: bool = True) -> list:  # type: ignore[type-arg]
    return [n for n in walk(parse(source, shell=shell).body) if isinstance(n, kind)]


# ------------------------------------------------------------------ the file and the edition

def test_the_edition_line_is_not_in_the_body() -> None:
    f = parse("# note\nedition 2027  # c\nimport os\n")
    assert f.version == "2027" and f.edition is not None and text(f, f.edition) == "edition 2027"
    assert [type(n) for n in f.body] == [PyLine] and f.errors == []


def test_an_unknown_edition_lists_the_known_ones() -> None:
    e = parse("edition 2027a\n").errors[0]
    assert (e.message, e.hint, e.line, e.col, e.end_col) == ('"2027a" is not a known edition', "Known editions: 2027.",
                                                             1, 8, 13)
    assert len(parse("edition 2027a\n").errors) == 1  # the lexer's reading of 2027a is not kept


def test_no_edition_line_is_a_warning() -> None:
    w = parse("import os\n").errors[0]
    assert (w.level, w.message, w.hint) == ("warning", "this file does not say which edition it is written for",
                                            'Add "edition 2027" as the first line.')
    assert parse("import os\n", shell=True).errors == []  # the shell reads no edition, as today


def test_an_edition_line_after_code_is_python() -> None:
    f = parse("import os\nedition 2027\n", shell=True)
    assert f.edition is None and len(f.body) == 2


# ------------------------------------------------------------------ rule 2: Python's blocks

def test_if_elif_else_are_clauses_next_to_each_other() -> None:
    f = parse("if a:\n    x\nelif b:\n    y\nelse:\n    z\n", shell=True)
    assert [(n.keyword, n.line, [c.line for c in n.body]) for n in f.body if isinstance(n, PyBlock)] == \
        [("if", 1, [2]), ("elif", 3, [4]), ("else", 5, [6])]


def test_the_header_leaf_stops_before_the_colon() -> None:
    f = parse("for x in y:  # c\n    pass\n", shell=True)
    b = f.body[0]
    assert isinstance(b, PyBlock) and text(f, b.header) == "for x in y"
    assert b.last == b.body[-1].last  # a block ends at the last token of its body, not at the dedent


def test_a_body_on_the_header_line_is_one_pyline() -> None:
    f = parse("if x: y; z  # c\n", shell=True)
    b = f.body[0]
    assert isinstance(b, PyBlock) and len(b.body) == 1 and isinstance(b.body[0], PyLine)
    assert f.tokens[b.body[0].last].kind == "comment"  # the comment at its end belongs to it


def test_the_colon_of_a_lambda_is_not_the_header_colon() -> None:
    b = nodes("with patch(lambda: 1) as p, lambda: 2:\n    pass\nif lambda: x:\n    pass\n", PyBlock)
    assert [(n.keyword, len(n.body)) for n in b] == [("with", 1), ("if", 1)]
    assert nodes("f = lambda: 3\n", PyBlock) == []


def test_colons_in_brackets_are_not_the_header_colon() -> None:
    f = parse("def f(a: int, b: dict[str, int] = {1: 2}) -> int:\n    return a[1:2]\n", shell=True)
    b = f.body[0]
    assert isinstance(b, PyBlock) and b.name == "f" and text(f, b.header).endswith("-> int")


def test_match_and_case_are_soft_words() -> None:
    f = parse("match x:\n    case 1:\n        pass\n    case _:\n        pass\nmatch = 3\nmatch(x)\ncase = 1\n",
              shell=True)
    m = f.body[0]
    assert isinstance(m, PyBlock) and m.keyword == "match"
    assert [(c.keyword, c.line) for c in m.body if isinstance(c, PyBlock)] == [("case", 2), ("case", 4)]
    assert [type(n) for n in f.body[1:]] == [PyLine, PyLine, PyLine]


def test_type_is_a_soft_word_in_a_simple_line() -> None:
    assert [type(n) for n in parse("type X = int\ntype = 3\n", shell=True).body] == [PyLine, PyLine]


def test_async_is_kept_in_the_header() -> None:
    f = parse("async def f():\n    async for x in y:\n        pass\n    async with a:\n        pass\n", shell=True)
    b = [n for n in walk(f.body) if isinstance(n, PyBlock)]
    assert [(n.keyword, f.tokens[n.header.first].text) for n in b] == [("def", "async"), ("for", "async"),
                                                                        ("with", "async")]
    assert b[0].name == "f"


def test_decorators_belong_to_their_def() -> None:
    f = parse("@a\n# c\n@b(1)\nclass C:\n    @staticmethod\n    def m() -> None: ...\n", shell=True)
    c = f.body[0]
    assert isinstance(c, PyBlock) and c.name == "C" and [d.line for d in c.decorators] == [1, 3]
    assert c.line == 4 and isinstance(c.body[0], PyBlock) and [d.line for d in c.body[0].decorators] == [5]


def test_a_class_or_def_inside_a_method() -> None:
    b = nodes("class A:\n    def m(self) -> None:\n        class B:\n            pass\n        def g() -> None:\n"
              "            pass\n", PyBlock)
    assert [(n.keyword, n.name, n.line) for n in b] == [("class", "A", 1), ("def", "m", 2), ("class", "B", 3),
                                                         ("def", "g", 5)]


def test_else_after_for_while_and_try() -> None:
    src = "for x in y:\n    a\nelse:\n    b\nwhile c:\n    d\nelse:\n    e\ntry:\n    f\nexcept E:\n    g\n" \
          "else:\n    h\nfinally:\n    i\n"
    assert [n.keyword for n in parse(src, shell=True).body] == ["for", "else", "while", "else", "try", "except",
                                                               "else", "finally"]


def test_a_backslash_continues_the_line() -> None:
    f = parse("x = 1 + \\\n    2\nif a and \\\n        b:\n    pass\n", shell=True)
    assert isinstance(f.body[0], PyLine) and f.body[0].end_line == 2
    assert isinstance(f.body[1], PyBlock) and f.body[1].line == 3 and f.body[1].body[0].line == 5


def test_a_comment_between_a_header_and_its_body() -> None:
    f = parse("if x:\n    # why\n\n    y\n", shell=True)
    assert isinstance(f.body[0], PyBlock) and [n.line for n in f.body[0].body] == [4]


def test_a_block_that_ends_the_file_with_no_line_end() -> None:
    f = parse("class A:\n    def m(self) -> None:\n        pass", shell=True)
    a = f.body[0]
    assert isinstance(a, PyBlock) and isinstance(a.body[0], PyBlock) and text(f, a.body[0].body[0]) == "pass"


def test_an_indent_no_header_opened_is_kept_for_python() -> None:
    f = parse("x = 1\n    y = 2\n", shell=True)
    assert [n.line for n in f.body] == [1, 2] and f.errors == []


# ------------------------------------------------------------------ rule 1: the statements of section 8

def stmt(body: str) -> Statement:
    found = [n for n in walk(parse(in_main(body)).body) if isinstance(n, Statement)]
    assert len(found) == 1, found
    return found[0]


def parts(body: str) -> dict[str, str]:
    f = parse(in_main(body))
    s = next(n for n in walk(f.body) if isinstance(n, Statement))
    return {k: text(f, v) for k, v in s.parts.items()}


def test_every_header_and_its_parts() -> None:
    assert parts("for d in xs where d.up parallel 4:\n    pass") == {"target": "d", "in": "xs", "where": "d . up",
                                                                   "parallel": "4"}
    assert parts("wait until ok() timeout 2min every 5s") == {"until": "ok ( )", "timeout": "2min", "every": "5s"}
    assert parts("retry 3 every 5s:\n    pass") == {"number": "3", "every": "5s"}
    assert parts("every 1min:\n    pass") == {"duration": "1min"}
    assert parts('only between time"02:00" and time"04:00" UTC:\n    pass') == \
        {"between": 'time"02:00"', "and": 'time"04:00"', "zone": "UTC"}
    assert parts("watch ping(h) every 1s for 5min") == {"expression": "ping ( h )", "every": "1s", "for": "5min"}
    f = parse(in_main("every 1min:\n    alert when r.loss > 5pct for 3min per d as a:\n        pass"))
    a = next(n for n in walk(f.body) if isinstance(n, Statement) and n.kind == "alert")
    assert {k: text(f, v) for k, v in a.parts.items()} == {"when": "r . loss > 5pct", "for": "3min", "per": "d",
                                                           "as": "a"}


def test_the_headers_of_a_class_body() -> None:
    src = E + ('class P:\n    rule "x" for d where d.up:\n        config.has("a")\n'
               '    on syslog port 5514 address 192.0.2.1 from ds matching "UP" as e:\n        pass\n')
    f = parse(src)
    got = {n.kind: {k: text(f, v) for k, v in n.parts.items()} for n in walk(f.body) if isinstance(n, Statement)}
    assert got == {"rule": {"name": '"x"', "for": "d", "where": "d . up"},
                   "on": {"kind": "syslog", "port": "5514", "address": "192.0.2.1", "from": "ds", "matching": '"UP"',
                          "as": "e"}}
    assert f.errors == []


def test_a_statement_word_elsewhere_is_a_name() -> None:
    for line in ("every = 3", "watch(x)", "watch.on = 1", "retry(3)", "on = True", "x = [every\n    for every in y]",
                 'print("for d in xs where c parallel 4:")'):
        f = parse(in_main(line))
        assert not [n for n in walk(f.body) if isinstance(n, Statement)], line
        assert not [e for e in f.errors if e.level == "error"], line


def test_a_for_without_where_or_parallel_is_pythons() -> None:
    f = parse(in_main("for x in y:\n    pass"))
    assert [n.keyword for n in walk(f.body) if isinstance(n, PyBlock)] == ["class", "def", "for"]


def test_a_header_continued_over_lines_is_one_header() -> None:
    s = stmt("retry (\n    3) every 5s:\n    pass")
    assert s.kind == "retry" and s.line == 5 and s.body[0].line == 7
    s = stmt("for n in [1, 2] where (n >\n        0) parallel 2:\n    pass")
    assert s.kind == "for" and set(s.parts) == {"target", "in", "where", "parallel"}


def test_a_for_with_where_and_else() -> None:
    f = parse(in_main("for x in y where x:\n    pass\nelse:\n    pass"))
    body = next(n for n in walk(f.body) if isinstance(n, PyBlock) and n.keyword == "def").body
    assert [type(n).__name__ for n in body] == ["Statement", "PyBlock"] and body[1].keyword == "else"  # type: ignore[attr-defined]


def test_a_header_that_has_not_its_form_is_a_pyline_and_a_mistake() -> None:
    cases = [("wait until ok()", "wait until needs a timeout", "Write it as: wait until ready() timeout 2min"),
             ("for d in xs parallel :\n    pass", None, None),
             ("watch x", "watch needs every and a time", "Write it as: watch ping(host) every 1s"),
             ("watch x every 1s:\n    pass", "watch is one line, with no block",
              "Write it as: watch ping(host) every 1s for 5min"),
             ("only between a and b:\n    pass", "only between needs two times and a zone",
              'Write it as: only between time"02:00" and time"04:00" UTC:'),
             ("alert when x:\n    pass", "alert when needs a condition, a time and a block",
              "Write it as: alert when r.loss > 5pct for 3min per d as a:"),
             ("alert when x for 1s as a.b:\n    pass", "as needs one plain name",
              "Write it as: alert when r.loss > 5pct for 3min as a:")]
    for body, message, hint in cases:
        f = parse(in_main(body))
        found = [(e.message, e.hint) for e in f.errors]
        assert found == ([(message, hint)] if message else []), body
        assert not [n for n in walk(f.body) if isinstance(n, Statement)], body
    # as today: parallel with no number after where is not the word parallel, so the condition is
    # "c parallel", and Python refuses it later
    assert parts("for d in xs where c parallel:\n    pass")["where"] == "c parallel"


def test_the_mistakes_of_on() -> None:
    def one(header: str) -> tuple[str, str]:
        e = parse(E + "class P:\n    " + header + "\n        pass\n").errors
        return (e[0].message, e[0].hint) if e else ("", "")

    assert one("on bogus from d:") == ("on bogus is not known", "Bogolang listens to: on syslog, on trap, on netflow.")
    assert one("on syslog d:")[0] == "on needs what to listen to, from whom, and a block"
    assert one("on netflow from d matching 'x':") == ("on netflow takes no matching",
                                                      "Test the flow with an if in the block.")
    assert one("on trap from d as e.f:") == ("as needs one plain name", "Write it as: on syslog from devices as e:")


def test_a_mistake_is_placed_on_its_line_and_the_reading_goes_on() -> None:
    f = parse(in_main("wait until x\nwait until y\nx = 1"))
    assert [(e.line, e.col) for e in f.errors] == [(5, 8), (6, 8)]


# ------------------------------------------------------------------ the change block

CHANGE = ("change on d revert_after 5min:\n    apply:\n        interface {port}\n         shutdown\n"
          "    rollback:\n        no shutdown {{x}}\n    verify:\n        \"up\" in show(\"x\")  # c\n")


def test_a_change_with_its_sections() -> None:
    f = parse(in_main(CHANGE))
    s = next(n for n in walk(f.body) if isinstance(n, Statement))
    assert s.kind == "change" and {k: text(f, v) for k, v in s.parts.items()} == {"on": "d", "revert_after": "5min"}
    assert [(x.name, len(x.lines)) for x in s.body if isinstance(x, Section)] == [("apply", 2), ("rollback", 1),
                                                                                 ("verify", 1)]
    assert f.errors == []


def test_a_device_line_is_cut_into_tokens() -> None:
    f = parse(in_main(CHANGE))
    lines = [n for n in walk(f.body) if isinstance(n, DeviceLine)]
    first = lines[0]
    assert [(t.kind, t.text) for t in f.tokens[first.first:first.last + 1]] == \
        [("device", "interface "), ("op", "{"), ("name", "port"), ("op", "}")]
    assert isinstance(first.pieces[1], Span) and text(f, first.pieces[1]) == "port"
    assert f.tokens[first.pieces[1].first].col == 27  # its true place in the line
    third = lines[2]
    assert [t.text for t in f.tokens[third.first:third.last + 1]] == ["no shutdown {{x}}"]  # {{ kept raw


def test_a_literal_in_braces_is_read_and_its_mistake_given() -> None:
    body = "change on d:\n    apply:\n        ip address {192.0.2.1} {5xyz}\n    rollback:\n        no ip\n" \
           "    verify:\n        True"
    f = parse(in_main(body))
    assert [t.kind for t in f.tokens if t.text == "192.0.2.1"] == ["literal"]
    assert [(e.message, e.line, e.col) for e in f.errors] == [('"xyz" is not a known unit', 7, 40)]


def test_the_mistakes_of_a_change() -> None:
    def mistakes(body: str) -> list[tuple[str, int, str]]:
        return [(e.message, e.line - 5, e.level) for e in parse(in_main(body)).errors]

    assert mistakes("change on d:\n    apply:\n        x\n    verify:\n        True") == \
        [("this change has no rollback", 0, "error")]
    assert mistakes("change on d:\n    rollback:\n        x\n    verify:\n        True") == \
        [("this change has no apply lines", 0, "error")]
    assert mistakes("change on d:\n    rollback:\n        x\n    apply:\n        y") == \
        [("the sections of a change come in this order: apply, rollback, verify", 0, "error")]
    assert mistakes("change on d:\n    apply:\n        x\n    rollback:\n        y") == \
        [("this change has no verify", 0, "warning")]
    assert mistakes("change on d:\n    apply:\n        x\n    apply:\n        x\n    rollback:\n        y") == \
        [("apply: is written twice in this change block", 3, "error")]
    assert mistakes("change on d:\n    apply:\n        x {\n    rollback:\n        y") == \
        [("this change has no verify", 0, "warning"), ("a { in this line is not closed", 2, "error")]
    assert mistakes("change on d:\n    apply:\n            x\n        y\n    rollback:\n        y") == \
        [("this change has no verify", 0, "warning"),
         ("this line starts to the left of the first line of its section", 3, "error")]
    assert mistakes("change on d:\n    apply:\n        x\n    # note\n    rollback:\n        y\n    verify:\n"
                    "        True") == [("a change block holds only apply:, rollback: and verify:", 3, "error")]


def test_a_change_that_does_not_start_with_a_section() -> None:
    """Ruling 4: it is a change block, with the mistakes of what is not a section and of 8.8.2."""
    f = parse(in_main("change on d:\n    pass"))
    assert [n.kind for n in walk(f.body) if isinstance(n, Statement)] == ["change"]
    assert [(e.message, e.line) for e in f.errors] == [("this change has no rollback", 5),
                                                       ("a change block holds only apply:, rollback: and verify:", 6)]


def test_a_comment_and_a_deeper_rollback_inside_apply_are_device_text() -> None:
    f = parse(in_main("change on d:\n    apply:\n        x\n        # not a comment\n        rollback:\n"
                      "            y\n    verify:\n        True"))
    assert [e.message for e in f.errors] == ["this change has no rollback"]
    assert len([t for t in f.tokens if t.kind == "device"]) == 4


def test_a_section_header_may_carry_a_comment() -> None:
    f = parse(in_main("change on d:\n    apply:  # why\n        x\n    rollback:\n        y\n    verify:\n"
                      "        True"))
    assert f.errors == []


# ------------------------------------------------------------------ the rule block

def test_the_mistakes_of_a_rule() -> None:
    def mistakes(body: str) -> list[tuple[str, int]]:
        return [(e.message, e.line) for e in parse(E + 'class P:\n    rule "x" for d:\n' + body).errors]

    assert mistakes('        config.has("a")\n        # c\n        not config.has("b")\n') == []
    assert mistakes("        if x:\n            y\n") == [("this rule has no test", 3),
                                                         ("each line of a rule is one test, written on one line", 4),
                                                         ("each line of a rule is one test, written on one line", 5)]
    assert mistakes("x = 1\n")[0] == ("this rule has no test", 3)


def test_a_rule_header_over_lines_is_one_header() -> None:
    """13.2 lifted: the header of a rule is its whole logical line, in brackets or continued."""
    for head in ('    rule "x" for dev where (dev.up and\n            dev.fast):\n',
                 '    rule "x" for dev \\\n            where dev.up:\n'):
        f = parse(E + "class P:\n" + head + "        dev.ok\n")
        assert f.errors == [], head
        (rule,) = [n for n in walk(f.body) if isinstance(n, Statement)]
        assert rule.kind == "rule" and set(rule.parts) == {"name", "for", "where"} and rule.end_line == 5


def test_a_test_of_a_rule_over_lines_is_a_mistake_as_today() -> None:
    """8.9.1: each test on one line. The second line of a test continued in brackets is deeper."""
    f = parse(E + 'class P:\n    rule "x" for d:\n        (d.up and\n            d.fast)\n')
    assert [(e.message, e.line) for e in f.errors] == [("each line of a rule is one test, written on one line", 5)]


# ------------------------------------------------------------------ rule 4: what stands where (5.1, 5.2, 8.10)

def test_the_top_of_a_file() -> None:
    src = E + '"""doc"""\nimport os\nfrom a import b\nlazy import c\nclass A:\n    pass\nx = 1; y = 2\nif x:\n' \
              "    pass\nelse:\n    pass\n"
    assert errors(src) == [("code must be inside a class", 8), ("code must be inside a class", 8),
                           ("code must be inside a class", 9)]
    assert errors(src, shell=True) == []
    assert errors(E + "every 1min:\n    pass\n") == [("code must be inside a class", 2)]


def test_the_body_of_a_class() -> None:
    src = E + ('class A:\n    """doc"""\n    x: int = 1\n    a, b = 1, 2\n    f = lambda y=1: y\n    y: str\n'
               "    type T = int\n    pass\n    ...\n    def m(self) -> None: ...\n    class B: ...\n"
               "    x += 1\n    import os\n    print(x)\n    if x:\n        pass\n    lambda: 1\n")
    assert errors(src) == [("this line cannot stand in the body of a class", n) for n in (13, 14, 15, 16, 18)]


def test_the_place_of_on() -> None:
    top = E + "on syslog from d:\n    pass\n"
    assert errors(top) == [("an on block is written in a class, beside its methods", 2)]
    assert errors(top, shell=True) == []  # the shell allows it, as today
    inner = in_main("on syslog from d:\n    change on d:\n        apply:\n            x\n        rollback:\n"
                    "            y\n        verify:\n            True")
    assert errors(inner) == [("an on block is written in a class, beside its methods", 5),
                             ("a change cannot be inside an on block", 6)]


# ------------------------------------------------------------------ rule 6: the text comes back

def test_every_token_is_in_one_leaf_or_is_structure() -> None:
    from test_parser_proof import text_back

    for src in (in_main(CHANGE), in_main("wait until ok()"), E + "class A:\n    @d\n    def f(self): x; y  # c\n",
                "if x: y\nelse:\n    z"):
        assert text_back(src, parse(src, shell=True)) == [], src


def test_a_text_with_no_final_line_end() -> None:
    """A last line with no line end, a last line of spaces, an empty text: the tokens give the text
    back and the blocks end where the text ends."""
    from test_parser_proof import text_back

    for src in ("x = 1\nif x:\n    y = 2", "x = 1\n   ", "", in_main("retry 3:\n    y = 1").rstrip("\n")):
        f = parse(src, shell=True)
        assert [e for e in f.errors if e.level == "error"] == [] and text_back(src, f) == [], src
    f = parse("x = 1\nif x:\n    y = 2", shell=True)
    assert [type(n) for n in f.body] == [PyLine, PyBlock] and f.body[1].end_line == 3


# ------------------------------------------------------------------ part 5 (DESIGN.md 76.21)

def _where(source: str) -> list[tuple[int, int, str]]:
    return [(t.line, t.col, t.python) for t in parse(source, shell=True).tokens if t.text == "where"]


def test_where_after_a_value_in_a_comprehension_is_the_word() -> None:
    assert _where("[d for d in ds where d]") == [(1, 15, "if")]
    assert _where("[x async for x in xs where x]") == [(1, 21, "if")]  # DESIGN.md 76.21 B.2: async for
    assert _where("[x for x in xs where where]") == [(1, 15, "if"), (1, 21, "where")]  # DESIGN.md 76.21 B.2: then a name
    assert _where("[x for x in where]") == [(1, 12, "where")]
    assert _where("[where for where in xs]") == [(1, 1, "where"), (1, 11, "where")]
    assert _where("f(a where b)") == [(1, 4, "where")]  # no comprehension: left to Python (DESIGN.md 76.21 B.2)
    assert _where("for d in ds where d:\n    pass") == [(1, 12, "where")]  # the statement's own word


def test_parallel_in_a_comprehension_is_a_mistake_of_bogolang() -> None:
    f = parse("x = [d for d in ds parallel 2]", shell=True)
    [e] = [e for e in f.errors if e.level == "error"]
    assert (e.message, e.line, e.col, e.end_col, e.origin) == (
        "parallel cannot stand in a comprehension", 1, 19, 27, "comprehension")
    assert "list made before it" in e.hint
    assert errors(in_main("x = [d for d in ds if parallel]")) == []
    assert errors(in_main("x = [d for d in ds where parallel]")) == []  # the condition is the name parallel


def test_the_braces_of_an_f_string_are_read_and_can_be_turned_off() -> None:
    lits = [t.text for t in parse('x = f"{20Mbps} {n:5s}"').tokens if t.kind == "literal"]
    assert lits == ["20Mbps"]
    assert not [t for t in parse('x = f"{20Mbps}"', fstrings=False).tokens if t.kind == "literal"]
    f = parse(in_main("change on d:\n    apply:\n        x {f'{20Mbps}'}\n    rollback:\n        y"))
    assert [t.text for t in f.tokens if t.kind == "literal"] == ["20Mbps"]  # in a device line too


# ------------------------------------------------------------------ part 6 (DESIGN.md 76.23)

def warnings(source: str) -> list[tuple[str, int, int, int]]:
    return [(e.message, e.line, e.col, e.end_col) for e in parse(source).errors if e.level == "warning"
            and e.origin == "parallel"]


def test_a_the_else_of_a_parallel_loop_gets_a_warning_at_the_word() -> None:
    src = in_main("for d in ds parallel 2:\n    print(d)\nelse:\n    print(0)")
    assert warnings(src) == [("the else block of a parallel loop is not run", 7, 8, 12)]
    [e] = [e for e in parse(src).errors if e.origin == "parallel"]
    assert e.hint.endswith("In the next edition this is an error.")
    src = in_main("for d in ds where d > 1 parallel 2:\n    print(d)\nelse:\n    print(0)")
    assert len(warnings(src)) == 1
    for plain in ("for d in ds:\n    print(d)\nelse:\n    print(0)",
                  "for d in ds where d > 1:\n    print(d)\nelse:\n    print(0)",
                  "for d in ds parallel 2:\n    print(d)\nif x:\n    pass\nelse:\n    print(0)",
                  "while x:\n    pass\nelse:\n    print(0)"):
        assert warnings(in_main(plain)) == [], plain


def python(source: str) -> str:
    from bogolang.writer import write
    return write(parse(source, shell=True)).text


def test_b_a_minus_that_opens_a_part_of_a_header_is_a_sign() -> None:
    # each word of a header followed by an expression that may hold a quantity (reference 4.2.4)
    for source, written in [
        ("for d in ls where -3dB < d:\n    pass\n", 'Gain(-3, "dB") < d'),
        ("for d in ls where - 3dB < d:\n    pass\n", 'Gain(-3, "dB") < d'),
        ("wait until -3dB < x timeout 1s\n", 'lambda: (Gain(-3, "dB") < x)'),
        ("wait until x timeout -2s\n", 'Duration(-2, "s")'),
        ("wait until x timeout 2s every -1s\n", 'Duration(-1, "s"))'),
        ("retry 3 every -5s:\n    pass\n", '__bogo_retry__(3, Duration(-5, "s"))'),
        ("every -5s + 10s:\n    pass\n", '__bogo_every__(Duration(-5, "s") + Duration(10, "s"))'),
        ("watch -70dBm every 1s\n", 'lambda: (Power(-70, "dBm"))'),
        ("watch x every -1s\n", 'Duration(-1, "s")'),
        ("watch x every 1s for -5min\n", 'Duration(-5, "min")'),
        ("alert when -70dBm > rx for 1min:\n    pass\n", '(Power(-70, "dBm") > rx)'),
        ("alert when x for -1min:\n    pass\n", 'Duration(-1, "min")'),
        ("change on d revert_after -5min:\n    apply:\n        a\n    rollback:\n        b\n", 'Duration(-5, "min")'),
        ('rule "r" for d where -3dB < d.gain:\n    d.ok\n', 'lambda d: (Gain(-3, "dB") < d.gain)'),
        ("y = [x for x in xs where -3dB < x]\n", 'if Gain(-3, "dB") < x]'),
        ("y = [x for x in xs if 1 where -3dB < x]\n", 'if Gain(-3, "dB") < x]'),
    ]:
        assert written in python(source), (source, python(source))


def test_b_a_name_where_stays_a_name_and_a_minus_after_it_a_subtraction() -> None:
    assert python("x = where - 3dB\n") == 'x = where - Gain(3, "dB")\n'
    assert python("x = where -3dB\n") == 'x = where -Gain(3, "dB")\n'
    assert python("x = [y for y in where -3dB]\n") == 'x = [y for y in where -Gain(3, "dB")]\n'
    # a minus on the line before the quantity is never taken, also after a word
    assert 'if -\\\n Gain(3, "dB") < d' in python("for d in ls where -\\\n 3dB < d:\n    pass\n")


def test_b_the_sign_of_a_power_after_a_word_is_no_longer_refused() -> None:
    f = parse(in_main("for p in ps where -70dBm < p:\n    pass"))
    assert [t.python for t in f.tokens if t.kind == "literal"] == ['Power(-70, "dBm")']


def test_true_false_and_none_are_values_before_a_word_of_a_header() -> None:
    # DESIGN.md 76.24 ruling 2 (fault 4): 0.1.0 and part 5 took these for words of Python, not values
    assert "__bogo_wait__(lambda: (True), " in python("wait until True timeout 5s\n")
    assert "__bogo_wait__(lambda: (False or True), " in python("wait until False or True timeout 5s every 1s\n")
    assert "__bogo_parallel__(((n) for n in ns if True), 2)" in python("for n in ns where True parallel 2:\n    pass\n")
    assert "__bogo_alert__(__name__, 1, (None), " in python("alert when None for 1min per d:\n    pass\n")


def test_the_name_of_a_rule_is_a_text() -> None:
    [e] = [e for e in parse("class C:\n    rule nosuch for d:\n        d.ok\n").errors if e.origin == "header"]
    assert (e.message, e.line, e.col, e.end_col, e.origin) == ("the name of a rule is a text in quotes", 2, 9, 15, "header")
    assert e.hint == 'Write it as: rule "nosuch" for d:'


def test_c_a_mistake_of_a_header_stands_from_its_word_to_its_colon_or_its_last_token() -> None:
    f = parse("wait until ready() every 1s  # note\n", shell=True)
    [e] = f.errors
    assert (e.message, e.col, e.end_col, e.end_line) == ("wait until needs a timeout", 0, 27, 0)
    f = parse("only between 1 and\\\n 2:\n    pass\n", shell=True)
    [e] = f.errors
    assert (e.line, e.col, e.end_line, e.end_col) == (1, 0, 2, 3)  # over two lines: to the colon
    f = parse(in_main("change on d:\n    apply:\n        a"))
    [e] = [e for e in f.errors if e.level == "error"]
    assert (e.message, e.line, e.col, e.end_col) == ("this change has no rollback", 5, 8, 20)


def test_a_word_of_a_header_with_no_value_after_it_is_named() -> None:
    def errors(body: str) -> list[str]:
        return [e.message for e in parse(in_main(body)).errors if e.level == "error"]

    assert errors("watch 5 every 1s for\n") == ["watch needs a time after for"]
    assert errors("retry 3 every:\n    pass\n") == ["retry needs a time after every"]
    assert errors("wait until True timeout\n") == ["wait until needs a time after timeout"]
    assert errors("wait until True timeout 5s every\n") == ["wait until needs a time after every"]
    # the forms that were right before stay so
    assert errors("watch 5 every 1s for 5min:\n    pass\n") == ["watch is one line, with no block"]
    assert errors("wait until True\n") == ["wait until needs a timeout"]


def test_the_order_of_the_sections_also_when_a_device_line_ends_the_file() -> None:
    # a device line on the last line with no line end came after the closing tokens: the change
    # then had no rollback, and the line was taken for code at the top of the file
    body = "change on d:\n    apply:\n        vlan 3\n    verify:\n        True\n    rollback:\n        no vlan 3"
    f = parse(in_main(body).rstrip("\n"))
    assert [e.message for e in f.errors if e.level == "error"] == [
        "the sections of a change come in this order: apply, rollback, verify"]
    f = parse(in_main(body.replace("    verify:\n        True\n", "")).rstrip("\n"))
    assert [e.message for e in f.errors if e.level == "error"] == []


# ------------------------------------------------------------------ DESIGN.md 90.42 point 11

STOPS = "this rollback will stop at its first refused line"
INDENT = ("the lines after `{0}` stand at its level; if they belong to it, write them under it; if `{0}` is refused, "
          "this rollback stops there")


def change_warnings(apply: list[str], rollback: list[str]) -> list[tuple[str, int]]:
    body = "change on d:\n    apply:\n" + "".join(f"        {x}\n" for x in apply) + "    rollback:\n" + \
        "".join(f"        {x}\n" for x in rollback) + "    verify:\n        True"
    return [(e.message, e.line) for e in parse(in_main(body)).errors if e.level == "warning"]


def test_90_42_an_opener_with_its_sibling_after_it_is_warned() -> None:
    # the rollback only (90.42 correction A): line 9 is its first line, after one apply line
    assert change_warnings(["interface Gi1", "description a"], ["no vlan 30"]) == []
    assert change_warnings(["vlan 30"], ["interface Gi1", "description a"]) == [(INDENT.format("interface Gi1"), 9)]
    for fine in (["interface Gi1", " description a"], ["interface Gi1", "interface Gi2"],
                 ["interface Gi1", "no vlan 30"], ["interface Gi1", "default interface Gi2"], ["no vlan 30"]):
        assert change_warnings(["vlan 30"], fine) == [], fine


@pytest.mark.parametrize("line", ["vrf forwarding A", "vrf member A", "ip vrf forwarding A", "crypto map VPN",
                                  "vlan 30", "interface Gi2"])
def test_90_42_a_nested_line_warns_only_for_the_short_list(line: str) -> None:
    """Correction A: below another line, only `address-family` and `class` open a place."""
    assert change_warnings(["vlan 30"], ["interface Gi1", f" {line}", " ip address 192.0.2.1 255.255.255.0"]) == []
    assert change_warnings(["vlan 30"], ["router bgp 64500", " address-family ipv4", " neighbor 192.0.2.9 shutdown"]) \
        == [(INDENT.format("address-family ipv4"), 10)]


def test_90_42_an_indentation_that_cannot_be_read_is_warned_in_a_rollback() -> None:
    assert change_warnings(["vlan 30"], ["interface Gi1", "  description a", " shutdown"]) == \
        [(f"uneven indentation: {STOPS}", 11)]
    assert change_warnings(["vlan 30"], ["interface Gi1", "\tdescription a"]) == [(f"a tab in the indentation: {STOPS}", 10)]
    assert change_warnings(["interface Gi1", "  description a", " shutdown"], ["no vlan 30"]) == []  # apply: no
    assert change_warnings(["vlan 30"], ["a", "  b", "    c", "  d", "e"]) == []  # even dedents
