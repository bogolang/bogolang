"""Capture of the golden of step 1b of 0.4.0 (DESIGN.md 91.2, section 5 and section 14 point 1).

CAPTURED AT COMMIT 2e904ce, IN A CLEAN WORKTREE, BEFORE ANY CODE OF STEP 1b EXISTED.
NEVER RUN THIS SCRIPT AGAIN once the code of step 1b (or later) is in the tree: today.json is the
record of what Bogolang did before step 1b, right or wrong, and the independent tests
(tests/test_routes_both_families_independent.py) compare the new code against it. The builder may
not regenerate it.

What it reads:
- lab/R1/*.txt: four answers of a virtual IOS XE 26.02.1 router of a lab (DESIGN.md 91.4 T1),
  document ranges only, with the echo of the command and the prompt taken out and the carriage
  returns removed;
- tests/vrf_golden/answers (frozen) for a snapshot and for the Junos routes.

What it writes: today.json, for every call of CALLS, what HEAD answered: the routes as plain data
(network, protocol, next hop, interface, distance, metric, str) or the type name and text of the
exception, the run-record rows it added ([device, command, ok, error]) and what it wrote on standard
error. The folder of the answers is written <ANSWERS> in every text. Also a RouteTable pickled by
HEAD's class (base64), with what HEAD's lookups answered on it.

Run it from the root of the tree:

    python tests/routes6_golden/capture.py

Nothing is contacted: every read is a saved answer (BOGO_REPLAY), and the live transport is replaced
by a function that fails.
"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import pickle
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
TREE = HERE.parents[1]
sys.path.insert(0, str(TREE))
LAB = HERE / "lab" / "R1"
VRF_GOLDEN = TREE / "tests" / "vrf_golden" / "answers"

os.environ["BOGO_NOW"] = "2026-12-13T09:00:00+01:00"
for k in ("BOGO_DRY", "BOGO_SAVE_REPLAY", "NTC_TEMPLATES_DIR"):
    os.environ.pop(k, None)

from bogolang import device  # noqa: E402
from bogolang.device import Device, ssh  # noqa: E402
from bogolang.net import IP, Net  # noqa: E402
from bogolang.routes import Route, RouteTable, routes  # noqa: E402
from bogolang.snapshot import snapshot  # noqa: E402

R1 = Device(name="R1", ip=IP("192.0.2.101"), platform="iosxe")
R2 = Device(name="R2", ip=IP("192.0.2.102"), platform="ios")
SW1 = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")


def slug(command: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


def lab(name: str) -> str:
    return (LAB / name).read_text(encoding="utf-8")


IOS4 = lab("show_ip_route.txt")
BLUE4 = lab("show_ip_route_vrf_blue.txt")
# X66: a line the IPv4 reader of 90.61 refuses (M1); X67: a route line read in part (M2)
X66 = IOS4 + "this is not a route line\n"
X67 = IOS4 + "B        198.51.100.0/24 [20/0] via 2001:DB8::1, 1d00h\n"
# X37 and X71: the forms of the maker's pages, with an interface the layout cuts (F-A16)
X37_V6 = """\
IPv6 Routing Table - default - 3 entries
Codes: C - Connected, L - Local, S - Static, U - Per-user Static route
       B - BGP, R - RIP, H - NHRP, HG - NHRP registered
       Hg - NHRP registration summary, HE - NHRP External, I1 - ISIS L1
C   2001:DB8:1::/64 [0/0]
     via GigabitEthernet0/0.100, directly connected
O   2001:DB8:2::/64 [110/2]
     via FE80::2, Port-channel1
L   FF00::/8 [0/0]
     via Null0, receive
