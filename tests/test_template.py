"""Templates (DESIGN.md 21.3): bogolang/template.py."""
from __future__ import annotations

from pathlib import Path

import pytest

from bogolang.device import Device
from bogolang.net import IP, Net, VlanSet
from bogolang.secret import Secret
from bogolang.template import Template, template

D = Device(name="SW-TEST-01", ip=IP("10.20.30.11"), platform="iosxe", role="access", site="LAB",
           extra={"vlan": "30", "floor": "", "location": "Rack 2"})


def write(tmp_path: Path, text: str) -> str:
    p = tmp_path / "t.txt"
    p.write_text(text, encoding="utf-8", newline="")
    return str(p)


def bad(tmp_path: Path, text: str) -> str:
    path = write(tmp_path, text)
    with pytest.raises(ValueError) as e:
        template(path)
    assert path in str(e.value)
    return str(e.value)


def test_fill_from_values_and_device(tmp_path: Path) -> None:
    t = template(write(tmp_path, "hostname {name}\ninterface {port}\n description {location} at {site}\n"
                                 " ip address {ip} {mask}\n! {role} {platform} vlan {vlan}\n"))
    out = t.fill(D, port="Gi1/0/1", mask=Net("10.20.30.0/24").mask)
    assert out == ("hostname SW-TEST-01\ninterface Gi1/0/1\n description Rack 2 at LAB\n"
                   " ip address 10.20.30.11 255.255.255.0\n! access iosxe vlan 30")
    assert not out.endswith("\n")


def test_keyword_wins_over_device(tmp_path: Path) -> None:
    t = template(write(tmp_path, "hostname {name} {vlan}"))
    assert t.fill(D, name="OTHER", vlan=VlanSet("10-12,20")) == "hostname OTHER 10-12,20"
    assert t.fill(D, name="", vlan=40) == "hostname  40"  # a value given on purpose may be empty


def test_indentation_and_blank_lines_kept(tmp_path: Path) -> None:
    t = template(write(tmp_path, "router ospf 1\r\n  network {ip} 0.0.0.0 area 0\r\n\r\n   passive-interface default"))
    assert t.fill(D) == "router ospf 1\n  network 10.20.30.11 0.0.0.0 area 0\n\n   passive-interface default"


def test_real_braces(tmp_path: Path) -> None:
    t = template(write(tmp_path, "banner {{ {name} }}\n{{{{x}}}}"))
    assert t.holes == ["name"]
    assert t.fill(D) == "banner { SW-TEST-01 }\n{{x}}"


def test_holes_in_order_each_once(tmp_path: Path) -> None:
    t = template(write(tmp_path, "{b} {a}\n{b} {c}{a}"))
    assert t.holes == ["b", "a", "c"]
    assert t.path.endswith("t.txt")
    assert repr(t) == f"Template({t.path!r}, holes: b, a, c)"
    assert isinstance(t, Template)
    assert repr(template(write(tmp_path, "no holes"))).endswith("holes: none)")
    t.holes.append("x")  # a copy: the template itself is not changed
    assert t.holes == ["b", "a", "c"]


def test_holes_are_in_the_reference() -> None:
    from bogolang import docs

    assert "  .holes\n" in docs.entry("Template")


def test_empty_file(tmp_path: Path) -> None:
    t = template(write(tmp_path, ""))
    assert t.holes == [] and t.fill(D) == ""


def test_hole_with_no_value(tmp_path: Path) -> None:
    path = write(tmp_path, "hostname {name}\nsnmp-server location {building}")
    with pytest.raises(ValueError) as e:
        template(path).fill(D)
    msg = str(e.value)
    assert "{building}" in msg and "SW-TEST-01" in msg and path in msg and "line 2" in msg


def test_empty_inventory_cell_is_no_value(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"\{floor\}.*SW-TEST-01"):
        template(write(tmp_path, "floor {floor}")).fill(D)


def test_secret_refused_and_hidden(tmp_path: Path) -> None:
    path = write(tmp_path, "line one\nusername admin secret {pw}")
    with pytest.raises(TypeError) as e:
        template(path).fill(D, pw=Secret("Example-Hidden-99"))  # type: ignore[arg-type]
    msg = str(e.value)
    assert "Secret" in msg and "{pw}" in msg and "line 2" in msg and path in msg
    assert "Example-Hidden-99" not in msg


@pytest.mark.parametrize("text", ["ok\nx {a b}", "ok\nx {vlan+1}", "ok\nx {d.name}", "ok\nx {}", "ok\nx {1st}", "ok\nx {a{b}}"])
def test_hole_must_be_a_plain_name(tmp_path: Path, text: str) -> None:
    msg = bad(tmp_path, text)
    assert "line 2" in msg and "not a hole" in msg and "plain name" in msg


def test_spaces_around_name_allowed(tmp_path: Path) -> None:
    assert template(write(tmp_path, "x { name }")).fill(D) == "x SW-TEST-01"


def test_lone_close_brace(tmp_path: Path) -> None:
    msg = bad(tmp_path, "ok\nok\nx } y")
    assert "line 3" in msg and "single }" in msg


def test_unclosed_brace(tmp_path: Path) -> None:
    msg = bad(tmp_path, "x {name")
    assert "line 1" in msg and "not closed" in msg


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        template(str(tmp_path / "nothing.txt"))


def test_utf8(tmp_path: Path) -> None:
    assert template(write(tmp_path, "description Salle réseau {site}")).fill(D) == "description Salle réseau LAB"
