"""The Junos readers of DESIGN.md 30.3: routes, neighbors, topology, snapshot, optics, logs.

Nothing here opens a connection: every answer comes from the replay folder. The real answers in
tests/junos_real come from a virtual Junos 26.2R1.7 switch. Its LLDP and optics answers are empty
lists, so the fixtures with content for those two are written by hand further down.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from bogolang import device, platforms
from bogolang.device import Device
from bogolang.logs import logs, read_logs
from bogolang.net import IP, Intf
from bogolang.optics import optics
from bogolang.routes import routes
from bogolang.snapshot import VrfError, compare, load_snapshot, snapshot
from bogolang.topology import Link, neighbors, topology
from bogolang.units import Power
from conftest import in_main, make_build, show, where

REAL = Path(__file__).parent / "junos_real"
ROUTES = "show route active-path | display xml"
TERSE = "show interfaces terse | display xml"
LLDP = "show lldp neighbors detail | display xml"
OPTICS = "show interfaces diagnostics optics | display xml"
LOG = "show log messages | no-more"
CONFIG = "show configuration"
_FILES = {ROUTES: "show_route_active_path_display_xml.txt", TERSE: "show_interfaces_terse_display_xml.txt",
          LLDP: "show_lldp_neighbors_display_xml.txt", OPTICS: "show_interfaces_diagnostics_optics_display_xml.txt",
          LOG: "show_log_messages_last_200_no_more.txt", CONFIG: "show_configuration.txt"}

SW1 = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")
SW2 = Device(name="sw2", ip=IP("192.0.2.15"), platform="junos")


def real(command: str) -> str:
    return (REAL / _FILES[command]).read_text(encoding="utf-8")


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A replay folder that holds the real answers for sw1."""
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-18T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    for command in _FILES:
        put(tmp_path, "sw1", command, real(command))
    return tmp_path


def put(root: Path, name: str, command: str, text: str) -> None:
    (root / name).mkdir(exist_ok=True)
    (root / name / f"{device._slug(command)}.txt").write_text(text, encoding="utf-8")


def sent() -> list[str]:
    return [e.command for e in device.record()]


def reply(inner: str, ns: str = "junos-routing") -> str:
    """An answer in the form the device gives, with a namespace of another release (tags are matched by
    their local name)."""
    return (f'<rpc-reply xmlns:junos="http://xml.juniper.net/junos/24.4R1/junos">\n{inner}\n'
            '    <cli>\n        <banner></banner>\n    </cli>\n</rpc-reply>\n')


# --- the platform table ------------------------------------------------------------------------

def test_the_table_lets_junos_in() -> None:
    for thing, command in (("routes", ROUTES), ("interfaces", TERSE), ("lldp", LLDP), ("optics", OPTICS)):
        assert platforms.command(SW1, thing) == command
        platforms.need(SW1, thing, "x")
    assert not platforms.has("junos", "cdp")


# --- routes ------------------------------------------------------------------------------------

def test_routes_on_the_real_answer(folder: Path) -> None:
    t = routes(SW1)
    assert sent() == [ROUTES]
    assert [(str(r.net), r.protocol, str(r.next_hop) if r.next_hop else None, r.interface, r.distance, r.metric)
            for r in t] == [
        ("0.0.0.0/0", "Static", "192.0.2.1", "fxp0.0", 5, 0),
        ("192.0.2.0/24", "Direct", None, "fxp0.0", 0, 0),
        ("192.0.2.14/32", "Local", None, "fxp0.0", 0, 0),
        ("192.0.2.1/32", "Local", None, "", 0, 0),          # nh-type Reject: no next hop
        ("198.51.100.0/24", "Direct", None, "irb.10", 0, 0),
        ("198.51.100.1/32", "Local", None, "irb.10", 0, 0),
        ("203.0.113.0/24", "Static", None, "", 5, 0),       # nh-type Discard: no next hop
        # Changed on 2026-12-14 by DESIGN.md 91.10 1c-1: the rows of inet6.0 follow, from the same answer
        ("fe80::be24:11ff:fef8:f970/128", "Local", None, "fxp0.0", 0, 0),
        ("ff02::2/128", "INET6", None, "", 0, 0),           # nh-type MultiRecv, no nh: no next hop (1c-3)
    ]
    assert t.families == (4, 6) and t.ipv6_unread == ""


