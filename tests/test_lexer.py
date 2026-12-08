"""The lexer of Bogolang (DESIGN.md 76.12): the forms of section 4 of the reference, the 256 hex
pairs in the six places of a MAC, and each of the seven rules.

The Python text of a literal is compared with what today's reader writes for it.
"""

from __future__ import annotations

import io
import tokenize
from pathlib import Path

import pytest

import oracle_reader as reader
from bogolang import units
from bogolang.lexer import Token, lex


def lits(text: str, fstrings: bool = False) -> list[Token]:
    return [t for t in lex(text, fstrings).tokens if t.kind == "literal"]


def one(text: str) -> Token:
    found = lits(text)
    assert len(found) == 1, (text, found)
    return found[0]


def by_reader(form: str) -> str:
    """The Python text today's reader writes for x = FORM."""
    out = reader._rewrite(Path("t.bogo"), f"x = {form}\n")[0]
    return out[len("x = "):-1]


def errors(text: str) -> list[tuple[str, int, int, int]]:
    return [(e.message, e.line, e.col, e.end_col) for e in lex(text).errors]


# ------------------------------------------------------------------ the forms (P1)

FORMS = [
    ("192.0.2.10", "IP"), ("192.0.2.0/24", "Net"), ("192.0.2.10/24", "IfAddr"), ("0.0.0.0/0", "Net"),
    ("00:1a:2b:3c:4d:5e", "MAC"), ("AA:BB:CC:DD:EE:FF", "MAC"),
    ("20Mbps", "Rate"), ("1.5s", "Duration"), ("-18.5dBm", "Power"), ("250ms", "Duration"),
    ('ip"2001:db8::/32"', "Net"), ('ip"2001:db8::1"', "IP"), ("ip'192.0.2.1'", "IP"), ('ip"192.0.2.0/24"', "Net"),
    ('mac"001a.2b3c.4d5e"', "MAC"), ('intf"Gi1/0/24"', "Intf"), ('vlan"10,20-30"', "VlanSet"),
    ('time"08:30"', "ClockTime"),
]


@pytest.mark.parametrize("form,kind", FORMS)
def test_every_form_of_section_4(form: str, kind: str) -> None:
    t = one(f"x = {form}\n")
    assert (t.text, t.type, t.line, t.col, t.end_col) == (form, kind, 1, 4, 4 + len(form))
    assert t.python == by_reader(form)


def test_every_unit() -> None:
    for unit, cls in units.UNITS.items():
        for number in ("5", "2.5"):
            t = one(f"x = {number}{unit}\n")
            assert (t.type, t.python) == (cls.__name__, by_reader(f"{number}{unit}")), unit
    assert len(units.UNITS) >= 34


def test_the_example_of_4_4() -> None:
    text = ('core: IP = 192.0.2.1\nlan: Net = 192.0.2.0/24\ngw: IfAddr = 192.0.2.1/24\nlink: Rate = 20Mbps\n'
            'low: Power = -18.5dBm\nv6: Net = ip"2001:db8::/32"\nprint(core in lan, gw.net == lan, link, low, '
            'v6.version, [1s, 250ms])\n')
    assert [t.python for t in lits(text)] == ['IP("192.0.2.1")', 'Net("192.0.2.0/24")', 'IfAddr("192.0.2.1/24")',
                                              'Rate(20, "Mbps")', 'Power(-18.5, "dBm")', 'Net("2001:db8::/32")',
                                              'Duration(1, "s")', 'Duration(250, "ms")']
    assert lex(text).errors == []


@pytest.mark.parametrize("form", ["1.2.3.4.5", "x.192.0.2.1", "0x1F", "0o17",
                                  "0b101", "2.5e3", "3j", "1_000", "a20Mbps", "20Mbps_x"])
def test_not_a_literal(form: str) -> None:
    assert lits(f"y = {form}\n") == [] and lex(f"y = {form}\n").errors == []


