"""Independent tests of step 3c of 0.4.0 (version 3 traps, DESIGN.md 91.20), written by the reviewer from the
contract and moved here in its fix round, adapted to the rulings R1 (the user in UTF-8) and R2 (an engine ID belongs
to the first device seen with it). Every packet is built here by a small BER writer of the reviewer, signed and
encrypted with hashlib, hmac and cryptography, not with the code under test. No real packet is here. The users and
passwords are test values of nobody. Sockets: none."""
from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import random
import sys
import types
from typing import Any

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms

try:
    from cryptography.hazmat.decrepit.ciphers.modes import CFB
except ImportError:
    from cryptography.hazmat.primitives.ciphers.modes import CFB

from bogolang import device, listen, traps
from bogolang.device import Device
from bogolang.net import IP

from test_traps import V2_BINDS, _msg, _v2_pdu, v2c  # the tree's own helpers for a v2c trap and its bindings

WHEN = datetime.datetime(2026, 12, 17, tzinfo=datetime.timezone.utc)
SRC = "192.0.2.10"
USER, APW, PPW = "review-user", "review-auth-pw-1", "review-priv-pw-2"
ENGINE = bytes.fromhex("80000a4c01c00002aa")
LOGIN = {"version": "3", "user": USER, "auth": "sha", "auth_password": APW, "priv": "aes", "priv_password": PPW}
NOPRIV = {**LOGIN, "priv": "none", "priv_password": ""}


# --- the reviewer's own BER writer ------------------------------------------------------------------------------
def ln(n: int, long: int = 0) -> bytes:
    if long:
        return bytes([0x80 | long]) + n.to_bytes(long, "big")
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def tlv(tag: int, v: bytes, long: int = 0) -> bytes:
    return bytes([tag]) + ln(len(v), long) + v


