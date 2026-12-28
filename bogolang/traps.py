"""SNMP traps: the decoding of one packet (version 1, 2c or 3) into a Trap.

The socket, the `from` filter and the `on trap` statement live elsewhere and call decode().
pysnmp is used only for its message coding (no SNMP engine, no socket) and is imported in decode().
The community is handed back to the caller for its check, and is never kept in a Trap.

A version 3 trap (DESIGN.md 91.20, step 3c) is checked here by the stored login of its sender, held by a
Usm: the user, the level, the tag (HMAC-SHA-1-96, RFC 3414), the time window, then AES-128-CFB (RFC 3826).
Its keys never leave this module: not in a Trap, an error sentence or a repr.
"""
from __future__ import annotations

import hashlib
import hmac
from datetime import datetime
from typing import Any

from bogolang.device import _missing
from bogolang.net import IP
from bogolang.reach import Moment
from bogolang.snmp import SnmpValue, _plain
from bogolang.units import Duration

__all__ = ["Trap"]

_SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
_TRAP_OID = "1.3.6.1.6.3.1.1.4.1.0"
_GENERIC = "1.3.6.1.6.3.1.1.5"  # RFC 3584 3.1: generic trap n becomes _GENERIC.(n + 1)
_MAX = 65535  # nothing larger fits in one UDP packet
# version 3 (91.20, step 3c)
_LEVELS = {("sha", "none"): 1, ("sha", "aes"): 3}  # the kinds read (P3-C1), as the bits auth and priv of msgFlags
_WINDOW = 150     # seconds of engine time a trap may be behind the latest seen (RFC 3414 3.2 step 7, P3-C7)
_MAX_KEYS = 4096  # localised keys kept, and engines seen, per listener (P3-C12, R11)
_MEGABYTE = 1_048_576  # RFC 3414 A.2.2: the password repeated to this length, then hashed


class Trap:
    """One SNMP trap or inform (version 1, 2c or 3), as the block of `on trap` is given it. The community
    and the keys are never kept.

    source: the address that sent it
    device: the name of the device of the `from` list with that address, or empty
    oid: which trap it is; a version 1 generic trap is given its version 2c OID
    uptime: the sender's uptime as a Duration, or None when the trap does not carry it
    values: the other values, as SnmpValue
    received: when it arrived, as a Moment"""

    __slots__ = ("source", "device", "oid", "uptime", "values", "received")

    def __init__(self, source: IP, device: str, oid: str, uptime: Duration | None,
                 values: list[SnmpValue], received: Moment) -> None:
        self.source = source
        self.device = device
        self.oid = oid
        self.uptime = uptime
        self.values = values
        self.received = received

    def __repr__(self) -> str:
        who = f"{self.device} ({self.source})" if self.device else str(self.source)
        n = len(self.values)
        return f"Trap({self.oid} from {who}, {n} value{'' if n == 1 else 's'}, at {self.received})"


class _NotATrap(ValueError):
    """Our own sentences. Any other error inside the decoding becomes 'damaged'."""


class NotVerified(ValueError):
    """A version 3 packet not shown to come from the device: no login, an unread kind, another user or level, a bad
    tag, a time outside the window (91.20, P3-C4). The listener counts it in .not_from. The sentence names no key."""


