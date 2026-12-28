"""The proofs of part 4 of the parser (DESIGN.md 76.18, P4): the new front against 0.1.0.

Written by another hand than the builder's, from the contract and the frozen copies kept in tests
(oracle_reader, oracle_statements, oracle_fmt, oracle_shell): the front as it was just before the
parser, that is 0.1.0 with the corrections of DESIGN.md 74. Below, "0.1.0" means those copies.
Nothing a user sees may change, but for the differences named in ALLOWED.

1. The same front. source_of of the new reader and of the oracle, with no project edition and with
   one: the same text, edition and warnings; or the same mistakes, in the same order, each with the
   same file, line, level, message and hint, and the same column and end column on a line 0.1.0 did
   not rewrite as a whole (since part 6, DESIGN.md 76.23 P6: on such a line the place is now exact).
2. The places (P6). The text under the place: every mistake and warning the check gives before the
   type check lies in the file, starts before it ends, never runs past the end of a line and stays on
   the lines of its statement. Against 0.1.0: on each line both fronts write alike, for every column
   and one past the end, the start of the place of the writer's map is the oracle's source_col on a
   line 0.1.0 did not rewrite, but for the quantity after a subtraction; on a line it rewrote, the
   place lies inside the header of that line or an expression of it, or inside the line of a block.
3. The same fmt. tidy gives the same text, or raises the same type with the same words.
4. The same shell. translate gives the same Python, or refuses with the same words, on the lines of
   the shell tests and on each logical line of the examples and of the checked blocks of the pages.
5. ALLOWED: a mismatch is forgiven only by an entry of the table, and an entry that forgives
   nothing fails.
6. Able to fail: each proof, run against a copy of the oracle with one thing wrong, reports
   mismatches; run against the oracle itself, it reports none.

The programs of BOGO_EXTRA_PROGRAMS are a developer's own: only their names, line numbers and
column numbers are shown, never their text. No mypy, no bogo check, no subprocess here.
"""

from __future__ import annotations

import importlib
import importlib.util
import io
import os
import re
import sys
import time
import tokenize
import types
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import pytest

import oracle_fmt
import oracle_reader
import oracle_shell
from bogolang.diag import BogoError, text_of
from test_docs import blocks

REPO = Path(__file__).resolve().parent.parent


# The two helpers below are copied from tests/test_writer_proof.py (the proofs P3), not imported: that
# file imports the check and the statements of 0.1.0, which part 4 changes and removes.

def _files(folder: Path) -> list[tuple[str, str]]:
    return [(p.relative_to(REPO if folder.is_relative_to(REPO) else folder).as_posix(), text_of(p))
            for p in sorted(folder.rglob("*.bogo")) if p.is_file()]  # a folder may be named .bogo


def _subtraction(line: str, want: int, got: int) -> bool:
    """The case of 76.17 ruling 2: 0.1.0 points at a minus, the new map at a place after it, with
    only spaces between. The caller also asks that the written line holds that minus at the start of
    the rewritten piece of 0.1.0."""
    return got > want and line[want:want + 1] == "-" and not line[want + 1:got].strip(" \t")
TESTS = Path(__file__).resolve().parent
_P = Path("program.bogo")

L47 = "conformance/04_literals/l47_capital_prefix.bogo"
L61 = "conformance/04_literals/l61_sign_line_start_in_brackets.bogo"
F66 = "conformance/08_statements/f66_header_two_lines.bogo"
A08 = "conformance/02_source/a08_change_in_text.bogo"
L62 = "conformance/04_literals/l62_minus_after_none.bogo"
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
_HEADER = '76.15 and 76.18 point 8 (13.2 lifted): a header continued over lines is one header; 0.1.0 left it to Python'
_A08 = '76.9 fault 1: change on written inside a text of three quotes is left alone; 0.1.0 rewrote the text'
_L62 = '76.13 ruling 5: a minus after None is a subtraction, not a sign'
_F79 = '76.15 ruling 5: a bracket may follow the word retry, so retry (3) every 10ms: is a statement'
_F80 = '76.13 ruling 3: a section header of a change may carry a comment, so the block is read as a change'
_F70_14 = '76.9 fault 2 and 76.15: 0.1.0 took the second line of that header for a statement every of its own'
_BLOCK = '76.15 (13.2 lifted): the block under a header continued over lines is now read as its block'
_NEW = "76.20: the program is now read, so fmt tidies it; 0.1.0 refused it with Python's words"

CLASS_BODY = "this line cannot stand in the body of a class"

# Part 5 (DESIGN.md 76.21): the cases written for A (a literal in the braces of an f-string) and B (where
# in a comprehension), each line where the new front writes otherwise than 0.1.0, with its new text.
_S2, _S8 = "conformance/02_source/", "conformance/08_statements/"
F85 = _S8 + "f85_parallel_in_comprehension.bogo"
_PART5 = ("76.21 A (13.1 lifted): a literal in the braces of an f-string or a template string is read",
          "76.21 B (13.3 lifted): where in a comprehension is written if")
_P5_FMT = ("76.21 A and 76.20: the literal in the braces is now read, so fmt tidies the program; 0.1.0 refused "
           "it with Python's words", "76.21 B and 76.20: where in a comprehension is now read, so fmt tidies the "
           "program; 0.1.0 refused it with Python's words")
_P5_TEXT: list[tuple[str, int, str]] = [
    (_S2 + "a06_fstring_braces.bogo", 11, '        print(f"{Rate(20, "Mbps")}")'),
    (_S2 + "a10_fstring_literal_kinds.bogo", 11,
     '        print(f"{IP("192.0.2.1")} {Net("192.0.2.0/24")} {Duration(1.5, "s")} {Intf("Gi1/0/1")}")'),
    (_S2 + "a11_fstring_expression.bogo", 13, '        print(f"up for {Duration(5, "min") + Duration(30, "s")}")'),
    (_S2 + "a11_fstring_expression.bogo", 14, '        print(f"{IP("192.0.2.1") in lan}")'),
    (_S2 + "a13_fstring_brace_in_format.bogo", 11, '        print(f"[{7:>{len(str(Rate(20, "Mbps"))) - 1}}]")'),
    (_S2 + "a14_fstring_mac_brackets.bogo", 11, '        print(f"{(MAC("00:1a:2b:3c:4d:5e"))} {MAC("00:1a:2b:3c:4d:5e")}")'),
    (_S2 + "a16_fstring_equals.bogo", 11, '        print(f"{Rate(20, "Mbps")=}")'),
    (_S2 + "a17_template_string.bogo", 12, '        t: Template = t"{Rate(20, "Mbps")} up"'),
    (_S2 + "a18_fstring_forms.bogo", 12, '        print(f"""{Rate(20, "Mbps")} and {{braces}}""")'),
    (_S2 + "a18_fstring_forms.bogo", 13,
     '        print(rf"{Duration(1.5, "s")}\\n", fr\'{Gain(3, "dB")}\', f\'{Duration(5, "min")}\')'),
    (_S2 + "a19_fstring_quantity_format.bogo", 11, '        print(f"[{str(Rate(20, "Mbps")):>12}]")'),
    (_S8 + "f81_where_list_comprehension.bogo", 12, '        print([name for name in roles if roles[name] == "core"])'),
    (_S8 + "f82_where_set_dict_generator.bogo", 14, '        print({n for n in nums if n > 2})'),
    (_S8 + "f82_where_set_dict_generator.bogo", 15, '        print({n: n * n for n in nums if n > 2})'),
    (_S8 + "f82_where_set_dict_generator.bogo", 16, '        print(sum(n for n in nums if n > 2))'),
    (_S8 + "f83_where_twice_and_if.bogo", 13, '        pairs = [(a, b) for a in nums if a > 1'),
    (_S8 + "f83_where_twice_and_if.bogo", 14, '                 for b in nums if b == a + 1'),
    (_S8 + "f83_where_twice_and_if.bogo", 17, '        print([n for n in nums if n > 1 if n < 4 if n % 2 == 1])'),
    (_S8 + "f84_where_comprehension_places.bogo", 13,
     '        for r in __bogo_parallel__([x for x in rates if x > Rate(20, "Mbps")], 2):'),
    (_S8 + "f84_where_comprehension_places.bogo", 15, '        print(f"{[x for x in rates if x > Rate(20, "Mbps")]}")'),
    (_S8 + "f86_where_as_name_in_comprehension.bogo", 25, '        print([x for x in [1] if where])'),
]
_P5_FMT_READS: list[tuple[str, int, str]] = [
    *[(_S2 + n, line, "new ok") for n, line in (
        ("a06_fstring_braces.bogo", 11), ("a10_fstring_literal_kinds.bogo", 11), ("a11_fstring_expression.bogo", 13),
        ("a13_fstring_brace_in_format.bogo", 11), ("a14_fstring_mac_brackets.bogo", 11),
        ("a16_fstring_equals.bogo", 11), ("a17_template_string.bogo", 12), ("a18_fstring_forms.bogo", 12),
        ("a19_fstring_quantity_format.bogo", 11))],
    *[(_S8 + n, line, "new ok") for n, line in (
        ("f81_where_list_comprehension.bogo", 12), ("f82_where_set_dict_generator.bogo", 14),
        ("f83_where_twice_and_if.bogo", 13), ("f84_where_comprehension_places.bogo", 13),
        ("f86_where_as_name_in_comprehension.bogo", 25))],
    (F85, 11, "new BogoError parallel cannot stand in a comprehension"),
]

