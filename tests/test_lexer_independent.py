"""Independent tests of the lexer of the parser (DESIGN.md 76.3 and 76.12).

Written from the contract and from the language reference (sections 2, 4, 8.8 and 13)
before the code of the lexer was read. The exact Python text of a literal is not
asserted: evaluating it must give the value built by hand.
"""

from __future__ import annotations

import io
import tokenize

import pytest

from bogolang import lexer, net, prelude, units

lex = lexer.lex

NS: dict[str, object] = {**vars(units), **vars(net), **vars(prelude)}


# Helpers ----------------------------------------------------------------------


def literals(src: str, **kw: object) -> list:
    return [t for t in lex(src, **kw).tokens if t.kind == "literal"]


def devices(src: str) -> list:
    return [t for t in lex(src).tokens if t.kind == "device"]


def value(tok) -> object:
    return eval(tok.python, dict(NS))


def place(tok) -> tuple:
    return (tok.text, tok.line, tok.col, tok.end_line, tok.end_col)


def spot(text: str, line: int, col: int) -> tuple:
    return (text, line, col, line, col + len(text))


def only(src: str, **kw: object):
    out = lex(src, **kw)
    assert out.errors == [], [e.message for e in out.errors]
    lits = [t for t in out.tokens if t.kind == "literal"]
    assert len(lits) == 1, [(t.kind, t.text) for t in out.tokens]
    return lits[0]


def py_tokens(src: str) -> list:
    return [
        (tokenize.tok_name[t.type].lower(), t.string, t.start[0], t.start[1], t.end[0], t.end[1])
        for t in tokenize.generate_tokens(io.StringIO(src).readline)
    ]


def lx_tokens(out) -> list:
    return [(t.kind, t.text, t.line, t.col, t.end_line, t.end_col) for t in out.tokens]


def one_error(src: str, text: str, line: int = 1):
    """One entry of errors, placed on the literal, and no literal token."""
    out = lex(src)
    assert [t for t in out.tokens if t.kind == "literal"] == []
    assert len(out.errors) == 1, [e.message for e in out.errors]
    e = out.errors[0]
    col = src.splitlines()[line - 1].index(text)
    assert (e.line, e.col, e.end_col) == (line, col, col + len(text))
    return e


# 1. Every form of 4.1, 4.2 and 4.3 ---------------------------------------------

ADDRESSES = [
    ("192.0.2.10", "IP", net.IP),
    ("0.0.0.0", "IP", net.IP),
    ("255.255.255.255", "IP", net.IP),
    ("203.0.113.9", "IP", net.IP),
    ("192.0.2.0/24", "Net", net.Net),
    ("198.51.100.0/24", "Net", net.Net),
    ("0.0.0.0/0", "Net", net.Net),
    ("192.0.2.1/32", "Net", net.Net),  # host part zero at /32
    ("192.0.2.128/25", "Net", net.Net),
    ("192.0.2.10/24", "IfAddr", net.IfAddr),
    ("192.0.2.129/25", "IfAddr", net.IfAddr),
    ("00:1a:2b:3c:4d:5e", "MAC", net.MAC),
    ("00:1A:2B:3C:4D:5E", "MAC", net.MAC),
]


@pytest.mark.parametrize("text,typ,cls", ADDRESSES)
def test_address_forms(text: str, typ: str, cls: type) -> None:
    t = only(f"x = {text}\n")
    assert place(t) == spot(text, 1, 4)
    assert t.type == typ
    v = value(t)
    assert type(v) is cls and v == cls(text)


UNIT_TABLE = {
    "Rate": ["bps", "kbps", "Mbps", "Gbps"],
    "Duration": ["ms", "s", "min", "h", "d"],
    "Distance": ["m", "km", "ft", "mi"],
    "Power": ["dBm", "dBW", "mW", "W"],
    "Gain": ["dB", "dBi"],
    "Frequency": ["Hz", "kHz", "MHz", "GHz"],
    "Wavelength": ["nm"],
    "Size": ["B", "kB", "MB", "GB", "KiB", "MiB", "GiB"],
    "Percent": ["pct"],
    "Traffic": ["erl"],
    "PacketRate": ["pps"],
}
UNITS = [(typ, u, n) for typ, us in UNIT_TABLE.items() for u in us for n in ("20", "2.5")]


