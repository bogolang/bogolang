# The tools

This page lists every `bogo` command with its options, and says exactly what the safety
options `--replay`, `--save-replay`, `--dry`, `--record` and `--yes` do. `bogo --help` and
`bogo COMMAND --help` print the same options in the terminal.

## The commands

| Command | What it does |
|---|---|
| `bogo new NAME` | Make a project in a new folder `NAME` |
| `bogo run [OPTIONS] FILE [WORDS]` | Check the file, then run it |
| `bogo FILE.bogo [WORDS]` | The short form of `bogo run FILE.bogo`, with any letter case in `.bogo` |
| `bogo check [--json] [--stdin NAME] [FILE]` | Check a file without running it |
| `bogo test [-k WORD] [--now TIME] [FILE]` | Run the tests; nothing is contacted |
| `bogo shell [--replay FOLDER] [--record]` | An interactive prompt with the built-in names ready |
| `bogo fmt [--check] [--stdin NAME] [FILES]` | Tidy the layout of `.bogo` files |
| `bogo doc [NAME]` | Show the reference of a built-in name |
| `bogo lsp` | The language server for an editor: see [`bogo lsp`](#bogo-lsp) |
| `bogo vscode [FILE]` | Put the Bogolang extension into VS Code: see [vscode.md](vscode.md) |
| `bogo pack [--name NAME] [--icon FILE] FILE` | Make one file to share: the program with all it needs |
| `bogo add SPEC [--from FOLDER]` | Add a Python package to the project |
| `bogo remove NAME` | Remove a package from the project |
| `bogo sync [--from FOLDER]` | Make the environment of the project again from `bogo.lock` |
| `bogo env` | Show the environment of the project |
| `bogo engine list` | List the Python engines |
| `bogo engine install VERSION [--from FILE]` | Add an engine |
| `bogo engine use VERSION` | Use an engine for this project |
| `bogo login [PROFILE]` | Store a device login on this computer |
| `bogo logout [PROFILE]` | Remove a stored login |
| `bogo version` | Show the version of Bogolang and of its engine |
| `bogo upgrade [--check] [--yes]` | Fetch the newest Bogolang, check its signature and its sum, and install it |
| `bogo uninstall [--yes]` | Remove Bogolang from this machine (Linux) |

## `bogo run`

Checks the file and, when the check finds no error, runs it. The program starts in `main` of
the class named after the file ([language.md](language.md)). Options go before the file name.
Words after the file name go to the program, in `args`.

```
bogo run --replay saved --dry change_vlan.bogo
bogo run report.bogo north 2027-01
bogo report.bogo north 2027-01
```

The last line is the short form. It takes the extension in any letter case, so
`bogo REPORT.BOGO` works too.

| Option | What it does |
|---|---|
| `--replay FOLDER` | Answer from saved outputs in FOLDER; connect to no device and send no probe |
| `--save-replay FOLDER` | Run for real, and save each answer in FOLDER for a later `--replay` |
| `--dry` | Show what each `change` block would send, and send none of it |
| `--record` | At the end, show every command sent, with its time and result |
| `--record-file FILE` | Write that record to a CSV file |
| `--yes` | Answer yes to every `confirm()` |

The exit code is 0 when the program ends well, 1 when the check finds an error, 2 when `bogo`
could not start the work (the file is not found, an option stands after the file), and the
code of the program otherwise. An error that the program does not catch ends it with 1.
Ctrl+C ends it with 130, on Windows and on Linux. It is a stop, not an error: the end of a
`watch` and the run record still come, then one line on the error output, with no traceback:
`bogo: stopped by Ctrl+C.` A program that catches `KeyboardInterrupt` itself keeps its own end
([Watching and listening](watch-listen.md#stopped-by-ctrlc)). During the drawing of a topology a stop
can be lost, seldom ([What is not proven](not-proven.md#mail-reports-and-other-services)).

Every command of `bogo` ends a stop by Ctrl+C the same way: the one line, printed once, no
traceback, and the code 130. This holds for a packed program too. `bogo test` stopped runs no
other test file and prints no totals; the test that was running is not counted. `bogo pack`
stopped leaves no half-made file where the packed file goes, and `bogo upgrade` stopped during
the download leaves no installer file. `bogo shell` is the one exception: there Ctrl+C stops
the running line, and the shell goes on.

In a project the check covers every `.bogo` file of the project, not only FILE and the files
it imports: a project is kept whole. So a file with an error anywhere in the project stops
the run. Keep a draft or a trial with a mistake outside the project folder.

`bogo run` takes its options before the file. Every word after the file is given to the
program, as its `args`. So an option of `bogo` written after the file would not be applied,
and a run meant to use saved answers would be a live one. `bogo` refuses that and runs
nothing:

```
--replay stands after the file. There it is given to the program and bogo does not apply it.
Put it before the file, for example:  bogo run --replay saved --dry reach_hosts.bogo
Nothing was run. To give the program this very word, write it after --
```

A program that takes a word such as `--dry` for itself gets it after `--`:
`bogo run tool.bogo -- --dry`. A `--` is written after the file only: `bogo run -- tool.bogo`
is refused with exit code 2.

## The safety options

### `--replay FOLDER`

Every command that would reach the network answers from a file in FOLDER instead. A command
with no saved answer fails, and the message names the file it needs.

| Command | Where its answer is read |
|---|---|
| Device sessions (`show`, `run`, `backup`, `snapshot` and the readers) | `FOLDER/DEVICE/COMMAND.txt`, one file per command |
| `snmp_get`, `snmp_walk` | `FOLDER/DEVICE/snmp.txt` |
| `netconf` | `FOLDER/DEVICE/netconf/` ([its files](apis-platforms.md#replay-and-saved-files)) |
| `ping`, `ping_all`, `trace`, `tcping`, `resolve`, `scan` | `FOLDER/reach/` |
| `http_get`, Meraki, RESTCONF, `inventory_api` | `FOLDER/web/` |
| `on syslog`, `on trap`, `on netflow` | `FOLDER/listen/` (no port is opened) |

In a replay a `change` block connects to nothing and changes nothing: its lines go to the run
record only. `webhook(...)` and `mail(...)` print what they would send, with the word
`REPLAY`, and send nothing. `mail_draft(...)` writes its file, as `export` and `report` do.

The files are plain text, so you can write one by hand for a trial. Of the fourteen programs
in [../examples](../examples), the nine that would use the network carry
their saved answers in a folder `saved`. The other five contact nothing.

### `--save-replay FOLDER`

The program runs for real and contacts what it contacts. Each answer is also saved in FOLDER,
in the layout above. A later run with `--replay FOLDER` then needs no device and no network.
Read the saved files before you share them: they hold what the devices answered.

### `--dry`

| What | Under `--dry` |
|---|---|
| A `change` block | Prints the `apply` and `rollback` lines it would send, and sends nothing |
| `mail(...)`, `webhook(...)` | Printed, not sent |
| `mail_draft(...)` | **Its file is written.** Nothing is sent, with or without `--dry` |
| An `only between` block outside its window | Skipped with a line, where it would stop the program |
| `dry_run()` | Gives `True`, so the program can say "would add" and not "added" |
| Read-only commands (`show`, `ping` and the rest) | **Run for real.** Add `--replay` to contact nothing at all |

A run of the example [../examples/change_vlan](../examples/change_vlan) with both options:

```
bogo run --replay saved --dry change_vlan.bogo
```

```
DRY RUN: change on core-sw1. Nothing is sent.
  apply:
    vlan 30
     name CAMERAS
    interface GigabitEthernet1/0/2
     switchport trunk allowed vlan add 30
  rollback:
    interface GigabitEthernet1/0/2
     switchport trunk allowed vlan remove 30
    no vlan 30
core-sw1: VLAN 30 would be added, nothing was sent
access-sw3: VLAN 30 is already there, nothing to do
```

The program asks `dry_run()` for its last line:

```bogo
done: str = "would be added, nothing was sent" if dry_run() else "added"
print(done)
```

### `--record` and `--record-file FILE`

Every command sent to a device, every reach command and every alert is one line of the run
record: the device, the command, the start time in local time and in UTC, how long it took,
whether it worked, and the error. Secrets never enter it. `--record` prints it at the end, on
the error stream; `--record-file FILE` writes it as CSV. With both, the record goes to the
file only, and nothing is printed.

```
bogo run --replay saved --record device_table.bogo
```

```
device      command       start_local                start_utc                  seconds  ok    error
core-sw1    show version  2026-11-20T18:07:16+01:00  2026-11-20T17:07:16+00:00  0.00     True
edge-rt2    show version  2026-11-20T18:07:16+01:00  2026-11-20T17:07:16+00:00  0.00     True
access-sw3  show version  2026-11-20T18:07:16+01:00  2026-11-20T17:07:16+00:00  0.00     True
```

### `--yes`

`confirm("question")` asks yes or no at the keyboard. With no keyboard the answer is no. With
`--yes` it is yes, with no question asked.

The questions of `bogo` itself follow the same rule. With no keyboard, or when the input ends,
the question of `bogo uninstall` and of `bogo upgrade` is answered no, and a question of
`bogo login` gets an empty answer: `bogo login` then stores nothing and says what was missing.

## `bogo check`

```
bogo check link_check.bogo
bogo check
```

Checks the file and the `.bogo` files it imports, and runs nothing. In a project it checks
every `.bogo` file of the project, whatever file is named, and with no file it starts from
`main.bogo`. It prints `FILE: no errors`, or each mistake with its line and column. When the
program holds `Untyped` objects, it then lists their lines for review. Exit code 0 or 1, or 2
when it could not start (the file is not found, or no file is given outside a project).

A warning, such as a file with no `edition` line, is printed with its line like a mistake,
then `FILE: no errors`. A warning does not change the exit code.

`bogo check` does not ask for a start class: a library file passes. `bogo run` asks for it,
so a file with no class named after it passes `bogo check` and is refused by `bogo run`.

## `bogo test`

| Form | What it runs |
|---|---|
| `bogo test` | Every test file `tests/test_*.bogo` of the project |
| `bogo test FILE` | The tests of one file |
| `-k WORD` | Only the tests whose shown name (`TestClass.test_name`) holds WORD |
| `--now TIME` | Gives every test this time, written like `2027-01-15T10:00:00+01:00`. A time with no offset, such as `2027-01-15T10:00`, is read in the time zone of the computer |

A test contacts nothing. Every test runs as if under `--replay`, `--dry` and `--yes` together.
The saved answers are read from `tests/replay` in a project. For `bogo test FILE` outside a
project they are read from the folder `replay` beside the file, or `saved` when there is no
`replay`. A command with no saved answer fails its test. `dry_run()` is `True` in a test.

Each test file runs in a process of its own. A project is checked as a whole first, also
for `bogo test FILE`, so the mistakes of other files of the project are shown too. A test
file with an error is not run and counts as failed. An error in any other file of the project
stops all the tests.

| Exit code | When |
|---|---|
| 0 | Every test passed |
| 1 | A test failed, or a test file has an error |
| 2 | No test ran: the file is not found, no test file is found, `--now` is not a time, an error stands in another file of the project, no test method is found, or no test name holds the WORD of `-k` |

## `bogo shell`

An interactive prompt, with every built-in name ready. Inside a project it uses the packages
of the project.

- Each line is read as a line of a program is read, so literals work: `192.0.2.0/24`, `5min`, `-18.5dBm`.
- Brackets may be left out after a built-in function and a space: `ping 192.0.2.1` is read as
  `ping(192.0.2.1)`. A line that is already valid Python is left as it is, so
  `summarize [a, b]` is read as an index, and fails.
- A value is shown when the line is not an assignment. The last result is kept in `_`.
- Types are not checked in the shell.
- Loose lines may stand at the top. A class written in the shell follows the same rule as in a
  file: its body holds what rule 5.2.1 of the reference allows. That is a describing text as its
  first statement, `...`, `pass`, fields with or without a written type, methods, classes,
  `type` aliases, and the blocks `rule` and `on`. Any other line in the body is refused.
- A `change` block is refused. Device access is read-only.
- The shell does not run dry: `mail(...)` typed there sends a mail.
- `--replay FOLDER` and `--record` work as for `bogo run`.
- `exit` or the end of input leaves it. Ctrl+C stops the running line, not the shell.
- An error is shown as `bogo run` shows it: the lines typed in the shell (`<shell>`) and those
  of your own files, then the message. The shell goes on with the next line.

```
>>> 1Gbps + 500Mbps
1.5Gbps
>>> n = 192.0.2.0/24
>>> n.split(26)
[Net("192.0.2.0/26"), Net("192.0.2.64/26"), Net("192.0.2.128/26"), Net("192.0.2.192/26")]
>>> 192.0.2.77 in n
True
>>> m = ip"2001:db8::/48"
>>> m.split(50)
[Net("2001:db8::/50"), Net("2001:db8:0:4000::/50"), Net("2001:db8:0:8000::/50"), Net("2001:db8:0:c000::/50")]
>>> ip"2001:db8:0:4000::7" in m
True
```

An IPv6 network or address is written `ip"..."` in the shell too.

The `.bogo` files of a project cannot be imported in the shell yet.

## `bogo fmt`

| Form | What it does |
|---|---|
| `bogo fmt` | Tidy every `.bogo` file of the project (not in folders whose name starts with a dot) |
| `bogo fmt FILE ...` | Tidy these files |
| `--check` | Change nothing; list the files that would change; exit code 1 if any would |

The exit code is also 1 when a file was left as it was (below), and 2 when a file is not
found.

It is built on Black, with lines of 100 characters and no other setting. **It never changes
what a program does**: after tidying it compares the program before and after, and if they
differ in anything the file is left as it was, with a sentence that says so. A file with a
syntax error is left as it was.

The header line of each new statement is left as written; only its indentation follows. The
whole inside of a `change` block and of a `rule` block is never touched. A file keeps its line
endings.

A file `messy.bogo` holds `x: list[int] = [1,2,   3]`:

```
bogo fmt --check messy.bogo
```

```
messy.bogo: would be tidied
1 file(s) would be tidied, 0 already tidy
```

## `bogo doc`

`bogo doc NAME` prints the signature and the text of one built-in name, the same entry as
[reference.md](reference.md). For a class it lists the plain fields first, in the order the
class gives them, then the other fields and the methods by name. `bogo doc` alone lists the
names. A wrong name gets the nearest ones:

```
bogo doc pingall
```

```
pingall is not a built-in name. Did you mean: ping_all, ping, tcping?
```

## `bogo lsp`

The language server, since 0.2.0. An editor starts it and speaks the Language Server Protocol
with it on its standard input and output. It gives the mistakes as you type, the type under
the mouse, completion and go to the definition. It never runs a program and never contacts
the network. You do not type it yourself: the VS Code extension starts it
([vscode.md](vscode.md)), and [editors.md](editors.md) says how to set up another editor.

## `bogo pack`

Makes one file that runs on another computer of the same system, with no Bogolang and no
Python there. It is built on PyInstaller, which the installed Bogolang carries.

| Form | What it does |
|---|---|
| `bogo pack FILE` | Check the program, then make the file in the folder `dist`: `dist` of the project, or `dist` beside FILE for a program outside a project |
| `--name NAME` | Another name for the file (default: the name of FILE; an empty NAME gives the default too). Letters, digits, spaces, dots, `-` and `_` |
| `--icon FILE` | Your own icon (on Windows an `.ico` file); without it the file carries the Bogolang icon. On Linux it has no effect: a packed file there has no icon |

- A program with an error is not packed.
- The file is `dist/NAME.exe` on Windows and `dist/NAME`, with no ending, on Linux.
- A pack takes one to four minutes. The file is about 60 to 75 MB. Measured for 0.4.0: about 61 MB for a
  small program alone and about 67 MB for a small project on Windows, about 75 MB on Linux. The
  packages a project adds make it larger by their own size.
- A file made on Windows runs on Windows, one made on Linux on Linux.
- It holds the engine, the program, the built-in commands and the packages of the project.
  The packages added with `bogo add` travel inside the file, their compiled parts included, so
  the file needs no project and no download on the other computer. It never holds a stored
  login, token, mail setting or webhook.
- For a program outside a project it holds that program and the `.bogo` files it imports,
  not the other programs of the same folder.
- On Linux the builder needs the tools `objdump` and `objcopy`. The installed Bogolang carries
  both. A Bogolang installed another way takes them from the system, and says at once what to
  install when they are missing.
- Some antivirus products distrust programs made this way.
- The exit code is 0 when the file is made, 1 when the program has an error, and 2 when the
  work could not start or the builder failed: FILE or the icon not found, a name that cannot
  be used, a tool that the system lacks.

The packed file takes the safety options first, then the words for the program:

| Option | What it does |
|---|---|
| `--dry`, `--replay FOLDER`, `--save-replay FOLDER`, `--record`, `--record-file FILE`, `--yes` | As for `bogo run` |
| `--login [PROFILE]` | Store a device login on that computer, then stop |
| `--logout [PROFILE]` | Remove it, then stop |
| `--about` | Say what the file holds, then stop |
| `--help-options` | List these options, then stop |

- `--login`, `--logout`, `--about` and `--help-options` work as the first word only. Anywhere
  else they are words for the program: `report north --about` gives `north` and `--about` to
  the program, and `report --dry --about` runs it dry with `--about` in its `args`.
- `--about` prints `Made with Bogolang VERSION, on Python VERSION, for SYSTEM.`, then one line
  for each package of the built-in commands: `inside`, or `not inside` for the few that only
  some programs need. It does not list the packages of the project. Its exit code is 0, or 1
  when a package that every program needs is missing.
- With `--record` and `--record-file` both given, the last one written wins.
- As with `bogo run`, a safety option that stands after the first word for the program is
  refused: the file says so, runs nothing and ends with exit code 2. A program that takes such
  a word for itself gets it after `--`: `report north -- --dry` gives the program `north` and
  `--dry`. The `--` itself is not given to the program, and nothing after it is read as an
  option.

The exit codes of a packed program are those of `bogo run`: 0 when the program ends well, 1
for an error that the program does not catch, 2 when the file refuses an option, 130 when
Ctrl+C stops it, and the code the program gives otherwise, as with `sys.exit(3)`. A packed
program was checked when it was packed, so it is not checked again when it runs.

## Projects and packages

| Command | What it does |
|---|---|
| `bogo new NAME` | Make the folder NAME with `bogo.toml`, a starter `main.bogo` and an empty `tests` |
| `bogo add SPEC` | Install a package into the environment of the project and write it in `bogo.toml` and `bogo.lock`. SPEC is a name, or a name and versions: `"netaddr>=1.3"` |
| `bogo remove NAME` | Uninstall it and take it out of `bogo.toml` |
| `bogo sync` | Delete the environment and make it again from `bogo.lock` |
| `--from FOLDER` | For `add` and `sync`: install from package files in FOLDER, with no internet |
| `bogo env` | Show the project, its edition, its engine, the Python of its environment and its packages |

The environment is the folder `.bogo` of the project. It sees the packages of Bogolang itself,
so a new project downloads nothing. `bogo.lock` holds the packages the project added, at exact
versions; its first line names the Bogolang release. Commands that need a project say so when
they are typed outside one.

When the install of the packages of `bogo.lock` or `bogo.toml` fails or is stopped, the
environment is not used. The next command makes it again and shows the error, until the install
passes. So `bogo env`, `bogo add` and `bogo remove` end with that error and the code 1 until then.
Correct the line in `bogo.lock` when the project has one, else in `bogo.toml` (or the network),
then run any command.

`bogo.toml` holds, under `[project]`, the lines `name`, `edition` and `engine`, and may hold one
more: `strict_host_keys = true`. Then every device session of the project checks host keys, a
written `strict=False` is refused by the check, and a program packed from the project keeps the
rule ([devices.md](devices.md#host-keys)). The value must be `true` or `false`, with no quotes;
any other value is an error of `bogo.toml` at its line. The line needs Bogolang 0.3.0: an older
Bogolang ignores it. `bogo add`, `bogo remove` and `bogo engine use` keep it.

## Engines

| Command | What it does |
|---|---|
| `bogo engine list` | List the engines; `*` marks the one of the project |
| `bogo engine install 3.14` | Download that engine, check it against its published SHA-256 sum before anything is unpacked, and place it in `~/.bogolang/engines` |
| `bogo engine install 3.14 --from FILE` | The same from a file brought by hand; it contacts nothing and prints the sum of the file for you to compare |
| `bogo engine use 3.14` | Use that engine for this project; the environment is made again at the next run |

[install.md](install.md) says more.

## Logins

A login is kept in the protected store of the operating system, never in a file or in a
program. `bogo login` asks for the user name, then the password and the enable secret, which
are not shown as they are typed.

| Command | What it stores |
|---|---|
| `bogo login [PROFILE]` | A device login. A device uses the profile named in the `login` column of its inventory line, or `default` |
| `bogo login --snmp [PROFILE]` | An SNMP login, version 2c (a community) or 3 (a user). A device uses the profile of its `snmp` column |
| `bogo login --mail` | The mail server settings for `mail()` |
| `bogo login --api PROFILE` | A token or an API key. A program names it with `token="PROFILE"` |
| `bogo login --webhook PROFILE` | The address of a webhook, for `webhook("PROFILE", text)` |

`bogo logout` takes the same options and removes what was stored.

## `bogo upgrade`

`bogo upgrade` reads the newest release, checks the signature of the installer of this
system, downloads it, checks its SHA-256 sum against the published one and asks before it
starts the installer. Projects and stored logins are kept.

| Option | Meaning |
|---|---|
| `--check` | Only say whether a newer version is published. Exit code 0 when this one is the newest, 1 when a newer one is published, 2 when the list of the releases cannot be read. `--check` works for any Bogolang, however it was installed |
| `--yes` | Do not ask. On Windows the installer then runs with no question |

The installer is downloaded into the folder `upgrade` of `~/.bogolang`, beside the file
`SHA256SUMS` it was checked against. It stays there, also when the answer is no. Delete it by
hand when you want.

- A file that does not match its sum is removed and never started.
- `--check` only looks. It reads the list of the releases and verifies no signature.
- With no keyboard and without `--yes`, the question is answered no and nothing is installed.
  An upgrade from 0.1.0 is run by 0.1.0 itself, which with no keyboard and without `--yes`
  stops with an error after the download (nothing is installed). With `--yes` it works.
- It works for a Bogolang put in place by its installer. Installed another way, it says so.
- It needs the internet. On a PC with none, copy the new installer to the PC and run it:
  installing over an older version replaces it.
- A company that keeps its own copy of the releases gives its address in the environment
  variable `BOGO_RELEASES`. The address must start with `https://`. The one exception is an address of the PC itself (`127.0.0.1` or `localhost`), which may start with `http://`: it serves trials.
  Such a copy must hold the `.sig` files of the release too, or the upgrade stops.

### `--yes` on Windows (since 0.3.0)

- With `--yes` on Windows the installer shows only its progress and asks nothing. Its Cancel
  button is off while it installs. In the first seconds, while the window says "Preparing to
  Install", the button is not greyed (about 4 seconds in one trial). What a click does then is
  not known: do not click it.
- The installer closes the programs that hold a file of the installation. In the trials, a
  program with a console that held such a file was stopped as by Ctrl+C, and the install went
  on. Close your programs yourself first if you want them to end their own way.
- In the trials, a program with no console, or one that did not stop, was not closed: the
  installer ended with code 5 and changed nothing, so the old version stayed whole. Close such a
  program and run `bogo upgrade --yes` again.
- The language server of an editor was not tried.
- After the start, `bogo upgrade --yes` prints three lines:
  `The installer has started. It shows its progress and asks nothing. Wait until it ends before you use bogo again.`,
  then `Installer process: PID` and `Its log: LOGPATH`. The third line is there only when the
  log could be made.
- When the log cannot be made, the error output says
  `The log could not be made at LOGPATH: REASON. The installer runs without a log.`, the
  installer starts without it, and the code stays 0.
- When the installer cannot be started, with or without `--yes`, the error output says
  `The installer could not be started: REASON. Nothing was installed. The file stays at PATH: run it by hand.`
  and the code is 2.
- The exit code of `bogo upgrade --yes` is 0 when the installer has started, not when it has
  ended. A script waits for the process named on the line `Installer process: PID`. In
  PowerShell, `Wait-Process -Id PID` waits and gives no code. To have the code too, read the
  handle of the process before the wait:
  `$i = Get-Process -Id PID; $null = $i.Handle; $i.WaitForExit(); $i.ExitCode`. Without
  `$i.Handle` the code comes back empty in Windows PowerShell 5.1. This was tried there on a
  small program that ends with 5, not on the installer, and not in PowerShell 7.
- The exit code of that process: 0, the new version is installed. 5, the upgrade did not
  happen and the old version is whole: run it again when nothing holds a file of Bogolang. Any
  other code: the installer did not end well. Read its log, and check with `bogo version`.
- The log is at the path of the line `Its log:`. It is overwritten at each upgrade.
- The upgrade is run by the version already installed. From 0.2.0 the installer still shows
  its pages, also with `--yes`. The first upgrade with no question is the one from 0.3.0.
- Run one `bogo upgrade` at a time. When two run together, one may end with 5 and the other
  complete. This was seen once, in a trial, with an installer that did not have the filter
  line `CloseApplicationsFilter=*.*`.
- Run it as the user who installed Bogolang: the installer installs into the folder of the user
  who runs it.

### The signature (since 0.2.0)

Each installer of a release is signed by the owner of the project, and Bogolang carries the
public half of the owner's key. Before it downloads an installer, `bogo upgrade` fetches the
small signature file beside it: the name of the installer with `.sig` added. When that file
does not prove the installer, it stops and downloads nothing. It prints
`The signature of this release is not right. Nothing was downloaded.` and then one of these
reasons:

| Reason | When |
|---|---|
| `Its signature file could not be read.` | The `.sig` file is missing, or the address does not answer |
| `Its signature file is too large.` | The `.sig` file is larger than 4096 bytes. It is not read |
| `No signature in it is made with a key this Bogolang knows.` | The file is empty, holds no line of the right form, or is signed with another key |
| `Its signature does not match.` | It names a key that Bogolang knows, but the signature is not that of this installer |

When the signature is right, the installer is downloaded and its sum is checked, as before.
After a good download it prints `Bogolang VERSION is downloaded. Its signature and its sum are
right:` and the path of the file. The exit code is 2 when the upgrade could not be done.

- No setting, variable or option turns the check off, and none adds a key.
- An upgrade FROM 0.1.2 or an older version checks the sum only, since those versions know no
  signature. So the first signed version reaches you unsigned for that one step. Each later
  upgrade checks the signature.
- What a signature guards against: a release replaced at the address of the releases, or on
  the way, by someone who does not hold the owner's private key. The sum alone guards only
  against a file that arrived broken.
- What it does not guard against: a private key that leaked. It cannot be taken back from the
  versions that already trust it. In that case, upgrade by hand: download the new installer
  and run it.

## `bogo version` and `bogo uninstall`

`bogo version` prints the version of Bogolang and of the engine, such as
`Bogolang 0.4.0, engine Python 3.15`. Inside a project it names the engine of the project,
which `bogo engine use` may have changed.

`bogo uninstall` removes a Bogolang put in place by the Linux installer. It asks first;
`--yes` does not ask. On Windows it says to remove Bogolang in the settings of Windows, under
"Apps". [install.md](install.md) says what removal keeps.