def test_routes_lookup_is_the_longest_match(folder: Path) -> None:
    t = routes(SW1)
    hit = t.lookup(IP("198.51.100.1"))
    assert hit is not None and str(hit.net) == "198.51.100.1/32" and hit.protocol == "Local"
    hit = t.lookup(IP("198.51.100.77"))
    assert hit is not None and str(hit.net) == "198.51.100.0/24" and hit.interface == "irb.10"
    hit = t.lookup(IP("203.0.113.9"))
    assert hit is not None and hit.next_hop is None and str(hit) == "Static 203.0.113.0/24 discards the traffic"
    hit = t.lookup(IP("192.0.2.1"))  # DESIGN.md 81.6 point 11: what the device does with the traffic
    assert hit is not None and str(hit) == (
        "Local 192.0.2.1/32 rejects the traffic: the sender is told it cannot be reached")
    # Changed on 2026-12-14 by DESIGN.md 91.10 1c-1 and 1c-6 (was M19 with U9 by 91.8 ruling G8a): inet6.0 is
    # read, so an IPv6 lookup answers; no route of the table matches 2001:db8::1.
    assert t.lookup(IP("2001:db8::1")) is None


VRF_ANSWER = reply("""\
    <route-information xmlns="http://xml.juniper.net/junos/24.4R1/junos-routing">
        <route-table>
            <table-name>BLUE.inet.0</table-name>
            <rt junos:style="brief">
                <rt-destination>203.0.113.0/25</rt-destination>
                <rt-entry>
                    <active-tag>*</active-tag>
                    <current-active/>
                    <protocol-name>OSPF</protocol-name>
                    <preference>10</preference>
                    <metric>20</metric>
                    <nh>
                        <to>198.51.100.2</to>
                        <via>ge-0/0/1.0</via>
                    </nh>
                    <nh>
                        <selected-next-hop/>
                        <to>198.51.100.6</to>
                        <via>ge-0/0/2.0</via>
                    </nh>
                </rt-entry>
                <rt-entry>
                    <protocol-name>Static</protocol-name>
                    <preference>5</preference>
                    <nh><to>198.51.100.9</to><via>ge-0/0/3.0</via></nh>
                </rt-entry>
            </rt>
            <rt junos:style="brief">
                <rt-destination>192.0.2.64/26</rt-destination>
                <rt-entry>
                    <active-tag>*</active-tag>
                    <protocol-name>BGP</protocol-name>
                    <preference>170</preference>
                    <metric>0</metric>
                    <nh><to>192.0.2.65</to><via>ae0.10</via></nh>
                </rt-entry>
            </rt>
        </route-table>
        <route-table>
            <table-name>BLUE.inet6.0</table-name>
            <rt><rt-destination>2001:db8::/32</rt-destination>
                <rt-entry><current-active/><protocol-name>Static</protocol-name><preference>5</preference></rt-entry></rt>
        </route-table>
    </route-information>""")


def test_routes_of_a_vrf(folder: Path) -> None:
    put(folder, "sw1", "show route active-path table BLUE.inet.0 | display xml", VRF_ANSWER)
    t = routes(SW1, vrf="BLUE")
    assert sent() == ["show route active-path table BLUE.inet.0 | display xml"]
    assert [(str(r.net), r.protocol, str(r.next_hop), r.interface, r.distance, r.metric) for r in t] == [
        ("203.0.113.0/25", "OSPF", "198.51.100.6", "ge-0/0/2.0", 10, 20),  # the active entry, its selected hop
        ("192.0.2.64/26", "BGP", "192.0.2.65", "ae0.10", 170, 0),
    ]


def test_routes_of_a_vrf_never_read_inet0(folder: Path) -> None:
    put(folder, "sw1", "show route active-path table BLUE.inet.0 | display xml", real(ROUTES))
    # the answer holds no BLUE.inet.0: an error, not an empty table (DESIGN.md 90.48 "Step 4c, 11.", DECISION 52)
    with pytest.raises(VrfError, match=r"the answer holds the tables 'inet\.0', 'inet6\.0' and no table 'BLUE\.inet\.0'\."):
        routes(SW1, vrf="BLUE")


