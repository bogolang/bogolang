"""Capture of the goldens of pair one of the second half of part 1 of 0.4.0 (steps 1c, 1e, 1d-a; DESIGN.md 91.10).

CAPTURED AT COMMIT 10c2979, IN A CLEAN WORKTREE, BEFORE ANY CODE OF STEPS 1c, 1e OR 1d-a EXISTED.
NEVER RUN THIS SCRIPT AGAIN once the code of pair one is in the tree: the files it wrote are the record of
what Bogolang 0.3.0 (with the first half of part 1) did, right or wrong, and the independent tests
(tests/test_routes_junos6_independent.py, tests/test_neighbors_addresses_independent.py,
tests/test_confobj_ipv6_independent.py) compare the new code against them. The builder may not make them again.

What it writes, in the folder of this script:
- today.json:
  - "routes": Junos routes(d) and routes(d, vrf=X) on the saved and made-up answers (p1_answers.py): the rows,
    the record rows, standard error, or the exception; vrfs(d); and what today's junosxml.route_rows gives for
    the table inet6.0 of the saved answer and for the made-up table BOGO-A.inet6.0 (route_rows has no family
    check at 10c2979, so it reads them; 1c-1 says the IPv6 rows are read "by the same route_rows").
  - "neighbors": neighbors(d) and topology([d]) on every saved neighbour answer of the repository, on every
    platform that reads its form, and on the made-up answers of p1_answers.py.
  - "configs": every interface of every saved configuration of the repository, on every platform that uses
    the configuration object.
- neighbor_0_3_0.pickle, interface_config_0_3_0.pickle, junos_interface_0_3_0.pickle: objects pickled with
  the classes of 10c2979 (X144, X153, G13).

Folder paths are written <ANSWERS> in every text. Run it from the root of the tree:

    python tests/pair1_golden/capture.py

Nothing is contacted: every read is a saved answer (BOGO_REPLAY) and the live transport is replaced by a
function that fails.
"""
from __future__ import annotations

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
TESTS = TREE / "tests"
sys.path.insert(0, str(TREE))
sys.path.insert(0, str(HERE))

os.environ["BOGO_NOW"] = "2026-12-14T09:00:00+01:00"
for k in ("BOGO_DRY", "BOGO_SAVE_REPLAY", "NTC_TEMPLATES_DIR"):
    os.environ.pop(k, None)

from bogolang import device, junosxml  # noqa: E402
from bogolang.device import Config, Device, Output  # noqa: E402
from bogolang.net import IP, Intf  # noqa: E402
from bogolang.routes import routes, vrfs  # noqa: E402
from bogolang.snapshot import snapshot  # noqa: E402
from bogolang.topology import Neighbor, neighbors, topology  # noqa: E402

import p1_answers as A  # noqa: E402

COMMIT = "10c2979"


def slug(command: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


def put(root: Path, name: str, command: str, text: str) -> None:
    (root / name).mkdir(parents=True, exist_ok=True)
    with open(root / name / f"{slug(command)}.txt", "w", encoding="utf-8", newline="") as f:
        f.write(text)


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


ROOT: Path = Path()


def clean(text: str) -> str:
    return text.replace(str(ROOT), "<ANSWERS>")


def deep_clean(value: Any) -> Any:
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, list):
        return [deep_clean(v) for v in value]
    if isinstance(value, dict):
        return {k: deep_clean(v) for k, v in value.items()}
    return value


def run(fn: Callable[[], Any], shape: Callable[[Any], Any]) -> dict[str, Any]:
    start = len(device.record())
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            out: dict[str, Any] = {"result": deep_clean(shape(fn()))}
        except Exception as e:  # noqa: BLE001
            out = {"raises": [type(e).__name__, clean(str(e))]}
    out["record"] = [[e.device, e.command, e.ok, None if e.error is None else clean(str(e.error))]
                     for e in device.record()[start:]]
    out["stderr"] = clean(err.getvalue())
    return out


def route(r: Any) -> list[Any]:
    return [str(r.net), r.protocol, None if r.next_hop is None else str(r.next_hop), r.interface, r.distance,
            r.metric, str(r)]


