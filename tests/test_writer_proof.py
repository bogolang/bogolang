"""The proofs of part 3 of the parser (DESIGN.md 76.16, P3): the writer and its map.

1. Python as it is. Every .py file of the engine's library (not site-packages), of bogolang and of
   tests is written back sign for sign (the line end of Windows made plain), and the map gives
   every token start its own line and column. A file Python's own ast.parse refuses is left out.
The judge is the oracle: tests/oracle_reader.py, the front as it was just before the parser (0.1.0
with the corrections of DESIGN.md 74). Below, "the oracle" is that reader.

2. The same text. On every program of the conformance set, the examples, the checked blocks of the
   pages, and the .bogo files of the folder named by BOGO_EXTRA_PROGRAMS when it is set, that
   the oracle's source_of reads with no mistake: the written text is the oracle's, sign for sign. A
   line that differs is one of the allowed differences (76.13, 76.15, 76.21 and 76.23), named in
   ALLOWED with the text it now gives, or a mismatch.
3. The same places. On those programs, on every line the oracle did not rewrite as a whole (not in
   its Source.coarse) and is not in ALLOWED: for each column of the written line, place is on
   that line and its col is the one the oracle's source_col gives.
4. The written text is Python when the oracle's is: ast.parse is tried on both.
5. The proofs can fail: one rule forced wrong gives mismatches in 2 and in 3.

The programs of BOGO_EXTRA_PROGRAMS are a developer's own: only their names and the line numbers
of a mismatch are shown, never their text.
"""

from __future__ import annotations

import ast
import os
import time
import tokenize
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import oracle_reader as reader
from bogolang import writer
from bogolang.diag import BogoError, text_of
from bogolang.parser import parse
from bogolang.writer import write
from test_docs import blocks
from test_parser_proof import stdlib_files

REPO = Path(__file__).resolve().parent.parent
_P = Path("program.bogo")

A08 = "conformance/02_source/a08_change_in_text.bogo"
L47 = "conformance/04_literals/l47_capital_prefix.bogo"
L61 = "conformance/04_literals/l61_sign_line_start_in_brackets.bogo"
L62 = "conformance/04_literals/l62_minus_after_none.bogo"
F66 = "conformance/08_statements/f66_header_two_lines.bogo"
F69 = "conformance/08_statements/f69_retry_header_brackets.bogo"
F70 = "conformance/08_statements/f70_retry_header_backslash.bogo"
F71 = "conformance/08_statements/f71_where_header_brackets.bogo"
F72 = "conformance/08_statements/f72_where_header_backslash.bogo"
F73 = "conformance/08_statements/f73_wait_header_brackets.bogo"
F74 = "conformance/08_statements/f74_wait_header_backslash.bogo"
F75 = "conformance/08_statements/f75_rule_header_brackets.bogo"
F76 = "conformance/08_statements/f76_rule_header_backslash.bogo"
F77 = "conformance/08_statements/f77_change_header_brackets.bogo"
F78 = "conformance/08_statements/f78_change_header_backslash.bogo"
F79 = "conformance/08_statements/f79_retry_bracket_after_word.bogo"
F80 = "conformance/08_statements/f80_section_header_comment.bogo"

WHY_F66 = '76.15 and 76.18 point 8 (13.2 lifted): a header continued over lines is one header'
WHY_A08 = '76.9 fault 1: change on written inside a text of three quotes is left alone; 0.1.0 rewrote the text'
WHY_L47 = '76.13: a prefix word in capital letters before a text; the reader rewrote the address inside the text, the lexer reads nothing inside a text'
WHY_L61 = '76.13 and 76.18 point 8 (13.7 lifted): a minus at the start of a line inside brackets is a subtraction when a value stands before it'
WHY_L62 = '76.13 ruling 5: a minus after None is a subtraction, not a sign'
WHY_F79 = '76.15 ruling 5: a bracket may follow the word retry, so retry (3) every 10ms: is a statement'
WHY_F80 = '76.13 ruling 3: a section header of a change may carry a comment, so the block is read as a change'
WHY_F69 = WHY_F66
WHY_F70 = WHY_F66
WHY_F71 = WHY_F66
WHY_F72 = WHY_F66
WHY_F73 = WHY_F66
WHY_F74 = WHY_F66
WHY_F75 = WHY_F66
WHY_F76 = WHY_F66
WHY_F77 = WHY_F66
WHY_F78 = WHY_F66
WHY_F70_14 = '76.9 fault 2 and 76.15: 0.1.0 took the second line of the header for a statement every of its own'
S2, S8 = "conformance/02_source/", "conformance/08_statements/"
WHY_A = "76.21 A (13.1 lifted): a literal in the braces of an f-string or a template string is written as its constructor"
WHY_B = "76.21 B (13.3 lifted): where in a comprehension is written if"
WHY_AB = "76.21 A and B: a comprehension with where in the braces of an f-string, with a literal in its condition"
L63 = "conformance/04_literals/l63_sign_after_where.bogo"
L64 = "conformance/04_literals/l64_sign_after_header_words.bogo"
L65 = "conformance/04_literals/l65_sign_after_where_comprehension.bogo"
WHY_79_HEAD = "79.1 point 3: a word of a header with no value after it gets words of its own: the header is written as its tokens"
WHY_79_COMMENT = "79.1: a comment line between the sections of a change is refused by the parser, as since part 2; 0.1.0 did not see the change block and passed the file to Python"
F99 = "conformance/08_statements/f99_comment_between_sections.bogo"
WHY_SIGN = "76.23 B: a minus that opens a part of a header, or the condition after where in a comprehension, is a sign"
WHY_BLOCK ="76.15 (13.2 lifted): the block under a header continued over lines is now read as its block and written as today's helper calls"

