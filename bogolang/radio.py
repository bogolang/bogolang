"""Radio estimates (DESIGN.md 24.4): the loss that rain adds on a hop.

ITU-R P.838-3 gives the loss per kilometre, ITU-R P.530-12 the effective
length of the hop and the loss for other shares of the year. These are
estimates for planning, not guarantees.
"""
from __future__ import annotations

import math
from typing import Final

from bogolang.units import Distance, Frequency, Gain, Percent

__all__ = ["rain_fade", "rain_availability"]

# ITU-R P.838-3, Tables 1 to 4: (a_j, b_j, c_j) for each term, then m and c.
# log10 k = sum a_j exp(-((log10 f - b_j) / c_j)^2) + m_k log10 f + c_k
# alpha   = sum a_j exp(-((log10 f - b_j) / c_j)^2) + m_a log10 f + c_a
_Table = tuple[tuple[tuple[float, float, float], ...], float, float]
_KH: Final[_Table] = (((-5.33980, -0.10008, 1.13098), (-0.35351, 1.26970, 0.45400),
                       (-0.23789, 0.86036, 0.15354), (-0.94158, 0.64552, 0.16817)),
                      -0.18961, 0.71147)
_KV: Final[_Table] = (((-3.80595, 0.56934, 0.81061), (-3.44965, -0.22911, 0.51059),
                       (-0.39902, 0.73042, 0.11899), (0.50167, 1.07319, 0.27195)),
                      -0.16398, 0.63297)
_AH: Final[_Table] = (((-0.14318, 1.82442, -0.55187), (0.29591, 0.77564, 0.19822),
                       (0.32177, 0.63773, 0.13164), (-5.37610, -0.96230, 1.47828),
                       (16.1721, -3.29980, 3.43990)),
                      0.67849, -1.95537)
_AV: Final[_Table] = (((-0.07771, 2.33840, -0.76284), (0.56727, 0.95545, 0.54039),
                       (-0.20238, 1.14520, 0.26809), (-48.2991, 0.791669, 0.116226),
                       (48.5833, 0.791459, 0.116479)),
                      -0.053739, 0.83433)


def _sum(table: _Table, ghz: float) -> float:
    terms, m, c = table
    x = math.log10(ghz)
    return sum(a * math.exp(-(((x - b) / w) ** 2)) for a, b, w in terms) + m * x + c


def _vertical(polarization: str) -> bool:
    p = polarization.strip().lower()
    if p not in ("horizontal", "h", "vertical", "v"):
        raise ValueError(f"polarization must be 'horizontal' or 'vertical', got {polarization!r}")
    return p in ("vertical", "v")


def _k_alpha(ghz: float, vertical: bool) -> tuple[float, float]:
    """k and alpha of ITU-R P.838-3 at a frequency in GHz (1 to 1000)."""
    k_table, a_table = (_KV, _AV) if vertical else (_KH, _AH)
    return 10 ** _sum(k_table, ghz), _sum(a_table, ghz)


def _a001(distance: Distance, freq: Frequency, rain_rate: float, polarization: str) -> float:
    vertical = _vertical(polarization)
    ghz = freq.to("GHz")
    if not 1 <= ghz <= 100:
        raise ValueError(f"the rain method covers 1 to 100 GHz, got {freq}")
    km = distance.to("km")
    if not 0 < km <= 60:
        raise ValueError(f"distance must be above 0 and at most 60 km (the limit of ITU-R P.530), "
                         f"got {distance}")
    if rain_rate < 0:
        raise ValueError(f"rain rate cannot be negative, got {rain_rate} mm/h")
    k, alpha = _k_alpha(ghz, vertical)
    gamma = k * math.pow(rain_rate, alpha)
    d0 = 35 * math.exp(-0.015 * min(rain_rate, 100.0))
    return gamma * km / (1 + km / d0)


def rain_fade(distance: Distance, freq: Frequency, rain_rate: float,
              polarization: str = "horizontal") -> Gain:
    """Loss that rain adds on a line-of-sight hop, exceeded for 0.01 percent
    of an average year, as a positive Gain in dB.

    rain_rate is R0.01 in mm/h: the rain rate passed for 0.01 percent of the
    year at the site, from the ITU-R P.837 maps or local records.

    Loss per km: gamma = k * R^alpha, k and alpha from ITU-R P.838-3.
    Effective length, ITU-R P.530-12 section 2.4.1: r = 1 / (1 + d / d0),
    d0 = 35 exp(-0.015 R0.01) km (R0.01 capped at 100 mm/h in d0), and
    A0.01 = gamma * d * r. P.530-12 says the method holds at least up to
    40 GHz and 60 km; Bogolang accepts 1 to 100 GHz and up to 60 km.

    This is an estimate. It counts rain only, not multipath fading,
    obstruction or equipment failure.
    """
    return Gain(_a001(distance, freq, rain_rate, polarization), "dB")


def _ratio(p: float, latitude: float) -> float:
    """Ap / A0.01 for p percent, ITU-R P.530-12 section 2.4.1."""
    lg = math.log10(p)
    if abs(latitude) >= 30:
        return 0.12 * math.pow(p, -(0.546 + 0.043 * lg))
    return 0.07 * math.pow(p, -(0.855 + 0.139 * lg))


def rain_availability(margin: Gain, distance: Distance, freq: Frequency, rain_rate: float,
                      polarization: str = "horizontal", *, latitude: float) -> Percent:
    """Share of an average year the hop stays up against rain, given its
    fade margin.

    From ITU-R P.530-12: Ap = A0.01 * 0.12 p^-(0.546 + 0.043 log10 p) at
    latitudes of 30 degrees or more (north or south), and
    Ap = A0.01 * 0.07 p^-(0.855 + 0.139 log10 p) below 30 degrees, for p
    from 0.001 to 1 percent. latitude is the latitude of the hop in degrees,
    north or south. It must be given: the two forms differ, and no place
    on Earth is a fair default for every engineer. The p where Ap equals the margin is found by
    bisection and the result is 100 - p.

    The method cannot promise more than 99.999 percent: a larger margin
    gives 99.999. A margin below the fade at p = 1 gives 99.0, which means
    99 percent or less.

    This is an estimate. It counts rain only, not multipath fading,
    obstruction or equipment failure.
    """
    if margin.value <= 0:
        raise ValueError(f"fade margin must be above 0 dB, got {margin}")
    if not -90 <= latitude <= 90:
        raise ValueError(f"latitude must be from -90 to 90 degrees, got {latitude}")
    a001 = _a001(distance, freq, rain_rate, polarization)
    m = margin.value
    if m >= a001 * _ratio(0.001, latitude):
        return Percent(99.999, "pct")
    if m <= a001 * _ratio(1.0, latitude):
        return Percent(99.0, "pct")
    lo, hi = -3.0, 0.0  # log10 p; Ap falls as p grows
    for _ in range(60):
        mid = (lo + hi) / 2
        if a001 * _ratio(10**mid, latitude) > m:
            lo = mid
        else:
            hi = mid
    return Percent(100 - 10 ** ((lo + hi) / 2), "pct")
