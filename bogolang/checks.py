"""Service checks (DESIGN.md 29.10 and 29.11): certificate, web, DNS, NTP and SIP.

A check never stops the program because the service is down, slow or answers nonsense: it gives
.ok False and the reason in .error. Only a fault of the program (a port out of range, an unknown
kind) raises.

With BOGO_REPLAY set nothing connects: each result is read from
<folder>/checks/<kind>_<slug>.json. BOGO_SAVE_REPLAY writes those files. http_check uses the
replay of web.py.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import struct
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar

from . import clock, device, reach, web
from .device import Device
from .net import IP
from .reach import Moment
from .units import Duration

__all__ = ["CertCheck", "HttpCheck", "DnsCheck", "NtpCheck", "SipCheck",
           "cert_check", "http_check", "dns_check", "ntp_check", "sip_check"]

Host = str | IP | Device

_TWO_SECONDS = Duration(2, "s")
_FIVE_SECONDS = Duration(5, "s")
_TEN_SECONDS = Duration(10, "s")
_DNS_KINDS = ("A", "AAAA", "PTR", "MX", "NS", "TXT", "CNAME", "SOA")
_DNS_PORT = 53  # private, so that a test can use a high port on 127.0.0.1
_NTP_PORT = 123
_NTP_EPOCH = 2208988800  # seconds from 1900, where NTP counts from, to 1970


# --- the results -------------------------------------------------------------------------------

class _Check:
    __slots__ = ("ok", "error", "time")

    def __init__(self, error: str, seconds: float) -> None:
        self.ok = not error
        self.error = error
        self.time = Duration(seconds, "s")

    def __bool__(self) -> bool:
        return self.ok

    def _more(self) -> str:
        return ""

    def __repr__(self) -> str:
        state = "ok" if self.ok else f"failed: {self.error}"
        return f"{type(self).__name__}({state}{self._more()}, in {self.time})"


class CertCheck(_Check):
    """The certificate of a TLS service. .ok: one was read and it has not expired."""
    __slots__ = ("expires", "days_left", "subject", "issuer", "names", "trusted", "self_signed")

    def __init__(self, error: str, seconds: float, expires: Moment | None = None, subject: str = "",
                 issuer: str = "", names: list[str] | None = None, trusted: bool = False,
                 self_signed: bool = False) -> None:
        self.days_left = 0
        if expires is not None:
            left = (expires.to_python() - clock.now_utc()).total_seconds()
            self.days_left = math.floor(left / 86400)
            if left <= 0 and not error:
                error = f"the certificate expired on {expires}"
        super().__init__(error, seconds)
        self.expires = expires
        self.subject = subject
        self.issuer = issuer
        self.names = list(names or [])
        self.trusted = trusted
        self.self_signed = self_signed

    def _more(self) -> str:
        if self.expires is None:
            return ""
        return (f", expires {self.expires.date}, {self.days_left} days left"
                f"{', trusted' if self.trusted else ', not trusted'}{', self-signed' if self.self_signed else ''}")


class HttpCheck(_Check):
    """A web address. .ok: the status is below 400."""
    __slots__ = ("status",)

    def __init__(self, error: str, seconds: float, status: int = 0) -> None:
        super().__init__(error, seconds)
        self.status = status

    def _more(self) -> str:
        return f", status {self.status}" if self.status else ""


class DnsCheck(_Check):
    """A DNS question. .answers holds the records as text."""
    __slots__ = ("answers",)

    def __init__(self, error: str, seconds: float, answers: list[str] | None = None) -> None:
        super().__init__(error, seconds)
        self.answers = list(answers or [])

    def _more(self) -> str:
        return f", {', '.join(self.answers)}" if self.answers else ""


class NtpCheck(_Check):
    """An NTP server. .offset is this computer's clock against the server."""
    __slots__ = ("offset", "delay", "stratum")

    def __init__(self, error: str, seconds: float, offset: float = 0.0, delay: float = 0.0,
                 stratum: int = 0) -> None:
        super().__init__(error, seconds)
        self.offset = Duration(offset, "s")
        self.delay = Duration(delay, "s")
        self.stratum = stratum

    def _more(self) -> str:
        return f", offset {self.offset}, delay {self.delay}, stratum {self.stratum}" if self.ok else ""


class SipCheck(_Check):
    """A SIP device asked with OPTIONS. .ok: it answered in SIP, whatever the status."""
    __slots__ = ("status", "reason", "server")

    def __init__(self, error: str, seconds: float, status: int = 0, reason: str = "", server: str = "") -> None:
        super().__init__(error, seconds)
        self.status = status
        self.reason = reason
        self.server = server

    def _more(self) -> str:
        if not self.status:
            return ""
        return f", {self.status} {self.reason}" + (f", {self.server}" if self.server else "")


