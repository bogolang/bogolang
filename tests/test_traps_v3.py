"""SNMP version 3 traps (DESIGN.md 91.20, step 3c): the check of RFC 3414 and RFC 3826 in bogolang/traps.py.

No real version 3 packet is here, scrubbed or not (91.19, R-P2-1). Every packet is built by this file. The user
names and passwords below are test values of nobody, made up for these tests; "maplesyrup" is the password of the
test vector of RFC 3414 A.3. The test side signs, makes the keys and encrypts with pysnmp's own modules
(`localkey`, `HmacSha`, `Aes`), a path apart from the code under test, which uses hashlib, hmac and cryptography
directly. Sockets: 127.0.0.1 and ::1 only.
"""
from __future__ import annotations

import json
import socket
import time
import types
from collections.abc import Callable
from typing import Any

import pytest

pytest.importorskip("pysnmp")
pytest.importorskip("cryptography")

from pyasn1.codec.ber import encoder  # noqa: E402
from pyasn1.type import univ  # noqa: E402
from pysnmp.proto.mpmod.rfc3412 import ScopedPDU, SNMPv3Message  # noqa: E402
from pysnmp.proto.secmod.rfc3414 import localkey  # noqa: E402
from pysnmp.proto.secmod.rfc3414.auth.hmacsha import HmacSha  # noqa: E402
from pysnmp.proto.secmod.rfc3414.service import UsmSecurityParameters  # noqa: E402
from pysnmp.proto.secmod.rfc3826.priv.aes import Aes  # noqa: E402

from bogolang import device, listen, traps  # noqa: E402
from bogolang.device import Device  # noqa: E402
from bogolang.net import IP, Net  # noqa: E402
from test_snmp import _fake_keyring  # noqa: E402
from test_traps import SRC, V2_BINDS, WANT_V2, WHEN, _msg, _triples, _v2_pdu, v2c  # noqa: E402

# test values of nobody
USER, AUTH_PW, PRIV_PW = "trap-test-user", "auth-test-pass-1", "priv-test-pass-2"
ENGINE = bytes.fromhex("80000a4c01c0000201")  # format 1 with an address of 192.0.2.0/24, as in 91.19
LOGIN = {"version": "3", "user": USER, "auth": "sha", "auth_password": AUTH_PW, "priv": "aes", "priv_password": PRIV_PW}
NOPRIV = {**LOGIN, "priv": "none", "priv_password": ""}


def keys(engine: bytes = ENGINE, auth_pw: str = AUTH_PW, priv_pw: str = PRIV_PW) -> tuple[Any, Any]:
    """The localised keys, made by pysnmp (the test side)."""
    e = univ.OctetString(engine)
    auth = localkey.password_to_key_sha(auth_pw, e)
    aes = Aes()
    priv = aes.localize_key(HmacSha.SERVICE_ID, aes.hash_passphrase(HmacSha.SERVICE_ID, priv_pw), e)
    return auth, priv


def _scoped() -> bytes:
    """The scoped PDU of build(), alone."""
    plain = build(1)
    sp = SNMPv3Message()
    from pyasn1.codec.ber import decoder
    m, _ = decoder.decode(plain, asn1Spec=sp)
    return bytes(encoder.encode(m["msgData"]["plaintext"]))


