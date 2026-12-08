"""NetFlow 5, NetFlow 9 (RFC 3954) and IPFIX (RFC 7011): the flow records of one UDP packet
(DESIGN.md 29.8).

Read here with struct. The `netflow` package was tried and not used: it reads any packet that
happens to be valid UTF-8 as hex text, keys templates by template id only, and fails on damage
with IndexError or its own KeyError. This module only decodes: the socket, the `from` filter
and the queue are elsewhere.

Templates are kept per exporter and per source id (v9) or observation domain (IPFIX). A packet
is read set by set, in order: a data set that comes before its template, even in the same
packet, is counted as unreadable. Damage is a ValueError for the whole packet. Templates read
before the damage in that packet are kept, because each one was whole.
"""
from __future__ import annotations

import struct
from datetime import datetime, timedelta, timezone
from typing import Any

from bogolang.capture import _NAMES, _ip
from bogolang.net import IP
from bogolang.reach import Moment
from bogolang.units import Size

__all__ = ["Flow"]

MAX_EXPORTERS = 4096  # exporters whose templates are kept
MAX_TEMPLATES = 512   # templates kept per exporter, all source ids and domains together
MAX_FIELDS = 512      # fields in one template

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_NTP = 2208988800  # seconds from 1900 to 1970
_V5_HEAD = struct.Struct("!HHIIIIBBH")
_V5_REC = struct.Struct("!4s4s4sHHIIIIHHxBBBHHBBxx")
_V9_HEAD = struct.Struct("!HHIIII")
_IPFIX_HEAD = struct.Struct("!HHIII")
_H2 = struct.Struct("!HH")
_H3 = struct.Struct("!HHH")
_ADDR = {8: 4, 12: 4, 15: 4, 27: 16, 28: 16, 62: 16}  # element -> its only readable length
_USED = set(_ADDR) | {1, 2, 4, 5, 7, 10, 11, 14, 21, 22, 23, 24, 85, 86, 150, 151, 152, 153, 154, 155}
_INT = {1: "B", 2: "H", 4: "I", 8: "Q"}
_VARIABLE = 65535
_SKIP = -1  # an enterprise field: skipped by its length


class Flow:
    """One flow record. A value the exporter did not send is None, 0 or an empty text.
    The size of the flow (the argument size) is read as .bytes, a Size."""

    __slots__ = ("exporter", "src", "dst", "src_port", "dst_port", "protocol", "bytes", "packets",
                 "start", "end", "in_if", "out_if", "tos", "next_hop", "received")

    def __init__(self, exporter: IP, src: IP | None, dst: IP | None, src_port: int, dst_port: int,
                 protocol: str, size: Size, packets: int, start: Moment | None, end: Moment | None,
                 in_if: int, out_if: int, tos: int, next_hop: IP | None, received: Moment) -> None:
        self.exporter = exporter
        self.src = src
        self.dst = dst
        self.src_port = src_port
        self.dst_port = dst_port
        self.protocol = protocol
        self.bytes = size
        self.packets = packets
        self.start = start
        self.end = end
        self.in_if = in_if
        self.out_if = out_if
        self.tos = tos
        self.next_hop = next_hop
        self.received = received

    def __repr__(self) -> str:
        def end(ip: IP | None, port: int) -> str:
            a = "?" if ip is None else f"[{ip}]" if ip.version == 6 else str(ip)
            return f"{a}:{port}"
        proto = f" {self.protocol}" if self.protocol else ""
        return (f"Flow({end(self.src, self.src_port)} > {end(self.dst, self.dst_port)}{proto}"
                f" {self.bytes} {self.packets} packets, from {self.exporter})")


class _Template:
    """One data template, with one struct for its records when no field has a variable length."""

    __slots__ = ("fields", "keys", "odd", "struct", "size")

    def __init__(self, fields: list[tuple[int, int]]) -> None:
        self.fields = fields  # (element, length); element _SKIP for an enterprise field
        keys: list[int] = []
        self.odd: list[int] = []  # used numbers of an unusual length: read from bytes
        fmt, size, variable = "!", 0, False
        for eid, n in fields:
            if n == _VARIABLE:
                variable, size = True, size + 1
                continue
            size += n
            if eid in _ADDR and n == _ADDR[eid]:
                fmt += f"{n}s"
            elif eid in _USED and eid not in _ADDR:
                fmt += _INT.get(n, f"{n}s")
                if n not in _INT:
                    self.odd.append(eid)
            else:
                fmt += f"{n}x"
                continue
            keys.append(eid)
        self.keys = keys
        self.size = size  # for a template with variable fields, the smallest record
        self.struct = None if variable else struct.Struct(fmt)


