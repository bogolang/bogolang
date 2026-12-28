# Address planning, route lookup and the access-list test

This page covers three kinds of questions a program can answer from data, with no change to
any device: which subnets are free in a block, which route a device would use for an address,
and whether an access list would let a flow pass.

Examples: [`address_plan`](../examples/address_plan), [`acl_test`](../examples/acl_test).

## Address planning

The address types `IP` and `Net` are on [types-and-units.md](types-and-units.md). These are the
commands and methods for planning:

| Call | Result |
|---|---|
| `next_free(block, prefix, used)` | `Net`: the first subnet of that prefix length in the block that overlaps no used subnet |
| `free_nets(block, used)` | `list[Net]`: the free space of the block as the fewest subnets, in address order |
| `net_of(address, mask)` | `Net`: the network that holds the address, from a subnet mask or a wildcard |
| `summarize(nets)` | `list[Net]`: the shortest list of subnets that covers the same addresses |
| `n.split(prefix)` | `list[Net]`: the subnet cut into pieces of a longer prefix |
| `n.overlaps(other)` | `bool`: do the two subnets share an address |
| `ip in n`, `small in n` | `bool`: is the address, or the smaller subnet, inside `n` |

```bogo
block: Net = 192.0.2.0/24
used: list[Net] = [192.0.2.0/26, 192.0.2.128/27]
print(next_free(block, 26, used))
print(free_nets(block, used))
print(net_of(192.0.2.77, 255.255.255.192), net_of(192.0.2.77, 0.0.0.63))
print(summarize([192.0.2.0/26, 192.0.2.64/26, 192.0.2.128/25, 198.51.100.0/24]))
print(198.51.100.0/24.split(26))
```

```
192.0.2.64/26
[Net("192.0.2.64/26"), Net("192.0.2.160/27"), Net("192.0.2.192/26")]
192.0.2.64/26 192.0.2.64/26
[Net("192.0.2.0/24"), Net("198.51.100.0/24")]
[Net("198.51.100.0/26"), Net("198.51.100.64/26"), Net("198.51.100.128/26"), Net("198.51.100.192/26")]
```

A `Net` also has `.address`, `.prefix`, `.mask`, `.wildcard`, `.broadcast`, `.size` (the
number of addresses) and `.hosts` (the usable addresses, one at a time):

```bogo
n: Net = 198.51.100.0/26
print(n.mask, n.wildcard, n.broadcast, n.size)
print(n.overlaps(198.51.100.32/27), 198.51.100.16/28 in n)
gateway: IP = next(n.hosts)
```

The rules:

- `next_free` raises a `ValueError` when no subnet of that size is left, with how much of the
  block is used: `192.0.2.0/24 has no free /24: 128 of its 256 addresses are used (50%).`
- A used subnet outside the block is ignored. Used subnets that overlap each other are counted
  once.
- IPv4 and IPv6 are planned each on their own: a used list that mixes them, or a `summarize`
  of both, is refused.
- `net_of` reads IPv4 only. It takes `255.255.255.0` or `0.0.0.255` alike; `255.255.255.255`
  and `0.0.0.0` are read as subnet masks. A mask whose bits are not contiguous is refused.
- `split` needs a longer prefix, and gives at most 65536 pieces.

`next_free`, `free_nets` and `summarize` work on whole numbers, so they stay quick on a large
block, such as a free `/30` asked of a `/8`. The example
[`address_plan`](../examples/address_plan) gives a subnet to each new site with `next_free`,
checks the subnets other teams asked for with `overlaps`, and prints the free space with
`free_nets`:

```
10.40.12.0/23: no, it overlaps 10.40.12.0/24
10.40.70.0/24: no, it overlaps 10.40.64.0/18
10.40.128.0/24: free, it can be given
```

## Route lookup

```
routes(source: Device | Snapshot, vrf: str = '') -> RouteTable
vrfs(d: Device) -> list[str]
```

