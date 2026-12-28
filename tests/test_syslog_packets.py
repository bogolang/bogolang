"""Reading one syslog packet (DESIGN.md 29.6, 29.11). Nothing is contacted."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from bogolang import clock
from bogolang.logs import LogEvent, event_dump, event_load, packet_event, read_logs
from bogolang.net import IP
from bogolang.reach import Moment

SRC = IP("192.0.2.10")
ARRIVED = datetime(2026, 11, 17, 9, 0, 5, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_NOW", "2026-11-17T10:00:05+01:00")


def local(*a: int) -> Moment:
    return Moment(datetime(*a, tzinfo=clock.zone("local")))  # type: ignore[misc, arg-type]


def ev(data: bytes, device: str = "", received: datetime = ARRIVED) -> LogEvent:
    return packet_event(data, SRC, received, device)


# Priority


@pytest.mark.parametrize("pri, facility, severity", [(0, "kern", 0), (191, "local7", 7), (13, "user", 5),
                                                     (34, "auth", 2), (189, "local7", 5), (164, "local4", 4)])
def test_priority(pri: int, facility: str, severity: int) -> None:
    e = ev(f"<{pri}>hello there".encode())
    assert (e.facility, e.severity) == (facility, severity)
    assert e.code == "" and e.mnemonic == ""
    assert e.message == "hello there"
    assert e.time == Moment(ARRIVED) and e.received == Moment(ARRIVED)
    assert e.source == SRC and e.device == ""


@pytest.mark.parametrize("data", [b"<192>hello", b"hello", b"<>hello", b"<abc>hello", b"", b"\n\x00",
                                  b" <13>hello", b"<1000>hello"])
def test_refused(data: bytes) -> None:
    with pytest.raises(ValueError):
        ev(data)


def test_binary_rubbish() -> None:
    with pytest.raises(ValueError, match="not text"):
        ev(b"<13>" + bytes(range(256)) * 4)
    with pytest.raises(ValueError):
        ev(b"\x16\x03\x01\x02\x00\x01\x00\x01\xfc\x03\x03")


def test_not_utf8_falls_back_to_latin1() -> None:
    e = ev(b"<14>Nov 17 10:11:12 r1 app: caf\xe9 ouvert")
    assert e.message == "café ouvert" and e.facility == "app"


def test_utf8_and_trailing_newline_and_nul() -> None:
    e = ev("<14>Nov 17 10:11:12 r1 app: déjà vu\n\x00".encode())
    assert e.message == "déjà vu"
    assert e.raw == "<14>Nov 17 10:11:12 r1 app: déjà vu"


# Cisco forms


def test_cisco_sequence_and_star() -> None:
    e = ev(b"<187>123: *Nov 17 10:11:12.345: %LINK-3-UPDOWN: Interface GigabitEthernet0/1, changed state to down")
    assert (e.facility, e.severity, e.mnemonic, e.code) == ("LINK", 3, "UPDOWN", "LINK-3-UPDOWN")
    assert e.message == "Interface GigabitEthernet0/1, changed state to down"
    assert e.time == local(2026, 11, 17, 10, 11, 12, 345000)
    assert e.device == ""


def test_cisco_origin_host() -> None:
    e = ev(b"<189>123: r1: Nov 17 10:11:12: %SYS-5-CONFIG_I: Configured from console by admin on vty0")
    assert e.device == "r1" and e.code == "SYS-5-CONFIG_I"
    assert e.time == local(2026, 11, 17, 10, 11, 12)
    assert e.message == "Configured from console by admin on vty0"


def test_inventory_name_wins() -> None:
    e = ev(b"<189>123: r1: Nov 17 10:11:12: %SYS-5-CONFIG_I: x", device="core-1")
    assert e.device == "core-1"


def test_cisco_no_sequence_dot_and_zone() -> None:
    e = ev(b"<189>.Nov 17 10:11:12.003 UTC: %SYS-5-CONFIG_I: Configured")
    assert e.time == Moment(datetime(2026, 11, 17, 10, 11, 12, 3000, tzinfo=timezone.utc))


def test_cisco_with_year() -> None:
    e = ev(b"<189>45: *Nov 17 2025 10:11:12: %SYS-5-RESTART: System restarted")
    assert e.time == local(2025, 11, 17, 10, 11, 12)


def test_cisco_uptime_stamp_takes_arrival() -> None:
    e = ev(b"<189>12: 1w2d: %SYS-5-CONFIG_I: Configured")
    assert e.time == Moment(ARRIVED) and e.code == "SYS-5-CONFIG_I"


def test_cisco_rfc3164_header_in_front() -> None:
    e = ev(b"<189>Nov 17 10:11:12 r1 88: Nov 17 10:11:11.500: %LINEPROTO-5-UPDOWN: Line protocol up")
    assert e.device == "r1"
    assert e.time == local(2026, 11, 17, 10, 11, 11, 500000)


def test_priority_wins_over_code() -> None:
    e = ev(b"<190>1: *Nov 17 10:11:12: %LINK-3-UPDOWN: x")
    assert e.severity == 6 and e.code == "LINK-3-UPDOWN" and e.facility == "LINK"


def test_asa() -> None:
    e = ev(b"<164>%ASA-4-106023: Deny tcp src outside:198.51.100.7/4431 dst inside:192.0.2.20/22")
    assert (e.facility, e.severity, e.mnemonic) == ("ASA", 4, "106023")
    assert e.time == Moment(ARRIVED) and e.device == ""


def test_asa_with_year_and_device_id() -> None:
    e = ev(b"<166>Nov 17 2026 10:11:12 fw1 : %ASA-6-302013: Built inbound TCP connection 1")
    assert e.device == "fw1" and e.code == "ASA-6-302013"
    assert e.time == local(2026, 11, 17, 10, 11, 12)


def test_nxos() -> None:
    e = ev(b"<187>2026 Nov 17 10:11:12 sw1 %ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/1 is down")
    assert e.code == "ETHPORT-5-IF_DOWN_LINK_FAILURE" and e.severity == 3
    assert e.message == "Interface Ethernet1/1 is down"


# Other makers, RFC 3164


def test_junos() -> None:
    e = ev(b"<29>Nov 17 10:11:12 edge-1 mgd[3301]: UI_COMMIT: User 'admin' requested 'commit' operation")
    assert (e.device, e.facility, e.severity, e.code, e.mnemonic) == ("edge-1", "mgd", 5, "", "")
    assert e.message == "UI_COMMIT: User 'admin' requested 'commit' operation"
    assert e.time == local(2026, 11, 17, 10, 11, 12)


def test_linux() -> None:
    e = ev(b"<38>Nov  7 09:01:02 r1 sshd[812]: Accepted publickey for ops from 192.0.2.50 port 50122 ssh2")
    assert (e.device, e.facility, e.severity) == ("r1", "sshd", 6)
    assert e.time == local(2026, 11, 7, 9, 1, 2)
    assert e.message.startswith("Accepted publickey")


def test_rsyslog_iso_header() -> None:
    e = ev(b"<30>2026-11-17T10:11:12.123456+01:00 r1 systemd[1]: Started job.")
    assert e.facility == "systemd" and e.device == "r1"
    assert e.time == Moment(datetime(2026, 11, 17, 10, 11, 12, 123456, tzinfo=timezone(timedelta(hours=1))))


def test_header_without_tag() -> None:
    e = ev(b"<13>Nov 17 10:11:12 host-9 MSWinEventLog\t1\tSecurity\t42")
    assert e.facility == "user" and e.device == "host-9"
    assert e.message == "MSWinEventLog\t1\tSecurity\t42"


def test_no_time_no_header() -> None:
    e = ev(b"<14>Error: disk is full")
    assert e.time == Moment(ARRIVED) and e.facility == "user" and e.message == "Error: disk is full"


# RFC 5424


def test_rfc5424_full() -> None:
    e = ev(b'<165>1 2026-11-17T10:11:12.003Z r1 evntslog 1234 ID47 [exampleSDID@32473 iut="3" eventSource="App"] '
           b"\xef\xbb\xbfAn application event")
    # Changed on purpose by step 3b of 0.4.0 (DESIGN.md 91.20, P3-B9): the message id ID47 fills .code and
    # .mnemonic since that step; before, .code was empty. Found by the Linux suite on 2026-12-17.
    assert (e.device, e.facility, e.severity, e.code, e.mnemonic) == ("r1", "evntslog", 5, "ID47", "ID47")
    assert e.message == "An application event"
    assert e.time == Moment(datetime(2026, 11, 17, 10, 11, 12, 3000, tzinfo=timezone.utc))


def test_rfc5424_offset_and_dashes() -> None:
    e = ev(b"<34>1 2026-11-17T11:11:12.5+01:00 - - - - - no host no app")
    assert (e.device, e.facility, e.severity) == ("", "auth", 2)
    assert e.message == "no host no app"
    assert e.time == Moment(datetime(2026, 11, 17, 10, 11, 12, 500000, tzinfo=timezone.utc))
    assert e.time is not None and e.time.to_python().utcoffset() == timedelta(hours=1)


def test_rfc5424_no_time_no_message() -> None:
    e = ev(b"<14>1 - fw1 app - - -")
    assert e.time == Moment(ARRIVED) and e.message == "" and e.device == "fw1"


def test_rfc5424_escaped_sd() -> None:
    e = ev(b'<14>1 2026-11-17T10:11:12Z r1 app - - [a@1 x="a\\]b"][b@1 y="2"] text')
    assert e.message == "text"


def test_rfc5424_cisco_code() -> None:
    e = ev(b"<187>1 2026-11-17T10:11:12Z r1 - - - - %LINK-3-UPDOWN: Interface Gi0/1, changed state to down")
    assert e.code == "LINK-3-UPDOWN" and e.facility == "LINK" and e.message.startswith("Interface Gi0/1")


def test_large_packet() -> None:
    body = b"x" * (64 * 1024)
    e = ev(b"<14>Nov 17 10:11:12 r1 app: " + body)
    assert len(e.message) == 64 * 1024


# The year rule, around the new year


@pytest.mark.parametrize("arrived, stamp, year", [
    (datetime(2027, 1, 1, 0, 0, 30, tzinfo=timezone.utc), b"Dec 31 23:59:59", 2026),
    # A device clock 2 s ahead at the new year: the rule knows only this year and the one before.
    (datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc), b"Jan  1 00:00:01", 2026),
    (datetime(2027, 1, 1, 0, 0, 30, tzinfo=timezone.utc), b"Jan  1 00:00:10", 2027),
])
def test_year_rule(monkeypatch: pytest.MonkeyPatch, arrived: datetime, stamp: bytes, year: int) -> None:
    monkeypatch.setenv("BOGO_NOW", arrived.isoformat())
    monkeypatch.setattr(clock, "zone", lambda name: timezone.utc)
    e = ev(b"<14>" + stamp + b" r1 app: m", received=arrived)
    assert e.time is not None and e.time.to_python().year == year


# Replay file


@pytest.mark.parametrize("data", [
    b"<189>123: r1: Nov 17 10:11:12: %SYS-5-CONFIG_I: Configured",
    b"<14>1 2026-11-17T10:11:12Z r1 app - - - \xef\xbb\xbftext",
    b"<14>Nov 17 10:11:12 r1 app: caf\xe9",
    b"<14>no header\n",
])
def test_dump_then_load(data: bytes) -> None:
    e = packet_event(data, SRC, ARRIVED, "core-1")
    d = json.loads(json.dumps(event_dump(e)))
    back = event_load(d)
    for name in LogEvent.__slots__:
        assert getattr(back, name) == getattr(e, name), name


@pytest.mark.parametrize("d", [
    {}, {"raw": "<14>x", "source": "192.0.2.1", "received": "2026-11-17T10:00:00+01:00"},
    {"raw": "<14>x", "source": "nope", "received": "2026-11-17T10:00:00+01:00", "device": ""},
    {"raw": "<14>x", "source": "192.0.2.1", "received": "yesterday", "device": ""},
    {"raw": "<14>x", "source": "192.0.2.1", "received": "2026-11-17T10:00:00", "device": ""},
    {"raw": 5, "source": "192.0.2.1", "received": "2026-11-17T10:00:00+01:00", "device": ""},
    {"raw": "no pri", "source": "192.0.2.1", "received": "2026-11-17T10:00:00+01:00", "device": ""},
])
def test_damaged_dump(d: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        event_load(d)


def test_file_events_have_no_source(tmp_path: Path) -> None:
    f = tmp_path / "s.log"
    f.write_text("Nov 17 10:11:12 r1 1: *Nov 17 10:11:12: %SYS-5-CONFIG_I: x\n")
    (e,) = read_logs(str(f))
    assert not hasattr(e, "source") and not hasattr(e, "received") and e.code == "SYS-5-CONFIG_I"
