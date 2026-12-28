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
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from conftest import PROJECT, code, make_build, show, where

# Split from test_listen.py: one file with every listener test needs more memory than the
# 4 GiB Linux test VM has, because the type checker runs inside the test process.
from test_listen import (  # the helpers live in test_listen.py
    free_port, held, _run, _build_and_run, _out, COUNT_KEYS, _counts, _both, HEAD, prog, syslog_line, updown, _trap, _get_request, _v5, FLOW_A, FLOW_B, FLOW_C, _hex,
)


# --- live runs on 127.0.0.1 ----------------------------------------------------------------------


def test_syslog_events_fields_order_and_counts(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        seen: list[str] = []
        on syslog port PORT from 127.0.0.1 as e:
            Main.seen.append(e.message)
            print("got", len(Main.seen), e.severity, e.source, e.device, "UPDOWN" in e.raw, e.message.endswith("down"))
            if len(Main.seen) == 3:
                stop_listening()
        """, """\
        print("after the on line")
        for i in range(3):
            Tool.send_udp(PORT, MSG(i))
        Tool.show_counts(listen(20s))
        print("got end", len(Main.seen))
        """, PORT=port).replace("MSG(i)", 'f"<187>Nov 17 08:00:00 r9 %LINK-3-UPDOWN: Interface Gi0/{i}, changed state to down".encode()'))
    assert p.returncode == 0, _both(p)
    assert "after the on line" in p.stdout
    assert _out(p) == ["got 1 3 127.0.0.1 r9 True True", "got 2 3 127.0.0.1 r9 True True",
                       "got 3 3 127.0.0.1 r9 True True", "got end 3"], _both(p)
    (c,) = _counts(p)
    assert c == {"kind": "syslog", "port": port, "received": 3, "handled": 3, "not_from": 0,
                 "not_matching": 0, "unreadable": 0, "too_many": 0}, c


FROM_IN = ["127.0.0.1", "127.0.0.0/8", "0.0.0.0/0", "[192.0.2.1, 127.0.0.1]", "[192.0.2.0/24, 127.0.0.0/8]",
           "[192.0.2.1, 127.0.0.0/8]", "dev_local", "[dev_far, dev_local]", "[dev_far, 127.0.0.1]"]
FROM_OUT = ["192.0.2.1", "192.0.2.0/24", "[192.0.2.1, 198.51.100.0/24]", "dev_far", "[dev_far]",
            "127.0.0.2", "128.0.0.0/1"]


def _from_prog(src: str, port: int, stop_at: int, wait: str) -> str:
    return prog("""\
        dev_local = Device(name="r1", ip=127.0.0.1, platform="iosxe")
        dev_far = Device(name="r2", ip=192.0.2.1, platform="iosxe")
        seen: list[str] = []
        on syslog port PORT from SOURCE as e:
            Main.seen.append(e.device)
            print("got", e.device)
            if len(Main.seen) == STOP:
                stop_listening()
        """, """\
        Tool.send_udp(PORT, ONE)
        Tool.send_udp(PORT, TWO)
        Tool.show_counts(listen(WAIT))
        """, PORT=port, SOURCE=src, STOP=stop_at, WAIT=wait, ONE=_hex(updown(1)), TWO=_hex(updown(2)))


@pytest.mark.parametrize("src", FROM_IN)
def test_from_lets_in(tmp_path: Path, src: str) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, _from_prog(src, port, 2, "20s"))
    assert p.returncode == 0, _both(p)
    (c,) = _counts(p)
    assert (c["received"], c["handled"], c["not_from"]) == (2, 2, 0), _both(p)
    want = "r1" if "dev_local" in src else "r9"  # a Device gives its inventory name, else the host in the message
    assert _out(p) == [f"got {want}", f"got {want}"], _both(p)


@pytest.mark.parametrize("src", FROM_OUT)
def test_from_keeps_out(tmp_path: Path, src: str) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, _from_prog(src, port, 1, "2s"))
    assert p.returncode == 0, _both(p)
    (c,) = _counts(p)
    assert (c["received"], c["handled"], c["not_from"]) == (2, 0, 2), _both(p)
    assert _out(p) == [], _both(p)


def test_from_an_empty_list_is_an_error_when_reached(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        before: None = print("got before")  # a line read before the on line, as the class is read
        devs: list[Device] = []
        on syslog port PORT from devs as e:
            print("got event")
        """, """\
        print("got after")
        Tool.show_counts(listen(1s))
        """, PORT=port), timeout=60)
    assert p.returncode != 0, _both(p)
    assert _out(p) == ["got before"], _both(p)


