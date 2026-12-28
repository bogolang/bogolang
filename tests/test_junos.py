"""Junos, first part (DESIGN.md 30.1 to 30.4): interface names kept as written, cfg.interfaces,
and the wiring of sessions, backup and audit. netmiko's ConnectHandler is a fake: nothing connects."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import keyring
import netmiko
import pytest

from bogolang import device, junos
from bogolang.audit import __bogo_add_rule__, __bogo_expect__, audit
from bogolang.change import __bogo_change__
from bogolang.confobj import InterfaceConfig, Section, load_config
from bogolang.device import Config, Device, backup, inventory, ssh
from bogolang.net import IP, IfAddr, Intf, VlanSet
from bogolang.routes import routes
from bogolang.secret import Secret
from bogolang.snapshot import snapshot
from bogolang.topology import neighbors
from conftest import build_and_run, in_main
from test_junos_change_independent import until

EDGE = Device(name="edge1", ip=IP("10.0.0.1"), platform="junos")

BRACES = """\
## Last commit: 2026-11-16 02:10:11 UTC by ops
version 21.4R3-S5;
system {
    host-name edge1;
    services {
        ssh;
    }
}
interfaces {
    interface-range ACCESS {
        member ge-0/0/20;
        unit 0 {
            family ethernet-switching {
                vlan {
                    members USERS;
                }
            }
        }
    }
    ge-0/0/0 {
        description "Uplink to core1";
        unit 0 {
            family inet {
                address 192.0.2.1/30;
                address 192.0.2.5/30;
            }
        }
    }
    ge-0/0/1 {
        disable;
        unit 0 {
            description "access port";
            family ethernet-switching {
                interface-mode access;
                vlan {
                    members USERS;
                }
            }
        }
    }
    ge-0/0/2 {
        unit 0 {
            family ethernet-switching {
                interface-mode trunk;
                vlan {
                    members [ USERS VOICE 100-110 300 ];
                }
            }
        }
    }
    ge-0/0/3 {
        unit 0 {
            family ethernet-switching {
                port-mode trunk;
                vlan {
                    members [ USERS NOSUCH ];
                }
            }
        }
    }
    ge-0/0/4 {
        unit 0 {
            family ethernet-switching;
        }
    }
    ge-0/0/5 {
        unit 0 {
            family ethernet-switching {
                interface-mode trunk;
                vlan {
                    members all;
                }
            }
        }
    }
    ge-0/0/6 { unit 0 { family ethernet-switching { interface-mode trunk; } } }
    ge-0/0/7 { unit 0 { family ethernet-switching { vlan { members [ 10 20 ]; } } } }
    inactive: ge-0/0/8 {
        description "switched off";
    }
    ge-0/0/11 {
        unit 0 {
            disable;
            family ethernet-switching {
                vlan {
                    members OLD;
                }
            }
        }
    }
    ge-0/0/12 {
        unit 0 {
            family inet {
                address not-an-address;
            }
        }
    }
    0bad {
        description "a name that is not an interface";
    }
    ae0 {
        unit 0 {
            family inet {
                address 198.51.100.1/31;
            }
        }
    }
    irb {
        unit 100 {
            family inet {
                address 10.1.100.1/24;
            }
        }
    }
    lo0 {
        unit 0 {
            family inet {
                address 203.0.113.1/32;
            }
        }
    }
    et-0/0/48:1 {
        description core;
    }
    xe-0/1/0 {
        unit 0 {
            family inet {
                inactive: address 10.9.9.1/24;
                address 10.9.8.1/24;
            }
        }
    }
}
vlans {
    USERS {
        vlan-id 10;
    }
    VOICE {
        vlan-id 20;
    }
    inactive: OLD {
        vlan-id 99;
    }
}
groups {
    LAB {
        interfaces {
            ge-0/0/9 {
                description "only a pattern";
            }
        }
    }
}
"""

NAMES = ["ge-0/0/0", "ge-0/0/0.0", "ge-0/0/1", "ge-0/0/1.0", "ge-0/0/2", "ge-0/0/2.0", "ge-0/0/3", "ge-0/0/3.0",
         "ge-0/0/4", "ge-0/0/4.0", "ge-0/0/5", "ge-0/0/5.0", "ge-0/0/6", "ge-0/0/6.0", "ge-0/0/7", "ge-0/0/7.0",
         "ge-0/0/11", "ge-0/0/11.0", "ge-0/0/12", "ge-0/0/12.0", "ae0", "ae0.0", "irb", "irb.100", "lo0", "lo0.0",
         "et-0/0/48:1", "xe-0/1/0", "xe-0/1/0.0"]

# Written by hand in the set form: the lines of one interface are not side by side.
SET = """\
set system host-name core1
set interfaces ge-0/0/0 unit 100 vlan-id 100
set interfaces ge-0/0/1 description "to edge1"
set interfaces ge-0/0/0 unit 100 family inet address 10.0.100.1/24
set interfaces ge-0/0/0 description wan
set interfaces ge-0/0/0 vlan-tagging
set interfaces ge-0/0/0 unit 200 family inet address 10.0.200.1/24
deactivate interfaces ge-0/0/0 unit 200
set interfaces ge-0/0/1 unit 0 family ethernet-switching interface-mode trunk
set interfaces ge-0/0/1 unit 0 family ethernet-switching vlan members v10
set interfaces ge-0/0/1 unit 0 family ethernet-switching vlan members v20
set vlans v10 vlan-id 10
set vlans v20 vlan-id 20
"""


def _cfg(tmp_path: Path, text: str) -> Config:
    p = tmp_path / "x.cfg"
    p.write_text(text, encoding="utf-8")
    return load_config(str(p), platform="junos")


# --- Intf.exact --------------------------------------------------------------------------------

@pytest.mark.parametrize("text, kind, numbers", [
    ("ge-0/0/0", "ge-", (0, 0, 0)), ("xe-0/1/0", "xe-", (0, 1, 0)), ("ae0", "ae", (0,)), ("fxp0", "fxp", (0,)),
    ("irb.100", "irb", (100,)), ("vlan.10", "vlan", (10,)), ("lo0.0", "lo", (0, 0)), ("lo0", "lo", (0,)),
    ("et-0/0/48:1", "et-", (0, 0, 48, 1)), ("ge-0/0/0.100", "ge-", (0, 0, 0, 100)), ("irb", "irb", ()),
])
def test_exact_keeps_the_name(text: str, kind: str, numbers: tuple[int, ...]) -> None:
    i = Intf.exact(text)
    assert str(i) == i.short == i.long == text
    assert i.kind == kind and i.numbers == numbers


def test_exact_lo0_stays_lo0_and_intf_is_unchanged() -> None:
    assert Intf.exact("lo0").long == "lo0"
    assert Intf("lo0").long == "Loopback0" and Intf("Gi1/0/24").long == "GigabitEthernet1/0/24"
    with pytest.raises(ValueError):
        Intf("irb.100")  # Intf itself still refuses it


@pytest.mark.parametrize("text", ["", " ", "0/0/0", "ge-0/0/0.", "irb.", "ge-0/0/0.1.2", "ge 0/0/0", "ge-0/0/0/",
                                  "ge-0//0", "x.y", ".100", "ge-0/0/0;", "ge_0", "ge-0/0/0.x"])
def test_exact_refuses(text: str) -> None:
    with pytest.raises(ValueError, match="is not an interface name"):
        Intf.exact(text)


def test_exact_compares_like_intf() -> None:
    a, b, c = Intf.exact("ge-0/0/10"), Intf.exact("ge-0/0/2"), Intf.exact("ge-0/0/2.0")
    assert sorted([a, c, b]) == [b, c, a] and b < a and a > c
    assert Intf.exact("ge-0/0/0") == Intf("ge-0/0/0") and hash(Intf.exact("ge-0/0/0")) == hash(Intf("ge-0/0/0"))
    assert Intf.exact("lo0") != Intf("lo0")  # one is kept as written, the other is the IOS Loopback0
    assert len({Intf.exact("ae0"), Intf.exact("ae0")}) == 1 and Intf.exact("ae0") != "ae0"


# --- cfg.interfaces ------------------------------------------------------------------------------

@pytest.mark.parametrize("form", ["braces", "set"])
def test_interfaces_both_forms(tmp_path: Path, form: str) -> None:
    text = BRACES if form == "braces" else "\n".join(junos.set_lines(BRACES)) + "\n"
    cfg = _cfg(tmp_path, text)
    ifs = cfg.interfaces
    assert [str(i.name) for i in ifs] == NAMES
    by = {str(i.name): i for i in ifs}
    assert all(isinstance(i, InterfaceConfig) and isinstance(i, Section) for i in ifs)

    top, unit = by["ge-0/0/0"], by["ge-0/0/0.0"]
    assert top.description == "Uplink to core1" and top.address is None and top.mode == "" and not top.shutdown
    assert unit.address == IfAddr("192.0.2.1/30") and unit.mode == "routed" and unit.description == ""
    assert unit.access_vlan is None and unit.trunk_vlans is None

    assert by["ge-0/0/1"].shutdown and by["ge-0/0/1"].mode == "" and by["ge-0/0/1"].description == ""
    a = by["ge-0/0/1.0"]
    assert a.shutdown and a.description == "access port" and a.mode == "access" and a.access_vlan == 10
    assert a.trunk_vlans is None

    t = by["ge-0/0/2.0"]
    assert t.mode == "trunk" and t.trunk_vlans == VlanSet("10,20,100-110,300") and t.access_vlan is None
    assert by["ge-0/0/3.0"].mode == "trunk" and by["ge-0/0/3.0"].trunk_vlans is None  # port-mode; a name not found
    assert by["ge-0/0/4.0"].mode == "access" and by["ge-0/0/4.0"].access_vlan is None  # the Junos default
    assert by["ge-0/0/5.0"].trunk_vlans == VlanSet("1-4094")
    assert by["ge-0/0/6.0"].mode == "trunk" and by["ge-0/0/6.0"].trunk_vlans is None  # no members
    assert by["ge-0/0/7.0"].mode == "access" and by["ge-0/0/7.0"].access_vlan is None  # two members
    o = by["ge-0/0/11.0"]
    assert o.mode == "access" and o.access_vlan is None and o.shutdown and not by["ge-0/0/11"].shutdown
    bad = by["ge-0/0/12.0"]  # a value that cannot be read leaves its field empty
    assert bad.address is None and bad.has("family inet address")

    assert by["ae0.0"].address == IfAddr("198.51.100.1/31") and by["ae0.0"].mode == "routed"
    assert by["irb.100"].address == IfAddr("10.1.100.1/24") and by["irb"].address is None
    assert by["lo0.0"].address == IfAddr("203.0.113.1/32") and by["lo0"].name.long == "lo0"
    assert by["et-0/0/48:1"].description == "core"
    assert by["xe-0/1/0.0"].address == IfAddr("10.9.8.1/24")  # the switched-off address does not count
    assert "ge-0/0/8" not in by and "ge-0/0/9" not in by and "interface-range" not in by

    assert top.line == "interfaces ge-0/0/0" and unit.line == "interfaces ge-0/0/0 unit 0"
    assert unit.lines == ["family inet address 192.0.2.1/30", "family inet address 192.0.2.5/30"]
    assert by["ge-0/0/1"].lines == ["disable", 'unit 0 description "access port"',
                                    "unit 0 family ethernet-switching interface-mode access",
                                    "unit 0 family ethernet-switching vlan members USERS"]
    assert top.find("address") == ['unit 0 family inet address 192.0.2.1/30', 'unit 0 family inet address 192.0.2.5/30']
    assert top.has("unit 0") and not top.has("disable")
    (s,) = top.section("unit 0")
    assert s.line == "unit 0" and s.lines[0] == "family inet address 192.0.2.1/30"


def test_interfaces_set_form_by_hand(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, SET)
    ifs = cfg.interfaces
    assert [str(i.name) for i in ifs] == ["ge-0/0/0", "ge-0/0/0.100", "ge-0/0/1", "ge-0/0/1.0"]  # unit 200 is off
    g0, u100, g1, u0 = ifs
    assert g0.description == "wan" and g0.lines == ["unit 100 vlan-id 100", "unit 100 family inet address 10.0.100.1/24",
                                                    "description wan", "vlan-tagging"]
    assert u100.line == "interfaces ge-0/0/0 unit 100" and u100.lines == ["vlan-id 100", "family inet address 10.0.100.1/24"]
    assert u100.address == IfAddr("10.0.100.1/24") and u100.mode == "routed"
    assert g1.description == "to edge1" and u0.mode == "trunk" and u0.trunk_vlans == VlanSet("10,20")
    assert cfg.warnings == []


def test_warnings_name_interface_range(tmp_path: Path) -> None:
    w = _cfg(tmp_path, BRACES).warnings
    assert len(w) == 1 and "interface-range" in w[0] and "apply-groups" not in w[0]
    both = _cfg(tmp_path, BRACES.replace("version 21.4R3-S5;", "version 21.4R3-S5;\napply-groups LAB;")).warnings
    assert len(both) == 2 and "apply-groups" in both[0] and "interface-range" in both[1]
    off = BRACES.replace("    interface-range ACCESS {", "    inactive: interface-range ACCESS {")
    assert _cfg(tmp_path, off).warnings == []
    assert junos.warnings("set interfaces ge-0/0/0 description x\n") == []


def test_ios_interfaces_unchanged(tmp_path: Path) -> None:
    p = tmp_path / "r.cfg"
    p.write_text("hostname r1\ninterface Loopback0\n ip address 10.0.0.1 255.255.255.255\n", encoding="utf-8")
    (i,) = load_config(str(p)).interfaces
    assert str(i.name) == "Lo0" and i.name.long == "Loopback0" and i.mode == "routed"


# --- the wiring: sessions, backup, audit ------------------------------------------------------------

class FakeConn:
    made: list[dict[str, Any]] = []
    last: FakeConn
    answers: dict[str, str] = {}

    def __init__(self, **kw: Any) -> None:
        FakeConn.made.append(kw)
        self.calls: list[str] = []
        FakeConn.last = self

    def enable(self) -> None:
        self.calls.append("enable")

    def send_command(self, command: str) -> str:
        self.calls.append(command)
        return FakeConn.answers.get(command, f"output of {command}\n")

    def disconnect(self) -> None:
        self.calls.append("disconnect")


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_ASKED", {})
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    monkeypatch.setattr(netmiko, "ConnectHandler", FakeConn)
    monkeypatch.setattr(FakeConn, "made", [])
    monkeypatch.setattr(FakeConn, "answers", {})
    monkeypatch.setattr(keyring, "get_password", lambda service, profile: None)
    monkeypatch.setattr(device, "_login", lambda d, ask=True: ("ops", Secret("pw-in-test"), None))
    monkeypatch.setattr("bogolang.audit._RULES", [])
    return tmp_path


def _sent() -> list[str]:
    """What the one session sent to the device."""
    assert len(FakeConn.made) == 1
    return [c for c in FakeConn.last.calls if c != "disconnect"]


def test_session_on_junos(live: Path) -> None:
    with ssh(EDGE) as s:
        assert s.show("route").command == "show route"
        assert s.run("ping 192.0.2.1").command == "ping 192.0.2.1 count 5"
        with pytest.raises(PermissionError, match="accepts on Junos only"):
            s.run("request system reboot")
    assert FakeConn.made[0]["device_type"] == "juniper_junos"
    assert _sent() == ["show route", "ping 192.0.2.1 count 5"]
    rec = device.record()
    assert [(e.command, e.ok) for e in rec] == [("show route", True), ("ping 192.0.2.1 count 5", True),
                                                ("request system reboot", False)]
    assert "was refused" in rec[2].error


def test_netmiko_juniper_keeps_the_ios_rule(live: Path) -> None:
    other = Device(name="core1", ip=IP("10.0.0.2"), platform="netmiko:juniper_junos")
    with ssh(other) as s:
        assert s.run("ping 192.0.2.1").command == "ping 192.0.2.1"  # no count added
        with pytest.raises(PermissionError, match="accepts only commands"):
            s.run("request system reboot")
    assert _sent() == ["ping 192.0.2.1"]


def test_backup_on_junos(live: Path) -> None:
    FakeConn.answers = {"show configuration": BRACES}
    cfg = backup(EDGE)
    assert _sent() == ["show configuration"] and cfg.hostname == "edge1" and cfg.text == BRACES
    assert len(cfg.interfaces) == len(NAMES)


def test_audit_live_reads_inheritance(live: Path) -> None:
    FakeConn.answers = {"show configuration | display inheritance no-comments":
                        BRACES.replace("version 21.4R3-S5;", "version 21.4R3-S5;\napply-groups LAB;")}

    def ssh_on(d: Device, config: Config, show: Any) -> None:
        __bogo_expect__(config.has("system services ssh"), "ssh is off")

    __bogo_add_rule__(ssh_on, "ssh")
    result = audit([EDGE])
    assert _sent() == ["show configuration | display inheritance no-comments"]
    assert [(r.passed, r.detail) for r in result.rows] == [(True, "")]  # no warning: the device gave the result


def test_audit_saved_files(live: Path) -> None:
    folder = live / "configs"
    folder.mkdir()
    (folder / "edge1.cfg").write_text("set system host-name edge1\nset apply-groups LAB\n"
                                      "set groups LAB system services ssh\n", encoding="utf-8")
    (folder / "core1.cfg").write_text("set system host-name core1\nset system services ssh\n", encoding="utf-8")
    core = Device(name="core1", ip=IP("10.0.0.2"), platform="junos")

    def ssh_on(d: Device, config: Config, show: Any) -> None:
        __bogo_expect__(config.has("system services ssh"), "ssh is off")

    def named(d: Device, config: Config, show: Any) -> None:
        __bogo_expect__(config.hostname != "", "no host name")

    __bogo_add_rule__(ssh_on, "ssh")
    __bogo_add_rule__(named, "named")
    rows = audit([EDGE, core], configs=str(folder)).rows
    assert FakeConn.made == []
    assert [(r.device, r.rule, r.passed) for r in rows] == [("edge1", "ssh", False), ("edge1", "named", True),
                                                             ("core1", "ssh", True), ("core1", "named", True)]
    assert rows[0].detail.startswith("ssh is off ") and "apply-groups" in rows[0].detail
    assert "apply-groups" in rows[1].detail  # a passed row carries it too
    assert rows[2].detail == "" and rows[3].detail == ""


@pytest.mark.parametrize("call, command", [  # built now (DESIGN.md 30.3): an answer that is not XML is an error
    (routes, "show route active-path | display xml"),
    (snapshot, "show route active-path | display xml"),
    (neighbors, "show lldp neighbors detail | display xml"),
])
def test_readers_send_the_xml_command_and_refuse_a_text_answer(live: Path, call: Any, command: str) -> None:
    with pytest.raises(RuntimeError, match=r"^edge1 did not answer"):
        call(EDGE)
    assert _sent() == [command]


def test_change_block_is_let_in_and_opens_no_session_by_itself(live: Path) -> None:
    __bogo_change__(EDGE, None)  # DESIGN.md 30.6; its own tests are in test_junos_change_independent.py
    assert FakeConn.made == []


def test_inventory_words(tmp_path: Path) -> None:
    (tmp_path / "d.csv").write_text("name,ip,platform\nedge1,10.0.0.1,juniper_junos\ncore1,10.0.0.2,juniper\n",
                                    encoding="utf-8")
    assert [d.platform for d in inventory(str(tmp_path / "d.csv"))] == ["junos", "junos"]


# --- a program ------------------------------------------------------------------------------------

def test_program_types_the_junos_attributes(tmp_path: Path) -> None:
    (tmp_path / "edge1.cfg").write_text(BRACES, encoding="utf-8")
    p = build_and_run(tmp_path, {"main.bogo": in_main("""\
        cfg = load_config("edge1.cfg", platform="junos")
        print(cfg.hostname)
        print(cfg.has("system services ssh"))
        print(len(cfg.set_lines))
        print(",".join(cfg.inactive))
        print(len(cfg.warnings))
        for i in cfg.interfaces:
            if i.mode == "trunk" and i.trunk_vlans is not None:
                print(str(i.name) + " " + str(i.trunk_vlans))
        """, top="from bogolang.confobj import load_config\n")})
    assert p.returncode == 0, p.stderr
    out = p.stdout.splitlines()
    assert out[:2] == ["edge1", "True"] and int(out[2]) == len(junos.set_lines(BRACES))
    assert out[3] == ",".join(junos.inactive(BRACES)) and out[4] == "1"
    assert out[5:] == ["ge-0/0/2.0 10,20,100-110,300", "ge-0/0/5.0 1-4094"]


def test_logs_on_junos_sends_show_log_messages(live: Path) -> None:  # built now (DESIGN.md 30.3)
    from bogolang.logs import logs
    FakeConn.answers = {"show log messages | no-more": "error: could not open 'messages': Permission denied\n"}
    with pytest.raises(RuntimeError, match="Permission denied"):
        logs(EDGE)
    assert _sent() == ["show log messages | no-more"]


# --- the configuration of a real Junos 26.2 (a virtual switch), cleaned of its addresses ----------------

_REAL = Path(__file__).parent / "junos_real"


def test_real_configuration_reads_the_same_from_both_forms_but_for_one_known_line() -> None:
    from bogolang import junos
    braces = (_REAL / "show_configuration.txt").read_text(encoding="utf-8")
    device_set = (_REAL / "show_configuration_display_set.txt").read_text(encoding="utf-8")
    mine, theirs = junos.set_lines(braces), junos.set_lines(device_set)
    # DESIGN.md 35: one line of braces with two options is two set lines on the device
    assert [x for x in mine if x not in theirs] == ["set system processes dhcp-service traceoptions file dhcp_logfile size 10m"]
    assert [x for x in theirs if x not in mine] == ["set system processes dhcp-service traceoptions file dhcp_logfile",
                                                    "set system processes dhcp-service traceoptions file size 10m"]
    # a secret the device hides is a statement with no value, in both forms
    assert "set system root-authentication encrypted-password" in mine and "set system root-authentication encrypted-password" in theirs


def test_real_configuration_warns_that_secrets_are_hidden_and_gives_its_interfaces() -> None:
    from bogolang.confobj import load_config
    cfg = load_config(str(_REAL / "show_configuration.txt"), platform="junos")
    assert len(cfg.warnings) == 1 and "SECRET-DATA" in cfg.warnings[0]
    assert cfg.hostname == "" and cfg.device.name == "show_configuration"  # this switch has no host-name
    assert [(str(i.name), str(i.address) if i.address else "", i.mode) for i in cfg.interfaces] == \
        [("fxp0", "", ""), ("fxp0.0", "192.0.2.14/24", "routed")]
    assert cfg.has("protocols lldp interface all") and cfg.find("next-hop") == ["routing-options static route 0.0.0.0/0 next-hop 192.0.2.1"]


def test_no_more_is_an_accepted_pipe_on_junos() -> None:  # DESIGN.md 35.4
    from bogolang.device import _check
    _check("show log messages | last 200 | no-more", "junos")
    with pytest.raises(PermissionError):
        _check("show version | no-more | save /var/tmp/a", "junos")


def test_a_line_the_device_refuses_is_a_failure_in_the_run_record(monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen in the trial on a real switch: the refused line stood in the record as a success."""
    from bogolang import device
    from bogolang.change import ChangeError
    from bogolang.device import Device, Session
    from bogolang.net import IP

    class Fake:
        def send(self, command: str) -> str:
            return "version 26.2R1.7;"

        def config(self, lines: list[str], enter: str) -> str:
            return ""

        def step(self, command: str) -> str:
            if "descriptionn" in command:
                return "                      ^\nsyntax error.\n[edit]\nbogo@edge1# "
            return "configuration check succeeds\ncommit complete" if command.startswith("commit") else ""

        def close(self) -> None:
            pass

    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setenv("BOGO_REPLAY", "x")  # no backup file is written
    monkeypatch.delenv("BOGO_DRY", raising=False)
    s = Session(Device(name="edge1", ip=IP("192.0.2.1"), platform="junos"), Fake())
    with pytest.raises(ChangeError, match="refused the line"):
        with __bogo_change__(s, None) as c:
            c.section("apply")
            c.line("set interfaces ge-0/0/6 descriptionn x")
            c.section("rollback")
            c.line("rollback 1")
    bad = [e for e in device._RECORD if "descriptionn" in e.command]
    assert len(bad) == 1 and bad[0].ok is False and "refused" in bad[0].error


