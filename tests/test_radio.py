"""Radio estimates (DESIGN.md 24.4): ITU-R P.838-3 and P.530-12."""
from __future__ import annotations

import math

import pytest

from bogolang.radio import _k_alpha, _ratio, rain_availability, rain_fade
from bogolang.units import Distance, Frequency, Gain, Percent

KM10 = Distance(10, "km")
GHZ10 = Frequency(10, "GHz")

# Printed in ITU-R P.838-3 Table 5: GHz -> (kH, alphaH, kV, alphaV).
TABLE5 = {
    1: (0.0000259, 0.9691, 0.0000308, 0.8592),
    4: (0.0001071, 1.6009, 0.0002461, 1.2476),
    6: (0.0007056, 1.5900, 0.0004878, 1.5728),
    10: (0.01217, 1.2571, 0.01129, 1.2156),
    15: (0.04481, 1.1233, 0.05008, 1.0440),
    20: (0.09164, 1.0568, 0.09611, 0.9847),
    30: (0.2403, 0.9485, 0.2291, 0.9129),
    40: (0.4431, 0.8673, 0.4274, 0.8421),
    60: (0.8606, 0.7656, 0.8515, 0.7486),
    80: (1.1704, 0.7115, 1.1668, 0.7021),
    100: (1.3671, 0.6815, 1.3680, 0.6765),
}


@pytest.mark.parametrize("ghz", TABLE5)
def test_k_alpha_match_the_printed_table(ghz: int) -> None:
    kh, ah, kv, av = TABLE5[ghz]
    for vertical, k, a in ((False, kh, ah), (True, kv, av)):
        got_k, got_a = _k_alpha(ghz, vertical)
        assert got_k == pytest.approx(k, rel=1e-3)
        assert got_a == pytest.approx(a, abs=1.5e-4)


def test_rain_fade_hand_worked() -> None:
    # 10 GHz H, 10 km, 50 mm/h: gamma = 0.01217 * 50^1.2571 = 1.6637 dB/km,
    # d0 = 35 e^-0.75 = 16.533 km, r = 1 / (1 + 10 / 16.533), A = 10.366 dB.
    assert rain_fade(KM10, GHZ10, 50).value == pytest.approx(10.366, rel=1e-3)
    # 40 GHz H, 5 km, 150 mm/h: d0 uses 100 mm/h, 35 e^-1.5 = 7.810 km;
    # gamma = 0.4431 * 150^0.8673 = 34.184 dB/km, A = 104.20 dB.
    assert rain_fade(Distance(5, "km"), Frequency(40, "GHz"), 150).value == pytest.approx(
        104.20, rel=1e-3)


def test_rain_fade_physics() -> None:
    assert rain_fade(KM10, GHZ10, 0) == Gain(0, "dB")
    assert rain_fade(KM10, GHZ10, 40) < rain_fade(KM10, GHZ10, 80)
    assert rain_fade(Distance(5, "km"), GHZ10, 50) < rain_fade(KM10, GHZ10, 50)
    assert rain_fade(KM10, GHZ10, 50) < rain_fade(KM10, Frequency(20, "GHz"), 50)
    # Raindrops are flattened: vertical waves lose less.
    for ghz in (10, 15, 23, 38):
        f = Frequency(ghz, "GHz")
        assert rain_fade(KM10, f, 50, "vertical") < rain_fade(KM10, f, 50, "horizontal")


def test_polarization_spellings() -> None:
    h = rain_fade(KM10, GHZ10, 50)
    v = rain_fade(KM10, GHZ10, 50, "vertical")
    for name in ("horizontal", "H", "h", "Horizontal"):
        assert rain_fade(KM10, GHZ10, 50, name) == h
    for name in ("V", "v", "VERTICAL"):
        assert rain_fade(KM10, GHZ10, 50, name) == v