@pytest.mark.parametrize("typ,unit,num", UNITS)
def test_every_unit(typ: str, unit: str, num: str) -> None:
    text = num + unit
    t = only(f"x = {text}\n")
    assert place(t) == spot(text, 1, 4)
    assert t.type == typ
    cls = getattr(units, typ)
    v = value(t)
    assert type(v) is cls and v == cls(float(num), unit)


PREFIXED = [
    ('ip"192.0.2.1"', "IP", net.IP, "192.0.2.1"),
    ("ip'192.0.2.1'", "IP", net.IP, "192.0.2.1"),
    ('ip"192.0.2.0/24"', "Net", net.Net, "192.0.2.0/24"),
    ('ip"2001:db8::1"', "IP", net.IP, "2001:db8::1"),
    ("ip'2001:db8::/32'", "Net", net.Net, "2001:db8::/32"),
    ('mac"001a.2b3c.4d5e"', "MAC", net.MAC, "001a.2b3c.4d5e"),
    ("mac'00-1A-2B-3C-4D-5E'", "MAC", net.MAC, "00-1A-2B-3C-4D-5E"),
    ('mac"00:1a:2b:3c:4d:5e"', "MAC", net.MAC, "00:1a:2b:3c:4d:5e"),
    ('intf"Gi1/0/24"', "Intf", net.Intf, "Gi1/0/24"),
    ("intf'Vlan10'", "Intf", net.Intf, "Vlan10"),
    ('vlan"10-20,30"', "VlanSet", net.VlanSet, "10-20,30"),
    ("vlan'100'", "VlanSet", net.VlanSet, "100"),
    ('time"02:00"', "ClockTime", units.ClockTime, "02:00"),
    ("time'23:59'", "ClockTime", units.ClockTime, "23:59"),
]


@pytest.mark.parametrize("text,typ,cls,inner", PREFIXED)
def test_prefixed_texts(text: str, typ: str, cls: type, inner: str) -> None:
    t = only(f"x = {text}\n")
    assert place(t) == spot(text, 1, 4)
    assert t.type == typ
    v = value(t)
    assert type(v) is cls and v == cls(inner)


@pytest.mark.parametrize("text", ["20mbps", "20MBPS", "5Kbps", "5ghz", "3DB", "20Mbpsx", "5mins", "20xyz"])
def test_unit_case_counts(text: str) -> None:
    one_error(f"x = {text}\n", text)


def test_unit_messages() -> None:
    assert '"mbps" is not a known unit' in one_error("x = 20mbps\n", "20mbps").message
    assert '"Mbs" is not a known unit' in one_error("x = 20Mbs\n", "20Mbs").message


@pytest.mark.parametrize("text", ["0W", "0mW", "0.0W"])
def test_quantity_not_allowed_4_2_5(text: str) -> None:
    one_error(f"x = {text}\n", text)


def test_negative_watts_is_an_error() -> None:
    # The sign belongs to the literal (4.2.4), so the value is -1 W, refused by 4.2.5.
    one_error("x = -1W\n", "-1W")


PREFIXED_WRONG = [
    ('ip"192.0.2.5/24"', "'192.0.2.5/24' is not a subnet: the host part is not zero"),
    ('mac"001a.2b3c.4d5"', "'001a.2b3c.4d5' is not a MAC address. It has 11 hex digits"),
    ('intf"1/0/1"', "'1/0/1' is not an interface name."),
    ('vlan"0-10"', "VLAN 0 in '0-10' is out of range."),
    ('vlan"20-10"', "the range 20-10 in '20-10' is reversed."),
    ('time"25:00"', "time must be HH:MM from 00:00 to 23:59, got '25:00'"),
    ('ip"2001:db8::1/64"', "2001:db8::1/64"),  # 13.8: refused as a subnet
]


@pytest.mark.parametrize("text,part", PREFIXED_WRONG)
def test_prefixed_wrong(text: str, part: str) -> None:
    assert part in one_error(f"x = {text}\n", text).message


@pytest.mark.parametrize(
    "src",
    [
        'x = ip "192.0.2.1"\n',  # a space between word and text
        'x = ip"192.0.2.1\\n"\n',  # a backslash in the text
        'x = ipr"192.0.2.1"\n',  # a word that is not one of the five
        'x = ipf"192.0.2.1"\n',
        'x = xip"192.0.2.1"\n',
        'x = IP"192.0.2.1"\n',
        'x = Mac"001a.2b3c.4d5e"\n',
    ],
)
def test_not_prefixed_text(src: str) -> None:
    assert literals(src) == []


