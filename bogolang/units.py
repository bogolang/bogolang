"""Quantities with units (DESIGN.md 3.1, 4.3).

Each kind of quantity is its own class. The operators are typed, so the type
checker refuses a wrong sum (Rate + Power, Power + Power) before the program
runs. A literal like 20Mbps is read as Rate(20, "Mbps").

Rules shared by every kind:
- .value holds the amount in the base unit of the kind. It is never rounded.
- == compares base values with math.isclose. Two different kinds are never equal.
- str() picks the largest display unit in which the amount is at least 1
  (the base unit for zero, the smallest unit below that), then prints at most
  3 decimals with trailing zeros removed: 1.5Gbps, 90s is 1.5min, -18.5dBm.
"""
from __future__ import annotations

import math
import numbers
import re
from typing import TYPE_CHECKING, ClassVar, Final, Self, overload

__all__ = [
    "Rate", "Duration", "Distance", "Power", "Gain", "Frequency", "Wavelength",
    "Size", "Percent", "Traffic", "PacketRate", "ClockTime", "combine",
]

LIGHT: Final = 299792458.0  # speed of light, m/s


def _num(x: float) -> str:
    s = f"{x:.3f}".rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def refuse(op: str, a: object, b: object, hint: str = "") -> TypeError:
    """The error for an operand of the wrong kind, in the words of the checker.

    A checked program never gets here: the checker refuses the line. The shell checks no types,
    and an Untyped object can hand over anything, so the types refuse the wrong kind themselves
    when the program runs (DESIGN.md 50). Without this, 1Mbps + 1MB gave 2Mbps."""
    return TypeError(f"cannot use {op} between {type(a).__name__} and {type(b).__name__}" + (f". {hint}" if hint else ""))


def _is_number(x: object) -> bool:
    return isinstance(x, numbers.Real)


class _Quantity:
    """Shared parts: units, conversion, equality, ordering, text."""

    __slots__ = ("value",)
    _UNITS: ClassVar[dict[str, float]]  # unit -> size of one unit in the base unit
    _SHOW: ClassVar[tuple[str, ...]]  # display units, smallest first; [0] is not always the base
    _BASE: ClassVar[str]

    def __init__(self, value: float, unit: str) -> None:
        self.value: Final = self._to_base(float(value), unit)

    def _to_base(self, value: float, unit: str) -> float:
        return value * self._factor(unit)

    def _factor(self, unit: str) -> float:
        f = self._UNITS.get(unit)
        if f is None:
            raise ValueError(
                f"unknown unit {unit!r} for {type(self).__name__}. Units: {', '.join(self._UNITS)}"
            )
        return f

    def to(self, unit: str) -> float:
        """The value as a plain number in that unit: Rate(1.5, "Gbps").to("Mbps") gives 1500.0.
        ValueError for a unit this kind does not have."""
        return self.value / self._factor(unit)

    def _new(self, base_value: float) -> Self:
        return type(self)(base_value, self._BASE)

    def _same(self, other: object, op: str) -> None:
        """Stop unless other is of the kind of self. A class that an engineer derives from a kind
        (class Uplink(Rate)) is still that kind, on either side."""
        if not (isinstance(other, type(self)) or isinstance(self, type(other))):
            raise refuse(op, self, other)

    def _times(self, other: object, op: str) -> float:
        """other as the plain number that scales self, or stop."""
        if not _is_number(other):
            raise refuse(op, self, other)
        return float(other)  # type: ignore[arg-type]

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, _Quantity)
            and type(other) is type(self)
            and math.isclose(self.value, other.value, abs_tol=1e-9)
        )

    def __hash__(self) -> int:
        # Rounded to 9 significant digits, so values equal by isclose
        # (like 1Gbps + 500Mbps and 1.5Gbps) almost always hash the same.
        return hash((type(self).__name__, float(f"{self.value:.9g}")))

    def __lt__(self, other: Self) -> bool:
        self._same(other, "<")
        return self.value < other.value

    def __le__(self, other: Self) -> bool:
        self._same(other, "<=")
        return self.value <= other.value

    def __gt__(self, other: Self) -> bool:
        self._same(other, ">")
        return self.value > other.value

    def __ge__(self, other: Self) -> bool:
        self._same(other, ">=")
        return self.value >= other.value

    def __repr__(self) -> str:
        # twelve digits: a time measured as 2.1 ms shows 0.0021, not 0.0021000000000000003
        return f'{type(self).__name__}({float(f"{self.value:.12g}")!r}, "{self._BASE}")'

    def __str__(self) -> str:
        unit = self._BASE if self.value == 0 else self._SHOW[0]
        for u in self._SHOW:
            if abs(self.to(u)) >= 1:
                unit = u
        return _num(self.to(unit)) + unit