def test_syslog_matching_is_plain_text_with_capitals(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        on syslog port PORT from 127.0.0.1 matching "UPDOWN" as e:
            print("got", e.message[-4:])
            stop_listening()
        """, """\
        Tool.send_udp(PORT, LOWER)
        Tool.send_udp(PORT, OTHER)
        Tool.send_udp(PORT, GOOD)
        Tool.show_counts(listen(20s))
        """, PORT=port, LOWER=_hex(syslog_line("%LINK-3-updown: Gi0/1 down")),
        OTHER=_hex(syslog_line("%SYS-5-CONFIG_I: Configured from console")),
        GOOD=_hex(updown(7))))
    assert p.returncode == 0, _both(p)
    assert _out(p) == ["got down"], _both(p)
    (c,) = _counts(p)
    assert (c["received"], c["handled"], c["not_matching"]) == (3, 1, 2), c


def test_syslog_matching_with_regex_characters_is_literal(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        on syslog port PORT from 127.0.0.1 matching "Gi0/1." as e:
            print("got", e.message[-6:])
            stop_listening()
        """, """\
        Tool.send_udp(PORT, NEAR)
        Tool.send_udp(PORT, GOOD)
        Tool.show_counts(listen(20s))
        """, PORT=port, NEAR=_hex(syslog_line("link Gi0/12 down")), GOOD=_hex(syslog_line("link Gi0/1. down"))))
    assert p.returncode == 0, _both(p)
    (c,) = _counts(p)
    assert (c["handled"], c["not_matching"]) == (1, 1), _both(p)
    assert _out(p) == ["got . down"], _both(p)


def test_trap_fields_and_matching_by_whole_numbers(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        seen: list[str] = []
        on trap port PORT from 127.0.0.1 matching "1.3.6.1.6.3.1.1.5" as t:
            Main.seen.append(t.oid)
            print("got", t.oid, t.source, len(t.values), t.uptime is not None)
            if len(Main.seen) == 2:
                stop_listening()
        """, """\
        Tool.send_udp(PORT, FIFTY)
        Tool.send_udp(PORT, ENTERPRISE)
        Tool.send_udp(PORT, DOWN)
        Tool.send_udp(PORT, UP)
        Tool.show_counts(listen(20s))
        """, PORT=port, FIFTY=_hex(_trap("1.3.6.1.6.3.1.1.50.1")),
        ENTERPRISE=_hex(_trap("1.3.6.1.4.1.32473.1.0.7")),
        DOWN=_hex(_trap("1.3.6.1.6.3.1.1.5.3")), UP=_hex(_trap("1.3.6.1.6.3.1.1.5.4"))))
    assert p.returncode == 0, _both(p)
    assert _out(p) == ["got 1.3.6.1.6.3.1.1.5.3 127.0.0.1 1 True",
                       "got 1.3.6.1.6.3.1.1.5.4 127.0.0.1 1 True"], _both(p)
    (c,) = _counts(p)
    assert (c["kind"], c["received"], c["handled"], c["not_matching"]) == ("trap", 4, 2, 2), c


def test_trap_inform_is_answered_to_the_senders_port(tmp_path: Path) -> None:
    pytest.importorskip("pysnmp")
    from pyasn1.codec.ber import decoder
    from pysnmp.proto import api

    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        on trap port PORT from 127.0.0.1 as t:
            print("got", t.oid)
        """, """\
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        s.settimeout(5.0)
        s.sendto(INFORM, ("127.0.0.1", PORT))
        data, addr = s.recvfrom(65535)
        print("reply", data.hex())
        Tool.show_counts(listen(1s))
        """, PORT=port, INFORM=_hex(_trap("1.3.6.1.6.3.1.1.5.3", inform=True, request_id=777))))
    assert p.returncode == 0, _both(p)
    assert _out(p) == ["got 1.3.6.1.6.3.1.1.5.3"], _both(p)
    (reply,) = _out(p, "reply")
    v2c = api.v2c
    msg, rest = decoder.decode(bytes.fromhex(reply.split()[1]), asn1Spec=v2c.Message())
    assert rest == b""
    pdu = v2c.apiMessage.get_pdu(msg)
    assert pdu.tagSet == v2c.ResponsePDU.tagSet
    assert int(v2c.apiPDU.get_request_id(pdu)) == 777


