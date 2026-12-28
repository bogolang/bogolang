"""Listening for syslog, SNMP traps, NetFlow, IPFIX and sFlow (DESIGN.md 29.5 to 29.8, 29.11 and 91.20).

    on syslog from devices matching "UPDOWN" as e:
        print(e.message)
becomes one function, on the same lines (every line of a program keeps its number):
    def __bogo_on_12__(e: LogEvent, __bogo_r__: None = __bogo_on_syslog__(locals(), "__bogo_on_12__", None, devices, "UPDOWN")) -> None:
        print(e.message)

Each `on` line opens one UDP port and one thread that receives; `on syslog tcp` opens one TCP
port, and its one thread serves the connections too (DESIGN.md 91.20, step 3b). What it accepts goes into one
queue for the whole program, and one thread runs the blocks, one at a time, in the order of
arrival. The queue has a limit: a program too slow for its senders loses events and counts
them, it never fills the memory.

The sender address of a UDP packet can be forged. `from` is a filter, not a proof. The peer of a
TCP connection is set by the handshake, so it is harder to forge; `from` is still a filter.

With no `address` one socket hears IPv4 and IPv6 (DESIGN.md 91.20, 3a-1). An IPv4 sender that
arrives on it as `::ffff:a.b.c.d` is plain IPv4 again, and the zone of a link-local sender is
dropped (`_sender`), so a block sees `.source` as a 0.3.0 program saw it.

With BOGO_REPLAY no port is opened: the events are read from <folder>/listen/<kind>.txt (a TCP
listener: listen/syslog-tcp.txt), one
JSON object per line, and pass through the same `from` and `matching`. BOGO_SAVE_REPLAY writes
those files. A community is never written there.
"""
from __future__ import annotations

import errno
import ipaddress
import json
import os
import queue
import selectors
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
_EVERYBODY = '[0.0.0.0/0, ip"::/0"]'  # every IPv4 and every IPv6 sender (91.20, 3a-6)
# syslog over TCP (91.20, step 3b): every limit named, counted, none without end
_MAX_MESSAGE = 65_535    # the longest message, in bytes (P3-B3)
# connections at once, per listener, on every system (P3-B4): the selector of the standard library holds
# 512 sockets on Windows, the listening one among them (measured, Python 3.15, S3b-5)
_MAX_CONNECTIONS = 500
_UNFINISHED = 30.0       # seconds a message that has started may take to end (P3-B5)
_TCP_PORT = ("on syslog tcp needs a port. Makers send syslog over TCP to different ports, so there is no "
             "default. Write the port the devices send to: on syslog tcp port 6514 from devices as e:")  # the parser's words


class ListenCount:
    """What one listener did. .received counts packets; the other counts say what became of them.
    An event whose block raised an error, or that still waited when the listening stopped, is in
    .received only."""
    __slots__ = ("kind", "port", "received", "handled", "not_from", "not_matching", "unreadable", "too_many", "_tcp")

    def __init__(self, kind: str, port: int) -> None:
        self._tcp = False  # set by a TCP listener; private, so a table of the counts keeps its columns (91.20, R6)
        self.kind = kind
        self.port = port
        self.received = 0      # packets that arrived
        self.handled = 0       # events a block ran for
        self.not_from = 0      # packets dropped: the sender is not in `from`
        self.not_matching = 0  # events dropped by `matching`
        self.unreadable = 0    # packets or records that could not be read
        self.too_many = 0      # events dropped: the blocks were too slow

    def __repr__(self) -> str:
        # over TCP .too_many also counts the connections closed at once, over the limit (91.20, S3b-3)
        why = (f"the blocks were too slow or more than {_MAX_CONNECTIONS} connections were open at once"
               if self._tcp else "the blocks were too slow")
        return (f"ListenCount({self.kind} {'TCP port' if self._tcp else 'port'} {self.port}: {self.received} received, "
                f"{self.handled} handled, {self.not_from} not from the senders named, {self.not_matching} not matching, "
                f"{self.unreadable} unreadable, {self.too_many} dropped because {why})")


