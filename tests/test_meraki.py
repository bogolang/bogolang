"""Meraki Dashboard reads (DESIGN.md 26.3). Nothing here may reach the network: replay files or a fake _fetch."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from bogolang import device, meraki as m, web

BASE = "https://api.meraki.com/api/v1"
KEY = "0123456789abcdef-example-key"
ORGS = [{"id": "111", "name": "Example Corp", "url": "https://n1.meraki.com/o/x"},
        {"id": "222", "name": "Lab Org", "url": "https://n1.meraki.com/o/y"}]


@pytest.fixture(autouse=True)
def guard(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    def no_network(*a: object, **k: object) -> object:
        pytest.fail("web._fetch was reached: a test tried to contact a real host")
    monkeypatch.setattr(web, "_fetch", no_network)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    slept: list[float] = []
    monkeypatch.setattr(m.time, "sleep", slept.append)
    device._RECORD.clear()
    return slept


def save(folder: Path, url: str, body: object, status: int = 200, headers: dict[str, str] | None = None) -> None:
    f = folder / "web" / f"{web._slug(url)}.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"status": status, "text": json.dumps(body), "headers": headers or {}}), encoding="utf-8")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))

    def no_key(name: str) -> str:
        raise AssertionError("the stored key was read in a replay")
    monkeypatch.setattr(web, "stored_token", no_key)
    return tmp_path


def orgs(folder: Path, body: object = ORGS) -> None:
    save(folder, f"{BASE}/organizations?perPage=1000", body)


# --- the organisation ----------------------------------------------------------------------------

def test_org_by_name_ignoring_capitals(replay: Path) -> None:
    orgs(replay)
    s = m.meraki("lab ORG")
    assert (s.org_id, s.org_name) == ("222", "Lab Org")
    assert "Lab Org" in repr(s)


def test_org_by_number(replay: Path) -> None:
    orgs(replay)
    assert m.meraki("111").org_name == "Example Corp"


def test_org_alone(replay: Path) -> None:
    orgs(replay, ORGS[:1])
    assert m.meraki().org_id == "111"


def test_org_ambiguous(replay: Path) -> None:
    orgs(replay)
    with pytest.raises(ValueError, match="sees 2 organisations: Example Corp .111., Lab Org .222."):
        m.meraki().org_id


def test_org_not_found(replay: Path) -> None:
    orgs(replay)
    with pytest.raises(ValueError, match="'Nowhere' is not among .*Example Corp.*Lab Org"):
        m.meraki("Nowhere").networks()


def test_org_looked_up_once(replay: Path) -> None:
    orgs(replay)
    save(replay, f"{BASE}/organizations/111/networks?perPage=1000", [])
    save(replay, f"{BASE}/organizations/111/devices?perPage=1000", [])
    s = m.meraki("111")
    s.networks()
    s.devices()
    assert [e.command for e in device.record()].count(f"GET {BASE}/organizations?perPage=1000") == 1


# --- the lists -----------------------------------------------------------------------------------

def test_lists(replay: Path) -> None:
    orgs(replay)
    save(replay, f"{BASE}/organizations/111/networks?perPage=1000",
         [{"id": "N_1", "name": "Branch A", "productTypes": ["appliance", "switch"], "timeZone": "Africa/Lagos"}])
    save(replay, f"{BASE}/organizations/111/devices?perPage=1000",
         [{"serial": "Q2AA-AAAA-0001", "model": "MX85", "name": "edge-1", "networkId": "N_1", "lanIp": None},
          {"serial": "Q2BB-BBBB-0002", "model": "MS120-8", "name": "sw-1", "networkId": "N_1", "lanIp": "192.0.2.5"}])
    s = m.meraki("Example Corp")
    assert [o.name for o in s.organizations()] == ["Example Corp", "Lab Org"]
    nets = s.networks()
    assert nets[0].name == "Branch A" and nets[0]["productTypes"] == '["appliance","switch"]'
    devs = s.devices()
    assert [d.model for d in devs] == ["MX85", "MS120-8"]
    assert devs[0]["lanIp"] == "" and devs[1].lanip == "192.0.2.5"  # Row keeps names in lower case


def test_paging_three_pages(replay: Path) -> None:
    orgs(replay)
    p2 = f"{BASE}/organizations/111/devices?perPage=1000&startingAfter=Q2AA-0002"
    p3 = f"{BASE}/organizations/111/devices?perPage=1000&startingAfter=Q2AA-0004"
    save(replay, f"{BASE}/organizations/111/devices?perPage=1000",
         [{"serial": "Q2AA-0001"}, {"serial": "Q2AA-0002"}],
         headers={"Link": f"<{BASE}/organizations/111/devices?perPage=1000>; rel=first, <{p2}>; rel=next"})
    save(replay, p2, [{"serial": "Q2AA-0003"}, {"serial": "Q2AA-0004"}], headers={"Link": f'<{p3}>; rel="next"'})
    save(replay, p3, [{"serial": "Q2AA-0005"}], headers={"Link": f"<{BASE}/organizations/111/devices>; rel=first"})
    serials = [d.serial for d in m.meraki("111").devices()]
    assert serials == [f"Q2AA-000{i}" for i in range(1, 6)]
    assert [e.command for e in device.record()][-2:] == [f"GET {p2}", f"GET {p3}"]


def test_link_to_another_host_refused(replay: Path) -> None:
    orgs(replay)
    save(replay, f"{BASE}/organizations/111/devices?perPage=1000", [{"serial": "Q2AA-0001"}],
         headers={"Link": "<https://evil.example.com/api/v1/devices?startingAfter=x>; rel=next"})
    with pytest.raises(RuntimeError, match="another host .evil.example.com.*Not followed"):
        m.meraki("111").devices()


def test_too_many_pages(replay: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(m, "_MAX_PAGES", 3)
    url = f"{BASE}/organizations?perPage=1000"
    save(replay, url, ORGS, headers={"Link": f"<{url}>; rel=next"})  # a page that points to itself
    with pytest.raises(RuntimeError, match="more pages after 3"):
        m.meraki("111").organizations()


def test_uplinks_one_row_per_uplink(replay: Path) -> None:
    orgs(replay)
    save(replay, f"{BASE}/organizations/111/appliance/uplink/statuses?perPage=1000", [
        {"networkId": "N_1", "serial": "Q2AA-AAAA-0001", "model": "MX85", "lastReportedAt": "2026-11-17T08:00:00Z",
         "highAvailability": {"enabled": False, "role": "primary"},
         "uplinks": [
             {"interface": "wan1", "status": "active", "ip": "192.0.2.10", "gateway": "192.0.2.1",
              "publicIp": "198.51.100.10", "primaryDns": "192.0.2.53", "secondaryDns": None, "ipAssignedBy": "static"},
             {"interface": "wan2", "status": "failed", "ip": "203.0.113.10", "gateway": "203.0.113.1",
              "publicIp": "203.0.113.10", "primaryDns": "203.0.113.53", "secondaryDns": "203.0.113.54",
              "ipAssignedBy": "dhcp"}]},
        {"networkId": "N_2", "serial": "Q2BB-BBBB-0002", "model": "MX67", "lastReportedAt": "2026-11-17T08:01:00Z",
         "uplinks": [{"interface": "wan1", "status": "ready", "ip": "192.0.2.20", "gateway": "192.0.2.1",
                      "publicIp": "198.51.100.20", "primaryDns": "192.0.2.53", "secondaryDns": "",
                      "ipAssignedBy": "dhcp"}]},
    ])
    rows = m.meraki("111").uplinks()
    assert [(r.serial, r.interface, r.status) for r in rows] == [
        ("Q2AA-AAAA-0001", "wan1", "active"), ("Q2AA-AAAA-0001", "wan2", "failed"),
        ("Q2BB-BBBB-0002", "wan1", "ready")]
    assert rows[0].columns == ["networkid", "serial", "model", "lastreportedat", "interface", "status", "ip",
                               "gateway", "publicip", "primarydns", "secondarydns", "ipassignedby"]
    assert rows[0]["secondaryDns"] == "" and rows[1].publicip == "203.0.113.10" and rows[2].model == "MX67"


# --- get -----------------------------------------------------------------------------------------

def test_get_with_parameters(replay: Path) -> None:
    save(replay, f"{BASE}/networks/N_1/clients?perPage=10&timespan=3600",
         [{"mac": "00:00:5e:00:53:01", "ip": "192.0.2.30"}])
    r = m.meraki("111").get("/networks/N_1/clients", timespan="3600", perPage="10")
    assert r.status == 200 and r.rows()[0].ip == "192.0.2.30"
    assert device.record()[-1].command == f"GET {BASE}/networks/N_1/clients?perPage=10&timespan=3600"


@pytest.mark.parametrize("path", ["networks/N_1", "https://evil.example.com/x", "/x?u=https://evil.example.com"])
def test_get_refuses_a_bad_path(replay: Path, path: str) -> None:
    with pytest.raises(ValueError, match="not a Dashboard API path"):
        m.meraki("111").get(path)


def test_only_reading() -> None:
    assert not any(hasattr(m.MerakiSession, n) for n in ("post", "put", "delete", "patch"))


def test_run_record(replay: Path) -> None:
    orgs(replay)
    save(replay, f"{BASE}/organizations/111/networks?perPage=1000", [])
    m.meraki("111").networks()
    rec = device.record()
    assert [(e.device, e.command, e.ok) for e in rec] == [
        ("meraki", f"GET {BASE}/organizations?perPage=1000", True),
        ("meraki", f"GET {BASE}/organizations/111/networks?perPage=1000", True)]


# --- with a fake _fetch, no replay ---------------------------------------------------------------

Answer = tuple[int, str, dict[str, str]]


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> tuple[list[tuple[str, dict[str, str]]], list[Answer]]:
    """(calls seen, answers to give in order)."""
    monkeypatch.setattr(web, "stored_token", lambda name: KEY if name == "meraki" else pytest.fail(name))
    calls: list[tuple[str, dict[str, str]]] = []
    answers: list[Answer] = []

    def fetch(url: str, headers: dict[str, str], verify: bool, seconds: float) -> Answer:
        assert verify
        calls.append((url, headers))
        return answers.pop(0)
    monkeypatch.setattr(web, "_fetch", fetch)
    return calls, answers


def test_key_sent_in_header_and_hidden(fake: tuple[list[tuple[str, dict[str, str]]], list[Answer]]) -> None:
    calls, answers = fake
    answers.append((200, json.dumps(ORGS), {}))
    s = m.meraki("Lab Org")
    assert KEY not in repr(s)
    assert s.org_id == "222"
    assert calls[0][1]["Authorization"] == f"Bearer {KEY}"
    assert calls[0][0] == f"{BASE}/organizations?perPage=1000"
    assert KEY not in repr(s) and all(KEY not in e.command + e.error for e in device.record())


def test_key_not_in_saved_replay(fake: tuple[list[tuple[str, dict[str, str]]], list[Answer]], tmp_path: Path,
                                 monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    fake[1].append((200, json.dumps(ORGS), {"Link": f"<{BASE}/organizations>; rel=first"}))
    m.meraki().organizations()
    saved = list((tmp_path / "web").iterdir())
    assert len(saved) == 1 and KEY not in saved[0].read_text(encoding="utf-8")


def test_429_then_success(fake: tuple[list[tuple[str, dict[str, str]]], list[Answer]], guard: list[float]) -> None:
    calls, answers = fake
    answers += [(429, "", {"Retry-After": "7"}), (429, "", {}), (429, "", {"Retry-After": "600"}),
                (200, json.dumps(ORGS), {})]
    assert len(m.meraki().organizations()) == 2
    assert guard == [7.0, 1.0, 60.0] and len(calls) == 4


def test_429_six_times(fake: tuple[list[tuple[str, dict[str, str]]], list[Answer]], guard: list[float]) -> None:
    calls, answers = fake
    answers += [(429, "", {"Retry-After": "2"})] * 6
    with pytest.raises(RuntimeError, match="answered with status 429 after 6 tries. Too many requests"):
        m.meraki().organizations()
    assert len(calls) == 6 and guard == [2.0] * 5


def test_401_does_not_show_the_key(fake: tuple[list[tuple[str, dict[str, str]]], list[Answer]]) -> None:
    fake[1].append((401, json.dumps({"errors": ["Invalid API key"]}), {}))
    with pytest.raises(RuntimeError, match="status 401. The token is missing or not accepted") as e:
        m.meraki("Lab Org").networks()
    assert KEY not in str(e.value)
    assert all(KEY not in e.command + e.error for e in device.record())


def test_no_key_read_in_a_replay(replay: Path) -> None:
    orgs(replay)
    s = m.meraki("111")  # the replay fixture makes stored_token fail
    assert s.organizations()[0].id == "111"
    assert "Authorization" not in repr(s)
