"""The independent tests of step 3d of 0.4.0 (sFlow 5 heard by `on netflow`, DESIGN.md 91.20), written by the
reviewer from the contract and moved here in the fix round of step 3d, paths and the length of R1 adapted.
Frames and datagrams are built here with struct from the sFlow version 5 layout; no socket is opened. The saved
NetFlow lines of tests/sflow_independent were made by the reviewer with 0.3.0's dump; their addresses outside the
ranges kept for documents were mapped one to one into 203.0.113.0/24 when they entered the repository."""
from __future__ import annotations

import ipaddress
import json
import random
import struct
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

import bogolang
from bogolang.net import IP
from bogolang.netflow import Decoder, Flow, dump, load

TREE = Path(bogolang.__file__).parents[1]
REAL = TREE / "tests" / "real_packets"
DATA = Path(__file__).parent / "sflow_independent"
A, NOW = IP("192.0.2.10"), datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
ETH = bytes.fromhex("020000000001020000000002")


def test_loaded_tree() -> None:
    print("loaded", bogolang.__file__)


def _p(a: str) -> bytes:
    return ipaddress.ip_address(a).packed


def rec(fmt: int, body: bytes) -> bytes:
    return struct.pack("!II", fmt, len(body)) + body


def raw(h: bytes, proto: int = 1, flen: int | None = None, pad: bytes | None = None) -> bytes:
    padding = (b"\0" * (-len(h) % 4)) if pad is None else pad
    return rec(1, struct.pack("!IIII", proto, flen or len(h) + 4, 4, len(h)) + h + padding)


def fs(*records: bytes, fmt: int = 1, rate: int = 100, i: int = 3, o: int = 7) -> bytes:
    return rec(fmt, struct.pack("!8I", 1, 3, rate, 1000, 0, i, o, len(records)) + b"".join(records))


def xs(*records: bytes, fi: int = 0, i: int = 4, fo: int = 0, o: int = 5) -> bytes:
    return rec(3, struct.pack("!11I", 1, 0, 3, 512, 1000, 0, fi, i, fo, o, len(records)) + b"".join(records))


def dg(*samples: bytes, count: int | None = None) -> bytes:
    return struct.pack("!II4sIIII", 5, 1, _p("192.0.2.14"), 0, 1, 1,
                       len(samples) if count is None else count) + b"".join(samples)


def ip4(proto: int, l4: bytes, tos: int = 0, total: int | None = None) -> bytes:
    return struct.pack("!BBHHHBBH4s4s", 0x45, tos, 20 + len(l4) if total is None else total, 0, 0, 64, proto, 0,
                       _p("192.0.2.1"), _p("198.51.100.2")) + l4


def ip6(nh: int, l4: bytes, plen: int | None = None) -> bytes:
    return struct.pack("!IHBB16s16s", 6 << 28, len(l4) if plen is None else plen, nh, 64, _p("2001:db8::1"),
                       _p("2001:db8::2")) + l4


TCP = struct.pack("!HHIIBBHHH", 40000, 443, 1, 0, 0x50, 0x10, 1024, 0, 0)
FRAME = ETH + b"\x08\x00" + ip4(6, TCP)


def decode(data: bytes) -> list[Flow]:
    flows, waiting = Decoder().decode(data, A, NOW)
    assert waiting == 0
    return flows


# --- the real datagrams, read again by a reader of this file (stdlib only) -----------------------------

def _real() -> list[tuple[str, bytes]]:
    out = []
    for f in sorted(REAL.glob("sflow*.hex.txt")):
        for row in f.read_text(encoding="ascii").splitlines()[1:]:
            if row.strip():
                t, _, sender, _, hx = row.split()
                out.append((sender, bytes.fromhex(hx)))
    return out


def _mine(d: bytes) -> list[dict[str, object]]:
    """Every flow sample (0,1) with an Ethernet IPv4 raw header, by the sFlow 5 layout."""
    out: list[dict[str, object]] = []
    at = 8 + {0: 0, 1: 4, 2: 16}[struct.unpack_from("!I", d, 4)[0]]
    n = struct.unpack_from("!I", d, at + 12)[0]
    at += 16
    for _ in range(n):
        fmt, ln = struct.unpack_from("!II", d, at)
        body, at = d[at + 8:at + 8 + ln], at + 8 + ln
        if fmt != 1:
            continue
        _, _, rate, _, _, i, o, nr = struct.unpack_from("!8I", body)
        p = 32
        for _ in range(nr):
            rf, rl = struct.unpack_from("!II", body, p)
            r, p = body[p + 8:p + 8 + rl], p + 8 + rl
            if rf != 1:
                continue
            proto, frame, stripped, hl = struct.unpack_from("!IIII", r)
            h = r[16:16 + hl]
            assert proto == 1 and rl == 16 + hl + (-hl % 4)
            if h[12:14] == b"\x08\x00":
                ip = h[14:]
                out.append(dict(src=str(ipaddress.ip_address(ip[12:16])), dst=str(ipaddress.ip_address(ip[16:20])),
                                tos=ip[1], frame=frame, iplen=struct.unpack_from("!H", ip, 2)[0], rate=rate,
                                in_if=i if i >> 30 == 0 else 0, out_if=o if o >> 30 == 0 else 0, out_word=o))
            break
    assert at == len(d)
    return out