class _Listener:
    def __init__(self, kind: str, port: int, sources: Source, matching: str | None,
                 handler: Callable[[Any], None], tcp: bool = False) -> None:
        self.kind, self.matching, self.handler, self.tcp = kind, matching, handler, tcp
        self.file = f"{kind}-tcp" if tcp else kind  # the name of its saved file (P3-B10) and of its record row
        self.count = ListenCount(kind, port)
        self.count._tcp = tcp
        self.devices: dict[str, Device] = {}  # by address
        self.hosts: set[str] = set()
        self.nets: list[Net] = []
        items = sources if isinstance(sources, Sequence) and not isinstance(sources, str) else [sources]
        for s in items:
            if isinstance(s, (Device, IP)):
                _no_zone(kind, s)
            if isinstance(s, Device):
                self.devices[str(_plain(s.ip))] = s
            elif isinstance(s, IP):
                self.hosts.add(str(_plain(s)))
            elif isinstance(s, Net):
                self.nets.append(s)
            else:
                raise TypeError(f"on {kind}: `from` takes a Device, an IP, a Net, or a list of them, "
                                f"not {type(s).__name__}.")
        if not items:
            raise ValueError(f"on {kind}: the `from` list is empty, so nothing could ever arrive. "
                             f"To listen to everybody, write: from {_EVERYBODY}")
        # the IPv6 entries, named in the one line of a computer with no IPv6 (91.20, 3a-2)
        # a mapped entry is IPv4 (S3a-2), so it can arrive on the IPv4 fall back
        self.six = [f"{s.name} ({s.ip})" if isinstance(s, Device) else str(s) for s in items
                    if isinstance(s, Net) and s.version == 6
                    or isinstance(s, (Device, IP)) and _plain(s.ip if isinstance(s, Device) else s).version == 6]
        self.communities: dict[str, str] = {}  # address -> the v2c community the device must use
        self.usm: traps.Usm | None = None  # the version 3 logins of the devices (91.20, step 3c)
        self.decoder = netflow.Decoder() if kind == "netflow" else None
        self.sock: socket.socket | None = None
        self.thread: threading.Thread | None = None
        self.fed = threading.Event()  # replay: every saved event was read
        self.said = False  # a TCP listener whose accept failed has said so once (91.20, R2)

    def accepts(self, ip: IP) -> bool:
        text = str(ip)
        return text in self.devices or text in self.hosts or any(ip in n for n in self.nets)

    # --- one packet ---------------------------------------------------------------------------

    def packet(self, data: bytes, address: tuple[Any, ...]) -> None:
        c = self.count
        c.received += 1
        try:
            source = _sender(address)
        except ValueError:
            c.not_from += 1  # no address a `from` entry could name
            return
        if not self.accepts(source):
            c.not_from += 1
            return
        self.read(data, source, address)

    def read(self, data: bytes, source: IP, address: tuple[Any, ...]) -> None:
        """One packet, or one message of a TCP connection, from a sender `from` accepts."""
        c = self.count
        received = clock.now_utc()
        d = self.devices.get(str(source))
        events: list[Any]
        try:
            if self.kind == "syslog":
                events = [logs.packet_event(data, source, received, d.name if d else "")]
            elif self.kind == "trap":
                try:
                    trap, community, reply = traps.decode(data, source, received, self.usm)
                except traps.NotVerified:
                    c.not_from += 1  # a version 3 trap not shown to come from the device (P3-C4)
                    return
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
            _save(self.kind, self.file, source, e)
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

    def stream(self) -> None:
        """The one thread of a TCP listener: its socket and every connection, until the socket is closed
        (91.20, P3-B1 to P3-B7). Closing the listener closes its connections."""
        assert self.sock is not None
        sel = selectors.DefaultSelector()
        try:
            sel.register(self.sock, selectors.EVENT_READ)  # the listener may be closed already (Linux 3)
        except (OSError, ValueError) as e:
            self.stopped(e)
            sel.close()
            return
        try:
            while not self.closing():
                try:
                    ready = sel.select(timeout=0.3)
                except (OSError, ValueError) as e:
                    if not self.closing() and self.drop_closed(sel):
                        continue  # a connection closed under the selector is dropped; the listener goes on
                    self.stopped(e)
                    return
                for key, _ in ready:
                    try:
                        if key.data is None:
                            self.accept(sel)
                        else:
                            self.take(sel, key.fileobj, key.data)  # type: ignore[arg-type]
                    except Exception:  # one bad connection must never stop the listener
                        self.count.unreadable += 1
                        if key.data is not None:
                            self.end(sel, key.fileobj)  # type: ignore[arg-type]
                self.expire(sel)
        finally:
            for key in list(sel.get_map().values()):
                if key.data is not None:
                    if key.data.data:
                        self.count.unreadable += 1  # a message half read is cut by the close (S3b-6, R7)
                    self.end(sel, key.fileobj)  # type: ignore[arg-type]
            sel.close()

    def closing(self) -> bool:
        """Is the listener being closed: the stop set, or its socket closed by the other thread?"""
        return _STOP.is_set() or self.sock is None or self.sock.fileno() == -1

    def stopped(self, e: Exception) -> None:
        """The stream thread ends: quietly at a close, with one line at any other failure (R8)."""
        if not self.closing():
            print(f"bogo: on syslog tcp port {self.count.port}: the listener stopped, the system refused "
                  f"to wait for its connections: {e}.", file=sys.stderr)

    def drop_closed(self, sel: selectors.BaseSelector) -> bool:
        """End every connection whose socket is closed; True when there was one (Linux 3)."""
        dead = [key for key in list(sel.get_map().values()) if key.data is not None and key.fileobj.fileno() == -1]  # type: ignore[union-attr]
        for key in dead:
            if key.data.data:
                self.count.unreadable += 1
            self.end(sel, key.fileobj)  # type: ignore[arg-type]
        return bool(dead)

    def accept(self, sel: selectors.BaseSelector) -> None:
        assert self.sock is not None
        try:
            conn, address = self.sock.accept()
        except (BlockingIOError, InterruptedError, ConnectionAbortedError):  # taken already, or the peer gave up
            return
        except OSError as e:  # the system refused, for example no file left: wait, or the thread would spin (R2)
            if self.closing():
                return  # closed between the select and the accept (Linux 3)
            if not self.said:
                self.said = True
                print(f"bogo: on syslog tcp port {self.count.port}: the listener cannot take new connections: "
                      f"the system refused: {e.strerror or e}.", file=sys.stderr)
            time.sleep(0.1)
            return
        try:
            source: IP | None = _sender(address)
        except ValueError:
            source = None
        if source is None or not self.accepts(source):
            self.count.not_from += 1  # a refused peer is closed at once (P3-B7)
            conn.close()
            return
        if len(sel.get_map()) - 1 >= _MAX_CONNECTIONS:
            self.count.too_many += 1  # one more than the limit is closed at once (P3-B4, S3b)
            conn.close()
            return
        conn.setblocking(False)
        sel.register(conn, selectors.EVENT_READ, _Conn(source))

    def take(self, sel: selectors.BaseSelector, conn: socket.socket, k: _Conn) -> None:
        """What one connection sent: cut into messages by their first byte (RFC 6587, 3.4.1 and 3.4.2, P3-B6)."""
        try:
            data = conn.recv(65536)
        except BlockingIOError:
            return
        except OSError:  # reset by the peer: as an end
            data = b""
        if not data:
            if k.data:
                self.count.unreadable += 1  # the connection ended in the middle of a message (P3-B7)
            self.end(sel, conn)
            return
        k.data += data
        cut = False
        while k.data:
            message, used = _frame(k.data)
            if used < 0:
                self.count.unreadable += 1  # a frame of no known form, or too long: the connection ends
                self.end(sel, conn)
                return
            if message is None:
                break  # wait for the rest
            del k.data[:used]
            cut = True
            if not message:
                continue  # an empty line between line-end messages is no message (P3-B6, R10)
            self.count.received += 1
            self.read(message, k.source, ())
        if not k.data:
            k.since = None
        elif cut or k.since is None:
            k.since = time.monotonic()  # a message has started

    def expire(self, sel: selectors.BaseSelector) -> None:
        """A message that has started and not ended within _UNFINISHED ends its connection (P3-B5). A quiet
        connection between messages is kept."""
        now = time.monotonic()
        for key in list(sel.get_map().values()):
            k = key.data
            if isinstance(k, _Conn) and k.since is not None and now - k.since > _UNFINISHED:
                self.count.unreadable += 1
                self.end(sel, key.fileobj)  # type: ignore[arg-type]

    @staticmethod
    def end(sel: selectors.BaseSelector, conn: socket.socket) -> None:
        try:
            sel.unregister(conn)
        except (KeyError, ValueError):
            pass
        conn.close()

    def replay(self, folder: str) -> None:
        f = Path(folder) / "listen" / f"{self.file}.txt"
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
                        source = _sender((str(saved["from"]),))  # as a live sender: no zone, no mapped form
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


