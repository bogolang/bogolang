"""Real packets of one virtual Junos switch, scrubbed (tests/real_packets, DESIGN.md 91.19).

Two halves:

1. The packets themselves, read with the tiny decoders of this file (a BER walk, an XDR walk of
   sFlow 5, a syslog header split, octet-count framing). This half does not import bogolang:
   every file must read whole, and every address in it must be one that a page may show.
2. What the readers of today do with these packets, called the way the scrub of part 2 called
   them, with no socket. These are THE STATE BEFORE PART 3 OF 0.4.0: part 3 (the listeners) is
   expected to change some of them, and must change them knowingly, with its section of DESIGN.md.
"""

from __future__ import annotations

import datetime
import ipaddress
import re
import struct
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent / "real_packets"


def lines(name: str) -> list[tuple[str, str, str, int, bytes]]:
    """(receive time, transport, sender, sender port, payload) of each line of a file."""
    out = []
    text = (HERE / name).read_text(encoding="ascii")
    rows = text.splitlines()
    assert rows[0].startswith("# format: "), name
    for row in rows[1:]:
        if not row.strip():
            continue
        t, transport, sender, port, hx = row.split(" ")
        out.append((t, transport, sender, int(port), bytes.fromhex(hx)))
    return out


def files(prefix: str) -> list[str]:
    return sorted(p.name for p in HERE.glob(prefix + "*.hex.txt"))


# ------------------------------------------------------------------ tiny decoders
def ber(data: bytes) -> list[tuple[int, bytes | list]]:
    """Whole BER or an AssertionError: every length exact, in its shortest form, nothing left."""
    out: list[tuple[int, bytes | list]] = []
    i = 0
    while i < len(data):
        tag, n = data[i], data[i + 1]
        i += 2
        if n & 0x80:
            k = n & 0x7F
            assert 1 <= k <= 4, "length form"
            n = int.from_bytes(data[i:i + k], "big")
            assert n >= 0x80 and n.bit_length() > 8 * (k - 1), "length not in its shortest form"
            i += k
        value = data[i:i + n]
        assert len(value) == n, "value runs past the end"
        i += n
        out.append((tag, ber(value) if tag & 0x20 else value))
    return out


