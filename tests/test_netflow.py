"""NetFlow 5, 9 and IPFIX decoding (DESIGN.md 29.8). Packets are built here; nothing is contacted."""
from __future__ import annotations

import ipaddress
import json
import random
import struct
from datetime import datetime, timezone

import pytest

from bogolang import netflow
from bogolang.net import IP
from bogolang.netflow import Decoder, Flow, dump, load

A = IP("192.0.2.10")
B = IP("198.51.100.20")
NOW = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)
SECS = 1_700_000_000  # 2023-11-14 22:13:20 UTC
UP = 1_000_000        # exporter uptime in the header, ms


def at(text: str) -> datetime:
    return datetime.fromisoformat(text)


# --- packers -------------------------------------------------------------------------------

def v9(*sets: bytes, domain: int = 0, up: int = UP, secs: int = SECS) -> bytes:
    return struct.pack("!HHIIII", 9, len(sets), up, secs, 1, domain) + b"".join(sets)


def ipfix(*sets: bytes, domain: int = 0) -> bytes:
    body = b"".join(sets)
    return struct.pack("!HHIII", 10, 16 + len(body), SECS, 1, domain) + body


def tset(sid: int, *templates: tuple[int, list[tuple[int, int]]]) -> bytes:
    body = b""
    for tid, fields in templates:
        body += struct.pack("!HH", tid, len(fields))
        for eid, n in fields:
            body += struct.pack("!HH", eid, n)
    return struct.pack("!HH", sid, 4 + len(body)) + body


def dset(tid: int, payload: bytes, pad: int = 0) -> bytes:
    return struct.pack("!HH", tid, 4 + len(payload) + pad) + payload + b"\0" * pad


V4 = [(8, 4), (12, 4), (7, 2), (11, 2), (4, 1), (1, 4), (2, 4), (10, 2), (14, 2), (5, 1), (15, 4),
      (22, 4), (21, 4)]


def v4rec(src: str, dst: str, sp: int, dp: int, proto: int, octets: int, pkts: int,
          first: int = UP - 5000, last: int = UP - 1000) -> bytes:
    return (_packed(src) + _packed(dst) + struct.pack("!HHBIIHHB", sp, dp, proto, octets, pkts, 3, 5, 0)
            + _packed("192.0.2.1") + struct.pack("!II", first, last))


def _packed(a: str) -> bytes:
    return ipaddress.ip_address(a).packed


def v5(*recs: tuple[str, str, int, int, int, int, int], count: int | None = None) -> bytes:
    head = struct.pack("!HHIIIIBBH", 5, len(recs) if count is None else count, UP, SECS, 0, 1, 0, 0, 0)
    body = b""
    for src, dst, sp, dp, proto, octets, pkts in recs:
        body += struct.pack("!4s4s4sHHIIIIHHxBBBHHBBxx", _packed(src), _packed(dst), _packed("192.0.2.1"),
                            1, 2, pkts, octets, UP - 2000, UP, sp, dp, 0x1B, proto, 0, 0, 0, 24, 24)
    return head + body


# --- NetFlow 5 -----------------------------------------------------------------------------

def test_v5_several_records() -> None:
    flows, unread = Decoder().decode(v5(("192.0.2.1", "198.51.100.2", 1234, 80, 6, 1500, 3),
                                        ("192.0.2.2", "198.51.100.3", 53, 5353, 17, 80, 1),
                                        ("192.0.2.3", "198.51.100.4", 0, 0, 89, 64, 1)), A, NOW)
    assert unread == 0 and len(flows) == 3
    f = flows[0]
    assert (str(f.src), str(f.dst), f.src_port, f.dst_port, f.protocol) == ("192.0.2.1", "198.51.100.2", 1234, 80, "tcp")
    assert f.bytes.value == 1500 and f.packets == 3 and f.in_if == 1 and f.out_if == 2
    assert f.exporter == A and str(f.next_hop) == "192.0.2.1" and f.received.to_python() == NOW
    assert f.end is not None and f.end.to_python() == at("2023-11-14T22:13:20+00:00")
    assert f.start is not None and f.start.to_python() == at("2023-11-14T22:13:18+00:00")
    assert flows[1].protocol == "udp" and flows[2].protocol == "89"