# --- shared parts ------------------------------------------------------------------------------

def _address(host: Host) -> str:
    text = str(host.ip) if isinstance(host, Device) else str(host).strip()
    if not text:
        raise ValueError("The host is empty. Give a name, an address or a Device.")
    return text


def _who(host: Host, text: str) -> str:
    return host.name if isinstance(host, Device) else text


def _port(port: int) -> None:
    if not 1 <= port <= 65535:
        raise ValueError(f"port {port} is out of range. A port is 1 to 65535.")


def _is_address(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def _hostport(text: str, port: int) -> str:
    return f"[{text}]:{port}" if ":" in text else f"{text}:{port}"


def _slug(key: str) -> str:
    plain = re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_")[:60]
    return f"{plain}_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:8]}"


def _reason(e: BaseException, timeout: Duration) -> str:
    """A short reason for a failure of the network."""
    if isinstance(e, TimeoutError):
        return f"no answer within {timeout}"
    if isinstance(e, (ConnectionRefusedError, ConnectionResetError)):
        return "nothing answers on that port (connection refused)"
    if isinstance(e, socket.gaierror):
        return "the name does not resolve"
    if isinstance(e, ssl.SSLError):
        return f"the TLS handshake failed ({e.reason or e})"
    if isinstance(e, OSError) and e.strerror:
        return e.strerror
    return str(e) or type(e).__name__


def _udp(host: str, port: int, seconds: float) -> socket.socket:
    family, kind, proto, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)[0]
    s = socket.socket(family, kind, proto)
    s.settimeout(seconds)
    s.connect(address)
    return s


_R = TypeVar("_R", bound=_Check)


def _run(kind: str, key: str, who: str, timeout: Duration, live: Callable[[], dict[str, Any]],
         build: Callable[[dict[str, Any], str, float], _R]) -> _R:
    """One check, with replay, saving and one line in the run record."""
    start, t0 = clock.now_utc(), time.monotonic()

    def done(ok: bool, error: str) -> None:
        device._RECORD.append(device.RecordEntry(who, f"{kind}_check {key}", start, time.monotonic() - t0, ok, error))

    replay = os.environ.get("BOGO_REPLAY")
    if replay:
        f = Path(replay) / "checks" / f"{kind}_{_slug(key)}.json"
        try:
            if not f.is_file():
                raise RuntimeError(f"Replay mode has no saved answer for {kind}_check {key}. The file needed is {f}.")
            try:
                saved = json.loads(f.read_text(encoding="utf-8"))
                fields, error, seconds = dict(saved["fields"]), str(saved["error"]), float(saved["seconds"])
            except (ValueError, KeyError, TypeError):
                raise RuntimeError(f"The saved answer {f} is damaged. It must be JSON with \"fields\", "
                                   "\"error\" and \"seconds\".") from None
        except RuntimeError as e:
            done(False, str(e))
            raise
    else:
        try:
            fields, error = live(), ""
        except Exception as e:
            fields, error = {}, _reason(e, timeout)
        seconds = time.monotonic() - t0
        save = os.environ.get("BOGO_SAVE_REPLAY")
        if save:
            folder = Path(save) / "checks"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{kind}_{_slug(key)}.json").write_text(
                json.dumps({"fields": fields, "error": error, "seconds": seconds}, ensure_ascii=False), encoding="utf-8")
    result = build(fields, error, seconds)
    done(result.ok, result.error)
    return result


# --- certificate -------------------------------------------------------------------------------

def _cert_get(host: str, port: int, seconds: float) -> tuple[bytes, bool]:
    """The one function that talks to a TLS service: its certificate as sent, read without
    checking it, and whether a normal checked connection succeeds."""
    loose = ssl.create_default_context()
    loose.check_hostname = False
    loose.verify_mode = ssl.CERT_NONE
    sni = None if _is_address(host) else host
    with socket.create_connection((host, port), timeout=seconds) as raw, \
            loose.wrap_socket(raw, server_hostname=sni) as s:
        der = s.getpeercert(binary_form=True)
    if not der:
        raise RuntimeError("the server sent no certificate")
    try:
        with socket.create_connection((host, port), timeout=seconds) as raw, \
                ssl.create_default_context().wrap_socket(raw, server_hostname=host):
            pass
        trusted = True
    except OSError:  # ssl errors are OSErrors too
        trusted = False
    return der, trusted


def _cert_live(host: str, port: int, timeout: Duration) -> dict[str, Any]:
    from cryptography import x509

    der, trusted = _cert_get(host, port, timeout.value)
    try:
        cert = x509.load_der_x509_certificate(der)
    except ValueError:
        raise RuntimeError("the certificate sent cannot be read") from None
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        names = [*san.get_values_for_type(x509.DNSName), *(str(a) for a in san.get_values_for_type(x509.IPAddress))]
    except x509.ExtensionNotFound:
        names = []
    return {"expires": cert.not_valid_after_utc.isoformat(), "subject": cert.subject.rfc4514_string(),
            "issuer": cert.issuer.rfc4514_string(), "names": names, "trusted": trusted,
            "self_signed": cert.subject == cert.issuer}