def test_dry_run_shows_the_commit_lines_of_the_timer(monkeypatch: pytest.MonkeyPatch,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    """DESIGN.md 81.2 point 5. On Junos every change has the timer: 10 minutes with no revert_after."""
    from bogolang.units import Duration

    monkeypatch.setenv("BOGO_DRY", "1")
    for timer, minutes in ((Duration(2, "min"), 2), (None, 10)):
        with __bogo_change__(EDGE, timer) as c:
            c.section("apply")
            c.line("set system ntp server 192.0.2.123")
            c.section("rollback")
            c.line("rollback 1")
        assert capsys.readouterr().out.splitlines() == [
            "DRY RUN: change on edge1. Nothing is sent.",
            "  apply:", "    set system ntp server 192.0.2.123",
            f'    commit confirmed {minutes} comment "bogolang <UTC time>"',
            "  confirm:", "    commit",
            "  rollback:", "    rollback 1"]


def test_table_that_the_layout_cannot_read() -> None:
    """DESIGN.md 81.6 point 10: Bogolang's ValueError, not the template package's own error."""
    from bogolang.device import Output

    text = ("Hostname: sw1\nModel: ex9214\nFamily: junos\nJunos: 26.2R1.7\n"
            "JUNOS OS Kernel 64-bit  [20260518.25fe30f_builder_bsd15_262]\n")
    out = Output(text, "show version", EDGE)
    with pytest.raises(ValueError, match=r"^The known layout for 'show version' on platform junos cannot read "
                                         r"this answer\. \.text and \.lines hold the raw output\.$") as e:
        out.table()
    assert e.value.__cause__ is None and out.text == text and len(out.lines) == 5


def test_refused_read_on_junos(live: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """DESIGN.md 81.2 point 1, with the words of Junos."""
    FakeConn.answers["show foo"] = "                  ^\nsyntax error, expecting <command>.\n"
    FakeConn.answers["show log messages"] = "Nov 16 03:00:00 edge1 mgd: syntax error, expecting <command>.\n"
    with ssh(EDGE) as s:
        s.show("foo")
        s.show("log messages")  # the same words inside a log line are data
    bad, good = device.record()
    assert (bad.ok, bad.error) == (False, "syntax error, expecting <command>.") and good.ok
    assert capsys.readouterr().err.count("warning:") == 1


# --- DESIGN.md 75.1: the session lost while `commit confirmed` is sent ---------------------------

LOST = ("The change on edge1 is not confirmed: the session failed while the commit was sent ({why}). "
        "The device may have made the commit. If it did, its own timer of 5 minute(s) takes the change back by "
        "itself. The change may still be active until then: commit nothing on this device until UNTIL. Check the device.")


class _CommitFake:
    """A healthy Junos but for `commit confirmed`, which raises `lost`, and `exit`, which may fail too."""

    def __init__(self, lost: BaseException | None, answer: str = "commit complete", exit_fails: bool = False) -> None:
        self.lost, self.answer, self.exit_fails, self.sent = lost, answer, exit_fails, []

    def send(self, command: str) -> str:
        return "version 26.2R1.7;"

    def config(self, lines: list[str], enter: str) -> str:
        return ""

    def step(self, command: str) -> str:
        self.sent.append(command)
        if command.startswith("commit confirmed"):
            if self.lost is not None:
                raise self.lost
            return self.answer
        if command == "exit configuration-mode" and self.exit_fails and len(self.sent) > 3:
            raise OSError("the socket is closed")
        return "configuration check succeeds" if command == "commit check" else ""

    def close(self) -> None:
        pass


def _commit_run(monkeypatch: pytest.MonkeyPatch, fake: _CommitFake) -> None:
    from bogolang.device import Session
    from bogolang.units import Duration

    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setenv("BOGO_REPLAY", "x")  # no backup file is written
    monkeypatch.delenv("BOGO_DRY", raising=False)
    s = Session(Device(name="edge1", ip=IP("192.0.2.1"), platform="junos"), fake)
    with __bogo_change__(s, Duration(300, "s")) as c:
        c.section("apply")
        c.line("set system ntp server 192.0.2.123")
        c.section("rollback")
        c.line("rollback 1")


def _commit_line() -> Any:
    (line,) = [e for e in device._RECORD if e.command.startswith("[commit] commit confirmed 5 ")]
    return line


def test_session_lost_during_the_commit_says_it_may_be_made(monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang.change import ChangeError

    fake = _CommitFake(OSError("the socket is closed"), exit_fails=True)
    with pytest.raises(ChangeError) as e:
        _commit_run(monkeypatch, fake)
    assert until(str(e.value)) == LOST.format(why="the socket is closed")  # the failed exit hides nothing
    assert e.value.rolled_back is False and e.value.device == "edge1"
    assert "Nothing was applied" not in str(e.value)
    line = _commit_line()
    assert line.ok is False and line.error == "the socket is closed"
    assert "exit configuration-mode" in fake.sent[fake.sent.index(next(x for x in fake.sent
                                                                       if x.startswith("commit confirmed"))):]


def test_stop_during_the_commit_writes_the_sentence_and_goes_on(monkeypatch: pytest.MonkeyPatch,
                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(KeyboardInterrupt):
        _commit_run(monkeypatch, _CommitFake(KeyboardInterrupt()))
    err = until(capsys.readouterr().err).splitlines()
    assert LOST.format(why="KeyboardInterrupt").replace("the session failed", "the program was stopped") in err
    line = _commit_line()
    assert line.ok is False and "KeyboardInterrupt" in line.error


def test_an_answer_without_commit_complete_is_not_a_lost_session(monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang.change import ChangeError

    with pytest.raises(ChangeError, match="the device did not complete the commit. Nothing was applied"):
        _commit_run(monkeypatch, _CommitFake(None, answer="error: commit failed"))
