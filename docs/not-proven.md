# Not proven

This page lists, plainly, what has never been tried on real equipment or on other machines.
Every part of Bogolang has automatic tests, but most tests run on saved answers written for
them, or on the machine itself (127.0.0.1). A test proves the code does what its writer
expected; only a trial proves that a device answers as expected. Read this page before you
trust a command on a network that matters.

Version 0.4.0 is an early version for trial.

## What was tried on real equipment

So that the lists below read in proportion, this is what has met the real thing:

- One Cisco IOS-XE 17.8.1 switch: `show version` through a session, SNMPv3 gets and a walk
  (SHA and AES), two snapshots compared, a route lookup, log events and CDP neighbours read.
- One real change, on one IOS-XE 03.06 access switch: a description on an unused port, with
  a `verify` that was false on purpose (the rollback was sent), then an add and a remove.
- Version 0.1.1, read only, on four Cisco devices: a Catalyst 9300 on IOS-XE 17.3, a
  Catalyst 9500 on IOS-XE 17.8, an ISR 4431 on IOS-XE 16.3 and a Catalyst 3560CX on IOS 15.2.
  About 65 `show` commands in about 29 sessions, from programs in the class form: the tables
  of `show version`, `ip interface brief`, `vlan brief` and `interfaces status`, each compared
  with the raw answer; `backup`, the configuration object and `audit` with five rules;
  `snapshot` twice and `compare`; `routes` with lookups (377 routes on the router);
  `neighbors`; `topology` (23 nodes); `logs` (834 events, as in the raw log); a `parallel`
  loop over three devices with `table`, `export` and `report`; `retry`, `wait until` and
  `every` on live answers. Ten commands that write, typed in a read-only session, were each
  refused before anything was sent, and the log of the device shows no change. Every live run
  gave the same output again on its saved answers, but for the times. A device that offers
  only old SSH (SHA-1 key exchange) opened and answered. The same trial read the access-list
  test on a saved real configuration (14 questions, all right, "cannot say" twice where the
  answer is not certain), and reach (`tcping`, `ping`, `trace`, `resolve`).
