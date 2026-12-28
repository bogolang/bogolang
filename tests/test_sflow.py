"""sFlow version 5 heard by `on netflow` (step 3d of 0.4.0, DESIGN.md 91.20, P3-D1 to P3-D9).

Datagrams are built here from the sFlow version 5 text, byte by byte with struct: nothing in this file
builds a frame with the package that reads it. The real datagrams of one virtual switch are read by
tests/test_real_packets.py. Sockets: 127.0.0.1 and ::1 only; a test that needs ::1 skips, with its reason,
on a machine that has none (P3-G1).
"""
from __future__ import annotations

import ipaddress
import json
import random
import struct
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from bogolang import netflow
from bogolang.net import IP
from bogolang.netflow import Decoder, Flow, dump, load

from test_listen import _both, _build_and_run, _counts, _hex, _out, free_port, prog, v6_free_port
from test_real_packets import lines

A = IP("192.0.2.10")
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
MAC1, MAC2 = bytes.fromhex("020000000001"), bytes.fromhex("020000000002")


# --- frames, built from the published layouts ------------------------------------------------------

def _p(a: str) -> bytes:
    return ipaddress.ip_address(a).packed


def tcp(sport: int, dport: int) -> bytes:
    return struct.pack("!HHIIBBHHH", sport, dport, 1, 0, 0x50, 0x18, 1024, 0, 0)


def udp(sport: int, dport: int, payload: bytes = b"") -> bytes:
    return struct.pack("!HHHH", sport, dport, 8 + len(payload), 0) + payload


def ipv4(src: str, dst: str, proto: int, l4: bytes, tos: int = 0, total: int | None = None) -> bytes:
    return struct.pack("!BBHHHBBH4s4s", 0x45, tos, total or 20 + len(l4), 1, 0, 64, proto, 0, _p(src), _p(dst)) + l4


def ipv6(src: str, dst: str, nh: int, l4: bytes, tc: int = 0) -> bytes:
    return struct.pack("!IHBB16s16s", (6 << 28) | (tc << 20) | 0x12345, len(l4), nh, 64, _p(src), _p(dst)) + l4


def eth(net: bytes, ethertype: int = 0x0800, vlan: int | None = None) -> bytes:
    tag = b"" if vlan is None else struct.pack("!HH", 0x8100, vlan)
    return MAC1 + MAC2 + tag + struct.pack("!H", ethertype) + net


def arp() -> bytes:
    body = struct.pack("!HHBBH6s4s6s4s", 1, 0x0800, 6, 4, 1, MAC2, _p("198.51.100.2"), b"\0" * 6, _p("198.51.100.1"))
    return eth(body, 0x0806)


# --- sFlow 5, built from the sFlow version 5 text ------------------------------------------------------

def record(fmt: int, body: bytes) -> bytes:
    return struct.pack("!II", fmt, len(body)) + body


def raw(frame: bytes, proto: int = 1, length: int | None = None, stripped: int = 4) -> bytes:
    """A raw packet header record (0,1): header protocol, frame length, stripped, header length, header."""
    pad = b"\0" * (-len(frame) % 4)
    return record(1, struct.pack("!IIII", proto, len(frame) + 4 if length is None else length, stripped, len(frame))
                  + frame + pad)


def flow_sample(*records: bytes, rate: int = 100, i: int = 3, o: int = 7) -> bytes:
    body = struct.pack("!IIIIIIII", 1, 3, rate, 1000, 0, i, o, len(records)) + b"".join(records)
    return record(1, body)


def expanded(*records: bytes, rate: int = 512, fi: int = 0, i: int = 0, fo: int = 0, o: int = 0) -> bytes:
    body = struct.pack("!IIIIIIIIIII", 1, 0, 3, rate, 1000, 0, fi, i, fo, o, len(records)) + b"".join(records)
    return record(3, body)


def counter_sample(fmt: int = 2) -> bytes:
    return record(fmt, struct.pack("!III", 1, 3, 1) + record(1, b"\0" * 88))


def datagram(*samples: bytes, agent: str | None = "192.0.2.14", count: int | None = None) -> bytes:
    if agent is None:
        head = struct.pack("!II", 5, 0)
    else:
        a = _p(agent)
        head = struct.pack("!II", 5, 1 if len(a) == 4 else 2) + a
    n = len(samples) if count is None else count
    return head + struct.pack("!IIII", 0, 7, 123456, n) + b"".join(samples)


