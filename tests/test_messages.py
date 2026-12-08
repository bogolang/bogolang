"""DESIGN.md 68.2: the messages of the type check in Bogolang's own words.

Each translated class has its exact message (and hint) here, from a real check where it costs
little, and from _plain directly for the rest. A message the translation does not know passes
through with clean type names. The translation never moves a message, drops one or changes its level,
but in one case: a condition or a test of a statement of section 8 that is not a bool is said once,
on the condition itself (the type checker says it twice, once of a method nobody wrote).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from conftest import in_main, make_build, show

from bogolang import checker
from bogolang.checker import Build, _plain, _plain_note

FORBIDDEN = ("incompatible", "Incompatible", "overload variant", "expression", "Expression",
             "Callable[[", "Union", "bogolang.", "builtins.")


def said(b: Build, line: int) -> list[tuple[str, str]]:
    return [(d.message, d.hint) for d in b.diags if d.line == line and d.level == "error"]


# body line k is program line k + 4 (in_main)
CALLS = """\
n: int = ping(192.0.2.1)
a: IP = "192.0.2.1"
r: PingResult = ping(192.0.2.1, timeout=2)
x: list[LogEvent] = logs("r1")
ok: bool = tcping(192.0.2.1)
ok2: bool = tcping(192.0.2.1, 22, 2s, 5)
r2: PingResult = ping(192.0.2.1, cnt=3)
d: Device = Device(name="r1")
y: int = countt
r3: PingResult = ping(192.0.2.1, source="192.0.2.2")
f: bool = tcping
q: int = None
"""

VALUES = """\
r: PingResult = ping(192.0.2.1)
print(r.recieved)
print(r.avg > 5ms)
z: Duration = r.avg + 5ms
xs: list[int] | None = None if len(args) > 5 else [1]
print(xs[0])
print(len(xs))
for i in xs:
    pass