# 2. The edges of 4.1.2 -------------------------------------------------------------


@pytest.mark.parametrize(
    "src",
    [
        "x = 1.2.3.4.5\n",
        "x = 192.0.2.1.5\n",
        "x = a192.0.2.1\n",
        "x = _192.0.2.1\n",
        "x = y.192.0.2.1\n",
        "x = y.192\n",
        "x = 192.0.2.1x\n",
        "x = 192.0.2.1_\n",
        "x = a20Mbps\n",
        "x = _20Mbps\n",
    ],
)
def test_not_an_address(src: str) -> None:
    assert literals(src) == []


@pytest.mark.parametrize(
    "src,text,typ",
    [
        ("x = 192.0.2.1.version\n", "192.0.2.1", "IP"),
        ("x=192.0.2.1\n", "192.0.2.1", "IP"),
        ("f(192.0.2.1)\n", "192.0.2.1", "IP"),
        ("d = {192.0.2.1: 1}\n", "192.0.2.1", "IP"),
        ("x = (192.0.2.0/24).size\n", "192.0.2.0/24", "Net"),
        ("x = 192.0.2.0 / 24\n", "192.0.2.0", "IP"),  # a space: a division
        ("x = [1s,250ms][0]\n", "1s", "Duration"),
    ],
)
def test_address_edges_that_end(src: str, text: str, typ: str) -> None:
    lits = literals(src)
    assert lits and lits[0].type == typ
    assert place(lits[0]) == spot(text, 1, src.index(text))


def test_two_literals_in_a_list() -> None:
    src = "x = [192.0.2.1,198.51.100.1]\n"
    a, b = literals(src)
    assert place(a) == spot("192.0.2.1", 1, 5)
    assert place(b) == spot("198.51.100.1", 1, 15)


# 3. 4.1.1 and 4.1.3: wrong addresses -------------------------------------------------


@pytest.mark.parametrize(
    "text,part",
    [
        ("192.0.2.256", "'192.0.2.256' is not a valid IP address"),
        ("192.0.2.01", "192.0.2.01"),
        ("192.0.2.0/33", "/33"),  # DESIGN.md 76.23 D.2: the message names the prefix length
    ],
)
def test_wrong_address_is_an_error(text: str, part: str) -> None:
    src = f"x = {text}\n"
    e = one_error(src, text)
    assert part in e.message
    # "its tokens stay as Python's" (76.12)
    assert lx_tokens(lex(src)) == py_tokens(src)


@pytest.mark.parametrize("text", ["1192.0.2.1", "192.0.2.1000"])
def test_a_number_of_four_digits_is_not_the_form(text: str) -> None:
    # DESIGN.md 76.23 D.2 replaces the ruling of 76.13: four digits is still not the form of an
    # address (4.1.1), so the lexer reads no literal, but it now says so itself on the whole text.
    out = lex(f"x = {text}\n")
    assert all(t.kind != "literal" for t in out.tokens)
    assert [(e.col, e.end_col) for e in out.errors] == [(4, 4 + len(text))]
    assert "four digits" in out.errors[0].message


# 4. Python's number forms (4.2.3) ------------------------------------------------------


@pytest.mark.parametrize(
    "src",
    [
        "x = 0x1F\n",
        "x = 0o17\n",
        "x = 0b101\n",
        "x = 2.5e3\n",
        "x = 3j\n",
        "x = 1_000\n",
        "x = 1if y else 2\n",
        "x = [1for y in z]\n",
        "x = 1or y\n",
        "x = 1and y\n",
        "x = 1in y\n",
        "x = 5 s\n",  # a space: not a quantity
    ],
)
def test_python_numbers_left_alone(src: str) -> None:
    out = lex(src)
    assert [t for t in out.tokens if t.kind == "literal"] == []
    assert out.errors == []


# 5. The sign rule (rule 3 of 76.12) ----------------------------------------------------

SIGN = [
    "x = -3dB",
    "x=-3dB",
    "f(-3dB)",
    "x = [-3dB]",
    "x = (1, -3dB)",
    "d = {'k': -3dB}",
    "x: Gain = -3dB",
    "x = a + -3dB",
    "x = a * -3dB",
    "x = a == -3dB",
    "x += -3dB",
    "f(a=-3dB)",
    "return -3dB",
    "-3dB",
    "x = a if b else -3dB",
    "x = a or -3dB",
    "x = not -3dB",
    "f = lambda: -3dB",
    "yield -3dB",
    "assert -3dB",
]


