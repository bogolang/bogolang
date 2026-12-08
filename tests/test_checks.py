"""The service checks (DESIGN.md 29.10 and 29.11), tested from the contract.

Every stand-in server runs on 127.0.0.1 on a high port given by the system. Nothing else is
contacted: web._fetch is replaced, and the DNS questions go to a local stand-in.
"""
from __future__ import annotations

import ipaddress
import json
import re
import socket
import ssl
import struct
import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import dns.message
import dns.rcode
import dns.rdatatype
import dns.rrset
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from bogolang import checks, device, web
from bogolang.checks import cert_check, dns_check, http_check, ntp_check, sip_check
from bogolang.device import Device
from bogolang.net import IP
from bogolang.units import Duration

NOW = "2026-11-17T03:00:00+01:00"
NOW_TS = datetime.fromisoformat(NOW).timestamp()
EPOCH = 2208988800
SHORT = Duration(500, "ms")


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_NOW", NOW)
    monkeypatch.setattr(device, "_RECORD", [])

    def no_network(*a: object, **k: object) -> None:
        raise AssertionError("a test reached the real web._fetch")

    monkeypatch.setattr(web, "_fetch", no_network)


# --- stand-in servers on 127.0.0.1 -----------------------------------------------------------

def _udp_server(answer: Callable[[bytes], bytes | None]) -> Iterator[int]:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))

    def loop() -> None:
        while True:
            try:
                data, addr = s.recvfrom(65535)
            except OSError:
                return
            out = answer(data)
            if out is not None:
                s.sendto(out, addr)

    threading.Thread(target=loop, daemon=True).start()
    yield int(s.getsockname()[1])
    s.close()


def _tcp_server(serve: Callable[[socket.socket], None]) -> Iterator[int]:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()

    def loop() -> None:
        while True:
            try:
                conn, _ = s.accept()
            except OSError:
                return
            with conn:
                try:
                    serve(conn)
                except Exception:
                    pass

    threading.Thread(target=loop, daemon=True).start()
    yield int(s.getsockname()[1])
    s.close()


def _closed_port(kind: int) -> int:
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    port = int(s.getsockname()[1])
    s.close()
    return port


# --- certificate -----------------------------------------------------------------------------

class Cert:
    def __init__(self, folder: Path) -> None:
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "example.com")])
        real_now = datetime.now(timezone.utc).replace(microsecond=0)
        self.not_after = real_now + timedelta(days=30)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(real_now - timedelta(days=1)).not_valid_after(self.not_after)
                .add_extension(x509.SubjectAlternativeName([x509.DNSName("example.com"), x509.DNSName("localhost"),
                                                            x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                               critical=False)
                .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, content_commitment=False,
                                             key_encipherment=False, data_encipherment=False, key_agreement=False,
                                             crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
                .sign(key, hashes.SHA256()))
        self.pem = folder / "cert.pem"
        self.key = folder / "key.pem"
        self.pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        self.key.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))


@pytest.fixture
def tls(tmp_path: Path) -> Iterator[tuple[int, Cert, list[str]]]:
    cert = Cert(tmp_path)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert.pem, cert.key)
    names: list[str] = []
    ctx.sni_callback = lambda sock, name, c: names.append(name or "") and None

    def serve(conn: socket.socket) -> None:
        with ctx.wrap_socket(conn, server_side=True) as t:
            t.recv(1)

    for port in _tcp_server(serve):
        yield port, cert, names