WHY_AS = "90.44 B2: change on ... as NAME is written with __bogo_result__() first; 0.1.0 wrote __bogo_change__(d as c), which Python refuses"
WHY_AS_REFUSED = "90.44 B2: a header with as that the check refuses (B2.3) is kept as written; 0.1.0 wrote __bogo_change__(d as c), which Python refuses"
WHY_AS_BLOCK = "90.44 B2 and 76.15: the block under a header with as continued over lines is read as its block"

# The differences allowed by DESIGN.md 76.9, 76.13 and 76.15, each at its place: (program, line) -> (the
# case and its reason, the line the writer now gives). An entry that forgives nothing fails.
ALLOWED: dict[tuple[str, int], tuple[str, str]] = {
    (A08, 17): (WHY_A08, 'change on sw:'),
    (A08, 18): (WHY_A08, '    apply:'),
    (A08, 19): (WHY_A08, '        vlan 30'),
    (A08, 20): (WHY_A08, '    rollback:'),
    (A08, 21): (WHY_A08, '        no vlan 30"""'),
    (A08, 22): (WHY_A08, '        print(note)'),
    (L47, 10): (WHY_L47, '        a = IP"192.0.2.1"'),
    (L61, 13): (WHY_L61, '             -Gain(3, "dB"))'),
    (L62, 11): (WHY_L62, '        print(None -Gain(3, "dB"))'),
    (F66, 10): (WHY_F66, '        for n in __bogo_parallel__(((n) for n in [1, 2] if (n >'),
    (F66, 11): (WHY_F66, '                0)), 2):'),
    (F69, 13): (WHY_F69, '        for __bogo_try__ in __bogo_retry__(3, max(Duration(10, "ms"),'),
    (F69, 14): (WHY_F69, '                          Duration(5, "ms"))):'),
    (F70, 13): (WHY_F70, '        for __bogo_try__ in __bogo_retry__(3, \\'),
    (F70, 14): (WHY_F70_14, 'Duration(10, "ms")):'),
    (F71, 12): (WHY_F71, '        for n in ((n) for n in [1, 2,'),
    (F71, 13): (WHY_F71, '                  3] if n > 1):'),
    (F72, 12): (WHY_F72, '        for n in ((n) for n in [1, 2, 3] if \\'),
    (F72, 13): (WHY_F72, 'n > 1):'),
    (F73, 11): (WHY_F73, '        __bogo_wait__(lambda: ((1 <'),
    (F73, 12): (WHY_F73, '                    2)), Duration(1, "s"))'),
    (F74, 11): (WHY_F74, '        __bogo_wait__(lambda: (1 < 2), \\'),
    (F74, 12): (WHY_F74, 'Duration(1, "s"))'),
    (F75, 8): (WHY_F75, '    for d, config, show in __bogo_rule__("core switches", lambda d: ((d.role == "core"'),
    (F75, 9): (WHY_F75, '                                      and d.platform == "iosxe"))):'),
    (F75, 10): (WHY_BLOCK, '        __bogo_expect__((config.has("service password-encryption")), "config.has(\\"service password-encryption\\")")'),
    (F76, 8): (WHY_F76, '    for d, config, show in __bogo_rule__("core switches", lambda d: (\\'),
    (F76, 9): (WHY_F76, 'd.role == "core")):'),
    (F76, 10): (WHY_BLOCK, '        __bogo_expect__((config.has("service password-encryption")), "config.has(\\"service password-encryption\\")")'),
    (F77, 12): (WHY_F77, '        with __bogo_change__((sw'),
    (F77, 13): (WHY_F77, '                   ), Duration(5, "min")) as __bogo_c__:'),
    (F77, 14): (WHY_BLOCK, '            __bogo_c__.section("apply")'),
    (F77, 15): (WHY_BLOCK, '            __bogo_c__.line("vlan 30")'),
    (F77, 16): (WHY_BLOCK, '            __bogo_c__.section("rollback")'),
    (F77, 17): (WHY_BLOCK, '            __bogo_c__.line("no vlan 30")'),
    (F77, 18): (WHY_BLOCK, '            __bogo_c__.section("verify")'),
    (F77, 19): (WHY_BLOCK, '            __bogo_c__.check(lambda show: ("30" in show("vlan brief").text), "\\"30\\" in show(\\"vlan brief\\").text")'),
    (F78, 12): (WHY_F78, '        with __bogo_change__(sw, \\'),
    (F78, 13): (WHY_F78, 'Duration(5, "min")) as __bogo_c__:'),
    (F78, 14): (WHY_BLOCK, '            __bogo_c__.section("apply")'),
    (F78, 15): (WHY_BLOCK, '            __bogo_c__.line("vlan 30")'),
    (F78, 16): (WHY_BLOCK, '            __bogo_c__.section("rollback")'),
    (F78, 17): (WHY_BLOCK, '            __bogo_c__.line("no vlan 30")'),
    (F78, 18): (WHY_BLOCK, '            __bogo_c__.section("verify")'),
    (F78, 19): (WHY_BLOCK, '            __bogo_c__.check(lambda show: ("30" in show("vlan brief").text), "\\"30\\" in show(\\"vlan brief\\").text")'),
    (F79, 13): (WHY_F79, '        for __bogo_try__ in __bogo_retry__((3), Duration(10, "ms")):'),
    (F80, 12): (WHY_F80, '        with __bogo_change__(sw) as __bogo_c__:'),
    (F80, 13): (WHY_F80, '            __bogo_c__.section("apply")'),
    (F80, 14): (WHY_F80, '            __bogo_c__.line("vlan 30")'),
    (F80, 15): (WHY_F80, '            __bogo_c__.section("rollback")'),
    (F80, 16): (WHY_F80, '            __bogo_c__.line("no vlan 30")'),
    (F80, 17): (WHY_F80, '            __bogo_c__.section("verify")'),
    (F80, 18): (WHY_F80, '            __bogo_c__.check(lambda show: ("30" in show("vlan brief").text), "\\"30\\" in show(\\"vlan brief\\").text")'),
    # part 5: the cases written for 76.21 A and B
    (S2 + 'a06_fstring_braces.bogo', 11): (WHY_A, '        print(f"{Rate(20, "Mbps")}")'),
    (S2 + 'a10_fstring_literal_kinds.bogo', 11): (WHY_A, '        print(f"{IP("192.0.2.1")} {Net("192.0.2.0/24")} {Duration(1.5, "s")} {Intf("Gi1/0/1")}")'),
    (S2 + 'a11_fstring_expression.bogo', 13): (WHY_A, '        print(f"up for {Duration(5, "min") + Duration(30, "s")}")'),
    (S2 + 'a11_fstring_expression.bogo', 14): (WHY_A, '        print(f"{IP("192.0.2.1") in lan}")'),
    (S2 + 'a13_fstring_brace_in_format.bogo', 11): (WHY_A, '        print(f"[{7:>{len(str(Rate(20, "Mbps"))) - 1}}]")'),
    (S2 + 'a14_fstring_mac_brackets.bogo', 11): (WHY_A, '        print(f"{(MAC("00:1a:2b:3c:4d:5e"))} {MAC("00:1a:2b:3c:4d:5e")}")'),
    (S2 + 'a16_fstring_equals.bogo', 11): (WHY_A, '        print(f"{Rate(20, "Mbps")=}")'),
    (S2 + 'a17_template_string.bogo', 12): (WHY_A, '        t: Template = t"{Rate(20, "Mbps")} up"'),
    (S2 + 'a18_fstring_forms.bogo', 12): (WHY_A, '        print(f"""{Rate(20, "Mbps")} and {{braces}}""")'),
    (S2 + 'a18_fstring_forms.bogo', 13): (WHY_A, '        print(rf"{Duration(1.5, "s")}\\n", fr\'{Gain(3, "dB")}\', f\'{Duration(5, "min")}\')'),
    (S2 + 'a19_fstring_quantity_format.bogo', 11): (WHY_A, '        print(f"[{str(Rate(20, "Mbps")):>12}]")'),
    (S8 + 'f81_where_list_comprehension.bogo', 12): (WHY_B, '        print([name for name in roles if roles[name] == "core"])'),
    (S8 + 'f82_where_set_dict_generator.bogo', 14): (WHY_B, '        print({n for n in nums if n > 2})'),
    (S8 + 'f82_where_set_dict_generator.bogo', 15): (WHY_B, '        print({n: n * n for n in nums if n > 2})'),
    (S8 + 'f82_where_set_dict_generator.bogo', 16): (WHY_B, '        print(sum(n for n in nums if n > 2))'),
    (S8 + 'f83_where_twice_and_if.bogo', 13): (WHY_B, '        pairs = [(a, b) for a in nums if a > 1'),
    (S8 + 'f83_where_twice_and_if.bogo', 14): (WHY_B, '                 for b in nums if b == a + 1'),
    (S8 + 'f83_where_twice_and_if.bogo', 17): (WHY_B, '        print([n for n in nums if n > 1 if n < 4 if n % 2 == 1])'),
    (S8 + 'f84_where_comprehension_places.bogo', 13): (WHY_B, '        for r in __bogo_parallel__([x for x in rates if x > Rate(20, "Mbps")], 2):'),
    (S8 + 'f84_where_comprehension_places.bogo', 15): (WHY_AB, '        print(f"{[x for x in rates if x > Rate(20, "Mbps")]}")'),
    (S8 + 'f86_where_as_name_in_comprehension.bogo', 25): (WHY_B, '        print([x for x in [1] if where])'),
    # part 6: the cases written for 76.23 B, a minus that opens a part of a header is a sign
    (L63, 14): (WHY_SIGN, '        for g in ((g) for g in gains if Gain(-3, "dB") < g):'),
    (L63, 18): (WHY_SIGN, '        for p in ((p) for p in levels if Power(-70, "dBm") < p):'),
    (L64, 15): (WHY_SIGN, '        __bogo_wait__(lambda: (Power(-70, "dBm") < rx), Duration(1, "s"))'),
    (L64, 19): (WHY_SIGN, '            if (a := __bogo_alert__(__name__, 19, (Power(-70, "dBm") < rx), Duration(20, "ms"), None)) is not None:'),
    (L65, 12): (WHY_SIGN, '        print(len([p for p in levels if Power(-70, "dBm") < p]))'),
    ("conformance/04_literals/l67_sign_after_first_word.bogo", 13): (
        "76.24 ruling 1: a minus right after the first word of a header opens its first part, as a sign",
        '        for __bogo_tick__ in __bogo_every__(Duration(-5, "ms") + Duration(15, "ms")):'),
    # DESIGN.md 79.1: two programs that 0.1.0 read with no mistake of its own and passed to Python,
    # which refused them. The new front refuses them in its own words; its text is written all the same.
    (S8 + "f96_retry_every_no_time.bogo", 11): (WHY_79_HEAD, '        retry 3 every:'),
    (F99, 12): (WHY_79_COMMENT, '        with __bogo_change__(sw) as __bogo_c__:'),
    (F99, 13): (WHY_79_COMMENT, '            __bogo_c__.section("apply")'),
    (F99, 14): (WHY_79_COMMENT, '            __bogo_c__.line("vlan 30")'),
    (F99, 15): (WHY_79_COMMENT, '            __bogo_c__.section("rollback")'),
    (F99, 16): (WHY_79_COMMENT, '            __bogo_c__.line("no vlan 30")'),
    (F99, 18): (WHY_79_COMMENT, '            __bogo_c__.section("verify")'),
    (F99, 19): (WHY_79_COMMENT, '            __bogo_c__.check(lambda show: (1 < 2), "1 < 2")'),
    # DESIGN.md 87.18: the block of docs/vscode.md (87.17) shows a header over two lines, cut inside brackets (it opened at line 68 until 0.2.0, part 4)
    ("vscode.md:71", 2): (WHY_F66, 'for h in __bogo_parallel__(((h) for h in sorted(hosts,'),
    ("vscode.md:71", 3): (WHY_F66, '                reverse=True) if h != IP("192.0.2.2")), 2):'),
    # DESIGN.md 90.44 B13: change on ... as NAME (0.3.0, piece 2c-2); the block opened at line 697 until step 1i of 0.4.0 (91.18)
    ("changes.md:717", 5): (WHY_AS, '        with __bogo_result__() as c, __bogo_change__(sw, Duration(5, "min"), result=c) as __bogo_c__:'),
    ('conformance/08_statements/f106_change_as.bogo', 13): (WHY_AS, '        with __bogo_result__() as c, __bogo_change__(sw, result=c) as __bogo_c__:'),
    ('conformance/08_statements/f107_change_as_revert_after.bogo', 13): (WHY_AS, '        with __bogo_result__() as c, __bogo_change__(sw, Duration(5, "min"), result=c) as __bogo_c__:'),
    ('conformance/08_statements/f108_change_as_except.bogo', 14): (WHY_AS, '            with __bogo_result__() as c, __bogo_change__(sw, result=c) as __bogo_c__:'),
    ('conformance/08_statements/f109_change_as_words_after.bogo', 11): (WHY_AS_REFUSED, '        change on sw as c revert_after Duration(5, "min"):'),
    ('conformance/08_statements/f109_change_as_words_after.bogo', 12): (WHY_AS_REFUSED, '            apply:'),
    ('conformance/08_statements/f109_change_as_words_after.bogo', 13): (WHY_AS_REFUSED, '                vlan 30'),
    ('conformance/08_statements/f109_change_as_words_after.bogo', 14): (WHY_AS_REFUSED, '            rollback:'),
    ('conformance/08_statements/f109_change_as_words_after.bogo', 15): (WHY_AS_REFUSED, '                no vlan 30'),
    ('conformance/08_statements/f109_change_as_words_after.bogo', 16): (WHY_AS_REFUSED, '            verify:'),
    ('conformance/08_statements/f109_change_as_words_after.bogo', 17): (WHY_AS_REFUSED, '                1 < 2'),
    ('conformance/08_statements/f110_change_as_no_plain_name.bogo', 11): (WHY_AS_REFUSED, '        change on sw as c.state:'),
    ('conformance/08_statements/f110_change_as_no_plain_name.bogo', 12): (WHY_AS_REFUSED, '            apply:'),
    ('conformance/08_statements/f110_change_as_no_plain_name.bogo', 13): (WHY_AS_REFUSED, '                vlan 30'),
    ('conformance/08_statements/f110_change_as_no_plain_name.bogo', 14): (WHY_AS_REFUSED, '            rollback:'),
    ('conformance/08_statements/f110_change_as_no_plain_name.bogo', 15): (WHY_AS_REFUSED, '                no vlan 30'),
    ('conformance/08_statements/f110_change_as_no_plain_name.bogo', 16): (WHY_AS_REFUSED, '            verify:'),
    ('conformance/08_statements/f110_change_as_no_plain_name.bogo', 17): (WHY_AS_REFUSED, '                1 < 2'),
    ('conformance/08_statements/f111_change_as_show.bogo', 11): (WHY_AS_REFUSED, '        change on sw as show:'),
    ('conformance/08_statements/f111_change_as_show.bogo', 12): (WHY_AS_REFUSED, '            apply:'),
    ('conformance/08_statements/f111_change_as_show.bogo', 13): (WHY_AS_REFUSED, '                vlan 30'),
    ('conformance/08_statements/f111_change_as_show.bogo', 14): (WHY_AS_REFUSED, '            rollback:'),
    ('conformance/08_statements/f111_change_as_show.bogo', 15): (WHY_AS_REFUSED, '                no vlan 30'),
    ('conformance/08_statements/f111_change_as_show.bogo', 16): (WHY_AS_REFUSED, '            verify:'),
    ('conformance/08_statements/f111_change_as_show.bogo', 17): (WHY_AS_REFUSED, '                1 < 2'),
    ('conformance/08_statements/f112_change_as_bogo_name.bogo', 11): (WHY_AS_REFUSED, '        change on sw as __bogo_x:'),
    ('conformance/08_statements/f112_change_as_bogo_name.bogo', 12): (WHY_AS_REFUSED, '            apply:'),
    ('conformance/08_statements/f112_change_as_bogo_name.bogo', 13): (WHY_AS_REFUSED, '                vlan 30'),
    ('conformance/08_statements/f112_change_as_bogo_name.bogo', 14): (WHY_AS_REFUSED, '            rollback:'),
    ('conformance/08_statements/f112_change_as_bogo_name.bogo', 15): (WHY_AS_REFUSED, '                no vlan 30'),
    ('conformance/08_statements/f112_change_as_bogo_name.bogo', 16): (WHY_AS_REFUSED, '            verify:'),
    ('conformance/08_statements/f112_change_as_bogo_name.bogo', 17): (WHY_AS_REFUSED, '                1 < 2'),
    ('conformance/08_statements/f113_change_as_in_retry.bogo', 12): (WHY_AS, '            with __bogo_result__() as c, __bogo_change__(sw, result=c) as __bogo_c__:'),
    ('conformance/08_statements/f114_change_as_in_alert.bogo', 13): (WHY_AS, '                with __bogo_result__() as c, __bogo_change__(sw, result=c) as __bogo_c__:'),
    ('conformance/08_statements/f115_change_as_in_on.bogo', 11): (WHY_AS, '        with __bogo_result__() as c, __bogo_change__(F115ChangeAsInOn.devices[0], result=c) as __bogo_c__:'),
    ('conformance/08_statements/f116_change_as_name_in_header.bogo', 11): (WHY_AS_REFUSED, '        change on devs["c"] if len(devs) > 1 else devs[c] as c:'),
    ('conformance/08_statements/f116_change_as_name_in_header.bogo', 12): (WHY_AS_REFUSED, '            apply:'),
    ('conformance/08_statements/f116_change_as_name_in_header.bogo', 13): (WHY_AS_REFUSED, '                vlan 30'),
    ('conformance/08_statements/f116_change_as_name_in_header.bogo', 14): (WHY_AS_REFUSED, '            rollback:'),
    ('conformance/08_statements/f116_change_as_name_in_header.bogo', 15): (WHY_AS_REFUSED, '                no vlan 30'),
    ('conformance/08_statements/f116_change_as_name_in_header.bogo', 16): (WHY_AS_REFUSED, '            verify:'),
    ('conformance/08_statements/f116_change_as_name_in_header.bogo', 17): (WHY_AS_REFUSED, '                1 < 2'),
    ('conformance/08_statements/f117_change_as_dry.bogo', 11): (WHY_AS, '        with __bogo_result__() as c, __bogo_change__(sw, result=c) as __bogo_c__:'),
    ('conformance/08_statements/f118_change_as_brackets_device_error.bogo', 12): (WHY_AS, '        with __bogo_result__() as c, __bogo_change__((sww'),
    ('conformance/08_statements/f118_change_as_brackets_device_error.bogo', 13): (WHY_AS, '                   ), Duration(5, "min"), result=c) as __bogo_c__:'),
    ('conformance/08_statements/f118_change_as_brackets_device_error.bogo', 14): (WHY_AS_BLOCK, '            __bogo_c__.section("apply")'),
    ('conformance/08_statements/f118_change_as_brackets_device_error.bogo', 15): (WHY_AS_BLOCK, '            __bogo_c__.line("vlan 30")'),
    ('conformance/08_statements/f118_change_as_brackets_device_error.bogo', 16): (WHY_AS_BLOCK, '            __bogo_c__.section("rollback")'),
    ('conformance/08_statements/f118_change_as_brackets_device_error.bogo', 17): (WHY_AS_BLOCK, '            __bogo_c__.line("no vlan 30")'),
    ('conformance/08_statements/f118_change_as_brackets_device_error.bogo', 18): (WHY_AS_BLOCK, '            __bogo_c__.section("verify")'),
    ('conformance/08_statements/f118_change_as_brackets_device_error.bogo', 19): (WHY_AS_BLOCK, '            __bogo_c__.check(lambda show: (c.state == "applied"), "c.state == \\"applied\\"")'),
    ('conformance/08_statements/f120_change_as_backslash_device_error.bogo', 12): (WHY_AS, '        with __bogo_result__() as c, __bogo_change__(sww, \\'),
    ('conformance/08_statements/f120_change_as_backslash_device_error.bogo', 13): (WHY_AS, 'Duration(5, "min"), result=c) as __bogo_c__:'),
    ('conformance/08_statements/f120_change_as_backslash_device_error.bogo', 14): (WHY_AS_BLOCK, '            __bogo_c__.section("apply")'),
    ('conformance/08_statements/f120_change_as_backslash_device_error.bogo', 15): (WHY_AS_BLOCK, '            __bogo_c__.line("vlan 30")'),
    ('conformance/08_statements/f120_change_as_backslash_device_error.bogo', 16): (WHY_AS_BLOCK, '            __bogo_c__.section("rollback")'),
    ('conformance/08_statements/f120_change_as_backslash_device_error.bogo', 17): (WHY_AS_BLOCK, '            __bogo_c__.line("no vlan 30")'),
    ('conformance/08_statements/f120_change_as_backslash_device_error.bogo', 18): (WHY_AS_BLOCK, '            __bogo_c__.section("verify")'),
    ('conformance/08_statements/f120_change_as_backslash_device_error.bogo', 19): (WHY_AS_BLOCK, '            __bogo_c__.check(lambda show: (c.state == "applied"), "c.state == \\"applied\\"")'),
}


