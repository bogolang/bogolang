"""snmp_get and snmp_walk. No test sends a packet: replay files or a replaced _live_get/_live_walk."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from bogolang import cli, device, snmp
from bogolang.device import Device
from bogolang.net import IP
from bogolang.snmp import SnmpValue, snmp_get, snmp_walk

PROJECT = Path(__file__).resolve().parents[1]
R1 = Device(name="R1", ip=IP("10.20.30.101"))
V3 = {"version": "3", "user": "mon", "auth": "sha", "auth_password": "auth-pw-example",
      "priv": "aes", "priv_password": "priv-pw-example"}
SECRETS = ("auth-pw-example", "priv-pw-example", "community-example")

SNMP_TXT = (
    "1.3.6.1.2.1.1.5.0\ttext\tR1.example.net\n"
    "1.3.6.1.2.1.1.3.0\ttimeticks\t123456\n"
    "1.3.6.1.2.1.2.2.1.2.1\ttext\tGigabitEthernet0/0/0\n"
    "1.3.6.1.2.1.2.2.1.2.2\ttext\tGigabitEthernet0/0/1\n"
    "1.3.6.1.2.1.2.2.1.6.1\tbytes\t00:1b:2c:3d:4e:5f\n"
    "1.3.6.1.2.1.2.2.1.20\tcounter\t9\n"
)


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])

    def no_packet(*a: object, **k: object) -> None:
        raise AssertionError("a test reached the live SNMP path")

    monkeypatch.setattr(snmp, "_live_get", no_packet)
    monkeypatch.setattr(snmp, "_live_walk", no_packet)


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "replay"
    (folder / "R1").mkdir(parents=True)
    (folder / "R1" / "snmp.txt").write_text(SNMP_TXT, encoding="utf-8")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    return folder


def _fake_keyring(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    store: dict[tuple[str, str], str] = {}
    kr = types.ModuleType("keyring")
    errors = types.ModuleType("keyring.errors")
    setattr(errors, "KeyringError", type("KeyringError", (Exception,), {}))
    setattr(kr, "get_password", lambda s, n: store.get((s, n)))
    setattr(kr, "set_password", lambda s, n, v: store.__setitem__((s, n), v))
    setattr(kr, "delete_password", lambda s, n: store.__delitem__((s, n)))
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    return store


# --- replay ----------------------------------------------------------------------------------

def test_replay_get(replay: Path) -> None:
    v = snmp_get(R1, ".1.3.6.1.2.1.1.5.0")
    assert (v.oid, v.kind, v.text, str(v)) == ("1.3.6.1.2.1.1.5.0", "text", "R1.example.net", "R1.example.net")
    assert snmp_get(R1, "1.3.6.1.2.1.1.3.0").number == 123456
    assert repr(v) == "SnmpValue(oid='1.3.6.1.2.1.1.5.0', kind='text', text='R1.example.net')"


def test_replay_walk(replay: Path) -> None:
    got = snmp_walk(R1, "1.3.6.1.2.1.2.2.1.2")
    assert [v.text for v in got] == ["GigabitEthernet0/0/0", "GigabitEthernet0/0/1"]
    # .20 is not under .2: a prefix must end at a dot
    assert [v.oid for v in snmp_walk(R1, "1.3.6.1.2.1.2.2.1")][-1] == "1.3.6.1.2.1.2.2.1.20"
    assert len(snmp_walk(R1, "1.3.6.1.2.1.2.2.1.2")) == 2
    assert snmp_walk(R1, "1.3.6.1.4") == []
    assert snmp_walk(Device(name="R9", ip=IP("10.20.30.109")), "1.3.6") == []


def test_replay_get_missing_names_the_file(replay: Path) -> None:
    with pytest.raises(RuntimeError) as e:
        snmp_get(R1, "1.3.6.1.2.1.1.6.0")
    assert str(replay / "R1" / "snmp.txt") in str(e.value) and "1.3.6.1.2.1.1.6.0" in str(e.value)


def test_replay_never_imports_pysnmp(replay: Path) -> None:
    script = (
        "import sys\n"
        "from bogolang.device import Device\n"
        "from bogolang.net import IP\n"
        "from bogolang.snmp import snmp_get, snmp_walk\n"
        "d = Device(name='R1', ip=IP('10.20.30.101'))\n"
        "assert snmp_get(d, '1.3.6.1.2.1.1.5.0').text == 'R1.example.net'\n"
        "assert len(snmp_walk(d, '1.3.6.1.2.1.2')) == 4\n"
        "assert not any(m.startswith(('pysnmp', 'keyring')) for m in sys.modules)\n"
        "print('ok')\n")
    env = dict(os.environ, PYTHONPATH=str(PROJECT))
    p = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=60)
    assert p.returncode == 0 and p.stdout.strip() == "ok", p.stderr


def test_record(replay: Path) -> None:
    snmp_get(R1, " 1.3.6.1.2.1.1.5.0 ")
    snmp_walk(R1, "1.3.6.1.2.1.2.2.1.2")
    with pytest.raises(RuntimeError):
        snmp_get(R1, "1.3.6.9")
    with pytest.raises(ValueError):
        snmp_get(R1, "sysName.0")
    rec = device.record()
    assert [(e.device, e.command, e.ok) for e in rec] == [
        ("R1", "snmp_get 1.3.6.1.2.1.1.5.0", True), ("R1", "snmp_walk 1.3.6.1.2.1.2.2.1.2", True),
        ("R1", "snmp_get 1.3.6.9", False), ("R1", "snmp_get sysName.0", False)]
    assert rec[0].error == "" and "snmp.txt" in rec[2].error and "not supported" in rec[3].error


# --- values ----------------------------------------------------------------------------------

@pytest.mark.parametrize("oid", ["sysName.0", "SNMPv2-MIB::sysName.0", "1.3..6", "1.3.6.", "", "1.3.x"])
def test_oid_validation(replay: Path, oid: str) -> None:
    with pytest.raises(ValueError) as e:
        snmp_get(R1, oid)
    assert "not supported yet" in str(e.value) and "1.3.6.1.2.1.1.5.0" in str(e.value)


def test_number() -> None:
    for kind in ("integer", "counter", "gauge", "timeticks"):
        assert SnmpValue("1.3", kind, "42").number == 42
    with pytest.raises(ValueError, match=r"The value at 1\.3 is text, not a number"):
        SnmpValue("1.3", "text", "up").number


def test_bytes_display() -> None:
    assert snmp._octets(b"Gi0/0/1") == ("text", "Gi0/0/1")
    assert snmp._octets(b"\x0a\x1b\x2c") == ("bytes", "0a:1b:2c")
    assert snmp._octets(b"\x00\x1b\x2c\x3d\x4e\x5f") == ("bytes", "00:1b:2c:3d:4e:5f")
    assert snmp._octets(b"\xff\xfe") == ("bytes", "ff:fe")
    assert snmp._octets(b"line one\r\nline two") == ("text", "line one\r\nline two")


# --- logins ----------------------------------------------------------------------------------

def test_store_and_forget(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _fake_keyring(monkeypatch)
    snmp.store_snmp_login("mon", V3)
    snmp.store_snmp_login("old", {"version": "2c", "community": "community-example"})
    assert set(store) == {("bogolang", "snmp:mon"), ("bogolang", "snmp:old")}
    assert json.loads(store[("bogolang", "snmp:mon")]) == V3
    d = Device(name="R1", ip=IP("10.20.30.101"), extra={"snmp": "old"})
    assert snmp._snmp_login(d) == {"version": "2c", "community": "community-example"}
    snmp.forget_snmp_login("old")
    with pytest.raises(ValueError, match="No SNMP login is stored for profile 'old'"):
        snmp.forget_snmp_login("old")


@pytest.mark.parametrize("settings, words", [
    ({"version": "1", "community": "community-example"}, "2c or 3"),
    ({"version": "2c"}, "needs a community"),
    ({**V3, "user": ""}, "user name"),
    ({**V3, "auth": "sha1"}, "auth must be one of"),
    ({**V3, "priv": "3des"}, "priv must be one of"),
    ({**V3, "auth": "none"}, "privacy needs authentication"),
    ({**V3, "auth_password": "short"}, "auth_password must be at least 8"),
    ({**V3, "priv_password": ""}, "priv_password must be at least 8"),
])
def test_store_refuses(monkeypatch: pytest.MonkeyPatch, settings: dict[str, str], words: str) -> None:
    store = _fake_keyring(monkeypatch)
    with pytest.raises(ValueError, match=words) as e:
        snmp.store_snmp_login("mon", settings)
    assert store == {} and not any(s in str(e.value) for s in SECRETS)


def test_no_login_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_keyring(monkeypatch)
    with pytest.raises(RuntimeError, match="bogo login --snmp default"):
        snmp_get(R1, "1.3.6.1.2.1.1.5.0")
    with pytest.raises(RuntimeError, match="bogo login --snmp mon"):
        snmp_walk(Device(name="R2", ip=IP("10.20.30.102"), extra={"snmp": "mon"}), "1.3.6")


def test_damaged_login(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _fake_keyring(monkeypatch)
    store[("bogolang", "snmp:default")] = '{"version": "2c", "community": "community-example"'
    with pytest.raises(RuntimeError, match="damaged") as e:
        snmp_get(R1, "1.3.6.1.2.1.1.5.0")
    assert "community-example" not in str(e.value)


# --- live path, replaced ---------------------------------------------------------------------

def test_live_get_and_walk(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_keyring(monkeypatch)
    snmp.store_snmp_login("default", V3)
    seen: list[tuple[str, float, dict[str, str]]] = []

    def get(d: Device, oid: str, timeout: float, login: dict[str, str]) -> tuple[str, str, str]:
        seen.append((oid, timeout, login))
        if oid == "1.3.6.9.0":
            raise LookupError(f"{d.name} has no value at {oid}.")
        return oid, "gauge", "1000"

    def walk(d: Device, oid: str, timeout: float, login: dict[str, str]) -> list[tuple[str, str, str]]:
        return [(f"{oid}.1", "text", "a"), (f"{oid}.2", "bytes", "0a:1b")]

    monkeypatch.setattr(snmp, "_live_get", get)
    monkeypatch.setattr(snmp, "_live_walk", walk)
    from bogolang.units import Duration
    assert snmp_get(R1, ".1.3.6.1.2.1.2.2.1.5.1", Duration(500, "ms")).number == 1000
    assert seen == [("1.3.6.1.2.1.2.2.1.5.1", 0.5, V3)]
    assert [v.kind for v in snmp_walk(R1, "1.3.6.1")] == ["text", "bytes"]
    with pytest.raises(LookupError):
        snmp_get(R1, "1.3.6.9.0")
    assert [e.ok for e in device.record()] == [True, True, False]


def test_live_error_hides_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_keyring(monkeypatch)
    snmp.store_snmp_login("default", {"version": "2c", "community": "community-example"})

    def leaky(d: Device, oid: str, timeout: float, login: dict[str, str]) -> tuple[str, str, str]:
        raise RuntimeError(f"SNMP to {d.name} failed: bad community {login['community']}")

    monkeypatch.setattr(snmp, "_live_get", leaky)
    with pytest.raises(RuntimeError) as e:
        snmp_get(R1, "1.3.6.1.2.1.1.5.0")
    assert "community-example" not in str(e.value) and "<secret>" in str(e.value)
    assert all("community-example" not in x.error for x in device.record())


def test_save_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_keyring(monkeypatch)
    snmp.store_snmp_login("default", V3)
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path / "saved"))
    monkeypatch.setattr(snmp, "_live_get", lambda d, o, t, login: (o, "text", "two\nlines"))
    monkeypatch.setattr(snmp, "_live_walk", lambda d, o, t, login: [(f"{o}.1", "counter", "7")])
    snmp_get(R1, "1.3.6.1.2.1.1.1.0")
    snmp_walk(R1, "1.3.6.1.2.1.2.2.1.10")
    f = tmp_path / "saved" / "R1" / "snmp.txt"
    assert f.read_text(encoding="utf-8") == ("1.3.6.1.2.1.1.1.0\ttext\ttwo lines\n"
                                             "1.3.6.1.2.1.2.2.1.10.1\tcounter\t7\n")
    assert not any(s in f.read_text(encoding="utf-8") for s in SECRETS)
    # the saved file answers a later replay
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "saved"))
    assert snmp_walk(R1, "1.3.6.1.2.1.2.2.1.10")[0].number == 7


# --- the bogo command ------------------------------------------------------------------------

def _answers(monkeypatch: pytest.MonkeyPatch, typed: list[str], hidden: list[str]) -> None:
    t, h = iter(typed), iter(hidden)
    monkeypatch.setattr("builtins.input", lambda *a: next(t))
    monkeypatch.setattr("getpass.getpass", lambda *a: next(h))


def test_cli_login_v3(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    store = _fake_keyring(monkeypatch)
    _answers(monkeypatch, ["", "mon", "", ""], ["auth-pw-example", "priv-pw-example"])
    assert cli.main(["login", "--snmp", "mon"]) == 0
    assert json.loads(store[("bogolang", "snmp:mon")]) == V3
    out = capsys.readouterr()
    assert "Version (2c or 3) [3]" in out.err and "snmp = mon" in out.out
    assert not any(s in out.out + out.err for s in SECRETS)


def test_cli_login_2c_and_logout(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    store = _fake_keyring(monkeypatch)
    _answers(monkeypatch, ["2c"], ["community-example"])
    assert cli.main(["login", "--snmp"]) == 0
    assert json.loads(store[("bogolang", "snmp:default")]) == {"version": "2c", "community": "community-example"}
    assert cli.main(["logout", "--snmp"]) == 0
    assert store == {}
    assert cli.main(["logout", "--snmp"]) == 2
    assert "No SNMP login" in capsys.readouterr().err


def test_cli_login_refused(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    store = _fake_keyring(monkeypatch)
    _answers(monkeypatch, ["", "mon", "", ""], ["auth-pw-example", "short"])
    assert cli.main(["login", "--snmp", "mon"]) == 2
    err = capsys.readouterr().err
    assert store == {} and "priv_password must be at least 8" in err and "short" not in err


def test_cli_plain_login_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _fake_keyring(monkeypatch)
    monkeypatch.setattr(device, "_ASKED", {})
    _answers(monkeypatch, ["netops"], ["pw-example", ""])
    assert cli.main(["login", "ops"]) == 0
    assert set(store) == {("bogolang", "ops")}
    assert cli.main(["logout", "ops"]) == 0 and store == {}