def cert_check(host: Host, port: int = 443, timeout: Duration = _FIVE_SECONDS) -> CertCheck:
    """Read the certificate of a TLS service, even one this computer does not trust."""
    _port(port)
    text = _address(host)
    try:
        import cryptography  # noqa: F401
    except ImportError:
        raise device._missing("cryptography") from None

    def build(f: dict[str, Any], error: str, seconds: float) -> CertCheck:
        if "expires" not in f:
            return CertCheck(error, seconds)
        return CertCheck(error, seconds, Moment(datetime.fromisoformat(str(f["expires"]))), str(f["subject"]),
                         str(f["issuer"]), [str(n) for n in f["names"]], bool(f["trusted"]), bool(f["self_signed"]))

    return _run("cert", _hostport(text, port), _who(host, text), timeout,
                lambda: _cert_live(text, port, timeout), build)


# --- web ---------------------------------------------------------------------------------------

def http_check(url: str, timeout: Duration = _TEN_SECONDS, verify: bool = True) -> HttpCheck:
    """Read a web address. .ok for a status below 400. Sends no token."""
    t0 = time.monotonic()
    try:
        reply = web.request(url, None, {"User-Agent": "bogolang"}, verify, timeout, fail=False)
    except RuntimeError as e:
        if os.environ.get("BOGO_REPLAY"):  # nothing connects in a replay: a missing file is a fault
            raise
        return HttpCheck(str(e), time.monotonic() - t0)
    error = "" if reply.status < 400 else f"the server answered with status {reply.status}"
    return HttpCheck(error, time.monotonic() - t0, reply.status)


# --- DNS ---------------------------------------------------------------------------------------

def _dns_ask(name: str, server: str | None, kind: str, seconds: float) -> list[str]:
    """The one function that asks a DNS server. server None: the computer's own."""
    import dns.exception
    import dns.resolver

    r = dns.resolver.Resolver(configure=server is None)
    if server is not None:
        r.nameservers = [str(reach._host_ip(server))]
        r.port = _DNS_PORT
    try:
        answer = r.resolve(name, kind, lifetime=seconds, search=False)
    except dns.resolver.NXDOMAIN:
        raise RuntimeError(f"the name {name} does not exist") from None
    except dns.resolver.NoAnswer:
        raise RuntimeError(f"the name {name} has no {kind} record") from None
    except dns.exception.Timeout:
        raise RuntimeError(f"no answer within {seconds:g}s") from None
    except dns.resolver.NoNameservers:
        raise RuntimeError("the server could not answer (it refused or failed)") from None
    return [rr.to_text().rstrip(".") for rr in answer]


def dns_check(name: str, server: Host | None = None, kind: str = "A", timeout: Duration = _TWO_SECONDS) -> DnsCheck:
    """Ask a DNS server for a name. For PTR, name may be an address."""
    kind = kind.upper()
    if kind not in _DNS_KINDS:
        raise ValueError(f"'{kind}' is not a DNS kind Bogolang asks for. Kinds: {', '.join(_DNS_KINDS)}.")
    name = name.strip()
    if not name:
        raise ValueError("The name to ask for is empty.")
    if kind == "PTR" and _is_address(name):
        name = ipaddress.ip_address(name).reverse_pointer
    where = None if server is None else _address(server)
    try:
        import dns.resolver  # noqa: F401
    except ImportError:
        raise device._missing("dnspython") from None
    key = f"{name} {kind}" + (f" @{where}" if where else "")
    who = "dns" if server is None or where is None else _who(server, where)
    return _run("dns", key, who, timeout, lambda: {"answers": _dns_ask(name, where, kind, timeout.value)},
                lambda f, error, seconds: DnsCheck(error, seconds, [str(a) for a in f.get("answers", [])]))


# --- NTP ---------------------------------------------------------------------------------------

def _ntp_ask(server: str, port: int, packet: bytes, seconds: float) -> bytes:
    """The one function that talks to an NTP server: one question, one answer."""
    with _udp(server, port, seconds) as s:
        s.send(packet)
        return s.recv(512)


def _ntp_time(raw: bytes) -> float:
    whole, part = struct.unpack("!II", raw)
    if whole < 2**31:  # the 32-bit count starts again in February 2036
        whole += 2**32
    return float(whole - _NTP_EPOCH + part / 2**32)


