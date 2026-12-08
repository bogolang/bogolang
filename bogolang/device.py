"""Device commands: inventory, read-only SSH sessions, tables, backup, diff, the run record.

DESIGN.md 5.2, 6.3 and 6.4. netmiko, ntc_templates and keyring are imported only when a
session, a table or a login needs them. With BOGO_REPLAY set, no connection is ever made.
"""
from __future__ import annotations

import csv
import getpass
import importlib.util
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Protocol

from bogolang import clock, platforms
from bogolang.net import IP
from bogolang.secret import Secret

if TYPE_CHECKING:
    from bogolang.confobj import InterfaceConfig, Section

__all__ = ["Device", "inventory", "ssh", "serial", "Session", "Output", "Row", "Config", "ConfigDiff", "backup", "diff"]

PLATFORMS = platforms.NETMIKO  # the table is in platforms.py (DESIGN.md 26.6)
_ALLOWED = ("show", "ping", "traceroute", "dir", "more")
# the device's own words for a configuration line it did not take
# "Invalid command" is the word of NX-OS (DESIGN.md 81.8)
_REFUSED_LINE = (r"% ?(Invalid input|Invalid command|Incomplete command|Ambiguous command|Unknown command"
                 r"|Unrecognized command)")
_JUNOS_REFUSED = re.compile(r"syntax error|unknown command|missing argument|^\s*error:", re.IGNORECASE | re.MULTILINE)
_READ_REFUSED = re.compile(r"(ERROR:\s*)?" + _REFUSED_LINE)  # ERROR: is the ASA's word before the mark
_WRITES = re.compile(r"\|\s*(redirect|tee|append)\b", re.IGNORECASE)
_PLAIN_ARROW = ("ios", "iosxe", "asa", "aireos")  # here > writes no file (DESIGN.md 74.1)


def _missing(package: str) -> RuntimeError:
    return RuntimeError(f"The package {package} is not installed. Run bogo sync to install it.")


def _platform(word: str) -> str:
    """The platform of an inventory line. A word Bogolang does not know is kept as written:
    it is refused, with the list of known ones, when a session is opened."""
    return platforms.from_word(word) or word.strip().lower() or "ios"


def _device_type(platform: str) -> str:
    return platforms.netmiko_name(platform)


class Device:
    """One network device, usually read from inventory(). Two devices with the same name are equal.

    name: its name, used in messages, the run record and the replay folders
    ip: the address Bogolang connects to
    platform: "ios" by default; see the platform table for the others (junos, asa, nxos, ...)
    role, site: free text, for the engineer's own sorting
    extra: every other column of the device list, as text"""

    def __init__(self, *, name: str, ip: IP, platform: str = "ios", role: str = "", site: str = "",
                 extra: dict[str, str] | None = None) -> None:
        self.name = name
        self.ip = ip
        self.platform = platform
        self.role = role
        self.site = site
        self.extra: dict[str, str] = dict(extra or {})

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return f"Device(name={self.name!r}, ip={self.ip}, platform={self.platform!r})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Device) and other.name == self.name

    def __hash__(self) -> int:
        return hash(self.name)


def inventory(path: str) -> list[Device]:
    """Read a device list from a .csv, .xlsx (first sheet), .yaml or .yml file (DESIGN.md 26.7).
    name and ip are required; unknown columns go to .extra."""
    kind = Path(path).suffix.lower()
    if kind == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            devices = _build(path, _table(path, ((reader.line_num, v) for v in reader)))
    elif kind == ".xlsx":
        devices = _build(path, _table(path, _sheet(path)))
    elif kind in (".yaml", ".yml"):
        devices = _build(path, _yaml(path), ("device", "field"), named=True)
        if not devices:
            raise ValueError(f"{path}: the file has no devices. Add one entry per device.")
    else:
        raise ValueError(f"{path}: a device list is read from a .csv, .xlsx, .yaml or .yml file, "
                         f"not from '{kind or 'a file without an ending'}'.")
    if not devices:
        raise ValueError(f"{path}: the file has a header but no devices. Add one row per device.")
    return devices


