"""Independent tests of the drawing of a topology, second file: the addresses, the picture, the reports
(DESIGN.md 91.26, steps 6c, 6e and 6f).

Written from the words of the contract, before the code existed. Each test names its case (TX...).
Read here: the public surface (`Topology.draw`, `.addresses`, the files, the error output), the ids the contract
gives to the groups of an .svg, and two private names it lets a test use: `bogolang.drawing._layout` for the
size of a page, and the lock `bogolang.report._LOCK`. No case compares the pixels of a drawing.
Nothing is contacted: the answers are made up and read with BOGO_REPLAY.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import inspect
import json
import os
import pickle
import re
import signal
import stat
import struct
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from conftest import PROJECT, in_main, make_build, show, where

pytest.importorskip("matplotlib")

from bogolang import device  # noqa: E402
from bogolang.device import Device, Output, Row  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.report import Picture, chart, picture, report  # noqa: E402
from bogolang.secret import Secret  # noqa: E402
from bogolang.topology import Link, Topology, topology  # noqa: E402
from test_topology_draw_independent import CAMPUS, CHAIN10, N, Net, lay, named, ring_parallel, rule_p, shuffled  # noqa: E402

GOLDEN = PROJECT / "tests" / "draw_golden"
_spec = importlib.util.spec_from_file_location("draw_golden_capture", GOLDEN / "capture.py")
assert _spec is not None and _spec.loader is not None
G: Any = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(G)
TODAY = json.loads((GOLDEN / "today.json").read_text(encoding="utf-8"))
WINDOWS = sys.platform == "win32"
LONG = "n" * 60
PNG = b"\x89PNG\r\n\x1a\n"


def topo(net: Net, failed: list[str] | None = None, addresses: dict[str, tuple[IP, ...]] | None = None) -> Any:
    bad = [(n, "no answer") for n in failed or []]
    return Topology(list(net[0]), list(net[1]), bad) if addresses is None else \
        Topology(list(net[0]), list(net[1]), bad, addresses)  # type: ignore[call-arg,unused-ignore]


def ips(*texts: str) -> tuple[IP, ...]:
    return tuple(IP(t) for t in texts)


# ================================================================ reading an .svg


class Text(NamedTuple):
    text: str
    x: float  # the middle, in points
    y: float


def _numbers(s: str) -> list[float]:
    return [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?(?:e-?\d+)?", s)]


def _real_width(text: str, points: float) -> float:
    """The width in points of a text in the font of the drawing, DejaVu Sans, from the font itself."""
    from matplotlib.font_manager import FontProperties  # type: ignore[import-not-found,unused-ignore]
    from matplotlib.textpath import TextPath  # type: ignore[import-not-found,unused-ignore]

    plain = text.replace("$", r"\$")  # no mathematics
    return float(TextPath((0, 0), plain, size=points, prop=FontProperties(family="DejaVu Sans")).get_extents().x1)


class Svg:
    """What a test reads in an .svg: its size in points, its texts with the x of their middle, its groups by id."""

    def __init__(self, path: Path) -> None:
        self.bytes = path.read_bytes()
        self.root = ET.fromstring(self.bytes)
        self.width, self.height = (float(self.root.attrib[k].removesuffix("pt")) for k in ("width", "height"))
        self.elements = list(self.root.iter())
        self.ids = [e.attrib["id"] for e in self.elements if "id" in e.attrib]
        self.texts = [self._text(e) for e in self.elements if e.tag.endswith("}text")]

    @staticmethod
    def _text(e: ET.Element) -> Text:
        text, style = "".join(e.itertext()), e.attrib.get("style", "")
        x, y = float(e.attrib.get("x", 0)), float(e.attrib.get("y", 0))
        if m := re.search(r"translate\(([^)]*)\)", e.attrib.get("transform", "")):
            dx, dy = _numbers(m[1])[:2]
            x, y = x + dx, y + dy
        anchor = e.attrib.get("text-anchor") or (re.findall(r"text-anchor:\s*(\w+)", style) or ["start"])[0]
        if anchor != "middle":
            size = float((re.findall(r"([\d.]+)px", style) or ["7"])[0])
            x += _real_width(text, size) / 2 * (1 if anchor == "start" else -1)
        return Text(text, x, y)

    def words(self) -> list[str]:
        return [t.text for t in self.texts]

    def at(self, text: str) -> Text:
        (t,) = [t for t in self.texts if t.text == text]
        return t

    def group(self, name: str) -> list[ET.Element]:
        (g,) = [e for e in self.elements if e.attrib.get("id") == name]
        return list(g.iter())

    def edges(self, name: str) -> tuple[float, float, float, float]:
        """Left, top, right, bottom of the box drawn in a group, in points."""
        d = next(e.attrib["d"] for e in self.group(name) if e.tag.endswith("}path"))
        v = _numbers(d)
        return min(v[::2]), min(v[1::2]), max(v[::2]), max(v[1::2])

    def dashed(self, name: str) -> bool:
        return any("stroke-dasharray" in str(e.attrib) for e in self.group(name))

    def devices(self) -> list[str]:
        return [i.removeprefix("device-") for i in self.ids if i.startswith("device-")]


def svg(t: Any, tmp_path: Path, name: str = "t.svg", **options: Any) -> Svg:
    p = tmp_path / name
    t.draw(str(p), **options)
    return Svg(p)


def png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    assert head[:8] == PNG
    w, h = struct.unpack(">II", head[16:24])
    return w, h


# ================================================================ step 6c: the addresses


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The answers of the golden, in a folder where a test can put others."""
    root = tmp_path / "saved"
    for name, both in G.NET.items():
        G.put(root, name, both)
    monkeypatch.setenv("BOGO_REPLAY", str(root))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_Live", lambda *a, **k: pytest.fail("a live session"))
    return root


def use(root: Path, answers: dict[str, tuple[str, str]], ip: dict[str, str]) -> list[Device]:
    for name, both in answers.items():
        G.put(root, name, both)
    return G.devices(ip)


def test_TX1_addresses_not_shared() -> None:
    a: Any = Topology(["a1"], [], [])
    b: Any = Topology(["a1"], [], [])
    assert a.addresses == {} == b.addresses
    a.addresses["a1"] = ips("192.0.2.1")
    assert b.addresses == {}


def test_TX2_ipv4_only(saved: Path) -> None:
    ds = use(saved, {"b1": G.answers([G.cdp("a1", "Gi0/1", "Gi0/2", "198.51.100.1")], []),
                     "a1": G.answers([G.cdp("b1", "Gi0/2", "Gi0/1", "198.51.100.2")], [])},
             {"b1": "192.0.2.2", "a1": "192.0.2.1"})
    t: Any = topology(ds)
    assert list(t.addresses.items()) == [("a1", ips("192.0.2.1", "198.51.100.1")), ("b1", ips("192.0.2.2", "198.51.100.2"))]
    assert list(t.addresses) == t.nodes


def test_TX3_ipv6_only(saved: Path) -> None:
    ds = use(saved, {"a1": G.answers([G.cdp("b1", "Gi0/2", "Gi0/1", "2001:db8:1::2")], []),
                     "b1": G.answers([], [G.lldp("a1", "Gi0/1", "Gi0/2", "2001:db8:1::1")])},
             {"a1": "2001:db8::1", "b1": "2001:db8::2"})
    t: Any = topology(ds)
    assert t.addresses == {"a1": ips("2001:db8::1", "2001:db8:1::1"), "b1": ips("2001:db8::2", "2001:db8:1::2")}


# TX4: the answers of the golden. sw1 is announced by r1 (CDP, then LLDP), then by sw2
BOTH = {"ap-01": ips("198.51.100.7", "fe80::7"), "phone-9": (), "r1": ips("192.0.2.1", "198.51.100.1", "2001:db8::1"),
        "sw1": ips("192.0.2.11", "2001:db8::11", "fe80::11", "198.51.100.11", "203.0.113.11"),
        "sw2": ips("2001:db8::12", "2001:db8:1::12"), "sw3": ips("192.0.2.13", "2001:db8::13")}


