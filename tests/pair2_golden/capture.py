"""Capture of the goldens of pair two of the second half of part 1 of 0.4.0 (steps 1f-a and 1d-b; DESIGN.md 91.10).

CAPTURED AT COMMIT 9371b88, IN A CLEAN WORKTREE, BEFORE ANY CODE OF STEPS 1f-a OR 1d-b EXISTED.
NEVER RUN THIS SCRIPT AGAIN once the code of pair two is in the tree: the files it wrote are the record of what
Bogolang did before the step (0.3.0 with the first half of part 1 and pair one), right or wrong, and the independent
tests (tests/test_snapshot_ipv6_independent.py, tests/test_ipv6_interfaces_independent.py) compare the new code
against them. The builder may not make them again.

What it writes, in the folder of this script:
- today.json:
  - "sets": snapshot(d, vrfs=...) on every answer set of p2_answers.py (saved answers of the repository and
    made-up ones, on iosxe, ios, junos, nxos, asa, aireos): every row of every table with its columns in order,
    the record rows, standard error, or the exception; and routes(s) of the snapshot (its rows, families, reason).
  - "files": for each snapshot file of files/ and each 0.3.0 snapshot file of the repository (tests/vrf_golden,
    examples/snapshot_compare/before), whether load_snapshot then save gives the same bytes, and those bytes.
  - "compare": str(), bool() and the attributes of compare() on pairs of 0.3.0 files.
  - "loader": the sentences of load_snapshot for a few damaged files.
- files/*.json: snapshot files written by Snapshot.save at 9371b88 (version 1 and 2, every platform).
- snapshot_9371b88.pickle, snapshot_diff_9371b88.pickle: objects pickled with the classes of 9371b88 (X193, G13).

The input files are listed from their folders, never from git (a list from git is empty outside a git tree, and
the tests would then be skipped in silence): an empty folder stops the script. Folder paths are written <ANSWERS>
in every text. Run it from the root of the tree:

    python tests/pair2_golden/capture.py

Nothing is contacted: every read is a saved answer (BOGO_REPLAY) and the live transport is replaced by a function
that fails.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import pickle
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
TREE = HERE.parents[1]
TESTS = TREE / "tests"
sys.path.insert(0, str(TREE))
sys.path.insert(0, str(HERE))

os.environ["BOGO_NOW"] = "2026-12-14T09:00:00+01:00"
for k in ("BOGO_DRY", "BOGO_SAVE_REPLAY", "NTC_TEMPLATES_DIR"):
    os.environ.pop(k, None)

from bogolang import device  # noqa: E402
from bogolang.device import Device  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.routes import routes  # noqa: E402
from bogolang.snapshot import compare, load_snapshot, snapshot  # noqa: E402

import p2_answers as A  # noqa: E402

COMMIT = "9371b88"
FILES = HERE / "files"
IPS = {"R1": "192.0.2.1", "R2": "192.0.2.2", "N1": "192.0.2.5", "FW1": "192.0.2.6", "W1": "192.0.2.7",
       "sw1": "192.0.2.14"}
# the snapshot files written here, by answer set
SAVED = {"iosxe-v1": "lab", "iosxe-v2": "lab BLUE", "iosxe-v1-lo0": "lab Loopback0 changed", "ios-v1": "lab ios",
         "ios-r2-v1": "vrfg R2 ios", "nxos-v1": "nxos", "nxos-v2": "nxos BLUE", "asa-v1": "asa", "aireos-v1": "aireos",
         "junos-v1": "j", "junos-v2": "j BLUE", "junos-x152-v1": "j X152"}

ROOT = Path()


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


def clean(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace(str(ROOT), "<ANSWERS>")
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    return value


def run(fn: Callable[[], Any], shape: Callable[[Any], Any]) -> dict[str, Any]:
    start = len(device.record())
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            out: dict[str, Any] = {"result": clean(shape(fn()))}
        except Exception as e:  # noqa: BLE001
            out = {"raises": [type(e).__name__, clean(str(e))]}
    out["record"] = [[e.device, e.command, e.ok, None if e.error is None else clean(str(e.error))]
                     for e in device.record()[start:]]
    out["stderr"] = clean(err.getvalue())
    return out


def rows(table: list[Any]) -> list[list[list[str]]]:
    return [[[c, r[c]] for c in r.columns] for r in table]


def route(r: Any) -> list[Any]:
    return [str(r.net), r.protocol, None if r.next_hop is None else str(r.next_hop), r.interface, r.distance,
            r.metric, str(r)]


def shape_snapshot(s: Any) -> dict[str, Any]:
    path = ROOT / "saved.json"
    s.save(str(path))
    t = routes(s)
    return {"routes": rows(s.routes), "vrf_routes": {k: rows(v) for k, v in s.vrf_routes.items()},
            "neighbors": rows(s.neighbors), "interfaces": rows(s.interfaces), "config_lines": len(s.config.lines),
            "repr": repr(s), "file": path.read_text(encoding="utf-8"),
            "routes(s)": {"routes": [route(r) for r in t], "families": t.families, "ipv6_unread": t.ipv6_unread}}


def the_sets() -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not A.SETS:
        raise AssertionError("no answer set: p2_answers.SETS is empty")
    for name, s in A.SETS.items():
        root = ROOT / A.slug(name)[:-4]
        A.write_set(root, name)
        os.environ["BOGO_REPLAY"] = str(root)
        d = Device(name=s["device"], ip=IP(IPS[s["device"]]), platform=s["platform"])
        global_root = ROOT
        out[name] = run(lambda: snapshot(d, vrfs=list(s["vrfs"])), shape_snapshot)
        out[name]["answers"] = str(root).replace(str(global_root), "<ANSWERS>")
        if name in SAVED.values():
            for f, n in SAVED.items():
                if n == name:
                    FILES.mkdir(exist_ok=True)
                    snapshot_again = snapshot(d, vrfs=list(s["vrfs"]))
                    snapshot_again.save(str(FILES / f"{f}.json"))
    return out


def old_files() -> list[Path]:
    """Every 0.3.0 snapshot file of the repository and every file written in files/, listed from the folders."""
    found = (sorted((TESTS / "vrf_golden").glob("*-[12].json"))
             + sorted((TREE / "examples" / "snapshot_compare" / "before").glob("*.json"))
             + sorted(FILES.glob("*.json")))
    if len(found) < 20:
        raise AssertionError(f"only {len(found)} snapshot files found: a folder is missing")
    return found


def the_files() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for p in old_files():
        key = p.relative_to(TREE).as_posix()
        s = load_snapshot(str(p))
        again = ROOT / "again.json"
        s.save(str(again))
        out[key] = {"same_bytes": again.read_bytes() == p.read_bytes(), "saved_again": again.read_text(encoding="utf-8"),
                    "version": json.loads(p.read_text(encoding="utf-8"))["version"], "platform": s.platform}
    return out


def x178_file() -> Path:
    """A 0.3.0 file that differs from files/iosxe-v1.json in an interface state (Loopback0) and a route (the
    first route row taken out): X178."""
    j = json.loads((FILES / "iosxe-v1-lo0.json").read_text(encoding="utf-8"))
    j["routes"] = j["routes"][1:]
    p = FILES / "iosxe-v1-x178.json"
    with open(p, "w", encoding="utf-8") as f:
        json.dump(j, f, indent=1, ensure_ascii=False)
    return p


def shape_diff(x: Any) -> dict[str, Any]:
    return {"str": str(x), "bool": bool(x), "repr": repr(x), "routes_added": rows(x.routes_added),
            "routes_removed": rows(x.routes_removed), "interfaces_changed": [[rows([a])[0], rows([b])[0]]
                                                                             for a, b in x.interfaces_changed]}


def the_compares() -> dict[str, Any]:
    out: dict[str, Any] = {}
    pairs = [(f"tests/vrf_golden/{p}-1.json", f"tests/vrf_golden/{p}-2.json")
             for p in ("ios", "iosxe", "nxos", "asa", "junos")]
    pairs += [("tests/pair2_golden/files/iosxe-v1.json", "tests/pair2_golden/files/iosxe-v1-x178.json"),
              ("tests/pair2_golden/files/iosxe-v1.json", "tests/pair2_golden/files/iosxe-v1.json"),
              ("tests/pair2_golden/files/iosxe-v1.json", "tests/pair2_golden/files/iosxe-v1-lo0.json"),
              ("tests/pair2_golden/files/nxos-v1.json", "tests/pair2_golden/files/nxos-v2.json"),
              ("tests/pair2_golden/files/junos-v1.json", "tests/pair2_golden/files/junos-v2.json")]
    for a, b in pairs:
        out[f"{a} {b}"] = run(lambda: compare(load_snapshot(str(TREE / a)), load_snapshot(str(TREE / b))), shape_diff)
    return out


def the_loader() -> dict[str, Any]:
    out: dict[str, Any] = {}
    base = json.loads((FILES / "iosxe-v2.json").read_text(encoding="utf-8"))
    cases = {"version 4": {**base, "version": 4}, "version 2 with vrfs {}": {**base, "vrfs": {}},
             "version 3": {**base, "version": 3}}
    for name, j in cases.items():
        p = ROOT / "damaged.json"
        p.write_text(json.dumps(j, indent=1), encoding="utf-8")
        out[name] = run(lambda: load_snapshot(str(p)), lambda s: repr(s))
        out[name] = clean(out[name])
        out[name]["path"] = "<FILE>"
        for k in ("raises",):
            if k in out[name]:
                out[name][k] = [x.replace(str(p), "<FILE>") for x in out[name][k]]
    return out


def pickles() -> None:
    s = load_snapshot(str(FILES / "iosxe-v1.json"))
    (HERE / "snapshot_9371b88.pickle").write_bytes(pickle.dumps(s))
    x = compare(s, load_snapshot(str(FILES / "iosxe-v1-x178.json")))
    (HERE / "snapshot_diff_9371b88.pickle").write_bytes(pickle.dumps(x))


def main() -> None:
    global ROOT
    device._Live = no_live  # type: ignore[assignment,misc]
    device._RECORD.clear()
    with tempfile.TemporaryDirectory() as tmp:
        ROOT = Path(tmp) / "answers"
        ROOT.mkdir()
        sets = the_sets()
        x178_file()
        result = {"commit": COMMIT, "sets": sets, "files": the_files(), "compare": the_compares(),
                  "loader": the_loader()}
    with open(HERE / "today.json", "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(result, indent=1, ensure_ascii=False) + "\n")
    pickles()
    print(f"captured: {len(result['sets'])} answer sets, {len(result['files'])} files, "
          f"{len(result['compare'])} comparisons, {len(result['loader'])} loader cases")


if __name__ == "__main__":
    main()
