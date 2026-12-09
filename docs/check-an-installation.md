# Check an installation on a clean PC

This page is a list to follow on a PC that never had Bogolang, and best one that has no
Python at all. It says what to do and what you should see. It takes about fifteen minutes.
Nothing in it contacts a device: every run uses saved answers. Type the options before the
name of the file, as written here: what follows the file is given to the program.

Tick each line. Where what you see differs, note the line and the exact text.

## Before

| # | Do | See |
|---|---|---|
| 1 | Open a terminal and type `python --version` | Windows says the command is not found, or opens the Store. Either is fine: it shows the PC has no Python. If a version is printed, note it; Bogolang must not use it |
| 2 | Compare the SHA-256 sum of the installer with the published one. Windows: `certutil -hashfile FILE SHA256`. Linux: `sha256sum FILE` | The same sum as in the file `SHA256SUMS` of the release |

## Install

| # | Do | See |
|---|---|---|
| 3 | Windows: run `bogolang-0.3.0-windows-x64.exe` | An "unknown publisher" warning, since the file carries no signature that Windows reads. Then the pages of the installer, with one choice: a desktop icon, off by default. No administrator question |
| 3 | Linux: `sh bogolang-0.3.0-linux-x64.run`, as your own user | Lines that say where Bogolang was put. Perhaps one question about the ping setting ([install.md](install.md) explains it) |
| 4 | Open a NEW terminal and type `bogo version` | `Bogolang 0.3.0, engine Python 3.15` |
| 5 | Windows: open the Start menu | A group "Bogolang" with "Bogolang Shell" and "Bogolang Terminal" |

## The first program

A program starts in the class named after its file, so `hello.bogo` holds `class Hello`:

```bogo
edition 2027


class Hello:
    @staticmethod
    def main(args: list[str]) -> None:
        greeting: str = "Hello from Bogolang"
        print(greeting)
```

| # | Do | See |
|---|---|---|
| 6 | Make a folder, and in it a file `hello.bogo` with the program above | |
| 7 | `bogo hello.bogo` | The first run takes a few seconds longer. Then `Hello from Bogolang` |
| 8 | Add the line `speed: Rate = 5s` under the line of `greeting`, and run again | An error before the program starts, with the file, the line and the column: `this value is a Duration, but the variable is declared as Rate`. Then take the line out again |

## The examples, with no device

The installation carries the examples. On Windows they are in
`%LOCALAPPDATA%\Bogolang\examples`, on Linux in `~/.local/share/bogolang/examples`. Copy the
folder `examples` to your own folder first.

| # | Do | See |
|---|---|---|
| 9 | In `examples/reach_hosts`: `bogo run --replay saved reach_hosts.bogo` | A table of hosts, some up and some down, read from the saved answers |
| 10 | In `examples/device_table`: `bogo run --replay saved device_table.bogo` | A table made from saved show outputs |
| 11 | In `examples/change_vlan`: `bogo run --replay saved --dry change_vlan.bogo` | The lines that would be sent, each marked as a dry run, and "would be added" |
| 12 | In `examples/reach_hosts`: `bogo test reach_hosts.bogo` | The tests pass; nothing is contacted |
| 13 | `bogo doc ping_all` | The signature and the text of `ping_all` |

## Its own ping

| # | Do | See |
|---|---|---|
| 14 | `bogo shell`, then type `ping(127.0.0.1)` | A result with 0% loss. On Linux, if the ping setting was left closed, a sentence that says how to open it. Where the system tool cannot run either, as in some containers, an error that says so and that no packet was sent ([install.md](install.md) explains it) |
| 15 | Type `exit()` | The shell ends |

## One file to share

| # | Do | See |
|---|---|---|
| 16 | In your `hello` folder: `bogo pack hello.bogo` | After a minute or two, one file `hello.exe` (Windows) or `hello` (Linux), in the new folder `dist` beside `hello.bogo` |
| 17 | Run that file | The same output as step 7 |

## The editor, if VS Code is on the PC

| # | Do | See |
|---|---|---|
| 18 | `bogo vscode` | "The Bogolang extension is in VS Code." |
| 19 | Open `hello.bogo` in VS Code | Colours: addresses and units stand out. Make the mistake of step 8: a red line under it two to three seconds later, and the help text under the mouse |
| 20 | Since 0.2.0: open the output panel named Bogolang, then put the mouse on `greeting` | A line that opens with "The language server started". Under the mouse: `greeting: str` |
| 21 | "Format Document" | The layout is tidied, or stays as it was when already tidy |

## It uses nothing of the PC

| # | Do | See |
|---|---|---|
| 22 | If the PC has a Python (step 1): `python --version` again, and `pip list` | The same as before the installation: Bogolang added nothing to it |

## Removal

| # | Do | See |
|---|---|---|
| 23 | Windows: "Apps" in the settings, remove Bogolang. Linux: `bogo uninstall` | A question first on Linux. Then the folder of Bogolang is gone |
| 24 | Open a new terminal and type `bogo version` | The command is not found |
| 25 | Look at your `hello` folder | Still there. Projects, stored logins and the folder `.bogolang` of your home are kept; [install.md](install.md) says what removal keeps |
