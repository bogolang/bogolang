"""Wrong kinds: every operator refuses an operand of the wrong kind at run time.

Independent tests, written from the contract before reading the code.
The expected outcome of each case is worked out from the rules here, not hard-coded.
"""
from __future__ import annotations

import operator
import subprocess
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable

import pytest

from bogolang.net import IP, MAC, IfAddr, Intf, Net, VlanSet
from bogolang.units import (
    ClockTime, Distance, Duration, Frequency, Gain, PacketRate, Percent, Power,
    Rate, Size, Traffic, Wavelength,
)

PPS = next(iter(PacketRate._UNITS))

# The kinds that add, scale and divide like plain amounts.
LINEAR: tuple[type, ...] = (
    Rate, Duration, Size, Distance, Frequency, Wavelength, Percent, Traffic, PacketRate,
)


def _samples() -> list[tuple[str, Any]]:
    return [
        ("Rate", Rate(2, "Mbps")),
        ("Duration", Duration(3, "s")),
        ("Size", Size(4, "MB")),
        ("Distance", Distance(5, "km")),
        ("Frequency", Frequency(6, "GHz")),
        ("Wavelength", Wavelength(1550, "nm")),
        ("Percent", Percent(7, "pct")),
        ("Traffic", Traffic(8, "erl")),
        ("PacketRate", PacketRate(9, PPS)),
        ("Gain", Gain(3, "dB")),
        ("Power", Power(10, "dBm")),
        ("ClockTime", ClockTime("08:30")),
        ("IP", IP("10.0.0.1")),
        ("IPv6", IP("2001:db8::1")),
        ("Net", Net("10.0.0.0/24")),
        ("IfAddr", IfAddr("10.0.0.1/24")),
        ("MAC", MAC("00:11:22:33:44:55")),
        ("Intf", Intf("Gi1/0/24")),
        ("IntfExact", Intf.exact("ge-0/0/0")),
        ("VlanSet", VlanSet("10,20-30")),
    ]


SAMPLES = _samples()
# A second value of each kind, so that a value never meets only itself.
SECOND: dict[str, Any] = {
    "Rate": Rate(1, "Gbps"), "Duration": Duration(1, "min"), "Size": Size(1, "GiB"),
    "Distance": Distance(1, "mi"), "Frequency": Frequency(1, "MHz"),
    "Wavelength": Wavelength(1310, "nm"), "Percent": Percent(50, "pct"),
    "Traffic": Traffic(2, "erl"), "PacketRate": PacketRate(100, PPS),
    "Gain": Gain(-2, "dBi"), "Power": Power(1, "W"), "ClockTime": ClockTime("23:59"),
    "IP": IP("192.0.2.9"), "IPv6": IP("2001:db8::9"), "Net": Net("192.0.2.0/25"),
    "IfAddr": IfAddr("192.0.2.1/25"), "MAC": MAC("aa:bb:cc:dd:ee:ff"),
    "Intf": Intf("Gi1/0/1"), "IntfExact": Intf.exact("xe-1/0/0"), "VlanSet": VlanSet("5"),
}

PLAIN: list[tuple[str, Any]] = [
    ("str", "a"), ("int", 5), ("float", 2.5), ("None", None), ("bool", True),
    ("list", [1]), ("Fraction", Fraction(3, 2)), ("complex", 1j), ("Decimal", Decimal("2")),
]

OPS: dict[str, Callable[[Any, Any], Any]] = {
    "+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv,
    "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
}
COMPARE = {"<", "<=", ">", ">="}


def _is_number(x: Any) -> bool:
    import numbers
    return isinstance(x, numbers.Real)


def _ip_version(x: Any) -> int:
    return 6 if ":" in str(x) else 4


def expected(op: str, a: Any, b: Any) -> tuple[str, Any]:
    """What the contract says for `a OP b`, `a` being a Bogolang value.

    Gives ("ok", result kind), ("error", exact message), ("any_error", None)
    or ("skip", reason) when the contract does not fix the case.
    """
    ta, tb = type(a), type(b)
    same = ta is tb
    if op in ("+", "-"):
        if same and (ta in LINEAR or ta is Gain or ta is VlanSet):
            return ("ok", ta)
        if ta is Power and tb is Gain:
            return ("ok", Power)
        if op == "+" and ta is Gain and tb is Power:
            return ("ok", Power)
        if op == "-" and ta is Power and tb is Power:
            return ("ok", Gain)
        if op == "+" and ta is Power and tb is Power:
            return ("error", "cannot use + between Power and Power. "
                             "Use combine(a, b) to add two power levels.")
        if ta is IP and tb is bool:
            return ("skip", "IP and bool: bool is an int, the contract does not say")
        if ta is IP and tb is int:
            return ("ok", IP)
    elif op == "*":
        if (ta in LINEAR or ta is Gain) and _is_number(b):
            return ("ok", ta)
        if (ta, tb) in ((Rate, Duration), (Duration, Rate)):
            return ("ok", Size)
    elif op == "/":
        if (ta in LINEAR or ta is Gain) and _is_number(b):
            return ("ok", ta)
        if same and ta in LINEAR:
            return ("ok", float)
        if ta is Size and tb is Duration:
            return ("ok", Rate)
        if ta is Size and tb is Rate:
            return ("ok", Duration)
    else:
        if same and (ta in LINEAR or ta in (Power, Gain, ClockTime, Intf)):
            return ("ok", bool)
        if same and ta is IP:
            if _ip_version(a) == _ip_version(b):
                return ("ok", bool)
            return ("any_error", None)
    return ("error", f"cannot use {op} between {ta.__name__} and {tb.__name__}")