class Usm:
    """The version 3 logins of one listener, by sender address (P3-C2), with what was learnt from the traps that
    verified: the localised keys per (profile, engine ID), and per engine ID the latest boots and time and the device
    it first verified from (91.20, R2). In memory only, so a new run starts empty (P3-C7). It holds secrets: its repr
    names none."""

    __slots__ = ("_logins", "_hashed", "_keys", "_clocks")

    def __init__(self) -> None:
        self._logins: dict[str, tuple[str, dict[str, str], str]] = {}  # address -> (profile, login, device)
        self._hashed: dict[tuple[str, str], bytes] = {}  # (profile, field) -> the 1 MB hash of its password
        self._keys: dict[tuple[str, bytes], tuple[bytes, bytes]] = {}  # (profile, engine ID) -> auth and priv keys
        self._clocks: dict[bytes, tuple[int, int, str]] = {}  # engine ID -> the latest (boots, time), its device

    def __repr__(self) -> str:
        return f"Usm({len(self._logins)} senders)"

    def add(self, address: str, profile: str, login: dict[str, str], device: str = "") -> None:
        """The login of the sender at `address`. `device` names the device, so that its IPv4 and IPv6 addresses share
        its engine ID (R2); by default the address."""
        self._logins[address] = (profile, login, device or address)

    def _hash(self, profile: str, field: str, login: dict[str, str]) -> bytes:
        """Password to key (RFC 3414 A.2.2): SHA-1 over 1 MB of the password repeated. It depends on the password
        only, so it runs once per profile and password, never per packet."""
        k = (profile, field)
        if k not in self._hashed:
            p = _octets(login[field], "latin-1")
            self._hashed[k] = hashlib.sha1((p * (_MEGABYTE // len(p) + 1))[:_MEGABYTE]).digest()
        return self._hashed[k]

    def open(self, data: bytes, address: str) -> Any:
        """The PDU of a version 3 message from this sender, checked cheapest first (91.20, step 3c). NotVerified
        when it is not shown to come from the device; ValueError when it cannot be read."""
        found = self._logins.get(address)
        if found is None:  # an IP or a Net entry, or a device with no version 3 login (P3-C2)
            raise NotVerified("The sender has no stored version 3 login.")
        profile, login, who = found
        level = _LEVELS.get((login["auth"], login["priv"]))
        if level is None:
            raise NotVerified("The stored login is of a kind not read: only SHA-1, with AES-128 or no privacy.")
        decoder, v3, usm_spec = _pysnmp_v3()
        try:
            msg, rest = decoder.decode(data, asn1Spec=v3.SNMPv3Message())
            head = msg["msgGlobalData"]
            flags, model = bytes(head["msgFlags"].asOctets())[0], int(head["msgSecurityModel"])
            usm, more = decoder.decode(bytes(msg["msgSecurityParameters"].asOctets()), asn1Spec=usm_spec())
            engine = bytes(usm["msgAuthoritativeEngineId"].asOctets())
            boots, now = int(usm["msgAuthoritativeEngineBoots"]), int(usm["msgAuthoritativeEngineTime"])
            user, tag = bytes(usm["msgUserName"].asOctets()), bytes(usm["msgAuthenticationParameters"].asOctets())
            salt = bytes(usm["msgPrivacyParameters"].asOctets())
            body = msg["msgData"]
            where = _tag_at(data) if len(tag) == 12 else -1
        except Exception:
            raise ValueError("The packet is damaged: it starts like SNMP version 3 but cannot be read.") from None
        if rest or more or where >= 0 and data[where:where + 12] != tag:
            raise ValueError("The packet is damaged: it starts like SNMP version 3 but cannot be read.")
        if model != 3:
            raise NotVerified("The packet is not of the user-based security model (USM).")
        if user != _octets(login["user"], "utf-8"):  # usmUserName is an SnmpAdminString, UTF-8 (R1)
            raise NotVerified("The user of the packet is not the stored user.")
        if flags & 3 != level:  # a lower level is a downgrade, a higher one cannot be read (P3-C5)
            raise NotVerified("The security level of the packet is not that of the stored login.")
        if not 5 <= len(engine) <= 32 or where < 0:  # RFC 3411: an engine ID is 5 to 32 bytes; the tag 12
            raise NotVerified("The packet has no engine ID or tag that can be checked.")
        keys = self._keys.get((profile, engine))
        auth = keys[0] if keys else _localise(self._hash(profile, "auth_password", login), engine)
        mac = hmac.new(auth, data[:where] + bytes(12) + data[where + 12:], hashlib.sha1).digest()[:12]
        if not hmac.compare_digest(mac, tag):
            raise NotVerified("The tag of the packet does not verify with the stored login.")
        last = self._clocks.get(engine)
        if last is not None and last[2] != who:  # an engine ID belongs to the first device seen with it (R2)
            raise NotVerified("The engine ID of the packet belongs to another device.")
        if boots >= 2147483647 or last is not None and (
                boots < last[0] or boots == last[0] and now < last[1] - _WINDOW):
            raise NotVerified("The packet is outside the time window of its engine.")
        if last is None and len(self._clocks) >= _MAX_KEYS:  # the same cap as the keys (R11)
            raise NotVerified("Too many engines were seen in this run.")
        if last is None or (boots, now) > last[:2]:
            self._clocks[engine] = (boots, now, who)  # the reference only moves forward (P3-C7)
        if keys is None:
            priv = _localise(self._hash(profile, "priv_password", login), engine)[:16] if level == 3 else b""
            keys = (auth, priv)
            if len(self._keys) < _MAX_KEYS:  # past the cap a key is localised again: two short hashes (P3-C12)
                self._keys[(profile, engine)] = keys
        try:
            if level == 3:  # RFC 3826 3.3.2: the IV is boots, time and the 8 bytes of salt
                if len(salt) != 8 or body.getName() != "encryptedPDU":
                    raise ValueError
                clear = _aes(keys[1], boots.to_bytes(4, "big") + now.to_bytes(4, "big") + salt,
                             bytes(body["encryptedPDU"].asOctets()))
                scoped, rest = decoder.decode(clear, asn1Spec=v3.ScopedPDU())
                if rest:
                    raise ValueError
            elif body.getName() == "plaintext":
                scoped = body["plaintext"]
            else:
                raise ValueError
            return scoped["data"].getComponent()
        except Exception:
            raise ValueError("The version 3 trap verifies but does not decrypt to a whole message.") from None


def _pysnmp() -> tuple[Any, Any, Any, Any]:
    try:
        from pyasn1.codec.ber import decoder, encoder  # type: ignore[import-untyped]  # no type hints shipped
        from pysnmp.proto import api  # type: ignore[import-untyped]
        from pysnmp.proto.proxy import rfc2576  # type: ignore[import-untyped]
    except ImportError:
        raise _missing("pysnmp") from None
    return api, rfc2576, decoder, encoder


def _pysnmp_v3() -> tuple[Any, Any, Any]:
    """pysnmp's types of a version 3 message and of the USM parameters; its engine is not used."""
    try:
        from pyasn1.codec.ber import decoder
        from pysnmp.proto.mpmod import rfc3412  # type: ignore[import-untyped]
        from pysnmp.proto.secmod.rfc3414.service import UsmSecurityParameters  # type: ignore[import-untyped]
    except ImportError:
        raise _missing("pysnmp") from None
    return decoder, rfc3412, UsmSecurityParameters


def _octets(text: str, encoding: str) -> bytes:
    """A stored user or password as bytes, as pysnmp makes them for snmp_get, so one login works the same way for
    polling and for traps: the user in UTF-8 (an SnmpAdminString), a password in Latin-1 (an OctetString of pyasn1).
    A password outside Latin-1 cannot be sent by snmp_get either."""
    try:
        return text.encode(encoding)
    except UnicodeEncodeError:
        raise NotVerified("The stored login has a character that SNMP cannot carry here.") from None


def _localise(key: bytes, engine: bytes) -> bytes:
    """RFC 3414 A.2.2: the key of one engine."""
    return hashlib.sha1(key + engine + key).digest()


def _aes(key: bytes, iv: bytes, data: bytes) -> bytes:
    """AES-128 in CFB mode (RFC 3826), from cryptography, which Bogolang already carries (P3-C9)."""
    try:
        from cryptography.hazmat.decrepit.ciphers.modes import CFB
    except ImportError:  # cryptography before 47
        from cryptography.hazmat.primitives.ciphers.modes import CFB
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms
    d = Cipher(algorithms.AES(key), CFB(iv)).decryptor()
    return d.update(data) + d.finalize()


def _tag_at(data: bytes) -> int:
    """Where the 12 bytes of msgAuthenticationParameters start in the message as received, so the tag is made over
    those very bytes (RFC 3414 6.3.2). Only definite lengths, as BER for SNMP has them."""
    def tlv(at: int) -> tuple[int, int]:  # (start, end) of the content of the element at `at`
        n, at = data[at + 1], at + 2
        if n & 0x80:
            size = n & 0x7F
            if not 1 <= size <= 4:
                raise ValueError
            n, at = int.from_bytes(data[at:at + size], "big"), at + size
        if at + n > len(data):
            raise ValueError
        return at, at + n

    at = tlv(0)[0]     # the message
    at = tlv(at)[1]    # msgVersion
    at = tlv(at)[1]    # msgGlobalData
    at = tlv(at)[0]    # msgSecurityParameters, an OCTET STRING
    at = tlv(at)[0]    # the USM SEQUENCE inside it
    for _ in range(4):  # engine ID, boots, time, user name
        at = tlv(at)[1]
    start, end = tlv(at)
    if end - start != 12:
        raise ValueError
    return start


def _ticks(value: Any) -> Duration:
    return Duration(int(value) / 100, "s")  # TimeTicks are hundredths of a second


def decode(data: bytes, source: IP, received: datetime, usm: Usm | None = None) -> tuple[Trap, str, bytes | None]:
    """One UDP packet. Gives (the trap, its community, the reply to send back).

    The reply is the acknowledgement of an InformRequest, ready to send as it is; None for a trap.
    ValueError with one plain sentence when the packet is not an SNMP notification that can be read.
    A version 3 trap is checked with the logins of `usm`; its community is "". NotVerified when it is not
    shown to come from the device. A version 3 inform is refused: it needs an engine of our own (P3-C8).
    """
    if not data:
        raise ValueError("The packet is empty.")
    if len(data) > _MAX:
        raise ValueError("The packet is larger than any UDP packet can be, so it is not a trap.")
    api, rfc2576, decoder, encoder = _pysnmp()
    v1, v2c = api.v1, api.v2c
    try:
        version = int(api.decodeMessageVersion(data))
    except Exception:
        raise ValueError("The packet is not SNMP.") from None
    if version == 3:
        if usm is None:
            raise NotVerified("The sender has no stored version 3 login.")
        pdu = usm.open(data, str(source))
        try:
            if pdu.tagSet == v2c.InformRequestPDU.tagSet:
                raise _NotATrap("The packet is an SNMP version 3 inform, which is not read in this version.")
            if pdu.tagSet != v2c.SNMPv2TrapPDU.tagSet:
                raise _NotATrap(f"The packet is an SNMP {type(pdu).__name__}, not a trap.")
            read = _v2c(v2c, pdu)  # the same reading as version 2c
        except _NotATrap as e:
            raise ValueError(str(e)) from None
        except Exception:
            raise ValueError("The packet is damaged: its version 3 trap cannot be read.") from None
        return Trap(source, "", *read, Moment(received)), "", None
    if version not in (0, 1):
        raise ValueError("The packet is SNMP of an unknown version.")
    try:
        mod = v1 if version == 0 else v2c
        msg, rest = decoder.decode(data, asn1Spec=mod.Message())
        if rest:
            raise _NotATrap("The packet has bytes after the end of its SNMP message.")
        community = bytes(mod.apiMessage.get_community(msg).asOctets()).decode("utf-8", "replace")
        pdu = mod.apiMessage.get_pdu(msg)
        reply: bytes | None = None
        uptime: Duration | None
        if version == 0:
            if pdu.tagSet != v1.TrapPDU.tagSet:
                raise _NotATrap(f"The packet is an SNMP {type(pdu).__name__}, not a trap.")
            oid, uptime, values = _v1(v1, v2c, rfc2576, pdu)
        else:
            if pdu.tagSet == v2c.InformRequestPDU.tagSet:
                reply = _ack(v2c, encoder, msg, pdu)
            elif pdu.tagSet != v2c.SNMPv2TrapPDU.tagSet:
                raise _NotATrap(f"The packet is an SNMP {type(pdu).__name__}, not a trap or an inform.")
            oid, uptime, values = _v2c(v2c, pdu)
    except _NotATrap as e:
        raise ValueError(str(e)) from None
    except Exception:
        raise ValueError("The packet is damaged: it starts like SNMP but cannot be read.") from None
    return Trap(source, "", oid, uptime, values, Moment(received)), community, reply


def _v1(v1: Any, v2c: Any, rfc2576: Any, pdu: Any) -> tuple[str, Duration, list[SnmpValue]]:
    """RFC 3584 3.1. The three extra bindings of rule 4 are for a proxy that forwards, not for a receiver."""
    t = v1.apiTrapPDU
    generic = int(t.get_generic_trap(pdu))
    if generic == 6:
        oid = f"{t.get_enterprise(pdu)}.0.{int(t.get_specific_trap(pdu))}"
    elif 0 <= generic <= 5:
        oid = f"{_GENERIC}.{generic + 1}"
    else:
        raise _NotATrap(f"The version 1 trap has an unknown generic trap number {generic}.")
    values = []
    for name, value in t.get_varbinds(pdu):
        if value.tagSet == v1.NetworkAddress.tagSet:
            value = value.getComponent()
        values.append(SnmpValue(*_plain(v2c, name, rfc2576.V1_TO_V2_VALUE_MAP[value.tagSet].clone(value))))
    return oid, _ticks(t.get_timestamp(pdu)), values


def _v2c(v2c: Any, pdu: Any) -> tuple[str, Duration | None, list[SnmpValue]]:
    binds = list(v2c.apiPDU.get_varbinds(pdu))
    uptime: Duration | None = None
    if binds and str(binds[0][0]) == _SYS_UPTIME:
        uptime = _ticks(binds.pop(0)[1])
    if not binds or str(binds[0][0]) != _TRAP_OID:
        raise _NotATrap("The version 2c notification has no snmpTrapOID, so which trap it is cannot be known.")
    oid = binds.pop(0)[1]
    if not isinstance(oid, v2c.ObjectIdentifier):
        raise _NotATrap("The version 2c notification has a snmpTrapOID that is not an OID.")
    return str(oid), uptime, [SnmpValue(*_plain(v2c, n, v)) for n, v in binds]


def _ack(v2c: Any, encoder: Any, msg: Any, pdu: Any) -> bytes:
    """The Response to an inform: same request-id, community and bindings, error-status 0."""
    rsp = v2c.apiPDU.get_response(pdu)
    v2c.apiPDU.set_varbind_list(rsp, v2c.apiPDU.get_varbind_list(pdu))
    out = v2c.Message()
    v2c.apiMessage.set_defaults(out)
    v2c.apiMessage.set_community(out, v2c.apiMessage.get_community(msg))
    v2c.apiMessage.set_pdu(out, rsp)
    return bytes(encoder.encode(out))


# --- saved replay files ----------------------------------------------------------------------

def dump(t: Trap) -> dict[str, object]:
    """JSON-safe. Holds no community: a Trap never has one."""
    return {
        "source": str(t.source),
        "device": t.device,
        "oid": t.oid,
        "uptime_ticks": None if t.uptime is None else round(t.uptime.value * 100),
        "values": [[v.oid, v.kind, v.text] for v in t.values],
        "received": t.received.to_python().isoformat(),
    }


def load(d: dict[str, object]) -> Trap:
    try:
        source, device, oid, ticks, values, received = (
            d["source"], d["device"], d["oid"], d["uptime_ticks"], d["values"], d["received"])
        if not (isinstance(source, str) and isinstance(device, str) and isinstance(oid, str)
                and isinstance(received, str) and isinstance(values, list)
                and (ticks is None or (isinstance(ticks, int) and not isinstance(ticks, bool)))):
            raise TypeError
        vals = []
        for v in values:
            if not (isinstance(v, list) and len(v) == 3 and all(isinstance(x, str) for x in v)):
                raise TypeError
            vals.append(SnmpValue(v[0], v[1], v[2]))
        return Trap(IP(source), device, oid, None if ticks is None else _ticks(ticks), vals,
                    Moment(datetime.fromisoformat(received)))
    except (KeyError, TypeError, ValueError):
        raise ValueError("A saved trap is damaged: it lacks a field or a field has the wrong form.") from None
