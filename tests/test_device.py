"""Device commands, all on saved outputs (replay) or fakes. Nothing here opens a connection."""
from __future__ import annotations

import csv
import io
import os
import pickle
import subprocess
import sys
import types
from pathlib import Path

import pytest

from bogolang import device
from bogolang.device import Device, Output, Row, backup, diff, inventory, ssh
from bogolang.net import IP
from bogolang.secret import Secret

PROJECT = Path(__file__).resolve().parents[1]

BRIEF = """\
Interface              IP-Address      OK? Method Status                Protocol
GigabitEthernet0/0/0   192.0.2.10      YES NVRAM  up                    up
GigabitEthernet0/0/1   10.20.30.1      YES NVRAM  down                  down
GigabitEthernet0/0/2   unassigned      YES NVRAM  administratively down down
Loopback0              10.20.30.254    YES NVRAM  up                    up
"""

RUN_V1 = """\
Building configuration...

Current configuration : 1200 bytes
!
! Last configuration change at 02:10:11 UTC Mon Nov 16 2026
!
hostname LAB-RTR1
!
interface GigabitEthernet0/0/0
 description Uplink to Carrier A
 ip address 192.0.2.10 255.255.255.0
!
interface GigabitEthernet0/0/1
 ip address 10.20.30.1 255.255.255.0
 shutdown
!
router bgp 65000
 address-family ipv4
  neighbor 192.0.2.1 activate
 exit-address-family
!
ip route 0.0.0.0 0.0.0.0 192.0.2.1
end
"""

# Same as v1 except: the description changed, Gi0/0/1 no longer shut, a new route,
# and the two interface sections swapped order (a move, not a change).
RUN_V2 = """\
Building configuration...

Current configuration : 1260 bytes
!
! Last configuration change at 03:40:00 UTC Mon Nov 16 2026
!
hostname LAB-RTR1
!
interface GigabitEthernet0/0/1
 ip address 10.20.30.1 255.255.255.0
!
interface GigabitEthernet0/0/0
 description Uplink to Carrier B
 ip address 192.0.2.10 255.255.255.0
!
router bgp 65000
 address-family ipv4
  neighbor 192.0.2.1 activate
 exit-address-family
!
ip route 0.0.0.0 0.0.0.0 192.0.2.1
ip route 10.99.0.0 255.255.0.0 10.20.30.2
end
"""


def _write(folder: Path, name: str, command: str, text: str) -> None:
    d = folder / name
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{device._slug(command)}.txt").write_text(text, encoding="utf-8")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "replay"
    _write(folder, "R1", "show ip interface brief", BRIEF)
    _write(folder, "R1", "show running-config", RUN_V1)
    _write(folder, "R1", "show version", "Cisco IOS XE Software, Version 17.06.05\nuptime is 3 weeks\n")
    _write(folder, "R1", "show clock", "*03:00:00.000 UTC Mon Nov 16 2026\n")
    _write(folder, "R1", "ping 192.0.2.1", "Success rate is 100 percent (5/5)\n")
    _write(folder, "R1", "traceroute 192.0.2.1", "  1 192.0.2.1 1 msec\n")
    _write(folder, "R1", "dir flash:", "Directory of flash:/\n")
    _write(folder, "R1", "more flash:notes.txt", "lab notes\n")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_ASKED", {})

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    def no_login(d: Device) -> None:
        raise AssertionError("replay mode asked for a login")

    monkeypatch.setattr(device, "_Live", no_live)
    monkeypatch.setattr(device, "_login", no_login)
    return folder


R1 = Device(name="R1", ip=IP("10.20.30.101"))


# --- inventory -------------------------------------------------------------------------------

