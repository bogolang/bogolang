"""Listeners: on syslog|trap|netflow, listen(), stop_listening() (DESIGN.md 29.1, 29.5 to 29.8, 29.11).

Written from the contract, not the code. Every packet goes to 127.0.0.1 or ::1 on a high port picked
free by the test; the sender is the program under test itself, so every source is 127.0.0.1 or ::1.
A test that needs ::1 skips, with its reason, on a machine that has none (DESIGN.md 91.20, P3-G1).
Some tests hold a port without sending anything. Since step 3a a listener with no `address` refuses a
port held on 0.0.0.0, 127.0.0.1, :: or ::1 alike ("another program already holds it"). Observed on
Windows, where it needs SO_EXCLUSIVEADDRUSE; inferred on Linux until its suite runs (91.20, S3a-11).
"""
from __future__ import annotations

import csv
import ipaddress
import json
import os
import random
import re
import socket
import struct
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from conftest import PROJECT, code, make_build, show, where

# --- helpers of the test side --------------------------------------------------------------------


def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    p = int(s.getsockname()[1])
    s.close()
    return p


def v6_free_port() -> int:
    """A free UDP port on ::1, or a skip that says why: the tests of IPv6 listening (DESIGN.md 91.20) need the
    IPv6 loopback of this machine, and contact nothing else."""
    try:
        s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
        s.bind(("::1", 0))
    except OSError as e:
        pytest.skip(f"this machine has no IPv6 loopback ::1 ({e}), so a listener cannot be tried over IPv6 here")
    p = int(s.getsockname()[1])
    s.close()
    return p


@contextmanager
def held(port: int) -> Iterator[None]:
    """Hold a UDP port the way another program would (nothing is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", port))
    try:
        yield
    finally:
        s.close()


def _run(tmp_path: Path, env: dict[str, str] | None = None, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    root = tmp_path / "src"
    gen = tmp_path / "gen"
    full = {k: v for k, v in os.environ.items()
            if k not in ("BOGO_NOW", "BOGO_YES", "BOGO_DRY", "BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_RECORD")}
    full["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PROJECT), full.get("PYTHONPATH")]))
    full["PYTHONIOENCODING"] = "utf-8"
    full.update(env or {})
    return subprocess.run(
        [sys.executable, "-m", "bogolang._exec", str(root), str(gen), str(root / "main.bogo")],
        cwd=tmp_path, env=full, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def _build_and_run(tmp_path: Path, text: str, env: dict[str, str] | None = None,
                   timeout: float = 120) -> subprocess.CompletedProcess[str]:
    b = make_build(tmp_path, {"main.bogo": text})
    assert b.ok, show(b) + "\n" + text
    return _run(tmp_path, env, timeout)


def _out(p: subprocess.CompletedProcess[str], mark: str = "got") -> list[str]:
    """The lines a block or the program printed with a marker (the listener prints its own lines too)."""
    return [s.strip() for s in p.stdout.splitlines() if s.strip().startswith(mark + " ")]


COUNT_KEYS = ("kind", "port", "received", "handled", "not_from", "not_matching", "unreadable", "too_many")


def _counts(p: subprocess.CompletedProcess[str]) -> list[dict[str, Any]]:
    rows = []
    for line in _out(p, "count"):
        parts = line.split()[1:]
        assert len(parts) == len(COUNT_KEYS), line
        row: dict[str, Any] = {"kind": parts[0]}
        row.update({k: int(v) for k, v in zip(COUNT_KEYS[1:], parts[1:])})
        rows.append(row)
    return rows


def _both(p: subprocess.CompletedProcess[str]) -> str:
    return "STDOUT:\n" + p.stdout + "\nSTDERR:\n" + p.stderr


HEAD = """\
edition 2027
import socket
import time
"""

# The helpers every program of these tests uses, in a class of their own (DESIGN.md 56.1).
TOOL = """\
class Tool:
    snd: socket.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    @staticmethod
    def send_udp(port: int, data: bytes) -> None:
        Tool.snd.sendto(data, ("127.0.0.1", port))
    @staticmethod
    def show_counts(cs: list[ListenCount]) -> None:
        for c in cs:
            print("count", c.kind, c.port, c.received, c.handled, c.not_from, c.not_matching, c.unreadable, c.too_many)