def _build(path: str, rows: Iterable[tuple[int, Mapping[str, str]]], words: tuple[str, str] = ("row", "column"),
           named: bool = False) -> list[Device]:
    """Devices from (row number, column name to text). words: how a message calls the row and the column.
    named: the ip message also gives the device's name. Used by inventory() and sources.inventory_api()."""
    row_w, col_w = words
    devices: list[Device] = []
    seen: dict[str, int] = {}
    for row, cells in rows:
        name = cells.get("name", "")
        if not name:
            raise ValueError(f"{path}, {row_w} {row}, {col_w} name: the device name is empty.")
        if name in seen:
            raise ValueError(f"{path}, {row_w} {row}, {col_w} name: '{name}' is already used at {row_w} {seen[name]}. "
                             "Each device needs its own name.")
        seen[name] = row
        try:
            ip = IP(cells.get("ip", ""))
        except ValueError as e:
            raise ValueError(f"{path}, {row_w} {row}{f' ({name})' if named else ''}, {col_w} ip: {e}") from None
        devices.append(Device(
            name=name, ip=ip, platform=_platform(cells.get("platform", "")),
            role=cells.get("role", ""), site=cells.get("site", ""),
            extra={k: v for k, v in cells.items() if k not in ("name", "ip", "platform", "role", "site")}))
    return devices


def _table(path: str, lines: Iterable[tuple[int, list[str]]]) -> Iterator[tuple[int, dict[str, str]]]:
    """Rows of a CSV file or a sheet: the first non-empty row is the header, empty rows are skipped."""
    header: list[str] | None = None
    for row, values in lines:
        if not any(v.strip() for v in values):
            continue
        if header is None:
            header = [h.strip().lower() for h in values]
            for col in ("name", "ip"):
                if col not in header:
                    raise ValueError(f"{path}, row {row}, column {col}: the header has no '{col}' column. "
                                     f"Columns found: {', '.join(header)}.")
            continue
        yield row, dict(zip(header, (v.strip() for v in values)))
    if header is None:
        raise ValueError(f"{path}: the file is empty. Add a header row with at least name and ip, then one row per device.")