class _Conn:
    """One TCP connection: its peer, the bytes not yet cut into a message, and since when a message waits."""
    __slots__ = ("source", "data", "since")

    def __init__(self, source: IP) -> None:
        self.source = source
        self.data = bytearray()
        self.since: float | None = None


def _frame(data: bytearray) -> tuple[bytes | None, int]:
    """The first message of a TCP stream and the bytes it takes (RFC 6587, P3-B6): (None, 0) while it is not
    whole, a length below 0 when the connection must end. A digit first is octet counting (3.4.1): the length,
    one space, the message. `<` first is a message ended by a line feed (3.4.2). An empty line (a line feed, or
    a carriage return and a line feed) is given as b"": it is skipped (R10). Anything else ends it."""
    if data[:1] == b"\n" or data[:2] == b"\r\n":
        return b"", 1 if data[:1] == b"\n" else 2
    if data == b"\r":
        return None, 0  # the line feed may follow
    if data[:1].isdigit():
        space = data.find(b" ", 0, 6)
        if space < 0:  # no space yet: still digits, at most 5 of them
            return (None, 0) if len(data) < 6 and data.isdigit() else (None, -1)
        digits = bytes(data[:space])
        if not digits.isdigit() or digits.startswith(b"0") or int(digits) > _MAX_MESSAGE:
            return None, -1
        end = space + 1 + int(digits)
        return (bytes(data[space + 1:end]), end) if len(data) >= end else (None, 0)
    if data[:1] == b"<":
        end = data.find(b"\n", 0, _MAX_MESSAGE + 1)
        if end < 0:
            return (None, 0) if len(data) <= _MAX_MESSAGE else (None, -1)
        return bytes(data[:end]), end + 1
    return None, -1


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


