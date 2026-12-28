"""Log events (DESIGN.md 21.6): Cisco messages from `show logging` or a syslog file, and Junos
lines from `show log messages` (DESIGN.md 30.3).

A Cisco line is an event only with a code such as %LINK-3-UPDOWN:. A Junos line names the program
that wrote it; its severity is known only when the device writes it (explicit-priority), else it
is None. A strange line is skipped,
never an error. A stamp with no year takes the current year, or the year before when the
current one would put the event more than a day in the future.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, tzinfo

from bogolang import clock
from bogolang.device import Device, ssh
from bogolang.net import IP
from bogolang.reach import Moment

__all__ = ["LogEvent", "SyslogEvent", "logs", "read_logs"]

_CODE = re.compile(r"%([A-Z][A-Z0-9_]*)-([0-7])-([A-Z0-9_]+):\s?")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
# The device's own stamp: optional sequence number, optional * or . (clock not set or not in sync),
# then a date (with or without year, fraction and zone) or an uptime such as 1w2d or 00:01:23.
_STAMP = re.compile(
    r"(?:<\d+>)?(?:\d+:\s*)?[*.]?"
    r"(?:(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})(?:\s+(?P<year>\d{4}))?\s+(?P<hms>\d{1,2}:\d{2}:\d{2})"
    r"(?:\.(?P<frac>\d+))?(?:\s+(?P<tz>[A-Za-z][\w/+-]*)(?=\s*:))?|[\dwdhmy:.]+)?\s*:?\s*")
# A syslog server's own stamp and the device name or address in front of the device's line.
_SERVER = re.compile(
    r"(?:<\d+>)?(?:(?P<iso>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)"
    r"|(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+(?P<hms>\d{1,2}:\d{2}:\d{2}))\s+(?P<host>\S+)\s*(?P<rest>.*)")


class LogEvent:
    """One log message, from logs() or read_logs().

    time: when it happened, as a Moment; None when the line carries no date (an uptime stamp)
    device: the device name; from a file, the name a syslog server wrote, or empty
    facility: LINK in %LINK-3-UPDOWN; on Junos the program that wrote the line, such as rpd
    severity: 0 (emergency) to 7 (debug); None when the line does not say, never a guess
    mnemonic: UPDOWN in %LINK-3-UPDOWN; empty when there is none
    code: the code as written, such as LINK-3-UPDOWN, or UI_COMMIT on Junos. A syslog message of the
        RFC 5424 form with no such code has its message id in code and in mnemonic
    message: the text after the code
    raw: the whole line as read"""

    __slots__ = ("time", "device", "facility", "severity", "mnemonic", "code", "message", "raw")

    def __init__(self, time: Moment | None, device: str, facility: str, severity: int | None, mnemonic: str,
                 message: str, raw: str) -> None:
        self.time = time
        self.device = device
        self.facility = facility
        self.severity = severity  # None: the line does not say (DESIGN.md 30.3). Never a guess.
        self.mnemonic = mnemonic
        self.code = f"{facility}-{severity}-{mnemonic}" if severity is not None else mnemonic
        self.message = message
        self.raw = raw

    def __repr__(self) -> str:
        when = f"{self.time.date} {self.time.to_python():%H:%M:%S}" if self.time else "no time"
        return f"LogEvent({when}, {self.device or '-'}, {self.code or self.facility}: {self.message})"


class SyslogEvent(LogEvent):
    """A LogEvent that arrived in a syslog packet (DESIGN.md 29.6): its sender and its arrival time
    are always known. It is what the block of `on syslog` is given. A LogEvent read from a file or
    from `show logging` has neither value, so a table of such events keeps its eight columns."""
    __slots__ = ("source", "received")
    severity: int  # a syslog packet always carries its severity in its priority

    def __init__(self, time: Moment | None, device: str, facility: str, severity: int, mnemonic: str,
                 message: str, raw: str, source: IP, received: Moment) -> None:
        super().__init__(time, device, facility, severity, mnemonic, message, raw)
        self.source = source
        self.received = received


def _dated(mon: str, day: str, year: str | None, hms: str, frac: str | None, tz: tzinfo,
           now: datetime | None = None) -> Moment | None:
    if mon not in _MONTHS:
        return None
    h, m, s = (int(x) for x in hms.split(":"))
    micro = int((frac or "0")[:6].ljust(6, "0"))
    now = now or clock.now_utc()
    years = [int(year)] if year else [now.astimezone(tz).year, now.astimezone(tz).year - 1]
    for y in years:
        try:
            t = datetime(y, _MONTHS.index(mon) + 1, int(day), h, m, s, micro, tzinfo=tz)
        except ValueError:
            continue
        if year or t <= now + timedelta(days=1):
            return Moment(t)
    return None


def _device_stamp(text: str, tz: tzinfo, now: datetime | None = None) -> tuple[bool, Moment | None]:
    """(it is a stamp, its time). An uptime or no stamp at all is a stamp with no time."""
    m = _STAMP.fullmatch(text)
    if m is None:
        return False, None
    if not m["mon"]:
        return True, None
    if m["tz"]:
        try:
            tz = clock.zone(m["tz"])
        except ValueError:
            pass  # a zone name clock does not know: the one given is used
    return True, _dated(m["mon"], m["day"], m["year"], m["hms"], m["frac"], tz, now)


def _server_time(m: re.Match[str], tz: tzinfo, now: datetime | None = None) -> Moment | None:
    if m["mon"]:
        return _dated(m["mon"], m["day"], None, m["hms"], None, tz, now)
    try:
        t = datetime.fromisoformat(m["iso"].replace(" ", "T"))
    except ValueError:
        return None
    return Moment(t if t.tzinfo else t.replace(tzinfo=tz))


def _event(line: str, tz: tzinfo, device: str) -> LogEvent | None:
    raw = line.rstrip("\r\n")
    code = _CODE.search(raw)
    if code is None:
        return None
    head = raw[:code.start()].strip()
    ok, time = _device_stamp(head, tz)
    if not ok:
        server = _SERVER.fullmatch(head)
        if server is not None:
            device = device or server["host"]
            ok, time = _device_stamp(server["rest"], tz)
            if time is None:  # no own date on the device's line: the server's stamp
                time = _server_time(server, tz)
    facility, severity, mnemonic = code.groups()
    return LogEvent(time, device, facility, int(severity), mnemonic, raw[code.end():].strip(), raw)


def _parse(lines: list[str], tz: tzinfo, device: str) -> list[LogEvent]:
    return [e for e in (_event(x, tz, device) for x in lines) if e is not None]


# A Junos line: its stamp has no year and no colon after the seconds, then the host name when the
# device writes one, then the program with its process number, as in "rpd[20466]: ".
_JUNOS = re.compile(r"(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+(?P<hms>\d{1,2}:\d{2}:\d{2})(?:\.(?P<frac>\d+))?\s+"
                    r"(?:(?P<host>[^\s:\[\]]+)\s+)?(?P<prog>[A-Za-z][\w.-]*)(?:\[\d+\])?:\s?(?P<rest>.*)")
# %DAEMON-5-RPD_RT_HWM_NOTICE: or %AUTH-6: (explicit-priority), or a bare message name UI_COMMIT:
_JUNOS_CODE = re.compile(r"%(?P<code>[A-Z][A-Z0-9_]*-(?P<sev>[0-7])(?:-(?P<name>[A-Z0-9_]+))?):\s?")
_JUNOS_NAME = re.compile(r"(?P<name>[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+):\s?")


def _junos_event(line: str, tz: tzinfo, device: str) -> LogEvent | None:
    raw = line.rstrip("\r\n")
    m = _JUNOS.fullmatch(raw)
    if m is None:
        return None
    rest = m["rest"]
    code = _JUNOS_CODE.match(rest)
    if code is None and _CODE.search(rest):
        return None  # a Cisco line behind a syslog server's stamp: the Cisco reader reads it
    severity: int | None = None
    if code is not None:
        severity, mnemonic, text, written = int(code["sev"]), code["name"] or "", rest[code.end():], code["code"]
    elif (name := _JUNOS_NAME.match(rest)) is not None:
        mnemonic, text, written = name["name"], rest[name.end():], name["name"]
    else:
        mnemonic, text, written = "", rest, ""
    e = LogEvent(_dated(m["mon"], m["day"], None, m["hms"], m["frac"], tz), device or m["host"] or "",
                 m["prog"], severity, mnemonic, text.strip(), raw)
    e.code = written  # as the device wrote it, without the %: DAEMON-5-RPD_RT_HWM_NOTICE, AUTH-6, UI_COMMIT
    return e


def _junos_answer(d: Device, text: str) -> str:
    """The answer of `show log messages`. A refusal, such as no right to read the file, is an error."""
    lines = text.strip().splitlines()
    first = lines[0].strip() if lines else ""
    if first.lower().startswith(("error:", "syntax error", "unknown command")) or first == "^":
        raise RuntimeError(f"{d.name} did not answer '{_JUNOS_LOG}' as asked: it said '{first}'.")
    return text


_JUNOS_LOG = "show log messages | no-more"


def logs(d: Device, zone: str = "local") -> list[LogEvent]:
    """The log events of d, from `show logging` (on Junos `show log messages | no-more`), over a read-only session.
    zone is the zone of stamps that name none. A line that is not an event is skipped.
    With BOGO_REPLAY set, the saved output is read."""
    tz = clock.zone(zone)  # a wrong zone name raises here, before anything is contacted
    if d.platform == "junos":  # the pager line and blank lines are not events
        with ssh(d) as s:
            text = _junos_answer(d, s.show(_JUNOS_LOG).text)
        return [e for e in (_junos_event(x, tz, d.name) for x in text.splitlines()) if e is not None]
    with ssh(d) as s:
        text = s.show("show logging").text
    return _parse(text.splitlines(), tz, d.name)


def read_logs(path: str, zone: str = "local") -> list[LogEvent]:
    """Cisco lines and Junos lines, from a file saved from a device or a syslog server."""
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    tz = clock.zone(zone)
    return [e for e in (_junos_event(x, tz, "") or _event(x, tz, "") for x in lines) if e is not None]


# One syslog packet from any maker (DESIGN.md 29.6), for the listener in listen.py.
_PRI = re.compile(r"<(\d{1,3})>")
_FACILITIES = ("kern", "user", "mail", "daemon", "auth", "syslog", "lpr", "news", "uucp", "cron",
               "authpriv", "ftp", "ntp", "audit", "alert", "clock") + tuple(f"local{i}" for i in range(8))
# RFC 5424: version 1, time, host, app, process id, message id, structured data, text.
_RFC5424 = re.compile(r"1 (\S+) (\S+) (\S+) (\S+) (\S+) (-|(?:\[(?:[^\]\\]|\\.)*\])+)(?: (.*))?", re.S)
# Cisco "logging origin-id": an optional sequence number, the host, then the device's stamp.
_ORIGIN = re.compile(r"(?:\d+:\s*)?(?P<host>[A-Za-z][\w.-]*):\s*(?P<rest>.*)")
# The program that wrote a line, as in "sshd[812]: " or "mgd[3301]: ".
_TAG = re.compile(r"(?P<tag>[^\s:\[\]]+)(?:\[[^\]]*\])?:\s?(?P<rest>.*)", re.S)


def _unknown_zone(name: str) -> bool:
    try:
        clock.zone(name)
    except ValueError:
        return True
    return False


def packet_event(data: bytes, source: IP, received: datetime, device: str = "") -> SyslogEvent:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    raw = text.rstrip("\r\n\x00")
    if not raw:
        raise ValueError("The syslog packet is empty.")
    controls = sum(1 for c in raw if (c < " " and c not in "\t\r\n") or "\x7f" <= c <= "\x9f")
    if controls * 10 > len(raw):  # ponytail: more than 10% control bytes is not text
        raise ValueError("The syslog packet is not text.")
    pri = _PRI.match(raw)
    if pri is None or int(pri[1]) > 191:
        raise ValueError("The syslog packet does not start with a priority from <0> to <191>.")
    severity, body = int(pri[1]) % 8, raw[pri.end():]
    tz = clock.zone("local")
    arrived = Moment(received.astimezone(tz))  # shown in the zone of the computer, as `since` of an alert
    now = arrived.to_python()
    time: Moment | None = None
    host = facility = mnemonic = code_text = ""
    v1 = _RFC5424.fullmatch(body)
    if v1 is not None:
        stamp, name, app, _, msgid, _, message = v1.groups()
        message = (message or "").lstrip("\ufeff")
        host = "" if name == "-" else name
        facility = "" if app == "-" else app
        if stamp != "-":
            try:
                t = datetime.fromisoformat(stamp)
                time = Moment(t if t.tzinfo else t.replace(tzinfo=tz))
            except ValueError:
                pass
        code = _CODE.search(message)
        if code is not None:
            facility, _, mnemonic = code.groups()
            code_text, message = "-".join(code.groups()), message[code.end():]
        elif msgid != "-" and all("!" <= ch <= "~" for ch in msgid):  # printable ASCII, any length (91.20, R9)
            # the message id, as the Junos reader keeps UI_COMMIT; the structured data stays in raw
            mnemonic = code_text = msgid  # (DESIGN.md 91.20, P3-B9)
    elif (code := _CODE.search(body)) is not None:
        head = body[:code.start()].strip()
        stamp_match = _STAMP.fullmatch(head)
        if stamp_match is not None:
            _, time = _device_stamp(head, tz, now)
            if stamp_match["tz"] and _unknown_zone(stamp_match["tz"]):
                host = stamp_match["tz"]  # "Nov 17 2026 10:11:12 fw1 :", an ASA with its device id
        elif (server := _SERVER.fullmatch(head)) is not None:
            host = server["host"]
            _, time = _device_stamp(server["rest"], tz, now)
            time = time or _server_time(server, tz, now)
        elif (origin := _ORIGIN.fullmatch(head)) is not None:
            host = origin["host"]
            _, time = _device_stamp(origin["rest"], tz, now)
        facility, _, mnemonic = code.groups()
        code_text, message = "-".join(code.groups()), body[code.end():]
    elif (server := _SERVER.fullmatch(body)) is not None:
        host, time, message = server["host"], _server_time(server, tz, now), server["rest"]
        tag = _TAG.fullmatch(message)
        if tag is not None:
            facility, message = tag["tag"], tag["rest"]
    else:
        message = body  # no header that can be read: the whole text is the message
    e = SyslogEvent(time or arrived, device or host, facility or _FACILITIES[int(pri[1]) // 8], severity,
                    mnemonic, message.strip(), raw, source, arrived)
    e.code = code_text  # as written, even when its severity differs from the priority's
    return e


def event_dump(e: SyslogEvent) -> dict[str, object]:
    return {"raw": e.raw, "source": str(e.source), "received": e.received.to_python().isoformat(),
            "device": e.device}


def event_load(d: dict[str, object]) -> SyslogEvent:
    raw, source, received, device = (d.get(k) if isinstance(d, dict) else None
                                     for k in ("raw", "source", "received", "device"))
    if not (isinstance(raw, str) and isinstance(source, str) and isinstance(received, str)
            and isinstance(device, str)):
        raise ValueError("A saved syslog event is damaged: it needs raw, source, received and device as text.")
    try:
        when = datetime.fromisoformat(received)
    except ValueError:
        raise ValueError(f'A saved syslog event is damaged: "{received}" is not a time.') from None
    if when.tzinfo is None:
        raise ValueError(f'A saved syslog event is damaged: the time "{received}" has no zone.')
    return packet_event(raw.encode("utf-8"), IP(source), when, device)
