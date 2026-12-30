# Install

This page says how to install Bogolang on Windows and on Linux, on a PC with or without
internet, how to add another Python engine, and how to remove Bogolang. It also says what the
installation carries and what it takes from the PC.

The installers are published on the releases page of the project, with a file of their
SHA-256 sums. Compare the sum of the file you downloaded with the published one before you
run it.

| | Windows | Linux |
|---|---|---|
| The file | `bogolang-VERSION-windows-x64.exe` | `bogolang-VERSION-linux-x64.run` |
| The machine | 64-bit x86 | 64-bit x86, a Linux built on the GNU C library (Ubuntu, Debian, Red Hat and the like) |
| Administrator right | Not needed | Not needed, but for one optional setting (below) |
| Internet | Not needed | Not needed |
| Installed in | `%LOCALAPPDATA%\Bogolang` | `~/.local/share/bogolang`, or `$XDG_DATA_HOME/bogolang` when that variable is set |
| The command `bogo` | Its folder is added to the PATH of the user | A link in `~/.local/bin` |
| Removed with | "Apps" in the settings of Windows | `bogo uninstall` |

Bogolang installs for the current user only. Version 0.4.0 is an early version for trial.

## Windows

1. Download `bogolang-0.4.0-windows-x64.exe`.
2. Run it. The file carries no signature that Windows reads, so Windows shows an "unknown
   publisher" warning. Check the
   SHA-256 sum first if you have not.
3. The one choice it offers is a "Bogolang Shell" icon on the desktop. The box is off by
   default.
4. Open a new terminal, so that it reads the new PATH, and type:

```
bogo version
```

```
Bogolang 0.4.0, engine Python 3.15
```

The installer adds two entries to the Start menu, under "Bogolang":

| Entry | What it opens |
|---|---|
| Bogolang Shell | A terminal window that runs `bogo shell`, in your Documents folder |
| Bogolang Terminal | A terminal window in your Documents folder, with `bogo` ready |

