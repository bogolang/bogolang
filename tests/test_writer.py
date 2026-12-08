"""The writer of Bogolang, part 3 of the parser (DESIGN.md 76.16): each rule of the text and of the map.

The written text is compared with today's reader on every program we have by
tests/test_writer_proof.py; here each case is shown on its own.
"""

from __future__ import annotations

import ast

from bogolang.parser import parse
from bogolang.writer import Place, Written, write

E = "edition 2027\n"
M = "class P:\n    @staticmethod\n    def main(args: list[str]) -> None:\n"


def w(src: str) -> Written:
    return write(parse(src))


def line(src: str, n: int) -> str:
    return w(src).text.split("\n")[n - 1]


def main(*body: str) -> str:
    return E + M + "".join("        " + s + "\n" for s in body)


# ------------------------------------------------------------------ the rules of the text

def test_rule_1_the_lines_of_the_source_one_for_one() -> None:
    src = main("retry 3 every 5s:", "    x = 1", "change on d:", "    apply:", "        a {b}", "    rollback:",
               "        c", "    verify:", "        d")
    assert w(src).text.count("\n") == src.count("\n")


def test_rule_2_python_is_copied_sign_for_sign() -> None:
    src = "x = (1 +\n     2)  \t# c  \ny = 3 \\\n    + 4\r\n\tif x:\r\n\t\tpass\n"
    assert w(src).text == src.replace("\r\n", "\n")


def test_rule_3_a_literal_is_its_constructor() -> None:
    assert line(main("x = 192.0.2.0/24 + 20Mbps"), 5) == '        x = Net("192.0.2.0/24") + Rate(20, "Mbps")'
    assert line(main("x = -3dB"), 5) == '        x = Gain(-3, "dB")'
    assert line(main('x = intf"Gi0/1"'), 5) == '        x = Intf("Gi0/1")'


def test_rule_4_the_edition_line_is_empty() -> None:
    assert w("# head\nedition 2027  # note\nimport os\n").text == "# head\n\nimport os\n"


def test_rule_5_the_helper_forms_of_today() -> None:
    forms = {
        "for d in xs where d.up parallel 4:":
            "for d in __bogo_parallel__(((d) for d in xs if d.up), 4):",
        "for d in xs where d.up:": "for d in ((d) for d in xs if d.up):",
        "for d in xs parallel 4:": "for d in __bogo_parallel__(xs, 4):",
        "wait until ok() timeout 2min": '__bogo_wait__(lambda: (ok()), Duration(2, "min"))',
        "wait until ok() timeout 2min every 5s": '__bogo_wait__(lambda: (ok()), Duration(2, "min"), Duration(5, "s"))',
        "retry 3 every 5s:": 'for __bogo_try__ in __bogo_retry__(3, Duration(5, "s")):',
        "retry 3:": "for __bogo_try__ in __bogo_retry__(3):",
        "every 5min:": 'for __bogo_tick__ in __bogo_every__(Duration(5, "min")):',
        'only between time"02:00" and time"04:00" UTC:':
            'if __bogo_window__(ClockTime("02:00"), ClockTime("04:00"), "UTC"):',
        "watch x every 1s for 5min": '__bogo_watch__(lambda: (x), Duration(1, "s"), Duration(5, "min"), "x")',
        "alert when r > 5 for 3min per d as a:":
            'if (a := __bogo_alert__(__name__, 5, (r > 5), Duration(3, "min"), d)) is not None:',
        "alert when r > 5 for 3min:": 'if __bogo_alert__(__name__, 5, (r > 5), Duration(3, "min"), None) is not None:',
    }
    for head, want in forms.items():
        assert line(main(head, "    pass"), 5) == "        " + want, head


def test_rule_5_on_rule_and_change() -> None:
    src = E + 'class P:\n    on syslog from devs matching "UP" as e:\n        pass\n'
    assert line(src, 3) == ('    def __bogo_on_3__(e: SyslogEvent, __bogo_r__: bool = __bogo_on_syslog__(locals(), '
                            '"__bogo_on_3__", None, devs, "UP", None)) -> None:  # type: ignore[misc]')
    src = E + 'class P:\n    rule "x" for d where d.up:\n        d.ok  # c\n        # note\n'
    assert w(src).text.split("\n")[2:5] == [
        '    for d, config, show in __bogo_rule__("x", lambda d: (d.up)):',
        '        __bogo_expect__((d.ok), "d.ok")', "        # note"]  # today drops the comment of a test