def _ntp_live(server: str, timeout: Duration) -> dict[str, Any]:
    t1 = clock.now_utc().timestamp()
    m0 = time.monotonic()
    sent = t1 + _NTP_EPOCH
    stamp = struct.pack("!II", int(sent) % 2**32, int((sent % 1) * 2**32))
    packet = bytes([0x23]) + bytes(39) + stamp  # leap 0, version 4, mode 3 (client)
    reply = _ntp_ask(server, _NTP_PORT, packet, timeout.value)
    t4 = t1 + (time.monotonic() - m0)
    if len(reply) < 48 or reply[0] & 7 != 4 or reply[24:32] != stamp:
        raise RuntimeError("the answer is not an NTP answer to this question")
    if reply[1] == 0:
        code = reply[12:16].decode("ascii", "replace").strip("\x00 ")
        raise RuntimeError(f"the server refused to give the time (kiss code {code or 'none'})")
    if reply[0] >> 6 == 3:
        raise RuntimeError("the server says its own clock is not synchronised")
    t1 = _ntp_time(stamp)  # the same value the server saw, to the bit
    t2, t3 = _ntp_time(reply[32:40]), _ntp_time(reply[40:48])
    return {"offset": ((t2 - t1) + (t3 - t4)) / 2, "delay": (t4 - t1) - (t3 - t2), "stratum": reply[1]}


def ntp_check(server: Host, timeout: Duration = _TWO_SECONDS) -> NtpCheck:
    """Ask an NTP server for the time. .offset is this computer's clock against it."""
    text = _address(server)
    return _run("ntp", text, _who(server, text), timeout, lambda: _ntp_live(text, timeout),
                lambda f, error, seconds: NtpCheck(error, seconds, float(f.get("offset", 0.0)),
                                                   float(f.get("delay", 0.0)), int(f.get("stratum", 0))))


# --- SIP ---------------------------------------------------------------------------------------

def _sip_options(host: str, port: int, transport: str, local: str, local_port: int) -> bytes:
    """One OPTIONS request (RFC 3261). It asks what the device supports and changes nothing."""
    me = _hostport(local, local_port)
    lines = [f"OPTIONS sip:{_hostport(host, port)} SIP/2.0",
             f"Via: SIP/2.0/{transport.upper()} {me};branch=z9hG4bK{uuid.uuid4().hex};rport",
             "Max-Forwards: 70",
             f"From: <sip:bogolang@{me}>;tag={uuid.uuid4().hex[:10]}",
             f"To: <sip:{_hostport(host, port)}>",
             f"Call-ID: {uuid.uuid4().hex}@bogolang",
             "CSeq: 1 OPTIONS",
             f"Contact: <sip:bogolang@{me};transport={transport}>",
             "Accept: application/sdp",
             "User-Agent: bogolang",
             "Content-Length: 0", "", ""]
    return "\r\n".join(lines).encode("utf-8")


def _sip_ask(host: str, port: int, transport: str, seconds: float) -> str:
    """The one function that talks to a SIP device: one OPTIONS, the head of the first answer."""
    s = _udp(host, port, seconds) if transport == "udp" else socket.create_connection((host, port), timeout=seconds)
    with s:
        local, local_port = s.getsockname()[:2]
        s.sendall(_sip_options(host, port, transport, str(local), int(local_port)))
        if transport == "udp":
            return s.recv(65535).decode("utf-8", "replace")
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        return data.decode("utf-8", "replace")


def _sip_live(host: str, port: int, transport: str, timeout: Duration) -> dict[str, Any]:
    text = _sip_ask(host, port, transport, timeout.value)
    m = re.match(r"SIP/2\.0 ([1-6]\d\d) ([^\r\n]*)\r?\n", text)
    if m is None:
        raise RuntimeError("the answer is not a SIP answer")
    head = re.split(r"\r?\n\r?\n", text, maxsplit=1)[0]
    server = ""
    for name in ("Server", "User-Agent"):
        found = re.search(rf"^{name}[ \t]*:[ \t]*(.*?)[ \t]*\r?$", head, re.IGNORECASE | re.MULTILINE)
        if found:
            server = found[1]
            break
    return {"status": int(m[1]), "reason": m[2].strip(), "server": server}


def sip_check(host: Host, port: int = 5060, transport: str = "udp", timeout: Duration = _TWO_SECONDS) -> SipCheck:
    """Send one SIP OPTIONS. Any SIP answer makes .ok true: the status says the rest."""
    _port(port)
    transport = transport.lower()
    if transport not in ("udp", "tcp"):
        raise ValueError(f"transport '{transport}' is not known. Use \"udp\" or \"tcp\".")
    text = _address(host)
    return _run("sip", f"{_hostport(text, port)}/{transport}", _who(host, text), timeout,
                lambda: _sip_live(text, port, transport, timeout),
                lambda f, error, seconds: SipCheck(error, seconds, int(f.get("status", 0)), str(f.get("reason", "")),
                                                   str(f.get("server", ""))))