# Part 6 (DESIGN.md 76.23): the cases written for B (a minus that opens a part of a header is a sign), each
# line the new front writes otherwise than 0.1.0, with its new text; and the cases of A, D and the rulings.
_S4 = "conformance/04_literals/"
F91, F92 = _S8 + "f91_parallel_else_warning.bogo", _S8 + "f92_word_after_true.bogo"
_PART6 = ("76.23 B and 76.24 ruling 1: a minus that opens a part of a header, or the condition after where in a "
          "comprehension, is a sign",
          "76.17 ruling 2 and 76.23 C.5: the place of the quantity after a subtraction is the quantity; 0.1.0 "
          "showed it from the minus")
_P6_TEXT: list[tuple[str, int, str]] = [
    (_S4 + "l63_sign_after_where.bogo", 14, '        for g in ((g) for g in gains if Gain(-3, "dB") < g):'),
    (_S4 + "l63_sign_after_where.bogo", 18, '        for p in ((p) for p in levels if Power(-70, "dBm") < p):'),
    (_S4 + "l64_sign_after_header_words.bogo", 15,
     '        __bogo_wait__(lambda: (Power(-70, "dBm") < rx), Duration(1, "s"))'),
    (_S4 + "l64_sign_after_header_words.bogo", 19,
     '            if (a := __bogo_alert__(__name__, 19, (Power(-70, "dBm") < rx), Duration(20, "ms"), None)) is not None:'),
    (_S4 + "l65_sign_after_where_comprehension.bogo", 12, '        print(len([p for p in levels if Power(-70, "dBm") < p]))'),
    (_S4 + "l67_sign_after_first_word.bogo", 13,
     '        for __bogo_tick__ in __bogo_every__(Duration(-5, "ms") + Duration(15, "ms")):'),
]

_P6_FMT = ("76.23 D.2 and 76.20: fmt refuses the program with the new words of the front",
           "76.23 B and rulings 4 and 6, and 76.20: the program is now read, so fmt tidies it; 0.1.0 refused it")
_P6_FMT_READS: list[tuple[str, int, str]] = [
    (_S4 + "l08_four_digits.bogo", 10, 'new BogoError "192.0.2.0001" looks like an address'),
    (_S4 + "l09_prefix_33.bogo", 10, "new BogoError the prefix length /33 is out of range"),
    (_S4 + "l18_mac_seven_pairs.bogo", 10, 'new BogoError "00:1a:2b:3c:4d:5e:6f" looks like a MAC address'),
    (_S4 + "l69_looks_of_literals.bogo", 13, "new BogoError the prefix length /33 is out of range"),
    (_S4 + "l65_sign_after_where_comprehension.bogo", 12, "new ok"),
    (_S4 + "l67_sign_after_first_word.bogo", 13, "new ok"),
    (F92, 13, "new ok"),
]
_D2 = ("76.23 D.2: a text with the look of an address or of a MAC that is none is one mistake with words of its "
       "own, on the whole text: a prefix length out of range, a number of four digits, pairs that are not a MAC")

F94, F95 = _S8 + "f94_watch_name_before_words.bogo", _S8 + "f95_watch_for_no_time.bogo"
F96, F97 = _S8 + "f96_retry_every_no_time.bogo", _S8 + "f97_wait_timeout_no_time.bogo"
F99 = _S8 + "f99_comment_between_sections.bogo"
_R79_HEAD = "79.1 point 3: a word of a header with no value after it gets words of its own"
_R79_COMMENT = "79.1: a comment line between the sections of a change is refused by the parser, as since part 2; 0.1.0 did not see the change block and passed the file to Python"
_R78_WATCH = "78.1: watch before a word of Python is a plain name; 0.1.0 read it as a watch statement"
V68 = "vscode.md:71"  # a block of a page: the page and the line where the block opens (68 until 0.2.0, part 4)
# The differences allowed, each by its case: (proof, program, line) -> its reason, with the section of
# DESIGN.md that allows it. Line 0 stands for a rule that is not tied to one line.
_NEW_WARNINGS = {("front", f"conformance/08_statements/{n}.bogo", line) for n, line in
                 (("f101_rollback_tab_warning", 17), ("f102_rollback_uneven_warning", 18),
                  ("f103_opener_sibling_warning", 16))}
# DESIGN.md 90.44 B13: change on ... as NAME (0.3.0, piece 2c-2). 0.1.0 wrote __bogo_change__(d as c), which
# Python refuses; the new front writes the form of B2.4, or refuses the header by B2.3.
_AS_WHY = ("90.44 B2: change on ... as NAME is written with __bogo_result__() first; 0.1.0 wrote "
           "__bogo_change__(d as c), which Python refuses")
_AS_REFUSED_WHY = ("90.44 B2.3: a refusal of as NAME in a change header, new in 0.3.0; 0.1.0 wrote "
                   "__bogo_change__(d as c) and left the refusal to Python")
_AS_BLOCK_WHY = "90.44 B2 and 76.15: the block under a header with as continued over lines is read as its block"
_AS_FMT_WHY = ("90.44 B2: a header with as is now read, so fmt tidies the program or refuses it with the words "
               "of the check; 0.1.0 refused it with Python's words")
_AS_REFUSED = {_S8 + n + ".bogo" for n in (
    "f109_change_as_words_after", "f110_change_as_no_plain_name", "f111_change_as_show", "f112_change_as_bogo_name",
    "f116_change_as_name_in_header", "f119_change_as_brackets_name_error", "f121_change_as_backslash_name_error")}
_AS_FIRST = {_S8 + n + ".bogo": line for n, line in (
    ("f106_change_as", 13), ("f107_change_as_revert_after", 13), ("f108_change_as_except", 14),
    ("f109_change_as_words_after", 11), ("f110_change_as_no_plain_name", 11), ("f111_change_as_show", 11),
    ("f112_change_as_bogo_name", 11), ("f113_change_as_in_retry", 12), ("f114_change_as_in_alert", 13),
    ("f115_change_as_in_on", 11), ("f116_change_as_name_in_header", 11), ("f117_change_as_dry", 11),
    ("f118_change_as_brackets_device_error", 12), ("f119_change_as_brackets_name_error", 11),
    ("f120_change_as_backslash_device_error", 12), ("f121_change_as_backslash_name_error", 11))}
_AS_ENTRIES: dict[tuple[str, str, int], str] = {
    **{("front", n, line): _AS_REFUSED_WHY if n in _AS_REFUSED else _AS_WHY for n, line in _AS_FIRST.items()},
    **{("front", _S8 + n + ".bogo", line): _AS_WHY if line == 13 else _AS_BLOCK_WHY
       for n in ("f118_change_as_brackets_device_error", "f120_change_as_backslash_device_error")
       for line in range(13, 20)},
    **{("fmt", n, line): _AS_FMT_WHY for n, line in _AS_FIRST.items()},
    ("front", "changes.md:717", 5): _AS_WHY,  # the block of the result of a change in docs/changes.md (it opened at line 697 until step 1i of 0.4.0, DESIGN.md 91.18)
    ("fmt", "changes.md:717", 5): _AS_FMT_WHY,
}
# DESIGN.md 91.20, P3-B1 and P3-B2: on syslog tcp (0.4.0, step 3b). 0.1.0 refused every on header with the
# word tcp ("on needs what to listen to, from whom, and a block"); the new front writes the form with "tcp", or
# refuses the header with words of its own.
_TCP_WHY = "91.20 P3-B1: on syslog tcp port N is a new form; 0.1.0 refused every on header with the word tcp"
_TCP_REFUSED_WHY = ("91.20 P3-B1 and P3-B2: a header with tcp and no port, or tcp after trap or netflow, is refused "
                    "with words of its own; 0.1.0 said on needs what to listen to")