def _at(moment: datetime, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_NOW", moment.isoformat())


def test_cert_read_even_when_not_trusted(tls: tuple[int, Cert, list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    port, cert, _ = tls
    _at(cert.not_after - timedelta(days=10, hours=1), monkeypatch)
    r = cert_check("127.0.0.1", port)
    assert r.ok and r.error == "" and bool(r)
    assert r.trusted is False and r.self_signed is True
    assert r.days_left == 10
    assert r.expires is not None and r.expires.to_python() == cert.not_after
    assert r.names == ["example.com", "localhost", "127.0.0.1"]
    assert r.subject == "CN=example.com" and r.issuer == "CN=example.com"
    assert r.time > Duration(0, "s")
    assert "CertCheck(ok" in repr(r) and "10 days left" in repr(r)
    [e] = device._RECORD
    assert (e.device, e.command, e.ok) == ("127.0.0.1", f"cert_check 127.0.0.1:{port}", True)


def test_cert_trusted_when_the_computer_trusts_it(tls: tuple[int, Cert, list[str]],
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    port, cert, _ = tls
    monkeypatch.setenv("SSL_CERT_FILE", str(cert.pem))
    assert cert_check(IP("127.0.0.1"), port).trusted is True


def test_cert_expired_is_not_ok_but_read(tls: tuple[int, Cert, list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    port, cert, _ = tls
    _at(cert.not_after + timedelta(hours=1), monkeypatch)
    r = cert_check("127.0.0.1", port)
    assert not r.ok and "expired" in r.error
    assert r.days_left == -1 and r.expires is not None
    assert device._RECORD[-1].ok is False


def test_cert_sends_the_name_as_sni(tls: tuple[int, Cert, list[str]]) -> None:
    port, _, names = tls
    cert_check("localhost", port)
    assert "localhost" in names


def test_cert_sends_no_sni_for_an_address(tls: tuple[int, Cert, list[str]]) -> None:
    port, _, names = tls
    cert_check("127.0.0.1", port)
    assert names == [""] * len(names)


def test_cert_closed_port_gives_ok_false() -> None:
    r = cert_check("127.0.0.1", _closed_port(socket.SOCK_STREAM), timeout=SHORT)
    assert not r.ok and r.error
    assert (r.expires, r.days_left, r.names, r.subject, r.trusted) == (None, 0, [], "", False)
    assert "failed" in repr(r)


def test_cert_server_without_tls_gives_ok_false() -> None:
    def junk(conn: socket.socket) -> None:
        conn.recv(4096)
        conn.sendall(b"HELLO this is not TLS\r\n" * 20)

    for port in _tcp_server(junk):
        r = cert_check("127.0.0.1", port, timeout=SHORT)
        assert not r.ok and r.error


@pytest.mark.parametrize("port", [0, 65536, -1])
def test_cert_port_out_of_range(port: int) -> None:
    with pytest.raises(ValueError, match="out of range"):
        cert_check("example.com", port)


def test_cert_empty_host() -> None:
    with pytest.raises(ValueError, match="empty"):
        cert_check("  ")


# --- web ---------------------------------------------------------------------------------------

class Fetch:
    def __init__(self, status: int = 200, error: BaseException | None = None) -> None:
        self.status, self.error = status, error
        self.headers: list[dict[str, str]] = []

    def __call__(self, url: str, headers: dict[str, str], verify: bool, seconds: float) -> tuple[int, str, dict[str, str]]:
        self.headers.append(dict(headers))
        if self.error is not None:
            raise self.error
        return self.status, "fine", {}


def test_http_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    f = Fetch(200)
    monkeypatch.setattr(web, "_fetch", f)
    r = http_check("https://www.example.com/health")
    assert r.ok and r.status == 200 and r.error == ""
    assert "Authorization" not in f.headers[0]
    assert len(device._RECORD) == 1  # the line of web.request, none more


def test_http_status_400_and_more_is_not_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "_fetch", Fetch(503))
    r = http_check("https://www.example.com/")
    assert not r.ok and r.status == 503 and "503" in r.error


def test_http_network_failure_is_not_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "_fetch", Fetch(error=TimeoutError("timed out")))
    r = http_check("https://www.example.com/")
    assert not r.ok and r.status == 0 and "timed out" in r.error
    assert len(device._RECORD) == 1


def test_http_not_a_web_address() -> None:
    with pytest.raises(ValueError):
        http_check("ftp://example.com/")


def test_http_replay_missing_file_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with pytest.raises(RuntimeError, match="file needed"):
        http_check("https://www.example.com/")


# --- DNS ---------------------------------------------------------------------------------------

ZONE = {("example.com.", "A"): ["192.0.2.10"], ("example.com.", "MX"): ["10 mail.example.com."],
        ("10.2.0.192.in-addr.arpa.", "PTR"): ["host.example.com."]}


def _dns_answer(data: bytes) -> bytes:
    q = dns.message.from_wire(data)
    r = dns.message.make_response(q)
    name, kind = q.question[0].name.to_text(), dns.rdatatype.to_text(q.question[0].rdtype)
    if (name, kind) in ZONE:
        r.answer.append(dns.rrset.from_text(name, 60, "IN", kind, *ZONE[(name, kind)]))
    elif not any(n == name for n, _ in ZONE):
        r.set_rcode(dns.rcode.NXDOMAIN)
    return r.to_wire()


@pytest.fixture
def dns_port(monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    for port in _udp_server(_dns_answer):
        monkeypatch.setattr(checks, "_DNS_PORT", port)
        yield port


def test_dns_a(dns_port: int) -> None:
    r = dns_check("example.com", "127.0.0.1")
    assert r.ok and r.answers == ["192.0.2.10"]
    [e] = device._RECORD
    assert e.command == "dns_check example.com A @127.0.0.1" and e.ok


def test_dns_mx_and_lower_case_kind(dns_port: int) -> None:
    assert dns_check("example.com", IP("127.0.0.1"), kind="mx").answers == ["10 mail.example.com"]


def test_dns_ptr_takes_an_address(dns_port: int) -> None:
    r = dns_check("192.0.2.10", "127.0.0.1", kind="PTR")
    assert r.ok and r.answers == ["host.example.com"]


def test_dns_name_that_does_not_exist(dns_port: int) -> None:
    r = dns_check("nothing.example.com", "127.0.0.1")
    assert not r.ok and "does not exist" in r.error and r.answers == []
    assert device._RECORD[-1].ok is False


def test_dns_no_record_of_that_kind(dns_port: int) -> None:
    r = dns_check("example.com", "127.0.0.1", kind="AAAA")
    assert not r.ok and "no AAAA record" in r.error


def test_dns_server_that_never_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    for port in _udp_server(lambda data: None):
        monkeypatch.setattr(checks, "_DNS_PORT", port)
        r = dns_check("example.com", "127.0.0.1", timeout=SHORT)
        assert not r.ok and "no answer" in r.error


def test_dns_no_server_uses_the_computer_resolver(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []

    def ask(name: str, server: str | None, kind: str, seconds: float) -> list[str]:
        seen.append((name, server, kind, seconds))
        return ["192.0.2.1"]

    monkeypatch.setattr(checks, "_dns_ask", ask)
    r = dns_check("example.com")
    assert r.ok and seen == [("example.com", None, "A", 2.0)]
    assert device._RECORD[0].device == "dns"


def test_dns_unknown_kind() -> None:
    with pytest.raises(ValueError, match="SRV"):
        dns_check("example.com", kind="SRV")


def test_dns_empty_name() -> None:
    with pytest.raises(ValueError, match="empty"):
        dns_check("")


# --- NTP ---------------------------------------------------------------------------------------

def _stamp(t: float) -> bytes:
    t += EPOCH
    return struct.pack("!II", int(t), int((t % 1) * 2**32))


def _ntp(stratum: int = 2, leap: int = 0, refid: bytes = b"GPS\x00", ahead: float = 2.0,
         echo: bool = True) -> Callable[[bytes], bytes]:
    seen: list[bytes] = []

    def answer(req: bytes) -> bytes:
        seen.append(req)
        ts = _stamp(NOW_TS + ahead)
        origin = req[40:48] if echo else bytes(8)
        return bytes([(leap << 6) | (4 << 3) | 4, stratum, 6, 0xEC]) + bytes(8) + refid + ts + origin + ts + ts

    setattr(answer, "seen", seen)
    return answer


def _ntp_server(monkeypatch: pytest.MonkeyPatch, answer: Callable[[bytes], bytes | None]) -> Iterator[int]:
    for port in _udp_server(answer):
        monkeypatch.setattr(checks, "_NTP_PORT", port)
        yield port


def test_ntp_offset_delay_stratum(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = _ntp()
    for _ in _ntp_server(monkeypatch, answer):
        r = ntp_check("127.0.0.1")
    assert r.ok, r.error
    assert abs(r.offset.to("s") - 2.0) < 0.1  # the stand-in is 2 s ahead of BOGO_NOW
    assert Duration(0, "s") <= r.delay < Duration(100, "ms")
    assert r.stratum == 2
    req = getattr(answer, "seen")[0]
    assert len(req) == 48 and req[0] == 0x23
    assert "offset" in repr(r)
    [e] = device._RECORD
    assert e.command == "ntp_check 127.0.0.1" and e.ok


def test_ntp_negative_offset(monkeypatch: pytest.MonkeyPatch) -> None:
    for _ in _ntp_server(monkeypatch, _ntp(ahead=-3.0)):
        r = ntp_check(IP("127.0.0.1"))
    assert abs(r.offset.to("s") + 3.0) < 0.1


def test_ntp_kiss_of_death(monkeypatch: pytest.MonkeyPatch) -> None:
    for _ in _ntp_server(monkeypatch, _ntp(stratum=0, refid=b"RATE")):
        r = ntp_check("127.0.0.1")
    assert not r.ok and "RATE" in r.error
    assert (r.offset, r.delay, r.stratum) == (Duration(0, "s"), Duration(0, "s"), 0)


def test_ntp_unsynchronised(monkeypatch: pytest.MonkeyPatch) -> None:
    for _ in _ntp_server(monkeypatch, _ntp(leap=3)):
        r = ntp_check("127.0.0.1")
    assert not r.ok and "not synchronised" in r.error


def test_ntp_answer_to_another_question(monkeypatch: pytest.MonkeyPatch) -> None:
    for _ in _ntp_server(monkeypatch, _ntp(echo=False)):
        r = ntp_check("127.0.0.1")
    assert not r.ok and "not an NTP answer" in r.error


def test_ntp_nonsense(monkeypatch: pytest.MonkeyPatch) -> None:
    for _ in _ntp_server(monkeypatch, lambda data: b"hello"):
        r = ntp_check("127.0.0.1")
    assert not r.ok


def test_ntp_no_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checks, "_NTP_PORT", _closed_port(socket.SOCK_DGRAM))
    r = ntp_check("127.0.0.1", timeout=SHORT)
    assert not r.ok and r.error
    assert device._RECORD[-1].ok is False


# --- SIP ---------------------------------------------------------------------------------------

def _well_formed(req: str, port: int, transport: str) -> None:
    head, _, body = req.partition("\r\n\r\n")
    lines = head.split("\r\n")
    assert lines[0] == f"OPTIONS sip:127.0.0.1:{port} SIP/2.0"
    h = {k.strip().lower(): v.strip() for k, _, v in (x.partition(":") for x in lines[1:])}
    assert re.match(rf"SIP/2\.0/{transport.upper()} 127\.0\.0\.1:\d+;branch=z9hG4bK\w+", h["via"])
    assert h["max-forwards"] == "70"
    assert re.search(r";tag=\w+", h["from"])
    assert h["to"].startswith("<sip:127.0.0.1")
    assert h["call-id"] and h["cseq"] == "1 OPTIONS" and h["contact"].startswith("<sip:")
    assert h["content-length"] == "0" and body == ""


def _sip_reply(req: str, status: str = "200 OK", extra: str = "Server: ExamplePBX 1.0\r\n") -> bytes:
    keep = "".join(f"{x}\r\n" for x in req.split("\r\n") if x.split(":")[0] in ("Via", "From", "To", "Call-ID", "CSeq"))
    return f"SIP/2.0 {status}\r\n{keep}{extra}Content-Length: 0\r\n\r\n".encode()


def test_sip_udp() -> None:
    port_box: list[int] = []

    def answer(data: bytes) -> bytes:
        req = data.decode()
        _well_formed(req, port_box[0], "udp")
        return _sip_reply(req)

    for port in _udp_server(answer):
        port_box.append(port)
        r = sip_check("127.0.0.1", port)
    assert r.ok, r.error
    assert (r.status, r.reason, r.server) == (200, "OK", "ExamplePBX 1.0")
    assert "SipCheck(ok, 200 OK, ExamplePBX 1.0" in repr(r)
    [e] = device._RECORD
    assert e.command == f"sip_check 127.0.0.1:{port_box[0]}/udp" and e.ok


def test_sip_tcp_and_user_agent() -> None:
    port_box: list[int] = []

    def serve(conn: socket.socket) -> None:
        data = b""
        while b"\r\n\r\n" not in data:
            data += conn.recv(4096)
        req = data.decode()
        _well_formed(req, port_box[0], "tcp")
        conn.sendall(_sip_reply(req, extra="User-Agent: ExamplePhone 2\r\n"))

    for port in _tcp_server(serve):
        port_box.append(port)
        r = sip_check("127.0.0.1", port, transport="TCP")
    assert r.ok, r.error
    assert (r.status, r.server) == (200, "ExamplePhone 2")


def test_sip_any_status_is_ok() -> None:
    for port in _udp_server(lambda data: _sip_reply(data.decode(), "404 Not Found", "")):
        r = sip_check("127.0.0.1", port)
    assert r.ok and (r.status, r.reason, r.server) == (404, "Not Found", "")


def test_sip_device_host_names_the_record() -> None:
    for port in _udp_server(lambda data: _sip_reply(data.decode())):
        r = sip_check(Device(name="pbx1", ip=IP("127.0.0.1")), port)
    assert r.ok and device._RECORD[0].device == "pbx1"


def test_sip_nonsense_answer() -> None:
    for port in _udp_server(lambda data: b"HTTP/1.1 400 Bad Request\r\n\r\n"):
        r = sip_check("127.0.0.1", port)
    assert not r.ok and "not a SIP answer" in r.error and r.status == 0


def test_sip_no_answer() -> None:
    for port in _udp_server(lambda data: None):
        r = sip_check("127.0.0.1", port, timeout=SHORT)
    assert not r.ok and "no answer" in r.error


@pytest.mark.parametrize("kw", [{"transport": "tls"}, {"port": 0}, {"port": 70000}])
def test_sip_faults_of_the_program(kw: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        sip_check("192.0.2.5", **kw)  # type: ignore[arg-type]


# --- replay and saving -----------------------------------------------------------------------

def test_save_then_replay(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(checks, "_sip_ask", lambda *a: "SIP/2.0 200 OK\r\nServer: ExamplePBX\r\n\r\n")
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    live = sip_check("192.0.2.5")
    [saved] = list((tmp_path / "checks").glob("sip_*.json"))
    assert json.loads(saved.read_text(encoding="utf-8"))["fields"]["server"] == "ExamplePBX"

    def no_network(*a: object) -> str:
        raise AssertionError("a replay connected")

    monkeypatch.setattr(checks, "_sip_ask", no_network)
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    again = sip_check("192.0.2.5")
    assert (again.ok, again.status, again.server) == (live.ok, 200, "ExamplePBX")
    assert again.time == live.time
    assert len(device._RECORD) == 2


def test_failure_is_saved_and_replayed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def down(*a: object) -> bytes:
        raise ConnectionRefusedError()

    monkeypatch.setattr(checks, "_ntp_ask", down)
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    live = ntp_check("192.0.2.123")
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    again = ntp_check("192.0.2.123")
    assert not again.ok and again.error == live.error == "nothing answers on that port (connection refused)"


def test_cert_replay_counts_days_from_now(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "checks").mkdir()
    fields = {"expires": "2026-11-27T02:00:00+00:00", "subject": "CN=example.com", "issuer": "CN=Example CA",
              "names": ["example.com"], "trusted": True, "self_signed": False}
    f = tmp_path / "checks" / f"cert_{checks._slug('example.com:443')}.json"
    f.write_text(json.dumps({"fields": fields, "error": "", "seconds": 0.05}), encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    r = cert_check("example.com")
    assert r.ok and r.days_left == 10 and r.trusted and r.issuer == "CN=Example CA"


def test_replay_missing_file_names_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with pytest.raises(RuntimeError, match=r"file needed is .*checks.*dns_example_com_a"):
        dns_check("example.com")
    assert device._RECORD[-1].ok is False


def test_replay_damaged_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "checks").mkdir()
    (tmp_path / "checks" / f"ntp_{checks._slug('192.0.2.123')}.json").write_text("{", encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with pytest.raises(RuntimeError, match="damaged"):
        ntp_check("192.0.2.123")
