"""Capture files (DESIGN.md 29.9). Every file is built here with struct: no real traffic."""
from __future__ import annotations

import socket
import struct
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from bogolang.capture import Packet, each_packet, read_capture
from bogolang.net import IP, MAC

M1, M2 = bytes.fromhex("00005e005301"), bytes.fromhex("00005e005302")
A, B = "192.0.2.10", "198.51.100.20"
A6, B6 = "2001:db8::1", "2001:db8::2"
T0 = 1_700_000_000  # 2023-11-14 22:13:20 UTC


# ---- packet builders -------------------------------------------------------------------------

def eth(payload: bytes, etype: int = 0x0800, tags: tuple[int, ...] = ()) -> bytes:
    out = M2 + M1
    for i, vid in enumerate(tags):
        out += struct.pack(">HH", 0x88A8 if i == 0 and len(tags) > 1 else 0x8100, vid)
    return out + struct.pack(">H", etype) + payload


def tcp(sport: int, dport: int, flags: int, data: bytes = b"", opts: bytes = b"") -> bytes:
    off = (20 + len(opts)) // 4
    return struct.pack(">HHIIBBHHH", sport, dport, 1, 0, off << 4, flags, 1000, 0, 0) + opts + data


def udp(sport: int, dport: int, data: bytes = b"") -> bytes:
    return struct.pack(">HHHH", sport, dport, 8 + len(data), 0) + data


def ipv4(proto: int, payload: bytes, src: str = A, dst: str = B, tos: int = 0, ttl: int = 64,
         frag: int = 0, total: int | None = None) -> bytes:
    n = 20 + len(payload) if total is None else total
    return struct.pack(">BBHHHBBH4s4s", 0x45, tos, n, 1, frag, ttl, proto, 0,
                       socket.inet_aton(src), socket.inet_aton(dst)) + payload


def ipv6(nxt: int, payload: bytes, tc: int = 0, hlim: int = 64, plen: int | None = None) -> bytes:
    n = len(payload) if plen is None else plen
    return struct.pack(">IHBB16s16s", (6 << 28) | (tc << 20), n, nxt, hlim,
                       socket.inet_pton(socket.AF_INET6, A6), socket.inet_pton(socket.AF_INET6, B6)) + payload


def arp() -> bytes:
    return struct.pack(">HHBBH6s4s6s4s", 1, 0x0800, 6, 4, 1, M1, socket.inet_aton(A), b"\0" * 6, socket.inet_aton(B))


# ---- file builders ---------------------------------------------------------------------------

Rec = tuple[float, bytes] | tuple[float, bytes, int]  # time, bytes kept, optional length on the wire


def pcap(path: Path, recs: list[Rec], link: int = 1, order: str = "<", nano: bool = False) -> Path:
    units = 10**9 if nano else 10**6
    out = [struct.pack(order + "IHHiIII", 0xA1B23C4D if nano else 0xA1B2C3D4, 2, 4, 0, 0, 65535, link)]
    for r in recs:
        t, data, wire = r[0], r[1], (r[2] if len(r) == 3 else len(r[1]))  # type: ignore[misc]
        sec = int(t)
        out += [struct.pack(order + "IIII", sec, round((t - sec) * units), len(data), wire), data]
    path.write_bytes(b"".join(out))
    return path


def block(kind: int, body: bytes, order: str = "<") -> bytes:
    body += b"\0" * (-len(body) % 4)
    n = len(body) + 12
    return struct.pack(order + "II", kind, n) + body + struct.pack(order + "I", n)


def shb(order: str = "<") -> bytes:
    return block(0x0A0D0D0A, struct.pack(order + "IHHq", 0x1A2B3C4D, 1, 0, -1), order)


def idb(link: int, tsresol: int | None = None, tsoffset: int | None = None, order: str = "<") -> bytes:
    opts = b""
    if tsresol is not None:
        opts += struct.pack(order + "HHB3x", 9, 1, tsresol)
    if tsoffset is not None:
        opts += struct.pack(order + "HHq", 14, 8, tsoffset)
    if opts:
        opts += struct.pack(order + "HH", 0, 0)
    return block(1, struct.pack(order + "HHI", link, 0, 65535) + opts, order)


