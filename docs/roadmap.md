# Roadmap

This page says what versions 0.1.1, 0.1.2, 0.2.0, 0.3.0 and 0.4.0 changed, and what is planned
after them, in which version. No date is given: a version is released when it has passed its
checks.

## What a version number means

| The number that changes | What it means |
|---|---|
| The third, as from 0.1.0 to 0.1.1 | The same language, made more exact: a limit lifted, a fault corrected, a clearer message. No new built-in command |
| The second, as from 0.1.2 to 0.2.0 | New things: commands, platforms, tools, systems |
| The first, 1.0.0 | Bogolang is declared proven on real equipment for its core, and edition 2027 is frozen |
| The edition, on the first line of a program | The only place where a meaning of the language may change. A program keeps the meaning of its own edition |

In every case a program that worked keeps working. So a new check that would refuse a
program that ran before comes first as a warning. It becomes an error only in a later
edition.

## The versions

| Version | Subject | Planned for |
|---|---|---|
| 0.1.1 | The parser | Released |
| 0.1.2 | The check made exact | Released |
| 0.2.0 | The editor and the release | Released |
| 0.3.0 | Devices, first part | Released |
| 0.4.0 | IPv4 and IPv6 on devices, the listeners, and NETCONF | Released |
| 0.5.0 | Safer changes, live proofs and smaller installs | After 0.4.0 |
| 1.0.0 | Proven on real equipment | After 0.5.0 |

## 0.1.1: the parser (released)

Up to 0.1.0 a `.bogo` file was turned into Python text line by line. Since 0.1.1 Bogolang
has its own parser: the file is read into Bogolang's own syntax tree, and the Python text is
written from that tree. Bogolang stays built on Python. Version 0.1.1 holds:

- A literal inside the `{}` of an f-string, such as `f"{192.0.2.1}"` (rule 2.3.1 of
  [the language reference](language-reference.md)).
- A statement word inside a text opens nothing, also in a text of three quotes. 0.1.0
  rewrote a `change` or `rule` header written in such a text (rule 2.3).
- A statement header written over several lines (rule 8.0.4). A bracket may follow the first
  word of a header, as in `retry (3) every 5s:` (rule 8.0.4).
- After `True`, `False` or `None`, a word such as `timeout` is the word of the header:
  `wait until False or True timeout 1s` was refused in 0.1.0 (rule 8.0.2).
- A minus that opens a line inside brackets, read by the sign rule. A minus that opens a part
  of a header, or the condition after `where`, is a sign: `wait until -70dBm < rx` (rule 4.2.4).
- `where` in a comprehension too, where it means `if` (rule 8.1.5). `parallel` there is an
  error with words of its own: `parallel cannot stand in a comprehension` (rule 8.1.6).
- A section header of a change, such as `apply:`, may carry a comment. A comment line between
  the sections is refused in Bogolang's words (rule 8.8.1).
- A variable read after a parallel loop that set it gets a warning from the check, before the
  program runs (rule 8.1.4). The next edition makes it an error.
- Every mistake that Bogolang finds shown at its exact line and column, with the marks under
  the right characters, also in a traceback.
- The syntax of Python 3.15 compared in full with what Bogolang accepts, with a test that
  keeps the comparison true ([The language](language.md)).
- An `else` after a parallel loop gets a warning from the check: that block is not run
  (rule 8.1.7).
- A text, a bracket or an indentation that stops the reading of a file is said in Bogolang's
  words at its place, such as `this ( is never closed` (rule 10.3).
- A text that only looks like an address or a MAC gets words of its own: `192.0.2.0/33`,
  `192.0.2.1000`, `00:1a:2b:3c:4d:5e:6f` (rule 4.1.3).
- A line that Python itself warns of, such as `x = 1if ok else 2`, gets the warning at its
  line from the check, not as a line of Python with no place (rule 10.7).
- A part of a statement of the wrong type, or a condition that is not true or false, names the
  statement and the part. A word of a header with no value after it says which value is
  missing (rule 8.0.3).
- Read as Python reads them, where they were refused before: `watch` as a name before `and`,
  `or`, `if`, `is`, `in` and `not in` (rule 8.0.1), and a format part with colons, such as
  `f"{a:1:2:3:4}"` (rule 2.3.2). A rollback on the last line of a file with no line end no
  longer counts as missing.
- The cache of the check of a program outside a project is bounded: one type-check cache for
  all such programs (about 8 MB when measured), and a check that makes a new folder there
  removes the folders not used for 30 days, or beyond the 200 used last. Several programs of one folder
  can run at once. A program changed within the same second as its last check no longer gets
  the answer of its older text ([Install](install.md)).
- `bogo run -- FILE` is refused with exit code 2. A packed program refuses a safety option such
  as `--replay` after its first word, as `bogo run` does, and its `--help-options` lists
  itself ([The tools](tools.md)).
- With no keyboard, `bogo uninstall` and `bogo upgrade` take the question as answered no.
  `bogo login` refuses an empty answer it needs, with or without a keyboard: it stores nothing
  and says what was missing, such as `Nothing stored: the password is needed.`, in place of an
  error of Python. An empty user name is refused before the password is asked
  ([The tools](tools.md)).
- `bogo shell` holds a class to the rule of the body of a class, as a file does (rule 5.2).
  The shell of 0.1.0 took a class that broke it ([The tools](tools.md)).
- The short form `bogo FILE.bogo` takes the extension in any letter case, such as
  `bogo REPORT.BOGO` ([The tools](tools.md)).
- `bogo pack` of a program outside a project packs that program and the `.bogo` files it
  imports, not the other programs of its folder ([The tools](tools.md)).
- `bogo doc CLASS` lists the plain fields of a class first, in the order the class gives them.
  0.1.0 left them out ([The tools](tools.md)).
- `bogo test` says `No test name holds "WORD"` when `-k` matches nothing, and that the errors
  are in other files of the project when one of those stops the tests
  ([The tools](tools.md)). `bogo check --json` gives `end_line` for each mistake
  ([VS Code](vscode.md)).
- The Windows installer removes the pages, the examples and the extension file of the older
  version it replaces. A project on another engine gets `dnspython`, `dpkt` and `rich`
  ([Install](install.md)).
- In VS Code a `.bogo` file shows the Bogolang icon, and `bogo vscode` takes the newest
  extension file by its version number ([VS Code](vscode.md)).
- A session on `nxos` or `netmiko:NAME` refuses a `>` outside double quotes, since it can
  write a file on the device ([Devices](devices.md)).
- `-X`, `X * number` and `X / anything` on a `Power` are refused when the line runs, with a
  `TypeError` in Bogolang's words ([Types and units](types-and-units.md)).
- `ping` says the system tool could not run here, where it said 100% loss. `tcping` refuses a
  timeout of zero or less ([Reach](reach.md)).
- `webhook` under `--replay` prints `REPLAY: webhook NAME. Nothing is sent.`, then the text, and
  writes no line in the run record. With `--dry` as well, the first line is
  `DRY RUN: webhook NAME would post this text. Nothing is sent.` `inventory_api` warns of a
  platform word it does not know
  ([APIs and platforms](apis-platforms.md)).