def test_real_datagrams_flows_match_the_frames() -> None:
    total = 0
    words = set()
    for sender, d in _real():
        want = _mine(d)
        got = Decoder().decode(d, IP(sender), NOW)[0]
        assert len(got) == len(want)
        for f, w in zip(got, want):
            total += 1
            words.add(w["out_word"])
            assert (str(f.src), str(f.dst), f.tos, f.sampling_rate, f.in_if, f.out_if, f.packets) == (
                w["src"], w["dst"], w["tos"], w["rate"], w["in_if"], w["out_if"], 1)
            # .bytes is the IP length (S3d-3 as corrected by R1 of the fix round); the frame says 18 more
            assert int(f.bytes.value) == w["iplen"] == 228 and w["frame"] == 246
    assert total == 22
    assert words == {0, 0x80000000}  # output format 2 IS in the real data (broadcast), not "from the text only"


def test_every_cut_and_flip_of_the_real_datagrams_is_value_error_or_flows() -> None:
    rnd = random.Random(5)
    for _, d in _real():
        for cut in range(4, len(d)):
            try:
                decode(d[:cut])
            except ValueError:
                pass
        for _ in range(300):
            b = bytearray(d)
            b[rnd.randrange(4, len(b))] ^= 1 << rnd.randrange(8)
            try:
                decode(bytes(b))
            except ValueError:
                pass


# --- enterprise bits, interface formats, padding ----------------------------------------------------

def test_a_record_of_another_enterprise_with_format_1_is_not_a_raw_header() -> None:
    body = struct.pack("!IIII", 1, len(FRAME) + 4, 4, len(FRAME)) + FRAME + b"\0" * (-len(FRAME) % 4)
    assert decode(dg(fs(rec((9 << 12) | 1, body)))) == []


@pytest.mark.parametrize("fmt", [(9 << 12) | 1, (9 << 12) | 3])
def test_a_sample_of_another_enterprise_is_skipped_even_when_it_looks_like_a_flow_sample(fmt: int) -> None:
    s = fs(raw(FRAME)) if fmt & 0xFFF == 1 else xs(raw(FRAME))
    s = struct.pack("!I", fmt) + s[4:]
    assert decode(dg(s)) == []


@pytest.mark.parametrize("fi, i, fo, o, want", [
    (1, 4, 0, 5, (0, 5)),            # input of format 1: no single interface
    (2, 4, 0, 5, (0, 5)),
    (0, 0x3FFFFFFF, 0, 5, (0, 5)),   # the device itself
    (0, 4, 1, 0x100, (4, 0)),        # dropped
])
def test_expanded_interface_formats(fi: int, i: int, fo: int, o: int, want: tuple[int, int]) -> None:
    (f,) = decode(dg(xs(raw(FRAME), fi=fi, i=i, fo=fo, o=o)))
    assert (f.in_if, f.out_if) == want


def test_padding_is_not_read_as_header_bytes() -> None:
    # raw IPv4 header (11), 20 bytes IP and 6 bytes of a UDP header: cut, so no ports; the 2 padding bytes must
    # not complete the UDP header.
    net = ip4(17, struct.pack("!HHH", 5000, 53, 30))
    (f,) = decode(dg(fs(raw(net, 11, flen=100, pad=b"\x12\x34"))))
    assert (f.protocol, f.src_port, f.dst_port) == ("udp", 0, 0)


def test_first_raw_header_rule_as_coded() -> None:
    # S3d-2 (corrected by R5 of the fix round): the first raw header record that holds an IP packet gives the
    # Flow, so a header that is not IP lets the next one through.
    arp = ETH + b"\x08\x06" + b"\0" * 28
    flows = decode(dg(fs(raw(arp), raw(FRAME))))
    assert len(flows) == 1


def test_one_flow_per_sample_with_two_ip_headers() -> None:
    other = ETH + b"\x08\x00" + ip4(17, struct.pack("!HHHH", 1, 2, 8, 0))
    assert [f.protocol for f in decode(dg(fs(raw(FRAME), raw(other)), fs(raw(other))))] == ["tcp", "udp"]


# --- damage -----------------------------------------------------------------------------------------

