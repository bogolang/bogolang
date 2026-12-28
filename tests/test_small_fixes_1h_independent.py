"""Independent tests of step 1h of 0.4.0: the small fixes (SNMP over IPv6, tcping of each address,
Trace.host, ping with a source of the other family, listener from lists with IPv6, the bare IPv6
literal).

Written from the contract only (DESIGN.md 91.2 sections 0, 2, 7, 8, 9, 10 item 10, 11 X82 to X93, 12),
by a worker who never read the code of step 1h. The builder may not edit this file: a disagreement
goes to the orchestrator with both readings. The readings taken where the contract can be read two
ways are listed in the notes of the test writer, kept outside the repository, and marked READING here.

Two kinds of test:
- STAYS (names start with test_stays_): what Bogolang did before 1h and must keep (1h-2 "a 0.3.0
  replay folder answers as in 0.3.0", 1h-3, 1h-4 "the first address, as today"). They compare with
  tests/tables_1gh_golden/today.json, captured once by tests/tables_1gh_golden/capture.py.
- NEW (every other test): the behaviour of 1h. They fail today.

Nothing leaves this machine: saved answers under BOGO_REPLAY; a fake name lookup and a fake
socket.create_connection for tcping; a fake pysnmp transport that stops before any packet; a trace
to 127.0.0.1 only; listeners on 127.0.0.1 with the program as the only sender.
"""
from __future__ import annotations

import json
import os
import re
import socket
import sys
from pathlib import Path
from typing import Any, Callable

import pytest

from bogolang import device, icmp, reach
from bogolang.device import Device
from bogolang.net import IP
from bogolang.reach import Hop, ping, tcping, trace
from bogolang.units import Duration

from conftest import in_main, make_build, show

TESTS = Path(__file__).resolve().parent
GOLDEN = TESTS / "tables_1gh_golden"
sys.path.insert(0, str(GOLDEN))

import gh_answers as A  # noqa: E402

TODAY = json.loads((GOLDEN / "today.json").read_text(encoding="utf-8"))
NAME, H6, H4 = A.NAME, A.H6, A.H4


# --- helpers --------------------------------------------------------------------------------------

def unmask(value: Any, folder: Path) -> Any:
    if isinstance(value, str):
        return re.sub(r"<ANSWERS>([^ '\"]*)", lambda m: str(folder) + m[1].replace("/", os.sep), value)
    if isinstance(value, list):
        return [unmask(v, folder) for v in value]
    if isinstance(value, dict):
        return {k: unmask(v, folder) for k, v in value.items()}
    return value


def gold(key: str, folder: Path) -> dict[str, Any]:
    return unmask(TODAY["calls"][key], folder)


def record() -> list[list[Any]]:
    return [[e.device, e.command, e.ok, None if e.error is None else str(e.error)] for e in device.record()]


def outcome(fn: Callable[[], Any]) -> list[Any]:
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        return [type(e).__name__, str(e)]
    return ["returned"]


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[dict[str, str]], Path]:
    """Replay on, with an empty folder; returns a function that writes {relative path: text}."""
    folder = tmp_path / "answers"
    (folder / "reach").mkdir(parents=True)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_DRY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])

    def write(files: dict[str, str]) -> Path:
        for rel, text in files.items():
            p = folder / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(text)
        return folder
    return write


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_DRY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(device, "_RECORD", [])


def fake_names(monkeypatch: pytest.MonkeyPatch, addresses: list[str]) -> None:
    """The system's answer for any name: the addresses in this order (one entry each)."""
    def getaddrinfo(host: Any, *a: Any, **k: Any) -> list[Any]:
        out = []
        for x in addresses:
            if ":" in x:
                out.append((socket.AF_INET6, socket.SOCK_STREAM, 6, "", (x, 0, 0, 0)))
            else:
                out.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", (x, 0)))
        return out
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


class _Open:
    def __enter__(self) -> _Open:
        return self

    def __exit__(self, *a: object) -> None:
        return None

    def close(self) -> None:
        return None