def shape_table(t: Any) -> dict[str, Any]:
    return {"routes": [route(r) for r in t], "len": len(t), "repr": repr(t)}


# ----------------------------------------------------------------------------------------------
# routes
# ----------------------------------------------------------------------------------------------

def junos_routes() -> dict[str, Any]:
    sw = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")
    folder = ROOT / "routes"
    os.environ["BOGO_REPLAY"] = str(folder)
    out: dict[str, Any] = {}

    def global_read(key: str, text: str) -> None:
        put(folder, "sw1", A.ROUTES, text)
        out[key] = run(lambda: routes(sw), shape_table)

    global_read("global", A.GLOBAL)
    global_read("global F1", A.GLOBAL_F1)
    global_read("global no inet6", A.NO_INET6)
    global_read("global empty inet6", A.EMPTY_INET6)
    global_read("global bad6 noentry", A.BAD6_NOENTRY)
    global_read("global bad6 v4dest", A.BAD6_V4DEST)
    global_read("global bad4 noentry X123", A.BAD4_NOENTRY)
    put(folder, "sw1", A.ROUTES, A.GLOBAL)
    for vrf, text in (("BOGO-A", A.F2), ("BOGO-B", A.F3), ("BOGO", A.F8), ("mgmt_junos", A.F6), ("NOPE-X", A.F7)):
        put(folder, "sw1", A.cmd4(vrf), text)
        out[f"vrf {vrf}"] = run(lambda v=vrf: routes(sw, vrf=v), shape_table)
    put(folder, "sw1", "show route instance | display xml", A.F9)
    out["vrfs"] = run(lambda: vrfs(sw), list)

    # what today's route_rows reads of a table inet6.0 (no family check at 10c2979)
    def rows_of(text: str, command: str, table: str, vrf: str) -> Any:
        from bogolang.routes import _route
        o = Output(text, command, sw)
        return [route(_route(r)) for r in junosxml.route_rows(o, table, vrf)]

    out["route_rows inet6.0 of global"] = run(lambda: rows_of(A.GLOBAL, A.ROUTES, "inet6.0", ""), list)
    out["route_rows BOGO-A.inet6.0"] = run(lambda: rows_of(A.V6_A, A.cmd6("BOGO-A"), "BOGO-A.inet6.0", "BOGO-A"),
                                           list)
    out["route_rows Y.inet6.0"] = run(lambda: rows_of(A.V6_Y, A.cmd6("BOGO-A"), "Y.inet6.0", "BOGO-A"), list)

    # snapshot with a vrf on junos (READING 5: pair one changes no snapshot)
    for cmd, f in (("show interfaces terse | display xml", "show_interfaces_terse_display_xml.txt"),
                   ("show configuration", "show_configuration.txt"),
                   (A.JLLDP, "show_lldp_neighbors_detail_display_xml.txt")):
        put(folder, "sw1", cmd, A.read(TESTS / "vrf_golden" / "answers" / "sw1" / f))
    put(folder, "sw1", A.cmd4("BOGO-A"), A.F2)
    put(folder, "sw1", A.cmd6("BOGO-A"), A.V6_A)
    out["snapshot vrfs BOGO-A"] = run(lambda: snapshot(sw, vrfs=["BOGO-A"]), lambda s: {
        "routes": [[r[c] for c in r.columns] for r in s.routes],
        "vrf_routes": {k: [[r[c] for c in r.columns] for r in v] for k, v in s.vrf_routes.items()}})
    return out


# ----------------------------------------------------------------------------------------------
# neighbours
# ----------------------------------------------------------------------------------------------

def shape_neighbors(ns: Any) -> list[list[Any]]:
    return [[n.device, str(n.local_port), n.name, n.port, n.platform, None if n.ip is None else str(n.ip),
             n.source, repr(n)] for n in ns]


def shape_topology(t: Any) -> dict[str, Any]:
    return {"nodes": list(t.nodes), "links": [[k.a, str(k.a_port), k.b, str(k.b_port)] for k in t.links],
            "failed": [list(f) for f in t.failed]}


