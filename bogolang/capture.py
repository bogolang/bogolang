"""Capture files (DESIGN.md 29.9): the packets of a .pcap or .pcapng file, headers only.

The file formats are read here with struct, because dpkt's readers drop the length on the
wire. dpkt decodes the headers and is loaded only when a file is read. A packet that cannot
be decoded keeps its time and length, with the other values empty: reading never stops on
one bad packet. A record cut short at the end of the file ends the reading quietly.
"""
from __future__ import annotations

import socket
import struct
from functools import lru_cache
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import IO, Any

from bogolang.device import _missing
from bogolang.net import IP, MAC
from bogolang.reach import Moment
from bogolang.units import Size

__all__ = ["Packet", "read_capture", "each_packet"]

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_PCAP = {  # magic -> (byte order, units per second)
    b"\xd4\xc3\xb2\xa1": ("<", 10**6), b"\xa1\xb2\xc3\xd4": (">", 10**6),
    b"\x4d\x3c\xb2\xa1": ("<", 10**9), b"\xa1\xb2\x3c\x4d": (">", 10**9),
}
_SHB = b"\x0a\x0d\x0d\x0a"
_BOM = {b"\x4d\x3c\x2b\x1a": "<", b"\x1a\x2b\x3c\x4d": ">"}
_BIGGEST = 1 << 24  # a record longer than this is damage, not a packet: the reading stops there
_ETHERNET, _SLL, _SLL2 = 1, 113, 276
_RAW = {12, 14, 101, 228, 229}
_NAMES = {1: "icmp", 6: "tcp", 17: "udp", 58: "icmp6"}
_FLAGS = ((1, "F"), (2, "S"), (4, "R"), (8, "P"), (16, "A"), (32, "U"))

_Record = tuple[int, int, bytes, int]  # link type, microseconds since 1970, bytes kept, length on the wire


class Packet:
    """One packet of a capture file. Values the packet does not carry are None or empty."""

    __slots__ = ("time", "length", "src_mac", "dst_mac", "vlan", "src", "dst", "protocol",
                 "src_port", "dst_port", "flags", "dscp", "ttl", "payload_size")

    def __init__(self, time: Moment, length: Size) -> None:
        self.time = time
        self.length = length
        self.src_mac: MAC | None = None
        self.dst_mac: MAC | None = None
        self.vlan: int | None = None
        self.src: IP | None = None
        self.dst: IP | None = None
        self.protocol = ""
        self.src_port: int | None = None
        self.dst_port: int | None = None
        self.flags = ""
        self.dscp: int | None = None
        self.ttl: int | None = None
        self.payload_size = Size(0, "B")

    def __repr__(self) -> str:
        def end(ip: IP | None, port: int | None) -> str:
            a = "?" if ip is None else f"[{ip}]" if ip.version == 6 and port is not None else str(ip)
            return a if port is None else f"{a}:{port}"
        text = f"{self.time.to_python():%Y-%m-%d %H:%M:%S.%f} UTC"
        if self.src is not None or self.dst is not None:
            text += f" {end(self.src, self.src_port)} > {end(self.dst, self.dst_port)}"
        for part in (self.protocol, self.flags):
            if part:
                text += f" {part}"
        return f"Packet({text} {self.length})"


def read_capture(path: str, limit: int = 0) -> list[Packet]:
    """The packets of a .pcap or .pcapng file: all of them, or the first `limit`."""
    if limit < 0:
        raise ValueError(f"limit must be 0 (the whole file) or more, not {limit}.")
    out: list[Packet] = []
    for p in each_packet(path):
        out.append(p)
        if len(out) == limit:
            break
    return out


def each_packet(path: str) -> Iterator[Packet]:
    """The packets of a .pcap or .pcapng file one by one, read as they come."""
    try:
        import dpkt  # type: ignore[import-untyped]
    except ImportError:
        raise _missing("dpkt") from None
    try:
        f = open(path, "rb")
    except FileNotFoundError:
        raise FileNotFoundError(f"There is no capture file at {path}.") from None
    head = f.read(24)
    f.seek(0)
    if len(head) == 24 and head[:4] in _PCAP:
        return _packets(dpkt, f, _pcap(f))
    if len(head) >= 12 and head[:4] == _SHB and head[8:12] in _BOM:
        return _packets(dpkt, f, _pcapng(f))
    f.close()
    raise ValueError(f"{path} is not a capture file. Bogolang reads .pcap and .pcapng files.")


def _packets(dpkt: Any, f: IO[bytes], records: Iterator[_Record]) -> Iterator[Packet]:
    with f:
        for link, us, data, wire in records:
            p = Packet(Moment(_EPOCH + timedelta(microseconds=us)), Size(wire, "B"))
            try:
                _decode(dpkt, p, link, data)
            except Exception:  # one bad packet: keep its time and length only
                p = Packet(p.time, p.length)
            yield p


def _pcap(f: IO[bytes]) -> Iterator[_Record]:
    head = f.read(24)
    order, units = _PCAP[head[:4]]
    link = struct.unpack(order + "I", head[20:24])[0] & 0x0FFFFFFF  # the top bits may carry FCS details
    rec = struct.Struct(order + "IIII")
    while True:
        h = f.read(16)
        if len(h) < 16:
            return
        sec, frac, kept, wire = rec.unpack(h)
        if kept > _BIGGEST:
            return
        data = f.read(kept)
        if len(data) < kept:
            return
        yield link, sec * 10**6 + frac * 10**6 // units, data, wire


