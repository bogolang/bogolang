"""Optical readings, all on saved outputs (replay). Nothing connects."""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from bogolang import device
from bogolang.device import Device
from bogolang.net import IP, Intf
from bogolang.optics import OpticReading, optics
from bogolang.units import Power

LEGEND = """\
ITU Channel not available (Wavelength not available),
Transceiver is internally calibrated.
mA: milliamperes, dBm: decibels (milliwatts), NA or N/A: not applicable.
++ : high alarm, +  : high warning, -  : low warning, -- : low alarm.
A2D readouts (if they differ), are reported in parentheses.
The threshold values are calibrated.
"""


def table(title: str, unit: str, rows: str, optical: bool = False) -> str:
    top = "           Optical              " if optical else "                                "
    return f"""
{top}High Alarm  High Warn  Low Warn   Low Alarm
           {title:<21}Threshold   Threshold  Threshold  Threshold
Port       {unit:<21}{unit:<12}{unit:<11}{unit:<11}{unit}
---------  -----------------    ----------  ---------  ---------  ---------
{rows}"""


# Catalyst 9300, IOS-XE 17: Te1/1/1 ok, Te1/1/2 no light, Te1/1/3 below its low alarm,
# Te1/1/4 above its high alarm, Te1/1/10 with N/A limits (sorted after Te1/1/4).
C9300 = LEGEND + table("Temperature", "(Celsius)", """\
Te1/1/1    32.3                       75.0       70.0        0.0       -5.0
Te1/1/2    30.1                       75.0       70.0        0.0       -5.0
Te1/1/3    35.8                       75.0       70.0        0.0       -5.0
Te1/1/4    41.0                       75.0       70.0        0.0       -5.0
Te1/1/10   29.5                        N/A        N/A        N/A        N/A
""") + table("Voltage", "(Volts)", """\
Te1/1/1    3.27                       3.63       3.46       3.13       2.97
Te1/1/2    3.29                       3.63       3.46       3.13       2.97
Te1/1/3    3.28                       3.63       3.46       3.13       2.97
Te1/1/4    3.30                       3.63       3.46       3.13       2.97
Te1/1/10   3.31                        N/A        N/A        N/A        N/A
""") + table("Current", "(mA)", """\
Te1/1/1    6.3                       12.0       11.5        2.0        1.0
Te1/1/2    6.1                       12.0       11.5        2.0        1.0
Te1/1/3    6.8                       12.0       11.5        2.0        1.0
Te1/1/4    7.0                       12.0       11.5        2.0        1.0
Te1/1/10   5.9                        N/A        N/A        N/A        N/A
""") + table("Transmit Power", "(dBm)", """\
Te1/1/1    -2.4                       1.7       -1.3       -7.3      -11.3
Te1/1/2    -2.2                       1.7       -1.3       -7.3      -11.3
Te1/1/3    -2.6                       1.7       -1.3       -7.3      -11.3
Te1/1/4    -1.9                       1.7       -1.3       -7.3      -11.3
Te1/1/10   -3.0                        N/A        N/A        N/A        N/A
""", optical=True) + table("Receive Power", "(dBm)", """\
Te1/1/1    -3.1                       2.0       -1.0       -9.9      -13.9
Te1/1/2    -40.0      --              2.0       -1.0       -9.9      -13.9
Te1/1/3    -15.2      --              2.0       -1.0       -9.9      -13.9
Te1/1/4    2.6        ++              2.0       -1.0       -9.9      -13.9
Te1/1/10   -5.0                        N/A        N/A        N/A        N/A
""", optical=True)

# Catalyst 3850, IOS-XE 16: Gi1/1/2 shows minus infinity, Gi1/1/3 has a flag written against
# the value and an A2D readout, Gi1/1/4 has a temperature but no light readings (left out).
C3850 = LEGEND + table("Temperature", "(Celsius)", """\
Gi1/1/1    28.0                       85.0       80.0       -5.0      -10.0
Gi1/1/2    27.5                       85.0       80.0       -5.0      -10.0
Gi1/1/3    29.0                       85.0       80.0       -5.0      -10.0
Gi1/1/4    31.0                       85.0       80.0       -5.0      -10.0
""") + table("Transmit Power", "(dBm)", """\
Gi1/1/1    -5.6                      -3.0       -4.0       -9.5      -10.5
Gi1/1/2    -5.8                      -3.0       -4.0       -9.5      -10.5
Gi1/1/3    -6.0 (-6.1)               -3.0       -4.0       -9.5      -10.5
Gi1/1/4    N/A                        N/A        N/A        N/A        N/A
""", optical=True) + table("Receive Power", "(dBm)", """\
Gi1/1/1    -8.7                       0.0       -1.0      -19.0      -20.0
Gi1/1/2    -inf       --              0.0       -1.0      -19.0      -20.0
Gi1/1/3    -21.4--                    0.0       -1.0      -19.0      -20.0
Gi1/1/4    N/A                        N/A        N/A        N/A        N/A
""", optical=True) + "\nsome line this parser has never seen\nGi1/1/9 not a number at all\n"