GOOD = datagram(flow_sample(raw(eth(ipv4("192.0.2.1", "198.51.100.2", 6, tcp(51000, 443), tos=0xB9), vlan=10))))


def one(data: bytes, exporter: IP = A) -> Flow:
    flows, waiting = Decoder().decode(data, exporter, NOW)
    assert waiting == 0 and len(flows) == 1, flows
    return flows[0]


# --- what a flow sample gives -----------------------------------------------------------------------

def test_an_ipv4_tcp_frame_in_a_vlan() -> None:
    f = one(GOOD)
    assert (str(f.src), str(f.dst), f.src_port, f.dst_port, f.protocol) == ("192.0.2.1", "198.51.100.2", 51000, 443, "tcp")
    assert int(f.bytes.value) == 40 and f.packets == 1  # the IPv4 total length, layer 3 as NetFlow (S3d-3, R1)
    assert f.tos == 0xB9  # the whole byte: DSCP 46 and ECN 1 (P3-D4)
    assert (f.in_if, f.out_if, f.sampling_rate) == (3, 7, 100)
    assert f.start is None and f.end is None and f.next_hop is None
    assert f.exporter == A and f.received.to_python() == NOW  # the UDP sender, not the agent (P3-D6)


def test_an_ipv6_udp_frame_keeps_its_whole_traffic_class() -> None:
    f = one(datagram(flow_sample(raw(eth(ipv6("2001:db8::1", "2001:db8::2", 17, udp(5060, 5061)), 0x86DD, vlan=4094)))))
    assert (str(f.src), str(f.dst), f.src_port, f.dst_port, f.protocol, f.tos) == ("2001:db8::1", "2001:db8::2", 5060, 5061, "udp", 0)
    f = one(datagram(flow_sample(raw(eth(ipv6("2001:db8::1", "2001:db8::2", 58, b"\x80\0\0\0", tc=0xB9), 0x86DD)))))
    assert (f.protocol, f.tos, f.src_port) == ("icmp6", 0xB9, 0)


@pytest.mark.parametrize("proto, net", [
    (11, ipv4("192.0.2.1", "198.51.100.2", 17, udp(53, 40000), tos=0x02)),
    (12, ipv6("2001:db8::1", "2001:db8::2", 6, tcp(22, 40000), tc=0x02)),
])
def test_raw_ip_header_protocols(proto: int, net: bytes) -> None:
    # header protocol 11 (IPv4) and 12 (IPv6): from the sFlow text only (P3-D7)
    f = one(datagram(flow_sample(raw(net, proto, length=len(net), stripped=0))))
    assert f.tos == 2 and int(f.bytes.value) == len(net) and f.src_port in (53, 22)


def test_a_cut_header_gives_the_ip_length_it_states() -> None:
    # A switch sends the first 128 bytes of a 1 518-byte frame: .bytes is the 1 492 of its IP header (R1).
    frame = eth(ipv4("192.0.2.1", "198.51.100.2", 17, udp(5004, 5004, b"x" * 1464)))
    f = one(datagram(flow_sample(raw(frame[:128], length=1518))))
    assert (int(f.bytes.value), f.src_port, f.protocol) == (1492, 5004, "udp")
    v6 = eth(ipv6("2001:db8::1", "2001:db8::2", 17, udp(5004, 5004, b"x" * 1400)), 0x86DD)
    f = one(datagram(flow_sample(raw(v6[:128], length=1518))))
    assert int(f.bytes.value) == 1448  # the payload length and the 40 bytes of the IPv6 header


def test_an_ip_length_of_0_falls_back_to_the_frame_length() -> None:
    # An IPv4 length left to the network card, or an IPv6 jumbogram, says 0: the record's frame length is taken.
    v4 = eth(ipv4("192.0.2.1", "198.51.100.2", 17, udp(1, 2)), 0x0800)
    v4 = v4[:16] + b"\0\0" + v4[18:]  # total length 0
    assert int(one(datagram(flow_sample(raw(v4, length=9000)))).bytes.value) == 9000
    v6 = ipv6("2001:db8::1", "2001:db8::2", 17, udp(1, 2))
    v6 = v6[:4] + b"\0\0" + v6[6:]  # payload length 0
    assert int(one(datagram(flow_sample(raw(v6, proto=12, length=70000, stripped=0)))).bytes.value) == 70000


