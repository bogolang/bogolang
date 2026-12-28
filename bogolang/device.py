"""Device commands: inventory, read-only SSH sessions, tables, backup, diff, the run record.

DESIGN.md 5.2, 6.3 and 6.4. netmiko, ntc_templates and keyring are imported only when a
session, a table or a login needs them. With BOGO_REPLAY set, no connection is ever made.
"""
from __future__ import annotations

import bisect
import csv
import getpass
import importlib.util
import ipaddress
import json
import logging
import os
import re
import shutil
import string
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any, Protocol

from bogolang import clock, diag, hostkeys, platforms
from bogolang.net import IP, Intf, Net
from bogolang.secret import Secret

if TYPE_CHECKING:
    from bogolang.confobj import InterfaceConfig, Section

__all__ = ["Device", "inventory", "ssh", "serial", "HostKeyError", "Session", "Output", "Row", "Config", "ConfigDiff", "backup", "diff"]

PLATFORMS = platforms.NETMIKO  # the table is in platforms.py (DESIGN.md 26.6)
_ALLOWED = ("show", "ping", "traceroute", "dir", "more")
# the device's own words for a read it did not take; the lines of a change have their own table,
# platforms.MARKS (DESIGN.md 90.24). "Invalid command" is the word of NX-OS (DESIGN.md 81.8)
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


# the port of every SSH session. Private: the tests set it to the port of their server (DESIGN.md 90.45 9.4)
_SSH_PORT = 22


class HostKeyError(ConnectionError):
    """A session that checks host keys (ssh(..., strict=True)) was refused, before any login was sent.
    Bogolang raises it; a program catches it and reads its fields.

    device: the name of the host refused, the device or the jump host
    address: its address
    case: unknown, changed, other type, revoked, two keys or no key"""

    def __init__(self, sentence: str, device: str, address: IP, case: str) -> None:
        super().__init__(sentence)
        self.device = device
        self.address = address
        self.case = case

    def __reduce__(self) -> tuple[object, ...]:
        return (diag.remade, (type(self), self.args), diag.state(self))  # DESIGN.md 90.49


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

# how long a line of a change waits for the device: a configuration line, `configure confirm`, a
# step of Junos (DESIGN.md 90.30)
LINE_WAIT = 120
# seconds of quiet after the prompt that ends the wait for a line or a read of a change: half the
# package's own blind wait (read_channel_timing, last_read=2.0), since a prompt has already come (DESIGN.md 90.33)
QUIET = 1.0
# seconds: how long a Junos change waits for the answer that a read of its verify part did not get (DESIGN.md 91.22)
CATCH_UP = 30


class _Transport(Protocol):
    last_prompt: str  # the last thing read was this prompt; "" when not so or not known (DESIGN.md 90.31)
    before: tuple[str, ...]  # text printed before the echo of the last read of a change (DESIGN.md 90.32)
    # the last line or command really handed to the package (DESIGN.md 90.33, 90.38 point 3)
    wrote: str
    # the last line or read given to the session was handed to the package. Set false when one is given
    # (and by the caller before its own checks), true at the hand-over; never told from the text (90.40)
    handed: bool
    # called after a settle, before a line or a read is written: the change's timer is checked again
    # there (DESIGN.md 90.37 point 4). None: nothing to check
    ready: Callable[[], None] | None
    def send(self, command: str, change: bool = False) -> str: ...
    # one line of a change on Cisco (change.py), `configure confirm` included (DESIGN.md 90.31)
    def config_line(self, line: str) -> str: ...
    def step(self, command: str) -> str: ...  # one line of a Junos change block, in whatever mode the device is
    def catch_up(self) -> None: ...  # read the answer a cut-short `step` still owes; write nothing (DESIGN.md 91.22)
    def close(self) -> None: ...