def test_v5_literal_bytes_from_the_layout() -> None:
    # Header: version 5, count 1, sysUptime 1,000,000 ms, unix_secs 1,700,000,000, nsecs 0,
    # sequence 1, engine type 0, engine id 0, sampling 0. Record: 192.0.2.1 > 198.51.100.2,
    # next hop 192.0.2.254, in 3, out 5, 10 packets, 1500 octets, first 999,000, last 1,000,000,
    # ports 1234 > 80, pad, TCP flags 0x1b, protocol 6, tos 0, AS 0 and 0, masks 24 and 24, pad.
    data = bytes.fromhex(
        "0005 0001 000f4240 6553f100 00000000 00000001 00 00 0000"
        "c0000201 c6336402 c00002fe 0003 0005 0000000a 000005dc 000f3e58 000f4240"
        "04d2 0050 00 1b 06 00 0000 0000 18 18 0000")
    assert len(data) == 24 + 48
    (f,), unread = Decoder().decode(data, A, NOW)
    assert (str(f.src), str(f.dst), str(f.next_hop)) == ("192.0.2.1", "198.51.100.2", "192.0.2.254")
    assert (f.in_if, f.out_if, f.packets, f.bytes.value, f.src_port, f.dst_port, f.protocol, f.tos) == \
        (3, 5, 10, 1500, 1234, 80, "tcp", 0)
    assert f.start is not None and f.start.to_python() == at("2023-11-14T22:13:19+00:00")
    assert f.end is not None and f.end.to_python() == at("2023-11-14T22:13:20+00:00")


def test_v5_count_that_does_not_fit() -> None:
    data = v5(("192.0.2.1", "198.51.100.2", 1, 2, 6, 1, 1), count=2)
    with pytest.raises(ValueError, match="count of 2 records does not fit"):
        Decoder().decode(data, A, NOW)


# --- NetFlow 9 -----------------------------------------------------------------------------

def test_v9_literal_bytes_from_rfc3954() -> None:
    # Header (20 bytes): version 9, count 2, sysUptime, unix secs, sequence 1, source id 0.
    # Template FlowSet (id 0, 24 bytes): template 256 with 4 fields: IPV4_SRC_ADDR (8) 4,
    # IPV4_DST_ADDR (12) 4, IN_BYTES (1) 4, PROTOCOL (4) 1.
    # Data FlowSet (id 256, 20 bytes): one record of 13 bytes, then 3 bytes of padding.
    data = bytes.fromhex(
        "0009 0002 000f4240 6553f100 00000001 00000000"
        "0000 0018 0100 0004 0008 0004 000c 0004 0001 0004 0004 0001"
        "0100 0014 c0000201 c6336402 000003e8 11 000000")
    (f,), unread = Decoder().decode(data, A, NOW)
    assert unread == 0
    assert (str(f.src), str(f.dst), f.bytes.value, f.protocol) == ("192.0.2.1", "198.51.100.2", 1000, "udp")
    # values not sent: nothing guessed
    assert (f.src_port, f.dst_port, f.packets, f.in_if, f.out_if, f.tos) == (0, 0, 0, 0, 0, 0)
    assert f.start is None and f.end is None and f.next_hop is None


def test_v9_template_and_data_in_one_packet() -> None:
    rec = v4rec("192.0.2.1", "198.51.100.2", 40000, 443, 6, 9000, 7)
    flows, unread = Decoder().decode(v9(tset(0, (256, V4)), dset(256, rec + rec)), A, NOW)
    assert unread == 0 and len(flows) == 2
    f = flows[0]
    assert (f.src_port, f.dst_port, f.protocol, f.bytes.value, f.packets) == (40000, 443, "tcp", 9000, 7)
    assert (f.in_if, f.out_if, str(f.next_hop)) == (3, 5, "192.0.2.1")
    assert f.start is not None and f.start.to_python() == at("2023-11-14T22:13:15+00:00")
    assert f.end is not None and f.end.to_python() == at("2023-11-14T22:13:19+00:00")


def test_v9_template_then_data_in_two_packets() -> None:
    d = Decoder()
    assert d.decode(v9(tset(0, (256, V4))), A, NOW) == ([], 0)
    flows, unread = d.decode(v9(dset(256, v4rec("192.0.2.1", "198.51.100.2", 1, 2, 17, 10, 1))), A, NOW)
    assert unread == 0 and flows[0].protocol == "udp"


