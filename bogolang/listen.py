"""Listening for syslog, SNMP traps and NetFlow (DESIGN.md 29.5 to 29.8 and 29.11).

    on syslog from devices matching "UPDOWN" as e:
        print(e.message)
becomes one function, on the same lines (every line of a program keeps its number):
    def __bogo_on_12__(e: LogEvent, __bogo_r__: None = __bogo_on_syslog__(locals(), "__bogo_on_12__", None, devices, "UPDOWN")) -> None:
        print(e.message)

Each `on` line opens one UDP port and one thread that receives. What it accepts goes into one
queue for the whole program, and one thread runs the blocks, one at a time, in the order of
arrival. The queue has a limit: a program too slow for its senders loses events and counts
them, it never fills the memory.

The sender address of a UDP packet can be forged. `from` is a filter, not a proof.

With BOGO_REPLAY no port is opened: the events are read from <folder>/listen/<kind>.txt, one
JSON object per line, and pass through the same `from` and `matching`. BOGO_SAVE_REPLAY writes
those files. A community is never written there.
"""
from __future__ import annotations

import errno
import json
import os
import queue
import socket
import sys
import threading
import time
import traceback
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from . import clock, device, logs, netflow, traps
from .device import Device
from .logs import LogEvent
from .net import IP, Net
from .netflow import Flow
from .traps import Trap
from .units import Duration

__all__ = ["ListenCount", "listen", "stop_listening",
           "__bogo_on_syslog__", "__bogo_on_trap__", "__bogo_on_netflow__"]

Source = Device | IP | Net | Sequence[Device | IP | Net]

_PORTS = {"syslog": 514, "trap": 162, "netflow": 2055}
_MAX_WAITING = 10_000  # events waiting for the blocks; more are dropped and counted
_EVERYBODY = "0.0.0.0/0"


class ListenCount:
    """What one listener did. .received counts packets; the other counts say what became of them.
    An event whose block raised an error, or that still waited when the listening stopped, is in
    .received only."""
    __slots__ = ("kind", "port", "received", "handled", "not_from", "not_matching", "unreadable", "too_many")

    def __init__(self, kind: str, port: int) -> None:
        self.kind = kind
        self.port = port
        self.received = 0      # packets that arrived
        self.handled = 0       # events a block ran for
        self.not_from = 0      # packets dropped: the sender is not in `from`
        self.not_matching = 0  # events dropped by `matching`
        self.unreadable = 0    # packets or records that could not be read
        self.too_many = 0      # events dropped: the blocks were too slow

    def __repr__(self) -> str:
        return (f"ListenCount({self.kind} port {self.port}: {self.received} received, {self.handled} handled, "
                f"{self.not_from} not from the senders named, {self.not_matching} not matching, "
                f"{self.unreadable} unreadable, {self.too_many} dropped because the blocks were too slow)")