_Store = dict[tuple[int, int, int], _Template | None]  # (version, domain, template id); None for an option template


class Decoder:
    """Keeps the templates it has seen, per exporter and per source id (v9) or observation domain (IPFIX)."""

    def __init__(self) -> None:
        self._kept: dict[IP, _Store] = {}

    def decode(self, data: bytes, exporter: IP, received: datetime) -> tuple[list[Flow], int]:
        """One UDP packet. Gives the flow records read, and the number of data sets that could not
        be read because their template has not arrived yet."""
        when = Moment(received)
        version = int.from_bytes(data[:2]) if len(data) >= 2 else 0
        if version not in (5, 9, 10):
            raise ValueError(f"The packet from {exporter} is not NetFlow 5, 9 or IPFIX.")
        try:
            if version == 5:
                return _v5(data, exporter, when), 0
            if version == 9:
                if len(data) < _V9_HEAD.size:
                    raise _Damage("its header is cut short")
                _, _, up, secs, _, domain = _V9_HEAD.unpack_from(data)
                return self._sets(data, _V9_HEAD.size, len(data), 9, domain, exporter, when, (up, secs * 10**6))
            if len(data) < _IPFIX_HEAD.size:
                raise _Damage("its header is cut short")
            _, length, _, _, domain = _IPFIX_HEAD.unpack_from(data)
            if not _IPFIX_HEAD.size <= length <= len(data):
                raise _Damage(f"its length of {length} bytes does not fit the {len(data)} received")
            return self._sets(data, _IPFIX_HEAD.size, length, 10, domain, exporter, when, None)
        except _Damage as e:
            raise ValueError(f"The NetFlow packet from {exporter} is damaged: {e}.") from None
        except (struct.error, OverflowError, ValueError):  # a check missed above: still one plain error
            raise ValueError(f"The NetFlow packet from {exporter} is damaged.") from None

    def _sets(self, data: bytes, at: int, end: int, version: int, domain: int, exporter: IP,
              when: Moment, clock: tuple[int, int] | None) -> tuple[list[Flow], int]:
        flows: list[Flow] = []
        unread = 0
        tpl, opt = (0, 1) if version == 9 else (2, 3)
        while at < end:
            if end - at < 4:
                raise _Damage("a set header is cut short")
            sid, n = _H2.unpack_from(data, at)
            if n < 4 or at + n > end:
                raise _Damage(f"a set length of {n} bytes does not fit")
            p, stop, at = at + 4, at + n, at + n
            if sid in (tpl, opt):
                self._templates(data, p, stop, version, domain, exporter, sid == opt)
                continue
            if sid < 256:  # a reserved set id: skipped
                continue
            store = self._kept.get(exporter)
            key = (version, domain, sid)
            if store is None or key not in store:
                unread += 1
                continue
            t = store[key]
            if t is None:  # option data: not flows
                continue
            if t.struct is not None:
                count = (stop - p) // t.size  # what is left after the records is padding
                for vals in t.struct.iter_unpack(data[p:p + count * t.size]):
                    r = dict(zip(t.keys, vals))
                    for k in t.odd:
                        r[k] = int.from_bytes(r[k])
                    flows.append(_flow(r, exporter, when, clock))
            else:
                while stop - p >= t.size:
                    r, p = _variable(t, data, p, stop)
                    flows.append(_flow(r, exporter, when, clock))
        return flows, unread

    def _templates(self, data: bytes, p: int, stop: int, version: int, domain: int, exporter: IP,
                   option: bool) -> None:
        sid = (1 if option else 0) if version == 9 else (3 if option else 2)
        while stop - p >= (6 if option and version == 9 else 4):
            scope = 0
            if option and version == 9:
                tid, scope_len, opt_len = _H3.unpack_from(data, p)
                p += 6
                if (scope_len + opt_len) % 4 or not scope_len + opt_len:
                    raise _Damage(f"option template {tid} has field lengths that do not fit")
                count = (scope_len + opt_len) // 4
            else:
                tid, count = _H2.unpack_from(data, p)
                p += 4
                if version == 10 and count == 0:  # withdrawal
                    self._withdraw(exporter, domain, tid, sid, option)
                    continue
                if option:
                    if stop - p < 2:
                        raise _Damage(f"option template {tid} is cut short")
                    scope = int.from_bytes(data[p:p + 2])
                    p += 2
                    if not 1 <= scope <= count:
                        raise _Damage(f"option template {tid} has a scope count that does not fit")
            if tid < 256:
                raise _Damage(f"template id {tid} is under 256")
            if count == 0:
                raise _Damage(f"template {tid} has no fields")
            if count > MAX_FIELDS:
                raise _Damage(f"template {tid} has {count} fields, more than the {MAX_FIELDS} kept")
            fields: list[tuple[int, int]] = []
            for _ in range(count):
                if stop - p < 4:
                    raise _Damage(f"template {tid} runs past its set")
                eid, n = _H2.unpack_from(data, p)
                p += 4
                if version == 10 and eid & 0x8000:
                    if stop - p < 4:
                        raise _Damage(f"template {tid} runs past its set")
                    eid, p = _SKIP, p + 4
                if version == 9 and n == _VARIABLE:
                    raise _Damage(f"template {tid} has a variable length, which NetFlow 9 does not allow")
                fields.append((eid, n))
            t = None if option else _Template(fields)
            if t is not None and t.size == 0:
                raise _Damage(f"template {tid} has records of no length")
            self._keep(exporter, (version, domain, tid), t)

    def _keep(self, exporter: IP, key: tuple[int, int, int], t: _Template | None) -> None:
        store = self._kept.get(exporter)
        if store is None:
            if len(self._kept) >= MAX_EXPORTERS:
                raise _Damage(f"Bogolang keeps the templates of at most {MAX_EXPORTERS} exporters")
            store = self._kept[exporter] = {}
        if key not in store and len(store) >= MAX_TEMPLATES:
            raise _Damage(f"Bogolang keeps at most {MAX_TEMPLATES} templates per exporter")
        store[key] = t  # a template sent again replaces the old one

    def _withdraw(self, exporter: IP, domain: int, tid: int, sid: int, option: bool) -> None:
        store = self._kept.get(exporter, {})
        if tid == sid:  # every template of this kind in this domain
            for key in [k for k, t in store.items() if k[:2] == (10, domain) and (t is None) == option]:
                del store[key]
        elif tid >= 256:
            store.pop((10, domain, tid), None)
        else:
            raise _Damage(f"template id {tid} is under 256")


