"""SNMP reads: snmp_get and snmp_walk, read-only.

pysnmp and keyring are imported only for a live call. With BOGO_REPLAY set, values come from
<folder>/<device>/snmp.txt (oid, kind, text, tab separated) and nothing connects.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from bogolang import clock, device
from bogolang.device import Device, _missing
from bogolang.units import Duration

__all__ = ["SnmpValue", "snmp_get", "snmp_walk"]

_NUMBERS = ("integer", "counter", "gauge", "timeticks")
AUTH = ("sha", "md5", "sha256", "sha512", "none")
PRIV = ("aes", "aes256", "des", "none")
_OID = re.compile(r"\.?(\d+(\.\d+)*)")


class SnmpValue:
    """One SNMP value. str() gives its text.

    oid: the OID in numbers, such as 1.3.6.1.2.1.1.5.0
    kind: integer, counter, gauge, timeticks, ip, oid, text or bytes
    text: the value as text; bytes are written in hex as 0a:1b:2c, timeticks in hundredths of a second"""

    __slots__ = ("oid", "kind", "text")

    def __init__(self, oid: str, kind: str, text: str) -> None:
        self.oid = oid
        self.kind = kind
        self.text = text

    @property
    def number(self) -> int:
        """The value as a whole number, for integer, counter, gauge and timeticks. ValueError for any other kind."""
        if self.kind not in _NUMBERS:
            raise ValueError(f"The value at {self.oid} is {self.kind}, not a number. Use .text to read it.")
        return int(self.text)

    def __str__(self) -> str:
        return self.text

    def __repr__(self) -> str:
        return f"SnmpValue(oid={self.oid!r}, kind={self.kind!r}, text={self.text!r})"


def _oid(oid: str) -> str:
    m = _OID.fullmatch(oid.strip())
    if not m:
        raise ValueError(f"'{oid}' is not an OID in numbers. MIB names are not supported yet: "
                         "write the number, for example 1.3.6.1.2.1.1.5.0 for sysName.0.")
    return m.group(1)


def _octets(b: bytes) -> tuple[str, str]:
    """(kind, text): readable text as it is, anything else as hex like 0a:1b:2c."""
    try:
        s = b.decode("utf-8")
        if all(c.isprintable() or c in "\r\n\t" for c in s):
            return "text", s
    except UnicodeDecodeError:
        pass
    return "bytes", b.hex(":")


# --- logins ----------------------------------------------------------------------------------

def _key(profile: str) -> str:
    return f"snmp:{profile}"


def _validate(profile: str, s: dict[str, str]) -> dict[str, str]:
    """The settings to store. Messages name fields only, never their values."""
    where = f"SNMP login '{profile}'"
    v = s.get("version", "")
    if v == "2c":
        if not s.get("community"):
            raise ValueError(f"{where}: version 2c needs a community.")
        return {"version": "2c", "community": s["community"]}
    if v != "3":
        raise ValueError(f"{where}: the version must be 2c or 3.")
    auth, priv = s.get("auth", "sha").lower(), s.get("priv", "aes").lower()
    if not s.get("user"):
        raise ValueError(f"{where}: version 3 needs a user name.")
    if auth not in AUTH:
        raise ValueError(f"{where}: auth must be one of {', '.join(AUTH)}.")
    if priv not in PRIV:
        raise ValueError(f"{where}: priv must be one of {', '.join(PRIV)}.")
    if auth == "none" and priv != "none":
        raise ValueError(f"{where}: privacy needs authentication. Choose an auth protocol or set priv to none.")
    out = {"version": "3", "user": s["user"], "auth": auth, "auth_password": "", "priv": priv, "priv_password": ""}
    for field, proto in (("auth_password", auth), ("priv_password", priv)):
        if proto != "none":
            if len(s.get(field, "")) < 8:  # RFC 3414: shorter pass phrases are refused by agents
                raise ValueError(f"{where}: {field} must be at least 8 characters.")
            out[field] = s[field]
    return out


def store_snmp_login(profile: str, settings: dict[str, str]) -> None:
    """Check and save SNMP settings in the operating system's protected store (for `bogo login --snmp`)."""
    value = json.dumps(_validate(profile, settings))
    try:
        import keyring
    except ImportError:
        raise _missing("keyring") from None
    keyring.set_password("bogolang", _key(profile), value)


