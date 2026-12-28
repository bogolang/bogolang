"""Capture of the golden of step 1j of 0.4.0 (DESIGN.md 91.2, section 4: protocol 0 in a Junos filter).

CAPTURED AT COMMIT 2e904ce, IN A CLEAN WORKTREE, BEFORE ANY CODE OF STEP 1j EXISTED.
NEVER RUN THIS SCRIPT AGAIN once the code of step 1j (or later) is in the tree: today.json is the
record of what Bogolang did before step 1j, right or wrong, and the independent tests
(tests/test_junos_proto_zero_independent.py) compare the new code against it where the contract says
"unchanged" or "as today". The builder may not regenerate it.

today.json holds, for every case of CASES and every question of QUESTIONS, the text of the filter,
the filter name, the question and what the code answered: ["answer", permitted, number, line] or
[exception type name, exception text]. Made-up filters, document ranges only. Nothing is contacted.

Run it from the root of the tree:

    python tests/junos_proto0_golden/capture.py
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from bogolang.acl import acl
from bogolang.device import Config, Device
from bogolang.net import IP

A4, B4, C4 = "192.0.2.10", "198.51.100.20", "203.0.113.5"
A6, B6 = "2001:db8:a::5", "2001:db8:b::10"

# name: (src, dst, port, protocol)
QUESTIONS = {
    "Qt": ("tcp", 80), "Qu": ("udp", 53), "Qi": ("icmp", 0), "Qp": ("ip", 0),
}

S = "set firewall family inet filter F term "
S6 = "set firewall family inet6 filter F term "
TB = "set firewall family inet filter F term b then accept\n"
TB6 = "set firewall family inet6 filter F term b then accept\n"

# case: (family, text)
CASES: dict[str, tuple[int, str]] = {
    # 1j-1, X21: protocol 0, the addresses match (none, or both written and matching)
    "z-noaddr": (4, S + "a from protocol 0\n" + S + "a then discard\n" + TB),
    "z-match": (4, S + "a from source-address 192.0.2.0/24\n" + S + "a from destination-address 198.51.100.0/24\n"
                + S + "a from protocol 0\n" + S + "a then discard\n" + TB),
    "z-match-braces": (4, "firewall {\n    family inet {\n        filter F {\n            term a {\n"
                       "                from {\n                    source-address {\n"
                       "                        192.0.2.0/24;\n                    }\n"
                       "                    protocol 0;\n                }\n"
                       "                then discard;\n            }\n            term b {\n"
                       "                then accept;\n            }\n        }\n    }\n}\n"),
    "z-oldform": (4, "set firewall filter F term a from protocol 0\nset firewall filter F term a then discard\n"
                  "set firewall filter F term b then accept\n"),
    "z-accept-alone": (4, S + "a from protocol 0\n" + S + "a then accept\n"),
    "z-address-kind": (4, S + "a from address 198.51.100.0/24\n" + S + "a from protocol 0\n" + S + "a then discard\n" + TB),
    "z-list-tcp0": (4, S + "a from protocol tcp\n" + S + "a from protocol 0\n" + S + "a then discard\n" + TB),
    "z-list-tcp0-braces": (4, "firewall {\n    family inet {\n        filter F {\n            term a {\n"
                           "                from {\n                    protocol [ tcp 0 ];\n                }\n"
                           "                then discard;\n            }\n            term b {\n"
                           "                then accept;\n            }\n        }\n    }\n}\n"),
    "z-earlier-term": (4, S + "t from protocol tcp\n" + S + "t then accept\n"
                       + S + "a from protocol 0\n" + S + "a then discard\n" + TB),
    "z-prefix-list-match": (4, "set policy-options prefix-list PL 192.0.2.0/24\n"
                            + S + "a from source-prefix-list PL\n" + S + "a from protocol 0\n" + S + "a then discard\n" + TB),
    # 1j-1, X22: protocol 0, the addresses do not match: passed over
    "p-src-nomatch": (4, S + "a from source-address 203.0.113.0/24\n" + S + "a from protocol 0\n" + S + "a then discard\n" + TB),
    "p-dst-nomatch": (4, S + "a from destination-address 203.0.113.0/24\n" + S + "a from protocol 0\n" + S + "a then discard\n" + TB),
    "p-except": (4, S + "a from source-address 192.0.2.0/24\n" + S + "a from source-address 192.0.2.10/32 except\n"
                 + S + "a from protocol 0\n" + S + "a then discard\n" + TB),
    "p-address-nomatch": (4, S + "a from address 203.0.113.0/24\n" + S + "a from protocol 0\n" + S + "a then discard\n" + TB),
    "p-prefix-list-nomatch": (4, "set policy-options prefix-list PL 203.0.113.0/24\n"
                              + S + "a from source-prefix-list PL\n" + S + "a from protocol 0\n" + S + "a then discard\n" + TB),
    # 1j-1: the addresses cannot be read (a missing prefix list)
    "u-missing-list": (4, S + "a from source-prefix-list MISSING\n" + S + "a from protocol 0\n" + S + "a then discard\n" + TB),
    # 1j-3: a leading zero, unchanged
    "l-06": (4, S + "a from protocol 06\n" + S + "a then discard\n" + TB),
    "l-00": (4, S + "a from protocol 00\n" + S + "a then discard\n" + TB),
    # 1j-2, X23: inet6 next-header 0 and payload-protocol 0, unchanged
    "v6-nh0": (6, S6 + "a from next-header 0\n" + S6 + "a then discard\n" + TB6),
    "v6-pp0": (6, S6 + "a from payload-protocol 0\n" + S6 + "a then discard\n" + TB6),
    "v6-nh0-nomatch": (6, S6 + "a from source-address 2001:db8:f::/48\n" + S6 + "a from next-header 0\n"
                       + S6 + "a then discard\n" + TB6),
    "v6-pp0-match": (6, S6 + "a from source-address 2001:db8:a::/48\n" + S6 + "a from payload-protocol 0\n"
                     + S6 + "a then discard\n" + TB6),
    # an inet filter with protocol 0 asked with IPv6 addresses (the family rule, unchanged)
    "x-inet-asked-v6": (6, S + "a from protocol 0\n" + S + "a then discard\n" + TB),
}


def outcome(text: str, fam: int, q: str) -> list[object]:
    proto, port = QUESTIONS[q]
    src, dst = (A4, B4) if fam == 4 else (A6, B6)
    try:
        cfg = Config(Device(name="j1", ip=IP("192.0.2.1"), platform="junos"), text, "")
        v = acl(cfg, "F").permits(IP(src), IP(dst), port=port, protocol=proto)
        return ["answer", v.permitted, v.number, v.line]
    except Exception as e:  # noqa: BLE001 - the record of today, whatever it is
        return [type(e).__name__, str(e)]


def main() -> None:
    here = Path(__file__).parent
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                          cwd=here).stdout.strip()
    rows = {name: {"family": fam, "text": text,
                   "answers": {q: outcome(text, fam, q) for q in QUESTIONS}}
            for name, (fam, text) in CASES.items()}
    data = {"commit": head, "note": "never made again: the record of step 1j's input before its code",
            "src4": [A4, B4], "src6": [A6, B6], "questions": QUESTIONS, "cases": rows}
    (here / "today.json").write_text(json.dumps(data, indent=1, ensure_ascii=True) + "\n", encoding="utf-8",
                                     newline="\n")


if __name__ == "__main__":
    main()