# ------------------------------------------------------------------ 1. Python as it is

def own_files() -> list[Path]:
    # the independent tests of the writer are written by another hand and are not read here
    return [p for d in ("bogolang", "tests") for p in sorted((REPO / d).rglob("*.py"))
            if p.name != "test_writer_independent.py"]


def python_file(path: Path) -> tuple[list[str], str]:
    """The mismatches of one Python file, and why it was left out (empty if compared)."""
    try:
        with tokenize.open(path) as fh:
            text = fh.read()
    except (SyntaxError, UnicodeDecodeError) as e:
        return [], f"cannot be read as text: {e}"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ast.parse(text)
    except (SyntaxError, ValueError) as e:
        return [], f"ast.parse refuses it: {type(e).__name__}"
    f = parse(text)  # with the braces of the f-strings read (76.21 A.6)
    w = write(f)
    bad: list[str] = [f"{t.line}:{t.col}: {t.kind} {t.text!r} read as {t.python!r}" for t in f.tokens
                      if t.kind == "literal" or (t.kind == "name" and t.python != t.text)]
    # no mistake of a literal or of the tokenizer either: the looks of D.2 and the stops of D.1 (76.23)
    bad += [f"{e.line}:{e.col}: {e.message}" for e in f.errors if e.origin in ("literal", "syntax")]
    want = text.replace("\r\n", "\n")
    if w.text != want:
        got, exp = w.text.split("\n"), want.split("\n")
        n = next((i for i, (a, b) in enumerate(zip(got, exp)) if a != b), min(len(got), len(exp)))
        bad.append(f"{n + 1}: the text differs: {exp[n] if n < len(exp) else ''!r} written "
                   f"{got[n] if n < len(got) else ''!r}")
    lines = len(want.split("\n"))
    for t in f.tokens:
        # the map answers for the lines that exist (76.16, rule 6 of the map): the end-of-file token, and
        # any token of no width past the last line (a file with no final line end), has no place to ask
        if t.kind == "endmarker" or ((t.line, t.col) == (t.end_line, t.end_col) and t.line > lines):
            continue
        p = w.place(t.line, t.col)
        if (p.line, p.col) != (t.line, t.col):
            bad.append(f"{t.line}:{t.col}: token {t.kind} {t.text!r} maps to {p.line}:{p.col}")
    return bad, ""


