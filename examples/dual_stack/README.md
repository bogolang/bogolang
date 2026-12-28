# dual_stack

Reads the routes of two devices that run IPv4 and IPv6: an `iosxe` router, reached at an IPv6
address, and a `junos` switch, where it reads the routing instance `BOTH46`. On each it looks up
one IPv4 and one IPv6 address. Then it compares a new snapshot of the router with the one saved
before the work, and names the IPv6 routes the router lost.

The two moments need two sets of answers, so there are two replay folders: `saved_before` holds
the answers of the router before the work, `saved` the answers after it, and those of the switch.
The folder `before` already holds the snapshot taken from `saved_before`, so the second command
works alone.

The saved answers are those of a virtual IOS-XE router and a virtual Junos switch in a lab, with
their addresses in the ranges kept for documents. The "after" answer in `saved` was edited by
hand: in `show ipv6 route`, the OSPF external route `2001:DB8:E1::/64` and its two via lines are
taken out, as if its source had gone during the work, and the head line now says 20 entries.

```
bogo run --replay saved_before dual_stack.bogo before
bogo run --replay saved dual_stack.bogo
bogo test dual_stack.bogo
```

The second command prints:

```
== edge-rt1: families (4, 6), 21 IPv4 and 24 IPv6 routes
203.0.113.40 -> S 203.0.113.32/28 via 192.0.2.6
2001:db8:f1::9 -> S 2001:db8:f1::/48 via 2001:db8:0:a::2
== core-sw2, routing instance BOTH46: families (4, 6), 1 IPv4 and 3 IPv6 routes
192.0.2.162 -> Direct 192.0.2.162/32 is directly connected, lo0.62
2001:db8:62::1 -> Direct 2001:db8:62::1/128 is directly connected, lo0.62
== edge-rt1, against the snapshot in before/edge-rt1.json
Routes
  - OE1 2001:DB8:E1::/64 via FE80::2, Ethernet0/2
  - OE1 2001:DB8:E1::/64 via FE80::A8BB:CCFF:FE00:210, Ethernet0/1
IPv6 routes lost: 2001:DB8:E1::/64
```

A route with two next hops is one row per next hop, so the lost route shows twice under
`Routes` and once in the last line. The router's table holds 21 IPv4 rows for the same reason.

To use it on your own network:

- Put the name, address and platform of your devices in the two `Device(...)` lines of `main`,
  and the name of your routing instance in place of `BOTH46`.
- Before the work, run `bogo run dual_stack.bogo before`. After it, run
  `bogo run dual_stack.bogo`.
- Without `--replay` it really connects to each device over SSH, with the login stored by
  `bogo login`. The sessions are read-only.
- A snapshot file holds the configuration of the device. Keep it as carefully as a backup.
