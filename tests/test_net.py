"""Address types (DESIGN.md 4.4): bogolang/net.py."""
from __future__ import annotations

import ipaddress
import re
import textwrap
from pathlib import Path

import pytest
from mypy import api

from bogolang.net import IP, MAC, IfAddr, Intf, Net, VlanSet, summarize


def err(cls: type, text: str) -> str:
    with pytest.raises(ValueError) as e:
        cls(text)
    return str(e.value)


# IP

def test_ip_basics() -> None:
    a = IP("10.20.30.101")
    assert a.version == 4 and IP("2001:db8::1").version == 6
    assert str(a) == "10.20.30.101" and repr(a) == 'IP("10.20.30.101")'
    assert a == IP("10.20.30.101") and hash(a) == hash(IP("10.20.30.101"))
    assert a != "10.20.30.101"
    assert a.is_private and not IP("8.8.8.8").is_private
    assert a.to_python() == ipaddress.ip_address("10.20.30.101")


def test_ip_arithmetic_and_order() -> None:
    assert IP("10.0.0.255") + 1 == IP("10.0.1.0")
    assert IP("10.0.1.0") - 1 == IP("10.0.0.255")
    assert IP("2001:db8::1") + 1 == IP("2001:db8::2")
    assert IP("10.0.0.2") < IP("10.0.0.10") <= IP("10.0.0.10")
    assert IP("10.0.0.10") > IP("10.0.0.2") >= IP("10.0.0.2")
    assert sorted([IP("10.0.0.10"), IP("10.0.0.2")]) == [IP("10.0.0.2"), IP("10.0.0.10")]


def test_ip_errors() -> None:
    assert "255" in err(IP, "10.20.300.1")
    assert "Net" in err(IP, "10.20.30.0/24")
    assert "not a valid IP" in err(IP, "")
    with pytest.raises(ValueError, match="past the end"):
        IP("255.255.255.255") + 1
    with pytest.raises(ValueError, match="below the start"):
        IP("0.0.0.0") - 1
    with pytest.raises(TypeError, match="IPv6"):
        IP("10.0.0.1") < IP("::1")


# Net

def test_net_members() -> None:
    n = Net("10.20.30.0/24")
    assert str(n) == "10.20.30.0/24" and repr(n) == 'Net("10.20.30.0/24")'
    assert n.address == IP("10.20.30.0") and n.prefix == 24 and n.size == 256
    assert n.mask == IP("255.255.255.0") and n.wildcard == IP("0.0.0.255")
    assert n.broadcast == IP("10.20.30.255")
    assert n == Net("10.20.30.0/24") and len({n, Net("10.20.30.0/24")}) == 1
    assert n.to_python() == ipaddress.ip_network("10.20.30.0/24")
    assert Net("2001:db8::/32").size == 2 ** 96


def test_net_hosts_is_lazy() -> None:
    h = Net("10.0.0.0/8").hosts
    assert next(h) == IP("10.0.0.1") and not isinstance(h, list)
    assert list(Net("10.0.0.0/30").hosts) == [IP("10.0.0.1"), IP("10.0.0.2")]


def test_net_split_and_overlaps() -> None:
    parts = Net("10.20.30.0/24").split(26)
    assert parts[1] == Net("10.20.30.64/26") and len(parts) == 4
    assert Net("10.0.0.0/8").overlaps(Net("10.1.0.0/16"))
    assert not Net("10.0.0.0/24").overlaps(Net("10.0.1.0/24"))
    assert not Net("10.0.0.0/8").overlaps(Net("2001:db8::/32"))
    assert "longer" in str(pytest.raises(ValueError, Net("10.0.0.0/24").split, 24).value)
    assert "longer" in str(pytest.raises(ValueError, Net("10.0.0.0/24").split, 33).value)
    assert "65536" in str(pytest.raises(ValueError, Net("10.0.0.0/8").split, 25).value)
    assert len(Net("10.0.0.0/8").split(24)) == 65536


def test_net_contains() -> None:
    n = Net("10.20.30.0/24")
    assert IP("10.20.30.101") in n and IP("10.20.31.1") not in n
    assert Net("10.20.30.64/26") in n and Net("10.20.0.0/16") not in n
    assert IP("::1") not in n and Net("2001:db8::/32") not in n
    assert "10.20.30.1" not in n  # type: ignore[operator]  # wrong type is refused statically, False at run time


def test_net_errors() -> None:
    m = err(Net, "10.20.30.101/24")
    assert "10.20.30.0/24" in m and "IfAddr" in m
    assert "prefix" in err(Net, "10.20.30.0")
    assert "33" in err(Net, "10.0.0.0/33")
    assert "not a subnet" in err(Net, "2001:db8::1/32") and "2001:db8::/32" in err(Net, "2001:db8::1/32")


# IfAddr