def _prove_python(files: list[Path], minimum: int) -> None:
    began = time.perf_counter()
    bad: list[str] = []
    left: list[str] = []
    for p in files:
        found, why = python_file(p)
        bad += [f"{p}:{w}" for w in found]
        if why:
            left.append(f"{p.name}: {why}")
    took = time.perf_counter() - began
    print(f"\n{len(files) - len(left)} of {len(files)} Python files written back in {took:.0f} s; left out "
          f"({len(left)}):\n  " + "\n  ".join(left))
    assert len(files) - len(left) >= minimum, left
    assert not bad, f"{len(bad)} mismatches, the first 40:\n" + "\n".join(bad[:40])


def test_python_as_it_is_the_standard_library() -> None:
    _prove_python(stdlib_files(), 600)


def test_python_as_it_is_bogolang_and_its_tests() -> None:
    _prove_python(own_files(), 100)


# ------------------------------------------------------------------ 2, 3, 4. the same text and places

@dataclass
class Tally:
    programs: int = 0
    compared: int = 0
    lines: int = 0  # lines compared for their places
    columns: int = 0
    left: list[str] = field(default_factory=list)
    text: list[str] = field(default_factory=list)  # the mismatches of the text
    places: list[str] = field(default_factory=list)  # the mismatches of the places
    python: list[str] = field(default_factory=list)  # Python takes today's text and not the written one
    allowed: list[str] = field(default_factory=list)
    minus: int = 0  # columns of the case _subtraction


