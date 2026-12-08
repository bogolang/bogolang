"""Units: conversions, the examples of DESIGN.md 4.3, and the type checker refusing wrong sums."""
from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

from bogolang.units import (
    UNITS, ClockTime, Distance, Duration, Frequency, Gain, PacketRate, Percent,
    Power, Rate, Size, Traffic, Wavelength, combine,
)

# unit -> (class, size of one unit in the base unit)
LINEAR = {
    "bps": (Rate, 1), "kbps": (Rate, 1e3), "Mbps": (Rate, 1e6), "Gbps": (Rate, 1e9),
    "ms": (Duration, 1e-3), "s": (Duration, 1), "min": (Duration, 60), "h": (Duration, 3600),
    "d": (Duration, 86400),
    "m": (Distance, 1), "km": (Distance, 1e3),
    "dB": (Gain, 1), "dBi": (Gain, 1),
    "Hz": (Frequency, 1), "kHz": (Frequency, 1e3), "MHz": (Frequency, 1e6), "GHz": (Frequency, 1e9),
    "nm": (Wavelength, 1),
    "B": (Size, 1), "kB": (Size, 1e3), "MB": (Size, 1e6), "GB": (Size, 1e9),
    "KiB": (Size, 1024), "MiB": (Size, 1024**2), "GiB": (Size, 1024**3),
    "pct": (Percent, 1), "erl": (Traffic, 1), "pps": (PacketRate, 1),
}


@pytest.mark.parametrize("unit", sorted(LINEAR))
def test_linear_unit_converts(unit: str) -> None:
    kind, factor = LINEAR[unit]
    q = kind(2.5, unit)
    assert math.isclose(q.value, 2.5 * factor)
    assert math.isclose(q.to(unit), 2.5)


def test_power_units() -> None:
    assert Power(-3, "dBm").value == -3
    assert math.isclose(Power(0, "dBW").value, 30)
    assert math.isclose(Power(1, "mW").value, 0)
    assert math.isclose(Power(1, "W").value, 30)
    p = Power(10, "dBm")
    assert math.isclose(p.to("dBm"), 10)
    assert math.isclose(p.to("dBW"), -20)
    assert math.isclose(p.to("mW"), 10)
    assert math.isclose(p.to("W"), 0.01)


@pytest.mark.parametrize("unit", ["mW", "W"])
@pytest.mark.parametrize("v", [0, -1])
def test_power_linear_must_be_above_zero(unit: str, v: float) -> None:
    with pytest.raises(ValueError, match="above zero"):
        Power(v, unit)


def test_examples() -> None:
    assert Rate(1, "Gbps") + Rate(500, "Mbps") == Rate(1.5, "Gbps")
    assert str(Rate(1, "Gbps") + Rate(500, "Mbps")) == "1.5Gbps"
    assert Size(100, "MB") / Duration(10, "s") == Rate(80, "Mbps")
    assert str(Power(-18.5, "dBm") - Power(-21, "dBm")) == "2.5dB"
    assert math.isclose(combine(Power(0, "dBm"), Power(0, "dBm")).value, 3.0103, abs_tol=1e-4)
    assert str(Power(1, "W")) == "30dBm"


def test_other_operations() -> None:
    assert Size(10, "MB") / Rate(8, "Mbps") == Duration(10, "s")
    assert Rate(8, "Mbps") * Duration(1, "s") == Size(1, "MB")
    assert Duration(1, "s") * Rate(8, "Mbps") == Size(1, "MB")
    assert Power(-3, "dBm") + Gain(3, "dB") == Power(0, "dBm")
    assert Gain(3, "dB") + Power(-3, "dBm") == Power(0, "dBm")
    assert Power(0, "dBm") - Gain(3, "dB") == Power(-3, "dBm")
    assert Gain(1, "dB") + Gain(2, "dBi") - Gain(0.5, "dB") == Gain(2.5, "dB")
    assert -Gain(2, "dB") == Gain(-2, "dB")
    assert Gain(2, "dB") * 3 == 3 * Gain(2, "dB") == Gain(6, "dB")
    assert Gain(6, "dB") / 2 == Gain(3, "dB")
    assert Distance(10, "km") / Distance(500, "m") == 20.0
    assert Distance(1, "km") - Distance(1.5, "km") == -Distance(500, "m")
    assert 2 * Traffic(1.2, "erl") == Traffic(1.2, "erl") * 2 == Traffic(2.4, "erl")
    assert PacketRate(3000, "pps") / 2 == PacketRate(1500, "pps")
    assert Percent(50, "pct").fraction == 0.5
    assert math.isclose(Wavelength(1550, "nm").frequency.to("GHz"), 193414.489, rel_tol=1e-6)
    assert math.isclose(Frequency(193414.489, "GHz").wavelength.to("nm"), 1550, rel_tol=1e-6)
    with pytest.raises(TypeError):
        Rate(1, "bps")._div(Duration(1, "s"))  # type: ignore[arg-type]