_TCP_FMT_WHY = ("91.20 P3-B1: a header with tcp is now read, so fmt tidies the program or refuses it with the words "
                "of the check; 0.1.0 refused it with the words of on")
_TCP_FIRST = {_S8 + n + ".bogo": line for n, line in (
    ("f130_on_syslog_tcp", 15), ("f131_on_syslog_tcp_no_port", 9), ("f132_on_trap_netflow_tcp", 10),
    ("f133_on_udp_and_tcp_one_port", 14))}
_TCP_ENTRIES: dict[tuple[str, str, int], str] = {
    **{("front", n, line): _TCP_WHY if "f130" in n or "f133" in n else _TCP_REFUSED_WHY for n, line in _TCP_FIRST.items()},
    ("front", _S8 + "f132_on_trap_netflow_tcp.bogo", 13): _TCP_REFUSED_WHY,
    **{("fmt", n, line): _TCP_FMT_WHY for n, line in _TCP_FIRST.items()},
}
ALLOWED: dict[tuple[str, str, int], str] = {
    **_AS_ENTRIES,
    **_TCP_ENTRIES,
    # DESIGN.md 90.42 point 11: the warnings of the indentation of a change (0.3.0)
    ("front", "conformance/08_statements/f101_rollback_tab_warning.bogo", 17): "90.42 point 11: the warnings of the indentation of a change, new in 0.3.0; 0.1.0 had none",
    ("front", "conformance/08_statements/f102_rollback_uneven_warning.bogo", 18): "90.42 point 11: the warnings of the indentation of a change, new in 0.3.0; 0.1.0 had none",
    ("front", "conformance/08_statements/f103_opener_sibling_warning.bogo", 16): "90.42 point 11: the warnings of the indentation of a change, new in 0.3.0; 0.1.0 had none",
    ("front", L47, 10): "76.13 and 76.17: a prefix word in capital letters before a text; the reader of 0.1.0 "
                        "rewrote the address inside the text, the lexer reads nothing inside a text",
    ("front", L61, 13): "76.13, 76.17 and 76.18 point 8 (13.7 lifted): a minus that opens a line inside brackets "
                        "is a subtraction when a value stands before it",
    ("front", F66, 10): "76.15, 76.17 and 76.18 point 8 (13.2 lifted): a header continued over lines is one "
                        "header; 0.1.0 left its first line to Python",
    ("front", F66, 11): "76.15 and 76.17: the second line of that header",
    # No entry for the columns: the front keeps the columns of 0.1.0 everywhere, the quantity after a
    # subtraction too (76.18 point 4). The more exact place of 76.17 ruling 2 is the writer's own map,
    # which the messages take in part 6.
    # The same three cases seen through bogo fmt (ruled in 76.20): where 0.1.0 could not read the
    # program, fmt refused it with Python's words; the new fmt tidies it, or refuses in other words.
    ("fmt", L47, 10): "76.20: the capital prefix is still refused by Python, in other words of Python's",
    ("fmt", L61, 12): "76.20: the minus that opens a line inside brackets is now read, so fmt tidies the program",
    ("fmt", F66, 10): "76.20: the header over two lines is now read, so fmt tidies the program",
    ("shell", "*", 0): "76.19: the new shell holds a class to the rule of the body of a class (reference 5.2) "
                       "with the words a file gets; the shell of 0.1.0 took it (forgiven only when the input holds "
                       "a class and the new refusal opens with the words of 5.2.2)",
    ("front", A08, 17): _A08,
    ("front", A08, 18): _A08,
    ("front", A08, 19): _A08,
    ("front", A08, 20): _A08,
    ("front", A08, 21): _A08,
    ("front", A08, 22): _A08,
    ("front", L62, 11): _L62,
    ("front", F69, 13): _HEADER,
    ("front", F69, 14): _HEADER,
    ("front", F70, 13): _HEADER,
    ("front", F70, 14): _F70_14,
    ("front", F71, 12): _HEADER,
    ("front", F71, 13): _HEADER,
    ("front", F72, 12): _HEADER,
    ("front", F72, 13): _HEADER,
    ("front", F73, 11): _HEADER,
    ("front", F73, 12): _HEADER,
    ("front", F74, 11): _HEADER,
    ("front", F74, 12): _HEADER,
    ("front", F75, 8): _HEADER,
    ("front", F75, 9): _HEADER,
    ("front", F75, 10): _BLOCK,
    ("front", F76, 8): _HEADER,
    ("front", F76, 9): _HEADER,
    ("front", F76, 10): _BLOCK,
    ("front", F77, 12): _HEADER,
    ("front", F77, 13): _HEADER,
    ("front", F77, 14): _BLOCK,
    ("front", F77, 15): _BLOCK,
    ("front", F77, 16): _BLOCK,
    ("front", F77, 17): _BLOCK,
    ("front", F77, 18): _BLOCK,
    ("front", F77, 19): _BLOCK,
    ("front", F78, 12): _HEADER,
    ("front", F78, 13): _HEADER,
    ("front", F78, 14): _BLOCK,
    ("front", F78, 15): _BLOCK,
    ("front", F78, 16): _BLOCK,
    ("front", F78, 17): _BLOCK,
    ("front", F78, 18): _BLOCK,
    ("front", F78, 19): _BLOCK,
    ("front", F79, 13): _F79,
    ("front", F80, 12): _F80,
    ("front", F80, 13): _F80,
    ("front", F80, 14): _F80,
    ("front", F80, 15): _F80,
    ("front", F80, 16): _F80,
    ("front", F80, 17): _F80,
    ("front", F80, 18): _F80,
    ("fmt", A08, 16): "76.9 fault 1 and 76.20: the text holding change on is now left alone, so fmt tidies the "
                      "program; 0.1.0 rewrote the text and Python refused it",
    ("fmt", L62, 11): _NEW,
    ("fmt", F69, 13): _NEW,
    ("fmt", F70, 13): _NEW,
    ("fmt", F71, 13): _NEW,
    ("fmt", F72, 13): _NEW,
    ("fmt", F73, 11): _NEW,
    ("fmt", F74, 11): _NEW,
    ("fmt", F75, 8): _NEW,
    ("fmt", F76, 8): _NEW,
    ("fmt", F77, 12): _NEW,
    ("fmt", F78, 12): _NEW,
    ("fmt", F79, 13): _NEW,
    ("fmt", F80, 12): _NEW,
    **{("front", n, line): _PART5[n.startswith(_S8)] for n, line, _ in _P5_TEXT},
    **{("fmt", n, line): _P5_FMT[n.startswith(_S8)] for n, line, _ in _P5_FMT_READS},
    ("front", F85, 11): "76.21 B.3: parallel in a comprehension is a mistake of Bogolang's own; 0.1.0 left it to Python",
    **{("front", n, line): _PART6[0] for n, line, _ in _P6_TEXT},
    ("front", "*", 0): _PART6[1],
    ("columns", "*", 0): _PART6[1],
    ("front", F91, 16): "76.23 A: the else of a parallel loop gets a warning at the word else; 0.1.0 said nothing",
    **{("front", _S4 + n, line): _D2 for n, line in (
        ("l08_four_digits.bogo", 10), ("l09_prefix_33.bogo", 10), ("l18_mac_seven_pairs.bogo", 10),
        ("l69_looks_of_literals.bogo", 13), ("l69_looks_of_literals.bogo", 15))},
    **{("fmt", n, line): _P6_FMT[0] for n, line, _ in _P6_FMT_READS[:4]},
    **{("fmt", n, line): _P6_FMT[1] for n, line, _ in _P6_FMT_READS[4:]},
    ("front", F92, 13): "76.24 ruling 2 (fault 4): True, False and None are values, so the word after them is the word of the "
                        "header; 0.1.0 refused the line",
    # DESIGN.md 79.1 and 78.1: five new cases; the new words are in READS_79
    ("front", F95, 11): _R79_HEAD,
    ("front", F96, 11): _R79_HEAD + "; 0.1.0 left the line to Python",
    ("front", F97, 11): _R79_HEAD,
    ("front", F99, 17): _R79_COMMENT,
    ("fmt", F94, 0): _R78_WATCH + ", so fmt refused to tidy it; now it is tidied",
    ("fmt", F95, 11): _R79_HEAD + ", and fmt refuses with them",
    ("fmt", F96, 11): _R79_HEAD + ", and fmt refuses with them; 0.1.0 refused with Python's words",
    ("fmt", F97, 11): _R79_HEAD + ", and fmt refuses with them",
    ("fmt", F99, 12): _R79_COMMENT + ", and fmt refuses with them; 0.1.0 refused with Python's words",
    # DESIGN.md 87.18: the block of docs/vscode.md (87.17) shows a header over two lines, cut inside brackets
    ("front", V68, 2): _HEADER,
    ("front", V68, 3): _HEADER,
    ("fmt", V68, 3): _NEW,
    ("shell", V68, 2): "76.15 and 76.18 point 8 (13.2 lifted): the shell reads a header over lines as one header",
}