def forget_snmp_login(profile: str) -> None:
    try:
        import keyring
    except ImportError:
        raise _missing("keyring") from None
    if keyring.get_password("bogolang", _key(profile)) is None:
        raise ValueError(f"No SNMP login is stored for profile '{profile}'.")
    keyring.delete_password("bogolang", _key(profile))


def _snmp_login(d: Device) -> dict[str, str]:
    profile = d.extra.get("snmp", "") or "default"
    try:
        import keyring
        from keyring.errors import KeyringError
    except ImportError:
        raise _missing("keyring") from None
    try:
        raw = keyring.get_password("bogolang", _key(profile))
    except KeyringError:
        raw = None
    if not raw:
        raise RuntimeError(f"No SNMP login is stored for profile '{profile}' (device {d.name}). "
                           f"Store one first with: bogo login --snmp {profile}")
    try:
        got = json.loads(raw)
        return _validate(profile, {str(k): str(v) for k, v in got.items()})
    except (ValueError, AttributeError):
        raise RuntimeError(f"The stored SNMP login for profile '{profile}' is damaged. "
                           f"Store it again with: bogo login --snmp {profile}") from None


# --- live (pysnmp) ---------------------------------------------------------------------------
# Not covered by the tests: they replace _live_get and _live_walk and never send a packet.

def _pysnmp() -> Any:
    try:
        from pysnmp.hlapi.v3arch import asyncio as h  # type: ignore[import-untyped]  # no type hints shipped
    except ImportError:
        raise _missing("pysnmp") from None
    return h


def _plain(h: Any, name: Any, value: Any) -> tuple[str, str, str]:
    oid = str(name)
    if isinstance(value, h.TimeTicks):
        return oid, "timeticks", str(int(value))
    if isinstance(value, (h.Counter32, h.Counter64)):
        return oid, "counter", str(int(value))
    if isinstance(value, (h.Gauge32, h.Unsigned32)):
        return oid, "gauge", str(int(value))
    if isinstance(value, h.Integer32):  # rfc1902.Integer is a subclass of Integer32, not the other way
        return oid, "integer", str(int(value))
    if isinstance(value, h.IpAddress):
        return oid, "ip", ".".join(str(x) for x in value.asOctets())
    if isinstance(value, h.ObjectIdentifier):
        return oid, "oid", str(value)
    if isinstance(value, h.OctetString):  # also Opaque and Bits
        return (oid, *_octets(value.asOctets()))
    return oid, "text", str(value)


async def _open(h: Any, d: Device, login: dict[str, str], timeout: float) -> tuple[Any, Any, Any]:
    if login["version"] == "2c":
        auth = h.CommunityData(login["community"], mpModel=1)
    else:
        auths = {"sha": h.usmHMACSHAAuthProtocol, "md5": h.usmHMACMD5AuthProtocol,
                 "sha256": h.usmHMAC192SHA256AuthProtocol, "sha512": h.usmHMAC384SHA512AuthProtocol,
                 "none": h.usmNoAuthProtocol}
        privs = {"aes": h.usmAesCfb128Protocol, "aes256": h.usmAesCfb256Protocol, "des": h.usmDESPrivProtocol,
                 "none": h.usmNoPrivProtocol}
        auth = h.UsmUserData(login["user"], authKey=login["auth_password"] or None,
                             privKey=login["priv_password"] or None,
                             authProtocol=auths[login["auth"]], privProtocol=privs[login["priv"]])
    # retries=1: a dead device costs two timeouts, not the six of pysnmp's default
    udp = h.Udp6TransportTarget if d.ip.version == 6 else h.UdpTransportTarget  # DESIGN.md 91.2 1h-1
    target = await udp.create((str(d.ip), 161), timeout=timeout, retries=1)
    return h.SnmpEngine(), auth, target


def _fail(d: Device, ind: object, status: object) -> RuntimeError:
    if ind:
        return RuntimeError(f"SNMP to {d.name} ({d.ip}) failed: {ind}.")
    return RuntimeError(f"{d.name} ({d.ip}) answered with an SNMP error: {status}.")


def _live_get(d: Device, oid: str, timeout: float, login: dict[str, str]) -> tuple[str, str, str]:
    h = _pysnmp()

    async def go() -> tuple[str, str, str]:
        engine, auth, target = await _open(h, d, login, timeout)
        try:
            ind, status, _, binds = await h.get_cmd(engine, auth, target, h.ContextData(),
                                                    h.ObjectType(h.ObjectIdentity(oid)), lookupMib=False)
        finally:
            engine.close_dispatcher()
        if ind or status:
            raise _fail(d, ind, status)
        name, value = binds[0]
        if isinstance(value, (h.NoSuchObject, h.NoSuchInstance, h.EndOfMibView)):
            raise LookupError(f"{d.name} has no value at {oid}.")
        return _plain(h, name, value)

    return asyncio.run(go())


