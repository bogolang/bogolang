# Not proven

This page lists, plainly, what has never been tried on real equipment or on other machines.
Every part of Bogolang has automatic tests, but most tests run on saved answers written for
them, or on the machine itself (127.0.0.1). A test proves the code does what its writer
expected; only a trial proves that a device answers as expected. Read this page before you
trust a command on a network that matters.

Version 0.2.0 is an early version for trial.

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
- One Meraki organisation read through the Dashboard API, four reads in the trial of 0.1.1,
  and one inventory read from the API of a monitoring system.
- Junos 26.2 on virtual switches: read-only collection, the readers, and a `change` block
  with `commit confirmed`. Again with version 0.1.1, on the same release: the readers, and three
  changes (with the timer, add, verify and remove; a false `verify` line; a line the switch
  refuses).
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
- **Since that trial, tried in the tests only:** the warning and the failed line for a read
  the device refuses, Bogolang's own errors for a session that cannot open, a neighbour port
  named `Port 1`, the timer lines in a dry run, the backup of AireOS without its empty
  lines, and the line of `neighbors` for a CDP answer of NX-OS that names a neighbour the
  reader does not give. Each cures a fault the trial found.
- **The refusal of `>`** on NX-OS and on the `netmiko:NAME` platforms ([devices.md](devices.md))
  is written from the makers' documents. It was never tried on a device.
- **The jump host** (`ssh(d, via=jump)`) met one Linux server, with one switch behind it.
- **The serial console** has not met a real console port.
- **RESTCONF** has not met a real device. NETCONF is not built.
- **`optics`** has not read a real transceiver, on IOS or on Junos. Its reader was written
  from the known form of the command; another release may word its table differently and
  give no readings.
- **`snapshot` and `compare`** have not found a real change on a device, nor read an ASA, a
  device with CDP turned off, or a router with VRFs (the plain command reads the global table
  only).
- **SNMP version 2c** has not been tried on a device.
- **The configuration object and the audit rules:** the object read 86 real backup files with
  no error, and five audit rules ran over the 78 IOS and IOS-XE devices among them. The other
  tests use configurations written for them. Watch for a banner whose text holds its own end
  mark, long VLAN lists wrapped over several lines, and the layouts of ASA and NX-OS.
- **The thirteen examples** ran on saved answers written by hand, or contact nothing. Programs
  in the class form have run against devices in the trial of 0.1.1 above.

## Changes

- **`revert_after`**: the device timer commands were accepted by one release, IOS-XE 17.3.
  Check them on the release of your device before you trust them. Each use saves one file in
  the configuration archive of the device.
- A change on an ASA 9.12, on a port that was shut down and held no configuration, with no
  timer (an ASA has none): add, verify and remove; a false `verify` line (the rollback lines
  were sent); a line the firewall refused (the rollback lines were sent). The log of the
  firewall showed the apply and rollback lines and nothing else in configuration mode.
- A change on a Fibre Channel switch on NX-OS 6.2, on a port that was shut down, with no
  timer: add, verify and remove; a false `verify` line; a line the switch refused
  (`% Invalid command`, now a mark of a refusal). The rollback lines were sent each time
  they had to be.
- Not seen for real: Ctrl+C during a change on a real device, a change on an Ethernet switch
  on NX-OS, a change on another release than IOS-XE 17.3 and 03.06, ASA 9.12, NX-OS 6.2 and
  virtual Junos 26.2.
- When a device refuses one line of several, the run record marks all the apply lines as
  failed. It does not show which went in before the refused one. The rollback is sent in
  every case.
- A warning from the device that is not a refusal is not noticed. The `verify` lines are the
  real test.
- On every platform but Junos the `apply` and `rollback` lines are sent with no test of their
  first word.
- On Junos: one release, on a virtual switch only. The 30 second guard, a lost session and
  Ctrl+C were tried in the tests only.
- Three behaviours of 2026-11-23 were tried in the tests only: a Junos session lost while
  `commit confirmed` is sent, the line of `neighbors` for an answer that cannot be read (with
  the `.failed` entry of `topology`), and the line of `inventory_api` for an unknown platform
  word.
- **The rules stop accidents. They are not a security wall.** The real limit is what the
  device account may do.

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

- No device has sent a syslog message, a trap or a NetFlow record to Bogolang. The packets
  of the tests follow the published forms; real makers bend them.
- No program has listened on port 514 or 162; the tests use high ports.
- The speed of NetFlow under a busy exporter is not measured.
- `watch` drew on Windows Terminal, and Ctrl+C was pressed there at a real keyboard, on 27
  November 2026, with Bogolang 0.2.0 before the stop by Ctrl+C was made quiet: it printed two
  tracebacks, which is how the fault was found. The quiet end (one line, exit code 130) is
  proven on Windows by a test that sends the Ctrl+C event of the console, and by Ctrl+C pressed
  at a real keyboard with the released 0.2.0 on 28 November 2026, in Windows Terminal and in
  the classic Windows console; `watch` drew in both. Not proven: Ctrl+C at a real keyboard on
  Linux, Ctrl+C on a listening program at a real keyboard, Ctrl+C on a packed program on
  Windows, and Ctrl+C during `bogo test`, `bogo check` and `bogo pack`. On Linux a packed program stopped by Ctrl+C was tried and
  has a fault in 0.2.0 ([The tools](tools.md)).