def test_inventory_good(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "devices.csv").write_text(
        " Name , IP ,Platform,ROLE,site,login,rack\n"
        "R1,10.20.30.101,iosxe,router,LAB,ops,A1\n"
        "\n"
        "FW1,192.0.2.5,ASA,firewall,LAB,,B2\n"
        "SW1,10.20.30.102,,,,,\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    r1, fw1, sw1 = inventory("devices.csv")
    assert (r1.name, r1.ip, r1.platform, r1.role, r1.site) == ("R1", IP("10.20.30.101"), "iosxe", "router", "LAB")
    assert r1.extra == {"login": "ops", "rack": "A1"}
    assert fw1.platform == "asa" and sw1.platform == "ios" and sw1.role == ""
    assert str(r1) == "R1" and {r1, Device(name="R1", ip=IP("192.0.2.9"))} == {r1}


@pytest.mark.parametrize("text, words", [
    ("", ["empty"]),
    ("name,ip\n", ["no devices"]),
    ("name,address\nR1,10.20.30.1\n", ["row 1", "column ip", "address"]),
    ("ip\n10.20.30.1\n", ["row 1", "column name"]),
    ("name,ip\nR1,10.20.30.300\n", ["row 2", "column ip", "10.20.30.300"]),
    ("name,ip\nR1,10.20.30.1\n\nR1,10.20.30.2\n", ["row 4", "column name", "row 2"]),
    ("name,ip\n,10.20.30.1\n", ["row 2", "column name", "empty"]),
])
def test_inventory_errors(tmp_path: Path, text: str, words: list[str]) -> None:
    f = tmp_path / "bad.csv"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError) as e:
        inventory(str(f))
    for w in [str(f), *words]:
        assert w in str(e.value)
    assert "\u2014" not in str(e.value)


# --- platforms -------------------------------------------------------------------------------

def test_platforms() -> None:
    assert [device._device_type(p) for p in ("ios", "iosxe", "asa", "aireos", "nxos")] == \
        ["cisco_ios", "cisco_ios", "cisco_asa", "cisco_wlc_ssh", "cisco_nxos"]
    assert device._device_type("junos") == "juniper_junos"  # DESIGN.md 30.1
    with pytest.raises(ValueError, match="Known platforms: ios, iosxe, asa, aireos, nxos, junos"):
        device._device_type("nosuch")


def test_ssh_refuses_unknown_platform(replay: Path) -> None:
    with pytest.raises(ValueError, match="'nosuch' is not a known platform"):
        ssh(Device(name="R1", ip=IP("10.20.30.101"), platform="nosuch"))


# --- sessions and the read-only allowlist ----------------------------------------------------

def test_show_adds_the_word_once(replay: Path) -> None:
    with ssh(R1) as s:
        assert s.show("ip interface brief").command == "show ip interface brief"
        assert s.show("show ip interface brief").command == "show ip interface brief"
        assert s.show("  SHOW version").command == "SHOW version"
        assert s.device is R1


@pytest.mark.parametrize("cmd", [
    "show version", "ping 192.0.2.1", "traceroute 192.0.2.1", "dir flash:", "more flash:notes.txt",
    "SHOW CLOCK", "Show Clock", "   show clock", "show run | include hostname",
])
def test_run_allows(replay: Path, cmd: str) -> None:
    _write(replay, "R1", "show run | include hostname", "hostname LAB-RTR1\n")
    with ssh(R1) as s:
        assert s.run(cmd).command == cmd.strip()


@pytest.mark.parametrize("cmd", [
    "configure terminal", "conf t", "reload", "write memory", "clear counters", "copy run start",
    "CONFIGURE TERMINAL", "Reload", "   reload", "", "sh run", "showx", "debug all",
    "show run\nreload", "show clock\n", "show clock\rreload",
    "show run | redirect flash:x", "show run | tee flash:x", "show run |append flash:x",
    "SHOW RUN | REDIRECT flash:x", "more flash:a | redirect flash:b",
])
def test_run_refuses(replay: Path, cmd: str) -> None:
    with ssh(R1) as s, pytest.raises(PermissionError) as e:
        s.run(cmd)
    assert "read-only" in str(e.value) or "line break" in str(e.value)
    assert device.record()[-1].ok is False


def test_show_cannot_smuggle(replay: Path) -> None:
    with ssh(R1) as s:
        for cmd in ("clock\nreload", "run | redirect flash:x"):
            with pytest.raises(PermissionError):
                s.show(cmd)


def test_refusal_message_is_plain(replay: Path) -> None:
    with ssh(R1) as s, pytest.raises(PermissionError) as e:
        s.run("configure terminal")
    assert str(e.value) == ("'configure terminal' was refused: a session is read-only and accepts only commands "
                            "that start with show, ping, traceroute, dir, more. A change belongs in a change block.")


# --- output and tables -----------------------------------------------------------------------

def test_output_members(replay: Path) -> None:
    with ssh(R1) as s:
        out = s.show("version")
    assert isinstance(out, Output)
    assert out.text.startswith("Cisco IOS XE") and str(out) == out.text
    assert out.command == "show version" and out.device is R1
    assert "17.06" in out and "NX-OS" not in out
    assert out.lines == ["Cisco IOS XE Software, Version 17.06.05", "uptime is 3 weeks"]