def oid(b: bytes) -> str:
    parts, n = [], 0
    for c in b:
        n = (n << 7) | (c & 0x7F)
        if not c & 0x80:
            parts.append(n)
            n = 0
    first = parts.pop(0)
    a = min(first // 40, 2)
    return ".".join(map(str, [a, first - 40 * a] + parts))


def trap(data: bytes) -> tuple[int, bytes, int, list[tuple[str, int, bytes]]]:
    """(version, community, PDU tag, [(name, value tag, value)]) of a v1 or v2c message."""
    (top,) = ber(data)
    assert top[0] == 0x30
    version, community, pdu = top[1]  # type: ignore[misc]
    assert version[0] == 0x02 and community[0] == 0x04
    request, error, index, binds = pdu[1]
    assert binds[0] == 0x30
    out = []
    for tag, vb in binds[1]:
        assert tag == 0x30
        (nt, name), (vt, value) = vb
        assert nt == 0x06
        out.append((oid(name), vt, value))
    return int.from_bytes(version[1], "big"), community[1], pdu[0], out


def sflow(d: bytes) -> dict:
    """Walk an sFlow 5 datagram to its last byte. Sample and record types, and the typed fields."""
    i = 0

    def u32() -> int:
        nonlocal i
        (v,) = struct.unpack_from(">I", d, i)
        i += 4
        return v

    assert u32() == 5, "not sFlow 5"
    kind = u32()
    width = {1: 4, 2: 16}[kind]
    out: dict = {"agent": ipaddress.ip_address(d[i:i + width]), "samples": [], "records": [],
                 "addresses": [], "macs": [], "ethertypes": [], "icmp": []}
    i += width
    u32(), u32(), u32()  # sub-agent, sequence, uptime
    for _ in range(u32()):
        fmt, length = u32(), u32()
        end = i + length
        out["samples"].append(fmt)
        if fmt == 1:  # flow sample
            for _ in range(7):
                u32()
        elif fmt == 2:  # counter sample
            u32(), u32()
        else:
            pytest.fail(f"sample type {fmt}")
        for _ in range(u32()):
            rfmt, rlen = u32(), u32()
            rend = i + rlen
            out["records"].append((fmt, rfmt))
            if (fmt, rfmt) == (1, 1):  # raw packet header
                u32(), u32(), u32()
                hl = u32()
                h = d[i:i + hl]
                out["macs"] += [h[0:6], h[6:12]]
                et = struct.unpack_from(">H", h, 12)[0]
                out["ethertypes"].append(et)
                if et == 0x0800:
                    out["addresses"] += [ipaddress.ip_address(h[26:30]), ipaddress.ip_address(h[30:34])]
                    if h[23] == 1:  # ICMP: its type
                        out["icmp"].append(h[34])
                elif et == 0x0806:
                    out["macs"] += [h[22:28], h[32:38]]
                    out["addresses"] += [ipaddress.ip_address(h[28:32]), ipaddress.ip_address(h[38:42])]
                i += (hl + 3) // 4 * 4
            else:
                i = rend
            assert i == rend, "record length"
        assert i == end, "sample length"
    assert i == len(d), "bytes left after the last sample"
    return out


def frames(stream: bytes) -> list[bytes]:
    """RFC 6587 3.4.1: MSG-LEN SP SYSLOG-MSG, again and again; no byte may be left."""
    out, i = [], 0
    while i < len(stream):
        m = re.match(rb"([1-9][0-9]*) ", stream[i:i + 12])
        assert m, f"no octet count at byte {i}"
        n = int(m[1])
        start = i + len(m[0])
        assert start + n <= len(stream), "a frame runs past the end"
        out.append(stream[start:start + n])
        i = start + n
    return out


_5424 = re.compile(rb"<(\d{1,3})>1 (\S+) (\S+) (\S+) (\S+) (\S+) (-|\[.*?(?<!\\)\](?:\[.*?(?<!\\)\])*)(?: (.*))?$", re.S)
_3164 = re.compile(rb"<(\d{1,3})>([A-Z][a-z]{2} [ \d]\d \d\d:\d\d:\d\d) (\S+) (.*)$", re.S)


def syslog(m: bytes) -> dict:
    """Split a syslog message into its header fields (RFC 5424 or the plain form of RFC 3164)."""
    x = _5424.match(m)
    if x:
        return {"form": "5424", "pri": int(x[1]), "time": x[2], "host": x[3], "app": x[4], "procid": x[5],
                "msgid": x[6], "sd": x[7], "msg": x[8] or b""}
    x = _3164.match(m)
    assert x, m[:40]
    return {"form": "3164", "pri": int(x[1]), "time": x[2], "host": x[3], "msg": x[4]}


# ------------------------------------------------------------------ addresses
_V4 = re.compile(r"(?<![\d.])(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(?!\d|\.\d)")  # a full stop after it ends a sentence
_V6 = re.compile(r"(?<![\w:.])((?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4})(?![\w:])")
_MAC = re.compile(r"(?<![0-9A-Fa-f:-])((?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2})(?![0-9A-Fa-f:-])"
                  r"|(?<![0-9A-Fa-f.])([0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4})(?![0-9A-Fa-f.])")
_DOC = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")]


def allowed(a: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """A document range, link-local, multicast or loopback."""
    return any(a in n for n in _DOC if n.version == a.version) or a.is_link_local or a.is_multicast or a.is_loopback


def mac_allowed(mac: bytes) -> bool:
    """Made up (locally administered), broadcast or zero."""
    return mac[0] & 0x03 == 0x02 or mac == b"\xff" * 6 or mac == bytes(6)


def text_macs(s: str) -> list[bytes]:
    return [bytes.fromhex(re.sub("[:.-]", "", m[1] or m[2])) for m in _MAC.finditer(s)]


def text_addresses(s: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    found: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for m in _V4.finditer(s):
        try:
            found.append(ipaddress.IPv4Address(m[1]))
        except ValueError:
            pass
    for m in _V6.finditer(s):
        try:
            found.append(ipaddress.IPv6Address(m[1]))
        except ValueError:
            pass
    return found


# ------------------------------------------------------------------ half 1: the files read whole
ALL = files("")
TRAP_OIDS = ["1.3.6.1.4.1.2636.4.5.0.1", "1.3.6.1.6.3.1.1.5.3", "1.3.6.1.6.3.1.1.5.4", "1.3.6.1.6.3.1.1.5.1",
             "1.3.6.1.6.3.1.1.5.2", "1.3.6.1.4.1.2636.4.5.0.1", "1.3.6.1.6.3.1.1.5.5"]
SNMP_TRAP_OID = "1.3.6.1.6.3.1.1.4.1.0"


# Lines of each file, and messages of each TCP stream, as the README states them.
LINES = {"syslog-udp-ipv4-rfc3164.hex.txt": 23, "syslog-udp-ipv6-rfc3164.hex.txt": 23,
         "syslog-udp-ipv4-rfc5424.hex.txt": 23, "syslog-udp-ipv6-rfc5424.hex.txt": 23,
         "syslog-tcp-ipv4-rfc3164.hex.txt": 18, "syslog-tcp-ipv6-rfc3164.hex.txt": 19,
         "syslog-tcp-ipv4-rfc5424.hex.txt": 18, "syslog-tcp-ipv6-rfc5424.hex.txt": 18,
         "trap-udp-ipv4-v2c.hex.txt": 7, "trap-udp-ipv6-v2c.hex.txt": 7,
         "sflow-udp-ipv4-v5.hex.txt": 6, "sflow-udp-ipv4-v5-flow.hex.txt": 6,
         "sflow-udp-ipv4-v5-flow-unicast.hex.txt": 6}
MESSAGES = {"syslog-tcp-ipv4-rfc3164.hex.txt": 30, "syslog-tcp-ipv6-rfc3164.hex.txt": 31,
            "syslog-tcp-ipv4-rfc5424.hex.txt": 31, "syslog-tcp-ipv6-rfc5424.hex.txt": 30}


def readme_table() -> dict[str, str]:
    """{file: its Lines cell} of the table in the README."""
    rows = re.findall(r"^\| `([^`]+)` \| ([^|]+) \|", (HERE / "README.md").read_text(encoding="utf-8"), re.M)
    assert len(rows) == len(dict(rows)), "a file named twice in the README table"
    return {name: cell.strip() for name, cell in rows}


def test_the_folder_holds_the_thirteen_files_and_its_readme() -> None:
    assert len(ALL) == 13
    assert (HERE / "README.md").is_file()
    assert {n.split("-")[0] for n in ALL} == {"syslog", "trap", "sflow"}
    assert sorted(p.name for p in HERE.iterdir()) == sorted(ALL + ["README.md"])  # nothing else


def test_the_readme_table_names_every_file_and_no_other() -> None:
    table = readme_table()
    assert sorted(table) == ALL, (sorted(set(ALL) - set(table)), sorted(set(table) - set(ALL)))


@pytest.mark.parametrize("name", ALL)
def test_every_file_has_the_lines_and_messages_the_readme_states(name: str) -> None:
    rows = lines(name)
    assert len(rows) == LINES[name]
    unit = "chunks" if name.startswith("syslog-tcp") else "datagrams" if name.startswith("sflow") else "packets"
    cell = f"{LINES[name]} {unit}"
    if name in MESSAGES:
        assert len(frames(b"".join(r[4] for r in rows))) == MESSAGES[name]
        cell += f", {MESSAGES[name]} messages"
    assert readme_table()[name] == cell


@pytest.mark.parametrize("name", ALL + ["README.md"])
def test_every_file_is_plain_ascii_with_lf_line_ends(name: str) -> None:
    data = (HERE / name).read_bytes()
    assert b"\r" not in data and data.endswith(b"\n") and not data.endswith(b"\n\n")
    if name != "README.md":
        data.decode("ascii")


@pytest.mark.parametrize("name", files("trap"))
def test_every_trap_is_whole_ber_version_2c_with_the_expected_trap_oids(name: str) -> None:
    seen = []
    for t, transport, sender, port, data in lines(name):
        assert transport == "udp"
        version, community, pdu, binds = trap(data)
        assert version == 1 and pdu == 0xA7  # v2c, SNMPv2-Trap: no version 3 packet is here
        assert community == b"public"
        assert binds[0][0] == "1.3.6.1.2.1.1.3.0" and binds[0][1] == 0x43  # sysUpTime.0, TimeTicks
        assert binds[1][0] == SNMP_TRAP_OID and binds[1][1] == 0x06
        seen.append(oid(binds[1][2]))
    assert seen == TRAP_OIDS


TCP_SPLIT = {"syslog-tcp-ipv4-rfc3164.hex.txt": 0, "syslog-tcp-ipv6-rfc3164.hex.txt": 0,
             "syslog-tcp-ipv4-rfc5424.hex.txt": 1, "syslog-tcp-ipv6-rfc5424.hex.txt": 1}


@pytest.mark.parametrize("name", files("syslog-tcp"))
def test_every_tcp_stream_cuts_into_whole_frames(name: str) -> None:
    rows = lines(name)
    assert {r[1] for r in rows} == {"tcp"} and len({(r[2], r[3]) for r in rows}) == 1  # one connection
    stream = b"".join(r[4] for r in rows)
    msgs = frames(stream)
    assert 25 <= len(msgs) <= 40
    edges, o = set(), 0
    for m in msgs:
        edges.add(o)
        o += len(str(len(m))) + 1 + len(m)
    cut, o = 0, 0
    for r in rows[:-1]:
        o += len(r[4])
        cut += o not in edges
    assert cut == TCP_SPLIT[name]  # a message split across two chunks, as captured (plain form: none seen)
    form = "5424" if "5424" in name else "3164"
    for m in msgs:
        f = syslog(m)
        assert f["form"] == form and f["host"] == b"lab-sw"
        assert not m.endswith((b"\n", b"\x00"))
    if form == "3164":
        assert re.search(rb"Connection to host: \S+ is successful after #7$", syslog(msgs[0])["msg"])


@pytest.mark.parametrize("name", files("syslog-udp"))
def test_every_udp_syslog_packet_splits_into_its_header(name: str) -> None:
    form = "5424" if "5424" in name else "3164"
    for t, transport, sender, port, data in lines(name):
        assert transport == "udp" and port == 514
        f = syslog(data)
        assert f["form"] == form and f["host"] == b"lab-sw"


SFLOW = {
    "sflow-udp-ipv4-v5.hex.txt": [([2], [(2, 1), (2, 2)], [])] * 6,
    "sflow-udp-ipv4-v5-flow.hex.txt": [([1, 2], [(1, 1), (1, 1001), (2, 1), (2, 2)], [0x0806]),
                                       ([1], [(1, 1), (1, 1001)], [0x0800]),
                                       ([1], [(1, 1), (1, 1001)], [0x0800]),
                                       ([1, 1], [(1, 1), (1, 1001)] * 2, [0x0800] * 2),
                                       ([1, 1], [(1, 1), (1, 1001)] * 2, [0x0800] * 2),
                                       ([1], [(1, 1), (1, 1001)], [0x0800])],
    "sflow-udp-ipv4-v5-flow-unicast.hex.txt": [([1] * n, [(1, 1), (1, 1001)] * n, [0x0800] * n) for n in (2, 1, 6, 2, 3, 1)],
}


@pytest.mark.parametrize("name", files("sflow"))
def test_every_sflow_datagram_walks_to_its_end(name: str) -> None:
    got = []
    for t, transport, sender, port, data in lines(name):
        assert transport == "udp"
        s = sflow(data)
        assert str(s["agent"]) == sender == "192.0.2.14"
        got.append((s["samples"], s["records"], s["ethertypes"]))
    assert got == SFLOW[name]


def test_the_unicast_flow_samples_are_echo_requests_and_replies_between_two_made_up_macs() -> None:
    """Window 5: only frames that entered the sampled port, addressed to the switch itself, none a broadcast."""
    icmp, macs, addresses = [], set(), set()
    for t, transport, sender, port, data in lines("sflow-udp-ipv4-v5-flow-unicast.hex.txt"):
        s = sflow(data)
        icmp.append(s["icmp"])
        macs.update(zip(s["macs"][0::2], s["macs"][1::2]))
        addresses.update(zip(s["addresses"][0::2], s["addresses"][1::2]))
    assert icmp == [[0, 0], [0], [0] * 6, [8, 8], [8] * 3, [8]]  # 9 echo replies, then 6 echo requests
    assert macs == {(bytes.fromhex("02005e100001"), bytes.fromhex("02005e100002"))}  # (destination, source)
    assert addresses == {(ipaddress.ip_address("198.51.100.2"), ipaddress.ip_address("198.51.100.1"))}  # (source, destination)


@pytest.mark.parametrize("name", ALL + ["README.md"])
def test_every_address_is_one_a_page_may_show(name: str) -> None:
    bad: list[str] = []
    if name == "README.md":
        texts = [(HERE / name).read_text(encoding="utf-8")]
        typed: list = []
    else:
        rows = lines(name)
        texts = [r[4].decode("latin-1") for r in rows]
        typed = [ipaddress.ip_address(r[2]) for r in rows]
        if name.startswith("trap"):
            for r in rows:
                typed += [ipaddress.IPv4Address(v) for _, vt, v in trap(r[4])[3] if vt == 0x40]
        if name.startswith("sflow"):
            for r in rows:
                s = sflow(r[4])
                typed += [s["agent"], *s["addresses"]]
                for mac in s["macs"]:  # made-up MACs are locally administered; broadcast and zero kept
                    if not mac_allowed(mac):
                        bad.append(mac.hex())
        if name.startswith("syslog-tcp"):
            texts.append(b"".join(r[4] for r in rows).decode("latin-1"))
    for a in typed + [a for s in texts for a in text_addresses(s)]:
        if not allowed(a):
            bad.append(str(a))
    bad += [m.hex() for s in texts for m in text_macs(s) if not mac_allowed(m)]
    assert bad == []


# ------------------------------------------------------------------ half 2: the state before part 3 of 0.4.0
# Called as the scrub of part 2 called them: logs.packet_event, traps.decode, netflow.Decoder().decode.
# No socket is opened. Part 3 is expected to change some of these pins: change them knowingly.


def _when(t: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(t)


@pytest.mark.parametrize("name", files("syslog-udp"))
def test_state_before_part3_every_udp_syslog_packet_is_read(name: str) -> None:
    from bogolang import logs
    from bogolang.net import IP

    for t, transport, sender, port, data in lines(name):
        e = logs.packet_event(data, IP(sender), _when(t))
        assert e.device == "lab-sw"
        assert 0 <= e.severity <= 7 and e.severity == syslog(data)["pri"] % 8
        assert e.message


@pytest.mark.parametrize("name", [n for n in files("syslog-udp") if "5424" in n])
def test_rfc5424_msgid_fills_code_and_mnemonic_and_structured_data_stays_in_raw(name: str) -> None:
    # Changed on purpose by step 3b of 0.4.0 (DESIGN.md 91.20, P3-B9). Before part 3 this pin was
    # test_state_before_part3_rfc5424_loses_its_msgid_and_structured_data: .code and .mnemonic were empty
    # for every packet, so the MSGID of 14 and the structured data of 12 of the 23 packets of each file
    # were in .raw only. Now the MSGID fills .code and .mnemonic (no Cisco code is in these messages);
    # a nil MSGID (-) fills nothing; the structured data is still in .raw only. The switch sent one MSGID of 33
    # characters in each UDP file, UI_CONFIGURATION_REVISION_UPDATED, one more than RFC 5424 6.2.7 allows: it is kept
    # (fix round of step 3b, R9 as ruled on 2026-12-17), so all 14 are kept.
    from bogolang import logs
    from bogolang.net import IP

    msgid_kept = sd_in_raw_only = too_long = 0
    for t, transport, sender, port, data in lines(name):
        f = syslog(data)
        e = logs.packet_event(data, IP(sender), _when(t))
        msgid = "" if f["msgid"] == b"-" else f["msgid"].decode("utf-8")
        too_long += len(f["msgid"]) > 32
        assert e.code == msgid and e.mnemonic == msgid
        assert e.message == f["msg"].decode("utf-8").strip()  # the free text only
        assert e.raw == data.decode("utf-8")
        if f["sd"] != b"-":
            assert f["sd"].decode("utf-8") not in repr([getattr(e, k) for c in type(e).__mro__ for k in getattr(c, "__slots__", ()) if k != "raw"])
        msgid_kept += msgid != ""
        sd_in_raw_only += f["sd"] != b"-"
    assert (msgid_kept, too_long, sd_in_raw_only) == (14, 1, 12)  # of 23 packets in each file; 1 of 33 characters


TRAP_KINDS = {"1.3.6.1.4.1.2636.4.5.0.1": ["timeticks", "bytes", "integer", "text", "text", "oid"],
              "1.3.6.1.6.3.1.1.5.3": ["integer", "integer", "integer", "text"],
              "1.3.6.1.6.3.1.1.5.4": ["integer", "integer", "integer", "text"],
              "1.3.6.1.6.3.1.1.5.1": [], "1.3.6.1.6.3.1.1.5.2": [], "1.3.6.1.6.3.1.1.5.5": []}


@pytest.mark.parametrize("name", files("trap"))
def test_state_before_part3_every_v2c_trap_is_read_with_these_value_kinds(name: str) -> None:
    from bogolang import traps
    from bogolang.net import IP

    seen = []
    for t, transport, sender, port, data in lines(name):
        tr, community, answer = traps.decode(data, IP(sender), _when(t))
        assert community == "public" and answer is None
        assert tr.uptime is not None
        assert [v.kind for v in tr.values] == TRAP_KINDS[tr.oid]
        seen.append(tr.oid)
    assert seen == TRAP_OIDS


SFLOW_FLOWS = {"sflow-udp-ipv4-v5.hex.txt": [0] * 6,                    # counter samples only: skipped (P3-D3)
               "sflow-udp-ipv4-v5-flow.hex.txt": [0, 1, 1, 2, 2, 1],       # the first sampled frame is ARP (P3-D5)
               "sflow-udp-ipv4-v5-flow-unicast.hex.txt": [2, 1, 6, 2, 3, 1]}


@pytest.mark.parametrize("name", files("sflow"))
def test_every_sflow_flow_sample_of_an_ip_frame_is_a_flow(name: str) -> None:
    # Changed on purpose by step 3d of 0.4.0 (DESIGN.md 91.20, P3-D1). Before part 3 this pin was
    # test_state_before_part3_every_sflow_datagram_is_refused: every datagram of the three files was refused with
    # "The packet from ADDRESS is not NetFlow 5, 9 or IPFIX.". Now each flow sample of an IPv4 frame is a Flow,
    # read from its sampled header, and nothing is unreadable.
    from bogolang import netflow
    from bogolang.net import IP

    got, flows = [], []
    for t, transport, sender, port, data in lines(name):
        fl, waiting = netflow.Decoder().decode(data, IP(sender), _when(t))
        assert waiting == 0
        got.append(len(fl))
        flows += fl
    assert got == SFLOW_FLOWS[name]
    unicast = "unicast" in name
    for f in flows:
        assert str(f.exporter) == "192.0.2.14"  # the UDP sender of the saved line (P3-D6)
        assert (str(f.src), str(f.dst)) == ("198.51.100.2", "198.51.100.1" if unicast else "198.51.100.255")
        assert (f.protocol, f.src_port, f.dst_port, f.packets, f.tos) == ("icmp", 0, 0, 1, 0)
        assert (int(f.bytes.value), f.sampling_rate, f.in_if) == (228, 100, 521)  # the IPv4 total length (R1)
        assert f.out_if == 0  # the output word is 0 (unicast) or 0x80000000, format 2 (broadcast): no single interface
        assert f.start is None and f.end is None and f.next_hop is None