def _pcapng(f: IO[bytes]) -> Iterator[_Record]:
    order = "<"
    faces: list[tuple[int, int, int]] = []  # per interface: link type, units per second, offset in seconds
    while True:
        h = f.read(8)
        if len(h) < 8:
            return
        if h[:4] == _SHB:  # a new section: its own byte order and interfaces
            bom = f.read(4)
            if bom not in _BOM:
                return
            order, faces = _BOM[bom], []
            size = struct.unpack(order + "I", h[4:])[0]
            if not 12 <= size <= _BIGGEST or len(f.read(size - 12)) < size - 12:
                return
            continue
        kind, size = struct.unpack(order + "II", h)
        if not 12 <= size <= _BIGGEST:
            return
        body = f.read(size - 8)
        if len(body) < size - 8:
            return
        if kind == 1:  # interface description
            faces.append((struct.unpack_from(order + "H", body)[0], *_face_options(body, order)))
        elif kind == 6 and len(body) >= 24:  # enhanced packet
            face, high, low, kept, wire = struct.unpack_from(order + "5I", body)
            if face < len(faces):
                link, units, offset = faces[face]
                yield link, ((high << 32) | low) * 10**6 // units + offset * 10**6, body[20:20 + kept], wire
        # other blocks (statistics, names, the old packet block, the simple packet block) are skipped


def _face_options(body: bytes, order: str) -> tuple[int, int]:
    units, offset, at = 10**6, 0, 8
    while at + 4 <= len(body) - 4:  # the last 4 bytes repeat the block length
        code, n = struct.unpack_from(order + "HH", body, at)
        if code == 0:
            break
        value = body[at + 4:at + 4 + n]
        if code == 9 and n >= 1:  # time resolution
            units = 2 ** (value[0] & 0x7F) if value[0] & 0x80 else 10 ** value[0]
        elif code == 14 and n == 8:  # time offset in seconds
            offset = struct.unpack(order + "q", value)[0]
        at += 4 + (n + 3) // 4 * 4
    return units, offset


@lru_cache(maxsize=4096)  # IP and MAC never change, and a capture repeats its addresses
def _ip(raw: bytes) -> IP:
    return IP(socket.inet_ntop(socket.AF_INET6 if len(raw) == 16 else socket.AF_INET, raw))


@lru_cache(maxsize=4096)
def _mac(raw: bytes) -> MAC:
    return MAC(raw.hex(":"))


def _decode(dpkt: Any, p: Packet, link: int, data: bytes) -> Any:
    """Fills `p` from one frame. Gives the IPv4 or IPv6 header object of dpkt, or None for any other frame."""
    if link == _ETHERNET:
        eth = dpkt.ethernet.Ethernet(data)
        p.src_mac, p.dst_mac = _mac(eth.src), _mac(eth.dst)
        tags = getattr(eth, "vlan_tags", None)
        if tags:
            p.vlan = tags[0].id
        net = eth.data
    elif link in (_SLL, _SLL2):
        cooked = (dpkt.sll.SLL if link == _SLL else dpkt.sll2.SLL2)(data)
        if cooked.hlen == 6:  # the one address a cooked header keeps is the sender's
            p.src_mac = _mac(cooked.hdr[:6])
        net = cooked.data
    elif link in _RAW and data:
        net = (dpkt.ip6.IP6 if data[0] >> 4 == 6 else dpkt.ip.IP)(data)
    else:
        return None
    if isinstance(net, dpkt.arp.ARP):
        p.protocol = "arp"
        if net.pln == 4:
            p.src, p.dst = _ip(net.spa), _ip(net.tpa)
        return None
    if isinstance(net, dpkt.ip.IP):
        inside: int | None = net.len - net.hl * 4 if net.len else None
        p.dscp, p.ttl = net.tos >> 2, net.ttl
    elif isinstance(net, dpkt.ip6.IP6):
        extra = sum(x.length for x in net.all_extension_headers)
        inside = net.plen - extra if net.plen else None
        p.dscp, p.ttl = (net.fc >> 2) & 0x3F, net.hlim
    else:
        return None
    p.src, p.dst = _ip(net.src), _ip(net.dst)
    p.protocol = _NAMES.get(net.p, str(net.p))
    l4 = net.data
    if isinstance(l4, (dpkt.tcp.TCP, dpkt.udp.UDP)):
        p.src_port, p.dst_port = l4.sport, l4.dport
        header = l4.off * 4 if isinstance(l4, dpkt.tcp.TCP) else 8
        if isinstance(l4, dpkt.tcp.TCP):
            p.flags = "".join(c for bit, c in _FLAGS if l4.flags & bit)
        size = inside - header if inside is not None else len(l4.data)
    else:  # another protocol, a later fragment, or a TCP or UDP header the capture cut off
        size = inside if inside is not None else len(l4) if isinstance(l4, bytes) else len(bytes(l4))
    p.payload_size = Size(max(size, 0), "B")
    return net