def platform_of(folder: str) -> list[str]:
    head = folder.split("-")[0]
    return {"cdp": ["iosxe", "ios"], "lldp": ["iosxe", "ios"], "both": ["iosxe", "ios"], "good": ["iosxe", "ios"],
            "if": ["iosxe", "ios"], "nx": ["nxos"], "nxc": ["nxos"], "nxl": ["nxos"], "wlc": ["aireos"],
            "j": ["junos"]}.get(head, [])


def saved_neighbour_folders() -> list[tuple[str, Path, list[str]]]:
    """(key, folder, platforms) of every saved neighbour answer of the repository."""
    out: list[tuple[str, Path, list[str]]] = []
    for sub in ("answers", "added"):
        for f in sorted((TESTS / "tables_golden" / sub).iterdir()):
            p = platform_of(f.name)
            if p and any((f / n).exists() for n in ("show_cdp_neighbors_detail.txt", "show_lldp_neighbors_detail.txt",
                                                     "show_lldp_neighbors_detail_display_xml.txt")):
                out.append((f"tables_golden/{sub}/{f.name}", f, p))
    for base in ("answers", "answers-2"):
        for name, p in (("R1", ["iosxe", "ios"]), ("R2", ["iosxe", "ios"]), ("N1", ["nxos"])):
            out.append((f"vrf_golden/{base}/{name}", TESTS / "vrf_golden" / base / name, p))
    for name in ("R1", "R2"):
        out.append((f"ipv6_lab/{name}", TESTS / "ipv6_lab" / name, ["iosxe", "ios"]))
    out.append(("page_outputs/messages/n1", TESTS / "page_outputs" / "messages" / "saved" / "n1", ["nxos"]))
    for name in ("core-sw1", "access-sw2"):
        out.append((f"page_outputs/neighbors/{name}", TESTS / "page_outputs" / "neighbors" / "saved" / name,
                    ["iosxe", "ios"]))
    for base in ("saved", "saved_before"):
        for name in ("core-sw1", "edge-rt1"):
            out.append((f"examples/snapshot_compare/{base}/{name}", TREE / "examples" / "snapshot_compare" / base / name,
                        ["iosxe", "ios"]))
    return out


# made-up answers: key -> (platform, {command: text})
def made_cases() -> dict[str, tuple[str, dict[str, str]]]:
    ios = lambda c, l: {A.CDP: c, A.LLDP: l}  # noqa: E731
    return {
        "X145 lab cdp": ("iosxe", ios(A.LAB_CDP_R1, A.LLDP_OFF)),
        "X145 mgmt other": ("iosxe", ios(A.CDP_MGMT_OTHER, A.LLDP_OFF)),
        "X145 mgmt only4": ("iosxe", ios(A.CDP_MGMT_ONLY4, A.LLDP_OFF)),
        "R4 mgmt only4 global6": ("iosxe", ios(A.CDP_MGMT_ONLY4_GLOBAL6, A.LLDP_OFF)),
        "X146 g6 ll": ("iosxe", ios(A.CDP_G6_LL, A.LLDP_OFF)),
        "X146 ll only": ("iosxe", ios(A.CDP_LL_ONLY, A.LLDP_OFF)),
        "X146 ula": ("iosxe", ios(A.CDP_ULA, A.LLDP_OFF)),
        "X146 mcast": ("iosxe", ios(A.CDP_MCAST, A.LLDP_OFF)),
        "X146 loopback6": ("iosxe", ios(A.CDP_LOOPBACK6, A.LLDP_OFF)),
        "X146 zone": ("iosxe", ios(A.CDP_ZONE, A.LLDP_OFF)),
        "same twice": ("iosxe", ios(A.CDP_SAME_TWICE, A.LLDP_OFF)),
        "X147 lab lldp": ("iosxe", ios(A.CDP_OFF, A.LAB_LLDP_R1)),
        "X147 v6 only": ("iosxe", ios(A.CDP_OFF, A.LLDP_V6_ONLY)),
        "X147 two": ("iosxe", ios(A.CDP_OFF, A.LLDP_TWO)),
        "lldp oid": ("iosxe", ios(A.CDP_OFF, A.LLDP_OID)),
        "X148 merge": ("iosxe", ios(A.CDP_V4_ONLY, A.LLDP_V6_ONLY_R6)),
        "X148 merge ll": ("iosxe", ios(A.CDP_LL_ONLY_R6, A.LLDP_V6_ONLY_R6)),
        "X149 two ip": ("iosxe", ios(A.CDP_OFF, A.LLDP_TWO_IP)),
        "X150": ("nxos", {A.CDP: A.NXC_X150, A.LLDP: A.LLDP_OFF}),
        "X150 no4": ("nxos", {A.CDP: A.NXC_X150_NO4, A.LLDP: A.LLDP_OFF}),
        "X150 empty": ("nxos", {A.CDP: A.NXC_X150_EMPTY, A.LLDP: A.LLDP_OFF}),
        "X151": ("aireos", {A.CDP: A.WLC_X151}),
        "X152": ("junos", {A.JLLDP: A.J_X152}),
        "X152 ll": ("junos", {A.JLLDP: A.J_X152_LL}),
        "X188": ("junos", {A.JLLDP: A.J_X188}),
        "junos v4 then v6": ("junos", {A.JLLDP: A.J_V4_THEN_V6}),
        "junos wrong type": ("junos", {A.JLLDP: A.J_WRONG_TYPE}),
        "X189 v4": ("nxos", {A.CDP: A.CDP_OFF, A.LLDP: A.NXL_X189_V4}),
        "X189 v6": ("nxos", {A.CDP: A.CDP_OFF, A.LLDP: A.NXL_X189_V6}),
        "X154 part": ("iosxe", ios(A.CDP_PART, A.LLDP_OFF)),
        "lab both": ("iosxe", ios(A.LAB_CDP_R1, A.LAB_LLDP_R1)),
    }