def test_expanded_flow_sample() -> None:
    frame = eth(ipv4("192.0.2.1", "198.51.100.2", 1, b"\x08\0\0\0"))
    f = one(datagram(expanded(raw(frame), rate=4096, i=0x40000005, o=9)))  # a 32-bit number: wider than (0,1)
    assert (f.in_if, f.out_if, f.sampling_rate, f.protocol) == (0x40000005, 9, 4096, "icmp")
    f = one(datagram(expanded(raw(frame), fi=0, i=4, fo=2, o=3)))  # format 2: several interfaces
    assert (f.in_if, f.out_if) == (4, 0)
    f = one(datagram(expanded(raw(frame), fi=1, i=4, fo=0, o=3)))  # an input word of format 1: no number
    assert (f.in_if, f.out_if) == (0, 3)


@pytest.mark.parametrize("i, o, want", [
    (5, 6, (5, 6)),
    (5, (1 << 30) | 1, (5, 0)),        # output format 1: the packet was dropped
    (5, (2 << 30) | 3, (5, 0)),        # output format 2: sent to 3 interfaces
    ((1 << 30) | 5, 6, (0, 6)),        # an input word of another format than 0: no interface number
    (0x3FFFFFFF, 0, (0, 0)),           # the interface is not known
    (0, 0, (0, 0)),
])
def test_interface_numbers_of_a_flow_sample(i: int, o: int, want: tuple[int, int]) -> None:
    f = one(datagram(flow_sample(raw(eth(ipv4("192.0.2.1", "198.51.100.2", 1, b"\0" * 8))), i=i, o=o)))
    assert (f.in_if, f.out_if) == want


def test_a_record_or_sample_of_another_enterprise_is_not_read() -> None:
    # The data format word holds the enterprise in its top 20 bits: (9, 1) is not the raw header (0, 1).
    frame = raw(eth(ipv4("192.0.2.1", "198.51.100.2", 6, tcp(1, 2))))
    other = struct.pack("!I", (9 << 12) | 1) + frame[4:]
    assert Decoder().decode(datagram(flow_sample(other)), A, NOW) == ([], 0)
    sample = flow_sample(frame)
    assert Decoder().decode(datagram(struct.pack("!I", (9 << 12) | 1) + sample[4:]), A, NOW) == ([], 0)


def test_what_is_skipped_counts_nothing() -> None:
    frame = eth(ipv4("192.0.2.1", "198.51.100.2", 6, tcp(1, 2)))
    data = datagram(
        counter_sample(2),                                  # counter sample (P3-D3)
        counter_sample(4),                                  # expanded counter sample
        record((1 << 12) | 1, b"\0" * 12),                  # a sample of another enterprise
        flow_sample(raw(arp())),                            # ARP: not IP (P3-D5)
        flow_sample(record(1001, b"\0" * 16)),              # no raw header at all
        flow_sample(record(3, b"\0" * 32)),                 # a sampled IPv4 record (0,3) only: not read (P3-D7)
        flow_sample(raw(frame, proto=2)),                   # another header protocol (token ring)
        flow_sample(record(1001, b"\0" * 16), raw(frame), record(2, b"\0" * 12)),  # the one Flow
    )
    flows, waiting = Decoder().decode(data, A, NOW)
    assert waiting == 0 and [(f.src_port, f.dst_port) for f in flows] == [(1, 2)]


def test_two_raw_headers_in_one_sample_give_one_flow() -> None:
    a = raw(eth(ipv4("192.0.2.1", "198.51.100.2", 6, tcp(1, 2))))
    b = raw(eth(ipv4("192.0.2.3", "198.51.100.4", 6, tcp(3, 4))))
    assert one(datagram(flow_sample(a, b))).src_port == 1


def test_several_samples_in_order() -> None:
    s = [flow_sample(raw(eth(ipv4("192.0.2.1", "198.51.100.2", 6, tcp(n, 80))))) for n in range(1, 7)]
    flows, _ = Decoder().decode(datagram(*s), A, NOW)
    assert [f.src_port for f in flows] == [1, 2, 3, 4, 5, 6]
    assert Decoder().decode(datagram(), A, NOW) == ([], 0)  # no sample: no flow, no damage