"""


def prog(cls: str, main: str = "", top: str = "", **subst: object) -> str:
    """A program in the class form (DESIGN.md 56): `cls` is the body of class Main (fields and
    on blocks, which open when the class is read), `main` the body of its main method, `top`
    more imports. Inside a block a field is reached as Main.name (56.4)."""
    text = (HEAD + code(top) + TOOL + "class Main:\n" + textwrap.indent(code(cls), "    ")
            + "    @staticmethod\n    def main(args: list[str]) -> None:\n"
            + textwrap.indent(code(main) or "pass\n", "        "))
    for k, v in subst.items():
        text = text.replace(k, str(v))
    return text


def syslog_line(text: str, host: str = "r9", pri: int = 187) -> bytes:
    # 187 = facility local7 (23), severity 3
    return f"<{pri}>Nov 17 08:00:00 {host} {text}".encode()


def updown(n: int | str, host: str = "r9") -> bytes:
    return syslog_line(f"%LINK-3-UPDOWN: Interface Gi0/{n}, changed state to down", host)


def _trap(trap_oid: str, community: str = "public-test", inform: bool = False, request_id: int = 4242) -> bytes:
    pytest.importorskip("pysnmp")
    from pyasn1.codec.ber import encoder
    from pysnmp.proto import api

    v2c = api.v2c
    pdu = (v2c.InformRequestPDU if inform else v2c.SNMPv2TrapPDU)()
    v2c.apiPDU.set_defaults(pdu)
    v2c.apiPDU.set_request_id(pdu, request_id)
    v2c.apiPDU.set_varbinds(pdu, [
        (v2c.ObjectIdentifier("1.3.6.1.2.1.1.3.0"), v2c.TimeTicks(12345)),
        (v2c.ObjectIdentifier("1.3.6.1.6.3.1.1.4.1.0"), v2c.ObjectIdentifier(trap_oid)),
        (v2c.ObjectIdentifier("1.3.6.1.2.1.2.2.1.1.3"), v2c.Integer(3)),
    ])
    m = v2c.Message()
    v2c.apiMessage.set_defaults(m)
    v2c.apiMessage.set_community(m, community)
    v2c.apiMessage.set_pdu(m, pdu)
    return bytes(encoder.encode(m))


def _get_request() -> bytes:
    pytest.importorskip("pysnmp")
    from pyasn1.codec.ber import encoder
    from pysnmp.proto import api

    v2c = api.v2c
    pdu = v2c.GetRequestPDU()
    v2c.apiPDU.set_defaults(pdu)
    v2c.apiPDU.set_varbinds(pdu, [(v2c.ObjectIdentifier("1.3.6.1.2.1.1.5.0"), v2c.Null(""))])
    m = v2c.Message()
    v2c.apiMessage.set_defaults(m)
    v2c.apiMessage.set_community(m, "public-test")
    v2c.apiMessage.set_pdu(m, pdu)
    return bytes(encoder.encode(m))


def _v5(*recs: tuple[str, str, int, int, int, int, int]) -> bytes:
    """NetFlow version 5: (src, dst, src_port, dst_port, protocol, octets, packets) per record."""
    up, secs = 1_000_000, 1_700_000_000
    head = struct.pack("!HHIIIIBBH", 5, len(recs), up, secs, 0, 1, 0, 0, 0)
    body = b""
    for src, dst, sp, dp, proto, octets, pkts in recs:
        body += struct.pack("!4s4s4sHHIIIIHHxBBBHHBBxx",
                            ipaddress.ip_address(src).packed, ipaddress.ip_address(dst).packed,
                            ipaddress.ip_address("192.0.2.1").packed,
                            1, 2, pkts, octets, up - 2000, up, sp, dp, 0x1B, proto, 0, 0, 0, 24, 24)
    return head + body


FLOW_A = ("192.0.2.10", "198.51.100.20", 51000, 443, 6, 1500, 3)
FLOW_B = ("192.0.2.11", "198.51.100.21", 5060, 5060, 17, 900, 2)
FLOW_C = ("192.0.2.12", "198.51.100.22", 0, 0, 1, 84, 1)


def _hex(b: bytes) -> str:
    return f'bytes.fromhex("{b.hex()}")'


# --- the checker ---------------------------------------------------------------------------------


def _errors(tmp_path: Path, text: str) -> set[tuple[str, int]]:
    b = make_build(tmp_path, {"main.bogo": text})
    assert not b.ok, "the checker accepted:\n" + text
    return where(b)


def test_check_accepts_every_form_and_knows_the_types(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": code("""\
        edition 2027
        class Main:
            d = Device(name="r1", ip=192.0.2.1, platform="iosxe")
            devs: list[Device] = [d]
            seen: list[str] = []
            on syslog port 40001 from d matching "UPDOWN" as e:
                m: str = e.message
                r: str = e.raw
                s: int = e.severity
                src: IP = e.source
                dv: str = e.device
                rc: Moment = e.received
                Main.seen.append(m)
            on trap port 40002 from [192.0.2.0/24] matching "1.3.6.1.6.3.1.1.5" as t:
                o: str = t.oid
                ts: IP = t.source
                td: str = t.device
                tr: Moment = t.received
            on netflow port 40003 from 192.0.2.0/24 as f:
                x: IP | None = f.src  # an exporter may send a flow with no address: nothing is guessed
                y: IP | None = f.dst
                sp: int = f.src_port
                dp: int = f.dst_port
                pr: str = f.protocol
                pk: int = f.packets
                ex: IP = f.exporter
            on syslog port 40004 from devs:
                print("no name")
            on trap from 192.0.2.1:
                print("default port")
            on netflow port 40005 from [192.0.2.1, 192.0.2.2]:
                pass
            @staticmethod
            def main(args: list[str]) -> None:
                counts: list[ListenCount] = listen(1s)
                for c in counts:
                    k: str = c.kind
                    p: int = c.port
                    n: int = c.received + c.handled + c.not_from + c.not_matching + c.unreadable + c.too_many
                stop_listening()
                rest: list[ListenCount] = listen()
        """)})
    assert b.ok, show(b)


def test_check_knows_the_event_types(tmp_path: Path) -> None:
    errs = _errors(tmp_path, code("""\
        edition 2027
        class Main:
            on syslog port 40001 from 192.0.2.1 as e:
                print(e.nothing)
                bad = e.severity + "x"
            on trap port 40002 from 192.0.2.1 as t:
                print(t.nothing)
            on netflow port 40003 from 192.0.2.1 as f:
                print(f.nothing)
                n: str = f.packets
        """))
    assert errs == {("main.bogo", n) for n in (4, 5, 7, 9, 10)}, errs


@pytest.mark.parametrize("opener", [
    "def f() -> None:",
    "if True:",
    "for i in range(1):",
    "while False:",
    "every 1s:",
    "with open('x') as fh:",
])
def test_check_refuses_on_not_in_a_class_body(tmp_path: Path, opener: str) -> None:
    # DESIGN.md 56.4: on stands in a class body only, never inside a method or a block of one.
    errs = _errors(tmp_path, code(f"""\
        edition 2027
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                {opener}
                    on syslog port 40001 from 192.0.2.1 as e:
                        print(e.message)
        """))
    assert ("main.bogo", 6) in errs, errs


def test_check_refuses_on_straight_in_a_method(tmp_path: Path) -> None:
    b = make_build(tmp_path, {"main.bogo": code("""\
        edition 2027
        class Main:
            @staticmethod
            def main(args: list[str]) -> None:
                on syslog port 40001 from 192.0.2.1 as e:
                    print(e.message)
        """)})
    assert where(b) == {("main.bogo", 5)}, show(b)
    assert "an on block is written in a class, beside its methods" in show(b)


def test_check_refuses_on_at_the_top_of_a_file(tmp_path: Path) -> None:
    errs = _errors(tmp_path, code("""\
        edition 2027
        on syslog port 40001 from 192.0.2.1 as e:
            print(e.message)
        """))
    assert ("main.bogo", 2) in errs, errs


def test_check_refuses_on_inside_another_on(tmp_path: Path) -> None:
    errs = _errors(tmp_path, code("""\
        edition 2027
        class Main:
            on syslog port 40001 from 192.0.2.1 as e:
                on trap port 40002 from 192.0.2.1 as t:
                    print(t.oid)
        """))
    assert ("main.bogo", 4) in errs, errs


CHANGE = """\
change on Main.d:
    apply:
        interface Gi1/0/1
         shutdown
    rollback:
        interface Gi1/0/1
         no shutdown"""


@pytest.mark.parametrize("wrap, line", [
    ("", 5),                                         # straight in the block
    ("if e.severity < 3:\n", 6),                     # under an if
    ("for i in range(1):\n    if True:\n", 7),        # deeper
    ("def act() -> None:\n", 6),                     # in a function defined in the block
])
def test_check_refuses_change_anywhere_inside_an_on_block(tmp_path: Path, wrap: str, line: int) -> None:
    depth = wrap.count("\n")
    body = wrap + "\n".join("    " * depth + s for s in CHANGE.splitlines())
    text = "edition 2027\nclass Main:\n    d = Device(name=\"r1\", ip=192.0.2.1, platform=\"iosxe\")\n" \
           "    on syslog port 40001 from d as e:\n" + "\n".join("        " + s for s in body.splitlines()) + "\n"
    errs = _errors(tmp_path, text)
    assert ("main.bogo", line) in errs, (errs, text)


@pytest.mark.parametrize("header", [
    'on netflow port 40001 from 192.0.2.1 matching "x" as e:',  # matching refused on netflow
    "on syslog port 40001 as e:",                                # no from
    "on syslog port 40001 from 192.0.2.1 as e",                 # no colon
    "on sflow port 40001 from 192.0.2.1 as e:",                 # unknown kind
    "on port 40001 from 192.0.2.1 as e:",                       # no kind
    "on syslog port 40001 from 192.0.2.1 as e.x:",
    "on syslog port 40001 from 192.0.2.1 as a, b:",
    "on syslog port 40001 from 192.0.2.1 as 3:",
    "on syslog port 40001 from 192.0.2.1 as:",
    "on syslog port 40001 from 192.0.2.1 as e[0]:",
    'on syslog port 40001 from "192.0.2.1" as e:',               # a text is not a source
    "on syslog port 40001 from 5 as e:",                         # nor a number
    'on syslog port 40001 from ["192.0.2.1"] as e:',             # nor a list of texts
    "on syslog port 40001 from 192.0.2.1 matching 5 as e:",      # matching takes a text
])
def test_check_refuses_a_broken_header(tmp_path: Path, header: str) -> None:
    errs = _errors(tmp_path, code(f"""\
        edition 2027
        class Main:
            {header}
                print("bad")
        """))
    assert ("main.bogo", 3) in errs, errs


def test_on_port_matching_stay_ordinary_names(tmp_path: Path) -> None:
    p = _build_and_run(tmp_path, code("""\
        edition 2027
        class Main:
            port = 22
            matching = "x"
            @staticmethod
            def on(x: int) -> int:
                return x + 1
            @staticmethod
            def other() -> None:
                on = True
                port = 23
                matching = "y"
                print("flag", on, port, matching)
            @staticmethod
            def main(args: list[str]) -> None:
                port = 22
                matching = "x"
                print("names", port, matching)
                def on(x: int) -> int:
                    return x + 1
                print("call", on(port))
                on(port)
                Main.on(port)
                Main.other()
        """), timeout=60)
    assert p.returncode == 0, _both(p)
    lines = [s.strip() for s in p.stdout.splitlines() if s.strip()]
    assert lines == ["names 22 x", "call 23", "flag True 23 y"], _both(p)


# --- a block before its class (DESIGN.md 91.20, a fault of the released versions) --------------------------

SLOW = """\
class Slow:
    @staticmethod
    def wait(seconds: float) -> float:
        time.sleep(seconds)
        return seconds
    @staticmethod
    def send_then_wait(port: int, seconds: float) -> float:
        s: socket.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(b"<14>Nov 17 08:00:00 r9 early", ("127.0.0.1", port))
        s.close()
        time.sleep(seconds)
        return seconds