JUNOS_FILES = {"show route active-path | display xml": "show_route_active_path_display_xml.txt",
               "show interfaces terse | display xml": "show_interfaces_terse_display_xml.txt",
               "show configuration": "show_configuration.txt"}


def name_of(key: str) -> str:
    return "n-" + slug(key).strip("_")


def all_neighbours() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, folder, plats in saved_neighbour_folders():
        if not folder.exists():
            out[key] = {"missing": True}
            continue
        for p in plats:
            root = ROOT / "saved" / slug(key) / p
            shutil.copytree(folder, root / folder.name)
            os.environ["BOGO_REPLAY"] = str(root)
            d = Device(name=folder.name, ip=IP("192.0.2.200"), platform=p)
            out[f"{key} {p}"] = {"neighbors": run(lambda: neighbors(d), shape_neighbors),
                                 "topology": run(lambda: topology([d], parallel=1), shape_topology)}
    # the two Junos lab answers of tests/junos_real (their file names are not slugs)
    for name in ("lab-sw1", "lab-sw2"):
        root = ROOT / "saved" / "junos_real" / name
        put(root, name, A.JLLDP, A.read(TESTS / "junos_real" / f"{name}_show_lldp_neighbors_detail_display_xml.txt"))
        os.environ["BOGO_REPLAY"] = str(root)
        d = Device(name=name, ip=IP("192.0.2.200"), platform="junos")
        out[f"junos_real/{name} junos"] = {"neighbors": run(lambda: neighbors(d), shape_neighbors),
                                           "topology": run(lambda: topology([d], parallel=1), shape_topology)}
    for key, (p, files) in made_cases().items():
        root = ROOT / "made"
        name = name_of(key)
        for c, t in files.items():
            put(root, name, c, t)
        os.environ["BOGO_REPLAY"] = str(root)
        d = Device(name=name, ip=IP("192.0.2.201"), platform=p)
        out[f"made {key}"] = {"neighbors": run(lambda: neighbors(d), shape_neighbors)}
        if p == "junos":  # the row's mgmt_address of a snapshot (D67)
            for c, f in JUNOS_FILES.items():
                put(root, name, c, A.read(TESTS / "vrf_golden" / "answers" / "sw1" / f))
            out[f"made {key}"]["snapshot rows"] = run(
                lambda: snapshot(d), lambda s: [{c: r[c] for c in r.columns} for r in s.neighbors])
    return out