@pytest.mark.parametrize("src", SIGN)
def test_minus_is_a_sign(src: str) -> None:
    src += "\n"
    out = lex(src)
    lits = [t for t in out.tokens if t.kind == "literal"]
    assert len(lits) == 1
    t = lits[0]
    assert place(t) == spot("-3dB", 1, src.index("-3dB"))
    assert value(t) == units.Gain(-3, "dB")
    assert not [x for x in out.tokens if x.kind == "op" and x.text == "-"]


SUB = [
    "x = a -3dB",
    "x = a - 3dB",
    "x = a-3dB",
    "x = 1 -3dB",
    "x = 1.5 -3dB",
    "x = 's' -3dB",
    "x = f'x' -3dB",
    "x = 3dB -3dB",
    "x = (a) -3dB",
    "x = y[0] -3dB",
    "x = {a} -3dB",
    "x = None -3dB",
    "x = True -3dB",
    "x = False -3dB",
    "x = self.a -3dB",
]


@pytest.mark.parametrize("src", SUB)
def test_minus_is_a_subtraction(src: str) -> None:
    src += "\n"
    out = lex(src)
    t = [t for t in out.tokens if t.kind == "literal"][-1]
    col = src.rindex("3dB")
    assert place(t) == spot("3dB", 1, col)
    assert value(t) == units.Gain(3, "dB")
    i = out.tokens.index(t)
    assert (out.tokens[i - 1].kind, out.tokens[i - 1].text) == ("op", "-")


def test_sign_apart_by_spaces_is_held() -> None:
    # DESIGN.md 76.13, a ruling after the first run of this file: the sign may stand apart from the
    # number by spaces on the same line, as it is read today. A program that works keeps working.
    t = only("x = - 3dB\n")
    assert place(t) == spot("- 3dB", 1, 4)
    assert eval(t.python, {**vars(units)}) == units.Gain(-3, "dB")


@pytest.mark.parametrize(
    "src,text,val",
    [
        ("x = -18.5dBm\n", "-18.5dBm", units.Power(-18.5, "dBm")),
        ("x = -5pct\n", "-5pct", units.Percent(-5, "pct")),
        ("x = -1.5s\n", "-1.5s", units.Duration(-1.5, "s")),
    ],
)
def test_sign_on_other_kinds(src: str, text: str, val: object) -> None:
    t = only(src)
    assert place(t) == spot(text, 1, 4)
    assert value(t) == val


def test_sign_not_held_by_an_address() -> None:
    # 4.2.4 speaks of a quantity only.
    t = only("x = -192.0.2.1\n")
    assert place(t) == spot("192.0.2.1", 1, 5)


@pytest.mark.parametrize(
    "src,sign",
    [
        ("b = (a\n     -3dB)\n", False),  # 13.7 lifted
        ("b = (a,\n     -3dB)\n", True),
        ("b = (\n     -3dB)\n", True),
        ("b = [a  # note\n     -3dB]\n", False),
        ("b = [a,  # note\n     -3dB]\n", True),
        ("b = f(a,\n\n     -3dB)\n", True),
        ("b = (a\n  # only a comment\n     -3dB)\n", False),
        ("b = a\n-3dB\n", True),  # a new logical line
        ("b = a \\\n    -3dB\n", False),  # continued: the same logical line
    ],
)
def test_minus_that_opens_a_line(src: str, sign: bool) -> None:
    t = only(src)
    last = src.rstrip("\n").count("\n") + 1
    if sign:
        assert (t.text, t.line) == ("-3dB", last)
        assert value(t) == units.Gain(-3, "dB")
    else:
        assert (t.text, t.line) == ("3dB", last)
        assert value(t) == units.Gain(3, "dB")


# 6 and 7. Texts and comments ------------------------------------------------------------


@pytest.mark.parametrize(
    "src",
    [
        's = "192.0.2.1"\n',
        "s = '20Mbps'\n",
        "s = '192.0.2.256 20mbps'\n",
        "x = 1  # 192.0.2.0/24 and 20Mbps and 192.0.2.256\n",
        "# -3dB 00:1a:2b:3c:4d:5e\n",
        's = b"00:1a:2b:3c:4d:5e"\n',
        "s = r'-3dB'\n",
        's = """\n192.0.2.256\n20mbps ip"192.0.2.1"\n"""\n',
        "s = 'ip\"192.0.2.1\"'\n",
    ],
)
def test_nothing_in_texts_and_comments(src: str) -> None:
    out = lex(src)
    assert [t for t in out.tokens if t.kind == "literal"] == []
    assert out.errors == []