def integer(n: int) -> bytes:
    size = max(1, (n.bit_length() + 8) // 8)
    return tlv(2, n.to_bytes(size, "big", signed=True))


def master(pw: str) -> bytes:
    p = pw.encode("latin-1")
    return hashlib.sha1((p * (1048576 // len(p) + 1))[:1048576]).digest()


_M: dict[str, bytes] = {}


def lkey(pw: str, engine: bytes) -> bytes:
    if pw not in _M:
        _M[pw] = master(pw)
    return hashlib.sha1(_M[pw] + engine + _M[pw]).digest()


def scoped(engine: bytes = ENGINE, kind: Any = None) -> bytes:
    from pyasn1.codec.ber import encoder
    pdu = bytes(encoder.encode(_v2_pdu(kind or v2c.SNMPv2TrapPDU, V2_BINDS)))
    return tlv(0x30, tlv(4, engine) + tlv(4, b"") + pdu)


def make(level: int = 3, *, user: bytes = USER.encode(), engine: bytes = ENGINE, boots: int = 1, now: int = 1000,
         apw: str = APW, ppw: str = PPW, flags: bytes | None = None, model: int = 3, taglen: int = 12,
         salt: bytes = b"\x00\x00\x00\x00\x12\x34\x56\x78", saltlen: int | None = None, clear: bytes | None = None,
         body: str | None = None, longs: dict[str, int] | None = None, trailing: bytes = b"",
         sign: bool = True, msgid: int = 4242, kind: Any = None, usm_tail: bytes = b"") -> bytes:
    """A version 3 message. longs: force a long-form length on 'usm', 'secp', 'auth', 'msg', 'glob'."""
    longs = longs or {}
    clear = scoped(engine, kind) if clear is None else clear
    if saltlen is not None:
        salt = (salt * 4)[:saltlen]
    priv_salt = salt if level == 3 else b""
    body = body or ("enc" if level == 3 else "plain")
    if body == "enc":
        key = lkey(ppw, engine)[:16]
        iv = (boots % 2**32).to_bytes(4, "big") + (now % 2**32).to_bytes(4, "big") + (salt + bytes(8))[:8]
        e = Cipher(algorithms.AES(key), CFB(iv)).encryptor()
        data = tlv(4, e.update(clear) + e.finalize())
    else:
        data = clear
    marker = os.urandom(taglen) if level & 1 else b""
    usm = tlv(0x30, tlv(4, engine) + integer(boots) + integer(now) + tlv(4, user) + tlv(4, marker, longs.get("auth", 0))
              + tlv(4, priv_salt), longs.get("usm", 0))
    usm += usm_tail
    glob = tlv(0x30, integer(msgid) + integer(65507) + tlv(4, bytes([level]) if flags is None else flags)
               + integer(model), longs.get("glob", 0))
    whole = tlv(0x30, integer(3) + glob + tlv(4, usm, longs.get("secp", 0)) + data, longs.get("msg", 0)) + trailing
    if level & 1 and taglen and sign:
        assert whole.count(marker) == 1
        at = whole.index(marker)
        zeroed = whole[:at] + bytes(taglen) + whole[at + taglen:]
        mac = hmac.new(lkey(apw, engine), zeroed, hashlib.sha1).digest()[:12]
        whole = whole[:at] + (mac + bytes(taglen))[:taglen] + whole[at + taglen:]
    return whole


def usm(login: dict[str, str] = LOGIN, address: str = SRC, profile: str = "p") -> traps.Usm:
    u = traps.Usm()
    u.add(address, profile, dict(login))
    return u


def outcome(data: bytes, u: traps.Usm | None, source: str = SRC, sources: Any = None) -> str:
    got: list[Any] = []
    lis = listen._Listener("trap", 162, sources or [Device(name="sw1", ip=IP(SRC)), Device(name="sw2", ip=IP("192.0.2.11"))],
                           None, got.append)
    lis.event = lambda e, wait: got.append(e)  # type: ignore[method-assign]
    lis.usm = u
    lis.packet(data, (source, 50000))
    c = lis.count
    assert c.received == 1 and c.not_from + c.unreadable + len(got) == 1
    return got[0].device if got else "not_from" if c.not_from else "unreadable"


def only_two(data: bytes, u: traps.Usm) -> str:
    """decode must give a Trap, NotVerified or a ValueError: nothing else, ever."""
    try:
        traps.decode(data, IP(SRC), WHEN, u)
        return "ok"
    except traps.NotVerified:
        return "not_from"
    except ValueError:
        return "unreadable"


# --- 0. my builder agrees with the tree on a good trap -----------------------------------------------------------
@pytest.mark.parametrize("level, login", [(3, LOGIN), (1, NOPRIV)])
def test_reviewer_packet_reads(level: int, login: dict[str, str]) -> None:
    assert outcome(make(level), usm(login)) == "sw1"


# --- 1. a: hostile shapes give one of the two errors, and the expected count ---------------------------------------
SHAPES: dict[str, tuple[Any, str]] = {
    "engine 0 bytes": (lambda: make(engine=b""), "not_from"),
    "engine 4 bytes": (lambda: make(engine=b"\x80\x00\x00\x01"), "not_from"),
    "engine 5 bytes": (lambda: make(engine=b"\x80\x00\x00\x01\x02"), "sw1"),
    "engine 32 bytes": (lambda: make(engine=b"\x80" + bytes(range(1, 32))), "sw1"),
    "engine 33 bytes": (lambda: make(engine=b"\x80" + bytes(range(1, 33))), "not_from"),
    "auth params 0": (lambda: make(taglen=0), "not_from"),
    "auth params 11": (lambda: make(taglen=11), "not_from"),
    "auth params 13": (lambda: make(taglen=13), "not_from"),
    "priv params 0": (lambda: make(saltlen=0), "unreadable"),
    "priv params 7": (lambda: make(saltlen=7), "unreadable"),
    "priv params 9": (lambda: make(saltlen=9), "unreadable"),
    "user 0 bytes": (lambda: make(user=b""), "not_from"),
    "user 33 bytes": (lambda: make(user=b"u" * 33), "unreadable"),
    "user not text": (lambda: make(user=b"\xff\xfe\x00\x01"), "not_from"),
    "flags 0 bytes": (lambda: make(flags=b""), "unreadable"),
    "flags 2 bytes": (lambda: make(flags=b"\x03\x00"), "unreadable"),
    "flags priv no auth": (lambda: make(flags=b"\x02"), "not_from"),
    "flags reportable set": (lambda: make(flags=b"\x07"), "sw1"),
    "model 0": (lambda: make(model=0), "unreadable"),
    "model 1": (lambda: make(model=1), "not_from_or_unreadable"),
    "model 2": (lambda: make(model=2), "not_from_or_unreadable"),
    "model 4": (lambda: make(model=4), "not_from"),
    "plain scoped, flags say encrypted": (lambda: make(body="plain"), "unreadable"),
    "encrypted, flags say plain (authNoPriv login)": (lambda: make(1, body="enc"), "unreadable_nopriv"),
    "boots negative": (lambda: make(boots=-1), "unreadable"),
    "time negative": (lambda: make(now=-5), "unreadable"),
    "boots huge": (lambda: make(boots=2**40), "unreadable"),
    "time huge": (lambda: make(now=2**40), "unreadable"),
    "boots end value": (lambda: make(boots=2147483647), "not_from"),
    "boots one below end": (lambda: make(boots=2147483646), "sw1"),
    "time end value": (lambda: make(now=2147483647), "sw1"),
    "long form usm length": (lambda: make(longs={"usm": 2}), "sw1"),
    "long form auth length": (lambda: make(longs={"auth": 1}), "sw1"),
    "long form secp length": (lambda: make(longs={"secp": 3}), "sw1"),
    "long form msg and glob length": (lambda: make(longs={"msg": 4, "glob": 1}), "sw1"),
    "twelve zero bytes in the engine ID": (lambda: make(engine=b"\x80" + bytes(12)), "sw1"),
    "twelve zero bytes in the user (login matches)": (lambda: make(user=b"u" + bytes(12)), "user0"),
    "trailing bytes": (lambda: make(trailing=b"\x00\x00"), "unreadable"),
    "trailing bytes inside secp": (lambda: make(usm_tail=b"\x00\x00"), "unreadable"),
    "verified Report PDU": (lambda: make(kind=v2c.ReportPDU), "unreadable"),
    "verified Response PDU": (lambda: make(kind=v2c.ResponsePDU), "unreadable"),
}


@pytest.mark.parametrize("name", list(SHAPES))
def test_hostile_shape(name: str) -> None:
    fn, want = SHAPES[name]
    data = fn()
    login = LOGIN
    if want == "unreadable_nopriv":
        login, want = NOPRIV, "unreadable"
    if want == "user0":
        login, want = {**LOGIN, "user": "u" + "\x00" * 12}, "sw1"
    got = outcome(data, usm(login))
    if want == "not_from_or_unreadable":
        assert got in ("not_from", "unreadable")
    else:
        assert got == want
    assert only_two(data, usm(login)) in ("ok", "not_from", "unreadable")


def test_indefinite_lengths_and_huge_lengths() -> None:
    good = make()
    cases = [b"\x30\x80" + good[2:] + b"\x00\x00",           # indefinite outer length
             b"\x30\x84\xff\xff\xff\xff" + good[2:],         # length far past the end
             b"\x30\x88" + bytes(8) + good[2:],             # 8-byte length
             good[:2] + b"\x02\x01\x03\x30\x80" + good[7:]]  # indefinite inner
    for d in cases:
        assert only_two(d, usm()) in ("not_from", "unreadable")


def test_random_tails_after_a_valid_header_never_escape() -> None:
    rnd = random.Random(31)
    good = make()
    for n in range(0, len(good), 3):
        for _ in range(8):
            d = good[:n] + bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 80)))
            assert only_two(d, usm()) in ("ok", "not_from", "unreadable")
    for n in range(len(good)):  # one byte changed at every place
        for v in (0x00, 0x7F, 0x80, 0xFF):
            d = good[:n] + bytes([v]) + good[n + 1:]
            assert only_two(d, usm()) in ("ok", "not_from", "unreadable")


def test_one_bit_flipped_anywhere_is_never_handled() -> None:
    good = make()
    for n in range(len(good)):
        for bit in range(8):
            d = good[:n] + bytes([good[n] ^ (1 << bit)]) + good[n + 1:]
            assert outcome(d, usm()) in ("not_from", "unreadable"), (n, bit)


# --- a: nothing expensive before `from` and before the user --------------------------------------------------------
def _count(monkeypatch: pytest.MonkeyPatch) -> tuple[list[int], list[int]]:
    big: list[int] = []
    loc: list[int] = []
    real_sha1 = hashlib.sha1

    def sha1(data: bytes = b"", **kw: Any) -> Any:
        if len(data) >= 1048576:
            big.append(1)
        return real_sha1(data, **kw)
    monkeypatch.setattr(traps, "hashlib", types.SimpleNamespace(sha1=sha1))
    real = traps._localise
    monkeypatch.setattr(traps, "_localise", lambda k, e: loc.append(1) or real(k, e))
    return big, loc


def test_nothing_hashed_for_a_sender_outside_from_or_with_another_user_or_level(monkeypatch: pytest.MonkeyPatch) -> None:
    big, loc = _count(monkeypatch)
    u = usm()
    assert outcome(make(), u, source="198.51.100.7") == "not_from"
    assert outcome(make(user=b"someone-else"), u) == "not_from"
    assert outcome(make(1), u) == "not_from"
    assert outcome(make(engine=b"\x80\x00"), u) == "not_from"
    assert outcome(make(model=4), u) == "not_from"
    assert (big, loc) == ([], [])
    for n in range(20):
        assert outcome(make(apw="guess-" + str(n), engine=ENGINE + bytes([n])), u) == "not_from"
    assert len(big) == 1 and len(loc) == 20 and u._keys == {} and u._clocks == {}


# --- b: the tag over the bytes as received -------------------------------------------------------------------------
def test_tag_compare_is_constant_time_and_over_12_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[int, int]] = []
    real = hmac.compare_digest
    monkeypatch.setattr(traps.hmac, "compare_digest", lambda a, b: seen.append((len(a), len(b))) or real(a, b))
    assert outcome(make(), usm()) == "sw1"
    assert seen == [(12, 12)]