def test_rule_5_a_header_comment_gets_two_spaces() -> None:
    assert line(main("every 5min:    # tick", "    pass"), 5) == \
        '        for __bogo_tick__ in __bogo_every__(Duration(5, "min")):  # tick'


def test_rule_5_a_header_over_lines_keeps_its_lines() -> None:
    src = main("for n in [1, 2] where (n >", "        0) parallel 2:", "    print(n)")
    got = w(src).text
    assert got.split("\n")[4:6] == ["        for n in __bogo_parallel__(((n) for n in [1, 2] if (n >",
                                     "                0)), 2):"]
    ast.parse(got)
    src = E + 'class P:\n    rule "x" for dev \\\n            where dev.up:\n        dev.ok\n'
    got = w(src).text
    assert got.count("\n") == src.count("\n") and "__bogo_expect__((dev.ok)" in got.split("\n")[4]
    ast.parse(got)
    src = E + 'class P:\n    rule "x" for dev where (dev.up and\n            dev.fast):\n        dev.ok\n'
    assert w(src).text.split("\n")[2:4] == ['    for dev, config, show in __bogo_rule__("x", lambda dev: ((dev.up and',
                                            "            dev.fast))):"]


def test_rule_6_the_lines_of_a_change() -> None:
    src = main("change on d revert_after 5min:", "    apply:", '        interface {intf"Gi0/1"}',
               "          ip x {{y}} 192.0.2.1", "    rollback:", "        no x", "    verify:",
               "        x == 1  # c", "        # done")
    assert w(src).text.split("\n")[4:13] == [
        '        with __bogo_change__(d, Duration(5, "min")) as __bogo_c__:',
        '            __bogo_c__.section("apply")',
        '            __bogo_c__.line("interface ", (Intf("Gi0/1")))',
        '            __bogo_c__.line("  ip x {y} 192.0.2.1")',
        '            __bogo_c__.section("rollback")',
        '            __bogo_c__.line("no x")',
        '            __bogo_c__.section("verify")',
        '            __bogo_c__.check(lambda show: (x == 1), "x == 1")',
        "            # done"]


def test_rule_7_the_doubled_braces_of_an_f_string() -> None:
    src = 'x = f"a{{b}}{c}d"\n'
    assert w(src).text == src


def test_rule_8_a_file_with_mistakes_is_written() -> None:
    src = main("x = 192.0.2.1 + 5Kbps", "wait until ok()")
    got = w(src).text.split("\n")
    assert got[4] == '        x = IP("192.0.2.1") + 5Kbps' and got[5] == "        wait until ok()"


def test_rule_9_the_allowed_differences_give_their_text() -> None:
    # a change header inside a text is left alone; a minus after None is a sign
    src = main('t = """', 'change on d:', '    apply:', '"""', "x = (None", "     -3dB)")
    got = w(src).text.split("\n")
    assert got[5:8] == ["        change on d:", "            apply:", '        """'] and got[9] == '             -Gain(3, "dB"))'


# ------------------------------------------------------------------ the rules of the map

def test_map_1_a_copied_sign_and_the_end_of_its_token() -> None:
    m = w("value = other + 1\n")
    assert m.place(1, 9) == Place(1, 9, 1, 13)
    assert m.place(1, 2) == Place(1, 2, 1, 5)  # the l of value
    assert m.place(1, 5) == Place(1, 5, 1, 6)  # a space copied: itself


def test_map_2_a_literal_gives_the_whole_literal() -> None:
    m = w("x = 20Mbps + y\n")
    for col in range(4, 4 + len('Rate(20, "Mbps")')):
        assert m.place(1, col) == Place(1, 4, 1, 10)
    assert m.place(1, 4 + len('Rate(20, "Mbps")') + 3) == Place(1, 13, 1, 14)  # y moved back


