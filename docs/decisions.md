> This page is history: the first plan of Bogolang, kept as it was written. The present truth
> is in [README.md](README.md), in [language-reference.md](language-reference.md) and in
> [DESIGN.md](../DESIGN.md).

# Bogolang

A full programming language for network and telecommunications engineers. It
runs on the Python engine, so every Python package keeps working. It adds what
Python lacks for this job: network values as real types, built-in device
commands, safe changes with rollback and strict checking.

**Decided and built on 2026-11-20 (`DESIGN.md`, sections 53 to 59).** Four
deep changes, approved by the owner:

1. No compilation. A `.bogo` file is run directly, as Python runs a `.py`
   file. `bogo build` and `bogo run --compiled` no longer exist, and
   `bogo main.bogo` is the short form of `bogo run main.bogo`.
2. Bogolang is class based, as Java is. The top of a file holds only
   imports and classes, and a program starts in the `main` method of the
   class named after the file.
3. Python 3.15 is the base, with all its new features.
4. Bogolang carries all it needs on Windows and Linux, and has its own
   `ping` and `trace`.

The full programs in "What works today" are in the class form. The short
examples in the later sections are lines of a method. Some older
paragraphs below still tell the history of the steps as it was written at
the time.

**Status (2026-11-17): steps 1 to 9 are built.** The owner approved
`DESIGN.md` version 1.0 on 2026-11-16. Step 2 gave the core that reads,
checks and runs a `.bogo` file. Step 3 gave the network types and the units.
Step 4 gave the reach commands, read-only device sessions, SNMP reads,
snapshot and compare, the jump host, the parallel loop and the other new
statements, the run record, the replay of saved outputs and the `Untyped`
type. Step 5 gave safe changes: the `change` block with its backup, its
rollback and its dry run. Step 6 gave native compilation, which was removed
on 2026-11-20. Step
7 gave group B: the configuration as an object, audit rules, templates,
address planning, route lookup, the access-list test, log events and
topology. Step 8 gave the telecom maths, optical readings, the rain
estimates, tables, Excel export, reports with charts and mail. Step 9 gave
more ways to connect: web APIs, Meraki, RESTCONF, the serial console, more
platforms and inventories from Excel, YAML or an API. The 9700 tests pass
on Windows and on Linux with Python 3.15 (last full run on both:
2026-11-20, in the class form). The tests
use saved outputs only. A first live run passed on 2026-11-17: `show version`
on one IOS-XE switch, over SSH, with the run record. Snapshot and SNMP
(version 3) passed on the same switch the same day. The jump host has not
been tried on a real server yet. A first real change passed on 2026-11-17 on
one access switch: a description on a shut port, once with a test that fails
on purpose (the rollback ran) and once added and removed again. The device
timer (`revert_after`) has not been tried on a real device. Group B was
tried on a copy of 86 real nightly backups, read from files. Its commands
that read a device (routes, logs, neighbours) also passed a read-only trial
on one real switch. Of step 8, `optics` has not read a real device, no
mail has been sent to a real server, and no PDF has been made. Of step 9,
the Meraki session and the API inventory passed read-only trials on real
systems on 2026-11-17. RESTCONF, the serial console, NX-OS and AireOS have
only run on saved answers and stand-ins.
Step 10 (watching and listening) was designed and approved on 2026-11-17
(`DESIGN.md`, section 29) and was built in three parts. The first part is built: `webhook`, capture files and the five service checks (section 31). The second part is built: `watch` and `alert when` (section 32). The third part is built: the listeners for syslog, traps and NetFlow (section 33). Step 10 is complete. The design of
Junos, the second maker, was approved the same day (section 30) and is
being built. Its first part is built with no device contacted: the platform word `junos`, read-only sessions, `backup`, and the configuration object with `audit` and `diff` (section 34). Its readers (`routes`, `neighbors`, `topology`, `snapshot`, `optics`, `logs`) are built against the real answers of a virtual Junos switch (sections 35 and 36). The `change` block on Junos is built and was tried on a virtual switch (section 38). The firewall filter test on Junos is built (section 39). Only the optics reader still waits for a device with a transceiver.

## Who it is for

Bogolang is for network and telecom engineers anywhere, on any network. It
is not tied to one company, one country or one maker of equipment. Examples
use example names and addresses. A value that depends on where the engineer
is, such as a time zone or a rain rate, is given by the engineer and not
assumed.

Today the built-in commands know Cisco IOS, IOS-XE, ASA, NX-OS and AireOS.
Equipment of other makers gets sessions, `show` and `run` through
`platform=netmiko:NAME`. **Before publication, Juniper Junos gets the full
set of built-in commands**, through the one table of platforms. That proves
the design on more than one maker.

Distances are written in metres, kilometres, feet or miles (`300ft`,
`12mi`). A time zone is `UTC` or a full name such as `"Europe/Paris"`.