# --- answers that are not what was asked -----------------------------------------------------------

_REAL_ROUTES = (REAL / _FILES[ROUTES]).read_text(encoding="utf-8")


@pytest.mark.parametrize("answer, words", [
    ("error: could not open 'messages': Permission denied\n", "Permission denied"),
    ("                              ^\nsyntax error, expecting <command>.\n", "syntax error"),
    ("unknown command.\n", "unknown command"),
    ("", "not complete XML"),
    ("output in plain text\n", "not complete XML"),
    (_REAL_ROUTES[:len(_REAL_ROUTES) // 2], "not complete XML"),  # cut in the middle
    (_REAL_ROUTES.replace("<route-table>", "<route-table", 1), "not readable XML"),
    (reply("<xnm:error xmlns:xnm=\"http://xml.juniper.net/xnm/1.1/xnm\"><message>this table does not exist"
           "</message></xnm:error>"), "this table does not exist"),
    (reply("<lldp-neighbors-information/>"), "has no <route-information>"),
])
def test_an_answer_that_is_not_what_was_asked_is_an_error(folder: Path, answer: str, words: str) -> None:
    put(folder, "sw1", ROUTES, answer)
    with pytest.raises(RuntimeError, match=f"^sw1 did not answer '{ROUTES.replace('|', '[|]')}' as asked: .*{words}"):
        routes(SW1)


@pytest.mark.parametrize("call, command", [
    (neighbors, LLDP), (optics, OPTICS), (snapshot, TERSE),
])
def test_every_xml_reader_refuses_an_error(folder: Path, call: Any, command: str) -> None:
    put(folder, "sw1", command, "error: permission denied\n")
    with pytest.raises(RuntimeError, match="^sw1 did not answer"):
        call(SW1)


def test_lines_after_the_reply_are_cut_off(folder: Path) -> None:
    put(folder, "sw1", ROUTES, "{master:0}\n" + real(ROUTES)
        + "\n{master:0}\n# commit confirmed will be rolled back in 4 minutes\n\n")
    assert len(routes(SW1)) == 9  # 7 of inet.0, 2 of inet6.0 since DESIGN.md 91.10 1c-1 (2026-12-14)


# --- neighbours and topology ---------------------------------------------------------------------
# WRITTEN FROM THE DOCUMENTED FORM, NOT FROM A DEVICE: the real switch has no neighbour.

def lldp(*neighbours: str) -> str:
    return reply('    <lldp-neighbors-information junos:style="brief">\n' + "\n".join(neighbours)
                 + "\n    </lldp-neighbors-information>")


def nb(local: str, name: str, port: str, subtype: str = "Interface name", desc: str = "",
       local_tag: str = "lldp-local-port-id", extra: str = "") -> str:
    return (f"""        <lldp-neighbor-information>
            <{local_tag}>{local}</{local_tag}>
            <lldp-local-parent-interface-name>-</lldp-local-parent-interface-name>
            <lldp-remote-chassis-id-subtype>Mac address</lldp-remote-chassis-id-subtype>
            <lldp-remote-chassis-id>02:00:00:00:00:01</lldp-remote-chassis-id>
            <lldp-remote-port-id-subtype>{subtype}</lldp-remote-port-id-subtype>
            <lldp-remote-port-id>{port}</lldp-remote-port-id>"""
            + (f"\n            <lldp-remote-port-description>{desc}</lldp-remote-port-description>" if desc else "")
            + (f"\n            <lldp-remote-system-name>{name}</lldp-remote-system-name>" if name else "")
            + extra + "\n        </lldp-neighbor-information>")


def test_neighbors_on_the_real_answer_is_an_empty_list(folder: Path) -> None:
    assert neighbors(SW1) == []
    assert sent() == [LLDP]  # no CDP command: Junos has none


def test_neighbors_hand_written(folder: Path) -> None:
    put(folder, "sw1", LLDP, lldp(
        nb("ge-0/0/1", "sw2.example.net", "ge-0/0/7"),
        nb("ge-0/0/0", "core-1", "Gi1/0/48"),
        nb("xe-0/1/0", "ap-1", "02:00:00:00:00:aa", subtype="Mac address", desc="eth0"),
        nb("ge-0/0/5", "", "ge-0/0/1"),  # no system name: skipped, as on IOS
        nb("513", "srv-1", "ens3", local_tag="lldp-local-port-id",
           extra="\n            <lldp-local-interface>ge-0/0/9.0</lldp-local-interface>"),
        nb("ae0", "edge-2", "ae3", local_tag="lldp-local-interface"),
    ))
    ns = neighbors(SW1)
    assert [(n.device, n.local_port.short, n.name, n.port, n.platform, n.ip, n.source) for n in ns] == [
        ("sw1", "ae0", "edge-2", "ae3", "", None, "lldp"),
        ("sw1", "ge-0/0/0", "core-1", "Gi1/0/48", "", None, "lldp"),
        ("sw1", "ge-0/0/1", "sw2.example.net", "ge-0/0/7", "", None, "lldp"),
        ("sw1", "ge-0/0/9.0", "srv-1", "ens3", "", None, "lldp"),  # the number 513 is not a port name
        ("sw1", "xe-0/1/0", "ap-1", "eth0", "", None, "lldp"),  # a MAC as port id: the description
    ]
    assert ns[1].local_port == Intf.exact("ge-0/0/0")  # kept as written


def test_topology_over_two_junos_devices(folder: Path) -> None:
    put(folder, "sw1", LLDP, lldp(nb("ge-0/0/1", "sw2", "ge-0/0/7"), nb("ge-0/0/0", "core-1", "Gi1/0/48")))
    put(folder, "sw2", LLDP, lldp(nb("ge-0/0/7", "sw1.example.net", "ge-0/0/1")))
    t = topology([SW1, SW2])
    assert t.failed == []
    assert t.nodes == ["core-1", "sw1", "sw2"]
    assert t.links == [Link("core-1", "Gi1/0/48", "sw1", "ge-0/0/0"), Link("sw1", "ge-0/0/1", "sw2", "ge-0/0/7")]
    assert t.path("core-1", "sw2") == ["core-1", "sw1", "sw2"]


def test_topology_puts_a_device_with_a_bad_answer_in_failed(folder: Path) -> None:
    put(folder, "sw2", LLDP, "error: the lldp process is not running\n")
    t = topology([SW1, SW2])
    assert [n for n, _ in t.failed] == ["sw2"] and "did not answer" in t.failed[0][1]


# --- optics --------------------------------------------------------------------------------------
# WRITTEN FROM THE DOCUMENTED FORM, NOT FROM A DEVICE: the real switch has no optic.

THRESHOLDS = """
                <laser-tx-power-high-alarm-threshold-dbm>1.70</laser-tx-power-high-alarm-threshold-dbm>
                <laser-tx-power-low-alarm-threshold-dbm>-11.30</laser-tx-power-low-alarm-threshold-dbm>
                <laser-tx-power-high-warn-threshold-dbm>-1.00</laser-tx-power-high-warn-threshold-dbm>
                <laser-tx-power-low-warn-threshold-dbm>-7.30</laser-tx-power-low-warn-threshold-dbm>
                <laser-rx-power-high-alarm-threshold-dbm>2.00</laser-rx-power-high-alarm-threshold-dbm>
                <laser-rx-power-low-alarm-threshold-dbm>-13.90</laser-rx-power-low-alarm-threshold-dbm>
                <laser-rx-power-high-warn-threshold-dbm>-1.00</laser-rx-power-high-warn-threshold-dbm>
                <laser-rx-power-low-warn-threshold-dbm>-9.90</laser-rx-power-low-warn-threshold-dbm>"""


def lane(i: int, tx: str, rx: str) -> str:
    return f"""
                <optics-diagnostics-lane-values>
                    <lane-index>{i}</lane-index>
                    <laser-bias-current>40.0</laser-bias-current>
                    <laser-output-power>0.9</laser-output-power>
                    <laser-output-power-dbm>{tx}</laser-output-power-dbm>
                    <laser-rx-optical-power>0.8</laser-rx-optical-power>
                    <laser-rx-optical-power-dbm>{rx}</laser-rx-optical-power-dbm>
                    <laser-bias-current-high-alarm>off</laser-bias-current-high-alarm>
                </optics-diagnostics-lane-values>"""


OPTICS_ANSWER = reply("""\
    <interface-information xmlns="http://xml.juniper.net/junos/24.4R1/junos-interface" junos:style="normal">
        <physical-interface>
            <name>xe-0/1/0</name>
            <optics-diagnostics>
                <laser-bias-current>6.6</laser-bias-current>
                <laser-output-power>0.52</laser-output-power>
                <laser-output-power-dbm>-2.80</laser-output-power-dbm>
                <module-temperature junos:celsius="33.5">33 degrees C / 92 degrees F</module-temperature>
                <module-voltage>3.31</module-voltage>
                <rx-signal-avg-optical-power>0.44</rx-signal-avg-optical-power>
                <rx-signal-avg-optical-power-dbm>-3.54</rx-signal-avg-optical-power-dbm>""" + THRESHOLDS + """
            </optics-diagnostics>
        </physical-interface>
        <physical-interface>
            <name>ge-0/0/0</name>
        </physical-interface>
        <physical-interface>
            <name>xe-0/1/1</name>
            <optics-diagnostics>
                <laser-output-power-dbm>-2.10</laser-output-power-dbm>
                <module-temperature>29 degrees C / 84 degrees F</module-temperature>
                <rx-signal-avg-optical-power-dbm>- Inf</rx-signal-avg-optical-power-dbm>
            </optics-diagnostics>
        </physical-interface>
        <physical-interface>
            <name>et-0/0/48</name>
            <optics-diagnostics>
                <module-temperature junos:celsius="41">41 degrees C / 106 degrees F</module-temperature>
                <module-voltage>3.29</module-voltage>""" + THRESHOLDS
                       + lane(0, "-1.20", "-2.30") + lane(1, "-1.10", "-15.40") + lane(2, "-1.30", "-2.90")
                       + lane(3, "-1.25", "- Inf") + """
            </optics-diagnostics>
        </physical-interface>
    </interface-information>""")


def test_optics_on_the_real_answer_is_an_empty_list(folder: Path) -> None:
    assert optics(SW1) == []
    assert sent() == [OPTICS]


def test_optics_hand_written(folder: Path) -> None:
    put(folder, "sw1", OPTICS, OPTICS_ANSWER)
    rs = optics(SW1)
    dbm = lambda v: Power(v, "dBm")  # noqa: E731
    assert [(r.port.short, r.lane) for r in rs] == [
        ("et-0/0/48", 0), ("et-0/0/48", 1), ("et-0/0/48", 2), ("et-0/0/48", 3), ("xe-0/1/0", None), ("xe-0/1/1", None)]
    one = rs[4]  # a single-lane optic
    assert (one.tx, one.rx, one.temperature, one.status) == (dbm(-2.8), dbm(-3.54), 33.5, "ok")
    assert (one.rx_low, one.rx_high, one.tx_low, one.tx_high) == (dbm(-13.9), dbm(2.0), dbm(-11.3), dbm(1.7))
    assert one.port == Intf.exact("xe-0/1/0")
    dark = rs[5]  # no thresholds, no light, temperature from the text
    assert dark.rx is not None and dark.rx.value == float("-inf") and dark.status == "no light"
    assert dark.temperature == 29.0 and dark.rx_low is None
    assert [r.status for r in rs[:4]] == ["ok", "low", "ok", "no light"]
    assert [r.rx for r in rs[:3]] == [dbm(-2.3), dbm(-15.4), dbm(-2.9)]
    assert all(r.temperature == 41.0 and r.rx_low == dbm(-13.9) for r in rs[:4])  # the module's values, on each lane


def test_cisco_readings_have_no_lane() -> None:
    from bogolang.optics import OpticReading
    assert OpticReading(Intf("Te1/0/1"), None, None, None, None, None, None, None, "unknown").lane is None


# --- snapshot ------------------------------------------------------------------------------------

def test_snapshot_on_the_real_answers(folder: Path, tmp_path: Path) -> None:
    s = snapshot(SW1)
    assert sent() == [ROUTES, LLDP, TERSE, CONFIG]
    # changed 2026-12-14 (DESIGN.md 91.10 1f-6, X168): the two inet6.0 routes follow the 7 IPv4 ones
    assert (len(s.routes), len(s.neighbors), len(s.config.lines)) == (9, 0, 89)
    rows = {r["interface"]: (r["ip_address"], r["status"], r["proto"]) for r in s.interfaces}
    assert len(rows) == 56  # 35 physical and 21 logical interfaces
    assert rows["ge-0/0/2"] == ("", "down", "down")
    assert rows["ge-0/0/2.0"] == ("192.0.2.1/30", "up", "down")  # as Junos writes it, with its length
    assert rows["irb.10"] == ("198.51.100.1/24", "up", "up")
    assert rows["fxp0.0"] == ("192.0.2.14/24", "up", "up")
    assert rows["lo0.16384"] == ("127.0.0.1", "up", "up")
    assert rows["ge-0/0/0.0"] == ("", "up", "up")  # a switching port has no address
    # routes(snapshot) gives what routes(device) gives: since DESIGN.md 91.10 1c-1 the device's table holds inet6.0
    # too, and since 1f-a (2026-12-14, 1f-10) a snapshot holds it as well
    assert [str(r) for r in routes(s)] == [str(r) for r in routes(SW1)]
    path = tmp_path / "before.json"
    s.save(str(path))
    again = load_snapshot(str(path))
    assert again == s and not compare(s, again)


def test_snapshot_compare_sees_a_port_come_up(folder: Path) -> None:
    before = snapshot(SW1)
    terse = real(TERSE).replace("<name>ge-0/0/3</name>\n            <admin-status>up</admin-status>\n"
                                "            <oper-status>down</oper-status>",
                                "<name>ge-0/0/3</name>\n            <admin-status>up</admin-status>\n"
                                "            <oper-status>up</oper-status>")
    assert terse != real(TERSE)
    put(folder, "sw1", TERSE, terse)
    d = compare(before, snapshot(SW1))
    assert [(a["interface"], a["proto"], b["proto"]) for a, b in d.interfaces_changed] == [("ge-0/0/3", "down", "up")]
    assert not d.routes_added and not d.routes_removed and not d.config


# --- logs ----------------------------------------------------------------------------------------

def test_logs_on_the_real_answer(folder: Path) -> None:
    ev = logs(SW1, zone="UTC")
    assert sent() == [LOG]
    assert len(ev) == 198  # 202 lines: the pager line, the blank line, 2 "last message repeated" are not events
    assert all(e.device == "sw1" and e.time is not None and e.time.to_python().year == 2026 for e in ev)
    first = ev[0]
    assert (first.facility, first.severity, first.mnemonic, first.code) == ("sshd", None, "", "")
    assert first.message == "Disconnected from user root 192.0.2.4 port 39718"
    assert first.time is not None and first.time.to_python().isoformat() == "2026-11-18T07:36:33+00:00"
    jtask = ev[2]
    assert (jtask.facility, jtask.severity, jtask.mnemonic) == ("rpd", None, "JTASK_IO_CONNECT_FAILED")
    assert jtask.message.startswith("unix:/var/run/japi_rmopd_ac")
    commit = next(e for e in ev if e.mnemonic == "UI_COMMIT")
    assert (commit.facility, commit.severity, commit.code) == ("mgd", None, "UI_COMMIT")
    hwm = ev[-2]  # explicit-priority: the severity is written
    assert (hwm.facility, hwm.severity, hwm.mnemonic, hwm.code) == ("rpd", 5, "RPD_RT_HWM_NOTICE", "DAEMON-5-RPD_RT_HWM_NOTICE")
    assert hwm.message == "New FIB highwatermark for routes: 5 [2026-11-18 08:23:32]"
    last = ev[-1]  # after the pager line
    assert (last.facility, last.severity, last.mnemonic, last.code) == ("sshd", 6, "", "AUTH-6")
    assert last.message == "Accepted password for bogo from 198.51.100.50 port 64269 ssh2"
    kern = next(e for e in ev if e.facility == "kernel")
    assert (kern.severity, kern.code) == (3, "KERN-3")
    alarm = [e for e in ev if e.facility == "alarmd"]  # a program with no process number
    assert (alarm[0].severity, alarm[0].mnemonic) == (None, "ALARMD_CLEAR_ALERT")
    assert (alarm[-1].severity, alarm[-1].mnemonic) == (5, "ALARMD_SET_ALERT")
    assert sum(e.severity is None for e in ev) == 160
    assert "sshd" in repr(first)


def test_logs_refuses_an_error_answer(folder: Path) -> None:
    put(folder, "sw1", LOG, "error: could not open 'messages': Permission denied\n")
    with pytest.raises(RuntimeError, match=r"^sw1 did not answer 'show log messages [|] no-more' as asked: "
                                           r"it said 'error: could not open 'messages': Permission denied'\.$"):
        logs(SW1)


def test_read_logs_on_a_saved_junos_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_NOW", "2026-11-18T09:00:00+01:00")
    ev = read_logs(str(REAL / _FILES[LOG]), zone="UTC")
    assert len(ev) == 198
    assert ev[0].device == "" and ev[-1].device == "lab-sw1"  # the host name, when the line has one
    assert (ev[-1].facility, ev[-1].severity) == ("sshd", 6)


def test_read_logs_keeps_cisco_lines_for_the_cisco_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_NOW", "2026-11-17T10:00:00+01:00")
    f = tmp_path / "mixed.log"
    f.write_text("Nov 17 09:20:41 r1 r1: 000123: *Nov 17 09:20:40: %LINK-3-UPDOWN: Interface Gi0/1, changed state to down\n"
                 "Nov 17 09:20:43 LAB-SW1 %SYS-5-RESTART: System restarted --\n"
                 "Nov 17 09:20:44  edge-1 mgd[3301]: UI_COMMIT: User 'ops' requested 'commit' operation\n",
                 encoding="utf-8")
    ev = read_logs(str(f), zone="UTC")
    assert [(e.device, e.facility, e.severity, e.mnemonic) for e in ev] == [
        ("r1", "LINK", 3, "UPDOWN"), ("LAB-SW1", "SYS", 5, "RESTART"), ("edge-1", "mgd", None, "UI_COMMIT")]


# --- the checker: a severity may be unknown ------------------------------------------------------

def test_checker_refuses_a_comparison_with_an_unknown_severity(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        d = Device(name="sw1", ip=192.0.2.14, platform="junos")
        for e in logs(d):
            if e.severity <= 3:
                print(e.message)
        """)})
    assert not b.ok and ("main.bogo", 7) in where(b), show(b)


def test_checker_accepts_a_comparison_that_says_what_none_does(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main("""\
        d = Device(name="sw1", ip=192.0.2.14, platform="junos")
        for e in logs(d):
            if e.severity is not None and e.severity <= 3:
                print(e.message)
        """)})
    assert b.ok, show(b)


# --- two real switches joined by one cable (DESIGN.md 37) -----------------------------------------------

def _two(folder: Path) -> list[Device]:
    a = Device(name="lab-sw1", ip=IP("192.0.2.14"), platform="junos")
    b = Device(name="lab-sw2", ip=IP("192.0.2.15"), platform="junos")
    for d in (a, b):
        put(folder, d.name, LLDP, (REAL / f"{d.name}_show_lldp_neighbors_detail_display_xml.txt").read_text(encoding="utf-8"))
    return [a, b]


def test_real_neighbour_gives_name_platform_and_address(folder: Path) -> None:
    a, b = _two(folder)
    (n,) = neighbors(a)
    assert (n.device, str(n.local_port), n.name, n.source) == ("lab-sw1", "ge-0/0/0", "lab-sw2", "lldp")
    assert n.ip == IP("192.0.2.15") and n.platform.startswith("Juniper Networks, Inc. ex9214")
    # by default Junos announces its port as a number and a description, not as a name
    assert n.port == "access port, users"
    # the second switch hears eight ports of the first on its one port: one neighbour per local port and name
    assert [(str(m.local_port), m.name) for m in neighbors(b)] == [("ge-0/0/0", "lab-sw1")]


def test_real_cable_is_one_link_with_both_port_names(folder: Path) -> None:
    t = topology(_two(folder))
    assert t.failed == [] and t.nodes == ["lab-sw1", "lab-sw2"]
    assert t.links == [Link("lab-sw1", "ge-0/0/0", "lab-sw2", "ge-0/0/0")]