def test_map_3_a_header_gives_the_word_to_the_colon() -> None:
    src = main("retry 3 every 5s:", "    pass")
    m = w(src)
    assert m.place(5, 8) == Place(5, 8, 5, 25)  # for of the form
    col = line(src, 5).index("3")
    assert m.place(5, col) == Place(5, 14, 5, 15)  # the number is copied
    m = w(main("wait until ok() timeout 2min"))
    assert m.place(5, 8) == Place(5, 8, 5, 36)  # no colon: to the last token


def test_map_4_a_device_line_gives_its_piece() -> None:
    src = main("change on d:", "    apply:", "        interface {p}", "    rollback:", "        no x", "    verify:",
               "        x")
    m, out = w(src), line(src, 7)
    assert m.place(7, out.index('"interface')) == Place(7, 16, 7, 26)
    assert m.place(7, out.index("(p)")) == Place(7, 27, 7, 28)  # the brackets: the expression
    assert m.place(7, out.index("p)")) == Place(7, 27, 7, 28)
    assert m.place(7, 12) == Place(7, 16, 7, 29)  # __bogo_c__: the whole device line


def test_map_5_a_space_copied_gives_itself_a_space_put_in_the_token_before() -> None:
    m = w("x  =  1\n")
    assert m.place(1, 2) == Place(1, 2, 1, 3)
    src = main("every 5min:    # tick", "    pass")
    m, out = w(src), line(src, 5)
    at = out.index("  # tick")
    assert m.place(5, at) == Place(5, 18, 5, 19)  # the colon
    assert m.place(5, at + 2) == Place(5, 23, 5, 29)  # the comment, copied


def test_map_6_every_line_and_column() -> None:
    src = main("x = 1")
    m = w(src)
    assert m.place(5, 500) == Place(5, 13, 5, 13)
    assert m.place(6, 0) == Place(6, 0, 6, 0)  # the empty line after the last line end
    assert m.place(1, 0) == Place(1, 12, 1, 12)  # the edition line, written empty
    assert m.place(99, 0).line == 6 and m.place(-1, -1).line == 1
    src = main("for n in [1, 2] where (n >", "        0) parallel 2:", "    print(n)")
    m = w(src)
    for n in (5, 6):
        for col in range(len(line(src, n)) + 1):
            assert m.place(n, col).line in (5, 6)


def test_a_text_with_no_final_line_end() -> None:
    """The map answers for the lines that exist (rule 6 of the map), also when the last line has no
    line end, is only spaces, or the text is empty. The end-of-file token stands past them."""
    for src in ("x = 1\nif x:\n    y = 2", "x = 1\n   ", "", main("retry 3:", "    y = 20Mbps").rstrip("\n")):
        m = w(src)
        if "20Mbps" not in src:
            assert m.text == src, src
        assert len(m.text.split("\n")) == len(src.split("\n"))
        for n, s in enumerate(m.text.split("\n"), 1):
            for col in range(len(s) + 2):
                assert m.place(n, col).line == n, (src, n, col)


# ------------------------------------------------------------------ part 5 (DESIGN.md 76.21)

def test_a_literal_in_the_braces_of_an_f_string_is_written_as_its_constructor() -> None:
    assert w('x = f"{20Mbps}"').text == 'x = f"{Rate(20, "Mbps")}"'
    assert w("x = f'up {5min + 30s}'").text == "x = f'up {Duration(5, \"min\") + Duration(30, \"s\")}'"
    assert w('x = t"{192.0.2.1}"').text == 'x = t"{IP("192.0.2.1")}"'
    assert w('x = rf"{1.5s}\\n"').text == 'x = rf"{Duration(1.5, "s")}\\n"'
    assert w('x = f"""a {{\n{20Mbps} }} {5s}"""').text == 'x = f"""a {{\n{Rate(20, "Mbps")} }} {Duration(5, "s")}"""'