def test_places_after_a_text_of_several_lines() -> None:
    src = 's = """a\n192.0.2.1 \u00e9\n"""\nx = 20Mbps\n'
    t = only(src)
    assert place(t) == spot("20Mbps", 4, 4)


def test_comment_token_is_kept() -> None:
    out = lex("x = 1  # 20Mbps\n")
    c = [t for t in out.tokens if t.kind == "comment"]
    assert [t.text for t in c] == ["# 20Mbps"]


# 8. f-strings and template strings -----------------------------------------------------


@pytest.mark.parametrize(
    "src",
    [
        'x = f"{20Mbps}"\n',
        'x = f"{192.0.2.256}"\n',
        "x = f'{-3dB} {192.0.2.1}'\n",
        'x = t"{20Mbps}"\n',
        'x = f"{(00:1a:2b:3c:4d:5e)}"\n',
    ],
)
def test_fstrings_false_reads_nothing(src: str) -> None:
    out = lex(src)
    assert [t for t in out.tokens if t.kind == "literal"] == []
    assert out.errors == []


@pytest.mark.parametrize(
    "src,text,typ",
    [
        ('x = f"{20Mbps}"\n', "20Mbps", "Rate"),
        ('x = f"a {192.0.2.1} b"\n', "192.0.2.1", "IP"),
        ('x = f"{20Mbps:>10}"\n', "20Mbps", "Rate"),
        ('x = f"{-3dB}"\n', "-3dB", "Gain"),
        ('x = f"{x - 3dB}"\n', "3dB", "Gain"),
        ('x = t"{20Mbps}"\n', "20Mbps", "Rate"),
        ('x = f"{(00:1a:2b:3c:4d:5e)}"\n', "00:1a:2b:3c:4d:5e", "MAC"),
        ('x = f"{[00:1a:2b:3c:4d:5e][0]}"\n', "00:1a:2b:3c:4d:5e", "MAC"),
        ("x = f\"{d['k']} {20Mbps}\"\n", "20Mbps", "Rate"),
        ('x = f"{d["k"]} {20Mbps}"\n', "20Mbps", "Rate"),  # a quote in the braces (76.9 fault 3)
        ("x = f\"{f'{20Mbps}'}\"\n", "20Mbps", "Rate"),
    ],
)
def test_fstrings_true_reads_the_braces(src: str, text: str, typ: str) -> None:
    t = only(src, fstrings=True)
    assert t.type == typ
    assert place(t) == spot(text, 1, src.index(text))


@pytest.mark.parametrize(
    "src",
    [
        'x = f"{x:10.2f}"\n',
        'x = f"{a:>{w}}"\n',
        'x = f"{x:192.0.2.1}"\n',  # an address form in the format part
        'x = f"{x!r:>10}"\n',
        'x = f"20Mbps {x} 192.0.2.256"\n',  # the text part of an f-string
        'x = f"{00:1a:2b:3c:4d:5e}"\n',  # bare MAC: its colons are the format part
    ],
)
def test_fstrings_true_never_the_format_part(src: str) -> None:
    out = lex(src, fstrings=True)
    assert [t for t in out.tokens if t.kind == "literal" and t.type == "MAC"] == []
    if "00:1a" not in src:
        assert [t for t in out.tokens if t.kind == "literal"] == []
        assert out.errors == []


def test_fstrings_true_wrong_literal_is_an_error() -> None:
    src = 'x = f"{192.0.2.256}"\n'
    out = lex(src, fstrings=True)
    assert len(out.errors) == 1
    e = out.errors[0]
    assert (e.line, e.col, e.end_col) == (1, 7, 18)


# 9. Device text (rule 5) -----------------------------------------------------------------

