# Roadmap

This page says what versions 0.1.1, 0.1.2, 0.2.0 and 0.3.0 changed, and what is planned after them, in which version,
and about when. The dates are estimates, not promises: Bogolang is built at about five project
days a week since 26 November 2026. A version is released when it has passed its checks,
not when its date comes.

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
| 0.4.0 | Devices, second part | March 2027 |
| 0.5.0 | More systems | May 2027 |
| 1.0.0 | Proven on real equipment | June 2027 |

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
  Windows PowerShell writes ([The tools](tools.md)). The starter, not yet published, refuses a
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
  of a device that have an IPv4 table ([Planning, routes and lists](planning-routes-acl.md#route-lookup)).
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

## 0.4.0: devices, second part

- NETCONF.
- The listeners take IPv6, syslog over TCP, version 3 traps and sFlow.
- A finished drawing of the topology.
- A mail left as a draft for the engineer to read and send.

## 0.5.0: more systems

- The Windows installer and the packed files signed.
- ARM processors, on Linux then on Windows.
- macOS.
- Linux systems not built on the GNU C library, such as Alpine.
- A smaller Linux installation, with the debugging data removed from its compiled files. As
  measured in November 2026, about 23 to 44 MB less on the disk (the larger figure is an
  estimate) and about 3 to 8 MB less in the download.

## 1.0.0: proven

Version 1.0.0 adds no code. It is the day the page [Not proven](not-proven.md) holds only
stated limits. Each line of that page is tried on real equipment, in its turn:

| Proof | Planned before |
|---|---|
| `watch` on a real terminal, Ctrl+C at a real keyboard | 0.2.0: done on 28 November 2026, in Windows Terminal and in the classic Windows console |
| A device sending syslog, traps and NetFlow to a listener | 0.4.0 |
| `optics` on a real transceiver, an Ethernet switch on NX-OS, Junos on hardware and other platforms, SNMP version 2c, RESTCONF, the serial console, mail, a PDF report, a webhook, the service checks, a real capture file | 1.0.0 |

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