SW1 = Device(name="SW1", ip=IP("192.0.2.11"), platform="iosxe")
SW2 = Device(name="SW2", ip=IP("192.0.2.12"), platform="ios")
COMMAND = "show interfaces transceiver detail"


def _write(folder: Path, name: str, text: str) -> None:
    (folder / name).mkdir(parents=True, exist_ok=True)
    (folder / name / f"{device._slug(COMMAND)}.txt").write_text(text, encoding="utf-8")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "replay"
    _write(folder, "SW1", C9300)
    _write(folder, "SW2", C3850)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return folder


def dbm(x: float) -> Power:
    return Power(x, "dBm")


def test_catalyst_9300(replay: Path) -> None:
    rs = optics(SW1)
    assert [(str(r.port), r.status) for r in rs] == [
        ("Te1/1/1", "ok"), ("Te1/1/2", "no light"), ("Te1/1/3", "low"), ("Te1/1/4", "high"), ("Te1/1/10", "unknown")]
    ok = rs[0]
    assert ok.port == Intf("TenGigabitEthernet1/1/1")
    assert ok.tx == dbm(-2.4) and ok.rx == dbm(-3.1) and ok.temperature == 32.3
    assert (ok.rx_low, ok.rx_high, ok.tx_low, ok.tx_high) == (dbm(-13.9), dbm(2.0), dbm(-11.3), dbm(1.7))
    assert rs[1].rx == dbm(-40.0) and rs[3].rx == dbm(2.6)
    na = rs[4]
    assert na.rx == dbm(-5.0) and na.tx == dbm(-3.0)
    assert (na.rx_low, na.rx_high, na.tx_low, na.tx_high) == (None, None, None, None)
    assert repr(ok) == "OpticReading(Te1/1/1 tx -2.4dBm rx -3.1dBm, ok)"


def test_catalyst_3850(replay: Path) -> None:
    rs = optics(SW2)
    assert [(str(r.port), r.status) for r in rs] == [("Gi1/1/1", "ok"), ("Gi1/1/2", "no light"), ("Gi1/1/3", "low")]
    assert rs[1].rx is not None and math.isinf(rs[1].rx.value)
    assert rs[2].rx == dbm(-21.4) and rs[2].tx == dbm(-6.0)  # the A2D readout in brackets is left out
    assert rs[0].rx_low == dbm(-20.0) and rs[0].rx_high == dbm(0.0) and rs[0].temperature == 28.0


def test_status_edges(replay: Path) -> None:
    _write(replay, "SW1", LEGEND + table("Receive Power", "(dBm)", """\
Te1/0/1    -13.9                      2.0       -1.0       -9.9      -13.9
Te1/0/2    -14.0                      2.0       -1.0       -9.9        N/A
Te1/0/3    -3.0                       N/A       -1.0       -9.9      -13.9
Te1/0/4    3.0                        2.0       -1.0       -9.9        N/A
Te1/0/5    -39.9                      2.0       -1.0       -9.9      -13.9
""", optical=True))
    rs = optics(SW1)
    assert [r.status for r in rs] == ["ok", "unknown", "unknown", "high", "low"]  # at the alarm is still ok
    assert all(r.tx is None and r.temperature is None for r in rs)


def test_run_record(replay: Path) -> None:
    optics(SW1)
    rec = device.record()
    assert [(e.device, e.command, e.ok) for e in rec] == [("SW1", COMMAND, True)]


@pytest.mark.parametrize("text", [
    "",
    LEGEND,
    "% Invalid input detected at '^' marker.\n",
    "Transceiver monitoring is disabled for all interfaces.\n",
    LEGEND + table("Temperature", "(Celsius)", "Te1/1/1    32.3      75.0   70.0   0.0   -5.0\n"),
])
def test_empty(replay: Path, text: str) -> None:
    _write(replay, "SW1", text)
    assert optics(SW1) == []


def test_platforms(replay: Path) -> None:
    for platform in ("asa", "nxos", "aireos"):
        with pytest.raises(ValueError, match="Supported platforms: ios, iosxe"):
            optics(Device(name="FW1", ip=IP("192.0.2.1"), platform=platform))
    assert device.record() == []


def test_missing_output_is_an_error(replay: Path) -> None:
    with pytest.raises(RuntimeError, match="no saved output"):
        optics(Device(name="SW9", ip=IP("192.0.2.19")))


def test_reading_type() -> None:
    r = OpticReading(Intf("Te1/0/1"), None, None, None, None, None, None, None, "unknown")
    assert repr(r) == "OpticReading(Te1/0/1 tx None rx None, unknown)"