def _subtraction(line: str, want: int, got: int) -> bool:
    """A case today's map did not foresee, marked and counted, not hidden. In a - 3dB today's
    reader rewrites "- 3dB" as one piece, so every column of the quantity, and the spaces after
    the minus, point at the minus. The minus is a subtraction there: the lexer gives it as a token
    of its own and the quantity as the literal (76.12, rule 3), and the map gives the literal
    (rule 2 of the map) and each space itself. So: today points at a minus, the map at a place
    after it, with only spaces between. The caller also asks that the written line still holds
    that minus as a sign of its own, so a signed literal written wrong is never taken for it."""
    return got > want and line[want:want + 1] == "-" and not line[want + 1:got].strip(" \t")


def _takes(text: str) -> bool:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ast.parse(text)
        return True
    except (SyntaxError, ValueError):
        return False


def prove(programs: list[tuple[str, str]], private: bool = False) -> Tally:
    tally = Tally()
    for name, text in programs:
        tally.programs += 1
        try:
            today = reader.source_of(_P, text)
        except BogoError as e:
            tally.left.append(f"{name}: today's reader refuses it at line {e.diags[0].line}")
            continue
        tally.compared += 1
        w = write(parse(text))
        src = text.replace("\r\n", "\n").split("\n")
        old, new = today.text.split("\n"), w.text.split("\n")
        if len(old) != len(new):
            tally.text.append(f"{name}: {len(old)} lines today, {len(new)} written")
            continue
        for n, (a, b) in enumerate(zip(old, new), 1):
            if a == b:
                continue
            case = ALLOWED.get((name, n))
            if case is not None and b == case[1]:
                tally.allowed.append(f"{name}:{n}: ALLOWED, {case[0]}; Python takes the new text: {_takes(w.text)}")
            elif private:
                tally.text.append(f"{name}:{n}: the line differs")
            else:
                tally.text.append(f"{name}:{n}:\n    today   {a!r}\n    written {b!r}")
        if _takes(today.text) and not _takes(w.text):
            tally.python.append(f"{name}: Python takes today's text and not the written one")
        for n, line in enumerate(new, 1):
            if n in today.coarse or (name, n) in ALLOWED:
                continue
            tally.lines += 1
            edits = today.edits.get(n, [])
            for col in range(len(line)):
                tally.columns += 1
                p = w.place(n, col)
                want = reader.source_col(edits, col)
                edit = next((e for e in edits if e[2] <= col < e[3]), None)
                if p.line == n and edit is not None and line[edit[2]] == "-" and _subtraction(src[n - 1], want, p.col):
                    tally.minus += 1
                    continue
                if p.line != n or p.col != want:
                    where = f"{name}:{n}:{col}: today col {want}, written {p.line}:{p.col}"
                    tally.places.append(where if private else f"{where} in {line!r}")
    for (name, n), case in ALLOWED.items():  # each allowed case is met where it is said to be
        if not private and any(name == p for p, _ in programs):
            assert any(a.startswith(f"{name}:{n}: ALLOWED") for a in tally.allowed), (name, n, case)
    return tally