"""


def test_a_replayed_block_waits_for_its_class(tmp_path: Path) -> None:
    """The class body goes on 1.5 s after its first `on` line, so every saved event is fed before the class is
    bound. Before the fix the block ran at once and `Main.x` was a NameError, every time; now it waits."""
    saved = tmp_path / "saved" / "listen"
    saved.mkdir(parents=True)
    saved.joinpath("syslog.txt").write_text("".join(
        json.dumps({"from": "127.0.0.1", "event": {"raw": f"<14>Nov 17 08:00:0{i} r9 m{i}", "source": "127.0.0.1",
                                                     "received": f"2026-11-17T08:00:0{i}+00:00", "device": ""}}) + "\n"
        for i in range(3)), encoding="utf-8")
    text = prog("""\
        x: int = 7
        on syslog port 5514 from 127.0.0.1 as e:
            print("got", Main.x, e.message)
        slow: float = Slow.wait(1.5)
        """, "Tool.show_counts(listen())\n", top=SLOW)
    run = tmp_path / "run"
    run.mkdir()
    p = _build_and_run(run, text, {"BOGO_REPLAY": str(tmp_path / "saved")})
    assert p.returncode == 0 and "NameError" not in p.stderr, _both(p)
    assert _out(p) == ["got 7 m0", "got 7 m1", "got 7 m2"], _both(p)


def test_a_live_block_waits_for_its_class(tmp_path: Path) -> None:
    """The same early start exists when listening for real: the port opens at the `on` line, so a packet that
    comes while the rest of the class body runs reached the block before its class was bound."""
    port = free_port()
    text = prog("""\
        x: int = 7
        on syslog port PORT from 127.0.0.1 as e:
            print("got", Main.x, e.message)
        slow: float = Slow.send_then_wait(PORT, 1.5)
        """, "Tool.show_counts(listen(1s))\n", top=SLOW, PORT=port)
    run = tmp_path / "run"
    run.mkdir()
    p = _build_and_run(run, text)
    assert p.returncode == 0 and "NameError" not in p.stderr, _both(p)
    assert _out(p) == ["got 7 early"], _both(p)


def test_bound_for_a_nested_class_a_block_outside_a_class_and_one_made_in_a_function() -> None:
    from bogolang import listen
    seen: list[bool] = []
    exec(textwrap.dedent("""\
        class Outer:
            class Inner:
                def f(e): pass
                seen.append(bound(f))
            seen.append(bound(Inner.f))
        seen.append(bound(Outer.Inner.f))
        def top(e): pass
        seen.append(bound(top))
        class M:
            @staticmethod
            def make():
                def g(e): pass
                return bound(g)
        seen.append(M.make())
        """), {"seen": seen, "bound": listen._bound})
    assert seen == [False, False, True, True, True]