def test_TX4_TX5_TX6_TX7_both_families(saved: Path) -> None:
    t: Any = topology(G.devices())
    assert t.addresses == BOTH and list(t.addresses) == t.nodes  # TX4
    assert t.addresses["ap-01"] == ips("198.51.100.7", "fe80::7")  # TX5: outside the list, link-local kept
    assert t.addresses["phone-9"] == ()  # TX6
    assert [n for n, _ in t.failed] == ["sw3"]  # TX7: failed, seen by sw1
    assert t.addresses["sw3"] == ips("192.0.2.13", "2001:db8::13")


def test_TX8_order_and_parallel_change_nothing(saved: Path) -> None:
    ds = use(saved, {"sw10": G.answers([G.cdp("ap-01", "Gi0/1", "Gi0/2", "203.0.113.10")], []),
                     "sw2": G.answers([G.cdp("ap-01", "Gi0/1", "Gi0/1", "203.0.113.2")], [])},
             {"sw10": "192.0.2.10", "sw2": "192.0.2.2"})
    got: list[Any] = [topology(x, parallel=p) for x in (ds, ds[::-1]) for p in (1, 7)]
    want = ips("203.0.113.2", "203.0.113.10")  # by name (6-20): sw2 before sw10
    assert [t.addresses["ap-01"] for t in got] == [want] * 4
    assert all(t.addresses == got[0].addresses and list(t.addresses) == list(got[0].addresses) for t in got)


def test_TX9_the_key_is_the_name_of_nodes(saved: Path) -> None:
    ds = use(saved, {"SW1.example.net": G.answers([G.cdp("AP-7.example.net", "Gi0/1", "Gi0", "203.0.113.7")], []),
                     "r9": G.answers([G.cdp("sw1", "Gi0/9", "Gi0/8", "203.0.113.1")], [])},
             {"SW1.example.net": "192.0.2.1", "r9": "192.0.2.9"})
    t: Any = topology(ds)
    assert t.addresses == {"AP-7.example.net": ips("203.0.113.7"), "SW1.example.net": ips("192.0.2.1", "203.0.113.1"),
                           "r9": ips("192.0.2.9")}
    assert list(t.addresses) == t.nodes


def test_TX10_TX11_TX13_TX92_TX128_golden(saved: Path, tmp_path: Path) -> None:
    """Pin: the commands, repr, save, table([t]) and the errors of save and chart are those of 0.3.0."""
    got = G.look(tmp_path)
    assert {k: v for k, v in TODAY.items() if k != "made with"} == got


def test_TX11_save_holds_no_address(saved: Path, tmp_path: Path) -> None:
    t: Any = topology(G.devices())
    assert t.addresses  # so the three files below really leave something out
    old = Topology(t.nodes, t.links, t.failed)
    for end in ("json", "csv", "dot"):
        t.save(str(tmp_path / f"new.{end}"))
        old.save(str(tmp_path / f"old.{end}"))
        text = (tmp_path / f"new.{end}").read_bytes()
        assert text == (tmp_path / f"old.{end}").read_bytes()
        assert b"192.0.2." not in text and b"2001:db8" not in text and b"addresses" not in text


def test_TX12_pickle_of_0_3_0(tmp_path: Path) -> None:
    raw = (GOLDEN / "topology_3fd848b.pickle").read_bytes()
    a: Any = pickle.loads(raw)
    b: Any = pickle.loads(raw)
    assert (a.nodes, a.links, a.failed) == (["a1", "b1"], [Link("a1", "Gi1", "b1", "Gi2")], [("b1", "no answer")])
    assert a.addresses == {} == b.addresses
    a.addresses["a1"] = ips("192.0.2.1")
    assert b.addresses == {}
    assert svg(b, tmp_path, addresses=True).devices() == ["a1", "b1"]