def test_data_before_its_template_is_counted_not_an_error() -> None:
    d = Decoder()
    data = v9(dset(256, v4rec("192.0.2.1", "198.51.100.2", 1, 2, 17, 10, 1)))
    assert d.decode(data, A, NOW) == ([], 1)
    # in the same packet, a data set before its template set is not read either
    flows, unread = d.decode(v9(dset(257, b"\0" * 8), tset(0, (257, [(1, 4), (2, 4)]))), A, NOW)
    assert (flows, unread) == ([], 1)
    d.decode(v9(tset(0, (256, V4))), A, NOW)
    assert len(d.decode(data, A, NOW)[0]) == 1


def test_two_exporters_same_template_id_different_layouts() -> None:
    d = Decoder()
    d.decode(v9(tset(0, (256, [(1, 4), (2, 4)]))), A, NOW)
    d.decode(v9(tset(0, (256, [(2, 4), (1, 4)]))), B, NOW)
    (fa,), _ = d.decode(v9(dset(256, struct.pack("!II", 100, 1))), A, NOW)
    (fb,), _ = d.decode(v9(dset(256, struct.pack("!II", 100, 1))), B, NOW)
    assert (fa.bytes.value, fa.packets) == (100, 1)
    assert (fb.bytes.value, fb.packets) == (1, 100)
    assert fb.exporter == B


def test_two_source_ids() -> None:
    d = Decoder()
    d.decode(v9(tset(0, (256, [(1, 4)])), domain=1), A, NOW)
    d.decode(v9(tset(0, (256, [(1, 2), (2, 2)])), domain=2), A, NOW)
    (f1,), _ = d.decode(v9(dset(256, struct.pack("!I", 70000)), domain=1), A, NOW)
    (f2,), _ = d.decode(v9(dset(256, struct.pack("!HH", 5, 6)), domain=2), A, NOW)
    assert f1.bytes.value == 70000 and (f2.bytes.value, f2.packets) == (5, 6)
    assert d.decode(v9(dset(256, b"\0" * 4), domain=3), A, NOW) == ([], 1)


def test_v9_option_template_and_option_data_are_not_flows() -> None:
    # option template 300: scope system (1) 4 bytes, option sampling interval (34) 4 bytes, 2 bytes padding
    opt = struct.pack("!HHHHHHHHH", 1, 4 + 6 + 8 + 2, 300, 4, 4, 1, 4, 34, 4) + b"\0\0"
    flows, unread = Decoder().decode(
        v9(opt, dset(300, struct.pack("!II", 0, 100)), tset(0, (256, [(1, 4)])), dset(256, struct.pack("!I", 9))),
        A, NOW)
    assert unread == 0 and len(flows) == 1 and flows[0].bytes.value == 9


def test_template_sent_again_replaces_the_old_one() -> None:
    d = Decoder()
    d.decode(v9(tset(0, (256, [(1, 4)]))), A, NOW)
    d.decode(v9(tset(0, (256, [(7, 2), (11, 2)]))), A, NOW)
    (f,), _ = d.decode(v9(dset(256, struct.pack("!HH", 1000, 22))), A, NOW)
    assert (f.src_port, f.dst_port, f.bytes.value) == (1000, 22, 0)


def test_v9_ipv6_flow() -> None:
    fields = [(27, 16), (28, 16), (62, 16), (7, 2), (11, 2), (4, 1), (1, 8), (2, 8)]
    rec = (_packed("2001:db8::1") + _packed("2001:db8:1::2") + _packed("2001:db8::fe")
           + struct.pack("!HHBQQ", 5060, 5060, 17, 2**40, 3))
    (f,), _ = Decoder().decode(v9(tset(0, (256, fields)), dset(256, rec, pad=3)), A, NOW)
    assert (str(f.src), str(f.dst), str(f.next_hop)) == ("2001:db8::1", "2001:db8:1::2", "2001:db8::fe")
    assert f.bytes.value == 2**40 and f.packets == 3 and f.protocol == "udp"
    assert "[2001:db8::1]:5060" in repr(f)


def test_v9_uptime_turned_over() -> None:
    # the exporter's uptime counter went past 2**32 ms after the flow started
    rec = struct.pack("!II", 2**32 - 1000, 500)
    (f,), _ = Decoder().decode(v9(tset(0, (256, [(22, 4), (21, 4)])), dset(256, rec), up=1000), A, NOW)
    assert f.start is not None and f.start.to_python() == at("2023-11-14T22:13:18+00:00")
    assert f.end is not None and f.end.to_python() == at("2023-11-14T22:13:19.500000+00:00")


