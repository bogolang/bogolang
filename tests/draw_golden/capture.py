"""What topology(), save, repr, table, chart and report did before the drawing (DESIGN.md 91.26).

Captured at commit 3fd848b, before any code of part 6 existed. NEVER RUN IT AGAIN: the files beside it are the
record that tests/test_topology_draw_picture_independent.py compares with. Nothing is contacted: every answer is
made up here, with addresses kept for documents, and read with BOGO_REPLAY.

    python tests/draw_golden/capture.py
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import pickle
import re
import sys
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent

ROWS: list[object] = [{"hour": i, "load": i * i % 7 + 1} for i in range(24)]


def cdp(name: str, local: str, remote: str, *ips: str) -> str:
    lines = "".join(f"  IPv6 address: {a}  ({'link-local' if a.startswith('fe80') else 'global unicast'})\n" if ":" in a
                    else f"  IP address: {a}\n" for a in ips)
    return (f"-------------------------\nDevice ID: {name}\nEntry address(es):\n{lines}Platform: cisco C9300-48P,"
            f"  Capabilities: Router Switch IGMP\nInterface: {local},  Port ID (outgoing port): {remote}\n"
            "Holdtime : 150 sec\n\nVersion :\nCisco IOS Software, Version 17.9.4a, RELEASE SOFTWARE (fc3)\n\n"
            f"advertisement version: 2\nDuplex: full\nManagement address(es):\n{lines}\n")


def lldp(name: str, local: str, remote: str, *ips: str) -> str:
    lines = "".join(f"    {'IPV6' if ':' in a else 'IP'}: {a}\n" for a in ips)
    mgmt = f"Management Addresses:\n{lines}" if ips else "Management Addresses - not advertised\n"
    return (f"------------------------------------------------\nLocal Intf: {local}\nChassis id: 00aa.bb00.0201\n"
            f"Port id: {remote}\nPort Description: uplink\nSystem Name: {name}\n\nSystem Description:\n"
            "Cisco IOS Software, Version 17.3.4a, RELEASE SOFTWARE (fc3)\n\nTime remaining: 101 seconds\n"
            f"System Capabilities: B,R\nEnabled Capabilities: R\n{mgmt}Auto Negotiation - not supported\n"
            "Physical media capabilities - not advertised\nMedia Attachment Unit type - not advertised\n"
            "Vlan ID: - not advertised\n\n")


def answers(cdps: list[str], lldps: list[str]) -> tuple[str, str]:
    return ("".join(cdps) + f"\nTotal cdp entries displayed : {len(cdps)}\n",
            "".join(lldps) + f"\nTotal entries displayed: {len(lldps)}\n")


def put(root: Path, device: str, both: tuple[str, str]) -> None:
    (root / device).mkdir(parents=True, exist_ok=True)
    for kind, text in zip(("cdp", "lldp"), both):
        (root / device / f"show_{kind}_neighbors_detail.txt").write_text(text, encoding="utf-8", newline="\n")


G = "GigabitEthernet"
# r1, sw1 and sw2 answer; sw3 is in the list and has no answer; ap-01 and phone-9 are outside the list
NET = {
    "r1": answers([cdp("sw1.example.net", G + "0/0/0", G + "1/0/48", "192.0.2.11", "2001:db8::11", "fe80::11")],
                  [lldp("sw1.example.net", "Gi0/0/0", "Gi1/0/48", "198.51.100.11")]),
    "sw1": answers([cdp("r1", G + "1/0/48", G + "0/0/0", "198.51.100.1", "2001:db8::1"),
                    cdp("sw2", G + "1/0/1", G + "1/0/1", "2001:db8::12", "2001:db8:1::12"),
                    cdp("sw3", G + "1/0/2", G + "1/0/1", "192.0.2.13", "2001:db8::13"),
                    cdp("ap-01", G + "1/0/5", G + "0", "198.51.100.7", "fe80::7"),
                    cdp("phone-9", G + "1/0/6", "Port 1")], []),
    "sw2": answers([cdp("sw1", G + "1/0/1", G + "1/0/1", "203.0.113.11")], []),
}
IPS = {"r1": "192.0.2.1", "sw1": "192.0.2.11", "sw2": "2001:db8::12", "sw3": "192.0.2.13"}


def devices(ips: dict[str, str] = IPS, platform: str = "iosxe") -> list[Any]:
    from bogolang.device import Device
    from bogolang.net import IP

    return [Device(name=n, ip=IP(a), platform=platform) for n, a in ips.items()]


def outcome(call: Callable[[], object], hide: str = "") -> list[str]:
    try:
        return ["ok", repr(call())]
    except Exception as e:
        return [type(e).__name__, str(e).replace(hide, "<HERE>") if hide else str(e)]


def said(call: Callable[[], object]) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        call()
    return out.getvalue()


def look(folder: Path) -> dict[str, Any]:
    """Everything the golden holds, asked again by the tests of the code of the day."""
    from bogolang import device
    from bogolang.output import table
    from bogolang.report import chart
    from bogolang.topology import topology

    device._RECORD.clear()
    t = topology(devices())
    got: dict[str, Any] = {"repr": repr(t), "nodes": t.nodes, "links": [list(k) for k in t.links],
                           "failed": [n for n, _ in t.failed], "path": t.path("r1", "ap-01"),
                           "neighbors_of": t.neighbors_of("sw1"),
                           "record": sorted([e.device, e.command, e.ok] for e in device.record())}
    for end in ("json", "csv", "dot"):
        t.save(str(folder / f"t.{end}"))
        text = (folder / f"t.{end}").read_bytes().decode("utf-8").replace("\r\n", "\n")
        got[end] = re.sub(r'"reason": .*', '"reason": "..."', text)  # the reason names a path of this machine
    got["save png"] = outcome(lambda: t.save("net.png"))
    got["equal"] = [t == t, t == topology(devices())]
    got["table"] = said(lambda: table([t]))
    p = str(folder / "c.png")
    got["chart"] = {"no rows": outcome(lambda: chart([], "hour", "load", p)),
                    "kind": outcome(lambda: chart(ROWS, "hour", "load", p, kind="pie")),
                    "ending": outcome(lambda: chart(ROWS, "hour", "load", "c.svg")),
                    "column": outcome(lambda: chart(ROWS, "hour", "speed", p)),
                    "folder": outcome(lambda: chart(ROWS, "hour", "load", str(folder / "no" / "c.png")))[0]}
    return got


def pixels(path: str) -> Any:
    from matplotlib.image import imread  # type: ignore[import-not-found,unused-ignore]

    return imread(path)


if __name__ == "__main__":
    import tempfile

    sys.path.insert(0, str(HERE.parents[1]))

    import matplotlib  # type: ignore[import-not-found,unused-ignore]

    from bogolang.report import chart
    from bogolang.topology import Link, Topology

    assert not hasattr(Topology, "draw"), "the drawing exists: this golden is never made again"
    for name, both in NET.items():
        put(HERE / "answers", name, both)
    os.environ["BOGO_REPLAY"] = str(HERE / "answers")
    os.environ.pop("BOGO_SAVE_REPLAY", None)
    with tempfile.TemporaryDirectory() as tmp:
        today = look(Path(tmp))
    chart(ROWS, "hour", "load", str(HERE / "chart.png"), title="Load")
    today["made with"] = {"platform": sys.platform, "matplotlib": matplotlib.__version__,
                          "chart.png": hashlib.sha256((HERE / "chart.png").read_bytes()).hexdigest()}
    (HERE / "today.json").write_text(json.dumps(today, indent=1) + "\n", encoding="utf-8", newline="\n")
    old = Topology(["a1", "b1"], [Link("a1", "Gi1", "b1", "Gi2")], [("b1", "no answer")])
    (HERE / "topology_3fd848b.pickle").write_bytes(pickle.dumps(old, protocol=4))