def epb(face: int, units: int, data: bytes, wire: int | None = None, order: str = "<") -> bytes:
    w = len(data) if wire is None else wire
    return block(6, struct.pack(order + "5I", face, units >> 32, units & 0xFFFFFFFF, len(data), w) + data, order)


SYNACK = eth(ipv4(6, tcp(1234, 80, 0x12, b"hello"), tos=46 << 2, ttl=63))


# ---- the fields ------------------------------------------------------------------------------

def test_tcp_over_ethernet(tmp_path: Path) -> None:
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0 + 0.25, SYNACK)])))
    assert isinstance(p, Packet)
    assert p.time.to_python() == datetime(2023, 11, 14, 22, 13, 20, 250000, tzinfo=timezone.utc)
    assert p.length.to("B") == len(SYNACK)
    assert p.src_mac == MAC("00:00:5e:00:53:01") and p.dst_mac == MAC("00:00:5e:00:53:02")
    assert p.vlan is None
    assert p.src == IP(A) and p.dst == IP(B)
    assert p.protocol == "tcp" and p.src_port == 1234 and p.dst_port == 80
    assert p.flags == "SA" and p.dscp == 46 and p.ttl == 63
    assert p.payload_size.to("B") == 5


def test_all_tcp_flags_in_fixed_order(tmp_path: Path) -> None:
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, eth(ipv4(6, tcp(1, 2, 0x3F))))])))
    assert p.flags == "FSRPAU"


def test_tcp_options_are_not_payload(tmp_path: Path) -> None:
    seg = tcp(1, 2, 0x02, b"abc", opts=b"\x02\x04\x05\xb4" + b"\x01" * 4)
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, eth(ipv4(6, seg)))])))
    assert p.payload_size.to("B") == 3


def test_ethernet_padding_is_not_payload(tmp_path: Path) -> None:
    frame = eth(ipv4(17, udp(5000, 53, b"xy")))
    frame += b"\0" * (60 - len(frame))
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, frame)])))
    assert p.length.to("B") == 60 and p.protocol == "udp" and p.payload_size.to("B") == 2


def test_cut_short_packet_keeps_wire_length_and_payload(tmp_path: Path) -> None:
    full = eth(ipv4(6, tcp(40000, 443, 0x10, b"z" * 1460)))
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, full[:54], len(full))])))
    assert p.length.to("B") == 1514
    assert p.dst_port == 443 and p.flags == "A"
    assert p.payload_size.to("B") == 1460


def test_first_vlan_tag(tmp_path: Path) -> None:
    one = eth(ipv4(17, udp(1, 2)), tags=(100,))
    two = eth(ipv4(17, udp(1, 2)), tags=(200, 30))
    p, q = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, one), (T0, two)])))
    assert p.vlan == 100 and p.dst == IP(B) and p.dst_port == 2
    assert q.vlan == 200 and q.src == IP(A)


def test_ipv6_udp_with_extension_header(tmp_path: Path) -> None:
    hop = bytes([17, 0]) + b"\x01\x04\0\0\0\0"  # hop-by-hop, next header UDP, 8 bytes
    frame = eth(ipv6(0, hop + udp(5060, 5060, b"x" * 10), tc=34 << 2, hlim=7), etype=0x86DD)
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, frame)])))
    assert p.src == IP(A6) and p.dst == IP(B6)
    assert p.protocol == "udp" and p.src_port == 5060 and p.dst_port == 5060
    assert p.dscp == 34 and p.ttl == 7 and p.payload_size.to("B") == 10


def test_ipv6_tcp_cut_short(tmp_path: Path) -> None:
    full = eth(ipv6(6, tcp(1, 22, 0x18, b"q" * 1000)), etype=0x86DD)
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, full[:74], len(full))])))
    assert p.protocol == "tcp" and p.flags == "PA" and p.payload_size.to("B") == 1000


def test_arp(tmp_path: Path) -> None:
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, eth(arp(), etype=0x0806))])))
    assert p.protocol == "arp" and p.src == IP(A) and p.dst == IP(B)
    assert p.src_mac == MAC("00:00:5e:00:53:01")
    assert p.src_port is None and p.ttl is None and p.payload_size.to("B") == 0