def fake_connect(monkeypatch: pytest.MonkeyPatch, open_ones: set[str]) -> list[tuple[str, int, Any]]:
    """socket.create_connection that contacts nothing: opens for the addresses given, times out for
    the others. Returns the list of (address, port, timeout) tried, in order."""
    tried: list[tuple[str, int, Any]] = []

    def create_connection(address: tuple[str, int], timeout: Any = None, *a: Any, **k: Any) -> _Open:
        tried.append((address[0], address[1], timeout))
        if address[0] in open_ones:
            return _Open()
        raise socket.timeout("timed out")
    monkeypatch.setattr(socket, "create_connection", create_connection)
    return tried


def not_open(target: str, port: int = 22) -> list[Any]:
    return [target, f"tcping port {port}", False, "the port did not open"]


def opened(target: str, port: int = 22) -> list[Any]:
    return [target, f"tcping port {port}", True, ""]


RESOLVED = [NAME, "resolve", True, ""]


# ==================================================================================================
# 1h-2 tcping
# ==================================================================================================

def test_stays_X86_a_0_3_0_folder_with_the_first_address_only(saved: Callable[..., Path]) -> None:
    # X86, D48, section 10 item 6: False, one tcping row, no error (PF54)
    folder = saved({A.RES: A.RES_TEXT, A.tcp_file(H6): "closed\n"})
    g = gold("tcping X86", folder)
    assert tcping(NAME, 22) is g["result"] is False
    assert record() == g["record"]


def test_stays_X87_no_saved_answer_for_any_address_is_todays_error(saved: Callable[..., Path]) -> None:
    # X87: today's error naming the file of the first address. READING 1h-R2: the record is not
    # compared (today writes a tcping row with the error; 1h-2 says an address with no saved answer
    # writes no row).
    folder = saved({A.RES: A.RES_TEXT})
    g = gold("tcping X87", folder)
    assert outcome(lambda: tcping(NAME, 22)) == g["error"]
    # changed 2026-12-13 by ruling 91.9 H16 (P5): ruling H1 says error and record as 0.3.0, so the record is
    # compared too
    assert record() == g["record"]


def test_stays_tcping_of_one_address(saved: Callable[..., Path]) -> None:
    folder = saved({A.tcp_file(H4): "open\n"})
    g = gold("tcping one address", folder)
    assert tcping(IP(H4), 22) is True
    assert record() == g["record"]


def test_1h_2_replay_the_second_address_opens(saved: Callable[..., Path]) -> None:
    # X84 under --replay: each address in its order; True at the first that opens; one row per
    # address tried (PF53)
    saved({A.RES: A.RES_TEXT, A.tcp_file(H6): "closed\n", A.tcp_file(H4): "open\n"})
    assert tcping(NAME, 22) is True
    assert record() == [RESOLVED, not_open(H6), opened(H4)]


def test_1h_2_replay_both_closed(saved: Callable[..., Path]) -> None:
    # X85 under --replay: False, two rows
    saved({A.RES: A.RES_TEXT, A.tcp_file(H6): "closed\n", A.tcp_file(H4): "closed\n"})
    assert tcping(NAME, 22) is False
    assert record() == [RESOLVED, not_open(H6), not_open(H4)]


def test_1h_2_replay_an_address_with_no_saved_answer_is_not_tried(saved: Callable[..., Path]) -> None:
    # D48: an address with no saved answer is not tried and writes no row; the answer is made from the
    # saved answers in order
    saved({A.RES: A.RES_TEXT, A.tcp_file(H4): "open\n"})
    assert tcping(NAME, 22) is True
    assert record() == [RESOLVED, opened(H4)]


