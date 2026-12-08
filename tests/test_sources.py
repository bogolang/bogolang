"""Inventory sources (DESIGN.md 26.7): .xlsx, .yaml, .yml and a web API. No test contacts a host."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import openpyxl
import pytest

from bogolang import device, web
from bogolang.device import Device, inventory
from bogolang.sources import inventory_api

URL = "https://inventory.example.com/api/v1/devices"
TOKEN = "tok-SECRET-123"

FIVE = [
    {"name": "R1", "ip": "10.20.30.1", "platform": "iosxe", "site": "LAB", "role": "router", "rack": "20"},
    {"name": "R2", "ip": "10.20.30.2", "platform": "ios", "site": "LAB", "role": "router", "rack": "21"},
    {"name": "FW1", "ip": "10.20.30.3", "platform": "asa", "site": "EDGE", "role": "firewall", "rack": "A1"},
    {"name": "WLC1", "ip": "10.20.30.4", "platform": "aireos", "site": "LAB", "role": "wlc", "rack": "B2"},
    {"name": "SW1", "ip": "10.20.30.5", "platform": "nxos", "site": "DC", "role": "switch", "rack": "C3"},
]


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any test that reaches the network or the token store fails loudly (pytest.fail escapes `except Exception`)."""
    def fetch(*a: object, **k: object) -> None:
        pytest.fail("web._fetch was reached: a test tried to contact a host")

    def keyring() -> None:
        pytest.fail("the token store was read")

    monkeypatch.setattr(web, "_fetch", fetch)
    monkeypatch.setattr(web, "_keyring", keyring)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)


def facts(devices: list[Device]) -> list[tuple[object, ...]]:
    return [(d.name, str(d.ip), d.platform, d.site, d.role, d.extra) for d in devices]


def xlsx(path: Path, rows: list[list[object]], second: list[list[object]] | None = None) -> str:
    book = openpyxl.Workbook()
    for r in rows:
        book.active.append(r)
    if second is not None:
        sheet = book.create_sheet("other")
        for r in second:
            sheet.append(r)
    book.save(path)
    return str(path)


def answer(folder: Path, url: str, data: object, status: int = 200) -> None:
    (folder / "web").mkdir(parents=True, exist_ok=True)
    (folder / "web" / f"{web._slug(url)}.json").write_text(
        json.dumps({"status": status, "text": json.dumps(data)}), encoding="utf-8")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "replay"
    folder.mkdir()
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    return folder


def api(replay: Path, data: object, **k: object) -> list[Device]:
    answer(replay, URL, data)
    return inventory_api(URL, **k)  # type: ignore[arg-type]


# --- the same five devices from every source ---------------------------------------------------

def test_same_devices_from_every_source(tmp_path: Path, replay: Path) -> None:
    cols = list(FIVE[0])
    csv_file = tmp_path / "d.csv"
    csv_file.write_text(",".join(cols) + "\n" + "".join(",".join(d.values()) + "\n" for d in FIVE), encoding="utf-8")
    sheet = xlsx(tmp_path / "d.xlsx", [cols] + [[int(v) if v.isdigit() else v for v in d.values()] for d in FIVE])
    yaml_file = tmp_path / "d.yaml"
    yaml_file.write_text("".join(f"- name: {d['name']}\n" + "".join(f"  {k}: {v}\n" for k, v in d.items() if k != "name")
                                 for d in FIVE), encoding="utf-8")
    expected = facts(inventory(str(csv_file)))
    assert expected[0] == ("R1", "10.20.30.1", "iosxe", "LAB", "router", {"rack": "20"})
    assert facts(inventory(sheet)) == expected
    assert facts(inventory(str(yaml_file))) == expected
    assert facts(api(replay, [{**d, "rack": int(d["rack"]) if d["rack"].isdigit() else d["rack"]} for d in FIVE])) \
        == expected


def test_unknown_ending(tmp_path: Path) -> None:
    for name in ("d.txt", "d"):
        with pytest.raises(ValueError, match=r"\.csv, \.xlsx, \.yaml or \.yml") as e:
            inventory(str(tmp_path / name))
        assert str(tmp_path / name) in str(e.value)


def test_ending_is_read_in_any_case(tmp_path: Path) -> None:
    f = tmp_path / "D.YML"
    f.write_text("- {name: R1, ip: 10.20.30.1}\n", encoding="utf-8")
    assert [d.name for d in inventory(str(f))] == ["R1"]


# --- .xlsx ---------------------------------------------------------------------------------------