def _text(v: object) -> str:
    """A cell or a YAML value as text: 20 stays 20, never 20.0."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _sheet(path: str) -> Iterator[tuple[int, list[str]]]:
    try:
        import openpyxl  # type: ignore[import-untyped]
    except ImportError:
        raise _missing("openpyxl") from None
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for row, values in enumerate(book.worksheets[0].iter_rows(values_only=True), 1):
            yield row, [_text(v) for v in values]
    finally:
        book.close()


_YAML_FORMS = """\
A device list in YAML has one of these two forms:
  - name: R1                   devices:
    ip: 192.0.2.1                - name: R1
                                   ip: 192.0.2.1"""


def _yaml(path: str) -> Iterator[tuple[int, dict[str, str]]]:
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        raise _missing("pyyaml") from None
    with open(path, encoding="utf-8-sig") as f:
        try:
            top = yaml.safe_load(f)
        except yaml.YAMLError as e:
            raise ValueError(f"{path}: this is not readable YAML. {e}") from None
    items = top.get("devices") if isinstance(top, dict) else top
    if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
        if top is None:
            found = "the file is empty"
        elif isinstance(top, dict) and "devices" not in top:
            found = "the top is a mapping without 'devices'"
        elif isinstance(items, list):
            found = f"device {[isinstance(x, dict) for x in items].index(False) + 1} is not a mapping of fields"
        else:
            found = "the top is neither a list nor a mapping" if items is top else "'devices' is not a list"
        raise ValueError(f"{path}: {found}.\n{_YAML_FORMS}")
    for n, item in enumerate(items, 1):
        plain = {str(k).strip().lower(): v for k, v in item.items()}
        for k, v in plain.items():
            if isinstance(v, (list, dict)):
                name = _text(plain.get("name")).strip()
                raise ValueError(f"{path}, device {n}{f' ({name})' if name else ''}, field {k}: a list or a mapping "
                                 "cannot be a value here. Give it as one text.")
        yield n, {k: _text(v).strip() for k, v in plain.items()}


# --- transport -----------------------------------------------------------------------------

class _Transport(Protocol):
    def send(self, command: str) -> str: ...
    def config(self, lines: list[str], enter: str) -> str: ...  # only a change block calls this (change.py)
    def step(self, command: str) -> str: ...  # one line of a Junos change block, in whatever mode the device is
    def close(self) -> None: ...


def _slug(command: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


class _Replay:
    """Reads saved outputs from <folder>/<device>/<slug>.txt. Makes no connection."""

    def __init__(self, folder: Path, d: Device) -> None:
        self._dir = folder / d.name

    def config(self, lines: list[str], enter: str) -> str:
        return ""  # a replay changes nothing: the lines only go to the run record

    def step(self, command: str) -> str:
        """A replay changes nothing. It answers as a device that takes every line, and reads the
        saved output of a `run show ...`."""
        if command.startswith("run "):
            return self.send(command[4:])
        if command == "commit check":
            return "configuration check succeeds"
        return "commit complete" if command.split()[:1] == ["commit"] else ""

    def send(self, command: str) -> str:
        if command.startswith("configure "):
            return ""  # the same: not a read, so nothing is saved for it
        f = self._dir / f"{_slug(command)}.txt"
        if not f.is_file():
            raise RuntimeError(f"Replay mode has no saved output for '{command}'. The file needed is {f}.")
        return f.read_text(encoding="utf-8")

    def close(self) -> None:
        pass


class _Live:
    """netmiko over SSH, or over a console port when `port` holds netmiko's serial_settings.
    The tests replace netmiko's ConnectHandler: they never open a connection."""

    def __init__(self, d: Device, save: Path | None, via: Device | None = None,
                 port: dict[str, object] | None = None) -> None:
        try:
            from netmiko import ConnectHandler
        except ImportError:
            raise _missing("netmiko") from None
        user, password, enable = _login(d, ask=port is None)
        self._jump: _Closable | None = None
        sock: object = None
        start, t0 = clock.now_utc(), time.monotonic()
        who, step = via or d, "login"  # the jump host first, when there is one
        try:
            if via is not None:
                self._jump, sock = _tunnel(via, d)
                who = d
            where: dict[str, object] = ({"device_type": _device_type(d.platform), "host": str(d.ip), "sock": sock}
                                        if port is None else
                                        {"device_type": platforms.serial_type(d.platform), "serial_settings": port})
            # allow_auto_change=False: the ASA driver would set its terminal width in configuration
            # mode at every login (DESIGN.md 81.5). A read-only session never enters it.
            self._conn = ConnectHandler(username=user, password=password.reveal(),
                                        secret=enable.reveal() if enable else "", allow_auto_change=False, **where)
            step = "enable"
            if enable:
                self._conn.enable()
        except Exception as e:
            if self._jump is not None:
                self._jump.close()
            mine = _not_opened(e, who, step, time.monotonic() - t0) if port is None else None
            _RECORD.append(RecordEntry(d.name, "ssh" if port is None else "serial", start, time.monotonic() - t0, False,
                                       str(mine or e) or type(e).__name__))
            if mine is not None:
                raise mine from None  # the package's text names its platform word and gives a page of advice
            raise
        except BaseException:
            if self._jump is not None:
                self._jump.close()
            raise
        self._save = save / d.name if save else None

    def send(self, command: str) -> str:
        try:
            text = str(self._conn.send_command(command))
        except Exception as e:
            if type(e).__name__ != "ReadTimeout":
                raise
            # the SSH package prints a page of advice here; one sentence is enough
            raise TimeoutError(f"The device did not finish its answer to '{command}' in time.") from None
        if self._save:
            self._save.mkdir(parents=True, exist_ok=True)
            (self._save / f"{_slug(command)}.txt").write_text(text, encoding="utf-8")
        return text

    def step(self, command: str) -> str:
        """Send one line and wait for a prompt, in operational or configuration mode. The prompt is
        a line of its own that ends with > or #: the name in it may change during a change."""
        # cmd_verify=False: Junos refuses a wrong word while it is typed, so the line does not come
        # back as it was sent, and waiting for that echo would end in a timeout (seen on Junos 26.2)
        return str(self._conn.send_command(command, expect_string=JUNOS_PROMPT, strip_prompt=False,
                                           strip_command=True, read_timeout=120, cmd_verify=False))

    def config(self, lines: list[str], enter: str) -> str:
        """Send configuration lines. `enter` replaces the command that opens configuration mode."""
        # error_pattern: stop at the first line the device does not take, do not send the rest
        if enter:
            return str(self._conn.send_config_set(lines, config_mode_command=enter, error_pattern=_REFUSED_LINE))
        return str(self._conn.send_config_set(lines, error_pattern=_REFUSED_LINE))

    def close(self) -> None:
        try:
            self._conn.disconnect()
        finally:
            if self._jump is not None:
                self._jump.close()


class _Closable(Protocol):
    def close(self) -> None: ...


