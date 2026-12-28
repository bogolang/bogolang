"""Decoding of SNMP trap packets. Packets are built here; nothing is sent or received."""
from __future__ import annotations

import json
import os
import random
from datetime import datetime, timezone
from typing import Any

import pytest

pytest.importorskip("pysnmp")

from pyasn1.codec.ber import decoder, encoder  # noqa: E402
from pysnmp.proto import api  # noqa: E402

from bogolang.net import IP  # noqa: E402
from bogolang.traps import Trap, decode, dump, load  # noqa: E402
from bogolang.units import Duration  # noqa: E402

v1, v2c = api.v1, api.v2c
SRC = IP("192.0.2.10")
WHEN = datetime(2026, 11, 17, 8, 30, 0, tzinfo=timezone.utc)
COMMUNITY = "example"


def _msg(mod: Any, pdu: Any, community: str = COMMUNITY) -> bytes:
    m = mod.Message()
    mod.apiMessage.set_defaults(m)
    mod.apiMessage.set_community(m, community)
    mod.apiMessage.set_pdu(m, pdu)
    return bytes(encoder.encode(m))


def _v1_trap(generic: int, specific: int = 0, binds: list[tuple[str, Any]] | None = None) -> bytes:
    pdu = v1.TrapPDU()
    v1.apiTrapPDU.set_defaults(pdu)
    v1.apiTrapPDU.set_enterprise(pdu, (1, 3, 6, 1, 4, 1, 32473, 1))
    v1.apiTrapPDU.set_agent_address(pdu, "192.0.2.10")
    v1.apiTrapPDU.set_generic_trap(pdu, generic)
    v1.apiTrapPDU.set_specific_trap(pdu, specific)
    v1.apiTrapPDU.set_timestamp(pdu, 12345)
    v1.apiTrapPDU.set_varbinds(pdu, [(v1.ObjectIdentifier(o), v) for o, v in binds or []])
    return _msg(v1, pdu)


V2_BINDS: list[tuple[str, Any]] = [
    ("1.3.6.1.2.1.2.2.1.1.3", v2c.Integer(3)),
    ("1.3.6.1.2.1.2.2.1.10.3", v2c.Counter32(4000000000)),
    ("1.3.6.1.2.1.31.1.1.1.6.3", v2c.Counter64(2**40)),
    ("1.3.6.1.2.1.2.2.1.5.3", v2c.Gauge32(1000000000)),
    ("1.3.6.1.2.1.1.3.0.9", v2c.TimeTicks(500)),
    ("1.3.6.1.2.1.2.2.1.2.3", v2c.OctetString("GigabitEthernet0/3")),
    ("1.3.6.1.2.1.2.2.1.6.3", v2c.OctetString(bytes.fromhex("001a2b3c4d5e"))),
    ("1.3.6.1.2.1.1.2.0", v2c.ObjectIdentifier("1.3.6.1.4.1.32473.2")),
    ("1.3.6.1.2.1.4.20.1.1.192.0.2.10", v2c.IpAddress("192.0.2.10")),
]
WANT_V2 = [
    ("1.3.6.1.2.1.2.2.1.1.3", "integer", "3"),
    ("1.3.6.1.2.1.2.2.1.10.3", "counter", "4000000000"),
    ("1.3.6.1.2.1.31.1.1.1.6.3", "counter", str(2**40)),
    ("1.3.6.1.2.1.2.2.1.5.3", "gauge", "1000000000"),
    ("1.3.6.1.2.1.1.3.0.9", "timeticks", "500"),
    ("1.3.6.1.2.1.2.2.1.2.3", "text", "GigabitEthernet0/3"),
    ("1.3.6.1.2.1.2.2.1.6.3", "bytes", "00:1a:2b:3c:4d:5e"),
    ("1.3.6.1.2.1.1.2.0", "oid", "1.3.6.1.4.1.32473.2"),
    ("1.3.6.1.2.1.4.20.1.1.192.0.2.10", "ip", "192.0.2.10"),
]


def _v2_pdu(kind: Any, binds: list[tuple[str, Any]], uptime: bool = True, trap_oid: bool = True) -> Any:
    pdu = kind()
    v2c.apiPDU.set_defaults(pdu)
    v2c.apiPDU.set_request_id(pdu, 4242)
    head: list[tuple[str, Any]] = []
    if uptime:
        head.append(("1.3.6.1.2.1.1.3.0", v2c.TimeTicks(98765)))
    if trap_oid:
        head.append(("1.3.6.1.6.3.1.1.4.1.0", v2c.ObjectIdentifier("1.3.6.1.6.3.1.1.5.3")))
    v2c.apiPDU.set_varbinds(pdu, [(v2c.ObjectIdentifier(o), v) for o, v in head + binds])
    return pdu


