"""Capture of the golden of step 1f-b of 0.4.0 (a VRF that has IPv6 only).

CAPTURED AT COMMIT 33b9673, IN A CLEAN WORKTREE, BEFORE ANY CODE OF STEP 1f-b EXISTED.
NEVER RUN THIS SCRIPT AGAIN once the code of 1f-b is in the tree: today.json is the record of what Bogolang did
before the step, right or wrong, and tests/test_vrf_ipv6_only_independent.py compares the new code with it. Where the
contract moves an outcome, the test writes the change by hand next to the golden; the golden is never made again.

What it writes, in the folder of this script: today.json, for each answer set of f_answers.py (routes(d, vrf=...),
vrfs(d), snapshot(d, vrfs=[...]), snapshot(d, vrfs=vrfs(d)) and a loop of routes(d, vrf=n) over vrfs(d), on iosxe,
ios, junos, nxos, asa): the result (rows, families, reason; the list; the snapshot's tables), or the exception as
[type name, text]; the record rows; standard error. The replay folder is written <ANSWERS> in every text.

Run it from the root of the tree:

    python tests/step1fb_golden/capture.py

Nothing is contacted: every read is a saved answer (BOGO_REPLAY) and the live transport is replaced by a function
that fails.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
TREE = HERE.parents[1]
sys.path.insert(0, str(TREE))
sys.path.insert(0, str(HERE))

os.environ["BOGO_NOW"] = "2026-12-15T09:00:00+01:00"
for k in ("BOGO_DRY", "BOGO_SAVE_REPLAY", "NTC_TEMPLATES_DIR"):
    os.environ.pop(k, None)

from bogolang import device  # noqa: E402
from bogolang.device import Device  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.routes import routes, vrfs  # noqa: E402
from bogolang.snapshot import snapshot  # noqa: E402

import f_answers as A  # noqa: E402

COMMIT = "33b9673"


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


def rows(table: list[Any]) -> list[list[list[str]]]:
    return [[[c, r[c]] for c in r.columns] for r in table]


def route(r: Any) -> list[Any]:
    return [str(r.net), r.protocol, None if r.next_hop is None else str(r.next_hop), r.interface, r.distance,
            r.metric, str(r)]


def shape(x: Any) -> Any:
    """A table, a list of names, a snapshot, or a list of tables (the loop), as JSON."""
    if isinstance(x, list):
        return [shape(t) for t in x] if x and not isinstance(x[0], str) else x
    if hasattr(x, "lookup"):
        return {"routes": [route(r) for r in x], "families": list(x.families) if x.families else x.families,
                "ipv6_unread": x.ipv6_unread}
    return {"routes": rows(x.routes), "vrf_routes": {k: rows(v) for k, v in x.vrf_routes.items()},
            "neighbors": rows(x.neighbors), "interfaces": rows(x.interfaces), "config_lines": len(x.config.lines),
            "families": list(x.families) if x.families else x.families, "ipv6_unread": x.ipv6_unread}


def call(d: Device, c: list[Any]) -> Any:
    if c[0] == "routes":
        return routes(d, vrf=c[1]) if c[1] else routes(d)
    if c[0] == "vrfs":
        return vrfs(d)
    if c[0] == "snapshot":
        return snapshot(d, vrfs=list(c[1]))
    if c[0] == "snapshot_vrfs":
        return snapshot(d, vrfs=vrfs(d))
    if c[0] == "loop":
        return [routes(d, vrf=n) for n in vrfs(d)]
    raise AssertionError(c)


def main() -> None:
    device._Live = no_live  # type: ignore[assignment,misc]
    out: dict[str, Any] = {}
    if len(A.SETS) < 60:
        raise AssertionError(f"only {len(A.SETS)} answer sets")
    with tempfile.TemporaryDirectory() as tmp:
        for name, s in A.SETS.items():
            root = Path(tmp) / f"set{len(out)}"
            A.write_set(root, name)
            os.environ["BOGO_REPLAY"] = str(root)
            device._RECORD.clear()
            d = Device(name=s["device"], ip=IP(A.IPS[s["device"]]), platform=s["platform"])
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                try:
                    one: dict[str, Any] = {"result": shape(call(d, s["call"]))}
                except Exception as e:  # noqa: BLE001
                    one = {"raises": [type(e).__name__, str(e)]}
            one["record"] = [[e.device, e.command, e.ok, None if e.error is None else str(e.error)]
                             for e in device.record()]
            one["stderr"] = err.getvalue()
            out[name] = json.loads(json.dumps(one).replace(json.dumps(str(root))[1:-1], "<ANSWERS>"))
    with open(HERE / "today.json", "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({"commit": COMMIT, "sets": out}, indent=1, ensure_ascii=False) + "\n")
    print(f"captured: {len(out)} answer sets")


if __name__ == "__main__":
    main()