@pytest.mark.parametrize("agent", [None, "192.0.2.14", "2001:db8::14"])
def test_the_agent_address_is_read_past_and_not_used(agent: str | None) -> None:
    sender = IP("2001:db8::99")  # sFlow over IPv6: read like IPv4 (P3-D8), not proven
    f = one(datagram(flow_sample(raw(eth(ipv4("192.0.2.1", "198.51.100.2", 6, tcp(1, 2))))), agent=agent), sender)
    assert f.exporter == sender


def test_a_decoder_keeps_nothing_for_sflow() -> None:
    d = Decoder()
    d.decode(GOOD, A, NOW)
    assert d._kept == {}  # sFlow has no templates: no exporter takes room among MAX_EXPORTERS


# --- damage: one ValueError, never another error, never a long loop -----------------------------------

def _cut_sample_body() -> bytes:
    s = flow_sample(raw(eth(ipv4("192.0.2.1", "198.51.100.2", 6, tcp(1, 2)))))
    return datagram(record(1, s[8:8 + 20]))


DAMAGED = [
    (b"\0\0\0\5", "damaged"),                                              # cut in the header
    (struct.pack("!II", 5, 3) + b"\0" * 40, "agent address type 3"),
    (datagram()[:-2], "damaged"),                                          # cut in the count
    (datagram(count=1), "count of 1 samples"),
    (datagram(count=0xFFFFFFFF), "count of 4294967295 samples"),
    (datagram(record(1, b"")[:4] + struct.pack("!I", 4000)), "a sample of 4000 bytes"),
    (_cut_sample_body(), "damaged"),                                       # a flow sample shorter than its fields
    (datagram(record(1, struct.pack("!IIIIIIII", 1, 3, 100, 1000, 0, 1, 2, 0xFFFFFFFF))), "count of 4294967295 records"),
    (datagram(record(1, struct.pack("!IIIIIIIIII", 1, 3, 100, 1000, 0, 1, 2, 1, 1, 999))), "a record of 999 bytes"),
    (datagram(flow_sample(record(1, struct.pack("!IIII", 1, 64, 0, 200) + b"\0" * 8))), "a sampled header of 200 bytes"),
    (datagram(flow_sample(record(1, struct.pack("!III", 1, 64, 0)))), "damaged"),  # a raw record cut short
    (datagram(flow_sample(raw(b"\x02\0\0\0\0\x01"))), "a sampled header cannot be read"),  # shorter than Ethernet
    (datagram(flow_sample(raw(b"\x45\0\0", proto=11))), "a sampled header cannot be read"),
    (datagram(expanded(record(1, b""))), "damaged"),                        # a raw record of no bytes
]


@pytest.mark.parametrize("data, words", DAMAGED)
def test_damage_is_one_plain_value_error(data: bytes, words: str) -> None:
    with pytest.raises(ValueError, match=words) as e:
        Decoder().decode(data, A, NOW)
    assert str(e.value).startswith(f"The sFlow datagram from {A} is damaged")


def test_damage_after_a_good_sample_gives_no_flows() -> None:
    good = flow_sample(raw(eth(ipv4("192.0.2.1", "198.51.100.2", 6, tcp(1, 2)))))
    with pytest.raises(ValueError):
        Decoder().decode(datagram(good, good, count=3), A, NOW)


def test_a_count_is_bounded_by_8_bytes_an_item() -> None:
    # 5 000 samples in 20 000 bytes: 4 bytes an item cannot hold an 8-byte sample header (P3 of the review)
    with pytest.raises(ValueError, match="count of 5000 samples does not fit"):
        Decoder().decode(datagram(count=5000) + b"\0" * 20000, A, NOW)
    s = record(1, struct.pack("!IIIIIIII", 1, 3, 100, 1000, 0, 1, 2, 3000) + b"\0" * 12000)
    with pytest.raises(ValueError, match="count of 3000 records does not fit"):
        Decoder().decode(datagram(s), A, NOW)
    assert Decoder().decode(datagram(*[record(2, b"")] * 3), A, NOW) == ([], 0)  # 8 bytes each: they fit