def test_icmp_and_other_protocols(tmp_path: Path) -> None:
    ping = eth(ipv4(1, struct.pack(">BBHHH", 8, 0, 0, 1, 1) + b"p" * 32))
    gre = eth(ipv4(47, b"\0\0\x08\0" + b"g" * 20))
    p, q = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, ping), (T0, gre)])))
    assert p.protocol == "icmp" and p.src_port is None and p.flags == "" and p.payload_size.to("B") == 40
    assert q.protocol == "47" and q.payload_size.to("B") == 24


def test_icmp_of_ipv6_has_its_own_name(tmp_path: Path) -> None:
    ping6 = eth(ipv6(58, struct.pack(">BBHHH", 128, 0, 0, 1, 1) + b"p" * 8), etype=0x86DD)
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, ping6)])))
    assert p.protocol == "icmp6" and p.src_port is None


def test_later_fragment_has_no_ports(tmp_path: Path) -> None:
    frag = eth(ipv4(17, b"f" * 100, frag=185))  # offset 185 * 8 bytes
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, frag)])))
    assert p.protocol == "udp" and p.src_port is None and p.payload_size.to("B") == 100


def test_ethernet_without_ip(tmp_path: Path) -> None:
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, eth(b"\0" * 46, etype=0x88CC))])))
    assert p.src_mac == MAC("00:00:5e:00:53:01")
    assert p.protocol == "" and p.src is None and p.dscp is None and p.payload_size.to("B") == 0


# ---- link types ------------------------------------------------------------------------------

@pytest.mark.parametrize("link", [101, 228, 229, 12])
def test_raw_ip(tmp_path: Path, link: int) -> None:
    pkt = ipv6(17, udp(1, 2, b"abc")) if link == 229 else ipv4(17, udp(1, 2, b"abc"))
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, pkt)], link=link)))
    assert p.src_mac is None and p.dst_port == 2 and p.payload_size.to("B") == 3
    assert p.src == (IP(A6) if link == 229 else IP(A))


def test_linux_cooked(tmp_path: Path) -> None:
    v1 = struct.pack(">HHH8sH", 0, 1, 6, M1 + b"\0\0", 0x0800) + ipv4(6, tcp(1, 2, 0x02))
    v2 = struct.pack(">HHiHBB8s", 0x86DD, 0, 1, 1, 0, 6, M1 + b"\0\0") + ipv6(17, udp(3, 4))
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, v1)], link=113)))
    [q] = read_capture(str(pcap(tmp_path / "b.pcap", [(T0, v2)], link=276)))
    assert p.src_mac == MAC("00:00:5e:00:53:01") and p.dst_mac is None and p.flags == "S"
    assert q.src == IP(A6) and q.dst_port == 4


def test_other_link_type_keeps_time_and_length(tmp_path: Path) -> None:
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0 + 1, SYNACK)], link=105)))
    assert p.time.to_python().second == 21 and p.length.to("B") == len(SYNACK)
    assert p.src is None and p.src_mac is None and p.protocol == "" and p.payload_size.to("B") == 0


def test_bad_packet_does_not_stop_the_reading(tmp_path: Path) -> None:
    bad = M2[:5]  # not even an Ethernet header
    half = eth(b"\x45\x00")  # an IPv4 header of two bytes: the Ethernet part is still read
    p, q, r = read_capture(str(pcap(tmp_path / "a.pcap", [(T0, bad), (T0, half), (T0 + 2, SYNACK)])))
    assert p.length.to("B") == 5 and p.src_mac is None and p.protocol == "" and p.src is None
    assert q.src_mac == MAC("00:00:5e:00:53:01") and q.src is None and q.protocol == ""
    assert r.dst_port == 80


# ---- file formats ----------------------------------------------------------------------------

def test_big_endian_and_nanosecond_pcap(tmp_path: Path) -> None:
    [p] = read_capture(str(pcap(tmp_path / "a.pcap", [(T0 + 0.000001, SYNACK)], order=">")))
    [q] = read_capture(str(pcap(tmp_path / "b.pcap", [(T0 + 0.123456789, SYNACK)], nano=True)))
    assert p.time.to_python().microsecond == 1 and p.dst_port == 80
    assert q.time.to_python().microsecond == 123456