def test_damage_in_the_second_sample_drops_the_whole_datagram() -> None:
    bad = rec(1, struct.pack("!8I", 1, 3, 100, 1000, 0, 1, 2, 1) + struct.pack("!II", 1, 400) + b"\0" * 16)
    with pytest.raises(ValueError, match="a record of 400 bytes"):
        decode(dg(fs(raw(FRAME)), bad))


def test_a_count_is_refused_before_the_loop_by_8_bytes_an_item() -> None:
    with pytest.raises(ValueError, match="count of 5000 samples does not fit"):
        decode(dg(count=5000) + b"\0" * 20000)  # 4 bytes an item: too few for 8-byte samples
    s = rec(1, struct.pack("!8I", 1, 3, 100, 1000, 0, 1, 2, 3000) + b"\0" * 12000)
    with pytest.raises(ValueError, match="count of 3000 records does not fit"):
        decode(dg(s))


def _nested4(room: int) -> bytes:
    x = b"\0" * 8
    while len(x) + 20 <= room:
        x = ip4(4, x)
    return x


def _ext6(room: int) -> bytes:
    n = (room - 60) // 8
    return ip6(0, (b"\0" * 8) * (n - 1) + b"\x3b" + b"\0" * 7)


@pytest.mark.parametrize("name", ["ip-in-ip", "ip-in-ip-eth", "ipv6-ext", "tiny-samples"])
def test_hostile_datagrams_end_quickly_with_value_error_or_flows_in_a_thread(name: str) -> None:
    room = 65400
    data = {"ip-in-ip": lambda: dg(fs(raw(_nested4(room), 11))),
            "ip-in-ip-eth": lambda: dg(fs(raw(ETH + b"\x08\x00" + _nested4(room - 14)))),
            "ipv6-ext": lambda: dg(fs(raw(_ext6(room), 12))),
            "tiny-samples": lambda: dg(*[fs(raw(ip4(6, TCP), 11))] * (room // 104))}[name]()
    assert len(data) <= 65507
    out: dict[str, object] = {}

    def go() -> None:
        t = time.perf_counter()
        try:
            out["n"] = len(Decoder().decode(data, A, NOW)[0])
        except ValueError:
            out["n"] = "ValueError"
        except BaseException as e:  # noqa: BLE001
            out["n"] = repr(e)
        out["t"] = time.perf_counter() - t

    th = threading.Thread(target=go)
    th.start()
    th.join(30)
    assert not th.is_alive() and out["n"] in ("ValueError", 0, 1, room // 104), out
    assert out["t"] < 2.0, out  # one datagram, measured about 0.3 s at worst on the review machine


# --- old behaviour ------------------------------------------------------------------------------------

def test_a_030_saved_file_loads_and_saves_again_byte_for_byte() -> None:
    lines = [ln for ln in (DATA / "netflow_030.txt").read_text(encoding="utf-8").splitlines() if ln]
    assert len(lines) >= 50
    for ln in lines:
        saved = json.loads(ln)
        f = load(dict(saved["event"]))
        assert f.sampling_rate == 0
        assert json.dumps({"from": saved["from"], "event": dump(f)}, ensure_ascii=False) == ln


def test_flow_with_the_15_old_arguments_by_keyword() -> None:
    f = Flow(exporter=A, src=None, dst=None, src_port=0, dst_port=0, protocol="", size=decode(dg(fs(raw(FRAME))))[0].bytes,
             packets=1, start=None, end=None, in_if=0, out_if=0, tos=0, next_hop=None,
             received=decode(dg(fs(raw(FRAME))))[0].received)
    assert f.sampling_rate == 0 and "sampling_rate" not in dump(f)


def test_sflow_flow_round_trip_ipv6() -> None:
    (f,) = decode(dg(fs(raw(ETH + b"\x86\xdd" + ip6(17, struct.pack("!HHHH", 1, 2, 8, 0))), rate=2048)))
    d = json.loads(json.dumps(dump(f)))
    g = load(d)
    assert dump(g) == dump(f) and g.sampling_rate == 2048 and str(g.src) == "2001:db8::1"
    assert "from 192.0.2.10" in repr(f) and "1 packets" in repr(f)


def test_netflow9_and_ipfix_rate_zero_and_no_key() -> None:
    v9 = bytes.fromhex("0009 0002 000f4240 6553f100 00000001 00000000"
                       "0000 0018 0100 0004 0008 0004 000c 0004 0001 0004 0004 0001"
                       "0100 0014 c0000201 c6336402 000003e8 11 000000")
    ipfix = bytes.fromhex("000a 0039 6553f100 00000001 00000000"
                          "0002 0018 0100 0004 0008 0004 000c 0004 0001 0004 0004 0001"
                          "0100 0011 c0000201 c6336402 000003e8 11")
    for p in (v9, ipfix):
        (f,) = decode(p)
        assert f.sampling_rate == 0 and "sampling_rate" not in dump(f)