def _report(what: str, t: Tally, took: float) -> None:
    print(f"\n{what}: {t.programs} programs, {t.compared} compared, {len(t.left)} left out, in {took:.1f} s; "
          f"places: {t.lines} lines, {t.columns} columns, of which {t.minus} in the case of a subtraction "
          f"(_subtraction)\n  left out:\n    " + "\n    ".join(t.left)
          + "\n  allowed:\n    " + "\n    ".join(t.allowed))
    bad = t.text + t.places + t.python
    assert not bad, f"{len(bad)} mismatches, the first 40:\n" + "\n".join(bad[:40])


def _files(folder: Path) -> list[tuple[str, str]]:
    return [(p.relative_to(REPO if folder.is_relative_to(REPO) else folder).as_posix(), text_of(p))
            for p in sorted(folder.rglob("*.bogo")) if p.is_file()]  # a folder may be named .bogo


def _run(what: str, programs: list[tuple[str, str]], minimum: int, private: bool = False) -> None:
    began = time.perf_counter()
    t = prove(programs, private)
    _report(what, t, time.perf_counter() - began)
    assert t.compared >= minimum, t.left


def test_the_same_text_on_the_conformance_set() -> None:
    _run("conformance", _files(REPO / "conformance"), 250)


def test_the_same_text_on_the_examples() -> None:
    _run("examples", _files(REPO / "examples"), 13)


