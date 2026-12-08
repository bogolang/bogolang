"""Telecom maths against published values, the error cases and the result types."""
from __future__ import annotations

import math

import pytest

from bogolang.telecom import (
    Budget, codec_bandwidth, eirp, erlang_b, erlang_c, fibre_loss, fresnel, fspl,
    link_budget, mos, port_of, service_of,
)
from bogolang.units import Distance, Duration, Frequency, Gain, Percent, Power, Rate, Traffic, Wavelength

KM, GHZ = (lambda x: Distance(x, "km")), (lambda x: Frequency(x, "GHz"))
ZERO_MS = Duration(0, "ms")


def close(a: float, b: float, tol: float = 0.01) -> bool:
    return math.isclose(a, b, abs_tol=tol)


# --- radio ---------------------------------------------------------------

def test_fspl_published() -> None:
    # ITU-R P.525: 32.44 + 20 log f(MHz) + 20 log d(km)
    loss = fspl(KM(1), GHZ(2.4))
    assert isinstance(loss, Gain) and close(loss.value, 100.05)
    assert close(fspl(KM(10), GHZ(5.8)).value, 127.7, 0.05)
    assert close(fspl(KM(1), Frequency(1, "MHz")).value, 32.44)


@pytest.mark.parametrize("d, f", [(0, 1), (-1, 1), (1, 0), (1, -2)])
def test_radio_refuses_zero_or_less(d: float, f: float) -> None:
    with pytest.raises(ValueError):
        fspl(KM(d), GHZ(f))
    with pytest.raises(ValueError):
        fresnel(KM(d), GHZ(f))


def test_fresnel() -> None:
    r = fresnel(KM(10), GHZ(5.8))
    assert isinstance(r, Distance) and close(r.value, 11.37)
    assert close(fresnel(KM(10), GHZ(5.8), 2).value, 11.3675 * math.sqrt(2))
    with pytest.raises(ValueError):
        fresnel(KM(10), GHZ(5.8), 0)


def test_link_budget() -> None:
    b = link_budget(Power(20, "dBm"), [Gain(24, "dBi"), Gain(24, "dBi")],
                    [Gain(127.72, "dB"), Gain(2, "dB")], Power(-80, "dBm"))
    assert isinstance(b, Budget) and isinstance(b.rx, Power) and isinstance(b.margin, Gain)
    assert close(b.rx.value, -61.72) and close(b.margin.value, 18.28) and b.ok
    assert "closes" in str(b) and "-61.72dBm" in str(b)
    bad = link_budget(Power(0, "dBm"), [Gain(-3, "dB")], [Gain(80, "dB")], Power(-80, "dBm"))
    assert close(bad.margin.value, -3) and not bad.ok and "does not close" in str(bad)
    assert link_budget(Power(0, "dBm"), [], [], Power(0, "dBm")).ok  # 0 dB margin closes
    with pytest.raises(ValueError):
        link_budget(Power(0, "dBm"), [], [Gain(-1, "dB")], Power(-80, "dBm"))


def test_eirp() -> None:
    e = eirp(Power(20, "dBm"), Gain(24, "dBi"), Gain(2, "dB"))
    assert isinstance(e, Power) and close(e.value, 42)
    with pytest.raises(ValueError):
        eirp(Power(20, "dBm"), Gain(24, "dBi"), Gain(-2, "dB"))


# --- fibre ---------------------------------------------------------------

@pytest.mark.parametrize("nm, per_km", [(850, 3.0), (1300, 1.0), (1310, 0.35), (1550, 0.22),
                                         (1625, 0.25), (865, 3.0), (1535, 0.22), (1320, 0.35)])
def test_fibre_loss_by_wavelength(nm: float, per_km: float) -> None:
    loss = fibre_loss(KM(10), Wavelength(nm, "nm"), 2, 3)
    assert isinstance(loss, Gain) and close(loss.value, 10 * per_km + 1.0 + 0.3)


def test_fibre_loss_options() -> None:
    w = Wavelength(1550, "nm")
    assert close(fibre_loss(KM(0), w, 0, 0).value, 0)
    assert close(fibre_loss(KM(2), Wavelength(1490, "nm"), 1, 0, per_km=Gain(0.3, "dB")).value, 1.1)
    assert close(fibre_loss(KM(1), w, 4, 2, per_connector=Gain(0.75, "dB"),
                            per_splice=Gain(0.05, "dB")).value, 0.22 + 3 + 0.1)


def test_fibre_loss_errors() -> None:
    with pytest.raises(ValueError, match="1550 nm"):
        fibre_loss(KM(1), Wavelength(1490, "nm"), 0, 0)
    with pytest.raises(ValueError):
        fibre_loss(KM(1), Wavelength(1550, "nm"), -1, 0)
    with pytest.raises(ValueError):
        fibre_loss(KM(1), Wavelength(1550, "nm"), 0, -1)
    with pytest.raises(ValueError):
        fibre_loss(KM(-1), Wavelength(1550, "nm"), 0, 0)


# --- traffic -------------------------------------------------------------

@pytest.mark.parametrize("a, n, pct, tol", [(10, 15, 3.65, 0.01), (2, 5, 3.67, 0.01),
                                            (100, 117, 1.0, 0.05), (1, 1, 50.0, 0.001)])