def _slug(command: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


class _Replay:
    """Reads saved outputs from <folder>/<device>/<slug>.txt. Makes no connection."""

    last_prompt = ""  # a replay reads no prompt
    before: tuple[str, ...] = ()
    wrote = ""
    handed = False
    ready: Callable[[], None] | None = None  # a replay never settles

    def __init__(self, folder: Path, d: Device) -> None:
        self._dir = folder / d.name

    def config_line(self, line: str) -> str:
        self.wrote, self.handed = line, True
        return ""  # a replay changes nothing: the lines only go to the run record

    def step(self, command: str) -> str:
        """A replay changes nothing. It answers as a device that takes every line, and reads the
        saved output of a `run show ...`."""
        if command.startswith("run "):
            return self.send(command[4:])
        if command == "commit check":
            return "configuration check succeeds"
        return "commit complete" if command.split()[:1] == ["commit"] else ""

    def catch_up(self) -> None:
        pass  # a replay owes no answer

    def send(self, command: str, change: bool = False) -> str:
        f = self._dir / f"{_slug(command)}.txt"
        if not f.is_file():
            raise RuntimeError(f"Replay mode has no saved output for '{command}'. The file needed is {f}.")
        with open(f, encoding="utf-8", newline="") as h:  # the line ends of a live session (DESIGN.md 91.5 R8)
            return _one_end(h.read())

    def close(self) -> None:
        pass


class _Live:
    """netmiko over SSH, or over a console port when `port` holds netmiko's serial_settings.
    The tests replace netmiko's ConnectHandler: they never open a connection."""

    _lost = ""  # the prompt was not found after a line cut short: the session takes no more lines
    _settles = True  # a read cut short is settled before the next line (DESIGN.md 90.27 point 3)
    # the last thing read on the session was this prompt. Set only by a read that ended on it; every
    # line, read, error, stop and settle clears it first (DESIGN.md 90.31)
    last_prompt = ""
    before: tuple[str, ...] = ()  # text printed before the echo of the last read of a change (90.32)
    # the last line written: its echo may be drawn again before the next one. Set only once the line
    # is handed to the package, after the search for the prompt (DESIGN.md 90.33 points b and c)
    wrote = ""
    handed = False  # the last line or read given was handed to the package (DESIGN.md 90.40)
    # set by a change while the device's timer runs: called after a settle, before the write (90.37 point 4)
    ready: Callable[[], None] | None = None

    def __init__(self, d: Device, save: Path | None, via: Device | None = None,
                 port: dict[str, object] | None = None, strict: bool = False) -> None:
        try:
            from netmiko import ConnectHandler
        except ImportError:
            raise _missing("netmiko") from None
        _quiet()
        jk, dk = _from_file(d, via) if strict else (None, None)
        user, password, enable = _login(d, ask=port is None)
        self._jump: _Closable | None = None
        sock: object = None
        start, t0 = clock.now_utc(), time.monotonic()
        who, step = via or d, "login"  # the jump host first, when there is one
        try:
            if via is not None:
                self._jump, sock = _tunnel(via, d) if jk is None else _tunnel(via, d, jk)
                who = d
            where: dict[str, object] = ({"device_type": _device_type(d.platform), "host": str(d.ip), "sock": sock}
                                        if port is None else
                                        {"device_type": platforms.serial_type(d.platform), "serial_settings": port})
            if port is None and _SSH_PORT != 22 and not _no_key(d):
                where["port"] = _SSH_PORT
            # allow_auto_change=False: the ASA driver would set its terminal width in configuration
            # mode at every login (DESIGN.md 81.5). A read-only session never enters it.
            with _known_file(d, dk) as strict_args:
                self._conn = ConnectHandler(username=user, password=password.reveal(), secret=enable.reveal()
                                            if enable else "", allow_auto_change=False, **where, **strict_args)
            step = "enable"
            if enable:
                self._conn.enable()
        except Exception as e:
            if self._jump is not None:
                self._jump.close()
            mine: Exception | None = None
            if port is None:
                is_jump = via is not None and who is via
                known = jk if is_jump else dk
                mine = _key_refused(e, who, via, is_jump, known) if known is not None else None
                mine = mine or _not_opened(e, who, step, time.monotonic() - t0)
            _failed(d, "ssh" if port is None else "serial", start, time.monotonic() - t0,
                    str(mine or e) or type(e).__name__)
            if mine is not None:
                raise mine from None  # the package's text names its platform word and gives a page of advice
            raise
        except BaseException:
            if self._jump is not None:
                self._jump.close()
            raise
        self._save = save / d.name if save else None
        self._unsure = False  # a line was cut short: its answer may still come (_settle)
        # only the platforms of the line-by-line change: their prompt and the cancel key are designed for
        self._settles = platforms.has(d.platform, "change") and d.platform != "junos"

    def send(self, command: str, change: bool = False) -> str:
        """A read. change: a read of the verify part of a change. When the session has just read a
        prompt, it waits for that same prompt after the echo, as a line of a change does: no empty
        line, no fixed wait for the echo, and a row that only looks like a prompt does not end it
        (DESIGN.md 90.31). On a platform that settles where the package does not wait for the echo
        itself, every read waits so, for the prompt the package's search finds (90.41). Every other read
        goes the package's way."""
        known, self.last_prompt, self.before, self.handed = self.last_prompt, "", (), False
        # `wrote` keeps the line before until this read is handed over: a settle that fails, or the
        # timer checked again after it, writes nothing (DESIGN.md 90.38 point 3)
        last = self.wrote
        late = f"The device did not finish its answer to '{command}' in time."
        settled = self._settle()
        if settled and self.ready is not None:
            self.ready()  # the settle took time: the change's timer is checked again (DESIGN.md 90.37)
        self.wrote, self.handed = command, True
        try:
            mine = change and bool(known)
            # where the package does not wait for the echo (its own flag; the ASA driver), a prompt left
            # over from its search for the prompt would end the read: Bogolang's echo rule waits. Only on
            # the platforms whose prompt and echo rules Bogolang owns, those that settle (90.41)
            if mine or (self._settles and getattr(self._conn, "global_cmd_verify", None) is False):
                if not mine:
                    try:
                        known = str(self._conn.find_prompt())  # the package's own search, as it made it before
                    except ValueError:  # no prompt at all: the package's fallback is no exact prompt
                        raise TimeoutError(late) from None
                prompt = rf"(?:^|\n){re.escape(known)}{_PROMPT_TAIL}"
                text, self.before = _after_echo(self._until_echo(command, prompt, _READ_WAIT, late, settled),
                                                command, prompt, last, known)
                self.last_prompt = known if change else ""  # a plain read leaves it empty (90.31 point 3)
            else:
                text = str(self._conn.send_command(command))
        except BaseException as e:  # as in config_line: the rest of the answer is no answer to the next line
            self._unsure = self._settles
            if type(e).__name__ != "ReadTimeout":
                raise
            # the SSH package prints a page of advice here; one sentence is enough
            raise TimeoutError(late) from None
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
                                           strip_command=True, read_timeout=LINE_WAIT, cmd_verify=False))

    def catch_up(self) -> None:
        """Read the answer that a cut-short `step` left on its way, up to its prompt and a quiet behind it,
        and throw it away. It writes nothing and touches no mark of the session (DESIGN.md 91.22)."""
        text, t0 = "", time.monotonic()
        came = t0
        while True:
            more = str(self._conn.read_channel())
            now = time.monotonic()
            if more:
                text, came = text + more, now
            if now - came >= QUIET and re.search(JUNOS_PROMPT, text):
                return
            if now - t0 >= CATCH_UP:
                raise TimeoutError("the device did not finish its answer")
            time.sleep(0.1)

    def config_line(self, line: str) -> str:
        """Send one line of a change on Cisco and wait for the prompt that follows it. Gives all the
        device printed: the echo, the answer, the prompt (DESIGN.md 90.21). The caller sorts it."""
        late = f"the device did not give its prompt back within {LINE_WAIT} seconds after `{line.strip()}`"
        self.last_prompt, self.handed = "", False
        try:
            settled = self._settle()
            if settled and self.ready is not None:
                self.ready()  # the settle took time: the change's timer is checked again (DESIGN.md 90.37)
            # from here the line is the package's to write (DESIGN.md 90.33 point b); until here `wrote`
            # keeps the line before (90.38 point 3). Handed over is its own fact, a blank line too (90.40)
            self.wrote, self.handed = line, True
            text = self._until_echo(line, CISCO_PROMPT, LINE_WAIT, late, settled)
        except BaseException as e:  # Ctrl+C or a timeout: what the device still prints is no answer to the next
            # a settle that failed or was stopped left the session unsure itself; once settled, a stop
            # before the write (the timer checked again) leaves it sure: nothing was written
            self._unsure = self._unsure or self.handed
            if type(e).__name__ != "ReadTimeout":
                raise
            # the SSH package prints a page of advice here; one sentence is enough
            raise TimeoutError(late) from None
        m = re.search(CISCO_PROMPT, text)  # the last prompt, the one at the end, before any log message after it
        self.last_prompt = m.group().strip().split("\n")[0].strip() if m else ""
        return text

    def _until_echo(self, line: str, prompt: str, wait: float, late: str, settled: bool = False) -> str:
        """Write the line and read up to the prompt that follows its echo, then on until a quiet: `wait`
        seconds in all. The package writes nothing else: no empty line to find the prompt, no wait for
        the echo (90.31). Each step is judged on the whole text, however the device cut it into pieces,
        and a log message never makes the wait longer (DESIGN.md 90.34). settled: the cancel key was
        just sent, and its late echo before the echo of the line is dropped (90.34)."""
        t0 = time.monotonic()
        # cmd_verify=False: a long line may not come back as it was sent (_is_echo knows it redrawn)
        text = str(self._conn.send_command(line, expect_string=prompt, strip_prompt=False,
                                           strip_command=False, read_timeout=wait, cmd_verify=False))
        came = [(len(text), time.monotonic())]  # how long the text was after each read, and when
        said = _Said(line)
        last = False  # the one read made at the hard end has been made
        while True:
            now, end = time.monotonic(), said.until(text)
            # the quiet counts from the read that brought the last text that keeps the wait open, or the
            # first prompt after the echo when that came later (DESIGN.md 90.34 point 1, 90.37 point 1)
            left = came[bisect.bisect_left(came, end, key=lambda c: c[0])][1] + QUIET - now
            hard = t0 + wait - now
            # only a prompt after the echo ends the wait (90.27): one drawn again before it does not
            ready = (said.echoed or _has_echo(text[said.fixed:], line)) and bool(re.search(prompt, text))
            if not ready:
                left = hard
            ending = min(left, hard) <= 1e-9
            if ending and last:  # the hard end, after its one last read (DESIGN.md 90.29, 90.35)
                if not ready:
                    raise TimeoutError(late)
                return _no_cancel(text, line) if settled else text
            # the package's own read; it also joins the line feeds. When the wait would end, this is the
            # one more read that takes what came since the last one (DESIGN.md 90.35 point 1)
            more = str(self._conn.read_channel())
            last = ending and hard <= 1e-9
            if more:
                text += more
                came.append((len(text), time.monotonic()))
            elif ending and not last:  # the quiet has passed and the last read brought nothing
                return _no_cancel(text, line) if settled else text
            elif not ending:
                time.sleep(min(0.1, left, hard))  # 0.1 second: the package's delay in its reads by timing

    def _settle(self) -> bool:
        """After a line cut short, empty the channel and find the prompt again before the next line:
        netmiko writes a line without reading what is still waiting (DESIGN.md 90.21). Once it has
        failed, nothing more is written on the session: every later line raises at once (90.26, 90.27).
        Gives True when it settled the session."""
        if self._lost:
            raise TimeoutError(self._lost)
        if not self._unsure:
            return False
        try:
            self._conn.clear_buffer(backoff_max=1.0)
            # the cancel key, never an empty line: at a question such as [confirm] an empty line means
            # yes. On IOS it also leaves configuration mode; the next entry is checked (DESIGN.md 90.26)
            self._conn.write_channel("\x03")
            self._conn.read_until_pattern(pattern=CISCO_PROMPT, read_timeout=10)
            self._conn.clear_buffer(backoff_max=1.0)  # a prompt that came late, after the one read
        except Exception as e:
            timeout = type(e).__name__ == "ReadTimeout"
            self._lost = ("the device did not give its prompt back after a line that was cut short" if timeout
                          else str(e) or type(e).__name__)
            if not timeout:
                raise
            raise TimeoutError(self._lost) from None
        self._unsure = False
        return True

    def close(self) -> None:
        try:
            if self._lost or self._unsure:
                # the package's cleanup writes an empty line, `end` and `exit`: at a question still open
                # an empty line means yes. Its disconnect then only closes the transport (DESIGN.md 90.29)
                setattr(self._conn, "cleanup", lambda *a, **k: None)
            try:
                self._conn.disconnect()
            except BaseException:
                # a stop inside the package's cleanup leaves its transport open (the cleanup has no
                # finally): close it with nothing more written, then the stop goes on (DESIGN.md 90.35)
                setattr(self._conn, "cleanup", lambda *a, **k: None)
                try:
                    self._conn.disconnect()
                except Exception:
                    pass
                raise
        finally:
            if self._jump is not None:
                self._jump.close()


class _Closable(Protocol):
    def close(self) -> None: ...


class _NoWay(Exception):
    """The jump host is reached, and it could not reach the port of the device (DESIGN.md 91.21, 4-43)."""


def _tunnel(via: Device, d: Device, known: hostkeys.Known | None = None, port: int | None = None,
            sock: object = None) -> tuple[_Closable, object]:
    """Log in to the jump host and open a path from it to port 22 of the device. known: the known keys
    of the jump host, when the session checks host keys (DESIGN.md 90.45 9.3). port: another port of the
    device; then _NoWay tells a port that the jump host cannot reach. sock: the open connection to the
    jump host, when the caller made it (DESIGN.md 91.21, 4-42)."""
    import paramiko  # type: ignore[import-untyped]  # netmiko is built on it, so it is always there

    user, password, _ = _login(via)
    jump = paramiko.SSHClient()
    more: dict[str, object] = {}
    if known is None:
        # an unknown host key is accepted: the same choice netmiko makes for the device itself
        jump.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    else:
        jump.set_missing_host_key_policy(paramiko.RejectPolicy())
        for key, _ in known.keys:
            jump.get_host_keys().add(_key_name(via), key.get_name(), key)
        more["disabled_algorithms"] = known.disabled()
    if sock is not None:
        more["sock"] = sock
    transport: Any = None
    try:
        jump.connect(str(via.ip), port=_SSH_PORT, username=user, password=password.reveal(), look_for_keys=False,
                     allow_agent=False, timeout=15, **more)
        transport = jump.get_transport()
        assert transport is not None
        return jump, transport.open_channel("direct-tcpip", (str(d.ip), _SSH_PORT if port is None else port),
                                            ("127.0.0.1", 0), timeout=15)
    except paramiko.ChannelException as e:
        jump.close()
        if port is not None and e.code == 2:  # "connect failed"
            raise _NoWay from None
        raise RuntimeError(f"{via.name} refused to open a path to {d.name}. A jump host must be an SSH server "
                           "that allows forwarding. A Linux server does. A Cisco device does not.") from None
    except BaseException as e:
        # transport is set after the login: with the session alive, the channel was not opened in time
        late = (port is not None and transport is not None and transport.is_active()
                and isinstance(e, paramiko.SSHException))
        jump.close()
        if late:
            raise _NoWay from None
        raise


def _not_opened(e: Exception, d: Device, step: str, seconds: float) -> Exception | None:
    """Bogolang's own error for an SSH session that did not open (DESIGN.md 81.2), or None when the
    error is not about the connection. It names the device, its address and the port, never the login
    nor the package's platform word. The package's errors are known by their class names."""
    names = {c.__name__ for c in type(e).__mro__}
    where = f"{d.name} ({d.ip}, port {_SSH_PORT})"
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


_QUIET = False  # the NullHandler of the logger paramiko is set (DESIGN.md 90.45 5.6)