def test_X84_live_closed_ipv6_then_open_ipv4(live: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # X84: a closed ::1 and an open 127.0.0.1: True, two tcping rows, the addresses in the system's order
    fake_names(monkeypatch, ["::1", "127.0.0.1"])
    tried = fake_connect(monkeypatch, {"127.0.0.1"})
    assert tcping("loopback.example", 22, timeout=Duration(1, "s")) is True  # type: ignore[arg-type]
    assert [(a, p) for a, p, _ in tried] == [("::1", 22), ("127.0.0.1", 22)]
    rows = [r for r in record() if r[1].startswith("tcping")]
    assert rows == [not_open("::1"), opened("127.0.0.1")]


def test_X85_live_both_closed_waits_one_full_timeout_each(live: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # X85: False, two rows, two timeouts, each the full timeout given (PF53)
    fake_names(monkeypatch, ["::1", "127.0.0.1"])
    tried = fake_connect(monkeypatch, set())
    assert tcping("loopback.example", 22, timeout=Duration(3, "s")) is False  # type: ignore[arg-type]
    assert [(a, p) for a, p, _ in tried] == [("::1", 22), ("127.0.0.1", 22)]
    assert [float(t) for _, _, t in tried] == [3.0, 3.0]
    assert [r for r in record() if r[1].startswith("tcping")] == [not_open("::1"), not_open("127.0.0.1")]


def test_stays_live_the_first_that_opens_ends_the_tries(live: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # stays in substance (today tries only the first), here with the new record and order checked
    fake_names(monkeypatch, ["127.0.0.1", "::1"])
    tried = fake_connect(monkeypatch, {"127.0.0.1"})
    assert tcping("loopback.example", 22) is True  # type: ignore[arg-type]
    assert [a for a, _, _ in tried] == ["127.0.0.1"]
    assert [r for r in record() if r[1].startswith("tcping")] == [opened("127.0.0.1")]


def test_1h_2_live_three_addresses_in_order(live: None, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_names(monkeypatch, ["::1", "127.0.0.2", "127.0.0.1"])
    tried = fake_connect(monkeypatch, {"127.0.0.1"})
    assert tcping("loopback.example", 22) is True  # type: ignore[arg-type]
    assert [a for a, _, _ in tried] == ["::1", "127.0.0.2", "127.0.0.1"]
    assert [r for r in record() if r[1].startswith("tcping")] == [
        not_open("::1"), not_open("127.0.0.2"), opened("127.0.0.1")]


# ==================================================================================================
# 1h-3 ping, 1h-6 ping(source=)
# ==================================================================================================

def test_stays_ping_of_a_name_uses_the_first_address(saved: Callable[..., Path]) -> None:
    # 1h-3: the first address, as today; PingResult.host names it
    folder = saved({A.RES: A.RES_TEXT, A.ping_file(H6): A.PING_JSON, A.ping_file(H4): A.PING_JSON})
    g = gold("ping name", folder)
    r = ping(NAME, count=3)  # type: ignore[arg-type]
    assert str(r.host) == g["result"]["host"] == H6 and str(r) == g["result"]["str"]
    assert record() == g["record"]


def m30(source: str, src_v: int, host: str) -> str:
    return (f"ping: the source {source} is an IPv{src_v} address and the host {host} has no IPv{src_v} address. "
            "Give a source of the same family as the host.")


def test_1h_6_a_name_pings_its_first_address_of_the_source_family(saved: Callable[..., Path]) -> None:
    # 1h-6: for a name, the first address of S's family is pinged (here the second address)
    saved({A.RES: A.RES_TEXT, A.ping_file(H4): A.PING_JSON})
    r = ping(NAME, count=3, source=IP("192.0.2.99"))  # type: ignore[arg-type]
    assert str(r.host) == H4
    assert [x[0] for x in record()] == [NAME, H4]


@pytest.mark.parametrize("host, source, words", [
    (H4, "2001:db8::99", m30("2001:db8::99", 6, H4)),
    (H6, "192.0.2.99", m30("192.0.2.99", 4, H6)),
], ids=["ipv4-host-ipv6-source", "ipv6-host-ipv4-source"])
def test_X89_M30_an_address_of_the_other_family_under_replay(saved: Callable[..., Path], host: str, source: str,
                                                              words: str) -> None:
    # X89: M30 before anything is sent; no ping row. READING 1h-R4: a ValueError; also under --replay
    saved({A.ping_file(H4): A.PING_JSON, A.ping_file(H6): A.PING_JSON})
    assert outcome(lambda: ping(IP(host), count=3, source=IP(source))) == ["ValueError", words]
    assert record() == []


def test_X89_M30_a_name_with_no_address_of_the_source_family(saved: Callable[..., Path]) -> None:
    saved({A.RES: f"{H4}\n", A.ping_file(H4): A.PING_JSON})
    got = outcome(lambda: ping(NAME, count=3, source=IP("2001:db8::99")))  # type: ignore[arg-type]
    assert got == ["ValueError", m30("2001:db8::99", 6, NAME)]
    assert [x for x in record() if x[1] == "ping"] == []


def test_X89_M30_live_before_any_probe(live: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # X89, PF50: live, nothing is sent (the probe functions fail the test if called)
    def boom(*a: object, **k: object) -> object:
        raise AssertionError("a probe was sent before the source was refused")
    monkeypatch.setattr(icmp, "echo_many", boom)
    monkeypatch.setattr(icmp, "trace_hops", boom)
    got = outcome(lambda: ping(IP("127.0.0.1"), count=1, source=IP("::1")))
    assert got == ["ValueError", m30("::1", 6, "127.0.0.1")]
    assert record() == []


# ==================================================================================================
# 1h-4 trace returns a Trace
# ==================================================================================================

def check_trace(t: Any, host: str, hops: list[str] | None = None) -> None:
    """X88: a Trace, a subclass of list[Hop], with host the address traced; equal to the list of its
    hops; list(t) and a slice are plain lists without host (PF55)."""
    assert isinstance(t, list) and type(t) is not list and type(t).__name__ == "Trace"
    assert t.host == IP(host) and isinstance(t.host, IP)
    assert t == list(t)
    assert all(isinstance(h, Hop) for h in t)
    if hops is not None:
        assert [str(h) for h in t] == hops
    plain = list(t)
    assert type(plain) is list and not hasattr(plain, "host")
    assert type(t[:1]) is list and not hasattr(t[:1], "host")
    with pytest.raises(AttributeError):  # READING 1h-R6: read-only means an assignment raises AttributeError
        t.host = IP("192.0.2.250")


@pytest.mark.parametrize("key, files, call, host", [
    ("trace json", {A.trace_file(H4): A.TRACE_JSON}, lambda: trace(IP(H4)), H4),
    ("trace text", {A.trace_file(H4): A.LINUX_TRACE}, lambda: trace(IP(H4)), H4),
    ("trace name", {A.RES: A.RES_TEXT, A.trace_file(H6): A.TRACE_JSON6}, lambda: trace(NAME), H6),
], ids=["saved-json", "saved-text", "name-first-address"])
def test_stays_trace_hops_and_record(saved: Callable[..., Path], key: str, files: dict[str, str],
                                     call: Callable[[], Any], host: str) -> None:
    folder = saved(files)
    g = gold(key, folder)
    t = call()
    assert [str(h) for h in t] == g["result"]["hops"]
    assert record() == g["record"]


@pytest.mark.parametrize("key, files, call, host", [
    ("trace json", {A.trace_file(H4): A.TRACE_JSON}, lambda: trace(IP(H4)), H4),
    ("trace text", {A.trace_file(H4): A.LINUX_TRACE}, lambda: trace(IP(H4)), H4),
    ("trace name", {A.RES: A.RES_TEXT, A.trace_file(H6): A.TRACE_JSON6}, lambda: trace(NAME), H6),
], ids=["saved-json", "saved-text", "name-first-address"])
def test_X88_trace_from_a_saved_answer_is_a_Trace_with_host(saved: Callable[..., Path], key: str,
                                                            files: dict[str, str], call: Callable[[], Any],
                                                            host: str) -> None:
    folder = saved(files)
    check_trace(call(), host, gold(key, folder)["result"]["hops"])


def test_X88_trace_live_is_a_Trace_with_host(live: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # live, to this machine only (conftest refuses any other target); a name given by the fake lookup
    fake_names(monkeypatch, ["127.0.0.1"])
    t = trace("loopback.example", max_hops=2, probes=1, timeout=Duration(1, "s"))  # type: ignore[arg-type]
    check_trace(t, "127.0.0.1")


def build(tmp_path: Path, key: str) -> Any:
    return make_build(tmp_path, {"main.bogo": A.PROGRAMS[key]})


def gold_check(key: str) -> dict[str, Any]:
    return TODAY["checks"][key]


@pytest.mark.parametrize("key", ["trace annotated", "trace list unannotated", "listener v4 only"])
def test_stays_check_passes(tmp_path: Path, key: str) -> None:
    # X88: bogo check passes x: list[Hop] = trace(h) and an unannotated list of traces, as today
    b = build(tmp_path, key)
    assert b.ok and gold_check(key)["ok"], show(b)
    assert [[d.level, d.line, d.message, d.hint] for d in b.diags] == gold_check(key)["diags"]


def test_1h_4_check_knows_Trace_host(tmp_path: Path) -> None:
    # changed 2026-12-13 by ruling 91.9 H13: trace() keeps its declared type list[Hop], as 0.3.0, so the check
    # refuses trace(h).host as 0.3.0 did (the golden); a program reads host through Trace.of or isinstance
    b = build(tmp_path, "trace host")
    assert [[d.level, d.line, d.message, d.hint] for d in b.diags] == gold_check("trace host")["diags"], show(b)
    b = make_build(tmp_path / "of", {"main.bogo": in_main(
        "t = trace(192.0.2.10)\nh: IP = Trace.of(t).host\nif isinstance(t, Trace):\n    g: IP = t.host\n"
        "    print(g)\nprint(h)\n")})
    assert b.ok, show(b)


# ==================================================================================================
# 1h-1 SNMP
# ==================================================================================================

class _Stop(Exception):
    pass


@pytest.fixture
def transports(monkeypatch: pytest.MonkeyPatch, live: None) -> list[tuple[str, Any]]:
    """The two pysnmp transports replaced by fakes that note the address and stop: no packet."""
    pytest.importorskip("pysnmp")
    from pysnmp.hlapi.v3arch import asyncio as h  # type: ignore[import-untyped]

    from test_snmp import _fake_keyring
    from bogolang import snmp
    _fake_keyring(monkeypatch)
    snmp.store_snmp_login("default", {"version": "2c", "community": "community-example"})
    made: list[tuple[str, Any]] = []

    def fake(kind: str) -> type:
        class T:
            @classmethod
            async def create(cls, address: Any, *a: Any, **k: Any) -> Any:
                made.append((kind, address))
                raise _Stop("stopped before any packet")

            def __init__(self, address: Any, *a: Any, **k: Any) -> None:
                made.append((kind, address))
                raise _Stop("stopped before any packet")
        return T

    monkeypatch.setattr(h, "UdpTransportTarget", fake("Udp"))
    monkeypatch.setattr(h, "Udp6TransportTarget", fake("Udp6"))
    return made


def test_stays_snmp_ipv4_device_uses_UdpTransportTarget(transports: list[tuple[str, Any]]) -> None:
    from bogolang.snmp import snmp_get
    d = Device(name="R4", ip=IP("192.0.2.20"), platform="iosxe")
    outcome(lambda: snmp_get(d, "1.3.6.1.2.1.1.5.0"))
    assert transports[:1] == [("Udp", ("192.0.2.20", 161))]


def test_X82_snmp_ipv6_device_uses_Udp6TransportTarget(transports: list[tuple[str, Any]]) -> None:
    from bogolang.snmp import snmp_get
    d = Device(name="R6", ip=IP("2001:db8::20"), platform="iosxe")
    outcome(lambda: snmp_get(d, "1.3.6.1.2.1.1.5.0"))
    assert transports[:1] == [("Udp6", ("2001:db8::20", 161))]


def test_X83_snmp_address_with_a_zone_is_M29(transports: list[tuple[str, Any]]) -> None:
    # X83: M29 before any transport is made. READING 1h-R5: a ValueError.
    from bogolang.snmp import snmp_get
    d = Device(name="R6", ip=IP("fe80::1%eth0"), platform="iosxe")
    got = outcome(lambda: snmp_get(d, "1.3.6.1.2.1.1.5.0"))
    assert got == ["ValueError", "snmp: the address fe80::1%eth0 of R6 holds a zone. SNMP to a link-local address "
                   "is not supported in this version. Give its global address."]
    assert transports == []


# ==================================================================================================
# 1h-7 listener from lists (X90, X91, X92)
# ==================================================================================================

# Changed 2026-12-16 by step 3a of 0.4.0 (DESIGN.md 91.20): the listeners hear IPv6, so M31a, M31b and M31c
# are removed. The cases below keep their names (X90, X91, X92, H11, H15) and now say that nothing is said.

def no_listener_warning(b: Any) -> bool:
    return not [d for d in b.diags if d.level == "warning" and ("listeners" in d.message or "IPv6" in d.message)]


@pytest.mark.parametrize("key", ["listener mixed", "listener v6 only"])
def test_X91_M31a_at_bogo_check(tmp_path: Path, key: str) -> None:
    # X91 since 3a: a literal IPv6 value in an on ... from list passes the check with no warning
    b = build(tmp_path, key)
    assert b.ok and no_listener_warning(b), show(b)


@pytest.mark.parametrize("froms", ['ip"2001:db8::/32", 192.0.2.1', 'ip"2001:db8::5", ip"2001:db8::/48"'])
def test_H11_M31a_net_words_and_every_entry_ipv6(tmp_path: Path, froms: str) -> None:
    b = make_build(tmp_path, {"main.bogo": A.listener(froms)})
    assert b.ok and no_listener_warning(b), show(b)


def _listen_prog(froms: str, port: int, wait: str = "10s") -> str:
    from test_listen import prog
    return prog(f"""\
        r6: Device = Device(name="r6", ip=ip"2001:db8::5")
        on syslog port PORT from [{froms}] as e:
            print("got", e.message)
            stop_listening()
        """, f"""\
        Tool.send_udp(PORT, b"<14>Nov 17 08:00:00 r9 hello")
        Tool.show_counts(listen({wait}))
        """, PORT=port)


def test_stays_X90_a_mixed_list_runs_and_handles_the_ipv4_sender(tmp_path: Path) -> None:
    from test_listen import _both, _build_and_run, _out, free_port
    p = _build_and_run(tmp_path, _listen_prog("r6, 127.0.0.1", free_port()))
    assert p.returncode == 0, _both(p)
    assert _out(p) == ["got hello"], _both(p)


def test_X90_M31b_once_before_the_listener_opens(tmp_path: Path) -> None:
    # X90 since 3a: no line names the IPv6 entries; the listener runs and handles the IPv4 sender
    from test_listen import _both, _build_and_run, _out, free_port
    port = free_port()
    p = _build_and_run(tmp_path, _listen_prog('r6, ip"2001:db8::6", ip"2001:db8::/48", 127.0.0.1', port))
    assert p.returncode == 0, _both(p)
    assert _out(p) == ["got hello"], _both(p)
    assert "in from are IPv6" not in p.stderr, _both(p)
    assert [x for x in p.stderr.splitlines() if x.startswith("bogo: listening for syslog")], _both(p)


def test_X92_M31c_every_entry_ipv6(tmp_path: Path) -> None:
    # X92 since 3a: a list of IPv6 entries only starts; the IPv4 packet sent is not from them
    from test_listen import _both, _build_and_run, _counts, free_port
    p = _build_and_run(tmp_path, _listen_prog('r6, ip"2001:db8::6"', free_port(), "2s"))
    assert p.returncode == 0, _both(p)
    assert "every entry of from is IPv6" not in p.stderr, _both(p)
    assert [(c["received"], c["not_from"], c["handled"]) for c in _counts(p)] == [(1, 1, 0)], _both(p)


# ==================================================================================================
# 1h-8 the bare IPv6 literal (X93)
# ==================================================================================================

M32 = ('this is not valid syntax. If this is an IPv6 address, write it in quotes after ip, for example '
       'ip"2001:db8::1".')


@pytest.mark.parametrize("key", ["syntax 1:2", "syntax two colons and a letter", "syntax time"])
def test_stays_X93_texts_that_are_not_M32_keep_their_error(tmp_path: Path, key: str) -> None:
    # 1h-8: one colon only, or a letter that is not a hex digit: not M32. "syntax time" added 2026-12-13 by
    # ruling 91.9 H14: 10:30:00 is not a valid IPv6 address, so it keeps its own error
    b = build(tmp_path, key)
    assert not b.ok
    assert [[d.level, d.line, d.message, d.hint] for d in b.diags] == gold_check(key)["diags"]


@pytest.mark.parametrize("key", ["syntax v6", "syntax v6 in a call", "syntax v6 dotted"])  # 91.9 H14: not time
def test_X93_M32(tmp_path: Path, key: str) -> None:
    # X93: two or more colons and only hex digits, colons and dots: M32 in place of the bare words.
    # READING 1h-R9: the whole M32 sentence is the message of the error (the 'error: ' is the level).
    b = build(tmp_path, key)
    assert not b.ok
    errors = [d for d in b.diags if d.level == "error"]
    assert len(errors) == 1, show(b)
    assert errors[0].message == M32, show(b)
    assert errors[0].line == gold_check(key)["diags"][0][1]


# ==================================================================================================
# Added 2026-12-13 by the rulings on the merge and the code review of steps 1g and 1h (DESIGN.md 91.9
# H13 to H16, and the review's planted faults that this file did not catch). Reversible by the owner.
# Written from the words of the rulings, not from the code.
# ==================================================================================================

# --- H13: trace() keeps its declared type list[Hop]; Trace.of ----------------------------------------

H13_PROGRAMS = {  # 0.3.0 programs that hold the result of trace() and give the variable another list
    "slice": "hops = trace(192.0.2.10)\nhops = hops[1:]\nprint(len(hops))\n",
    "empty": "hops = trace(192.0.2.10)\nif len(hops) > 3:\n    hops = []\nprint(len(hops))\n",
    "sorted": "hops = trace(192.0.2.10)\nhops = sorted(hops, key=lambda h: h.number)\nprint(len(hops))\n",
    "comprehension": "hops = trace(192.0.2.10)\nhops = [h for h in hops if h.ip is not None]\nprint(len(hops))\n",
    "plus": "hops = trace(192.0.2.10)\nhops = hops + []\nprint(len(hops))\n",
    "list": "all = [trace(192.0.2.10)]\nall.append([])\nprint(len(all))\n",
    "dict": 'd = {"a": trace(192.0.2.10)}\nd["b"] = []\nprint(len(d))\n',
}


@pytest.mark.parametrize("key", list(H13_PROGRAMS))
def test_H13_programs_of_0_3_0_pass_the_check(tmp_path: Path, key: str) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(H13_PROGRAMS[key])})
    assert b.ok and not [d for d in b.diags if d.level == "error"], show(b)


TRACE_OF = ("Trace.of: this list of hops is not the one trace() gave, so it has no host.")


@pytest.mark.parametrize("files, call, host", [
    ({A.trace_file(H4): A.TRACE_JSON}, lambda: trace(IP(H4)), H4),
    ({A.RES: A.RES_TEXT, A.trace_file(H6): A.TRACE_JSON6}, lambda: trace(NAME), H6),
], ids=["address", "name"])
def test_H13_Trace_of(saved: Callable[..., Path], files: dict[str, str], call: Callable[[], Any],
                      host: str) -> None:
    # Trace.of gives the same object for the result of trace(), a ValueError for a plain list
    from bogolang.reach import Trace
    saved(files)
    t = call()
    assert Trace.of(t) is t and Trace.of(t).host == IP(host)
    for plain in (t[1:], t[:], list(t), [], [t[0]]):
        with pytest.raises(ValueError) as e:
            Trace.of(plain)
        assert type(e.value) is ValueError and str(e.value).startswith(TRACE_OF)


def test_H13_H6_Trace_is_a_built_in_name(tmp_path: Path) -> None:
    # a program names Trace without an import (planted fault H21 of the review)
    b = make_build(tmp_path, {"main.bogo": in_main("t: list[Hop] = []\nprint(isinstance(t, Trace))\n")})
    assert b.ok, show(b)


# --- H14: M32 when, and only when, the text at the error is a valid IPv6 address or network ------------

@pytest.mark.parametrize("line", ["x = fe80::20c:29ff:fe9c:1", "x = 2001:db8:1a::1", "x = 2001:0db8::1",
                                  "x = 2001:db8::/32", "print(2001:db8::1)", "x = cafe::", "x = 2001:db8::1g"],
                         ids=["eui64-before-unit", "hex-word-before-unit", "leading-zero", "network", "call",
                              "ends-in-colons", "run-of-hex-digits-only"])
def test_H14_M32(tmp_path: Path, line: str) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(line + "\n")})
    errors = [d for d in b.diags if d.level == "error"]
    assert [(d.line, d.message) for d in errors] == [(5, M32)], show(b)


@pytest.mark.parametrize("line", ["d = {1:2:3}", "x = 192.0.2.1:80:1", "t = 10:30:00", "x = 2001:dbz::1",
                                  "x = 192.0.2.1 192.0.2.2", "x = 2001:db8::/129"],
                         ids=["dict", "ipv4-port", "time", "not-hex", "ipv4-is-not-ipv6", "prefix-too-long"])
def test_H14_no_M32_for_text_that_is_not_IPv6(tmp_path: Path, line: str) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(line + "\n")})
    assert not b.ok
    assert M32 not in [d.message for d in b.diags], show(b)