def _live_walk(d: Device, oid: str, timeout: float, login: dict[str, str]) -> list[tuple[str, str, str]]:
    h = _pysnmp()

    async def go() -> list[tuple[str, str, str]]:
        engine, auth, target = await _open(h, d, login, timeout)
        out: list[tuple[str, str, str]] = []
        try:
            async for ind, status, _, binds in h.walk_cmd(engine, auth, target, h.ContextData(),
                                                          h.ObjectType(h.ObjectIdentity(oid)),
                                                          lexicographicMode=False, lookupMib=False):
                if ind or status:
                    raise _fail(d, ind, status)
                out.extend(_plain(h, name, value) for name, value in binds)
        finally:
            engine.close_dispatcher()
        return out

    return asyncio.run(go())


# --- replay and the public calls -------------------------------------------------------------

def _replay_file(folder: str, d: Device) -> Path:
    return Path(folder) / d.name / "snmp.txt"


def _replay_lines(f: Path) -> list[SnmpValue]:
    if not f.is_file():
        return []
    out = []
    for line in f.read_text(encoding="utf-8").splitlines():
        parts = line.split("\t", 2)
        if len(parts) == 3:
            out.append(SnmpValue(*parts))
    return out


def _save(d: Device, values: list[SnmpValue]) -> None:
    save = os.environ.get("BOGO_SAVE_REPLAY")
    if not save or not values:
        return
    f = _replay_file(save, d)
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as out:  # one line per value; a line break inside text becomes a space
        out.writelines(f"{v.oid}\t{v.kind}\t{' '.join(v.text.splitlines())}\n" for v in values)


def _scrub(message: str, login: dict[str, str]) -> str:
    for k in ("community", "auth_password", "priv_password"):
        if login.get(k):
            message = message.replace(login[k], "<secret>")
    return message


def _call(d: Device, verb: str, oid: str, timeout: Duration) -> list[SnmpValue]:
    command = f"{verb} {oid.strip()}"
    if isinstance(a := d.ip.to_python(), ipaddress.IPv6Address) and a.scope_id:  # M29, before anything is sent or read (91.2 1h-1)
        raise ValueError(f"snmp: the address {d.ip} of {d.name} holds a zone. SNMP to a link-local address is not "
                         "supported in this version. Give its global address.")
    start, t0 = clock.now_utc(), time.monotonic()
    login: dict[str, str] = {}
    try:
        o = _oid(oid)
        replay = os.environ.get("BOGO_REPLAY")
        if replay:
            f = _replay_file(replay, d)
            lines = _replay_lines(f)
            if verb == "snmp_get":
                values = [v for v in lines if v.oid == o][:1]
                if not values:
                    raise RuntimeError(f"Replay mode has no saved SNMP value for {o} on {d.name}. "
                                       f"The file needed is {f}, with a line for {o}.")
            else:
                values = [v for v in lines if v.oid.startswith(o + ".")]
        else:
            login = _snmp_login(d)
            seconds = timeout.to("s")
            if verb == "snmp_get":
                values = [SnmpValue(*_live_get(d, o, seconds, login))]
            else:
                values = [SnmpValue(*t) for t in _live_walk(d, o, seconds, login)]
            _save(d, values)
    except Exception as e:
        text = _scrub(str(e), login)
        device._RECORD.append(device.RecordEntry(d.name, command, start, time.monotonic() - t0, False, text))
        if text != str(e):
            raise RuntimeError(text) from None
        raise
    device._RECORD.append(device.RecordEntry(d.name, command, start, time.monotonic() - t0, True, ""))
    return values


def snmp_get(d: Device, oid: str, timeout: Duration = Duration(2, "s")) -> SnmpValue:
    """One value. LookupError when the device has nothing at that OID."""
    return _call(d, "snmp_get", oid, timeout)[0]


def snmp_walk(d: Device, oid: str, timeout: Duration = Duration(2, "s")) -> list[SnmpValue]:
    """Every value under the OID, in the device's order. Empty when there is none."""
    return _call(d, "snmp_walk", oid, timeout)