READS_P6: dict[tuple[str, str, int], str] = {("front", n, line): text for n, line, text in _P6_TEXT}
# the new words of each message D changed, at its case and line
READS_D: dict[tuple[str, str, int], str] = {
    ("front", _S4 + "l08_four_digits.bogo", 10): '"192.0.2.0001" looks like an address, but a number of it has four digits',
    ("front", _S4 + "l09_prefix_33.bogo", 10): "the prefix length /33 is out of range",
    ("front", _S4 + "l18_mac_seven_pairs.bogo", 10):
        '"00:1a:2b:3c:4d:5e:6f" looks like a MAC address, but a MAC is six pairs of two hex digits',
    ("front", _S4 + "l69_looks_of_literals.bogo", 13): "the prefix length /33 is out of range",
    ("front", _S4 + "l69_looks_of_literals.bogo", 15):
        '"00:1a:2b:3c:4d:5e:6f" looks like a MAC address, but a MAC is six pairs of two hex digits',
}

# the new words at each case of 79.1, and the new outcome of fmt there (78.1 for f94)
READS_79: dict[tuple[str, str, int], str] = {
    ("front", F95, 11): "watch needs a time after for",
    ("front", F96, 11): "retry needs a time after every",
    ("front", F97, 11): "wait until needs a time after timeout",
    ("front", F99, 17): "a change block holds only apply:, rollback: and verify:",
    ("fmt", F94, 0): "new ok",
    ("fmt", F95, 11): "new BogoError watch needs a time after for",
    ("fmt", F96, 11): "new BogoError retry needs a time after every",
    ("fmt", F97, 11): "new BogoError wait until needs a time after timeout",
    ("fmt", F99, 12): "new BogoError a change block holds only apply:, rollback: and verify:",
}

READS_P5: dict[tuple[str, str, int], str] = {
    **{("front", n, line): text for n, line, text in _P5_TEXT},
    **{("fmt", n, line): text for n, line, text in _P5_FMT_READS},
}

# What the new reading gives at each entry where the proof can say it: a text that a mismatch
# forgiven by that entry holds (the new written line, or the new outcome of fmt).
READS: dict[tuple[str, str, int], str] = {
    ("front", A08, 17): 'change on sw:',
    ("front", A08, 18): '    apply:',
    ("front", A08, 19): '        vlan 30',
    ("front", A08, 20): '    rollback:',
    ("front", A08, 21): '        no vlan 30"""',
    ("front", A08, 22): '        print(note)',
    ("front", L47, 10): '        a = IP"192.0.2.1"',
    ("front", L61, 13): '             -Gain(3, "dB"))',
    ("front", L62, 11): '        print(None -Gain(3, "dB"))',
    ("front", F66, 10): '        for n in __bogo_parallel__(((n) for n in [1, 2] if (n >',
    ("front", F66, 11): '                0)), 2):',
    ("front", F69, 13): '        for __bogo_try__ in __bogo_retry__(3, max(Duration(10, "ms"),',
    ("front", F69, 14): '                          Duration(5, "ms"))):',
    ("front", F70, 13): '        for __bogo_try__ in __bogo_retry__(3, \\',
    ("front", F70, 14): 'Duration(10, "ms")):',
    ("front", F71, 12): '        for n in ((n) for n in [1, 2,',
    ("front", F71, 13): '                  3] if n > 1):',
    ("front", F72, 12): '        for n in ((n) for n in [1, 2, 3] if \\',
    ("front", F72, 13): 'n > 1):',
    ("front", F73, 11): '        __bogo_wait__(lambda: ((1 <',
    ("front", F73, 12): '                    2)), Duration(1, "s"))',
    ("front", F74, 11): '        __bogo_wait__(lambda: (1 < 2), \\',
    ("front", F74, 12): 'Duration(1, "s"))',
    ("front", F75, 8): '    for d, config, show in __bogo_rule__("core switches", lambda d: ((d.role == "core"',
    ("front", F75, 9): '                                      and d.platform == "iosxe"))):',
    ("front", F75, 10): '        __bogo_expect__((config.has("service password-encryption")), "config.has(\\"service password-encryption\\")")',
    ("front", F76, 8): '    for d, config, show in __bogo_rule__("core switches", lambda d: (\\',
    ("front", F76, 9): 'd.role == "core")):',
    ("front", F76, 10): '        __bogo_expect__((config.has("service password-encryption")), "config.has(\\"service password-encryption\\")")',
    ("front", F77, 12): '        with __bogo_change__((sw',
    ("front", F77, 13): '                   ), Duration(5, "min")) as __bogo_c__:',
    ("front", F77, 14): '            __bogo_c__.section("apply")',
    ("front", F77, 15): '            __bogo_c__.line("vlan 30")',
    ("front", F77, 16): '            __bogo_c__.section("rollback")',
    ("front", F77, 17): '            __bogo_c__.line("no vlan 30")',
    ("front", F77, 18): '            __bogo_c__.section("verify")',
    ("front", F77, 19): '            __bogo_c__.check(lambda show: ("30" in show("vlan brief").text), "\\"30\\" in show(\\"vlan brief\\").text")',
    ("front", F78, 12): '        with __bogo_change__(sw, \\',
    ("front", F78, 13): 'Duration(5, "min")) as __bogo_c__:',
    ("front", F78, 14): '            __bogo_c__.section("apply")',
    ("front", F78, 15): '            __bogo_c__.line("vlan 30")',
    ("front", F78, 16): '            __bogo_c__.section("rollback")',
    ("front", F78, 17): '            __bogo_c__.line("no vlan 30")',
    ("front", F78, 18): '            __bogo_c__.section("verify")',
    ("front", F78, 19): '            __bogo_c__.check(lambda show: ("30" in show("vlan brief").text), "\\"30\\" in show(\\"vlan brief\\").text")',
    ("front", F79, 13): '        for __bogo_try__ in __bogo_retry__((3), Duration(10, "ms")):',
    ("front", F80, 12): '        with __bogo_change__(sw) as __bogo_c__:',
    ("front", F80, 13): '            __bogo_c__.section("apply")',
    ("front", F80, 14): '            __bogo_c__.line("vlan 30")',
    ("front", F80, 15): '            __bogo_c__.section("rollback")',
    ("front", F80, 16): '            __bogo_c__.line("no vlan 30")',
    ("front", F80, 17): '            __bogo_c__.section("verify")',
    ("front", F80, 18): '            __bogo_c__.check(lambda show: ("30" in show("vlan brief").text), "\\"30\\" in show(\\"vlan brief\\").text")',
    ("fmt", L61, 12): "new ok",
    ("fmt", A08, 16): "new ok",
    ("fmt", F66, 10): "new ok",
    ("fmt", L62, 11): "new ok",
    ("fmt", F69, 13): "new ok",
    ("fmt", F70, 13): "new ok",
    ("fmt", F71, 13): "new ok",
    ("fmt", F72, 13): "new ok",
    ("fmt", F73, 11): "new ok",
    ("fmt", F74, 11): "new ok",
    ("fmt", F75, 8): "new ok",
    ("fmt", F76, 8): "new ok",
    ("fmt", F77, 12): "new ok",
    ("fmt", F78, 12): "new ok",
    ("fmt", F79, 13): "new ok",
    ("fmt", F80, 12): "new ok",
    ("fmt", L47, 10): "new SyntaxError invalid syntax",
    **READS_P5,
    **READS_P6,
    **READS_D,
    **{("fmt", n, line): text for n, line, text in _P6_FMT_READS},
    **READS_79,
    ("front", V68, 2): 'for h in __bogo_parallel__(((h) for h in sorted(hosts,',
    ("front", V68, 3): '                reverse=True) if h != IP("192.0.2.2")), 2):',
    ("fmt", V68, 3): "new ok",
    ("shell", V68, 2): "new ok None",
}


