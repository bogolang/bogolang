"""What compare() gave for two snapshots before it took two topologies (DESIGN.md 91.27, step 6g).

Captured at commit 84e2a4b, before any code of step 6g existed. NEVER RUN IT AGAIN: today.json is the record that
tests/test_topology_compare_independent.py compares with. Nothing is contacted: every row is made up here, with the
addresses kept for documents.

    python tests/compare_golden/capture.py
"""
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def net(network: str, length: str, hop: str, protocol: str = "S", metric: str = "0") -> dict[str, str]:
    return {"vrf": "", "protocol": protocol, "type": "", "network": network, "prefix_length": length, "distance": "1",
            "metric": metric, "nexthop_ip": hop, "nexthop_if": "Gi0/0/0", "uptime": "1d"}


def near(name: str, local: str, port: str) -> dict[str, str]:
    return {"neighbor_name": name, "mgmt_address": "192.0.2.9", "platform": "cisco C9300", "local_interface": local,
            "neighbor_interface": port}


def port(name: str, ip: str, status: str = "up", ipv6: str | None = None) -> dict[str, str]:
    row = {"interface": name, "ip_address": ip, "status": status, "proto": status}
    return row if ipv6 is None else {**row, "ipv6_address": ipv6}


V4 = [net("192.0.2.0", "24", "198.51.100.1"), net("203.0.113.0", "24", "198.51.100.2", "O", "20")]
V6 = [net("2001:db8:1::", "64", "2001:db8::1")]
PORTS = [port("Gi0/0/0", "198.51.100.9"), port("Gi0/0/1", "192.0.2.1")]
NEAR = [near("sw1.example", "Gi0/0/1", "Gi1/0/1")]
CONFIG = "hostname r1\n!\ninterface GigabitEthernet0/0/1\n ip address 192.0.2.1 255.255.255.0\n"
SIDES: dict[str, dict[str, Any]] = {
    "base": {"routes": V4, "neighbors": NEAR, "interfaces": PORTS},
    "again": {"routes": [net("192.0.2.0", "24", "198.51.100.1", metric="7"), V4[1]], "neighbors": NEAR, "interfaces": PORTS},
    "moved": {"routes": [V4[0], net("203.0.113.0", "24", "198.51.100.3", "O", "20")], "neighbors": [near("sw2.example", "Gi0/0/2", "1")],
              "interfaces": [port("Gi0/0/0", "198.51.100.9", "down"), port("Gi0/0/2", "192.0.2.5")],
              "config": CONFIG.replace("192.0.2.1", "192.0.2.2")},
    "vrf": {"routes": V4, "neighbors": NEAR, "interfaces": PORTS, "vrf_routes": {"red": V4[:1], "blue": []}},
    "vrf moved": {"routes": V4, "neighbors": NEAR, "interfaces": PORTS, "vrf_routes": {"red": V4[1:]}},
    "both": {"routes": V4 + V6, "neighbors": NEAR, "interfaces": [port("Gi0/0/0", "198.51.100.9", ipv6="2001:db8::9")],
             "families": (4, 6)},
    "both moved": {"routes": V4, "neighbors": NEAR, "interfaces": [port("Gi0/0/0", "198.51.100.9", ipv6="2001:db8::a")],
                   "families": (4, 6)},
    "only 4": {"routes": V4, "neighbors": NEAR, "interfaces": PORTS, "families": (4,), "ipv6_unread": "the answer was refused"},
    "other": {"device": "r2", "routes": V4, "neighbors": NEAR, "interfaces": PORTS},
}


def side(name: str) -> Any:
    from bogolang.device import Config, Device, Row
    from bogolang.net import IP
    from bogolang.snapshot import Snapshot

    s = dict(SIDES[name])
    device, config = s.pop("device", "r1"), s.pop("config", CONFIG)
    rows = {k: [Row(r) for r in s.pop(k)] for k in ("routes", "neighbors", "interfaces")}
    if "vrf_routes" in s:
        s["vrf_routes"] = {k: [Row(r) for r in v] for k, v in s["vrf_routes"].items()}
    when = datetime.datetime(2026, 12, 27, 8, 0, tzinfo=datetime.timezone.utc)
    return Snapshot(device, "iosxe", when, rows["routes"], rows["neighbors"], rows["interfaces"],  # type: ignore[arg-type]
                    Config(Device(name=device, ip=IP("192.0.2.1"), platform="iosxe"), config, "2026-12-27T08:00:00"), **s)


def plain(value: Any) -> Any:
    from bogolang.device import Row

    if isinstance(value, Row):
        return {k: value[k] for k in value.columns}
    return [plain(x) for x in value] if isinstance(value, (list, tuple)) else value if isinstance(value, (str, bool)) else str(value)


def look() -> dict[str, Any]:
    """Every pair of sides, both ways: the type, bool, repr, text and fields of what compare gives, or its error."""
    from bogolang.snapshot import compare

    got: dict[str, Any] = {}
    for a in SIDES:
        for b in SIDES:
            try:
                d = compare(side(a), side(b))
            except Exception as e:
                got[f"{a} > {b}"] = [type(e).__name__, str(e)]
                continue
            got[f"{a} > {b}"] = {"type": type(d).__name__, "bool": bool(d), "repr": repr(d), "str": str(d).splitlines(),
                                 "fields": {k: plain(v) for k, v in vars(d).items()}}
    return got


if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parents[1]))
    from bogolang.topology import Topology

    assert not hasattr(Topology, "tree"), "step 6g exists: this golden is never made again"
    (HERE / "today.json").write_text(json.dumps(look(), indent=1) + "\n", encoding="utf-8", newline="\n")