def build(level: int = 3, user: str = USER, auth_pw: str = AUTH_PW, priv_pw: str = PRIV_PW, engine: bytes = ENGINE,
          boots: int = 1, now: int = 1000, kind: Any = None, binds: list[tuple[str, Any]] = V2_BINDS,
          msgid: int = 0x55667788, model: int = 3, flags: int | None = None, scoped: bytes | None = None,
          usm_tail: bytes = b"") -> bytes:
    """A version 3 message, built and signed by pysnmp's modules. level: 0 noAuthNoPriv, 1 authNoPriv, 3 authPriv."""
    pdu = _v2_pdu(kind or v2c.SNMPv2TrapPDU, binds)
    sp = ScopedPDU()
    sp["contextEngineId"] = engine
    sp["contextName"] = b""
    sp.setComponentByPosition(2)
    sp.getComponentByPosition(2).setComponentByType(pdu.tagSet, pdu, verifyConstraints=False, matchTags=False,
                                                    matchConstraints=False)
    clear = bytes(encoder.encode(sp)) if scoped is None else scoped
    auth, priv = keys(engine, auth_pw, priv_pw)
    salt = b""
    if level == 3:
        cipher, s = Aes().encrypt_data(priv, (boots, now, None), clear)
        cipher, salt = bytes(cipher), bytes(s)
    u = UsmSecurityParameters()
    u["msgAuthoritativeEngineId"] = engine
    u["msgAuthoritativeEngineBoots"] = boots
    u["msgAuthoritativeEngineTime"] = now
    u["msgUserName"] = user.encode("latin-1")
    u["msgAuthenticationParameters"] = bytes(12) if level else b""
    u["msgPrivacyParameters"] = salt
    m = SNMPv3Message()
    m["msgVersion"] = 3
    h = m["msgGlobalData"]
    h["msgID"] = msgid
    h["msgMaxSize"] = 65507
    h["msgFlags"] = bytes([level if flags is None else flags])
    h["msgSecurityModel"] = model
    m["msgSecurityParameters"] = bytes(encoder.encode(u)) + usm_tail
    if level == 3:
        m["msgData"]["encryptedPDU"] = cipher
    else:
        m["msgData"]["plaintext"] = sp if scoped is None else ScopedPDU()
    whole = bytes(encoder.encode(m))
    if level:
        assert whole.count(bytes(12)) == 1  # pysnmp's signer finds the first run of twelve zeros
        whole = bytes(HmacSha().authenticate_outgoing_message(auth, whole))
    return whole


def usm(login: dict[str, str] = LOGIN, address: str = "192.0.2.10", profile: str = "mon") -> traps.Usm:
    u = traps.Usm()
    u.add(address, profile, dict(login))
    return u


def listener(u: traps.Usm | None, sources: Any = None) -> tuple[listen._Listener, list[Any]]:
    got: list[Any] = []
    lis = listen._Listener("trap", 162, sources or [Device(name="sw1", ip=SRC)], None, got.append)
    lis.event = lambda e, wait: got.append(e)  # type: ignore[method-assign]
    lis.usm = u
    return lis, got


def outcome(data: bytes, u: traps.Usm | None, source: IP = SRC, sources: Any = None) -> str:
    """What the listener did with one packet: handled, not_from or unreadable."""
    lis, got = listener(u, sources)
    lis.packet(data, (str(source), 50000))
    c = lis.count
    assert c.received == 1 and c.not_from + c.unreadable + len(got) == 1
    return "handled" if got else "not_from" if c.not_from else "unreadable"


def flip(data: bytes, at: int) -> bytes:
    b = bytearray(data)
    b[at] ^= 0x01
    return bytes(b)


# --- RFC 3414 A.3.2: password to key and localisation (SHA-1) -----------------------------------

def test_rfc3414_a32_vector() -> None:
    engine = bytes.fromhex("000000000000000000000002")
    ku = bytes.fromhex("9fb5cc0381497b3793528939ff788d5d79145211")
    kul = bytes.fromhex("6695febc9288e36282235fc7151f128497b38f3f")
    u = traps.Usm()
    assert u._hash("p", "auth_password", {"auth_password": "maplesyrup"}) == ku
    assert traps._localise(ku, engine) == kul
    # the test side gives the same (two paths, one vector)
    assert bytes(localkey.hash_passphrase_sha("maplesyrup")) == ku
    assert bytes(localkey.password_to_key_sha("maplesyrup", univ.OctetString(engine))) == kul
    # RFC 3414 A.5 holds vectors of keyChange, which a receiver of traps never uses: not applied