def test_str() -> None:
    assert str(Rate(1500, "bps")) == "1.5kbps"
    assert str(Rate(0, "Mbps")) == "0bps"
    assert str(Duration(90, "s")) == "1.5min"
    assert str(Duration(0.25, "s")) == "250ms"
    assert str(Duration(2, "d")) == "2d"
    assert str(Size(1, "KiB")) == "1.024kB"
    assert str(Power(-18.5, "dBm")) == "-18.5dBm"
    assert str(Gain(-0.0001, "dBi")) == "0dB"
    assert str(Distance(12.4, "km")) == "12.4km"
    assert str(Percent(5, "pct")) == "5pct"
    assert str(Rate(1, "Gbps") / 3) == "333.333Mbps"


def test_repr() -> None:
    assert repr(Rate(20, "Mbps")) == 'Rate(20000000.0, "bps")'
    assert repr(Power(-3, "dBm")) == 'Power(-3.0, "dBm")'
    assert repr(ClockTime("02:00")) == 'ClockTime("02:00")'


def test_unknown_unit_lists_units() -> None:
    with pytest.raises(ValueError, match="Units: bps, kbps, Mbps, Gbps"):
        Rate(1, "mbps")
    with pytest.raises(ValueError, match="Units: dBm, dBW, mW, W"):
        Power(1, "dB")
    with pytest.raises(ValueError, match="unknown unit"):
        Rate(1, "bps").to("MB")


def test_ordering_equality_hash() -> None:
    assert Rate(1, "Mbps") < Rate(2, "Mbps") <= Rate(2000, "kbps")
    assert Duration(1, "h") > Duration(59, "min") >= Duration(3540, "s")
    assert Power(-3, "dBm") < Power(0, "dBm")
    assert Rate(1, "bps") != Duration(1, "s")
    assert Gain(0, "dB") != Power(0, "dBm")
    assert Rate(1, "bps") != 1.0
    a = Rate(1, "Gbps") + Rate(500, "Mbps")
    b = Rate(1.5, "Gbps")
    assert a == b and hash(a) == hash(b)
    assert len({a, b, Rate(2, "Gbps")}) == 2


def test_immutable() -> None:
    r = Rate(1, "bps")
    with pytest.raises(AttributeError):
        r.other = 1  # type: ignore[attr-defined]


def test_units_table() -> None:
    assert set(UNITS) == set(LINEAR) | {"dBm", "dBW", "mW", "W", "ft", "mi"}
    assert len(UNITS) == 34
    for unit, kind in UNITS.items():
        kind(1, unit)  # each class accepts its own suffix


def test_clock_time() -> None:
    t = ClockTime("02:00")
    assert (t.hour, t.minute, str(t)) == (2, 0, "02:00")
    assert ClockTime("23:59") > ClockTime("09:30") >= ClockTime("09:30")
    assert ClockTime("00:00") < ClockTime("00:01") <= ClockTime("00:01")
    assert ClockTime("12:00") == ClockTime("12:00")
    assert hash(ClockTime("12:00")) == hash(ClockTime("12:00"))
    for bad in ("24:00", "12:60", "2:00", "12:00:00", "ab:cd", ""):
        with pytest.raises(ValueError):
            ClockTime(bad)


# --- the type checker enforces the unit rules ------------------------------

HEAD = "from bogolang.units import *\n"

