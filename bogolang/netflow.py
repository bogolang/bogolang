"""NetFlow 5, NetFlow 9 (RFC 3954), IPFIX (RFC 7011) and sFlow 5: the flow records of one UDP packet
(DESIGN.md 29.8; sFlow 91.20, P3-D1 to P3-D9).

Read here with struct. The `netflow` package was tried and not used: it reads any packet that
happens to be valid UTF-8 as hex text, keys templates by template id only, and fails on damage
with IndexError or its own KeyError. This module only decodes: the socket, the `from` filter
and the queue are elsewhere.

Templates are kept per exporter and per source id (v9) or observation domain (IPFIX). A packet
is read set by set, in order: a data set that comes before its template, even in the same
packet, is counted as unreadable. Damage is a ValueError for the whole packet. Templates read
before the damage in that packet are kept, because each one was whole.

An sFlow 5 datagram starts with the 32-bit number 5 (NetFlow 5 starts with the 16-bit 5, so the two
never meet). Each flow sample whose raw packet header holds an IPv4 or IPv6 packet gives one Flow, read
from the sampled header by capture._decode. Counter samples, other records and frames that are not IP
are skipped; every length and count is checked against the bytes received before it is used.
"""
from __future__ import annotations

import struct
from datetime import datetime, timedelta, timezone
from typing import Any

from bogolang.capture import _ETHERNET, _NAMES, Packet, _decode, _ip
from bogolang.device import _missing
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
_SFLOW = b"\0\0\0\5"
_U32 = struct.Struct("!I")
_I2 = struct.Struct("!II")
_I4 = struct.Struct("!IIII")
_SAMPLE = struct.Struct("!IIIIIII")         # flow sample (0,1): sequence, source, rate, pool, drops, input, output
_SAMPLE_X = struct.Struct("!IIIIIIIIII")    # expanded (0,3): sequence, source type and index, rate, pool, drops,
                                            # input format and value, output format and value
_LINKS = {1: _ETHERNET, 11: 101, 12: 101}   # header protocol -> link type of capture: Ethernet, raw IPv4, raw IPv6