def test_H14_no_M32_in_a_def(tmp_path: Path) -> None:
    text = "edition 2027\nclass Main:\n    @staticmethod\n    def f(a:b:c) -> None:\n        pass\n"
    b = make_build(tmp_path, {"main.bogo": text})
    assert not b.ok and M32 not in [d.message for d in b.diags], show(b)


@pytest.mark.parametrize("body", ["a = [1, 2, 3, 4]\nx = a[1:2:3]\nprint(x)\n", "m = aa:bb:cc:dd:ee:ff\nprint(m)\n"],
                         ids=["slice", "mac"])
def test_H14_a_valid_program_gets_no_message(tmp_path: Path, body: str) -> None:
    b = make_build(tmp_path, {"main.bogo": in_main(body)})
    assert b.ok and not [d for d in b.diags if d.level == "error"], show(b)


# --- H15: the last sentence of M31a, three forms -------------------------------------------------------

def on_from(froms: str) -> str:
    return ("edition 2027\nclass Main:\n    p: IP = 192.0.2.1\n"
            f"    on syslog port 45514 from {froms} as e:\n"
            "        print(e)\n"
            "    @staticmethod\n    def main(args: list[str]) -> None:\n        pass\n")


@pytest.mark.parametrize("froms", [
    '[ip"2001:db8::5", ip"2001:db8::6"]', 'ip"2001:db8::5"', '[ip"2001:db8::5", 192.0.2.1]',
    '(ip"2001:db8::5", 192.0.2.1)', '[ip"2001:db8:0:0:0:0:0:5", 192.0.2.1]', '[ip"2001:db8::5", Main.p]',
    '[ip"2001:db8::5", Device(name="c6", ip=ip"2001:db8::6")]', '[ip"2001:db8::5", IP(f"192.0.2.{1}")]',
], ids=["all-v6", "alone", "with-v4", "tuple", "full-form", "variable", "device", "fstring"])
def test_H15_M31a_last_sentence(tmp_path: Path, froms: str) -> None:
    # H15 since 3a: no M31a, so no last sentence in any form
    b = make_build(tmp_path, {"main.bogo": on_from(froms)})
    assert b.ok and no_listener_warning(b), show(b)