@pytest.mark.parametrize("form,message", [
    ("1192.0.2.1", '"1192.0.2.1" looks like an address, but a number of it has four digits'),
    ("192.0.2.1000", '"192.0.2.1000" looks like an address, but a number of it has four digits'),
    ("192.0.2.0001/24", '"192.0.2.0001/24" looks like an address, but a number of it has four digits'),
    ("192.0.2.0/33", "the prefix length /33 is out of range"),
    ("192.0.2.1/99", "the prefix length /99 is out of range"),
    ("00:11:22:33:44", '"00:11:22:33:44" looks like a MAC address, but a MAC is six pairs of two hex digits'),
    ("00:11:22:33:44:55:66", '"00:11:22:33:44:55:66" looks like a MAC address, but a MAC is six pairs of two hex digits'),
    ("0:11:22:33:44:55", '"0:11:22:33:44:55" looks like a MAC address, but a MAC is six pairs of two hex digits'),
    ("aa:bb:cc:dd", '"aa:bb:cc:dd" looks like a MAC address, but a MAC is six pairs of two hex digits'),
    ("0b:1a:2b:3c:4d:5e:6f", '"0b:1a:2b:3c:4d:5e:6f" looks like a MAC address, but a MAC is six pairs of two hex digits'),
])
def test_d2_a_look_of_a_literal_is_one_mistake_on_the_whole_text(form: str, message: str) -> None:
    # DESIGN.md 76.23 D.2: one mistake with words of its own, on the whole text, and no literal in it
    assert errors(f"y = {form} + 1\n") == [(message, 1, 4, 4 + len(form))]
    assert lits(f"y = {form}\n") == []


@pytest.mark.parametrize("text", [
    "y = x[1:2:3]\n", "y = x[a:b:c]\n", "d = {a:b}\n", "d = {1:2, 3:4}\n", "def f(a:b, c:d) -> e: ...\n",
    "a:b = 1\n", "y = x[1:2][3:4]\n", "y = (a:=1)\n", "y = lambda a:b\n", 'y = f"{x:02x}:{y:02x}:{z:02x}:{w:02x}"\n',
    'y = time"12:30"\n', "y = 1.2.3\n", "y = 1.2\n", "y = 192.0.2.1\n", "y = 192.0.2.0/32\n",
    "y = 00:11:22:33:44:55\n", "y = x[0:1:2], {0:1}\n",
])
def test_d2_what_has_not_the_look_is_not_caught(text: str) -> None:
    assert not [e for e in lex(text, fstrings=True).errors if "looks like" in e.message or "prefix length" in e.message]


def test_wrong_literals_have_the_message_of_the_reader_at_the_literal() -> None:
    for form in ("192.0.2.256", "0W", "5xyz", "5Kbps", 'ip"192.0.2.999"', 'time"25:00"',
                 'vlan"5000"', "-0W"):
        got = errors(f"x = {form}\n")
        assert len(got) == 1 and got[0][1:] == (1, 4, 4 + len(form)), (form, got)
        with pytest.raises(Exception) as e:
            reader.source_of(Path("t.bogo"), f"edition 2027\nx = {form}\n")
        assert got[0][0] in str(e.value), form
        assert lits(f"x = {form}\n") == []  # its tokens stay as Python's
    assert errors("x = 5Kbps\n")[0][0] == '"Kbps" is not a known unit'


def test_python_words_after_a_number_are_left_to_python() -> None:
    assert lits("x = 1if y else 2\n") == [] and lex("x = 1if y else 2\n").errors == []
    assert lits("x = [1for i in y]\n") == []


# ------------------------------------------------------------------ the pairs (P1)

def test_every_hex_pair_in_every_place_of_a_mac() -> None:
    bad = []
    for n in range(256):
        pair = f"{n:02x}"
        for place in range(6):
            for p in (pair, pair.upper()):
                mac = ":".join(p if k == place else "11" for k in range(6))
                found = lex(f"m = {mac}\n")
                got = [(t.text, t.type, t.python) for t in found.tokens if t.kind == "literal"]
                if got != [(mac, "MAC", f'MAC("{mac}")')] or found.errors:
                    bad.append((mac, got, found.errors))
    assert not bad, bad[:20]


# ------------------------------------------------------------------ rule 1: the tokens of Python

def test_rule_1_python_text_gives_the_tokenizer_tokens() -> None:
    text = 'def f(a: int) -> int:\n    """Doc."""\n    return a + 0x1F  # note\n\nx = [f(1),\n     2]\n'
    want = [(tokenize.tok_name[t.type].lower(), t.string, *t.start, *t.end)
            for t in tokenize.generate_tokens(io.StringIO(text).readline)]
    got = [(t.kind, t.text, t.line, t.col, t.end_line, t.end_col) for t in lex(text).tokens]
    assert got == want
    assert all(t.type == "" and t.python == t.text for t in lex(text).tokens)