def test_table_with_filter(replay: Path) -> None:
    with ssh(R1) as s:
        rows = s.show("ip interface brief").table()
    assert len(rows) == 4
    down = [r.interface for r in rows if r.status == "down"]
    assert down == ["GigabitEthernet0/0/1"]
    assert rows[2]["status"] == "administratively down"
    assert rows[0].columns == ["interface", "ip_address", "status", "proto"]


def test_table_unknown_command(replay: Path) -> None:
    _write(replay, "R1", "show foo bar", "x\n")
    with ssh(R1) as s:
        out = s.show("foo bar")
    with pytest.raises(ValueError, match="no known layout for 'show foo bar' on platform ios.*\\.text and \\.lines"):
        out.table()


def test_row_access() -> None:
    r = Row({"Interface": "Gi0/0/1", "status": "down", "vlans": ["10", "20"]})
    assert r.interface == r["interface"] == r["INTERFACE"] == "Gi0/0/1"
    assert r.vlans == "10 20"
    with pytest.raises(AttributeError, match="no column 'speed'. Columns: interface, status, vlans"):
        _ = r.speed
    with pytest.raises(KeyError, match="no column 'speed'"):
        _ = r["speed"]
    with pytest.raises(AttributeError):
        _ = r._hidden
    assert not hasattr(r, "__wrapped__")


# --- the run record --------------------------------------------------------------------------

def test_run_record(replay: Path, tmp_path: Path) -> None:
    with ssh(R1) as s:
        s.show("ip interface brief")
        with pytest.raises(PermissionError):
            s.run("reload")
        with pytest.raises(RuntimeError, match="show_interfaces_status.txt"):
            s.show("interfaces status")
    ok, refused, failed = device.record()
    assert (ok.device, ok.command, ok.ok, ok.error) == ("R1", "show ip interface brief", True, "")
    assert ok.start.isoformat() == "2026-11-16T02:00:00+00:00" and ok.seconds >= 0
    assert (refused.command, refused.ok) == ("reload", False) and "read-only" in refused.error
    assert failed.ok is False and "no saved output" in failed.error
    device.record().clear()
    assert len(device.record()) == 3  # a copy

    target = tmp_path / "record.csv"
    device.write_record(str(target))
    rows = list(csv.DictReader(target.open(encoding="utf-8", newline="")))
    assert [r["command"] for r in rows] == ["show ip interface brief", "reload", "show interfaces status"]
    assert rows[0]["start_utc"] == "2026-11-16T02:00:00+00:00" and rows[0]["start_local"]
    assert [r["ok"] for r in rows] == ["True", "False", "False"]


REFUSED = "                    ^\n% Invalid input detected at '^' marker.\n"