# ------------------------------------------------------------------ the new code, found late

def _new(module: str) -> types.ModuleType:
    """The new module, imported when a proof runs: the able-to-fail tests do not need it."""
    return importlib.import_module(module)


# ------------------------------------------------------------------ the lines 0.1.0 rewrote as a whole
# Part 6 (DESIGN.md 76.23) took the table of columns and the set of lines rewritten as a whole out of the
# front: every place now comes from the writer's map. Which lines 0.1.0 rewrote as a whole is read here
# from the new tree, as the front of part 4 read it (the header of each statement of section 8, every line
# of a change or a rule block, the line of a header that has not its form), because 0.1.0 does not say
# it when it refuses a program.

Pos = tuple[int, int]


def rewritten(text: str) -> dict[int, list[tuple[Pos, Pos]]]:
    """Each line 0.1.0 rewrote as a whole -> the spans a place on it may hold: the header it belongs to,
    from its word to its colon (or its last token), or the line itself for a line of a block."""
    from bogolang.lexer import Token
    from bogolang.parser import parse
    from bogolang.tree import Statement, walk

    f = parse(text.replace("\r\n", "\n"))
    src = f.text.split("\n")
    out: dict[int, list[tuple[Pos, Pos]]] = {}

    def header(first: int) -> tuple[Token, Token]:
        k, end = first, f.tokens[first]
        while k < len(f.tokens) and f.tokens[k].kind != "newline":
            if f.tokens[k].kind not in ("comment", "nl"):
                end = f.tokens[k]
            k += 1
        return f.tokens[first], end

    def whole(n: int) -> None:
        s = src[n - 1].rstrip("\r")
        out.setdefault(n, []).append(((n, len(s) - len(s.lstrip())), (n, len(s))))

    for st in walk(f.body):
        if not isinstance(st, Statement):
            continue
        a, b = header(st.first)
        for n in range(a.line, b.end_line + 1):
            out.setdefault(n, []).append(((a.line, a.col), (b.end_line, b.end_col)))
        if st.kind in ("change", "rule"):
            for n in range(b.end_line + 1, len(src) + 1):
                s = src[n - 1].rstrip("\r")
                if s.strip() and len(s) - len(s.lstrip()) <= st.col:
                    break
                if s.strip() and not (st.kind == "rule" and s.strip().startswith("#")):
                    whole(n)
    for e in f.errors:
        if e.origin == "header":
            whole(e.line)
    return out


def _inside(spans: list[tuple[Pos, Pos]], a: Pos, b: Pos) -> bool:
    return any(lo <= a and b <= hi for lo, hi in spans)




# ------------------------------------------------------------------ the tally and the table

@dataclass
class Miss:
    proof: str
    name: str
    line: int
    detail: str  # empty for a private program
    rule: str = ""  # "*" when only a rule of the table can forgive it (the subtraction, the class body)


@dataclass
class Tally:
    programs: int = 0
    compared: int = 0
    items: int = 0  # mistakes, columns or shell lines, as the proof counts them
    lines: int = 0
    misses: list[Miss] = field(default_factory=list)


def _forgive(proof: str, t: Tally, names: set[str]) -> tuple[list[Miss], list[str]]:
    """(the mismatches left, the entries used)."""
    left: list[Miss] = []
    used: set[tuple[str, str, int]] = set()
    details: dict[tuple[str, str, int], list[str]] = {}
    for m in t.misses:
        key = (proof, "*", 0) if m.rule == "*" else (proof, m.name, m.line)
        if key in ALLOWED:
            used.add(key)
            details.setdefault(key, []).append(m.detail)
        else:
            left.append(m)
    unused = [f"{k}: {v}" for k, v in ALLOWED.items()
              if k[0] == proof and k not in used and (k[1] in names or (k[1] == "*" and proof != "shell"))]
    # an entry used must also show the new reading it states (READS); a private program shows no text
    for k in sorted(used & READS.keys()):
        # a written line is shown as "new   'text'"; the words of a mistake of part 6 as they are
        want = (READS[k] if k in READS_D or k in READS_79 else f"new   {READS[k]!r}") if proof == "front" else READS[k]
        if any(d for d in details[k]) and not any(want in d for d in details[k]):
            unused.append(f"{k}: the new reading is not {want!r}")
    return left, [f"{k[1]}:{k[2]}" for k in sorted(used)] + [f"UNUSED {u}" for u in unused]


def _report(proof: str, what: str, t: Tally, names: set[str], took: float, rule_corpus: bool = True) -> None:
    left, used = _forgive(proof, t, names)
    if not rule_corpus:  # a rule entry ("*") is checked for use only where it is said to be met
        used = [u for u in used if not u.startswith("UNUSED ('" + proof + "', '*'")]
    print(f"\n{proof} on {what}: {t.programs} programs, {t.compared} compared, {t.items} items, {t.lines} lines, "
          f"{len(t.misses)} mismatches, {len(left)} not allowed, in {took:.1f} s; allowed used: {used}")
    unused = [u for u in used if u.startswith("UNUSED")]
    bad = [f"{m.name}:{m.line}: {m.detail}" for m in left] + unused
    assert not bad, f"{len(bad)} mismatches, the first 40:\n" + "\n".join(bad[:40])


def _outcome(fn: Callable[..., Any], *args: Any) -> tuple[str, Any]:
    try:
        return "ok", fn(*args)
    except BogoError as e:
        return "BogoError", e
    except Exception as e:  # a crash of either side is an outcome to compare, not a failure of the proof
        return type(e).__name__, e


_FIELDS = ("path", "line", "col", "end_col", "level", "message", "hint")


def _diag(d: Any) -> tuple[Any, ...]:
    return tuple(getattr(d, f, None) for f in _FIELDS)


def _show(d: tuple[Any, ...], private: bool) -> str:
    return f"{d[1]}:{d[2]}-{d[3]} {d[4]}" + ("" if private else f" {d[5]!r} hint {d[6]!r}")


# ------------------------------------------------------------------ 1. the same front

def _same(x: tuple[Any, ...] | None, y: tuple[Any, ...] | None, whole: set[int], src: list[str]) -> str:
    """'' when two mistakes are the same, '*' when they differ only by the place of the quantity after a
    subtraction (76.17 ruling 2, 76.23 C.5), else 'no'. The columns count only on a line 0.1.0 did not
    rewrite as a whole (76.23, P6)."""
    if x is None or y is None:
        return "no"
    if x[1] in whole:
        return "" if (x[0], x[1], x[4], x[5], x[6]) == (y[0], y[1], y[4], y[5], y[6]) else "no"
    if x == y:
        return ""
    if x[:2] + x[3:] == y[:2] + y[3:] and _subtraction(src[x[1] - 1], x[2] - 1, y[2] - 1):
        return "*"
    return "no"