class _Linear(_Quantity):
    """A kind that adds and subtracts like a plain number. A number times it
    gives the same kind. The subclasses add * and /, because Rate, Duration
    and Size accept more right-hand kinds and an operator override may not
    widen its argument."""

    __slots__ = ()

    def __add__(self, other: Self) -> Self:
        self._same(other, "+")
        return self._new(self.value + other.value)

    def __sub__(self, other: Self) -> Self:
        self._same(other, "-")
        return self._new(self.value - other.value)

    def __neg__(self) -> Self:
        return self._new(-self.value)

    def __rmul__(self, other: float) -> Self:
        return self._new(self.value * self._times(other, "*"))

    def _div(self, other: Self | float) -> float | Self:
        if isinstance(other, _Quantity):
            self._same(other, "/")
            return self.value / other.value
        return self._new(self.value / self._times(other, "/"))


class _Div(_Linear):
    """Adds X / X (a float) and X / number (an X)."""

    __slots__ = ()

    @overload
    def __truediv__(self, other: Self) -> float: ...
    @overload
    def __truediv__(self, other: float) -> Self: ...
    def __truediv__(self, other: Self | float) -> float | Self:
        return self._div(other)


class _Plain(_Div):
    """Adds X * number (an X)."""

    __slots__ = ()

    def __mul__(self, other: float) -> Self:
        return self._new(self.value * self._times(other, "*"))


class Rate(_Div):
    """Bit rate. Base unit bps. Shown in bps, kbps, Mbps or Gbps."""

    __slots__ = ()
    _UNITS = {"bps": 1.0, "kbps": 1e3, "Mbps": 1e6, "Gbps": 1e9}
    _SHOW = ("bps", "kbps", "Mbps", "Gbps")
    _BASE = "bps"

    @overload
    def __mul__(self, other: Duration) -> Size: ...
    @overload
    def __mul__(self, other: float) -> Self: ...
    def __mul__(self, other: Duration | float) -> Size | Self:
        if isinstance(other, Duration):
            return Size(self.value * other.value / 8, "B")
        return self._new(self.value * self._times(other, "*"))


class Duration(_Div):
    """Time span. Base unit s. Shown in ms, s, min, h or d (90s shows as 1.5min)."""

    __slots__ = ()
    _UNITS = {"ms": 1e-3, "s": 1.0, "min": 60.0, "h": 3600.0, "d": 86400.0}
    _SHOW = ("ms", "s", "min", "h", "d")
    _BASE = "s"

    @overload
    def __mul__(self, other: Rate) -> Size: ...
    @overload
    def __mul__(self, other: float) -> Self: ...
    def __mul__(self, other: Rate | float) -> Size | Self:
        if isinstance(other, Rate):
            return Size(self.value * other.value / 8, "B")
        return self._new(self.value * self._times(other, "*"))


class Distance(_Plain):
    """Length. Base unit m. Shown in m or km. Feet (ft) and miles (mi) can be written and asked for."""

    __slots__ = ()
    _UNITS = {"m": 1.0, "km": 1e3, "ft": 0.3048, "mi": 1609.344}
    _SHOW = ("m", "km")
    _BASE = "m"