def _quiet() -> None:
    """The package's own lines of a failed opening do not reach the screen (90.45 5.6, 91.21 4-45)."""
    global _QUIET
    if not _QUIET:
        logging.getLogger("paramiko").addHandler(logging.NullHandler())
        _QUIET = True


def _no_key(d: Device) -> bool:
    """The driver runs over Telnet or a serial line: there is no host key (DESIGN.md 90.45 section 8)."""
    kind = _device_type(d.platform)
    return "_telnet" in kind or "_serial" in kind


def _key_name(d: Device) -> str:
    """The name paramiko looks up for the host: its address at port 22, [ADDRESS]:PORT at another port."""
    return str(d.ip) if _SSH_PORT == 22 else f"[{d.ip}]:{_SSH_PORT}"


def _where(d: Device, via: Device | None, is_jump: bool, port: int | None = None) -> hostkeys.Where:
    """port: the port of the device, _SSH_PORT when None. The jump host is always reached on _SSH_PORT."""
    if is_jump:
        return hostkeys.Where(d.name, d.ip, _SSH_PORT, is_jump=True)
    return hostkeys.Where(d.name, d.ip, _SSH_PORT if port is None else port, (via.name, via.ip) if via else None,
                          jump_port=_SSH_PORT)


def _from_file(d: Device, via: Device | None, port: int | None = None,
               command: str = "ssh") -> tuple[hostkeys.Known | None, hostkeys.Known]:
    """The cases decided from the file alone, the jump host first, before any connection and before any
    login is read (DESIGN.md 90.45 3.3). Raises HostKeyError, with its row, `command`, in the run record.
    port: the port of the device, _SSH_PORT when None."""
    start, t0 = clock.now_utc(), time.monotonic()
    data, why = hostkeys.read_file()

    def decide(host: Device, is_jump: bool) -> hostkeys.Known:
        k = hostkeys.known(data, host.ip, _SSH_PORT if is_jump or port is None else port, why)
        w = _where(host, via, is_jump, port)
        case, text = (("unknown", hostkeys.unknown(w, k)) if not k.keys else
                      ("two keys", hostkeys.two_keys(w, k)) if k.two else ("", ""))
        if case:
            _failed(d, command, start, time.monotonic() - t0, text)
            raise HostKeyError(text, host.name, host.ip, case)
        return k

    jk = decide(via, True) if via is not None else None
    if _no_key(d):
        text = hostkeys.no_key(d.name, d.ip, d.platform)
        _failed(d, command, start, time.monotonic() - t0, text)
        raise HostKeyError(text, d.name, d.ip, "no key")
    return jk, decide(d, False)


@contextmanager
def _known_file(d: Device, known: hostkeys.Known | None) -> Iterator[dict[str, object]]:
    """netmiko's public arguments of a strict session: a file of the known keys of the device, written
    for this opening only and removed as soon as it ends (DESIGN.md 90.45 9.2). Nothing without strict."""
    if known is None:
        yield {}
        return
    folder = tempfile.mkdtemp(prefix="bogo-keys-")
    try:
        f = Path(folder) / "known_hosts"
        f.write_text("".join(f"{_key_name(d)} {k.get_name()} {k.get_base64()}\n" for k, _ in known.keys),
                     encoding="ascii")
        yield {"ssh_strict": True, "alt_host_keys": True, "alt_key_file": str(f),
               "disabled_algorithms": known.disabled()}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _key_refused(e: Exception, host: Device, via: Device | None, is_jump: bool,
                 known: hostkeys.Known, port: int | None = None) -> HostKeyError | None:
    """The refusal of the key of `host` after the key exchange, told by the error received, never
    guessed (DESIGN.md 90.45 5.4). None for any other failure: it keeps today's error. port: the port of
    the device, _SSH_PORT when None."""
    import paramiko

    w = _where(host, via, is_jump, port)
    inner = e.__context__ if "NetmikoTimeoutException" in {c.__name__ for c in type(e).__mro__} else e
    if isinstance(inner, paramiko.BadHostKeyException):
        offered = inner.key
        case, text = (("revoked", hostkeys.revoked(w, known, offered)) if known.revoked_line(offered) else
                      ("changed", hostkeys.changed(w, known, offered)) if offered.get_name() in known.types() else
                      ("other type", hostkeys.other_type(w, known, offered)))
    elif (isinstance(inner, paramiko.IncompatiblePeer)
          and str(inner) == "Incompatible ssh peer (no acceptable host key)"):  # the text of paramiko 3.5.1
        case, text = "other type", hostkeys.other_type(w, known)
    else:
        return None
    return HostKeyError(text, host.name, host.ip, case)


def _failed(d: Device, command: str, start: datetime, seconds: float, error: str) -> None:
    """The failed row of an opening, handed to a change that opens this session (DESIGN.md 90.44 P1)."""
    row = RecordEntry(d.name, command, start, seconds, False, error)
    _RECORD.append(row)
    if _OPENING.rows is not None:
        _OPENING.rows.append(row)


# --- the run record --------------------------------------------------------------------------

class RecordEntry:
    __slots__ = ("device", "command", "start", "seconds", "ok", "error", "said")

    def __init__(self, device: str, command: str, start: datetime, seconds: float, ok: bool, error: str,
                 said: str = "") -> None:
        self.device = device
        self.command = command
        self.start = start  # UTC
        self.seconds = seconds
        self.ok = ok
        self.error = error
        self.said = said  # what the device answered to a line of a change it took (DESIGN.md 90.21)


_RECORD: list[RecordEntry] = []


class _Opening(threading.local):
    """The rows of the change whose session is being opened, in this thread (DESIGN.md 90.44 P1). The
    change sets it around `ssh(...)`, whose signature stays as programs know it; None otherwise."""

    rows: list[RecordEntry] | None = None


_OPENING = _Opening()


def record() -> list[RecordEntry]:
    return list(_RECORD)


def write_record(target: str) -> None:
    """Empty target: a table on standard error. Otherwise a CSV file with a header. The last column,
    `said`, is always in the file; the table shows it only when a line has something in it."""
    head = ["device", "command", "start_local", "start_utc", "seconds", "ok", "error", "said"]
    rows = [[e.device, e.command, e.start.astimezone().isoformat(timespec="seconds"),
             e.start.isoformat(timespec="seconds"), f"{e.seconds:.2f}", str(e.ok), e.error, e.said] for e in _RECORD]
    if target:
        with open(target, "w", encoding="utf-8", newline="") as f:
            csv.writer(f).writerows([head, *rows])
        return
    if not any(e.said for e in _RECORD):
        head, rows = head[:-1], [r[:-1] for r in rows]
    widths = [max(len(r[i]) for r in [head, *rows]) for i in range(len(head))]
    for r in [head, *rows]:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip(), file=sys.stderr)


# --- sessions --------------------------------------------------------------------------------

JUNOS_PROMPT = r"(?:^|\n)[\w.@:-]+[>#]\s*$"
# a Cisco prompt on a line of its own: a name, then the place in brackets in configuration mode.
# The device may print log messages after it (%NAME-DIGIT-NAME:), and the wait must still end there.
# The one definition of a row that may follow a prompt: empty (spaces only) or a whole log message, in
# any number and order (DESIGN.md 90.35 point 2). The package turns a lone \r at the end of a piece into
# \n, so a line end cut by a read leaves such an empty row
_AFTER_PROMPT = rf"[ \t\r]*|(?:{platforms.LOG_MESSAGE})[^\n]*"
_AFTER_PROMPT_ROW = re.compile(_AFTER_PROMPT)
_PROMPT_TAIL = rf"[ \t\r]*(?:\n(?:{_AFTER_PROMPT}))*$"
CISCO_PROMPT = r"(?:^|\n)[\w.@:/-]+(?:\([\w.:/-]*\))?[>#]" + _PROMPT_TAIL
_PROMPT_IN_FRONT = re.compile(r"[\w.@:/-]+(?:\([\w.:/-]*\))?[>#][ \t]*")


def in_configuration(prompt: str) -> bool:
    """The prompt is one of configuration mode: it has a bracketed mode part, `NAME(anything)#`, which
    the sub-modes have too (`R1(dhcp-config)#`). Outside is only a prompt with none: `NAME#`, `NAME>`,
    on an ASA `fw1/ctx#` (DESIGN.md 90.38). The top of configuration mode is a narrower test (90.28)."""
    return "(" in prompt  # a prompt has a bracket only around its mode part (_PROMPT_IN_FRONT)


_READ_WAIT = 10.0  # seconds: the package's own wait for a read, kept for the reads of a change (DESIGN.md 90.31)


def _after_echo(text: str, line: str, prompt: str, last: str, known: str) -> tuple[str, tuple[str, ...]]:
    """A read in the package's form: what follows the echo of the command, without the prompt that
    ended it and the log messages after that prompt. A prompt drawn again inside it (`known` alone on
    its row) and the log messages after it are no part of it either (DESIGN.md 90.33). What came
    before the echo is given apart, by the rule of _before (DESIGN.md 90.32 point 3)."""
    rows = text.replace("\r", "").split("\n")
    echo = next(i for i, x in enumerate(rows) if _is_echo(x.strip(), line.strip()))
    rest = "\n".join(rows[echo + 1:])
    m = re.search(prompt, rest)
    out: list[str] = []
    drawn = False  # the row before was the prompt drawn again, or a row that may follow it (90.35)
    for x in (rest[:m.start()] if m else rest).split("\n"):
        drawn = x.strip() == known or (drawn and bool(_AFTER_PROMPT_ROW.fullmatch(x)))
        if not drawn:
            out.append(x)
    return "\n".join(out), tuple(_before([x.strip() for x in rows[:echo]], line, last))