def prove_front(programs: list[tuple[str, str]], old: Callable[..., Any], new: Callable[..., Any],
                lines: Callable[[str], set[int]] = lambda s: set(rewritten(s)), private: bool = False) -> Tally:
    """lines: the lines 0.1.0 rewrote as a whole in a text."""
    t = Tally()
    for name, text in programs:
        t.programs += 1
        whole = lines(text)
        src = text.replace("\r\n", "\n").split("\n")
        for edition in (None, oracle_reader.NEWEST):
            tag = "" if edition is None else " (project edition given)"
            a, b = _outcome(old, _P, text, edition), _outcome(new, _P, text, edition)
            t.compared += 1

            def miss(line: int, detail: str, rule: str = "") -> None:
                t.misses.append(Miss("front", name, line, "" if private else detail + tag, rule))

            if a[0] != b[0]:
                where = a[1].diags[0].line if a[0] == "BogoError" else (b[1].diags[0].line if b[0] == "BogoError" else 0)
                miss(where, f"0.1.0 gives {a[0]}, the new front {b[0]}" + ("" if private else f": {a[1]!s:.80} / {b[1]!s:.80}"))
                continue
            if a[0] == "BogoError":
                da, db = [_diag(d) for d in a[1].diags], [_diag(d) for d in b[1].diags]
                t.items += len(da)
                for i in range(max(len(da), len(db))):
                    x, y = (da[i] if i < len(da) else None), (db[i] if i < len(db) else None)
                    same = _same(x, y, whole, src)
                    if same:
                        miss((x or y)[1], f"mistake {i + 1}: 0.1.0 {_show(x, private) if x else 'none'}, "
                                          f"new {_show(y, private) if y else 'none'}", "*" if same == "*" else "")
                continue
            if a[0] != "ok":
                if str(a[1]) != str(b[1]):
                    miss(0, f"both crash, with other words: {a[1]!s:.80} / {b[1]!s:.80}")
                continue
            sa, sb = a[1], b[1]
            la, lb = sa.text.split("\n"), sb.text.split("\n")
            t.lines += len(la)
            if len(la) != len(lb):
                miss(0, f"{len(la)} lines in 0.1.0, {len(lb)} in the new text")
            for n, (x, y) in enumerate(zip(la, lb), 1):
                if x != y:
                    miss(n, f"the text differs:\n    0.1.0 {x!r}\n    new   {y!r}")
            if sa.edition != sb.edition:
                miss(0, f"edition {sa.edition!r} in 0.1.0, {sb.edition!r} new")
            wa, wb = [_diag(d) for d in sa.warnings], [_diag(d) for d in getattr(sb, "warnings", [])]
            t.items += len(wa)
            if len(wa) != len(wb) or any(_same(x, y, whole, src) for x, y in zip(wa, wb)):
                miss((wa or wb)[0][1], f"warnings: 0.1.0 {[_show(w, private) for w in wa]}, new {[_show(w, private) for w in wb]}")
    return t


# ------------------------------------------------------------------ 2. the places (P6, DESIGN.md 76.23)

def _statement_ends(text: str) -> dict[int, int]:
    """Each line -> the last line of the logical line it belongs to, from the tokens of the new parser."""
    from bogolang.parser import parse

    out: dict[int, int] = {}
    start = 0
    for t in parse(text.replace("\r\n", "\n")).tokens:
        if t.kind == "device":
            out[t.line] = t.line
        elif t.kind == "newline":
            for n in range(start or t.line, t.line + 1):
                out[n] = t.line
            start = 0
        elif not start and t.kind not in ("nl", "comment", "indent", "dedent", "endmarker"):
            start = t.line
    return out


def _all_diags(text: str) -> list[Any]:
    """Every mistake and warning the check gives a program before the type check: the front's, Python's
    syntax error, and Bogolang's own rules on the written Python. No mypy here."""
    import ast
    import warnings

    from bogolang import checker

    reader = _new("bogolang.reader")
    try:
        src = reader.source_of(_P, text)
    except BogoError as e:
        return list(e.diags)
    found = list(src.warnings)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(src.text)
    except SyntaxError as e:
        return found + [checker._syntax(_P, src, e)]
    return found + checker._rules(_P, tree, src) + checker._main_mistakes(_P, tree, src)


def prove_places(programs: list[tuple[str, str]], diags: Callable[[str], list[Any]] = _all_diags,
                 private: bool = False) -> Tally:
    """The text under the place: every place lies in the file, starts before it ends, never runs past the
    end of a line, and stays on the lines of its statement."""
    t = Tally()
    for name, text in programs:
        t.programs += 1
        t.compared += 1
        src = text.replace("\r\n", "\n").split("\n")
        ends = _statement_ends(text)
        for d in diags(text):
            t.items += 1
            el = getattr(d, "end_line", d.line)
            bad = ""
            if not (1 <= d.line <= el <= len(src)):
                bad = "lies outside the file"
            elif not src[d.line - 1] and (d.col, d.end_col, el) == (1, 1, d.line):
                pass  # a message about the whole file on an empty first line: the line itself, it has no sign
            elif d.col < 1 or d.end_col > len(src[el - 1]) or (d.line == el and d.end_col < d.col):
                bad = "runs past the end of its line, or ends before it starts"
            elif src[d.line - 1] and d.col > len(src[d.line - 1]):
                bad = "starts past the end of its line"
            elif el > ends.get(d.line, d.line):
                bad = "runs past the lines of its statement"
            if bad:
                under = src[d.line - 1][d.col - 1:d.end_col] if d.line == el and d.line <= len(src) else ""
                t.misses.append(Miss("places", name, d.line, "" if private else
                                     f"{d.line}:{d.col}-{el}:{d.end_col} {bad}: {d.message!r} under {under!r}"))
    return t


def prove_columns(programs: list[tuple[str, str]], new: Callable[..., Any],
                  place_of: Callable[[Any, int, int], tuple[Pos, Pos]], private: bool = False) -> Tally:
    """Against 0.1.0, on every column of every line both write alike: on a line 0.1.0 did not rewrite,
    the start of the place is 0.1.0's column, but for the quantity after a subtraction; on a line it
    rewrote, the place lies inside the header of that line or an expression of it, or inside the line of
    a block."""
    t = Tally()
    for name, text in programs:
        t.programs += 1
        a, b = _outcome(oracle_reader.source_of, _P, text, None), _outcome(new, _P, text, None)
        if a[0] != "ok" or b[0] != "ok":
            continue  # proof 1 says what differs there
        t.compared += 1
        src = text.replace("\r\n", "\n").split("\n")
        whole = rewritten(text)
        for n, (line, other) in enumerate(zip(a[1].text.split("\n"), b[1].text.split("\n")), 1):
            if line != other:
                continue  # a line written otherwise is a mismatch of proof 1
            t.lines += 1
            edits = a[1].edits.get(n, [])
            # every column of the line; one past its end the place is made one sign wide on the last
            # sign (it is never empty, 76.23 C.8), so it is not 0.1.0's column there
            for col in range(len(line)):
                t.items += 1
                start, end = place_of(b[1], n, col)
                if n in whole:
                    s = src[n - 1]
                    indent = ((n, 0), (n, len(s) - len(s.lstrip())))  # the indentation, copied as it is
                    if not _inside(whole[n] + [indent], start, end):
                        t.misses.append(Miss("columns", name, n, "" if private else
                                             f"on a line rewritten as a whole, col {col}: the place {start}-{end} "
                                             f"is not inside its header or its line, in {line!r}"))
                    continue
                want = oracle_reader.source_col(edits, col)
                if start == (n, want):
                    continue
                edit = next((e for e in edits if e[2] <= col < e[3]), None)
                rule = "*" if (start[0] == n and edit is not None and line[edit[2]] == "-"
                               and _subtraction(src[n - 1], want, start[1])) else ""
                t.misses.append(Miss("columns", name, n, f"col {col}: 0.1.0 {want}, new {start}"
                                     + ("" if private else f" in {line!r}"), rule))
    return t


def _place(src: Any, line: int, col: int) -> tuple[Pos, Pos]:
    p = src.place(line, col)
    return (p.line, p.col), (p.end_line, p.end_col)


# ------------------------------------------------------------------ 3. the same fmt

def _first_diff(x: str, y: str) -> int:
    xs, ys = x.split("\n"), y.split("\n")
    return next((i + 1 for i, (p, q) in enumerate(zip(xs, ys)) if p != q), min(len(xs), len(ys)) + 1)


def prove_fmt(programs: list[tuple[str, str]], old: Callable[..., Any], new: Callable[..., Any],
              private: bool = False) -> Tally:
    t = Tally()
    for name, text in programs:
        t.programs += 1
        a, b = _outcome(old, _P, text), _outcome(new, _P, text)
        t.compared += 1
        if a[0] == b[0] == "ok":
            t.items += 1
            if a[1] != b[1]:
                n = _first_diff(a[1], b[1])
                t.misses.append(Miss("fmt", name, n, "" if private else
                                     f"the tidied text differs from line {n}:\n    0.1.0 {a[1].split(chr(10))[n - 1:n]!r}"
                                     f"\n    new   {b[1].split(chr(10))[n - 1:n]!r}"))
        elif a[0] != b[0] or str(a[1]) != str(b[1]):
            line = next((x[1].diags[0].line if x[0] == "BogoError" else x[1].lineno for x in (a, b)
                         if x[0] == "BogoError" or isinstance(x[1], SyntaxError)), 0) or 0
            t.misses.append(Miss("fmt", name, line, "" if private else
                                 f"0.1.0 {a[0]} {str(a[1]) if a[0] != 'ok' else '(text)'!s:.120}, "
                                 f"new {b[0]} {str(b[1]) if b[0] != 'ok' else '(text)'!s:.120}"))
    return t