class _Damage(Exception):
    pass


def _v5(data: bytes, exporter: IP, when: Moment) -> list[Flow]:
    if len(data) < _V5_HEAD.size:
        raise _Damage("its header is cut short")
    _, count, up, secs, nsecs, _, _, _, _ = _V5_HEAD.unpack_from(data)
    if len(data) < _V5_HEAD.size + count * _V5_REC.size:
        raise _Damage(f"its count of {count} records does not fit the {len(data)} bytes received")
    clock = (up, secs * 10**6 + nsecs // 1000)
    flows = []
    for src, dst, hop, i, o, pkts, octets, first, last, sp, dp, _, proto, tos, _, _, _, _ in \
            _V5_REC.iter_unpack(data[_V5_HEAD.size:_V5_HEAD.size + count * _V5_REC.size]):
        flows.append(Flow(exporter, _ip(src), _ip(dst), sp, dp, _NAMES.get(proto, str(proto)),
                          Size(octets, "B"), pkts, _uptime(first, clock), _uptime(last, clock),
                          i, o, tos, _ip(hop), when))
    return flows


def _variable(t: _Template, data: bytes, p: int, stop: int) -> tuple[dict[int, Any], int]:
    r: dict[int, Any] = {}
    for eid, n in t.fields:
        if n == _VARIABLE:
            if p >= stop:
                raise _Damage("a record runs past its set")
            n, p = data[p], p + 1
            if n == 255:
                if stop - p < 2:
                    raise _Damage("a record runs past its set")
                n, p = int.from_bytes(data[p:p + 2]), p + 2
        if stop - p < n:
            raise _Damage("a record runs past its set")
        if eid in _ADDR:
            if n == _ADDR[eid]:
                r[eid] = data[p:p + n]
        elif eid in _USED:
            r[eid] = int.from_bytes(data[p:p + n])
        p += n
    return r, p


def _flow(r: dict[int, Any], exporter: IP, when: Moment, clock: tuple[int, int] | None) -> Flow:
    g = r.get
    proto = g(4)
    return Flow(exporter, _addr(r, 8, 27), _addr(r, 12, 28), g(7, 0), g(11, 0),
                "" if proto is None else _NAMES.get(proto, str(proto)),
                Size(_first(r, 1, 85, 23), "B"), _first(r, 2, 86, 24),
                _time(r, 152, 150, 154, 22, clock), _time(r, 153, 151, 155, 21, clock),
                g(10, 0), g(14, 0), g(5, 0), _addr(r, 15, 62), when)


def _addr(r: dict[int, Any], v4: int, v6: int) -> IP | None:
    raw = r.get(v4)
    if raw is None:
        raw = r.get(v6)
    return None if raw is None else _ip(raw)


def _first(r: dict[int, Any], *keys: int) -> int:
    for k in keys:
        if k in r:
            return int(r[k])
    return 0


def _time(r: dict[int, Any], ms: int, s: int, ntp: int, rel: int, clock: tuple[int, int] | None) -> Moment | None:
    if ms in r:
        us = r[ms] * 1000
    elif s in r:
        us = r[s] * 10**6
    elif ntp in r:  # dateTimeMicroseconds: NTP form, seconds since 1900 and a binary fraction
        us = ((r[ntp] >> 32) - _NTP) * 10**6 + ((r[ntp] & 0xFFFFFFFF) * 10**6 >> 32)
    elif rel in r and clock is not None:
        return _uptime(r[rel], clock)
    else:
        return None
    return Moment(_EPOCH + timedelta(microseconds=us))


def _uptime(ms: int, clock: tuple[int, int]) -> Moment:
    """A time in milliseconds of the exporter's uptime, placed by the header (uptime, microseconds since 1970).
    The uptime counter turns over after 49.7 days: the age is read modulo 2**32."""
    up, now = clock
    return Moment(_EPOCH + timedelta(microseconds=now - ((up - ms) & 0xFFFFFFFF) * 1000))


def _text(m: Moment | None) -> str | None:
    return None if m is None else m.to_python().isoformat()


def dump(f: Flow) -> dict[str, object]:
    """The flow as a JSON-safe dict, for a saved replay file."""
    def ip(a: IP | None) -> str | None:
        return None if a is None else str(a)
    return {"exporter": str(f.exporter), "src": ip(f.src), "dst": ip(f.dst), "src_port": f.src_port,
            "dst_port": f.dst_port, "protocol": f.protocol, "bytes": int(f.bytes.value),
            "packets": f.packets, "start": _text(f.start), "end": _text(f.end), "in_if": f.in_if,
            "out_if": f.out_if, "tos": f.tos, "next_hop": ip(f.next_hop), "received": _text(f.received)}


def load(d: dict[str, object]) -> Flow:
    """The reverse of dump. ValueError when the dict is damaged."""
    def get(key: str, kind: type, empty: bool = False) -> Any:
        v = d.get(key)
        if v is None and empty:
            return None
        if not isinstance(v, kind) or isinstance(v, bool):
            raise ValueError(f"A saved flow is damaged: its {key} is missing or of the wrong kind.")
        return v

    def ip(key: str, empty: bool = True) -> IP | None:
        v = get(key, str, empty)
        try:
            return None if v is None else IP(v)
        except ValueError:
            raise ValueError(f"A saved flow is damaged: its {key} is not an address.") from None

    def moment(key: str, empty: bool = True) -> Moment | None:
        v = get(key, str, empty)
        try:
            return None if v is None else Moment(datetime.fromisoformat(v))
        except ValueError:
            raise ValueError(f"A saved flow is damaged: its {key} is not a time with a zone.") from None

    exporter, received = ip("exporter", False), moment("received", False)
    assert exporter is not None and received is not None
    return Flow(exporter, ip("src"), ip("dst"), get("src_port", int), get("dst_port", int),
                get("protocol", str), Size(get("bytes", int), "B"), get("packets", int),
                moment("start"), moment("end"), get("in_if", int), get("out_if", int), get("tos", int),
                ip("next_hop"), received)
