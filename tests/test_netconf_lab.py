"""The masked NETCONF answers of one virtual Junos switch (tests/netconf_lab, DESIGN.md 91.21, subsection 27),
read under replay. No socket. What is expected here is what stands in those files."""

from __future__ import annotations

from pathlib import Path

import pytest

from bogolang import netconf as nc
from bogolang.device import Device
from bogolang.net import IP
from bogolang.netconf import NetconfSession, netconf

LAB = Path(__file__).resolve().parent / "netconf_lab"


@pytest.fixture
def s(monkeypatch: pytest.MonkeyPatch) -> NetconfSession:
    monkeypatch.setenv("BOGO_REPLAY", str(LAB))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    return netconf(Device(name="sw1", ip=IP("203.0.113.14"), platform="junos"))


def test_the_files_keep_their_bytes() -> None:
    found = [p for p in LAB.rglob("*") if p.suffix in (".xml", ".txt")]
    assert len(found) == 8 and all(b"\r" not in p.read_bytes() for p in found)


def test_the_hello_has_base_10_only_and_no_library(s: NetconfSession) -> None:
    caps = s.capabilities
    assert len(caps) == 15 and caps[0] == "urn:ietf:params:netconf:base:1.0"
    assert not any("base:1.1" in c or "yang-library" in c for c in caps)
    assert nc._base(caps) is False  # the end mark, no chunks


def test_a_module_the_hello_does_not_name(s: NetconfSession) -> None:
    with pytest.raises(LookupError, match="does not name the module 'ietf-interfaces' in its hello"):
        s.get("ietf-interfaces:interfaces")


def test_the_comments_before_the_hello_are_read_past(s: NetconfSession) -> None:
    raw = (LAB / "hello-as-sent.txt").read_bytes()
    assert raw.count(b"<!--") == 2 and raw.startswith(b"<!--") and raw.endswith(b"\n]]>]]>\n")
    parts = [raw[i:i + 100] for i in range(0, len(raw), 100)]
    text, root = nc._parse(nc._Frames(lambda _: parts.pop(0)).marked())
    assert text.startswith("<!--")
    assert nc._capabilities(root) == s.capabilities


def test_the_interfaces(s: NetconfSession) -> None:
    r = s.get_config("configuration/interfaces")
    assert 'xmlns="http://xml.juniper.net/xnm/1.1/xnm"' in r.text
    names = ["ge-0/0/0", "ge-0/0/1", "ge-0/0/2", "ge-0/0/9", "fxp0", "irb", "lo0"]
    rows = r.rows("interface")
    assert r.values("interface/name") == [x["name"] for x in rows] == names
    assert rows[0]["description"] == "access port, users"
    assert rows[2].columns == ["name", "disable"] and rows[2]["disable"] == ""  # <disable/>
    assert r.values("interface/unit/family/inet/address/name") == [
        "192.0.2.1/30", "192.0.2.137/30", "203.0.113.14/24", "198.51.100.1/24", "192.0.2.129/32"]
    assert r.value("interface[name=irb]/unit[name=10]/mac") == "00:00:5e:00:53:01"
    assert r.values("interface[name=ge-0/0/1]/unit/family/ethernet-switching/vlan/members") == ["users", "voice", "30"]


def test_a_switched_off_statement_is_in_the_text_only(s: NetconfSession) -> None:
    r = s.get_config("configuration/protocols/router-advertisement")
    assert '<interface inactive="inactive">' in r.text and "<name>fxp0.0</name>" in r.text
    assert r.rows("interface") == [] and r.values("interface/name") == []
    with pytest.raises(LookupError):
        r.value("interface[name=fxp0.0]/name")


def test_the_whole_configuration(s: NetconfSession) -> None:
    r = s.get_config()
    assert r.value("configuration/version") == "26.2R1.7" and r.value("configuration/system/host-name") == "sw1"
    assert '<ntp inactive="inactive">' in r.text and r.values("configuration/system/ntp/server/name") == []
    # what a statement takes from a group is not written under it
    assert r.value("configuration/apply-groups") == "common"
    assert r.value("configuration/groups[name=common]/system/location/building") == "lab"
    assert r.values("configuration/system/location/building") == []


def test_empty_places(s: NetconfSession) -> None:
    r = s.get("configuration/system/services")
    assert "<database-status-information>\n</database-status-information>" in r.text
    assert r.value("netconf/ssh") == "" and r.value("ssh/root-login") == "allow"
    none = s.get_config("configuration/snmp")  # not configured: no error
    assert none.rows() == [] and none.values("community/name") == []


def test_a_refusal_of_the_switch_and_the_session_goes_on(s: NetconfSession) -> None:
    with pytest.raises(RuntimeError) as e:
        s.get_config("configuration/nosuchplace")
    assert str(e.value) == ("sw1 refused get-config of configuration/nosuchplace: operation-failed (protocol), "
                            "syntax error, expecting </configuration>.")
    assert s.get_config("configuration/interfaces").values("interface/name")[0] == "ge-0/0/0"