def test_fallback_counters_and_unusual_lengths() -> None:
    d = Decoder()
    d.decode(v9(tset(0, (256, [(85, 4), (86, 4)]), (257, [(23, 3), (24, 6), (10, 4), (14, 4)]))), A, NOW)
    (f,), _ = d.decode(v9(dset(256, struct.pack("!II", 500, 5))), A, NOW)
    assert (f.bytes.value, f.packets) == (500, 5)
    (g,), _ = d.decode(v9(dset(257, (70000).to_bytes(3) + (2**40).to_bytes(6) + struct.pack("!II", 7, 8), pad=3)), A, NOW)
    assert (g.bytes.value, g.packets, g.in_if, g.out_if) == (70000, 2**40, 7, 8)
    # an address of the wrong length is not read: it counts as not sent
    d.decode(v9(tset(0, (258, [(8, 2), (1, 4)]))), A, NOW)
    (h,), _ = d.decode(v9(dset(258, struct.pack("!HI", 1, 2))), A, NOW)
    assert h.src is None and h.bytes.value == 2


# --- IPFIX ---------------------------------------------------------------------------------

def test_ipfix_variable_length_and_enterprise_fields() -> None:
    body = struct.pack("!HH", 256, 6)
    body += struct.pack("!HH", 8, 4)
    body += struct.pack("!HHI", 0x8000 | 100, 4, 32473)   # enterprise field: skipped by its length
    body += struct.pack("!HH", 82, 65535)                 # interfaceName, variable length
    body += struct.pack("!HHI", 0x8000 | 101, 65535, 32473)  # enterprise and variable
    body += struct.pack("!HH", 12, 4)
    body += struct.pack("!HH", 1, 8)
    tmpl = struct.pack("!HH", 2, 4 + len(body)) + body
    r1 = _packed("192.0.2.1") + b"ABCD" + b"\x03Gi0" + b"\x00" + _packed("198.51.100.2") + struct.pack("!Q", 10)
    r2 = (_packed("192.0.2.5") + b"WXYZ" + b"\xff\x01\x2c" + b"x" * 300 + b"\x02ab"
          + _packed("198.51.100.6") + struct.pack("!Q", 20))
    flows, unread = Decoder().decode(ipfix(tmpl, dset(256, r1 + r2, pad=2)), A, NOW)
    assert unread == 0
    assert [(str(f.src), str(f.dst), f.bytes.value) for f in flows] == \
        [("192.0.2.1", "198.51.100.2", 10), ("192.0.2.5", "198.51.100.6", 20)]


def test_ipfix_absolute_times() -> None:
    d = Decoder()
    ntp = (SECS + 2208988800) << 32 | (1 << 31)  # half a second
    d.decode(ipfix(tset(2, (256, [(150, 4), (151, 4)]), (257, [(152, 8), (153, 8)]),
                        (258, [(154, 8), (155, 8)]), (259, [(22, 4), (21, 4)]))), A, NOW)
    (f,), _ = d.decode(ipfix(dset(256, struct.pack("!II", SECS, SECS + 1))), A, NOW)
    assert f.start is not None and f.start.to_python() == at("2023-11-14T22:13:20+00:00")
    assert f.end is not None and f.end.to_python() == at("2023-11-14T22:13:21+00:00")
    (g,), _ = d.decode(ipfix(dset(257, struct.pack("!QQ", SECS * 1000 + 250, SECS * 1000 + 750))), A, NOW)
    assert g.start is not None and g.start.to_python() == at("2023-11-14T22:13:20.250000+00:00")
    (h,), _ = d.decode(ipfix(dset(258, struct.pack("!QQ", ntp, ntp))), A, NOW)
    assert h.start is not None and h.start.to_python() == at("2023-11-14T22:13:20.500000+00:00")
    # uptime-relative times in IPFIX have no uptime in the header: not guessed
    (i,), _ = d.decode(ipfix(dset(259, struct.pack("!II", 1, 2))), A, NOW)
    assert i.start is None and i.end is None