"""

# key -> (files {device name: {command: text}}, the call)
CALLS: dict[str, tuple[dict[str, dict[str, str]], Callable[[], Any]]] = {
    "R1 global": ({"R1": {"show ip route": IOS4}}, lambda: routes(R1)),
    "R2 global": ({"R2": {"show ip route": IOS4}}, lambda: routes(R2)),
    "R1 vrf BLUE": ({"R1": {"show ip route vrf BLUE": BLUE4}}, lambda: routes(R1, vrf="BLUE")),
    "R1 vrf Mgmt-vrf": ({"R1": {"show ip route vrf Mgmt-vrf": BLUE4.replace("Table: BLUE", "Table: Mgmt-vrf")}},
                        lambda: routes(R1, vrf="Mgmt-vrf")),
    "R1 vrf VRF1": ({"R1": {"show ip route vrf VRF1": BLUE4.replace("Table: BLUE", "Table: VRF1")}},
                    lambda: routes(R1, vrf="VRF1")),
    "R1 vrf NOSUCH": ({"R1": {"show ip route vrf NOSUCH": "% IP routing table vrf NOSUCH does not exist\n"}},
                      lambda: routes(R1, vrf="NOSUCH")),
    "R1 X66": ({"R1": {"show ip route": X66}}, lambda: routes(R1)),
    "R1 X67": ({"R1": {"show ip route": X67}}, lambda: routes(R1)),
    "R1 no ipv4 file": ({"R1": {}}, lambda: routes(R1)),
}


def shape(value: Any) -> Any:
    if isinstance(value, RouteTable):
        return {"routes": [route(r) for r in value], "len": len(value), "repr": repr(value)}
    if isinstance(value, list):
        return [shape(v) for v in value]
    return value


def route(r: Route) -> list[Any]:
    return [str(r.net), r.protocol, None if r.next_hop is None else str(r.next_hop), r.interface, r.distance,
            r.metric, str(r)]


def run(files: dict[str, dict[str, str]], fn: Callable[[], Any], copy: Path | None = None) -> dict[str, Any]:
    folder = Path(tempfile.mkdtemp()) / "answers"
    if copy is not None:
        shutil.copytree(copy, folder)
    for name, cmds in files.items():
        (folder / name).mkdir(parents=True, exist_ok=True)
        for c, text in cmds.items():
            with open(folder / name / f"{slug(c)}.txt", "w", encoding="utf-8", newline="") as f:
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


def masked(value: Any, folder: str) -> Any:
    """Each text: the folder written <ANSWERS>, the separators of a path under it written /."""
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


def table_rows(d: Device, command: str) -> list[dict[str, Any]]:
    with ssh(d) as s:
        out = s.show(command)
    return [{c: r[c] for c in r.columns} for r in out.table()]


def main() -> None:
    device._Live = no_live  # type: ignore[assignment,misc]
    today: dict[str, Any] = {"commit": "2e904ce", "calls": {}}
    for key, (files, fn) in CALLS.items():
        today["calls"][key] = run(files, fn)
    # X71: Output.table() of a program on show ipv6 route (1b-7: unchanged)
    today["calls"]["table X37"] = run({"R1": {"show ipv6 route": X37_V6}},
                                      lambda: table_rows(R1, "show ipv6 route"))
    today["calls"]["table lab"] = run({"R1": {"show ipv6 route": lab("show_ipv6_route.txt")}},
                                      lambda: table_rows(R1, "show ipv6 route"))
    # X73: the routes of a snapshot (vrf_golden R1 answers)
    today["calls"]["snapshot R1"] = run({}, lambda: [routes(s) for s in [snapshot(R1)]], copy=VRF_GOLDEN)
    today["calls"]["snapshot R1 BLUE"] = run(
        {}, lambda: [routes(s, vrf="BLUE") for s in [snapshot(R1, vrfs=["BLUE"])]], copy=VRF_GOLDEN)
    # PF79: the Junos rows keep their text (nh-type Local, Discard, Reject ...)
    today["calls"]["junos sw1"] = run({}, lambda: routes(SW1), copy=VRF_GOLDEN)
    # X70: a RouteTable pickled by HEAD's class, both families, and what HEAD's lookups answered
    t = RouteTable([Route(Net("192.0.2.0/24"), "C", None, "GigabitEthernet0/0"),
                    Route(Net("2001:db8:1::/48"), "S", IP("2001:db8::2"), "", 1, 0),
                    Route(Net("2001:db8:2::/48"), "S", None, "Null0", 1, 0)])
    today["pickle"] = {
        "base64": base64.b64encode(pickle.dumps(t)).decode("ascii"),
        "lookup 2001:db8:1::5": str(t.lookup(IP("2001:db8:1::5"))),
        "lookup 2001:db8:9::5": repr(t.lookup(IP("2001:db8:9::5"))),
        "lookup_all 2001:db8:2::5": [str(r) for r in t.lookup_all(IP("2001:db8:2::5"))],
        "lookup 192.0.2.7": str(t.lookup(IP("192.0.2.7"))),
        "repr": repr(t),
        "len": len(t),
    }
    with open(HERE / "today.json", "w", encoding="utf-8", newline="\n") as f:
        json.dump(today, f, indent=1, ensure_ascii=False)
        f.write("\n")


if __name__ == "__main__":
    main()