The installer file is about 55 MB. The files it installs take about 245 MB: the sizes of the
files added up, with 1 MB = 1 000 000 bytes, as measured for 0.4.0. Over time Python adds its
`.pyc` files as programs run, about 35 MB. The folder also holds the uninstaller and its data:
about 7.6 MB after a first installation (measured with 0.3.0). The data can grow when a version is
installed over another: 29.5 MB were measured after one such upgrade.
For an installation with no window at all, the installer takes the usual Inno Setup option
`/VERYSILENT`. `bogo upgrade --yes` uses `/SILENT`: the installer shows only its progress, and
it closes the programs that hold its files ([The tools](tools.md#bogo-upgrade)).

`bogo upgrade` fetches the newest version, checks its signature (since 0.2.0) and its sum,
and starts its installer:
[tools.md](tools.md) says how. On a PC that already has Python and `pip`, `pip install bogolang`
gives a command `bogolang-install`. It fetches and starts the installer, for a first
installation. It checks the sum, not the signature.

Installing a new version over an older one replaces it. The engine, the command, the pages,
the examples and the extension file of the older one are removed first; nothing outside the
folder of Bogolang is touched.

## Linux

1. Download `bogolang-0.4.0-linux-x64.run`.
2. Run it as your own user, not as root:

```
sh bogolang-0.4.0-linux-x64.run
```

The installer needs two tools of the system to unpack itself: `tar` and `xz`. A usual Linux
has both. A bare system, such as a container image or a minimal install of the Red Hat
family, may lack them. The installer then stops and installs nothing. With no `xz`, for
example, it prints `xz: command not found`, then `Decompression failed.` and
`Extraction failed.`, and ends with an error (exit code 15 on Rocky Linux 9.4). Add them
first, as an administrator:

| System | Command |
|---|---|
| Red Hat, Rocky, Alma, Fedora | `dnf install tar xz` |
| Debian, Ubuntu | `apt install tar xz-utils` |

These two are the only tools of the system the installer uses. Once installed, Bogolang
uses none.

The installer first checks that its engine starts on this machine. If it does not, it says so
and stops:

```
Bogolang cannot run on this machine: its engine does not start here.
It needs a 64-bit x86 Linux built on the GNU C library, such as Ubuntu, Debian or Red Hat.
```

It then places Bogolang in `~/.local/share/bogolang` (in `$XDG_DATA_HOME/bogolang` when that
variable is set), links the command in `~/.local/bin`, and adds "Bogolang Shell" to the
applications menu. On a machine with no desktop it still writes the menu file and two icons;
they do nothing there. An older Bogolang in the same place is replaced. It writes nothing
outside your home folder, but for the ping setting below. When `~/.local/bin` is on your PATH, it
ends with `Type: bogo --help` and `To remove Bogolang later: bogo uninstall`.

If `~/.local/bin` is not on your PATH, as can happen at a first installation, the line
`Type: bogo --help` does not come. In its place the installer names the command, says that its
folder is not on your PATH yet, and gives the line to add to `~/.profile`. Log in again after
that. The installer changes no shell setting itself:

```
export PATH="$HOME/.local/bin:$PATH"
```

The installer file is about 74 MB. The files it installs take about 364 MB, measured for
0.4.0 as on Windows: the sizes of the files added up, each link counted once by its own size
and not followed, with 1 MB = 1 000 000 bytes. Over time Python adds its `.pyc` files as
programs run, about 20 MB. A tool that counts another way shows another figure: `du` counts
the blocks taken on the disk.

### The one question: the ping setting

Bogolang sends its own ping packets, with no system tool. On Linux it uses the ICMP socket
that the system offers to ordinary users. A setting of the system, `net.ipv4.ping_group_range`,
can keep that socket closed. Most current systems open it; some do not.

The installer tries the socket. If it opens, nothing is asked. If not, and a person is at the
keyboard, and the system has `sudo`, it asks:

```
Bogolang's own ping needs one setting of this system, which is closed here.
Opening it needs the administrator password, once. Without it, ping() uses the ping command of the system.
Open it now? [y/N]
```

On yes, it asks for the administrator password through `sudo`, once. It then writes one file,
`/etc/sysctl.d/60-bogolang-ping.conf`, with the line
`net.ipv4.ping_group_range = 0 2147483647`, and applies it at once. Where the system refuses
that value, as some containers do, it writes `0 65535` instead. It tries the socket again and
says the result. The setting then holds after every restart.

What this changes: ordinary users of that machine may open the ICMP socket, the system's own
way to allow ping without root. It gives Bogolang no other right. It opens ping to the other
programs of that machine too, as it already is on most systems. It is the one file Bogolang
writes outside your home folder.

On no, with no keyboard, with no `sudo`, or if `sudo` fails, nothing is written. `ping()`,
`ping_all()` and `scan()` then use the `ping` command of the system, and say so once per
run. If that command cannot run either, as for an ordinary user in some containers, the
ping stops with an error that says the system tool could not run and no packet was sent; it
is not shown as 100% loss. The inputs
`size`, `interval`, `ttl`, `source`, `dont_fragment` and `dscp` have no effect that way.
`trace()` then sends UDP probes, which need no setting; a target that answers a ping but
stays silent to a UDP probe is then not shown as the last hop. To open the setting later, an
administrator runs the line the installer prints:

```
sudo sh -c "echo 'net.ipv4.ping_group_range = 0 2147483647' > /etc/sysctl.d/60-bogolang-ping.conf && sysctl -p /etc/sysctl.d/60-bogolang-ping.conf"
```

## A PC with no internet

The installers need no internet. Copy the file to the PC and run it.

- A new project downloads nothing. Its environment sees the packages that Bogolang carries,
  and holds only what the project adds.
- `bogo add NAME --from FOLDER` and `bogo sync --from FOLDER` install packages from package
  files brought in a folder.
- `bogo engine install VERSION --from FILE` adds an engine from a file brought by hand.
- `bogo pack` needs no internet.

## Another Python engine: `bogo engine install`

Bogolang runs on its own Python 3.15 engine, and a new project uses it. A project may choose
another engine.

```
bogo engine list
bogo engine install 3.14
bogo engine use 3.14
```

- `bogo engine install VERSION` reads the list of engines of the project
  python-build-standalone, the same source as the engine of the installer. It downloads the
  file for this system and compares its SHA-256 sum with the published one **before anything
  is unpacked**. With no published sum, nothing is downloaded.
- `bogo engine install VERSION --from FILE` contacts nothing. Bring the file
  `cpython-VERSION...-install_only_stripped.tar.gz` for your system from that project. The
  command prints the SHA-256 sum of the file, for you to compare with the one published where
  it came from.
- Before an engine is accepted, it is started once and asked its version. A file that holds
  another version than the one asked is refused, and nothing is placed.
- Engines go to `~/.bogolang/engines`. Only 64-bit x86 on Windows and on a Linux built on the
  GNU C library.
- `bogo engine use VERSION`, typed in a project, writes the engine in `bogo.toml`. The
  environment of the project is made again at its next run.
- A project on another engine has the Python syntax of that engine. On 3.14, for example,
  `lazy import` is refused.

A project on another engine needs its own copies of the packages of the built-in commands
(Netmiko, paramiko, keyring, pysnmp, openpyxl, python-docx, matplotlib, dnspython, dpkt and
rich), since compiled packages fit one engine only. They come from the internet, or from
`bogo sync --from FOLDER`. Without them the device commands do not work in that project, and
a warning says so.

## Removal

**Windows.** Open the settings of Windows, "Apps", and remove "Bogolang 0.4.0". This removes
the folder, the PATH entry, the Start menu entries and the desktop icon. `bogo uninstall` on
Windows says the same.

**Linux.**

```
bogo uninstall
```

It asks first, naming the folder in full:

```
Remove Bogolang from /home/USER/.local/share/bogolang?
Projects, stored logins and the folder ~/.bogolang are left alone. [y/N]
```

On yes it removes the folder, the link in `~/.local/bin` (only if it points to this
Bogolang), the menu entry and the icons. `bogo uninstall --yes` does not ask.

If the installer wrote the ping setting file, `bogo uninstall` then says where it is and asks
whether to remove it too, with the administrator password again. The file is what makes the
setting last: once it is removed, the setting stays open until the next restart, and is closed
after it. It prints the command to type in four cases: with `--yes` and with no keyboard,
where it does not ask; after an answer other than yes; and when the removal fails, as on a
system with no `sudo`:

```
To remove it: sudo rm /etc/sysctl.d/60-bogolang-ping.conf
```

On both systems removal leaves alone your projects, the logins stored in the protected store
of the system, and the folder `.bogolang` in your home folder (the cache of checks, the added
engines, and in `upgrade` the installers that `bogo upgrade` downloaded). Delete that folder
by hand if you want it gone. The environment variable `BOGOLANG_HOME` puts that folder
elsewhere: when it is set, Bogolang uses the folder it names in place of `~/.bogolang`.

On Linux `bogo uninstall` also leaves the folders that the installer made for the menu entry
and the icons, empty when nothing else is in them, and the two folders that the chart
library makes at its first use, `~/.cache/matplotlib` and `~/.config/matplotlib`. Delete them
by hand if you want.

`~/.bogolang/cache` holds what a check of a program outside a project leaves behind. The
folder `mypy` is the cache of the type check, shared by all such programs, about 9 MB. The
file `mypy.lock` lets one check at a time use it: a second check started meanwhile waits for
the first, and after 30 seconds goes on with a cache of its own. There is also one small folder for each folder such programs stand in, with the Python written
from the program (since 0.1.1 in two parts: `gen`, which a run reads, and `gen-check`, which the check reads). In 0.1.0 every check emptied that folder first, so a program of the same folder that was running could lose its files and stop with an error of Python. Since 0.1.1 a check of the folder leaves the files of a running program in place. A check that makes a new small folder removes those not used for 30 days,
and keeps only the 200 used last. You may remove `~/.bogolang/cache` at any time: the next
check makes again what it needs, and only that first check is slower.
A project keeps its own cache, and its own lock, in its `.bogo` folder.

## What the installation carries

| Folder | What it holds |
|---|---|
| `bin` | The command `bogo`. On Windows a small `.exe`, on Linux a short shell script |
| `engine/3.15` | A private Python 3.15 engine, from python-build-standalone, unchanged |
| inside the engine | Bogolang, the type checker (mypy), the formatter (Black), the packer (PyInstaller), and the packages of the built-in commands (Netmiko, paramiko, pysnmp, keyring, openpyxl, python-docx, matplotlib, dnspython, dpkt, rich and their own needs), at versions tested together |
| `tools` | Linux only: `objdump` and `objcopy` of GNU binutils, for `bogo pack` |
| `examples` | The fourteen programs of [../examples](../examples), with the saved answers of those that have them |
| `docs` | These pages |
| `editors` | The extension file for VS Code, `bogolang-VERSION.vsix`, which `bogo vscode` hands to VS Code |
| `LICENSES` | The licence of every part carried, and a list of them |

The source of the carried binutils is published beside the Linux installer, as its licence
asks.

## Bogolang runs on its own resources

Many PCs have a Python already. Bogolang does not use it and does not disturb it.

- The command `bogo` starts the engine by its full path. It never looks for `python` on the
  PATH, and never uses the `py` launcher of Windows.
- The engine always runs in Python's isolated mode, and so does every process Bogolang starts
  (the check, the tests, the shell, pip). It ignores `PYTHONPATH`, `PYTHONHOME`,
  `PYTHONSTARTUP` and the packages installed for a Python of the user.
- It puts one name on the PATH: `bogo`. No `python`, no `pip`. It writes no Python entry in
  the Windows registry and takes no file type: `.py` files open as before.
- A project environment is made from the engine of Bogolang and sees its packages only.

What it still takes from the PC, said plainly:

| Taken from the PC | Why |
|---|---|
| The system itself: the libraries of Windows, the GNU C library on Linux | Every program does |
| The protected store of the system | Logins and tokens are kept there, not in files |
| The network settings: proxy, DNS, certificates | To reach devices and to add packages |
| The pip settings of the user, if any | So a company package index or proxy keeps working for `bogo add` |
| The `ping` command of the system, on a Linux where the ping setting stays closed | See above |

This was proven during each build of the installers and on a real installation, on a PC that
has other Pythons installed. A PC with no Python at all was not tried
([not-proven.md](not-proven.md)).

## Without the installer

Bogolang can also run from its source, installed with pip into a Python 3.15 of your own.
Python 3.12 is the lowest that the code can run on; 3.15 is the one tested. It
is installed from the source folder, not from PyPI: the name `bogolang` on PyPI is the small
starter that fetches the installer. It works the same way, but it runs on that Python: the
isolation above does not apply, and on Linux `bogo pack` takes `objdump` and `objcopy` from
the system (package `binutils`). `bogo pack` also needs PyInstaller, which the source does
not bring: add it by hand with `pip install pyinstaller`.