# --- good traps --------------------------------------------------------------------------------

@pytest.mark.parametrize("level, login", [(3, LOGIN), (1, NOPRIV)])
@pytest.mark.parametrize("address", ["192.0.2.10", "2001:db8::10"])
def test_good_trap_reads_as_its_v2c_twin(level: int, login: dict[str, str], address: str) -> None:
    src = IP(address)
    t, community, reply = traps.decode(build(level), src, WHEN, usm(login, address))
    twin, _, _ = traps.decode(_msg(v2c, _v2_pdu(v2c.SNMPv2TrapPDU, V2_BINDS)), src, WHEN)
    assert (community, reply) == ("", None)
    assert (t.source, t.oid, t.uptime, t.received) == (twin.source, twin.oid, twin.uptime, twin.received)
    assert _triples(t) == _triples(twin) == WANT_V2


def test_good_trap_through_the_listener_gets_the_device_name() -> None:
    lis, got = listener(usm())
    lis.packet(build(), ("192.0.2.10", 50000))
    assert [(t.device, t.oid) for t in got] == [("sw1", "1.3.6.1.6.3.1.1.5.3")]
    lis.packet(build(), ("::ffff:192.0.2.10", 50000, 0, 0))  # the mapped form is the same sender (P3-A5)
    assert len(got) == 2


# --- each failure and the count it lands in (P3-C4) ----------------------------------------------

def _at(data: bytes, part: bytes) -> int:
    assert data.count(part) == 1
    return data.index(part)


def _tag(data: bytes) -> int:
    return traps._tag_at(data)


FAILURES: dict[str, tuple[Callable[[], bytes], dict[str, str], str]] = {
    "wrong user": (lambda: build(user="other-test-user"), LOGIN, "not_from"),
    "wrong auth password": (lambda: build(auth_pw="wrong-auth-pass"), LOGIN, "not_from"),
    "wrong priv password": (lambda: build(priv_pw="wrong-priv-pass"), LOGIN, "unreadable"),
    "tag bit": (lambda: flip(g := build(), _tag(g)), LOGIN, "not_from"),
    "tag bit, last byte": (lambda: flip(g := build(), _tag(g) + 11), LOGIN, "not_from"),
    "ciphertext bit": (lambda: flip(build(), -1), LOGIN, "not_from"),
    "header bit (msgID)": (lambda: flip(g := build(), _at(g, bytes.fromhex("020455667788")) + 5), LOGIN, "not_from"),
    "boots bit": (lambda: flip(g := build(boots=0x11223344), _at(g, bytes.fromhex("020411223344")) + 5), LOGIN,
                  "not_from"),
    "time bit": (lambda: flip(g := build(now=0x00ABCDEF), _at(g, bytes.fromhex("020400abcdef")) + 5), LOGIN,
                 "not_from"),
    "authNoPriv to an authPriv login": (lambda: build(1), LOGIN, "not_from"),
    "noAuthNoPriv to an authPriv login": (lambda: build(0), LOGIN, "not_from"),
    "noAuthNoPriv to an authNoPriv login": (lambda: build(0), NOPRIV, "not_from"),
    "authPriv to an authNoPriv login": (lambda: build(3), NOPRIV, "not_from"),
    "priv flag without auth": (lambda: build(1, flags=2), LOGIN, "not_from"),
    "another security model": (lambda: build(model=4), LOGIN, "not_from"),
    "engine ID too short": (lambda: build(engine=b"\x80\x00\x01\x02"), LOGIN, "not_from"),
    "verifies, not BER inside": (lambda: build(scoped=b"\x30\x05not BER, made up"), LOGIN, "unreadable"),
    "verifies, bytes after the scoped PDU": (lambda: build(scoped=_scoped() + b"\x00"), LOGIN, "unreadable"),
    "verifies, bytes after the USM parameters": (lambda: build(usm_tail=b"\x00\x00"), LOGIN, "unreadable"),
    "verifies, an inform": (lambda: build(kind=v2c.InformRequestPDU), LOGIN, "unreadable"),
    "verifies, a GetRequest": (lambda: build(kind=v2c.GetRequestPDU, binds=[]), LOGIN, "unreadable"),
    "authNoPriv inform": (lambda: build(1, kind=v2c.InformRequestPDU), NOPRIV, "unreadable"),
}