def test_ipfix_option_template_and_withdrawal() -> None:
    d = Decoder()
    # option template 300: two fields, one of them scope: observationDomainId (149) 4, samplingInterval (34) 4
    opt =struct.pack("!HH", 3, 4 + 14) + struct.pack("!HHH", 300, 2, 1) + struct.pack("!HHHH", 149, 4, 34, 4)
    flows, unread = d.decode(ipfix(opt, dset(300, struct.pack("!II", 1, 100)),
                                   tset(2, (256, [(1, 4)]), (257, [(2, 4)]))), A, NOW)
    assert (flows, unread) == ([], 0)
    # withdraw template 256 only
    d.decode(ipfix(struct.pack("!HHHH", 2, 8, 256, 0)), A, NOW)
    assert d.decode(ipfix(dset(256, b"\0" * 4)), A, NOW) == ([], 1)
    assert len(d.decode(ipfix(dset(257, b"\0" * 4)), A, NOW)[0]) == 1
    # withdraw every data template of the domain: the option template stays
    d.decode(ipfix(struct.pack("!HHHH", 2, 8, 2, 0)), A, NOW)
    assert d.decode(ipfix(dset(257, b"\0" * 4)), A, NOW) == ([], 1)
    assert d.decode(ipfix(dset(300, b"\0" * 8)), A, NOW) == ([], 0)
    d.decode(ipfix(struct.pack("!HHHH", 3, 8, 300, 0)), A, NOW)
    assert d.decode(ipfix(dset(300, b"\0" * 8)), A, NOW) == ([], 1)


def test_ipfix_and_v9_templates_do_not_mix() -> None:
    d = Decoder()
    d.decode(v9(tset(0, (256, [(1, 4)]))), A, NOW)
    assert d.decode(ipfix(dset(256, b"\0" * 4)), A, NOW) == ([], 1)


# --- damage --------------------------------------------------------------------------------

@pytest.mark.parametrize("data, words", [
    (b"", "not NetFlow"),
    (b"\x00", "not NetFlow"),
    (struct.pack("!HH", 7, 0) + b"\0" * 40, "not NetFlow"),
    (struct.pack("!HH", 5, 1), "header is cut short"),
    (struct.pack("!HHI", 9, 1, 0), "header is cut short"),
    (struct.pack("!HHI", 10, 1, 0), "header is cut short"),
    (struct.pack("!HHIII", 10, 400, 0, 0, 0), "length of 400 bytes does not fit"),
    (struct.pack("!HHIII", 10, 8, 0, 0, 0), "length of 8 bytes does not fit"),
    (v9(struct.pack("!HH", 256, 2)), "set length of 2 bytes"),
    (v9(struct.pack("!HH", 256, 0)), "set length of 0 bytes"),
    (v9(struct.pack("!HH", 256, 40) + b"\0" * 8), "set length of 40 bytes"),
    (v9(b"\0\0"), "set header is cut short"),
    (v9(tset(0, (256, []))), "has no fields"),
    (v9(tset(0, (5, [(1, 4)]))), "under 256"),
    (v9(struct.pack("!HHHH", 0, 12, 256, 3) + struct.pack("!HH", 1, 4)), "runs past its set"),
    (v9(tset(0, (256, [(1, 0)]))), "no length"),
    (v9(tset(0, (256, [(1, 65535)]))), "variable length"),
    (v9(struct.pack("!HHHHH", 1, 10, 300, 0, 0)), "do not fit"),
    (ipfix(struct.pack("!HHHHH", 3, 10, 300, 1, 0)), "scope count"),
    (ipfix(struct.pack("!HHHHHH", 2, 12, 256, 1, 0x8001, 4)), "runs past its set"),
    (ipfix(struct.pack("!HHHH", 2, 8, 7, 0)), "under 256"),
])
def test_damage_is_one_plain_value_error(data: bytes, words: str) -> None:
    with pytest.raises(ValueError, match=words):
        Decoder().decode(data, A, NOW)


def test_variable_record_running_past_its_set() -> None:
    d = Decoder()
    d.decode(ipfix(tset(2, (256, [(82, 65535), (1, 4)]))), A, NOW)
    with pytest.raises(ValueError, match="record runs past"):
        d.decode(ipfix(dset(256, b"\x09abc" + b"\0" * 4)), A, NOW)
    with pytest.raises(ValueError, match="record runs past"):
        d.decode(ipfix(dset(256, b"\xff\x00\x10" + b"\0" * 4)), A, NOW)
    # fewer bytes than the smallest record: padding, not a record
    assert d.decode(ipfix(dset(256, b"\xff\x00")), A, NOW) == ([], 0)


