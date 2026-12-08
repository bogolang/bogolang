"""Optical readings from `show interfaces transceiver detail` (DESIGN.md 24.2), and on Junos from
`show interfaces diagnostics optics | display xml` (DESIGN.md 30.3).

Read-only: one session, one show command. With BOGO_REPLAY set, the saved output is read.
ntc-templates 9.3.0 has no template for the detail form (its IOS template reads the short form,
without the limits), so the tables are read here, each by its header.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from bogolang import junosxml, platforms
from bogolang.device import Device, Output, ssh
from bogolang.net import Intf
from bogolang.units import Power

__all__ = ["OpticReading", "optics"]

_NO_LIGHT = -40.0
# words in a table's header -> the table; the transmit and receive headers come before Current
_TABLES = (("Transmit Power", "tx"), ("Receive Power", "rx"), ("Temperature", "temp"),
           ("Voltage", "volt"), ("Current", "current"))
_FLAG = re.compile(r"[+-]{1,2}")  # ++ high alarm, + high warning, - low warning, -- low alarm

# one reading: the value, then high alarm, high warn, low warn, low alarm (None for N/A)
_Values = list[float | None]


@dataclass
class OpticReading:
    """The optical reading of one port, from optics(). A value the device does not give is None.

    tx, rx: transmit and receive levels in dBm
    temperature: the module temperature in degrees Celsius
    rx_low, rx_high, tx_low, tx_high: the device's low and high alarm thresholds
    status: from rx against its thresholds: "ok", "low", "high", "no light" (-40 dBm or less), or
    "unknown" when rx or a threshold is missing
    lane: the lane of a multi-lane optic (Junos), else None"""

    port: Intf
    tx: Power | None
    rx: Power | None
    temperature: float | None
    rx_low: Power | None
    rx_high: Power | None
    tx_low: Power | None
    tx_high: Power | None
    status: str
    lane: int | None = None  # one reading per lane of a multi-lane optic (DESIGN.md 30.3)

    def __repr__(self) -> str:
        return f"OpticReading({self.port} tx {self.tx} rx {self.rx}, {self.status})"


def _number(token: str) -> float | None:
    if token.upper() in ("N/A", "NA"):
        return None
    return float(token.rstrip("+-"))  # a flag written against the value: -40.0--


def _values(tokens: list[str]) -> _Values | None:
    """The numbers of a data line, flags and (A2D readouts) left out. None for a line it cannot read."""
    try:
        return [_number(t) for t in tokens if not _FLAG.fullmatch(t) and not t.startswith("(")]
    except ValueError:
        return None


def _read(text: str) -> dict[Intf, dict[str, _Values]]:
    """Port -> table -> values. Lines it does not know are skipped."""
    found: dict[Intf, dict[str, _Values]] = {}
    table = ""
    for line in text.splitlines():
        if not line.strip():
            continue
        if line[0].isspace():  # a header line: it may name the next table
            table = next((t for words, t in _TABLES if words in line), table)
            continue
        first, *rest = line.split()
        try:
            port = Intf(first)
        except ValueError:
            continue
        if not port.numbers:  # Intf also takes a plain word, as in "Port (Celsius)"
            continue
        values = _values(rest)
        if table and values:
            found.setdefault(port, {})[table] = values
    return found


def _power(values: _Values | None, i: int) -> Power | None:
    v = values[i] if values is not None and len(values) > i else None
    return None if v is None else Power(v, "dBm")


def _status(rx: Power | None, low: Power | None, high: Power | None) -> str:
    if rx is None:
        return "unknown"
    if rx.value <= _NO_LIGHT:  # -inf included
        return "no light"
    if low is not None and rx < low:
        return "low"
    if high is not None and rx > high:
        return "high"
    return "ok" if low is not None and high is not None else "unknown"


def _dbm(e: ET.Element, *names: str) -> Power | None:
    """A level in dBm from the first of these elements. Junos writes "- Inf" when there is no light."""
    t = junosxml.text(e, *names).replace(" ", "")
    try:
        return Power(float(t), "dBm") if t else None
    except ValueError:
        return None


def _celsius(e: ET.Element) -> float | None:
    for m in junosxml.kids(e, "module-temperature"):
        found = re.match(r"-?\d+(?:\.\d+)?", junosxml.attr(m, "celsius") or (m.text or "").strip())
        return float(found.group()) if found else None
    return None


def _junos(out: Output) -> list[OpticReading]:
    """One reading per optic, or one per lane of an optic with lanes (DESIGN.md 30.3). The limits are the
    alarm thresholds, as on IOS."""
    found: list[OpticReading] = []
    for p in junosxml.kids(junosxml.reply(out, "interface-information"), "physical-interface"):
        for o in junosxml.kids(p, "optics-diagnostics"):
            port = Intf.exact(junosxml.text(p, "name"))
            rx_low, rx_high = _dbm(o, "laser-rx-power-low-alarm-threshold-dbm"), _dbm(o, "laser-rx-power-high-alarm-threshold-dbm")
            tx_low, tx_high = _dbm(o, "laser-tx-power-low-alarm-threshold-dbm"), _dbm(o, "laser-tx-power-high-alarm-threshold-dbm")
            lanes = junosxml.kids(o, "optics-diagnostics-lane-values")
            for x, lane in [(v, junosxml.text(v, "lane-index")) for v in lanes] or [(o, "")]:
                tx = _dbm(x, "laser-output-power-dbm")
                rx = _dbm(x, "laser-rx-optical-power-dbm", "rx-signal-avg-optical-power-dbm")
                if tx is None and rx is None:
                    continue
                found.append(OpticReading(port, tx, rx, _celsius(o), rx_low, rx_high, tx_low, tx_high,
                                          _status(rx, rx_low, rx_high), int(lane) if lane.isdigit() else None))
    return sorted(found, key=lambda r: (r.port, -1 if r.lane is None else r.lane))


def optics(d: Device) -> list[OpticReading]:
    """The optical readings of d, one per port with a transmit or receive reading, sorted by port."""
    platforms.need(d, "optics", "optics()")
    with ssh(d) as s:
        answer = s.show(platforms.command(d, "optics") or "")
    if d.platform == "junos":
        return _junos(answer)
    text = answer.text
    out: list[OpticReading] = []
    for port, t in _read(text).items():
        tx, rx = t.get("tx"), t.get("rx")
        txp, rxp = _power(tx, 0), _power(rx, 0)
        if txp is None and rxp is None:
            continue
        temp = t.get("temp")
        rx_low, rx_high = _power(rx, 4), _power(rx, 1)
        out.append(OpticReading(port, txp, rxp, temp[0] if temp else None, rx_low, rx_high,
                                _power(tx, 4), _power(tx, 1), _status(rxp, rx_low, rx_high)))
    return sorted(out, key=lambda r: r.port)