class Flow:
    """One flow record, or one sampled packet of sFlow. A value the exporter did not send is None, 0 or an
    empty text. The size of the flow (the argument size) is read as .bytes, a Size. .sampling_rate is N when
    the exporter took one packet in N, 0 when it did not say: Bogolang does not multiply."""

    __slots__ = ("exporter", "src", "dst", "src_port", "dst_port", "protocol", "bytes", "packets",
                 "start", "end", "in_if", "out_if", "tos", "next_hop", "received", "sampling_rate")

    def __init__(self, exporter: IP, src: IP | None, dst: IP | None, src_port: int, dst_port: int,
                 protocol: str, size: Size, packets: int, start: Moment | None, end: Moment | None,
                 in_if: int, out_if: int, tos: int, next_hop: IP | None, received: Moment,
                 sampling_rate: int = 0) -> None:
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
        self.sampling_rate = sampling_rate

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
        sflow = data[:4] == _SFLOW
        if version not in (5, 9, 10) and not sflow:
            raise ValueError(f"The packet from {exporter} is not NetFlow 5, 9, IPFIX or sFlow 5.")
        if sflow:
            try:
                return _sflow(data, exporter, when), 0
            except (_Damage, struct.error, OverflowError, ValueError) as e:
                words = f": {e}" if isinstance(e, _Damage) else ""
                raise ValueError(f"The sFlow datagram from {exporter} is damaged{words}.") from None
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
    _, count, up, secs, nsecs, _, _, _, sampling = _V5_HEAD.unpack_from(data)
    rate = sampling & 0x3FFF  # the top 2 bits say the sampling mode, the other 14 the interval (P3-D4)
    if len(data) < _V5_HEAD.size + count * _V5_REC.size:
        raise _Damage(f"its count of {count} records does not fit the {len(data)} bytes received")
    clock = (up, secs * 10**6 + nsecs // 1000)
    flows = []
    for src, dst, hop, i, o, pkts, octets, first, last, sp, dp, _, proto, tos, _, _, _, _ in \
            _V5_REC.iter_unpack(data[_V5_HEAD.size:_V5_HEAD.size + count * _V5_REC.size]):
        flows.append(Flow(exporter, _ip(src), _ip(dst), sp, dp, _NAMES.get(proto, str(proto)),
                          Size(octets, "B"), pkts, _uptime(first, clock), _uptime(last, clock),
                          i, o, tos, _ip(hop), when, rate))
    return flows


def _part(data: bytes, at: int, n: int, what: str) -> tuple[bytes, int]:
    """The n bytes of `what` at `at`, and where the next part starts. Damage when they run past the data."""
    if n > len(data) - at:
        raise _Damage(f"{what} of {n} bytes runs past the {len(data)} bytes it is in")
    return data[at:at + n], at + n


def _count(n: int, data: bytes, at: int, what: str) -> int:
    """A count read from the packet, refused when its items (8 bytes at least each) cannot fit."""
    if n > (len(data) - at) // 8:
        raise _Damage(f"its count of {n} {what} does not fit the bytes received")
    return n


def _sflow(data: bytes, exporter: IP, when: Moment) -> list[Flow]:
    """An sFlow 5 datagram (91.20, P3-D1 to P3-D8): one Flow per flow sample (0,1) or expanded flow sample
    (0,3) whose raw packet header (0,1) holds an IPv4 or IPv6 packet. The agent address is read past, not
    used: .exporter is the UDP sender (P3-D6)."""
    kind = _I2.unpack_from(data)[1]
    if kind not in (0, 1, 2):
        raise _Damage(f"its agent address type {kind} is unknown")
    at = 8 + (0, 4, 16)[kind]  # past the agent address
    count = _I4.unpack_from(data, at)[3]  # after the sub-agent, the sequence and the uptime
    at += 16
    flows: list[Flow] = []
    for _ in range(_count(count, data, at, "samples")):
        fmt, n = _I2.unpack_from(data, at)
        body, at = _part(data, at + 8, n, "a sample")
        if fmt == 1:  # flow sample: the interface numbers carry their format in the top 2 bits
            _, _, rate, _, _, i, o = _SAMPLE.unpack_from(body)
            in_if, out_if, p = _face(i >> 30, i & 0x3FFFFFFF), _face(o >> 30, o & 0x3FFFFFFF), _SAMPLE.size
        elif fmt == 3:  # expanded flow sample: the formats in words of their own (from the sFlow text only)
            _, _, _, rate, _, _, fi, i, fo, o = _SAMPLE_X.unpack_from(body)
            in_if, out_if, p = _face(fi, i), _face(fo, o), _SAMPLE_X.size
        else:  # counter samples and other kinds: skipped by their length (P3-D3, P3-D7)
            continue
        flow = None
        records = _U32.unpack_from(body, p)[0]
        p += 4
        for _ in range(_count(records, body, p, "records")):
            rfmt, rn = _I2.unpack_from(body, p)
            record, p = _part(body, p + 8, rn, "a record")
            if rfmt == 1 and flow is None:  # one Flow per sample: a second raw header is passed over
                flow = _header(record, exporter, when, rate, in_if, out_if)
        if flow is not None:
            flows.append(flow)
    return flows


def _face(form: int, value: int) -> int:
    """An interface number of a flow sample: the SNMP number when its format is 0, else 0 (not one interface).
    0x3FFFFFFF is the sFlow mark of an interface that is not known."""
    return value if form == 0 and value != 0x3FFFFFFF else 0


def _header(record: bytes, exporter: IP, when: Moment, rate: int, in_if: int, out_if: int) -> Flow | None:
    """A raw packet header record: a Flow when the frame holds an IPv4 or IPv6 packet, else None (P3-D5)."""
    proto, frame, _, n = _I4.unpack_from(record)
    header, _ = _part(record, _I4.size, n, "a sampled header")
    link = _LINKS.get(proto)
    if link is None:  # another header protocol: skipped (P3-D7)
        return None
    try:
        import dpkt  # type: ignore[import-untyped]
    except ImportError:
        raise _missing("dpkt") from None
    p = Packet(when, Size(frame, "B"))
    try:
        net = _decode(dpkt, p, link, header)
    except Exception:  # dpkt refuses the frame: damage, never another error
        raise _Damage("a sampled header cannot be read") from None
    if net is None:  # not IPv4 or IPv6: no Flow, counted nowhere (P3-D5)
        return None
    # tos: the whole byte (P3-D4). The length of the IP packet, as NetFlow counts bytes (layer 3, fix round R1);
    # the frame length of the record when the header says 0 (an IPv4 length left to the card, an IPv6 jumbogram).
    if isinstance(net, dpkt.ip.IP):
        tos, length = net.tos, net.len
    else:
        tos, length = net.fc, net.plen + 40 if net.plen else 0
    return Flow(exporter, p.src, p.dst, p.src_port or 0, p.dst_port or 0, p.protocol,
                Size(length or frame, "B"), 1, None, None, in_if, out_if, tos, None, when, rate)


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
    """The flow as a JSON-safe dict, for a saved replay file. The sampling rate is written only when it was
    sent, so a flow with none is saved as 0.3.0 saved it."""
    def ip(a: IP | None) -> str | None:
        return None if a is None else str(a)
    d: dict[str, object] = {"exporter": str(f.exporter), "src": ip(f.src), "dst": ip(f.dst), "src_port": f.src_port,
         "dst_port": f.dst_port, "protocol": f.protocol, "bytes": int(f.bytes.value),
         "packets": f.packets, "start": _text(f.start), "end": _text(f.end), "in_if": f.in_if,
         "out_if": f.out_if, "tos": f.tos, "next_hop": ip(f.next_hop), "received": _text(f.received)}
    if f.sampling_rate:
        d["sampling_rate"] = f.sampling_rate
    return d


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
                ip("next_hop"), received, 0 if d.get("sampling_rate") is None else get("sampling_rate", int))