def _before(rows: list[str], line: str, last: str) -> list[str]:
    """Of the rows printed before the echo of a line, the text to keep: not an empty row, a log
    message, a prompt alone, the line sent before drawn again, or a piece of the line itself
    (DESIGN.md 90.30 point 3, 90.31 point 4). One rule, for the lines and the reads of a change."""
    return [x for x in rows if x and not platforms._LOG.match(x) and not _PROMPT_IN_FRONT.fullmatch(x)
            and not (last.strip() and _is_echo(x, last.strip())) and not _piece(x, line)]


def _piece(row: str, line: str) -> bool:
    """The row is a leading part of the line, with the prompt in front or not: the echo in pieces,
    cut by a log message (DESIGN.md 90.31). ponytail: one letter is enough; a text before the line
    that is itself the start of the line is taken for its echo."""
    m = _PROMPT_IN_FRONT.match(row)
    text = row[m.end():] if m else row
    return bool(text) and line.strip().startswith(text)


def _is_echo(row: str, line: str) -> bool:
    """The row is the line, or the line redrawn by a terminal narrower than it: the text after the
    last backspace and a leading `$` is the end of the line, 10 characters at least or all of it.
    A row with other words in front of the line is an answer."""
    m = _PROMPT_IN_FRONT.match(row)
    text = row[m.end():] if m and row[m.end():] else row
    if line in (row, text):
        return True
    tail = text.rsplit("\b", 1)[-1]
    if tail == text and not tail.startswith("$"):
        return False  # not redrawn
    tail = tail.removeprefix("$").strip()
    return line.endswith(tail) and (len(tail) >= 10 or tail == line)


def _has_echo(text: str, line: str) -> bool:
    """The echo of the line has come. What stands before it was printed before the line arrived:
    the caller sets it apart (DESIGN.md 90.27, 90.30)."""
    if not line.strip():
        return True  # ponytail: an empty line has no echo to wait for; its answer is read as before
    return any(_is_echo(row.strip(), line.strip()) for row in text.replace("\r", "").split("\n"))


class _Said:
    """Where, in the text read for a line, the last text that keeps the wait open ends (DESIGN.md 90.34
    point 1): not an empty row, a log message, a prompt alone, or the line drawn again after its echo.
    Judged on the whole text: a row with no line feed after it yet is text, but a prompt alone, so a
    piece of a log message counts until the rest makes it whole. The rows before `fixed` have their
    line feed and are judged once. The quiet counts from the later of that text and the first prompt
    alone after the echo (DESIGN.md 90.37 point 1): `prompt`, where that prompt ends, 0 before it."""

    def __init__(self, line: str) -> None:
        self.line, self.fixed, self.end, self.echoed, self.prompt = line.strip(), 0, 0, False, 0

    def until(self, text: str) -> int:
        rows = text[self.fixed:].split("\n")
        pos = self.fixed
        for row in rows[:-1]:
            x = row.strip()
            echo = bool(self.line) and _is_echo(x, self.line)
            alone = bool(_PROMPT_IN_FRONT.fullmatch(x))
            if x and not platforms._LOG.match(x) and not alone and not (echo and self.echoed):
                self.end = pos + len(row)
            if alone and self.echoed and not self.prompt:
                self.prompt = pos + len(row)
            self.echoed = self.echoed or echo
            pos += len(row) + 1
        self.fixed, x = pos, rows[-1].strip()
        if x and not _PROMPT_IN_FRONT.fullmatch(x) and not (self.echoed and _is_echo(x, self.line)):
            return pos + len(rows[-1])
        if self.echoed and not self.prompt and _PROMPT_IN_FRONT.fullmatch(x):  # the last row, no line feed yet
            return max(self.end, pos + len(rows[-1]))
        return max(self.end, self.prompt)


# the late echo of the cancel key, with a prompt in front or not (DESIGN.md 90.34)
_CANCEL = re.compile(r"(?:[\w.@:/-]+(?:\([\w.:/-]*\))?[>#][ \t]*)?\^C")


def _no_cancel(text: str, line: str) -> str:
    """The text, without the rows before the echo of the line that are only the cancel key's echo."""
    rows = text.split("\n")
    echo = next((i for i, x in enumerate(rows) if _is_echo(x.strip(), line.strip())), 0)
    return "\n".join(x for i, x in enumerate(rows) if i >= echo or not _CANCEL.fullmatch(x.strip()))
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
        self._ip = device.ip  # the address it was opened on: the program can set device.ip later (DESIGN.md 91.22)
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
        return self.run(_shown(command))

    def run(self, command: str) -> Output:
        """Send one read-only command and return its output. Each command goes in the run record.

        Accepted first words: show, ping, traceroute, dir, more (on Junos: show, ping, traceroute,
        file list, file show). Anything else, a line break or a pipe that writes a file raises
        PermissionError. On Junos a ping with no count gets count 5."""
        return self._read(command)

    def _read(self, command: str, warn: bool = True, change: bool = False, backup: bool = False,
              rows: list[RecordEntry] | None = None) -> Output:
        """run(). warn=False: the caller says a refusal in its own words (neighbors, DESIGN.md 81.2).
        change=True: a read of the verify part of a change (DESIGN.md 90.31). backup=True: the backup
        read of a change. A read of a change cut by a stop keeps its row; any other read does not
        (DESIGN.md 90.44 A3). rows: the change's own list, which gets every row this read makes, at the
        moment it is made (90.44 P1)."""
        c = command.strip()
        start, t0 = clock.now_utc(), time.monotonic()
        self._t.handed = False  # a refusal of the check below hands nothing over (DESIGN.md 90.40)

        def keep(row: RecordEntry) -> None:
            _RECORD.append(row)
            if rows is not None:
                rows.append(row)

        try:
            _check(command, self.device.platform)
            if self.device.platform == "junos":
                c = _junos_command(c)
            text = self._t.send(c, change=True) if change else self._t.send(c)
        except Exception as e:
            # a read of a change the session never wrote: not sent (DESIGN.md 90.33 point b, 90.37 point 8)
            why = f"not sent: {e}" if change and not self._t.handed else str(e)
            keep(RecordEntry(self.device.name, c, start, time.monotonic() - t0, False, why))
            raise
        except BaseException as e:
            if change or backup:
                stop = type(e).__name__
                keep(RecordEntry(self.device.name, c, start, time.monotonic() - t0, False,
                                 stop if self._t.handed else f"not sent: {stop}"))
            raise
        refused = _refusal(text, self.device.platform)
        # a read of a change: what was printed before its echo is said, never a stop (DESIGN.md 90.32 point 3)
        before = self._t.before if change else ()
        keep(RecordEntry(self.device.name, c, start, time.monotonic() - t0, not refused, refused,
                         " / ".join(f"[before the line: {x}]" for x in before)))
        if before:
            print(f"warning: {self.device.name} printed before '{c}': {' / '.join(before)}", file=sys.stderr)
        if refused and warn:  # DESIGN.md 81.2: the value stays as it was, so a program that ran keeps running
            print(f"warning: {self.device.name} refused '{c}': {refused}", file=sys.stderr)
        return Output(text, c, self.device)


def _shown(command: str) -> str:
    """The command with "show " put in front when it does not start with it."""
    c = command.lstrip()  # the right end is left for run() to check for line breaks
    return c if c.lower().startswith("show ") else f"show {c}"


def _refusal(text: str, platform: str) -> str:
    """The device's words when it refused a read, else "". Only the start of the answer counts: an
    optional line of carets, then the mark. The same words deeper in an answer, a log line for one,
    are data (DESIGN.md 81.2)."""
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    if lines and set(lines[0]) == {"^"}:
        lines = lines[1:]
    mark = _JUNOS_REFUSED if platform == "junos" else _READ_REFUSED
    return " ".join(lines[:3]) if lines and mark.match(lines[0]) else ""


def ssh(d: Device, via: Device | None = None, strict: bool = False) -> Session:
    """A read-only session, through the jump host `via` when one is given.
    strict=True: the host key of the device, and of the jump host, must be known in the user's
    OpenSSH file .ssh/known_hosts of the home. Else HostKeyError, before any login is sent.
    In a project with strict_host_keys = true in bogo.toml, every session is strict.
    With BOGO_REPLAY set, saved outputs are read and nothing connects."""
    if not isinstance(strict, bool):
        raise TypeError(f"ssh: strict takes True or False, not {type(strict).__name__}.")
    strict = strict or os.environ.get("BOGO_STRICT_HOST_KEYS") == "1"  # the rule of the project (DESIGN.md 90.45 6.5)
    _device_type(d.platform)
    replay = os.environ.get("BOGO_REPLAY")
    if replay:
        return Session(d, _Replay(Path(replay), d))
    save = os.environ.get("BOGO_SAVE_REPLAY")
    return Session(d, _Live(d, Path(save) if save else None, via, strict=strict))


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


# --- a routing table read whole or not at all (DESIGN.md 90.61) ----------------------------------

_TEXTFSM_PINNED = "2.1.1"  # the textfsm Bogolang carries (tools/versions.txt), named by M11
_TAIL = (" A table read without it could lack routes, so no table is given. This version of Bogolang does not read "
         "this form of line. The whole answer is the .text of s.show(\"{}\") on a session from ssh(d).")
_FAILS = {"M1": "a line the known layout cannot read", "M2": "a route line the known layout reads only in part",
          "M3": "a network line that no route line follows", "M4": "a via line under no network",
          "M5": "a route that has no mask and no 'is subnetted' line above it",
          "M7": "a route whose network Bogolang cannot read as a subnet"}
_TABLE_NAME = re.compile(r"^\s*Routing\s+Table:\s*(\S+)\s*$")  # K3: the pattern of snapshot._PROOF on ios and iosxe
_LEGEND = re.compile(r"^\s{2,}\S{1,3}\s+-\s+\S")  # K4
_NOT_FOUND = re.compile(r"^\s*Route not found\s*$")  # the nxos row of an empty table (P3, R6)
# K9, the answer of a device with no IP routing: its four kinds of line, and which may follow which
_K9 = (re.compile(r"Default\s+gateway\s+is\s+(\S+|not\s+set)"),  # Q14 (a)
       re.compile(r"Host\s+Gateway\s+Last\s+Use\s+Total\s+Uses\s+Interface"),
       re.compile(r"ICMP\s+redirect\s+cache\s+is\s+empty"), re.compile(r"\S+\s+\S+\s+\S+\s+\d+\s+\S+"))