# ----------------------------------------------------------------------------------------------
# configurations
# ----------------------------------------------------------------------------------------------

def config_files() -> list[tuple[str, Path, list[str]]]:
    # Changed 2026-12-14 (build of 1f-a and 1d-b): the files are found by walking the tree, not by `git ls-files`,
    # so the list is the same outside a git tree (a tar copy on Linux, the public copy), where git gave an empty list
    # and the tests that read it were skipped in silence. A folder whose name starts with a dot, and __pycache__, are
    # passed over. Checked on 2026-12-14 in the worktree and the main tree: the same list, in the same order, as
    # `git ls-files` gives. An empty list is an error, never zero tests.
    rels = []
    for top, dirs, files in os.walk(TREE):
        dirs[:] = [x for x in dirs if not x.startswith(".") and x != "__pycache__"]
        rels += [Path(top, f).relative_to(TREE).as_posix() for f in files]
    out = []
    for rel in sorted(rels):
        p = TREE / rel
        base = p.name
        if rel.startswith("docs/") or not rel:
            continue
        if base in ("show_running_config.txt",) or base.endswith(".cfg"):
            out.append((rel, p, ["ios", "iosxe", "nxos", "asa"]))
        elif base.startswith("show_configuration") or base.endswith(".conf"):
            out.append((rel, p, ["junos"]))
    if not out:
        raise RuntimeError(f"config_files(): no saved configuration found under {TREE}")
    return out


def shape_interface(i: Any) -> dict[str, Any]:
    return {"name": str(i.name), "description": i.description, "shutdown": i.shutdown,
            "address": None if i.address is None else str(i.address), "mode": i.mode,
            "access_vlan": i.access_vlan, "trunk_vlans": None if i.trunk_vlans is None else str(i.trunk_vlans),
            "repr": repr(i), "lines": list(i.lines), "find_ipv6": i.find("ipv6"),
            "find_inet6_address": i.find("family inet6 address"),
            "find_switching": i.find("family ethernet-switching")}


def all_configs() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for rel, p, plats in config_files():
        text = A.read(p)
        for plat in plats:
            c = Config(Device(name="c1", ip=IP("192.0.2.1"), platform=plat), text, "2026-12-14T08:00:00+00:00")
            out[f"{rel} {plat}"] = run(lambda: c.interfaces, lambda xs: [shape_interface(i) for i in xs])
    return out


def pickles() -> None:
    n = Neighbor("R1", Intf("Ethernet0/1"), "R2.lab.example", "Ethernet0/1", "Linux Unix", IP("192.0.2.2"), "cdp")
    (HERE / "neighbor_0_3_0.pickle").write_bytes(pickle.dumps(n))
    c = Config(Device(name="c1", ip=IP("192.0.2.1"), platform="iosxe"), A.X138, "2026-12-14T08:00:00+00:00")
    (HERE / "interface_config_0_3_0.pickle").write_bytes(pickle.dumps(c.interfaces[0]))
    j = Config(Device(name="j1", ip=IP("192.0.2.1"), platform="junos"),
               "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n", "2026-12-14T08:00:00+00:00")
    (HERE / "junos_interface_0_3_0.pickle").write_bytes(pickle.dumps(j.interfaces[1]))


def main() -> None:
    global ROOT
    device._Live = no_live  # type: ignore[assignment,misc]
    device._RECORD.clear()
    with tempfile.TemporaryDirectory() as tmp:
        ROOT = Path(tmp) / "answers"
        result = {"commit": COMMIT, "routes": junos_routes(), "neighbors": all_neighbours(),
                  "configs": all_configs()}
    with open(HERE / "today.json", "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(result, indent=1, ensure_ascii=False) + "\n")
    pickles()
    print(f"captured: {len(result['routes'])} route calls, {len(result['neighbors'])} neighbour reads, "
          f"{len(result['configs'])} configurations")


if __name__ == "__main__":
    main()