def test_rule_1_a_literal_stands_in_place_of_its_tokens() -> None:
    kinds = [(t.kind, t.text) for t in lex("x = 192.0.2.0/24 + 1\n").tokens]
    assert kinds == [("name", "x"), ("op", "="), ("literal", "192.0.2.0/24"), ("op", "+"), ("number", "1"),
                     ("newline", "\n"), ("endmarker", "")]


def test_rule_1_a_dot_after_a_literal_is_a_token_of_its_own() -> None:
    # the tokenizer reads 24. and 55. as numbers
    for text, lit in (("print(192.0.2.0/24.prefix)\n", "192.0.2.0/24"), ("m = 00:11:22:33:44:55.oui\n", "00:11:22:33:44:55")):
        toks = [(t.kind, t.text) for t in lex(text).tokens]
        at = toks.index(("literal", lit))
        assert toks[at + 1:at + 3] == [("op", "."), ("name", text.split(".")[-1].rstrip(")\n"))]
        dot = lex(text).tokens[at + 1]
        assert dot.end_col - dot.col == 1


# ------------------------------------------------------------------ rule 2: tokens that touch

def test_rule_2_a_literal_is_made_of_tokens_that_touch() -> None:
    assert [t.python for t in lits("x = 192.0.2.0 /24\n")] == ['IP("192.0.2.0")']
    assert lits("x = 20 Mbps\n") == []
    assert lits('x = ip "192.0.2.1"\n') == []


def test_rule_2_the_edges_of_a_literal() -> None:
    assert lits("x = a.192.0.2.1\n") == []
    assert lits("x = 00:11:22:33:44:55:66\n") == []  # seven pairs: no MAC
    assert [t.python for t in lits("x = 192.0.2.1.real\n")] == ['IP("192.0.2.1")']
    assert lits('x = xip"192.0.2.1"\n') == [] and lits('x = IP"192.0.2.1"\n') == []
    assert lits('x = ip"a\\b"\n') == []  # a text with a backslash is not a prefixed text


# ------------------------------------------------------------------ rule 3: the sign

@pytest.mark.parametrize("text,signed", [
    ("x = -3dB\n", True), ("f(-3dB)\n", True), ("x = [1, -3dB]\n", True), ("return -3dB\n", True),
    ("x = a if b else -3dB\n", True), ("x = not -3dB\n", True), ("x = 2 * -3dB\n", True),
    ("x = (a,\n  # c\n  -3dB)\n", True),
    ("x = a - 3dB\n", False), ("x = a -3dB\n", False), ("x = 5 -3dB\n", False), ("x = f(a) -3dB\n", False),
    ("x = l[0] -3dB\n", False), ('x = "a" -3dB\n', False), ("x = 20Mbps -3dB\n", False),
    ("x = None -3dB\n", False), ("x = True -3dB\n", False), ("x = ... -3dB\n", False),
    ("x = (a\n  -3dB)\n", False),  # 13.7 lifted: the token before is a value
])
def test_rule_3_the_sign(text: str, signed: bool) -> None:
    t = lits(text)[-1]
    assert (t.text.startswith("-"), t.python) == (signed, 'Gain(-3, "dB")' if signed else 'Gain(3, "dB")')


def test_rule_3_a_sign_may_stand_apart_by_spaces_on_the_same_line() -> None:
    # as the reader does: a program that works keeps working (designer's ruling on 76.12)
    t = one("x = - 3dB\n")
    assert (t.text, t.col, t.python) == ("- 3dB", 4, 'Gain(-3, "dB")') == (t.text, 4, by_reader("- 3dB"))
    t = one("x = (-\n 3dB)\n")  # a minus on the line before is never taken
    assert (t.text, t.line, t.python) == ("3dB", 2, 'Gain(3, "dB")')


def test_rule_3_a_mistake_is_shown_from_the_sign_not_from_a_minus_of_a_subtraction() -> None:
    # DESIGN.md 76.23 C.5: after a subtraction the place is the quantity; 0.1.0 showed it from the minus (6)
    assert errors("x = a - 5xyz\n") == [('"xyz" is not a known unit', 1, 8, 12)]
    assert errors("x = -0W\n")[0][2:] == (4, 7)


# ------------------------------------------------------------------ rule 4: texts, comments, f-strings

def test_rule_4_nothing_is_joined_in_a_text_or_a_comment() -> None:
    assert lits('x = "192.0.2.1 20Mbps"  # 192.0.2.0/24\ny = """\n00:11:22:33:44:55\n"""\n') == []


