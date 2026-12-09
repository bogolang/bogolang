"""Capture of the goldens of part 4 of 0.3.0 (DESIGN.md 90.48, section 13).

CAPTURED AT COMMIT 1af6320, IN A CLEAN WORKTREE, BEFORE ANY CODE OF STEP 4a EXISTED.
NEVER RUN THIS SCRIPT AGAIN once the code of step 4a (or later) is in the tree: the files it wrote
are the record of what Bogolang did before part 4, and the independent tests
(tests/test_vrf_independent.py) compare the new code against them. The builder may not regenerate them.

What it writes, in the folder of this script:
- answers/<device>/<slug>.txt: the saved answers of the first set, copied from the fixtures of
  tests/test_routes.py, tests/test_snapshot.py, tests/test_platforms.py, tests/test_junos_readers.py
  and tests/junos_real, so that a later change of a fixture cannot move a golden;
- answers-2/<device>/<slug>.txt: the second set, for the second snapshot (the _V2 answers on ios and
  iosxe; the changed route of tests/test_snapshot.py::test_report_asa_route on asa; the port that
  comes up of tests/test_junos_readers.py on junos; the same answers on nxos);
- <platform>.json: the result of every call of section 13, the run-record rows it added
  ([device, command, ok, error]) and, when it raised, the type name and the text of the exception;
- <platform>-1.json and <platform>-2.json: two snapshot files written by Snapshot.save.

The time fields are left out of the captured results (the record's start and seconds; repr of a
Snapshot is not captured). The snapshot files keep "taken" and "config_taken" as save wrote them; the
tests blank those two lines before comparing (section 13). The folder of the answers is written as
<ANSWERS> or <ANSWERS-2> in every captured text. Run it from the root of the tree:

    python tests/vrf_golden/capture.py

with BOGO_NOW fixed by the script itself at 2026-11-16T03:00:00+01:00. Running it twice gives the
same files. Nothing is contacted: every read is a saved answer (BOGO_REPLAY), and the live transport
is replaced by a function that fails.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent))

os.environ["BOGO_NOW"] = "2026-11-16T03:00:00+01:00"
for _k in ("BOGO_SAVE_REPLAY", "BOGO_DRY"):
    os.environ.pop(_k, None)

from bogolang import device  # noqa: E402
from bogolang.device import Device  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.routes import routes  # noqa: E402
from bogolang.snapshot import compare, load_snapshot, snapshot  # noqa: E402

import test_junos_readers as tj  # noqa: E402
import test_platforms as tp  # noqa: E402
import test_routes as tr  # noqa: E402
import test_snapshot as ts  # noqa: E402

ANSWERS = HERE / "answers"
ANSWERS_2 = HERE / "answers-2"


def slug(command: str) -> str:
    """The slug rule of DESIGN.md 90.48 section 2, written here by its words."""
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


R1 = Device(name="R1", ip=IP("10.20.30.101"), platform="iosxe")
R2 = Device(name="R2", ip=IP("10.20.30.102"), platform="ios")
N1 = Device(name="N1", ip=IP("10.20.30.5"), platform="nxos")
SW1 = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")
SW2 = Device(name="sw2", ip=IP("192.0.2.15"), platform="junos")  # BLUE answered with <xnm:error>
SW3 = Device(name="sw3", ip=IP("192.0.2.16"), platform="junos")  # BLUE answered with inet.0 only
FW1 = Device(name="FW1", ip=IP("10.20.40.1"), platform="asa")

NXOS_BLUE = tp.NXOS_ROUTE.replace('"default"', '"BLUE"')
JUNOS_XNM = tj.reply("<xnm:error xmlns:xnm=\"http://xml.juniper.net/xnm/1.1/xnm\"><message>this table does not exist"
                     "</message></xnm:error>")
JUNOS_TERSE_UP = tj.real(tj.TERSE).replace(
    "<name>ge-0/0/3</name>\n            <admin-status>up</admin-status>\n            <oper-status>down</oper-status>",
    "<name>ge-0/0/3</name>\n            <admin-status>up</admin-status>\n            <oper-status>up</oper-status>")


def ios_set(route: str, cdp: str, brief: str, run: str) -> dict[str, str]:
    return {"show ip route": route, "show cdp neighbors detail": cdp, "show ip interface brief": brief,
            "show running-config": run,
            "show ip route vrf BLUE": tr.IOS_VRF,
            "show ip route vrf NOSUCH": "% IP routing table NOSUCH does not exist\n"}


def nxos_set() -> dict[str, str]:
    return {"show ip route": tp.NXOS_ROUTE, "show cdp neighbors detail": tp.NXOS_CDP,
            "show ip interface brief": tp.NXOS_BRIEF, "show running-config": tp.NXOS_RUN,
            "show ip route vrf BLUE": NXOS_BLUE, "show ip route vrf NOSUCH": "% VRF NOSUCH not found\n",
            "show ip route vrf default": tp.NXOS_ROUTE, "show ip route vrf all": tp.NXOS_ROUTE + NXOS_BLUE}


def junos_set(terse: str) -> dict[str, str]:
    return {tj.ROUTES: tj.real(tj.ROUTES), tj.LLDP: tj.real(tj.LLDP), tj.TERSE: terse,
            tj.CONFIG: tj.real(tj.CONFIG),
            "show route active-path table BLUE.inet.0 | display xml": tj.VRF_ANSWER,
            "show route active-path table NOSUCH.inet.0 | display xml": tj.real(tj.ROUTES)}


def asa_set(route: str) -> dict[str, str]:
    return {"show route": route, "show interface ip brief": ts.ASA_BRIEF, "show running-config": ts.ASA_RUN}


FIRST: dict[str, dict[str, str]] = {
    "R1": ios_set(ts.ROUTE_V1, ts.CDP_V1, ts.BRIEF_V1, ts.RUN_V1),
    "R2": ios_set(tr.IOS, ts.CDP_V1, ts.BRIEF_V1, ts.RUN_V1),
    "N1": nxos_set(),
    "sw1": junos_set(tj.real(tj.TERSE)),
    "sw2": {"show route active-path table BLUE.inet.0 | display xml": JUNOS_XNM},
    "sw3": {"show route active-path table BLUE.inet.0 | display xml": tj.real(tj.ROUTES)},
    "FW1": asa_set(ts.ASA_ROUTE),
}
SECOND: dict[str, dict[str, str]] = {
    "R1": ios_set(ts.ROUTE_V2, ts.CDP_V2, ts.BRIEF_V2, ts.RUN_V2),
    "R2": ios_set(ts.ROUTE_V2, ts.CDP_V2, ts.BRIEF_V2, ts.RUN_V2),
    "N1": nxos_set(),
    "sw1": junos_set(JUNOS_TERSE_UP),
    "FW1": asa_set(ts.ASA_ROUTE.replace("10.60.0.0", "10.61.0.0")),
}


def write_answers(root: Path, answers: dict[str, dict[str, str]]) -> None:
    if root.exists():
        shutil.rmtree(root)
    for name, by_command in answers.items():
        (root / name).mkdir(parents=True)
        for command, text in by_command.items():
            # newline="" keeps the text byte for byte on every system
            with open(root / name / f"{slug(command)}.txt", "w", encoding="utf-8", newline="") as f:
                f.write(text)


def clean(text: str) -> str:
    return text.replace(str(ANSWERS_2), "<ANSWERS-2>").replace(str(ANSWERS), "<ANSWERS>")


def rows_of_record(start: int) -> list[list[Any]]:
    return [[e.device, e.command, e.ok, None if e.error is None else clean(str(e.error))]
            for e in device.record()[start:]]


def route_list(t: Any) -> list[list[Any]]:
    return [[str(r.net), r.protocol, str(r.next_hop), r.interface, r.distance, r.metric] for r in t]


def call(fn: Callable[[], Any], shape: Callable[[Any], Any] = route_list) -> dict[str, Any]:
    start = len(device.record())
    try:
        out: dict[str, Any] = {"result": shape(fn())}
    except Exception as e:  # noqa: BLE001 (the golden records every error as it is)
        out = {"raises": [type(e).__name__, clean(str(e))]}
    out["record"] = rows_of_record(start)
    return out


KINDS: list[tuple[str, Any]] = [("None", None), ("''", ""), ("False", False), ("0", 0), ("1", 1), ("True", True)]


def capture(platform: str, d: Device, extra: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    os.environ["BOGO_REPLAY"] = str(ANSWERS)
    g: dict[str, Any] = {"device": d.name, "platform": platform, "calls": {}}
    c = g["calls"]
    c["routes(d)"] = call(lambda: routes(d))
    c["routes(d, vrf='BLUE')"] = call(lambda: routes(d, vrf="BLUE"))
    if platform != "asa":
        c["routes(d, vrf='NOSUCH')"] = call(lambda: routes(d, vrf="NOSUCH"))
    for label, value in KINDS:
        c[f"routes(d, vrf={label})"] = call(lambda value=value: routes(d, vrf=value))
    if extra:
        extra(c)

    start = len(device.record())
    s = snapshot(d)
    g["snapshot"] = {"routes": [r.columns for r in s.routes], "neighbors": [r.columns for r in s.neighbors],
                     "interfaces": [r.columns for r in s.interfaces], "config": s.config.text,
                     "record": rows_of_record(start)}
    first = HERE / f"{platform}-1.json"
    s.save(str(first))
    os.environ["BOGO_REPLAY"] = str(ANSWERS_2)
    snapshot(d).save(str(HERE / f"{platform}-2.json"))
    os.environ["BOGO_REPLAY"] = str(ANSWERS)
    diff = compare(load_snapshot(str(first)), load_snapshot(str(HERE / f"{platform}-2.json")))
    g["compare"] = {"str": clean(str(diff)), "bool": bool(diff), "repr": clean(repr(diff))}
    g["snapshot_calls"] = {
        "routes(s)": call(lambda: routes(s)),
        "routes(s, vrf=None)": call(lambda: routes(s, vrf=None)),  # type: ignore[arg-type]
        "routes(s, vrf='BLUE')": call(lambda: routes(s, vrf="BLUE")),
    }
    if platform == "nxos":
        g["snapshot_calls"]["routes(s, vrf='default')"] = call(lambda: routes(s, vrf="default"))
    return g


def nxos_extra(c: dict[str, Any]) -> None:
    c["routes(d, vrf='default')"] = call(lambda: routes(N1, vrf="default"))
    c["routes(d, vrf='all')"] = call(lambda: routes(N1, vrf="all"))


def junos_extra(c: dict[str, Any]) -> None:
    c["routes(sw2, vrf='BLUE') <xnm:error>"] = call(lambda: routes(SW2, vrf="BLUE"))
    c["routes(sw3, vrf='BLUE') inet.0 only"] = call(lambda: routes(SW3, vrf="BLUE"))


def main() -> None:
    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    device._Live = no_live  # type: ignore[assignment,misc]  # the seam of tests/test_routes.py
    write_answers(ANSWERS, FIRST)
    write_answers(ANSWERS_2, SECOND)
    for platform, d, extra in (("ios", R2, None), ("iosxe", R1, None), ("nxos", N1, nxos_extra),
                               ("junos", SW1, junos_extra), ("asa", FW1, None)):
        g = capture(platform, d, extra)
        text = json.dumps(g, indent=1, ensure_ascii=False) + "\n"
        with open(HERE / f"{platform}.json", "w", encoding="utf-8", newline="") as f:
            f.write(text)
        print(platform, "captured")


if __name__ == "__main__":
    main()