def test_each_byte_of_the_tag_counts() -> None:
    good = make()
    at = traps._tag_at(good)
    for i in range(12):
        assert outcome(good[:at + i] + bytes([good[at + i] ^ 0x80]) + good[at + i + 1:], usm()) == "not_from", i


# --- c: the window -------------------------------------------------------------------------------------------------
def test_window_149_150_151() -> None:
    u = usm()
    assert outcome(make(now=10000), u) == "sw1"
    assert outcome(make(now=10000 - 149), u) == "sw1"
    assert outcome(make(now=10000 - 150), u) == "sw1"
    assert outcome(make(now=10000 - 151), u) == "not_from"
    assert u._clocks[ENGINE][:2] == (1, 10000)  # the third part is the device (R2)


def test_first_use_at_the_end_value_and_boots_lower_after_higher() -> None:
    u = usm()
    assert outcome(make(boots=2147483647), u) == "not_from"
    assert u._clocks == {}
    assert outcome(make(boots=5, now=10), u) == "sw1"
    assert outcome(make(boots=4, now=999999), u) == "not_from"
    assert outcome(make(boots=6, now=1), u) == "sw1"
    assert outcome(make(boots=5, now=11), u) == "not_from"
    assert u._clocks[ENGINE][:2] == (6, 1)