## What works today

A `.bogo` file is Python with types required on every line, an `edition`
line, and network values written directly. It is class based, as Java is:
the top of a file holds only imports and classes, and a program starts in
`main`, a static method of the class named after the file. This is
`main.bogo`:

```
edition 2027


class Main:
    net = 10.20.30.0/24
    host = 10.20.30.101
    uplink = intf"Gi1/0/24"
    level = -18.5dBm

    @staticmethod
    def margin(rx: Power, floor: Power) -> Gain:
        return rx - floor

    @staticmethod
    def main(args: list[str]) -> None:
        print(Main.host in Main.net, len(Main.net.split(26)))    # True 4
        print(Main.margin(Main.level, -21dBm))                   # 2.5dB
        print(1Gbps + 500Mbps, 100MB / 10s)                      # 1.5Gbps 80Mbps
        print(Main.uplink.long)                                  # GigabitEthernet1/0/24
```

The shorter examples below show lines only. They stand inside a method.

A device program, run here on saved outputs with `--replay`:

```
edition 2027


class Routers:
    @staticmethod
    def main(args: list[str]) -> None:
        devices = inventory("devices.csv")

        for d in devices where d.role == "router" parallel 10:
            with ssh(d) as s:
                ports = s.show("ip interface brief").table()
                for p in ports where p.status != "up":
                    print(d.name, p.interface, p.status)

        for f in last_failures():
            print("FAILED", f.item, f.kind)
```

```
bogo run --replay saved --record routers.bogo
```

A session is read-only. `s.run("configure terminal")` is refused, and the
refusal is written in the run record.

A wrong sum is refused before the program runs:

```
main.bogo:5:13: error: cannot use + between Power and Power
    b = level + level
                ^^^^^
    Use combine(a, b) to add two power levels.
```

```
bogo new myproject          make a project with bogo.toml and main.bogo
bogo run main.bogo          check, then run
bogo check                  check only
bogo add requests           add a package to the project
bogo remove requests        remove it
bogo sync                   rebuild the environment from bogo.lock
bogo env                    show the engine and the packages
bogo engine list            show the engines
bogo engine use 3.15        choose the engine of the project
bogo login PROFILE          store a device login in the computer's protected store
bogo logout PROFILE         remove it
bogo login --snmp PROFILE   store an SNMP login (version 2c or 3) the same way
bogo logout --snmp PROFILE  remove it
bogo login --mail           store the mail server and its login the same way
bogo logout --mail          remove them
bogo login --api NAME       store a token or an API key under a name
bogo logout --api NAME      remove it
bogo version
```

Options of `bogo run`, written before the file name: `--record` (show every
command sent to a device), `--record-file FILE` (write that record as CSV),
`--replay FOLDER` (answer from saved outputs, connect to nothing),
`--save-replay FOLDER` (save each real output for a later replay), `--yes`
(answer yes to every `confirm()`), `--dry` (show what each change block
would send, and send none of it).

- A function with an input or a result that has no type is refused.
- A value from code with no types is refused unless its line gives it a type.
  That line is tested when the program runs.
- A project gets its own environment the first time it runs. There is no
  "activate" step.
- Errors show the `.bogo` file, the line, the source and what to do.
- Addresses, subnets, MAC addresses, interface names, VLAN lists and eleven
  kinds of quantity are real types, usable with no `import`. A bad value such
  as `10.20.30.300` or `vlan"0-10"` is found by the check, before any run.
- A number with an unknown unit is refused with the nearest one suggested:
  `20Mbsp` gives "Did you mean 20Mbps?".

- Built-in commands: `ping`, `ping_all`, `tcping`, `trace`, `resolve`, `scan`, `now`,
  `vendor`, `inventory`, `ssh` (also through a jump host), `show`, `run`,
  `.table()`, `backup`, `diff`, `snmp_get`, `snmp_walk`, `snapshot`,
  `compare`, `load_snapshot`, `confirm`.
- An object from a Python package that has no types can be used with the
  type `Untyped`. `bogo check` lists every such line.
- New statements: `for ... where ... parallel`, `wait until`, `retry`,
  `only between`, `every`.
- A program may reuse a built-in name for something of its own, as in Python.

A snapshot before and after a piece of work:

```
edition 2027


class BeforeAfter:
    @staticmethod
    def main(args: list[str]) -> None:
        d = inventory("devices.csv")[0]
        snapshot(d).save("before.json")
        # ... the work is done ...
        print(compare(load_snapshot("before.json"), snapshot(d)))
```

The report lists the routes, neighbours and interfaces that moved and the
configuration lines that changed. It prints `No difference.` when nothing
moved. A snapshot file holds the configuration of the device, so it is kept
as carefully as a configuration backup.