def test_the_same_text_on_the_blocks_of_the_pages() -> None:
    _run("pages", blocks(False), 40)


def test_the_same_text_on_more_programs() -> None:
    folder = os.environ.get("BOGO_EXTRA_PROGRAMS")
    if not folder:
        pytest.skip("BOGO_EXTRA_PROGRAMS is not set")
    _run("more programs", _files(Path(folder)), 1, private=True)


# ------------------------------------------------------------------ 6. the braces of an f-string (76.21 A.6)

# The cases written for 76.21 A: the only programs whose text may differ between the braces off and on.
FSTRING_CASES = {f"conformance/02_source/{n}.bogo" for n in (
    "a06_fstring_braces", "a10_fstring_literal_kinds", "a11_fstring_expression", "a13_fstring_brace_in_format",
    "a14_fstring_mac_brackets", "a16_fstring_equals", "a17_template_string", "a18_fstring_forms",
    "a19_fstring_quantity_format")} | {"conformance/08_statements/f84_where_comprehension_places.bogo"}


def off_and_on(programs: list[tuple[str, str]]) -> list[str]:
    """The programs written otherwise with the braces of the f-strings read than without."""
    return [name for name, text in programs
            if write(parse(text, fstrings=False)).text != write(parse(text)).text]


def _prove_off_and_on(what: str, programs: list[tuple[str, str]], minimum: int, private: bool = False) -> None:
    differ = off_and_on(programs)
    print(f"\n{what}: {len(programs)} programs written with the braces off and on; {len(differ)} differ: "
          + ("(names of private programs not shown)" if private and differ else ", ".join(differ)))
    assert len(programs) >= minimum
    assert set(differ) <= FSTRING_CASES, sorted(set(differ) - FSTRING_CASES)


