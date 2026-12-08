"""Telecom maths (DESIGN.md 5.3): radio, fibre, traffic, voice and ports.

Every function takes and returns the unit types. A loss is a Gain with a
positive value in dB.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Final

from bogolang.units import (
    LIGHT, Distance, Duration, Frequency, Gain, Percent, Power, Rate, Traffic, Wavelength,
)

__all__ = ["Budget", "fspl", "fresnel", "link_budget", "fibre_loss", "eirp", "erlang_b",
           "erlang_c", "mos", "codec_bandwidth", "port_of", "service_of"]


def _radio_check(distance: Distance, freq: Frequency) -> None:
    if distance.value <= 0:
        raise ValueError(f"distance must be above zero, got {distance}")
    if freq.value <= 0:
        raise ValueError(f"frequency must be above zero, got {freq}")


def fspl(distance: Distance, freq: Frequency) -> Gain:
    """Free-space path loss, as a positive loss in dB.

    FSPL = 20 log10(d) + 20 log10(f) + 20 log10(4 pi / c), d in m, f in Hz
    (ITU-R P.525: L = 32.45 + 20 log10(f MHz) + 20 log10(d km); the constant
    comes from the speed of light, 32.448, and is not rounded here).
    """
    _radio_check(distance, freq)
    return Gain(20 * math.log10(distance.value) + 20 * math.log10(freq.value)
                + 20 * math.log10(4 * math.pi / LIGHT), "dB")


def fresnel(distance: Distance, freq: Frequency, zone: int = 1) -> Distance:
    """Radius of Fresnel zone n at the middle of the hop.

    r = sqrt(n * wavelength * d1 * d2 / d), which at the middle (d1 = d2 = d/2)
    is sqrt(n * wavelength * d / 4) (ITU-R P.530, P.526).
    """
    _radio_check(distance, freq)
    if zone < 1:
        raise ValueError(f"Fresnel zone must be 1 or more, got {zone}")
    wavelength = LIGHT / freq.value
    return Distance(math.sqrt(zone * wavelength * distance.value / 4), "m")


@dataclass(frozen=True)
class Budget:
    """Result of link_budget(): received level and margin over the sensitivity."""

    rx: Power
    margin: Gain

    @property
    def ok(self) -> bool:
        """True when the link closes: the margin is 0 dB or more."""
        return self.margin.value >= 0

    def __str__(self) -> str:
        state = "closes" if self.ok else "does not close"
        return f"rx {self.rx}, margin {self.margin}: the link {state}"


def link_budget(tx: Power, gains: list[Gain], losses: list[Gain], sensitivity: Power) -> Budget:
    """rx = tx + sum(gains) - sum(losses); margin = rx - sensitivity.

    Losses are given as positive numbers. A gain may be negative.
    """
    for loss in losses:
        if loss.value < 0:
            raise ValueError(f"a loss is given as a positive number, got {loss}")
    total = Gain(sum(g.value for g in gains) - sum(x.value for x in losses), "dB")
    rx = tx + total
    return Budget(rx, rx - sensitivity)


# nominal nm -> dB per km. Planning values (ITU-T G.651.1, G.652, TIA-568).
_FIBRE: Final = {850: 3.0, 1300: 1.0, 1310: 0.35, 1550: 0.22, 1625: 0.25}


def fibre_loss(distance: Distance, wavelength: Wavelength, connectors: int, splices: int, *,
               per_km: Gain | None = None, per_connector: Gain = Gain(0.5, "dB"),
               per_splice: Gain = Gain(0.1, "dB")) -> Gain:
    """Planned loss of a fibre run: km * per_km + connectors * per_connector
    + splices * per_splice (the TIA-568 / IEC 61280-4 loss budget method).

    Without per_km the attenuation comes from the wavelength (15 nm either
    side): 850 nm 3.0 dB/km, 1300 nm 1.0 dB/km (multimode), 1310 nm 0.35,
    1550 nm 0.22, 1625 nm 0.25 dB/km (single-mode). 1300 and 1310 overlap:
    the nearest nominal wins, and 1305 nm counts as 1300 (multimode).
    These are planning values. The real loss of a fibre is what a
    measurement (light source and power meter, or OTDR) says.
    """
    if distance.value < 0:
        raise ValueError(f"distance cannot be negative, got {distance}")
    if connectors < 0 or splices < 0:
        raise ValueError(f"connectors and splices cannot be negative, got {connectors} and {splices}")
    if per_km is None:
        nm = wavelength.value
        near = min(_FIBRE, key=lambda k: abs(k - nm))
        if abs(near - nm) > 15:
            known = ", ".join(f"{k} nm" for k in _FIBRE)
            raise ValueError(f"no planning value for {wavelength}: give per_km, or use one of {known}")
        per_km = Gain(_FIBRE[near], "dB")
    return per_km * distance.to("km") + per_connector * connectors + per_splice * splices


def eirp(tx: Power, antenna: Gain, cable_loss: Gain) -> Power:
    """EIRP = tx - cable loss + antenna gain (ITU-R definition, in dBm)."""
    if cable_loss.value < 0:
        raise ValueError(f"cable loss is given as a positive number, got {cable_loss}")
    return tx - cable_loss + antenna


def erlang_b(traffic: Traffic, lines: int) -> Percent:
    """Blocking probability of offered traffic A on N lines (Erlang B).

    Stable recurrence (ITU-T E.520 / Teletraffic Engineering Handbook, ITU-D):
    B(0) = 1, B(n) = A * B(n-1) / (n + A * B(n-1)). No factorials.
    """
    a = traffic.value
    if a < 0 or lines < 0:
        raise ValueError(f"traffic and lines cannot be negative, got {traffic} and {lines}")
    b = 1.0
    for n in range(1, lines + 1):
        b = a * b / (n + a * b)
    return Percent(b * 100, "pct")


def erlang_c(traffic: Traffic, agents: int) -> Percent:
    """Probability that a call waits (Erlang C), from Erlang B:
    C = N * B / (N - A * (1 - B)) (Teletraffic Engineering Handbook, ITU-D).
    When A >= N the queue never empties: 100 percent.
    """
    a = traffic.value
    if a < 0 or agents < 0:
        raise ValueError(f"traffic and agents cannot be negative, got {traffic} and {agents}")
    if a >= agents:
        return Percent(100, "pct")
    b = erlang_b(traffic, agents).fraction
    return Percent(agents * b / (agents - a * (1 - b)) * 100, "pct")


# codec -> (Ie, Bpl, own delay in ms = frame + look-ahead, payload bytes, packet interval ms)
# Ie and Bpl from ITU-T G.113 Appendix I.
_CODECS: Final = {
    "G.711": (0.0, 25.1, 0.125, 160, 20),  # Bpl with packet-loss concealment (4.3 without)
    "G.722": (0.0, 25.1, 0.125, 160, 20),  # treated as G.711 for this estimate
    "G.723.1": (15.0, 16.1, 37.5, 24, 30),  # 6.3 kbit/s
    "G.726": (7.0, 25.1, 0.125, 80, 20),  # 32 kbit/s; G.113 gives no Bpl: G.711's with concealment
    "G.729A": (11.0, 19.0, 15.0, 20, 20),
}
_ALIAS: Final = {
    "g711": "G.711", "g711u": "G.711", "g711a": "G.711", "g711ulaw": "G.711",
    "g711alaw": "G.711", "pcmu": "G.711", "pcma": "G.711",
    "g722": "G.722",
    "g723": "G.723.1", "g7231": "G.723.1",
    "g726": "G.726", "g72632": "G.726",
    "g729": "G.729A", "g729a": "G.729A", "g729ab": "G.729A", "g729b": "G.729A",
}


def _codec(name: str) -> tuple[float, float, float, int, int]:
    key = _ALIAS.get(re.sub(r"[^a-z0-9]", "", name.lower()))
    if key is None:
        raise ValueError(f"unknown codec {name!r}. Known codecs: {', '.join(_CODECS)}")
    return _CODECS[key]


def mos(loss: Percent, delay: Duration, jitter: Duration, codec: str) -> float:
    """Estimated call quality (MOS, 1.0 to 4.5). It is an estimate, not a measurement.

    ITU-T G.107 E-model, simplified form (Cole and Rosenbluth, 2001):
    d = one-way delay + 2 * jitter (jitter buffer) + codec delay, in ms;
    Id = 0.024 d + 0.11 (d - 177.3) when d > 177.3;
    Ie_eff = Ie + (95 - Ie) * Ppl / (Ppl + Bpl), Ie and Bpl from ITU-T G.113 Appendix I;
    R = 93.2 - Id - Ie_eff; MOS = 1 + 0.035 R + 7e-6 R (R - 60)(100 - R) (G.107 Annex B).
    G.711 uses Bpl 25.1 (with packet-loss concealment). G.722 is treated as G.711.
    G.726 has no Bpl in G.113, so it uses G.711's value with concealment.
    """
    ie, bpl, own, _, _ = _codec(codec)
    ppl = loss.value
    if not 0 <= ppl <= 100:
        raise ValueError(f"loss must be from 0 to 100 percent, got {loss}")
    if delay.value < 0 or jitter.value < 0:
        raise ValueError(f"delay and jitter cannot be negative, got {delay} and {jitter}")
    d = delay.to("ms") + 2 * jitter.to("ms") + own
    i_d = 0.024 * d + (0.11 * (d - 177.3) if d > 177.3 else 0.0)
    ie_eff = ie + (95 - ie) * ppl / (ppl + bpl)
    r = 93.2 - i_d - ie_eff
    if r <= 0:
        return 1.0
    if r >= 100:
        return 4.5
    return round(min(4.5, max(1.0, 1 + 0.035 * r + 7e-6 * r * (r - 60) * (100 - r))), 2)


def codec_bandwidth(codec: str, layer: str = "ip") -> Rate:
    """Bandwidth of one call in one direction: (payload + headers) * 8 * packets per second.

    Headers: 40 bytes IP + UDP + RTP for "ip", plus 18 bytes Ethernet (14 + FCS 4)
    for "ethernet". 20 ms packets, 30 ms for G.723.1 (Cisco "Voice Over IP: Per
    Call Bandwidth Consumption"). G.711: 80 kbps IP, 87.2 kbps Ethernet.
    """
    head = {"ip": 40, "ethernet": 58}.get(layer)
    if head is None:
        raise ValueError(f"layer must be 'ip' or 'ethernet', got {layer!r}")
    *_, payload, interval = _codec(codec)
    return Rate((payload + head) * 8 * 1000 / interval, "bps")


# Main name first for each port. Fixed table: the same answer on every machine.
_PORTS: Final = {
    20: ("ftp-data",), 21: ("ftp",), 22: ("ssh",), 23: ("telnet",), 25: ("smtp",),
    49: ("tacacs",), 53: ("dns", "domain"), 67: ("dhcp", "bootps"), 68: ("bootpc",),
    69: ("tftp",), 80: ("http", "www"), 88: ("kerberos",), 110: ("pop3",), 123: ("ntp",),
    137: ("netbios-ns",), 138: ("netbios-dgm",), 139: ("netbios-ssn",), 143: ("imap",),
    161: ("snmp",), 162: ("snmptrap",), 179: ("bgp",), 389: ("ldap",), 443: ("https",),
    445: ("smb",), 500: ("isakmp",), 514: ("syslog",), 636: ("ldaps",), 830: ("netconf",),
    993: ("imaps",), 995: ("pop3s",), 1720: ("h323",), 1812: ("radius",),
    1813: ("radius-acct",), 2000: ("sccp",), 2049: ("nfs",), 3306: ("mysql",),
    3389: ("rdp",), 5060: ("sip",), 5061: ("sips",), 5432: ("postgres",), 5900: ("vnc",),
    5985: ("winrm",),
}
_NAMES: Final = {n: p for p, names in _PORTS.items() for n in names}


def port_of(name: str) -> int:
    """Well-known port of a service name, in any case (IANA registry)."""
    port = _NAMES.get(name.strip().lower())
    if port is None:
        raise ValueError(f"{name!r} is not a service name Bogolang knows.")
    return port


def service_of(port: int) -> str:
    """Main service name of a well-known port (IANA registry)."""
    names = _PORTS.get(port)
    if names is None:
        raise ValueError(f"port {port} is not a well-known port Bogolang knows.")
    return names[0]