An SNMP read: `snmp_get(d, "1.3.6.1.2.1.1.5.0").text`. The SNMP login is
stored once with `bogo login --snmp`, in the same protected store as the
device login. OIDs are written in numbers. Names from a MIB are not
supported yet.

A change, with its rollback and its test:

```
change on d:
    apply:
        interface {port}
         description Uplink to ISP-A
    rollback:
        interface {port}
         no description
    verify:
        "ISP-A" in show(f"interfaces {port} description")
```

Bogolang takes a backup, sends the `apply` lines and runs each `verify`
line. If one is false, if the device refuses a line or if the program is
stopped, the `rollback` lines are sent and the program stops with an error.
A change with no `rollback` is refused before the program runs. `bogo run
--dry` prints what each change would send and sends nothing.

An audit of saved configurations, with no device contacted:

```
edition 2027


class AuditAll:
    rule "no telnet on vty" for d:
        not any(v.has("transport input telnet") for v in config.section("line vty"))

    rule "uplinks are described" for d where d.role == "router":
        all(i.description != "" for i in config.interfaces if not i.shutdown)

    @staticmethod
    def main(args: list[str]) -> None:
        devices = inventory("devices.csv")
        print(audit(devices, configs="backups"))
```

The result is a table with one line per device and rule, `pass` or `FAIL`,
and the test that failed. Without `configs=`, the audit reads each device
itself.

Also built: `load_config("R1.cfg")` reads a saved configuration,
`template("uplink.txt").fill(d, vlan=20)` fills a text file with holes from
the inventory, and `next_free(10.20.0.0/16, 26, used)` gives the next free
subnet of a block.

The access-list test says whether a list lets traffic pass, and which line
decides:

```
cfg = load_config("R1.cfg")
answer = acl(cfg, "INSIDE-IN").permits(10.20.30.40, 192.0.2.50, port=443, protocol="tcp")
print(answer)          # permitted by line 3: permit tcp any any eq 443
```

It never guesses. A line it does not fully understand (`established`, a
time range, an object group), or a question that does not say enough (no
port, when a line decides by port), stops it with an error that names the
line. It reads IOS and IOS-XE lists.

Also built: `routes(d).lookup(10.20.30.101)` gives the route a device would
use, `logs(d)` and `read_logs("file.log")` give log events with time,
severity and code, and `topology(devices)` builds the map that CDP and LLDP
see, with `.path("A", "B")` and `.save("net.dot")`.

Telecom maths, with the units checked:

```
hop = 12km
f = 15GHz
budget = link_budget(20dBm, [38dBi, 38dBi], [fspl(hop, f), 2dB], -72dBm)
print(budget)                                   # rx -43.553dBm, margin 28.447dB: the link closes
print(fresnel(hop, f))                          # 7.743m
print(rain_fade(hop, f, 120.0))                 # 45.903dB, for 0.01 % of the year at 120 mm/h
print(erlang_b(10erl, 15))                      # 3.65pct
print(codec_bandwidth("g729") * 30)             # 720kbps
```

Also built: `fibre_loss`, `eirp`, `erlang_c`, `mos`, `rain_availability`,
`port_of`, `service_of`, `dscp("EF")` and `optics(d)`, which reads the
optical levels of each port against the device's own limits. The rain
figures and the call-quality score are estimates.

Results, to the screen, to a file, to a report and by mail:

```
table(rows)
export(rows, "calls.xlsx")
graph = chart(rows, "site", "rate", "rate.png", kind="bar")
report("voice.docx", "voice-report.docx", month="November 2026", sites=rows, graph=graph)
mail("someone@example.com", "Voice links", "The report is attached.", attach=["voice-report.docx"])
```

A report template is your own Word or HTML file with holes written
`{month}`. The mail server is stored once with `bogo login --mail`. With
`bogo run --dry` a mail is shown and not sent.

More ways to connect, all of them reading only:

```
devices = inventory("devices.xlsx")                        # also .csv and .yaml
devices = inventory_api("https://nms.example.com/api/v1/devices", token="nms",
                        fields={"platform": "device_type"})
links = http_get("https://api.example.com/v1/links", token="mytoken").rows()
for u in meraki().uplinks():
    print(u.serial, u.interface, u.status, u.publicIp)
print(restconf(d).get("ietf-interfaces:interfaces").rows("ietf-interfaces:interfaces.interface"))
with serial("COM3") as s:
    print(s.show("version"))
```

A token or an API key is stored once with `bogo login --api NAME`. A program
gives its name and never holds its value. A token is never sent to another
host: a redirect elsewhere is refused.

What works on which platform:

| | IOS and IOS-XE | ASA | NX-OS | AireOS |
|---|---|---|---|---|
| Session, `show`, tables | yes | yes | yes | yes |
| `backup`, `snapshot` | yes | yes | yes | yes |
| `routes` | yes | yes | yes | no |
| `neighbors`, `topology` | yes | no | yes | yes |
| `change` block | yes | yes | yes | no |
| Configuration object, `audit` | yes | yes | yes | no |
| `acl(...)` test, `optics` | yes | no | no | no |

A device of another maker gets sessions, `show`, `run` and saved outputs
when its platform is written `netmiko:NAME` in the inventory. Where the
table says no, the function refuses with one plain sentence.

Running a program. No compilation exists (decided 2026-11-20): the file is
checked, then run at once, as Python runs a `.py` file.

```
bogo run main.bogo     checks, then runs
bogo main.bogo         the same, shorter
```

`bogo test`, `bogo shell`, `bogo fmt`, the installer with the engine inside,
`bogo engine install` and the one-file builder `bogo pack` are built
(step 11).

The engine inside the installer is Python 3.15 (2026-11-20), and every new
feature of Python 3.15 is usable in a `.bogo` file. One package, PyYAML, has
no ready build for Python 3.15 yet. The installer carries it as plain
Python, which only reads YAML more slowly.

## The idea

Bogolang is a complete language from the user's side: its own syntax, its own
file type (`.bogo`), its own type system, its own error messages and its own
tool (`bogo`). The user never types `python`.

Underneath, the real Python engine (CPython) stays inside. That is the only
dependable way to keep every package working with a normal `import`,
including those with compiled parts such as NumPy. Bogolang code and Python
packages both run on that engine. Nothing is compiled to native code.

## Decided

| Topic | Decision |
|---|---|
| Name | Bogolang |
| Kind | A full language, running on the Python engine |
| Audience | Network and telecommunications engineers first |
| Form | Command line tool (the short command `bogo` is proposed, see Open decisions) |
| Packages | Every Python package works with a normal `import` |
| Feature 1 | Strict type checking, required on every line of Bogolang code: errors found before the program runs |
| Feature 2 | Withdrawn on 2026-11-20: no native compilation. A `.bogo` file is run directly, as Python runs a `.py` file. |
| Classes (2026-11-20) | Class based, as Java is. The top of a `.bogo` file holds only imports and classes. A program starts in `main`, a static method of the class named after the file. |
| Base (2026-11-20) | Python 3.15, with all its new features. What Bogolang adds is for network and telecom work. |
| Own resources (2026-11-20) | Bogolang carries all it needs on Windows and Linux, `objdump` for `bogo pack` included, and has its own `ping` and `trace`. |
| Feature 3 | New syntax on top of Python's, built for network work |
| Feature 4 | One-file app builder: one command gives one file to share |
| Engine | The Python engine is part of Bogolang. Installing Bogolang installs the engine with it. Nothing else to install first. |
| Upgrades | Bogolang can move to each new Python engine, and its own features can be upgraded |
| Compiler | Withdrawn on 2026-11-20 with feature 2. Before: mypyc and Zig, carried inside the installer. |
| Environments | Built in and automatic, one per project (section 9) |
| Network features | All six groups A to F are kept (section 10) |
| PyPI package | `bogolang` (free on 2026-11-16, not reserved) |
| GitHub name | `bogolang` (free on 2026-11-16, not reserved) |
| How the work is split (confirmed) | Fable does the design and the hard parts (type checker, compiler logic). Opus agents do the reading and writing (tests, standard library, examples, documentation). |

## Features

Everything in this section is a proposal for the owner to accept, change or
drop, unless a line says "decided". Sections 1 to 6 and 10 are the network
and telecom features, and none of them needs an `import`. Sections 7 to 9
are the tool, the engine and the project environments.

Four rules apply to all of it:

- **Python's syntax stays valid, with types added.** Anything Python can
  say, Bogolang says the same way. The difference is that Bogolang code must
  carry its types, so a Python file with no types is refused until they are
  added.
- **Types on every line (decided).** Every value in Bogolang code has a type
  known before the program runs. Proposed reading, to confirm in the design:
  the type is written on every function input and output, and wherever the
  value does not show it. Where the value shows it, as in
  `net = 10.20.30.0/24`, it is not written twice.
- **Python packages are not touched.** They are imported and run as they
  are, typed or not. A value that comes out of a package with no types is
  given one at the point where it enters Bogolang code.
- **New words are special only in their own place.** `change`, `where`,
  `parallel`, `rule` and the others can still be used as ordinary names, so
  existing code such as `port = 22` keeps working.

### 1. Network values are real types

Written directly in the code and checked before the program runs.