def _tunnel(via: Device, d: Device) -> tuple[_Closable, object]:
    """Log in to the jump host and open a path from it to port 22 of the device."""
    import paramiko  # type: ignore[import-untyped]  # netmiko is built on it, so it is always there

    user, password, _ = _login(via)
    jump = paramiko.SSHClient()
    # an unknown host key is accepted: the same choice netmiko makes for the device itself
    jump.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        jump.connect(str(via.ip), username=user, password=password.reveal(), look_for_keys=False,
                     allow_agent=False, timeout=15)
        transport = jump.get_transport()
        assert transport is not None
        return jump, transport.open_channel("direct-tcpip", (str(d.ip), 22), ("127.0.0.1", 0), timeout=15)
    except paramiko.ChannelException:
        jump.close()
        raise RuntimeError(f"{via.name} refused to open a path to {d.name}. A jump host must be an SSH server "
                           "that allows forwarding. A Linux server does. A Cisco device does not.") from None
    except BaseException:
        jump.close()
        raise


def _not_opened(e: Exception, d: Device, step: str, seconds: float) -> Exception | None:
    """Bogolang's own error for an SSH session that did not open (DESIGN.md 81.2), or None when the
    error is not about the connection. It names the device, its address and the port, never the login
    nor the package's platform word. The package's errors are known by their class names."""
    names = {c.__name__ for c in type(e).__mro__}
    where = f"{d.name} ({d.ip}, port 22)"
    waited = f"after {seconds:.1f} seconds"
    if "AuthenticationException" in names:
        return PermissionError(f"{where} refused the login, {waited}. Check the login stored for it.")
    if step == "enable" and isinstance(e, ValueError):
        return PermissionError(f"{where} did not accept the enable password, {waited}.")
    inner = e.__context__ if "NetmikoTimeoutException" in names else e  # the package wraps the real error
    if (isinstance(inner, TimeoutError) or "ReadTimeout" in names
            or "No existing session" in str(e) or "timed out" in str(inner).lower()):
        return TimeoutError(f"{where} did not answer: no session {waited}.")
    if isinstance(e, OSError) or "SSHException" in names:
        why = f" ({inner})" if isinstance(inner, Exception) and str(inner).strip() else ""
        return ConnectionError(f"No session to {where}, {waited}{why}.")
    return None


# --- the run record --------------------------------------------------------------------------

class RecordEntry:
    __slots__ = ("device", "command", "start", "seconds", "ok", "error")

    def __init__(self, device: str, command: str, start: datetime, seconds: float, ok: bool, error: str) -> None:
        self.device = device
        self.command = command
        self.start = start  # UTC
        self.seconds = seconds
        self.ok = ok
        self.error = error


_RECORD: list[RecordEntry] = []


def record() -> list[RecordEntry]:
    return list(_RECORD)


def write_record(target: str) -> None:
    """Empty target: a table on standard error. Otherwise a CSV file with a header."""
    head = ["device", "command", "start_local", "start_utc", "seconds", "ok", "error"]
    rows = [[e.device, e.command, e.start.astimezone().isoformat(timespec="seconds"),
             e.start.isoformat(timespec="seconds"), f"{e.seconds:.2f}", str(e.ok), e.error] for e in _RECORD]
    if target:
        with open(target, "w", encoding="utf-8", newline="") as f:
            csv.writer(f).writerows([head, *rows])
        return
    widths = [max(len(r[i]) for r in [head, *rows]) for i in range(len(head))]
    for r in [head, *rows]:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip(), file=sys.stderr)


# --- sessions --------------------------------------------------------------------------------

JUNOS_PROMPT = r"(?:^|\n)[\w.@:-]+[>#]\s*$"
_JUNOS_PIPES = ("match", "except", "count", "find", "last", "display", "no-more")  # no-more: DESIGN.md 35.4


def _pipes(command: str, sign: str = "|") -> list[int]:
    """Where the pipes of a Junos command stand. A | inside a quoted string is not a pipe.
    With another sign: where that sign stands outside a quoted string."""
    out: list[int] = []
    quoted = False
    i = 0
    while i < len(command):
        c = command[i]
        if quoted and c == "\\":
            i += 1
        elif c == '"':
            quoted = not quoted
        elif c == sign and not quoted:
            out.append(i)
        i += 1
    if quoted:
        raise PermissionError(f"'{command}' was refused: a quoted string is never closed.")
    return out