n: int = 5
print(n())
print(IP.nothing)
print(r.lost)
"""


def test_assignments_and_calls(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(CALLS)})
    assert said(b, 5) == [("this value is a PingResult, but the variable is declared as int", "")], show(b)
    assert said(b, 6) == [("this value is a str, but the variable is declared as IP",
                           "Write it without quotes, for example 192.0.2.1.")], show(b)
    assert said(b, 7) == [("ping() wants a Duration for timeout, got a number with no unit",
                           "Write the unit, for example 2s.")], show(b)
    assert said(b, 8) == [("logs() wants a Device for argument 1, got a str", "")], show(b)
    assert said(b, 9) == [("tcping() needs a value for port", "")], show(b)
    assert said(b, 10) == [("tcping() is given too many values", "")], show(b)
    assert said(b, 11) == [("ping() has no parameter named cnt", "To see what ping takes:  bogo doc ping")], show(b)
    assert said(b, 12) == [("Device() needs a value for ip", "To see what Device takes:  bogo doc Device")], show(b)
    assert said(b, 13) == [("the name countt is not known here", "")], show(b)
    assert said(b, 14) == [("ping() wants an IP for source, got a str",
                            "Write it without quotes, for example 192.0.2.1.")], show(b)
    assert said(b, 15) == [("this is a function, not its result", "Call it: add the brackets and what it needs.")], show(b)
    assert said(b, 16) == [("None cannot be put in a variable declared as int",
                            "If it may be empty, declare it as  int | None")], show(b)


def test_values_that_may_be_none_and_missing_names(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(VALUES)})
    test = "Test it first, for example:  if x is not None:"
    assert said(b, 6) == [("PingResult has no .recieved", "Did you mean .received?")], show(b)
    assert said(b, 7) == [("cannot compare a value that may be None",
                           "Test it first, for example:  if x is not None and x <= limit\n"
                           "The left side is Duration or None.")], show(b)
    # DESIGN.md 87.14: the hint names the value that may be None
    assert said(b, 8) == [("cannot use + with a value that may be None",
                           test.replace(" x ", " r.avg ") + "\nThe left side is Duration or None.")], show(b)
    test = test.replace(" x ", " xs ")
    assert said(b, 10) == [("cannot use [ ] on a value that may be None", test)], show(b)
    assert said(b, 11) == [("len() cannot take a value that may be None for argument 1", test)], show(b)
    assert said(b, 12) == [("a for loop cannot go through a value that may be None", test)], show(b)
    assert said(b, 15) == [("an int cannot be called", "Only a function or a class is called with brackets.")], show(b)
    assert said(b, 16) == [("the class IP has no .nothing", "")], show(b)
    assert said(b, 17) == [("PingResult has no .lost", "")], show(b)


def test_methods(tmp_path: Path) -> None:
    top = """\
        class Helper:
            @staticmethod
            def f() -> int:
                return "x"

            @staticmethod
            def g(a: int) -> int:
                if a > 1:
                    return 1

            @staticmethod
            def h(r: PingResult) -> Duration:
                return r.avg

            def m(self) -> int:
                return 1

            @staticmethod
            def up() -> bool:
                return True

            @staticmethod
            def k() -> None:
                print(Helper.m())
                if Helper.up:
                    print(1)
                return 5
        """
    b = make_build(tmp_path, {"main.bogo": in_main("pass\n", top)})
    assert said(b, 5) == [("the method must give back an int, but this line gives back a str", "")], show(b)
    assert said(b, 8) == [("this method does not always give back a value",
                           "Every way through it must end with a return, or declare it  -> ... | None")], show(b)
    assert said(b, 14) == [("this line may give back None, but the method must give back a Duration",
                            "Test it first, or declare the method  -> Duration | None")], show(b)
    assert said(b, 25) == [("Helper.m() is called on the class, but it needs an object",
                            "Make an object of Helper first, or mark the method @staticmethod if it does not use self.")], show(b)
    assert said(b, 26) == [("up is a function, and a function is always true here", "Call it: write  up()")], show(b)
    assert said(b, 28) == [("this method gives back nothing (-> None), so its return takes no value",
                            "Write  return  alone, or declare what it gives back, for example  -> int")], show(b)


def test_literals_units_and_unpacking(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        x: list[IP] = [192.0.2.1, "192.0.2.2"]
        y: dict[str, int] = {"a": 1, "b": "two"}
        a: int
        b: int
        a, b = (1, 2, 3)
        v: list[int] = [1]
        print(v["a"])
        w: dict[str, int] = {}
        print(w[1])
        s: Rate = 20Mbps + 2s
        p: Power = -3dBm + -5dBm
        t: Duration = 2s * 3s
        """)})
    assert said(b, 5) == [("item 2 of this list is a str, but the list holds IP",
                           "Write it without quotes, for example 192.0.2.1.")], show(b)
    assert said(b, 6) == [("entry 2 of this dict is str: str, but the dict holds str: int", "")], show(b)
    assert said(b, 9) == [("3 values are given to 2 names", "Give one name for each value.")], show(b)
    assert said(b, 11) == [("a list cannot take a str in [ ]",
                            "What works:\n    list[int] gives int\n    list[a:b] gives list[int]")], show(b)
    assert said(b, 13) == [("a dict[str, int] takes a str in [ ], got an int", "")], show(b)
    assert said(b, 14) == [("cannot use + between Rate and Duration", "")], show(b)
    assert said(b, 15) == [("cannot use + between Power and Power", "Use combine(a, b) to add two power levels.")], show(b)
    assert said(b, 16) == [("cannot use * between Duration and Duration",
                            "What works:\n    Duration * Rate gives Size\n    Duration * float gives Duration")], show(b)


def test_a_method_with_no_types_still_silences_unknown_values(tmp_path: Path) -> None:
    # the rule of DESIGN.md 4.2: in a file with a method that has no types, "unknown" is noise
    top = """\
        import json


        class Helper:
            @staticmethod
            def f(a) -> int:
                return 1

            @staticmethod
            def g(a: int):
                return 1
        """
    b = make_build(tmp_path, {"main.bogo": in_main('n = json.loads("{}")\nprint(n)\n', top)})
    assert said(b, 7) == [("a parameter of this method has no type",
                           "Give each parameter a type, for example:  def f(count: int) -> int:")], show(b)
    assert said(b, 11) == [("this method does not say what it gives back",
                            "Write it after the brackets, for example:  def f(count: int) -> int:\n"
                            "A method that gives back nothing is  -> None")], show(b)
    assert not any(d.message == checker._UNKNOWN_TEXT for d in b.diags), show(b)