class Frequency(_Plain):
    """Frequency. Base unit Hz. Shown in Hz, kHz, MHz or GHz."""

    __slots__ = ()
    _UNITS = {"Hz": 1.0, "kHz": 1e3, "MHz": 1e6, "GHz": 1e9}
    _SHOW = ("Hz", "kHz", "MHz", "GHz")
    _BASE = "Hz"

    @property
    def wavelength(self) -> Wavelength:
        """The wavelength of this frequency in nm, from the speed of light in a vacuum."""
        return Wavelength(LIGHT / self.value * 1e9, "nm")


class Wavelength(_Plain):
    """Wavelength of light. Base unit nm, shown in nm."""

    __slots__ = ()
    _UNITS = {"nm": 1.0}
    _SHOW = ("nm",)
    _BASE = "nm"

    @property
    def frequency(self) -> Frequency:
        """The frequency of this wavelength, from the speed of light in a vacuum."""
        return Frequency(LIGHT / (self.value * 1e-9), "Hz")


class Size(_Linear):
    """Amount of data. Base unit B (bytes). kB, MB, GB are powers of 1000,
    KiB, MiB, GiB powers of 1024. Shown in B, kB, MB or GB only."""

    __slots__ = ()
    _UNITS = {
        "B": 1.0, "kB": 1e3, "MB": 1e6, "GB": 1e9,
        "KiB": 1024.0, "MiB": 1024.0**2, "GiB": 1024.0**3,
    }
    _SHOW = ("B", "kB", "MB", "GB")
    _BASE = "B"

    def __mul__(self, other: float) -> Self:
        return self._new(self.value * self._times(other, "*"))

    @overload
    def __truediv__(self, other: Duration) -> Rate: ...
    @overload
    def __truediv__(self, other: Rate) -> Duration: ...
    @overload
    def __truediv__(self, other: Self) -> float: ...
    @overload
    def __truediv__(self, other: float) -> Self: ...
    def __truediv__(self, other: Duration | Rate | Self | float) -> Rate | Duration | float | Self:
        if isinstance(other, Duration):
            return Rate(self.value * 8 / other.value, "bps")
        if isinstance(other, Rate):
            return Duration(self.value * 8 / other.value, "s")
        return self._div(other)


class Percent(_Plain):
    """Percentage. Base unit pct. Values below 0 or above 100 are allowed."""

    __slots__ = ()
    _UNITS = {"pct": 1.0}
    _SHOW = ("pct",)
    _BASE = "pct"

    @property
    def fraction(self) -> float:
        """The value as a fraction: 25 percent gives 0.25."""
        return self.value / 100


class Traffic(_Plain):
    """Telephone traffic. Base unit erl (erlangs)."""

    __slots__ = ()
    _UNITS = {"erl": 1.0}
    _SHOW = ("erl",)
    _BASE = "erl"


class PacketRate(_Plain):
    """Packets per second. Base unit pps."""

    __slots__ = ()
    _UNITS = {"pps": 1.0}
    _SHOW = ("pps",)
    _BASE = "pps"


class Gain(_Quantity):
    """A gain or loss. Base unit dB; dBi is the same number. Shown in dB."""

    __slots__ = ()
    _UNITS = {"dB": 1.0, "dBi": 1.0}
    _SHOW = ("dB",)
    _BASE = "dB"

    @overload
    def __add__(self, other: Gain) -> Gain: ...
    @overload
    def __add__(self, other: Power) -> Power: ...
    def __add__(self, other: Gain | Power) -> Gain | Power:
        if isinstance(other, Power):
            return Power(other.value + self.value, "dBm")
        self._same(other, "+")
        return Gain(self.value + other.value, "dB")

    def __sub__(self, other: Gain) -> Gain:
        self._same(other, "-")
        return Gain(self.value - other.value, "dB")

    def __neg__(self) -> Gain:
        return Gain(-self.value, "dB")

    def __mul__(self, other: float) -> Gain:
        return Gain(self.value * self._times(other, "*"), "dB")

    def __rmul__(self, other: float) -> Gain:
        return Gain(self.value * self._times(other, "*"), "dB")

    def __truediv__(self, other: float) -> Gain:
        return Gain(self.value / self._times(other, "/"), "dB")


