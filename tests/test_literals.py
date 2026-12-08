"""Network literals (DESIGN.md 3.1, 3.2, 4.3, 4.4, 11), written from the step 3 rules."""
from __future__ import annotations

import re
from pathlib import Path

from typing import TYPE_CHECKING

from conftest import build_and_run, code, in_main, make_build, show, where

if TYPE_CHECKING:
    from bogolang.checker import Build

TYPES = ["IP", "Net", "IfAddr", "MAC", "Intf", "VlanSet", "Rate", "Duration", "Distance",
         "Power", "Gain", "Frequency", "Wavelength", "Size", "Percent", "Traffic",
         "PacketRate", "ClockTime"]

# One typed function per type: take_ip(x: IP) -> IP, take_net(x: Net) -> Net, ...
# They are written at the start of main (DESIGN.md 53.4, 56).
TAKERS = "".join(f"def take_{t.lower()}(x: {t}) -> {t}:\n    return x\n\n" for t in TYPES)

# (literal as written, its type)
LITERALS = [
    ("10.20.30.101", "IP"),
    ("10.20.30.0/24", "Net"),
    ("10.20.30.101/24", "IfAddr"),
    ("00:1a:2b:3c:4d:5e", "MAC"),
    ("20Mbps", "Rate"),
    ("5s", "Duration"),
    ("12.4km", "Distance"),
    ("-18.5dBm", "Power"),
    ("2.5dB", "Gain"),
    ("5.8GHz", "Frequency"),
    ("1550nm", "Wavelength"),
    ("100MB", "Size"),
    ("5pct", "Percent"),
    ("2.4erl", "Traffic"),
    ("1500pps", "PacketRate"),
    ('intf"Gi1/0/24"', "Intf"),
    ('vlan"10-20,30"', "VlanSet"),
    ('ip"2001:db8::1"', "IP"),
    ('ip"2001:db8::/32"', "Net"),
    ('mac"001a.2b3c.4d5e"', "MAC"),
    ('time"02:00"', "ClockTime"),
]

# A type that does not fit each literal (none is a parent or child of the right one).
WRONG = {
    "10.20.30.101": "Net", "10.20.30.0/24": "IP", "10.20.30.101/24": "Net",
    "00:1a:2b:3c:4d:5e": "IP", "20Mbps": "Duration", "5s": "Rate", "12.4km": "Wavelength",
    "-18.5dBm": "Gain", "2.5dB": "Power", "5.8GHz": "Wavelength", "1550nm": "Frequency",
    "100MB": "Rate", "5pct": "Traffic", "2.4erl": "Percent", "1500pps": "Rate",
    'intf"Gi1/0/24"': "VlanSet", 'vlan"10-20,30"': "Intf", 'ip"2001:db8::1"': "Net",
    'ip"2001:db8::/32"': "IP", 'mac"001a.2b3c.4d5e"': "IP", 'time"02:00"': "Duration",
}


def _names_line(out: str, line: int, name: str = "main.bogo") -> bool:
    """True when the output points at name and line, as a traceback or as file:line."""
    return re.search(rf'{re.escape(name)}["\']?(?:, line |:){line}\b', out) is not None


def _errors(b: Build) -> set[tuple[int, int]]:
    """(line, col) of every error."""
    return {(d.line, d.col) for d in b.diags if d.level == "error"}


# Rule 1: each literal is accepted, has its type, and the names need no import.

def test_rule1_each_literal_fits_its_typed_input_and_has_its_type(tmp_path: Path) -> None:
    body = "".join(f"assert isinstance(take_{t.lower()}({lit}), {t})\n" for lit, t in LITERALS)
    p = build_and_run(tmp_path, {"main.bogo": in_main(TAKERS + body + code("""\
        def size_of(n: Net) -> int:
            return n.size

        assert size_of(10.20.30.0/24) == 256
        speed = 20Mbps
        assert isinstance(take_rate(speed), Rate)
        both: Power = combine(-3dBm, -3dBm)
        assert isinstance(both, Power)
        assert summarize([10.20.30.0/25, 10.20.30.128/25]) == [10.20.30.0/24]
        print("done")
        """))})
    assert p.returncode == 0, p.stdout + p.stderr
    assert "done" in p.stdout