def _all_pairs() -> list[Any]:
    params = []
    for ln, left in SAMPLES:
        rights = [(rn, SECOND[rn]) for rn, _ in SAMPLES] + PLAIN
        for rn, right in rights:
            for op in OPS:
                params.append(pytest.param(op, ln, left, right, id=f"{ln} {op} {rn}"))
    return params


@pytest.mark.parametrize("op, lname, left, right", _all_pairs())
def test_operator_follows_the_contract(op: str, lname: str, left: Any, right: Any) -> None:
    outcome, detail = expected(op, left, right)
    if outcome == "skip":
        pytest.skip(detail)
    if outcome == "ok":
        result = OPS[op](left, right)
        if detail is float:
            assert isinstance(result, float) and not isinstance(result, bool)
        else:
            assert type(result) is detail, f"got {type(result).__name__}"
        return
    # pytest.raises(TypeError) also fails on AttributeError or RecursionError.
    with pytest.raises(TypeError) as err:
        OPS[op](left, right)
    if outcome == "error" and _defines(type(left), op):
        assert str(err.value) == detail


METHOD = {
    "+": "__add__", "-": "__sub__", "*": "__mul__", "/": "__truediv__",
    "<": "__lt__", "<=": "__le__", ">": "__gt__", ">=": "__ge__",
}


def _defines(cls: type, op: str) -> bool:
    """True when cls itself (or a base other than object) defines the operator."""
    name = METHOD[op]
    method = getattr(cls, name, None)
    return method is not None and method is not getattr(object, name, None)


def _reflected_pairs() -> list[Any]:
    params = []
    for ln, value in SAMPLES:
        for pn, plain in PLAIN:
            for op in OPS:
                params.append(pytest.param(op, pn, plain, value, id=f"{pn} {op} {ln}"))
    return params


@pytest.mark.parametrize("op, pname, plain, value", _reflected_pairs())
def test_plain_value_on_the_left(op: str, pname: str, plain: Any, value: Any) -> None:
    kind = type(value)
    scalable = kind in LINEAR or kind is Gain
    if op == "*" and scalable and _is_number(plain):
        assert type(OPS[op](plain, value)) is kind
        return
    if op in ("+", "-") and kind is IP and isinstance(plain, int):
        pytest.skip("int + IP: the contract only names IP + int and IP - int")
    with pytest.raises(TypeError) as err:
        OPS[op](plain, value)
    # The note of the contract: number * kind with a wrong left operand names the kind first.
    if op == "*" and pname == "str" and scalable:
        assert str(err.value) == f"cannot use * between {kind.__name__} and str"


@pytest.mark.parametrize("name, value", SAMPLES, ids=[n for n, _ in SAMPLES])
def test_unary_minus(name: str, value: Any) -> None:
    if type(value) in LINEAR or type(value) is Gain:
        assert type(-value) is type(value)


def _eq_pairs() -> list[Any]:
    everything = SAMPLES + [(n + "2", v) for n, v in SECOND.items()] + PLAIN
    return [pytest.param(a, b, id=f"{an} vs {bn}")
            for an, a in SAMPLES for bn, b in everything]


@pytest.mark.parametrize("a, b", _eq_pairs())
def test_equality_never_raises(a: Any, b: Any) -> None:
    eq = a == b
    ne = a != b
    assert isinstance(eq, bool) and isinstance(ne, bool)
    assert eq is not ne
    # The other way round must not raise either.
    assert isinstance(b == a, bool)
    if type(a) is not type(b):
        assert eq is False


@pytest.mark.parametrize("name, x", [(n, v) for n, v in SAMPLES] + PLAIN + [("dict", {})],
                         ids=[n for n, _ in SAMPLES + PLAIN] + ["dict"])
def test_membership_never_raises(name: str, x: Any) -> None:
    in_net = x in Net("10.0.0.0/24")
    in_vlans = x in VlanSet("10,20-30")
    assert isinstance(in_net, bool) and isinstance(in_vlans, bool)
    if name not in ("IP", "IfAddr", "Net", "int", "bool", "float", "Fraction", "Decimal"):
        assert in_net is False
        assert in_vlans is False


