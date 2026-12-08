"""Log events (DESIGN.md 21.6) from saved outputs (replay) and files. Nothing here opens a connection."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from bogolang import device
from bogolang.device import Device
from bogolang.logs import LogEvent, logs, read_logs
from bogolang.net import IP

SHOW_LOGGING = """\
Syslog logging: enabled (0 messages dropped, 3 messages rate-limited, 0 flushes, 0 overruns, xml disabled, filtering disabled)

No Active Message Discriminator.

No Inactive Message Discriminator.

    Console logging: level debugging, 120 messages logged, xml disabled,
                     filtering disabled
    Buffer logging:  level debugging, 120 messages logged, xml disabled,
                    filtering disabled
    Trap logging: level informational, 124 message lines logged
        Logging to 10.20.30.50  (udp port 514, audit disabled,
              link up),
              124 message lines logged,

Log Buffer (4096 bytes):

000121: Nov 17 09:20:40.123 WAT: %LINK-3-UPDOWN: Interface GigabitEthernet0/0/1, changed state to down
000122: Nov 17 09:20:41.123 WAT: %LINEPROTO-5-UPDOWN: Line protocol on Interface GigabitEthernet0/0/1, changed state to down
000123: *Nov 17 09:21:00: %SEC_LOGIN-5-LOGIN_SUCCESS: Login Success [user: admin] [Source: 10.20.30.9] [localport: 22] at 09:21:00 WAT Tue Nov 17 2026
000124: .Nov 17 2026 09:22:00: %DUAL-5-NBRCHANGE: EIGRP-IPv4 100: Neighbor 10.20.30.3 (GigabitEthernet0/0/1) is down: holding time expired
000125: 1w2d: %OSPF-5-ADJCHG: Process 1, Nbr 10.20.30.2 on GigabitEthernet0/0/1 from FULL to DOWN, Neighbor Down: Interface down or detached
000126: 00:01:23: %C4K_IOSMODPORTMAN-4-TEMPERATUREHIGH: Temperature is high
Nov 17 09:23:00: %BGP-5-ADJCHANGE: neighbor 192.0.2.1 Down BGP Notification sent
Nov 17 09:23:00.5 XYZ: %SYS-5-CONFIG_I: Configured from console by admin on vty0 (10.20.30.9)
"""

SYSLOG_FILE = """\
Nov 17 09:20:41 10.20.30.1 123: Nov 17 09:20:40.123: %LINK-3-UPDOWN: Interface GigabitEthernet0/0/1, changed state to down
2026-11-17T09:20:41+01:00 R1 124: *Nov 17 09:20:40.500 WAT: %LINEPROTO-5-UPDOWN: Line protocol on Interface Gi0/0/1, changed state to down
2026-11-17T09:20:42+01:00 R1 125: 1w2d: %OSPF-5-ADJCHG: Process 1, Nbr 10.20.30.2 on Gi0/0/1 from FULL to DOWN
Nov 17 09:20:43 LAB-SW1 %SYS-5-RESTART: System restarted --
2026-11-17 09:20:44 10.20.40.1 %ASA-6-302013: Built inbound TCP connection 1 for outside:198.51.100.7/443
this line is not a log event
<189>Nov 17 09:20:45 10.20.30.1 126: Nov 17 09:20:45: %SYS-6-LOGGINGHOST_STARTSTOP: Logging to host 10.20.30.50 started
"""

R1 = Device(name="R1", ip=IP("10.20.30.101"), platform="iosxe")


def _at(e: LogEvent) -> str:
    assert e.time is not None, e.raw
    return e.time.to_python().isoformat()


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path / "R1"
    d.mkdir()
    (d / f"{device._slug('show logging')}.txt").write_text(SHOW_LOGGING, encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-17T10:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return tmp_path


def test_show_logging(replay: Path) -> None:
    ev = logs(R1, zone="UTC")
    assert len(ev) == 8  # the header lines are not events
    assert [(e.command, e.device, e.ok) for e in device.record()] == [("show logging", "R1", True)]
    e = ev[0]
    assert (e.device, e.facility, e.severity, e.mnemonic, e.code) == ("R1", "LINK", 3, "UPDOWN", "LINK-3-UPDOWN")
    assert e.message == "Interface GigabitEthernet0/0/1, changed state to down"
    assert e.raw == SHOW_LOGGING.splitlines()[17]
    assert _at(e) == "2026-11-17T09:20:40.123000+01:00"  # WAT on the line wins over UTC
    assert ev[2].code == "SEC_LOGIN-5-LOGIN_SUCCESS" and _at(ev[2]) == "2026-11-17T09:21:00+00:00"  # leading *
    assert ev[3].facility == "DUAL" and _at(ev[3]) == "2026-11-17T09:22:00+00:00"  # leading . and a year
    assert ev[4].time is None and ev[4].code == "OSPF-5-ADJCHG"  # uptime 1w2d
    assert ev[5].time is None and ev[5].facility == "C4K_IOSMODPORTMAN"  # uptime 00:01:23
    assert ev[6].code == "BGP-5-ADJCHANGE" and _at(ev[6]) == "2026-11-17T09:23:00+00:00"  # no sequence number
    assert _at(ev[7]) == "2026-11-17T09:23:00.500000+00:00"  # XYZ is unknown: the zone given is used
    assert all(e.device == "R1" for e in ev)
    assert "LINK-3-UPDOWN" in repr(e)


def test_local_zone(replay: Path) -> None:
    e = logs(R1)[6]
    local = datetime.now().astimezone().tzinfo
    assert e.time is not None and e.time.to_python().utcoffset() == datetime(2026, 11, 17, 9, 23, tzinfo=local).utcoffset()


def test_bad_zone_contacts_nothing(replay: Path) -> None:
    with pytest.raises(ValueError, match="not a known time zone"):
        logs(R1, zone="Mars/Olympus")
    assert device.record() == []


def test_syslog_file(replay: Path, tmp_path: Path) -> None:
    f = tmp_path / "syslog.log"
    f.write_text(SYSLOG_FILE, encoding="utf-8")
    ev = read_logs(str(f), zone="WAT")
    assert len(ev) == 6
    assert [e.device for e in ev] == ["10.20.30.1", "R1", "R1", "LAB-SW1", "10.20.40.1", "10.20.30.1"]
    assert _at(ev[0]) == "2026-11-17T09:20:40.123000+01:00"  # the device's own stamp
    assert _at(ev[1]) == "2026-11-17T09:20:40.500000+01:00" and ev[1].code == "LINEPROTO-5-UPDOWN"
    assert _at(ev[2]) == "2026-11-17T09:20:42+01:00"  # uptime only: the server's stamp
    assert _at(ev[3]) == "2026-11-17T09:20:43+01:00" and ev[3].message == "System restarted --"
    assert ev[4].code == "ASA-6-302013" and _at(ev[4]) == "2026-11-17T09:20:44+01:00"  # ISO with no offset
    assert ev[5].code == "SYS-6-LOGGINGHOST_STARTSTOP" and _at(ev[5]) == "2026-11-17T09:20:45+01:00"
    assert device.record() == []


def test_file_without_device(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_NOW", "2026-11-17T10:00:00+01:00")
    f = tmp_path / "saved.txt"
    f.write_text(SHOW_LOGGING, encoding="utf-8")
    ev = read_logs(str(f), zone="WAT")
    assert len(ev) == 8 and all(e.device == "" for e in ev)


@pytest.mark.parametrize("now, stamp, year", [
    ("2026-11-17T10:00:00+01:00", "Nov 18 09:00:00", 2026),  # less than a day ahead: this year
    ("2026-11-17T10:00:00+01:00", "Nov 19 09:00:00", 2025),  # more than a day ahead: last year
    ("2027-01-01T00:30:00+01:00", "Dec 31 23:59:59", 2026),  # just after new year
    ("2027-01-01T00:30:00+01:00", "Jan  1 00:10:00", 2027),
    ("2026-11-17T10:00:00+01:00", "Nov 19 2027 09:00:00", 2027),  # a year on the line is kept
])
def test_year(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, now: str, stamp: str, year: int) -> None:
    monkeypatch.setenv("BOGO_NOW", now)
    f = tmp_path / "y.log"
    f.write_text(f"{stamp}: %SYS-5-CONFIG_I: Configured from console\n", encoding="utf-8")
    e = read_logs(str(f), zone="WAT")[0]
    assert e.time is not None and e.time.to_python().year == year


def test_strange_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_NOW", "2026-11-17T10:00:00+01:00")
    lines = [
        "Feb 30 09:00:00: %SYS-5-CONFIG_I: day 30 of February",  # time unreadable: event, no time
        "Nov 17 25:61:00: %SYS-5-CONFIG_I: hour 25",
        "garbage garbage %LINK-3-UPDOWN: Interface Gi0/0/1, changed state to up",
        "%LINK-5-CHANGED: no stamp at all",
        "%LINK-9-UPDOWN: severity 9 is not a severity",
        "%link-3-updown: lowercase is not a Cisco code",
        "100% of nothing",
        "",
        "\x00\x01\xff binary",
        "Nov 17 09:20:40: %LINK-3-UPDOWN:",  # empty message
    ]
    f = tmp_path / "odd.log"
    f.write_bytes("\n".join(lines).encode("utf-8") + b"\n\xff\xfe broken bytes %SYS-5-CONFIG_I: x\n")
    ev = read_logs(str(f), zone="WAT")
    assert [e.code for e in ev] == ["SYS-5-CONFIG_I", "SYS-5-CONFIG_I", "LINK-3-UPDOWN", "LINK-5-CHANGED",
                                    "LINK-3-UPDOWN", "SYS-5-CONFIG_I"]
    assert [e.time is None for e in ev] == [True, True, True, True, False, True]
    assert ev[2].device == "" and ev[2].message == "Interface Gi0/0/1, changed state to up"
    assert ev[4].message == ""
