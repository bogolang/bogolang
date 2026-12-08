"""A platform word that inventory_api does not know (DESIGN.md 75.3), written from the contract, not the code.

The API answer is a saved answer (replay). No test contacts a host. Documentation addresses only.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from bogolang import device, web
from bogolang.device import Device
from bogolang.sources import inventory_api

URL = "https://inventory.example.com/api/v1/devices"
TAIL = "They are taken as ios; the word is kept in api_platform."


@pytest.fixture(autouse=True)
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    def fetch(*a: object, **k: object) -> None:
        pytest.fail("web._fetch was reached: a test tried to contact a host")

    def keyring() -> None:
        pytest.fail("the token store was read")

    monkeypatch.setattr(web, "_fetch", fetch)
    monkeypatch.setattr(web, "_keyring", keyring)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    folder = tmp_path / "replay"
    (folder / "web").mkdir(parents=True)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    return folder


def api(folder: Path, platforms: list[str]) -> list[Device]:
    data = [{"name": f"D{i}", "ip": f"192.0.2.{i}", "platform": p} for i, p in enumerate(platforms, start=1)]
    (folder / "web" / f"{web._slug(URL)}.json").write_text(
        json.dumps({"status": 200, "text": json.dumps(data)}), encoding="utf-8")
    return inventory_api(URL)


def _lines(err: str) -> list[str]:
    return [s.strip() for s in err.splitlines() if "inventory_api:" in s]


def test_known_words_write_nothing(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ds = api(replay, ["ios", "iosxe", "asa", "nxos", "aireos", "junos"])
    assert [d.platform for d in ds] == ["ios", "iosxe", "asa", "nxos", "aireos", "junos"]
    assert capsys.readouterr().err == ""


def test_one_unknown_word(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ds = api(replay, ["iosxe", "acme_os"])
    assert ds[1].platform == "ios" and ds[1].extra.get("api_platform") == "acme_os"
    assert ds[0].platform == "iosxe"
    assert _lines(capsys.readouterr().err) == [
        f"inventory_api: 1 device(s) have a platform word that is not known (acme_os). {TAIL}"]


def test_seven_unknown_words_five_named(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    words = [f"vendor{c}_os" for c in "abcdefg"]
    ds = api(replay, words)
    assert [d.platform for d in ds] == ["ios"] * 7
    assert [d.extra.get("api_platform") for d in ds] == words
    (line,) = _lines(capsys.readouterr().err)
    head = "inventory_api: 7 device(s) have a platform word that is not known ("
    assert line.startswith(head) and line.endswith(f"). {TAIL}"), line
    inside = line[len(head):-len(f"). {TAIL}")]
    assert inside.endswith("..."), inside
    named = [w.strip() for w in inside[:-3].split(",") if w.strip()]
    assert len(named) == 5 and len(set(named)) == 5 and set(named) <= set(words), named


def test_one_line_per_call_not_per_device(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    api(replay, ["acme_os", "acme_os", "acme_os"])
    lines = _lines(capsys.readouterr().err)
    assert len(lines) == 1 and lines[0].startswith("inventory_api: 3 device(s) "), lines
    api(replay, ["acme_os", "ios"])
    lines = _lines(capsys.readouterr().err)
    assert len(lines) == 1 and lines[0].startswith("inventory_api: 1 device(s) "), lines


def test_known_aliases_are_not_unknown(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ds = api(replay, ["cisco_ios", "cisco_xe", "arista_eos"])
    assert [d.platform for d in ds][:2] == ["ios", "iosxe"]
    assert capsys.readouterr().err == ""


def test_alias_mixed_with_unknown_counts_only_unknown(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    api(replay, ["cisco_ios", "arista_eos", "acme_os"])
    assert _lines(capsys.readouterr().err) == [
        f"inventory_api: 1 device(s) have a platform word that is not known (acme_os). {TAIL}"]