BLOCK = [
    "class Main:",  # 1
    "    @staticmethod",  # 2
    "    def main(args: list[str]) -> None:",  # 3
    "        if args:",  # 4
    "            change on sw revert_after 5min:",  # 5
    "                apply:",  # 6
    "                    interface Gi1/0/1",  # 7
    '                     description "unclosed (',  # 8
    "",  # 9
    "                    banner motd ! ? $ '",  # 10
    "                    ip address 192.0.2.1 255.255.255.0",  # 11
    "                    description # not a comment 192.0.2.256",  # 12
    "                    bandwidth {20Mbps}",  # 13
    "                rollback:",  # 14
    "                    interface Gi1/0/1",  # 15
    "                     no description [",  # 16
    "                verify:",  # 17
    "                    20Mbps > 10Mbps",  # 18
    "        y = 5s",  # 19
]


def test_change_block_in_a_method() -> None:
    src = "\n".join(BLOCK) + "\n"
    out = lex(src)
    assert out.errors == []
    devs = [(t.text, t.line, t.col, t.end_line, t.end_col) for t in out.tokens if t.kind == "device"]
    assert devs == [
        spot("interface Gi1/0/1", 7, 20),
        spot('description "unclosed (', 8, 21),
        spot("banner motd ! ? $ '", 10, 20),
        spot("ip address 192.0.2.1 255.255.255.0", 11, 20),
        spot("description # not a comment 192.0.2.256", 12, 20),
        spot("bandwidth {20Mbps}", 13, 20),
        spot("interface Gi1/0/1", 15, 20),
        spot("no description [", 16, 21),
    ]
    lits = [(place(t), t.type) for t in out.tokens if t.kind == "literal"]
    assert lits == [
        (spot("5min", 5, 38), "Duration"),
        (spot("20Mbps", 18, 20), "Rate"),
        (spot("10Mbps", 18, 29), "Rate"),
        (spot("5s", 19, 12), "Duration"),
    ]
    for t in out.tokens:
        if t.kind == "device":
            assert t.type == "" and t.end_line == t.line
    line19 = [(t.kind, t.text) for t in out.tokens if t.line == 19 and t.kind in ("name", "op", "literal")]
    assert line19 == [("name", "y"), ("op", "="), ("literal", "5s")]
    # the verify line is Python: its operator is a token
    assert ("op", ">") in [(t.kind, t.text) for t in out.tokens if t.line == 18]


@pytest.mark.parametrize("end", ["", "\n", "\n\n", "\n   \n"])
def test_section_that_ends_the_file(end: str) -> None:
    src = "change on sw:\n    apply:\n        hostname a\n    rollback:\n        hostname b (" + end
    out = lex(src)
    assert out.errors == []
    assert [place(t) for t in out.tokens if t.kind == "device"] == [
        spot("hostname a", 3, 8),
        spot("hostname b (", 5, 8),
    ]


def test_blank_lines_inside_a_section() -> None:
    src = (
        "change on sw:\n"
        "    apply:\n"
        "        hostname a\n"
        "\n"
        "        \n"
        "  \n"
        "        hostname b '\n"
        "    rollback:\n"
        "        hostname c\n"
        "x = 20Mbps\n"
    )
    out = lex(src)
    assert out.errors == []
    assert [(t.text, t.line) for t in out.tokens if t.kind == "device"] == [
        ("hostname a", 3),
        ("hostname b '", 7),
        ("hostname c", 9),
    ]
    assert [place(t) for t in out.tokens if t.kind == "literal"] == [spot("20Mbps", 10, 4)]


def test_two_change_blocks() -> None:
    src = (
        "change on a:\n"  # 1
        "    apply:\n"  # 2
        '        description "one\n'  # 3
        "    rollback:\n"  # 4
        "        no description\n"  # 5
        "x = 1s\n"  # 6
        "change on b:\n"  # 7
        "    apply:\n"  # 8
        "        description (two\n"  # 9
        "    rollback:\n"  # 10
        "        no description\n"  # 11
        "    verify:\n"  # 12
        "        x == 1s\n"  # 13
        "y = 2s\n"  # 14
    )
    out = lex(src)
    assert out.errors == []
    assert [(t.text, t.line, t.col) for t in out.tokens if t.kind == "device"] == [
        ('description "one', 3, 8),
        ("no description", 5, 8),
        ("description (two", 9, 8),
        ("no description", 11, 8),
    ]
    assert [(t.text, t.line, t.col) for t in out.tokens if t.kind == "literal"] == [
        ("1s", 6, 4),
        ("1s", 13, 13),
        ("2s", 14, 4),
    ]