# ------------------------------------------------------------------ 4. the same shell

NAMES = {"ping", "show"}  # the names the translate tests of test_tools_independent give

# Every line the existing shell tests give (tests/test_tools_independent.py, test_wrong_kind_independent.py),
# with their addresses moved to the ranges kept for documents, and the texts the shell builds from
# lines pushed one after the other. Then three of this proof, for 76.19.
SHELL_LINES: list[str] = [
    "x = 192.0.2.1", "t = 5min", "ping 192.0.2.1", 'show d, "show version"',
    "ping(x)", "ping - 1", "ping = 3", "ping", "show", "ping.count", "ping, show", "foo x",
    "for i in range(3):", "x = (1,", "if True:\n    x = 1", 's = """abc', "for i in range(3):\n    print(i)\n",
    "change on d:", "change on d revert_after 5min:", "if True:\n    change on d:\n",
    "for d in devs:\n    change on d:\n        apply:\n            interface Gi1\n        rollback:\n"
    "            no interface Gi1\n\n",
    "d = 5parsecs", "x = 198.51.100.0/24", "x.size", "y = 5", "y + 1", "a = 3dB", "-20dBm + a", "-20dBm + 3dB",
    "for i in range(3):\n    print(i * 10)", "for i in range(3):\n    print(i * 10)\n", "d = 1", "d + 1",
    "ran = []", "if True:", "if True:\n    ran.append(1)", "if True:\n    ran.append(1)\n    change on d:",
    "if True:\n    ran.append(1)\n    change on d:\n        apply:\n            interface Gi1\n        rollback:\n"
    "            no interface Gi1\n", "ran", "exit()", "quit()", "None", "x = None", "x", "1 / 0",
    "from dataclasses import dataclass", "@dataclass", "@dataclass\nclass Port:",
    "@dataclass\nclass Port:\n    port_name: str\n    speed_mbps: int\n",
    'rows = [Port("Gi1", 1000), Port("Gi2", 100)]', "rows", "retry 2 every 0s:",
    'retry 2 every 0s:\n    print("done once")\n', "for x in [1, 2, 3] where x > 1:",
    "for x in [1, 2, 3] where x > 1:\n    print(x)\n", "IP", "Device", 'now "UTC"', "198.51.100.0/24", "_.size",
    "print(1Mbps + 1MB)", "print(10dBm + 10dBm)", "print(1Gbps + 500Mbps)",
    # 76.19: a class with a loose statement in its body; the same class written rightly; loose lines at the top
    "class Box:\n    size: int = 3\n    print(size)\n",
    "class Box:\n    size: int = 3\n\n    def show(self) -> None:\n        print(self.size)\n",
    "n: int = 4\nprint(n * 2)\n",
]


@lru_cache(maxsize=1)
def prelude_functions() -> frozenset[str]:
    """The names the real shell leaves brackets out after, found as Shell.__init__ finds them."""
    names: dict[str, object] = {"__name__": "__main__"}
    exec("from bogolang.prelude import *", names)
    return frozenset(n for n, v in names.items() if callable(v) and not isinstance(v, type) and not n.startswith("_"))


def logical_lines(text: str) -> list[tuple[int, str]]:
    """Each logical line of a program, taken alone: (its first line, its text without its indent).
    The ranges are read from the Python 0.1.0 writes, which keeps the lines of the source; when 0.1.0
    refuses the program, each line is taken alone."""
    src = text.replace("\r\n", "\n").split("\n")
    ranges: list[tuple[int, int]] = []
    try:
        py = oracle_reader.source_of(_P, text, None).text
        start = 0
        for tok in tokenize.generate_tokens(io.StringIO(py).readline):
            if tok.type == tokenize.NEWLINE:
                if start:
                    ranges.append((start, tok.start[0]))
                start = 0
            elif not start and tok.type not in (tokenize.NL, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT,
                                                tokenize.ENDMARKER):
                start = tok.start[0]
    except (BogoError, tokenize.TokenError, SyntaxError):
        ranges = [(i, i) for i, s in enumerate(src, 1) if s.strip() and not s.strip().startswith("#")]
    out: list[tuple[int, str]] = []
    for a, b in ranges:
        piece = src[a - 1:b]
        pad = piece[0][:len(piece[0]) - len(piece[0].lstrip())]
        out.append((a, "\n".join(x[len(pad):] if x.startswith(pad) else x.lstrip() for x in piece)))
    return out


def prove_shell(entries: list[tuple[str, int, str]], old: Callable[..., Any], new: Callable[..., Any],
                private: bool = False) -> Tally:
    """entries: (program, line, shell text)."""
    t = Tally()
    t.programs = len({e[0] for e in entries})
    for name, n, line in entries:
        for names in (set(NAMES), set(prelude_functions())):
            t.items += 1
            a, b = _outcome(old, line, names), _outcome(new, line, names)
            if a[0] == b[0] and (a[1] == b[1] if a[0] == "ok" else str(a[1]) == str(b[1])):
                continue
            klass = any(x.lstrip().startswith("class ") for x in line.split("\n"))
            rule = "*" if klass and b[0] == "ValueError" and str(b[1]).startswith(CLASS_BODY) else ""
            t.misses.append(Miss("shell", name, n, "" if private else
                                 f"{line!r} with {len(names)} names: 0.1.0 {a[0]} {a[1]!s:.100}, new {b[0]} {b[1]!s:.100}",
                                 rule))
    t.compared = t.items
    return t


def _shell_entries(programs: list[tuple[str, str]]) -> list[tuple[str, int, str]]:
    return [(name, n, line) for name, text in programs for n, line in logical_lines(text)]


# ------------------------------------------------------------------ the corpora

def _corpus(which: str) -> tuple[list[tuple[str, str]], bool]:
    if which == "conformance":
        return _files(REPO / "conformance"), False
    if which == "examples":
        return _files(REPO / "examples"), False
    if which == "pages":
        return blocks(False), False
    folder = os.environ.get("BOGO_EXTRA_PROGRAMS")
    if not folder:
        pytest.skip("BOGO_EXTRA_PROGRAMS is not set")
    return _files(Path(folder)), True


CORPORA = ["conformance", "examples", "pages", "more"]
MINIMUM = {"conformance": 250, "examples": 13, "pages": 40, "more": 1}


@pytest.mark.parametrize("which", CORPORA)
def test_the_same_front(which: str) -> None:
    programs, private = _corpus(which)
    began = time.perf_counter()
    t = prove_front(programs, oracle_reader.source_of, _new("bogolang.reader").source_of, private=private)
    assert t.programs >= MINIMUM[which]
    _report("front", which, t, {n for n, _ in programs}, time.perf_counter() - began, which == "conformance")


@pytest.mark.parametrize("which", CORPORA)
def test_the_text_under_the_place(which: str) -> None:
    programs, private = _corpus(which)
    began = time.perf_counter()
    t = prove_places(programs, private=private)
    assert t.programs >= MINIMUM[which]
    _report("places", which, t, {n for n, _ in programs}, time.perf_counter() - began)


@pytest.mark.parametrize("which", CORPORA)
def test_the_columns_against_0_1_0(which: str) -> None:
    programs, private = _corpus(which)
    began = time.perf_counter()
    t = prove_columns(programs, _new("bogolang.reader").source_of, _place, private)
    assert t.compared >= MINIMUM[which] // 2, t
    _report("columns", which, t, {n for n, _ in programs}, time.perf_counter() - began, which == "conformance")


@pytest.mark.parametrize("which", CORPORA)
def test_the_same_fmt(which: str) -> None:
    programs, private = _corpus(which)
    began = time.perf_counter()
    t = prove_fmt(programs, oracle_fmt.tidy, _new("bogolang.fmt").tidy, private)
    _report("fmt", which, t, {n for n, _ in programs}, time.perf_counter() - began)