@pytest.mark.parametrize("name", list(FAILURES))
def test_each_failure_and_its_count(name: str) -> None:
    make, login, want = FAILURES[name]
    data = make()
    assert outcome(data, usm(login)) == want
    with pytest.raises(traps.NotVerified if want == "not_from" else ValueError) as e:
        traps.decode(data, SRC, WHEN, usm(login))
    if want == "unreadable":
        assert not isinstance(e.value, traps.NotVerified)


def test_a_v3_inform_is_refused_with_its_sentence() -> None:
    with pytest.raises(ValueError, match="version 3 inform, which is not read") as e:
        traps.decode(build(kind=v2c.InformRequestPDU), SRC, WHEN, usm())
    assert not isinstance(e.value, traps.NotVerified)  # it verified: counted unreadable, never answered (P3-C8)


@pytest.mark.parametrize("auth, priv", [("md5", "aes"), ("sha256", "aes"), ("sha512", "none"), ("sha", "aes256"),
                                        ("sha", "des"), ("md5", "none"), ("none", "none")])
def test_a_stored_kind_not_read_is_dropped(auth: str, priv: str) -> None:
    login = {**LOGIN, "auth": auth, "priv": priv}
    assert outcome(build(), usm(login)) == "not_from"
    with pytest.raises(traps.NotVerified, match="kind not read"):
        traps.decode(build(), SRC, WHEN, usm(login))


def test_an_ip_or_net_entry_or_a_2c_device_has_no_login() -> None:
    assert outcome(build(), traps.Usm(), sources=[SRC]) == "not_from"
    assert outcome(build(), traps.Usm(), sources=[Net("192.0.2.0/24")]) == "not_from"
    assert outcome(build(), None, sources=[SRC]) == "not_from"
    assert outcome(build(), usm(address="192.0.2.99")) == "not_from"  # the login of another device


def test_a_v2c_trap_of_a_device_with_a_v3_login_is_accepted_by_address() -> None:
    assert outcome(_msg(v2c, _v2_pdu(v2c.SNMPv2TrapPDU, V2_BINDS)), usm()) == "handled"  # P3-C11


def test_a_message_cut_at_every_length_is_unreadable() -> None:
    for good, login in ((build(), LOGIN), (build(1), NOPRIV)):
        assert {outcome(good[:n], usm(login)) for n in range(len(good))} == {"unreadable"}


def test_bytes_after_the_message_are_unreadable() -> None:
    assert outcome(build() + b"\x00\x00", usm()) == "unreadable"


def test_the_tag_is_compared_in_constant_time_over_12_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    import hmac
    seen: list[tuple[int, int]] = []
    real = hmac.compare_digest
    monkeypatch.setattr(traps.hmac, "compare_digest", lambda a, b: seen.append((len(a), len(b))) or real(a, b))
    assert outcome(build(), usm()) == "handled"
    assert seen == [(12, 12)]  # R9


def _devices_with_logins(monkeypatch: pytest.MonkeyPatch, devices: list[Device],
                         logins: dict[str, dict[str, str]]) -> tuple[listen._Listener, list[Any]]:
    """A listener whose logins are read by listen._logins from a fake keyring, as a live start reads them."""
    store = _fake_keyring(monkeypatch)
    for profile, login in logins.items():
        store[("bogolang", f"snmp:{profile}")] = json.dumps(login)
    lis, got = listener(None, devices)
    lis.communities, lis.usm = listen._logins(lis.devices)
    return lis, got