def test_a_verified_packet_that_does_not_decrypt_moves_the_reference() -> None:
    """S3c-7 as built: the reference moves before the decryption. Only a holder of the auth key can do it."""
    u = usm()
    assert outcome(make(now=5000, ppw="wrong-priv-pw"), u) == "unreadable"
    assert u._clocks[ENGINE][:2] == (1, 5000)
    assert outcome(make(now=4000), u) == "not_from"


def test_two_devices_with_one_engine_id_share_one_clock() -> None:
    """Two cloned machines: same engine ID, other boots and time. The one seen first keeps the engine ID (R2)."""
    u = usm()
    u.add("192.0.2.11", "p", dict(LOGIN))
    assert outcome(make(now=900000), u) == "sw1"
    assert outcome(make(now=500), u, source="192.0.2.11") == "not_from"  # the clone is refused for the whole run


def test_a_trap_of_one_device_replayed_from_the_address_of_another_with_the_same_profile() -> None:
    """No password needed: a copy of a real trap of sw1, sent with the address of sw2. Before R2 it was handed as
    sw2's; since R2 the engine ID belongs to sw1, so the copy is refused and changes nothing."""
    u = usm()
    u.add("192.0.2.11", "p", dict(LOGIN))
    captured = make(now=1000)
    assert outcome(captured, u) == "sw1"
    clocks = dict(u._clocks)
    assert outcome(captured, u, source="192.0.2.11") == "not_from"
    assert u._clocks == clocks