def test_netflow_v5_records_are_events(tmp_path: Path) -> None:
    port = free_port()
    p = _build_and_run(tmp_path, prog("""\
        seen: list[int] = []
        on netflow port PORT from 127.0.0.0/8 as f:
            Main.seen.append(f.packets)
            print("got", f.exporter, f.src, f.dst, f.src_port, f.dst_port, f.protocol, f.packets)
            if len(Main.seen) == 3:
                stop_listening()
        """, """\
        Tool.send_udp(PORT, PACKET)
        Tool.show_counts(listen(20s))
        """, PORT=port, PACKET=_hex(_v5(FLOW_A, FLOW_B, FLOW_C))))
    assert p.returncode == 0, _both(p)
    assert _out(p) == ["got 127.0.0.1 192.0.2.10 198.51.100.20 51000 443 tcp 3",
                       "got 127.0.0.1 192.0.2.11 198.51.100.21 5060 5060 udp 2",
                       "got 127.0.0.1 192.0.2.12 198.51.100.22 0 0 icmp 1"], _both(p)
    (c,) = _counts(p)
    assert (c["kind"], c["port"], c["received"], c["handled"]) == ("netflow", port, 1, 3), c


def _rubbish(kind: str) -> list[bytes]:
    rnd = random.Random(29)
    junk = [b"", b"\x00\xff" + bytes(rnd.randrange(256) for _ in range(300)), b"\x00" * (60 * 1024)]
    if kind == "syslog":
        return junk + [b"Nov 17 08:00:00 r1 a line with no priority"]
    if kind == "trap":
        return junk + [_get_request(), _trap("1.3.6.1.6.3.1.1.5.3")[:20]]
    good = _v5(FLOW_A)
    return junk + [good[:30], good[:-10], struct.pack("!HH", 5, 40) + good[4:]]


GOOD = {"syslog": lambda: updown(9), "trap": lambda: _trap("1.3.6.1.6.3.1.1.5.3"), "netflow": lambda: _v5(FLOW_A)}


@pytest.mark.parametrize("kind", ["syslog", "trap", "netflow"])
def test_rubbish_is_counted_and_the_next_good_packet_is_handled(tmp_path: Path, kind: str) -> None:
    port = free_port()
    junk = _rubbish(kind)
    sends = "\n        ".join(f"Tool.send_udp(PORT, {_hex(j)})" for j in junk)
    p = _build_and_run(tmp_path, prog(f"""\
        on {kind} port PORT from 127.0.0.1:
            print("got good")
            stop_listening()
        """, """\
        SENDS
        Tool.send_udp(PORT, GOODPKT)
        Tool.show_counts(listen(20s))
        """, SENDS=sends, PORT=port, GOODPKT=_hex(GOOD[kind]())))
    assert p.returncode == 0, _both(p)[:3000]
    assert _out(p) == ["got good"], _both(p)[:3000]
    (c,) = _counts(p)
    assert (c["received"], c["unreadable"], c["handled"]) == (len(junk) + 1, len(junk), 1), c