class _Listener:
    def __init__(self, kind: str, port: int, sources: Source, matching: str | None,
                 handler: Callable[[Any], None]) -> None:
        self.kind, self.matching, self.handler = kind, matching, handler
        self.count = ListenCount(kind, port)
        self.devices: dict[str, Device] = {}  # by address
        self.hosts: set[str] = set()
        self.nets: list[Net] = []
        items = sources if isinstance(sources, Sequence) and not isinstance(sources, str) else [sources]
        for s in items:
            if isinstance(s, Device):
                self.devices[str(s.ip)] = s
            elif isinstance(s, IP):
                self.hosts.add(str(s))
            elif isinstance(s, Net):
                self.nets.append(s)
            else:
                raise TypeError(f"on {kind}: `from` takes a Device, an IP, a Net, or a list of them, "
                                f"not {type(s).__name__}.")
        if not items:
            raise ValueError(f"on {kind}: the `from` list is empty, so nothing could ever arrive. "
                             f"To listen to everybody, write: from {_EVERYBODY}")
        self.communities: dict[str, str] = {}  # address -> the v2c community the device must use
        self.decoder = netflow.Decoder() if kind == "netflow" else None
        self.sock: socket.socket | None = None
        self.thread: threading.Thread | None = None
        self.fed = threading.Event()  # replay: every saved event was read

    def accepts(self, ip: IP) -> bool:
        text = str(ip)
        return text in self.devices or text in self.hosts or any(ip in n for n in self.nets)

    # --- one packet ---------------------------------------------------------------------------

    def packet(self, data: bytes, address: tuple[str, int]) -> None:
        c = self.count
        c.received += 1
        try:
            source = IP(address[0])
        except ValueError:
            c.not_from += 1  # an IPv6 sender: not in this version
            return
        if not self.accepts(source):
            c.not_from += 1
            return
        received = clock.now_utc()
        d = self.devices.get(str(source))
        events: list[Any]
        try:
            if self.kind == "syslog":
                events = [logs.packet_event(data, source, received, d.name if d else "")]
            elif self.kind == "trap":
                trap, community, reply = traps.decode(data, source, received)
                wanted = self.communities.get(str(source))
                if wanted is not None and community != wanted:
                    c.not_from += 1  # the right address with the wrong community is not the device
                    return
                if reply is not None and self.sock is not None:
                    self.sock.sendto(reply, address)  # an inform is answered, or the device sends it again
                trap.device = d.name if d else ""
                events = [trap]
            else:
                assert self.decoder is not None
                flows, waiting = self.decoder.decode(data, source, received)
                c.unreadable += waiting
                events = list(flows)
        except ValueError:
            c.unreadable += 1
            return
        for e in events:
            _save(self.kind, source, e)
            self.event(e, wait=False)

    def event(self, e: Any, wait: bool) -> None:
        c = self.count
        if self.matching is not None and not _matches(self.kind, e, self.matching):
            c.not_matching += 1
            return
        if wait:  # a replay reads a file: it can wait for the blocks, so nothing is dropped
            while not _STOP.is_set():
                try:
                    _QUEUE.put((self, e), timeout=0.2)
                    return
                except queue.Full:
                    pass
            return
        try:
            _QUEUE.put_nowait((self, e))
        except queue.Full:
            c.too_many += 1

    # --- the two ways events come in ----------------------------------------------------------

    def receive(self) -> None:
        assert self.sock is not None
        while not _STOP.is_set():
            try:
                data, address = self.sock.recvfrom(65535)
            except TimeoutError:
                continue
            except ConnectionResetError:
                continue  # Windows says so when an answer we sent found no listener
            except OSError:
                return  # the port was closed
            try:
                self.packet(data, address)
            except Exception:  # one bad packet must never stop the listener
                self.count.unreadable += 1

    def replay(self, folder: str) -> None:
        f = Path(folder) / "listen" / f"{self.kind}.txt"
        try:
            if not f.is_file():
                return
            with f.open(encoding="utf-8") as lines:
                for line in lines:
                    if _STOP.is_set():
                        return
                    if not line.strip():
                        continue
                    self.count.received += 1
                    try:
                        saved = json.loads(line)
                        source = IP(str(saved["from"]))
                        e = _LOAD[self.kind](dict(saved["event"]))
                    except (ValueError, KeyError, TypeError):
                        self.count.unreadable += 1
                        continue
                    if not self.accepts(source):
                        self.count.not_from += 1
                        continue
                    d = self.devices.get(str(source))
                    if d is not None and self.kind != "netflow":
                        e.device = d.name
                    self.event(e, wait=True)
        finally:
            self.fed.set()


_LOAD: dict[str, Callable[[dict[str, object]], Any]] = {
    "syslog": logs.event_load, "trap": traps.load, "netflow": netflow.load}
_DUMP: dict[str, Callable[[Any], dict[str, object]]] = {
    "syslog": logs.event_dump, "trap": traps.dump, "netflow": netflow.dump}

_QUEUE: queue.Queue[tuple[_Listener, Any]] = queue.Queue(maxsize=_MAX_WAITING)
_LISTENERS: list[_Listener] = []
_STOP = threading.Event()
_LOCK = threading.Lock()
_worker: threading.Thread | None = None
_failed = 0  # blocks that ended with an error


def _matches(kind: str, e: Any, text: str) -> bool:
    if kind == "syslog":
        return text in str(e.raw)
    oid, start = str(e.oid), text.strip(".")  # a trap: by the numbers its OID starts with
    return oid == start or oid.startswith(start + ".")


def _save(kind: str, source: IP, e: Any) -> None:
    folder = os.environ.get("BOGO_SAVE_REPLAY")
    if not folder:
        return
    with _LOCK:
        f = Path(folder) / "listen"
        f.mkdir(parents=True, exist_ok=True)
        with (f / f"{kind}.txt").open("a", encoding="utf-8") as out:
            out.write(json.dumps({"from": str(source), "event": _DUMP[kind](e)}, ensure_ascii=False) + "\n")