def _save(kind: str, file: str, source: IP, e: Any) -> None:
    folder = os.environ.get("BOGO_SAVE_REPLAY")
    if not folder:
        return
    with _LOCK:
        f = Path(folder) / "listen"
        f.mkdir(parents=True, exist_ok=True)
        with (f / f"{file}.txt").open("a", encoding="utf-8") as out:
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
    device._RECORD.append(device.RecordEntry(f"{listener.file}:{c.port}", what, clock.now_utc(), 0.0, not error, error))


def _plain(ip: IP) -> IP:
    """An IPv4-mapped address (::ffff:192.0.2.1) is the IPv4 address it holds (91.20, 3a-5)."""
    a = ip.to_python()
    mapped = a.ipv4_mapped if isinstance(a, ipaddress.IPv6Address) else None
    return IP(str(mapped)) if mapped is not None else ip


def _sender(address: tuple[Any, ...]) -> IP:
    """The sender of a socket address (a UDP sender, or in step 3b a TCP peer) as an IP: the zone of a
    link-local address dropped (91.20, 3a-3), an IPv4-mapped address made plain IPv4 (3a-5).
    A ValueError when the text is no address, or when there is none."""
    if not address:
        raise ValueError("the socket gave no address")
    return _plain(IP(str(address[0]).partition("%")[0]))


def _no_zone(kind: str, x: Device | IP) -> None:
    """A `from` entry or a device address with a zone is refused (91.20, 3a-4): the listener does not filter
    by link, and the zone of a sender is dropped."""
    ip = x.ip if isinstance(x, Device) else x
    a = ip.to_python()
    if isinstance(a, ipaddress.IPv6Address) and a.scope_id:
        what = f"the device {x.name} has the address {ip}" if isinstance(x, Device) else f"{ip} in from"
        raise ValueError(f"on {kind}: {what}, which carries a zone (%{a.scope_id}). A listener does not tell one link "
                         f"from another: write the address without its zone, {a.compressed.partition('%')[0]}.")


def _dual(kind: socket.SocketKind = socket.SOCK_DGRAM) -> socket.socket | None:
    """One socket that hears IPv4 and IPv6 (91.20, 3a-1), or None on a computer with no IPv6 (3a-2)."""
    if not socket.has_ipv6:
        return None
    try:
        s = socket.socket(socket.AF_INET6, kind)
    except OSError:
        return None
    try:
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)  # set on every system: Windows says 1 by itself
    except OSError:
        s.close()
        return None
    return s