def test_ifaddr() -> None:
    i = IfAddr("10.20.30.101/24")
    assert i.ip == IP("10.20.30.101") and i.net == Net("10.20.30.0/24") and i.prefix == 24
    assert str(i) == "10.20.30.101/24" and repr(i) == 'IfAddr("10.20.30.101/24")'
    assert i == IfAddr("10.20.30.101/24") and hash(i) == hash(IfAddr("10.20.30.101/24"))
    assert IfAddr("2001:db8::1/64").net == Net("2001:db8::/64")
    assert "prefix" in err(IfAddr, "10.20.30.101")
    assert "300" in err(IfAddr, "10.20.300.1/24")


# MAC

def test_mac_forms_are_equal() -> None:
    a = MAC("00:1a:2b:3c:4d:5e")
    assert a == MAC("00-1A-2B-3C-4D-5E") == MAC("001a.2b3c.4d5e")
    assert hash(a) == hash(MAC("001A.2B3C.4D5E"))
    assert str(MAC("001a.2b3c.4d5e")) == "00:1a:2b:3c:4d:5e"
    assert a.cisco == "001a.2b3c.4d5e" and a.oui == "00:1a:2b"
    assert repr(a) == 'MAC("00:1a:2b:3c:4d:5e")'


def test_mac_errors() -> None:
    assert "10 hex digits" in err(MAC, "00:1a:2b:3c:4d")
    assert "001a.2b3c.4d5e" in err(MAC, "00:1a-2b:3c:4d:5e")  # mixed separators
    assert "not a MAC" in err(MAC, "00:1a:2b:3c:4d:5g")


# Intf

def test_intf_short_and_long() -> None:
    a = Intf("Gi1/0/24")
    assert a == Intf("GigabitEthernet1/0/24") == Intf("gigabitethernet 1/0/24") == Intf("Gig1/0/24")
    assert hash(a) == hash(Intf("GigabitEthernet1/0/24"))
    assert a.short == "Gi1/0/24" and a.long == "GigabitEthernet1/0/24" and a.kind == "GigabitEthernet"
    assert a.numbers == (1, 0, 24) and str(a) == "Gi1/0/24" and repr(a) == 'Intf("Gi1/0/24")'
    assert Intf("Gi0/0/1.100").numbers == (0, 0, 1, 100)
    assert Intf("Port-channel1") == Intf("po1") and Intf("Vlan10").short == "Vl10"
    assert Intf("Te1/1/1").long == "TenGigabitEthernet1/1/1"
    assert Intf("Twe1/0/1").kind == "TwentyFiveGigE" and Intf("Tw1/0/1").kind == "TwoGigabitEthernet"
    assert Intf("Mgmt0").long == "Management0" and Intf("Eth1/1").kind == "Ethernet"


def test_intf_unknown_kind_kept() -> None:
    a = Intf("Cellular0/1/0")
    assert a.kind == "Cellular" and a.short == "Cellular0/1/0" and a.long == "Cellular0/1/0"
    assert a == Intf("cellular0/1/0")


def test_intf_port_is_not_a_port_channel() -> None:
    """DESIGN.md 81.2 point 3: only a port channel name is shortened to Po."""
    for text in ("Port-channel1", "port-channel 1", "Po1", "Port-ch1"):
        assert Intf(text).short == "Po1", text
    p = Intf("Port 1")
    assert p.short == p.long == str(p) == "Port 1" and p.kind == "Port" and p.numbers == (1,)
    assert Intf("Port1").short == "Port1" and Intf("Port1").kind == "Port"


def test_intf_order() -> None:
    names = ["Gi1/0/10", "Gi1/0/2", "Fa0/1", "GigabitEthernet1/0/3"]
    assert [str(i) for i in sorted(Intf(n) for n in names)] == ["Fa0/1", "Gi1/0/2", "Gi1/0/3", "Gi1/0/10"]
    assert Intf("Gi1/0/2") < Intf("Gi1/0/10") <= Intf("Gi1/0/10")
    assert Intf("Gi1/0/10") > Intf("Gi1/0/2") >= Intf("Gi1/0/2")


def test_intf_errors() -> None:
    assert "not an interface" in err(Intf, "")
    assert "Gi1/0/24" in err(Intf, "1/0/24")
    assert "not an interface" in err(Intf, "Gi1/0/x")


# VlanSet

def test_vlanset() -> None:
    v = VlanSet("10-20,30")
    assert 30 in v and 15 in v and 21 not in v and len(v) == 12
    assert list(VlanSet("30,10-12")) == [10, 11, 12, 30]
    assert str(VlanSet("30, 12,10-11")) == "10-12,30" and repr(v) == 'VlanSet("10-20,30")'
    assert v + VlanSet("21-29") == VlanSet("10-30")
    assert v - VlanSet("11-19") == VlanSet("10,20,30")
    assert v == VlanSet("10-20,30") and hash(v) == hash(VlanSet("30,10-20"))
    assert len(VlanSet("")) == 0 and str(VlanSet("")) == ""
    assert len(VlanSet("1-4094")) == 4094