def test_absurd_counts_end_at_once() -> None:
    worst = datagram(count=0xFFFFFFFF) + b"\0" * 65000
    records = datagram(record(1, struct.pack("!IIIIIIII", 1, 3, 100, 1000, 0, 1, 2, 0x7FFFFFFF) + b"\0" * 60000))
    for data in (worst, records):
        t = time.perf_counter()
        with pytest.raises(ValueError, match="does not fit"):
            Decoder().decode(data, A, NOW)
        assert time.perf_counter() - t < 1


def test_many_empty_samples_are_read_quickly() -> None:
    # The largest datagram holds about 8 000 samples of 8 bytes: a loop bounded by the bytes received.
    data = datagram(*[record(2, b"")] * 8000)
    t = time.perf_counter()
    assert Decoder().decode(data, A, NOW) == ([], 0)
    assert time.perf_counter() - t < 1


def test_random_damage_never_escapes_as_another_error() -> None:
    rnd = random.Random(343)
    good = [GOOD,
            datagram(expanded(raw(eth(ipv6("2001:db8::1", "2001:db8::2", 17, udp(1, 2)), 0x86DD))), counter_sample()),
            datagram(flow_sample(raw(ipv4("192.0.2.1", "198.51.100.2", 6, tcp(1, 2)), 11), record(1001, b"\0" * 16)),
                     agent="2001:db8::14"),
            *[r[4] for r in lines("sflow-udp-ipv4-v5-flow.hex.txt")]]
    for _ in range(4000):
        data = bytearray(rnd.choice(good))
        for _ in range(rnd.randint(1, 4)):
            data[rnd.randrange(4, len(data))] = rnd.randrange(256)  # keep the version: sFlow it stays
        if rnd.random() < 0.3:
            data = data[:rnd.randrange(4, len(data))]
        try:
            flows, waiting = Decoder().decode(bytes(data), A, NOW)
        except ValueError:
            continue
        assert waiting == 0 and all(isinstance(f, Flow) and f.exporter == A for f in flows)


def test_a_packet_of_no_known_kind_names_sflow_too() -> None:
    with pytest.raises(ValueError, match=r"is not NetFlow 5, 9, IPFIX or sFlow 5\.$"):
        Decoder().decode(struct.pack("!II", 4, 1) + b"\0" * 40, A, NOW)


# --- .sampling_rate for NetFlow, the saved file, the constructor ------------------------------------------

def _v5(sampling: int) -> bytes:
    head = struct.pack("!HHIIIIBBH", 5, 1, 1_000_000, 1_700_000_000, 0, 1, 0, 0, sampling)
    rec = struct.pack("!4s4s4sHHIIIIHHxBBBHHBBxx", _p("192.0.2.1"), _p("198.51.100.2"), _p("192.0.2.254"),
                      1, 2, 3, 1500, 998_000, 1_000_000, 1234, 80, 0x1B, 6, 0, 0, 0, 24, 24)
    return head + rec


@pytest.mark.parametrize("sampling, rate", [(0, 0), (100, 100), ((1 << 14) | 100, 100), ((2 << 14) | 0x3FFF, 0x3FFF)])
def test_netflow5_header_interval_fills_sampling_rate(sampling: int, rate: int) -> None:
    # the top 2 bits are the mode, the other 14 the interval (P3-D4)
    assert one(_v5(sampling)).sampling_rate == rate


def test_netflow9_and_ipfix_say_no_rate() -> None:
    v9 = bytes.fromhex("0009 0002 000f4240 6553f100 00000001 00000000"
                       "0000 0018 0100 0004 0008 0004 000c 0004 0001 0004 0004 0001"
                       "0100 0014 c0000201 c6336402 000003e8 11 000000")
    assert one(v9).sampling_rate == 0


OLD_KEYS = ["exporter", "src", "dst", "src_port", "dst_port", "protocol", "bytes", "packets", "start", "end",
            "in_if", "out_if", "tos", "next_hop", "received"]


def test_dump_writes_the_rate_only_when_sent_and_load_accepts_a_file_without_it() -> None:
    old = dump(one(_v5(0)))
    assert list(old) == OLD_KEYS  # a flow with no rate is saved as 0.3.0 saved it
    f = one(GOOD)
    d = json.loads(json.dumps(dump(f)))
    assert list(d) == OLD_KEYS + ["sampling_rate"] and d["sampling_rate"] == 100
    assert dump(load(d)) == dump(f) and load(d).tos == 0xB9
    assert load(old).sampling_rate == 0
    assert load({**d, "sampling_rate": None}).sampling_rate == 0
    for bad in ("100", True, 1.5):
        with pytest.raises(ValueError, match="sampling_rate"):
            load({**d, "sampling_rate": bad})