def test_membership_right_kind_still_works() -> None:
    assert IP("10.0.0.7") in Net("10.0.0.0/24")
    assert IP("10.0.1.7") not in Net("10.0.0.0/24")
    assert 25 in VlanSet("10,20-30")
    assert 11 not in VlanSet("10,20-30")


def test_examples_of_the_contract() -> None:
    cases = [
        (lambda: Rate(1, "Mbps") + Size(1, "MB"), "cannot use + between Rate and Size"),
        (lambda: Rate(1, "Mbps") + 5, "cannot use + between Rate and int"),
        (lambda: IP("10.0.0.1") < Net("10.0.0.0/24"), "cannot use < between IP and Net"),
        (lambda: Duration(1, "s") < Rate(1, "bps"), "cannot use < between Duration and Rate"),
        (lambda: Gain(3, "dB") - Power(10, "dBm"), "cannot use - between Gain and Power"),
        (lambda: "2" * Rate(1, "Mbps"), "cannot use * between Rate and str"),
        (lambda: Power(1, "dBm") + Power(1, "dBm"),
         "cannot use + between Power and Power. Use combine(a, b) to add two power levels."),
    ]
    for fn, message in cases:
        with pytest.raises(TypeError) as err:
            fn()
        assert str(err.value) == message


def test_allowed_values_are_right() -> None:
    assert Rate(8, "Mbps") * Duration(1, "s") == Size(1, "MB")
    assert Duration(1, "s") * Rate(8, "Mbps") == Size(1, "MB")
    assert Size(1, "MB") / Duration(1, "s") == Rate(8, "Mbps")
    assert Size(1, "MB") / Rate(8, "Mbps") == Duration(1, "s")
    assert Rate(1, "Gbps") + Rate(500, "Mbps") == Rate(1.5, "Gbps")
    assert Rate(3, "Mbps") * Fraction(1, 3) == Rate(1, "Mbps")
    assert Power(10, "dBm") - Power(7, "dBm") == Gain(3, "dB")
    assert Power(10, "dBm") + Gain(3, "dB") == Power(13, "dBm")
    assert Gain(3, "dB") + Power(10, "dBm") == Power(13, "dBm")
    assert IP("10.0.0.1") + 1 == IP("10.0.0.2")
    assert IP("10.0.0.2") - 1 == IP("10.0.0.1")
    assert VlanSet("10") + VlanSet("20") == VlanSet("10,20")
    assert VlanSet("10,20") - VlanSet("20") == VlanSet("10")


class MyRate(Rate):
    pass


def test_subclass_counts_as_its_kind() -> None:
    a, b = MyRate(3, "Mbps"), Rate(1, "Mbps")
    assert isinstance(a + b, Rate) and (a + b).to("Mbps") == pytest.approx(4)
    assert isinstance(b + a, Rate) and (b + a).to("Mbps") == pytest.approx(4)
    assert isinstance(a - b, Rate) and (a - b).to("Mbps") == pytest.approx(2)
    assert (b < a) is True
    assert (a < b) is False
    ratio = a / b
    assert isinstance(ratio, float) and ratio == pytest.approx(3)


def test_subclass_with_another_kind_is_refused() -> None:
    with pytest.raises(TypeError) as err:
        MyRate(1, "Mbps") + Size(1, "MB")  # type: ignore[operator]
    assert str(err.value) == "cannot use + between MyRate and Size"


def test_subclass_equality_report_only() -> None:
    """The contract does not fix MyRate == Rate. Print it, assert nothing."""
    print("MyRate(1) == Rate(1) ->", MyRate(1, "Mbps") == Rate(1, "Mbps"))


def _shell(tmp_path: Path, lines: list[str]) -> str:
    text = "\n".join(lines + ["exit"]) + "\n"
    done = subprocess.run(
        [sys.executable, "-m", "bogolang", "shell"], input=text, capture_output=True,
        text=True, timeout=120, cwd=tmp_path,
    )
    return done.stdout + done.stderr


def test_shell_refuses_rate_plus_size_and_goes_on(tmp_path: Path) -> None:
    out = _shell(tmp_path, ["print(1Mbps + 1MB)", "print(1Gbps + 500Mbps)"])
    assert "2Mbps" not in out
    assert "cannot use + between Rate and Size" in out
    assert "1.5Gbps" in out


def test_shell_refuses_power_plus_power_and_goes_on(tmp_path: Path) -> None:
    out = _shell(tmp_path, ["print(10dBm + 10dBm)", "print(1Gbps + 500Mbps)"])
    assert "20dBm" not in out
    assert ("cannot use + between Power and Power. "
            "Use combine(a, b) to add two power levels.") in out
    assert "1.5Gbps" in out


def test_shell_good_line_alone(tmp_path: Path) -> None:
    assert "1.5Gbps" in _shell(tmp_path, ["print(1Gbps + 500Mbps)"])