_K9_NEXT = {0: (0,), 1: (1, 2, 3), 2: (2, 3), 3: (3,)}  # step -> the kinds it takes; kind k leads to step _K9_STEP[k]
_K9_STEP = (1, 2, 4, 3)
_Seen = list[tuple[list[tuple[object, re.Match[str]]], list[int]]]  # per line: its hits, its rows before and after
# Q13: the interface-only line, a route line of Bogolang's own beside the layout; each ${NAME} is the layout's own Value
_IONLY = r"^${PROTOCOL}(\s|${FLAG})${TYPE}\s+${NETWORK}\s\[${DISTANCE}\/${METRIC}\],\s${NEXTHOP_IF}\s*$$"
_IONLY_GROUPS = ("PROTOCOL", "FLAG", "TYPE", "NETWORK", "DISTANCE", "METRIC", "NEXTHOP_IF")


def _cut(text: str, size: int) -> str:
    return text if len(text) <= size else text[:size] + "..."


def _m9(d: Device, c: str, n: int, line: str) -> None:
    """M9 of 90.61 2.5: a log message taken out of an answer, line n."""
    print(f"warning: {d.name} printed a log message inside its answer to '{c}', line {n}; it is not part of "
          f"the table: '{_cut(line.rstrip(), 120)}'", file=sys.stderr)


def _kind(rule: object, m: re.Match[str]) -> str:
    """What a rule hit does (P3): told by its record operation and the names it captures, never by its number."""
    names, row = m.re.groupindex, getattr(rule, "record_op", "") == "Record"
    if "NETWORK" in names:
        return "route" if row else "network"
    if row:
        return "via"
    return "header" if "PREFIX_LENGTH" in names or "NETMASK" in names else ""


def _tfail(out: Output, sentence: str, snap: bool, kind: type[Exception] = ValueError) -> Exception:
    """The error of a table not read whole, with the suffixes of DESIGN.md 90.61 2.5 (91.2 G6)."""
    replay = os.environ.get("BOGO_REPLAY")
    if replay:
        sentence += (f" Under --replay this answer is the saved file "
                     f"{Path(replay) / out.device.name / (_slug(out.command) + '.txt')}.")
    return kind(sentence + (" snapshot() returned nothing." if snap else ""))


class _Read:
    """What the traced reader saw of one answer (DESIGN.md 90.61 P1 to P6, 91.2 D3).

    lines: the answer as received; kept, numbers: the lines handed to the layout and their numbers in the
    answer; seen: per kept line its hits and its rows before and after; vals: per kept line the values after
    it; rows: the layout's rows; header: their column names; stop: the kept line where an Error rule of the
    layout stopped the read, else -1; values: the layout's Value objects."""

    def __init__(self, lines: list[str], kept: list[str], numbers: list[int], seen: _Seen,
                 vals: list[dict[str, object]], rows: list[Row], header: list[str], stop: int,
                 values: list[Any]) -> None:
        self.lines, self.kept, self.numbers, self.seen, self.vals = lines, kept, numbers, seen, vals
        self.rows, self.header, self.stop, self.values = rows, header, stop, values


_WHAT = {"routes": ("a routing table", "table"), "interfaces": ("a list of interfaces", "list")}  # M12


def _traced(out: Output, snap: bool, what: str = "routes", aside: frozenset[int] = frozenset()) -> _Read:
    """Read an answer with its layout, line by line, and keep what each line did (90.61 P1 to P5). Log
    lines are taken out first with a warning each (M9); the lines numbered in aside are taken out with no
    word (the NX-OS unnumbered lines, 91.2 1a-2). M10 is the caller's: stop says where."""
    d, c = out.device, out.command
    platform = _device_type(d.platform)
    try:
        import ntc_templates.parse  # type: ignore[import-untyped]  # no type hints shipped
        import textfsm  # ntc_templates is built on it
        from textfsm import clitable
    except ImportError:
        raise _missing("ntc_templates") from None

    def fail(sentence: str, kind: type[Exception] = ValueError) -> Exception:
        return _tfail(out, sentence, snap, kind)

    # P2: the folder and the file that parse_output reads
    folder = os.environ.get("NTC_TEMPLATES_DIR")
    if folder is None:
        folder = os.path.join(os.path.dirname(ntc_templates.parse.__file__), "templates")
        if not os.path.isdir(folder):
            folder = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(folder))), "templates")
    index = clitable.CliTable("index", folder).index
    at = index.GetRowMatch({"Command": c, "Platform": platform})
    if not at:
        raise ValueError(f"There is no known layout for '{c}' on platform {d.platform}. .text and .lines hold the "
                         "raw output.")
    names = index.index[at]["Template"].split(":")
    if len(names) != 1:
        one, given = _WHAT[what]
        raise fail(f"{d.name}: the layouts folder {folder} names {len(names)} layouts for '{c}' on platform "
                   f"{d.platform}. Bogolang reads {one} with one layout only, so no {given} is given.",
                   RuntimeError)

    class Traced(textfsm.TextFSM):  # type: ignore[misc]  # P1: a subclass, never textfsm.TextFSM itself
        def __init__(self, template: object) -> None:
            super().__init__(template)
            self.seen: _Seen = []
            self.vals: list[dict[str, object]] = []  # per line: the values after it (the fill-down, Q13)
            self.tried = 0  # SEEN (Q14 b): the lines handed to the layout for which a rule was seen tried
            self._at = -1

        def _CheckLine(self, line: str) -> None:
            rows = [len(getattr(self, "_result", ())), -1]
            self.seen.append(([], rows))
            super()._CheckLine(line)
            rows[1] = len(getattr(self, "_result", ()))
            self.vals.append({v.name: v.value for v in self.values})

        def _CheckRule(self, rule: object, line: str) -> re.Match[str] | None:
            if self.seen and self._at != len(self.seen):
                self._at, self.tried = len(self.seen), self.tried + 1
            m: re.Match[str] | None = super()._CheckRule(rule, line)
            if m and self.seen:
                self.seen[-1][0].append((rule, m))
            return m

    lines = out.text.splitlines()
    numbers: list[int] = []  # P4: the log lines out first; the line numbers stay those of the answer
    for n, x in enumerate(lines, 1):
        if n in aside:
            continue
        if re.match(platforms.LOG_MESSAGE, x):
            _m9(d, c, n, x)
        else:
            numbers.append(n)
    kept = [lines[n - 1] for n in numbers]
    def m11(seen: int) -> Exception:
        return fail(f"{d.name}: the reader of tables did not see every line of the answer to '{c}' "
                    f"({seen} of {len(kept)} lines), so no table is given. The textfsm in use, version "
                    f"{getattr(textfsm, '__version__', 'unknown')}, does not work as this version of Bogolang "
                    f"expects; Bogolang carries textfsm {_TEXTFSM_PINNED}. A project that installs its own "
                    "textfsm or ntc-templates can cause this: remove it from bogo.toml and run bogo sync.",
                    RuntimeError)

    # Q14 (b): the guard BEFORE reading, on the parts of textfsm the reader relies on that textfsm does not document
    if not all(callable(getattr(textfsm.TextFSM, k, None)) for k in ("_CheckLine", "_CheckRule")):
        raise m11(0)
    with open(os.path.join(folder, names[0])) as f:
        fsm = Traced(f)
    states = getattr(fsm, "states", None)
    if not (isinstance(getattr(fsm, "_result", None), list) and isinstance(states, dict)
            and all(hasattr(r, k) for s in states.values() for r in s for k in ("record_op", "new_state", "line_op"))
            and all(hasattr(v, "name") and isinstance(getattr(v, "regex", None), str)
                    for v in getattr(fsm, "values", [None]))):
        raise m11(0)
    stop = -1  # the line where an Error rule of the layout stopped the read
    try:
        result = fsm.ParseText("".join(x + "\n" for x in kept))
    except textfsm.TextFSMError:
        stop, result = len(fsm.seen) - 1, getattr(fsm, "_result", [])
    else:  # P5: every line seen, and every row made by a rule that matched
        if fsm.tried != len(kept) or len(fsm.seen) != len(kept) or any(r[1] > r[0] and not h for h, r in fsm.seen):
            raise m11(fsm.tried)
    header = [h.lower() for h in fsm.header]
    return _Read(lines, kept, numbers, fsm.seen, fsm.vals, [Row(dict(zip(header, r))) for r in result], header, stop,
                 list(fsm.values))


def _m10(out: Output, r: _Read, snap: bool) -> Exception:
    """M10 of 90.61: the line where the layout's own Error rule stopped the read."""
    return _tfail(out, f"The known layout for '{out.command}' on platform {out.device.platform} cannot read this "
                       f"answer, line {r.numbers[r.stop]}: '{_cut(r.kept[r.stop].rstrip(), 120)}'. .text and .lines "
                       "hold the raw output.", snap)


