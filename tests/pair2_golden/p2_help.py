"""Helpers of the independent tests of pair two (steps 1f-a and 1d-b; DESIGN.md 91.10): the words of the contract
(section 8, written out whole), the replay folder of an answer set, and the golden of 9371b88. Written from the
contract; imports nothing of the code of the step."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from bogolang import device
from bogolang.device import Device
from bogolang.net import IP

import p2_answers as A

HERE = Path(__file__).resolve().parent
TODAY = json.loads((HERE / "today.json").read_text(encoding="utf-8"))
SETS = TODAY["sets"]
if len(SETS) < 70:
    raise AssertionError(f"the golden of pair two holds {len(SETS)} answer sets: it is damaged")

IPS = {"R1": "192.0.2.1", "R2": "192.0.2.2", "N1": "192.0.2.5", "FW1": "192.0.2.6", "W1": "192.0.2.7",
       "sw1": "192.0.2.14"}


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


def setup(root: Path, monkeypatch: Any) -> None:
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("BOGO_REPLAY", str(root))
    for k in ("BOGO_SAVE_REPLAY", "BOGO_DRY", "NTC_TEMPLATES_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-14T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_Live", no_live)


def place(root: Path, name: str, monkeypatch: Any, change: dict[str, str | None] | None = None) -> Path:
    """Write the answer set into root/<set slug>/<device>/ (as the capture did), with more changes, and point
    BOGO_REPLAY at root/<set slug>. Give that folder (the replay folder)."""
    folder = root / A.slug(name)[:-4]
    dev = A.write_set(folder, name)
    for k, v in (change or {}).items():
        if v is None:
            (dev / k).unlink()
        else:
            with open(dev / k, "w", encoding="utf-8", newline="") as f:
                f.write(v)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    return folder


def dev(name: str) -> Device:
    s = A.SETS[name]
    return Device(name=s["device"], ip=IP(IPS[s["device"]]), platform=s["platform"])


def unmask(value: Any, root: Path) -> Any:
    if isinstance(value, str):
        return re.sub(r"<ANSWERS>([^ '\"]*)", lambda m: str(root) + m[1].replace("\\", os.sep), value)
    if isinstance(value, list):
        return [unmask(v, root) for v in value]
    if isinstance(value, dict):
        return {k: unmask(v, root) for k, v in value.items()}
    return value


def gold(name: str, root: Path) -> dict[str, Any]:
    """The golden of an answer set, its paths those of root (the folder place() wrote the sets in)."""
    return unmask(SETS[name], root)


def rows(table: list[Any]) -> list[list[list[str]]]:
    return [[[c, r[c]] for c in r.columns] for r in table]


def without(table: list[list[list[str]]], column: str) -> list[list[list[str]]]:
    return [[p for p in r if p[0] != column] for r in table]


def record() -> list[list[Any]]:
    return [[e.device, e.command, e.ok, None if e.error is None else str(e.error)] for e in device.record()]


def commands() -> list[str]:
    return [e.command for e in device.record()]


def route(r: Any) -> list[Any]:
    return [str(r.net), r.protocol, None if r.next_hop is None else str(r.next_hop), r.interface, r.distance,
            r.metric, str(r)]


def is6(row: Any) -> bool:
    return ":" in row["network"]


# --- the words (91.10 section 8; 91.2 section 8; 90.61 2.5) ------------------------------------------------

def saved(folder: Path, d: str, command: str) -> str:
    return str(folder / d / A.slug(command))


def tail(folder: Path, d: str, command: str) -> str:
    return f"; under --replay this answer is the saved file {saved(folder, d, command)}"


def m35(d: str, reason: str) -> str:
    return f"warning: {d}: snapshot(): the IPv6 part was not read: {reason}. The snapshot holds the IPv4 part only."


def m9(d: str, command: str, n: int, line: str) -> str:
    return (f"warning: {d} printed a log message inside its answer to '{command}', line {n}; it is not part of the "
            f"table: '{line}'")


def u6_refused(command: str) -> str:
    return f"the device refused '{command}': % Invalid input detected at '^' marker"


def u8(folder: Path, d: str, command: str) -> str:
    return (f"there is no saved answer for '{command}' under --replay (the file needed is {saved(folder, d, command)}; "
            "save the answers again with --save-replay to see the IPv6 routes)")


def u8a(folder: Path, d: str, command: str = A.V6) -> str:
    return (f"there is no saved answer for '{command}' under --replay (the file needed is {saved(folder, d, command)}; "
            "save the answers again with --save-replay to see the IPv6 addresses)")


def u9(platform: str) -> str:
    return f"on platform {platform} this version of Bogolang reads the IPv4 table only"


U15B = ("it is a snapshot that holds no IPv6 part: it was saved by an earlier version of Bogolang, or built by a "
        "program")


def u12(folder: Path, d: str = "sw1") -> str:
    return f"the answer to '{A.J_ROUTES}' holds no table inet6.0" + tail(folder, d, A.J_ROUTES)


def u14(folder: Path, n: int, line: str, more: int, d: str = "R1") -> str:
    m = f", and {more} more" if more else ""
    return (f"line {n} of the answer to '{A.V6}' is a line Bogolang does not read in a list of IPv6 interfaces: "
            f"'{line}'{m}" + tail(folder, d, A.V6))


def u15_empty(folder: Path, d: str = "R1") -> str:
    return f"the answer to '{A.V6}' was empty" + tail(folder, d, A.V6)


def u15_said(folder: Path, line: str, d: str = "R1") -> str:
    return f"the answer to '{A.V6}' holds no interface; it said: '{line}'" + tail(folder, d, A.V6)


def u16(iface: str, six_first: bool = False) -> str:
    c4, c6 = (A.V6, A.V4) if six_first else (A.V4, A.V6)
    return f"the interface '{iface}' is in the answer to '{c4}' and not in the answer to '{c6}'"


def u17(folder: Path, iface: str, text: str, d: str = "sw1") -> str:
    return (f"the interface '{iface}' of the answer to '{A.J_IF}' holds an inet6 address Bogolang cannot read: "
            f"'{text}'" + tail(folder, d, A.J_IF))


def warnings_of(err: str) -> list[str]:
    return [x for x in err.splitlines() if x.startswith("warning:")]


# --- Junos: the ipv6_address the contract gives each row, read from the answer itself (4.2, Junos) -------------

def junos_ipv6(text: str) -> list[tuple[str, str]]:
    """(interface, ipv6_address) per row, in the order of the rows of 0.3.0 (each physical interface, then its
    logical ones): "" for a physical one, else the ifa-local of its inet6 family joined by one space."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(text.strip())

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    def kids(x: Any, name: str) -> list[Any]:
        return [k for k in x if local(k.tag) == name]

    def name_of(x: Any) -> str:
        return next((k.text or "").strip() for k in x if local(k.tag) == "name")

    out: list[tuple[str, str]] = []
    info = next(x for x in root.iter() if local(x.tag) == "interface-information")
    for p in kids(info, "physical-interface"):
        out.append((name_of(p), ""))
        for lg in kids(p, "logical-interface"):
            six: list[str] = []
            for af in kids(lg, "address-family"):
                if any((k.text or "").strip() == "inet6" for k in kids(af, "address-family-name")):
                    for ia in kids(af, "interface-address"):
                        six += [(k.text or "").strip() for k in kids(ia, "ifa-local")]
            out.append((name_of(lg), " ".join(six)))
    return out