def test_refused_read_is_a_failed_line(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """DESIGN.md 81.2 point 1, from the saved answer of the trial: failed, one warning, same value."""
    _write(replay, "R1", "show interfaces Gi9/9/99", REFUSED)
    with ssh(R1) as s:
        out = s.show("interfaces Gi9/9/99")
    assert out.text == REFUSED and out.table() == []
    (line,) = device.record()
    assert (line.command, line.ok, line.error) == (
        "show interfaces Gi9/9/99", False, "% Invalid input detected at '^' marker.")
    err = capsys.readouterr().err
    assert err == "warning: R1 refused 'show interfaces Gi9/9/99': % Invalid input detected at '^' marker.\n"


def test_refused_read_on_nxos(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """DESIGN.md 81.8 point 14, read side."""
    n1 = Device(name="N1", ip=IP("192.0.2.1"), platform="nxos")
    _write(replay, "N1", "show interface fc1/99", "                    ^\n% Invalid command at '^' marker.\n")
    with ssh(n1) as s:
        s.show("interface fc1/99")
    (line,) = device.record()
    assert (line.ok, line.error) == (False, "% Invalid command at '^' marker.")
    assert capsys.readouterr().err == "warning: N1 refused 'show interface fc1/99': % Invalid command at '^' marker.\n"


@pytest.mark.parametrize("platform, text, refused", [
    ("ios", "% Incomplete command.\n", True),
    ("nxos", "                    ^\n% Invalid command at '^' marker.\n", True),  # DESIGN.md 81.8 point 14
    ("nxos", "2026 Nov 24 03:00:00 N1 %VSHD-5: % Invalid command typed by a user\n", False),
    ("ios", '% Ambiguous command:  "show i"\n', True),
    ("asa", "        ^\nERROR: % Invalid input detected at '^' marker.\n", True),
    ("ios", "*Nov 16 03:00: %PARSER-5: % Invalid input detected by a user\n", False),  # a log line is data
    ("ios", "Syslog logging: enabled\n% Invalid input detected at '^' marker.\n", False),  # not at the start
    ("ios", "", False),
])
def test_refusal_marks(platform: str, text: str, refused: bool) -> None:
    assert bool(device._refusal(text, platform)) is refused


def test_write_record_to_stderr(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with ssh(R1) as s:
        s.show("clock")
    device.write_record("")
    err = capsys.readouterr().err.splitlines()
    assert err[0].split() == ["device", "command", "start_local", "start_utc", "seconds", "ok", "error"]
    assert "show clock" in err[1] and "True" in err[1]


# --- backup and diff -------------------------------------------------------------------------

def test_backup_and_diff(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = backup(R1)
    assert before.device is R1 and before.text == RUN_V1 and before.taken == "2026-11-16T02:00:00+00:00"
    assert "hostname LAB-RTR1" in before.lines
    before.save(str(tmp_path / "r1.cfg"))
    assert (tmp_path / "r1.cfg").read_text(encoding="utf-8") == RUN_V1

    later = tmp_path / "later"
    _write(later, "R1", "show running-config", RUN_V2)
    monkeypatch.setenv("BOGO_REPLAY", str(later))
    after = backup(R1)

    d = diff(before, after)
    assert d
    assert d.removed == ["interface GigabitEthernet0/0/0 / description Uplink to Carrier A",
                         "interface GigabitEthernet0/0/1 / shutdown"]
    assert d.added == ["interface GigabitEthernet0/0/0 / description Uplink to Carrier B",
                       "ip route 10.99.0.0 255.255.0.0 10.20.30.2"]
    assert str(d).splitlines()[0] == "- interface GigabitEthernet0/0/0 / description Uplink to Carrier A"
    assert "+ ip route 10.99.0.0 255.255.0.0 10.20.30.2" in str(d)
    same = diff(before, before)
    assert not same and str(same) == "No difference."


def test_diff_keeps_nested_sections() -> None:
    a = device.Config(R1, "router bgp 1\n address-family ipv4\n  neighbor 192.0.2.1 activate\n", "")
    b = device.Config(R1, "router bgp 1\n address-family ipv6\n  neighbor 192.0.2.1 activate\n", "")
    assert diff(a, b).added == ["router bgp 1 / address-family ipv6",
                                "router bgp 1 / address-family ipv6 / neighbor 192.0.2.1 activate"]


# --- Secret ----------------------------------------------------------------------------------

def test_secret() -> None:
    s = Secret("hunter2-example")
    assert str(s) == repr(s) == f"{s}" == f"{s!r}" == f"{s:>5}" == "<secret>"
    assert "hunter2" not in str([s]) and s.reveal() == "hunter2-example"
    assert s != "hunter2-example"
    with pytest.raises(TypeError):
        len(s)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        iter(s)  # type: ignore[call-overload]
    with pytest.raises(TypeError, match="cannot be pickled"):
        pickle.dumps(s)


# --- credentials -----------------------------------------------------------------------------

def _fake_keyring(monkeypatch: pytest.MonkeyPatch, broken: bool = False) -> dict[tuple[str, str], str]:
    store: dict[tuple[str, str], str] = {}
    kr = types.ModuleType("keyring")
    errors = types.ModuleType("keyring.errors")

    class KeyringError(Exception):
        pass

    def get_password(service: str, name: str) -> str | None:
        if broken:
            raise KeyringError("no backend")
        return store.get((service, name))

    def set_password(service: str, name: str, value: str) -> None:
        store[(service, name)] = value

    def delete_password(service: str, name: str) -> None:
        del store[(service, name)]

    setattr(errors, "KeyringError", KeyringError)
    for k, v in {"get_password": get_password, "set_password": set_password,
                 "delete_password": delete_password, "errors": errors}.items():
        setattr(kr, k, v)
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    monkeypatch.setattr(device, "_ASKED", {})
    return store


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_login_from_store(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _fake_keyring(monkeypatch)
    device.store_login("ops", "netops", Secret("pw-example"), Secret("en-example"))
    assert set(store) == {("bogolang", "ops")}
    d = Device(name="R1", ip=IP("10.20.30.101"), extra={"login": "ops"})
    user, pw, en = device._login(d)
    assert user == "netops" and pw.reveal() == "pw-example" and en is not None and en.reveal() == "en-example"
    store.clear()
    assert device._login(d)[0] == "netops"  # asked before in this run
    device.store_login("ops", "netops", Secret("pw-example"), None)
    assert device._login(d)[2] is None
    device.forget_login("ops")
    assert store == {}
    with pytest.raises(ValueError, match="No login is stored for profile 'ops'"):
        device.forget_login("ops")


def test_login_damaged_store(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _fake_keyring(monkeypatch)
    store[("bogolang", "default")] = '{"user": "x", "password": "pw-example"'
    with pytest.raises(RuntimeError, match="damaged") as e:
        device._login(R1)
    assert "pw-example" not in str(e.value)


def test_login_from_keyboard(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_keyring(monkeypatch, broken=True)
    answers = iter(["pw-example", ""])
    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr("builtins.input", lambda *a: "netops")
    monkeypatch.setattr("getpass.getpass", lambda *a: next(answers))
    user, pw, en = device._login(R1)
    assert (user, pw.reveal(), en) == ("netops", "pw-example", None)
    assert device._ASKED["default"][0] == "netops"


def test_login_without_keyboard(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_keyring(monkeypatch)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    with pytest.raises(RuntimeError, match="bogo login default"):
        device._login(R1)


NO_KEYBOARD = ("No login is stored for profile 'default' and there is no keyboard to ask for one. "
               "Store a login first with: bogo login default")


def test_login_input_that_claims_a_keyboard_and_ends_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    # seen under Git Bash on Windows: the input passed for a keyboard, `User:` came, then EOFError
    _fake_keyring(monkeypatch)
    monkeypatch.setattr(sys, "stdin", _Tty())
    with pytest.raises(RuntimeError) as e:
        device._login(R1)
    assert str(e.value) == NO_KEYBOARD
    assert e.value.__cause__ is None and e.value.__suppress_context__
    assert "default" not in device._ASKED


def test_login_input_that_ends_at_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_keyring(monkeypatch)
    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr("builtins.input", lambda *a: "netops")

    def ends(*a: object) -> str:
        raise EOFError

    monkeypatch.setattr("getpass.getpass", ends)
    with pytest.raises(RuntimeError) as e:
        device._login(R1)
    assert str(e.value) == NO_KEYBOARD
    assert "default" not in device._ASKED


@pytest.mark.parametrize("at", ["user", "password"])
def test_ctrl_c_while_a_login_is_asked_stays_a_stop(monkeypatch: pytest.MonkeyPatch, at: str) -> None:
    # DESIGN.md 90.40 point 3: a stop is not the case of no keyboard, and nothing typed is kept
    store = _fake_keyring(monkeypatch)
    monkeypatch.setattr(sys, "stdin", _Tty())

    def stop(*a: object) -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", stop if at == "user" else lambda *a: "netops")
    monkeypatch.setattr("getpass.getpass", stop)
    with pytest.raises(KeyboardInterrupt):
        device._login(R1)
    assert "default" not in device._ASKED and store == {}


# --- replay makes no connection --------------------------------------------------------------

def test_replay_never_imports_netmiko(replay: Path) -> None:
    script = (
        "import sys\n"
        "from bogolang.device import Device, ssh, backup\n"
        "from bogolang.net import IP\n"
        "d = Device(name='R1', ip=IP('10.20.30.101'))\n"
        "with ssh(d) as s:\n"
        "    assert s.show('ip interface brief').table()\n"
        "backup(d)\n"
        "assert 'netmiko' not in sys.modules and 'keyring' not in sys.modules and 'paramiko' not in sys.modules\n"
        "print('ok')\n")
    env = dict(os.environ, PYTHONPATH=str(PROJECT))
    p = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=60)
    assert p.returncode == 0 and p.stdout.strip() == "ok", p.stderr


def test_replay_missing_file_names_it(replay: Path) -> None:
    with ssh(Device(name="R9", ip=IP("10.20.30.109"))) as s, pytest.raises(RuntimeError) as e:
        s.show("version")
    assert str(Path(replay / "R9" / "show_version.txt")) in str(e.value)