def test_TX14_ip_outside_the_addresses(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # the layout of NX-OS LLDP gives no IPv6 value from an answer: the row is made by wrapping its table(), as in
    # tests/test_neighbors_addresses_independent.py. The ip of the neighbour is then 2001:db8::6, its addresses ().
    entry = ("Chassis id: 00aa.bb00.0206\nPort id: Ethernet1/1\nLocal Port id: Eth1/2\nPort Description: uplink\n"
             "System Name: b1\nSystem Description: made up\nTime remaining: 101 seconds\nSystem Capabilities: B, R\n"
             "Enabled Capabilities: B, R\nManagement Address: 192.0.2.6\nVlan ID: 1\n\n\nTotal entries displayed: 1\n")
    G.put(saved, "a1", ("", entry))
    (saved / "a1" / "show_cdp_neighbors_detail.txt").write_text("% CDP is not enabled\n", encoding="utf-8")
    real = Output.table

    def table(self: Output, *a: Any, **k: Any) -> Any:
        rows = real(self, *a, **k)
        return [Row({**{c: r[c] for c in r.columns}, "mgmt_address": "2001:db8::6"}) for r in rows] \
            if "lldp" in self.command else rows

    monkeypatch.setattr(Output, "table", table)
    ds = G.devices({"a1": "192.0.2.1"}, "nxos")
    from bogolang.topology import neighbors

    (n,) = neighbors(ds[0])
    assert (n.name, n.ip, n.addresses) == ("b1", IP("2001:db8::6"), ())  # as the case asks: not in its addresses
    t: Any = topology(ds)
    assert t.addresses == {"a1": ips("192.0.2.1"), "b1": ips("2001:db8::6")}


SAME = {"sw1": "192.0.2.1", "SW1.example.net": "192.0.2.2"}


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("order", [1, -1])
def test_TX111_two_devices_with_one_short_name(saved: Path, order: int, fails: bool) -> None:
    ap = G.answers([G.cdp("ap-01", "Gi0/1", "Gi0", "203.0.113.7")], [])
    for f in (saved / "sw1").glob("*"):
        f.unlink()
    ds = use(saved, {"SW1.example.net": ap} if fails else {"SW1.example.net": ap, "sw1": ap}, SAME)[::order]
    t: Any = topology(ds)
    assert t.nodes == ["SW1.example.net", "ap-01", "sw1"]  # two names of the list, two addresses (DESIGN.md 91.28, TN-4)
    assert t.addresses == {"SW1.example.net": ips("192.0.2.2"), "ap-01": ips("203.0.113.7"), "sw1": ips("192.0.2.1")}


@pytest.mark.parametrize("order", [1, -1])
def test_TX111_one_name_in_two_spellings(saved: Path, order: int) -> None:
    """One form, two addresses (DESIGN.md 91.28): one device; the address of the device of that spelling first (6-52)."""
    two = {"sw1.example.net": "192.0.2.1", "SW1.example.net": "192.0.2.2"}
    ap = G.answers([G.cdp("ap-01", "Gi0/1", "Gi0", "203.0.113.7")], [])
    ds = use(saved, dict.fromkeys(two, ap), two)[::order]
    t: Any = topology(ds)
    key, other = ds[-1].name, ds[0].name
    assert t.nodes == sorted([key, "ap-01"])
    assert t.addresses == {key: ips(two[key], two[other]), "ap-01": ips("203.0.113.7")}


def _made(cls: type) -> Any:
    return cls(["a1", "b1"], [Link("a1", "1", "b1", "2")], [])


def no_address_line(t: Any, tmp_path: Path) -> None:
    for i, options in enumerate(({}, {"addresses": True})):
        assert sorted(svg(t, tmp_path, f"n{i}.svg", **options).words()) == ["1", "2", "a1", "b1"]


def test_TX112_a_method_draw() -> None:
    class Own(Topology):
        def draw(self) -> str:  # type: ignore[override,unused-ignore]
            return "mine"

    assert _made(Own).draw() == "mine"


def test_TX112_b_method_addresses() -> None:
    class Own(Topology):
        def addresses(self) -> list[str]:  # type: ignore[override,unused-ignore]
            return ["mine"]

    with pytest.raises(TypeError, match="'dict' object is not callable"):
        _made(Own).addresses()


def test_TX112_c_class_value() -> None:
    class Own(Topology):
        addresses = {"a1": "mine"}  # type: ignore[assignment,unused-ignore]

    assert _made(Own).addresses == {} and Own.addresses == {"a1": "mine"}


def test_TX112_d_property_without_a_setter() -> None:
    class Own(Topology):
        @property
        def addresses(self) -> dict[str, str]:  # type: ignore[override,unused-ignore]
            return {}

    with pytest.raises(AttributeError, match="property 'addresses' of .* has no setter"):
        _made(Own)


def test_TX112_e_init_sets_it_after(tmp_path: Path) -> None:
    class Own(Topology):
        def __init__(self, *a: Any) -> None:
            super().__init__(*a)
            self.addresses = {"a1": ips("192.0.2.77")}

    t = _made(Own)
    assert t.addresses == {"a1": ips("192.0.2.77")}
    assert "192.0.2.77" in svg(t, tmp_path, addresses=True).words()


def test_TX112_f_property_with_a_setter() -> None:
    class Keeps(Topology):
        @property
        def addresses(self) -> Any:  # type: ignore[override,unused-ignore]
            return self._own

        @addresses.setter
        def addresses(self, v: Any) -> None:
            self._own = ("set", v)

    class Refuses(Keeps):
        @property
        def addresses(self) -> Any:  # type: ignore[override,unused-ignore]
            return None

        @addresses.setter
        def addresses(self, v: Any) -> None:
            if isinstance(v, dict):
                raise TypeError("no dict here")

    assert _made(Keeps).addresses == ("set", {})
    with pytest.raises(TypeError, match="no dict here"):
        _made(Refuses)


def test_TX112_g_init_sets_it_before() -> None:
    class Own(Topology):
        def __init__(self, *a: Any) -> None:
            self.addresses = {"a1": ips("192.0.2.77")}
            super().__init__(*a)

    assert _made(Own).addresses == {}


def test_TX112_h_init_of_its_own(tmp_path: Path) -> None:
    class Own(Topology):
        def __init__(self, nodes: Any, links: Any, failed: Any) -> None:
            self.nodes, self.links, self.failed = nodes, links, failed

    t = _made(Own)
    assert repr(t) == "Topology(2 nodes, 1 links, 0 failed)" and t.path("a1", "b1") == ["a1", "b1"]
    no_address_line(t, tmp_path)
    assert not hasattr(t, "addresses")


@pytest.mark.parametrize("way", [copy.copy, copy.deepcopy, lambda t: pickle.loads(pickle.dumps(t))])
def test_TX113_copies(way: Callable[[Any], Any]) -> None:
    t: Any = topo((["a1"], []), ["a1"], {"a1": ips("192.0.2.1", "2001:db8::1")})
    c = way(t)
    assert (c.nodes, c.links, c.failed, c.addresses) == (t.nodes, t.links, t.failed, t.addresses)
    assert way is copy.copy or c.addresses is not t.addresses


# ================================================================ step 6e: the files, the page, the texts


def test_TX46_TX48_files_and_page(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    t = topo(CAMPUS)
    for name in ("net.svg", "net.png"):
        got = t.draw(name)
        assert type(got) is Picture and got.path == name and Path(name).is_file()
    page = lay(CAMPUS)
    w, h = png_size(Path("net.png"))
    assert abs(w - page.width * 110) <= 1 and abs(h - page.height * 110) <= 1
    assert capsys.readouterr() == ("", "")


def test_draw_signature() -> None:
    """6-2: the names, the order and the defaults of the arguments."""
    ps = list(inspect.signature(Topology.draw).parameters.values())  # type: ignore[attr-defined,unused-ignore]
    assert [(p.name, p.default) for p in ps[2:]] == [("title", ""), ("ports", True), ("addresses", False), ("top", None)]
    assert ps[1].name == "path"


def test_TX47_capitals_in_the_ending(tmp_path: Path) -> None:
    t = topo(named([Link("a1", "1", "b1", "2")]))
    assert svg(t, tmp_path, "net.SVG").devices()
    t.draw(str(tmp_path / "net.Png"))
    assert png_size(tmp_path / "net.Png")


def test_TX49_TX50_svg(tmp_path: Path) -> None:
    s, page = svg(topo(CAMPUS), tmp_path), lay(CAMPUS)
    assert s.width == pytest.approx(page.width * 72, abs=.1) and s.height == pytest.approx(page.height * 72, abs=.1)
    assert Counter(s.words()) == Counter([*CAMPUS[0], *[p for k in CAMPUS[1] for p in (k.a_port, k.b_port)]])
    assert sorted(s.devices()) == sorted(CAMPUS[0])
    assert sorted((i for i in s.ids if i.startswith("link-")), key=lambda i: int(i[5:])) == \
        [f"link-{n}" for n in range(1, len(CAMPUS[1]) + 1)]
    for d, box in page.boxes.items():  # TX50
        assert s.at(d).x == pytest.approx(box[0] * 72, abs=.1)


def test_TX51_the_same_bytes(tmp_path: Path) -> None:
    import random

    t = topo(CAMPUS, ["core-sw2", "access-sw11"])
    first = svg(t, tmp_path).bytes
    mixed = topo(shuffled(CAMPUS, random.Random(5)), ["access-sw11", "core-sw2"])
    assert svg(mixed, tmp_path, "b.svg").bytes == first == svg(t, tmp_path, "c.svg").bytes
    time.sleep(1.1)
    assert svg(t, tmp_path, "d.svg").bytes == first
    assert b"\r" not in first and b"date" not in first and str(time.localtime().tm_year).encode() not in first


# TX52: one SHA-256 for each drawing, the same on Windows and on Linux. They cannot be known before the code exists.
# The first run with the code fails and prints them: they go in here once both systems have given the same ones.
SVG_MATPLOTLIB = "3.11.2"
SVG_SUMS: dict[str, str] = {
    "campus": "a0144c50859c238cdb4d3e08ec51dab537f70d9da603007adcc8a5085c031535",
    "title": "49c0cb11cb686e9deedea46540bc7854be14ef4860dff7fab45c3c032ac102df",
    "addresses": "8f77479384fe6f0148c322e2e4731e32283bb1dd869a729ea36d131ea424d34f",
    "ring 3": "6edb192306478b34f0cae2f3e1e32ca55545579dbaed96a89c0b685f5879824f",
    "ring 5": "b13fe5669c7afb252112a0fef0b420ddf9c67756c0dfb8b17407107006525852",
    "ring 7": "f9f67e091e5e669c9b5473ba80d47a997f6a0b4b136de570a3169757046cc338",
    "ring 9": "8ca7b9c80dfc3fe8289848615cb6d37f54e12613625bf1dd3b974d40aaef098b",
    "ring 11": "064896543d0fb426d0adc0822b974e3a801072209bda0ea3d863a01553820a6d",
    "ring 13": "cc91bf33f1d037fc9388cba879e2da500d74ba55866c98d16661d2668ee6e397",
}


def test_TX52_sums(tmp_path: Path) -> None:
    import matplotlib  # type: ignore[import-not-found,unused-ignore]

    if matplotlib.__version__ != SVG_MATPLOTLIB:
        pytest.skip(f"the sums are of matplotlib {SVG_MATPLOTLIB}, this one is {matplotlib.__version__}")
    drawings: dict[str, tuple[Any, dict[str, Any]]] = {
        "campus": (topo(CAMPUS), {}), "title": (topo(CAMPUS), {"title": "The campus"}),
        "addresses": (_addressed(), {"addresses": True}),
        **{f"ring {n}": (topo(ring_parallel(n)), {}) for n in (3, 5, 7, 9, 11, 13)}}
    got = {k: hashlib.sha256(svg(t, tmp_path, **o).bytes).hexdigest() for k, (t, o) in drawings.items()}
    assert got == SVG_SUMS, f"SVG_SUMS on {sys.platform}: {json.dumps(got, indent=4)}"


@pytest.mark.parametrize("name", ["cost$a$b", r"a$\frac$", "under_score", "up^link^2", "back\\slash", "a<b>&\"c'"])
def test_TX53_plain_text(name: str, tmp_path: Path) -> None:
    t = topo(named([Link(name, name + "1", "zz", name + "2")]))
    s = svg(t, tmp_path, title=name + " title")
    assert Counter(s.words()) == Counter([name, "zz", name + "1", name + "2", name + " title"])
    assert name in s.devices()
    t.draw(str(tmp_path / "t.png"), title=name + " title")
    assert png_size(tmp_path / "t.png")


def test_TX54_signs_that_cannot_be_printed(tmp_path: Path) -> None:
    t = topo(named([Link("a\nb", "p\tq", "c\x1bd", "r\ns")]))
    s = svg(t, tmp_path, title="one\ntwo")
    assert Counter(s.words()) == Counter(["a b", "c d", "p q", "r s", "one two"])
    assert sorted(s.devices()) == ["a b", "c d"]
    t.draw(str(tmp_path / "t.png"), title="one\ntwo")


def test_TX55_letters_of_other_scripts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    names = ["r\u00e9seau-\u00e9t\u00e9", "\u03b4\u03af\u03ba\u03c4\u03c5\u03bf", "\u0441\u0435\u0442\u044c"]
    t = topo((names, []))
    assert sorted(svg(t, tmp_path).words()) == sorted(names)
    t.draw(str(tmp_path / "t.png"))
    assert capsys.readouterr().err == ""


HAN, HAN_PORT = "\u6838\u5fc3-sw1", "\u7aef\u53e31"
HAN_NET = named([Link(HAN, HAN_PORT, "a1", "2")])


def tm6(path: str, n: int, text: str) -> str:
    return (f"draw(): the font of a .png lacks signs of {n} text(s) in {path}, the first '{text}'. They show as empty "
            "squares. An .svg keeps them.\n")


def test_TX56_TX57_signs_the_font_lacks(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                        recwarn: pytest.WarningsRecorder) -> None:
    p = str(tmp_path / "t.png")
    topo(HAN_NET).draw(p)
    assert png_size(tmp_path / "t.png") and capsys.readouterr() == ("", tm6(p, 2, HAN))
    s = svg(topo(HAN_NET), tmp_path)
    assert Counter(s.words()) == Counter([HAN, HAN_PORT, "a1", "2"])
    assert capsys.readouterr() == ("", "") and not [w for w in recwarn if "Glyph" in str(w.message)]


def test_TX58_TX59_long_names(tmp_path: Path) -> None:
    s = svg(topo(([LONG], [])), tmp_path)
    assert s.words() == ["n" * 37 + "..."] and s.devices() == [LONG]
    assert svg(topo((["n" * 40], [])), tmp_path).words() == ["n" * 40]
    two = [LONG + "a", LONG + "b"]
    s = svg(topo((two, [])), tmp_path)
    assert s.words() == ["n" * 37 + "..."] * 2 and s.devices() == two


def test_TX60_title(tmp_path: Path) -> None:
    t = topo(CAMPUS)
    plain, s = svg(t, tmp_path), svg(t, tmp_path, "b.svg", title="The campus")
    assert Counter(s.words()) - Counter(plain.words()) == Counter(["The campus"])
    assert s.height - plain.height == pytest.approx(.4 * 72, abs=.05) and s.width == pytest.approx(plain.width, abs=.05)
    for d in CAMPUS[0]:
        a, b = plain.edges(f"device-{d}"), s.edges(f"device-{d}")
        assert (b[0] - a[0], b[1] - a[1], b[2] - a[2], b[3] - a[3]) == pytest.approx((0, 28.8, 0, 28.8), abs=.05)


def test_TX61_wide_title(tmp_path: Path) -> None:
    title = "W" * 72  # 72 x 10 / 72 = 10 inches
    assert svg(topo((["a1"], [])), tmp_path, title=title).width == pytest.approx(10.6 * 72, abs=.05)


def test_TX62_TX63_a_device_not_read(tmp_path: Path) -> None:
    plain, s = svg(topo(CAMPUS), tmp_path), svg(topo(CAMPUS, ["core-sw2"]), tmp_path, "b.svg")
    assert [d for d in s.devices() if s.dashed(f"device-{d}")] == ["core-sw2"]
    assert s.words().count("not read") == 1 and s.ids.count("legend") == 1 and s.dashed("legend")
    assert s.height - plain.height == pytest.approx(.3 * 72, abs=.05)
    assert b"stroke-dasharray" not in plain.bytes and "not read" not in plain.words() and "legend" not in plain.ids  # TX63


def _addressed() -> Any:
    return topo((["b1", "b2", "b3", "b4"], []), None,
                {"b1": ips("192.0.2.1", "192.0.2.111"), "b2": ips("2001:db8::2", "2001:db8::222"),
                 "b3": ips("2001:db8::3", "192.0.2.3"), "b4": ()})


def test_TX64_TX66_addresses_in_the_boxes(tmp_path: Path) -> None:
    s = svg(_addressed(), tmp_path, addresses=True)
    names = ["b1", "b2", "b3", "b4"]
    assert Counter(s.words()) == Counter([*names, "192.0.2.1", "2001:db8::2", "192.0.2.3", "2001:db8::3"])
    assert s.at("b3").y < s.at("192.0.2.3").y < s.at("2001:db8::3").y  # IPv4 first, under the name
    for d, text in (("b1", "192.0.2.1"), ("b2", "2001:db8::2"), ("b3", "192.0.2.3"), ("b3", "2001:db8::3")):
        left, top, right, bottom = s.edges(f"device-{d}")
        assert left < s.at(text).x < right and top < s.at(text).y < bottom
    assert sorted(svg(_addressed(), tmp_path, "b.svg").words()) == names  # TX66


def test_TX65_addresses_passed_over(tmp_path: Path) -> None:
    some = ips("fe80::1", "169.254.1.1", "127.0.0.1", "::1", "ff02::1", "0.0.0.0", "2001:db8::7")
    s = svg(topo((["a1"], []), None, {"a1": some}), tmp_path, addresses=True)
    assert sorted(s.words()) == ["2001:db8::7", "a1"]


# ================================================================ step 6e: the errors


def tm1(path: str) -> str:
    return f"'{path}': a topology is drawn as .png or .svg. For .json, .csv or .dot use save."


TM2 = "draw: the topology holds no device. There is nothing to draw."


def refused(t: Any, path: str, error: type[Exception], text: str, **options: Any) -> None:
    with pytest.raises(error) as e:
        t.draw(path, **options)
    assert type(e.value) is error and str(e.value) == text


A1: Any = (["a1"], [])


@pytest.mark.parametrize("name", ["net.json", "net.jpg", "net", "", ".png", "folder/.svg"])
def test_TX67_TX125_other_endings(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "folder").mkdir()
    refused(topo(A1), name, ValueError, tm1(name))
    assert [p.name for p in tmp_path.rglob("*")] == ["folder"]


def test_TX68_no_device(tmp_path: Path) -> None:
    refused(topo(([], [])), str(tmp_path / "x.png"), ValueError, TM2)
    assert not list(tmp_path.iterdir())


def test_TX69_no_folder(tmp_path: Path) -> None:
    p = str(tmp_path / "no" / "x.svg")
    refused(topo(A1), p, FileNotFoundError, f"The folder of '{p}' does not exist.")
    assert not list(tmp_path.iterdir())


def test_TX70_a_folder(tmp_path: Path) -> None:
    p = tmp_path / "x.png"
    p.mkdir()
    refused(topo(A1), str(p), IsADirectoryError, f"'{p}' is a folder, not a picture file.")


def test_TX71_order_and_older_file(tmp_path: Path) -> None:
    gone, folder, old = str(tmp_path / "no" / "x.png"), tmp_path / "x.png", tmp_path / "old.png"
    folder.mkdir()
    old.write_bytes(b"older")
    (tmp_path / "old.jpg").write_bytes(b"older")
    t, none = topo(A1), topo(([], []))
    refused(none, "no/net.jpg", ValueError, tm1("no/net.jpg"), top=5)
    refused(none, gone, ValueError, TM2, top=5)
    refused(t, gone, ValueError, tm10(5), top=5)
    refused(t, gone, ValueError, tm10(7), top=["nobody", 7])
    refused(t, gone, ValueError, tm9("nobody"), top=["nobody"])
    refused(t, str(folder), ValueError, tm9("nobody"), top=["nobody"])
    refused(t, gone, FileNotFoundError, f"The folder of '{gone}' does not exist.")
    refused(none, str(old), ValueError, TM2)
    refused(t, str(old), ValueError, tm9("nobody"), top=["nobody"])
    refused(t, str(tmp_path / "old.jpg"), ValueError, tm1(str(tmp_path / "old.jpg")))
    assert old.read_bytes() == b"older" == (tmp_path / "old.jpg").read_bytes()


@pytest.mark.skipif(not WINDOWS and hasattr(os, "geteuid") and os.geteuid() == 0, reason="root can write a read-only file")
@pytest.mark.parametrize("end", ["png", "svg"])
def test_TX72_a_read_only_file(end: str, tmp_path: Path) -> None:
    p = tmp_path / f"x.{end}"
    p.write_bytes(b"older")
    p.chmod(stat.S_IREAD)
    try:
        with pytest.raises(PermissionError):
            topo(A1).draw(str(p))
        assert p.read_bytes() == b"older"
    finally:
        p.chmod(stat.S_IREAD | stat.S_IWRITE)
    topo(A1).draw(str(p))
    assert p.read_bytes() != b"older"


def test_TX72_b_a_stop_in_the_middle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stop is made at the middle shape of the drawing, not at a time. A stop at a time can fall in a weakref callback or
    in compiled code of matplotlib, where Python drops it or another error takes its place, whatever Bogolang does."""
    from matplotlib.backends.backend_svg import RendererSVG
    from bogolang import report as rep

    t, p, shapes, stop_at = topo(N["TX28 big 250"]), tmp_path / "x.svg", 0, 0
    draw_path = RendererSVG.draw_path

    def counted(self: Any, *args: Any, **options: Any) -> Any:
        nonlocal shapes
        shapes += 1
        if shapes == stop_at:
            signal.raise_signal(signal.SIGINT)  # what Ctrl+C does, handled here and now
        return draw_path(self, *args, **options)

    monkeypatch.setattr(RendererSVG, "draw_path", counted)
    t.draw(str(p))
    assert shapes > 500  # 250 boxes and their lines
    shapes, stop_at = 0, shapes // 2
    p.write_bytes(b"older")
    before = signal.signal(signal.SIGINT, signal.default_int_handler)  # a shell can start a suite with Ctrl+C switched off
    try:
        with pytest.raises(KeyboardInterrupt):
            t.draw(str(p))
    finally:
        signal.signal(signal.SIGINT, before)
    assert shapes == stop_at
    assert p.read_bytes() == b"older"
    assert not rep._LOCK.locked()  # type: ignore[attr-defined,unused-ignore]
    topo(A1).draw(str(p))
    assert Svg(p).devices() == ["a1"]


# ================================================================ step 6e: the line for a large drawing


def tm5(path: str, n: int, net: Net) -> str:
    page = lay(net)
    return (f"draw(): {path} holds {n} devices on {page.width:.0f} x {page.height:.0f} inches. Its names can be read on a "
            "screen with zoom, not on paper.\n")


@pytest.mark.parametrize("case,net,said", [
    ("200", ([f"d{i}" for i in range(1, 201)], []), False), ("201", ([f"d{i}" for i in range(1, 202)], []), True),
    ("TX74", named(rule_p((f"hop-rt{i:02}", f"hop-rt{i + 1:02}") for i in range(1, 60))), True),
    ("TX75", N["TX28 big 250"], True)], ids=lambda v: v if isinstance(v, str) else "")
def test_TX73_TX74_TX75_large(case: str, net: Net, said: bool, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    page, p = lay(net), str(tmp_path / "x.svg")
    if case in ("200", "201"):
        assert page.width < 40 and page.height < 40
    elif case == "TX74":
        assert page.width < 40 < page.height
    else:
        assert page.width > 40
    topo(net).draw(p)
    assert capsys.readouterr() == ("", tm5(p, len(net[0]), net) if said else "")


def test_TX76_wide_title_is_not_large(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert svg(topo(A1), tmp_path, title="W" * 432).width == pytest.approx(60.6 * 72, abs=.1)
    assert capsys.readouterr().err == ""


# ================================================================ step 6e: matplotlib, turns, ways to run


def child(program: str, cwd: Path, timeout: int = 180) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(PROJECT), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    return subprocess.run([sys.executable, "-c", program], cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, encoding="utf-8", timeout=timeout)


SMALL = "from bogolang.topology import Link, Topology\nt = Topology(['a1', 'b1'], [Link('a1', '1', 'b1', '2')], ['b1'] and [])\n"


def test_TX77_no_pyplot(tmp_path: Path) -> None:
    r = child(SMALL + "import sys\nt.draw('x.png'); t.draw('x.svg')\nassert 'matplotlib' in sys.modules\n"
              "print('matplotlib.pyplot' in sys.modules)", tmp_path)
    assert (r.returncode, r.stdout.strip()) == (0, "False"), r.stderr


def test_TX78_no_matplotlib_before_a_drawing(saved: Path, tmp_path: Path) -> None:
    r = child("import sys, bogolang\nfrom bogolang.prelude import *\nfrom bogolang.topology import topology\n"
              "t = topology([Device(name='r1', ip=IP('192.0.2.1'), platform='iosxe')])\n"
              "print(len(t.links), [m for m in sys.modules if m.startswith('matplotlib')])", tmp_path)
    assert (r.returncode, r.stdout.strip()) == (0, "1 []"), r.stderr


SETTINGS: dict[str, Any] = {"text.usetex": True, "savefig.bbox": "tight", "font.family": ["monospace"],
                            "svg.fonttype": "path", "axes.facecolor": "#ffcc00", "svg.hashsalt": "own"}


def test_TX79_settings_of_the_program(tmp_path: Path) -> None:
    import matplotlib  # type: ignore[import-not-found,unused-ignore]

    t = topo(CAMPUS)
    want = svg(t, tmp_path).bytes
    t.draw(str(tmp_path / "a.png"))
    with matplotlib.rc_context():
        matplotlib.rcParams.update(SETTINGS)
        before = dict(matplotlib.rcParams)
        assert svg(t, tmp_path, "b.svg").bytes == want
        t.draw(str(tmp_path / "b.png"))
        assert png_size(tmp_path / "b.png") == png_size(tmp_path / "a.png")  # not cut by savefig.bbox
        with pytest.raises(FileNotFoundError):
            t.draw(str(tmp_path / "no" / "x.svg"))
        assert dict(matplotlib.rcParams) == before


def test_TX79_a_matplotlibrc_in_the_folder(tmp_path: Path) -> None:
    want = svg(_made(Topology), tmp_path).bytes
    (tmp_path / "matplotlibrc").write_text("text.usetex: True\nsavefig.bbox: tight\nfont.family: monospace\n"
                                           "svg.fonttype: path\n", encoding="utf-8")
    r = child(SMALL + "import matplotlib\nassert matplotlib.rcParams['text.usetex']\nt.draw('own.svg')\n"
              "assert matplotlib.rcParams['text.usetex'] and matplotlib.rcParams['svg.fonttype'] == 'path'", tmp_path)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "own.svg").read_bytes() == want


def test_TX80_drawings_in_turns(tmp_path: Path) -> None:
    nets = [CAMPUS, CHAIN10, CAMPUS, N["TX21 ring 8"], CAMPUS, N["TX23 mesh 6"], CAMPUS, N["TX26 tree"]]
    one = topo(CAMPUS)
    ts = [one if n is CAMPUS else topo(n) for n in nets]  # one topology and several
    alone = [svg(t, tmp_path, f"alone{i}.svg").bytes for i, t in enumerate(ts)]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: ts[i].draw(str(tmp_path / f"x{i}.svg")), range(8)))
        list(pool.map(lambda i: ts[i].draw(str(tmp_path / f"y{i}.{'png' if i % 2 else 'svg'}")), range(8)))
    assert [(tmp_path / f"x{i}.svg").read_bytes() for i in range(8)] == alone
    assert [(tmp_path / f"y{i}.svg").read_bytes() for i in range(0, 8, 2)] == alone[::2]
    assert all(png_size(tmp_path / f"y{i}.png") for i in range(1, 8, 2))


def test_TX120_charts_and_drawings_in_turns(tmp_path: Path) -> None:
    import matplotlib  # type: ignore[import-not-found,unused-ignore]

    t = topo(CAMPUS)
    with matplotlib.rc_context():
        matplotlib.rcParams["axes.facecolor"] = "#ffcc00"
        chart(G.ROWS, "hour", "load", str(tmp_path / "alone.png"))
        want_chart, want_svg = (tmp_path / "alone.png").read_bytes(), svg(t, tmp_path).bytes
        look = G.pixels(str(tmp_path / "alone.png"))[..., :3]
        assert (abs(look - (1, .8, 0)).max(axis=-1) < .01).mean() > .3  # the colour of the program is in the chart

        def turn(i: int) -> bytes:
            p = tmp_path / f"t{i}.{'png' if i % 2 else 'svg'}"
            chart(G.ROWS, "hour", "load", str(p)) if i % 2 else t.draw(str(p))
            return p.read_bytes()

        with ThreadPoolExecutor(8) as pool:
            got = list(pool.map(turn, range(1, 21)))
        assert all(g == (want_chart if i % 2 else want_svg) for i, g in enumerate(got, 1))


def test_lock_given_back_after_an_error(tmp_path: Path) -> None:
    """6-51: the lock is given back after an error, by draw and by chart."""
    from bogolang import report as rep

    p = tmp_path / "x.png"
    p.write_bytes(b"older")
    p.chmod(stat.S_IREAD)
    try:
        for call in (lambda: topo(A1).draw(str(p)), lambda: chart(G.ROWS, "hour", "load", str(tmp_path / "no" / "c.png"))):
            try:
                call()
            except OSError:
                pass
            assert not rep._LOCK.locked()  # type: ignore[attr-defined,unused-ignore]
    finally:
        p.chmod(stat.S_IREAD | stat.S_IWRITE)


def test_chart_waits_for_the_lock(tmp_path: Path) -> None:
    """6-51: chart takes the same lock."""
    from bogolang import report as rep

    done = threading.Event()
    p = str(tmp_path / "c.png")
    turn = threading.Thread(target=lambda: (chart(G.ROWS, "hour", "load", p), done.set()))
    with rep._LOCK:  # type: ignore[attr-defined,unused-ignore]
        turn.start()
        assert not done.wait(1.5)
    assert done.wait(60)
    turn.join()


def test_TX92_chart_is_the_same(tmp_path: Path) -> None:
    """Pin: the chart of the golden, by its pixels."""
    import matplotlib  # type: ignore[import-not-found,unused-ignore]

    made = TODAY["made with"]
    if matplotlib.__version__ != made["matplotlib"]:
        pytest.skip(f"the chart was made with matplotlib {made['matplotlib']}, this one is {matplotlib.__version__}")
    chart(G.ROWS, "hour", "load", str(tmp_path / "c.png"), title="Load")
    new, old = G.pixels(str(tmp_path / "c.png")), G.pixels(str(GOLDEN / "chart.png"))
    assert new.shape == old.shape
    assert (new == old).all() if sys.platform == made["platform"] else (abs(new - old) > .1).mean() < .002


def test_TX81_without_matplotlib(tmp_path: Path) -> None:
    r = child("import sys\nfor m in ('', '.figure', '.backends', '.backends.backend_agg', '.backends.backend_svg'):\n"
              "    sys.modules['matplotlib' + m] = None\n" + SMALL +
              "for p in ('x.png', 'x.svg'):\n    try:\n        t.draw(p)\n    except Exception as e:\n"
              "        print(type(e).__name__, e)", tmp_path)
    assert r.stdout.splitlines() == ["RuntimeError The package matplotlib is not installed. Run bogo sync to install it."] * 2, r.stderr
    assert not list(tmp_path.iterdir())


def bogo(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(PROJECT), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    return subprocess.run([sys.executable, "-m", "bogolang", *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8", timeout=300)


DRAWS = """\
edition 2027


class Main:
    @staticmethod
    def make() -> Topology:
        return Topology(["a1", "b1"], [Link("a1", "1", "b1", "2")], [])

    @staticmethod
    def main(args: list[str]) -> None:
        t: Topology = Main.make()
        kinds: list[str] = ["png", "svg", "svg", "png", "svg", "svg", "png", "svg"]
        for i in range(8) parallel 8:
            t.draw(f"{args[0]}{i}.{kinds[i]}")


class TestDraw:
    def test_draw(self) -> None:
        assert Main.make().draw("test.svg").path == "test.svg"
"""


def test_TX82_TX80_the_ways_to_run(tmp_path: Path) -> None:
    (tmp_path / "Main.bogo").write_text(DRAWS, encoding="utf-8")
    (tmp_path / "empty").mkdir()
    for word, options in (("dry", ["--dry"]), ("replay", ["--replay", "empty"])):
        r = bogo(tmp_path, "run", *options, "--record-file", f"{word}.csv", "Main.bogo", word)
        assert r.returncode == 0, r.stdout + r.stderr
        svgs = {p.read_bytes() for p in tmp_path.glob(f"{word}?.svg")}
        assert len(list(tmp_path.glob(f"{word}?.svg"))) == 5 and len(svgs) == 1
        assert len(list(tmp_path.glob(f"{word}?.png"))) == 3
        rec = tmp_path / f"{word}.csv"
        assert not rec.exists() or len(rec.read_text(encoding="utf-8").splitlines()) <= 1  # no row, at most the heading
    r = bogo(tmp_path, "test", "Main.bogo")
    assert r.returncode == 0, r.stdout + r.stderr
    assert list(tmp_path.rglob("test.svg"))


def test_TX83_a_packed_program(tmp_path: Path) -> None:
    pytest.importorskip("PyInstaller", reason="PyInstaller is not installed in this Python")
    (tmp_path / "Main.bogo").write_text(DRAWS, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(PROJECT), "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    r = subprocess.run([sys.executable, "-m", "bogolang", "pack", "Main.bogo"], cwd=tmp_path, env=env, capture_output=True,
                       stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", timeout=900)
    assert r.returncode == 0, r.stdout + r.stderr
    (file,) = [p for p in (tmp_path / "dist").iterdir() if p.is_file()]
    bare = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    r = subprocess.run([str(file), "x"], cwd=tmp_path, env=bare, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    assert png_size(tmp_path / "x0.png") and Svg(tmp_path / "x1.svg").devices() == ["a1", "b1"]


GOOD = in_main("""\
    t: Topology = topology([])
    first: IP = t.addresses["core-sw1"][0]
    many: dict[str, tuple[IP, ...]] = t.addresses
    p: Picture = t.draw("net.svg", title="x", ports=False, addresses=True, top=["core-sw1"])
    q: Picture = t.draw("net.png", top=None)
    print(first, many, p.path, q.path)
""")
BAD = ['first: str = t.addresses["core-sw1"][0]', 't.draw("net.svg", ports="no")', 't.draw(7)',
       'r: RouteTable = t.draw("net.svg")', 't.draw("net.svg", top="core-sw1")', 't.draw("net.svg", top=[d])',
       't.draw("net.svg", top=["core-sw1", 7])', 't.draw("net.svg", top=5)']


def test_TX15_TX84_TX107_the_check(tmp_path: Path) -> None:
    b = make_build(tmp_path / "good", {"main.bogo": GOOD})
    assert b.ok, show(b)
    head = 'd: Device = Device(name="core-sw1", ip=192.0.2.1)\nt: Topology = topology([d])\n'
    b = make_build(tmp_path / "bad", {"main.bogo": in_main(head + "\n".join(BAD))})
    assert where(b) == {("main.bogo", 7 + i) for i in range(len(BAD))}, show(b)


# ================================================================ step 6e: `top` in draw


def tm9(name: str) -> str:
    return f"draw: '{name}' in top is not a device of this topology."


def tm10(value: object) -> str:
    return f'draw: top takes a list of device names, such as ["core-sw1", "core-sw2"], not {value!r}.'


@pytest.mark.parametrize("names,first", [(["core-sw1", "nobody", "no-one"], "nobody"), (["CORE-SW1"], "CORE-SW1"),
                                         (["core-sw1.example.net"], "core-sw1.example.net")])
def test_TX105_TX106_unknown_name(names: list[str], first: str, tmp_path: Path) -> None:
    refused(topo(CAMPUS), str(tmp_path / "x.svg"), ValueError, tm9(first), top=names)
    assert not list(tmp_path.iterdir())


CORE = Device(name="core-sw1", ip=IP("192.0.2.1"))


@pytest.mark.parametrize("value,said", [("core-sw1", "core-sw1"), ([CORE], CORE), (["core-sw1", 7], 7), (5, 5)],
                         ids=["text", "device", "number in it", "number"])
def test_TX107_not_a_list_of_names(value: Any, said: Any, tmp_path: Path) -> None:
    refused(topo(CAMPUS), str(tmp_path / "x.svg"), ValueError, tm10(said), top=value)
    assert not list(tmp_path.iterdir())


def test_TX108_a_tuple(tmp_path: Path) -> None:
    t = topo(N["TX23 mesh 6"])
    drawn = svg(t, tmp_path, top=["pe-rt3"])
    assert svg(t, tmp_path, "b.svg", top=("pe-rt3",)).bytes == drawn.bytes != svg(t, tmp_path, "c.svg").bytes
    assert svg(t, tmp_path, "d.svg", top=[]).bytes == svg(t, tmp_path, "e.svg", top=None).bytes == svg(t, tmp_path, "c.svg").bytes  # 6-49
    assert all(drawn.at("pe-rt3").y < y for x, _, y in drawn.texts if x.startswith("pe-") and x != "pe-rt3")


def test_TX109_order_of_the_errors(tmp_path: Path) -> None:
    t, no = topo(CAMPUS), tmp_path / "no"
    refused(t, str(no / "net.jpg"), ValueError, tm1(str(no / "net.jpg")), top=["nobody"])
    refused(t, str(no / "net.svg"), ValueError, tm9("nobody"), top=["nobody"])
    refused(t, str(no / "net.svg"), FileNotFoundError, f"The folder of '{no / 'net.svg'}' does not exist.")


def test_TX110_names_outside_nodes_and_long(tmp_path: Path) -> None:
    t: Any = Topology([LONG], [Link(LONG, "1", "z9", "1")], [("y8", "no answer")])
    assert sorted(svg(t, tmp_path, top=["z9", "y8", LONG]).devices()) == sorted([LONG, "y8", "z9"])
    cut = "n" * 37 + "..."
    refused(t, str(tmp_path / "x.svg"), ValueError, tm9(cut), top=[cut])


# ================================================================ step 6e: the legend, hostile names, the stop


def test_TX118_the_page_holds_the_legend(tmp_path: Path) -> None:
    s = svg(topo(A1, ["a1"]), tmp_path)
    assert (s.width / 72, s.height / 72) == pytest.approx((1.5478, 1.14), abs=.001)
    left, top, right, bottom = s.edges("legend")
    assert (left / 72, right / 72) == pytest.approx((.475 - .175, .475 + .175), abs=.01)
    assert ((top + bottom) / 144, (bottom - top) / 72) == pytest.approx((.84, .16), abs=.01)
    words, half = s.at("not read"), _real_width("not read", 7) / 2
    assert words.x - half > right and words.x + half < s.width


@pytest.mark.parametrize("name,shown", [("]]><script>", None), ('x" onload="', None), ("-->", None), ("<", None), ("&", None),
                                        ("a\ufffeb", "a b"), ("a\ud800b", "a b")], ids=ascii)
def test_TX119_hostile_text(name: str, shown: str | None, tmp_path: Path) -> None:
    want = shown or name
    s = svg(topo(named([Link(name, name, "zz", "9")])), tmp_path, title=name)
    plain = svg(topo(named([Link("a1", "1", "zz", "9")])), tmp_path, "p.svg", title="a title")
    assert Counter(s.words()) == Counter([want] * 3 + ["zz", "9"]) and want in s.devices()
    assert len(s.elements) == len(plain.elements)
    assert not [e for e in s.elements if e.tag.endswith("script") or "onload" in e.attrib]


# It starts `child.py` in this console, waits for the word "ready", sends a real Ctrl+C (Windows) or SIGINT, and tells
# the time from the stop to the end. On Windows the console is a new one, with no window (tests/test_ctrl_c_independent.py).
_STOPPER = r"""
import ctypes, json, signal, subprocess, sys, time
win = sys.platform == "win32"
if win:
    ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
else:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
p = subprocess.Popen([sys.executable, "child.py"], stdin=subprocess.DEVNULL, stdout=open("out.txt", "w"), stderr=open("err.txt", "w"))
end = time.monotonic() + 60
while "ready" not in open("out.txt").read() and time.monotonic() < end:
    time.sleep(0.02)
time.sleep(0.7)
waited = p.poll() is None
start = time.monotonic()
if win:
    ctypes.windll.kernel32.SetConsoleCtrlHandler(None, True)
    ctypes.windll.kernel32.GenerateConsoleCtrlEvent(0, 0)
else:
    p.send_signal(signal.SIGINT)
code = p.wait(timeout=60)
json.dump({"waited": waited, "code": code, "took": time.monotonic() - start}, open("result.json", "w"))
"""
_HELD = SMALL + r"""
import threading, time
import matplotlib.backends.backend_agg, matplotlib.backends.backend_svg, matplotlib.figure
from bogolang import report
held = threading.Event()
def hold():
    with report._LOCK:
        held.set()
        time.sleep(5)
threading.Thread(target=hold, daemon=True).start()
held.wait()
print("ready", flush=True)
t.draw("x.svg")
print("drawn", flush=True)
"""


def test_TX121_ctrl_c_during_the_wait(tmp_path: Path) -> None:
    (tmp_path / "child.py").write_text(_HELD, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(PROJECT)}
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    subprocess.run([sys.executable, "-c", _STOPPER], cwd=tmp_path, env=env, stdin=subprocess.DEVNULL, timeout=180, check=True, **flags)
    got, err = json.loads((tmp_path / "result.json").read_text()), (tmp_path / "err.txt").read_text()
    assert "ready" in (tmp_path / "out.txt").read_text(), err
    assert got["waited"], err
    assert "KeyboardInterrupt" in err and got["code"] != 0 and got["took"] < 1, (got, err)
    assert not (tmp_path / "x.svg").exists() and "drawn" not in (tmp_path / "out.txt").read_text()


def test_TX122_failed_name_outside_nodes(saved: Path, tmp_path: Path) -> None:
    for f in (saved / "sw1").glob("*"):
        f.unlink()
    t = topology(use(saved, {"SW1.example.net": G.answers([], [])}, SAME))
    assert t.nodes == ["SW1.example.net", "sw1"]  # two addresses, two devices (DESIGN.md 91.28, TN-4)
    s = svg(t, tmp_path, "two.svg")
    assert sorted(s.devices()) == ["SW1.example.net", "sw1"]
    assert s.dashed("device-sw1") and not s.dashed("device-SW1.example.net")
    t = topology(G.devices(dict.fromkeys(SAME, "192.0.2.1")))  # one ip: one device, and a failed name outside .nodes
    assert t.nodes == ["SW1.example.net"] and [n for n, _ in t.failed] == ["sw1"]
    s = svg(t, tmp_path)
    assert sorted(s.devices()) == ["SW1.example.net", "sw1"]
    assert s.dashed("device-sw1") and not s.dashed("device-SW1.example.net")


def test_TX123_failed_twice(tmp_path: Path) -> None:
    s = svg(topo((["a1", "b1"], []), ["b1", "b1"]), tmp_path)
    assert sorted(s.devices()) == ["a1", "b1"] and s.dashed("device-b1") and s.words().count("b1") == 1


def test_TX124_the_first_text_is_the_title(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p, title = str(tmp_path / "x.png"), "\u7f51\u7edc"
    topo(named([Link(HAN, HAN_PORT, HAN + "0", "1")])).draw(p, title=title)
    assert capsys.readouterr().err == tm6(p, 4, title)


def test_TX126_one_id_for_two_names(tmp_path: Path) -> None:
    s = svg(topo((["a\tb", "a b"], [])), tmp_path)
    assert s.words() == ["a b"] * 2 and s.devices() == ["a b"] * 2


# ================================================================ step 6f: the reports and the pages


def html(tmp_path: Path) -> str:
    (tmp_path / "t.html").write_text("<p>{a}</p>", encoding="utf-8")
    return str(tmp_path / "t.html")


def word(tmp_path: Path) -> str:
    docx = pytest.importorskip("docx")
    d = docx.Document()
    d.add_paragraph("{a}")
    d.save(str(tmp_path / "t.docx"))
    return str(tmp_path / "t.docx")


def tm7(path: str) -> str:
    return f"The picture {path} is an .svg file, and a Word report cannot hold one. Draw it as .png."


@pytest.mark.parametrize("end,kind", [("png", "image/png"), ("svg", "image/svg+xml")])
def test_TX85_html(end: str, kind: str, tmp_path: Path) -> None:
    import base64

    pic = topo(CAMPUS).draw(str(tmp_path / f"x.{end}"))
    report(html(tmp_path), str(tmp_path / "r.html"), a=pic)
    page = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert f"data:{kind};base64,{base64.b64encode((tmp_path / f'x.{end}').read_bytes()).decode()}" in page


def test_TX86_word(tmp_path: Path) -> None:
    template = word(tmp_path)
    import docx  # type: ignore[import-not-found,import-untyped,unused-ignore]

    report(template, str(tmp_path / "r.docx"), a=topo(CAMPUS).draw(str(tmp_path / "x.png")))
    (shape,) = docx.Document(str(tmp_path / "r.docx")).inline_shapes
    assert shape.width.cm == pytest.approx(16, abs=.01)


@pytest.mark.parametrize("name", ["x.svg", "x.SVG"])
def test_TX87_TX89_svg_in_word(name: str, tmp_path: Path) -> None:
    p, out = tmp_path / name, tmp_path / "r.docx"
    template = word(tmp_path)
    p.write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    drawn = topo(A1).draw(str(p)) if name == "x.SVG" else picture(str(p))  # TX89: not made by draw
    for old in (None, b"older"):
        if old:
            out.write_bytes(old)
        with pytest.raises(ValueError) as e:
            report(template, str(out), a=drawn)
        assert str(e.value) == tm7(str(p))
        assert (out.read_bytes() if out.exists() else None) == old


def test_TX88_svg_in_a_pdf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from bogolang import report as rep

    pic = topo(A1).draw(str(tmp_path / "x.svg"))
    template, out = word(tmp_path), tmp_path / "r.pdf"
    monkeypatch.setattr(rep, "_convert", lambda *a: pytest.fail("no converter should run"))
    for found in ("some tool", ""):
        if found:
            monkeypatch.setattr(rep, "_pdf_tool", lambda: "some tool")
        else:  # no Word and no LibreOffice
            monkeypatch.undo()
            monkeypatch.setattr(rep.importlib.util, "find_spec", lambda name: None)
            monkeypatch.setattr(rep.shutil, "which", lambda name: None)
            monkeypatch.setattr(rep, "_SOFFICE_PLACES", ())
        with pytest.raises(ValueError) as e:
            report(template, str(out), a=pic)
        assert str(e.value) == tm7(str(tmp_path / "x.svg")) and not out.exists()


def test_TX127_the_older_errors_come_first(tmp_path: Path) -> None:
    """Pin: with an .svg too, the errors of 0.3.0 for the other arguments."""
    p = tmp_path / "x.svg"
    p.write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    pic, template = Picture(str(p)), word(tmp_path)
    for call, error, text in (
            (lambda: report(template, str(tmp_path / "r.docx"), a=pic, b=Secret("made-up")), TypeError,
             "A Secret cannot fill the hole {b}. A report never holds a secret."),
            (lambda: report("no.docx", str(tmp_path / "r.docx"), a=pic), FileNotFoundError, "The template no.docx does not exist."),
            (lambda: report(template, "r.odt", a=pic), ValueError, "report writes an .html, a .docx or a .pdf file, not '.odt'."),
            (lambda: report(template, str(tmp_path / "r.docx"), a=pic, b=1), ValueError, f"{template} has no hole {{b}}. Holes: a."),
            (lambda: report(html(tmp_path), str(tmp_path / "r.docx"), a=pic), ValueError,
             f"A .docx report needs a Word template (.docx), not {tmp_path / 't.html'}.")):
        with pytest.raises(error) as e:  # type: ignore[var-annotated,unused-ignore]
            call()
        assert str(e.value) == text
    assert not (tmp_path / "r.docx").exists()


def page(name: str) -> str:
    return " ".join((PROJECT / "docs" / name).read_text(encoding="utf-8").split())


def test_TX90_sentences_of_the_pages() -> None:
    """The sentences that section 12 gives word for word. The blocks are checked by tests/test_docs.py."""
    topo_page = page("logs-topology.md")
    assert "Bogolang does not draw the picture itself." not in topo_page
    for text in ("Without `top`, Bogolang puts the middle of the network on top.", 'top=["core-sw1", "core-sw2"]',
                 "A dashed box is a device that was asked and did not answer.",
                 "A neighbour that is not in your list was never asked, and has a full box."):
        assert text in topo_page, text
    assert all("top=" in line for line in (PROJECT / "docs" / "logs-topology.md").read_text(encoding="utf-8").splitlines()
               if ".draw(" in line and not line.startswith("|")), "every example uses top"
    assert "A Word report makes a picture 16 cm wide." in page("output-reports-mail.md")
    assert "UnrecognizedImageError" in page("roadmap.md")


def test_TX91_reference_page() -> None:
    text = (PROJECT / "docs" / "reference.md").read_text(encoding="utf-8")
    part = text[text.index("\n### Topology\n"):text.index("\n### topology\n")]
    assert ".draw(" in part and "addresses" in part