def test_two_profiles_with_other_passwords_through_the_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    """R7: each device is checked with the login of its own profile."""
    other = {**LOGIN, "auth_password": "auth-test-pass-3", "priv_password": "priv-test-pass-4"}
    lis, got = _devices_with_logins(monkeypatch, [
        Device(name="sw1", ip=SRC, extra={"snmp": "mon"}),
        Device(name="sw2", ip=IP("192.0.2.11"), extra={"snmp": "mon2"})], {"mon": LOGIN, "mon2": other})
    e2 = bytes.fromhex("80000a4c01c000020b")
    steps = []
    for data, sender in ((build(), "192.0.2.10"),
                         (build(engine=e2, auth_pw="auth-test-pass-3", priv_pw="priv-test-pass-4"), "192.0.2.11"),
                         (build(engine=e2, now=1001), "192.0.2.11")):  # the last: sw1's passwords from sw2
        lis.packet(data, (sender, 50000))
        steps.append((len(got), lis.count.not_from))
    assert steps == [(1, 0), (2, 0), (2, 1)] and [t.device for t in got] == ["sw1", "sw2"]


def test_an_engine_id_belongs_to_the_first_device_seen_with_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """R2: the IPv4 and IPv6 copies of one device share its engine ID; another device with the same profile that
    sends a trap with that engine ID (a copy of one of sw1's, say) is refused and changes nothing."""
    lis, got = _devices_with_logins(monkeypatch, [
        Device(name="sw1", ip=SRC, extra={"snmp": "mon"}),
        Device(name="sw1", ip=IP("2001:db8::10"), extra={"snmp": "mon"}),
        Device(name="sw2", ip=IP("192.0.2.11"), extra={"snmp": "mon"})], {"mon": LOGIN})
    first = build(now=1000)
    lis.packet(first, ("192.0.2.10", 50000))
    lis.packet(build(now=1000), ("2001:db8::10", 50000, 0, 0))
    assert [(t.device, str(t.source)) for t in got] == [("sw1", "192.0.2.10"), ("sw1", "2001:db8::10")]
    assert lis.usm is not None
    before = dict(lis.usm._clocks)
    lis.packet(first, ("192.0.2.11", 50000))  # a captured trap of sw1, sent with sw2's address
    lis.packet(build(boots=9, now=5), ("192.0.2.11", 50000))  # or a new one of sw2 with sw1's engine ID
    assert len(got) == 2 and lis.count.not_from == 2 and lis.usm._clocks == before
    lis.packet(build(engine=bytes.fromhex("80000a4c01c000020b")), ("192.0.2.11", 50000))  # its own engine ID
    assert [t.device for t in got] == ["sw1", "sw1", "sw2"]


def test_a_failed_window_ties_no_engine() -> None:
    """R2: the tie is set only after the tag verified and the window passed."""
    u = usm()
    u.add("192.0.2.11", "mon", dict(LOGIN), "sw2")
    assert outcome(build(boots=2147483647), u) == "not_from"
    assert u._clocks == {}
    assert outcome(build(), u, IP("192.0.2.11"), [Device(name="sw2", ip=IP("192.0.2.11"))]) == "handled"


# --- the time window (P3-C7) ---------------------------------------------------------------------

def test_a_copy_within_150_s_is_accepted_and_after_150_s_refused() -> None:
    u = usm()
    first = build(now=1000)
    assert outcome(first, u) == "handled"
    assert outcome(build(now=1150), u) == "handled"
    assert outcome(first, u) == "handled"  # 150 s behind the latest: still in the window, as RFC 3414 allows
    assert outcome(build(now=1151), u) == "handled"
    assert outcome(first, u) == "not_from"  # 151 s behind