@pytest.mark.parametrize("args, text", [
    ((KM10, GHZ10, 50, "circular"), "polarization"),
    ((KM10, Frequency(0.9, "GHz"), 50), "1 to 100 GHz"),
    ((KM10, Frequency(101, "GHz"), 50), "1 to 100 GHz"),
    ((Distance(0, "km"), GHZ10, 50), "60 km"),
    ((Distance(-1, "km"), GHZ10, 50), "60 km"),
    ((Distance(60.1, "km"), GHZ10, 50), "60 km"),
    ((KM10, GHZ10, -1), "negative"),
])
def test_rain_fade_errors(args: tuple[Distance, Frequency, float], text: str) -> None:
    with pytest.raises(ValueError, match=text):
        rain_fade(*args)


def test_limits_accepted() -> None:
    rain_fade(Distance(60, "km"), Frequency(1, "GHz"), 50)
    rain_fade(Distance(1, "m"), Frequency(100, "GHz"), 50)


@pytest.mark.parametrize("latitude", [0.0, 45.0, -35.0])
@pytest.mark.parametrize("p", [0.01, 0.003, 0.1])
def test_availability_round_trip(p: float, latitude: float) -> None:
    a001 = rain_fade(KM10, Frequency(18, "GHz"), 60).value
    margin = Gain(a001 * _ratio(p, latitude), "dB")
    got = rain_availability(margin, KM10, Frequency(18, "GHz"), 60, latitude=latitude)
    assert isinstance(got, Percent)
    assert got.value == pytest.approx(100 - p, abs=1e-9)


def test_latitude_forms() -> None:
    # p = 0.01 gives about A0.01 in both forms, 0.12 * 100^0.46 and 0.07 * 100^0.577.
    assert _ratio(0.01, 45) == pytest.approx(0.12 * 100**0.46)
    assert _ratio(0.01, 0) == pytest.approx(0.07 * 100**0.577)
    assert _ratio(0.1, 29.9) != _ratio(0.1, 30)
    margin = rain_fade(KM10, GHZ10, 50)
    assert rain_availability(margin, KM10, GHZ10, 50, latitude=0).value == pytest.approx(99.99, abs=5e-4)


def test_availability_limits() -> None:
    a001 = rain_fade(KM10, GHZ10, 50).value
    big = Gain(a001 * _ratio(0.001, 0) + 0.1, "dB")
    small = Gain(a001 * _ratio(1, 0) - 0.1, "dB")
    assert rain_availability(big, KM10, GHZ10, 50, latitude=0) == Percent(99.999, "pct")
    assert rain_availability(small, KM10, GHZ10, 50, latitude=0) == Percent(99.0, "pct")
    assert rain_availability(Gain(1, "dB"), KM10, GHZ10, 0, latitude=0) == Percent(99.999, "pct")
    # More margin, more availability.
    assert (rain_availability(Gain(10, "dB"), KM10, GHZ10, 50, latitude=0)
            < rain_availability(Gain(20, "dB"), KM10, GHZ10, 50, latitude=0))


@pytest.mark.parametrize("margin", [Gain(0, "dB"), Gain(-3, "dB")])
def test_availability_margin_errors(margin: Gain) -> None:
    with pytest.raises(ValueError, match="margin"):
        rain_availability(margin, KM10, GHZ10, 50, latitude=0)


def test_availability_passes_on_rain_fade_errors() -> None:
    with pytest.raises(ValueError, match="1 to 100 GHz"):
        rain_availability(Gain(20, "dB"), KM10, Frequency(200, "GHz"), 50, latitude=0)
    with pytest.raises(ValueError, match="latitude"):
        rain_availability(Gain(20, "dB"), KM10, GHZ10, 50, latitude=91)


def test_result_types() -> None:
    assert isinstance(rain_fade(KM10, GHZ10, 50), Gain)
    assert isinstance(rain_availability(Gain(20, "dB"), KM10, GHZ10, 50, latitude=0), Percent)
    assert math.isfinite(rain_availability(Gain(20, "dB"), KM10, GHZ10, 50, latitude=0).value)


def test_the_latitude_must_be_given() -> None:
    with pytest.raises(TypeError, match="latitude"):
        rain_availability(Gain(20, "dB"), KM10, GHZ10, 50)  # type: ignore[call-arg]