def test_the_clock_table_has_the_cap_of_the_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Was test_the_clock_table_has_no_cap; R11 gave the clock table the cap of the keys."""
    monkeypatch.setattr(traps, "_MAX_KEYS", 3)
    u = usm()
    got = [outcome(make(engine=ENGINE + bytes([n])), u) for n in range(10)]
    assert got == ["sw1"] * 3 + ["not_from"] * 7
    assert len(u._keys) == 3 and len(u._clocks) == 3


# --- d: downgrade and version 2c -----------------------------------------------------------------------------------
def test_v2c_with_any_community_from_a_v3_device_is_handled() -> None:
    for community in ("public", "anything"):
        assert outcome(_msg(v2c, _v2_pdu(v2c.SNMPv2TrapPDU, V2_BINDS), community), usm()) == "sw1"


def test_a_trap_cannot_say_which_version_it_came_by() -> None:
    t3, _, _ = traps.decode(make(), IP(SRC), WHEN, usm())
    t2, _, _ = traps.decode(_msg(v2c, _v2_pdu(v2c.SNMPv2TrapPDU, V2_BINDS)), IP(SRC), WHEN)
    assert set(traps.Trap.__slots__) == {"source", "device", "oid", "uptime", "values", "received"}
    assert json.dumps(traps.dump(t3)) == json.dumps(traps.dump(t2))


# --- e: secrets ----------------------------------------------------------------------------------------------------
def _secret_forms() -> list[bytes]:
    out = [APW.encode(), PPW.encode()]
    for k in (master(APW), master(PPW), lkey(APW, ENGINE), lkey(PPW, ENGINE)[:16], lkey(APW, ENGINE)[:12]):
        out += [k, k.hex().encode(), k.hex().upper().encode(), repr(k).encode()[2:-1]]
    return out


def _chain(e: BaseException | None) -> str:
    out = []
    while e is not None:
        out.append(f"{type(e).__name__}: {e!r} {e}")
        e = e.__context__ or e.__cause__
    return "\n".join(out)


def test_no_secret_in_any_error_chain_repr_or_slot() -> None:
    blob: list[str] = []
    u = usm()
    for name, (fn, _) in SHAPES.items():
        try:
            traps.decode(fn(), IP(SRC), WHEN, u)
        except Exception as e:  # noqa: BLE001
            blob.append(_chain(e))
    for d in (make(ppw="wrong-priv-pw", now=2000), make(apw="wrong-auth-pw"), make(clear=b"\x30\x03\x02\x01\x00")):
        try:
            traps.decode(d, IP(SRC), WHEN, u)
        except Exception as e:  # noqa: BLE001
            blob.append(_chain(e))
    t, _, _ = traps.decode(make(now=3000), IP(SRC), WHEN, usm())
    blob += [repr(u), str(u), repr(t), json.dumps(traps.dump(t))]
    text = "\n".join(blob).encode("utf-8", "backslashreplace")
    for s in _secret_forms():
        assert s not in text
    assert not hasattr(u, "__dict__")


# --- f: the fallback import of CFB, and aes256 -----------------------------------------------------------------------
def test_cfb_fallback_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "cryptography.hazmat.decrepit.ciphers.modes", None)  # the first import fails
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert outcome(make(), usm()) == "sw1"


def test_aes256_login_is_dropped() -> None:
    assert outcome(make(), usm({**LOGIN, "priv": "aes256"})) == "not_from"


# --- h: text to bytes ------------------------------------------------------------------------------------------------
def test_latin1_passwords_and_user_as_pysnmp_sends_them() -> None:
    """pysnmp (the engine of snmp_get) sends the user name as UTF-8 (SnmpAdminString) and the passwords as Latin-1
    (pyasn1 OctetString). A login with a user outside ASCII must work for traps as it works for polling."""
    user, apw, ppw = "tést-üser", "aüth-tést-pass", "prïv-tést-pass"
    d = make(user=user.encode("utf-8"), apw=apw, ppw=ppw)
    assert outcome(d, usm({**LOGIN, "user": user, "auth_password": apw, "priv_password": ppw})) == "sw1"


# --- g: counts across the listener -----------------------------------------------------------------------------------
def test_damaged_v3_from_an_ip_entry_counts_not_from() -> None:
    """The pages say a damaged version 3 packet still counts in .unreadable; from an IP entry it is .not_from."""
    assert outcome(b"\x30\x05\x02\x01\x03\x30\x00", traps.Usm(), sources=[IP(SRC)]) == "not_from"


def test_discovery_probe_of_an_inform_sender_counts_not_from() -> None:
    """RFC 3414 1.5.1 and 4: the receiver of an inform is authoritative, so a device first sends a probe with no
    engine ID, no user and noAuthNoPriv. The page says a version 3 inform counts in .unreadable."""
    probe = make(0, user=b"", engine=b"", flags=b"\x04", kind=v2c.GetRequestPDU)
    assert outcome(probe, usm()) == "not_from"