def _triples(t: Trap) -> list[tuple[str, str, str]]:
    return [(v.oid, v.kind, v.text) for v in t.values]


# --- version 1 -------------------------------------------------------------------------------

def test_v1_generic_trap() -> None:
    t, community, reply = decode(_v1_trap(2, binds=[("1.3.6.1.2.1.2.2.1.1.3", v1.Integer(3))]), SRC, WHEN)
    assert t.oid == "1.3.6.1.6.3.1.1.5.3"  # linkDown
    assert t.uptime is not None and t.uptime.value == pytest.approx(123.45)
    assert _triples(t) == [("1.3.6.1.2.1.2.2.1.1.3", "integer", "3")]
    assert community == COMMUNITY and reply is None
    assert t.source == SRC and t.device == "" and t.received.to_python() == WHEN


@pytest.mark.parametrize("generic", range(6))
def test_v1_each_generic(generic: int) -> None:
    assert decode(_v1_trap(generic), SRC, WHEN)[0].oid == f"1.3.6.1.6.3.1.1.5.{generic + 1}"


def test_v1_enterprise_trap_and_v1_kinds() -> None:
    binds = [("1.3.6.1.4.1.32473.1.1", v1.Counter(7)), ("1.3.6.1.4.1.32473.1.2", v1.Gauge(8)),
             ("1.3.6.1.4.1.32473.1.3", v1.TimeTicks(9)), ("1.3.6.1.4.1.32473.1.4", v1.IpAddress("192.0.2.20")),
             ("1.3.6.1.4.1.32473.1.5", v1.OctetString("up")),
             ("1.3.6.1.4.1.32473.1.6", v1.ObjectIdentifier("1.3.6.1.4.1.32473.9"))]
    t, _, _ = decode(_v1_trap(6, 17, binds), SRC, WHEN)
    assert t.oid == "1.3.6.1.4.1.32473.1.0.17"
    assert [(v.kind, v.text) for v in t.values] == [
        ("counter", "7"), ("gauge", "8"), ("timeticks", "9"), ("ip", "192.0.2.20"), ("text", "up"),
        ("oid", "1.3.6.1.4.1.32473.9")]


def test_v1_unknown_generic_number() -> None:
    with pytest.raises(ValueError, match="generic trap number 9"):
        decode(_v1_trap(9), SRC, WHEN)


# --- version 2c ------------------------------------------------------------------------------

def test_v2c_trap_all_kinds() -> None:
    t, community, reply = decode(_msg(v2c, _v2_pdu(v2c.SNMPv2TrapPDU, V2_BINDS)), SRC, WHEN)
    assert t.oid == "1.3.6.1.6.3.1.1.5.3"
    assert t.uptime == Duration(987.65, "s")
    assert _triples(t) == WANT_V2  # sysUpTime and snmpTrapOID are not repeated
    assert community == COMMUNITY and reply is None
    assert t.values[1].number == 4000000000


def test_v2c_without_uptime() -> None:
    t, _, _ = decode(_msg(v2c, _v2_pdu(v2c.SNMPv2TrapPDU, [], uptime=False)), SRC, WHEN)
    assert t.uptime is None and t.oid == "1.3.6.1.6.3.1.1.5.3" and t.values == []


def test_v2c_without_trap_oid() -> None:
    with pytest.raises(ValueError, match="no snmpTrapOID"):
        decode(_msg(v2c, _v2_pdu(v2c.SNMPv2TrapPDU, V2_BINDS, trap_oid=False)), SRC, WHEN)