def test_a_flow_built_as_before_has_no_rate() -> None:
    old = Flow(A, None, None, 0, 0, "", one(GOOD).bytes, 1, None, None, 0, 0, 0, None, one(GOOD).received)
    assert old.sampling_rate == 0
    assert Flow.__slots__[-1] == "sampling_rate"  # the last column of table(): the others keep their place


def test_table_shows_the_rate_last(capsys: pytest.CaptureFixture[str]) -> None:
    from bogolang.output import table
    table([one(GOOD)])
    head = capsys.readouterr().out.splitlines()[0].split()
    assert head[-2:] == ["received", "sampling_rate"] and head[0] == "exporter"


def test_bogo_doc_on_names_sflow() -> None:
    from bogolang import docs
    form, text, section = docs.words()["on"]
    assert "netflow event (NetFlow, IPFIX or sFlow)" in text and section == "8.10"


# --- through a listener: 127.0.0.1 and ::1 ------------------------------------------------------------------

UNICAST = lines("sflow-udp-ipv4-v5-flow-unicast.hex.txt")[2][4]  # six flow samples of one real switch
COUNTERS = lines("sflow-udp-ipv4-v5.hex.txt")[0][4]
ARP = lines("sflow-udp-ipv4-v5-flow.hex.txt")[0][4]


@pytest.mark.parametrize("family", ["IPv4", "IPv6"])
def test_on_netflow_hears_sflow_saves_and_replays(tmp_path: Path, family: str) -> None:
    port = v6_free_port() if family == "IPv6" else free_port()
    loop = "::1" if family == "IPv6" else "127.0.0.1"
    send = ("Tool6.snd.sendto(PACKET, (\"::1\", PORT))\n" if family == "IPv6" else "Tool.send_udp(PORT, PACKET)\n")
    top = ("class Tool6:\n    snd: socket.socket = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)\n"
           if family == "IPv6" else "")
    folder = tmp_path / "saved"
    body = """\
        seen: list[int] = []
        on netflow port PORT from LOOP as f:
            Main.seen.append(1)
            print("got", f.exporter, f.src, f.dst, f.protocol, f.bytes, f.packets, f.in_if, f.out_if, f.tos, f.sampling_rate)
            if len(Main.seen) == 6:
                stop_listening()
        """
    main = (send.replace("PACKET", "COUNTERS") + send.replace("PACKET", "ARP") + send.replace("PACKET", "BROKEN")
            + send + "Tool.show_counts(listen(20s))\n")
    text = prog(body, main, PORT=port, LOOP=f'ip"{loop}"', PACKET=_hex(UNICAST), COUNTERS=_hex(COUNTERS),
                ARP=_hex(ARP), BROKEN=_hex(UNICAST[:100]))
    text = text.replace("class Tool:", top + "class Tool:", 1)
    p1 = _build_and_run(tmp_path / "live", text, {"BOGO_SAVE_REPLAY": str(folder)}, timeout=60)
    assert p1.returncode == 0, _both(p1)
    want = [f"got {loop} 198.51.100.2 198.51.100.1 icmp 228B 1 521 0 0 100"] * 6
    assert _out(p1) == want, _both(p1)
    (c,) = _counts(p1)
    assert (c["received"], c["handled"], c["unreadable"], c["not_from"]) == (4, 6, 1, 0), c
    saved = [json.loads(s) for s in (folder / "listen" / "netflow.txt").read_text(encoding="utf-8").splitlines() if s]
    assert len(saved) == 6 and all(s["event"]["sampling_rate"] == 100 for s in saved)

    p2 = _build_and_run(tmp_path / "replay", prog(body, "Tool.show_counts(listen(20s))\n", PORT=port,
                                                  LOOP=f'ip"{loop}"'), {"BOGO_REPLAY": str(folder)}, timeout=60)
    assert p2.returncode == 0, _both(p2)
    assert _out(p2) == want, _both(p2)