def test_erlang_b_tables(a: float, n: int, pct: float, tol: float) -> None:
    b = erlang_b(Traffic(a, "erl"), n)
    assert isinstance(b, Percent) and close(b.value, pct, tol)


def test_erlang_b_edges() -> None:
    assert erlang_b(Traffic(5, "erl"), 0).value == 100
    assert erlang_b(Traffic(0, "erl"), 10).value == 0
    big = erlang_b(Traffic(4500, "erl"), 5000).value  # no overflow on 5,000 lines
    assert 0 <= big < 1
    with pytest.raises(ValueError):
        erlang_b(Traffic(5, "erl"), -1)
    with pytest.raises(ValueError):
        erlang_b(Traffic(-5, "erl"), 5)


def test_erlang_c() -> None:
    c = erlang_c(Traffic(10, "erl"), 12)
    assert isinstance(c, Percent) and close(c.value, 44.9, 0.05)
    assert erlang_c(Traffic(12, "erl"), 12).value == 100
    assert erlang_c(Traffic(20, "erl"), 12).value == 100
    assert erlang_c(Traffic(0, "erl"), 3).value == 0
    with pytest.raises(ValueError):
        erlang_c(Traffic(1, "erl"), -1)
    with pytest.raises(ValueError):
        erlang_c(Traffic(-1, "erl"), 1)


# --- voice ---------------------------------------------------------------

def m(loss: float, delay: float, jitter: float = 0, codec: str = "g711") -> float:
    return mos(Percent(loss, "pct"), Duration(delay, "ms"), Duration(jitter, "ms"), codec)


def test_mos_clean_g711() -> None:
    score = m(0, 20, 2)
    assert isinstance(score, float) and 4.3 <= score <= 4.5 and score == round(score, 2)


def test_mos_monotonic() -> None:
    for codec in ("g711", "g729", "g723", "g726"):
        by_loss = [m(p, 50, 5, codec) for p in range(0, 101, 2)]
        assert by_loss == sorted(by_loss, reverse=True)
        by_delay = [m(1, d, 5, codec) for d in range(0, 1001, 10)]
        assert by_delay == sorted(by_delay, reverse=True)
        by_jitter = [m(1, 50, j, codec) for j in range(0, 301, 10)]
        assert by_jitter == sorted(by_jitter, reverse=True)


def test_mos_codecs_and_range() -> None:
    assert m(0, 50, 5, "g729") < m(0, 50, 5, "g711")
    assert m(2, 50, 5, "G.729A") < m(2, 50, 5, "G.711")
    assert m(100, 2000, 500) == 1.0
    for p in (0, 5, 30, 100):
        for d in (0, 150, 400, 5000):
            assert 1.0 <= m(p, d, 10, "g723") <= 4.5


@pytest.mark.parametrize("name", ["g711", "G.711", "G711u", "g711a", "g729", "G.729A", "g723",
                                  "G.723.1", "g726", "g722", "G722"])
def test_codec_names(name: str) -> None:
    assert 1.0 <= m(0, 0, 0, name) <= 4.5
    assert isinstance(codec_bandwidth(name), Rate)


def test_mos_errors() -> None:
    with pytest.raises(ValueError, match="G.711"):
        m(0, 0, 0, "opus")
    for bad in ((-1, 0, 0), (101, 0, 0), (0, -1, 0), (0, 0, -1)):
        with pytest.raises(ValueError):
            m(*bad)


@pytest.mark.parametrize("codec, ip, eth", [("g711", 80, 87.2), ("g729", 24, 31.2),
                                            ("g723", 17.07, 21.87), ("g726", 48, 55.2)])
def test_codec_bandwidth(codec: str, ip: float, eth: float) -> None:
    # Cisco "Voice Over IP: Per Call Bandwidth Consumption"
    assert close(codec_bandwidth(codec).to("kbps"), ip)
    assert close(codec_bandwidth(codec, "ethernet").to("kbps"), eth)


def test_codec_bandwidth_errors() -> None:
    with pytest.raises(ValueError):
        codec_bandwidth("g711", "atm")
    with pytest.raises(ValueError):
        codec_bandwidth("silk")


# --- ports ---------------------------------------------------------------

def test_ports() -> None:
    assert port_of("SSH") == 22 and port_of("domain") == 53 and port_of("bootps") == 67
    assert port_of("WWW") == 80 and port_of("netconf") == 830 and port_of("winrm") == 5985
    assert service_of(443) == "https" and service_of(53) == "dns" and service_of(80) == "http"
    assert service_of(67) == "dhcp"
    for p in (20, 21, 23, 25, 49, 69, 88, 110, 123, 137, 138, 139, 143, 161, 162, 179, 389,
              445, 500, 514, 636, 993, 995, 1720, 1812, 1813, 2000, 2049, 3306, 3389, 5060,
              5061, 5432, 5900):
        assert port_of(service_of(p)) == p


def test_ports_errors() -> None:
    with pytest.raises(ValueError, match="not a service name"):
        port_of("gopherx")
    with pytest.raises(ValueError, match="not a well-known port"):
        service_of(12345)