def test_the_same_shell_on_the_lines_of_the_shell_tests() -> None:
    began = time.perf_counter()
    t = prove_shell([("shell tests", i, s) for i, s in enumerate(SHELL_LINES, 1)],
                    oracle_shell.translate, _new("bogolang.shell").translate)
    left, used = _forgive("shell", t, set())
    # the class-body entry is met here, by the inputs of 76.19
    used = [u for u in used if not u.startswith("UNUSED")]
    if not any(m.rule == "*" for m in t.misses):
        used.append("UNUSED ('shell', '*', 0): no input showed the refusal of a class body")
    print(f"\nshell on the shell tests: {len(SHELL_LINES)} inputs, {t.items} translations, {len(t.misses)} mismatches, "
          f"{len(left)} not allowed, in {time.perf_counter() - began:.1f} s; allowed used: {used}")
    bad = [f"{m.name}:{m.line}: {m.detail}" for m in left] + [u for u in used if u.startswith("UNUSED")]
    assert not bad, f"{len(bad)} mismatches, the first 40:\n" + "\n".join(bad[:40])


@pytest.mark.parametrize("which", ["examples", "pages"])
def test_the_same_shell_on_each_logical_line(which: str) -> None:
    programs, private = _corpus(which)
    began = time.perf_counter()
    entries = _shell_entries(programs)
    t = prove_shell(entries, oracle_shell.translate, _new("bogolang.shell").translate, private)
    assert len(entries) > 100
    _report("shell", which, t, {n for n, _ in programs}, time.perf_counter() - began, rule_corpus=False)


# ------------------------------------------------------------------ 5. the table itself

def test_every_entry_of_the_table_quotes_its_section() -> None:
    checked = {n for n, _ in blocks(False)}  # a block of a page, named as the corpus pages names it
    for key, reason in ALLOWED.items():
        # the parser (76), or a difference ruled after it (78.1, 79.1)
        assert key[0] in ("front", "columns", "places", "fmt", "shell"), key
        # 90.42: only the three warnings of the indentation of a change (0.3.0) cite it; 90.44: only the
        # headers with as of piece 2c-2 (B13); 91.20: only the headers with tcp of step 3b of 0.4.0
        cites = (("76.", "78.1", "79.1", "90.42") if key in _NEW_WARNINGS else
                 ("76.", "78.1", "79.1", "90.44") if key in _AS_ENTRIES else
                 ("76.", "78.1", "79.1", "91.20") if key in _TCP_ENTRIES else ("76.", "78.1", "79.1"))
        assert any(s in reason for s in cites), key
        page = re.fullmatch(r"([^/:]+\.md):\d+", key[1])
        if page:  # DESIGN.md 87.18: the page exists and a checked bogo block opens at that line of it
            assert (REPO / "docs" / page[1]).is_file() and key[1] in checked, key
        elif key[1] != "*":
            assert (REPO / key[1]).is_file(), key


def test_every_reading_belongs_to_an_entry() -> None:
    assert READS.keys() <= ALLOWED.keys(), READS.keys() - ALLOWED.keys()


def test_a_reading_not_met_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(READS, ("front", L62, 11), "something else")
    t = Tally(misses=[Miss("front", L62, 11, "the text differs:\n    0.1.0 'a'\n    new   'b'")])
    with pytest.raises(AssertionError, match="the new reading is not"):
        _report("front", "a test", t, {L62}, 0.0)


def test_an_unused_entry_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(ALLOWED, ("front", "conformance/x.bogo", 1), "76.0: forgives nothing")
    with pytest.raises(AssertionError, match="UNUSED"):
        _report("front", "a test", Tally(), {"conformance/x.bogo"}, 0.0)


# ------------------------------------------------------------------ 6. the proofs can fail

def _copy(module: str, monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """A second copy of an oracle module, to be patched without touching the one the proofs use."""
    spec = importlib.util.spec_from_file_location(module + "_wrong", TESTS / f"{module}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, mod.__name__, mod)
    spec.loader.exec_module(mod)
    return mod


def test_the_front_proof_can_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    programs = _files(REPO / "conformance")
    same = prove_front(programs, oracle_reader.source_of, oracle_reader.source_of)
    assert not same.misses, same.misses[:3]
    wrong = _copy("oracle_reader", monkeypatch)
    wrong._UNARY_BEFORE = set()  # a minus after ( or = is then never a sign
    t = prove_front(programs, oracle_reader.source_of, wrong.source_of)
    assert len(t.misses) > 3, t.misses


def test_the_front_proof_sees_a_column_moved_on_a_line_not_rewritten() -> None:
    text = "edition 2027\nx = 5xyz\n"
    a = oracle_reader.source_of

    def moved(path: Path, raw: str, edition: str | None) -> Any:
        try:
            return a(path, raw, edition)
        except BogoError as e:
            d = e.diags[0]
            raise BogoError([type(d)(d.path, d.line, d.col + 1, d.end_col, d.level, d.message, d.hint)])

    assert not prove_front([("x.bogo", text)], a, a).misses
    assert len(prove_front([("x.bogo", text)], a, moved).misses) == 2  # with and without the project edition


def test_the_lines_read_from_the_tree_hold_every_line_0_1_0_rewrote() -> None:
    # the proofs take the lines 0.1.0 rewrote as a whole from the tree; where 0.1.0 reads the program it
    # says them itself, and each must be there, but for the text of a08 that 0.1.0 rewrote by fault (76.9)
    # and the headers with as that the new front refuses (90.44 B2.3): they open no change block
    missing = []
    for name, text in _files(REPO / "conformance") + _files(REPO / "examples") + blocks(False):
        old = _outcome(oracle_reader.source_of, _P, text, None)
        if old[0] == "ok" and name != A08 and name not in _AS_REFUSED:
            missing += [f"{name}:{n}" for n in sorted(set(old[1].coarse) - set(rewritten(text)))]
    assert not missing, missing[:20]


def test_the_places_proof_can_fail() -> None:
    programs = _files(REPO / "conformance")
    same = prove_places(programs)
    assert not same.misses and same.items > 100, same.misses[:3]

    def wrong(text: str) -> list[Any]:  # every place one sign past the end of its line
        return [type(d)(d.path, d.line, d.col, len(text.split("\n")[d.line - 1]) + 1, d.level, d.message)
                for d in _all_diags(text)]

    t = prove_places(programs, wrong)
    assert len(t.misses) > 50, t.misses[:3]


def test_the_columns_proof_can_fail() -> None:
    programs = _files(REPO / "examples")
    new = _new("bogolang.reader").source_of
    same = prove_columns(programs, new, _place)
    assert not same.misses and same.items > 1000, same.misses[:3]

    def moved(src: Any, line: int, col: int) -> tuple[Pos, Pos]:
        (a, b), end = _place(src, line, col)
        return (a, b + 1), end

    t = prove_columns(programs, new, moved)
    assert len([m for m in t.misses if not m.rule]) > 10, t.misses[:3]

    def far(src: Any, line: int, col: int) -> tuple[Pos, Pos]:  # past the end of every line
        return (line, 999), (line, 1000)

    t = prove_columns(programs, new, far)
    assert len([m for m in t.misses if "rewritten as a whole" in m.detail]) > 10, t.misses[:3]


def test_the_fmt_proof_can_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    programs = _files(REPO / "examples")
    same = prove_fmt(programs, oracle_fmt.tidy, oracle_fmt.tidy)
    assert not same.misses, same.misses[:3]
    wrong = _copy("oracle_fmt", monkeypatch)
    wrong.WIDTH = 40  # Black then breaks the lines elsewhere
    t = prove_fmt(programs, oracle_fmt.tidy, wrong.tidy)
    assert len(t.misses) > 3, t.misses


def test_the_shell_proof_can_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = [("shell tests", i, s) for i, s in enumerate(SHELL_LINES, 1)]
    same = prove_shell(entries, oracle_shell.translate, oracle_shell.translate)
    assert not same.misses, same.misses[:3]
    wrong = _copy("oracle_shell", monkeypatch)
    wrong.NO_CHANGE = "Other words."
    t = prove_shell(entries, oracle_shell.translate, wrong.translate)
    assert len(t.misses) >= 8 and not any(m.rule for m in t.misses), t.misses