def _bind(kind: str, port: int, address: IP | str | None = None, tcp: bool = False) -> tuple[socket.socket, str]:
    """The socket of a listener and the families it hears (91.20, 3a-1): no `address`, both on one socket,
    or IPv4 alone where the computer has no IPv6; an IPv4 address (also 0.0.0.0), IPv4 alone; an IPv6
    address (also ::), IPv6 alone. With tcp, a TCP socket that listens, by the same rule (step 3b)."""
    sort, proto = (socket.SOCK_STREAM, "TCP") if tcp else (socket.SOCK_DGRAM, "UDP")
    form = f"{kind} tcp" if tcp else kind  # as the line is written, in the examples of the sentences
    if address is None:
        s, where, families = _dual(sort), "::", "IPv4 and IPv6"
        if s is None:
            s, where, families = socket.socket(socket.AF_INET, sort), "0.0.0.0", "IPv4 only"
    else:
        ip = _plain(address if isinstance(address, IP) else IP(str(address)))  # a mapped address is IPv4 (R8)
        where = str(ip)
        if ip.version == 6:
            try:
                s, families = socket.socket(socket.AF_INET6, sort), "IPv6 only"
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            except OSError:  # R7
                raise RuntimeError(f"on {kind}: {proto} port {port} cannot be opened: IPv6 is not available on this "
                                   f"computer, so it cannot listen on {where}. Give an IPv4 address, or no "
                                   "address.") from None
        else:
            s, families = socket.socket(socket.AF_INET, sort), "IPv4 only"
    exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)  # Windows only
    if s.family == socket.AF_INET6 and exclusive is not None:
        # Without it Windows binds :: over a port another program holds on 0.0.0.0, and the
        # listener hears nothing in silence (91.20, S3a-11). An IPv4 socket stays as in 0.3.0.
        s.setsockopt(socket.SOL_SOCKET, exclusive, 1)
    elif tcp and os.name == "posix":  # a port just left by a closed connection opens again at once, as a server does
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind((where, port))
        if tcp:
            s.listen()
    except OSError as e:
        s.close()
        denied = isinstance(e, PermissionError) or e.errno in (errno.EACCES, getattr(errno, "WSAEACCES", -1))
        if denied and port < 1024:
            why = (f"this system lets only an administrator open a port below 1024. Use a higher one, for example: "
                   f"on {form} port {port + 5000} ..., and point the devices at it")
        elif denied:  # R2: Windows says so for a port held with SO_EXCLUSIVEADDRUSE, or kept by the system
            why = (f"another program already holds it, or the system keeps it for itself. Stop that program, or use "
                   f"another port, for example: on {form} port {port + 5000} ...")
        elif e.errno in (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", -1)):
            why = (f"another program already holds it. Stop that program, or use another port, for example: "
                   f"on {form} port {port + 5000} ...")
        elif address is not None and (isinstance(e, socket.gaierror)
                                      or e.errno in (errno.EADDRNOTAVAIL, getattr(errno, "WSAEADDRNOTAVAIL", -1))):
            why = f"{where} is not an address of this computer"
        else:
            why = e.strerror or str(e)
        raise RuntimeError(f"on {kind}: {proto} port {port} cannot be opened: {why}.") from None
    if tcp:
        s.setblocking(False)  # served by a selector
    else:
        s.settimeout(0.3)
    return s, families


def _open(kind: str, port: int | None, sources: Source, matching: str | None, handler: Callable[[Any], None],
          address: IP | str | None = None, transport: str = "udp") -> None:
    global _worker
    if transport not in ("udp", "tcp") or transport == "tcp" and kind != "syslog":
        raise ValueError(f"on {kind}: the transport {transport!r} is not known. Only syslog is heard over TCP.")
    tcp = transport == "tcp"
    if tcp and port is None:  # the parser says so first; this is for a call from Python (P3-B2)
        raise ValueError(_TCP_PORT)
    number = _PORTS[kind] if port is None else port
    if not 1 <= number <= 65535:
        raise ValueError(f"on {kind}: port {number} is out of range. A port is 1 to 65535.")
    if kind == "netflow" and matching is not None:
        raise ValueError("on netflow takes no `matching`. Test the flow with an `if` in the block.")
    listener = _Listener(kind, number, sources, matching, handler, tcp)
    if address is not None:  # 91.20, 3a-7 and S3a-4: refused at the start, under --replay too
        a = (address if isinstance(address, IP) else IP(str(address))).to_python()
        if isinstance(a, ipaddress.IPv6Address) and a.scope_id:
            bare = a.compressed.partition("%")[0]
            if a.is_link_local:
                raise ValueError(f"on {kind}: address {a} is a link-local address and carries a zone (%{a.scope_id}). "
                                 "A listener takes neither in this version: give a global address of this computer, "
                                 "or no address to hear every one.")
            raise ValueError(f"on {kind}: address {a} carries a zone (%{a.scope_id}). A listener does not take a zone: "
                             f"write the address without it, {bare}.")
        if isinstance(a, ipaddress.IPv6Address) and a.is_link_local:
            raise ValueError(f"on {kind}: address {a} is a link-local address. A listener does not take one in this "
                             "version: give a global address of this computer, or no address to hear every one.")
    replay = os.environ.get("BOGO_REPLAY")
    if replay and not (Path(replay) / "listen" / f"{listener.file}.txt").is_file():
        # silence here would look like a quiet network (DESIGN.md 64.3)
        raise FileNotFoundError(f"on {kind}: the replay has no saved events. The file "
                                f"{Path(replay) / 'listen' / (listener.file + '.txt')} is missing. "
                                "Check the name of the folder given to --replay.")
    if not replay:
        if kind == "trap":
            listener.communities, listener.usm = _logins(listener.devices)
        for other in _LISTENERS:  # a UDP and a TCP port of one number are two ports (step 3b)
            if other.sock is not None and other.count.port == number and other.tcp == tcp:
                what = f"{other.kind} tcp" if tcp else other.kind
                raise RuntimeError(f"on {kind}: {'TCP ' if tcp else ''}port {number} is already used by `on {what}` in "
                                   "this program. Give one of them another port.")
        listener.sock, families = _bind(kind, number, address, tcp)
        if families == "IPv4 only" and address is None and listener.six:  # 91.20, 3a-2
            print(f"bogo: on {kind}: IPv6 is not available on this computer, so nothing from "
                  f"{', '.join(listener.six)} can arrive.", file=sys.stderr)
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
        listener.thread = threading.Thread(target=listener.stream if tcp else listener.receive, daemon=True)
        print(f"bogo: listening for {kind} on {'TCP' if tcp else 'UDP'} port {number}, {families}. "
              "If nothing arrives, check the firewall of this computer.", file=sys.stderr)
    _record(listener, f"listen {kind}{' tcp' if tcp else ''} port {number}")
    listener.thread.start()


def _logins(devices: dict[str, Device]) -> tuple[dict[str, str], traps.Usm]:
    """Read once at the start: the community each device must use in a version 2c trap, where a 2c login is
    stored for it, and the version 3 logins (91.20, P3-C2). A device with a version 3 login keeps sending
    version 2c traps that the address alone decides (P3-C11)."""
    from . import snmp

    found: dict[str, str] = {}
    usm = traps.Usm()
    for address, d in devices.items():
        try:
            login = snmp._snmp_login(d)
        except Exception:
            continue  # no login stored for it: the address alone decides
        if login.get("version") == "2c" and login.get("community"):
            found[address] = login["community"]
        elif login.get("version") == "3":
            usm.add(address, d.extra.get("snmp", "") or "default", login, d.name)  # the device, for R2
    return found, usm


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
           matching: str | None, address: IP | str | None = None, transport: str = "udp") -> bool:
    """The header of an `on` block calls this while its function is being made, so the function
    does not exist yet. It is looked up by its name when an event is handled. The first event can
    come before the name is there (a replay feeds at once): the handler then waits for it, and then
    for its class, which is bound only when the whole class body has run (DESIGN.md 91.20)."""
    def handle(e: Any) -> None:
        for _ in range(400):  # the name appears as soon as the header line has finished
            block = scope.get(name)
            if block is not None:
                while not _bound(block) and not _STOP.is_set():
                    time.sleep(0.005)  # the rest of the class body still runs
                block(e)
                return
            time.sleep(0.005)
        raise RuntimeError(f"the block of `on {kind}` was never made. This is a fault of Bogolang.")

    _open(kind, port, sources, matching, handle, address, transport)
    return True


def _bound(block: Any) -> bool:
    """Can the block be reached by its full name, so that its class, and every class around it, is bound? A block
    made while a function runs is: the classes around a function are bound before it runs."""
    path = str(block.__qualname__).split(".")
    if "<locals>" in path:
        return True
    space: Any = block.__globals__
    for part in path:
        space = (space if isinstance(space, dict) else vars(space)).get(part)
        if space is None:
            return False
    return space is block


def __bogo_on_syslog__(scope: dict[str, Any], name: str, port: int | None, sources: Source,
                       matching: str | None, address: IP | str | None = None, transport: str = "udp") -> bool:
    """`on syslog tcp port N ...` is written with transport "tcp" (91.20, step 3b)."""
    return _later("syslog", scope, name, port, sources, matching, address, transport)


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