def test_damage_after_a_good_set_gives_no_flows() -> None:
    d = Decoder()
    good = tset(0, (256, [(1, 4)])) + dset(256, struct.pack("!I", 1))
    with pytest.raises(ValueError):
        d.decode(v9(good, struct.pack("!HH", 256, 99)), A, NOW)
    assert len(d.decode(v9(dset(256, struct.pack("!I", 1))), A, NOW)[0]) == 1  # the whole template was kept


def test_limits() -> None:
    with pytest.raises(ValueError, match="more than the 512"):
        Decoder().decode(v9(tset(0, (256, [(1, 4)] * (netflow.MAX_FIELDS + 1)))), A, NOW)
    d = Decoder()
    many = [(256 + i, [(1, 4)]) for i in range(netflow.MAX_TEMPLATES)]
    d.decode(v9(tset(0, *many)), A, NOW)
    d.decode(v9(tset(0, (256, [(2, 4)]))), A, NOW)  # replacing is not a new one
    with pytest.raises(ValueError, match="at most 512 templates"):
        d.decode(v9(tset(0, (5000, [(1, 4)]))), A, NOW)
    d.decode(v9(tset(0, (256, [(1, 4)]))), B, NOW)  # another exporter has its own room


def test_random_damage_never_escapes_as_another_error() -> None:
    rnd = random.Random(29)
    good = [v5(("192.0.2.1", "198.51.100.2", 1, 2, 6, 1, 1)),
            v9(tset(0, (256, V4)), dset(256, v4rec("192.0.2.1", "198.51.100.2", 1, 2, 6, 1, 1))),
            ipfix(tset(2, (256, [(8, 4), (82, 65535), (1, 8)])), dset(256, _packed("192.0.2.1") + b"\x02ab" + b"\0" * 8))]
    for _ in range(3000):
        data = bytearray(rnd.choice(good))
        for _ in range(rnd.randint(1, 4)):
            data[rnd.randrange(len(data))] = rnd.randrange(256)
        if rnd.random() < 0.3:
            data = data[:rnd.randrange(len(data))]
        try:
            flows, unread = Decoder().decode(bytes(data), A, NOW)
        except ValueError:
            continue
        assert all(isinstance(f, Flow) for f in flows) and unread >= 0


# --- dump, load, repr ----------------------------------------------------------------------

def test_dump_and_load() -> None:
    (f,), _ = Decoder().decode(v5(("192.0.2.1", "198.51.100.2", 1234, 80, 6, 1500, 3)), A, NOW)
    d = json.loads(json.dumps(dump(f)))
    assert dump(load(d)) == dump(f)
    assert d["bytes"] == 1500 and d["src"] == "192.0.2.1" and d["start"] == "2023-11-14T22:13:18+00:00"
    (g,), _ = Decoder().decode(bytes.fromhex(
        "0009 0002 000f4240 6553f100 00000001 00000000"
        "0000 0018 0100 0004 0008 0004 000c 0004 0001 0004 0004 0001"
        "0100 0014 c0000201 c6336402 000003e8 11 000000"), A, NOW)
    assert dump(load(dump(g))) == dump(g) and dump(g)["start"] is None and dump(g)["protocol"] == "udp"


@pytest.mark.parametrize("change, words", [
    ({"exporter": None}, "exporter"),
    ({"src": "not an address"}, "src is not an address"),
    ({"bytes": "1500"}, "bytes"),
    ({"src_port": True}, "src_port"),
    ({"received": "2026-11-17T12:00:00"}, "received is not a time with a zone"),
    ({"start": 5}, "start"),
])
def test_load_damaged(change: dict[str, object], words: str) -> None:
    (f,), _ = Decoder().decode(v5(("192.0.2.1", "198.51.100.2", 1234, 80, 6, 1500, 3)), A, NOW)
    with pytest.raises(ValueError, match=words):
        load({**dump(f), **change})


def test_repr_is_short() -> None:
    (f,), _ = Decoder().decode(v5(("192.0.2.1", "198.51.100.2", 1234, 80, 6, 1500, 3)), A, NOW)
    assert repr(f) == "Flow(192.0.2.1:1234 > 198.51.100.2:80 tcp 1.5kB 3 packets, from 192.0.2.10)"