def _route_rows(out: Output, snap: bool = False) -> list[Row]:
    """The rows of a routing table for routes() and snapshot() on ios, iosxe, nxos and asa, read whole or not at all
    (DESIGN.md 90.61). The rows are those of .table(); ValueError names the first line that is not read."""
    d, c = out.device, out.command
    from bogolang.routes import _route  # routes.py imports this module

    def fail(sentence: str, kind: type[Exception] = ValueError) -> Exception:
        return _tfail(out, sentence, snap, kind)

    t = _traced(out, snap)
    lines, kept, numbers, stop, rows, header = t.lines, t.kept, t.numbers, t.stop, t.rows, t.header
    fails: dict[int, tuple[str, str]] = {}  # line number -> (message, the end not read); C1 to C5 before C7
    try:  # Q13: the patterns of the layout's own Value lines, named as textfsm names them; else no such line
        own = {v.name: re.sub(r"^\(", f"(?P<{v.name}>", v.regex, count=1) for v in t.values}
        ionly: re.Pattern[str] | None = re.compile(string.Template(_IONLY).substitute(own))
    except (KeyError, ValueError, re.error):
        ionly = None
    extra: list[tuple[int, int, dict[str, str | None]]] = []  # Q13: (line, row position, groups)
    said = (_whole(out, kept, numbers, t.seen, fails, ionly, extra)
            if stop < 0 and d.platform in ("ios", "iosxe") else None)
    if d.platform in ("nxos", "asa"):  # C3 there too (DESIGN.md 91.2 1g-3, 91.8 G8); C2, C4, C5 still do not hold
        _alone(kept, numbers, t.seen, stop, fails, rows)
    for j, (_, (start, end)) in enumerate(t.seen[:stop] if stop >= 0 else t.seen):
        if j == len(t.seen) - 1 and stop < 0:
            end = len(rows)  # a row made at the end of the answer counts on its last line
        for r in rows[start:end]:  # C7: the line whose rule made the row (Q5)
            if _route(r) is None and not (d.platform == "nxos" and _NOT_FOUND.match(kept[j])):
                fails.setdefault(numbers[j], ("M7", ""))
    for j, at, g in reversed(extra):  # Q13 point 2: the row of an interface-only line, in the order of the lines
        row = dict.fromkeys(header, "")
        row.update({k.lower(): g.get(k) or "" for k in _IONLY_GROUPS if k.lower() in row})
        for k in ("VRF", "PREFIX_LENGTH"):  # the fill-down at that line; C5 makes it the header's
            if k.lower() in row:
                row[k.lower()] = str(t.vals[j].get(k) or "")
        rows.insert(at, Row(row))
        if _route(rows[at]) is None:  # C7
            fails.setdefault(numbers[j], ("M7", ""))
    if said is not None and not fails:  # C6, only when no line fails C1 to C5 or C7 (Q1)
        raise fail(f"{d.name} did not answer '{c}' with a whole routing table: it holds no line 'Gateway of last "
                   "resort', and it is not the answer of a device with no IP routing. "
                   + (f"It said: '{said}'." if said else "It said nothing.")
                   + " A table read from it could lack routes, so no table is given. Read it again.")
    if stop >= 0 and (not fails or min(fails) > numbers[stop]):
        raise _m10(out, t, snap)
    if fails:
        n = min(fails)
        kind, rest = fails[n]
        more = f", and {len(fails) - 1} more" if len(fails) > 1 else ""
        tail = f" Its end '{_cut(rest, 60)}' is not read." if kind == "M2" else ""
        raise fail(f"{d.name} answered '{c}' with {_FAILS[kind]}, line {n}: '{_cut(lines[n - 1].rstrip(), 120)}'"
                   f"{more}.{tail}" + _TAIL.format(c))
    return rows


# --- the IPv6 routing table of ios and iosxe: read whole, or "not read" with a reason (DESIGN.md 91.2 step 1b) -----

# Every V pattern is ASCII (91.7 ruling B10): \d is 0 to 9 and \s no no-break space, so int() reads ASCII digits only
_V6_HEAD = re.compile(r"^IPv6 Routing Table - (\S+) - (\d+) entries\s*$", re.ASCII)  # V3
# V5 as amended by 91.4 T1: the tag is read and not kept
_V6_ROUTE = re.compile(r"^(?P<code>[A-Za-z]{1,3}[0-9]?)\s+(?P<net>[0-9A-Fa-f:]+/\d{1,3})\s+\[(?P<d>\d+)/(?P<m>\d+)\]"
                       r"(?:, tag (?P<tag>\d+))?\s*$", re.ASCII)
_V6_VIA = re.compile(r"^\s+via\s+(.*?)\s*$", re.ASCII)  # V6
_V6_GONE = re.compile(r"% IPv6 routing table (\S+) does not exist", re.ASCII)  # V15
_V6_LOG = re.compile(platforms.LOG_MESSAGE, re.ASCII)  # V7
_V6_LEGEND = re.compile(r"^\s{2,}\S{1,3}\s+-\s+\S", re.ASCII)  # V4, the legend line of _LEGEND
_V6_BEFORE = re.compile(r"^(?:Load\s+for\s|Time\s+source\s+is)", re.ASCII)  # V2, the lines of _IF_BEFORE
_V6_NOT_HOP = tuple(Net(n) for n in ("::/96", "::ffff:0:0/96", "ff00::/8"))  # IPv4-compatible (with :: and ::1), mapped, multicast
_V6_WORDS = {"U1": "a line Bogolang does not read in an IPv6 routing table", "U2": "an IPv6 route that no via line follows",
             "U3": "a via line under no IPv6 route"}


def _v6_hop(text: str, alone: bool = False) -> bool:
    """ADDR of V6 (D47); alone: V6a, where no interface follows, so not link-local either."""
    if re.fullmatch(r"[0-9A-Fa-f:]+", text) is None:  # so no %, no dot, no space
        return False
    try:
        a = IP(text)
    except ValueError:
        return False
    return a.version == 6 and not any(a in n for n in _V6_NOT_HOP) and not (alone and a in Net("fe80::/10"))


def _v6_if(text: str) -> bool:
    """IF of V6 (D47): ASCII, starts with a letter, holds a digit, no space, comma or %, not hex digits only, and not
    an IPv6 address (91.7 ruling B9: FF02::1 and FE80::1%Vlan1 are not interfaces; a colon alone is, Serial0/0/0:0)."""
    try:
        ipaddress.IPv6Address(text)
        return False
    except ValueError:
        pass
    return (text.isascii() and re.fullmatch(r"[A-Za-z][^\s,%]*", text) is not None
            and re.search(r"[0-9]", text) is not None and re.fullmatch(r"[0-9A-Fa-f]+", text) is None)


def _v6_via(text: str) -> tuple[str, str, str] | None:
    """V6a to V6d: (next hop, interface, nexthop_type), or None for any other via text. The comma is followed by
    exactly one space and has none before it (91.7 ruling B8)."""
    a, comma, b = text.partition(", ")
    if not comma:
        return (text, "", "") if _v6_hop(text, alone=True) else None
    if _v6_hop(a) and _v6_if(b):
        return a, b, ""
    if _v6_if(a) and b in ("directly connected", "receive"):
        return "", a, "receive" if b == "receive" else ""
    return None


def _ipv6_rows(out: Output, vrf: str = "") -> tuple[list[Row], str]:
    """The rows of `show ipv6 route` (vrf empty) or `show ipv6 route vrf X` on ios and iosxe, and "", or no row and the
    reason the answer was not read (U1 to U7). Never raises for a form (DESIGN.md 91.2 step 1b, 91.4 T1). A vrf is
    given only after the IPv4 table proved it (V15)."""
    from bogolang.snapshot import _first  # snapshot.py imports this module
    d, c, name = out.device, out.command, vrf or "default"
    lines = _one_end(out.text).splitlines()  # 91.5 R7, R8; 91.7 ruling B3: the same N live and under --replay
    logs = {n for n, x in enumerate(lines, 1) if _V6_LOG.match(x)}  # V7: out first, M9 each
    for n in sorted(logs):
        _m9(d, c, n, lines[n - 1])
    # V8 on the answer with its log lines out (91.7 ruling B7)
    refused = _refusal("\n".join(x for n, x in enumerate(lines, 1) if n not in logs), d.platform)
    if refused:  # V8
        return [], f"the device refused '{c}': {refused}".rstrip(".")
    replay = os.environ.get("BOGO_REPLAY")
    tail = f"; under --replay this answer is the saved file {Path(replay) / d.name / (_slug(c) + '.txt')}" if replay else ""
    if not any(_V6_HEAD.match(x) for x in lines):
        said = [x.strip() for n, x in enumerate(lines, 1) if x.strip() and n not in logs]
        if vrf and len(said) == 1 and (m := _V6_GONE.fullmatch(said[0])):  # V15: the vrf has no IPv6 table
            return [], "" if m[1] == vrf else f"the answer to '{c}' names the vrf '{m[1]}', not '{vrf}'{tail}"
        first = _first("\n".join(x for n, x in enumerate(lines, 1) if n not in logs))  # U4
        return [], (f"the answer to '{c}' holds no line 'IPv6 Routing Table - {name} - N entries'; it said: '{first}'"
                    if first else f"the answer to '{c}' was empty") + tail
    head: re.Match[str] | None = None
    count, last, at = 0, "", 0  # routes read; the kind of the last line that counts; the line of the last route
    route: re.Match[str] | None = None
    rows: list[Row] = []
    fails: list[tuple[int, str]] = []  # (line, U1, U2, U3 or U7)

    def unread(n: int, bad_route: bool = False) -> None:
        """U1 on line n, and never U2 on a route above it: a via line after it still belongs to that route (91.7,
        ruling B1, as the rule script of 91.2 section 5). A route line that is not read leaves no route for the via
        lines under it (U3)."""
        nonlocal last
        fails.append((n, "U1"))
        if bad_route:
            last = "bad"

    for n, x in enumerate(lines, 1):
        if n in logs or not x.strip(" \t"):  # V7, V1: blank is ASCII; a line of no-break spaces is U1 (91.7 ruling B15)
            continue
        if head is None and _V6_BEFORE.match(x):  # V2
            continue
        if m := _V6_HEAD.match(x):
            if head is not None or count:  # V14, and V3: once, before any route
                unread(n)
            else:
                head = m
                if m[1] != name:
                    fails.append((n, "U7"))
            continue
        if head is not None and not count and not last and (x.startswith("Codes:") or _V6_LEGEND.match(x)):  # V4
            continue
        if head is not None and (m := _V6_ROUTE.match(x)):  # V5
            try:
                net = Net(m["net"])
            except ValueError:
                net = None
            if net is None or net.version != 6 or m["net"].split("/")[1] != str(int(m["net"].split("/")[1])):
                unread(n, bad_route=True)  # B5; a prefix length with a leading zero, /064, is never read (91.7 B15)
                continue
            if last == "route":  # V11
                fails.append((at, "U2"))
            count, last, at, route = count + 1, "route", n, m
            continue
        if head is not None and (m := _V6_VIA.match(x)):  # V6
            if last not in ("route", "via") or route is None:  # V12
                fails.append((n, "U3"))
                continue
            last, via = "via", _v6_via(m[1])
            if via is None:
                fails.append((n, "U1"))
                continue
            hop, interface, kind = via
            network, plen = route["net"].split("/")
            rows.append(Row({"vrf": vrf, "protocol": route["code"], "type": "", "network": network,
                             "prefix_length": plen, "distance": route["d"], "metric": route["m"], "nexthop_ip": hop,
                             "nexthop_if": interface, "nexthop_vrf": "", "uptime": "", "nexthop_type": kind}))
            continue
        unread(n)  # V9
    if last == "route":
        fails.append((at, "U2"))
    if fails:  # the first failing line in answer order speaks (D46)
        n, kind = min(fails)
        if kind == "U7":
            assert head is not None
            return [], (f"line {n} of the answer to '{c}' is the IPv6 table of '{head[1]}', not of '{name}' (a vrf name "
                        f"is case-sensitive){tail}")
        more = f", and {len(fails) - 1} more" if len(fails) > 1 else ""
        return [], f"line {n} of the answer to '{c}' is {_V6_WORDS[kind]}: '{_cut(lines[n - 1].rstrip(), 120)}'{more}{tail}"
    assert head is not None
    if int(head[2]) != count:  # V13
        return [], f"the answer to '{c}' counts {head[2]} entries in its first line, and Bogolang read {count} routes{tail}"
    return rows, ""