def test_rule_4_f_strings_and_template_strings() -> None:
    text = 'x = f"{20Mbps} and {192.0.2.1:>20} {y:20Mbps}"\nt = t"{1s}"\n'
    assert lits(text) == []
    assert [t.python for t in lits(text, fstrings=True)] == ['Rate(20, "Mbps")', 'IP("192.0.2.1")', 'Duration(1, "s")']
    # a brace in the format part opens an expression again; the text of the format part is never read
    assert [t.python for t in lits('f"{x:{20Mbps}}"\n', fstrings=True)] == ['Rate(20, "Mbps")']
    # a MAC holds colons: in the braces the first one opens the format part (76.8)
    assert lits('f"{00:11:22:33:44:55}"\n', fstrings=True) == []
    assert [t.text for t in lits('f"{(00:11:22:33:44:55)}"\n', fstrings=True)] == ["00:11:22:33:44:55"]


def test_rule_4_the_braces_in_every_form_part_5() -> None:
    """DESIGN.md 76.21 A: three quotes, raw, a sign, a prefixed text, the doubled braces, the = form."""
    text = 'a = f"""{{x}}\n{-3dB} {{"""\nb = rf"{1.5s}\\n"\nc = f"{intf"Gi1/0/1"}"\nd = f"{x - 3dB=}"\n'
    got = [(t.line, t.col, t.python) for t in lits(text, fstrings=True)]
    assert got == [(2, 1, 'Gain(-3, "dB")'), (3, 8, 'Duration(1.5, "s")'), (4, 7, 'Intf("Gi1/0/1")'),
                   (5, 11, 'Gain(3, "dB")')]


def test_rule_4_an_f_string_with_a_quote_in_its_braces_is_one_f_string() -> None:
    assert lits("x = f'{d[\"a\"]} 192.0.2.1'\n") == []


# ------------------------------------------------------------------ rule 5: device text

CHANGE = (
    "change on d revert_after 5min:\n"
    "    apply:\n"
    "        interface \"Gi1 (192.0.2.1\n"
    "\n"
    "          description {name}  \n"
    "    rollback:  # how to undo it\n"
    "        no interface 'x\n"
    "    verify:\n"
    "        show(\"x\") != 1s\n"
    "y = 1\n"
)


def test_rule_5_device_lines_are_one_token_each() -> None:
    found = lex(CHANGE)
    assert found.errors == []
    dev = [(t.text, t.line, t.col, t.end_col, t.python) for t in found.tokens if t.kind == "device"]
    assert dev == [('interface "Gi1 (192.0.2.1', 3, 8, 33, 'interface "Gi1 (192.0.2.1'),
                   ("description {name}  ", 5, 10, 30, "description {name}  "),
                   ("no interface 'x", 7, 8, 23, "no interface 'x")]
    assert [t.python for t in found.tokens if t.kind == "literal"] == ['Duration(5, "min")', 'Duration(1, "s")']
    assert [t.line for t in found.tokens if t.kind == "nl"] == [4]  # the blank line among them stays
    assert ("name", "y", 10) in [(t.kind, t.text, t.line) for t in found.tokens]


def test_rule_5_change_and_apply_open_nothing_inside_a_text_or_a_bracket() -> None:
    text = 'x = """\nchange on d:\n    apply:\n        a = (\n"""\nf(change, on, d,\n  apply,\n  1s)\n'
    found = lex(text)
    assert [t for t in found.tokens if t.kind == "device"] == [] and found.errors == []
    assert [t.python for t in found.tokens if t.kind == "literal"] == ['Duration(1, "s")']


def test_rule_5_apply_outside_a_change_block_is_python() -> None:
    text = "if x:\n    apply:\n        a = 1s\n"
    assert [t.kind for t in lex(text).tokens if t.kind == "device"] == []


def test_rule_5_the_section_ends_at_the_first_line_not_deeper() -> None:
    text = "change on d:\n    apply:\n        a\n\n        b\n    verify:\n        x == 2s\n"
    found = lex(text)
    assert [t.text for t in found.tokens if t.kind == "device"] == ["a", "b"]
    assert [t.python for t in found.tokens if t.kind == "literal"] == ['Duration(2, "s")']


# ------------------------------------------------------------------ rule 6: when the tokenizer stops

def test_rule_6_a_literal_where_the_tokenizer_stops_is_set_aside() -> None:
    for mac in ("0b:11:22:33:44:55", "11:22:33:44:55:0b", "11:0b:22:33:44:55"):
        found = lex(f"m = {mac} + 1\nn = 2\n")
        assert found.errors == [], mac
        assert [(t.kind, t.text, t.col) for t in found.tokens][:5] == [
            ("name", "m", 0), ("op", "=", 2), ("literal", mac, 4), ("op", "+", 22), ("number", "1", 24)]
    found = lex("x = 01.2.3.4\n")  # set aside or not, a wrong value is one entry
    assert len(found.errors) == 1 and "01.2.3.4" in found.errors[0].message