- Log events, route lookups and topology have read a few Cisco devices only (above). Other
  makers and releases may show forms the tests do not have, above all the time stamps of logs
  and the port names that neighbours announce.
- No capture file made by a real tool has been read. The test files were built from the
  format documents.

## Mail, reports and other services

- `mail` has not talked to a real mail server.
- No PDF report has been made. The conversion needs Microsoft Word or LibreOffice.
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
  0.1.0 to 0.1.1 (below). Not proven: a Red Hat kernel (a container has the kernel of its
  host, so the ping setting on a Red Hat system is not proven), packages from a repository
  rather than from files, and a real desktop.
- **A Linux older than the test systems.** The carried `objdump` and `objcopy` need nothing
  of the system, but the engine needs its C library.
- **The menu entry of the Linux installer on a real desktop.** The Linux installer was tried
  in containers with no network.
- **These pages inside a built installer.** The build carries them; nobody has opened them in
  an installed copy. The thirteen carried examples ran on their saved answers from an
  installed copy on Linux (above). No such run from an installed copy on Windows is recorded.
- **`bogo shell` at a real keyboard.** It was tried with lines fed to it: line editing and
  Ctrl+C on a running line are not proven.
- **`bogo pack`:** on 26 November 2026 a project with two packages added by `bogo add`, one of
  them compiled, was packed from the installed 0.1.2 on Windows and in a Red Hat family
  container. The file ran in another folder with no Python and no Bogolang on its PATH: its
  table, its HTML report, its PNG chart and its syslog listener (five saved events, then one
  live packet to 127.0.0.1) all gave what was expected. Not proven: a PC with no Python at all
  (on Windows Python was hidden, and the container holds the Python of its system); a packed
  program that opens a real session; `--login` typed at a keyboard inside a packed file;
  `watch` in a packed file; antivirus products other than the one of Windows. The tests
  written from the pages for a packed project have run on Windows only.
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
  a person during an upgrade, and the real address of the releases.
- **The colours in VS Code** were looked at in one VS Code, on Windows, with one theme. Their
  test reads the Python colours of that VS Code; another version may colour Python another
  way. The test is skipped where Node is missing, so on Linux it has not run.
- **The language server.** `bogo lsp` was tried with test clients written from the protocol
  on Windows and on Linux, and with Microsoft's own protocol library on Windows. In VS Code
  1.147 on Windows, the owner of the project looked at the marks, the types, the completion
  and the jump, on 26 November 2026. The set-ups for Neovim and Emacs in
  [editors.md](editors.md) were tried the same day on Windows, in portable copies of Neovim
  0.12.6 and Emacs 31.1 driven by a script: the marks, the type, the definition and the
  completion came back in both. Not proven: the server from an installed Bogolang (it comes
  with the installers of 0.2.0); VS Code on Linux; a large project, many open files, and the
  very first check on a PC; the replacement of the worker for its memory or after 60 seconds
  with no answer, which no test drives; another person at the keyboard of an editor; Linux and
  macOS for Neovim and Emacs, and their other versions. A process that the worker itself
  starts, such as the making of a project environment, is not ended when the server ends.
- **The signed release.** The signature and each of its refusals were tried on Windows and on
  Linux with keys made for the tests and a release served from 127.0.0.1. Not proven: the
  owner's real key, the three key commands of `tools/make_release.py` at a real keyboard, and a
  release with its `.sig` files served by the real site.
- **The size of the installation** was measured on 26 November 2026 ([install.md](install.md)):
  the files take 362 MB on Linux and 245 MB on Windows. The Linux layout of 0.1.2 is that of
  0.1.1 but for about 10 kB; the larger figures said before counted three links twice, or the blocks
  on the disk. Not measured: an installed Linux folder on that day. A smaller Linux layout,
  without the debugging data of the compiled files, was tried on copies of eight files only.
- **Python 3.15:** the syntax that Bogolang accepts was compared in full with the syntax of
  Python 3.15, form by form, and a test keeps the comparison true. Not proven: a Python newer
  than 3.15, which may add forms; the test fails then, and says so.

## Limits that are known, not faults

These are not gaps in the trials; they are how Bogolang works today:

- The access-list test reads the list, not the device: it does not know where a list is
  applied or in which direction. It knows nothing of ASA lists, IPv6 lists and object groups.
- The listeners take IPv4 and UDP only, no version 3 trap, no sFlow.
- `==` between two different units is `False`, not refused before the run. The check gives a
  warning ([types-and-units.md](types-and-units.md)).
