"""Capture of the golden of steps 1g and 1h of 0.4.0 (DESIGN.md 91.2 sections 6, 7, 14 point 1).

CAPTURED ONCE ON THE TREE OF 9c6c6c3 WITH THE UNCOMMITTED CODE OF STEP 1b ON TOP, BEFORE ANY CODE OF
STEP 1g OR 1h EXISTED. NEVER RUN THIS SCRIPT AGAIN once the code of 1g or 1h is in the tree: today.json
is the record of what Bogolang did before those steps, right or wrong, and the independent tests
(tests/test_tables_1g_independent.py, tests/test_small_fixes_1h_independent.py) compare the new code
against it. The builder may not regenerate it.

What it writes, for each call: the result as plain data, or the type name and text of the exception,
the run-record rows it added ([device, command, ok, error]) and what it wrote on standard error. The
folder of the saved answers is written <ANSWERS> in every text.

Run it from the root of the tree:

    python tests/tables_1gh_golden/capture.py

Nothing is contacted: every read is a saved answer (BOGO_REPLAY), the live session transport is
replaced by a function that fails, and the one live SNMP call stops in a fake before any packet.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
TREE = HERE.parents[1]
sys.path.insert(0, str(TREE))
sys.path.insert(0, str(TREE / "tests"))
sys.path.insert(0, str(HERE))
VRF_GOLDEN = TREE / "tests" / "vrf_golden" / "answers"

os.environ["BOGO_NOW"] = "2026-12-13T09:00:00+01:00"
for k in ("BOGO_DRY", "BOGO_SAVE_REPLAY", "NTC_TEMPLATES_DIR", "BOGO_REPLAY"):
    os.environ.pop(k, None)

from bogolang import device, reach  # noqa: E402
from bogolang.device import Device  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.routes import Route, RouteTable, routes, vrfs  # noqa: E402
from bogolang.snapshot import snapshot  # noqa: E402
from bogolang.topology import neighbors  # noqa: E402

import gh_answers as A  # noqa: E402  (the answers shared with the tests)

N1 = Device(name="N1", ip=IP("192.0.2.105"), platform="nxos")
FW1 = Device(name="FW1", ip=IP("192.0.2.106"), platform="asa")
SW1 = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")
WLC1 = Device(name="WLC1", ip=IP("192.0.2.107"), platform="aireos")


def route(r: Route) -> list[Any]:
    return [str(r.net), r.protocol, None if r.next_hop is None else str(r.next_hop), r.interface, r.distance,
            r.metric, str(r)]


def shape(value: Any) -> Any:
    if isinstance(value, RouteTable):
        return {"routes": [route(r) for r in value], "len": len(value), "repr": repr(value)}
    if isinstance(value, list) and value and type(value[0]).__name__ == "Hop":
        return {"type": type(value).__name__, "hops": [str(h) for h in value]}
    if isinstance(value, list):
        return [shape(v) for v in value]
    if type(value).__name__ == "PingResult":
        return {"host": str(value.host), "str": str(value)}
    if type(value).__name__ == "Snapshot":
        return {"routes": [route(r) for r in routes(value)]}
    if type(value).__name__ == "Neighbor":
        return str(value)
    return value


def masked(value: Any, folder: str) -> Any:
    if isinstance(value, str):
        return re.sub(re.escape(folder) + r"[^ '\"]*", lambda m: "<ANSWERS>" + m[0][len(folder):].replace("\\", "/"),
                      value)
    if isinstance(value, list):
        return [masked(v, folder) for v in value]
    if isinstance(value, dict):
        return {k: masked(v, folder) for k, v in value.items()}
    return value


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


device._Live = no_live  # type: ignore[assignment,misc]


def run(files: dict[str, str], fn: Callable[[], Any], copy: bool = False) -> dict[str, Any]:
    """files: {relative path under the answers folder: text}."""
    folder = Path(tempfile.mkdtemp()) / "answers"
    if copy:
        shutil.copytree(VRF_GOLDEN, folder)
    folder.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        p = folder / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    os.environ["BOGO_REPLAY"] = str(folder)
    device._RECORD.clear()
    err = io.StringIO()
    out: dict[str, Any] = {}
    with contextlib.redirect_stderr(err):
        try:
            out["result"] = shape(fn())
        except Exception as e:  # noqa: BLE001
            out["error"] = [type(e).__name__, str(e)]
    out["record"] = [[e.device, e.command, e.ok, None if e.error is None else str(e.error)] for e in device.record()]
    out["err"] = err.getvalue()
    return masked(out, str(folder))


def nx(text: str) -> dict[str, str]:
    return {"N1/show_ip_route.txt": text}


CALLS: dict[str, tuple[dict[str, str], Callable[[], Any], bool]] = {
    # step 1g
    "N1 global": ({}, lambda: routes(N1), True),
    "N1 vrf BLUE": ({}, lambda: routes(N1, vrf="BLUE"), True),
    "FW1 global": ({}, lambda: routes(FW1), True),
    "FW1 vrf BLUE": ({}, lambda: routes(FW1, vrf="BLUE"), True),
    "sw1 global": ({}, lambda: routes(SW1), True),
    "sw1 vrf BLUE": ({}, lambda: routes(SW1, vrf="BLUE"), True),
    "WLC1 global": ({}, lambda: routes(WLC1), True),
    "N1 vrfs": ({}, lambda: vrfs(N1), True),
    "N1 snapshot": ({}, lambda: snapshot(N1), True),
    "N1 neighbors": ({}, lambda: neighbors(N1), True),
    "N1 synthetic": (nx(A.nxos(A.NXOS_ROUTES)), lambda: routes(N1), False),
    "N1 X78": (nx(A.X78), lambda: routes(N1), False),
    "N1 X79": (nx(A.X79), lambda: routes(N1), False),
    "N1 X78 snapshot": (nx(A.X78), lambda: snapshot(N1), True),
    "N1 X80": (nx(A.nxos(["Route not found"])), lambda: routes(N1), False),
    "N1 X81": (nx(A.X81), lambda: routes(N1), False),
    "N1 via first": (nx(A.VIA_FIRST), lambda: routes(N1), False),
    "N1 blank and log": (nx(A.BLANK_AND_LOG), lambda: routes(N1), False),
    # step 1h, under --replay
    "tcping X86": ({A.RES: A.RES_TEXT, A.tcp_file(A.H6): "closed\n"}, lambda: reach.tcping(A.NAME, 22), False),
    "tcping X87": ({A.RES: A.RES_TEXT}, lambda: reach.tcping(A.NAME, 22), False),
    "tcping second open": ({A.RES: A.RES_TEXT, A.tcp_file(A.H6): "closed\n", A.tcp_file(A.H4): "open\n"},
                           lambda: reach.tcping(A.NAME, 22), False),
    "tcping one address": ({A.tcp_file(A.H4): "open\n"}, lambda: reach.tcping(IP(A.H4), 22), False),
    "ping name": ({A.RES: A.RES_TEXT, A.ping_file(A.H6): A.PING_JSON, A.ping_file(A.H4): A.PING_JSON},
                  lambda: reach.ping(A.NAME, count=3), False),
    "trace json": ({A.trace_file(A.H4): A.TRACE_JSON}, lambda: reach.trace(IP(A.H4)), False),
    "trace text": ({A.trace_file(A.H4): A.LINUX_TRACE}, lambda: reach.trace(IP(A.H4)), False),
    "trace name": ({A.RES: A.RES_TEXT, A.trace_file(A.H6): A.TRACE_JSON6}, lambda: reach.trace(A.NAME), False),
}


def checks() -> dict[str, Any]:
    """What `bogo check` said today on the programs of 1h-4 and 1h-8."""
    from conftest import make_build

    out: dict[str, Any] = {}
    for key, text in A.PROGRAMS.items():
        tmp = Path(tempfile.mkdtemp())
        b = make_build(tmp, {"main.bogo": text})
        out[key] = {"ok": b.ok, "diags": [[d.level, d.line, d.message, d.hint] for d in b.diags]}
    return out


def main() -> None:
    if (HERE / "today.json").exists():
        sys.exit("today.json exists. It is never made again.")
    calls = {key: run(files, fn, copy) for key, (files, fn, copy) in CALLS.items()}
    os.environ.pop("BOGO_REPLAY", None)
    data = {"commit": "9c6c6c3 plus the uncommitted step 1b", "calls": calls, "checks": checks()}
    (HERE / "today.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("written", len(calls), "calls,", len(data["checks"]), "checks")


if __name__ == "__main__":
    main()
