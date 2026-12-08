"""RESTCONF reads (DESIGN.md 26.4). Nothing here may reach the network: replay files or a fake _fetch."""
from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from bogolang import device, restconf as rc, web
from bogolang.device import Device
from bogolang.net import IP
from bogolang.secret import Secret

PASSWORD = "Ex4mple-pass!word"
BASIC = base64.b64encode(f"netops:{PASSWORD}".encode()).decode()
R1 = Device(name="R1", ip=IP("192.0.2.11"), platform="iosxe")
R6 = Device(name="R6", ip=IP("2001:db8::11"), platform="iosxe")
URL = "https://192.0.2.11/restconf/data/ietf-interfaces:interfaces"
INTERFACES = {"ietf-interfaces:interfaces": {"interface": [
    {"name": "GigabitEthernet1", "description": "to-core", "type": "iana-if-type:ethernetCsmacd", "enabled": True,
     "ietf-ip:ipv4": {"address": [{"ip": "192.0.2.11", "netmask": "255.255.255.0"}]}},
    {"name": "Loopback0", "type": "iana-if-type:softwareLoopback", "enabled": True,
     "ietf-ip:ipv4": {"address": [{"ip": "198.51.100.1", "netmask": "255.255.255.255"}]}},
]}}


@pytest.fixture(autouse=True)
def guard(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    def no_network(*a: object, **k: object) -> object:
        pytest.fail("web._fetch was reached: a test tried to contact a real host")
    monkeypatch.setattr(web, "_fetch", no_network)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    logins: list[str] = []

    def login(d: Device) -> tuple[str, Secret, Secret | None]:
        logins.append(d.name)
        return "netops", Secret(PASSWORD), Secret("enable-not-used")
    monkeypatch.setattr(device, "_login", login)
    device._RECORD.clear()
    return logins


def save(folder: Path, url: str, body: object, status: int = 200) -> None:
    f = folder / "web" / f"{web._slug(url)}.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"status": status, "text": json.dumps(body), "headers": {}}), encoding="utf-8")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, str], bool]]:
    """web._fetch replaced: answers 200 with INTERFACES and keeps what was asked."""
    asked: list[tuple[str, dict[str, str], bool]] = []

    def fetch(url: str, headers: dict[str, str], verify: bool, seconds: float) -> tuple[int, str, dict[str, str]]:
        asked.append((url, headers, verify))
        return 200, json.dumps(INTERFACES), {"Content-Type": "application/yang-data+json"}
    monkeypatch.setattr(web, "_fetch", fetch)
    return asked


def answer(monkeypatch: pytest.MonkeyPatch, status: int, text: str = "") -> None:
    monkeypatch.setattr(web, "_fetch", lambda *a: (status, text, {}))


def leaks(text: str) -> bool:
    return PASSWORD in text or BASIC in text


# --- replay ----------------------------------------------------------------------------------------

def test_replay_rows_with_colon_and_dash_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                             guard: list[str]) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    save(tmp_path, URL, INTERFACES)
    reply = rc.restconf(R1).get("/ietf-interfaces:interfaces")
    rows = reply.rows("ietf-interfaces:interfaces.interface")
    assert [r["name"] for r in rows] == ["GigabitEthernet1", "Loopback0"]
    assert rows[0]["enabled"] == "true" and rows[0]["type"] == "iana-if-type:ethernetCsmacd"
    assert reply.value("ietf-interfaces:interfaces.interface.1.ietf-ip:ipv4.address.0.ip") == "198.51.100.1"
    assert guard == []  # no login read in a replay


def test_replay_one_leaf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, guard: list[str]) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    url = "https://192.0.2.11/restconf/data/Cisco-IOS-XE-native:native/hostname"
    save(tmp_path, url, {"Cisco-IOS-XE-native:hostname": "edge-rtr-01"})
    assert rc.restconf(R1).get("Cisco-IOS-XE-native:native/hostname").value("Cisco-IOS-XE-native:hostname") \
        == "edge-rtr-01"
    assert guard == []


def test_replay_missing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    with pytest.raises(RuntimeError, match="Replay mode has no saved answer"):
        rc.restconf(R1).get("ietf-interfaces:interfaces")


# --- what is sent ----------------------------------------------------------------------------------

def test_address_headers_and_basic(fake: list[tuple[str, dict[str, str], bool]]) -> None:
    rc.restconf(R1).get("ietf-interfaces:interfaces")
    url, headers, verify = fake[0]
    assert url == URL and verify is True
    assert headers["Accept"] == "application/yang-data+json"
    assert headers["Authorization"] == f"Basic {BASIC}"
    assert base64.b64decode(BASIC).decode() == f"netops:{PASSWORD}"