def _check_junos(command: str) -> None:
    """DESIGN.md 30.2: show, ping, traceroute, file list, file show, and only the pipes that write nothing."""
    cuts = _pipes(command)
    parts = [command[a + 1:b] for a, b in zip([-1, *cuts], [*cuts, len(command)])]
    w = parts[0].lower().split()
    if not (w[:1] in (["show"], ["ping"], ["traceroute"]) or w[:2] in (["file", "list"], ["file", "show"])):
        raise PermissionError(f"'{command}' was refused: a session is read-only and accepts on Junos only commands "
                              "that start with show, ping, traceroute, file list, file show. "
                              "A change belongs in a change block.")
    for p in parts[1:]:
        word = p.split()[0].lower() if p.split() else ""
        if word not in _JUNOS_PIPES:
            raise PermissionError(f"'{command}' was refused: after a | a session accepts only "
                                  f"{', '.join(_JUNOS_PIPES)}. The others may write a file on the device.")


def _junos_command(command: str) -> str:
    """The command as it is sent. A ping on Junos never ends by itself: with no count it gets count 5."""
    cuts = _pipes(command)
    head = command[:cuts[0]] if cuts else command
    w = head.lower().split()
    if w[:1] != ["ping"] or "count" in w:
        return command
    return head.rstrip() + " count 5" + (" " + command[cuts[0]:] if cuts else "")


def _check(command: str, platform: str = "ios") -> None:
    """The read-only guarantee: only the allowed first words, one line, no file writes."""
    if "\n" in command or "\r" in command:
        raise PermissionError("The command holds a line break, which could hide a second command. "
                              "Send one command at a time.")
    if platform == "junos":
        return _check_junos(command)
    first = command.split()[0].lower() if command.split() else ""
    if first not in _ALLOWED:
        raise PermissionError(f"'{command}' was refused: a session is read-only and accepts only commands that "
                              f"start with {', '.join(_ALLOWED)}. A change belongs in a change block.")
    m = _WRITES.search(command)
    if m:
        raise PermissionError(f"'{command}' was refused: '| {m.group(1).lower()}' writes a file on the device, "
                              "and a session is read-only.")
    # DESIGN.md 74.1: where > is not known to be a plain sign, it may write the answer to a file
    # A backslash before a quote is read both ways, since the device may not take it as an escape.
    if platform not in _PLAIN_ARROW and ">" in command and (
            _pipes(command, ">") or _pipes(command.replace("\\", " "), ">")):
        raise PermissionError(f"'{command}' was refused: on {platform} a '>' can write a file on the device, "
                              "and a session is read-only. To search for the sign itself, put the pattern "
                              "in double quotes.")


class Session:
    """A read-only session to one device, made by ssh() or serial(). Use it in a `with` block so it
    is closed at the end. .device is the device it talks to."""

    def __init__(self, device: Device, transport: _Transport) -> None:
        self.device = device
        self._t = transport

    def __enter__(self) -> Session:
        return self

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        self.close()

    def close(self) -> None:
        """Close the session. A `with` block does it for you."""
        self._t.close()

    def show(self, command: str) -> Output:
        """run() with "show " put in front when the command does not start with it: s.show("version")."""
        c = command.lstrip()  # the right end is left for run() to check for line breaks
        return self.run(c if c.lower().startswith("show ") else f"show {c}")

    def run(self, command: str) -> Output:
        """Send one read-only command and return its output. Each command goes in the run record.

        Accepted first words: show, ping, traceroute, dir, more (on Junos: show, ping, traceroute,
        file list, file show). Anything else, a line break or a pipe that writes a file raises
        PermissionError. On Junos a ping with no count gets count 5."""
        return self._read(command)

    def _read(self, command: str, warn: bool = True) -> Output:
        """run(). warn=False: the caller says a refusal in its own words (neighbors, DESIGN.md 81.2)."""
        c = command.strip()
        start, t0 = clock.now_utc(), time.monotonic()
        try:
            _check(command, self.device.platform)
            if self.device.platform == "junos":
                c = _junos_command(c)
            text = self._t.send(c)
        except Exception as e:
            _RECORD.append(RecordEntry(self.device.name, c, start, time.monotonic() - t0, False, str(e)))
            raise
        refused = _refusal(text, self.device.platform)
        _RECORD.append(RecordEntry(self.device.name, c, start, time.monotonic() - t0, not refused, refused))
        if refused and warn:  # DESIGN.md 81.2: the value stays as it was, so a program that ran keeps running
            print(f"warning: {self.device.name} refused '{c}': {refused}", file=sys.stderr)
        return Output(text, c, self.device)