`routes` reads the routing table of a device, or takes the one inside a snapshot (see
[devices.md](devices.md#snapshot-and-compare)). A `RouteTable` answers the longest match.

On `ios` and `iosxe`, `routes(d)` gives one table of both families: it sends `show ip route`,
then `show ipv6 route`, in one session, and the table holds the IPv4 routes in the device's
order, then the IPv6 routes. `routes(d, vrf="NAME")` does the same with `show ip route vrf NAME`
and `show ipv6 route vrf NAME`. On `junos` the table holds both families too: `routes(d)` reads
the tables `inet.0` and `inet6.0` from its one answer, with no new command, and `routes(d,
vrf="NAME")` sends `show route active-path table NAME.inet6.0 | display xml` once `NAME.inet.0`
has proved the routing instance. On `nxos` and `asa` the table holds the IPv4 routes only in this
version, and says so: `families` is `(4,)` and `ipv6_unread` gives the reason. The table of a
snapshot (`routes(s)`) holds what the snapshot holds: both families when it read IPv6, else the
IPv4 routes with the reason (the snapshot's own, or that it was saved by an earlier version).
Nothing IPv6 is sent to an `nxos` or `asa` device, and no warning line is printed for it.

| Call | Result |
|---|---|
| `rt.lookup(ip)` | `Route` or `None`: the longest match |
| `rt.lookup_all(ip)` | `list[Route]`: every route of that longest match, such as equal-cost paths |
| `rt.routes`, `len(rt)`, `for r in rt` | All the routes, of both families |
| `rt.families` | The families read: `(4, 6)`, `(4,)` or `(6,)`; `None` for a table built by hand |
| `rt.ipv6_unread` | Why the IPv6 routes are not there, on a table with `families` `(4,)`; else `""` |
| `rt.ipv4`, `rt.ipv6` | A table of the routes of one family, in order |

```bogo
rt1: Device = Device(name="edge-rt1", ip=192.0.2.1, platform="iosxe")
t: RouteTable = routes(rt1)
print(t.families, len(t.ipv4), len(t.ipv6))
for r in t.ipv6:
    print(r)
print(t.lookup(ip"2001:db8:10::9"))
```

Run with `--replay` on saved outputs, it printed:

```
(4, 6) 3 4
S ::/0 via 2001:db8:0:a::2
C 2001:db8:10::/64 is directly connected, GigabitEthernet0/0/1
L 2001:db8:10::1/128 receives the traffic itself, GigabitEthernet0/0/1
L ff00::/8 receives the traffic itself, Null0
C 2001:db8:10::/64 is directly connected, GigabitEthernet0/0/1
```

- **Every IOS-XE device has at least one IPv6 route**, even with no IPv6 configured:
  `L ff00::/8 receives the traffic itself, Null0`. The device takes in the multicast packets for
  its own use; it does not discard them. A program that lists the discard routes by
  `r.interface == "Null0"` finds this row too. A route of the kind `L` whose line says `receive`
  prints `receives the traffic itself`; an IPv4 `L` route still prints `is directly connected`.
- **Mixed families break planning and sorting.** A program written for 0.3.0 that gives all the
  route subnets of `routes(d)` of an `ios` or `iosxe` device to `summarize`, `next_free` or
  `free_nets` gets a `ValueError` (two families), and one that sorts the next hops gets a
  `TypeError`. `routes(d).ipv4` gives the rows of 0.3.0. `len(routes(d))` is one more on every
  IOS-XE device, and a loop prints one more line.
- **When the IPv6 answer cannot be read whole, the IPv4 table is still given.** The table then
  has `families` `(4,)` and holds no IPv6 route at all, never a part. `ipv6_unread` says why,
  most often naming the command and the line, and one line goes to standard error:
  `warning: edge-rt1: the IPv6 routing table was not read: REASON. The IPv4 table is given; an
  IPv6 lookup on it is an error.` For a VRF it says `the IPv6 routing table of the vrf 'NAME'`.
  That line comes once per call. A log message inside the IPv6 answer, and a saved answer that
  another VRF name wrote, still get their own warning lines, as for the IPv4 read. A time-out or a lost session during the IPv6 read is such a reason too. The IPv4 answer keeps
  its own rule: whole or not at all.
- **An IPv6 lookup on a table not read for IPv6 is a `ValueError`**, not `None`, on every
  platform: `The routing table of edge-rt1 was not read for IPv6: REASON. lookup(2001:db8::9) cannot
  say whether a route exists.` The same for `lookup_all` and for `t.ipv6`. On the table of a
  snapshot (`routes(s)`) that did not read IPv6 an IPv6 lookup is that error too, worded `The
  routing table built from a snapshot of NAME ...`. On a table read
  from an `nxos` or `asa` device the reason is `on platform nxos this version of Bogolang reads the
  IPv4 table only` (with its platform). In 0.3.0 the answer was `None`.
- `t.ipv4` and `t.ipv6` are made once and kept. An IPv6 lookup on `t.ipv4`, or an IPv4 lookup on
  `t.ipv6`, is a `ValueError` that says to use the whole table. `t.ipv4.ipv4` is `t.ipv4`.
- **A table built by hand**, `RouteTable([...])`, has `families` `None` and answers every lookup
  as in 0.3.0, also when its routes come from a read table: `RouteTable([r for r in t if ...])`
  answers an IPv6 lookup with `None`. To keep the check, give
  `families=t.families, ipv6_unread=t.ipv6_unread` (both by keyword). `families=(4,)` needs a
  reason: from `t.ipv4`, whose `ipv6_unread` is empty, write one, for example
  `ipv6_unread="IPv4 routes only"`. `families` takes `None`, `(4,)`, `(6,)` or `(4, 6)`, made of whole
  numbers of type `int`: `(4.0,)` is refused. A table
  saved with `pickle` by 0.3.0 answers as in 0.3.0.
- **The IPv6 table is read whole or not at all.** Bogolang reads `show ipv6 route` with its own
  reader, not with the known layout, which loses lines. A line must be a blank line, the exec
  timestamps before the header, the header `IPv6 Routing Table - NAME - N entries` (NAME
  `default`, or the VRF asked, letters in their case), the legend, a route line
  `CODE PREFIX [x/y]`, or a via line under its route: `via ADDRESS`, `via ADDRESS, INTERFACE`,
  `via INTERFACE, directly connected` or `via INTERFACE, receive`, the comma followed by exactly
  one space. A route line may end with `, tag N`: the tag is read and not kept, so a program
  cannot see the tag of an IPv6 route. Every route needs a via line, and the header's N must
  equal the routes read. Any other line gives "not read". So do: a next hop with a zone (`%`),
  an IPv4-mapped or IPv4-compatible next hop, a multicast next hop, `::`, a link-local next hop
  with no interface, the old form `via ::, INTERFACE`, a space before the comma or none after
  it, and an interface word that holds `%` or is itself an IPv6 address (`via 2001:db8::1,
  ff02::1`). An interface name with a colon, such as `Serial0/0/0:0`, is read. The digits and
  spaces must be plain ASCII, so a line of no-break spaces is not a blank line, and a prefix
  length has no leading zero (`/064` is not read).
- **Classic IOS** prints its IPv6 header without the table name (`IPv6 Routing Table - 9
  entries`), so on such a device every `routes(d)` gives the IPv4 table with the warning.
- **A VRF with IPv4 only** answers `% IPv6 routing table NAME does not exist`. After the IPv4
  table has proved the VRF, that answer is read as a VRF with no IPv6 table: `families` `(4, 6)`,
  no IPv6 row, no warning.
- **A VRF with IPv6 only** answers the IPv4 command with `% IP routing table vrf NAME does not
  exist`, as an unknown VRF does. After exactly that answer (blank lines and log lines apart),
  Bogolang sends `show ipv6 route vrf NAME` to prove the VRF: when the first header of its answer
  names the VRF exactly as written, the VRF exists and its IPv6 routes are read, with no IPv4 row
  and `families` `(4, 6)`. When that table cannot be read whole, the table is empty, `families` is
  `(4,)` and the one warning line above is printed. Any other IPv6 answer proves nothing: the call
  raises the `VrfError` of an unknown VRF, whose last sentence says what the IPv6 answer was
  (`Nor does the answer to 'show ipv6 route vrf NAME' prove an IPv6 table of the vrf 'NAME': it
  said '...'`). So an unknown VRF, or one with no address family, costs two commands and two
  run-record rows. The names `default`, `global` and `all` never get this second command. On
  Junos the same is done after the answer with no table and no error: `show route active-path
  table NAME.inet6.0 | display xml` is sent, and only a table named exactly `NAME.inet6.0` proves
  the instance (never for `master`, `default` or `global`). An answer that is an error (a missing
  instance) sends nothing more. NX-OS is as before. Seen on one virtual IOS-XE router and one
  virtual Junos switch, one release each.
- **On Junos the IPv6 routes come from the same XML.** The rows of `inet.0` come first, in the
  order of the answer, then those of `inet6.0`. The IPv4 table keeps its rule: a route of `inet.0`
  that cannot be read fails the call. The IPv6 part is read whole or not at all, and when it is not
  read the IPv4 table is given with `families` `(4,)` and the one warning line above. The reasons:
  `the table inet6.0 of the answer to 'C' holds a route Bogolang cannot read, destination 'D'`
  (also for a destination that is not IPv6), `the answer to 'C' holds no table inet6.0`, and for a
  routing instance `the answer to 'C' is not a route table 'NAME.inet6.0' Bogolang reads: WHY`,
  where WHY is `it holds the table 'X'` (or `the tables 'X', 'Y'`), `it says 'TEXT'` (`it said
  nothing` when the error has no text), or the words of an answer that is not the XML asked. Under
  `--replay` each of these ends with `; under --replay this answer is the saved file PATH`. A
  routing instance with no IPv6 table answers with no table and no error: that is read as no IPv6
  route, `families` `(4, 6)` and no warning line (seen on one virtual Junos switch). A routing instance that its
  IPv4 table does not prove stays the `VrfError` of 0.3.0, and nothing IPv6 is sent for it, but
  for the proof of an instance with IPv6 only told above.
  `routes(d, vrf="NAME")` sends one more command, so a folder saved by 0.3.0 gives the IPv4 table
  with the warning (no saved answer for the IPv6 command); `routes(d)` sends none, so such a folder
  gives both families.
- **A Junos device lists a few IPv6 routes of its own**, even with no IPv6 configured: a
  link-local `/128` of its management port (`Local fe80::.../128 is directly connected, fxp0.0`),
  and `INET6 ff02::2/128 has no next hop` (Junos says `MultiRecv` and gives no next hop). So a
  lookup of a link-local address can find a `/128` row. `len(routes(d))` on a Junos device is at
  least two more than in 0.3.0; `routes(d).ipv4` gives the rows of 0.3.0.
- `Output.table()` on `show ipv6 route`, called by a program, is unchanged: it gives the known
  layout's values, which can be wrong (`GigabitEthernet0/0.100` read as `GigabitEthernet0/0`).
  Use `routes(d)`.

A `Route` has `.net` (`Net`), `.protocol` (`str`), `.next_hop` (`IP` or `None`), `.interface`
(`str`), `.distance` and `.metric` (`int`).

```bogo
before: Snapshot = load_snapshot("before/edge-rt1.json")
rt: RouteTable = routes(before)
for r in rt:
    print(r)
best: Route | None = rt.lookup(192.0.2.200)
print(best)
```

On the snapshot `before/edge-rt1.json` of [`snapshot_compare`](../examples/snapshot_compare):

```
S 0.0.0.0/0 via 203.0.113.1
C 192.0.2.0/26 is directly connected, GigabitEthernet0/0/1
L 192.0.2.1/32 is directly connected, GigabitEthernet0/0/1
O 198.51.100.0/24 via 192.0.2.2, GigabitEthernet0/0/1
C 203.0.113.0/30 is directly connected, GigabitEthernet0/0/0
L 203.0.113.2/32 is directly connected, GigabitEthernet0/0/0
S 0.0.0.0/0 via 203.0.113.1
```

The last line is the lookup of `192.0.2.200`: no subnet holds it, so the default route
answers.

- **`.protocol` is the code the device shows, with its kind:** `O`, `O IA`, `O E2`, `D EX`.
  So `r.protocol == "O"` does not match an external OSPF route. On Junos it is the word Junos
  writes: `Static`, `Direct`, `Local`, `OSPF`, `BGP`.
- When the device shows no distance, it is 1 for a static route and 0 for the others.
- `routes(d, vrf="NAME")` reads the table of that VRF. An ASA has no VRF in `show route`, and
  `vrf` is refused there. On Junos the VRF `NAME` is the table `NAME.inet.0` of the routing
  instance `NAME`; with no `vrf`, `inet.0`. Junos gives only the active route to each network.
- **On Junos the answer must hold the table `NAME.inet.0`, its name exactly, letters in their
  case.** Junos itself matches a table name in any letter case, so `vrf="blue"` on an instance
  `BLUE` would read the table of `BLUE`; Bogolang refuses it with `VrfError`, and the sentence
  names the instance to write. Three answers are errors, each a `VrfError`: tables of other names
  only; no table and no error (an instance with no IPv4 table, or one that holds no route now);
  an error of the device (`No routing tables matching specification`: no such instance). After
  the last two, when the name is `master`, `default` or `global`, the sentence adds that the
  global table is read with `routes(d)`, with no `vrf`. Up to 0.2.0 the first two gave an empty
  table and the third a `RuntimeError`. An answer that is not the XML asked stays the
  `RuntimeError` of 0.2.0.
- **A VRF table must be proved.** On `ios`, `iosxe`, `nxos` and `junos` the answer must prove it.
  On `ios`, `iosxe` and `nxos` the answer must hold the line
  `Routing Table: NAME` (IOS, IOS-XE) or `IP Route Table for VRF "NAME"` (NX-OS), and every such
  line must name exactly that VRF. Otherwise `routes` raises `VrfError`, never an empty table: a
  typo in a VRF name stops the program instead of reading as "no route". The sentence quotes the
  first line the device said or, when the device refused the command, its words. A proved table
  with no route is an empty table. `VrfError` is a `ValueError`, and also a `RuntimeError` (so a
  Junos program of 0.2.0 that caught `RuntimeError` still catches it), with `.device` and `.vrf`,
  so a loop over many devices can skip the ones without that VRF with one `except VrfError`. A
  program that catches both writes `except VrfError` first. Up to 0.2.0 an unknown VRF on IOS and IOS-XE gave an empty
  table: this is a safety exception of rule 12.2 of the
  [language reference](language-reference.md). A program that took an empty table for a missing
  VRF now catches `VrfError`, or checks `name in vrfs(d)` first. A saved answer of 0.2.0 that now
  fails is saved again with `--save-replay`.
- A VRF name is compared in its case: `blue` is not `BLUE`. When the name is `default` or
  `global` on IOS or IOS-XE and the device has no such VRF, the error adds that the global table
  is read with `routes(d)`, with no `vrf`; for `all`, that `vrfs(d)` lists the VRFs. The IPv6
  part is sent only once the IPv4 part has proved the VRF; a `VrfError` sends nothing of IPv6.
- **On NX-OS `vrf="all"` is refused** with `VrfError` before anything is sent: its answer mixes
  the routes of every VRF in one table, and a `Route` does not say its VRF, so a lookup could
  answer with a route of another VRF. Read one VRF at a time:
  `for name in vrfs(d): t = routes(d, vrf=name)`, and the global table with `routes(d)`. Up to
  0.2.0 the call gave the mixed table; a saved answer for `all` is no longer read.
- `vrfs(d)` lists the VRFs of a device **that have an IPv4 or an IPv6 table**, in the order of the
  device's answer, as the device wrote them: on `ios` and `iosxe` the rows of `show vrf` whose
  protocols hold `ipv4` or `ipv6` (a row with an empty protocols column, a VRF with no address
  family, is not listed), on `nxos` every row of `show vrf` but `default`. The global table is
  never listed, nor a name that starts with `__` (the device's own). A device that refuses `show vrf`, an answer with no header line, or on NX-OS an
  answer with no row `default` (NX-OS always lists it, so the answer was cut short), is a
  `ValueError`, never an empty list; on IOS and IOS-XE an empty answer, or the header alone, is
  `[]`, also with the exec timestamp lines (`Load for ...`, `Time source is ...`) before it. A name the device allows but Bogolang's name rule refuses (letters, digits, `_`, `-`, `.`,
  `:`) is still listed. On `junos` `vrfs` lists the routing instances that have a table
  `NAME.inet.0` or `NAME.inet6.0` (`show route instance`), in the order of the answer; never
  `master`, never a name
  that starts with `__`. An answer that is refused, is not the XML asked, or holds no instance
  `master` (Junos always lists it, so the answer was cut short) is a `ValueError`.
- In the run record, `ok` means the device did not refuse the command, not that the answer is
  the table asked: a read that ends in `VrfError` keeps its row, as the device answered it. The
  IPv6 command has its own row; when the device refuses it, that row has `ok` false.
- **Saved answers.** A VRF table is saved under the name of its command, in small letters with
  each run of other signs written `_`. So two VRF names that differ only by case or by such
  signs (`A` and `a`, `red-1` and `red_1`) share one file. Under `--save-replay` the second read
  replaces the first and Bogolang prints a warning; under `--replay` the name that the saved text
  does not name gets `VrfError`, and its sentence names the saved file. On Junos the saved text
  may prove both names (a name in other letters saves the real table), one, or neither, so the
  warning there says the other name "may" be refused. A very long VRF name
  makes a long file path, which Windows may refuse beyond 260 characters. The IPv6 answer has its
  own file, `show_ipv6_route.txt` or `show_ipv6_route_vrf_NAME.txt`, with the same warning. A
  folder saved by 0.3.0 has none: under `--replay` the command is not sent, it gets no row in the
  run record, and the IPv4 table is given with the warning line. `bogo test` then passes where a
  live run on 0.4.0 can meet the IPv6 rows: save the answers again with `--save-replay`.
- A snapshot holds the global table, and the table of each VRF it was given:
  `snapshot(d, vrfs=vrfs(d))` reads every VRF that `vrfs(d)` lists, a VRF with IPv6 only too: its
  IPv6 command is sent right after its IPv4 one, as its proof, and its table holds IPv6 rows only
  ([devices.md](devices.md#snapshot-and-compare)). A `--replay` folder saved before 0.4.0 of a
  device with such a VRF has no answer for it: `snapshot(d, vrfs=vrfs(d))`, and a loop of
  `routes(d, vrf=name)` over `vrfs(d)`, now stop with `Replay mode has no saved output for ...`
  (a `RuntimeError`), or with a `VrfError` when the IPv4 answer of that VRF was saved. Save the
  answers of that device again with `--save-replay`, or name the VRFs to read instead of
  `vrfs(d)`.
  `routes(s)` gives the global table only; `routes(s, vrf="NAME")` gives the table of a VRF the
  snapshot read, with no device contacted (an empty table is an answer). On a VRF it did not read,
  `routes(s, vrf=...)` still gives the rows of `s.routes` that carry that name, as before (so
  `routes(s, vrf="default")` on an NX-OS snapshot gives its global table); with none, it is a
  `VrfError` that says which VRFs the snapshot read and how to read one more.
- **A routing table is given whole or not at all.** `routes(d)` and `snapshot(d)` read every line
  of the answer. On `ios` and `iosxe` a line must be a blank line, the legend, the exec timestamps
  before `Gateway of last resort`, a `Routing Table:` line, the `Gateway of last resort` line, or a
  line the known layout reads to its end; a network alone on its line must be followed by its
  `[x/y] via` line, a via line must stand under a network, and a route with no mask must stand
  under its `is subnetted` line (an `is variably subnetted` line gives it no mask). A route shown
  as `S  198.51.100.158 [0/0], TLS-VIF0` (no mask, no `via`, no time), under an `is subnetted`
  line, is read as a route on that interface. An answer with no `Gateway of last resort` line is refused too,
  unless it is the answer of a switch with no IP routing (`Default gateway is ...`), which gives an
  empty table. On `nxos` too, a network line (`198.51.100.0/24, ubest/mbest: 1/0`) must be followed,
  blank lines and log messages apart, by a via line that makes a route; up to 0.3.0 such a route
  was lost in silence. On `asa` the same holds for a route whose network and mask stand alone on
  their line (`S        198.51.100.0 255.255.255.0`): the next line must be its `[x/y] via` line.
  When the line after a network line is one the known layout cannot read, the error names that
  line. On every platform a route whose network cannot be read as a subnet is refused
  (the NX-OS line `Route not found` stays an empty table), and on Junos a route the answer does
  not give whole. A refused table is a `ValueError` that says why, most often naming the first
  line it cannot read and counting the others; `snapshot(d)` then raises that error and gives no snapshot. Up to 0.2.0 such
  a line was passed over in silence and the table lacked that route. Refused until seen on a device:
  a route with a flag after spaces (`%`, `+`, `&`), the line `is directly connected, IF` under a
  route, an IPv6 next hop, a route with no mask and a next-hop VRF in brackets, `--More--`. A
  program that must read such a table reads the `.text` of `s.show("show ip route")` on a session
  from `ssh(d)` itself.
- **A reader of tables that does not work as Bogolang expects.** When it does not see every line
  of the answer, which a textfsm or ntc-templates installed by the project can cause, or when the
  layouts folder names more than one layout for the command, `routes(d)` and `snapshot(d)` raise
  `RuntimeError` and give no table. The message says what to do.
- **A log message inside the answer** (`%LINK-3-UPDOWN: ...`) is left out of the table, with one
  warning line on standard error that gives its line number. On NX-OS and ASA such a line was an
  error up to 0.2.0.
- A snapshot file saved earlier is read as before: `load_snapshot` and `routes(s)` do not check
  that its table was read whole, and `routes(s)` still leaves out a row that makes no route.
- A route that drops the traffic says so when printed: `S 10.70.0.0/16 discards the traffic,
  Null0` on IOS, `Static 203.0.113.0/24 discards the traffic` on Junos, and for a Junos route to
  reject, `rejects the traffic: the sender is told it cannot be reached`.
- The lookup says what the routing table says. It does not follow a recursive next hop, and
  it knows nothing of policy routing.
- `routes(d)` works on `ios`, `iosxe`, `asa`, `nxos` and `junos`. Under `--replay` it reads the
  saved output of the routing command.

## The access-list test

```
acl(cfg: Config, name: str) -> Acl
Acl.permits(src: IP, dst: IP, port: int = 0, protocol: str = 'ip', src_port: int = 0) -> Verdict
```

`acl` takes an access list out of a configuration, by name or number. `.permits` says whether
a flow would pass, and which line decides. It reads the configuration only: it contacts no
device and sends no packet.

```bogo
cfg: Config = load_config("edge-rt1.cfg", platform="iosxe")
rules: Acl = acl(cfg, "OUTSIDE-IN")
try:
    v: Verdict = rules.permits(203.0.113.50, 198.51.100.10, port=443, protocol="tcp")
    print(v)
except AclError as e:
    print(f"cannot say: {e}")
```

```
permitted by line 1: permit tcp any host 198.51.100.10 eq 443
```

| On a `Verdict` | Meaning |
|---|---|
| `.permitted`, `bool(v)` | True when the flow passes |
| `.line` | The line that decides, without its sequence number. `implicit deny` when no line matches |
| `.number` | Its place among the entries of the list, from 1. 0 for the implicit deny |

| Input of `permits` | Meaning |
|---|---|
| `src`, `dst` | IPv4 addresses for an IPv4 list, IPv6 addresses for an IPv6 list |
| `protocol` | `"ip"`, `"tcp"`, `"udp"` or `"icmp"` |
| `port` | The destination port. 0 means "not said" |
| `src_port` | The source port. 0 means "not said" |

A port needs `protocol="tcp"` or `"udp"`.

What the IOS test reads: standard and extended lists, with a name or a number, written as an
`ip access-list` block or as `access-list N` lines; `host`, `any` and wildcard masks; `eq`,
`neq`, `gt`, `lt` and `range` with numbers or the port names IOS writes (`www`, `domain` ...);
the protocols `ip`, `tcp`, `udp` and `icmp`, also written as their numbers (6, 17, 1); `log`
and `log-input`, which change nothing. Another protocol may be written as its number from 2
to 255, in plain digits with no leading zero. Remarks are skipped. When every entry has a
sequence number, the entries are taken in the order of their numbers, as the device does. A line
for a protocol other than the one asked, such as `gre` or `ospf`, is passed over.

It also reads the object groups an extended line names, wherever they stand in the
configuration. A network group may stand as the source or the destination; its members are
`host A`, a network with its net mask (`192.0.2.0 255.255.255.0`, a mask and not a wildcard)
or its length (`192.0.2.0 /24`, `192.0.2.0/24`), `range A1 A2`, `any`, and `group-object` for
a group inside a group. A service group may stand in the place of the protocol; its members
are `tcp`, `udp` and `tcp-udp` with an optional `source` port test and an optional port test
(`eq`, `neq`, `lt`, `gt`, `range`), `ip`, `icmp` with or without a kind, another protocol by
name or number, and `group-object`. A line with a network group matches when the address is in
one member. A line with a service group decides when one member certainly matches the flow.
`.line` shows the line as written, with the group names.

```bogo
text: str = ("hostname r1\n"
             "object-group network SIP-GW\n"
             " host 203.0.113.21\n"
             "object-group service SIP\n"
             " tcp-udp eq 5060\n"
             " tcp eq 5061\n"
             "ip access-list extended VOICE-IN\n"
             " permit object-group SIP object-group SIP-GW host 192.0.2.61\n")
cfg: Config = Config(Device(name="r1", ip=192.0.2.1, platform="iosxe"), text, "")
rules: Acl = acl(cfg, "VOICE-IN")
print(rules.permits(203.0.113.21, 192.0.2.61, port=5061, protocol="tcp"))
print(rules.permits(203.0.113.21, 192.0.2.61, port=5061, protocol="udp"))
try:
    print(rules.permits(203.0.113.21, 192.0.2.61))
except AclError as e:
    print(f"cannot say: {e}")
```

```
permitted by line 1: permit object-group SIP object-group SIP-GW host 192.0.2.61
denied: implicit deny
cannot say: Line 'permit object-group SIP object-group SIP-GW host 192.0.2.61' of VOICE-IN decides by protocol, through the object group 'SIP' (its member 'tcp-udp eq 5060'). Say which protocol you mean, for example protocol="tcp", port=443.
```

**IPv6 lists.** On IOS and IOS-XE, `acl` also reads an `ipv6 access-list NAME` block. Its
`kind` is `"ipv6"`, and it is asked with IPv6 addresses. A line is read in the same order as an
IPv4 line: the action, the protocol (`ipv6`, `tcp`, `udp`, `icmp`, `sctp`, `esp`, `pcp`, or a
number; 6, 17 and 58 are `tcp`, `udp` and `icmp`), the source, the destination, each with its
port test for TCP and UDP. An address is `any`, `host X` or `X/len`; upper and lower case, the
short and the full form are the same. `icmp` in an IPv6 list, and `protocol="icmp"` in the
question, mean ICMP for IPv6. `log` and `log-input` change nothing. Remarks are skipped.

The entries are judged in the order they are written, and only when that is the order of their
sequence numbers. An entry with no number gets the number above it plus 10 (the first: 10), as
the device numbers it. A list whose numbers do not go up in text order is refused when it is
asked: a file of planned lines must be written in the order of its sequence numbers. The test
never puts entries in order by itself. `.lines` keeps a `sequence N` written at the head of an
entry; `.line` of a verdict does not.

At the end of an IPv6 list the device may permit ICMP neighbour discovery (`nd-na`, `nd-ns`)
before the implicit deny. So a TCP or UDP flow that reaches the end is denied, and an ICMP flow,
or a flow with no protocol, that reaches it is refused.

```bogo
six: str = ("hostname r1\n"
            "ipv6 access-list LINK-V6\n"
            " permit ipv6 any FF02::/124\n")
cfg: Config = Config(Device(name="r1", ip=192.0.2.1, platform="iosxe"), six, "")
rules: Acl = acl(cfg, "LINK-V6")
print(rules.permits(ip"2001:db8:f::1", ip"ff02::5"))
print(rules.permits(ip"2001:db8:f::1", ip"ff02::10", port=80, protocol="tcp"))
try:
    print(rules.permits(ip"2001:db8:f::1", ip"ff02::10", protocol="icmp"))
except AclError as e:
    print(f"cannot say: {e}")
```

```
permitted by line 1: permit ipv6 any FF02::/124
denied: implicit deny
cannot say: The flow reaches the end of LINK-V6, where the device may permit ICMP neighbour discovery (nd-na, nd-ns) before the implicit deny. The test cannot say which kind of ICMP you mean.
```

An IPv6 list asked with an IPv4 address raises `AclError`
(`'LINK-V6' is an IPv6 access list. Ask it with IPv6 addresses.`). An IPv4 list asked with an
IPv6 address is a `ValueError`, as before. An address with a zone index (`%eth0`) in the
question is a `ValueError`. Until 0.3.0, `acl` refused an IPv6 list with an `AclError`; it now
returns it, so a program that caught that error around `acl` alone now meets its refusals at
`.permits`. An `Acl` built by hand with the kind `"ipv6"` is an IPv6 list: one that holds IPv4
lines and is asked with IPv4 addresses, which 0.2.0 read as an extended list, now raises that
`AclError`. An IPv6 list that shares its name with an IPv4 list cannot be asked: the IPv4 list
is returned. The sentence "Lists found" names IPv4 lists only.

### It never guesses

A wrong "permitted" is worse than no answer. So when the test cannot be sure, it raises
`AclError` and names the line. It stops:

- at a line with a word it does not understand, when that line is reached and its addresses
  match the question: `established`, a time range, `fragments`, `dscp`, a port name it does
  not know. A line whose addresses cannot match is passed over, whatever else it says. A line
  that starts with `evaluate` or `dynamic` stops the test whenever it is reached;
- at a line that names an object group that is missing, empty, written twice, of the wrong kind,
  in a loop, nested more than 100 levels deep, or that holds a form the test does not know, when
  that line is read, even when another member would decide. Forms it does not know include `host`
  with a name, a wildcard in place of a net mask, an address with bits outside its mask, a lone
  address with no mask and no word `host`, an IPv6 member, a port with no operator (`tcp 80`), the
  protocol number `0` and a number with a leading zero (`06`). Group names are compared letter for
  letter. A group that no line being read names never stops the test;
- at a line with a service group when no member certainly matches and one cannot say: the
  protocol, a port or the kind of ICMP was not given;
- when the answer depends on what the question left out: a line for one protocol whose
  addresses match a question with `protocol="ip"`; a line that decides by port when the port
  was not given;
- at a line whose protocol is a number other than plain digits from 1 to 255 (`0`, `00`, `06`,
  `256`), when that line is reached and its addresses match the question or cannot be read. A
  list built by hand with `Acl(...)` and no platform is read the same way. The maker's IOS page
  accepts `0` but does not say whether it means every protocol or the protocol numbered 0. A
  line whose addresses do not match is passed over;
- at an ICMP line that names a kind, such as `echo-reply`: the question cannot say which kind
  of ICMP is meant;
- on a list written both as a block and as `access-list N` lines: the order of its entries is
  not certain;
- in an IPv6 list: at `object-group` in the place of the protocol or of an address, and at `auth`
  in the place of an address, whatever the addresses; at an extension header as the protocol
  (`hbh`, `ahp`, and the numbers of the extension headers), and at `auth`, `fragments`, `routing`,
  `routing-type`, `mobility`, `mobility-type`, `dest-option-type`, `flow-label`, `dscp`, `reflect`,
  `time-range`, `undetermined-transport`, `established`, the TCP flags, `sequence` at the end of a
  line, or a word after `log`, when the line's addresses match; at a prefix with bits set after its length,
  an address that is not `any`, `host X` or `X/len`, or a port range written backwards (`range 23 21`); at the end of the list for an ICMP flow
  or a flow with no protocol; on a list with no entry, or whose sequence numbers do not go up.

A name that is not in the configuration is a `ValueError` that lists the lists found:

```
ValueError: There is no access list 'NOPE' in the configuration of edge-rt1. Lists found: OUTSIDE-IN.
```

**The addresses of a line are judged first.** On an IOS extended line, when the source or the
destination of the flow cannot match the line, the line is passed over, whatever word ends it.
A line whose addresses match and that ends with a word the test does not know still stops it.

```bogo
text: str = ("hostname r1\n"
             "ip access-list extended WEB-IN\n"
             " 10 permit tcp any host 192.0.2.10 eq 443\n"
             " 20 permit tcp any host 192.0.2.10 established\n"
             " 30 permit udp any host 192.0.2.20 eq 53\n")
cfg: Config = Config(Device(name="r1", ip=192.0.2.1, platform="iosxe"), text, "")
rules: Acl = acl(cfg, "WEB-IN")
print(rules.permits(203.0.113.5, 192.0.2.30, port=22, protocol="tcp"))
try:
    print(rules.permits(203.0.113.5, 192.0.2.10, port=22, protocol="tcp"))
except AclError as e:
    print(f"cannot say: {e}")
```

```
denied: implicit deny
cannot say: The access-list test does not understand 'established' in this line: permit tcp any host 192.0.2.10 established
```

The first flow goes to `192.0.2.30`, which line 20 can never match, so the test goes past it.
The second goes to `192.0.2.10`, where line 20 could decide, so it refuses.

From [`acl_test`](../examples/acl_test), with `bogo run acl_test.bogo`:

```
flow                      from          to             service    answer      why
------------------------  ------------  -------------  ---------  ----------  --------------------------------------------------------------------------------------------------------------------------------------------
web                       203.0.113.50  198.51.100.10  tcp/443    permitted   line 1: permit tcp any host 198.51.100.10 eq 443
dns                       203.0.113.50  198.51.100.20  udp/53     permitted   line 3: permit udp any host 198.51.100.20 eq domain
sip from a blocked range  192.0.2.10    198.51.100.30  tcp/5060   denied      line 4: deny ip 192.0.2.0 0.0.0.255 any log
sip                       203.0.113.60  198.51.100.30  tcp/5061   permitted   line 5: permit tcp any host 198.51.100.30 range 5060 5061
voice media               203.0.113.60  198.51.100.30  udp/16000  permitted   line 6: permit udp any host 198.51.100.30 range 10000 20000
ntp                       203.0.113.60  198.51.100.99  udp/123    denied      implicit deny
ssh to the web server     203.0.113.60  198.51.100.10  tcp/22     CANNOT SAY  The access-list test does not understand 'established' in this line: permit tcp any any established
ping the web server       203.0.113.60  198.51.100.10  icmp       CANNOT SAY  Line 'permit icmp any any echo-reply' of OUTSIDE-IN decides only ICMP of kind 'echo-reply'. The test cannot say which kind of ICMP you mean.
```

### What the test does not know

It reads the list, not the device. `.permits` does not know where a list is applied or what
else filters the traffic; `.applied` and `.other_uses` read where the configuration applies it
([Where a list is applied](#where-a-list-is-applied)). IPv6 lists are read on IOS, IOS-XE and NX-OS, from the
maker's published syntax. Object groups are read on IOS, IOS-XE, ASA and NX-OS ([ASA lists](#asa-lists),
[NX-OS lists](#nx-os-lists)). `acl` works on `ios`, `iosxe`, `asa`, `nxos` and `junos`.

## The firewall filter test on Junos

On a Junos configuration, `acl(cfg, "NAME")` reads the firewall filter
`firewall family inet filter NAME`, the older form `firewall filter NAME`, or
`firewall family inet6 filter NAME`. The same `.permits` answers.

```bogo
j: Config = load_config("edge-sw2.conf", platform="junos")
mgmt: Acl = acl(j, "MGMT-IN")
v: Verdict = mgmt.permits(192.0.2.10, 192.0.2.21, port=22, protocol="tcp")
print(v)
```

With a term `ssh` that accepts TCP port `ssh` from `192.0.2.0/24`, this prints
`permitted by line 1: ssh`.

- `.line` is the name of the term that decides, `.number` its place. When no term matches, the
  line is `implicit discard`.
- Terms are read in order. All the kinds of conditions of a term must match; several values of
  one kind are alternatives.
- Understood: `source-address`, `destination-address` and `address`, with `except`, by the
  longest prefix; `source-prefix-list` and `destination-prefix-list` when the list is in the same
  configuration; `protocol`; `source-port`, `destination-port` and `port`, as numbers, ranges
  and the port names of Junos; the actions `accept`, `discard`, `reject` and `next term`.
  `count`, `log` and `syslog` change nothing. A term that matches and has no final action
  accepts, as Junos does.
- **Refused when reached:** `tcp-established`, `tcp-flags`, `icmp-type`, `dscp`, fragments,
  `ttl`, the `-except` forms of protocol and port, a filter called from a filter, a `policer` or
  any other action it does not know, a term with two final actions, and a prefix list that is
  missing, empty or written with `apply-path`.
- A term is passed over when the addresses asked cannot match its addresses, or when it names
  protocols and the protocol asked is not one of them, whatever else it says (but for
  `protocol 0` and `protocol hop-by-hop`, below). A term `ping`
  with `protocol icmp` and `icmp-type echo-request` does not stop a TCP question. It stops an
  ICMP question whose addresses match:
  ```
  AclError: The filter test does not understand the condition 'icmp-type echo-request' in term ping of filter MGMT-IN.
  ```
  The addresses of a term must always be readable: a missing prefix list stops the test even
  on a term for another protocol.
- In family inet, a term with `protocol 0`, or `protocol hop-by-hop` (the name of number 0),
  stops the test with `AclError` when its addresses match the question, whatever protocol is
  asked: what the device makes of the protocol number 0 is not known. A term whose addresses do
  not match is passed over. Other ways of writing a number, such as `00` or `06`, are read as
  before, as another protocol. A term `odd` with `source-address 198.51.100.0/24` and
  `protocol 0`, asked a UDP question from 198.51.100.7 to 192.0.2.1 on port 53:
  ```
  AclError: Term 'odd' of filter 'MGMT-IN' names the protocol number 0. The filter test does not know what the device makes of it.
  ```
- A port condition with a question that is ICMP, or has no protocol, is refused: Junos reads
  the port from the place where TCP and UDP carry it, whatever the protocol. For `port X`,
  which means either side, when one port was given and it is not X, the test asks for the
  other one.
- A term whose conditions are all switched off matches everything, as on the device.
- Family inet and family inet6. What a filter inherits from groups in a saved file is not
  counted, and `cfg.warnings` says so (see [config-audit-templates.md](config-audit-templates.md#junos-configurations)).

### IPv6 filters

A filter of `firewall family inet6` is read with the same rules and asked with IPv6 addresses.
Its `kind` is `"filter6"`; a filter of family inet keeps `"filter"`.

- Addresses: `source-address`, `destination-address`, `address` and the three prefix lists, with
  `except`, by the longest prefix, on 128 bits. Upper case and the full form are the same
  address. A prefix with no length is `/128`, as the device stores it.
- Protocols: `next-header` and `payload-protocol`. A question means a packet with no extension
  header, so its first next header (`next-header`) and its last (`payload-protocol`) are both the
  protocol asked. `tcp` or 6 is TCP, `udp` or 17 is UDP. In an inet6 filter, `icmp6` or 58 is
  ICMP for IPv6. The device also accepts the name `icmp`; which protocol it then matches was not
  seen. The test passes such a term over for a TCP or UDP question and refuses an ICMP question
  there. The number 1 is another protocol. `protocol` is not a word of family inet6: refused.
- Ports: as for family inet, but a port number is written in ASCII digits only.
- **Refused when reached:** an extension header as `next-header` or `payload-protocol`
  (`hop-by-hop`, `routing`, `fragment`, `dstopts`, `ah`, 0, 43, 44, 51, 60, 135); a prefix with
  bits set after its length (the device keeps it as typed, but how it then matches is not known);
  a prefix list that holds an IPv4 prefix; and every other condition: `hop-limit`,
  `traffic-class`, `icmp-type`, `icmp-code`, `tcp-established`, `tcp-flags`, the `-except` forms
  and the rest.
- The end: a TCP or UDP flow that reaches the end of the filter is denied (`implicit discard`).
  An ICMP flow, or a flow with no protocol, is refused: the test is not certain that the device
  discards ICMP neighbour discovery there too.

```bogo
v6: str = ("set firewall family inet6 filter EDGE6 term ssh from source-address 2001:db8:a::/48\n"
           "set firewall family inet6 filter EDGE6 term ssh from next-header tcp\n"
           "set firewall family inet6 filter EDGE6 term ssh from destination-port ssh\n"
           "set firewall family inet6 filter EDGE6 term ssh then accept\n")
j6: Config = Config(Device(name="edge-sw2", ip=192.0.2.2, platform="junos"), v6, "")
edge: Acl = acl(j6, "EDGE6")
print(edge)
print(edge.permits(ip"2001:db8:a::5", ip"2001:db8:b::10", port=22, protocol="tcp"))
print(edge.permits(ip"2001:db8:c::5", ip"2001:db8:b::10", port=22, protocol="tcp"))
try:
    print(edge.permits(ip"2001:db8:a::5", ip"2001:db8:b::10", protocol="icmp"))
except AclError as e:
    print(f"cannot say: {e}")
```

```
Acl(EDGE6, filter6, 1 terms)
permitted by line 1: ssh
denied: implicit discard
cannot say: The flow reaches the end of filter EDGE6, where the device discards the traffic. The test is not certain that the device discards ICMP neighbour discovery there too. The test cannot say which kind of ICMP you mean.
```

Until 0.3.0, `acl` refused an inet6 filter with an `AclError`; it now returns it. Asked with an
IPv4 address it raises `AclError` (`'EDGE6' is an IPv6 filter. Ask it with IPv6 addresses.`). An
inet filter asked with an IPv6 address is a `ValueError`, as before. Three rarer files change
too: an inet filter switched off as a whole beside an inet6 filter of the same name now gives
the inet6 filter; an inet6 filter whose terms are all switched off one by one is found, with no
term; and an inet6 filter with a statement the test does not understand at the level of the
filter gives an `AclError` with new words.

- A name used by an inet filter and an inet6 filter gives the inet filter; a virtual Junos
  switch, Junos 26.2R1.7, refused such a configuration at commit check.
- The sentence 'Filters found' names inet filters only.
- A file saved from `show configuration firewall` in braces starts below `firewall`: the test
  finds no filter in it and says there is no firewall filter. Save it with `| display set`,
  whose lines are whole, or save the whole configuration.

## ASA lists

On a configuration read as platform `asa`, `acl(cfg, "NAME")` reads the lines
`access-list NAME extended ...` or `access-list NAME standard ...`, with the `object network`,
`object service` and `object-group` blocks they name. Load a saved file with
`load_config(path, platform="asa")`. The test knows an ASA configuration by the platform word
alone, never by its text. A named list in the ASA form read as `ios` or `iosxe`, or a list in the
IOS form read as `asa`, is refused with a `ValueError` that says how to read it. A numbered list in
the ASA form read as `ios` or `iosxe` is read as an IOS numbered list, as before: each entry keeps
its kind word (`extended`, `standard`) and is refused when the test reaches it.

It reads the forms that the maker prints for ASA 9.20 and 9.23 and that were seen in copies of
9.12. Where another release writes a form differently, the test refuses it.

**A mask is a network mask.** On an ASA, `192.0.2.0 255.255.255.0` is the network
192.0.2.0/24. It is never a wildcard as on IOS. A mask that is not a network mask (such as
`0.0.0.255`), or an address with bits outside its mask, stops the test.

- The kind is `"asa-extended"` or `"asa-standard"`. `.lines` holds the entries in text order,
  remarks left out, inactive entries kept.
- **A standard list is returned but not judged.** On an ASA a standard list names destination
  networks for route maps and VPN, and only an extended or EtherType list is applied to traffic
  through an interface. Asking it raises an `AclError` that says so.
- Addresses: `any` and `any4` match every IPv4 address; `host A`; `A MASK`; `object NAME`;
  `object-group NAME`. `any6` and the IPv6 forms never match an IPv4 question. Objects hold
  `host`, `subnet`, `range` or `fqdn`; groups hold `network-object`, `service-object`,
  `port-object`, `protocol-object` and `group-object`. Names are compared letter for letter.
- Protocols: `ip`, `tcp`, `udp`, `icmp`, the other names of the maker's protocol table, `sctp`,
  and numbers (1, 6, 17 and 58 are `icmp`, `tcp`, `udp` and `icmp6`). A service object or group,
  or a protocol group, may stand in the place of the protocol.
- Ports: one port after `eq`, `neq`, `lt` and `gt`, two after `range`, or a group of ports after
  the destination. Port names are those of the maker's table of port names, each for the
  protocols the table lists it for: `syslog` is UDP 514 only, `https` is TCP 443 only.
- **An `fqdn` object** holds addresses that the device learns from a name server while it runs.
  For an IPv4 address it is "not sure". A line answers when the rest of it decides for certain:
  it matches when another member matches, and it is passed over when another part rules it out.
  Otherwise the test stops at that line. **A line that is not sure stops the test: it is never
  passed over**, even when a later line would give the same answer.
- `inactive` entries are passed over. A list with no active entry is refused.
- `log` changes nothing of the match (read that way from the maker's printed syntax): `log`, a
  level (a digit 0 to 7 or one of the eight level names, such as `notifications`, in lower case),
  `interval` 1 to 600, `disable`, `default`.
- `Verdict.number` counts the entries of `.lines`, inactive ones included, remarks not. The
  device's own line numbers in `show access-list` may differ.
- **Refused when reached:** `time-range` (when the line would otherwise match), `interface NAME`
  as an address, the user and security-group words, `object-group-network-service`, protocol
  number 0, a port name the table does not list for that protocol, a group of ports in the place
  of the source port, a group of ports that holds one of another protocol, an object with no body,
  an object and a group of one name, and every form the maker's pages do not print. Refused by
  `acl`: `webtype` and `ethertype` lists, a list of remarks only, a list with both `extended` and
  `standard` lines, a line with `line N`, a line with no kind word, and `ipv6 access-list`.

```bogo
asa: str = ("hostname fw1\n"
            "object network WEB-SRV\n"
            " host 192.0.2.80\n"
            "object network PARTNER\n"
            " fqdn partner.example.net\n"
            "object-group network CLIENTS\n"
            " network-object 198.51.100.0 255.255.255.0\n"
            " network-object object PARTNER\n"
            "access-list OUTSIDE-IN extended permit tcp object-group CLIENTS object WEB-SRV eq https\n"
            "access-list OUTSIDE-IN extended deny ip any any log\n"
            "access-list VPN-NETS standard permit 192.0.2.0 255.255.255.0\n")
fw: Config = Config(Device(name="fw1", ip=192.0.2.1, platform="asa"), asa, "")
rules: Acl = acl(fw, "OUTSIDE-IN")
print(rules)
print(rules.permits(198.51.100.7, 192.0.2.80, port=443, protocol="tcp"))
print(rules.permits(203.0.113.9, 192.0.2.80, port=22, protocol="tcp"))
try:
    print(rules.permits(203.0.113.9, 192.0.2.80, port=443, protocol="tcp"))
except AclError as e:
    print(f"cannot say: {e}")
try:
    print(acl(fw, "VPN-NETS").permits(203.0.113.9, 192.0.2.80))
except AclError as e:
    print(f"cannot say: {e}")
```

```
Acl(OUTSIDE-IN, asa-extended, 2 lines)
permitted by line 1: permit tcp object-group CLIENTS object WEB-SRV eq https
denied by line 2: deny ip any any log
cannot say: Line 'permit tcp object-group CLIENTS object WEB-SRV eq https' of OUTSIDE-IN may match 203.0.113.9 through the object 'PARTNER' ('fqdn partner.example.net'): the device learns the addresses of that name from a name server while it runs, so the test cannot say whether 203.0.113.9 is one of them.
cannot say: 'VPN-NETS' is a standard access list of an ASA. On an ASA a standard list names destination networks for features such as route maps and VPN, and is not applied to traffic through an interface, so the access-list test does not judge it.
```

The second flow asks port 22, which line 1 rules out whatever `PARTNER` holds, so the test goes
on to line 2. The third asks port 443 from an address outside the plain member of `CLIENTS`:
only `PARTNER` could decide, so the test stops.

### What the ASA test does not know

It reads the list alone. `.permits` does not know where the list is applied (`.applied` reads
the `access-group` lines, see [Where a list is applied](#where-a-list-is-applied)), NAT and
its translations, the security levels, inspection, the state table and the return traffic, what
an `fqdn` name resolves to, user identity, or time ranges. The question gives the real,
untranslated addresses, as the ASA's list uses them. A flow whose real address is IPv6 (NAT64
and the like) cannot be asked in this version: IPv6 questions on an ASA list are refused.

A list built by hand with `Acl(name, "asa-extended", lines)` is read the ASA way; one built with
the kind `"extended"` is read the IOS way, with wildcards, so build ASA lists with
`"asa-extended"`. An `asa-extended` list pickled by this version and read by Bogolang 0.2.0 would
be read with wildcard masks: 0.2.0 reads an unknown kind as an IOS extended list.

## NX-OS lists

On a configuration read as platform `nxos`, `acl(cfg, "NAME")` reads the block
`ip access-list NAME` (kind `"nxos"`) or `ipv6 access-list NAME` (kind `"nxos-ipv6"`), with the
object groups `object-group ip address`, `object-group ipv6 address` and `object-group ip port`
that its entries name. Load a saved file with `load_config(path, platform="nxos")`. The test
knows an NX-OS configuration by the platform word alone, never by its text. It reads the forms
printed on the maker's pages for the Nexus 9000 and Nexus 7000 families; no device and no
configuration copy were seen (see [not-proven.md](not-proven.md)).

- **Sequence numbers.** `.lines` keeps every entry with its number, in text order. The test
  checks that the numbers rise and never sorts. An entry with no number gets the number above
  plus 10, but an entry with no number that stands below a remark is refused when a written
  number follows it: the pages do not say whether a remark uses up a number.
  `statistics per-entry` is left out; the remarks too when every entry has a number.
- **Every word of an entry is read before it is judged**, and every group it names is read whole.
  A word the test does not know stops it at that entry, even when the flow could not match it.
- Addresses: `any`, `host A`, `A/L`, `A W` (a wildcard, which may have holes) and
  `addrgroup G`. A prefix with bits set after its length, or an address with bits set under the
  ones of its wildcard, is refused: the pages do not say how the device reads them.
- Protocols: the names the pages print for each family, or a number 1 to 255. Only 1, 6 and 17
  (IPv4) and 6, 17 and 58 (IPv6) stand for `icmp`, `tcp` and `udp`; a line written with a number
  takes no port test, ICMP message or TCP flag.
- Ports: one port after `eq`, `neq`, `lt` and `gt`, two after `range`, or `portgroup G`. Port
  names are those of the maker's tables, for TCP or UDP; a port name on an `sctp` line is
  refused. Nine names whose numbers the pages disagree on, or print on one page only (`gopher`,
  `hostname`, `pop2`, `pop3`, `uucp`, `drip`, `isakmp`, `non500-isakmp`, `rip`), are refused,
  and so are `http`, `https` and `ssh`, which the tables do not list.
- **Options** such as `dscp`, `precedence`, `fragments`, `time-range`, `packet-length`,
  `flow-label`, the TCP flags and `established` narrow a match. The test does not judge them:
  a line that holds one is "not sure" when the rest of it matches, and stops the test. Each is
  read only where the pages print it (`established` on a `tcp` line, `flow-label` on IPv6 ...).
  `log` changes nothing and takes no tag: a word after it is read as the next option, or
  refused.
- **On an NX-OS IPv6 list the test answers `tcp` and `udp` questions only.** The pages disagree
  on whether ICMPv6 neighbour solicitations and advertisements match an entry that does not
  name them, and on what the end of the list permits. So an `icmp` or `ip` question is refused at
  the entry that would decide it, or at the end. `extension-header permit-all|deny-all` refuses
  every question.
- **Refused by `acl`:** the one-line form of the MDS family (`ip access-list NAME permit ...`), a
  head of more than three words with lines, `match-local-traffic` with lines, an IPv4 and an IPv6
  list of one name, a list in the IOS form, an ASA list and an IOS numbered list (each with a
  sentence that says how to read it). A list with no entry, a group named twice, a group of the
  wrong kind and a group with no member are refused when the test reaches them.

```bogo
nx: str = ("hostname sw1\n"
           "object-group ip port WEB\n"
           "  10 eq 80\n"
           "  20 eq 443\n"
           "ip access-list EDGE-IN\n"
           "  statistics per-entry\n"
           "  10 permit tcp 198.51.100.0/24 host 192.0.2.80 portgroup WEB\n"
           "  20 permit udp any any eq domain\n"
           "  30 deny ip any any log\n"
           "ipv6 access-list EDGE6\n"
           "  10 permit tcp 2001:db8:a::/48 any eq 22\n")
sw: Config = Config(Device(name="sw1", ip=192.0.2.1, platform="nxos"), nx, "")
rules: Acl = acl(sw, "EDGE-IN")
print(rules)
print(rules.permits(198.51.100.7, 192.0.2.80, port=443, protocol="tcp"))
print(rules.permits(203.0.113.9, 192.0.2.80, port=22, protocol="tcp"))
six: Acl = acl(sw, "EDGE6")
print(six.permits(ip"2001:db8:a::5", ip"2001:db8::1", port=22, protocol="tcp"))
try:
    print(six.permits(ip"2001:db8:a::5", ip"2001:db8::1", protocol="icmp"))
except AclError as e:
    print(f"cannot say: {e}")
```

```
Acl(EDGE-IN, nxos, 3 lines)
permitted by line 1: 10 permit tcp 198.51.100.0/24 host 192.0.2.80 portgroup WEB
denied by line 3: 30 deny ip any any log
permitted by line 1: 10 permit tcp 2001:db8:a::/48 any eq 22
cannot say: The flow reaches the end of EDGE6, where the device may permit ICMP neighbour discovery (nd-na, nd-ns, router-advertisement, router-solicitation) before the implicit deny, by family, release and model. The test cannot say which kind of ICMP you mean.
```

`Verdict.number` is the place of the line in `.lines`, from 1. It is not the sequence number of
the entry.

### What the NX-OS test does not know

It reads the list alone. `.permits` does not know where the list is applied or in which
direction (`.applied` reads that, see [Where a list is applied](#where-a-list-is-applied)), the
order in which the device applies several lists, time ranges, or the meaning of the options
above. A list built by hand with `Acl(name, "nxos", lines)` or `Acl(name, "nxos-ipv6", lines)`
is read the NX-OS way; its groups are empty, so a line that names a group is refused.

## Where a list is applied

```
Acl.applied -> list[AclUse]
Acl.other_uses -> list[str]
AclUse(place: str, name: str, direction: str, line: str)
```

`acl` also reads, from the same configuration, every line that names the list. `.applied` lists
the places where the configuration applies the list to traffic, in the order of the text.
`.other_uses` lists every other line that names it, as text for a person to read. It works on
`ios`, `iosxe`, `asa`, `nxos` and `junos`. Like `.permits`, it reads the configuration only.

```bogo
text: str = ("hostname r1\n"
             "ip access-list extended WEB-IN\n"
             " permit tcp any host 192.0.2.10 eq www\n"
             "interface GigabitEthernet0/1\n"
             " ip access-group WEB-IN in\n"
             "line vty 0 4\n"
             " access-class WEB-IN in\n"
             "class-map match-any WEB\n"
             " match access-group name WEB-IN\n")
cfg: Config = Config(Device(name="r1", ip=192.0.2.1, platform="iosxe"), text, "")
web: Acl = acl(cfg, "WEB-IN")
for u in web.applied:
    print(u.place, u.name, u.direction, "|", u.line)
for t in web.other_uses:
    print("other:", t)
try:
    print(Acl("H", "extended", ["permit ip any any"]).applied)
except AclError as e:
    print(f"cannot say: {e}")
```

```
interface GigabitEthernet0/1 in | ip access-group WEB-IN in
line vty 0 4 in | access-class WEB-IN in
other: class-map match-any WEB / match access-group name WEB-IN
cannot say: Access list 'H' was not read from a configuration by acl(), so the test does not know where it is applied or which other lines name it.
```

| On an `AclUse` | Meaning |
|---|---|
| `.place` | `"interface"`, `"line"`, `"global"` or `"control-plane"` |
| `.name` | The interface as written (`GigabitEthernet0/0.20`, `Port-channel1`; on an ASA the name the `access-group` line gives; on Junos `ge-0/0/0.0`, the interface and its unit); the line (`vty 0 4` on IOS, `vty` on NX-OS); `""` for `global` |
| `.direction` | `"in"` or `"out"` |
| `.line` | The line that applies the list, its spaces at both ends removed (on Junos the statement, its words joined by single spaces) |

An `AclUse` is a plain value: it can be printed, compared and pickled, and it cannot be changed.
Each read of `.applied` or `.other_uses` gives a new list. On a list that `acl` did not read from
a configuration, reading `.applied` or `.other_uses` raises `AclError`; so does `hasattr`.

**The forms read as applied.** Each has a page of the maker behind it. Every other line that names
the list is an other use, never a guess.

- IOS and IOS-XE, IPv4 lists: `ip access-group N in|out` right under `interface NAME` (a head of
  two words), and `access-class N in|out` or `access-class N in vrf-also` right under a
  `line vty` head (IOS security configuration guides). IPv6 lists: `ipv6 traffic-filter N in|out`
  under an interface, `ipv6 access-class N in|out` under `line vty` (IOS IPv6 security guides).
  A name after `access-class` is taken from real configuration copies: the page read prints a
  number only. `access-class` under `line con 0`, `line aux 0` or `line 1 5` is an other use,
  because the page speaks of a vty only.
- ASA: `access-group N in|out interface NAME` (place `interface`), `access-group N in interface
  NAME per-user-override` (place `interface`: a downloaded user list may override it),
  `access-group N in interface NAME control-plane` (place `control-plane`: traffic to the ASA
  itself), `access-group N global` (place `global`, name `""`, direction `in`: "All global rules
  apply only to traffic in the ingress (inbound) direction"). Top-level lines only. `out` with
  `per-user-override` or `control-plane` is an other use: the page says these are for `in` only.
  The name is the word of the `access-group` line; the test does not look for a `nameif`.
- NX-OS (from the pages of the Nexus 9000 and 7000 families, no device): `ip access-group N
  in|out` and `ip port access-group N in` under an interface for an IPv4 list; `ipv6
  traffic-filter N in|out` and `ipv6 port traffic-filter N in` for an IPv6 list; `ip
  access-class N in|out` and `ipv6 access-class N in|out` under the head `line vty`, name
  `vty`. A port list `out` is an other use ("Only inbound filtering is supported with port
  ACLs."), and so is `system acl`.
- Junos: `interfaces IF unit U family inet|inet6 filter input|output|input-list|output-list N`,
  name `IF.U`. Each member of an `input-list` is applied on its own; the device uses the filters
  "in the order in which they appear in the list" until one ends the evaluation, so the answer
  of one member alone is not the answer of the interface. A filter on `lo0` is listed as applied
  to that unit like any other. The loopback "is the interface to the Routing Engine and carries
  no data packets", so a filter there "evaluates the local packets received or transmitted by the
  Routing Engine": it protects the device itself, not the traffic that passes through it.

The family of a use is the list's: on IOS an IPv4 list named by `ipv6 traffic-filter`, or an
IPv6 list named by `ip access-group`, is an other use. A form written for another platform is
an other use too.

**An empty `applied`** means that no line applies the list in one of these forms. With an empty
`other_uses` too, no other line names it, but for free text and the misses below.

**What an other use is.** The line with the lines of its block in front, joined by ` / `:
`route-map RM permit 10 / match ip address WEB`. On Junos, the statement up to the list's name,
with `inactive: ` in front when it is switched off. The test does not say what such a line does
with the list. It follows no chain: for a class map that names the list, the class map's line is
the other use, and the policy map, the `service-policy` and the `zone-pair` are not read. A line
written twice is shown once. The texts are lines of the configuration as written: a community
string or another secret on such a line is in the text, so print them with care.

**What is not read, and what is noise.**

- A name is found only as a whole word between spaces, letter for letter, case kept: `rack,WEB`
  and `"show ip access-lists WEB"` do not name `WEB`. On Junos a name is compared as written,
  quotes kept, so `input "F";` does not name the filter `F`.
- Free text is not read, and it is known by its first words only: a line that starts with
  `description`, `remark` or `banner`, `10 remark ...`, `access-list X remark ...` and
  `sequence 10 remark ...`; on Junos a `description` statement; banner text; comments (`!`
  lines; on Junos `/* ... */`, and `#` at the start of a set line or of a word in the braces
  form). So a
  list named `remark` is still found in `access-class remark in`. A line further in under a
  single line, free text or not, is read by the same rules. The list's own lines are skipped.
- A list named like an ordinary word (`in`, `any`, `inside`) gives many other uses. A prefix
  list, a class map or an object group with the list's name gives other uses that name that
  object, not the list.
- A macro body and an interface range typed by hand (`interface Ethernet1/1-4` on NX-OS) are read
  as written: the test does not know where the macro is called or which ports the range covers.
  `interface range Gi1/0/1 - 4` and a head of three words or more give other uses.
- Junos: statements under `groups`, `interfaces interface-range`, `logical-systems` and
  `forwarding-options` are other uses, with their patterns as written. What a device takes from
  them shows in a file saved with inheritance (`display inheritance`). A set line with brackets,
  `filter input-list [ F G ]`, is an other use cut after the name: it is not known whether a
  device writes brackets in the set form.

**A list whose name is a number.** A number is often something else: `vlan 10`, a sequence
number, `route-map RM permit 10`. So a number names the list only where it stands right after a
word that takes a list number on the maker's pages (`access-group`, `access-class`,
`traffic-filter`, `address`, `distribute-list`, `list`, `RO`, `peer` and a few more on IOS;
`access-group`, `access-list`, `address`, `value` on an ASA; `access-group`, `access-class`,
`traffic-filter`, `address`, `name` on NX-OS; `input`, `output`, `input-list`, `output-list`,
`filter` on Junos). On IOS, `match ip address`, `match ip next-hop` and `match ip route-source`
take several numbers, and each is found. Every applied form is found for a number. Some other
uses are missed, and some lines that name another object are shown:

- IOS and IOS-XE. Missed: `match ip address WEB 10`, `ip pim rp-address 192.0.2.1 10`,
  `snmp-server community WORD 10` and the same with `view V` or `ipv6 V6` before the number,
  `snmp-server group ... access ipv6 L 10`, `ip wccp web-cache redirect-list 10`,
  `ip multicast boundary 10`, `debug ip packet 10`, `ip verify unicast ... 10`. Shown though the
  number may name another list: `ipv6 traffic-filter 10 in` beside an IPv4 list `10`.
- ASA. Missed: `aaa authentication match 101 inside RADIUS`, `wccp web-cache redirect-list 101`,
  the second number of `match ip address 5 101`. Shown though it is not the list:
  `address-pools value 101`.
- NX-OS. Missed: `ntp access-group peer 7`, `snmp-server community WORD use-acl 7`,
  `ip arp inspection filter 7 vlan 7`, the second number of `match ip address 5 7`. Shown though
  it is not the list: `vlan 7 / name 7`.
- Junos. Missed: `rpf-check fail-filter 10`, and `filter input-list [ 5 10 ]` in a set line.
  Shown though they are not the filter: `policer input 10`, `simple-filter input 10`, a filter
  `10` of another family or under `forwarding-options`.

A list whose name is not all digits has no such miss.

**Judged by nobody.** A shut interface, a `nameif` that no interface has, two lists in one
direction on one place, a list the device would refuse: each is reported as written.

**A list that `acl` did not read.** A list built by hand, a filter from `junos_filter()` alone, or
an `Acl` pickled by Bogolang 0.2.0: both properties raise
`AclError` (the last line of the example above). An `Acl` read by `acl` keeps its uses in a
pickle and in a copy. Python code that put its own attribute `applied` or `other_uses` on an
`Acl` now gets an `AttributeError`; a checked `.bogo` program cannot have done it.

## Not proven

The IOS test was asked one question about each of 312 real access lists: it answered 271 and
refused 41, each for a reason listed above. Its answers, and those of the Junos filter test,
were compared with a second evaluator written apart, on thousands of random lists and
questions, and agreed. No packet was ever sent through a list or a filter on a device to check
an answer. Route lookup has read real IOS and IOS-XE devices and two virtual Junos switches. See [not-proven.md](not-proven.md).