```
net     = 10.20.30.0/24        # a subnet
host    = 10.20.30.101         # an address
mac     = 00:1a:2b:3c:4d:5e     # a MAC address
uplink  = intf"Gi1/0/24"        # an interface name
vlans   = vlan"10-20,30"        # a VLAN list
speed   = 20Mbps                # a rate
wait    = 5s                    # a duration (s, min, h, d)
hop     = 12.4km                # a distance (m, km)
level   = -18.5dBm              # an optical or radio power
freq    = 5.8GHz                # a frequency

host in net                     # True
net.split(26)                   # four /26 subnets
net.overlaps(10.20.0.0/16)     # True
level - (-21dBm)                # 2.5dB
speed + level                   # refused before running: Mbps and dBm do not add
level + level                   # refused: two dBm values do not add, use combine()
```

Rules from the review of 2026-11-16:

- IPv4 addresses, IPv4 subnets, MAC addresses and numbers with a unit are
  written bare. None of them is valid Python today, so nothing existing
  breaks.
- Interface names and VLAN lists need the `intf"..."` and `vlan"..."` form.
  Written bare, `Gi1/0/24` already means "Gi1 divided by 0 divided by 24" in
  Python, and the comma in a VLAN list would split function arguments.
- `m` is metres, `min` is minutes. `5m` for five minutes is refused.
- `Mbps` is megabits per second, `MB` is megabytes. The checker keeps them
  apart.
- IPv6 addresses and subnets are supported, in the `ip"2001:db8::1"` form.
  Written bare they clash with Python: `1::2` is already a valid Python
  slice.
- "Port" always means a TCP or UDP port number. A switch or router port is
  called an interface (`intf`).

### 2. Built-in reach and lookup commands

| Command | What it does |
|---|---|
| `ping(host)` | ICMP ping, returns loss, latency and jitter. Options: `size=224B`, `interval=200ms`, `ttl=`, `source=`, `dont_fragment=True`, `dscp=46` |
| `ping_all(hosts)` | Ping many hosts at the same time, from one process |
| `tcping(host, 22)` | TCP port check, for paths where ping is blocked |
| `trace(host)` | Path to a host, hop by hop, with the loss and the times of each hop |
| `resolve(name)` | DNS lookup, forward and reverse |
| `scan(net)` | Which addresses answer in a subnet |
| `vendor(mac)` | Maker of a MAC address, from a list shipped with Bogolang |

Notes from the review:

- They are ordinary functions that return a value. In `bogo shell` the
  brackets can be left out: `ping 10.20.30.101`.
- `ping`, `ping_all`, `trace` and `scan` send Bogolang's own packets (since
  2026-11-20). They start no system tool and read no text, so the language
  of the computer does not matter. No administrator right is needed. On a
  Linux whose setting refuses ping to ordinary users, the installer offers
  to open it, with the administrator password, once; without it `ping`
  falls back to the system's command.
- With `dont_fragment=True`, a packet too large for the path is not split,
  and the result says so with the size the path takes. That finds the
  largest packet a path carries.
- A DSCP mark (`dscp=46`) is set on the packets of `ping` and `ping_all`
  on both systems, and of `trace` on Linux. Tried on 2026-11-20: a ping
  marked 46 on Windows arrived at another machine with that mark.
- `scan` refuses a subnet larger than a /22 unless the script says
  `allow_large`. A wide scan can trip security monitoring.
- `vendor` replaces the earlier name `whois`, which means something else
  (the public registry lookup for a domain or address).

### 3. Built-in device commands

| Command | What it does |
|---|---|
| `inventory("devices.csv")` | Load the device list |
| `ssh(device)` | Open a session to a device |
| `s.show("...")` | Run a show command |
| `.table()` | Turn the output into rows and columns |
| `snmp_get(d, oid)` / `snmp_walk(d, oid)` | Read SNMP values |
| `backup(d)` | Save the running configuration |
| `diff(a, b)` | Compare two configurations, section by section |

```
devices = inventory("devices.csv")

for d in devices where d.role == "router" parallel 10:
    with ssh(d) as s:
        ports = s.show("ip interface brief").table()
        for p in ports where p.status == "down":
            print(d.name, p.interface)
```

`parallel 10` runs ten devices at a time. No thread code to write. Python's
thread lock is not a problem here, because the time is spent waiting on the
network.

Notes from the review:

- **One device failing does not stop the others.** At the end the loop gives
  a list of the devices that failed and why.
- **Logins.** `ssh(d)` takes the login from the operating system's protected
  store or asks for it once. The enable secret is a separate value from the
  login password. Nothing is ever read from the script itself.
- **`.table()` works for the commands that have a known layout.** For any
  other command the raw text comes back and the script says how to cut it.
- `.table()` replaces the earlier `as table`, which clashed with Python's
  `with ... as`.

### 4. Safe by design

- **Read-only by default.** A script cannot change a device unless it says so.
- **No change without a rollback.** A `change` block with no `rollback` block
  is refused before the program runs.
- **Dry run.** `bogo run --dry` prints what would be sent and sends nothing.
- **Secrets are guarded.** A value of type `secret` cannot be printed, logged
  or written to a file by Bogolang code. The checker refuses the program.