@pytest.mark.parametrize("body", [CALLS, VALUES])
def test_translation_moves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    """Same places, same levels, same number of messages as the checker's own words."""
    new = make_build(tmp_path / "new", {"main.bogo": in_main(body)})
    # the checker's own words, but for "unknown", whose text the filter of noise looks for
    monkeypatch.setattr(checker, "_plain", lambda msg, code="", always="", name="": (checker._UNKNOWN_TEXT, "")
                        if msg.startswith(checker._UNKNOWN) else (msg, ""))
    monkeypatch.setattr(checker, "_plain_note", lambda note, about: note)
    raw = make_build(tmp_path / "raw", {"main.bogo": in_main(body)})
    place = [(d.line, d.col, d.end_col, d.level) for d in new.diags]
    assert place == [(d.line, d.col, d.end_col, d.level) for d in raw.diags], show(new) + "\n----\n" + show(raw)
    assert not new.ok and len(place) >= 9
    for d in new.diags:
        assert not any(w in d.message + d.hint for w in FORBIDDEN), d


# ---- the rest straight through _plain ------------------------------------------------------------

DIRECT = [
    ('Incompatible types in assignment (expression has type "int", variable has type "Duration")',
     ("this value is a number with no unit, but the variable is declared as Duration", "Write the unit, for example 2s.")),
    ('Incompatible types in assignment (expression has type "Duration | None", variable has type "Duration")',
     ("this value may be None, but the variable is declared as Duration", "Test it first, for example:  if x is not None:")),
    ('Incompatible types in assignment (expression has type "list[bogolang.device.Device]", variable has type "list[bogolang.net.IP]")',
     ("this value is a list[Device], but the variable is declared as list[IP]", "")),
    ('Argument 1 to "append" of "list" has incompatible type "str"; expected "IP"',
     ("append() wants an IP for argument 1, got a str", "Write it without quotes, for example 192.0.2.1.")),
    ('Argument "timeout" to "ping" has incompatible type "Rate"; expected "Duration"',
     ("ping() wants a Duration for timeout, got a Rate", "")),
    ('Argument 1 to "int" has incompatible type "str | None"; expected "str | Buffer | SupportsInt | SupportsIndex"',
     ("int() cannot take a value that may be None for argument 1", "Test it first, for example:  if x is not None:")),
    ('Too few arguments for "f" of "Helper"', ("f() is given too few values", "")),
    ('Missing positional arguments "a", "b" in call to "f"', ("f() needs a value for a, b", "")),
    ('Unexpected keyword argument "cnt" for "ping"; did you mean "count"?',
     ("ping() has no parameter named cnt", "Did you mean count?")),
    ('Name "pnig" is not defined', ("the name pnig is not known here", "Did you mean ping?")),
    ('Module "os" has no attribute "nothing_here"', ("the module os has no name nothing_here", "")),
    ('"type[Main]" has no attribute "f"', ("the class Main has no .f", "")),
    ('Item "None" of "Duration | None" has no attribute "ms"',
     ("this value may be None, and None has no .ms", "Test it first, for example:  if x is not None:")),
    ('"int" has no attribute "__iter__"; maybe "__int__"? (not iterable)',
     ("a for loop cannot go through an int", "It needs a list, a dict, a text or another collection.")),
    ('"None" not callable', ("this value may be None, so it cannot be called", "Test it first, for example:  if x is not None:")),
    ('Value of type "int" is not indexable', ("cannot use [ ] on an int", "")),
    ('Unsupported operand types for + ("Duration" and "None")',
     ("cannot use + with a value that may be None", "Test it first, for example:  if x is not None:")),
    ('Unsupported right operand type for in ("int")', ("cannot use in with an int on the right", "")),
    ('Unsupported operand types for + ("bogolang.units.Rate" and "bogolang.units.Power")',
     ("cannot use + between Rate and Power", "")),
    ('Unsupported operand type for unary - ("bogolang.units.Power")', ("cannot use - on Power", "")),
    ('Unsupported operand type for unary - ("None")',
     ("cannot use - with a value that may be None", "Test it first, for example:  if x is not None:")),
    ("Need more than 2 values to unpack (3 expected)",
     ("3 names wait for values, but only 2 are given", "Give one name for each value.")),
    ('Need type annotation for "rows" (hint: "rows: list[<type>] = ...")',
     ("rows needs a type", "For example:  rows: list[<type>] = ...")),
    ("Function is missing a type annotation",
     ("this method has no types",
      "Give each parameter a type and say what it gives back, for example:  def f(count: int) -> int:")),
    ('Redundant cast to "int"', ("this cast does nothing: the value is already an int", "Remove the cast.")),
    ('"await" outside coroutine ("async def")',
     ("await can only stand in an async method", "Write  async def  for this method, or call without await.")),
    ('Value of type "Coroutine[Any, Any, int]" must be used', ("the result of this async call is not used", "")),
]