class Power(_Quantity):
    """A power level. Base unit dBm. dBW is dBm - 30. mW and W must be above
    zero. Shown in dBm. Power + Power is refused: use combine(). -X, X * number
    and X / anything are refused too: a level is a logarithm."""

    __slots__ = ()
    _UNITS = {"dBm": 0.0, "dBW": 30.0, "mW": 0.0, "W": 30.0}  # offset in dB to reach dBm
    _SHOW = ("dBm",)
    _BASE = "dBm"

    def _to_base(self, value: float, unit: str) -> float:
        off = self._factor(unit)
        if unit in ("mW", "W"):
            if value <= 0:
                raise ValueError(f"Power in {unit} must be above zero, got {value}")
            value = 10 * math.log10(value)
        return value + off

    def to(self, unit: str) -> float:
        """The level as a plain number in dBm, dBW, mW or W: Power(0, "dBm").to("mW") gives 1.0."""
        db = self.value - self._factor(unit)
        return 10 ** (db / 10) if unit in ("mW", "W") else db

    def __add__(self, other: Gain) -> Power:
        if not isinstance(other, Gain):
            raise refuse("+", self, other, "Use combine(a, b) to add two power levels." if isinstance(other, Power) else "")
        return Power(self.value + other.value, "dBm")

    @overload
    def __sub__(self, other: Power) -> Gain: ...
    @overload
    def __sub__(self, other: Gain) -> Power: ...
    def __sub__(self, other: Power | Gain) -> Gain | Power:
        if isinstance(other, Power):
            return Gain(self.value - other.value, "dB")
        if not isinstance(other, Gain):
            raise refuse("-", self, other)
        return Power(self.value - other.value, "dBm")

    if not TYPE_CHECKING:
        # A level in dBm is a logarithm: -X, X * number and X / anything mean nothing. The check
        # refuses them because these methods are hidden from it; a run with no check gets
        # Bogolang's words, not Python's (DESIGN.md 74.3).
        def __neg__(self):
            raise TypeError(f"cannot use - on {type(self).__name__}")

        def __mul__(self, other):
            raise refuse("*", self, other)

        __rmul__ = __mul__

        def __truediv__(self, other):
            raise refuse("/", self, other)


def combine(a: Power, b: Power) -> Power:
    """Sum of two powers, added in milliwatts."""
    return Power(a.to("mW") + b.to("mW"), "mW")


class ClockTime:
    """A time of day, "HH:MM" from 00:00 to 23:59. str() gives 02:00."""

    __slots__ = ("hour", "minute")

    def __init__(self, text: str) -> None:
        m = re.fullmatch(r"(\d\d):(\d\d)", text)
        if m is None or int(m[1]) > 23 or int(m[2]) > 59:
            raise ValueError(f"time must be HH:MM from 00:00 to 23:59, got {text!r}")
        self.hour: Final = int(m[1])
        self.minute: Final = int(m[2])

    def _key(self) -> int:
        return self.hour * 60 + self.minute

    def __eq__(self, other: object) -> bool:
        return isinstance(other, ClockTime) and self._key() == other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __lt__(self, other: ClockTime) -> bool:
        if not isinstance(other, ClockTime):
            raise refuse("<", self, other)
        return self._key() < other._key()

    def __le__(self, other: ClockTime) -> bool:
        if not isinstance(other, ClockTime):
            raise refuse("<=", self, other)
        return self._key() <= other._key()

    def __gt__(self, other: ClockTime) -> bool:
        if not isinstance(other, ClockTime):
            raise refuse(">", self, other)
        return self._key() > other._key()

    def __ge__(self, other: ClockTime) -> bool:
        if not isinstance(other, ClockTime):
            raise refuse(">=", self, other)
        return self._key() >= other._key()

    def __str__(self) -> str:
        return f"{self.hour:02d}:{self.minute:02d}"

    def __repr__(self) -> str:
        return f'ClockTime("{self}")'


# For the reader: every unit suffix and its class. Not part of __all__.
UNITS: dict[str, type] = {
    u: k
    for k in (Rate, Duration, Distance, Power, Gain, Frequency, Wavelength,
              Size, Percent, Traffic, PacketRate)
    for u in k._UNITS
}