def test_v2c_inform_is_acknowledged() -> None:
    t, community, reply = decode(_msg(v2c, _v2_pdu(v2c.InformRequestPDU, V2_BINDS[:2])), SRC, WHEN)
    assert t.oid == "1.3.6.1.6.3.1.1.5.3" and community == COMMUNITY
    assert reply is not None
    assert int(api.decodeMessageVersion(reply)) == api.SNMP_VERSION_2C
    msg, rest = decoder.decode(reply, asn1Spec=v2c.Message())
    assert rest == b""
    assert str(v2c.apiMessage.get_community(msg)) == COMMUNITY
    pdu = v2c.apiMessage.get_pdu(msg)
    assert pdu.tagSet == v2c.ResponsePDU.tagSet
    assert int(v2c.apiPDU.get_request_id(pdu)) == 4242
    assert int(v2c.apiPDU.get_error_status(pdu)) == 0 and int(v2c.apiPDU.get_error_index(pdu)) == 0
    got = [(str(o), v.prettyPrint()) for o, v in v2c.apiPDU.get_varbinds(pdu)]
    sent = _v2_pdu(v2c.InformRequestPDU, V2_BINDS[:2])
    assert got == [(str(o), v.prettyPrint()) for o, v in v2c.apiPDU.get_varbinds(sent)]


# --- literal packets, written by hand from the BER rules, not by the library ---------------

# v2c trap, community "example", request-id 1: sysUpTime.0 = 100, snmpTrapOID.0 = linkDown, ifIndex.2 = 2
V2C_LINKDOWN = bytes.fromhex(
    "3052" "020101" "04076578616d706c65"
    "a744" "020101" "020100" "020100"
    "3039"
    "300d" "06082b06010201010300" "430164"
    "3017" "060a2b060106030101040100" "06092b0601060301010503"
    "300f" "060a2b060102010202010102" "020102"
)

# v1 trap, community "example", enterprise 1.3.6.1.4.1.32473, agent 192.0.2.1, specific 7, time 300
V1_ENTERPRISE = bytes.fromhex(
    "302a" "020100" "04076578616d706c65"
    "a41c" "06082b06010401" "81fd59" "4004c0000201" "020106" "020107" "4302012c" "3000"
)


def test_literal_v2c_packet() -> None:
    t, community, reply = decode(V2C_LINKDOWN, SRC, WHEN)
    assert (t.oid, t.uptime, community, reply) == ("1.3.6.1.6.3.1.1.5.3", Duration(1, "s"), "example", None)
    assert _triples(t) == [("1.3.6.1.2.1.2.2.1.1.2", "integer", "2")]


def test_literal_v1_packet() -> None:
    t, community, _ = decode(V1_ENTERPRISE, SRC, WHEN)
    assert (t.oid, t.uptime, community, t.values) == ("1.3.6.1.4.1.32473.0.7", Duration(3, "s"), "example", [])


# --- what is not a trap ----------------------------------------------------------------------

def _get_request(mod: Any) -> bytes:
    pdu = mod.GetRequestPDU()
    mod.apiPDU.set_defaults(pdu)
    mod.apiPDU.set_varbinds(pdu, [(mod.ObjectIdentifier("1.3.6.1.2.1.1.5.0"), mod.Null(""))])
    return _msg(mod, pdu)


# start of an SNMPv3 message: SEQUENCE, version 3, then msgGlobalData
V3_START = bytes.fromhex("303e020103301102042f0c8a63020300ffe3040104020103")


@pytest.mark.parametrize("data, words", [
    (b"", "empty"),
    (b"\x00" * 70000, "larger than any UDP packet"),
    (b"hello, this is not SNMP at all", "not SNMP"),
    (V2C_LINKDOWN[:40], "damaged"),
    (V2C_LINKDOWN[:-1], "damaged"),
    (V2C_LINKDOWN + b"\x05\x00", "not SNMP|bytes after the end"),  # pysnmp's version reader refuses it first
    (V2C_LINKDOWN + b"\x00\x00", "not SNMP|bytes after the end"),
    (_get_request(v2c), "GetRequestPDU, not a trap"),
    (_get_request(v1), "GetRequestPDU, not a trap"),
    (bytes.fromhex("3006020105040100"), "unknown version"),
])
def test_not_a_trap(data: bytes, words: str) -> None:
    with pytest.raises(ValueError, match=words) as e:
        decode(data, SRC, WHEN)
    assert COMMUNITY not in str(e.value) and chr(0x2014) not in str(e.value)
    assert type(e.value) is ValueError and e.value.__cause__ is None
    assert e.value.__context__ is None or e.value.__suppress_context__  # no pyasn1 error shown behind it


def test_v3_without_a_login_is_not_verified() -> None:
    """Changed on purpose in step 3c (DESIGN.md 91.20): before it, a version 3 packet was refused as "not read in
    this version" and counted unreadable. Now one from a sender with no stored version 3 login is NotVerified,
    which the listener counts in .not_from (P3-C2). tests/test_traps_v3.py tests the rest."""
    from bogolang.traps import NotVerified
    with pytest.raises(NotVerified, match="no stored version 3 login"):
        decode(V3_START, SRC, WHEN)