def _refusal(text: str, platform: str) -> str:
    """The device's words when it refused a read, else "". Only the start of the answer counts: an
    optional line of carets, then the mark. The same words deeper in an answer, a log line for one,
    are data (DESIGN.md 81.2)."""
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    if lines and set(lines[0]) == {"^"}:
        lines = lines[1:]
    mark = _JUNOS_REFUSED if platform == "junos" else _READ_REFUSED
    return " ".join(lines[:3]) if lines and mark.match(lines[0]) else ""


def ssh(d: Device, via: Device | None = None) -> Session:
    """A read-only session, through the jump host `via` when one is given.
    With BOGO_REPLAY set, saved outputs are read and nothing connects."""
    _device_type(d.platform)
    replay = os.environ.get("BOGO_REPLAY")
    if replay:
        return Session(d, _Replay(Path(replay), d))
    save = os.environ.get("BOGO_SAVE_REPLAY")
    return Session(d, _Live(d, Path(save) if save else None, via))


def serial(port_name: str, speed: int = 9600, platform: str = "ios", login: str = "default") -> Session:
    """A read-only session over a console port (DESIGN.md 26.5), the same as an SSH one. The device is
    named after the port. A console that asks for no login works: with no login stored for the
    profile, the user and the password are empty. With BOGO_REPLAY set, nothing is opened."""
    platforms.serial_type(platform)  # a platform without a console driver is refused before anything opens
    if isinstance(speed, bool) or not isinstance(speed, int) or speed <= 0:
        raise ValueError(f"speed is the line speed in bits per second, such as 9600, not {speed!r}.")
    # COM3 stays COM3; /dev/ttyUSB0 becomes ttyUSB0, a name that can also be a replay folder
    d = Device(name=Path(port_name).name or port_name, ip=IP("0.0.0.0"), platform=platform, extra={"login": login})
    replay = os.environ.get("BOGO_REPLAY")
    if replay:
        return Session(d, _Replay(Path(replay), d))
    if importlib.util.find_spec("serial") is None:
        raise _missing("pyserial")
    save = os.environ.get("BOGO_SAVE_REPLAY")
    return Session(d, _Live(d, Path(save) if save else None, port={"port": port_name, "baudrate": speed}))


# --- output and tables -----------------------------------------------------------------------

class Row:
    """One line of a table. row.status and row["status"] give the same text."""

    __slots__ = ("_d",)

    def __init__(self, data: Mapping[str, object]) -> None:
        self._d = {k.lower(): " ".join(map(str, v)) if isinstance(v, list) else str(v) for k, v in data.items()}

    @property
    def columns(self) -> list[str]:
        """The column names, in small letters, in their order."""
        return list(self._d)

    def _unknown(self, name: str) -> str:
        return f"this table has no column '{name}'. Columns: {', '.join(self._d)}."

    def __getattr__(self, name: str) -> str:
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return self._d[name.lower()]  # the names are kept in small letters: row.publicIp reads publicip
        except KeyError:
            raise AttributeError(self._unknown(name)) from None

    def __getitem__(self, name: str) -> str:
        try:
            return self._d[name.lower()]
        except KeyError:
            raise KeyError(self._unknown(name)) from None

    def __repr__(self) -> str:
        return f"Row({self._d})"


class Output:
    """The answer of one command. str() gives the text; "word" in output looks for a text in it.

    text: the whole output as the device sent it
    command: the command as it was sent
    device: the device that answered"""

    def __init__(self, text: str, command: str, device: Device) -> None:
        self.text = text
        self.command = command
        self.device = device

    def __str__(self) -> str:
        return self.text

    def __contains__(self, item: object) -> bool:
        return isinstance(item, str) and item in self.text

    @property
    def lines(self) -> list[str]:
        """The text cut into lines."""
        return self.text.splitlines()

    def table(self) -> list[Row]:
        """The output read into rows with the ntc-templates layouts. ValueError when no layout is known
        for this command on this platform; .text and .lines still hold the output."""
        platform = _device_type(self.device.platform)
        try:
            from ntc_templates.parse import ParsingException, parse_output  # type: ignore[import-untyped]  # no type hints shipped
            from textfsm import TextFSMError  # type: ignore[import-untyped]  # ntc_templates is built on it
        except ImportError:
            raise _missing("ntc_templates") from None
        try:
            rows: list[Mapping[str, object]] = parse_output(platform=platform, command=self.command, data=self.text)
        except ParsingException:
            raise ValueError(f"There is no known layout for '{self.command}' on platform {self.device.platform}. "
                             ".text and .lines hold the raw output.") from None
        except TextFSMError:  # a layout that does not know a line of this release (DESIGN.md 81.6)
            raise ValueError(f"The known layout for '{self.command}' on platform {self.device.platform} cannot "
                             "read this answer. .text and .lines hold the raw output.") from None
        return [Row(r) for r in rows]