def test_boots_lower_refused_higher_accepted_and_becomes_the_reference() -> None:
    u = usm()
    assert outcome(build(boots=2, now=5000), u) == "handled"
    assert outcome(build(boots=1, now=9000), u) == "not_from"
    assert outcome(build(boots=3, now=10), u) == "handled"  # a restart of the device
    assert outcome(build(boots=2, now=9999), u) == "not_from"
    assert outcome(build(boots=3, now=11), u) == "handled"
    assert outcome(build(boots=2147483647, now=1), u) == "not_from"  # RFC 3414 3.2 step 7: boots at its end


def test_two_engines_are_kept_apart() -> None:
    u = usm()
    other = bytes.fromhex("80000a4c01c0000202")
    assert outcome(build(now=50000), u) == "handled"
    assert outcome(build(engine=other, now=10), u) == "handled"
    assert outcome(build(now=10), u) == "not_from"
    assert outcome(build(engine=other, now=11), u) == "handled"


def test_the_reference_never_moves_backward() -> None:
    u = usm()
    assert outcome(build(now=1000), u) == "handled"
    assert outcome(build(now=900), u) == "handled"  # in the window, older: the reference stays 1000
    assert outcome(build(now=849), u) == "not_from"  # 151 s behind 1000 (it would pass if the reference were 900)


def test_a_failed_tag_sets_no_clock_and_keeps_no_key() -> None:
    u = usm()
    assert outcome(build(boots=9, now=99999, auth_pw="wrong-auth-pass"), u) == "not_from"
    assert u._clocks == {} and u._keys == {}
    assert outcome(build(boots=1, now=1), u) == "handled"


# --- the key cache (P3-C12) ------------------------------------------------------------------------