```
change on d:
    apply:
        interface Gi0/0/1
         description Uplink to ISP-A
    rollback:
        interface Gi0/0/1
         no description
    verify:
        "ISP-A" in show("interfaces Gi0/0/1 description")
```

If `verify` fails, the rollback runs on its own.

Notes from the review:

- **What "read-only" means.** Outside a `change` block a session accepts only
  a fixed list of safe commands (`show`, `ping`, `traceroute`, `dir`, `more`).
  Anything else is refused. For an API session (RESTCONF, Meraki, web),
  read-only means read requests only.
- **A change that cuts the session.** If the change itself breaks the path to
  the device, Bogolang cannot send the rollback. For that case the `change`
  block can arm the device's own timer first (`revert_after 5min`), so the
  device undoes the change by itself unless Bogolang confirms. This depends
  on what each platform offers.
- **A backup is taken before every change**, without being asked.
- **The lines under `apply` and `rollback` are device text, not Bogolang.**
  They are sent as written. `{name}` inserts a Bogolang value, and a doubled
  brace `{{` sends a real brace.
- **Limits, stated plainly.** These rules stop accidents. They are not a
  security wall: the real limit is what the device account is allowed to do.
  The `secret` rule is enforced in Bogolang code. Once a secret is handed to
  a Python package, Bogolang can no longer watch it.

### 5. Telecom maths built in

| Function | Use |
|---|---|
| dB, dBm, mW conversion | Automatic from the units |
| `combine(a, b)` | Correct sum of two power levels |
| `link_budget(...)` | Radio or fibre link budget and margin |
| `fspl(distance, freq)` | Free-space path loss |
| `fresnel(distance, freq)` | Fresnel zone clearance for a radio hop |
| `erlang_b(traffic, lines)` | Voice trunk sizing |
| `mos(loss, delay, jitter, codec)` | Estimated call quality |
| `codec_bandwidth(codec)` | Bandwidth one call needs on the link |

### 6. Output and scheduling

| Command | What it does |
|---|---|
| `table(rows)` | Print a clean table in the terminal |
| `export(rows, "file.xlsx")` | Save to Excel or CSV |
| `every 5min:` | Repeat a block while the script is running |

### 7. The tool

| Command | What it does |
|---|---|
| `bogo run app.bogo` | Check, then run |
| `bogo check app.bogo` | Check only |
| `bogo pack app.bogo` | Make one file to share (not built yet) |
| `bogo shell` | Interactive prompt with all the commands above |
| `bogo test` | Run the tests |
| `bogo fmt` | Tidy the code layout |

The engine and upgrade commands are in section 8. The project and package
commands are in section 9.

### 8. The engine and upgrades

Two requirements are decided: the engine is installed with Bogolang, and
both the engine and Bogolang's features can be upgraded. The way to meet
them below is a proposal.

**New Python engines**

- **The engine comes with Bogolang.** The Bogolang installer carries a Python
  engine and puts it in Bogolang's own folder. The user installs one thing.
  It works on a machine with no Python and with no internet.
- **The engine is private.** It does not touch, replace or clash with any
  Python already on the machine. Removing Bogolang removes it.
- **The engine is not modified.** It is the official Python, unchanged, in a
  separate folder inside Bogolang. That is what keeps it replaceable: a new
  engine is dropped in beside the old one, Bogolang itself is not rebuilt.
- **Each Bogolang release carries one tested engine** and can add others.
  `bogo upgrade` also brings the engine's security fixes.
- **Packages go through Bogolang.** `bogo add netmiko` installs a package for
  the project, on the private engine. The user never types `pip`.
- Bogolang talks to the engine only through Python's public, documented
  interfaces. Those stay stable from one Python release to the next. Nothing
  depends on Python's internals.
- Each Bogolang release states the range of Python versions it supports and is
  tested on every one of them. When a new Python comes out, the tests run on
  it and a Bogolang release adds it to the range.

| Command | What it does |
|---|---|
| `bogo engine list` | Show the engines Bogolang has installed |
| `bogo engine install 3.16` | Add a newer engine beside the current one |
| `bogo engine use 3.16` | Choose the engine for this project |
| `bogo version` | Show the Bogolang version and the engine in use |

**New Bogolang features**

- `bogo upgrade` installs the newest Bogolang.
- Every project states the language edition it was written for, for example
  `edition 2027`. A newer Bogolang still runs older editions the same way.
  The aim is that an upgrade does not break a script that worked yesterday.
- A feature can only be dropped in a new edition, after a warning for at
  least one edition. Older editions keep it.
- `bogo fix` rewrites old code to the newest edition.
- The built-in commands are separate modules. A new command, or support for a
  new vendor, is added without touching the core of the language.