# --- backup and diff -------------------------------------------------------------------------

class Config:
    """A device configuration, from backup() or load_config(). On Junos the searches see only the
    statements in effect.

    device: the device it belongs to
    text: the configuration as it was read
    taken: when it was read, in UTC, as ISO text (for a file: the time the file was last written)"""

    def __init__(self, device: Device, text: str, taken: str) -> None:
        self.device = device
        if device.platform == "aireos":  # its answer holds an empty line after each line (DESIGN.md 81.4)
            text = "".join(x for x in text.splitlines(keepends=True) if x.strip())
        self.text = text
        self.taken = taken  # UTC, ISO
        self.inherited = False  # Junos: read from the device with what it takes from groups

    def _junos(self) -> bool:
        return self.device.platform == "junos"

    @property
    def lines(self) -> list[str]:
        """The text cut into lines, as it is."""
        return self.text.splitlines()

    def save(self, path: str) -> None:
        """Write the text to a file in UTF-8. load_config() reads it back."""
        Path(path).write_text(self.text, encoding="utf-8")

    # DESIGN.md 21.1: the reading is in confobj, imported late (it imports this module).
    def _need(self) -> None:
        platforms.need(self.device, "confobj", "The configuration object")

    @property
    def hostname(self) -> str:
        """The name in the hostname line (system host-name on Junos). Empty text when there is none."""
        from bogolang import confobj
        self._need()
        if self._junos():
            from bogolang import junos
            return junos.hostname(self.text)
        return confobj.hostname(self.text)

    def find(self, start: str) -> list[str]:
        """Every line, at any depth, that starts with this text, without its indentation. On Junos: every
        statement in effect whose path holds these words side by side, as one line."""
        from bogolang import confobj
        self._need()
        if self._junos():
            from bogolang import junos
            return junos.find(self.text, start)
        return confobj.find(self.text, start)

    def has(self, start: str) -> bool:
        """True when find() finds at least one line."""
        return bool(self.find(start))

    def section(self, start: str) -> list[Section]:
        """Every block, at any depth, whose first line starts with this text: c.section("router ospf")."""
        from bogolang import confobj
        self._need()
        if self._junos():
            from bogolang import junos
            return junos.sections(self.text, start)
        return confobj.sections(self.text, start)

    @property
    def interfaces(self) -> list[InterfaceConfig]:
        """Every interface block, read into fields. On Junos one entry per interface, then one per unit.
        An interface whose name cannot be read is left out."""
        from bogolang import confobj
        self._need()
        if self._junos():
            from bogolang import junos
            return junos.interfaces(self.text)
        return confobj.interfaces(self.text)

    # DESIGN.md 30.4: what only a Junos configuration has
    @property
    def set_lines(self) -> list[str]:
        """Junos only: the whole configuration as set lines, with a deactivate line after what it
        switches off. ValueError on another platform."""
        from bogolang import junos
        platforms.need(self.device, "paths", "set_lines")
        return junos.set_lines(self.text)

    @property
    def inactive(self) -> list[str]:
        """Junos only: the paths marked inactive, such as "interfaces ge-0/0/1". ValueError on another platform."""
        from bogolang import junos
        platforms.need(self.device, "paths", "inactive")
        return junos.inactive(self.text)

    @property
    def warnings(self) -> list[str]:
        """What a reader of this configuration must know. Empty on most configurations."""
        if not self._junos():
            return []
        from bogolang import junos
        return junos.warnings(self.text, self.inherited)


def backup(d: Device) -> Config:
    """Read the running configuration of d over a read-only SSH session. Nothing is written on the device.
    With BOGO_REPLAY set, the saved output is read. Use .save(path) to keep it in a file."""
    platforms.need(d, "config", "backup()")
    taken = clock.now_utc().isoformat(timespec="seconds")
    with ssh(d) as s:
        return Config(d, s.run(platforms.command(d, "config") or "").text, taken)


