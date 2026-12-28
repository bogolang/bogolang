"""The XML answers of a Junos device (DESIGN.md 30.3), read into the rows the other readers use.

A tag is matched on its local name, never on its namespace: the namespace carries the release.
An answer that is not what was asked is an error, never an empty list.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

import os
from pathlib import Path

from bogolang.device import Output, Row, _slug, _tfail

__all__ = ["reply", "kids", "text", "route_rows", "interface_rows", "lldp_rows", "lldp_addresses"]

_END = "</rpc-reply>"


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def kids(e: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in e if _local(c.tag) == name]


def text(e: ET.Element, *names: str) -> str:
    """The text of the first child with one of these names, in the order given; "" when none."""
    for n in names:
        for c in kids(e, n):
            return (c.text or "").strip()
    return ""


def deep(e: ET.Element, name: str) -> str:
    """The text of the first element with this name at any depth under e; "" when none."""
    return next(((c.text or "").strip() for c in e.iter() if _local(c.tag) == name), "")


def attr(e: ET.Element, name: str) -> str:
    """An attribute by its local name (junos:celsius)."""
    return next((v for k, v in e.attrib.items() if _local(k) == name), "")


def _refused(t: str) -> str:
    """The line where the device says it refused the command, or ""."""
    for line in t.splitlines():
        low = line.strip().lower()
        if low.startswith("error:") or "syntax error" in low or "unknown command" in low:
            return line.strip()
    return ""


def reply(out: Output, element: str) -> ET.Element:
    """The element `element` of the answer. RuntimeError for anything else."""
    t = out.text
    where = f"{out.device.name} did not answer '{out.command}' as asked"
    start, end = t.find("<rpc-reply"), t.rfind(_END)
    if start < 0 or end < start:
        why = _refused(t)
        raise RuntimeError(f"{where}: " + (f"it said '{why}'." if why else "the answer is not complete XML."))
    try:  # a banner or a commit-confirmed line after the reply is cut off here
        root = ET.fromstring(t[start:end + len(_END)])
    except ET.ParseError as e:
        raise RuntimeError(f"{where}: the answer is not readable XML ({e}).") from None
    for x in root.iter():
        if _local(x.tag) == "error":  # <xnm:error> inside the reply
            raise RuntimeError(f"{where}: it said '{text(x, 'message') or 'error'}'.")
    found = next((x for x in root.iter() if _local(x.tag) == element), None)
    if found is None:
        raise RuntimeError(f"{where}: the answer has no <{element}>.")
    return found


def _active(rt: ET.Element) -> ET.Element | None:
    entries = kids(rt, "rt-entry")
    for e in entries:
        if kids(e, "current-active") or text(e, "active-tag") == "*":
            return e
    return entries[0] if entries else None


def route_rows(out: Output, table: str, vrf: str = "", snap: bool = False, version: int = 0) -> list[Row]:
    """One row per network of the table, in the columns of the IOS template (routes.py and snapshot.py
    read them). A route to discard or reject has no next hop and no interface. A route that cannot be
    read is a ValueError, with its destination as written in dest: the table is given whole or not at all
    (DESIGN.md 90.61 C8). snap: the read is part of snapshot(). version: when given, a destination of the
    other family cannot be read either (91.10 1c-2)."""
    from bogolang.routes import _route  # routes.py imports this module

    def fail(dest: str) -> ValueError:
        sentence = (f"{out.device.name} answered '{out.command}' with a route of the table {table} that Bogolang "
                    f"cannot read, destination '{dest}'. A table read without it could lack routes, so no table is "
                    "given.")
        replay = os.environ.get("BOGO_REPLAY")
        if replay:
            sentence += (" Under --replay this answer is the saved file "
                         f"{Path(replay) / out.device.name / (_slug(out.command) + '.txt')}.")
        e = ValueError(sentence + (" snapshot() returned nothing." if snap else ""))
        e.dest = dest  # type: ignore[attr-defined]  # still a plain ValueError, as 0.3.0 raised (91.10 1c-1, X123)
        return e

    rows: list[Row] = []
    for t in kids(reply(out, "route-information"), "route-table"):
        if text(t, "table-name") != table:
            continue
        for rt in kids(t, "rt"):
            e = _active(rt)
            dest = text(rt, "rt-destination")
            if e is None or "/" not in dest:
                raise fail(dest)
            hops = kids(e, "nh")
            nh = next((h for h in hops if kids(h, "selected-next-hop")), hops[0] if hops else None)
            net, plen = dest.split("/", 1)
            rows.append(Row({"vrf": vrf, "protocol": text(e, "protocol-name"), "network": net, "prefix_length": plen,
                             "nexthop_ip": text(nh, "to") if nh is not None else "",
                             "nexthop_if": text(nh, "via", "nh-local-interface") if nh is not None else "",
                             "distance": text(e, "preference"), "metric": text(e, "metric"),
                             "nexthop_type": text(e, "nh-type")}))
            r = _route(rows[-1])
            if r is None or (version and r.net.version != version):
                raise fail(dest)
    return rows


def _first_inet(logical: ET.Element) -> str:
    for fam in kids(logical, "address-family"):
        if text(fam, "address-family-name") == "inet":
            for a in kids(fam, "interface-address"):
                return text(a, "ifa-local")
    return ""


def _inet6(logical: ET.Element) -> str:
    """The inet6 addresses of a logical interface as Junos writes them, with their length, joined by one space
    (DESIGN.md 91.10 1d-b); "" for no inet6 family and for one with no address."""
    return " ".join(text(a, "ifa-local") for fam in kids(logical, "address-family")
                    if text(fam, "address-family-name") == "inet6" for a in kids(fam, "interface-address"))


def _nameless(out: Output, element: str, k: int, what: str, entries: str, snap: bool) -> Exception:
    """M26 (DESIGN.md 91.2 1a-8): an entry of the answer that names nothing."""
    return _tfail(out, f"{out.device.name} answered '{out.command}' with an entry that names nothing: {element} "
                       f"number {k} has no {what}. A list read without it could lack {entries}, so no list is given.",
                  snap)


def interface_rows(out: Output, snap: bool = False) -> list[Row]:
    """One row per physical and per logical interface. status is the admin status, proto the oper status,
    ip_address the first IPv4 address of a logical interface as Junos writes it (192.0.2.1/30). A physical
    interface with no name is a ValueError (M26); snap: the read is part of snapshot(). ipv6_address, the last
    column: the inet6 addresses of a logical interface as Junos writes them, joined by one space; snapshot() keeps
    it only when its IPv6 side is read (DESIGN.md 91.10 1d-b)."""
    rows: list[Row] = []
    for k, p in enumerate(kids(reply(out, "interface-information"), "physical-interface"), 1):
        if not text(p, "name"):
            raise _nameless(out, "physical-interface", k, "name", "interfaces", snap)
        for x in [p, *kids(p, "logical-interface")]:
            rows.append(Row({"interface": text(x, "name"), "ip_address": _first_inet(x) if x is not p else "",
                             "status": text(x, "admin-status"), "proto": text(x, "oper-status"),
                             "ipv6_address": _inet6(x) if x is not p else ""}))
    return rows


def lldp_rows(out: Output, snap: bool = False) -> list[Row]:
    """One row per LLDP neighbour, in the columns topology.py reads. An entry with neither a system name nor a
    chassis id is a ValueError (M26); snap: the read is part of snapshot()."""
    rows: list[Row] = []
    for k, n in enumerate(kids(reply(out, "lldp-neighbors-information"), "lldp-neighbor-information"), 1):
        if not (text(n, "lldp-remote-system-name") or text(n, "lldp-remote-chassis-id")):
            raise _nameless(out, "lldp-neighbor-information", k, "lldp-remote-system-name or lldp-remote-chassis-id",
                            "neighbours", snap)
        port, desc = text(n, "lldp-remote-port-id"), text(n, "lldp-remote-port-description")
        kind = text(n, "lldp-remote-port-id-subtype").lower()
        # a port id that is a MAC address or a local number says less than the description
        if desc and (not port or (kind and "interface" not in kind)):
            port = desc
        # the detailed answer writes the local port as a number in lldp-local-port-id and its name elsewhere
        local = [x for x in (text(n, "lldp-local-port-id"), text(n, "lldp-local-interface")) if x]
        # Seen on Junos 26.2 (DESIGN.md 37): by default a device announces its port as a number of its own
        # ("Locally assigned"), not as a name. topology() pairs the two ends of a cable with these numbers.
        number = text(n, "lldp-remote-port-id")
        rows.append(Row({"neighbor_name": text(n, "lldp-remote-system-name"),
                         "local_interface": next((x for x in local if x[:1].isalpha()), local[0] if local else ""),
                         "neighbor_interface": port, "chassis_id": text(n, "lldp-remote-chassis-id"),
                         "mgmt_address": deep(n, "lldp-remote-management-address"),
                         "platform": deep(n, "lldp-remote-system-description"),
                         "local_port_number": next((x for x in local if x.isdigit()), ""),
                         "neighbor_port_number": number if number.isdigit() and "interface" not in kind else ""}))
    return rows


def lldp_addresses(out: Output) -> list[list[str]]:
    """Per row of lldp_rows: the text of every lldp-remote-management-address under its entry, at any depth, in
    order (DESIGN.md 91.10 1e-1). topology.py keeps those IP() reads."""
    return [[(c.text or "").strip() for c in n.iter() if _local(c.tag) == "lldp-remote-management-address"]
            for n in kids(reply(out, "lldp-neighbors-information"), "lldp-neighbor-information")]