def test_random_and_cut_packets_give_value_error_only() -> None:
    rnd = random.Random(7)
    good = _msg(v2c, _v2_pdu(v2c.InformRequestPDU, V2_BINDS))
    samples = [os.urandom(n) for n in (1, 2, 5, 50, 500, 1500, 65000)]
    samples += [good[:n] for n in range(len(good))]
    for _ in range(300):  # flip one byte of a good packet
        b = bytearray(good)
        b[rnd.randrange(len(b))] = rnd.randrange(256)
        samples.append(bytes(b))
    for data in samples:
        try:
            decode(data, SRC, WHEN)
        except ValueError as e:
            assert COMMUNITY not in str(e)


# --- the community stays out; dump and load --------------------------------------------------

def test_repr_short_without_community() -> None:
    t, _, _ = decode(_msg(v2c, _v2_pdu(v2c.SNMPv2TrapPDU, V2_BINDS)), SRC, WHEN)
    assert repr(t) == "Trap(1.3.6.1.6.3.1.1.5.3 from 192.0.2.10, 9 values, at 2026-11-17 08:30:00 UTC)"
    t.device = "edge-1"
    assert "edge-1 (192.0.2.10)" in repr(t) and COMMUNITY not in repr(t)


def test_dump_load_round_trip() -> None:
    t, _, _ = decode(_msg(v2c, _v2_pdu(v2c.SNMPv2TrapPDU, V2_BINDS)), SRC, WHEN)
    t.device = "edge-1"
    d = dump(t)
    text = json.dumps(d)
    assert COMMUNITY not in text
    back = load(json.loads(text))
    assert (back.source, back.device, back.oid, back.uptime, back.received) == (
        t.source, t.device, t.oid, t.uptime, t.received)
    assert _triples(back) == _triples(t)
    t2, _, _ = decode(_msg(v2c, _v2_pdu(v2c.SNMPv2TrapPDU, [], uptime=False)), SRC, WHEN)
    assert load(json.loads(json.dumps(dump(t2)))).uptime is None


@pytest.mark.parametrize("change", [
    {"oid": None}, {"source": "not an address"}, {"values": [["1.3", "integer"]]}, {"values": "x"},
    {"uptime_ticks": "100"}, {"uptime_ticks": True}, {"received": "2026-11-17 08:30"}, {"received": "yesterday"},
])
def test_load_damaged(change: dict[str, object]) -> None:
    t, _, _ = decode(V2C_LINKDOWN, SRC, WHEN)
    with pytest.raises(ValueError, match="saved trap is damaged"):
        load({**dump(t), **change})
    d = dump(t)
    del d["oid"]
    with pytest.raises(ValueError, match="saved trap is damaged"):
        load(d)


def test_v2c_inform_over_ipv6_is_answered_to_the_sender(monkeypatch: pytest.MonkeyPatch) -> None:
    """Step 3a (DESIGN.md 91.20): a listener with no address hears ::1, and its answer to an inform goes back over
    IPv6 to the port the inform came from. A live socket on ::1 only; skips on a machine with no ::1."""
    import socket
    import time

    from bogolang import listen
    from test_listen import v6_free_port
    port = v6_free_port()
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    listen._reset()
    got: list[Trap] = []
    listen._open("trap", port, [IP("::1")], None, got.append)
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as s:
            s.bind(("::1", 0))
            s.settimeout(5.0)
            s.sendto(_msg(v2c, _v2_pdu(v2c.InformRequestPDU, V2_BINDS[:2])), ("::1", port))
            reply, frm = s.recvfrom(65535)
        end = time.monotonic() + 10
        while not got and time.monotonic() < end:
            time.sleep(0.02)
    finally:
        listen._close()
    assert frm[0] == "::1" and frm[1] == port
    msg, rest = decoder.decode(reply, asn1Spec=v2c.Message())
    pdu = v2c.apiMessage.get_pdu(msg)
    assert rest == b"" and pdu.tagSet == v2c.ResponsePDU.tagSet and int(v2c.apiPDU.get_request_id(pdu)) == 4242
    assert [(str(t.source), t.oid) for t in got] == [("::1", "1.3.6.1.6.3.1.1.5.3")]