**What this changes for installing.** `pip install bogolang` cannot be the
main way in, because pip itself needs Python first. The main way is a
Bogolang installer: one file for Windows, one for Linux, engine included,
engine included. The size is not known yet. The engine alone is small, but
the packages behind the built-in commands
add to it. It will be measured when the first installer is built. The PyPI
package becomes a small starter that fetches the full Bogolang with its
engine, so both ways give the same result. The engine builds and the package
handling reuse existing tools. They are not written from scratch.

**One limit to know.** A new Python engine can be used as soon as the packages
a script needs support it. Packages with compiled parts often arrive weeks or
months after a new Python release. Bogolang cannot speed that up. `bogo engine
use` lets each project stay on an older engine until its packages are ready.

### 9. Built-in project environments (decided)

In Python, a virtual environment (venv) is a private set of packages for one
project. It has to be created, activated and remembered by hand. In Bogolang
it is built in and automatic.

- **One environment per project, made on its own.** The first `bogo run` or
  `bogo add` in a project folder creates it. There is no "activate" step and
  nothing to remember.
- **One project file, `bogo.toml`.** It holds the edition, the engine version
  and the list of packages.
- **A lock file.** It records the exact version of every package, so the
  project runs the same on another machine or a year later.
- **Projects do not disturb each other.** Two projects can use two versions
  of the same package, or two different engines.
- **Offline installs.** `bogo add` can take packages from a local folder, for
  machines with no internet.

| Command | What it does |
|---|---|
| `bogo new myproject` | Create a project folder with its `bogo.toml` |
| `bogo add <package>` | Add a package to this project |
| `bogo remove <package>` | Remove a package from this project |
| `bogo sync` | Rebuild the environment exactly from the lock file |
| `bogo env` | Show the engine, the packages and where they are |

A single script outside any project still runs. It uses a default
environment that holds only Bogolang's own built-in commands. It states its
edition on its first line, so an upgrade treats it like a project.

Underneath, this reuses Python's own environment mechanism and an existing
package installer. It is not written from scratch.

### 10. More built-in network features (decided 2026-11-16: all groups kept)

The owner keeps all six groups. The exact syntax of each feature is settled in
the design step.

**Group A: daily work**

| Feature | What it does |
|---|---|
| Run record | Every command sent to a device is logged with device, time and result. `bogo run --record` gives the full list at the end, ready for a "commands executed" document. |
| Snapshot and compare | `snapshot(d)` saves routes, neighbours, interfaces and the configuration. `compare(before, after)` shows what moved. |
| Wait and retry | `wait until tcping(d, 22) timeout 10min` after a reload. `retry 3:` around a fragile step. |
| Replay for tests | Saved device outputs are played back, so a script is tested with no device and no risk. |
| Jump host | `ssh(d, via=jump)` reaches a device through another one. |
| Time zones | `now("UTC")` or `now("America/Bogota")`, device log times read and converted, UTC kept beside local time. |
| Work windows | `only between time"02:00" and time"04:00" UTC:` refuses to run a heavy job or a change outside its window. The zone is `UTC` or a full name in quotes, such as `"Asia/Manila"`. |
| Confirm | `confirm("Apply to 5 routers?")` stops and asks before going on. |

**Group B: understanding configurations and tables**

| Feature | What it does |
|---|---|
| Configuration as an object | `cfg.interfaces`, `cfg.section("router ospf")`, `cfg.find(...)` instead of text search. |
| Audit rules | `rule "no telnet on vty" for d: ...` then `audit(devices)` gives pass or fail per device. |
| Templates | One configuration template, filled per device from the inventory. |
| Route lookup | `routes.lookup(10.20.30.101)` gives the route a device would use, longest match first. |
| Access-list test | `acl.permits(src, dst, port)` says whether a list lets the traffic pass, and which line decides. |
| Log events | Device logs read as events with time, severity and message code, ready to filter and count. |
| Topology | `neighbors(d)` from CDP and LLDP, `topology(devices)` as a graph, `path(a, b)`, export to a drawing. |
| Address planning | Next free subnet in a block, summarise a list of subnets, mask and wildcard conversion. |

**Group C: more ways to talk to equipment**

| Feature | What it does |
|---|---|
| Serial console | `serial("COM3")` for recovery work on the console port. |
| Device APIs | RESTCONF and NETCONF sessions, results as tables. |
| Meraki | Built-in session to the Meraki Dashboard API. |
| Any web API | `http_get(url)` with JSON turned into a table. |
| More platforms | Each platform is a module: IOS-XE first, then ASA, AireOS, NX-OS, others later. |
| Inventory sources | CSV, Excel, YAML, or the API of a monitoring or inventory system. |

**Group D: watching and listening**

