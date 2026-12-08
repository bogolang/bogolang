# Bogolang design, version 1.0

Date: 2026-11-16. Status: approved by Bernard on 2026-11-16. Steps 2 to 9
are built to it. Sections 15 to 27 list what building them taught.

This document is step 1 of the plan in `README.md`. It says how Bogolang
works, precisely enough to build it. The lines marked **To approve** show
the choices that were put to Bernard. He approved points 1 to 9 of section
14. Point 10 was closed the same day: the Linux proof test ran on a test VM
of the Proxmox lab and passed.

A later change to this design is written here first, with its date, and
approved by Bernard before the code follows.

## 1. The rules the design obeys

These come from the decisions in the README.

1. Bogolang is a full language. The user never types `python` or `pip`.
2. The Python engine is inside, unmodified. Every Python package works.
3. Python's syntax stays valid. Bogolang adds to it, it removes nothing.
4. Every value in Bogolang code has a type known before the program runs.
5. Bogolang code is compiled to native code. It also runs uncompiled, with
   the same result.
6. Device access is read-only unless the script says otherwise. A change
   needs a rollback.
7. Reuse existing tools. Write only what does not exist.

## 2. How a program runs

A `.bogo` file goes through five stages.

| Stage | What happens | Built on |
|---|---|---|
| 1. Read | The network literals and the new statements are found and rewritten into ordinary typed Python. | Written for Bogolang |
| 2. Parse | The result is parsed as Python. | Python's own parser |
| 3. Check | Types are checked. Then the Bogolang rules are checked: units, rollback, secrets, read-only. | mypy for types, Bogolang for its own rules |
| 4. Compile | The typed Python is compiled to native code and kept for next time. | mypyc and Zig |
| 5. Run | The program runs on the private Python engine. | CPython |

The important choice is in stage 1. Bogolang does not have its own complete
parser. It rewrites only what it adds, and Python's parser does the rest.
This keeps Bogolang small, and it means a new Python version brings its new
syntax to Bogolang with little work.

Every error message points to the line and column of the `.bogo` file, never
to the rewritten Python. Stage 1 keeps a map between the two.

If stage 4 fails on a machine, stage 5 runs the uncompiled Python. The
program still works, only slower. `bogo run` says which mode was used.

**Run now, compile for next time.** The proof test (section 13) measured
about 18 seconds to compile one file. Waiting 18 seconds after every edit
would make Bogolang unpleasant to use. So `bogo run` does not wait: a new or
changed file runs uncompiled at once, and is compiled in the background. The
next run uses the compiled code. `bogo build` and `bogo run --compiled`
compile first and then run.

**To approve:** the "rewrite, then let Python parse" approach, and "run now,
compile for next time".

## 3. What Bogolang adds to the text of a program

### 3.1 Bare literals

Recognised only outside strings and comments, and only in decimal numbers.

| Written | Type | Rule |
|---|---|---|
| `10.20.30.101` | `IP` | Four numbers 0 to 255 |
| `10.20.30.0/24` | `Net` | Address, `/`, prefix 0 to 32, no spaces. The host part must be zero. |
| `10.20.30.101/24` | `IfAddr` | An address with its prefix, as on an interface |
| `00:1a:2b:3c:4d:5e` | `MAC` | Six pairs of hex digits |
| `20Mbps` | `Rate` | bps, kbps, Mbps, Gbps |
| `5s` | `Duration` | ms, s, min, h, d |
| `12.4km` | `Distance` | m, km |
| `-18.5dBm` | `Power` | dBm, dBW, mW, W |
| `2.5dB` | `Gain` | dB, dBi |
| `5.8GHz` | `Frequency` | Hz, kHz, MHz, GHz |
| `1550nm` | `Wavelength` | nm |
| `100MB` | `Size` | B, kB, MB, GB, and KiB, MiB, GiB |
| `5pct` | `Percent` | pct |
| `2.4erl` | `Traffic` | erl (erlangs) |
| `1500pps` | `PacketRate` | pps |

A number followed at once by a unit is one literal. `5 s` with a space is
not. A unit that is not in the table is an error, with the nearest known unit
suggested.

### 3.2 Prefixed strings

For values that would clash with Python if written bare.

| Written | Type |
|---|---|
| `intf"Gi1/0/24"` | `Intf` |
| `vlan"10-20,30"` | `VlanSet` |
| `ip"2001:db8::1"`, `ip"2001:db8::/32"` | `IP`, `Net` (IPv6) |
| `mac"001a.2b3c.4d5e"` | `MAC` (Cisco dotted form) |
| `time"02:00"` | `ClockTime` |

All of them are checked when the program is checked, not when it runs. A
wrong address is found before any device is touched.

### 3.3 New statements

The new words (`where`, `parallel`, `change`, `apply`, `rollback`, `verify`,
`every`, `wait`, `retry`, `only`, `watch`, `alert`, `on`, `rule`) are special
only in the positions shown. Anywhere else they are ordinary names.

```
for NAME in EXPR [where EXPR] [parallel NUMBER]:
    BLOCK

change on EXPR [revert_after DURATION]:
    apply:
        DEVICE TEXT
    rollback:
        DEVICE TEXT
    verify:
        EXPR            (one per line, each must be true)

every DURATION:
    BLOCK

wait until EXPR timeout DURATION [every DURATION]

retry NUMBER [every DURATION]:
    BLOCK

only between CLOCKTIME and CLOCKTIME ZONE:      (ZONE is UTC or a quoted zone name)
    BLOCK

watch EXPR every DURATION

alert when EXPR for DURATION:
    BLOCK

on syslog|trap|netflow from EXPR [matching STRING] [as NAME]:
    BLOCK

rule STRING for NAME:
    EXPR            (one per line, each must be true)
```

**To approve:** the literal table, the prefixed strings and the statement
list.

## 4. Types

### 4.1 What "a type on every line" means

Proposed reading of the decision:

- Every function says the type of each input and of its result.
- A variable takes the type of its first value. `net = 10.20.30.0/24` is a
  `Net` and stays one. Giving it a text value later is an error.
- A variable with no first value must be declared: `count: int`.
- Nothing may have the type "unknown".

```
def free_hosts(net: Net, used: list[IP]) -> int:
    total = net.size - 2            # int, taken from the value
    return total - len(used)
```

**To approve:** this reading. The stricter alternative is a written type on
every variable as well, for example `total: int = net.size - 2`.

### 4.2 Values coming from Python packages

A package that has types is used as it is. A package with no types returns
values Bogolang knows nothing about. Such a value must be given a type on the
line where it enters Bogolang code:

```
import somepackage
count: int = somepackage.read_count()
```

Bogolang checks at that point, when the program runs, that the value really
is an `int`. If not, the program stops there with a clear message. This is
the only place where a type is checked while running. For a container such
as `list[int]` only the outside is checked by default, because checking
every item of a large list costs time.

### 4.3 The unit rules

Each kind of quantity is its own type. The allowed sums are fixed.

| Operation | Result |
|---|---|
| `Power - Power` | `Gain` (two levels in dBm differ by a number of dB) |
| `Power + Gain`, `Power - Gain` | `Power` |
| `Gain + Gain`, `Gain - Gain` | `Gain` |
| `Power + Power` | Refused. Use `combine(a, b)`. |
| `Rate + Rate`, `Rate - Rate` | `Rate` |
| `Rate * Duration` | `Size` |
| `Size / Duration` | `Rate` |
| `Size / Rate` | `Duration` |
| `Distance / Distance`, and any quantity divided by its own kind | `float` |
| quantity `*` or `/` a plain number | the same quantity |
| `Frequency` to `Wavelength` | By `.wavelength` and `.frequency`, never by itself |
| Comparison (`<`, `>`, `==`) | Only between two values of the same kind |
| Anything else | Refused before the program runs |

Prefixes are handled for the user. `1Gbps + 500Mbps` is `1.5Gbps`.
`Mbps` (bits) and `MB` (bytes) are different kinds. `Size` and `Rate` convert
between them with the factor 8, so `100MB / 10s` is `80Mbps`.

How this is built: each kind is a class whose operators are typed. The type
checker then refuses `Rate + Power` by itself. No separate unit checker is
written.

### 4.4 Address types

| Expression | Result |
|---|---|
| `IP in Net` | `bool` |
| `Net.split(26)` | `list[Net]` |
| `Net.overlaps(Net)` | `bool` |
| `Net.hosts` | all usable addresses |
| `Net.size`, `Net.mask`, `Net.wildcard`, `Net.broadcast` | `int`, `IP`, `IP`, `IP` |
| `IP + int` | `IP` (the next addresses) |
| `IfAddr.ip`, `IfAddr.net` | `IP`, `Net` |
| `summarize(list[Net])` | `list[Net]` |
| `VlanSet` with `in`, `+`, `-` | membership, union, difference |

These sit on Python's `ipaddress` module.

### 4.5 Secrets

`Secret` is a type with no way out. It has no text form: printing it shows
`<secret>`. The checker refuses a program that passes a `Secret` to `print`,
to a log, to a file, to `export` or into text. A `Secret` can only be passed
to the built-in session functions. Passing it to a Python package needs the
explicit call `.reveal()`, which the checker lists in its report so it can be
reviewed.

**To approve:** the unit table and the `.reveal()` rule.

## 5. Built-in functions

All are functions with brackets. In `bogo shell` the brackets may be left
out. A function marked "changes" is refused outside a `change` block.

### 5.1 Reach and lookup

| Function | Result |
|---|---|
| `ping(host: IP | Device, count: int = 5, timeout: Duration = 2s)` | `PingResult` with `.loss: Percent`, `.avg`, `.min`, `.max: Duration` |
| `tcping(host: IP | Device, port: int, timeout: Duration = 2s)` | `bool` |
| `trace(host: IP | Device)` | `list[Hop]` |
| `resolve(name: str)`, `resolve(ip: IP)` | `list[IP]`, `str` |
| `scan(net: Net, allow_large: bool = False)` | `list[IP]` |
| `vendor(mac: MAC)` | `str` |
| `now(zone: str = "local")` | `Moment`, a date and time that knows its zone |

### 5.2 Devices

| Function | Result |
|---|---|
| `inventory(path: str)` | `list[Device]` |
| `ssh(d: Device, via: Device | None = None)` | `Session` |
| `serial(port_name: str, speed: int = 9600)` | `Session` |
| `Session.show(command: str)` | `Output` |
| `Output.table()` | `Table` |
| `Output.text` | `str` |
| `snmp_get(d: Device, oid: str)`, `snmp_walk(d: Device, oid: str)` | `SnmpValue`, `list[SnmpValue]` |
| `backup(d: Device)` | `Config` |
| `diff(a: Config, b: Config)` | `ConfigDiff` |
| `snapshot(d: Device)`, `compare(a: Snapshot, b: Snapshot)` | `Snapshot`, `SnapshotDiff` |
| `neighbors(d: Device)` | `list[Neighbor]` |
| `optics(d: Device)` | `list[OpticReading]` |

A `Device` has at least `.name`, `.ip`, `.platform`, `.role`, `.site`. Extra
columns of the inventory file become fields. When the file name is a fixed
text, the checker reads the file's header to know them.

A `Table` row is typed from the layout of the command. `row.status` on a
table that has no such column is an error before the program runs, when the
command is a known one.

### 5.3 Telecom

| Function | Result |
|---|---|
| `combine(a: Power, b: Power)` | `Power` |
| `fspl(distance: Distance, freq: Frequency)` | `Gain` |
| `fresnel(distance: Distance, freq: Frequency, zone: int = 1)` | `Distance` |
| `link_budget(tx: Power, gains: list[Gain], losses: list[Gain], sensitivity: Power)` | `Budget` with `.rx: Power`, `.margin: Gain` |
| `fibre_loss(distance: Distance, wavelength: Wavelength, connectors: int, splices: int)` | `Gain` |
| `eirp(tx: Power, antenna: Gain, cable_loss: Gain)` | `Power` |
| `erlang_b(traffic: Traffic, lines: int)` | `Percent` (blocking) |
| `erlang_c(traffic: Traffic, agents: int)` | `Percent` (waiting) |
| `mos(loss: Percent, delay: Duration, jitter: Duration, codec: str)` | `float` |
| `codec_bandwidth(codec: str)` | `Rate` |
| `port_of(name: str)`, `service_of(port: int)` | `int`, `str` |

### 5.4 Output

| Function | Result |
|---|---|
| `table(rows)` | prints a table |
| `export(rows, path: str)` | writes `.xlsx` or `.csv` by the file ending |
| `report(template: str, path: str, **values)` | writes Word, PDF or HTML |
| `mail(to: str, subject: str, body: str, attach: list[str] | None = None)` | sends an email |
| `confirm(question: str)` | `bool`, asks the person at the keyboard |
| `http_get(url: str)` | `Table` or `dict` |

The remaining functions of groups B, C and D (configuration object, audit,
templates, route and access-list tests, RESTCONF, NETCONF, Meraki, capture
files, service checks) get their exact signatures in an addition to this
document before their step starts. Their behaviour is as described in the
README.

**To approve:** the signatures above.

## 6. How the new statements behave

### 6.1 `for ... where ... parallel`

`where` skips the items for which the condition is false. `parallel 10` runs
the block for up to ten items at the same time.

Rules inside a parallel block:

- A variable given a value inside the block belongs to that one run.
- Variables from outside can be read. A list from outside can be added to.
- `break` and `return` are refused. `continue` skips the current item.
- What a run prints is held and shown as one piece, in the order of the list.
- An error in one run stops that run only. After the loop,
  `last_failures()` gives the list of failed items with the reason. If the
  script does not read it, a summary is printed at the end and `bogo run`
  ends with a failure code.

### 6.2 `change`

The steps, in this order:

1. Refuse if the script is in dry-run mode: print what would be sent, stop.
2. Take a backup of the running configuration.
3. If `revert_after` is given, arm the device's own revert timer.
4. Send the `apply` lines.
5. Evaluate each `verify` line.
6. If all are true: confirm on the device (cancel the timer). Record success.
7. If one is false, or the session is lost: send the `rollback` lines if the
   session is alive. If it is not, the device timer does the rollback. Record
   failure and raise an error.

A `change` with no `rollback`, or with an empty one, is refused by the
checker. A `change` with no `verify` gives a warning.

The lines under `apply` and `rollback` are device text. They keep their own
indentation relative to the block. `{expr}` inserts a Bogolang value, checked
for type. `{{` sends a real brace. A `Secret` cannot be inserted.

Inside the block, `show(...)` runs on the device being changed. Its result
can be tested with `in`, as in `"MTN" in show("interfaces Gi0/0/1 description")`.

### 6.3 Read-only sessions

Outside `change`, `Session.show()` adds the word `show` itself. The general
`Session.run(command)` accepts only commands that begin with `show`, `ping`,
`traceroute`, `dir` or `more`. When the command is a fixed text, the checker
refuses a bad one before the program runs. When it is built while running,
the session refuses it at that moment.

### 6.4 The run record

Every command sent to a device is recorded with the device, the time in
local time and UTC, how long it took, and whether it worked. `bogo run
--record` prints the record at the end, and `--record FILE` writes it to a
file. Secrets never enter it.

### 6.5 The others

| Statement | Behaviour |
|---|---|
| `every 5min:` | Runs the block, waits until five minutes after the start of the last run, repeats until the script is stopped. |
| `wait until X timeout T` | Tests `X` every 5 s (or the `every` value) until true. An error if `T` passes. |
| `retry 3:` | Runs the block. On an error runs it again, three tries in all, then raises the last error. Refused around a `change`. |
| `only between a and b ZONE:` | Runs the block only if the current time in that zone is inside the window. Otherwise an error. With `--dry` it only reports. |
| `watch X every 1s` | Draws the value live in the terminal until stopped. |
| `alert when X for T:` | Inside `every`. Runs the block once when `X` has been true for `T`, and once when it clears. |
| `rule "name" for d:` | Each line is a test on one device `d`. `audit(devices)` runs all rules on the devices and returns pass or fail per device and rule. |

**To approve:** the parallel rules and the order of the `change` steps.

## 7. Working with Python

- `import` works as in Python, for any installed package.
- Bogolang code can call Python and Python can call Bogolang. A compiled
  Bogolang file is an ordinary Python module from Python's side.
- Bogolang's own types are ordinary Python objects. An `IP` can be handed to
  a package that expects an `ipaddress` object with `host.to_python()`.
- The standard `print`, `open`, `len`, `list`, `dict` and the rest of
  Python's built-ins are there, unchanged.

## 8. Editions

- A project states its edition in `bogo.toml`. A single script states it on
  its first line: `edition 2027`.
- Bogolang starts with edition `2027`.
- A newer Bogolang runs every older edition with the meaning it had.
- A change that would alter the meaning of existing code, or remove
  something, can only happen in a new edition, after one edition of warning.
- `bogo fix` rewrites a project to the newest edition.
- A script with no edition is run with the newest one and gets a warning
  that names the line to add.

## 9. A project

```
myproject/
    bogo.toml        the project file
    bogo.lock        exact versions, written by the tool
    main.bogo
    tests/
    .bogo/           the environment and compiled code, made by the tool
```

```
[project]
name = "myproject"
edition = "2027"
engine = "3.14"

[packages]
netmiko = ">=4"
```

`.bogo/` is never shared or saved in version control. `bogo sync` rebuilds it
from `bogo.lock`.

## 10. The tool

| Command | What it does |
|---|---|
| `bogo new NAME` | Create a project |
| `bogo run FILE` | Check, compile if needed, run. Options: `--dry`, `--record [FILE]`, `--no-compile` |
| `bogo check [FILE]` | Check only |
| `bogo build FILE` | Make one file to share |
| `bogo shell` | Interactive prompt |
| `bogo test` | Run the tests, with replay of saved device outputs |
| `bogo fmt` | Tidy the layout |
| `bogo fix` | Rewrite to the newest edition |
| `bogo add`, `bogo remove`, `bogo sync`, `bogo env` | Packages and environment |
| `bogo engine list`, `install`, `use` | Python engines |
| `bogo upgrade`, `bogo version` | Bogolang itself |

## 11. Error messages

One format everywhere: file, line, column, what is wrong, how to fix it.

```
main.bogo:14:9: error: cannot add Rate and Power
    total = speed + level
            ^^^^^^^^^^^^^
    speed is a Rate (20Mbps), level is a Power (-18.5dBm).
```

```
main.bogo:22:1: error: change has no rollback
    change on d:
    ^^^^^^
    Add a "rollback:" block with the lines that undo the "apply:" block.
```

## 12. What this design leaves for later

- The exact signatures of groups B, C and D (see 5.4).
- The layout files that make `.table()` work, command by command. The public
  show-command templates are the starting point.
- The platform modules after IOS-XE.
- The editor support for VS Code.

## 13. Proof tests (2026-11-16)

Run on a Windows 11 PC with Python 3.14, mypy and mypyc 2.4.1 and Zig 0.17.1.
The PC had no C compiler of any kind before the test. The test files are in
the `proof` folder.

### Test 1: the type checker enforces the unit rules. Passed.

Power, gain and rate were written as small typed classes, as in section 4.3.

| Line tested | Result |
|---|---|
| `Rate + Power` | Refused before running |
| `Power + Power` | Refused before running |
| `Power - Power` gives a `Gain` | Accepted |
| `Power - Gain` gives a `Power` | Accepted |

### Test 2: mypyc with Zig on Windows. Passed.

Typed files were compiled to native code with no Microsoft compiler and
nothing installed on the system. The compiled code gave the same results as
the uncompiled code in every test.

| Work | Uncompiled | Compiled | Gain |
|---|---|---|---|
| Arithmetic loop, 5 million turns | 1.389 s | 0.060 s | 23 times faster |
| Unit classes, 2 million gain sums | 2.001 s | 0.251 s | 8 times faster |
| Text work: 400,000 addresses read and tested against a subnet | 0.421 s | 0.222 s | 1.9 times faster |

What the test taught:

- **Two settings are needed on Windows.** mypyc adds options meant for
  Microsoft's compiler, and Zig refuses them. Bogolang must replace them with
  Zig's own, and tell the build to use the GNU style of compiler. Both are a
  few lines.
- **The first compile on a fresh machine took about 15 minutes.** Zig built
  its Windows C library from source, once. The result is kept, about 61 MB.
  The installer must carry this library ready-made, or the first compile on
  every new machine is unusable.
- **After that, one file takes about 18 seconds to compile.** This is the
  reason for "run now, compile for next time" in section 2.
- **The gain depends on the work.** Calculation gains a lot. Text work gains
  little, because the time is spent inside Python's own text functions,
  which are already native.

### Test 3: mypyc with Zig on Linux. Passed.

Run on a new test VM of the Proxmox lab: Ubuntu 26.04, Python 3.14.4, 2
processor cores, 4 GiB of memory, the same mypyc 2.4.1 and Zig 0.17.1. The
VM had no C compiler before or during the test. Test 1 gave the same result
there. Compiled and uncompiled code gave the same results.

| Work | Uncompiled | Compiled | Gain |
|---|---|---|---|
| Arithmetic loop, 5 million turns | 0.449 s | 0.023 s | 19 times faster |
| Unit classes, 2 million gain sums | 0.518 s | 0.083 s | 6 times faster |
| Text work: 400,000 addresses read and tested against a subnet | 0.189 s | 0.100 s | 1.9 times faster |

What the test taught:

- **One setting is needed on Linux.** Ubuntu's Python hands the linker some
  options that only its usual linker knows, and Zig refuses them. Bogolang
  must give its own link command. It is one line.
- **Python's header files are needed.** Ubuntu keeps them in a separate
  package. Bogolang's own engine must carry them.
- **Compiling is much quicker than on the Windows PC.** The first compile
  took 19 seconds, with Zig building its library (59 MB) in that time. Later
  compiles took 2 to 3 seconds. The 15 minutes and 18 seconds measured on
  Windows are therefore not a fixed cost of the method. The likely cause is
  the slow start of each program on that PC, for example its antivirus. That
  is an inference, not measured.

### Conclusion

mypyc with Zig works on Windows and on Linux with no compiler installed. The
compiler choice stands. "Run now, compile for next time" stays, because some
Windows machines will compile slowly.

## 14. What Bernard was asked to approve

Points 1 to 9 were approved on 2026-11-16. Point 10 was closed the same day:
the test ran on a test VM of the Proxmox lab.

| # | Point | Section |
|---|---|---|
| 1 | Rewrite the additions, then let Python's parser do the rest | 2 |
| 2 | The literal table, the prefixed strings, the statement list | 3 |
| 3 | The reading of "a type on every line" | 4.1 |
| 4 | Values from untyped packages get a type where they enter | 4.2 |
| 5 | The unit table, and `.reveal()` for secrets | 4.3, 4.5 |
| 6 | The function signatures | 5 |
| 7 | The parallel rules and the order of the `change` steps | 6 |
| 8 | Edition `2027` as the starting edition, and the project layout | 8, 9 |
| 9 | Run now, compile for next time | 2 |
| 10 | Where to run the Linux half of the proof test | 13 |

## 15. Notes from building step 2 (2026-11-16)

### 15.1 How section 4.2 is built

The type checker already does what 4.2 asks before the program runs. It
refuses a value of unknown type, except on a line that gives it a type.

It does not report which lines those are. So the test that runs with the
program is placed on every line of the form `name: type = value`, unless the
value is written out in the program, as a number, a text or a list is. Lines
inside a class body are left alone, because there the value is often a
description of a field. The cost is one small test on lines that did not
strictly need it. Under the reading of 4.1 such lines are few.

### 15.2 A written `Any` is refused

Rule 4 of section 1 says nothing may have an unknown type. So a program that
writes the type `Any` itself is refused.

### 15.3 Open question: an object from a package with no types

A value such as a number or a text enters Bogolang on one line and is typed
from then on. An object is different. A connection object from a package with
no types has to be kept and called many times, and Bogolang has no type to
give it. Today such an object cannot be used. This does not touch packages
that have types, which the common ones do.

Proposal: one type, `Untyped`, for exactly this case.

```
conn: Untyped = oldpackage.connect("10.20.30.101")
banner: str = conn.read_banner()
conn.close()
```

- An `Untyped` value may be called and read from.
- Each result must be given a type on its own line, like any value from code
  with no types.
- It cannot be passed to Bogolang functions that ask for a real type.
- `bogo check` lists every `Untyped` line, so they can be reviewed.

**Approved by Bernard on 2026-11-16. Built on 2026-11-17.** Section 18.4
says how.

## 16. Notes from building step 3 (2026-11-16)

### 16.1 How the built-in names reach a program

The checker adds one line to each generated file. That line imports the
built-in types. It goes after the docstring and the `__future__` imports,
which Python wants first. Error messages and tracebacks are corrected for it,
so they still show the lines of the `.bogo` file.

### 16.2 Limits found

- **A literal inside the `{}` of an f-string is not recognised.** Write the
  value in a variable first.
- **`==` between two different kinds is not refused before running.** It is
  simply false. `<` and `>` between two kinds are refused, as section 4.3
  asks. The type checker does not test `==` on classes that define their own
  equality, and these must. A check of Bogolang's own could close this gap.
- **The edition line must come before a docstring.** It has to be the first
  line that is not blank and not a comment.

### 16.3 Choices made while building

- `str()` of a quantity picks the largest unit in which the number is at
  least 1: `1.5Gbps`, `250ms`. Power always prints in dBm and gain in dB.
- An interface name is matched as IOS does: `Gi1/0/24`, `Gig1/0/24` and
  `GigabitEthernet1/0/24` are the same interface.
- `Net("10.1.1.0")` with no prefix is refused. Python would take it as a /32
  without saying so.
- A minus sign before a literal belongs to it when nothing stands on its
  left: `-18.5dBm`, `return -3dB`. After a value it is a subtraction:
  `a - 3dB`.

### 16.4 Open question for step 4: built-in function names

The built-in types have capital names (`Net`, `Power`) and rarely clash with
names in a program. Step 4 adds functions with common short names: `ping`,
`scan`, `table`, `diff`, `backup`. A program that also uses one of these as a
variable name, such as `table = ...`, would be refused by the type checker.
Python's own built-ins do not have this problem, because a program may reuse
their names.

Two ways to settle it:

1. Keep the short names and accept that a program cannot reuse them. Simple,
   and the error message can say so.
2. Make the built-in functions behave like Python's built-ins, so a program
   may reuse the names. This needs more work in the checker.

**Bernard approved option 1 on 2026-11-16. Option 2 was then reached at
no extra cost,** so it is what was built. The line that imports the built-in
names leaves out every name the file defines itself at its top level. A
program may therefore have its own `table`, `scan` or `Device`, exactly as it
may reuse a Python built-in. Inside a function a local name always wins. The
one case left: a file that defines its own `Net` or `Power` cannot also write
the matching literal.

## 17. Notes from building step 4, first part (2026-11-16)

### 17.1 What is built

| Area | Built |
|---|---|
| Reach | `ping`, `tcping`, `trace`, `resolve`, `scan`, `now` |
| Devices | `inventory`, `ssh`, `Session.show`, `Session.run`, `Output`, `.table()`, `backup`, `diff` |
| Statements | `for ... where ... parallel`, `wait until`, `retry`, `only between`, `every` |
| Group A | Run record, replay of saved outputs, time zones, work windows, `confirm`, wait and retry |
| Tool | `bogo run --record`, `--record-file`, `--replay`, `--save-replay`, `--yes`; `bogo login`, `bogo logout` |

Everything was tested on saved outputs and on the loopback address. The
tests contact no device of the network.

### 17.2 What is left for the second part of step 4

- Done on 2026-11-17: `snmp_get` and `snmp_walk`, `snapshot` and `compare`,
  `ssh(d, via=jump)`. See section 18.
- Done on 2026-11-17: the MAC vendor list for `vendor()`. It is the public
  list of the IEEE, 40,509 makers, kept in `bogolang/data/oui.tsv`.
- Done on 2026-11-17: the `Untyped` type of section 15.3.
- Done on 2026-11-17: a first run against a real device, on Bernard's word.
  Bernard stored the login with `bogo login` and ran the program himself.
  One command, `show version`, on one IOS-XE 17.8.1 switch (C9500-16X). The
  output came back whole and the run record showed one line, `ok`. The part
  of the code that opens a real SSH session, about 20 lines, still has no
  automatic test. Not tried live yet: the enable step, `.table()`, a
  parallel loop over several devices, IOS 15, ASA and AireOS.

### 17.3 Differences from the approved design

- **Two options for the run record.** `--record` shows it and
  `--record-file FILE` writes it. One option that takes an optional file
  name would swallow the name of the program.
- **Table rows are not checked before running.** Section 5.2 says a wrong
  column name is an error before the run when the command is a known one.
  Today `row.status` is checked when the program runs, and the error lists
  the columns that exist. Extra inventory columns are in `d.extra["name"]`,
  not fields. Both can be done later by generating a small type for each
  known command.
- **Abbreviated commands are refused.** `sh run` is not accepted: the first
  word must be `show`, `ping`, `traceroute`, `dir` or `more` in full. A pipe
  to `redirect`, `tee` or `append` is refused too, because it writes a file
  on the device.
- **The login.** It is kept in the protected store of the operating system,
  under a name. A device chooses its login with a `login` column in the
  inventory. It is never read from a file, a variable or the program.

### 17.4 Limits found

- **Variables in a parallel block.** The design says a variable given a value
  inside the block belongs to that one run. That holds when the program
  runs. The check does not yet refuse a program that reads such a variable
  after the loop, or that changes an outside variable with `=` inside the
  block. Such a program passes the check and stops when it runs.
- **`ping` or `traceroute` typed with no address** in `Session.run` may wait
  for ever on a real device, because IOS then asks its own questions.
- **Python 3.15 on Windows.** The device commands need Netmiko, and one of
  its packages has no build for Python 3.15 on Windows yet. The other 233
  tests pass there.
- **Values of loose type are refused.** `globals()` and other functions that
  return a container of unknown values must be given a type on their line.
  This follows from section 4.2 and surprised one of the test programs.
- **Error positions on a rewritten statement** show the whole line, not the
  exact word.

## 18. Notes from building step 4, second part (2026-11-17)

Bernard asked for this part on 2026-11-17. The choices below fill details
that the approved design left open. **Bernard approved every choice marked
"choice" in 18.1 to 18.4 on 2026-11-17.**

### 18.1 SNMP

- `snmp_get(d, oid)` gives one `SnmpValue`. `snmp_walk(d, oid)` gives a list.
  Both take an optional `timeout`, 2 seconds by default.
- An `SnmpValue` has `.oid`, `.kind`, `.text` and `.number`. The kinds are
  integer, counter, gauge, timeticks, text, bytes, oid and ip. `.number` on a
  value that is not a number is an error.
- A get on an OID the device does not have is an error (`LookupError`).
- **Choice: OIDs are written in numbers.** A name from a MIB is refused with
  an example. Names can be added later with a small list of common ones.
- **Choice: the SNMP login is stored like the device login.** `bogo login
  --snmp PROFILE` asks for version 2c or 3 and stores the answers in the
  protected store of the operating system. A device chooses its SNMP login
  with an `snmp` column in the inventory. A community or password is never
  written in a program, a message, the run record or a saved output.
- **Choice: a version 3 password shorter than 8 characters is refused**, as
  devices refuse it too.
- Replay: with `--replay`, values are read from `snmp.txt` in the folder of
  the device, one value per line. `--save-replay` writes that file.
- Each call is one line of the run record.
- The package used is pysnmp. It is installed with Bogolang.
- Tried on a real device on 2026-11-17, run by Bernard: version 3 with SHA
  and AES on one IOS-XE 17.8.1 switch. Two gets and one walk of 42 values
  came back right, each as one line of the run record. Version 2c is not
  tried yet.
- A fact to know when reading uptime by SNMP: `sysUpTime` counts in
  hundredths of a second in 32 bits and starts again at zero after 497
  days. The switch had been up for 654 days and answered 157 days. Bogolang
  shows what the device sends.

### 18.2 Snapshot and compare

- `snapshot(d)` opens one session and reads four things. On IOS and IOS-XE:
  `show ip route`, `show cdp neighbors detail`, `show ip interface brief`
  and `show running-config`. On ASA: `show route`, `show interface ip brief`
  and `show running-config`, with no neighbours.
- **Choice: other platforms are refused for now**, with the list of the
  supported ones.
- **Choice: a snapshot can be saved and read back.** `s.save("file.json")`
  and `load_snapshot("file.json")`. The work between "before" and "after"
  often outlasts one run of a program. The file holds the configuration.
- `compare(before, after)` gives a `SnapshotDiff`. It has the routes and
  neighbours added and removed, the interfaces added, removed and changed,
  and the configuration difference. Printed, it is a short report by
  section, or `No difference.`.
- What changes by itself is not compared: route age, hold times, and the
  configuration lines that `diff` already leaves out.
- **Choice: a route is the same route when its table, protocol, network,
  prefix length and next hop are the same.** A change of metric alone is not
  reported.
- Tried on a real device on 2026-11-17, run by Bernard, on the same switch:
  two snapshots one second apart (3 routes, 1 neighbour, 30 interfaces, 538
  configuration lines), saved, read back and compared: `No difference.`.
  The run record showed the 8 commands, all `ok`.
- Not tried on a real device: a comparison that finds a real change, an
  ASA, a device with CDP turned off, a router with VRFs (the plain command
  reads the global table only).

### 18.3 Jump host

- `ssh(d, via=jump)` logs in to the jump host with the jump host's own
  login, then opens the session to the device through it.
- **Limit: the jump host must be an SSH server that allows forwarding.** A
  Linux server does. A Cisco router or switch does not, and the error says
  so.
- An unknown host key of the jump host is accepted. Netmiko makes the same
  choice for the device itself. Strict host keys are a later option for
  both.
- With `--replay`, the jump host is not contacted.
- Not tried on a real jump host.

### 18.4 The `Untyped` type

- Built as section 15.3 says. An `Untyped` object may be called, read from,
  written to, indexed, looped over and used in a `with` block.
- A result gets its type on a line of its own, with a new name:
  `banner: str = conn.banner()`. That line is tested when the program runs.
- Refused before the run: passing an `Untyped` value where a type is asked,
  arithmetic on it, and giving it to a variable that already has a type.
- **Difference from 15.3:** `if conn.is_up():` and `conn.count() == 7` are
  accepted, and they act on the real value. The checker underneath cannot
  refuse them.
- `bogo check` lists every line that declares an `Untyped` object.

### 18.5 Limit found on the test VM

The test suite grew to 294 tests and needs about 3 GB of memory in one
process, because the type checker runs inside the test process many times.
On the 4 GiB test VM, whose `/tmp` is in memory, a run was killed by the
system. With the temporary files on disk the suite passes. This is a limit
of the tests, not of Bogolang: `bogo check` checks one program per process.

## 19. Notes from building step 5, safe changes (2026-11-17)

Bernard asked for step 5 on 2026-11-17. The `change` block is built to
sections 3.3 and 6.2. The points below fill details those sections left
open. **Bernard approved every point marked "choice" on 2026-11-17.**

The tests use saved outputs and stand-in devices only. A first real change
passed on 2026-11-17, on Bernard's word. Section 19.5 describes it. Any
other real change still needs his word and the exact lines checked against
the release on the device.

### 19.1 What is built

- The block `change on TARGET [revert_after DURATION]:` with `apply`,
  `rollback` and `verify`. The target is a `Device` or an open `Session`.
- The seven steps of section 6.2, in that order.
- `bogo run --dry`.
- Refused before the program runs: no rollback, an empty rollback, no apply
  lines, sections in another order, a section written twice, any other line
  at the level of the sections, a change inside `retry`, a `Secret` put in
  device text, a `{` that is not closed, a `}` alone, an empty `{}`.
- A change with no `verify` gives a warning and still runs.
- Every line sent is a line of the run record, marked `[apply]`,
  `[rollback]` or `[confirm]`.
- The error is a `ChangeError`. It names the device and says whether the
  rollback lines were sent.

### 19.2 Choices

- **Choice: when the change starts.** Nothing is sent while Bogolang reads
  the block. The change starts when the `verify` section opens, or at the
  end of the block when there is none.
- **Choice: what may be put in device text with `{...}`.** Text, whole
  numbers, and the address types: `IP`, `Net`, `IfAddr`, `MAC`, `Intf`,
  `VlanSet`. A quantity such as `20Mbps` is refused, because a device does
  not read it that way. A `Secret` is refused.
- **Choice: every line under `apply` and `rollback` is device text**, a line
  that starts with `#` included. There are no Bogolang comments there. In
  `verify`, a `#` line is a comment.
- **Choice: where the backup goes.** In a folder `backups` beside the
  program, one file per change, named with the device and the UTC time. It
  holds the configuration, so it is kept as carefully as any backup. With
  `--replay` no file is written.
- **Choice: a refused line.** A device answer of "Invalid input",
  "Incomplete command", "Ambiguous command" or "Unknown command" stops the
  sending at that line and starts the rollback.
- **Choice: platforms.** A change works on IOS, IOS-XE, ASA and NX-OS.
  AireOS and others are refused for now.
- **Choice: the device timer.** `revert_after` works on IOS and IOS-XE only
  and needs at least one minute. Bogolang opens configuration mode with
  `configure terminal revert timer N` and sends `configure confirm` after a
  success, and after a rollback that worked. The device must have its
  configuration archive set up, or it refuses the timer. In that case
  nothing has been sent yet, and the change stops there.
- **Choice: a stop from outside.** If the program is stopped while a change
  is applied (Ctrl+C), the rollback lines are sent before it ends.
- **Choice: with `--replay`** nothing is sent. The lines go to the run
  record, and `verify` reads the saved outputs.
- **Choice: in a dry run** no session is opened for the change and no
  `verify` line is run. An `only between` block outside its hours is skipped
  with a message.

### 19.3 What the independent tests found

An Opus agent wrote 61 tests from the rules, before reading the code. One
fault was found and fixed: in a block with no `verify`, a stop from outside
during `apply` left the device without the rollback. Two smaller points were
mended after its report. The command that sets the timer is now in the run
record. A rollback that worked is reported as sent even when the timer
could not be stopped afterwards, with a sentence that says so.

### 19.4 Limits

- **The timer commands have never been accepted by a real device.** The two commands
  come from Cisco's "configuration rollback confirmed change" feature. They
  must be checked on the exact release before `revert_after` is trusted.
- **When a device refuses one line of several**, the run record marks all
  the apply lines as failed, with the device's answer. It does not show
  which lines went in before the refused one. The rollback is sent in every
  case.
- **A warning from the device that is not a refusal** is not noticed. The
  `verify` lines are the real test.
- **The rules stop accidents. They are not a security wall.** The real limit
  is what the device account is allowed to do, as section 4 of the README
  says. A program can still reach a device with a Python package and change
  it outside a `change` block.
- **Fixed commands in `Session.run`** are still refused when the program
  runs, not before (section 6.3).
- **The test suite on the 4 GiB test VM** now runs one test file per
  process. In one process it needs more memory than the VM has.

### 19.5 First real change (2026-11-17)

Bernard asked for it and left the choice of the switch to me. I chose an
access switch of the Catalyst 4500 family on IOS-XE 03.06.05.E, and a port
that was shut, with no description and nothing connected. The change was a
description on that port, and its rollback was `no description`. Nothing
was saved to the startup configuration.

- **Trial 1, a test that is false on purpose.** The backup was taken, the
  two apply lines went in, the verify line read the device and was false,
  and the two rollback lines were sent. The program got a `ChangeError` that
  said the rollback lines were sent.
- **Trial 2, add then remove.** One change added the description and its
  test passed. A second change removed it and its test passed.
- **Proof that the device is as before.** A snapshot before and after each
  trial compared as `No difference.`. A separate read of the port afterwards
  showed the same configuration as before, to the byte count.
- The run record listed every line with its mark, and three backup files
  were written beside the program.

What this run did not prove: a device that refuses a line, a lost session,
a Ctrl+C on a real device, the device timer, ASA and NX-OS.

### 19.6 Found on the way: old key exchange

The first switch chosen answered that it had no key exchange in common with
Bogolang. The SSH package underneath (paramiko) dropped the older key
exchanges in its version 4, and many devices still in service offer nothing
else. With paramiko 3.5 the same switch connected at once.

- **Choice, approved by Bernard on 2026-11-17:** Bogolang installs paramiko below version 4. This
  Many networks still run devices that offer only the older key exchanges.
  The cost: Bogolang accepts key exchanges that are no longer considered
  strong. They are only used with a device that offers nothing better.
- Neither switch used today has the configuration archive that the device
  timer needs. Each answered "Archive feature not enabled". So
  `revert_after` cannot be tried on them as they are.
- The error shown for the failed connection was long and came from inside
  the SSH package. A short message in Bogolang's own words is still to do.

## 20. Notes from building step 6, native compilation (2026-11-17)

Bernard asked for step 6 on 2026-11-17. Stage 4 of section 2 is built with
mypyc and Zig, as decided. **Bernard approved every point marked "choice" on 2026-11-17.**

### 20.1 What is built

- `bogo run FILE` runs at once. Files that have compiled code use it. For the
  others a build starts in the background, and the next run uses its result.
- `bogo run --compiled FILE` compiles first, then runs.
- `bogo build [FILE]` compiles and reports. It also tries again a file that
  could not be compiled before.
- Each `bogo run` says its mode on one line of standard error, for example
  `bogo: running compiled (2 of 2 files)`.
- A machine with no compiler, or a file the compiler does not accept, runs
  uncompiled. The program works the same.
- An error in compiled code shows the `.bogo` file and line, like an error
  in uncompiled code.

### 20.2 How it works

- Each `.bogo` file is compiled on its own into one native module.
- The compiled module is kept in a folder `native` beside the generated
  code, under a key. The key is made from the text compiled, the Python
  version, the machine and the Bogolang version. A changed file, a new
  Python or a new Bogolang therefore never loads old code.
- What is compiled is the generated Python with two things done first. The
  parallel loop and the retry block are rebuilt in the text. In the entry
  file, `__name__` is replaced by `"__main__"`, because a compiled module
  cannot be Python's main module.
- That text has other line numbers than the `.bogo` file. A small table,
  kept beside the compiled module, leads each line back.
- The background build works on a copy of the generated code, so the next
  `bogo run` cannot disturb it.

### 20.3 Choices

- **Choice: one module per file.** Calls between two compiled files of a
  program go through Python's normal call. It is simpler and each file is
  rebuilt alone. Compiling a whole program as one unit would be faster
  between files and can come later.
- **Choice: the compiler packages are optional for now.** They install with
  `pip install bogolang[compile]`. The installer of step 11 will carry
  them, as decided.
- **Choice: compiled code is used only when the program's Python is the
  same as the Python Bogolang runs on.** Otherwise the program runs
  uncompiled and the mode line says why. With the private engine of step 11
  the two are always the same.
- **Choice: a file that fails to compile is remembered**, and is not tried
  again at each run. `bogo build` tries it again and shows the reason.

### 20.4 Measured (Windows PC, Python 3.14)

| Work | Uncompiled | Compiled |
|---|---|---|
| Loop of 5 million sums | 1.08 s | 0.05 s |
| 500,000 sums of a power and a gain | 1.07 s | 1.05 s |
| 200,000 addresses built and tested against a subnet | 1.71 s | 1.27 s |

- Compiling one file took about 20 seconds on the Windows PC and a few
  seconds on the Linux VM.
- The very first compile on the Windows PC took about 15 minutes, because
  Zig built its C library once. This matches the proof test. The installer
  must carry that library ready-made.

### 20.5 Limits

- **The built-in types are not compiled.** The unit and address types live
  in Bogolang's own library, which still runs uncompiled. That is why the
  second line of the table shows no gain, where the proof test measured 8
  times with compiled unit classes. Compiling the library itself belongs
  with the installer, step 11.
- **Compiled code is stricter in one way.** It tests the types of values as
  they pass. A value of the wrong type that slipped through uncompiled can
  stop a compiled program with a type error. This is the wanted direction,
  but it is a difference.
- **A parallel block is compiled as loose code.** Its body runs, but gains
  little speed.
- **Two files with the same last name** (`a/net.bogo` and `b/net.bogo`) that
  import each other may fail to compile. They then run uncompiled.
- **The carets under an error line** are not shown in compiled mode. The
  file, the line and its text are.
- **There is no option yet to force uncompiled mode** when compiled code
  exists.
- **Not tried:** a project with its own environment on another Python than
  Bogolang's, and Python 3.15.

## 21. Design of group B: configurations and tables (2026-11-17)

Section 5.4 says that group B gets its exact signatures in an addition to
this document before its step starts. This is that addition. **Bernard
approved sections 21.1 to 21.9 on 2026-11-17.**

Every function below is read-only. Each one that reads a device also works
on saved outputs with `--replay`, and each call is a line of the run record.

### 21.1 Configuration as an object

`backup(d)` already gives a `Config`. One function is added so that a saved
file, such as a nightly backup, can be read with no device:

| Function | Result |
|---|---|
| `load_config(path: str, platform: str = "ios")` | `Config` |

A `Config` gains:

| On a `Config` | Result |
|---|---|
| `cfg.hostname` | `str` |
| `cfg.find(start: str)` | `list[str]`, every line that starts with this text, at any depth |
| `cfg.has(start: str)` | `bool` |
| `cfg.section(start: str)` | `list[Section]`, every block whose first line starts with this text |
| `cfg.interfaces` | `list[InterfaceConfig]` |

A `Section` has `.line` (its first line), `.lines` (the lines under it),
`.find(start)`, `.has(start)` and `.section(start)` for a block inside it.

An `InterfaceConfig` is a `Section` with `.name: Intf`, `.description: str`,
`.shutdown: bool`, `.address: IfAddr | None`, `.mode: str` (`"access"`,
`"trunk"`, `"routed"` or empty), `.access_vlan: int | None` and
`.trunk_vlans: VlanSet | None`.

Blocks are found by indentation, as IOS, IOS-XE, ASA and NX-OS write them.

### 21.2 Audit rules

The statement is the one approved in section 3.3:

```
rule "no telnet on vty" for d:
    not any(v.has("transport input telnet") for v in config.section("line vty"))
    config.has("service password-encryption")

result = audit(devices)
print(result)
```

- Each line of a rule is one test and must give true or false.
- Inside a rule, three names exist: the device (`d` here), `config` (its
  running configuration, read once per device) and `show(...)`.
- A rule may start with `where`, to say which devices it is for:
  `rule "uplinks described" for d where d.role == "router":`.

| Function | Result |
|---|---|
| `audit(devices: list[Device], configs: str = "", parallel: int = 10)` | `AuditResult` |

- With `configs="folder"`, each configuration is read from
  `folder/<device name>.cfg` and no device is contacted. A rule that needs
  `show` then fails for that device, with a sentence that says why.
- An `AuditResult` has `.rows` (one `AuditRow` per device and rule),
  `.failed` (the rows that failed) and `.passed` (true when none failed).
  Printed, it is a table.
- An `AuditRow` has `.device`, `.rule`, `.passed` and `.detail`. The detail
  is the text of the first test that was false, or the error.
- A test that raises an error counts as failed. It does not stop the audit.

### 21.3 Templates

A template is a text file of device lines with holes written `{name}`, the
same form as in a `change` block.

| Function | Result |
|---|---|
| `template(path: str)` | `Template` |
| `Template.fill(d: Device, **values)` | `str`, the lines for that device |

- A hole takes its value from the keyword values first, then from the
  device: `{name}`, `{ip}`, `{site}`, `{role}`, `{platform}` and every
  extra column of the inventory.
- A hole with no value is an error that names the hole and the device.
- `{{` and `}}` are real braces. A `Secret` cannot fill a hole.
- A template has no loops and no conditions. That work is done in Bogolang,
  which is checked.
- In a `change` block, a value of several lines put on a line of its own is
  sent as several lines. So `apply:` can hold just `{t.fill(d)}`.

### 21.4 Route lookup

| Function | Result |
|---|---|
| `routes(source: Device | Snapshot, vrf: str = "")` | `RouteTable` |
| `RouteTable.lookup(ip: IP)` | `Route | None`, the longest match |
| `RouteTable.lookup_all(ip: IP)` | `list[Route]`, every route of that longest match |
| `RouteTable.routes` | `list[Route]` |

A `Route` has `.net: Net`, `.protocol: str`, `.next_hop: IP | None`,
`.interface: str`, `.distance: int` and `.metric: int`. The lookup says what
the routing table says. It does not follow a recursive next hop, and it
knows nothing of policy routing.

### 21.5 Access-list test

| Function | Result |
|---|---|
| `acl(cfg: Config, name: str)` | `Acl` |
| `Acl.permits(src: IP, dst: IP, port: int = 0, protocol: str = "ip")` | `Verdict` |

- A `Verdict` is true when the traffic passes. It has `.permitted`,
  `.line` (the line that decides) and `.number` (its position). When no
  line matches, the line is `implicit deny`.
- First version: IOS and IOS-XE lists, standard and extended, with a name
  or a number. It understands `host`, `any`, wildcard masks, `eq`, `neq`,
  `gt`, `lt`, `range`, and the protocols `ip`, `tcp`, `udp` and `icmp`.
- **A line the test does not understand stops it with an error.** Examples
  are `established`, object groups and time ranges. A wrong "permitted" is
  worse than no answer, so Bogolang never guesses.
- ASA lists come later.

### 21.6 Log events

| Function | Result |
|---|---|
| `logs(d: Device, zone: str = "local")` | `list[LogEvent]`, from `show logging` |
| `read_logs(path: str, zone: str = "local")` | `list[LogEvent]`, from a syslog file |

A `LogEvent` has `.time: Moment | None`, `.device: str`, `.facility: str`,
`.severity: int`, `.mnemonic: str`, `.code: str` (the three together, as in
`LINK-3-UPDOWN`), `.message: str` and `.raw: str`. A device often writes no
year and no zone. The zone is the one given. The year is the current one,
or the one before when that would put the event in the future.

Filtering and counting are plain Bogolang:
`[e for e in events where e.severity <= 3]`.

### 21.7 Topology

| Function | Result |
|---|---|
| `neighbors(d: Device)` | `list[Neighbor]`, from CDP and LLDP together |
| `topology(devices: list[Device], parallel: int = 10)` | `Topology` |
| `Topology.path(a: str, b: str)` | `list[str]`, the device names on the way with the fewest hops |
| `Topology.save(path: str)` | writes `.dot`, `.json` or `.csv` by the file ending |

- A `Neighbor` has `.device` (the local device), `.local_port: Intf`,
  `.name`, `.port`, `.platform`, `.ip: IP | None` and `.source` (`"cdp"` or
  `"lldp"`). A neighbour seen by both is listed once.
- A `Topology` has `.nodes`, `.links` (each with the two names and the two
  ports) and `.failed` (the devices that could not be read).
- `path` counts hops in what CDP and LLDP see. It is not the path a packet
  takes: that depends on routing.
- A `.dot` file opens in Graphviz and in several drawing tools. A finished
  picture drawn by Bogolang itself is left for later.

### 21.8 Address planning

`summarize`, `.mask`, `.wildcard` and `.split` exist since step 3. Added:

| Function | Result |
|---|---|
| `next_free(block: Net, prefix: int, used: list[Net])` | `Net`, the first free subnet of that size in the block; an error when none is left |
| `free_nets(block: Net, used: list[Net])` | `list[Net]`, the free space of the block as the fewest subnets |
| `net_of(address: IP, mask: IP)` | `Net`, from a mask or a wildcard |

### 21.9 Order of building, and tests

Group B is large. It is built in two parts, each tested and shown before the
next:

1. Configuration object, audit rules, templates and address planning. All of
   them work with no device.
2. Route lookup, access-list test, log events and topology.

As before, Fable designs and writes the hard parts (the rule statement, the
access-list test), Opus agents write the rest and the independent tests,
and every test uses saved outputs. A read-only trial on a real device
follows only on Bernard's word.

Approved by Bernard on 2026-11-17.

## 22. Notes from building step 7, first part (2026-11-17)

Built to sections 21.1, 21.2, 21.3 and 21.8: the configuration as an object,
audit rules, templates and address planning. All of it was tested on text
and on saved files. No device was contacted. The 466 tests pass on
Windows and on Linux.

### 22.1 Details filled in while building

Section 21 left these open. **Bernard approved them on 2026-11-17.**

Configuration object:

- Matching looks at the start of a line, ignores the spaces in front and
  takes capitals as written.
- `find` and `section` search at every depth. So
  `cfg.section("address-family")` also finds the blocks under `router bgp`.
- Lines that start with `!`, empty lines and the two header lines of a
  `show running-config` are not content.
- The text of a banner is kept under its banner line and is never searched.
  A banner that holds lines that look like configuration therefore cannot
  give a false match.
- An interface whose name cannot be read is left out of `cfg.interfaces`.
  It is still found with `cfg.section("interface ...")`.
- A trunk with no "allowed vlan" line has `.trunk_vlans` empty (`None`),
  which on IOS means every VLAN.
- `load_config` names the device after the `hostname` line of the file, or
  after the file name when there is none.

Audit rules:

- A comment at the end of a test line is allowed. It is not part of the
  detail shown when the test fails.
- A `where` that raises an error gives a failed row for that device and
  rule. The audit goes on.
- Two rules with the same name stop the program when it runs. This is not
  yet found before the run.
- The name of the device in a rule (`d`), `config` and `show` should not
  also be used for another kind of value at the top of the same file. The
  check then reports a type clash on the rule line.

Templates:

- A hole is a plain name, such as `{vlan}`. An expression is refused when
  the template is read.
- An empty value from the inventory counts as no value, which is an error.
  An empty value given on purpose in `fill(...)` is accepted.
- The holes of a template are checked when the program runs, not before.

Address planning:

- `net_of` reads `255.255.255.255` and `0.0.0.0` as subnet masks.
- A used subnet outside the block is ignored. Subnets that overlap in the
  used list are counted once.

### 22.2 What the independent tests found

An Opus agent wrote 42 tests of the audit rules from section 21.2 before
reading the code. It found two faults, both fixed. A comment at the end of
a test line broke the program, and the same fault was in the `verify` lines
of a `change` block. A `where` that raised an error put its row out of
order.

### 22.3 Not checked on real configurations

The configuration object was tested on configurations written for the
tests, in the style of IOS and IOS-XE. It has not read a real nightly
backup yet. Three things to watch on real files: a banner whose text holds
its own end mark, long VLAN lists wrapped over several lines, and the
layouts of ASA and NX-OS.

## 23. Notes from building step 7, second part (2026-11-17)

Built to sections 21.4 to 21.7: route lookup, the access-list test, log
events and topology. With the first part, group B is complete. The 646
tests pass on Windows and on Linux.

### 23.1 Trial on real nightly backups

On Bernard's word, the 86 configuration files of the nightly backup of
2026-11-08 were copied to a folder outside the project and read from there.
No device was contacted.

- The configuration object read all 86 files, 2,791 interfaces in one
  second, with no error.
- **One fault was found and fixed.** IOS-XE writes some interfaces of a
  stacked pair of switches one space in, right after another interface.
  Six interfaces on each of two core switches were read as part of the
  interface before them. An interface is now never read as inside another.
- Five audit rules ran over the 78 IOS devices: 390 tests, 46 failed, none
  stopped by an error. Three results were checked by hand against the files.
- The access-list test was asked one question of each of the 312 access
  lists in those files. It answered 271 and refused 41, each refusal for a
  reason named in section 21.5. It never failed in another way.
- The wireless controllers and the firewalls write their configuration in
  other layouts. They were left out.

### 23.2 Details filled in while building

Section 21 left these open. **Bernard approved them on 2026-11-17.**

Access-list test:

- **`permits` takes one more value, `src_port`.** Many lists decide by the
  source port, for return traffic and for traffic classes. Without it the
  test had to refuse them.
- With `protocol="ip"`, which is the value when none is given, a line for
  one protocol whose addresses match makes the test stop and ask for the
  protocol. The same holds for a port that was not given.
- A line for another protocol than the one asked is skipped, whatever else
  it holds.
- Entries are put in the order of their sequence numbers when every entry
  has one, as the device does.
- A list written both as a block and as `access-list N` lines is refused:
  the order of its entries is not certain.
- A protocol written as its number (6, 17, 1) is read as tcp, udp, icmp.
- `evaluate`, `dynamic` and every other line that is not understood stop
  the test when they are reached. They are never left out silently.

Route lookup:

- `.protocol` is the code as the device shows it, with its kind: `O`,
  `O IA`, `O E2`, `D EX`. So `r.protocol == "O"` does not match an external
  route.
- When the device shows no distance, it is 1 for a static route and 0 for
  the others.
- A snapshot holds the global table only.

Log events:

- A line is an event when it holds a Cisco message code. ASA codes are read
  too.
- In a file from a syslog server, the device's own time is used when the
  line has one, else the server's.
- A zone written on the line is used only when Bogolang knows it. Otherwise
  the zone given to the function is used.
- Nothing in a log file raises an error. A line that cannot be read is
  skipped.

Topology:

- A cable seen from both ends is one link. Two cables between the same two
  devices are two links. When a neighbour announces its port in a form
  Bogolang cannot read, the two ends stay two one-sided links.
- A neighbour name is matched to an inventory name without its domain and
  without regard to capitals.
- A protocol that is off on a device gives no neighbours from it. It is not
  an error.

### 23.3 What the independent tests found

An Opus agent wrote 139 tests of the access-list test before reading the
code, with a second evaluator of its own, and compared the two on 6,000
random questions over 1,500 random lists. The everyday cases agreed in
full. It found six faults in rare or hand-written forms. All are fixed:
protocol numbers, `evaluate` and `dynamic` lines left out silently, entries
out of sequence order, a list in two forms, and an address with no wildcard
in an extended list.

### 23.4 Limits

- **The access-list test reads the list, not the device.** It does not know
  where a list is applied, in which direction, or what else filters the
  traffic. It knows nothing of ASA lists, IPv6 lists and object groups.
- **Route lookup, log events and topology have read one real device.** On
  2026-11-17, on Bernard's word, one IOS-XE 17.8.1 switch was read with four
  `show` commands: 3 routes with the lookup falling to the default route,
  843 log events all with a readable time, and one CDP neighbour. Other
  releases and platforms may still show forms the tests do not have, above
  all time stamps in logs and the port names LLDP neighbours announce.
- **A device may write its log times in UTC while its clock shows local
  time.** That switch does: its log lines are in UTC and its clock is set
  to WAT. `logs(d, zone="UTC")` is then the right call. Bogolang cannot know
  this from the log lines, because they carry no zone. The setting
  `service timestamps log datetime localtime show-timezone` on the device
  removes the doubt.
- **NX-OS neighbours** often carry a serial number in their name. Such a
  name does not match the inventory and becomes an extra node.
- A finished drawing of the topology is still left for later, as section
  21.7 says.

## 24. Design of step 8: what sections 5.3 and 5.4 left open (2026-11-17)

Step 8 is telecom maths, output and results. Most of it has approved
signatures in sections 5.3 and 5.4, and that part is being built to them.
This section covers the points of groups E and F that have no approved
signature yet. **Bernard approved sections 24.1 to 24.7 on 2026-11-17.**

### 24.1 Small additions to approved signatures (being built)

- `fibre_loss(...)` takes three optional values: `per_km`, `per_connector`
  (0.5 dB when not given) and `per_splice` (0.1 dB). Without `per_km` the
  loss per kilometre comes from the wavelength: 3.0 dB at 850 nm, 1.0 dB at
  1300 nm, 0.35 dB at 1310 nm, 0.22 dB at 1550 nm, 0.25 dB at 1625 nm.
  These are planning values. The real loss is what a measurement says.
- `codec_bandwidth(codec, layer="ip")` counts the voice and the IP, UDP and
  RTP headers. With `layer="ethernet"` it adds the Ethernet header.
- `mos(...)` follows the E-model of ITU-T G.107 in its simplified form. It
  is an estimate.
- `table(rows, columns=None)` and `export(rows, path, columns=None)`: the
  optional `columns` chooses and orders the columns. `export` writes `.csv`
  or `.xlsx`.
- The units of group E (dBi, dBW, nm, ms, pps, erlangs) exist since step 3.

### 24.2 Optical readings

| Function | Result |
|---|---|
| `optics(d: Device)` | `list[OpticReading]`, from `show interfaces transceiver detail` |

An `OpticReading` has `.port: Intf`, `.tx: Power | None`,
`.rx: Power | None`, `.temperature: float | None` (degrees Celsius), the
four limits the device shows (`.rx_low`, `.rx_high`, `.tx_low`, `.tx_high`,
each a `Power` or nothing) and `.status`: `"ok"`, `"low"`, `"high"`,
`"no light"` or `"unknown"`. The status compares the receive level with the
device's own limits. First version: IOS and IOS-XE switches. A port with no
optical reading is left out.

### 24.3 Marking names

| Function | Result |
|---|---|
| `dscp(name: str)` | `int`: `dscp("EF")` gives 46, `dscp("AF41")` gives 34 |
| `dscp_name(value: int)` | `str`: `dscp_name(46)` gives `"EF"` |

Names: `EF`, `AF11` to `AF43`, `CS0` to `CS7`, `default` and `VA`.

### 24.4 Radio estimates

| Function | Result |
|---|---|
| `rain_fade(distance: Distance, freq: Frequency, rain_rate: float, polarization: str = "horizontal")` | `Gain`, the loss that rain adds for 0.01 % of the year |
| `rain_availability(margin: Gain, distance: Distance, freq: Frequency, rain_rate: float, polarization: str = "horizontal", *, latitude: float)` | `Percent`, the share of the year the hop stays up against rain |

- `rain_rate` is in millimetres per hour: the rate passed for 0.01 % of the
  year at the site. The engineer gives it, from the ITU maps or from local
  records. Bogolang carries no rain map.
- The method is ITU-R P.838 for the loss per kilometre and ITU-R P.530 for
  the length of the hop and for other shares of the year.
- **Both are estimates, not guarantees.** They count rain only. They do not
  count fading from multiple paths, obstruction or equipment failure.

### 24.5 Report

| Function | Result |
|---|---|
| `report(template: str, path: str, **values)` | writes the file |
| `chart(rows, x: str, y: str, path: str, kind: str = "line")` | writes a picture of the rows, as `.png` |
| `picture(path: str)` | a value that puts a picture in a report |

- A template is a file with holes written `{name}`, as in section 21.3.
- The ending of `path` chooses the kind. For `.html` the template is an HTML
  file. For `.docx` the template is a Word file, so the engineer keeps his
  own style, logo and cover.
- A value is a text, a number, a list of rows (it becomes a table) or a
  `picture(...)`.
- For `.pdf`, Bogolang makes the Word file and converts it with Microsoft
  Word or LibreOffice, whichever the machine has. With neither, it is an
  error that says so.
- Two packages are added for this: one to write Word files and one to draw
  charts. Both are loaded only when used.

### 24.6 Mail

| Function | Result |
|---|---|
| `mail(to: str, subject: str, body: str, attach: list[str] | None = None)` | sends the email |

- The mail server and its login are stored once with `bogo login --mail`,
  in the protected store of the operating system: server, port, security,
  user, password and the sender address.
- `to` holds one address, or several separated by commas.
- With `bogo run --dry` the mail is shown and not sent.
- Each mail is a line of the run record: the addresses, the subject and
  whether it left. The body is not recorded.
- A mail leaves the computer and cannot be taken back. A program that sends
  one should ask first with `confirm(...)` unless it runs unattended on
  purpose.
- A draft placed in Outlook for the engineer to read and send himself is a
  possible second form. It is not in this version.

### 24.7 Order of building

1. Being built now, to sections 5.3 and 5.4: the telecom functions, `table`
   and `export`.
2. After approval of this section: optical readings, marking names, radio
   estimates, report with charts, mail.

Approved by Bernard on 2026-11-17.

## 25. Notes from building step 8 (2026-11-17)

Built to sections 5.3, 5.4 and 24: the telecom functions, optical readings,
marking names, the rain estimates, `table`, `export`, `report` with `chart`
and `picture`, and `mail`. The 832 tests pass on Windows and on Linux.
No device was contacted, no mail was sent and no PDF was made.

### 25.1 How the numbers were checked

- Each telecom function follows a named formula, written in its help text
  with its source.
- The tests hold published values. Free-space loss: 100.05 dB for 1 km at
  2.4 GHz. First Fresnel zone of 10 km at 5.8 GHz: 11.37 m. Erlang B:
  3.65 % for 10 erlangs on 15 lines. Erlang C: 44.9 % for 10 erlangs with
  12 agents. One G.711 call: 80 kbps at the IP layer.
- The rain coefficients were copied from Recommendation ITU-R P.838-3
  itself, and the formulas were checked against 115 rows of its printed
  table. The length of the hop and the other shares of the year follow
  ITU-R P.530-12.
- I worked three results of a trial program by hand (free-space loss,
  Fresnel zone, rain fade). They agree.

### 25.2 Details filled in while building

Sections 5 and 24 left these open. **Bernard approved them on 2026-11-17.**

Telecom:

- A wavelength between 1295 and 1315 nm is close to both 1300 nm
  (multimode, 1.0 dB per km) and 1310 nm (single-mode, 0.35 dB per km).
  The nearer one is used. Giving `per_km` removes the doubt.
- The call-quality score of G.726 uses the loss figure of G.711, because
  the ITU table gives none for G.726. It is therefore optimistic. G.722 is
  scored as G.711.
- The delay given to `mos` is one way. Twice the jitter is added for the
  jitter buffer.
- `rain_availability` takes the `latitude` of the hop. It must be given
  (changed on 2026-11-17, see section 28). The
  ITU method has one form below 30 degrees and one above.
- A margin larger than the method can judge gives 99.999 %. One smaller
  gives 99 %, to be read as "99 % or less".

Optical readings:

- "no light" means a receive level of -40 dBm or less. A level exactly on a
  limit counts as ok.
- A port with a transmit reading and no receive reading is kept, with the
  status "unknown".

Tables and export:

- The columns of a list of objects are their public values. Lists inside an
  object are not columns.
- A `Secret` always shows as `***`.
- In a `.xlsx` file numbers are written as numbers. A `.csv` file opens
  correctly in Excel with accents.

Report:

- A value given to `report` that the template has no hole for is an error,
  so a misspelt name does not pass unseen.
- A table or a picture needs a paragraph of its own in a Word template.
- A chart reads a column of quantities in one unit, the one its largest
  value prints in, and writes that unit on the axis.

Mail:

- A failed send stops the program with an error and is written in the run
  record.
- Addresses are checked for their form before anything is sent.

### 25.3 Packages added

`openpyxl` (Excel files), `python-docx` (Word files) and `matplotlib`
(charts) are installed with Bogolang. Each is loaded only when it is used.

### 25.4 Limits

- **`optics` has not read a real device.** Its parser was written from the
  known form of the command on Catalyst switches. Another release may word
  its table headers differently, and would then give no readings.
- **`mail` has not talked to a real mail server.** The tests replace the
  one function that does.
- **No PDF has been made.** The conversion needs Microsoft Word or
  LibreOffice, and only the choice between them was tested.
- **The rain figures count rain only**, and the ITU method is stated to
  hold at least up to 40 GHz. Bogolang accepts up to 100 GHz.
- **`mos` is an estimate** from a simplified model. A measurement on the
  link is the real answer.
- The bandwidth of one G.723.1 call (17.07 kbps) was not checked against a
  published table.

## 26. Design of group C: more ways to connect (2026-11-17)

Section 5.4 says group C gets its exact signatures before its step starts.
This is that addition. **Bernard approved sections 26.1 to 26.8 on
2026-11-17, with NETCONF left for later.**

Everything below only reads. A change to a device stays in a `change` block
over SSH or the console. Every call works on saved answers with `--replay`
and is a line of the run record. A token or a key is never written in a
program: it is stored once in the protected store of the operating system.

### 26.1 Stored tokens

| Command | What it does |
|---|---|
| `bogo login --api NAME` | stores a token or an API key under a name |
| `bogo logout --api NAME` | removes it |

A program names the token, for example `token="nms"`. It never holds its
value.

### 26.2 Any web API

| Function | Result |
|---|---|
| `http_get(url: str, token: str = "", params: dict[str, str] | None = None, verify: bool = True, timeout: Duration = 10s)` | `Reply` |

A `Reply` has `.status: int`, `.text: str`, `.rows(key: str = "")` and
`.value(path: str)`.

- `.rows()` gives a list of rows when the answer is a JSON list of objects.
  When the list sits inside an object, `key` names it: `.rows("items")`.
- `.value("a.b.0.c")` gives one value of the JSON as text.
- A token is sent as `Authorization: Bearer`.
- `verify=False` accepts a certificate the computer does not trust, for a
  server with a certificate it signed itself. Bogolang then says so on
  standard error at each run.
- An answer of 400 or more is an error that shows the status.
- Only reading exists: there is no `http_post` in this version.

### 26.3 Meraki

| Function | Result |
|---|---|
| `meraki(org: str = "", token: str = "meraki")` | `MerakiSession` |
| `.organizations()`, `.networks()`, `.devices()`, `.uplinks()` | `list[Row]` |
| `.get(path: str, **params)` | `Reply`, for anything else the Dashboard API reads |

- `org` is the name or the number of the organisation. It may be left out
  when the key sees only one.
- Long lists are fetched page by page without the program asking.
- When Meraki answers "too many requests", Bogolang waits the time Meraki
  gives and asks again.
- Only reading exists.

### 26.4 RESTCONF

| Function | Result |
|---|---|
| `restconf(d: Device, verify: bool = True)` | `RestSession` |
| `RestSession.get(path: str)` | `Reply` |

- It uses the stored device login, over HTTPS.
- `path` is written as in the device's data model, for example
  `"ietf-interfaces:interfaces"`.
- Only reading exists.
- **NETCONF is left for later.** It needs one more package and gives XML,
  which is far from a table. RESTCONF reads the same data models on the
  devices that have NETCONF. Bernard confirmed on 2026-11-17 that NETCONF
  comes later.

### 26.5 Serial console

| Function | Result |
|---|---|
| `serial(port_name: str, speed: int = 9600, platform: str = "ios", login: str = "default")` | `Session` |

- The session is the same as an SSH session: read-only, with `show`, `run`,
  and usable in `change on s:`.
- A console that asks for no login works too.
- **Limit:** the break key, ROMMON and password recovery are not in this
  version. They need a dialogue that no checked program can promise.
- One package is added, to talk to the serial port.

### 26.6 More platforms

One table, in one module, says for each platform what Bogolang can do:

| | IOS and IOS-XE | ASA | NX-OS | AireOS |
|---|---|---|---|---|
| Session, `show`, tables | built | built | built | built |
| `backup`, `snapshot` | built | built | to add | to add |
| `routes` | built | built | to add | no |
| `neighbors`, `topology` | built | no | built | to add |
| `change` block | built | built | built | no |
| Configuration object, `audit` | built | to add | to add | no |
| `acl(...)` test | built | later | later | no |

- Step 9 builds every cell marked "to add".
- "no" means the platform has no such thing, or has it in a form too far
  from the others. The function then says so in plain words.
- **Other makers.** A device of another maker can be given the platform
  name its SSH package uses, written `platform=netmiko:NAME` in the
  inventory. It then gets sessions, `show`, `run` and saved outputs. The
  other functions refuse it with a clear sentence.

### 26.7 Inventory sources

`inventory(path)` reads by the ending of the file:

| Source | Form |
|---|---|
| `.csv` | built |
| `.xlsx` | the first sheet, with the column names in its first row |
| `.yaml`, `.yml` | a list of devices, each with its fields |

And one function for an API:

| Function | Result |
|---|---|
| `inventory_api(url: str, token: str = "", fields: dict[str, str] | None = None, verify: bool = True)` | `list[Device]` |

- The API must answer a JSON list of devices.
- `fields` says which of its names hold the name, the address, the platform,
  the site and the role. Without it, Bogolang looks for `name` or
  `hostname`, and `ip`.
- Every other value of a device goes to `d.extra`, as for a file.
- An example, for a monitoring system whose API names the platform
  `device_type`: `inventory_api("https://nms.example.com/api/v1/devices",
  token="nms", fields={"platform": "device_type"})`.

### 26.8 Order of building, and tests

1. Stored tokens, `http_get`, Meraki, inventory sources. None needs a
   device.
2. RESTCONF, serial console, more platforms.

Every test uses saved answers or a stand-in server inside the test. No test
contacts a device, a web site or the Meraki cloud. A read-only trial on
real equipment or on a real API follows only on Bernard's word.

Approved by Bernard on 2026-11-17.

## 27. Notes from building step 9 (2026-11-17)

Built to section 26: stored tokens, `http_get`, Meraki, RESTCONF, the
serial console, the table of platforms and the inventory sources. The
1051 tests pass on Windows and on Linux. No device, no web site, no
console port and no Meraki organisation was contacted.

### 27.1 The table of platforms, as built

| | IOS and IOS-XE | ASA | NX-OS | AireOS |
|---|---|---|---|---|
| Session, `show`, tables | built | built | built | built |
| `backup`, `snapshot` | built | built | built | built |
| `routes` | built | built | built | no |
| `neighbors`, `topology` | built | no | built | built, from CDP |
| `change` block | built | built | built | no |
| Configuration object, `audit` | built | built | built | no |
| `acl(...)` test | built | later | later | no |
| `optics` | built | no | no | no |
| `serial(...)` | built | no | no | no |

The lists that five modules each kept are now one table in one module. A
function that does not work on a platform refuses with one sentence that
names the function, the platform and the platforms that do work.

### 27.2 What the independent tests found in the web layer

Fable wrote the web layer. An Opus agent tested it from section 26 before
reading the code, and the agents that built on it reported what they met.
All of this is fixed:

- **A token could follow a redirect to another host.** Python follows a
  redirect and carries the login header along. A redirect is now followed
  only to the same host. Any other is refused, and the other host is never
  contacted.
- A server answer that repeats the token was saved as it was in a replay
  file. The token is now masked before anything is saved.
- A token that holds a line break could show in an error. Such a token is
  refused.
- Two different addresses could share one saved file. Each has its own now.
- A refused request was written in the run record as a success when the
  caller deals with the refusal itself.
- A column name with capitals could not be read with a dot. `row.publicIp`
  now works.

### 27.3 Details filled in while building

Section 26 left these open. **Bernard approved them on 2026-11-17.**

Web and tokens:

- A redirect to another host is refused, not followed without the token.
- The answer of a wrapped list is read with its name: `.rows("items")`.
- A whole number written `20.0` reads as `20`.

Meraki:

- The wait on "too many requests" is the time Meraki gives, at most 60
  seconds, tried 5 times.
- The next page of a list is followed only on Meraki's own API host.
- The run record names the device `meraki`.

RESTCONF:

- It works on `iosxe` and `nxos`. The platform `ios` is refused, and `ios`
  is what an inventory line gets when it names no platform. An IOS-XE
  device therefore needs `platform=iosxe` in the inventory.
- A path is sent as written. Query options are not in this version.

Serial console:

- It works on IOS and IOS-XE. When no login is stored for the profile, the
  console is opened with no login and nothing is asked at the keyboard.
- The device is named after the port: `COM3`.

Platforms:

- A route on NX-OS keeps the protocol as the device writes it, such as
  `ospf-1 intra`. It is not turned into the letters of IOS.
- The configuration of an AireOS controller is a flat list of commands. It
  can be saved and compared, but it is not read as an object.
- A platform written `netmiko:NAME` is checked when a session opens, not
  when the inventory is read.

Inventory sources:

- A YAML file is a list of devices, or a list under the name `devices`.
- An API may wrap its list in an object. Bogolang takes the one list of
  objects there is.
- A device whose platform the API names in a word Bogolang does not know
  is kept, as `ios`, with the API's own word in `d.extra["api_platform"]`.
  Its platform should be checked before commands are run on it.

### 27.4 Limits

- **Two parts have met the real thing, on Bernard's word (2026-11-17).**
  The Meraki session read one organisation, its 13 networks, 59 devices and
  22 uplinks, in five requests with no redirect. The API inventory read 95
  devices from a monitoring system through a certificate the server signed
  itself. Section 28 says what that second trial taught.
- **The rest has not:** a device over RESTCONF, a console port, an NX-OS or
  AireOS device. Their outputs in the tests were written for the tests.
- Meraki's first list is asked twice when a program calls
  `organizations()` before anything else. It costs one request.
- **NETCONF is not built**, as decided on 2026-11-17.
- **ROMMON, the break key and password recovery** are outside the serial
  session, as section 26.5 says.
- **A name of a data model that holds a dot** cannot be reached with
  `.rows()` or `.value()`. Colons and dashes work.
- On AireOS, `show run-config commands` may ask a question or page its
  output. This is not known without a real controller.

## 28. Bogolang is for every engineer (2026-11-17)

Bernard, on 2026-11-17: Bogolang is not built for one company. Network and
telecom engineers anywhere can use it. A search of the project found no
company name, hostname or address in the code, the tests or the documents.
It found habits of one network and one region in examples, in reasons and
in three defaults. Bernard approved these changes the same day.

- **Examples and reasons.** The examples that named one company's tools now
  use a neutral monitoring system at `nms.example.com`. A design choice is
  justified by what engineers in general meet.
- **`rain_availability` no longer assumes a latitude.** The ITU method has
  one form below 30 degrees and one above. A default of 0 gave a wrong
  figure, silently, to an engineer far from the equator. `latitude` must now
  be given. This changes the signature of section 24.4.
- **Time zones.** The documents now show `UTC` and full zone names such as
  `"America/Bogota"`, which work everywhere. The short names `WAT`, `CET`,
  `CAT`, `SAST` and `EAT` still work, as conveniences. No more short names
  are added: many are used for two zones, such as IST and CST.
- **Distances in feet and miles.** `300ft` and `12mi` are distances, beside
  metres and kilometres. A distance is still shown in metres or kilometres.
- **Other makers.** The built-in commands know Cisco platforms. Before
  publication, one other maker gets the full set of built-in commands,
  through the table of platforms of section 26.6. Bernard chose Juniper
  (section 28.2).

The rule for all later work is in the project guide: no default that suits
only one region or one fleet, and a value that depends on where the
engineer is must be given by the engineer.

### 28.1 What the trial of the API inventory taught (2026-11-17)

The monitoring system of the trial names its platforms `cisco_ios`,
`cisco_asa` and `cisco_wlc_ssh`. These are the names of the SSH package,
and many inventory systems use them. Bogolang knew only its own words, so
all 95 devices were read as `ios`, firewalls and controllers included. That
is the case section 27.3 warned of, seen for real.

Changed the same day, for every inventory source (file or API):

- The usual spellings of a platform Bogolang knows are understood:
  `cisco_ios`, `cisco_xe`, `cisco_asa`, `cisco_nxos`, `cisco_wlc_ssh`,
  `ios-xe`, `nx-os`.
- A name of the SSH package for another maker, such as `juniper_junos`,
  becomes `netmiko:juniper_junos`. Such a device gets sessions.
- A word that is still not known keeps the old rule: in an API inventory
  the device is read as `ios` with the word in `d.extra["api_platform"]`,
  and in a file the word is kept and refused when a session opens.

After the change the same trial read 81 `ios`, 10 `asa` and 4 `aireos`.
One device had a word that no rule knows and stayed `ios`.

The time limit of `inventory_api` is now 30 seconds. The first request of
the trial took 7 seconds, close to the 10 seconds it had.

Approved by Bernard on 2026-11-17.

### 28.2 The second maker (2026-11-17)

Bernard named Juniper as the second maker to get the full set of built-in
commands. Junos is a good proof of the design: it is widely used, and its
configuration is written in another way than Cisco's (blocks in braces, or
`set` lines), so it tests the table of platforms, the configuration object
and the `change` block on something truly different. Its exact design is
written, and approved, before it is built. A Junos device or a virtual one
is needed for a real trial.

## 29. Design of group D: watching and listening (2026-11-17)

Section 5.4 says group D gets its exact signatures before its step starts.
This is that addition. **Bernard approved sections 29.1 to 29.13 on
2026-11-17**, every point of 29.13.

Group D in the README has five parts: live watch, alert rule, listeners,
capture files and service checks. All five are designed here.

Everything below only reads or listens. Nothing changes a device. Each part
works with `--replay`, and none of its tests contacts anything but
127.0.0.1.

### 29.1 The statements, with three additions

The statements were approved in section 3.3. Three small additions are
asked, marked **new**:

```
watch EXPR every DURATION [for DURATION]                               (new: for)

alert when EXPR for DURATION [per EXPR] [as NAME]:                     (new: per, as)
    BLOCK

on syslog|trap|netflow [port NUMBER] from EXPR [matching STRING] [as NAME]:    (new: port)
    BLOCK
```

Why each one is needed is said in its section. `per` and `port` are special
only in these places, like the other new words.

### 29.2 `watch`

`watch ping(10.20.30.1) every 1s` works out the value again each second and
draws it in place in the terminal.

What is drawn depends on the type of the value:

| Value | Drawn |
|---|---|
| `PingResult` | loss and latency now, their lowest, average and highest, a small history line |
| A quantity or a number (`Rate`, `Power`, `Duration`, `Percent`, `int`, `float`) | the value now, lowest, average, highest, a small history line |
| `bool` | yes or no, and the time of the last change |
| Text, or anything else | the value, and the time of the last change |
| `dict[str, V]`, with `V` one of the above | one line per name, so several hosts are watched at once |

- **New: `for DURATION`.** Without it the watch runs until Ctrl+C, and
  Ctrl+C ends the program, as it ends an `every` block. With
  `for 5min` the watch ends by itself and the program goes on. A program
  that runs with nobody at the keyboard needs this, and so do the tests.
- At the end the watch prints one line that stays: the number of readings,
  the lowest, the average and the highest.
- An error while working out the value is shown in place of the value for
  that turn. The watch goes on.
- When the output is not a terminal (a file, a pipe), the watch prints one
  plain line per reading, with the time.
- The drawing uses the package `rich`, which the SSH package already
  installs. It is added to Bogolang's own list so that it cannot go away.

### 29.3 `alert when`

As approved: inside `every`, the block runs once when the condition has
been true for the time given, and once when it clears.

```
every 1min:
    for d in devices parallel 10:
        r = ping(d)
        alert when r.loss > 5pct for 3min per d as a:
            if a.raised:
                webhook("noc", f"{d.name}: loss {r.loss} for {a.lasted}")
            else:
                webhook("noc", f"{d.name}: back to normal after {a.lasted}")
```

- **New: `per EXPR`.** One `alert` line inside a loop over devices serves
  many devices, and each needs its own memory of "true since when". `per d`
  gives one memory per device. The value after `per` is a `Device`, a text,
  an address or an interface. An `alert` inside a `for` loop with no `per`
  is refused by the checker, because it would mix the devices.
- **New: `as NAME`.** The block runs on two occasions and must know which.
  The name has `.raised: bool`, `.cleared: bool`, `.since: Moment` (when
  the condition became true) and `.lasted: Duration`.
- The condition is "true for 3 minutes" when it was true on every turn of
  the `every` block during 3 minutes. One false turn starts the count again.
- `for 0s` raises on the first true turn.
- A raised alert clears on the first false turn.
- An `alert` outside an `every` block is refused by the checker.
- The condition is an ordinary expression. An error in it is an error of
  the `every` block, as for any other line.

Limits, stated:

- The memory of an alert lives in the running program. When the program is
  stopped and started again, a raised alert is forgotten and its "cleared"
  block never runs.
- There is no separate "clear after" time. A value that swings around its
  limit raises at most once per period, because raising needs the whole
  period again.

### 29.4 `webhook`

The README promises "email or webhook" for an alert. `mail` exists. A
webhook is the usual way to post a line into a chat tool or an alerting
tool.

| Command or function | What it does |
|---|---|
| `bogo login --webhook NAME` | stores the address of a webhook under a name |
| `bogo logout --webhook NAME` | removes it |
| `webhook(name: str, text: str)` | posts the text to that address |

- The address of a webhook is a secret: whoever has it can post. So it is
  stored once in the protected store, and a program holds only its name.
- The text is posted as JSON, `{"text": "..."}`. Slack, Mattermost, Google
  Chat and Teams workflows read this form.
- This is the one place where Bogolang sends something by HTTP. It sends
  one text to one stored address and nothing else. It follows no redirect.
  `http_get` stays read-only and there is still no general `http_post`.
- With `bogo run --dry` the text is shown and not sent. Each call is a line
  of the run record: the name, and whether it left. The address is never
  shown.
- **A test or a trial never posts to a real webhook**, by the rule that
  holds for mail.

### 29.5 Listeners: what the three kinds share

```
on syslog from devices matching "UPDOWN" as e:
    print(e.time, e.device, e.message)
```

- An `on` block is written at the top level of a program. In a function or
  a loop it is refused.
- Listening starts when the program passes the `on` line. The blocks run
  while the rest of the program goes on, for example an `every` block.
- **One block runs at a time**, in the order the events arrived. The rules
  of a parallel block (section 6.1) hold inside it: a variable given a
  value inside belongs to that one run, outside variables can be read, an
  outside list can be added to.
- When the program reaches its end and a listener is open, it stays and
  listens until Ctrl+C.

| Function | What it does |
|---|---|
| `listen(duration: Duration | None = None)` | waits here while the listeners work, for that long, or until Ctrl+C. Gives a `ListenCount` per listener. |
| `stop_listening()` | closes every listener. May be called from inside a block. |

A `ListenCount` has `.kind`, `.port`, `.received`, `.handled`,
`.not_from` (dropped: sender not in `from`), `.not_matching`,
`.unreadable` and `.too_many` (dropped: the blocks were too slow).

**`from EXPR`: who is listened to.** A `Device`, a list of devices, an
`IP`, a `Net`, or a list of these. A packet from anybody else is dropped
and counted. To listen to everybody, write `from 0.0.0.0/0`: it must be
written, it is never assumed.

- A device is recognised by the address of its inventory line. A device
  that sends from another of its addresses is dropped. The cure is on the
  device (set its source interface) or in the program (give the `Net`).
- **The sender address of a UDP packet can be forged.** `from` is a filter,
  not a proof. This is one reason for the rule on changes below.

**New: `port NUMBER`.** The usual ports are UDP 514 for syslog, 162 for
traps and 2055 for NetFlow. Two cases need another: Linux lets only an
administrator open a port below 1024, and another program may already hold
the port. So `on syslog port 5514 from ...` is allowed. When a port cannot
be opened, the error says which of the two reasons it is and names the
cure.

- Bogolang listens on every address of the computer, over IPv4 and UDP.
  IPv6, and syslog over TCP or TLS, are not in this version.
- Bogolang does not touch the firewall of the computer. When a listener
  opens it prints one line with its kind and port, and says that a silent
  listener is most often a firewall.
- **Never without limit.** At most 10,000 events wait for the blocks. More
  than that are dropped and counted in `.too_many`. Memory cannot fill up.
- An error in a block stops the handling of that one event. It is shown
  with the event, the listener goes on, and `bogo run` ends with a failure
  code, as for a parallel loop.
- **A `change` block inside an `on` block or an `alert` block is refused by
  the checker.** An event can be forged, and it arrives when nobody is
  watching. A change wants a person or a planned window. Such a program can
  still tell a person, by mail or webhook.

### 29.6 Syslog

The block gets a `LogEvent`, the type of section 21.6, with two more
values: `.source: IP` (the sender) and `.received: Moment` (when it
arrived, by this computer's clock).

- **Every message is an event, from any maker.** Section 21.6 kept only
  lines with a Cisco message code. A listener cannot do that: it would be
  deaf to every other maker. The severity and the facility are read from
  the priority number at the head of each packet, which every maker sends.
  The code and the mnemonic are filled when the message has them, and are
  empty otherwise.
- Both forms of syslog are read: the older one (RFC 3164) and the newer one
  (RFC 5424).
- `.device` is the inventory name when the sender is a device of the `from`
  list, else the host name written in the message.
- `.time` is the time the device wrote, read in the zone of this computer
  when the message names none. When the message has no readable time it is
  the arrival time. `.received` is always there and never in doubt.
- `matching "TEXT"` keeps the messages that hold this text, capitals as
  written. Anything finer is an `if` in the block.

### 29.7 SNMP traps

The block gets a `Trap`: `.source: IP`, `.device: str`, `.oid: str` (which
trap it is), `.uptime: Duration | None`, `.values: list[SnmpValue]` and
`.received: Moment`.

- Version 1 and version 2c traps are read. A version 1 trap is given the
  same form as a version 2c one, by the standard rule (RFC 3584).
- A version 2c inform is answered, as the protocol asks, so the device does
  not send it again.
- When the device has a stored SNMP login of version 2c, the community of
  the trap must be the same. If not, the trap is dropped and counted. The
  community is never shown.
- `matching "1.3.6.1.6.3.1.1.5"` keeps the traps whose OID starts with
  these numbers. OIDs are written in numbers, as in section 18.1.
- **Version 3 traps are not in this version.** Each sender has its own
  engine number, which the listener must know beforehand. It is a design of
  its own.
- The package is pysnmp, already installed.

### 29.8 NetFlow

The block gets a `Flow`, one per flow record:

`.exporter: IP`, `.src: IP`, `.dst: IP`, `.src_port: int`,
`.dst_port: int`, `.protocol: str` (`"tcp"`, `"udp"`, `"icmp"`, or the
number as text), `.bytes: Size`, `.packets: int`, `.start: Moment | None`,
`.end: Moment | None`, `.in_if: int`, `.out_if: int` (the SNMP numbers of
the interfaces), `.tos: int`, `.next_hop: IP | None`, `.received: Moment`.

- NetFlow version 5, version 9 and IPFIX are read.
- Versions 9 and IPFIX describe their records in a template that the
  exporter sends from time to time. Records that arrive before their
  template cannot be read. They are dropped and counted in `.unreadable`.
- A value the exporter does not send is empty or zero. Nothing is guessed.
- **Sampling.** Many routers export one packet in N. `.bytes` and
  `.packets` are what the exporter wrote. Bogolang does not multiply them.
- `matching` is refused on NetFlow. The filter is an `if` in the block.
- **A limit of speed.** The block runs once per flow record, in Python. A
  busy router exports thousands of records per second. The queue of 29.5
  protects the computer, and the count says what was lost. Bogolang is a
  tool to look at flows, not a flow collector for a whole network.
- sFlow is another protocol and is not in this version.
- A package that reads these versions exists (`netflow`). It is used if it
  passes the tests on both Python engines. If not, the reading is written:
  version 5 is one fixed layout, and versions 9 and IPFIX are a table of
  fields.

### 29.9 Capture files

| Function | Result |
|---|---|
| `read_capture(path: str, limit: int = 0)` | `list[Packet]`, the whole file or its first `limit` packets |
| `each_packet(path: str)` | the packets one by one, for a file too large for memory |

A `Packet` has `.time: Moment` (UTC, as the file stores it),
`.length: Size`, `.src_mac: MAC | None`, `.dst_mac: MAC | None`,
`.vlan: int | None`, `.src: IP | None`, `.dst: IP | None`,
`.protocol: str` (`"tcp"`, `"udp"`, `"icmp"`, `"arp"`, or the number as
text), `.src_port: int | None`, `.dst_port: int | None`, `.flags: str`
(the TCP flags, such as `"SA"`), `.dscp: int | None`, `.ttl: int | None`
and `.payload_size: Size`.

- Filtering is plain Bogolang:
  `for p in each_packet("trace.pcap") where p.dst_port == 5060:`.
- `.pcap` and `.pcapng` files are read. IPv4 and IPv6.
- **Headers only.** DNS, SIP, HTTP and the other protocols above TCP and
  UDP are not decoded in this version. A packet that cannot be read keeps
  its time and length, with the other values empty.
- Bogolang reads capture files. It does not capture. Capturing needs a
  driver and administrator rights.
- The package is `dpkt`, loaded only when used. It is first proved on both
  Python engines.

### 29.10 Service checks

| Function | Result, beside `.ok`, `.error` and `.time` |
|---|---|
| `cert_check(host: str, port: int = 443, timeout: Duration = 5s)` | `.expires: Moment`, `.days_left: int`, `.subject`, `.issuer`, `.names: list[str]`, `.trusted: bool`, `.self_signed: bool` |
| `http_check(url: str, timeout: Duration = 10s, verify: bool = True)` | `.status: int` |
| `dns_check(name: str, server: IP | None = None, kind: str = "A", timeout: Duration = 2s)` | `.answers: list[str]` |
| `ntp_check(server: str, timeout: Duration = 2s)` | `.offset: Duration` (this computer's clock against the server), `.delay: Duration`, `.stratum: int` |
| `sip_check(host: str, port: int = 5060, transport: str = "udp", timeout: Duration = 2s)` | `.status: int`, `.reason: str`, `.server: str` |

- **A check never stops the program because the service is down.** It
  gives `.ok` false and the reason in `.error`. That is what an alert
  needs: `alert when not http_check(url).ok for 5min:`.
- `.time` is how long the answer took.
- `cert_check` reads the certificate even when this computer does not trust
  it, and says so in `.trusted`. `.ok` is true when a certificate was read
  and has not expired.
- `http_check` is `.ok` for a status below 400. It sends no token.
- `dns_check` asks the server given, or the computer's own when none is
  given. The kinds are `A`, `AAAA`, `PTR`, `MX`, `NS`, `TXT`, `CNAME` and
  `SOA`.
- `sip_check` sends one OPTIONS request, which asks a SIP device what it
  supports and changes nothing. Any SIP answer makes `.ok` true, because it
  proves the device speaks SIP. The status says the rest.
- `host` and `server` take a name, an address or a `Device`.
- Packages: `dnspython` for `dns_check`, loaded only when used. The others
  use what is installed. The NTP and SIP questions are a few lines each.

### 29.11 Replay, dry run, run record

- **`--replay`.** No port is opened. Each listener reads its events from a
  saved file (`listen/syslog.txt`, `listen/trap.txt`, `listen/netflow.txt`),
  passes them through the same `from` and `matching`, runs the blocks, and
  the program then ends as if stopped. `--save-replay` writes these files
  from a live run. The service checks and `watch` read saved answers in
  the same way. In a replay an `every` block still waits its period: a
  program that should end uses `watch ... for` or `listen(duration)`.
- **`--dry`.** Listening and checking change nothing, so they run. A
  webhook and a mail are shown and not sent.
- **Run record.** One line when a listener opens and one when it closes,
  with its counts. Not one line per event. One line per service check, per
  webhook, and per raise and clear of an alert.
- A community, a webhook address and a token never enter a saved file or
  the record.

### 29.12 Order of building, and tests

1. Service checks, capture files, `webhook`. No listener and no terminal.
2. `watch` and `alert when`.
3. The listeners: syslog, then traps, then NetFlow.

Each part is tested and shown before the next. Fable writes the statements,
the heart of the listeners (the queue, the counts, the stop) and the
reading of NetFlow templates. Opus agents write the rest from this section.
Independent tests, written from this section before the code is read, cover
the memory of `alert` and what a listener accepts and drops.

The listener tests send packets to 127.0.0.1 on high ports. The check tests
use stand-in servers on 127.0.0.1. A trial with a real device that sends
syslog, traps or flows needs a line of configuration on that device, so it
is a real change: it needs Bernard's word, a device he names, and the
rollback written first.

### 29.13 What Bernard approved (2026-11-17)

| # | Point | Section |
|---|---|---|
| 1 | The three additions to the statements: `for` on `watch`, `per` and `as` on `alert`, `port` on `on` | 29.1 |
| 2 | `webhook`, with its address stored like a token. It is the first function that posts by HTTP | 29.4 |
| 3 | A `change` block is refused inside an `on` block and an `alert` block | 29.5 |
| 4 | The listener rules: `from` must be written, one block at a time, at most 10,000 events waiting, `listen()` and `stop_listening()` | 29.5 |
| 5 | Traps of version 1 and 2c now, version 3 later | 29.7 |
| 6 | NetFlow 5, 9 and IPFIX. sFlow later | 29.8 |
| 7 | Capture files read headers only, and Bogolang does not capture | 29.9 |
| 8 | The five service checks, and "a check never stops the program" | 29.10 |
| 9 | New packages: `dpkt`, `dnspython`, `rich` by name, and `netflow` if it passes | 29.2, 29.8 to 29.10 |
| 10 | The order of building | 29.12 |

## 30. Design of Junos, the second maker (2026-11-17)

Section 28.2 says the design of Junos is written and approved before it is
built. This is that design. **Bernard approved sections 30.1 to 30.11 on
2026-11-17**, every point of 30.11. Step 10 is built first. For point 9 he
has no Junos device: a virtual Junos is to be set up on a laboratory
hypervisor.

**No command below has been sent to a Junos device.** They come from what
is known of Junos. Section 30.9 asks to collect real outputs before the
parsers are written, and every line of the change sequence is checked
against the release of a device before it is trusted, by the standing rule.

### 30.1 The platform

- The platform word is `junos`. An inventory may also write
  `juniper_junos` or `juniper`.
- This changes section 28.1 in one point: `juniper_junos` became
  `netmiko:juniper_junos`, with sessions only. It now becomes `junos`, with
  everything below. A line written `netmiko:juniper_junos` on purpose
  keeps sessions only.
- The SSH package has a Junos driver, and the public templates hold 21
  Junos commands for `.table()`.

| | Junos |
|---|---|
| Session, `show`, tables | to build |
| `backup`, `snapshot` | to build |
| `routes` | to build |
| `neighbors`, `topology` | to build, from LLDP. Junos has no CDP |
| `change` block | to build, on the commit model of Junos (30.6) |
| Device timer (`revert_after`) | to build, as `commit confirmed` |
| Configuration object, `audit` | to build (30.4) |
| `acl(...)` test | to build, on firewall filters (30.7) |
| `optics` | to build |
| `logs` | to build |
| `serial(...)` | no: the SSH package has no console driver for Junos |
| `restconf(...)` | no: Junos has its own REST service, which is not RESTCONF |

SNMP, `ping`, `tcping`, templates, address planning, the telecom functions
and the service checks do not depend on the maker. They work already.

NETCONF is the native API of Junos. It stays "later", as decided. Junos is
the best reason to take it up again after publication.

### 30.2 Sessions and the read-only rule

- A session opens in the operational mode of Junos. When a login lands in
  the shell, the SSH package enters the CLI. It also turns paging off for
  the session. That is a setting of the login, not of the configuration.
- `Session.show("route")` sends `show route`.
- `Session.run(...)` accepts on Junos: `show`, `ping`, `traceroute`,
  `file list` and `file show`. Everything else is refused: `request`,
  `clear`, `restart`, `test`, `monitor`, `start`, `op`, `configure`, and
  the other `file` commands.
- A pipe to `save`, `append` or `tee` is refused, because it writes a file
  on the device. The other pipes are accepted: `match`, `except`, `count`,
  `find`, `last`, `display`.
- **`ping` on Junos never ends by itself.** When the command names no
  `count`, Bogolang adds `count 5`.

### 30.3 Reading the device: its own XML

Every Junos `show` command can answer in XML with `| display xml`. The
names in that XML are part of Junos and stay the same from release to
release. A text table can move a column.

**The built-in functions read XML on Junos, not text.** Nothing is cut out
of columns. Python reads XML by itself, so no package is added.

| Function | Command |
|---|---|
| `backup(d)` | `show configuration` |
| `routes(d)` | `show route active-path | display xml` |
| `snapshot(d)`, interfaces | `show interfaces terse | display xml` |
| `neighbors(d)` | `show lldp neighbors | display xml` |
| `optics(d)` | `show interfaces diagnostics optics | display xml` |
| `logs(d)` | `show log messages` |

- **Routes.** `.protocol` is the word Junos writes: `Static`, `Direct`,
  `Local`, `OSPF`, `BGP`. It is not turned into the letters of IOS, as for
  NX-OS in section 27.3. `.distance` is the preference of Junos. Only the
  active route to each network is read. `vrf="NAME"` reads the table
  `NAME.inet.0`, and no `vrf` reads `inet.0`.
- **Neighbours.** `.source` is `"lldp"`. Junos gives the neighbour's name
  and port in the short list. `.platform` and `.ip` are empty when the
  device does not give them.
- **Optics.** An optic with several lanes, such as a 40G or 100G one, has
  one receive level per lane. Bogolang gives one reading per lane, and
  `OpticReading` gains `.lane: int | None`. On a single-lane optic, and on
  every Cisco reading, it is empty.
- **Logs.** A Junos line names the program that wrote it and often a
  message name, such as `mgd` and `UI_COMMIT`. They go to `.facility` and
  `.mnemonic`.
- **Log severity.** Junos writes the severity in a log line only when
  `explicit-priority` is set in its syslog configuration. Without it,
  Bogolang cannot know the severity. **`LogEvent.severity` becomes
  `int | None`**, and it is empty in that case. This changes section 21.6.
  The checker then asks a program to say what it does with an event of
  unknown severity. The other way would be to invent a number, and a
  filter such as `e.severity <= 3` would then be wrong without a word.
- **Interface names.** `ge-0/0/0`, `xe-0/1/0`, `ae0`, `irb.100` and
  `ge-0/0/0.0` are accepted as they are. A name read from a Junos device
  is kept exactly as written. Without this rule `lo0` would print as
  `Loopback0`, which is the IOS reading of that name.

### 30.4 Configuration as an object

Junos writes its configuration in two forms. Both say the same thing.

```
system {                              set system host-name edge1
    host-name edge1;                  set system services ssh
    services {
        ssh;
    }
}
```

- `backup(d)` saves the form with braces. It is what `show configuration`
  gives, and what a restore needs.
- `load_config(path, platform="junos")` reads a file in either form and
  sees by itself which one it is.
- **The object works on paths.** Each statement is one path of words, as in
  the `set` form without the word `set`.

| On a Junos `Config` | Result |
|---|---|
| `cfg.has("system services telnet")` | `bool`: is there a statement whose path starts with these words |
| `cfg.find("system services")` | `list[str]`, the statements whose path starts so, as full paths |
| `cfg.section("interfaces ge-0/0/0")` | the block at that path, as a `Section` |
| `cfg.hostname` | from `system host-name` |
| `cfg.set_lines` | `list[str]`, the whole configuration in the `set` form |
| `cfg.inactive` | `list[str]`, the statements that are switched off |

- As on IOS, a search may start at any level: `cfg.find("host-name")` finds
  `system host-name edge1`. Words are matched whole.
- **A statement that is switched off is not in effect.** Junos marks it
  `inactive:` or `deactivate`. `has`, `find` and `section` leave it out.
  It is listed in `cfg.inactive`. An audit rule therefore never passes on
  a line the device ignores.
- **Groups.** Junos can inherit statements from groups (`apply-groups`),
  and the plain configuration does not show the result. `audit(devices)`
  on a live Junos device reads
  `show configuration | display inheritance no-comments`, which does. A
  saved file holds the plain form. When such a file uses `apply-groups`,
  the configuration object says in `cfg.warnings` that inherited
  statements are not counted, and each `audit` row of that device carries
  the same sentence. Bogolang does not work out the inheritance itself:
  its rules are intricate, and a wrong answer in an audit is worse than a
  warning.
- **Turning braces into paths** is written for Bogolang. A line it cannot
  turn stops the reading with an error that names the line. It never
  leaves a line out.
- `cfg.interfaces` gives one `InterfaceConfig` per interface and one per
  unit, the unit named as Junos names it (`ge-0/0/0.100`). `.shutdown` is
  true for `disable`. `.address` is the first IPv4 address of the unit.
  `.mode` is `"access"` or `"trunk"` from the switching family, `"routed"`
  when the unit has an address. Junos names the VLANs of a port by name:
  `.access_vlan` and `.trunk_vlans` are found through the `vlans` block,
  and are empty when a name is not found there.
- `diff(a, b)` on two Junos configurations compares their `set` forms, in
  order. Each line then stands by itself. The line `## Last commit`, which
  changes at every commit, is left out.

### 30.5 Secrets in a Junos configuration

A Junos configuration holds passwords in forms that can be turned back
(`$9$`). A backup of it is kept as carefully as any backup, as section
19.2 says. Nothing new is built for this.

### 30.6 The `change` block on Junos

Junos does not apply a line when it is typed. Lines go into a draft, the
candidate configuration. `commit` applies the draft as one piece. `commit
confirmed N` applies it and takes it back after N minutes unless a second
`commit` confirms. This is the model the `change` block was designed
around, and it needs no archive on the device.

The seven steps of section 6.2 become:

1. Dry run: print what would be sent, stop.
2. Take a backup of the configuration.
3. Enter `configure exclusive`. **If the device says that the candidate
   already holds changes that were not committed, stop here and leave.**
   They are somebody else's work. Bogolang must neither commit them nor
   throw them away.
4. Send the `apply` lines. Then `show | compare`, whose answer goes into
   the run record: it is the device's own statement of what will change.
   Then `commit check`.
5. `commit confirmed N comment "bogolang <UTC time>"`. N is `revert_after`
   in whole minutes. **Without `revert_after`, N is 10**, the usual value
   on Junos. So on Junos every change has the device timer behind it.
6. Evaluate each `verify` line. `show(...)` is sent as `run show ...`,
   because the session stays in configuration mode.
7. All true: `commit`, which confirms and stops the timer. One false: send
   the `rollback` lines, then `commit`.

- **A refused line costs nothing on Junos.** When the device refuses an
  apply line, or `commit check` fails, nothing has been applied. Bogolang
  empties the draft (`rollback 0`), leaves, and raises a `ChangeError` that
  says so. The `rollback` lines are not needed and not sent.
- A device answer of `syntax error`, `unknown command`, `missing argument`
  or `error:` is a refused line.
- **Which lines may be sent.** An `apply` line starts with `set`, `delete`,
  `activate`, `deactivate`, `rename`, `insert`, `copy` or `annotate`. A
  `rollback` line may also be `rollback N`. Every other line is refused
  before anything is sent. This keeps out `run request system reboot`,
  which Junos would accept in configuration mode. It also keeps out `edit`
  and `up`, which move inside the configuration: every line is written
  with its full path.
- The `rollback` section stays required, as everywhere. On Junos its usual
  content is the one line `rollback 1`, which returns to the configuration
  before the commit.
- **The timer must not win the race.** If the `verify` lines take longer
  than N minutes, the device takes the change back by itself. A `commit`
  sent after that would confirm nothing and look like a success. So
  Bogolang reads the clock: when less than 30 seconds are left before the
  timer, it does not confirm. It reports a failed change and says that the
  device reverted it.
- A lost session: the timer of the device does the rollback, as in step 7
  of section 6.2.
- Ctrl+C before the commit: empty the draft, leave. After the commit: send
  the rollback lines and `commit`.
- Every line sent is in the run record with its mark, as on the other
  platforms.

Limits, stated:

- Two routing engines: the commit is not copied to the second one unless
  the device is set to do so. `commit synchronize` is not sent in this
  version.
- `configure exclusive` keeps other engineers out of configuration mode
  while the change runs. That is wanted, and it lasts as long as `verify`.

### 30.7 The access-list test on Junos

An access list on Junos is a firewall filter: named terms, each with
conditions (`from`) and an action (`then`). `acl(cfg, "NAME")` on a Junos
configuration reads `firewall family inet filter NAME`.

- `Verdict.line` is the name of the term that decides, and `.number` its
  position. When no term matches, the line is `implicit discard`.
- Understood: `source-address`, `destination-address`, `address` (with
  `except`), `source-prefix-list` and `destination-prefix-list` when the
  list is in the same configuration, `protocol`, `source-port`,
  `destination-port`, `port` (numbers, ranges and the port names of
  Junos), and the actions `accept`, `discard`, `reject` and `next term`.
- A term with conditions that match and no final action accepts, as Junos
  does.
- **Anything else stops the test with an error when it is reached**, by
  the rule of section 21.5: `tcp-established`, `tcp-flags`, `icmp-type`,
  `dscp`, fragments, a filter called from a filter, a port name Bogolang
  does not know. It never guesses.
- IPv4 only. Where the filter is applied, and in which direction, is not
  known to the test, as on IOS.
- It gets the same independent tests as the IOS test: a second evaluator
  written from this section, compared on thousands of random questions.

### 30.8 What needs no work

Templates fill device lines of any maker. `topology` reads what
`neighbors` gives. `audit` rules are plain tests on the configuration
object. The table of platforms gains one column, and each function that
does not work on Junos refuses with the sentence of section 27.1.

### 30.9 Real outputs first

The outputs in the tests of NX-OS and AireOS were written for the tests,
and no real device has confirmed them (section 27.4). Junos should not
repeat that.

Bogolang can already open a read-only session to a Junos device, as
`netmiko:juniper_junos`, and save what it answers with `--save-replay`.
So the first act of the build is a collection: the commands of 30.3 and
the configuration in both forms, read from a Junos device or a virtual
one, saved outside the project, and cleaned of names and addresses before
any of it becomes a test file. The parsers are then written against real
answers. Juniper publishes virtual Junos images for laboratory use.

This needs Bernard's word and equipment he names. Without it, the build
can still start from the documented forms, and section 30 then carries the
same limit as NX-OS.

The change sequence of 30.6 is tried last, on a virtual Junos only, on
Bernard's word.

### 30.10 Order of building, and tests

1. The collection of 30.9.
2. The platform word, sessions and the read-only rule, `backup`, the
   configuration object with `audit` and `diff`.
3. `routes`, `neighbors`, `topology`, `snapshot`, `optics`, `logs`.
4. The `change` block.
5. The firewall filter test.

Fable writes the reading of braces into paths, the change sequence and the
filter test. Opus agents write the rest and the independent tests of those
three, from this section, before reading the code.

### 30.11 What Bernard approved (2026-11-17)

| # | Point | Section |
|---|---|---|
| 1 | The word `junos`, and `juniper_junos` in an inventory now meaning it | 30.1 |
| 2 | No console session and no RESTCONF on Junos. NETCONF stays later | 30.1 |
| 3 | The read-only words on Junos, and `count 5` added to a `ping` with no count | 30.2 |
| 4 | The built-in functions read the XML answers of Junos | 30.3 |
| 5 | `LogEvent.severity` becomes `int | None`. `OpticReading` gains `.lane` | 30.3 |
| 6 | The configuration object works on paths. Switched-off statements are left out. Groups are read from a live device and only warned about in a file | 30.4 |
| 7 | The change sequence: exclusive mode, stop on somebody else's draft, `commit check`, `commit confirmed` always (10 minutes when no `revert_after`), the list of allowed first words, the 30 second guard | 30.6 |
| 8 | The firewall filter test in this version, IPv4, never guessing | 30.7 |
| 9 | Real outputs collected first, from equipment Bernard names | 30.9 |
| 10 | The order of building | 30.10 |

## 31. Notes from building step 10, first part (2026-11-17)

Built to sections 29.4, 29.9 and 29.10: `webhook`, capture files and the
five service checks. The 1267 tests pass on Windows and on Linux. No
webhook was posted and no real service was checked. The tests contact
127.0.0.1 only.

### 31.1 What is built

- `webhook(name, text)`, `bogo login --webhook NAME` and
  `bogo logout --webhook NAME`.
- `read_capture(path, limit)` and `each_packet(path)`, with the `Packet`
  of section 29.9.
- `cert_check`, `http_check`, `dns_check`, `ntp_check` and `sip_check`.
- Packages added to Bogolang's list: `dpkt`, `dnspython` and
  `cryptography`. The last one was already installed by the SSH package.
  It is now named, because `cert_check` uses it directly.
- **The proof of `dpkt` passed** on Python 3.14.10 and 3.15.2: it read a
  `.pcap` and a `.pcapng` file on both.

### 31.2 What the independent tests found

An Opus agent wrote 134 tests of `webhook` from section 29.4 without
opening the code. It tried 17 bad addresses and 11 network errors that
carry the address, its host or its path. **No fault was found.** The
address appears in no error, no record line, no output and no saved file.

One point of the contract was unclear, and is settled so: space and line
ends around a pasted address are trimmed. Inside the address they are
refused.

In review, one fault was found in the service checks and fixed: the NTP
time count of 32 bits starts again in February 2036, and the question
could not be built after that date.

### 31.3 Details filled in while building

Section 29 left these open. **Bernard approved them on 2026-11-17.**

Webhook:

- The address must start with `https://`. Plain `http://` is refused,
  because the address is a secret and would travel in clear.
- A redirect is never followed. An answer of 300 or more is an error.
- When the post fails, the error names only the kind of failure, such as
  `TimeoutError`. The words of a network error often hold the address.
- A dry run writes no line in the run record, as for `mail`.
- The time limit of a post is 10 seconds.

Service checks:

- A result can be used as a test by itself: `if http_check(url):` means
  `.ok`, as for a `PingResult`.
- **An expired certificate keeps its values** (`.expires`, `.names`,
  `.subject`, `.issuer`), with `.ok` false. They are what the engineer
  wants to see. Every other failure leaves the values empty.
- `.days_left` counts whole days, rounded down: one hour after the expiry
  it is -1.
- `.trusted` is false for any failure of the checked connection.
  `.self_signed` means the subject and the issuer are the same name.
- `.time` of `cert_check` covers two connections: the read without a
  check, then the checked one.
- DNS answers are the text of each record, without the last dot. A name
  with no record of the kind asked is `.ok` false.
- An NTP answer must repeat the time this computer sent. An answer that
  does not is refused. A server that says its own clock is not set is
  `.ok` false.
- `sip_check` takes the first answer, a `100 Trying` included.
- A wrong port, an unknown DNS kind and an unknown transport are faults of
  the program. They raise an error. They are not a failed check.
- In a replay, a missing saved answer is an error, for a check as for any
  other call.

Capture files:

- The file itself is read by code written for Bogolang, and `dpkt` reads
  the headers. `dpkt` does not give the length a packet had on the wire
  when the capture cut it short, and `.length` needs it.
- A file cut short in its last packet ends the reading with no error.
- `.payload_size` comes from the length the headers state, so it is right
  for a packet the capture cut short.
- A later fragment has its protocol and no ports.
- **ICMP of IPv6 shows as `"icmp6"`.** Bernard chose the name over the
  number `"58"` on 2026-11-17. This adds one name to section 29.9. One test was
  added for it after the full runs, which makes 1268.
- For ARP, `.src` and `.dst` are the two addresses of the question.
- A time is kept to the microsecond.
- Read speed, measured on a file of 100,000 packets: about 28,500 packets
  per second.

### 31.4 Limits

- **No webhook has been posted to a real service.** The one function that
  sends is replaced in the tests.
- **No check has met a real server**, a real certificate store, the DNS of
  a real computer, or a real SIP device.
- `cert_check` may fail on a very old device that speaks only TLS 1.0,
  because Python refuses that version by default.
- **No capture made by a real tool has been read.** Every test file was
  built from the format documents.
- A text error of the operating system is shown as the system writes it,
  so it follows the language of the computer.

### 31.5 Found on the way, not changed

- `bogo check FILE` stopped with "Duplicate module" for a program placed
  in a temporary folder that held old test folders. The message named two
  files of the same name in two of those folders. It seems that the check
  reads every program under the folder of the one it is given. That is an
  inference from the message. The code was not read.
- On IOS the `apply` lines of a `change` block are sent with no test of
  their first word, so a line such as `do reload` would be sent. Section
  30.6 gives Junos a list of allowed first words. The same idea for IOS
  needs a design.

## 32. Notes from building step 10, second part (2026-11-17)

Built to sections 29.2 and 29.3: `watch` and `alert when`. The 1336 tests
pass on Windows and on Linux. Nothing was contacted.

### 32.1 What is built

- `watch EXPR every DURATION [for DURATION]`, drawn in place on a terminal
  and as one plain line per reading elsewhere.
- `alert when EXPR for DURATION [per EXPR] [as NAME]:`, with the `Alert`
  value of section 29.3.
- Refused before the program runs: an alert outside an `every` block, an
  alert in a loop with no `per`, a `change` block inside an alert block,
  and a header that is not complete.
- An alert program gives the same result compiled and uncompiled.

### 32.2 How the alert statement is built

`alert when c for 3min per d as a:` becomes one `if` line. So `break` and
`continue` written in the block act on the engineer's own loop, as in any
`if` block. The memory of each alert is kept by the file, the line of the
statement and the `per` value.

### 32.3 What the independent tests found

An Opus agent wrote 44 tests of `alert when` from section 29.3 without
opening the code: the memory, the keys, the run record, 120 threads at
once, the refusals and whole programs. **No fault was found.** Its
questions on points the design did not settle are answered in 32.4.

One of those tests failed on the Linux VM and was itself at fault: it
expected a time in the zone of the Windows PC. It now reads the time in
UTC.

### 32.4 Details filled in while building

Section 29 left these open. **Bernard approved them on 2026-11-17.**

Alert:

- **A `while` loop counts as a loop.** An alert inside a `while` loop
  inside the `every` block needs `per`, as inside a `for` loop.
- The `per` value is told apart by its kind and its text. Two devices of
  the same name are one memory. `Gi1/0/24` and `GigabitEthernet1/0/24` are
  one memory. The device `r1` and the text `"r1"` are two.
- `.lasted` at the clear runs to the turn that clears.
- `.since` is shown in the zone of the computer.
- The run record gets one line at each raise and one at each clear. It
  names the `per` value, or `alert` when there is none, and the line of
  the statement.
- A time below zero is an error when the program runs.

Watch:

- **`every 2s for 5s` gives three readings and lasts 5 seconds.** A turn
  never starts once the time is up. `for 0s` gives one reading.
- A plain line holds the time, the text of the expression and the value.
  The lowest, average and highest are in the last line only.
- For a `dict`, each line is named by its key alone (Bernard, 2026-11-17).
  A key that goes away is shown once as gone.
- The history line of a ping draws the average latency. A turn with no
  reply is drawn as `x`.
- The history line is scaled between the lowest and the highest of the 40
  readings it shows.
- **The average of a power is the average of its dBm figures**, not of the
  milliwatts. The same holds for a gain. An engineer who wants the average
  power in milliwatts computes it.
- A whole number and a decimal number are one kind. When the kind of the
  value changes, the lowest, average and highest start again.
- The last line is printed on every end: the normal one, Ctrl+C and an
  error. It also counts the turns that gave an error.
- `watch` with no `every` after a value stays an ordinary name: `watch = 3`
  and `watch(x)` work as before.

### 32.5 The fault of `bogo check`, mended

Section 31.5 reported it. The cause, read in the code: a check reads every
program under the folder of the one it is given, and the type checker
names a file after its folder only when every folder name can be written
in an import. Two files of one name under folders such as `old-runs` or
`2026` therefore became one module.

**Mended:** a folder whose name cannot be written in an import is left out
of a check. Nothing could import from it. The program asked for is always
checked, wherever it is.

**A program outside a project is now checked alone** (Bernard,
2026-11-17), with the `.bogo` files it imports and the ones those import.
Before, it was checked together with every other program in its folder
and the folders under it: one broken neighbour failed the check, and a
large folder made it slow. Inside a project every program is still
checked, which is wanted there. The imports are found by their written
line. An import made while the program runs is not seen.

### 32.6 Limits

- **`watch` has not drawn on a real terminal.** The tests draw into text.
  The Windows console, Windows Terminal and a real Ctrl+C are not proven.
- `watch` on saved answers (`--replay`) is not tried.
- The memory of an alert is lost when the program stops, as section 29.3
  says.

## 33. Notes from building step 10, third part (2026-11-17)

Built to sections 29.5 to 29.8 and 29.11: the listeners for syslog, SNMP
traps and NetFlow. With it, step 10 is complete. The 1551 tests
pass on Windows (Python 3.14) and on the Linux VM (2026-11-18), with the
type check clean on 47 source files. On Linux the last file of listener
tests passed eight more runs in a row.

No device sent anything. Every packet in the tests was sent by the tests
themselves to 127.0.0.1, on high ports.

### 33.1 What is built

- `on syslog|trap|netflow [port NUMBER] from EXPR [matching STRING] [as NAME]:`
- `listen(duration)`, `stop_listening()` and `ListenCount`.
- The reading of a syslog packet from any maker, in the old form (RFC
  3164, with the Cisco variants) and the new one (RFC 5424).
- The reading of version 1 and version 2c traps, and the answer to an
  inform.
- The reading of NetFlow 5, NetFlow 9 and IPFIX, with templates kept per
  exporter and per source number.
- Replay and saving of events, in `listen/syslog.txt`, `trap.txt` and
  `netflow.txt`.
- Refused before the program runs: an `on` block that is not at the top
  level, a `change` block inside an `on` block, `matching` on NetFlow, an
  unknown kind, a header that is not complete.
- A listener program gives the same result compiled and uncompiled.

### 33.2 How the `on` block is built

Every other statement of Bogolang becomes one line of Python, and every
line of a program keeps its number. That is what keeps error messages
exact. A block that runs later must be a function, and the usual way to
register a function needs a line of its own above it.

So the header of an `on` block becomes the header of a function, and the
same line opens the listener. The function does not exist yet at that
moment. It is found by its name when the first event is handled.

### 33.3 The `netflow` package was not used

Section 29.8 said the package is used if it passes the tests. It was
tried in a throwaway environment and judged unsound:

- It keeps templates by their number only. Two exporters, or two source
  numbers of one exporter, overwrite each other's templates.
- One unknown template loses the whole packet, readable flows included.
- A damaged packet raises errors of several kinds, not one.

The reading was written for Bogolang, about 340 lines. No package is
added. Measured on the Windows PC: about 88,000 records per second for
version 5, and about 56,000 for a usual version 9 template.

### 33.4 What the independent tests found

An Opus agent wrote 70 tests of the listeners from sections 29.5 to 29.8
without opening the code: the `from` filter in 16 forms, `matching`, the
counts, rubbish sent to each kind of port, 12,000 packets against a block
that does not finish, an inform, replay, and the refusals.

- **One fault was found and fixed.** Inside an `on syslog` block the
  checker took `e.source` and `e.received` for values that may be empty.
  Section 29.6 says they are always there. The block is now given a
  `SyslogEvent`: a `LogEvent` whose sender and arrival time are always
  known. An event read from a file or from `show logging` stays a plain
  `LogEvent`, with both values empty.
- One point was unclear in the contract and is settled in 33.5: when an
  event is saved for replay.

The agents that wrote the three readers also tested them with packets
written out by hand from the standards, and with thousands of damaged
packets. A damaged packet is always refused in one clean way.

**The Linux run found two more faults. Both are fixed.**

- **An event could reach its block before the block existed.** Section
  33.2 says the block is found by its name when the first event is
  handled. In a replay the first event is ready at once, and it sometimes
  arrived before Python had finished making the function. One of the
  independent tests then failed, about two runs in five on Linux and never
  on Windows. The handler now waits for the function. A test that makes
  the function late on purpose fails with the old code and passes with the
  new.
- **A table of log events had gained two empty columns.** The first form of
  the fix above put the sender and the arrival time on every `LogEvent`.
  They now live on `SyslogEvent` only, and `table(logs(d))` has its eight
  columns as before.

The test file of the listeners was also cut in three. In one process it
needed 3.4 GB, and the system of the 4 GiB test VM killed it. This is the
limit of section 18.5, not a fault of the listeners.

### 33.5 Details filled in while building

Section 29 left these open. **Approved by Bernard on 2026-11-18.**

Listeners:

- **After `listen()` returns, the listeners are closed.** A program that
  wants to listen again opens them again.
- `listen(duration)` lets the blocks finish what already waits. After
  `stop_listening()` what still waits is not handled.
- An event is saved for replay after `from` and before `matching`. A
  replay can therefore try another `matching`.
- In a replay nothing is dropped for speed: the reading of the file waits
  for the blocks.
- Two `on` lines on one port stop the program at the second.
- A sender with an IPv6 address is counted as "not from".
- `.unreadable` counts packets for syslog and traps. For NetFlow it also
  counts the sets of records whose template has not arrived. It cannot
  count the records themselves: without the template their length is not
  known.
- A block that fails is counted, the listener goes on, and the run ends
  with a failure code.
- The line that says a listener is open goes to standard error.

Syslog:

- **A packet with no priority is unreadable.** Every maker sends it, and
  the severity is read from nowhere else.
- `.facility` is the facility of a Cisco code when the message has one.
  Otherwise it is the name of the program that wrote the line (`sshd`,
  `mgd`), or the standard name of the facility number (`local7`).
- When a Cisco code and the priority give two severities, `.severity` is
  the priority's and `.code` keeps the code as written.
- A packet with a priority and a header that cannot be read is still an
  event: its time is the arrival time and its whole text is the message.
- The year of a time written without one is counted from the arrival
  time.
- A packet is refused as "not text" when more than one character in ten
  is a control character.
- NX-OS writes the year first. The code and the message are read. The
  time is then the arrival time.

Traps:

- The values of a version 1 trap are its own. The three values that RFC
  3584 adds when a proxy forwards a trap are not added, because a listener
  is not a proxy. The agent address and the enterprise of a version 1
  generic trap are therefore not kept.
- A version 2c trap must carry its trap OID right after its uptime, as the
  standard says. Otherwise it is unreadable.
- A trap from the right address with the wrong community is counted as
  "not from".
- The community is read as UTF-8.

NetFlow:

- **`.src` and `.dst` may be empty.** Section 29.8 gave them as addresses.
  An exporter may send a flow with no address, and nothing is guessed.
- A set of records that comes before its template, even in the same
  packet, is unreadable.
- A damaged packet gives none of its flows.
- IPFIX times given against the uptime of the exporter are empty: the
  IPFIX header carries no uptime.
- Limits against a hostile sender: 4,096 exporters, 512 templates per
  exporter, 512 fields per template.

### 33.6 Limits

- **No device has sent a syslog message, a trap or a flow to Bogolang.**
  The packets of the tests follow the published forms. Real makers bend
  them.
- **No program has listened on port 514 or 162.** The tests use high
  ports. The message for a port below 1024 on Linux was not seen for real.
- The answer to an inform was checked by reading it back with the SNMP
  package, not by a device that stopped sending.
- The speed of NetFlow under a real, busy exporter is not measured.
- Ctrl+C on a listening program was not pressed on a real keyboard.
- The limits of section 29 stand: IPv4 and UDP only, no version 3 trap, no
  sFlow.

## 34. Notes from building Junos, first part (2026-11-18)

Built to sections 30.1, 30.2 and 30.4, on Bernard's word of 2026-11-18 to
begin with what needs no device: the platform word, the read-only rule of
a session, `backup`, and the configuration object with `audit` and `diff`.

**No Junos device was contacted.** The collection of section 30.9 has not
been made yet. The forms of the configuration in the tests are written
from what is known of Junos, not copied from a device. This part carries
that limit until the collection is done.

### 34.1 What is built

- The platform word `junos`. In an inventory, `juniper_junos` and
  `juniper` now mean it. `netmiko:juniper_junos` keeps sessions only.
- The read-only rule of a Junos session, with its pipes, and `count 5`
  added to a `ping` that names no count.
- `backup(d)`, which sends `show configuration`.
- The reading of a Junos configuration, from braces or from `set` lines,
  into paths: `bogolang/junos.py`.
- On a Junos configuration: `has`, `find`, `section`, `hostname`,
  `interfaces`, and the new `set_lines`, `inactive` and `warnings`.
- `load_config(path, platform="junos")`.
- `diff` of two Junos configurations, on their `set` forms.
- `audit` on Junos: live with the inherited statements, from a file with
  the warning on every row.
- `Intf.exact(text)`: an interface name kept as written.

Not built yet, and refused on a Junos device with a plain sentence:
`routes`, `neighbors`, `topology`, `snapshot`, `optics`, `logs`, the
`change` block, the `acl` test.

### 34.2 What the tests found

An Opus agent wrote 223 tests of the reader, the configuration object and
the read-only rule from sections 30.2 and 30.4, without opening the code.
They include one configuration of 133 lines written twice, with braces and
as `set` lines, which must give the same statements. **All passed. No
fault was found in the reader.**

A second agent wrote the interfaces and 44 tests of the whole chain. It
found one fault in older code:

- **`snapshot` would have run on a Junos device and returned empty
  lists.** It asked the table of platforms only whether the platform has a
  backup, and Junos now has one. It now also asks for the interface
  command. I then found the same fault in `logs`, which would have sent
  the IOS command. Both now refuse.

Three older tests used the word `junos` as their example of a platform
nobody knows. They now use another word. One of them was first missed:
the full run had 1817 passes and one failure, and my summary of the run
showed only files with no pass at all. The count of collected tests
(1818) did not match, which is how it was seen.

The 1818 tests pass on Windows (Python 3.14) and on the Linux VM
(2026-11-18), with the type check clean on 48 source files.

### 34.3 Details filled in while building

Section 30 left these open. **Approved by Bernard on 2026-11-18.**

The reader:

- **Statements under `groups` are not in effect.** They are patterns that
  other parts may inherit. `has`, `find` and `section` leave them out, as
  they leave out a statement that is switched off. A search that itself
  starts with the word `groups` reads them. Without this rule
  `cfg.has("system services ssh")` would be true because of a group that
  nothing uses.
- **An error names the line by its number and never shows the line.** A
  configuration holds secrets, and an error message ends up in a record.
- A statement is on one line: it ends with `;` or `{` on the line where it
  starts. Junos writes it so. Anything else is an error.
- A list `members [ a b ];` gives one statement per member, as the `set`
  form does.
- A block with nothing inside is a statement.
- `protect:` is accepted and changes nothing. Comments are dropped.
- In the `set` form a line starts with `set` or `deactivate`. A
  `deactivate` that names no statement above it is an error.
- `cfg.inactive` gives one path per mark: the block or the statement that
  carries `inactive:`, not every statement under it.
- In `cfg.set_lines`, a `deactivate` line follows the last statement of
  what it switches off.
- `cfg.section(...)` gives a list, as on IOS: a search at any level may
  find several blocks. Inside a section, paths are written from the block.
- `cfg.set_lines` and `cfg.inactive` on a configuration of another
  platform refuse with the usual sentence. `cfg.warnings` is empty there.
- A line such as `{master:0}`, which some devices print above the prompt,
  is skipped.

Sessions:

- Only the six pipes of section 30.2 are accepted. Every other word after
  a `|` is refused, `no-more` included: paging is already off.
- A `|` inside a quoted string is not a pipe, so
  `show log messages | match "a|b"` works.

Interfaces:

- An interface that is `disable` shuts its units too.
- A unit with the switching family and no mode word is `"access"`, the
  default of Junos. `port-mode`, the word of older releases, is read as
  `interface-mode`.
- A member of `vlan members` is a number, a range, `all`, or a name looked
  up in `vlans NAME vlan-id N`. **If one name of a trunk is not found,
  `.trunk_vlans` is empty**, not the part that was found.
- `interface-range` is not an interface. Its members do not get its
  statements, and `cfg.warnings` says so.
- A unit whose statements are all switched off is not listed.
- `Intf.exact("lo0")` and `Intf("lo0")` are two different names: the
  second is the IOS reading, `Loopback0`.

Audit:

- A warning of the configuration is added to the detail of every row of
  that device, the rows that pass included.

### 34.4 Limits

- **Nothing here was checked against a Junos device.** The first check is
  the collection of 30.9 on the virtual switch.
- It is not known whether `show configuration | display inheritance
  no-comments` still shows the `groups` block and expands
  `interface-range`. The reader is safe either way for groups. For
  `interface-range` it is to be checked.
- What the SSH package sends by itself when it opens a Junos session was
  not observed.

## 35. The first collection from a Junos device (2026-11-18)

On Bernard's word of 2026-11-18 the user `bogo` of the virtual switch got a
password, sent as a hash with `commit confirmed 5` and confirmed after a
login test. Bogolang then opened its first session to a Junos device and
ran the read-only collection of section 30.9: 19 `show` commands and one
`backup`. The device is a virtual Junos 26.2R1.7 on a laboratory
hypervisor. The answers are saved outside the project.

### 35.1 What was observed

- The session opened, paging was off, and every command was answered in
  less than half a second.
- `backup(d)` returned the configuration, and the reader of section 34
  read all of it: 89 lines, 27 statements.
- `show route`, `show interfaces terse`, `show lldp neighbors` and
  `show interfaces diagnostics optics` all answer in XML with
  `| display xml`, as section 30.3 expects. The last two answer with an
  empty list on this switch: it has no neighbour and no optic.
- `configure exclusive`, `commit check` and `commit confirmed 5` behave as
  section 30.6 expects. `configure exclusive` always prints `uncommitted
  changes will be discarded on exit`. That sentence is therefore not the
  sign of somebody else's draft.

### 35.2 What the device taught, and what was changed

- **A login without the `secret` permission does not see the secrets.**
  The device writes `encrypted-password /* SECRET-DATA */;` with no value.
  Such a backup cannot restore the passwords. `cfg.warnings` now says so.
- **In the `set` form the device writes that same comment inside the
  line.** The reader of `set` lines took its three words for words of the
  statement. It now drops a `/* ... */` there, as it does with braces.
- **One line of braces can be two `set` lines on the device.** The line
  `file dhcp_logfile size 10m;` is `set ... file dhcp_logfile` and
  `set ... file size 10m` in the device's own `set` form. Only the device
  knows which words are options of their own. So `cfg.set_lines` made from
  braces can differ from the device's `display set` on such lines, and a
  `diff` between a file with braces and a file of `set` lines can report
  them. Two files of the same form compare exactly.
- **A command the device refuses still looks like an answer.** `show log
  messages` answered `error: could not open 'messages': Permission
  denied`, because the user may not read the log. The session recorded it
  as a success. The readers of section 30.3 must treat an answer that
  starts with `error:` as a failure.
- `| last 200` leaves a pager line (`---(more 100%)---`) in the answer
  even with paging off.
- This switch has no host name, so `cfg.hostname` is empty.

The cleaned configuration, in both forms, is now a test file
(`tests/junos_real`): lab addresses are replaced by documentation
addresses and the serial number by a made-up one. It holds no secret,
since the device hid them.

### 35.3 What the collection could not show

The switch has almost nothing configured. It has no VLAN, no LLDP
neighbour, no optic, no group, no switched-off statement, no
`interface-range` and no firewall filter. The questions of section 34.4
about groups and `interface-range` are still open. To answer them, the
switch needs a fuller configuration, which is a change on it.

### 35.4 What Bernard decided (2026-11-18)

- **The limit of the `set` form is accepted** and stated: `cfg.set_lines`
  made from braces is Bogolang's own `set` form. It can differ from the
  device's `display set` where one line of braces holds several options.
- **`| no-more` is accepted in a Junos session.** It writes nothing, and
  `| last N` leaves a pager line in the answer without it. This changes
  one detail of section 34.3: the accepted pipes are now seven.
- The user of the collection gets the permissions to read the secrets and
  the log, and the virtual switch gets a fuller test configuration, shown
  to him before it is sent.

### 35.5 After the decisions (2026-11-18)

- The user of the collection now has the `secret` permission. A backup
  taken with it holds the password hashes, reads cleanly, and gives no
  warning. It matches the device's own `set` form but for the one line of
  35.2.
- **The `trace` permission does not open the log.** The log file itself is
  readable by administrators only. The setting that opens it goes into the
  test configuration of the switch.
- **While a `commit confirmed` waits, the device prints a line before
  every prompt**: `# commit confirmed will be rolled back in N minutes`.
  With it, the SSH package no longer finds the end of an answer cleanly:
  the answer of `show configuration` then ends with that line and a
  prompt. The reader refused it, as it must. The `change` block of section
  30.6 reads the device in exactly that state, so it has to handle this
  line. It is the first thing to solve when that block is built.
- A line the device refuses in configuration mode does not stop the lines
  after it when they are typed in one go. One wrong line of mine was
  refused with `syntax error` and the commit went on with the others. The
  `change` block stops at the first refused line, as section 30.6 says.

The 1821 tests pass on Windows (Python 3.14) and on the Linux VM, with the
type check clean on 48 source files.

## 36. Notes from building Junos, second part: the readers (2026-11-18)

Built to section 30.3 and step 3 of 30.10: `routes`, `neighbors`,
`topology`, `snapshot`, `optics` and `logs` on a Junos device.

### 36.1 The second collection

On Bernard's word the virtual switch got a fuller test configuration: a
host name, three VLANs, an access port, a trunk, a routed port, a group, a
switched-off statement, an `interface-range` and a firewall filter applied
to nothing. The lines were checked first with `commit check` on a draft
that was then thrown away, and sent with `commit confirmed 5`. The user of
the collection can now read the log.

The collection was run again. It settles the two questions of 34.4, by
observation on Junos 26.2:

- **`show configuration | display inheritance no-comments` gives what is
  in effect.** The `groups` block and `apply-groups` are not in it. The
  inherited statement stands in its place. The `interface-range` is
  expanded into its member ports. The switched-off statement is left out,
  so `cfg.inactive` is empty on a configuration read this way.
- The reader of section 34 read the 191 lines and gave the device's own
  `set` form, but for the one line of 35.2.

The answers the readers need are test files in `tests/junos_real`. Lab
addresses are replaced by documentation addresses, hardware addresses and
serial numbers by made-up ones, password hashes and keys by examples.

### 36.2 What is built

- The readers take the XML answers and match the names of the elements
  without their namespace, which changes with the release
  (`bogolang/junosxml.py`).
- **An answer that is not what was asked is a failure, never an empty
  result.** A text that starts with `error:`, an answer cut in the middle
  or an answer without the expected element stops with a sentence that
  names the device and the command.
- `routes(d)` reads `inet.0`, or `NAME.inet.0` with `vrf="NAME"`.
- `neighbors(d)` on Junos sends the LLDP command only.
- `optics(d)` gives one reading per lane. `OpticReading` has `.lane`.
- `logs(d)` sends `show log messages | no-more`.
  **`LogEvent.severity` is now `int | None`**, as approved in 30.3. A
  program that writes `e.severity <= 3` on such an event is refused by the
  checker until it says what it does with an unknown severity. Inside an
  `on syslog` block the severity stays a number: a packet always has one.
- A session that gets no answer in time now says so in one sentence.

A read-only trial on the virtual switch ran all six readers and a live
`audit`: 7 routes with the lookup of a discard route, 56 interfaces in the
snapshot, 1304 log events of which 50 carry a severity, and empty lists of
neighbours and optics.

### 36.3 Details filled in while building

**Approved by Bernard on 2026-11-18.**

- **`read_logs(path)` now reads every line of the usual syslog form**
  (`Nov 18 07:36:33 host program[123]: text`) as an event with no
  severity. A Junos file and a Linux file cannot be told apart. Before,
  such lines were skipped. A line with a Cisco code is read as before.
- A route to nowhere (`discard`, `reject`) is kept, with no next hop and
  no interface. It prints as `has no next hop`.
- On Junos `.code` of a log event is the code as written
  (`DAEMON-5-RPD_RT_HWM_NOTICE`, `AUTH-6`, `UI_COMMIT`). `.facility` is the
  program (`rpd`, `sshd`, `mgd`).
- A line `last message repeated N times` is skipped.
- In a snapshot, a Junos interface row gives its address with its length
  (`192.0.2.1/30`), as Junos writes it. There is one row per interface and
  one per unit. The internal interfaces of Junos are listed too.
- `.lane` is set when the device gives lanes, even one. It is empty for
  the plain form.
- For a neighbour, the port is the port name when the device says the
  value is a name, else its description.

### 36.4 Limits

- **The reader of optics was written from the documented form.** A virtual
  switch has no optic and answers with an empty list. The reader is to be
  checked on a device that has one. The reader of neighbours was first
  written the same way and then corrected against two real switches:
  section 37.
- Routes with several next hops and routes with a metric were not in the
  real answer.
- One Junos release was read, 26.2R1.7, on a virtual switch.

## 37. Two Junos switches, and what their neighbours taught (2026-11-18)

Bernard asked that both virtual switches be tested before the readers are
committed. A second virtual switch was made as a copy of the first, on the
same laboratory hypervisor, and one port of each was joined by a private
bridge with no physical port. Every reader, `backup`, `topology` and
`diff` then ran read-only on both.

### 37.1 What was observed

- Each switch sees the other with LLDP.
- `routes`, `logs`, `snapshot`, `backup` and the interfaces of the
  configuration give the same results on both, apart from the name and the
  addresses. `diff` of the two configurations shows exactly those three
  lines.
- A program ran compiled against the saved answers with the same result.

### 37.2 What the design had wrong

Section 30.3 says: "Junos gives the neighbour's name and port in the short
list." It does not, by default.

- **The short list holds no port name.** It holds the description of the
  far port when that port has one (`access port, users`), and the port
  name only when it has none.
- **By default a Junos device announces its port as a number of its own**,
  marked `Locally assigned`, not as a name. The name is announced only when
  the device is set to do so (`port-id-subtype interface-name`).
- The first form of the reader therefore showed **two links for one
  cable**: neither end could match the other's port.

### 37.3 What was changed

**Approved by Bernard on 2026-11-18.** The second switch stays a copy of
the first.

- `neighbors(d)` on Junos now sends
  `show lldp neighbors detail | display xml`: one command, which also
  gives the neighbour's description and management address. `.platform`
  and `.ip` are filled from them.
- `.port` is the port name when the neighbour announces one. Otherwise it
  is what the neighbour announces as description, which is all one device
  can know by itself.
- **`topology` finds the name of the far port through the other device.**
  The number a device announces for its port is the number that device
  itself shows for its local port. When both ends of a cable are in the
  list of devices, the link carries both port names. The cable of the
  laboratory is now one link, `ge-0/0/0` to `ge-0/0/0`.
- The cleaned answers of both switches are test files.

### 37.4 Limits

- When only one end of a cable is in the list of devices, and the far end
  announces a number, the link shows the description of the far port.
- A copy of a virtual switch announces the same chassis address as its
  original. LLDP worked all the same. Nothing in Bogolang reads that
  address on Junos.
- The second switch hears eight ports of the first on its one port, an
  effect of the virtual switch. `neighbors` keeps one entry per local port
  and neighbour name, as on every platform.
- The form with `port-id-subtype interface-name` was not observed.
- Optics remain untested: a virtual switch has no transceiver.

The 1856 tests pass on Windows (Python 3.14) and on the Linux VM, with the
type check clean on 49 source files.

## 38. Notes from building Junos, third part: the `change` block (2026-11-18)

Built to section 30.6, with what sections 35 and 37 taught.

The tests use a device made for the tests, which answers as the virtual
switch was seen to answer. The first real changes were then made in the
trial of 38.5, on Bernard's word, on a virtual switch only.

### 38.1 What is built

The sequence of section 30.6, line by line:

1. A dry run prints the lines and sends nothing.
2. The backup, with `show configuration`.
3. A look for somebody else's draft, then `configure exclusive`.
4. The `apply` lines, one at a time. Then `show | compare`, then `commit
   check`.
5. `commit confirmed N comment "bogolang <UTC time>"`. N is 10 without
   `revert_after`.
6. The `verify` lines. `show(...)` is sent as `run show ...`.
7. All true: `commit`. One false: the `rollback` lines, then `commit`.

- A line that may not be sent is refused before anything is sent, in a dry
  run too.
- A line the device refuses, or a draft that fails `commit check`, empties
  the draft (`rollback 0`). Nothing was applied, and the `rollback` lines
  are not sent.
- The 30 second guard: too close to the device's timer, the change is not
  confirmed, and the error says that the device takes it back by itself.
- The session is always left out of configuration mode.
- Every line sent is in the run record with its mark.

### 38.2 What the independent tests found

An Opus agent wrote 100 tests from section 30.6 and a written contract,
without reading the code: the exact order of the lines on every path, the
allowed first words, the refusals, the guard on both sides of its limit,
Ctrl+C before and after the commit, and the lines the device prints
around its answers. **All passed. No fault was found.**

Three older tests said that a change block is refused on Junos, or listed
the platforms that have one. They now say what is true.

### 38.3 Details filled in while building

**Approved by Bernard on 2026-11-18.**

- **How somebody else's draft is found.** Section 30.6 says: enter
  `configure exclusive`, and stop if the device says the draft already
  holds changes. But leaving `configure exclusive` throws away every
  change that was not committed, the other engineer's too. So Bogolang
  first enters a plain `configure`, asks `show | compare`, and leaves.
  Leaving a plain `configure` throws nothing away. If the answer is not
  empty, the change stops there. Only then does it enter `configure
  exclusive`. Between the two, another engineer could begin a draft: a
  short moment, stated here.
- A line with a `|` outside a quoted string is refused, in `apply` and in
  `rollback`.
- The answer of `show | compare` is printed on standard error, after the
  line `Junos NAME will change:`. The run record has no place for a text of
  several lines.
- If the device does not let the login into configuration mode, or the
  configuration is locked by somebody else, the change stops with the
  device's own sentence. Nothing was sent.
- When the confirming `commit` fails, the error says that the device takes
  the change back within N minutes.
- A `verify` line may read only what a session may read (section 30.2).
- The prompt is recognised as a line of its own that ends with `>` or `#`.
  A change that renames the device therefore does not hang.
- The lines the device prints around an answer in configuration mode are
  removed before a `verify` line sees it: `[edit]`, the prompt, and the
  line `# commit confirmed will be rolled back in N minutes` of 35.5.

### 38.4 Limits

- Two routing engines: `commit synchronize` is not sent, as section 30.6
  says.

- The 30 second guard, a lost session and Ctrl+C were tried in the tests
  only, not on the switch.
- One release, Junos 26.2R1.7, on a virtual switch.

### 38.5 The trial on a virtual switch (2026-11-18)

On Bernard's word, on the second virtual switch only (`lab-sw2`), with a
user made for the trial that may configure. The change was one line: a
description on a port that is connected to nothing. After each run the
switch was read from another login.

| # | Trial | Result, as observed |
|---|---|---|
| 1 | Dry run | The lines were printed. The run record was empty: nothing was sent |
| 2 | A change that succeeds, `revert_after 2min` | `commit confirmed 2`, the `verify` line read the new description, `commit`. The switch shows both commits, by the trial user |
| 3 | A `verify` line that is false | `rollback 1` and `commit` were sent. The switch was back to the description of trial 2 |
| 4 | A second line the switch refuses | The switch answered `syntax error`. The draft was emptied. No commit was made and the first line is not on the switch |
| 5 | A draft left by another login | The change stopped before `configure exclusive`. The other login's draft was still there afterwards, unchanged |

What the trial taught:

- **Junos refuses a wrong word while it is typed.** The line then does not
  come back as it was sent. The SSH package waited ten seconds for that
  echo and gave up. Trial 4 ended safely the first time, with nothing
  applied, but with the SSH package's own page of text as the reason. The
  session no longer waits for the echo in a `change` block, and the second
  run of trial 4 gave the plain sentence.
- **A refused line stood in the run record as a success.** It is now a
  failure there, with the reason.
- The sentence for somebody else's draft is `The configuration has been
  changed but not committed`. The code does not rely on it.
- The lines the device prints around its answers while a confirmed commit
  waits (35.5) did not disturb the `verify` line.

The switch was left with the description of trial 2 on its unused port,
no draft, and the trial user.

The 1957 tests pass on the Linux VM on the final code. On Windows (Python
3.14) the full suite passed before the two fixes of the trial (1956
tests), and the three test files of the change block passed after them.
The type check is clean on 49 source files.

## 39. Notes from building Junos, fourth part: the firewall filter test (2026-11-18)

Built to section 30.7: `acl(cfg, "NAME")` on a Junos configuration reads
the firewall filter of that name, and `.permits(...)` says whether traffic
would pass, by which term. It reads a configuration and contacts no
device. With it, the five steps of section 30.10 are built.

### 39.1 What is built

- The filter `firewall family inet filter NAME`, and the older form
  `firewall filter NAME`, which Junos reads as the same thing.
- Terms in order. All kinds of conditions of a term must match. Several
  values of one kind are alternatives.
- Addresses with `except`, by the longest prefix as Junos does. Prefix
  lists of the same configuration, joined with the addresses of the same
  direction.
- Protocols, and ports as numbers, ranges and the port names of Junos.
- The actions `accept`, `discard`, `reject` and `next term`. A term that
  matches and has no final action accepts, as Junos does.
- `Verdict.line` is the name of the term that decides, `.number` its
  position. When no term matches, the line is `implicit discard`.
- **It never guesses.** A condition or an action it does not understand
  stops it with an error when that term is reached. A question that leaves
  out the protocol or a port is refused when the answer depends on it.

On the filter of the laboratory switch it answers as expected: SSH from
the allowed network is permitted by the term `ssh`, SSH from elsewhere is
denied by the term `rest`, and a question with no protocol is refused.

### 39.2 What the independent tests found

An Opus agent wrote a second evaluator of Junos filters from section 30.7,
without opening the code, and compared the two on random filters:

| What | Count |
|---|---|
| Filters, written with braces and as `set` lines | 320 |
| Complete TCP and UDP questions, all answered, all the same | 7,736 |
| ICMP questions answered, all the same | 1,545 |
| ICMP questions refused, each one rightly | 319 |
| Questions with a part left out | 3,200 |
| of those, answered | 2,289 |
| Complete packets checked against those answers, all the same | 45,780 |

No answer was wrong in the random comparison. **One fault was found by a
test written by hand, and fixed:**

- **A term whose conditions are all switched off had vanished.** With its
  conditions gone, such a term matches everything, and it accepts when it
  has no final action. The test had dropped the whole term and gave
  "denied" where Junos permits. The cause: the reader of section 34 keeps
  only the statements at the end of each path, so a term with nothing left
  in effect had no statement. The filter test now reads the switched-off
  statements too, and drops a term only when the mark stands on the term
  itself or above it.

The agent had taken that one shape out of its random filters so the rest
could be compared. The hand-written test covers it and passes now.

### 39.3 Details filled in while building

**Approved by Bernard on 2026-11-18.**

- The older form `firewall filter NAME` is read as family inet.
- `reject` is "does not pass", with or without its reason.
- `count`, `log` and `syslog` change nothing. Every other action stops the
  test: a `policer` may drop traffic, and the test cannot know.
- **A port condition with a question that is ICMP, or has no protocol, is
  refused.** Junos reads the port from the place where TCP and UDP carry
  it, whatever the protocol is. The test cannot say what stands there.
- For `port X`, which means either side: when one port was given and it is
  not X, the test refuses and asks for the other port.
- A prefix list that is missing, empty, or written with `apply-path`
  stops the test when a term that uses it is reached.
- `interface-specific` on a filter changes nothing for the traffic.
- A term with two different final actions stops the test.
- The limit of 34.4 stands: in a saved file, what a filter inherits from
  groups is not counted, and `cfg.warnings` says so.

### 39.4 Limits

- IPv4 only. Where the filter is applied, and in which direction, is not
  known to the test, as on IOS.
- The answers were compared with a second evaluator, not with a device. No
  packet was sent through a filter on a switch.
- Not understood, and therefore refused when reached: `tcp-established`,
  `tcp-flags`, `icmp-type`, `dscp`, fragments, `ttl`, the `-except` forms
  of protocol and port, a filter called from a filter.

The 2066 tests pass on the Linux VM and on Windows (Python 3.14), each in
a full run on the final code, one test file per process. The type check
is clean on 50 source files.

## 40. Design of step 11: the installer and the tools (2026-11-18)

**Approved by Bernard on 2026-11-18, points 1 to 8 of 40.10. He named
part 1 to start.**

Step 11 gives five things: the installer with the engine and the compiler
inside, the one-file builder, the shell, the formatter and the test runner.
Section 10 named their commands and left the rest open. This section fills
it in.

### 40.1 The order of work

Three parts, each shown before the next.

1. **The three tools:** `bogo test`, `bogo shell`, `bogo fmt`. They need
   nothing from outside, and the installer must carry them.
2. **The installer** for Windows and Linux, and `bogo engine install`.
3. **The one-file builder.**

Parts 2 and 3 start with proof tests (40.9), as step 1 did for the
compiler. They need downloads, which Bernard allows one by one.

### 40.2 `bogo test`

| Command | What it does |
|---|---|
| `bogo test` | Run every test of the project |
| `bogo test FILE` | Run the tests of one file |
| `bogo test -k WORD` | Run only the tests whose name holds WORD |

- **Where tests live.** Files named `test_*.bogo` in the folder `tests` of
  the project.
- **What a test is.** A function whose name starts with `test_`, with no
  value to give and none returned. It passes when it ends without an error.
  It uses `assert`, as in Python.
- **A test file is checked like any program.** A file with an error is not
  run, and counts as failed.
- **A test never contacts anything.** Device commands, SNMP, web calls and
  service checks answer from saved outputs, as with `--replay`. The folder
  is `tests/replay`. A command with no saved answer fails the test, and the
  message names the command. Every `change` block runs as with `--dry`.
  `mail` and `webhook` send nothing. `confirm()` answers yes.
- **How the saved outputs are made.** With the command that exists:
  `bogo run --save-replay tests/replay FILE`.
- **The time can be fixed.** `bogo test --now 2027-01-15T10:00` gives every
  test that time, so that tests of work windows and of ages give the same
  result each day.
- **What is shown.** One line per test with passed or failed. For a failed
  test: the file, the line in the `.bogo` file, the line itself and the
  message. Then the totals. The exit code is 0 when all pass, 1 otherwise.
- **How it is built.** A small runner of our own, on the stages that exist.
  pytest is not carried: it would be one more package in the installer for
  what a short runner does. A failed `assert` therefore shows its line and
  its message, not the two values compared. That can be added later.

### 40.3 `bogo shell`

An interactive prompt with every built-in name ready.

- **Each line goes through stage 1,** so the literals work: `10.0.0.1/24`,
  `5min`, `-18.5dBm`.
- **Brackets may be left out** (section 5) when the line begins with the
  name of a built-in function and a space: `ping 10.0.0.1` is read as
  `ping(10.0.0.1)`, and `show d, "show version"` as
  `show(d, "show version")`. A line that is already valid is not touched.
- **A result is shown** when the line is not an assignment. A list of rows
  is shown as `table()` shows it. The last result is kept in `_`.
- **Types are not required and not checked in the shell.** It is a place to
  look, not a place to write programs. This is the one exception to "types
  on every line".
- **No change from the shell.** The `change` block is refused in the shell
  with one sentence: a change is written in a file, where the checker
  demands its rollback and the backup is kept. Device access in the shell
  is read-only.
- **Options:** `--replay FOLDER` (answer from saved outputs, connect to
  nothing), `--record` (show at the end every command sent to a device).
- Inside a project, the shell runs on the environment of the project, so
  its packages can be imported.
- Sessions opened in the shell are closed when it ends. `exit` or the end
  of input leaves it. Ctrl+C stops the running line, not the shell.
- **How it is built.** On the interactive console that Python carries.

### 40.4 `bogo fmt`

| Command | What it does |
|---|---|
| `bogo fmt` | Tidy every `.bogo` file of the project |
| `bogo fmt FILE ...` | Tidy these files |
| `bogo fmt --check` | Change nothing; list the files that would change; exit code 1 if any |

- **The existing tool is Black.** It cannot read a `.bogo` file as it is.
  So each Bogolang literal and each new statement is replaced by a mark
  that is valid Python, Black tidies the result, and the marks are turned
  back.
- **One layout, no settings,** as Black intends, but for one value: lines
  of 100 characters, because device commands and paths are long.
- **The guarantee: `bogo fmt` never changes what a program does.** After
  tidying, Bogolang builds the Python of the file again and compares it
  with the Python of before, as a syntax tree. If they differ in anything,
  the file is left as it was and a sentence says so.
- A file with a syntax error is left as it was, with the error shown.
- Text inside a `template` or an `apply:` block is device text. It is never
  touched.

### 40.5 The installer

**What the engineer does.** One file is downloaded and run. No
administrator right is needed. No internet is needed. Nothing else is
installed.

| | Windows | Linux |
|---|---|---|
| The file | `bogolang-VERSION-windows-x64.exe` | `bogolang-VERSION-linux-x64.run` |
| Made with | Inno Setup | makeself (a shell script with an archive behind it) |
| Installed in | `%LOCALAPPDATA%\Bogolang` | `~/.local/share/bogolang` |
| The command | the `bin` folder is added to the PATH of the user | a link in `~/.local/bin` |
| Removed with | "Apps" of Windows | `bogo uninstall`, which removes the folder and the link |

Removing Bogolang removes the engine with it. Projects, stored logins and
`~/.bogolang` are left alone.

**What is inside.**

```
Bogolang/
  bin/bogo            the command
  engine/3.14/        the Python engine, private
  zig-cache/          the C library of Zig, ready-made
  wheels/             the packages of the built-in commands, for offline use
  LICENSES/           the licence of every part carried
```

- **The first installer carries Python 3.14 and is Bogolang 0.1.0**
  (Bernard, 2026-11-18). 3.14 is the engine the whole suite passes on.
- **The engine** is taken from the project python-build-standalone. It is
  the CPython source, built so that its folder can be placed anywhere. To be
  exact: its builders apply a few small build corrections to make it
  movable. Bogolang takes it as it is and changes nothing. The official
  Windows downloads of python.org cannot be used: the installer one writes
  to the system, and the small one lacks the files the compiler needs.
  There is no official movable Python for Linux at all.
- **Bogolang, the type checker, mypyc, setuptools, Zig and the packages of
  the built-in commands** are installed into the engine, at fixed versions
  that were tested together.
- **The command `bogo`** is a small program that starts the engine with
  Bogolang. On Windows it is a real `.exe`, compiled from a few lines of C
  with the Zig we carry: a `.cmd` file would ask "Terminate batch job?" at
  each Ctrl+C, which `watch` and `listen` use to stop. On Linux it is a
  shell script.
- **The C library of Zig is carried ready-made** (section 13: without it
  the first compile takes about 15 minutes). The compiler is told to use
  `zig-cache`. Whether a cache built on one machine is accepted on another
  is not proven: proof test 1 of 40.9.
- **Project environments work with no internet.** Today each new project
  downloads the packages of the built-in commands. With the installer, a
  new environment sees the packages of the engine and holds only what the
  project adds with `bogo add`. A project can still hold its own version of
  any package: its own comes first. Gain: no download and about 200 MB less
  per project.
- **The lock file changes with it.** `bogo.lock` holds the packages the
  project added, at exact versions. The packages of the built-in commands
  are fixed by the Bogolang release, which the lock file names on its first
  line.
- **Bogolang's own types compiled** (20.5): the installer build compiles
  `units.py` and `net.py` to native code if, and only if, the whole test
  suite then gives the same results on both systems. Otherwise they stay
  as they are and the limit of 20.5 stands.
- **The shell opens like an app** (added and approved by Bernard on
  2026-11-18). On Windows the installer adds two entries to the Start
  menu, under "Bogolang": "Bogolang Shell", which opens a terminal window
  that runs `bogo shell`, and "Bogolang Terminal", which opens a terminal
  window in the Documents folder with `bogo` ready. A desktop icon for the
  shell is a tick box in the installer, off by default. On Linux the
  installer adds "Bogolang Shell" to the applications menu; on a machine
  with no desktop this changes nothing. It is the same shell in a terminal
  window, not a graphical program. Opened this way it starts outside any
  project: for the packages of a project, the engineer types `bogo shell`
  in the project folder.
- **The icon** (chosen by Bernard on 2026-11-18 among three drawings): the
  prompt mark `b>`, white on navy 1F3864, on a square with rounded
  corners. It is in `bogolang/data`: `icon.svg` is the drawing,
  `icon.ico` holds the sizes 16, 32, 48 and 256 for Windows, and
  `icon-48.png` and `icon-256.png` are for Linux. The 16 pixel size comes
  from a second drawing, `icon-small.svg`, with thinner lines and a wider
  gap, so that the b and the prompt sign stay apart. `tools/make_icon.py`
  builds the files from the two drawings. The installer, the Start menu
  entries, `bogo.exe` and packed programs carry this icon.
- **Sizes are measured when the first installer is built** and written
  here. The estimate of the README stands until then.
- An installed Bogolang without the installer (`pip install bogolang`)
  keeps working as today. Nothing above is required to run it.

### 40.6 `bogo engine install`

| Command | What it does |
|---|---|
| `bogo engine install 3.15` | Download that engine and place it beside the current one |
| `bogo engine install 3.15 --from FILE` | The same from a file brought by hand, for a PC with no internet |

- The source is the same as for the engine of the installer. The download
  is checked against its published SHA-256 sum before it is unpacked.
- It goes to `~/.bogolang/engines/3.15`, where `bogo engine list` and
  `bogo engine use` already look.
- A new engine has no compiled library and no ready C library for its
  version. Programs on it run, and compile after a first slow build. The
  message says so.

### 40.7 The one-file builder

**The command word.** Section 10 gave `bogo build FILE` to "make one file
to share". Since step 6, `bogo build` compiles to native code. Proposal:
`bogo build` keeps its meaning of today, and the new command is
`bogo pack FILE`.

| Command | What it does |
|---|---|
| `bogo pack FILE` | Check, compile, and make `FILE` without its ending (`.exe` on Windows) in the folder `dist` |
| `bogo pack FILE --name NAME` | Give the file another name |
| `bogo pack FILE --icon FILE` | Put the engineer's own icon on the file (added and approved by Bernard on 2026-11-18). Without it, the file carries the Bogolang icon |

- **The existing tool is PyInstaller,** carried in the installer.
- **What the file holds:** the engine, the program in its compiled form
  where it compiled, the built-in commands and the packages of the project.
  The other PC needs neither Bogolang nor Python.
- **What it never holds:** stored logins, tokens, mail settings or
  webhooks. They stay in the protected store of each PC.
- **Logins on the other PC.** A packed program that opens device sessions
  needs a login stored on the PC where it runs. That PC has no `bogo`
  command. So the packed file answers one more first word: `app --login
  [PROFILE]` stores a login there, as `bogo login` does, and
  `app --logout [PROFILE]` removes it.
- A program with an error is not packed.
- **The safety options stay** and go first, as with `bogo run`:
  `app --dry`, `app --replay FOLDER`, `app --record`, `app --yes`.
- The checker and the compiler are not inside: a packed program cannot
  check or compile other programs.
- A file made on Windows runs on Windows, one made on Linux on Linux.
- **A known trouble:** some antivirus products flag one-file programs made
  this way, because malware uses the same tool. It cannot be designed
  away. A signed file helps; signing is left to step 12 (40.8).

### 40.8 Left for later

- `bogo upgrade`: it needs the place where releases are published, which
  is step 12.
- `bogo fix`: there is one edition, so there is nothing to rewrite yet.
- Signing the Windows installer and the packed files. Without it Windows
  shows its "unknown publisher" warning. A certificate is Bernard's call.
- macOS, and ARM processors. The first installers are for x64.
- Linux systems that are not built on the GNU C library, such as Alpine.
  The first Linux installer is for the common family: Ubuntu, Debian,
  Red Hat and the like (added on Bernard's word, 2026-11-18).
- The PyPI starter that fetches the installer (step 12).

### 40.9 Not proven: the proof tests that come first

| # | Question | How it is tested |
|---|---|---|
| 1 | Is a ready-made Zig cache accepted on another machine and under another path? | Build it on one machine, carry it to a clean one, time a first compile |
| 2 | Does the movable engine compile with mypyc and Zig as the present engine does, and pass the suite? | The whole suite on it, on Windows and on VM 120 |
| 3 | Does PyInstaller pack a program with compiled modules and the built-in commands, and does the file run where no Python is? | Pack a program that reads a saved device output; run it on a clean machine |
| 4 | Does Black keep every Bogolang file of the tests and examples the same program? | The guarantee of 40.4 on every `.bogo` file we have |

A clean Windows machine is needed for 1 and 3. The lab has none today.
Without one, the Windows side is tested under another user and another
path on this PC, and the section will say that this is weaker.

If test 1 fails, the fallback is to build the C library during the
installation, with a progress line and an honest "about 15 minutes, once".
If test 3 fails, the fallback is a folder to share instead of one file.

### 40.10 What Bernard is asked to approve

1. The three parts and their order (40.1).
2. `bogo test`: the rules of 40.2, and a runner of our own instead of
   pytest.
3. `bogo shell`: no type check, and no `change` block (40.3).
4. `bogo fmt` on Black, lines of 100, with the guarantee (40.4).
5. The installer: per user with no administrator right, the engine from
   python-build-standalone, Inno Setup and makeself (40.5).
6. Project environments that see the packages of the engine, and the lock
   file that follows (40.5). This changes section 9.
7. `bogo pack` as the word for the one-file builder, on PyInstaller
   (40.7).
8. What is left for later (40.8).

## 41. Notes from building step 11, first part: the three tools (2026-11-18)

### 41.1 What is built

- **`bogo test`** (`cli.py`, `_test.py`): as in 40.2. Each test file runs in
  its own process, so the tests of one file cannot disturb those of
  another.
- **`bogo shell`** (`cli.py`, `shell.py`): as in 40.3, on the interactive
  console that Python carries.
- **`bogo fmt`** (`cli.py`, `fmt.py`): as in 40.4, on Black, with the
  guarantee.
- The reader gained `source_of`, which reads Bogolang from a text instead
  of a file. The formatter and the shell need it.
- Black is added to the packages Bogolang needs.

### 41.2 What the independent tests found

An agent wrote 123 tests from the contract of 40.2 to 40.4, before reading
the code. Seven failed at first. They showed three faults, all corrected.

- **A test file with a type error was run as if it were sound.** When one
  test file had a syntax error, the type check of all the other files did
  not take place, and they were run all the same. Now a test file with an
  error is left out and the rest is built again, until a build finds
  nothing new. Only files that were checked in full are run.
- **A test file with an error was counted but not named** in the list of
  results. It now has its line and "FAILED  the file has an error and was
  not run".
- **The shell function that turns a line into Python** did not say when
  more lines were needed, though its own description promised it. The
  shell itself worked.

A fourth fault was found by hand: `bogo test FILE` was stopped by an error
in another test file. It no longer is.

### 41.3 Proof test 4 of 40.9: passed

`bogo fmt --check`, which writes nothing, was run on the 25 trial programs
kept outside the repository. All 25 pass the guarantee: 8 would be tidied
and 17 are already tidy. The agent's samples, about 60, pass it too. No
input was found that makes the guarantee refuse a file.

### 41.4 Details filled in while building

**Approved by Bernard on 2026-11-18.**

- In a test, `ping`, `tcping`, `trace`, `resolve` and `scan` answer from
  saved outputs, like every other command: section 42. (At first they were
  refused in a test, because they had no saved answers at all.)
- An error in a file that is not a test file: no test is run, exit code 2.
- No test function found: one sentence, exit code 2.
- Tests run uncompiled.
- `--now` takes an ISO time, best with its offset:
  `2027-01-15T10:00:00+01:00`. A value that is not a time is refused.
- A test file is checked with the whole project, as `bogo check` does.
- **`bogo fmt` leaves the header line of a new statement as written**
  (`for ... where ... parallel`, `wait until`, `retry`, `only between`,
  `every`, `watch`, `alert when`, `on`, `change on`, `rule`). Only its
  indentation follows the rest. The lines under it are tidied.
- **The whole inside of a `change` block and of a `rule` block is never
  touched.** It is moved as one piece when the indentation changes.
- The white space of a documentation string may change, as Black does.
  The guarantee allows this and nothing else.
- A file keeps its line endings (Windows or Unix) and its byte-order mark.
- `bogo fmt` with no file tidies every `.bogo` file of the project, except
  in folders whose name starts with a dot.
- A file that holds one of the mark names of the formatter (`_bgl1_` and
  the like) is left as it was.
- **In the shell, brackets may be left out after a function only,** not
  after a type: `ping 10.0.0.1`, but `IP("10.0.0.1")`.
- A value of Bogolang is shown as `print` shows it. A list of rows is
  shown as a table.
- The shell does not run in dry mode. `mail(...)` typed in the shell sends
  a mail, as the engineer asked.

### 41.5 Limits

- **The shell was tried with lines fed to it, not by a person at the
  keyboard.** Ctrl+C on a running line, and line editing, are not proven.
- The `.bogo` files of the project cannot be imported in the shell yet.
  Python packages of the project can.
- Importing `main.bogo` from a test runs what stands at its top level, as
  in Python. A program meant to be tested keeps its work in functions.
- A failed `assert` shows its line and its message, not the two values.
- `bogo fmt` does not tidy inside the header of a new statement.
- The options `--replay` and `--record` of the shell have no test in the
  suite. They were tried once by hand, with lines fed to the shell on the
  saved outputs of the two lab switches, and both worked.

## 42. Saved answers for the reach commands (2026-11-18)

**Asked for by Bernard on 2026-11-18 ("build it now"), after the gap below
was shown to him.**

### 42.1 The gap

`ping`, `tcping`, `trace`, `resolve` and `scan` were built in step 4, before
replay existed, and were never given it. So `--save-replay` did not save
their results, and **a program run with `--replay` still sent real pings**,
while its device sessions were replayed. Section 6 said that a replay
connects to nothing. For these five commands that was not true.

### 42.2 What is built

- With `--save-replay FOLDER`, each of the five writes its answer to
  `FOLDER/reach/COMMAND_TARGET.txt`.
- With `--replay FOLDER`, and in `bogo test`, each reads its answer from
  there and contacts nothing. With no saved answer the command fails, and
  the message names the command, the target and the file needed.

| Command | File | What the file holds |
|---|---|---|
| `ping(10.0.0.1)` | `ping_10.0.0.1.txt` | the text the system's ping printed |
| `tcping(10.0.0.1, 22)` | `tcping_10.0.0.1_port_22.txt` | `open` or `closed` |
| `trace(10.0.0.1)` | `trace_10.0.0.1.txt` | the text the system's trace printed |
| `resolve("core1.example.net")` | `resolve_core1.example.net.txt` | the addresses, one per line |
| `resolve(10.0.0.1)` | `resolve_10.0.0.1.txt` | the name |
| `scan(10.0.0.0/24)` | `scan_10.0.0.0_24.txt` | the addresses that answered |
| `scan(10.0.0.0/24, port=22)` | `scan_10.0.0.0_24_port_22.txt` | the same |

The files are plain text, so an engineer can write one by hand for a test:
a `tcping` file that says `closed`, or a `scan` file with three addresses.

### 42.3 Details filled in while building

**Approved by Bernard on 2026-11-18.**

- A saved ping from Windows replays on Linux and the other way round: the
  reader of ping text knows both.
- **One answer per target.** The count and the timeout of a ping are not
  part of the file name. A program that pings the same host several times
  gets the same answer each time in a replay. The last one saved wins.
- A scan is saved as one answer, not as one file per address.
- "This name does not exist" and "this address has no name" are answers.
  They are saved and replayed as such.
- A host given by name is looked up first, so its replay needs the
  `resolve` file too. An address written as text, `ping("10.0.0.1")`,
  needs no lookup. Before, it went through the name lookup of the system.
- A saved file that cannot be read as an answer is refused with one
  sentence that says to save it again.

### 42.4 Limits

- The five commands wrote nothing to the run record (`--record`) when this
  part was built. Section 43 adds them.
- Not tried on a real network in this part: the tests feed saved ping and
  trace texts, and use 127.0.0.1.

## 43. The reach commands in the run record (2026-11-18)

**Asked for by Bernard on 2026-11-18 ("now").** It lifts the first limit of
42.4.

Each call of `ping`, `tcping`, `trace`, `resolve` and `scan` now writes one
line to the run record, which `--record` shows at the end.

| Call | Device column | Command column | When it is "not ok" |
|---|---|---|---|
| `ping(10.0.0.1)` | `10.0.0.1` | `ping` | no reply |
| `tcping(10.0.0.1, 22)` | `10.0.0.1` | `tcping port 22` | the port did not open |
| `trace(10.0.0.1)` | `10.0.0.1` | `trace` | only when the command itself fails |
| `resolve("core1.example.net")` | `core1.example.net` | `resolve` | the name does not exist |
| `resolve(10.0.0.1)` | `10.0.0.1` | `resolve` | no name |
| `scan(10.0.0.0/24)` | `10.0.0.0/24` | `scan` | only when the command itself fails |
| `scan(10.0.0.0/24, port=22)` | `10.0.0.0/24` | `scan port 22` | the same |

Details filled in while building. **Approved by Bernard on 2026-11-18.**

- **A ping with no reply is written as "not ok"**, with the reason
  "no reply". The record is read to see what happened on the network, and a
  host that does not answer is what the engineer looks for. The program
  itself is not stopped: `ping` still gives its result.
- A scan is one line, not one line per address.
- A ping of a host given by name writes two lines: the lookup of the name,
  then the ping.
- A missing saved answer in a replay is written as "not ok", with the
  sentence that names the file.
- A mistake of the program, such as a port out of range, writes no line:
  nothing was sent.

The 2205 tests pass on the Linux VM and on Windows (Python 3.14), each in
a full run on the final code, one test file per process, 54 files. The
type check is clean on 53 source files.

## 44. Step 11, second part: the proof tests, and two changes to the design (2026-11-19)

**Written on Bernard's word of 2026-11-19. Approved by him the same day,
with the pip settings of the user kept (44.5, point 3).**

### 44.1 Proof test 2, the movable engine: passed

The engine is Python 3.14.10 from python-build-standalone, release 20261110,
the "install only, stripped" files for Windows x64 and for Linux x64 (GNU).
Each was unpacked into a plain folder. The packages were installed into it
with the same versions as the development environment.

| System | Result |
|---|---|
| Linux VM | 2205 passed, 54 files, all clean, the real compile included |
| Windows | 2205 passed, 54 files, all clean, the real compile included |

On Windows, Bogolang 0.1.0 was also installed into the engine as a normal
package, and `bogo` answered from it.

Not proven by this test: the engine on a PC that never had Python. The
Windows PC of the test has two installed Pythons. Section 44.4 deals with
that.

### 44.2 Proof test 1, the ready-made Zig cache: failed on Windows

Measured on the Windows PC, with one small C file compiled and linked as a
library, and Zig 0.17.1:

| What was changed | Result |
|---|---|
| No cache | 1271 seconds |
| Same Zig, cache present | 5 to 10 seconds |
| The cache folder moved | 4 seconds: accepted |
| The folder of Zig renamed | 7 seconds: accepted |
| Zig copied fresh to another folder, new file dates | 1080 seconds: rebuilt |
| Zig copied fresh, file dates kept | still building after 120 seconds |
| Zig copied fresh and started from its own folder | 1218 seconds: rebuilt |

The real compile test agrees. On the new engine it took 24 minutes,
although the PC already held a full cache made by another copy of the same
Zig.

Observed: the cache survives a move and a rename. It does not survive a
fresh copy of Zig. An installation is always a fresh copy. So a cache
carried in the installer would be rejected on every PC.

Inferred, not proven: Zig ties its cache to the identity of its own files
on the disk.

This is a matter of Windows only. On Linux the first compile was quick from
the start (section 13).

The first build is longer than section 13 said: about 20 minutes on this
PC, not 15.

### 44.3 The change: the first build runs in the background

**Replaced by section 46 on 2026-11-19, before it was built.** The text
stays as the record of what was decided first.

This replaces "the C library of Zig is carried ready-made" in 40.5, and the
fallback of 40.9. **Bernard chose it on 2026-11-19, with one condition: the
user must be clearly notified.**

- The Windows installer carries no Zig cache. It is about 70 MB smaller.
- As its last act, the installer starts the first build in the background.
  The installation itself ends in about a minute.
- `bogo` works at once. Until the build is done, every program runs
  uncompiled, with the same result (the rule of section 2).
- The cache is in the folder of Bogolang (`zig-cache`), not in the user's
  own Zig folder. A Zig that the user has is not touched and not used.

**How the user is told.** Four places, so that it cannot be missed:

1. The last page of the installer says it in plain words: "Bogolang is
   ready. It is now preparing its compiler in the background. This takes
   about 20 minutes, once. You can use Bogolang now. Until then your
   programs run uncompiled, with the same result."
2. While the build runs, `bogo run`, `bogo build`, `bogo test` and
   `bogo shell` print one line first: "The compiler is being prepared
   (started at 14:02, about 20 minutes in all). This run is not compiled."
3. `bogo build` and `bogo run --compiled` ask for compiled code. They do
   not pretend. They say that the compiler is not ready, and when it
   started, and they wait for it with a line that shows the time passing.
   Ctrl+C stops the wait and nothing is lost.
4. The first `bogo` command after the build has ended prints once: "The
   compiler is ready." `bogo engine` shows the state at any time.

If the PC is switched off during the build, the next `bogo` command starts
it again and says so. If the build fails, every `bogo` command says so in
one line, with the path of the log, until it succeeds. Programs still run
uncompiled.

On Linux nothing of this is needed, and nothing is shown.

### 44.4 The rule: Bogolang runs on its own resources

**Asked for by Bernard on 2026-11-19:** many PCs already have a Python.
It must not conflict with the one inside Bogolang. Bogolang runs 100 % on
what it carries.

The rule has two sides.

**Bogolang does not use what the PC has.**

- The launcher starts the engine by its full path. It never looks for
  `python` on the PATH and never uses the `py` launcher.
- The engine is always started in Python's isolated mode, by the launcher
  and by Bogolang for each process it starts itself (the type check, the
  compile, the tests, the shell). In that mode Python ignores the settings
  that steer it from outside: `PYTHONPATH`, `PYTHONHOME`, `PYTHONSTARTUP`
  and the like, and the packages the user installed for their own Python
  (the "user site" folder).
- On Windows a normal Python also reads a list of folders from the
  registry, which an installed Python of the same version fills. The
  engine is made to ignore it (a `._pth` file beside it; the exact means
  is settled by the proof below).
- Today Bogolang hands the user's `PYTHONPATH` on to the processes it
  starts (`cli.py`, `native.py`). That stops.
- The compiler is the Zig that is carried, with its own cache folder.
- A project environment is made from the engine of Bogolang and sees its
  packages only (40.5). It never sees an installed Python.

**Bogolang does not disturb what the PC has.**

- It writes no Python key to the registry and takes no file type. `.py`
  files open as before.
- It puts one name on the PATH: `bogo`. No `python`, no `pip`.
- The `py` launcher and other tools do not list it as a Python.
- It installs nothing outside its own folder, but the menu entries and,
  on request, the desktop icon.

**What it still takes from the PC, said plainly.** "100 %" cannot cover
these, and it should not:

| Taken from the PC | Why |
|---|---|
| The system itself: the libraries of Windows, the GNU C library on Linux | Every program does |
| The `ping` and trace commands of the system | `ping()` and `trace()` use them |
| The protected store of the PC | Logins and tokens are kept there, not in files |
| The network settings: proxy, DNS, certificates of the company | The engineer needs them to reach devices and to add packages |
| The pip settings of the user, if any | A company package index or proxy set there must keep working for `bogo add` |

The last line is a choice. The other way is to ignore the pip settings
too. Then `bogo add` fails behind a company proxy until the engineer sets
it again for Bogolang.

**The plain `.py` files beside a program stay importable.**
That is the project of the engineer, not the PC's Python.

**How it is proven.** A test with a hostile setting, on Windows and on
Linux:

1. `PYTHONPATH` points to a folder with a false `json.py` and a false
   `bogolang` package. `PYTHONHOME` points to an installed Python.
   `PYTHONSTARTUP` names a file that writes a mark.
2. A false `python` and a false `zig` come first on the PATH. Each writes
   a mark when it is started.
3. The user site folder of the same Python version holds a false package.
4. Then: a program is run, type-checked, compiled and tested, and the
   shell is started. No mark may appear. Every module and every library
   loaded must come from the folder of Bogolang or from the system. The
   test lists them and fails on any other path.

The Windows PC of the tests has Python 3.14 and 3.15 installed. The Linux
container made for these tests carries the Python 3.13 of its Debian. Both
are the case Bernard describes. The case "no Python at all" is the second
PC before publication (decided on 2026-11-19).

### 44.5 What Bernard is asked to approve

1. The background build and the four notices of 44.3.
2. The rule of 44.4 and its proof.
3. The pip settings of the user are kept (the last line of the table).

## 45. Notes from building step 11, second part: own resources (2026-11-19)

The first piece of the second part: the rule of 44.4, in code and proven.
The installer itself, `bogo engine install` and `bogo uninstall` are not
built yet. The background build of 44.3 is replaced by section 46.

### 45.1 What is built

- **Isolation** (`project.py`, `cli.py`, `native.py`). A Bogolang that was
  started isolated starts every Python process isolated too: the program,
  the tests, the shell, the compile, pip and the making of an environment.
  At its start it also drops every setting whose name begins with `PYTHON`
  and switches the user folder of packages off, for itself and for all it
  starts. The type checker and the compiler start Pythons of their own,
  and this reaches them too.
- **The user's `PYTHONPATH` is no longer handed on** by an isolated
  Bogolang. A Bogolang installed with pip into a Python of the user is not
  isolated and behaves as before: there the Python is the user's own.
- **Project environments see the engine's packages** (40.5). One file,
  `bogolang.pth`, in the environment names the folder of Bogolang and the
  packages beside it. It is read after the environment's own packages, so a
  version the project added comes first. A new project downloads nothing.
  The file is checked at each use and written again if Bogolang moved.
- **An environment on another engine** than the one Bogolang runs on still
  gets its own copies of the packages of the built-in commands: compiled
  packages fit one engine only.
- **`bogo.lock`** holds what the project added, at exact versions. Its
  first line names the Bogolang release. An older lock file, which also
  lists the packages of the built-in commands, still works.
- **The Zig cache** of an installed Bogolang is in its own folder,
  `zig-cache`. A Bogolang installed another way uses Zig's usual folder, as
  before.
- **Bogolang is marked as a typed package** (`py.typed`). The type checker
  then finds an installed Bogolang among the packages by itself.
- **The launcher**: `tools/launcher.c` for Windows and `tools/launcher.sh`
  for Linux, as in 40.5. The Windows one is 242 kB with the icon. It hands
  the command line on untouched, waits, and returns the exit code. Ctrl+C
  is left to the engine.
- **The proof**: `tools/check_install.py INSTALL_FOLDER`, as in 44.4.

### 45.2 Details filled in while building

**Bernard left both to my judgment on 2026-11-19 ("do what is wise and
appropriate"). Both are kept.**

- **The shell adds the folder of the engineer to its search path itself**:
  the project folder, or the current folder outside a project. An isolated
  engine does not do it, and the files beside the engineer must stay
  importable.
- **The proof accepts one library from outside on Windows**: the one that
  the antivirus of Windows places in every process, from its own folder
  under `ProgramData`. Nothing else outside the system folder is accepted.
- **The proof does not plant a registry list.** See 45.4.

### 45.3 Checks

| Check | Result |
|---|---|
| The proof, clean Linux container with Debian's Python 3.13, layout made on another machine | Passed |
| The same with the isolation removed from the launcher | Failed, as it should |
| The proof, Windows PC with Python 3.14 and 3.15 installed and a user folder of packages for 3.14 | Passed |
| Full suite, Windows | 2205 passed, 54 files, all clean |
| Full suite, Linux VM | 2205 passed, 54 files, all clean |
| Type check | Clean, 53 source files |

The proof covers: check, run, run compiled and the shell for a single
program, and new project, run, test, shell and `fmt` in a project. Before
isolation, the engine on the Windows PC did read the user folder of
packages of the installed Python 3.14: the case is real.

The proof found two faults on its first run, both corrected: inside a
project the type check failed in the installed layout, because the folder
of all packages was named as if it were the user's code; and the shell
could not import the files beside it.

### 45.4 Not proven

- **The registry list of Windows: proven later the same day**, see 47.1.
- A PC with no Python at all (the second PC before publication).
- The tests of this piece are mine: three changed tests in
  `test_project.py`, and the proof script. No independent tests were
  written for it.
- An environment on another engine than the running one, in the installed
  layout: not tried. `bogo engine install` comes first.

### 45.5 A correction to 44.2

During this work I thought that Zig rebuilt its C library for every new
project folder. A longer test showed that this is wrong. There are two
cases only: Zig started from a folder that contains Zig itself, and from
any other folder. Every project is in the second case, and they share one
cache. Nothing was changed for it.

The 2205 tests pass on the Linux VM and on Windows (Python 3.14), each in
a full run on the final code, one test file per process, 54 files. The
type check is clean on 53 source files.

## 46. The C library of Windows, carried ready-made (2026-11-19)

**Bernard asked on 2026-11-19 whether 20 minutes of compiling is not too
much, and whether there is no better way. There is. He approved this
approach the same day, in place of the background build of 44.3, and
this section as written after the full runs.**

### 46.1 Why the background build was not good enough

- It would come back at every upgrade. A fresh copy of Zig rebuilds
  (44.2), and an upgrade replaces the files of Zig.
- The PC is busy for 20 minutes, on all its cores. Only one PC was
  measured; a slower one takes longer.
- A build of 20 minutes can be cut short on any installation.

### 46.2 The approach

On Windows, Zig spends that time building 24 library files: the start
code of a library, the C library of MinGW-w64, its own small C library,
the compiler support library, and the import libraries of the Windows
system. They are the same for every program.

- They are built once, when the installer is made, and collected from the
  list that Zig hands to its linker.
- The installer carries them in a folder `winlibs`. They take 14 MB.
- When a program is compiled, Bogolang hands these files to the linker
  itself and tells Zig not to make its own (`-nostdlib` at the link step
  only; the compile step is unchanged and keeps Zig's headers).
- The cache of Zig plays no part any more. So it does not matter that a
  fresh copy of Zig would reject it.

The layout of 40.5 changes in one line: `zig-cache/`, "the C library of
Zig, ready-made", becomes `winlibs/` on Windows. A folder `zig-cache`
still exists; Zig keeps a few small files there.

A Bogolang installed another way than by the installer has no `winlibs`
folder and compiles in Zig's normal way, as before.

On Linux nothing changes. There the first compile was quick from the
start.

### 46.3 What it replaces

- The background first build and its four notices (44.3). Not built.
- "The C library of Zig is carried ready-made ... `zig-cache`" in 40.5,
  and the fallback of 40.9.
- Approach B, a second compiler for Windows (`llvm-mingw`), was not
  needed and not tried.

### 46.4 Checks

Measured on the Windows PC, each time on a fresh copy of Zig with an empty
cache:

| Case | Time |
|---|---|
| Zig's normal way | about 20 minutes |
| With the ready libraries: one small C file, compiled, linked, loaded and called | 5 seconds |
| With the ready libraries: `bogo run --compiled` on a Bogolang program, check and compile included | 49 seconds |
| With the ready libraries: the whole proof of 44.4, compile included | 1 minute 37 seconds |

After these runs the cache of Zig held 2 MB.

The compile tests of the development copy pass (`test_native.py`,
`test_exec.py`). The type check is clean on 53 source files.

The 2205 tests pass on the Linux VM and on Windows (Python 3.14), each in
a full run on the final code, one test file per process, 54 files.

### 46.5 Not proven

- Another PC. The libraries were built and used on the same PC. The
  method does not depend on the PC, since the cache plays no part, but
  only the second PC proves it.
- Larger programs. A program that needs a Windows library outside the 24
  fails at the link step and runs uncompiled, with the message of the
  linker. The installer build must collect the list from a real compile
  of Bogolang's own modules, not from one small file.
- The licences of the 24 files. They come from Zig, MinGW-w64 and LLVM.
  They are checked with everything else the installer carries.

### 46.6 What follows from it

- The libraries are tied to the version of Zig. They are rebuilt when the
  installer moves to a new Zig, and only then.
- `tools/check_install.py` builds its false programs of Windows with
  these libraries too, so the proof no longer starts a long build.

## 47. Two points closed on Bernard's word (2026-11-19)

### 47.1 The registry list of Windows

A normal Python on Windows reads extra folders from the registry, under
`Software\Python\PythonCore\VERSION\PythonPath`, which an installed Python
of the same version may fill. Section 45.4 left this unproven. Bernard
left the test to my judgment.

The test made one temporary key under the user, for version 3.14, that
named an empty temporary folder. It asked the engine for its search path,
plain and isolated, and removed the key again in every case.

| The engine started | The planted folder |
|---|---|
| Plain | read |
| Isolated, as Bogolang starts it | not read |

So the conflict is real on Windows, and isolated mode stops it. No
`._pth` file is needed. After the test the registry was as before: checked.

### 47.2 A value written out inside a call to code with no types

Found while building the proof of 44.4. This line was refused, with "the
type of this value is unknown" under the dictionary:

```
print(json.dumps({"x": x}))
```

`json.dumps` takes "anything". The type checker then types a list, dict or
set that is written inside the call from that parameter, as "a dict of
anything", and the rule of 15.3 reported it. But nothing in it is unknown:
it is written right there. The same value on a line of its own was
accepted.

**The change** (`checker.py`): this message is dropped when it stands
exactly on a value written out in full: a list, a dict, a set, a tuple, a
comprehension, or one key-value pair of a dict.

**Why nothing is lost.** A part of such a value that really is unknown
gets a message of its own, on that part. That message stays. So
`json.dumps({"x": json.loads("1")})` is still refused, and the message now
points at `json.loads("1")` and no longer at the whole dictionary.

**One limit.** The place is compared in two countings that differ on a
line with letters outside ASCII before the value. There the old message
stays. It errs on the strict side.

Two tests in `test_untyped.py`: the accepted forms, run to their output;
and the refused form, with the place of its message.

The 2207 tests pass on the Linux VM and on Windows (Python 3.14), each in
a full run on the final code, one test file per process, 54 files. The
type check is clean on 53 source files.

## 48. Notes from building step 11, second part: the installer (2026-11-19)

### 48.1 What is built

- **`tools/build_installer.py`** builds the installer for the system it
  runs on, from the engine file and the source. In order: it unpacks the
  engine, installs the packages at the versions of `tools/versions.txt`
  and Bogolang itself, builds or reuses the C library files of Windows
  (46), makes the command, gathers the licences, runs the proof of 44.4
  on the result, and makes the installer. If the proof fails, no installer
  is made.
- **`tools/versions.txt`**: the 57 packages the installer carries, at the
  exact versions the full suite passed on, on the engine of the installer,
  on both systems.
- **The Linux installer** (`tools/install.sh`, inside a makeself file): as
  in 40.5. It first checks that the engine starts on this machine and
  says so in plain words if it does not. It writes only under the home
  folder.
- **`bogo uninstall`** (Linux): removes the folder, the link, the menu
  entry and the icons. It asks first; `--yes` does not ask. It removes the
  link only if the link points to this Bogolang. On Windows it says where
  to remove Bogolang.
- **The script for Inno Setup** (`tools/installer.iss`): as in 40.5, with
  the two menu entries, the desktop icon as a tick box that is off, and
  the folder of the command put on the PATH of the user and taken off
  again on removal. **It was written and not yet run**: see 48.4.
- **The Windows launcher** uses the system directly and no C library. It
  is 24 kB and is linked with the ready library files.
- **`LICENSES/`** in the installed folder: the licence text of every part,
  and `INDEX.txt`, one line per package with the licence it states.

### 48.2 Details filled in while building

**Approved by Bernard on 2026-11-19.**

- **No `wheels` folder is carried.** Section 40.5 planned one, for
  projects without internet. Since a project environment now sees the
  packages of the engine (45.1), a new project needs no package file at
  all. The folder would only add size.
- **The installed folder holds no ready-compiled Python files**
  (`__pycache__`). Python writes them at first use, in the folder of the
  user. The installer is smaller; the very first start of `bogo` is a
  little slower.
- **Installing over an older Bogolang replaces it**: on Linux the old
  folder is removed first; on Windows the folders of the old one are
  removed before the new files are placed. Nothing outside the folder of
  Bogolang is touched.
- **The Linux installer adds no line to the shell settings of the user.**
  If `~/.local/bin` is not on the PATH, it prints the line to add.

### 48.3 Checks

| Check | Result |
|---|---|
| Linux: the installer built on the test VM by the script, proof included | Made: `bogolang-0.1.0-linux-x64.run`, 131 MB |
| Linux: that file run in the clean container as a plain user | Installed, `bogo` answers |
| Linux: the proof of 44.4 on that installation | Passed |
| Linux: `bogo uninstall --yes` | Folder, link, menu entry and icons gone |
| Windows: the layout built on the PC by the script, proof included | Made, proof passed |
| Windows: the new launcher, by hand | Starts the engine; arguments with spaces and quotes pass; a missing engine gives a plain message |
| Windows: the installer file, made by Inno Setup from that layout | Made: `bogolang-0.1.0-windows-x64.exe`, 115 MB. The script compiled with no error. The file was not run |
| Full suite, Windows and Linux, on the final code | 2207 passed on each, 54 files, all clean |

Sizes, measured: the installed folder is 787 MB on Linux and 603 MB on
Windows. The installer file is 131 MB for Linux and 115 MB for Windows.

### 48.4 Not proven

- **What the Windows installer does when it runs.** The file is made,
  but it was never run. The menu entries, the desktop icon, the PATH of
  the user and the removal are untested.
- The Linux installer on a machine with no network at all. The container
  had a network; the installer does not use it, by its code.
- The menu entry of Linux on a real desktop. The container has none.
- A Linux of the Red Hat family. Only Ubuntu (build) and Debian (install).
- An installation over an older Bogolang.
- `bogo uninstall` has no test in the suite: it was tried once, in the
  container.

### 48.5 The licences of what is carried

Read from what each package states. This is a list for Bernard, not legal
advice.

- Most packages state MIT, BSD, Apache 2.0 or the Python licence.
- **`paramiko` and `scp` state the LGPL** (2.1). They are carried
  unchanged, as separate packages, with their licence text. This is the
  usual way to carry an LGPL library.
- `pysnmp` states no licence in its fields; its licence file is carried
  (BSD 2-clause by that file).
- The engine carries the licence file of python-build-standalone, which
  lists Python and the libraries built into it.
- The Linux installer is made with makeself (GPL 2 or later). Its small
  start script is part of the installer file. The makeself project states
  that files made with it are not bound by its licence. Not checked
  beyond that statement.
- Inno Setup has its own free licence, which allows commercial use.

### 48.6 Still to build in the second part

`bogo engine install` (40.6). A first run of the Windows installer.
Bogolang's own types compiled (40.5), which is allowed only if
the whole suite then gives the same results.

## 49. The Windows installer run, and `bogo engine install` (2026-11-19)

### 49.1 The Windows installer, run on a PC

Bernard installed Inno Setup himself and said: on this PC, you run it. The
state of the user was saved first: the PATH of the user, the folder, the
Start menu, the desktop, the list of Apps.

The installer was run without its windows (`/VERYSILENT`), so the pages a
person sees were not looked at.

| Step | Observed |
|---|---|
| The script compiled by Inno Setup | No error, first try. The file is 115 MB, made in 6 minutes 33 seconds |
| First installation, default choices | 3 minutes 29 seconds. Folder in `AppData\Local\Bogolang`, 616 MB |
| Start menu | "Bogolang Shell" starts `bogo.exe shell`; "Bogolang Terminal" opens a terminal where `bogo` answers. Both start in Documents and carry the icon |
| PATH of the user | One entry added, the others untouched |
| List of Apps | "Bogolang 0.1.0" |
| Desktop icon | None, as the tick box is off |
| The proof of 44.4 on this installation, compile included | Passed, in 1 minute 37 seconds |
| A program run with the installed command | Ran |
| Second installation over the first, desktop icon ticked | A file planted in the old folder was gone. The PATH got no second entry. The desktop icon was there. One entry in Apps |
| Removal | 17 seconds. PATH, folder, Start menu, desktop and Apps list exactly as saved before |

The compile in the proof ran on files that the installer had just copied.
So section 46 holds on a fresh copy made by a real installation, not only
on a copy made by hand.

**One fault found and corrected.** The installer carried a small
`zig-cache` folder and some `__pycache__` folders, made when the proof ran
on the layout. The script now leaves them out.

**Not proven.** The pages of the installer as a person sees them, and the
tick box clicked by hand. A click on the menu entries (their targets were
read and their commands run, but nobody clicked them). The second PC, with
no Python and no trace of Bogolang.

### 49.2 `bogo engine install`

Built as in 40.6, in `project.py` (`install_engine`), with one reader
added to `web.py` for a public file.

- The list of published engines is read from the latest release of
  python-build-standalone. The file for this system and this version is
  chosen by its exact name form.
- The file is saved under a name of our own, and its SHA-256 sum is
  compared with the published one **before anything is unpacked**. With no
  published sum, nothing is downloaded.
- `--from FILE` contacts nothing. It prints the sum of the file, for the
  engineer to compare with the place the file came from.
- Before the engine is accepted it is started once and asked for its
  version. A file that holds another version than the one asked is
  refused.
- On any failure the folder of engines is left as it was.

**Details filled in while building. Approved by Bernard on 2026-11-19.**

- **The message says "programs on it run uncompiled".** Section 40.6 said
  they would compile after a first slow build. That is not what Bogolang
  does: it compiles for the engine it runs on only (section 20). The
  message says what is true today.
- A folder for that version that exists but holds no engine is not
  removed. The command stops and tells the engineer to remove it.
- Only 64-bit x86, on Windows and on a Linux built on the GNU C library.
  On another system the command says so.

**Checks.**

| Check | Result |
|---|---|
| Independent tests, written from the contract by an Opus agent before it read the code | 64 tests. The 61 written first passed at once |
| Faults found by the 3 tests it added after reading the code | Three, all corrected: a leftover folder made the engine land one level too deep; the file name from the network was used as it was; digits of other scripts were accepted as a version |
| A gap in the contract that the agent named | A damaged list from the server gave an internal error; it now gives a plain message |
| The same tests on Linux, in the full run | One more fault, seen on Linux only: an archive with an entry under an absolute path was accepted. Nothing was written outside, because Python drops the leading slash, but such a file must be refused. Now every entry must sit inside the folder `python`, checked before a single file is written, the same way on both systems |
| A real run, on Bernard's word: `bogo engine install 3.15` into a test folder | 16 seconds: list read, 23 MB downloaded, sum checked, engine 3.15.2 placed and listed |
| The same again | Refused: already installed |
| A 3.14 file given as 3.13 | Refused; nothing placed |

**Not proven.** A project that uses the new engine, in the installed
layout: it needs the packages of the built-in commands for that engine,
from the internet. The command on Linux, beyond its tests.

### 49.3 The suite

The full runs of this piece: Windows 2271 passed, 55 files, all clean;
Linux 2270 passed and the one failure described above. After the
correction, the files it touches were run again on both systems
(`test_engine_install_independent.py`, `test_project.py`, `test_cli.py`):
all pass, and the type check is clean on 53 source files. The count is now
2271 tests in 55 files. No full run was made after that last correction.

## 50. The built-in types refuse the wrong kind when the program runs (2026-11-19)

**Bernard left both decisions of this section to my judgment on
2026-11-19: "take the decision that makes more sense for a network and
telecommunications engineer". They are marked below.**

### 50.1 How it was found

Section 40.5 allowed the installer build to compile Bogolang's own types
(`units.py`, `net.py`) if, and only if, the whole suite then gave the same
results. The suite differed in one test. Bernard said: fix all the issues
first. So compiled and uncompiled types were compared over every operator
with every kind of operand, right or wrong: about 4050 cases. 1376
differed. Among them was a fault of the code as it stood, with nothing
compiled.

### 50.2 The fault

The checker refuses a line such as `1Mbps + 1MB` before the program runs.
But the shell checks no types (40.3), and an Untyped object can hand over
any value (15.3). There the types themselves were the last guard, and
they did not guard:

| Typed in `bogo shell` | Answer before |
|---|---|
| `1Mbps + 1MB` | `2Mbps` |
| `10dBm + 10dBm` | `20dBm`. The true sum is 13 dBm, and the design refuses this line (4.3) |
| `3dB - 10dBm` | a gain of -7 dB |
| `1s < 1bps` | `False` |

Other wrong operands stopped with an error about the inside of a type,
such as "'Net' object has no attribute '_a'".

### 50.3 The rule

**An operator of a built-in type refuses an operand of the wrong kind when
the program runs, in the words of the checker:**

```
cannot use + between Rate and Size
cannot use + between Power and Power. Use combine(a, b) to add two power levels.
cannot use < between IP and Net
```

- It is a `TypeError`. In a program it stops the run on its line, like
  any error. In the shell it is shown and the shell goes on.
- What was right stays right: the same kind with the same kind, a kind
  times or divided by a number, `Rate * Duration`, `Size / Duration`,
  `Size / Rate`, `Power + Gain`, `Power - Power`, `IP + 1`, and the rest
  of the unit rules of 4.3.
- A number is any real number: a whole number, a decimal number, a
  fraction. A text is not a number: `1Mbps * "2"` is refused.
- **`==` and `!=` never refuse.** Two values of different kinds are not
  equal, and that is an answer.
- **`in` never refuses.** `"10.0.0.1" in Net(...)` and `[1] in
  VlanSet(...)` answer False. The second one used to stop with an error:
  corrected.
- **A class that an engineer derives from a kind is still that kind**, on
  either side: with `class Uplink(Rate)`, `Uplink + Rate` works and
  `Uplink + Size` is refused.

A checked program is not changed by any of this: it never reached these
lines.

### 50.4 Limits, kept on purpose

- **Our words are used where the type has the operator.** `Net + 5` never
  meant anything: `Net` has no `+`. Python refuses it in its own words
  ("unsupported operand type(s) for +: 'Net' and 'int'"), and that is
  left. Giving every type every operator, only to refuse it, was judged
  not worth the code.
- **A mirrored message.** `Net(...) < Rate(...)` says "cannot use >
  between Rate and Net". `Net` has no `<`, so Python asks `Rate` the
  reverse question, and `Rate` answers. It is an error and it names both
  kinds; the sign and the order are turned.
- **Equality looks at the exact kind**, as before: `Uplink(1, "Mbps") ==
  Rate(1, "Mbps")` is False, though their sum works. Equality also decides
  how values serve as keys of a dictionary, so it was not changed in
  passing.
- `IP + True` is taken as `IP + 1`, as Python takes `True` for 1.

### 50.5 Decision: the types stay uncompiled

**Decided on Bernard's word of 2026-11-19.** The limit of 20.5 stands, and
the line of 40.5 about compiled types is closed as not done.

What the experiment measured, in a copy outside the project:

| | |
|---|---|
| Do the two modules compile? | Yes, after one method of `Intf` was rewritten in the copy; the compiler stopped on it as written |
| Units, 300 000 additions | 0.20 s compiled, 0.65 s uncompiled: about 3 times faster |
| Addresses, 200 000 tests of "is this address in this network" | 1.07 s against 1.14 s: no real gain. The work is done inside Python's own address library |
| The suite with compiled types | 1 test of 2271 differs |
| Every operator with every kind of operand | 1376 of about 4050 cases differ |

Why not, for an engineer:

- A script of an engineer waits for devices. It does not spend its time
  adding units. The gain would not be felt.
- Compiled code tests the kind of an operand before our code runs, and
  answers in the words of the compiler ("bogolang.net.IP object expected;
  got bogolang.net.Net"). The words of 50.3 would never be seen.
- In 201 of the cases the compiled code ran into a stack overflow. That
  comes from the compiler's own handling of an operand it does not
  accept. It cannot be corrected without changing the compiler, which the
  rules of this project forbid.
- The one way to make both behave alike is to take the exact types off
  the operators. Then the checker could no longer refuse `1Mbps + 1MB`
  before the run. That is the main promise of the language.

Programs of the engineer are still compiled, as before. Only Bogolang's
own two type modules are not.

### 50.6 Checks

- Tests of my own: 23 refusals with their exact words, and the right
  combinations beside them (`test_units.py`, `test_net.py`).
- **Independent tests**, written from the contract by an Opus agent before
  it read the code (`test_wrong_kind_independent.py`): every kind against
  every kind and against text, numbers, nothing and lists, for every
  operator, and the shell. 7107 passed, 12 skipped for cases the contract
  leaves open.
- What they found: the fault of `[1] in VlanSet(...)`, corrected. And a
  contract of mine that asked for our exact words everywhere: 1392 cases
  failed on wording alone, in none of them was a value returned. The
  contract was corrected to 50.4, first point.
- A question they raised led to the rule on derived classes: my first
  version refused `Uplink + Rate`, which had worked before.

The 9380 tests pass on the Linux VM and on Windows (Python 3.14), each in
a full run on the final code, one test file per process, 56 files. Of
them, 7107 are the cases of the independent test of this section, which
tries every pair of kinds; 12 more of its cases are skipped, for what the
contract leaves open. The type check is clean on 53 source files.

## 51. Notes from building step 11, third part: `bogo pack` (2026-11-19)

### 51.1 Proof test 3: passed

The question of 40.9: does PyInstaller pack a program with compiled
modules and the built-in commands, and does the file run where no Python
is?

| System | How | Result |
|---|---|---|
| Windows | Packed by an installed layout. Run from another folder with that layout renamed away and hostile Python settings | Same output as `bogo run`, exit 0 |
| Linux | Packed by an installed layout on the Ubuntu test VM. Run in the clean Debian container, where no Bogolang is | Same output, and every package of the built-in commands loads |

PyInstaller 6.22.3 was used, from five files that Bernard allowed
(2026-11-19), each checked against its published sum.

Not proven: a computer with no Python at all. The container carries the
Python of its Debian, which the packed file does not use; the second PC is
still to come.

### 51.2 What is built

- **`bogo pack FILE [--name NAME] [--icon FILE]`** (`cli.py`, `pack.py`),
  as in 40.7. The program is checked, compiled, and packed into one file in
  the folder `dist` of the project, or beside a single program.
- **What runs inside** (`packed.py`): the options that go first, then the
  program, started the same way `bogo run` starts it.
- **The options of a packed file**: `--dry`, `--replay FOLDER`,
  `--save-replay FOLDER`, `--record`, `--record-file FILE`, `--yes`,
  `--login [PROFILE]`, `--logout [PROFILE]`. The first word that is none of
  them ends the options; the rest belongs to the program.

### 51.3 Details filled in while building

**Approved by Bernard on 2026-11-19.**

- **The packed file holds the text of the program**, the `.bogo` files and
  the `.py` files beside them. An error then shows the line of the
  program, as in a normal run. Someone who has the file can read that
  text out of it. A program must never hold a password in its text; that
  rule is not new.
- **Which files travel.** In a project: every `.bogo` and `.py` file,
  except in the folders `dist`, `build`, `tests` and those whose name
  starts with a dot. For a single program: it and the `.bogo` and `.py`
  files beside it. **Data files do not travel**: a CSV or an inventory
  that the program reads is given beside the packed file, as it is given
  beside the program today.
- **Two more options of a packed file**, not in 40.7: `--about` says which
  Bogolang and which engine made the file, and whether each package of the
  built-in commands is inside and loads; `--help-options` lists the
  options.
- **`--login` takes what `bogo login` takes**: `app --login --snmp lab`,
  `app --login --mail`, `app --login --api NAME`.
- **An error inside a packed program names the options of the file**:
  "Store a login first with: audit --login default", where a normal run
  says `bogo login default`.
- **`bogo pack` compiles and waits**, as `bogo build` does. A first version
  packed a program uncompiled when a background build of an earlier
  `bogo run` was still going.
- **The name of the file** may hold letters, digits, spaces, dots, `-` and
  `_`. A name with a path in it is refused.
- **`--icon` is used on Windows.** On Linux a program file carries no icon.
- **Left out of the file**: the checker, the compiler, Zig, the formatter
  and PyInstaller itself.

### 51.4 Measured

| | Windows | Linux |
|---|---|---|
| Size of the packed file, small program | 56 to 62 MB | 70 MB |
| Time to pack | about 2.5 minutes | about 1 minute |
| Time to start | 5 to 6 seconds | not measured |

The start is slow because a one-file program unpacks itself into a
temporary folder at each start. This is how the tool works. The size is
mostly the engine and the packages of the built-in commands.

### 51.5 Faults found while building, and corrected

- An error inside a packed program showed one line from inside Bogolang.
  Inside a packed file the files of Bogolang have no full path, and the
  filter that hides them looked for the full path.
- A project was packed uncompiled when a background build was still
  running (51.3).
- A Bogolang run from its source folder could not be packed: the builder
  did not find Bogolang. Its folder is now named to the builder.
- Messages named `bogo login` and `bogo sync` inside a packed program
  (51.3).

**A trial that was wrong, and what it showed.** The first Linux file was
packed with the development Python of the test VM, which belongs to its
Ubuntu, and run on Debian. It failed there with "netmiko is not
installed". The true cause was the C library of the system: the file
asked for a newer one than Debian has. Packed by the installed layout,
with Bogolang's own engine, the same program runs. The limit that stays:
**a file packed by a Bogolang that was not installed by its installer may
not run on an older Linux.** And the first message was misleading; the
option `--about` came from that.

### 51.6 Tests

`tests/test_pack.py`, 19 tests, mine: which files travel, which imports
are named to the builder, the options of a packed file, the login words,
the refusals of `bogo pack`, the messages inside a packed file, and **one
real pack**: a program with a helper file is packed, copied elsewhere, and
run with settings that would break a program still leaning on a Python of
the computer. It checks the output, the error display, and `--about`. It
is skipped where PyInstaller is not installed.

No independent tests were written for this part.

### 51.7 Not proven

- A packed program that opens a real session. Inside a packed file the
  device package loads, and without a stored login the program stops with
  the right message. A session to a device was not opened.
- `--login` at a keyboard, inside a packed file. Its path into the login
  command is tested; typing a password there was not tried.
- A project with packages of its own added with `bogo add`.
- A packed file with listeners (`on syslog`), with `watch`, with a report
  or a chart.
- Antivirus products. On the Windows PC, Windows Defender let the files
  run.
- The second PC.

### 51.8 The licence of PyInstaller, read

PyInstaller is under the GPL, version 2 or later, with a written
exception: its authors give "unlimited permission to link or embed
compiled bootloader and related files into combinations with other
programs, and to distribute those combinations without any restriction".
So a program packed by an engineer is free of the GPL, whatever licence
the engineer gives it.

The GPL still applies to PyInstaller itself when it is passed on. That is
the open point of 51.9. This is my reading of its licence file, not legal
advice.

### 51.9 How the installer brings PyInstaller

**Decided by Bernard on 2026-11-19: carried in the installer.** It is in
`tools/versions.txt` with the three packages it needs. Its licence text
is in `LICENSES`, and `LICENSES/INDEX.txt` names where its source is.

Section 40.7 says PyInstaller is carried in the installer. Two ways:

| | Carried in the installer | Fetched at the first `bogo pack` |
|---|---|---|
| Works with no internet | Yes | No, unless the files are brought by hand |
| Size added to the installer | about 3 MB | none |
| The GPL | Bogolang passes on a GPL tool, unchanged, with its licence text. The GPL then asks that its source can be had; the installer would name where | Bogolang passes on nothing; the engineer fetches it from its makers |

The code of `bogo pack` is the same for both.

The 9399 tests pass on the Linux VM and on Windows (Python 3.14), each in
a full run on the final code, one test file per process, 57 files, the
real pack of `test_pack.py` among them. The type check is clean on 55
source files.

## 52. The installers built again with PyInstaller, and proven again (2026-11-19)

Bernard's order: build both again after the commit of the third part, and
run the proof on them again.

### 52.1 What was done

| Step | Linux | Windows |
|---|---|---|
| Built by `tools/build_installer.py`, the proof of 44.4 run on the layout first | `bogolang-0.1.0-linux-x64.run`, 125 MB; installed folder 796 MB | `bogolang-0.1.0-windows-x64.exe`, 110 MB |
| PyInstaller inside | Yes | Yes |
| Installed fresh | In the clean container, as a plain user | On the PC, without the windows of the installer; 3 minutes 28 seconds |
| The proof of 44.4 on that installation | Passed | Passed |
| The leftover cache folders of 49.1 | Not applicable | Gone |
| `bogo pack` from that real installation | Failed in the container: see 52.2. Done on the test VM, where the same installer file was installed: 70 MB | 56 MB, compiled, in 2 minutes 24 seconds |
| The packed file, run with Bogolang removed from the machine | In the container: `--about` shows every package of the built-in commands inside; the program runs on its saved output | On the PC, with hostile Python settings: the same; an error shows the line of the program only |
| Removal | `bogo uninstall` on the VM and in the container | 17 seconds; PATH, folder, Start menu, desktop and Apps list exactly as saved before |

On Windows this is the first time the whole chain ran from the script
alone: layout, proof, and the installer file by Inno Setup.

### 52.2 A limit found: on Linux, `bogo pack` needs one tool of the system

In the clean container `bogo pack` failed. PyInstaller reads each library
with the system tool `objdump`, to learn which other libraries it needs.
A small Linux system does not have it; it comes with the package
`binutils`. The test VM had it, so the trials of section 51 passed.

This is the one thing an installed Bogolang takes from a Linux system
beyond the list of 44.4. It concerns `bogo pack` only, and Linux only. A
packed file itself needs nothing of the kind.

**What is built**: `bogo pack` says so at once, before it checks or
compiles anything, with the line to type on Ubuntu and Debian and on the
Red Hat family. One test.

**Decided by Bernard on 2026-11-19: it stays a stated requirement.** The
tool is not carried. `binutils` is under the GPL and is a larger thing to
carry than PyInstaller, and a small Linux server is not where an engineer
packs programs. Zig, which Bogolang carries, has no such tool.

### 52.3 A mistake of mine in this round

A trial tried to open a real connection. To see the message "no login is
stored" I ran the packed sample program on the Windows PC without
`--replay`, twice. On the Linux guests no login exists and that message
comes. On the PC a login is stored, so the program went on and tried a
TCP connection to the sample address of the program, 10.20.30.101, port
22. Both attempts ended in a timeout. No session was opened and no login
was sent, since a login is sent only after the connection opens.

It broke the rule that a trial never connects. Reported to Bernard at
once. From now on every trial run that opens a session carries
`--replay`; that a device package loads inside a packed file is shown by
`--about`, which connects to nothing.

### 52.4 Seen, not changed

When a device cannot be reached, the error is the one of the SSH package,
with several of its own lines above it ("TCP connection to device
failed"). I expect the same in a normal run, from reading the code: the
lines of Bogolang itself are hidden in an error, those of a package are
not. It was not tried, since that would mean a real connection.

### 52.5 Not proven

As in 51.7, and: the pages of the Windows installer as a person sees
them; `bogo pack` on a Linux of the Red Hat family; the second PC.

The 9400 tests pass on the Linux VM and on Windows (Python 3.14), each in
a full run on the final code, one test file per process, 57 files. The
type check is clean on 55 source files.

## 53. Four deep changes: no compilation, classes, Python 3.15, own resources (2026-11-20)

**Status: approved by Bernard on 2026-11-20, in full.** He approved the
nine points of 53.10: points 1 to 6 as written, `objdump` carried with
its libraries (7), our own `ping` and `trace` with the installer asking
for the administrator password on Linux when needed (8), and the order
of work (9).

### 53.1 What Bernard asked for

On 2026-11-20 Bernard asked for four changes to how Bogolang works:

1. No compilation phase. A `.bogo` file is run directly by the engine, as
   Python runs a `.py` file.
2. Bogolang is class based, as Java is. Everything is defined in a class.
3. Bogolang stands on Python 3.15 with all its new features. What Bogolang
   adds is for network and telecom work.
4. Types are enforced while coding, with no compilation.

He added: Bogolang is 100 % independent and carries all it needs to run,
on Windows and on Linux.

His decisions of the same day:

| # | Decision |
|---|---|
| 1 | Native compilation is removed completely |
| 2 | The type check before each run stays |
| 3 | A program starts in `main`, a static method of the class named after the file |
| 4 | `bogo shell` still accepts loose lines |
| 5 | `bogo pack` stays |
| 6 | Python 3.15 is the base. PyYAML is carried as plain Python until its 3.15 build exists, if a trial passes |

Two questions of his are answered in 53.7 and 53.8 and wait for his word.

### 53.2 The rules of section 1 that change

| Rule of section 1 | Before | Now |
|---|---|---|
| 3 | Python's syntax stays valid. Bogolang adds to it, it removes nothing. | Python's syntax stays valid inside a class. At the top of a `.bogo` file only imports and classes are accepted. |
| 5 | Bogolang code is compiled to native code. It also runs uncompiled. | Bogolang code is never compiled to native code. It runs on the engine, as Python does. |

The other rules stand. Python packages and the plain `.py` files beside a
program are not touched by the class rule: it is for `.bogo` files only.

Nothing is published yet, so no edition is kept for the old form. The
edition `2027` itself changes.

### 53.3 No compilation

A `.bogo` file now goes through four stages. Stage 4 of section 2 is gone.

| Stage | What happens |
|---|---|
| 1. Read | The network literals and the new statements are rewritten into ordinary typed Python |
| 2. Parse | Python's own parser |
| 3. Check | Types, then the Bogolang rules |
| 4. Run | On the private Python engine |

Stage 1 stays. It is not a compilation the engineer sees: no command, no
wait, no file to keep. Python does the same kind of work when it turns a
`.py` file into its own internal form.

**What is removed:**

- `bogo build`, `bogo run --compiled`, the background build, and the line
  "running uncompiled" that `bogo run` prints.
- `bogolang/native.py` and the compiled side of `_exec.py`.
- The compile step inside `bogo pack`. A packed file holds the program
  uncompiled.
- From the installer: Zig (`ziglang`) and the 24 library files of
  `winlibs` (section 46).
- The tests of all of these.

**What it costs.** The speed that step 6 gained (measured in 20.4) is
lost. The work of sections 20, 44.2, 44.3 and 46 is no longer used.

**What it gains.** One way to run. A much smaller installer. Nothing of
the compiler has to follow each new Python engine.

**Added:** `bogo FILE.bogo` is accepted as the short form of
`bogo run FILE.bogo`, as `python file.py`.

### 53.4 Classes

**The rule.** The top of a `.bogo` file holds only:

- the text that describes the file (a docstring) and comments,
- imports (with `lazy import` of Python 3.15),
- classes.

Anything else at the top is refused by the check, with the line shown and
this message: "Code must be inside a class. Put this line in a method."

**The body of a class** holds only: its describing text, fields, methods,
classes inside it, and the two Bogolang declarations `rule` and `on`. A
loose statement in a class body (a loop, a `print`) is refused. Python
allows it. Bogolang does not, as Java does not.

Everything Python offers for classes stays: inheritance, decorators,
`@dataclass`, `Enum`, `Protocol`, properties, class methods.

**Where a program starts.**

```
class LinkCheck:
    """Says which routers answer."""

    routers: list[IP] = [10.20.30.1, 10.20.30.2]

    @staticmethod
    def main(args: list[str]) -> None:
        for r in LinkCheck.routers:
            print(r, ping(r))
```

- The file is `link_check.bogo` or `LinkCheck.bogo`. The class that starts
  the program has the name of the file. Underscores and the case of the
  letters are not compared.
- `main` is written exactly as shown: `@staticmethod`, one input
  `args: list[str]`, and `-> None`. `args` holds the words typed after the
  file name.
- A file with no such class is a library. Other files import its classes.
  `bogo run` on it says: "This file has no class LinkCheck with a main
  method."
- Inside a method, a field of the class is reached through the class or
  through `self`, as in Python: `LinkCheck.routers`.

**The built-in commands stay functions with brackets**: `ping(...)`,
`connect(...)`, `audit(...)`. The class rule is for the engineer's code.

**The new statements.**

| Statement | Where it is written |
|---|---|
| `for ... where ... parallel`, `change`, `every`, `wait`, `retry`, `only`, `watch`, `alert when` | In a method. Nothing changes. |
| `rule`, `on syslog/trap/netflow` | In a class body, beside the methods, or in a method. Their meaning does not change. |

**Tests.** A test file is `tests/test_*.bogo`, as before. A test is a
method whose name starts with `test_`, in a class whose name starts with
`Test`. It takes `self` only and returns nothing. `bogo test` makes a new
object of the class for each test. The rest of 40.2 stands.

**The shell.** `bogo shell` accepts loose lines, as before (decision 4).
A class can be defined there too.

**What must be rewritten.** Every Bogolang program that exists: the
examples of the README, the trial programs, and the programs inside most
of the test files. This is the largest part of the work. The examples in
the earlier sections of this document are left as they were written; they
are history, and this section says what replaced them.

### 53.5 Types

Nothing changes in what is checked. What changes is how the engineer
meets it:

- **Before each run** the check runs, and a program with a mistake does
  not start (decision 2). This is a check, not a compilation: it makes
  nothing.
- **While writing**, the editor shows the mistake under the line. This is
  the VS Code work of step 12, built on the same check.
- `bogo check` stays for use by hand.
- Values from Python packages that carry no types are still checked when
  the program runs (4.2, 18.4).

To settle while building: how long the check takes at each start, and
whether a program that did not change since its last good check may skip
it.

### 53.6 Python 3.15 as the base

- The engine inside the installers is Python 3.15. A new project gets
  `engine = "3.15"`.
- Every new feature of Python 3.15 is usable in a `.bogo` file, inside
  the class rule.
- A project may still choose another engine (40.6).

**Checked on 2026-11-20** (read-only, on the package index): of the 61
packages of `tools/versions.txt`, 60 have a build that Python 3.15 can
use on Windows and on Linux. PyYAML 6.0.3, its newest release, has none.
The limit of 17.4 (Netmiko on Windows) is therefore down to this one
package.

**PyYAML** can be installed without its C part, as plain Python. Bogolang
then builds it once and carries it. It only reads YAML more slowly. This
is expected, not tried.

**Not proven. The proof tests, done first:**

1. PyYAML as plain Python on the 3.15 engine, Windows and Linux, and
   Netmiko loads with it.
2. The type check (mypy), `bogo fmt` (Black) and `bogo pack` (PyInstaller)
   each accept a program that uses the new syntax of 3.15. The list of new
   syntax is taken from the "What's new in Python 3.15" page when the test
   is written.
3. The full suite on the 3.15 engine, on both systems.

If a tool cannot read a new feature, the feature is refused with a clear
message until the tool follows, and it is listed in the README.

### 53.7 Own resources: `objdump` on Linux (Bernard asked: can it be carried with no issue?)

It can be carried. It is not without duties.

- **The licence allows it.** `objdump` is part of GNU binutils, under the
  GPL version 3. Bogolang would carry it unchanged and start it as a
  separate program. The licence of Bogolang itself is not affected.
- **Duty 1:** the text of the GPL goes into the installer, with the other
  licences (48.5).
- **Duty 2:** the source code of the exact version carried must be
  offered to whoever receives the installer. The simple way is to publish
  the source archive beside the installer, at each release.
- **Its dependencies come with it.** `objdump` needs the libraries of
  binutils itself (`libbfd`, `libopcodes`) and two compression libraries.
  We build it ourselves, once per release, on an old Linux, with these
  libraries inside the one file. It then needs only the C library of the
  system, as every program does (44.4). The binutils libraries are under
  the same GPL, so the two duties cover them. The compression libraries
  have free licences that ask only for their text.
- **Not proven:** that `objdump` is the only tool PyInstaller misses in a
  clean container. The trial of 52.2 stopped at the first one.

It serves `bogo pack` on Linux only. Running a program never needs it.

### 53.8 Own resources: our own `ping` and `trace` (Bernard asked: can we have our own, improved?)

Yes. Today `ping()` and `trace()` start the commands of the system and
read their text.

**How.**

| System | Ping | Trace |
|---|---|---|
| Windows | The ICMP interface of Windows itself (`iphlpapi`), the one `ping.exe` uses. No administrator right. | The same interface, with a rising hop limit |
| Linux | The ICMP socket for ordinary users | UDP probes with a rising hop limit; the answers are read from the error queue of the socket. No root. |

**One limit, on Linux.** The ICMP socket for ordinary users is switched
on by a setting of the system (`net.ipv4.ping_group_range`). Most current
systems allow it; some do not. `trace()` needs no such setting.

**The installer gets the approval (asked by Bernard on 2026-11-20).**
`install.sh` reads the setting. If it already allows the socket, nothing
is asked. If not, the installer explains in two lines and asks for the
administrator password once (`sudo`). With it, it writes one small file
in `/etc/sysctl.d` that opens the socket, and applies it at once. The
setting then holds after every restart. `bogo uninstall` removes the
file, with the password again.

- This is the system's own way to allow ping for ordinary users. It
  gives Bogolang no other right. It opens ping to the other programs of
  that machine too, as it already is on most systems.
- It is the one file Bogolang writes outside its own folder on Linux: a
  stated exception to 44.4.
- The other way was to give the engine the right to open raw sockets.
  It is refused: that right would go to every program Bogolang runs.

**Where the approval cannot be had** (the engineer has no administrator
right, or a container forbids the setting), `ping()` uses the `ping`
command of the system as today and says so once. If that command is
missing too, the message gives the one line to hand to an administrator.

**What gets better.**

- No text is read any more. The system's `ping` answers in the language
  of the PC, and its text differs from one system to the next.
- Many hosts are pinged at once from one process.
- A result carries loss, lowest, average and highest time, and jitter.
- New inputs, all optional: packet size, "do not fragment" (to find the
  largest packet a path carries), hop limit, source address, a gap between
  packets under one second.
- `trace()` sends several probes per hop and gives the loss and the times
  of each hop. It keeps one path where routers share the load over
  several.
- IPv6 the same way.

The calls that exist keep working: `ping(host, count, timeout)` and
`trace(host, max_hops)`. The saved answers of `--replay` (section 42)
take a new form.

**Reuse first** (rule 7). A package that does part of this exists
(`icmplib`). The proof test tries it first. We write only what it lacks.

**Not proven:** each line of the table above, on a real Windows and a
real Linux; whether Windows lets a program mark its packets (DSCP).
Tests contact 127.0.0.1 only, as always.

### 53.9 Order of work

Each part is shown to Bernard before the next.

1. The proof tests of 53.6, 53.7 and 53.8.
2. Remove native compilation (53.3).
3. The class rule: the check, the start in `main`, `bogo test`; then the
   rewriting of every program. Independent tests from this section, as
   before.
4. Python 3.15 as the base. Both installers built and proven again.
5. Our own `ping` and `trace`.

Step 12 follows, on Bernard's word.

### 53.10 What Bernard is asked to approve

1. The top-of-file rule and the class-body rule of 53.4.
2. The start of a program: the class named after the file, underscores
   and case not compared, and `main` written as shown.
3. Tests as methods of `Test...` classes.
4. `rule` and `on` in a class body or in a method.
5. `bogo FILE.bogo` as the short form of `bogo run`.
6. The packed file holds the program uncompiled.
7. `objdump`: carry it with the two duties of 53.7, or keep it a stated
   requirement of `bogo pack` on Linux.
8. Our own `ping` and `trace` as in 53.8. On Linux the installer asks
   for the administrator password once, when the system needs it, and
   writes the one setting file. The system's `ping` stays as the
   fall-back where that approval cannot be had.
9. The order of work of 53.9.

## 54. The proof tests of section 53 (2026-11-20)

First part of the order of work of 53.9. No code of Bogolang was changed.
The trials ran in a scratch folder of the PC, on the Linux test VM and in
the clean container. Nothing but 127.0.0.1 was pinged.

### 54.1 Python 3.15 (53.6): passed on both systems

| Check | Windows PC | Linux test VM |
|---|---|---|
| Engine | Python 3.15.2 | Python 3.15.2 of python-build-standalone, release of 2026-11-10, sum checked |
| PyYAML 6.0.3 built as plain Python | Built: one file, no compiled part | The same file, as it is |
| The other carried packages, ready-made builds only | Installed, no conflict | Installed, no conflict |
| Netmiko and the other large packages load | Yes | Yes |
| A program in the class form with the new syntax runs | Yes | Yes |
| The type check (mypy 2.4.1, strict) accepts it | Yes | Yes |
| `bogo fmt`'s tool (Black 26.10.1) accepts it | Yes | Yes |
| `bogo pack`'s tool (PyInstaller 6.22.3) packs it, and the packed file runs | Yes | Yes |

- **The new syntax tried:** `lazy import`, `lazy from ... import`,
  unpacking inside a list, set and dictionary comprehension, and the new
  built-in `frozendict`. This list is from memory and from what the 3.15
  engine accepted. It was not compared with the "What's new" page.
- **How PyYAML is built as plain Python:** from its source, with the
  setting `PYYAML_FORCE_LIBYAML=0`. Without it the build asks for a C
  compiler and fails. The result is one file, `py3-none-any`, good for
  Windows and Linux. `build_installer.py` will carry that file.
- **Not done:** the suite of Bogolang on 3.15. It comes with part 4,
  after the class rule changes every test program.

### 54.2 `objdump` (53.7): passed, with two corrections to 53.7

Built on the test VM from the source of GNU binutils 2.45 (SHA-256
`c50c0e7f...bfbef5d2`). The file is 2.9 MB. It loads nothing but the C
library of the system. On a library of the engine it gives exactly the
answer of the system's `objdump`.

In the clean container (Debian 13, no binutils), as an ordinary user:

| Trial | Result |
|---|---|
| PyInstaller with no `objdump` | Refused, as in 52.2 |
| PyInstaller with our `objdump` | Failed further on: it also starts `objcopy` |
| PyInstaller with our `objdump` and `objcopy` | Packed. The packed file runs. |

**Correction 1: two tools are carried, not one.** `objcopy` is the second.
It comes from the same build of binutils, 1.5 MB, under the same licence.
The two duties of 53.7 cover both with no more work.

**Correction 2: no compression library of another project is needed.**
53.7 spoke of two. binutils carries its own zlib, which goes inside the
files, and the other (zstd) is left out of the build.

**Still to settle when the installer is built (part 4):** the two files
were built on the VM, which has a newer C library (2.43) than the
container (2.41). They ran there, but that is not a promise for older
systems. The installer build must make them on an old Linux, or fully in
one piece with the C library inside. To build them, `gcc` and `make` were
installed on the test VM.

### 54.3 `ping` and `trace` (53.8): passed as far as 127.0.0.1 can show

**Windows**, as a user with no administrator right:

- The ICMP interface of Windows answers, with a packet size and "do not
  fragment" set. It gives the time in whole milliseconds only.
- The package `icmplib` 3.0.4 also works with no administrator right, and
  gives times finer than a millisecond and the jitter.

**Linux**, as an ordinary user on the test VM:

- `icmplib` on the ICMP socket for ordinary users: 3 of 3 answers, also
  with 1400 bytes.
- A UDP probe with a hop limit, the answer read from the error queue of
  the socket: the answer "port closed" of the target came back with its
  sender and the time. This is the end of a trace. Written by us, about
  30 lines: `icmplib`'s own trace needs root on Linux.

**The approval on Linux, tried in the clean container.** There the socket
is closed, and an ordinary user is refused. As root:

| Value written to the setting | Result |
|---|---|
| `0 2147483647`, the value most guides give | Refused by the system ("Invalid argument") |
| `0 65535` | Accepted. The ordinary user can then ping. |

So the installer tries the wide value first and the narrower one next.
The setting was put back after the trial.

**Chosen from this:** `icmplib` for `ping()` on both systems, since it
exists and works (rule 7); our own short code for `trace()` on Linux; the
Windows interface for `trace()` on Windows. `icmplib` is under the LGPL
version 3: it is carried unchanged, with its licence text.

**Not proven, and it cannot be on 127.0.0.1:** an answer from a router on
the way (a real trace with several hops), on both systems; the Windows
firewall with answers from another machine; IPv6. Each needs a real path,
so Bernard's word and a target he names.

### 54.4 Decided by Bernard on these results (2026-11-20)

1. `objcopy` is carried together with `objdump`.
2. `icmplib` is carried for `ping()`.

3. Part 2, the removal of native compilation, may start (section 55).

### 54.5 Left in the lab

- On the test VM: the folder `~/p53` (1.1 GB: the 3.15 engine with the
  packages, the binutils build), and `gcc` and `make` installed.
- In the clean container: nothing. The proof files were removed.
- The scripts of these trials are with the other lab helpers, outside
  this project.

## 55. Notes from the removal of native compilation (2026-11-20)

Second part of the order of work of 53.9, on Bernard's word.

### 55.1 What was done

- `bogolang/native.py` and `tests/test_native.py` are deleted.
- `bogo build` and `bogo run --compiled` no longer exist. The tool
  refuses them as it refuses any unknown word.
- `bogo run` no longer prints a first line about its mode. There is one
  mode.
- `bogo FILE.bogo` is the short form of `bogo run FILE.bogo`. The first
  word is taken as a file when it ends in `.bogo`.
- `bogo pack` no longer compiles. A packed file holds the program as
  checked text, in two folders where it had three.
- The run stage (`_exec.py`) lost the loading of compiled code and the
  turning back of its line numbers.
- The extra `compile` of the package (`ziglang`, `setuptools`) is gone
  from `pyproject.toml`.
- `README.md` says the same.

### 55.2 Checks

| Check | Result |
|---|---|
| Type check, strict | Clean, 54 source files |
| Full suite, Windows (Python 3.14), one test file per process | 9395 passed, 56 files |
| Full suite, Linux VM, the same way | 9395 passed, 56 files |
| By hand on the PC: `bogo t.bogo` and `bogo run t.bogo` | The same output |
| By hand: `bogo build`, `bogo run --compiled` | Refused |

9395 is the 9400 of 2026-11-19, less the 6 tests of the deleted file,
plus 1 new test for the short form and the two refused commands. The 12
skipped cases of one file are the same as before.

### 55.3 Not done here, and why

- **The tools of the installer still use Zig** (`tools/build_installer.py`,
  `tools/check_install.py`, `tools/installer.iss`, and the line `ziglang`
  in `tools/versions.txt`). Found while reading them: on Windows, Zig also
  builds the command `bogo.exe` itself from `launcher.c`, and the small
  false programs of the proof. So Zig stays a tool of the build machine,
  and leaves what the engineer receives. This is changed in part 4, where
  both installers are built and proven again; a change to these scripts
  that is not run proves nothing. Until then `check_install.py` would
  fail on a new installation, since it tries `run --compiled`.
- **A packed program was not made again.** The tests of `bogo pack` pass,
  but they do not run PyInstaller. A real pack comes with part 4.
- **No measure of speed** was taken after the removal.

### 55.4 Seen for part 3

A `.bogo` file may start with the line `edition 2027`. Section 53.4 lists
what the top of a file may hold and does not name this line. It stays
allowed, as the first line.

## 56. Notes from building the class rule (2026-11-20)

Third part of the order of work of 53.9. This section is also the
contract for the tests: it says exactly what 53.4 became.

### 56.1 The top of a file

The top of a `.bogo` file holds only:

- the line `edition 2027`, first, as before (55.4);
- a describing text (docstring), as the first statement;
- imports: `import x`, `from x import y`, `from __future__ import ...`;
- classes.

Every other statement at the top is an error, one message per statement,
at the line and column where the statement starts:

```
error: code must be inside a class
    Only imports and classes stand at the top of a file. Put this line in a method of a class.
```

This covers a function, an assignment, a call, `if`, `for`, `try`,
`with`, a `type` alias, and a second text that is not the first
statement. A comment is not a statement and stands anywhere. An `on`
block at the top gets the message of 56.4 in place of this one.

### 56.2 The body of a class

The body of a class holds only: a describing text as its first
statement, `...`, `pass`, fields
(with or without a written type), methods (also `async`), classes, `type`
aliases, `rule` blocks and `on` blocks. Every other statement in a class
body is an error at its line:

```
error: this line cannot stand in the body of a class
    A class holds fields, methods, classes, rule and on. Put this line in a method.
```

The rule holds for every class, also a class inside a class or inside a
method. Inside a method nothing changes: all of Python and all the
Bogolang statements are valid there, but `on` (56.4).

### 56.3 Where a program starts

- The start class is a class at the top of the file whose name matches
  the name of the file. Only letters and digits are compared, in small
  letters: `link_check.bogo`, `LinkCheck.bogo` and `link-check.bogo` all
  match `class LinkCheck`, and also `class Link_Check`.
- `main` must be written exactly so: the decorator `@staticmethod` and no
  other; not `async`; one input named `args` with the type `list[str]`;
  no default; the result type `None`.
- This is asked only of the file that is run (`bogo run`, `bogo FILE`,
  `bogo pack`). `bogo check` and `bogo test` do not ask for it: a file
  with no start class is a library.

The messages, all errors:

| Case | Where | Message | Hint |
|---|---|---|---|
| No class of that name | Line 1 | `this file has no class LinkCheck with a main method` | The four lines of a start class |
| The class has no `main` | The `class` line | `class LinkCheck has no main method` | The same |
| `main` written another way | The `def` line | `main is not written the way a program starts` | `@staticmethod` and `def main(args: list[str]) -> None:` |

The name in the first message is made from the file name: the words
between signs that are not letters or digits, each with a capital first
letter (`link_check` gives `LinkCheck`). A class name cannot start with a
digit, so such a name gets an underscore in front: `1st_check.bogo` gives
`_1stCheck`, which matches, since the underscore is not compared.

**When the program runs:** the file is read from top to bottom first, so
the fields of every class get their values, the rules are registered and
the listeners of `on` open. Then `main` is called with the words typed
after the file name. The run stage, used alone on a file with no start
class, prints `This file has no class LinkCheck with a main method.` and
ends with code 2.

A file that is imported is read the same way, and its `main` is not
called.

### 56.4 `rule` and `on`

- `rule` stands in a class body or in a method. Nothing else changed.
- **`on` stands in a class body only. This differs from 53.4**, which
  also named a method. The block of `on` becomes a function that the
  listener finds by its name in the place where it was written. In a
  class body that place can be read later; inside a method Python gives
  no dependable way to do so. Before, `on` was refused inside a function
  for the same reason. The message:

```
error: an on block is written in a class, beside its methods
    Write it in the body of a class, outside every method, loop and block. It listens from the moment the class is read.
```

- A class body is a class body wherever the class is written. `on` is
  accepted in the body of a class inside a class, and of a class written
  inside a method.
- An `on` block at the top of a file, or in a method, loop or block, gets
  this message, and no other.
- Inside the block of an `on` or a `rule` written in a class body, a
  field of the class is reached through the class: `LinkCheck.routers`.
- A listener opens when its class is read, so before `main` is called.
  An `on` line with a mistake that shows only when it runs (an empty list
  of senders, a port already taken) stops the program before `main`.

### 56.5 Tests

- A test is a method whose name starts with `test_`, defined in a class
  whose name starts with `Test`, at the top of a file `tests/test_*.bogo`.
- It takes `self` only. Any other input fails that test with: `a test
  takes self only. Write it as: def test_name(self) -> None:`.
- Each test runs on a new object of its class, so a field changed by one
  test is fresh for the next.
- Tests run in the order they are written in the file.
- A test is shown as `TestClass.test_name`. `bogo test -k WORD` keeps the
  tests whose shown name holds WORD.
- A `test_` method in a class whose name does not start with `Test` is
  not a test and is not run.

### 56.6 Other details

- `bogo new` writes a starter `main.bogo` with `class Main` and its
  `main`.
- `bogo shell` is not touched: loose lines, as before.
- A field written `name: type = value` in a class body gets no test of
  its type when the program runs, where the same line in a method does
  (4.2). So a value from a package with no types cannot enter through a
  field: the check asks for it to enter in a method. Known before for
  classes; it now meets more programs.
- `lazy import` is accepted when the engine is Python 3.15. The
  development engine is still 3.14, where the parser of Python refuses
  it. Part 4 moves the base.

### 56.7 What the independent tests found

One agent wrote 133 tests from sections 53.4 and 56 alone, without
reading the code. Three faults, all corrected:

1. **A file name that starts with a digit.** The message proposed
   `class Main1stCheck` for `1st_check.bogo`, and a file written so was
   still refused, since `main1stcheck` does not match `1stcheck`. The
   advice could not be followed. Now `_1stCheck` (56.3).
2. **An `on` block at the top of a file got two messages** for one
   statement. Now one (56.4).
3. **A second text in a class body** was accepted, where the same line
   at the top of a file is refused. Now refused (56.2).

Two places where this section was unclear are now written out: `on` in a
class inside a method (accepted), and which message an `on` at the top
gets.

Found by the agents that rewrote the tests:

- The message of `bogo test` for a project with no test still said "a
  test is a function". Corrected.
- Several old tests passed for the wrong reason once the rule was in: a
  program in the old form was refused by the class rule before it reached
  what the test was about. Each such program was put in the class form,
  so the test meets its own subject again.

### 56.8 How the tests were rewritten

Six agents rewrote the programs inside 19 test files, each from this
section, with the order not to touch the code and not to weaken a test.
No test was removed. Three were added (the run stage on a file with no
start class; `on` straight in a method; `on` at the top of a file). The
helper `in_main` in `tests/conftest.py` builds a class-form program from
the lines of its `main`.

The four full programs of `README.md` are in the class form; each was
checked with `bogo` before it was written there.

### 56.9 Checks

| Check | Result |
|---|---|
| Type check, strict | Clean, 54 source files |
| Full suite, Windows (Python 3.14), one test file per process | 9531 passed |
| Full suite, Linux VM, the same way | 9531 passed, 59 files |
| By hand on the PC: a class-form program with fields, a rule, an `on` block and `main` | Checked and run |
| By hand: a program in the old form | Refused, one message per line at the top |
| By hand: a library file | `bogo check` passes; `bogo run` asks for its start class |
| By hand: a `Test` class with three tests | Run in order, each on a new object; `-k` works |
| A real packed file, by the test of `bogo pack` that runs the packer (Windows) | Made, and it runs |

9531 is the 9395 of section 55, plus the 133 independent tests and the 3
tests added in the rewrite.

**A limit of the test VM met again.** The 133 independent tests were
first in one file. On the VM that process was killed for lack of memory
(4 GiB): each test runs the type check inside the test process, and the
memory adds up. The file is now three files, of 47, 66 and 20 tests. On
Windows the single file had passed.

### 56.10 Not proven, and left for later

- **The trial programs outside this project** (29 files in the trial
  folder) are still in the old form and no longer run. They are
  Bernard's; they are converted on his word.
- **The sample program of `tools/check_install.py`** is in the old form.
  It changes in part 4 with the rest of the installer tools (55.3).
- **`lazy import`** and the rest of the new syntax of 3.15 inside the
  class rule: tried in 54.1 on plain Python only. Part 4.
- **No trial on a device** and none on real saved outputs was made in
  the class form. The tests use saved outputs made for them.
- **The cost in lines** for a short program is real: the smallest
  program is now five lines where it was two.

### 56.11 Decided by Bernard on this part (2026-11-20)

1. `on` stands in a class body only, not in a method (56.4). This
   replaces the words of 53.4 on that point.
2. The trial programs outside the project are converted to the class
   form, checked with `bogo check` only: no run, no connection.
3. Part 4 may start.

## 57. Notes from part 4: Python 3.15 as the base, and the installers (2026-11-20)

Fourth part of the order of work of 53.9, on Bernard's word.

### 57.1 What was done

- **The engine of both installers is Python 3.15.2** (python-build-standalone,
  release of 2026-11-10, each file checked against its published sum).
- **The new syntax of 3.15 passes through Bogolang** in the class form:
  `lazy import`, `lazy from ... import`, unpacking inside a list, set and
  dictionary comprehension, `frozendict`. Three new tests
  (`tests/test_py315.py`), skipped on an older engine.
- **A program outside a project** is checked with the `.bogo` files it
  imports. A `lazy import` now counts there too.
- **PyYAML is built as plain Python** by the installer build, with the
  setting of 54.1. The build then loads `yaml` and `netmiko` on the
  engine, and stops if either fails.
- **Zig is out of what the engineer receives** (55.3). `ziglang` left
  `tools/versions.txt`. The folders `winlibs` and `zig-cache` are no
  longer made; the installer of Windows still removes them when it finds
  them from an older Bogolang.
- **Zig stays a tool of the build machine on Windows.** It builds
  `bogo.exe` from `tools/launcher.c`, and a small false program for the
  proof. The Python that runs `tools/build_installer.py` must have the
  package `ziglang`; the script says so if it does not. The 24 library
  files of section 46 are kept beside the build, as a cache.
- **`tools/check_install.py`** no longer compiles anything. Its sample
  programs are in the class form, and it also tries the short form
  `bogo FILE.bogo`. On Windows it takes the false program as a file,
  `--fake`, since an installed Bogolang has no compiler to make one.
- **`objdump` and `objcopy` are carried on Linux** (53.7, 54.2), in a
  folder `tools` of the installed Bogolang. `bogo pack` puts that folder
  first on the PATH of the builder. A Bogolang installed another way
  still takes the two tools from the system, and says so when they are
  missing.

### 57.2 How the two tools are built

On the test VM, from the source of GNU binutils 2.45 (the archive of
54.2, sum checked). Each tool is one file that loads nothing from the
system, not even the C library: the C library inside is musl, under the
MIT licence. This answers the open point of 54.2: the files do not depend
on the C library of the machine, old or new.

| File | Size |
|---|---|
| `objdump` | 2.6 MB |
| `objcopy` | 1.4 MB |

`objdump` gives the same answer as the system's `objdump` on a library of
the engine. The installer carries the text of the GPL version 3 and of
the musl licence, and its list of licences names the source archive. The
build puts that archive beside the installer file: the two are published
together (duty 2 of 53.7).

### 57.3 A fault found by Python 3.15, in the listeners

A block of `on` that called `stop_listening()` and then failed could lose
its error text. The call lets the main part of the program go on, and the
program could end while the block was still reporting. The block runs on
a thread of its own, which the end of the program cuts short.

It showed every time on Windows with Python 3.15 and never with 3.14: the
timing differs. The fault is older than today. Now the closing of the
listeners waits for the block that is running to finish its event. A
block that never returns holds the program 30 seconds, then is left
behind.

One more point of 3.15: the type check of Bogolang's own code found that
Python 3.15 took `load_module` out of its loaders, while the notes of the
type checker still ask for it. One line of `_exec.py` now says so. No
behaviour changed.

### 57.4 Checks

| Check | Windows PC | Linux |
|---|---|---|
| Type check, strict, on 3.14 and on 3.15 | Clean, 54 source files | |
| Full suite on Python 3.15, one test file per process | 9533 passed, 60 files | 9533 passed, 60 files (test VM) |
| The installer file | 51 MB (was 110 MB) | 69 MB |
| The installed folder | 264 MB (was 616 MB) | 444 MB |
| The proof of 44.4, during the build | Passed | Passed |
| A real installation | On the PC, silent: 1 minute 39 seconds | In the clean container, as an ordinary user |
| The proof of 44.4 on the real installation | Passed | Not run there (run on the layout) |
| A class-form program with `lazy import`, on saved output (`--replay`) | Ran | Ran |
| `bogo pack` from the real installation | 57 MB, in 2 minutes 10 seconds | 70 MB, on a system with no binutils |
| The packed file | Ran, with hostile Python settings | Ran, with the command `bogo` hidden |
| A second installation over the first | A planted file was gone; one PATH entry; one entry in Apps | Not tried |
| Removal | 10 seconds; PATH, folder, Start menu, desktop and Apps list as saved before | The home folder as before, but the cache in `~/.bogolang`, which removal leaves alone on purpose |

9533 is the 9531 of section 56, plus 3 tests of the new syntax and 1 of
the carried tools, less 2 tests of `bogo engine install` that are skipped
when the running engine is already 3.15.

Both installers were built a second time after the fault of 57.3 was
corrected, each with its proof during the build. The real installations
of the table were made with the first build; the only difference between
the two builds is that correction.

The second build of the Windows installer was stopped once by the PC,
which was short of memory, and was started again on Bernard's word. The
same lack of memory stopped one run of the suite on the PC; that run was
started again and passed.

### 57.5 Not proven

- **The suite on Python 3.14 after this part.** The development folder
  still has its 3.14 environment; the last full run on it is the one of
  section 56.
- **The pages of the Windows installer as a person sees them**, the second
  PC with no Python, a Linux of the Red Hat family: as before.
- **A Linux older than the test systems.** The two carried tools no
  longer depend on the system. The engine itself does, as before.
- **The size of the Linux installation** (444 MB against 264 MB on
  Windows) was not looked into.
- The 3.15 syntax list is the one of 54.1. It was not compared with the
  "What's new in Python 3.15" page.

## 58. Design of part 5: our own `ping` and `trace` (2026-11-20)

**Status: approved by Bernard on 2026-11-20, with the changes of 58.10.**
Section 53.8 gave the outline and 54.3 the proof tests. This section
gives the exact inputs and results.

### 58.1 `ping`

```
ping(host, count=5, timeout=2s, size=56B, interval=1s, ttl=64, source=None) -> PingResult
```

| Input | Meaning | Default |
|---|---|---|
| `host` | As today: an address, a name or a device | |
| `count` | Packets sent, 1 or more | 5, as today |
| `timeout` | Wait for each answer | `2s`, as today |
| `size` | Bytes of data in each packet, 0 to 65500 | `56B`. Today it is the default of each system: 32 on Windows, 56 on Linux |
| `interval` | Gap between two packets, `10ms` or more | `1s`, as the system's ping today |
| `ttl` | Hop limit of the packets, 1 to 255 | 64 |
| `source` | The address of this machine to send from | The system chooses |

`PingResult` keeps what it has (`sent`, `received`, `loss`, `min`, `avg`,
`max`, `ok`) and gains:

| New | Meaning |
|---|---|
| `.host: IP` | The address that was pinged |
| `.jitter: Duration` or `None` | The average change between one answer time and the next |
| `.times: list[Duration]` | The time of each answer, in order |

Printed, it is the line of today with the jitter added at the end.

Old calls keep working: the three first inputs did not move.

### 58.2 `ping_all`

```
ping_all(hosts, count=3, timeout=2s, size=56B, interval=200ms, ttl=64, source=None) -> list[PingResult]
```

All the hosts are pinged at the same time, from one process. The results
come in the order of `hosts`. Each carries its `.host`. `scan()` uses it
in place of one system `ping` per address.

### 58.3 `trace`

```
trace(host, max_hops=30, probes=3, timeout=2s) -> list[Hop]
```

`Hop` keeps `number`, `ip` and `rtt`, and gains:

| New | Meaning |
|---|---|
| `.sent`, `.received: int`, `.loss: Percent` | The probes of this hop |
| `.min`, `.avg`, `.max: Duration` or `None` | Their times. `.rtt` stays, and is the average |
| `.ips: list[IP]` | Every router that answered at this hop. `.ip` is the first |

The trace stops at the hop where the target itself answers.

- **Linux:** UDP probes, the answers read from the error queue of the
  socket (54.3). All the probes of one trace use the same ports, so
  routers that share the load over several paths keep them on one path.
- **Windows:** the ICMP interface of Windows with a rising hop limit.
  Windows chooses how its packets are marked, so "one path" is not
  promised there.

### 58.4 Where each piece comes from

| Piece | Windows | Linux |
|---|---|---|
| `ping`, `ping_all` | `icmplib` | `icmplib`, on the ICMP socket for ordinary users |
| `trace` | The ICMP interface of Windows, called by us | Our own short code (54.3) |
| When the ICMP socket is refused (58.6) | Does not happen | The system's `ping`, as today, with a note printed once |

`icmplib` 3.0.4 is added to the carried packages (54.4).

### 58.5 Saved answers (`--replay`, `bogo test`)

A saved answer of `ping` and of `trace` takes a new form: the numbers
themselves, as JSON, not the text of a system tool. A saved answer in the
old form is still read, so the saved answers that exist keep working.

### 58.6 The Linux installer and the ping setting (53.8, 54.3)

`install.sh`, after the files are in place:

1. It tries to open the ICMP socket with the engine. If it opens, nothing
   more is said.
2. If not, and a person is at the keyboard, it prints:

   ```
   Bogolang's own ping needs one setting of this system, which is closed here.
   Opening it needs the administrator password, once. Without it, ping() uses the ping command of the system.
   Open it now? [y/N]
   ```

3. On yes it runs, through `sudo`, the writing of one file,
   `/etc/sysctl.d/60-bogolang-ping.conf`, with the wide value, and applies
   it. If the system refuses the wide value it writes the narrower one
   (54.3). It then tries the socket again and says the result.
4. On no, with no keyboard, or if `sudo` fails: one line says that
   `ping()` will use the system's command, and gives the command that
   opens the setting later.

`bogo uninstall` says when that file exists and asks to remove it, with
the password again. It does not put the setting back for the running
system; the file is what makes it last, and a restart ends it.

### 58.7 Left out of this part, said plainly

- **"Do not fragment"**, named in 53.8. `icmplib` does not offer it. It
  needs sending code of our own on both systems, and the place where it
  matters (a path with a smaller packet limit) cannot be tried on
  127.0.0.1. Proposed: later, with a real path to try it on.
- **A trace over IPv6 on Windows.** `ping` and `ping_all` take IPv6 on
  both systems, and `trace` on Linux. The Windows interface for IPv6 is a
  different one. `trace()` says so in one sentence there.
- **DSCP marks** on the packets.

### 58.8 Not proven until a real path is given

As in 54.3: an answer from a router on the way, on both systems; answers
from another machine through the Windows firewall; IPv6 beyond `::1`.
The tests contact 127.0.0.1 only. A first real trace needs Bernard's word
and a target he names.

### 58.9 What Bernard is asked to approve

1. The inputs and the result of `ping` (58.1), with `size` 56 bytes on
   both systems.
2. `ping_all` (58.2), and `scan()` built on it.
3. The inputs and the result of `trace` (58.3).
4. The new form of the saved answers, the old form still read (58.5).
5. The words and the steps of the installer (58.6), and what
   `bogo uninstall` does.
6. "Do not fragment", IPv6 trace on Windows and DSCP left for later
   (58.7).

### 58.10 Bernard's answers (2026-11-20), and what they change

| Point of 58.9 | Answer |
|---|---|
| 1. `ping` | He asked whether the engineer can choose 56, 112 or 224 bytes. Yes: `size` takes any value from 0 to 65500 bytes, so `size=112B` and `size=224B` are written as they are. 56 is only what is sent when nothing is written. |
| 2. `ping_all`, `scan()` | Yes, and it must be a great improvement on the old way. The gain is measured and written in the notes of this part. |
| 3. `trace` | Yes |
| 4. Saved answers | Yes |
| 5. The installer | Yes |
| 6. Leaving three things for later | **No.** "Do not fragment", DSCP marks and the trace over IPv6 on Windows are built in this part. |

**What answer 6 changes.**

- `ping` and `ping_all` gain two inputs: `dont_fragment=False` and
  `dscp=0` (0 to 63). `trace` gains `dscp`.
- With `dont_fragment=True`, a packet too large for the path is not
  split. It counts as lost, and the result says why in `.reason`, with
  the limit of the path when a router gave it.
- `trace` over IPv6 on Windows uses the IPv6 form of the same Windows
  interface.
- **`icmplib` is not used after all.** It offers neither "do not
  fragment" nor DSCP, and it hides the socket where both are set. With
  these two asked for, the sending code is our own on both systems: on
  Linux the ICMP socket for ordinary users, on Windows the ICMP interface
  of Windows. This goes back on point 2 of 54.4 and is for Bernard to
  confirm. One package less is carried.
- **A limit on Windows, said before it is built:** Windows does not let
  an ordinary program choose the DSCP mark of its ping packets; the mark
  is set by the policy of the PC. This is what I know of Windows, not a
  thing I tried. So on Windows `dscp` other than 0 is refused with one
  sentence, until a trial with a packet capture shows otherwise.

## 59. Notes from building part 5: our own `ping` and `trace` (2026-11-20)

This section is also the contract for the tests of part 5, with 58.

### 59.1 What is built

- **`bogolang/icmp.py`**, the one place that sends ping and trace probes.
  It starts no system tool and reads no text.
- **`ping`, `ping_all`, `trace` and `scan`** in `reach.py`, on those
  probes.
- **The step of the Linux installer** for the ping setting (58.6), and
  its side in `bogo uninstall`.
- `icmplib` is not used and not carried (58.10).

### 59.2 The inputs, exactly

```
ping(host, count=5, timeout=2s, size=56B, interval=1s, ttl=64, source=None,
     dont_fragment=False, dscp=0) -> PingResult
ping_all(hosts, count=3, timeout=2s, size=56B, interval=200ms, ttl=64, source=None,
         dont_fragment=False, dscp=0) -> list[PingResult]
trace(host, max_hops=30, probes=3, timeout=2s, dscp=0) -> list[Hop]
```

Each wrong input is refused with a `ValueError` before anything is sent.
The sentence names the input:

| Input | Accepted | The sentence holds |
|---|---|---|
| `count` | 1 or more | `count` |
| `size` | A whole number of bytes, 0 to 65500 | `size` |
| `interval` | `10ms` or more | `interval` |
| `timeout` | More than zero | `timeout` |
| `ttl` | 1 to 255 | `ttl` |
| `dscp` | 0 to 63. On Windows only 0 (58.10) | `DSCP` |
| `max_hops` | 1 to 255 | `max_hops` |
| `probes` | 1 to 10 | `probes` |

### 59.3 The results, exactly

**`PingResult`**: `sent`, `received`, `loss` (a `Percent`), `min`, `avg`,
`max` (a `Duration`, or `None` when nothing came back), `ok`, and:

- `.host`: the address pinged. It is `None` only in a result built by
  hand with the six old values, which old code may still do.
- `.jitter`: the average of the changes between each answer time and the
  one before. `None` with fewer than two answers.
- `.times`: the time of each answer, in the order sent. A lost packet has
  no entry.
- `.reason`: empty, or why packets were lost when something said why.
  For "do not fragment": `the packet is too large for the path and may
  not be split.`, followed by ` The path takes N bytes.` when the system
  or a router gave the limit.

Printed: `4 sent, 4 received, 0% loss, min/avg/max 1ms/2ms/3ms, jitter
1ms`, with ` (reason)` at the end when there is one. With no answer:
`4 sent, 0 received, 100% loss`.

**`ping_all`**: one result per entry of `hosts`, in the same order. The
same host written twice is pinged once and gives two equal results.

**`Hop`**: `number`, `ip` (the first router that answered, or `None`),
`rtt` (the average, or `None`), and `sent`, `received`, `loss`, `min`,
`avg`, `max`, `ips` (every router that answered at this hop, in order,
each once). Printed: `2  10.0.0.1  1.5ms  0% loss`, with `*` for what is
missing; the loss is shown when more than one probe was sent.

The trace ends with the hop where the target answered. It also ends at a
hop where a router answered that the target cannot be reached.

### 59.4 Saved answers

`--save-replay` writes, in the folder `reach`:

- `ping_ADDRESS.txt`: `{"sent": 4, "times_ms": [1.0, null, 2.0, 2.0],
  "reason": ""}`, with `null` for a lost packet.
- `trace_ADDRESS.txt`: `{"hops": [[["10.0.0.1", 1.0], ["", null]], ...]}`:
  for each hop, for each probe, who answered and in how many
  milliseconds.

`ping_all` reads and writes one file per host, the same file as `ping`.
A file in the old form, the text of a system tool, is still read. A file
that is neither is "damaged", as before.

### 59.5 Where the ICMP socket is refused (Linux)

`ping`, `ping_all` and `scan` then use the `ping` command of the system,
as before today, and one note is printed once per run, with the command
that opens the setting. `trace` is not concerned: its probes need no
setting. The new inputs `size`, `interval`, `ttl`, `source`,
`dont_fragment` and `dscp` have no effect on that old way.

### 59.6 What was proven, and where

| Proof | Windows PC | Linux test VM |
|---|---|---|
| `ping` to 127.0.0.1, with size, hop limit, a short gap | Yes | Yes |
| `ping` over IPv6, to `::1` | Yes | Yes |
| `ping_all`, with one host written twice | Yes | Yes |
| `trace` to 127.0.0.1 and to `::1`: one hop, the target | Yes | Yes |
| `scan` of 127.0.0.0/28 | Yes | Yes |
| The DSCP mark is really on the packet | Refused, as said in 58.10 | Yes: an echo sent with DSCP 46 came back marked 46 |
| "Do not fragment" refuses a packet too large and gives the limit | Not possible on 127.0.0.1 | Yes, with the packet limit of the loopback lowered to 1500 for the test and put back: 1472 bytes pass, 1473 are refused with "The path takes 1500 bytes"; 2000 bytes pass when they may be split |

**The gain of `scan` and `ping_all` (Bernard, 58.10 point 2).** Measured
on a /24 of the machine itself, where all 254 addresses answer:

| | New way | Old way |
|---|---|---|
| Linux test VM | under 0.01 s | 0.20 s |
| Windows PC | 0.34 s | 3.28 s |

`ping_all` of 254 hosts with 3 packets each: 0.41 s on the VM, 762 of 762
answers. The old way started one `ping` program per address, 32 at a
time. Where addresses do not answer, the old way waits about 2 seconds
for each group of 32, so about 16 seconds for a /24; the new way waits
once, about 2 seconds. This last figure is reasoned, not measured: a test
may not send to addresses that are not the machine itself.

**The step of the installer, tried on the test VM** with the real
installer file. The setting of the VM was closed for the trial and put
back after. A tool gave the installer a keyboard to read from.

| Case | Observed |
|---|---|
| Setting closed, the answer is no | No file is written. The installer prints the command for later. A program that pings 127.0.0.1 gets its answers through the system's `ping`, with the note printed once; `trace` works on its own probes |
| Setting closed, the answer is yes | The file `/etc/sysctl.d/60-bogolang-ping.conf` is written, the setting is open, and the same program pings with Bogolang's own packets (the jitter is there) |
| `bogo uninstall`, the answer is yes twice | Bogolang is removed, then the file |
| Setting already open | Nothing is asked |

One detail corrected after it: the file was written readable by the
administrator only; it is now readable by all, as the other files of
that folder.

In a container the wide value is refused and the narrower one is taken
(54.3). That path of the script was not run as a whole: the clean
container has no `sudo`.

### 59.7 Two faults found while building

1. **Answers lost when many hosts answer at once (Linux).** The first
   form sent to all the hosts and only then read. With 254 hosts, 32
   answers were thrown away by the system: the socket could not hold
   them. Found by the speed measure. Now the answers are read while the
   packets are sent, and a test pings a /24 of the machine and wants 254
   answers.
2. **The second fault is mine, in how I worked. Tests sent packets
   outside the PC.** After `ping` and `trace` were changed, the old tests
   of `reach` were run before they were adapted. They replaced the system
   tool with a stand-in, which the new code no longer goes through. About
   six tests sent real ping packets, and one a trace of up to 30 hops, to
   192.0.2.10 and 192.0.2.11. These are addresses kept for documents,
   which no machine has: nothing was reached. But the packets left the PC
   through its network, against the rule that tests contact 127.0.0.1
   only. Reported to Bernard at once.

   **What now stands in the way:** `tests/conftest.py` puts a guard on
   every test. `bogolang.icmp` refuses there any target that is not the
   machine itself, and one test checks the guard. A program that a test
   starts as a process of its own is not under the guard; those run with
   saved answers, where nothing is sent.

### 59.8 Not proven

- Every answer from a router on the way: a trace of more than one hop,
  on both systems; "the hop limit ended" in a ping; a router that says a
  packet is too large. The code that reads these answers on Linux was
  tried only with the answers the machine gives itself.
- "Do not fragment" on Windows beyond the fact that Windows accepts it.
- Answers from another machine through the Windows firewall.
- IPv6 beyond `::1`.
- The Windows limit on DSCP is what is known of Windows, not a trial.
- The step of the installer with a real person at the keyboard.

Each needs a real path, so Bernard's word and a target he names.

### 59.9 What the independent tests found

One agent wrote 161 tests from sections 58 and 59 alone, without reading
the code or my tests. The new form of saved answers held for every field
and every printed form. The faults were all in the old form, the text of
a system tool. All are corrected:

1. **A saved file that is neither form was not refused.** An empty file,
   or one with any other text, was read as "no reply", with the count of
   the call as the number sent: an answer that nobody ever saved. For a
   trace it gave no hop at all. Now both are "damaged", as 59.4 says.
2. **An old trace text kept one probe per hop.** `rtt` was the first time
   on the line, not the average; `sent` was 1; a second router on the
   line was lost. Now every time and every star of the line is a probe.
3. **An old ping text gave no `times` and no `jitter`**, though each
   answer line holds its time. Now they are read. This also serves the
   Linux that refuses our own ping (59.5), which reads the same text.

Points this section left unclear, now said:

- The jitter is the average of the sizes of the changes: answers of 1, 3
  and 1 ms give 2 ms.
- With no jitter (fewer than two answers), the printed line has no jitter
  part.
- A DSCP other than 0 is refused on Windows before anything else, also in
  a replay.
- In a file name, the signs of an address that a file name may not hold
  are written `_`: the answer of `::1` is saved as `ping___1.txt`.
- A saved trace does not say that its last hop was "cannot be reached";
  it keeps who answered and when.

### 59.10 Checks

| Check | Windows PC | Linux test VM |
|---|---|---|
| Type check, strict | Clean, 55 source files | |
| Full suite on Python 3.15, one test file per process | 9700 passed, 61 files | 9700 passed, 61 files |
| The installer built again with this part inside, with its proof | Yes, 51 MB | Yes, 69 MB |
| The step of the installer, tried on the new file | Does not apply | Yes, the four cases of 59.6 |

9700 is the 9533 of section 57, plus the 161 independent tests and 6 new
tests of `reach`. The suite passed again, with the same count, after the
changes of 59.12, and both installers were then built a last time. The
Windows build was stopped once more by the PC for lack of memory, and
started again on Bernard's word.

The last Windows installer file was built and proven during its build.
It was not installed on the PC again: the real installation of section
57 was made with an earlier build of the same script.

### 59.11 Decided by Bernard on this part (2026-11-20)

1. Our own sending code stands in place of `icmplib` (58.10).
2. DSCP refused on Windows is accepted for now, and is to be tried.
3. A first real trace is allowed, to a target of my choosing.

### 59.12 Trials on real paths, on Bernard's word (2026-11-20)

Bernard asked that the DSCP limit of Windows be tried, and allowed a
first real trace to a target of my choosing. No address of a network on
the way is written here: they belong to those networks.

**DSCP on Windows: what I had said was wrong.** Three pings of different
sizes went from the Windows PC to the lab test VM, which wrote down the
mark of each as it arrived:

| Sent from Windows | Arrived with |
|---|---|
| A plain ping | DSCP 0 |
| Through the ICMP interface of Windows, asked for DSCP 46 | DSCP 0: the interface drops the mark |
| Through a raw socket with the mark set on the socket | DSCP 46 |

So a program can mark its pings on Windows, through a raw socket. **Now
built:** on Windows a `ping` or `ping_all` with a DSCP other than 0 goes
through a raw socket, IPv4 only, with `size`, `ttl`, `source` and
`dont_fragment` as elsewhere. Tried from the PC to the lab VM with the
marks 46 and 34: each arrived with its mark, and every answer came back.

What stays refused on Windows, each with one sentence that names DSCP:

- `trace` with a DSCP: its probes go through the ICMP interface.
- A marked ping over IPv6.
- A marked ping on a PC where Windows refuses a raw socket to the user.
  On Bernard's PC it is allowed without an administrator right. I do not
  know how common that is.

This replaces the refusal of 58.10 and the DSCP line of the table in
59.2.

**A real trace and ping**, to the public address 1.1.1.1, with 2 probes
per hop:

| | Windows PC | Linux test VM |
|---|---|---|
| The trace reaches the target | Yes, at hop 9 | Yes, at hop 9, after the change below |
| Routers on the way answer, with their times | Yes, 4 of the 8 before the target; the others are silent | The same |
| `ping` | 4 of 4 | 4 of 4 |
| `ping` with a hop limit of 2 | 0 of 2, with the reason "the hop limit ended at" and the router | The same |
| "Do not fragment" | 1472 bytes refused, with no size named: Windows does not give it. By trying sizes, 1251 bytes of data pass | 1472 bytes refused, with "The path takes 1280 bytes", said by a router on the way |

The two systems agree on the limit of that path, within one byte.

**A fault found by this trial, corrected: on Linux the trace never saw
its end.** It sent UDP probes, as section 54.3 proved on the machine
itself. The real target, and what stands before it, answer an echo and
stay silent to a UDP probe: the trace ran to its last hop, 24, in 41
seconds, and never showed the target. Now the Linux trace sends echo
probes through the same socket as `ping`, as Windows does: the target at
hop 9, in under 5 seconds. UDP probes stay only for the Linux that
refuses that socket. This changes the "Linux" line of 58.3 and of the
table in 58.4.

**Seen, not a fault:** from the VM, the times to the same target were
about 75 ms in one run and about 165 ms in the next, steady inside each
run. Each run opens a new socket, and the network shares its load over
two paths of different length by that. It is the case of 58.3: inside one
`ping` or one hop of a `trace`, the packets keep one path.

**Still not proven:** a trace over IPv6 beyond `::1`; a router that says
"cannot be reached"; the Windows firewall on another PC; the raw socket
on a PC other than Bernard's.

## 60. Design of step 12: examples, documentation, VS Code, publication (2026-11-20)

**Status: approved in full by Bernard on 2026-11-20 ("all Yes" to the
thirteen points of 60.9).** He named step 12 on 2026-11-20. Point 12 was
a choice between two; it is read as its first half: no certificate for
the first version. He can still decide to buy one.

### 60.1 The four parts

Each part is shown to Bernard before the next.

1. The examples.
2. The documentation.
3. The VS Code support.
4. What publication needs. The publication itself is Bernard's act, on his
   accounts.

### 60.2 Part 1: the examples

A folder `examples` in the project, carried by both installers.

- About twelve programs, one for each kind of work: reach a list of hosts
  (`ping_all`, `trace`, `scan`); read devices and make a table; back up
  configurations and show what changed; a `change` block with its rollback,
  run with `--dry`; audit rules; address planning; the access-list test;
  a snapshot before and after a maintenance; the telecom maths of a radio
  link; a report with a chart, to Excel and Word; Meraki through its API;
  `watch` and `alert when`; a listener with `on syslog`.
- Every program is in the class form, with types on every line, and holds
  a `Test` class.
- Addresses are the ones kept for documents (192.0.2.0/24,
  198.51.100.0/24, 203.0.113.0/24, 2001:db8::/32). Device names are
  invented. No output of a real device is copied: the saved answers are
  written by hand, in the form the platforms give.
- Each program that opens a session or sends a probe has a `saved` folder
  beside it, so `bogo run --replay saved FILE` works on any PC with no
  device and no network.
- One test file in `tests` checks every example, runs it with `--replay`
  and runs its tests. An example that stops working fails the suite.

### 60.3 Part 2: the documentation

Plain Markdown files in a folder `docs`, read on the web page of the
project and carried by both installers. No site builder now; one can be
put on top of the same files later.

| Page | What it holds |
|---|---|
| Install | Windows, Linux, a PC with no internet, removal |
| First program | From `bogo new` to a run, a check, a test |
| The language | The class rule, types on every line, what differs from Python, the new statements |
| Types and units | The network types and the units, with what may be added to what |
| One page for each group of commands | Reach; devices and sessions; changes; configuration, audit and templates; planning, routes and access lists; logs and topology; telecom and optics; tables, reports and mail; APIs and other platforms; watching and listening |
| The tools | Every `bogo` command, `--replay`, `--dry`, `--record`, `bogo pack` |
| Reference | Every built-in name: its signature and its text |
| Not proven | What was never tried on real equipment, said plainly |

- **The reference page is made from the code**, by a small tool
  (`tools/make_reference.py`) that reads the signature and the text of
  each name every program gets. A test fails when the page in the project
  is older than the code. It is never written by hand.
- **`bogo doc NAME`** prints the same entry in the terminal, for an
  engineer with no browser at hand.
- **Every piece of code in the pages is checked by a test.** A full
  program in a page must pass `bogo check`. A page cannot teach something
  that no longer works.
- **`README.md` becomes the front page:** what Bogolang is, how to install
  it, one program, where the pages are. What it holds today (the plan, the
  decisions, the open points) moves to `docs/decisions.md`, unchanged.
- The pages are in English. A French set can follow on Bernard's word.

### 60.4 Part 3: the VS Code support

An extension in `editors/vscode`, written in plain JavaScript with no
package inside it and no build step.

| It gives | How |
|---|---|
| `.bogo` files known to the editor, with colours | The Python colours of VS Code, plus the Bogolang literals (addresses, units) and the new words |
| **The mistakes under the line, while writing** | The extension runs the same check as `bogo run` and puts each mistake at its line and column, with its help text |
| Format | `bogo fmt` as the formatter of `.bogo` files |
| Run | Two commands: run the file, run it with `--replay` |
| Starting pieces | A class with `main`, a `Test` class, a `change` block with its rollback |

- **When the check runs:** when a file is opened, when it is saved, and
  after a pause of one second in the typing. Measured on the PC on
  2026-11-20: the check of a small program takes about 1 second once it
  has run a first time (7.6 seconds the very first time). So the mistake
  appears about two seconds after the engineer stops typing.
- **Two additions to `bogo check` for this:** `--json`, which gives each
  mistake as one line a program can read (file, line, column, end,
  message, help); and `--stdin NAME`, which checks the text it is given
  instead of the file on the disk, so the text being typed is checked
  before it is saved.
- **It is not a language server.** The first version does not complete
  names and does not show a type under the mouse. That is a much larger
  piece; it is left for later (60.7).
- The extension uses the `bogo` command of the installed Bogolang. With
  no Bogolang on the PC it says so, once.
- **The file** (`bogolang-0.1.0.vsix`) is made by Microsoft's own tool,
  `vsce`, on the build machine only. Node 22 is on the PC; `vsce` is a
  download. Both installers carry the file, and **`bogo vscode`** hands it
  to VS Code (`code --install-extension`). With no VS Code on the PC it
  says so.
- The VS Code Marketplace is Bernard's account and his call, later.

### 60.5 Part 4: what publication needs

**What was found on 2026-11-20.** One file of the project names private
things: the owner's private guide (a personal folder, the lab addresses, the company).
No other file does. But the history of the repository holds every past
state of that file, and a published repository shows its history.

| Point | Proposal |
|---|---|
| The history | The public repository starts with one first commit, made from the cleaned project. The present repository, with its 42 commits, stays on the PC as the private record |
| the owner's private guide | Cleaned as the guide of the public project. The private lines (personal folder, lab, trial rules that name the PC) move to a private note outside the project |
| The folder `proof` | Stays: it is the record of the first proof tests. Its two files about native compilation are marked as history |
| The version | The first public file is 0.1.0, said to be a first version for trial. 1.0.0 comes after other engineers have used it |
| Where the installers are | The releases of the public repository: the two installers, a file of their SHA-256 sums, the source of binutils (the GPL asks for it) |
| `bogo upgrade` (left in 40.8) | Reads the newest release, downloads the installer, checks its sum, runs it. Built now, tested against this machine only; the address of the repository is one line, filled when Bernard gives it |
| The PyPI starter | A small package `bogolang`: `pip install bogolang` gives one command that fetches the installer of the system, checks its sum and runs it. Built and tested here; the upload is Bernard's act. It also keeps the name |
| Signing | A certificate costs money each year and is Bernard's call. Without it Windows shows "unknown publisher"; the sums are published so a file can be verified |
| The second PC | A written list of what to do and what to see, for Bernard to follow on a PC with no Python |
| A Linux of the Red Hat family | A clean container on the lab node, as the Debian one. It needs Bernard's word: a template is downloaded |

### 60.6 Proof tests that come first

| # | Question | How |
|---|---|---|
| 1 | Do the Python colours of VS Code work inside a `.bogo` file with our additions on top? | A grammar of ten lines, opened in VS Code on the PC |
| 2 | Does `vsce` pack an extension that has no package inside? | Pack it, read the list of the file |
| 3 | Does the check of typed text, through `--stdin`, stay near one second on a program of 300 lines? | Timed on the PC and on the test VM |

Test 1 installs a trial extension into the VS Code of the PC and removes
it after. It needs Bernard's word.

### 60.7 Left for later

- A language server: completion of names, the type under the mouse, "go
  to the definition".
- Other editors.
- A site made from the pages.
- macOS and ARM (40.8).
- The Marketplace.

### 60.8 How the work is split

Fable writes `--json` and `--stdin`, the part of the extension that shows
the mistakes, `bogo upgrade` and the starter. Opus agents write the
examples and the pages from this section, and independent tests of
`--json`, `--stdin`, `bogo doc`, `bogo upgrade` and the starter from the
contract, before reading the code.

### 60.9 Bernard's decisions

1. The four parts and their order (60.1).
2. The examples as described (60.2).
3. The pages as described, the reference made from the code, `bogo doc`
   (60.3).
4. `README.md` becomes the front page; its present text moves to
   `docs/decisions.md` (60.3).
5. The VS Code extension as described: check on open, on save and after a
   pause; no language server now (60.4).
6. `bogo vscode`, and the download of `vsce` on the build machine (60.4).
7. The trial extension installed into the VS Code of the PC for proof
   test 1, then removed (60.6).
8. The public repository starts with one first commit; the present one
   stays private (60.5).
9. The first public version is 0.1.0 (60.5).
10. `bogo upgrade` built now (60.5).
11. The PyPI starter built now; the upload stays Bernard's (60.5).
12. Signing: left without a certificate for the first version, or a
    certificate bought (60.5).
13. A Red Hat family container on the lab node (60.5).

## 61. Notes from step 12: the proof tests and part 1, the examples (2026-11-20)

### 61.1 The three proof tests of 60.6

| # | Question | Result |
|---|---|---|
| 1 | Do the Python colours of VS Code work inside a `.bogo` file with our additions on top? | **Passed.** A small grammar that names ours first and then includes the Python grammar VS Code carries. Read with Microsoft's own colouring library (`vscode-textmate`), outside the editor: `edition 2027`, `192.0.2.1`, `198.51.100.0/24` and `20Mbps` get our marks, the rest gets the Python marks, and an address inside a comment stays a comment |
| 2 | Does `vsce` pack an extension that has no package inside? | **Passed.** A file of 6 entries, 2 KB. It was installed into the VS Code of the PC with `code --install-extension`, seen in its list, and removed |
| 3 | Does the check stay near one second on a long program? | **Partly.** A program of 390 lines: on the PC 1.5 seconds unchanged and 2.1 seconds after a change of one line; on the test VM 0.3 seconds unchanged. With the pause of one second, a mistake shows about three seconds after the last key on the PC |

**Found by test 2:** `vsce` packs an empty file, with no error, when the
folder of the extension is under the temporary folder of this PC. From a
plain folder it packs well. The build makes its file in a plain folder and
reads the list of what is inside before it trusts it.

**Not proven by test 1:** nobody looked at the colours in the editor
itself. A literal inside the brackets of a call, such as `ping(192.0.2.1)`,
was not tried; the real grammar must reach there too (an "injection"), and
part 3 tests it.

### 61.2 Part 1: what was built

Thirteen programs in `examples`, each in its own folder with a short
`README.md`: `reach_hosts`, `device_table`, `backup_diff`, `change_vlan`,
`audit_rules`, `address_plan`, `acl_test`, `snapshot_compare`,
`radio_link`, `report_chart`, `meraki_inventory`, `watch_alert`,
`syslog_listener`. 821 lines of Bogolang, 79 files with the saved answers.
Three Opus agents wrote them from 60.2; Fable read every program.

- `tests/test_examples.py` (40 tests): the layout of each example, only
  document addresses in every file, and for each one `bogo check`,
  `bogo test` and a run. **The run always carries `--replay` and `--dry`.**
  An example with no saved answers gets an empty folder for `--replay`, so
  a session it would open fails instead of connecting.
- The installer build carries the folders `examples` and `docs`.
- `snapshot_compare` has two moments, and one `--replay` folder holds one
  moment. The program takes the word `before` to save its snapshots; the
  saved ones are in the example, so the comparison runs at once.
- `report_chart` makes an Excel file, a picture and an HTML report. No Word
  report: a Word template is a file no one can read as text. Its page says
  how.
- Two styles stand side by side: eight programs write the type of every
  variable, five let the first value give it. Both are the rule of 4.1.

### 61.3 Checks

| Check | Windows | Linux test VM |
|---|---|---|
| `tests/test_examples.py` on Python 3.15 | 40 passed | 40 passed |

The full suite was not run again: no file of the package changed.

### 61.4 What the examples found in Bogolang

Writing real programs found these. None gives a wrong result. None is
changed yet: each is Bernard's decision.

1. **A program cannot know that it runs with `--dry`.** `change_vlan`
   cannot say "added" or "would add" truthfully at its end.
2. **The access-list test refuses more than it must.** Read in the code
   (`acl.py`, the end of a line is judged before its addresses), not run:
   a line that ends with a word the test does not know, such as
   `established`, stops the test even for a flow whose addresses can never
   match that line. Judging the addresses first would refuse less and
   still never guess.
3. **`bogo test FILE` outside a project reads its saved answers from a
   folder `replay`**, while the examples and 60.2 say `saved`.
4. **A wrong hint for a lambda.** `max(rows, key=lambda r: r.peak)` is
   refused with "the type of this value is unknown ... It comes from code
   that has no types", which does not help: the value comes from a lambda.
5. **The report error names the wrong command.** A `{` of CSS in an HTML
   template gives an error that says "pass them to fill()"; the command
   was `report()`. And the chart and the Excel file are already written
   when the template is refused.
6. **A listener opens on every address of the computer.** It cannot be
   kept to one address.
7. **Small points of display:** a loss shown as `33.333pct`; a duration as
   `2.001s`; the time of a syslog event in UTC where 32.4 shows the zone
   of the computer.

Tried for the first time by an example: `watch` under `--replay` (32.6
said it was never tried). It works.

### 61.5 Not proven

- The examples were run on saved answers only, written by hand. None was
  run against a device.
- The carried folders were not looked at in a built installer: no
  installer was built in this part.

## 62. Six changes that the examples asked for (2026-11-20)

**Approved by Bernard on 2026-11-20** ("2. Yes, 3-8 Yes" to the points of
61.4). Each line says exactly what is built.

| # | Change | What is built |
|---|---|---|
| 1 | A program can ask if it is a dry run | A new built-in, `dry_run() -> bool`: true under `bogo run --dry`, under `bogo test`, and in a packed program started with `--dry` |
| 2 | The access-list test judges the addresses of a line first | On an IOS extended line, when the source or the destination of the flow cannot match the line, the line is passed over, whatever word ends it. A line whose addresses match and that ends with a word the test does not know is still refused. Nothing else moves: ports and ICMP kinds are judged as before |
| 3 | `bogo test FILE` outside a project | It reads its saved answers from the folder `replay` beside the file, as before. When there is none and a folder `saved` is there, it reads `saved` |
| 4 | The hint for a lambda | When the value of unknown type is a lambda, the hint says so and says what to write: a small method with types, given by its name |
| 5 | The template error | It no longer names `fill()`: the same text serves `fill()` and `report()` |
| 6 | A listener on one address | `on syslog port 5514 address 192.0.2.1 from devices as e:`. The word `address` and its value stand after the port, or after the kind when no port is given. Without it the listener opens on every address, as before. IPv4, as the listeners are |
| 7 | Display | The loss of `ping` is rounded to one decimal, but a loss that is not zero is never shown as zero, and a loss that is not total is never shown as 100 (the second half was found by the independent tests: 1 answer of 3000 showed "100% loss"). `lasted` of an alert is rounded to the tenth of a second. The time of a syslog event is in the zone of the computer, as `since` of an alert is (32.4) |

**Not changed, and why.** The agents said `report()` leaves the chart and
the Excel file written when the template is refused. Those are made by
`chart()` and `export()`, which the program calls before `report()`. It is
the order of the program, not a fault.

**Found while reading point 4, not changed: it needs a decision.** The
check refuses every lambda given as `key=` to `max` and `min`, even
`min(names, key=lambda n: n.lower())`, where every type is known. The
"unknown" is inside the signature of Python's own library, not in the
program. The hint now says what to write instead, but the refusal itself
is too strict.

**Checks of the six changes.** An Opus agent wrote 65 independent tests
from the table above before reading the code
(`tests/test_design62_independent.py`). They found the "100% loss" case of
line 7. Where the table left a question open, the tests hold the safe
reading: an unknown word in the place of an address still refuses; the
word `address` before `port`, after `from`, with no value or with a
network is a mistake of the statement.

## 63. Notes from step 12, part 2: the documentation (2026-11-20)

### 63.1 What was built

- **Seventeen pages** in `docs`, about 5 000 lines, written by three Opus
  agents from 60.3 and from the code: the index, `install`,
  `first-program`, `language`, `types-and-units`, `reach`, `devices`,
  `changes`, `config-audit-templates`, `planning-routes-acl`,
  `logs-topology`, `telecom-optics`, `output-reports-mail`,
  `apis-platforms`, `watch-listen`, `tools`, `not-proven`.
- **`docs/reference.md`**, made from the code by
  `tools/make_reference.py`: 136 built-in names, each with its signature
  as the engineer writes it (`timeout: Duration = 2s`) and its text. The
  code that makes it is `bogolang/docs.py`.
- **`bogo doc NAME`** prints one entry. `bogo doc` lists the names. A
  name that does not exist gets the nearest ones.
- **The texts that were missing.** 21 built-in names had no text at all,
  and many fields and methods of the built-in classes had none. About 100
  texts were added, as docstrings only. Checked by a tool: in the 16
  files that hold nothing else of this part, the code without its texts
  is the same as before.
- **`README.md` is the front page** (what Bogolang is, one program, what
  it does, where to read more). Its text of before is in
  `docs/decisions.md`, unchanged. the owner's private guide points there.
- **`tests/test_docs.py`.** The reference page must be the one the code
  gives. Every built-in name must have a text. Every block of code in a
  page that opens with the word `bogo` must pass the check: 81 blocks. A
  block marked `bogo skip` is shown and not checked: 6 blocks. No page
  may hold an address outside the document blocks. The program of the
  front page must pass the check.
- The output shown in the pages is real output, from runs with
  `--replay` or `--dry`.

### 63.2 A fault of safety, found by the pages and corrected

**`bogo run --replay` without `--dry` sent a real mail.** Its help says
"connect to nothing", and every other sender kept to that; `mail()`
looked only at `--dry`. Now a replay prints the mail, with the word
`REPLAY`, and sends nothing. A test holds it. No mail was sent during
this work: the agent found it by reading the code.

### 63.3 What the pages found in Bogolang, not changed

Writing the pages meant trying each command. Each point below is
Bernard's decision.

Refusing or checking too much, or too little:

1. The check refuses a lambda as `key=` of `max` and `min` (62).
2. The Junos filter test refuses more than it must, as the IOS one did
   before 62: a term for ICMP with a word it does not know stops a
   question about TCP.
3. On an IOS line, a port name the test does not know stops the test even
   when the addresses of the line cannot match (read in the code).
4. A listener under `--replay` whose saved file is missing returns at
   once with all counts at zero and says nothing. A misspelt folder looks
   like a quiet network.
5. `routes(snapshot, vrf="X")` gives an empty table, with no error, when
   the snapshot holds no VRF.

Messages that mislead:

6. `e.severity <= 3` on a value that may be `None` is refused with a
   message that names `>=`.
7. `5Kbps` is refused with "Did you mean 5bps?". The engineer meant
   `kbps`.
8. `20Mbps * 20Mbps` gives the raw text of the type checker.
9. A file named as a module of Python, such as `types.bogo`, gives "the
   type checker failed" and does not say to rename the file.
10. A block outside its hours stops with the name
    `bogolang.flow.BogoWindowError`. That name and `BogoTimeout` are not
    built-in names, so a program cannot catch them.
11. `ping(..., size=70000B)` is refused with "got 70kB": another unit
    than the one typed.

Display:

12. `PingResult.times` prints as `Duration(0.0021000000000000003, "s")`.
13. `table(rows, ["lanIp"])` prints the header as `lanip`.

Texts that the code has outgrown (found by the agent who wrote the
missing texts; the texts now say what the code does):

14. `Route.distance` is 0 when the device shows none, so 0 can mean "not
    shown". `load_config(...).taken` is the time the file was written,
    not the time the configuration was read. `IP.is_private` follows
    Python: 100.64.0.0/10 is not private.

### 63.4 Checks

| Check | Windows | Linux test VM |
|---|---|---|
| Strict type check | Clean, 56 source files | |
| Full suite on Python 3.15, one test file per process | 9893 passed, 64 files | 9892 passed and 1 failed, 64 files; the one that failed was a test of the pages that refused the address block 100.64.0.0/10 named in a built-in text. The test was corrected and its file passes there: 87 passed |

9893 is the 9700 of section 59, plus 40 (the examples), 65 (the
independent tests of 62), 87 (the pages) and 1 (the mail under a replay).

### 63.5 Not proven

- Nobody read the pages as a newcomer would. They were written and
  checked by agents and by Fable.
- The pages were not looked at as the web page of a repository shows
  them.
- `install.md` describes the pages of the Windows installer from its
  script; a person never clicked through them (as before).

## 64. What the pages found: the corrections (2026-11-21)

Approved by Bernard on 2026-11-21 ("2. Yes, 3. Yes, 4. Yes, 5. Yes,
6. Yes"), on the points of 63.3. Part 2 was committed on the same word.

### 64.1 A lambda as `key=`

The check accepts a lambda given as `key=` of a call (`max`, `min`,
`sorted`, `.sort`) when the body of the lambda names only its own
parameters and built-in names.

- Observed: the type checker reads such a lambda twice. Once with no type
  for the parameter, which gave the message "the type of this value is
  unknown". Once with the real type. In that second reading a real
  mistake is still reported: an attribute that does not exist, a key that
  has no order, a result put into a variable of another type.
- So only the message of the first reading is dropped. The second reading
  stays whole.
- A lambda that names anything from outside (a variable of the method, an
  `Untyped` object) keeps the refusal and its hint. A built-in name that
  the file gives a value of its own, such as a variable named `filter`,
  counts as a name from outside. This is the limit of
  the loosening: the check cannot tell there whether the outside value
  has a type.
- A key that has no order now says so in Bogolang's words: "the key gives
  Duration | None, which cannot be put in order".

### 64.2 The access-list test: what cannot match is passed over

The rule of 62 ("addresses first") now holds in three more places.

- Junos filter. Every condition of a term narrows it. A term is passed
  over when the addresses asked cannot match its addresses, or when it
  names protocols and the protocol asked is not one of them. What else
  the term says, a condition or an action the test does not know, does
  not matter then. A term that can match must still be understood whole,
  conditions and action. A term that holds something that is neither a
  condition nor an action is still refused before anything else.
- The addresses of a term are judged first, so they must always be
  readable. A prefix list that is missing or empty, or a prefix that
  cannot be read, stops the test, even on a term for another protocol.
- With `protocol="ip"` (not said) a term for one protocol is still an
  error when the addresses match: the test does not guess.
- IOS line. A port name the test does not know no longer stops the test
  when the addresses of the line cannot match. When they match, the
  refusal is the same as before.

### 64.3 Silence that looked like an answer

- A listener under `--replay` whose saved file is missing is an error:
  the message names the file and says to check the folder.
- `routes(snapshot, vrf="X")` is an error when the snapshot holds no
  route of that VRF. The message lists the VRFs it holds, or says that it
  holds the main table only.

### 64.4 Messages

| Case | Before | Now |
|---|---|---|
| `x <= 3` where `x` may be `None` | "cannot use >= between int and None" | "cannot compare a value that may be None", with the test to write |
| `5Kbps` | "Did you mean 5bps?" | "Did you mean 5kbps?": the same letters in another case come first |
| `20Mbps * 20Mbps` | the raw text of the type checker | "cannot use * between Rate and Rate", then what works: "Rate * Duration gives Size" |
| a file named `types.bogo` | "the type checker failed" | "a file cannot be named types.bogo", with the reason and what to do |
| `ping(..., size=70000B)` | "got 70kB" | "got 70000 B" |

Observed while trying: a file named `json.bogo` is accepted and runs. The
type checker refuses only some module names. The message covers the names
it refuses.

### 64.5 Two error names and their display

`BogoTimeout` and `BogoWindowError` are built-in names, so a program can
catch them. An error of Bogolang that stops a program is shown by its
short name (`BogoWindowError: ...`), without the module in front.

### 64.6 Display

- A unit value inside a list shows at most twelve digits:
  `Duration(0.0021, "s")`.
- `table(rows, ["lanIp"])` keeps the heading as written. The column is
  still found whatever its case, as before.

### 64.7 Left as they are

The three points of 63.3 number 14 (`Route.distance` 0, the meaning of
`load_config().taken`, `IP.is_private`) are not changed: their texts now
say what the code does.

## 65. Step 12, part 3: the VS Code support, as built (2026-11-21)

Built to 60.4. Named by Bernard on 2026-11-21 ("7. Yes").

### 65.1 What was built

| Piece | Where |
|---|---|
| The extension, plain JavaScript, no package inside, no build step | `editors/vscode` |
| `bogo check --json`, `bogo check --stdin NAME` | `bogolang/cli.py`; the text given stands in for the file through `diag.text_of` |
| `bogo fmt --stdin NAME` | `bogolang/cli.py`. Not in 60.4: the formatter of an editor needs the text back without touching the file |
| `bogo vscode [FILE]` | `bogolang/cli.py`. It looks in the folder `editors` of an installed Bogolang; from the source the file is given |
| The tool that makes the extension file | `tools/make_vsix.py`, with `vsce` through `npx`. It reads the file back before it trusts it (61.1) |
| The installer build carries the file | `tools/build_installer.py --vsix FILE`, into the folder `editors` |
| The page | `docs/vscode.md` |

The contract of the check for an editor: one line of JSON for each
mistake and nothing else on the output; `file`, `line`, `col`,
`end_col`, `level`, `message`, `hint`; lines and columns from 1; exit
code 0, 1 with errors, 2 when the check could not run. Letters outside
ASCII are escaped, so the console encoding of Windows cannot spoil them.

### 65.2 The colours

- Two grammars. The first names ours and then includes the Python
  grammar VS Code carries. The second is the "injection" that 61.1 said
  was needed: it marks a literal inside the brackets of a call, in a
  list and after `=`.
- Each new statement is marked in its own line only. A word such as
  `every` elsewhere keeps its Python colour.
- The unit list is made from `units.UNITS`. A test fails when a unit is
  in the code and not in the grammar.
- Found while building: the Python grammar of VS Code holds a `for`
  region that stays open until a word `in`. Left alone, `alert when x
  for 3min:` would have coloured the next lines wrongly. Our grammar
  marks that `for` first.
- The statement forms follow `statements.py`: the block is `change on
  DEVICE:`, and the parallel loop is `for x in xs parallel N:`.

### 65.3 Two choices that 60.4 did not state

- In a folder that VS Code does not trust the extension stays off.
- The setting `bogolang.command` is read from the settings of the
  machine only. A folder cannot point it at another program.

Both keep a downloaded folder from starting a command by itself.

### 65.4 Checks

| Check | Result |
|---|---|
| Tests of the command line side and of the extension files (`tests/test_editor.py`) | 16 passed on Windows |
| The logic of the extension, with Node (`editors/vscode/test`) | 17 passed |
| The colouring test, with Microsoft's colouring library, outside the repository | 129 cases passed (run by the agent who wrote the grammars) |
| The 13 example programs through the grammars | no part marked as invalid (same run) |
| The real output of `bogo check --json --stdin` read by the extension's own code | 4 mistakes read, no bad line, 1.3 seconds |
| `vsce` packs the folder | 12 entries, 14 KB |

The colouring test stays in the trial folder: it needs two packages that
are a download, and the repository carries no package.

### 65.5 Not proven

- **Nobody has seen the extension in VS Code.** It was not installed.
  The colours in a real theme, the mark under a mistake, the help text
  under the mouse, the formatter, the two run commands, the starting
  pieces and the message "Bogolang was not found" were tried only
  against a false editor.
- `bogo vscode` was tried against a false `code` command only.
- No installer was built with the extension file inside.

### 65.6 Known limits

- Two open files that import the same file: its mistakes come from the
  check that ran last.
- "Run this file" closes the terminal of an earlier run, and so stops a
  program still running there.
- With a `bogo` that is a `.cmd` wrapper and not a program, the check
  does not start and the reason goes to the output channel. The
  installed `bogo` is a program.
- A comment line indented less than a `change` block ends its colouring
  early.

## 66. Step 12, part 4: what publication needs, as built (2026-11-21)

Built to 60.5. Named by Bernard on 2026-11-21 ("1-4 Yes").

### 66.1 What was built

| Point of 60.5 | What exists now |
|---|---|
| the owner's private guide | Rewritten as the guide of the public project. The earlier text is kept whole in a private note outside the repository, and a file that git ignores loads it on the owner's PC |
| No private word | `tools/check_public.py WORDS_FILE` reads every tracked file. The words file stays outside the repository. Result on 2026-11-21: no private word in any tracked file |
| The folder `proof` | A `README.md` there says it is history, and that four of its files tried native compilation |
| `bogo upgrade` | `bogolang/upgrade.py`, with `--check` and `--yes` |
| The PyPI starter | The folder `starter`: one file on the standard library, command `bogolang-install` |
| The sums of a release | `tools/make_release.py FOLDER` writes `SHA256SUMS` |
| The second PC | The page `docs/check-an-installation.md`: 24 lines to do and to see |
| How a release is made | The page `docs/releasing.md` |
| A Linux of the Red Hat family | A clean container of Rocky Linux 9.4 on the lab node (66.4) |
| The installers | Both built again, with the examples, the pages and the extension file inside (66.3) |

### 66.2 How `bogo upgrade` and the starter read a release

- A release holds the installers and the file `SHA256SUMS`. The address
  of the newest release is one line, `RELEASES`, in `bogolang/upgrade.py`
  and in `starter/bogolang_starter.py`. It is empty until Bernard gives
  the repository. Until then both say that they do not know yet where the
  releases are.
- `BOGO_RELEASES` replaces the address, for a copy kept inside a company.
  The address must start with `https://`. Plain `http://` is taken for
  this machine only, which the tests use.
- The list is text from the network. Only a line of the exact shape of an
  installer name is taken: `bogolang-N.N.N-windows-x64.exe` or
  `bogolang-N.N.N-linux-x64.run`. The newest version of this system wins.
- The file is downloaded, its SHA-256 sum is compared, and a file that
  does not match is removed and never started.
- `bogo upgrade` asks before it starts the installer. On Windows the
  installer opens its own window and the command ends. On Linux the
  installer takes the terminal.
- `bogo upgrade --check` only looks: exit code 1 when a newer version is
  published. Any Bogolang may look; only one put in place by its
  installer upgrades.
- **What the sum does not do.** It comes from the same place as the file.
  It guards against a broken download, not against a release that was
  itself replaced. That needs a signature, which 60.9 point 12 left out
  of the first version.
- The starter repeats about forty lines of `upgrade.py`, because it must
  run before Bogolang exists on the PC. A test fails when the two stop
  reading a release the same way.

### 66.3 The installers

Built on 2026-11-21 from the state of this section, each with its own
proof ("nothing from outside was used") passed at the end of the build.

| | File | Size |
|---|---|---|
| Windows | `bogolang-0.1.0-windows-x64.exe` | 51 MB |
| Linux | `bogolang-0.1.0-linux-x64.run` | 70 MB |

Each carries 13 examples, 22 pages and `editors/bogolang-0.1.0.vsix`.
They were built before the address of the releases is known, so they
must be built once more after Bernard gives it.

### 66.4 Trials of the Linux installer in two clean containers

As an ordinary user, with no network, every run on saved answers.

| Step | Debian 13 (glibc 2.41) | Rocky Linux 9.4 (glibc 2.34) |
|---|---|---|
| Install | Passed | **Failed at first:** the system has no `tar` and no `xz`. Passed with stand-ins for the two |
| `bogo version`, the carried folders | Passed | Passed |
| Three examples on saved answers | Passed | Passed |
| `bogo test`, `bogo doc`, `bogo check --json --stdin` | Passed | Passed |
| `bogo vscode` with no VS Code | Says so | Says so |
| `bogo upgrade --check` | Says it does not know the address yet | The same |
| `bogo pack`, and the packed file run | Passed | Passed |
| `bogo uninstall` | Passed; the folder `.bogolang` of the home stays, as the page says | The same |

**Found: the Linux installer needs `tar` and `xz` on the system.** The
installer is unpacked by a small shell program in front of it, before
any file of Bogolang exists, and that program calls the two tools. A
full Linux has both. A bare Red Hat family system (a container image, a
minimal install) may lack `tar`. This is a limit of "runs on its own
resources" that was not known. It is Bernard's decision what to do (66.7).

The stand-ins were two lines of Python each, placed in the container for
the trial only. They prove that Bogolang itself runs on the older C
library of the Red Hat family; they do not prove the installer on a
normal Red Hat system, which has the real tools.

The built Windows layout was tried on the PC from its folder, not through
the installer: version, two examples on saved answers, `check --json
--stdin`, `doc`, `upgrade --check`, and `bogo vscode`, which found the
carried file and handed it to VS Code.

### 66.5 A mistake made during this part, and what it showed

Three example runs were typed as `bogo run FILE --replay saved`, with the
options after the file. Bogolang gives every word after the file to the
program, so `--replay` and `--dry` were not applied and the runs were
live. They tried only document addresses (192.0.2.x, 198.51.100.x,
203.0.113.x); nothing answered and nothing was changed.

The same wrong order stood in the contract given for the VS Code
extension, so its command "Run this file on saved answers" would have run
live. It was corrected before anyone used it, a test now holds the order,
and the corrected file is the one in the installers.

What it showed: an engineer can make the same mistake, and nothing warns
him. A guard is proposed in 66.7.

### 66.6 Checks

| Check | Windows | Linux VM |
|---|---|---|
| Strict type check, 57 files | Clean | |
| Full suite on the commit of part 3 | 9986 passed, 66 files | 9985 passed, 1 skipped (needs Node) |
| `tests/test_upgrade.py` (new) | 23 passed | in the run below |
| Full suite on the state of this section | not run again in full; the files this part touches pass (command 14, examples 40, pages 87, editor 16, upgrade 23) | 10008 passed in 67 files, 1 skipped (needs Node) |

### 66.7 Open points for Bernard

1. **A guard on `bogo run`.** When a word after the file is one of
   bogo's own options (`--replay`, `--dry`, `--record`, `--save-replay`,
   `--yes`), stop before anything runs and say to put it before the
   file. A program that really wants such a word can receive it after
   `--`.
2. **`tar` and `xz` for the Linux installer.** Either state the two tools
   as a requirement in the install page, or also pack the installer with
   gzip (which every system has) so that only `tar` is needed, at the
   cost of a larger file.
3. **The examples and `bogo fmt`.** All 13 examples "would be tidied":
   the formatter breaks their lines at 88 characters, they are written to
   120. Either tidy them, or leave them.
4. Still his own acts: the repository and its first commit, the address
   of the releases, the upload to PyPI, the second PC with the list of
   `docs/check-an-installation.md`, a look at the extension in VS Code.

## 67. Three decisions on the open points of 66.7 (2026-11-21)

Approved by Bernard on 2026-11-21 ("1-2 Yes, 3. state them 4. tidy them
5. keep it"). Part 4 was committed on the same word.

### 67.1 The guard on `bogo run`

`bogo run` takes its options before the file; every word after the file
is for the program. When one of bogo's own options stands after the file
(`--replay`, `--save-replay`, `--record`, `--record-file`, `--yes`,
`--dry`, also in the form `--replay=FOLDER`), bogo stops before the check
and before anything runs, with exit code 2. The message says to put the
option before the file. The short form `bogo FILE.bogo` is guarded the
same way.

- A program that takes such a word for itself gets it after `--`:
  `bogo run tool.bogo -- --dry`. The `--` itself is not given to the
  program.
- One thing changes for an existing program: a program that was given
  the word `--` received it before; now it does not.
- Other words that start with dashes, such as `-v` or `--verbose`, pass
  to the program as before.

### 67.2 `tar` and `xz`

They are stated as a requirement of the Linux installer in
`docs/install.md`, with the command that adds them on each family. The
installer itself is not changed. Its message on a system without them is
the one of the unpacking program in front of it ("xz: command not
found"), not a sentence of ours: that program runs before any file of
Bogolang exists, and changing it means changing the packing tool.

### 67.3 The examples

All 13 are tidied with `bogo fmt`. A test keeps them so.

### 67.4 The Red Hat family container

Container 124 on the lab node stays for later trials. It holds two
stand-ins for `tar` and `xz` under `/usr/bin`, placed for the trial of
66.4; a trial of the installer's own message must remove them first.

### 67.5 Checks

`tests/test_run_guard.py`: 11 tests. Nine forms of a late option, each in
the long and the short form of the command, run nothing: the test
program writes a file when it runs, and the file is not there.

## 68. Bogolang as a complete language, on top of Python (2026-11-21)

Bernard, 2026-11-21: "I want the bogolang to remain constructed on top of
python. Complete the rest above to make it a complete language." He
approved the five points put to him ("1-5 Yes").

### 68.1 What Bogolang is, in words

Bogolang is a programming language for network and telecommunications
engineers, built on Python. It is a language and not a framework: a
`.bogo` file is not Python (Python cannot read `192.0.2.1`, `20Mbps` or
`change on d:`), it has rules Python has not, and it has its own tools.
It stays built on Python: a `.bogo` program becomes Python text, is
checked, and runs on the Python engine Bogolang carries. Every Python
package keeps working. This does not change.

The public wording, for the front page, the PyPI starter and the
extension: "a programming language for network and telecommunications
engineers, built on Python". Not "a new language from scratch", not "a
framework".

### 68.2 What was missing, and what is built now

| A language has | Built now |
|---|---|
| A written definition | `docs/language-reference.md`: the one page that says what a Bogolang program is. Source text, the edition line, the literals with their grammar, the statements with their grammar and meaning, the structure of a program, the type rules, the rules of the units, what is Python as it is, how a program is checked and run, and the promise of the editions |
| A test set that defines it | The folder `conformance`: small `.bogo` programs, each tied to a section of the reference, each with what must happen (it passes the check, it is refused at a given line, it prints a given text). One test runs them all. They are written from the reference, not from the code |
| Messages of its own | The messages of the type check are said in Bogolang's words for the mistakes engineers make most, and every type in a message carries its Bogolang name (`IP`, not `bogolang.net.IP`). A message the translation does not know still passes through: nothing is hidden |

Where the reference and the code disagree, it is a fault of one of them,
and each case is put to Bernard.

### 68.3 The reference is the authority, with two limits said in it

- The reference defines what Bogolang adds and what it forbids. For
  everything else it says "as Python 3.15", and names the Python
  reference. It does not repeat Python.
- It says plainly what the first version does not read: a literal inside
  the braces of an f-string, and the places where a statement word is
  found by its position in the line.

### 68.4 After version 0.1.0

Recorded as work for later, not started. Bernard, 2026-11-21: "the
parser will be implemented for version 0.1.1".

- **Its own parser, for version 0.1.1.** Read a `.bogo` file into Bogolang's own syntax
  tree, then write the Python text from it. It removes the limits of
  68.3, gives each mistake its exact place, and stays on top of Python.
- **A language server**, which needs that parser: completion of names,
  the type under the mouse, go to definition.

## 69. The language made complete: what was built and what it found (2026-11-21)

Built to 68. Bernard on the same day: its own parser is for version
0.1.1 (68.4).

### 69.1 What was built

| Piece | Where | Size |
|---|---|---|
| The language reference | `docs/language-reference.md` | 13 sections of numbered rules. Written by the main session from the reader, the statement code and the class rule of 56 |
| The conformance set | `conformance`, run by `tests/test_conformance.py` | 275 programs, each tied to rule numbers, written by an agent from the reference alone |
| Messages of its own | `bogolang/checker.py`, `tests/test_messages.py` | 22 kinds of mistake of the type check said in Bogolang's words; 35 tests |
| The wording of 68.1 | The front page, the starter, the extension, both package descriptions | |

How a conformance case is written: comment lines at its top give the
rule, one line in plain words, and what must happen (it passes the
check; an error at a line; a warning; the exact output of a run; an
error raised). One test checks that every rule a case names exists, and
that every rule of sections 3 to 8 has a case. Its page `conformance/
README.md` gives the format.

### 69.2 The messages

- Measured first: 70 wrong programs, with what the type checker said for
  each. Then each frequent kind got its own sentence and, where there is
  something to say, what to write. Examples: "this value is a str, but
  the variable is declared as IP", "ping() wants a Duration for timeout,
  got a number with no unit" with "Write the unit, for example 2s.",
  "PingResult has no .recieved" with "Did you mean .received?".
- Every type in every message shows its Bogolang name.
- Nothing is hidden. A message the translation does not know passes
  through. A test builds the same programs with and without the
  translation and compares line, column, level and count: they are the
  same.
- Left as the type checker writes them: messages about the type of a
  function given as a value, and rare ones.

### 69.3 What the conformance set found in the reference

Thirteen cases failed because the reference said more, or less, than is
true. The reference was corrected in eleven places and the cases now
state the corrected rules:

| Rule | It said | True, and now said |
|---|---|---|
| 4.1.1 | a number of an address has one to three digits | with no leading zero: `192.0.2.01` is an error |
| 4.2.3 | only words of Python are left to Python | also Python's number forms: `0x1F`, `2.5e3`, `3j` |
| 5.1.2 | every statement at the top gets one message | an `on` block gets its own |
| 6.2 | every method states every type | `self` and `cls` take none; `__init__` may leave out `-> None` |
| 6.3 | a later value of another type is an error | but an `int` into a `float`, as in Python |
| 6.8 | each type can be made from a text | a quantity is made from a number and its unit |
| 7.2 | any quantity times a number | not a `Power`; and `-X` was missing from the table |
| 7.3 | values of different types are never equal | true of quantities and addresses; `1 == 1.0` is as in Python |
| 9.3 | an own class named as a literal type forbids the literal | only a class at the top of the file |
| 10.5 | every word after the file goes to the program | not an option of bogo (67), now rule 10.6 |

### 69.4 What it found in the code

1. **A fault in the guard of 67, corrected.** `bogo run FILE -- --dry`
   was refused when `--` stood right after the file: the reader of
   options drops a `--` in that place before the guard sees it. The
   words after the first `--` are now set aside before the options are
   read. Two more tests.
2. **Open, for Bernard: a result of an `Untyped` object with no written
   type passes the check.** With `t: Untyped = lib.make()`, the line
   `n = t.count()` is accepted and `n` is unchecked from then on. Rules
   6.4 and 6.6 say such a result gets its type on its line. Either the
   check refuses the line, or the rule says that such a variable is
   itself `Untyped`.
3. **Open, for Bernard: the Python built-in `type` used as a value is
   refused** ("the type of this value is unknown"), as in
   `isinstance(Rate, type)`. A false alarm of the unknown-type rule.

The two open cases stay in the set, marked, and the runner expects them
to fail. The day one passes, the runner fails, so the mark is removed.

### 69.5 Found by the messages work, not changed

- An import of a package that does not exist passes the check and fails
  only when the program runs. The check is run with missing packages
  ignored, so that a package with no type information can be used.
- `==` between two different kinds passes the check (it is `False` when
  it runs). The reference says so in 7.3.

### 69.6 Not done, by decision

The own parser (version 0.1.1) and the language server after it (68.4).
Until then the limits of section 13 of the reference stand.

## 70. Three rules of the check, from the open points of 69 (2026-11-21)

Approved by Bernard on 2026-11-21 ("1-4 Yes"). The work of 68 and 69 was
committed on the same word.

### 70.1 A result of an `Untyped` object gets its type on its line

After `t: Untyped = lib.make()`, the line `n = t.count()` is an error:

```
error: this result has no type yet
    It comes from an Untyped object. Give it its type on this line, for example:
        n: int = ...
    To leave it unchecked on purpose, declare it:  n: Untyped = ...
```

- Accepted: `n: int = t.count()` (tested when the program runs, 4.2);
  `k: Untyped = t.rows()` (unchecked on purpose, and listed by `bogo
  check` for review); a call whose result is not kept, `t.close()`;
  `for row in t:` and `with t.open() as f:`,
  where the name cannot carry a type on that line.
- `row` and `f` of those two forms are `Untyped` themselves, so
  `v = row["a"]` is the same error. The same holds with `where` and
  `parallel` in the header of the `for`.
- The rule also reads `a, *rest = t.pair()` and `if (w := t.count()):`.
- Left to the type check: an assignment to a name that has a type
  already, written (`total: int = 0`) or from an earlier value
  (`total = 0`). The type check refuses the line with its own message,
  since an `Untyped` result is not an `int`.
- What counts as an `Untyped` object: a variable or an input declared
  `Untyped` in the same method; the target of a `for` or `with` over
  one; a field declared `Untyped`, or a method that gives back
  `Untyped`, of a class of the same file, reached as `Class.name` or
  `self.name`. A field of the same name in another class is not one.
- **Limit, said in the reference (13.6):** the rule finds these by their
  names, not by their types. An `Untyped` object reached another way,
  such as an item of a list of them or a result of a function of another
  file, is not seen, and its result still passes.

### 70.2 The built-in `type` as a value

`isinstance(x, type)`, `k = type` and the like are accepted. Before, the
name `type` used as a value got "the type of this value is unknown". The
value is known: it is the built-in itself.

### 70.3 An import of a package that is not installed

```
error: the package requests is not installed
    Add it to the project with:  bogo add requests
    The package may have another name than requests: see its own page.
```

- It is an error at the line of the import, before the program runs.
  Outside a project the help says that a single file uses the packages
  Bogolang carries, and to make a project.
- Looked for in the environment the program will run in: the one of the
  project, or Bogolang's own for a single file.
- Not an error: a module of Python itself; a `.bogo` or `.py` file, or a
  folder, beside the program or at the top of the project; an import
  inside a `try` whose `except` catches `ImportError`,
  `ModuleNotFoundError` or `Exception`, also written `except*` (the
  program deals with it itself); an import under `if TYPE_CHECKING:`,
  which never runs; an import that starts with a dot.
- Only the first part of the name is looked for: `import a.b` asks for
  `a`. A part that is missing inside an installed package is found when
  the program runs.

### 70.4 What the independent tests found

One agent wrote 25 tests from this section alone. Five failed, all
corrected:

1. **A false alarm, the serious one.** A file with one field
   `name: Untyped` got the error on every `y = something.name`, whatever
   `something` was, also a path of Python. The field names of all
   classes were kept in one set. Now a field counts only through its own
   class or through `self` inside it.
2. `for row in t where ...:` did not make `row` an `Untyped` name: the
   reader rewrites that header, and the rule did not look inside.
3. `except* ImportError` was not read as catching the failure.
4. `first, *rest = t.pair()` and `(w := t.count())` passed.
5. `total = 0` then `total = t.count()` got this rule's message, whose
   help told the engineer to declare the name a second time. It is now
   left to the type check, as a written type is.

### 70.5 Found by the full run on Linux, after the commit

The missing-package rule looked in the wrong place on Linux for a project
with its own environment. There the Python of an environment is a link
to the engine; the code followed the link, took the two for the same
program, and looked in the engine's packages. A package installed in the
engine and not in the project passed. One test of 70.4 showed it, on
Linux only: on Windows the Python of an environment is a file of its
own. The two are now compared as written. After the correction the 25
tests pass on Linux.

## 71. The address of the releases (2026-11-22)

Given by Bernard on 2026-11-22:

```
https://bogolang.org/downloads/latest
```

- No slash at the end. It is the value of `RELEASES` in
  `bogolang/upgrade.py` and in `starter/bogolang_starter.py`, and the
  form a user gives in `BOGO_RELEASES` for a copy of his own.
- This closes the open line of 60.5 and 66: the address is the project's
  own site, not a release page of a repository.
- What the address must serve, over https: the file `SHA256SUMS` and the
  installers it names, `bogolang-N.N.N-windows-x64.exe` and
  `bogolang-N.N.N-linux-x64.run`. `bogo upgrade` and `bogolang-install`
  read nothing else there.
- A test checks that the two files hold the same address, that it starts
  with `https://` and that it has no slash at the end. No test contacts
  it: the tests that fetch a release give their own address on
  127.0.0.1.
- The installers carry this line, so they are built after it.

## 72. The site follows the repository (2026-11-22)

Approved by Bernard on 2026-11-22 ("1-6 Yes"). The site of the project,
`https://bogolang.org`, is a project of its own, outside this repository.
This section says how the two stay in step.

### 72.1 The rule

This repository is the only source. The site holds no fact of its own
that the repository can give. The flow has one direction: repository,
then the copy in the site's project, then the live site.

### 72.2 What the site takes

| What | From |
|---|---|
| The pages | `docs/*.md`, but for `README.md`, `decisions.md` and `releasing.md`, which are for the makers |
| The examples | `examples/NAME/NAME.bogo` and its `README.md` |
| The licence | `LICENSE` |
| The version and the engine | the line that `bogo version` prints |
| The program outputs of the home page | a run of each example on its saved answers, with `--replay` and `--dry`, as `tests/test_examples.py` runs it |
| The installers and their sums | the folder that `tools/make_release.py` made, uploaded by the owner |

### 72.3 How it is kept

- The site's copy command takes a commit, never work in progress: it
  refuses a repository with changes that are not committed. It records
  the commit, its date and a sum of every copied file.
- The live site says which commit it holds, at `/source.json`.
- One command of the site's project compares the three states and lists
  what is behind: pages that differ, French pages older than their
  English page, and the release offered against the version here.
- The site's own test fails when a sentence of the site names another
  version, engine or number of examples than the copy.
- The site is put online on the owner's word each time, never by itself.

### 72.4 What it asks of the work here

- A report on a commit that touches `docs`, `examples`, `LICENSE` or the
  version says whether the site is behind, and asks whether to refresh
  it.
- A release is not done until the site offers its installers and the
  sums there are the lines of `SHA256SUMS` (`docs/releasing.md`).

### 72.5 Found while building it

Two of the four program outputs of the site's home page were shortened
by hand. The site keeps them short, and its test now checks that every
line shown starts a line of the real output.

## 73. After 0.1.0: the version numbers and the plan (2026-11-22)

Approved by Bernard on 2026-11-22 ("1. two days a week, 2. yes to all").
The public form is the page `docs/roadmap.md`. This section holds what
was decided.

### 73.1 What a version number means

| Number that changes | Meaning |
|---|---|
| The third | The same language, made more exact: a limit lifted, a fault corrected, a clearer message. No new built-in command |
| The second | New things: commands, platforms, tools, systems |
| The first, 1.0.0 | Proven on real equipment for its core; edition 2027 frozen |
| The edition | The only place where a meaning may change |

In every case a program that worked keeps working (the rule of 1). So a
check that would refuse a program that ran before comes first as a
warning, and becomes an error only in a later edition.

### 73.2 The versions, in this order

| Version | Subject | Holds |
|---|---|---|
| 0.1.1 | The parser (68.4) | the limits 13.1 to 13.4 of the reference lifted; exact places in messages; the syntax of Python 3.15 compared in full; independent tests of `bogo pack` and of the own-resources code; a trial on a real Red Hat family system |
| 0.1.2 | The check made exact | `Untyped` found by its type (limit 13.6); a warning on `==` between two different units; the last messages in Bogolang's words (13.5) |
| 0.2.0 | The editor and the release | the language server; other editors through it; a signed release that `bogo upgrade` verifies; `bogo pack` on fuller projects; the size of the Linux installation; then the Marketplace |
| 0.3.0 | Devices, first part | ASA, IPv6 and object groups in the access-list test, and where a list is applied; VRF in `snapshot` and `routes`; a finer record of a change; device warnings noticed; strict host keys |
| 0.4.0 | Devices, second part | NETCONF; listeners on IPv6, TCP syslog, version 3 traps, sFlow; the drawing of the topology; a mail left as a draft |
| 0.5.0 | More systems | signing; ARM; macOS; Linux not built on the GNU C library |
| 1.0.0 | Proven | no code: `docs/not-proven.md` holds only stated limits |
| After | | more makers; the second edition and `bogo fix` |

The editor comes before the devices: it stands on the parser alone and
needs no equipment.

### 73.3 The comparison of two different units

`==` between two different units is `False` today, with no message
(69.5). In 0.1.2 it gives a warning. It becomes an error only in the
second edition, because a program that holds it runs today.

### 73.4 The proofs on real equipment

They do not wait for 1.0.0. A proof comes before the version that
changes the code it tries: `watch` at a keyboard before 0.2.0; a program
on a device, the jump host, a parallel loop and `revert_after` before
0.3.0; a device sending syslog, traps and NetFlow before 0.4.0; the
others when their equipment is at hand. Each needs Bernard's word and a
device he names. The devices of the first proofs are not named yet.

### 73.5 Timing

Estimates, at two project days a week (Bernard's number), with a quarter
of each version kept for what goes wrong. They are not taken from the
week of 16 to 22 November 2026, which was not a normal week.

| Version | Project days | Release planned |
|---|---|---|
| 0.1.1 | 20 | 5 March 2027 |
| 0.1.2 | 8 | 2 April 2027 |
| 0.2.0 | 30 | 16 July 2027 |
| 0.3.0 | 25 | 15 October 2027 |
| 0.4.0 | 25 | 28 January 2028 |
| 0.5.0 | 30 | 12 May 2028 |
| 1.0.0 | the proofs | 30 June 2028 |

A version is not released on its date when one of its checks is not
passed: the date moves, the check does not. When a date moves, the ones
after it move by the same number of days.

### 73.6 What every version passes

The design here first, approved. Independent tests of the risky parts.
The full suite on Windows and Linux, the conformance set, the type
check. The reference and the pages corrected. The steps of
`docs/releasing.md`. The site (72). `bogo upgrade` from the version
before, on both systems.

## 74. The accuracy check of 0.1.0: what it found and what changes (2026-11-23)

Approved by Bernard on 2026-11-23 ("1-6 go ahead"). The pages and the
code of 0.1.0 were compared, part by part, by readers who did not write
them. The type check, the checked pages, the conformance set and the
examples all passed. The comparison found five faults of the code and
about forty faults of the pages. This section is the contract of the
five code changes and of three decisions. The pages are corrected to
say what the code does.

### 74.1 A session refuses `>` where it may write a file

Found: `show running-config > bootflash:x.txt` passed the read-only
guard. The guard looked only for `| redirect`, `| tee` and `| append`.
On NX-OS, and on several other makers, `>` and `>>` after a command
write its answer to a file on the device.

The rule:

- On `ios`, `iosxe`, `asa` and `aireos` the sign `>` is a plain sign, as
  before. Those systems write a file only through the pipes already
  refused, and a pattern such as `| include ->` must keep working.
- On every other platform but `junos`, that is `nxos` and each
  `netmiko:NAME`, a `>` that stands outside a double-quoted string is
  refused with a `PermissionError`. `>>` is the same case.
- A `>` inside a double-quoted string is accepted: `| grep "a>b"`.
- On those platforms a command with a `>` and a quoted string that is
  never closed is refused.
- A backslash before a quote protects nothing. The device may read it
  as an escape or as a plain sign, so the command is read both ways and
  is refused when a `>` stands outside the quotes in either reading:
  `| grep "a\">b"` is refused. (Asked by the independent tests, which
  found the contract silent here.)
- `junos` keeps its own rule (30.2), which is not changed.

The message: `'COMMAND' was refused: on PLATFORM a '>' can write a file
on the device, and a session is read-only. To search for the sign
itself, put the pattern in double quotes.`

Not proven: NX-OS was never met for real (`docs/not-proven.md`). The
rule is written from the maker's documents.

### 74.2 A stopped change says what became of the rollback

Found: when a change was stopped from outside after its lines went in
(Ctrl+C, or an error raised by the program's own code inside the
block), the rollback lines were sent, but the sentence that says so was
built and thrown away. The engineer never read "THE ROLLBACK COULD NOT
BE SENT" in the one case where it matters most.

The rule: in each place where a change is undone because of a stop, the
message of the `ChangeError` is written on the error output, one line,
before the stop goes on. On Junos the "nothing was applied" sentence of
a stop before the commit is written the same way. The stop itself is
not replaced: a `KeyboardInterrupt` stays a `KeyboardInterrupt`, so a
program that catches `ChangeError` in a loop over devices is still
stopped by Ctrl+C. No `ChangeError` is raised in this case, and
`docs/changes.md` is corrected to say so.

### 74.3 `Power` refuses in Bogolang's words

Found: the reference gave `-X` and `X / X` "for every quantity". A
level in dBm is a logarithm: its negation, its product by a number and
the division of two levels mean nothing. `Power` had no such methods,
so a run outside the check gave Python's own words. `Gain / Gain` is
refused too, by an earlier decision.

The rule:

- The reference says: `-X` for every quantity but `Power`; `X / X` for
  every quantity but `Gain` and `Power`.
- Where no check runs, `Power * number`, `number * Power`,
  `Power / anything` and `-Power` raise a `TypeError` of the form the
  other types use: `cannot use * between Power and int`,
  `cannot use / between Power and Power`, `cannot use - on Power`.
- The check refuses the same lines as before, and for `-Power` it now
  gives the words `cannot use - on Power`. The refusing methods are
  hidden from the type check, so that it keeps refusing.

### 74.4 `webhook` under `--replay` behaves as `mail`

Found: under `--replay`, `webhook` posted nothing, printed nothing and
wrote a run-record line marked as done.

The rule: under `--replay`, `webhook` prints `REPLAY: webhook NAME.
Nothing is sent.` and then the text, and writes no line in the run
record. A line of the run record is a post that really left.

### 74.5 The reference page

- The summary of a module is its first paragraph, not its first line.
  Three summaries were cut in the middle of a sentence.
- A class whose values are plain fields lists them, after its
  signature. `PingResult`, `Hop`, `Flow`, `Alert`, `Trap` and
  `ListenCount` showed none of the fields a program reads.

### 74.6 The name on PyPI (decision)

The name `bogolang` on PyPI is the starter's (60.5). The package of this
repository is installed from its source or carried by the installer,
and is never uploaded: it gets the classifier `Private :: Do Not
Upload`, which PyPI refuses.

### 74.7 The short zone names (decision)

`UTC`, `GMT`, `WAT`, `CET`, `CAT`, `SAST` and `EAT` stay, because a
program that works must keep working. They are fixed offsets with no
summer time, and the pages now say so and list them. A place with
summer time is written by its name in the zone database
(`Region/City`). The examples in the messages and in the text of
`now()` use `UTC` and a `Region/City` name.

### 74.8 The history page (decision)

`docs/decisions.md` opens with a note that it is history and where the
present truth is. The owner is called "the owner" in it, and the two
examples that named a carrier name none.

### 74.9 Left for a decision, not changed here

Each of these is a behaviour, not a sentence. The pages now say what
the code does; a change of the behaviour waits for the owner's word.

- `snmp_get` on a missing OID raises `LookupError` live and
  `RuntimeError` under `--replay`.
- An event whose block raised an error is in no count of `listen`.
- `logs()` and RESTCONF do not read `platforms.py`.
- A wrong prefix length on a bare address is reported as a wrong
  interface address.
- A minus sign that opens a continuation line inside brackets is read
  as a sign, not as a subtraction.
- A wrong option of `ping` on a host given by name is refused after the
  name is looked up.
- No literal exists for an IPv6 interface address.
- `only between` with the same start and end is never open.
- The example `address_plan` cuts a private `/16`: no range kept for
  documents is that large in IPv4.
- The message of `scan` says "larger than a /22" for an IPv6 subnet
  too.

Settled in 75: the neighbour answer that cannot be read (75.2), the
unknown platform word of `inventory_api` (75.3), and the Junos session
lost while `commit confirmed` is sent (75.1).

Settled in 76 (note of 2026-11-23): the wrong prefix length on a bare
address now has a message of its own (76.23 D.2), and the minus that
opens a continuation line inside brackets is a subtraction when a value
stands before it (76.8, 76.18 point 8).

### 74.10 Notes of the build

- Independent tests of 74.1 and 74.2 were written from this section
  before the code was read: 237 and 28 cases. They found the contract
  silent on an escaped quote, and the code open there. The rule of the
  backslash in 74.1 came from them.
- For `Power / Power` the check says `cannot use / with a Power on the
  left` and the run says `cannot use / between Power and Power`. Both
  refuse. The type check underneath does not name the right side, so
  equal words would need more than a change of message. The page says
  "in the same form".
- `requires-python` of the repository's package stays `>=3.11`. No code
  installs the package into another engine, but a project may still
  choose another engine (40.6), which shares the source. Raising it is
  the owner's decision.
- Rule 10.2 of the reference (exit code 2) has no conformance case: the
  runner always expects 0 or 1. Eight cases were added for 4.2.4, 7.2,
  10.4.1 and 10.6.
- The Windows branch of the system ping command was removed: on Windows
  Bogolang always sends its own probes (58), so it could not run.
- A fault of the work itself: while a quoted message was checked, a
  `scan` of `2001:db8::/118` was run. It is a range kept for documents
  and routes nowhere, but it was a trial that left this machine, which
  the rule forbids.

## 75. Three behaviours of 74.9, and the exit code in the conformance runner (2026-11-23)

Named by Bernard on 2026-11-23 ("6. Yes", "5. follow your
recommendation"). The exact rules below are shown to him before their
commit. One line guides all three: a program that worked keeps its
result, and what was silent or false is now said.

### 75.1 Junos: a session lost while the commit is sent

Found (74.9): when the session fails while `commit confirmed` is being
sent, the error said "Nothing was applied: the draft was emptied". The
commit may have been made: the answer was lost, not the command.

The rule: from the moment `commit confirmed` is sent until its answer
is read, a failure of the session, or a stop from outside, gives this
sentence and no other:

`The change on NAME is not confirmed: the session failed while the
commit was sent (WHY). The device may have made the commit. It was not
confirmed, so the device takes it back by itself within N minute(s).
Check the device.`

- It is a `ChangeError` with `rolled_back` false, raised for a failure
  of the session, and written on the error output for a stop from
  outside (74.2). For a stop the sentence opens `... is not confirmed:
  the program was stopped while the commit was sent (KeyboardInterrupt).`
  and goes on the same.
- The line of the run record for the commit is marked as failed.
- Leaving the configuration mode is still tried. A second failure there
  does not hide the sentence.
- An answer that came back without `commit complete` is not this case:
  the device answered, and "the device did not complete the commit"
  stays.
- A failure before `commit confirmed` is sent keeps "Nothing was
  applied".

### 75.2 A neighbour answer that cannot be read

Found (74.9): an answer of CDP or LLDP that the reader could not read
gave an empty list with no word, as a protocol that is off does.

The rule, for the platforms read as text (Junos already refuses an
answer it cannot read):

- A protocol that the device says is off gives no neighbours and no
  word, as before.
- An answer that cannot be read gives no neighbours, as before, and one
  line on the error output: `neighbors(): the CDP answer of NAME could
  not be read. It gives no neighbours.` (or `LLDP`).
- "Cannot be read" is one of two things, and nothing is guessed beyond
  them. The reader raised an error. Or the reader gave no entry and the
  answer holds what an answer with entries holds (`Device ID` for CDP,
  `Chassis id` for LLDP) or a line of refusal from the device (a line
  that opens with `%`). The second was added when the independent tests
  found that the CDP reader never raises: it gives no entry for any
  text, so a release that words its answer differently looked like a
  device with no neighbour.
- An empty answer, or one that only counts no entries, is "no
  neighbours", with no word.
- `neighbors()` raises nothing new.
- In `topology()`, a device from which no answer could be read, and
  none said the protocol was off, goes to `.failed` with the reason
  `the neighbour answers could not be read`. A device with one readable
  answer keeps its links.

### 75.3 A platform word that `inventory_api` does not know

Found (74.9): a file read by `inventory()` keeps an unknown platform
word, and a session then refuses it. `inventory_api` turned it into
`ios` with no word.

The rule: the result is unchanged, because inventories that work today
rest on it. `inventory_api` writes one line on the error output for
each call that met such words: `inventory_api: N device(s) have a
platform word that is not known (WORD, WORD ...). They are taken as
ios; the word is kept in api_platform.` At most five words are named,
then `...`. Making this a refusal is left for an edition.

### 75.4 The exit code in the conformance runner

Rule 10.2 of the reference says `bogo check` exits with 2 when the
check could not be made. The runner expected 0 or 1 always. A case may
now carry `# expect: exit N`: the runner then expects that exit code of
`bogo check` and nothing else of its output but what the other `expect`
lines ask. If no case file can bring the check to exit 2 by its own
text, rule 10.2 is tested in `tests` instead, and `conformance/README.md`
says where.

As built (note of 2026-11-23): no case file can bring `bogo check` to
exit 2, since the runner always hands it a file that is there. So no
case carries an exit line, the runner reads none, and the fallback was
taken: rule 10.2 is tested by `test_check_missing_file` and
`test_check_exit_2_when_the_check_could_not_be_made` in
`tests/test_cli.py`, as `conformance/README.md` says.

## 76. The parser of Bogolang: the design (2026-11-23)

Approved by Bernard on 2026-11-23 ("3. yes to all"), after he named
the work the same day ("should be part of 0.1.1 including parser. start
also the work for parser"). No code of the parser was written before
the approval. It is step 1 of
0.1.1 in the plan (73.2): the grammar from the reference, the shape of
the tree, and how a place in the file is kept through to the message.
The corrections of 74 and 75 go out in 0.1.1 with it.

### 76.1 What stays and what changes

Stays (68.1): a `.bogo` program becomes Python text, is checked by the
same rules and by mypy, and runs on the engine Bogolang carries. Line N
of the file is line N of what runs (reference 2.4). Only public
interfaces of Python are used.

Changes: today the Python text is made by rewriting the file line by
line, with patterns over the text (`reader.py`, the text side of
`statements.py`). Four passes each guess where a string, a comment or a
statement stands. The limits 13.1 to 13.4 and 13.7 of the reference,
the columns that are not exact, and three silent faults found on
2026-11-23 (76.9) all come from that. The parser reads the file once
into a tree, and the Python text is written from the tree.

### 76.2 Two ways, and the one proposed

Way B, a grammar of our own for all of Python 3.15: every expression
and statement of Python read by Bogolang's own rules. It gives one tree
for everything. It is about two hundred rules to write and to prove, it
must be done again for each new Python, and each difference from Python
would refuse a program Python accepts, against reference 1.3. It does
not fit the 20 days of 0.1.1, and it gives up what the first design
kept (section 2): a new Python brings its syntax with little work.

Way A, proposed: Bogolang reads what is Bogolang's, exactly, and Python
reads what is Python's.

- Bogolang owns: the tokens, the lines and blocks, the classes and
  methods, every statement of section 8 of the reference, every literal
  of section 4, and the place of each of them.
- A Python expression, and a Python statement that Bogolang does not
  define, is kept in the tree as a leaf: its tokens and their places,
  with the Bogolang literals inside it as nodes. Python's own parser
  reads it after the Python text is written, as today.

The tree is Bogolang's own (68.4). What it does not do is cut a Python
expression into nodes of its own: for that the public `ast` of Python
is used, through the map of 76.6. The language server of 0.2.0 gets
from the tree the outline, the statements, the literals with their
kinds and every place. If it later needs more inside expressions, a
reader of expressions can be added under the same tree without a
change of this design.

### 76.3 The tokens

Observed on 2026-11-23, on the carried engine (Python 3.15.2): the
public tokenizer of Python (`tokenize`) reads every literal form of
Bogolang as a run of tokens that touch, with no space between them.
`20Mbps` is the number `20` and the name `Mbps`; `192.0.2.0/24` is
`192.0`, `.2`, `.0`, `/`, `24`; `Gi0/1` is a name, `/`, a number; a MAC
is six pairs with colons; `ip"..."` is the name `ip` and a string. It
read all 299 programs of the conformance set and of the examples. It
also reads the inside of an f-string and of a template string as
tokens, with the format part kept apart, and it gives the logical
lines and the indentation.

So the lexer of Bogolang is Python's tokenizer, and above it a joiner:

- The joiner turns a run of touching tokens that has the form of a
  literal of section 4 into one Bogolang token, with its kind and its
  place. Strings and comments can no longer be taken for code, nor code
  for a string: the tokenizer knows which is which.
- The sign rule (4.2.4) is decided by the token before: a minus is a
  sign when no value stands before it in the same logical line.
- One form is known to stop the tokenizer: a pair such as `0b`
  at the start of a number, as in a MAC `0b:11:22:33:44:55`. Rule: when
  the tokenizer stops at a place where a literal of section 4 stands,
  that literal is set aside under a name of the same length, and the
  reading goes on. The places do not move.

A caution, stated plainly: Python's documents do not promise what the
tokenizer does with text that is not Python, and a Bogolang literal is
not Python. What it does is observed, on one version. Three guards:

1. The engine is carried, private and fixed: the behaviour changes only
   when Bogolang moves to a new engine.
2. A proof test feeds every literal form and every program of the
   conformance set to the tokenizer. It runs in the suite, and before
   any engine is accepted.
3. The set-aside rule above works for any literal, not only the known
   form. If a later tokenizer refused more forms, they would be read
   that way, more slowly and with the same result.

### 76.4 The tree

The parser reads the tokens into:

- `File`: the edition line, the imports, the classes, and what stands
  at the top that should not (reference 5).
- `Class` and `Method`, with their decorators and their place.
- One node for each statement of section 8 (`retry`, `every`, `wait
  until`, `only between`, the `for` with `where` and `parallel`,
  `change` with its sections and lines, `rule`, `on`, `watch`, `alert
  when`), with its header parts and its body.
- `PyBlock`: a compound statement of Python (`if`, `for`, `while`,
  `try`, `with`, `match`, `def`, `class` and their clauses): its header
  as a leaf, its body as statements. Bogolang must read these, since a
  Bogolang statement may stand inside them.
- `PyLine`: any other Python statement, as a leaf.
- `Literal`, inside a leaf or a header: kind, text, value.

Every node holds its first and last token, so its start and end, over
several lines when it has several.

A statement word is a statement only where a statement may start: the
first token of a logical line. Inside a string, a comment, a bracket
or a continued line it is never one.

### 76.5 The Python text

The writer goes over the tree and writes each token on the line it
came from. A literal is written as its constructor, a statement of
section 8 as the helper call it has today.

For every program that today's reader reads rightly, the text written
must be the same, sign for sign, as today's. This is the proof P3 of
76.11, and it is what lets the rules of the
check, the run and `bogo fmt` stay as they are: they read that text.
The differences allowed are the faults of 76.9 and nothing else, each
listed with its case.

### 76.6 The places

The writer keeps, for every token it writes, where it came from. A
message from Python or from mypy at a line and column of the written
text is carried back to the token, and so to the exact place in the
file, with its end. A place may span lines: `Diag` and the output of
`bogo check --json` gain an end line; a reader of the old fields is not
disturbed. Columns are counted in characters everywhere; the byte
counts of `ast` are converted with the written line, not estimated.
The carets of a run-time error use the same map.

### 76.7 The mistakes

- A mistake in what Bogolang owns (a statement header, a literal, the
  class rule) is found by the parser, said in Bogolang's words, at its
  exact place. The parser goes on at the next logical line, so one
  check can show several of them.
- A mistake inside a Python leaf is found by Python's parser, as today,
  in Python's words after "this is not valid syntax:", and placed
  through the map. Still the first one only. Words of Bogolang's own
  for these are for 0.1.2 (13.5).

### 76.8 The limits lifted in 0.1.1

| Limit | With the parser |
|---|---|
| 13.1 a literal in the braces of an f-string | Read. The first colon outside brackets opens the format part, as in Python, so a literal that holds a colon (a MAC) is written in brackets there. Rule 2.3 is rewritten |
| 13.2 a header on one line | A header may be continued as any Python line: inside brackets, or with a line continuation |
| 13.3 `where` only in a `for` statement | Also in a comprehension, where it means `if`. `parallel` there is refused in Bogolang's words |
| 13.4 a name read after a parallel loop | A warning in this edition, an error in the next (12, 73.1): a program that ran must keep running |
| 13.7 a minus that opens a line inside brackets | A subtraction when a value stands before it, by the sign rule of 76.3. Case `l61` then follows the rule. For decision: 76.11 |
| 74.9 a wrong prefix length | Said as what it is |

No working program changes its reading by this. What has the form of a
literal inside the braces is not Python today, but for a MAC: its
colons are read by Python as the format part, and they still are.

### 76.9 Three faults of today that the parser removes

Found by trial on 2026-11-23. Each is a difference allowed in 76.5.

1. A `change` or `rule` header written inside a text of several lines
   is rewritten, and the text is changed with no word.
2. A statement header continued on a second line: the second line is
   taken for a statement of its own.
3. An f-string that holds a quote inside its braces is cut there, and
   what follows is read as code.

### 76.10 The other tools

- `bogo fmt` keeps Black and its guarantee (40.4). Its marks are set
  from the tree in place of the reader's private passes.
- `bogo shell` uses the same parser with loose lines allowed. It keeps
  its rule of the bare command.
- The colours of the VS Code extension stay a grammar of their own in
  0.1.1. The language server replaces it in 0.2.0.
- The parser gives one public interface to these and to the language
  server: the tree of a text, the written Python with its map, and the
  place of a written position. `reader.py` and the text side of
  `statements.py` are removed when the proofs pass.

### 76.11 The proofs and the order of work

Proofs, each run before the step that rests on it:

- P1, the tokens: every literal form, every hex pair in every place of
  a MAC, and the conformance set, through the tokenizer and the joiner.
- P2, the blocks: the 2 238 files of the engine's standard library are
  read into the tree and written back. The text must be the same, and
  the body of every compound statement must be the lines that Python's
  own `ast` gives. It proves the reading of lines and blocks against
  Python on real code.
- P3, the same text: the written Python against today's reader on the
  examples, the conformance set, the checked blocks of the pages and
  the trial programs.
- Independent tests of the joiner and of the statement headers, written
  from the reference before the code is read.

Order, each part shown before the next: (1) the lexer and P1; (2) the
tree, the blocks and P2; (3) the writer, the map and P3; (4) the parser
takes the place of the reader, the full suite unchanged; (5) the limits
of 76.8, each with its rule and its cases; (6) the places, in the
messages, the JSON and the run; (7) the syntax of Python 3.15 compared
in full.

Decided, all eight as proposed:

1. Way A (76.2).
2. Python's tokenizer as the lexer, with the three guards (76.3).
3. 13.7, the minus, lifted in 0.1.1, with case `l61` following the new
   rule.
4. 13.4 as a warning now and an error in the next edition.
5. The f-string rule of 76.8.
6. Several mistakes of Bogolang's own shown by one check (76.7).
7. An `ip"..."` literal with a prefix length and host bits read as an
   interface address, as the bare IPv4 form is (13.8). It adds a form
   to the language, which a third-number version should not: proposed
   for 0.2.0.
8. Part (1), the lexer and P1, started on approval.

### 76.12 Part 1: the lexer, its exact contract

Written on 2026-11-23, after the approval, for the builders and for the
writers of the independent tests.

Found while writing it, and a correction of 76.3: the lines under
`apply` and `rollback` of a change block are device text (reference
8.8.3). They are not Python and not Bogolang, and may hold anything: a
quote or a bracket that is never closed, a sign Python does not know.
The 299 programs were read by the tokenizer because their device lines
happened to be mild. The lexer never gives device text to the
tokenizer.

The module is `bogolang/lexer.py`. It imports nothing of `reader.py` or
`statements.py`.

`lex(text, fstrings=False, line=1, col=0)` gives a `Lexed`: its
`tokens`, a list, and its `errors`, a list. It raises nothing for a
mistake of the text. `line` and `col` are where the text starts in its
file, for a piece of a line read by itself (an expression inside device
text).

A `Token` has: `kind`, `text`, `line`, `col`, `end_line`, `end_col`,
`type` and `python`. Lines count from 1, columns from 0, in characters.

- `kind` is `literal`, `device`, or the name Python's tokenizer gives,
  in small letters (`name`, `number`, `string`, `op`, `newline`, `nl`,
  `indent`, `dedent`, `comment`, `fstring_start` and the others).
- For a literal, `type` is the name of its type (`IP`, `Net`, `IfAddr`,
  `MAC`, `Intf`, `VlanSet`, `ClockTime`, `Rate` and the other
  quantities) and `python` is the Python text it is written as, sign
  for sign what today's reader writes for it. For any other token
  `type` is empty and `python` is the text.

An entry of `errors` has `message`, `line`, `col`, `end_col`. A literal
that has the form and is wrong (4.1.3, 4.2.3, 4.2.5, 4.3.3) is one
entry, with the message today's reader gives for it, and its tokens
stay as Python's.

The rules:

1. The tokens are those of `tokenize.generate_tokens` on the text, but
   for what the rules below join or set aside.
2. A literal is made only of tokens that touch: each ends where the
   next starts, on one line. Its forms and its edges are those of
   sections 4.1, 4.2 and 4.3 of the reference.
3. The sign (4.2.4, with 13.7 lifted): a minus in front of a quantity
   belongs to the literal when the token before it in the same logical
   line is none, an operator that is not a closing bracket, or a word
   of Python that is not a value. After a value (a name, a number, a
   text, a literal, a closing bracket, `None`, `True`, `False`) it is a
   subtraction. Comments and line ends inside brackets are passed over
   when looking back.
4. Nothing is joined inside a text or a comment. Between the start and
   the end of an f-string or a template string nothing is joined when
   `fstrings` is false; when it is true, literals are joined in the
   braces and never in the format part.
5. Device text: a logical line that starts with the names `change` and
   `on` and ends with a colon opens a change block. Inside it, a line
   that is only `apply:` or `rollback:` opens a section. The lines
   after it that are indented deeper than that line, blank lines among
   them, are device text, up to the first line that is not. Each device
   line that is not blank is one token of kind `device`: its text is
   the line without its indentation and its line end. `change` and
   `apply` are statement words only as the first token of a logical
   line: inside a text or a bracket they open nothing.
6. When the tokenizer stops at a place where a literal of section 4
   stands, the literal is set aside under a name of the same length and
   the reading is done again. When it stops elsewhere, one entry of
   `errors` says so in the words the check uses today for a text that
   is not valid syntax, and the tokens read so far are given.
7. Where the reference does not settle a case, the reading of today's
   reader is the rule, and the case is written down for the reference.

The differences from today's reader that are allowed, and no other:
the minus of rule 3 at the start of a line inside brackets; a change or
rule header inside a text, which is now left alone; an f-string with a
quote inside its braces, which is now one f-string.

The proofs of part 1 (P1):

- The forms: every form and every example of section 4, every unit.
- The pairs: each of the 256 hex pairs in each of the six places of a
  MAC is read as a MAC.
- The same reading: on every program of the conformance set, of the
  examples and of the checked blocks of the pages, each literal the
  lexer finds, its place and its Python text, is what today's reader
  finds, and each wrong literal has the same message at the same
  place. The count of programs compared is reported, and each program
  left out is named with its reason.
- Python as it is: on every Python file of `bogolang` and `tests`, the
  lexer finds no literal and no error, and its tokens are the
  tokenizer's. Each place where it does not is reported: it is a place
  where Bogolang reads otherwise than Python.

### 76.13 Part 1 as built, and the rulings it asked for

Built on 2026-11-23: `bogolang/lexer.py`, 290 lines, with
`tests/test_lexer.py` (73 tests) and `tests/test_lexer_proof.py` (the
proofs P1). Independent tests, written from 76.12 and the reference
before the code was read: `tests/test_lexer_independent.py`, 372 tests.

The proofs:

- The forms: every form and example of section 4, all 37 units.
- The pairs: 256 pairs, small and capital letters, in each of the six
  places: 3 072 MACs, each read as one MAC.
- The same reading: 384 programs, 383 compared (285 of the conformance
  set, the 13 examples, 85 blocks of the pages): 827 literals and 75
  device lines. One left out: the case of an unknown edition, where the
  reader stops at the edition line.
- Python as it is: the 136 Python files of `bogolang` and `tests`, with
  `fstrings` off and on: no literal, no error, every token the
  tokenizer's.

The rulings, each asked by the independent tests or by the proofs:

1. The sign may stand apart from the number by spaces on the same
   line: `x = - 3dB` is one literal, as today. It is the one exception
   to "tokens that touch". Split apart, `- 3dBm` on a `Power` would be
   a refused line (74.3), and a program that works keeps working. A
   minus on the line before is never taken.
2. A number of four digits is not the form of an address (4.1.1): no
   literal and no word from the lexer, as today. A message of its own
   belongs to part 6.
3. A section header may carry a comment: `apply:  # note`. Today's
   reader does not take it, and reads the device lines as Python.
4. A brace inside the format part of an f-string opens an expression
   again, so a literal there is read when `fstrings` is on. Only the
   text of the format part is never read.
5. `...` is a value: a minus after it is a subtraction, as in Python
   and as today. `None`, `True` and `False` are values too; today's
   reader takes a minus after them for a sign.
6. The end column of a token is not part of it. The `col` given to
   `lex` moves the places of the first line only. A byte order mark is
   taken off by the caller.
7. `0o` is not a pair of a MAC (the letter is not a hex digit); 76.3
   named it by mistake. The pair that stops the tokenizer is `0b`.
8. Device text is found by reading the tokens up to its section, then
   it is set aside and the text is read again. So it does pass through
   the tokenizer once, but no token and no error of it is kept. 76.12
   said "never"; this is what is meant.

The differences from today's reader, now six, each with a test:

- the three of 76.12;
- a prefix word in capital letters before a text, `IP"192.0.2.1"`:
  the reader took the quote for code and rewrote the address inside
  the text. The lexer reads nothing inside a text. The line is refused
  either way (case `l47`);
- a minus after `None`, `True` or `False` (ruling 5);
- a minus after a line continuation: the same logical line, so the
  token before it decides.

Carried to the next parts:

- A mistake has no hint yet ("Did you mean 5kbps?"). Part 2 adds the
  field.
- A text with the look of a MAC and seven pairs, or a pair of one
  digit, is read as today: one pair as a quantity (`4d`, four days) and
  the others as unknown units. It is wrong and it is the same as
  today. Part 6 gives it one message of its own.
- The cutting of `{...}` in a device line, the checks on device lines
  (a line to the left of its section, a lone brace) and the marking of
  which tokens open a change block are the parser's, in part 2.
- The trial programs were not in P1. Linux: not run yet.

### 76.14 Part 2: the tree, its exact contract

Approved to start by Bernard on 2026-11-23 ("1-5 yes"). Written for the
builders and for the writers of the independent tests.

The module is `bogolang/tree.py` (the nodes) and `bogolang/parser.py`
(the reading). They import the lexer, and nothing of `reader.py` or
`statements.py`.

`parse(text, name="", shell=False)` gives a `File`. It raises nothing
for a mistake of the text: mistakes are in `File.errors`, in the order
of the file, and the reading goes on at the next logical line.

The nodes. Every node holds `first` and `last`, the places of its first
and last token in `File.tokens`, and from them `line`, `col`,
`end_line`, `end_col`.

- `File`: `tokens`, `errors`, `edition` (the token of the edition line,
  or none), `body` (the statements at the top).
- `PyLine`: one logical line that Bogolang does not define. A leaf.
- `PyBlock`: one clause of a compound statement of Python: `keyword`
  (`if`, `elif`, `else`, `for`, `while`, `try`, `except`, `finally`,
  `with`, `match`, `case`, `def`, `class`, with `async` kept in the
  header), `header` (a leaf: the tokens from the keyword to the colon),
  `body` (the statements), `name` for `def` and `class`, `decorators`
  (the `PyLine`s of the `@` lines above it). A clause that follows
  another (`else` after `if`) is its own `PyBlock`, next in the body.
  A body written on the header's own line is read as statements too.
- `Statement`: one statement of section 8 of the reference: `kind`
  (`for`, `wait`, `retry`, `every`, `only`, `watch`, `alert`, `change`,
  `rule`, `on`), `parts` (the parts of its header by name, each a leaf,
  with the names the reference uses in its forms: `where`, `parallel`,
  `timeout`, `revert_after` and the others) and `body`.
- `Section`, in a `change`: `name` (`apply`, `rollback`, `verify`) and
  `lines`. A device line is a `DeviceLine`: its `pieces`, each a text
  or a leaf for an expression in braces (8.8.3). A line of `verify` is
  a `PyLine`.
- A leaf (`Span`) holds `first` and `last`. The literals in it are its
  tokens of kind `literal`.

The rules:

1. A statement starts at the first token of a logical line, and
   nowhere else. The words of section 8 are statement words only
   there, and only in the forms of section 8. `for` is Python's unless
   its header holds `where` or `parallel` outside brackets.
2. A compound statement of Python is a logical line whose first token
   is one of the keywords above (`match` and `case` as Python reads
   them: soft words) and whose header ends at a colon that stands
   outside brackets and is not the colon of a `lambda`. Its body is
   the indented block after it, or the rest of the line.
3. Everything else is a `PyLine`. Bogolang does not judge it: Python's
   parser does, later.
4. The mistakes of what Bogolang owns are found here, each with the
   message, the line and the hint that the check gives today for it: a
   header of section 8 that has not its form, the rules of a change
   block (8.8.1, 8.8.2), of a rule (8.9.1), of `on` (8.10.3), the
   edition line (3), and what may stand at the top of a file and in the
   body of a class (5.1, 5.2). The lexer's `Mistake` gains a `hint`.
5. With `shell=True`, loose lines may stand at the top (5.1 does not
   apply), and nothing else changes.
6. Every token of the file is in exactly one leaf or is a token of
   structure (a line end, an indent, a comment, the colon and the
   words of a header). Written out in order they give the text back.
7. Where the reference does not settle a case, the reading of today's
   `statements.py` and `checker.py` is the rule, and the case is
   written down.

The differences from today that are allowed: a header continued over
lines is one header (13.2); a statement word inside a text or a bracket
is not a statement; and the six of 76.13.

The proofs of part 2 (P2):

- Python as it is: each of the 2 238 files of the engine's standard
  library, and each Python file of `bogolang` and `tests`, is parsed.
  No error, no `Statement`. Every compound statement that Python's own
  `ast` finds is a `PyBlock` with the same keyword, the same first line
  and the same body lines; every other statement of `ast` lies in a
  `PyLine`. The tokens written out give the text back.
- The same reading: on the conformance set, the examples and the
  checked blocks of the pages, the lines that hold a statement of
  section 8, and their kinds, are those today's `statements.py` finds;
  and every mistake today's reader, statements and class rule report is
  reported with the same message at the same line.
- The proof is shown able to fail: one rule forced wrong must give
  mismatches.
- Independent tests of the statement headers and of the block reading,
  written from sections 3, 5 and 8 of the reference and this contract
  before the code is read.

### 76.15 Part 2 as built, and the rulings it asked for

Built on 2026-11-23: `bogolang/tree.py` (117 lines) and
`bogolang/parser.py` (747 lines, more than half of it the header forms
of section 8, carried over from today's code), with
`tests/test_parser.py` (40 tests) and `tests/test_parser_proof.py` (the
proofs P2). Independent tests, written from 76.14 and the reference
before the code was read: `tests/test_parser_independent.py`, 322
tests. The lexer's `Mistake` gained `hint` and `level`.

A correction of 76.11 and 76.14: "2 238 files of the standard library"
was a wrong count, mine. It took in the packages installed beside the
library. The library of the engine on the development PC holds 758
Python files, and it carries no test folder. The proof reads all of
them, and asks for at least 600.

The proofs:

- Python as it is: 758 of 758 files of the library and 141 of 141 of
  `bogolang` and `tests`. Every compound statement that `ast` finds is
  a block of the tree with the same keyword, first line and body; no
  error, no statement of Bogolang; the text is given back. About 40
  seconds.
- The same reading: 286 conformance cases, 13 examples and 85 blocks of
  the pages, none left out. The mistakes (message, line, hint) and the
  statements (line, kind) are today's: 300 mistakes and 131 statements
  compared. One difference, allowed: the case of a header continued
  over two lines.
- Able to fail: a colon rule forced wrong gives mismatches on the
  parser's own file; `wait` forced to be Python's gives them on the
  conformance set.

Found by the proof on the library: Python's tokenizer gives a doubled
brace of an f-string as one brace, at a place that does not fit its
text. The writer of part 3 must write it twice again.

The rulings:

1. A device line is cut in the tokens of the file: each text is a
   token of kind `device`, as written, with doubled braces kept; each
   brace is a token; the tokens of each expression stand between its
   braces, at their true places. A piece of a `DeviceLine` is the place
   of a text token or a leaf. So every token of a file has one place,
   device text included.
2. Rule 6 always holds: a header with a mistake keeps all its tokens,
   as a `PyLine`, beside its mistake.
3. `File.edition` is the leaf of the edition line, from the word to its
   last token. It is not in the body. The list of the known editions
   is the hint of the mistake.
4. A change block whose body does not open with a section is a change
   block and gets the mistake of a thing that is not a section. Today
   the reader does not see such a block and Python refuses its header.
   The seventh difference allowed.
5. A statement or a call is decided on the whole logical line: a line
   that opens with a statement word and has the form of its statement,
   with its colon, is the statement, with or without a bracket after
   the word, on one line or more. `retry(3)` with no colon is Python's.
   So `retry (3) every 5s:` and `every (5min):` are statements; today
   Python refuses them. The eighth difference allowed.
6. A mistake has a level, error or warning. A change with no `verify`
   and a file with no edition are warnings, as today.
7. A line, a header and a statement end at their last token before the
   line end. A block ends at the last token of its body, never at the
   dedent. A leaf is a range of tokens: a comment or a line end inside
   the range belongs to it.
8. The header of a block runs from its keyword, or from `async`, to the
   token before its colon. The keyword of `async def` is `def`.
9. A body on the header's line is one `PyLine`.

Read as today, and now written down: a comment line among the sections
of a change is a mistake; a comment line or a deeper `rollback:` inside
`apply` is device text; in the body of a class `x += 1` and `import os`
are mistakes and `a, b = 1, 2` is allowed; a missing section is placed
on the header of the change, a section written twice on its own line; a
`for` with `where` may be followed by `else`; `on` may stand at the top
in the shell.

Open, for the owner:

- In the shell, today no rule of the class body is run. The tree runs
  it, by rule 5 of 76.14 ("nothing else changes"). Which is wanted is
  decided in part 4, when the shell moves to the parser.
- A line of `verify` that starts to the left of its first line gets the
  tokenizer's words, not today's.

Left to the later parts, though the tree could decide them: a `break`
or `return` in a parallel loop, a change inside `retry`, an `alert`
outside `every` or with no `per`. They stay in the check until part 4.

What part 3 needs that is not there: the tree keeps no source text
(the spaces between tokens, the line continuations, the text of an
expression kept for a message); the doubled braces; the extra
indentation of a device line; a place for the colon and the comment of
a statement header; the map itself.

### 76.16 Part 3: the writer and the map, its exact contract

Approved to start by Bernard on 2026-11-23 ("1. yes"). Written for the
builders and for the writers of the independent tests.

The module is `bogolang/writer.py`. It imports the tree and the lexer,
and nothing of `reader.py` or `statements.py`. `File` gains `text`, the
source as it was given to `parse`.

`write(file)` gives a `Written`: its `text`, the Python text, and
`place(line, col)`, the map. It raises nothing for a mistake of the
program.

The rules of the text:

1. The written text has the lines of the source, one for one. What
   comes of source line N stands on line N.
2. A token of Python is copied as it is, with the spaces before it as
   in the source. So a file of plain Python is written back sign for
   sign: its line continuations, its tabs, the spaces at the end of a
   line. Only the line end of Windows is written as the plain one, as
   today.
3. A literal is written as its `python`.
4. The edition line is written as an empty line, as today.
5. A statement of section 8 is written as the helper form it has
   today, sign for sign. When its header runs over several lines of the
   source, the written form runs over the same lines, each copied token
   on its own line.
6. A device line is written as today's line of the change helper, with
   its doubled braces made single and its extra indentation kept as
   today keeps it.
7. The doubled braces of an f-string are written doubled.
8. A file with mistakes is written too: a line with a mistake is
   written as its tokens are. The check does not run such a file.
9. Where this is silent, the text today's reader writes is the rule.
   The differences allowed are the eight of 76.13 and 76.15, each with
   the text it now gives stated in a test; literals in the braces of an
   f-string stay off until part 5.

The rules of the map. `place(line, col)` takes a place in the written
text (line from 1, column from 0, in characters) and gives a `Place` in
the source: `line`, `col`, `end_line`, `end_col`.

1. In a copied token: the same character of the source, and the end of
   that token.
2. In what a literal was written as: the whole literal.
3. In what a statement was written as and is no copied token: the
   header of the statement, from its word to its colon.
4. In what a device line was written as: the piece it came from, or the
   whole device line.
5. In the space between: the token before it on the line, or the start
   of the line.
6. It answers for every line of the text and every column; a column
   past the end of a line gives the end of that line. The place it
   gives is always on source line N for written line N, or on the lines
   of the statement that line belongs to.

The proofs of part 3 (P3):

- Python as it is: every Python file of the engine's library, of
  `bogolang` and of `tests` is written back sign for sign, and the map
  gives each token its own place.
- The same text: on every program of the conformance set, the
  examples and the checked blocks of the pages that today's reader
  reads without a mistake, the written text is today's, sign for sign.
  A folder of more programs may be given by the name `BOGO_EXTRA_PROGRAMS`
  in the environment; its programs are compared the same way. The
  counts are reported, and each program left out is named with its
  reason.
- The same places: on every line that today's reader did not rewrite
  as a whole, the map gives for each column the column today's map
  gives.
- Able to fail: one rule forced wrong must give mismatches.
- Independent tests of the writer and of the map, written from this
  contract and the reference before the code is read.

### 76.17 Part 3 as built, and the rulings it asked for

Built on 2026-11-23: `bogolang/writer.py` (362 lines), with
`tests/test_writer.py` (18 tests) and `tests/test_writer_proof.py` (the
proofs P3). Independent tests, written from 76.16 and the reference
before the code was read: `tests/test_writer_independent.py`, 405
tests. `File` gained `text`.

How it writes: the text between what must be replaced is copied from
the source, not from the tokens. So plain Python comes back sign for
sign by its making, and the doubled braces of an f-string never arise
as a question. The helper forms of the statements are a table.

The proofs:

- Python as it is: 758 of 758 files of the library, 147 of 147 of
  `bogolang` and `tests`, written back sign for sign, each token mapped
  to its own place.
- The same text: 286 conformance cases, of which 251 compared and 35
  left out because today's reader refuses them, each named; the 13
  examples; 85 blocks of the pages. No difference but four lines of
  three cases, all allowed and each asserted with its new text: the
  capital prefix, the minus that opens a line inside brackets, the
  header over two lines.
- The same places: every column of every line today's reader did not
  rewrite as a whole: 4 965 lines, 124 380 columns.
- The trial programs, given through `BOGO_EXTRA_PROGRAMS`: 190 of 192
  compared (two refused by today's reader), no difference, 156 737
  columns.
- Able to fail: a form forced wrong, a place moved by one column.

The rulings:

1. A space, an indentation or a line continuation copied from the
   source maps to itself, the same character, as today's map does.
   Rule 5 of the map in 76.16 ("the token before it") holds only for
   space the writer puts in.
2. The place of a quantity after a subtraction. In `a - 3dB` today's
   map points every column of the quantity at the minus, because
   today's reader holds the minus in its rewrite. The new map points at
   the quantity. It is more exact and it is kept: 230 columns of the
   conformance set differ by this and by nothing else, and the proof
   counts them under their own name.
3. A header that has no colon (`wait`, `watch`) ends at its last token.
4. The comment of an edition line goes with the line, as today.
5. A line that holds a right literal and a wrong one: the right one is
   written as its constructor, the wrong one is copied. Such a file is
   never run.

A fault of part 2, found by the independent tests of part 3 and
corrected: the header of a `rule` continued over lines was not read as
one header. No program of the proofs of part 2 had one. Two tests were
added.

Copied from today's text on purpose, though odd: two spaces before the
comment of a header whatever the source had; the comment after a test
of a rule or of `verify` is dropped; a comment line of `verify` deeper
than the first line becomes an empty test.

What part 4 needs that is not there: an end line in `Diag`; the marks
`bogo fmt` takes from the tree; the rule of the bare command of the
shell; something in place of the reader's set of lines rewritten as a
whole, which the check reads to show a whole line; the open ruling on
the shell of 76.15. What calls today's reader and must move: the check
(six places), `bogo fmt` (nine), the shell (three), and two names of
the editions in `project.py`.

### 76.18 Part 4: the parser takes the place of the reader, its exact contract

Approved to start by Bernard on 2026-11-23 ("2. yes"). This is the
first part that changes what a program of a user goes through. Its
rule is one line: nothing a user sees changes, but for the differences
already allowed, and each of those is named.

What is done:

1. `bogolang/reader.py` is written again as a thin front on `parse` and
   `write`. It keeps its public names and what they give (`Source`,
   `read_source`, `source_of`, `read`, `EDITIONS`, `NEWEST`), so the
   check, the run and the tests go on calling them. It raises the same
   `BogoError`, with the same mistakes: message, hint, level, line,
   column and end column.
2. A `Source` gives the written text, the edition, the warnings, the
   lines that were rewritten as a whole (as today's `coarse`), and a
   function for the column of a place, which stands for today's
   `edits` and `source_col`. The check uses it in place of them.
3. Only the mistakes today's reader and statements report are raised
   by the front. The mistakes the tree also finds (the top of a file,
   the body of a class, the place of `on`) stay with the check, where
   they are found today, so nothing is said twice. A mistake of the
   tree says where it comes from, so the front can choose.
4. The places stay as coarse as today on a line rewritten as a whole.
   Exact places on those lines are part 6.
5. `bogo fmt` takes its marks from the tree and no longer from the
   private passes of the reader. Black and the guarantee of 40.4 are
   not touched.
6. `bogo shell` reads its lines with `parse(shell=True)` and `write`.
   It keeps its rule of the bare command and refuses `change` as today.
   Whether it runs the rule of the class body waits for the owner
   (76.15); until then it runs none, as today.
7. `bogolang/statements.py` is removed, and nothing in `bogolang` reads
   the old passes. The reader, the statements, `fmt` and the shell of
   0.1.0 are kept, unchanged but for their imports, in `tests` as
   `oracle_reader.py`, `oracle_statements.py`, `oracle_fmt.py` and
   `oracle_shell.py`. The proofs of parts 1 to 4 compare against them.
   They are no part of what is installed. (Note of 2026-11-23: these
   copies are the front as it was just before the parser, that is 0.1.0
   with the corrections of 74. `oracle_statements.py` differs from the
   0.1.0 of the installers by the zone name of 74.7 in two lines. See
   76.20 for what was changed in them.)
8. With the parser in place, three limits are lifted in fact, as
   decided in 76.8 and 76.13: a header over several lines (13.2), the
   minus that opens a line inside brackets (13.7), and the three faults
   of 76.9. The reference is corrected in the same step (2.3 for the
   text taken for code, 4.2.4, the opening of section 8, 13.2, 13.7),
   the pages that name these limits too, the case `l61` follows the new
   rule, and new cases are written for each lifted limit and each
   allowed difference that a program can show. A case is never adapted
   to pass: `l61` changes because its rule changed, by decision.
   Literals in the braces of an f-string (13.1), `where` in a
   comprehension (13.3) and the name read after a parallel loop (13.4)
   stay for part 5.

The proofs of part 4 (P4), written by another hand than the builder's,
against the kept copies of 0.1.0:

- The same front: on every program of the conformance set, the
  examples, the checked blocks of the pages and the folder named by
  `BOGO_EXTRA_PROGRAMS`: the new `source_of` gives the same text, the
  same edition, the same warnings and the same set of lines rewritten
  as a whole; or it raises the same mistakes, each with the same
  message, hint, level, line, column and end column, in the same
  order. And for every line and column, the same column of the source.
- The same `fmt`: on every one of those programs, the new `bogo fmt`
  gives the text the old one gives, or refuses where it refuses, with
  the same words.
- The same shell: on every line of the shell tests, and on each line
  of each example taken alone, the new shell writes the Python the old
  one writes, or refuses with the same words.
- Each difference is one of those allowed, named in the proof by its
  case and its reason.
- Able to fail.

And the judges that already exist, unchanged: the type check; the full
suite on Windows and on Linux; the conformance set; the checked pages;
the examples. A test that must change is listed with its reason, and
the only reasons taken are an allowed difference or an import. The
time of a check is measured before and after on the examples.

### 76.19 The shell and the body of a class (decided)

Decided by Bernard on 2026-11-23 ("3. refuse, as you advise"). It
closes the open point of 76.15 and changes point 6 of 76.18.

In `bogo shell`, a class typed or pasted is held to the rule of the
body of a class (reference 5.2), with the words a file gets. Loose
lines at the top stay allowed: that is what the shell is for. The
reason: the shell is where a piece is tried before it goes into a
file, and what it accepts must be what the file accepts. No stored
program is touched by this, since a line of the shell is not one.

It is a difference from the shell of 0.1.0, which ran no such rule,
and it is named as one in the proofs of part 4.

### 76.20 Part 4 as built, and the rulings it asked for

Built on 2026-11-23. `bogolang/reader.py` is a front of 162 lines on
the parser; it was 206 lines, with the 486 of `statements.py`, which is
removed. The check asks the front for a column in three places.
`bogo fmt` takes its marks from the tree. `bogo shell` reads through
the parser. The reader, the statements, `fmt` and the shell of 0.1.0
are kept in `tests` as the judge, with only their import lines changed
(eleven lines in all), and are not installed.

A correction of 2026-11-23: the copies are the front as it was just
before the parser, that is 0.1.0 with the corrections of 74, not 0.1.0
itself. Counted against that commit: 8 import lines were replaced by 9
(3 in the reader, 1 in the statements, 2 in `fmt`, 3 in the shell), and
each file opens with 3 lines of comment that say what it is. Nothing
else differs.

The proofs, written by another hand than the builder's
(`tests/test_front_proof.py`), on 384 programs and on 192 trial
programs:

- The same front: the same text, edition, warnings and lines rewritten
  as a whole, or the same mistakes with the same message, hint, level,
  line, column and end column, in the same order.
- The same columns: every column of every line both write alike. No
  difference.
- The same `fmt`: the same text or the same refusal.
- The same shell: about 2 300 lines.
- No difference on the trial programs. On the conformance set, only
  the differences named below.
- Each proof is shown able to fail against a copy of the old code with
  one thing made wrong.

The rulings:

1. A difference is forgiven only by an entry of a table, by case and
   by line, with the section that allows it and with the reading the
   new code gives there, which the proof checks. An entry that
   forgives nothing, or whose reading is not met, fails a test. This
   holds in the four proofs (the lexer, the tree, the writer, the
   front).
2. The front keeps the columns of 0.1.0 everywhere, the quantity after
   a subtraction too. The more exact place of 76.17 is the writer's
   map; the messages take it in part 6.
3. `bogo fmt` on a program that 0.1.0 could not read: 0.1.0 refused it
   with Python's words; the new `fmt` tidies it when the parser reads
   it (a header over lines, the minus inside brackets, a section
   header with a comment), and refuses it in other words of Python's
   when Python still refuses it (the capital prefix).
4. A mistake of the tree says where it comes from: a literal, the
   tokenizer, the edition, a header, a change, a rule, the body of a
   class, the top of a file. The front raises the first kinds, as
   0.1.0 did, and leaves the last two to the check, which finds them
   itself. The shell takes the body of a class too (76.19).
5. The map answers for the lines that exist. The end-of-file token of
   a text with no final line end stands past the last line and has no
   character: the proofs do not ask its place. Found on Linux, where
   the engine's library holds such a file.

In the reference: 2.3 says that a text of several lines and an
f-string with quotes in its braces are never read as Bogolang; 4.2.4
is the sign rule of 76.12 and 76.13; section 8 opens with a header that
may be continued, and gains rule 8.0.4; a section header may carry a
comment (8.8.1); the limits 13.2 and 13.7 are removed, and the others
keep their numbers.

In the conformance set, now 301 cases: `l61` and `f66` follow their
new rules; fifteen cases are added or changed, for a header continued
in brackets and with a line continuation (`retry`, `for ... where`,
`wait until`, `rule`, `change on`), a bracket after the first word, a
section header with a comment, a minus after `None`, a change written
inside a text, an f-string with a quote in its braces.

The time of a check did not change: about 0.85 s on three examples.
The front alone went from about 2 ms to about 3 ms for a file.

What parts 5 and 6 need: an end line in `Diag`; the columns of the
check taken from the writer's map; exact places for the mistakes of a
header and of a literal inside a change or a rule; the stop of the
tokenizer said in Bogolang's words; literals in the braces of an
f-string through the front and `fmt`; `where` in a comprehension; the
warning of 13.4.

### 76.21 Part 5: three limits lifted, its exact contract

Approved to start by Bernard on 2026-11-23 ("3. Yes"). Three limits of
the reference are lifted: 13.1, 13.3 and 13.4. Each gets its rule in
the reference, its conformance cases, and its proof that no program
that works today is read otherwise.

**A. A literal in the braces of an f-string (13.1).**

1. In the braces of an f-string or of a template string, a literal of
   section 4 is read as anywhere an expression may stand: `f"{20Mbps}"`,
   `f"up for {5min + 30s}"`, `f"{192.0.2.1 in lan}"`.
2. The first colon outside brackets opens the format part, as in
   Python. Nothing of the format part is read, but a brace inside it,
   which opens an expression again. So a literal that holds a colon (a
   MAC) is written in brackets there: `f"{(00:1a:2b:3c:4d:5e)}"`.
   Without the brackets it is read as Python reads it today.
3. The literal is written as its constructor inside the braces. This
   needs a Python that takes the quote of the text inside its braces:
   3.12 or newer, which the carried engine is. A project on an older
   engine keeps limit 13.1, and the reference says so.
4. With `=` after the expression (`f"{20Mbps=}"`), Python shows the
   text of the expression as it stands in the written Python, not as
   the engineer wrote it. This stays, as a stated limit.
5. Rule 2.3 of the reference is rewritten: a text and a comment are
   never read as Bogolang; the braces of an f-string are code.
6. No program that works today changes. The proof: with this on, every
   program of the conformance set, the examples, the pages and the
   trial programs is written as before, sign for sign, but for the
   cases written for this rule; and every Python file of the library
   and of the project still comes back sign for sign, with no literal
   found in any f-string.

**B. `where` in a comprehension (13.3).**

1. In a comprehension or a generator expression, `where CONDITION` may
   stand where `if CONDITION` may: after a `for ... in ...` clause. It
   means `if`. `[d.name for d in devices where d.role == "core"]`.
2. It is the word `where` only when it stands right after a value (a
   name, a number, a text, a literal, a closing bracket) inside the
   brackets of a comprehension, after its `in`. Two names side by side
   are not Python, so no program that works holds this form. A
   variable named `where` stays a variable everywhere else.
3. `parallel` in a comprehension is refused in Bogolang's words: a
   comprehension gives a value and its turns cannot run at once.
4. `where` and `if` may both stand, and each may stand more than once,
   as `if` may.
5. `bogo fmt` keeps the word `where` as written.

**C. A name read after a parallel loop (13.4).**

1. The fact (8.1.2): a name given a value in the block of a parallel
   loop belongs to one turn. After the loop it is as it was before the
   loop, or it has no value. The loop's own name (`d` in `for d in ...
   parallel`) is such a name.
2. The check gives a warning, at the place where the name is read:
   when a name is given a value in the block of a parallel loop, and
   is read in the same method on a line after the loop, with no new
   value given to it between the end of the loop and that line. One
   warning for each such name and loop, at its first reading.
3. Certain cases only. A value given through something from outside (a
   list added to, a field set on an object from outside) is not a name
   given a value, and gets no warning. A name declared `global` or
   `nonlocal` in the block gets none either, and the builder says what
   the run does with it.
4. The words say what happened and what to do instead, in the terms of
   the page on the parallel loop (a list from outside, `last_failures`).
5. It is a warning in the present edition and an error in the next one
   (12, 73.1): a program that ran keeps running. The reference says
   both, in 8.1 and in 13.4, which stays as the note of that promise.
6. If one of the examples, a block of the pages or a trial program gets
   this warning, it is a fault of that program, found. It is reported
   and not hidden.

The proofs of part 5 (P5): those of A.6; for B and C the cases of the
conformance set and independent tests written from this contract and
the corrected reference before the code is read; the four older proofs
with their tables, each new case named in them by case and line; the
full suite.

### 76.22 Part 5 as built, and the rulings it asked for

Built on 2026-11-23. Independent tests, written from 76.21 before the
code was read: `tests/test_part5_independent.py`, 173 tests.

A, the braces. The lexer had the reading since part 1; the parser now
asks for it. The proof of A.6:

- Python as it is, read with the braces on: 758 files of the library
  and 153 of the project come back sign for sign, with no literal and
  no `where` found in any of them.
- Each program written with the braces off and with them on: of 321
  conformance cases 10 differ, all written for this rule; of the 13
  examples, the 85 blocks of the pages and the 192 trial programs,
  none differs.

On the carried engine the same quote inside the braces is taken in
every form: the plain f-string, the one of three quotes, the raw one,
the one in single quotes, the template string. An engine older than
3.12 was not tried: there is none here.

B, `where` in a comprehension. Found in one pass over the tokens: for
each open bracket, whether a `for` and then its `in` were seen at that
depth; a name `where` after a value is then written as `if`.
`bogo fmt` writes it as `if` for Black and puts the word back on the
same `if`, counted; if the count changed it refuses. A tidied line may
pass the width by three signs for each `where`.

C, the warning. Its words: `"NAME" is read after the parallel loop of
line N, but the value its block gave it is not kept`, with a hint that
says to make a list before the loop and add to it, and that the next
edition makes it an error. What the run shows, form by form: a name
given a value only in the block has no value after the loop
(`NameError`) for an assignment, an annotated one, the target of a
`for`, `with ... as`, a walrus, an import, a `def`, a `class`,
`except ... as`, a capture of `match`, and the loop's own name; a name
that had a value before the loop keeps that old value, with no word.
A list added to is kept. No example, no block of the pages and no
trial program gets the warning.

The rulings:

1. One level, a warning, for every case in this edition, also for a
   name that has no value after the loop: its reading may stand on a
   branch a program never took.
2. A value given inside the block of a parallel loop is never "a new
   value given" for the method. Two loops that set the same name and
   one reading after them: two warnings there, one for each loop.
3. A reading in the header of a later loop is a reading.
4. Certain cases only. No warning for a reading inside a `lambda` or a
   function written after the loop, for a reading that stands above
   the loop in a loop that comes back, for `del`.
5. A new value given on any line between the loop and the reading, on
   one branch of an `if` too, ends the matter: no warning.
6. `y += 1` after the loop reads the name first: a warning.
7. The rule holds in whatever block the loop stands, a parallel block
   too.
8. `global` in the block is refused by the check, as it names nothing.
   `nonlocal` in the block of a nested function loses no value, and
   gets no warning.
9. The `=` form of an f-string and a template string keep the text of
   the expression as it stands in the written Python. One stated limit
   (13.10 of the reference) for both.
10. A quantity has no format part of its own: `f"{20Mbps:>12}"` stops
    at the run, as a name of that type does. The reference gives the
    form that works, `f"{str(20Mbps):>12}"`.

In the reference: 2.3 rewritten, with 2.3.1 to 2.3.3; 8.1.4 (the
warning), 8.1.5 (`where` in a comprehension), 8.1.6 (`parallel`
refused there); 13.1 and 13.3 removed, 13.4 kept as the note of the
promise, 13.9 (an engine older than 3.12) and 13.10 added. The
conformance set has 321 cases: twenty added, and `a06` follows its new
rule, as `l61` and `f66` did.

Found beside the work, and left for the owner:

- The block `else` of a `for` with `parallel` is dropped at the run,
  with no word.
- `where -3dB` reads the minus as a subtraction, in a comprehension as
  in a `for` header today, since `where` is not a word of Python.

### 76.23 Part 6: the places and the words, its exact contract

Approved to start by Bernard on 2026-11-23 ("1-4 Yes"), with two small
rules decided the same day (A and B below). Part 6 is the last part of
the parser. After it every message stands at its exact place.

**A. The `else` of a parallel loop (decided).** A `for` with `parallel`
that carries an `else` block: the run drops the block, with no word,
in 0.1.0 and today. The check now gives a warning at the word `else`:
the block is not run. The run is not changed, so a program that ran
keeps doing what it did. In the next edition it is an error. The
reference says both (8.1).

**B. A minus that opens a part of a header (decided).** After a word of
a header of section 8 (`where`, `until`, `when`, `timeout`, `every`,
`between`, `for` of `watch` and `alert`, `per`, `revert_after` and the
others), and after `where` in a comprehension, an expression starts.
A minus there is a sign, as at the start of any expression: `for d in
links where -3dB < d.margin:`, `alert when -70dBm > rx:`. Until now it
was read as a subtraction from the word, and on a `Power` the line was
refused. No program that works changes: on a `Gain` the value was the
same, on a `Power` there was no program. Rule 4.2.4 of the reference
says it.

**C. The places.**

1. A mistake has a start and an end, each a line and a column. `Diag`
   gains an end line; for a mistake on one line it is the line. The
   output of `bogo check --json` gains `end_line`; the other fields
   keep their names and meaning. The VS Code extension uses it.
2. The check takes every place from the writer's map, for a message of
   its own rules, of Python's parser and of the type checker, start
   and end. The reader's table of columns and its set of lines
   rewritten as a whole are removed.
3. So on a line that 0.1.0 showed as a whole (a header of section 8, a
   line of a change or of a rule), a message now stands on the
   expression it is about, or on the header from its word to its colon
   when it is about no expression.
4. A mistake of a header and of a literal inside a change or a rule
   stands on its own tokens.
5. The quantity after a subtraction is the place of a message about
   it, not the minus (76.17).
6. In the terminal a mistake is shown as today: its first line, with
   the marks under it from its start to its end, or to the end of that
   line when it goes on.
7. The marks of a run-time error stand under the right characters of
   the file too: the places of the written Python are carried back
   through the map before the program is run.
8. What a place must never do: stand on another line than the mistake,
   run past the end of a line, end before it starts. The text under a
   place is what the message is about.

**D. The words.**

1. A stop of the tokenizer is said in Bogolang's words, with a hint,
   at the place that helps: a text never closed, at its opening quote;
   a bracket never closed, at the bracket; a closing bracket with none
   open or of the wrong kind; an indentation that fits no line above;
   a number Python cannot read (`0o8`). What Python says of it is kept
   after the words when it adds something.
2. Three mistakes get a message of their own in place of a misleading
   one (74.9, 76.13):
   - a prefix length out of range, `192.0.2.0/33`: said as a wrong
     prefix length, not as a wrong interface address;
   - a number of four digits in the form of an address, `192.0.2.1000`:
     said as such;
   - the look of a MAC with another count of pairs than six, or a pair
     of one digit: one mistake on the whole text, in place of one pair
     read as a quantity and the others as unknown units.
3. A mistake inside a leaf of Python is still Python's, after "this is
   not valid syntax:", now at its exact place. Words of Bogolang's own
   for the rest are for 0.1.2 (13.5).
4. A message that changes is a message of a program that was refused
   and is still refused. Its conformance case and its page follow, by
   this decision.

**The proofs of part 6 (P6).**

- The text under the place: for every mistake and warning of every
  program of the conformance set, the examples, the pages and the trial
  programs, the place lies in the file, starts before it ends, and
  stays on the lines of its statement.
- Against 0.1.0: the same mistakes, with the same message, hint and
  level, at the same line, but for the messages changed in D, each
  named. The place is the same as in 0.1.0 on a line 0.1.0 did not
  rewrite, but for the subtraction; on a line it rewrote, the place
  lies inside the line and is the header or an expression of it.
- The four older proofs follow: where they compared a column with
  0.1.0 on such a line, they now ask what is said just above.
- Independent tests, written from this contract before the code is
  read: for each kind of mistake, the text under its place.
- The full suite. A test that pinned a column of 0.1.0 on a rewritten
  line changes, and is listed with the old place and the new.

### 76.24 Part 6 as built, and the rulings it asked for

Built on 2026-11-23, by an Opus agent from 76.23, with independent tests
written by another agent from the contract alone
(`tests/test_part6_independent.py`, 105 tests).

**What the independent tests found before the build ended.** Five faults
of the code committed the same day, all cured by part 6:

1. A place after a letter outside ASCII was wrong: a count of bytes was
   used as a count of characters.
2. A wrong literal inside a rule, a `verify` line or the braces of a
   device line had columns past the end of its line.
3. "wait until needs a timeout" and the message of a wrong indentation
   ended past the end of the line.
4. `wait until True timeout 5s` was refused: `True`, `False` and `None`
   were not counted as values before a word of a header. 0.1.0 has the
   same fault.
5. A note of the type checker about `type: ignore` leaked into a hint.

**As built.**

- A. `parser.py` gives the warning at the word `else`, origin
  "parallel". Observed before the change: the block after a parallel
  loop never ran. The run is untouched.
- B. `lex` takes the places of the minuses that are signs. The parser
  finds them (a minus that is the first token of a part of a header, or
  that follows a comprehension `where`, with a literal after it) and
  reads the text once more.
- C. `Diag.end_line`, `Mistake.end_line`, `end_line` in `--json`.
  `Source.col`, the set of lines rewritten as a whole and the table of
  the written literals are gone: `reader.py` is 97 lines. `Source.place`
  carries a start and an end through the map and keeps every place
  inside its lines and never empty. The check has one helper that turns
  a node into a message. The run carries the places back before it
  compiles (`_exec._home`): it reads the file again for the map, and
  leaves the places alone when the file changed since its check.
- D. The stops of the tokenizer and the three messages, in `lexer.py`.

**The rulings.**

1. *The sign after the first word.* `every -5s + 10s:` and
   `retry -1 ...`: a minus right after the first word of a statement
   is a sign when the line as a whole is the statement. `x = where -
   3dB` and `[y for y in where -3dB]` stay subtractions.
2. *`True`, `False`, `None` are values.* A word of a header after one
   of them is the word (fault 4). It lifts a refusal; no program
   changes.
3. *A mistake about a header as a whole* stands from its word to its
   colon, or to its last token where there is no colon. "no rollback",
   "no apply", "no verify", the order of the sections and "a rule has
   no test" use that place.
4. *The places of the stops.* A text never closed: its opening quote,
   three signs wide for three quotes. A bracket never closed: the
   bracket opened last. A closing bracket with none open, or of the
   wrong kind: that bracket, and the hint names where the other one
   opens. A wrong indentation: the indentation. A number: the whole
   number, and here Python's words are kept in the hint, since they
   name the wrong digit. The check uses these words when the stop is at
   or before the place Python's parser gives; otherwise Python's
   message stays.
5. *The name of a rule that is not a text*, `rule nosuch for d:`, gets
   a message of its own on the name.
6. *mypy's column.* Observed on mypy 2.4.1: on a line with letters
   outside ASCII its column is twice the characters less the bytes. The
   check turns it back; where more than one character fits it takes the
   one where a node starts or ends.
7. *The editor.* VS Code counts UTF-16 units. The extension converts
   (`lib.js`, with its Node tests), and uses `end_line`.
8. *The map, rule 3 of 76.16, changed.* What is written for the header
   of a section, and for a test of a rule or of `verify`, now gives its
   own line. It gave the header of the block, on another line, which
   C.8 forbids. Approved here.
9. *The look of a MAC*: four or more groups of one or two hex digits
   joined by colons, touching no letter, digit, colon or dot, that is
   not a MAC. Slices, dictionaries, annotations, format parts and
   `time"12:30"` were tried and are not caught. Read as Python, the 758
   files of the library give no such mistake; the writer proof now
   checks it.
10. *The older independent tests.* Six tests of
    `tests/test_lexer_independent.py` pinned what D replaces (the
    ruling 2 of 76.13 on four digits, the words "not valid syntax" for
    a stop, the text of the `/33` message). They were changed to D, by
    the main session, not by the builder. Three tests of the part 6
    file had a slip of their own (a helper that looked for a text
    standing in two lines) and were corrected the same way.
11. *The proof of places* accepts a place at 1:1 on an empty first
    line: the edition warning and "no class" of a file that starts
    with an empty line have nothing else to stand on.

**The tests that pinned a place and changed.**

| Test | Old place | New place |
|---|---|---|
| `test_lexer.py`, `x = a - 5xyz` | the minus | `5xyz` (C.5) |
| `test_reader.py`, `where` of a comprehension | `Source.col` | `place()`, same columns |
| `test_lexer.py`, `1192.0.2.1`, `192.0.2.1000`, `00:11:22:33:44` | no mistake | one mistake on the whole text (D.2) |
| `test_lexer.py`, the stops | Python's words | D.1 words and places |
| `test_editor.py` | fields without `end_line` | with it |

**Not done, said plainly.**

- `0x` alone still says that "x" is not a known unit: the lexer reads
  it as a quantity.
- A line continuation at the end of a file keeps Python's words.
- The leak of fault 5 was cured where it showed. The corpus was not
  searched for another note of the type checker that should stay out
  of a hint.
- A run-time error whose failing part is the whole line shows no
  marks: Python leaves them out there.
- The run reads and parses the file once more to have the map. The
  time it adds was not measured.
- During the build a script of the builder emptied `tests/test_lexer.py`
  by accident. It was put back from the commit of part 5, then edited.
  Checked by the main session: against that commit the file differs by
  65 lines added and 9 removed, all of part 6.

### 76.25 The hints searched for words of the type checker (2026-11-23)

Asked by Bernard after part 6 ("3. Now"). Every program file of the
conformance set, of the examples and of the trial folder was checked
with `bogo check --json`: 508 files, 290 messages, 116 distinct lines
of hint. Each line was read. Programs that stand as text inside a test
file are not in the search.

One fault was found, and it is older than the parser. A division that
no kind allows, `10Mbps / 2s`, said "cannot use / between _Div and
Duration", and its hint listed "_Div / Rate gives float". `_Div` is an
inner class of `units.py` that holds the division of eight kinds, and
the type checker names the class where the sign is defined. The check
now reads the kind from the line of the hint that says what the kind
divided by a number gives, and writes it in place of the inner name:
"cannot use / between Rate and Duration". `tests/test_messages.py` has
its test. No other line of hint holds a word of the type checker.

## 77. The cache of lone programs: bounded (2026-11-23)

Approved by Bernard on 2026-11-23 ("1-5 yes").

Found on 2026-11-23, when a Linux run stopped on a full disk. A program
checked outside a project gets a folder under `~/.bogolang/cache`,
named after the folder the program stands in. Each such folder held its
own copy of the cache of the type check, about 7 MB. Nothing removed
one. Measured: 31 GiB in 4 180 folders on the development PC, 8.6 GiB
on the test VM. The tests made most of them, since they check programs
in fresh folders. An engineer who checks programs in many folders gets
the same growth, more slowly.

### 77.1 The rule

- The cache of the type check of lone programs is one folder,
  `~/.bogolang/cache/mypy`, shared by all of them. What it holds for
  the engine's library and for Bogolang's own modules is then worked
  out once for the computer, not once for each folder: the first check
  in a new folder is as quick as the next ones.
- The folder of a lone program keeps only its written Python (`gen`).
- When a check makes a new folder there, the folders not used for 30
  days are removed, and of the others only the 200 used last are kept.
  A folder is "used" at each check of its program.
- A folder of the old layout loses its own type-check cache the next
  time it is used.
- A project is not touched: its cache stays in its own `.bogo` folder.
- A mistake while removing (a file held open by another program) is
  passed over: the check never fails for its cache.

### 77.2 What must be proven before it is trusted

The shared cache rests on how the type checker keeps and trusts its
cache, which is its affair and not ours. So, by test and not from
memory:

- Two lone programs with the same file name in two folders, checked in
  turn, several times: each check gives the mistakes of its own
  program, never the other's.
- A program changed between two checks: the second check sees the
  change.
- Two checks at the same moment on the shared cache: both end, both
  right.
- If one of these fails, the shared cache is not built: each folder
  keeps its own cache and only the removal rule is built. The result
  is reported either way.

### 77.3 The tests

The tests no longer write in the real home: `tests/conftest.py` gives
every test run a Bogolang home of its own, in a temporary folder,
unless a test sets one itself. The page `docs/install.md` says what
`~/.bogolang/cache` holds and that it may be removed at any time.

### 77.4 What the proofs found: a change within one second (2026-11-23)

The three proofs of 77.2 were run before anything was built.

- Two programs with the same file name in two folders: passed.
- Two checks at the same moment: passed.
- A changed program: failed, and not because of sharing. The type
  checker trusts its cache when the path, the size and the whole second
  of the last change of a file are those it kept. So a program changed
  within the same second as its last check, by a change that keeps its
  size (`int` to `str`, one digit), got the old answer: 7 times of 14
  in the trial. The cache of each folder, as 0.1.0 has it, fails the
  same way. An editor that checks while the engineer types can meet it.

So the shared cache was not built in the first pass: only the removal
rule and the home of the tests (77.3).

The rule added: a check must never give the answer of an older text.
The written Python of a program is given a time of last change that
depends on its text, so that a changed text never keeps the second of
the text before; or the type checker is told, by an option of its own,
not to trust the time. Whichever is built, the proof of the changed
program must pass with checks made within one second, on the shared
cache and on a project's own cache. Then the shared cache of 77.1 is
switched on, and the three proofs are run once more.

A correction of 77.1: with the shared cache, the first check of a new
folder is quick only after one check has been made on the computer.
Measured: 5.2 s for the first folder, about 1 s for each folder after.
Without it every new folder took about 6 s.

### 77.5 As built (2026-11-23)

- The change within one second: the type checker has an option whose
  name promises not to trust times. It was tried and it does the
  opposite of what is needed: it skips the time check of the checker's
  own cache files, and still trusts the time of a source. With it the
  proof failed 7 times of 13. It is not used.
- What is built: each file of written Python gets a time of last change
  made from its text (a second between 2001 and 2009, one of 268
  million). A changed text never keeps its second, but by a chance of 1
  in 268 million; a text that did not change keeps it, so the cache
  stays warm. It holds for a lone program and for a project. No cost
  could be measured.
- A second fault, found by the proof of two programs checked at the
  same moment, and only with the shared cache: the type checker keeps
  its messages in its cache, with the path they were made for. The same
  program copied into another folder has the same text, so the cache
  answered with the messages of the first folder, and the check failed.
  Now the line of the built-in names, which Bogolang writes at the top
  of the written Python, ends with a mark made from the path of the
  file. Two files never have the same text, and no line is added.
- The shared cache is on. Measured through the command, in new folders:
  5.7 s for the first folder on the computer, then 1.2 s and 1.7 s. With
  one cache for each folder it was 6.7 s, 5.9 s and 6.4 s. A folder of a
  lone program holds only its written Python; the shared cache is about
  8 MB in all.
- The proofs on the final code: the same file name in two folders, the
  same text in two folders, a change within one second (24 checks, lone
  and project), two checks at once (5 rounds), six programs in six
  folders twice over, two folders with a helper of the same name. All
  pass.
- Not covered: a Python file the engineer writes beside a program keeps
  its own time. A change of it that keeps its size, within one second
  of a check, may still be missed. Bogolang does not change the time of
  the engineer's files.

### 77.6 Two checks at once (2026-11-23)

Found by the Linux run of this work: the proof of two checks at once
passed in one run and failed in the next, on the same code. On Windows
it had passed every time.

The cause, read from the output of the failing check: the type checker
keeps its cache in a database, and two processes that open a new,
empty one at the same moment cannot both do it. One ends with
"database is locked". It happens only on a cold cache: 6 of 16 checks
failed so, and none of 36 on a warm one. It is not a matter of the
shared cache: a new project checked twice at once fails the same way,
3 times of 12, and so does 0.1.0.

A second cause was found while looking, Bogolang's own: every check
empties the folder of its written Python first. Two checks of the same
folder at once remove each other's files. Seen once in 32 on a project
checked four times at once.

The rule: one check at a time for one cache. A check takes a lock for
the whole of its work, not only for the type check: a file beside the
shared cache for a lone program, beside its own cache for a project.
The lock is the system's, so it is let go when the process ends,
however it ends. A second check waits. After 30 seconds of waiting it
goes on with a cache of its own in a temporary folder, removed after:
a check never fails for the lock. Only the standard library is used.

Not covered: a check that goes on after its wait still writes its
Python in the same folder as the check that holds the lock. If that
one is hung on the same folder, the second cause can still show.

Proven: 4 checks at once for 10 rounds on a new home; one project
checked 4 times at once for 10 rounds; a lock never let go. On the
Linux VM: 0 wrong of 40 for lone programs, 0 of 40 for a project, 0 of
20 with 4 at once. The tests now show the whole output of a check that
gives a wrong result.

## 78. Before 0.1.1: the four checks of the plan, and what they found (2026-11-23)

Named by Bernard on 2026-11-23 ("1-4 first"), with his word to go on
to the end of them without asking ("you have all the approval you need
to complete the ongoing task until item 5"). The four checks are those
of 73.2. Each was done by an agent that reports faults and fixes none;
the rulings below are those of the main session.

### 78.1 The syntax of Python 3.15, compared in full

`tests/test_py315_syntax.py` holds the comparison and keeps it true.
96 groups of forms, each read at the top of a file and inside `main`
(three only at the top, where they must stand): the front gives back
the same text and the same tree as Python. 27 words of section 8, each
as a plain name in 49 places. Every concrete node class of the `ast`
module of 3.15, 119 of them, stands in the tree of a snippet or in a
short list with its reason; a new Python that adds a class fails the
test. 16 programs go through the check. The file holds 335 tests.
(Counts corrected on 2026-11-23, by collecting the tests: the first
text said 92 groups, 50 places and 15 programs.)

Three faults, all cured:

1. *A format part with colons was read as a MAC.* `f"{a:1:2:3:4}"` was
   refused: "looks like a MAC address". Part 6 brought it in (76.23
   D.2) the same day. The look of a MAC is now not read inside an
   f-string or a template string: a name and its format part are
   Python's (reference 2.3.2).
2. *`watch` as a name before a word of Python.* `watch and x`,
   `watch or x`, `watch if x else y`, `watch is None`, `watch in xs`,
   `watch not in xs` at the start of a line were refused: "watch needs
   every and a time". 0.1.0 has the same fault. They are now Python's
   (reference 8.0.1). No other word of section 8 failed in any place.
3. *A warning of Python came out with no place.* `1if x else 2` printed
   `<unknown>:7: SyntaxWarning: invalid decimal literal`. The check now
   says it itself, as a warning at the line: "Python warns about this
   line: ...", with the hint that a later Python may refuse it. Python
   gives a line and no column, so the place is the line without its
   indentation. The run stays quiet about it: the check said it.

Refusals that no rule of the reference stated, to be stated there (the
messages stay those of the type checker until 0.1.2, limit 13.5):
`global` in a method; `Callable[..., int]`; a type on an attribute of
another object, `p.y: int = 3`; a relative import in a lone file. And
4.2.3 says that Python itself warns of `1if x else 2`.

### 78.2 Independent tests of the own-resources code

`tests/test_own_resources_independent.py`, 21 tests, written from the
pages before the code was read. Bogolang is started as its launcher
starts it, in a hostile scene: false copies of `json`, `mypy`, `black`,
`pip`, `bogolang` and others on `PYTHONPATH`; a `PYTHONHOME` that leads
nowhere; a planted user site folder; false `python`, `py` and `pip`
first on the PATH; the pip settings of the user and every proxy
pointed at a listener on 127.0.0.1. A mark written or a connection
recorded fails a test. The check, the run, the tests, the shell, `fmt`,
a project and its environment, `add --from`, `sync --from`, the engine
list, and the refusals of `upgrade` and `uninstall` are covered. No
hole was found.

One difference between pages and code: the pages said the address of
the releases must start with `https://`; the code, and the starter,
also take `http://` for 127.0.0.1 and localhost. Ruling: the code
stays, since that form serves trials and never leaves the PC; the two
pages now state it.

Not covered, said plainly: `bogo vscode`, the fallback to the system
ping, what only an installation can show, the real removal by
`uninstall`, an upgrade beyond its refusals, a second engine.

### 78.3 A normal Linux of the Red Hat family

A lab container: Rocky Linux 9.4 from the standard template,
which comes without `tar` and `xz`. The lab gives no address by DHCP,
so the two packages came in as files from the Rocky vault of the same
release, their signature checked inside the container with the Rocky
key it holds, and were installed with `dnf` from the files. The exact
line of the page, `dnf install tar xz` from a repository, was not run.
The container has no network card.

With the 0.1.0 installer, as an ordinary user: before `tar` and `xz`,
the installer stops with `xz: command not found` and installs nothing;
after, it installs, and the thirteen examples check, run on their saved
answers and pass their tests; a new project runs with no network;
`bogo pack` works with the carried `objdump` and `objcopy`;
`tools/check_install.py` passes; a second install replaces the first;
`bogo uninstall` works.

Two faults, both cured:

1. *`bogo uninstall` with no keyboard stopped with a traceback.* The
   end of the input is now an empty answer, so the question is answered
   no, as the installer does. The same for the other questions of the
   command (`upgrade`, `login`, `new`).
2. *A system ping that cannot run was shown as a host with 100% loss.*
   In that container the ICMP socket is closed and the `ping` command
   of the system cannot run for an ordinary user either: it ends with
   an error and says nothing. A system tool that ends with an error and
   prints nothing, or says the socket is not permitted, now raises: no
   packet was sent, so nothing is known about the target. A tool that
   says the network cannot be reached is still an answer.

What the trial cannot show: a container has the kernel of its node, so
the ping setting on a Red Hat kernel is not proven.

Page work it found: the page of the check of an installation names the
wrong class for `hello.bogo`; the installed size; the menu entry on a
machine with no desktop; what `uninstall` leaves; the lines the
installer prints when `xz` is missing.

### 78.4 Independent tests of `bogo pack`

`tests/test_pack_independent.py`, 31 tests, written from the pages
before the code was read. Two real packed files are built, once. A
packed file is run from another folder with its sources deleted, a bare
PATH, and `PYTHONPATH`, `PYTHONHOME` and `PYTHONSTARTUP` set against
it. Covered: where the file goes and its name, what travels inside it
(read from the archive), the icon, each option, the exit code, an
error of the program, `--about`, and nine refusals.

Two changes:

1. `--help-options` did not list itself. It does now.
2. *A safety option after the first word for the program* (decided
   here, for safety): `app north --replay saved` gave `--replay` to
   the program, and the run was a live one. `bogo run` refuses that
   since 67. A packed file now refuses it the same way, exits 2 and
   runs nothing; after `--` the word goes to the program. This changes
   51.2. No program that `bogo run` accepts took such a word.

Not covered: `--login` and `--logout` (they touch the real store of the
PC), a PC with no Python, Linux until the suite runs there.

### 78.5 The first Linux run of the new tests

The first run on the Linux VM gave 30 failures and 18 errors in three
test files, and none in the 90 others. None was a fault of Bogolang:

- The two new files started Bogolang as `python -I -m bogolang`, or
  through a `bogo` script beside Python. The VM ran the suite from
  `PYTHONPATH`, where an isolated Python does not find Bogolang and no
  script exists. The pack tests now start the command through Python.
  The own-resources tests skip, with the reason, in a Python where
  Bogolang is not installed. And the script of the VM now writes one
  path file into the test engine, so that Bogolang counts as installed
  there, as `pip install -e .` does on a PC.
- An older test of `tests/test_pack.py` held the rule that 78.4
  changed. It follows the new rule, and a second test holds the
  refusal.

## 79. The accuracy and consistency check before 0.1.1 (2026-11-23)

Asked by Bernard on 2026-11-23, after the four checks of 78 and before
the release: "a full accuracy and consistency check to be done on all
the app", then the fixes. Four agents read the whole project against
the code, each on its own part, and changed nothing: the language; the
command `bogo` and what surrounds it; the built-in commands and types;
the project as a whole. Each then corrected its own findings by the
rulings of the main session, on a set of files no other touched.

What the check confirmed is as much its result as what it found: every
numbered rule of the reference was tried; the thirteen examples run and
print what their pages show; every number of the telecom pages was
computed again; every table of platforms equals `platforms.py`;
`docs/reference.md` equals what the code makes; every link of every
page resolves; the install script of Linux matches its page line by
line; nothing of the old front is left in `bogolang`.

### 79.1 The language

1. *A wrong type in a part of a statement named an inner helper.*
   `wait until True timeout 5` said `__bogo_wait__() wants a Duration
   for argument 2, got a number with no unit`. It now says `the timeout
   of wait until wants a Duration, got a number with no unit`. The same
   for `retry`, `every`, `watch`, `alert when`, `only between`, the
   number after `parallel`, `change on` and its `revert_after`, the
   `where` of a rule. A condition, or a test of a rule or of `verify`,
   that is not true or false gave two messages in the words of the type
   checker, the second about a method the engineer never wrote. It is
   now one, on the condition: `the condition of wait until must be true
   or false, but this one is an int`. 0.1.0 has the fault too (read in
   its code, not run).
2. *A device line that ends the file.* With no final line end, the
   last device line of a change was sorted after the closing tokens.
   A rollback that ended the file then counted as missing ("this
   change has no rollback"), and its line was refused as code at the
   top of the file. One sort key in the lexer. With `verify` before
   `rollback` the message is now the one about the order.
3. *A word of a header with no value after it.* `watch 5 every 1s for`
   said "watch is one line, with no block"; `retry 3 every:` gave
   the words of Python; `wait until x timeout` said "wait until needs a
   timeout", though the word was there. They now say `watch needs a
   time after for`, `retry needs a time after every`, `wait until needs
   a time after timeout`, `wait until needs a time after every`
   (reference 8.0.3).
4. *The hint of a text of three quotes never closed* said "on the same
   line". It now says that such a text ends with the same three quotes
   and may run over several lines.
5. *`bogo fmt` let the raw warning of Python out* for `1if x else 2`,
   as the check did before 78.1. It is quiet now: the check is the one
   place that says it.
6. *The messages of the check's own rules for one file* come in the
   order of their places.
7. *The conformance runner fails on a header line it cannot read.* The
   case of the `else` warning (f91) had a slip in its expect line, so
   the warning had never been tested. No other case had one.
8. Stated in the reference, with no change of behaviour: a statement of
   section 8 keeps its line to itself (8.0.5); a comment line between
   the sections of a change is refused (8.8.1); a time zone is checked
   when the program runs (8.5.1); the two messages of the class rule
   mark the first word only (10.3); a prefix length may have a leading
   zero (4.1.1); the four refusals of 78.1 (6.9); the warning of 78.1
   (10.7); five more limits (13.11 to 13.15). A better message or a
   lifted refusal for these is work for 0.1.2.
9. The pages say what Bogolang does now, with "(since 0.1.1)" where
   the history helps. The lines that carry the version number of the
   pages change with the number, at the release.
10. The conformance set: 341 cases (328, and 13 new ones for the points
    above), plus 3 helper files. One case had the number of another and
    was renumbered; two cited a rule beside the right one.

The proofs against 0.1.0 (76) differ on five of the new cases, each a
program that 0.1.0 refuses too, or refuses for the fault cured in 78.1:
the three headers of point 3 (other words); a comment line between the
sections of a change (0.1.0 passed the file to Python, which said
"invalid syntax"; the parser says "a change block holds only apply:,
rollback: and verify:", as it does since part 2); and `watch` before a
word of Python (78.1). Each is named in the tables of the proofs with
this section.

### 79.2 The command

1. *A project is checked as a whole*, on each check, run and test. This
   stays. The pages now say it; `docs/first-program.md` keeps its file
   with a mistake outside the project (followed again from the start:
   every output matches); `bogo test` says "the errors above are in
   other files of the project".
2. *The Windows installer* did not remove the older `docs`, `examples`
   and `editors` when it installed over a version (read in the script,
   not run). It does now. And the extension file of an installed
   Bogolang is chosen by its version number, not by the order of its
   text: 0.1.10 comes after 0.1.9.
3. *A project on another engine* did not get `dnspython`, `dpkt` and
   `rich`, which `dns_check`, the capture files and the drawing of
   `watch` need. They are in `project.RUNTIME`, and in the list a
   packed file reports with `--about`.
4. *`requires-python`* is `>=3.12`, the lowest the code can run on
   (`Path.is_junction`, the filter of `tarfile`). 3.15 is the one
   tested; 3.12 and 3.13 were not run.
5. *`bogo login` with no keyboard* (78.3 extended): a hidden question
   at the end of the input is an empty answer; a login with an empty
   required answer stores nothing and says what was missing; the user
   name is refused before a password is asked. On Windows Python reads
   a password from the console, so with a console present it still
   waits for the keyboard (inferred, not tried).
6. Small: `bogo test -k WORD` that matches nothing says `No test name
   holds "WORD"`; `bogo shell` drops a byte-order mark at the start of
   its input; `bogo run -- FILE` is refused with a clear message; the
   short form takes any letter case of `.bogo`; the help of `--record`
   and `--replay` names all they cover; the starter refuses a machine
   that is not 64-bit x86 before any download, and carries its licence.
7. The pages: the exit codes that were not written; the rules of a
   packed file (78.4); what the installer prints with no `xz`; the
   measured size on Linux; what `uninstall` leaves; `BOGOLANG_HOME`;
   `docs/not-proven.md` and `docs/roadmap.md` for what 0.1.1 holds.

### 79.3 The built-in commands

1. *The refusal of `neighbors()` and `topology()`* listed the platforms
   without Junos. It names every platform that has CDP or LLDP.
2. *`tcping`* did not check its timeout: zero gave "closed" with no
   word. It refuses zero or less, with the words of `ping`, before the
   lookup.
3. *`table` and `export` with rows of dicts* (decided here): the
   columns are every column of every row, in the order first seen; a
   row that lacks one has an empty cell. A key that only a later row
   had was dropped with no word. No table that worked loses anything.
4. *`Template.holes`* is in the reference. *The example `watch_alert`*
   uses its field `hold` in the alert; before, the field changed only
   the printed text. *A system ping that says "permission denied"*
   counts as unable to run, as "not permitted" does (78.3).
5. `tests/test_examples.py` compares the output of nine examples with
   the block their README or their page shows. Four are left out,
   because their output holds the time of the run or no block shows it.
6. The pages: `trace` refuses a wrong option before the lookup; the
   zone of `only between` in quotes; two outputs that were not those
   of their blocks; 32.45 in the free-space loss; what was unstated of
   `inventory_api`, `audit`, `load_config`, `listen`, `confirm`, the
   web replay file; a refused command in the run record.

### 79.4 The project as a whole

- The oracle files are the front as it was just before the parser:
  0.1.0 with the corrections of 74. Notes at 76.18 and 76.20 say so.
- The three independent test files of the parser import their module
  plainly: an import fault can no longer turn 1 099 tests into skips.
- The tables of the proofs cite the ruling they mean.
- A ruling on addresses: a test may use a private range, since several
  test what a private range is and none can contact one; pages and
  examples use the documentation ranges, but where a private range is
  itself the subject (the owner's private guide).
- The name of the owner is out of the comment of the installed icon
  file. This file keeps it: it is the record of his decisions.

## 80. The release of 0.1.1 (2026-11-24)

Named by Bernard on 2026-11-24 ("1. Yes, 2. Yes, 3. Yes, 4. apply your
recommendation"): item 5 of his plan starts; the version number is set
by the main session; the upload of the installers and each push of the
site stay his own acts, each time; the rulings of 78 and 79 stand.

### 80.1 The order

1. The version number, in the three files `docs/releasing.md` names,
   and the lines of the pages that name the present version. A line
   that speaks of 0.1.0 as an older version keeps it. The roadmap says
   "Released" for 0.1.1, with no date: the page is carried inside the
   installer, and the day of the upload is the owner's.
2. The tree is frozen. Everything below is built from that one tree,
   and the commit holds it.
3. The extension file, then both installers, each with its own proof
   (`tools/check_install.py`) before the installer file is made.
4. Each installer on a clean place: installed, tried, installed over
   itself, removed, with the place left as before.
5. `bogo upgrade` from 0.1.0 on both systems (73.6). The 0.1.0 that is
   upgraded is the published installer. The address it is given is a
   folder served on the machine itself (`BOGO_RELEASES`, 127.0.0.1),
   so nothing leaves the machine. On Windows this is also the first run
   of the change of 79.2 point 2: the older `docs`, `examples` and
   `editors` are removed.
6. The trial of 78.3 again, with the 0.1.1 installer, in the container
   kept for it.
7. The full suite on Windows and on Linux, and the type check, on the
   frozen tree.
8. The sums (`tools/make_release.py`).
9. The owner's acts: the commit is shown to him; the upload; the site.

The builds come before the full suite: a build is the step most likely
to ask for a change, and a change means the suite runs once more.

### 80.2 The rule for the PC

On the PC the Windows trials install Bogolang for the user and remove
it. A trial stops at once when Bogolang is already installed there.
The state of the PC is saved before and compared after. `bogo upgrade`
is run with `BOGO_RELEASES` set to an address of the PC itself and
never without it.

### 80.3 The icon of a `.bogo` file in VS Code

Asked by Bernard on 2026-11-24: a `.bogo` file had no icon in VS Code.
The extension now names an icon for its language (`icon` of the
language in `package.json`, a public feature of VS Code since 1.64) and
an icon for itself in the list of extensions. Both are copies of the
drawings Bogolang carries: `icon-small.svg`, the one drawn for 16
pixels, and `icon-256.png`. A test fails when a copy differs from its
drawing. The icon theme in use decides: the theme VS Code starts with
shows the icon; a theme with its own plain icon for every unknown file
may show that one. Not proven until the extension file is installed in
VS Code and looked at.

### 80.4 What was built and tried (2026-11-24)

The real use that Bernard asked for came first (81, 82), and its cures
are in the tree. Then the tree was frozen and everything below was
made from it.

| Step | Observed |
|---|---|
| The extension file | `bogolang-0.1.1.vsix`, 14 entries, the two icons among them |
| The Windows installer | 51 MB. Its proof: "PASSED: nothing from outside was used" |
| The Linux installer | 70 MB. The same proof, passed |
| The full suite, Windows | 93 files, 12 843 passed, 0 failed, 21 skipped |
| The full suite, Linux | 93 files, 12 840 passed, 0 failed, 24 skipped |
| The type check | clean, 60 source files |

The trials, each from the published 0.1.0, with the release served
from a folder on the machine itself:

| Trial | Observed |
|---|---|
| `bogo upgrade` on Linux (Rocky Linux 9.4, a container with no network) | The check names 0.1.1; `--yes` downloads, checks the sum and installs in 9 seconds; only the files of 0.1.1 are left; a second check says it is the newest |
| The trial of 78.3 again with 0.1.1 | The thirteen examples, a project, `bogo test`, `bogo pack`, removal, a fresh install. Three programs started at once in one folder, four times: all clean |
| `bogo upgrade` on Windows | The check, the download and its sum, the start of the installer. Its window was closed and the same file run with no window. Only the files of 0.1.1 were left: the pages, the examples and the extension file of 0.1.0 were gone (79.2 point 2, run for the first time) |

Found by the trials:

1. In the published 0.1.0, `bogo upgrade` with no keyboard and without
   `--yes` stops with an error of Python after the download. Nothing is
   installed. It is 0.1.0 that runs that upgrade, so 0.1.1 cannot cure
   it; `docs/tools.md` says to use `--yes` there.
2. Where the system `ping` cannot run, the right message of 78.3 comes
   inside a traceback of Python. Left for 0.1.2.
3. The build of the C library files of Windows from nothing failed on
   the build PC: the script did not find, in what Zig printed, the list
   of the libraries it links. The installer was built with the files
   kept from the earlier builds, as those builds were. To look at
   before the version of Zig changes.

Not done: the install in a clean container of the Debian family (the
lab keeps none for it now; the installer was built and proven on a
system of that family). The pages of the Windows installer followed by
a person during an upgrade. The real address of the releases.

The pages are carried inside the installers, and three of their
sentences came from these trials. So the tree was frozen a second
time after those sentences, both installers were built once more, and
the tests that read the pages were run again. The code of the two
builds is the same.

## 81. The first real use of 0.1.1, and what it found (2026-11-24)

Asked by Bernard on 2026-11-24, before the release: real tests on real
devices, chosen by the main session. The limit set here: read-only on
every device, and one real change, on a device he named, of the kind
tried in 19.5 (a description on an unused port). The trial ran from the
working tree of 0.1.1, with the logins of the protected store. Its
programs, outputs and records stay outside the repository.

### 81.1 What was run (observed)

Four devices of one maker: a Catalyst 9300 on IOS-XE 17.3, a Catalyst
9500 on IOS-XE 17.8, an ISR 4431 on IOS-XE 16.3, a Catalyst 3560CX on
IOS 15.2. And the dashboard of Meraki, with four reads.

- Reach: `tcping`, `ping`, `trace`, `resolve`.
- Sessions, with the tables of `show version`, `ip interface brief`,
  `vlan brief` and `interfaces status`, each compared with the raw
  answer.
- `backup`, the configuration object, `audit` with five rules.
- `snapshot` twice and their difference; `routes` with lookups (377
  routes on the router); `neighbors`; `topology` (23 nodes).
- The access-list test on a saved configuration: 14 questions, all
  right, "cannot say" twice where the answer is not certain.
- `logs` (834 events, as in the raw log).
- A parallel loop over three devices, `table`, `export`, `report`.
- `retry`, `wait until`, `every` on live answers.
- Ten commands that write, typed in a read-only session: each refused
  before anything was sent. The log of the device shows no change.
- Every live run again on its saved answers: the same output, but for
  the times.

About 65 `show` commands in about 29 sessions. Nothing else was sent in
this part.

### 81.2 Faults found, and the rulings

1. *A `show` that the device refuses counted as a success.* The device
   answers `% Invalid input detected`; the run record said ok, and
   `.table()` gave an empty list, which reads as "no interface".
   Ruling: the run record marks the line as failed, with the answer of
   the device, and the run writes one warning: the command, the device,
   the answer. The value returned stays what it was. A program that ran
   keeps running (73.1); the refusal becomes an error with the check
   made exact, not in a third number. The marks of a refusal are those
   the change block already knows, and they count only at the start of
   an answer: the same words lower down, in a log line, are an answer.
   A reader that already tells the engineer of a refused answer in its
   own words, today `neighbors` and so `topology` (75.2), writes no
   second warning; its run record line is still failed, with the
   device's words.
2. *Two runs at once in one folder.* Two different lone programs of the
   same folder, started together: the first to start crashed with a
   traceback of Python, because the second emptied the folder of
   generated files they share. 77 bounded that cache and tried two
   checks at once of ONE program; two programs of one folder were not
   tried. Ruling: a fault of 77, cured before the release. A run never
   removes a generated file another run may be reading.
3. *A neighbour port named `Port 1`* (a telephone, an access point)
   was written `Po1`, the short form of a port channel, in `topology`.
   Ruling: only a name that is a port channel is shortened to `Po`.
4. *A device that does not answer, or that refuses the login,* gave the
   error of the SSH package, with its own words and its own platform
   name, and no line in the run record. Ruling: Bogolang's own message,
   which names the device, its address and the port, says how long it
   waited, and holds no login. The kind of the error: `TimeoutError`
   for no answer, `PermissionError` for a refused login,
   `ConnectionError` for the rest. The run record gets a failed line.
   The pages never promised the kinds of the package.
5. *`--dry` of a change with `revert_after`* did not show the two lines
   of the timer. Ruling: the dry run prints them, in their place.
6. *`--save-replay` keeps one answer for one command*, the last one. A
   loop that reads the same command several times replays the last
   answer each time. A stated limit; a page says it.

Not a fault: one access point seen by CDP under its address and by
LLDP under its name gives two nodes in `topology`.

A device with old SSH only (SHA-1 key exchange) was expected to fail.
It opened and answered.

### 81.3 The real change, on the corrected code (2026-11-24)

On Bernard's word, on a device he named: a description on a port that
is not connected and holds no line, on a Catalyst 9300 with IOS-XE
17.3. The rollback was written first: `no description`. No change was
saved to the startup configuration. After each case the port was read
from a new session and was as before.

| Case | Observed |
|---|---|
| Add, verify, remove | Both changes went in; both `verify` lines true |
| A `verify` false on purpose | Bogolang sent the rollback lines; `ChangeError`, `rolled_back` true |
| A line the device refuses | The device answered `% Invalid input`; Bogolang sent the rollback lines |
| `revert_after 5min`, confirmed | The device logged that it saved its configuration and would go back in 5 minutes; two seconds later it logged the confirm. `configure terminal revert timer N` and `configure confirm` are accepted by this release |
| `revert_after 2min`, the program dies after the apply lines | Nothing confirmed. The device warned after one minute and went back by itself after two |
| `revert_after 2min`, the connection cut while the program lives | Bogolang said that the verify line could not be read, that THE ROLLBACK COULD NOT BE SENT, and that the device's own timer was set. `rolled_back` false. The device went back by itself |

Each use of the timer makes the device save one file in its
configuration archive. Where the archive keeps a fixed number of files,
the oldest goes out. A page says it.

### 81.4 One device for each model and release (2026-11-24)

Read-only, fourteen more devices: IOS 15.2 and 15.7 (a 3560CX, a 2921,
a 3945, a VG310), IOS-XE 3.6, 3.15 and 3.16 (4500-E, ISR 4331), 16.6,
16.9 and 16.12 (ISR 4331, a C9500 pair, a 3850 stack), 17.3 and 17.6
(C9500). Every value read and every count of rows equalled the raw
answer. A wireless controller on AireOS 8.5: the system facts, the
access points, the neighbours, the backup. The jump host: a session
through a Linux server to a switch, which showed the address of the
jump host as the source.

Found there:

7. *On IOS-XE 3, the column `version` of `show version`* holds the
   number of the inner IOS (`15.5(2)S3`), not the release of IOS-XE
   (`03.15.03.S`). It is the reading of the public templates Bogolang
   reuses. Ruling: stated in the page for 0.1.1. A field of Bogolang's
   own belongs to the check made exact.
8. *On a stack, `hardware` and `serial`* are one text, the values of
   the members with a space between. Stated in the page.
9. *The backup of an AireOS controller* held an empty line after each
   line. Ruling: the empty lines are dropped when the answer is read.

### 81.5 A read-only session to an ASA entered configuration mode

The most serious fault of the trial. Observed in the log of a
firewall, at each login of Bogolang: `terminal pager 0`, then
`configure terminal`, then `terminal width 511`. The firewall then
shows the time of that login as the time its configuration was last
modified. The cause, read in the SSH package: its ASA driver sets the
width of the terminal in configuration mode by default, and Bogolang
did not turn that off. On that firewall the line was already there, so
its configuration did not change. On another it would have written one
line. A read-only session must never enter configuration mode.

Ruling: on `asa` Bogolang opens the session with that step turned off.
A test opens a session with the driver of the package itself on a
false channel, and fails if `configure terminal` is ever written. The
same test is made for every platform of the table, so that a later
version of the package cannot bring such a step back unseen.

What the package sends by itself at login is not in the run record:
the settings of the terminal (`terminal length 0`, `terminal width
511`, `terminal pager 0`, `config paging disable`, `set cli
screen-length 0`), `enable` with the stored secret, and `exit` at the
end. Ruling: the page lists them for each platform and says that they
are not lines of the record. The record holds what the program asked.

### 81.6 Junos again, with 0.1.1 (2026-11-24)

Two virtual Junos switches of a lab (26.2R1.7). Read-only on both:
`backup` and the configuration object (inactive parts, warnings,
interfaces, VLANs), `routes`, `neighbors`, `topology` of the two (one
link, right), `logs`, `snapshot` twice. Every value checked equalled
the raw answer. Then three changes on a port with no configuration:

| Case | Observed |
|---|---|
| `revert_after 2min`: add, verify, then remove | `commit confirmed 2`, the `verify` read, `commit`; twice. The port as before |
| A `verify` false on purpose | The rollback lines, then `commit`. `rolled_back` true |
| A line the switch refuses | "Nothing was applied: the draft was emptied" (`rollback 0`). `rolled_back` false, as 30.6 rules |

Found there:

10. *`.table()` of `show version` on Junos* raised the error of the
    template package (the public template does not know one line of
    this release). Ruling: an answer the template cannot read gives the
    `ValueError` of Bogolang that the page promises, which names the
    command and the platform. `.text` and `.lines` stay.
11. *A route that discards or rejects* printed "has no next hop".
    Ruling: it says what the device does with the traffic.
12. A device that takes more than about ten seconds for one answer
    stops the program with a clear `TimeoutError`. The wait was not on
    a page. It is stated.
13. The dry run of a change on Junos prints the lines of the change and
    of the commit, not the steps around them (`configure exclusive`,
    `show | compare`, `commit check`). The page says so.

### 81.7 The ASA after the cure, and a change on it (2026-11-24)

On the corrected code, a login to the same firewall (ASA 9.12) left
one line in its log, `terminal pager 0`, and the time of its last
modification did not move. Read-only: `show version` and `show
interface ip brief` as tables, the backup and the configuration object.
The backup equalled a copy of ten days before, line for line. With no
terminal width set by the session, no long line came back cut: the
longest, of 401 characters, was whole. On this platform the column
`failover` of `show version` is the line of the licence, not the state
of the pair; the page says it.

Then, on Bernard's word, a change on that firewall, on a port that is
shut down and holds no name, no address and no description. No timer:
an ASA has none, and `revert_after` is refused there before anything
is sent.

| Case | Observed |
|---|---|
| Add, verify, remove | Both changes went in. The port as before |
| A `verify` false on purpose | Bogolang sent the rollback lines; `rolled_back` true |
| A line the firewall refuses | `% Invalid input`; Bogolang sent the rollback lines |

The log of the firewall shows, for these runs, the lines of the apply
and of the rollback, and nothing else in configuration mode.

### 81.8 NX-OS, on a Fibre Channel switch (2026-11-24)

Asked by Bernard: an NX-OS device tested as the others, read and
write. The only NX-OS devices at hand are Fibre Channel switches (MDS
9222i, NX-OS 6.2). Bogolang's word `nxos` was written for the Ethernet
switches of that family, so this trial proves the session and the
change block on NX-OS, and shows what the readers do on a device they
were not written for.

What worked: the session; `show version` as a table (but the column of
the model is empty); the backup, whole; the search of the
configuration as text; a change, in the three cases, on a Fibre
Channel port that was shut down, with no description and no server
logged in to it:

| Case | Observed |
|---|---|
| Add, verify, remove | Both changes went in. The port as before |
| A `verify` false on purpose | Bogolang sent the rollback lines; `rolled_back` true |
| A line the switch refuses | `% Invalid command`; Bogolang sent the rollback lines |

Found there:

14. *The words of NX-OS for a refused line*, `% Invalid command`, were
    not among the marks of a refusal. A change with a refused line
    would have counted as made, with no rollback; a refused read
    counted as a success. Found before the write, cured before it:
    the words are a mark now, for a change and for a read.
15. *`neighbors` lost a CDP neighbour with no word*: the answer held
    one neighbour, in a form the template does not read, and the list
    came back empty. Ruling: an answer that names a neighbour and gives
    no row is unreadable, and is said so (75.2).
16. On a Fibre Channel switch the readers written for Ethernet do not
    apply, and each says so or is stated: `snapshot` and `routes` stop
    with the `ValueError` of an answer no layout reads; the
    configuration object reads no host name (`switchname`), lists a
    port twice when the device writes its stanza twice, and does not
    read `switchport description`. Ruling: stated in the pages. `nxos`
    is proven for sessions, the backup and the change block; its
    readers are not proven on an Ethernet switch of the family.

Not tried on real equipment after this section: an Ethernet switch on
NX-OS, Ctrl+C during a change, Junos on hardware, `optics`, `mail`, a
PDF report, RESTCONF, the serial console.

## 82. Runs at once in one folder (2026-11-24)

The fault of 81.2, point 2. Reproduced on Windows: 5 failures of 5.
Three programs of one folder and a second run of one of them, started
together: each crashed with a traceback of Python, a generated file not
found.

The cause, read in the code. The Python written for the programs of a
folder (or of a project) is in one folder, `gen`. Every check emptied
it first, so that no module of a removed source could be found. The
lock of 77.6 holds for the check only. A run reads its files after the
check, and again at each late import. So the next check, of any program
of the folder, removed them under it. A second fault was found beside
it: after a clean check, each file of `gen` was written twice, first
the text the type checker reads, then the text with the tests of the
run. A run could read the first.

The rule: a run never removes, nor half writes, a file another run may
read.

As built:

- The type checker reads a folder of its own, `gen-check`, beside
  `gen`. It is emptied at every check, as `gen` was, so a source
  removed or renamed is never found. Only a check uses it, one at a
  time (77.6).
- `gen` is what the runs read. It is never emptied. It gets the text of
  a file only when the check is clean, and only its final text, with
  the tests.
- A file whose text did not change is not written again. A changed text
  is written beside the file, then put in its place in one step: a
  reader sees the old text or the new one, never a part. Windows
  refuses that step while another process reads the file, so it is
  tried again for up to one second.
- A file of `gen` whose source is gone stays, but it is never loaded: a
  run loads `gen/X.py` only when `X.bogo` exists.
- `bogo pack` packs a copy of the files of its own check, not the whole
  of `gen`, which holds those of the other programs of the folder.
- No run waits for another: no new lock.

What a running program sees now. Another check of the folder leaves its
files. A late import gets the last clean text of that file: the same
text, or a newer one whose check was clean, never the text of a check
with an error.

Not covered, and left so for 0.1.1:

- The removal rule of 77.1 removes the folder of a lone program not
  checked for 30 days, or beyond the 200 used last, when a check makes
  a new folder. A program running for that long can lose its files.
- A clean check of unsaved text (an editor, `--stdin`) writes that text
  into `gen`, as before. A running program that imports the file late
  gets it.
- The check that goes on after 30 seconds of waiting (77.6) still
  shares `gen-check` with the one that holds the lock.

Proven on Windows: the reproduction, 20 rounds of 4 runs, 0 failures (5
of 5 before); the tests of this section in `tests/test_cache.py`.

## 83. The pages say all of 0.1.1 (2026-11-24)

Approved by Bernard on 2026-11-24. An audit compared the 13 commits
from `ac105f3` to `d2201a5` with the pages. It found gaps and stale
lines. These are corrections of pages only. No behaviour changes.

1. `docs/roadmap.md`: the part on 0.1.1 names every change a user can
   see, in place of "and others".
2. `docs/roadmap.md` and `docs/README.md`: the first line of the
   roadmap and its row in the list of pages say that the page also
   records 0.1.1, released.
3. `docs/language.md`, "Python 3.15": what the comparison of 78.1
   covers, and what Bogolang does not accept.
4. `docs/vscode.md`: `bogo vscode` takes the newest extension file by
   its version number (79.2 point 2), or the file it is given.
5. `docs/install.md`: the fault of 0.1.0 that 82 cured, in one
   sentence.
6. `docs/tools.md`: `bogo shell` reads each line as a program is read.
   "The reader" was the name of the front before the parser.
7. `docs/vscode.md`, limits: `where` inside a comprehension gets no
   colour. Tried with the grammar: the word is coloured in the header
   of a `for` only. The grammar is not changed here.
8. `docs/roadmap.md`: two small changes of 79.2 point 6 added to the
   part on 0.1.1, the byte-order mark in `bogo shell` and the starter
   on a machine that is not 64-bit x86.

## 84. The terminal width of an ASA (2026-11-24)

Found after the release, by the owner's question. Since 81.5 a session
on ASA no longer sets `terminal width 511`, because that needs
configuration mode. The firewall of the trial of 81.7 held that line in
its own configuration, so the trial does not prove an ASA at the
default width of 80 columns. `docs/not-proven.md` and
`docs/devices.md` now say so, and tell the engineer to put the line in
the configuration of the firewall once.

For 0.1.2 (the owner's decision): a session on ASA warns when the
firewall has the default width. How it reads the width without
entering configuration mode is to be designed then.

## 85. The pages checked against the code (2026-11-24)

Approved by Bernard on 2026-11-24. A second audit read the whole code
diff from `ac105f3` to `d2201a5`, and compared every quoted message of
the pages with the code. It found the corrections below. These are
corrections of pages only. No behaviour changes.

1. `docs/roadmap.md`: a statement word inside a text of three quotes
   opens nothing (reference 2.3).
2. `docs/roadmap.md`: a bracket may follow the first word of a header
   (8.0.4).
3. `docs/roadmap.md`: a word of a header after `True`, `False` or
   `None` (8.0.2).
4. `docs/roadmap.md`: a minus that opens a part of a header, or the
   condition after `where`, is a sign (4.2.4).
5. `docs/roadmap.md`: a comment after a section header of a change, and
   a comment line between the sections (8.8.1).
6. `docs/roadmap.md`: `parallel` in a comprehension (8.1.6).
7. `docs/roadmap.md`: `bogo shell` holds a class to the rule of 5.2.
8. `docs/roadmap.md` and `docs/tools.md`: the short form takes `.bogo`
   in any letter case.
9. `docs/roadmap.md` and `docs/tools.md`: `bogo pack` takes only the
   files of its own program (82).
10. `docs/roadmap.md` and `docs/tools.md`: `bogo doc` lists the plain
    fields of a class first (74.5).
11. `docs/roadmap.md`: `bogo login` refuses an empty answer it needs,
    with or without a keyboard, and an empty user name before the
    password (79.2 point 5).
12. `docs/roadmap.md`: `webhook` under `--replay` prints the text after
    its line, and with `--dry` as well the DRY RUN line is printed.
13. `docs/roadmap.md`: the 8 MB of the type-check cache is a
    measurement, not a bound.
14. `docs/install.md`: `bogo uninstall` prints `To remove it:` before
    the line to type.

## 86. What 0.1.2 holds (2026-11-24)

Decided by Bernard on 2026-11-24: what is still open after the two
audits of the pages (83 and 85) is not corrected on top of 0.1.1. It
goes into 0.1.2, beside the three jobs of the check that the plan
already gives that version. Each point is a fault corrected or a
clearer message, with no new command, as the third number asks.

1. The three jobs of the plan stay: an `Untyped` object found by its
   type (limit 13.6), `==` between two different units as a warning,
   the last messages of the type check in Bogolang's words (13.5).
2. Among the messages of the third job: a minus on a value that may be
   `None`. `-n` with `n: int | None` still gets the words of the type
   checker underneath (seen in a run during the audit of 85).
3. A test of the messages that the pages quote. `tests/test_docs.py`
   checks the code blocks only. About eleven blocks of output, the
   messages of `watch-listen.md` and the rows of the run-record tables
   were never produced by a run.
4. `docs/install.md`: `bogo uninstall` prints `To remove it:` also
   after an answer of no and when the removal fails. The page names
   two cases only.
5. `docs/tools.md`: the part on `bogo shell` lists less in the body of
   a class than rule 5.2.1 allows.
6. The colours in VS Code: `where` inside a comprehension, a literal
   inside the `{}` of an f-string, and every line of a header written
   over several lines. The three are limits of `docs/vscode.md`. They
   are corrections of the grammar, so they do not wait for the
   language server of 0.2.0.

The planned date of 0.1.2 is not changed here.

Asked the same day: should a `.bogo` file hold one class only, named
after the file? Decided: no. Rules 5.1.1 and 5.3.1 stay. A file keeps
its `Test` classes and its small types beside the start class, as the
thirteen examples have them.

## 87. Version 0.1.2: the design (2026-11-24)

Asked by Bernard on 2026-11-24 ("write the design of 0.1.2"). Shown to
him the same day with the decisions of 87.10; his answer was "start to
work on 0.1.2 now". The decisions of 87.10 are therefore taken as
proposed, until he says otherwise on one of them. The content is that
of 86. The facts under "Found" come from two surveys of the code made the
same day, read-only, with small trials outside the repository.

### 87.1 What stays and what changes

- No new built-in command, no new statement, no new option of `bogo`.
- A program that passes the check of 0.1.1 passes the check of 0.1.2.
  So the two new findings of the check (87.3 and 87.4) are warnings in
  edition 2027. They become errors only in the next edition. This is
  the rule of 73 and of the public roadmap. It was already decided for
  `==`. It is new for `Untyped`: 86 said "found by its type" and did
  not say at which level.
- An error of today stays an error, at the same place. Its words may
  change (87.5).
- The check gets one new tool inside: the type of each expression, as
  the type checker worked it out (87.2). 87.3 and 87.4 both use it.

### 87.2 The types of the expressions: three ways, and the one proposed

Found:
- The type checker runs inside the process of the check, through its
  documented call, with the flags of `_FLAGS` in `checker.py`. It
  gives lines of text only. There is no plugin and no map of types.
- `Untyped` is a real class (`runtime.py`), not a word for "any type".
  Each thing done with it gives another `Untyped`. So no flag of the
  type checker sees it.
- When a rule of Bogolang gives an error, the type checker is not run.
  A rule that needs types must therefore come after it.

Way 1, the map. The type checker is started by its build function,
with the request to keep the type of every expression. One run gives
the lines of text, as today, and the map. Bogolang then walks its own
findings over that map. Tried: it found every case of 87.3 but one
(`:=`, which the trial did not read), with no false alarm on the
allowed lines. It adds 0.3 to 0.5 s to a check of 0.7 to 0.9 s. Its
price: the build function is not the documented call of the type
checker, and a file that the type checker takes from its cache has no
map, so the files of the program must be read again at each check.

Way 2, a plugin that makes `Untyped` mean "any type". Tried: it costs
no time, and it flags every line that touches an `Untyped`, the
allowed ones too. It needs a second filter, which is way 1 again.

Way 3, lines added to the Python text that ask the type checker to
print types. It uses documented means only. It changes the text that
is checked, breaks the rule "one line of `.bogo` is one line of
Python", and gives notes that the check ties to the message before.
Not tried.

Proposed: way 1, with four guards.
1. The version of the type checker is fixed in `tools/versions.txt`,
   and the installer carries that one. A test asks for the map on that
   version and fails when it is not there. A newer type checker enters
   only after that test passes.
2. One run, not two. Before the old call is removed, a proof test runs
   both calls on every program of the tests, the examples and the
   conformance set, and their lines of text must be the same.
3. If the map cannot be had at a check, the two warnings are left out
   and the check says so in one line. The errors do not depend on the
   map.
4. The time is measured first on the largest project at hand, cold and
   warm. If a warm check grows by more than one second, the design
   comes back to Bernard before part 2.

### 87.3 An `Untyped` object found by its type (limit 13.6)

Found: rule 6.6 is enforced by names. It follows a name declared
`Untyped`, and the name of a `for` or a `with` over one. These pass
today, and each leaves a name that holds an `Untyped` with nothing
written: an item of a list of them, a value of a dictionary of them, a
name of an unpacking, a result on an item, a result inside a `for`
over a list of them, a list made by a comprehension over them.

The rule:
- A name gets a value on a line with no written type. The type of that
  value, as the check works it out, is `Untyped` or holds `Untyped`
  (a list, a dictionary, a tuple, a choice with `None`). Then the line
  gets `this result has no type yet`, with the hint of today.
- "Gets a value" is: `x = e`, each name of an unpacking, and `x := e`.
- The name of a `for`, of a `with` and of a comprehension over
  `Untyped` objects is not such a line: 6.6 allows to loop over one.
  What is then taken from that name is.
- A line with a written type is right, `Untyped` included, as today.
- An `Untyped` result handed straight to a call, as in
  `print(t.count())`, is not a finding, as today: 6.6 says what is
  done with an `Untyped` object is not checked.
- A line that the rule by names finds stays an error, with the same
  words. A line that only the rule by types finds is a warning in
  edition 2027. One place is reported once.
- A value whose type the check could not work out, because of another
  error, gives no finding.

To decide: `both = [t, t]`, a list built from two `Untyped` names, is
not a result of an `Untyped` object, and the name then holds a list of
them. Proposed: a warning, cured by `both: list[Untyped] = [t, t]`.

### 87.4 `==` between two different kinds of value

Found:
- Each unit of `units.py` is equal only to a value of its own class.
  `5min == 20Mbps` is `False`, `!=` is `True`, `in` a list of another
  unit is `False`. The types of `net.py` follow the same pattern. The
  check says nothing, also inside an `assert` of a test.
- The type checker has a finding for this and leaves it out when a
  class defines its own equality, as these do.
- A unit against a plain number is `False` too: `t == 300` with `t` a
  `Duration`. The check says nothing.
- A class made from a unit by the engineer is never equal to a value
  of the unit it is made from, while `<` between the two works.

The rule:
- It reads `==`, `!=`, `in` and `not in`. For `in`, the left side is
  compared with the type of the items of the right side.
- The kinds of value it knows: the units of `units.py` and the types
  of `net.py`.
- A warning is given when both sides are of such kinds, and no class
  of one side is a class of the other side, nor made from one. `None`
  in a choice is taken off first: `Duration | None` against `Rate`
  warns.
- No warning when a side is `None`, `Untyped`, `object`, or a type
  given by a letter of a generic class.
- The words: `this is always False: a Duration is never equal to a
  Rate`. For `!=`: `this is always True: ...`. For `in`: `this is
  always False: a Duration is never in a list of Rate`. The hint:
  `Compare two values of the same kind.`
- The program still runs and the result does not change. The exit code
  of `bogo check` stays 0, and `--json` gives the level `warning`.
- `is` between two such values is an error of today, in the words of
  the type checker. It keeps its level and gets words by 87.5.

To decide:
1. A unit against a plain number or a text. It is the same fault and
   the more common one. Proposed: the same warning, `a Duration is
   never equal to a number`.
2. A class made from a unit. Making it equal to its unit would change
   what `==` gives, so it can come only with an edition. Proposed: no
   warning and no change in 0.1.2, and one line in section 13 of the
   reference.

### 87.5 The messages in Bogolang's words (limit 13.5)

Found:
- A message of the type checker is put in Bogolang's words by its
  text, in about 33 cases. A message with no case is printed as it is,
  with the names of the types cleaned.
- Of 60 small wrong programs, 33 came out in Bogolang's words, 2
  passed the check, and 25 came out in the words of the type checker.
  Among the 25: a sign in front of a value that may be `None`, two of
  the forms of rule 6.9, a method that changes the type of the one it
  replaces, a call that fits no form of a function, a class with
  missing methods that is made, a type with the wrong count of parts,
  a field that cannot be given a value, a method written twice.
- One of them is a fault: a `# type: ignore` that is not needed gives
  `the type checker failed` at line 1, and its hint shows a path of
  the cache.
- No test fails when a message comes out in the words of the type
  checker.
- For a mistake of Python's syntax, Python 3.15 itself says only
  `invalid syntax` in the three cases the reference names. In other
  cases its text is exact, as `invalid decimal literal`.

The rule:
- A catalogue of wrong programs is kept with the tests, one or more
  for each finding the check can give: the 60 of the survey, and what
  part 4 adds. Each names the words it expects.
- A test runs the catalogue and fails when a message holds a word of
  the type checker (the list `FORBIDDEN` of today) or is not the one
  expected.
- A message is chosen by the code that the type checker gives with it,
  then by its text. A code with no words yet gets this form, so that
  nothing comes out bare: `the type check refuses this line: TEXT`.
  The test above fails on that form for every program of the
  catalogue. It is there for what no catalogue foresaw.
- The fault of the unneeded `# type: ignore` is cured: the message
  stands at its own line and names no path.
- Three shapes that belong to Bogolang get words before Python reads
  the line: a number, a space and a unit (`5 s`); a statement of
  section 8 with its body on the same line (8.0.5); an edition line
  that is not the first statement.
- For the rest of Python's syntax, the text of Python stays after
  `this is not valid syntax:`. When that text is only `invalid
  syntax`, the message is `this is not valid syntax` and no more.
- The words of each new message are shown to Bernard in one table
  before their commit, as in 75.

To decide: limit 13.5 cannot be taken out whole, since no list of
mistakes is complete. Proposed: 13.5 is written again as "a mistake
outside the catalogue is said after `the type check refuses this
line:`", and the gate of 0.1.2 becomes "every program of the catalogue
is said in Bogolang's words, and 13.6 is lifted".

### 87.6 A test of what the pages show

Found:
- `tests/test_docs.py` checks the blocks of code. It runs none.
- `tests/test_examples.py` compares the output of 9 examples with a
  block of a page, line for line.
- The pages hold 83 blocks of output or of messages outside the blocks
  of code. 9 are those compared. Of the other 74: 32 need nothing to
  be made again, 13 need files to read, 16 need saved answers, 4 are
  tables of the run record (saved answers and times), 2 show times of
  day, 4 belong to the Linux installer, 1 is a listener that does not
  end, 1 is the shell, 1 is the text of a device. 86 said "about
  eleven"; the count is 74.
- The block of code above a block of output is often not the program
  that made it. So the link cannot be read from the page.
- The pages are read by the site, by the example tests and by the
  installer. A mark inside a page breaks one of them: the site takes
  one word after a fence, and the example tests take a bare fence.

The rule:
- The pages are not marked. A folder `tests/page_outputs` holds, for
  each block: the page, the first line of the block, the program that
  makes it (the text of a block of the page, or a file of the folder),
  the files it reads, its saved answers, the command.
- A new test makes each block again and compares line for line, as the
  example tests do. Every run carries `--replay` and `--dry`, with a
  time limit that stops the whole run.
- What changes from run to run is named for each block and covered:
  the two time columns of the run record, a time of day, a path.
- Every fenced block of the pages that is not a block of code must be
  known to the test: made again, compared by the example tests, not
  an output (a command, a form of the syntax, a file to read), or
  excused with its reason. A new block that is none of these fails the
  test.
- Made again in 0.1.2: the 32, the 13, the 16, the 4 tables, the 2
  with times and the shell. Excused, with the reason: the 4 of the
  Linux installer (compared by hand at the release), the listener, the
  text of a device.
- A message quoted inside a sentence is looked for in what the
  catalogue of 87.5 and this test print. One that is found nowhere is
  listed by name with its reason.

### 87.7 Two points of the pages

- `docs/install.md`: `bogo uninstall` prints `To remove it:` in four
  cases, when the file of the ping setting is there: with `--yes`;
  with no keyboard; after an answer other than yes; when the removal
  fails. The page will name the four. To be tried first: with no
  `sudo` on the system the line may not come and an error of Python
  may show. If so, it is cured: the line is printed.
- `docs/tools.md`: in `bogo shell` the body of a class holds all that
  rule 5.2.1 allows. Tried: a describing text, `...`, `pass`, a field
  with or without a type, a method, a class, a `type` line, `rule`,
  `on`. The page will say "what rule 5.2.1 allows" and list them.

### 87.8 The colours in VS Code

Found:
- The grammar is written by hand. Only its list of units is made by a
  command. No test of the repository runs the grammar: the colouring
  test lives outside it.
- `where` is coloured by the rule of a `for` line only.
- Literals are put into brackets by a second grammar that leaves out
  the inside of an f-string.
- A header opens its rule only when its colon, or `every`, is on the
  same line. `wait until`, `alert when`, `only between` and `on`
  already work over several lines.
- A grammar of this kind reads one line at a time. It cannot wait for
  a colon three lines down.
- A candidate was tried in the colouring test: 128 of 129 cases pass.
  The one that fails says a literal in an f-string must not be
  coloured, which was right in 0.1.0.

The rule:
- `where` is a word of Bogolang when a value stands before it and a
  value after it, and the word before is not a word of Python such as
  `if`, `in`, `and`, `for`. So `[d for d in xs where d.up]` is
  coloured, and `[x for x in where]` is not. `for where in xs:` is
  coloured as a word today by mistake; it will not be.
- The literals are coloured inside the braces of an f-string. The text
  outside the braces and the format part stay as they are.
- A header whose first word is followed by a value, not by a bracket,
  keeps its colours on its later lines: `for`, `retry`, `every`,
  `watch`.
- What stays a limit, said in `docs/vscode.md`: a header that opens
  with `retry (`, `every (` or `watch (` and goes on over lines, since
  the same text opens a plain call.
- To be tried first: the candidate changed the kind of the word `in`
  on a `for` line. It must keep its kind, or the candidate is changed.
- The colouring test comes into the repository as a test that is
  skipped when Node or its two packages are missing, as the test of
  the extension is today. Its case on f-strings is turned round and
  the cases of this section are added.
- The extension becomes 0.1.2, with a line in its `CHANGELOG.md`.

### 87.9 The proofs and the order of work

Each part is shown to Bernard before the next, with what was built,
the checks, what is not proven and his decisions as a numbered list.

1. The map: the two proof tests of 87.2 (the same lines of text, the
   time), with no change of behaviour.
2. `Untyped` by type (87.3). Independent tests first, written from
   87.3 before the code is read.
3. The warning of `==` (87.4). Independent tests first, in the same
   way.
4. The messages (87.5): the catalogue, its test, then the words.
5. The test of the pages (87.6) and the two points of 87.7.
6. The colours (87.8).
7. The pages: rule 6.6 and a new rule for `==` in the reference with
   their conformance cases, section 13, `docs/vscode.md`, the roadmap,
   `not-proven.md`.
8. The release, by the steps of 80: the version in its three places,
   the extension file, both installers with their proof, the trial on
   Windows, `bogo upgrade` from 0.1.1 on both systems, the trial in
   the Linux container, the whole suite on both systems, the sums,
   then Bernard's own acts.

Count of project days, as an estimate: part 1, two; part 2, three;
part 3, two; part 4, three; part 5, four; part 6, two; part 7, one;
part 8, two. Nineteen, against the eight of the plan of 73, which held
parts 2 to 4 only. The date of the public page, April 2027, is not
changed by this section.

### 87.10 Decisions asked of Bernard

1. The new findings of `Untyped` are warnings in edition 2027 and
   errors in the next edition (87.1).
2. The types are taken from the build function of the type checker,
   with the four guards (87.2).
3. `both = [t, t]` gets the warning (87.3).
4. A unit against a plain number or a text gets the warning (87.4).
5. A class made from a unit: no change in 0.1.2, one line in section
   13 (87.4).
6. Limit 13.5 is written again and the gate of 0.1.2 is the catalogue
   (87.5).
7. The outputs of the pages are described in `tests/page_outputs`,
   and the pages are not marked (87.6).
8. The colouring test comes into the repository (87.8).
9. The order of the parts and the count of nineteen days (87.9).

### 87.11 Part 1 as built (2026-11-24)

- `bogolang/typemap.py` is the one module that reads the inside of the
  type checker. It starts the build function with the flags, the cache
  and the lock of before, hands the files of the program with their
  text read fresh, and keeps plain names only once the run is over.
- The check holds one map for each `.bogo` file (`Build.types`). A map
  answers three questions: the type at a place of the generated
  Python; whether a type is or holds a class, through a list, a
  dictionary, a tuple, a set or a choice; the classes of a type with
  `None` taken off. No rule uses it yet.
- The fallback is in `_run_mypy`: when the run or a map cannot be had,
  the documented call gives the lines and the check has no map.
- The proof of the same lines ran on 442 programs: the 341 conformance
  cases, the 13 examples and the 88 blocks of code of the pages. 356
  reach the type checker and give the same lines by both calls. The
  other 86 are stopped before it by a rule of Bogolang. 87.2 said
  "every program of the tests"; the programs made inside the other
  test files are not in this proof.
- One program has no map: the conformance case of a relative import
  outside a project. The type checker stops on it before it types
  anything, and the fallback gives its lines. Accepted: such a program
  has an error, and the warnings of parts 2 and 3 are of no use there.
- Measured on Windows, median of several runs. The largest example: a
  warm check 0.92 s before and 1.26 s after, a cold one 5.13 s and
  5.68 s. The thirteen examples as one project: warm 1.19 s and 1.61
  s, cold 5.64 s and 6.16 s. The memory of a check grows by 25 to 35
  MB. Under the limit of one second of guard 4.
- Found while building: asking for the tree of every module made a
  cold check take 20 s. The trees are kept by the setting of the whole
  run, and each module keeps the setting it had.
- Asked in review and proven by a test: a project with a folder of its
  own gets a map for each of its files.
- Not done yet: the run on Linux, and the whole suite.

### 87.12 Part 2 as built (2026-11-25)

- The rule of 87.3 is `_untyped_results` of `checker.py`, run a second
  time with the map of the file. Without the map it is the rule by
  names of 0.1.1, unchanged, before the type check: an error. With the
  map it runs after the type check, on the same lines (`x = e`, each
  name of an unpacking, `x := e`), and asks the map the type of each
  name given a value. A name whose type is or holds `Untyped` gets
  `this result has no type yet`, with the hint of today, as a warning.
- The order. 87.2 says a rule of Bogolang that gives an error stops
  the check before the type checker. That stays: when the rule by names
  finds a line, the check stops there, as in 0.1.1, and the warnings by
  type come at the next check. So one place is never reported twice.
  A line that has an error of the type check gets no warning: its
  types may come from that error (87.3, last point).
- The names skipped are those of the rule by names: a name with a
  written type in the method, an input, and a name that got a value on
  an earlier line. An attribute or an item as target is the type
  checker's to judge, as today.
- Found by a trial after the tests: a `NamedTuple` was looked into as
  a plain tuple, so `p = Pt(1, conn)` got the warning, though the
  fields of `Pt` have written types. The map now looks into a plain
  tuple only (`typemap.py`, with a test in `tests/test_typemap.py`).
- The warning is placed after the messages of the type check, not in
  the order of the lines.
- Bernard, 2026-11-25: the hint of the warning ends with "In the next
  edition this is an error.", as the other warning of edition 2027.
  A container that holds `Untyped` objects and has no written type
  (`both = [conn, conn]`, `copy = ts`, `list(ts)`) keeps the warning.
- Tests: `tests/test_untyped_by_type.py`, 31 tests, written from 87.3
  and rule 6.6 before the code was read. 16 of them failed at f52ccc0
  as expected. One more was added after the trial above.
- Proof of no breakage: the 442 programs of the proof of 87.11 (341
  conformance cases, 13 examples, 88 blocks of the pages), each
  checked by the code of f52ccc0 and by the new code, in processes of
  their own. All 442 give the same errors, with the same words and
  hints. 355 have a map. No new warning, and no other message changed.
- Time, on Windows, the largest example (`address_plan`), the two codes
  in turn, median of eight warm checks, two series: 1.35 s and 1.31 s
  before, 1.31 s and 1.27 s after. The added cost is below what these
  runs can tell apart.
- Not proven: the run on Linux, and the whole suite. The corpus of the
  proof holds only a few programs with `Untyped` objects and none that
  reaches one through a list or a dictionary, so it proves that nothing
  changed, not that the warnings are right on real programs. A program
  where a name gets a value in two branches is reported at the first
  line only, as by the rule by names.

### 87.13 Part 3 as built (2026-11-25)

- The rule of 87.4 is `_never_equal` of `checker.py`. It runs after the
  type check, with the map of the file, next to the rule of 87.12, and
  only when there is a map. It reads each `==`, `!=`, `in` and `not in`.
  A finding is a warning, with the hint `Compare two values of the same
  kind.` and the end "In the next edition this is an error." A line that
  has an error already gets nothing. One finding for each comparison: in
  `a == b == c` the first pair that is never equal is said, once.
- The kinds. The public classes of `units.py` and `net.py`, read from
  the two modules, so a new unit is known at once. A class made from one
  of them has its kind: `Uplink(Rate)` against `Rate` is silent, and
  against `Duration` it warns. Then a plain number (`int`, `float`, and
  what is made from them, as `bool`) and a text (`str`). Two sides warn
  when they share no kind and are not both plain (`int` against `float`
  or `str` is Python's, and silent).
- The map gives two more answers (`typemap.py`, with a test in
  `tests/test_typemap.py`): the classes each class of a type is made
  from, and the type of the items that `in` compares with. The items are
  given only for a container whose `in` takes any value: a list, a set,
  a tuple, a range, the keys of a dictionary, its views. A subnet, a VLAN
  set and a text have their own typed `in`, which the type checker
  already judges, so `ip in subnet` and `small in subnet` stay silent.
- The words, as 87.4 proposed: `this is always False: a Duration is
  never equal to a Rate`, `... equal to a number`, `... equal to a
  text`, `... in a list of Rate`. For `!=` and `not in`, `always True`.
- Decided here, where 87.4 was silent, each toward silence: a side that
  is a choice of two classes (`Rate | Duration`) is not judged; an
  `Untyped` value, `object`, a letter of a generic class and a value of
  unknown type are not judged; a class that is neither a kind nor plain
  (a list, a `Moment`, a class of the program) is not judged; there is
  no exception for a literal `0`, since 87.4 names none and `t == 0` is
  always False. For a dictionary the words are `in a dict with Rate
  keys`; a container that is not a list, tuple, set, frozenset, range or
  dict is `a collection`; the plural of a number is `numbers` and of a
  text `texts`.
- Tests: `tests/test_compare_kinds.py`, 9 tests, written from 87.4 and
  the pages before the code was read. One program holds 27 lines that
  must warn and 13 lines of comparisons that must stay silent. 7 of the
  9 failed at 2e830d6, as expected.
- Proof of no breakage: the 442 programs of 87.11, checked by the code
  of 2e830d6 and by the new code, in processes of their own. All 442
  give the same errors. 355 have a map. Seven new warnings, all true:
  six on line 11 of the conformance case `q32_equal_other_types` and one
  in the block of rule 7.3 of the reference. Both show on purpose that
  such values are never equal; the pages are for part 7.
  The proof ran while the words of `in` for a view of a dictionary were
  changed and a helper was tidied. The errors cannot depend on that, but
  the proof was not run again on the last code.
- Thirty shapes of real programs were tried by hand: values from
  `ping`, routes, neighbours, optics readings and traps, values from a
  dictionary, optional values, chains, `in` on a text, a dictionary, its
  keys and values, a range, a subnet and a VLAN set. Eighteen warnings,
  all true, among them `res.loss == 0` (a `Percent`), `r.net ==
  "192.0.2.0/24"` and `port == "Gi1/0/1"`. No false alarm was seen.
- Time, on Windows, the largest example (`address_plan`), the two codes
  in turn, median of eight warm checks: 1.52 s before, 1.47 s after. The
  added cost is below what these runs can tell apart.
- On Linux, the same day, the last code: the twelve test files that
  touch the check pass (1006 tests, `test_typemap_proof` among them
  with 356 passed), and the type check is clean on 61 files. Bernard
  approved the words of the messages as they stand.
- Not proven: the whole suite, and `test_typemap_proof` on Windows on
  the last code (its run was stopped by the PC, short of memory). A class made from a
  unit that defines its own equality is still judged by its kind. A
  value that is a choice of a unit and a number is not judged.

### 87.14 Part 4 as built (2026-11-25)

- The catalogue is `tests/test_message_catalogue.py`: the 60 programs of the
  survey (c01 to c60, s01 to s15 but s14, which passes the syntax and is c82),
  22 more of the type check (c61 to c82) and 6 more of the syntax (s16 to
  s21), each with the words it expects, and one test of a relative import
  outside a project. The programs of the type check are checked together, as
  one project in one run of the type checker, so the file stays small in
  memory. A message fails the test when it is not the one expected, holds a
  word of `FORBIDDEN` or of a few more (`overload`, `Any`, `supertype`,
  `Liskov`, `mypy`, `Literal[`, a code in brackets, the folder of the cache),
  or opens with `the type check refuses this line:`. On the code of 78e0695 the
  test failed for 60 of the 102 tests it had then, as expected. The edition
  line written twice and the relative import were added after the proof run
  showed them.
- The words. A message is chosen first by its code, for the messages of this
  part (`_said_by_code` in `checker.py`), then by its text, as before. A
  message with no words gets `the type check refuses this line:` and the text
  of the type checker, with the type names cleaned. The notes that speak of the
  type checker itself (Liskov, its web pages, "Perhaps you need ...") are left
  out. The forms of a function that fits no call ("Possible overload
  variants") are left out too: they are written in the type checker's own
  notation.
- The cure of the unneeded `# type: ignore`: the type checker gives that line
  with no column, which the check of 0.1.1 did not read, so it said `the type
  checker failed` at line 1 with the path of the cache in the hint. A line with
  a line number and no column is now read: the message stands on that line,
  from the `#` of the comment. It stays an error. It is the one change of place
  of this part.
- Python's syntax. `5 s` (a number, a space and a unit), a statement of
  section 8 that shares its line by a colon or a `;` (8.0.5), and an edition
  line that is not the first, or is written twice, get words of their own.
  They are found only on the line where Python stopped, and only when the
  pieces read as such: the statement is read again alone by the parser. The
  rest keeps Python's text after `this is not valid syntax:`, and a bare
  `invalid syntax` is `this is not valid syntax`.
- Decided here, where 87.5 was silent: an `!=` that is always True is said
  with the words of `==` (`these two values are never equal`), since the
  type checker gives the same message for both; a value written as a literal
  is named by its type (`Literal['1']` is `a str`), but where that would name
  the same type twice (`assert_type`); a type that holds a function type
  deeper inside, such as `list[Callable[...]]`, keeps the type checker's
  words; the warning `this file does not say which edition it is written for`
  still stands with a misplaced edition line, as before; the words of
  `bogo fmt` on a syntax mistake are not changed.
- Proof of no breakage: the 442 programs of 87.11 and 101 programs of the
  survey and of this part (c01 to c60, s01 to s15, and 26 trials, of which
  most became c61 to c82), each checked by the code of 78e0695 and by the new
  code, ten to a process, one process at a time, on the last code. The same 543
  pass and the same fail. Every message stands in the same file, at the same
  line and level, but the two unneeded `# type: ignore`, which moved from line
  1 to their own line. 8 messages have other columns. The words of 73 messages
  changed, in 51 patterns. The five syntax programs s16 to s20 were checked by
  both codes apart: same lines, new words.
- The pages that quote changed words are left for part 7: the reference, 6.9
  (`Explicit "Any" is not allowed`), 8.0.5 ("For now the message is
  Python's") and 13.5; `docs/language.md`, the four forms "refused in the
  words of the type checker". No conformance case quotes a changed word.
- Not proven: the whole suite, and the three test files of the proofs, which
  are run on Linux. A message of the type checker that no program of the
  catalogue meets comes out after `the type check refuses this line:`.
- Two corrections, Bernard, 2026-11-25.
  1. One form for "never equal". The error of the type checker now has the
     words of the warning of part 3: `this is always False: an int is never
     equal to a str`, and `this is always False: a str is never in a
     collection of int`. The type checker gives the same text for `==` and
     `!=`, and for `in` and `not in`. The sign is read from the written
     Python: the comparison that spans the exact place of the message. When
     every sign of that sort in it is `!=` or `not in`, the words are
     `always True`; when all are `==` or `in`, `always False`. When there is
     no comparison at that place, or a chain mixes the two, as `1 == 1 !=
     'a'`, the sign is not certain: the words are then the part after the
     colon alone (`an int is never equal to a str`), which is true for both.
     A side that is a choice reads `a value that is int or None`. The level
     stays error, the hint `Compare two values of the same kind.`, and the
     words of `is` are not changed. This replaces the decision above that an
     `!=` is said with the words of `==`.
  2. The name in the hint `Test it first, for example:  if x is not None:`.
     The node of the written Python at the place of the message gives the
     value that may be None: the operand of a sign (`-n`); the left or right
     side, as the message says, of `+` and the other signs, and of `+=` (for
     one class of a choice the type checker marks the left operand alone, so
     the sign whose left side it is is taken, and its sign must be the one
     of the message); the container of `in`; the object before `.attr`, `[`
     and `(`; the value a `for` goes through; the value given to an argument,
     to a part of a statement, or to a variable. The hint names it when it is
     a name or a dotted name (`n`, `self.peer`, `r.avg`), and when that name
     is written at that place of the .bogo file. Else, as for `-Main.g()` or
     `xs[0] + 1`, the hint keeps `x`. `_plain` alone, with no place, keeps
     `x`. The hint `if x is not None and x <= limit` of a comparison is not
     changed.

- On Linux, the same day, the last code: the fifteen test files that
  touch the check pass (1300 tests, with `test_conformance`,
  `test_cache` and `test_typemap_proof`, which were not run on
  Windows), and the type check is clean on 61 files. Two words of
  Python are left in messages of 0.1.1 and are known: `Sized` in the
  message of `len()` and `SupportsIndex` in that of an index.

### 87.15 Part 5 as built (2026-11-25)

- The test of 87.6 is `tests/test_page_outputs.py`. The folder
  `tests/page_outputs` holds `blocks.toml` (every fenced block of the
  pages that is not a block of code), `messages.toml` (the messages
  quoted in sentences, and the programs that print them), and a folder
  for each case: programs, files to read, saved answers. A block is
  found by its page and its first line. A block of a page that the
  index does not name fails the test, and so does an entry that names
  no block. The pages are not marked.
- Each program runs in a child process of its own, one after the
  other: the test process stays small. Every run carries `--replay`
  and `--dry` (but the five entries marked `dry = false`, below), has
  a limit of 120 s, and the whole set one of 1500 s.
  On a limit the child and all it started are killed (`taskkill /T` on
  Windows, its process group on Linux). The whole file takes about
  200 s on Windows.
- Counts. The pages, `reference.md` and `decisions.md` aside, hold 161
  fenced blocks that are not code. 70 are made again and compared, 2
  are made by a test in the process (`bogo uninstall`), 9 are compared
  by the example tests, 70 are not an output (commands, forms of the
  syntax, signatures, files to read), 10 are excused. 105 quoted
  messages are listed: 88 are found in what this test or the catalogue
  of 87.5 prints, 17 are excused. 30 programs of `messages.toml` print
  them: they are checked, or run on saved answers. 5 entries run with
  `--replay` and without `--dry` (below).
- Excused, with their reasons, 10 blocks: 4 of the Linux installer,
  compared by hand at the release (87.6); the text of a device; 3 that
  depend on the machine (the DSCP refusal said on Windows only, and
  the two cases of a Linux whose ICMP socket is closed); 2 short forms
  in `watch-listen.md` that leave out the file, line and source line of
  what the check prints. Their messages and hints are checked as
  quoted messages.
- Excused, 17 messages: 3 need a device that does not answer, refuses
  a login or a rollback; 1 needs a device that does not finish its
  answer; 5 are reasons a ping gives from the network or the system; 3
  need the protected store of the system (a token, the mail settings,
  `bogo login`); 4 are
  printed by the Linux installer; 1 is the old words of limit 13.5,
  for part 7.
- Decided here, where 87.6 was silent:
  1. What changes from run to run is covered on both sides by name:
     `path` (a folder of the run is shown as `...`, its signs as on the
     page, so the same text comes on Linux), `name` (a file is shown by
     its name, as `top.bogo:3:1:`), `record` (the two time columns and
     the seconds of the run record), `order` (the lines of a parallel
     loop, in any order), `clock` (a time of day), `moment` (a moment
     in the zone of the computer), `echo` (the shell: a pipe does not
     show what is typed, so each typed line is put back after its
     prompt). A line of a page that ends with `...` stands for a line
     that starts so.
  2. 87.6 says every run carries `--replay` and `--dry`, and also that
     the 4 tables of the run record and the 2 blocks with times are
     made again. Two of those cannot be made under `--dry`: the run
     record of a change under `--replay` (`changes.md`) and
     `BogoWindowError`. They were first excused, not run without
     `--dry`. Since the decision below they are made, and the line
     `--dry` prints outside a window is checked as well.
  3. A program that ends by itself on its saved answers is run: the
     examples `watch_alert` (`watch ... for 3s`, `every` with `break`)
     and `syslog_listener` (a listener on a saved file), as the example
     tests already run them. A program that would not end is only
     checked.
  4. The messages are those in code spans of the sentences, and the
     messages of the two short blocks of `watch-listen.md`. A word in
     capitals that stands for a value (`NAME`, `N`, `ROUTER`, ...) and
     `...` match any text. The list is made by hand: a message added to
     a page later is not found by the test until it is listed.
  5. `bogo uninstall` is not run as a command, since it removes the
     Bogolang that runs it. The test calls it in its process on a
     folder of the test, with the keyboard, the setting file and `sudo`
     replaced.
- Bernard, 2026-11-25: a case may run with --replay and without --dry
  where the page shows what only such a run prints. The guards:
  1. The form is allowed per entry by the mark `dry = false` in the
     index, never by default. `unsafe()` in the test refuses an entry
     that runs a program without `--replay FOLDER`, with `--save-replay`
     (which runs for real), with a `BOGO_` setting of its own, with no
     `--dry` and no mark, or with the mark and `--dry` both. A test
     checks the index with it, `make()` checks each entry again before
     it runs, and a test of its own covers each refusal.
  2. Why a replayed run sends nothing, read in the code. `--replay`
     sets `BOGO_REPLAY` (`cli.py` 106-107; the test removes any
     `BOGO_` setting of its own environment first). A change opens its
     session with `device.ssh()` (`change.py` 134, and 327 on Junos),
     which gives a `_Replay` transport under `BOGO_REPLAY` before
     netmiko is imported (`device.py` 565-567). `_Replay` reads files
     and opens nothing: its `config` and `step` answer as a device
     that takes every line (`device.py` 231-258). The backup writes no
     file under a replay (`change.py` 156-157). A webhook under a
     replay prints and returns before the stored address is read and
     before `_post` (`web.py` 351-354). A mail under a replay prints
     and returns before its settings and `_send` (`mail.py` 116-122).
     `only between` reads the time only (`flow.py` 159-166). The cases
     name a device by an address of 192.0.2.0/24, so no name is
     looked up.
  3. The five entries: the false `verify` line and the run record of
     `changes.md` (case `replay_change`, device `sw1`), the
     `BogoWindowError` block (the block of the page, `BOGO_NOW` at
     17:14 UTC), the webhook program (case `webhook`), and a change on
     Junos (the block of the page, case `junos_change`). The limits of
     the runs and the kill of the whole tree are as before.
  4. Found by the new check: the run record block of `changes.md`
     showed the table first and the two lines of the program after it.
     A run prints the program's lines first: the table comes at the
     end of the run, on the error output. The block was corrected.
- What the test found. No block made again differed from the code.
  Quoted words did: 6.9 of the reference (`Explicit "Any" is not
  allowed`, and "its words are those of the type checker"), 8.0.5
  ("for now the message is Python's"), `language.md` ("refuses in the
  words of the type checker"), and `types-and-units.md`, where `==`
  between two kinds did not name the warning of part 3. These pages
  were corrected. The code was right in each case.
- 87.7. `install.md` names the four cases in which `bogo uninstall`
  prints `To remove it:`. Tried first, as 87.7 asked: with no `sudo`
  on the system the removal raised `FileNotFoundError` and the line did
  not come. Cured in `cli.py`: `sudo` that cannot start is a removal
  that failed, and the line is printed. A test covers the four cases,
  the case with no `sudo`, and the answer yes. `tools.md` says that a
  class in `bogo shell` holds what rule 5.2.1 allows, and lists it. A
  test types such a class into the shell (`on` left out: it would open
  a listener as the class is read).
- Left for part 7, with the pages it rewrites: rule 7.3 and its block,
  which now warns; limit 13.5, whose two points are no longer true;
  limit 13.6; `not-proven.md`, "`==` between two different units is
  `False`, not refused before the run", which does not name the
  warning; the roadmap.
- Proven. On Linux, the same day: tests/test_page_outputs.py 165
  passed on its first run there, with eleven other test files that
  touch the check or the pages; the type check clean on 61 files. On
  Windows, after the decision of 2026-11-25: tests/test_page_outputs.py
  182 passed in 220 s (165, the 6 entries now checked, and the 11
  cases of the guard); tests/test_docs.py 95 passed and
  tests/test_examples.py 42 passed. On Linux, the last code, the same
  day: tests/test_page_outputs.py 182 passed, the five entries without
  `--dry` among them, with thirteen other test files (1340 tests in
  all); the type check clean on 61 files; the run left no process and
  made no file.
- Not proven: the whole suite. A block
  compared by the example tests is held by their rule, that one block
  of three lines or more of the page stands in the output. The
  messages of the type checker that the catalogue does not meet are
  not in this test.

### 87.16 Part 6 as built (2026-11-25)

- The grammar (`editors/vscode/syntaxes`). A new rule, `word-where-any`,
  marks `where` when a value stands before it and a value after it, and
  the word before is not one of 28 words of Python (`if`, `in`, `and`,
  `or`, `not`, `is`, `else`, `for`, `return`, `lambda`, `import`, `as`
  and the rest of the statement words). The injection carries it, so it
  works inside brackets. The injection no longer leaves out the inside of
  an f-string: the literals and `where` are marked in its braces. The
  text of the f-string, a text inside the braces and the format part
  (`{n:5d}`, `{x:>12}`) keep the colours of Python.
- The headers. `for` is taken on every `for` line, with no wait for the
  colon. Its target, up to the first `in`, is read as Python reads it,
  and that `in` gets the kind Python gives it on a plain `for` line
  (`keyword.control.flow.python`). This is the point "to be tried
  first" of 87.8: the candidate of the survey gave that `in` the kind of
  a test. `retry`, `every` and `watch` followed by a value open their
  header with no wait for the colon or for `every`. Followed by a
  bracket, `retry` and `every` open it only when the colon is on the
  same line, and `watch` only when `every` and a value follow on the
  same line, as in 0.1.1.
- The colouring test is in the repository: `tests/vscode_colours.js`,
  started by `tests/test_vscode_colours.py`. It runs where Node, the two
  packages `vscode-textmate` and `vscode-oniguruma` and an installed VS
  Code are found, and is skipped otherwise, with the reason. The packages
  are found as Node finds any package; `BOGOLANG_NODE_MODULES` names a
  folder `node_modules` that holds them, and is handed to Node as
  `NODE_PATH`. The Python grammar comes from the VS Code named by
  `BOGOLANG_VSCODE`, else from beside the command `code` (found, never
  started), else from the usual folders of Windows, Linux and macOS. The
  test downloads nothing. The repository holds no package and no lock
  file.
- The test holds 186 cases: the 129 of 0.1.0, with the f-string case
  turned round and its private-range address replaced by one of the
  ranges kept for documents, and 57 new ones for 87.8. It also
  tokenizes the 13 examples and fails on any token marked invalid. A
  second test, with no Node, checks that the unit list of the grammar is
  `units.UNITS`, no more, no less, longest first.
- The extension is 0.1.2: `package.json` and a line in its
  `CHANGELOG.md`. A new test of `tests/test_editor.py` says the
  changelog opens with the version of `package.json`. Its `README.md`
  says what the colours now show and what they do not. No other place
  holds the version of the extension: `tools/make_vsix.py` names the
  file after `package.json`, the installer build copies the file it is
  given, and `bogo vscode` takes the newest by its number.
- Decided here, where 87.8 was silent: the colouring script stands in
  `tests`, not in `editors/vscode/test`, where `node --test` would run
  it and the folder of the extension would carry it; `retry (3) every
  5s:` and `every (5min):` on one line are marked, which 0.1.1 did not
  do; `watch` followed by a value opens its header without `every` on
  the same line, while `watch (x)`, `watch - 1` and `watch and x` stay
  Python.
- Proof that no right colour became wrong. The 186 cases on the grammar
  of 0.1.1: 162 pass and 24 fail, each of them a case of 87.8. On the
  new grammar the 186 pass, and the 162 give the same scopes, token for
  token. The test of 0.1.0, outside the repository, on the new grammar:
  128 of 129 pass; the one that fails is the f-string case that 87.8
  turns round. Every token of the 13 examples and the 344 conformance
  programs was compared between the two grammars: 87 tokens in 43 files
  differ. All are of 87.8: the `in` of 23 `for` lines; literals inside
  f-strings; `where` in a comprehension; the words of a header on its
  later lines; and five headers 0.1.1 missed (`watch 1 + 1 for 1s`,
  `retry 2: print("x")`, two `retry` headers in brackets, one after a
  `\`).
- Checks on Windows: `tests/test_editor.py` and
  `tests/test_vscode_colours.py` in one process, 19 passed, with the
  packages given and VS Code 1.147. Without them the three reasons of a
  skip were seen: no Node, no packages, no VS Code.
- Limits left, said in the README of the extension: a header that opens
  with `retry (`, `every (` or `watch (` and goes on over lines; a word
  inside a statement that is the first word of its line, as `where` on
  the second line of a list or `timeout` after a line that ends with
  `\`. The test holds a case for each, so a change shows.
- The extension file was made the same day, on Bernard's word, with
  `tools/make_vsix.py` into a plain folder outside the repository and
  outside the temporary folder (under the temporary folder `vsce`
  stops, the fault of 61.1). It holds 14 entries, version 0.1.2, the
  two grammar files, no package and no test file. It is made again at
  the release, part 8.
- Seen by Bernard in a real VS Code window, the same day, on a sample
  file of seven parts: a literal inside the braces of an f-string is
  coloured, and a width such as `{limit:>12}` is as before; `where` in
  a comprehension is coloured; `where` and `parallel` as plain names
  are not; in a header cut inside brackets, `where`, `parallel` and
  `every` keep their colour on the second line. The two limits show as
  said: `where` as the first word of a line after a `\` has no colour,
  and `retry` before a bracket that goes on over lines has none.
  Bernard accepted the limit of a word that is the first word of a
  later line as a stated limit of 0.1.2.
- Not proven: the test reads the Python grammar of one VS Code, 1.147
  on Windows; another version may colour Python another way. On Linux
  the test was started on the test VM and skipped, since the VM has no
  Node: the colours are proven on Windows only. One theme was looked
  at.

### 87.17 Part 7 as built (2026-11-25)

- The pages changed. The reference: rule 6.6.1 (an `Untyped` object
  found by its type, a warning in edition 2027), rule 7.3.1 (the
  warning of `==`, `!=`, `in` and `not in`, with its words), limits
  13.5 and 13.6 written again, and a new limit 13.16 (a class made
  from a quantity, and a side that is a choice of two kinds).
  `language.md`: an item taken from a list of `Untyped` objects needs
  its type. `vscode.md`: the Colours row names what 0.1.2 adds, the
  three cured limits are gone, the two left are stated, with the advice
  of Bernard of 2026-11-25 and an example: cut a long header inside
  brackets, not with a backslash. `not-proven.md`: `==` names the
  warning, and a line on the colours. `roadmap.md`: the bullets of
  0.1.2 say what was built; the version is still a plan, with its date.
- The numbers. No limit went away whole, so 13.5 and 13.6 keep their
  numbers and say what is left. The new rules take free numbers under
  their rule (6.6.1, 7.3.1), as 8.0.1 and 10.4.1 do, and the new limit
  takes the next free number (13.16). Every place that cites 13.5 or
  13.6 stays true: the roadmap, the conformance case
  `f98_statement_shares_line` (13.5 still names 8.0.5), and the
  docstrings of `tests/test_design70_independent.py` and
  `tests/test_untyped_by_type.py`, which say what the tests were
  written from.
- Two conformance cases, as 87.9 asks: `t33_untyped_item_warning`
  (6.6.1, 13.6) and `q44_equal_kinds_warning` (7.3, 7.3.1), each with
  its warnings at their lines and the output of the run. Checked and run
  by hand on Windows with the words of the runner; the runner itself was
  not run (it runs on Linux). The four tests of the runner that read
  only the headers and the reference pass. the owner's private guide counts 343 cases.
- Found by trials beyond what 87.11 to 87.16 say:
  1. 87.10 point 5 asked for one line in section 13 on a class made
     from a unit. It was not there. It is 13.16.
  2. The kinds of 7.3.1 are not only units and addresses: every public
     class of `units.py` and `net.py`, so also `MAC`, `Intf`,
     `VlanSet` and `ClockTime`. The rule says "the types of the
     literals of section 4".
  3. `5 s` keeps its own words inside a header written over several
     lines. What keeps Python's words is a number whose unit stands on
     the next line inside brackets (`(5` then `s)`), header or not, and
     a statement that shares its line when its header runs over several
     lines (`this is not valid syntax`, or Python's own text). 13.5 says
     so.
  4. A value given to an attribute, `self.first = things[0]`, gets no
     warning by type. 13.6 says so.
- Every bogo block of the pages was checked: only the block of rule 7.3
  warns, on `20Mbps == 5s`, which it shows on purpose. It is kept, and
  7.3.1 quotes the warning. The new block of `vscode.md` passes the
  check; its colours were read with the grammar of the repository and
  VS Code 1.147 (`where` and `parallel` coloured after a cut inside
  brackets, `where` not coloured after a cut with a backslash).
- `tests/page_outputs`: 11 quoted messages more, each printed by a
  program or met in the catalogue; two programs more (`kinds.bogo` with
  the plain file `oldpkg.py`, `unit_space.bogo`); `the type check
  refuses this line:` excused on the reference and the roadmap, since
  the catalogue fails on it by design; the excused old words of 13.5
  removed. No block of output was added, moved or removed.
- `docs/reference.md` is the same as `tools/make_reference.py` makes
  it: no text of a built-in name changed.
- Checks on Windows, after the last change, one file per process:
  `tests/test_docs.py` 96 passed, `tests/test_page_outputs.py` 193,
  `tests/test_examples.py` 42, `tests/test_message_catalogue.py` 112,
  `tests/test_vscode_colours.py` with `tests/test_untyped_by_type.py` 33.
- Left for part 8: the heading of section 13 and the third line of the
  reference still say version 0.1.1, as the other places of the version.
- Not proven: the two new conformance cases through the runner, and the
  whole suite. The colours were seen in one VS Code, on Windows, with
  one theme.
- On Linux, the same day, the last code: `tests/test_conformance.py`
  347 passed, the two new cases among them, with thirteen other test
  files that touch the check or the pages, 0 failed; the type check
  clean on 61 files.

### 87.18 The whole suite before the release (2026-11-25)

- The whole suite at 3a486c6, 100 files. On Linux: 13,550 passed, 6
  failed, 111 skipped. On Windows: 13,554 passed, 6 failed, 107
  skipped. The same 6 failed on both, all in two proofs of the parser:
  5 in `tests/test_front_proof.py`, 1 in `tests/test_writer_proof.py`.
- Cause A, 4 of the 6. The block that part 7 added to `docs/vscode.md`
  (87.17) is a header written over two lines, with `where` and
  `parallel` on the second line. Reading it is the lift of 13.2 (76.15,
  76.18 point 8). The 0.1.0 oracle cannot read it, so the front, `fmt`,
  the shell and the writer differ there, as wanted. The cure is the one
  the conformance cases f66 and f69 to f78 got: an entry of `ALLOWED`
  for each line that differs, with the reason of 76.15 and 76.18 point
  8 and the new text. In `tests/test_writer_proof.py`: lines 2 and 3 of
  the block `vscode.md:68`. In `tests/test_front_proof.py`: the same two
  lines for the front, line 3 for `fmt` and line 2 for the shell, each
  with its new reading. Its test of the table asked that each entry
  names a file of the repository, which a block of a page is not.
  Decided by Bernard on 2026-11-25: that test takes a block of a page by
  its page and the line where the block opens (`vscode.md:68`). The page
  must be in `docs`, and a checked bogo block must open at that line, as
  the proof's own corpus of the pages finds the blocks. The test is
  stricter for those entries; every other entry keeps its rule.
- Cause B, 2 of the 6. Part 4 (87.14) made `checker._syntax` read the
  `.bogo` text again from the disk, to find three shapes (a unit after a
  space, a statement that shares its line, the edition line). The proof
  of the places calls it with a text and a path that is not on the disk,
  so it failed. A user could not meet it: the one caller in the check
  reads the same file, or the text the editor gave, just before. The
  cure: `Source.lines` gives the lines of the `.bogo` text the check
  already holds (the writer's map keeps them), and `_syntax` uses them.
  The disk is not read a second time. The two other places of the
  check that read the file again for a shown line (the name in the hint
  of None, and the hint of a lambda) take `Source.lines` too. On the
  tests of the messages, the catalogue and the check, every line they
  read was the same as before.
- The lesson. A part that touches the check or the pages also runs the
  proofs of the parser (`tests/test_*_proof.py`). Part 4 and part 7 ran
  the tests of their own work, and the proofs were left to the whole
  suite.
- The second whole runs, the same day, with the cures: on Linux 13,556
  passed, 0 failed, 111 skipped in 100 files; on Windows 13,559 passed,
  1 failed, 107 skipped. The type check is clean on 61 files on both.
  The four changed files had the same fingerprints on both systems.
- The one failure on Windows is the example `watch_alert` in
  `tests/test_examples.py`: it printed `loss 50pct for 3s` where the
  page shows `for 2s`. Run alone three times just after, it passed
  three times, as in the first whole run and in every run on Linux.
  The example counts real seconds between its turns, and the PC was
  slow in that run. It is a weakness of the example under load, not of
  the cures. Bernard, the same day: it is cured before the release.

### 87.19 The example watch_alert no longer depends on the speed of the PC (2026-11-25)

- The cause, in the code. Under `--replay` only the answers of the
  pings are saved. The clock stays real. An `every` block sleeps its
  period on the real clock (`flow.py` 170-177), as 29.11 says. `alert
  when` reads the time of each turn with `clock.now_utc()` (`flow.py`
  216). It raises only when `now - since` is at least the time given
  (`flow.py` 222), and `lasted` is that real difference, rounded to the
  tenth of a second (`flow.py` 232-233, 62 point 7).
- Why it moves. In the example the time given (`hold = 2s`) is exactly
  two periods of `every 1s`. At the third turn the difference is 2
  seconds, plus the small lateness of the sleeps, minus how much later
  the first turn read the clock than the third. When the first turn is
  slower by a few hundredths of a second, the difference is just under
  2 seconds: the alert waits one more turn and says `for 3s`. When a
  turn is late by a larger part of a second, it says `for 2.4s` or so.
- Chosen cure: the shown number is covered (choice b of the brief). By
  design `lasted` is real time ("from then to now", 29.3), and a replay
  still waits its periods (29.11). The replay has no clock of its own:
  `BOGO_NOW` fixes one moment, so the clock stops. Tried: with it the
  alert never raises, since `now - since` stays 0. So it cannot serve.
  A replay that counts its turns from saved times would change what a
  user sees (choice c). It was not needed, and not built.
- What is built. `tests/test_examples.py`: `_LASTED` makes the number
  at the end of an `ALERT ... for` or `CLEAR ... after` line the same
  on both sides of the comparison, as the `clock` cover of 87.6 does
  for a time of day. `docs/watch-listen.md`: after the block, three
  lines say that `a.lasted` is measured on the clock of the computer
  and can read `2.1s` or `3s` on a slow or busy computer. The block
  itself is unchanged.
- The proof, with a made delay. A stand-in `sitecustomize` (in a
  scratch folder, not in the repository) wraps `__bogo_alert__` so that
  the first call of each host sleeps 20 ms before the clock is read.
  Without delay: `for 2s`, the old and the new test pass. With 20 ms:
  `for 3s`, the very line of 87.18; the old test fails, the new one
  passes. With 300 ms: `for 2.4s`; the old test fails, the new one
  passes. So 40 ms of lateness of the first turn is enough. A small
  test that does not sleep keeps the point:
  `test_a_late_turn_still_agrees` (`2s`, `2.4s` and `3s` agree, a loss
  of `40pct` does not).
- The same weakness elsewhere, looked for in `examples`, the blocks of
  `tests/page_outputs/blocks.toml` and `tests/test_examples.py`:
  1. The `watch` block of `docs/watch-listen.md` (made again with the
     cover `clock`): its times of day are covered in
     `tests/test_page_outputs.py`. `tests/test_examples.py` never
     compares it: it needs one block of the page to agree, and that is
     the alert block. Its `3 readings` depends on the real clock too
     (`watch.py` 243-259), but only when one turn takes more than a
     second. A late turn alone cannot add a reading. Not cured; it did
     not fail.
  2. The run record blocks (`changes.md`, `devices.md`,
     `first-program.md`, `tools.md`): the moments and how long a
     command took are covered by `record`.
  3. The syslog listener block: its moments are covered by `moment`;
     under a replay it reads a saved file and ends, so its counts come
     from the file.
  4. `snapshot_compare` prints the time of its snapshots and is not
     compared (the note beside `SHOWN`).
  5. The times of the pings (`ms`) in `reach.md` and
     `first-program.md` come from the saved answers, not the clock.
  No other example uses `every`, `watch`, `alert when` or `wait`.

### 87.20 The ping message that came inside a traceback (2026-11-25)

- The point. 80.4, found by the trials, point 2: where the system
  `ping` cannot run, the right message of 78.3 comes inside a traceback
  of Python. It was left for 0.1.2 and not taken up in 86 or 87. Looked
  at again here: it was still there.
- Where it is met. A Linux whose ICMP socket is closed to the user,
  and whose `ping` command cannot run either, as in the container of
  78.3. A program run with `bogo run` that calls `ping`, `ping_all` or
  `scan` without a port. `trace` is not met: it sends UDP probes there.
  A `watch` is not met: it shows an error of a turn on its own line.
- The cause, in the code. `reach._run` raises the `RuntimeError` of
  78.3 (`reach.py` 75). On that way the pings run in a pool of threads
  of Python (`reach.py` 350, and 591 for `scan`). The pool raises the
  error again in the program, with the lines of its own files
  (`concurrent/futures`) between the program's line and the error. The
  run drops the lines of Bogolang from a traceback (`_exec._own_frames`),
  but not those of Python's pool. So the user saw six lines of Python's
  files after the line of the `.bogo` file. Every other error of a
  built-in shows the line of the `.bogo` file, then the error.
- Observed before the cure, on Windows, with stand-ins for the socket
  test and for the system `ping` (nothing was sent): the note of 58.6,
  then `Traceback`, the line of `main.bogo`, six lines of
  `concurrent\futures\_base.py` and `thread.py`, then the sentence of
  78.3.
- The cure. `_exec._own_frames` also drops the lines of Python's pool
  that come after the program's last own line. The user now sees the
  note, `Traceback`, the line of the `.bogo` file, and the sentence of
  78.3, as for a wrong input of `ping`. One place, so `bogo test`, which
  shows a failed test through the same function, gets it too.
- Whose display changes. An error raised by a built-in through a pool:
  the two errors of the system `ping` (could not run, was not found) in
  `ping`, `ping_all` and `scan`; and a fault inside a built-in that runs
  in a pool (`scan`, `audit`, `topology`, the probes of `icmp.py`),
  where the pool's lines followed nothing of the program. Not changed:
  a fault of the program's own code. Where the program runs its own
  pool, its own line closes the traceback, so the pool's lines before
  it stay, as today. A test says so with a `KeyError`.
- Not changed: `bogo shell`. It shows the whole traceback of Python for
  every error, as `code.InteractiveConsole` does (inferred from the
  code, not run here).
- Tests. `tests/test_ping_cannot_run_independent.py`, 4 tests, written
  from 78.3 and `docs/reach.md` before the cure. Before the cure 2
  failed. A child process runs the program with a stand-in for the
  socket test and a stand-in for `subprocess.run` that answers as the
  `ping` of 78.3 and asserts that only `ping` is started. The two
  blocks of `docs/reach.md` for this case stay excused in
  `tests/page_outputs/blocks.toml`, since only such a Linux makes them,
  and their reason now names the test that compares them.
- Not proven. The real case on a Linux that has it: what its `ping`
  prints, and its code, may differ from the stand-in. The stand-in
  follows 78.3.
- Bernard, 2026-11-25, later the same day: the shell is cured in
  0.1.2 too. See 87.21, which replaces the point above.

### 87.21 An error in the shell is shown as a run shows it (2026-11-25)

- The decision. Bernard, 2026-11-25: in 0.1.2, an error in
  `bogo shell` is shown in Bogolang's form, as a run shows it. It
  replaces his word of 87.20, which left it for 0.2.0.
- The cause, in the code. `Shell` is a `code.InteractiveConsole` and
  did not change how it shows an error. Python's console prints every
  line of the traceback: the line typed, then the lines of the inside
  of Bogolang (`reach.py` and the like) and of Python's pool of threads
  (`concurrent/futures`). It also prints a chained error in full, with
  "During handling of the above exception, another exception occurred",
  and a Bogolang error class with its module, as
  `bogolang.acl.AclError`.
- Observed before the cure, on Windows, through a pipe: `ping(192.0.2.1,
  count=0)` showed the line `<shell>`, three lines of `reach.py` with
  their code and marks, then the error. Where the system `ping` cannot
  run (the stand-ins of 87.20, nothing sent), the shell showed the line
  `<shell>`, then 13 lines of `reach.py` and of `concurrent\futures`,
  then the sentence of 78.3.
- The cure. One way to show a run error, used by both. The lines of
  `_exec.main` that print the error became `_exec.error_text(e)`: the
  header, the own lines (`_own_frames`, with the cure of 87.20), then
  the error line without the module of a Bogolang error class, through
  `for_packed`. `_exec.main` prints it. `Shell.showtraceback` shows it
  too. Before, it drops the first line of the traceback, the console's
  own call in `code.py`, as Python's console does, and keeps the error
  in `sys.last_exc`, as Python's console does. The function lives in
  `_exec.py`: the shell imports that module already, and a run loads
  nothing more.
- What the user's own lines are, in the shell. The lines typed there
  (file `<shell>`) and those of a file the user imported. Python shows
  each line of `<shell>` by its place only, with no code under it
  (observed; inferred: the typed text is kept nowhere Python's
  `linecache` can read it). This stays as it was.
- What changes for a user. An error raised inside a built-in shows the
  header, the line `<shell>` and the error, as `1/0` did already. A
  Bogolang error class is named without its module: `AclError: not
  certain`. A chained error shows its last part only, as a run does:
  a run prints the traceback and the error line of the error that
  ended it, and drops the parts "During handling of the above
  exception" and "The above exception was the direct cause".
- What stays. A function typed in the shell that fails still shows
  its line (`File "<shell>", line 2, in first`). A file the user
  imported still shows its lines, with the code and the marks. The
  note of 58.6 before a ping still comes first. A syntax error goes
  through `showsyntaxerror`, which shows no inner line, and is not
  changed. KeyboardInterrupt and every other error that is not an
  `Exception` keep the form of Python's console. `exit` and
  SystemExit leave the shell as before. The shell goes on after an
  error. The output of a run does not change by one character: seven
  failing programs (a division by zero, a refused `ping`, `AclError`,
  a chain with `from`, a chain without it, a fault in the program's
  own pool, `SystemExit` with a text) printed the same bytes before
  and after.
- Tests. `tests/test_shell_errors_independent.py`, 10 tests, written
  before the cure from the behaviour wanted. Each feeds a shell through
  a pipe that ends, with a timeout that kills every process it
  started, and with the stand-ins of
  `tests/test_ping_cannot_run_independent.py` (nothing is sent).
  Cases: `1/0`; `ping(192.0.2.1, count=0)`; the ping of 87.20, with and
  without brackets; a function typed in the shell; a helper file
  imported; `AclError`; a chained error; a syntax error; the shell
  goes on after two errors. Each asserts that no line names a file of
  the package or of `concurrent/futures`. Before the cure 6 failed.
- Not proven. How it looks at a real keyboard is the owner's to see.
  Ctrl+C on a running line is not tested here. A `sys.excepthook`
  set by the user in the shell is no longer called for an error of a
  typed line.

## 88. The release of 0.1.2 (2026-11-25)

Bernard answered "1-3 Yes" on 2026-11-25 to three points:

1. Part 8 follows the steps of 80.1.
2. The Windows trial of step 5 is run on the build PC, as an upgrade
   trial of his own installed 0.1.1. The state of the PC is saved
   before and compared after.
3. The missed point of 80.4 is cured first. That is 87.20.

### 88.1 The order

1. The version number, in the three files `docs/releasing.md` names,
   and the lines of the pages that name the present version. A line
   that speaks of 0.1.1 as an older version keeps it. The roadmap says
   "Released" for 0.1.2, with no date: the page is carried inside the
   installer, and the day of the upload is the owner's.
2. The tree is frozen. Everything below is built from that one tree,
   and the commit holds it.
3. The extension file, then both installers, each with its own proof
   (`tools/check_install.py`) before the installer file is made.
4. Each installer on a clean place: installed, tried, installed over
   itself, removed, with the place left as before.
5. `bogo upgrade` from 0.1.1 on both systems (73.6). The 0.1.1 that is
   upgraded is the published installer. The address it is given is a
   folder served on the machine itself (`BOGO_RELEASES`, 127.0.0.1),
   so nothing leaves the machine. On Windows it is Bernard's own
   installed 0.1.1 on the build PC (point 2 above).
6. The trial of 78.3 again, with the 0.1.2 installer, in the container
   kept for it.
7. The full suite on Windows and on Linux, and the type check, on the
   frozen tree.
8. The sums (`tools/make_release.py`).
9. The owner's acts: the commit is shown to him; the upload; the site.

The builds come before the full suite: a build is the step most likely
to ask for a change, and a change means the suite runs once more.

### 88.2 Step 1 as done

The model was the commit that set 0.1.1 (d2201a5): the same kinds of
line were changed, and the same kinds were left.

Changed:

- `bogolang/__init__.py` and `starter/pyproject.toml`: 0.1.2.
  `editors/vscode/package.json` and its `CHANGELOG.md` were already at
  0.1.2 (part 6). They were checked, not changed.
- `README.md`, `docs/install.md` and `docs/not-proven.md`: "Version
  0.1.2 is an early version".
- `docs/README.md`: the pages describe 0.1.2; the line of the roadmap
  says what 0.1.1 and 0.1.2 changed.
- `docs/install.md` and `docs/check-an-installation.md`: the names of
  the two installer files, the line `Bogolang 0.1.2, engine Python
  3.15`, and the name to remove in "Apps" of Windows.
- `docs/tools.md`: the line of `bogo version`.
- `docs/language-reference.md`: "Bogolang version 0.1.2" and the
  heading "13. Limits of version 0.1.2".
- `docs/roadmap.md`: the opening names 0.1.1 and 0.1.2; 0.1.2 is
  "Released" in the table; its section is headed "(released)", opens
  with "Version 0.1.2 holds:" and gains a bullet for 87.20 (the ping
  message with no lines of Python's files) and one for 87.21 (an error
  in `bogo shell` shown as a run shows it). `docs/tools.md` gains the
  same point in the list of the shell. The dates of the later versions
  did not move.
- `tests/page_outputs/blocks.toml` and `messages.toml`: the block and
  the two quoted texts `Bogolang 0.1.2, engine Python 3.15`, and the
  block `sh bogolang-0.1.2-linux-x64.run`.

Kept on purpose, since each speaks of 0.1.1 as a past fact:

- "since 0.1.1" in `docs/install.md`, `language.md`,
  `types-and-units.md` and `vscode.md`.
- What was tried with 0.1.1 on real equipment: `docs/changes.md`,
  `devices.md`, `not-proven.md`, and the 0.1.1 section of the roadmap.
- What was measured or tried with the 0.1.1 installer: 364 MB in
  `docs/install.md`, the trial on Rocky Linux and `bogo upgrade` from
  0.1.0 to 0.1.1 in `docs/not-proven.md` and the roadmap. Nobody has
  measured or tried them with 0.1.2.
- "Four limits of 0.1.0 were lifted in 0.1.1" in the reference.
- The row of the roadmap "The third, as from 0.1.0 to 0.1.1": an
  example of what the number means, still true.
- The 0.1.1 entry of the extension's `CHANGELOG.md`.
- `DESIGN.md` and `docs/decisions.md`: history.

`docs/reference.md` was made again with `tools/make_reference.py`: it
did not change. No test or tool holds the version as a text but the
index of the pages; the others read `bogolang.__version__`.

### 88.3 What was built and tried (2026-11-25)

The tree was frozen at `1703b61`. The scan for private words found 0.
Everything below was made from that one tree.

| Step | Observed |
|---|---|
| The extension file | `bogolang-0.1.2.vsix`, made with `tools/make_vsix.py`, sha256 begins 8fc3a52f |
| The Windows installer | `bogolang-0.1.2-windows-x64.exe`, 54 305 777 bytes, sha256 43db531e4c7152170769fcc08ec173cc02d3212ae9bde564d83a1ed3ee59c5f7. Its proof: "PASSED: nothing from outside was used" |
| The Linux installer, first build | The same proof, passed. But every page, every example and every `.py` file of the package carried Windows line ends (CR LF). Not kept |
| The Linux installer, second build | `bogolang-0.1.2-linux-x64.run`, 73 517 137 bytes, sha256 d4c4c5af77bcd0ff84d2a9b851dd1a75e66fa40c857715c88aa996470f30d8e0. The same proof, passed. No text file holds a CR, counted on the Linux side |
| `binutils-2.45.tar.xz` | The same file as in the release of 0.1.1: 27 868 232 bytes, sha256 c50c0e7f9cb188980e2cc97e4537626b1672441815587f1eab69d2a1bfbef5d2 |
| The sums | `SHA256SUMS`, made by `tools/make_release.py`: "3 files, 2 installers", no warning |
| The full suite, Windows | 102 files, 13 575 passed, 0 failed, 107 skipped |
| The full suite, Linux | 102 files, 13 571 passed, 0 failed, 111 skipped |
| The type check | `mypy --strict` clean on 61 source files, on both |

Why the first Linux build had CR LF: its source was made with
`git archive` on the PC, and git there has `core.autocrlf=true`. Git
then writes Windows line ends into every text file of the archive,
though the repository stores them with LF. The published 0.1.1 had the
same fault. The second build was made from
`git -c core.autocrlf=false archive`. The first count, made on the PC,
had said there was no CR: the pipes of Git Bash hide it.

The trials, each an upgrade from the published 0.1.1, with the release
served from a folder on the machine itself:

| Trial | Observed |
|---|---|
| Linux (Rocky Linux 9.4, a container with no network card), once per build | Passed both times. `bogo upgrade` in about 8 seconds; the thirteen examples; `bogo pack`; the real ping message in a run and in the shell, with no line of Python's files; the installer over itself; removal; a fresh install |
| Windows, Bernard's own installed 0.1.1 on the build PC, `BOGO_RELEASES` set to an address of the machine itself | Before: all 11 551 files of the published 0.1.1 were there, with the same sums. `bogo upgrade --check`, then `bogo upgrade --yes`: the download, its sum right, the installer started. Its window waited for a person. It was closed and the same downloaded file was run with `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART`. It ended clean in 58 seconds |
| Windows, after the upgrade | `bogo version` says 0.1.2. All 11 612 files of the build are there, with the same sums. The 24 pages equal the frozen tree, line ends set aside. 39 commands on the thirteen examples, all clean. The four new messages and the error of the shell as approved. The proof of own resources on the installation: PASSED. Five requests to the release, all from 127.0.0.1. The PATH, the Start menu shortcuts and the file types did not change |

The Windows trial was served this `SHA256SUMS`. The Linux trials were
served one made the same way from the two Linux files only; its two
lines are the same as the two Linux lines here.

Bernard, 2026-11-26, about 07:03 WAT: he opened `bogo shell` of the
installed 0.1.2 and saw its banner "Bogolang 0.1.2 shell. Device
access is read-only. Type exit to leave." He did not show an error
line.

Found by the work:

1. For the next release: make the source of the Linux build with
   `git -c core.autocrlf=false archive`, and count line ends on Linux
   only.
2. As in the trial of 0.1.1, `bogo upgrade` on Windows starts the
   installer with its window, and with no person it waits.
3. The command of the Windows build is now written in the private
   record of the release.

Not proven:

- A person following the pages of the Windows installer by hand during
  an upgrade.
- That the Windows upgrade removed the old pages and examples. They
  have the same names in 0.1.1 and 0.1.2, and no marker file was put
  in the installation. The Linux trials showed it with a marker.
- The line ends inside the Windows installer were not counted. CR LF
  is the native form there.
- The colours of the extension in other versions of VS Code, in other
  themes and on Linux.
- The size of the layout of the Linux build, 445 MB against 384 MB for
  0.1.1, was not looked into.

Not done yet, Bernard's acts: the upload of the four files in Admin,
Releases; the site.

Done on 2026-11-26, on Bernard's word: the site was refreshed from
`1703b61`, with its French, and pushed. The release 0.1.2 was made on
the site with the site's own commands, first as "preview"; the files
were sent and the site's sums were the same as `SHA256SUMS` here; then
0.1.2 was set to "current" and 0.1.1 to "end of life". The address
`/downloads/latest/SHA256SUMS` then gave the three lines of 0.1.2. Not
done: a download of an installer from the live site and its install.

## 89. Version 0.2.0: the editor and the release (design, 2026-11-26)

Approved by Bernard on 2026-11-26 (the decisions are at the end). Nothing of it is built on
that day. It holds what 0.2.0 holds by the plan (`ROADMAP.md`
of the private folder, section "0.2.0") and adds no feature. The facts marked "Observed" come
from the code as it stood at `1703b61` plus the release commits, read on 2026-11-26, and from
small trials made outside the repository. "Inferred" marks what was not seen.

The budget of the plan: 30 project days (3 design, 14 building, 4 independent tests, 2 release,
7 reserve), from Thu 26 Nov 2026 to the release on Wed 20 Jan 2027.

### 89.1 What stays and what changes

- No new built-in name, no new statement, no change of meaning. A program that passes the check
  of 0.1.2 passes the check of 0.2.0.
- New: the command `bogo lsp` (the language server), a page for other editors, a signature on
  each installer of a release, a proof project for `bogo pack`, a measured account of the Linux
  installation.
- The extension keeps its commands: the two run commands, "Format Document" through
  `bogo fmt --stdin`, the starting pieces, the colours (the grammar stays as it is).
- `bogo check --json` and `bogo fmt --stdin` stay, with their contract of 65.1, for any tool.
- Rules that bind every part: only Python's public interfaces; the type checker's own objects
  are read in `typemap.py` only (87.11); everything the server uses is carried by the installer;
  tests contact 127.0.0.1 only; no secret in any file.

### 89.2 Measured first: the time and the memory of a check

Trials of 2026-11-26 on the build PC, with the `.venv` of the repository, on copies of three
examples (79 to 89 lines) in a scratch folder. The shared cache of the type check was warm: a
first round had already checked them. A cold check was not measured.

| How the check ran | report_chart | address_plan | syslog_listener |
|---|---|---|---|
| `bogo check FILE`, a new process each time (3 runs) | 1.47 to 1.53 s | 1.51 to 1.89 s | 1.58 to 1.74 s |
| `bogo check --json --stdin FILE`, as the extension calls it | 2.76 s | 1.84 s | 1.91 s |
| Inside one process kept alive, the same build function (3 runs) | 0.62 to 0.92 s | 0.63 to 1.21 s | 0.58 to 0.89 s |

- Observed: importing `bogolang.cli` and `bogolang.checker` took 0.17 s, `mypy.build` 0.19 s.
- Observed: one process that checked report_chart 30 times grew from 13 MB to 63 MB after the
  first check, 279 MB after 10 and 758 MB after 30: about 24 MB more for each check. The time
  of a check stayed at 0.5 to 0.7 s.
- Inferred: the cause is not known. It may be the type checker's objects kept alive, or a store
  of Bogolang. The note of the private guide ("each check adds memory and the 4 GiB test VM
  kills a process that holds about 130 of them") says the same of the test suite.

What follows from it: a server that checks in its own process would need about 1 GB after some
minutes of typing. 89.4 is built around this.

### 89.3 The server: how it starts, what it answers, what it is built with

**Start.** `bogo lsp`, a subcommand, speaking the Language Server Protocol (LSP) over its
standard input and output. An editor starts it once for a folder and keeps it until it closes.

- Observed: the Windows launcher starts the engine with the handles inherited
  (`tools/launcher.c:78`, `CreateProcessW(..., TRUE, ...)`) and waits for it (`:84`). The Linux
  launcher replaces itself with the engine (`tools/launcher.sh`, `exec`). So the standard input
  and output reach the server on both systems.
- Observed: the launcher uses no job object. If an editor kills `bogo.exe`, the engine under it
  keeps running. So the server must end by itself: at the end of its input, at `exit`, and when
  the editor process named in `initialize` is gone.
- The messages use the bytes of the standard output (`sys.stdout.buffer`): on Windows the text
  layer would turn each line end of the header into two signs and spoil `Content-Length`.

**Messages answered.** Version 3.17 of the protocol, the smallest set:

| Message | What the server does |
|---|---|
| `initialize` | Says what it offers: full text on each change, open and close, save; hover; completion with `.` as a trigger; definition. Positions in UTF-16, the only encoding VS Code offers. Reads `checkDelay` from `initializationOptions` (default 1000 ms) |
| `initialized`, `shutdown`, `exit` | As the protocol says. After `exit` the process ends, with code 0 only after `shutdown` |
| `textDocument/didOpen`, `didChange`, `didSave`, `didClose` | Keeps the text of each open `.bogo` file. Open and save start a check at once; a change starts one after `checkDelay` without a key |
| `textDocument/publishDiagnostics` (sent) | The mistakes of `bogo check --json`, the same words, for each file the check covered |
| `textDocument/hover` | 89.6 |
| `textDocument/completion` | 89.7 |
| `textDocument/definition` | 89.8 |
| `$/cancelRequest` | Accepted and ignored: every answer comes from memory, at once |
| Any other request | The error "method not found" (-32601). Any other notification is ignored |

The server never runs a program, never contacts the network, and writes only what `bogo check`
writes today (the folders `gen-check` and `gen`, the cache of the type check).

**What it is built with.** Observed: no protocol library is carried. `tools/versions.txt` has no
`pygls`, `lsprotocol`, `attrs` or `cattrs`, and none is in the `.venv`.

| | A: pygls with lsprotocol | B: a small loop of our own |
|---|---|---|
| What it is | The usual Python library for a language server, with the protocol types made from the specification | Read `Content-Length`, read the JSON, call one function per method, write the answer. Python's `json` only |
| New packages carried | 4: pygls, lsprotocol, attrs, cattrs | None |
| Size | Not measured (no download allowed in this design). Inferred: a few MB unpacked | About 200 lines in one module |
| Python 3.15 | Not tried. cattrs reads the inside of Python's typing and has needed new releases for new Python versions (inferred from its history). Each of the four must pass the suite on 3.15 and on each later engine | Nothing outside the standard library |
| Rule "Reuse existing tools" | Kept | Not kept for the frame of the messages |
| Rule "runs on its own resources" | Kept once carried and proven by `check_install.py` | Kept |

Recommended: B. The part written again is small, it is the base layer of the protocol (frame,
request, answer, notification) and not a tool such as Black or mypy, and it removes the one
risk that 3.15 makes real. The server is then tested against Microsoft's own client in VS Code
(89.9), which is the strongest check of a server of our own. Decision 1.

### 89.4 Where the checks run: a worker process

From 89.2: a check in a kept process costs 0.5 to 1.2 s, a new process 1.5 to 2.8 s, and a kept
process grows by about 24 MB per check. Observed also: `_run_mypy` sets `MYPYPATH` in
`os.environ` for the length of a run (`checker.py:1216-1232`) and `diag.GIVEN` is one dictionary
of the module (`diag.py:26`), so two checks cannot run side by side in one process.

| | In the server's process | A worker process, replaced after N checks | A new `bogo check` per check |
|---|---|---|---|
| Time of a check | 0.5 to 1.2 s | The same, plus about 0.4 s once in N | 1.5 to 2.8 s |
| Memory | Grows without end (measured) | Bounded: about 24 MB times N | Bounded |
| A check that fails inside the type checker | Takes the server down | Only the worker; it is started again | Only that process |

Recommended: the worker. The contract:

- The server's own process reads the messages, keeps the texts, parses each text with
  Bogolang's parser and keeps the results. It never imports mypy.
- One worker process, started from the same engine with `-I`, gets one check at a time: the
  file, and the texts of the open files (they go into `diag.GIVEN`, as `--stdin` does,
  `cli.py:336`). It answers the mistakes and the data of 89.5. Lines of JSON on its pipes.
- One check at a time. While one runs, a newer text waits; only the newest waiting text is
  checked next. A result for a text that has changed since is used for the mistakes of the
  other files only if their texts have not changed.
- The worker is replaced after 10 checks (about 280 MB by 89.2), or at once if it ends or stops
  answering for 60 s. N is a constant, measured again in part 1.
- The check takes the lock of its cache, as `bogo check` does (`checker.py:1911`). A `bogo run`
  in a terminal waits for it, at most the length of one check.

To be done first in part 1: find where the 24 MB go. If it is a store of Bogolang that can be
emptied, the worker still stays (it also guards against a crash), and N can grow.

### 89.5 Positions: from the `.bogo` text to the Python text and back

Observed:

- The writer gives one way only: a place of the Python text to a place of the source
  (`Written.place`, `writer.py:87`; `Source.place`, `reader.py:42`).
- The Python text is line for line with the source, plus one line: the import of the built-in
  names, put after the docstring and `__future__` lines (`_with_prelude`, `checker.py:255-265`;
  `_header`, `:186`). A source line `n` is Python line `n + 1` when `n` is past that header.
- Inside a line the writer keeps segments: a copied piece of the source, or a piece written for
  a literal, a header of section 8, a change block or a rule, which maps to a fixed place
  (`writer.py:60-62`, `put` at `:156`).
- The map of types answers only an exact span (`TypeMap.type_at`, `typemap.py:66`), and keeps
  the classes of a type, not its text (`ExprType`, `:26-56`).
- When a rule of Bogolang finds an error, the type checker does not run (`checker.py:1961`), so
  there is no map at all for that check.

The contract:

1. `Written.forward(line, col)`: the place in the Python text of a place in the source. For a
   copied sign, the same sign in the Python text. For a sign inside a literal or a header, the
   first sign of what it was written as. The rule that proves it: for every copied sign of a
   file, `place(forward(p))` gives `p` back.
2. `typemap.py` gains, for each expression it already reads: the text of its type in Bogolang's
   names (as the messages clean them, `_clean` in `checker.py:1313`), and for a name or an
   attribute, where its definition is (the module's file, line, column). It gains the public
   members of each class it meets, for completion. Only plain values leave the module, as today.
3. `TypeMap.at(line, col)`: the smallest expression that holds that place, with its type text
   and its definition.
4. The extra cost is measured on the largest project at hand, warm. If a check grows by more
   than 0.2 s, the design comes back to Bernard (as 87.2 guard 4).

The server keeps, for each file, the last check that reached the type checker: the text it
checked, its map and its definitions. A place in the text of now is carried to that text by
lines: a line equal in both (matched with `difflib`) keeps its columns; a line that changed has
no type. So a hover never shows the type of a text that is no longer there.

### 89.6 Hover

What is under the mouse, in this order. The first that applies answers. Markdown when the
editor accepts it, plain text otherwise.

| Under the mouse | Answer | From |
|---|---|---|
| A word of a statement of section 8 at its place (`for ... where ... parallel`, `wait until`, `retry`, `every`, `only between`, `watch`, `alert when`, `change on`, `rule`, `on`), or a part word of its header (`timeout`, `every`, `revert_after`, `per`, `as`, `from`, `matching`) | Its form in one line, one or two sentences, and the section of the reference | A new table in `docs.py`, `words()`. The parser's tree says what is a statement word at that place (`Statement.kind`, `tree.py:53-69`), so `every` as a plain name gets no such text |
| A literal (`5s`, `192.0.2.1`, `198.51.100.0/24`, `20Mbps`, a MAC) | "`5s` is a Duration", then the first paragraph of the entry of that type | The token's type (`Token.type`, `lexer.py:47`) and `docs.entry` (`docs.py:80`). Needs no check |
| A built-in name, not given another meaning in the file | Its signature and the first paragraph of its text | `docs.entry`. Needs no check |
| A name, an attribute, a call | `name: type`, or the signature of a method | The map of 89.5 |
| Anything else, or a place whose line changed since the last check | Nothing | |

When the file has a mistake: the mistakes show as today. Statement words, literals and built-in
names are still answered, since they come from the parse, which never raises (`parser.py:42`).
Types come from the last check that reached the type checker, for the lines that have not
changed. If no check of the file ever reached it, hover shows no type.

The table of `words()` must not drift from the reference: a test checks that each entry names a
heading that exists in `docs/language-reference.md` (headings 8.1 to 8.10 today).

### 89.7 Completion

- After a dot: the public members of the type of what stands before the dot, from the map. In a
  text being typed, `x.` is a mistake and is not checked; the type of `x` is taken from the last
  check, by the line rule of 89.5. Where it is not known, nothing is offered: no guess.
- Elsewhere: the names the file gives (classes, methods, fields, variables, parameters,
  imports, read from the last Python text that parsed), the built-in names (`docs.names()`,
  `docs.py:17`), the words of Python, and the statement words that may stand at that place: in
  a method, `wait until`, `retry`, `every`, `only between`, `watch`, `alert when`, `change on`;
  in the body of a class, `rule` and `on`.
- Limit, stated in the page: the names of the file are offered everywhere in it, not by scope. A
  name of another method may be offered.
- Not offered: units after a number, the parts of a header. Later, if asked for.

### 89.8 Go to the definition

| From | Goes to |
|---|---|
| A name defined in the same file | Its place, carried back by the writer's map |
| A name from another `.bogo` file of the project or folder | That file, at its place. The type checker names the generated file in `gen-check`; it is turned back into the `.bogo` file by its path under the root, and its place through that file's map. Observed: `gen-check` is emptied at each check (`checker.py:1928`), so the server keeps the map, not the folder |
| A name from a Python package | The `.py` or `.pyi` file of the package, in the project environment or the engine, as any Python editor does |
| A built-in name of Bogolang | See below |
| A statement word, a literal | Nothing |

A built-in name has Python source inside the installed Bogolang, but no `.bogo` source. Two ways:

- (a) Go to that Python file. It shows Bogolang's own code, with its helper names, in an
  installed folder the engineer could then edit by mistake.
- (b) Go nowhere. The hover of 89.6 already shows the reference text.

Recommended: (b). The reference is the authority for an engineer, not the code under it.
Decision 4.

### 89.9 The extension in VS Code

Observed today:

- `extension.js:1` says "Not a language server". It starts `bogo check --json --stdin` itself
  after a pause (`:79-80`), and `bogo fmt --stdin` for the formatter (`:128`).
- `tests/test_editor.py:159` asserts that `editors/vscode` holds no `node_modules` ("no package
  inside", 60.4). `tools/make_vsix.py` copies the folder without `node_modules` (`:33`), packs it
  with `vsce` through `npx` (`:36`), and reads back a fixed list of 9 files (`:42-46`).
- `editors/vscode/test/lib.test.js` tests the pure logic of `lib.js` with Node, with no VS Code.
  `tests/test_vscode_colours.py` needs two Node packages from outside and is skipped without them.

The usual client is Microsoft's npm package `vscode-languageclient`. Two ways:

| | A: carry `vscode-languageclient` in the extension file | B: plain JavaScript, a small client by hand |
|---|---|---|
| What changes | `package.json` gains one dependency with its exact version and a `package-lock.json`. `make_vsix.py` installs it into its working copy (`npm ci --omit=dev`) before `vsce`, and checks its files in the result. The repository still holds no `node_modules`, so the test of `:159` stays true, but its words "no package inside" change: the file carries one | `lib.js` gains the frame of the messages; `extension.js` registers hover, completion and definition and passes them on. No new download |
| Size | Not measured. Inferred: under 1 MB in the file. The package brings a few packages of its own with it; their number is counted when the file is first made | A few KB |
| Download on the build machine | One more, beside `vsce` itself | None |
| Tests | The client is Microsoft's; our part is a few lines | Our client needs its own tests (Node, as `lib.test.js`) |
| What it proves of the server | The server against the reference client | The server against our own client only |

Recommended: A. It reuses the tool made for this, and it puts our own server (89.3, way B) in
front of the reference client, which is what other editors also follow. Decision 2.

Either way:

- The mistakes come from the server. The extension no longer starts its own check while the
  server runs: two checks per pause would wait on the same lock. If `bogo lsp` cannot start (an
  older Bogolang, a `.cmd` wrapper), the extension falls back to its check of today and says
  so once in its output channel.
- Kept: the run commands, the formatter, the starting pieces, the grammar, the setting
  `bogolang.command` read from the machine only, and "off in a folder that is not trusted"
  (65.3).
- The extension becomes 0.2.0, with its `CHANGELOG.md`.
- Observed for the Marketplace: `package.json` names the publisher `bogolang`. The publisher is
  created by Bernard on his account. If that name is taken there, the line must change before the
  file is made.

### 89.10 Other editors

One page, `docs/editors.md`: how to start the server (`bogo lsp`, standard input and output),
how to give `.bogo` files their kind, and the limits (no Bogolang colours outside VS Code: the
grammar is VS Code's own format). Two examples, chosen because their client is built in and
needs no plugin:

- Neovim 0.11 or later: `vim.filetype.add` for the extension `bogo`, then `vim.lsp.config` with
  `cmd = { "bogo", "lsp" }` and `filetypes = { "bogo" }`, then `vim.lsp.enable`.
- Emacs 29 or later: a mode for `.bogo` files, and one entry in `eglot-server-programs` that
  maps it to `("bogo" "lsp")`.

What would be proven: the server against a test client written in Python from the protocol
(both systems), and against VS Code. What would not: Neovim and Emacs. No editor is installed
or tried without Bernard's word. A portable copy of each, placed in the trial folder and
removed after, would prove the two pages. Decision 5.

### 89.11 The signed release

Observed:

- `bogo upgrade` reads `SHA256SUMS`, takes only lines of the exact shape of an installer name
  (`upgrade.py:25`), downloads the installer and compares its SHA-256 sum (`:85`). Its own text
  says a signature is needed (`:5-7`).
- `cryptography` 50.0.2 is carried (`tools/versions.txt:12`). It comes in through paramiko 3.5.1,
  whose installed metadata asks for `cryptography>=3.3` and `pynacl>=1.5`. Bogolang already
  imports it in `checks.py:279`. PyNaCl 1.6.2 is carried too (`:48`).
- Tried in the `.venv`: an Ed25519 key made, a text signed and verified with `cryptography`. The
  signature is 64 bytes.
- `tools/make_release.py` writes `SHA256SUMS` over every file of the folder but itself (`:24`).
- **The site does not serve that file.** It builds `SHA256SUMS` from its own table of uploaded
  files at each request (`app.py:503-506` of the site). So a signature over the bytes made by
  `make_release.py` could fail on the bytes served, by order or by a file more or less.

What is signed: each installer on its own, through its line. For the installer `NAME` with the
sum `DIGEST`, the signed text is the line `DIGEST  NAME` and a line end, the digest in small
letters and two spaces, as `make_release.py` writes it. The signature is a file `NAME.sig`
beside the installer, published as one more file of the release. It holds one line per key:
`ed25519 KEYID SIGNATURE`, the signature in base64, `KEYID` the first 16 hex signs of the
SHA-256 of the raw public key.

- Why a line and not the file: the line binds the name, so the version, to the sum. It does
  not depend on how the site orders its list. The 70 MB file is not read twice.
- Algorithm: Ed25519, through `cryptography`. Nothing new is carried.
- The public keys: one constant in `upgrade.py`, `KEYS`, a map from `KEYID` to the raw public key
  in base64. It may hold two keys during a change of key.
- `make_release.py --sign`: writes the `.sig` of each installer first, then `SHA256SUMS` over
  every file, the `.sig` files included, so the site's push (which sends what `SHA256SUMS`
  names) carries them. It verifies each signature with `KEYS` before it ends.
- Where the private key is: a decision for Bernard (decision 7). It never enters a file of the
  repository, a test, a record or a message. Two ways: the protected store of his PC (where
  logins already are), read by `keyring` at signing, with an offline copy kept by him; or a
  hardware key, which costs a device and a tool to drive it.
- A test signs without it: the test makes a key in memory, sets `KEYS` to its public half for
  the test, and serves the release from 127.0.0.1.

How an upgrade behaves:

| From | To | What happens |
|---|---|---|
| 0.1.2 | 0.2.0 | 0.1.2 knows no signature. It reads `SHA256SUMS`, where the `.sig` lines do not have the shape of an installer and are passed over (`upgrade.py:25`). It checks the sum only, as today. So the first signed version arrives unsigned for this one step. Stated in the page |
| 0.2.0 | later | `bogo upgrade` takes the line of the newest installer, fetches `NAME.sig` before the installer, and verifies the line with a key of `KEYS`. A missing `.sig`, an unknown key or a wrong signature stops it: "The signature of this release is not right. Nothing was downloaded." Then the installer, and its sum, as today |
| any | an older release served again | Nothing: only a newer version is taken (`upgrade.py:75`) |
| `BOGO_RELEASES`, a copy kept in a company | | The copy must hold the `.sig` files. Without them, the upgrade stops. Said in `docs/tools.md` |

`bogo upgrade --check` only looks, as today, and does not verify.

When the key must change one day:

- Planned change: a version is released that carries the old and the new key in `KEYS`; releases
  are signed with both (two lines in each `.sig`) until the oldest supported version knows the
  new one; then the old key is dropped.
- A lost key: versions that know only that key can no longer upgrade by `bogo upgrade`. The
  engineer installs the new version by hand once. This is why the offline copy matters.
- A key that leaked: every version that holds it trusts it, and there is no way to withdraw it
  from them. The next version drops it; the page says to upgrade by hand. A stated limit.

The starter (`starter/bogolang_starter.py`) fetches the installer too. Observed: it checks the
sum only (`:56`, `:95`), it runs on the engineer's own Python 3.9 or later with no package
(`starter/pyproject.toml`: `dependencies = []`), and the standard library has no Ed25519. Two
ways: (a) it stays as it is, and the pages say the installed Bogolang verifies from then on;
(b) it carries a short verification of Ed25519 in plain Python, from the reference code of
RFC 8032, tested against `cryptography` with a test key. Recommended: (a) for 0.2.0. (b)
writes a piece of cryptography again, which the rules advise against, and the Windows installer
itself stays unsigned until 0.5.0. Decision 8.

### 89.12 `bogo pack` proven on a project

Observed: `docs/not-proven.md:190-192` lists as not proven a packed project with packages added
by `bogo add`, and a packed file with listeners, `watch`, a report or a chart.
`tests/test_pack_independent.py` exists for the command itself.

The proof project: `tests/pack_proof/`, in the repository, document ranges only. It holds:

- `bogo.toml` and `bogo.lock` with two added packages, installed by `bogo add --from FOLDER` from
  package files: one plain Python package and one with compiled parts, both not carried by
  Bogolang. Their files are a download, kept in the trial folder, on Bernard's word.
- A main program that imports both, reads saved answers of devices, writes a report in HTML and
  a chart in PNG, and has an `on syslog` listener that ends by itself (`listen` returns when the
  saved events are handled, `listen.py:382-385`).
- A second `.bogo` file imported by the main one.
- Its saved answers, and the output expected, line for line.

"Proven" means, on Windows and on Linux:

1. `bogo pack` of the project from an installed Bogolang (not from the source).
2. The packed file run on a place with no Bogolang and no Python: on Linux the clean container of
   67.4; on Windows the build PC with the PATH cut down and no Python reachable, which is weaker,
   and said so.
3. Run with `--replay saved --dry`: the output equals the expected one; the HTML and the PNG
   exist and are read back (a PNG header, the chart's title in the HTML); the listener got every
   saved event; one live syslog packet sent to 127.0.0.1 is received in a second run.
4. Nothing leaves the machine: no device, no real mail.

`watch` in a packed file is not in this proof (the plan names listeners, a report and a chart).

### 89.13 The Linux size: a method, no change

Observed: the build prints the size of the layout as the sum of `f.stat().st_size` over
`stage.rglob("*")` (`build_installer.py:276`). That follows a link to a file and counts it at
its full size. The logs say 445 MB for the Linux layout of 0.1.2 and 232 MB for the Windows
layout. The 264 MB of `docs/install.md:47` is an installed Windows folder, the 364 MB of
`:106` an installed Linux folder; the 384 MB of 88.3 is not found in a log at hand. These are
four ways of measuring, not one.

The method, on the two kept Linux stages of 0.1.1 and 0.1.2 and the Windows stage of 0.1.2:

1. One list per stage: every path, its kind (file, link, folder), its size by `lstat`, its link
   count, its SHA-256.
2. Three totals: as the build counts; `du --apparent-size`; `du` by blocks. The gap between them
   says how much of the 445 MB is links counted twice.
3. Files with the same SHA-256 at two paths, summed: carried twice.
4. Sizes by top folder and by package (`site-packages`), Linux beside Windows. What is far larger
   on Linux is looked at.
5. For each ELF file, the size of its debug sections. Inferred: the engine of
   python-build-standalone exists in a "stripped" form, and an unstripped engine would explain a
   large part. Measured on a copy, never on the stage.
6. The 0.1.1 and 0.1.2 Linux lists compared: what came in with the 61 MB more.

The result is a table for Bernard. A reduction is a change of the installer build: it comes
with its proof (`check_install.py`, the trial in the container) and only on his word.

### 89.14 The proof by a person: `watch` and Ctrl+C

Bernard runs `examples/watch_alert` with `--replay` in a real terminal (Windows Terminal, and the
classic console), lets it draw, and presses Ctrl+C at the keyboard. What he sees is written
in the record: the drawing, the end, the last line, the exit code. Then `docs/not-proven.md:148`
loses its line. Planned in the release week, as step 9 of 89.16.

### 89.15 The parts, each shown to Bernard before the next

| Part | Contract in short | Independent tests (from the contract, before the code is read) | Proven before it is trusted | Days |
|---|---|---|---|---|
| 1. Proofs, no product code | The cause of the 24 MB; `Written.forward`; the extra data of `typemap.py` and its cost | The round trip `place(forward(p)) == p` | Round trip on the 343 conformance cases, the 13 examples and the code blocks of the pages; the cost under 0.2 s warm; on the same programs, the same lines of text as the check of today (as the proof of 87.11) | 2 |
| 2. The server core | 89.3, 89.4: `bogo lsp`, the loop, the texts, the worker, the mistakes | A test client in Python over pipes: each message of the table, the byte frame, a malformed message, an unknown method, the end at EOF, the end when the editor process is gone, the worker replaced after N checks | The mistakes equal those of `bogo check --json` on the examples; memory bounded over 100 checks; no process left after the client is killed, on both systems | 3 |
| 3. Hover, completion, definition | 89.6 to 89.8 | Each row of the three tables, from a written `.bogo` file; a file with a mistake; a changed line; a name of another file | Answers from memory under 50 ms on the largest example; `mypy --strict` clean | 4 |
| 4. The extension | 89.9 | The fallback when `bogo lsp` is missing; `lib.test.js` grows | Bernard looks at it in his VS Code, on his word: the three features, the mistakes, the formatter, the run commands | 2 |
| 5. Other editors | 89.10 | | The page's two examples only if decision 5 allows | 0.5 |
| 6. The signed release | 89.11 | Sign and verify with a test key; a wrong line, a wrong key, a missing `.sig`, two keys; the release served from 127.0.0.1 | An upgrade 0.2.0 to a test 0.2.1, served locally, refused with a wrong `.sig` and taken with a right one, on both systems | 2 |
| 7. `bogo pack` | 89.12 | Written from `docs/tools.md` before the project is made | 89.12, on both systems | 1.5 |
| 8. The Linux size | 89.13 | | The table, from the method | 1 |
| 9. The pages | `docs/vscode.md`, `docs/editors.md` (new), `docs/tools.md` (`bogo lsp`, `bogo upgrade`), `docs/not-proven.md`, `docs/roadmap.md`, `docs/releasing.md` (the signing step) | `tests/test_docs.py`, `tests/page_outputs` | | inside the parts above |

Building: the column sums to 16 days, the pages included. The plan gives 14, so 2 come from the
reserve if needed. Independent tests: 4. Release: 2. Reserve: 7 (5 if the 2 are taken).

### 89.16 The release order

As 88.1, with three steps added (marked "new"):

1. The version 0.2.0 in its three places and in the lines of the pages that name it.
2. The tree is frozen.
3. The extension file, then both installers, each with its proof (`check_install.py`).
4. Each installer on a clean place: installed, tried (`bogo lsp` answers the test client:
   new), installed over itself, removed.
5. `bogo upgrade` from 0.1.2 on both systems, served from 127.0.0.1 (89.11: sum only).
6. The trial of 78.3 in the container kept for it.
7. The full suite on both systems, and the type check.
8. The sums and the signatures (`make_release.py --sign`: new), with the key where decision 7
   puts it, and a verification by `bogo upgrade` of 0.2.0 against a local copy of the release.
9. Bernard's proof of 89.14 (new).
10. The owner's acts: the commit shown to him, the upload, the site. Then, after the release
    and on his own account, the Marketplace.

### 89.17 What is not in 0.2.0

- Rename, find references, signature help, quick fixes, an outline of the file, symbols of the
  project.
- Formatting through the server. The extension keeps `bogo fmt --stdin`.
- Colours through the server. The grammar stays.
- Changes sent piece by piece: the whole text is sent at each change.
- Completion of units and of the parts of a header.
- The Windows installer and the packed files signed with a paid certificate (0.5.0).
- A signature checked by the starter, if decision 8 is (a).
- `watch` inside a packed file.
- A reduction of the Linux installation without Bernard's word on the table of 89.13.
- The Marketplace itself: Bernard's account and act, after the release.

### 89.18 Risks, and what would show each early

| Risk | Shown early by |
|---|---|
| The memory of a check grows in a long process (measured, 89.2) | Part 1: where the 24 MB go; part 2: memory over 100 checks |
| The reverse map is wrong for some forms (headers over several lines, change blocks, f-strings) | Part 1: the round trip on the conformance cases, the examples and the pages |
| The extra map data slows every check | Part 1: the cost on the largest project, warm |
| A newer mypy changes what `typemap.py` reads | The test of the pinned version (87.2, guard 1), extended to the new data |
| Processes left running on Windows when the editor kills `bogo.exe` (no job object, observed) | Part 2: the client killed, processes counted |
| The server's checks and a `bogo run` wait on one lock | Part 2: the start time of a run while the server checks |
| The client package or `vsce` does not pack as expected | Part 4 starts with `make_vsix.py` on the new `package.json` |
| The site does not take or serve a `.sig` file as a release file | Part 6: the site's own tests with a `.sig` file, before the release |
| The private key lost before the first signed release | Step 8: a signature made from the kept copy and verified |
| PyInstaller misses the data of matplotlib or of a compiled package | Part 7: the packed file run in the clean container |
| The building does not fit 14 days, with the end of the year inside | The count after part 3: if over 8 days, the plan comes back to Bernard |
| Bernard's look at VS Code and his `watch` proof wait for his time | Both asked for at the start of their part |

### 89.19 Found while writing this design

1. The public `docs/roadmap.md` says 0.2.0 is planned for July 2027. The plan of 2026-11-26 says
   Wed 20 Jan 2027. The page is not yet brought to the new dates.
2. The public roadmap puts the Marketplace inside 0.2.0; the plan puts it after the release.
3. The site builds `SHA256SUMS` itself (89.11). The design signs lines, not that file, for this
   reason.
4. The sizes of the installation in the pages and in 88.3 are four different measures (89.13).
5. A check inside one kept process grows by about 24 MB each time (89.2).

### 89.20 Decided by Bernard on 2026-11-26 ("1-12 Yes")

1. The server's protocol layer is our own small loop on Python's standard library, not pygls
   (89.3, way B).
2. The VS Code extension carries Microsoft's client package `vscode-languageclient`. The rule
   "no package inside" of 60.4 changes for the extension file; the repository still holds no
   `node_modules` (89.9, way A).
3. The checks run in a worker process replaced after 10 checks (89.4).
4. Go to the definition of a built-in name goes nowhere; the hover shows its reference text
   (89.8, way b).
5. Neovim and Emacs are the two examples of `docs/editors.md`. A trial of either from a portable
   copy is asked of him again when part 5 comes.
6. Each installer is signed through its line of `SHA256SUMS`, Ed25519 with the carried
   `cryptography`, a file `NAME.sig` beside it (89.11).
7. The private key is kept in the protected store of his PC, with an offline copy kept by him.
   It never enters a file of the repository, a test, a record or a message.
8. The starter keeps checking the sum only in 0.2.0 (89.11, way a).
9. The proof project of `bogo pack` is `tests/pack_proof/`. Its two added packages are
   downloaded once into the trial folder, on his word when part 7 comes.
10. The Linux size: a measured table only in 0.2.0. Any reduction waits for his word on it.
11. The order of 89.15 and 89.16, each part shown to him before the next. 16 building days
    against 14 planned, the 2 taken from the reserve if needed.
12. The public roadmap is brought to the dates of 2026-11-26, with the Marketplace after 0.2.0,
    in part 9.

The same day he set the pace of the work at five project days a week, from that day. The dates:
0.2.0 on Wed 20 Jan 2027, 0.3.0 on Wed 24 Feb 2027, 0.4.0 on Wed 31 Mar 2027, 0.5.0 on Wed 12 May
2027, 1.0.0 on Wed 30 Jun 2027. They are estimates. The date of 1.0.0 is that of the last proof on
real equipment.

### 89.21 Part 1 as done: the three proofs (2026-11-26)

No product code was written. The scripts and their results are kept outside the repository.
All of it ran on Windows, with Python 3.15.2 and mypy 2.4.1, with no network. Linux was not
tried in this part.

**Proof A, the memory of a check.** The cause of the growth of 89.2 is found. It is in mypy,
not in Bogolang.

- Observed: `mypy/build.py` sets the thresholds of Python's collector for the whole process
  (`gc.set_threshold(200 * 1000, 30, 30)`) and does not put them back; around its loading it
  turns the collector off, freezes and unfreezes. After the first check the collector did not
  run once by itself in checks 2 to 6. About 22 of the 24 MB of each check are cycles that
  nothing collects. Putting the thresholds back after each check did not help.
- Observed: the other 1.7 MB come from one `functools.lru_cache` on a method of mypy
  (`SourceFinder._crawl_up_helper`, `mypy/find_sources.py`). Its key holds the object of each
  run, with its cache of the file system, up to 128 runs.
- Each other suspect was tried and is clear: `diag.GIVEN`, the stores of `checker.py`,
  `typemap.py` and `reader.py`, `sys.modules` (467 at every check), `os.environ` (73 at every
  check), the global state of mypy's types.
- The cure, measured on one file of 89 lines: `gc.collect()` after each check, and that one
  cache emptied.

| After | No cure | `gc.collect()` only | Both |
|---|---|---|---|
| 10 checks | 278 MB | 90 to 92 MB | 77 to 78 MB |
| 30 checks | 756 MB | 124 to 127 MB | 79 MB |
| 100 checks | not run | 238 to 240 MB | 81 MB |
| 150 checks | | 286 to 290 MB, flat | |

- `gc.collect()` costs 0.10 to 0.20 s for each check. One late collection after six checks
  gave back only a part, so it runs after every check.
- Inferred, not measured: a larger project sits at a higher level and no longer grows. The same
  cure would likely let the test suite run more files in one process.

**Proof B, the map of positions.** A function `forward` was written on the segments the writer
already keeps, and tried on 462 files: the 13 examples, the 346 files of the conformance set, 89
code blocks of the pages, and 14 texts made for tabs and for signs outside ASCII (no example,
case or page holds either).

- 203 898 signs: 182 289 copied, 12 389 inside a piece the writer wrote, 9 220 written as
  nothing.
- `place(forward(p)) == p` for every copied sign: 0 failures. The Python text at `forward(p)`
  holds the same sign: 0 failures. The same through the checked file with its import line:
  0 failures on the 413 files whose Python text parses. With CRLF line ends: 0 failures.
- No failure for a header over several lines, an f-string with a literal inside, a change
  block, a tab, or a sign outside ASCII.
- The public data of `Written` is not enough: where a written piece starts at the same source
  place as a copied sign, `place` alone cannot tell them apart (115 places). The segments hold
  what is needed, so `forward` is a method of `Written` in `writer.py`, and the writer keeps
  nothing new.
- Signs written as nothing: the edition line (5 514), the indentation of a line written as a
  helper call (3 602), a comment dropped after a test line and the spaces before it (104).
- 51 signs have a column in UTF-16, which an editor counts, that is not their column in
  characters.

**Proof C, the extra data of the map of types.** A copy of `typemap.py` was extended with the
text of each type, the place of the definition of a name or an attribute, the public members of
each class met, and `at(line, col)`.

- Cost: 3.0 ms more for a program with a map, over 360 programs. The limit of 89.5 was 0.2 s.
- The messages of the check with the extended map equal those with the map of today on all 360
  programs that reach the type checker (447 tried): 0 differences.
- Size of the data for the largest example: 8 849 bytes today, 37 764 extended.
- Seen on a small file: a local variable and a parameter give their type and their line; a
  method gives its signature; a name inside the header `retry count:` gives its type; a
  `PingResult` offers its 11 members after a dot; a name of another `.bogo` file gives a place
  in the generated file, to be carried back by that file's map (89.8).
- What the map cannot answer. A name from a module that mypy took from its cache has no line:
  so the built-in names and the names of Python packages have no place of definition. A file
  where a rule of Bogolang fails has no map (known, 89.5). On `until` the map shows the helper
  `__bogo_wait__`, and on an address literal the call of `IP`: the order of 89.6 (statement
  words and literals first, from the parse) is what keeps these from the engineer.
- The extended map reads more of mypy's objects than the map of today. Each new one is added to
  the test of the pinned version (87.2, guard 1) in part 3.

**What changes in the design, approved by Bernard the same day ("1. Yes, 2. Yes").**

1. 89.2 and 89.4: the cause is known, and the worker carries the cure. After each answer it
   calls `gc.collect()` and empties that cache of mypy. The emptying reads a private name of
   mypy, so it lives in `typemap.py`, guarded with `hasattr`, and in the test of the pinned
   version. The worker stays, since it also guards the server against a failure inside the type
   checker. It is replaced after 200 checks, or when it passes 300 MB, not after 10.
2. 89.8: go to the definition of a name from a Python package goes nowhere in 0.2.0. This
   replaces that row of the table. It is a stated limit of the page; the hover still shows the
   type. A search of the package's file may come in a later version.
3. 89.5, point 1: `forward` gives the start of the same Python line for a sign written as
   nothing. It is a method of `Written` that reads the segments.
4. 89.3: the server converts between the UTF-16 columns of the protocol and the columns in
   characters of Bogolang, at its edge, in both directions.
5. 89.6: no name that opens with `__bogo_` is ever shown. A test keeps it so.
6. 89.15: the round trip through the checked file runs on the programs whose Python text
   parses; 49 files of the conformance set do not, by their purpose.

Not checked in part 1: Linux, a cold cache, a large project, many different files in one
worker, a real worker over pipes (part 2).

### 89.22 Part 2: the server core, its exact contract (2026-11-26)

This refines 89.3, 89.4 and 89.21. Where it differs from them, it holds. Hover, completion and
go to the definition are not in this part. The rulings of 89.23 are part of it.

**1. The command.**

- `bogo lsp`, with no argument. It speaks the Language Server Protocol, version 3.17, over its
  standard input and standard output, as bytes. Each message: the header
  `Content-Length: N\r\n\r\n` then N bytes of JSON in UTF-8. A `Content-Type` header line is
  accepted and ignored. On Windows a line end is never turned into two signs.
- Nothing but protocol messages is ever written to the standard output. Notes for a person go
  to the standard error.
- It never runs a program, never contacts the network, and writes only what `bogo check`
  writes today.

**2. The life of the server.**

| Message | Answer |
|---|---|
| Any request before `initialize` | Error -32002 ("server not initialized") |
| `initialize` | Result: `capabilities` = `{"positionEncoding": "utf-16", "textDocumentSync": {"openClose": true, "change": 1, "save": true}}` and `serverInfo` = `{"name": "bogolang", "version": VERSION}`, VERSION being `bogolang.__version__`. No hover, completion or definition is declared in part 2 |
| A second `initialize` | Error -32600 |
| `initialized` | Nothing |
| `shutdown` | Result `null`. After it, every request but `exit` gets error -32600 |
| `exit` | The process ends: exit code 0 after a `shutdown`, 1 without |
| `$/cancelRequest`, any other notification that opens with `$/` | Ignored |
| An unknown request | Error -32601 ("method not found"), with the id of the request |
| An unknown notification | Ignored |
| Bytes that are not JSON, inside a right frame | Error -32700 with `"id": null`. The server goes on |
| A header with no `Content-Length` | The server cannot find the next message: it ends with exit code 1 |
| The end of the standard input | The server ends with exit code 1 (0 if `shutdown` came before) |

- `initialize` may give `processId`. When it is a number and that process is gone, the server
  ends by itself within 10 seconds, with exit code 1.
- When the server ends, for any reason above, no process started by it is left running.

`initializationOptions` (all optional; a wrong kind of value is ignored and the default holds):

| Name | Default | Meaning |
|---|---|---|
| `checkDelay` | 1000 | Milliseconds without a change before a changed text is checked |
| `workerChecks` | 200 | The worker is replaced after this many checks |
| `workerMemoryMB` | 300 | The worker is replaced when it holds more than this |

**3. The texts.**

- `textDocument/didOpen`, `didChange` (the full text each time), `didSave`, `didClose`.
- Only `file:` addresses whose path ends in `.bogo` are kept. Anything else is ignored.
- The server keeps the newest text of each open file. A check uses the kept texts of ALL open
  files in place of what is on the disk, as `bogo check --stdin` does for one file.

**4. The mistakes.**

- A check of a file starts at once on `didOpen` and on `didSave`, and `checkDelay` after the
  last `didChange` of that file.
- After each check the server sends `textDocument/publishDiagnostics` for the checked file,
  ALWAYS, with an empty list when the file is clean. It also sends it for each other file the
  check reported mistakes in.
- A file that had mistakes and has none in a newer check gets an empty list.
- On `didClose` the server sends an empty list for that file.
- Each mistake is what `bogo check --json --stdin NAME` gives for the same texts (the contract
  of `DESIGN.md` 65.1), turned as the VS Code extension turns it today (`editors/vscode/lib.js`,
  `diagText` and `toRange`):
  - `message`: the message; then a line end and the hint when the hint is not empty.
  - `severity`: 1 for the level `error`, 2 for `warning`.
  - `source`: `"bogolang"`.
  - `range`: zero-based. Start: line `line - 1`, the column `col - 1` counted in UTF-16 units.
    End: line `end_line - 1`, the column `end_col` counted in UTF-16 units (`end_col` is the
    last sign, 1-based, so it is also the zero-based place just after it).
- `publishDiagnostics` carries the `version` of the text that was checked when the editor gave
  one.
- One check at a time. While one runs, newer texts wait; when it ends, only the newest waiting
  text of each file is checked. The result of a check of a text that has changed since is not
  published for that file.

**5. The worker.**

- The server's own process never imports mypy. The checks run in ONE worker process, started
  from the same engine, which gets one check at a time.
- After each answer the worker calls `gc.collect()` and empties mypy's cache
  `SourceFinder._crawl_up_helper` (through a function of `bogolang/typemap.py`, guarded with
  `hasattr`, since the name is private to mypy).
- The worker is replaced: after `workerChecks` checks; when it holds more than `workerMemoryMB`;
  at once when it ends by itself; when it has not answered a check for 60 seconds. A check lost
  with its worker is run again once on the new worker; if that fails too, the server publishes
  one mistake at line 1 of the file: "the check could not run" with the reason, and goes on.
- A check takes the lock of its cache as `bogo check` does.

**6. One request of Bogolang's own, for tests and for a person who looks.**

`bogolang/status` (a request, no parameters). Result:

```
{"worker": PID or null, "workerStarts": N, "checks": N, "open": N}
```

`worker`: the process id of the worker now alive, or null. `workerStarts`: how many workers
were started since the server began. `checks`: how many checks were answered. `open`: how many
texts are kept.

**7. What must be proven before this part is trusted.**

1. On the 13 examples: the mistakes published equal those of `bogo check --json`, turned by the
   rule of 4. And on a small set of files with known mistakes (a wrong type, a Bogolang rule, a
   mistake in a second open file).
2. Memory: 100 checks through one server, the worker's memory stays bounded (the numbers are
   reported).
3. No process is left after: `shutdown` and `exit`; the end of the input; the client killed
   (the `processId` rule); on Windows and on Linux.
4. A `bogo run` started while the server checks waits at most the length of one check.
5. `mypy --strict bogolang` clean; the full suite as before.

### 89.23 Part 2 as built, and the rulings it asked for (2026-11-26)

Built by one worker from the contract of 89.22. A second worker wrote the independent tests
from the contract alone, without opening the code. The two were then run against each other.

**What was built.**

- `bogolang/lsp.py`, new, on Python's standard library only: the loop over the bytes of the
  standard input and output, the texts, the timing of the checks on one thread, the worker and
  its replacement, the watch on the editor process, the request `bogolang/status`. The server
  points its own `sys.stdout` at the standard error, so nothing but messages reaches the output.
- The worker is `python -m bogolang.lsp`, started from `sys.executable` with the flags of
  `project.FLAGS`: isolated when the server is, as in an installed Bogolang. For each check it
  puts the open texts into `diag.GIVEN`, runs the same build as `bogo check`, answers one line of
  JSON, then runs the cure of 89.21 and sends a second line with the memory it holds.
- `bogolang/typemap.py` gains `forget()`, which empties mypy's cache of 89.21, guarded with
  `hasattr`. `bogolang/diag.py` gains `as_json(d)`, the one JSON form of a mistake, used by
  `check --json` and by the worker. `bogolang/cli.py` gains the subcommand `lsp` and its help
  line. `bogo check --json`, `--stdin` and `bogo fmt --stdin` answer as before.
- Tests: `tests/test_lsp.py` (17, the builder's) and `tests/test_lsp_independent.py` (29, from
  the contract alone).

**What the independent tests found.** One fault: `bogolang/status` counted a check after its
mistakes were published, so a status asked just after them did not hold it yet. Ruled a fault of
the server: a check whose mistakes are published is answered. The count now comes first.

**The rulings, each now part of the contract of 89.22.**

1. The server keeps reading messages while a check runs. A text changed three times during a
   check is checked once more, in its newest form only.
2. A worker that ends by itself, or is killed from outside, is replaced at once without waiting
   for a check, if it had answered at least one check. A worker that never answered is started
   again only by the next check, so that a broken engine does not start workers in a loop.
3. "The check could not run" has two forms. A worker that is lost (it ended, it gave no answer
   for 60 seconds, it gave an answer that cannot be read): the check runs once more on a new
   worker. A worker that answers an error (a failure inside the build, a folder that is not
   there): the mistake is published at once, the worker is kept. The reason is the hint.
4. A file that a check showed mistakes in, and that the newer check of the same checked file no
   longer names, gets an empty list.
5. A message that is JSON but not an object gets the error -32600 with no id. An answer of the
   editor is ignored. `exit` ends the server even before `initialize`, with code 1. A
   notification before `initialize` or after `shutdown` is ignored.
6. `workerChecks` is a whole number of 1 or more; `checkDelay` a number of 0 or more;
   `workerMemoryMB` a number of 1 or more. Anything else is passed over.
7. A `file:` address in the form VS Code writes, with the colon of the drive escaped
   (`file:///c%3A/...`), is read as that drive. A test found that Python 3.15 does not do it by
   itself.
8. `worker` in `bogolang/status` is the process the server started. In a `.venv` on Windows that
   is the small launcher of the environment, whose engine ends with it; in an installed Bogolang
   it is the engine itself.

**Proven (observed).**

| What | Windows | Linux |
|---|---|---|
| `tests/test_lsp_independent.py` | 29 passed | 29 passed |
| `tests/test_lsp.py` | 17 passed | 17 passed |
| `test_cli`, `test_editor`, `test_checker`, `test_typemap`, `test_tools_independent` | all passed (27, 17, 23, 7, 123) | all passed (27, 16 and 1 skipped for Node, 23, 7, 123) |
| `test_messages`, `test_docs` | not run in this part | 42 and 96 passed |
| `mypy --strict bogolang` | clean, 62 source files | clean, 62 source files |

- The mistakes equal those of `bogo check --json`, turned by the extension's own `lib.js` under
  Node: 29 cases the same, 0 different (the 13 examples as they are, each with a wrong class
  added on a line that holds an emoji, a wrong type, a Bogolang rule, a mistake in a second
  file). Windows.
- Memory, 100 checks of the largest example through one server with the defaults, Windows: the
  worker held 76.5 MB after the first check and 79.5 MB after the hundredth, never more than
  83.3 MB; the server itself 16.2 to 16.3 MB; one worker for all of them. A check took 0.46 to
  0.70 s.
- A `bogo run` with saved answers, started 0.15 s after the server began a check: 2.30 to 2.74 s
  against 1.98 to 2.23 s alone. It waited less than one check (0.73 to 0.82 s). Windows.
- No process left: the independent tests take the worker's id before each way of ending
  (`shutdown` and `exit`, `exit` alone, the end of the input, a header with no length, the
  editor process gone) and see it gone after, on both systems.
- The server process does not import mypy: a test lists its imports.

**Not proven.**

- The installed layout: the worker under the launcher of an installed Bogolang, with `-I`. It is
  read from the code and comes with the installers, at the release.
- The replacement of a worker for its memory, and after 60 seconds without an answer: no test
  drives them; the times and sizes are constants. A worker lost during a check, not between two.
- A cold cache, a large project, VS Code itself (part 4).
- A process that the worker itself starts, such as the making of a project environment, is not
  ended when the server ends.
- The memory proof, the proof of the mistakes and the wait of `bogo run` ran on Windows only.

**Found beside the work.** `bogo check --json` prints a refusal that is not a mistake of the
program (a folder that is not there, a project that cannot be read) as plain text on the standard
error, not as JSON. The server shows such a refusal as a mistake at line 1. `check --json` is
left as it is; whether it changes is a later decision.

### 89.24 Part 3: hover, completion, go to the definition, its exact contract (2026-11-26)

This refines 89.5 to 89.8 and 89.21, on top of the server of 89.22. Where it differs from 89.5
to 89.8, it holds. The rulings of 89.25 are part of it.

Words used here. "The last good check" of a file: the newest check of it that reached the type
checker (no rule of Bogolang failed in it). "An unchanged line": a line of the text of now that
is equal to a line of the text of the last good check and is matched to it by `difflib`
(`SequenceMatcher` over the two lists of lines). A place on an unchanged line is carried to the
checked text with the same column. A place on any other line is "on a changed line".
All positions in messages are zero-based lines and UTF-16 columns, as the protocol counts.

**1. What the server says it offers.**

`initialize` now answers these `capabilities`, and nothing more:

```
{"positionEncoding": "utf-16",
 "textDocumentSync": {"openClose": true, "change": 1, "save": true},
 "hoverProvider": true,
 "completionProvider": {"triggerCharacters": ["."]},
 "definitionProvider": true}
```

The three requests are answered from memory: none of them starts a check or waits for one. A
request for a file that is not open, or for a place outside its text, gets the result `null`
(completion: an empty list). A request never gets an error for a text that is wrong.

No answer of any request ever holds a name that opens with `__bogo_`.

**2. Hover: `textDocument/hover`.**

Result: `null`, or `{"contents": {"kind": KIND, "value": TEXT}, "range": RANGE}`.

- KIND is `"markdown"` when the editor said in `initialize` that it takes it
  (`capabilities.textDocument.hover.contentFormat` holds `"markdown"`), else `"plaintext"`.
- RANGE is the word, the literal or the expression the answer speaks of.
- In markdown a line of code stands in a fenced block opened with three backticks and the word
  `bogo`. In plain text it stands alone on its line. Below, CODE(x) means x shown that way, and
  a blank line separates the parts.

The first row that applies answers:

| # | Under the mouse | TEXT |
|---|---|---|
| 1 | A word of a statement of section 8 of the reference, at its place: `where`, `parallel` (in a `for` header), `wait`, `until`, `retry`, `every`, `only`, `between`, `watch`, `alert`, `when`, `change`, `on`, `rule`, and the part words of a header (`timeout`, `every`, `revert_after`, `per`, `as`, `from`, `matching`), and the section words of a change block and a rule (`apply`, `verify`, `rollback`, `expect`) if the reference gives them a place | CODE(the form of the statement in one line), then one or two sentences, then the line `Reference: section N` where N is the number of its heading in `docs/language-reference.md` (8.1 to 8.10). The texts come from a new function `bogolang.docs.words()`, a dictionary from the statement kind to (form, text, section) |
| 2 | A literal of Bogolang: a duration, a rate, a size, a frequency, a power, a percent, an address, a subnet, a MAC, an interface, a time of day (every literal the lexer joins) | The line `` `LITERAL` is a TYPE `` (in plain text without the backticks), then the first paragraph of `bogolang.docs.entry(TYPE)` after its heading or signature line |
| 3 | A built-in name (one of `bogolang.docs.names()`), not given another meaning in the file | CODE(its signature as `docs.entry` gives it), then the first paragraph of its text in `docs.entry` |
| 4 | A name, an attribute or a method on an unchanged line, known to the last good check | For a value: CODE(`NAME: TYPE`). For a function or a method: CODE(`def NAME(PARAMS) -> RESULT`), as the type checker writes it, cleaned as the messages of the check are. For a class name: CODE(`class NAME`). TYPE is in Bogolang's names (`Duration`, `IP`, `list[IP]`, `int \| None`), never a module path |
| 5 | Anything else: a comment, a text, a Python keyword, a blank; a name on a changed line; a file with no good check yet | `null` |

- Row 1 applies only where the parser reads the word as a statement word. `every` or `where`
  used as a plain name is a name (row 4).
- Rows 1, 2 and 3 need no check: they are answered for a file that has a mistake, and on a
  changed line.
- A built-in name that the file gives another meaning (a variable or a parameter named `ping`)
  is a name (row 4).

**3. Completion: `textDocument/completion`.**

Result: a list of items `{"label": TEXT, "kind": NUMBER}`, and `"detail": TEXT` where said.
Never `null`. The list is not sorted by the server and holds no label twice.

**After a dot** (the sign before the place, spaces aside, or before the word being typed at the
place, is a dot):

- The receiver is what stands before the dot. Its type is found, in this order:
  1. On an unchanged line: the type the last good check gave the expression that ends at the
     dot.
  2. Else, when the receiver is a plain name: the type the last good check gave the nearest use
     of that name above this place inside the same method (on unchanged lines).
  3. Else, when the receiver is `self.NAME` or `NAME.NAME...`: step 2 for the first name, then
     the type of each further member, as far as the last good check knows the classes.
- The items are the public members of that type (no name that opens with `_`): `kind` 2 for a
  method, 5 for a field or a property, and `detail` the type or the signature of the member.
- Where the type is not known, the list is empty. The server never guesses.
- After a literal and a dot (`5s.`), the members of the literal's type.

**Elsewhere:**

- The names the file gives: its classes (`kind` 7), the methods and fields of its classes, the
  parameters and the local names of the method the place is in, the names it imports. Read
  from the newest text that parses; a limit, stated in the page: a name of another method of
  the file may be offered too.
- The built-in names, `bogolang.docs.names()`: `kind` 3 for a function, 7 for a type.
- The keywords of Python (`kind` 14).
- The statement words that may open a statement at that place (`kind` 14): inside a method
  `wait`, `retry`, `every`, `only`, `watch`, `alert`, `change`; in the body of a class, outside
  a method, `rule` and `on`. `rule` and `on` are not offered inside a method; the method words
  are not offered in the body of a class.
- Inside a text, a comment or a number: an empty list.

**4. Go to the definition: `textDocument/definition`.**

Result: `null`, or one `{"uri": ADDRESS, "range": RANGE}`, RANGE being the name where it is
defined (the name of the class, of the method, of the field, of the parameter, or the name at
its first assignment with its type).

| From, on an unchanged line of a file with a good check | Result |
|---|---|
| A name defined in the same file (a local, a parameter, a field, a method, a class) | Its place in this file, as it is in the text of now (carried back by the unchanged lines); `null` if its line changed |
| A name defined in another `.bogo` file of the project or of the folder | That file and its place, as that file was when it was checked |
| A built-in name of Bogolang | `null` (decision 4) |
| A name of a Python package or of Python itself | `null` (89.21, change 2) |
| A statement word, a literal, a keyword, a comment, a text | `null` |
| Anything on a changed line, or in a file with no good check | `null` |

**5. What is built underneath.**

- `Written.forward(line, col)` in `bogolang/writer.py`: the place in the Python text of a place
  of the source, read from the segments the writer keeps (89.21, proof B). A sign written as
  nothing gives the start of its Python line. Its rule, kept by a test on the examples and on a
  part of the conformance set: for every copied sign, `place(forward(p))` gives `p` back.
- `bogolang/typemap.py`: for each expression it reads, the text of its type, and for a name or
  an attribute the place of its definition; the public members of each class met. Only plain
  values leave the module. Every attribute of the type checker it newly reads is added to the
  test of the pinned version (87.2, guard 1).
- The worker gives this data with its answer, already in the places of the `.bogo` files. The
  server process still never imports the type checker.
- `bogolang.docs.words()`, with a test that every section it names is a heading of
  `docs/language-reference.md`.
- `bogo check`, `bogo check --json`, `bogo run` and `bogo test` give the same lines as before,
  on every program of the conformance set and on the examples.

**6. What must be proven before this part is trusted.**

1. Each row of the tables of 2, 3 and 4, from written `.bogo` files; a file with a mistake; a
   changed line; a name of another file.
2. An answer takes under 50 ms on the largest example (the numbers are reported).
3. The time of a check through the server grows by less than 0.2 s against part 2.
4. The same lines of `bogo check` as before on the conformance set and the examples.
5. `mypy --strict bogolang` clean; the files of the suite that the change can touch, each in its
   own process, on both systems; the proofs of the parser (`tests/test_*_proof.py`).

### 89.25 Part 3 as built, and the rulings it asked for (2026-11-26)

Built by one worker from the contract of 89.24. A second worker wrote the independent tests
from the contract alone, without opening the code. The two were then run against each other.

**What was built.**

- `Written.forward(line, col)` in `bogolang/writer.py`, on the segments the writer keeps. A
  sign written as nothing gives the start of its line. It is built and kept by a test, but the
  answers do not pass through it: the worker carries each place of the Python text back to the
  source with `place`, which is exact for every expression.
- `bogolang/typemap.py`: a switch `EXTRA`, off by default, which only the worker turns on.
  With it each map also holds, for every expression, its place, its name, what it is (a class,
  a function, a value), the text of its type and the place of its definition; and the public
  members of each class met, one level deeper than the classes of the file. A function `_defs`
  adds the names where they are defined, which are not expressions for the type checker: a
  class, a `def`, a parameter with a written type, `self`. `bogo check` reads none of it.
- `bogolang/checker.py`: one new field of a build, the generated file of each `.bogo` file.
- `bogolang/docs.py`: `words()`, the form, the text and the section of each statement of
  section 8, and a public `members(name)`.
- `bogolang/lsp.py`: the three requests, answered from memory. The worker sends the data with
  its answer, already in the places of the `.bogo` files, for the open files only, with every
  `__bogo_` name dropped. The server keeps the last good check of each file and a parse of the
  text of now, and joins them by the unchanged lines. The reference texts are loaded on a
  thread at `initialize`. The server process still does not import mypy.
- Tests: `tests/test_forward.py` (102: the 13 examples, every fourth file of the conformance
  set, one made text), `tests/test_lsp_features.py` (10, the builder's),
  `tests/test_lsp_features_independent.py` (96, from the contract alone); the test of the
  pinned version in `tests/test_typemap.py` now names every attribute of mypy newly read; a
  test in `tests/test_docs.py` holds `words()` to the headings 8.1 to 8.10 of the reference.

**What the independent tests found.** Of 95 tests, 4 failed on the first run.

1. A fault of the server: the hover on the name of a class on its own `class` line gave
   nothing. Cured, and with it the name of a `def`, a parameter in a header and `self`.
2. A fault of the server: completion after `self.size.` on a line being typed gave nothing.
   Cured: `self` and each parameter are known from the `def` line, which does not change while
   a line is typed below it.
3. and 4. A fault of two tests, whose cause was a loose phrase of the brief ("a file never
   checked clean"). A file whose only mistake is a wrong type has a good check, since that
   mistake is found by the type checker: the server is right to show its types. The two tests
   were corrected, and a new one uses a file refused by a rule of Bogolang (a loose line
   outside any class), where no type may be shown.

**The rulings, each now part of the contract of 89.24.**

1. A literal reads "`192.0.2.1` is an IP": "an" before a vowel.
2. A part word (`timeout`, `every` of a retry, `per`, `as`, `from`, `matching`,
   `revert_after`) gets the entry and the section of the statement it belongs to. `apply`,
   `verify` and `rollback` get those of the change block (8.8). `expect` is not answered: the
   reference gives it no place. `where` in a comprehension gets the entry of `for`.
3. The name of a class, of a `def`, of a field, of a parameter and `self` are answered where
   they are defined too. Go to the definition from such a name gives that same name.
4. A variable that holds a class offers the members of that class after a dot.
5. Kinds of the items the contract left open: 9 for an imported name, 6 for a parameter or a
   local, 3 for a function at the top of a module.
6. Whether a built-in name has another meaning in a file is judged from every name the file
   gives, as one set.
7. In `tests/test_lsp.py` the example of an unknown request is now `textDocument/rename`,
   since hover is known; the test of the exact `capabilities` in both core test files holds the
   larger answer.

**Stated limits.**

- A type written after a colon (the `Link` of `link: Link`) is not answered, by hover or by go
  to the definition.
- Completion elsewhere than after a dot offers the names of every method of the file.
- After a dot, a chain is followed as far as the classes met in the file and one level deeper.
  A receiver in brackets, such as `(a + b).`, gives nothing.
- Not answered: a `def` with no written types (the check refuses it anyway), `cls` in a class
  method, a name defined inside an `if` or a loop at the level of a class, a decorated class
  whose name is not on the line the type checker gives.
- A definition in another `.bogo` file is given as that file was when it was checked.

**Proven (observed).**

| What | Windows | Linux |
|---|---|---|
| `tests/test_lsp_features_independent.py` | 96 passed | 96 passed |
| `tests/test_lsp_independent.py`, `test_lsp.py` | 29 and 17 passed | 29 and 17 passed |
| `tests/test_lsp_features.py`, `test_forward.py` | 10 and 102 passed | 10 and 102 passed |
| `test_typemap`, `test_checker`, `test_writer`, `test_reader` | 8, 23, 27, 13 passed | 8, 23, 27, 13 passed |
| `test_docs`, `test_messages`, `test_examples`, `test_conformance` | 97, 42, 43, 347 passed | 97, 42, 43, 347 passed |
| `test_cli`, `test_editor`, `test_tools_independent` | not run again in this part | 27; 16 and 1 skipped for Node; 123 |
| The proofs of the parser: writer, front, parser, lexer; and of the map of types | the writer only: 10 passed, 2 skipped | 10 and 2 skipped; 26 and 4 skipped; 9; 5; 359 and 86 skipped: the same counts as at the release of 0.1.2 |
| `mypy --strict bogolang` | clean, 62 source files | clean, 62 source files |

- An answer, 50 calls of each request on the two largest examples, through the server, on
  Windows: a median of 0.5 to 1.3 ms. The worst is the first hover after a change, which reads
  the new text: 23.9 and 29.4 ms. The limit was 50 ms.
- A check through the server, 10 warm checks, the same script on the code of part 2 and on this
  one, on Windows: a median of 0.913 s before and 0.898 s now on the largest example, 0.886 s
  and 0.888 s on the second. Inside one process the extended map adds about 10 ms to a build
  and 7 ms to carry the places back; the data of an answer is 56 KB for the largest example.
  The limit was 0.2 s more. (The PC was slower that day than for the 0.46 to 0.70 s of 89.23.)
- `bogo check` gives the same lines as before: the conformance set, the examples, the pages and
  the messages pass unchanged, with `EXTRA` off.

**Not proven.** VS Code itself (part 4). A large project, many open files. A cold cache. A
definition into another open file whose text has changed since its check.

### 89.26 Part 4 as built: the extension uses the server (2026-11-26)

Built from 89.9, way A.

**What was built.**

- `editors/vscode/extension.js` starts the server once for the window through
  `vscode-languageclient`: the command of `bogolang.command` with the argument `lsp`, over the
  standard input and output, for files of the language `bogo` with the scheme `file`. It passes
  `checkDelay` from the setting `bogolang.checkDelay`. The client shows no pop-up and never
  starts the server again by itself.
- While the server runs, the extension's own check is off: a file never has two sets of marks.
  When the server cannot start or ends, the extension says so once in its output panel, in one
  of four sentences (the command was not found; it is a `.cmd` or `.bat` file; it is older than
  0.2.0; it ended with code N), and checks each file itself as before. The server is not tried
  again in that window.
- When the window closes, the client is stopped, so the server gets `shutdown` and `exit`. A
  server process still there 3 seconds later is killed.
- The decisions that need no VS Code are pure functions of `lib.js` (`initOptions`,
  `fallbackText`, `makeServerState`), tested with Node.
- `package.json`: version 0.2.0 and one dependency at an exact version,
  `vscode-languageclient` 9.0.1, with `package-lock.json` beside it. 9.0.1 asks for VS Code
  1.82 or later and speaks version 3.17 of the protocol, as the server does; the newest, 11.0.1,
  asks for VS Code 1.91 and the protocol 3.18. `engines.vscode` did not move.
- `tools/make_vsix.py` runs `npm ci --omit=dev --ignore-scripts` in its working copy, then
  `vsce`, then reads the file back: the nine files of before, the client, and every package of
  the lock file at its locked version and no other. The repository holds no `node_modules`.
- Kept as before: the two run commands, the formatter, the starting pieces, the grammar, the
  setting `bogolang.command`, "off in a folder that is not trusted".
- Pages: `docs/vscode.md` (the row of the three features, and the limit of an older Bogolang),
  the page and the change list of the extension, the line of the owner's private guide on the extension.

**The extension file** holds 329 entries, 509 633 bytes, and 8 packages, not one: the client
brings 7 others. This answers the count asked in 89.9.

| Package | Version | Licence |
|---|---|---|
| vscode-languageclient | 9.0.1 | MIT |
| vscode-languageserver-protocol | 3.17.5 | MIT |
| vscode-jsonrpc | 8.2.0 | MIT |
| vscode-languageserver-types | 3.17.5 | MIT |
| semver | 7.8.6 | ISC |
| minimatch | 5.1.9 | ISC |
| balanced-match | 1.0.2 | MIT |
| brace-expansion | 2.1.8 | MIT |

**Proven (observed, Windows).**

- The server against Microsoft's own protocol library (`vscode-jsonrpc` and
  `vscode-languageserver-protocol`, in a script with no VS Code): `initialize`, a file with a
  mistake opened, its mark received, a hover, a completion, a definition, `bogolang/status`,
  `shutdown`, `exit`, and the process ended with code 0. No fault of the server was found.
- The extension in a VS Code of its own (its own profile folder and its own empty folder of
  extensions, both removed after). With the real server: the line "The language server
  started", one server process with its worker, no process of the old check, and both gone a
  quarter of a second after the window closed. With a command that has no `lsp`, with a `.cmd`
  file, and with a path that does not exist: the right sentence once, then the old check, no
  second try.
- `node --test` in `editors/vscode`: 25 passed. `tests/test_editor.py`: 17 passed.
  `tests/test_docs.py`: 97 passed.

**Found.**

- A test file committed in part 3 named the private folder of the trials in its first comment.
  The scan for private words could not see it before the commit, since the file was not yet
  tracked. The line is corrected. The scan is run after the files are staged, not before.
- `make_vsix.py` leaves its working copy behind when the source holds empty read-only folders.
  The next run still works. Not changed here.
- `vsce` warns that `package.json` names no repository. It packs all the same. The field is
  added when the public repository exists.

**Not proven.** What a person sees in a real window: the marks, the hover, the list, the jump,
the colours beside them. Bernard looks at it in his own VS Code; the file was installed there on
his word the same day, with `bogolang.command` set to the command of the development
environment, since the installed 0.1.2 has no server. Not tried: the extension turned off
without closing the window; a server that fails after it ran well; the wording for an older
Bogolang against a real 0.1.2 (it was tried with a made answer); Linux.

### 89.27 Part 5 as built: the page for other editors (2026-11-26)

- `docs/editors.md`, new: what the server is; what an editor must be told (the command, the
  files, the root folder, the option `checkDelay`); an example for Neovim 0.11 or later and one
  for Emacs 29 or later; what works and the limits of 89.25 in the reader's words; how to see
  that it works; what to look at when nothing happens.
- Around it: its row in `docs/README.md`; a sentence in `docs/vscode.md`; `bogo lsp` in the
  table of commands of `docs/tools.md`, with a short section; a line in `docs/not-proven.md`;
  two entries in `tests/page_outputs/blocks.toml` for the two blocks that are not output.
- No editor was installed or started. The two examples were written from what is known of the
  editors, then each name in them was looked up in the editors' own documents on the same day:
  the pages of Neovim on its LSP client, on version 0.11 and on diagnostics, and the manual of
  Eglot. Found there: `vim.lsp.config`, `vim.lsp.enable` (both new in 0.11), `root_markers`,
  `init_options`, a client that starts with no root found, the keys `K`, `CTRL-]`,
  `CTRL-X CTRL-O` and `CTRL-W d`, `:checkhealth vim.lsp`; `eglot-server-programs` and the form
  of its entries, `:initializationOptions` in an entry, `eglot-ensure` on a hook,
  `eglot-events-buffer`, Flymake and ElDoc, `M-.` and `C-M-i`.
- Not found in the documents read, and so resting on what is known of the editors: the form
  `vim.filetype.add({ extension = ... })`; that Eglot is carried by Emacs since 29; how Eglot
  chooses an entry for a mode built on another (the page keeps our entry first for that); that
  each editor gives its process number at the start (the page says "when the editor gave it").
- Found by trying the server for the page: a built-in type written after a colon, such as the
  `IP` of `gw: IP`, is answered with the text of the type. The limit of 89.25 holds for a type
  of the file's own. The page says both.
- Tests, Windows: `tests/test_docs.py` 98 passed (one more: the block of the new page),
  `tests/test_page_outputs.py` 193 passed.
- Not proven: the two set-ups in a real Neovim and a real Emacs. The page says so. A trial from
  portable copies stays open, on Bernard's word (decision 5).
- Bernard, 2026-11-26: with the extension file of 89.26 installed in his own VS Code, he saw
  the line "The language server started" in the output panel named Bogolang. His look at the
  marks, the hover, the list and the jump is still open.
- Bernard, the same day: the trial of the two examples in portable copies of Neovim and Emacs
  is allowed (decision 5).

### 89.28 Part 6: the signed release, its exact contract (2026-11-26)

This refines 89.11 and decisions 6, 7 and 8 of 89.20. Where it differs from 89.11, it holds.
The rulings of 89.29 are part of it.

**1. What is signed.**

- Each installer of a release is signed on its own, through its line of `SHA256SUMS`.
- For the installer named NAME with the SHA-256 sum DIGEST, the signed text is exactly the
  bytes of `DIGEST`, two spaces, `NAME`, one line feed: DIGEST as 64 small hexadecimal letters,
  ASCII. `bogolang.upgrade.signed_text(digest: str, name: str) -> bytes` gives these bytes (it
  makes the digest small).
- The algorithm is Ed25519, through the package `cryptography`, which Bogolang already carries.
  Nothing new is carried.
- The signature lives in a file `NAME.sig` beside the installer, published as one more file of
  the release. It is ASCII text, one line per signature:
  `ed25519 KEYID SIGNATURE`
  KEYID: the first 16 hexadecimal letters (small) of the SHA-256 of the 32 raw bytes of the
  public key. SIGNATURE: the 64 bytes of the signature in standard base64. One space between
  the three parts. An empty line, a line of another shape, a line that opens with another word
  than `ed25519`, and a line whose KEYID is not known are passed over.
- A `.sig` file larger than 4096 bytes is refused unread.

**2. The keys in the code.**

- `bogolang.upgrade.KEYS: dict[str, str]`: KEYID to the 32 raw bytes of the public key in
  standard base64. It may hold more than one key (a change of key). In this part it is EMPTY in
  the repository: the owner's real key does not exist yet; its public half is written in at the
  release. With no key, every signed upgrade is refused, which is the safe side.
- `bogolang.upgrade.key_id(public: bytes) -> str` gives the KEYID of 32 raw bytes.
- `bogolang.upgrade.verify(text: bytes, sig: bytes, keys: dict[str, str] | None = None) -> bool`:
  True when at least one line of `sig` names a key of `keys` (default: `KEYS`) whose signature
  over `text` is right. It never raises for a wrong, cut or strange `sig`: it gives False.
- No environment variable, no file and no option adds a key or turns the verification off.

**3. `bogo upgrade`.**

`bogolang.upgrade.fetch(folder, look=False)`, and the command on it:

1. Reads `SHA256SUMS` and takes the newest installer of this system, as today. Lines of another
   shape (among them the lines of the `.sig` files) are passed over, as today.
2. When this Bogolang is the newest: nothing more, as today.
3. With `look` (`bogo upgrade --check`): as today. Nothing but the list is fetched and nothing
   is verified.
4. Else it fetches `NAME.sig` BEFORE the installer, and verifies `signed_text(DIGEST, NAME)`
   with `verify`. When the `.sig` cannot be fetched, is too large, or does not verify, it raises
   `UpgradeError` with exactly: `The signature of this release is not right. Nothing was
   downloaded.` followed, on the same line, by one short reason among: `Its signature file
   could not be read.` / `Its signature file is too large.` / `No signature in it is made with a
   key this Bogolang knows.` / `Its signature does not match.` The installer is NOT fetched,
   and no installer file is left in the folder.
5. Then the installer, and its sum, as today. A sum that does not match removes the file, as
   today.
6. The line the command prints after a good download becomes: `Bogolang X.Y.Z is downloaded.
   Its signature and its sum are right: PATH`.
7. Only a newer version is taken, as today: an older release served again is never installed.

The exit codes of the command do not change (2 when it could not be done).

**4. `tools/make_release.py`.**

- `python tools/make_release.py FOLDER`: as today (the sums only), and it now says in one line
  that the release is not signed.
- `python tools/make_release.py --sign FOLDER`: for each installer of FOLDER it writes
  `NAME.sig` first, then writes `SHA256SUMS` over every file of the folder, the `.sig` files
  included. Before it ends it verifies each `.sig` with `bogolang.upgrade.verify` and the keys
  of `bogolang.upgrade.KEYS`, and fails (exit code 1, the `.sig` files removed) when one does
  not verify, with a message that says the public key of the signing key is not in `KEYS`.
- The private key is read from the protected store of the system, under the service
  `bogolang-release` and the name `signing-key`, through the same library `bogolang/secret.py`
  uses. It is never printed, never written to a file by `--sign`, never put in an environment
  variable, never passed on a command line.
- `python tools/make_release.py --new-key`: makes a new key, puts its private half in the
  protected store, and prints ONLY the public half: the KEYID and the line to write into
  `KEYS`. It refuses when a key is already stored, unless `--replace` is given too.
- `python tools/make_release.py --export-key FILE`: writes the private key to FILE (for the
  offline copy the owner keeps), after the owner types the word `export` at a prompt. It
  refuses a FILE inside a git repository or inside the folder of Bogolang.
- `--new-key` and `--export-key` are for the owner at his own keyboard: both refuse to run when
  the standard input is not a terminal.
- For tests, the functions of the tool take the key as an argument (an object of
  `cryptography`), so that a test signs with a key made in memory and never touches the
  protected store.

**5. What does not change.**

- The starter (`starter/`) keeps checking the sum only (decision 8).
- An upgrade FROM 0.1.2 checks the sum only: that version knows no signature. Stated in the
  page, in part 9.
- `BOGO_RELEASES` still names another place for the releases. A copy kept there must hold the
  `.sig` files, or the upgrade stops.

**6. What must be proven before this part is trusted.**

1. Sign and verify with a test key: a right signature; a wrong digest; a wrong name; a
   signature of another key; a `.sig` cut short, empty, of 5000 bytes, with strange bytes; two
   keys of which one is known; a known KEYID with a wrong signature next to a right line.
2. `fetch` against a release served from 127.0.0.1 in the test, with `KEYS` set to the test
   key for the test: taken with a right `.sig`; refused, with nothing downloaded (the test
   server saw no request for the installer), with a missing `.sig`, a wrong one, one of an
   unknown key; refused when `KEYS` is empty; `look` verifies nothing and fetches no `.sig`.
3. `make_release.py --sign` with a key made in the test: the files written, the lines of
   `SHA256SUMS`, the failure when the key is not in `KEYS`.
4. On Windows and on Linux. `mypy --strict bogolang` clean.

### 89.29 Part 6 as built, and the rulings it asked for (2026-11-26)

Built by one worker from the contract of 89.28. A second worker wrote the independent tests
from the contract alone, without opening the code, and wrote them to attack the signature.

**What was built.**

- `bogolang/upgrade.py`: `KEYS` (empty in the repository until the owner's key exists),
  `signed_text`, `key_id`, `verify`. `fetch` reads `NAME.sig` before the installer and stops
  with the sentences of the contract. `cryptography` is imported only where a signature is
  verified: `bogo version` and a plain run do not load it (seen in `sys.modules`).
- `bogolang/web.py`: `download_small(url, limit)`, which reads at most the limit and one byte
  into memory, and refuses first on a stated length that is too large. A `.sig` is never
  written to the disk.
- `tools/make_release.py`, with five forms: the plain run (sums only, and one line that says
  the release is not signed), `--sign FOLDER`, `--new-key`, `--export-key FILE`,
  `--import-key FILE`; `--replace` with the second and the last. The key in the protected store
  is the 32 raw bytes in base64, under the service `bogolang-release` and the name
  `signing-key`. The offline copy is a PEM file with no password.
- Tests: `tests/test_upgrade.py` (41: its release now carries a right `.sig` made with a key of
  the test, and the server of the test records each path asked for),
  `tests/test_make_release.py` (15), `tests/test_signature_independent.py` (107 cases).

**What the independent tests found.** One fault, of the kind this guard exists for:
`--new-key` did not refuse when its standard input was the null device on Windows, where
`isatty()` answers yes for that device. With a pipe it refused. A stand-in for the protected
store caught the write; the real store was never reached and no real key was made. Cured: on
Windows the tool asks the system whether the input is a console (`GetConsoleMode` on its
handle), and the refusal is the first act of each owner command, before a file is read, before
the store is reached and before a key is made.

**The rulings, each now part of the contract of 89.28.**

1. The limit of 4096 bytes holds in `verify` too, not only in `fetch`.
2. The reasons: a `.sig` that is empty or holds no line of the right shape, a line of an
   unknown key, and an empty `KEYS` give "No signature in it is made with a key this Bogolang
   knows."; a line of a known key with a wrong signature gives "Its signature does not match."
3. A line of a `.sig` is taken only in its exact shape: the word `ed25519` in small letters,
   one space, 16 small hexadecimal letters, one space, the 88 signs of the base64 of 64 bytes.
   A line end of Windows is accepted. A tab, two spaces, capitals: another shape, passed over.
4. An entry of `KEYS` whose name is not the `key_id` of its own key is passed over.
5. When a signature is refused, an installer of the same name left in the folder by an earlier
   run is removed, so that nothing is left there.
6. When `--sign` fails, the `SHA256SUMS` it wrote is removed with the `.sig` files, since it
   would name files that are gone.
7. `--import-key FILE` was added: it puts the offline copy back into the protected store and
   prints only the public half. Without it the copy could not be used the day the PC is lost.
   It is an owner command, under the same guard. A file that is not such a key is refused with
   one plain sentence, and nothing of the file is shown.
8. "Inside the folder of Bogolang", for `--export-key`: the repository, the package, the home
   folder of Bogolang, the installed folder, and any folder under one that holds `.git`. The
   command never writes over a file that exists.

**Stated limits.** A release is signed with one key: signing with two at once, for a change of
key, is not built (the side that verifies takes two). The offline copy has no password: where
it is kept is what guards it. The help line of `bogo upgrade` still says "check its sum"; the
pages come in part 9.

**Proven (observed).**

| What | Windows | Linux |
|---|---|---|
| `tests/test_signature_independent.py` | 107 passed | 107 passed |
| `tests/test_upgrade.py`, `tests/test_make_release.py` | 41 and 15 passed | 41 and 15 passed |
| `test_cli`, `test_tools_independent` | 27 and 123 passed | 27 and 123 passed |
| `test_web`, `test_lsp_independent` | not run again in this part | 87 and 29 passed |
| `mypy --strict bogolang`, and on the tool | clean, 62 files; clean | clean, 62 files; clean |

Among the cases that pass: one sign of the signed text changed at any place; a signature of
another key; the name of a known key on the signature of another; a newer version number
served under an installer signed for another name; a release with no signature that is newer
than a signed one (it is refused, the older one is not taken in its place); a `.sig` missing,
empty, cut, of 200 000 bytes; about 1 200 broken or random `.sig` texts, on none of which the
check raises. For each refusal the server of the test saw no request for the installer. Six
names of environment variables that could have been a back door were tried with a key and with
`1`, in the same process and in a new one: none lets a signature pass.

**Not proven.** A real key in the real protected store; the three owner commands at a real
keyboard, and the console check on a real console (it is proven for the null device and for a
pipe): these are the owner's acts at the release. A release served by the real site, which
builds its own `SHA256SUMS` and must first learn to take and to serve the `.sig` files.

- Bernard, 2026-11-26, on the extension of 89.26 in his own VS Code, with the six parts of a
  file made for the look: "all as described". The types under the mouse, the literals, the
  statement words and `ping`, the list after a dot, the jump with F12, and one mark only for
  one mistake.

### 89.30 Part 8: the size of the Linux installation, measured (2026-11-26)

Nothing was changed. The lists of every file of the three layouts, with their sizes and their
SHA-256, are kept outside the repository.

**The growth of 61 MB between 0.1.1 and 0.1.2 does not exist.** The two Linux layouts differ by
10 276 bytes. 445 and 384 are two measures of the same layout.

| Measure | Linux 0.1.2 | Linux 0.1.1 | Windows 0.1.2 |
|---|---|---|---|
| As the build counts: the sum of the sizes, links followed | 445.3 MiB | 445.3 MiB | 233.6 MiB |
| The sizes of the files and of the links themselves | 362.1 MB (345.4 MiB) | 362.2 MB | 245.0 MB |
| The blocks taken on the disk | 383.3 MiB | 383.3 MiB | |
| Files, links | 13 437, 1 048 | 13 436, 1 048 | 11 612, 0 |
| The installer file | 73.5 MB | 73.5 MB | 54.3 MB |

- 445 (the line of the build, Linux): it follows three links and so counts 104.8 MB twice
  (`python` and `python3` to `python3.15`, 34.0 MB each; `libpython3.15.so` to
  `libpython3.15.so.1.0`, 35.7 MB). The log of 0.1.1 says 445 too.
- 384 (said for 0.1.1 in 88.3): the blocks on the disk, rounded up. 0.1.2 gives 384 as well.
- 364 (the install page, Linux): an installed folder, by the sizes of its files.
- 232 (the line of the build, Windows): right. 264 (the install page, Windows): an installed
  folder at an earlier time; the one of 0.1.2 on the build PC is 281 MB, of which 21 MB are
  files Python writes as it runs and 17 MB the uninstaller.

**Where Linux is larger** (sizes of files, MB):

| Item | Linux | Windows |
|---|---|---|
| The interpreter as a program (`python3.15`) | 34.0 | 0.1 |
| The interpreter as a shared library | 35.7 | 7.3 |
| The compiled part of the type checker | 37.1 | 19.8 |
| fontTools | 22.7 | 11.9 |
| numpy and its libraries | 52.6 | 41.8 |
| matplotlib | 26.7 | 22.4 |
| cryptography | 15.8 | 11.4 |

- The interpreter is carried twice on Linux, about 34 MB: the program holds all of it and does
  not load the shared library, which holds it again. Their bytes differ, so a search by SHA-256
  does not see it.
- Files equal by SHA-256 at two paths: 2.6 MB, in small files that packages carry inside each
  other (2.7 MB on Windows).
- Debug sections: 23.5 MB (fontTools 10.4, kiwisolver 5.5, PIL 3.2, nacl 3.0). Symbol tables:
  20.3 MB, in 299 of the 327 ELF files. The engine carried is not the stripped form of
  python-build-standalone, while `bogo engine install` fetches the stripped one.
- A trial of `strip` on copies of eight large files, never on the layout: 11.6 MB less with the
  debug data removed, 28.9 MB less with what is not needed removed, and 4.7 MB less in the
  installer for these eight.

**Possible reductions.** None is made. Each is a change of the installer build and comes with
its proofs: `tools/check_install.py`, the suite on Linux, `bogo pack`, the trial in the
container.

| | Reduction | Disk | Installer | Risk |
|---|---|---|---|---|
| A | One honest size printed by the build and given by the pages | 0 | 0 | none |
| B | The debug sections removed from the compiled files of the packages | 23.5 MB | about 3 MB | low |
| C | Debug data and symbols removed from every compiled file, or the stripped engine | 40 to 44 MB, inferred | 6 to 8 MB | medium |
| D | The shared library of the interpreter dropped | 35.7 MB | 8.5 MB | high: `bogo pack` very likely needs it |
| E | The test folders inside the packages dropped | 10.0 MB | small | low to medium |
| F | The C sources inside the packages dropped | 8.5 MB | small | low |

Not measured: an installed Linux folder on that day (the figure of the container's record was
used); no stripped file was run.

### 89.31 The two examples of the editors page, tried (2026-11-26)

On Bernard's word of the same day (89.27), the two set-ups of `docs/editors.md` were tried from
portable copies, on Windows, each driven by a script and not by a person: Neovim 0.12.6 and
Emacs 31.1. Each download was checked against the sum its site publishes, and the one of Emacs
against its signature. The copies were removed after; nothing was installed.

- Both set-ups work as the page writes them, with the full path of the command in place of
  `bogo`. No line of either had to change.
- In both: the file got its kind (`filetype bogo`, `bogo-mode`), the server started, the mark of
  a wrong type came with the message of the check, the type of a name came back (`gw: IP`), go
  to the definition went to the right line, and completion gave the names of the file, the
  built-in names and the statement words.
- This settles what 89.27 left resting on what is known of the editors: both give their process
  number in `initialize`; `vim.filetype.add({ extension = ... })` gives the kind; a Neovim client
  starts with no root found; the entry of the page is the one Eglot chooses for `bogo-mode`,
  not an entry for Python; `:initializationOptions` in the entry reaches the server.
- `checkDelay` is used by the server: with 5000 in place of 1000 the mark came 2.5 to 4 seconds
  later. With the editor killed and no word to the server, the server and its worker were gone
  within 2 seconds.
- The page: one sentence added (a Neovim client starts with no root folder), and its part "Not
  tried" is now "What was tried", with the versions, the day, and what stays not tried. The line
  of `docs/not-proven.md` says the same.
- Not tried: a person at the keyboard; what the screen shows (the marks, the echo area of
  Emacs, the lists, the colours); Linux and macOS; other versions, among them Neovim 0.11 and
  Emacs 29 and 30, which the page names as the oldest that work. That Emacs 29 carries Eglot
  rests on its documents.
- Tests after the change, Windows: `tests/test_docs.py` 98 passed, `tests/test_page_outputs.py`
  193 passed.

### 89.32 Part 7 as done: `bogo pack` proven on a project (2026-11-26)

`bogolang/pack.py` and `bogolang/packed.py` did not change: this part proves them. The two
packages, approved by Bernard the same day, are `tabulate` 0.10.0 (plain Python) and
`markupsafe` 3.0.4 (compiled, with a ready file for Python 3.15 on both systems). Their three
files were fetched once and each compared with the sum its index publishes. They are kept
outside the repository.

**What was made.**

- `tests/pack_proof/`: a project with `bogo.toml` and `bogo.lock` (the two packages), a main
  program and a second file it imports, saved answers of two devices and five saved syslog
  events (document addresses), and the 13 lines of output expected. The program draws a table
  with `tabulate`, escapes a text with `markupsafe` and names the module that did it (the
  compiled one), writes a report in HTML and a chart in PNG, and has an `on syslog` listener
  that ends by itself.
- `tests/test_pack_proof.py`: one pack for the file. The packed file is moved to another folder
  and run with no `PYTHON*` or `BOGO*` variable and a PATH on which no Python and no Bogolang
  is found. It compares the output line for line, reads the HTML and the PNG back, counts what
  the listener handled, and in a second run sends one live syslog packet to 127.0.0.1.
- `tests/test_pack_project_independent.py`: 26 tests written from the pages alone, on a small
  project made by the test: what `bogo pack` makes and where, the packed file run alone, the
  compiled module loaded from the file's own folder and not from the project, the file run with
  the project renamed away, the options of a packed file, its exit codes, the refusals.
- Both test files skip, with the reason, where `BOGOLANG_PACK_WHEELS` names no folder with the
  three package files.

**Proven (observed).**

| Where | What | Result |
|---|---|---|
| Windows, the development tree | `tests/test_pack_proof.py`; the independent file | 2 passed; 26 passed |
| Windows, the installed 0.1.2 (a copy of the installed folder, see below) | `bogo add` twice, `bogo pack` (99 s, a file of 63 MB), the file run with Python hidden | the expected output, the HTML, the PNG, the five saved events, one live packet |
| Linux, a Red Hat family container with no network card, the installed 0.1.2 | `bogo add` twice, `bogo pack` (54 s, a file of 70 MB), the file run with an empty environment, as the user of the installation and as a user with no Bogolang | the same, in both places |
| Linux, the development tree on the test VM | `tests/test_pack_proof.py` | 2 passed |

`bogo pack` did not change since 0.1.2, so the proofs from the installed 0.1.2 are proofs of the
feature. They are made again from the installers of 0.2.0 at the release.

**Found.**

1. No fault in `bogo pack` or in a packed file.
2. `bogo add` and `bogo pack` make Python write its byte-code files (`.pyc`) into the engine of
   the installation, as any use of Bogolang does. Nothing else is written there. Because the
   brief of the proof forbade any write into the owner's installation, the Windows proof ran
   from a copy of it; the installed folder itself is unchanged, file for file.
3. The container kept for the clean trials holds the Python 3.9 of its system (the one its
   package tool uses). The packed file ran with it off the PATH. A Linux with no Python at all
   is not proven.
4. A fault of the check, not of `bogo pack`: a package with no types that is installed in the
   project, used through its module name, is refused. `import tabulate` then
   `a: str = tabulate.tabulate(rows)` gives "the type of this value is unknown", marked on the
   name of the module, and `f: Untyped = tabulate.tabulate` is refused too. The page and rule
   6.5 say this form works. `from tabulate import tabulate` then `a: str = tabulate(rows)`
   passes, and both test projects use that form. A plain `.py` file of the project works either
   way. Inferred cause: the type checker gives the whole module of such a package no type, and
   the rule against a value with no type then refuses the name of the module itself. Left for a
   decision.
5. `report()` escapes every text it is given, so a text already escaped would be escaped twice.
   Not a fault; the proof program writes its escaped text into its own template.
6. Ten points where the pages do not say enough about a packed file, among them: the name of
   the file on Windows, the exit codes of a packed program, what `--about` prints. For part 9.

**Measured, for the pages.** A packed project: 63 MB on Windows, 70 to 71 MB on Linux. A pack:
99 to 136 s on Windows, 54 to 57 s on Linux.

**Not proven.** A Windows PC with no Python at all (Python was hidden, on the build PC). A
Linux with no Python at all. `watch` in a packed file. A packed file that opens a real session.
`--login` typed at a keyboard in a packed file. The independent file on Linux (it is run with
the whole suite at the release).

### 89.33 Part 9 as done: the pages (2026-11-26)

The pages were brought to what 89.20 to 89.32 built and found. The two pages of the language
were left for the step on a package with no types (89.32, point 4). No version number was
raised: that is the first step of the release.

- `docs/tools.md`. `bogo upgrade`: the signature, checked before the download; the sentence of
  a refusal and its four reasons, as the code prints them; `--check` verifies nothing; a copy of
  the releases must hold the `.sig` files; no setting turns the check off; an upgrade from
  0.1.2 or older checks the sum only; a key that leaked cannot be taken back from versions that
  trust it. `bogo pack`: the name of the file (`.exe` on Windows), its size (about 60 to 75
  MB), the time (one to three minutes), the added packages inside it, what `--about` prints,
  that `--about` and `--help-options` work as the first word only, what `--` does, and the
  exit codes of a packed program (0, 1 for an error the program does not catch, the code given
  to `sys.exit`, 2 for an option refused). Each was tried on one program packed for this part.
- `docs/vscode.md`: what the extension file carries (8 packages, MIT and ISC); the limits of
  the server said once, in `docs/editors.md`, with a link.
- `docs/install.md`: one measure of the size, said as what it is (reduction A of 89.30). The
  files of an installation: about 362 MB on Linux and about 245 MB on Windows, each file counted
  once, 1 MB being 1 000 000 bytes; then what Python writes as it runs (about 20 MB over time)
  and, on Windows, the uninstaller (17 MB). `tools/build_installer.py` prints the size of a
  layout the same way: by `lstat`, each file or link once, no link followed.
- `docs/not-proven.md`: the lines on a packed project and on a packed file with a listener, a
  report or a chart are gone; the server, the signed release and the measured size have their
  lines, each with what was tried and what was not.
- `docs/roadmap.md`: the pace and the months of 2026-11-26 (0.2.0 in January 2027, 0.3.0 in
  February, 0.4.0 in March, 0.5.0 in May, 1.0.0 in June 2027); the points of 0.2.0 as built;
  the Marketplace about a month after 0.2.0, outside its list. Placed in later versions, for
  Bernard to confirm: the hover and go to the definition on a type written after a colon, and
  go to the definition into a Python package, under 0.3.0; the Linux installation without its
  debugging data, under 0.5.0.
- `docs/releasing.md`: the signing key, made once by the owner at his keyboard, with its
  offline copy; `--sign` at each release; the public key in `KEYS` before the tree is frozen;
  the `.sig` files published with the release; the extension file now needs Node and the
  network on the build machine.
- `docs/check-an-installation.md`: one step, since 0.2.0, to see that the server answers in
  VS Code.
- The help line of `bogo upgrade` names the signature. the owner's private guide: `lsp.py`, 111 test files,
  62 source files.

**Found.**

1. A proof of the parser failed since part 4, and was not seen: `tests/test_front_proof.py`
   names one block of `docs/vscode.md` by its line, 68, and parts 4 and 5 moved that block to
   line 71. Four tests failed on Windows at the commits of parts 4 to 7. The Linux run of part
   3 was before the move, and the runs of parts 4 to 7 did not hold this proof. The rule "a
   part that touches the pages also runs the proofs of the parser" (87.18) was not kept for
   parts 4 and 5. The name is corrected to line 71; the proof passes again (26 passed, 4
   skipped, as at the release of 0.1.2).
2. Sizes were given in two units under one name. 234 "MB" for the Windows layout in 89.30 is
   233.6 MiB, that is 245.0 MB. `bogo pack` prints the size of the file it made in MiB under
   the name MB (57 for a file of 60.7 MB), and two other lines of `tools/build_installer.py` do
   the same. The pages now give MB of 1 000 000 bytes everywhere. The printed lines of
   `bogo pack` and of the build tool are left for a decision.

Tests, Windows, after the last edit: `tests/test_front_proof.py` 26 passed and 4 skipped;
`tests/test_docs.py` 98 passed; `tests/test_page_outputs.py` 193 passed; `tests/test_cli.py` 27
passed; `tests/test_tools_independent.py` 123 passed; `mypy --strict bogolang` clean, 62 files.

Not done in this part: the French pages, which live with the site and follow at the release;
the two pages of the language; an installer built with the new printed line.

### 89.34 The owner's key (2026-11-26)

- Bernard made his signing key the same day, at his own keyboard, with
  `tools/make_release.py --new-key`. The private half is in the protected store of his PC. The
  tool printed the public half only, and he gave it: the KEYID `5f024cf808ba3fc3`. The KEYID was
  checked to be the first 16 hexadecimal letters of the SHA-256 of the 32 bytes of the key.
- `KEYS` of `bogolang/upgrade.py` now holds that one key. Three tests said the list was empty
  "until the owner's key is made": they now say what holds from here on. Each entry is 32 bytes
  under its own KEYID; a key of a test is refused by the keys of the repository; a new process
  with the names of every possible back door set holds exactly the keys written in the
  repository and no other.
- His first try used the Python of the system, which does not hold Bogolang, and ended with an
  error of Python before anything was made. The tool now stops there with a plain sentence that
  gives the right command, and `docs/releasing.md` says which Python is meant.
- Tests after the change, Windows: `tests/test_signature_independent.py` 107 passed,
  `tests/test_upgrade.py` 41 passed, `tests/test_make_release.py` 15 passed;
  `mypy --strict` clean on the package and on the tool.
- Still his to do: the offline copy (`--export-key FILE`), kept outside the repository.

### 89.35 A package with no types, used through its name (design, 2026-11-26)

Approved by Bernard on 2026-11-27 ("1-3 Yes"): the way of this section, built in 0.2.0, with
the form `m: Untyped = pkg` kept accepted.

**What was seen.** A package with no types was added to a project (`tabulate` 0.10.0, by
`bogo add tabulate --from FOLDER`). Then `a: str = tabulate.tabulate([[1, 2]])` is refused with
"the type of this value is unknown", marked on the name `tabulate`. `f: Untyped =
tabulate.tabulate` is refused too. With `from tabulate import tabulate`, the same line passes.
A plain `.py` file of the project with no types works in both forms. Rule 6.5 and the page
`docs/language.md` (`conn: Untyped = oldpackage.connect(...)`) promise the first form.

**The cause.** The check runs the type checker with `--ignore-missing-imports` and
`--disallow-any-expr`. For a package installed with no types, the type checker gives the name
from `import pkg` the type `Any`. The second flag reports each expression of type `Any`, except
where the type checker allows it: the thing called in a call, and the value given to a written
type. In `pkg.func(...)` the thing called is `pkg.func`, so it is allowed; but its first part,
the name `pkg`, is checked alone, and it is `Any`. With `from pkg import func`, the name `func`
is itself the thing called, so it passes. A local `.py` file is read by the type checker, so
its name is a real module.

A filter on that one message cannot cure it. The type checker keeps one copy of a message for
a line. Once the message on `pkg` stands, a message on the whole value of the same line, as in
`print(pkg.func())`, is already gone.

**Since when.** Since the first version: the two flags are in the first commit. Tried on 0.1.0
and on 0.1.2: the same refusal. It touches the packages Bogolang carries too. The type checker
finds 13 of them with no types, among them `yaml`, `paramiko`, `textfsm`, `scp`, `serial`,
`pysnmp`, `openpyxl` and `lxml`. A lone file with `import yaml` and `s: str = yaml.dump(...)` is
refused (run). For the twelve others it is inferred from what the type checker's finder says of
them. No case of the conformance set imports such a package, so the set did not see it.

**The rule as it holds from 0.2.0.** A value that enters from a package with no types gets its
type on the line where it enters, or is declared `Untyped`. It never flows on with no type. The
forms `import pkg`, `import pkg as p` and `import pkg.sub` behave exactly as
`from pkg import name` does.

| Form | Before | From 0.2.0 |
|---|---|---|
| `a: str = pkg.func(...)` | refused | right, tested at run |
| `n: int = pkg.CONST` | refused | right, tested at run |
| `f: Untyped = pkg.func` | refused | right |
| `c: Untyped = pkg.connect(...)` or `pkg.Conn(...)` | refused | right |
| `c: Untyped = pkg.connect(...)`, then `b: str = c.read_banner()` | refused | right |
| `import pkg.sub`, then `n: int = pkg.sub.func(...)` or `pkg.sub.CONST` | refused | right |
| `import pkg as p` or `import pkg.sub as p`, then `a: str = p.func(...)` | refused | right |
| `m: Untyped = pkg`, the module itself | right | right (kept: an upgrade breaks no program that passed) |
| `x = pkg.func(...)`, no written type | refused | refused |
| `print(pkg.func(...))`, `print(pkg.CONST)`, an f-string, `if pkg.CONST:` | refused | refused, marked on the whole value |
| `for x in pkg.ITEMS:` | refused | refused |
| `pkg.ITEMS` given to a typed input, `len(pkg.ITEMS)` | refused | refused |
| `b: str = pkg.connect(...).read_banner()`, a chain | refused | refused: the object gets its own line |
| `isinstance(x, pkg.Conn)`, `c: pkg.Conn = ...` | refused | refused |
| `n = t.count()` with `t: Untyped` | the error of 6.6 | the same |
| `from pkg import sub`, then `sub.func()` | refused | refused (a stated limit: `from pkg.sub import func` works) |
| a package that is not installed | "the package X is not installed" | the same |
| a package with types | checked in full | checked in full, unchanged |
| a local `.py` file with no types, the standard library, the built-in names | as before | unchanged |

Every message of a refused row is the one the `from` form gives for the same use.

**The way.** Before the type check, the check asks the type checker's own finder which of the
imported packages it finds with no types. Both of its reasons count: "installed, with no
`py.typed`", and "stubs are known but not installed", the second only when the package itself
is installed. For each such package, and for each part of a dotted import such as `pkg.sub`, a
stub of one line is written into the folder of the check:

```python
def __getattr__(name: str) -> Any: ...
```

The module is then known, and each name read from it is `Any`, as with `from ... import`. The
type checker judges every value itself, so its one message for a line hides nothing.

- The question to the finder is asked in `bogolang/typemap.py`, the one place that reads the
  type checker's objects (87.11). What it newly reads is added to the test of the pinned
  version (87.2, guard 1).
- The stubs live in `gen-check` only. They never reach `gen` and are never run.
- If the question fails (a later version of the type checker), no stub is written and the
  check answers as before this section: nothing that passed is refused for it.
- `m: Untyped = pkg`: with a stub the type checker says a module is not an `Untyped`. That one
  message, on a line that gives the name of a stubbed package to a name declared `Untyped`, is
  taken out, in the place where the check already reads the messages. It is a message of its
  own, so nothing else of the line can hide behind it; a test shows so.

Tried on a copy before this section was written: about 27 lines; every row of the table as
said but the kept one, which is new here; the conformance set and the examples 390 passed, as
before; a warm check 0.54 to 0.69 s against 0.54 to 0.64 s.

Two other ways were tried and are not taken. Taking out the message on the name lets
`print(pkg.func())` and five other forms through with no type, by the rule of one message for a
line. The flag `--follow-untyped-imports` makes the type checker read the package's own code
and guess its types: values such as `pkg.ITEMS` then pass with no written type and no test at
run, and `c: Untyped = Conn(...)`, which works today, is refused.

**The conformance cases** (in `06_types`, after `t33`), with `yaml`, which Bogolang carries
with no types. A test asserts that the type checker still finds `yaml` with no types: the day
that changes, it fails by name, so the cases never test nothing in silence.

- `t34_package_name_typed.bogo`: `import yaml`, `s: str = yaml.dump({"a": 1})`. Right, with output.
- `t35_package_name_untyped.bogo`: `y: Untyped = yaml.safe_load("a: 1")`, then `n: int = y["a"]`. Right, with output.
- `t36_package_name_bare.bogo`: `print(yaml.dump({"a": 1}))`. An error on its line.
- `t37_package_name_no_type.bogo`: `x = yaml.dump({"a": 1})`. An error on its line.
- `t38_package_alias_sub.bogo`: `import yaml.resolver as r`, `res: Untyped = r.Resolver()`. Right.
- `t39_package_name_wrong_at_run.bogo`: `n: int = yaml.dump({"a": 1})`. Stops at run.
- `t40_package_module_untyped.bogo`: `m: Untyped = yaml`. Right, as before.

**What must be proven before it is trusted.**

1. Every row of the table, in the forms `import`, `import ... as` and `from`, on Windows and on
   Linux, by an independent test written from this section before the code is read. It makes a
   small package with no types and a part inside it, adds it to a project with
   `bogo add --from`, and checks each row.
2. A package with types is never given a stub: one with `py.typed`, one with its stubs
   installed beside it, one whose `py.typed` says partial.
3. A package that is not installed keeps its own message, also inside a `try` that catches the
   failure of the import.
4. A local `.py` file or folder with the name of an installed package keeps its own types.
5. The conformance set, the examples, the whole suite and the proofs of the parser pass;
   `mypy --strict bogolang` clean.
6. The time of a check, cold and warm, on the largest project at hand, before and after.
7. The language server gives the same mistakes as `bogo check` on these forms.
8. The pages: rule 6.5 and its neighbours in `docs/language-reference.md`, the paragraph of
   `docs/language.md`, and the stated limit of `from pkg import sub`.

### 89.36 The package with no types, as built (2026-11-27)

Built by one worker from 89.35. A second wrote the independent tests from 89.35 alone, without
opening the code.

**What was built.**

- `bogolang/typemap.py`: `without_types(args, names)` asks the type checker's own finder which
  of the imported names it finds with no types. What it reads is listed in the test of the
  pinned version.
- `bogolang/checker.py`: the stubs are written into `gen-check` before the type check; the
  lines `m: Untyped = pkg` are found, and on them the one message "a module is not an
  `Untyped`" is taken out, beside the filter that already existed for the `from` form.
- The three points the trial had left. A package counts only when its folder or its file is in
  one of the finder's own package folders, which is the test the type checker itself uses for
  "found, with no types": `tabulate` where it is absent gets no stub. The question and the
  writing of the stubs sit in one guard: on any failure every stub written is removed and the
  check runs as before this section. The kept form holds for a name, a dotted name and an
  alias.
- A correction of 89.35: the stub is three lines, not one. It also needs the import of `Any`
  and a comment that tells the type checker to allow it there; without them the type checker
  refuses the stub itself. Each part of a dotted import is asked of the finder on its own.
- `conformance/06_types`: `t34` to `t40`, under the new rule 6.5.1. The set holds 350 cases.
  `tests/test_typemap.py` fails by name if `yaml` is one day found with types.
- `tests/test_untyped_package.py` (6, the builder's) and
  `tests/test_untyped_package_independent.py` (76, from the design alone; it makes six small
  packages by hand, with no network: no types with a part inside, `py.typed`, `py.typed` saying
  partial, stubs installed beside the package, and one for a local file of the same name).
- The pages: rule 6.5.1 and limit 13.17 of `docs/language-reference.md`, one paragraph of
  `docs/language.md`.

**Read of the design, now part of it.** Inside a `try` that catches the failure of its import,
a package that is not installed gets no stub: a use through its name there is refused, as
before.

**Proven (observed).**

| What | Windows | Linux |
|---|---|---|
| `tests/test_untyped_package_independent.py` | 76 passed | 76 passed |
| `tests/test_untyped_package.py`, `test_typemap.py` | 6 and 9 passed | 6 and 9 passed |
| `test_conformance` (350 cases), `test_examples` | 354 and 43 passed | 354 and 43 passed |
| `test_checker`, `test_untyped`, `test_untyped_by_type` | 23, 8, 31 passed | 23, 8, 31 passed |
| `test_messages`, `test_message_catalogue`, `test_docs`, `test_page_outputs` | 42, 112, 98, 193 passed | 42, 112, 98, 193 passed |
| The server: `test_lsp`, and its two independent files | 17 passed | 17, 29, 96 passed |
| The proofs of the parser | front 26 and 4 skipped; map of types 367 and 86 skipped; writer 10 and 2 skipped, after the correction below | front, parser, lexer and the map of types passed; the writer failed on one test, see below |
| `mypy --strict bogolang` | clean, 62 files | clean, 62 files |

- Each row of the table of 89.35 comes out as written. On the 123 programs of the trial, the
  forms `import pkg` and `import pkg as p` give the result and the messages of the `from` form,
  line for line.
- On the code before this section, `t34`, `t35`, `t38` and `t39` are refused; `t36`, `t37` and
  `t40` answer as now.
- The independent tests found the stub of their package in `gen-check` only, none in `gen`,
  none for a package with types. The server gives the mistakes of `bogo check` on a right form
  and on two refused ones.
- The time of a check, five warm runs, Windows: 1.31 to 1.41 s after against 1.32 to 1.38 s
  before on the largest example; about 0.03 s more for a file that imports `yaml`, inside the
  noise.

**Found.**

1. The proof of the writer had failed since part 4, as the proof of the front had (89.33): it
   too names the block of `docs/vscode.md` by its line, 68, in its table `ALLOWED`, and the
   block is at 71. The run of part 9 corrected the proof of the front and did not hold the one
   of the writer. Seen in the Linux run of this section; corrected; it passes on Windows. All
   five proofs are run with the whole suite at the release.
2. On one line that was refused before and is still refused, the words changed:
   `m: Untyped = pkg if c else pkg` now gets "the type check refuses this line" in place of
   "the type of this value is unknown". Not a row of the table. Left as it is.
3. In an editor, the mouse on the name of such a package now shows that it is a module. No
   definition leads into a stub.
4. Twice the builder wrote a small script whose text holds backslashes through a shell
   heredoc, against the rule of the project. The results were checked and the tests pass.

**Not proven.** The time of a check in a project with its own environment. A local folder, not
a file, with the name of an installed package. The twelve other carried packages in a real
check (`yaml` was run).

- Bernard, 2026-11-27: the offline copy of his signing key is made (89.34), and it is held by
  his encrypted backup. `tools/make_release.py` now answers a path with spaces and no quotes
  with one plain sentence.

### 89.37 The release of 0.2.0: what was built and tried (2026-11-27)

The order is 89.16. Step 1 was done as 88.2 says for 0.1.2: the same kinds of line were
changed and the same kinds were left. The extension was at 0.2.0 already (part 4). The
roadmap says "Released" for 0.2.0 and gains a bullet for 89.35.

The tree was frozen at `22f1174`. The scan for private words found 0. Everything below was
made from that one tree.

| Step | Observed |
|---|---|
| The extension file | `bogolang-0.2.0.vsix`, 509 633 bytes, made with `tools/make_vsix.py`, sha256 begins f996b3ff. The 8 packages of the lock file inside, and no other |
| The Windows installer | `bogolang-0.2.0-windows-x64.exe`, 54 725 324 bytes, sha256 e3fbec55a74ac3e666ced8457d6d8052a3b75546403383c1504c767dc725ac74. Its proof: "PASSED: nothing from outside was used". The layout holds 11 554 files, 243.9 MB |
| The Linux installer | `bogolang-0.2.0-linux-x64.run`, 73 925 731 bytes, sha256 651465233762bb003af9f6ca547f11ce7f189d2e6e78dcd023e9a3a1b47f95ad. The same proof, passed. The source was made with `git -c core.autocrlf=false archive`. No text file holds a CR: 0 of 186, counted on the Linux side. The layout is 362.7 MB |
| `binutils-2.45.tar.xz` | The same file as in 0.1.1 and 0.1.2: 27 868 232 bytes, sha256 c50c0e7f9cb188980e2cc97e4537626b1672441815587f1eab69d2a1bfbef5d2 |
| The inputs of both builds | The same engine files, the same Inno Setup, the same 24 library files and the same makeself as for 0.1.2, by their sums |
| The full suite, Windows | 113 files, 14 099 passed, 0 failed, 107 skipped |
| The full suite, Linux | 113 files, 14 069 passed, 0 failed, 137 skipped |
| The type check | `mypy --strict` clean on 62 source files, on both |
| The signatures and the sums | `tools/make_release.py --sign`, run by Bernard at his keyboard: "5 files, 2 installers" and "signed: 2 installers, each verified with KEYS". One `.sig` of 114 bytes beside each installer. The three sums above did not change |

The suite ran on the tree of step 1 before its commit. No file changed between that run and
the commit, so the commit holds the tree that was tested. The suite ran before the builds
this time, and no build asked for a change.

The trials, each an upgrade from the published 0.1.2, with the release served from a folder
on the machine itself. That folder held sums only and no signature: 0.1.2 knows no signature
(89.11).

| Trial | Observed |
|---|---|
| Linux (Rocky Linux 9.4, a container with no network card) | `bogo upgrade` in 8.5 seconds; a marker file put in the old installation was gone; four requests, all from 127.0.0.1. The thirteen examples: check, run and test, the same line counts as with 0.1.2. The trial of 78.3. `bogo pack`, 50 seconds. The proof of own resources: PASSED. The ping message as with 0.1.2. The installer over itself; removal, with the home as at the start; a fresh install |
| Windows, the owner's installed 0.1.2 on the build PC, before | All files of the published 0.1.2 were there with the same sums, byte-code files set aside |
| Windows, the upgrade | `bogo upgrade --check`, then `--yes`: the download, its sum right, the installer started. Its window waited for a person, as with 0.1.1 and 0.1.2. It was closed and the same downloaded file was run silent. It ended clean in about 59 seconds |
| Windows, after | `bogo version` says 0.2.0. All 11 554 files of the build are there with the same sums. The 25 pages equal the frozen tree, line ends set aside. 39 commands on the thirteen examples, all clean, the same lines as with 0.1.2. The proof of own resources on the installation: PASSED. Five requests, all from 127.0.0.1. The PATH, the shortcuts and the file types did not change |
| `bogo lsp` of each installation, with a small test client (new) | `initialize`; one file with a mistake opened; one diagnostic, "this value is an IP, but the variable is declared as Rate"; one hover, "`192.0.2.1` is an IP"; `shutdown`, `exit`. The server ended with code 0 and left no process, on both systems |

The signed release, verified by the installed 0.2.0 on Windows (step 8). The code of the
installation ran unchanged but for one thing: the trial made it believe it was an older
version, so that the path of an upgrade ran. Three folders were served on 127.0.0.1. No
installer was started.

| Served | Observed |
|---|---|
| The signed release as it is | The `.sig` was read and verified, then the installer was fetched and its sum was right |
| The same installer and its line, with no `.sig` | Refused: "The signature of this release is not right. Nothing was downloaded. Its signature file could not be read." No installer was asked for |
| The same, with the `.sig` of the other installer under its name | Refused: "... Its signature does not match." No installer was asked for |
| The line of each installer against its `.sig` | Right for both. The Linux one was verified on Windows, by its line, since a Windows Bogolang does not fetch it |

Found by the work:

1. A version that is the newest asks for no signature: `bogo upgrade` of 0.2.0 answered "is
   the newest version" from a list with no signature. This is the code as written: the
   signature is verified when a newer installer is about to be fetched. Left as it is.
2. The Windows upgrade removed the old byte-code files with the old engine folder: 825 before,
   107 after. So did the Linux one.
3. On the Linux test machine the 26 tests of `tests/test_pack_project_independent.py` are all
   skipped: the command `bogo` is not beside the Python that runs them. They pass on Windows.
   Part 7 proved the feature on Linux by a trial (89.32).
4. `docs/install.md` says the Windows installer file is "about 54 MB". It is 54.7 MB. Not
   changed: the tree was frozen.

Not proven:

- A real upgrade from 0.2.0 to a later signed version, with the installer started. No later
  version exists yet.
- The Linux `.run` fetched and verified by a Linux 0.2.0. Its signature was verified by its
  line only.
- A person following the pages of the Windows installer by hand.
- VS Code with the extension file of this build. The file of part 4 was looked at (89.26);
  this one is built from the same sources and has the same size.
- In the trials the server was asked one hover. Completion, go to the definition, edits and
  saves are in the suite, not in the trials.
- The ping case with the setting open, on Linux.

Not done yet: Bernard's proof of 89.14 (`watch` on a real terminal, Ctrl+C at a keyboard).
His acts: the upload of the six files, the site, and later the Marketplace.

### 89.38 Ctrl+C at a real keyboard: what the proof found, and the fix (design, 2026-11-27)

**The proof of 89.14, Windows Terminal, the installed 0.2.0 of 89.37.** Bernard ran
`examples/watch_alert` with `--replay saved`, twice.

- With no key pressed: the two hosts drawn, the summary of 3 readings, the alert line, "Done
  after 4 turns.", exit code 0. As the page says.
- With Ctrl+C during the watch: the summary of the watch first, as the page says. Then two
  tracebacks of Python, with lines of Bogolang's own files and of Python's: one from the run
  (`_exec.py`), one from the command that waits for it (`cli.py`). Exit code -1073741510, the
  code Windows gives a program ended by Ctrl+C.

The classic console was not tried. Read in the code, not tried: 0.1.2 and older do the same,
since the run does not catch Ctrl+C in any of them. The suite could not see it: its tests
raise `KeyboardInterrupt` inside one process, and no test presses a key.

**Why it is corrected before 0.2.0 goes out.** A `watch` or an `every` with no end "runs until
Ctrl+C": Ctrl+C is the normal way to stop such a program. Nothing of 0.2.0 was published yet
(Bernard, 2026-11-27: "B", the fix first).

**The rule.** A program stopped by Ctrl+C ends as a stop, not as an error:

1. Everything that already runs on a stop still runs, in the same order: the summary of a
   `watch`, the sentence of a `change` about its rollback (unchanged, `docs/changes.md`), the
   run record.
2. Then one line on the error output: `bogo: stopped by Ctrl+C.` No traceback, no line of a
   file.
3. The exit code is 130 on both systems. It is the usual code of a program stopped by Ctrl+C
   on Linux; on Windows it replaces -1073741510, which no script can test with ease.
4. The command `bogo run` that waits for the run prints nothing of its own and gives the exit
   code of the run.

**Unchanged.**

- A program that keeps listening at the end of `main` (29.5): Ctrl+C closes the listeners,
  the counts are printed, and the code is 0 or 1 as before. That case catches Ctrl+C itself.
- `listen(duration)` and `bogo shell`: as before.
- A program that catches `KeyboardInterrupt` itself keeps doing so: the rule applies only
  when the stop reaches the end of the run.

**The code.**

- `bogolang/_exec.py`, `main`: one more `except`, for `KeyboardInterrupt`, beside the two it
  has. It sets the code; the line is printed after the `finally` that writes the run record,
  so that the record comes first as the rule says. That `finally` is not touched. A packed program runs through the same function, so it gets the same end.
- `bogolang/cli.py`, `cmd_run`: while it waits for the run, Ctrl+C is given a function that
  does nothing, and the old handling is put back after. This is what `cmd_shell` already does,
  for the same reason.

**The tests.** One starts a real run in its own process, of a program that waits, sends it the
stop of the system (SIGINT on Linux; on Windows the console event CTRL_C, or a skip said
plainly if the event cannot be sent there), and checks the one line, the
absence of the word Traceback, the code 130 and the run record. One calls `_exec.main` on a
program that raises `KeyboardInterrupt`, on both systems.

As built (2026-11-28): on Windows a new process group does not get the event, since "Ctrl+C
ignored" is inherited with it. The test starts a small helper in a console of its own, with no
window; the helper turns Ctrl+C back on, starts `bogo run`, and sends the event to that whole
console, so that the command and the run both get it, as with a key. The second test goes
through `bogo run` on a program whose `main` raises `KeyboardInterrupt`. A packed program
stopped by Ctrl+C was not tried: its end is read in the code.

**The pages.** `docs/watch-listen.md` and `docs/tools.md` say the line and the code 130.
`docs/not-proven.md`: `watch` drew on Windows Terminal and Ctrl+C was pressed there, with the
date; the classic console and Ctrl+C under `bogo test` stay not proven. The roadmap gains a
bullet in the 0.2.0 section.

**Not in this fix.** Ctrl+C during `bogo test`, `bogo check` or `bogo pack`: not looked at.
Stated in `docs/not-proven.md`.

**The release again.** The tree of 89.37 is no longer the tree of the release. After this fix:
a new frozen commit, the extension file, both installers, the trials, the suites, the
signatures and the verification, all once more, and Bernard's proof again on the new
installation, in both terminals. The record follows as 89.39. The files of 89.37 are kept
aside and are never published.

### 89.39 The release of 0.2.0, second build: what was built, tried and published (2026-11-28)

The files of 89.37, built from `22f1174`, were set aside and never published: Bernard's proof
found the fault of 89.38 on them. The release was built again from `d91e303`, which holds the
fix. The scan for private words found 0. Everything below was made from that one tree.

| Step | Observed |
|---|---|
| The extension file | `bogolang-0.2.0.vsix`, 509 633 bytes, sha256 begins b89c303f. The 8 packages of the lock file inside, and no other |
| The Windows installer | `bogolang-0.2.0-windows-x64.exe`, 54 732 857 bytes, sha256 fdbed9a848f0241582ec816dc2b9ea408c90d3e2a24d583ba467b072e368b0b3. Its proof: "PASSED: nothing from outside was used". 11 554 files in the layout |
| The Linux installer | `bogolang-0.2.0-linux-x64.run`, 73 941 348 bytes, sha256 71b02204333466d82bc90c38ff08a681b3b05000287bfcc0bc1c478c45c1fd5f. The same proof, passed. Source from `git -c core.autocrlf=false archive`. No text file holds a CR: 0 of 186, counted on the Linux side |
| `binutils-2.45.tar.xz` | The same file as before: 27 868 232 bytes, sha256 c50c0e7f9cb188980e2cc97e4537626b1672441815587f1eab69d2a1bfbef5d2 |
| Against the first build | The same file names. By sum, what the fix explains differs: `_exec.py`, `cli.py`, four pages, the extension file, the record of the package. The rest that differs is build stamps: the launcher (3 bytes), the 34 small programs that pip writes, and the record files that list their sums |
| The full suite, Windows | 114 files, 14 102 passed, 0 failed, 108 skipped |
| The full suite, Linux | 114 files, 14 072 passed, 0 failed, 138 skipped. The test that sends a real SIGINT passed |
| The type check | `mypy --strict` clean on 62 source files, on both |
| The signatures and the sums | `tools/make_release.py --sign`, run by Bernard at his keyboard: "5 files, 2 installers" and "signed: 2 installers, each verified with KEYS" |

The suite ran on the tree of the fix before its commit; no file changed between that run and
the commit.

The trials:

| Trial | Observed |
|---|---|
| Linux (Rocky Linux 9.4, a container with no network card) | From the published 0.1.2: `bogo upgrade` in 8.4 seconds, served on 127.0.0.1, sums only; the marker file gone. The thirteen examples, the trial of 78.3, `bogo pack`, the proof of own resources, the ping message, `bogo lsp` with the test client. The installer over itself, removal, a fresh install |
| Windows, the build PC | The first build was installed there. The new installer was run silent over it: 58 seconds, exit 0. All 11 554 files of the build are there with the same sums. The 25 pages equal the frozen tree. 39 commands on the thirteen examples, all clean. The proof of own resources: PASSED. `bogo lsp` with the test client. The PATH, the shortcuts and the file types did not change |
| Ctrl+C on the installed `bogo run`, Windows | A real Ctrl+C event of the console, sent during the watch of `examples/watch_alert`, three runs: the summary of the watch, then `bogo: stopped by Ctrl+C.` alone on the error output, exit code 130 from the launcher, no process left |
| Ctrl+C on the installed `bogo run`, Linux | SIGINT to the whole process group, as a terminal sends it, three runs: the same |
| The signed release, verified by the installed 0.2.0 on Windows, as in 89.37 | The signed release: verified, fetched, sum right. With no `.sig`: refused, nothing downloaded. With the `.sig` of the other installer: refused, nothing downloaded. The line of each installer against its `.sig`: right |

A true `bogo upgrade` on Windows from the published 0.1.2 was shown with the first build
(89.37). It was not run again: both builds are 0.2.0, and the code of the upgrade is the same
in both.

**Found: a packed program on Linux does not end as 89.38 says.** The example packed with
`bogo pack`, stopped by SIGINT to the whole group:

| The signal came | Observed |
|---|---|
| During the watch, later turns | The one line and the code 130, but the summary of the watch is missing |
| Early in the run | A traceback from the writing of the run record, and exit code 1 |
| To the program's own process only | As 89.38 says: summary, the one line, 130 |

Inferred, not read in the code of the tool: a packed file runs as two processes, the starter
of PyInstaller and the program. A terminal sends the stop to both, and the starter passes its
own on, so the program gets it twice within milliseconds, and the second cuts the handling of
the first. So the sentence of 89.38 "a packed program runs through the same function, so it
gets the same end" is wrong on Linux, and so is the sentence of `docs/tools.md` that gives a
packed program "the same one line". Two quick presses on a plain `bogo run` can do the same
(inferred). Older versions printed a traceback at every Ctrl+C, so this is no step back.
Bernard, 2026-11-28: 0.2.0 goes out as built; the correction is for 0.2.1. A way seen for it:
a second stop that comes within half a second of the first is the same key press, and is
dropped.

**Published, 2026-11-28, on Bernard's word.** The site's own command loaded the copy of
`d91e303`, made the release 0.2.0 as "preview", sent the five files, each sum checked by the
site, compared the sums served with the folder, then set 0.2.0 "current" and 0.1.2 "end of
life", and added the news item. Checked after: the address of the releases serves the five
lines of `SHA256SUMS` as signed, and both `.sig` files with their sums; `bogo upgrade --check`
of the installed 0.2.0 answers "Bogolang 0.2.0 is the newest version."; the pages of the fix
are served in English and in French.

Not proven:

- Ctrl+C at a real keyboard on this build, in Windows Terminal and in the classic console.
  The tests and the trials sent the stop of the system; a person has pressed the key on the
  first build only.
- An installer downloaded from the live site and installed. The site checked each sum.
- A real upgrade from 0.2.0 to a later signed version; the Linux `.run` fetched by a Linux
  0.2.0.
- Ctrl+C on a packed program on Windows, during an `every` loop, with the run record printed,
  under `bogo test`, `bogo check` and `bogo pack`.
- What 89.37 lists and this section does not take back.

Not done: the Marketplace, about a month later, on the owner's account.

### 89.40 Ctrl+C at a real keyboard, on the released 0.2.0 (2026-11-28)

The proof of 89.14 again, by Bernard, on the installed 0.2.0 of 89.39, with
`examples/watch_alert` and `--replay saved`.

**Windows Terminal (PowerShell).**

- With no key pressed: the two hosts drawn in place, the summary of 3 readings, the alert line,
  "Done after 4 turns."
- With Ctrl+C pressed during the watch: the two hosts drawn, the summary of 2 readings, then
  the one line `bogo: stopped by Ctrl+C.` No traceback. The prompt came back, and
  `$LASTEXITCODE` was 130.

This is the rule of 89.38, seen by a person at a keyboard.

**The command prompt (`cmd.exe`).** With Ctrl+C pressed during the watch: the two hosts drawn,
the summary of 3 readings, then the one line `bogo: stopped by Ctrl+C.` No traceback, no
question of Windows about a batch job. The prompt came back, and `%errorlevel%` was 130.

The window of that first command prompt is not known: on this PC the setting of Windows for
the default terminal is not set, so a plain `cmd` most likely opens in Windows Terminal.

**The classic console of Windows**, opened with `conhost cmd` (Bernard: "Yes", it was that
window).

- With no key pressed: the whole run, "Done after 4 turns.", `%errorlevel%` 0.
- With Ctrl+C pressed during the watch: the two hosts drawn, the summary of 2 readings, then
  the one line `bogo: stopped by Ctrl+C.` No traceback, no question of Windows. `%errorlevel%`
  was 130.

So `watch` draws and Ctrl+C ends a run as 89.38 says in both windows of Windows, at a real
keyboard. This closes the proof of 89.14. Still not pressed at a keyboard: Ctrl+C on a program
that keeps listening, on a packed program, and on Linux.

## 90. Version 0.3.0: devices, first part (design, 2026-11-28)

Bernard, 2026-11-28: "start version 0.3.0". There is no 0.2.1: what the release of 0.2.0 left
open goes into this version (89.39). Also decided by him on that day: the extension goes on
the VS Code Marketplace with version 1.0.0, not a month after 0.2.0. `docs/roadmap.md` says so
from this commit on.

This section is the design. No code is written before Bernard approves it. Each part then gets
its exact contract in a section of its own, as in 89.

### 90.1 What 0.3.0 holds

From the roadmap, "devices, first part":

| # | What |
|---|---|
| D2 | The access-list test on object groups, IPv6 lists and ASA lists, and where a list is applied and in which direction |
| D4 | `snapshot` and `routes` inside a VRF |
| D5 | The record of a change shows which line went in before a refused one |
| D6 | A warning of the device during a change is noticed and shown |
| D9 | Strict host keys as an option of a session |
| L1 | In the language server: hover and go to the definition on a type of the file's own written after a colon |
| L2 | In the language server: go to the definition into the file of a Python package |

Carried over from 0.2.0:

| # | What |
|---|---|
| C1 | A packed program on Linux gets the stop of Ctrl+C twice (89.39) |
| C2 | Ctrl+C on a packed program on Windows, and during `bogo test`, `bogo check` and `bogo pack`: never looked at |
| C3 | The 26 tests of `tests/test_pack_project_independent.py` are skipped on the Linux test machine |
| C4 | `bogo upgrade` on Windows starts the installer with its window, which waits for a person, even with `--yes` |

### 90.2 The state today, read in the code on 2026-11-28

- **The access-list test.** `acl(cfg, name)` reads a list from a configuration object, never
  from a device, and `.permits(src, dst, port, protocol, src_port)` gives a `Verdict`. It works
  on `ios`, `iosxe` and `junos`; the table of platforms refuses `asa` and `nxos`. It stops with
  an `AclError` on `object-group`, `object`, `any4`, `any6` and `interface` in an address, on
  an IPv6 address or an IPv6 list, and on `established`, `time-range`, `fragments`, `dscp` and
  the like when the line is reached. Nothing reads where a list is applied. The independent
  tests hold a second evaluator, written apart, fed with generated lists. The tests hold no
  real ASA text.
- **Routes and snapshots.** `routes(d, vrf="NAME")` works on a live device (`ios`, `iosxe`,
  `nxos`, `junos`; refused on `asa`). `snapshot(d)` reads the global table only. Its rows have
  a `vrf` column already, and `compare` uses it in the key of a route. The file of a snapshot
  has `"version": 1`, and the loader refuses any other version. Nothing lists the VRFs of a
  device.
- **A change.** On IOS, IOS-XE, ASA and NX-OS all the apply lines go in one call, which stops
  at the first line the device refuses; the text the device answers is thrown away. The record
  then marks every apply line as failed, with the same error. On Junos the lines go one by
  one and each answer is read, but only for a refusal. No answer is looked at for a warning.
  Under `--replay` a change gets no answer of a device at all.
- **Host keys.** A session accepts an unknown host key, for the device (the choice of netmiko)
  and for the jump host (`AutoAddPolicy` of paramiko). No file of known hosts is read. The
  tests replace both libraries by fakes; no SSH server runs in them.
- **The language server.** Hover and go to the definition look a name up in rows made from
  the tree of the type checker. A name inside an annotation is not an expression there, so it
  has no row (inferred from the code; no section says why). For a name of a Python package
  the type checker gives no line, since it takes the package from its cache (89.21); the code
  holds no rule against a file outside the project.
- **Ctrl+C.** The run catches it (89.38). `bogo test` starts its child with no quiet wait, and
  `_test.py`, `checker.py` and `pack.py` hold no handling of it.
- **`bogo upgrade`.** On Windows it starts the downloaded file with no option at all.

### 90.3 Saved answers first

Three parts depend on how real devices write and answer. Before each is built, its forms are
read from real devices, read-only, on Bernard's word and on devices he names. Real names and
addresses are replaced by the ranges kept for documents before a line enters the repository.

| For | What is read | From |
|---|---|---|
| D2 | The lines `object`, `object-group`, `access-list` and `access-group` of a running configuration | One ASA |
| D2 | An IPv6 list, an `object-group`, and the lines that apply a list (`ip access-group`, `ipv6 traffic-filter`, `access-class`) | One IOS-XE device, or more |
| D4 | The list of VRFs and the routing table of one VRF | One IOS-XE device with VRFs; the virtual Junos of the lab, given one routing instance on his word |
| D6 | The answer of a device to a line it takes with a warning | A lab device he names, in one small change with its rollback written first |

If no device can be named for a form, the part is built from the maker's published syntax, and
`docs/not-proven.md` says so for that form.

### 90.4 Part 1: Ctrl+C (C1, C2)

1. **The double stop.** In the run, a stop that comes within half a second of the one before
   is the same key press, and is dropped. A stop that comes later is a new one and works as
   before. The run sets its own handling of the signal at its start, in the main thread, for
   this only. A program that sets its own handling keeps it.
2. **A packed program.** Nothing more: it runs through the same function. It is tried on Linux
   with the signal to the whole group, and on Windows with the event of the console.
3. **The other commands.** Every command of `bogo` stopped by Ctrl+C ends with the one line
   `bogo: stopped by Ctrl+C.` and the code 130, with no traceback. `bogo test` waits for its
   child quietly, as `bogo run` does, and the child prints the line once. A stop during
   `bogo pack` leaves no half-made file where the packed file is expected.
4. The paragraph "A fault of 0.2.0" leaves `docs/tools.md`.

Not changed: `bogo shell` (Ctrl+C stops the running line), a program that keeps listening.

### 90.5 Part 2: the record and the warnings of a change (D5, D6)

1. **Line by line everywhere.** On IOS, IOS-XE, ASA and NX-OS the apply lines and the rollback
   lines are sent one at a time inside one configuration mode, and each answer is kept. The
   first refused line stops the sending, as today.
2. **The record.** Each line gets its own entry with its own time: accepted (`ok` true),
   refused (`ok` false, with the device's words), or not sent (`ok` false, error `not sent:
   the line before was refused`). So the record shows which lines went in.
3. **The message.** The `ChangeError` of a refused line names that line and says how many
   lines went in before it. `ChangeError` gains two fields: `refused` (the line, or an empty
   text) and `applied` (the lines that went in).
4. **A warning.** Any text a device answers to a line it takes is a warning. It is shown on
   the error output at once, as `warning: DEVICE answered to 'LINE': TEXT`, and written in the
   record of that line, in a new last column `said`. On Junos the words after `warning:` in an
   answer are read the same way, at each step, the commit included.
5. **A warning does not stop a change.** The `verify` lines stay the test of a change. A
   program that wants to stop reads the warnings: the object of the block (`change ... as c`)
   gains `c.warnings`, a list of (line, text).
6. Under `--replay` and `--dry` no device answers, so no warning can come. The tests use the
   fakes they have, with answers taken from 90.3.

The new column is the last one, so a tool that reads the record by the names of its columns
keeps working.

### 90.6 Part 3: strict host keys (D9)

1. `ssh(d, via=None, strict=False)`. With `strict=True` the key of the device, and of the jump
   host when there is one, must be known. An unknown key and a changed key are both refused,
   before any login is sent, with a sentence that says which host, which of the two cases, and
   how to make the key known.
2. Known keys are read from the file of the user that OpenSSH keeps (`known_hosts` in the
   folder `.ssh` of the home), and nowhere else. Bogolang never writes that file. An engineer
   makes a key known with the tools of OpenSSH, and the page says how.
3. A project can ask for it everywhere: `strict_host_keys = true` in `bogo.toml`. Then
   `strict=False` in a call is refused by the check, so that a project cannot be weakened by
   one line.
4. The default stays as today, so no script breaks.
5. The tests start a small SSH server on 127.0.0.1, made with the SSH library Bogolang
   carries: a known key, an unknown key, a changed key, and the same three through a jump.

### 90.7 Part 4: `snapshot` and `routes` inside a VRF (D4)

1. A new built-in name, `vrfs(d) -> list[str]`: the names of the VRFs of a device, on `ios`,
   `iosxe`, `nxos` and `junos`. On `asa` it is refused, as `routes` with a `vrf` is.
2. `snapshot(d, vrfs=[])`. With names, the table of each is read too. `snapshot(d,
   vrfs=vrfs(d))` reads them all. With no names it does what it does today, at the speed of
   today.
3. A snapshot knows which VRFs it read. `routes(s, vrf="NAME")` gives the rows of that VRF; an
   empty table is an answer, and a VRF that was not read is an error that says so.
   `routes(s)` gives the global table only.
4. `compare` covers the VRFs both snapshots read, and says which were read by one only.
5. A snapshot file made by an older Bogolang still loads: it read no VRF. Whether the number
   of the format moves from 1 to 2 is settled in the contract, by what the old loader does
   with a key it does not know.

### 90.8 Part 5: the access-list test (D2)

The rule does not move: when the answer is not certain, the test raises `AclError` and names
the line. Each piece below is built and shown alone, in this order.

1. **Object groups on IOS and IOS-XE.** Network groups (`host`, a network with its mask, a
   group inside a group) and service groups (protocols, ports, a group inside a group) are
   read and used where a line names them. A group that is missing, empty, or holds a form the
   test does not know stops the test when its line is reached.
2. **IPv6 lists.** `ipv6 access-list NAME`, asked with IPv6 addresses. The rules that IOS adds
   at the end of an IPv6 list for neighbour discovery are part of the answer: a question of
   ICMP that reaches the end of the list is refused with an `AclError`, since the test does
   not ask for the kind of ICMP. A list of one family asked with an address of the other is a
   mistake of the caller, said as today.
3. **ASA.** `acl` works on the platform `asa`: lists `extended` and `standard`, with `object`
   and `object-group` of networks and services, `any`, `any4`, `any6`, masks written as masks,
   `inactive` lines left out. A line with a time range, a name of a host on the net, a user or
   a security group stops the test when reached. Lists of other kinds are refused by name. The
   page says what the test does not know: it reads the list, not the address translation
   around it.
4. **Where a list is applied.** `Acl.applied`: a list of uses, each with the place (an
   interface, a line of the device, or the whole device), the direction (`in` or `out`) and
   the line of the configuration. `Acl.other_uses`: the other lines of the configuration that
   name the list, as texts, for a person to read (a route map, a translation, a class). The
   test does not say what such a line does with the list.

The independent tests come first for each piece: a second evaluator written from the contract
before the code is read, generated lists, and the real forms of 90.3. Each form the test does
not understand is listed in the page with its refusal.

NX-OS lists are not in this version.

### 90.9 Part 6: the language server (L1, L2)

1. **A type after a colon.** A name of a class of the file, or of another file of the project,
   written inside an annotation gets a row: of a variable, a parameter, a result, and inside
   brackets, as the `Link` of `list[Link]`. Hover shows what it shows on the name of the class
   elsewhere, and go to the definition leads to the class.
2. **Into a Python package.** The type checker knows the full name of what is under the mouse,
   though not its line. The server finds the source file of that module in the project
   environment or in the engine, without running any of it, reads it as text, and looks for
   the definition by its name. It answers when it finds one definition and only one. It goes
   nowhere when the module has no source file (a compiled module, a stub only) or when the
   name is defined more than once: it never guesses. The search runs when the editor asks, not
   during the check.
3. The guard of 89.5 holds: both are measured first. If a check grows by more than 0.2 s on
   the largest project at hand, the design comes back to Bernard.
4. A built-in name of Bogolang still goes nowhere (89.8).

### 90.10 Part 7: what is left, and the pages (C3, C4)

1. The Linux test machine is given what the 26 skipped tests ask for, so that they run there.
   If they cannot run there, the reason is written and `docs/not-proven.md` keeps its line.
2. `bogo upgrade --yes` on Windows runs the installer with its progress shown and no
   question, since `--yes` already means that no question is wanted. Without `--yes` nothing
   changes.
3. `docs/reference.md` made again; the pages checked against the code, as in 85.

### 90.11 The parts, each shown to Bernard before the next

| Part | Holds | Days |
|---|---|---|
| 1 | Ctrl+C (90.4) | 1 |
| 2 | The record and the warnings of a change (90.5) | 2 |
| 3 | Strict host keys (90.6) | 1 |
| 4 | VRF (90.7) | 2 |
| 5 | The access-list test (90.8), in its four pieces | 4 |
| 6 | The language server (90.9) | 2 |
| 7 | What is left, and the pages (90.10) | 1 |

For each part: its contract, approved; the independent tests for what is risky; the code; the
pages; the test files around it and the type check, on Windows and on Linux; a report with
what is not proven and the decisions by number; then the commit, on his word.

### 90.12 The release order

As 89.16, with what the release of 0.2.0 taught:

1. The version in its three places and in the pages. The full suite on both systems and the
   type check. The scan for private words. The commit that freezes the tree.
2. The extension file, then both installers, each with its proof.
3. Each installer on a clean place: installed, tried, installed over itself, removed. The
   trial of 78.3.
4. **The proofs by a person, before the signature:** Ctrl+C at the keyboard in both windows of
   Windows, on a run and on a packed program. A fault found here costs a build, not a release.
5. The signatures and the sums, by Bernard at his keyboard.
6. `bogo upgrade` from the published 0.2.0 on both systems, against the signed files served
   from 127.0.0.1. It is the first upgrade in which the signature is verified for real.
7. The site and the publication, on his word. The record.

### 90.13 What is not in 0.3.0

- The access-list test on NX-OS lists. NETCONF. The listeners on IPv6, on TCP, version 3
  traps, sFlow (0.4.0).
- A smaller Linux installation.
- Rename, find references and the other features of 89.17.
- The Marketplace (1.0.0).
- A warning that stops a change by itself.
- A file of known host keys of Bogolang's own.

### 90.14 Risks, and what would show each early

| Risk | Shown early by |
|---|---|
| The access-list test answers where it should refuse, on a form of a real device nobody thought of | The real forms of 90.3 run through both evaluators before the piece is shown |
| Sending line by line is slower, or loses the device timer (`revert_after`) | A count of the time on the fakes; the lines of the timer trial of 0.1.1 compared; then one change on a lab device on his word |
| What counts as "a text a device answers" also catches plain echoes or prompts | The answers of 90.3, and the saved sessions the tests hold |
| No device with VRFs, or no ASA, can be named | Said on day 1 of the part; the part is then built from published syntax and marked not proven |
| The search of a definition in a package is slow on a large package | Measured in the first hour of part 6 |
| The record gains a column and a tool of a user reads it by position | Stated in the page and in the roadmap as a change of 0.3.0 |

### 90.15 Open points for Bernard

1. The content of 90.1 and the order of 90.11.
2. A warning is shown and recorded, and does not stop a change (90.5, point 5).
3. Strict host keys: the option `strict=True`, the keys of the user's OpenSSH file only, and
   the line of `bogo.toml` (90.6).
4. VRF: the new name `vrfs(d)`, and `snapshot(d, vrfs=[...])` with today's behaviour when no
   name is given (90.7).
5. The access-list test: the four pieces and their order; NX-OS left out (90.8).
6. Where a list is applied: `Acl.applied` and `Acl.other_uses` (90.8, point 4).
7. Go to the definition into a package leads to a source file only, never to a stub, and
   goes nowhere when it is not sure (90.9, point 2).
8. Every command of `bogo` ends a Ctrl+C with the one line and the code 130 (90.4, point 3).
9. `bogo upgrade --yes` on Windows runs the installer with no question (90.10, point 2).
10. The devices for 90.3, when each part comes.

### 90.16 Decided by Bernard on 2026-11-28 ("1-10 Yes")

The ten points of 90.15 are approved as written. The parts are built in the order of 90.11,
each with its contract shown to him first.

### 90.17 NX-OS lists are in 0.3.0 (Bernard, 2026-11-28)

Bernard, on point 5 of 90.15, after his "1-10 Yes": "NX-OS should be consider also". So the
access-list test of 0.3.0 reads NX-OS lists too. This replaces the line "NX-OS lists are not in
this version" of 90.8 and the first words of 90.13.

- **A fifth piece of part 5, after ASA and before "where a list is applied".** `acl` works on
  the platform `nxos`: `ip access-list NAME` and `ipv6 access-list NAME`, with their sequence
  numbers, an address written as a prefix, as an address with a wildcard, as `host` or as
  `any`, the groups of addresses and of ports that a line names (`addrgroup`, `portgroup`),
  and the port tests. A form the test does not know stops it when its line is reached, as
  everywhere.
- **Where a list is applied** covers NX-OS as the other platforms: an interface with its
  direction, a line of the device, and the other lines that name the list.
- **Saved answers (90.3).** The lists and the lines that apply them, from one NX-OS device he
  names. If none can be named, or if the one at hand holds no list, the piece is built from the
  maker's published syntax, and `docs/not-proven.md` says so. `docs/not-proven.md` already says
  that NX-OS was met on a Fibre Channel switch only.
- **Days.** Part 5 goes from 4 days to 5. The total of 90.11 goes from 13 to 14, inside the
  reserve.