@pytest.mark.parametrize("raw, want", DIRECT)
def test_plain(raw: str, want: tuple[str, str]) -> None:
    assert _plain(raw) == want


def test_no_translated_message_holds_the_words_of_the_checker() -> None:
    for raw, _ in DIRECT:
        message, hint = _plain(raw)
        assert not any(w in message + hint for w in FORBIDDEN), (raw, message, hint)


def test_an_unknown_message_keeps_its_text_after_a_fixed_opening_with_clean_type_names() -> None:
    # DESIGN.md 87.5: nothing comes out bare; the catalogue test fails on this form
    raw = 'Something new about "bogolang.device.Device", "list[bogolang.net.IP]" and "builtins.str | None"'
    assert _plain(raw) == ('the type check refuses this line: Something new about "Device", "list[IP]" and "str | None"', "")
    # a message with a function type is not translated, but its names are cleaned
    raw = 'Argument "key" to "f" has incompatible type "Callable[[bogolang.net.IP], int]"; expected "int"'
    assert _plain(raw) == ('the type check refuses this line: Argument "key" to "f" has incompatible type '
                           '"Callable[[IP], int]"; expected "int"', "")
    # a name that only starts like bogolang is left alone
    assert _plain('Name "bogolanger.x" is odd') == ('the type check refuses this line: Name "bogolanger.x" is odd', "")
    # a message of part 4 is chosen by its code: with another code it is not said in those words
    assert _plain("Tuple index out of range", "misc")[0] == "this tuple has no item at this index"
    assert _plain("Tuple index out of range", "other")[0].startswith("the type check refuses this line:")


def test_notes() -> None:
    assert _plain_note('"ping" defined in "bogolang.reach"', "x") == "To see what ping takes:  bogo doc ping"
    assert _plain_note('"f" defined in "main"', "x") == '"f" defined in "main"'
    assert _plain_note('Right operand is of type "bogolang.net.IP"', "x") == "The right side is an IP."
    assert _plain_note("Are you missing an await?", "x") == "Did you forget await before the call?"
    assert _plain_note('Something about "builtins.int"', "x") == 'Something about "int"'


def test_a_sign_held_by_an_inner_class_names_the_kind(tmp_path: Path) -> None:
    # DESIGN.md 76.25: the type checker names the inner class that holds the division (_Div).
    b = make_build(tmp_path, {"main.bogo": in_main("a: Rate = 10Mbps / 2s\nd: Distance = 2km / 5dB\n")})
    assert said(b, 5) == [("cannot use / between Rate and Duration",
                           "What works:\n    Rate / Rate gives float\n    Rate / float gives Rate")], show(b)
    assert said(b, 6) == [("cannot use / between Distance and Gain",
                           "What works:\n    Distance / Distance gives float\n    Distance / float gives Distance")], show(b)