def _work() -> None:
    """The one thread that runs the blocks."""
    global _failed
    while True:
        try:
            listener, e = _QUEUE.get(timeout=0.2)
        except queue.Empty:
            if _STOP.is_set():
                return
            continue
        try:
            if not _STOP.is_set():  # after stop_listening() what still waits is not handled
                listener.handler(e)
                listener.count.handled += 1
        except Exception as error:
            _failed += 1
            print(f"bogo: the block of `on {listener.kind}` failed for this event: {e!r}", file=sys.stderr)
            print("".join(traceback.format_exception_only(error)), end="", file=sys.stderr)
        finally:
            _QUEUE.task_done()


def _record(listener: _Listener, what: str, error: str = "") -> None:
    c = listener.count
    device._RECORD.append(device.RecordEntry(f"{c.kind}:{c.port}", what, clock.now_utc(), 0.0, not error, error))


def _bind(kind: str, port: int, address: IP | str | None = None) -> socket.socket:
    where = "0.0.0.0" if address is None else str(address)
    if ":" in where:
        raise ValueError(f"on {kind}: the listeners are IPv4. {where} is an IPv6 address.")
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind((where, port))
    except OSError as e:
        s.close()
        if isinstance(e, PermissionError) or e.errno in (errno.EACCES, getattr(errno, "WSAEACCES", -1)):
            why = (f"this system lets only an administrator open a port below 1024. Use a higher one, for example: "
                   f"on {kind} port {port + 5000} ..., and point the devices at it")
        elif e.errno in (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", -1)):
            why = (f"another program already holds it. Stop that program, or use another port, for example: "
                   f"on {kind} port {port + 5000} ...")
        elif address is not None and (isinstance(e, socket.gaierror)
                                      or e.errno in (errno.EADDRNOTAVAIL, getattr(errno, "WSAEADDRNOTAVAIL", -1))):
            why = f"{where} is not an address of this computer"
        else:
            why = e.strerror or str(e)
        raise RuntimeError(f"on {kind}: UDP port {port} cannot be opened: {why}.") from None
    s.settimeout(0.3)
    return s


def _open(kind: str, port: int | None, sources: Source, matching: str | None, handler: Callable[[Any], None],
          address: IP | str | None = None) -> None:
    global _worker
    number = _PORTS[kind] if port is None else port
    if not 1 <= number <= 65535:
        raise ValueError(f"on {kind}: port {number} is out of range. A port is 1 to 65535.")
    if kind == "netflow" and matching is not None:
        raise ValueError("on netflow takes no `matching`. Test the flow with an `if` in the block.")
    listener = _Listener(kind, number, sources, matching, handler)
    replay = os.environ.get("BOGO_REPLAY")
    if replay and not (Path(replay) / "listen" / f"{kind}.txt").is_file():
        # silence here would look like a quiet network (DESIGN.md 64.3)
        raise FileNotFoundError(f"on {kind}: the replay has no saved events. The file "
                                f"{Path(replay) / 'listen' / (kind + '.txt')} is missing. "
                                "Check the name of the folder given to --replay.")
    if not replay:
        if kind == "trap":
            listener.communities = _communities(listener.devices)
        for other in _LISTENERS:
            if other.sock is not None and other.count.port == number:
                raise RuntimeError(f"on {kind}: port {number} is already used by `on {other.kind}` in this program. "
                                   "Give one of them another port.")
        listener.sock = _bind(kind, number, address)
    with _LOCK:
        if not _LISTENERS:
            _STOP.clear()
        _LISTENERS.append(listener)
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, name="bogo-on", daemon=True)
            _worker.start()
    if replay:
        listener.thread = threading.Thread(target=listener.replay, args=(replay,), daemon=True)
    else:
        listener.thread = threading.Thread(target=listener.receive, daemon=True)
        print(f"bogo: listening for {kind} on UDP port {number}. "
              "If nothing arrives, check the firewall of this computer.", file=sys.stderr)
    _record(listener, f"listen {kind} port {number}")
    listener.thread.start()


def _communities(devices: dict[str, Device]) -> dict[str, str]:
    """The community each device must use in a version 2c trap, where a 2c login is stored for it."""
    from . import snmp

    found: dict[str, str] = {}
    for address, d in devices.items():
        try:
            login = snmp._snmp_login(d)
        except Exception:
            continue  # no login stored for it: the address alone decides
        if login.get("version") == "2c" and login.get("community"):
            found[address] = login["community"]
    return found