class ConfigDiff:
    """What diff() found. bool(d) is True when there is a difference. print() shows - and + lines.

    added: the lines only in b, each with its section lines in front (on Junos: set lines)
    removed: the lines only in a, written the same way"""

    def __init__(self, added: list[str], removed: list[str]) -> None:
        self.added = added
        self.removed = removed

    def __bool__(self) -> bool:
        return bool(self.added or self.removed)

    def __str__(self) -> str:
        return "\n".join([f"- {x}" for x in self.removed] + [f"+ {x}" for x in self.added]) or "No difference."


# Comment lines and the two lines IOS puts above the configuration change on every run.
_NOISE = ("!", "Building configuration", "Current configuration :")


def _paths(text: str) -> list[str]:
    """Each line with its section lines in front: 'interface Gi0/0/1 / description Uplink'."""
    out: list[str] = []
    stack: list[tuple[int, str]] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.strip().startswith(_NOISE):
            continue
        indent = len(line) - len(line.lstrip())
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, line.strip()))
        out.append(" / ".join(t for _, t in stack))
    return out


def _minus(x: list[str], y: list[str]) -> list[str]:
    """The lines of x not in y, counting repeats, in the order of x."""
    left = Counter(y)
    out: list[str] = []
    for k in x:
        if left[k]:
            left[k] -= 1
        else:
            out.append(k)
    return out


def diff(a: Config, b: Config) -> ConfigDiff:
    """Section by section. A section that only moved is not reported."""
    if a.device.platform == "junos" and b.device.platform == "junos":  # each set line stands by itself
        return ConfigDiff(added=_minus(b.set_lines, a.set_lines), removed=_minus(a.set_lines, b.set_lines))
    pa, pb = _paths(a.text), _paths(b.text)
    return ConfigDiff(added=_minus(pb, pa), removed=_minus(pa, pb))


# --- logins ----------------------------------------------------------------------------------

_ASKED: dict[str, tuple[str, Secret, Secret | None]] = {}
_LOGIN_LOCK = threading.Lock()  # parallel sessions ask the keyboard one at a time


def _login(d: Device, ask: bool = True) -> tuple[str, Secret, Secret | None]:
    """User, password, enable secret. Asked before, then the OS store, then the keyboard.
    ask=False (a console port): with nothing stored, an empty user and password, not the keyboard."""
    profile = d.extra.get("login", "") or "default"
    with _LOGIN_LOCK:
        if profile in _ASKED:
            return _ASKED[profile]
        try:
            import keyring
            from keyring.errors import KeyringError
        except ImportError:
            raise _missing("keyring") from None
        try:
            raw = keyring.get_password("bogolang", profile)
        except KeyringError:  # no usable store on this machine: fall through to the keyboard
            raw = None
        if raw:
            try:
                j = json.loads(raw)
                got = (str(j["user"]), Secret(str(j["password"])), Secret(str(j["enable"])) if j.get("enable") else None)
            except (ValueError, KeyError, TypeError):
                raise RuntimeError(f"The stored login for profile '{profile}' is damaged. "
                                   f"Store it again with: bogo login {profile}") from None
        elif not ask:
            return "", Secret(""), None  # not kept: an SSH session of this profile still asks
        elif sys.stdin is None or not sys.stdin.isatty():
            raise RuntimeError(f"No login is stored for profile '{profile}' and there is no keyboard to ask for one. "
                               f"Store a login first with: bogo login {profile}")
        else:
            print(f"Login for profile '{profile}' (device {d.name})", file=sys.stderr)
            print("User: ", end="", file=sys.stderr, flush=True)
            user = input()
            password = Secret(getpass.getpass("Password: "))
            enable = getpass.getpass("Enable secret (Enter for none): ")
            got = (user.strip(), password, Secret(enable) if enable else None)
        _ASKED[profile] = got
        return got


def store_login(profile: str, user: str, password: Secret, enable: Secret | None) -> None:
    """Save a login in the operating system's protected store (for `bogo login`)."""
    try:
        import keyring
    except ImportError:
        raise _missing("keyring") from None
    value = json.dumps({"user": user, "password": password.reveal(), "enable": enable.reveal() if enable else ""})
    keyring.set_password("bogolang", profile, value)
    _ASKED.pop(profile, None)


def forget_login(profile: str) -> None:
    """Remove a stored login. Raises ValueError when none is stored."""
    try:
        import keyring
    except ImportError:
        raise _missing("keyring") from None
    if keyring.get_password("bogolang", profile) is None:
        raise ValueError(f"No login is stored for profile '{profile}'.")
    keyring.delete_password("bogolang", profile)
    _ASKED.pop(profile, None)