def test_the_braces_change_only_their_own_cases_in_the_conformance_set() -> None:
    programs = _files(REPO / "conformance")
    _prove_off_and_on("conformance", programs, 250)
    assert set(off_and_on(programs)) == FSTRING_CASES  # each case of the rule shows it


def test_the_braces_change_no_example() -> None:
    _prove_off_and_on("examples", _files(REPO / "examples"), 13)


def test_the_braces_change_no_block_of_the_pages() -> None:
    _prove_off_and_on("pages", blocks(False), 40)


def test_the_braces_change_no_program_of_the_extra_folder() -> None:
    folder = os.environ.get("BOGO_EXTRA_PROGRAMS")
    if not folder:
        pytest.skip("BOGO_EXTRA_PROGRAMS is not set")
    programs = _files(Path(folder))
    _prove_off_and_on("more programs", programs, 1, private=True)
    assert not off_and_on(programs)


# ------------------------------------------------------------------ 5. the proofs can fail

def test_a_form_forced_wrong_gives_text_mismatches(monkeypatch: pytest.MonkeyPatch) -> None:
    """The form of every written without its call: the text of today is missed."""
    monkeypatch.setitem(writer._FORMS, "every", "for __bogo_tick__ in ({duration}):")
    t = prove([(n, x) for n, x in _files(REPO / "conformance") if "every " in x and (n, 13) not in ALLOWED])  # an allowed case of every would not be met
    assert len(t.text) > 3, t.text


def test_a_place_forced_wrong_gives_place_mismatches(monkeypatch: pytest.MonkeyPatch) -> None:
    """A literal mapped one column to the right: the columns of today are missed."""
    real = writer._at

    def moved(tok: object) -> writer.Place:
        p = real(tok)  # type: ignore[arg-type]
        return writer.Place(p.line, p.col + 1, p.end_line, p.end_col)

    monkeypatch.setattr(writer, "_at", moved)
    t = prove(_files(REPO / "examples"))
    assert len(t.places) > 10 and not t.text, (t.places[:5], t.text[:5])