def test_xlsx_reads_first_sheet(tmp_path: Path) -> None:
    f = xlsx(tmp_path / "d.xlsx", [
        [" Name ", " IP ", "PLATFORM", "Site", "rack", "speed", "note"],
        ["R1", "10.20.30.1", "IOSXE", "LAB", 20, 20.0, None],
        [None, None, None, None, None, None, None],
        ["R2", "10.20.30.2", None, None, 2.5, True, "spare"],
    ], second=[["name", "ip"], ["X9", "10.20.30.9"]])
    r1, r2 = inventory(f)
    assert (r1.name, r1.platform, r1.site) == ("R1", "iosxe", "LAB")
    assert r1.extra == {"rack": "20", "speed": "20", "note": ""}
    assert (r2.platform, r2.site, r2.extra) == ("ios", "", {"rack": "2.5", "speed": "true", "note": "spare"})


@pytest.mark.parametrize("rows, words", [
    ([], ["empty"]),
    ([["name", "ip"]], ["no devices"]),
    ([["name", "address"], ["R1", "10.20.30.1"]], ["row 1", "column ip", "address"]),
    ([["name", "ip"], ["R1", "10.20.30.300"]], ["row 2", "column ip", "10.20.30.300"]),
    ([["name", "ip"], ["R1", "10.20.30.1"], [None, None], ["R1", "10.20.30.2"]], ["row 4", "column name", "row 2"]),
    ([["name", "ip"], [None, "10.20.30.1"]], ["row 2", "column name", "empty"]),
])
def test_xlsx_errors(tmp_path: Path, rows: list[list[object]], words: list[str]) -> None:
    f = xlsx(tmp_path / "bad.xlsx", rows)
    with pytest.raises(ValueError) as e:
        inventory(f)
    for w in [f, *words]:
        assert w in str(e.value)


def test_xlsx_without_openpyxl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = xlsx(tmp_path / "d.xlsx", [["name", "ip"], ["R1", "10.20.30.1"]])
    monkeypatch.setitem(sys.modules, "openpyxl", None)
    with pytest.raises(RuntimeError, match="package openpyxl is not installed"):
        inventory(f)


# --- .yaml ---------------------------------------------------------------------------------------

def test_yaml_two_forms(tmp_path: Path) -> None:
    a, b = tmp_path / "a.yaml", tmp_path / "b.yml"
    a.write_text("- name: R1\n  IP: 10.20.30.1\n  Platform: ASA\n  rack: 20\n  speed: 20.0\n  spare: yes\n"
                 "  note:\n- name: R2\n  ip: 10.20.30.2\n", encoding="utf-8")
    b.write_text("site_list: ignored\ndevices:\n  - name: R1\n    ip: 10.20.30.1\n", encoding="utf-8")
    r1, r2 = inventory(str(a))
    assert (r1.platform, r1.extra) == ("asa", {"rack": "20", "speed": "20", "spare": "true", "note": ""})
    assert (r2.platform, r2.extra) == ("ios", {})
    assert [d.name for d in inventory(str(b))] == ["R1"]


@pytest.mark.parametrize("text, words", [
    ("", ["the file is empty", "two forms", "devices:"]),
    ("just text\n", ["neither a list nor a mapping", "two forms"]),
    ("hosts:\n  - name: R1\n", ["without 'devices'", "two forms"]),
    ("devices: R1\n", ["'devices' is not a list", "two forms"]),
    ("- name: R1\n  ip: 10.20.30.1\n- R2\n", ["device 2 is not a mapping", "two forms"]),
    ("[]\n", ["no devices"]),
    ("- name: R1\n  ip: [10.20.30.1]\n", ["device 1 (R1)", "field ip", "list or a mapping"]),
    ("- ip: 10.20.30.1\n  tags: {a: b}\n", ["device 1", "field tags"]),
    ("- ip: 10.20.30.1\n", ["device 1", "field name", "empty"]),
    ("- name: R1\n  ip: 10.20.30.300\n", ["device 1 (R1)", "field ip", "10.20.30.300"]),
    ("- name: R1\n", ["device 1 (R1)", "field ip"]),
    ("- {name: R1, ip: 10.20.30.1}\n- {name: R1, ip: 10.20.30.2}\n", ["device 2", "field name", "device 1"]),
    ("- name: [\n", ["not readable YAML"]),
])
def test_yaml_errors(tmp_path: Path, text: str, words: list[str]) -> None:
    f = tmp_path / "bad.yaml"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError) as e:
        inventory(str(f))
    for w in [str(f), *words]:
        assert w in str(e.value)
    assert chr(0x2014) not in str(e.value)