def test_rule_6_elsewhere_one_entry_and_the_tokens_read_so_far() -> None:
    found = lex("a = 20Mbps\nb = (1,\n")
    assert [(e.message, e.line, e.col, e.end_col) for e in found.errors] == [("this ( is never closed", 2, 4, 5)]
    assert [t.python for t in found.tokens if t.kind == "literal"] == ['Rate(20, "Mbps")']
    found = lex("x = 'abc\n")
    assert [(e.message, e.col, e.end_col) for e in found.errors] == [("this text is never closed", 4, 5)]
    found = lex("if x:\n    a\n  b\n")
    assert [(e.message, e.line, e.col, e.end_col) for e in found.errors] == [
        ("this line is indented as no line above it", 3, 0, 2)]


@pytest.mark.parametrize("text,want", [
    ('x = "abc\n', ("this text is never closed", 1, 4, 5)),
    ('x = f"abc\n', ("this text is never closed", 1, 5, 6)),
    ('x = 1\ns = """abc\ny = 2\n', ("this text is never closed", 2, 4, 7)),
    ("x = (1, [2,\ny = 3\n", ("this [ is never closed", 1, 8, 9)),
    ("x = {1: (2\n", ("this ( is never closed", 1, 8, 9)),
    ("x = 1)\n", ("this ) closes no bracket", 1, 5, 6)),
    ("x = (1,\n  2]\n", ("this ] does not close the ( it meets", 2, 3, 4)),
    ("if x:\n        a = 1\n    b = 2\n", ("this line is indented as no line above it", 3, 0, 4)),
    ("x = 0o8\n", ("this number cannot be read", 1, 4, 7)),
    ("x = 0b102\n", ("this number cannot be read", 1, 4, 9)),
    ("x = 1__0\n", ("this number cannot be read", 1, 4, 8)),
])
def test_d1_a_stop_of_the_tokenizer_in_bogolang_words_at_its_place(text: str, want: tuple[str, int, int, int]) -> None:
    [e] = lex(text).errors
    assert (e.message, e.line, e.col, e.end_col) == want and e.origin == "syntax" and e.hint


def test_d1_the_hints_name_the_opening_bracket_and_keep_the_words_of_python() -> None:
    [e] = lex("x = (1,\n  2]\n").errors
    assert e.hint == "The ( opens at line 1, column 5. Close it with ) first."
    [e] = lex("x = 0o8\n").errors
    assert e.hint.startswith("Python says: invalid digit '8' in octal literal.\n")
    [e] = lex("x = [1\n").errors
    assert e.hint.startswith("Close it with ].")


# ------------------------------------------------------------------ the places

def test_line_and_col_move_the_places_of_a_piece() -> None:
    found = lex("{1s} + 192.0.2.300\nx", line=7, col=12)
    t = [t for t in found.tokens if t.kind == "literal"][0]
    assert (t.line, t.col, t.end_line, t.end_col) == (7, 13, 7, 15)
    assert [(e.line, e.col, e.end_col) for e in found.errors] == [(7, 19, 30)]
    assert [(t.line, t.col) for t in found.tokens if t.text == "x"] == [(8, 0)]  # col moves the first line only


def test_columns_are_characters() -> None:
    t = one('x = "\u00e9\u00e9" + 20Mbps\n')
    assert (t.col, t.end_col) == (11, 17)


def test_a_wrong_unit_has_the_hint_of_the_reader() -> None:
    found = [(e.message, e.hint) for e in lex("x = 5Kbps\ny = 5zz\n").errors]
    assert found[0] == ('"Kbps" is not a known unit', "Did you mean 5kbps?")
    assert found[1][1].startswith("Known units: ") or found[1][1].startswith("Did you mean")


def test_the_hint_of_a_text_never_closed_fits_its_quotes() -> None:
    [one] = lex('x = "abc\n').errors
    assert (one.message, one.hint) == ("this text is never closed", "End it with the quote it starts with, on the same line.")
    [three] = lex('x = """abc\ny\n').errors
    assert (three.message, three.hint) == (
        "this text is never closed",
        "End it with the same three quotes it starts with. A text of three quotes may run over several lines.")
