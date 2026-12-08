# Roadmap

This page says what versions 0.1.1, 0.1.2 and 0.2.0 changed, and what is planned after them, in which version,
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
| 0.3.0 | Devices, first part | February 2027 |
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

## 0.3.0: devices, first part

- The access-list test on ASA lists, NX-OS lists, IPv6 lists and object groups, and where a
  list is applied and in which direction. It still never guesses.
- `snapshot` and `routes` inside a VRF.
- The record of a change shows which line went in before a refused one.
- A warning of the device during a change is noticed and shown.
- Strict host keys as an option of a session.
- In the language server: the type under the mouse and go to the definition for a type of
  your own written after a colon, such as the `Link` of `link: Link`; and go to the
  definition into the file of a Python package.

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