REFUSED = """\
Rate(1, "Mbps") + Power(0, "dBm")
Power(0, "dBm") + Power(0, "dBm")
Power(0, "dBm") * 2
2 * Power(0, "dBm")
Power(0, "dBm") / 2
-Power(0, "dBm")
Gain(1, "dB") - Power(0, "dBm")
Rate(1, "bps") < Duration(1, "s")
Power(0, "dBm") >= Gain(0, "dB")
Duration(1, "s") + Distance(1, "m")
Rate(1, "bps") - Rate(1, "bps") + 1
Size(1, "MB") * Size(1, "MB")
Rate(1, "Mbps") * Rate(1, "Mbps")
Rate(1, "Mbps") / Duration(1, "s")
Duration(1, "s") / Size(1, "MB")
Gain(1, "dB") / Gain(1, "dB")
Gain(1, "dB") * Gain(1, "dB")
Distance(1, "m") * Distance(1, "m")
x1: Rate = Size(1, "MB") / Rate(1, "Mbps")
x2: Size = Size(1, "MB") / Size(1, "MB")
x3: Power = Power(0, "dBm") - Power(0, "dBm")
x4: float = Frequency(1, "GHz").wavelength
x5: Duration = Rate(1, "Mbps") * Duration(1, "s")
x6: int = Percent(5, "pct").fraction
ClockTime("02:00") < 5
ClockTime(2, 0)
"""

ACCEPTED = """\
g1: Gain = Power(0, "dBm") - Power(-3, "dBm")
p1: Power = Power(0, "dBm") + Gain(3, "dB")
p2: Power = Power(0, "dBm") - Gain(3, "dB")
p3: Power = Gain(3, "dB") + Power(0, "dBm")
p4: Power = combine(Power(0, "dBm"), Power(0, "dBm"))
g2: Gain = Gain(1, "dB") + Gain(1, "dBi") - Gain(1, "dB")
g3: Gain = -Gain(1, "dB") * 2 + 2 * Gain(1, "dB") / 3
r1: Rate = Rate(1, "Gbps") + Rate(500, "Mbps") - Rate(1, "bps")
r2: Rate = -Rate(1, "bps") * 2.5 + 3 * Rate(1, "bps") / 2
f1: float = Rate(1, "Gbps") / Rate(1, "Mbps")
s1: Size = Rate(1, "Mbps") * Duration(1, "s")
s2: Size = Duration(1, "s") * Rate(1, "Mbps")
s3: Size = Size(1, "MB") * 2 + 2 * Size(1, "GiB") - Size(1, "B") / 2
f2: float = Size(1, "MB") / Size(1, "kB")
r3: Rate = Size(100, "MB") / Duration(10, "s")
d1: Duration = Size(100, "MB") / Rate(1, "Mbps")
d2: Duration = -Duration(1, "h") + Duration(1, "min") * 2 + 2 * Duration(1, "s") / 4
f3: float = Duration(1, "h") / Duration(1, "s")
k1: Distance = -Distance(1, "km") + Distance(1, "m") * 2 + 2 * Distance(1, "m") / 4
f4: float = Distance(1, "km") / Distance(1, "m")
w1: Wavelength = Frequency(193.4, "GHz").wavelength
q1: Frequency = Wavelength(1550, "nm").frequency
q2: Frequency = -Frequency(1, "GHz") + Frequency(1, "MHz") * 2 + 2 * Frequency(1, "Hz") / 4
f5: float = Frequency(1, "GHz") / Frequency(1, "MHz")
w2: Wavelength = -Wavelength(1, "nm") + Wavelength(1, "nm") * 2 + 2 * Wavelength(1, "nm") / 4
f6: float = Wavelength(1, "nm") / Wavelength(1, "nm")
c1: Percent = -Percent(1, "pct") + Percent(1, "pct") * 2 + 2 * Percent(1, "pct") / 4
f7: float = Percent(50, "pct").fraction + Percent(1, "pct") / Percent(1, "pct")
t1: Traffic = -Traffic(1, "erl") + Traffic(1, "erl") * 2 + 2 * Traffic(1, "erl") / 4
f8: float = Traffic(1, "erl") / Traffic(1, "erl")
n1: PacketRate = -PacketRate(1, "pps") + PacketRate(1, "pps") * 2 + 2 * PacketRate(1, "pps") / 4
f9: float = PacketRate(1, "pps") / PacketRate(1, "pps")
b1: bool = Rate(1, "bps") < Rate(2, "bps") and Power(0, "dBm") >= Power(-1, "dBm")
b2: bool = Gain(1, "dB") <= Gain(2, "dB") and Duration(1, "s") > Duration(1, "ms")
b3: bool = Size(1, "MB") == Size(1000, "kB") and Distance(1, "m") != Distance(2, "m")
b4: bool = ClockTime("02:00") < ClockTime("03:00")
h1: int = ClockTime("02:00").hour + ClockTime("02:00").minute
v1: float = Rate(1, "Mbps").to("kbps") + Power(0, "dBm").value
"""


