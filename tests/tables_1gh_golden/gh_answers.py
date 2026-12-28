"""The made-up answers and programs shared by tests/tables_1gh_golden/capture.py and the independent
tests of steps 1g and 1h of 0.4.0 (DESIGN.md 91.2 sections 6, 7, 11). Document ranges only.

Not a test file. Do not change a value here once today.json is captured: the golden was made with it.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the tests folder, for conftest

from conftest import in_main  # noqa: E402

# --- NX-OS show ip route (the form of tests/test_routes_whole_independent.py, 90.61) --------------

NXOS_HEAD = """\
IP Route Table for VRF "{vrf}"
'*' denotes best ucast next-hop
'**' denotes best mcast next-hop
'[x/y]' denotes [preference/metric]
'%<string>' in via output denotes VRF <string>
"""
NXOS_ROUTES = [
    "0.0.0.0/0, ubest/mbest: 1/0",
    "    *via 192.0.2.1, [1/0], 3w2d, static",
    "198.51.100.0/24, ubest/mbest: 2/0",
    "    *via 192.0.2.2, Eth1/1, [110/41], 2d01h, ospf-1, intra",
    "    *via 192.0.2.3, Eth1/2, [110/41], 2d01h, ospf-1, intra",
]
LOG_NXOS = "2026 Dec  8 10:01:02 N1 %ETHPORT-5-IF_UP: Interface Ethernet1/1 is up in mode access"
ALONE = "203.0.113.0/24, ubest/mbest: 1/0"
ALONE2 = "203.0.113.128/25, ubest/mbest: 1/0"


def nxos(lines: list[str], vrf: str = "default") -> str:
    """Header (5 lines), blank, the routes from line 7."""
    return NXOS_HEAD.format(vrf=vrf) + "\n" + "\n".join(lines) + "\n"


# X78: a network line with nothing under it, then another network line (line 9)
X78 = nxos(NXOS_ROUTES[:2] + [ALONE] + NXOS_ROUTES[2:])
# X79: the same as the last line (line 12)
X79 = nxos(NXOS_ROUTES + [ALONE])
# two such lines: line 9 and line 13
X78_TWO = nxos(NXOS_ROUTES[:2] + [ALONE] + NXOS_ROUTES[2:] + [ALONE2])
# a network line, a blank line and a log line, then its via lines: read (C3 passes over them)
BLANK_AND_LOG = nxos(NXOS_ROUTES[:3] + ["", LOG_NXOS] + NXOS_ROUTES[3:])
# X81 (90.61 X60): a via line with a tail after a network line
X81 = nxos(["198.51.100.0/24, ubest/mbest: 1/0",
            "    *via 192.0.2.1, Eth1/1, [110/41], 1w2d, ospf-1, intra, extra words"])
# 90.61 X37: a via line before any network line (M7 there; C4 does not hold on nxos)
VIA_FIRST = nxos(["    *via 192.0.2.9, [1/0], 3w2d, static"] + NXOS_ROUTES)

# --- reach (docs/reach.md, "Saved answers") -------------------------------------------------------

NAME = "host.example.net"
H6, H4 = "2001:db8::10", "192.0.2.10"  # the order the system gives: IPv6 first
RES = f"reach/resolve_{NAME}.txt"
RES_TEXT = f"{H6}\n{H4}\n"


def safe(text: str) -> str:
    """A sign a file name may not hold is written _, a run of them one _ (docs/reach.md)."""
    return re.sub(r"[^A-Za-z0-9.\-]+", "_", text)


def tcp_file(host: str, port: int = 22) -> str:
    return f"reach/tcping_{safe(host)}_port_{port}.txt"


def ping_file(host: str) -> str:
    return f"reach/ping_{safe(host)}.txt"


def trace_file(host: str) -> str:
    return f"reach/trace_{safe(host)}.txt"


PING_JSON = json.dumps({"sent": 3, "times_ms": [1.2, None, 1.1], "reason": ""})
TRACE_JSON = json.dumps({"hops": [[["192.0.2.1", 1.1]], [[H4, 2.0]]]})
TRACE_JSON6 = json.dumps({"hops": [[["2001:db8::1", 1.1]], [[H6, 2.0]]]})
LINUX_TRACE = f"""\
traceroute to {H4} ({H4}), 30 hops max, 60 byte packets
 1  192.0.2.1  1.000 ms  2.000 ms  3.000 ms
 2  * * *
 3  {H4}  5.000 ms  5.000 ms  5.000 ms
"""

# --- programs for bogo check (1h-4, 1h-7, 1h-8) --------------------------------------------------

LISTEN_TOP = ""


def listener(froms: str) -> str:
    return ("edition 2027\nclass Main:\n"
            f"    on syslog port 45514 from [{froms}] as e:\n"
            "        print(e)\n"
            "    @staticmethod\n    def main(args: list[str]) -> None:\n        pass\n")


PROGRAMS = {
    "trace annotated": in_main("h: IP = 192.0.2.10\nx: list[Hop] = trace(h)\nprint(len(x))\n"),
    "trace list unannotated": in_main("ts = [trace(192.0.2.10), trace(192.0.2.11)]\nprint(len(ts))\n"),
    "trace host": in_main("h: IP = trace(192.0.2.10).host\nprint(h)\n"),
    "syntax v6": in_main("x = 2001:db8::1\n"),
    "syntax v6 in a call": in_main("print(2001:db8::1)\n"),
    "syntax time": in_main("t = 10:30:00\n"),
    "syntax 1:2": in_main("a = 1:2\n"),
    "syntax v6 dotted": in_main("x = ::ffff:192.0.2.1\n"),
    "syntax two colons and a letter": in_main("x = 10:30:0g\n"),
    "listener mixed": listener('ip"2001:db8::5", 192.0.2.1'),
    "listener v6 only": listener('ip"2001:db8::5"'),
    "listener v4 only": listener("192.0.2.1"),
}