def test_rule1_each_literal_is_refused_where_another_type_is_needed(tmp_path: Path) -> None:
    first = TAKERS.count("\n") + 1 + 4  # line k of the body of main is line k + 4
    body = "".join(f"take_{WRONG[lit].lower()}({lit})\n" for lit, _ in LITERALS)
    b = make_build(tmp_path, {"main.bogo": in_main(TAKERS + body)})
    assert not b.ok
    expected = {("main.bogo", first + i) for i in range(len(LITERALS))}
    assert where(b) == expected, show(b)


# Rule 2: the README examples hold when run.

def test_rule2_readme_examples_run(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        net = 10.20.30.0/24
        host = 10.20.30.101
        level = -18.5dBm
        print(host in net)
        parts = net.split(26)
        print(len(parts))
        assert parts[0] == 10.20.30.0/26
        assert parts[3] == 10.20.30.192/26
        print(net.overlaps(10.20.0.0/16))
        print(level - (-21dBm))
        assert 1Gbps + 500Mbps == 1.5Gbps
        assert 100MB / 10s == 80Mbps
        """)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.split() == ["True", "4", "True", "2.5dB"], p.stdout


# Rule 3: wrong unit sums are refused before the run, on their line.

def test_rule3_wrong_unit_sums_are_refused_on_their_line(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        speed = 20Mbps
        level = -18.5dBm
        wait = 5s
        total = speed + level
        both = level + level
        if speed < wait:
            print("never")
        fine: Power = combine(level, level)
        """)})
    assert not b.ok
    assert where(b) == {("main.bogo", 8), ("main.bogo", 9), ("main.bogo", 10)}, show(b)


# Rule 4: a literal with a bad value is an error found by the checker, on its line.

def test_rule4_bad_literal_values_are_errors_on_their_line(tmp_path: Path) -> None:
    bad = ["10.20.30.300", "10.20.30.0/33", 'intf""', 'vlan"0-10"', 'vlan"20-10"',
           'time"25:00"', 'ip"not an address"']
    files = {"main.bogo": in_main("print(1)\n")}
    for i, lit in enumerate(bad):
        # A library file: the literal is the value of a field of its class, on line 4.
        files[f"bad{i}.bogo"] = f"edition 2027\n\nclass Bad:\n    value = {lit}\n"
    b = make_build(tmp_path, files)
    assert not b.ok
    assert where(b) == {(f"bad{i}.bogo", 4) for i in range(len(bad))}, show(b)


# Rule 5: an unknown unit is an error that names a near unit.

def test_rule5_unknown_unit_suggests_a_near_one(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": code("""\
        edition 2027

        speed = 20Mbsp
        """)})
    assert not b.ok
    assert where(b) == {("main.bogo", 3)}, show(b)
    errors = [d for d in b.diags if d.level == "error"]
    assert any("Mbps" in d.message + d.hint for d in errors), show(b)


# Rule 6: literals inside texts and comments are left alone.

def test_rule6_literals_in_strings_and_comments_are_left_alone(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main('''\
        # speed = 20Mbps
        speed = 3
        assert speed == 3
        s = "10.20.30.0/24"
        t: str = '20Mbps'
        u: str = """-18.5dBm and 00:1a:2b:3c:4d:5e"""
        v: str = "a \\" 10.20.30.1 # 5s"
        w: str = f"net 10.20.30.0/24 at {speed}"
        n = 5  # 12.4km
        assert isinstance(s, str) and s == "10.20.30.0/24"
        assert t == "20Mbps"
        assert u == "-18.5dBm and 00:1a:2b:3c:4d:5e"
        assert v == 'a " 10.20.30.1 # 5s'
        assert w == "net 10.20.30.0/24 at 3"
        assert n == 5
        print("done")
        ''')})
    assert p.returncode == 0, p.stdout + p.stderr
    assert "done" in p.stdout


# Rule 7: Python that only looks like a literal keeps its Python meaning.

def test_rule7_python_lookalikes_keep_their_meaning(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        h: int = 0x1dB
        assert h == 475
        xs: list[int] = [1, 2, 3]
        assert xs[1:2] == [2]
        f: float = 1.5
        assert isinstance(f, float)
        assert 5 * 2 == 10
        port10s = 4
        assert port10s + 1 == 5
        c: complex = 1j
        assert c * c == -1
        a: float = 3.0
        b: float = 1.5
        assert a / b == 2.0
        print("done")
        """)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert "done" in p.stdout


