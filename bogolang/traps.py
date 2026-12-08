"""SNMP traps: the decoding of one packet (version 1 or 2c) into a Trap.

The socket, the `from` filter and the `on trap` statement live elsewhere and call decode().
pysnmp is used only for its message coding (no SNMP engine, no socket) and is imported in decode().
The community is handed back to the caller for its check, and is never kept in a Trap.
"""
from __future__ import annotations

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


class Trap:
    """One SNMP trap or inform (version 1 or 2c), as the block of `on trap` is given it. The community
    is never kept.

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


def _pysnmp() -> tuple[Any, Any, Any, Any]:
    try:
        from pyasn1.codec.ber import decoder, encoder  # type: ignore[import-untyped]  # no type hints shipped
        from pysnmp.proto import api  # type: ignore[import-untyped]
        from pysnmp.proto.proxy import rfc2576  # type: ignore[import-untyped]
    except ImportError:
        raise _missing("pysnmp") from None
    return api, rfc2576, decoder, encoder


def _ticks(value: Any) -> Duration:
    return Duration(int(value) / 100, "s")  # TimeTicks are hundredths of a second


def decode(data: bytes, source: IP, received: datetime) -> tuple[Trap, str, bytes | None]:
    """One UDP packet. Gives (the trap, its community, the reply to send back).

    The reply is the acknowledgement of an InformRequest, ready to send as it is; None for a trap.
    ValueError with one plain sentence when the packet is not an SNMP version 1 or 2c notification.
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
        raise ValueError("The packet is SNMP version 3, which is not read in this version of Bogolang.")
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