# --- a list of interfaces read whole or not at all (DESIGN.md 91.2, step 1a) -----------------------------

_IF_TAIL = (" A list read without it could lack interfaces, so no list is given. The whole answer is the .text of "
            "s.show(\"{}\") on a session from ssh(d).")
_IF_FAILS = {"M20": "a line Bogolang cannot read in its list of interfaces",
             "M21": "an interface the known layout leaves out"}
_IOS_IF_HEAD = r"^Interface\s+IP-Address\s+OK\?\s+Method\s+Status\s+Protocol\s*$"
# the header line of each list (1a-1, 1a-3); on nxos, asa and aireos the line the layout itself reads as its header
_IF_HEAD = {"ios": re.compile(_IOS_IF_HEAD), "iosxe": re.compile(_IOS_IF_HEAD), "asa": re.compile(_IOS_IF_HEAD),
            "nxos": re.compile(r"^Interface\s+IP\s+Address\s+Interface\s+Status"),
            "aireos": re.compile(r"^Interface\s+Name\s+Port\s+Vlan\s+Id\s+IP\s+Address\s+Type\s+Ap\s+Mgr\s+Guest")}
_IF_BEFORE = re.compile(r"^(?:Load\s+for\s|Time\s+source\s+is)")  # 1a-1: known before the first row only
# 1a-2 [owner]: the NX-OS unnumbered interface, in the two-line form of the public sample, and nothing else
_UNNUMBERED = re.compile(r"^(?P<name>\S+)\s+unnumbered\s+(?P<proto>protocol-(?:up|down))/(?P<link>link-(?:up|down))/"
                         r"(?P<admin>admin-(?:up|down))\s*$")
_LENDER = re.compile(r"^\s+\((?P<lender>[^()\s]+)\)\s*$")
_BRACKET = re.compile(r"^\s+\(")  # a bracket line: the layout passes over such a line in silence


def _one_end(text: str) -> str:
    """The line ends a live session gives: the session package's normalize_linefeeds, word for word (netmiko 4.8.0),
    so a doubled carriage return is never a blank line (DESIGN.md 91.5 R7, R8)."""
    return re.sub("\r", "\n", re.sub("(\r\r\r\n|\r\r\n|\r\n|\n\r)", "\n", text))


def _interface_rows(out: Output, snap: bool = False) -> list[Row]:
    """The rows of the list of interfaces of snapshot() on ios, iosxe, nxos, asa and aireos, read whole or not at
    all (DESIGN.md 91.2, 1a-1 to 1a-3). The rows are those of .table(), and on nxos the unnumbered interfaces."""
    out = Output(_one_end(out.text), out.command, out.device)  # 91.5 R7
    d, c, p = out.device, out.command, out.device.platform
    lines = out.text.splitlines()
    fails: dict[int, str] = {}  # line number -> M20 or M21
    aside: set[int] = set()  # nxos: the unnumbered lines, read here and never by the layout
    pairs: dict[int, dict[str, str]] = {}  # the line number of an unnumbered row -> its values
    if p == "nxos":
        for n, x in enumerate(lines, 1):
            if n in aside or re.match(platforms.LOG_MESSAGE, x):
                continue
            if x.split()[1:2] == ["unnumbered"]:
                aside.add(n)
                m, lm = _UNNUMBERED.match(x), _LENDER.match(lines[n]) if n < len(lines) else None
                if m and lm:
                    aside.add(n + 1)
                    pairs[n] = {"interface": m["name"], "ip_address": "", "status": m["admin"], "link": m["link"],
                                "proto": m["proto"], "unnumbered": lm["lender"]}
                else:
                    fails[n] = "M21"
            elif _BRACKET.match(x):  # not the line under an unnumbered line of the known form
                aside.add(n)
                fails[n] = "M21"
    t = _traced(out, snap, "interfaces", frozenset(aside))
    rows, header = t.rows, t.header
    if p in ("ios", "iosxe") and t.stop < 0:  # 1a-1: every line known
        first = False
        for j, x in enumerate(t.kept):
            hits, (start, end) = t.seen[j]
            if not x.strip() or _IF_HEAD[p].match(x) or (not first and _IF_BEFORE.match(x)):
                continue
            if j == len(t.seen) - 1:
                end = len(rows)  # a row made at the end of the answer counts on its last line
            if end > start:
                first = True
                if hits and hits[-1][1].end() == len(x.rstrip()):  # a row, matched to its end
                    continue
            fails.setdefault(t.numbers[j], "M20")
    if pairs:  # 1a-2: each unnumbered row put back in answer order, the vrf of the block above it
        rows = [Row({**{k: r[k] for k in r.columns}, "unnumbered": ""}) for r in rows]
        for n in sorted(pairs, reverse=True):
            j = max((j for j, k in enumerate(t.numbers) if k < n), default=-1)
            row = dict.fromkeys([*header, "unnumbered"], "")
            row.update(pairs[n])
            if "vrf" in row:
                row["vrf"] = str(t.vals[j].get("VRF") or "") if 0 <= j < len(t.vals) else ""
            rows.insert(t.seen[j][1][1] if 0 <= j < len(t.seen) else 0, Row(row))
    if t.stop >= 0 and (not fails or min(fails) > t.numbers[t.stop]):
        raise _m10(out, t, snap)
    if fails:
        n = min(fails)
        more = f", and {len(fails) - 1} more" if len(fails) > 1 else ""
        raise _tfail(out, f"{d.name} answered '{c}' with {_IF_FAILS[fails[n]]}, line {n}: "
                          f"'{_cut(lines[n - 1].rstrip(), 120)}'{more}." + _IF_TAIL.format(c), snap)
    head = _IF_HEAD.get(p)
    if not rows and not (head and any(head.match(x) for x in t.kept)):  # 1a-3
        from bogolang.snapshot import _first  # snapshot.py imports this module
        said = _first("\n".join(t.kept))  # the log lines taken out first (91.4 T6.19, T6.21)
        raise _tfail(out, f"{d.name} did not answer '{c}' with a list of interfaces. "
                          + (f"It said: '{said}'." if said else "It said nothing.")
                          + " A list read from it could lack interfaces, so no list is given. Read it again.", snap)
    count = str(t.vals[-1].get("INT_COUNT") or "") if t.vals else ""  # aireos: the count the answer gives (91.5 R3)
    if count and int(count) != len(rows):
        raise _tfail(out, f"{d.name} answered '{c}' with a list that said {int(count)} interfaces, and the known "
                          f"layout read {len(rows)} of them." + _IF_TAIL.replace("without", "from").format(c), snap)
    return rows


# --- the list of IPv6 interfaces of ios and iosxe: read whole, or "not read" with a reason (DESIGN.md 91.10 1d-b) --

# V19 with V19a and V19b: the four state pairs seen in a saved answer of the repository, nothing else (P1, P11, D77)
_V6_IF = re.compile(r"^(?P<name>\S+)\s+\[(?P<state>up/up|up/down|down/down|administratively down/down)\]\s*$",
                    re.ASCII)
_V6_NONE = re.compile(r"^    unassigned\s*$", re.ASCII)  # V20
_V6_ADDR = re.compile(r"^    (?P<addr>[0-9A-Fa-f:]+)\s*$", re.ASCII)  # V21, read by IP() as version 6


def _interface_id(name: str) -> Intf | str:
    """D44, D56: the key of "the same interface", computed once per name (2026-12-14 ruling R2): the Intf when Intf
    reads the name, else the exact text. An Intf never equals a text, and the same text is read the same way."""
    try:
        return Intf(name)
    except ValueError:
        return name