- `neighbors()` says when an answer of CDP or LLDP cannot be read, and `topology()` lists such
  a device in `.failed` ([Logs and topology](logs-topology.md)).
- `table` and `export` with rows of dicts keep every column of every row
  ([Output, reports and mail](output-reports-mail.md)).
- A change stopped from outside, by Ctrl+C or an error of the program inside the block, writes
  what became of its rollback. On Junos a session lost while the commit is sent says the
  device may have made the commit ([Changes](changes.md)).
- `bogo shell` drops a byte-order mark at the start of its input, such as the one a pipe of
  Windows PowerShell writes ([The tools](tools.md)). The starter refuses a
  machine that is not 64-bit x86 before any download ([Install](install.md)).
- Independent tests of `bogo pack` and of the code that keeps Bogolang on its own resources,
  written from the pages before the code was read.
- A trial of the 0.1.0 and the 0.1.1 installers on Rocky Linux 9.4, in a container: install,
  the thirteen examples, a project, `bogo pack`, removal, and `bogo upgrade` from 0.1.0 to
  0.1.1. Packages were added from files, with no network. A container has the kernel of its host, so the
  ping setting on a Red Hat kernel is not proven by it ([Not proven](not-proven.md)).
- A real use before the release, read-only on twenty-one devices of five families (IOS,
  IOS-XE, AireOS, ASA, NX-OS) and on two virtual Junos switches, and changes on IOS-XE (with
  the device timer), on Junos, on ASA and on NX-OS, each with a success, a false `verify` line and a line the device
  refuses. A session through a jump host. The faults it found were cured in 0.1.1: a refused
  read counted as a success, a port named `Port 1` written `Po1`, the error of a session that
  cannot open, the timer lines of a dry run, a read-only session on ASA that entered
  configuration mode, the empty lines of an AireOS backup, `.table()` on a Junos answer the
  template cannot read, the words `% Invalid command` of NX-OS not taken as a refusal, a CDP
  answer that names a neighbour and gives no row, a route that discards or rejects printed as
  having no next hop ([Planning, routes and access lists](planning-routes-acl.md)), and two
  programs of one folder run at once ([Not proven](not-proven.md) says what was tried).

## 0.1.2: the check made exact (released)

Version 0.1.2 makes the check more exact: more mistakes are found before the program runs,
and more messages are said in Bogolang's words. Version 0.1.2 holds:

- An `Untyped` object is also found by its type, such as an item of a list of them: a line
  that gives such a value to a name with no written type gets the warning `this result has no
  type yet` (rule 6.6.1, limit 13.6). The next edition makes it an error.
- `==`, `!=`, `in` and `not in` between two kinds of value that are never equal, such as a
  `Duration` and a `Rate`, a unit and a plain number, or an address and a text, give a warning
  before the run (rule 7.3.1). The program still runs, with the same result.
- The messages of the type check that a catalogue of wrong programs meets are said in
  Bogolang's words, and a test keeps them so. A message that no program of the catalogue
  meets opens with `the type check refuses this line:` (limit 13.5).
- Among those messages: a minus on a value that may be `None`, such as `-n` where `n` is
  `int | None`, and a `# type: ignore` that is not needed, said at its own line.
- Three shapes get words of their own in place of Python's: a unit after a space (`5 s`), a
  statement that shares its line, and an edition line that is not the first.
- The blocks of output that the pages show, and the messages they quote, are made again and
  compared by a test.
- Two points of the pages are corrected: every case where `bogo uninstall` prints the line that
  removes the ping setting ([Install](install.md)), and what the body of a class may hold in
  `bogo shell` ([The tools](tools.md)).
- The colours in VS Code: `where` inside a comprehension, a literal inside the `{}` of an
  f-string, and the later lines of a header written over several lines. Two limits are left,
  and [VS Code](vscode.md) says which.
- Where the system `ping` cannot run, a program run with `bogo run` that calls `ping`,
  `ping_all` or `scan` shows the line of the `.bogo` file and the message, with no lines of
  Python's files between them ([Reach](reach.md)).
- An error in `bogo shell` is shown as a run shows it: the lines typed in the shell and those
  of your own files, then the message, with no lines of Bogolang's or Python's inside
  ([The tools](tools.md)).

## 0.2.0: the editor and the release (released)

Version 0.2.0 brings a language server for the editors, a signed release, and `bogo pack`
proven on a project. Version 0.2.0 holds:

- A language server, `bogo lsp`, with three features: the type under the mouse, completion,
  and go to the definition. It gives the mistakes as you type too. The extension for VS Code
  uses it ([VS Code](vscode.md)).
- Other editors: any editor that speaks the Language Server Protocol can use the server.
  [Other editors](editors.md) gives the set-ups for Neovim and Emacs, both tried.
- A signed release: `bogo upgrade` checks the signature of an installer before it downloads
  it, and refuses one whose signature is wrong ([The tools](tools.md)). 0.1.2 checks the sum
  only.
- `bogo pack` proven on a project with added packages, one of them compiled, with a listener,
  a report and a chart, on Windows and on Linux ([The tools](tools.md)).
- The size of the Linux installation measured. It did not grow from 0.1.1 to 0.1.2: the larger
  figures counted three links twice. The files take about 362 MB, and the build and
  [Install](install.md) now give that one figure.
- A package with no types can be used through its name: `import yaml`, then
  `s: str = yaml.dump(...)`. The value gets its type on the line where it enters, as with
  `from yaml import dump` (rule 6.5.1 of [the language reference](language-reference.md)).