def test_yaml_never_uses_unsafe_load(tmp_path: Path) -> None:
    f = tmp_path / "evil.yaml"
    f.write_text("- name: !!python/object/apply:os.getcwd []\n  ip: 10.20.30.1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not readable YAML"):
        inventory(str(f))


def test_yaml_without_pyyaml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = tmp_path / "d.yaml"
    f.write_text("- {name: R1, ip: 10.20.30.1}\n", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "yaml", None)
    with pytest.raises(RuntimeError, match="package pyyaml is not installed"):
        inventory(str(f))


# --- the API -------------------------------------------------------------------------------------

def test_api_plain_list_and_defaults(replay: Path) -> None:
    r1, r2, r3 = api(replay, [
        {"Hostname": "R1", "IP_Address": "10.20.30.1", "Serial": "X1", "Tags": ["a", "b"], "Up": True,
         "Ports": 48, "Meta": {"k": "v é"}, "Note": None},
        {"name": "R2", "address": "10.20.30.2", "platform": "ASA"},
        {"name": "R3", "ip": "10.20.30.3", "hostname": "r3.example.com"},
    ])
    assert (r1.name, str(r1.ip), r1.platform) == ("R1", "10.20.30.1", "ios")
    assert r1.extra == {"serial": "X1", "tags": '["a","b"]', "up": "true", "ports": "48",
                        "meta": '{"k":"v é"}', "note": ""}
    assert (r2.name, str(r2.ip), r2.platform, r2.extra) == ("R2", "10.20.30.2", "asa", {})
    assert r3.extra == {"hostname": "r3.example.com"}  # name was found first, hostname is another value


@pytest.mark.parametrize("data", [
    {"devices": [{"name": "R1", "ip": "10.20.30.1"}]},
    {"items": [{"name": "R1", "ip": "10.20.30.1"}], "count": 1, "next": None},
    {"items": [{"name": "R1", "ip": "10.20.30.1"}], "errors": []},
])
def test_api_wrapped_list(replay: Path, data: object) -> None:
    assert [d.name for d in api(replay, data)] == ["R1"]


@pytest.mark.parametrize("data, words", [
    ({"routers": [{"name": "R1"}], "switches": [{"name": "S1"}]}, ["more than one list", "routers, switches", "alone"]),
    ({"count": 3, "next": "x"}, ["not a list of devices", "names: count, next"]),
    ([1, 2, 3], ["not a list of devices", "a list of plain values"]),
    ({"items": ["R1", "R2"]}, ["not a list of devices", "names: items"]),
    ("hello", ["not a list of devices", "one plain value"]),
    ([], ["no devices"]),
    ({"devices": []}, ["no devices"]),
])
def test_api_answer_errors(replay: Path, data: object, words: list[str]) -> None:
    with pytest.raises(ValueError) as e:
        api(replay, data)
    for w in [URL, *words]:
        assert w in str(e.value)


def test_api_not_json(replay: Path) -> None:
    (replay / "web").mkdir()
    (replay / "web" / f"{web._slug(URL)}.json").write_text(json.dumps({"status": 200, "text": "<html>"}))
    with pytest.raises(ValueError, match="is not JSON"):
        inventory_api(URL)


def test_api_fields(replay: Path) -> None:
    (d,) = api(replay, [{"name": "ignored-name", "dns": "R1", "mgmt": "10.20.30.1", "device_type": "NXOS",
                         "location": "LAB", "function": "core", "ip": "10.20.30.99"}],
               fields={"name": "dns", "ip": "MGMT", "platform": "device_type", "site": "location", "role": "function"})
    assert (d.name, str(d.ip), d.platform, d.site, d.role) == ("R1", "10.20.30.1", "nxos", "LAB", "core")
    assert d.extra == {}  # a value under a Bogolang field's own name, mapped elsewhere: the field wins
    with pytest.raises(ValueError, match="'?vendor'? is not a Bogolang field.*name, ip, platform, site, role"):
        api(replay, [{"name": "R1", "ip": "10.20.30.1"}], fields={"vendor": "make"})