def _count_big_hashes(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    import hashlib
    big: list[int] = []

    def sha1(data: bytes = b"", **kw: Any) -> Any:
        if len(data) >= traps._MEGABYTE:
            big.append(len(data))
        return hashlib.sha1(data, **kw)
    monkeypatch.setattr(traps, "hashlib", types.SimpleNamespace(sha1=sha1))
    return big


def test_the_1_mb_hash_runs_once_per_profile_and_password(monkeypatch: pytest.MonkeyPatch) -> None:
    big = _count_big_hashes(monkeypatch)
    u = usm()
    u.add("192.0.2.11", "mon", dict(LOGIN))  # a second device of the same profile
    for n in range(5):
        assert outcome(build(now=100 + n), u) == "handled"
        assert outcome(build(engine=bytes.fromhex("80000a4c01c00002f1"), now=100 + n), u, IP("192.0.2.11"),
                       [Device(name="sw2", ip=IP("192.0.2.11"))]) == "handled"
    assert len(big) == 2  # auth and priv, once each, whatever the engines
    assert len(u._keys) == 2


def test_an_attacker_with_the_user_but_not_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
    """What a sender from an accepted address, who knows the user but not the passwords, makes the listener do per
    packet: parse it, localise the auth key (one short SHA-1), one HMAC over the message. Once per run, the 1 MB hash
    of the auth password. Nothing is kept: no key, no clock, so the cache cannot be filled."""
    big = _count_big_hashes(monkeypatch)
    calls: list[int] = []
    real = traps._localise
    monkeypatch.setattr(traps, "_localise", lambda k, e: calls.append(1) or real(k, e))
    u = usm()
    for n in range(50):
        engine = bytes.fromhex("80000a4c01") + n.to_bytes(4, "big")
        assert outcome(build(engine=engine, auth_pw="guess-pass-" + str(n), now=n), u) == "not_from"
    assert len(big) == 1 and len(calls) == 50
    assert u._keys == {} and u._clocks == {}


def test_the_cap_and_past_it(monkeypatch: pytest.MonkeyPatch) -> None:
    assert traps._MAX_KEYS == 4096
    monkeypatch.setattr(traps, "_MAX_KEYS", 3)
    big = _count_big_hashes(monkeypatch)
    calls: list[int] = []
    real = traps._localise
    monkeypatch.setattr(traps, "_localise", lambda k, e: calls.append(1) or real(k, e))
    u = usm()
    engines = [bytes.fromhex("80000a4c01") + n.to_bytes(4, "big") for n in range(5)]
    want = ["handled"] * 3 + ["not_from"] * 2  # past the cap a new engine is refused, after its tag verified (R11)
    assert [outcome(build(engine=e), u) for e in engines] == want
    assert len(u._keys) == 3 and len(u._clocks) == 3 and len(calls) == 8  # auth and priv for 3, auth for 2
    assert [outcome(build(engine=e, now=1001), u) for e in engines] == want  # the cached ones cost nothing
    assert len(u._keys) == 3 and len(u._clocks) == 3 and len(calls) == 10 and len(big) == 2


# --- no key in any output ------------------------------------------------------------------------

def _secrets() -> list[bytes]:
    auth, priv = keys()
    ku = bytes(localkey.hash_passphrase_sha(AUTH_PW))
    out = []
    for b in (bytes(auth), bytes(priv), ku):
        out += [b, b.hex().encode(), b.hex(":").encode(), repr(b).encode()]
    return out + [AUTH_PW.encode(), PRIV_PW.encode()]


def test_no_key_or_password_in_repr_record_saved_file_or_error(monkeypatch: pytest.MonkeyPatch,
                                                                 tmp_path: Any) -> None:
    store = _fake_keyring(monkeypatch)
    store[("bogolang", "snmp:mon")] = json.dumps(LOGIN)
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    listen._reset()
    device._RECORD.clear()
    texts: list[str] = []
    lis, got = listener(None)
    lis.communities, lis.usm = listen._logins({"192.0.2.10": Device(name="sw1", ip=SRC, extra={"snmp": "mon"})})
    lis.packet(build(), ("192.0.2.10", 50000))
    for name in FAILURES:
        make, login, _ = FAILURES[name]
        try:
            traps.decode(make(), SRC, WHEN, usm(login))
        except ValueError as e:
            texts.append(str(e))
    listen._record(lis, f"stop listening: {lis.count!r}")
    texts += [repr(t) for t in got] + [repr(lis.usm), repr(lis.count), repr(lis.__dict__.get("usm"))]
    texts += [json.dumps(traps.dump(t)) for t in got]
    texts += [repr(r) for r in device._RECORD]
    saved = (tmp_path / "listen" / "trap.txt").read_bytes()
    assert len(got) == 1 and b'"oid"' in saved
    blob = "\n".join(texts).encode() + saved
    for s in _secrets():
        assert s not in blob


# --- live: a listener on 127.0.0.1 and ::1 with a stored login --------------------------------------

@pytest.mark.parametrize("family", ["127.0.0.1", "::1"])
def test_live_v3_trap_to_a_listener(monkeypatch: pytest.MonkeyPatch, family: str) -> None:
    from test_listen import v6_free_port
    store = _fake_keyring(monkeypatch)
    store[("bogolang", "snmp:mon")] = json.dumps(LOGIN)
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    port = v6_free_port()
    listen._reset()
    got: list[Any] = []
    listen._open("trap", port, [Device(name="sw1", ip=IP(family), extra={"snmp": "mon"})], None, got.append)
    try:
        with socket.socket(socket.AF_INET6 if ":" in family else socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(build(now=1000), (family, port))
            s.sendto(build(now=1001, auth_pw="wrong-auth-pass"), (family, port))
            s.sendto(build(now=1002)[:-3], (family, port))
        end = time.monotonic() + 10
        while (not got or listen._LISTENERS[0].count.received < 3) and time.monotonic() < end:
            time.sleep(0.02)
    finally:
        counts = listen._close()
    assert [(str(t.source), t.device, _triples(t)) for t in got] == [(family, "sw1", WANT_V2)]
    c = counts[0]
    assert (c.received, c.handled, c.not_from, c.unreadable) == (3, 1, 1, 1)