def test_ipv6_in_brackets(fake: list[tuple[str, dict[str, str], bool]]) -> None:
    rc.restconf(R6, verify=False).get("ietf-interfaces:interfaces")
    assert fake[0][0] == "https://[2001:db8::11]/restconf/data/ietf-interfaces:interfaces"
    assert fake[0][2] is False


def test_login_read_once_and_late(fake: list[tuple[str, dict[str, str], bool]], guard: list[str]) -> None:
    s = rc.restconf(R1)
    assert guard == [] and fake == []  # nothing read, nothing sent when the session is made
    s.get("ietf-interfaces:interfaces")
    s.get("Cisco-IOS-XE-native:native/hostname")
    s.get("ietf-interfaces:interfaces-state")
    assert guard == ["R1"] and len(fake) == 3


def test_run_record_names_device(fake: list[tuple[str, dict[str, str], bool]]) -> None:
    rc.restconf(R1).get("ietf-interfaces:interfaces")
    e = device._RECORD[-1]
    assert (e.device, e.command, e.ok) == ("R1", f"GET {URL}", True)


# --- errors ----------------------------------------------------------------------------------------

def test_401(monkeypatch: pytest.MonkeyPatch) -> None:
    answer(monkeypatch, 401)
    with pytest.raises(RuntimeError, match="status 401: the device refused the login") as e:
        rc.restconf(R1).get("ietf-interfaces:interfaces")
    assert not leaks(str(e.value))
    assert device._RECORD[-1].error == "status 401"


def test_404(monkeypatch: pytest.MonkeyPatch) -> None:
    answer(monkeypatch, 404)
    with pytest.raises(RuntimeError, match=r"nothing at this path, or RESTCONF is not turned on \(on IOS-XE: "
                                           r"`restconf` and `ip http secure-server`\)"):
        rc.restconf(R1).get("ietf-interfaces:interfaces")


def test_400_gives_the_device_words(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {"ietf-restconf:errors": {"error": [{"error-type": "application", "error-tag": "invalid-value",
                                                "error-message": "uri keypath not found"}]}}
    answer(monkeypatch, 400, json.dumps(body))
    with pytest.raises(RuntimeError, match="status 400: uri keypath not found"):
        rc.restconf(R1).get("ietf-interfaces:nothing")


def test_connection_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(*a: object) -> object:
        raise ConnectionRefusedError(f"[WinError 10061] refused, sent {BASIC} {PASSWORD}")
    monkeypatch.setattr(web, "_fetch", refused)
    with pytest.raises(RuntimeError, match="R1 does not answer on HTTPS port 443: RESTCONF may be off") as e:
        rc.restconf(R1).get("ietf-interfaces:interfaces")
    assert not leaks(str(e.value)) and not leaks(device._RECORD[-1].error)
    assert not device._RECORD[-1].ok


def test_certificate_not_trusted(monkeypatch: pytest.MonkeyPatch) -> None:
    def bad_cert(*a: object) -> object:
        raise OSError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate")
    monkeypatch.setattr(web, "_fetch", bad_cert)
    with pytest.raises(RuntimeError, match=r"verify=False"):
        rc.restconf(R1).get("ietf-interfaces:interfaces")


# --- no secret anywhere ----------------------------------------------------------------------------

def test_no_secret_in_repr_record_or_saved_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    # a server that repeats the login in its answer
    answer(monkeypatch, 200, json.dumps({"echo": f"{PASSWORD} Basic {BASIC}"}))
    s = rc.restconf(R1)
    reply = s.get("ietf-interfaces:interfaces")
    saved = (tmp_path / "web" / f"{web._slug(URL)}.json").read_text(encoding="utf-8")
    assert not leaks(saved) and not leaks(repr(s)) and not leaks(repr(reply))
    assert not any(leaks(f"{e.command} {e.error}") for e in device._RECORD)
    assert "R1" in repr(s) and "192.0.2.11" in repr(s)


# --- rules -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["", "/", "https://evil.example/x", "a/../b", "ietf interfaces",
                                  "a\nb", "a?depth=1", "a#b"])
def test_path_rules(path: str, fake: list[tuple[str, dict[str, str], bool]], guard: list[str]) -> None:
    with pytest.raises(ValueError, match="is not a RESTCONF path"):
        rc.restconf(R1).get(path)
    assert fake == [] and guard == []


def test_platform_rule(guard: list[str]) -> None:
    rc.restconf(Device(name="N1", ip=IP("192.0.2.12"), platform="nxos"))
    for p in ("ios", "asa", "aireos"):
        with pytest.raises(ValueError, match=f"for the platforms iosxe and nxos. R9 has platform '{p}'"):
            rc.restconf(Device(name="R9", ip=IP("192.0.2.9"), platform=p))
    assert guard == []


def test_only_reading() -> None:
    s = rc.restconf(R1)
    assert not any(hasattr(s, m) for m in ("put", "post", "patch", "delete"))
    assert rc.__all__ == ["RestSession", "restconf"]