- A program stopped by Ctrl+C ends with one line, `bogo: stopped by Ctrl+C.`, and exit code
  130, with no traceback ([Watching and listening](watch-listen.md#stopped-by-ctrlc)). Ctrl+C
  pressed on Windows Terminal during a `watch` had shown two tracebacks.

The extension goes on the VS Code Marketplace with version 1.0.0. Until then `bogo vscode`
installs it from the file the installer carries.

## 0.3.0: devices, first part (released)

Version 0.3.0 reads devices more exactly and says more of what it does. A change goes one line
at a time and its result is a value; sessions can require known host keys; routes are read
inside a VRF, and whole or not at all; the access-list test reads many more lists, and where
each is applied. Version 0.3.0 holds:

- One press of Ctrl+C is one stop: a second signal within half a second is dropped, so a
  packed program on Linux keeps the summary of a `watch`. Every command of `bogo` ends a stop
  with the one line `bogo: stopped by Ctrl+C.` and the code 130, `bogo test` included. A stop
  leaves no half-made file from `bogo pack` or `bogo upgrade`
  ([The tools](tools.md)).
- The lines of a change go one at a time on IOS, IOS-XE, ASA and NX-OS. The run record has
  one line for each, with its own time: taken, refused, or not sent with the reason. A refused
  apply line is named in the `ChangeError`, with how many apply lines went in before it
  ([Changes](changes.md#what-the-device-answers)).
- Each answer of the device is a refusal, a warning or an information, by marks read in the
  makers' pages. A warning is printed and kept, and never stops a change; a log message of the
  device is set apart. The run record gains a last column `said`.
- On an ASA every read waits for the prompt that follows the echo of its command, then a quiet
  of 1 second. Before, a prompt left over from the opening of a session could end a read with
  no answer at all. Each read on an ASA now takes about 1 second longer
  ([Devices](devices.md#what-a-session-sends-by-itself)).
- `ChangeError`, `HostKeyError`, `VrfError` and `BogoError` can be copied and sent to another
  process (with `pickle`), with their words and fields. Before, Python code that ran Bogolang in a process pool got
  `BrokenProcessPool` when a worker raised one. A `ChangeError` that comes back from another
  process has no result: reading its `change` there is an error that says so.
- A refused `rollback` line does not always stop the rollback: Bogolang reads the indentation
  of the lines and the prompt after each one, goes on where it can tell where the device is, and
  stops where it cannot. On Junos the draft is emptied and nothing is committed
  ([Changes](changes.md#when-a-rollback-line-is-refused)).
- A backup read the device refuses stops the change before any line is sent. This differs
  from 0.2.0: before, the change went on with the device's refusal words saved as its backup
  file, so the program reported a backup that did not exist. A change with no backup is not a
  change that worked. The rule fires only when the first line of the answer to the backup read
  is a refusal mark, and nothing is sent, so the device is as before. It is an exception of
  rule 12.2 of the [language reference](language-reference.md), written for safety.
- The result of a change as a value: `change on DEVICE as NAME:` gives a `Change`, read in the
  `verify` lines, after the block, and in `except ChangeError as e:` as `e.change`. It says how the
  change ended, what the device's timer does now, and each line with its answer
  ([Changes](changes.md#the-result-of-a-change)).
- The access-list test reads ASA lists, NX-OS lists (IPv4 and IPv6 lists in block form, read from
  the maker's pages), IPv6 lists on IOS and IOS-XE, `family inet6` filters on Junos, and object
  groups. It still never guesses ([NX-OS lists](planning-routes-acl.md#nx-os-lists)).
- On `ios` and `iosxe`, an extended list line whose protocol is the number `0`, or a number
  written another way than plain digits from 1 to 255, stops the access-list test with
  `AclError` when its addresses match the question or cannot be read. Before, it was passed
  over for a `tcp`, `udp` or `icmp` question, and a deny line could be skipped. It is an
  exception of rule 12.2 of the [language reference](language-reference.md), written for safety.
- Where a list is applied: an `Acl` read by `acl` has `.applied`, a list of `AclUse` (place,
  name, direction and line), and `.other_uses`, the other lines that name the list, on `ios`,
  `iosxe`, `asa`, `nxos` and `junos`. `AclUse` is a new built-in name. A list built by hand
  raises `AclError` there ([Where a list is applied](planning-routes-acl.md#where-a-list-is-applied)).
  Python code that put its own attribute `applied` or `other_uses` on an `Acl` now gets an
  `AttributeError`; a checked `.bogo` program cannot have done it.
- On an ASA configuration, each `banner` line is one line, as the ASA writes it, and no longer
  hides the lines after it. This differs from 0.2.0: before, the lines after a banner line could
  be hidden from `find`, `has`, `section`, `interfaces`, `hostname` and the audit rules, so a rule
  that checks that a line is absent could pass on a configuration that holds that line. It is an
  exception of rule 12.2 of the [language reference](language-reference.md), written for safety.
- The configuration object reads a text indented to any depth, the same in every process.
  Before, a text indented about 1000 levels deep raised Python's `RecursionError`, and the
  depth that worked depended on the process.
- A routing table read by `routes(d)` or `snapshot(d)` is given whole or not at all. This differs
  from 0.2.0, where a line the known layout did not read was passed over in silence and the table
  lacked that route. Now, on IOS and IOS-XE, a line the layout cannot read, a route line read only
  in part, a network line with no route line after it, a via line under no network, a route with no
  mask and no `is subnetted` line above it, and an answer with no `Gateway of last resort` line (but
  the answer of a switch with no IP routing) are each a `ValueError` that names the line. An answer
  that is only the device's refusal of the command is a `ValueError` too (0.2.0 gave an empty table,
  with a warning). On every platform a route whose network is not a subnet is a `ValueError` (in
  `routes` it was left out; in `snapshot` it was kept), and so is a Junos route the answer does not
  give whole. On NX-OS and ASA the error of an unknown line now names the line. `snapshot(d)`
  raises that error and gives no snapshot when one of its tables is refused. A log message inside the answer is left out
  with a warning on all four platforms (on NX-OS and ASA it was an error). Saved answers under
  `--replay` are read the same way. A route shown with no mask, no `via` and no time, only an
  interface (`S  198.51.100.158 [0/0], TLS-VIF0`, under an `is subnetted` line), is now in the table
  of `routes(d)` and `snapshot(d)`; 0.2.0 left it out in silence. A project that runs a textfsm
  whose hooks changed gets a `RuntimeError`. `Output.table()`, `routes(s)`, `load_snapshot`,
  `compare` and `vrfs(d)` do not change. It is an exception of rule 12.2 of the [language
  reference](language-reference.md), written for safety ([Planning, routes and
  lists](planning-routes-acl.md#route-lookup)).
- `routes(d, vrf="NAME")` on IOS, IOS-XE and NX-OS gives a table only when the answer proves it
  is the table of that VRF (the line `Routing Table: NAME`, or `IP Route Table for VRF "NAME"`);
  else `VrfError`, a `ValueError`, never an empty table. A new built-in `vrfs(d)` lists the VRFs
  of a device that have an IPv4 table (from 0.4.0, an IPv4 or an IPv6 table) ([Planning, routes and
  lists](planning-routes-acl.md#route-lookup)).
- An unknown VRF on IOS and IOS-XE is now `VrfError`. This differs from 0.2.0: before, it gave
  an empty table, which reads as "this network is not routed", a false fact on a live network.
  A saved answer of 0.2.0 for a VRF with no `Routing Table:` line now fails in the same way. On
  NX-OS it was already an error; now it is a `VrfError` with a clearer sentence. A program that
  took an empty table for a missing VRF now catches `VrfError`, or checks `name in vrfs(d)`
  first. A saved answer of 0.2.0 that now fails is saved again with `--save-replay`. It is an
  exception of rule 12.2 of the [language reference](language-reference.md), written for safety.
- `routes(d, vrf="all")` on NX-OS is refused with `VrfError` before anything is sent. This differs
  from 0.2.0: before, it gave one table that mixed the routes of every VRF, and a route does not
  say its VRF, so a lookup could answer with a route of another VRF in silence. A program that used
  it now reads one VRF at a time, `for name in vrfs(d): t = routes(d, vrf=name)`, and the global
  table with `routes(d)`. Under `--replay`, a saved answer for `all` is no longer read. It is an
  exception of rule 12.2 of the [language reference](language-reference.md), written for safety.
- `snapshot(d, vrfs=[...])` keeps the table of each VRF named, on IOS, IOS-XE, NX-OS and Junos
  (`vrfs=vrfs(d)` reads them all); `routes(s, vrf="NAME")` and `compare` use those tables, and
  `compare` says which VRFs were read by one snapshot only ([Devices](devices.md#snapshot-and-compare)).
  A snapshot that read a VRF is saved as a file of version 2, which 0.2.0 refuses with a clear
  sentence; a snapshot with no VRF is saved as version 1, as before, and older files still load.
  On a snapshot, a VRF it did not read is now a `VrfError` (a `ValueError`, as before) with a
  sentence that says how to read it.
- On Junos, `routes(d, vrf="NAME")` gives a table only when the answer holds the table
  `NAME.inet.0`, letters in their case; else `VrfError`, never an empty table. `vrfs(d)` lists
  the routing instances that have such a table, and `snapshot(d, vrfs=[...])` keeps them. This
  differs from 0.2.0: Junos matches a table name in any letter case, so a name typed in other
  letters gave an empty table, which reads as "no route" on a live network; an instance with
  no IPv4 table gave an empty table too. A name that does not exist gave a `RuntimeError`; it
  is now a `VrfError`, which is still a `RuntimeError`. It is part of the same exception of rule
  12.2 of the [language reference](language-reference.md) as the bullet on IOS and IOS-XE above:
  on every platform, a VRF table the device does not prove is an error.
- Strict host keys as an option of a session, and as a rule of a project,
  `strict_host_keys = true` in `bogo.toml` ([Devices](devices.md#host-keys)).
- `bogo check --json` writes an error of `bogo.toml` as a line of JSON that names `bogo.toml`,
  with the code 1. Before, it wrote nothing on the output, and the VS Code extension, when it
  checks without the language server, showed no mistake ([VS Code](vscode.md)).
- An environment whose install failed or was stopped is made again at the next command, which
  shows the error again. Before, the next command took the half-made environment and said
  nothing of the failed install ([The tools](tools.md#projects-and-packages)).
- In the language server: the mouse on any class written after a colon, such as the `Link` of
  `link: Link`, shows `class Link`, and go to the definition leads to a class of a `.bogo`
  file, also when it is named through an alias, such as `H` after `from hops import Hop as H`
  ([Editors](editors.md#what-works-and-what-does-not)). Go to the definition on a name of a
  Python package, of Python itself or of a `.py` file of your folder opens its source file, when
  the server finds one and only one definition of it; it goes nowhere when it is not sure
  ([Editors](editors.md#into-a-python-package)).
- `bogo upgrade --yes` on Windows runs the installer with no question: it shows only its
  progress, and it closes the programs that hold its files (in the trials, a program with a
  console was stopped as by Ctrl+C). The last line of the output was
  `The installer has started. Follow its pages.`; it is now three lines:
  `The installer has started. It shows its progress and asks nothing. Wait until it ends before you use bogo again.`,
  `Installer process: PID` and `Its log: LOGPATH`. A start that fails now gives, with or without
  `--yes`, the sentence `The installer could not be started: REASON. Nothing was installed. The file stays at PATH: run it by hand.`
  in place of the system's error text. The help of `--yes` changed. No exit code moves. The
  first upgrade with no question is the one from 0.3.0 ([The tools](tools.md#bogo-upgrade)).

## 0.4.0: IPv4 and IPv6 on devices, the listeners, and NETCONF (released)

Version 0.4.0 reads devices on both families, IPv4 and IPv6. The listeners hear IPv6 and more
kinds of messages. Junos and IOS-XE can be read over NETCONF, and Junos changed over it. A
topology can be drawn, written as a text and compared, and a mail can be left as a draft.
Version 0.4.0 holds:

- Routes, interfaces, neighbours, VRFs, a snapshot and `compare` read on both families, IPv4 and
  IPv6, on IOS, IOS-XE and Junos. Each table is read whole or not at all. An IPv6 part that
  cannot be read whole is left out, and the table says so.
- On NX-OS and ASA an IPv6 question gets a clear refusal, never a silent empty answer.
- The small IPv6 corrections: SNMP to an IPv6 agent, a host name with addresses of both
  families, the check of a listener's `from` list, and clearer messages.
- The listeners take IPv6, syslog over TCP, version 3 traps and sFlow.
- NETCONF: read-only on Junos and IOS-XE, and in the `change` block on Junos.
- A finished drawing of the topology.
- A topology written as a text tree, read back, and compared with the live network.
- A mail left as a draft for the engineer to read and send.
- Two devices are no longer taken for one because their names are equal up to the first dot.
- After a Ctrl+C at the end of a `change` block, the result and one sentence say what the device
  may hold.

What changes for a program written for 0.3.0. Rule 12.2 of the
[language reference](language-reference.md) holds the main points; the others are told here only.

Routes:

- `routes(d)` and `routes(d, vrf=...)` on IOS and IOS-XE give one table of both families, the
  IPv6 routes after the IPv4 ones. The call sends one command more, `show ipv6 route` (or
  `show ipv6 route vrf NAME`). Every IOS-XE device, even one with no IPv6 configured, has at
  least one IPv6 route, `L ff00::/8 receives the traffic itself, Null0`: `len()` is one more and a
  loop prints one more line. A route whose via line says `receive` prints
  `receives the traffic itself`; its interface stays `Null0` where the device says so.
- A program that gives all the route subnets of `routes(d)` to `summarize`, `next_free` or
  `free_nets` gets a `ValueError` (two families), and one that sorts the next hops gets a
  `TypeError`, on every IOS-XE device. Write `routes(d).ipv4`: it gives the rows of 0.3.0.
- An IPv6 `lookup` or `lookup_all` on a table not read for IPv6 is now a `ValueError`; it answered
  `None` and `[]` in 0.3.0. That is so for the table of an NX-OS or ASA device, which still holds
  the IPv4 routes only, and for the table of a snapshot that did not read IPv6. A program that asks
  such a table about IPv6 addresses uses `t.families` first. A table built by hand, and one saved
  with `pickle` before, answer as before.
- When the IPv6 answer of an IOS or IOS-XE device cannot be read whole, the IPv4 table is given as
  before, with one warning line, and a refusal by the device makes the run-record row of that
  command `ok` false.
- A `--replay` folder saved by 0.3.0 for an IOS or IOS-XE device holds no answer to
  `show ipv6 route`. It gives the same IPv4 table, with one warning line, and an IPv6 lookup on it
  is an error. `bogo test` then passes where a live run on 0.4.0 can meet the IPv6 rows and the
  mixed families: save the answers again with `--save-replay` ([Route lookup](planning-routes-acl.md#route-lookup)).
- `routes(d)` of a Junos device holds the routes of `inet6.0` after the IPv4 ones, from the same
  answer: at least two more rows, even with no IPv6 configured, with the cost of mixed families
  above. `routes(d).ipv4` gives the rows of 0.3.0. An IPv6 lookup that was an error now answers,
  and a `--replay` folder saved by 0.3.0 gives the IPv6 rows too. `routes(d, vrf=...)` sends one
  more command, `show route active-path table NAME.inet6.0 | display xml`; a `--replay` folder
  saved by 0.3.0 has no answer for it and gives the IPv4 table with one warning line. A routing
  instance with no IPv6 table gives its IPv4 rows and no warning. Under `--save-replay`, two
  instance names that share their saved files give two warning lines where 0.3.0 gave one.
- On Junos too, when the IPv6 part of `routes(d)` or `routes(d, vrf=...)` cannot be read, the IPv4
  table is given as before, with one warning line.
- On NX-OS and ASA, a routing table with a network line that no via line follows is an error that
  names the line; 0.3.0 lost that route in silence, so a table that 0.3.0 gave with a route missing
  is now refused.

VRFs:

- A VRF with IPv6 only (IOS, IOS-XE) or a routing instance with IPv6 only (Junos) is now read: its
  table holds IPv6 rows only, where 0.3.0 raised `VrfError`, and `vrfs(d)` lists it, so the list
  can be longer. When its IPv6 table cannot be read whole, `routes(d, vrf=X)` gives an empty table,
  with `families` `(4,)` and one warning line. The `VrfError` of a VRF that is not there has new words: its hint says `vrfs(d)`
  lists the VRFs (or routing instances) "that have an IPv4 or an IPv6 table", and a last sentence
  says what the IPv6 answer was. NX-OS keeps its words.
- On IOS and IOS-XE, when the device answers `% IP routing table vrf NAME does not exist`, a VRF
  that does not exist, has no address family, or is written in other letters now costs a second
  command, `show ipv6 route vrf NAME`, and a second run-record row before the `VrfError`, and one
  more saved file under `--save-replay`, where the warning on shared saved files can now be printed
  for that file too. The names `default`, `global` and `all` do not. On Junos
  the same holds after the answer with no table and no error (never for `master`, `default` or
  `global`); a missing instance, which answers with an error, costs nothing more.
- A `--replay` folder saved by 0.3.0 of a device that holds a VRF
  with IPv6 only can now fail: `snapshot(d, vrfs=vrfs(d))`, and a loop of `routes(d, vrf=name)`
  over `vrfs(d)`, now meet that VRF, which 0.3.0 did not list. In the usual such folder there is
  no answer for it, and the run stops with `Replay mode has no saved output for '...'. The file
  needed is ...` (a `RuntimeError`, not a `VrfError`); when its IPv4 answer was saved, it is a
  `VrfError` that names the missing IPv6 file. Save the answers of that device again with
  `--save-replay`, or name the VRFs to read in `snapshot(d, vrfs=[...])` or in the loop instead of
  `vrfs(d)`.
- Under `--save-replay`, a snapshot on IOS or IOS-XE of two VRF names that share their saved files
  (names that differ only by case or by signs) gives two warning lines where 0.3.0 gave one: one for
  the file of the IPv4 table and one for the file of the IPv6 table.

Interfaces and neighbours:

- The list of interfaces and the list of neighbours of a snapshot are read whole or not at all: a
  line Bogolang cannot read is a `ValueError` that names it, not a snapshot that lacks an
  interface or a neighbour. On NX-OS, ASA and AireOS an empty interface answer is an error (it was
  an empty list), and a log message inside the answer is taken out with a warning (it was an
  error). On AireOS an answer whose own count (`Number of Interfaces`) differs from the rows read is
  an error.
- On NX-OS an unnumbered interface, printed on two lines with its lender in brackets under it, is
  now a row with an empty address and the lender in a new column `unnumbered`, so a snapshot of
  such a switch no longer leaves it out; an `unnumbered` line in any other form fails the snapshot.
  The column is only in a list that holds such a row.
- The interface rows of a snapshot keep the columns of 0.3.0, in their order. A new column comes
  after them: `unnumbered` above, and `ipv6_address` (below).
- `neighbors(d)` gives no neighbour from an answer it reads only in part, with one line on
  standard error. A CDP neighbour that lists an IPv6 address before its IPv4 one now has its IPv4
  address; on NX-OS the address of a CDP neighbour is the first IPv4 address of
  `Mgmt address(es)`. On Junos an LLDP entry that names neither a system name nor a chassis id is
  an error, where it gave no neighbour in silence; `topology` puts the device in `.failed`.
- `Neighbor` has one more field, `addresses`, the last one: `==`, `dataclasses.fields`, `astuple`
  and `asdict` see eight fields, not seven. A `Neighbor` built with seven arguments, or saved with
  `pickle` before, has `addresses` `()`. No `Neighbor.ip` that was an IPv4 address changes; one that
  was `None` can now be a global IPv6 address, when the neighbour announces no IPv4 address at
  all. On Junos an entry that gives an IPv6 management address first now has its IPv4 one as
  `ip`, and one with link-local addresses only has `None`.
- On IOS and IOS-XE an LLDP answer with a line `Age: N seconds` (seen on IOS-XE 26.02.1) is now
  read: the line is passed over and the answer gives its neighbours. 0.3.0 could not read that
  answer: it printed one line on standard error and gave the CDP neighbours only.
- A `--replay` file that holds `\r\r\n` or `\n\r` is read with the line ends a live session gives,
  so the blank lines those made are gone, and a line number in a message can move.
- `InterfaceConfig` has three more fields, `ipv6_addresses`, `ipv6_link_local` and `ipv6_other`,
  and its `mode` is `routed` for an interface whose only address lines are IPv6 ones, where it was
  empty: `ipv6 enable`, or an `ipv6 address` line with a value that is not an IPv4 address (also a
  Junos unit whose `family inet6 address` holds an IPv6 address). A table of them has one more
  column, `ipv6_link_local`, after the columns of 0.3.0, which keep their order. An
  `InterfaceConfig` saved with `pickle` before 0.4.0 has `[]`, `None` and `[]` in the three new fields.

Snapshots and compare:

- `snapshot(d)` on IOS, IOS-XE and Junos holds both families: the IPv6 routes after the IPv4 ones,
  a last column `ipv6_address` on the interface rows and `mgmt_addresses` on the neighbour rows.
  On IOS and IOS-XE it sends two commands more, and one more per VRF (on Junos, one more per VRF
  only). NX-OS, ASA and AireOS snapshots are as in 0.3.0.
- A snapshot from a `--replay` folder saved by 0.3.0 for IOS or IOS-XE has no IPv6 answer: it holds
  the IPv4 routes and interfaces of 0.3.0, with one warning line, `families` `(4,)` and the reason
  in `ipv6_unread`; its neighbour rows still get `mgmt_addresses`, with IPv4 addresses only. A
  Junos snapshot with no VRF reads IPv6 from the answers it already read, also from a folder saved
  by 0.3.0; one with VRFs gives the warning line.
- A device with an interface in a state not yet seen in `show ipv6 interface brief` keeps no IPv6
  side in its snapshot, with the warning line. Bogolang reads `[up/up]`, `[up/down]`,
  `[down/down]` and `[administratively down/down]`.
- Every snapshot with `families` set is saved as a file of version 3. Bogolang 0.3.0 cannot load
  it: it stops with `PATH is a snapshot of version 3; this Bogolang reads versions 1 and 2.` (a
  `ValueError`). Keep 0.3.0 and 0.4.0 apart for the same files. Files of 0.3.0 still load, with
  `families` `None`, and saved again give the same bytes.
- `Snapshot` has two more attributes, `families` and `ipv6_unread`. A program that builds a
  `Snapshot` itself may give them by keyword; a wrong value is a `ValueError` that says what is
  wrong: `families` other than `None`, `(4,)` or `(4, 6)`; an `ipv6_unread` that is not a text
  (`Snapshot: ipv6_unread is a text, the reason the IPv6 part is not there, not int.`);
  `families=(4,)` with no reason; a reason with other `families`. A `Snapshot` built with the
  arguments of 0.3.0, or saved with `pickle` before, has `families` `None` and `ipv6_unread` `""`.
- When the IPv6 side of `snapshot(d)` or `routes(d)` was not read and closing the session then fails,
  that error is added to the reason and is not raised, where 0.3.0 raised it. After a good read, an
  error when closing the session is raised as before.
- `routes(s)` gives the families of the snapshot: an IPv6 lookup answers when it read IPv6; else
  the error gives `s.ipv6_unread`, or, for a 0.3.0 file, says the snapshot holds no IPv6 part.
- `compare` of a 0.3.0 file with a 0.4.0 snapshot that read IPv6 is true, with a section `IPv6`
  that says the IPv6 side was not read before. When both read IPv6, the IPv6 routes are compared,
  and a new form of the `~` line names the IPv6 addresses after each state
  (`~ Gi1: 192.0.2.1 up/up ipv6 FE80::1, now 192.0.2.1 up/up ipv6 none`); the `+` and `-` lines do
  not change. `SnapshotDiff` has two more attributes, `ipv6_not_read_before` and
  `ipv6_not_read_after`. Two files of 0.3.0 compare as before.

Reach, SNMP, the check:

- `tcping` of a host name tries each of its addresses in turn: more lines in the run record, and
  one timeout per address when the host is down. `trace` is still a `list[Hop]` for the check, so
  every program passes as before; when it runs, the list is a `Trace`, whose address is read with
  `Trace.of(t).host`. `Trace` is a new built-in name; a name of your own wins (rule 9.2).
- `ping` and `ping_all` with a `source` of the other family than a host are refused. SNMP works
  to an IPv6 agent; an address with a zone is refused.
- `ping(name, source=...)` pings the first address of the name of the source's family. A
  `--replay` folder saved by 0.3.0 holds the answer of the first address of the name only; when that
  address is of the other family, the run finds no saved answer. Save the answers again with
  `--save-replay`.
- A bare IPv6 address in a program, as `x = 2001:db8::1`, gets a message that says to write it as
  `ip"..."`, also where the check said before that a letter is not a known unit
  (`x = 2001:db8:1a::1`).

Access lists:

- On Junos, a term of a `family inet` filter with `protocol 0`, or `protocol hop-by-hop` (the name
  of number 0), stops the access-list test with `AclError` when its addresses match the question.
  0.3.0 read it as another protocol and passed it over for a `tcp`, `udp` or `icmp` question, so a
  term that discards could be skipped.

Changes:

- On Junos, when a `verify` line fails and less than 30 seconds of the device's own timer are
  left, or none, the `rollback` lines are no longer committed. The device takes the change back by
  itself, and the `ChangeError` says so, with `rolled_back` false. In 0.3.0 they were sent.
  `rollback 1` could then load the change again and keep it, while the error said that the
  rollback lines were sent.
- The price: the time counts from the sending of `commit confirmed`. So in the last 30 seconds of
  the timer, and for as long before them as the commit took, a rollback that would have worked is
  not sent. The change then stays active until the timer ends. Commit nothing on the device before
  that.
- On Junos, a change whose commit is slow and whose `revert_after` is short was confirmed in 0.3.0
  and is now not confirmed: with `revert_after 1min`, the commit and the `verify` lines have 30
  seconds together. Give a longer time. The error no longer says "the verify lines took too long":
  it names the timer.
- On Junos, a sleep of the computer counts: a change is no longer confirmed after the device has
  gone back. When the confirming commit is answered after the timer's time, the program gets a
  `ChangeError` that says the change may be confirmed, where 0.3.0 said nothing.
- On Junos, the line `rollback 0` under `rollback` is refused before anything is sent, also under
  `--dry` and `--replay`, and also when other lines follow it. After the commit it is the
  configuration with the change in it. Write `rollback 1`. A number is written with the digits 0
  to 9 only.
- On Junos, a rollback that changes nothing is an error, and is not committed. Each rollback sends
  `show | compare` before its `commit`, and the run record has one line more, `[compare]`.
- On Junos, after a read in `verify` that got no answer, or was cut by Ctrl+C, Bogolang first
  reads that answer, for up to 30 seconds. When it does not come, nothing more is committed and
  the device's timer takes the change back. In 0.3.0 the next lines were sent at once, and what
  the error said of the rollback could be wrong.
- On Junos, after a change that failed and that waits on the device's own timer, the next change
  of the same program on the same device is a `ChangeError` until the timer and two minutes more
  have passed, counted from the moment the failed change left the device. No `apply` line is sent.
  In 0.3.0 it went in, and its commit could keep the change that had failed. A script that tries
  again at once must wait: the error says how long.
- On Junos, the errors no longer say that the device goes back "within N minute(s)". They say that
  its own timer takes the change back, and until what time to commit nothing on the device. A
  script that compares the text of these errors must be changed. `state`, `timer` and
  `rolled_back` are the same.
- On Junos, when an answer is lost, or the program is stopped, before the first `apply` line,
  Bogolang leaves configuration mode and no longer sends `rollback 0`: the draft may be
  somebody else's. In 0.3.0 it could empty that draft. The error says that the draft was
  emptied only when the device took `rollback 0`.
- On Junos, when a change was not made and `rollback 0` was stopped, was refused or got no answer,
  the error no longer ends with "Nothing was applied: the draft was emptied." It ends with
  "Nothing was applied. If the device still holds the draft and the lock, it frees them when it
  ends the session." After a Ctrl+C the sentence of the stop follows it, as before. `state`,
  `timer` and `rolled_back` are the same.
- On Junos, when the confirming `commit` gets an answer that is empty or not known, the error
  says "The change on NAME may be confirmed", `state` is `in doubt` and `timer` is `unsure`.
  In 0.3.0 the error said that the device takes the change back. That was not known: the
  device may have made the commit. An answer that holds a refusal gives the same error as
  before.
- On Junos, when the answer to `commit confirmed` holds neither `commit complete` nor a clear refusal,
  the error says "The change on NAME is not confirmed", `state` is `in doubt` and `timer` is `unsure`,
  and the time to wait above holds. In 0.3.0 the error said that nothing was applied. That was not
  known.
- On Junos, after a Ctrl+C that comes while a `change` block ends, one sentence on the error
  output says what the device may hold. A stop in a few instructions of the program can still
  miss it. In 0.3.0 the result could say `not made` or `applied` while the device's timer ran.
  It now says `in doubt`, with `timer` `unsure`.
- On `ios`, `iosxe`, `nxos` and `asa`, a Ctrl+C that comes while a `change` block ends leaves a
  result that says how it ended. When the change was not made whole, one sentence on the error
  output says what the device may hold. In 0.3.0 the result could stay `applied` or `new`, with no
  sentence. A program that reads `state` after a stop can now see `not made`, `done`, `not
  confirmed`, `in doubt`, `rolled back` or `not rolled back` there. After `done`, `stopped` and
  `why` are no longer empty when a stop came: test `state` or `done`, not `why`. A stop in a few
  instructions can still miss the sentence. After a stop before the first `apply` line, a timer
  that was set runs on: change nothing on the device until the time in the sentence. A program that
  reads the CSV file of `--record-file` no longer finds the same line twice after such a Ctrl+C.
- On the same four platforms, a Ctrl+C before the first `apply` line was sent sends no `rollback`
  line. In 0.3.0 it could send them. A block with no `verify` section that is stopped once an
  `apply` line was sent sends its `rollback` lines, as a block with one does. In 0.3.0 the change
  could stay on the device with no word. A Ctrl+C after the last line was checked, with no
  `revert_after`, leaves the change made, and `state` is `done`. In 0.3.0 the `rollback` lines
  could be sent.
- On the same four platforms, the rollback after a Ctrl+C sends `end` first when the device is still
  in configuration mode, then opens it again. After a Ctrl+C the close of the session writes
  nothing, no `end` and no `exit`. A session that your program opened itself stays open, and can be
  left in configuration mode: the sentence says so. Close it.
- On Junos over SSH, a Ctrl+C just after the session was opened now closes it. A Ctrl+C at the
  instant when the row of a line is made can lose that row in the run record. In 0.3.0 the row could
  stand there twice.

Listeners:

- A listener with no `address` hears IPv4 and IPv6 on one socket. An IPv4 sender is seen as in
  0.3.0: the same `.source`, the same match with `from`, the same saved files. A device that sends
  over IPv6 is now heard, where nothing from it arrived before, so the counts can change. An IPv6
  `address` is now taken (it was refused); `address 0.0.0.0` keeps a listener on IPv4 alone. The
  line said when a listener opens names the families (`IPv4 and IPv6`).
- A `from` entry, a device address or an `address` with a zone (`fe80::1%eth0`), and a link-local
  `address`, now stop the program before `main` with a `ValueError`. Write the address with no zone. The zone
  of a link-local sender is dropped.
- `from 0.0.0.0/0` is still every IPv4 sender only. For every sender of both families write
  `from [0.0.0.0/0, ip"::/0"]`.
- On a computer where IPv6 is switched off, a listener with no `address` hears IPv4 as in 0.3.0,
  and says so in one line when its `from` names an IPv6 entry.
- A listener with no `address` no longer shares its port with a program that holds it on one
  address only (`127.0.0.1`, `::1` or `::`): it stops with "another program already holds it". On
  Windows, a program that opens the port after a Bogolang listener is refused.
- Syslog over TCP is new: `on syslog tcp port N ...`, with its own saved file `listen/syslog-tcp.txt`.
  A program written before does not change. The word `tcp` is special only right after `syslog`.
- A syslog message of the RFC 5424 form with no Cisco code now has its message id (such as
  `UI_COMMIT`) in `.code` and `.mnemonic`, over UDP and TCP, and in a replay of a file saved before.
  Both were empty. A program that tested `e.code == ""` to find such messages, or that counts events
  by `.code`, sees new values. A message id of `-`, or one with a character that is not printable
  ASCII, still leaves them empty.
- A fault of the released versions is fixed: an `on` block could run before its class was made, under
  `--replay` or when a packet came very early, so a block that read a field of its class failed with
  `NameError` and its event was lost. A block now waits until the class body has ended. Lines a block
  prints may come later than before, after what the class body prints below the `on` line.
- Version 3 traps are now read. The version 3 traps of a device of `from` with a stored version 3
  login (SHA-1, with AES-128 or no privacy) now reach the block once they verify, where they were
  counted in `.unreadable`, so `.handled` and the block's output can grow. The other version 3 traps were
  counted in `.unreadable` and now count in `.not_from`: those of an `IP` or `Net` entry, of a device
  with no version 3 login or a login of another kind, and, from a device with a stored version 3
  login, those that do not verify. From such a device, a version 3 inform, a damaged packet and one
  that verifies but does not decrypt still count in `.unreadable`.
  Nothing changes for version 1 and version 2c traps.
- `on netflow` now reads sFlow version 5 on the same port: each flow sample of an IPv4 or IPv6 frame is
  a `Flow`. Such datagrams counted as unreadable before; now their samples reach the block, so the
  counts and the events change for a listener that receives sFlow. Counter samples are skipped. A
  `Flow` from sFlow is one sampled packet: to estimate the traffic, multiply `.bytes` and `.packets`
  by `.sampling_rate`. Bogolang does not.
- A `Flow` has one more field, `.sampling_rate`, the last one: N for one packet in N, 0 when not said.
  It is filled by sFlow and by the header of NetFlow version 5. A table of flows (`table()`,
  `export()`, a report) shows one more column, at the end. A `Flow` built with the arguments of 0.3.0
  has 0. A saved replay file gets the key only for a flow that has a rate, so a file saved by 0.3.0 is
  read as before, with 0.

NETCONF:

- Three names are new in every program: `netconf`, `NetconfSession` and `XmlReply`. A file that
  gives one of them a meaning of its own keeps it (rule 9.2).
- In a project with `strict_host_keys = true`, `netconf` looks for the key of the device under
  `[ADDRESS]:830` in `known_hosts`. The line made by `ssh` on port 22 counts only for
  `netconf(..., port=22)`.
- On Junos a `change` block also takes an open session of `netconf`. A change on a `Device` or on a
  session of `ssh` goes over SSH as before. The time to wait after a failed change on Junos (above) is
  one for both ways: a change over SSH is also refused while one that failed over NETCONF may wait.

Mail:

- One name is new in every program: `mail_draft`. A file that gives it a meaning of its own keeps
  it (rule 9.2).
- `mail` now attaches a file whose type starts with `message/` or `multipart/`, such as a `.eml`, a
  `.mht` or a `.nws`, as a plain file, `application/octet-stream`. Before, it was written in a form
  that the mail standard does not allow, and a reader could lose its content. A file whose type on
  the computer is not a valid one, that is two plain words with one `/`, is attached the same way;
  `mail` could stop on it. The type of a file whose type is long, such as a `.docx`, a `.xlsx` or a
  `.pptx`, is now written whole on one line. Before, a part of it was written in an encoded form that
  the mail standard does not allow there. A type longer than 984 characters becomes
  `application/octet-stream`. Nothing else in the mail changes.

Topology:

- `topology` and `neighbors` no longer take two devices for one because their names are equal up to the
  first dot. Neighbours named `192.0.2.5` and `192.0.2.6`, `sw1.site-a.example.com` and
  `sw1.site-b.example.com`, or `AP001a.2b3c.4d5e` and `AP001a.2b99.0001` were one device; they are two
  now. So a topology can hold more devices, `neighbors` can give two entries on one port, and `path` can
  give `[]` where it gave a way that does not exist. `sw1` and `SW1.example.net` are one device as before.
- A device can now stand twice where it stood once. A device that your list names with another domain
  than its neighbours do, such as `sw1.mgmt.example.net` and `sw1.example.net`, is found by its address;
  when no neighbour announces that address, it is two devices, and a line on the error output says that
  they may be one. There is no line when your list and your neighbours use both domains.
- The same, with no line: a device that gives one domain by CDP and another by LLDP; a name that a
  device cuts short; a short name outside your list that fits two full names; and a device that hears
  itself, unless it sees the loop cable from both ports. When such a name announces the address of your
  list, the line comes.
- Two entries of your list with a short and a full name, such as `sw1` and `sw1.example.net`, and two
  different addresses are two devices now, unless a neighbour announces for one of them the address of
  the other. The same when both have an address that says nothing, such as `0.0.0.0`. If they are one,
  keep one of them in the list.
- A short name of your list that fits two full names, such as `sw1` when `sw1.site-a.example.com` and
  `sw1.site-b.example.com` are announced, was one device with the cables of all. Now it stands beside
  them, unless one of them announces its address. Its cable can stand twice, and the line comes.
- A device and a longer name that it hears itself, such as `core` and `core.site-b.example.com`, are
  two devices now, but for a loop cable seen from both ports.
- The line starts with `topology():`. It is no error, and a right topology can get it.

Drawing:

- `Topology` has one more field, `addresses`, the last one: for each device, the addresses that are
  known, IPv4 and IPv6. A `Topology` built with three arguments, or saved with `pickle` before, has
  `{}`. A class of your own made from `Topology` with a method, a value or a property `addresses` should
  give it another name: the field can take its place, or the object cannot be made. A value that your
  class sets after the constructor of `Topology` stays. An object of a class of your own that never calls
  the constructor of `Topology` gets `addresses` `{}` when it is copied or loaded from a pickle, unless
  its class has a member of that name.
- `Topology` has a new method, `draw`. A class of your own made from `Topology` that has a `draw` keeps
  it when it takes and gives the same types. A `draw` of another form is refused by `bogo check`: give it
  another name.
- `Topology` has two new methods, `tree` and `read`. A class of your own made from `Topology` that has a
  `tree` or a `read` of another form is refused by `bogo check`: give it another name.
- `compare` takes two topologies too, and gives a `TopologyDiff`, a new built-in name. A name of your own
  wins. For a wrong argument of `compare`, `bogo check` says `compare() cannot take ...` where it said
  `compare() wants a Snapshot ...`.
- An `.svg` picture in a Word or PDF report was an error of python-docx, `UnrecognizedImageError`. It
  is now a `ValueError` that says what to do. The ending of the name decides: a PNG file wrongly named
  `.svg`, which worked in a Word report, gives this error too. Name it `.png`.

## 0.5.0: safer changes, live proofs and smaller installs

Version 0.5.0 closes what 0.4.0 left open: faults that are known, and listeners that no real device
had sent to yet. It is planned to hold:

- **A failed change that may still wait, on `ios` and `iosxe`.** When a change with `revert_after`
  fails and the device's own timer may still run, a new change of the same program on that device is
  refused until the timer has ended. Without this, the device could take the new change back. Junos
  has this since 0.4.0.
- **Ctrl+C says what happened.** A command that was stopped is no longer marked `ok` in the run
  record. A `for ... parallel` that is stopped begins no new turn; the turns under way end, so that no
  change is cut half way.
- **`mail` refuses an address or a subject that holds `=?`**, a form that can show or reach another
  address than the one written in the program. It takes an IPv6 address in the standard form,
  `name@[IPv6:2001:db8::1]`.
- **The counter samples of sFlow** (the interface counters a switch sends), skipped by the listener of
  0.4.0. They come in a block of their own; a program with `on netflow` sees no change.
- **The listeners of 0.4.0 tried with a real sender**: syslog over TCP and version 3 traps over IPv4
  and IPv6, syslog over UDP and version 2c traps over IPv6, and sFlow over IPv4, from one virtual
  Junos switch.
- **A smaller Linux installation**, with the debugging data removed from its compiled files. As
  measured in November 2026, about 23 to 44 MB less on the disk (the larger figure is an estimate)
  and about 3 to 8 MB less in the download.
- **Linux systems not built on the GNU C library, such as Alpine**, with an installer of their own. It
  depends on trials that are not made yet.
- **Smaller corrections**: `bogo vscode` says when VS Code kept another version; a Windows program
  packed inside a project is about 6.5 MB smaller; the drawing and the comparison of a large network
  with many similar names are faster.

What will change for a program written for 0.4.0:

- A change on `ios` or `iosxe` that was sent in 0.4.0 can be refused, while an earlier change of the
  same program may still be taken back.
- After a stop, the run record holds a line with a reason where it held `ok` or no line.
- A stopped `for ... parallel` no longer runs the turns to come.
- `mail` gives an error for an address or a subject that holds `=?`.

Not in 0.5.0: syslog over TLS, and sFlow over IPv6 from a real switch, which the switch of the trials
does not send.

## 1.0.0: proven

Version 1.0.0 adds no code. It is the day the page [Not proven](not-proven.md) holds only
stated limits. Each line of that page is tried on real equipment, in its turn:

| Proof | Planned before |
|---|---|
| `watch` on a real terminal, Ctrl+C at a real keyboard | 0.2.0: done on 28 November 2026, in Windows Terminal and in the classic Windows console |
| A device sending syslog over UDP and version 2c traps to a listener | 0.4.0: done over IPv4, with one virtual Junos switch |
| A device sending syslog over TCP, a version 3 trap, or sFlow over IPv4 to a listener; syslog and traps over IPv6 | 0.5.0, with one virtual Junos switch |
| A device sending NetFlow or IPFIX, or sFlow over IPv6, to a listener | Not done. No version is promised ([Not proven](not-proven.md#logs-listeners-and-watching)) |
| `optics` on a real transceiver, an Ethernet switch on NX-OS, Junos on hardware and other platforms, SNMP version 2c, RESTCONF, NETCONF on IOS-XE and on Junos hardware, the serial console, mail, a PDF report, a webhook, the service checks, a real capture file | 1.0.0 |

The same virtual switch also sent syslog over TCP, sFlow, and syslog and version 2c traps over
IPv6 to a capture program. The tests read those real packets; they did not come to a listener
from the switch itself. That is planned for 0.5.0.

A program against real devices, the jump host, a parallel loop over several devices and the
device timer of a change were planned before 0.3.0. They were tried in the real use of 0.1.1.

## After 1.0.0

- More makers of equipment, after Cisco and Juniper.
- The second edition, with `bogo fix` to rewrite a program to it.

## What every version passes before it is released

1. Its design is written and approved first.
2. Independent tests of its risky parts, written from the design before the code is read.
3. The whole test suite on Windows and on Linux, and the conformance programs of the
   language reference.
4. The pages corrected, this one and [Not proven](not-proven.md) included.
5. Both installers built, installed and removed on clean systems.
6. `bogo upgrade` from the version before, on both systems.