def test_api_unknown_platform_keeps_the_device(replay: Path) -> None:
    mapped = api(replay, [{"name": "R1", "ip": "10.20.30.1", "device_type": "nosuch", "rack": "A1"},
                          {"name": "R2", "ip": "10.20.30.2", "device_type": "IOSXE"}],
                 fields={"platform": "device_type"})
    assert [(d.platform, d.extra) for d in mapped] == [("ios", {"api_platform": "nosuch", "rack": "A1"}),
                                                       ("iosxe", {})]
    (plain,) = api(replay, [{"name": "R1", "ip": "10.20.30.1", "platform": "Nosuch"}])
    assert (plain.platform, plain.extra) == ("ios", {"api_platform": "Nosuch"})
    assert "Check a device's platform before running commands" in (inventory_api.__doc__ or "")


def test_api_unknown_words_are_said_in_one_line(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """DESIGN.md 75.3: the result is unchanged; one line per call names the words met."""
    words = ["w1", "w2", "w1", "w3", "w4", "w5", "w6"]
    data = [{"name": f"R{i}", "ip": f"192.0.2.{i}", "platform": w} for i, w in enumerate(words, 1)]
    data.append({"name": "R9", "ip": "192.0.2.9", "platform": "IOSXE"})  # known: not counted
    found = api(replay, data)
    assert [d.platform for d in found] == ["ios"] * 7 + ["iosxe"]
    assert capsys.readouterr().err == ("inventory_api: 7 device(s) have a platform word that is not known "
                                       "(w1, w2, w3, w4, w5 ...). They are taken as ios; the word is kept "
                                       "in api_platform.\n")
    api(replay, [{"name": "R1", "ip": "192.0.2.1", "platform": "nosuch"}])
    assert capsys.readouterr().err == ("inventory_api: 1 device(s) have a platform word that is not known "
                                       "(nosuch). They are taken as ios; the word is kept in api_platform.\n")
    api(replay, [{"name": "R1", "ip": "192.0.2.1", "platform": "nxos"}, {"name": "R2", "ip": "192.0.2.2"}])
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("data, words", [
    ([{"name": "R1", "ip": "10.20.30.1"}, {"ip": "10.20.30.2"}], ["device 2", "field name", "empty"]),
    ([{"name": "R1"}], ["device 1 (R1)", "field ip"]),
    ([{"name": "R1", "ip": "10.20.30.300"}], ["device 1 (R1)", "field ip", "10.20.30.300"]),
    ([{"name": "R1", "ip": "10.20.30.1"}, {"name": "R1", "ip": "10.20.30.2"}], ["device 2", "already used at device 1"]),
])
def test_api_device_errors(replay: Path, data: object, words: list[str]) -> None:
    with pytest.raises(ValueError) as e:
        api(replay, data)
    for w in [URL, *words]:
        assert w in str(e.value)


def test_api_headers_and_token(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fetch(url: str, headers: dict[str, str], verify: bool, seconds: float) -> tuple[int, str, dict[str, str]]:
        seen.update(url=url, headers=headers, verify=verify)
        return 200, json.dumps([{"name": "R1", "ip": "10.20.30.1"}]), {}

    monkeypatch.setattr(web, "_fetch", fetch)
    monkeypatch.setattr(web, "stored_token", lambda name: TOKEN if name == "inv" else pytest.fail(name))
    assert [d.name for d in inventory_api(URL, token="inv", verify=False)] == ["R1"]
    assert seen["headers"] == {"Accept": "application/json", "User-Agent": "bogolang", "Authorization": f"Bearer {TOKEN}"}
    assert seen["verify"] is False and seen["url"] == URL
    inventory_api(URL)
    assert "Authorization" not in seen["headers"]  # type: ignore[operator]


def test_api_token_never_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    def fetch(url: str, headers: dict[str, str], verify: bool, seconds: float) -> tuple[int, str, dict[str, str]]:
        raise OSError(f"refused with {headers['Authorization']}")

    monkeypatch.setattr(web, "_fetch", fetch)
    monkeypatch.setattr(web, "stored_token", lambda name: TOKEN)
    with pytest.raises(RuntimeError) as e:
        inventory_api(URL, token="inv")
    assert TOKEN not in str(e.value) and "***" in str(e.value)
    (entry,) = device.record()
    assert not entry.ok and "***" in entry.error and TOKEN not in entry.error + entry.command


def test_api_replay_reads_no_token(replay: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "stored_token", lambda name: pytest.fail("the token was read in a replay"))
    answer(replay, URL, [{"name": "R1", "ip": "10.20.30.1"}])
    assert [d.name for d in inventory_api(URL, token="inv")] == ["R1"]
    (entry,) = device.record()
    assert entry.command == f"GET {URL}" and entry.ok


def test_guard_fails_loudly() -> None:
    with pytest.raises(pytest.fail.Exception, match="tried to contact a host"):
        inventory_api(URL)