def test_device_lines_with_backslash_and_triple_quote() -> None:
    src = (
        "change on sw:\n"
        "    apply:\n"
        "        description a\\\n"
        '        banner """\n'
        "    rollback:\n"
        "        no banner\n"
        "    verify:\n"
        "        x == 1\n"
        "y = 20Mbps\n"
    )
    out = lex(src)
    assert out.errors == []
    assert [(t.text, t.line) for t in out.tokens if t.kind == "device"] == [
        ("description a\\", 3),
        ('banner """', 4),
        ("no banner", 6),
    ]
    assert [place(t) for t in out.tokens if t.kind == "literal"] == [spot("20Mbps", 9, 4)]


def test_section_ends_at_a_line_not_deeper() -> None:
    src = "change on sw:\n    apply:\n        hostname a\n    x = 20Mbps\n"
    out = lex(src)
    assert [(t.text, t.line) for t in out.tokens if t.kind == "device"] == [("hostname a", 3)]
    assert [place(t) for t in out.tokens if t.kind == "literal"] == [spot("20Mbps", 4, 8)]


def test_change_header_inside_a_text_opens_nothing() -> None:
    src = 's = """\nchange on sw:\n    apply:\n        description "x\n"""\nx = 20Mbps\n'
    out = lex(src)
    assert out.errors == []
    assert [t for t in out.tokens if t.kind == "device"] == []
    assert [t.kind for t in out.tokens if t.line == 1][:3] == ["name", "op", "string"]
    assert [place(t) for t in out.tokens if t.kind == "literal"] == [spot("20Mbps", 6, 4)]


def test_change_header_inside_brackets_opens_nothing() -> None:
    src = "x = f(\nchange on sw:\n    apply:\n        bw = 20Mbps\n)\n"
    out = lex(src)
    assert [t for t in out.tokens if t.kind == "device"] == []
    assert [place(t) for t in out.tokens if t.kind == "literal"] == [spot("20Mbps", 4, 13)]


@pytest.mark.parametrize(
    "src",
    [
        "apply = 3\nchange = 1\nprint(change, apply)\n",
        "change(on)\napply(x)\n",
        "x = change.on\n",
    ],
)
def test_statement_words_as_plain_names(src: str) -> None:
    out = lex(src)
    assert out.errors == []
    assert lx_tokens(out) == py_tokens(src)


def test_apply_outside_a_change_block_is_not_a_section() -> None:
    src = "change:\n    apply:\n        x = 20Mbps\n"
    out = lex(src)
    assert [t for t in out.tokens if t.kind == "device"] == []
    assert [place(t) for t in out.tokens if t.kind == "literal"] == [spot("20Mbps", 3, 12)]


# 10. Rule 6: the tokenizer stops --------------------------------------------------------

# "o" and "x" are not hex digits, so 0o and 0x are never a pair of a MAC (see below).
PAIRS = ["0b", "0B", "0e", "0E", "1e", "9e", "0f", "ff", "00", "a0", "1a", "de"]
MACS = [(p, i) for p in PAIRS for i in range(6)]


@pytest.mark.parametrize("pair,where", MACS)
def test_mac_pairs_in_every_place(pair: str, where: int) -> None:
    parts = ["11"] * 6
    parts[where] = pair
    mac = ":".join(parts)
    src = f"m = {mac}\ny = 20Mbps\n"
    out = lex(src)
    assert out.errors == []
    lits = [t for t in out.tokens if t.kind == "literal"]
    assert [place(t) for t in lits] == [spot(mac, 1, 4), spot("20Mbps", 2, 4)]
    assert lits[0].type == "MAC"
    assert value(lits[0]) == net.MAC(mac)


def test_set_aside_mac_keeps_places_on_its_line() -> None:
    src = "m = 0b:11:22:33:44:55; y = 20Mbps\n"
    out = lex(src)
    assert out.errors == []
    lits = [t for t in out.tokens if t.kind == "literal"]
    assert [place(t) for t in lits] == [spot("0b:11:22:33:44:55", 1, 4), spot("20Mbps", 1, 27)]


@pytest.mark.parametrize(
    "src",
    ["m = 0x:11:22:33:44:55\n", "m = 11:0x:22:33:44:55\n", "m = 0o:11:22:33:44:55\n", "m = 11:22:0O:33:44:55\n"],
)
def test_0x_is_not_a_hex_pair(src: str) -> None:
    out = lex(src)  # no exception
    assert [t for t in out.tokens if t.kind == "literal" and t.type == "MAC"] == []