- Then, read only, fourteen more devices, one for each model and release: IOS 15.2 and 15.7
  (3560CX, 2921, 3945, VG310), IOS-XE 3.6, 3.15 and 3.16 (4500-E, ISR 4331), 16.6, 16.9 and
  16.12 (ISR 4331, a C9500 pair, a 3850 stack), 17.3 and 17.6 (C9500). Every value read and
  every count of rows equalled the raw answer. A wireless controller on AireOS 8.5: the system
  facts, the access points, the neighbours, the backup. An ASA firewall on 9.12 was read; its log
  showed that the session entered configuration mode to set the terminal width. After the cure
  ([devices.md](devices.md#what-a-session-sends-by-itself)) a login left one line in its log,
  `terminal pager 0`, and the time of its last change did not move. Then `show version` and
  `show interface ip brief` as tables, the backup (equal, line for line, to a copy of ten days
  before) and the configuration object. With no terminal width set by the session, no long line
  came back cut: the longest, of 401 characters, was whole. That firewall held
  `terminal width 511` in its own configuration. An ASA at the default width of 80 columns was
  not tried: there a long line can come back wrapped. The jump host: a session
  through a Linux server to a switch, which saw the jump host as the source.
- A change on a Catalyst 9300 with IOS-XE 17.3, a description on a port that is not
  connected: add, verify and remove; a false `verify` line; a line the device refused; and the
  device timer, confirmed, after the program died, and after the connection was cut. The
  device took the change back by itself each time it was not confirmed
  ([changes.md](changes.md#not-proven)).
- Version 0.3.0, on 1 December 2026, with the lines of a change sent one at a time: a Catalyst
  9300 on IOS-XE 17.3 (four changes) and a Fibre Channel switch on NX-OS 6.2 (three changes), a
  description on an unused port that was down, the port read again after each change and found
  as before. Proven there: the lines sent one at a time, each answer sorted, a refused line
  (`% Invalid input detected at '^' marker.`, `% Invalid command at '^' marker.`) with the rollback
  after it, the rollback after a false `verify` line, and on IOS-XE 17.3 the timer: its entry
  answered with two lines of information, `configure confirm` answered with nothing, and no timer
  left pending. Each line took about 1.05 seconds (up to 1.44 on the Fibre Channel switch), of
  which about 1 second is the quiet after the prompt (inferred from the times). No log message, no text before a line and no
  warning came. On 2 December 2026 the same three cases on an ASA 9.12, no timer (an ASA has
  none): the firewall answered nothing on any configuration line; the refused line was answered
  `ERROR: % Invalid input detected at '^' marker.`, with the rollback after it; each read gave
  the full answer in about 1.1 seconds.
- Version 0.3.0, on 4 December 2026, read only, VRFs on three IOS-XE devices: a router of the
  ISR 4000 family on 16.6, a Catalyst 9500 on 16.9 and a Catalyst 9300 on 17.3. `vrfs(d)` gave
  the names in the device's order, also where the interface list of a VRF goes on in a second
  row. Each answer of `routes(d, vrf=NAME)` opened with an empty line, then `Routing Table:
  NAME`, also for a VRF with no route, which gave an empty table; tables of 5 and 6 routes
  equalled the raw answer. An unknown name was answered `% IP routing table vrf NAME does not
  exist` on all three, and gave a `VrfError`; on 16.6 a name typed in other letters was
  refused the same way. `snapshot(d, vrfs=[...])` on two of them read the VRFs after the
  global table; two snapshots in a row compared as `No difference.`; the file was version 2
  and loaded equal; route lookups in a VRF gave the same answer from the saved answer and from
  the snapshot file. The same day the Fibre Channel switch on NX-OS 6.2, which has no VRF
  commands, gave only refusals.
- Version 0.3.0, on 6 December 2026, read only, object groups in the access-list test on an
  IOS-XE 17.3 core switch: 12 IPv4 lists read from its configuration, 194 questions, 184 answers
  and 10 refusals, all for `established` at the end of a line (as in 0.2.0). Its groups are
  network groups of `host` members and nested groups, two deep at most. On the three list lines
  that name a group, six answers worked out by hand from `show object-group` agreed with the
  test's. The same day a switch pair on IOS 15.2 held one IPv6 list of one line, read before the test knew IPv6 lists (below).
- Version 0.3.0, on 7 December 2026, read only, where a list is applied (`Acl.applied`,
  `Acl.other_uses`), on four devices, each configuration read once and kept in memory: an IOS-XE
  17.3 switch and an NX-OS 6.2 Fibre Channel switch held no list and no line that applies one,
  and the test found none; the lab vJunos-switch on Junos 26.2 held one filter, applied nowhere,
  and the test found no use; an ASA 9.12 held five lists (four extended, one standard), applied
  by three `access-group ... in interface` lines, all three found with their direction, and
  named in one `split-tunnel-network-list` line, shown as an other use. No error other than
  `AclError` came. On the ASA the configuration object read each of its 6 banner lines as one
  line and saw every object and object-group head after them.
- One Meraki organisation read through the Dashboard API, four reads in the trial of 0.1.1,
  and one inventory read from the API of a monitoring system.
- Junos 26.2 on virtual switches: read-only collection, the readers, and a `change` block
  with `commit confirmed`. Again with version 0.1.1, on the same release: the readers, and three
  changes (with the timer, add, verify and remove; a false `verify` line; a line the switch
  refuses).
- Version 0.3.0, on 4 December 2026, read only, routing instances on one virtual switch,
  vJunos-switch on Junos 26.2, which held two test instances. `vrfs(d)` listed those two and
  left out `master` and the instances of Junos's own. `routes(d, vrf=NAME)` gave the table of
  each; a name typed in other letters, an instance with no IPv4 table, an unknown name,
  `master`, and a name that is only the start of two instance names each gave a `VrfError`
  with the sentence written for it, which `except RuntimeError` and `except ValueError` both
  caught. `snapshot(d, vrfs=vrfs(d))` read the instances after the global table; two snapshots
  in a row compared as `No difference.`; the file was version 2 and loaded equal; a route
  lookup in an instance gave the same answer from the snapshot and from the device.
  `vrfs=["master"]` was refused before any read, and a list with an unknown name stopped at
  that name. With `--save-replay`, two names that differ only by case gave the warning that
  they share one saved file; under `--replay` the true name was still read from that file.
- Version 0.4.0, on 23 December 2026, read only, NETCONF on one virtual switch that names itself
  ex9214, on Junos 26.2, from Windows over IPv4. The session opened in 3.0 seconds. The hello held 15
  capabilities: base 1.0 only, no YANG library, and no `ietf-interfaces`. The switch took a path that
  starts with `configuration`, sent with no namespace. `.text`, `.rows`, `.value` and `.values` agreed
  with the configuration on the command line. The whole configuration, 11 889 bytes, came in 0.11
  seconds. Two switched-off statements came as `inactive="inactive"`: they were in `.text` and not in
  `.rows`. Empty places came as `<disable/>`, or as an element that holds only a line feed and
  spaces. The one group of the configuration came as a group, and what it gives was not written under
  `system`. A name the switch does not have was refused with a real `rpc-error`, and the session went
  on. XML comments that the switch writes before its hello were read past. A path with the module
  `ietf-interfaces` was a `LookupError`, and nothing was sent. In a project with
  `strict_host_keys = true`, a key that was not known was refused, an Ed25519 key known for port 830
  was accepted, and the same key known for port 22 only was refused. The switch did not close a
  session that was idle for 30 minutes. A replay of the saved answers printed the same text, byte for
  byte. Ctrl+C, sent by a program during a read, ended 5 runs of 5 with one line and code 130, within
  0.4 seconds.
- Version 0.4.0, on 26 December 2026, the `change` block on one virtual Junos switch (26.2R1.7), over SSH
  and over NETCONF, from Windows over IPv4: what was seen is under [Changes](#changes).
- Version 0.4.0, on 30 December 2026, the `change` block on classic IOS for the first time: one
  Catalyst 3560-CX on IOS 15.2(7)E4, platform `ios`, a description on an unused port, a test VLAN,
  and the device timer, which did not end well when it ran out. What was seen is under
  [Changes](#changes).
- `ping`, `trace` and "do not fragment" to a public address, from Windows and from Linux,
  with routers on the way answering; DSCP marks checked on arrival.

## Devices and sessions

- **Platforms never met for real:** Junos on real hardware, and an Ethernet switch on NX-OS.
  AireOS was met on one release (8.5), read only. NX-OS was met on one Fibre Channel switch
  (MDS 9222i, NX-OS 6.2): sessions, the backup and the change block are proven there; the
  readers, written for Ethernet switches, do not apply to it (`snapshot` and `routes` stop
  with a `ValueError`; the configuration object reads no `switchname`, lists a port twice when
  the device writes its stanza twice, and does not read `switchport description`). Their
  outputs in the tests were written by hand.
- **Not tried on a device:** `.table()` on commands other than those listed above.
- **A device reached at an IPv6 address** (`Device(..., ip=ip"2001:db8::11")`): an SSH session and a
  change over IPv6 to a device were never tried (SNMP over IPv6: below). The session was tried only to this
  computer's own address `::1`, where nothing listened: it tried that address on port 22 and
  failed with its usual sentence. An inventory row with an IPv6 address is read in the tests.
  IOS-XE writes the IPv6 addresses of its interfaces in capitals in its configuration: seen on one
  virtual release. Its other lines (as `ntp server`, used by a page) are expected to be the same
  and were not seen.
- **Since that trial, tried in the tests only:** the warning and the failed line for a read
  the device refuses, Bogolang's own errors for a session that cannot open, a neighbour port
  named `Port 1`, the timer lines in a dry run, the backup of AireOS without its empty
  lines, and the line of `neighbors` for a CDP answer of NX-OS that names a neighbour the
  reader does not give. Each cures a fault the trial found.
- **The refusal of `>`** on NX-OS and on the `netmiko:NAME` platforms ([devices.md](devices.md))
  is written from the makers' documents. It was never tried on a device.
- **The jump host** (`ssh(d, via=jump)`) met one Linux server, with one switch behind it.
- **Strict host keys** (`ssh(d, strict=True)`, [devices.md](devices.md#host-keys)) were tried on one
  real device, an IOS-XE switch (release 17.03.05) with one RSA host key, read only, from Windows.
  Four cases went as written: an address with no line in `known_hosts` was refused as `unknown`,
  with no line in the device log; once its key was in the file, the session opened; another RSA key
  in the file was refused as `changed`, with the fingerprint of the key the device offered; a file
  with only an Ed25519 key was refused as `other type`, and the device logged that the client
  offered only Ed25519 types, so only the known types went on the wire. The device logged no login
  for the three refusals. That the refusals stopped before the login is inferred: the device logs
  nothing for such a stop. The file was kept by the OpenSSH of Windows, plain lines, and the key
  line was made by its `ssh-keyscan`. The rest was tried in the tests only, on small SSH servers
  made with paramiko on this machine. Not proven for `ssh` (`netconf` met one Ed25519 key on Junos,
  above): the cases `revoked`, `two keys` and `no key` on a device; a hashed line (`ssh-keyscan -H`,
  the same format as on Linux, inferred); a line written by a first interactive `ssh`; ECDSA or
  Ed25519 host keys on a device; other platforms (IOS, ASA, NX-OS, Junos, AireOS) and other
  releases, above all an old device known by `ssh-rsa`; what a real OpenSSH server (8.8 and later)
  chooses when only the known key types are offered, shown only on a paramiko server set up to
  behave as OpenSSH does; the advice `ssh -o HostKeyAlgorithms=+ssh-rsa` for an older device (from
  OpenSSH's release notes; check it against `ssh -V`); the jump host with strict keys on a real
  Linux server; and that a device behind a jump host offers the same key when OpenSSH made it known
  with `ssh -J` (inferred). The rule of a project, `strict_host_keys = true` in `bogo.toml`, was
  tried in the tests only: the check, `bogo run` and `bogo shell` with a false session, and the
  start of a packed program with the packing tool replaced. A real packed file of a project with the
  rule was made and run on Windows and on Linux, against test servers on this machine only. It was
  not copied to another computer, and not run against a real device.
- **The serial console** has not met a real console port.
- **RESTCONF** has not met a real device.
- **NETCONF** (`netconf`, version 0.4.0) has met one virtual Junos switch of one release: reads (above),
  and the `change` block (under [Changes](#changes)). All the rest was tried against test
  servers on this machine only, over `127.0.0.1` and `::1`.
  - Not proven: IOS-XE, which is built from the standards and the maker's pages; Junos on hardware;
    every other maker. NX-OS is refused in this version.
  - Not seen on a device: the newer framing (base 1.1) and its chunks; the YANG library; an answer to
    a path with a module; the comments of a configuration; a large answer; a session that the device
    closes while it is idle.
  - A session over IPv6: the switch had a link-local address only, and Bogolang refuses an address
    with a zone.
  - The jump host: Bogolang logs in to a jump host with a password, and the lab machine takes keys
    only. OpenSSH was tried through that machine in its place. It reached port 830 of the switch, and
    for a closed port it said `connect failed: Connection refused`. Bogolang itself was not tried
    through it. What a jump host says for a port that is filtered was not seen.
  - Ctrl+C: a program sent the stop, in 20 cases, 40 times each on Windows and on Linux. In the last
    trial all 800 runs on each system ended with one line, code 130 and no traceback. In the trial
    before it, one stop on Windows took 7.7 seconds; it was not seen again and is not explained. Not
    proven: Ctrl+C by a person at a keyboard, two key presses, an installed Bogolang, a stop of a
    packed program, and a stop on Linux during a session with a device.
  - After Ctrl+C a device may keep the ended session for some minutes: seen on the Junos switch.
  - After a normal close the same switch often kept the session too, for some minutes. Bogolang now
    waits, within the 5 seconds of the close, until the device ends its side. On that switch, from
    Windows, this cut the kept sessions from 25 of 30 to 4 of 30. It did not end them all. Since
    then Bogolang also waits for the device to close the channel: on the same switch, from Windows,
    0 of 60 sessions were kept. Not tried: Linux, IPv6, another device.
  - On Windows, the first `bogo run` of a program ends slowly after a stop: 1.6 to 2.4 seconds for the
    whole command, and 1.6 to 1.8 seconds with no NETCONF. The program itself had ended
    within 0.2 seconds in the last trial. There the next runs of the same program ended within 0.6
    seconds. In other stops, late in the reading of 64 MiB, the program took up to 0.9 seconds.
  - On Windows, that `ssh` and the other commands that connect take Ctrl+C only when their attempt to
    connect ends is inferred from a trial of Python's own call. It was not tried on each of them.
  - A packed program that uses `netconf` ran once on Windows and once on Linux, on saved answers and
    against the test server.
  - The limit of 64 MiB is for one answer. It does not limit what a server sends without being
    asked: one that ignores the SSH window can fill the memory of the PC.
- **`optics`** has not read a real transceiver, on IOS or on Junos. Its reader was written
  from the known form of the command; another release may word its table differently and
  give no readings.
- **A routing table read whole or not at all** (`routes(d)`, `snapshot(d)`). Read only on three
  IOS-XE devices (16.6, 16.9, 17.3) and on saved answers of one fleet: no line was refused there.
  Refused until seen on a device, on IOS and IOS-XE: a route with a flag after spaces (`%` next
  hop override, `+` replicated route, `&` replicated local route); the line
  `is directly connected, IF` under a route; an IPv4 route with an IPv6 next hop; a route with no
  mask and a next-hop VRF in brackets (`via 192.0.2.1 (red)`); a route line of any code that the
  layout reads only in part; a network alone on its line with no `[x/y] via` line after it;
  `--More--` and any line the session did not clean; the answer of a switch with no IP routing in
  any form other than `Default gateway is ...` with its redirect cache. Read as today but never
  seen on a device: the codes `H`, `n`, `Ni`, `No`, `Nd`, `m`, `G`, `g`, `l`, `a`, `p`. Not
  proven either: the answer of an IOS switch with no IP routing; log messages inside an answer on
  a console session, and how they cut route lines; that a release in the field prints no line
  that refuses a table engineers use today; that a later textfsm keeps the two methods the reader
  hooks (it refuses loudly if not). A table cut after some of its routes cannot be seen: no
  platform prints an end mark. On NX-OS and ASA a line that a rule of the layout matches only in
  part is read as before, and no real NX-OS or ASA route answer was read for this check. On NX-OS a
  network line must be followed by a via line that makes a route; that every real NX-OS table
  passes this check is inferred from the saved answers of the repository only, never from a
  device of the Ethernet family. On ASA the same check holds for a network and mask alone on their
  line; that form comes from the layout only: no saved answer of the repository holds it, and it
  was never met on a device.
- **A route on an interface with no mask, no `via` and no time** (`S  198.51.100.158 [0/0],
  TLS-VIF0` under an `is subnetted` line). Read from saved answers of two devices only. It was
  never checked on a device with `show ip route NETWORK`, and the meaning of the interface name is
  not used.
- **The answer of a switch with no default gateway set** (`Default gateway is not set`, with its
  redirect cache) is read as an empty table. This form was seen once, in one saved answer. It
  was never checked on a device.
- **The IPv6 addresses of a neighbour** (`Neighbor.addresses` and `ip`, version 0.4.0). The CDP
  line `IPv6 address: X  (global unicast)` and the IOS LLDP line `IPV6:` with a global address
  were seen on one virtual router image of one release only (IOS XE 26.02.1, in a lab). The known
  layout refuses the LLDP answer of that release at its line `Age: N seconds`; Bogolang passes over
  exactly that line form before the layout, so the answer reads (two answers of that one release).
  Not seen anywhere: an NX-OS neighbour with an IPv6 address
  (CDP or LLDP; NX-OS LLDP IPv6 is not read); a Junos LLDP neighbour with an IPv6 management
  address, or with several of them; two `IP:` lines in one IOS LLDP entry; a zone after a
  neighbour's IPv6 address (cut off if met); a CDP entry whose IPv4 address is only under
  `Management address(es)` (kept in `addresses`, never `ip`, and `ip` is `None` even when a global
  IPv6 address is listed). The IPv6 lines of AireOS CDP are
  inferred to be those of IOS.
- **The lists of interfaces and neighbours read whole or not at all** (`snapshot(d)`,
  `neighbors(d)`, `topology`). Checked on saved answers of one fleet only. Not seen on a device: the
  NX-OS CDP lines `IPv4 Address:` and `IPv6 Address:`, and the count after `Interface
  address(es):`; the IPv6 lines of CDP on AireOS; how NX-OS words an LLDP entry with no system
  name. The NX-OS unnumbered interface is read in one form only, two lines, from a public sample
  of the ntc-templates project (a multicast tunnel, in a file whose addresses were edited by hand).
  It was never seen on a device nor on a maker's page. Other kinds of interface and other
  releases may print it otherwise; such a line is refused. The IOS LLDP address line `Other:` was
  seen in one saved answer only, followed by bytes in hexadecimal. That it is a management address
  that is not an IP address is inferred, not read on a maker's page. A list cut exactly between
  two interfaces or two neighbour entries cannot be seen: no platform prints an end mark. The one
  exception is an AireOS list of interfaces that holds its line `Number of Interfaces`: the count
  is checked against the rows. That this count equals the rows of a whole answer is inferred from
  the few saved answers seen; it was not matched by hand. A prompt line or an echo of the command inside a replay file made by hand is a
  line that cannot be read; a session cleans both from a real answer.
- **The IPv6 routing table of IOS and IOS-XE** (`routes(d)`, `routes(d, vrf=...)`). The table of a
  device with no IPv6 configured (`L FF00::/8` via `Null0, receive`) was read on three IOS-XE
  releases (16.6, 16.9, 17.3), global and in a VRF. Every other form was seen on one virtual router
  image of one release only (IOS XE 26.02.1, in a lab, two routers): the codes `C`, `L`, `LC`, `S`,
  `O`, `OI`, `OE1`, `OE2` and `ND`, the four via forms, a header count above 1, a legend of eleven
  lines. Never on hardware, never on another release that routes IPv6. The codes `ON1` and `ON2`,
  and a route line or a via line that wraps, were never seen. The tag after a route line was seen
  on a static route only; it is read and not kept. That the header count is the number of route
  lines, not of paths, is from the maker's pages and that one release. The answer of a VRF with
  IPv4 only (`% IPv6 routing table NAME does not exist`) was seen on 16.6 and on 26.02.1; on 16.9
  and 17.3 the same words for an existing VRF are inferred. Classic IOS is not read at all: its
  header has no table name, so `routes(d)` there always gives the IPv4 table with the warning.
  An answer cut short with no error from the session: the header count catches a cut between
  routes, but not a cut inside the last route of the answer, when a route other than `FF00::/8` is
  last (a path lost, or an interface name cut to a shorter valid one). `FF00::/8` was last in
  every answer seen, which closes the gap there; no rule is made of that order.
- **The folder of layouts that the route reader opens** (`NTC_TEMPLATES_DIR`, else the folder of
  the ntc-templates package) is found the way that package finds it today, and is not checked
  while running. A later ntc-templates that finds it another way could make `routes(d)` read
  another layout file than `Output.table()`. This is proven for the pinned versions of textfsm and
  ntc-templates only.
- **`snapshot` and `compare`** have not found a real change on a device, nor read an ASA or a
  device with CDP turned off. With VRFs (`snapshot(d, vrfs=[...])`) they read two IOS-XE
  devices and one virtual Junos switch only (above): two snapshots in a row compared as `No difference.` `compare` of VRF
  tables around a real change, and a snapshot that fails in the middle of its VRF reads, were
  tried on saved answers written by hand only. A VRF whose state is Down on NX-OS may block
  `snapshot(d, vrfs=vrfs(d))` there (below).
- **A snapshot and `compare` on both families** (version 0.4.0, IOS, IOS-XE and Junos). Tried on
  saved answers only: of two virtual IOS-XE routers of one release (26.02.1) and of one virtual
  Junos switch of one release, and on answers written by hand. Never two snapshots around a real
  change. `compare` of a file of 0.3.0 with a snapshot of 0.4.0 was tried on hand-made snapshots.
- **The list of IPv6 interfaces of IOS and IOS-XE** (`show ipv6 interface brief`, read by
  `snapshot(d)`, version 0.4.0). Read with addresses on one virtual release only (26.02.1), and in
  device looks outside the repository. Four states are read, each seen in a saved answer:
  `[up/up]`, `[up/down]`, `[down/down]` and `[administratively down/down]` (`[down/down]` since
  2026-12-15, seen on one virtual router of 26.02.1, with addresses and with `unassigned`). Every
  other state is refused: a device with an interface in such a state keeps no IPv6 side in its
  snapshot and prints the warning line. The form with a vrf, `show ipv6 interface brief vrf X`, is
  not used: on 26.02.1 it was refused (`% Invalid input detected at '^' marker.`) on two virtual
  routers. Not seen: an interface name of 23 characters or more (read as written, the
  state after one space or more), an `anycast` or `eui-64` mark in the list, and an address with
  words after it (`, subnet is ...` in the maker's pages, `[TEN]` or `[DUP]`), which is refused as a
  line Bogolang does not read, so the IPv6 side is not read.
- **The IPv6 addresses of a Junos interface** (`ipv6_address` in a snapshot, version 0.4.0): seen
  on one virtual switch of one release (Junos 26.2), link-local and site-local `fec0::` addresses
  of logical units only. An `inet6` value that is not an IPv6 address makes the IPv6 side not read.
- **A VRF on a device** (`routes(d, vrf=...)`, `vrfs(d)`, `snapshot(d, vrfs=...)`) is proven
  read only on IOS-XE 16.6, 16.9 and 17.3 (above): the list, the proof line, the empty VRF,
  the unknown name, a name in other letters (16.6 only), and a snapshot with VRFs and its file.
  Not proven: IOS (not IOS-XE); a VRF with IPv6 only beyond the virtual lab of 0.4.0 (the IPv6 part below), or `<not set>`
  in the protocols column of `show vrf`; what IOS and IOS-XE `show vrf` print on a device with no VRF (nothing, or the
  header only, both read as `[]`, from memory); a VRF that is down; a snapshot that fails in
  the middle of its VRF reads; `compare` of VRF tables around a real change. The only NX-OS
  device met is a Fibre Channel switch, which refuses `show vrf` and `show ip route vrf NAME`:
  there only the refusals are proven (`vrfs(d)` says the device refused, `routes(d,
  vrf=NAME)` is a `VrfError`), and `routes(d, vrf="all")` was refused before anything was
  sent. For an Ethernet switch on NX-OS, from memory: the header `IP Route Table for VRF
  "NAME"`; the words for an unknown VRF (the proof does not depend on them); that `show vrf`
  always lists `default` and `management` (if a real NX-OS does not list `default`, `vrfs(d)`
  fails there with a `ValueError`; a device read settles it), and that a VRF there has an IPv4
  table with no address family configured; whether NX-OS prints the header of a VRF whose
  state is Down (if it does not, reading that VRF is a `VrfError`); that a VRF name is
  case-sensitive there (if a device prints the stored case of a name typed in another case,
  the sentence "a vrf name is case-sensitive" is wrong there, but the error is still safe);
  the shape of the answer to `show ip route vrf all` (one header per VRF); and that NX-OS
  takes `all` as its keyword, while whether it takes `ALL` or `All` so is not known (another
  case is sent, and an answer with the headers of other VRFs is refused after the read). The
  sentence for a refused VRF command (`... refused '...': .... The table of the vrf '...' could
  not be read.`) has not met a device; the NX-OS refusal it answers was seen. On nxos, an answer
  that opens with a refusal line and then holds a table is not read: the `ValueError` of a layout
  that cannot read the answer. On ios and iosxe the table is given, with the warning line. No
  device was seen to answer so.
- **The IPv6 routes of Junos** (`routes(d)`, `routes(d, vrf=...)`, version 0.4.0). The table
  `inet6.0` was seen in the global answer of one virtual switch of one release (Junos 26.2), holding
  two routes of the device's own: a link-local `/128` of kind `Local` and `ff02::2/128` of kind
  `MultiRecv`. No other IPv6 route kind was seen, and no global answer without `inet6.0`: such an
  answer is read as "IPv6 not read". The `table NAME.inet6.0` forms are seen on one virtual
  release: a readable table, the answer with no table and no error of an instance that has no IPv6
  table (read as no IPv6 row), and the error of an instance that does not exist. Every other answer
  (another table, an error for an instance the IPv4 table proved, an answer that is not XML) gives
  "IPv6 not read".
- **A VRF on Junos** (a routing instance) is proven read only on one virtual switch,
  vJunos-switch on Junos 26.2 (above): the list, the proof of the table, the errors, a snapshot
  with instances and its file, and the `--save-replay` warning. No Junos hardware, no other
  release. Seen there only: that `table NAME.inet.0`
  matches in any letter case and by the start of the name (the proof does not depend on it; the
  hint "Junos matched the name in other letters" does); an empty answer for an instance with no
  IPv4 table, and an error (`No routing tables matching specification`) for a name with no
  instance and for `master` (the proof does not depend on the words); that `show route
  instance` always lists `master`. The empty answer was seen on Junos's own instances only
  (`mgmt_junos` and a private one), not on a user instance with no `family inet`. Not made: an
  unknown name answered with `<xnm:error>` on another release (there the error stays the
  `RuntimeError` of 0.2.0, which `except RuntimeError` catches and `except VrfError` does not);
  an instance of type `vrf` with a route distinguisher and route targets (only `virtual-router`
  and the `forwarding` instances Junos makes itself); an instance with IPv6 only beyond the
  virtual lab of 0.4.0 (the IPv6 part below); an instance whose table holds no route at all (an interface with
  no link kept its Local route): if Junos then drops the table, `routes` says the instance may
  hold no route now, and `vrfs(d)` stops listing it, so a snapshot taken with `vrfs=vrfs(d)`
  after such a loss shows the instance as read before only; `mgmt_junos` with
  `management-instance` set (it would be listed). Logical systems are not in scope and not
  tried: a login that lands in one may list its master instance under another name, and
  `vrfs(d)` then says "Read it again" each time (the safe side).
- **SNMP version 2c** has not been tried on a device.
- **SNMP over IPv6** has not met a real agent. Only the choice of the IPv6 transport was checked,
  with no packet sent.
- **A host name with addresses of both families** was tried with made-up answers of the system
  only: `tcping` of such a name was never run on Linux, nor to a real host, and the refusal of
  `ping(source=...)` of the other family was run on Windows only, by the tests.
- **The configuration object and the audit rules:** the object read 86 real backup files with
  no error, and five audit rules ran over the 78 IOS and IOS-XE devices among them. The other
  tests use configurations written for them. Watch for a banner whose text holds its own end
  mark, long VLAN lists wrapped over several lines, and the layouts of ASA and NX-OS. Since
  version 0.3.0 an ASA `banner` line is read as one line. This rests on the maker's page and on
  four configuration copies, and was seen on one ASA 9.12, read only, on 7 December 2026: each
  of its 6 banner lines was read as one line, and every object and object-group head after them
  was seen. A configuration nested more than about 1 700 levels deep is read, but a `Section`
  of it cannot be pickled, and `copy.deepcopy` of a `Section` fails past about 125 levels, as
  before 0.3.0.
- **Object groups in the access-list test** (version 0.3.0, IOS and IOS-XE). The forms were
  taken from three real configuration copies; no packet was ever sent through a list with
  groups on a device to check an answer. Known only from the maker's published syntax: the
  network members `range`, `any`, `A /len` and `A/len`, nesting deeper than two levels, and
  what a device does with an empty group (refused here); a lone address as a member (refused
  here); the service members `ip`, `icmp`, `icmp KIND`, a protocol by name or number, `source`
  port tests, `lt`, `gt`, `neq` and a group inside a service group; a member `0` (refused
  here), and what a device stores for the protocol `0` in a plain line, and what it matches
  (such a line is refused here when its addresses match or cannot be read); a port test right
  after a network group; the letter case of group names on a device (compared letter for letter
  here); and what IOS-XE 16 and 17 accept beyond the published IOS 15.2 page (IPv6 members,
  `v6-network` groups).
  Read only on one IOS-XE 17.3 device (6 December 2026, above): network groups whose members are
  `host A` and `group-object NAME`, nested two deep, gave the answers worked out by hand. Not met
  there: a member with a mask, any form listed here, and a service group.
  A program whose own calls are already very deep, within about 120 calls of Python's recursion
  limit, may get the refusal "nested too deep" for a chain the test would otherwise follow. Closer
  than about 10 calls, Python's own error comes from the program's side, as for any program that deep.
- **IPv6 lists in the access-list test** (version 0.3.0, IOS and IOS-XE). No IPv6 list of a real
  network was read but one line, `permit ipv6 any FF02::/124`, and no IPv6 packet was ever sent
  through a list on a device to check an answer. Every form below comes from the maker's
  published pages: the entries `permit` and `deny` with `ipv6`, `tcp`, `udp`, `icmp`, `sctp`,
  `ahp`, `esp`, `pcp` and numbers; 6, 17 and 58 read as `tcp`, `udp` and `icmp`, and 1 as another
  protocol (inferred from the meaning of the field); `icmp` meaning ICMP for IPv6 (inferred);
  `any`, `host X` and `X/len`, upper case and the full form a device writes, an IPv4-mapped or
  dotted address in a line or a question, read as 128 bits; the port names of IOS for IPv6,
  taken from the IPv4 table; `sequence N` written first in the running configuration, and the
  number of an entry written with none (the number above plus 10), both read from one published
  example; a list whose numbers do not go up is refused, never put in order; the end of the
  list: the neighbour discovery rules `nd-na` and `nd-ns` (refused for `icmp` and for a question
  with no protocol, so not needed for an answer; also the command that removes them), and the
  deny for `tcp` and `udp` on every platform; what a device does with an empty IPv6 list
  (refused here); a prefix with bits set after its length (refused here); the words refused by
  name: extension headers as the protocol (`ahp` and 51 among them), `hbh`, `routing`,
  `routing-type`, `mobility`, `mobility-type`, `dest-option-type`, `fragments`, `flow-label`,
  `dscp`, `undetermined-transport`, `auth`, `reflect`, `evaluate`, `time-range`, the TCP flags,
  `established` and object groups; and that a TCP or UDP question means the upper-layer protocol
  of the packet, which the device finds past any extension header (a question names traffic in
  clear; traffic inside ESP is ESP to the device).
- **ASA lists in the access-list test** (version 0.3.0). One ASA 9.12 was read once, read only,
  on 7 December 2026: its five lists (four extended, one standard) were read with no error, the
  four extended lists answered and the standard list was refused with its sentence. No answer
  was checked by hand, and no packet was ever sent through an ASA list to check an answer.
  Every form comes from two configuration copies of
  one release (9.12) and from the maker's pages for 9.20 and 9.23; that those pages describe 9.12
  in the points used is inferred. Not on the pages read, so refused where it would make an answer:
  a mask that is not a network mask and an address with bits outside its mask; the forms before
  8.3 and 9.0; an entry with no kind word; a list with no active line. A group of ports in the
  place of the source port is refused too: the pages speak of it and disagree. Not on the pages
  read, and taken: the eight level names after `log`, letter for letter, beside the digits 0 to 7;
  that `log` changes nothing of the match (inferred). `host A6` in a line is out for an IPv4
  question, by its family. The port names follow the maker's table of port names with its protocol
  columns; another page of the maker lists some names under other protocols (such as `syslog`
  under TCP and UDP), so a device may save `port-object eq syslog` in a `tcp-udp` group, which the
  test refuses. Also only from the pages: a group of ports nested in one of another protocol
  (refused), an object written in a second block that holds only its NAT line, protocol groups in
  the place of the protocol, and an object with no body (refused). A flow whose real address is
  IPv6 (NAT64 and the like) cannot be asked. What a line does once NAT, the security levels,
  inspection and the state table act is not known: the test reads the list alone.
- **NX-OS lists in the access-list test** (version 0.3.0). Every form comes from the maker's pages
  only: the Nexus 9000 guides (6.x, 9.3, 10.6) and the Nexus 7000 guide and command reference. No
  NX-OS configuration copy that holds an IP list was at hand, no device that holds one was asked
  (an NX-OS 6.2 Fibre Channel switch read on 7 December 2026 held none), and no packet
  was ever sent through an NX-OS list to check an answer. Other Nexus families (3000, 5000, 6000
  and others) share the platform word `nxos`, but no page of theirs was read. The MDS one-line
  form is refused. Protocol numbers are read as the Internet standards define the protocol field;
  no NX-OS page says which protocol a number stands for, nor what words a number line takes. A
  wildcard with holes is read from the Nexus 9000 guides (the Nexus 7000 guide read is silent);
  an address with bits set under the ones of its wildcard is refused, since no Nexus page says
  what it means. On an IPv6 list the pages can be read two ways on ICMPv6 neighbour
  solicitations and advertisements, so the test answers `tcp` and `udp` questions only and
  refuses `icmp` and `ip`. That the running configuration writes wildcards, port names and
  protocol numbers as typed is not known; nor is the meaning of IPv6 wildcards on models that do
  not take them. Whether two groups or two lists of one name can exist, and whether a remark uses
  up a sequence number, were not found: refused where they matter. `Verdict.number` counts the
  lines of `Acl.lines`, a `fragments permit-all` line and a kept remark included; it is not the
  sequence number of the entry.
- **Where a list is applied** (version 0.3.0, `Acl.applied` and `Acl.other_uses`). Four devices
  were read once, read only, on 7 December 2026 (see the trials above): an ASA 9.12 applied lists
  by `access-group NAME in interface W` only (3 lines, all found) and named one in a
  `split-tunnel-network-list` line (an other use); the IOS-XE, NX-OS and Junos devices applied
  none. So no IOS-XE, NX-OS or Junos apply form was met on a device, and no IOS device was read.
  The IOS and IOS-XE forms seen in configuration copies are only `ip access-group NAME|N
  in|out` under VLAN, GigabitEthernet and Tunnel interfaces, and `access-class NAME in|out` under
  `line vty N N`; the ASA form seen is only `access-group NAME in interface W`. Every other
  applied form (`ipv6 traffic-filter`, `ipv6 access-class`, `vrf-also`, sub-interfaces, port
  channels, the other `access-group` forms of the ASA, all of NX-OS, all of Junos) is read from
  the makers' pages only. `access-class NAME` with a name on IOS rests on 8 lines of the copies:
  the page read prints a number only, and another page says a vty uses only numbered lists.
  `access-class` under a line other than `line vty` on IOS is an other use, because the page
  speaks of a vty only; what a device does with it is not known. No NX-OS copy and no Junos copy
  applies a list, and the lab Junos switch holds no applied filter. Each word that takes a list
  number is printed on a page; over 78 IOS copies the number rule finds the 9 uses and no other
  line. The NX-OS, ASA and Junos words, `traffic-filter` on IOS and the rule for several numbers
  after `match ip address` have no copy behind them; whether ASA and NX-OS take several numbers
  there was not looked for, so that rule is for IOS only. For a list whose name is a number, on
  every platform, a use is shown only where the number follows such a word (the misses and the
  noise listed on [the page](planning-routes-acl.md#where-a-list-is-applied)). Not known: whether a
  device writes `ip access-group N` with no direction; whether it writes brackets in a Junos set
  line (`input-list [ F G ]`, read as an other use) or a plain Junos filter name in quotes
  (`input "F";` does not name `F`); where a macro is called and which ports an NX-OS range typed
  by hand covers; what a device takes from outside the text (RADIUS downloadable lists, the result
  of `per-user-override`, Junos `apply-groups` and `interface-range` unless read with
  inheritance, IOS-XE interface templates); whether a list name shared with another object changes
  how a device reads a line; what a device does with a line one level further in under a single
  line (the copies hold no applying line deeper than one level). That a Junos interface range or
  interface set never gives a path of nine words with `unit` third is read from the forms of the
  pages. An IPv6 list on IOS whose name is a number is read (the page says a device refuses such a
  name). A run over 82 real copies of two platforms counted the uses by form, place, head and
  direction, and found the forms an earlier count of the copies had found: it proves that the
  reader runs on whole real files, not that a device applies what it finds.
- **The IPv6 lines of the configuration object** (`InterfaceConfig.ipv6_addresses`,
  `ipv6_link_local`, `ipv6_other`, version 0.4.0). Seen on one virtual router image of one release
  (IOS XE 26.02.1): `ipv6 address A/L`, `ipv6 address A link-local`, `ipv6 address P/L eui-64` and
  `ipv6 enable`. The forms `anycast`, `autoconfig`, `dhcp`, a general prefix and an ASA `standby`
  were never seen and are kept as text in `ipv6_other`. The NX-OS and ASA IPv6 forms but `ipv6
  address A/L`, and the NX-OS `ipv6 link-local` line, are not known. On Junos no `family inet6
  address` line was seen in a configuration; only `family inet6 dhcpv6-client` lines, which are
  not kept.
- **IPv6 filters on Junos** (version 0.3.0, `firewall family inet6`). No packet was ever sent
  through an inet6 filter on a device to check an answer. One small test filter was written on
  one virtual switch, vJunos-switch on Junos 26.2R1.7, on no interface: it shows what the device
  accepts and stores, never what it matches. No Junos hardware, no MX, SRX or QFX, no other
  release; the condition words refused by name are the help list of that one release. Not seen:
  what `next-header` and `payload-protocol` match when a packet carries extension headers (a
  question means a packet with none); `payload-protocol` matching (read from the maker's pages,
  accepted by the lab switch); which protocol the name `icmp` matches in an inet6 filter (the lab
  switch accepts it beside `icmp6`; the test refuses an ICMP question there and passes the term
  over for TCP and UDP; the number 1 is read as another protocol); the source list made of
  `source-address` and `source-prefix-list` together, and the same for the destination and for
  `address` with `prefix-list`, judged as one longest-prefix list (the rule of family inet, kept);
  the end of a filter for neighbour discovery (refused); a prefix with bits set after its length,
  which the lab switch keeps as typed (refused); a prefix list with IPv4 and IPv6 prefixes,
  which the lab switch accepts (refused); a condition whose values are all `except`, which never
  matches (for prefix lists not read on a maker page); and the port names of Junos, taken from
  the table for family inet.
  On 6 December 2026, read only, the test filter was read live from that one switch with the
  built code: `acl()` found it in the configuration, in the set form and in braces, and its
  answers to the questions of the contract (`DESIGN.md` 90.52) agreed with the contract, live, on
  the saved answer and on the saved files (one expected sentence, worked out on a configuration
  with no IPv4 filter, held for that kind of configuration only; the test was right). So the forms the device stores are the forms the test
  reads and accepts. No packet was judged: the filter was on no interface, then removed.
- **`protocol 0` in a Junos filter of family inet** (version 0.4.0), and `protocol hop-by-hop`,
  the name of number 0. What the device makes of them is not known: no maker's page read for it,
  no device. The test stops with `AclError` when such a term is reached and its addresses match
  the question; before 0.4.0 it read them as another protocol. Other ways of writing a number
  (`00`, `000`, `06`, `256`, a digit of another script) are still read as another protocol, as in
  0.3.0. A text written by hand could hold them; one lab release refused `protocol 06` at `set`.
- **The fourteen examples** run on saved answers, or contact nothing. Five contact nothing.
  Eight have saved answers written by hand. The fourteenth, `dual_stack`, has the answers of a
  virtual IOS-XE router and a virtual Junos switch, one release each, with one IPv6 route taken out
  by hand for the second snapshot; it never ran against a device. Programs in the class form have
  run against devices in the trial of 0.1.1 above.

## Changes

- **`revert_after`**: the device timer commands were accepted by one release of IOS-XE, 17.3.
  On classic IOS 15.2(7)E4 they were accepted too, but the timer is **not proven safe** there (next
  point). Check them on the release of your device before you trust them. Each use saves one file in
  the configuration archive of the device.
- **`revert_after` on classic IOS: do not rely on it for now.** Tried on 30 December 2026 with version
  0.4.0 on one Catalyst 3560-CX on IOS 15.2(7)E4, with a configuration archive set up for the trial.
  - A timer of 5 minutes, confirmed: seen twice. The switch took `configure confirm`, and the port was
    as before at the end.
  - A timer of 2 minutes, with a program that died after the apply lines: seen once. The switch
    warned one minute before, began its rollback on time, and the description was gone. The running
    configuration was the same, line for line, as the backup taken before the change. But the rollback did
    not end: twelve minutes later the switch still held the configuration lock and still listed the timer.
    `clear configuration lock` freed the lock, and `configure confirm` then took the timer off the list.
  - The cause is not known. The switch reported one difference between its saved file and its running
    configuration, the login banner, though the banner stood in the running configuration. That
    the banner is the cause is a suspicion, not a finding.
  - Not tried on classic IOS: a session lost while a timer runs, the refusal of the timer on a switch with no
    configuration archive, a second switch, another release. That nobody could enter configuration mode
    while the lock was held is inferred.
- **The guard against the device's timer on IOS and IOS-XE** (version 0.3.0): tried in the tests
  only, with a false clock. It reads no state of the timer from the device and works from the time
  alone: a timer that another session had already started, or a device clock that runs at another
  pace, is not seen. The margin of 30 seconds is a choice, the same as on Junos, not a measure.
  The time counted is the larger of the steady clock and the wall clock, so that a computer that
  sleeps during a change does not hide time; a sleep was tried with false clocks only. After the
  session had to find its prompt again, the time is read again before the line is written.
- **The answer of `configure confirm`** (version 0.3.0). The confirmation counts as taken only when
  the device answers nothing, log messages apart, or an answer known to mean so. On IOS-XE 17.3,
  with version 0.3.0, the device answered nothing, and a read of its timer about ten seconds later
  showed none pending. A switch on IOS 15.2(7)E4, with version 0.4.0, answered nothing either. No
  answer with words is known, and no other release was read. Any other words stop the change with a message that
  says the device may have taken it.
- **A line that leaves configuration mode** (version 0.3.0), such as `end` or `exit` at the top,
  among the `apply` or `rollback` lines: Bogolang reads the prompt after each line and stops that
  part there. Tried in the tests only, on a false device. A prompt with a part in brackets counts
  as inside configuration mode, so the places where the prompt does not hold the word `config`
  (`R1(dhcp-config)#`, `R1(ca-trustpoint)#`, `R1(cfg-crypto-trans)#`, `R1(cfg-call-home)#`,
  `R1(conf-ssh-pubkey)#`, on NX-OS `switch(config-vsan-db)#`, on an ASA `fw1(config-pmap-c)#`) do
  not stop a change. These forms come from the makers' guides; none was read on a device.
- **A prompt with a bracket that is not a mode of configuration** (version 0.3.0): NX-OS
  maintenance mode `switch(maint-mode)#`, the console of a standby supervisor `switch(standby)#`,
  the IOS Tcl shell `R1(tcl)#`. Bogolang reads any bracket as "inside configuration mode". On such
  a prompt the entry into configuration mode fails its own checks and nothing is changed, or a line
  is refused and the rollback lines are sent. That is safe, but a change cannot succeed there:
  leave that mode first. These forms come from the makers' guides; none was seen on a device.
- A change on an ASA 9.12, on a port that was shut down and held no configuration, with no
  timer (an ASA has none): add, verify and remove; a false `verify` line (the rollback lines
  were sent); a line the firewall refused (the rollback lines were sent). The log of the
  firewall showed the apply and rollback lines and nothing else in configuration mode.
- A change on a Fibre Channel switch on NX-OS 6.2, on a port that was shut down, with no
  timer: add, verify and remove; a false `verify` line; a line the switch refused
  (`% Invalid command`, now a mark of a refusal). The rollback lines were sent each time
  they had to be.
- A change on classic IOS (version 0.4.0), on one Catalyst 3560-CX on IOS 15.2(7)E4: a description
  on a port with an empty configuration and nothing connected, and a test VLAN, with no timer (the
  timer: above). The port configuration was the same before and after each case, but for the lost session. Seen:
  - add, verify and remove;
  - a false `verify` line (the rollback lines were sent);
  - a line the switch refused, `% Invalid input detected at '^' marker.` (the rollback lines were
    sent);
  - one Ctrl+C, sent by a program while a `verify` line of the program waited, after the apply lines
    went in (the rollback lines were sent, one sentence said so, and the program ended with code 130);
  - a lost session: the connection was cut from the PC after the apply lines went in, outside
    configuration mode. Bogolang said that the verify line could not be read, that THE ROLLBACK
    COULD NOT BE SENT and that no timer was set. `rolled_back` was false. The description stayed
    on the port until a second change, on a new session, removed it;
  - a VLAN made, named and added to the allowed list of the port, then taken away, in four changes;
  - the same VLAN with a false `verify` line (the rollback lines were sent, and the VLAN was gone).

  The VLAN table was the same before and after. Limits of the VLAN trial: the port was not a working
  trunk; the VLAN number was used nowhere; the switch was VTP transparent; the VLAN stood less than half
  a minute each time, also on the uplink trunk, which allows all VLANs. Making and removing a VLAN
  writes `vlan.dat` in flash, also when nothing is saved. The example `change_vlan` as it stands,
  with an uplink trunk and `show interfaces trunk`, was not run on a device. The two tests of its
  `verify` lines were tried on the same day, read-only, on the answers of the same switch: they found a VLAN by its
  number and name, and read the list `1-4094` of a trunk. A list that goes on over several lines
  was not seen on a device: it is tried in the tests of the example only.

  Not seen on classic IOS: another release, a change other than these two.
- Not seen for real: Ctrl+C during a change on another platform than classic IOS, or at another
  moment than the one above; a change on an Ethernet switch on NX-OS; a change on another
  release than IOS 15.2(7)E4, IOS-XE 17.3 and 03.06, ASA 9.12, NX-OS 6.2 and virtual Junos 26.2.
- **The lines of a change sent one at a time** (version 0.3.0), the answers sorted in three
  kinds, and the run record with its column `said`: proven on IOS-XE 17.3 and on NX-OS 6.2 on a
  Fibre Channel switch (above), with plain answers, refusals and the timer entry; on an ASA 9.12
  and on IOS 15.2(7)E4 with plain answers and a refusal, and on the second also the timer entry. Not proven: other releases; the marks below whose source is not `seen`
  ([changes.md](changes.md#what-the-device-answers)). The trial met no log message during a
  change, no output in pieces, no prompt drawn again, no text before a line, no line cut short,
  no cancel key, no timer guard that fired and no Ctrl+C: those are proven on false devices only, but
  for the one Ctrl+C on classic IOS above.
  No change went over a console port, serial or telnet. The run record does not hold a plain
  `configure terminal` or `end` that went well, so the device's words at those two lines were
  not read.
- **Tried in the tests only** (version 0.3.0): a `configure confirm` the device does not take,
  and a device that refuses to open configuration mode. The words a real device prints in the
  two cases were not read.
- **Tried in the tests only** (version 0.3.0): the prompt that shows the top of configuration
  mode, read after `configure terminal` (a name then `(config)#`, from the makers' guides; the
  forms were not read on a real device); a rollback that sends no `configure terminal` when a
  refused `end` left the device at the top of configuration mode; an entry into
  configuration mode that fails or is stopped, with no rollback after it; a refused `end`, and a
  session lost at `end`. No real device refused `end` in a trial. Not seen either: what IOS, ASA
  and NX-OS answer to `configure terminal` inside configuration mode. Bogolang takes it to be
  refused there, as IOS is believed to do.
- **Ctrl+C during `configure confirm`, and a second Ctrl+C during the rollback** (version
  0.3.0): tried in the tests only. Not proven on a device. A stop after `configure confirm` was
  written says the device may have taken it; a stop before it was written says the timer runs.
  After a stop during the rollback, or a second stop before the rollback started, nothing more
  is written on the session, not even when it is closed.
- **The cancel key after a line cut short** (version 0.3.0). After a time-out or a Ctrl+C in the
  middle of a line, or of a `show` of a `verify` line, Bogolang sends Ctrl+C to find the prompt
  again before the next line, on IOS, IOS-XE, ASA and NX-OS only. On another platform a read cut
  short leaves the session as it was, and on Junos a `verify` read cut short is not settled
  before the rollback (not examined). Never an empty line, which
  would say yes to a question such as `[confirm]`. Not proven on a device: what each platform
  prints for the cancel key at a question and at a plain prompt, and that IOS leaves
  configuration mode with it. A device that prints no prompt for it ends the wait after 10
  seconds with an error, and nothing more is sent on that session: a rollback not yet sent is
  then reported as THE ROLLBACK COULD NOT BE SENT, or as THE ROLLBACK WAS NOT COMPLETED with the
  count of the rollback lines sent when some had gone. This holds through the close of the session
  too. When the prompt was lost, or a line is still cut short at the end, Bogolang writes
  nothing more, not even the empty line, `end` and `exit` the SSH package writes when it
  closes a session: only the connection is closed. A Ctrl+C while Bogolang looks for the prompt
  is a stop like any other: during the apply lines the rollback follows, starting with the
  cancel key again; during the rollback nothing more is written. A Ctrl+C during the SSH
  package's own close, after a change that failed, writes the sentence of the failure first, then
  the stop goes on, and the connection is closed. Tried in the tests only, through the SSH
  package's own close, on a false device.
- A stop while a change ends on `ios`, `iosxe`, `nxos` and `asa` was tried on false devices
  only. What a device does with configuration mode when the connection drops in it was not seen.
  Over a console port the device may stay in configuration mode: type `end` there.
- A Ctrl+C in the first instructions of the end of a `change` block gives no sentence, and sends
  no rollback. Without `as NAME` nothing says so. It is not safe in every case: with no timer
  the lines stay. A second Ctrl+C in the few instructions that handle such a first one is lost
  the same way. A Ctrl+C at the instant when the error of a failed change leaves the block can
  take its sentence away: the lines and the state are right, and `why` holds the sentence for a
  program that wrote `as NAME`.
- When a line was refused or a `verify` line was not true, and a Ctrl+C then lands on the first
  instruction of the end of the block, no sentence is written and the session stays open, also with
  `as NAME`. The state is right. Two Ctrl+C in these instructions after an error of the program can leave
  `applied` with no word, in a few places also with `as NAME`. An `exit` that Bogolang sent can miss in
  the run record after a Ctrl+C. When the program put an object of its own in place of the error output,
  a Ctrl+C can write the sentence twice (inferred).
- Bogolang does not remember a device's timer that still runs on `ios` and `iosxe`, as it does
  on `junos`. A new change made before that timer ends may be taken back by it.
- How late a device goes back after its own timer was not measured on `ios` and `iosxe`. The
  time in the sentence holds 120 seconds of spare for it, which is a choice.
- A session to a device at an IPv6 address has never met a device. On `nxos` and `asa` the stops
  were not tried one by one over IPv6.
- **The answer of a line begins at its echo** (version 0.3.0). A log message and the prompt drawn
  again between two lines (IOS with `logging synchronous`) do not end the wait for the next line.
  A line the device draws again after a log message is part of the echo, not an answer. The wait
  ends after 120 seconds even when log messages keep coming. Tried in the tests only, through the
  SSH package's own reading, on a false device. Text other than a log message printed before
  the echo is kept and shown as a warning; a refusal mark in it stops the change and the rollback
  follows, but before the entry into configuration mode and in a `verify` read. A piece of the line printed before
  a log message, then the whole line drawn again, is taken for the echo. Not proven on a device:
  that IOS draws the line again in this form, or echoes a line in pieces; such text before the
  echo on a real device; that a device draws its prompt again after the echo of a line, so that
  its refusal arrives before the next line; a device that does not echo a line would end each line
  in a time-out; none is known.
- **`end` checked by its prompt** (version 0.3.0). After the apply lines, an `end` after which the
  prompt still shows configuration mode counts as refused, and the rollback follows. Tried in the
  tests only. Not seen on a device: an `end` that leaves a device in configuration mode without a
  refusal.
- **`configure confirm` and the `verify` reads of a change wait for the prompt after their echo**
  (version 0.3.0), on IOS, IOS-XE, ASA and NX-OS. Bogolang writes nothing but the line, and a log
  message such as `%SYS-5-CONFIG_I` printed just after `end` is never taken for the prompt. A
  `verify` read waits for the exact prompt the device showed last, so a row of a `show` that only
  looks like a prompt does not end it; a row that is exactly that prompt ends it early when the
  rest of the output comes later than the quiet below. Tried in the
  tests only, through the SSH package's own reading, on a false device. A read outside a change
  is as before, but on ASA (next point).
- **Every read on ASA waits for the prompt after its echo** (version 0.3.0). The SSH package's ASA
  driver, as Bogolang opens it, does not wait for the echo, and a prompt left over from its search
  for the prompt could end a read with nothing in it. This was seen once on an ASA 9.12, on the
  first read of a session. Now each read on ASA ends at the prompt after its echo, then the quiet
  below: about 1 second more per read. Seen on the same ASA 9.12 since: five reads in five new
  sessions, each full, each about 1.1 seconds (0.10 to 0.15 before). Not proven on a device: the
  left-over prompt itself was not captured in a session log (inferred from the package's code,
  reproduced on a false device with late answers). A row of an answer that is
  exactly the prompt, alone on its row, is dropped with the empty rows after it (rare; before, the
  answer was cut at that row). On a `netmiko:` platform whose driver does not wait for the echo
  (for example `netmiko:hp_comware`, `netmiko:nokia_sros`), the older fault stays: a prompt left
  over from before can make a read come back empty.
- **The quiet after a prompt** (version 0.3.0). On IOS, IOS-XE, ASA and NX-OS each line and each
  `verify` read of a change ends at a prompt followed by 1 second with nothing more; what comes
  in that second is read too, up to the next prompt: before the wait ends, the channel is read
  once more, so text of the last moment of the second is not missed. Empty rows and log messages
  may follow the prompt, in any order. The value is a choice, half the SSH
  package's own 2 seconds. On IOS-XE 17.3 and NX-OS 6.2 each line then took 1.03 to 1.44 seconds
  and each `verify` read 1.1 to 1.6 seconds. Outside a change, short reads took 0.10 to 0.16
  seconds on the Catalyst, and the same read as the `verify` took 0.64 to 0.75 seconds on the
  Fibre Channel switch. That no answer came later than the quiet was not tested. Text later than the quiet is text
  before the next line; after the last line of a change it is not read, so a late refusal of
  `configure confirm` would not be seen. Log messages, a prompt drawn again and the line drawn
  again do not start the quiet again; a piece of a log message keeps the wait open until the
  rest comes. Each read is judged on the whole of what was read, however the device cut it into
  pieces. Not proven on a device: the quiet time itself; that a device draws its prompt again
  after an echo; how a device cuts a log message into pieces, on a console port and over SSH; a
  port that flaps during a change; a late echo of the cancel key (`^C`) before the next line; an
  empty row before a log message. Tried in the tests only, on a false device placed below the SSH
  package (its own reading runs, line feeds joined as on a real session), with a false clock. The
  serial and telnet reads of the package are not tried that way.
- **How long `configure confirm` takes** (version 0.3.0). Bogolang waits 120 seconds for its
  answer, as for a line of a change, and says a time-out as not known: the device may have
  taken it. Not measured on a device.
- **Nothing after an entry into configuration mode that fails or is stopped** (version 0.3.0).
  No `end` and no cancel key follow it; nothing is written on the session, not even when it is
  closed. Tried in the tests only, through the SSH package's own close, on a false device.
- **A line the device answers with a question** (`[confirm]`, `[yes/no]`) is not answered:
  Bogolang waits 120 seconds, counts the session as failed, and sends the rollback. Not tried
  on a device.
- **A line that opens a text with no prompt** (`crypto pki certificate chain`, a `banner` line
  whose closing mark is not on the same line) gets the same: 120 seconds, then the rollback. A
  banner line with its mark at both ends on IOS, IOS-XE and NX-OS, and a `banner` line on an
  ASA, are ordinary lines. For the ASA and NX-OS this rests on the maker's page; for IOS and
  IOS-XE on a summary of it only. No device was asked.
- On every platform but Junos the `apply` and `rollback` lines are sent with no test of their
  first word.
- On Junos: one release, on a virtual switch only. The 30 second guard, a lost session and
  Ctrl+C were tried in the tests only.
- The guard of a Junos change against the device's timer (version 0.4.0) was tried in the tests
  only, with false clocks. No device was seen going back by its timer while a change of
  Bogolang was still running. Not known, or inferred only:
  - that the device goes back while a live session holds `configure exclusive`, as Bogolang
    does during `verify`, over SSH; over NETCONF it was seen once (below);
  - what `rollback 0` and a `commit` do after a confirmed commit;
  - what the device does when its timer ends while a `commit` is on its way, the confirming one
    or that of the rollback. A rollback whose `commit` is answered after the timer's time is
    still called rolled back;
  - what becomes of the draft when the device refuses to empty it. On a session the program
    opened, the device may ask about uncommitted changes, and keep the lock;
  - whether the device asks about uncommitted changes when Bogolang leaves a plain `configure`
    and the draft is that of somebody else. In one trial with another login, on a virtual switch,
    the change ended as it must, so no question came (inferred). Bogolang answers no question;
  - a second change on the device while the timer of a failed one runs: by the maker's page its
    commit confirms the first. This was seen over NETCONF, not over SSH.
- Seen on one virtual Junos switch of one release, with changes sent over NETCONF and not by a
  `change` block:
  - The switch took the change back by its own timer, five times, 4 to 17 seconds after the time,
    and never when the session ended. Another device may go back sooner or later than that.
  - One of the five times a live session held the lock. The switch took the lock away and went back
    6 seconds after the time. That it does so while an ended session, which the device still
    keeps, holds the lock was not seen. Bogolang counts the time it names from the moment the
    failed change left the device. When the device keeps an ended session longer than that, the
    change can stay active after the time that the error gives, and a new change made after that
    session ended can keep it. So look at the device.
  - `rollback 1` then held the change that had failed. A commit that changed nothing kept a change
    that waited.
- **The `change` block of version 0.4.0 on Junos** was tried on 26 December 2026 on one virtual switch
  (26.2R1.7), over SSH and over NETCONF, from Windows over IPv4, with a login of class `super-user`: one
  description on an unused port, `revert_after 2min`, each case once. Seen on both ways: a good change
  confirmed, and a second one that took it away; a false `verify` line, rolled back; a refused line,
  with nothing left on the device and no entry in its list of commits. A rollback line that the device
  refused (over NETCONF) and rollback lines that changed nothing (over SSH, their `commit` not sent)
  left the change to the device's timer: it went back by itself after 130 and 131 seconds. While each
  of the two waited, a new change of the same program was refused, over SSH and over NETCONF, with no
  line sent. The configuration was the same before and after.
  - Not seen on a device: IPv6, over SSH or NETCONF; Junos on hardware; another release; two routing
    engines; a jump host; a login with fewer rights; Ctrl+C or a lost session during a change; an
    answer that never comes; a change that is late against its timer; a large configuration, a slow
    commit, a change of many lines; a new change let through once the time to wait is over; `rollback 0`
    refused with a real device (it was refused under `--replay` only).
  - Not seen over NETCONF: base 1.1; the lock or the draft of another engineer met by a `change` block;
    a check or a commit that the device refuses to a `change` block; a change that finds nothing to
    do, or that only moves things in a list; `insert` on two terms of a filter; a device that asks for
    a comment on each commit. In a draft, outside a `change` block, the switch refused `insert A
    before B` on two interfaces.
  - Over NETCONF the switch refused one check and one commit, each sent outside a `change` block, for
    one reason: a filter that does not exist. The refused commit had changed nothing. Other refusals
    can have another form. An answer that is not clearly good is never called done, and never called
    rolled back.
  - When its timer ended under the lock of a session, the switch took the lock away and told the session
    nothing. No `change` block has met this. What the device does then with the lines of a change, when
    the timer belongs to somebody else's change, is not known.
  - Whether a check over NETCONF confirms a change that waits, as `commit check` does by the maker's
    page, was not seen. Bogolang sends none while its own timer runs.
  - A change over NETCONF that finds nothing to do is called done. When the connection is lost just
    after that, Bogolang cannot tell whether the lock was still its own. It warns that the device did
    not release its configuration.
  - A rollback can change the order of a list. After an earlier trial on that switch the members of
    one VLAN list stood in another order. That the rollback sorted them is inferred.
- The two minutes that Bogolang adds to the time to wait after a failed change on Junos are a choice, not
  a measure. A commit line that still waits in a cut connection can reach the device later than that.
- The margin of 30 seconds is a choice, not a measure. No clock can see everything: where the
  steady clock stops during a sleep and the wall clock is then set back, the time of the sleep
  is hidden.
- The wait for an answer that a read of `verify` did not get was tried in the tests only. A
  prompt that the device draws again by itself, or a long pause inside the answer, can end it
  too early. What the error then says of the confirm or of the rollback can be wrong.
- Three behaviours of 2026-11-23 were tried in the tests only: a Junos session lost while
  `commit confirmed` is sent, the line of `neighbors` for an answer that cannot be read (with
  the `.failed` entry of `topology`), and the line of `inventory_api` for an unknown platform
  word.
- **The rules stop accidents. They are not a security wall.** The real limit is what the
  device account may do.

- **The rollback that goes on (version 0.3.0).** A refused `rollback` line no longer
  always stops the rollback on IOS, IOS-XE, ASA and NX-OS ([changes.md](changes.md#when-a-rollback-line-is-refused)).
  Tried on 2 December 2026 on three devices: a Catalyst 9300 on IOS-XE 17.3 (17.03.05), a Fibre
  Channel switch on NX-OS 6.2(33) and an ASA 9.12(4)30, on one unused port each, with a `verify`
  line false on purpose. Seen on all three: a refused `no` line under the interface, and the
  rollback going on to its sibling, which went in; a refused `interface` line of a port that does
  not exist, the line under it not sent, and the rest sent; a refused last line of a block, then
  Bogolang's own `exit` and the next block; your own indented `exit` closing a block, with every
  line taken and `rolled_back` true. On IOS-XE 17.3 also, with `revert_after 5min`: a refused
  first-level line that does not start with `no` stopped the rollback, no `configure confirm` was
  sent, and the device went back by itself within the 5 minutes. NX-OS answered the port that does
  not exist with `Invalid interface format at '^' marker.`, with no `%`; the mark `at '^' marker`
  made it a refusal. The record holds no prompt, so where the device stood is inferred from the
  lines Bogolang sent: after a refused line inside an interface it stayed in the interface, on all
  three (on NX-OS, for a word it does not know under a Fibre Channel port: it did not drop to the
  top); after a refused first-level line it stayed at the top; `exit` took it from the interface
  to the top. Still inferred from the makers' pages and from what is known of the IOS parser, and
  proven on false devices only: a line that runs in a place further out when the place it was sent
  in does not know it; a warning that does not enter a place; a refused line that moves the device
  to the top (on NX-OS this may still happen for other lines, or on an Ethernet switch); `exit` at
  the top and from two levels; nested places such as `router bgp` and `address-family`; `!` taken
  and moving nothing on NX-OS and the ASA (not tried); that no line starting with `no` or `default`
  opens a place.

- **What a change says and records (version 0.3.0).** Proven on false devices only:
  the sentences for a session that fails at `configure confirm`, at an apply line, at a Junos
  `commit` or at the rollback's `commit`; the entry with a timer refused by its prompt; the Junos
  sentences for a stop at a `commit`, at a rollback line, and while Bogolang leaves configuration
  mode; the record line of a `verify` read, the backup read and a Junos step cut by a stop; a
  backup read the device refuses, which stops the change. A session that fails exactly at a
  confirming line was never seen on a device.

- **The result of a change (version 0.3.0).** `change on ... as NAME`, `Change`,
  `ChangeLine` and `ChangeError.change` are proven on false devices and saved answers, and on one
  virtual Junos switch in the trial of 26 December 2026 (above), for the states `done`, `rolled back`,
  `not rolled back` and `not made`. No other platform was tried. They add nothing on the wire: every
  line, read and wait is that of the change without `as`. The `prompt` of each row was never printed at
  a trial; the next trial of a change can print it at no risk.

### The answers of a device to a change

Each mark that sorts an answer, with where it comes from: `seen` on a device, with its
release; `maker`, the maker's published pages; `quoted`, sessions of real devices quoted in
public lists and notes (some read only as the short quote a search shows); `kept from 0.2.0`,
the marks version 0.2.0 stopped a change on; `kept`, the list of 0.2.0 on Junos, not found in
the maker's pages; `chosen`, found in no page and taken as a refusal
because the device says the word. A mark is looked for at the start of a line of the answer,
after its spaces, letters as written, but where the table says otherwise.

| Platform | Mark | Kind | Source |
|---|---|---|---|
| IOS, IOS-XE, ASA, NX-OS | `at '^' marker`, anywhere in a line | Refusal | maker |
| IOS, IOS-XE, ASA, NX-OS | `% ` or `%`, then `Invalid input`, `Invalid command`, `Incomplete command`, `Ambiguous command`, `Unknown command` or `Unrecognized command`, anywhere in a line | Refusal | kept from 0.2.0 |
| IOS, IOS-XE | `% Invalid input` | Refusal | seen (IOS-XE 17.3), maker |
| IOS, IOS-XE | `% Incomplete command`, `% Ambiguous command` | Refusal | maker |
| IOS, IOS-XE | `%ERROR:`, `% Command failed` | Refusal | quoted |
| IOS, IOS-XE | `Command rejected`, `command rejected`, anywhere in a line | Refusal | quoted |
| IOS, IOS-XE | `Enter configuration commands, one per line.` | Information | seen (IOS-XE 17.3), maker |
| IOS, IOS-XE | `Rollback Confirmed Change:` | Information | seen (IOS-XE 17.3), quoted |
| IOS, IOS-XE | `Enter "configure confirm"` | Information | quoted |
| ASA | `ERROR:` | Refusal | maker |
| ASA | `WARNING:` | Warning | maker |
| ASA | `INFO:` | Information | maker |
| NX-OS | `% Invalid command` | Refusal | seen (NX-OS 6.2), maker |
| NX-OS | `% Permission denied`, `%Permission denied`, `Syntax error while parsing` | Refusal | maker and quoted |
| NX-OS | `ERROR:`, `Error:` | Refusal | chosen |
| NX-OS | `Warning:` | Warning | maker |
| NX-OS | `Enter configuration commands, one per line.` | Information | maker |
| Junos | `syntax error` | Refusal | maker |
| Junos | `error:` (any case) | Refusal | maker |
| Junos | `unknown command`, `missing argument` | Refusal | kept |
| Junos | `warning:` (any case) | Warning | maker |

Any other answer is a warning, but on Junos, where it is information. A log message of the
device (`%NAME-DIGIT-NAME:`) is set apart, when only a number, a date, an uptime, a time, the
name of a time zone right after the time (up to 8 characters, any case) and one host name stand
in front of it. The forms tried are in the table `LOG_FORMS` of
`tests/test_change_record_independent.py`; those marked `assumed` were not found in a maker's
page, and none was seen on a device with a long zone name. The table of marks is `MARKS` in
`bogolang/platforms.py`.

The echo of a long line is not proven on an ASA. Bogolang leaves the ASA's terminal width as it
is, so a line longer than the width may come back redrawn, starting with `$`. Bogolang takes such
a row for the echo when it is the end of the line, 10 characters at least. That an ASA redraws
the line so was read, not seen on a device.

Read on IOS-XE 17.3 with version 0.3.0: at `configure terminal revert timer N` the device
answered `Rollback Confirmed Change: Backing up current running config to` a file name, then
`Enter configuration commands, one per line.  End with CNTL/Z.`; at `configure confirm` it
answered nothing. Refused lines were answered `% Invalid input detected at '^' marker.` there and
`% Invalid command at '^' marker.` on NX-OS 6.2. Not found in any page, and so not proven until a
device is read: those words on other releases; the words of Junos at a commit
that warns and completes; a line that an ASA accepts while it prints `ERROR:`. The ASA of the trial of 0.1.1
answered `% Invalid input` to a refused line; its whole answer was not kept. That mark is a
refusal on an ASA, as it was in 0.2.0. With version 0.3.0 an ASA 9.12 answered a refused line
`ERROR: % Invalid input detected at '^' marker.`, which holds three refusal marks of the table. On Junos every step is read, the steps around the lines of
the change included: a device that answers `configure exclusive` with a line such as
`warning: uncommitted changes will be discarded on exit` gets it printed as a warning on every
change.

## Reach

Not proven, since each needs a real path:

- a trace over IPv6 beyond `::1`;
- a router that answers "cannot be reached";
- answers from another machine through the Windows firewall;
- a DSCP-marked ping on Windows on a PC other than the one it was tried on (it needs a raw
  socket, which Windows may refuse to an ordinary user);
- "do not fragment" on Windows beyond the fact that Windows accepts it (Windows does not say
  the limit of the path);
- the Linux installer step for the ping setting with a real person at the keyboard. It was
  tried with a tool typing the answers. The path where a container takes only the narrower
  value was not run as a whole.

## Logs, listeners and watching

- One device only has sent syslog messages and version 2c traps to a listener of Bogolang: one
  virtual Junos switch of one release, over IPv4, in a lab. The readers of this version were also
  run on its saved packets of both families (`tests/real_packets`). No device has sent a NetFlow
  or IPFIX record or an sFlow datagram to a listener of Bogolang. The other packets of the tests follow the published forms; real makers
  bend them.
- No device has sent a packet to a listener of Bogolang over IPv6. The same virtual Junos switch
  sent syslog and version 2c traps over IPv6 from its link-local address, to a capture program;
  the tests feed those saved packets to the listener with a zone added by hand (`%eth0`, `%12`).
  The form of the zone a live socket gives is from the documentation of the systems, not seen
  here. The socket that hears both families was tried on this computer only, at `127.0.0.1` and
  `::1`. A computer with IPv6 switched off was imitated in a test, never tried.
- No program has listened on port 514 or 162; the tests use high ports.
- Syslog over TCP: the same virtual Junos switch sent 2 509 messages over TCP, on both families, to a
  capture program, all framed by octet counting. The tests send its saved streams to a listener of
  Bogolang chunk by chunk, over a connection on `127.0.0.1` and `::1`; no device has sent a TCP stream
  to a listener of Bogolang over a real network. Framing by line end is built from RFC 6587 only, with
  no device packet behind it. The limits were tried on this computer only: 65 535 bytes at its real
  size; the limit of 500 connections and the 30 seconds for a message that has started only with
  values shortened in the tests, never at their real size. Syslog over TLS is not in 0.4.0.
- Version 3 traps: the same virtual Junos switch sent 54 version 3 traps, SHA-1 with AES-128, over IPv4
  and IPv6, to a capture program. In a private trial kept out of the repository, because a real packet
  could help to find its keys, the reader of Bogolang read those 54 packets: 54 of 54 verified and
  decrypted, and the 26 that have a version 2c twin gave the same `Trap` as the twin. The trial called
  the reader, not a listening socket: no device has sent a version 3 trap to a listener of Bogolang. The
  tests send traps built with the SNMP package to a listener on `127.0.0.1` and `::1`, and check the
  test vector of RFC 3414. No inform, no other kind of authentication or privacy, no second engine and
  no engine discovery was seen.
- The speed of NetFlow under a busy exporter is not measured.
- sFlow version 5: the same virtual Junos switch sent sFlow over IPv4 to a capture program. Its saved
  datagrams are read by the tests: 15 flow samples of unicast frames and 7 of broadcast frames give
  22 flows; one sampled ARP frame and the counter samples give none. They hold flow samples (0,1)
  with the records (0,1) and (0,1001), and counter samples (0,2), only. Every sampled frame entered
  the sampled port, and was addressed to the switch itself or broadcast. Seen in them: the input
  interface in format 0 (521), the output word 0 for unicast frames and in format 2 with the value
  0 for broadcast frames. Not proven: frames that pass through a switch to another host, samples
  taken as a frame leaves a port, sFlow over IPv6 (the switch never sent it), any other maker, and
  the speed under a busy switch. The expanded flow sample (0,3), the raw IPv4 and IPv6 header
  protocols (11 and 12), an interface word of format 1, the value `0x3FFFFFFF`, a length of 0 in the
  sampled IP header and the agent address of type 2 are read from the sFlow version 5 text only,
  with datagrams built by hand. Counter samples are skipped.
- `watch` drew on Windows Terminal, and Ctrl+C was pressed there at a real keyboard, on 27
  November 2026, with Bogolang 0.2.0 before the stop by Ctrl+C was made quiet: it printed two
  tracebacks, which is how the fault was found. The quiet end (one line, exit code 130) is
  proven on Windows by a test that sends the Ctrl+C event of the console, and by Ctrl+C pressed
  at a real keyboard with the released 0.2.0 on 28 November 2026, in Windows Terminal and in
  the classic Windows console; `watch` drew in both. In 0.2.0 a packed program on Linux got
  the stop twice and could lose the summary of a `watch`; this is corrected in 0.3.0. Since
  0.3.0 the tests also try: on Windows the Ctrl+C event of the console sent to a packed program
  and to `bogo test`; on Linux two signals 50 ms apart to a run and to the whole group of a
  packed program, at four moments of its start, a second stop 0.8 s after a first one that the
  program caught, and the signal during `bogo test`; and on both systems a stop that reaches
  the top of a command, a stop during `bogo pack` and during the download of `bogo upgrade`,
  each with no signal sent. On 28 December 2026 a program sent the Ctrl+C event of the console to
  the installed 0.4.0 on Windows, once during a `watch` and three times during a wait: one line and
  code 130 each time. The same day the owner pressed Ctrl+C once at his keyboard, in PowerShell, on
  the installed 0.4.0 during a program that waits: one line and code 130. Not proven: Ctrl+C at a
  real keyboard on the installed 0.3.0, on the installed 0.4.0 in the classic console, on
  Linux, on a packed program, and on a listening program. Three limits are known. A stop in the first quarter
  second of `bogo run`, before the run has set itself up, still shows a traceback of Python.
  A packed file stopped while it is still unpacking ends at once, with no line. And on Linux
  a packed file is started by a small program of the packing tool, which removes its unpack
  folder when the program has ended: a second Ctrl+C in that moment ends it by the signal,
  which a shell shows as 130, and can leave that folder, about 165 MB, in the temporary folder.
- Log events, route lookups and topology have read a few Cisco devices only (above). Other
  makers and releases may show forms the tests do not have, above all the time stamps of logs
  and the port names that neighbours announce.
- No capture file made by a real tool has been read. The test files were built from the
  format documents.

## Mail, reports and other services

- `mail` has not talked to a real mail server.
- Drafts of `mail_draft` (version 0.4.0) were opened in two mail programs only, on one Windows PC:
  Outlook classic and the new Outlook. Both open them as a mail to write, with an empty From. Not
  tried: saving into the Drafts folder, Thunderbird, any other mail program, any other system, and
  sending one.
- No PDF report has been made. The conversion needs Microsoft Word or LibreOffice.
- The drawing of a topology (version 0.4.0) was made of made-up networks only. No drawing of a real
  network was looked at. No `.svg` of it was opened in a browser or in an editor, and none was printed.
- The text of a topology (`tree`, `Topology.read` and `compare` of two topologies, version 0.4.0) was
  made of made-up networks and of a few saved answers only. No text was made from a network as it runs,
  and no engineer has written a plan by hand yet.
- The match of device names in `topology` (version 0.4.0) was tried on made-up answers only. No device
  that announces an address as its name, no unnamed access point, and no two devices with one name in
  two domains were seen. How often devices announce their address, or two forms of their name, is not
  known.
- A stop such as Ctrl+C that lands in the instant when a drawing or a chart begins can keep the lock
  that the two share. The next drawing or chart of the same program then waits, until Ctrl+C is
  pressed again. It was seen only in a trial that made such stops on purpose and did nothing but
  take and give the lock, in 880 of 7 696 stops, and never in 41 stops of a real drawing.
- A Ctrl+C during a drawing can be lost inside matplotlib, the package that draws. It then raises an
  error of its own, `ValueError: Invalid affine transformation matrix`, in place of the stop: a program
  that does not catch it ends with that error and code 1, not with the line of a stop and code 130.
  Seen in 4 of 220 stops made by a program. In all 220 the older file was whole and the next drawing
  could start. Once, in another trial, the stop was ignored and the drawing was made to its end: press
  Ctrl+C again. `chart` uses the same package, so it probably has the same limit; that was not tried.
- No webhook has been posted to a real service.
- The service checks (`dns_check`, `ntp_check`, `http_check`, `cert_check`, `sip_check`) have
  not met a real server, a real certificate store or a real SIP device.
- `mos` is an estimate from a simplified model, not a measurement.

## Installation and tools

- **A PC with no Python at all.** Both installers were proven on machines that have other
  Pythons, which is the harder case for isolation. A clean PC was not tried.
- **The pages of the Windows installer as a person sees them.** The installer was run
  without its windows. The menu entries were read and their commands run, not clicked.
- **A Linux of the Red Hat family, beyond a container.** Proven: the 0.1.0 and the 0.1.1
  installers on Rocky Linux 9.4 in a container, as an ordinary user. With no `tar` and `xz` it stopped and
  installed nothing. With the two added from the Rocky package files (not by the line
  `dnf install tar xz` from a repository, since the trial had no network), it installed; all
  thirteen examples checked, ran on their saved answers and passed their tests; a new project
  ran; `bogo test` and `bogo pack` worked; a second install replaced the first; `bogo
  uninstall` worked. The same was done again with the 0.1.1 installer, and `bogo upgrade` from
  0.1.0 to 0.1.1 (below). The 0.3.0 installer was run in the same container over an installed
  0.2.0, and the thirteen examples, a new project, `bogo pack` and the removal worked. The 0.4.0
  installer was run there over an installed 0.3.0 and as a fresh installation, and the fourteen
  examples, a new project, `bogo pack` and the removal worked. Not proven: a Red Hat kernel (a container has the kernel of its
  host, so the ping setting on a Red Hat system is not proven), packages from a repository
  rather than from files, a real desktop, and a download from the real site (the container has no
  network).
- **A Linux older than the test systems.** The carried `objdump` and `objcopy` need nothing
  of the system, but the engine needs its C library.
- **The menu entry of the Linux installer on a real desktop.** The Linux installer was tried
  in containers with no network.
- **These pages inside a built installer.** The build carries them; nobody has opened them in
  an installed copy. The thirteen examples of 0.3.0, then the fourteen of 0.4.0, were checked, run
  (those with saved answers, on them) and tested from an installed copy, on Linux and on Windows. The
  two commands of the fourteenth, `dual_stack`, ran from the installed 0.4.0 on Windows, and the second gave the
  output that its README shows.
- **An installer downloaded from the real site.** On 28 December 2026 the Linux installer of
  0.4.0 was downloaded from the site with `curl`, on one Ubuntu machine, by a user who had no
  Bogolang. Its sum was the published one. It was installed as [install.md](install.md) says, and the
  fourteen examples ran. All went over IPv4. Not proven: the Windows installer downloaded with a
  browser and run by a person, and the warning Windows shows then; the site over IPv6; a system of
  the Red Hat family.
- **`bogo shell` at a real keyboard.** It was tried with lines fed to it: line editing and
  Ctrl+C on a running line are not proven.
- **A process pool in a `.bogo` program.** A program started with `bogo run` cannot use a
  process pool (`ProcessPoolExecutor`, `multiprocessing`). Seen on Windows: each worker starts by
  running the `.bogo` file again as plain Python. With the line `edition 2027` every worker fails
  on that line and the pool is broken (`BrokenProcessPool`); with no edition line the names every
  program gets are not defined in the worker. Linux is inferred to be the same, not tried: there
  Python starts workers with `forkserver`, which also runs the main file again. A packed program
  was not tried. Threads, and Bogolang's own `parallel`, are not touched: they run in one
  process. Python code that imports Bogolang can use a pool, and Bogolang's errors come back
  from a worker with their words and fields (a `ChangeError` without its result). The cure for a
  `.bogo` program is a later item, with its own design. A `HostKeyError` cannot be pickled with
  the old protocols 0 and 1; the default protocol works.
- **`bogo pack`:** on 26 November 2026 a project with two packages added by `bogo add`, one of
  them compiled, was packed from the installed 0.1.2 on Windows and in a Red Hat family
  container. The file ran in another folder with no Python and no Bogolang on its PATH: its
  table, its HTML report, its PNG chart and its syslog listener (five saved events, then one
  live packet to 127.0.0.1) all gave what was expected. At the release of 0.3.0 a small program
  was packed from the installed 0.3.0 on both systems, and each file ran with its arguments. The same
  was done with the installed 0.4.0. Not proven: a PC with no Python at all
  (on Windows Python was hidden, and the container holds the Python of its system); a packed
  program that opens a real session; `--login` typed at a keyboard inside a packed file;
  `watch` in a packed file; antivirus products other than the one of Windows. The tests
  written from the pages for a packed project have run on Windows and on Linux, from the
  development tree.
- **A project on another engine** than the one Bogolang carries, in the installed layout.
- **What the independent tests do not cover.** `bogo pack` and the code that keeps Bogolang
  on its own resources now have tests written from the pages by someone other than their
  writer. Those of `bogo pack` do not cover `--login` and `--logout` of a packed file (they
  touch the real store of the PC) and a PC with no Python. Those of the own resources do not
  cover `bogo vscode`, the fall back to the system ping, what only an installation shows, a
  real removal by `bogo uninstall`, an upgrade beyond its refusals, and a second engine.
- **`bogo upgrade`** was tried on Linux, from 0.1.0 to 0.1.1, with the releases served from a
  folder on the same machine: `--check` said that 0.1.1 is published, `--yes` downloaded it,
  checked its sum and installed it, only the files of 0.1.1 were left, and a second check said
  it is the newest. On Windows the same was tried from 0.1.0: the check, the download and its
  sum, and the start of the installer. Its window was then closed and the same file was run
  with no window: only the files of 0.1.1 were left, and the pages, the examples and the
  extension file of 0.1.0 were gone. Not tried: the pages of the Windows installer followed by
  a person during an upgrade. The same was done from
  0.1.2 to 0.2.0 on Linux and on Windows, with the release served from the same machine. From
  0.2.0 to the signed 0.3.0 it was done on Linux only; on Windows the 0.3.0 installer was run
  directly over 0.2.0, with no window.
  On 28 December 2026 an installed 0.3.0 upgraded itself to the signed 0.4.0. On Windows this was done
  twice with `--yes`, on one PC: from a folder served by the same machine, then from the real site.
  The installer ran with `/SILENT`. In the first of the two it was watched: one window with its
  progress, no question, 87 seconds, and then every file of 0.4.0 in place and no file of an
  older version (`.pyc` files not compared). In the second its log says that the installation succeeded, and `bogo version`
  gave 0.4.0. No program held a file of the installation, either time. On Linux it was done
  once in a Red Hat family container, from a folder on the same machine, with `y` typed at the question, and once on
  Ubuntu from the real site with `--yes`: 17 seconds, no question. The project made under 0.3.0 in
  the container ran the same under 0.4.0.
  The closing of the programs that hold a file of the installation was tried on a dummy installer
  of the same Inno Setup only, on one PC. Not tried: a real upgrade while a program holds such a
  file; the language server under an editor; a program of a scheduled task or of another account; a
  file held by something the installer cannot see; a click on Cancel in the first seconds of the installer;
  another Windows release, antivirus or Inno Setup; two upgrades at once; the PowerShell way to
  wait, on the installer itself or in PowerShell 7 (it was tried on a small program in Windows
  PowerShell 5.1); a script runner that ends the processes of its job when its script
  ends, which could end the installer midway. On Linux, `bogo upgrade --yes` may still ask in
  the terminal when the ping setting is closed: an upgrade from 0.3.0 with `--yes` was not tried on
  such a system.
- **The colours in VS Code** were looked at in one VS Code, on Windows, with one theme. Their
  test reads the Python colours of that VS Code; another version may colour Python another
  way. The test is skipped where Node is missing, so on Linux it has not run.
- **The language server.** `bogo lsp` was tried with test clients written from the protocol
  on Windows and on Linux, and with Microsoft's own protocol library on Windows. In VS Code
  1.147 on Windows, the owner of the project looked at the marks, the types, the completion
  and the jump, on 26 November 2026. The set-ups for Neovim and Emacs in
  [editors.md](editors.md) were tried the same day on Windows, in portable copies of Neovim
  0.12.6 and Emacs 31.1 driven by a script: the marks, the type, the definition and the
  completion came back in both. The server of an installed 0.2.0, then 0.3.0, then 0.4.0, was
  tried with a small test client on Windows and on Linux at each release (one file with a mistake,
  one hover). On Windows `bogo vscode` of the installed 0.4.0 put the extension 0.4.0 into VS Code
  in place of the one of 0.2.0. The owner looked at it there the same day and said that it looks
  right; he gave no detail of what he tried. Not
  proven: an editor on the server of an installed Bogolang; VS Code on Linux; a large project, many open files, and the
  very first check on a PC; the replacement of the worker for its memory or after 60 seconds
  with no answer, which no test drives; another person at the keyboard of an editor; Linux and
  macOS for Neovim and Emacs, and their other versions. A process that the worker itself
  starts, such as the making of a project environment, is not ended when the server ends.
  Go to the definition into a Python package (0.3.0) was tried with test clients and on
  folders made by the tests, on Windows and, in the test suite, on Linux. Not proven: VS Code, Neovim and Emacs opening the
  `.py` file of a jump; a project on a second engine (the standard library of an environment
  is found from its `pyvenv.cfg`, tried on made-up layouts of both systems only, as is the
  folder of compiled modules, `DLLs` or `lib-dynload`); an installed Bogolang; a package
  installed in editable mode through an import hook, which the search does not run; a file
  kept only in the cloud by a sync tool, which goes nowhere so that the request never waits
  (tried with the offline mark set by `attrib` and with a stand-in for the file's marks; a
  real cloud-only file is not tried, and whether reading the marks of a file makes a sync tool
  fetch it is not known); `PYTHONCASEOK` on Windows. A method called on an object whose class
  at run time is a subclass of the declared class: the jump goes to the declared class's
  method, as in any Python editor. The place comes from the source as written, checked against
  the type checker: a package that changes its names while it runs (its `__path__`, its entry in
  `sys.modules`, names set from outside, a class bound again after the type checker read it) is
  not seen, and there the place can differ from the code that runs. The depth at which a
  machine-made chain of some 30 000 terms or more stops parsing depends on the system, so such a
  file may answer on one system and go nowhere on the other; it never gives another place. A Python file of up to 256 KB made
  of one huge expression can hold the editor for one or two seconds when you jump into it; no
  such file was seen among the files of Python and of the packages Bogolang carries.
- **The signed release.** The signature and each of its refusals were tried on Windows and on
  Linux with keys made for the tests and a release served from 127.0.0.1. The releases of 0.2.0,
  0.3.0 and 0.4.0 were signed with the owner's real key, and each signature was verified against the
  key Bogolang carries. An installed 0.2.0 on Linux upgraded itself to the signed 0.3.0, served
  from 127.0.0.1. An installed 0.3.0 did the same to the signed 0.4.0, on Linux and on Windows. Each
  time it first refused a wrong signature, and an installer with one byte changed; from 0.3.0 also a
  changed installer whose published sum was changed to match. On 28 December 2026 an installed 0.3.0
  fetched the signed 0.4.0 from the real site and verified it, once on Windows and once on Ubuntu.
  Not proven: the same over IPv6, and a refusal with the real site (the refusals were tried on
  127.0.0.1 only).
- **The size of the installation** ([install.md](install.md)) was measured for 0.4.0: about 364 MB on
  Linux, in the installed folder, and about 245 MB on Windows, in the folder after an upgrade, its
  `.pyc` files and the uninstaller set aside. The uninstaller of a first installation of 0.4.0 on
  Windows was not measured; the figure of the page is that of 0.3.0. A smaller Linux layout,
  without the debugging data of the compiled files, was tried on copies of eight files only.
- **Python 3.15:** the syntax that Bogolang accepts was compared in full with the syntax of
  Python 3.15, form by form, and a test keeps the comparison true. Not proven: a Python newer
  than 3.15, which may add forms; the test fails then, and says so.

## Limits that are known, not faults

These are not gaps in the trials; they are how Bogolang works today:

- The access-list test reads the list, not the device. `.applied` reads where the configuration
  applies a list, in the forms of the maker's pages only, and `.other_uses` shows the other lines
  that name it without saying what they do; no chain is followed. On an ASA it does not know NAT, the security levels,
  inspection or the state table, and it is not asked with IPv6 addresses.
- The listeners take syslog over UDP and TCP, traps, NetFlow and sFlow over UDP; no syslog over TLS, no
  sFlow counters ([watch-listen.md](watch-listen.md)). Version 3 traps are read with SHA-1, with AES-128 or no
  privacy, only from a device of `from` with a stored version 3 login; a version 3 inform is not
  answered. A copy of a version 3 trap sent again within 150 seconds, or after the program started
  again, still passes, as RFC 3414 allows. An engine ID is trusted on first use, for the device it first
  came from. A forged version 2c trap with the address of a device is still read as from the device. Bogolang does not remove copies: a
  device that sends over UDP and TCP, or over two connections, can give the same event twice.
  They hear IPv4 and IPv6. A link-local `address` to listen on is refused, and the zone of a
  link-local sender is dropped: two devices on two links with the same link-local address are one
  sender.
- A Ctrl+C during `tcping`, `ping`, `ping_all`, `trace`, `resolve` or `scan` leaves a line marked
  `ok` in the run record, with no reason, though the command did not end.
- `bogo vscode` says that the extension is in VS Code, and ends with 0, also when VS Code refused to
  put an older extension over a newer one. The newer one then stays.
- On Windows a program packed inside a project carries one library of numpy, OpenBLAS, twice. The
  file is about 6.5 MB larger than it needs to be, and it runs correctly.
- Four readers of a device read IPv6 in part or not at all in this version
  ([planning-routes-acl.md](planning-routes-acl.md#route-lookup),
  [devices.md](devices.md#snapshot-and-compare), [logs-topology.md](logs-topology.md#neighbours)):
  - `routes` reads both families on `ios`, `iosxe` and `junos` only; on `nxos` and `asa` the table
    holds the IPv4 routes only.
  - `snapshot` holds both families on `ios`, `iosxe` and `junos` only; on `nxos`, `asa` and
    `aireos` it holds the IPv4 routes and the IPv4 interface addresses only.
  - `compare` does not see a change that touches only IPv6 routes or IPv6 addresses when one of the
    two snapshots did not read IPv6; it then says so in a section `IPv6`, or, when neither read it,
    not at all.
  - A VRF or routing instance with IPv6 only is read from forms seen on one virtual IOS-XE router
    (26.02.1) and one virtual Junos switch (26.2R1.7), in one sitting; no hardware, no other
    release. Not seen: such a VRF or instance with no interface, or with no route (what it answers
    to the IPv6 command; it may be listed by `vrfs(d)` and still be a `VrfError`); on IOS-XE an
    IPv4 sentence with other words on another release, and an IPv6 header naming the VRF in other
    letters; on Junos the error form for `NAME.inet6.0` of an instance that exists, and an
    instance that answers with no table and no error for both families (both read as a
    `VrfError`); whether that Junos answer means "no table" or "a table with no active route
    now". A VRF with no address family is a `VrfError`: that it exists is not said. The answers
    of IOS-XE to `vrf default`, `global` and `all`, and of Junos to `default.inet.0` and
    `global.inet.0`, are not seen; these names never get the IPv6 proof.
  - `neighbors` reads the IPv6 management addresses of a neighbour into `addresses`, and gives an
    IPv6 address as `ip` only when it announces no IPv4 address at all. On NX-OS LLDP the IPv6 address is not
    read at all: its form is not known.
- Strict host keys find a host by its address only: no host name, no pattern, no certificate,
  no zone, and a hashed IPv6 name written in another form is not found. A line that cannot be
  read is skipped; a `@revoked` line that cannot be read revokes nothing. Two different keys of
  one type for one host are refused, where OpenSSH accepts either. A failure of a strict opening
  that is not one of the cases of a `HostKeyError` gives the error of today, with a less exact
  message. `retry` tries a refused key again. A hard kill during an opening may leave the
  temporary copy of the known keys behind (public keys only). The home is the one Python reads.
  Only the sessions opened by `ssh(..., strict=True)`, and in a project with
  `strict_host_keys = true` every session of `ssh`, of the built-in commands and of `change`, are
  checked; not a program's own sessions with a Python package, nor a program that sets out to go
  around the rule. A project with the rule, run by Bogolang 0.2.0, is not strict and says nothing
  ([devices.md](devices.md#host-keys)).
- `==` between two different units is `False`, not refused before the run. The check gives a
  warning ([types-and-units.md](types-and-units.md)).