def _ipv6_interface_rows(out: Output) -> tuple[list[Row], str]:
    """The rows of `show ipv6 interface brief` on ios and iosxe (columns interface, ipv6_address), and "", or no
    row and the reason the answer was not read (U6, U14, U15). Never raises for a form (DESIGN.md 91.10 1d-b)."""
    from bogolang.snapshot import _first  # snapshot.py imports this module
    d, c = out.device, out.command
    lines = _one_end(out.text).splitlines()  # 91.7 ruling B3, as _ipv6_rows
    logs = {n for n, x in enumerate(lines, 1) if _V6_LOG.match(x)}  # V22: out first, M9 each
    for n in sorted(logs):
        _m9(d, c, n, lines[n - 1])
    refused = _refusal("\n".join(x for n, x in enumerate(lines, 1) if n not in logs), d.platform)
    if refused:  # V22: an optional caret line, then a refusal, at the start only
        return [], f"the device refused '{c}': {refused}".rstrip(".")
    replay = os.environ.get("BOGO_REPLAY")
    tail = f"; under --replay this answer is the saved file {Path(replay) / d.name / (_slug(c) + '.txt')}" if replay else ""
    fails: set[int] = set()
    found: list[tuple[int, str, list[str]]] = []  # (line, name, the address lines under it: "" for unassigned)
    keys: set[Intf | str] = set()  # the interfaces seen, one key per line (2026-12-14 ruling R2)
    cut = False  # 2026-12-14 rulings READING6 and R3: after a line not read, no interface line is above the next lines
    for n, x in enumerate(lines, 1):
        if n in logs or not x.strip(" \t"):  # V22, V17: passed over wherever they are
            continue
        if not found and _V6_BEFORE.match(x):  # V18: before the first interface line only
            continue
        if m := _V6_IF.match(x):  # V19
            key = _interface_id(m["name"])
            found.append((n, m["name"], []))
            cut = key in keys  # the same interface twice: not read, it ends its block (R3)
            if cut:
                fails.add(n)
            keys.add(key)
            continue
        under = found[-1][2] if found and not cut else None
        if under is not None and _V6_NONE.match(x):  # V20: once, alone
            if under:  # 2026-12-14 ruling READING5: the block is not read, U14 names the interface line
                fails.add(found[-1][0])
            under.append("")
            continue
        if under is not None and (m := _V6_ADDR.match(x)):  # V21
            try:
                ok = IP(m["addr"]).version == 6
            except ValueError:
                ok = False
            if not ok:  # not a V21 line: the interface above has no line of its own for it
                fails.add(n)
                cut = True  # R3: it ends its block
                continue
            if "" in under:  # beside unassigned: 2026-12-14 ruling READING5, U14 names the interface line
                fails.add(found[-1][0])
            elif not under and IP(m["addr"]) not in Net("fe80::/10"):  # a first line not link-local (D55)
                fails.add(n)
                cut = True  # R3: it ends its block
            under.append(m["addr"])
            continue
        fails.add(n)  # any other line, an address line under no interface among them
        cut = True
    fails |= {n for n, _, under in found if not under}  # an interface with nothing under it
    if fails:  # the first failing line in answer order speaks
        n = min(fails)
        more = f", and {len(fails) - 1} more" if len(fails) > 1 else ""
        return [], (f"line {n} of the answer to '{c}' is a line Bogolang does not read in a list of IPv6 interfaces: "
                    f"'{_cut(lines[n - 1].rstrip(), 120)}'{more}{tail}")
    if not found:  # U15
        first = _first("\n".join(x for n, x in enumerate(lines, 1) if n not in logs))
        return [], (f"the answer to '{c}' holds no interface; it said: '{first}'" if first
                    else f"the answer to '{c}' was empty") + tail
    return [Row({"interface": name, "ipv6_address": " ".join(under)}) for _, name, under in found], ""


def _alone(kept: list[str], numbers: list[int], seen: _Seen, stop: int, fails: dict[int, tuple[str, str]],
           rows: list[Row]) -> None:
    """C3 of 90.61 on nxos and asa (DESIGN.md 91.2 1g-3, 91.8 G8; on asa the network line is the multiline
    route line of its layout): after a network line, the next line that is not blank (the log lines are
    already out) must be a via line that adds a row that makes a route (91.8 G7), else M3 on the network
    line. Route not found is not a via line (G4). The line where the layout stopped is not looked at: when it is
    the next line, M10 names it (91.8 G6)."""
    from bogolang.routes import _route  # routes.py imports this module
    net = -1
    for j in range(len(seen) if stop < 0 else stop):
        if not kept[j].strip():
            continue
        hits, (start, end) = seen[j]
        if j == len(seen) - 1 and stop < 0:
            end = len(rows)  # a row made at the end of the answer counts on its last line, as for C7
        kind = _kind(*hits[-1]) if hits and not _NOT_FOUND.match(kept[j]) else ""
        made = kind == "via" and end > start and all(_route(r) is not None for r in rows[start:end])
        if net >= 0 and not made:
            fails.setdefault(numbers[net], ("M3", ""))
        net = j if kind == "network" else -1
    if net >= 0 and stop < 0:
        fails.setdefault(numbers[net], ("M3", ""))


def _whole(out: Output, kept: list[str], numbers: list[int], seen: _Seen, fails: dict[int, tuple[str, str]],
           ionly: re.Pattern[str] | None, extra: list[tuple[int, int, dict[str, str | None]]]) -> str | None:
    """K1 to K9 and C1 to C6 on ios and iosxe (DESIGN.md 90.61 2.1, 2.3): adds the failing lines to fails, and the
    interface-only lines (Q13) to extra. Returns what the device said first when C6 refuses the answer, else None."""
    refused: set[int] = set()  # K6: a line of carets, then the refusal, at the start only
    if _refusal(out.text, out.device.platform):
        full = out.text.splitlines()
        marks = [n for n, x in enumerate(full, 1) if x.strip()]
        refused = set(marks[:2] if set(full[marks[0] - 1].strip()) == {"^"} else marks[:1])
    # K5: the line whose rule ends the first state of the layout
    gate = next((j for j, (hits, _) in enumerate(seen) if hits and bool(getattr(hits[-1][0], "new_state", ""))), None)
    k9, whole = set(), False
    if gate is None:  # K9, once K1, K2 and K6 are set aside
        step = 0
        for j, x in enumerate(kept):
            if not x.strip() or seen[j][0] or numbers[j] in refused:
                continue
            k = next((k for k in _K9_NEXT.get(step, ()) if _K9[k].fullmatch(x.strip())), None)
            if k is None:
                break
            k9.add(j)
            step = _K9_STEP[k]
        else:
            whole = step in (3, 4)
    after, plen, net, prev = False, "", -1, ""
    for j, x in enumerate(kept):
        n, hits, (start, end) = numbers[j], seen[j][0], seen[j][1]
        if j == gate:
            after = True
            continue
        if not x.strip():  # K1
            continue
        known = bool(_TABLE_NAME.match(x)) or n in refused  # K3, K6
        if not after:  # K2, K4, K9
            if not (known or hits or x.startswith("Codes:") or _LEGEND.match(x) or (whole and j in k9)):  # Q1
                fails.setdefault(n, ("M1", ""))
            continue
        kind = ""
        if not hits and not known:  # K8
            fails.setdefault(n, ("M1", ""))
        elif hits:
            rule, m = hits[-1]  # the hit that ends the line, after any Continue
            kind = _kind(rule, m)
            if end <= start and ionly is not None and (im := ionly.match(x)):  # Q13: read with no row, matched in full
                kind = "ionly"
                extra.append((j, end, im.groupdict()))
            if kind in ("route", "network", "via") and m.end() != len(x.rstrip()):  # C2
                fails.setdefault(n, ("M2", x[m.end():].strip()))
            if kind == "via" and (prev not in ("network", "route", "via") or end <= start):  # C4
                fails.setdefault(n, ("M4", ""))
            own = m.groupdict()
            if kind in ("route", "network", "ionly") and own.get("PREFIX_LENGTH") is None \
                    and own.get("NETMASK") is None and plen != "header":  # C5
                fails.setdefault(n, ("M5", ""))
            for h, hm in hits:  # the last line that gave a prefix length, cleared with the fill-down
                if getattr(h, "record_op", "") == "Clearall":
                    plen = ""
                if hm.groupdict().get("PREFIX_LENGTH") is not None or hm.groupdict().get("NETMASK") is not None:
                    plen = _kind(h, hm)
                    if plen == "header" and ("is subnetted" not in x or "variably" in x):  # Q13 point 3
                        plen = "variably"
        if net >= 0 and not (kind == "via" and end > start):  # C3
            fails.setdefault(numbers[net], ("M3", ""))
        net, prev = (j if kind == "network" else -1), kind
    if net >= 0:
        fails.setdefault(numbers[net], ("M3", ""))
    if fails or gate is not None or whole:
        return None
    from bogolang.snapshot import _first  # snapshot.py imports this module
    return _first(out.text)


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
        return confobj.hostname(self.text, platform=self.device.platform)

    def find(self, start: str) -> list[str]:
        """Every line, at any depth, that starts with this text, without its indentation. On Junos: every
        statement in effect whose path holds these words side by side, as one line."""
        from bogolang import confobj
        self._need()
        if self._junos():
            from bogolang import junos
            return junos.find(self.text, start)
        return confobj.find(self.text, start, platform=self.device.platform)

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
        return confobj.sections(self.text, start, platform=self.device.platform)

    @property
    def interfaces(self) -> list[InterfaceConfig]:
        """Every interface block, read into fields. On Junos one entry per interface, then one per unit.
        An interface whose name cannot be read is left out."""
        from bogolang import confobj
        self._need()
        if self._junos():
            from bogolang import junos
            return junos.interfaces(self.text)
        return confobj.interfaces(self.text, platform=self.device.platform)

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
        else:
            none = RuntimeError(f"No login is stored for profile '{profile}' and there is no keyboard to ask for one. "
                                f"Store a login first with: bogo login {profile}")
            if sys.stdin is None or not sys.stdin.isatty():
                raise none
            print(f"Login for profile '{profile}' (device {d.name})", file=sys.stderr)
            print("User: ", end="", file=sys.stderr, flush=True)
            try:  # an input that passed for a keyboard and ends is no keyboard either (Git Bash on Windows)
                user = input()
                password = Secret(getpass.getpass("Password: "))
                enable = getpass.getpass("Enable secret (Enter for none): ")
            except EOFError:
                print(file=sys.stderr)
                raise none from None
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
