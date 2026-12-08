from __future__ import annotations
from typing import overload


class Gain:
    def __init__(self, db: float) -> None:
        self.db = db

    def __add__(self, other: Gain) -> Gain:
        return Gain(self.db + other.db)


class Power:
    def __init__(self, dbm: float) -> None:
        self.dbm = dbm

    @overload
    def __sub__(self, other: Power) -> Gain: ...
    @overload
    def __sub__(self, other: Gain) -> Power: ...
    def __sub__(self, other: Power | Gain) -> Gain | Power:
        if isinstance(other, Power):
            return Gain(self.dbm - other.dbm)
        return Power(self.dbm - other.db)

    def __add__(self, other: Gain) -> Power:
        return Power(self.dbm + other.db)


class Rate:
    def __init__(self, bps: float) -> None:
        self.bps = bps

    def __add__(self, other: Rate) -> Rate:
        return Rate(self.bps + other.bps)


def margin(rx: Power, sensitivity: Power) -> Gain:
    return rx - sensitivity


def total_loss(n: int) -> float:
    g = Gain(0.0)
    i = 0
    while i < n:
        g = g + Gain(0.5)
        i += 1
    return (Power(-3.0) - g - Power(-90.0)).db