| Feature | What it does |
|---|---|
| Live watch | `watch ping(host) every 1s` draws loss and latency live in the terminal. |
| Alert rule | `alert when loss > 5pct for 3min:` then email or webhook. |
| Listeners | Receive syslog, SNMP traps or NetFlow: `on syslog from devices matching "UPDOWN":`. |
| Capture files | Read a `.pcap` file as a table of packets and filter it. |
| Service checks | Certificate days left, web response time, DNS, NTP, a SIP reply from a voice gateway. |

**Group E: more telecom**

| Feature | What it does |
|---|---|
| More units | dBi, dBW, nm, ms, pps, erlangs, with the same checking. |
| Optical readings | `optics(d)` gives transmit and receive levels per port against their limits. |
| Fibre budget | Loss per km by wavelength, connectors and splices, margin left. |
| Radio | Antenna gain, radiated power (EIRP), rain fade, expected availability of a hop. |
| Marking names | `EF`, `AF41` and the other DSCP names as values, converted to numbers. |
| Port names | `port_of("ssh")` gives 22, and the reverse. |
| Erlang C | Queue sizing for a call centre or help desk. |

**Group F: results**

| Feature | What it does |
|---|---|
| Report | Tables and charts to Word, PDF or HTML from a template. |
| Mail | Send a result by email. |

Listeners (group D) and capture reading are the heaviest items. Rain fade and
hop availability need the ITU reference tables and are estimates, not
guarantees.

## How it is built: reuse first

The device, SNMP and parsing commands are thin layers over proven Python
packages. Examples are Paramiko or Netmiko for SSH, an SNMP library, the
`ipaddress` module and the public show-command templates. Bogolang does not
rewrite them. The one-file bundler is also an existing tool.

**Native compilation: withdrawn on 2026-11-20.** From 2026-11-16 to
2026-11-19 Bogolang compiled its code to native code with two existing
tools, mypyc and Zig. The owner removed it: a `.bogo` file is run directly,
as Python runs a `.py` file. The history is in `DESIGN.md`, sections 13, 20
and 53.

## What will be done (proposed order, not yet approved)

1. **Design.** First the compiler proof test (mypyc with Zig on Windows and
   Linux). Then write the language specification: grammar, type rules, the
   network types, the built-in commands, how Bogolang and Python call each
   other. The owner approves it before any code.
2. **Core.** Read a `.bogo` file, check it, run it on the Python engine.
   `bogo run`, `bogo check`. Editions, engine choice, project environments
   (section 9) and the tests on several Python versions are built in from
   this step, because they are hard to add later.
3. **Network types and units.** Section 1, and the extra units of group E.
4. **Reach and device commands.** Sections 2 and 3, and group A (run record,
   snapshot, wait and retry, replay, jump host, time zones, work windows,
   confirm).
5. **Safety rules.** Section 4.
6. **Native compilation.** Built, then removed on 2026-11-20.
7. **Configurations and tables.** Group B.
8. **Telecom maths, output and results.** Sections 5 and 6, groups E and F.
9. **More ways to connect.** Group C.
10. **Watching and listening.** Group D. The heaviest group, so it comes
    last.
11. **Installer with the engine inside** (Windows, Linux),
    one-file builder, shell, formatter, test runner.
12. **Examples, documentation, VS Code support.** Then publish the installer
    and the PyPI starter.

Tests are written with each step, not at the end.

All twelve steps make the first version. That is a large first version. The
order is chosen so that Bogolang is already useful for real device work at
the end of step 5, long before step 12.

## What it will not be

- Not independent of Python. The Python engine is inside.
- Not faster than Python. Bogolang code runs on the Python engine at
  Python's speed. Network scripts spend their time waiting on devices, so
  this matters little there.
- Not as mature as a language with a ten-year team behind it. The first
  version is a working language, tested on real network tasks.

## Open decisions

- The exact syntax of each feature. Settled in the design step.
- Which devices come first (Cisco IOS-XE is the natural start).
- Short command: `bogo` is proposed. Check for a clash with the existing
  `bogo` package on PyPI (a Vietnamese keyboard library).
- File extension: `.bogo` is proposed.
- The size of the installer, to be measured again now that the compiler
  is out of it.
- Licence: decided on 2026-11-18. The owner asked for the same freedoms as
  Python gives: free to use, change and share, also inside closed products.
  The text is the MIT licence, in the file `LICENSE`. Python's own licence
  text names its foundation and Python itself, so it was not reused.
- Reserve the name on PyPI and GitHub (the owner's accounts, the owner's call).
- Where the code lives. This folder is on a company drive.

## Where this came from

The plan started on 2026-11-16. The rest was decided the same day: the name, the
"full language on the Python engine" choice, the network and telecom focus,
the engine installed with Bogolang, and upgrades. The plan was checked for
accuracy and consistency that day too. Names checked and rejected because
they were taken: Krait, Naja, Bogo (alone).