# --- 1h-1, 1h-6, 1h-7: the review's planted faults ------------------------------------------------------

def test_1h_1_M29_for_a_zone_not_for_link_local(transports: list[tuple[str, Any]]) -> None:
    # M29 is said for an address with a zone; a link-local address with no zone goes to the IPv6 transport
    from bogolang.snmp import snmp_get
    outcome(lambda: snmp_get(Device(name="R6", ip=IP("fe80::1"), platform="iosxe"), "1.3.6.1.2.1.1.5.0"))
    assert transports[:1] == [("Udp6", ("fe80::1", 161))]
    got = outcome(lambda: snmp_get(Device(name="R7", ip=IP("2001:db8::1%eth0"), platform="iosxe"), "1.3.6.1.2.1.1.5.0"))
    assert got == ["ValueError", "snmp: the address 2001:db8::1%eth0 of R7 holds a zone. SNMP to a link-local "
                   "address is not supported in this version. Give its global address."]


def test_1h_6_ping_all_M30(saved: Callable[..., Path]) -> None:
    # 91.9 H7: M30 applies to ping_all too, before anything is sent
    from bogolang.reach import ping_all
    saved({A.ping_file(H4): A.PING_JSON})
    got = outcome(lambda: ping_all([IP(H4)], count=3, source=IP("2001:db8::99")))
    assert got == ["ValueError", m30("2001:db8::99", 6, H4)]
    assert record() == []


def test_X92_M31c_one_entry_alone(tmp_path: Path) -> None:
    # since 3a: a list of one IPv6 entry starts and ends normally
    from test_listen import _both, _build_and_run, free_port
    p = _build_and_run(tmp_path, _listen_prog('ip"2001:db8::6"', free_port(), "2s"))
    assert p.returncode == 0 and "ValueError" not in p.stderr, _both(p)


def test_X90_M31b_on_standard_error_only_with_its_count(tmp_path: Path) -> None:
    # since 3a: no M31b on either stream
    from test_listen import _both, _build_and_run, _out, free_port
    p = _build_and_run(tmp_path, _listen_prog('r6, 127.0.0.1, 192.0.2.1', free_port()))
    assert p.returncode == 0, _both(p)
    assert _out(p) == ["got hello"], _both(p)
    assert "in from are IPv6" not in p.stdout + p.stderr, _both(p)