HEADERS = """\
xs = [1, 2]
wait until True timeout 5
wait until True timeout 5s every 2
wait until 5 timeout 5s
retry "3":
    pass
retry 3 every 5:
    pass
every 5:
    for y in xs:
        alert when True for 5 per y:
            pass
watch 5 every 5
watch 5 every 1s for 3
only between "22:00" and time"04:00" UTC:
    pass
only between time"22:00" and 4 UTC:
    pass
for x in xs parallel "two":
    pass
change on "x" revert_after 5:
    apply:
        vlan 3
    rollback:
        no vlan 3
    verify:
        5
"""

_NO_UNIT = "Write the unit, for example 2s."
_BOOL = "Write something that is true or false, such as a comparison:  count > 0"


def test_a_wrong_part_of_a_statement_names_the_statement(tmp_path: Path) -> None:
    # 0.1.0 named the helper the statement is written as: __bogo_wait__() wants a Duration ...
    b = make_build(tmp_path, {"main.bogo": in_main(HEADERS)})
    want = {
        6: [("the timeout of wait until wants a Duration, got a number with no unit", _NO_UNIT)],
        7: [("the time after every in wait until wants a Duration, got a number with no unit", _NO_UNIT)],
        8: [("the condition of wait until must be true or false, but this one is an int", _BOOL)],
        9: [("the number of tries of retry wants an int, got a str", "")],
        11: [("the time after every in retry wants a Duration, got a number with no unit", _NO_UNIT)],
        13: [("the period of every wants a Duration, got a number with no unit", _NO_UNIT)],
        15: [("the time after for in alert when wants a Duration, got a number with no unit", _NO_UNIT)],
        17: [("the time after every in watch wants a Duration, got a number with no unit", _NO_UNIT)],
        18: [("the time after for in watch wants a Duration, got a number with no unit", _NO_UNIT)],
        19: [("the first time of only between wants a ClockTime, got a str", "")],
        21: [("the second time of only between wants a ClockTime, got an int", "")],
        23: [("the number after parallel wants an int, got a str", "")],
        25: [("the device of change on wants a Device | Session, got a str", ""),
             ("the time after revert_after in change on wants a Duration, got a number with no unit", _NO_UNIT)],
        31: [("a test of verify must be true or false, but this one is an int", _BOOL)],
    }
    got = {line: said(b, line) for line in want}
    assert got == want, show(b)
    for d in b.diags:
        assert "__bogo" not in d.message + d.hint and "_Change" not in d.message + d.hint, d
        assert "Callable[[" not in d.message + d.hint and "method" not in d.message, d
    assert len([d for d in b.diags if d.level == "error"]) == sum(len(v) for v in want.values()), show(b)


def test_a_condition_that_is_not_a_bool_is_said_once_on_the_condition(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("wait until (5 +\n            1) timeout 5s\n")})
    [d] = [d for d in b.diags if d.level == "error"]
    assert (d.message, d.line, d.end_line) == ("the condition of wait until must be true or false, but this one is an int",
                                               5, 6), show(b)


def test_a_rule_test_and_its_where_name_the_rule(tmp_path: Path) -> None:
    src = 'edition 2027\n\n\nclass Main:\n    rule "r" for d where 5:\n        5\n'
    b = make_build(tmp_path, {"main.bogo": src})
    assert said(b, 5) == [("the condition after where in a rule must be true or false, but this one is an int", _BOOL)], show(b)
    assert said(b, 6) == [("a test of a rule must be true or false, but this one is an int", _BOOL)], show(b)


def test_bogo_fmt_says_no_warning_of_python(capfd: pytest.CaptureFixture[str]) -> None:
    from bogolang import fmt
    text = in_main("x = 1if True else 2\nprint(x)\n")
    assert "x = 1 if True else 2" in fmt.tidy(Path("main.bogo"), text)
    out, err = capfd.readouterr()
    assert "SyntaxWarning" not in out + err