def test_the_doubled_braces_and_the_format_part_are_copied() -> None:
    for src in ('x = f"{{20Mbps}} {n:5s} {{"', 'x = f"{n:%H:%M} 20Mbps"', 'x = f"{00:1a:2b:3c:4d:5e}"'):
        assert w(src).text == src
    assert w('x = f"{{{20Mbps}}}"').text == 'x = f"{{{Rate(20, "Mbps")}}}"'
    assert w('x = f"{n:>{20Mbps}}"').text == 'x = f"{n:>{Rate(20, "Mbps")}}"'  # a brace in the format part
    assert w('x = f"{(00:1a:2b:3c:4d:5e)}"').text == 'x = f"{(MAC("00:1a:2b:3c:4d:5e"))}"'
    assert w('x = f"{20Mbps=}"').text == 'x = f"{Rate(20, "Mbps")=}"'


def test_the_braces_off_read_nothing_inside() -> None:
    src = 'x = f"{20Mbps}"'
    assert write(parse(src, fstrings=False)).text == src


def test_the_map_of_a_literal_in_the_braces() -> None:
    m = w('x = f"a {20Mbps} b"')
    for col in range(9, 9 + len('Rate(20, "Mbps")')):
        assert m.place(1, col) == Place(1, 9, 1, 15)
    assert m.place(1, 9 + len('Rate(20, "Mbps")')) == Place(1, 15, 1, 16)  # the closing brace
    assert ast.parse(m.text)


def test_where_in_a_comprehension_is_written_if_and_maps_to_the_word() -> None:
    m = w("x = [d for d in ds where d > 1]")
    assert m.text == "x = [d for d in ds if d > 1]"
    assert m.place(1, 19) == m.place(1, 20) == Place(1, 19, 1, 24)
    assert m.place(1, 22) == Place(1, 25, 1, 26)  # the d after it
    forms = {
        "{d for d in ds where d}": "{d for d in ds if d}",
        "{d: 1 for d in ds where d}": "{d: 1 for d in ds if d}",
        "sum(d for d in ds where d)": "sum(d for d in ds if d)",
        "[(a, b) for a in xs where a for b in ys where b if a]": "[(a, b) for a in xs if a for b in ys if b if a]",
        "[d for d in ds\n where d]": "[d for d in ds\n if d]",
        "[r for r in rs where r > 10Mbps]": '[r for r in rs if r > Rate(10, "Mbps")]',
        'f"{[d for d in ds where d]}"': 'f"{[d for d in ds if d]}"',
        "[x async for x in xs where x]": "[x async for x in xs if x]",
        "[x for x in xs where where]": "[x for x in xs if where]",  # the second is a name (ruling 11)
        "[x for x in (ys) where x]": "[x for x in (ys) if x]",
        "[x for x in f'' where x]": "[x for x in f'' if x]",
    }
    for src, want in forms.items():
        assert w("x = " + src).text == "x = " + want, src


def test_where_as_a_plain_name_stays() -> None:
    for src in ("[x for x in where]", "[where for where in xs]", "[x for x in xs if where]", "where = 3",
                "f(where)", "d[where]", "f(a where b)", "[where]", "[x for x in xs if x in where]"):
        assert w(src).text == src, src


def test_bogo_fmt_keeps_the_literals_in_braces_and_the_word_where() -> None:
    from pathlib import Path

    from bogolang import fmt

    src = main("x = f'{20Mbps}  {5min+30s}'", "y = [ d for d in [1,2]   where d>1 if d<3 ]",
               "z = {k: 1 for k in [1] where k}", "s = sum(n for n in [1] where n)",
               "t = [(a, b) for a in [1] where a for b in [2] where b]")
    assert fmt.tidy(Path("p.bogo"), src) == main(
        'x = f"{20Mbps}  {5min+30s}"', "y = [d for d in [1, 2] where d > 1 if d < 3]",
        "z = {k: 1 for k in [1] where k}", "s = sum(n for n in [1] where n)",
        "t = [(a, b) for a in [1] where a for b in [2] where b]")


def test_where_in_the_header_of_a_statement() -> None:
    src = main("for d in [x for x in xs where x] where d > 1 parallel 2:", "    print(d)")
    assert line(src, 5) == ("        for d in __bogo_parallel__(((d) for d in [x for x in xs if x] if d > 1), 2):")