def _mypy(tmp_path: Path, name: str, body: str) -> list[str]:
    from mypy import api

    f = tmp_path / name
    f.write_text(HEAD + body, encoding="utf-8")
    out, err, _ = api.run([
        "--strict", "--no-error-summary", "--show-column-numbers",
        "--cache-dir", str(tmp_path / "c"), str(f),
    ])
    assert not err, err
    return [ln for ln in out.splitlines() if ": error:" in ln]


def test_type_checker_refuses_wrong_sums(tmp_path: Path) -> None:
    errors = _mypy(tmp_path, "refused.py", REFUSED)
    hit = {int(m[1]) for ln in errors if (m := re.search(r"refused\.py:(\d+):", ln))}
    want = set(range(2, REFUSED.count("\n") + 2))  # line 1 is the import
    assert want - hit == set(), "\n".join(errors)


def test_type_checker_accepts_right_sums(tmp_path: Path) -> None:
    errors = _mypy(tmp_path, "accepted.py", ACCEPTED)
    assert errors == []


def test_feet_and_miles_are_distances() -> None:
    assert Distance(1, "mi").to("km") == pytest.approx(1.609344)
    assert Distance(1000, "ft").to("m") == pytest.approx(304.8)
    assert Distance(5280, "ft") == Distance(1, "mi")
    assert str(Distance(10, "mi")) == "16.093km"  # shown in metres or kilometres, like every distance
    assert Distance(3, "km").to("mi") == pytest.approx(1.864114, rel=1e-6)


# ---------------------------------------------------------------- the wrong kind, when the program runs (DESIGN.md 50)

def test_an_operand_of_the_wrong_kind_is_refused_when_the_program_runs() -> None:
    # the checker refuses these lines, but the shell checks nothing and an Untyped object can hand over anything
    from fractions import Fraction

    from bogolang.units import ClockTime, Duration, Gain, Power, Rate, Size

    rate, size, power, gain, wait = Rate(1, "Mbps"), Size(1, "MB"), Power(10, "dBm"), Gain(3, "dB"), Duration(1, "s")
    wrong = [
        (lambda: rate + size, "cannot use + between Rate and Size"),  # this gave 2Mbps
        (lambda: rate - size, "cannot use - between Rate and Size"),
        (lambda: power + power, "cannot use + between Power and Power. Use combine(a, b) to add two power levels."),
        (lambda: gain - power, "cannot use - between Gain and Power"),  # this gave a gain
        (lambda: gain + rate, "cannot use + between Gain and Rate"),
        (lambda: power - rate, "cannot use - between Power and Rate"),
        (lambda: wait < rate, "cannot use < between Duration and Rate"),  # this gave False
        (lambda: rate >= 5, "cannot use >= between Rate and int"),
        (lambda: rate + 5, "cannot use + between Rate and int"),
        (lambda: rate * "2", "cannot use * between Rate and str"),
        (lambda: "2" * rate, "cannot use * between Rate and str"),
        (lambda: rate / None, "cannot use / between Rate and NoneType"),
        (lambda: rate / size, "cannot use / between Rate and Size"),
        (lambda: size * size, "cannot use * between Size and Size"),
        (lambda: gain * gain, "cannot use * between Gain and Gain"),
        # a level in dBm is a logarithm (DESIGN.md 74.3)
        (lambda: -power, "cannot use - on Power"),
        (lambda: power * 2, "cannot use * between Power and int"),
        (lambda: 2 * power, "cannot use * between Power and int"),
        (lambda: power / power, "cannot use / between Power and Power"),
        (lambda: power / 2, "cannot use / between Power and int"),
        (lambda: ClockTime("08:00") < "09:00", "cannot use < between ClockTime and str"),
    ]
    for line, words in wrong:
        with pytest.raises(TypeError) as e:
            line()  # type: ignore[no-untyped-call]
        assert str(e.value) == words
    # what is right is untouched
    assert rate + Rate(500, "kbps") == Rate(1.5, "Mbps") and 2 * rate == rate * 2 == Rate(2, "Mbps")
    assert rate * Fraction(1, 2) == Rate(500, "kbps") and rate * True == rate
    assert rate * wait == Size(125, "kB") and size / wait == Rate(8, "Mbps") and size / size == 1.0
    assert power + gain == gain + power == Power(13, "dBm") and power - Power(7, "dBm") == gain
    assert rate != size and rate != 5  # == and != never refuse