@pytest.mark.parametrize(
    "src,line,before",
    [
        ("x = 1\ns = 'abc", 2, ["x", "=", "1"]),
        ('x = 1\ns = """abc\n\n', 2, ["x", "=", "1"]),
        ("x = 1\ny = (1,\n", 2, ["x", "=", "1"]),
    ],
)
def test_tokenizer_stops_elsewhere(src: str, line: int, before: list[str]) -> None:
    out = lex(src)
    assert len(out.errors) == 1
    e = out.errors[0]
    assert e.line == line
    assert "never closed" in e.message  # DESIGN.md 76.23 D.1: Bogolang's own words
    assert [t.text for t in out.tokens][:3] == before


def test_tokens_before_the_stop_keep_their_literal() -> None:
    out = lex("x = 20Mbps\ns = 'abc")
    assert len(out.errors) == 1
    assert [place(t) for t in out.tokens if t.kind == "literal"] == [spot("20Mbps", 1, 4)]


# 11. The places ---------------------------------------------------------------------------


@pytest.mark.parametrize("ch", ["\u00e9", "\u4e2d\u6587", "\U0001d11e"])
def test_columns_in_characters(ch: str) -> None:
    src = f's = "{ch}"; x = 192.0.2.1\n'
    t = only(src)
    assert place(t) == spot("192.0.2.1", 1, src.index("192"))


def test_error_column_in_characters() -> None:
    src = 's = "\u00e9\u00e9"; x = 192.0.2.256\n'
    e = one_error(src, "192.0.2.256")
    assert e.col == 14


def test_tab_and_crlf() -> None:
    assert place(only("x =\t20Mbps\n")) == spot("20Mbps", 1, 4)
    assert place(only("x = 1\r\ny = 20Mbps\r\n")) == spot("20Mbps", 2, 4)


def test_line_and_col_arguments_move_places() -> None:
    out = lex("20Mbps", line=7, col=12)
    lits = [t for t in out.tokens if t.kind == "literal"]
    assert [place(t) for t in lits] == [spot("20Mbps", 7, 12)]
    out = lex("x + 20Mbps", line=3, col=5)
    names = [t for t in out.tokens if t.kind == "name"]
    assert (names[0].line, names[0].col, names[0].end_col) == (3, 5, 6)
    assert place([t for t in out.tokens if t.kind == "literal"][0]) == spot("20Mbps", 3, 9)
    out = lex("192.0.2.256", line=4, col=10)
    assert [(e.line, e.col, e.end_col) for e in out.errors] == [(4, 10, 21)]
    out = lex("a\nb = 20Mbps\n", line=7, col=12)
    assert [t.line for t in out.tokens if t.kind == "literal"] == [8]


# 12. Python as it is ---------------------------------------------------------------------

PYTHON = [
    "class A:\n    def f(self, x: int) -> list[int]:\n        return [i * 2 for i in range(x) if i % 2]\n",
    "y = x[1:2]\nz = x[::3]\nw = x[a:b, 1:-1]\n",
    "d = {1: 2, 'a': [3, 4], **e}\n",
    "f = lambda a, b=1: a - b\n",
    "match p:\n    case {'k': 1, **rest}:\n        pass\n    case [1, 2, *_]:\n        pass\n    case _:\n        pass\n",
    "x = 1.5 - 2e-3 + 0x1F - 0o17 + 0b101 + 3j + 1_000\n",
    "x = -1\ny = a - 1\nz = -a\n",
    'v = "1.2.3.4"\n',
    "@staticmethod\ndef f() -> None: ...\n",
    "s = f'{x:10.2f} {y!r:>{w}}'\n",
    "t = 1, 2\nu = a.b.c(1)[2]\n",
    "async def g():\n    await h()\n",
    "x = 10 if a else 20\nimport os.path as p\n",
    "w = (a := 5)\nv = y @ z\n",
    "if x:\n    pass\nelif y:  # c\n    pass\n",
]


@pytest.mark.parametrize("fstrings", [False, True])
@pytest.mark.parametrize("src", PYTHON)
def test_python_as_it_is(src: str, fstrings: bool) -> None:
    out = lex(src, fstrings=fstrings)
    assert out.errors == []
    assert lx_tokens(out) == py_tokens(src)
    for t in out.tokens:
        assert t.type == "" and t.python == t.text
