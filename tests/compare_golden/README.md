# What `compare` gave for two snapshots before it took two topologies

Captured at commit 84e2a4b by `capture.py`, before any code of step 6g of 0.4.0 (`DESIGN.md` 91.27).
Never made again: this file is the record of the behaviour that must not move.

`today.json`: for each pair of nine made-up snapshots, both ways, the type, the truth value, the `repr`, the text and
the fields of what `compare` gave, or its error. IPv4 and IPv6, vrfs, a side that did not read IPv6, and two devices
are among them. The addresses are those kept for documents.