# Rule 8: columns are those of the .bogo text.

def test_rule8_error_columns_point_into_the_bogo_text(tmp_path: Path) -> None:
    lines = [
        "edition 2027",
        "class Main:",
        "    @staticmethod",
        "    def pair(a: IP, b: IP) -> int:",
        "        return 1",
        "",
        "    @staticmethod",
        "    def main(args: list[str]) -> None:",
        "        x: int = 10.20.30.0/24",
        "        n = Main.pair(10.20.30.1, 10.20.30.0/24)",
        "        t = (20Mbps, -18.5dBm, missing_name)",
    ]
    b = make_build(tmp_path, {"main.bogo": "\n".join(lines) + "\n"})
    assert not b.ok
    got = _errors(b)
    assert (9, 18) in got, show(b)
    assert (10, lines[9].index("10.20.30.0/24") + 1) in got, show(b)
    assert (11, lines[10].index("missing_name") + 1) in got, show(b)
    assert {line for line, _ in got} == {9, 10, 11}, show(b)


# Rule 9: a minus sign before a power level.

def test_rule9_minus_sign_with_power_and_gain(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        def low() -> Power:
            return -18.5dBm

        def gap(a: Power, b: Power) -> Gain:
            return a - b

        p: Power = -18.5dBm
        levels: list[Power] = [-3dBm, (-18.5dBm)]
        assert p == low()
        assert gap(-18.5dBm, -21dBm) == 2.5dB
        assert levels[0] - levels[1] == 15.5dB
        assert gap(p, (-21dBm)) == 2.5dB
        a: Gain = 10dB
        g = a - 3dB
        h = a-3dB
        assert isinstance(g, Gain) and isinstance(h, Gain)
        assert g == 7dB and h == 7dB
        print("done")
        """)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert "done" in p.stdout


# Rule 10: line numbers do not move.

def test_rule10_runtime_error_reports_its_own_line(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": code("""\
        edition 2027
        class Main:
            @staticmethod
            def fail(n: int) -> int:
                vals = (10.20.30.0/24, 20Mbps, -18.5dBm, 00:1a:2b:3c:4d:5e, intf"Gi1/0/24", vlan"10-20,30", time"02:00")

                raise ValueError("boom")

            @staticmethod
            def main(args: list[str]) -> None:
                Main.fail(1)
        """)})
    out = p.stdout + p.stderr
    assert p.returncode != 0
    assert "boom" in out
    assert _names_line(out, 7), out
    assert _names_line(out, 11), out
    assert "main.py" not in out, out


# Rule 11: a docstring or a __future__ import at the top.

def test_rule11_file_starting_with_a_docstring(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": code('''\
        """Module text that mentions 10.20.30.0/24."""
        from __future__ import annotations
        class Main:
            net: Net = 10.20.30.0/24

            @staticmethod
            def main(args: list[str]) -> None:
                assert 10.20.30.1 in Main.net
                assert __doc__ == "Module text that mentions 10.20.30.0/24."
                print("done")
        ''')})
    assert p.returncode == 0, p.stdout + p.stderr
    assert "done" in p.stdout


def test_rule11_file_starting_with_future_import(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": code("""\
        from __future__ import annotations
        class Main:
            speed: Rate = 20Mbps

            @staticmethod
            def main(args: list[str]) -> None:
                assert Main.speed + 5Mbps == 25Mbps
                print("done")
        """)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert "done" in p.stdout


# Rule 12: literals in functions, lists, defaults and dictionary keys.

def test_rule12_literals_in_functions_lists_defaults_and_keys(tmp_path: Path) -> None:
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        def gateway(n: Net = 10.20.30.0/24) -> IP:
            first = 10.20.30.1
            assert first in n
            return first

        hosts: list[IP] = [10.20.30.1, 10.20.30.2]
        names: dict[IP, str] = {10.20.30.1: "gw", 10.20.30.2: "sw"}
        links: dict[Net, Rate] = {10.20.30.0/24: 20Mbps}
        assert gateway() == hosts[0]
        assert names[hosts[1]] == "sw"
        assert names[gateway()] == "gw"
        assert links[10.20.30.0/24] == 20Mbps
        print("done")
        """)})
    assert p.returncode == 0, p.stdout + p.stderr
    assert "done" in p.stdout