def _close() -> list[ListenCount]:
    """Stop every listener. What still waits for a block is not handled."""
    with _LOCK:
        closing = list(_LISTENERS)
        _LISTENERS.clear()
    _STOP.set()
    for listener in closing:
        if listener.sock is not None:
            listener.sock.close()
    for listener in closing:
        if listener.thread is not None and listener.thread is not threading.current_thread():
            listener.thread.join(timeout=2)
        _record(listener, f"stop listening: {listener.count!r}")
    # The block that is running now finishes its event before the program goes on. Without this, a
    # block that calls stop_listening() and then fails could lose its error: the program ended while
    # the block was still reporting (seen on Windows with Python 3.15, DESIGN.md 57).
    # ponytail: a block that never returns holds the program 30 s here, then is left behind.
    worker = _worker
    if worker is not None and worker is not threading.current_thread():
        worker.join(timeout=30)
    return [listener.count for listener in closing]


def stop_listening() -> None:
    """Close every listener. May be called from inside a block. Events that still wait are not handled."""
    _STOP.set()
    if threading.current_thread() is not _worker:
        _close()


def listen(duration: Duration | None = None) -> list[ListenCount]:
    """Wait here while the listeners work: for that long, or until Ctrl+C or stop_listening().
    Then the listeners are closed, what already waits is handled, and the counts are given.
    In a replay it returns when every saved event has been handled."""
    if duration is not None and duration.value < 0:
        raise ValueError(f"listen: the time {duration} is less than zero.")
    with _LOCK:
        mine = list(_LISTENERS)
    if not mine:
        return []
    end = None if duration is None else time.monotonic() + duration.value
    replay = bool(os.environ.get("BOGO_REPLAY"))
    try:
        while not _STOP.is_set():
            if replay and all(x.fed.is_set() for x in mine):
                break
            if not replay and end is not None and time.monotonic() >= end:
                break
            _STOP.wait(0.1)
        if not _STOP.is_set():  # a normal end: no new packet, and the blocks finish what waits
            for x in mine:
                if x.sock is not None:
                    x.sock.close()
            _QUEUE.join()
    finally:
        counts = _close()
    return counts


def at_end() -> int:
    """Called when the program reaches its end. Open listeners keep the program alive until
    Ctrl+C. Gives 1 when a block failed, so that the run fails."""
    with _LOCK:
        open_now = bool(_LISTENERS)
    if open_now:
        if not os.environ.get("BOGO_REPLAY"):
            print("bogo: the program has reached its end and keeps listening. Stop it with Ctrl+C.", file=sys.stderr)
        try:
            counts = listen()
        except KeyboardInterrupt:
            counts = _close()
        for c in counts:
            print(f"bogo: {c!r}", file=sys.stderr)
    return 1 if _failed else 0


def _later(kind: str, scope: dict[str, Any], name: str, port: int | None, sources: Source,
           matching: str | None, address: IP | str | None = None) -> bool:
    """The header of an `on` block calls this while its function is being made, so the function
    does not exist yet. It is looked up by its name when an event is handled. The first event can
    come before the name is there (a replay feeds at once): the handler then waits for it."""
    def handle(e: Any) -> None:
        for _ in range(400):  # the name appears as soon as the header line has finished
            block = scope.get(name)
            if block is not None:
                block(e)
                return
            time.sleep(0.005)
        raise RuntimeError(f"the block of `on {kind}` was never made. This is a fault of Bogolang.")

    _open(kind, port, sources, matching, handle, address)
    return True


def __bogo_on_syslog__(scope: dict[str, Any], name: str, port: int | None, sources: Source,
                       matching: str | None, address: IP | str | None = None) -> bool:
    return _later("syslog", scope, name, port, sources, matching, address)


def __bogo_on_trap__(scope: dict[str, Any], name: str, port: int | None, sources: Source,
                     matching: str | None, address: IP | str | None = None) -> bool:
    return _later("trap", scope, name, port, sources, matching, address)


def __bogo_on_netflow__(scope: dict[str, Any], name: str, port: int | None, sources: Source,
                        matching: str | None, address: IP | str | None = None) -> bool:
    return _later("netflow", scope, name, port, sources, matching, address)


def _reset() -> None:
    """For the tests: forget everything."""
    global _failed
    _close()
    while True:
        try:
            _QUEUE.get_nowait()
            _QUEUE.task_done()
        except queue.Empty:
            break
    _failed = 0