def test_pcapng_two_interfaces_and_resolutions(tmp_path: Path) -> None:
    raw = ipv4(17, udp(7, 8))
    data = (shb() + idb(1) + idb(101, tsresol=9)
            + epb(0, T0 * 10**6 + 500, SYNACK) + epb(1, T0 * 10**9 + 7_000, raw))
    f = tmp_path / "a.pcapng"
    f.write_bytes(data)
    p, q = read_capture(str(f))
    assert p.time.to_python().microsecond == 500 and p.dst_port == 80 and p.src_mac is not None
    assert q.time.to_python().microsecond == 7 and q.dst_port == 8 and q.src_mac is None


def test_pcapng_cut_short_power_of_two_offset_and_new_section(tmp_path: Path) -> None:
    full = eth(ipv4(6, tcp(1, 2, 0x10, b"z" * 1000)))
    data = (shb() + idb(1, tsresol=0x80 | 10, tsoffset=100) + epb(0, 1024 * 3, full[:54], len(full))
            + block(5, b"\0" * 8)  # a statistics block: skipped
            + shb(">") + idb(1, order=">") + epb(0, T0 * 10**6, SYNACK, order=">"))
    f = tmp_path / "a.pcapng"
    f.write_bytes(data)
    p, q = read_capture(str(f))
    assert p.time.to_python() == datetime(1970, 1, 1, 0, 1, 43, tzinfo=timezone.utc)
    assert p.length.to("B") == len(full) and p.payload_size.to("B") == 1000
    assert q.dst_port == 80 and q.time.to_python().year == 2023


def test_file_cut_in_a_record_ends_quietly(tmp_path: Path) -> None:
    f = pcap(tmp_path / "a.pcap", [(T0, SYNACK), (T0, SYNACK)])
    f.write_bytes(f.read_bytes()[:-10])
    assert len(read_capture(str(f))) == 1


def test_header_only_file_has_no_packets(tmp_path: Path) -> None:
    assert read_capture(str(pcap(tmp_path / "a.pcap", []))) == []


def test_limit(tmp_path: Path) -> None:
    f = str(pcap(tmp_path / "a.pcap", [(T0 + i, SYNACK) for i in range(5)]))
    assert len(read_capture(f)) == 5
    assert [p.time.to_python().second for p in read_capture(f, limit=2)] == [20, 21]
    assert len(read_capture(f, limit=9)) == 5
    with pytest.raises(ValueError, match="limit"):
        read_capture(f, limit=-1)


def test_each_packet_reads_as_it_goes(tmp_path: Path) -> None:
    f = str(pcap(tmp_path / "a.pcap", [(T0 + i, SYNACK) for i in range(3)]))
    it = each_packet(f)
    assert iter(it) is it
    assert next(it).time.to_python().second == 20
    assert [p.time.to_python().second for p in it] == [21, 22]


# ---- errors and text -------------------------------------------------------------------------

def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="There is no capture file at"):
        each_packet(str(tmp_path / "none.pcap"))


@pytest.mark.parametrize("content", [b"", b"hello, this is text\n" * 4, b"\xd4\xc3\xb2\xa1short"])
def test_not_a_capture(tmp_path: Path, content: bytes) -> None:
    f = tmp_path / "a.pcap"
    f.write_bytes(content)
    with pytest.raises(ValueError, match="is not a capture file") as e:
        read_capture(str(f))
    assert chr(0x2014) not in str(e.value)  # no em dash


def test_repr(tmp_path: Path) -> None:
    v6 = eth(ipv6(17, udp(5, 6)), etype=0x86DD)
    p, q, r = read_capture(str(pcap(tmp_path / "a.pcap", [(T0 + 0.5, SYNACK), (T0, v6), (T0, eth(arp(), 0x0806))])))
    assert repr(p) == f"Packet(2023-11-14 22:13:20.500000 UTC {A}:1234 > {B}:80 tcp SA {len(SYNACK)}B)"
    assert f"[{A6}]:5 > [{B6}]:6 udp" in repr(q)
    assert repr(r).endswith(f"{A} > {B} arp 42B)")


def test_dpkt_is_not_loaded_at_import() -> None:
    code = "import sys, bogolang.capture; print('dpkt' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