def test_vlanset_errors() -> None:
    assert "4094" in err(VlanSet, "4095")
    assert "4094" in err(VlanSet, "0")
    assert "Write 10-20" in err(VlanSet, "20-10")
    assert "not a VLAN" in err(VlanSet, "10,abc")
    assert "not a VLAN" in err(VlanSet, "10,,20")


# summarize

def test_summarize() -> None:
    got = summarize([Net("10.0.1.0/24"), Net("10.0.0.0/24"), Net("10.0.2.0/23"), Net("10.0.0.128/25")])
    assert got == [Net("10.0.0.0/22")]
    assert summarize([Net("2001:db8::/33"), Net("2001:db8:8000::/33")]) == [Net("2001:db8::/32")]
    assert summarize([]) == []
    with pytest.raises(ValueError, match="IPv4 and IPv6"):
        summarize([Net("10.0.0.0/24"), Net("2001:db8::/32")])


# Static checks: the type checker refuses wrong uses.

HEAD = "from bogolang.net import IP, MAC, IfAddr, Intf, Net, VlanSet, summarize\n"

WRONG = [
    'IP("10.0.0.1") + IP("10.0.0.2")',
    'Net("10.0.0.0/24") + 1',
    'MAC("00:1a:2b:3c:4d:5e") < MAC("00:1a:2b:3c:4d:5f")',
    'IP("10.0.0.1") < Net("10.0.0.0/24")',
    'Intf("Gi1/0/1") < "Gi1/0/2"',
    '"x" in Net("10.0.0.0/24")',
    'VlanSet("10") + 5',
    'IP(5)',
    'summarize([IP("10.0.0.1")])',
    'x: str = IP("10.0.0.1").version',
    'IfAddr("10.0.0.1/24") + 1',
]

RIGHT = [
    'a: IP = IP("10.0.0.1") + 1 - 2',
    'b: bool = IP("10.0.0.1") < IP("10.0.0.2")',
    'c: bool = IP("10.0.0.1") in Net("10.0.0.0/24")',
    'd: bool = Net("10.0.0.0/25") in Net("10.0.0.0/24")',
    'e: list[Net] = Net("10.0.0.0/24").split(26)',
    'f: int = Net("10.0.0.0/24").size',
    'g: VlanSet = VlanSet("10") + VlanSet("20") - VlanSet("10")',
    'h: bool = 10 in VlanSet("10")',
    'i: bool = Intf("Gi1/0/1") < Intf("Gi1/0/2")',
    'j: list[Net] = summarize([Net("10.0.0.0/24")])',
    'k: tuple[int, ...] = Intf("Gi1/0/1").numbers',
    'l: IP = IfAddr("10.0.0.1/24").ip',
    'm: str = MAC("001a.2b3c.4d5e").cisco',
    'n: list[IP] = list(Net("10.0.0.0/30").hosts)',
]


def check(path: Path, lines: list[str], cache: Path) -> tuple[str, int]:
    path.write_text(HEAD + "\n".join(lines) + "\n", encoding="utf-8")
    out, _, code = api.run(["--strict", "--no-error-summary", "--cache-dir", str(cache), str(path)])
    return out, code


def test_type_checker_refuses_wrong_uses(tmp_path: Path) -> None:
    out, code = check(tmp_path / "wrong.py", WRONG, tmp_path / "c")
    assert code == 1
    flagged = {int(n) for n in re.findall(r"\.py:(\d+): error:", out)}
    assert flagged == set(range(2, 2 + len(WRONG))), textwrap.indent(out, "  ")

    out, code = check(tmp_path / "right.py", RIGHT, tmp_path / "c")
    assert code == 0, out


def test_an_operand_of_the_wrong_kind_is_refused_when_the_program_runs() -> None:
    # DESIGN.md 50: these gave errors about the inside of the types, such as "'Net' object has no attribute '_a'"
    from bogolang.net import Intf, VlanSet

    ip, net = IP("10.0.0.1"), Net("10.0.0.0/24")
    wrong = [
        (lambda: ip < net, "cannot use < between IP and Net"),
        (lambda: ip + ip, "cannot use + between IP and IP"),
        (lambda: ip + 1.5, "cannot use + between IP and float"),
        (lambda: ip - "1", "cannot use - between IP and str"),
        (lambda: Intf("Gi1/0/1") < "Gi1/0/2", "cannot use < between Intf and str"),
        (lambda: VlanSet("10") + ip, "cannot use + between VlanSet and IP"),
        (lambda: VlanSet("10") - 10, "cannot use - between VlanSet and int"),
    ]
    for line, words in wrong:
        with pytest.raises(TypeError) as e:
            line()  # type: ignore[no-untyped-call]
        assert str(e.value) == words
    assert ip + 1 == IP("10.0.0.2") and ip < IP("10.0.0.2") and ip != net
    assert "10.0.0.1" not in net and ip not in VlanSet("10")  # type: ignore[operator, comparison-overlap]  # "in" asks, it does not refuse
